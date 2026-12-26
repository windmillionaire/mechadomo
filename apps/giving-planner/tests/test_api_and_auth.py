from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_giving_app
from app.prompts import StreamingProposalSanitizer, extract_proposals_from_response


def _make_app(tmp_path: Path, *, internal_token: str = "bridge-secret-123") -> TestClient:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / "giving.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}),
        encoding="utf-8",
    )
    (al_dir / "portfolio.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    settings = Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        giving_origin="http://127.0.0.1:8150",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-giving-0123456789abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key="",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-medium",
        admin_default_effort="medium",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "run" / "last-active",
        dev_bypass_email="alice@example.com",
        internal_context_token=internal_token,
        allowlist_file=al_dir / "giving.json",
    )
    return TestClient(create_giving_app(settings))


def test_healthz_auth_suite_switcher_and_internal_bridge_security(tmp_path: Path) -> None:
    client = _make_app(tmp_path)
    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/api/me").status_code == 401

    login = client.post("/api/auth/dev-login")
    assert login.status_code == 200
    body = login.json()
    assert body["user"]["email"] == "alice@example.com"
    suite_keys = [a["key"] for a in body["suite"]["suite_apps"]]
    assert suite_keys == ["portfolio", "giving"]

    # Internal bridge security: reject missing/bad tokens and reject Cloudflare proxy headers
    assert client.get("/internal/context", params={"email": "alice@example.com"}).status_code == 403
    assert (
        client.get(
            "/internal/context",
            params={"email": "alice@example.com"},
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/internal/context",
            params={"email": "alice@example.com"},
            headers={"Authorization": "Bearer bridge-secret-123", "cf-connecting-ip": "1.2.3.4"},
        ).status_code
        == 403
    )
    ok_bridge = client.get(
        "/internal/context",
        params={"email": "alice@example.com"},
        headers={"Authorization": "Bearer bridge-secret-123"},
    )
    assert ok_bridge.status_code == 200
    assert ok_bridge.json()["found"] is True


def test_multifile_schwab_import_backfill_audits_and_slates(tmp_path: Path) -> None:
    client = _make_app(tmp_path)
    assert client.post("/api/auth/dev-login").status_code == 200

    grants_csv = (
        b"Requested Date,Status,Charity Name,Amount,Submitted By\n"
        b'12/01/2026,Approved,Meridian Health Fund,"$500.00",Alex Donor\n'
        b'11/01/2026,Approved,Meridian Health Fund,"$500.00",Alex Donor\n'
        b"\nGrant History for account ...000 as of 12/24/2026 20:04:27\n"
    )
    contribs_csv = (
        b"Requested Date,Status,Asset Source,Quantity,Symbol,Asset Description,Asset Type,Fair Market Value,Attributed to\n"
        b'01/01/2001,Complete,Journal,15,ACME,ACME CORP,Security,"$4,957.71",Alex Donor\n'
        b"\nContribution History for account ...000 as of 12/24/2026 20:03:58\n"
    )
    positions_csv = (
        b'"Positions for account DAF ...000 as of 11:04 PM ET, 2026/12/24"\n\n'
        b'"Symbol","Description","Mkt Val (Market Value)","Price","Qty (Quantity)","Day Chng %","Day Chng $","Asset Type",\n'
        b'"SCBP1","TOTAL MARKET EQUITY INDEX POOL","$19,500.00","70.00","278.57","0.5%","$90.00","Mutual Fund",\n'
        b'"Positions Total","","$19,500.00","--","--","0.5%","$90.00","--",\n'
    )

    # 1. Preview all 3 files simultaneously
    prev = client.post(
        "/api/import/preview",
        files=[
            ("files", ("grants.csv", grants_csv, "text/csv")),
            ("files", ("contribs.csv", contribs_csv, "text/csv")),
            ("files", ("positions.csv", positions_csv, "text/csv")),
        ],
    )
    assert prev.status_code == 200
    fprev = prev.json()["files"]
    assert len(fprev) == 3
    assert fprev[0]["new_grants_count"] == 2
    assert fprev[1]["new_contributions_count"] == 1
    assert fprev[1]["estimated_date_count"] == 1
    assert fprev[2]["checkpoint"]["balance_usd"] == 19500.0

    # 2. Commit all 3 files
    comm = client.post(
        "/api/import/commit",
        files=[
            ("files", ("grants.csv", grants_csv, "text/csv")),
            ("files", ("contribs.csv", contribs_csv, "text/csv")),
            ("files", ("positions.csv", positions_csv, "text/csv")),
        ],
    )
    assert comm.status_code == 200
    assert len(comm.json()["created_org_ids"]) == 1
    org_id = comm.json()["created_org_ids"][0]

    # 3. Re-committing same files inserts 0 duplicates
    comm2 = client.post(
        "/api/import/commit",
        files=[
            ("files", ("grants.csv", grants_csv, "text/csv")),
            ("files", ("contribs.csv", contribs_csv, "text/csv")),
        ],
    )
    assert comm2.json()["files"][0]["grants_inserted"] == 0
    assert comm2.json()["files"][0]["grants_duplicate"] == 2
    assert comm2.json()["files"][1]["contributions_inserted"] == 0
    assert comm2.json()["files"][1]["contributions_duplicate"] == 1

    # 4. Drop Schwab Brokerage CSV -> backfills exact transfer date onto estimated 01/01/2001 contribution!
    brokerage_csv = (
        b'"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"\n'
        b'"11/12/2026","Journaled Shares","ACME","ACME CORP CLASS A","-15","$330.514","",""\n'
        b'"11/01/2026","Journal","","TRANSFER FUNDS TO SCHWAB BANK - ...000","","","","-$10000.00"\n'
    )
    bf_prev = client.post(
        "/api/import/preview",
        files=[("files", ("brokerage.csv", brokerage_csv, "text/csv"))],
    )
    assert bf_prev.status_code == 200
    assert bf_prev.json()["files"][0]["backfill_dates_count"] == 1
    assert bf_prev.json()["files"][0]["new_contributions_count"] == 0

    bf = client.post(
        "/api/import/commit",
        files=[("files", ("brokerage.csv", brokerage_csv, "text/csv"))],
    )
    assert bf.status_code == 200
    assert bf.json()["files"][0]["dates_backfilled"] == 1
    contribs = client.get("/api/contributions").json()
    assert len(contribs) == 1
    assert contribs[0]["contrib_date"] == "2026-11-12"
    assert contribs[0]["date_estimated"] is False

    # 4b. Re-uploading the SAME brokerage CSV inserts 0 duplicates!
    bf2 = client.post(
        "/api/import/commit",
        files=[("files", ("brokerage.csv", brokerage_csv, "text/csv"))],
    )
    assert bf2.status_code == 200
    assert bf2.json()["files"][0]["contributions_inserted"] == 0
    assert bf2.json()["files"][0]["contributions_duplicate"] == 1
    assert len(client.get("/api/contributions").json()) == 1

    # 5. Record 5-axis effectiveness audit
    aud = client.post(
        f"/api/orgs/{org_id}/audits",
        json={
            "verdict": "core",
            "score_evidence": 5,
            "score_cost_effectiveness": 5,
            "score_room_for_funding": 4,
            "score_transparency": 5,
            "score_alignment": 5,
            "rationale_md": "Top benchmarked impact per dollar.",
        },
    )
    assert aud.status_code == 201
    assert aud.json()["verdict"] == "core"

    # 6. Draft & execute a Grant Slate
    slate = client.post(
        "/api/slates",
        json={
            "title": "Q4 Deployment",
            "target_budget_usd": 1500.0,
            "items": [{"org_id": org_id, "amount_usd": 1500.0, "rationale": "Annual top-up"}],
        },
    )
    assert slate.status_code == 201
    sid = slate.json()["id"]
    exec_res = client.post(f"/api/slates/{sid}/execute", json={"grant_date": "2026-12-20", "channel": "daf"})
    assert exec_res.status_code == 200
    assert len(exec_res.json()["created_grants"]) == 1
    assert len(client.get("/api/grants").json()) == 3

    # 7. Export JSON & CSV + direct charity dossier SPA URL
    assert client.get("/api/export?format=json").status_code == 200
    csv_exp = client.get("/api/export?format=csv")
    assert csv_exp.status_code == 200
    assert "Meridian Health Fund" in csv_exp.text

    dossier_page = client.get(f"/orgs/{org_id}")
    assert dossier_page.status_code == 200
    assert "text/html" in dossier_page.headers.get("content-type", "")
    assert 'id="panel-org-detail"' in dossier_page.text
    assert 'id="boot-config"' in dossier_page.text


def test_zero_leak_streaming_sanitizer_and_proposal_apply(tmp_path: Path) -> None:
    san = StreamingProposalSanitizer("giving-proposal")
    s1, ev1 = san.feed_snapshot("Here is my audit summary.\n\n```giving-")
    assert "giving-" not in s1
    assert ev1 is not None and ev1["building"] is True

    full = (
        "Here is my audit summary.\n\n"
        "```giving-proposal\n"
        '{"proposal_type": "add_candidate_org", "title": "Add Clean Grid Lab", '
        '"summary": "High-leverage climate policy org", '
        '"payload": {"name": "Clean Grid Policy Lab", "ein": "910000199", "cause_slug": "climate_env", "status": "candidate"}}\n'
        "```"
    )
    s2, _ = san.feed_snapshot(full)
    assert "giving-proposal" not in s2
    assert "add_candidate_org" not in s2

    cleaned, props = extract_proposals_from_response(full)
    assert cleaned == "Here is my audit summary."
    assert len(props) == 1
    assert props[0]["proposal_type"] == "add_candidate_org"

    # Persist into advisor message and apply via API
    client = _make_app(tmp_path)
    assert client.post("/api/auth/dev-login").status_code == 200
    thr = client.post("/api/advisor/threads", json={"title": "Audit"}).json()
    db = client.app.state.db
    saved_msg = db.add_advisor_message(thr["id"], role="assistant", content=cleaned, proposals=props)
    pid = saved_msg["proposals"][0]["id"]

    applied = client.post(f"/api/advisor/proposals/{pid}/apply")
    assert applied.status_code == 200
    assert applied.json()["ok"] is True
    orgs = client.get("/api/orgs").json()
    assert any(o["name"] == "Clean Grid Policy Lab" and o["ein"] == "910000199" for o in orgs)

    # Test atomic update_cause_targets: create + rename + delete_slugs + assignments by org_name
    c_props = [
        {
            "proposal_type": "update_cause_targets",
            "title": "Tailor Cause Buckets & Assign Orgs",
            "summary": "Create livelihoods bucket, prune unused default, and assign org",
            "payload": {
                "causes": [
                    {"slug": "global_health", "name": "Global Health & Poverty", "target_pct": 70.0},
                    {"slug": "global_livelihoods", "name": "Global Livelihoods", "target_pct": 30.0},
                ],
                "delete_slugs": ["animal_welfare", "climate_env"],
                "assignments": [
                    {"org_name": "Clean Grid Policy Lab", "cause_slug": "global_livelihoods"},
                ],
            },
        }
    ]
    saved_msg2 = db.add_advisor_message(thr["id"], role="assistant", content="Tailored causes.", proposals=c_props)
    pid2 = saved_msg2["proposals"][0]["id"]
    ap2 = client.post(f"/api/advisor/proposals/{pid2}/apply")
    assert ap2.status_code == 200
    causes = client.get("/api/causes").json()
    slugs = {c["slug"] for c in causes}
    assert "global_livelihoods" in slugs
    assert "animal_welfare" not in slugs
    assert "climate_env" not in slugs
    orgs2 = client.get("/api/orgs").json()
    grid_org = next(o for o in orgs2 if o["name"] == "Clean Grid Policy Lab")
    assert grid_org["cause_slug"] == "global_livelihoods"


def test_https_runtime_guard_and_dev_bypass_blocked(tmp_path: Path) -> None:
    from dataclasses import replace

    import pytest

    base = Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        giving_origin="https://giving.example.com",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="dev-only-giving-secret",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset(),
        gemini_api_key="",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-medium",
        admin_default_effort="medium",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "run" / "last-active",
        dev_bypass_email="alice@example.com",
    )
    # Default secret must be rejected on HTTPS even when dev_bypass_email is set
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        base.validate_runtime()

    # Short secret rejected on HTTPS
    short_key = replace(base, app_secret_key="too-short", dev_bypass_email="")
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        short_key.validate_runtime()

    # Strong secret + dev_bypass_email still rejected on HTTPS
    with_bypass = replace(base, app_secret_key="a-very-strong-random-secret-key-0123456789")
    with pytest.raises(RuntimeError, match="GIVING_DEV_BYPASS_EMAIL"):
        with_bypass.validate_runtime()

    # Strong secret + no dev_bypass_email succeeds
    ok_https = replace(
        base,
        app_secret_key="a-very-strong-random-secret-key-0123456789",
        dev_bypass_email="",
    )
    ok_https.validate_runtime()

    # Runtime endpoints also refuse dev bypass on HTTPS origins
    https_client = TestClient(create_giving_app(with_bypass))
    pub = https_client.get("/api/public-config").json()
    assert pub["dev_bypass_enabled"] is False
    assert https_client.post("/api/auth/dev-login").status_code == 403


def test_allowlist_model_defaults_parsing_and_sentry_setup(tmp_path: Path, monkeypatch) -> None:
    from dataclasses import replace

    import sentry_sdk

    from app.sentry_setup import _traces_sampler, init_sentry

    al_file = tmp_path / "giving.json"
    al_file.write_text(
        json.dumps(
            {
                "admins": ["alice@example.com"],
                "members": ["bob@example.com"],
                "model_defaults": {
                    "admin_chat": "gemini-4-neon-high",
                    "admin_heavy": "gemini-4-neon-xhigh",
                    "member_chat": "gemini-helium-medium",
                    "member_heavy": "gemini-4-neon-high",
                },
            }
        ),
        encoding="utf-8",
    )
    cfg = Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        giving_origin="http://127.0.0.1:8150",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-giving-0123456789abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key="",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-medium",
        admin_default_effort="medium",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "run" / "last-active",
        dev_bypass_email="",
        allowlist_file=al_file,
        sentry_backend_dsn="https://public@example.ingest.sentry.io/1",
    )
    defaults = cfg.effective_model_defaults()
    assert defaults == {
        "admin_chat": "gemini-4-neon-high",
        "admin_heavy": "gemini-4-neon-xhigh",
        "member_chat": "gemini-helium-medium",
        "member_heavy": "gemini-4-neon-high",
    }
    assert cfg.effective_models_for_role("admin") == ("gemini-4-neon-high", "high")
    assert cfg.effective_models_for_role("admin", workflow="heavy") == ("gemini-4-neon-xhigh", "xhigh")
    assert cfg.effective_models_for_role("member") == ("gemini-helium-medium", "medium")
    assert cfg.resolve_auto_model("member", workflow="heavy") == "gemini-4-neon-high"

    # Legacy "models" key fallback still works when "model_defaults" is omitted
    legacy_file = tmp_path / "giving_legacy.json"
    legacy_file.write_text(
        json.dumps(
            {
                "admins": ["alice@example.com"],
                "members": [],
                "models": {"admin_default_model": "gemini-4-neon-low", "admin_default_effort": "low"},
            }
        ),
        encoding="utf-8",
    )
    legacy_cfg = replace(cfg, allowlist_file=legacy_file)
    assert legacy_cfg.effective_models_for_role("admin") == ("gemini-4-neon-low", "low")

    # Sentry uses data_collection={"user_info": False} and drops /healthz traces
    captured: dict = {}
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: captured.update(kw))
    assert init_sentry(cfg) is True
    assert "send_default_pii" not in captured
    assert captured["data_collection"] == {"user_info": False}
    assert captured["traces_sampler"]({"asgi_scope": {"path": "/healthz"}}) == 0.0
    assert captured["traces_sampler"]({"asgi_scope": {"path": "/api/overview"}}) == 0.05
    assert _traces_sampler({"asgi_scope": {"path": "/healthz"}}, 0.05) == 0.0


def test_origin_csrf_rejection_and_security_headers(tmp_path: Path) -> None:
    client = _make_app(tmp_path)
    login = client.post("/api/auth/dev-login")
    assert login.status_code == 200
    assert login.headers.get("x-content-type-options") == "nosniff"
    assert login.headers.get("referrer-policy") == "same-origin"

    # Cross-origin mutating requests are blocked with 403
    bad_origin = client.post(
        "/api/causes",
        json={"name": "Cross Origin Cause", "target_pct": 10.0},
        headers={"Origin": "https://evil.example"},
    )
    assert bad_origin.status_code == 403

    bad_referer = client.patch(
        "/api/settings",
        json={"daf_provider": "Evil"},
        headers={"Referer": "https://evil.example/page"},
    )
    assert bad_referer.status_code == 403

    # Same-origin mutating request succeeds cleanly
    ok_res = client.post(
        "/api/causes",
        json={"name": "Same Origin Cause", "target_pct": 10.0},
        headers={"Origin": "http://127.0.0.1:8150"},
    )
    assert ok_res.status_code == 201


def test_suite_switcher_base_domain_local_custom_prompt_and_sandbox_isolation(
    tmp_path: Path, monkeypatch
) -> None:
    from app.agent_runner import DockerAgyRunner
    from app.config import get_suite_apps_for_user
    from app.prompts import build_advisor_prompt
    from toolbox_core.overrides import load_custom_prompt

    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / "giving.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    (al_dir / "portfolio.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )

    # Domain mode without Wake Hub (wake_origin="" + base_domain="example.org")
    no_wake = get_suite_apps_for_user(
        email="alice@example.com",
        allowlist_file=al_dir / "giving.json",
        wake_origin="",
        base_domain="example.org",
        current_app_key="giving",
    )
    assert no_wake["wake_origin"] == ""
    assert [a["url"] for a in no_wake["suite_apps"]] == [
        "https://portfolio.example.org",
        "https://giving.example.org",
    ]

    # Local mode (no wake_origin, no base_domain)
    local_suite = get_suite_apps_for_user(
        email="alice@example.com",
        allowlist_file=al_dir / "giving.json",
        wake_origin="",
        current_app_key="giving",
    )
    assert local_suite["wake_origin"] == ""
    assert [a["key"] for a in local_suite["suite_apps"]] == ["portfolio", "giving"]
    assert all(a["url"].startswith("http://127.0.0.1:") for a in local_suite["suite_apps"])

    # custom_prompt.md wiring
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "custom_prompt.md").write_text(
        "Prioritize GiveWell top charities and flag reserves > 24 months.",
        encoding="utf-8",
    )
    custom = load_custom_prompt(data_dir)
    prompt = build_advisor_prompt(
        user_message="Audit my grants",
        overview={"timeframe_label": "12M", "date_from": "2026-01-01", "date_to": "2026-12-31", "channel": "all"},
        causes=[],
        settings={},
        portfolio_context=None,
        client_context={"active_tab": "overview"},
        custom_prompt=custom,
    )
    assert "## Custom User Instructions" in prompt
    assert "Prioritize GiveWell top charities" in prompt

    # Admin OAuth isolation & Docker sandbox args
    src_admin = tmp_path / "admin-gemini"
    (src_admin / "antigravity-cli").mkdir(parents=True)
    (src_admin / "antigravity-cli" / "antigravity-oauth-token-unified").write_text("tok", encoding="utf-8")
    monkeypatch.setenv("TOOLBOX_SANDBOX_CPUS", "2.0")

    cfg = Settings(
        root_dir=tmp_path,
        data_dir=data_dir,
        giving_origin="http://127.0.0.1:8150",
        wake_origin="",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-giving-0123456789abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset(),
        gemini_api_key="",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-medium",
        admin_default_effort="medium",
        member_monthly_token_limit=0,
        admin_gemini_dir=src_admin,
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="",
        admin_auth_mode="antigravity",
    )
    runner = DockerAgyRunner(cfg)
    cmd, env_file, auth_mode = runner._build_docker_cmd(
        container_name="app-run-giving-test",
        user_id="usr_1",
        user_role="admin",
        workspace_dir=tmp_path / "ws",
        prompt="hello",
        model="gemini-4-neon-medium",
        effort="medium",
    )
    assert auth_mode == "subscription"
    assert env_file is None
    assert "wake-hub.keep-awake=true" in cmd
    assert "--cpus=2.0" in cmd
    gemini_mount = next(a for a in cmd if a.endswith(":/home/student/.gemini"))
    assert str(src_admin) not in gemini_mount
    isolated_dir = Path(gemini_mount.split(":", 1)[0])
    assert (isolated_dir / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()


