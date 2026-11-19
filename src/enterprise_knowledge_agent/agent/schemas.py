"""Agent HTTP 请求与响应模型。"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

AgentRunStatus = Literal["completed", "awaiting_confirmation", "needs_information", "failed"]


class AgentChatRequest(BaseModel):
    """一次用户输入。session_id 为空时创建新会话。

    请求人姓名、部门不来自请求体，而是由认证后的 FastAPI 依赖注入，
    避免客户端或模型伪造身份。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    session_id: str | None = Field(
        default=None,
        pattern=r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$",
        description="已有会话 ID；省略则新建会话",
    )
    message: str = Field(min_length=1, max_length=4000, description="用户问题或指令")


class AgentSourceRead(BaseModel):
    """服务端实际检索到的来源，不接受模型自造引用。"""

    document_id: int
    document_code: str
    document_title: str
    filename: str
    chunk_uid: str
    chunk_index: int
    page_number: int | None = None
    citation: str
    content: str


class PendingActionRead(BaseModel):
    action_id: str
    tool_name: str
    status: str
    preview: dict[str, Any]
    expires_at: str
    created_at: str


class ToolEventRead(BaseModel):
    tool_call_id: str
    tool_name: str
    status: str
    error_code: str | None = None
    error_message: str | None = None
    pending_action_id: str | None = None


class AgentChatResponse(BaseModel):
    session_id: str
    reply: str
    status: AgentRunStatus
    sources: list[AgentSourceRead] = Field(default_factory=list)
    pending_action: PendingActionRead | None = None
    tool_events: list[ToolEventRead] = Field(default_factory=list)


class AgentConfirmResponse(BaseModel):
    session_id: str
    action_id: str
    status: str
    reply: str
    result: dict[str, Any] | None = None
    sources: list[AgentSourceRead] = Field(default_factory=list)
    pending_action: PendingActionRead | None = None
    tool_events: list[ToolEventRead] = Field(default_factory=list)


class AgentCancelResponse(BaseModel):
    session_id: str
    action_id: str
    status: str
    reply: str


class AgentSessionRead(BaseModel):
    session_id: str
    status: str
    requester_name: str | None = None
    requester_department: str | None = None
    created_at: str
    updated_at: str
    message_count: int
    tool_call_count: int
    pending_action: PendingActionRead | None = None


class AgentSessionSummary(BaseModel):
    session_id: str
    status: str
    title: str
    created_at: str
    updated_at: str
    message_count: int
    has_pending_action: bool


class AgentSessionList(BaseModel):
    total: int
    items: list[AgentSessionSummary]


class AgentMessageRead(BaseModel):
    id: int
    role: str
    kind: str
    content: str | None = None
    created_at: str


class AgentToolCallRead(BaseModel):
    id: int
    round_index: int
    tool_call_id: str
    tool_name: str
    arguments: Any
    is_write: bool
    status: str
    result: Any | None = None
    error_code: str | None = None
    error_message: str | None = None
    pending_action_id: str | None = None
    created_at: str


class AgentMessagesRead(BaseModel):
    session_id: str
    messages: list[AgentMessageRead]
    tool_calls: list[AgentToolCallRead]


class AgentStatusRead(BaseModel):
    """只暴露非敏感运行状态。"""

    enabled: bool
    provider_configured: bool
    provider_name: str
    model_name: str
    max_tool_rounds: int
