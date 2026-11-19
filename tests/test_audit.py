"""审计日志测试。"""

from fastapi.testclient import TestClient


def test_create_ticket_writes_audit_event(client: TestClient, create_ticket) -> None:
    ticket = create_ticket(title="审计创建测试")

    response = client.get(f"/api/v1/tickets/{ticket['id']}/audit")

    assert response.status_code == 200
    body = response.json()
    assert body["meta"]["total"] == 1
    event = body["data"][0]
    assert event["action"] == "TICKET_CREATED"
    assert event["actor_type"] == "USER"
    assert event["actor_name"] == "测试员工"
    assert event["details_json"]["ticket_no"] == ticket["ticket_no"]
    assert event["details_json"]["status"] == "NEW"


def test_status_change_writes_audit_event(client: TestClient, create_ticket, transition) -> None:
    ticket = create_ticket()
    transition(ticket["id"], "IN_PROGRESS", note="开始处理")

    body = client.get(f"/api/v1/tickets/{ticket['id']}/audit").json()

    assert body["meta"]["total"] == 2
    latest = body["data"][0]
    assert latest["action"] == "STATUS_CHANGED"
    assert latest["actor_type"] == "AGENT"
    assert latest["actor_name"] == "测试员工"
    assert latest["details_json"]["from_status"] == "NEW"
    assert latest["details_json"]["to_status"] == "IN_PROGRESS"
    assert latest["details_json"]["note"] == "开始处理"


def test_comment_writes_audit_event(client: TestClient, create_ticket) -> None:
    ticket = create_ticket()
    comment = client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        json={"content": "已收到"},
    ).json()["data"]

    body = client.get(f"/api/v1/tickets/{ticket['id']}/audit").json()

    assert body["meta"]["total"] == 2
    latest = body["data"][0]
    assert latest["action"] == "COMMENT_ADDED"
    assert latest["actor_type"] == "AGENT"
    assert latest["actor_name"] == "测试员工"
    assert latest["details_json"]["comment_id"] == comment["id"]


def test_audit_events_are_newest_first(client: TestClient, create_ticket, transition) -> None:
    ticket = create_ticket()
    transition(ticket["id"], "IN_PROGRESS")
    client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        json={"content": "补充信息"},
    )

    body = client.get(f"/api/v1/tickets/{ticket['id']}/audit").json()

    actions = [event["action"] for event in body["data"]]
    assert actions == ["COMMENT_ADDED", "STATUS_CHANGED", "TICKET_CREATED"]


def test_audit_ticket_not_found(client: TestClient) -> None:
    response = client.get("/api/v1/tickets/999999/audit")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TICKET_NOT_FOUND"
