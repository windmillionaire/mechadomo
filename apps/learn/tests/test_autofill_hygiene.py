"""Toolbox contract, shared UI chassis, service worker precache, and persisted proposal tests."""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from conftest import APP_DIR, STATIC_DIR, attach_fake_memory, make_settings
from fastapi.testclient import TestClient

from app.agent_runner import LearnAgentRunner
from app.db import Database
from app.main import create_learn_app
from toolbox_core.testing import assert_toolbox_app_contract
from toolbox_core.ui import get_ui_version_hash


def _contract_settings(tmp_path: Path):
    return make_settings(
        tmp_path,
        wake_origin="https://wake.example.com",
        google_oauth_client_id="test-client-id.apps.googleusercontent.com",
        app_secret_key="learn-contract-test-secret-key-0123456789abcdef",
        member_emails=frozenset(),
        allowlist_file=tmp_path / "allowlist.json",
        base_domain="example.com",
    )


def test_learn_full_19_point_toolbox_contract() -> None:
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="learn",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
        strict_auth_csrf=True,
        strict_sqlite_chassis=True,
        strict_advisor_chassis=True,
        strict_multipart_uploads=True,
        strict_runtime_security=True,
        strict_settings_contract=True,
    )


def test_learn_shared_ui_chassis_static_versioning_and_sw(tmp_path: Path) -> None:
    cfg = _contract_settings(tmp_path)
    app = create_learn_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8190")

    ui_hash = get_ui_version_hash()

    # 1. Shared UI chassis assets serve 200 with immutable cache headers
    for asset in ("tokens.css", "base.css", "components.css", "advisor.css", "icons.svg", "ui.js"):
        resp = client.get(f"/_toolbox/ui/v/{ui_hash}/{asset}")
        assert resp.status_code == 200, f"Expected 200 for {asset}"
        assert "immutable" in resp.headers.get("cache-control", "")

    # 2. Index HTML injects toolbox-ui-base, Orchid accent, importmap, and hashed static URLs (zero ?v=)
    index_resp = client.get("/")
    assert index_resp.status_code == 200
    csp = index_resp.headers.get("Content-Security-Policy") or ""
    assert "https://cdn.jsdelivr.net" in csp
    assert "https://covers.openlibrary.org" in csp
    assert "https://archive.org" in csp
    assert "https://*.archive.org" in csp
    assert "https://*.ytimg.com" in csp
    assert "http://127.0.0.1:8191" in csp
    assert "http://localhost:8191" in csp
    html = index_resp.text
    assert f'content="/_toolbox/ui/v/{ui_hash}"' in html
    assert "#7c2d8f" in html and "#df9bf0" in html
    assert '<script type="importmap">' in html
    assert '"toolbox-ui"' in html
    assert "/static/v/" in html
    assert "?v=" not in html

    # Extract hashed app static URLs from rendered HTML and verify immutable caching
    match_css = re.search(r'href="(/static/v/[0-9a-f]+/styles\.css)"', html)
    match_js = re.search(r'src="(/static/v/[0-9a-f]+/app\.js)"', html)
    assert match_css is not None and match_js is not None
    for url in (match_css.group(1), match_js.group(1)):
        r = client.get(url)
        assert r.status_code == 200
        assert "immutable" in r.headers.get("cache-control", "")

    # 3. Generated /sw.js uses shared sw-runtime.js, preserves Learn offline media & lesson caching,
    #    and auto-precaches every split static JS/CSS asset (all serving HTTP 200)
    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert sw_resp.headers.get("service-worker-allowed") == "/"
    sw_js = sw_resp.text
    assert f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js" in sw_js
    assert "learn-media-v1" in sw_js
    assert "X-Learn-Offline-Cache" in sw_js
    assert "CLEAR_USER_CACHES" in sw_js

    precached_urls = re.findall(r'"(/(?:static|_toolbox/ui)/v/[^"]+)"', sw_js)
    assert precached_urls, "Expected precached asset URLs in /sw.js"
    assert not any(u.endswith("/sw-extra.js") for u in precached_urls)
    for js_file in sorted(STATIC_DIR.rglob("*.js")):
        if js_file.name in {"sw.js", "sw-extra.js"}:
            continue
        rel = js_file.relative_to(STATIC_DIR).as_posix()
        assert any(u.endswith(f"/{rel}") for u in precached_urls), f"{rel} missing from /sw.js precache"
    for asset_url in sorted(set(precached_urls)):
        asset_resp = client.get(asset_url)
        assert asset_resp.status_code == 200, f"Precached asset {asset_url} returned {asset_resp.status_code}"


def test_learn_strict_401_bootstrap_and_agent_runner_feedback(tmp_path: Path) -> None:
    cfg = _contract_settings(tmp_path)
    app = create_learn_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8190")

    # Unauthenticated bootstrap routes MUST return strict 401 and never leak suite
    for endpoint in ("/api/bootstrap", "/api/me"):
        r = client.get(endpoint)
        assert r.status_code == 401
        assert "suite" not in r.text

    # Unauthenticated /api/public-config returns safe client config only
    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    pub_json = pub.json()
    assert pub_json["google_oauth_client_id"] == cfg.google_oauth_client_id
    assert pub_json["dev_bypass_enabled"] is True
    assert "user" not in pub_json and "suite" not in pub_json

    # Authenticated /api/bootstrap returns canonical envelope
    assert client.post("/api/auth/dev").status_code == 200
    boot = client.get("/api/bootstrap")
    assert boot.status_code == 200
    data = boot.json()
    assert data["authenticated"] is True
    assert data["user"]["email"] == "admin@example.com"
    assert "suite" in data
    assert "capabilities" in data
    assert data["ui_version"] == get_ui_version_hash()

    # LearnAgentRunner restores toolbox-feedback, custom_prompt.md, and manifest wiring
    runner = LearnAgentRunner(cfg)
    assert runner.enable_feedback is True
    assert runner.inject_custom_prompt is True
    assert runner.write_manifest is True
    assert runner.proposal_fence_tag == "learn-proposal"


def test_learn_persisted_proposals_batch_dismiss_and_10s_undo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.learn_ai as learn_ai_mod

    cfg = _contract_settings(tmp_path)

    class _FakeRunner(LearnAgentRunner):
        async def stream_turn(self, **_kwargs: Any) -> AsyncIterator[dict[str, Any]]:
            # Emit 3 proposals (including one omitting "title" to verify title synthesis)
            yield {"type": "status", "status": "running", "message": "Thinking..."}
            yield {"type": "text_delta", "text": "Here are two flashcards and a book recommendation."}
            raw = (
                "Here are two flashcards and a book recommendation.\n\n"
                "```learn-proposal\n"
                + json.dumps(
                    {
                        "action": "add_card",
                        "summary": "Core principle of Noether's theorem",
                        "payload": {
                            "front": "What does Noether's theorem connect?",
                            "back": "Every differentiable symmetry corresponds to a conservation law.",
                            "hint": "Symmetry -> Conservation",
                        },
                    }
                )
                + "\n```\n\n"
                "```learn-proposal\n"
                + json.dumps(
                    {
                        "title": "Save Ways of Seeing",
                        "action": "save_shelf_item",
                        "summary": "Classic art criticism essay",
                        "payload": {
                            "kind": "book",
                            "title": "Ways of Seeing",
                            "creator": "John Berger",
                            "why": "Sharp framing analysis",
                        },
                    }
                )
                + "\n```\n\n"
                "```learn-proposal\n"
                + json.dumps(
                    {
                        "title": "Branch into Parmigianino",
                        "action": "branch_lesson",
                        "summary": "Explore court patronage in Parma",
                        "payload": {
                            "title": "Parmigianino",
                            "domain_key": "art",
                        },
                    }
                )
                + "\n```"
            )
            from toolbox_core.proposals import extract_proposals_from_text

            clean, props, malformed = extract_proposals_from_text(raw, "learn-proposal")
            yield {"type": "proposals", "items": props, "malformed": malformed, "count": len(props)}
            yield {
                "type": "done",
                "clean_text": clean,
                "content": clean,
                "raw_text": raw,
                "proposals": props,
                "malformed_proposals": malformed,
                "conversation_id": "conv_test_1",
                "model": "gemini-helium-medium",
                "auth_mode": "subscription",
                "steps": [],
                "usage": {},
            }

    app = create_learn_app(cfg, proposal_undo_window_seconds=10.0, agent_runner=_FakeRunner(cfg))
    fake_mem = attach_fake_memory(app)
    client = TestClient(app, base_url="http://127.0.0.1:8190")
    assert client.post("/api/auth/dev").status_code == 200

    lsn = client.post("/api/lessons", json={"topic": "Noether's Theorem", "domain_key": "physics"}).json()["lesson"]
    # Missing thread lookups return 404 without creating phantom rows
    assert client.get("/api/advisor/threads/thr_missing").status_code == 404
    assert client.get("/api/advisor/threads/thr_missing/messages").status_code == 404
    assert client.get("/api/advisor/threads").json()["threads"] == []
    thread = client.post("/api/advisor/threads", json={"lesson_id": lsn["id"], "title": "Physics"}).json()["thread"]

    # 1. Stream chat turn and verify clean prose + structured proposals persisted in DB (zero raw fences)
    with client.stream(
        "POST",
        "/api/advisor/stream",
        json={"thread_id": thread["id"], "message": "Give me cards, a book, and a branch", "lesson_id": lsn["id"]},
    ) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert '"type": "done"' in body
    assert '"artifacts":' in body
    assert '"artifact_token":' in body
    assert '"artifact_origin":' in body

    fetched = client.get(f"/api/advisor/threads/{thread['id']}").json()["thread"]
    assistant_msgs = [m for m in fetched["messages"] if m["role"] == "assistant"]
    assert len(assistant_msgs) == 1
    msg = assistant_msgs[0]
    assert "```learn-proposal" not in msg["content"]
    assert len(msg["proposals"]) == 3
    p_card, p_shelf, p_branch = msg["proposals"]
    assert p_card["title"]  # synthesized automatically even when omitted by LLM
    assert p_card["status"] == "pending"

    # 2. Batch Apply card + shelf, verify both created and persisted as "applied"
    batch_res = client.post(
        "/api/advisor/proposals/batch-apply",
        json={"proposal_ids": [p_card["id"], p_shelf["id"]], "lesson_id": lsn["id"]},
    )
    assert batch_res.status_code == 200
    assert batch_res.json()["count"] == 2
    assert len(fake_mem.list_source_cards("admin@example.com", source_app="learn")) == 1
    assert len(client.get("/api/atlas").json()["shelf"]) == 1

    # 3. Compensating Undo within 10s deletes both the created card and shelf item
    undo_card = client.post("/api/advisor/proposals/undo", json={"proposal_id": p_card["id"]})
    assert undo_card.status_code == 200
    assert undo_card.json()["proposal"]["status"] == "undone"
    assert fake_mem.list_source_cards("admin@example.com", source_app="learn") == []

    undo_shelf = client.post("/api/advisor/proposals/undo", json={"proposal_id": p_shelf["id"]})
    assert undo_shelf.status_code == 200
    assert undo_shelf.json()["proposal"]["status"] == "undone"
    assert client.get("/api/atlas").json()["shelf"] == []

    # 4. Dismiss remaining branch proposal and verify persisted status
    dis = client.post("/api/advisor/proposals/dismiss", json={"proposal_id": p_branch["id"]})
    assert dis.status_code == 200
    assert dis.json()["count"] == 1
    reloaded = client.get(f"/api/advisor/threads/{thread['id']}").json()["thread"]
    statuses = {p["id"]: p["status"] for p in reloaded["messages"][-1]["proposals"]}
    assert statuses[p_card["id"]] == "undone"
    assert statuses[p_shelf["id"]] == "undone"
    assert statuses[p_branch["id"]] == "dismissed"

    # 5. Apply + Undo for generate_illustration
    fake_png = b"\x89PNG\r\n\x1a\nfake-image-bytes"
    monkeypatch.setattr(
        learn_ai_mod,
        "generate_static_illustration",
        lambda *_a, **_kw: (fake_png, "image/png", "Test diagram", {}, "gemini-image"),
    )
    gen_res = client.post(
        "/api/advisor/proposals/apply",
        json={
            "action": "generate_illustration",
            "lesson_id": lsn["id"],
            "payload": {"prompt": "Symmetry diagram", "style": "diagram"},
        },
    )
    assert gen_res.status_code == 200
    gen_body = gen_res.json()
    assert gen_body["undoable"] is True
    gen_pid = gen_body["proposal"]["id"]
    media_url = gen_body["media"]["url"]
    assert client.get(media_url).status_code == 200

    undo_gen = client.post("/api/advisor/proposals/undo", json={"proposal_id": gen_pid})
    assert undo_gen.status_code == 200
    assert undo_gen.json()["proposal"]["status"] == "undone"
    assert client.get(media_url).status_code == 404

    # 6. Expired Undo window returns 409
    short_app = create_learn_app(cfg, proposal_undo_window_seconds=0.05)
    attach_fake_memory(short_app, fake_mem)
    short_client = TestClient(short_app, base_url="http://127.0.0.1:8190")
    assert short_client.post("/api/auth/dev").status_code == 200
    applied_short = short_client.post(
        "/api/advisor/proposals/apply",
        json={
            "action": "add_card",
            "payload": {"front": "Short window Q", "back": "Short window A"},
        },
    ).json()
    time.sleep(0.08)
    expired = short_client.post(
        "/api/advisor/proposals/undo",
        json={"proposal_id": applied_short["proposal"]["id"]},
    )
    assert expired.status_code == 409

    # 7. Legacy DB rows containing raw learn-proposal markdown fences normalize cleanly on read
    db = Database(cfg.db_path)
    user_id = client.get("/api/bootstrap").json()["user"]["id"]
    legacy_raw = (
        "Legacy text.\n```learn-proposal\n"
        '{"action": "add_card", "payload": {"front": "Legacy Q", "back": "Legacy A"}}\n```'
    )
    db.add_advisor_message(user_id, thread["id"], role="assistant", content=legacy_raw)
    migrated_thread = client.get(f"/api/advisor/threads/{thread['id']}").json()["thread"]
    legacy_msg = migrated_thread["messages"][-1]
    assert "```learn-proposal" not in legacy_msg["content"]
    assert len(legacy_msg["proposals"]) == 1
    assert legacy_msg["proposals"][0]["title"]


def test_learn_unified_settings_custom_domains_and_usage(tmp_path: Path) -> None:
    cfg = _contract_settings(tmp_path)
    (cfg.data_dir / "custom_domains.json").write_text(
        json.dumps([{"key": "typography", "name": "Typography", "blurb": "Letterforms"}]),
        encoding="utf-8",
    )
    app = create_learn_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8190")
    assert client.post("/api/auth/dev").status_code == 200

    # Bootstrap omits dead models payload and exposes suite_prefs cleanly
    boot = client.get("/api/bootstrap").json()
    assert "suite_prefs" in boot
    assert "models" not in boot
    assert "fast_mode" not in boot["preferences"]

    # GET /api/suite/settings exposes deep_link open-domains, export, usage, custom_domains.json (no fast_mode no-op)
    res = client.get("/api/suite/settings")
    assert res.status_code == 200
    data = res.json()
    assert data["app"]["key"] == "learn"
    assert data["app"]["schema"] == []
    assert "fast_mode" not in data["app"]["values"]
    assert any(dl.get("action") == "open-domains" for dl in data["app"]["deep_links"])
    assert any(e["url"] == "/api/export" for e in data["data_actions"]["exports"])
    assert data["usage"]["supported"] is True
    assert data["admin"] is not None
    hooks = data["admin"]["custom_hooks"]
    assert any(h["filename"] == "custom_domains.json" and h["status"] == "ok" for h in hooks)

    # PATCH /api/suite/app-settings persists ai_notes cleanly
    patched = client.patch(
        "/api/suite/app-settings",
        json={"values": {}, "ai_notes": "Use concrete historical examples."},
    )
    assert patched.status_code == 200
    assert patched.json()["ai_notes"] == "Use concrete historical examples."

    # GET /api/usage returns standardized payload & CSV for admin
    usage_res = client.get("/api/usage")
    assert usage_res.status_code == 200
    usage_json = usage_res.json()
    assert usage_json["supported"] is True
    assert "me" in usage_json and "app" in usage_json
    csv_res = client.get("/api/usage?format=csv")
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]

    # Malformed custom_domains.json surfaces as error in custom_hooks
    (cfg.data_dir / "custom_domains.json").write_text("{not valid json", encoding="utf-8")
    err_settings = client.get("/api/suite/settings").json()
    err_hooks = err_settings["admin"]["custom_hooks"]
    assert any(h["filename"] == "custom_domains.json" and h["status"] == "error" for h in err_hooks)
