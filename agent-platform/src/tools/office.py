"""零依赖、防 ZIP 炸弹的 Word (.docx) 与 Excel (.xlsx) 文档解析工具。"""

from __future__ import annotations

import asyncio
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from src.config import workspace_path
from src.tools.base import BaseTool

MAX_ZIP_ENTRIES = 500
MAX_UNCOMPRESSED_BYTES = 25 * 1024 * 1024
MAX_TEXT_CHARS = 200_000
MAX_SHEET_ROWS = 500
MAX_SHEET_COLS = 40
ZIP_MAGIC = b"PK\x03\x04"

WORD_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
SPREADSHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CELL_COL_RE = re.compile(r"^([A-Z]+)")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _open_safe_zip(data: bytes) -> zipfile.ZipFile:
    if not data.startswith(ZIP_MAGIC):
        raise ValueError("Office 文件签名无效，请提供标准的 .docx 或 .xlsx 文件")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("文件已损坏或不是合法的 Office 文档") from exc
    infos = archive.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        archive.close()
        raise ValueError("文档内部条目过多，已拒绝解析")
    total_uncompressed = sum(info.file_size for info in infos)
    if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
        archive.close()
        raise ValueError("文档解压后体积超出安全上限，已拒绝解析")
    return archive


def _extract_docx_paragraph(paragraph: ET.Element) -> str:
    parts: list[str] = []
    for elem in paragraph.iter():
        name = _local_name(elem.tag)
        if name == "t" and elem.text:
            parts.append(elem.text)
        elif name == "tab":
            parts.append("\t")
        elif name in {"br", "cr"}:
            parts.append("\n")
    text = "".join(parts).strip()
    if not text:
        return ""
    pstyle = paragraph.find("./w:pPr/w:pStyle", WORD_NS)
    if pstyle is not None:
        style_val = str(pstyle.attrib.get(f"{{{WORD_NS['w']}}}val") or "")
        match = re.match(r"^(?:Heading|标题)\s*([1-4])$", style_val, re.IGNORECASE)
        if match:
            return "#" * int(match.group(1)) + " " + text
    return text


def _extract_docx_table(table: ET.Element) -> str:
    rows: list[list[str]] = []
    for tr in table.findall("./w:tr", WORD_NS):
        cells: list[str] = []
        for tc in tr.findall("./w:tc", WORD_NS):
            cell_lines = [
                line for p in tc.findall("./w:p", WORD_NS) if (line := _extract_docx_paragraph(p))
            ]
            cell_text = " ".join(cell_lines).replace("|", "\\|").strip()
            cells.append(cell_text)
        if any(cells):
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    normalized = [row + [""] * (width - len(row)) for row in rows]
    lines = [
        "| " + " | ".join(normalized[0]) + " |",
        "| " + " | ".join("---" for _ in range(width)) + " |",
    ]
    for row in normalized[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _extract_docx(archive: zipfile.ZipFile) -> dict[str, Any]:
    if "word/document.xml" not in archive.namelist():
        raise ValueError("Word 文档缺少 word/document.xml 正文内容")
    root = ET.fromstring(archive.read("word/document.xml"))
    body = root.find("./w:body", WORD_NS)
    if body is None:
        return {"text": "", "pages": [], "total_pages": 0, "truncated": False, "format": "docx"}

    blocks: list[str] = []
    for child in body:
        name = _local_name(child.tag)
        if name == "p":
            line = _extract_docx_paragraph(child)
            if line:
                blocks.append(line)
        elif name == "tbl":
            table_md = _extract_docx_table(child)
            if table_md:
                blocks.append(table_md)

    full_text = "\n\n".join(blocks).strip()
    truncated = len(full_text) > MAX_TEXT_CHARS
    if truncated:
        full_text = full_text[:MAX_TEXT_CHARS]
    pages = [{"page": 1, "text": full_text}] if full_text else []
    return {
        "text": full_text,
        "pages": pages,
        "total_pages": len(pages),
        "truncated": truncated,
        "format": "docx",
    }


def _col_index(cell_ref: str) -> int:
    match = CELL_COL_RE.match(cell_ref or "")
    if not match:
        return -1
    idx = 0
    for ch in match.group(1):
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _read_shared_strings(archive: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    strings: list[str] = []
    for si in root:
        if _local_name(si.tag) != "si":
            continue
        texts = [elem.text for elem in si.iter() if _local_name(elem.tag) == "t" and elem.text]
        strings.append("".join(texts))
    return strings


def _resolve_xlsx_sheets(archive: zipfile.ZipFile) -> list[tuple[str, str]]:
    names = set(archive.namelist())
    if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
        rels_root = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        rel_map: dict[str, str] = {}
        for rel in rels_root:
            if _local_name(rel.tag) != "Relationship":
                continue
            rid = rel.attrib.get("Id")
            target = rel.attrib.get("Target", "")
            if rid and target:
                normalized = target.lstrip("/")
                if not normalized.startswith("xl/"):
                    normalized = "xl/" + normalized
                rel_map[rid] = normalized
        wb_root = ET.fromstring(archive.read("xl/workbook.xml"))
        ordered: list[tuple[str, str]] = []
        for elem in wb_root.iter():
            if _local_name(elem.tag) != "sheet":
                continue
            sheet_name = elem.attrib.get("name") or f"Sheet{len(ordered) + 1}"
            rid = elem.attrib.get(f"{{{REL_NS}}}id")
            target = rel_map.get(rid or "")
            if target and target in names:
                ordered.append((sheet_name, target))
        if ordered:
            return ordered
    fallback = sorted(
        name for name in names if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
    )
    return [(Path(path).stem, path) for path in fallback]


def _extract_xlsx(archive: zipfile.ZipFile) -> dict[str, Any]:
    sheets = _resolve_xlsx_sheets(archive)
    if not sheets:
        raise ValueError("Excel 文档未找到工作表内容")
    shared_strings = _read_shared_strings(archive)

    pages: list[dict[str, Any]] = []
    truncated = False
    total_chars = 0

    for page_idx, (sheet_name, sheet_path) in enumerate(sheets, start=1):
        root = ET.fromstring(archive.read(sheet_path))
        rows: list[list[str]] = []
        for elem in root.iter():
            if _local_name(elem.tag) != "row":
                continue
            if len(rows) >= MAX_SHEET_ROWS:
                truncated = True
                break
            row_cells: dict[int, str] = {}
            next_col = 0
            for cell in elem:
                if _local_name(cell.tag) != "c":
                    continue
                col = _col_index(cell.attrib.get("r", ""))
                if col < 0:
                    col = next_col
                next_col = col + 1
                if col >= MAX_SHEET_COLS:
                    continue
                cell_type = cell.attrib.get("t", "")
                val = ""
                if cell_type == "inlineStr":
                    texts = [t.text for t in cell.iter() if _local_name(t.tag) == "t" and t.text]
                    val = "".join(texts)
                else:
                    v_node = next((c for c in cell if _local_name(c.tag) == "v"), None)
                    raw = (v_node.text or "").strip() if v_node is not None else ""
                    if cell_type == "s" and raw.isdigit():
                        idx = int(raw)
                        val = shared_strings[idx] if 0 <= idx < len(shared_strings) else ""
                    elif cell_type == "b":
                        val = "TRUE" if raw == "1" else "FALSE"
                    else:
                        val = raw
                cleaned = " ".join(val.split()).replace("|", "\\|")
                if cleaned:
                    row_cells[col] = cleaned
            if row_cells:
                width = max(row_cells) + 1
                rows.append([row_cells.get(i, "") for i in range(width)])
        if not rows:
            continue
        width = max(len(row) for row in rows)
        normalized = [row + [""] * (width - len(row)) for row in rows]
        lines = [
            f"## 工作表：{sheet_name}",
            "| " + " | ".join(normalized[0]) + " |",
            "| " + " | ".join("---" for _ in range(width)) + " |",
        ]
        for row in normalized[1:]:
            lines.append("| " + " | ".join(row) + " |")
        sheet_text = "\n".join(lines)
        remaining = MAX_TEXT_CHARS - total_chars
        if remaining <= 0:
            truncated = True
            break
        if len(sheet_text) > remaining:
            sheet_text = sheet_text[:remaining]
            truncated = True
        total_chars += len(sheet_text)
        pages.append({"page": page_idx, "sheet": sheet_name, "text": sheet_text})

    full_text = "\n\n".join(item["text"] for item in pages)
    return {
        "text": full_text,
        "pages": pages,
        "total_pages": len(pages),
        "truncated": truncated,
        "format": "xlsx",
    }


def extract_office_bytes(filename: str, data: bytes) -> dict[str, Any]:
    """解析内存中的 .docx / .xlsx 字节内容。"""
    suffix = Path(filename).suffix.lower()
    if suffix not in {".docx", ".xlsx"}:
        raise ValueError("仅支持 .docx 与 .xlsx 文档")
    with _open_safe_zip(data) as archive:
        if suffix == ".docx":
            return _extract_docx(archive)
        return _extract_xlsx(archive)


class OfficeDocumentTool(BaseTool):
    """提取工作区内的 Word (.docx) 与 Excel (.xlsx) 文档内容。"""

    name = "office_extract"
    description = "提取本地工作区内 Word (.docx) 或 Excel (.xlsx) 文档的段落与表格内容。"
    parameters = {
        "type": "object",
        "properties": {
            "source": {"type": "string", "description": "工作区内的文档相对路径"},
        },
        "required": ["source"],
    }

    async def execute(self, source: str) -> dict[str, Any]:
        try:
            path = workspace_path(source)
            if not path.is_file():
                return {"success": False, "error": f"文档不存在：{source}"}
            data = await asyncio.to_thread(path.read_bytes)
            extracted = await asyncio.to_thread(extract_office_bytes, path.name, data)
            return {"success": True, **extracted}
        except Exception as exc:
            return {"success": False, "error": str(exc)}
