"""Pending Action 确认卡片。

写操作只能在这里通过显式按钮确认；模型文本无法触发执行。
"""

from __future__ import annotations

import html
import json
from typing import Any

import streamlit as st

from frontend.api_client import ApiClient, ApiError
from frontend.theme import TOOL_LABELS, badge

_FIELD_LABELS = {
    "title": "标题",
    "description": "问题描述",
    "requester_name": "请求人",
    "requester_department": "部门",
    "category": "分类",
    "priority": "优先级",
    "ticket_no": "工单编号",
    "ticket_title": "工单标题",
    "current_status": "当前状态",
    "author_name": "评论人",
    "content": "评论内容",
    "from_status": "原状态",
    "to_status": "目标状态",
    "comment": "处理备注",
}

_ORDER = (
    "title",
    "description",
    "ticket_no",
    "ticket_title",
    "requester_name",
    "requester_department",
    "category",
    "priority",
    "current_status",
    "from_status",
    "to_status",
    "author_name",
    "content",
    "comment",
)


def _display(value: Any) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def render_pending_action(
    action: dict,
    client: ApiClient,
    *,
    context: str = "chat",
) -> tuple[str, dict] | None:
    action_id = str(action.get("action_id", ""))
    preview = action.get("preview") or {}
    tool_name = str(action.get("tool_name", preview.get("action", "")))
    tool_label = TOOL_LABELS.get(tool_name, tool_name)
    fields: dict[str, Any] = preview.get("fields") or {}
    warnings: list[str] = list(preview.get("warnings") or [])

    st.markdown(
        f"""
        <div class="eka-pending">
          <div class="eka-pending-title">待确认写操作 · {html.escape(tool_label)}</div>
          <div class="eka-pending-sub">确认前不会写入任何业务数据。请核对以下内容。</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown(f"**{html.escape(str(preview.get('summary', tool_label)))}**")

    ordered = [key for key in _ORDER if key in fields]
    ordered += [key for key in fields if key not in ordered]
    for key in ordered:
        label = _FIELD_LABELS.get(key, key)
        st.markdown(f"- **{label}**：{html.escape(_display(fields[key]))}")
    for warning in warnings:
        st.warning(warning)
    st.caption(
        f"过期时间：{action.get('expires_at', '未知')} · 状态：{badge('待确认', 'warning')}",
        unsafe_allow_html=True,
    )

    confirm_col, cancel_col = st.columns([1, 1])
    if confirm_col.button(
        "确认执行",
        type="primary",
        key=f"confirm-action-{context}-{action_id}",
        use_container_width=True,
    ):
        try:
            return "confirm", client.confirm_action(action_id)
        except ApiError as exc:
            st.error(exc.message)
            return None

    if cancel_col.button(
        "取消操作",
        key=f"cancel-action-{context}-{action_id}",
        use_container_width=True,
    ):
        try:
            return "cancel", client.cancel_action(action_id)
        except ApiError as exc:
            st.error(exc.message)
            return None
    return None
