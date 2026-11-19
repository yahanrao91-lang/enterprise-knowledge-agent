"""AI 助手页：对话、引用、工具事件与待确认操作。"""

from __future__ import annotations

import streamlit as st
from frontend.api_client import ApiError
from frontend.components.citations import render_sources
from frontend.components.pending_action import render_pending_action
from frontend.components.tool_events import render_tool_events
from frontend.state import ensure_authenticated, get_client
from frontend.theme import PENDING_STATUS_LABELS, TOOL_LABELS, page_header

ensure_authenticated()
client = get_client()

st.session_state.setdefault("chat_messages", [])
st.session_state.setdefault("chat_session_id", None)
st.session_state.setdefault("active_pending", None)

page_header(
    "AI 服务助手",
    "检索内部知识、给出带引用的回答；创建工单等写操作会先展示预览，由你确认后才执行。",
    eyebrow="Knowledge-grounded Assistant",
)

status = None
try:
    status = client.agent_status()
except ApiError as exc:
    st.warning(exc.message)

if status and not status.get("provider_configured"):
    st.info(
        "AI 模型尚未配置。你仍然可以使用工单与知识库页面；配置 DEEPSEEK_API_KEY 后即可启用对话。"
    )

left, main = st.columns([0.29, 0.71], gap="large")

with left:
    st.markdown('<div class="eka-section-title">最近会话</div>', unsafe_allow_html=True)
    if st.button("＋ 新对话", type="primary", use_container_width=True):
        st.session_state.chat_messages = []
        st.session_state.chat_session_id = None
        st.session_state.active_pending = None
        st.rerun()

    try:
        sessions = client.list_agent_sessions(limit=12)
    except ApiError as exc:
        st.caption(exc.message)
        sessions = {"items": [], "total": 0}

    if not sessions["items"]:
        st.caption("还没有会话。发送第一条消息开始。")
    for item in sessions["items"]:
        session_id = item["session_id"]
        title = item.get("title") or "未命名会话"
        active = session_id == st.session_state.chat_session_id
        label = f"{'● ' if item.get('has_pending_action') else ''}{title[:26]}"
        if st.button(
            label,
            key=f"session-{session_id}",
            use_container_width=True,
            type="secondary" if not active else "primary",
        ):
            try:
                detail = client.get_agent_session(session_id)
                history = client.get_agent_messages(session_id)
            except ApiError as exc:
                st.error(exc.message)
            else:
                st.session_state.chat_session_id = session_id
                st.session_state.chat_messages = [
                    {
                        "role": str(msg.get("role", "")).lower(),
                        "content": msg.get("content") or "",
                        "sources": [],
                        "tool_events": [],
                        "pending_action": None,
                        "status": "completed",
                        "loaded": True,
                    }
                    for msg in history.get("messages", [])
                    if str(msg.get("role", "")).upper() in {"USER", "ASSISTANT"}
                    and msg.get("content")
                ]
                st.session_state.active_pending = detail.get("pending_action")
                st.rerun()
        st.caption(
            f"{item.get('message_count', 0)} 条消息 · "
            f"{str(item.get('updated_at', ''))[:16].replace('T', ' ')}"
        )

    if status:
        st.divider()
        st.caption(f"模型：{status.get('provider_name', '-')} / {status.get('model_name', '-')}")
        st.caption(f"工具轮次上限：{status.get('max_tool_rounds', '-')}")

with main:
    if not st.session_state.chat_messages:
        st.markdown(
            """
            <div style="text-align:center; padding:2.4rem 1rem 1.2rem 1rem;">
              <div style="font-size:2.4rem;">✦</div>
              <div style="font-size:1.25rem; font-weight:750; color:#0F172A; margin-top:.4rem;">
                今天需要什么帮助？
              </div>
              <div class="eka-muted" style="margin-top:.3rem;">
                例如：VPN 连不上怎么办？帮我创建一个邮箱权限工单。
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    for message in st.session_state.chat_messages:
        role = message.get("role", "assistant")
        # 仅使用单个 emoji 或内置角色头像，避免 Streamlit 把字符串当作图片路径加载
        avatar = None if role == "user" else "🤖"
        with st.chat_message(role, avatar=avatar):
            st.markdown(message.get("content") or "（无内容）")
            if role == "assistant":
                render_sources(message.get("sources"))
                render_tool_events(message.get("tool_events"))
                pending = message.get("pending_action")
                if pending and not message.get("loaded"):
                    label = PENDING_STATUS_LABELS.get(
                        str(pending.get("status")), str(pending.get("status"))
                    )
                    tool = TOOL_LABELS.get(
                        str(pending.get("tool_name")), str(pending.get("tool_name"))
                    )
                    st.caption(f"待确认操作：{tool} · {label}")

    active_pending = st.session_state.get("active_pending")
    if active_pending and active_pending.get("status") == "PENDING":
        resolved = render_pending_action(active_pending, client, context="chat")
        if resolved:
            action, payload = resolved
            if action == "confirm":
                reply = payload.get("reply") or "操作已执行。"
                content = f"已确认并执行。{reply}"
            else:
                reply = payload.get("reply") or "操作已取消。"
                content = reply
            st.session_state.chat_messages.append(
                {
                    "role": "assistant",
                    "content": content,
                    "sources": payload.get("sources") or [],
                    "tool_events": payload.get("tool_events") or [],
                    "pending_action": None,
                    "status": payload.get("status"),
                }
            )
            st.session_state.active_pending = None
            st.rerun()

    prompt = st.chat_input("描述你的 IT 问题，或让我帮你创建工单…")
    if prompt:
        st.session_state.chat_messages.append(
            {
                "role": "user",
                "content": prompt,
                "sources": [],
                "tool_events": [],
                "pending_action": None,
                "status": None,
            }
        )
        with st.spinner("正在检索知识并组织回答…"):
            try:
                data = client.agent_chat(prompt, session_id=st.session_state.chat_session_id)
            except ApiError as exc:
                st.session_state.chat_messages.append(
                    {
                        "role": "assistant",
                        "content": f"暂时无法完成请求：{exc.message}",
                        "sources": [],
                        "tool_events": [],
                        "pending_action": None,
                        "status": "failed",
                    }
                )
            else:
                st.session_state.chat_session_id = data["session_id"]
                st.session_state.chat_messages.append(
                    {
                        "role": "assistant",
                        "content": data.get("reply") or "（模型未返回内容）",
                        "sources": data.get("sources") or [],
                        "tool_events": data.get("tool_events") or [],
                        "pending_action": data.get("pending_action"),
                        "status": data.get("status"),
                    }
                )
                st.session_state.active_pending = data.get("pending_action")
        st.rerun()

    if st.session_state.chat_messages:
        st.caption("写操作必须在确认卡片中显式确认，模型无法自行执行。")
