"""Unit and FastAPI TestClient tests for the Phase 0 Toolbox Agent Kernel."""

from __future__ import annotations

import asyncio
import json
import stat
import types
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

import toolbox_core
from toolbox_core.agent_runner import (
    CANONICAL_SSE_EVENTS,
    ToolboxAgentRunner,
    format_sse_event,
)
from toolbox_core.bootstrap import build_bootstrap_payload, register_bootstrap_routes
from toolbox_core.bridges import (
    WORKSPACE_MANIFEST_FILENAME,
    BridgeHub,
    BridgeSpec,
    build_context_envelope,
    write_workspace_manifest,
)
from toolbox_core.config import _FALLBACK_APP_META, find_monorepo_root, get_catalog_app_meta
from toolbox_core.gemini_extract import register_extract_endpoint
from toolbox_core.overrides import clear_override_caches
from toolbox_core.proposals import (
    ProposalApplyResult,
    ProposalEnvelope,
    ProposalError,
    ProposalRegistry,
    ProposalUndoExpiredError,
    extract_proposals_from_text,
    normalize_proposal,
)
from toolbox_core.sandbox import StreamingProposalSanitizer

# ---------------------------------------------------------------------------
# 1. Proposals: Canonical Envelope v1, Normalization, Extraction & 10s Undo
# ---------------------------------------------------------------------------


def test_normalize_proposal_aliases_legacy_keys_and_synthesizes_title() -> None:
    # Legacy discriminator keys all map cleanly to canonical "action".
    for legacy_key in ("proposal_type", "action_type", "kind", "type"):
        norm = normalize_proposal(
            {
                legacy_key: "save_want",
                "summary": "Add Dune to the Want shelf.",
                "payload": {"title": "Dune", "medium": "book"},
            }
        )
        assert norm["action"] == "save_want"
        assert norm["title"] == "Save Want: Dune"
        assert norm["status"] == "pending"
        assert norm["id"].startswith("prop_")
        assert norm["payload"] == {"title": "Dune", "medium": "book"}
        assert norm["undo_payload"] is None
        assert norm["applied_at"] is None
        assert norm["meta"]["v"] == 1
        # Synthesized canonical JSON MUST match StreamingProposalSanitizer._TITLE_RE!
        serialized = json.dumps(norm)
        assert StreamingProposalSanitizer._TITLE_RE.search(serialized) is not None

    # Canonical "action" wins over legacy keys if both are present.
    both = normalize_proposal({"action": "create_rule", "proposal_type": "old_name", "title": "Rule"})
    assert both["action"] == "create_rule"
    assert both["title"] == "Rule"

    # Fallback title from summary when payload has no title/name.
    from_summary = normalize_proposal(
        {
            "action": "adjust_targets",
            "summary": "Shift 5% from cash into international equities. Keeps risk balanced.",
            "payload": {"delta": 5},
        }
    )
    assert from_summary["title"] == "Shift 5% from cash into international equities."

    # Fallback title from humanized action when both title and summary are omitted.
    from_action = normalize_proposal({"action": "rebalance_portfolio"})
    assert from_action["title"] == "Rebalance Portfolio"

    # Legacy status "reverted" normalizes to "undone".
    reverted = normalize_proposal({"action": "save_want", "title": "Dune", "status": "reverted"})
    assert reverted["status"] == "undone"

    # Missing action or invalid payload raises ProposalError.
    with pytest.raises(ProposalError, match="action"):
        normalize_proposal({"title": "No action"})
    with pytest.raises(ProposalError, match="payload"):
        normalize_proposal({"action": "save_want", "payload": "not-a-dict"})
    with pytest.raises(ProposalError, match="status"):
        normalize_proposal({"action": "save_want", "status": "bogus"})

    # ProposalEnvelope.from_raw roundtrip works cleanly.
    env = ProposalEnvelope.from_raw({"action_type": "add_task", "payload": {"name": "Buy milk"}})
    assert env.action == "add_task"
    assert env.title == "Add Task: Buy milk"


def test_extract_proposals_from_text_handles_arrays_malformed_and_unclosed() -> None:
    text = (
        "Here are two recommendations.\n\n"
        "```picks-proposal\n"
        '{"action": "save_want", "summary": "Classic sci-fi.", "payload": {"title": "Dune"}}\n'
        "```\n\n"
        "```picks-proposal\n"
        '[{"proposal_type": "rate_item", "title": "Rate Arrival", "payload": {"rating": "loved"}}]\n'
        "```\n\n"
        "```picks-proposal\n"
        "{not valid json\n"
        "```\n\n"
        "Closing note.\n"
        "```picks-proposal\n"
        '{"action": "truncated", "title": "Unclosed block'
    )
    clean, proposals, malformed = extract_proposals_from_text(text, "picks-proposal")
    assert "picks-proposal" not in clean
    assert "truncated" not in clean
    assert "Here are two recommendations." in clean
    assert "Closing note." in clean
    assert len(proposals) == 2
    assert proposals[0]["action"] == "save_want"
    assert proposals[0]["title"] == "Save Want: Dune"
    assert proposals[1]["action"] == "rate_item"
    assert proposals[1]["title"] == "Rate Arrival"
    assert len(malformed) == 2
    assert "{not valid json" in malformed[0]
    assert "truncated" in malformed[1]


class _SaveItemPayload(BaseModel):
    title: str = Field(description="Book or movie title")
    medium: str = Field(default="book", description="book or movie")


def test_proposal_registry_prompt_apply_batch_dismiss_and_10s_undo() -> None:
    store: dict[str, dict[str, Any]] = {}
    registry = ProposalRegistry(app_key="picks", fence_tag="picks-proposal", undo_window_seconds=10.0)

    def _apply_save(payload: _SaveItemPayload, ctx: dict[str, Any]) -> ProposalApplyResult:
        item_id = f"item-{len(store) + 1}"
        store[item_id] = {"title": payload.title, "medium": payload.medium, "owner": ctx["user"]}
        return ProposalApplyResult(
            summary=f"Saved {payload.title} ({payload.medium}).",
            undo_payload={"item_id": item_id},
            data={"item_id": item_id},
            refresh_hints=["library"],
        )

    def _undo_save(undo_payload: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        removed = store.pop(undo_payload["item_id"], None)
        return {"summary": f"Removed {removed['title'] if removed else 'item'}."}

    registry.register(
        "save_want",
        _SaveItemPayload,
        "Save a book or movie to the Want list",
        _apply_save,
        undo_fn=_undo_save,
        example={"title": "Dune", "medium": "book"},
        refresh_hints=("shelf",),
    )

    @registry.action("failing_action", description="Always fails to test batch resilience")
    def _fail_apply(_payload: dict[str, Any]) -> None:
        raise RuntimeError("boom")

    # Prompt instructions stay automatically synced with registered Pydantic schema!
    md = registry.render_prompt_instructions("picks-proposal")
    assert "```picks-proposal" in md
    assert '"title"' in md
    assert "`save_want`" in md
    assert "undoable" in md
    assert "`title` (string, required)" in md
    assert "`medium` (string, optional)" in md
    assert "Dune" in md

    t0 = datetime(2026, 12, 28, 12, 0, 0, tzinfo=UTC)
    applied_res = registry.apply_one(
        {"action_type": "save_want", "payload": {"title": "Arrival", "medium": "movie"}},
        context={"user": "reader@example.com"},
        now=t0,
    )
    assert applied_res["ok"] is True
    assert applied_res["undoable"] is True
    assert applied_res["undo_window_seconds"] == 10.0
    assert set(applied_res["refresh_hints"]) == {"shelf", "library"}
    prop = applied_res["proposal"]
    assert prop["status"] == "applied"
    assert prop["undo_payload"] == {"item_id": "item-1"}
    assert "item-1" in store

    # Compensating Undo within 10s succeeds and restores state.
    undo_res = registry.undo_applied(prop, context={"user": "reader@example.com"}, now=t0 + timedelta(seconds=6))
    assert undo_res["ok"] is True
    assert undo_res["proposal"]["status"] == "undone"
    assert "item-1" not in store

    # Cannot undo an already undone proposal.
    with pytest.raises(ProposalError) as already_undone:
        registry.undo_applied(undo_res["proposal"], now=t0 + timedelta(seconds=7))
    assert already_undone.value.status_code == 409

    # Expired 10s undo window raises ProposalUndoExpiredError (409).
    applied2 = registry.apply_one(
        {"action": "save_want", "payload": {"title": "Solaris"}},
        context={"user": "reader@example.com"},
        now=t0,
    )
    with pytest.raises(ProposalUndoExpiredError) as exp_exc:
        registry.undo_applied(applied2["proposal"], now=t0 + timedelta(seconds=10.5))
    assert exp_exc.value.status_code == 409

    # Schema validation error -> 422.
    with pytest.raises(ProposalError) as val_exc:
        registry.apply_one({"action": "save_want", "payload": {}})
    assert val_exc.value.status_code == 422

    # Batch apply handles mixed pending/already-applied/failing proposals cleanly.
    batch = registry.apply_batch(
        [
            applied2["proposal"],  # already applied -> skipped
            {"action": "save_want", "payload": {"title": "Foundation"}},
            {"action": "failing_action", "payload": {}},
        ],
        context={"user": "reader@example.com"},
        now=t0,
    )
    assert batch["ok"] is False
    assert len(batch["applied"]) == 1
    assert len(batch["failed"]) == 1
    assert batch["failed"][0]["status"] == "failed"
    assert len(batch["skipped"]) == 1

    # Batch dismiss marks pending items as dismissed and skips terminal ones.
    dismissed = registry.dismiss_batch(
        [
            applied2["proposal"],  # already applied -> skipped
            {"action": "save_want", "payload": {"title": "Skip Me"}},
        ],
        reason="Not now",
        now=t0,
    )
    assert dismissed["ok"] is True
    assert dismissed["count"] == 1
    assert dismissed["dismissed"][0]["status"] == "dismissed"
    assert dismissed["dismissed"][0]["meta"]["dismiss_reason"] == "Not now"
    assert len(dismissed["skipped"]) == 1


# ---------------------------------------------------------------------------
# 2. ToolboxAgentRunner: Docker + Direct Gemini API, Feedback, Custom Prompt, SSE
# ---------------------------------------------------------------------------


class _FakeStreamReader:
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = list(lines)

    async def readline(self) -> bytes:
        if not self._lines:
            return b""
        return self._lines.pop(0)

    async def read(self, _n: int = -1) -> bytes:
        if not self._lines:
            return b""
        data = b"".join(self._lines)
        self._lines.clear()
        return data


def test_toolbox_agent_runner_docker_streaming_feedback_prompt_and_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_override_caches()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "custom_prompt.md").write_text("Always prefer concise bullet points.", encoding="utf-8")
    (data_dir / "custom_sync_hook.py").write_text("# local hook\n", encoding="utf-8")

    ws_dir = tmp_path / "workspace"
    outbox_dir = tmp_path / "feedback-outbox"

    registry = ProposalRegistry(app_key="picks", fence_tag="picks-proposal")
    registry.register("save_want", _SaveItemPayload, "Save to shelf", lambda p: p.title)

    hub = BridgeHub(
        "picks",
        bridge_specs=[
            BridgeSpec(from_app="study", url_env="STUDY_BRIDGE_URL", token_env="STUDY_BRIDGE_TOKEN", name="Study")
        ],
        env={"STUDY_BRIDGE_URL": "http://127.0.0.1:8080/internal/context", "STUDY_BRIDGE_TOKEN": "super-secret-tok"},
    )

    runner = ToolboxAgentRunner(
        app_key="picks",
        proposal_registry=registry,
        bridge_hub=hub,
        data_dir=data_dir,
        users_dir=tmp_path / "users",
        gemini_api_key="AIzaFakeTestKeyNotReal1234567890",
        feedback_outbox_dir=outbox_dir,
        inject_proposal_instructions=True,
        capabilities={"autofill": True, "api_key": "must-not-leak-to-manifest"},
    )

    captured: dict[str, Any] = {}

    async def _fake_exec(*cmd: str, **_kwargs: Any) -> Any:
        captured["cmd"] = list(cmd)

        # Verify env file permissions (0o600) while process is running!
        env_idx = cmd.index("--env-file")
        env_path = Path(cmd[env_idx + 1])
        captured["env_path"] = env_path
        captured["env_mode"] = stat.S_IMODE(env_path.stat().st_mode)

        # Verify /feedback mount exists and simulate the in-sandbox `toolbox-feedback` CLI writing an event!
        fb_host: Path | None = None
        for i, arg in enumerate(cmd):
            if arg == "-v" and i + 1 < len(cmd) and cmd[i + 1].endswith(":/feedback"):
                fb_host = Path(cmd[i + 1].split(":", 1)[0])
        assert fb_host is not None and fb_host.is_dir()
        captured["fb_host"] = fb_host
        (fb_host / "events.jsonl").write_text(
            json.dumps(
                {
                    "category": "missing_tool",
                    "severity": "medium",
                    "trigger": "agent_observation",
                    "title": "Need series lookup helper",
                    "detail": "User alice@example.com asked for trilogy order.",
                }
            )
            + "\n",
            encoding="utf-8",
        )

        # Stream-json output split across tricky fence boundaries to prove zero-leak streaming!
        full_reply = (
            "Here is a great pick.\n\n"
            "```picks-proposal\n"
            '{"title": "Save Dune to Want", "action": "save_want", "summary": "Sci-fi classic.", '
            '"payload": {"title": "Dune", "medium": "book"}}\n'
            "```\n\n"
            "Enjoy!"
        )
        chunks = [full_reply[i : i + 9] for i in range(0, len(full_reply), 9)]
        stdout_lines = [
            (json.dumps({"event": "init", "conversation_id": "conv-42", "init": {"model": "gemini-helium-high"}}) + "\n").encode(),
            (
                json.dumps(
                    {
                        "event": "step_update",
                        "step_update": {
                            "step_type": "tool",
                            "step_index": 0,
                            "state": "RUNNING",
                            "tool_info": {"name": "read_file", "parameters": {"path": "/workspace/_toolbox_manifest.json"}},
                        },
                    }
                )
                + "\n"
            ).encode(),
            (
                json.dumps(
                    {
                        "event": "step_update",
                        "step_update": {
                            "step_type": "tool",
                            "step_index": 0,
                            "state": "DONE",
                            "duration_seconds": 0.42,
                            "tool_info": {"name": "read_file", "parameters": {"path": "/workspace/_toolbox_manifest.json"}},
                        },
                    }
                )
                + "\n"
            ).encode(),
            *[
                (
                    json.dumps(
                        {
                            "event": "step_update",
                            "step_update": {"step_type": "agent_response", "text_delta": c},
                        }
                    )
                    + "\n"
                ).encode()
                for c in chunks
            ],
            (
                json.dumps(
                    {
                        "event": "result",
                        "result": {
                            "conversation_id": "conv-42",
                            "status": "SUCCESS",
                            "response": full_reply,
                            "usage": {"input_tokens": 120, "output_tokens": 60, "cache_read_tokens": 20},
                        },
                    }
                )
                + "\n"
            ).encode(),
        ]

        class _FakeProc:
            stdout = _FakeStreamReader(stdout_lines)
            stderr = _FakeStreamReader([])
            returncode = 0

            async def wait(self) -> int:
                return 0

        return _FakeProc()

    monkeypatch.setattr("toolbox_core.agent_runner.asyncio.create_subprocess_exec", _fake_exec)

    async def _collect() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        async for ev in runner.stream_turn(
            prompt="Recommend a sci-fi classic.",
            scope_id="thread-1",
            user_id="reader",
            user_role="member",
            workspace_dir=ws_dir,
            model="gemini-helium-high",
            active_tab="explore",
        ):
            out.append(ev)
        return out

    events = asyncio.run(_collect())
    event_types = [ev["type"] for ev in events]

    # Every emitted event belongs strictly to the canonical SSE vocabulary.
    assert set(event_types).issubset(CANONICAL_SSE_EVENTS)
    assert "status" in event_types
    assert "tool_start" in event_types
    assert "tool_end" in event_types
    assert "text_delta" in event_types
    assert "proposal_building" in event_types
    assert "proposals" in event_types
    assert event_types[-1] == "done"

    # Zero-leak streaming: raw fence or JSON keys NEVER appear in any text_delta!
    streamed_text = "".join(ev["text"] for ev in events if ev["type"] == "text_delta")
    assert "picks-proposal" not in streamed_text
    assert '"save_want"' not in streamed_text
    assert "Here is a great pick." in streamed_text
    assert "Enjoy!" in streamed_text

    # proposal_building captured live title preview!
    building_events = [ev for ev in events if ev["type"] == "proposal_building"]
    assert any("Save Dune to Want" in ev.get("titles", []) for ev in building_events)

    # Proposals event + done event carry normalized proposal, model pill, and timing!
    proposals_ev = next(ev for ev in events if ev["type"] == "proposals")
    assert len(proposals_ev["items"]) == 1
    assert proposals_ev["items"][0]["action"] == "save_want"
    assert proposals_ev["items"][0]["title"] == "Save Dune to Want"

    done_ev = events[-1]
    assert done_ev["model"] == "gemini-helium-high"
    assert done_ev["conversation_id"] == "conv-42"
    assert isinstance(done_ev["elapsed_ms"], int) and done_ev["elapsed_ms"] >= 0
    assert isinstance(done_ev["duration_seconds"], float)
    assert done_ev["usage"]["input_tokens"] == 120
    assert done_ev["feedback_captured"] == 1

    # Prompt passed to `agy -p` included custom_prompt.md, proposal schema, AND toolbox-feedback!
    prompt_idx = captured["cmd"].index("-p")
    sent_prompt = captured["cmd"][prompt_idx + 1]
    assert "Always prefer concise bullet points." in sent_prompt
    assert "toolbox-feedback" in sent_prompt
    assert "```picks-proposal" in sent_prompt

    # Env file was 0o600 and cleaned up after run!
    assert captured["env_mode"] == 0o600
    assert not captured["env_path"].exists()

    # Feedback was ingested into outbox with PII scrubbed, and per-turn temp dir cleaned up!
    assert not captured["fb_host"].exists()
    outbox_files = list(outbox_dir.glob("*.json"))
    assert len(outbox_files) == 1
    fb_record = json.loads(outbox_files[0].read_text(encoding="utf-8"))
    assert fb_record["app_key"] == "picks"
    assert fb_record["title"] == "Need series lookup helper"
    assert "[REDACTED-EMAIL]" in fb_record["detail"]
    assert "alice@example.com" not in fb_record["detail"]

    # Workspace manifest was written and is strictly secret-free!
    manifest_path = ws_dir / WORKSPACE_MANIFEST_FILENAME
    assert manifest_path.is_file()
    manifest_raw = manifest_path.read_text(encoding="utf-8")
    assert "super-secret-tok" not in manifest_raw
    assert "must-not-leak-to-manifest" not in manifest_raw
    assert "AIzaFakeTestKey" not in manifest_raw
    manifest = json.loads(manifest_raw)
    assert manifest["app"]["key"] == "picks"
    assert manifest["bridges"]["study"]["configured"] is True
    assert manifest["proposal_actions"][0]["action"] == "save_want"
    assert "custom_prompt.md" in manifest["active_overrides"]

    # SSE framing helper produces valid SSE wire format.
    sse_wire = format_sse_event(done_ev)
    assert sse_wire.startswith("event: done\ndata: ")
    assert sse_wire.endswith("\n\n")


def test_toolbox_agent_runner_direct_gemini_api_backend(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_override_caches()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "custom_prompt.md").write_text("Keep responses under 3 sentences.", encoding="utf-8")

    sse_chunks = [
        'data: {"candidates":[{"content":{"parts":[{"thought":true,"text":"internal thoughts"}]}}]}',
        'data: {"candidates":[{"content":{"parts":[{"text":"Direct answer.\\n\\n```demo-pro"}]}}]}',
        'data: {"candidates":[{"content":{"parts":[{"text":"posal\\n{\\"action\\": \\"add_note\\", \\"title\\": \\"Add Note\\", \\"payload\\": {\\"text\\": \\"hi\\"}}\\n```"}]}}],"usageMetadata":{"promptTokenCount":40,"candidatesTokenCount":15}}',
    ]

    class _FakeStreamResp:
        is_success = True
        status_code = 200

        async def __aenter__(self) -> _FakeStreamResp:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        async def aiter_lines(self) -> Any:
            for chunk in sse_chunks:
                yield chunk

    seen_req: dict[str, Any] = {}

    class _FakeAsyncClient:
        def __init__(self, *, timeout: Any = None) -> None:
            seen_req["timeout"] = timeout

        async def __aenter__(self) -> _FakeAsyncClient:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        def stream(
            self,
            method: str,
            url: str,
            *,
            params: Any = None,
            headers: dict[str, str] | None = None,
            json: dict[str, Any] | None = None,
        ) -> _FakeStreamResp:
            seen_req.update(
                {"method": method, "url": url, "params": params, "headers": headers or {}, "json": json or {}}
            )
            return _FakeStreamResp()

    monkeypatch.setattr("toolbox_core.agent_runner.httpx.AsyncClient", _FakeAsyncClient)

    runner = ToolboxAgentRunner(
        app_key="demo",
        backend="gemini_api",
        gemini_api_key="test-gemini-key",
        data_dir=data_dir,
        enable_feedback=False,
    )

    async def _collect_sse() -> list[str]:
        return [
            frame
            async for frame in runner.stream_sse(
                prompt="Help me take a note.",
                scope_id="direct-1",
                model="gemini-helium-medium",
                system_prompt="You are a concise assistant.",
            )
        ]

    frames = asyncio.run(_collect_sse())
    assert seen_req["url"].endswith("/gemini-helium:streamGenerateContent")
    assert seen_req["headers"]["x-goog-api-key"] == "test-gemini-key"
    assert "Keep responses under 3 sentences." in seen_req["json"]["contents"][0]["parts"][0]["text"]
    assert any(f.startswith("event: text_delta\n") for f in frames)
    assert any(f.startswith("event: proposals\n") for f in frames)
    assert frames[-1].startswith("event: done\n")
    done_payload = json.loads(frames[-1].split("data: ", 1)[1])
    assert done_payload["clean_text"] == "Direct answer."
    assert done_payload["proposals"][0]["action"] == "add_note"
    assert done_payload["model"] == "gemini-helium-medium"
    assert done_payload["usage"]["input_tokens"] == 40
    # Thought parts must never leak into text_delta!
    assert not any("internal thoughts" in f for f in frames)


def test_toolbox_agent_runner_cancel_and_concurrent_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    killed_containers: list[str] = []
    started = asyncio.Event()
    release = asyncio.Event()

    async def _fake_exec(*cmd: str, **_kwargs: Any) -> Any:
        if cmd[:3] == ("docker", "rm", "-f"):
            killed_containers.append(cmd[3])
            release.set()

            class _KillProc:
                async def wait(self) -> int:
                    return 0

            return _KillProc()

        started.set()

        class _SlowStdout:
            async def readline(self) -> bytes:
                await release.wait()
                return b""

        class _SlowProc:
            stdout = _SlowStdout()
            stderr = _FakeStreamReader([])
            returncode = 137

            async def wait(self) -> int:
                return 137

        return _SlowProc()

    monkeypatch.setattr("toolbox_core.agent_runner.asyncio.create_subprocess_exec", _fake_exec)

    runner = ToolboxAgentRunner(
        app_key="habits",
        gemini_api_key="test-key",
        users_dir=tmp_path / "users",
        enable_feedback=False,
    )

    async def _run_cancel_scenario() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        events: list[dict[str, Any]] = []
        second_events: list[dict[str, Any]] = []

        async def _consume() -> None:
            async for ev in runner.run_turn(
                prompt="Wait forever",
                scope_id="scope-x",
                workspace_dir=tmp_path / "ws",
            ):
                events.append(ev)

        task = asyncio.create_task(_consume())
        await started.wait()
        assert runner.is_running("scope-x") is True

        # Concurrent second turn on same scope is rejected cleanly.
        async for ev in runner.stream_turn(
            prompt="Concurrent turn",
            scope_id="scope-x",
            workspace_dir=tmp_path / "ws",
        ):
            second_events.append(ev)

        assert await runner.cancel("scope-x") is True
        await task
        assert runner.is_running("scope-x") is False
        return events, second_events

    ev_first, ev_second = asyncio.run(_run_cancel_scenario())
    assert len(killed_containers) == 1
    assert ev_second[-1]["type"] == "error"
    assert "already running" in ev_second[-1]["error"].lower()
    assert ev_first[-1]["type"] == "status"
    assert ev_first[-1]["status"] == "cancelled"
    assert ev_first[-1]["cancelled"] is True


# ---------------------------------------------------------------------------
# 3. Bootstrap & Strict 401 Session Routes
# ---------------------------------------------------------------------------


def test_bootstrap_routes_strict_401_and_authenticated_payload(tmp_path: Path) -> None:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / "picks.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )

    app = FastAPI()

    def _current_user(request: Request) -> dict[str, Any]:
        email = request.headers.get("x-test-email", "").strip()
        if not email:
            raise HTTPException(status_code=401, detail="Sign in required.")
        return {"email": email, "role": "admin" if email.startswith("admin") else "member"}

    register_bootstrap_routes(
        app,
        app_key="picks",
        get_current_user=_current_user,
        capabilities=lambda u: {"gemini_configured": True, "is_owner": u["role"] == "admin"},
        extra_builder=lambda u: {"sync": {"enabled": True, "user_role": u["role"]}},
        also_auth_me=True,
        allowlist_dir=al_dir,
        wake_origin="https://wake.example.com",
    )

    client = TestClient(app)

    # Unauthenticated: strict 401 across /api/bootstrap, /api/me, and /api/auth/me — ZERO suite leakage!
    for route in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        resp = client.get(route)
        assert resp.status_code == 401
        raw = resp.text.lower()
        assert "suite_apps" not in raw
        assert "wake.example.com" not in raw

    # Authenticated: all three return full canonical bootstrap payload with Cache-Control: no-store!
    for route in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        resp = client.get(route, headers={"x-test-email": "admin@example.com"})
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-store"
        body = resp.json()
        assert body["authenticated"] is True
        assert body["user"]["email"] == "admin@example.com"
        assert body["user"]["is_admin"] is True
        assert body["app"]["key"] == "picks"
        assert body["app"]["name"] == "Picks"
        assert body["app"]["group"] == "advisor"
        assert body["app"]["accent"] == {"light": "#7a4424", "dark": "#e8a57d"}
        assert body["suite"]["wake_origin"] == "https://wake.example.com"
        assert body["suite"]["suite_apps"][0]["key"] == "picks"
        assert body["capabilities"] == {"gemini_configured": True, "is_owner": True}
        assert body["sync"] == {"enabled": True, "user_role": "admin"}
        assert "ui_version" in body and isinstance(body["ui_version"], str)

    # Even if get_current_user returns None instead of raising, strict 401 is enforced!
    app_none = FastAPI()
    register_bootstrap_routes(app_none, app_key="picks", get_current_user=lambda: None)
    none_client = TestClient(app_none)
    assert none_client.get("/api/bootstrap").status_code == 401
    assert none_client.get("/api/me").status_code == 401
    assert none_client.get("/api/auth/me").status_code == 404

    # Direct build_bootstrap_payload check.
    direct = build_bootstrap_payload("study", "student@example.com", is_admin=False, extra={"custom": 1})
    assert direct["authenticated"] is True
    assert direct["app"]["group"] == "studio"
    assert direct["user"]["is_admin"] is False
    assert direct["custom"] == 1


# ---------------------------------------------------------------------------
# 4. BridgeHub & Secret-Free Workspace Manifest
# ---------------------------------------------------------------------------


def test_bridge_hub_catalog_discovery_concurrent_fetch_and_secret_free_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fake_fetch(url: str | None, token: str | None, *, params: Any = None, timeout: float = 4.0) -> dict[str, Any] | None:
        if url and "8100" in url:
            return build_context_envelope(
                "portfolio",
                found=True,
                highlights=["Total investable: $100k", "Contact owner@example.com"],
                data={"total": 100000},
            )
        if url and "8150" in url:
            return None  # unreachable
        return None

    monkeypatch.setattr("toolbox_core.bridges.fetch_internal_bridge", _fake_fetch)

    settings = types.SimpleNamespace(
        portfolio_bridge_url="http://127.0.0.1:8100/internal/context",
        portfolio_bridge_token="secret-portfolio-token-123",
        giving_bridge_url="http://127.0.0.1:8150/internal/context",
        giving_bridge_token="secret-giving-token-456",
        spending_bridge_url="",
        spending_bridge_token="",
    )
    # Seed an isolated repo root with a synthetic local multi-bridge app in catalog.local.json
    repo_root = find_monorepo_root(Path(__file__))
    assert repo_root is not None
    fake_root = tmp_path / "repo"
    fake_root.mkdir()
    (fake_root / "catalog.json").write_text((repo_root / "catalog.json").read_text(encoding="utf-8"), encoding="utf-8")
    (fake_root / "catalog.local.json").write_text(
        json.dumps(
            {
                "apps": {
                    "ledger": {
                        "name": "Ledger Summary",
                        "group": "advisor",
                        "path": "apps-local/ledger",
                        "ports": {"main": 8260},
                        "subdomains": {"main": "ledger"},
                        "accent": {"light": "#96233a", "dark": "#f08da0"},
                        "consumes_bridges": [
                            {
                                "from_app": "portfolio",
                                "url_env": "PORTFOLIO_BRIDGE_URL",
                                "token_env": "PORTFOLIO_BRIDGE_TOKEN",
                            },
                            {
                                "from_app": "giving",
                                "url_env": "GIVING_BRIDGE_URL",
                                "token_env": "GIVING_BRIDGE_TOKEN",
                            },
                            {
                                "from_app": "spending",
                                "url_env": "SPENDING_BRIDGE_URL",
                                "token_env": "SPENDING_BRIDGE_TOKEN",
                            },
                        ],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    hub = BridgeHub("ledger", settings=settings, env={}, root_dir=fake_root)
    assert set(hub.specs.keys()) == {"portfolio", "giving", "spending"}
    assert set(hub.configured_apps()) == {"portfolio", "giving"}

    fetched = hub.fetch_all(email="user@example.com", common_params={"year": 2026})
    assert fetched["portfolio"]["connected"] is True
    assert fetched["portfolio"]["found"] is True
    assert fetched["giving"]["configured"] is True
    assert fetched["giving"]["connected"] is False
    assert fetched["spending"]["configured"] is False

    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    (ws_dir / "ledger_state.json").write_text("{}", encoding="utf-8")

    manifest_path = write_workspace_manifest(
        ws_dir,
        app_key="ledger",
        capabilities={
            "autofill": True,
            "gemini_api_key": "AIzaSuperSecretValue123456789012345",
            "sentry_dsn": "https://secret@sentry.invalid/1",
        },
        bridges={
            **hub.manifest_summary(fetched),
            "leaked_token": "should-be-stripped",
            "user_email": "private@example.com",
        },
        proposal_actions=[{"action": "add_income", "undoable": True}],
        active_overrides=["custom_rules.json"],
        extra={"note": "Bearer supersecrettokenvalue12345 and test@example.com"},
    )

    raw_text = manifest_path.read_text(encoding="utf-8")
    for forbidden in (
        "secret-portfolio-token",
        "secret-giving-token",
        "AIzaSuperSecretValue",
        "sentry.invalid",
        "should-be-stripped",
        "private@example.com",
        "owner@example.com",
        "test@example.com",
        "supersecrettokenvalue",
    ):
        assert forbidden not in raw_text, f"Secret/PII leaked into manifest: {forbidden}"

    doc = json.loads(raw_text)
    assert doc["app"]["key"] == "ledger"
    assert doc["capabilities"] == {"autofill": True}
    assert doc["bridges"]["portfolio"]["status"] == "connected"
    assert doc["bridges"]["giving"]["status"] == "unreachable"
    assert doc["bridges"]["spending"]["status"] == "not_configured"
    assert doc["proposal_actions"] == [{"action": "add_income", "undoable": True}]
    assert doc["workspace_files"] == ["ledger_state.json"]
    assert doc["active_overrides"] == ["custom_rules.json"]


# ---------------------------------------------------------------------------
# 5. Universal register_extract_endpoint (JSON + Multipart, Mocked Gemini)
# ---------------------------------------------------------------------------


def test_register_extract_endpoint_json_multipart_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = FastAPI()

    def _current_user(request: Request) -> dict[str, str]:
        if request.headers.get("x-auth") != "ok":
            raise HTTPException(status_code=401, detail="Sign in required.")
        return {"email": "user@example.com"}

    seen_calls: list[dict[str, Any]] = []

    def _fake_extract(**kwargs: Any) -> dict[str, Any]:
        seen_calls.append(kwargs)
        return {"title": "The Left Hand of Darkness", "year": 1969}

    monkeypatch.setattr("toolbox_core.gemini_extract.extract_structured_json", _fake_extract)

    register_extract_endpoint(
        app,
        "/api/items/extract",
        schema={"type": "OBJECT", "properties": {"title": {"type": "STRING"}}},
        system_prompt="Extract book metadata.",
        get_current_user=_current_user,
        api_key="test-key",
        model="gemini-helium",
        postprocess=lambda raw: {"fields": {**raw, "title": raw["title"].strip()}, "warnings": ["Check year"]},
    )

    client = TestClient(app)

    # Unauthenticated -> 401.
    assert client.post("/api/items/extract", json={"text": "Ursula K. Le Guin"}).status_code == 401

    # JSON text + URL -> 200.
    r_json = client.post(
        "/api/items/extract",
        headers={"x-auth": "ok"},
        json={"text": "Book note", "url": "https://example.org/book"},
    )
    assert r_json.status_code == 200
    assert r_json.json() == {
        "ok": True,
        "fields": {"title": "The Left Hand of Darkness", "year": 1969},
        "warnings": ["Check year"],
        "model": "gemini-helium",
    }
    assert "https://example.org/book" in seen_calls[-1]["text"]

    # Multipart PNG upload + caption -> 200.
    png_bytes = b"\x89PNG\r\n\x1a\nfake-image"
    r_multi = client.post(
        "/api/items/extract",
        headers={"x-auth": "ok"},
        data={"text": "Cover photo"},
        files={"file": ("cover.png", png_bytes, "image/png")},
    )
    assert r_multi.status_code == 200
    assert seen_calls[-1]["media_bytes"] == png_bytes
    assert seen_calls[-1]["filename"] == "cover.png"
    assert seen_calls[-1]["text"] == "Cover photo"

    # Empty JSON -> 400.
    assert client.post("/api/items/extract", headers={"x-auth": "ok"}, json={}).status_code == 400

    # Invalid URL scheme -> 400.
    assert (
        client.post(
            "/api/items/extract",
            headers={"x-auth": "ok"},
            json={"url": "javascript:alert(1)"},
        ).status_code
        == 400
    )

    # Oversized multipart upload -> 413.
    register_extract_endpoint(
        app,
        "/api/items/extract-small",
        schema={"type": "OBJECT", "properties": {"title": {"type": "STRING"}}},
        system_prompt="Extract.",
        get_current_user=_current_user,
        api_key="test-key",
        max_bytes=16,
    )
    r_big = client.post(
        "/api/items/extract-small",
        headers={"x-auth": "ok"},
        files={"file": ("big.png", b"x" * 64, "image/png")},
    )
    assert r_big.status_code == 413

    # Missing API key passes through ExtractionError -> 503.
    monkeypatch.undo()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    app_nokey = FastAPI()
    register_extract_endpoint(
        app_nokey,
        "/api/extract-nokey",
        schema={"type": "OBJECT", "properties": {"title": {"type": "STRING"}}},
        system_prompt="Extract.",
        get_current_user=lambda: {"email": "user@example.com"},
        api_key="",
    )
    assert TestClient(app_nokey).post("/api/extract-nokey", json={"text": "hello"}).status_code == 503


# ---------------------------------------------------------------------------
# 6. _FALLBACK_APP_META Parity with catalog.json & Top-Level Exports
# ---------------------------------------------------------------------------


def test_fallback_app_meta_matches_catalog_json_all_12_apps() -> None:
    root = find_monorepo_root(Path(__file__))
    assert root is not None
    catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    catalog_apps = catalog["apps"]

    assert set(catalog_apps.keys()) == set(_FALLBACK_APP_META.keys())
    assert len(_FALLBACK_APP_META) == 13

    for key, entry in catalog_apps.items():
        fb = _FALLBACK_APP_META[key]
        assert fb["name"] == entry["name"], f"Name mismatch for {key}"
        assert fb["group"] == entry["group"], f"Group mismatch for {key}"
        assert fb["accent_light"] == entry["accent"]["light"], f"Light accent mismatch for {key}"
        assert fb["accent_dark"] == entry["accent"]["dark"], f"Dark accent mismatch for {key}"
        assert fb["subdomain"] == entry["subdomains"]["main"], f"Subdomain mismatch for {key}"
        assert fb["port"] == entry["ports"]["main"], f"Port mismatch for {key}"

    # Verify picks Warm Umber and radar Garnet Crimson specifically.
    picks = get_catalog_app_meta("picks", root_dir=root)
    assert picks["accent_light"] == "#7a4424"
    assert picks["accent_dark"] == "#e8a57d"
    assert picks["group"] == "advisor"

    radar = get_catalog_app_meta("radar", root_dir=root)
    assert radar["accent_light"] == "#9b1c31"
    assert radar["accent_dark"] == "#f27c8e"
    assert radar["group"] == "advisor"


def test_top_level_toolbox_core_exports(monkeypatch: pytest.MonkeyPatch) -> None:
    for sym in (
        "ProposalEnvelope",
        "ProposalRegistry",
        "normalize_proposal",
        "extract_proposals_from_text",
        "ToolboxAgentRunner",
        "format_sse_event",
        "build_bootstrap_payload",
        "register_bootstrap_routes",
        "BridgeHub",
        "write_workspace_manifest",
        "register_extract_endpoint",
        "get_catalog_app_meta",
        "assert_toolbox_app_contract",
    ):
        assert hasattr(toolbox_core, sym), f"Missing export toolbox_core.{sym}"

    # Verify lazy UI re-export + bootstrap ui_version resolution when toolbox_core.ui is present.
    import sys

    fake_ui = types.ModuleType("toolbox_core.ui")
    fake_ui.get_ui_version_hash = lambda: "abc123def456"  # type: ignore[attr-defined]
    fake_ui.mount_toolbox_ui = lambda app, **_kw: "abc123def456"  # type: ignore[attr-defined]
    fake_ui.ui_asset_url = lambda fn, prefix="/_toolbox/ui": f"{prefix}/v/abc123def456/{fn}"  # type: ignore[attr-defined]
    fake_ui.toolbox_ui_head_tags = lambda *a, **kw: ""  # type: ignore[attr-defined]
    fake_ui.sw_response = lambda *a, **kw: None  # type: ignore[attr-defined]
    fake_ui.create_lab_app = lambda: FastAPI()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "toolbox_core.ui", fake_ui)
    ui_syms = (
        "mount_toolbox_ui",
        "get_ui_version_hash",
        "ui_asset_url",
        "toolbox_ui_head_tags",
        "sw_response",
        "create_lab_app",
    )
    saved_ui = {sym: toolbox_core.__dict__[sym] for sym in ui_syms if sym in toolbox_core.__dict__}
    try:
        for ui_sym in ui_syms:
            toolbox_core.__dict__.pop(ui_sym, None)
            assert getattr(toolbox_core, ui_sym) is getattr(fake_ui, ui_sym)

        payload = build_bootstrap_payload("picks", "reader@example.com")
        assert payload["ui_version"] == "abc123def456"
    finally:
        for ui_sym in ui_syms:
            if ui_sym in saved_ui:
                toolbox_core.__dict__[ui_sym] = saved_ui[ui_sym]
            else:
                toolbox_core.__dict__.pop(ui_sym, None)
