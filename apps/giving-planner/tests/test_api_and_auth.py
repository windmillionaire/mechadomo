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
        sentry_backend_dsn="https://public@example.com/1",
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


def test_generic_csv_column_map_preview_and_commit_api(tmp_path: Path) -> None:
    client = _make_app(tmp_path)
    assert client.post("/api/auth/dev-login").status_code == 200

    generic_csv = (
        b"When,PayeeName,Dollars,TaxID\n"
        b"2026-09-01,Local Food Bank,350.00,12-3456789\n"
        b'2026-10-15,Clean Water Project,"$1,250.00",98-7654321\n'
    )
    column_map = json.dumps(
        {
            "entry_kind": "grant",
            "date": "When",
            "organization": "PayeeName",
            "amount": "Dollars",
            "ein": "TaxID",
        }
    )

    # 1. Unmapped preview reports needs_mapping + raw headers
    prev_raw = client.post(
        "/api/import/preview",
        files=[("files", ("custom_giving.csv", generic_csv, "text/csv"))],
    )
    assert prev_raw.status_code == 200
    f0 = prev_raw.json()["files"][0]
    assert f0["detected_format"] == "unrecognized"
    assert f0["needs_mapping"] is True
    assert f0["headers"] == ["When", "PayeeName", "Dollars", "TaxID"]

    # 2. Committing unrecognized CSV without column_map returns HTTP 400
    bad_commit = client.post(
        "/api/import/commit",
        files=[("files", ("custom_giving.csv", generic_csv, "text/csv"))],
    )
    assert bad_commit.status_code == 400
    assert "column mapping" in bad_commit.json()["detail"].lower()

    # 3. Preview with column_map detects mapped_csv and counts new grants
    prev_mapped = client.post(
        "/api/import/preview",
        data={"column_map": column_map},
        files=[("files", ("custom_giving.csv", generic_csv, "text/csv"))],
    )
    assert prev_mapped.status_code == 200
    fm = prev_mapped.json()["files"][0]
    assert fm["detected_format"] == "mapped_csv"
    assert fm["needs_mapping"] is False
    assert fm["new_grants_count"] == 2
    assert fm["duplicate_grants_count"] == 0
    assert set(fm["discovered_orgs"]) == {"Local Food Bank", "Clean Water Project"}

    # 4. Commit with column_map inserts grants + organizations (with normalized EINs)
    comm = client.post(
        "/api/import/commit",
        data={"column_map": column_map},
        files=[("files", ("custom_giving.csv", generic_csv, "text/csv"))],
    )
    assert comm.status_code == 200
    c0 = comm.json()["files"][0]
    assert c0["detected_format"] == "mapped_csv"
    assert c0["grants_inserted"] == 2
    assert c0["grants_duplicate"] == 0

    grants = client.get("/api/grants").json()
    assert len(grants) == 2
    by_org = {g["org_name"]: g for g in grants}
    assert by_org["Local Food Bank"]["amount_usd"] == 350.0
    assert by_org["Local Food Bank"]["grant_date"] == "2026-09-01"
    assert by_org["Clean Water Project"]["amount_usd"] == 1250.0
    assert by_org["Clean Water Project"]["grant_date"] == "2026-10-15"

    orgs = {o["name"]: o for o in client.get("/api/orgs").json()}
    assert orgs["Local Food Bank"]["ein"] == "123456789"
    assert orgs["Clean Water Project"]["ein"] == "987654321"

    # 5. Re-committing same mapped CSV is idempotent (0 inserted, 2 duplicate)
    comm_dup = client.post(
        "/api/import/commit",
        data={"column_map": column_map},
        files=[("files", ("custom_giving.csv", generic_csv, "text/csv"))],
    )
    assert comm_dup.status_code == 200
    assert comm_dup.json()["files"][0]["grants_inserted"] == 0
    assert comm_dup.json()["files"][0]["grants_duplicate"] == 2

    # 6. Mixed multi-file commit (recognized Schwab + mapped generic) succeeds cleanly
    schwab_csv = (
        b"Requested Date,Status,Charity Name,Amount,Submitted By\n"
        b'12/05/2026,Approved,Meridian Health Fund,"$400.00",Alex Donor\n'
    )
    generic_csv_2 = (
        b"When,PayeeName,Dollars,TaxID\n"
        b"2026-11-20,Urban Forestry Guild,600.00,45-1112222\n"
    )
    mixed = client.post(
        "/api/import/commit",
        data={"column_map": column_map},
        files=[
            ("files", ("grants.csv", schwab_csv, "text/csv")),
            ("files", ("other.csv", generic_csv_2, "text/csv")),
        ],
    )
    assert mixed.status_code == 200
    mfiles = {r["filename"]: r for r in mixed.json()["files"]}
    assert mfiles["grants.csv"]["detected_format"] == "schwab_daf_grants"
    assert mfiles["grants.csv"]["grants_inserted"] == 1
    assert mfiles["other.csv"]["detected_format"] == "mapped_csv"
    assert mfiles["other.csv"]["grants_inserted"] == 1

    # 7. Malformed column_map JSON returns HTTP 400
    malformed = client.post(
        "/api/import/commit",
        data={"column_map": "{bad json"},
        files=[("files", ("custom_giving.csv", generic_csv, "text/csv"))],
    )
    assert malformed.status_code == 400


def test_frontend_csv_column_map_commit_wiring() -> None:
    import os
    import shutil
    import subprocess

    app_js_path = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"
    app_js = app_js_path.read_text(encoding="utf-8")

    # Verify state initialization and auth-gate cleanup in app.js
    assert "pendingImportColumnMap: null," in app_js
    assert "clearPendingImport();" in app_js

    node_bin = shutil.which("node")
    assert node_bin is not None, "node is required to verify frontend CSV commit wiring"

    # Extract the real CSV preview/commit section from app.js and exercise it in Node
    start_marker = "// ── Multi-File Schwab CSV Dropzone Preview & Commit"
    end_marker = "// ── Shared Effectiveness Scorecard"
    start_idx = app_js.index(start_marker)
    end_idx = app_js.index(end_marker, start_idx)
    import_section = app_js[start_idx:end_idx]

    harness = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");

class FakeElement {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.dataset = {};
    this.style = {};
    this.listeners = {};
    this.attrs = {};
    this.value = "";
    this.textContent = "";
    this.innerHTML = "";
    this.className = "";
    this.type = "";
    this.disabled = false;
    this.hidden = false;
    this.parentNode = null;
  }
  append(...nodes) {
    for (const n of nodes) {
      if (n && typeof n === "object") {
        n.parentNode = this;
        this.children.push(n);
      }
    }
  }
  replaceChildren(...nodes) {
    this.children = [];
    this.append(...nodes);
  }
  remove() {
    if (!this.parentNode) return;
    this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
    this.parentNode = null;
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
  }
  addEventListener(type, fn) {
    (this.listeners[type] ||= []).push(fn);
  }
  async click() {
    for (const fn of this.listeners.click || []) {
      await fn({ target: this, preventDefault() {} });
    }
  }
  querySelectorAll(selector) {
    const tag = selector.toUpperCase();
    const out = [];
    const walk = (node) => {
      for (const ch of node.children) {
        if (ch.tagName === tag) out.push(ch);
        walk(ch);
      }
    };
    walk(this);
    return out;
  }
}

class FakeOption extends FakeElement {
  constructor(text, value) {
    super("option");
    this.textContent = text;
    this.value = value;
  }
}

const domById = {
  "import-preview-host": new FakeElement("div"),
  "csv-file-input": new FakeElement("input"),
};
const calls = [];
const toasts = [];
let refreshCount = 0;
let failNextCommit = false;

const ctx = {
  FormData,
  Option: FakeOption,
  document: { createElement: (tag) => new FakeElement(tag) },
  $: (id) => domById[id],
  escapeHtml: (s) => String(s ?? ""),
  fmtExactUsd: (n) => `$${Number(n).toFixed(2)}`,
  showToast: (t) => toasts.push(t),
  refreshAll: async () => { refreshCount += 1; },
  state: {
    pendingImportFiles: [],
    pendingImportPreviews: [],
    pendingImportColumnMap: null,
  },
  _importPreviewSeq: 0,
  apiFetch: async (url, opts) => {
    const fd = opts.body;
    const files = fd.getAll("files").map((f) => f.name);
    const columnMapRaw = fd.get("column_map");
    calls.push({ url, files, columnMapRaw });
    if (url === "/api/import/preview") {
      return {
        files: files.map((name) => {
          if (name.startsWith("weird")) {
            if (!columnMapRaw) {
              return {
                filename: name,
                detected_format: "unrecognized",
                needs_mapping: true,
                headers: ["When", "PayeeName", "Dollars", "TaxID"],
                new_grants_count: 0,
                duplicate_grants_count: 0,
                new_contributions_count: 0,
                duplicate_contributions_count: 0,
                backfill_dates_count: 0,
                warnings: [],
              };
            }
            return {
              filename: name,
              detected_format: "mapped_csv",
              needs_mapping: false,
              headers: ["When", "PayeeName", "Dollars", "TaxID"],
              new_grants_count: 2,
              duplicate_grants_count: 0,
              new_contributions_count: 0,
              duplicate_contributions_count: 0,
              backfill_dates_count: 0,
              warnings: [],
            };
          }
          return {
            filename: name,
            detected_format: "schwab_daf_grants",
            needs_mapping: false,
            headers: ["Requested Date", "Charity Name", "Amount"],
            new_grants_count: 1,
            duplicate_grants_count: 0,
            new_contributions_count: 0,
            duplicate_contributions_count: 0,
            backfill_dates_count: 0,
            warnings: [],
          };
        }),
      };
    }
    if (url === "/api/import/commit") {
      if (failNextCommit) {
        failNextCommit = false;
        throw new Error("Simulated transient error");
      }
      if (files.some((n) => n.startsWith("weird")) && !columnMapRaw) {
        throw new Error("unrecognized CSV dialect — provide column mapping in preview first.");
      }
      return {
        files: files.map((name) => ({
          filename: name,
          grants_inserted: name.startsWith("weird") ? 2 : 1,
          contributions_inserted: 0,
          dates_backfilled: 0,
          checkpoint_saved: false,
        })),
      };
    }
    throw new Error(`Unexpected URL: ${url}`);
  },
};

vm.createContext(ctx);
vm.runInContext(process.env.IMPORT_SECTION, ctx);

const findBtn = (label) =>
  domById["import-preview-host"]
    .querySelectorAll("button")
    .find((b) => b.textContent === label);
const plain = (v) => JSON.parse(JSON.stringify(v));

(async () => {
  const weirdFile = new File(["When,PayeeName,Dollars,TaxID\n2026-09-01,Food Bank,350,12-3456789\n"], "weird.csv", { type: "text/csv" });
  const schwabFile = new File(["Requested Date,Status,Charity Name,Amount\n12/01/2026,Approved,Meridian,500\n"], "grants.csv", { type: "text/csv" });

  // 1. Initial preview of unrecognized CSV: no column_map, commit disabled
  await ctx.previewCsvFiles([weirdFile]);
  assert.equal(calls.at(-1).url, "/api/import/preview");
  assert.equal(calls.at(-1).columnMapRaw, null);
  assert.equal(ctx.state.pendingImportColumnMap, null);
  assert.equal(findBtn("Import Selected Files").disabled, true);

  // 2. Map columns & click "Preview with Column Map"
  const selects = domById["import-preview-host"].querySelectorAll("select");
  const byKey = Object.fromEntries(selects.map((s) => [s.dataset.mapKey, s]));
  byKey.date.value = "When";
  byKey.organization.value = "PayeeName";
  byKey.amount.value = "Dollars";
  byKey.ein.value = "TaxID";
  await findBtn("Preview with Column Map").click();
  await new Promise((r) => setImmediate(r));

  const expectedMap = {
    entry_kind: "grant",
    date: "When",
    organization: "PayeeName",
    amount: "Dollars",
    ein: "TaxID",
  };
  assert.equal(calls.at(-1).url, "/api/import/preview");
  assert.deepEqual(JSON.parse(calls.at(-1).columnMapRaw), expectedMap);
  assert.deepEqual(plain(ctx.state.pendingImportColumnMap), expectedMap);
  assert.equal(findBtn("Import Selected Files").disabled, false);

  // 3. Transient commit failure preserves pendingImportColumnMap so retry succeeds
  failNextCommit = true;
  await findBtn("Import Selected Files").click();
  assert.equal(calls.at(-1).url, "/api/import/commit");
  assert.deepEqual(JSON.parse(calls.at(-1).columnMapRaw), expectedMap);
  assert.deepEqual(plain(ctx.state.pendingImportColumnMap), expectedMap);
  assert.equal(findBtn("Import Selected Files").disabled, false);

  // 4. Retry commit sends files + column_map in FormData and clears state on success
  await findBtn("Import Selected Files").click();
  assert.equal(calls.at(-1).url, "/api/import/commit");
  assert.deepEqual(calls.at(-1).files, ["weird.csv"]);
  assert.deepEqual(JSON.parse(calls.at(-1).columnMapRaw), expectedMap);
  assert.deepEqual(plain(ctx.state.pendingImportFiles), []);
  assert.deepEqual(plain(ctx.state.pendingImportPreviews), []);
  assert.equal(ctx.state.pendingImportColumnMap, null);
  assert.equal(domById["import-preview-host"].hidden, true);
  assert.equal(refreshCount, 1);

  // 5. Cancel clears pendingImportColumnMap
  await ctx.previewCsvFiles([weirdFile], expectedMap);
  assert.deepEqual(plain(ctx.state.pendingImportColumnMap), expectedMap);
  await findBtn("Cancel").click();
  assert.equal(ctx.state.pendingImportColumnMap, null);
  assert.deepEqual(plain(ctx.state.pendingImportFiles), []);
  assert.equal(domById["import-preview-host"].hidden, true);

  // 6. Selecting a new file without cancelling clears previous column_map before preview & commit
  await ctx.previewCsvFiles([weirdFile], expectedMap);
  assert.deepEqual(plain(ctx.state.pendingImportColumnMap), expectedMap);
  await ctx.previewCsvFiles([schwabFile]);
  assert.equal(ctx.state.pendingImportColumnMap, null);
  assert.equal(calls.at(-1).columnMapRaw, null);
  await findBtn("Import Selected Files").click();
  assert.equal(calls.at(-1).url, "/api/import/commit");
  assert.deepEqual(calls.at(-1).files, ["grants.csv"]);
  assert.equal(calls.at(-1).columnMapRaw, null);

  // 7. Mixed batch with one unmapped file keeps Import disabled until mapped
  await ctx.previewCsvFiles([schwabFile, weirdFile]);
  assert.equal(findBtn("Import Selected Files").disabled, true);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={**os.environ, "IMPORT_SECTION": import_section},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Frontend CSV column_map test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_giving_document_security_sample_clear_guard_csv_export_and_healthz_cors(tmp_path: Path) -> None:
    import csv as csv_mod
    import io
    import stat

    client = _make_app(tmp_path)

    # 1. /healthz returns exact {"ok": True} with Wake Portal CORS header
    hz = client.get("/healthz")
    assert hz.status_code == 200
    assert hz.json() == {"ok": True}
    assert hz.headers.get("access-control-allow-origin") == "https://wake.example.com"
    assert hz.headers.get("vary") == "Origin"

    assert client.post("/api/auth/dev-login").status_code == 200

    # 2. Sample seed -> unforced /api/sample/clear succeeds
    assert client.post("/api/sample/seed").status_code == 200
    assert client.post("/api/sample/clear").status_code == 200
    assert client.get("/api/orgs").json() == []

    # 3. Create two real organizations + grant with formula-triggering fields
    org_a = client.post("/api/orgs", json={"name": "=CMD|' /C calc'!A0"}).json()
    org_b = client.post("/api/orgs", json={"name": "Safe Relief Org"}).json()
    assert client.post(
        "/api/grants",
        json={
            "org_id": org_a["id"],
            "grant_date": "2026-06-15",
            "amount_usd": 500.0,
            "channel": "daf",
            "designation": "+1+1",
            "memo": "@SUM(A1:A5)",
        },
    ).status_code == 201

    # 4. CSV export neutralizes formulas and sets charset + security headers
    csv_exp = client.get("/api/export?format=csv")
    assert csv_exp.status_code == 200
    assert "charset=utf-8" in csv_exp.headers.get("content-type", "").lower()
    assert csv_exp.headers.get("cache-control") == "private, no-store"
    assert csv_exp.headers.get("x-content-type-options") == "nosniff"
    rows = list(csv_mod.DictReader(io.StringIO(csv_exp.text)))
    assert len(rows) == 1
    assert rows[0]["org_name"] == "'=CMD|' /C calc'!A0"
    assert rows[0]["designation"] == "'+1+1"
    assert rows[0]["memo"] == "'@SUM(A1:A5)"

    json_exp = client.get("/api/export?format=json")
    assert json_exp.status_code == 200
    assert json_exp.headers.get("cache-control") == "private, no-store"
    assert json_exp.headers.get("x-content-type-options") == "nosniff"

    # 5. Document upload rejects disallowed extensions with 400 and enforces 0o600 on allowed files
    bad_ext = client.post(
        f"/api/orgs/{org_a['id']}/documents",
        files={"file": ("payload.html", b"<script>alert(1)</script>", "text/html")},
    )
    assert bad_ext.status_code == 400
    bad_sh = client.post(
        f"/api/orgs/{org_a['id']}/documents",
        files={"file": ("run.sh", b"#!/bin/sh\necho hi", "text/plain")},
    )
    assert bad_sh.status_code == 400

    ok_doc = client.post(
        f"/api/orgs/{org_a['id']}/documents",
        files={"file": ("annual-report.txt", b"Impact summary 2026", "text/plain")},
    )
    assert ok_doc.status_code == 201
    doc_id = ok_doc.json()["id"]

    db = client.app.state.db
    user = db.get_user_by_email("alice@example.com")
    docs_before = db.list_org_documents_for_user(user["id"])
    assert len(docs_before) == 1
    stored_path = Path(docs_before[0]["stored_path"])
    assert stored_path.is_file()
    assert stat.S_IMODE(stored_path.stat().st_mode) == 0o600

    # 6. Deleting document with mismatched org_id returns 404 WITHOUT deleting DB row or disk file!
    wrong_del = client.delete(f"/api/orgs/{org_b['id']}/documents/{doc_id}")
    assert wrong_del.status_code == 404
    assert len(db.list_org_documents_for_user(user["id"])) == 1
    assert stored_path.is_file()

    # 7. Unforced /api/sample/clear refuses with 409 when user has real non-sample data
    refused = client.post("/api/sample/clear")
    assert refused.status_code == 409
    assert len(client.get("/api/orgs").json()) == 2
    assert stored_path.is_file()

    # 8. Forced /api/sample/clear?force=true clears DB data AND deletes orphaned disk docs!
    forced = client.post("/api/sample/clear?force=true")
    assert forced.status_code == 200
    assert client.get("/api/orgs").json() == []
    assert not stored_path.exists()


def test_giving_tz_module_and_zero_innerhtml_in_static_js() -> None:
    from app import tz as giving_tz

    assert giving_tz.validate_tz("America/Los_Angeles") == "America/Los_Angeles"
    assert giving_tz.validate_tz("../etc/passwd") is None
    assert len(giving_tz.today_iso_in_tz("UTC")) == 10

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    for fname in ("app.js", "charts.js"):
        src = (static_dir / fname).read_text(encoding="utf-8")
        assert ".innerHTML" not in src, f"Unexpected .innerHTML sink found in {fname}"





def test_sample_cleanup_preserves_manual_giving_and_documents(tmp_path: Path) -> None:
    client = _make_app(tmp_path)
    uid = client.post("/api/auth/dev-login").json()["user"]["id"]
    db = client.app.state.db
    db.update_user_settings(uid, {"thesis_notes": "Original thesis"})
    assert client.post("/api/sample/seed").status_code == 200
    org_id = client.get("/api/orgs").json()[0]["id"]
    manual = client.post("/api/contributions", json={"contrib_date": "2026-04-05", "fmv_usd": 42}).json()
    grant = client.post("/api/grants", json={
        "org_id": org_id, "grant_date": "2026-03-05", "amount_usd": 108,
    }).json()
    doc = client.post(f"/api/orgs/{org_id}/documents", files={"file": ("keep.txt", b"Real note", "text/plain")})
    assert doc.status_code == 201
    db.update_user_settings(uid, {"annual_giving_target_usd": 777})
    assert client.post("/api/sample/clear").status_code == 200
    assert [c["id"] for c in db.list_contributions(uid)] == [manual["id"]]
    assert [g["id"] for g in db.list_grants(uid)] == [grant["id"]]
    assert [o["id"] for o in db.list_orgs(uid)] == [org_id]
    assert Path(db.list_org_documents_for_user(uid)[0]["stored_path"]).read_bytes() == b"Real note"
    settings = db.get_user_settings(uid)
    assert settings["is_sample_data"] is False
    assert settings["thesis_notes"] == "Original thesis"
    assert settings["annual_giving_target_usd"] == 777
    assert client.post("/api/sample/clear").status_code == 409


def test_sample_seed_refuses_checkpoint_only_workspace(tmp_path: Path) -> None:
    client = _make_app(tmp_path)
    client.post("/api/auth/dev-login")
    checkpoint = client.post("/api/daf-checkpoints", json={"as_of_date": "2026-04-01", "balance_usd": 100}).json()
    assert client.get("/api/overview").json()["can_seed_sample"] is False
    assert client.post("/api/sample/seed").status_code == 409
    assert client.get("/api/daf-checkpoints").json()[0]["id"] == checkpoint["id"]


def test_daf_transfer_reconciliation_in_both_orders_and_across_uploads(tmp_path: Path) -> None:
    daf = ("files", ("daf.csv", (
        b"Requested Date,Status,Asset Source,Quantity,Symbol,Asset Description,Asset Type,Fair Market Value,Attributed to\n"
        b"01/01/2001,Complete,Journal,15,ACME,ACME CORP,Security,4957.71,Sample\n"
        b"01/01/2001,Complete,Journal,15,ACME,ACME CORP,Security,4960.00,Sample\n"
    ), "text/csv"))
    broker = ("files", ("broker.csv", (
        b"Date,Action,Symbol,Description,Quantity,Price,Fees & Comm,Amount\n"
        b"11/12/2026,Journaled Shares,ACME,ACME CORP CLASS A,-15,$330.514,,\n"
        b"11/13/2026,Journaled Shares,ACME,ACME CORP CLASS A,-15,$330.670,,\n"
    ), "text/csv"))
    for i, uploads in enumerate(([[daf, broker]], [[broker, daf]], [[daf], [broker]], [[broker], [daf]])):
        root = tmp_path / str(i)
        root.mkdir()
        client = _make_app(root)
        client.post("/api/auth/dev-login")
        for files in uploads:
            preview = client.post("/api/import/preview", files=files).json()["files"]
            results = client.post("/api/import/commit", files=files).json()["files"]
            assert [r["filename"] for r in results] == [f[1][0] for f in files]
            assert [r["contributions_inserted"] for r in results] == [p["new_contributions_count"] for p in preview]
            assert [r["dates_backfilled"] for r in results] == [p["backfill_dates_count"] for p in preview]
        for file in (broker, daf):
            result = client.post("/api/import/commit", files=[file]).json()["files"][0]
            assert result["contributions_duplicate"] == 2
        rows = client.get("/api/contributions").json()
        assert [(r["contrib_date"], r["fmv_usd"]) for r in rows] == [
            ("2026-11-13", 4960.0), ("2026-11-12", 4957.71),
        ]
        assert not any(r["date_estimated"] for r in rows)


def test_legacy_giving_demo_cleanup_preserves_unmarked_additions(tmp_path: Path) -> None:
    client = _make_app(tmp_path)
    uid = client.post("/api/auth/dev-login").json()["user"]["id"]
    db = client.app.state.db
    assert client.post("/api/sample/seed").status_code == 200
    manual = db.create_contribution(uid, contrib_date="2026-04-01", fmv_usd=500)
    with db._conn() as conn:
        conn.execute("DELETE FROM sample_settings")
        for table in ("grants", "contributions", "daf_checkpoints", "grant_slates", "org_audits", "organizations"):
            conn.execute(f"UPDATE {table} SET is_sample = 0")
    assert client.post("/api/sample/clear").status_code == 200
    assert [r["id"] for r in db.list_contributions(uid)] == [manual["id"]]
    assert not db.list_orgs(uid)
    assert not db.list_slates(uid)
    assert not db.get_user_settings(uid)["is_sample_data"]
