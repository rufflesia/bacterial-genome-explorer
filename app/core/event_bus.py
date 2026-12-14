from __future__ import annotations

from collections import defaultdict
from threading import RLock
from typing import Any, Callable, Dict, List


class EventBus:
    """Thread-safe publish/subscribe bus decoupling UI from core/analysis layers."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._subscribers: Dict[str, List[Callable[[Any], None]]] = defaultdict(list)

    def subscribe(self, event_name: str, callback: Callable[[Any], None]) -> None:
        with self._lock:
            if callback not in self._subscribers[event_name]:
                self._subscribers[event_name].append(callback)

    def unsubscribe(self, event_name: str, callback: Callable[[Any], None]) -> None:
        with self._lock:
            if callback in self._subscribers[event_name]:
                self._subscribers[event_name].remove(callback)

    def publish(self, event_name: str, payload: Any = None) -> None:
        with self._lock:
            callbacks = list(self._subscribers.get(event_name, []))
        for cb in callbacks:
            try:
                cb(payload)
            except Exception:
                pass
