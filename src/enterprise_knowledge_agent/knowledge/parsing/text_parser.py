"""纯文本解析器（UTF-8 / GB18030 显式解码）。"""

from pathlib import Path

from enterprise_knowledge_agent.knowledge.exceptions import (
    DocumentEncodingError,
    EmptyDocumentError,
)
from enterprise_knowledge_agent.knowledge.parsing.base import ParsedDocument, ParsedSection

SUPPORTED_ENCODINGS: tuple[str, ...] = ("utf-8-sig", "utf-8", "gb18030")


def decode_text_file(path: Path, filename: str) -> str:
    """按固定顺序解码文本；全部失败时抛出明确异常。"""
    raw = path.read_bytes()
    for encoding in SUPPORTED_ENCODINGS:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DocumentEncodingError(filename, SUPPORTED_ENCODINGS)


class TextParser:
    """TXT 解析器：整篇作为一个 section。"""

    name = "txt"

    def parse(self, path: Path, original_filename: str) -> ParsedDocument:
        text = decode_text_file(path, original_filename).strip()
        if not text:
            raise EmptyDocumentError(f"文档 {original_filename} 内容为空")
        return ParsedDocument(
            sections=[ParsedSection(text=text)],
            parser_name=self.name,
        )
