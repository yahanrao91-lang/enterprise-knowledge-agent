"""Agent 工具调用审计模型。"""

from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from enterprise_knowledge_agent.db.base import Base
from enterprise_knowledge_agent.models.enums import AgentToolCallStatus, enum_column
from enterprise_knowledge_agent.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from enterprise_knowledge_agent.models.agent_session import AgentSession


class AgentToolCall(TimestampMixin, Base):
    """记录每一次模型工具请求、参数、执行结果或拒绝原因。"""

    __tablename__ = "agent_tool_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("agent_sessions.id", ondelete="CASCADE"), index=True, nullable=False
    )
    round_index: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    llm_tool_call_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    arguments_json: Mapped[str] = mapped_column(Text, nullable=False)
    is_write: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[AgentToolCallStatus] = mapped_column(
        enum_column(AgentToolCallStatus, name="agent_tool_call_status"), nullable=False
    )
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    pending_action_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)

    session: Mapped["AgentSession"] = relationship(back_populates="tool_calls")
