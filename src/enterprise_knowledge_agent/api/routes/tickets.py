"""工单相关 HTTP 接口。

路由层只做参数解析、身份注入和权限范围判断；
业务规则（编号、状态机、审计）都在 tickets.service 中。
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.api.schemas import (
    ApiResponse,
    AuditListMeta,
    AuditListResponse,
    TicketListMeta,
    TicketListResponse,
)
from enterprise_knowledge_agent.auth.dependencies import CurrentUser, require_support_or_admin
from enterprise_knowledge_agent.auth.exceptions import ForbiddenError
from enterprise_knowledge_agent.auth.principal import Principal
from enterprise_knowledge_agent.db.session import get_db
from enterprise_knowledge_agent.models.enums import ActorType, TicketPriority, TicketStatus
from enterprise_knowledge_agent.models.ticket import Ticket
from enterprise_knowledge_agent.tickets import service
from enterprise_knowledge_agent.tickets.schemas import (
    AuditEventRead,
    CommentCreate,
    CommentRead,
    TicketCreate,
    TicketDetail,
    TicketRead,
    TransitionRequest,
)

router = APIRouter(prefix="/tickets", tags=["工单"])
DbSession = Annotated[Session, Depends(get_db)]
SupportUser = Annotated[Principal, Depends(require_support_or_admin())]


def _ensure_can_view(ticket: Ticket, user: Principal) -> None:
    if user.can_manage_all_tickets:
        return
    if ticket.created_by_user_id != user.user_id:
        raise ForbiddenError("无权访问该工单")


@router.post(
    "",
    response_model=ApiResponse[TicketRead],
    status_code=status.HTTP_201_CREATED,
    summary="创建工单",
    description=(
        "员工提交 IT 服务请求。请求人姓名和部门由当前登录用户资料自动填充，"
        "客户端不能指定。编号自动生成，初始状态为 NEW，并写入创建审计事件。"
    ),
    responses={
        409: {"description": "工单编号冲突"},
        422: {"description": "请求参数校验失败"},
    },
)
def create_ticket(
    payload: TicketCreate, db: DbSession, user: CurrentUser
) -> ApiResponse[TicketRead]:
    ticket = service.create_ticket(
        db,
        payload,
        requester_name=user.display_name,
        requester_department=user.department,
        created_by_user_id=user.user_id,
        actor_name=user.display_name,
    )
    return ApiResponse(data=TicketRead.model_validate(ticket))


@router.get(
    "",
    response_model=TicketListResponse,
    summary="查询工单列表",
    description=(
        "分页查询工单，可按状态、优先级、分类筛选。"
        "EMPLOYEE 只能看到自己创建的工单；IT_SUPPORT 和 ADMIN 可以看到全部。"
    ),
)
def list_tickets(
    db: DbSession,
    user: CurrentUser,
    ticket_status: Annotated[
        TicketStatus | None, Query(alias="status", description="按工单状态筛选")
    ] = None,
    priority: Annotated[TicketPriority | None, Query(description="按优先级筛选")] = None,
    category: Annotated[str | None, Query(max_length=50, description="按分类筛选")] = None,
    limit: Annotated[int, Query(ge=1, le=200, description="每页条数")] = 50,
    offset: Annotated[int, Query(ge=0, description="偏移量")] = 0,
) -> TicketListResponse:
    owner_filter = None if user.can_manage_all_tickets else user.user_id
    items, total = service.list_tickets(
        db,
        ticket_status=ticket_status,
        priority=priority,
        category=category,
        created_by_user_id=owner_filter,
        limit=limit,
        offset=offset,
    )
    return TicketListResponse(
        data=[TicketRead.model_validate(item) for item in items],
        meta=TicketListMeta(total=total, limit=limit, offset=offset),
    )


@router.get(
    "/{ticket_id}",
    response_model=ApiResponse[TicketDetail],
    summary="查询工单详情",
    description="员工只能查看自己的工单；支持人员和管理员可查看全部工单。",
    responses={403: {"description": "无权访问"}, 404: {"description": "工单不存在"}},
)
def get_ticket(
    db: DbSession,
    user: CurrentUser,
    ticket_id: Annotated[int, Path(ge=1, description="工单 ID")],
) -> ApiResponse[TicketDetail]:
    ticket = service.get_ticket(db, ticket_id, with_comments=True)
    _ensure_can_view(ticket, user)
    return ApiResponse(data=TicketDetail.model_validate(ticket))


@router.post(
    "/{ticket_id}/comments",
    response_model=ApiResponse[CommentRead],
    status_code=status.HTTP_201_CREATED,
    summary="添加评论",
    description=(
        "为工单添加沟通记录。评论人姓名与类型由当前登录用户注入，客户端不能冒充他人。"
        "员工只能评论自己的工单。"
    ),
    responses={403: {"description": "无权评论"}, 404: {"description": "工单不存在"}},
)
def add_comment(
    payload: CommentCreate,
    db: DbSession,
    user: CurrentUser,
    ticket_id: Annotated[int, Path(ge=1, description="工单 ID")],
) -> ApiResponse[CommentRead]:
    ticket = service.get_ticket(db, ticket_id)
    _ensure_can_view(ticket, user)
    comment = service.add_comment(
        db,
        ticket_id,
        payload,
        author_type=ActorType.AGENT if user.can_manage_all_tickets else ActorType.USER,
        author_name=user.display_name,
        author_user_id=user.user_id,
    )
    return ApiResponse(data=CommentRead.model_validate(comment))


@router.post(
    "/{ticket_id}/transition",
    response_model=ApiResponse[TicketRead],
    summary="修改工单状态（仅 IT 支持与管理员）",
    description=(
        "按状态机流转工单状态。EMPLOYEE 调用会返回 403。"
        "操作人身份由当前登录用户注入，非法流转返回 400。"
    ),
    responses={
        400: {"description": "非法状态流转"},
        403: {"description": "角色无权修改状态"},
        404: {"description": "工单不存在"},
    },
)
def transition_ticket(
    payload: TransitionRequest,
    db: DbSession,
    user: SupportUser,
    ticket_id: Annotated[int, Path(ge=1, description="工单 ID")],
) -> ApiResponse[TicketRead]:
    ticket = service.transition_ticket(
        db,
        ticket_id,
        target_status=payload.target_status,
        actor_type=ActorType.AGENT,
        actor_name=user.display_name,
        actor_user_id=user.user_id,
        note=payload.note,
    )
    return ApiResponse(data=TicketRead.model_validate(ticket))


@router.get(
    "/{ticket_id}/audit",
    response_model=AuditListResponse,
    summary="查询工单审计记录",
    description="员工可查询自己工单的审计；支持人员和管理员可查询全部。",
    responses={403: {"description": "无权访问"}, 404: {"description": "工单不存在"}},
)
def list_audit(
    db: DbSession,
    user: CurrentUser,
    ticket_id: Annotated[int, Path(ge=1, description="工单 ID")],
) -> AuditListResponse:
    ticket = service.get_ticket(db, ticket_id)
    _ensure_can_view(ticket, user)
    events = service.list_audit_events(db, ticket_id)
    return AuditListResponse(
        data=[AuditEventRead.model_validate(event) for event in events],
        meta=AuditListMeta(total=len(events)),
    )
