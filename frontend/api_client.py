"""FastAPI HTTP 客户端。

前端唯一的数据入口：不导入 SQLAlchemy、Chroma、Embedding 或业务 Service。
JWT 只保存在调用方的 st.session_state 中，本模块不写日志、不落盘。
"""

from __future__ import annotations

from typing import Any

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8000/api/v1"
DEFAULT_TIMEOUT = 30.0


class ApiError(Exception):
    """后端错误或网络错误；message 可直接展示给用户。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        code: str = "NETWORK_ERROR",
        details: dict[str, Any] | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(message)

    @property
    def is_unauthorized(self) -> bool:
        return self.status_code == 401

    @property
    def is_forbidden(self) -> bool:
        return self.status_code == 403

    @property
    def is_not_found(self) -> bool:
        return self.status_code == 404


class ApiClient:
    """轻量同步客户端，便于 Streamlit 直接调用。"""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        transport: httpx.BaseTransport | None = None,
        trust_env: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        # 默认不读取系统代理：后端通常在本机，避免代理把 127.0.0.1 请求转走。
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            transport=transport,
            trust_env=trust_env,
        )
        self.token: str | None = None

    # ---- 认证状态 -------------------------------------------------
    def set_token(self, token: str | None) -> None:
        self.token = token

    def clear_token(self) -> None:
        self.token = None

    @property
    def is_authenticated(self) -> bool:
        return bool(self.token)

    def close(self) -> None:
        self._client.close()

    # ---- 底层请求 -------------------------------------------------
    def _request(
        self,
        method: str,
        path: str,
        *,
        auth: bool = True,
        full: bool = False,
        **kwargs: Any,
    ) -> Any:
        headers: dict[str, str] = {"Accept": "application/json"}
        if auth and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            response = self._client.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise ApiError(
                "无法连接后端服务，请确认 FastAPI 已启动。",
                code="NETWORK_ERROR",
            ) from exc

        payload: dict[str, Any] = {}
        if response.content:
            try:
                payload = response.json()
            except ValueError:
                payload = {}

        if response.status_code == 401 and auth:
            # Token 过期、被撤销或账号禁用：立即丢弃本地凭证，避免继续携带
            self.clear_token()

        if response.status_code >= 400:
            error = payload.get("error") or {}
            raise ApiError(
                error.get("message") or _fallback_message(response.status_code),
                status_code=response.status_code,
                code=error.get("code") or _fallback_code(response.status_code),
                details=error.get("details") or {},
            )
        if full:
            return {"data": payload.get("data"), "meta": payload.get("meta")}
        return payload.get("data")

    def get(self, path: str, *, full: bool = False, **kwargs: Any) -> Any:
        return self._request("GET", path, full=full, **kwargs)

    def post(self, path: str, **kwargs: Any) -> Any:
        return self._request("POST", path, **kwargs)

    def patch(self, path: str, **kwargs: Any) -> Any:
        return self._request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> Any:
        return self._request("DELETE", path, **kwargs)

    # ---- 认证 -----------------------------------------------------
    def login(self, username: str, password: str) -> dict[str, Any]:
        data = self._request(
            "POST",
            "/auth/login",
            auth=False,
            json={"username": username, "password": password},
        )
        self.token = data["access_token"]
        return data

    def me(self) -> dict[str, Any]:
        return self.get("/auth/me")

    def logout(self) -> dict[str, Any]:
        try:
            return self.post("/auth/logout")
        finally:
            self.clear_token()

    def change_password(self, current_password: str, new_password: str) -> dict[str, Any]:
        data = self.post(
            "/auth/change-password",
            json={
                "current_password": current_password,
                "new_password": new_password,
            },
        )
        self.token = data["access_token"]
        return data

    # ---- 工单 -----------------------------------------------------
    def list_tickets(
        self,
        *,
        status: str | None = None,
        priority: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        params = {
            key: value
            for key, value in {
                "status": status,
                "priority": priority,
                "category": category,
                "limit": limit,
                "offset": offset,
            }.items()
            if value is not None
        }
        envelope = self.get("/tickets", params=params, full=True)
        return {"items": envelope["data"] or [], "meta": envelope["meta"] or {}}

    def get_ticket(self, ticket_id: int) -> dict[str, Any]:
        return self.get(f"/tickets/{ticket_id}")

    def create_ticket(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.post("/tickets", json=payload)

    def add_comment(self, ticket_id: int, content: str) -> dict[str, Any]:
        return self.post(f"/tickets/{ticket_id}/comments", json={"content": content})

    def transition_ticket(
        self, ticket_id: int, target_status: str, note: str | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"target_status": target_status}
        if note:
            body["note"] = note
        return self.post(f"/tickets/{ticket_id}/transition", json=body)

    # ---- Agent ----------------------------------------------------
    def agent_status(self) -> dict[str, Any]:
        return self.get("/agent/status")

    def agent_chat(self, message: str, session_id: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"message": message}
        if session_id:
            body["session_id"] = session_id
        return self.post("/agent/chat", json=body, timeout=120.0)

    def list_agent_sessions(self, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        return self.get("/agent/sessions", params={"limit": limit, "offset": offset})

    def get_agent_session(self, session_id: str) -> dict[str, Any]:
        return self.get(f"/agent/sessions/{session_id}")

    def get_agent_messages(self, session_id: str) -> dict[str, Any]:
        return self.get(f"/agent/sessions/{session_id}/messages")

    def confirm_action(self, action_id: str) -> dict[str, Any]:
        return self.post(f"/agent/actions/{action_id}/confirm", timeout=120.0)

    def cancel_action(self, action_id: str) -> dict[str, Any]:
        return self.post(f"/agent/actions/{action_id}/cancel")

    # ---- 知识库 ---------------------------------------------------
    def list_documents(
        self, *, limit: int = 50, offset: int = 0, category: str | None = None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if category:
            params["category"] = category
        envelope = self.get("/knowledge/documents", params=params, full=True)
        return {"items": envelope["data"] or [], "meta": envelope["meta"] or {}}

    def upload_document(
        self,
        filename: str,
        content: bytes,
        *,
        content_type: str = "application/octet-stream",
        title: str | None = None,
        category: str = "OTHER",
        department: str | None = None,
        tags: str | None = None,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {"category": category}
        if title:
            data["title"] = title
        if department:
            data["department"] = department
        if tags:
            data["tags"] = tags
        return self.post(
            "/knowledge/documents",
            files={"file": (filename, content, content_type)},
            data=data,
            timeout=120.0,
        )

    def delete_document(self, document_id: int) -> dict[str, Any]:
        return self.delete(f"/knowledge/documents/{document_id}")

    def search_knowledge(self, query: str, *, top_k: int | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"query": query}
        if top_k is not None:
            body["top_k"] = top_k
        envelope = self._request("POST", "/knowledge/search", json=body, full=True)
        return {"items": envelope["data"] or [], "meta": envelope["meta"] or {}}

    def knowledge_stats(self) -> dict[str, Any]:
        return self.get("/knowledge/stats")

    def knowledge_integrity(self) -> dict[str, Any]:
        return self.get("/knowledge/integrity")

    # ---- 管理员 ---------------------------------------------------
    def admin_list_users(self, *, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        return self.get("/admin/users", params={"limit": limit, "offset": offset})

    def admin_create_user(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.post("/admin/users", json=payload)

    def admin_update_user(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        return self.patch(f"/admin/users/{user_id}", json=payload)

    def admin_stats(self) -> dict[str, Any]:
        return self.get("/admin/stats")

    def admin_audit(self, *, limit: int = 100) -> dict[str, Any]:
        return self.get("/admin/audit", params={"limit": limit})


def _fallback_code(status_code: int) -> str:
    return {
        400: "BAD_REQUEST",
        401: "AUTHENTICATION_REQUIRED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        409: "CONFLICT",
        422: "VALIDATION_ERROR",
        429: "RATE_LIMITED",
        500: "INTERNAL_ERROR",
        503: "SERVICE_UNAVAILABLE",
    }.get(status_code, "HTTP_ERROR")


def _fallback_message(status_code: int) -> str:
    return {
        401: "登录状态已失效，请重新登录。",
        403: "当前账号没有执行该操作的权限。",
        404: "请求的资源不存在。",
        422: "提交的内容不符合要求，请检查后重试。",
        429: "操作过于频繁，请稍后再试。",
        503: "服务暂不可用，请稍后再试。",
    }.get(status_code, f"请求失败（HTTP {status_code}）。")
