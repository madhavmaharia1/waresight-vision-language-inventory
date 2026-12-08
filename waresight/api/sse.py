"""In-process SSE pub/sub with a replay ring buffer."""
from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field

# Event name -> topic used by the ?topics= filter.
_TOPIC_PREFIXES = {
    "slot": "slots",
    "event": "events",
    "review": "review",
    "job": "jobs",
    "health": "health",
    "notification": "notifications",
    "config": "config",
}


def topic_of(event: str) -> str:
    return _TOPIC_PREFIXES.get(event.split(".", 1)[0], "events")


@dataclass(eq=False)
class _Subscriber:
    topics: set[str] | None
    q: "queue.Queue[tuple[int, str, dict]]" = field(default_factory=queue.Queue)


class SSEHub:
    """Fan-out hub. ``publish`` is safe from worker threads."""

    def __init__(self, ring_size: int = 500, ping_interval: float = 15.0):
        self._ring: deque[tuple[int, str, dict]] = deque(maxlen=ring_size)
        self._subs: set[_Subscriber] = set()
        self._lock = threading.Lock()
        self._next_id = 1
        self.ping_interval = ping_interval

    @property
    def last_id(self) -> int:
        return self._next_id - 1

    def publish(self, event: str, data: dict, *, topic: str | None = None) -> int:
        with self._lock:
            event_id = self._next_id
            self._next_id += 1
            topic = topic or topic_of(event)
            item = (event_id, event, data)
            self._ring.append(item)
            subs = list(self._subs)
        for sub in subs:
            if sub.topics is None or topic in sub.topics:
                sub.q.put_nowait(item)
        return event_id

    def _replay(self, last_id: int | None, topics: set[str] | None):
        if last_id is None:
            return []
        with self._lock:
            return [item for item in self._ring
                    if item[0] > last_id and (topics is None or topic_of(item[1]) in topics)]

    async def stream(self, topics: set[str] | None = None, last_id: int | None = None):
        sub = _Subscriber(topics)
        with self._lock:
            self._subs.add(sub)
        try:
            for event_id, event, data in self._replay(last_id, topics):
                yield _format(event_id, event, data)
            while True:
                try:
                    event_id, event, data = await asyncio.to_thread(
                        sub.q.get, True, self.ping_interval)
                except queue.Empty:
                    yield ": ping\n\n"
                    continue
                yield _format(event_id, event, data)
        finally:
            with self._lock:
                self._subs.discard(sub)

    # convenience used by the chat stream / tests
    def format(self, event: str, data: dict, event_id: int | None = None) -> str:
        return _format(event_id or 0, event, data)


def _format(event_id: int, event: str, data: dict) -> str:
    return f"id: {event_id}\nevent: {event}\ndata: {json.dumps(data, default=str)}\n\n"
