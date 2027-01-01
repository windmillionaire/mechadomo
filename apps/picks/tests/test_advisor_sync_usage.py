"""AI Curator advisor, canonical proposals, external sync hooks, and usage quota tests for Picks."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

from conftest import make_settings
from fastapi.testclient import TestClient
from toolbox_core.agent_runner import ToolboxAgentRunner

from app.agent_runner import PicksAgentRunner, extract_proposals
from app.db import PicksDB
from app.main import create_app
from app.prompts import write_workspace_context


def test_sync_hook_writeback_only_for_consumed(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    hook_file = data_dir / "custom_sync_hook.py"
    hook_file.write_text(
        """
CONNECTOR_INFO = {"name": "Mock External", "writeback_policy": "consumed_only"}
PUSHED = []

def check_ready():
    return {"ready": True, "detail": "ok"}

def push_items(items, *, db_path, user_email):
    out = []
    for it in items:
        PUSHED.append((it["id"], it["title"], it["status"], it["rating"]))
        out.append({
            "item_id": it["id"],
            "status": "synced",
            "external_id": "hash:1234567890ab",
            "external_url": "https://example.test/pages/abc",
        })
    return out

def pull_items(*, db_path, user_email, full=False):
    return {"ok": True, "fetched": 2, "created": 1, "updated": 1, "full": full}
""".strip()
        + "\n",
        encoding="utf-8",
    )

    app = create_app(
        settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"),
        sync_debounce_seconds=60.0,  # hold timer so we test explicit flush deterministically
    )
    client = TestClient(app)

    # Want MUST NOT queue writeback
    w = client.post(
        "/api/library",
        json={"medium": "movie", "title": "Thief", "creator": "Michael Mann", "status": "want"},
    )
    assert w.status_code == 200
    assert w.json()["sync_queued"] is False
    assert w.json()["item"]["external_sync_status"] == ""

    # Pass MUST NOT queue writeback
    p = client.post(
        "/api/library",
        json={"medium": "movie", "title": "Skip Me", "status": "passed", "pass_reason": "not_taste"},
    )
    assert p.status_code == 200
    assert p.json()["sync_queued"] is False

    # Consumed + Rating MUST queue writeback
    c = client.post(
        "/api/library",
        json={
            "medium": "movie",
            "title": "Prisoners",
            "creator": "Denis Villeneuve",
            "status": "consumed",
            "rating": "Great",
        },
    )
    assert c.status_code == 200
    assert c.json()["sync_queued"] is True
    assert c.json()["item"]["external_sync_status"] == "pending"
    cid = c.json()["item"]["id"]

    # Flush pushes only the consumed item and records external_id/url
    fl = client.post("/api/sync/flush")
    assert fl.status_code == 200
    assert fl.json()["result"]["synced"] == 1

    lib = client.get("/api/library?medium=movie&status=consumed")
    item = [x for x in lib.json()["items"] if x["id"] == cid][0]
    assert item["external_sync_status"] == "synced"
    assert item["external_id"] == "hash:1234567890ab"
    assert item["external_url"] == "https://example.test/pages/abc"

    # Pull endpoint works
    pull = client.post("/api/sync/pull", json={"full": False})
    assert pull.status_code == 200
    assert pull.json()["result"]["fetched"] == 2


def test_advisor_runner_feedback_proposals_and_10s_undo(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, dev_bypass_email="admin@example.com")
    runner = PicksAgentRunner(settings)
    assert isinstance(runner, ToolboxAgentRunner)
    assert runner.enable_feedback is True
    assert runner.write_manifest is True
    assert runner.proposal_fence_tag == "picks-proposal"

    # Workspace prompt includes required "title" field in picks-proposal contract
    ws = tmp_path / "ws"
    agents_md = write_workspace_context(
        ws,
        data_dir=settings.data_dir,
        medium="book",
        taste_summary={"total": 0},
    )
    md_text = agents_md.read_text(encoding="utf-8")
    assert '"title":' in md_text
    assert "picks-proposal" in md_text
    assert "save_want" in md_text

    # extract_proposals normalizes to Canonical Proposal Envelope v1 with title
    raw_out = (
        "Try this classic.\n\n"
        "```picks-proposal\n"
        '{"action": "save_want", "summary": "Save Piranesi", "payload": {"medium": "book", "title": "Piranesi"}}\n'
        "```"
    )
    clean, props = extract_proposals(raw_out)
    assert clean == "Try this classic."
    assert len(props) == 1
    assert props[0]["title"]
    assert props[0]["id"].startswith("prop_")
    assert props[0]["status"] == "pending"

    # Apply new save_want -> creates item -> 10s Undo deletes it cleanly
    app = create_app(settings=settings)
    client = TestClient(app)

    apply_res = client.post(
        "/api/advisor/proposals/apply",
        json={
            "title": "Save Piranesi to Books",
            "action": "save_want",
            "summary": "Save Piranesi to your Books shelf.",
            "payload": {
                "medium": "book",
                "title": "Piranesi",
                "creator": "Susanna Clarke",
                "release_year": 2020,
                "genres": ["Fantasy"],
            },
        },
    )
    assert apply_res.status_code == 200
    applied = apply_res.json()
    assert applied["ok"] is True
    assert applied["undoable"] is True
    assert applied["undo_window_seconds"] == 10.0
    prop_id = applied["proposal"]["id"]
    assert client.get("/api/library?medium=book").json()["total"] == 1

    undo_res = client.post("/api/advisor/proposals/undo", json={"proposal_id": prop_id})
    assert undo_res.status_code == 200
    assert undo_res.json()["proposal"]["status"] == "undone"
    assert client.get("/api/library?medium=book").json()["total"] == 0

    # Apply log_consumed over an EXISTING 'want' item -> Undo restores 'want' status & empty rating
    seed = client.post(
        "/api/library",
        json={
            "medium": "movie",
            "title": "Thief",
            "creator": "Michael Mann",
            "status": "want",
            "notes": "Watch on Friday",
        },
    ).json()["item"]

    upd = client.post(
        "/api/advisor/proposals/apply",
        json={
            "title": "Log Thief as Watched",
            "action": "log_consumed",
            "summary": "Mark Thief as Watched (Great).",
            "payload": {
                "medium": "movie",
                "title": "Thief",
                "creator": "Michael Mann",
                "rating": "Great",
                "notes": "Masterpiece",
            },
        },
    )
    assert upd.status_code == 200
    upd_prop_id = upd.json()["proposal"]["id"]
    assert upd.json()["item"]["status"] == "consumed"
    assert upd.json()["item"]["rating"] == "Great"

    undo_upd = client.post("/api/advisor/proposals/undo", json={"proposal_id": upd_prop_id})
    assert undo_upd.status_code == 200
    restored = [it for it in client.get("/api/library?medium=movie").json()["items"] if it["id"] == seed["id"]][0]
    assert restored["status"] == "want"
    assert restored["rating"] == ""
    assert restored["notes"] == "Watch on Friday"

    # Batch Apply + Dismiss endpoints
    batch = client.post(
        "/api/advisor/proposals/batch-apply",
        json={
            "proposals": [
                {
                    "id": "prop_batch_1",
                    "title": "Save The Gone World",
                    "action": "save_want",
                    "payload": {"medium": "book", "title": "The Gone World"},
                },
                {
                    "id": "prop_batch_2",
                    "title": "Save The Hot Rock",
                    "action": "save_want",
                    "payload": {"medium": "book", "title": "The Hot Rock"},
                },
            ]
        },
    )
    assert batch.status_code == 200
    assert batch.json()["count"] == 2
    assert client.get("/api/library?medium=book").json()["total"] == 2

    # Expired undo window returns 409 Conflict
    short_app = create_app(
        settings=make_settings(tmp_path / "exp", dev_bypass_email="admin@example.com"),
        proposal_undo_window_seconds=0.02,
    )
    short_client = TestClient(short_app)
    exp_apply = short_client.post(
        "/api/advisor/proposals/apply",
        json={
            "title": "Save Short Window Book",
            "action": "save_want",
            "payload": {"medium": "book", "title": "Short Window"},
        },
    )
    assert exp_apply.status_code == 200
    time.sleep(0.05)
    exp_undo = short_client.post(
        "/api/advisor/proposals/undo",
        json={"proposal_id": exp_apply.json()["proposal"]["id"]},
    )
    assert exp_undo.status_code == 409


def test_advisor_chat_sse_stream_persists_canonical_proposals_and_dismiss(tmp_path: Path) -> None:
    import json

    import app.routes.advisor as advisor_routes_mod

    assert not hasattr(advisor_routes_mod, "threads_router")
    settings = make_settings(tmp_path, dev_bypass_email="admin@example.com")
    seen_kwargs: dict[str, Any] = {}

    class _FakeRunner(PicksAgentRunner):
        async def stream_turn(self, **kwargs: Any):
            seen_kwargs.update(kwargs)
            yield {"type": "status", "status": "running", "model": "mock-model"}
            yield {"type": "text_delta", "text": "Here is a sharp noir pick."}
            yield {"type": "proposal_building", "building": True, "count": 1, "titles": ["Save Thief"]}
            prop = {
                "id": "prop_sse_1",
                "title": "Save Thief to Movies",
                "action": "save_want",
                "summary": "Save Thief (1981) to your Movies shelf.",
                "payload": {"medium": "movie", "title": "Thief", "creator": "Michael Mann", "release_year": 1981},
                "undo_payload": None,
                "status": "pending",
                "applied_at": None,
                "meta": {"v": 1},
            }
            yield {"type": "proposals", "items": [prop], "malformed": [], "count": 1}
            yield {
                "type": "done",
                "clean_text": "Here is a sharp noir pick.",
                "content": "Here is a sharp noir pick.",
                "proposals": [prop],
                "malformed_proposals": [],
                "conversation_id": "conv_123",
                "model": "mock-model",
                "steps": [{"tool": "read_file", "label": "read_file: taste_context.json", "duration": 0.2}],
                "duration_seconds": 0.4,
                "elapsed_ms": 400,
            }

    app = create_app(settings=settings, agent_runner=_FakeRunner(settings))
    client = TestClient(app)

    # Missing thread lookups return 404 without creating phantom rows
    assert client.get("/api/advisor/threads/thr_missing").status_code == 404
    assert client.get("/api/advisor/threads/thr_missing/messages").status_code == 404
    assert app.state.db.list_threads("admin@example.com") == []

    # Seed both a book and a movie plus taste notes for both mediums
    client.post(
        "/api/library",
        json={"medium": "book", "title": "Piranesi", "creator": "Susanna Clarke", "status": "consumed", "rating": "Great"},
    )
    client.post(
        "/api/library",
        json={"medium": "movie", "title": "Thief", "creator": "Michael Mann", "status": "consumed", "rating": "Great"},
    )
    client.patch(
        "/api/suite/app-settings",
        json={
            "values": {
                "book_taste_notes": "Compact atmospheric mysteries.",
                "movie_taste_notes": "Nocturnal 1980s neo-noir.",
            }
        },
    )

    thr = client.post("/api/advisor/threads", json={"medium": "movie", "title": "Curator Chat"}).json()["thread"]
    resp = client.post(
        "/api/advisor/stream",
        json={"thread_id": thr["id"], "message": "Recommend a neo-noir", "medium": "movie", "active_tab": "explore"},
    )
    assert resp.status_code == 200
    assert "event: text_delta" in resp.text
    assert "event: proposal_building" in resp.text
    assert "event: proposals" in resp.text
    assert "event: done" in resp.text
    assert "mock-model" in resp.text

    # Workspace context flags active_medium AND includes compact summaries for BOTH books and movies
    ctx_path = Path(seen_kwargs["workspace_dir"]) / "taste_context.json"
    assert ctx_path.is_file()
    ctx_data = json.loads(ctx_path.read_text(encoding="utf-8"))
    assert ctx_data["active_medium"] == "movie"
    assert set(ctx_data["taste_summaries"].keys()) == {"book", "movie"}
    assert ctx_data["taste_summaries"]["book"]["total"] == 1
    assert ctx_data["taste_summaries"]["book"]["notes"] == "Compact atmospheric mysteries."
    assert ctx_data["taste_summaries"]["movie"]["total"] == 1
    assert ctx_data["taste_summaries"]["movie"]["notes"] == "Nocturnal 1980s neo-noir."

    # Persisted thread has normalized proposal & dismiss persists across reloads
    loaded = client.get(f"/api/advisor/threads/{thr['id']}").json()["thread"]
    assistant_msg = [m for m in loaded["messages"] if m["role"] == "assistant"][0]
    assert assistant_msg["model_used"] == "mock-model"
    assert assistant_msg["proposals"][0]["id"] == "prop_sse_1"
    assert assistant_msg["proposals"][0]["title"] == "Save Thief to Movies"

    dis = client.post("/api/advisor/proposals/dismiss", json={"proposal_id": "prop_sse_1"})
    assert dis.status_code == 200
    assert dis.json()["count"] == 1
    reloaded = client.get(f"/api/advisor/threads/{thr['id']}").json()["thread"]
    reloaded_msg = [m for m in reloaded["messages"] if m["role"] == "assistant"][0]
    assert reloaded_msg["proposals"][0]["status"] == "dismissed"


def test_usage_recording_admin_endpoint_and_quota_enforcement(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path,
        dev_bypass_email="admin@example.com",
        member_emails=frozenset({"member@example.com"}),
        member_monthly_token_limit=500,
        app_monthly_token_limit=2000,
        gemini_api_key="test-key",
    )
    app = create_app(settings=settings)
    admin_client = TestClient(app)

    fake_deal = {
        "trail_title": "Nordic Noir",
        "picks": [
            {
                "title": title,
                "creator": "Peter Høeg",
                "translator": "",
                "release_year": 1992,
                "genres": ["Thriller"],
                "subgenre": "Nordic mystery",
                "description": "A glaciologist investigates a boy's death in Copenhagen.",
                "why_it_fits": "Sharp atmospheric procedural.",
                "vibe_tags": ["Wintry", "Taut"],
                "runtime_or_pages": "~450 pp.",
            }
            for title in (
                "Smilla's Sense of Snow",
                "Faceless Killers",
                "Jar City",
                "The Snowman",
            )
        ],
        "pivot_chips": ["Bleaker"],
    }
    usage_payload = {"input_tokens": 300, "output_tokens": 120, "cached_tokens": 0, "total_tokens": 420}

    with patch("app.picks_ai.call_agy_json", return_value=(fake_deal, usage_payload, "gemini-helium-medium")):
        res = admin_client.post(
            "/api/explore/start",
            json={"medium": "book", "genre": "Thriller", "verify_external": False},
        )
        assert res.status_code == 200

    # Admin can view /api/usage (JSON + CSV) and sees recorded tokens in me & app.by_user
    usage_res = admin_client.get("/api/usage")
    assert usage_res.status_code == 200
    body = usage_res.json()
    assert body["supported"] is True
    assert body["me"]["total_tokens"] == 420
    assert body["app"]["total_tokens"] == 420
    assert body["app"]["by_user"][0]["email"] == "admin@example.com"
    assert body["app"]["by_user"][0]["calls"] == 1

    csv_res = admin_client.get("/api/usage?format=csv")
    assert csv_res.status_code == 200
    assert "admin@example.com" in csv_res.text

    # Member sees their own meter via /api/usage (app is None), is denied CSV (403), and capped by member_monthly_token_limit (429)
    member_settings = make_settings(
        tmp_path,
        dev_bypass_email="member@example.com",
        member_emails=frozenset({"member@example.com"}),
        member_monthly_token_limit=500,
        app_monthly_token_limit=2000,
        gemini_api_key="test-key",
    )
    member_app = create_app(settings=member_settings)
    member_client = TestClient(member_app)
    mem_usage = member_client.get("/api/usage")
    assert mem_usage.status_code == 200
    assert mem_usage.json()["me"]["total_tokens"] == 0
    assert mem_usage.json()["app"] is None
    assert member_client.get("/api/usage?format=csv").status_code == 403

    db = PicksDB(member_settings.db_path)
    db.record_usage(
        "member@example.com",
        workflow="explore_start",
        model="gemini-helium",
        usage={"input_tokens": 400, "output_tokens": 200, "total_tokens": 600},
        auth_mode="api_key",
    )
    thr = member_client.post("/api/advisor/threads", json={"medium": "book"}).json()["thread"]

    assert (
        member_client.post(
            "/api/explore/start", json={"medium": "book", "verify_external": False}
        ).status_code
        == 429
    )
    assert (
        member_client.post(
            "/api/explore/refine", json={"trail_id": "trl_any", "verify_external": False}
        ).status_code
        == 429
    )
    assert (
        member_client.post(
            "/api/explore/deep-look", json={"medium": "book", "title": "Dune"}
        ).status_code
        == 429
    )
    assert (
        member_client.post(
            "/api/library/quick-add", json={"medium": "book", "title": "Dune", "verify_external": False}
        ).status_code
        == 429
    )
    assert (
        member_client.post(
            "/api/advisor/stream",
            json={"thread_id": thr["id"], "message": "Hi", "medium": "book"},
        ).status_code
        == 429
    )

    # App-wide monthly cap also enforces 429 on admin
    db.record_usage(
        "admin@example.com",
        workflow="explore_start",
        model="gemini-helium",
        usage={"input_tokens": 1200, "output_tokens": 400, "total_tokens": 1600},
        auth_mode="api_key",
    )
    assert (
        admin_client.post(
            "/api/explore/start", json={"medium": "book", "verify_external": False}
        ).status_code
        == 429
    )

    # USD budget limit also enforces 429 via toolbox_core.check_usage_budget
    usd_settings = make_settings(
        tmp_path / "usd",
        dev_bypass_email="admin@example.com",
        app_monthly_usd_limit=0.01,
        gemini_api_key="test-key",
    )
    usd_client = TestClient(create_app(settings=usd_settings))
    usd_db = PicksDB(usd_settings.db_path)
    usd_db.record_usage(
        "admin@example.com",
        workflow="explore_start",
        model="gemini-4-neon",
        usage={"input_tokens": 10_000, "output_tokens": 5_000, "total_tokens": 15_000},
        auth_mode="api_key",
    )
    assert (
        usd_client.post(
            "/api/explore/start", json={"medium": "book", "verify_external": False}
        ).status_code
        == 429
    )


def test_unified_settings_taste_notes_custom_hooks_and_advisor_prefs(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    # Write a broken custom_sync_hook.py first to verify error surfacing
    hook_file = data_dir / "custom_sync_hook.py"
    hook_file.write_text("raise RuntimeError('broken sync hook')\n", encoding="utf-8")

    seen_stream: dict[str, Any] = {}
    settings = make_settings(
        tmp_path,
        dev_bypass_email="admin@example.com",
        member_emails=frozenset({"member@example.com"}),
    )

    class _PrefRunner(PicksAgentRunner):
        async def stream_turn(self, **kwargs: Any):
            seen_stream.update(kwargs)
            yield {
                "type": "done",
                "clean_text": "Ok.",
                "proposals": [],
                "model": kwargs.get("model", ""),
                "steps": [],
            }

    app = create_app(settings=settings, agent_runner=_PrefRunner(settings))
    client = TestClient(app)

    # 1. GET /api/suite/settings exposes broken custom_sync_hook.py, data actions, symmetrical taste notes & deep links
    st = client.get("/api/suite/settings")
    assert st.status_code == 200
    payload = st.json()
    assert payload["app"]["key"] == "picks"
    assert payload["app"]["ai_notes"]["supported"] is False
    assert [f["key"] for f in payload["app"]["schema"]] == ["book_taste_notes", "movie_taste_notes"]
    assert [dl["action"] for dl in payload["app"]["deep_links"]] == ["import_csv", "external_sync"]
    assert all(dl.get("tab") != "taste" for dl in payload["app"]["deep_links"])
    assert payload["data_actions"]["print"] is True
    export_urls = {e["url"] for e in payload["data_actions"]["exports"]}
    assert "/api/export?format=json" in export_urls
    assert "/api/export?format=csv&medium=book" in export_urls
    assert "/api/export?format=csv&medium=movie" in export_urls
    hook_entries = payload["admin"]["custom_hooks"]
    assert hook_entries[0]["filename"] == "custom_sync_hook.py"
    assert hook_entries[0]["status"] == "error"
    assert "broken sync hook" in hook_entries[0]["error"]

    # 2. PATCH /api/suite/app-settings syncs both book & movie taste notes symmetrically to taste_profiles
    upd_app = client.patch(
        "/api/suite/app-settings",
        json={
            "values": {
                "book_taste_notes": "Tight procedural noir and history.",
                "movie_taste_notes": "1970s thrillers and Korean cinema.",
            },
        },
    )
    assert upd_app.status_code == 200
    assert upd_app.json()["values"]["book_taste_notes"] == "Tight procedural noir and history."
    assert upd_app.json()["values"]["movie_taste_notes"] == "1970s thrillers and Korean cinema."
    assert client.get("/api/taste?medium=book").json()["taste"]["notes"] == "Tight procedural noir and history."
    assert client.get("/api/taste?medium=movie").json()["taste"]["notes"] == "1970s thrillers and Korean cinema."
    # Legacy ai_notes patch is cleanly rejected when ai_notes_config={"supported": False}
    assert client.patch("/api/suite/app-settings", json={"ai_notes": "unsupported"}).status_code == 400

    # 3. PATCH /api/suite/settings persists timezone, ai_tier, and suite_ai_notes -> advisor receives them
    upd_suite = client.patch(
        "/api/suite/settings",
        json={
            "timezone_mode": "pinned",
            "timezone": "America/Chicago",
            "ai_tier": "fast",
            "suite_ai_notes": "Prefer concise bullet answers.",
        },
    )
    assert upd_suite.status_code == 200
    assert upd_suite.json()["suite_prefs"]["timezone"] == "America/Chicago"

    boot = client.get("/api/bootstrap").json()
    assert boot["suite_prefs"]["timezone_mode"] == "pinned"
    assert boot["suite_prefs"]["timezone"] == "America/Chicago"
    assert boot["suite_prefs"]["ai_tier"] == "fast"

    # Advisor turn picks up fast tier, suite_ai_notes, and pinned timezone
    stream = client.post("/api/advisor/stream", json={"message": "Quick rec?", "medium": "book"})
    assert stream.status_code == 200
    assert seen_stream.get("user_suite_notes") == "Prefer concise bullet answers."
    assert "helium" in str(seen_stream.get("model") or "")
    ctx = (Path(seen_stream["workspace_dir"]) / "taste_context.json").read_text(encoding="utf-8")
    assert "America/Chicago" in ctx

    # 4. Admin custom_prompt.md editing works for admin and is 403 for member
    p_put = client.put("/api/suite/admin/custom-prompt", json={"content": "Always mention runtime."})
    assert p_put.status_code == 200 and p_put.json()["exists"] is True
    assert (data_dir / "custom_prompt.md").read_text(encoding="utf-8") == "Always mention runtime."

    mem_client = TestClient(
        create_app(
            settings=make_settings(
                tmp_path,
                dev_bypass_email="member@example.com",
                member_emails=frozenset({"member@example.com"}),
            )
        )
    )
    assert mem_client.get("/api/suite/settings").json()["admin"] is None
    assert mem_client.put("/api/suite/admin/custom-prompt", json={"content": "nope"}).status_code == 403
