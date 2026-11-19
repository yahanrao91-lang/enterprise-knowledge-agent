"""安全执行 Alembic 数据库迁移。

用法：
    python scripts/migrate_db.py

对第一阶段遗留数据库，会先校验三张表与列，再 stamp 0001 并升级。
不会删除已有表或数据。
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sqlalchemy import inspect, text  # noqa: E402

from enterprise_knowledge_agent.core.config import get_settings  # noqa: E402
from enterprise_knowledge_agent.core.logging import configure_logging  # noqa: E402
from enterprise_knowledge_agent.db.migrations import upgrade_database  # noqa: E402
from enterprise_knowledge_agent.db.session import build_engine  # noqa: E402

COUNTED_TABLES = ("tickets", "ticket_comments", "audit_events")


def main() -> int:
    configure_logging()
    settings = get_settings()
    upgrade_database()

    engine = build_engine(settings.database_url)
    try:
        tables = sorted(inspect(engine).get_table_names())
        print("数据库：", settings.database_url)
        print("表：", ", ".join(tables))
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one_or_none()
            print("alembic_version：", version)
            for table in COUNTED_TABLES:
                if table in tables:
                    count = connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
                    print(f"{table}: {count}")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
