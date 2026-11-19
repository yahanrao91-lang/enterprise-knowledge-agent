"""混合检索：向量召回 + BM25 召回 + RRF 融合。

RRF 只使用各通道的排名，不把 BM25 分数混入 Chroma 的 cosine distance。
每个结果保留 semantic_rank / keyword_rank，便于解释融合来源。
"""

import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.knowledge.embedding import EmbeddingProvider
from enterprise_knowledge_agent.knowledge.exceptions import VectorStoreError
from enterprise_knowledge_agent.knowledge.keyword_index import BM25KeywordIndex, KeywordChunk
from enterprise_knowledge_agent.knowledge.vector_store import KnowledgeVectorStore
from enterprise_knowledge_agent.models.document import Document
from enterprise_knowledge_agent.models.document_chunk import DocumentChunk
from enterprise_knowledge_agent.models.enums import DocumentStatus

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetrievalResult:
    document_id: int
    document_code: str
    document_title: str
    filename: str
    chunk_id: int
    chunk_uid: str
    chunk_index: int
    heading: str | None
    page_number: int | None
    content: str
    semantic_rank: int | None
    keyword_rank: int | None
    fused_rank: int
    semantic_distance: float | None
    semantic_similarity: float | None
    rrf_score: float
    citation: str


@dataclass(frozen=True)
class RetrievalOutcome:
    results: list[RetrievalResult] = field(default_factory=list)
    status: str = "ok"
    semantic_available: bool = True
    note: str | None = None
    semantic_candidates: int = 0
    keyword_candidates: int = 0


def build_citation(document_code: str, chunk_index: int) -> str:
    """稳定引用格式：[KB-0001#chunk-0003]。"""
    return f"[{document_code}#chunk-{chunk_index:04d}]"


class HybridRetriever:
    """两路召回 + Reciprocal Rank Fusion（k 默认 60）。"""

    def __init__(
        self,
        embedder: EmbeddingProvider,
        vector_store: KnowledgeVectorStore,
        *,
        rrf_k: int = 60,
        candidate_multiplier: int = 3,
        min_similarity: float = 0.30,
    ) -> None:
        self.embedder = embedder
        self.vector_store = vector_store
        self.rrf_k = rrf_k
        self.candidate_multiplier = candidate_multiplier
        self.min_similarity = min_similarity

    def search(
        self,
        db: Session,
        query: str,
        *,
        top_k: int = 5,
        category: str | None = None,
        department: str | None = None,
    ) -> RetrievalOutcome:
        query = query.strip()
        if not query:
            return RetrievalOutcome(status="no_results", note="检索问题为空")

        candidate_k = max(top_k * self.candidate_multiplier, top_k)
        where = {
            key: value
            for key, value in (("category", category), ("department", department))
            if value
        }

        semantic_available = True
        semantic_note: str | None = None
        semantic_hits = []
        try:
            query_embedding = self.embedder.embed_query(query)
            semantic_hits = self.vector_store.query(query_embedding, candidate_k, where=where)
        except VectorStoreError as exc:
            semantic_available = False
            semantic_note = f"语义检索不可用，已降级为关键词检索：{exc}"
            logger.warning("语义检索降级: %s", exc)

        chunks = self._load_ready_chunks(db, category=category, department=department)
        chunk_map = {chunk.chunk_uid: (chunk, document) for chunk, document in chunks}
        keyword_hits = BM25KeywordIndex(
            [
                KeywordChunk(
                    chunk_uid=chunk.chunk_uid,
                    content=chunk.content,
                    heading=chunk.heading,
                )
                for chunk, _document in chunks
            ]
        ).search(query, candidate_k)

        semantic_ranks = {
            hit.chunk_uid: (rank, hit)
            for rank, hit in enumerate(semantic_hits, start=1)
            if hit.chunk_uid in chunk_map
        }
        keyword_ranks = {
            hit.chunk_uid: (rank, hit)
            for rank, hit in enumerate(keyword_hits, start=1)
            if hit.chunk_uid in chunk_map
        }

        fused_uids = set(semantic_ranks) | set(keyword_ranks)
        scored: list[tuple[float, str]] = []
        for chunk_uid in fused_uids:
            score = 0.0
            if chunk_uid in semantic_ranks:
                score += 1.0 / (self.rrf_k + semantic_ranks[chunk_uid][0])
            if chunk_uid in keyword_ranks:
                score += 1.0 / (self.rrf_k + keyword_ranks[chunk_uid][0])
            scored.append((score, chunk_uid))

        def sort_key(item: tuple[float, str]) -> tuple[float, float, float, str]:
            score, chunk_uid = item
            semantic_rank = semantic_ranks.get(chunk_uid, (10**9, None))[0]
            keyword_rank = keyword_ranks.get(chunk_uid, (10**9, None))[0]
            return (-score, semantic_rank, keyword_rank, chunk_uid)

        scored.sort(key=sort_key)
        results: list[RetrievalResult] = []
        for fused_rank, (score, chunk_uid) in enumerate(scored[:top_k], start=1):
            chunk, document = chunk_map[chunk_uid]
            semantic_entry = semantic_ranks.get(chunk_uid)
            keyword_entry = keyword_ranks.get(chunk_uid)
            semantic_distance = semantic_entry[1].distance if semantic_entry else None
            semantic_similarity = (
                max(0.0, min(1.0, 1.0 - semantic_distance))
                if semantic_distance is not None
                else None
            )
            results.append(
                RetrievalResult(
                    document_id=document.id,
                    document_code=document.document_code,
                    document_title=document.title,
                    filename=document.original_filename,
                    chunk_id=chunk.id,
                    chunk_uid=chunk.chunk_uid,
                    chunk_index=chunk.chunk_index,
                    heading=chunk.heading,
                    page_number=chunk.page_number,
                    content=chunk.content,
                    semantic_rank=semantic_entry[0] if semantic_entry else None,
                    keyword_rank=keyword_entry[0] if keyword_entry else None,
                    fused_rank=fused_rank,
                    semantic_distance=semantic_distance,
                    semantic_similarity=semantic_similarity,
                    rrf_score=score,
                    citation=build_citation(document.document_code, chunk.chunk_index),
                )
            )

        if not semantic_available:
            status = "degraded"
            note = semantic_note
        elif not results:
            status = "no_results"
            note = "未检索到相关文本块"
        elif not semantic_ranks:
            status = "low_confidence"
            note = "语义通道未命中，结果仅来自关键词召回"
        else:
            best_similarity = max(result.semantic_similarity or 0.0 for result in results)
            if best_similarity < self.min_similarity:
                status = "low_confidence"
                note = (
                    f"最高语义相似度 {best_similarity:.3f} 低于阈值 "
                    f"{self.min_similarity:.2f}，结果可能不相关"
                )
            else:
                status = "ok"
                note = None

        return RetrievalOutcome(
            results=results,
            status=status,
            semantic_available=semantic_available,
            note=note,
            semantic_candidates=len(semantic_ranks),
            keyword_candidates=len(keyword_ranks),
        )

    def _load_ready_chunks(
        self,
        db: Session,
        *,
        category: str | None,
        department: str | None,
    ) -> list[tuple[DocumentChunk, Document]]:
        statement = (
            select(DocumentChunk, Document)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(Document.status == DocumentStatus.READY)
        )
        if category:
            statement = statement.where(Document.category == category)
        if department:
            statement = statement.where(Document.department == department)
        rows: list[Any] = list(db.execute(statement).all())
        return [(row[0], row[1]) for row in rows]
