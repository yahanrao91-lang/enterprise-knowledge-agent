"""Agent 对话消息模型。"""

from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from enterprise_knowledge_agent.db.base import Base
from enterprise_knowledge_agent.models.enums import (
    AgentMessageKind,
    AgentMessageRole,
    enum_column,
)
from enterprise_knowledge_agent.models.mixins import CreatedAtMixin

if TYPE_CHECKING:
    from enterprise_knowledge_agent.models.agent_session import AgentSession


class AgentMessage(CreatedAtMixin, Base):
    """持久化的用户/助手/工具消息。

    工具结果只保存受控的 JSON 摘要，不保存密钥、完整思考过程或服务端堆栈。
    """

    __tablename__ = "agent_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("agent_sessions.id", ondelete="CASCADE"), index=True, nullable=False
    )
    role: Mapped[AgentMessageRole] = mapped_column(
        enum_column(AgentMessageRole, name="agent_message_role", length=16), nullable=False
    )
    kind: Mapped[AgentMessageKind] = mapped_column(
        enum_column(AgentMessageKind, name="agent_message_kind"), nullable=False
    )
    content: Mapped[str | None] = mapped_column(Text, nullable=True)

    session: Mapped["AgentSession"] = relationship(back_populates="messages")
