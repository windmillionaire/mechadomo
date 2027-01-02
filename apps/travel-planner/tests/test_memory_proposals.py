"""Tests for Travel Planner save_memory_card proposals (Advisor-only, no manual Remember UI buttons)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any

from app.main import create_travel_app
from tests.conftest import CSRF_HEADERS, FakeRunner, build_settings, sign_in_test_client


class _FakeMemoryBridge:
    is_configured = True

    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.deleted: list[dict[str, Any]] = []
        self._seq = 0

    def resolve_public_origin(self) -> str:
        return "https://memory.example.com"

    def create_card(self, email: str, card: dict[str, Any]) -> dict[str, Any]:
        self._seq += 1
        rec = {"id": f"mem_t{self._seq}", "email": email, **card}
        self.created.append(rec)
        return {"id": rec["id"], "deck": card.get("deck", "")}

    def create_cards_bulk(self, email: str, cards: list[dict[str, Any]], *, deck: str = "") -> dict[str, Any]:
        out = [self.create_card(email, {**c, "deck": c.get("deck") or deck}) for c in cards]
        return {"cards": out}

    def delete_card(self, email: str, card_id: str) -> bool:
        self.deleted.append({"email": email, "card_id": card_id})
        return True


class _ProposalTravelRunner(FakeRunner):
    async def run_turn(
        self,
        *,
        turn_id: str,
        user_id: str,
        user_email: str,
        user_name: str,
        user_role: str,
        trip_id: str,
        trip_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
        user_suite_notes: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        conv_out = conversation_id or f"conv-{user_id}"
        yield {"type": "init", "conversation_id": conv_out, "model": model or "gemini-4-neon-high"}
        block = (
            "Useful phrase for Kyoto.\n\n"
            "```travel-proposal\n"
            + json.dumps({
                "action": "save_memory_card",
                "title": "Save Kyoto transit phrase",
                "summary": "Deck: Japan Trip",
                "payload": {
                    "deck": "Japan Trip",
                    "front": "How do you ask 'Where is Kyoto Station?' in Japanese?",
                    "back": "Kyōto-eki wa doko desu ka? (京都駅はどこですか？)",
                    "tags": ["japanese", "transit"],
                },
            })
            + "\n```"
        )
        yield {"type": "delta", "text": "Useful phrase for Kyoto."}
        yield {
            "type": "result",
            "conversation_id": conv_out,
            "status": "SUCCESS",
            "response": block,
            "error": "",
            "usage": {"input_tokens": 120, "output_tokens": 60, "thinking_tokens": 0, "cache_read_tokens": 0},
            "usage_is_cumulative": False,
            "duration_seconds": 0.3,
        }


def test_travel_save_memory_card_proposal_and_no_manual_remember_button(tmp_path: Path) -> None:
    cfg = replace(
        build_settings(tmp_path),
        memory_bridge_url="http://127.0.0.1:8220",
        memory_bridge_token="tok-mem",
    )
    app = create_travel_app(settings=cfg, runner=_ProposalTravelRunner())
    fake_mem = _FakeMemoryBridge()
    app.state.memory_bridge_client = fake_mem

    client = sign_in_test_client(app, cfg, "admin@example.com", "Admin", "admin")

    # Travel intentionally leaves out manual UI Remember buttons while exposing Memory bridge routes for proposals
    index_html = (Path(__file__).resolve().parent.parent / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "openRememberDialog" not in index_html

    trip_res = client.post("/api/trips", json={"title": "Kyoto Autumn"}, headers=CSRF_HEADERS)
    assert trip_res.status_code == 200
    trip_id = trip_res.json()["trip"]["id"]

    turn_res = client.post(
        f"/api/trips/{trip_id}/turns",
        json={"prompt": "Teach me a station phrase for Kyoto"},
        headers=CSRF_HEADERS,
    )
    assert turn_res.status_code == 200
    assert "```travel-proposal" not in turn_res.text

    detail = client.get(f"/api/trips/{trip_id}").json()
    turns = detail["turns"]
    assert len(turns) == 1
    proposals = turns[0]["proposals"]
    assert len(proposals) == 1
    prop_id = proposals[0]["id"]
    assert proposals[0]["action"] == "save_memory_card"
    assert proposals[0]["status"] == "pending"

    # Apply with deck override
    apply_res = client.post(
        f"/api/trips/{trip_id}/proposals/apply",
        json={"proposal_id": prop_id, "payload_overrides": {"deck": "Kyoto Phrases"}},
        headers=CSRF_HEADERS,
    )
    assert apply_res.status_code == 200
    body = apply_res.json()
    assert body["ok"] is True
    assert body["undoable"] is True
    assert body["proposal"]["status"] == "applied"
    assert len(fake_mem.created) == 1
    assert fake_mem.created[0]["deck"] == "Kyoto Phrases"
    assert fake_mem.created[0]["source_app"] == "travel"

    # Undo deletes card
    undo_res = client.post(
        f"/api/trips/{trip_id}/proposals/undo",
        json={"proposal_id": prop_id},
        headers=CSRF_HEADERS,
    )
    assert undo_res.status_code == 200
    assert undo_res.json()["proposal"]["status"] == "undone"
    assert len(fake_mem.deleted) == 1
    assert fake_mem.deleted[0]["card_id"] == "mem_t1"

    # Second turn to verify dismiss
    turn_res2 = client.post(
        f"/api/trips/{trip_id}/turns",
        json={"prompt": "Another phrase"},
        headers=CSRF_HEADERS,
    )
    assert turn_res2.status_code == 200
    turns2 = client.get(f"/api/trips/{trip_id}").json()["turns"]
    prop_id2 = turns2[-1]["proposals"][0]["id"]
    dismiss_res = client.post(
        f"/api/trips/{trip_id}/proposals/dismiss",
        json={"proposal_id": prop_id2, "reason": "Skip"},
        headers=CSRF_HEADERS,
    )
    assert dismiss_res.status_code == 200
    assert dismiss_res.json()["proposal"]["status"] == "dismissed"
