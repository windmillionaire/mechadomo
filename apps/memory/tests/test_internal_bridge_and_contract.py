"""Tests for Memory's loopback internal bridge API and full 20-point Mechadomo app contract."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from fastapi.testclient import TestClient
from toolbox_core.testing import assert_toolbox_app_contract

from app.config import Settings
from app.main import create_app


def test_internal_memory_bridge_auth_crud_and_sample_isolation(
    memory_settings: Settings,
) -> None:
    app = create_app(settings=memory_settings)
    client = TestClient(app, base_url="http://127.0.0.1:8220")
    tok = memory_settings.internal_context_token
    hdr = {"X-Internal-Context-Token": tok}

    # Rejects missing/bad token and proxy headers
    assert client.get("/internal/memory/decks?email=alice@example.test").status_code == 403
    assert (
        client.get(
            "/internal/memory/decks?email=alice@example.test",
            headers={**hdr, "X-Forwarded-For": "203.0.113.5"},
        ).status_code
        == 403
    )

    # Create card with multipart image copy over loopback bridge
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )
    payload = {
        "email": "alice@example.test",
        "deck": "Astrophysics",
        "front": "What is L2?",
        "back": "Second Sun-Earth Lagrange point.",
        "source_app": "learn",
        "source_id": "lsn_1",
        "source_ref": {"section_id": "sec_2"},
        "source_label": "Lagrange Points",
        "source_url": "https://learn.example.test/#lesson=lsn_1&section=sec_2",
        "dedupe_key": "learn:lsn_1:sec_2",
    }
    r_create = client.post(
        "/internal/memory/cards",
        headers=hdr,
        data={"payload_json": json.dumps(payload)},
        files={"file": ("orbit.png", png, "image/png")},
    )
    assert r_create.status_code == 200
    card = r_create.json()["card"]
    assert card["has_front_media"] is True
    assert card["source_app"] == "learn"
    assert card["source_ref"]["section_id"] == "sec_2"

    # Dedupe key prevents duplicates
    r_dup = client.post("/internal/memory/cards", headers=hdr, json=payload)
    assert r_dup.status_code == 200
    assert r_dup.json()["card"]["id"] == card["id"]

    # Summary & refs read-back
    r_sum = client.get("/internal/memory/summary?email=alice@example.test&source_app=learn", headers=hdr)
    assert r_sum.status_code == 200
    assert r_sum.json()["due_count"] == 1
    assert r_sum.json()["by_source_id"]["lsn_1"] == 1

    r_refs = client.get(
        "/internal/memory/cards?email=alice@example.test&source_app=learn&source_id=lsn_1",
        headers=hdr,
    )
    assert r_refs.status_code == 200
    assert len(r_refs.json()["cards"]) == 1

    # Context envelope
    r_ctx = client.get("/internal/context?email=alice@example.test", headers=hdr)
    assert r_ctx.status_code == 200
    assert r_ctx.json()["found"] is True
    assert r_ctx.json()["data"]["due_total"] == 1

    # +sample email stays completely isolated from live user
    r_sample = client.post(
        "/internal/memory/cards",
        headers=hdr,
        json={
            "email": "alice+sample@example.test",
            "deck": "Sample Deck",
            "front": "Sample Q",
            "back": "Sample A",
            "source_app": "learn",
            "source_id": "lsn_sample",
        },
    )
    assert r_sample.status_code == 200
    live_decks = client.get("/internal/memory/decks?email=alice@example.test", headers=hdr).json()["decks"]
    assert all(d["name"] != "Sample Deck" for d in live_decks)

    # Delete for 10s Undo
    r_del = client.delete(
        f"/internal/memory/cards/{card['id']}?email=alice@example.test",
        headers=hdr,
    )
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True


def test_memory_full_toolbox_app_contract(memory_settings: Settings) -> None:
    app = create_app(settings=memory_settings)
    app_root = Path(__file__).resolve().parents[1]
    assert_toolbox_app_contract(
        app_root,
        app_key="memory",
        app=app,
        strict_settings_contract=True,
    )
