from __future__ import annotations

import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from app.core.event_bus import EventBus
from app.infrastructure.logging.logger import get_logger

logger = get_logger("task_manager")


class TaskState(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass
class TaskHandle:
    task_id: str
    name: str
    category: str
    state: TaskState = TaskState.QUEUED
    progress: float = 0.0
    message: str = ""
    error: Optional[str] = None
    result: Any = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    cancel_event: threading.Event = field(default_factory=threading.Event)
    pause_event: threading.Event = field(default_factory=threading.Event)

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def wait_if_paused(self) -> None:
        while self.pause_event.is_set() and not self.cancel_event.is_set():
            threading.Event().wait(0.2)


class TaskManager:
    """ThreadPoolExecutor-backed task queue usable both headless (CLI/tests)
    and inside PySide6 (never blocks the GUI main thread)."""

    def __init__(self, event_bus: EventBus, max_workers: int = 4) -> None:
        self.event_bus = event_bus
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="bge-worker")
        self._lock = threading.RLock()
        self._tasks: Dict[str, TaskHandle] = {}
        self._futures: Dict[str, Future] = {}

    def submit(
        self,
        name: str,
        fn: Callable[..., Any],
        *args: Any,
        category: str = "general",
        on_done: Optional[Callable[[TaskHandle], None]] = None,
        **kwargs: Any,
    ) -> TaskHandle:
        task_id = str(uuid.uuid4())[:8]
        handle = TaskHandle(task_id=task_id, name=name, category=category)

        def report_progress(pct: float, msg: str = "") -> None:
            handle.progress = max(0.0, min(100.0, pct))
            if msg:
                handle.message = msg
            self.event_bus.publish("task.progress", handle)

        def runner() -> Any:
            if handle.is_cancelled():
                handle.state = TaskState.CANCELLED
                self.event_bus.publish("task.updated", handle)
                return None
            handle.state = TaskState.RUNNING
            self.event_bus.publish("task.updated", handle)
            try:
                res = fn(handle, report_progress, *args, **kwargs)
                if handle.is_cancelled():
                    handle.state = TaskState.CANCELLED
                else:
                    handle.result = res
                    handle.progress = 100.0
                    handle.state = TaskState.COMPLETED
            except Exception as exc:
                logger.exception("Task %s (%s) failed", task_id, name)
                handle.error = str(exc)
                handle.state = TaskState.FAILED
            finally:
                self.event_bus.publish("task.updated", handle)
                if on_done:
                    try:
                        on_done(handle)
                    except Exception:
                        pass
            return handle.result

        with self._lock:
            self._tasks[task_id] = handle
            self._futures[task_id] = self._executor.submit(runner)
        self.event_bus.publish("task.created", handle)
        return handle

    def pause(self, task_id: str) -> None:
        with self._lock:
            h = self._tasks.get(task_id)
            if h and h.state == TaskState.RUNNING:
                h.pause_event.set()
                h.state = TaskState.PAUSED
                self.event_bus.publish("task.updated", h)

    def resume(self, task_id: str) -> None:
        with self._lock:
            h = self._tasks.get(task_id)
            if h and h.state == TaskState.PAUSED:
                h.pause_event.clear()
                h.state = TaskState.RUNNING
                self.event_bus.publish("task.updated", h)

    def cancel(self, task_id: str) -> None:
        with self._lock:
            h = self._tasks.get(task_id)
            if h:
                h.cancel_event.set()
                h.pause_event.clear()
                h.state = TaskState.CANCELLED
                self.event_bus.publish("task.updated", h)

    def list_tasks(self) -> List[TaskHandle]:
        with self._lock:
            return list(self._tasks.values())

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for t in self._tasks.values() if t.state in (TaskState.QUEUED, TaskState.RUNNING, TaskState.PAUSED))

    def wait_for(self, task_id: str, timeout: Optional[float] = None) -> Any:
        fut = self._futures.get(task_id)
        if fut:
            return fut.result(timeout=timeout)
        return None

    def shutdown(self, wait: bool = True) -> None:
        with self._lock:
            for h in self._tasks.values():
                if h.state in (TaskState.QUEUED, TaskState.RUNNING, TaskState.PAUSED):
                    h.cancel_event.set()
                    h.pause_event.clear()
        self._executor.shutdown(wait=wait)
