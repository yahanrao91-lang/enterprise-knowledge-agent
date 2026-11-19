# ruff: noqa: E501
"""登录与密码修改界面。"""

from __future__ import annotations

import streamlit as st

from frontend.api_client import ApiClient, ApiError
from frontend.state import clear_login, flash, set_login, set_token


def render_login(client: ApiClient, *, notice: str | None = None) -> None:
    left, right = st.columns([1.05, 0.95], gap="large")

    with left:
        st.markdown(
            """
            <div style="padding: 3.2rem 0 0 .6rem;">
              <div class="eka-eyebrow" style="color:#4F46E5;">Enterprise Knowledge · Service Desk</div>
              <h1 style="font-size:2.6rem; line-height:1.12; letter-spacing:-.03em; color:#0F172A; margin:.4rem 0 1rem 0;">
                让每一次 IT 求助<br/>都得到有依据的回应
              </h1>
              <p style="color:#475569; font-size:1.02rem; line-height:1.75; max-width:520px;">
                企业智能知识库与 AI 工单处理 Agent。检索内部知识、生成引用回答，
                写操作先预览后确认，全程按角色与数据归属授权。
              </p>
              <div style="display:flex; gap:1.6rem; margin-top:2rem; color:#334155;">
                <div><div style="font-size:1.4rem; font-weight:750;">RAG</div>
                     <div class="eka-muted">混合检索与引用</div></div>
                <div><div style="font-size:1.4rem; font-weight:750;">RBAC</div>
                     <div class="eka-muted">后端强制授权</div></div>
                <div><div style="font-size:1.4rem; font-weight:750;">Human</div>
                     <div class="eka-muted">写操作人工确认</div></div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with right, st.container(border=True):
        st.markdown("### 登录工作台")
        st.caption("使用管理员分配的本地账号登录。")
        if notice:
            st.warning(notice)
        if st.session_state.pop("_login_error", None):
            st.error(st.session_state.pop("_login_error_message", "登录失败"))

        with st.form("login_form", clear_on_submit=False):
            username = st.text_input("用户名", placeholder="例如 admin", autocomplete="username")
            password = st.text_input(
                "密码",
                type="password",
                placeholder="请输入密码",
                autocomplete="current-password",
            )
            submitted = st.form_submit_button("登录", type="primary", use_container_width=True)

        if submitted:
            if not username.strip() or not password:
                st.error("请输入用户名和密码。")
                return
            try:
                payload = client.login(username.strip(), password)
            except ApiError as exc:
                st.error(_login_error(exc))
                return
            set_login(payload)
            st.rerun()

        st.caption("忘记密码请联系管理员；管理员可通过脚本创建或重置账号。")


def _login_error(exc: ApiError) -> str:
    if exc.code == "AUTH_NOT_CONFIGURED":
        return "服务端尚未配置 JWT_SECRET_KEY（至少 32 字符），认证功能不可用。"
    if exc.code == "LOGIN_RATE_LIMITED":
        retry = exc.details.get("retry_after_seconds", "几分钟")
        return f"登录失败次数过多，请在 {retry} 秒后重试。"
    if exc.code == "NETWORK_ERROR":
        return exc.message
    return "用户名或密码错误。"


def render_change_password(client: ApiClient) -> None:
    with st.sidebar.expander("修改密码"):
        with st.form("change_password_form", clear_on_submit=True):
            current = st.text_input("当前密码", type="password")
            new = st.text_input("新密码", type="password", help="至少 12 位")
            confirm = st.text_input("确认新密码", type="password")
            submitted = st.form_submit_button("更新密码", use_container_width=True)

        if submitted:
            if len(new) < 12:
                st.error("新密码至少 12 位。")
            elif new != confirm:
                st.error("两次输入的新密码不一致。")
            elif new == current:
                st.error("新密码不能与当前密码相同。")
            else:
                try:
                    payload = client.change_password(current, new)
                except ApiError as exc:
                    st.error(exc.message)
                else:
                    set_token(payload["access_token"])
                    flash("success", "密码已修改，旧登录凭证已失效。")
                    st.rerun()


def render_logout() -> None:
    if st.sidebar.button("退出登录", use_container_width=True):
        clear_login()
        st.rerun()
