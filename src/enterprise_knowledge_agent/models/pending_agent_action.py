"""待确认写操作模型。

写操作必须先落库为 PENDING，再通过独立 HTTP 接口确认后执行一次。
payload_hash 用于确认时校验参数不可被篡改。
"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from enterprise_knowledge_agent.db.base import Base
from enterprise_knowledge_agent.models.enums import PendingActionStatus, enum_column
from enterprise_knowledge_agent.models.mixins import CreatedAtMixin


class PendingAgentAction(CreatedAtMixin, Base):
    """一条待人工确认的 Agent 写操作。"""

    __tablename__ = "pending_agent_actions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("agent_sessions.id", ondelete="CASCADE"), index=True, nullable=False
    )
    tool_call_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    action_payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    preview_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[PendingActionStatus] = mapped_column(
        enum_column(PendingActionStatus, name="pending_action_status"),
        default=PendingActionStatus.PENDING,
        index=True,
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
