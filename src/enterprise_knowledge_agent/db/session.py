"""数据库引擎、会话与初始化。"""

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from enterprise_knowledge_agent.core.config import DATA_DIR, get_settings
from enterprise_knowledge_agent.db.base import Base

_settings = get_settings()


def build_engine(database_url: str) -> Engine:
    """根据数据库 URL 创建引擎。

    SQLite 需要关闭线程检查（FastAPI 在线程池中执行同步路由），
    并为每个连接开启外键约束（SQLite 默认关闭）。
    """
    connect_args: dict[str, object] = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False

    engine = create_engine(database_url, connect_args=connect_args)

    if database_url.startswith("sqlite"):
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)

    return engine


def _enable_sqlite_foreign_keys(dbapi_connection: object, _connection_record: object) -> None:
    cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """创建会话工厂。

    expire_on_commit=False：提交后仍可安全读取 ORM 对象字段，
    避免路由层序列化响应时触发额外查询或 DetachedInstanceError。
    """
    return sessionmaker(bind=engine, class_=Session, autoflush=False, expire_on_commit=False)


def _ensure_sqlite_directory(database_url: str) -> None:
    """确保 SQLite 文件的父目录存在。"""
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        return
    raw_path = database_url[len(prefix) :]
    if raw_path in ("", ":memory:") or raw_path.startswith("file:"):
        return
    Path(raw_path).parent.mkdir(parents=True, exist_ok=True)


def init_db(engine: Engine | None = None) -> None:
    """创建所有数据表（幂等）。应用启动和演示脚本都会调用。"""
    target_engine = engine or _engine
    if engine is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        _ensure_sqlite_directory(_settings.database_url)

    # 导入模型包，确保所有表已注册到 Base.metadata
    import enterprise_knowledge_agent.models  # noqa: F401

    Base.metadata.create_all(bind=target_engine)


def get_db() -> Generator[Session]:
    """FastAPI 依赖：每个请求一个会话，请求结束后关闭。"""
    session = _session_factory()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def transaction(session: Session) -> Generator[Session]:
    """最小事务边界：正常结束提交，任何异常回滚并继续抛出。

    业务层负责把数据库异常翻译为领域异常，这里只保证一致性。
    """
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise


_engine = build_engine(_settings.database_url)
_session_factory = create_session_factory(_engine)

# 供脚本直接复用的默认会话工厂
SessionLocal = _session_factory
