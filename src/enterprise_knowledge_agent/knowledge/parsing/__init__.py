"""文档解析器：TXT / Markdown / DOCX / PDF。"""

from enterprise_knowledge_agent.knowledge.parsing.base import (
    ALLOWED_EXTENSIONS,
    ParsedDocument,
    ParsedSection,
    ensure_allowed_extension,
    normalize_extension,
    parse_document,
)

__all__ = [
    "ALLOWED_EXTENSIONS",
    "ParsedDocument",
    "ParsedSection",
    "ensure_allowed_extension",
    "normalize_extension",
    "parse_document",
]
