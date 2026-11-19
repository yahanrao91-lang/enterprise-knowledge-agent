"""工单业务服务层。

职责：
- 承载全部业务规则（编号生成、状态流转、审计写入）
- 保证写操作的事务一致性
- 不依赖 FastAPI，可被 HTTP 路由或未来的 Agent 工具直接调用
"""

import logging

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from enterprise_knowledge_agent.audit.service import record_event
from enterprise_knowledge_agent.core.time import utcnow
from enterprise_knowledge_agent.db.session import transaction
from enterprise_knowledge_agent.models.audit_event import AuditEvent
from enterprise_knowledge_agent.models.enums import (
    ActorType,
    AuditAction,
    TicketPriority,
    TicketStatus,
    allowed_targets,
)
from enterprise_knowledge_agent.models.ticket import Ticket
from enterprise_knowledge_agent.models.ticket_comment import TicketComment
from enterprise_knowledge_agent.tickets.exceptions import (
    DuplicateTicketNumberError,
    InvalidTransitionError,
    PersistenceError,
    TicketNotFoundError,
)
from enterprise_knowledge_agent.tickets.schemas import CommentCreate, TicketCreate

logger = logging.getLogger(__name__)

DEFAULT_PAGE_LIMIT = 50
MAX_PAGE_LIMIT = 200
MAX_TICKET_NO_ATTEMPTS = 5


def generate_ticket_no(db: Session) -> str:
    """生成当日顺序工单编号：TK-YYYYMMDD-NNNN。

    并发下仍可能撞号，create_ticket 会在唯一约束冲突时自动重试。
    """
    day = utcnow().strftime("%Y%m%d")
    prefix = f"TK-{day}-"
    latest = db.scalar(
        select(Ticket.ticket_no)
        .where(Ticket.ticket_no.like(f"{prefix}%"))
        .order_by(Ticket.ticket_no.desc())
        .limit(1)
    )
    next_seq = int(latest.rsplit("-", 1)[1]) + 1 if latest else 1
    return f"{prefix}{next_seq:04d}"


def create_ticket(
    db: Session,
    payload: TicketCreate,
    *,
    requester_name: str,
    requester_department: str,
    created_by_user_id: int | None = None,
    ticket_no: str | None = None,
    actor_name: str | None = None,
) -> Ticket:
    """创建工单并写入 TICKET_CREATED 审计事件。

    请求人身份由调用方（认证后的 API 或受控 Agent 工具）显式传入，
    不能从客户端或模型参数中读取。ticket_no 仅供演示数据脚本等内部调用方指定。
    """
    actor = actor_name or requester_name
    candidate_no = ticket_no or ""
    last_error: IntegrityError | None = None

    for _ in range(MAX_TICKET_NO_ATTEMPTS):
        candidate_no = ticket_no or generate_ticket_no(db)
        ticket = Ticket(
            ticket_no=candidate_no,
            title=payload.title,
            description=payload.description,
            requester_name=requester_name,
            requester_department=requester_department,
            created_by_user_id=created_by_user_id,
            category=payload.category.upper(),
            priority=TicketPriority(payload.priority),
            status=TicketStatus.NEW,
        )
        try:
            with transaction(db):
                db.add(ticket)
                db.flush()  # 取得自增 id，用于审计外键
                record_event(
                    db,
                    ticket_id=ticket.id,
                    action=AuditAction.TICKET_CREATED,
                    actor_type=ActorType.USER,
                    actor_name=actor,
                    actor_user_id=created_by_user_id,
                    details={
                        "ticket_no": ticket.ticket_no,
                        "title": ticket.title,
                        "priority": ticket.priority.value,
                        "status": ticket.status.value,
                    },
                )
            logger.info(
                "工单已创建 ticket_no=%s priority=%s", ticket.ticket_no, ticket.priority.value
            )
            return ticket
        except IntegrityError as exc:
            last_error = exc
            if ticket_no is not None:
                raise DuplicateTicketNumberError(candidate_no) from exc
            # 自动生成的编号撞车：若确实已存在则换号重试
            existing_id = db.scalar(select(Ticket.id).where(Ticket.ticket_no == candidate_no))
            if existing_id is None:
                raise DuplicateTicketNumberError(candidate_no) from exc
            logger.warning("工单编号冲突，自动重试 ticket_no=%s", candidate_no)
        except SQLAlchemyError as exc:
            logger.exception("创建工单时数据库异常")
            raise PersistenceError("创建工单失败：数据库写入异常") from exc

    raise DuplicateTicketNumberError(candidate_no) from last_error


def get_ticket(db: Session, ticket_id: int, *, with_comments: bool = False) -> Ticket:
    """按 id 查询工单，不存在则抛出 TicketNotFoundError。"""
    stmt = select(Ticket).where(Ticket.id == ticket_id)
    if with_comments:
        stmt = stmt.options(selectinload(Ticket.comments))
    ticket = db.scalar(stmt)
    if ticket is None:
        raise TicketNotFoundError(ticket_id)
    return ticket


def list_tickets(
    db: Session,
    *,
    ticket_status: TicketStatus | None = None,
    priority: TicketPriority | None = None,
    category: str | None = None,
    created_by_user_id: int | None = None,
    limit: int = DEFAULT_PAGE_LIMIT,
    offset: int = 0,
) -> tuple[list[Ticket], int]:
    """分页查询工单，可按状态、优先级、分类和所有者筛选。返回 (列表, 总数)。"""
    filters = []
    if ticket_status is not None:
        filters.append(Ticket.status == ticket_status)
    if priority is not None:
        filters.append(Ticket.priority == priority)
    if category:
        filters.append(Ticket.category == category.upper())
    if created_by_user_id is not None:
        filters.append(Ticket.created_by_user_id == created_by_user_id)

    total = db.scalar(select(func.count()).select_from(Ticket).where(*filters)) or 0
    rows = db.scalars(
        select(Ticket)
        .where(*filters)
        .order_by(Ticket.created_at.desc(), Ticket.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return list(rows), total


def add_comment(
    db: Session,
    ticket_id: int,
    payload: CommentCreate,
    *,
    author_type: ActorType,
    author_name: str,
    author_user_id: int | None = None,
) -> TicketComment:
    """添加评论，同时更新工单 updated_at 并写入 COMMENT_ADDED 审计。

    author_type / author_name 由认证层注入，不能来自请求体。
    """
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        raise TicketNotFoundError(ticket_id)

    comment = TicketComment(
        ticket_id=ticket_id,
        author_type=ActorType(author_type),
        author_name=author_name,
        content=payload.content,
    )
    try:
        with transaction(db):
            db.add(comment)
            db.flush()
            ticket.updated_at = utcnow()
            record_event(
                db,
                ticket_id=ticket_id,
                action=AuditAction.COMMENT_ADDED,
                actor_type=comment.author_type,
                actor_name=comment.author_name,
                actor_user_id=author_user_id,
                details={
                    "comment_id": comment.id,
                    "author_type": comment.author_type.value,
                },
            )
    except SQLAlchemyError as exc:
        logger.exception("添加评论时数据库异常 ticket_id=%s", ticket_id)
        raise PersistenceError("添加评论失败：数据库写入异常") from exc

    logger.info("工单评论已添加 ticket_id=%s comment_id=%s", ticket_id, comment.id)
    return comment


def transition_ticket(
    db: Session,
    ticket_id: int,
    *,
    target_status: TicketStatus,
    actor_type: ActorType,
    actor_name: str,
    note: str | None = None,
    actor_user_id: int | None = None,
) -> Ticket:
    """按状态机修改工单状态，并写入 STATUS_CHANGED 审计。"""
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        raise TicketNotFoundError(ticket_id)

    current_status = TicketStatus(ticket.status)
    target = TicketStatus(target_status)
    allowed = allowed_targets(current_status)
    if target not in allowed:
        raise InvalidTransitionError(current_status, target, allowed)

    try:
        with transaction(db):
            ticket.status = target
            ticket.updated_at = utcnow()
            record_event(
                db,
                ticket_id=ticket_id,
                action=AuditAction.STATUS_CHANGED,
                actor_type=ActorType(actor_type),
                actor_name=actor_name,
                actor_user_id=actor_user_id,
                details={
                    "from_status": current_status.value,
                    "to_status": target.value,
                    "note": note,
                },
            )
    except SQLAlchemyError as exc:
        logger.exception("修改工单状态时数据库异常 ticket_id=%s", ticket_id)
        raise PersistenceError("修改工单状态失败：数据库写入异常") from exc

    logger.info(
        "工单状态已变更 ticket_id=%s %s -> %s",
        ticket_id,
        current_status.value,
        target.value,
    )
    return ticket


def list_audit_events(db: Session, ticket_id: int) -> list[AuditEvent]:
    """查询某工单的审计记录（新事件在前）。"""
    if db.get(Ticket, ticket_id) is None:
        raise TicketNotFoundError(ticket_id)

    rows = db.scalars(
        select(AuditEvent)
        .where(AuditEvent.ticket_id == ticket_id)
        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
    ).all()
    return list(rows)
