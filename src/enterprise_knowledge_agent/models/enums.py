"""工单领域枚举与状态流转规则。"""

from enum import Enum, StrEnum

from sqlalchemy import Enum as SAEnum


def enum_column[E: Enum](enum_class: type[E], *, name: str, length: int = 32) -> SAEnum:
    """创建存储枚举「值」而非「名称」的 SQLAlchemy 枚举列类型。

    native_enum=False：SQLite 不支持原生 ENUM，使用 VARCHAR + CHECK 约束。
    validate_strings=True：数据库层再兜底校验非法值。
    """
    return SAEnum(
        enum_class,
        name=name,
        native_enum=False,
        length=length,
        values_callable=lambda cls: [member.value for member in cls],
        validate_strings=True,
    )


class TicketPriority(StrEnum):
    """工单优先级。"""

    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    URGENT = "URGENT"


class TicketStatus(StrEnum):
    """工单状态。CLOSED / CANCELLED 为终态。"""

    NEW = "NEW"
    IN_PROGRESS = "IN_PROGRESS"
    WAITING_USER = "WAITING_USER"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"


class UserRole(StrEnum):
    """本地用户角色。权限必须在后端校验，不能只依赖前端菜单隐藏。"""

    EMPLOYEE = "EMPLOYEE"
    IT_SUPPORT = "IT_SUPPORT"
    ADMIN = "ADMIN"


class ActorType(StrEnum):
    """操作人类型。"""

    USER = "USER"
    AGENT = "AGENT"
    SYSTEM = "SYSTEM"


class DocumentStatus(StrEnum):
    """知识文档索引状态。"""

    PENDING = "PENDING"
    INDEXING = "INDEXING"
    READY = "READY"
    FAILED = "FAILED"


class AuditAction(StrEnum):
    """审计动作类型。"""

    TICKET_CREATED = "TICKET_CREATED"
    COMMENT_ADDED = "COMMENT_ADDED"
    STATUS_CHANGED = "STATUS_CHANGED"
    USER_LOGIN = "USER_LOGIN"
    USER_LOGIN_FAILED = "USER_LOGIN_FAILED"
    USER_LOGOUT = "USER_LOGOUT"
    USER_CREATED = "USER_CREATED"
    USER_UPDATED = "USER_UPDATED"
    PASSWORD_CHANGED = "PASSWORD_CHANGED"
    KNOWLEDGE_DOCUMENT_UPLOADED = "KNOWLEDGE_DOCUMENT_UPLOADED"
    KNOWLEDGE_DOCUMENT_DELETED = "KNOWLEDGE_DOCUMENT_DELETED"
    KNOWLEDGE_DOCUMENT_REINDEXED = "KNOWLEDGE_DOCUMENT_REINDEXED"
    AGENT_CHAT = "AGENT_CHAT"
    AGENT_ACTION_CONFIRMED = "AGENT_ACTION_CONFIRMED"
    AGENT_ACTION_CANCELLED = "AGENT_ACTION_CANCELLED"


class AgentSessionStatus(StrEnum):
    """Agent 会话状态。"""

    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"


class AgentMessageRole(StrEnum):
    """对话消息角色。"""

    USER = "USER"
    ASSISTANT = "ASSISTANT"
    TOOL = "TOOL"
    SYSTEM = "SYSTEM"


class AgentMessageKind(StrEnum):
    """对话消息类型，用于区分正常文本、工具结果与错误。"""

    TEXT = "TEXT"
    TOOL_RESULT = "TOOL_RESULT"
    CONFIRMATION_REQUEST = "CONFIRMATION_REQUEST"
    ERROR = "ERROR"


class AgentToolCallStatus(StrEnum):
    """工具调用审计状态。"""

    REQUESTED = "REQUESTED"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class PendingActionStatus(StrEnum):
    """待确认写操作状态。"""

    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    EXECUTED = "EXECUTED"
    FAILED = "FAILED"


# 合法状态流转表：当前状态 -> 允许迁移到的状态集合
ALLOWED_TRANSITIONS: dict[TicketStatus, frozenset[TicketStatus]] = {
    TicketStatus.NEW: frozenset({TicketStatus.IN_PROGRESS, TicketStatus.CANCELLED}),
    TicketStatus.IN_PROGRESS: frozenset(
        {TicketStatus.WAITING_USER, TicketStatus.RESOLVED, TicketStatus.CANCELLED}
    ),
    TicketStatus.WAITING_USER: frozenset({TicketStatus.IN_PROGRESS, TicketStatus.CANCELLED}),
    TicketStatus.RESOLVED: frozenset({TicketStatus.CLOSED, TicketStatus.IN_PROGRESS}),
    TicketStatus.CLOSED: frozenset(),
    TicketStatus.CANCELLED: frozenset(),
}

TERMINAL_STATUSES: frozenset[TicketStatus] = frozenset(
    {TicketStatus.CLOSED, TicketStatus.CANCELLED}
)


def allowed_targets(current: TicketStatus) -> frozenset[TicketStatus]:
    """返回某状态允许迁移到的目标状态集合。"""
    return ALLOWED_TRANSITIONS.get(current, frozenset())
