"""jieba + BM25 关键词通道测试。"""

from enterprise_knowledge_agent.knowledge.keyword_index import (
    BM25KeywordIndex,
    KeywordChunk,
    tokenize,
)


def _index() -> BM25KeywordIndex:
    return BM25KeywordIndex(
        [
            KeywordChunk("c1", "VPN 客户端无法连接，检查网络与账号。", "VPN 故障"),
            KeywordChunk("c2", "Wi-Fi 无法连接，请重启无线网卡。", "Wi-Fi 故障"),
            KeywordChunk("c3", "打印机卡纸处理步骤。", "打印机"),
        ]
    )


def test_tokenize_filters_punctuation_and_stopwords() -> None:
    tokens = tokenize("VPN 的连接怎么处理？")

    assert "vpn" in tokens
    assert "的" not in tokens
    assert "怎么" not in tokens
    assert "？" not in tokens


def test_search_ranks_matching_chunk_first() -> None:
    hits = _index().search("VPN 连不上", top_n=3)

    assert hits
    assert hits[0].chunk_uid == "c1"
    assert hits[0].rank == 1
    assert hits[0].score > 0


def test_search_excludes_chunks_without_query_terms() -> None:
    hits = _index().search("打印机卡纸", top_n=3)

    assert [hit.chunk_uid for hit in hits] == ["c3"]


def test_search_returns_empty_for_unknown_terms() -> None:
    assert _index().search("量子计算", top_n=3) == []
    assert _index().search("", top_n=3) == []


def test_empty_index_and_stopword_only_query() -> None:
    assert BM25KeywordIndex([]).search("VPN", top_n=3) == []
    assert _index().search("的了是", top_n=3) == []


def test_heading_is_indexed() -> None:
    index = BM25KeywordIndex([KeywordChunk("c1", "具体步骤略。", "邮箱密码重置")])

    hits = index.search("邮箱密码", top_n=3)

    assert [hit.chunk_uid for hit in hits] == ["c1"]
