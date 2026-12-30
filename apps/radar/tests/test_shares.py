"""Public Item Sharing API and delete-cascade tests for Radar."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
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
    cfg = Settings(
        app_key="radar",
        app_name="Radar",
        tagline="Test Radar",
        origin="http://127.0.0.1:8210",
        port=8210,
        app_secret_key="a" * 64,
        google_oauth_client_id="test-client.apps.googleusercontent.com",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        allowlist_file=None,
        wake_origin="",
        base_domain="example.com",
        dev_bypass_email=email,
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "radar.db",
        activity_file=tmp_path / "data" / ".last-active",
        gemini_api_key="fake-key",
    )
    stub = share_client or _FakeShareClient()
    app = create_app(settings=cfg, share_client=stub)
    tc = TestClient(app, headers={"Origin": cfg.origin})
    return tc, stub


def test_radar_share_place_scrubs_private_visits_and_cascades_delete(tmp_path: Path) -> None:
    tc, stub = _make_client(tmp_path)
    tc.patch("/api/suite/settings", json={"share_name": "Jordan"})

    place_resp = tc.post(
        "/api/places",
        json={
            "name": "L'Industrie Pizzeria",
            "category": "Restaurant",
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Williamsburg",
            "address": "254 S 2nd St, Brooklyn, NY",
            "price_level": "$$",
            "google_maps_url": "https://maps.google.com/?cid=12345",
            "website_url": "https://www.lindustriebk.com",
            "tags": ["Pizza", "Casual"],
            "status": "visited",
            "rating": "Great",
            "recommended_by": "SECRET_FRIEND_NAME",
            "description": "Crisp New York slices with burrata.",
            "notes": "SECRET_PRIVATE_RESTAURANT_NOTE",
            "verify": False,
        },
    )
    assert place_resp.status_code == 200
    place_id = place_resp.json()["place"]["id"]

    # Log a private visit that must NEVER leak into the public share
    tc.post(
        f"/api/places/{place_id}/visits",
        json={"visited_on": "2026-12-15", "notes": "SECRET_VISIT_LOG_NOTE"},
    )

    pub = tc.post(
        "/api/shares",
        json={
            "item_type": "place",
            "item_id": place_id,
            "include_rating": True,
            "personal_note": "Get the burrata slice.",
            "include_byline": True,
        },
    )
    assert pub.status_code == 200
    slug = pub.json()["share"]["slug"]
    card = stub.published[slug]

    assert card["kind"] == "place"
    assert card["badge"] == "Restaurant"
    assert card["title"] == "L'Industrie Pizzeria"
    assert card["shared_by"] == "Jordan"
    assert card["personal_note"] == "Get the burrata slice."
    assert any(a["label"] == "Open in Google Maps" for a in card["actions"])
    assert any(a["label"] == "Website" for a in card["actions"])

    serialized = str(card)
    assert "admin@example.com" not in serialized
    assert "SECRET_FRIEND_NAME" not in serialized
    assert "SECRET_PRIVATE_RESTAURANT_NOTE" not in serialized
    assert "SECRET_VISIT_LOG_NOTE" not in serialized

    # Delete place cascades revocation
    del_resp = tc.delete(f"/api/places/{place_id}")
    assert del_resp.status_code == 200
    assert slug in stub.deleted


def test_radar_share_event_scrubs_private_notes_and_cascades_delete(tmp_path: Path) -> None:
    tc, stub = _make_client(tmp_path)

    ev_resp = tc.post(
        "/api/events",
        json={
            "title": "Evening Jazz at the Garden",
            "category": "Concert & Music",
            "venue_name": "Botanic Garden",
            "city": "New York",
            "area": "Brooklyn",
            "start_date": "2027-06-18",
            "start_time": "19:00",
            "end_time": "21:00",
            "cost_note": "$20",
            "ticket_url": "https://example.com/tickets",
            "description": "Outdoor summer quartet.",
            "notes": "SECRET_PRIVATE_EVENT_NOTE",
            "recommended_by": "SECRET_RECOMMENDER",
        },
    )
    assert ev_resp.status_code == 200
    event_id = ev_resp.json()["event"]["id"]

    pub = tc.post(
        "/api/shares",
        json={
            "item_type": "event",
            "item_id": event_id,
            "include_rating": False,
            "personal_note": "Bring a blanket.",
            "include_byline": False,
        },
    )
    assert pub.status_code == 200
    slug = pub.json()["share"]["slug"]
    card = stub.published[slug]

    assert card["kind"] == "event"
    assert card["title"] == "Evening Jazz at the Garden"
    assert card["personal_note"] == "Bring a blanket."
    assert not card.get("ics_content")
    assert "SECRET_PRIVATE_EVENT_NOTE" not in str(card)
    assert "SECRET_RECOMMENDER" not in str(card)
    assert any(a["label"] == "Tickets" and a["url"] == "https://example.com/tickets" for a in card["actions"])
    assert not any(".ics" in a["url"] for a in card["actions"])

    # Delete event revokes share
    assert tc.delete(f"/api/events/{event_id}").status_code == 200
    assert slug in stub.deleted
