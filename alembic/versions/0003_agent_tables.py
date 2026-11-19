"""第三阶段：Agent 会话、消息、工具审计与待确认写操作。

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SESSION_STATUS = sa.Enum(
    "ACTIVE",
    "CLOSED",
    name="agent_session_status",
    native_enum=False,
    length=32,
)
_MESSAGE_ROLE = sa.Enum(
    "USER",
    "ASSISTANT",
    "TOOL",
    "SYSTEM",
    name="agent_message_role",
    native_enum=False,
    length=16,
)
_MESSAGE_KIND = sa.Enum(
    "TEXT",
    "TOOL_RESULT",
    "CONFIRMATION_REQUEST",
    "ERROR",
    name="agent_message_kind",
    native_enum=False,
    length=32,
)
_TOOL_CALL_STATUS = sa.Enum(
    "REQUESTED",
    "AWAITING_CONFIRMATION",
    "COMPLETED",
    "FAILED",
    "REJECTED",
    "CANCELLED",
    name="agent_tool_call_status",
    native_enum=False,
    length=32,
)
_PENDING_STATUS = sa.Enum(
    "PENDING",
    "CONFIRMED",
    "CANCELLED",
    "EXPIRED",
    "EXECUTED",
    "FAILED",
    name="pending_action_status",
    native_enum=False,
    length=32,
)


def upgrade() -> None:
    op.create_table(
        "agent_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("status", _SESSION_STATUS, nullable=False),
        sa.Column("requester_name", sa.String(length=100), nullable=True),
        sa.Column("requester_department", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_agent_sessions"),
    )

    op.create_table(
        "agent_messages",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("role", _MESSAGE_ROLE, nullable=False),
        sa.Column("kind", _MESSAGE_KIND, nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["agent_sessions.id"],
            name="fk_agent_messages_session_id_agent_sessions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_agent_messages"),
    )
    op.create_index("ix_agent_messages_session_id", "agent_messages", ["session_id"])

    op.create_table(
        "agent_tool_calls",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("round_index", sa.Integer(), nullable=False),
        sa.Column("llm_tool_call_id", sa.String(length=128), nullable=False),
        sa.Column("tool_name", sa.String(length=64), nullable=False),
        sa.Column("arguments_json", sa.Text(), nullable=False),
        sa.Column("is_write", sa.Boolean(), nullable=False),
        sa.Column("status", _TOOL_CALL_STATUS, nullable=False),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("pending_action_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["agent_sessions.id"],
            name="fk_agent_tool_calls_session_id_agent_sessions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_agent_tool_calls"),
    )
    op.create_index("ix_agent_tool_calls_session_id", "agent_tool_calls", ["session_id"])
    op.create_index(
        "ix_agent_tool_calls_llm_tool_call_id", "agent_tool_calls", ["llm_tool_call_id"]
    )
    op.create_index(
        "ix_agent_tool_calls_pending_action_id", "agent_tool_calls", ["pending_action_id"]
    )

    op.create_table(
        "pending_agent_actions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("tool_call_id", sa.String(length=128), nullable=False),
        sa.Column("tool_name", sa.String(length=64), nullable=False),
        sa.Column("action_payload_json", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("preview_json", sa.Text(), nullable=False),
        sa.Column("status", _PENDING_STATUS, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["agent_sessions.id"],
            name="fk_pending_agent_actions_session_id_agent_sessions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_pending_agent_actions"),
    )
    op.create_index("ix_pending_agent_actions_session_id", "pending_agent_actions", ["session_id"])
    op.create_index(
        "ix_pending_agent_actions_tool_call_id", "pending_agent_actions", ["tool_call_id"]
    )
    op.create_index("ix_pending_agent_actions_status", "pending_agent_actions", ["status"])


def downgrade() -> None:
    op.drop_index("ix_pending_agent_actions_status", table_name="pending_agent_actions")
    op.drop_index("ix_pending_agent_actions_tool_call_id", table_name="pending_agent_actions")
    op.drop_index("ix_pending_agent_actions_session_id", table_name="pending_agent_actions")
    op.drop_table("pending_agent_actions")

    op.drop_index("ix_agent_tool_calls_pending_action_id", table_name="agent_tool_calls")
    op.drop_index("ix_agent_tool_calls_llm_tool_call_id", table_name="agent_tool_calls")
    op.drop_index("ix_agent_tool_calls_session_id", table_name="agent_tool_calls")
    op.drop_table("agent_tool_calls")

    op.drop_index("ix_agent_messages_session_id", table_name="agent_messages")
    op.drop_table("agent_messages")
    op.drop_table("agent_sessions")
