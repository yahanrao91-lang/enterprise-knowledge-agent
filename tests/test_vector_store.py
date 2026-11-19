"""Chroma 向量库封装测试（临时内存/临时目录）。"""

from pathlib import Path
from uuid import uuid4

import chromadb
import pytest

from enterprise_knowledge_agent.knowledge.exceptions import VectorStoreError
from enterprise_knowledge_agent.knowledge.vector_store import (
    KnowledgeVectorStore,
    VectorRecord,
)


def _store() -> KnowledgeVectorStore:
    return KnowledgeVectorStore(
        Path("unused"),
        collection_name=f"test_{uuid4().hex}",
        client=chromadb.EphemeralClient(),
    )


def _records() -> list[VectorRecord]:
    return [
        VectorRecord("doc-1-chunk-0000", 0, "VPN 连接失败", "VPN", 1),
        VectorRecord("doc-1-chunk-0001", 1, "Wi-Fi 无法连接", "WiFi", None),
    ]


def _upsert(store: KnowledgeVectorStore, records=None, document_id: int = 1) -> None:
    store.upsert_document_chunks(
        document_id=document_id,
        document_code=f"KB-{document_id:04d}",
        document_title="测试文档",
        filename="test.md",
        category="IT",
        department="IT",
        version="1.0",
        records=records or _records(),
        embeddings=[[1.0, 0.0], [0.0, 1.0]][: len(records or _records())],
    )


def test_upsert_and_query() -> None:
    store = _store()
    _upsert(store)

    hits = store.query([1.0, 0.0], top_k=2)

    assert store.count() == 2
    assert [hit.chunk_uid for hit in hits] == ["doc-1-chunk-0000", "doc-1-chunk-0001"]
    assert hits[0].distance < hits[1].distance
    assert hits[0].metadata["category"] == "IT"
    assert hits[0].content == "VPN 连接失败"


def test_query_with_metadata_filter() -> None:
    store = _store()
    _upsert(store)

    hits = store.query([1.0, 0.0], top_k=2, where={"document_id": 99})
    other = store.query([1.0, 0.0], top_k=2, where={"category": "IT"})

    assert hits == []
    assert len(other) == 2


def test_empty_collection_returns_empty() -> None:
    assert _store().query([1.0, 0.0], top_k=5) == []


def test_upsert_is_idempotent() -> None:
    store = _store()
    _upsert(store)
    _upsert(store)

    assert store.count() == 2
    assert len(store.list_ids_for_document(1)) == 2


def test_delete_by_document_and_ids() -> None:
    store = _store()
    _upsert(store)
    store.delete_by_ids(["doc-1-chunk-0001"])
    assert store.list_ids_for_document(1) == ["doc-1-chunk-0000"]

    store.delete_by_document(1)
    assert store.count() == 0
    store.delete_by_ids([])


def test_list_all_ids() -> None:
    store = _store()
    _upsert(store)

    assert sorted(store.list_all_ids()) == ["doc-1-chunk-0000", "doc-1-chunk-0001"]


def test_record_embedding_length_mismatch() -> None:
    store = _store()
    with pytest.raises(VectorStoreError):
        store.upsert_document_chunks(
            document_id=1,
            document_code="KB-0001",
            document_title="x",
            filename="x.md",
            category="IT",
            department="IT",
            version="1.0",
            records=_records(),
            embeddings=[[1.0, 0.0]],
        )


def test_client_initialization_failure_is_wrapped() -> None:
    class BrokenClient:
        def get_or_create_collection(self, *args: object, **kwargs: object) -> None:
            raise RuntimeError("chroma down")

    store = KnowledgeVectorStore(Path("unused"), "broken", client=BrokenClient())

    with pytest.raises(VectorStoreError):
        store.count()


def test_persistent_store_survives_reopen(tmp_path: Path) -> None:
    path = tmp_path / "chroma"
    name = f"persist_{uuid4().hex}"
    first = KnowledgeVectorStore(path, name)
    _upsert(first)

    second = KnowledgeVectorStore(path, name)

    assert second.count() == 2
    assert sorted(second.list_all_ids()) == ["doc-1-chunk-0000", "doc-1-chunk-0001"]
