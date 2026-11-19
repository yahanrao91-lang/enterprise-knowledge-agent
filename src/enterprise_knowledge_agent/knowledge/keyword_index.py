"""关键词检索通道：jieba 分词 + BM25。"""

import re
from dataclasses import dataclass

import jieba
import numpy as np
from rank_bm25 import BM25Plus

_TOKEN_PATTERN = re.compile(r"[0-9a-zA-Z一-鿿]+")
_STOPWORDS = frozenset(
    {
        "的",
        "了",
        "是",
        "在",
        "和",
        "与",
        "及",
        "或",
        "我",
        "我们",
        "你",
        "您",
        "他",
        "她",
        "它",
        "这",
        "那",
        "怎么",
        "如何",
        "什么",
        "为什么",
        "可以",
        "需要",
        "应该",
        "一个",
        "如果",
        "但是",
        "the",
        "a",
        "an",
        "is",
        "are",
        "to",
        "of",
        "and",
        "or",
        "how",
        "what",
    }
)


@dataclass(frozen=True)
class KeywordChunk:
    """BM25 索引中的一条文本块。"""

    chunk_uid: str
    content: str
    heading: str | None


@dataclass(frozen=True)
class KeywordHit:
    chunk_uid: str
    score: float
    rank: int


def tokenize(text: str) -> list[str]:
    """jieba 搜索模式分词，过滤标点与常见停用词。"""
    tokens: list[str] = []
    for raw in jieba.lcut_for_search(text.lower()):
        token = raw.strip()
        if not token or token in _STOPWORDS:
            continue
        if _TOKEN_PATTERN.fullmatch(token):
            tokens.append(token)
    return tokens


class BM25KeywordIndex:
    """进程内 BM25 索引；由调用方按过滤条件从 SQLite 构建。"""

    def __init__(self, chunks: list[KeywordChunk]) -> None:
        self.chunks = chunks
        self._corpus = [tokenize(f"{chunk.heading or ''} {chunk.content}") for chunk in chunks]
        # BM25Plus 在极小语料下仍能给出非零分数（BM25Okapi 对高频词 idf 会为 0）
        self._bm25 = BM25Plus(self._corpus) if any(self._corpus) else None

    def search(self, query: str, top_n: int) -> list[KeywordHit]:
        if self._bm25 is None or not self.chunks:
            return []
        query_tokens = tokenize(query)
        if not query_tokens:
            return []
        query_set = set(query_tokens)
        scores = np.asarray(self._bm25.get_scores(query_tokens), dtype=np.float64)
        order = np.argsort(-scores, kind="stable")
        hits: list[KeywordHit] = []
        for index in order:
            position = int(index)
            score = float(scores[position])
            if score <= 0:
                break
            # BM25Plus 会给未命中文档一个 delta 基线分；这里要求至少一个查询词命中
            if not query_set.intersection(self._corpus[position]):
                continue
            hits.append(
                KeywordHit(
                    chunk_uid=self.chunks[position].chunk_uid,
                    score=score,
                    rank=len(hits) + 1,
                )
            )
            if len(hits) >= top_n:
                break
        return hits
