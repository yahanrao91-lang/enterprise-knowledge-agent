"""工单查询、筛选与分页测试。"""

from typing import Any

from fastapi.testclient import TestClient


def test_get_ticket_detail(client: TestClient, create_ticket) -> None:
    created = create_ticket(title="VPN 连接超时")

    response = client.get(f"/api/v1/tickets/{created['id']}")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["id"] == created["id"]
    assert data["ticket_no"] == created["ticket_no"]
    assert data["title"] == "VPN 连接超时"
    assert data["comments"] == []


def test_get_ticket_returns_404(client: TestClient) -> None:
    response = client.get("/api/v1/tickets/999999")

    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "TICKET_NOT_FOUND"
    assert body["error"]["details"]["ticket_id"] == 999999


def test_list_tickets_empty(client: TestClient) -> None:
    response = client.get("/api/v1/tickets")

    assert response.status_code == 200
    body = response.json()
    assert body["data"] == []
    assert body["meta"] == {"total": 0, "limit": 50, "offset": 0}


def test_list_tickets_returns_newest_first(client: TestClient, create_ticket) -> None:
    first = create_ticket(title="第一张工单")
    second = create_ticket(title="第二张工单")

    response = client.get("/api/v1/tickets")

    data = response.json()["data"]
    assert [item["id"] for item in data] == [second["id"], first["id"]]


def test_list_tickets_pagination(client: TestClient, create_ticket) -> None:
    for index in range(3):
        create_ticket(title=f"分页工单 {index}")

    response = client.get("/api/v1/tickets", params={"limit": 2, "offset": 1})

    body = response.json()
    assert len(body["data"]) == 2
    assert body["meta"] == {"total": 3, "limit": 2, "offset": 1}


def test_filter_by_status(client: TestClient, create_ticket, transition) -> None:
    processing = create_ticket(title="处理中工单")
    create_ticket(title="新工单")
    assert transition(processing["id"], "IN_PROGRESS").status_code == 200

    response = client.get("/api/v1/tickets", params={"status": "IN_PROGRESS"})

    body = response.json()
    assert body["meta"]["total"] == 1
    assert body["data"][0]["id"] == processing["id"]
    assert body["data"][0]["status"] == "IN_PROGRESS"


def test_filter_by_priority(client: TestClient, create_ticket) -> None:
    create_ticket(title="低优先级", priority="LOW")
    urgent = create_ticket(title="紧急工单", priority="URGENT")

    response = client.get("/api/v1/tickets", params={"priority": "URGENT"})

    body = response.json()
    assert body["meta"]["total"] == 1
    assert body["data"][0]["id"] == urgent["id"]
    assert body["data"][0]["priority"] == "URGENT"


def test_filter_by_category_is_case_insensitive(client: TestClient, create_ticket) -> None:
    create_ticket(title="无线网络问题", category="wifi")
    create_ticket(title="邮箱问题", category="email")

    response = client.get("/api/v1/tickets", params={"category": "wifi"})

    body = response.json()
    assert body["meta"]["total"] == 1
    assert body["data"][0]["category"] == "WIFI"


def test_combined_filters(client: TestClient, create_ticket, transition) -> None:
    target = create_ticket(title="VPN 紧急故障", priority="HIGH", category="VPN")
    create_ticket(title="VPN 普通故障", priority="LOW", category="VPN")
    assert transition(target["id"], "IN_PROGRESS").status_code == 200

    response = client.get(
        "/api/v1/tickets",
        params={"status": "IN_PROGRESS", "priority": "HIGH", "category": "VPN"},
    )

    body = response.json()
    assert body["meta"]["total"] == 1
    assert body["data"][0]["id"] == target["id"]


def test_invalid_query_parameters_are_rejected(client: TestClient) -> None:
    bad_status = client.get("/api/v1/tickets", params={"status": "DONE"})
    bad_limit = client.get("/api/v1/tickets", params={"limit": 0})
    bad_id = client.get("/api/v1/tickets/0")

    assert bad_status.status_code == 422
    assert bad_limit.status_code == 422
    assert bad_id.status_code == 422
    assert bad_status.json()["error"]["code"] == "VALIDATION_ERROR"


def test_list_meta_matches_filters(client: TestClient, create_ticket) -> None:
    create_ticket(title="A", priority="LOW")
    create_ticket(title="B", priority="LOW")
    create_ticket(title="C", priority="HIGH")

    body: dict[str, Any] = client.get(
        "/api/v1/tickets", params={"priority": "LOW", "limit": 1}
    ).json()

    assert body["meta"]["total"] == 2
    assert len(body["data"]) == 1
