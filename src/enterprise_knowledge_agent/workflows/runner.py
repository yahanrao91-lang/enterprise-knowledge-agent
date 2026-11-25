"""工作流统一入口。

对外只暴露 WorkflowRunner.run()，调用方不需要知道 LangGraph 的细节。
返回结构复用旧版 RunResult，因此可以与 AgentService.chat() 直接对拍。
"""

import logging
from typing import Any

from sqlalchemy.orm import Session

from enterprise_knowledge_agent.agent.exceptions import AgentError
from enterprise_knowledge_agent.agent.providers.base import LLMProvider
from enterprise_knowledge_agent.agent.schemas import AgentChatRequest
from enterprise_knowledge_agent.agent.service import RunResult
from enterprise_knowledge_agent.agent.tools.registry import ToolRegistry
from enterprise_knowledge_agent.auth.principal import Principal
from enterprise_knowledge_agent.knowledge.service import KnowledgeService
from enterprise_knowledge_agent.workflows.graph import build_agent_workflow
from enterprise_knowledge_agent.workflows.nodes import AgentWorkflowNodes

logger = logging.getLogger(__name__)

_DEFAULT_RECURSION_LIMIT = 25


class WorkflowRunner:
    """一次请求一个实例；内部持有数据库连接与认证身份。"""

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
        self.nodes = AgentWorkflowNodes(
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
        self.graph = build_agent_workflow(self.nodes)

    def run(self, request: AgentChatRequest) -> RunResult:
        """与 AgentService.chat() 同签名的执行入口。"""
        initial_state: dict[str, Any] = {
            "user_message": request.message,
            "requested_session_id": request.session_id,
            "messages": [],
            "round_index": 0,
            "total_calls": 0,
            "events": [],
            "sources": [],
            "tool_calls": [],
            "pending_action_id": None,
            "limit_exceeded": False,
        }
        recursion_limit = max(
            _DEFAULT_RECURSION_LIMIT,
            self.nodes.service.max_tool_rounds * 2 + 10,
        )
        try:
            final = self.graph.invoke(
                initial_state,
                config={"recursion_limit": recursion_limit},
            )
        except AgentError as exc:
            # 与旧版 chat() 一致：模型调用失败时保留用户消息并记录错误消息，
            # 然后把原异常交给上层（FastAPI 负责映射状态码）。
            session = self.nodes.session
            if session is not None and self.nodes.user_message_added:
                self.nodes.service._record_error_safely(session.id, str(exc))
            raise

        return RunResult(
            session_id=str(final["session_id"]),
            reply=str(final.get("reply", "")),
            status=str(final.get("status", "failed")),
            sources=list(final.get("sources", [])),
            pending_action=final.get("pending_action"),
            tool_events=list(final.get("events", [])),
        )
