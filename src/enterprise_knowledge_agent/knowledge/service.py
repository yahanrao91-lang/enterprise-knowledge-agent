"""知识文档生命周期服务。

SQLite 是文档与 chunk 的事实来源，Chroma 保存可重建的向量索引。
两者不具备跨存储原子事务能力，因此删除/重建使用“先向量、后数据库”
的顺序，并在数据库失败时尽力补偿；integrity 接口用于发现残留不一致。
"""

import logging
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.core.config import PROJECT_ROOT, get_settings
from enterprise_knowledge_agent.core.time import utcnow
from enterprise_knowledge_agent.knowledge.chunking import TextChunker
from enterprise_knowledge_agent.knowledge.embedding import EmbeddingProvider
from enterprise_knowledge_agent.knowledge.exceptions import (
    ConsistencyError,
    DocumentNotFoundError,
    DocumentParseError,
    DocumentStateError,
    EmbeddingError,
    FileTooLargeError,
    KnowledgeError,
    KnowledgePersistenceError,
    VectorStoreError,
)
from enterprise_knowledge_agent.knowledge.parsing.base import (
    ensure_allowed_extension,
    parse_document,
)
from enterprise_knowledge_agent.knowledge.retrieval import HybridRetriever, RetrievalOutcome
from enterprise_knowledge_agent.knowledge.utils import (
    is_within_directory,
    sanitize_filename,
    sha256_bytes,
)
from enterprise_knowledge_agent.knowledge.vector_store import (
    KnowledgeVectorStore,
    VectorRecord,
)
from enterprise_knowledge_agent.models.document import Document
from enterprise_knowledge_agent.models.document_chunk import DocumentChunk
from enterprise_knowledge_agent.models.enums import DocumentStatus

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IngestOutcome:
    document: Document
    duplicate: bool


@dataclass(frozen=True)
class DeleteOutcome:
    document_id: int
    document_code: str
    chunks_deleted: int
    file_deleted: bool
    warnings: list[str] = field(default_factory=list)


class KnowledgeService:
    """文档上传、索引、重索引、删除、检索、统计与一致性检查。"""

    def __init__(
        self,
        db: Session,
        embedder: EmbeddingProvider,
        vector_store: KnowledgeVectorStore,
        *,
        upload_dir: Path | None = None,
        project_root: Path | None = None,
        chunk_size: int | None = None,
        chunk_overlap: int | None = None,
        max_upload_bytes: int | None = None,
        rrf_k: int | None = None,
        candidate_multiplier: int | None = None,
        min_similarity: float | None = None,
        default_top_k: int | None = None,
        max_top_k: int | None = None,
    ) -> None:
        cfg = get_settings()
        self.db = db
        self.embedder = embedder
        self.vector_store = vector_store
        self.upload_dir = Path(upload_dir or cfg.knowledge_upload_dir)
        self.project_root = Path(project_root or PROJECT_ROOT)
        self.chunker = TextChunker(
            chunk_size or cfg.chunk_size,
            chunk_overlap if chunk_overlap is not None else cfg.chunk_overlap,
        )
        self.max_upload_bytes = max_upload_bytes or cfg.upload_max_bytes
        self.default_top_k = default_top_k or cfg.search_default_top_k
        self.max_top_k = max_top_k or cfg.search_max_top_k
        self.retriever = HybridRetriever(
            embedder,
            vector_store,
            rrf_k=rrf_k or cfg.rrf_k,
            candidate_multiplier=candidate_multiplier or cfg.search_candidate_multiplier,
            min_similarity=(
                min_similarity if min_similarity is not None else cfg.retrieval_min_similarity
            ),
        )

    # ------------------------------------------------------------------ 查询
    def get_document(self, document_id: int, *, with_chunks: bool = False) -> Document:
        document = self.db.get(Document, document_id)
        if document is None:
            raise DocumentNotFoundError(document_id)
        if with_chunks:
            _ = document.chunks
        return document

    def list_documents(
        self,
        *,
        status: DocumentStatus | None = None,
        category: str | None = None,
        department: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Document], int]:
        conditions = []
        if status is not None:
            conditions.append(Document.status == status)
        if category:
            conditions.append(Document.category == category.upper())
        if department:
            conditions.append(Document.department == department.upper())

        count_statement = select(func.count()).select_from(Document)
        statement = select(Document)
        if conditions:
            count_statement = count_statement.where(*conditions)
            statement = statement.where(*conditions)
        total = int(self.db.scalar(count_statement) or 0)
        items = list(
            self.db.scalars(
                statement.order_by(Document.created_at.desc(), Document.id.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        return items, total

    # ------------------------------------------------------------------ 入库
    def ingest_upload(
        self,
        *,
        filename: str,
        content: bytes,
        title: str | None = None,
        category: str = "OTHER",
        department: str = "ALL",
        version: str = "1.0",
        source: str | None = None,
        tags: list[str] | None = None,
        document_code: str | None = None,
    ) -> IngestOutcome:
        requested_code = self._normalize_requested_code(document_code)
        safe_name = sanitize_filename(filename)
        extension = ensure_allowed_extension(safe_name)
        if not content:
            raise DocumentParseError(safe_name, "文件内容为空")
        if len(content) > self.max_upload_bytes:
            raise FileTooLargeError(len(content), self.max_upload_bytes)

        content_hash = sha256_bytes(content)
        existing = self.db.scalar(select(Document).where(Document.content_sha256 == content_hash))
        if existing is not None:
            logger.info(
                "重复内容不再索引 sha256=%s existing=%s",
                content_hash,
                existing.document_code,
            )
            return IngestOutcome(document=existing, duplicate=True)

        stored_filename = f"{uuid.uuid4().hex}{extension}"
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        file_path = self.upload_dir / stored_filename
        if not is_within_directory(file_path, self.upload_dir):
            raise KnowledgeError("非法的上传文件路径")
        try:
            file_path.write_bytes(content)
        except OSError as exc:
            raise KnowledgePersistenceError(f"保存上传文件失败：{exc}") from exc

        display_title = (title or Path(safe_name).stem or safe_name).strip()[:300]
        document, duplicate = self._create_document_row(
            content_hash=content_hash,
            title=display_title or safe_name,
            original_filename=safe_name,
            stored_filename=stored_filename,
            file_path=file_path,
            file_size=len(content),
            extension=extension,
            category=category,
            department=department,
            version=version,
            source=source,
            tags=tags,
            requested_code=requested_code,
        )
        if duplicate:
            return IngestOutcome(document=document, duplicate=True)

        self._index_document(document.id)
        return IngestOutcome(document=self.get_document(document.id), duplicate=False)

    def _create_document_row(
        self,
        *,
        content_hash: str,
        title: str,
        original_filename: str,
        stored_filename: str,
        file_path: Path,
        file_size: int,
        extension: str,
        category: str,
        department: str,
        version: str,
        source: str | None,
        tags: list[str] | None,
        requested_code: str | None = None,
    ) -> tuple[Document, bool]:
        normalized_tags = [tag.strip() for tag in (tags or []) if tag.strip()][:20]
        for _attempt in range(5):
            document = Document(
                document_code=requested_code or self._next_document_code(),
                title=title,
                original_filename=original_filename,
                stored_filename=stored_filename,
                storage_path=self._storage_reference(file_path),
                file_extension=extension,
                file_size=file_size,
                content_sha256=content_hash,
                category=(category or "OTHER").strip().upper()[:50] or "OTHER",
                department=(department or "ALL").strip().upper()[:100] or "ALL",
                version=(version or "1.0").strip()[:32] or "1.0",
                source=(source or None),
                tags=normalized_tags,
                status=DocumentStatus.INDEXING,
            )
            self.db.add(document)
            try:
                self.db.commit()
                return document, False
            except IntegrityError as exc:
                self.db.rollback()
                duplicate = self.db.scalar(
                    select(Document).where(Document.content_sha256 == content_hash)
                )
                if duplicate is not None:
                    self._remove_file_quietly(file_path)
                    return duplicate, True
                if requested_code is not None:
                    # 显式指定编号时不自动改号，避免示例/评估用的编号漂移
                    code_conflict = self.db.scalar(
                        select(Document).where(Document.document_code == requested_code)
                    )
                    if code_conflict is not None:
                        self._remove_file_quietly(file_path)
                        raise KnowledgePersistenceError(
                            f"文档编号已存在：{requested_code}"
                        ) from exc
                logger.warning("文档编号冲突，重试 code=%s", document.document_code)
                if _attempt == 4:
                    raise KnowledgePersistenceError("无法分配唯一文档编号") from exc
            except SQLAlchemyError as exc:
                self.db.rollback()
                self._remove_file_quietly(file_path)
                raise KnowledgePersistenceError(f"保存文档记录失败：{exc}") from exc
        raise KnowledgePersistenceError("无法保存文档记录")  # pragma: no cover

    @staticmethod
    def _normalize_requested_code(document_code: str | None) -> str | None:
        if document_code is None:
            return None
        code = document_code.strip().upper()
        if not re.fullmatch(r"KB-\d{4,}", code):
            raise KnowledgeError("文档编号必须形如 KB-0001")
        return code

    def _next_document_code(self) -> str:
        codes = self.db.scalars(select(Document.document_code)).all()
        maximum = 0
        for code in codes:
            if code.startswith("KB-") and code[3:].isdigit():
                maximum = max(maximum, int(code[3:]))
        return f"KB-{maximum + 1:04d}"

    # ------------------------------------------------------------------ 索引
    def _index_document(self, document_id: int) -> None:
        document = self.get_document(document_id)
        path = self._resolve_storage_path(document)
        try:
            parsed = parse_document(path, document.original_filename)
        except KnowledgeError as exc:
            self._mark_failed(document_id, str(exc))
            raise
        if parsed.warnings:
            logger.warning(
                "文档解析警告 code=%s warnings=%s",
                document.document_code,
                "; ".join(parsed.warnings),
            )

        drafts = self.chunker.chunk(parsed)
        if not drafts:
            message = "文档切分后没有有效文本块"
            self._mark_failed(document_id, message)
            raise DocumentParseError(document.original_filename, message)

        chunks = [
            DocumentChunk(
                document_id=document.id,
                chunk_uid=f"doc-{document.id}-chunk-{draft.chunk_index:04d}",
                chunk_index=draft.chunk_index,
                content=draft.content,
                char_count=len(draft.content),
                heading=draft.heading,
                page_number=draft.page_number,
                start_offset=draft.start_offset,
                end_offset=draft.end_offset,
            )
            for draft in drafts
        ]
        document.parser_name = parsed.parser_name
        document.chunk_count = len(chunks)
        document.char_count = sum(chunk.char_count for chunk in chunks)
        document.status = DocumentStatus.INDEXING
        try:
            self.db.add_all(chunks)
            self.db.commit()
        except SQLAlchemyError as exc:
            self.db.rollback()
            self._mark_failed(document_id, f"保存文本块失败：{exc}")
            raise KnowledgePersistenceError(f"保存文本块失败：{exc}") from exc

        try:
            embeddings = self.embedder.embed_documents([chunk.content for chunk in chunks])
            self.vector_store.upsert_document_chunks(
                document_id=document.id,
                document_code=document.document_code,
                document_title=document.title,
                filename=document.original_filename,
                category=document.category,
                department=document.department,
                version=document.version,
                records=[
                    VectorRecord(
                        chunk_uid=chunk.chunk_uid,
                        chunk_index=chunk.chunk_index,
                        content=chunk.content,
                        heading=chunk.heading,
                        page_number=chunk.page_number,
                    )
                    for chunk in chunks
                ],
                embeddings=embeddings,
            )
        except (EmbeddingError, VectorStoreError) as exc:
            self._delete_vectors_best_effort(document.id)
            self._mark_failed(document_id, str(exc))
            raise

        document = self.get_document(document_id)
        document.status = DocumentStatus.READY
        document.error_message = None
        document.indexed_at = utcnow()
        document.chunk_count = len(chunks)
        document.char_count = sum(chunk.char_count for chunk in chunks)
        try:
            self.db.commit()
        except SQLAlchemyError as exc:
            self.db.rollback()
            self._mark_failed(document_id, f"更新索引状态失败：{exc}")
            raise KnowledgePersistenceError(f"更新索引状态失败：{exc}") from exc
        logger.info(
            "文档索引完成 code=%s chunks=%s",
            document.document_code,
            len(chunks),
        )

    def _mark_failed(self, document_id: int, message: str) -> None:
        try:
            self.db.rollback()
            document = self.db.get(Document, document_id)
            if document is None:
                return
            document.status = DocumentStatus.FAILED
            document.error_message = message[:2000]
            document.indexed_at = None
            self.db.commit()
        except SQLAlchemyError:
            self.db.rollback()
            logger.exception("标记文档失败状态时出错 document_id=%s", document_id)

    def reindex_document(self, document_id: int) -> Document:
        document = self.get_document(document_id)
        if document.status == DocumentStatus.INDEXING:
            raise DocumentStateError(
                document_id, document.status.value, "重建索引", "索引正在进行中"
            )
        path = self._resolve_storage_path(document)
        if not path.is_file():
            self._mark_failed(document_id, f"原始文件不存在：{path}")
            raise DocumentParseError(document.original_filename, "原始文件不存在")

        try:
            self.vector_store.delete_by_document(document_id)
        except VectorStoreError as exc:
            raise ConsistencyError(f"重建索引前删除旧向量失败：{exc}") from exc

        try:
            self.db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
            document = self.get_document(document_id)
            document.status = DocumentStatus.INDEXING
            document.error_message = None
            document.chunk_count = 0
            document.char_count = 0
            document.indexed_at = None
            self.db.commit()
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise KnowledgePersistenceError(f"清理旧索引失败：{exc}") from exc

        self._index_document(document_id)
        return self.get_document(document_id)

    # ------------------------------------------------------------------ 删除
    def delete_document(self, document_id: int) -> DeleteOutcome:
        document = self.get_document(document_id)
        chunks = list(document.chunks)
        chunk_records = [
            VectorRecord(
                chunk_uid=chunk.chunk_uid,
                chunk_index=chunk.chunk_index,
                content=chunk.content,
                heading=chunk.heading,
                page_number=chunk.page_number,
            )
            for chunk in chunks
        ]

        try:
            self.vector_store.delete_by_document(document_id)
        except VectorStoreError as exc:
            raise ConsistencyError(f"删除向量失败，文档未删除：{exc}") from exc

        code = document.document_code
        path = self._resolve_storage_path(document)
        try:
            self.db.delete(document)
            self.db.commit()
        except SQLAlchemyError as exc:
            self.db.rollback()
            self._restore_vectors_after_failed_delete(document_id, code, chunk_records)
            raise KnowledgePersistenceError(f"删除文档记录失败：{exc}") from exc

        warnings: list[str] = []
        file_deleted = False
        try:
            if path.exists():
                path.unlink()
                file_deleted = True
            else:
                file_deleted = True
                warnings.append("原始文件已不存在")
        except OSError as exc:
            warnings.append(f"原始文件删除失败：{exc}")
            logger.warning("删除文档文件失败 path=%s error=%s", path, exc)

        logger.info("文档已删除 code=%s chunks=%s", code, len(chunks))
        return DeleteOutcome(
            document_id=document_id,
            document_code=code,
            chunks_deleted=len(chunks),
            file_deleted=file_deleted,
            warnings=warnings,
        )

    def _restore_vectors_after_failed_delete(
        self,
        document_id: int,
        document_code: str,
        records: list[VectorRecord],
    ) -> None:
        """数据库删除失败后的补偿：尝试恢复刚删除的向量。"""
        document = self.db.get(Document, document_id)
        if document is None or not records:
            return
        try:
            embeddings = self.embedder.embed_documents([record.content for record in records])
            self.vector_store.upsert_document_chunks(
                document_id=document.id,
                document_code=document.document_code,
                document_title=document.title,
                filename=document.original_filename,
                category=document.category,
                department=document.department,
                version=document.version,
                records=records,
                embeddings=embeddings,
            )
            logger.info("补偿恢复向量成功 code=%s", document_code)
        except Exception as exc:
            logger.exception("补偿恢复向量失败 code=%s", document_code)
            raise ConsistencyError(
                f"文档 {document_code} 数据库删除失败，且向量恢复失败：{exc}；"
                "请调用 integrity 检查并 reindex"
            ) from exc

    # ------------------------------------------------------------------ 检索
    def search(
        self,
        query: str,
        *,
        top_k: int | None = None,
        category: str | None = None,
        department: str | None = None,
    ) -> RetrievalOutcome:
        resolved_top_k = top_k or self.default_top_k
        resolved_top_k = max(1, min(resolved_top_k, self.max_top_k))
        return self.retriever.search(
            self.db,
            query,
            top_k=resolved_top_k,
            category=category.upper() if category else None,
            department=department.upper() if department else None,
        )

    # ------------------------------------------------------------------ 统计
    def stats(self) -> dict[str, Any]:
        counts = {status.value: 0 for status in DocumentStatus}
        for status, count in self.db.execute(
            select(Document.status, func.count()).group_by(Document.status)
        ).all():
            counts[status.value] = int(count)
        total_documents = sum(counts.values())
        total_chunks = int(self.db.scalar(select(func.count()).select_from(DocumentChunk)) or 0)
        total_chars = int(
            self.db.scalar(select(func.coalesce(func.sum(DocumentChunk.char_count), 0))) or 0
        )
        categories = {
            str(category): int(count)
            for category, count in self.db.execute(
                select(Document.category, func.count()).group_by(Document.category)
            ).all()
        }
        vector_count: int | None
        vector_error: str | None = None
        try:
            vector_count = self.vector_store.count()
        except VectorStoreError as exc:
            vector_count = None
            vector_error = str(exc)
        return {
            "total_documents": total_documents,
            "documents_by_status": counts,
            "ready_documents": counts[DocumentStatus.READY.value],
            "failed_documents": counts[DocumentStatus.FAILED.value],
            "total_chunks": total_chunks,
            "total_chars": total_chars,
            "categories": categories,
            "vector_count": vector_count,
            "vector_error": vector_error,
            "embedding_model": self.embedder.model_name,
            "embedding_dimension": self.embedder.dimension,
            "chunk_size": self.chunker.chunk_size,
            "chunk_overlap": self.chunker.chunk_overlap,
            "collection": self.vector_store.collection_name,
        }

    # ------------------------------------------------------------------ 一致性
    def integrity_check(self) -> dict[str, Any]:
        documents = list(self.db.scalars(select(Document).order_by(Document.id)))
        chunk_rows = self.db.execute(
            select(DocumentChunk.document_id, DocumentChunk.chunk_uid)
        ).all()
        chunks_by_document: dict[int, list[str]] = {}
        for document_id, chunk_uid in chunk_rows:
            chunks_by_document.setdefault(int(document_id), []).append(str(chunk_uid))

        vector_ids = set(self.vector_store.list_all_ids())
        all_chunk_uids = {uid for uids in chunks_by_document.values() for uid in uids}
        orphan_vectors = sorted(vector_ids - all_chunk_uids)

        missing_vectors: dict[int, list[str]] = {}
        missing_files: list[int] = []
        chunk_count_mismatches: list[int] = []
        failed_documents: list[int] = []
        for document in documents:
            expected = set(chunks_by_document.get(document.id, []))
            missing = sorted(expected - vector_ids)
            if missing:
                missing_vectors[document.id] = missing
            if document.chunk_count != len(expected):
                chunk_count_mismatches.append(document.id)
            if document.status == DocumentStatus.FAILED:
                failed_documents.append(document.id)
            try:
                path = self._resolve_storage_path(document)
            except ConsistencyError:
                missing_files.append(document.id)
            else:
                if not path.is_file():
                    missing_files.append(document.id)

        healthy = not (
            orphan_vectors
            or missing_vectors
            or missing_files
            or chunk_count_mismatches
            or failed_documents
        )
        return {
            "healthy": healthy,
            "checked_at": utcnow(),
            "document_count": len(documents),
            "chunk_count": len(all_chunk_uids),
            "vector_count": len(vector_ids),
            "orphan_vector_count": len(orphan_vectors),
            "orphan_vector_ids": orphan_vectors[:500],
            "missing_vector_count": sum(len(ids) for ids in missing_vectors.values()),
            "missing_vectors": {
                str(document_id): uids[:50] for document_id, uids in missing_vectors.items()
            },
            "missing_file_document_ids": missing_files,
            "chunk_count_mismatch_document_ids": chunk_count_mismatches,
            "failed_document_ids": failed_documents,
        }

    # ------------------------------------------------------------------ 文件
    def _storage_reference(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.project_root.resolve()).as_posix()
        except ValueError:
            return path.resolve().as_posix()

    def _resolve_storage_path(self, document: Document) -> Path:
        raw = Path(document.storage_path)
        path = raw if raw.is_absolute() else self.project_root / raw
        if not is_within_directory(path, self.upload_dir):
            raise ConsistencyError(f"文档 {document.document_code} 的存储路径不在上传目录内")
        return path

    def _delete_vectors_best_effort(self, document_id: int) -> None:
        try:
            self.vector_store.delete_by_document(document_id)
        except VectorStoreError:
            logger.exception("清理向量失败 document_id=%s", document_id)

    def _remove_file_quietly(self, path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("清理文件失败 path=%s", path, exc_info=True)


__all__ = ["DeleteOutcome", "IngestOutcome", "KnowledgeService"]
