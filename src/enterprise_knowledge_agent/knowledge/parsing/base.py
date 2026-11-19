"""文档解析的数据结构与解析器注册表。"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from enterprise_knowledge_agent.knowledge.exceptions import (
    DocumentParseError,
    UnsupportedFileTypeError,
)

ALLOWED_EXTENSIONS: tuple[str, ...] = (".pdf", ".docx", ".md", ".markdown", ".txt")


@dataclass(frozen=True)
class ParsedSection:
    """解析后的一段连续文本，可附带标题与页码来源。"""

    text: str
    heading: str | None = None
    page_number: int | None = None


@dataclass(frozen=True)
class ParsedDocument:
    """解析结果。sections 保持原文顺序。"""

    sections: list[ParsedSection]
    parser_name: str
    warnings: list[str] = field(default_factory=list)


class DocumentParser(Protocol):
    """解析器协议：按文件路径返回结构化文本。"""

    name: str

    def parse(self, path: Path, original_filename: str) -> ParsedDocument: ...


def normalize_extension(filename: str) -> str:
    """返回小写扩展名；空扩展名返回空字符串。"""
    return Path(filename).suffix.lower()


def ensure_allowed_extension(filename: str) -> str:
    """校验扩展名并返回小写扩展名。"""
    extension = normalize_extension(filename)
    if extension not in ALLOWED_EXTENSIONS:
        raise UnsupportedFileTypeError(filename, ALLOWED_EXTENSIONS)
    return extension


def parse_document(path: Path, original_filename: str) -> ParsedDocument:
    """按扩展名选择解析器。"""
    from enterprise_knowledge_agent.knowledge.parsing.docx_parser import DocxParser
    from enterprise_knowledge_agent.knowledge.parsing.markdown_parser import MarkdownParser
    from enterprise_knowledge_agent.knowledge.parsing.pdf_parser import PdfParser
    from enterprise_knowledge_agent.knowledge.parsing.text_parser import TextParser

    extension = ensure_allowed_extension(original_filename)
    parsers: dict[str, DocumentParser] = {
        ".txt": TextParser(),
        ".md": MarkdownParser(),
        ".markdown": MarkdownParser(),
        ".docx": DocxParser(),
        ".pdf": PdfParser(),
    }
    parser = parsers.get(extension)
    if parser is None:  # pragma: no cover - ensure_allowed_extension 已覆盖
        raise UnsupportedFileTypeError(original_filename, ALLOWED_EXTENSIONS)
    if not path.is_file():
        raise DocumentParseError(original_filename, "文件不存在或不可读")
    return parser.parse(path, original_filename)
