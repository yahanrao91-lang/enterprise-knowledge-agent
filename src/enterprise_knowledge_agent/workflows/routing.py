"""条件路由：纯函数，只读取 State 并返回下一个节点名。

纯函数的好处：
1. 不访问数据库、不调用模型，单元测试不需要任何夹具；
2. 路由规则集中在一处，节点只负责“做事”，不负责“决定下一步”；
3. 与旧版 AgentService._run_loop 里的 if/for 一一对应，便于行为对拍。
"""

from typing import Literal

from enterprise_knowledge_agent.workflows.state import AgentWorkflowState


def route_after_model(state: AgentWorkflowState) -> Literal["tools", "answer"]:
    """模型返回后：有工具调用就去执行工具，否则直接生成最终回答。"""
    return "tools" if state.get("tool_calls") else "answer"


def route_after_tools(state: AgentWorkflowState) -> Literal["model", "pending", "failed"]:
    """工具执行后：优先处理待确认写操作，其次判断是否越界，最后回到模型。"""
    if state.get("pending_action_id"):
        # 与旧版一致：只要本轮生成了 PENDING，立即停止并返回确认提示，
        # 不再调用模型，也不继续执行本轮剩余逻辑。
        return "pending"

    if state.get("limit_exceeded"):
        return "failed"

    if int(state.get("round_index", 0)) >= int(state.get("max_tool_rounds", 1)):
        # 旧版是固定次数 for 循环：跑满 max_tool_rounds 轮后退出并返回失败。
        return "failed"

    return "model"
