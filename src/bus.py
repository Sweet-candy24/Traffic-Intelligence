"""In-process event bus for broadcasting metrics snapshots to WebSocket clients.

Design:
- Each subscriber gets its own bounded queue.
- Publishing never blocks: if a subscriber's queue is full, the oldest item is
  dropped for that subscriber (slow-client protection).
"""
from __future__ import annotations

import queue
import threading
from typing import Any, Dict, List


class EventBus:
    """Thread-safe pub/sub with bounded per-subscriber queues."""

    def __init__(self, max_queue_size: int = 100) -> None:
        self._max_queue_size = int(max_queue_size)
        self._lock = threading.RLock()
        self._subscribers: Dict[int, "queue.Queue[Any]"] = {}
        self._next_id = 0

    def subscribe(self) -> tuple[int, "queue.Queue[Any]"]:
        with self._lock:
            sub_id = self._next_id
            self._next_id += 1
            q: "queue.Queue[Any]" = queue.Queue(maxsize=self._max_queue_size)
            self._subscribers[sub_id] = q
            return sub_id, q

    def unsubscribe(self, sub_id: int) -> None:
        with self._lock:
            self._subscribers.pop(sub_id, None)

    def publish(self, event: Any) -> None:
        """Deliver an event to all subscribers, dropping oldest on overflow."""
        with self._lock:
            subscribers = list(self._subscribers.values())
        for q in subscribers:
            try:
                q.put_nowait(event)
            except queue.Full:
                # Drop the oldest event to keep the newest one for slow clients.
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(event)
                except queue.Full:
                    # Still full (race) -> drop this event for this subscriber.
                    pass

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)
