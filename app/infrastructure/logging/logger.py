from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, List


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


def shutdown_logging() -> None:
    """Flushes, closes, and detaches all file handlers (releases Windows file locks cleanly)."""
    root_logger = logging.getLogger("bge")
    for handler in list(root_logger.handlers):
        if isinstance(handler, logging.FileHandler):
            try:
                handler.flush()
            except Exception:
                pass
            try:
                handler.close()
            except Exception:
                pass
            root_logger.removeHandler(handler)


def configure_logging(log_dir: Path, level: int = logging.INFO) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "bacterial_genome_explorer.log"

    root_logger = logging.getLogger("bge")
    root_logger.setLevel(level)

    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Replace any existing file handler cleanly so previous log files are never left locked
    shutdown_logging()

    file_handler = RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    root_logger.addHandler(file_handler)

    if not any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
        for h in root_logger.handlers
    ):
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(fmt)
        root_logger.addHandler(console_handler)

    if _CALLBACK_HANDLER not in root_logger.handlers:
        _CALLBACK_HANDLER.setFormatter(fmt)
        root_logger.addHandler(_CALLBACK_HANDLER)

    return root_logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"bge.{name}")
