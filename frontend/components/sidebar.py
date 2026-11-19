"""侧边栏品牌与当前用户信息。"""

from __future__ import annotations

import html

import streamlit as st

from frontend.theme import role_label


def render_sidebar(user: dict) -> None:
    name = html.escape(str(user.get("display_name", "")))
    username = html.escape(str(user.get("username", "")))
    department = html.escape(str(user.get("department", "")))
    role = role_label(str(user.get("role", "")))

    st.sidebar.markdown(
        """
        <div class="eka-brand">
          <div class="eka-brand-mark">✦</div>
          <div>
            <div class="eka-brand-title">企业智能知识库</div>
            <div class="eka-brand-sub">AI SERVICE DESK</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.sidebar.markdown(
        f"""
        <div class="eka-user-card">
          <div class="eka-user-name">{name}</div>
          <div class="eka-user-meta">@{username} · {department}</div>
          <div class="eka-user-meta">{role}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
