from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from conftest import APP_DIR, make_settings
from fastapi.testclient import TestClient

from app.main import create_health_app
from toolbox_core.testing import assert_toolbox_app_contract
from toolbox_core.ui import UI_STATIC_DIR, get_ui_version_hash


class _ContractFakeRunner:
    def __init__(self, advisor_text: str = "") -> None:
        self.advisor_text = advisor_text

    def auth_mode_for_role(self, user_role: str) -> str:
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_key: str) -> bool:
        return True

    async def run_omni_parse(self, **kwargs: Any) -> dict[str, Any]:
        return {"ok": False, "error": "fake disabled", "usage": {}}

    async def run_turn(self, **kwargs: Any):
        yield {"type": "delta", "content": self.advisor_text}
        yield {
            "type": "done",
            "content": self.advisor_text,
            "conversation_id": "conv_contract_1",
            "usage": {"input_tokens": 120, "output_tokens": 60, "cached_tokens": 0},
            "steps": [],
            "model": "gemini-4-neon-medium",
            "auth_mode": "subscription",
            "duration_seconds": 0.4,
        }


def _make_contract_settings(tmp_path: Path):
    return make_settings(tmp_path)


def test_health_full_20_point_toolbox_contract() -> None:
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="health",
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


def test_health_chassis_routes_sw_and_bootstrap_401(tmp_path: Path) -> None:
    app = create_health_app(_make_contract_settings(tmp_path), runner=_ContractFakeRunner())
    client = TestClient(app)

    # 1. HTML head injects content-hashed /_toolbox/ui/v/ and /static/v/ with zero ?v=
    index_res = client.get("/")
    assert index_res.status_code == 200
    assert "no-store" in index_res.headers.get("cache-control", "")
    html = index_res.text
    ui_hash = get_ui_version_hash()
    assert f"/_toolbox/ui/v/{ui_hash}/tokens.css" in html
    assert f"/_toolbox/ui/v/{ui_hash}/ui.js" in html
    assert "/static/v/" in html
    assert "?v=" not in html

    # 2. Content-hashed shared UI assets serve immutable 200
    ui_js = client.get(f"/_toolbox/ui/v/{ui_hash}/ui.js")
    assert ui_js.status_code == 200
    assert "immutable" in ui_js.headers.get("cache-control", "")

    icons_svg = client.get(f"/_toolbox/ui/v/{ui_hash}/icons.svg")
    assert icons_svg.status_code == 200
    assert "immutable" in icons_svg.headers.get("cache-control", "")

    # 3. Dynamic /sw.js enables shared Web Push runtime + Android Web Share Target + narrow /_toolbox/push/ bypass
    sw_res = client.get("/sw.js")
    assert sw_res.status_code == 200
    assert "no-cache" in sw_res.headers.get("cache-control", "")
    assert sw_res.headers.get("service-worker-allowed") == "/"
    sw_text = sw_res.text
    assert f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js" in sw_text
    assert '"enablePush": true' in sw_text or "enablePush: true" in sw_text
    assert 'url.pathname === "/share-target"' in sw_text
    assert "/static/v/" in sw_text
    sw_runtime = (UI_STATIC_DIR / "sw-runtime.js").read_text(encoding="utf-8")
    assert 'addEventListener("push"' in sw_runtime
    assert '"notificationclick"' in sw_runtime
    assert 'addEventListener("pushsubscriptionchange"' in sw_runtime
    assert 'path.startsWith("/_toolbox/push/")' in sw_runtime
    assert 'path.startsWith("/_toolbox/")' not in sw_runtime

    # 4. Strict 401 on unauthenticated /api/bootstrap & /api/me; public config stays 200
    for auth_path in ("/api/bootstrap", "/api/me"):
        r = client.get(auth_path)
        assert r.status_code == 401, f"Expected 401 on {auth_path}, got {r.status_code}"
    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    assert pub.json()["dev_bypass_enabled"] is True

    # 5. Authenticated /api/bootstrap returns user + suite + config
    login_res = client.post("/api/auth/dev", json={"email": "admin@example.com"})
    assert login_res.status_code == 200
    boot = client.get("/api/bootstrap")
    assert boot.status_code == 200
    boot_body = boot.json()
    assert boot_body["authenticated"] is True
    assert boot_body["user"]["email"] == "admin@example.com"
    assert isinstance(boot_body.get("suite"), dict)


def test_health_proposal_registry_apply_batch_dismiss_and_10s_undo(tmp_path: Path) -> None:
    app = create_health_app(_make_contract_settings(tmp_path), runner=_ContractFakeRunner(""))
    client = TestClient(app)
    assert client.post("/api/auth/dev", json={"email": "admin@example.com"}).status_code == 200

    med = client.post(
        "/api/meds",
        json={"name": "Magnesium Glycinate", "kind": "supplement", "dose": "400 mg", "schedule_slot": "bedtime"},
    ).json()

    advisor_reply = (
        "Here are three actionable updates.\n\n"
        "```health-proposal\n"
        + json.dumps(
            {
                "action": "start_experiment",
                "title": "Start 14d Magnesium trial",
                "summary": "Track Magnesium Glycinate 400 mg against sleep.",
                "payload": {
                    "regimen_id": med["id"],
                    "title": "Magnesium 400 mg trial",
                    "rule_text": "Take Magnesium Glycinate 400 mg at bedtime",
                    "target_metric": "sleep_hours",
                    "target_direction": "higher",
                    "outcome_lag_days": 1,
                    "duration_days": 14,
                },
            }
        )
        + "\n```\n"
        "```health-proposal\n"
        '{"action":"add_doctor_question","title":"Ask about ApoB","summary":"Add ApoB question for next visit.",'
        '"payload":{"question":"Should we add ApoB to my next lipid panel?"}}\n'
        "```\n"
        "```health-proposal\n"
        '{"action":"set_nudge","title":"Add BP timing reminder","summary":"Note pre-coffee BP readings.",'
        '"payload":{"text":"Note pre-coffee BP timing","prefill":"BP ","days":7}}\n'
        "```"
    )
    app.state.runner = _ContractFakeRunner(advisor_reply)

    th = client.post("/api/advisor/threads", json={"title": "Proposal contract"}).json()
    chat_res = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Give me proposals"})
    assert chat_res.status_code == 200

    detail = client.get(f"/api/advisor/threads/{th['id']}").json()
    proposals = detail["proposals"]
    assert len(proposals) == 3
    p_exp, p_doc, p_nudge = proposals
    assert all(p["status"] == "pending" for p in proposals)
    assert all(p["title"] for p in proposals)

    # 1. Single apply via canonical /api/advisor/proposals/apply -> applied + undo_until + real DB write
    ap1 = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_exp["id"]})
    assert ap1.status_code == 200, ap1.text
    ap1_body = ap1.json()
    assert ap1_body["ok"] is True
    assert ap1_body["undoable"] is True
    assert ap1_body["proposal"]["status"] == "applied"
    assert ap1_body["proposal"].get("meta", {}).get("undo_expires_at")
    interventions = client.get("/api/dashboard?days=30").json()["interventions"]
    assert any(iv["title"] == "Magnesium 400 mg trial" for iv in interventions)

    # 2. 10s compensating Undo via /api/advisor/proposals/undo reverts DB mutation!
    undo1 = client.post("/api/advisor/proposals/undo", json={"proposal_id": p_exp["id"]})
    assert undo1.status_code == 200, undo1.text
    assert undo1.json()["proposal"]["status"] == "undone"
    interventions_after = client.get("/api/dashboard?days=30").json()["interventions"]
    assert not any(iv["title"] == "Magnesium 400 mg trial" for iv in interventions_after)

    # 3. Dismiss via canonical /api/advisor/proposals/dismiss
    dis = client.post("/api/advisor/proposals/dismiss", json={"proposal_ids": [p_doc["id"]]})
    assert dis.status_code == 200, dis.text
    assert dis.json()["count"] == 1
    assert dis.json()["dismissed"][0]["status"] == "dismissed"

    # 4. Batch apply via /api/advisor/proposals/batch-apply applies pending nudge proposal
    batch = client.post("/api/advisor/proposals/batch-apply", json={"proposal_ids": [p_nudge["id"]]})
    assert batch.status_code == 200, batch.text
    batch_body = batch.json()
    assert batch_body["ok"] is True
    assert batch_body["count"] == 1
    assert batch_body["applied"][0]["status"] == "applied"
    dash_nudges = client.get("/api/dashboard?days=30").json()["nudges"]
    assert any("Note pre-coffee BP timing" in n["label"] for n in dash_nudges)

    # 5. Expired Undo returns 409 Conflict (enforcing 10s compensating Undo window)
    db = app.state.db
    user_id = p_nudge["user_id"]
    stored_nudge = db.get_proposal(user_id, p_nudge["id"])
    assert stored_nudge is not None
    expired_iso = (datetime.now(UTC) - timedelta(seconds=30)).isoformat()
    expired_meta = {**(stored_nudge.get("meta") or {}), "undo_expires_at": expired_iso}
    db.update_proposal_record(
        user_id,
        p_nudge["id"],
        status="applied",
        applied_at=expired_iso,
        undo_payload=stored_nudge.get("undo_payload"),
        meta=expired_meta,
    )
    expired_undo = client.post("/api/advisor/proposals/undo", json={"proposal_id": p_nudge["id"]})
    assert expired_undo.status_code == 409
