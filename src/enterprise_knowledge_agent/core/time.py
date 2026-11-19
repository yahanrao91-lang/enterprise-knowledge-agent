"""时间工具。

数据库统一存储 UTC 时间。SQLite 的 DATETIME 不保存时区信息，
因此这里使用「无时区的 UTC 时间」，避免跨平台序列化差异。
"""

from datetime import UTC, datetime


def utcnow() -> datetime:
    """返回当前 UTC 时间（naive datetime，表示 UTC）。"""
    return datetime.now(UTC).replace(tzinfo=None)
