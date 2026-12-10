"""单进程知识库，共享实例、串行写入和单文件原子持久化。"""

import asyncio
import hashlib
import json
import math
import os
import pickle
import re
import tempfile
from collections import Counter
from pathlib import Path
from threading import RLock
from typing import Literal

import faiss
import numpy as np

from .base import BaseTool, registry

KnowledgeBase = Literal["daily", "test"]
_test_tool = None
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*|[\u4e00-\u9fff]+")


def tokenize_for_bm25(text: str) -> list[str]:
    """轻量中英文混合分词：保留制度编号/英数词元，中文使用单字与二元组。"""
    tokens: list[str] = []
    for chunk in _TOKEN_RE.findall(text.casefold()):
        if "\u4e00" <= chunk[0] <= "\u9fff":
            tokens.extend(chunk)
            if len(chunk) > 1:
                tokens.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))
        else:
            tokens.append(chunk)
            parts = [part for part in re.split(r"[-_.]", chunk) if part]
            if len(parts) > 1:
                tokens.extend(parts)
    return tokens


def bm25_scores(query: str, documents: list[str], k1: float = 1.5, b: float = 0.75) -> list[float]:
    """对文档集合计算 Okapi BM25 词法相关性分数。"""
    if not documents:
        return []
    query_tokens = set(tokenize_for_bm25(query))
    if not query_tokens:
        return [0.0] * len(documents)

    tokenized_docs = [tokenize_for_bm25(doc) for doc in documents]
    doc_count = len(tokenized_docs)
    avgdl = sum(len(tokens) for tokens in tokenized_docs) / doc_count or 1.0
    term_freqs = [Counter(tokens) for tokens in tokenized_docs]
    doc_freqs = Counter()
    for tf in term_freqs:
        for token in query_tokens:
            if tf[token] > 0:
                doc_freqs[token] += 1

    scores: list[float] = []
    for tokens, tf in zip(tokenized_docs, term_freqs):
        dl = len(tokens)
        score = 0.0
        for token in query_tokens:
            freq = tf[token]
            if freq == 0:
                continue
            df = doc_freqs[token]
            idf = math.log((doc_count - df + 0.5) / (df + 0.5) + 1.0)
            denom = freq + k1 * (1.0 - b + b * dl / avgdl)
            score += idf * (freq * (k1 + 1.0)) / denom
        scores.append(score)
    return scores


def fuse_rankings(
    vector_scores: dict[int, float],
    lexical_scores: dict[int, float],
    k: int = 60,
) -> list[tuple[int, float]]:
    """使用 Reciprocal Rank Fusion 融合向量与 BM25 词法排名。"""
    vector_order = sorted(vector_scores, key=lambda idx: vector_scores[idx], reverse=True)
    lexical_order = sorted(
        (idx for idx, score in lexical_scores.items() if score > 0),
        key=lambda idx: lexical_scores[idx],
        reverse=True,
    )
    rrf: dict[int, float] = {}
    for rank, idx in enumerate(vector_order, start=1):
        rrf[idx] = rrf.get(idx, 0.0) + 1.0 / (k + rank)
    for rank, idx in enumerate(lexical_order, start=1):
        rrf[idx] = rrf.get(idx, 0.0) + 1.0 / (k + rank)
    ranked = sorted(
        rrf,
        key=lambda idx: (
            rrf[idx],
            lexical_scores.get(idx, 0.0),
            vector_scores.get(idx, float("-inf")),
        ),
        reverse=True,
    )
    return [(idx, rrf[idx]) for idx in ranked]


class DocumentUnpickler(pickle.Unpickler):
    """旧文档仅允许基本类型，禁止 pickle 导入或执行对象。"""

    def find_class(self, module, name):
        raise ValueError("Unsupported legacy document object")


class RAGTool(BaseTool):
    name = "knowledge_search"
    description = "Search knowledge base using semantic similarity"
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "top_k": {"type": "integer", "minimum": 1, "maximum": 20},
        },
        "required": ["query"],
    }

    def __init__(self, data_dir=None, embedding_source=None):
        self.model = None
        self._embedding_source = embedding_source
        self.index = None
        self.documents = []
        self.metadata = []
        self.data_dir = Path(data_dir or os.getenv("RAG_DATA_DIR", "./data"))
        self.store_path = self.data_dir / "rag_store.json"
        self.index_path = self.data_dir / "rag_index.faiss"
        self.docs_path = self.data_dir / "rag_docs.pkl"
        self._loaded = False
        self._lock = embedding_source._lock if embedding_source else RLock()

    def _load_model(self):
        if self.model is None and self._embedding_source is not None:
            self._embedding_source._load_model()
            self.model = self._embedding_source.model
        if self.model is None:
            from sentence_transformers import SentenceTransformer

            self.model = SentenceTransformer("BAAI/bge-small-zh-v1.5")

    def _load_index(self):
        if self._loaded:
            return
        if self.store_path.exists():
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
            documents = data["documents"]
            vectors = np.asarray(data["vectors"], dtype=np.float32)
            metadata = data.get("metadata", [{} for _ in documents])
            if (
                not isinstance(metadata, list)
                or len(metadata) != len(documents)
                or not all(isinstance(item, dict) for item in metadata)
            ):
                raise ValueError("Invalid knowledge metadata")
            if not isinstance(documents, list) or not all(
                isinstance(doc, str) for doc in documents
            ):
                raise ValueError("Invalid knowledge documents")
            if not documents:
                if data["vectors"] != []:
                    raise ValueError("Invalid knowledge vectors")
                self.index, self.documents, self.metadata = None, [], []
            else:
                if (
                    vectors.ndim != 2
                    or len(vectors) != len(documents)
                    or not np.isfinite(vectors).all()
                ):
                    raise ValueError("Invalid knowledge vectors")
                index = faiss.IndexFlatIP(vectors.shape[1])
                index.add(vectors)
                self.index, self.documents = index, documents
                self.metadata = metadata
        elif self.index_path.exists() or self.docs_path.exists():
            if not self.index_path.exists() or not self.docs_path.exists():
                raise ValueError(
                    "Incomplete legacy knowledge store; restore both files from backup"
                )
            with self.docs_path.open("rb") as source:
                documents = DocumentUnpickler(source).load()
            index = faiss.read_index(str(self.index_path))
            if not isinstance(documents, list) or not all(
                isinstance(doc, str) for doc in documents
            ):
                raise ValueError("Invalid legacy documents")
            if index.ntotal != len(documents):
                raise ValueError("Legacy knowledge index does not match documents")
            self.index, self.documents = index, documents
            self.metadata = [{} for _ in documents]
        self._loaded = True

    def _source(self, index):
        document = self.documents[index]
        info = self.metadata[index]
        original = document
        if info.get("filename") and document.startswith(
            f"# {info.get('title')}\n文件名：{info['filename']}\n"
        ):
            original = document.partition("\n\n")[2]
        return {
            "source_id": "KB-" + hashlib.sha256(document.encode("utf-8")).hexdigest()[:16],
            "content": document,
            "original_content": original,
            "metadata": {
                "title": (document.splitlines() or ["未命名资料"])[0].lstrip("# ")[:100],
                **self.metadata[index],
            },
        }

    def get_source(self, source_id):
        with self._lock:
            self._load_index()
            for index in range(len(self.documents)):
                source = self._source(index)
                if source["source_id"] == source_id:
                    return source
            return None

    def list_sources(self):
        with self._lock:
            self._load_index()
            items = []
            for index in range(len(self.documents) - 1, -1, -1):
                source = self._source(index)
                original = source["original_content"]
                items.append(
                    {
                        "source_id": source["source_id"],
                        "metadata": source["metadata"],
                        "preview": original[:160],
                        "chars": len(original),
                    }
                )
            return items

    def _save_store(self, documents, metadata, vectors):
        payload = {
            "documents": documents,
            "metadata": metadata,
            "vectors": vectors,
        }
        self.data_dir.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.data_dir, delete=False
            ) as target:
                temp_path = Path(target.name)
                json.dump(payload, target, ensure_ascii=False, allow_nan=False)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temp_path, self.store_path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def _delete_where(self, keep_predicate, not_found_error: str):
        try:
            with self._lock:
                self._load_index()
                keep = [index for index in range(len(self.documents)) if keep_predicate(index)]
                deleted = len(self.documents) - len(keep)
                if deleted == 0:
                    return {"success": False, "not_found": True, "error": not_found_error}
                updated_docs = [self.documents[index] for index in keep]
                updated_meta = [self.metadata[index] for index in keep]
                if keep:
                    all_vectors = self.index.reconstruct_n(0, self.index.ntotal)
                    kept_vectors = np.asarray(all_vectors[keep], dtype=np.float32)
                    index = faiss.IndexFlatIP(kept_vectors.shape[1])
                    index.add(kept_vectors)
                    vector_payload = kept_vectors.tolist()
                else:
                    index = None
                    vector_payload = []
                self._save_store(updated_docs, updated_meta, vector_payload)
                self.index = index
                self.documents = updated_docs
                self.metadata = updated_meta
                return {
                    "success": True,
                    "deleted": deleted,
                    "total_documents": len(updated_docs),
                }
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def delete_source(self, source_id: str):
        return self._delete_where(
            lambda index: self._source(index)["source_id"] != source_id,
            "Source not found",
        )

    def delete_by_filename(self, filename: str):
        return self._delete_where(
            lambda index: self.metadata[index].get("filename") != filename,
            "File not found",
        )

    def stats(self):
        with self._lock:
            self._load_index()
            return {"total_documents": len(self.documents)}

    async def execute(self, query: str, top_k: int = 3):
        return await asyncio.to_thread(self._search, query, top_k)

    def _excerpt(self, query, document):
        # shortcut: 只识别 Markdown 二级标题，复杂文档解析有明确需求时再扩展。
        sections = document.split("\n## ")
        if len(sections) <= 3:
            return document, False
        passages = [{"text": "## " + section} for section in sections[1:]]
        selected = self.select_passages(query, passages, limit=2)
        return sections[0] + "\n\n" + "\n\n".join(item["text"] for item in selected), True

    def _search(self, query, top_k):
        try:
            if not query.strip() or not 1 <= top_k <= 20:
                raise ValueError("Expected a query and top_k between 1 and 20")
            with self._lock:
                self._load_index()
                if not self.documents:
                    return {"success": True, "results": [], "total_docs": 0}
                self._load_model()
                vector = self.model.encode([query], normalize_embeddings=True).astype(np.float32)
                candidate_k = min(len(self.documents), max(top_k * 3, 10))
                scores, indices = self.index.search(vector, candidate_k)
                vector_scores = {
                    int(i): float(score) for score, i in zip(scores[0], indices[0]) if i >= 0
                }
                lexical_list = bm25_scores(query, self.documents)
                lexical_scores = {i: score for i, score in enumerate(lexical_list) if score > 0}
                fused = fuse_rankings(vector_scores, lexical_scores)[:top_k]
                results = []
                for i, fused_score in fused:
                    source = self._source(i)
                    content, excerpted = self._excerpt(query, self.documents[i])
                    info = source["metadata"]
                    if info.get("filename") and len(content.encode("utf-8")) > 2400:
                        passages = [
                            {"text": content[start : start + 400]}
                            for start in range(0, len(content), 400)
                        ]
                        selected = self.select_passages(query, passages, limit=1)
                        content = f"文件：{info['filename'][:80]}\n标题：{info.get('title', '')[:60]}\n版本：{info.get('version', '')[:32]}\n"
                        if info.get("page"):
                            content += f"[第{info['page']}页]\n"
                        content += "以下为相关片段，并非全文：\n" + selected[0]["text"]
                        excerpted = True
                    results.append(
                        {
                            "source_id": source["source_id"],
                            "content": content,
                            "excerpted": excerpted,
                            "score": float(fused_score),
                            "vector_score": float(vector_scores.get(i, 0.0)),
                            "lexical_score": float(lexical_scores.get(i, 0.0)),
                        }
                    )
                return {
                    "success": True,
                    "query": query,
                    "results": results,
                    "total_docs": len(self.documents),
                }
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def select_passages(self, query, passages, limit=4):
        """复用嵌入模型与 BM25 词法融合检索临时附件，不向共享知识库写入内容。"""
        if not passages:
            return []
        with self._lock:
            self._load_model()
            texts = [item["text"] for item in passages]
            vectors = self.model.encode([query, *texts], normalize_embeddings=True)
            vec_scores = np.asarray(vectors[1:]) @ np.asarray(vectors[0])
            vector_map = {i: float(vec_scores[i]) for i in range(len(passages))}
            lexical_list = bm25_scores(query, texts)
            lexical_map = {i: score for i, score in enumerate(lexical_list) if score > 0}
            fused = fuse_rankings(vector_map, lexical_map)[:limit]
            return [passages[i] for i, _ in fused]

    def count_by_filename(self, filename: str) -> int:
        with self._lock:
            self._load_index()
            return sum(1 for item in self.metadata if item.get("filename") == filename)

    def add_documents(
        self,
        documents: list[str],
        metadata=None,
        deduplicate=False,
        replace_filename: str | None = None,
    ):
        try:
            if (
                not documents
                or len(documents) > 100
                or any(not doc.strip() or len(doc) > 20000 for doc in documents)
            ):
                raise ValueError(
                    "Expected 1–100 non-empty documents, each at most 20000 characters"
                )
            metadata = [{} for _ in documents] if metadata is None else metadata
            if len(metadata) != len(documents) or not all(
                isinstance(item, dict) for item in metadata
            ):
                raise ValueError("Invalid knowledge metadata")
            with self._lock:
                self._load_index()
                if replace_filename:
                    keep = [
                        index
                        for index, item in enumerate(self.metadata)
                        if item.get("filename") != replace_filename
                    ]
                    replaced = len(self.documents) - len(keep)
                    base_docs = [self.documents[index] for index in keep]
                    base_meta = [self.metadata[index] for index in keep]
                else:
                    keep = list(range(len(self.documents)))
                    replaced = 0
                    base_docs = list(self.documents)
                    base_meta = list(self.metadata)

                if deduplicate:
                    seen = set(base_docs)
                    entries = []
                    for document, info in zip(documents, metadata):
                        if document not in seen:
                            entries.append((document, info))
                            seen.add(document)
                    documents = [entry[0] for entry in entries]
                    metadata = [entry[1] for entry in entries]
                    if not documents and replaced == 0:
                        return {
                            "success": True,
                            "added": 0,
                            "replaced": 0,
                            "total": len(self.documents),
                        }

                # 先计算新向量再重构索引并原子落盘，失败时原知识库保持不变。
                new_vectors = None
                if documents:
                    self._load_model()
                    new_vectors = self.model.encode(documents, normalize_embeddings=True).astype(
                        np.float32
                    )

                if replace_filename:
                    if keep and self.index is not None:
                        all_vectors = self.index.reconstruct_n(0, self.index.ntotal)
                        kept_vectors = np.asarray(all_vectors[keep], dtype=np.float32)
                        index = faiss.IndexFlatIP(kept_vectors.shape[1])
                        index.add(kept_vectors)
                    else:
                        index = (
                            faiss.IndexFlatIP(new_vectors.shape[1])
                            if new_vectors is not None
                            else None
                        )
                else:
                    index = (
                        faiss.clone_index(self.index)
                        if self.index is not None
                        else (
                            faiss.IndexFlatIP(new_vectors.shape[1])
                            if new_vectors is not None
                            else None
                        )
                    )

                if new_vectors is not None and index is not None:
                    index.add(new_vectors)
                updated = base_docs + documents
                updated_meta = base_meta + metadata
                vector_payload = (
                    index.reconstruct_n(0, index.ntotal).tolist()
                    if index is not None and index.ntotal > 0
                    else []
                )
                self._save_store(updated, updated_meta, vector_payload)
                self.index, self.documents = index, updated
                self.metadata = updated_meta
                return {
                    "success": True,
                    "added": len(documents),
                    "replaced": replaced,
                    "total": len(updated),
                }
        except Exception as exc:
            return {"success": False, "error": str(exc)}


def get_knowledge_tool(knowledge_base="daily"):
    if knowledge_base not in {"daily", "test"}:
        raise ValueError("知识库仅支持 daily 或 test")
    return registry.get("knowledge_search") if knowledge_base == "daily" else _test_tool


def init_rag_tool():
    global _test_tool
    daily = RAGTool()
    registry.register(daily)
    _test_tool = RAGTool(daily.data_dir / "test", embedding_source=daily)
