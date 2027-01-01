"""Public Item Sharing API, privacy-scrubbing, and delete-cascade tests for Picks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from conftest import make_settings
from fastapi.testclient import TestClient

from app.main import create_app


class _FakeShareClient:
    def __init__(self, *, configured: bool = True) -> None:
        self.configured = configured
        self.public_origin = "https://public.example.com"
        self.published: dict[str, dict[str, Any]] = {}
        self.deleted: list[str] = []

    def publish_share(self, slug: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.published[slug] = dict(payload)
        suffix = f"-{payload['title_slug']}" if payload.get("title_slug") else ""
        return {"ok": True, "slug": slug, "public_url": f"{self.public_origin}/s/{slug}{suffix}"}

    def delete_share(self, slug: str) -> bool:
        self.deleted.append(slug)
        self.published.pop(slug, None)
        return True


def _make_client(
    tmp_path: Path,
    *,
    email: str = "admin@example.com",
    share_client: _FakeShareClient | None = None,
) -> tuple[TestClient, _FakeShareClient]:
    cfg = make_settings(
        tmp_path,
        dev_bypass_email=email,
        base_domain="example.com",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}),
    )
    stub = share_client or _FakeShareClient()
    app = create_app(settings=cfg, share_client=stub)
    tc = TestClient(app, headers={"Origin": cfg.origin})
    return tc, stub


def test_picks_share_book_scrubs_private_fields_and_cascades_delete(tmp_path: Path) -> None:
    tc, stub = _make_client(tmp_path)

    # Set suite-wide share name via unified Settings
    pref_resp = tc.patch("/api/suite/settings", json={"share_name": "Alex"})
    assert pref_resp.status_code == 200
    assert pref_resp.json()["suite_prefs"]["share_name"] == "Alex"

    # Bootstrap exposes share_enabled capability
    boot = tc.get("/api/bootstrap")
    assert boot.status_code == 200
    assert boot.json()["capabilities"]["share_enabled"] is True

    # Create a book with private notes, pass_reason, and external_id
    create_resp = tc.post(
        "/api/library",
        json={
            "medium": "book",
            "title": "Piranesi",
            "creator": "Susanna Clarke",
            "release_year": 2020,
            "genres": ["Fantasy"],
            "subgenre": "Labyrinthine mystery",
            "runtime_or_pages": "272 pp.",
            "cover_url": "https://covers.openlibrary.org/b/id/999-M.jpg",
            "description": "A man explores an infinite house filled with statues and tides.",
            "status": "consumed",
            "rating": "Great",
            "pass_reason": "SECRET_PASS_REASON",
            "notes": "SECRET_PRIVATE_SHELF_NOTE",
            "external_id": "SECRET_EXTERNAL_ID",
        },
    )
    assert create_resp.status_code == 200
    item_id = create_resp.json()["item"]["id"]

    # Publish share with curated note + rating + attribution
    pub_resp = tc.post(
        "/api/shares",
        json={
            "item_type": "book",
            "item_id": item_id,
            "include_rating": True,
            "personal_note": "Read it cold without spoilers.",
            "include_byline": True,
            "expires_in_days": 30,
        },
    )
    assert pub_resp.status_code == 200
    slug = pub_resp.json()["share"]["slug"]
    card = stub.published[slug]
    assert card["kind"] == "book"
    assert card["badge"] == "Book Pick"
    assert card["title"] == "Piranesi"
    assert card["rating"] == "Great"
    assert card["shared_by"] == "Alex"
    assert card["personal_note"] == "Read it cold without spoilers."
    assert card["suite_name"] == "Mechadomo"

    # Assert zero private field leakage
    serialized = str(card)
    assert "admin@example.com" not in serialized
    assert "SECRET_PASS_REASON" not in serialized
    assert "SECRET_PRIVATE_SHELF_NOTE" not in serialized
    assert "SECRET_EXTERNAL_ID" not in serialized

    # Settings -> This App includes active share
    settings_resp = tc.get("/api/suite/settings")
    assert settings_resp.status_code == 200
    assert settings_resp.json()["shares"]["supported"] is True
    assert settings_resp.json()["shares"]["shares_count"] == 1

    # Deleting the library item revokes the public share automatically
    del_resp = tc.delete(f"/api/library/{item_id}")
    assert del_resp.status_code == 200
    assert slug in stub.deleted

    after_settings = tc.get("/api/suite/settings").json()
    assert after_settings["shares"]["shares_count"] == 0


def test_picks_share_enforces_user_ownership(tmp_path: Path) -> None:
    stub = _FakeShareClient()
    admin_tc, _ = _make_client(tmp_path, email="admin@example.com", share_client=stub)
    item_id = admin_tc.post(
        "/api/library",
        json={"medium": "movie", "title": "Arrival", "creator": "Denis Villeneuve", "status": "want"},
    ).json()["item"]["id"]

    member_tc, _ = _make_client(tmp_path, email="member@example.com", share_client=stub)
    resp = member_tc.post(
        "/api/shares",
        json={"item_type": "movie", "item_id": item_id},
    )
    assert resp.status_code == 404
    assert stub.published == {}


def test_picks_share_movie_ignores_synthetic_trailer_search_urls(tmp_path: Path) -> None:
    from app.db import PicksDB

    stub = _FakeShareClient()
    cfg = make_settings(
        tmp_path,
        dev_bypass_email="admin@example.com",
        base_domain="example.com",
        admin_emails=frozenset({"admin@example.com"}),
    )
    app = create_app(settings=cfg, share_client=stub)
    tc = TestClient(app, headers={"Origin": cfg.origin})

    # Seed a legacy movie row that persisted a synthetic YouTube search URL directly in SQLite
    db = PicksDB(cfg.db_path)
    legacy_movie, _ = db.upsert_item(
        "admin@example.com",
        medium="movie",
        title="Arrival",
        creator="Denis Villeneuve",
        release_year=2016,
        trailer_url="https://www.youtube.com/results?search_query=Arrival+2016+official+trailer",
        status="consumed",
        rating="Great",
    )
    pub_legacy = tc.post(
        "/api/shares",
        json={"item_type": "movie", "item_id": legacy_movie["id"]},
    )
    assert pub_legacy.status_code == 200
    legacy_card = stub.published[pub_legacy.json()["share"]["slug"]]
    assert [a["label"] for a in legacy_card["actions"]] == ["Look up Movie"]
    assert legacy_card["actions"][0]["primary"] is True

    # Real YouTube watch URL renders Watch Trailer as the primary CTA
    real_movie, _ = db.upsert_item(
        "admin@example.com",
        medium="movie",
        title="Prisoners",
        creator="Denis Villeneuve",
        release_year=2013,
        trailer_url="https://www.youtube.com/watch?v=bpXfcTF6iVk",
        status="consumed",
        rating="Great",
    )
    pub_real = tc.post(
        "/api/shares",
        json={"item_type": "movie", "item_id": real_movie["id"]},
    )
    assert pub_real.status_code == 200
    real_card = stub.published[pub_real.json()["share"]["slug"]]
    assert [a["label"] for a in real_card["actions"]] == ["Watch Trailer", "Look up Movie"]
    assert real_card["actions"][0]["url"] == "https://www.youtube.com/watch?v=bpXfcTF6iVk"
    assert real_card["actions"][0]["primary"] is True
