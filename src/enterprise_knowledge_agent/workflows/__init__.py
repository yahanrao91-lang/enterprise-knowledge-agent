"""LangGraph 工作流包（Phase 1：独立可测，尚未接入 FastAPI）。

旧版 AgentService 保持默认路径；本包提供平行编排引擎，两者共享同一套
领域模块、数据库与人工确认逻辑。
"""

from enterprise_knowledge_agent.workflows.graph import build_agent_workflow
from enterprise_knowledge_agent.workflows.nodes import AgentWorkflowNodes
from enterprise_knowledge_agent.workflows.runner import WorkflowRunner
from enterprise_knowledge_agent.workflows.state import AgentWorkflowState

__all__ = [
    "AgentWorkflowNodes",
    "AgentWorkflowState",
    "WorkflowRunner",
    "build_agent_workflow",
]
