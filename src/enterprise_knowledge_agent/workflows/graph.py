"""StateGraph 组装：整个项目里唯一直接使用 LangGraph 构图 API 的地方。

图的结构：

    START -> prepare -> call_model
                          ├─ 有工具调用 -> run_tools
                          │                 ├─ 生成 PENDING -> finalize_pending -> END
                          │                 ├─ 次数/轮次越界 -> finalize_failure -> END
                          │                 └─ 否则回到 call_model
                          └─ 无工具调用 -> finalize_answer -> END

- Node（节点）：一个函数，读取 State，返回要更新的字段；
- Edge（普通边）：固定流向，如 prepare -> call_model；
- Conditional Edge（条件边）：调用 routing.py 的纯函数决定下一站。
"""

from typing import Any

from langgraph.graph import END, START, StateGraph

from enterprise_knowledge_agent.workflows.nodes import AgentWorkflowNodes
from enterprise_knowledge_agent.workflows.routing import (
    route_after_model,
    route_after_tools,
)
from enterprise_knowledge_agent.workflows.state import AgentWorkflowState


def build_agent_workflow(nodes: AgentWorkflowNodes) -> Any:
    """把节点与边连接起来并编译成可执行图（Phase 1 不挂 Checkpointer）。"""
    builder = StateGraph(AgentWorkflowState)

    builder.add_node("prepare", nodes.prepare)
    builder.add_node("call_model", nodes.call_model)
    builder.add_node("run_tools", nodes.run_tools)
    builder.add_node("finalize_answer", nodes.finalize_answer)
    builder.add_node("finalize_pending", nodes.finalize_pending)
    builder.add_node("finalize_failure", nodes.finalize_failure)

    builder.add_edge(START, "prepare")
    builder.add_edge("prepare", "call_model")

    # 条件边：模型返回后，根据是否有 tool_calls 二选一
    builder.add_conditional_edges(
        "call_model",
        route_after_model,
        {"tools": "run_tools", "answer": "finalize_answer"},
    )

    # 条件边：工具执行后，可能回到模型、停在待确认、或直接失败
    builder.add_conditional_edges(
        "run_tools",
        route_after_tools,
        {
            "model": "call_model",
            "pending": "finalize_pending",
            "failed": "finalize_failure",
        },
    )

    builder.add_edge("finalize_answer", END)
    builder.add_edge("finalize_pending", END)
    builder.add_edge("finalize_failure", END)

    return builder.compile()
