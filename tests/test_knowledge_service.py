"""知识文档生命周期服务测试。"""

from pathlib import Path

import pytest
import sqlalchemy
from reportlab.pdfgen import canvas
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from enterprise_knowledge_agent.knowledge.exceptions import (
    ConsistencyError,
    DocumentNotFoundError,
    DocumentParseError,
    EmbeddingError,
    FileTooLargeError,
    KnowledgeError,
    KnowledgePersistenceError,
    ScannedPdfError,
    UnsupportedFileTypeError,
    VectorStoreError,
)
from enterprise_knowledge_agent.knowledge.service import KnowledgeService
from enterprise_knowledge_agent.models.document import Document
from enterprise_knowledge_agent.models.document_chunk import DocumentChunk
from enterprise_knowledge_agent.models.enums import DocumentStatus
from tests.conftest import KnowledgeEnv
from tests.fakes import FailingEmbeddingProvider

VPN_DOC = """# VPN 连接失败排查

## 检查网络
确认公司网络正常，尝试访问内网门户。

## 检查客户端
升级 VPN 客户端并检查账号状态。

## 仍需帮助
提交工单并附上错误截图。
""".encode()


def _upload(service: KnowledgeService, content: bytes = VPN_DOC, **overrides):
    options = {
        "filename": "vpn.md",
        "content": content,
        "title": "VPN 排查",
        "category": "VPN",
        "department": "IT",
    }
    options.update(overrides)
    return service.ingest_upload(**options)


def _blank_pdf(path: Path) -> bytes:
    pdf = canvas.Canvas(str(path))
    pdf.showPage()
    pdf.save()
    return path.read_bytes()


def test_ingest_creates_ready_document(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        outcome = _upload(service)

        assert outcome.duplicate is False
        document = outcome.document
        assert document.status == DocumentStatus.READY
        assert document.document_code == "KB-0001"
        assert document.chunk_count >= 3
        assert document.parser_name == "markdown"
        assert document.indexed_at is not None
        path = knowledge_env.upload_dir / document.stored_filename
        assert path.is_file()
        assert path.read_bytes() == VPN_DOC
        assert document.content_sha256


def test_duplicate_content_not_reindexed(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        first = _upload(service)
        vector_count = knowledge_env.vector_store.count()
        second = _upload(service, filename="copy.md", title="副本")

        assert second.duplicate is True
        assert second.document.id == first.document.id
        assert len(list(knowledge_env.upload_dir.glob("*.md"))) == 1
        assert knowledge_env.vector_store.count() == vector_count


def test_same_filename_different_content_not_overwritten(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        first = _upload(service)
        second = _upload(service, content=VPN_DOC + b"\nextra")
        session.expire_all()

        documents = session.scalars(select(Document).order_by(Document.id)).all()
        assert len(documents) == 2
        assert documents[0].original_filename == documents[1].original_filename == "vpn.md"
        assert documents[0].stored_filename != documents[1].stored_filename
        assert first.document.id != second.document.id


def test_parse_failure_is_recorded(
    knowledge_env: KnowledgeEnv,
    session_factory: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    content = _blank_pdf(tmp_path / "scan.pdf")
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        with pytest.raises(ScannedPdfError):
            _upload(service, filename="scan.pdf", content=content)

        document = session.scalar(select(Document))
        assert document is not None
        assert document.status == DocumentStatus.FAILED
        assert "OCR" in (document.error_message or "")
        assert knowledge_env.vector_store.count() == 0


def test_embedding_failure_marks_document_failed(
    knowledge_env: KnowledgeEnv,
    session_factory: sessionmaker[Session],
) -> None:
    failing = FailingEmbeddingProvider(dimension=64)
    with session_factory() as session:
        service = KnowledgeService(
            session,
            failing,
            knowledge_env.vector_store,
            upload_dir=knowledge_env.upload_dir,
            project_root=knowledge_env.upload_dir.parent,
            max_upload_bytes=4096,
        )
        with pytest.raises(EmbeddingError):
            _upload(service)
        document = session.scalar(select(Document))
        assert document is not None
        assert document.status == DocumentStatus.FAILED
        assert "Embedding" in (document.error_message or "")
        assert knowledge_env.vector_store.count() == 0


def test_vector_store_failure_marks_document_failed(
    knowledge_env: KnowledgeEnv,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(**kwargs):
        raise VectorStoreError("chroma down")

    monkeypatch.setattr(knowledge_env.vector_store, "upsert_document_chunks", _boom)
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        with pytest.raises(VectorStoreError):
            _upload(service)
        document = session.scalar(select(Document))
        assert document is not None
        assert document.status == DocumentStatus.FAILED


def test_reindex_document(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        document = _upload(service).document
        old_uids = [chunk.chunk_uid for chunk in document.chunks]

        reindexed = service.reindex_document(document.id)
        new_chunks = session.scalars(
            select(DocumentChunk).where(DocumentChunk.document_id == document.id)
        ).all()

        assert reindexed.status == DocumentStatus.READY
        assert reindexed.chunk_count == len(new_chunks)
        assert [chunk.chunk_uid for chunk in new_chunks] == old_uids
        assert knowledge_env.vector_store.count() == len(new_chunks)


def test_reindex_missing_file_fails(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        document = _upload(service).document
        (knowledge_env.upload_dir / document.stored_filename).unlink()

        with pytest.raises(DocumentParseError):
            service.reindex_document(document.id)
        session.refresh(document)
        assert document.status == DocumentStatus.FAILED


def test_delete_document_removes_all_stores(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        document = _upload(service).document
        path = knowledge_env.upload_dir / document.stored_filename

        outcome = service.delete_document(document.id)

        assert outcome.chunks_deleted == document.chunk_count
        assert outcome.file_deleted is True
        assert not path.exists()
        assert session.get(Document, document.id) is None
        assert session.scalars(select(DocumentChunk)).all() == []
        assert knowledge_env.vector_store.count() == 0
        with pytest.raises(DocumentNotFoundError):
            service.delete_document(document.id)


def test_delete_aborts_when_vector_delete_fails(
    knowledge_env: KnowledgeEnv,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        document = _upload(service).document

        def _boom(document_id: int) -> None:
            raise VectorStoreError("cannot delete vectors")

        monkeypatch.setattr(knowledge_env.vector_store, "delete_by_document", _boom)
        with pytest.raises(ConsistencyError):
            service.delete_document(document.id)

        session.expire_all()
        assert session.get(Document, document.id) is not None


def test_delete_database_failure_restores_vectors(
    knowledge_env: KnowledgeEnv,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        document = _upload(service).document
        expected_vectors = document.chunk_count

        def _boom(instance: object) -> None:
            raise sqlalchemy.exc.SQLAlchemyError("commit broken")

        monkeypatch.setattr(session, "delete", _boom)
        with pytest.raises(KnowledgePersistenceError):
            service.delete_document(document.id)

        session.expire_all()
        assert session.get(Document, document.id) is not None
        assert knowledge_env.vector_store.count() == expected_vectors


def test_list_documents_filters_and_pagination(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        _upload(service)
        _upload(
            service,
            filename="printer.md",
            content="# 打印机\n\n卡纸处理。".encode(),
            category="PRINTER",
            department="ADMIN",
        )

        all_items, total = service.list_documents()
        vpn_items, vpn_total = service.list_documents(category="vpn", department="it")
        ready_items, ready_total = service.list_documents(status=DocumentStatus.READY)
        page, page_total = service.list_documents(limit=1, offset=1)

        assert total == 2
        assert vpn_total == 1
        assert vpn_items[0].category == "VPN"
        assert ready_total == 2
        assert len(ready_items) == 2
        assert page_total == 2
        assert len(page) == 1
        assert all_items[0].id > all_items[1].id


def test_stats_and_integrity_healthy(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        _upload(service)

        stats = service.stats()
        report = service.integrity_check()

        assert stats["total_documents"] == 1
        assert stats["ready_documents"] == 1
        assert stats["total_chunks"] == report["chunk_count"]
        assert stats["vector_count"] == stats["total_chunks"]
        assert stats["categories"] == {"VPN": 1}
        assert report["healthy"] is True


def test_integrity_detects_orphan_and_missing_vectors(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        document = _upload(service).document
        collection = knowledge_env.vector_store._ensure_collection()
        collection.upsert(
            ids=["orphan-vector"],
            embeddings=[[1.0] + [0.0] * 63],
            documents=["orphan"],
            metadatas=[{"document_id": 999}],
        )
        knowledge_env.vector_store.delete_by_ids([document.chunks[0].chunk_uid])

        report = service.integrity_check()

        assert report["healthy"] is False
        assert report["orphan_vector_ids"] == ["orphan-vector"]
        assert report["missing_vector_count"] == 1
        assert str(document.id) in report["missing_vectors"]


def test_integrity_detects_missing_file_and_count_mismatch(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        document = _upload(service).document
        (knowledge_env.upload_dir / document.stored_filename).unlink()
        document.chunk_count += 1
        session.commit()

        report = service.integrity_check()

        assert report["missing_file_document_ids"] == [document.id]
        assert report["chunk_count_mismatch_document_ids"] == [document.id]


def test_integrity_reports_failed_documents(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    failing = FailingEmbeddingProvider(dimension=64)
    with session_factory() as session:
        service = KnowledgeService(
            session,
            failing,
            knowledge_env.vector_store,
            upload_dir=knowledge_env.upload_dir,
            project_root=knowledge_env.upload_dir.parent,
        )
        with pytest.raises(EmbeddingError):
            _upload(service)
        report = service.integrity_check()

    assert report["healthy"] is False
    assert len(report["failed_document_ids"]) == 1


def test_filename_traversal_is_sanitized(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        document = _upload(service, filename="../../etc/evil.md").document

        assert document.original_filename == "evil.md"
        assert (knowledge_env.upload_dir / document.stored_filename).is_file()
        assert not (knowledge_env.upload_dir.parent / "etc").exists()


def test_ingest_validation_errors(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        with pytest.raises(UnsupportedFileTypeError):
            _upload(service, filename="payload.exe")
        with pytest.raises(FileTooLargeError):
            _upload(service, content=b"x" * 5000)
        with pytest.raises(DocumentParseError):
            _upload(service, content=b"")
        assert session.scalars(select(Document)).all() == []


def test_explicit_document_code_is_respected(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        outcome = _upload(service, document_code="kb-2001")
        assert outcome.document.document_code == "KB-2001"

        with pytest.raises(KnowledgeError):
            _upload(
                service,
                content=VPN_DOC + b"\nsecond",
                document_code="not-a-code",
            )
        with pytest.raises(KnowledgePersistenceError):
            _upload(
                service,
                content=VPN_DOC + b"\nconflict",
                document_code="KB-2001",
            )


def test_get_document_with_chunks(
    knowledge_env: KnowledgeEnv, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        service = knowledge_env.service_factory(session)
        document = _upload(service).document

        loaded = service.get_document(document.id, with_chunks=True)

        assert len(loaded.chunks) == loaded.chunk_count
        with pytest.raises(DocumentNotFoundError):
            service.get_document(9999)
