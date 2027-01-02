"""Auth, bootstrap, public-config parity, PWA shell/SW precaching, presets, CSRF, and sandbox isolation tests."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.agent_runner import DockerAgyRunner, LanguageAgentRunner
from app.config import derive_suite_app_url, get_suite_apps_for_user
from app.main import create_language_app
from tests.conftest import (
    FakeAudioCoach,
    FakeRunner,
    FakeTTS,
    FakeYouTube,
    make_settings,
    signed_in_client,
)
from toolbox_core.agent_runner import ToolboxAgentRunner


def test_auth_suite_switcher_and_starter_seeding_with_opt_in_presets(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    anon = TestClient(create_language_app(settings))
    for auth_path in ("/api/bootstrap", "/api/me"):
        resp = anon.get(auth_path)
        assert resp.status_code == 401
        assert "suite" not in resp.text

    client, _, _ = signed_in_client(tmp_path)
    assert client.get("/healthz").json()["ok"] is True

    # Default first-login profile is neutral General Travel Spanish (no personal bio)
    me = client.get("/api/bootstrap").json()
    assert me["authenticated"] is True
    assert me["profile"]["preset_key"] == "spanish_travel"
    assert me["profile"]["spoken_dialect"] == "es-MX"
    assert me["profile"]["listening_dialect"] == "es-MX"
    assert me["profile"]["secondary_lang"] == ""
    assert "california" not in (me["profile"]["notes"] or "").lower()

    suite_keys = [a["key"] for a in me["suite"]["suite_apps"]]
    assert "language" in suite_keys
    assert "study" in suite_keys
    assert me["capabilities"]["memory"] is True

    # Retired local review & card routes return 404
    assert client.get("/api/review/queue").status_code == 404
    assert client.get("/api/cards").status_code == 404

    # Default starter cards were pushed to Memory for the default Spanish profile
    es_refs = client.get(f"/api/memory/refs?source_id={me['profile']['id']}").json()["cards"]
    assert len(es_refs) >= 15
    es_tags = {t for c in es_refs for t in (c.get("tags") or [])}
    assert {"Cafés & Dining", "Transit & Directions", "Shopping & Everyday"}.issubset(es_tags)

    # Opt-in Barcelona preset pushes Spain/Catalan cards to Memory cleanly
    bcn_resp = client.post("/api/profiles", json={"preset_key": "barcelona_from_mx"})
    assert bcn_resp.status_code == 200
    bcn = bcn_resp.json()["profile"]
    assert bcn["preset_key"] == "barcelona_from_mx"
    assert bcn["spoken_dialect"] == "es-MX"
    assert bcn["listening_dialect"] == "es-ES"
    assert bcn["secondary_lang"] == "ca"
    assert "california" not in (bcn["notes"] or "").lower()
    assert bcn["card_count"] >= 30
    bcn_refs = client.get(f"/api/memory/refs?source_id={bcn['id']}").json()["cards"]
    bcn_tags = {t for c in bcn_refs for t in (c.get("tags") or [])}
    assert {"Ordering & Tapas", "Spain Ear & Vocab Swaps", "Catalan Signs & Greetings"}.issubset(bcn_tags)

    # French and Japanese presets push starter cards to Memory (>=10 cards) and seed >=3 drills locally
    for preset_key, expected_lang in (("french_travel", "fr"), ("japanese_travel", "ja")):
        pr = client.post("/api/profiles", json={"preset_key": preset_key})
        assert pr.status_code == 200
        prof = pr.json()["profile"]
        assert prof["target_lang"] == expected_lang
        assert prof["card_count"] >= 10
        drills = client.get("/api/speak/drills").json()["drills"]
        assert len(drills) >= 3


def test_public_config_endpoint_dev_login_alias_and_custom_profile_video_queries(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, youtube_api_key="yt-custom-key")
    yt = FakeYouTube(settings)
    app = create_language_app(
        settings,
        audio_coach=FakeAudioCoach(settings),
        tts_client=FakeTTS(settings),
        youtube_curator=yt,
        runner=FakeRunner(),  # type: ignore[arg-type]
    )
    client = TestClient(app)

    # Single deduplicated GET /api/public-config serving full baseline payload
    pub_routes = [
        r
        for r in app.router.routes
        if isinstance(r, APIRoute) and r.path == "/api/public-config" and "GET" in (r.methods or set())
    ]
    assert len(pub_routes) == 1

    # /api/public-config replaces /api/config (Cloudflare WAF compatibility)
    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    pub_data = pub.json()
    assert pub_data["app"] == "language-lab"
    assert pub_data["app_key"] == "language"
    assert pub_data["app_name"] == "Language Lab"
    assert pub_data["dev_bypass_enabled"] is True
    assert pub_data["dev_bypass_active"] is True
    for field in (
        "tagline",
        "google_oauth_client_id",
        "sentry_frontend_dsn",
        "sentry_environment",
        "sentry_release",
    ):
        assert field in pub_data
    assert client.get("/api/config").status_code == 404

    # OpenAPI / Swagger / ReDoc endpoints are locked down
    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(doc_path).status_code == 404

    # Proxied non-loopback requests cannot see or invoke dev login
    proxied_pub = client.get("/api/public-config", headers={"CF-Connecting-IP": "203.0.113.10"}).json()
    assert proxied_pub["dev_bypass_active"] is False
    assert proxied_pub["dev_bypass_enabled"] is False
    assert client.post("/api/auth/dev", headers={"CF-Connecting-IP": "203.0.113.10"}).status_code == 403
    assert client.post("/api/auth/dev", headers={"X-Forwarded-For": "203.0.113.10"}).status_code == 403
    assert client.post("/api/auth/dev-login").status_code == 404

    # Canonical /api/auth/dev works locally
    assert client.post("/api/auth/dev").status_code == 200

    # Oversized multipart upload returns 413 cleanly without buffering entire payload
    oversized = client.post(
        "/api/speak/evaluate",
        headers={
            "Content-Type": "multipart/form-data; boundary=----tbcap",
            "Content-Length": str(50 * 1024 * 1024),
        },
        content=b"",
    )
    assert oversized.status_code == 413

    # Create a custom German profile (preset_key == "custom")
    created = client.post(
        "/api/profiles",
        json={
            "preset_key": "custom",
            "name": "German — Berlin Trip",
            "target_lang": "de",
            "spoken_dialect": "de-DE",
            "listening_dialect": "de-DE",
            "cefr_level": "B1",
            "goal_title": "Berlin Trip",
            "interests": ["bakeries", "train travel"],
        },
    )
    assert created.status_code == 200
    prof = created.json()["profile"]
    assert prof["preset_key"] == "custom"
    assert prof["target_lang"] == "de"

    # /api/videos must NOT fall back to Barcelona Spanish queries
    vids = client.get("/api/videos").json()
    queries = vids["suggested_queries"]
    assert len(queries) >= 2
    assert all(q["lang"] == "de" and q["region"] == "DE" for q in queries)
    assert all("barcelona" not in q["query"].lower() and "tapas" not in q["query"].lower() for q in queries)
    assert any("german" in q["query"].lower() and "berlin trip" in q["query"].lower() for q in queries)
    assert any("bakeries" in q["query"].lower() for q in queries)

    # /api/videos/curate with empty query uses the custom profile's language, region, and query
    cur = client.post("/api/videos/curate", json={})
    assert cur.status_code == 200
    assert len(yt.search_calls) == 1
    call = yt.search_calls[0]
    assert call["relevance_language"] == "de"
    assert call["region_code"] == "DE"
    assert "german" in call["query"].lower()
    assert "barcelona" not in call["query"].lower()


def test_custom_prompt_override_suite_modes_csrf_and_sandbox_isolation(tmp_path: Path, monkeypatch) -> None:
    # 1. Suite switcher works in base_domain (no wake_origin) and local modes
    assert derive_suite_app_url("", "language", base_domain="example.org") == "https://language.example.org"
    assert derive_suite_app_url("", "language") == "http://127.0.0.1:8140"

    settings = replace(
        make_settings(tmp_path),
        wake_origin="",
        base_domain="example.org",
        admin_auth_mode="antigravity",
    )
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "custom_prompt.md").write_text(
        "Prefer colloquial Catalan street signs alongside Mexican Spanish.",
        encoding="utf-8",
    )

    no_wake = get_suite_apps_for_user(
        "learner@example.com",
        settings.allowlist_file,
        "",
        "language",
        base_domain="example.org",
    )
    assert no_wake["wake_origin"] == ""
    assert any(a["url"] == "https://language.example.org" and a["current"] for a in no_wake["suite_apps"])

    runner = FakeRunner()
    app = create_language_app(
        settings,
        audio_coach=FakeAudioCoach(settings),
        tts_client=FakeTTS(settings),
        youtube_curator=FakeYouTube(settings),
        runner=runner,  # type: ignore[arg-type]
    )
    client = TestClient(app)
    assert client.post("/api/auth/dev").status_code == 200

    # Cross-origin mutation rejected by Origin CSRF middleware
    bad_csrf = client.post(
        "/api/cards",
        json={"front": "Hello", "back": "Hola"},
        headers={"Origin": "https://evil.example"},
    )
    assert bad_csrf.status_code == 403

    # /api/bootstrap exposes empty wake_origin with valid domain URLs
    me = client.get("/api/bootstrap").json()
    assert me["suite"]["wake_origin"] == ""
    assert any(a["url"] == "https://study.example.org" for a in me["suite"]["suite_apps"])

    # Tutor turn appends data/custom_prompt.md into workspace AGENTS.md & turn prompt, passes active_tab
    threads = client.get("/api/tutor/threads").json()["threads"]
    tid = threads[0]["id"]
    with client.stream(
        "POST",
        "/api/tutor/stream",
        json={"thread_id": tid, "message": "Give me café phrases", "active_tab": "speak"},
    ) as resp:
        assert resp.status_code == 200
        _ = "".join(resp.iter_text())

    assert len(runner.turn_calls) == 1
    turn_call = runner.turn_calls[0]
    assert "Prefer colloquial Catalan street signs alongside Mexican Spanish." in turn_call["prompt"]
    assert turn_call["active_tab"] == "speak"
    agents_md = (turn_call["workspace_dir"] / "AGENTS.md").read_text(encoding="utf-8")
    assert "Prefer colloquial Catalan street signs alongside Mexican Spanish." in agents_md

    # 2. DockerAgyRunner isolates admin OAuth dir and respects env resource overrides
    src_admin = settings.admin_gemini_dir
    assert src_admin is not None
    (src_admin / "antigravity-cli").mkdir(parents=True)
    (src_admin / "antigravity-cli" / "antigravity-oauth-token-unified").write_text("tok", encoding="utf-8")
    (src_admin / "conversation_summaries.db").write_text("sqlite-lock", encoding="utf-8")
    monkeypatch.setenv("TOOLBOX_SANDBOX_MEMORY", "3g")
    real_runner = DockerAgyRunner(settings)
    cmd, env_file, auth_mode = real_runner._build_docker_cmd(
        container_name="app-run-language-test",
        user_id="usr_1",
        user_role="admin",
        workspace_dir=settings.user_workspace_dir("usr_1"),
        prompt="hola",
        model="gemini-4-neon-medium",
        effort="medium",
    )
    assert env_file is None
    assert auth_mode == "subscription"
    assert "wake-hub.keep-awake=true" in cmd
    assert "--memory=3g" in cmd
    iso_dir = settings.users_dir / "usr_1" / "gemini-state" / "admin"
    assert f"{iso_dir}:/home/student/.gemini" in cmd
    assert f"{src_admin}:/home/student/.gemini" not in cmd
    assert (iso_dir / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
    assert not (iso_dir / "conversation_summaries.db").exists()


def test_shared_ui_chassis_versioned_assets_sw_and_bootstrap(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    runner = LanguageAgentRunner(settings)
    assert isinstance(runner, ToolboxAgentRunner)
    assert runner.enable_feedback is True
    assert runner.inject_custom_prompt is True
    assert runner.write_manifest is True
    assert runner.proposal_fence_tag == "language-proposal"

    client, _, _ = signed_in_client(tmp_path)

    # 1. Index HTML wires /_toolbox/ui/v/<hash>/, importmap, Ochre Bronze accent, and versioned /static/v/
    index_resp = client.get("/")
    assert index_resp.status_code == 200
    html_text = index_resp.text
    assert "/_toolbox/ui/v/" in html_text
    assert '<script type="importmap">' in html_text
    idx_resp = client.get("/")
    assert idx_resp.status_code == 200
    assert idx_resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert '<meta name="mobile-web-app-capable" content="yes">' in html_text
    assert '<meta name="apple-mobile-web-app-capable" content="yes">' in html_text
    csp = idx_resp.headers.get("Content-Security-Policy") or ""
    assert "https://www.youtube.com" in csp
    assert "https://*.ytimg.com" in csp
    assert "https://www.youtube-nocookie.com" in csp
    assert "media-src 'self' blob:" in csp

    assert '"toolbox-ui"' in html_text
    assert "#8f510c" in html_text
    assert "?v=" not in html_text

    ui_match = re.search(r"/_toolbox/ui/v/([0-9a-f]+)/tokens\.css", html_text)
    assert ui_match is not None
    ui_hash = ui_match.group(1)

    for asset in ("ui.js", "icons.svg", "tokens.css", "components.css", "advisor.css"):
        r = client.get(f"/_toolbox/ui/v/{ui_hash}/{asset}")
        assert r.status_code == 200
        assert "immutable" in r.headers.get("cache-control", "")

    static_match = re.search(r"/static/v/([0-9a-f]+)/styles\.css", html_text)
    assert static_match is not None
    r_css = client.get(static_match.group(0))
    assert r_css.status_code == 200
    assert "immutable" in r_css.headers.get("cache-control", "")

    # 2. Service worker imports sw-runtime.js + auto-precaches all split static JS/CSS modules
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert "no-cache" in sw.headers.get("cache-control", "")
    assert f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js" in sw.text

    sw_cfg_match = re.search(r"self\.__TOOLBOX_SW__\s*=\s*(\{[\s\S]*?\});", sw.text)
    assert sw_cfg_match is not None
    sw_cfg = json.loads(sw_cfg_match.group(1))
    precached = sw_cfg["extraPrecache"]
    assert any(u.endswith("/js/advisor.js") for u in precached)
    assert any(u.endswith("/js/views/speak.js") for u in precached)
    assert any(u.endswith("/js/views/watch.js") for u in precached)
    assert any(u.endswith("/js/views/profile.js") for u in precached)
    assert not any(u.endswith("/js/views/review.js") for u in precached)
    for asset_url in precached:
        r_asset = client.get(asset_url)
        assert r_asset.status_code == 200, f"Precached asset returned {r_asset.status_code}: {asset_url}"

    sw_rt = client.get(f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js")
    assert sw_rt.status_code == 200
    assert "530" in sw_rt.text
    assert "opaqueredirect" in sw_rt.text
    assert "CLEAR_USER_CACHES" in sw_rt.text

    # 3. Authenticated /api/bootstrap and /api/me expose canonical envelope + profile
    for path in ("/api/bootstrap", "/api/me"):
        r = client.get(path)
        assert r.status_code == 200
        body = r.json()
        assert body["authenticated"] is True
        assert body["user"]["email"] == "learner@example.com"
        assert body["profile"]["preset_key"] == "spanish_travel"
        assert "suite" in body


def test_unified_settings_agents_md_preservation_and_accent_mode_mapping(tmp_path: Path) -> None:
    from app.prompts import export_tutor_workspace
    from toolbox_core.overrides import DEFAULT_USER_NOTES_MARKER

    # 1. export_tutor_workspace preserves user notes below <!-- toolbox:user-notes -->
    ws = tmp_path / "ws_preserve"
    export_tutor_workspace(
        ws,
        profile={"name": "Spanish"},
        trouble_spots=[],
        review_stats={},
        recent_speaking=[],
        recent_videos=[],
        custom_prompt="Initial prompt.",
    )
    agents_file = ws / "AGENTS.md"
    initial_md = agents_file.read_text(encoding="utf-8")
    assert DEFAULT_USER_NOTES_MARKER in initial_md
    agents_file.write_text(
        f"{initial_md.rstrip()}\n\nKeep my personal idioms list intact!\n",
        encoding="utf-8",
    )
    export_tutor_workspace(
        ws,
        profile={"name": "Spanish"},
        trouble_spots=[],
        review_stats={},
        recent_speaking=[],
        recent_videos=[],
        custom_prompt="Updated prompt.",
    )
    merged_md = agents_file.read_text(encoding="utf-8")
    assert "Updated prompt." in merged_md
    assert "Keep my personal idioms list intact!" in merged_md

    # 2. Unified Settings API, SuitePrefs, accent_mode deep/fast + legacy neon mapping, deep links & usage
    client, _, _ = signed_in_client(tmp_path)
    boot = client.get("/api/bootstrap").json()
    assert "suite_prefs" in boot
    assert boot["user"]["accent_mode"] == "deep"

    settings_resp = client.get("/api/suite/settings")
    assert settings_resp.status_code == 200
    sdata = settings_resp.json()
    assert sdata["app"]["key"] == "language"
    assert sdata["app"]["values"]["accent_mode"] == "deep"
    assert any(dl["tab"] == "profile" for dl in sdata["app"]["deep_links"])
    assert not any(dl["tab"] == "review" for dl in sdata["app"]["deep_links"])
    assert any("/api/export?format=json" in a["url"] for a in sdata["data_actions"]["exports"])
    assert sdata["data_actions"]["print"] is False

    # Switch accent_mode via unified app-settings endpoint (and verify legacy 'neon' maps to 'deep')
    p_fast = client.patch("/api/suite/app-settings", json={"values": {"accent_mode": "fast"}})
    assert p_fast.status_code == 200
    assert p_fast.json()["values"]["accent_mode"] == "fast"
    assert client.get("/api/bootstrap").json()["user"]["accent_mode"] == "fast"

    p_legacy = client.patch("/api/suite/app-settings", json={"values": {"accent_mode": "neon"}})
    assert p_legacy.status_code == 200
    assert p_legacy.json()["values"]["accent_mode"] == "deep"

    # Update suite_prefs (timezone_mode, ai_tier, suite_ai_notes) and verify bootstrap reflects them
    p_suite = client.patch(
        "/api/suite/settings",
        json={
            "timezone_mode": "pinned",
            "timezone": "Europe/Madrid",
            "ai_tier": "deep",
            "suite_ai_notes": "Focus on conversational rhythm.",
        },
    )
    assert p_suite.status_code == 200
    assert p_suite.json()["suite_prefs"]["suite_ai_notes"] == "Focus on conversational rhythm."
    prefs = client.get("/api/bootstrap").json()["suite_prefs"]
    assert prefs["timezone_mode"] == "pinned"
    assert prefs["timezone"] == "Europe/Madrid"
    assert prefs["ai_tier"] == "deep"

    # Admin custom prompt editing works
    p_prompt = client.put(
        "/api/suite/admin/custom-prompt",
        json={"content": "Use rioplatense examples occasionally."},
    )
    assert p_prompt.status_code == 200
    assert p_prompt.json()["exists"] is True

    # Canonical usage endpoint returns standardized envelope & CSV for admin (legacy alias removed)
    u = client.get("/api/usage")
    assert u.status_code == 200
    ub = u.json()
    assert ub["supported"] is True
    assert "me" in ub and "app" in ub
    assert client.get("/api/admin/usage").status_code == 404
    csv_resp = client.get("/api/usage?format=csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers.get("content-type", "")
