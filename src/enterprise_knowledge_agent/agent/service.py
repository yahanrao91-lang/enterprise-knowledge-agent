"""Agent 编排服务：有界工具循环、会话持久化与确认后续答。"""

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from enterprise_knowledge_agent.agent import actions, sessions
from enterprise_knowledge_agent.agent.exceptions import (
    AgentEmptyResponseError,
    AgentError,
    AgentNotConfiguredError,
    ToolValidationError,
    UnknownToolError,
)
from enterprise_knowledge_agent.agent.prompts import build_system_prompt
from enterprise_knowledge_agent.agent.providers.base import LLMProvider, LLMToolCall
from enterprise_knowledge_agent.agent.schemas import (
    AgentChatRequest,
    AgentMessageRead,
    AgentMessagesRead,
    AgentSessionList,
    AgentSessionRead,
    AgentSessionSummary,
    AgentToolCallRead,
)
from enterprise_knowledge_agent.agent.tools.context import (
    ToolContext,
    ToolExecutionFailure,
)
from enterprise_knowledge_agent.agent.tools.registry import ToolRegistry, build_default_registry
from enterprise_knowledge_agent.auth.principal import Principal
from enterprise_knowledge_agent.core.config import get_settings
from enterprise_knowledge_agent.knowledge.exceptions import KnowledgeError
from enterprise_knowledge_agent.knowledge.service import KnowledgeService
from enterprise_knowledge_agent.models.agent_tool_call import AgentToolCall
from enterprise_knowledge_agent.models.enums import (
    AgentMessageKind,
    AgentToolCallStatus,
)
from enterprise_knowledge_agent.models.pending_agent_action import PendingAgentAction

logger = logging.getLogger(__name__)

_CITATION_PATTERN = re.compile(r"\[([A-Za-z0-9_-]+#chunk-\d+)\]")
_UNVERIFIED_CITATION = "[未验证引用]"
_TOOL_MESSAGE_LIMIT = 8000
_CLARIFICATION_HINTS = ("请问", "请提供", "请补充", "请告知", "需要您提供", "能否提供")


@dataclass(frozen=True)
class RunResult:
    session_id: str
    reply: str
    status: str
    sources: list[dict[str, Any]] = field(default_factory=list)
    pending_action: dict[str, Any] | None = None
    tool_events: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class ConfirmResult:
    session_id: str
    action_id: str
    status: str
    reply: str
    result: dict[str, Any]
    sources: list[dict[str, Any]] = field(default_factory=list)
    pending_action: dict[str, Any] | None = None
    tool_events: list[dict[str, Any]] = field(default_factory=list)


class AgentService:
    """受控 Agent。所有写操作只能生成 Pending Action，不直接执行。"""

    def __init__(
        self,
        db: Session,
        provider: LLMProvider | None,
        knowledge_service: KnowledgeService,
        *,
        actor: Principal,
        registry: ToolRegistry | None = None,
        max_tool_rounds: int | None = None,
        max_tool_calls: int | None = None,
        history_message_limit: int | None = None,
        pending_ttl_minutes: int | None = None,
    ) -> None:
        cfg = get_settings()
        self.db = db
        self.provider = provider
        self.knowledge_service = knowledge_service
        self.actor = actor
        self.registry = registry or build_default_registry()
        self.max_tool_rounds = max_tool_rounds or cfg.agent_max_tool_rounds
        self.max_tool_calls = max_tool_calls or cfg.agent_max_tool_calls
        self.history_message_limit = history_message_limit or cfg.agent_history_message_limit
        self.pending_ttl_minutes = pending_ttl_minutes or cfg.agent_pending_action_ttl_minutes

    # ------------------------------------------------------------------ 对话
    def chat(self, request: AgentChatRequest) -> RunResult:
        session = sessions.get_or_create_session(
            self.db,
            session_id=request.session_id,
            user_id=self.actor.user_id,
            requester_name=self.actor.display_name,
            requester_department=self.actor.department,
        )
        user_message = sessions.add_user_message(self.db, session.id, request.message)
        try:
            history = sessions.load_history(
                self.db,
                session_id=session.id,
                limit=self.history_message_limit,
                exclude_message_id=user_message.id,
            )
            messages: list[dict[str, Any]] = [{"role": "system", "content": self._system_prompt()}]
            messages.extend(
                {"role": item.role.value.lower(), "content": item.content} for item in history
            )
            messages.append({"role": "user", "content": request.message})
            ctx = ToolContext(
                db=self.db,
                knowledge_service=self.knowledge_service,
                actor=self.actor,
            )
            return self._run_loop(session, messages, ctx, start_round=1)
        except AgentError as exc:
            self._record_error_safely(session.id, str(exc))
            raise

    # --------------------------------------------------------------- 确认/取消
    def confirm(self, action_id: str) -> ConfirmResult:
        executed = actions.confirm_action(
            self.db,
            action_id=action_id,
            registry=self.registry,
            knowledge_service=self.knowledge_service,
            actor=self.actor,
        )
        session = sessions.get_session(
            self.db, executed.action.session_id, user_id=self.actor.user_id
        )
        ctx = ToolContext(
            db=self.db,
            knowledge_service=self.knowledge_service,
            actor=self.actor,
        )
        for source in sessions.collect_citation_sources(self.db, session.id):
            ctx.add_source(source)

        event = {
            "tool_call_id": executed.action.tool_call_id,
            "tool_name": executed.action.tool_name,
            "status": "completed" if not executed.duplicate else "already_executed",
            "error_code": None,
            "error_message": None,
            "pending_action_id": executed.action.id,
        }
        if executed.duplicate:
            return ConfirmResult(
                session_id=session.id,
                action_id=action_id,
                status="already_executed",
                reply=self._execution_reply(executed.action, executed.result),
                result=executed.result,
                sources=ctx.sources,
                tool_events=[event],
            )

        try:
            messages = self._resume_messages(session, executed.action, executed.result)
            run = self._run_loop(
                session,
                messages,
                ctx,
                start_round=1,
                initial_events=[event],
            )
        except AgentError:
            logger.warning("确认执行后模型续答失败 action_id=%s", action_id)
            return ConfirmResult(
                session_id=session.id,
                action_id=action_id,
                status="executed",
                reply=self._execution_reply(executed.action, executed.result),
                result=executed.result,
                sources=ctx.sources,
                tool_events=[event],
            )

        return ConfirmResult(
            session_id=session.id,
            action_id=action_id,
            status="awaiting_confirmation" if run.pending_action else "executed",
            reply=run.reply,
            result=executed.result,
            sources=ctx.sources,
            pending_action=run.pending_action,
            tool_events=[event, *run.tool_events],
        )

    def cancel(self, action_id: str) -> tuple[str, str, str]:
        action = actions.cancel_action(self.db, action_id=action_id, actor=self.actor)
        return (
            action.session_id,
            action.id,
            action.status.value,
        )

    # --------------------------------------------------------------- 查询接口
    def get_session(self, session_id: str) -> AgentSessionRead:
        session = sessions.get_session(self.db, session_id, user_id=self.actor.user_id)
        pending = actions.find_active_action(self.db, session_id)
        return AgentSessionRead(
            session_id=session.id,
            status=session.status.value,
            requester_name=session.requester_name,
            requester_department=session.requester_department,
            created_at=session.created_at.isoformat(),
            updated_at=session.updated_at.isoformat(),
            message_count=sessions.message_count(self.db, session_id),
            tool_call_count=sessions.tool_call_count(self.db, session_id),
            pending_action=actions.pending_action_public(pending) if pending else None,
        )

    def get_messages(self, session_id: str) -> AgentMessagesRead:
        sessions.get_session(self.db, session_id, user_id=self.actor.user_id)
        messages = [
            AgentMessageRead(
                id=item.id,
                role=item.role.value,
                kind=item.kind.value,
                content=item.content,
                created_at=item.created_at.isoformat(),
            )
            for item in sessions.list_messages(self.db, session_id)
        ]
        tool_calls = [
            self._tool_call_read(item) for item in sessions.list_tool_calls(self.db, session_id)
        ]
        return AgentMessagesRead(session_id=session_id, messages=messages, tool_calls=tool_calls)

    def list_sessions(self, *, limit: int = 50, offset: int = 0) -> AgentSessionList:
        total, items, counts, titles, pending_ids = sessions.list_sessions(
            self.db,
            user_id=self.actor.user_id,
            limit=limit,
            offset=offset,
        )
        return AgentSessionList(
            total=total,
            items=[
                AgentSessionSummary(
                    session_id=session.id,
                    status=session.status.value,
                    title=titles.get(session.id) or "新会话",
                    created_at=session.created_at.isoformat(),
                    updated_at=session.updated_at.isoformat(),
                    message_count=counts.get(session.id, 0),
                    has_pending_action=session.id in pending_ids,
                )
                for session in items
            ],
        )

    def _system_prompt(self) -> str:
        return build_system_prompt(
            self.actor.display_name,
            self.actor.department,
            self.actor.role.value,
        )

    @staticmethod
    def _tool_call_read(row: AgentToolCall) -> AgentToolCallRead:
        return AgentToolCallRead(
            id=row.id,
            round_index=row.round_index,
            tool_call_id=row.llm_tool_call_id,
            tool_name=row.tool_name,
            arguments=_safe_json(row.arguments_json),
            is_write=row.is_write,
            status=row.status.value,
            result=_safe_json(row.result_json) if row.result_json else None,
            error_code=row.error_code,
            error_message=row.error_message,
            pending_action_id=row.pending_action_id,
            created_at=row.created_at.isoformat(),
        )

    # ------------------------------------------------------------------ 主循环
    def _require_provider(self) -> LLMProvider:
        if self.provider is None:
            raise AgentNotConfiguredError(
                "未配置 DEEPSEEK_API_KEY，无法调用模型；请在本机 .env 中配置后重启服务"
            )
        return self.provider

    def _run_loop(
        self,
        session: Any,
        messages: list[dict[str, Any]],
        ctx: ToolContext,
        *,
        start_round: int,
        initial_events: list[dict[str, Any]] | None = None,
    ) -> RunResult:
        events: list[dict[str, Any]] = list(initial_events or [])
        total_calls = 0
        tool_schemas = self.registry.function_schemas()

        for offset in range(self.max_tool_rounds):
            round_index = start_round + offset
            response = self._require_provider().complete(messages, tool_schemas)
            text = (response.content or "").strip()

            if not response.tool_calls:
                if not text:
                    raise AgentEmptyResponseError("模型返回了空响应")
                reply = self._sanitize_citations(text, ctx.sources)
                sessions.add_assistant_message(self.db, session.id, reply)
                status = "needs_information" if self._is_clarification(reply) else "completed"
                return RunResult(
                    session_id=session.id,
                    reply=reply,
                    status=status,
                    sources=ctx.sources,
                    tool_events=events,
                )

            if text:
                persisted = self._sanitize_citations(text, ctx.sources)
                sessions.add_assistant_message(self.db, session.id, persisted)
            messages.append(
                {
                    "role": "assistant",
                    "content": text or None,
                    "tool_calls": [
                        {
                            "id": call.id,
                            "type": "function",
                            "function": {"name": call.name, "arguments": call.arguments},
                        }
                        for call in response.tool_calls
                    ],
                }
            )

            write_call_count = sum(
                1 for call in response.tool_calls if self._known_spec_is_write(call.name)
            )
            pending_before = actions.find_active_action(self.db, session.id)
            pending_action: PendingAgentAction | None = None
            limit_exceeded = False

            for call in response.tool_calls:
                total_calls += 1
                spec = self._resolve_spec(call.name)
                is_write = bool(spec and spec.is_write)
                row = sessions.add_tool_call(
                    self.db,
                    session_id=session.id,
                    round_index=round_index,
                    llm_tool_call_id=call.id,
                    tool_name=call.name,
                    arguments_json=call.arguments[:_TOOL_MESSAGE_LIMIT],
                    is_write=is_write,
                    status=AgentToolCallStatus.REQUESTED,
                )

                if total_calls > self.max_tool_calls:
                    limit_exceeded = True
                    self._reject_tool(
                        session_id=session.id,
                        row=row,
                        call=call,
                        messages=messages,
                        events=events,
                        code="TOOL_CALL_LIMIT_EXCEEDED",
                        message=f"本轮工具调用次数超过上限 {self.max_tool_calls}，该调用未执行",
                    )
                    continue

                if spec is None:
                    self._reject_tool(
                        session_id=session.id,
                        row=row,
                        call=call,
                        messages=messages,
                        events=events,
                        code="UNKNOWN_TOOL",
                        message=f"工具 {call.name} 不在白名单中",
                    )
                    continue

                try:
                    args, _canonical = self.registry.validate_arguments(spec, call.arguments)
                except ToolValidationError as exc:
                    self._reject_tool(
                        session_id=session.id,
                        row=row,
                        call=call,
                        messages=messages,
                        events=events,
                        code=exc.code,
                        message=str(exc),
                    )
                    continue

                if spec.is_write:
                    if pending_action is not None:
                        self._reject_tool(
                            session_id=session.id,
                            row=row,
                            call=call,
                            messages=messages,
                            events=events,
                            code="NOT_EXECUTED_PENDING_CONFIRMATION",
                            message="前一个写操作正在等待确认，本调用未执行",
                        )
                        continue
                    if pending_before is not None:
                        self._reject_tool(
                            session_id=session.id,
                            row=row,
                            call=call,
                            messages=messages,
                            events=events,
                            code="PENDING_ACTION_EXISTS",
                            message="当前会话已有待确认写操作，请先确认或取消",
                        )
                        continue
                    if write_call_count > 1:
                        self._reject_tool(
                            session_id=session.id,
                            row=row,
                            call=call,
                            messages=messages,
                            events=events,
                            code="MULTIPLE_WRITE_CALLS_REJECTED",
                            message="一次只能准备一个写操作，本调用未执行",
                        )
                        continue

                    try:
                        outcome = spec.prepare(ctx, args)
                    except ToolExecutionFailure as exc:
                        self._tool_failure(
                            session_id=session.id,
                            row=row,
                            call=call,
                            messages=messages,
                            events=events,
                            code=exc.code,
                            message=exc.message,
                            details=exc.details,
                        )
                        continue

                    if not outcome.requires_confirmation or outcome.preview is None:
                        self._tool_failure(
                            session_id=session.id,
                            row=row,
                            call=call,
                            messages=messages,
                            events=events,
                            code="INVALID_WRITE_TOOL_CONTRACT",
                            message="写工具未返回确认预览，已拒绝执行",
                        )
                        continue

                    pending_action = actions.create_pending_action(
                        self.db,
                        session_id=session.id,
                        tool_call_id=call.id,
                        tool_name=spec.name,
                        payload=args,
                        preview=outcome.preview,
                        ttl_minutes=self.pending_ttl_minutes,
                    )
                    confirmation_data = {
                        "status": "awaiting_confirmation",
                        "action_id": pending_action.id,
                        "preview": outcome.preview,
                        "message": "写操作尚未执行，必须由用户通过确认接口确认",
                    }
                    sessions.update_tool_call(
                        self.db,
                        row,
                        status=AgentToolCallStatus.AWAITING_CONFIRMATION,
                        result=confirmation_data,
                        pending_action_id=pending_action.id,
                    )
                    sessions.add_tool_result_message(
                        self.db,
                        session_id=session.id,
                        tool_name=call.name,
                        tool_call_id=call.id,
                        result=confirmation_data,
                        kind=AgentMessageKind.CONFIRMATION_REQUEST,
                    )
                    messages.append(self._tool_message(call.id, confirmation_data))
                    events.append(
                        {
                            "tool_call_id": call.id,
                            "tool_name": call.name,
                            "status": "awaiting_confirmation",
                            "error_code": None,
                            "error_message": None,
                            "pending_action_id": pending_action.id,
                        }
                    )
                    continue

                # 读工具：直接执行
                if pending_action is not None:
                    self._reject_tool(
                        session_id=session.id,
                        row=row,
                        call=call,
                        messages=messages,
                        events=events,
                        code="NOT_EXECUTED_PENDING_CONFIRMATION",
                        message="写操作正在等待确认，本调用未执行",
                    )
                    continue

                try:
                    outcome = spec.prepare(ctx, args)
                except ToolExecutionFailure as exc:
                    self._tool_failure(
                        session_id=session.id,
                        row=row,
                        call=call,
                        messages=messages,
                        events=events,
                        code=exc.code,
                        message=exc.message,
                        details=exc.details,
                    )
                    continue
                except KnowledgeError:
                    logger.warning("知识检索工具失败 session_id=%s", session.id)
                    self._tool_failure(
                        session_id=session.id,
                        row=row,
                        call=call,
                        messages=messages,
                        events=events,
                        code="RAG_UNAVAILABLE",
                        message="知识库检索暂时不可用，请稍后重试或创建工单",
                    )
                    continue
                except Exception:
                    logger.exception("工具执行异常 tool=%s", spec.name)
                    self._tool_failure(
                        session_id=session.id,
                        row=row,
                        call=call,
                        messages=messages,
                        events=events,
                        code="TOOL_EXECUTION_ERROR",
                        message="工具执行失败，请稍后重试",
                    )
                    continue

                sessions.update_tool_call(
                    self.db, row, status=AgentToolCallStatus.COMPLETED, result=outcome.data
                )
                sessions.add_tool_result_message(
                    self.db,
                    session_id=session.id,
                    tool_name=call.name,
                    tool_call_id=call.id,
                    result=outcome.data,
                )
                messages.append(self._tool_message(call.id, outcome.data))
                events.append(
                    {
                        "tool_call_id": call.id,
                        "tool_name": call.name,
                        "status": "completed",
                        "error_code": None,
                        "error_message": None,
                        "pending_action_id": None,
                    }
                )

            if pending_action is not None:
                preview = json.loads(pending_action.preview_json)
                reply = self._pending_reply(pending_action, preview)
                return RunResult(
                    session_id=session.id,
                    reply=reply,
                    status="awaiting_confirmation",
                    sources=ctx.sources,
                    pending_action=actions.pending_action_public(pending_action),
                    tool_events=events,
                )

            if limit_exceeded:
                reply = (
                    f"本轮工具调用次数超过上限（{self.max_tool_calls}），"
                    "未执行的操作不会自动重试。请拆分问题后重新提问。"
                )
                sessions.add_error_message(self.db, session.id, reply)
                return RunResult(
                    session_id=session.id,
                    reply=reply,
                    status="failed",
                    sources=ctx.sources,
                    tool_events=events,
                )

        reply = (
            f"模型连续 {self.max_tool_rounds} 轮仍在请求工具，已停止以避免无限循环。"
            "请缩小问题范围或直接描述需要办理的事项。"
        )
        sessions.add_error_message(self.db, session.id, reply)
        return RunResult(
            session_id=session.id,
            reply=reply,
            status="failed",
            sources=ctx.sources,
            tool_events=events,
        )

    # ------------------------------------------------------------------ 辅助
    def _resolve_spec(self, name: str) -> Any:
        try:
            return self.registry.get(name)
        except UnknownToolError:
            return None

    def _known_spec_is_write(self, name: str) -> bool:
        spec = self._resolve_spec(name)
        return bool(spec and spec.is_write)

    def _reject_tool(
        self,
        *,
        session_id: str,
        row: AgentToolCall,
        call: LLMToolCall,
        messages: list[dict[str, Any]],
        events: list[dict[str, Any]],
        code: str,
        message: str,
    ) -> None:
        data = {"status": "rejected", "error_code": code, "message": message}
        sessions.update_tool_call(
            self.db,
            row,
            status=AgentToolCallStatus.REJECTED,
            result=data,
            error_code=code,
            error_message=message,
        )
        sessions.add_tool_result_message(
            self.db,
            session_id=session_id,
            tool_name=call.name,
            tool_call_id=call.id,
            result=data,
        )
        messages.append(self._tool_message(call.id, data))
        events.append(
            {
                "tool_call_id": call.id,
                "tool_name": call.name,
                "status": "rejected",
                "error_code": code,
                "error_message": message,
                "pending_action_id": None,
            }
        )

    def _tool_failure(
        self,
        *,
        session_id: str,
        row: AgentToolCall,
        call: LLMToolCall,
        messages: list[dict[str, Any]],
        events: list[dict[str, Any]],
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        data = {
            "status": "error",
            "error_code": code,
            "message": message,
            "details": details or {},
        }
        sessions.update_tool_call(
            self.db,
            row,
            status=AgentToolCallStatus.FAILED,
            result=data,
            error_code=code,
            error_message=message,
        )
        sessions.add_tool_result_message(
            self.db,
            session_id=session_id,
            tool_name=call.name,
            tool_call_id=call.id,
            result=data,
        )
        messages.append(self._tool_message(call.id, data))
        events.append(
            {
                "tool_call_id": call.id,
                "tool_name": call.name,
                "status": "failed",
                "error_code": code,
                "error_message": message,
                "pending_action_id": None,
            }
        )

    @staticmethod
    def _tool_message(tool_call_id: str, data: dict[str, Any]) -> dict[str, Any]:
        content = json.dumps(data, ensure_ascii=False, sort_keys=True)
        if len(content) > _TOOL_MESSAGE_LIMIT:
            content = content[:_TOOL_MESSAGE_LIMIT] + "...[已截断]"
        return {"role": "tool", "tool_call_id": tool_call_id, "content": content}

    @staticmethod
    def _sanitize_citations(reply: str, sources: list[dict[str, Any]]) -> str:
        # citation 在来源中通常带方括号，而正则可选组只捕获括号内文本；
        # 两种形式都接受，避免把真实引用误判为伪造。
        allowed = {
            str(item.get("citation")).strip("[]") for item in sources if item.get("citation")
        }
        if not allowed:
            return _CITATION_PATTERN.sub(_UNVERIFIED_CITATION, reply)
        return _CITATION_PATTERN.sub(
            lambda match: match.group(0) if match.group(1) in allowed else _UNVERIFIED_CITATION,
            reply,
        )

    @staticmethod
    def _is_clarification(reply: str) -> bool:
        stripped = reply.strip()
        if stripped.endswith(("?", "？")):
            return True
        return any(hint in stripped for hint in _CLARIFICATION_HINTS)

    @staticmethod
    def _pending_reply(action: PendingAgentAction, preview: dict[str, Any]) -> str:
        summary = preview.get("summary") or action.tool_name
        return (
            f"该操作需要人工确认：{summary}。\n"
            f"待确认操作 ID：{action.id}\n"
            "确认前不会写入任何数据；请通过 `POST /api/v1/agent/actions/"
            f"{action.id}/confirm` 确认，或使用取消接口拒绝。"
        )

    def _resume_messages(
        self,
        session: Any,
        action: PendingAgentAction,
        result: dict[str, Any],
    ) -> list[dict[str, Any]]:
        history = sessions.load_history(
            self.db,
            session_id=session.id,
            limit=self.history_message_limit,
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": self._system_prompt()}]
        messages.extend(
            {"role": item.role.value.lower(), "content": item.content} for item in history
        )
        messages.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": action.tool_call_id,
                        "type": "function",
                        "function": {
                            "name": action.tool_name,
                            "arguments": action.action_payload_json,
                        },
                    }
                ],
            }
        )
        messages.append(
            {
                "role": "tool",
                "tool_call_id": action.tool_call_id,
                "content": json.dumps(
                    {"status": "executed", "result": result},
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            }
        )
        return messages

    @staticmethod
    def _execution_reply(action: PendingAgentAction, result: dict[str, Any]) -> str:
        if action.tool_name == "create_ticket":
            return f"工单已创建成功，编号为 {result.get('ticket_no', '未知')}。"
        if action.tool_name == "add_ticket_comment":
            return f"评论已添加到工单 {result.get('ticket_no', '')}。"
        if action.tool_name == "transition_ticket":
            return (
                f"工单 {result.get('ticket_no', '')} 状态已从 "
                f"{result.get('from_status', '')} 流转到 {result.get('to_status', '')}。"
            )
        return "操作已执行成功。"

    def _record_error_safely(self, session_id: str, message: str) -> None:
        try:
            sessions.add_error_message(self.db, session_id, message[:1000])
        except Exception:
            logger.warning("记录 Agent 错误消息失败 session_id=%s", session_id)


def _safe_json(raw: str | None) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw
