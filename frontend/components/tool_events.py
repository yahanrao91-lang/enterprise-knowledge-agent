# ruff: noqa: E501
"""Agent 工具调用时间线。"""

from __future__ import annotations

import html

import streamlit as st

from frontend.theme import TOOL_LABELS, badge

_STATUS_TONES = {
    "completed": "success",
    "failed": "danger",
    "pending": "warning",
    "rejected": "danger",
}

_STATUS_LABELS = {
    "completed": "完成",
    "failed": "失败",
    "pending": "待确认",
    "rejected": "已拒绝",
}


def render_tool_events(events: list[dict] | None) -> None:
    if not events:
        return
    with st.expander(f"工具调用 · {len(events)} 次"):
        for event in events:
            status = str(event.get("status", ""))
            label = TOOL_LABELS.get(str(event.get("tool_name")), str(event.get("tool_name")))
            tone = _STATUS_TONES.get(status, "neutral")
            status_label = _STATUS_LABELS.get(status, status)
            error = event.get("error_message")
            st.markdown(
                f"""
                <div style="display:flex; align-items:center; gap:.6rem; padding:.35rem 0; border-bottom:1px solid #EEF2F7;">
                  <span style="font-weight:650; color:#334155;">{html.escape(label)}</span>
                  {badge(status_label, tone)}
                  <span class="eka-muted" style="margin-left:auto; font-family:monospace; font-size:.74rem;">{html.escape(str(event.get("tool_call_id", ""))[:14])}</span>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if error:
                st.caption(f"错误：{error}")
