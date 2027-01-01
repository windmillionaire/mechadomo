"""Tests for BaseToolboxSettings, load_base_settings, check_usage_budget, and toolbox_core.app_routes."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from toolbox_core.app_routes import (
    TurnPrepResult,
    make_current_user_dependency,
    register_advisor_routes,
    register_auth_routes,
    register_shell_routes,
)
from toolbox_core.auth import AuthError, TokenSigner
from toolbox_core.config import (
    BaseToolboxSettings,
    check_usage_budget,
    load_base_settings,
    load_base_settings_kwargs,
)
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.ratelimit import SlidingWindowRateLimiter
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
    assert client.get("/api/me").json()["user"]["email"] == "admin@example.com"
    assert client.get("/api/auth/me").status_code == 404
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

    undone = client.post("/api/advisor/proposals/undo", json={"proposal_id": "prop-1"}).json()
    assert undone["ok"] is True and notes == []

    # Cancel and thread delete
    assert client.post("/api/advisor/cancel", json={"thread_id": tid}).json() == {"ok": True, "cancelled": True}
    assert tid in runner.cancelled_scopes
    assert client.delete(f"/api/advisor/threads/{tid}").json() == {"ok": True, "deleted": True}


def _make_demo_settings(
    tmp_path: Path,
    *,
    dev_bypass_email: str = "dev@example.com",
    admin_emails: frozenset[str] = frozenset({"admin@example.com"}),
    member_emails: frozenset[str] = frozenset({"member@example.com"}),
) -> BaseToolboxSettings:
    return BaseToolboxSettings(
        app_key="demo",
        app_name="Demo App",
        tagline="Demo tagline",
        origin="http://127.0.0.1:8255",
        port=8255,
        app_secret_key="k" * 40,
        google_oauth_client_id="client-id",
        admin_emails=admin_emails,
        member_emails=member_emails,
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email=dev_bypass_email,
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "demo.db",
        activity_file=tmp_path / "data" / ".last-active",
    )


def test_make_current_user_dependency_hardened_options(tmp_path: Path) -> None:
    cfg = _make_demo_settings(tmp_path, dev_bypass_email="dev@example.com")
    signer = TokenSigner(cfg.app_secret_key, cookie_name="demo_session", salt="demo-v1")
    seen_requests: list[str] = []

    def _hydrate(user: dict[str, Any], request: Request) -> dict[str, Any]:
        seen_requests.append(request.url.path)
        return {**user, "id": f"uid-{user['email']}"}

    current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate,
        allow_implicit_dev_bypass=False,
        allow_dev_bypass_session_email=True,
        revoked_status_code=403,
        enforce_queue_owner=True,
    )

    app = FastAPI()
    user_dep = Depends(current_user)

    @app.get("/api/protected")
    def protected(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        return {"user": user}

    client = TestClient(app)

    # Implicit dev bypass disabled -> unauthenticated returns 401
    assert client.get("/api/protected").status_code == 401

    # Signed cookie for dev_bypass_email (not on allowlist) accepted on loopback
    dev_tok = signer.sign_session("dev-1", "dev@example.com", "admin")
    client.cookies.set(signer.cookie_name, dev_tok)
    ok_resp = client.get("/api/protected")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["user"]["id"] == "uid-dev@example.com"
    assert seen_requests[-1] == "/api/protected"

    # Queue owner mismatch -> 401; matching owner -> 200
    assert (
        client.get("/api/protected", headers={"X-Toolbox-Queue-Owner": "other-user"}).status_code
        == 401
    )
    assert (
        client.get("/api/protected", headers={"X-Toolbox-Queue-Owner": "uid-dev@example.com"}).status_code
        == 200
    )

    # Proxied request with dev-bypass session email -> rejected with revoked_status_code=403 & clears cookie
    proxied = client.get("/api/protected", headers={"CF-Connecting-IP": "203.0.113.5"})
    assert proxied.status_code == 403
    assert "Max-Age=0" in (proxied.headers.get("set-cookie") or "")

    # Revoked allowlist user cookie -> 403 & clears cookie
    revoked_tok = signer.sign_session("u-rev", "revoked@example.com", "member")
    client.cookies.set(signer.cookie_name, revoked_tok)
    revoked = client.get("/api/protected")
    assert revoked.status_code == 403
    assert "Max-Age=0" in (revoked.headers.get("set-cookie") or "")


def test_register_auth_routes_aliases_extra_error_status_and_rate_limit(tmp_path: Path) -> None:
    cfg = _make_demo_settings(tmp_path, dev_bypass_email="admin@example.com")
    signer = TokenSigner(cfg.app_secret_key, cookie_name="demo_session", salt="demo-v1")
    current_user = make_current_user_dependency(cfg, signer, allow_implicit_dev_bypass=False)

    now = [1000.0]
    limiter = SlidingWindowRateLimiter(clock=lambda: now[0])

    def _verifier(cred: str, _cid: str) -> dict[str, str]:
        if cred == "bad":
            raise AuthError("Bad token")
        return {"email": "admin@example.com", "name": "Admin"}

    app = FastAPI()
    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=current_user,
        google_verifier=_verifier,
        public_config_extra=lambda req: {"host_seen": req.headers.get("x-test", ""), "feature": True},
        auth_error_status_code=401,
        auth_rate_limit=(2, 60.0),
        rate_limiter=limiter,
    )

    assert app.state.rate_limiter is limiter
    client = TestClient(app)

    # Canonical public-config returns merged extra fields (legacy /api/config is not mounted)
    r1 = client.get("/api/public-config", headers={"x-test": "alpha"})
    assert r1.status_code == 200 and r1.json()["feature"] is True and r1.json()["host_seen"] == "alpha"
    assert client.get("/api/config").status_code == 404

    # Canonical /api/auth/dev enforces loopback/proxy guard (legacy /api/auth/dev-login is not mounted)
    assert client.post("/api/auth/dev-login", json={"email": "admin@example.com"}).status_code == 404
    assert (
        client.post(
            "/api/auth/dev",
            json={"email": "admin@example.com"},
            headers={"CF-Connecting-IP": "203.0.113.9"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/auth/dev",
            json={"email": "admin@example.com"},
            headers={"X-Forwarded-For": "203.0.113.9"},
        ).status_code
        == 403
    )
    ok_dev = client.post("/api/auth/dev", json={"email": "admin@example.com"})
    assert ok_dev.status_code == 200 and ok_dev.json()["authenticated"] is True

    # Google auth uses custom auth_error_status_code=401 and enforces auth_rate_limit=(2, 60.0)
    assert client.post("/api/auth/google", json={"credential": "bad"}).status_code == 401
    assert client.post("/api/auth/google", json={"credential": "ok"}).status_code == 200
    throttled = client.post("/api/auth/google", json={"credential": "ok"})
    assert throttled.status_code == 429
    assert int(throttled.headers["Retry-After"]) >= 1

    # Resetting app.state.rate_limiter unblocks immediately
    app.state.rate_limiter.reset()
    assert client.post("/api/auth/google", json={"credential": "ok"}).status_code == 200


class _TransactionalAdvisorStore:
    """Thread-recording, transactional in-memory store matching AdvisorStoreMixin semantics."""

    owner_column = "user_id"

    def __init__(self) -> None:
        self.threads: dict[str, dict[str, Any]] = {}
        self.messages: dict[str, list[dict[str, Any]]] = {}
        self.proposals: dict[str, dict[str, Any]] = {}
        self.call_threads: list[tuple[str, int]] = []
        self.tx_entries = 0
        self.tx_commits = 0
        self.tx_rollbacks = 0
        self._seq = 0
        self._lock = threading.RLock()

    def _rec(self, name: str) -> None:
        self.call_threads.append((name, threading.get_ident()))

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.tx_entries += 1
        snap_threads = json.loads(json.dumps(self.threads))
        snap_messages = json.loads(json.dumps(self.messages))
        snap_proposals = json.loads(json.dumps(self.proposals))
        try:
            yield
            self.tx_commits += 1
        except BaseException:
            self.threads = snap_threads
            self.messages = snap_messages
            self.proposals = snap_proposals
            self.tx_rollbacks += 1
            raise

    def list_threads(
        self,
        owner: str,
        *,
        filters: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        self._rec("list_threads")
        with self._lock:
            out = [dict(t) for t in self.threads.values() if t["owner"] == owner]
            if filters:
                for k, v in filters.items():
                    out = [t for t in out if t.get(k) == v]
            return out

    def get_thread(self, owner: str, thread_id: str) -> dict[str, Any] | None:
        self._rec("get_thread")
        with self._lock:
            t = self.threads.get(thread_id)
            if not t or t["owner"] != owner:
                return None
            return dict(t)

    def create_thread(
        self,
        owner: str,
        *,
        title: str = "AI Advisor",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._rec("create_thread")
        with self._lock:
            self._seq += 1
            tid = f"thr-{self._seq}"
            t: dict[str, Any] = {
                "id": tid,
                "owner": owner,
                "title": title,
                "conversation_id": "",
                **dict(extra or {}),
            }
            self.threads[tid] = t
            self.messages[tid] = []
            return dict(t)

    def get_or_create_thread(self, owner: str, thread_id: str | None) -> dict[str, Any]:
        self._rec("get_or_create_thread")
        if thread_id:
            found = self.get_thread(owner, thread_id)
            if found is not None:
                return found
        return self.create_thread(owner)

    def update_thread(
        self,
        owner: str,
        thread_id: str,
        *,
        title: str | None = None,
        conversation_id: str | None = None,
    ) -> dict[str, Any] | None:
        self._rec("update_thread")
        with self._lock:
            t = self.threads.get(thread_id)
            if not t or t["owner"] != owner:
                return None
            if title is not None:
                t["title"] = title
            if conversation_id is not None:
                t["conversation_id"] = conversation_id
            return dict(t)

    def update_thread_conversation_id(self, owner: str, thread_id: str, conv_id: str) -> None:
        self._rec("update_thread_conversation_id")
        self.update_thread(owner, thread_id, conversation_id=conv_id)

    def delete_thread(self, owner: str, thread_id: str) -> bool:
        self._rec("delete_thread")
        with self._lock:
            t = self.threads.get(thread_id)
            if not t or t["owner"] != owner:
                return False
            del self.threads[thread_id]
            self.messages.pop(thread_id, None)
            return True

    def list_messages(self, owner: str, thread_id: str) -> list[dict[str, Any]]:
        self._rec("list_messages")
        with self._lock:
            return [dict(m) for m in self.messages.get(thread_id, [])]

    def list_proposals(self, owner: str, thread_id: str) -> list[dict[str, Any]]:
        self._rec("list_proposals")
        with self._lock:
            return [
                dict(p)
                for p in self.proposals.values()
                if p.get("_owner") == owner and p.get("_thread_id") == thread_id
            ]

    def append_message(
        self,
        owner: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: list[dict[str, Any]] | None = None,
        tool_trace: list[dict[str, Any]] | None = None,
        model: str = "",
        usage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._rec("append_message")
        with self._lock:
            props_copy = [dict(p) for p in (proposals or [])]
            for prop in props_copy:
                pid = str(prop.get("id") or "")
                if pid:
                    self.proposals[pid] = {**prop, "_owner": owner, "_thread_id": thread_id}
            msg = {
                "id": f"m-{len(self.messages[thread_id]) + 1}",
                "role": role,
                "content": content,
                "proposals": props_copy,
                "tool_trace": list(tool_trace or []),
                "model": model,
                "usage": dict(usage or {}),
            }
            self.messages[thread_id].append(msg)
            return dict(msg)

    def find_advisor_proposal(self, owner: str, proposal_id: str) -> tuple[str, dict[str, Any]] | None:
        self._rec("find_advisor_proposal")
        with self._lock:
            p = self.proposals.get(proposal_id)
            if not p or p.get("_owner") != owner:
                return None
            clean = {k: v for k, v in p.items() if not k.startswith("_")}
            return proposal_id, clean

    def replace_advisor_proposal(self, owner: str, proposal_id: str, updated: dict[str, Any]) -> bool:
        self._rec("replace_advisor_proposal")
        with self._lock:
            cur = self.proposals.get(proposal_id)
            if not cur or cur.get("_owner") != owner:
                return False
            self.proposals[proposal_id] = {
                **dict(updated),
                "_owner": owner,
                "_thread_id": cur["_thread_id"],
            }
            return True


def test_advisor_phantom_404_fix_with_and_without_get_thread(tmp_path: Path) -> None:
    cfg = _make_demo_settings(tmp_path, dev_bypass_email="admin@example.com")
    signer = TokenSigner(cfg.app_secret_key, cookie_name="demo_session", salt="demo-v1")
    current_user = make_current_user_dependency(cfg, signer)
    registry = ProposalRegistry(app_key="demo", fence_tag="demo-proposal")

    # 1. Legacy store WITHOUT get_thread() (only list_threads + get_or_create_thread)
    legacy_store = _InMemoryThreadStore()
    app_legacy = FastAPI()
    register_advisor_routes(
        app_legacy,
        settings=cfg,
        get_current_user=current_user,
        runner=_FakeRunner(),
        proposal_registry=registry,
        store=legacy_store,
    )
    client_legacy = TestClient(app_legacy)
    assert client_legacy.get("/api/advisor/threads/missing-1/messages").status_code == 404
    assert client_legacy.get("/api/advisor/threads/missing-1").status_code == 404
    assert legacy_store.threads == {}

    # 2. Modern store WITH get_thread()
    tx_store = _TransactionalAdvisorStore()
    app_modern = FastAPI()
    register_advisor_routes(
        app_modern,
        settings=cfg,
        get_current_user=current_user,
        runner=_FakeRunner(),
        proposal_registry=registry,
        store=tx_store,
        owner_key_fn=lambda u: f"uid-{u['email']}",
    )
    client_modern = TestClient(app_modern)
    assert client_modern.get("/api/advisor/threads/missing-2/messages").status_code == 404
    assert client_modern.get("/api/advisor/threads/missing-2").status_code == 404
    assert tx_store.threads == {}


def test_stream_advisor_offloads_all_blocking_calls_off_event_loop_thread(tmp_path: Path) -> None:
    cfg = _make_demo_settings(tmp_path, dev_bypass_email="admin@example.com")
    signer = TokenSigner(cfg.app_secret_key, cookie_name="demo_session", salt="demo-v1")
    current_user = make_current_user_dependency(
        cfg, signer, on_authenticated=lambda u: {**u, "id": "user-42"}
    )
    registry = ProposalRegistry(app_key="demo", fence_tag="demo-proposal")
    store = _TransactionalAdvisorStore()

    loop_thread_ids: list[int] = []
    cb_threads: dict[str, int] = {}

    class _ThreadRecordingRunner:
        async def cancel(self, scope_id: str) -> bool:
            return True

        async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
            loop_thread_ids.append(threading.get_ident())
            yield {
                "type": "proposals",
                "items": [
                    {
                        "id": "p-offload",
                        "action": "save_item",
                        "title": "Save item",
                        "summary": "Saves an item",
                        "payload": {"v": 1},
                        "status": "pending",
                    }
                ],
            }
            yield {
                "type": "done",
                "clean_text": "All done.",
                "conversation_id": "conv-offload",
                "proposals": [
                    {
                        "id": "p-offload",
                        "action": "save_item",
                        "title": "Save item",
                        "summary": "Saves an item",
                        "payload": {"v": 1},
                        "status": "pending",
                    }
                ],
                "model": kwargs.get("model", "gemini-helium-medium"),
                "usage": {"input_tokens": 5, "output_tokens": 7},
            }

    def _check_budget(user: dict[str, Any], auth_mode: str, request: Request) -> None:
        cb_threads["check_budget"] = threading.get_ident()

    def _prepare_turn(
        user: dict[str, Any],
        body: Any,
        ws: Path,
        thread: dict[str, Any] | None,
        request: Request,
    ) -> TurnPrepResult:
        cb_threads["prepare_turn"] = threading.get_ident()
        return TurnPrepResult(prompt=f"Prepared: {body.message}", extra_done_data={"prep_tag": "ok"})

    def _enrich(props: list[dict[str, Any]], user: dict[str, Any]) -> list[dict[str, Any]]:
        cb_threads["enrich_proposals"] = threading.get_ident()
        return props

    def _record_usage(user: dict[str, Any], used_model: str, usage: dict[str, Any]) -> None:
        cb_threads["record_usage"] = threading.get_ident()

    def _on_done(user: dict[str, Any], body: Any, done_ev: dict[str, Any]) -> dict[str, Any]:
        cb_threads["on_turn_done"] = threading.get_ident()
        return {"done_hook": True}

    app = FastAPI()
    register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        runner=_ThreadRecordingRunner(),
        proposal_registry=registry,
        store=store,
        check_budget=_check_budget,
        prepare_turn=_prepare_turn,
        enrich_proposals=_enrich,
        record_usage=_record_usage,
        on_turn_done=_on_done,
    )

    client = TestClient(app)
    resp = client.post("/api/advisor/stream", json={"message": "Check offloading"})
    assert resp.status_code == 200
    assert '"prep_tag": "ok"' in resp.text
    assert '"done_hook": true' in resp.text

    assert len(loop_thread_ids) == 1
    loop_tid = loop_thread_ids[0]

    # Every store call and every synchronous callback must have run OFF the event-loop thread!
    assert store.call_threads
    for op_name, tid in store.call_threads:
        assert tid != loop_tid, f"store.{op_name} ran on the asyncio event loop thread!"
    for cb_name, tid in cb_threads.items():
        assert tid != loop_tid, f"{cb_name} ran on the asyncio event loop thread!"


def test_advisor_extensions_aliases_transactions_async_apply_and_hooks(tmp_path: Path) -> None:
    cfg = _make_demo_settings(tmp_path, dev_bypass_email="admin@example.com")
    signer = TokenSigner(cfg.app_secret_key, cookie_name="demo_session", salt="demo-v1")
    current_user = make_current_user_dependency(
        cfg, signer, on_authenticated=lambda u: {**u, "id": "user-7"}
    )

    registry = ProposalRegistry(app_key="demo", fence_tag="demo-proposal")
    saved_items: list[str] = []

    class _SavePayload(BaseModel):
        item: str = Field(min_length=1)

    class _CustomCtx:
        def __init__(self, tz: str) -> None:
            self.tz = tz
            self.last_http_status: int | None = None

    @registry.action("save_item", schema=_SavePayload, description="Save item")
    def _apply_save(payload: _SavePayload, ctx: _CustomCtx) -> dict[str, Any]:
        if payload.item == "fail-422":
            ctx.last_http_status = 422
            raise RuntimeError("domain validation failed")
        saved_items.append(f"{payload.item}@{ctx.tz}")
        return {"summary": f"Saved {payload.item}", "undo_payload": {"val": f"{payload.item}@{ctx.tz}"}}

    @registry.register_undo("save_item")
    def _undo_save(undo_payload: dict[str, Any], ctx: _CustomCtx) -> dict[str, Any]:
        saved_items.remove(undo_payload["val"])
        return {"summary": "Undid save"}

    store = _TransactionalAdvisorStore()
    seen_stream_kwargs: list[dict[str, Any]] = []
    seen_cancel_scopes: list[str] = []
    async_hooks_called: list[str] = []

    class _RichRunner:
        async def cancel(self, scope_id: str) -> bool:
            seen_cancel_scopes.append(scope_id)
            return True

        async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
            seen_stream_kwargs.append(dict(kwargs))
            yield {
                "type": "done",
                "clean_text": "Proposed two items.",
                "conversation_id": "conv-rich",
                "proposals": [
                    {
                        "id": "p-keep",
                        "action": "save_item",
                        "title": "Keep",
                        "summary": "Keep this",
                        "payload": {"item": "milk"},
                        "status": "pending",
                    },
                    {
                        "id": "p-drop",
                        "action": "unregistered_action",
                        "title": "Drop",
                        "summary": "Should be filtered",
                        "payload": {},
                        "status": "pending",
                    },
                    {
                        "id": "p-dismiss",
                        "action": "save_item",
                        "title": "Dismiss me",
                        "summary": "Will be dismissed",
                        "payload": {"item": "eggs"},
                        "status": "pending",
                    },
                    {
                        "id": "p-fail",
                        "action": "save_item",
                        "title": "Fail me",
                        "summary": "Triggers custom status",
                        "payload": {"item": "fail-422"},
                        "status": "pending",
                    },
                ],
                "model": kwargs.get("model", "gemini-3-flash"),
                "usage": {"input_tokens": 3, "output_tokens": 4},
            }

    custom_ws = tmp_path / "custom-lesson-ws"
    custom_ws.mkdir()

    async def _async_prepare(
        user: dict[str, Any],
        body: Any,
        ws: Path,
        thread: dict[str, Any] | None,
        request: Request,
    ) -> TurnPrepResult:
        async_hooks_called.append(f"prepare:{getattr(body, 'lesson_id', '')}:{request.headers.get('x-timezone', '')}")
        return TurnPrepResult(
            prompt=f"Lesson prompt: {body.message}",
            workspace_dir=custom_ws,
            model="gemini-custom-model",
            effort="low",
            active_tab="atlas",
            bridges_status={"portfolio": "ok"},
            extra_done_data={"lesson_extra": True},
        )

    async def _async_record_usage(user: dict[str, Any], used_model: str, usage: dict[str, Any]) -> None:
        async_hooks_called.append(f"usage:{used_model}")

    async def _async_on_done(
        user: dict[str, Any],
        body: Any,
        done_ev: dict[str, Any],
        thread: dict[str, Any] | None,
        ws: Path,
        request: Request,
    ) -> dict[str, Any]:
        async_hooks_called.append(f"done:{ws.name}")
        return {"artifacts": ["demo.html"]}

    app = FastAPI()
    register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        runner=_RichRunner(),
        proposal_registry=registry,
        store=store,
        prefix="/api/advisor",
        scope_id_builder=lambda u, tid: f"scope:{u['id']}:{tid or 'root'}",
        thread_list_filter=lambda u, req: {"lesson_id": req.query_params["lesson_id"]}
        if "lesson_id" in req.query_params
        else None,
        prepare_turn=_async_prepare,
        record_usage=_async_record_usage,
        on_turn_done=_async_on_done,
        proposal_context_builder=lambda u, req: _CustomCtx(req.headers.get("x-timezone", "UTC")),
        filter_unregistered_proposals=True,
        proposal_error_status=lambda exc, ctx: ctx.last_http_status or exc.status_code,
    )

    client = TestClient(app)

    # Create threads with extra fields (lesson_id) and filter via thread_list_filter
    t1 = client.post("/api/advisor/threads", json={"lesson_id": "L1"}).json()["thread"]
    client.post("/api/advisor/threads", json={"lesson_id": "L2"})
    assert len(client.get("/api/advisor/threads?lesson_id=L1").json()["threads"]) == 1
    assert len(client.get("/api/advisor/threads?lesson_id=L2").json()["threads"]) == 1

    # Stream via canonical /api/advisor/stream with extra payload + X-Timezone header
    sse = client.post(
        "/api/advisor/stream",
        json={"thread_id": t1["id"], "message": "Plan my groceries\nSecond line", "lesson_id": "L1"},
        headers={"X-Timezone": "America/Chicago"},
    )
    assert sse.status_code == 200
    assert '"lesson_extra": true' in sse.text
    assert '"artifacts": ["demo.html"]' in sse.text
    # Unregistered proposal was filtered out
    assert "p-drop" not in sse.text
    assert "p-keep" in sse.text

    # First-message auto-titling updated the default title from the first line
    detail = client.get(f"/api/advisor/threads/{t1['id']}").json()
    assert detail["thread"]["title"] == "Plan my groceries"
    assert len(detail["messages"]) == 2
    assert len(detail["proposals"]) == 3

    # Verify TurnPrepResult overrides + async hooks
    assert seen_stream_kwargs[0]["prompt"] == "Lesson prompt: Plan my groceries\nSecond line"
    assert seen_stream_kwargs[0]["workspace_dir"] == custom_ws
    assert seen_stream_kwargs[0]["model"] == "gemini-custom-model"
    assert seen_stream_kwargs[0]["effort"] == "low"
    assert seen_stream_kwargs[0]["active_tab"] == "atlas"
    assert seen_stream_kwargs[0]["bridges_status"] == {"portfolio": "ok"}
    assert seen_stream_kwargs[0]["scope_id"] == f"scope:user-7:{t1['id']}"
    assert async_hooks_called == [
        "prepare:L1:America/Chicago",
        "usage:gemini-custom-model",
        f"done:{custom_ws.name}",
    ]

    # Follow-up message keeps auto-titled thread title
    sse2 = client.post("/api/advisor/stream", json={"thread_id": t1["id"], "message": "Followup"})
    assert sse2.status_code == 200
    assert client.get(f"/api/advisor/threads/{t1['id']}").json()["thread"]["title"] == "Plan my groceries"

    # Canonical /proposals/apply (with transaction + request tz forwarding + idempotency)
    tx_before = store.tx_commits
    app_resp = client.post(
        "/api/advisor/proposals/apply",
        json={"proposal_id": "p-keep"},
        headers={"X-Timezone": "America/Chicago"},
    )
    assert app_resp.status_code == 200
    assert saved_items == ["milk@America/Chicago"]
    assert store.tx_commits == tx_before + 1

    # Re-applying via canonical endpoint is idempotent
    idem = client.post("/api/advisor/proposals/apply", json={"proposal_id": "p-keep"})
    assert idem.status_code == 200 and idem.json()["already_applied"] is True
    assert saved_items == ["milk@America/Chicago"]

    # Missing proposal ID returns clean 404
    assert client.post("/api/advisor/proposals/apply", json={"proposal_id": "p-missing"}).status_code == 404

    # Failing proposal uses proposal_error_status (422) AND rolls back transaction
    rb_before = store.tx_rollbacks
    fail_resp = client.post("/api/advisor/proposals/apply", json={"proposal_id": "p-fail"})
    assert fail_resp.status_code == 422
    assert store.tx_rollbacks == rb_before + 1

    # Canonical /proposals/dismiss
    dis = client.post(
        "/api/advisor/proposals/dismiss",
        json={"proposal_id": "p-dismiss", "reason": "not needed"},
    )
    assert dis.status_code == 200 and dis.json()["dismissed"][0]["status"] == "dismissed"

    # Canonical /proposals/undo + transaction
    undo = client.post("/api/advisor/proposals/undo", json={"proposal_id": "p-keep"})
    assert undo.status_code == 200 and saved_items == []

    # Cancel uses scope_id_builder
    cancel_resp = client.post("/api/advisor/cancel", json={"thread_id": t1["id"]})
    assert cancel_resp.status_code == 200 and cancel_resp.json()["cancelled"] is True
    assert seen_cancel_scopes[-1] == f"scope:user-7:{t1['id']}"


def test_advisor_proposal_cache_concurrent_thread_safety(tmp_path: Path) -> None:
    cfg = _make_demo_settings(tmp_path, dev_bypass_email="admin@example.com")
    signer = TokenSigner(cfg.app_secret_key, cookie_name="demo_session", salt="demo-v1")
    current_user = make_current_user_dependency(cfg, signer)
    registry = ProposalRegistry(app_key="demo", fence_tag="demo-proposal")

    @registry.action("noop", description="No-op")
    def _noop(payload: dict[str, Any], ctx: Any) -> dict[str, Any]:
        return {"summary": "ok"}

    app = FastAPI()
    register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        runner=_FakeRunner(),
        proposal_registry=registry,
        store=None,
        max_proposal_cache=32,
    )
    client = TestClient(app)

    errors: list[Exception] = []
    barrier = threading.Barrier(8)

    def _worker(idx: int) -> None:
        try:
            barrier.wait()
            for j in range(15):
                pid = f"p-{idx}-{j}"
                resp = client.post(
                    "/api/advisor/proposals/apply",
                    json={"id": pid, "action": "noop", "payload": {}},
                )
                assert resp.status_code == 200
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []


def test_register_shell_routes_declarative_sw_config_and_extra_file(tmp_path: Path) -> None:
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><html><head><!-- TOOLBOX_UI_HEAD --></head></html>", encoding="utf-8")
    (static / "styles.css").write_text("body {}\n", encoding="utf-8")
    (static / "app.js").write_text("console.log('ok');\n", encoding="utf-8")
    (static / "manifest.json").write_text(json.dumps({"name": "Demo", "start_url": "/"}), encoding="utf-8")
    (static / "sw-extra.js").write_text('const EXTRA_TAG = "from-sw-extra";\n', encoding="utf-8")

    cfg = _make_demo_settings(tmp_path)

    # Path traversal rejected eagerly during register_shell_routes
    bad_app = FastAPI()
    with pytest.raises(ValueError):
        register_shell_routes(bad_app, settings=cfg, static_dir=static, extra_sw_routes_file="../escape.js")

    app = FastAPI()
    register_shell_routes(
        app,
        settings=cfg,
        static_dir=static,
        sw_cacheable_api_paths=["/api/items", "/api/tags"],
        sw_offline_header="X-Demo-Offline-Cache",
        sw_extra_keep_caches=["demo-media-v1"],
        extra_sw_routes_file="sw-extra.js",
    )
    client = TestClient(app)
    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    sw_text = sw_resp.text
    assert 'const EXTRA_TAG = "from-sw-extra";' in sw_text

    import re

    m = re.search(r"self\.__TOOLBOX_SW__ = (\{[\s\S]*?\n\});", sw_text)
    assert m is not None
    sw_cfg = json.loads(m.group(1))
    assert sw_cfg["cacheableApiPaths"] == ["/api/items", "/api/tags"]
    assert sw_cfg["offlineHeader"] == "X-Demo-Offline-Cache"
    assert sw_cfg["extraKeepCaches"] == ["demo-media-v1"]
    assert any(u.endswith("/app.js") for u in sw_cfg["extraPrecache"])
    assert not any(u.endswith("/sw-extra.js") for u in sw_cfg["extraPrecache"])


def test_gzip_middleware_never_buffers_sse_chunks_and_compresses_assets(tmp_path: Path) -> None:
    import gzip

    from fastapi.responses import Response, StreamingResponse

    from toolbox_core.runtime import install_gzip_middleware

    gate = asyncio.Event()
    chunk1_sent = asyncio.Event()

    app = FastAPI()
    install_gzip_middleware(app, minimum_size=500, compresslevel=5)
    # Idempotent second call must not double-wrap
    install_gzip_middleware(app, minimum_size=500, compresslevel=5)

    @app.get("/sse")
    async def sse_route() -> StreamingResponse:
        async def _gen():
            yield "event: delta\ndata: " + ("hello " * 120) + "\n\n"
            chunk1_sent.set()
            await gate.wait()
            yield "event: done\ndata: {}\n\n"

        return StreamingResponse(_gen(), media_type="text/event-stream; charset=utf-8")

    @app.get("/big")
    def big_route() -> Response:
        return Response(content=("toolbox-payload-" * 80).encode("utf-8"), media_type="application/javascript")

    @app.get("/small")
    def small_route() -> Response:
        return Response(content=b"tiny", media_type="text/plain")

    @app.get("/empty")
    def empty_route() -> Response:
        return Response(status_code=204)

    @app.get("/png")
    def png_route() -> Response:
        return Response(content=b"\x89PNG\r\n\x1a\n" + (b"0" * 1024), media_type="image/png")

    @app.get("/preencoded")
    def preencoded_route() -> Response:
        return Response(
            content=b"x" * 1024,
            media_type="text/plain",
            headers={"Content-Encoding": "br"},
        )

    # 1. Prove chunk 1 flushes immediately over raw ASGI BEFORE chunk 2 is released by gate
    async def _run_sse_asgi_proof() -> None:
        start_msg: dict[str, Any] = {}
        received_chunks: list[bytes] = []
        first_chunk_arrived = asyncio.Event()
        disconnect_event = asyncio.Event()
        body_sent = False

        async def _receive() -> dict[str, Any]:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await disconnect_event.wait()
            return {"type": "http.disconnect"}

        async def _send(message: Any) -> None:
            if message["type"] == "http.response.start":
                start_msg.update(message)
            elif message["type"] == "http.response.body":
                body = bytes(message.get("body", b""))
                if body:
                    received_chunks.append(body)
                    first_chunk_arrived.set()

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/sse",
            "raw_path": b"/sse",
            "query_string": b"",
            "headers": [(b"accept-encoding", b"gzip, deflate")],
            "client": ("127.0.0.1", 12345),
            "server": ("127.0.0.1", 8080),
        }

        task = asyncio.create_task(app(scope, _receive, _send))
        try:
            # Chunk 1 MUST arrive while gate is still unset (zero buffering!)
            await asyncio.wait_for(first_chunk_arrived.wait(), timeout=2.0)
            assert chunk1_sent.is_set()
            assert not gate.is_set()
            assert len(received_chunks) == 1
            assert b"event: delta" in received_chunks[0]
            resp_headers = {k.lower(): v for k, v in start_msg.get("headers", [])}
            assert b"content-encoding" not in resp_headers

            # Now release chunk 2
            gate.set()
            await asyncio.wait_for(task, timeout=2.0)
            assert len(received_chunks) == 2
            assert b"event: done" in received_chunks[1]
        finally:
            if not task.done():
                gate.set()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(_run_sse_asgi_proof())

    # 2. Verify standard HTTP compression + bypass behaviors via raw ASGI/TestClient
    client = TestClient(app)

    r_big = client.get("/big", headers={"Accept-Encoding": "gzip"})
    assert r_big.status_code == 200
    assert r_big.headers.get("content-encoding") == "gzip"
    assert "accept-encoding" in (r_big.headers.get("vary") or "").lower()
    assert r_big.text == "toolbox-payload-" * 80

    # gzip;q=0 must not compress
    r_q0 = client.get("/big", headers={"Accept-Encoding": "gzip;q=0"})
    assert r_q0.status_code == 200
    assert "content-encoding" not in r_q0.headers
    assert "accept-encoding" in (r_q0.headers.get("vary") or "").lower()

    # Small body, 204, image/png, and pre-encoded responses bypass compression
    r_small = client.get("/small", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in r_small.headers

    r_empty = client.get("/empty", headers={"Accept-Encoding": "gzip"})
    assert r_empty.status_code == 204
    assert "content-encoding" not in r_empty.headers

    r_png = client.get("/png", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in r_png.headers

    r_pre = client.get("/preencoded", headers={"Accept-Encoding": "gzip"})
    assert r_pre.headers.get("content-encoding") == "br"
    # Verify gzip module sanity on raw ASGI compressed bytes
    assert gzip.decompress(gzip.compress(b"ok")) == b"ok"


def test_register_shell_routes_head_order_generic_icons_etag_304_and_csp(tmp_path: Path) -> None:
    import re

    from toolbox_core.csp import extract_importmap_sha256

    static = tmp_path / "static"
    (static / "js").mkdir(parents=True)
    (static / "index.html").write_text(
        "<!doctype html><html><head>\n"
        '  <link rel="icon" href="/static/icon.svg" type="image/svg+xml">\n'
        '  <link rel="apple-touch-icon" href="/static/icon-192.png">\n'
        "  <!-- TOOLBOX_UI_HEAD -->\n"
        '  <link rel="stylesheet" href="/static/styles.css">\n'
        "</head><body>\n"
        '  <img src="/static/icon.svg" alt="">\n'
        '  <img src="/static/does-not-exist.svg" alt="">\n'
        '  <script type="module" src="/static/app.js"></script>\n'
        "</body></html>\n",
        encoding="utf-8",
    )
    (static / "styles.css").write_text("body { margin: 0; }\n" * 60, encoding="utf-8")
    (static / "icon.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>', encoding="utf-8")
    (static / "icon-192.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    (static / "app.js").write_text(
        'import { showToast } from "toolbox-ui";\n'
        'import { helper } from "./js/helper.js";\n'
        "void showToast; void helper;\n",
        encoding="utf-8",
    )
    (static / "js" / "helper.js").write_text("export const helper = 42;\n", encoding="utf-8")
    (static / "plan.js").write_text("export const unreachable = true;\n", encoding="utf-8")
    (static / "manifest.json").write_text(json.dumps({"name": "Demo", "start_url": "/"}), encoding="utf-8")

    cfg = _make_demo_settings(tmp_path)
    app = FastAPI()
    static_url = register_shell_routes(app, settings=cfg, static_dir=static, include_advisor=True)
    client = TestClient(app)

    idx = client.get("/", headers={"Accept-Encoding": "gzip"})
    assert idx.status_code == 200
    assert idx.headers.get("content-encoding") == "gzip"
    html = idx.text

    # Exact <head> order: toolbox_ui_head_tags -> <script type="importmap"> -> <link rel="modulepreload">
    pos_tokens = html.index("tokens.css")
    pos_importmap = html.index('<script type="importmap">')
    pos_preload = html.index('<link rel="modulepreload"')
    assert pos_tokens < pos_importmap < pos_preload

    # Reached modules are preloaded; entry app.js and unreachable plan.js are NOT
    assert f'<link rel="modulepreload" href="{static_url("js/helper.js")}">' in html
    assert f'<link rel="modulepreload" href="{static_url("app.js")}">' not in html
    assert "plan.js" not in html
    assert re.search(r'<link rel="modulepreload" href="/_toolbox/ui/v/[0-9a-f]{12}/ui\.js">', html)

    # Generic _STATIC_ATTR_RE rewrites icon.svg, icon-192.png, styles.css, app.js (leaving missing files intact)
    assert f'href="{static_url("icon.svg")}"' in html
    assert f'src="{static_url("icon.svg")}"' in html
    assert f'href="{static_url("icon-192.png")}"' in html
    assert f'href="{static_url("styles.css")}"' in html
    assert f'src="{static_url("app.js")}"' in html
    assert 'src="/static/does-not-exist.svg"' in html

    # Enforcing CSP with exact importmap SHA-256
    csp = idx.headers["Content-Security-Policy"]
    im_hash = extract_importmap_sha256(html)
    assert im_hash is not None and im_hash in csp

    # Weak ETag + Accept-Encoding: gzip -> 304 Not Modified without Content-Encoding
    css_url = static_url("styles.css")
    r_css = client.get(css_url, headers={"Accept-Encoding": "gzip"})
    assert r_css.status_code == 200
    assert r_css.headers.get("content-encoding") == "gzip"
    etag = r_css.headers["etag"]
    assert etag.startswith('W/"')
    r_304 = client.get(css_url, headers={"Accept-Encoding": "gzip", "If-None-Match": etag})
    assert r_304.status_code == 304
    assert r_304.content == b""
    assert "content-encoding" not in r_304.headers

    # /sw.js auto-precaches .svg and .png icons alongside JS/CSS
    sw = client.get("/sw.js")
    assert static_url("icon.svg") in sw.text
    assert static_url("icon-192.png") in sw.text


def test_register_auth_routes_google_redirect_flow_and_csrf_guards(tmp_path: Path) -> None:
    from toolbox_core.auth import AuthError, install_origin_csrf_middleware

    cfg = _make_demo_settings(tmp_path, dev_bypass_email="")
    signer = TokenSigner(cfg.app_secret_key, cookie_name="demo_session", salt="demo-redirect-v1")
    current_user = make_current_user_dependency(cfg, signer, allow_implicit_dev_bypass=False)

    def _verifier(cred: str, _cid: str) -> dict[str, str]:
        if cred == "valid-admin":
            return {"email": "admin@example.com", "name": "Admin"}
        if cred == "valid-outsider":
            return {"email": "outsider@example.com", "name": "Outsider"}
        raise AuthError("Invalid token.")

    app = FastAPI()
    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.origin,))
    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=current_user,
        google_verifier=_verifier,
        auth_rate_limit=(6, 60.0),
    )

    client = TestClient(app, base_url="http://127.0.0.1:8255")

    # 1. Malicious third-party Origin is blocked even though route is exempt from generic middleware
    bad_origin = client.post(
        "/api/auth/google/redirect",
        data={"credential": "valid-admin", "g_csrf_token": "tok-1"},
        headers={
            "Origin": "https://evil.example",
            "Sec-Fetch-Site": "cross-site",
            "Cookie": "g_csrf_token=tok-1",
        },
        follow_redirects=False,
    )
    assert bad_origin.status_code == 403
    assert "text/html" in bad_origin.headers["content-type"]

    # 2. Missing or mismatched g_csrf_token double-submit cookie is rejected
    missing_csrf = client.post(
        "/api/auth/google/redirect",
        data={"credential": "valid-admin", "g_csrf_token": "tok-2"},
        headers={"Origin": "https://accounts.google.com", "Sec-Fetch-Site": "cross-site"},
        follow_redirects=False,
    )
    assert missing_csrf.status_code == 403

    mismatch_csrf = client.post(
        "/api/auth/google/redirect",
        data={"credential": "valid-admin", "g_csrf_token": "tok-body"},
        headers={
            "Origin": "https://accounts.google.com",
            "Sec-Fetch-Site": "cross-site",
            "Cookie": "g_csrf_token=tok-cookie",
        },
        follow_redirects=False,
    )
    assert mismatch_csrf.status_code == 403

    # 3. Valid token for non-allowlisted user renders clean 403 error card
    outsider = client.post(
        "/api/auth/google/redirect",
        data={"credential": "valid-outsider", "g_csrf_token": "tok-3"},
        headers={
            "Origin": "https://accounts.google.com",
            "Sec-Fetch-Site": "cross-site",
            "Cookie": "g_csrf_token=tok-3",
        },
        follow_redirects=False,
    )
    assert outsider.status_code == 403
    assert "not on the allowlist" in outsider.text

    # 4. Valid Google redirect POST sets session cookie and redirects 303 to /
    ok = client.post(
        "/api/auth/google/redirect",
        data={"credential": "valid-admin", "g_csrf_token": "tok-ok"},
        headers={
            "Origin": "https://accounts.google.com",
            "Sec-Fetch-Site": "cross-site",
            "Cookie": "g_csrf_token=tok-ok",
        },
        follow_redirects=False,
    )
    assert ok.status_code == 303
    assert ok.headers["location"] == "/"
    assert ok.cookies.get("demo_session")

    boot = client.get("/api/bootstrap")
    assert boot.status_code == 200
    assert boot.json()["authenticated"] is True
    assert boot.json()["user"]["email"] == "admin@example.com"

    # 5. Rate limit applies to redirect endpoint too (6 requests allowed in window; 7th returns 429 HTML)
    _sixth = client.post(
        "/api/auth/google/redirect",
        data={"credential": "bad", "g_csrf_token": "tok-6"},
        headers={
            "Origin": "https://accounts.google.com",
            "Sec-Fetch-Site": "cross-site",
            "Cookie": "g_csrf_token=tok-6",
        },
        follow_redirects=False,
    )
    assert _sixth.status_code == 403
    throttled = client.post(
        "/api/auth/google/redirect",
        data={"credential": "valid-admin", "g_csrf_token": "tok-7"},
        headers={
            "Origin": "https://accounts.google.com",
            "Sec-Fetch-Site": "cross-site",
            "Cookie": "g_csrf_token=tok-7",
        },
        follow_redirects=False,
    )
    assert throttled.status_code == 429
    assert int(throttled.headers.get("retry-after", "0")) >= 1
    assert "text/html" in throttled.headers["content-type"]
