# ruff: noqa: E501
"""管理员看板：运行状态、用户管理与审计事件。"""

from __future__ import annotations

import json

import pandas as pd
import streamlit as st
from frontend.api_client import ApiError
from frontend.state import current_user, ensure_admin, flash, get_client
from frontend.theme import ROLE_LABELS, TICKET_STATUS_LABELS, badge, page_header

ensure_admin()
client = get_client()
me = current_user() or {}

page_header(
    "管理员看板",
    "系统运行状态、账号与权限管理、全量审计事件。统计只包含聚合数据，不展示任何密钥。",
    eyebrow="Administration",
)

try:
    stats = client.admin_stats()
except ApiError as exc:
    st.error(exc.message)
    st.stop()

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("用户", stats.get("users_total", 0))
c2.metric("有效用户", stats.get("users_active", 0))
c3.metric("工单", stats.get("tickets_total", 0))
c4.metric("知识文档", stats.get("documents_total", 0))
c5.metric("Agent 会话", stats.get("agent_sessions_total", 0))

tab_overview, tab_users, tab_audit = st.tabs(["运行总览", "用户管理", "审计事件"])

with tab_overview:
    chart_col, runtime_col = st.columns([1.4, 1])

    with chart_col:
        st.markdown('<div class="eka-section-title">工单状态分布</div>', unsafe_allow_html=True)
        status_rows = [
            {
                "状态": TICKET_STATUS_LABELS.get(status, status),
                "数量": int(count),
            }
            for status, count in (stats.get("tickets_by_status") or {}).items()
        ]
        frame = pd.DataFrame(status_rows)
        if frame["数量"].sum() == 0:
            st.info("还没有工单数据。")
        else:
            st.bar_chart(frame.set_index("状态"), color="#4F46E5", height=260)

        st.markdown('<div class="eka-section-title">用户角色分布</div>', unsafe_allow_html=True)
        role_rows = [
            {"角色": ROLE_LABELS.get(role, role), "人数": int(count)}
            for role, count in (stats.get("users_by_role") or {}).items()
        ]
        st.bar_chart(pd.DataFrame(role_rows).set_index("角色"), color="#0EA5E9", height=220)

    with runtime_col:
        st.markdown('<div class="eka-section-title">运行状态</div>', unsafe_allow_html=True)
        st.markdown(
            badge(
                "Agent 已启用" if stats.get("agent_enabled") else "Agent 未启用",
                "success" if stats.get("agent_enabled") else "neutral",
            )
            + " "
            + badge(
                "模型已配置" if stats.get("agent_provider_configured") else "模型未配置",
                "success" if stats.get("agent_provider_configured") else "warning",
            )
            + " "
            + badge(
                "JWT 已配置" if stats.get("jwt_configured") else "JWT 未配置",
                "success" if stats.get("jwt_configured") else "danger",
            ),
            unsafe_allow_html=True,
        )
        st.write("")
        st.markdown(
            f"**模型**：{stats.get('agent_provider_name', '-')} / {stats.get('agent_model_name', '-')}"
        )
        st.markdown(f"**文本块**：{stats.get('chunks_total', 0)}")
        st.markdown(
            f"**向量数**：{stats.get('vectors_total') if stats.get('vectors_total') is not None else '—'}"
        )
        healthy = stats.get("index_healthy")
        if healthy is True:
            st.success("向量索引一致性：正常")
        elif healthy is False:
            st.warning("向量索引一致性：异常")
        else:
            st.caption(f"向量索引检查：{stats.get('index_error') or '未执行'}")
        st.markdown(f"**待确认操作**：{stats.get('pending_actions_total', 0)}")

with tab_users:
    try:
        users = client.admin_list_users(limit=200, offset=0)
    except ApiError as exc:
        st.error(exc.message)
        users = {"total": 0, "items": []}

    st.caption(f"共 {users.get('total', 0)} 个账号")
    for user in users.get("items", []):
        with st.expander(
            f"{user['display_name']} · @{user['username']} · "
            f"{ROLE_LABELS.get(user['role'], user['role'])}"
            + ("" if user.get("is_active") else " · 已禁用")
        ):
            with st.form(f"user-form-{user['id']}"):
                c1, c2 = st.columns(2)
                display_name = c1.text_input("显示名", value=user["display_name"], max_chars=100)
                department = c2.text_input("部门", value=user["department"], max_chars=100)
                c3, c4 = st.columns(2)
                role = c3.selectbox(
                    "角色",
                    ["EMPLOYEE", "IT_SUPPORT", "ADMIN"],
                    index=["EMPLOYEE", "IT_SUPPORT", "ADMIN"].index(user["role"]),
                    format_func=lambda value: ROLE_LABELS.get(value, value),
                )
                is_active = c4.checkbox("账号启用", value=bool(user.get("is_active")))
                if st.form_submit_button("保存修改", type="primary"):
                    payload: dict = {}
                    if display_name.strip() and display_name != user["display_name"]:
                        payload["display_name"] = display_name.strip()
                    if department.strip() and department != user["department"]:
                        payload["department"] = department.strip()
                    if role != user["role"]:
                        payload["role"] = role
                    if is_active != bool(user.get("is_active")):
                        payload["is_active"] = is_active
                    if not payload:
                        st.info("没有需要保存的修改。")
                    else:
                        try:
                            client.admin_update_user(int(user["id"]), payload)
                        except ApiError as exc:
                            st.error(exc.message)
                        else:
                            flash("success", f"账号 {user['username']} 已更新。")
                            if user["id"] == me.get("id"):
                                flash("warning", "当前账号权限已变化，请重新登录。")
                            st.rerun()
            st.caption(
                f"创建：{str(user.get('created_at', ''))[:19].replace('T', ' ')} · "
                f"最近登录：{str(user.get('last_login_at') or '从未登录')[:19].replace('T', ' ')}"
            )

    st.divider()
    st.markdown('<div class="eka-section-title">创建账号</div>', unsafe_allow_html=True)
    with st.form("create-user-form", clear_on_submit=True):
        c1, c2 = st.columns(2)
        username = c1.text_input("用户名", max_chars=32, placeholder="字母、数字、点、下划线、横线")
        display_name = c2.text_input("显示名", max_chars=100)
        c3, c4 = st.columns(2)
        department = c3.text_input("部门", max_chars=100)
        role = c4.selectbox(
            "角色",
            ["EMPLOYEE", "IT_SUPPORT", "ADMIN"],
            format_func=lambda value: ROLE_LABELS.get(value, value),
        )
        password = st.text_input("初始密码", type="password", help="至少 12 位")
        if st.form_submit_button("创建账号", type="primary"):
            try:
                created = client.admin_create_user(
                    {
                        "username": username.strip(),
                        "display_name": display_name.strip(),
                        "department": department.strip(),
                        "role": role,
                        "password": password,
                    }
                )
            except ApiError as exc:
                st.error(exc.message)
            else:
                flash("success", f"账号 {created['username']} 已创建。")
                st.rerun()

with tab_audit:
    try:
        audit = client.admin_audit(limit=200)
    except ApiError as exc:
        st.error(exc.message)
        audit = {"items": []}

    rows = [
        {
            "时间": str(item.get("created_at", ""))[:19].replace("T", " "),
            "动作": item.get("action"),
            "操作人": item.get("actor_name"),
            "类型": item.get("actor_type"),
            "工单": item.get("ticket_id"),
            "详情": json.dumps(item.get("details") or {}, ensure_ascii=False)[:180],
        }
        for item in audit.get("items", [])
    ]
    if not rows:
        st.info("暂无审计事件。")
    else:
        st.dataframe(rows, use_container_width=True, hide_index=True)
