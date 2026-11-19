"""认证：Argon2、JWT、登录、退出、改密与限流。"""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from enterprise_knowledge_agent.auth.exceptions import AuthNotConfiguredError
from enterprise_knowledge_agent.auth.passwords import (
    hash_password,
    verify_password,
)
from enterprise_knowledge_agent.auth.tokens import create_access_token, decode_access_token
from enterprise_knowledge_agent.core.config import Settings
from enterprise_knowledge_agent.models.user import User
from tests.conftest import TEST_PASSWORD

LOGIN = "/api/v1/auth/login"


def _login(client: TestClient, username: str, password: str):
    return client.post(LOGIN, json={"username": username, "password": password})


def test_password_hash_is_argon2id_and_verifiable() -> None:
    hashed = hash_password("A-Long-Test-Password-1")

    assert hashed.startswith("$argon2id$")
    assert verify_password("A-Long-Test-Password-1", hashed) is True
    assert verify_password("wrong", hashed) is False
    assert verify_password("x", "not-a-hash") is False


def test_login_success_returns_token_and_user(client: TestClient, as_user) -> None:
    as_user(None)
    response = _login(client, "ADMIN", TEST_PASSWORD)

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["token_type"] == "bearer"
    assert data["expires_in"] == 30 * 60
    assert data["user"]["username"] == "admin"
    assert data["user"]["role"] == "ADMIN"
    assert data["access_token"]
    assert "password" not in response.text.lower()
    assert "argon2" not in response.text.lower()


def test_login_wrong_password_and_unknown_user_are_indistinguishable(
    client: TestClient, as_user
) -> None:
    as_user(None)
    wrong = _login(client, "admin", "definitely-wrong")
    unknown = _login(client, "nobody", "definitely-wrong")

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["code"] == unknown.json()["error"]["code"]
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]


def test_disabled_user_cannot_login(
    client: TestClient, as_user, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        user = db.query(User).filter(User.username == "employee").one()
        user.is_active = False
        db.commit()

    as_user(None)
    response = _login(client, "employee", TEST_PASSWORD)

    assert response.status_code == 401
    assert response.json()["error"]["message"] == "用户名或密码错误"


def test_me_requires_authentication(anon_client: TestClient) -> None:
    response = anon_client.get("/api/v1/auth/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"
    assert response.headers["www-authenticate"] == "Bearer"


def test_me_returns_current_user(client: TestClient) -> None:
    response = client.get("/api/v1/auth/me")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["username"] == "admin"
    assert data["role"] == "ADMIN"


def test_malformed_token_is_rejected(anon_client: TestClient) -> None:
    anon_client.headers["Authorization"] = "Bearer not-a-jwt"

    response = anon_client.get("/api/v1/auth/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_TOKEN"


def test_token_signed_with_wrong_secret_is_rejected(anon_client: TestClient, auth_env) -> None:
    user = auth_env.users["EMPLOYEE"].user
    forged = jwt.encode(
        {
            "sub": str(user.id),
            "username": user.username,
            "ver": 0,
            "iat": int(datetime.now(UTC).timestamp()),
            "exp": int((datetime.now(UTC) + timedelta(minutes=5)).timestamp()),
        },
        "a-different-secret-that-is-long-enough-0123456789",
        algorithm="HS256",
    )
    anon_client.headers["Authorization"] = f"Bearer {forged}"

    response = anon_client.get("/api/v1/auth/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_TOKEN"


def test_expired_token_is_rejected(anon_client: TestClient, auth_env) -> None:
    user = auth_env.users["EMPLOYEE"].user
    token, _ = create_access_token(
        user,
        now=datetime.now(UTC) - timedelta(hours=2),
        expires_minutes=30,
    )
    anon_client.headers["Authorization"] = f"Bearer {token}"

    response = anon_client.get("/api/v1/auth/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_TOKEN"


def test_logout_revokes_existing_token(
    anon_client: TestClient, auth_env, session_factory: sessionmaker[Session]
) -> None:
    token = auth_env.token("EMPLOYEE")
    anon_client.headers["Authorization"] = f"Bearer {token}"

    logout = anon_client.post("/api/v1/auth/logout")
    assert logout.status_code == 200

    after = anon_client.get("/api/v1/auth/me")
    assert after.status_code == 401
    assert after.json()["error"]["code"] == "INVALID_TOKEN"

    with session_factory() as db:
        user = db.query(User).filter(User.username == "employee").one()
        assert user.token_version == 1


def test_change_password_rotates_token_and_password(anon_client: TestClient, auth_env) -> None:
    anon_client.headers["Authorization"] = f"Bearer {auth_env.token('EMPLOYEE')}"
    new_password = "New-Test-Password-456"

    response = anon_client.post(
        "/api/v1/auth/change-password",
        json={"current_password": TEST_PASSWORD, "new_password": new_password},
    )

    assert response.status_code == 200
    new_token = response.json()["data"]["access_token"]

    # 旧 Token 立即失效
    anon_client.headers["Authorization"] = f"Bearer {auth_env.token('EMPLOYEE')}"
    assert anon_client.get("/api/v1/auth/me").status_code == 401

    # 旧密码失效，新密码可登录
    assert _login(anon_client, "employee", TEST_PASSWORD).status_code == 401
    login = _login(anon_client, "employee", new_password)
    assert login.status_code == 200

    anon_client.headers["Authorization"] = f"Bearer {new_token}"
    assert anon_client.get("/api/v1/auth/me").status_code == 200


def test_change_password_rejects_wrong_current_password(anon_client: TestClient, auth_env) -> None:
    anon_client.headers["Authorization"] = f"Bearer {auth_env.token('EMPLOYEE')}"

    response = anon_client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "wrong-password", "new_password": "New-Test-Password-456"},
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_login_rate_limit_locks_after_repeated_failures(client: TestClient, as_user) -> None:
    as_user(None)
    for _ in range(4):
        assert _login(client, "employee", "wrong-password").status_code == 401

    locked = _login(client, "employee", "wrong-password")
    assert locked.status_code == 429
    assert locked.json()["error"]["code"] == "LOGIN_RATE_LIMITED"
    assert int(locked.headers["retry-after"]) > 0

    # 锁定期间即使密码正确也拒绝
    assert _login(client, "employee", TEST_PASSWORD).status_code == 429


def test_missing_jwt_secret_fails_closed(auth_env) -> None:
    user = auth_env.users["ADMIN"].user
    settings = Settings(jwt_secret_key=None)

    with pytest.raises(AuthNotConfiguredError):
        create_access_token(user, settings=settings)


def test_short_jwt_secret_fails_closed(auth_env) -> None:
    settings = Settings(jwt_secret_key="too-short")

    with pytest.raises(AuthNotConfiguredError):
        decode_access_token("anything", settings=settings)
