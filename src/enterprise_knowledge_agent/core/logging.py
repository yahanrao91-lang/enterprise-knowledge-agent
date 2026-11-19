"""日志配置。

控制台输出 + 可选滚动文件日志。重复调用不会重复添加 handler，
测试中导入应用也不会产生重复日志。
"""

import logging
from logging.handlers import RotatingFileHandler

from enterprise_knowledge_agent.core.config import LOGS_DIR, get_settings

_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_configured = False


def configure_logging(level: str | None = None) -> None:
    """初始化根 logger。可重复调用，仅首次生效（可调整级别）。"""
    global _configured

    settings = get_settings()
    log_level_name = (level or settings.log_level).upper()
    log_level = logging.getLevelNamesMapping().get(log_level_name, logging.INFO)

    root = logging.getLogger()

    if _configured:
        root.setLevel(log_level)
        return

    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FORMAT)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    root.addHandler(console_handler)

    if settings.log_to_file:
        try:
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                LOGS_DIR / "app.log",
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            root.addHandler(file_handler)
        except OSError:  # 文件系统不可写时降级为仅控制台日志
            root.warning("无法创建日志文件，仅输出到控制台", exc_info=True)

    root.setLevel(log_level)
    _configured = True
