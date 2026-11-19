"""管理员用户管理与系统统计接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.api.schemas import ApiResponse
from enterprise_knowledge_agent.auth import service as auth_service
from enterprise_knowledge_agent.auth.dependencies import require_admin
from enterprise_knowledge_agent.auth.principal import Principal
from enterprise_knowledge_agent.auth.schemas import (
    UserCreateRequest,
    UserListResponse,
    UserRead,
    UserUpdateRequest,
)
from enterprise_knowledge_agent.core.config import get_settings
from enterprise_knowledge_agent.db.session import get_db
from enterprise_knowledge_agent.knowledge.dependencies import get_knowledge_service
from enterprise_knowledge_agent.knowledge.exceptions import KnowledgeError
from enterprise_knowledge_agent.knowledge.service import KnowledgeService
from enterprise_knowledge_agent.models.agent_session import AgentSession
from enterprise_knowledge_agent.models.audit_event import AuditEvent
from enterprise_knowledge_agent.models.document import Document
from enterprise_knowledge_agent.models.document_chunk import DocumentChunk
from enterprise_knowledge_agent.models.enums import TicketStatus
from enterprise_knowledge_agent.models.pending_agent_action import PendingAgentAction
from enterprise_knowledge_agent.models.ticket import Ticket
from enterprise_knowledge_agent.models.user import User
from enterprise_knowledge_agent.tickets.schemas import AuditEventRead

router = APIRouter(prefix="/admin", tags=["管理员"])
DbSession = Annotated[Session, Depends(get_db)]
AdminUser = Annotated[Principal, Depends(require_admin())]
KnowledgeDep = Annotated[KnowledgeService, Depends(get_knowledge_service)]


class AdminStats(BaseModel):
    users_total: int
    users_active: int
    users_by_role: dict[str, int]
    tickets_total: int
    tickets_by_status: dict[str, int]
    documents_total: int
    chunks_total: int
    vectors_total: int | None
    index_healthy: bool | None
    index_error: str | None
    agent_sessions_total: int
    pending_actions_total: int
    agent_enabled: bool
    agent_provider_configured: bool
    agent_provider_name: str
    agent_model_name: str
    jwt_configured: bool


@router.get(
    "/users",
    response_model=ApiResponse[UserListResponse],
    summary="用户列表（仅管理员）",
)
def list_users(
    db: DbSession,
    _admin: AdminUser,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ApiResponse[UserListResponse]:
    users, total = auth_service.list_users(db, limit=limit, offset=offset)
    return ApiResponse(
        data=UserListResponse(
            total=total,
            items=[UserRead.model_validate(item) for item in users],
        )
    )


@router.post(
    "/users",
    response_model=ApiResponse[UserRead],
    summary="创建用户（仅管理员）",
    responses={409: {"description": "用户名已存在"}},
)
def create_user(
    payload: UserCreateRequest,
    db: DbSession,
    admin: AdminUser,
) -> ApiResponse[UserRead]:
    user = auth_service.create_user(
        db,
        username=payload.username,
        display_name=payload.display_name,
        department=payload.department,
        role=payload.role,
        password=payload.password,
        actor_name=admin.display_name,
        actor_user_id=admin.user_id,
    )
    return ApiResponse(data=UserRead.model_validate(user))


@router.patch(
    "/users/{user_id}",
    response_model=ApiResponse[UserRead],
    summary="修改用户角色或状态（仅管理员）",
    responses={
        404: {"description": "用户不存在"},
        409: {"description": "不能禁用或降级最后一个有效管理员"},
    },
)
def update_user(
    payload: UserUpdateRequest,
    db: DbSession,
    admin: AdminUser,
    user_id: Annotated[int, Path(ge=1)],
) -> ApiResponse[UserRead]:
    user = auth_service.update_user(
        db,
        user_id=user_id,
        display_name=payload.display_name,
        department=payload.department,
        role=payload.role,
        is_active=payload.is_active,
        actor_name=admin.display_name,
        actor_user_id=admin.user_id,
    )
    return ApiResponse(data=UserRead.model_validate(user))


@router.get(
    "/stats",
    response_model=ApiResponse[AdminStats],
    summary="系统统计与运行状态（仅管理员）",
    description="只返回聚合统计和非敏感配置状态，不返回 API Key、JWT Secret。",
)
def stats(
    db: DbSession,
    _admin: AdminUser,
    knowledge: KnowledgeDep,
) -> ApiResponse[AdminStats]:
    users_total = int(db.scalar(select(func.count()).select_from(User)) or 0)
    users_active = int(
        db.scalar(select(func.count()).select_from(User).where(User.is_active.is_(True))) or 0
    )
    users_by_role = {
        str(role): int(count)
        for role, count in db.execute(select(User.role, func.count()).group_by(User.role)).all()
    }
    tickets_total = int(db.scalar(select(func.count()).select_from(Ticket)) or 0)
    tickets_by_status = {status.value: 0 for status in TicketStatus}
    for status, count in db.execute(
        select(Ticket.status, func.count()).group_by(Ticket.status)
    ).all():
        tickets_by_status[str(getattr(status, "value", status))] = int(count)
    documents_total = int(db.scalar(select(func.count()).select_from(Document)) or 0)
    chunks_total = int(db.scalar(select(func.count()).select_from(DocumentChunk)) or 0)
    sessions_total = int(db.scalar(select(func.count()).select_from(AgentSession)) or 0)
    pending_total = int(db.scalar(select(func.count()).select_from(PendingAgentAction)) or 0)

    vector_count: int | None = None
    index_healthy: bool | None = None
    index_error: str | None = None
    try:
        knowledge_stats = knowledge.stats()
        vector_count = knowledge_stats.get("vector_count")
        if vector_count is None:
            index_error = knowledge_stats.get("vector_error")
        else:
            integrity = knowledge.integrity_check()
            index_healthy = bool(integrity["healthy"])
    except KnowledgeError as exc:
        index_error = str(exc)

    cfg = get_settings()
    return ApiResponse(
        data=AdminStats(
            users_total=users_total,
            users_active=users_active,
            users_by_role=users_by_role,
            tickets_total=tickets_total,
            tickets_by_status=tickets_by_status,
            documents_total=documents_total,
            chunks_total=chunks_total,
            vectors_total=vector_count,
            index_healthy=index_healthy,
            index_error=index_error,
            agent_sessions_total=sessions_total,
            pending_actions_total=pending_total,
            agent_enabled=cfg.agent_enabled,
            agent_provider_configured=cfg.agent_provider_configured,
            agent_provider_name="deepseek",
            agent_model_name=cfg.deepseek_model,
            jwt_configured=cfg.jwt_configured,
        )
    )


class AuditListPayload(BaseModel):
    total: int
    items: list[AuditEventRead]


@router.get(
    "/audit",
    response_model=ApiResponse[AuditListPayload],
    summary="系统审计事件（仅管理员）",
)
def audit_events(
    db: DbSession,
    _admin: AdminUser,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> ApiResponse[AuditListPayload]:
    rows = list(
        db.scalars(
            select(AuditEvent)
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(limit)
        )
    )
    return ApiResponse(
        data=AuditListPayload(
            total=len(rows),
            items=[AuditEventRead.model_validate(item) for item in rows],
        )
    )
