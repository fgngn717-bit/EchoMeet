"""统一日志：滚动文件 + 控制台 + 可挂接 UI 的回调 Handler。

日志文件 UTF-8，位于 ``<project_root>/logs/echomeet.log``。
禁止在日志中输出密码、凭证或原始人声数据（需求 8）。
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable

from .settings import Settings

LOGGER_NAME = "echomeet"
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class CallbackHandler(logging.Handler):
    """把日志记录转发给回调（供 UI 日志面板使用，不依赖 Qt）。"""

    def __init__(self, callback: Callable[[str], None]) -> None:
        super().__init__()
        self._callback = callback

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._callback(self.format(record))
        except Exception:  # UI 回调失败不应影响主流程
            self.handleError(record)


def setup_logging(settings: Settings) -> logging.Logger:
    """初始化并返回项目根 logger。重复调用不会叠加 Handler。"""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(settings.logging.level)
    logger.propagate = False

    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter(_FORMAT)

    log_dir: Path = settings.log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        log_dir / "echomeet.log",
        maxBytes=1_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    return logger