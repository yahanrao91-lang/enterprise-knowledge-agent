"""Agent 会话模型。

会话只保存定位信息与请求人上下文，不保存 API Key、reasoning_content
或任何模型内部推理内容。
"""

from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from enterprise_knowledge_agent.db.base import Base
from enterprise_knowledge_agent.models.enums import AgentSessionStatus, enum_column
from enterprise_knowledge_agent.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from enterprise_knowledge_agent.models.agent_message import AgentMessage
    from enterprise_knowledge_agent.models.agent_tool_call import AgentToolCall


class AgentSession(TimestampMixin, Base):
    """一次可多轮延续的 Agent 对话。"""

    __tablename__ = "agent_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[AgentSessionStatus] = mapped_column(
        enum_column(AgentSessionStatus, name="agent_session_status"),
        default=AgentSessionStatus.ACTIVE,
        nullable=False,
    )
    requester_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    requester_department: Mapped[str | None] = mapped_column(String(100), nullable=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )

    messages: Mapped[list["AgentMessage"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="AgentMessage.id",
    )
    tool_calls: Mapped[list["AgentToolCall"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="AgentToolCall.id",
    )
