"""知识库 API 的请求 / 响应 Schema。"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from enterprise_knowledge_agent.api.schemas import ApiResponse
from enterprise_knowledge_agent.models.enums import DocumentStatus


class DocumentChunkRead(BaseModel):
    """文档文本块（不含向量）。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    chunk_uid: str
    chunk_index: int
    content: str
    char_count: int
    heading: str | None
    page_number: int | None
    start_offset: int
    end_offset: int


class DocumentRead(BaseModel):
    """知识文档元数据。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    document_code: str
    title: str
    original_filename: str
    file_extension: str
    file_size: int
    content_sha256: str
    category: str
    department: str
    version: str
    source: str | None
    tags: list[str]
    status: DocumentStatus
    error_message: str | None
    parser_name: str | None
    chunk_count: int
    char_count: int
    indexed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class DocumentDetail(DocumentRead):
    """文档详情，可选附带文本块。"""

    chunks: list[DocumentChunkRead] = Field(default_factory=list)


class DocumentStatusRead(BaseModel):
    """索引状态快查。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    document_code: str
    status: DocumentStatus
    chunk_count: int
    error_message: str | None
    indexed_at: datetime | None


class DocumentListMeta(BaseModel):
    total: int
    limit: int
    offset: int


class DocumentListResponse(ApiResponse[list[DocumentRead]]):
    meta: DocumentListMeta | None = None


class DocumentResponse(ApiResponse[DocumentRead]):
    """单文档响应。"""


class DocumentDetailResponse(ApiResponse[DocumentDetail]):
    """单文档详情响应。"""


class DocumentStatusResponse(ApiResponse[DocumentStatusRead]):
    """状态响应。"""


class DeleteResultRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    document_id: int
    document_code: str
    chunks_deleted: int
    file_deleted: bool
    warnings: list[str] = Field(default_factory=list)


class DeleteResponse(ApiResponse[DeleteResultRead]):
    """删除结果响应。"""


class SearchRequest(BaseModel):
    """混合检索请求。"""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    query: str = Field(min_length=1, max_length=1000, description="自然语言检索问题")
    top_k: int | None = Field(default=None, ge=1, le=50, description="返回条数")
    category: str | None = Field(default=None, max_length=50, description="按文档分类过滤")
    department: str | None = Field(default=None, max_length=100, description="按部门标签过滤")


class SearchResultRead(BaseModel):
    """一条融合检索结果。"""

    model_config = ConfigDict(from_attributes=True)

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


class SearchMeta(BaseModel):
    query: str
    top_k: int
    status: str = Field(description="ok / low_confidence / no_results / degraded")
    semantic_available: bool
    note: str | None = None
    semantic_candidates: int
    keyword_candidates: int
    result_count: int


class SearchResponse(ApiResponse[list[SearchResultRead]]):
    meta: SearchMeta | None = None


class KnowledgeStatsRead(BaseModel):
    total_documents: int
    documents_by_status: dict[str, int]
    ready_documents: int
    failed_documents: int
    total_chunks: int
    total_chars: int
    categories: dict[str, int]
    vector_count: int | None
    vector_error: str | None
    embedding_model: str
    embedding_dimension: int
    chunk_size: int
    chunk_overlap: int
    collection: str


class KnowledgeStatsResponse(ApiResponse[KnowledgeStatsRead]):
    """知识库统计响应。"""


class IntegrityReportRead(BaseModel):
    healthy: bool
    checked_at: datetime
    document_count: int
    chunk_count: int
    vector_count: int
    orphan_vector_count: int
    orphan_vector_ids: list[str]
    missing_vector_count: int
    missing_vectors: dict[str, list[str]]
    missing_file_document_ids: list[int]
    chunk_count_mismatch_document_ids: list[int]
    failed_document_ids: list[int]


class IntegrityResponse(ApiResponse[IntegrityReportRead]):
    """SQLite 与向量库一致性报告。"""


class KnowledgeSearchResponse(ApiResponse[list[SearchResultRead]]):
    """兼容旧命名：检索响应。"""


def response_meta(**values: Any) -> dict[str, Any]:
    """构造 ApiResponse.meta，便于上传接口标记 duplicate。"""
    return {key: value for key, value in values.items() if value is not None}
