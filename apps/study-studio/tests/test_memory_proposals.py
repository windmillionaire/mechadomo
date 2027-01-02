"""Tests for Study Studio save_memory_card proposals (stream extraction, apply, deck override, undo, dismiss)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_studio_app
from tests.conftest import CSRF_HEADERS, FakeAgentRunner, auth_cookie, make_settings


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
        rec = {"id": f"mem_c{self._seq}", "email": email, **card}
        self.created.append(rec)
        return {"id": rec["id"], "deck": card.get("deck", "")}

    def create_cards_bulk(self, email: str, cards: list[dict[str, Any]], *, deck: str = "") -> dict[str, Any]:
        out = [self.create_card(email, {**c, "deck": c.get("deck") or deck}) for c in cards]
        return {"cards": out}

    def delete_card(self, email: str, card_id: str) -> bool:
        self.deleted.append({"email": email, "card_id": card_id})
        return True


class _ProposalRunner(FakeAgentRunner):
    async def run_turn(
        self,
        *,
        turn_id: str,
        user_id: str,
        user_role: str,
        topic_id: str,
        topic_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
    ) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "init", "conversation_id": conversation_id or "conv-mem-1", "model": model or "default"}
        proposal_block = (
            "Here is the key identity to memorize.\n\n"
            "```study-proposal\n"
            + json.dumps({
                "action": "save_memory_card",
                "title": "Save Euler's formula card",
                "summary": "Deck: Calculus",
                "payload": {
                    "deck": "Calculus",
                    "front": "What is Euler's identity?",
                    "back": "$e^{i\\pi} + 1 = 0$",
                    "tags": ["complex"],
                },
            })
            + "\n```"
        )
        yield {"type": "delta", "text": "Here is the key identity to memorize."}
        yield {
            "type": "result",
            "conversation_id": conversation_id or "conv-mem-1",
            "status": "SUCCESS",
            "response": proposal_block,
            "error": "",
            "usage": {"input_tokens": 100, "output_tokens": 60},
            "duration_seconds": 0.4,
        }


def test_study_save_memory_card_proposal_apply_override_undo_and_dismiss(tmp_path: Path) -> None:
    cfg = replace(
        make_settings(tmp_path),
        memory_bridge_url="http://127.0.0.1:8220",
        memory_bridge_token="tok-mem",
    )
    app = create_studio_app(settings=cfg, runner=_ProposalRunner())
    fake_mem = _FakeMemoryBridge()
    app.state.memory_bridge_client = fake_mem

    admin = app.state.db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    client = TestClient(app)
    for k, v in auth_cookie(cfg, admin).items():
        client.cookies.set(k, v)

    topic_res = client.post(
        "/api/topics",
        json={"title": "Complex Analysis", "description": "Euler and residues"},
        headers=CSRF_HEADERS,
    )
    assert topic_res.status_code == 200
    topic_id = topic_res.json()["topic"]["id"]

    # Stream turn and ensure fenced study-proposal is extracted and persisted cleanly
    res = client.post(
        f"/api/topics/{topic_id}/turns",
        json={"prompt": "Help me remember Euler's identity"},
        headers=CSRF_HEADERS,
    )
    assert res.status_code == 200
    assert "```study-proposal" not in res.text

    detail = client.get(f"/api/topics/{topic_id}").json()
    turns = detail["turns"]
    assert len(turns) == 1
    proposals = turns[0]["proposals"]
    assert len(proposals) == 1
    prop_id = proposals[0]["id"]
    assert proposals[0]["action"] == "save_memory_card"
    assert proposals[0]["status"] == "pending"
    assert "```study-proposal" not in turns[0]["response_md"]

    # Apply with deck override
    apply_res = client.post(
        f"/api/topics/{topic_id}/proposals/apply",
        json={"proposal_id": prop_id, "payload_overrides": {"deck": "Math Exam"}},
        headers=CSRF_HEADERS,
    )
    assert apply_res.status_code == 200
    apply_body = apply_res.json()
    assert apply_body["ok"] is True
    assert apply_body["undoable"] is True
    assert apply_body["proposal"]["status"] == "applied"
    assert len(fake_mem.created) == 1
    assert fake_mem.created[0]["deck"] == "Math Exam"
    assert fake_mem.created[0]["source_app"] == "study"
    assert f"#topic={topic_id}&turn={turns[0]['id']}" in fake_mem.created[0]["source_url"]

    # Undo within 10s deletes created card
    undo_res = client.post(
        f"/api/topics/{topic_id}/proposals/undo",
        json={"proposal_id": prop_id},
        headers=CSRF_HEADERS,
    )
    assert undo_res.status_code == 200
    assert undo_res.json()["proposal"]["status"] == "undone"
    assert len(fake_mem.deleted) == 1
    assert fake_mem.deleted[0]["card_id"] == "mem_c1"

    # Second turn to test dismiss
    res2 = client.post(
        f"/api/topics/{topic_id}/turns",
        json={"prompt": "Suggest another card"},
        headers=CSRF_HEADERS,
    )
    assert res2.status_code == 200
    turns2 = client.get(f"/api/topics/{topic_id}").json()["turns"]
    prop_id2 = turns2[-1]["proposals"][0]["id"]
    dismiss_res = client.post(
        f"/api/topics/{topic_id}/proposals/dismiss",
        json={"proposal_id": prop_id2, "reason": "Already know this"},
        headers=CSRF_HEADERS,
    )
    assert dismiss_res.status_code == 200
    assert dismiss_res.json()["proposal"]["status"] == "dismissed"
