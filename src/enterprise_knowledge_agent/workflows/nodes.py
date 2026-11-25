"""LangGraph 节点：对既有 Agent 业务模块的薄适配。

节点只负责“一次处理步骤”，业务规则全部复用现有模块：
- 会话与消息持久化 -> agent/sessions.py；
- 工具白名单与参数校验 -> agent/tools/registry.py；
- 读工具执行 / 写工具预览 -> agent/tools/*；
- 写操作落 PENDING -> agent/actions.create_pending_action；
- 引用校验、拒绝与失败记录 -> AgentService 的现有辅助方法。

本模块**没有**复制写操作执行逻辑：真实写操作只能由
actions.confirm_action() 在确认接口中执行，这里只生成待确认操作。

说明：Phase 1 的节点是同步函数，运行时依赖（Session、Provider、Principal）
保存在 AgentWorkflowNodes 实例中，不进入 State，因此 State 可序列化。
"""

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from enterprise_knowledge_agent.agent import actions, sessions
from enterprise_knowledge_agent.agent.exceptions import (
    AgentEmptyResponseError,
    ToolValidationError,
)
from enterprise_knowledge_agent.agent.providers.base import LLMProvider, LLMToolCall
from enterprise_knowledge_agent.agent.service import _TOOL_MESSAGE_LIMIT, AgentService
from enterprise_knowledge_agent.agent.tools.context import (
    ToolContext,
    ToolExecutionFailure,
)
from enterprise_knowledge_agent.agent.tools.registry import ToolRegistry, ToolSpec
from enterprise_knowledge_agent.auth.principal import Principal
from enterprise_knowledge_agent.knowledge.exceptions import KnowledgeError
from enterprise_knowledge_agent.knowledge.service import KnowledgeService
from enterprise_knowledge_agent.models.agent_session import AgentSession
from enterprise_knowledge_agent.models.agent_tool_call import AgentToolCall
from enterprise_knowledge_agent.models.enums import AgentMessageKind, AgentToolCallStatus
from enterprise_knowledge_agent.models.pending_agent_action import PendingAgentAction
from enterprise_knowledge_agent.workflows.state import AgentWorkflowState

logger = logging.getLogger(__name__)


@dataclass
class _ToolRun:
    """单轮工具执行的局部累加器（只在本节点内使用，不进入 State）。"""

    session_id: str
    round_index: int
    messages: list[dict[str, Any]]
    events: list[dict[str, Any]]
    total_calls: int
    pending_before: PendingAgentAction | None
    write_call_count: int
    pending_action: PendingAgentAction | None = None
    limit_exceeded: bool = False
    sources: list[dict[str, Any]] = field(default_factory=list)


class AgentWorkflowNodes:
    """工作流的六个节点，以及它们共享的运行时依赖。"""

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
        self.db = db
        self.knowledge_service = knowledge_service
        self.actor = actor
        # 复用 AgentService 作为“业务规则容器”：只调用其细粒度辅助方法，
        # 绝不调用 chat()/_run_loop()，控制流完全由 LangGraph 负责。
        self.service = AgentService(
            db,
            provider,
            knowledge_service,
            actor=actor,
            registry=registry,
            max_tool_rounds=max_tool_rounds,
            max_tool_calls=max_tool_calls,
            history_message_limit=history_message_limit,
            pending_ttl_minutes=pending_ttl_minutes,
        )
        self._session: AgentSession | None = None
        self._ctx: ToolContext | None = None
        self._user_message_added = False

    # ------------------------------------------------------------ 供 Runner 查询
    @property
    def session(self) -> AgentSession | None:
        return self._session

    @property
    def user_message_added(self) -> bool:
        return self._user_message_added

    # ------------------------------------------------------------------ 1. 准备
    def prepare(self, state: AgentWorkflowState) -> dict[str, Any]:
        """建立会话、保存用户消息、载入历史并组装模型消息。"""
        self._session = None
        self._user_message_added = False
        message = state["user_message"]

        session = sessions.get_or_create_session(
            self.db,
            session_id=state.get("requested_session_id"),
            user_id=self.actor.user_id,
            requester_name=self.actor.display_name,
            requester_department=self.actor.department,
        )
        self._session = session
        user_message = sessions.add_user_message(self.db, session.id, message)
        self._user_message_added = True

        history = sessions.load_history(
            self.db,
            session_id=session.id,
            limit=self.service.history_message_limit,
            exclude_message_id=user_message.id,
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.service._system_prompt()}
        ]
        messages.extend(
            {"role": item.role.value.lower(), "content": item.content} for item in history
        )
        messages.append({"role": "user", "content": message})

        self._ctx = ToolContext(
            db=self.db,
            knowledge_service=self.knowledge_service,
            actor=self.actor,
        )
        return {
            "session_id": session.id,
            "messages": messages,
            "round_index": 0,
            "total_calls": 0,
            "max_tool_rounds": self.service.max_tool_rounds,
            "events": [],
            "sources": [],
            "tool_calls": [],
            "assistant_text": "",
            "pending_action_id": None,
            "pending_action": None,
            "limit_exceeded": False,
            "reply": "",
            "status": "",
        }

    # ------------------------------------------------------------------ 2. 模型
    def call_model(self, state: AgentWorkflowState) -> dict[str, Any]:
        """调用现有 Provider 一次，把文本与工具调用写回 State。"""
        response = self.service._require_provider().complete(
            list(state["messages"]),
            self.service.registry.function_schemas(),
        )
        text = (response.content or "").strip()
        tool_calls = [
            {"id": call.id, "name": call.name, "arguments": call.arguments}
            for call in response.tool_calls
        ]
        round_index = int(state.get("round_index", 0)) + 1

        if not tool_calls:
            if not text:
                raise AgentEmptyResponseError("模型返回了空响应")
            # 最终回答在 finalize_answer 中统一做引用校验与持久化，
            # 与旧版“无工具调用时直接返回”的顺序保持一致。
            return {"assistant_text": text, "tool_calls": [], "round_index": round_index}

        messages = list(state["messages"])
        if text:
            persisted = self.service._sanitize_citations(text, list(state.get("sources", [])))
            sessions.add_assistant_message(self.db, state["session_id"], persisted)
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
        return {
            "messages": messages,
            "assistant_text": text,
            "tool_calls": tool_calls,
            "round_index": round_index,
        }

    # -------------------------------------------------------------- 3. 工具执行
    def run_tools(self, state: AgentWorkflowState) -> dict[str, Any]:
        """执行本轮全部工具调用；写工具只生成 PENDING，不写业务数据。"""
        calls = [
            LLMToolCall(id=item["id"], name=item["name"], arguments=item["arguments"])
            for item in state.get("tool_calls", [])
        ]
        run = _ToolRun(
            session_id=state["session_id"],
            round_index=int(state["round_index"]),
            messages=list(state["messages"]),
            events=list(state.get("events", [])),
            total_calls=int(state.get("total_calls", 0)),
            pending_before=actions.find_active_action(self.db, state["session_id"]),
            write_call_count=sum(
                1 for call in calls if self.service._known_spec_is_write(call.name)
            ),
        )

        for call in calls:
            self._process_call(run, call)

        return {
            "messages": run.messages,
            "events": run.events,
            "total_calls": run.total_calls,
            "limit_exceeded": run.limit_exceeded,
            "sources": list(self._require_ctx().sources),
            "pending_action_id": run.pending_action.id if run.pending_action else None,
        }

    def _process_call(self, run: _ToolRun, call: LLMToolCall) -> None:
        """分发单个工具调用；顺序与旧版 _run_loop 完全一致。"""
        run.total_calls += 1
        spec = self.service._resolve_spec(call.name)
        row = sessions.add_tool_call(
            self.db,
            session_id=run.session_id,
            round_index=run.round_index,
            llm_tool_call_id=call.id,
            tool_name=call.name,
            arguments_json=call.arguments[:_TOOL_MESSAGE_LIMIT],
            is_write=bool(spec and spec.is_write),
            status=AgentToolCallStatus.REQUESTED,
        )

        if run.total_calls > self.service.max_tool_calls:
            run.limit_exceeded = True
            self._reject(
                run,
                row,
                call,
                code="TOOL_CALL_LIMIT_EXCEEDED",
                message=(f"本轮工具调用次数超过上限 {self.service.max_tool_calls}，该调用未执行"),
            )
            return

        if spec is None:
            self._reject(
                run,
                row,
                call,
                code="UNKNOWN_TOOL",
                message=f"工具 {call.name} 不在白名单中",
            )
            return

        try:
            args, _canonical = self.service.registry.validate_arguments(spec, call.arguments)
        except ToolValidationError as exc:
            self._reject(run, row, call, code=exc.code, message=str(exc))
            return

        if spec.is_write:
            self._process_write(run, call, spec, row, args)
            return
        self._process_read(run, call, spec, row, args)

    def _process_write(
        self,
        run: _ToolRun,
        call: LLMToolCall,
        spec: ToolSpec,
        row: AgentToolCall,
        args: Any,
    ) -> None:
        """写工具只做只读预检查并落 PENDING；绝不执行真实写入。"""
        gate = self._write_gate(run)
        if gate is not None:
            self._reject(run, row, call, code=gate[0], message=gate[1])
            return

        try:
            outcome = spec.prepare(self._require_ctx(), args)
        except ToolExecutionFailure as exc:
            self._failure(run, row, call, code=exc.code, message=exc.message, details=exc.details)
            return

        if not outcome.requires_confirmation or outcome.preview is None:
            self._failure(
                run,
                row,
                call,
                code="INVALID_WRITE_TOOL_CONTRACT",
                message="写工具未返回确认预览，已拒绝执行",
            )
            return

        pending_action = actions.create_pending_action(
            self.db,
            session_id=run.session_id,
            tool_call_id=call.id,
            tool_name=spec.name,
            payload=args,
            preview=outcome.preview,
            ttl_minutes=self.service.pending_ttl_minutes,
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
            session_id=run.session_id,
            tool_name=call.name,
            tool_call_id=call.id,
            result=confirmation_data,
            kind=AgentMessageKind.CONFIRMATION_REQUEST,
        )
        run.messages.append(self.service._tool_message(call.id, confirmation_data))
        run.events.append(
            {
                "tool_call_id": call.id,
                "tool_name": call.name,
                "status": "awaiting_confirmation",
                "error_code": None,
                "error_message": None,
                "pending_action_id": pending_action.id,
            }
        )
        run.pending_action = pending_action

    def _write_gate(self, run: _ToolRun) -> tuple[str, str] | None:
        """写操作前置检查，返回 (错误码, 提示) 或 None。"""
        if run.pending_action is not None:
            return (
                "NOT_EXECUTED_PENDING_CONFIRMATION",
                "前一个写操作正在等待确认，本调用未执行",
            )
        if run.pending_before is not None:
            return (
                "PENDING_ACTION_EXISTS",
                "当前会话已有待确认写操作，请先确认或取消",
            )
        if run.write_call_count > 1:
            return (
                "MULTIPLE_WRITE_CALLS_REJECTED",
                "一次只能准备一个写操作，本调用未执行",
            )
        return None

    def _process_read(
        self,
        run: _ToolRun,
        call: LLMToolCall,
        spec: ToolSpec,
        row: AgentToolCall,
        args: Any,
    ) -> None:
        """读工具直接调用既有实现；异常按旧版规则归一化为工具错误。"""
        if run.pending_action is not None:
            self._reject(
                run,
                row,
                call,
                code="NOT_EXECUTED_PENDING_CONFIRMATION",
                message="写操作正在等待确认，本调用未执行",
            )
            return

        try:
            outcome = spec.prepare(self._require_ctx(), args)
        except ToolExecutionFailure as exc:
            self._failure(run, row, call, code=exc.code, message=exc.message, details=exc.details)
            return
        except KnowledgeError:
            logger.warning("知识检索工具失败 session_id=%s", run.session_id)
            self._failure(
                run,
                row,
                call,
                code="RAG_UNAVAILABLE",
                message="知识库检索暂时不可用，请稍后重试或创建工单",
            )
            return
        except Exception:
            logger.exception("工具执行异常 tool=%s", spec.name)
            self._failure(
                run,
                row,
                call,
                code="TOOL_EXECUTION_ERROR",
                message="工具执行失败，请稍后重试",
            )
            return

        sessions.update_tool_call(
            self.db, row, status=AgentToolCallStatus.COMPLETED, result=outcome.data
        )
        sessions.add_tool_result_message(
            self.db,
            session_id=run.session_id,
            tool_name=call.name,
            tool_call_id=call.id,
            result=outcome.data,
        )
        run.messages.append(self.service._tool_message(call.id, outcome.data))
        run.events.append(
            {
                "tool_call_id": call.id,
                "tool_name": call.name,
                "status": "completed",
                "error_code": None,
                "error_message": None,
                "pending_action_id": None,
            }
        )

    # -------------------------------------------------------------- 4. 收尾节点
    def finalize_answer(self, state: AgentWorkflowState) -> dict[str, Any]:
        """无工具调用的最终回答：引用校验、持久化、状态判定。"""
        reply = self.service._sanitize_citations(
            state.get("assistant_text", ""), list(state.get("sources", []))
        )
        sessions.add_assistant_message(self.db, state["session_id"], reply)
        status = "needs_information" if self.service._is_clarification(reply) else "completed"
        return {"reply": reply, "status": status, "sources": list(state.get("sources", []))}

    def finalize_pending(self, state: AgentWorkflowState) -> dict[str, Any]:
        """生成待确认提示；此处不执行任何业务写入。"""
        action = actions.get_action(self.db, str(state["pending_action_id"]))
        preview = json.loads(action.preview_json)
        return {
            "reply": self.service._pending_reply(action, preview),
            "status": "awaiting_confirmation",
            "pending_action": actions.pending_action_public(action),
            "sources": list(state.get("sources", [])),
        }

    def finalize_failure(self, state: AgentWorkflowState) -> dict[str, Any]:
        """工具调用越界或轮次耗尽：写入错误消息并返回 failed。"""
        if state.get("limit_exceeded"):
            reply = (
                f"本轮工具调用次数超过上限（{self.service.max_tool_calls}），"
                "未执行的操作不会自动重试。请拆分问题后重新提问。"
            )
        else:
            reply = (
                f"模型连续 {self.service.max_tool_rounds} 轮仍在请求工具，已停止以避免无限循环。"
                "请缩小问题范围或直接描述需要办理的事项。"
            )
        sessions.add_error_message(self.db, state["session_id"], reply)
        return {"reply": reply, "status": "failed", "sources": list(state.get("sources", []))}

    # ------------------------------------------------------------------ 辅助
    def _reject(
        self,
        run: _ToolRun,
        row: AgentToolCall,
        call: LLMToolCall,
        *,
        code: str,
        message: str,
    ) -> None:
        self.service._reject_tool(
            session_id=run.session_id,
            row=row,
            call=call,
            messages=run.messages,
            events=run.events,
            code=code,
            message=message,
        )

    def _failure(
        self,
        run: _ToolRun,
        row: AgentToolCall,
        call: LLMToolCall,
        *,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.service._tool_failure(
            session_id=run.session_id,
            row=row,
            call=call,
            messages=run.messages,
            events=run.events,
            code=code,
            message=message,
            details=details,
        )

    def _require_ctx(self) -> ToolContext:
        if self._ctx is None:
            raise RuntimeError("工作流尚未执行 prepare 节点")
        return self._ctx
