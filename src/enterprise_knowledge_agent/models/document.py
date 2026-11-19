"""知识文档主表模型。"""

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from enterprise_knowledge_agent.db.base import Base
from enterprise_knowledge_agent.models.enums import DocumentStatus, enum_column
from enterprise_knowledge_agent.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from enterprise_knowledge_agent.models.document_chunk import DocumentChunk


class Document(TimestampMixin, Base):
    """上传到本地知识库的文档及其索引状态。

    文件内容以 SHA-256 去重；原始文件使用 UUID 文件名保存，
    因此「同名不同内容」不会覆盖已有文件。
    """

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    file_extension: Mapped[str] = mapped_column(String(16), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)

    category: Mapped[str] = mapped_column(String(50), index=True, nullable=False, default="OTHER")
    department: Mapped[str] = mapped_column(String(100), index=True, nullable=False, default="ALL")
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0")
    source: Mapped[str | None] = mapped_column(String(200), nullable=True)
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    status: Mapped[DocumentStatus] = mapped_column(
        enum_column(DocumentStatus, name="document_status"),
        default=DocumentStatus.PENDING,
        index=True,
        nullable=False,
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    parser_name: Mapped[str | None] = mapped_column(String(50), nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="DocumentChunk.chunk_index",
    )

    def metadata_payload(self) -> dict[str, Any]:
        """用于向量库的文档级元数据（只含可序列化的标量值）。"""
        return {
            "document_id": self.id,
            "document_code": self.document_code,
            "document_title": self.title,
            "filename": self.original_filename,
            "category": self.category,
            "department": self.department,
            "version": self.version,
        }

    def __repr__(self) -> str:  # pragma: no cover - 仅调试用
        return f"<Document {self.document_code} status={self.status.value}>"
