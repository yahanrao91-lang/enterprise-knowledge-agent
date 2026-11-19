"""第三阶段：受控工具调用 Agent。

模块边界：
- providers：模型供应商抽象与 DeepSeek/Mock 实现
- tools：白名单工具注册、参数校验与业务适配
- actions：待确认写操作生命周期
- sessions：会话、消息、工具审计持久化
- service：有界工具循环与编排
"""

from enterprise_knowledge_agent.agent.exceptions import AgentError

__all__ = ["AgentError"]
