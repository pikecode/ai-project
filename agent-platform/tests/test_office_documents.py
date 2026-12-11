"""Word (.docx) 与 Excel (.xlsx) 文档解析、附件上传与知识库预览测试。"""

import io
import zipfile

import pytest

from src.agent.verifiers import analyze_quote_arithmetic
from src.tools.office import OfficeDocumentTool, extract_office_bytes


def build_sample_docx() -> bytes:
    buf = io.BytesIO()
    doc_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body>
        <w:p>
          <w:pPr><w:pStyle w:val="Heading1"/></w:pPr>
          <w:r><w:t>外包开发服务协议</w:t></w:r>
        </w:p>
        <w:p>
          <w:r><w:t>甲方委托乙方开发微信小程序，总价 30000 元，上线后一次性结清。</w:t></w:r>
        </w:p>
        <w:tbl>
          <w:tr>
            <w:tc><w:p><w:r><w:t>里程碑</w:t></w:r></w:p></w:tc>
            <w:tc><w:p><w:r><w:t>金额</w:t></w:r></w:p></w:tc>
          </w:tr>
          <w:tr>
            <w:tc><w:p><w:r><w:t>验收交付</w:t></w:r></w:p></w:tc>
            <w:tc><w:p><w:r><w:t>30000 元</w:t></w:r></w:p></w:tc>
          </w:tr>
        </w:tbl>
      </w:body>
    </w:document>"""
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()


def build_sample_xlsx() -> bytes:
    buf = io.BytesIO()
    workbook_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
              xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
      <sheets>
        <sheet name="报价明细" sheetId="1" r:id="rId1"/>
      </sheets>
    </workbook>"""
    rels_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
      <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
    </Relationships>"""
    shared_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
      <si><t>项目</t></si>
      <si><t>金额</t></si>
      <si><t>UI设计</t></si>
      <si><t>前端开发</t></si>
      <si><t>后台开发</t></si>
      <si><t>总计</t></si>
    </sst>"""
    sheet_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
      <sheetData>
        <row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>
        <row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2" t="inlineStr"><is><t>3000元</t></is></c></row>
        <row r="3"><c r="A3" t="s"><v>3</v></c><c r="B3" t="inlineStr"><is><t>5000元</t></is></c></row>
        <row r="4"><c r="A4" t="s"><v>4</v></c><c r="B4" t="inlineStr"><is><t>6000元</t></is></c></row>
        <row r="5"><c r="A5" t="s"><v>5</v></c><c r="B5" t="inlineStr"><is><t>12000元</t></is></c></row>
      </sheetData>
    </worksheet>"""
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", rels_xml)
        zf.writestr("xl/sharedStrings.xml", shared_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def test_extract_docx_preserves_headings_paragraphs_and_tables():
    res = extract_office_bytes("contract.docx", build_sample_docx())
    assert res["format"] == "docx"
    assert "# 外包开发服务协议" in res["text"]
    assert "总价 30000 元" in res["text"]
    assert "| 里程碑 | 金额 |" in res["text"]
    assert "| 验收交付 | 30000 元 |" in res["text"]


def test_extract_xlsx_preserves_sheet_name_and_feeds_quote_arithmetic():
    res = extract_office_bytes("quote.xlsx", build_sample_xlsx())
    assert res["format"] == "xlsx"
    assert "## 工作表：报价明细" in res["text"]
    assert "| UI设计 | 3000元 |" in res["text"]
    # 提取出的表格文本可直接被报价算术核验器识别出 14000 vs 12000 差额。
    arith = analyze_quote_arithmetic(res["text"])
    assert arith["status"] == "mismatch"
    assert arith["computed_sum"] == "14000"
    assert arith["stated_total"] == "12000"


def test_office_extractor_rejects_bad_signature_and_zip_bomb():
    with pytest.raises(ValueError, match="签名无效"):
        extract_office_bytes("fake.docx", b"not a zip file")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "A" * (26 * 1024 * 1024))
    with pytest.raises(ValueError, match="超出安全上限"):
        extract_office_bytes("bomb.docx", buf.getvalue())


async def test_upload_chat_and_knowledge_preview_support_docx_and_xlsx(client):
    up_docx = await client.post(
        "/files/upload",
        files={"file": ("协议草稿.docx", build_sample_docx())},
    )
    assert up_docx.status_code == 200
    docx_url = up_docx.json()["file_url"]
    assert docx_url.endswith(".docx")

    extracted = await OfficeDocumentTool().execute(source=docx_url)
    assert extracted["success"] is True and "外包开发服务协议" in extracted["text"]

    chat_resp = await client.post(
        "/chat/stream",
        json={"message": "请总结协议条款", "attachment": docx_url},
    )
    assert chat_resp.status_code == 200
    assert '"tool": "office_extract"' in chat_resp.text
    sent_prompt = client.fake_graph.inputs[-1].messages[-1].content
    assert "外包开发服务协议" in sent_prompt and "验收交付" in sent_prompt

    # 知识库预览同样支持 .xlsx 导入。
    preview_resp = await client.post(
        "/knowledge/preview",
        files={"file": ("报价表.xlsx", build_sample_xlsx())},
        data={"title": "2026 报价模板", "version": "1.0"},
    )
    assert preview_resp.status_code == 200
    parts = preview_resp.json()["payload"]["parts"]
    assert len(parts) == 1
    assert "工作表：报价明细" in parts[0]["content"]

    # 伪造签名的 .xlsx 上传被拒绝。
    bad = await client.post("/files/upload", files={"file": ("fake.xlsx", b"plain text")})
    assert bad.status_code == 400
