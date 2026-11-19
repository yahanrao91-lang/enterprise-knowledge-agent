"""工单工具适配层。

读工具直接调用既有 tickets.service；
写工具只负责「读取业务实体 + 构造预览」，真正执行由确认接口触发。

身份边界：
- 请求人姓名、部门、评论作者、流转操作人全部取自 ToolContext.actor（认证身份）；
- 模型参数中没有身份字段，旧参数若携带 extra 字段会被严格校验拒绝；
- EMPLOYEE 只能读取/评论自己的工单，且不能流转状态。
"""

from typing import Any

from sqlalchemy import select

from enterprise_knowledge_agent.agent.tools.context import (
    ToolContext,
    ToolExecutionFailure,
    ToolOutcome,
)
from enterprise_knowledge_agent.agent.tools.schemas import (
    AddTicketCommentArgs,
    CreateTicketArgs,
    GetTicketArgs,
    ListTicketsArgs,
    TransitionTicketArgs,
)
from enterprise_knowledge_agent.models.enums import ActorType, allowed_targets
from enterprise_knowledge_agent.models.ticket import Ticket
from enterprise_knowledge_agent.tickets import service
from enterprise_knowledge_agent.tickets.exceptions import (
    DuplicateTicketNumberError,
    InvalidTransitionError,
    PersistenceError,
    TicketError,
    TicketNotFoundError,
)
from enterprise_knowledge_agent.tickets.schemas import CommentCreate, TicketCreate

_COMMENT_PREVIEW_LIMIT = 20


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _ensure_can_access(ctx: ToolContext, ticket: Ticket) -> None:
    """EMPLOYEE 只能访问自己创建的工单；IT_SUPPORT / ADMIN 可访问全部。"""
    if ctx.actor.can_manage_all_tickets:
        return
    if ticket.created_by_user_id != ctx.actor.user_id:
        raise ToolExecutionFailure(
            "FORBIDDEN",
            "无权访问该工单",
            details={"ticket_no": ticket.ticket_no},
        )


def _resolve_ticket(ctx: ToolContext, ticket_no: str) -> Ticket:
    ticket = ctx.db.scalar(select(Ticket).where(Ticket.ticket_no == ticket_no))
    if ticket is None:
        raise ToolExecutionFailure(
            "TICKET_NOT_FOUND",
            f"工单 {ticket_no} 不存在",
            details={"ticket_no": ticket_no},
        )
    _ensure_can_access(ctx, ticket)
    return ticket


def _ticket_summary(ticket: Ticket) -> dict[str, Any]:
    return {
        "ticket_no": ticket.ticket_no,
        "title": ticket.title,
        "status": ticket.status.value,
        "priority": ticket.priority.value,
        "category": ticket.category,
        "requester_name": ticket.requester_name,
        "requester_department": ticket.requester_department,
        "assigned_to": ticket.assigned_to,
        "created_at": _iso(ticket.created_at),
        "updated_at": _iso(ticket.updated_at),
    }


def _failure_from_ticket_error(exc: Exception) -> ToolExecutionFailure:
    if isinstance(exc, TicketNotFoundError):
        return ToolExecutionFailure(
            "TICKET_NOT_FOUND", f"工单 {exc.ticket_id} 不存在", details={"ticket_id": exc.ticket_id}
        )
    if isinstance(exc, InvalidTransitionError):
        return ToolExecutionFailure(
            "INVALID_TRANSITION",
            str(exc),
            details={
                "from_status": exc.from_status.value,
                "to_status": exc.to_status.value,
                "allowed_transitions": sorted(item.value for item in exc.allowed),
            },
        )
    if isinstance(exc, DuplicateTicketNumberError):
        return ToolExecutionFailure(
            "DUPLICATE_TICKET_NO", str(exc), details={"ticket_no": exc.ticket_no}
        )
    return ToolExecutionFailure("TICKET_PERSISTENCE_ERROR", str(exc))


# --------------------------------------------------------------------- 读工具
def get_ticket(ctx: ToolContext, args: GetTicketArgs) -> ToolOutcome:
    ticket = _resolve_ticket(ctx, args.ticket_no)
    detail = service.get_ticket(ctx.db, ticket.id, with_comments=True)
    comments = [
        {
            "author_name": comment.author_name,
            "author_type": comment.author_type.value,
            "content": comment.content,
            "created_at": _iso(comment.created_at),
        }
        for comment in detail.comments[-_COMMENT_PREVIEW_LIMIT:]
    ]
    data = {**_ticket_summary(detail), "description": detail.description, "comments": comments}
    return ToolOutcome(data=data)


def list_tickets(ctx: ToolContext, args: ListTicketsArgs) -> ToolOutcome:
    owner_filter = None if ctx.actor.can_manage_all_tickets else ctx.actor.user_id
    items, total = service.list_tickets(
        ctx.db,
        ticket_status=args.status,
        priority=args.priority,
        category=args.category.upper() if args.category else None,
        created_by_user_id=owner_filter,
        limit=args.limit,
    )
    return ToolOutcome(
        data={
            "total": total,
            "returned": len(items),
            "items": [_ticket_summary(ticket) for ticket in items],
        }
    )


# ------------------------------------------------------------------- 写工具准备
def prepare_create_ticket(ctx: ToolContext, args: CreateTicketArgs) -> ToolOutcome:
    preview = {
        "action": "create_ticket",
        "summary": f"创建新工单：{args.title}",
        "fields": {
            "title": args.title,
            "description": args.description,
            "requester_name": ctx.actor.display_name,
            "requester_department": ctx.actor.department,
            "category": args.category.upper(),
            "priority": args.priority.value,
        },
        "warnings": ["创建后会立即产生一条不可撤销的工单记录"],
    }
    return ToolOutcome(data=preview, requires_confirmation=True, preview=preview)


def prepare_add_comment(ctx: ToolContext, args: AddTicketCommentArgs) -> ToolOutcome:
    ticket = _resolve_ticket(ctx, args.ticket_no)
    preview = {
        "action": "add_ticket_comment",
        "summary": f"向工单 {ticket.ticket_no} 添加评论",
        "fields": {
            "ticket_no": ticket.ticket_no,
            "ticket_title": ticket.title,
            "current_status": ticket.status.value,
            "author_name": ctx.actor.display_name,
            "content": args.content,
        },
        "warnings": [],
    }
    return ToolOutcome(data=preview, requires_confirmation=True, preview=preview)


def prepare_transition_ticket(ctx: ToolContext, args: TransitionTicketArgs) -> ToolOutcome:
    if not ctx.actor.can_manage_all_tickets:
        raise ToolExecutionFailure(
            "FORBIDDEN",
            "只有 IT 支持或管理员可以修改工单状态",
        )
    ticket = _resolve_ticket(ctx, args.ticket_no)
    target = args.to_status
    if target not in allowed_targets(ticket.status):
        allowed = sorted(item.value for item in allowed_targets(ticket.status))
        raise ToolExecutionFailure(
            "INVALID_TRANSITION",
            f"工单 {ticket.ticket_no} 当前状态 {ticket.status.value} 不能流转到 {target.value}",
            details={
                "from_status": ticket.status.value,
                "to_status": target.value,
                "allowed_transitions": allowed,
            },
        )
    preview = {
        "action": "transition_ticket",
        "summary": f"将工单 {ticket.ticket_no} 从 {ticket.status.value} 流转到 {target.value}",
        "fields": {
            "ticket_no": ticket.ticket_no,
            "ticket_title": ticket.title,
            "from_status": ticket.status.value,
            "to_status": target.value,
            "comment": args.comment,
        },
        "warnings": [],
    }
    return ToolOutcome(data=preview, requires_confirmation=True, preview=preview)


# ------------------------------------------------------------------- 写工具执行
def execute_create_ticket(ctx: ToolContext, args: CreateTicketArgs) -> dict[str, Any]:
    payload = TicketCreate(
        title=args.title,
        description=args.description,
        category=args.category,
        priority=args.priority,
    )
    try:
        ticket = service.create_ticket(
            ctx.db,
            payload,
            requester_name=ctx.actor.display_name,
            requester_department=ctx.actor.department,
            created_by_user_id=ctx.actor.user_id,
            actor_name=ctx.actor.display_name,
        )
    except (TicketError, PersistenceError) as exc:
        raise _failure_from_ticket_error(exc) from exc
    return {
        "ticket_no": ticket.ticket_no,
        "title": ticket.title,
        "status": ticket.status.value,
        "priority": ticket.priority.value,
        "category": ticket.category,
        "requester_name": ticket.requester_name,
        "requester_department": ticket.requester_department,
    }


def execute_add_comment(ctx: ToolContext, args: AddTicketCommentArgs) -> dict[str, Any]:
    ticket = _resolve_ticket(ctx, args.ticket_no)
    try:
        comment = service.add_comment(
            ctx.db,
            ticket.id,
            CommentCreate(content=args.content),
            author_type=(ActorType.AGENT if ctx.actor.can_manage_all_tickets else ActorType.USER),
            author_name=ctx.actor.display_name,
            author_user_id=ctx.actor.user_id,
        )
    except (TicketError, PersistenceError) as exc:
        raise _failure_from_ticket_error(exc) from exc
    return {
        "comment_id": comment.id,
        "ticket_no": ticket.ticket_no,
        "author_name": comment.author_name,
        "content": comment.content,
        "created_at": _iso(comment.created_at),
    }


def execute_transition_ticket(ctx: ToolContext, args: TransitionTicketArgs) -> dict[str, Any]:
    if not ctx.actor.can_manage_all_tickets:
        raise ToolExecutionFailure(
            "FORBIDDEN",
            "只有 IT 支持或管理员可以修改工单状态",
        )
    ticket = _resolve_ticket(ctx, args.ticket_no)
    from_status = ticket.status.value
    try:
        updated = service.transition_ticket(
            ctx.db,
            ticket.id,
            target_status=args.to_status,
            actor_type=ActorType.AGENT,
            actor_name=ctx.actor.display_name,
            actor_user_id=ctx.actor.user_id,
            note=args.comment,
        )
    except (TicketError, PersistenceError) as exc:
        raise _failure_from_ticket_error(exc) from exc
    return {
        "ticket_no": updated.ticket_no,
        "title": updated.title,
        "from_status": from_status,
        "to_status": updated.status.value,
        "actor_name": ctx.actor.display_name,
    }
