"""AI media generation, subscription/API routing, agent runner streaming, proposals, and card autofill tests."""

from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from conftest import authed_client, make_settings
from fastapi.testclient import TestClient

from app.artifact_auth import LearnTokenSigner
from app.config import Settings, load_settings
from app.db import Database
from app.main import create_learn_app
from app.prompts import write_workspace_context
from toolbox_core.gemini_extract import ExtractionError


def test_proposals_apply_card_and_shelf(tmp_path: Path) -> None:
    client, _ = authed_client(tmp_path)
    lsn = client.post("/api/lessons", json={"topic": "Noether's Theorem", "domain_key": "science"}).json()["lesson"]

    res1 = client.post(
        "/api/advisor/proposals/apply",
        json={
            "action": "add_card",
            "lesson_id": lsn["id"],
            "payload": {"front": "What does Noether's theorem link?", "back": "Continuous symmetries and conservation laws."},
        },
    )
    assert res1.status_code == 200
    assert res1.json()["card"]["lesson_id"] == lsn["id"]

    res2 = client.post(
        "/api/advisor/proposals/apply",
        json={
            "action": "save_shelf_item",
            "lesson_id": lsn["id"],
            "payload": {"kind": "book", "title": "Symmetry and the Beautiful Universe", "creator": "Leon Lederman"},
        },
    )
    assert res2.status_code == 200
    assert res2.json()["item"]["kind"] == "book"


def test_illustration_nano_banana_3_replace_delete_and_guide_proposals(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.learn_ai as learn_ai_mod

    # Verify default LEARN_IMAGE_MODEL resolves to Nano Banana 3
    monkeypatch.delenv("LEARN_IMAGE_MODEL", raising=False)
    default_cfg = load_settings(tmp_path)
    assert default_cfg.image_model == "gemini-nano-banana-3"

    # Verify generate_static_illustration calls gemini-nano-banana-3 with custom prompt/style & no unsupported sampling params
    captured_http: dict[str, Any] = {}

    class _FakeResp:
        status_code = 200

        def json(self) -> dict[str, Any]:
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "Cartoon of profiling blind spots"},
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii"),
                                    }
                                },
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 120, "totalTokenCount": 170},
            }

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: int) -> _FakeResp:
        captured_http["url"] = url
        captured_http["payload"] = json
        return _FakeResp()

    monkeypatch.setattr(learn_ai_mod.requests, "post", _fake_post)
    cfg_with_key = replace(make_settings(tmp_path), gemini_api_key="test-key-not-real")
    img_bytes, mime, cap, usage, model_used = learn_ai_mod.generate_static_illustration(
        cfg_with_key,
        lesson_bundle={"title": "Forensic Toxicology", "domain_name": "Science", "hook": "Detecting arsenic."},
        section={"heading": "The Marsh Test", "body_md": "Hydrogen gas converts arsenic into a mirror."},
        prompt_hint="Make it a funny New Yorker cartoon",
        style="drawing",
    )
    assert img_bytes == b"\x89PNG\r\n\x1a\nfake"
    assert mime == "image/png"
    assert cap == "Cartoon of profiling blind spots"
    assert model_used == "gemini-nano-banana-3"
    assert captured_http["url"].endswith("/gemini-nano-banana-3:generateContent")
    sent_text = captured_http["payload"]["contents"][0]["parts"][0]["text"]
    assert "funny New Yorker cartoon" in sent_text
    assert "drawing" in sent_text.lower()
    gen_cfg = captured_http["payload"]["generationConfig"]
    for forbidden in ("temperature", "topP", "topK", "seed"):
        assert forbidden not in gen_cfg

    # End-to-end API tests: generate, replace, delete, workspace context & Guide proposals
    calls: list[dict[str, Any]] = []

    def _stub_generate(
        settings: Settings,
        *,
        lesson_bundle: dict[str, Any],
        section: dict[str, Any] | None = None,
        prompt_hint: str = "",
        style: str = "diagram",
    ) -> tuple[bytes, str, str, dict[str, int], str]:
        calls.append({"model": settings.image_model, "style": style, "prompt_hint": prompt_hint, "section": section})
        idx = len(calls)
        return (
            f"\x89PNG\r\n\x1a\nimg-{idx}".encode(),
            "image/png",
            f"{style}: {prompt_hint or lesson_bundle['title']}",
            {"prompt_tokens": 10, "output_tokens": 20, "total_tokens": 30},
            settings.image_model,
        )

    monkeypatch.setattr(learn_ai_mod, "generate_static_illustration", _stub_generate)

    client, settings = authed_client(tmp_path)
    user_id = client.get("/api/bootstrap").json()["user"]["id"]
    lsn = client.post("/api/lessons", json={"topic": "Forensic Toxicology", "domain_key": "science"}).json()["lesson"]
    first_sec = lsn["sections"][0]

    # 1. Generate via promptable modal endpoint
    gen1 = client.post(
        f"/api/lessons/{lsn['id']}/media/generate",
        json={"style": "drawing", "section_id": first_sec["id"], "prompt_hint": "Funny lab cartoon"},
    )
    assert gen1.status_code == 200
    m1 = gen1.json()["media"]
    assert calls[-1]["model"] == "gemini-nano-banana-3"
    assert calls[-1]["style"] == "drawing"
    assert calls[-1]["prompt_hint"] == "Funny lab cartoon"
    assert client.get(m1["url"]).status_code == 200

    # Verify workspace context exposes current media & section IDs to AI Guide
    bundle = client.get(f"/api/lessons/{lsn['id']}").json()["lesson"]
    ws_dir = settings.lesson_dir(user_id, lsn["id"])
    write_workspace_context(ws_dir, data_dir=settings.data_dir, lesson_bundle=bundle)
    ctx = json.loads((ws_dir / "lesson_context.json").read_text(encoding="utf-8"))
    assert len(ctx["media"]) == 1 and ctx["media"][0]["id"] == m1["id"]
    assert ctx["sections"][0]["id"] == first_sec["id"]

    # 2. Replace existing illustration via modal endpoint (preserves slot, removes old file/row)
    gen2 = client.post(
        f"/api/lessons/{lsn['id']}/media/generate",
        json={"style": "painting", "prompt_hint": "Dramatic oil painting", "replace_media_id": m1["id"]},
    )
    assert gen2.status_code == 200
    body2 = gen2.json()
    m2 = body2["media"]
    assert m2["id"] != m1["id"]
    assert body2["replaced_media_id"] == m1["id"]
    assert len(body2["all_media"]) == 1 and body2["all_media"][0]["id"] == m2["id"]
    assert client.get(m1["url"]).status_code == 404
    assert client.get(m2["url"]).status_code == 200

    # 3. Guide proposal: replace illustration in place
    prop_rep = client.post(
        "/api/advisor/proposals/apply",
        json={
            "action": "generate_illustration",
            "lesson_id": lsn["id"],
            "payload": {
                "prompt": "Photorealistic Victorian apothecary shelf",
                "style": "photorealistic",
                "replace_media_id": m2["id"],
            },
        },
    )
    assert prop_rep.status_code == 200
    m3 = prop_rep.json()["media"]
    assert prop_rep.json()["replaced_media_id"] == m2["id"]
    assert len(prop_rep.json()["all_media"]) == 1 and prop_rep.json()["all_media"][0]["id"] == m3["id"]
    assert client.get(m2["url"]).status_code == 404
    assert client.get(m3["url"]).status_code == 200

    # 4. Guide proposal: remove illustration
    prop_rem = client.post(
        "/api/advisor/proposals/apply",
        json={
            "action": "remove_illustration",
            "lesson_id": lsn["id"],
            "payload": {"media_id": m3["id"]},
        },
    )
    assert prop_rem.status_code == 200
    assert prop_rem.json()["removed_media_id"] == m3["id"]
    assert prop_rem.json()["all_media"] == []
    assert client.get(m3["url"]).status_code == 404

    # 5. Direct Lightbox DELETE removes media & detaches flashcards referencing it
    m4 = client.post(f"/api/lessons/{lsn['id']}/media/generate", json={"style": "diagram"}).json()["media"]
    card = client.post(
        "/api/cards",
        json={"front": "Q", "back": "A", "lesson_id": lsn["id"], "media_id": m4["id"]},
    ).json()["card"]
    assert card["media_id"] == m4["id"]
    del_resp = client.delete(f"/api/lessons/{lsn['id']}/media/{m4['id']}")
    assert del_resp.status_code == 200
    assert del_resp.json()["all_media"] == []
    assert client.get(m4["url"]).status_code == 404
    cards = client.get("/api/cards").json()["cards"]
    assert next(c for c in cards if c["id"] == card["id"])["media_id"] == ""


def test_admin_subscription_routing_for_lessons_and_deepen_with_member_api_split(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.learn_ai as learn_ai_mod

    agy_calls: list[dict[str, Any]] = []
    rest_calls: list[dict[str, Any]] = []
    fail_next_agy = {"flag": False}

    def _fake_agy(
        settings: Settings,
        *,
        user_id: str,
        model: str,
        system_instruction: str,
        user_prompt: str,
        response_schema: dict[str, Any],
        tier: str = "medium",
        timeout: int = 150,
    ) -> tuple[dict[str, Any] | None, dict[str, int], str]:
        agy_calls.append({"user_id": user_id, "model": model, "tier": tier, "schema": response_schema})
        if fail_next_agy["flag"]:
            fail_next_agy["flag"] = False
            return None, {}, f"{model}-{tier}"
        if response_schema is learn_ai_mod.DEEPEN_SCHEMA:
            return (
                {
                    "sections": [
                        {
                            "heading": "Subscription Deep Section",
                            "body_md": "Deep rigorous detail generated on subscription.",
                            "svg_markup": "",
                            "svg_caption": "",
                            "threads": [],
                        }
                    ],
                    "extra_takeaways": ["Key deep nuance"],
                    "extra_threads": [],
                },
                {"input_tokens": 12000, "output_tokens": 1500, "cached_tokens": 0, "total_tokens": 13500},
                "gemini-helium-medium",
            )
        return (
            {
                "title": "Baroque Chiaroscuro",
                "subtitle": "Light and shadow as drama",
                "domain_key": "art",
                "domain_name": "Art & Design",
                "hook": "Caravaggio carved figures out of darkness.",
                "sections": [
                    {
                        "heading": "Tenebrism",
                        "body_md": "Radical contrast focused the viewer's eye.",
                        "svg_markup": "",
                        "svg_caption": "",
                        "threads": [],
                    }
                ],
                "connections": "Echoes in film noir lighting.",
                "key_takeaways": ["Shadow creates three-dimensional volume."],
                "threads": [],
                "wikimedia_queries": [],
            },
            {"input_tokens": 12500, "output_tokens": 2200, "cached_tokens": 0, "total_tokens": 14700},
            "gemini-helium-medium",
        )

    def _fake_rest(
        settings: Settings,
        *,
        model: str,
        system_instruction: str,
        user_prompt: str,
        response_schema: dict[str, Any],
        thinking_level: str = "",
        temperature: float = 0.7,
        timeout: int = 75,
    ) -> tuple[dict[str, Any] | None, dict[str, int], str]:
        rest_calls.append({"model": model, "schema": response_schema})
        if response_schema is learn_ai_mod.DEEPEN_SCHEMA:
            return (
                {
                    "sections": [
                        {
                            "heading": "API Deep Section",
                            "body_md": "Deep detail generated via paid API.",
                            "svg_markup": "",
                            "svg_caption": "",
                            "threads": [],
                        }
                    ],
                    "extra_takeaways": [],
                    "extra_threads": [],
                },
                {"input_tokens": 900, "output_tokens": 800, "cached_tokens": 0, "total_tokens": 1700},
                model,
            )
        if response_schema is learn_ai_mod.QUIZ_SCHEMA:
            return (
                {
                    "questions": [
                        {
                            "id": "q1",
                            "type": "mc",
                            "prompt": "What defines tenebrism?",
                            "options": ["Sharp dark/light contrast", "Pastel tones", "Pointillism", "Flat gold leaf"],
                            "correct_index": 0,
                            "explanation": "Tenebrism uses dramatic contrast.",
                            "card_front": "Define tenebrism.",
                            "card_back": "Dramatic illumination emerging from deep shadow.",
                        }
                    ]
                },
                {"input_tokens": 600, "output_tokens": 300, "cached_tokens": 0, "total_tokens": 900},
                model,
            )
        return (
            {
                "title": "API Lesson",
                "subtitle": "Generated over REST API",
                "domain_key": "art",
                "domain_name": "Art & Design",
                "hook": "Generated via GEMINI_API_KEY.",
                "sections": [
                    {
                        "heading": "Core Concept",
                        "body_md": "Core REST API content.",
                        "svg_markup": "",
                        "svg_caption": "",
                        "threads": [],
                    }
                ],
                "connections": "Connects broadly.",
                "key_takeaways": ["Key idea."],
                "threads": [],
                "wikimedia_queries": [],
            },
            {"input_tokens": 1500, "output_tokens": 1800, "cached_tokens": 0, "total_tokens": 3300},
            model,
        )

    monkeypatch.setattr(learn_ai_mod, "call_agy_json", _fake_agy)
    monkeypatch.setattr(learn_ai_mod, "call_gemini_json", _fake_rest)

    # Admin with ADMIN_AUTH_MODE=antigravity uses subscription for lessons & deepen, API for quizzes
    admin_settings = replace(
        make_settings(tmp_path),
        admin_auth_mode="antigravity",
        gemini_api_key="test-key-not-real",
    )
    app = create_learn_app(admin_settings)
    admin_client = TestClient(app, base_url="http://127.0.0.1:8190")
    assert admin_client.post("/api/auth/dev").status_code == 200

    lsn_resp = admin_client.post("/api/lessons", json={"topic": "Baroque Chiaroscuro", "domain_key": "art"})
    assert lsn_resp.status_code == 200
    lsn = lsn_resp.json()["lesson"]
    assert lsn["title"] == "Baroque Chiaroscuro"
    assert len(agy_calls) == 1 and len(rest_calls) == 0

    deep_resp = admin_client.post(f"/api/lessons/{lsn['id']}/deepen", json={})
    assert deep_resp.status_code == 200
    assert any(s["heading"] == "Subscription Deep Section" for s in deep_resp.json()["lesson"]["sections"])
    assert len(agy_calls) == 2 and len(rest_calls) == 0

    # Quiz stays on direct REST API even for admin
    quiz_resp = admin_client.post(f"/api/lessons/{lsn['id']}/quiz")
    assert quiz_resp.status_code == 200
    assert len(agy_calls) == 2 and len(rest_calls) == 1

    # Admin lesson seamlessly falls back to REST API if agy fails
    fail_next_agy["flag"] = True
    fb_resp = admin_client.post("/api/lessons", json={"topic": "Fallback Test Topic", "domain_key": "art"})
    assert fb_resp.status_code == 200
    assert fb_resp.json()["lesson"]["title"] == "API Lesson"
    assert len(agy_calls) == 3 and len(rest_calls) == 2

    # Member session ALWAYS uses direct REST API (never touches agy)
    db = Database(admin_settings.db_path)
    member = db.upsert_user(email="member@example.com", name="Kid Member", picture="", role="member")
    signer = LearnTokenSigner(admin_settings.app_secret_key)
    member_cookie = signer.sign_session(member["id"], "member@example.com", "member")
    member_client = TestClient(app, base_url="http://127.0.0.1:8190")
    member_client.cookies.set("learn_session", member_cookie)

    mem_lsn = member_client.post("/api/lessons", json={"topic": "Kid Topic", "domain_key": "art"})
    assert mem_lsn.status_code == 200
    assert len(agy_calls) == 3 and len(rest_calls) == 3

    mem_deep = member_client.post(f"/api/lessons/{mem_lsn.json()['lesson']['id']}/deepen", json={})
    assert mem_deep.status_code == 200
    assert len(agy_calls) == 3 and len(rest_calls) == 4

    # Verify usage_events auth_mode & est_usd accounting
    conn = sqlite3.connect(str(admin_settings.db_path))
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT workflow, auth_mode, est_usd FROM usage_events ORDER BY rowid ASC"
    ).fetchall()
    conn.close()
    summary = [(r["workflow"], r["auth_mode"], float(r["est_usd"])) for r in rows]
    assert summary[0] == ("lesson_generate", "subscription", 0.0)
    assert summary[1] == ("lesson_deepen", "subscription", 0.0)
    assert summary[2][0] == "quiz_generate" and summary[2][1] == "api_key"
    assert summary[3][0] == "lesson_generate" and summary[3][1] == "api_key"
    assert summary[4][0] == "lesson_generate" and summary[4][1] == "api_key"
    assert summary[5][0] == "lesson_deepen" and summary[5][1] == "api_key"


def test_agent_runner_parses_agy_stream_json_and_effort_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.agent_runner as runner_mod
    from app.agent_runner import DockerAgyRunner

    cfg = replace(
        make_settings(tmp_path),
        admin_auth_mode="antigravity",
        gemini_api_key="test-key-not-real",
    )
    runner = DockerAgyRunner(cfg)
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)

    # Admin subscription tiered model should NOT pass redundant --effort
    cmd_admin, env_admin, mode_admin = runner._build_docker_cmd(
        container_name="test-admin",
        user_id="usr_1",
        user_role="admin",
        scope_id="thr_1",
        workspace_dir=ws,
        prompt="Hello",
        model="gemini-helium-medium",
        effort="medium",
    )
    assert mode_admin == "subscription"
    assert env_admin is None
    assert "--model" in cmd_admin and cmd_admin[cmd_admin.index("--model") + 1] == "gemini-helium-medium"
    assert "--effort" not in cmd_admin

    # Member API-key helium tiered model passes matching --effort tier
    cmd_mem, env_mem, mode_mem = runner._build_docker_cmd(
        container_name="test-mem",
        user_id="usr_2",
        user_role="member",
        scope_id="thr_2",
        workspace_dir=ws,
        prompt="Hello",
        model="gemini-helium-medium",
        effort="high",
    )
    try:
        assert mode_mem == "api_key"
        assert env_mem is not None and env_mem.is_file()
        assert "--effort" in cmd_mem and cmd_mem[cmd_mem.index("--effort") + 1] == "medium"
    finally:
        if env_mem and env_mem.exists():
            env_mem.unlink()

    # Verify modern agy stream-json parsing (event: init / step_update / result)
    stream_lines = [
        json.dumps({"event": "init", "conversation_id": "conv_abc", "init": {"model": "gemini-helium-medium"}}),
        json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "step_index": 1,
                    "step_type": "tool",
                    "tool_name": "write_file",
                    "state": "DONE",
                    "tool_info": {"parameters": {"Path": "artifacts/demo/index.html"}},
                },
            }
        ),
        json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "step_index": 2,
                    "step_type": "agent_response",
                    "text_delta": "Built your interactive visual.\n",
                },
            }
        ),
        json.dumps(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv_abc",
                    "status": "SUCCESS",
                    "response": "Built your interactive visual.",
                    "usage": {
                        "input_tokens": 5000,
                        "output_tokens": 800,
                        "cache_read_tokens": 200,
                        "total_tokens": 5800,
                    },
                },
            }
        ),
    ]

    class _FakeStream:
        def __init__(self, lines: list[bytes]) -> None:
            self._lines = list(lines)

        async def readline(self) -> bytes:
            return self._lines.pop(0) if self._lines else b""

        async def read(self, _n: int = -1) -> bytes:
            return b""

    class _FakeProc:
        returncode = 0

        def __init__(self) -> None:
            self.stdout = _FakeStream([(ln + "\n").encode("utf-8") for ln in stream_lines])
            self.stderr = _FakeStream([])

        async def wait(self) -> int:
            return 0

    async def _fake_exec(*_args: Any, **_kwargs: Any) -> _FakeProc:
        return _FakeProc()

    monkeypatch.setattr(runner_mod.asyncio, "create_subprocess_exec", _fake_exec)

    async def _collect() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        async for ev in runner.stream_turn(
            user_id="usr_1",
            user_role="admin",
            scope_id="thr_1",
            workspace_dir=ws,
            prompt="Build visual",
            model="gemini-helium-medium",
            effort="medium",
        ):
            out.append(ev)
        return out

    events = asyncio.run(_collect())
    tool_events = [e for e in events if e["type"] in {"tool_end", "step"}]
    delta_events = [e for e in events if e["type"] in {"text_delta", "delta"}]
    done_events = [e for e in events if e["type"] == "done"]

    assert runner.enable_feedback is True
    assert len(tool_events) == 1
    tool_summary = tool_events[0].get("summary") or tool_events[0].get("step", {}).get("label", "")
    assert "write_file" in tool_summary
    assert "artifacts/demo/index.html" in tool_summary
    assert "".join(e["text"] for e in delta_events).strip() == "Built your interactive visual."
    assert len(done_events) == 1
    done = done_events[0]
    assert done["conversation_id"] == "conv_abc"
    assert done["model"] == "gemini-helium-medium"
    assert done["auth_mode"] == "subscription"
    assert done["usage"]["total_tokens"] == 5800
    assert done["usage"]["cached_tokens"] == 200


def test_card_draft_json_and_multimodal_autofill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.learn_ai as learn_ai_mod

    settings = replace(make_settings(tmp_path), gemini_api_key="test-key-not-real")
    app = create_learn_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8190")
    assert client.post("/api/auth/dev").status_code == 200

    # Create a lesson before monkeypatching call_gemini_json so only card drafting is captured
    lsn = client.post("/api/lessons", json={"topic": "Mannerism", "domain_key": "art"}).json()["lesson"]

    # 1. Existing JSON mode (lesson-section callers) remains unchanged
    json_calls: list[dict[str, Any]] = []

    def _fake_call_gemini_json(
        _settings: Settings,
        *,
        model: str,
        system_instruction: str,
        user_prompt: str,
        response_schema: dict[str, Any],
        **kwargs: Any,
    ) -> tuple[dict[str, Any], dict[str, int], str]:
        json_calls.append({"model": model, "prompt": user_prompt, "schema": response_schema})
        return (
            {
                "front": "What distinguishes Mannerist proportion from High Renaissance balance?",
                "back": "Deliberate elongation and artificial poise replace harmonious naturalism.",
                "hint": "Parmigianino",
            },
            {"input_tokens": 80, "output_tokens": 40, "total_tokens": 120},
            model,
        )

    monkeypatch.setattr(learn_ai_mod, "call_gemini_json", _fake_call_gemini_json)

    json_resp = client.post(
        "/api/cards/draft",
        json={
            "lesson_id": lsn["id"],
            "source_heading": "Elongation",
            "source_text": "Mannerist painters stretched limbs and twisted postures beyond classical harmony.",
        },
    )
    assert json_resp.status_code == 200
    json_body = json_resp.json()
    assert json_body["model_used"] == "gemini-helium"
    assert json_body["draft"]["front"].startswith("What distinguishes Mannerist")
    assert json_body["draft"]["back"].startswith("Deliberate elongation")
    assert json_body["draft"]["hint"] == "Parmigianino"
    assert len(json_calls) == 1

    # 2. Multipart text-only extraction via toolbox_core.gemini_extract.extract_structured_json
    extract_calls: list[dict[str, Any]] = []

    def _fake_extract_structured_json(**kwargs: Any) -> dict[str, Any]:
        extract_calls.append(kwargs)
        if kwargs.get("media_bytes"):
            return {
                "front": "What does the Rosetta Stone's trilingual decree record?",
                "back": "A 196 BCE priestly decree affirming Ptolemy V's royal cult in hieroglyphs, Demotic, and Greek.",
                "hint": "Memphis decree",
            }
        return {
            "front": "Why did Bretton Woods peg currencies to the US dollar?",
            "back": "The dollar was convertible to gold at $35/oz, anchoring postwar exchange rates without rigid gold transport.",
            "hint": "1944 gold-exchange standard",
        }

    monkeypatch.setattr(learn_ai_mod, "extract_structured_json", _fake_extract_structured_json)

    text_resp = client.post(
        "/api/cards/draft",
        data={"text": "In 1944, 44 nations pegged currencies to the gold-backed US dollar at Bretton Woods."},
    )
    assert text_resp.status_code == 200
    text_body = text_resp.json()
    assert text_body["model_used"] == "gemini-helium"
    assert "Bretton Woods" in text_body["draft"]["front"]
    assert "$35/oz" in text_body["draft"]["back"]
    assert text_body["draft"]["hint"] == "1944 gold-exchange standard"
    assert extract_calls[-1]["media_bytes"] is None
    assert extract_calls[-1]["model"] == "gemini-helium"
    assert "1944" in extract_calls[-1]["text"]

    # 3. Multipart image + text extraction
    fake_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake-plaque-bytes"
    media_resp = client.post(
        "/api/cards/draft",
        data={"text": "Museum plaque from British Museum"},
        files={"file": ("rosetta-plaque.png", fake_png, "image/png")},
    )
    assert media_resp.status_code == 200
    media_body = media_resp.json()
    assert "Rosetta Stone" in media_body["draft"]["front"]
    assert "Ptolemy V" in media_body["draft"]["back"]
    assert media_body["draft"]["hint"] == "Memphis decree"
    assert extract_calls[-1]["media_bytes"] == fake_png
    assert extract_calls[-1]["mime_type"] == "image/png"
    assert extract_calls[-1]["filename"] == "rosetta-plaque.png"
    assert "Museum plaque" in extract_calls[-1]["text"]

    # 3b. Multipart image-only extraction (no text field)
    img_only_resp = client.post(
        "/api/cards/draft",
        files={"file": ("diagram.png", fake_png, "image/png")},
    )
    assert img_only_resp.status_code == 200
    assert "Rosetta Stone" in img_only_resp.json()["draft"]["front"]
    assert extract_calls[-1]["media_bytes"] == fake_png
    assert extract_calls[-1]["text"] == ""

    # 4. Empty multipart input returns 400 (whitespace text, and 0-byte upload)
    empty_resp = client.post("/api/cards/draft", data={"text": "   "})
    assert empty_resp.status_code == 400

    empty_file_resp = client.post(
        "/api/cards/draft",
        files={"file": ("empty.png", b"", "image/png")},
    )
    assert empty_file_resp.status_code == 400

    # 5. ExtractionError status_code and detail propagate cleanly as HTTPException
    def _raise_rate_limit(**_kwargs: Any) -> dict[str, Any]:
        raise ExtractionError("Gemini rate limit exceeded.", status_code=429)

    monkeypatch.setattr(learn_ai_mod, "extract_structured_json", _raise_rate_limit)
    err_429 = client.post("/api/cards/draft", data={"text": "Noether's theorem"})
    assert err_429.status_code == 429
    assert err_429.json()["detail"] == "Gemini rate limit exceeded."

    def _raise_too_large(**_kwargs: Any) -> dict[str, Any]:
        raise ExtractionError("File is too large for extraction (12 MiB max).", status_code=413)

    monkeypatch.setattr(learn_ai_mod, "extract_structured_json", _raise_too_large)
    err_413 = client.post(
        "/api/cards/draft",
        files={"file": ("huge.pdf", b"%PDF-1.4...", "application/pdf")},
    )
    assert err_413.status_code == 413
    assert "12 MiB" in err_413.json()["detail"]
