"""本地用户与角色。"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from enterprise_knowledge_agent.db.base import Base
from enterprise_knowledge_agent.models.enums import UserRole, enum_column
from enterprise_knowledge_agent.models.mixins import TimestampMixin


class User(TimestampMixin, Base):
    """本地账号。

    password_hash 只保存 Argon2id 哈希；token_version 用于退出登录和
    修改密码后使旧 JWT 立即失效。
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    department: Mapped[str] = mapped_column(String(100), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        enum_column(UserRole, name="user_role"), nullable=False, default=UserRole.EMPLOYEE
    )
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    token_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
