"""ORM 模型通用时间字段。"""

from datetime import datetime

from sqlalchemy import DateTime
from sqlalchemy.orm import Mapped, mapped_column

from enterprise_knowledge_agent.core.time import utcnow


class CreatedAtMixin:
    """仅包含创建时间的模型混入。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class TimestampMixin(CreatedAtMixin):
    """包含创建时间与更新时间的模型混入。"""

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
