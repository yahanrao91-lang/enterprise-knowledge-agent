"""Agent 会话、消息与工具审计持久化。"""

import json
import logging
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.agent.exceptions import (
    AgentPersistenceError,
    AgentSessionNotFoundError,
)
from enterprise_knowledge_agent.core.time import utcnow
from enterprise_knowledge_agent.models.agent_message import AgentMessage
from enterprise_knowledge_agent.models.agent_session import AgentSession
from enterprise_knowledge_agent.models.agent_tool_call import AgentToolCall
from enterprise_knowledge_agent.models.enums import (
    AgentMessageKind,
    AgentMessageRole,
    AgentSessionStatus,
    AgentToolCallStatus,
    PendingActionStatus,
)
from enterprise_knowledge_agent.models.pending_agent_action import PendingAgentAction

logger = logging.getLogger(__name__)

MAX_PERSISTED_MESSAGE_CHARS = 12000
MAX_PERSISTED_TOOL_RESULT_CHARS = 8000


@dataclass(frozen=True)
class HistoryMessage:
    role: AgentMessageRole
    content: str


def _commit(db: Session) -> None:
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Agent 持久化失败")
        raise AgentPersistenceError("Agent 会话数据写入失败") from exc


def get_or_create_session(
    db: Session,
    *,
    session_id: str | None,
    user_id: int,
    requester_name: str | None = None,
    requester_department: str | None = None,
) -> AgentSession:
    if session_id:
        session = db.get(AgentSession, session_id)
        if session is None or session.user_id != user_id:
            # 不区分“不存在”和“不属于当前用户”，避免会话 ID 枚举
            raise AgentSessionNotFoundError(f"会话 {session_id} 不存在")
        if session.status == AgentSessionStatus.CLOSED:
            raise AgentSessionNotFoundError(f"会话 {session_id} 已关闭")
        changed = False
        if requester_name and not session.requester_name:
            session.requester_name = requester_name
            changed = True
        if requester_department and not session.requester_department:
            session.requester_department = requester_department
            changed = True
        if changed:
            session.updated_at = utcnow()
            _commit(db)
        return session

    session = AgentSession(
        id=str(uuid4()),
        status=AgentSessionStatus.ACTIVE,
        requester_name=requester_name,
        requester_department=requester_department,
        user_id=user_id,
    )
    try:
        db.add(session)
        _commit(db)
    except AgentPersistenceError:
        raise
    return session


def get_session(db: Session, session_id: str, *, user_id: int) -> AgentSession:
    session = db.get(AgentSession, session_id)
    if session is None or session.user_id != user_id:
        raise AgentSessionNotFoundError(f"会话 {session_id} 不存在")
    return session


def list_sessions(
    db: Session, *, user_id: int, limit: int = 50, offset: int = 0
) -> tuple[int, list[AgentSession], dict[str, int], dict[str, str], set[str]]:
    """返回当前用户会话、消息计数、标题和存在待确认操作的会话 ID。"""
    total = int(
        db.scalar(
            select(func.count()).select_from(AgentSession).where(AgentSession.user_id == user_id)
        )
        or 0
    )
    sessions = list(
        db.scalars(
            select(AgentSession)
            .where(AgentSession.user_id == user_id)
            .order_by(AgentSession.updated_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    session_ids = [session.id for session in sessions]
    counts: dict[str, int] = {}
    titles: dict[str, str] = {}
    pending_ids: set[str] = set()
    if session_ids:
        for session_id, count in db.execute(
            select(AgentMessage.session_id, func.count())
            .where(AgentMessage.session_id.in_(session_ids))
            .group_by(AgentMessage.session_id)
        ).all():
            counts[str(session_id)] = int(count)
        for session_id, content in db.execute(
            select(AgentMessage.session_id, AgentMessage.content)
            .where(
                AgentMessage.session_id.in_(session_ids),
                AgentMessage.role == AgentMessageRole.USER,
                AgentMessage.content.is_not(None),
            )
            .order_by(AgentMessage.id)
        ).all():
            key = str(session_id)
            if key not in titles and content:
                titles[key] = str(content).replace("\n", " ")[:40]
        pending_ids = {
            str(item)
            for item in db.scalars(
                select(PendingAgentAction.session_id).where(
                    PendingAgentAction.session_id.in_(session_ids),
                    PendingAgentAction.status == PendingActionStatus.PENDING,
                )
            ).all()
        }
    return total, sessions, counts, titles, pending_ids


def touch_session(db: Session, session: AgentSession) -> None:
    session.updated_at = utcnow()
    _commit(db)


def add_message(
    db: Session,
    *,
    session_id: str,
    role: AgentMessageRole,
    kind: AgentMessageKind,
    content: str | None,
    commit: bool = True,
) -> AgentMessage:
    stored = content[:MAX_PERSISTED_MESSAGE_CHARS] if content else content
    message = AgentMessage(
        session_id=session_id,
        role=role,
        kind=kind,
        content=stored,
    )
    try:
        db.add(message)
        if commit:
            _commit(db)
    except AgentPersistenceError:
        raise
    return message


def add_user_message(db: Session, session_id: str, content: str) -> AgentMessage:
    return add_message(
        db,
        session_id=session_id,
        role=AgentMessageRole.USER,
        kind=AgentMessageKind.TEXT,
        content=content,
    )


def add_assistant_message(db: Session, session_id: str, content: str) -> AgentMessage:
    return add_message(
        db,
        session_id=session_id,
        role=AgentMessageRole.ASSISTANT,
        kind=AgentMessageKind.TEXT,
        content=content,
    )


def add_error_message(db: Session, session_id: str, content: str) -> AgentMessage:
    return add_message(
        db,
        session_id=session_id,
        role=AgentMessageRole.ASSISTANT,
        kind=AgentMessageKind.ERROR,
        content=content,
    )


def add_tool_result_message(
    db: Session,
    *,
    session_id: str,
    tool_name: str,
    tool_call_id: str,
    result: dict[str, Any],
    kind: AgentMessageKind = AgentMessageKind.TOOL_RESULT,
) -> AgentMessage:
    payload = json.dumps(
        {"tool_name": tool_name, "tool_call_id": tool_call_id, "result": result},
        ensure_ascii=False,
        sort_keys=True,
    )
    return add_message(
        db,
        session_id=session_id,
        role=AgentMessageRole.TOOL,
        kind=kind,
        content=payload[:MAX_PERSISTED_TOOL_RESULT_CHARS],
    )


def load_history(
    db: Session,
    *,
    session_id: str,
    limit: int,
    exclude_message_id: int | None = None,
) -> list[HistoryMessage]:
    stmt = (
        select(AgentMessage)
        .where(
            AgentMessage.session_id == session_id,
            AgentMessage.role.in_([AgentMessageRole.USER, AgentMessageRole.ASSISTANT]),
            AgentMessage.kind == AgentMessageKind.TEXT,
            AgentMessage.content.is_not(None),
        )
        .order_by(AgentMessage.id.desc())
        .limit(limit)
    )
    if exclude_message_id is not None:
        stmt = stmt.where(AgentMessage.id != exclude_message_id)
    rows = list(db.scalars(stmt))
    rows.reverse()
    return [HistoryMessage(role=row.role, content=row.content or "") for row in rows if row.content]


def add_tool_call(
    db: Session,
    *,
    session_id: str,
    round_index: int,
    llm_tool_call_id: str,
    tool_name: str,
    arguments_json: str,
    is_write: bool,
    status: AgentToolCallStatus,
    result_json: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    pending_action_id: str | None = None,
) -> AgentToolCall:
    row = AgentToolCall(
        session_id=session_id,
        round_index=round_index,
        llm_tool_call_id=llm_tool_call_id,
        tool_name=tool_name[:64],
        arguments_json=arguments_json,
        is_write=is_write,
        status=status,
        result_json=result_json,
        error_code=error_code,
        error_message=error_message[:2000] if error_message else None,
        pending_action_id=pending_action_id,
    )
    try:
        db.add(row)
        _commit(db)
    except AgentPersistenceError:
        raise
    return row


def update_tool_call(
    db: Session,
    row: AgentToolCall,
    *,
    status: AgentToolCallStatus,
    result: dict[str, Any] | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    pending_action_id: str | None = None,
) -> AgentToolCall:
    row.status = status
    row.result_json = (
        json.dumps(result, ensure_ascii=False, sort_keys=True)[:MAX_PERSISTED_TOOL_RESULT_CHARS]
        if result is not None
        else None
    )
    row.error_code = error_code
    row.error_message = error_message[:2000] if error_message else None
    if pending_action_id is not None:
        row.pending_action_id = pending_action_id
    row.updated_at = utcnow()
    _commit(db)
    return row


def get_tool_call_by_llm_id(
    db: Session, *, session_id: str, llm_tool_call_id: str
) -> AgentToolCall | None:
    return db.scalar(
        select(AgentToolCall)
        .where(
            AgentToolCall.session_id == session_id,
            AgentToolCall.llm_tool_call_id == llm_tool_call_id,
        )
        .order_by(AgentToolCall.id.desc())
    )


def find_pending_action(db: Session, session_id: str) -> PendingAgentAction | None:
    return db.scalar(
        select(PendingAgentAction)
        .where(
            PendingAgentAction.session_id == session_id,
            PendingAgentAction.status == PendingActionStatus.PENDING,
        )
        .order_by(PendingAgentAction.created_at.desc())
    )


def list_messages(db: Session, session_id: str) -> list[AgentMessage]:
    return list(
        db.scalars(
            select(AgentMessage)
            .where(AgentMessage.session_id == session_id)
            .order_by(AgentMessage.id)
        )
    )


def list_tool_calls(db: Session, session_id: str) -> list[AgentToolCall]:
    return list(
        db.scalars(
            select(AgentToolCall)
            .where(AgentToolCall.session_id == session_id)
            .order_by(AgentToolCall.id)
        )
    )


def collect_citation_sources(db: Session, session_id: str) -> list[dict[str, Any]]:
    """从已持久化的工具结果中恢复真实来源（用于确认后继续对话）。"""
    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    for message in list_messages(db, session_id):
        if message.role != AgentMessageRole.TOOL or not message.content:
            continue
        try:
            payload = json.loads(message.content)
        except json.JSONDecodeError:
            continue
        result = payload.get("result")
        if not isinstance(result, dict):
            continue
        for item in result.get("results", []):
            if not isinstance(item, dict):
                continue
            citation = item.get("citation")
            if not citation or citation in seen:
                continue
            seen.add(str(citation))
            sources.append(item)
    return sources


def message_count(db: Session, session_id: str) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(AgentMessage)
            .where(AgentMessage.session_id == session_id)
        )
        or 0
    )


def tool_call_count(db: Session, session_id: str) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(AgentToolCall)
            .where(AgentToolCall.session_id == session_id)
        )
        or 0
    )
