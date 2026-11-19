"""RBAC：后端强制校验角色，前端隐藏不是安全边界。"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import jwt
from fastapi.testclient import TestClient

from tests.conftest import DEFAULT_TICKET_PAYLOAD, TEST_JWT_SECRET


def _payload(**overrides):
    return {**DEFAULT_TICKET_PAYLOAD, **overrides}


def _create_as(client: TestClient, **overrides) -> dict:
    response = client.post("/api/v1/tickets", json=_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()["data"]


def test_employee_cannot_use_admin_user_management(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    employee = client_factory("EMPLOYEE")
    new_user = {
        "username": "new-hire",
        "display_name": "新同事",
        "department": "销售部",
        "role": "EMPLOYEE",
        "password": "A-Long-Password-123",
    }

    assert employee.get("/api/v1/admin/users").status_code == 403
    assert employee.post("/api/v1/admin/users", json=new_user).status_code == 403
    assert employee.patch("/api/v1/admin/users/1", json={"role": "ADMIN"}).status_code == 403
    assert employee.get("/api/v1/admin/audit").status_code == 403


def test_support_cannot_manage_users(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    support = client_factory("IT_SUPPORT")

    assert support.get("/api/v1/admin/users").status_code == 403
    assert (
        support.post(
            "/api/v1/admin/users",
            json={
                "username": "x-user",
                "display_name": "X",
                "department": "Y",
                "role": "EMPLOYEE",
                "password": "A-Long-Password-123",
            },
        ).status_code
        == 403
    )


def test_admin_can_manage_users(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    admin = client_factory("ADMIN")

    response = admin.get("/api/v1/admin/users")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["total"] == 3
    assert {item["role"] for item in data["items"]} == {"ADMIN", "IT_SUPPORT", "EMPLOYEE"}
    assert all("password_hash" not in item for item in data["items"])


def test_employee_only_sees_own_tickets(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    admin = client_factory("ADMIN")
    employee = client_factory("EMPLOYEE")

    foreign = _create_as(admin, title="管理员创建的工单")
    own = _create_as(employee, title="员工自己的工单")

    listed = employee.get("/api/v1/tickets")
    assert listed.status_code == 200
    ids = {item["id"] for item in listed.json()["data"]}
    assert ids == {own["id"]}

    assert employee.get(f"/api/v1/tickets/{foreign['id']}").status_code == 403
    assert (
        employee.post(
            f"/api/v1/tickets/{foreign['id']}/comments", json={"content": "越权评论"}
        ).status_code
        == 403
    )
    assert employee.get(f"/api/v1/tickets/{foreign['id']}/audit").status_code == 403


def test_support_sees_all_tickets_and_can_transition(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    admin = client_factory("ADMIN")
    support = client_factory("IT_SUPPORT")

    ticket = _create_as(admin, title="支持人员需要处理的工单")

    listed = support.get("/api/v1/tickets")
    assert listed.status_code == 200
    assert ticket["id"] in {item["id"] for item in listed.json()["data"]}

    transitioned = support.post(
        f"/api/v1/tickets/{ticket['id']}/transition",
        json={"target_status": "IN_PROGRESS", "note": "支持人员接单"},
    )
    assert transitioned.status_code == 200
    assert transitioned.json()["data"]["status"] == "IN_PROGRESS"


def test_employee_cannot_transition_ticket(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    employee = client_factory("EMPLOYEE")
    ticket = _create_as(employee)

    response = employee.post(
        f"/api/v1/tickets/{ticket['id']}/transition",
        json={"target_status": "IN_PROGRESS"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"
    # 被拒绝的请求不能产生状态副作用
    detail = employee.get(f"/api/v1/tickets/{ticket['id']}").json()["data"]
    assert detail["status"] == "NEW"


def test_employee_cannot_upload_or_delete_knowledge(knowledge_env) -> None:
    knowledge_env.client.headers["Authorization"] = f"Bearer {knowledge_env.auth.token('EMPLOYEE')}"

    upload = knowledge_env.client.post(
        "/api/v1/knowledge/documents",
        files={"file": ("policy.txt", b"employee should not upload", "text/plain")},
    )

    assert upload.status_code == 403
    assert upload.json()["error"]["code"] == "FORBIDDEN"


def test_support_cannot_upload_knowledge(knowledge_env) -> None:
    knowledge_env.client.headers["Authorization"] = (
        f"Bearer {knowledge_env.auth.token('IT_SUPPORT')}"
    )

    upload = knowledge_env.client.post(
        "/api/v1/knowledge/documents",
        files={"file": ("policy.txt", b"support should not upload", "text/plain")},
    )

    assert upload.status_code == 403


def test_employee_can_search_knowledge(knowledge_env) -> None:
    knowledge_env.client.headers["Authorization"] = f"Bearer {knowledge_env.auth.token('EMPLOYEE')}"

    response = knowledge_env.client.post("/api/v1/knowledge/search", json={"query": "VPN 无法连接"})

    assert response.status_code == 200


def test_employee_cannot_read_admin_stats(knowledge_env) -> None:
    knowledge_env.client.headers["Authorization"] = f"Bearer {knowledge_env.auth.token('EMPLOYEE')}"

    response = knowledge_env.client.get("/api/v1/admin/stats")

    assert response.status_code == 403


def test_role_claim_in_token_is_not_trusted(
    client_factory: Callable[[str | None], TestClient], auth_env
) -> None:
    employee = auth_env.users["EMPLOYEE"].user
    now = datetime.now(UTC)
    forged_claim = jwt.encode(
        {
            "sub": str(employee.id),
            "username": employee.username,
            "ver": employee.token_version,
            "role": "ADMIN",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    client = client_factory(None)
    client.headers["Authorization"] = f"Bearer {forged_claim}"

    assert client.get("/api/v1/auth/me").json()["data"]["role"] == "EMPLOYEE"
    assert client.get("/api/v1/admin/users").status_code == 403
