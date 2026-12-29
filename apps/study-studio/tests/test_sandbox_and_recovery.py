"""Sandbox runner isolation, AGENTS.md user-notes preservation, and stale-conversation recovery tests."""

from __future__ import annotations

from pathlib import Path

from conftest import CSRF_HEADERS, FakeAgentRunner, auth_cookie, make_settings
from fastapi.testclient import TestClient

from app.agent_runner import DockerAgyRunner, StudyAgentRunner
from app.db import Database
from app.main import create_studio_app
from app.prompts import ensure_topic_workspace
from toolbox_core.overrides import DEFAULT_USER_NOTES_MARKER, clear_override_caches


def test_agents_md_preserves_user_notes_and_loads_custom_prompt(tmp_path: Path) -> None:
    clear_override_caches()
    settings = make_settings(tmp_path)
    (settings.data_dir / "custom_prompt.md").write_text(
        "Always check units and show one concrete intuition check.",
        encoding="utf-8",
    )
    runner = FakeAgentRunner()
    client = TestClient(create_studio_app(settings, runner=runner))
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    topic = client.post(
        "/api/topics",
        json={"title": "Physics Mechanics", "level": "high_school"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]
    agents_md = settings.users_dir / son["id"] / "topics" / topic["id"] / "AGENTS.md"
    initial = agents_md.read_text(encoding="utf-8")
    assert "Always check units and show one concrete intuition check." in initial
    assert DEFAULT_USER_NOTES_MARKER in initial

    # Append user notes below the marker and regenerate workspace (e.g. changing level/title)
    agents_md.write_text(initial + "My custom note: prioritize AP Physics C FRQs.\n", encoding="utf-8")
    ensure_topic_workspace(
        settings.users_dir,
        son["id"],
        topic["id"],
        topic_title="Physics Mechanics Updated",
        topic_level="college",
        data_dir=settings.data_dir,
    )
    regenerated = agents_md.read_text(encoding="utf-8")
    assert "Physics Mechanics Updated" in regenerated
    assert "Target level: College" in regenerated
    assert "My custom note: prioritize AP Physics C FRQs." in regenerated
    assert "Always check units and show one concrete intuition check." in regenerated

    # First turn prompt also receives data/custom_prompt.md
    turn_res = client.post(
        f"/api/topics/{topic['id']}/turns",
        json={"prompt": "Derive escape velocity"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert turn_res.status_code == 200
    assert "Always check units and show one concrete intuition check." in runner.calls[0]["prompt"]


def test_docker_sandbox_runner_isolates_admin_oauth_and_uses_core_args(
    tmp_path: Path, monkeypatch
) -> None:
    settings = make_settings(tmp_path)
    assert settings.admin_gemini_dir is not None
    (settings.admin_gemini_dir / "antigravity-cli").mkdir(parents=True, exist_ok=True)
    (settings.admin_gemini_dir / "antigravity-cli" / "antigravity-oauth-token-unified").write_text(
        "tok", encoding="utf-8"
    )
    (settings.admin_gemini_dir / "antigravity-cli" / "conversation_summaries.db").write_text(
        "sqlite-lock-risk", encoding="utf-8"
    )

    monkeypatch.setenv("TOOLBOX_SANDBOX_MEMORY", "3g")
    runner = DockerAgyRunner(settings)
    topic_dir = tmp_path / "topic-ws"
    topic_dir.mkdir()
    cmd, env_file = runner._build_docker_cmd(
        container_name="study-run-test1",
        user_id="u1",
        user_role="admin",
        topic_id="t1",
        topic_dir=topic_dir,
        prompt="hello",
    )
    assert env_file is None
    assert "wake-hub.keep-awake=true" in cmd
    assert "--memory=3g" in cmd
    isolated = settings.users_dir / "u1" / "gemini-state" / "admin-oauth" / "t1"
    assert f"{isolated}:/home/student/.gemini" in cmd
    assert (isolated / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
    assert not (isolated / "antigravity-cli" / "conversation_summaries.db").exists()


def test_stale_conversation_recovers_with_prior_turns_and_fresh_usage(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    runner = StudyAgentRunner(settings)
    seen_cmds: list[list[str]] = []

    async def _fake_stream_docker(*, cmd: list[str]):
        seen_cmds.append(list(cmd))
        if "--conversation" in cmd:
            yield {
                "kind": "result",
                "conversation_id": "65efea30-stale",
                "response": "",
                "usage": {},
                "error": 'conversation "65efea30-stale" not found',
            }
            yield {
                "kind": "process_exit",
                "returncode": 1,
                "stderr": 'error: conversation "65efea30-stale" not found',
            }
            return
        yield {"kind": "init", "conversation_id": "new-conv-789", "model": "gemini-4-neon-high"}
        yield {"kind": "text", "text": "Right triangle with opposite 3 and hypotenuse 5."}
        yield {
            "kind": "result",
            "conversation_id": "new-conv-789",
            "response": "Right triangle with opposite 3 and hypotenuse 5.",
            "usage": {"input_tokens": 500, "output_tokens": 120},
            "error": "",
        }
        yield {"kind": "process_exit", "returncode": 0, "stderr": ""}

    runner._stream_docker_backend = _fake_stream_docker  # type: ignore[method-assign]

    client = TestClient(create_studio_app(settings, runner=runner))
    db = Database(settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    topic = client.post(
        "/api/topics",
        json={"title": "Trig", "description": "SOH-CAH-TOA basics"},
        cookies=auth_cookie(settings, admin),
        headers=CSRF_HEADERS,
    ).json()["topic"]
    db.update_topic(topic["id"], admin["id"], agy_conversation_id="65efea30-stale")
    old_turn = db.create_turn(
        topic_id=topic["id"],
        user_prompt="What does SOH stand for?",
        attachments=[],
        model="gemini-4-neon-high",
        effort="high",
    )
    db.finish_turn(
        old_turn["id"],
        status="SUCCESS",
        response_md="Sine equals opposite over hypotenuse.",
        steps=[],
        input_tokens=2000,
        output_tokens=400,
    )

    resp = client.post(
        f"/api/topics/{topic['id']}/turns",
        json={"prompt": "Give me a quick beginner practice problem using SOH-CAH-TOA!"},
        cookies=auth_cookie(settings, admin),
        headers=CSRF_HEADERS,
    )
    assert resp.status_code == 200
    assert "Right triangle with opposite 3 and hypotenuse 5." in resp.text
    assert "not found" not in resp.text

    assert len(seen_cmds) == 2
    assert "--conversation" in seen_cmds[0]
    assert "--conversation" not in seen_cmds[1]
    retry_prompt = seen_cmds[1][seen_cmds[1].index("-p") + 1]
    assert "Topic: Trig" in retry_prompt
    assert "What does SOH stand for?" in retry_prompt
    assert "Sine equals opposite over hypotenuse." in retry_prompt

    updated_topic = db.get_topic(topic["id"], admin["id"])
    assert updated_topic is not None
    assert updated_topic["agy_conversation_id"] == "new-conv-789"

    turns = db.list_turns(topic["id"])
    assert len(turns) == 2
    assert turns[-1]["status"] == "SUCCESS"
    # Fresh recovered conversation must NOT subtract prior 2000/400 tokens
    assert turns[-1]["input_tokens"] == 500
    assert turns[-1]["output_tokens"] == 120
