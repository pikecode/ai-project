"""BM25 词法与 FAISS 向量混合检索测试。"""

import numpy as np

from src.tools.rag import RAGTool, bm25_scores, tokenize_for_bm25


class FlatEmbedding:
    """返回完全相同向量，验证纯向量无法区分时由 BM25 精准召回。"""

    def encode(self, texts, **kwargs):
        return np.array([[1.0, 0.0] for _ in texts], dtype=np.float32)


class SemanticEmbedding:
    """模拟纯语义同义命中（无词面重叠）。"""

    def encode(self, texts, **kwargs):
        vectors = []
        for text in texts:
            if "费用" in text or "报销" in text:
                vectors.append([1.0, 0.0])
            else:
                vectors.append([0.0, 1.0])
        return np.array(vectors, dtype=np.float32)


def test_tokenizer_keeps_policy_codes_and_chinese_bigrams():
    tokens = tokenize_for_bm25("制度编号 FIN-2026-09：差旅报销审批")
    assert "fin-2026-09" in tokens
    assert "fin" in tokens and "2026" in tokens and "09" in tokens
    assert "差旅" in tokens and "报销" in tokens and "审批" in tokens


def test_bm25_ranks_exact_code_match_highest():
    docs = [
        "普通说明文档，包含一般办公事项。",
        "制度编号 FIN-2026-09：单笔超过 800 元需财务复核。",
        "制度编号 HR-2026-01：年假申请提前 3 个工作日提交。",
    ]
    scores = bm25_scores("FIN-2026-09 复核标准", docs)
    assert scores[1] > scores[2] >= scores[0]


async def test_hybrid_search_boosts_exact_code_and_preserves_semantic_recall(tmp_path):
    rag = RAGTool(data_dir=tmp_path)
    rag.model = FlatEmbedding()
    rag.add_documents(
        [
            "行政通知：会议室预约需提前半天。",
            "制度编号 FIN-2026-09：差旅住宿标准一线城市 600 元/晚。",
            "人事公告：周五下午进行消防演练。",
        ]
    )

    result = await rag.execute("FIN-2026-09 住宿标准", top_k=2)
    assert result["success"]
    assert "FIN-2026-09" in result["results"][0]["content"]
    assert result["results"][0]["lexical_score"] > 0

    # 纯同义词无词面重叠时仍能靠向量召回。
    semantic_rag = RAGTool(data_dir=tmp_path / "semantic")
    semantic_rag.model = SemanticEmbedding()
    semantic_rag.add_documents(["员工请假流程说明。", "出差报销单提交规定。"])
    semantic_result = await semantic_rag.execute("费用怎么处理", top_k=1)
    assert semantic_result["success"]
    assert "报销" in semantic_result["results"][0]["content"]
    assert semantic_result["results"][0]["lexical_score"] == 0.0
    assert semantic_result["results"][0]["vector_score"] > 0.9


def test_select_passages_uses_hybrid_ranking_for_exact_attachment_codes(tmp_path):
    rag = RAGTool(data_dir=tmp_path)
    rag.model = FlatEmbedding()
    passages = [
        {"page": 1, "text": "一般项目背景介绍与目录。"},
        {"page": 12, "text": "交付物明细和周期安排。"},
        {"page": 60, "text": "附录结论编号 FINAL-6927：验收通过后 10 日内结算。"},
    ]
    selected = rag.select_passages("FINAL-6927 结算周期", passages, limit=1)
    assert selected[0]["page"] == 60
