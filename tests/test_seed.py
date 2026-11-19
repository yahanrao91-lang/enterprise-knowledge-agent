"""演示数据初始化测试。"""

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from enterprise_knowledge_agent.demo.seed import (
    DEMO_TICKETS,
    SeedResult,
    reset_demo_data,
    seed_demo_data,
)
from enterprise_knowledge_agent.models.audit_event import AuditEvent
from enterprise_knowledge_agent.models.enums import TicketPriority, TicketStatus
from enterprise_knowledge_agent.models.ticket import Ticket
from enterprise_knowledge_agent.models.ticket_comment import TicketComment


def test_seed_is_idempotent(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        first = seed_demo_data(session)
    assert first == SeedResult(created=8, skipped=0, total=8)

    with session_factory() as session:
        second = seed_demo_data(session)
    assert second == SeedResult(created=0, skipped=8, total=8)

    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Ticket)) == 8
        assert session.scalar(select(func.count()).select_from(TicketComment)) == 6
        assert session.scalar(select(func.count()).select_from(AuditEvent)) == 24


def test_seed_covers_all_statuses_and_priorities(session_factory) -> None:
    with session_factory() as session:
        seed_demo_data(session)

    with session_factory() as session:
        tickets = session.scalars(select(Ticket)).all()

    assert {ticket.status for ticket in tickets} == set(TicketStatus)
    assert {ticket.priority for ticket in tickets} == set(TicketPriority)
    assert all(ticket.ticket_no.startswith("DEMO-") for ticket in tickets)
    assert all(ticket.requester_name for ticket in tickets)


def test_reset_only_removes_demo_tickets(session_factory) -> None:
    with session_factory() as session:
        seed_demo_data(session)
        # 模拟一条非演示数据，验证 reset 不会误删
        from enterprise_knowledge_agent.tickets import service
        from enterprise_knowledge_agent.tickets.schemas import TicketCreate

        service.create_ticket(
            session,
            TicketCreate(
                title="真实工单",
                description="不应被 reset 删除",
            ),
            requester_name="员工",
            requester_department="IT",
        )

    with session_factory() as session:
        removed = reset_demo_data(session)

    assert removed == 8
    assert len(DEMO_TICKETS) == 8
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Ticket)) == 1
        assert session.scalar(select(func.count()).select_from(TicketComment)) == 0

    with session_factory() as session:
        result = seed_demo_data(session)
    assert result.created == 8


def test_seeded_tickets_are_queryable_via_api(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        seed_demo_data(session)

    listing = client.get("/api/v1/tickets").json()
    assert listing["meta"]["total"] == 8

    closed = client.get("/api/v1/tickets", params={"status": "CLOSED"}).json()
    assert closed["meta"]["total"] == 1
    assert closed["data"][0]["ticket_no"] == "DEMO-0005"
