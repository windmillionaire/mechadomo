"""Tests for MemoryBridgeClient, register_memory_routes, shared save_memory_card, and GeminiTTSClient."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from toolbox_core.bootstrap import register_bootstrap_routes
from toolbox_core.bridges import derive_bridge_base_url, request_internal_bridge
from toolbox_core.config import BaseToolboxSettings
from toolbox_core.memory import (
    MemoryBridgeClient,
    SaveMemoryCardPayload,
    apply_save_memory_card,
    build_memory_proposal_instructions,
    normalize_save_memory_cards,
    register_memory_routes,
    undo_save_memory_card,
)
from toolbox_core.proposals import ProposalError
from toolbox_core.tts import GeminiTTSClient, TTSError, wrap_pcm_as_wav


def _make_settings(
    tmp_path: Path,
    *,
    memory_bridge_url: str = "http://127.0.0.1:8220/internal/context",
    memory_bridge_token: str = "mem-tok-123",
    base_domain: str = "",
) -> BaseToolboxSettings:
    return BaseToolboxSettings(
        app_key="learn",
        app_name="Learn",
        tagline="Lessons",
        env_prefix="LEARN",
        origin="http://127.0.0.1:8190",
        port=8190,
        app_secret_key="a" * 64,
        google_oauth_client_id="",
        admin_emails=frozenset(),
        member_emails=frozenset(),
        allowlist_file=None,
        wake_origin="",
        dev_bypass_email="",
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "learn.db",
        activity_file=tmp_path / "last-active",
        base_domain=base_domain,
        memory_bridge_url=memory_bridge_url,
        memory_bridge_token=memory_bridge_token,
        suite_prefs_db=tmp_path / "suite_prefs.db",
    )


def test_derive_bridge_base_url_and_loopback_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    assert derive_bridge_base_url("http://127.0.0.1:8220/internal/context") == "http://127.0.0.1:8220"
    assert derive_bridge_base_url("http://localhost:8220/") == "http://localhost:8220"
    assert derive_bridge_base_url("https://memory.example.com/internal/context") == ""
    assert derive_bridge_base_url("") == ""

    called = {"n": 0}

    def _boom(*_a: Any, **_kw: Any) -> Any:
        called["n"] += 1
        raise AssertionError("Should refuse non-loopback requests")

    monkeypatch.setattr("toolbox_core.bridges.requests.request", _boom)
    status, data = request_internal_bridge("POST", "https://evil.example.com/internal/memory/cards", "tok")
    assert status == 0 and data is None and called["n"] == 0


def test_memory_bridge_routes_proxy_and_bootstrap_capabilities(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_settings(tmp_path, base_domain="example.test")
    app = FastAPI()
    current_user: dict[str, Any] = {
        "id": "usr_1",
        "email": "alice+sample@example.test",
        "actor_email": "alice@example.test",
        "is_sample_workspace": True,
        "role": "member",
    }

    calls: list[dict[str, Any]] = []

    def _fake_req(method: str, url: str, token: str, **kwargs: Any) -> tuple[int, dict[str, Any] | None]:
        calls.append({"method": method, "url": url, "token": token, **kwargs})
        if url.endswith("/internal/memory/decks"):
            return 200, {"decks": [{"id": "dk_1", "name": "Astrophysics"}]}
        if url.endswith("/internal/memory/cards") and method == "POST":
            return 200, {"card": {"id": "crd_99", "deck": "Astrophysics", "front": "Q"}}
        if url.endswith("/internal/memory/cards/bulk"):
            return 200, {"created": 2, "cards": [{"id": "crd_1"}, {"id": "crd_2"}]}
        if url.endswith("/internal/memory/cards/crd_99") and method == "DELETE":
            return 200, {"ok": True, "deleted": True}
        if url.endswith("/internal/memory/summary"):
            return 200, {"due_count": 4, "total_cards": 12, "by_source_id": {"lsn_1": 3}, "by_deck": {}}
        if url.endswith("/internal/memory/cards") and method == "GET":
            return 200, {"cards": [{"id": "crd_99", "source_id": "lsn_1"}]}
        return 404, {"detail": "not found"}

    monkeypatch.setattr("toolbox_core.memory.request_internal_bridge", _fake_req)

    def _resolve_media(_user: dict[str, Any], media_id: str) -> tuple[bytes, str, str] | None:
        if media_id == "med_1":
            return b"\x89PNG\r\n\x1a\nfake", "image/png", "diagram.png"
        return None

    register_memory_routes(
        app,
        settings=cfg,
        get_current_user=lambda: current_user,
        app_key="learn",
        resolve_media_fn=_resolve_media,
    )
    register_bootstrap_routes(
        app,
        app_key="learn",
        get_current_user=lambda: current_user,
        suite_prefs_db=cfg.suite_prefs_db,
    )

    client = TestClient(app)
    boot = client.get("/api/bootstrap").json()
    assert boot["capabilities"]["memory"] is True
    assert boot["memory_origin"] == "https://memory.example.test"

    decks = client.get("/api/memory/decks").json()
    assert decks["configured"] is True
    assert decks["decks"][0]["name"] == "Astrophysics"
    # Always forwards user["email"] (+sample), never actor_email
    assert calls[-1]["params"]["email"] == "alice+sample@example.test"

    created = client.post(
        "/api/memory/cards",
        json={
            "deck": "Astrophysics",
            "front": "What is L2?",
            "back": "Lagrange point 2.",
            "source_media_id": "med_1",
        },
    )
    assert created.status_code == 200
    assert created.json()["card"]["id"] == "crd_99"
    # Resolved source_media_id forwarded as multipart file bytes
    assert calls[-1]["files"] is not None
    assert "payload_json" in calls[-1]["data"]

    refs = client.get("/api/memory/refs?source_id=lsn_1").json()
    assert len(refs["cards"]) == 1

    deleted = client.delete("/api/memory/cards/crd_99").json()
    assert deleted["deleted"] is True


def test_memory_routes_degrade_gracefully_when_unconfigured(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, memory_bridge_url="", memory_bridge_token="")
    app = FastAPI()
    user = {"id": "u1", "email": "bob@example.test", "role": "member"}
    register_memory_routes(app, settings=cfg, get_current_user=lambda: user, app_key="study")
    register_bootstrap_routes(app, app_key="study", get_current_user=lambda: user, suite_prefs_db=cfg.suite_prefs_db)

    client = TestClient(app)
    boot = client.get("/api/bootstrap").json()
    assert boot["capabilities"]["memory"] is False
    assert "memory_origin" not in boot
    assert client.get("/api/memory/decks").json()["configured"] is False
    assert client.post("/api/memory/cards", json={"front": "Q", "back": "A"}).status_code == 503


def test_save_memory_card_proposal_apply_deck_override_and_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_settings(tmp_path)
    mem_client = MemoryBridgeClient(settings=cfg)
    seen: list[tuple[str, str, Any]] = []

    def _fake_req(method: str, url: str, _tok: str, **kwargs: Any) -> tuple[int, dict[str, Any] | None]:
        seen.append((method, url, kwargs))
        if method == "POST" and url.endswith("/internal/memory/cards/bulk"):
            cards = kwargs["json_body"]["cards"]
            return 200, {"cards": [{"id": f"crd_{i}", **c} for i, c in enumerate(cards, 1)]}
        if method == "DELETE":
            return 200, {"deleted": True}
        return 404, None

    monkeypatch.setattr("toolbox_core.memory.request_internal_bridge", _fake_req)

    payload = SaveMemoryCardPayload.model_validate(
        {
            "deck": "Default Deck",
            "cards": [
                {"front": "F1", "back": "B1"},
                {"front": "The capital is {{c1::Lima}}", "card_type": "cloze"},
            ],
        }
    )
    assert len(normalize_save_memory_cards(payload, deck_override="Override Deck")) == 2
    res = apply_save_memory_card(
        payload,
        email="alice@example.test",
        app_key="health",
        client=mem_client,
        deck_override="Override Deck",
    )
    assert "Override Deck" in res.summary
    assert res.undo_payload["memory_card_ids"] == ["crd_1", "crd_2"]
    assert seen[0][2]["json_body"]["cards"][0]["deck"] == "Override Deck"

    undo_res = undo_save_memory_card(res.undo_payload, email="alice@example.test", client=mem_client)
    assert undo_res.data["deleted"] == 2

    instr = build_memory_proposal_instructions("health-proposal", existing_decks=["Spanish (MX)", "People"])
    assert "```health-proposal" in instr
    assert "Spanish (MX)" in instr

    with pytest.raises(ProposalError):
        apply_save_memory_card(
            SaveMemoryCardPayload(front="Missing back"),
            email="alice@example.test",
            app_key="health",
            client=mem_client,
        )


def test_gemini_tts_client_pcm_wrapping_and_caching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wav_bytes = wrap_pcm_as_wav(b"\x00\x00" * 120)
    assert wav_bytes[:4] == b"RIFF"
    assert wrap_pcm_as_wav(wav_bytes) == wav_bytes

    client = GeminiTTSClient(
        api_key="fake-key",
        cache_dir_fn=lambda uid: tmp_path / "tts" / uid,
    )

    class _FakeResp:
        status_code = 200
        text = "ok"

        def json(self) -> dict[str, Any]:
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "audio/L16;rate=24000",
                                        "data": base64.b64encode(b"\x01\x02" * 200).decode(),
                                    }
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 34},
            }

    calls = {"n": 0}

    class _FakeSess:
        def post(self, *_a: Any, **_kw: Any) -> _FakeResp:
            calls["n"] += 1
            return _FakeResp()

    monkeypatch.setattr(client, "_get_session", lambda: _FakeSess())

    p1, cached1, usage1 = client.synthesize_or_get_cached(
        user_id="u1", text="Hola mundo", voice_dialect="es-MX", speed="normal"
    )
    assert p1.is_file() and cached1 is False and calls["n"] == 1
    assert usage1["input_tokens"] == 12

    p2, cached2, usage2 = client.synthesize_or_get_cached(
        user_id="u1", text="Hola mundo", voice_dialect="es-MX", speed="normal"
    )
    assert p2 == p1 and cached2 is True and calls["n"] == 1 and usage2 == {}

    no_key_client = GeminiTTSClient(api_key="", cache_dir_fn=lambda uid: tmp_path / uid)
    with pytest.raises(TTSError) as exc_info:
        no_key_client.synthesize_or_get_cached(user_id="u1", text="Test")
    assert exc_info.value.status_code == 503


def test_advisor_routes_auto_wire_save_memory_card_override_undo_and_prompt_injection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from toolbox_core.agent_runner import ToolboxAgentRunner
    from toolbox_core.app_routes import register_advisor_routes
    from toolbox_core.proposals import ProposalRegistry

    cfg = _make_settings(tmp_path)
    app = FastAPI()
    user = {"id": "usr_1", "email": "alice@example.test", "role": "member"}
    registry = ProposalRegistry(app_key="learn", fence_tag="learn-proposal")

    saved: list[dict[str, Any]] = []
    deleted: list[str] = []

    def _fake_req(method: str, url: str, _tok: str, **kwargs: Any) -> tuple[int, dict[str, Any] | None]:
        if method == "POST" and url.endswith("/internal/memory/cards"):
            body = dict(kwargs["json_body"])
            body["id"] = f"crd_{len(saved) + 1}"
            saved.append(body)
            return 200, {"card": body}
        if method == "DELETE" and "/internal/memory/cards/" in url:
            cid = url.rsplit("/", 1)[-1]
            deleted.append(cid)
            return 200, {"deleted": True}
        return 404, None

    monkeypatch.setattr("toolbox_core.memory.request_internal_bridge", _fake_req)

    class _DummyRunner:
        async def cancel(self, _scope: str) -> bool:
            return False

        async def stream_turn(self, **_kw: Any) -> Any:
            if False:
                yield {}

    register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=lambda: user,
        runner=_DummyRunner(),
        proposal_registry=registry,
        proposal_context_builder=lambda _u: object(),
    )

    assert registry.has("save_memory_card")

    client = TestClient(app)
    applied = client.post(
        "/api/advisor/proposals/apply",
        json={
            "proposal": {
                "id": "prop_mem_1",
                "title": "Save orbital period",
                "action": "save_memory_card",
                "payload": {
                    "deck": "General",
                    "front": "What is Kepler's third law?",
                    "back": "P^2 proportional to a^3",
                },
            },
            "payload_overrides": {"deck": "Astrophysics"},
        },
    )
    assert applied.status_code == 200
    body = applied.json()
    assert body["ok"] is True
    assert body["undoable"] is True
    assert saved[0]["deck"] == "Astrophysics"
    assert saved[0]["source_app"] == "learn"

    undone = client.post(
        "/api/advisor/proposals/undo",
        json={"proposal_id": "prop_mem_1"},
    )
    assert undone.status_code == 200
    assert undone.json()["proposal"]["status"] == "undone"
    assert deleted == ["crd_1"]

    # ToolboxAgentRunner injects save_memory_card even when inject_proposal_instructions=False
    runner = ToolboxAgentRunner(
        app_key="learn",
        settings=cfg,
        proposal_fence_tag="learn-proposal",
        inject_proposal_instructions=False,
        enable_feedback=False,
        inject_custom_prompt=False,
    )
    eff = runner.build_effective_prompt("Explain L2.", memory_decks=["Astrophysics", "People"])
    assert '"save_memory_card"' in eff
    assert "```learn-proposal" in eff
    assert "Astrophysics" in eff

    # Memory app itself must NOT get self-referential save_memory_card injection
    mem_runner = ToolboxAgentRunner(
        app_key="memory",
        settings=cfg,
        proposal_fence_tag="memory-proposal",
        inject_proposal_instructions=False,
        enable_feedback=False,
        inject_custom_prompt=False,
    )
    assert '"save_memory_card"' not in mem_runner.build_effective_prompt("Review due cards.")
