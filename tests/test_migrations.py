"""Alembic 基线 stamp、升级与空库建表测试。"""

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import inspect, text

import enterprise_knowledge_agent.models  # noqa: F401
from enterprise_knowledge_agent.db.base import Base
from enterprise_knowledge_agent.db.migrations import (
    database_tables,
    upgrade_database,
)
from enterprise_knowledge_agent.db.session import build_engine


def _url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


LEGACY_SCHEMA = """
CREATE TABLE tickets (
    id INTEGER PRIMARY KEY,
    ticket_no VARCHAR(32) NOT NULL UNIQUE,
    title VARCHAR(200) NOT NULL,
    description TEXT NOT NULL,
    requester_name VARCHAR(100) NOT NULL,
    requester_department VARCHAR(100) NOT NULL,
    category VARCHAR(50) NOT NULL,
    priority VARCHAR(16) NOT NULL,
    status VARCHAR(16) NOT NULL,
    assigned_to VARCHAR(100),
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL
);
CREATE TABLE ticket_comments (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL,
    author_type VARCHAR(16) NOT NULL,
    author_name VARCHAR(100) NOT NULL,
    content TEXT NOT NULL,
    created_at DATETIME NOT NULL
);
CREATE TABLE audit_events (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER,
    action VARCHAR(64) NOT NULL,
    actor_type VARCHAR(16) NOT NULL,
    actor_name VARCHAR(100) NOT NULL,
    details_json TEXT NOT NULL,
    created_at DATETIME NOT NULL
);
INSERT INTO tickets (
    ticket_no, title, description, requester_name, requester_department,
    category, priority, status, assigned_to, created_at, updated_at
) VALUES (
    'LEGACY-0001', '历史工单', '迁移前数据', '测试员工', '测试部',
    'VPN', 'NORMAL', 'NEW', NULL,
    '2026-01-01 00:00:00', '2026-01-01 00:00:00'
);
"""


def _create_legacy_database(path: Path) -> str:
    """构造迁移前（0001 基线）的真实旧结构，不能使用当前 ORM 元数据。"""
    connection = sqlite3.connect(path)
    try:
        connection.executescript(LEGACY_SCHEMA)
        connection.commit()
    finally:
        connection.close()
    return _url(path)


def _counts(path: Path) -> dict[str, int]:
    connection = sqlite3.connect(path)
    try:
        return {
            table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("tickets", "ticket_comments", "audit_events")
        }
    finally:
        connection.close()


def test_upgrade_fresh_database(tmp_path: Path) -> None:
    path = tmp_path / "fresh.db"
    url = _url(path)

    upgrade_database(url)

    assert database_tables(url) == [
        "agent_messages",
        "agent_sessions",
        "agent_tool_calls",
        "alembic_version",
        "audit_events",
        "document_chunks",
        "documents",
        "pending_agent_actions",
        "ticket_comments",
        "tickets",
        "users",
    ]
    assert _counts(path) == {"tickets": 0, "ticket_comments": 0, "audit_events": 0}
    connection = sqlite3.connect(path)
    try:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        assert version == ("0004",)
    finally:
        connection.close()


def test_legacy_database_is_stamped_and_preserved(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    url = _create_legacy_database(path)

    upgrade_database(url)

    assert _counts(path)["tickets"] == 1
    assert "documents" in database_tables(url)
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == ("0004",)
    finally:
        connection.close()


def test_upgrade_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "idempotent.db"
    url = _url(path)

    upgrade_database(url)
    upgrade_database(url)

    assert "alembic_version" in database_tables(url)


def test_unknown_table_refuses_stamp(tmp_path: Path) -> None:
    path = tmp_path / "unknown.db"
    engine = build_engine(_url(path))
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE unknown_table (id INTEGER PRIMARY KEY)"))
    engine.dispose()

    with pytest.raises(RuntimeError, match="未知表"):
        upgrade_database(_url(path))


def test_incomplete_baseline_refuses_stamp(tmp_path: Path) -> None:
    path = tmp_path / "partial.db"
    engine = build_engine(_url(path))
    Base.metadata.tables["tickets"].create(engine)
    engine.dispose()

    with pytest.raises(RuntimeError, match="缺少第一阶段表"):
        upgrade_database(_url(path))


def test_missing_column_refuses_stamp(tmp_path: Path) -> None:
    path = tmp_path / "columns.db"
    engine = build_engine(_url(path))
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE tickets (id INTEGER PRIMARY KEY, ticket_no VARCHAR(32) NOT NULL)")
        )
        for table_name in ("ticket_comments", "audit_events"):
            Base.metadata.tables[table_name].create(engine)
    engine.dispose()

    with pytest.raises(RuntimeError, match="缺少列"):
        upgrade_database(_url(path))


def test_database_tables_inspection(tmp_path: Path) -> None:
    path = tmp_path / "inspect.db"
    url = _url(path)
    upgrade_database(url)

    engine = build_engine(url)
    try:
        assert "documents" in inspect(engine).get_table_names()
    finally:
        engine.dispose()
