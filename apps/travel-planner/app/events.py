from __future__ import annotations

import asyncio
import threading
from typing import Any


class TripEventHub:
    """Thread-safe in-process pub/sub fan-out for live multi-user trip SSE sync."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[
            str,
            set[tuple[asyncio.Queue[tuple[str, dict[str, Any]]], asyncio.AbstractEventLoop]],
        ] = {}

    def subscribe(self, trip_id: str) -> asyncio.Queue[tuple[str, dict[str, Any]]]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue(maxsize=128)
        with self._lock:
            self._subscribers.setdefault(trip_id, set()).add((q, loop))
        return q

    def unsubscribe(self, trip_id: str, queue: asyncio.Queue[tuple[str, dict[str, Any]]]) -> None:
        with self._lock:
            subs = self._subscribers.get(trip_id)
            if not subs:
                return
            remaining = {entry for entry in subs if entry[0] is not queue}
            if remaining:
                self._subscribers[trip_id] = remaining
            else:
                self._subscribers.pop(trip_id, None)

    @staticmethod
    def _enqueue(q: asyncio.Queue[tuple[str, dict[str, Any]]], item: tuple[str, dict[str, Any]]) -> None:
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:
            try:
                q.get_nowait()
                q.put_nowait(item)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass

    def publish(self, trip_id: str, event_type: str, payload: dict[str, Any]) -> None:
        with self._lock:
            targets = list(self._subscribers.get(trip_id) or ())
        if not targets:
            return
        item = (event_type, payload)
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        stale: list[tuple[asyncio.Queue[tuple[str, dict[str, Any]]], asyncio.AbstractEventLoop]] = []
        for entry in targets:
            q, loop = entry
            if loop.is_closed():
                stale.append(entry)
                continue
            if running_loop is loop:
                self._enqueue(q, item)
            else:
                try:
                    loop.call_soon_threadsafe(self._enqueue, q, item)
                except RuntimeError:
                    stale.append(entry)

        if stale:
            with self._lock:
                subs = self._subscribers.get(trip_id)
                if subs:
                    subs.difference_update(stale)
                    if not subs:
                        self._subscribers.pop(trip_id, None)
