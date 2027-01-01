"""End-to-end tests for Language Lab virtual +sample workspace and scenarios."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_language_app
from tests.conftest import FakeAudioCoach, FakeRunner, FakeTTS, FakeYouTube, make_settings
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)


def test_language_sample_workspace_launch_scenarios_role_reset_and_isolation(tmp_path: Path) -> None:
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir(parents=True, exist_ok=True)
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "language.json"
    al_file.write_text(
        json.dumps(
            {
                "admins": ["learner@example.com"],
                "members": ["member@example.com"],
                "limits": {"member_monthly_usd_limit": 10.0},
            }
        ),
        encoding="utf-8",
    )
    launch_key = derive_sample_launch_key("test-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = replace(make_settings(tmp_path), allowlist_file=al_file)
    app = create_language_app(
        cfg,
        audio_coach=FakeAudioCoach(cfg),
        tts_client=FakeTTS(cfg),
        youtube_curator=FakeYouTube(cfg),
        runner=FakeRunner(),  # type: ignore[arg-type]
    )
    client = TestClient(app, base_url="http://127.0.0.1:8140", follow_redirects=False)

    # Create real personal card in admin's own workspace first
    assert client.post("/api/auth/dev").status_code == 200
    real_card = client.post(
        "/api/cards",
        json={
            "deck": "Personal Deck",
            "card_type": "recall",
            "front": "Real personal card front",
            "back": "Real personal card back",
        },
    ).json()["card"]
    assert real_card["front"] == "Real personal card front"

    # Launch sample workspace via signed Wake Hub ticket (1-click flow)
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="language",
        actor_email="learner@example.com",
        actor_name="Learner Admin",
        role="member",
        scenario="rich",
    )
    launch = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert launch.status_code == 303
    assert launch.headers["location"] == "/"

    # Replay of single-use ticket must be rejected
    assert client.get(f"/api/auth/sample-launch?ticket={ticket}").status_code == 403

    boot = client.get("/api/bootstrap").json()
    assert boot["user"]["email"] == "learner+sample@example.com"
    assert boot["user"]["is_sample_workspace"] is True
    assert boot["user"]["role"] == "member"
    assert boot["sample_workspace"]["active"] is True
    assert boot["sample_workspace"]["scenario"] == "rich"
    sample_uid = boot["user"]["id"]

    # Verify rich scenario: 2 profiles (Spanish B1 active + Japanese N5 secondary)
    profiles = boot["profiles"]
    assert len(profiles) == 2
    assert boot["profile"]["target_lang"] == "es"
    assert boot["profile"]["cefr_level"] == "B1"
    assert any(p["target_lang"] == "ja" for p in profiles)

    # Verify FSRS cards across states (due, new, mastered, leech) & review streak
    cards = client.get("/api/cards").json()["cards"]
    assert len(cards) == 10
    assert all(c["front"] != "Real personal card front" for c in cards)
    assert any(c["is_leech"] for c in cards)
    assert any(c["state"] == "new" for c in cards)
    assert any(float(c["interval_days"]) >= 21.0 for c in cards)

    queue = client.get("/api/review/queue").json()
    assert queue["due_review_count"] >= 3
    assert queue["new_available_count"] >= 2
    assert queue["streak_days"] >= 5

    # Verify speaking drills, attempts, trouble spots & saved videos
    from app.audio_coach import VALID_INTELLIGIBILITY

    speak_payload = client.get("/api/speak/drills").json()
    assert len(speak_payload["drills"]) >= 3
    assert len(speak_payload["attempts"]) >= 2
    assert len(speak_payload["trouble_spots"]) >= 1
    valid_clarity = {"immediate", "minor_effort", "hard", "unintelligible", ""}
    for att in speak_payload["attempts"]:
        assert att["intelligibility"] in VALID_INTELLIGIBILITY
        assert att["first_listen_clarity"] in valid_clarity
    assert any(a["intelligibility"] == "clear_natural" and a["first_listen_clarity"] == "immediate" for a in speak_payload["attempts"])
    videos = client.get("/api/videos").json()["videos"]
    assert len(videos) == 2
    assert any(v["status"] == "watched" and v["breakdown"] for v in videos)

    # Verify pre-seeded AI Tutor thread with live pending proposal -> Apply works!
    threads = client.get("/api/tutor/threads").json()["threads"]
    assert len(threads) == 1
    msgs = client.get(f"/api/tutor/threads/{threads[0]['id']}/messages").json()["messages"]
    asst = next(m for m in msgs if m["role"] == "assistant")
    assert len(asst["proposals"]) == 1
    prop = asst["proposals"][0]
    assert prop["status"] == "pending"

    applied = client.post(
        "/api/tutor/proposals/apply",
        json={"message_id": asst["id"], "proposal_id": prop["id"]},
    )
    assert applied.status_code == 200
    assert len(client.get("/api/cards").json()["cards"]) == 12

    # Role toggle (member -> admin -> member) works without allowlist rejection
    sw_admin = client.post("/api/sample-workspace/switch", json={"role": "admin"})
    assert sw_admin.status_code == 200
    assert client.get("/api/bootstrap").json()["user"]["role"] == "admin"

    sw_member = client.post("/api/sample-workspace/switch", json={"role": "member"})
    assert sw_member.status_code == 200
    assert client.get("/api/bootstrap").json()["user"]["role"] == "member"

    # Reset wipes sample user mutations + ephemeral user files and re-seeds cleanly
    sample_file = cfg.users_dir / sample_uid / "scratch.txt"
    sample_file.parent.mkdir(parents=True, exist_ok=True)
    sample_file.write_text("ephemeral", encoding="utf-8")
    rst = client.post("/api/sample-workspace/reset", json={"scenario": "rich"})
    assert rst.status_code == 200
    assert not sample_file.exists()
    assert len(client.get("/api/cards").json()["cards"]) == 10

    # Switch to near_cap -> sample user gets synthetic usage near member cap
    sw_cap = client.post("/api/sample-workspace/switch", json={"scenario": "near_cap"})
    assert sw_cap.status_code == 200
    sample_usage = client.get("/api/usage").json()
    assert sample_usage["me"]["cost_usd"] > 0
    assert sample_usage["me"]["total_tokens"] > 0

    # Switch to empty -> clean blank workspace (0 cards, 0 drills, 0 videos)
    sw_empty = client.post("/api/sample-workspace/switch", json={"scenario": "empty"})
    assert sw_empty.status_code == 200
    assert client.get("/api/cards").json()["cards"] == []
    assert client.get("/api/speak/drills").json()["drills"] == []
    assert client.get("/api/videos").json()["videos"] == []

    # Exit -> restores real admin session with personal data untouched & zero sample usage pollution
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True
    real_boot = client.get("/api/bootstrap").json()
    assert real_boot["user"]["email"] == "learner@example.com"
    assert real_boot["user"]["role"] == "admin"
    real_cards = client.get("/api/cards").json()["cards"]
    assert any(c["front"] == "Real personal card front" for c in real_cards)
    real_usage = client.get("/api/usage").json()
    assert real_usage["app"]["cost_usd"] == 0.0
    assert real_usage["app"]["by_user"] == []
