"""Alembic 迁移的安全启动封装。

对第一阶段遗留数据库：仅当三张基线表与列都匹配时才 stamp 0001，
随后升级到最新版本；绝不删除或重建已有表。
"""

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect

from enterprise_knowledge_agent.core.config import PROJECT_ROOT, get_settings
from enterprise_knowledge_agent.db.session import build_engine

logger = logging.getLogger(__name__)

BASELINE_REVISION = "0001"
BASELINE_TABLES = {
    "tickets": {
        "id",
        "ticket_no",
        "title",
        "description",
        "requester_name",
        "requester_department",
        "category",
        "priority",
        "status",
        "assigned_to",
        "created_at",
        "updated_at",
    },
    "ticket_comments": {
        "id",
        "ticket_id",
        "author_type",
        "author_name",
        "content",
        "created_at",
    },
    "audit_events": {
        "id",
        "ticket_id",
        "action",
        "actor_type",
        "actor_name",
        "details_json",
        "created_at",
    },
}


def build_alembic_config(database_url: str) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    config.attributes["database_url"] = database_url
    return config


def _ensure_sqlite_directory(database_url: str) -> None:
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        return
    raw_path = database_url[len(prefix) :]
    if not raw_path or raw_path == ":memory:" or raw_path.startswith("file:"):
        return
    Path(raw_path).parent.mkdir(parents=True, exist_ok=True)


def _verify_baseline_schema(engine: Engine, table_names: set[str]) -> None:
    unexpected = table_names - set(BASELINE_TABLES)
    if unexpected:
        raise RuntimeError(
            "数据库包含未知表，拒绝自动 stamp 基线："
            f"{', '.join(sorted(unexpected))}。请先人工确认迁移状态。"
        )
    missing_tables = set(BASELINE_TABLES) - table_names
    if missing_tables:
        raise RuntimeError(
            f"数据库缺少第一阶段表：{', '.join(sorted(missing_tables))}；拒绝 stamp 基线。"
        )
    inspector = inspect(engine)
    for table_name, expected_columns in BASELINE_TABLES.items():
        actual = {column["name"] for column in inspector.get_columns(table_name)}
        missing = expected_columns - actual
        if missing:
            raise RuntimeError(
                f"表 {table_name} 缺少列 {', '.join(sorted(missing))}；拒绝 stamp 基线。"
            )


def upgrade_database(database_url: str | None = None) -> None:
    """把数据库升级到最新版本；必要时先安全 stamp 第一阶段基线。"""
    settings = get_settings()
    url = database_url or settings.database_url
    _ensure_sqlite_directory(url)

    engine = build_engine(url)
    try:
        table_names = set(inspect(engine).get_table_names())
        if "alembic_version" not in table_names and table_names:
            _verify_baseline_schema(engine, table_names)
            config = build_alembic_config(url)
            logger.info("检测到第一阶段数据库，验证通过后 stamp %s", BASELINE_REVISION)
            command.stamp(config, BASELINE_REVISION)
        config = build_alembic_config(url)
        command.upgrade(config, "head")
        logger.info("数据库迁移完成 url=%s", url)
    finally:
        engine.dispose()


def database_tables(database_url: str | None = None) -> list[str]:
    """返回当前数据库表名（调试与验证用）。"""
    url = database_url or get_settings().database_url
    engine = build_engine(url)
    try:
        return sorted(inspect(engine).get_table_names())
    finally:
        engine.dispose()
