"""创建工单相关测试。"""

import re
from typing import Any

import pytest
from fastapi.testclient import TestClient

from enterprise_knowledge_agent.tickets import service
from enterprise_knowledge_agent.tickets.exceptions import PersistenceError

TICKET_NO_PATTERN = re.compile(r"^TK-\d{8}-\d{4}$")


def test_create_ticket_success(client: TestClient, ticket_payload: dict[str, Any]) -> None:
    response = client.post("/api/v1/tickets", json=ticket_payload)

    assert response.status_code == 201
    body = response.json()
    assert body["success"] is True
    data = body["data"]
    assert TICKET_NO_PATTERN.match(data["ticket_no"])
    assert data["title"] == "公司 VPN 连不上"
    assert data["status"] == "NEW"
    assert data["priority"] == "HIGH"
    assert data["category"] == "VPN"
    assert data["assigned_to"] is None
    assert data["created_at"]
    assert data["updated_at"]
    # 身份由认证用户注入，客户端不能指定
    assert data["requester_name"] == "测试员工"
    assert data["requester_department"] == "测试部"
    assert data["created_by_user_id"] is not None


def test_create_ticket_applies_defaults(client: TestClient) -> None:
    payload = {
        "title": "需要重置内网密码",
        "description": "忘记密码，需要重置。",
    }

    response = client.post("/api/v1/tickets", json=payload)

    assert response.status_code == 201
    data = response.json()["data"]
    assert data["priority"] == "NORMAL"
    assert data["category"] == "OTHER"
    assert data["requester_name"] == "测试员工"


def test_create_ticket_rejects_client_supplied_identity(client: TestClient) -> None:
    response = client.post(
        "/api/v1/tickets",
        json={
            "title": "伪造身份",
            "description": "尝试指定其他请求人",
            "requester_name": "别人的名字",
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_create_ticket_strips_whitespace_and_uppercases_category(
    client: TestClient, ticket_payload: dict[str, Any]
) -> None:
    ticket_payload["title"] = "  打印机无法打印  "
    ticket_payload["category"] = "printer"

    response = client.post("/api/v1/tickets", json=ticket_payload)

    assert response.status_code == 201
    data = response.json()["data"]
    assert data["title"] == "打印机无法打印"
    assert data["category"] == "PRINTER"


def test_ticket_numbers_are_unique(client: TestClient, ticket_payload: dict[str, Any]) -> None:
    ticket_numbers = set()
    for index in range(12):
        response = client.post(
            "/api/v1/tickets", json={**ticket_payload, "title": f"批量测试工单 {index}"}
        )
        assert response.status_code == 201
        ticket_numbers.add(response.json()["data"]["ticket_no"])

    assert len(ticket_numbers) == 12


@pytest.mark.parametrize(
    "overrides",
    [
        {"title": ""},
        {"title": "   "},
        {"description": ""},
        {"priority": "SUPER_HIGH"},
        {"requester_department": "伪造部"},
        {"unexpected_field": "not allowed"},
    ],
)
def test_create_ticket_rejects_invalid_payload(
    client: TestClient, ticket_payload: dict[str, Any], overrides: dict[str, Any]
) -> None:
    response = client.post("/api/v1/tickets", json={**ticket_payload, **overrides})

    assert response.status_code == 422
    body = response.json()
    assert body["success"] is False
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert isinstance(body["error"]["details"], list)


def test_duplicate_ticket_number_is_rejected(
    client: TestClient, create_ticket, monkeypatch: pytest.MonkeyPatch
) -> None:
    existing = create_ticket()
    monkeypatch.setattr(service, "generate_ticket_no", lambda _db: existing["ticket_no"])

    response = client.post(
        "/api/v1/tickets",
        json={
            "title": "另一张工单",
            "description": "编号冲突测试",
        },
    )

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "DUPLICATE_TICKET_NO"
    assert body["error"]["details"]["ticket_no"] == existing["ticket_no"]

    listing = client.get("/api/v1/tickets").json()
    assert listing["meta"]["total"] == 1


def test_persistence_error_returns_500(
    client: TestClient, ticket_payload: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _raise(*_args, **_kwargs):
        raise PersistenceError("模拟数据库故障")

    monkeypatch.setattr(service, "create_ticket", _raise)

    response = client.post("/api/v1/tickets", json=ticket_payload)

    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "PERSISTENCE_ERROR"
    assert body["error"]["message"] == "模拟数据库故障"
