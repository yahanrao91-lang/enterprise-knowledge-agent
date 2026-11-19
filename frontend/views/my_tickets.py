"""我的工单页：员工提交与跟踪自己的工单。"""

from __future__ import annotations

import streamlit as st
from frontend.api_client import ApiError
from frontend.components.ticket_card import render_ticket_detail, render_ticket_summary
from frontend.state import ensure_authenticated, get_client, is_support
from frontend.theme import TICKET_STATUS_LABELS, page_header

ensure_authenticated()
client = get_client()

_CATEGORIES = ["VPN", "账号权限", "邮箱", "网络", "电脑硬件", "软件安装", "其他"]
_PRIORITIES = ["LOW", "NORMAL", "HIGH", "URGENT"]
_PAGE_SIZE = 8

st.session_state.setdefault("my_tickets_offset", 0)
st.session_state.setdefault("my_ticket_selected", None)

page_header(
    "我的工单" if not is_support() else "工单总览",
    "提交 IT 服务请求并跟踪处理进度。请求人姓名与部门由登录身份自动填充。",
    eyebrow="Service Requests",
)

with st.expander("＋ 提交新工单", expanded=False):
    with st.form("create_ticket_form", clear_on_submit=True):
        title = st.text_input("标题", max_chars=200, placeholder="一句话描述问题")
        description = st.text_area(
            "问题描述",
            max_chars=5000,
            height=120,
            placeholder="请说明现象、影响范围、已经尝试过的操作。",
        )
        c1, c2 = st.columns(2)
        category = c1.selectbox("分类", _CATEGORIES, index=0)
        priority = c2.selectbox("优先级", _PRIORITIES, index=1)
        submitted = st.form_submit_button("提交工单", type="primary")

    if submitted:
        if not title.strip() or not description.strip():
            st.error("请填写标题和问题描述。")
        else:
            try:
                ticket = client.create_ticket(
                    {
                        "title": title.strip(),
                        "description": description.strip(),
                        "category": category,
                        "priority": priority,
                    }
                )
            except ApiError as exc:
                st.error(exc.message)
            else:
                st.success(f"工单已创建：{ticket['ticket_no']}")
                st.session_state.my_tickets_offset = 0
                st.rerun()

f1, f2, f3 = st.columns([1, 1, 2])
status_filter = f1.selectbox(
    "状态",
    ["全部", *list(TICKET_STATUS_LABELS)],
    format_func=lambda value: "全部" if value == "全部" else TICKET_STATUS_LABELS[value],
)
priority_filter = f2.selectbox(
    "优先级",
    ["全部", "LOW", "NORMAL", "HIGH", "URGENT"],
    format_func=lambda value: (
        "全部"
        if value == "全部"
        else {"LOW": "低", "NORMAL": "普通", "HIGH": "高", "URGENT": "紧急"}[value]
    ),
)
if f3.button("刷新列表", use_container_width=True):
    st.rerun()

try:
    listing = client.list_tickets(
        status=None if status_filter == "全部" else status_filter,
        priority=None if priority_filter == "全部" else priority_filter,
        limit=_PAGE_SIZE,
        offset=st.session_state.my_tickets_offset,
    )
except ApiError as exc:
    st.error(exc.message)
    st.stop()

items = listing["items"]
meta = listing["meta"]
total = int(meta.get("total", len(items)))

if not items:
    st.info("暂无符合条件的工单。")
else:
    for ticket in items:
        render_ticket_summary(ticket, show_requester=is_support())
        if st.button(
            "查看详情",
            key=f"my-ticket-detail-{ticket['id']}",
            use_container_width=False,
        ):
            st.session_state.my_ticket_selected = ticket["id"]

selected_id = st.session_state.get("my_ticket_selected")
if selected_id:
    try:
        detail = client.get_ticket(int(selected_id))
    except ApiError as exc:
        st.error(exc.message)
        st.session_state.my_ticket_selected = None
    else:
        st.divider()
        render_ticket_detail(detail, show_requester=True)

st.caption(f"共 {total} 条 · 当前显示 {len(items)} 条")
nav_left, nav_right = st.columns([1, 1])
if nav_left.button("上一页", disabled=st.session_state.my_tickets_offset <= 0):
    st.session_state.my_tickets_offset = max(0, st.session_state.my_tickets_offset - _PAGE_SIZE)
    st.rerun()
if nav_right.button(
    "下一页",
    disabled=st.session_state.my_tickets_offset + _PAGE_SIZE >= total,
):
    st.session_state.my_tickets_offset += _PAGE_SIZE
    st.rerun()
