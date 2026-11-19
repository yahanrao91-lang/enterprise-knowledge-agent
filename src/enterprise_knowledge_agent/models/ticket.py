"""工单主表模型。"""

from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from enterprise_knowledge_agent.db.base import Base
from enterprise_knowledge_agent.models.enums import TicketPriority, TicketStatus, enum_column
from enterprise_knowledge_agent.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from enterprise_knowledge_agent.models.audit_event import AuditEvent
    from enterprise_knowledge_agent.models.ticket_comment import TicketComment


class Ticket(TimestampMixin, Base):
    """IT 服务工单。

    工单编号（ticket_no）全局唯一，格式 TK-YYYYMMDD-NNNN。
    """

    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_no: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)

    requester_name: Mapped[str] = mapped_column(String(100), nullable=False)
    requester_department: Mapped[str] = mapped_column(String(100), nullable=False)

    category: Mapped[str] = mapped_column(String(50), index=True, nullable=False, default="OTHER")
    priority: Mapped[TicketPriority] = mapped_column(
        enum_column(TicketPriority, name="ticket_priority"),
        default=TicketPriority.NORMAL,
        index=True,
        nullable=False,
    )
    status: Mapped[TicketStatus] = mapped_column(
        enum_column(TicketStatus, name="ticket_status"),
        default=TicketStatus.NEW,
        index=True,
        nullable=False,
    )
    assigned_to: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # 历史工单保持 NULL；不伪造归属
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )

    comments: Mapped[list["TicketComment"]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="TicketComment.created_at",
    )
    audit_events: Mapped[list["AuditEvent"]] = relationship(
        back_populates="ticket",
        passive_deletes=True,
    )

    def __repr__(self) -> str:  # pragma: no cover - 仅调试用
        return (
            f"<Ticket {self.ticket_no} status={self.status.value} priority={self.priority.value}>"
        )
