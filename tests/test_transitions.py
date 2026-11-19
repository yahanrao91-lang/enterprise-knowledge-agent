"""工单状态机测试。"""

from typing import Any

import pytest
from fastapi.testclient import TestClient

# 将工单准备到指定状态所需的历史流转
SETUP_PATHS: dict[str, list[str]] = {
    "NEW": [],
    "IN_PROGRESS": ["IN_PROGRESS"],
    "WAITING_USER": ["IN_PROGRESS", "WAITING_USER"],
    "RESOLVED": ["IN_PROGRESS", "RESOLVED"],
    "CLOSED": ["IN_PROGRESS", "RESOLVED", "CLOSED"],
    "CANCELLED": ["CANCELLED"],
}

LEGAL_TRANSITIONS = [
    ("NEW", "IN_PROGRESS"),
    ("NEW", "CANCELLED"),
    ("IN_PROGRESS", "WAITING_USER"),
    ("IN_PROGRESS", "RESOLVED"),
    ("IN_PROGRESS", "CANCELLED"),
    ("WAITING_USER", "IN_PROGRESS"),
    ("WAITING_USER", "CANCELLED"),
    ("RESOLVED", "CLOSED"),
    ("RESOLVED", "IN_PROGRESS"),
]

ILLEGAL_TRANSITIONS = [
    ("NEW", "WAITING_USER"),
    ("NEW", "RESOLVED"),
    ("NEW", "CLOSED"),
    ("IN_PROGRESS", "NEW"),
    ("IN_PROGRESS", "CLOSED"),
    ("WAITING_USER", "NEW"),
    ("WAITING_USER", "RESOLVED"),
    ("RESOLVED", "NEW"),
    ("RESOLVED", "CANCELLED"),
    ("CLOSED", "IN_PROGRESS"),
    ("CLOSED", "NEW"),
    ("CANCELLED", "IN_PROGRESS"),
    ("CANCELLED", "CLOSED"),
]


def _prepare_ticket(create_ticket, transition, source_status: str) -> dict[str, Any]:
    ticket = create_ticket(title=f"状态测试-{source_status}")
    for step in SETUP_PATHS[source_status]:
        response = transition(ticket["id"], step)
        assert response.status_code == 200, response.text
    return ticket


@pytest.mark.parametrize(("source", "target"), LEGAL_TRANSITIONS)
def test_legal_transitions(
    create_ticket, transition, client: TestClient, source: str, target: str
) -> None:
    ticket = _prepare_ticket(create_ticket, transition, source)

    response = transition(ticket["id"], target, note="测试合法流转")

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["data"]["status"] == target

    detail = client.get(f"/api/v1/tickets/{ticket['id']}").json()["data"]
    assert detail["status"] == target


@pytest.mark.parametrize(("source", "target"), ILLEGAL_TRANSITIONS)
def test_illegal_transitions_are_rejected(
    create_ticket, transition, source: str, target: str
) -> None:
    ticket = _prepare_ticket(create_ticket, transition, source)

    response = transition(ticket["id"], target)

    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "INVALID_TRANSITION"
    details = body["error"]["details"]
    assert details["from_status"] == source
    assert details["to_status"] == target
    assert isinstance(details["allowed_transitions"], list)


def test_full_lifecycle(create_ticket, transition) -> None:
    ticket = create_ticket(title="完整生命周期")
    sequence = ["IN_PROGRESS", "WAITING_USER", "IN_PROGRESS", "RESOLVED", "CLOSED"]

    for target in sequence:
        response = transition(ticket["id"], target)
        assert response.status_code == 200
        assert response.json()["data"]["status"] == target


def test_resolved_ticket_can_be_reopened(create_ticket, transition) -> None:
    ticket = _prepare_ticket(create_ticket, transition, "RESOLVED")

    response = transition(ticket["id"], "IN_PROGRESS", note="问题复现，重新打开")

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "IN_PROGRESS"


def test_terminal_closed_ticket_cannot_transition(create_ticket, transition) -> None:
    ticket = _prepare_ticket(create_ticket, transition, "CLOSED")

    response = transition(ticket["id"], "IN_PROGRESS")

    assert response.status_code == 400
    assert response.json()["error"]["details"]["allowed_transitions"] == []


def test_terminal_cancelled_ticket_cannot_transition(create_ticket, transition) -> None:
    ticket = _prepare_ticket(create_ticket, transition, "CANCELLED")

    response = transition(ticket["id"], "IN_PROGRESS")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_TRANSITION"


def test_transition_with_unknown_status_is_validation_error(create_ticket, transition) -> None:
    ticket = create_ticket()

    response = transition(ticket["id"], "DONE")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_transition_ticket_not_found(transition) -> None:
    response = transition(999999, "IN_PROGRESS")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TICKET_NOT_FOUND"
