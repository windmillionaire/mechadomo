"""Thread-safety and async event-loop tests for TripEventHub and live trip SSE."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from app.events import TripEventHub
from app.main import create_travel_app


def test_trip_event_hub_cross_thread_publish_delivers_immediately() -> None:
    hub = TripEventHub()

    async def _exercise() -> tuple[str, dict[str, Any]]:
        q = hub.subscribe("trip-1")
        ready = threading.Event()

        async def _consumer() -> tuple[str, dict[str, Any]]:
            ready.set()
            return await asyncio.wait_for(q.get(), timeout=2.0)

        consumer_task = asyncio.create_task(_consumer())
        # Let consumer start awaiting q.get() before publishing from a worker thread.
        await asyncio.sleep(0.01)
        assert ready.is_set()

        def _worker() -> None:
            hub.publish("trip-1", "schedule_updated", {"seq": 1, "source": "worker"})

        worker = threading.Thread(target=_worker)
        worker.start()
        try:
            event = await consumer_task
        finally:
            worker.join(timeout=2.0)
            hub.unsubscribe("trip-1", q)
        return event

    etype, payload = asyncio.run(_exercise())
    assert etype == "schedule_updated"
    assert payload == {"seq": 1, "source": "worker"}


def test_trip_event_hub_concurrent_threads_eviction_and_unsubscribe() -> None:
    hub = TripEventHub()

    async def _exercise() -> list[tuple[str, dict[str, Any]]]:
        q = hub.subscribe("trip-burst")
        errors: list[BaseException] = []

        def _publisher(worker_idx: int) -> None:
            try:
                for i in range(50):
                    hub.publish("trip-burst", "trip_updated", {"worker": worker_idx, "i": i})
            except BaseException as exc:  # pragma: no cover - assertion target
                errors.append(exc)

        threads = [threading.Thread(target=_publisher, args=(idx,)) for idx in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)

        # Allow all scheduled call_soon_threadsafe callbacks to run on this loop.
        await asyncio.sleep(0.05)
        assert errors == []

        items: list[tuple[str, dict[str, Any]]] = []
        while not q.empty():
            items.append(q.get_nowait())

        hub.unsubscribe("trip-burst", q)
        # Subsequent publishes after unsubscribe do not deliver to q.
        hub.publish("trip-burst", "trip_updated", {"after": True})
        await asyncio.sleep(0.02)
        assert q.empty()
        return items

    delivered = asyncio.run(_exercise())
    # Queue maxsize is 128; 200 concurrent events evict oldest cleanly without raising.
    assert len(delivered) == 128
    assert all(et == "trip_updated" for et, _ in delivered)


def test_trip_event_hub_ignores_and_prunes_closed_loop() -> None:
    hub = TripEventHub()
    stale_loop = asyncio.new_event_loop()
    try:
        async def _sub() -> asyncio.Queue[tuple[str, dict[str, Any]]]:
            return hub.subscribe("trip-closed")

        stale_loop.run_until_complete(_sub())
    finally:
        stale_loop.close()

    # Publishing after the subscriber's loop is closed must not raise and should prune it.
    hub.publish("trip-closed", "trip_updated", {"title": "Updated"})
    assert "trip-closed" not in hub._subscribers


def test_trip_events_stream_checks_access_off_event_loop_thread(
    make_settings: Any,
    sign_in_client: Any,
    fake_runner: Any,
    csrf_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Admin", "admin")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "SSE Thread Check", "home_origin": "SFO"},
    ).json()["trip"]
    tid = trip["id"]

    check_threads: list[int] = []
    loop_threads: list[int] = []
    orig_check = app.state.db.user_can_access_trip

    def _wrapped_check(trip_id: str, *, email: str, role: str) -> bool:
        check_threads.append(threading.get_ident())
        allowed = orig_check(trip_id, email=email, role=role)
        # First call comes from require_trip() before opening the SSE stream; allow it.
        # Second call comes from inside _stream()'s periodic access check; revoke so the stream ends.
        if len(check_threads) == 1:
            return allowed
        return False

    orig_subscribe = app.state.event_hub.subscribe

    def _wrapped_subscribe(trip_id: str) -> asyncio.Queue[tuple[str, dict[str, Any]]]:
        loop_threads.append(threading.get_ident())
        return orig_subscribe(trip_id)

    monkeypatch.setattr(app.state.db, "user_can_access_trip", _wrapped_check)
    monkeypatch.setattr(app.state.event_hub, "subscribe", _wrapped_subscribe)

    resp = admin.get(f"/api/trips/{tid}/events")
    assert resp.status_code == 200
    assert "event: access_revoked" in resp.text
    assert loop_threads and len(check_threads) >= 2
    assert check_threads[-1] != loop_threads[0]
