"""审计日志模型。

审计日志与业务操作在同一事务中写入，保证「操作成功 ⇔ 审计存在」。
"""

from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from enterprise_knowledge_agent.db.base import Base
from enterprise_knowledge_agent.models.enums import ActorType, AuditAction, enum_column
from enterprise_knowledge_agent.models.mixins import CreatedAtMixin

if TYPE_CHECKING:
    from enterprise_knowledge_agent.models.ticket import Ticket


class AuditEvent(CreatedAtMixin, Base):
    """不可变审计事件。ticket_id 可为空（例如未来的系统级事件）。"""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int | None] = mapped_column(
        ForeignKey("tickets.id", ondelete="SET NULL"), index=True, nullable=True
    )
    action: Mapped[AuditAction] = mapped_column(
        enum_column(AuditAction, name="audit_action"), index=True, nullable=False
    )
    actor_type: Mapped[ActorType] = mapped_column(
        enum_column(ActorType, name="actor_type"), nullable=False
    )
    actor_name: Mapped[str] = mapped_column(String(100), nullable=False)
    # 历史审计保持 NULL；新审计尽量记录可核验的用户 ID
    actor_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    ticket: Mapped["Ticket | None"] = relationship(back_populates="audit_events")
