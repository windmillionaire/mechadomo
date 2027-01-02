"""AI Tutor zero-leak streaming, proposal apply/batch/dismiss/10s undo, placement, export, and usage tests."""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_language_app
from tests.conftest import (
    FakeAudioCoach,
    FakeMemoryBridge,
    FakeTTS,
    FakeYouTube,
    MultiProposalRunner,
    make_settings,
    signed_in_client,
)


def test_tutor_streaming_zero_leak_and_proposal_apply_plus_placement_and_export(tmp_path: Path) -> None:
    client, _, _ = signed_in_client(tmp_path)
    # Missing thread lookups return 404 without creating phantom rows
    assert client.get("/api/tutor/threads/thr_missing/messages").status_code == 404
    assert client.get("/api/tutor/threads/thr_missing").status_code == 404
    threads = client.get("/api/tutor/threads").json()["threads"]
    assert len(threads) == 1
    tid = threads[0]["id"]

    with client.stream("POST", "/api/tutor/stream", json={"thread_id": tid, "message": "Add bakery cards"}) as resp:
        assert resp.status_code == 200
        raw_sse = "".join(resp.iter_text())

    # Zero-leak: raw proposal JSON fence never appears in delta events
    for line in raw_sse.splitlines():
        if line.startswith("data:"):
            ev = json.loads(line[5:].strip())
            if ev["type"] == "delta":
                assert "```language-proposal" not in ev["content"]

    msgs = client.get(f"/api/tutor/threads/{tid}/messages").json()["messages"]
    assistant = next(m for m in msgs if m["role"] == "assistant")
    assert len(assistant["proposals"]) == 1
    prop = assistant["proposals"][0]

    applied = client.post(
        "/api/tutor/proposals/apply",
        json={"message_id": assistant["id"], "proposal_id": prop["id"]},
    ).json()
    assert applied["ok"] is True
    assert "Saved 1 flashcard" in applied["summary"]

    # Placement calibration updates profile CEFR and Memory deck daily_new_limit
    pl = client.post(
        "/api/placement/evaluate",
        json={"responses": [{"id": "p1", "prompt": "Say hi", "answer": "Hola, una mesa para dos."}]},
    ).json()
    assert pl["profile"]["cefr_level"] == "B1"

    # Export JSON & CSV + standardized usage endpoint
    assert client.get("/api/export?format=json").status_code == 200
    assert "deck,card_type,front" in client.get("/api/export?format=csv").text
    usage = client.get("/api/usage").json()
    assert usage["supported"] is True
    assert usage["me"]["calls"] >= 2
    assert sum(row["calls"] for row in usage["app"]["by_user"]) >= 2


def test_proposal_batch_apply_dismiss_and_10s_compensating_undo(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    mem = FakeMemoryBridge()
    app = create_language_app(
        settings,
        audio_coach=FakeAudioCoach(settings),
        tts_client=FakeTTS(settings),
        youtube_curator=FakeYouTube(settings),
        runner=MultiProposalRunner(),  # type: ignore[arg-type]
        memory_client=mem,
        proposal_undo_window_seconds=10.0,
    )
    client = TestClient(app)
    assert client.post("/api/auth/dev").status_code == 200

    tid = client.get("/api/tutor/threads").json()["threads"][0]["id"]
    with client.stream("POST", "/api/tutor/stream", json={"thread_id": tid, "message": "Build bundle"}) as resp:
        assert resp.status_code == 200
        _ = "".join(resp.iter_text())

    msgs = client.get(f"/api/tutor/threads/{tid}/messages").json()["messages"]
    assistant = next(m for m in msgs if m["role"] == "assistant")
    props = assistant["proposals"]
    assert len(props) == 3
    assert all(p.get("title") for p in props)

    # Batch-apply first 2 proposals (add_cards -> Memory + add_speak_drill) and dismiss the 3rd
    batch = client.post(
        "/api/tutor/proposals/batch-apply",
        json={"message_id": assistant["id"], "proposal_ids": [props[0]["id"], props[1]["id"]]},
    )
    assert batch.status_code == 200
    assert batch.json()["count"] == 2
    assert any(
        "Undo Test Deck" in (c.get("tags") or [])
        for c in client.get("/api/memory/refs").json()["cards"]
    )
    assert any(d["title"] == "Undoable Tap-R Drill" for d in client.get("/api/speak/drills").json()["drills"])

    # Undo both applied proposals within the 10-second window
    u0 = client.post("/api/tutor/proposals/undo", json={"proposal_id": props[0]["id"]})
    assert u0.status_code == 200
    assert u0.json()["proposal"]["status"] == "undone"
    assert not any(
        "Undo Test Deck" in (c.get("tags") or [])
        for c in client.get("/api/memory/refs").json()["cards"]
    )

    u1 = client.post("/api/tutor/proposals/undo", json={"proposal_id": props[1]["id"]})
    assert u1.status_code == 200
    assert u1.json()["proposal"]["status"] == "undone"
    assert not any(d["title"] == "Undoable Tap-R Drill" for d in client.get("/api/speak/drills").json()["drills"])

    # Batch-dismiss the 3rd proposal
    dis = client.post(
        "/api/tutor/proposals/dismiss",
        json={"message_id": assistant["id"], "proposal_ids": [props[2]["id"]]},
    )
    assert dis.status_code == 200
    assert dis.json()["count"] == 1

    # Expired undo window returns 409 Conflict
    exp_settings = make_settings(tmp_path / "expired")
    exp_app = create_language_app(
        exp_settings,
        audio_coach=FakeAudioCoach(exp_settings),
        tts_client=FakeTTS(exp_settings),
        youtube_curator=FakeYouTube(exp_settings),
        runner=MultiProposalRunner(),  # type: ignore[arg-type]
        memory_client=FakeMemoryBridge(),
        proposal_undo_window_seconds=0.01,
    )
    exp_client = TestClient(exp_app)
    assert exp_client.post("/api/auth/dev").status_code == 200
    exp_tid = exp_client.get("/api/tutor/threads").json()["threads"][0]["id"]
    with exp_client.stream("POST", "/api/tutor/stream", json={"thread_id": exp_tid, "message": "Update"}) as resp:
        assert resp.status_code == 200
        _ = "".join(resp.iter_text())
    exp_msg = next(
        m
        for m in exp_client.get(f"/api/tutor/threads/{exp_tid}/messages").json()["messages"]
        if m["role"] == "assistant"
    )
    upd_prop = next(p for p in exp_msg["proposals"] if p["action"] == "update_profile")
    ap = exp_client.post(
        "/api/tutor/proposals/apply",
        json={"message_id": exp_msg["id"], "proposal_id": upd_prop["id"]},
    )
    assert ap.status_code == 200
    assert exp_client.get("/api/bootstrap").json()["profile"]["cefr_level"] == "B2"
    time.sleep(0.05)
    expired_undo = exp_client.post("/api/tutor/proposals/undo", json={"proposal_id": upd_prop["id"]})
    assert expired_undo.status_code == 409
