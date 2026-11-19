"""Streamlit 会话状态。

JWT 只保存在 st.session_state，不写 Cookie、不写文件、不写日志。
"""

from __future__ import annotations

import os
from typing import Any

import streamlit as st

from frontend.api_client import DEFAULT_BASE_URL, ApiClient, ApiError

_SESSION_KEYS = (
    "api_token",
    "current_user",
    "chat_messages",
    "chat_session_id",
    "active_pending",
    "chat_loaded_once",
)


def get_client() -> ApiClient:
    if "api_client" not in st.session_state:
        base_url = os.getenv("EKA_API_BASE_URL", DEFAULT_BASE_URL)
        st.session_state.api_client = ApiClient(base_url)
    client: ApiClient = st.session_state.api_client
    client.set_token(st.session_state.get("api_token"))
    return client


def set_login(login_payload: dict[str, Any]) -> None:
    st.session_state.api_token = login_payload["access_token"]
    st.session_state.current_user = login_payload["user"]
    st.session_state.chat_messages = []
    st.session_state.chat_session_id = None
    st.session_state.active_pending = None
    st.session_state.chat_loaded_once = False


def set_token(token: str) -> None:
    st.session_state.api_token = token


def current_user() -> dict[str, Any] | None:
    return st.session_state.get("current_user")


def role() -> str:
    user = current_user() or {}
    return str(user.get("role", "EMPLOYEE"))


def is_admin() -> bool:
    return role() == "ADMIN"


def is_support() -> bool:
    return role() in {"IT_SUPPORT", "ADMIN"}


def clear_login() -> None:
    client = get_client()
    try:
        if client.is_authenticated:
            client.logout()
    except ApiError:
        pass
    client.clear_token()
    st.session_state.api_token = None
    st.session_state.current_user = None
    for key in _SESSION_KEYS:
        st.session_state.pop(key, None)


def handle_auth_failure(exc: ApiError) -> None:
    """401 时清理本地状态并由调用方提示重新登录。"""
    if exc.is_unauthorized:
        st.session_state.api_token = None
        st.session_state.current_user = None
        for key in _SESSION_KEYS:
            st.session_state.pop(key, None)


def flash(kind: str, message: str) -> None:
    st.session_state["_flash"] = (kind, message)


def render_flash() -> None:
    item = st.session_state.pop("_flash", None)
    if not item:
        return
    kind, message = item
    if kind == "success":
        st.success(message)
    elif kind == "warning":
        st.warning(message)
    else:
        st.error(message)


def ensure_authenticated() -> dict[str, Any]:
    user = current_user()
    if not st.session_state.get("api_token") or user is None:
        st.warning("请先登录。")
        st.stop()
    return user


def ensure_admin() -> None:
    ensure_authenticated()
    if not is_admin():
        st.error("该页面仅管理员可访问。")
        st.stop()


def ensure_support() -> None:
    ensure_authenticated()
    if not is_support():
        st.error("该页面仅 IT 支持与管理员可访问。")
        st.stop()
