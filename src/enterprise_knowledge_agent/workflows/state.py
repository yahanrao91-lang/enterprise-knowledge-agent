"""LangGraph 工作流状态定义。

这里的 State 只保存**可序列化的数据**：
- 会话 ID、消息、轮次计数、工具事件、来源、待确认操作 ID；
- 不保存 SQLAlchemy Session、Principal、KnowledgeService 等运行时对象。

运行时对象放在 AgentWorkflowNodes 实例里，由 Runner 在进程内持有。
这样设计是为下一阶段的 Checkpointer 做准备：State 可以安全落盘，
恢复时再重新注入数据库连接与认证身份。
"""

from typing import Any, TypedDict


class AgentWorkflowState(TypedDict, total=False):
    """一次 Agent 对话运行期间在节点之间共享的全部数据。

    所有字段都是可选（total=False），因为每个节点只返回自己更新的字段，
    LangGraph 会把返回的局部字典合并进总状态。
    """

    # 输入
    user_message: str
    requested_session_id: str | None

    # 会话与消息
    session_id: str
    messages: list[dict[str, Any]]

    # 有界循环控制
    round_index: int
    total_calls: int
    max_tool_rounds: int

    # 本轮模型输出
    assistant_text: str
    tool_calls: list[dict[str, Any]]

    # 工具执行结果
    events: list[dict[str, Any]]
    sources: list[dict[str, Any]]
    pending_action_id: str | None
    limit_exceeded: bool

    # 最终对外结果
    reply: str
    status: str
    pending_action: dict[str, Any] | None
