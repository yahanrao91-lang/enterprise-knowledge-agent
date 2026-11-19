"""文本切分。

默认 600 字符、100 字符重叠。切分优先落在段落、换行、句子边界上，
避免在句子中间硬切；每个 chunk 保留标题与页码来源，便于引用回溯。
"""

from dataclasses import dataclass

from enterprise_knowledge_agent.knowledge.exceptions import KnowledgeError
from enterprise_knowledge_agent.knowledge.parsing.base import ParsedDocument, ParsedSection

DEFAULT_CHUNK_SIZE = 600
DEFAULT_CHUNK_OVERLAP = 100

_SENTENCE_ENDINGS = frozenset("。！？；.!?;")
_CLOSING_CHARS = frozenset("”’\"'）)】》」』")


@dataclass(frozen=True)
class ChunkDraft:
    """尚未落库的文本块。"""

    chunk_index: int
    content: str
    heading: str | None
    page_number: int | None
    start_offset: int
    end_offset: int


class TextChunker:
    """按配置切分解析后的文档。"""

    def __init__(
        self,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    ) -> None:
        if chunk_size < 1:
            raise ValueError("chunk_size 必须为正数")
        if chunk_overlap < 0 or chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap 必须大于等于 0 且小于 chunk_size")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

    def chunk(self, document: ParsedDocument) -> list[ChunkDraft]:
        """返回按原文顺序编号的非空 chunk 列表。"""
        drafts: list[ChunkDraft] = []
        base_offset = 0
        for section in document.sections:
            text = section.text.strip()
            if not text:
                base_offset += len(section.text) + 2
                continue
            drafts.extend(self._chunk_section(section, text, base_offset, len(drafts)))
            base_offset += len(section.text) + 2
        return drafts

    def _chunk_section(
        self,
        section: ParsedSection,
        text: str,
        base_offset: int,
        start_index: int,
    ) -> list[ChunkDraft]:
        results: list[ChunkDraft] = []
        start = 0
        text_length = len(text)
        while start < text_length:
            hard_end = min(start + self.chunk_size, text_length)
            end = hard_end if hard_end >= text_length else self._find_cut(text, start, hard_end)
            raw = text[start:end]
            leading = len(raw) - len(raw.lstrip())
            trailing = len(raw) - len(raw.rstrip())
            content = raw.strip()
            if content:
                content_start = start + leading
                content_end = end - trailing
                results.append(
                    ChunkDraft(
                        chunk_index=start_index + len(results),
                        content=content,
                        heading=section.heading,
                        page_number=section.page_number,
                        start_offset=base_offset + content_start,
                        end_offset=base_offset + content_end,
                    )
                )
            if end >= text_length:
                break

            next_start = max(end - self.chunk_overlap, start + 1)
            if text_length - next_start <= self.chunk_overlap:
                next_start = end
            while next_start < text_length and text[next_start].isspace():
                next_start += 1
            if next_start <= start:
                next_start = start + 1
            start = next_start
        return results

    def _find_cut(self, text: str, start: int, hard_end: int) -> int:
        """在 [start, hard_end] 内从后向前寻找自然边界。"""
        min_cut = start + max(1, self.chunk_size // 2)
        paragraph = text.rfind("\n\n", min_cut, hard_end)
        if paragraph != -1:
            return paragraph + 2
        line_break = text.rfind("\n", min_cut, hard_end)
        if line_break != -1:
            return line_break + 1
        for index in range(hard_end - 1, min_cut - 1, -1):
            if text[index] in _SENTENCE_ENDINGS:
                cut = index + 1
                while cut < len(text) and text[cut] in _CLOSING_CHARS:
                    cut += 1
                return cut
        return hard_end


def ensure_chunkable(drafts: list[ChunkDraft]) -> None:
    """没有有效 chunk 时给出领域异常。"""
    if not drafts:
        raise KnowledgeError("文档切分后没有有效文本块")
