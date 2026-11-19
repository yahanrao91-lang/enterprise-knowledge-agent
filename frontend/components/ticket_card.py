# ruff: noqa: E501
"""工单摘要与详情展示。"""

from __future__ import annotations

import html

import streamlit as st

from frontend.theme import (
    PRIORITY_LABELS,
    TICKET_STATUS_LABELS,
    priority_badge,
    status_badge,
)


def render_ticket_summary(ticket: dict, *, show_requester: bool = False) -> None:
    ticket_no = html.escape(str(ticket.get("ticket_no", "")))
    title = html.escape(str(ticket.get("title", "")))
    category = html.escape(str(ticket.get("category", "")))
    created = html.escape(str(ticket.get("created_at", ""))[:19].replace("T", " "))
    requester = html.escape(str(ticket.get("requester_name", "")))
    department = html.escape(str(ticket.get("requester_department", "")))

    with st.container(border=True):
        head, meta = st.columns([3, 1])
        with head:
            st.markdown(
                f"""
                <div class="eka-muted" style="font-family:monospace;">{ticket_no}</div>
                <div style="font-weight:700; font-size:1.02rem; margin:.1rem 0 .35rem 0;">{title}</div>
                <div style="display:flex; gap:.45rem; flex-wrap:wrap;">
                  {status_badge(str(ticket.get("status", "")))}
                  {priority_badge(str(ticket.get("priority", "")))}
                  <span class="eka-badge eka-badge-neutral">{category}</span>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with meta:
            owner = f"{requester} · {department}" if show_requester else ""
            st.markdown(
                f"""
                <div style="text-align:right; color:#64748B; font-size:.8rem; line-height:1.7;">
                  <div>{created}</div>
                  <div>{owner}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )


def render_ticket_detail(ticket: dict, *, show_requester: bool = True) -> None:
    st.markdown(
        f"""
        <div style="font-family:monospace; color:#64748B;">{html.escape(str(ticket.get("ticket_no", "")))}</div>
        <h3 style="margin:.15rem 0 .5rem 0;">{html.escape(str(ticket.get("title", "")))}</h3>
        <div style="display:flex; gap:.45rem; flex-wrap:wrap; margin-bottom:.8rem;">
          {status_badge(str(ticket.get("status", "")))}
          {priority_badge(str(ticket.get("priority", "")))}
          <span class="eka-badge eka-badge-neutral">{html.escape(str(ticket.get("category", "")))}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    c1, c2, c3 = st.columns(3)
    c1.metric(
        "优先级", PRIORITY_LABELS.get(str(ticket.get("priority")), str(ticket.get("priority")))
    )
    c2.metric(
        "状态", TICKET_STATUS_LABELS.get(str(ticket.get("status")), str(ticket.get("status")))
    )
    c3.metric("评论数", str(len(ticket.get("comments") or [])))

    st.markdown("**问题描述**")
    st.markdown(f"> {str(ticket.get('description', '')).replace(chr(10), chr(10) + '> ')}")

    if show_requester:
        st.caption(
            f"请求人：{ticket.get('requester_name', '')} · "
            f"部门：{ticket.get('requester_department', '')} · "
            f"创建时间：{str(ticket.get('created_at', ''))[:19].replace('T', ' ')}"
        )

    comments = ticket.get("comments") or []
    st.markdown(f"**沟通记录 · {len(comments)} 条**")
    if not comments:
        st.caption("暂无评论。")
    for comment in comments:
        author = html.escape(str(comment.get("author_name", "")))
        author_type = html.escape(str(comment.get("author_type", "")))
        created = html.escape(str(comment.get("created_at", ""))[:19].replace("T", " "))
        content = html.escape(str(comment.get("content", "")))
        st.markdown(
            f"""
            <div style="border-left:3px solid #CBD5E1; padding:.2rem 0 .2rem .75rem; margin:.45rem 0;">
              <div class="eka-muted">{author} · {author_type} · {created}</div>
              <div style="white-space:pre-wrap; margin-top:.15rem;">{content}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
