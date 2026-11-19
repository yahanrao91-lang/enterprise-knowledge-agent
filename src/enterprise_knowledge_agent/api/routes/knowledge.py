"""知识库 HTTP 接口。

路由层只负责上传参数解析、大小限制和 Schema 转换；
解析、切分、索引、检索与一致性检查都在 knowledge.service 中。
"""

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Path, Query, UploadFile, status

from enterprise_knowledge_agent.api.schemas import ApiResponse
from enterprise_knowledge_agent.audit.service import record_event
from enterprise_knowledge_agent.auth.dependencies import (
    CurrentUser,
    require_admin,
    require_support_or_admin,
)
from enterprise_knowledge_agent.auth.principal import Principal
from enterprise_knowledge_agent.knowledge.dependencies import get_knowledge_service
from enterprise_knowledge_agent.knowledge.exceptions import FileTooLargeError
from enterprise_knowledge_agent.knowledge.schemas import (
    DeleteResponse,
    DeleteResultRead,
    DocumentChunkRead,
    DocumentDetail,
    DocumentDetailResponse,
    DocumentListMeta,
    DocumentListResponse,
    DocumentRead,
    DocumentResponse,
    DocumentStatusRead,
    DocumentStatusResponse,
    IntegrityReportRead,
    IntegrityResponse,
    KnowledgeStatsRead,
    KnowledgeStatsResponse,
    SearchMeta,
    SearchRequest,
    SearchResponse,
    SearchResultRead,
)
from enterprise_knowledge_agent.knowledge.service import KnowledgeService
from enterprise_knowledge_agent.models.enums import ActorType, AuditAction, DocumentStatus

router = APIRouter(prefix="/knowledge", tags=["知识库"])

KnowledgeDep = Annotated[KnowledgeService, Depends(get_knowledge_service)]
AdminUser = Annotated[Principal, Depends(require_admin())]
SupportUser = Annotated[Principal, Depends(require_support_or_admin())]


def _split_tags(raw: str | None) -> list[str]:
    if not raw:
        return []
    normalized = raw.replace("，", ",")
    return [item.strip() for item in normalized.split(",") if item.strip()]


@router.post(
    "/documents",
    response_model=ApiResponse[DocumentRead],
    status_code=status.HTTP_201_CREATED,
    summary="上传知识文档",
    description=(
        "上传 TXT / Markdown / DOCX / PDF，完成解析、切分、向量化并写入 Chroma。"
        "相同 SHA-256 内容不会重复索引，返回已有文档并在 meta.duplicate 标记。"
    ),
    responses={
        413: {"description": "文件超过大小限制"},
        415: {"description": "不支持的文件类型"},
        422: {"description": "解析失败或参数校验失败"},
        503: {"description": "Embedding 模型或向量库不可用"},
    },
)
async def upload_document(
    file: Annotated[UploadFile, File(description="知识文档文件")],
    service: KnowledgeDep,
    user: AdminUser,
    title: Annotated[str | None, Form(max_length=300)] = None,
    category: Annotated[str, Form(max_length=50)] = "OTHER",
    department: Annotated[str, Form(max_length=100)] = "ALL",
    version: Annotated[str, Form(max_length=32)] = "1.0",
    source: Annotated[str | None, Form(max_length=200)] = None,
    tags: Annotated[str | None, Form(description="逗号分隔的标签")] = None,
) -> ApiResponse[DocumentRead]:
    raw = await file.read(service.max_upload_bytes + 1)
    if len(raw) > service.max_upload_bytes:
        raise FileTooLargeError(len(raw), service.max_upload_bytes)
    outcome = service.ingest_upload(
        filename=file.filename or "document",
        content=raw,
        title=title,
        category=category,
        department=department,
        version=version,
        source=source,
        tags=_split_tags(tags),
    )
    record_event(
        service.db,
        action=AuditAction.KNOWLEDGE_DOCUMENT_UPLOADED,
        actor_type=ActorType.USER,
        actor_name=user.display_name,
        actor_user_id=user.user_id,
        details={
            "document_id": outcome.document.id,
            "document_code": outcome.document.document_code,
            "duplicate": outcome.duplicate,
        },
    )
    service.db.commit()
    return ApiResponse(
        data=DocumentRead.model_validate(outcome.document),
        meta={"duplicate": outcome.duplicate},
    )


@router.get(
    "/documents",
    response_model=DocumentListResponse,
    summary="查询知识文档列表",
    description="按索引状态、分类、部门筛选，分页返回文档元数据。",
)
def list_documents(
    service: KnowledgeDep,
    _user: CurrentUser,
    document_status: Annotated[
        DocumentStatus | None, Query(alias="status", description="索引状态")
    ] = None,
    category: Annotated[str | None, Query(max_length=50)] = None,
    department: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DocumentListResponse:
    items, total = service.list_documents(
        status=document_status,
        category=category,
        department=department,
        limit=limit,
        offset=offset,
    )
    return DocumentListResponse(
        data=[DocumentRead.model_validate(item) for item in items],
        meta=DocumentListMeta(total=total, limit=limit, offset=offset),
    )


@router.get(
    "/documents/{document_id}",
    response_model=DocumentDetailResponse,
    summary="查询知识文档详情",
    description="返回文档元数据；include_chunks=true 时附带全部文本块。",
    responses={404: {"description": "文档不存在"}},
)
def get_document(
    service: KnowledgeDep,
    _user: CurrentUser,
    document_id: Annotated[int, Path(ge=1)],
    include_chunks: Annotated[bool, Query(description="是否返回文本块")] = False,
) -> DocumentDetailResponse:
    document = service.get_document(document_id, with_chunks=include_chunks)
    base = DocumentRead.model_validate(document)
    chunks = (
        [DocumentChunkRead.model_validate(chunk) for chunk in document.chunks]
        if include_chunks
        else []
    )
    detail = DocumentDetail(**base.model_dump(), chunks=chunks)
    return DocumentDetailResponse(data=detail)


@router.get(
    "/documents/{document_id}/status",
    response_model=DocumentStatusResponse,
    summary="查询文档索引状态",
    responses={404: {"description": "文档不存在"}},
)
def get_document_status(
    service: KnowledgeDep,
    _user: CurrentUser,
    document_id: Annotated[int, Path(ge=1)],
) -> DocumentStatusResponse:
    document = service.get_document(document_id)
    return DocumentStatusResponse(data=DocumentStatusRead.model_validate(document))


@router.delete(
    "/documents/{document_id}",
    response_model=DeleteResponse,
    summary="删除知识文档",
    description=(
        "删除 SQLite 文档/文本块、Chroma 向量与上传文件。"
        "SQLite 与 Chroma 不是跨存储原子事务；失败时返回明确错误，"
        "可调用 /knowledge/integrity 检查残留。"
    ),
    responses={404: {"description": "文档不存在"}, 503: {"description": "向量库不可用"}},
)
def delete_document(
    service: KnowledgeDep,
    user: AdminUser,
    document_id: Annotated[int, Path(ge=1)],
) -> DeleteResponse:
    outcome = service.delete_document(document_id)
    record_event(
        service.db,
        action=AuditAction.KNOWLEDGE_DOCUMENT_DELETED,
        actor_type=ActorType.USER,
        actor_name=user.display_name,
        actor_user_id=user.user_id,
        details={
            "document_id": outcome.document_id,
            "document_code": outcome.document_code,
            "chunks_deleted": outcome.chunks_deleted,
        },
    )
    service.db.commit()
    return DeleteResponse(data=DeleteResultRead.model_validate(outcome))


@router.post(
    "/documents/{document_id}/reindex",
    response_model=DocumentResponse,
    summary="重建文档索引",
    description="清理旧文本块与向量后重新解析、切分、向量化。",
    responses={
        404: {"description": "文档不存在"},
        409: {"description": "文档正在索引"},
        422: {"description": "解析失败"},
        503: {"description": "Embedding 模型或向量库不可用"},
    },
)
def reindex_document(
    service: KnowledgeDep,
    user: AdminUser,
    document_id: Annotated[int, Path(ge=1)],
) -> DocumentResponse:
    document = service.reindex_document(document_id)
    record_event(
        service.db,
        action=AuditAction.KNOWLEDGE_DOCUMENT_REINDEXED,
        actor_type=ActorType.USER,
        actor_name=user.display_name,
        actor_user_id=user.user_id,
        details={
            "document_id": document.id,
            "document_code": document.document_code,
            "chunk_count": document.chunk_count,
        },
    )
    service.db.commit()
    return DocumentResponse(data=DocumentRead.model_validate(document))


@router.post(
    "/search",
    response_model=SearchResponse,
    summary="混合检索知识库",
    description=(
        "向量召回 + BM25 召回，使用 RRF 融合。返回 semantic_rank / keyword_rank / "
        "fused_rank 与稳定引用 citation。语义通道不可用时显式标记 degraded。"
    ),
)
def search_knowledge(
    service: KnowledgeDep, _user: CurrentUser, request: SearchRequest
) -> SearchResponse:
    resolved_top_k = request.top_k or service.default_top_k
    resolved_top_k = max(1, min(resolved_top_k, service.max_top_k))
    outcome = service.search(
        request.query,
        top_k=resolved_top_k,
        category=request.category,
        department=request.department,
    )
    return SearchResponse(
        data=[SearchResultRead.model_validate(result) for result in outcome.results],
        meta=SearchMeta(
            query=request.query,
            top_k=resolved_top_k,
            status=outcome.status,
            semantic_available=outcome.semantic_available,
            note=outcome.note,
            semantic_candidates=outcome.semantic_candidates,
            keyword_candidates=outcome.keyword_candidates,
            result_count=len(outcome.results),
        ),
    )


@router.get(
    "/stats",
    response_model=KnowledgeStatsResponse,
    summary="知识库统计",
    description="返回文档状态、文本块、向量数量与当前 Embedding/切分配置。",
)
def knowledge_stats(service: KnowledgeDep, _user: SupportUser) -> KnowledgeStatsResponse:
    return KnowledgeStatsResponse(data=KnowledgeStatsRead(**service.stats()))


@router.get(
    "/integrity",
    response_model=IntegrityResponse,
    summary="跨存储一致性检查",
    description=(
        "对比 SQLite 文本块与 Chroma 向量，报告缺失向量、孤儿向量、"
        "缺失文件与状态异常。只读检查，不会自动修复。"
    ),
    responses={503: {"description": "向量库不可用"}},
)
def knowledge_integrity(service: KnowledgeDep, _user: SupportUser) -> IntegrityResponse:
    report = service.integrity_check()
    return IntegrityResponse(data=IntegrityReportRead(**report))
