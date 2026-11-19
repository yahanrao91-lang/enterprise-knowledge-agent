"""管理员用户管理、统计与审计接口。"""

from collections.abc import Callable

from fastapi.testclient import TestClient

from tests.conftest import TEST_PASSWORD

NEW_USER = {
    "username": "New.Hire",
    "display_name": "新同事",
    "department": "销售部",
    "role": "EMPLOYEE",
    "password": "A-Long-Password-123",
}


def test_admin_lists_and_paginates_users(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    admin = client_factory("ADMIN")

    first = admin.get("/api/v1/admin/users", params={"limit": 2, "offset": 0})
    second = admin.get("/api/v1/admin/users", params={"limit": 2, "offset": 2})

    assert first.json()["data"]["total"] == 3
    assert len(first.json()["data"]["items"]) == 2
    assert len(second.json()["data"]["items"]) == 1
    ids = {item["id"] for item in first.json()["data"]["items"]}
    ids |= {item["id"] for item in second.json()["data"]["items"]}
    assert len(ids) == 3


def test_admin_creates_user_and_new_user_can_login(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    admin = client_factory("ADMIN")
    anon = client_factory(None)

    created = admin.post("/api/v1/admin/users", json=NEW_USER)

    assert created.status_code == 200, created.text
    data = created.json()["data"]
    assert data["username"] == "new.hire"
    assert data["role"] == "EMPLOYEE"
    assert data["is_active"] is True
    assert "password" not in created.text.lower()
    assert "hash" not in created.text.lower()

    login = anon.post(
        "/api/v1/auth/login",
        json={"username": "NEW.HIRE", "password": NEW_USER["password"]},
    )
    assert login.status_code == 200
    assert login.json()["data"]["user"]["username"] == "new.hire"


def test_create_user_rejects_duplicate_username(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    admin = client_factory("ADMIN")

    response = admin.post(
        "/api/v1/admin/users",
        json={**NEW_USER, "username": "ADMIN"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "USERNAME_EXISTS"


def test_create_user_rejects_weak_password(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    admin = client_factory("ADMIN")

    response = admin.post(
        "/api/v1/admin/users",
        json={**NEW_USER, "password": "short"},
    )

    assert response.status_code == 422


def test_update_unknown_user_returns_404(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    admin = client_factory("ADMIN")

    response = admin.patch("/api/v1/admin/users/999999", json={"role": "EMPLOYEE"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "USER_NOT_FOUND"


def test_last_active_admin_is_protected(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    admin = client_factory("ADMIN")
    admin_id = admin.get("/api/v1/auth/me").json()["data"]["id"]

    demote = admin.patch(f"/api/v1/admin/users/{admin_id}", json={"role": "EMPLOYEE"})
    disable = admin.patch(f"/api/v1/admin/users/{admin_id}", json={"is_active": False})

    assert demote.status_code == 409
    assert demote.json()["error"]["code"] == "LAST_ADMIN_PROTECTED"
    assert disable.status_code == 409
    assert disable.json()["error"]["code"] == "LAST_ADMIN_PROTECTED"
    # 拒绝后当前账号仍可用
    assert admin.get("/api/v1/auth/me").status_code == 200


def test_demoting_admin_is_allowed_when_another_admin_exists(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    admin = client_factory("ADMIN")
    first_admin_id = admin.get("/api/v1/auth/me").json()["data"]["id"]

    second = admin.post(
        "/api/v1/admin/users",
        json={**NEW_USER, "username": "admin2", "role": "ADMIN"},
    )
    assert second.status_code == 200

    demoted = admin.patch(f"/api/v1/admin/users/{first_admin_id}", json={"role": "EMPLOYEE"})

    assert demoted.status_code == 200
    assert demoted.json()["data"]["role"] == "EMPLOYEE"


def test_admin_updates_user_profile(client_factory) -> None:
    admin = client_factory("ADMIN")
    employee_id = admin.get("/api/v1/admin/users").json()["data"]["items"]
    target = next(item for item in employee_id if item["username"] == "employee")

    response = admin.patch(f"/api/v1/admin/users/{target['id']}", json={"department": "新部门"})

    assert response.status_code == 200
    assert response.json()["data"]["department"] == "新部门"


def test_admin_stats_returns_aggregates_without_secrets(knowledge_env) -> None:
    response = knowledge_env.client.get("/api/v1/admin/stats")

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["users_total"] == 3
    assert data["users_active"] == 3
    assert data["users_by_role"] == {"ADMIN": 1, "IT_SUPPORT": 1, "EMPLOYEE": 1}
    assert data["tickets_total"] == 0
    assert data["agent_enabled"] is True
    assert data["jwt_configured"] is True
    assert "deepseek_api_key" not in response.text.lower()
    assert "jwt_secret" not in response.text.lower()
    assert "sk-" not in response.text


def test_admin_audit_lists_login_and_user_events(client_factory) -> None:
    admin = client_factory("ADMIN")
    anon = client_factory(None)
    assert (
        anon.post(
            "/api/v1/auth/login",
            json={"username": "employee", "password": TEST_PASSWORD},
        ).status_code
        == 200
    )
    admin.post("/api/v1/admin/users", json=NEW_USER)

    response = admin.get("/api/v1/admin/audit", params={"limit": 20})

    assert response.status_code == 200
    items = response.json()["data"]["items"]
    actions = {item["action"] for item in items}
    assert "USER_CREATED" in actions
    assert "USER_LOGIN" in actions
    assert "password" not in response.text.lower()


def test_admin_stats_are_not_visible_to_anonymous(anon_client: TestClient) -> None:
    assert anon_client.get("/api/v1/admin/stats").status_code == 401


def test_anonymous_ticket_list_is_rejected(anon_client: TestClient) -> None:
    assert anon_client.get("/api/v1/tickets").status_code == 401
    assert anon_client.get("/api/v1/agent/status").status_code == 401


def test_login_response_never_contains_password_hash(
    client_factory: Callable[[str | None], TestClient],
) -> None:
    anon = client_factory(None)

    response = anon.post(
        "/api/v1/auth/login", json={"username": "employee", "password": TEST_PASSWORD}
    )

    assert response.status_code == 200
    assert "password_hash" not in response.text
    assert "$argon2" not in response.text
