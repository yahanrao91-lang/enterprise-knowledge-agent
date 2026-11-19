"""事务一致性测试（服务层）。

验证：数据库约束冲突、审计写入失败、提交失败时都会回滚，
不会留下「有工单无审计」或「有评论无审计」的半成品数据。
"""

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from enterprise_knowledge_agent.models.audit_event import AuditEvent
from enterprise_knowledge_agent.models.enums import ActorType, TicketStatus
from enterprise_knowledge_agent.models.ticket import Ticket
from enterprise_knowledge_agent.models.ticket_comment import TicketComment
from enterprise_knowledge_agent.tickets import service
from enterprise_knowledge_agent.tickets.exceptions import (
    DuplicateTicketNumberError,
    PersistenceError,
)
from enterprise_knowledge_agent.tickets.schemas import CommentCreate, TicketCreate

PAYLOAD = TicketCreate(
    title="事务测试工单",
    description="用于验证回滚行为",
    category="TEST",
    priority="NORMAL",
)

IDENTITY = {"requester_name": "测试员工", "requester_department": "测试部"}


def _create_ticket(session: Session, **kwargs):
    return service.create_ticket(session, PAYLOAD, **IDENTITY, **kwargs)


def _count(session_factory: sessionmaker[Session], model: type) -> int:
    with session_factory() as session:
        return session.scalar(select(func.count()).select_from(model)) or 0


def test_duplicate_explicit_ticket_no_rolls_back(session_factory) -> None:
    with session_factory() as session:
        _create_ticket(session, ticket_no="DEMO-DUP-001")
        with pytest.raises(DuplicateTicketNumberError):
            _create_ticket(session, ticket_no="DEMO-DUP-001")

    assert _count(session_factory, Ticket) == 1
    assert _count(session_factory, AuditEvent) == 1


def test_audit_failure_rolls_back_ticket_creation(
    session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fail_audit(*_args, **_kwargs):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(service, "record_event", _fail_audit)

    with session_factory() as session, pytest.raises(RuntimeError):
        _create_ticket(session)

    assert _count(session_factory, Ticket) == 0
    assert _count(session_factory, AuditEvent) == 0


def test_audit_failure_rolls_back_comment(session_factory, monkeypatch: pytest.MonkeyPatch) -> None:
    with session_factory() as session:
        ticket = _create_ticket(session)
        ticket_id = ticket.id

    def _fail_audit(*_args, **_kwargs):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(service, "record_event", _fail_audit)

    with session_factory() as session, pytest.raises(RuntimeError):
        service.add_comment(
            session,
            ticket_id,
            CommentCreate(content="不会被保存"),
            author_type=ActorType.USER,
            author_name="员工",
        )

    assert _count(session_factory, TicketComment) == 0


def test_audit_failure_rolls_back_status_change(
    session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    with session_factory() as session:
        ticket = _create_ticket(session)
        ticket_id = ticket.id
        service.transition_ticket(
            session,
            ticket_id,
            target_status=TicketStatus.IN_PROGRESS,
            actor_type=ActorType.AGENT,
            actor_name="测试工程师",
        )

    def _fail_audit(*_args, **_kwargs):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(service, "record_event", _fail_audit)

    with session_factory() as session, pytest.raises(RuntimeError):
        service.transition_ticket(
            session,
            ticket_id,
            target_status=TicketStatus.WAITING_USER,
            actor_type=ActorType.AGENT,
            actor_name="测试工程师",
        )

    with session_factory() as session:
        ticket = session.get(Ticket, ticket_id)
        assert ticket is not None
        assert ticket.status == TicketStatus.IN_PROGRESS

    # 创建 + 第一次流转 = 2 条审计；失败的那次不应留下记录
    assert _count(session_factory, AuditEvent) == 2


def test_commit_failure_is_translated_and_rolled_back(
    session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fail_commit(_self: Session) -> None:
        raise OperationalError("COMMIT", {}, Exception("disk full"))

    monkeypatch.setattr(Session, "commit", _fail_commit)

    with session_factory() as session, pytest.raises(PersistenceError):
        _create_ticket(session)

    assert _count(session_factory, Ticket) == 0
    assert _count(session_factory, AuditEvent) == 0
