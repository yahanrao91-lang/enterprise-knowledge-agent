"""工单领域异常。

领域层只抛出这些异常，API 层负责翻译为 HTTP 状态码。
这样业务规则不依赖 FastAPI，后续可同时被 HTTP API 和 Agent 工具复用。
"""

from enterprise_knowledge_agent.models.enums import TicketStatus


class TicketError(Exception):
    """工单领域异常基类。"""


class TicketNotFoundError(TicketError):
    """工单不存在。"""

    def __init__(self, ticket_id: int) -> None:
        self.ticket_id = ticket_id
        super().__init__(f"工单 {ticket_id} 不存在")


class InvalidTransitionError(TicketError):
    """非法的状态流转请求。"""

    def __init__(
        self,
        from_status: TicketStatus,
        to_status: TicketStatus,
        allowed: frozenset[TicketStatus],
    ) -> None:
        self.from_status = from_status
        self.to_status = to_status
        self.allowed = allowed
        allowed_text = ", ".join(sorted(item.value for item in allowed)) or "无（终态）"
        super().__init__(
            f"不允许从 {from_status.value} 流转到 {to_status.value}；允许的目标状态：{allowed_text}"
        )


class DuplicateTicketNumberError(TicketError):
    """工单编号冲突（唯一约束）。"""

    def __init__(self, ticket_no: str) -> None:
        self.ticket_no = ticket_no
        super().__init__(f"工单编号 {ticket_no} 已存在")


class PersistenceError(TicketError):
    """数据库写入失败（已回滚）。"""

    def __init__(self, message: str = "数据库写入失败，请稍后重试") -> None:
        super().__init__(message)
