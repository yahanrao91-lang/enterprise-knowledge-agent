"""六个工具的严格参数模型。

所有模型都使用 extra="forbid"，未知字段、类型错误、越界值都会在写库前失败。
"""

from pydantic import BaseModel, ConfigDict, Field

from enterprise_knowledge_agent.models.enums import TicketPriority, TicketStatus

TICKET_NO_PATTERN = r"^[A-Z][A-Z0-9-]{2,31}$"


class _StrictToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SearchKnowledgeArgs(_StrictToolArgs):
    query: str = Field(min_length=2, max_length=1000)
    top_k: int = Field(default=3, ge=1, le=5)
    category: str | None = Field(default=None, min_length=1, max_length=50)


class GetTicketArgs(_StrictToolArgs):
    ticket_no: str = Field(min_length=3, max_length=32, pattern=TICKET_NO_PATTERN)


class ListTicketsArgs(_StrictToolArgs):
    status: TicketStatus | None = None
    priority: TicketPriority | None = None
    category: str | None = Field(default=None, min_length=1, max_length=50)
    limit: int = Field(default=5, ge=1, le=20)


class CreateTicketArgs(_StrictToolArgs):
    """请求人姓名、部门由服务端按当前登录身份注入，模型不能指定。"""

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=5000)
    category: str = Field(default="OTHER", min_length=1, max_length=50)
    priority: TicketPriority = TicketPriority.NORMAL


class AddTicketCommentArgs(_StrictToolArgs):
    """评论作者由服务端按当前登录身份注入，模型不能指定。"""

    ticket_no: str = Field(min_length=3, max_length=32, pattern=TICKET_NO_PATTERN)
    content: str = Field(min_length=1, max_length=2000)


class TransitionTicketArgs(_StrictToolArgs):
    ticket_no: str = Field(min_length=3, max_length=32, pattern=TICKET_NO_PATTERN)
    to_status: TicketStatus
    comment: str | None = Field(default=None, max_length=500)
