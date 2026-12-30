"""Tests for BaseToolboxSettings, load_base_settings, check_usage_budget, and toolbox_core.app_routes."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_advisor_routes,
    register_auth_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner
from toolbox_core.config import (
    BaseToolboxSettings,
    check_usage_budget,
    load_base_settings,
    load_base_settings_kwargs,
)
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.ui import app_static_asset_urls


def test_base_toolbox_settings_loader_and_subclassing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = tmp_path / "demo-app"
    app_dir.mkdir()
    (app_dir / ".env").write_text(
        "DEMO_PORT=8250\n"
        "DEMO_ORIGIN=http://127.0.0.1:8250\n"
        "ADMIN_EMAILS=Admin@Example.com,second@example.com\n"
        "MEMBER_EMAILS=member@example.com\n"
        "APP_SECRET_KEY=" + ("s" * 40) + "\n"
        "MEMBER_MONTHLY_TOKEN_LIMIT=5000\n",
        encoding="utf-8",
    )
    for key in (
        "DEMO_PORT",
        "DEMO_ORIGIN",
        "DEMO_DATA_DIR",
        "DATA_DIR",
        "DEMO_DB_PATH",
        "DB_PATH",
        "ADMIN_EMAILS",
        "MEMBER_EMAILS",
        "APP_SECRET_KEY",
        "MEMBER_MONTHLY_TOKEN_LIMIT",
        "ALLOWLIST_FILE",
    ):
        monkeypatch.delenv(key, raising=False)

    cfg = load_base_settings("demo", "Demo App", "Test tagline", "DEMO", 8200, app_dir=app_dir)
    assert isinstance(cfg, BaseToolboxSettings)
    assert cfg.port == 8250
    assert cfg.origin == "http://127.0.0.1:8250"
    assert cfg.role_for_email("admin@example.com") == "admin"
    assert cfg.role_for_email("member@example.com") == "member"
    assert cfg.role_for_email("stranger@example.com") is None
    assert cfg.users_dir == app_dir / "data" / "users"
    assert cfg.db_path == app_dir / "data" / "demo.db"
    assert cfg.effective_limits()["member_monthly_token_limit"] == 5000
    ws = cfg.user_workspace_dir("admin@example.com")
    assert ws.is_dir() and ws.parent.parent == cfg.users_dir

    # Subclassing with extra app-specific fields works cleanly via load_base_settings_kwargs
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class ExtraSettings(BaseToolboxSettings):
        extra_key: str = ""

    sub = ExtraSettings(
        **load_base_settings_kwargs("demo", "Demo App", "Test", "DEMO", 8200, app_dir=app_dir),
        extra_key="custom-value",
    )
    assert sub.extra_key == "custom-value"
    assert sub.port == 8250


def test_check_usage_budget_enforces_app_and_member_limits(tmp_path: Path) -> None:
    cfg = BaseToolboxSettings(
        app_key="demo",
        app_name="Demo",
        tagline="",
        origin="http://127.0.0.1:8250",
        port=8250,
        app_secret_key="x" * 32,
        google_oauth_client_id="",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email="",
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "demo.db",
        activity_file=tmp_path / "data" / ".last-active",
        member_monthly_token_limit=100,
        app_monthly_usd_limit=5.0,
    )

    # Member over token limit -> 429
    with pytest.raises(HTTPException) as exc_info:
        check_usage_budget(
            cfg,
            {"email": "member@example.com", "role": "member"},
            lambda who: {"total_tokens": 150 if who else 150, "cost_usd": 1.0},
        )
    assert exc_info.value.status_code == 429

    # Admin bypasses member limit but still hits app-wide USD limit
    check_usage_budget(
        cfg,
        {"email": "admin@example.com", "role": "admin"},
        lambda who: {"total_tokens": 150, "cost_usd": 1.0},
    )
    with pytest.raises(HTTPException) as exc_app:
        check_usage_budget(
            cfg,
            {"email": "admin@example.com", "role": "admin"},
            lambda who: {"total_tokens": 150, "cost_usd": 6.0},
        )
    assert exc_app.value.status_code == 429


class _InMemoryThreadStore:
    def __init__(self) -> None:
        self.threads: dict[str, dict[str, Any]] = {}
        self.messages: dict[str, list[dict[str, Any]]] = {}
        self._seq = 0

    def list_threads(self, email: str) -> list[dict[str, Any]]:
        return [t for t in self.threads.values() if t["email"] == email]

    def create_thread(self, email: str, *, title: str = "AI Advisor") -> dict[str, Any]:
        self._seq += 1
        tid = f"t-{self._seq}"
        t = {"id": tid, "email": email, "title": title, "conversation_id": ""}
        self.threads[tid] = t
        self.messages[tid] = []
        return dict(t)

    def delete_thread(self, email: str, thread_id: str) -> bool:
        t = self.threads.get(thread_id)
        if not t or t["email"] != email:
            return False
        del self.threads[thread_id]
        self.messages.pop(thread_id, None)
        return True

    def get_or_create_thread(self, email: str, thread_id: str | None) -> dict[str, Any]:
        if thread_id and thread_id in self.threads and self.threads[thread_id]["email"] == email:
            return dict(self.threads[thread_id])
        return self.create_thread(email)

    def list_messages(self, email: str, thread_id: str) -> list[dict[str, Any]]:
        return [dict(m) for m in self.messages.get(thread_id, [])]

    def append_message(
        self,
        email: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: list[dict[str, Any]] | None = None,
        tool_trace: list[dict[str, Any]] | None = None,
        model: str = "",
        usage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        msg = {
            "id": f"m-{len(self.messages[thread_id]) + 1}",
            "role": role,
            "content": content,
            "proposals": list(proposals or []),
            "tool_trace": list(tool_trace or []),
            "model": model,
            "usage": dict(usage or {}),
        }
        self.messages[thread_id].append(msg)
        return dict(msg)

    def update_thread_conversation_id(self, email: str, thread_id: str, conv_id: str) -> None:
        if thread_id in self.threads and self.threads[thread_id]["email"] == email:
            self.threads[thread_id]["conversation_id"] = conv_id


class _FakeRunner:
    def __init__(self) -> None:
        self.cancelled_scopes: list[str] = []

    async def cancel(self, scope_id: str) -> bool:
        self.cancelled_scopes.append(scope_id)
        return True

    async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "text_delta", "text": "Saved it."}
        yield {
            "type": "done",
            "clean_text": "Saved it.",
            "conversation_id": "conv-123",
            "proposals": [
                {
                    "id": "prop-1",
                    "action": "add_note",
                    "title": "Add note",
                    "summary": "Saves a test note",
                    "payload": {"text": "hello"},
                    "status": "pending",
                }
            ],
            "model": kwargs.get("model", "gemini-helium-medium"),
            "usage": {"input_tokens": 10, "output_tokens": 20},
        }


def test_shell_auth_and_advisor_route_helpers_end_to_end(tmp_path: Path) -> None:
    static = tmp_path / "static"
    (static / "js").mkdir(parents=True)
    (static / "index.html").write_text(
        "<!doctype html><html><head><!-- TOOLBOX_UI_HEAD -->"
        '<link rel="stylesheet" href="/static/styles.css">'
        '<script type="module" src="/static/app.js"></script>'
        "</head><body>ok</body></html>",
        encoding="utf-8",
    )
    (static / "styles.css").write_text("@layer app { body { margin: 0; } }\n", encoding="utf-8")
    (static / "app.js").write_text('import "./js/mod.js";\n', encoding="utf-8")
    (static / "js" / "mod.js").write_text("export const x = 1;\n", encoding="utf-8")
    (static / "manifest.json").write_text(
        json.dumps({"name": "Demo", "start_url": "/", "icons": [{"src": "/static/icon.svg"}]}),
        encoding="utf-8",
    )

    cfg = BaseToolboxSettings(
        app_key="demo",
        app_name="Demo App",
        tagline="Demo tagline",
        origin="http://127.0.0.1:8255",
        port=8255,
        app_secret_key="k" * 40,
        google_oauth_client_id="client-id",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset(),
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email="admin@example.com",
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "demo.db",
        activity_file=tmp_path / "data" / ".last-active",
    )
    signer = TokenSigner(cfg.app_secret_key, cookie_name="demo_session", salt="demo-v1")
    current_user = make_current_user_dependency(cfg, signer)

    notes: list[str] = []
    registry = ProposalRegistry(app_key="demo", fence_tag="demo-proposal")

    class _AddNote(BaseModel):
        text: str = Field(min_length=1)

    @registry.action("add_note", schema=_AddNote, description="Add note", refresh_hints=("notes",))
    def _apply(payload: _AddNote, ctx: dict[str, Any]) -> dict[str, Any]:
        notes.append(payload.text)
        return {"summary": f"Added {payload.text}", "undo_payload": {"text": payload.text}}

    @registry.register_undo("add_note")
    def _undo(undo_payload: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
        notes.remove(undo_payload["text"])
        return {"summary": "Reverted"}

    store = _InMemoryThreadStore()
    runner = _FakeRunner()
    usage_records: list[dict[str, Any]] = []

    app = FastAPI()
    static_url = register_shell_routes(app, settings=cfg, static_dir=static, include_advisor=True)
    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=current_user,
        google_verifier=lambda cred, cid: {"email": "admin@example.com", "name": "Admin"},
        capabilities={"advisor": True},
        also_auth_me=True,
    )
    register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        runner=runner,
        proposal_registry=registry,
        store=store,
        record_usage=lambda u, m, usage: usage_records.append({"email": u["email"], "model": m, **usage}),
    )

    # Verify recursive asset URL discovery includes nested js/mod.js
    asset_urls = app_static_asset_urls(static, static_url)
    assert any(u.endswith("/js/mod.js") for u in asset_urls)
    assert any(u.endswith("/app.js") for u in asset_urls)

    client = TestClient(app)
    assert client.get("/healthz").json() == {"ok": True, "app": "demo"}
    idx_html = client.get("/").text
    assert '<script type="importmap">' in idx_html
    assert "/static/v/" in idx_html
    sw_text = client.get("/sw.js").text
    assert "/js/mod.js" in sw_text
    assert '"staticPrefix": "/static"' in sw_text
    assert '"appStaticHash":' in sw_text

    # Auth + bootstrap
    assert client.get("/api/public-config").json()["dev_bypass_active"] is True
    assert client.get("/api/bootstrap").json()["authenticated"] is True
    assert client.get("/api/auth/me").json()["user"]["email"] == "admin@example.com"
    login = client.post("/api/auth/google", json={"credential": "ok"})
    assert login.status_code == 200 and login.json()["authenticated"] is True
    assert client.post("/api/auth/logout").json() == {"ok": True}

    # Advisor threads + SSE stream + proposal apply + undo + dismiss + cancel
    t_resp = client.post("/api/advisor/threads", json={"title": "My Chat"}).json()
    tid = t_resp["thread"]["id"]
    assert len(client.get("/api/advisor/threads").json()["threads"]) == 1

    stream_resp = client.post("/api/advisor/stream", json={"message": "Add a note", "thread_id": tid})
    assert stream_resp.status_code == 200
    assert "event: meta" in stream_resp.text
    assert "event: done" in stream_resp.text
    assert usage_records and usage_records[0]["output_tokens"] == 20
    assert store.threads[tid]["conversation_id"] == "conv-123"

    msgs = client.get(f"/api/advisor/threads/{tid}/messages").json()["messages"]
    assert len(msgs) == 2

    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": "prop-1"}).json()
    assert applied["ok"] is True and notes == ["hello"]

    undone = client.post("/api/advisor/proposals/prop-1/undo").json()
    assert undone["ok"] is True and notes == []

    # Cancel and thread delete
    assert client.post("/api/advisor/cancel", json={"thread_id": tid}).json() == {"ok": True, "cancelled": True}
    assert tid in runner.cancelled_scopes
    assert client.delete(f"/api/advisor/threads/{tid}").json() == {"ok": True, "deleted": True}
