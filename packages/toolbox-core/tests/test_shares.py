"""Unit tests for ``toolbox_core.shares`` and ``SuitePrefsDB.share_name``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from toolbox_core.app_routes import register_settings_routes
from toolbox_core.config import BaseToolboxSettings
from toolbox_core.preferences import SuitePrefsDB, normalize_share_name
from toolbox_core.shares import (
    ShareAction,
    ShareCard,
    ShareClientError,
    ShareFact,
    ShareOptions,
    SharePreview,
    ShareStoreMixin,
    WorkerShareClient,
    build_share_schema_sql,
    generate_share_slug,
    register_share_routes,
    revoke_item_share_best_effort,
    serialize_share_card,
    slugify_title,
)
from toolbox_core.sqlite import SQLiteDatabase


class _DemoShareDB(ShareStoreMixin, SQLiteDatabase):
    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        with self.transaction() as conn:
            conn.executescript(build_share_schema_sql("user_email"))


class _FakeShareClient:
    def __init__(self, *, configured: bool = True, public_origin: str = "https://public.example.com") -> None:
        self.configured = configured
        self.public_origin = public_origin
        self.published: dict[str, dict[str, Any]] = {}
        self.deleted: list[str] = []

    def publish_share(self, slug: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.configured:
            raise ShareClientError("Not configured", status_code=503)
        self.published[slug] = dict(payload)
        suffix = f"-{payload['title_slug']}" if payload.get("title_slug") else ""
        return {"ok": True, "slug": slug, "public_url": f"{self.public_origin}/s/{slug}{suffix}"}

    def delete_share(self, slug: str) -> bool:
        self.deleted.append(slug)
        self.published.pop(slug, None)
        return True


def _make_settings(tmp_path: Path, **overrides: Any) -> BaseToolboxSettings:
    defaults: dict[str, Any] = {
        "app_key": "picks",
        "app_name": "Picks",
        "tagline": "Test",
        "origin": "https://picks.example.com",
        "port": 8200,
        "app_secret_key": "a" * 64,
        "google_oauth_client_id": "cid",
        "admin_emails": frozenset({"admin@example.com"}),
        "member_emails": frozenset({"member@example.com"}),
        "allowlist_file": None,
        "wake_origin": "https://wake.example.com",
        "base_domain": "example.com",
        "dev_bypass_email": "",
        "data_dir": tmp_path,
        "db_path": tmp_path / "picks.db",
        "activity_file": tmp_path / "last-active",
        "share_api_token": "tok_" + "x" * 32,
        "suite_prefs_db": tmp_path / "suite_prefs.db",
    }
    defaults.update(overrides)
    return BaseToolboxSettings(**defaults)


def test_suite_prefs_share_name_validation_and_persistence(tmp_path: Path) -> None:
    db = SuitePrefsDB(tmp_path / "suite_prefs.db")
    assert db.get_prefs("alice@example.com")["share_name"] == ""
    assert db.get_bootstrap_prefs("alice@example.com")["share_name"] == ""

    updated = db.update_prefs("alice@example.com", {"share_name": "  Alex   R.  "})
    assert updated["share_name"] == "Alex R."
    assert db.get_bootstrap_prefs("alice@example.com")["share_name"] == "Alex R."

    with pytest.raises(ValueError, match="angle brackets"):
        db.update_prefs("alice@example.com", {"share_name": "<script>"})

    with pytest.raises(ValueError, match="at most 40"):
        db.update_prefs("alice@example.com", {"share_name": "a" * 41})

    cleared = db.update_prefs("alice@example.com", {"share_name": ""})
    assert cleared["share_name"] == ""
    assert normalize_share_name("  Bob\nSmith ", strict=False) == "Bob Smith"


def test_base_settings_share_origin_derivation(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    assert cfg.effective_share_public_origin == "https://public.example.com"
    assert cfg.effective_share_worker_url == "https://public.example.com"
    assert cfg.share_configured is True

    cfg_wake_only = _make_settings(tmp_path, base_domain="", wake_origin="https://wake.example.org")
    assert cfg_wake_only.effective_share_public_origin == "https://public.example.org"

    cfg_unconfigured = _make_settings(tmp_path, share_api_token="")
    assert cfg_unconfigured.share_configured is False


def test_serialize_share_card_sanitizes_urls_and_bounds() -> None:
    slug = generate_share_slug()
    assert len(slug) == 12
    assert slugify_title("L'Industrie Pizzeria — Williamsburg!") == "l-industrie-pizzeria-williamsburg"

    card = ShareCard(
        kind="book",
        badge="Book Pick",
        title="Piranesi",
        subtitle="Susanna Clarke · 2020",
        rating="Great",
        image_url="http://insecure.example.com/cover.jpg",
        meta_pills=("Fantasy", "fantasy", "Mystery"),
        facts=(ShareFact("Author", "Susanna Clarke"), ShareFact("", "ignored")),
        description="House of infinite halls.",
        personal_note="Loved every chapter.",
        shared_by="Alex",
        actions=(
            ShareAction("Bad JS", "javascript:alert(1)"),
            ShareAction("Relative", "/s/abcd1234ef56/local"),
            ShareAction("Lookup", "https://example.com/piranesi", primary=True),
        ),
    )
    payload = serialize_share_card(
        card,
        slug=slug,
        app_key="picks",
        app_name="Picks",
        suite_name="Mechadomo",
        repo_url="https://github.com/windmillionaire/mechadomo",
    )
    assert "image_url" not in payload
    assert payload["meta_pills"] == ["Fantasy", "Mystery"]
    assert payload["facts"] == [{"label": "Author", "value": "Susanna Clarke"}]
    assert payload["actions"] == [
        {"label": "Lookup", "url": "https://example.com/piranesi", "primary": True},
    ]
    assert payload["suite_name"] == "Mechadomo"
    assert payload["repo_url"] == "https://github.com/windmillionaire/mechadomo"


def test_register_share_routes_and_settings_auto_wiring(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = _DemoShareDB(tmp_path / "demo.db")
    prefs_db = SuitePrefsDB(tmp_path / "suite_prefs.db")
    prefs_db.update_prefs("admin@example.com", {"share_name": "Alex"})
    client_stub = _FakeShareClient()

    items: dict[str, dict[str, Any]] = {
        "bk_1": {
            "owner": "admin@example.com",
            "title": "Piranesi",
            "subtitle": "Susanna Clarke · 2020",
            "rating": "Great",
            "notes": "Private shelf note",
        }
    }

    def _current_user() -> dict[str, Any]:
        return {"email": "admin@example.com", "name": "Admin", "role": "admin"}

    def _build_book(user: dict[str, Any], item_id: str, options: ShareOptions) -> ShareCard | None:
        item = items.get(item_id)
        if not item or item["owner"] != user["email"]:
            return None
        return ShareCard(
            kind="book",
            badge="Book Pick",
            title=item["title"],
            subtitle=item["subtitle"],
            rating=item["rating"] if options.include_rating else "",
            personal_note=options.personal_note,
            shared_by=options.shared_by if options.include_byline else "",
        )

    def _preview_book(user: dict[str, Any], item_id: str) -> SharePreview | None:
        item = items.get(item_id)
        if not item or item["owner"] != user["email"]:
            return None
        return SharePreview(
            item_type="book",
            item_id=item_id,
            title=item["title"],
            subtitle=item["subtitle"],
            badge="Book Pick",
            rating=item["rating"],
            notes=item["notes"],
        )

    app = FastAPI()
    register_share_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        share_client=client_stub,
        store=store,
        card_builders={"book": _build_book},
        preview_builders={"book": _preview_book},
        suite_prefs_db=prefs_db,
    )
    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        suite_prefs_db=prefs_db,
    )

    tc = TestClient(app)

    # Preview returns share_name from SuitePrefsDB and existing private notes for optional copy
    prev = tc.get("/api/shares/item/book/bk_1")
    assert prev.status_code == 200
    prev_data = prev.json()
    assert prev_data["configured"] is True
    assert prev_data["share_name"] == "Alex"
    assert prev_data["preview"]["notes"] == "Private shelf note"
    assert prev_data["share"] is None

    # Publish link
    pub = tc.post(
        "/api/shares",
        json={
            "item_type": "book",
            "item_id": "bk_1",
            "include_rating": True,
            "personal_note": "Read this over a weekend.",
            "include_byline": True,
            "expires_in_days": 30,
        },
    )
    assert pub.status_code == 200
    pub_data = pub.json()
    slug = pub_data["share"]["slug"]
    assert pub_data["public_url"] == f"https://public.example.com/s/{slug}-piranesi"
    published = client_stub.published[slug]
    assert published["shared_by"] == "Alex"
    assert published["rating"] == "Great"
    assert published["personal_note"] == "Read this over a weekend."
    assert published["expires_at"]

    # Re-publishing updates the same slug in place
    upd = tc.post(
        "/api/shares",
        json={
            "item_type": "book",
            "item_id": "bk_1",
            "include_rating": False,
            "personal_note": "",
            "include_byline": False,
            "expires_in_days": None,
        },
    )
    assert upd.status_code == 200
    assert upd.json()["share"]["slug"] == slug
    assert "shared_by" not in client_stub.published[slug]
    assert "rating" not in client_stub.published[slug]

    # Unified Settings auto-discovers shares section + suite_prefs.share_name
    settings_resp = tc.get("/api/suite/settings")
    assert settings_resp.status_code == 200
    s_data = settings_resp.json()
    assert s_data["suite_prefs"]["share_name"] == "Alex"
    assert s_data["shares"]["supported"] is True
    assert s_data["shares"]["configured"] is True
    assert len(s_data["shares"]["shares"]) == 1
    assert s_data["shares"]["shares"][0]["slug"] == slug

    # Updating share_name via PATCH /api/suite/settings persists
    patch_resp = tc.patch("/api/suite/settings", json={"share_name": "A. Rivera"})
    assert patch_resp.status_code == 200
    assert patch_resp.json()["suite_prefs"]["share_name"] == "A. Rivera"

    # Best-effort revoke on item delete removes local + remote share
    assert revoke_item_share_best_effort(app, client_stub, "admin@example.com", "book", "bk_1") is True
    assert slug in client_stub.deleted
    assert store.list_public_shares("admin@example.com") == []


def test_worker_share_client_http_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _make_settings(tmp_path)
    client = WorkerShareClient(cfg, app_key="picks")
    calls: list[tuple[str, str, dict[str, Any]]] = []

    class _Resp:
        def __init__(self, status_code: int = 200, data: dict[str, Any] | None = None) -> None:
            self.status_code = status_code
            self.ok = 200 <= status_code < 300
            self._data = data or {"ok": True}
            self.text = ""

        def json(self) -> dict[str, Any]:
            return self._data

    def _fake_put(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float) -> _Resp:
        calls.append(("PUT", url, {"headers": headers, "json": json, "timeout": timeout}))
        return _Resp(200, {"ok": True, "slug": "abcd1234ef56", "public_url": "https://public.example.com/s/abcd1234ef56"})

    def _fake_delete(url: str, *, headers: dict[str, str], timeout: float) -> _Resp:
        calls.append(("DELETE", url, {"headers": headers, "timeout": timeout}))
        return _Resp(404)

    monkeypatch.setattr("toolbox_core.shares.requests.put", _fake_put)
    monkeypatch.setattr("toolbox_core.shares.requests.delete", _fake_delete)

    res = client.publish_share("abcd1234ef56", {"title": "Piranesi"})
    assert res["ok"] is True
    assert calls[0][0] == "PUT"
    assert calls[0][1] == "https://public.example.com/_toolbox/shares/abcd1234ef56"
    assert calls[0][2]["headers"]["Authorization"] == f"Bearer {cfg.share_api_token}"

    assert client.delete_share("abcd1234ef56") is True
    assert calls[1][0] == "DELETE"
