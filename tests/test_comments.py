"""工单评论测试。

评论人姓名/类型由当前登录用户注入，请求体不能指定。
默认客户端以 ADMIN 登录，因此作者类型为 AGENT、作者名为“测试员工”。
"""

from fastapi.testclient import TestClient


def test_add_comment(client: TestClient, create_ticket) -> None:
    ticket = create_ticket()

    response = client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        json={"content": "已收到，请提供错误截图。"},
    )

    assert response.status_code == 201
    data = response.json()["data"]
    assert data["ticket_id"] == ticket["id"]
    assert data["author_type"] == "AGENT"
    assert data["author_name"] == "测试员工"
    assert data["content"] == "已收到，请提供错误截图。"
    assert data["created_at"]


def test_comment_rejects_client_supplied_identity(client: TestClient, create_ticket) -> None:
    ticket = create_ticket()

    response = client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        json={"content": "冒充他人", "author_name": "IT-李工", "author_type": "AGENT"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_comments_appear_in_ticket_detail_in_order(client: TestClient, create_ticket) -> None:
    ticket = create_ticket()
    client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        json={"content": "第一条"},
    )
    client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        json={"content": "第二条"},
    )

    detail = client.get(f"/api/v1/tickets/{ticket['id']}").json()["data"]

    assert [comment["content"] for comment in detail["comments"]] == ["第一条", "第二条"]


def test_add_comment_rejects_empty_content(client: TestClient, create_ticket) -> None:
    ticket = create_ticket()

    response = client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        json={"content": "   "},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_add_comment_ticket_not_found(client: TestClient) -> None:
    response = client.post(
        "/api/v1/tickets/999999/comments",
        json={"content": "测试"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TICKET_NOT_FOUND"
