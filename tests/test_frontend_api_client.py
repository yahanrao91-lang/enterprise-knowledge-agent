"""前端 API 客户端：请求头、错误映射与 401 清理（不启动 Streamlit）。"""

import json

import httpx
import pytest
from frontend.api_client import ApiClient, ApiError


def _envelope(data=None, *, success=True, error=None):
    return {"success": success, "data": data, "error": error}


def _client(handler) -> ApiClient:
    return ApiClient(
        "http://backend.test/api/v1",
        transport=httpx.MockTransport(handler),
    )


def test_login_posts_credentials_without_authorization_header() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["path"] = request.url.path
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json=_envelope(
                {
                    "access_token": "token-abc",
                    "token_type": "bearer",
                    "expires_in": 1800,
                    "user": {"username": "admin", "role": "ADMIN"},
                }
            ),
        )

    client = _client(handler)
    data = client.login("admin", "secret-password")

    assert captured == {
        "method": "POST",
        "path": "/api/v1/auth/login",
        "auth": None,
        "body": {"username": "admin", "password": "secret-password"},
    }
    assert data["access_token"] == "token-abc"
    assert client.is_authenticated is True


def test_authenticated_request_sends_bearer_header() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("Authorization")
        captured["path"] = request.url.path
        return httpx.Response(200, json=_envelope({"id": 1}))

    client = _client(handler)
    client.set_token("token-abc")
    client.me()

    assert captured["auth"] == "Bearer token-abc"
    assert captured["path"] == "/api/v1/auth/me"


def test_401_clears_token_and_maps_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json=_envelope(
                success=False,
                error={"code": "INVALID_TOKEN", "message": "登录凭证无效或已过期"},
            ),
        )

    client = _client(handler)
    client.set_token("expired-token")

    with pytest.raises(ApiError) as excinfo:
        client.me()

    assert excinfo.value.status_code == 401
    assert excinfo.value.code == "INVALID_TOKEN"
    assert excinfo.value.is_unauthorized is True
    assert client.is_authenticated is False


def test_403_and_404_map_to_typed_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/403"):
            return httpx.Response(
                403,
                json=_envelope(success=False, error={"code": "FORBIDDEN", "message": "无权访问"}),
            )
        return httpx.Response(404, json=_envelope(success=False, error=None))

    client = _client(handler)

    with pytest.raises(ApiError) as forbidden:
        client.get("/403")
    assert forbidden.value.is_forbidden is True
    assert forbidden.value.code == "FORBIDDEN"
    assert forbidden.value.message == "无权访问"

    with pytest.raises(ApiError) as missing:
        client.get("/missing")
    assert missing.value.is_not_found is True
    assert missing.value.code == "NOT_FOUND"
    assert missing.value.message == "请求的资源不存在。"


def test_422_without_envelope_uses_validation_fallback() -> None:
    client = _client(lambda request: httpx.Response(422, json={}))

    with pytest.raises(ApiError) as excinfo:
        client.post("/tickets", json={})

    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "VALIDATION_ERROR"
    assert "不符合要求" in excinfo.value.message


def test_server_error_is_mapped() -> None:
    client = _client(lambda request: httpx.Response(500, text="boom"))

    with pytest.raises(ApiError) as excinfo:
        client.get("/tickets")

    assert excinfo.value.status_code == 500
    assert excinfo.value.code == "INTERNAL_ERROR"


def test_network_error_is_mapped_without_leaking_token() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = _client(handler)
    client.set_token("super-secret-token")

    with pytest.raises(ApiError) as excinfo:
        client.get("/tickets")

    assert excinfo.value.code == "NETWORK_ERROR"
    assert "FastAPI" in excinfo.value.message
    assert "super-secret-token" not in str(excinfo.value)


def test_confirm_and_cancel_use_action_endpoints() -> None:
    paths: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append((request.method, request.url.path))
        return httpx.Response(
            200,
            json=_envelope(
                {
                    "session_id": "s",
                    "action_id": "a",
                    "status": "EXECUTED",
                    "reply": "done",
                }
            ),
        )

    client = _client(handler)
    client.set_token("token")
    client.confirm_action("action-1")
    client.cancel_action("action-1")

    assert paths == [
        ("POST", "/api/v1/agent/actions/action-1/confirm"),
        ("POST", "/api/v1/agent/actions/action-1/cancel"),
    ]


def test_upload_document_sends_multipart_form() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["content_type"] = request.headers["content-type"]
        captured["body"] = request.content
        return httpx.Response(201, json=_envelope({"document_id": 1, "document_code": "KB-0001"}))

    client = _client(handler)
    client.set_token("token")
    data = client.upload_document(
        "guide.md",
        b"# VPN\n\nrestart",
        content_type="text/markdown",
        title="VPN 指南",
        category="VPN",
    )

    assert data["document_id"] == 1
    assert captured["content_type"].startswith("multipart/form-data")
    assert b'name="category"' in captured["body"]
    assert b"VPN" in captured["body"]


def test_search_knowledge_posts_query() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=_envelope({"results": [], "meta": {}}))

    client = _client(handler)
    client.set_token("token")
    client.search_knowledge("VPN 连不上", top_k=3)

    assert captured == {
        "path": "/api/v1/knowledge/search",
        "body": {"query": "VPN 连不上", "top_k": 3},
    }
