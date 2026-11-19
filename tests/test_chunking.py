"""文本切分测试。"""

import pytest

from enterprise_knowledge_agent.knowledge.chunking import TextChunker
from enterprise_knowledge_agent.knowledge.parsing.base import ParsedDocument, ParsedSection


def _document(text: str, **metadata) -> ParsedDocument:
    return ParsedDocument(
        sections=[ParsedSection(text=text, **metadata)],
        parser_name="test",
    )


def test_short_text_produces_single_chunk() -> None:
    chunks = TextChunker(chunk_size=200, chunk_overlap=20).chunk(_document("VPN 排查说明。"))

    assert len(chunks) == 1
    assert chunks[0].content == "VPN 排查说明。"
    assert chunks[0].chunk_index == 0


def test_long_text_respects_chunk_size_and_overlap() -> None:
    text = "".join(f"第{index}条：请检查网络和客户端设置。" for index in range(1, 60))
    chunks = TextChunker(chunk_size=120, chunk_overlap=30).chunk(_document(text))

    assert len(chunks) > 1
    assert all(len(chunk.content) <= 120 for chunk in chunks)
    assert all(chunk.content.strip() for chunk in chunks)
    assert chunks[1].start_offset < chunks[0].end_offset  # 存在重叠


def test_paragraph_boundary_preferred() -> None:
    paragraph_one = "第一段。" * 20
    paragraph_two = "第二段。" * 20
    chunks = TextChunker(chunk_size=120, chunk_overlap=0).chunk(
        _document(f"{paragraph_one}\n\n{paragraph_two}")
    )

    assert chunks[0].content.endswith("。")
    assert "第二段" in chunks[1].content


def test_heading_and_page_metadata_are_preserved() -> None:
    document = ParsedDocument(
        sections=[
            ParsedSection(text="第一章 " + "内容。" * 30, heading="第一章", page_number=1),
            ParsedSection(text="第二章 " + "内容。" * 30, heading="第二章", page_number=2),
        ],
        parser_name="test",
    )

    chunks = TextChunker(chunk_size=80, chunk_overlap=10).chunk(document)

    assert {chunk.heading for chunk in chunks} == {"第一章", "第二章"}
    assert {chunk.page_number for chunk in chunks} == {1, 2}
    assert [chunk.chunk_index for chunk in chunks] == list(range(len(chunks)))


def test_no_empty_chunks_from_blank_sections() -> None:
    document = ParsedDocument(
        sections=[ParsedSection(text="   "), ParsedSection(text="有效内容")],
        parser_name="test",
    )

    chunks = TextChunker(chunk_size=50, chunk_overlap=5).chunk(document)

    assert len(chunks) == 1
    assert chunks[0].content == "有效内容"


def test_hard_cut_when_no_boundary() -> None:
    chunks = TextChunker(chunk_size=50, chunk_overlap=0).chunk(_document("A" * 130))

    assert [len(chunk.content) for chunk in chunks] == [50, 50, 30]


def test_offsets_are_traceable() -> None:
    text = "第一段。\n\n第二段。"
    chunks = TextChunker(chunk_size=200, chunk_overlap=0).chunk(_document(text))

    chunk = chunks[0]
    assert text[chunk.start_offset : chunk.end_offset] == chunk.content


def test_invalid_chunk_settings() -> None:
    with pytest.raises(ValueError):
        TextChunker(chunk_size=0, chunk_overlap=0)
    with pytest.raises(ValueError):
        TextChunker(chunk_size=100, chunk_overlap=100)
    with pytest.raises(ValueError):
        TextChunker(chunk_size=100, chunk_overlap=-1)
