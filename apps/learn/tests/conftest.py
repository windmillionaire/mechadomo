"""Shared test fixtures and static-bundle helpers for Learn."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import APP_KEY, APP_NAME, APP_TAGLINE, ENV_PREFIX, Settings
from app.main import create_learn_app
from toolbox_core.memory import MemoryBridgeClient

APP_DIR = Path(__file__).resolve().parents[1]
STATIC_DIR = APP_DIR / "app" / "static"


class FakeMemoryBridge(MemoryBridgeClient):
    """In-memory stand-in for MemoryBridgeClient used by Learn integration tests."""

    def __init__(self, *, public_origin: str = "https://memory.example.com") -> None:
        super().__init__(bridge_url="http://127.0.0.1:8220/internal/context", bridge_token="test-mem-tok")
        self._public_origin = public_origin
        self.cards_by_email: dict[str, list[dict[str, Any]]] = {}
        self.uploaded_media: list[tuple[str, bytes, str, str]] = []

    @property
    def is_configured(self) -> bool:
        return True

    def resolve_public_origin(self) -> str:
        return self._public_origin

    def list_decks(self, email: str) -> list[dict[str, Any]]:
        em = email.strip().lower()
        counts: dict[str, int] = {}
        for c in self.cards_by_email.get(em, []):
            d = str(c.get("deck_name") or "General")
            counts[d] = counts.get(d, 0) + 1
        return [
            {"id": f"dck_{idx}", "name": name, "total_cards": cnt, "due_count": cnt}
            for idx, (name, cnt) in enumerate(sorted(counts.items()))
        ]

    def get_summary(self, email: str, *, source_app: str = "") -> dict[str, Any]:
        em = email.strip().lower()
        cards = self.cards_by_email.get(em, [])
        if source_app:
            cards = [c for c in cards if c.get("source_app") == source_app]
        by_source: dict[str, dict[str, int]] = {}
        by_deck: dict[str, dict[str, int]] = {}
        for c in cards:
            sid = str(c.get("source_id") or "")
            if sid:
                bucket = by_source.setdefault(sid, {"total": 0, "due": 0})
                bucket["total"] += 1
                bucket["due"] += 1
            dname = str(c.get("deck_name") or "General")
            dbucket = by_deck.setdefault(dname, {"total": 0, "due": 0})
            dbucket["total"] += 1
            dbucket["due"] += 1
        return {
            "due_count": len(cards),
            "total_cards": len(cards),
            "reviewed_today": 0,
            "by_source_id": by_source,
            "by_deck": by_deck,
        }

    def list_source_cards(self, email: str, *, source_app: str, source_id: str = "") -> list[dict[str, Any]]:
        em = email.strip().lower()
        out = [c for c in self.cards_by_email.get(em, []) if c.get("source_app") == source_app]
        if source_id:
            out = [c for c in out if str(c.get("source_id") or "") == source_id]
        return [dict(c) for c in out]

    def create_card(
        self,
        email: str,
        card_payload: Mapping[str, Any],
        *,
        media_bytes: bytes | None = None,
        media_mime: str = "",
        media_filename: str = "",
    ) -> dict[str, Any]:
        em = email.strip().lower()
        cid = f"crd_{uuid.uuid4().hex[:10]}"
        front_media_url = ""
        if media_bytes:
            self.uploaded_media.append((cid, media_bytes, media_mime, media_filename))
            front_media_url = f"/api/cards/{cid}/media/front"
        card = {
            "id": cid,
            "deck_name": str(card_payload.get("deck") or "General"),
            "card_type": str(card_payload.get("card_type") or "basic"),
            "front": str(card_payload.get("front") or ""),
            "back": str(card_payload.get("back") or ""),
            "hint": str(card_payload.get("hint") or ""),
            "notes": str(card_payload.get("notes") or ""),
            "tags": list(card_payload.get("tags") or []),
            "svg_markup": str(card_payload.get("svg_markup") or ""),
            "front_media_url": front_media_url,
            "source_app": str(card_payload.get("source_app") or ""),
            "source_id": str(card_payload.get("source_id") or ""),
            "source_ref": dict(card_payload.get("source_ref") or {}),
            "source_label": str(card_payload.get("source_label") or ""),
            "source_url": str(card_payload.get("source_url") or ""),
            "state": "new",
            "suspended": False,
        }
        self.cards_by_email.setdefault(em, []).append(card)
        return dict(card)

    def create_cards_bulk(
        self,
        email: str,
        cards: Sequence[Mapping[str, Any]],
        *,
        deck: str = "",
        daily_new_limit: int | None = None,
        tts_dialect: str = "",
    ) -> dict[str, Any]:
        _ = (daily_new_limit, tts_dialect)
        created = []
        for item in cards:
            body = dict(item)
            if deck and not body.get("deck"):
                body["deck"] = deck
            created.append(self.create_card(email, body))
        return {"created": len(created), "skipped": 0, "cards": created}

    def delete_card(self, email: str, card_id: str) -> bool:
        em = email.strip().lower()
        items = self.cards_by_email.get(em, [])
        before = len(items)
        self.cards_by_email[em] = [c for c in items if c["id"] != card_id]
        return len(self.cards_by_email[em]) < before


def attach_fake_memory(app: Any, fake: FakeMemoryBridge | None = None) -> FakeMemoryBridge:
    """Bind a FakeMemoryBridge onto both app.state and register_memory_routes closure."""
    bridge = fake or FakeMemoryBridge()
    real_client = app.state.memory_bridge_client
    for attr in (
        "list_decks",
        "get_summary",
        "list_source_cards",
        "create_card",
        "create_cards_bulk",
        "delete_card",
        "resolve_public_origin",
    ):
        setattr(real_client, attr, getattr(bridge, attr))
    real_client._explicit_url = "http://127.0.0.1:8220/internal/context"
    real_client._explicit_token = "test-mem-tok"
    app.state.memory_origin_resolver = bridge.resolve_public_origin
    return bridge


def make_settings(
    tmp_path: Path,
    *,
    youtube_api_key: str = "",
    wake_origin: str = "",
    google_oauth_client_id: str = "",
    app_secret_key: str = "0" * 64,
    allowlist_file: Path | None = None,
    base_domain: str = "",
    member_emails: frozenset[str] | None = None,
    admin_auth_mode: str = "antigravity",
    gemini_api_key: str = "",
    origin: str = "http://127.0.0.1:8190",
) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        origin=origin,
        port=8190,
        app_secret_key=app_secret_key,
        google_oauth_client_id=google_oauth_client_id,
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}) if member_emails is None else member_emails,
        allowlist_file=allowlist_file,
        wake_origin=wake_origin,
        base_domain=base_domain,
        dev_bypass_email="admin@example.com",
        data_dir=data_dir,
        db_path=data_dir / "learn.db",
        activity_file=tmp_path / "last-active",
        env_prefix=ENV_PREFIX,
        gemini_api_key=gemini_api_key,
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        admin_auth_mode=admin_auth_mode,
        admin_default_model="auto",
        admin_default_effort="high",
        member_default_model="auto",
        member_default_effort="high",
        member_monthly_token_limit=0,
        root_dir=tmp_path,
        artifact_origin="http://127.0.0.1:8191",
        artifact_port=8191,
        youtube_api_key=youtube_api_key,
        fast_model="gemini-helium",
        lesson_model="gemini-helium",
        image_model="gemini-nano-banana-3",
    )


def authed_client(
    tmp_path: Path,
    *,
    youtube_api_key: str = "",
    with_memory: bool = True,
) -> tuple[TestClient, Settings]:
    settings = make_settings(tmp_path, youtube_api_key=youtube_api_key)
    app = create_learn_app(settings)
    if with_memory:
        app.state.fake_memory = attach_fake_memory(app)
    client = TestClient(app, base_url="http://127.0.0.1:8190")
    resp = client.post("/api/auth/dev")
    assert resp.status_code == 200
    return client, settings


def read_all_static_js(static_dir: Path = STATIC_DIR) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(static_dir.rglob("*.js")))
