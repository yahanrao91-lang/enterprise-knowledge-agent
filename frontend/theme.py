# ruff: noqa: E501
"""统一视觉样式与轻量展示组件。"""

from __future__ import annotations

import html

import streamlit as st

ROLE_LABELS = {
    "ADMIN": "管理员",
    "IT_SUPPORT": "IT 支持",
    "EMPLOYEE": "员工",
}

TICKET_STATUS_LABELS = {
    "NEW": "待处理",
    "IN_PROGRESS": "处理中",
    "WAITING_USER": "等待用户",
    "RESOLVED": "已解决",
    "CLOSED": "已关闭",
    "CANCELLED": "已取消",
}

PRIORITY_LABELS = {
    "LOW": "低",
    "NORMAL": "普通",
    "HIGH": "高",
    "URGENT": "紧急",
}

PENDING_STATUS_LABELS = {
    "PENDING": "待确认",
    "CONFIRMED": "已确认",
    "CANCELLED": "已取消",
    "EXPIRED": "已过期",
    "EXECUTED": "已执行",
    "FAILED": "执行失败",
}

TOOL_LABELS = {
    "search_knowledge": "检索知识库",
    "get_ticket": "查询工单",
    "list_tickets": "查询工单列表",
    "create_ticket": "创建工单",
    "add_ticket_comment": "添加评论",
    "transition_ticket": "修改工单状态",
}

TICKET_STATUS_TONES = {
    "NEW": "info",
    "IN_PROGRESS": "accent",
    "WAITING_USER": "warning",
    "RESOLVED": "success",
    "CLOSED": "neutral",
    "CANCELLED": "neutral",
}

PRIORITY_TONES = {
    "LOW": "neutral",
    "NORMAL": "info",
    "HIGH": "warning",
    "URGENT": "danger",
}

_CSS = """
<style>
:root {
  --eka-navy: #0F172A;
  --eka-navy-soft: #1E293B;
  --eka-indigo: #4F46E5;
  --eka-indigo-soft: #EEF2FF;
  --eka-bg: #F5F7FB;
  --eka-border: #E2E8F0;
  --eka-ink: #0F172A;
  --eka-muted: #64748B;
  --eka-green: #059669;
  --eka-amber: #B45309;
  --eka-red: #DC2626;
}

.stApp {
  background:
    radial-gradient(circle at 12% 0%, #EEF2FF 0%, transparent 34%),
    radial-gradient(circle at 88% 8%, #E0F2FE 0%, transparent 30%),
    var(--eka-bg);
}

html, body, [class*="css"] {
  font-family: "Inter", "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
}

[data-testid="stSidebar"] {
  background: var(--eka-navy);
  border-right: 1px solid #1E293B;
}
[data-testid="stSidebar"] * { color: #E2E8F0; }
[data-testid="stSidebar"] .stButton > button {
  width: 100%;
  background: #1E293B;
  color: #E2E8F0;
  border: 1px solid #334155;
}
[data-testid="stSidebarNav"] a {
  border-radius: 10px;
  padding: 0.35rem 0.6rem;
}
[data-testid="stSidebarNav"] a[aria-current="page"] {
  background: #1E293B;
  color: #FFFFFF;
}
[data-testid="stSidebar"] hr { border-color: #334155; }

.eka-brand {
  display: flex; align-items: center; gap: 0.7rem;
  padding: 0.4rem 0 1.1rem 0;
}
.eka-brand-mark {
  width: 40px; height: 40px; border-radius: 12px;
  background: linear-gradient(135deg, #6366F1, #0EA5E9);
  display: flex; align-items: center; justify-content: center;
  font-size: 20px; box-shadow: 0 8px 20px rgba(79,70,229,.35);
}
.eka-brand-title { font-weight: 700; font-size: 1.02rem; line-height: 1.15; color: #FFFFFF; }
.eka-brand-sub { font-size: 0.72rem; color: #94A3B8; letter-spacing: .04em; }

.eka-user-card {
  background: #111C33; border: 1px solid #273449;
  border-radius: 14px; padding: 0.85rem 0.9rem; margin-bottom: 0.9rem;
}
.eka-user-name { font-weight: 650; color: #FFFFFF; font-size: .95rem; }
.eka-user-meta { color: #94A3B8; font-size: .78rem; margin-top: .15rem; }

.eka-hero {
  background: linear-gradient(120deg, #111C33 0%, #1E2A52 55%, #312E81 100%);
  color: #F8FAFC; border-radius: 20px; padding: 1.6rem 1.8rem;
  margin-bottom: 1.2rem; border: 1px solid #273449;
  box-shadow: 0 18px 40px rgba(15,23,42,.16);
  position: relative; overflow: hidden;
}
.eka-hero:after {
  content: ""; position: absolute; right: -60px; top: -80px;
  width: 260px; height: 260px; border-radius: 50%;
  background: radial-gradient(circle, rgba(99,102,241,.45), transparent 62%);
}
.eka-eyebrow {
  font-size: .72rem; letter-spacing: .16em; text-transform: uppercase;
  color: #A5B4FC; font-weight: 650; margin-bottom: .45rem;
}
.eka-hero h1 { font-size: 2rem; margin: 0 0 .35rem 0; color: #FFFFFF; letter-spacing: -.02em; }
.eka-hero p { margin: 0; color: #CBD5E1; max-width: 760px; line-height: 1.6; }

.eka-section-title { font-size: 1.08rem; font-weight: 700; color: var(--eka-ink); margin: .2rem 0 .6rem 0; }
.eka-muted { color: var(--eka-muted); font-size: .86rem; }

.eka-badge {
  display: inline-flex; align-items: center; gap: .3rem;
  border-radius: 999px; padding: .16rem .58rem;
  font-size: .74rem; font-weight: 650; white-space: nowrap;
  border: 1px solid transparent;
}
.eka-badge-info { background: #EFF6FF; color: #1D4ED8; border-color: #DBEAFE; }
.eka-badge-accent { background: #EEF2FF; color: #4338CA; border-color: #E0E7FF; }
.eka-badge-success { background: #ECFDF5; color: #047857; border-color: #D1FAE5; }
.eka-badge-warning { background: #FFFBEB; color: #B45309; border-color: #FDE68A; }
.eka-badge-danger { background: #FEF2F2; color: #B91C1C; border-color: #FECACA; }
.eka-badge-neutral { background: #F1F5F9; color: #475569; border-color: #E2E8F0; }

[data-testid="stVerticalBlockBorderWrapper"] {
  border-radius: 16px;
  border-color: var(--eka-border);
  background: rgba(255,255,255,.86);
  box-shadow: 0 8px 24px rgba(15,23,42,.045);
}

.stButton > button {
  border-radius: 10px; font-weight: 600; border-color: var(--eka-border);
}
.stButton > button[kind="primary"] {
  background: var(--eka-indigo); border: 1px solid var(--eka-indigo);
  box-shadow: 0 6px 16px rgba(79,70,229,.25);
}
.stButton > button[kind="primary"]:hover { background: #4338CA; border-color: #4338CA; }

.stChatMessage { border-radius: 16px; }
[data-testid="stChatMessageContent"] { line-height: 1.65; }

.eka-pending {
  border: 1px solid #FCD34D; background: linear-gradient(180deg,#FFFBEB,#FFFFFF);
  border-radius: 16px; padding: 1rem 1.1rem; margin: .5rem 0 .9rem 0;
}
.eka-pending-title { font-weight: 750; color: #92400E; font-size: .96rem; }
.eka-pending-sub { color: #A16207; font-size: .8rem; margin-top: .1rem; }

.eka-source {
  border-left: 3px solid #818CF8; padding: .25rem 0 .25rem .75rem;
  margin: .45rem 0; color: #334155;
}
.eka-source-code { font-family: "JetBrains Mono", Consolas, monospace; font-size: .78rem; color: #4338CA; }

.eka-stat-label { color: var(--eka-muted); font-size: .78rem; font-weight: 600; letter-spacing: .02em; }
.eka-divider { height: 1px; background: var(--eka-border); margin: .6rem 0; }

@media (max-width: 760px) {
  .eka-hero { padding: 1.2rem 1.1rem; }
  .eka-hero h1 { font-size: 1.5rem; }
}
</style>
"""

_LOGIN_HIDE_SIDEBAR = """
<style>
[data-testid="stSidebar"], [data-testid="collapsedControl"] { display: none; }
.block-container { padding-top: 3rem; }
</style>
"""


def inject_css(*, login: bool = False) -> None:
    st.markdown(_CSS, unsafe_allow_html=True)
    if login:
        st.markdown(_LOGIN_HIDE_SIDEBAR, unsafe_allow_html=True)


def badge(label: str, tone: str = "neutral") -> str:
    safe_label = html.escape(label)
    safe_tone = (
        tone if tone in {"info", "accent", "success", "warning", "danger", "neutral"} else "neutral"
    )
    return f'<span class="eka-badge eka-badge-{safe_tone}">{safe_label}</span>'


def status_badge(status: str) -> str:
    return badge(
        TICKET_STATUS_LABELS.get(status, status), TICKET_STATUS_TONES.get(status, "neutral")
    )


def priority_badge(priority: str) -> str:
    return badge(PRIORITY_LABELS.get(priority, priority), PRIORITY_TONES.get(priority, "neutral"))


def page_header(title: str, subtitle: str, eyebrow: str | None = None) -> None:
    eyebrow_html = f'<div class="eka-eyebrow">{html.escape(eyebrow)}</div>' if eyebrow else ""
    st.markdown(
        f"""
        <div class="eka-hero">
          {eyebrow_html}
          <h1>{html.escape(title)}</h1>
          <p>{html.escape(subtitle)}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def section_title(title: str) -> None:
    st.markdown(
        f'<div class="eka-section-title">{html.escape(title)}</div>', unsafe_allow_html=True
    )


def role_label(role: str) -> str:
    return ROLE_LABELS.get(role, role)
