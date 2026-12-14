from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, List, Optional


class CallbackLogHandler(logging.Handler):
    """Forwards log records to UI or event bus listeners safely."""

    def __init__(self) -> None:
        super().__init__()
        self._callbacks: List[Callable[[str, str], None]] = []

    def add_callback(self, cb: Callable[[str, str], None]) -> None:
        if cb not in self._callbacks:
            self._callbacks.append(cb)

    def remove_callback(self, cb: Callable[[str, str], None]) -> None:
        if cb in self._callbacks:
            self._callbacks.remove(cb)

    def emit(self, record: logging.LogRecord) -> None:
        msg = self.format(record)
        for cb in list(self._callbacks):
            try:
                cb(record.levelname, msg)
            except Exception:
                pass


_CALLBACK_HANDLER = CallbackLogHandler()


def get_callback_handler() -> CallbackLogHandler:
    return _CALLBACK_HANDLER


def configure_logging(log_dir: Path, level: int = logging.INFO) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "bacterial_genome_explorer.log"

    root_logger = logging.getLogger("bge")
    root_logger.setLevel(level)

    if not root_logger.handlers:
        fmt = logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        file_handler = RotatingFileHandler(
            log_file, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)

        console_handler = logging.StreamHandler()
        console_handler.setFormatter(fmt)

        _CALLBACK_HANDLER.setFormatter(fmt)

        root_logger.addHandler(file_handler)
        root_logger.addHandler(console_handler)
        root_logger.addHandler(_CALLBACK_HANDLER)

    return root_logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"bge.{name}")
