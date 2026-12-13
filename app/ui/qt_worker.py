from __future__ import annotations

from typing import Any, Callable
from PySide6.QtCore import QObject, QThread, Signal


class FunctionWorker(QObject):
    finished = Signal(object)
    error = Signal(str)
    progress = Signal(float, str)

    def __init__(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    def run(self) -> None:
        try:
            res = self._fn(self.progress.emit, *self._args, **self._kwargs)
            self.finished.emit(res)
        except Exception as exc:
            self.error.emit(str(exc))


def run_in_qthread(
    parent: QObject, fn: Callable[..., Any], on_finished: Callable[[Any], None],
    on_error: Callable[[str], None], on_progress: Callable[[float, str], None] | None = None,
    *args: Any, **kwargs: Any,
) -> QThread:
    thread = QThread(parent)
    worker = FunctionWorker(fn, *args, **kwargs)
    worker.moveToThread(thread)
    if on_progress:
        worker.progress.connect(on_progress)
    worker.finished.connect(on_finished)
    worker.error.connect(on_error)
    worker.finished.connect(thread.quit)
    worker.error.connect(thread.quit)
    thread.finished.connect(worker.deleteLater)
    thread.finished.connect(thread.deleteLater)
    thread.started.connect(worker.run)
    if not hasattr(parent, "_active_threads"):
        parent._active_threads = []  # type: ignore[attr-defined]
    parent._active_threads.append(thread)  # type: ignore[attr-defined]
    thread.finished.connect(lambda: parent._active_threads.remove(thread) if thread in parent._active_threads else None)  # type: ignore[attr-defined]
    thread.start()
    return thread
