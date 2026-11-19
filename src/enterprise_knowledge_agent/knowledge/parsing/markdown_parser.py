"""Markdown 解析器：按标题层级切分 section。"""

import re
from pathlib import Path

from enterprise_knowledge_agent.knowledge.exceptions import EmptyDocumentError
from enterprise_knowledge_agent.knowledge.parsing.base import ParsedDocument, ParsedSection
from enterprise_knowledge_agent.knowledge.parsing.text_parser import decode_text_file

_HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE_PATTERN = re.compile(r"^\s*(```|~~~)")


class MarkdownParser:
    """保留标题行与正文，标题作为可追溯元数据。"""

    name = "markdown"

    def parse(self, path: Path, original_filename: str) -> ParsedDocument:
        text = decode_text_file(path, original_filename)
        sections: list[ParsedSection] = []
        current_heading: str | None = None
        buffer: list[str] = []
        in_fence = False

        def flush() -> None:
            content = "\n".join(buffer).strip()
            if content:
                sections.append(ParsedSection(text=content, heading=current_heading))
            buffer.clear()

        for line in text.splitlines():
            if _FENCE_PATTERN.match(line):
                in_fence = not in_fence
                buffer.append(line)
                continue
            match = None if in_fence else _HEADING_PATTERN.match(line)
            if match:
                flush()
                current_heading = match.group(2).strip()
                buffer.append(line)
            else:
                buffer.append(line)
        flush()

        if not sections:
            raise EmptyDocumentError(f"Markdown 文档 {original_filename} 没有可索引内容")
        return ParsedDocument(sections=sections, parser_name=self.name)
