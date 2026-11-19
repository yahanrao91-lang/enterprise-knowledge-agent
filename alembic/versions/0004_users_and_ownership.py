"""第四阶段：本地用户、角色与业务归属。

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-19

数据安全说明：
- 只新增表与可空列，不重写、不删除任何既有业务数据；
- tickets.created_by_user_id、agent_sessions.user_id、audit_events.actor_user_id
  对历史行保持 NULL，不伪造归属；
- 使用 SQLite 支持的 ADD COLUMN ... REFERENCES 语法追加外键，避免重建表，
  从而不会触发级联删除或丢失历史行。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_USER_ROLE = sa.Enum(
    "EMPLOYEE",
    "IT_SUPPORT",
    "ADMIN",
    name="user_role",
    native_enum=False,
    length=32,
)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=32), nullable=False),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("department", sa.String(length=100), nullable=False),
        sa.Column("role", _USER_ROLE, nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("token_version", sa.Integer(), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)

    # Alembic 不支持在 SQLite 上通过 add_column 追加外键约束，
    # 而 batch 重建表会在 foreign_keys=ON 时触发级联删除风险。
    # 直接使用 SQLite 原生 ALTER TABLE ADD COLUMN ... REFERENCES：
    # 保留既有行、不重建表，新行仍受外键约束。
    op.execute(
        "ALTER TABLE tickets ADD COLUMN created_by_user_id INTEGER "
        "REFERENCES users(id) ON DELETE SET NULL"
    )
    op.create_index("ix_tickets_created_by_user_id", "tickets", ["created_by_user_id"])

    op.execute(
        "ALTER TABLE agent_sessions ADD COLUMN user_id INTEGER "
        "REFERENCES users(id) ON DELETE SET NULL"
    )
    op.create_index("ix_agent_sessions_user_id", "agent_sessions", ["user_id"])

    op.execute(
        "ALTER TABLE audit_events ADD COLUMN actor_user_id INTEGER "
        "REFERENCES users(id) ON DELETE SET NULL"
    )
    op.create_index("ix_audit_events_actor_user_id", "audit_events", ["actor_user_id"])


def downgrade() -> None:
    op.drop_index("ix_audit_events_actor_user_id", table_name="audit_events")
    op.drop_column("audit_events", "actor_user_id")

    op.drop_index("ix_agent_sessions_user_id", table_name="agent_sessions")
    op.drop_column("agent_sessions", "user_id")

    op.drop_index("ix_tickets_created_by_user_id", table_name="tickets")
    op.drop_column("tickets", "created_by_user_id")

    op.drop_index("ix_users_username", table_name="users")
    op.drop_table("users")
