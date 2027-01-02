"""Shared pytest fixtures for Memory."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture()
def memory_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        app_key="memory",
        app_name="Memory",
        tagline="Unified spaced-repetition flashcards, decks, and quick recall",
        env_prefix="MEMORY",
        origin="http://127.0.0.1:8220",
        port=8220,
        app_secret_key="m" * 64,
        google_oauth_client_id="fake-client.apps.googleusercontent.com",
        admin_emails=frozenset({"admin@example.test"}),
        member_emails=frozenset({"member@example.test"}),
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email="admin@example.test",
        data_dir=data_dir,
        db_path=data_dir / "memory.db",
        activity_file=tmp_path / "last-active",
        gemini_api_key="fake-gemini-key",
        internal_context_token="bridge-secret-token-xyz",
        suite_prefs_db=tmp_path / "suite_prefs.db",
    )


@pytest.fixture()
def memory_client(memory_settings: Settings) -> tuple[TestClient, Any]:
    app = create_app(settings=memory_settings)
    client = TestClient(app, base_url="http://127.0.0.1:8220")
    resp = client.post("/api/auth/dev")
    assert resp.status_code == 200
    return client, app
