"""Streamlit 工作台入口。

启动：streamlit run frontend/app.py
前端只通过 FastAPI 访问数据；登录后按角色展示导航，权限最终由后端校验。
"""

from __future__ import annotations

import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import streamlit as st  # noqa: E402

from frontend.api_client import ApiError  # noqa: E402
from frontend.auth import (  # noqa: E402
    render_change_password,
    render_login,
    render_logout,
)
from frontend.components.sidebar import render_sidebar  # noqa: E402
from frontend.state import (  # noqa: E402
    get_client,
    handle_auth_failure,
    is_admin,
    is_support,
    render_flash,
)
from frontend.theme import inject_css  # noqa: E402

st.set_page_config(
    page_title="企业智能知识库 · AI 工单工作台",
    page_icon="✦",
    layout="wide",
    initial_sidebar_state="expanded",
)

inject_css()
client = get_client()

if not client.is_authenticated:
    inject_css(login=True)
    render_login(client)
    st.stop()

try:
    user = client.me()
except ApiError as exc:
    handle_auth_failure(exc)
    inject_css(login=True)
    render_login(
        client,
        notice="登录状态已失效，请重新登录。" if exc.is_unauthorized else exc.message,
    )
    st.stop()

st.session_state.current_user = user
render_sidebar(user)
render_flash()

pages = [
    st.Page(
        "views/assistant.py",
        title="AI 助手",
        icon=":material/auto_awesome:",
        default=True,
    ),
    st.Page(
        "views/my_tickets.py",
        title="我的工单",
        icon=":material/confirmation_number:",
    ),
]
if is_support():
    pages.append(
        st.Page(
            "views/ticket_management.py",
            title="工单管理",
            icon=":material/support_agent:",
        )
    )
if is_admin():
    pages.append(
        st.Page(
            "views/knowledge_management.py",
            title="知识库管理",
            icon=":material/library_books:",
        )
    )
    pages.append(
        st.Page(
            "views/admin_dashboard.py",
            title="管理员看板",
            icon=":material/insights:",
        )
    )

navigation = st.navigation(pages)
navigation.run()

st.sidebar.divider()
st.sidebar.caption("本地演示环境 · 非生产部署")
render_change_password(client)
render_logout()
