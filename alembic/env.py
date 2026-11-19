"""Alembic 运行环境。

数据库 URL 始终来自应用配置（.env / 默认 data/app.db），
避免命令行与 uvicorn 使用不同数据库。
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

import enterprise_knowledge_agent.models  # noqa: F401 - 注册全部 ORM 表
from enterprise_knowledge_agent.core.config import get_settings
from enterprise_knowledge_agent.db.base import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

settings = get_settings()
# 程序化调用可通过 config.attributes 传入数据库 URL；CLI 则使用应用配置
database_url = config.attributes.get("database_url") or settings.database_url
# ConfigParser 会把 % 当作插值语法，数据库路径通常不含 %，仍做转义兜底
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            render_as_batch=database_url.startswith("sqlite"),
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
