"""DOCX 解析器：按 Word 标题样式切分 section。"""

from pathlib import Path

from enterprise_knowledge_agent.knowledge.exceptions import (
    DocumentParseError,
    EmptyDocumentError,
)
from enterprise_knowledge_agent.knowledge.parsing.base import ParsedDocument, ParsedSection


def _is_heading_style(style_name: str) -> bool:
    normalized = style_name.strip().lower()
    return normalized.startswith("heading") or normalized.startswith("标题")


class DocxParser:
    """读取段落与表格，保留标题、正文顺序。"""

    name = "docx"

    def parse(self, path: Path, original_filename: str) -> ParsedDocument:
        try:
            from docx import Document as load_docx
            from docx.oxml.ns import qn
            from docx.table import Table
            from docx.text.paragraph import Paragraph
        except ImportError as exc:  # pragma: no cover - 依赖已在 pyproject 声明
            raise DocumentParseError(original_filename, "缺少 python-docx 依赖") from exc

        try:
            document = load_docx(str(path))
        except Exception as exc:
            raise DocumentParseError(original_filename, f"无法打开 DOCX：{exc}") from exc

        sections: list[ParsedSection] = []
        current_heading: str | None = None
        buffer: list[str] = []

        def flush() -> None:
            content = "\n".join(buffer).strip()
            if content:
                sections.append(ParsedSection(text=content, heading=current_heading))
            buffer.clear()

        for child in document.element.body.iterchildren():
            if child.tag == qn("w:p"):
                paragraph = Paragraph(child, document)
                text = paragraph.text.strip()
                if not text:
                    buffer.append("")
                    continue
                style_name = paragraph.style.name if paragraph.style is not None else ""
                if _is_heading_style(style_name):
                    flush()
                    current_heading = text
                    buffer.append(text)
                else:
                    buffer.append(text)
            elif child.tag == qn("w:tbl"):
                table = Table(child, document)
                for row in table.rows:
                    cells = [cell.text.strip() for cell in row.cells]
                    if any(cells):
                        buffer.append(" | ".join(cells))
        flush()

        if not sections:
            raise EmptyDocumentError(f"DOCX 文档 {original_filename} 没有可索引文本")
        return ParsedDocument(sections=sections, parser_name=self.name)
