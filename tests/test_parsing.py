"""文档解析器测试：TXT / Markdown / DOCX / PDF。"""

from pathlib import Path

import pytest
from docx import Document as DocxDocument
from reportlab.pdfgen import canvas

from enterprise_knowledge_agent.knowledge.exceptions import (
    DocumentEncodingError,
    DocumentParseError,
    EmptyDocumentError,
    ScannedPdfError,
    UnsupportedFileTypeError,
)
from enterprise_knowledge_agent.knowledge.parsing.base import parse_document


def _write(path: Path, content: bytes | str) -> Path:
    if isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_bytes(content)
    return path


def _make_pdf(path: Path, pages: list[str]) -> Path:
    pdf = canvas.Canvas(str(path))
    for text in pages:
        if text:
            pdf.drawString(100, 750, text)
        pdf.showPage()
    pdf.save()
    return path


def test_txt_parser_reads_utf8(tmp_path: Path) -> None:
    path = _write(tmp_path / "note.txt", "公司 VPN 使用说明\n\n请先检查网络。")
    parsed = parse_document(path, "note.txt")

    assert parsed.parser_name == "txt"
    assert len(parsed.sections) == 1
    assert "VPN" in parsed.sections[0].text


def test_txt_parser_reads_gb18030(tmp_path: Path) -> None:
    path = tmp_path / "legacy.txt"
    path.write_bytes("旧系统密码重置说明".encode("gb18030"))

    parsed = parse_document(path, "legacy.txt")

    assert parsed.sections[0].text == "旧系统密码重置说明"


def test_txt_parser_rejects_undecodable_bytes(tmp_path: Path) -> None:
    path = tmp_path / "broken.txt"
    path.write_bytes(b"\xff\xfe\x00\x81\xff")

    with pytest.raises(DocumentEncodingError) as exc_info:
        parse_document(path, "broken.txt")

    assert "utf-8" in str(exc_info.value)


def test_txt_parser_rejects_empty_document(tmp_path: Path) -> None:
    path = _write(tmp_path / "empty.txt", "   \n\n")

    with pytest.raises(EmptyDocumentError):
        parse_document(path, "empty.txt")


def test_markdown_parser_splits_headings(tmp_path: Path) -> None:
    content = """# VPN 故障

## 检查网络
确认网络正常。

## 检查客户端
升级客户端。
"""
    path = _write(tmp_path / "vpn.md", content)

    parsed = parse_document(path, "vpn.md")

    assert parsed.parser_name == "markdown"
    assert [section.heading for section in parsed.sections] == [
        "VPN 故障",
        "检查网络",
        "检查客户端",
    ]
    assert all(section.text.startswith("##") for section in parsed.sections[1:])


def test_markdown_parser_ignores_hash_inside_code_fence(tmp_path: Path) -> None:
    content = """# 标题

```bash
# 这不是标题
echo hello
```

正文
"""
    path = _write(tmp_path / "code.md", content)

    parsed = parse_document(path, "code.md")

    assert len(parsed.sections) == 1
    assert parsed.sections[0].heading == "标题"
    assert "# 这不是标题" in parsed.sections[0].text


def test_markdown_parser_empty_raises(tmp_path: Path) -> None:
    path = _write(tmp_path / "empty.md", "   \n")

    with pytest.raises(EmptyDocumentError):
        parse_document(path, "empty.md")


def test_docx_parser_headings_and_tables(tmp_path: Path) -> None:
    path = tmp_path / "guide.docx"
    document = DocxDocument()
    document.add_heading("邮箱客户端配置", level=1)
    document.add_paragraph("请使用公司邮箱地址登录。")
    document.add_heading("参数表", level=2)
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "服务器"
    table.cell(0, 1).text = "mail.example.com"
    table.cell(1, 0).text = "端口"
    table.cell(1, 1).text = "993"
    document.save(str(path))

    parsed = parse_document(path, "guide.docx")

    assert parsed.parser_name == "docx"
    headings = [section.heading for section in parsed.sections]
    assert "邮箱客户端配置" in headings
    assert "参数表" in headings
    assert "mail.example.com" in "".join(section.text for section in parsed.sections)


def test_docx_parser_empty_document(tmp_path: Path) -> None:
    path = tmp_path / "empty.docx"
    DocxDocument().save(str(path))

    with pytest.raises(EmptyDocumentError):
        parse_document(path, "empty.docx")


def test_docx_parser_invalid_file(tmp_path: Path) -> None:
    path = _write(tmp_path / "fake.docx", "not a zip")

    with pytest.raises(DocumentParseError):
        parse_document(path, "fake.docx")


def test_pdf_parser_extracts_pages(tmp_path: Path) -> None:
    path = _make_pdf(
        tmp_path / "vpn.pdf",
        ["VPN connection troubleshooting", "Step 2: reinstall the client"],
    )

    parsed = parse_document(path, "vpn.pdf")

    assert parsed.parser_name == "pypdf"
    assert [section.page_number for section in parsed.sections] == [1, 2]
    assert "troubleshooting" in parsed.sections[0].text


def test_pdf_parser_blank_page_warning(tmp_path: Path) -> None:
    path = _make_pdf(tmp_path / "mixed.pdf", ["Page with text", ""])

    parsed = parse_document(path, "mixed.pdf")

    assert len(parsed.sections) == 1
    assert parsed.warnings
    assert "OCR" in parsed.warnings[0]


def test_pdf_parser_scanned_pdf_is_explicit(tmp_path: Path) -> None:
    path = _make_pdf(tmp_path / "scan.pdf", ["", ""])

    with pytest.raises(ScannedPdfError) as exc_info:
        parse_document(path, "scan.pdf")

    assert "OCR" in str(exc_info.value)
    assert exc_info.value.filename == "scan.pdf"


def test_pdf_parser_invalid_file(tmp_path: Path) -> None:
    path = _write(tmp_path / "broken.pdf", b"%PDF-not-really")

    with pytest.raises(DocumentParseError):
        parse_document(path, "broken.pdf")


def test_unsupported_extension_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path / "run.exe", "binary")

    with pytest.raises(UnsupportedFileTypeError) as exc_info:
        parse_document(path, "run.exe")

    assert ".pdf" in exc_info.value.allowed


def test_missing_file_raises_parse_error(tmp_path: Path) -> None:
    with pytest.raises(DocumentParseError):
        parse_document(tmp_path / "missing.txt", "missing.txt")
