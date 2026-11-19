"""混合检索与 RRF 融合测试。"""

from collections.abc import Iterable
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session, sessionmaker

from enterprise_knowledge_agent.knowledge.exceptions import VectorStoreError
from enterprise_knowledge_agent.knowledge.retrieval import HybridRetriever
from enterprise_knowledge_agent.knowledge.vector_store import VectorHit
from enterprise_knowledge_agent.models.document import Document
from enterprise_knowledge_agent.models.document_chunk import DocumentChunk
from enterprise_knowledge_agent.models.enums import DocumentStatus
from tests.fakes import FakeEmbeddingProvider


def _add_document(
    session: Session,
    *,
    code: str,
    title: str,
    category: str,
    contents: list[str],
    department: str = "IT",
) -> list[str]:
    document = Document(
        document_code=code,
        title=title,
        original_filename=f"{code}.md",
        stored_filename=f"{code}.md",
        storage_path=f"uploads/{code}.md",
        file_extension=".md",
        file_size=100,
        content_sha256=uuid4().hex * 2,
        category=category,
        department=department,
        version="1.0",
        tags=[],
        status=DocumentStatus.READY,
        chunk_count=len(contents),
        char_count=sum(len(content) for content in contents),
    )
    session.add(document)
    session.flush()
    uids: list[str] = []
    for index, content in enumerate(contents):
        uid = f"doc-{document.id}-chunk-{index:04d}"
        uids.append(uid)
        session.add(
            DocumentChunk(
                document_id=document.id,
                chunk_uid=uid,
                chunk_index=index,
                content=content,
                char_count=len(content),
                heading=None,
                page_number=index + 1,
                start_offset=0,
                end_offset=len(content),
            )
        )
    session.commit()
    return uids


class StubVectorStore:
    collection_name = "stub"

    def __init__(
        self,
        hits: Iterable[VectorHit] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.hits = list(hits or [])
        self.error = error
        self.last_where: dict[str, Any] | None = None

    def query(
        self,
        embedding: list[float],
        top_k: int,
        *,
        where: dict[str, Any] | None = None,
    ) -> list[VectorHit]:
        self.last_where = where
        if self.error is not None:
            raise self.error
        return self.hits[:top_k]


def _hit(uid: str, distance: float) -> VectorHit:
    return VectorHit(uid, distance, {}, "")


def _retriever(store: StubVectorStore, min_similarity: float = 0.3) -> HybridRetriever:
    return HybridRetriever(
        FakeEmbeddingProvider(),
        store,  # type: ignore[arg-type]
        rrf_k=60,
        candidate_multiplier=3,
        min_similarity=min_similarity,
    )


def test_rrf_keeps_semantic_and_keyword_ranks(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        vpn_uid = _add_document(
            session,
            code="KB-0001",
            title="VPN 故障",
            category="VPN",
            contents=["VPN 连接失败时检查网络和账号。"],
        )[0]
        printer_uid = _add_document(
            session,
            code="KB-0002",
            title="打印机故障",
            category="PRINTER",
            contents=["打印机卡纸时打开后盖取出纸张。"],
        )[0]
        store = StubVectorStore([_hit(vpn_uid, 0.1), _hit(printer_uid, 0.4)])

        outcome = _retriever(store).search(session, "VPN 无法连接", top_k=5)

    assert outcome.status == "ok"
    assert outcome.semantic_candidates == 2
    assert outcome.keyword_candidates >= 1
    first, second = outcome.results[0], outcome.results[1]
    assert first.chunk_uid == vpn_uid
    assert first.semantic_rank == 1
    assert first.keyword_rank == 1
    assert first.fused_rank == 1
    assert first.citation == "[KB-0001#chunk-0000]"
    assert first.semantic_similarity is not None
    assert first.rrf_score == 1 / 61 + 1 / 61
    assert second.semantic_rank == 2
    assert second.keyword_rank is None


def test_semantic_only_result_has_no_keyword_rank(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        uid = _add_document(
            session,
            code="KB-0001",
            title="网络",
            category="NETWORK",
            contents=["完全无关的文本内容。"],
        )[0]
        outcome = _retriever(StubVectorStore([_hit(uid, 0.2)])).search(session, "量子计算", top_k=3)

    assert outcome.status == "ok"
    assert outcome.results[0].semantic_rank == 1
    assert outcome.results[0].keyword_rank is None


def test_keyword_only_result_marks_low_confidence(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        uid = _add_document(
            session,
            code="KB-0001",
            title="VPN",
            category="VPN",
            contents=["VPN 连接失败时检查客户端。"],
        )[0]
        outcome = _retriever(StubVectorStore([])).search(session, "VPN 连接", top_k=3)

    assert outcome.status == "low_confidence"
    assert outcome.results[0].chunk_uid == uid
    assert outcome.results[0].semantic_rank is None
    assert outcome.results[0].keyword_rank == 1


def test_degraded_when_vector_store_fails(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _add_document(
            session,
            code="KB-0001",
            title="VPN",
            category="VPN",
            contents=["VPN 连接失败时检查客户端。"],
        )
        outcome = _retriever(StubVectorStore(error=VectorStoreError("chroma down"))).search(
            session, "VPN 连接", top_k=3
        )

    assert outcome.status == "degraded"
    assert outcome.semantic_available is False
    assert "降级" in (outcome.note or "")
    assert outcome.results


def test_low_similarity_marks_low_confidence(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        uid = _add_document(
            session,
            code="KB-0001",
            title="VPN",
            category="VPN",
            contents=["VPN 连接失败时检查客户端。"],
        )[0]
        outcome = _retriever(StubVectorStore([_hit(uid, 0.95)])).search(session, "VPN", top_k=3)

    assert outcome.status == "low_confidence"
    assert "低于阈值" in (outcome.note or "")


def test_no_results_on_empty_database(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        outcome = _retriever(StubVectorStore([])).search(session, "VPN", top_k=3)

    assert outcome.status == "no_results"
    assert outcome.results == []


def test_empty_query_does_not_embed(
    session_factory: sessionmaker[Session],
) -> None:
    embedder = FakeEmbeddingProvider()
    retriever = HybridRetriever(embedder, StubVectorStore())  # type: ignore[arg-type]
    with session_factory() as session:
        outcome = retriever.search(session, "   ", top_k=3)

    assert outcome.status == "no_results"
    assert embedder.calls == []


def test_filters_are_applied_to_chroma_and_keyword(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        vpn_uid = _add_document(
            session,
            code="KB-0001",
            title="VPN",
            category="VPN",
            contents=["VPN 连接失败。"],
        )[0]
        _add_document(
            session,
            code="KB-0002",
            title="打印机",
            category="PRINTER",
            contents=["打印机卡纸。"],
        )
        store = StubVectorStore([_hit(vpn_uid, 0.2)])
        outcome = _retriever(store).search(
            session, "VPN 连接", top_k=5, category="VPN", department="IT"
        )

    assert store.last_where == {"category": "VPN", "department": "IT"}
    assert [result.document_code for result in outcome.results] == ["KB-0001"]
