"""工单管理页：IT 支持与管理员处理全部工单。"""

from __future__ import annotations

import streamlit as st
from frontend.api_client import ApiError
from frontend.components.ticket_card import render_ticket_detail
from frontend.state import ensure_support, flash, get_client
from frontend.theme import TICKET_STATUS_LABELS, page_header

ensure_support()
client = get_client()

_ALLOWED_TRANSITIONS = {
    "NEW": ["IN_PROGRESS", "CANCELLED"],
    "IN_PROGRESS": ["WAITING_USER", "RESOLVED", "CANCELLED"],
    "WAITING_USER": ["IN_PROGRESS", "CANCELLED"],
    "RESOLVED": ["CLOSED", "IN_PROGRESS"],
    "CLOSED": [],
    "CANCELLED": [],
}

page_header(
    "工单管理",
    "查看全部工单、补充沟通记录并推进状态。状态流转由后端状态机最终校验。",
    eyebrow="Service Operations",
)

f1, f2, f3 = st.columns([1, 1, 2])
status_filter = f1.selectbox(
    "状态筛选",
    ["全部", *list(TICKET_STATUS_LABELS)],
    format_func=lambda value: "全部" if value == "全部" else TICKET_STATUS_LABELS[value],
)
priority_filter = f2.selectbox(
    "优先级筛选",
    ["全部", "LOW", "NORMAL", "HIGH", "URGENT"],
    format_func=lambda value: (
        "全部"
        if value == "全部"
        else {"LOW": "低", "NORMAL": "普通", "HIGH": "高", "URGENT": "紧急"}[value]
    ),
)
if f3.button("刷新", use_container_width=True):
    st.rerun()

try:
    listing = client.list_tickets(
        status=None if status_filter == "全部" else status_filter,
        priority=None if priority_filter == "全部" else priority_filter,
        limit=50,
        offset=0,
    )
except ApiError as exc:
    st.error(exc.message)
    st.stop()

items = listing["items"]
if not items:
    st.info("当前筛选条件下没有工单。")
    st.stop()

options = {item["id"]: item for item in items}
selected_id = st.selectbox(
    "选择工单",
    list(options),
    format_func=lambda ticket_id: (
        f"{options[ticket_id]['ticket_no']} · {options[ticket_id]['title']} "
        f"· {TICKET_STATUS_LABELS.get(options[ticket_id]['status'], options[ticket_id]['status'])}"
    ),
)

try:
    ticket = client.get_ticket(int(selected_id))
except ApiError as exc:
    st.error(exc.message)
    st.stop()

st.divider()
render_ticket_detail(ticket, show_requester=True)

st.divider()
st.markdown('<div class="eka-section-title">添加沟通记录</div>', unsafe_allow_html=True)
with st.form(f"comment-form-{selected_id}", clear_on_submit=True):
    content = st.text_area("评论内容", max_chars=2000, height=90)
    if st.form_submit_button("添加评论", type="primary"):
        if not content.strip():
            st.error("评论内容不能为空。")
        else:
            try:
                client.add_comment(int(selected_id), content.strip())
            except ApiError as exc:
                st.error(exc.message)
            else:
                flash("success", "评论已添加。")
                st.rerun()

targets = _ALLOWED_TRANSITIONS.get(str(ticket["status"]), [])
st.markdown('<div class="eka-section-title">推进状态</div>', unsafe_allow_html=True)
if not targets:
    st.caption("该工单已处于终态，不能继续流转。")
else:
    note = st.text_input("处理备注（可选）", key=f"transition-note-{selected_id}")
    columns = st.columns(len(targets))
    for column, target in zip(columns, targets, strict=False):
        label = TICKET_STATUS_LABELS.get(target, target)
        if column.button(label, key=f"transition-{selected_id}-{target}", use_container_width=True):
            try:
                client.transition_ticket(int(selected_id), target, note.strip() or None)
            except ApiError as exc:
                st.error(exc.message)
            else:
                flash("success", f"工单状态已更新为 {label}。")
                st.rerun()
