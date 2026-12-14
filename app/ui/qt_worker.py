from __future__ import annotations

from typing import Any, Callable, Optional
from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot


class _MainThreadBridge(QObject):
    """QObject anchored to the GUI main thread (parent's thread).
    Receiving signals via Qt.QueuedConnection guarantees that UI callbacks NEVER execute
    on a background worker thread."""

    def __init__(
        self,
        parent: QObject,
        on_finished: Optional[Callable[[Any], None]],
        on_error: Optional[Callable[[str], None]],
        on_progress: Optional[Callable[[float, str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._on_finished = on_finished
        self._on_error = on_error
        self._on_progress = on_progress
        self._pair: Any = None

    @Slot(float, str)
    def handle_progress(self, pct: float, msg: str) -> None:
        if self._on_progress is not None:
            self._on_progress(pct, msg)

    @Slot(object)
    def handle_finished(self, result: object) -> None:
        if self._on_finished is not None:
            self._on_finished(result)

    @Slot(str)
    def handle_error(self, message: str) -> None:
        if self._on_error is not None:
            self._on_error(message)

    @Slot()
    def handle_cleanup(self) -> None:
        parent = self.parent()
        if parent is not None and hasattr(parent, "_active_workers") and self._pair in parent._active_workers:
            parent._active_workers.remove(self._pair)
        if self._pair is not None:
            thread, _ = self._pair
            thread.deleteLater()
        self.deleteLater()


class FunctionWorkerThread(QThread):
    finished_result = Signal(object)
    error_occurred = Signal(str)
    progress_changed = Signal(float, str)

    def __init__(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    def _emit_progress(self, pct: float, msg: str = "") -> None:
        self.progress_changed.emit(float(pct), str(msg))

    def run(self) -> None:
        try:
            res = self._fn(self._emit_progress, *self._args, **self._kwargs)
            self.finished_result.emit(res)
        except Exception as exc:
            self.error_occurred.emit(str(exc))


def run_in_qthread(
    parent: QObject,
    fn: Callable[..., Any],
    on_finished: Callable[[Any], None],
    on_error: Callable[[str], None],
    on_progress: Optional[Callable[[float, str], None]] = None,
    *args: Any,
    **kwargs: Any,
) -> QThread:
    thread = FunctionWorkerThread(fn, *args, **kwargs)
    bridge = _MainThreadBridge(parent, on_finished, on_error, on_progress)

    queued = Qt.ConnectionType.QueuedConnection
    if on_progress is not None:
        thread.progress_changed.connect(bridge.handle_progress, queued)
    thread.finished_result.connect(bridge.handle_finished, queued)
    thread.error_occurred.connect(bridge.handle_error, queued)
    thread.finished.connect(bridge.handle_cleanup, queued)

    if not hasattr(parent, "_active_workers"):
        parent._active_workers = []  # type: ignore[attr-defined]
    pair = (thread, bridge)
    bridge._pair = pair
    parent._active_workers.append(pair)  # type: ignore[attr-defined]

    thread.start()
    return thread
