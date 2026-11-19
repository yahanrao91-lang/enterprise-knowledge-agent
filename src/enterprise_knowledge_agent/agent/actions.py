"""待确认写操作生命周期。

关键约束：
- 写操作先落 PENDING，HTTP 确认接口才执行；
- payload_hash 在确认时重算，不一致直接拒绝；
- 使用条件 UPDATE 抢占执行权，保证只执行一次；
- 执行失败标记 FAILED，绝不会自动重试写操作。
"""

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.agent.exceptions import (
    AgentPersistenceError,
    AgentToolExecutionError,
    PendingActionExpiredError,
    PendingActionHashMismatchError,
    PendingActionNotFoundError,
    PendingActionStateError,
    ToolValidationError,
)
from enterprise_knowledge_agent.agent.sessions import add_tool_result_message
from enterprise_knowledge_agent.agent.tools.context import (
    ToolContext,
    ToolExecutionFailure,
)
from enterprise_knowledge_agent.agent.tools.registry import ToolRegistry
from enterprise_knowledge_agent.auth.principal import Principal
from enterprise_knowledge_agent.core.time import utcnow
from enterprise_knowledge_agent.knowledge.service import KnowledgeService
from enterprise_knowledge_agent.models.agent_session import AgentSession
from enterprise_knowledge_agent.models.agent_tool_call import AgentToolCall
from enterprise_knowledge_agent.models.enums import (
    AgentMessageKind,
    AgentToolCallStatus,
    PendingActionStatus,
)
from enterprise_knowledge_agent.models.pending_agent_action import PendingAgentAction

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ActionExecutionResult:
    action: PendingAgentAction
    result: dict[str, Any]
    duplicate: bool = False


def canonical_json(payload: BaseModel | dict[str, Any]) -> str:
    data = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def payload_hash(payload_json: str) -> str:
    return hashlib.sha256(payload_json.encode("utf-8")).hexdigest()


def _is_expired(expires_at: datetime) -> bool:
    if expires_at.tzinfo is not None:
        return expires_at <= datetime.now(UTC)
    return expires_at <= utcnow()


def _expires_at(ttl_minutes: int) -> datetime:
    return utcnow() + timedelta(minutes=ttl_minutes)


def _commit(db: Session) -> None:
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("待确认操作持久化失败")
        raise AgentPersistenceError("待确认操作写入失败") from exc


def create_pending_action(
    db: Session,
    *,
    session_id: str,
    tool_call_id: str,
    tool_name: str,
    payload: BaseModel,
    preview: dict[str, Any],
    ttl_minutes: int,
) -> PendingAgentAction:
    payload_json = canonical_json(payload)
    action = PendingAgentAction(
        id=str(uuid4()),
        session_id=session_id,
        tool_call_id=tool_call_id,
        tool_name=tool_name,
        action_payload_json=payload_json,
        payload_hash=payload_hash(payload_json),
        preview_json=canonical_json(preview),
        status=PendingActionStatus.PENDING,
        expires_at=_expires_at(ttl_minutes),
    )
    try:
        db.add(action)
        _commit(db)
    except AgentPersistenceError:
        raise
    return action


def get_action(db: Session, action_id: str) -> PendingAgentAction:
    action = db.get(PendingAgentAction, action_id)
    if action is None:
        raise PendingActionNotFoundError(f"待确认操作 {action_id} 不存在")
    return action


def _owned_action(db: Session, action_id: str, actor: Principal) -> PendingAgentAction:
    """确认/取消前校验：操作所属会话必须属于当前用户。

    不属于当前用户时返回与“不存在”相同的错误，避免通过 action_id 探测他人操作。
    """
    action = db.get(PendingAgentAction, action_id)
    if action is None:
        raise PendingActionNotFoundError(f"待确认操作 {action_id} 不存在")
    session = db.get(AgentSession, action.session_id)
    if session is None or session.user_id != actor.user_id:
        raise PendingActionNotFoundError(f"待确认操作 {action_id} 不存在")
    return action


def expire_if_needed(db: Session, action: PendingAgentAction) -> PendingAgentAction:
    """PENDING 且已过期时，条件更新为 EXPIRED。"""
    if action.status != PendingActionStatus.PENDING or not _is_expired(action.expires_at):
        return action
    now = utcnow()
    result = db.execute(
        update(PendingAgentAction)
        .where(
            PendingAgentAction.id == action.id,
            PendingAgentAction.status == PendingActionStatus.PENDING,
        )
        .values(status=PendingActionStatus.EXPIRED, executed_at=now)
    )
    _commit(db)
    if result.rowcount:
        action.status = PendingActionStatus.EXPIRED
    else:
        db.refresh(action)
    return action


def find_active_action(db: Session, session_id: str) -> PendingAgentAction | None:
    action = db.scalar(
        select(PendingAgentAction)
        .where(
            PendingAgentAction.session_id == session_id,
            PendingAgentAction.status == PendingActionStatus.PENDING,
        )
        .order_by(PendingAgentAction.created_at.desc())
    )
    if action is None:
        return None
    expire_if_needed(db, action)
    return action if action.status == PendingActionStatus.PENDING else None


def pending_action_public(action: PendingAgentAction) -> dict[str, Any]:
    """对外展示字段；不包含 payload_hash 等内部完整性信息。"""
    return {
        "action_id": action.id,
        "tool_name": action.tool_name,
        "status": action.status.value,
        "preview": json.loads(action.preview_json),
        "expires_at": action.expires_at.isoformat(),
        "created_at": action.created_at.isoformat(),
    }


def _parse_stored_result(action: PendingAgentAction) -> dict[str, Any]:
    if not action.result_json:
        return {}
    try:
        return json.loads(action.result_json)
    except json.JSONDecodeError:
        return {"message": "执行结果记录损坏"}


def _get_tool_call(db: Session, action: PendingAgentAction) -> AgentToolCall | None:
    return db.scalar(
        select(AgentToolCall)
        .where(
            AgentToolCall.session_id == action.session_id,
            AgentToolCall.pending_action_id == action.id,
        )
        .order_by(AgentToolCall.id.desc())
    )


def _mark_tool_call(
    db: Session,
    action: PendingAgentAction,
    *,
    status: AgentToolCallStatus,
    result: dict[str, Any] | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    row = _get_tool_call(db, action)
    if row is None:
        return
    row.status = status
    row.result_json = canonical_json(result) if result is not None else None
    row.error_code = error_code
    row.error_message = error_message[:2000] if error_message else None
    row.updated_at = utcnow()
    _commit(db)


def _fail_action(
    db: Session,
    action: PendingAgentAction,
    *,
    error_code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> None:
    failure = {"error_code": error_code, "message": message, "details": details or {}}
    now = utcnow()
    db.execute(
        update(PendingAgentAction)
        .where(
            PendingAgentAction.id == action.id,
            PendingAgentAction.status.in_(
                [PendingActionStatus.CONFIRMED, PendingActionStatus.PENDING]
            ),
        )
        .values(
            status=PendingActionStatus.FAILED,
            executed_at=now,
            result_json=canonical_json(failure),
        )
    )
    _commit(db)
    db.refresh(action)
    _mark_tool_call(
        db,
        action,
        status=AgentToolCallStatus.FAILED,
        result=failure,
        error_code=error_code,
        error_message=message,
    )


def _validate_payload(action: PendingAgentAction, registry: ToolRegistry) -> BaseModel:
    spec = registry.get(action.tool_name)
    if payload_hash(action.action_payload_json) != action.payload_hash:
        raise PendingActionHashMismatchError(
            "待确认操作参数完整性校验失败，已拒绝执行",
            details={"action_id": action.id},
        )
    try:
        return spec.args_model.model_validate_json(action.action_payload_json)
    except ValidationError as exc:
        raise ToolValidationError(
            "待确认操作保存的参数已不合法，已拒绝执行",
            details={"action_id": action.id, "errors": exc.error_count()},
        ) from exc


def confirm_action(
    db: Session,
    *,
    action_id: str,
    registry: ToolRegistry,
    knowledge_service: KnowledgeService,
    actor: Principal,
    ttl_recheck: bool = True,
) -> ActionExecutionResult:
    action = _owned_action(db, action_id, actor)

    if ttl_recheck:
        expire_if_needed(db, action)

    if action.status == PendingActionStatus.EXECUTED:
        return ActionExecutionResult(
            action=action, result=_parse_stored_result(action), duplicate=True
        )
    if action.status == PendingActionStatus.FAILED:
        stored = _parse_stored_result(action)
        raise AgentToolExecutionError(
            stored.get("message", "该操作此前已执行失败，不会自动重试"),
            tool_name=action.tool_name,
            error_code=stored.get("error_code", "PREVIOUS_EXECUTION_FAILED"),
            details={"action_id": action.id, "duplicate": True, **stored.get("details", {})},
        )
    if action.status == PendingActionStatus.EXPIRED:
        raise PendingActionExpiredError(
            "待确认操作已过期，请重新发起", details={"action_id": action.id}
        )
    if action.status == PendingActionStatus.CANCELLED:
        raise PendingActionStateError(
            "待确认操作已取消，不能确认", details={"action_id": action.id}
        )
    if action.status == PendingActionStatus.CONFIRMED:
        raise PendingActionStateError(
            "待确认操作正在执行，请勿重复提交", details={"action_id": action.id}
        )

    spec = registry.get(action.tool_name)
    if spec.execute is None or not spec.is_write:
        raise PendingActionStateError("该操作不是可确认的写操作", details={"action_id": action.id})

    # 确认前重新校验 hash 与参数；失败即标记 FAILED，绝不执行
    try:
        args = _validate_payload(action, registry)
    except PendingActionHashMismatchError as exc:
        _fail_action(
            db,
            action,
            error_code=exc.code,
            message=str(exc),
            details={"action_id": action.id},
        )
        raise
    except ToolValidationError as exc:
        _fail_action(
            db,
            action,
            error_code=exc.code,
            message=str(exc),
            details={"action_id": action.id},
        )
        raise

    # 条件更新抢占执行权：只有 PENDING -> CONFIRMED 的那一次请求可以继续
    now = utcnow()
    claimed = db.execute(
        update(PendingAgentAction)
        .where(
            PendingAgentAction.id == action.id,
            PendingAgentAction.status == PendingActionStatus.PENDING,
            PendingAgentAction.expires_at > now,
        )
        .values(status=PendingActionStatus.CONFIRMED, confirmed_at=now)
    )
    _commit(db)
    if not claimed.rowcount:
        db.refresh(action)
        expire_if_needed(db, action)
        if action.status == PendingActionStatus.EXPIRED:
            raise PendingActionExpiredError(
                "待确认操作已过期，请重新发起", details={"action_id": action.id}
            )
        if action.status == PendingActionStatus.EXECUTED:
            return ActionExecutionResult(
                action=action, result=_parse_stored_result(action), duplicate=True
            )
        raise PendingActionStateError(
            "待确认操作已被处理，请刷新状态", details={"action_id": action.id}
        )

    session = db.get(AgentSession, action.session_id)
    if session is None:
        _fail_action(db, action, error_code="AGENT_SESSION_NOT_FOUND", message="会话不存在")
        raise PendingActionStateError("关联会话不存在", details={"action_id": action.id})

    ctx = ToolContext(
        db=db,
        knowledge_service=knowledge_service,
        actor=actor,
    )
    try:
        result = spec.execute(ctx, args)
    except ToolExecutionFailure as exc:
        _fail_action(
            db,
            action,
            error_code=exc.code,
            message=exc.message,
            details=exc.details,
        )
        raise AgentToolExecutionError(
            exc.message,
            tool_name=action.tool_name,
            error_code=exc.code,
            details={"action_id": action.id, "duplicate": False, **exc.details},
        ) from exc
    except Exception as exc:
        db.rollback()
        logger.exception("待确认操作执行异常 action_id=%s", action.id)
        _fail_action(
            db,
            action,
            error_code="TOOL_EXECUTION_ERROR",
            message="工具执行失败，操作已标记失败且不会自动重试",
        )
        raise AgentToolExecutionError(
            "工具执行失败，操作已标记失败且不会自动重试",
            tool_name=action.tool_name,
            error_code="TOOL_EXECUTION_ERROR",
            details={"action_id": action.id},
        ) from exc

    stored = canonical_json(result)
    executed = db.execute(
        update(PendingAgentAction)
        .where(
            PendingAgentAction.id == action.id,
            PendingAgentAction.status == PendingActionStatus.CONFIRMED,
        )
        .values(
            status=PendingActionStatus.EXECUTED,
            executed_at=utcnow(),
            result_json=stored,
        )
    )
    _commit(db)
    if not executed.rowcount:
        # 理论上不会发生；执行已成功但状态更新失败时绝不再执行
        raise PendingActionStateError(
            "操作已执行，但状态更新冲突，请调用查询接口核对",
            details={"action_id": action.id},
        )
    db.refresh(action)
    _mark_tool_call(db, action, status=AgentToolCallStatus.COMPLETED, result=result)
    add_tool_result_message(
        db,
        session_id=action.session_id,
        tool_name=action.tool_name,
        tool_call_id=action.tool_call_id,
        result=result,
        kind=AgentMessageKind.TOOL_RESULT,
    )
    return ActionExecutionResult(action=action, result=result)


def cancel_action(db: Session, *, action_id: str, actor: Principal) -> PendingAgentAction:
    action = _owned_action(db, action_id, actor)
    expire_if_needed(db, action)
    if action.status == PendingActionStatus.EXPIRED:
        raise PendingActionExpiredError(
            "待确认操作已过期，无法取消", details={"action_id": action.id}
        )
    if action.status == PendingActionStatus.CANCELLED:
        return action
    if action.status == PendingActionStatus.EXECUTED:
        raise PendingActionStateError("操作已执行，无法取消", details={"action_id": action.id})
    if action.status == PendingActionStatus.CONFIRMED:
        raise PendingActionStateError("操作正在执行，无法取消", details={"action_id": action.id})
    if action.status == PendingActionStatus.FAILED:
        raise PendingActionStateError("操作已失败，无法取消", details={"action_id": action.id})

    now = utcnow()
    result = db.execute(
        update(PendingAgentAction)
        .where(
            PendingAgentAction.id == action.id,
            PendingAgentAction.status == PendingActionStatus.PENDING,
        )
        .values(
            status=PendingActionStatus.CANCELLED,
            executed_at=now,
            result_json=canonical_json({"message": "用户取消了待确认操作"}),
        )
    )
    _commit(db)
    if not result.rowcount:
        db.refresh(action)
        if action.status == PendingActionStatus.CANCELLED:
            return action
        raise PendingActionStateError("操作状态已变化，无法取消", details={"action_id": action.id})
    db.refresh(action)
    _mark_tool_call(
        db,
        action,
        status=AgentToolCallStatus.CANCELLED,
        result={"message": "用户取消了待确认操作"},
    )
    add_tool_result_message(
        db,
        session_id=action.session_id,
        tool_name=action.tool_name,
        tool_call_id=action.tool_call_id,
        result={"status": "cancelled", "message": "用户取消了待确认操作"},
        kind=AgentMessageKind.TOOL_RESULT,
    )
    return action
