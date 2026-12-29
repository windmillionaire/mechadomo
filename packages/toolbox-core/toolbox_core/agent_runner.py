"""Unified sandboxed & direct-API AI agent runner for Personal Toolbox apps.

Replaces per-app ``DockerAgyRunner`` copies with a single configurable, subclassable
``ToolboxAgentRunner`` that automatically wires:
- Zero-leak ``StreamingProposalSanitizer`` + Canonical Proposal Envelope v1 extraction
- Mtime-cached ``data/custom_prompt.md`` injection via ``toolbox_core.overrides``
- Automatic ``toolbox-feedback`` capture & outbox spooling (never silently dropped)
- Secret-free ``/workspace/_toolbox_manifest.json`` generation via ``toolbox_core.bridges``
- Canonical SSE event framing (``status``, ``tool_start``, ``tool_end``, ``text_delta``,
  ``proposal_building``, ``proposals``, ``done``, ``error``) with model & elapsed timing
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import requests

from toolbox_core.bridges import BridgeHub, write_workspace_manifest
from toolbox_core.gemini_extract import DEFAULT_GEMINI_MODEL, GEMINI_API_BASE
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalRegistry, extract_proposals_from_text
from toolbox_core.sandbox import (
    StreamingProposalSanitizer,
    build_docker_sandbox_args,
    load_suite_feedback,
    normalize_usage,
    prepare_isolated_oauth_dir,
    summarize_tool_step,
)

logger = logging.getLogger("toolbox_core.agent_runner")

CANONICAL_SSE_EVENTS: frozenset[str] = frozenset(
    {
        "status",
        "tool_start",
        "tool_end",
        "text_delta",
        "proposal_building",
        "proposals",
        "done",
        "error",
    }
)

_HELIUM_TIERS = ("low", "medium", "high", "xhigh")
_TERMINAL_TOOL_STATES = frozenset({"DONE", "COMPLETED", "ERROR", "FAILED", "CANCELLED"})


def format_sse_event(event: Mapping[str, Any]) -> str:
    """Serialize a canonical runner event dict into SSE wire framing."""
    event_name = str(event.get("type") or "message").strip() or "message"
    return f"event: {event_name}\ndata: {json.dumps(dict(event), ensure_ascii=False)}\n\n"


def _discover_active_override_names(data_dir: Path | None) -> list[str]:
    """Return filenames (never contents) of active customization overrides in ``data_dir``."""
    if data_dir is None or not data_dir.is_dir():
        return []
    found: list[str] = []
    try:
        for path in sorted(data_dir.iterdir()):
            if not path.is_file():
                continue
            name = path.name
            if name == "custom_prompt.md" or (
                name.startswith("custom_") and path.suffix.lower() in {".json", ".py", ".md"}
            ):
                found.append(name)
    except OSError:
        return []
    return found


def _safe_path_component(raw: str, fallback: str = "user") -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in (raw or ""))[:80]
    return cleaned or fallback


def _build_api_agy_settings() -> dict[str, Any]:
    return {
        "modelProvider": "gemini",
        "showThinking": True,
        "disableSlashCommands": True,
        "customModelsConfig": {
            "customModels": {
                f"gemini-helium-{tier}": {
                    "modelName": "gemini-api://gemini-helium",
                    "label": f"gemini-helium-{tier}",
                }
                for tier in _HELIUM_TIERS
            }
        },
    }


def _normalize_gemini_usage(raw: Mapping[str, Any] | None) -> dict[str, int]:
    meta = raw or {}
    in_tok = int(meta.get("promptTokenCount") or 0)
    out_tok = int(meta.get("candidatesTokenCount") or 0)
    cached_tok = int(meta.get("cachedContentTokenCount") or 0)
    total_tok = int(meta.get("totalTokenCount") or (in_tok + out_tok))
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_tokens": cached_tok,
        "total_tokens": total_tok,
    }


class ToolboxAgentRunner:
    """Shared configurable agent runner supporting Docker-sandboxed ``agy`` and direct Gemini API."""

    def __init__(
        self,
        *,
        app_key: str = "",
        settings: Any = None,
        proposal_fence_tag: str | None = None,
        extra_fence_tags: Sequence[str] = (),
        proposal_registry: ProposalRegistry | None = None,
        bridge_hub: BridgeHub | None = None,
        backend: Literal["docker", "gemini_api"] = "docker",
        enable_feedback: bool = True,
        inject_custom_prompt: bool = True,
        inject_proposal_instructions: bool = False,
        write_manifest: bool = True,
        default_timeout: str = "10m",
        default_memory: str = "2g",
        default_cpus: str = "1.5",
        default_pids_limit: int = 256,
        agent_image: str = "",
        sandbox_network: str = "",
        users_dir: Path | str | None = None,
        admin_gemini_dir: Path | str | None = None,
        admin_auth_mode: str = "",
        gemini_api_key: str = "",
        data_dir: Path | str | None = None,
        allowlist_file: Path | str | None = None,
        feedback_outbox_dir: Path | str | None = None,
        sentry_release: str = "",
        repo_root: Path | str | None = None,
        feedback_module: Any = None,
        capabilities: Mapping[str, Any] | Sequence[str] | None = None,
        gemini_api_timeout: float = 120.0,
    ) -> None:
        self.settings = settings
        self.app_key = (
            (app_key or "").strip().lower()
            or str(getattr(settings, "app_key", "") or "").strip().lower()
            or (proposal_registry.app_key if proposal_registry is not None else "")
        )
        self.proposal_registry = proposal_registry
        self.bridge_hub = bridge_hub
        self.backend: Literal["docker", "gemini_api"] = backend
        self.enable_feedback = bool(enable_feedback)
        self.inject_custom_prompt = bool(inject_custom_prompt)
        self.inject_proposal_instructions = bool(inject_proposal_instructions)
        self.write_manifest = bool(write_manifest)
        self.default_timeout = (default_timeout or "10m").strip()
        self.default_memory = (default_memory or "2g").strip()
        self.default_cpus = (default_cpus or "1.5").strip()
        self.default_pids_limit = int(default_pids_limit)
        self.gemini_api_timeout = float(gemini_api_timeout)

        if proposal_fence_tag is not None:
            self.proposal_fence_tag = proposal_fence_tag.strip().lower()
        elif proposal_registry is not None and proposal_registry.fence_tag:
            self.proposal_fence_tag = proposal_registry.fence_tag.strip().lower()
        elif self.app_key:
            self.proposal_fence_tag = f"{self.app_key}-proposal"
        else:
            self.proposal_fence_tag = "toolbox-proposal"

        self.extra_fence_tags: tuple[str, ...] = tuple(
            t.strip().lower() for t in extra_fence_tags if (t or "").strip()
        )

        self.agent_image = (
            agent_image or str(getattr(settings, "agent_image", "") or "study-agent:latest")
        ).strip()
        self.sandbox_network = (
            sandbox_network or str(getattr(settings, "sandbox_network", "") or "study_sandbox_net")
        ).strip()

        raw_users_dir = users_dir if users_dir is not None else getattr(settings, "users_dir", None)
        self.users_dir = Path(raw_users_dir).expanduser() if raw_users_dir else None

        raw_admin_dir = (
            admin_gemini_dir
            if admin_gemini_dir is not None
            else getattr(settings, "admin_gemini_dir", None)
        )
        self.admin_gemini_dir = Path(raw_admin_dir).expanduser() if raw_admin_dir else None

        self.admin_auth_mode = (
            admin_auth_mode or str(getattr(settings, "admin_auth_mode", "") or "antigravity")
        ).strip().lower()
        self.gemini_api_key = (
            gemini_api_key or str(getattr(settings, "gemini_api_key", "") or "")
        ).strip()

        raw_data_dir = data_dir if data_dir is not None else getattr(settings, "data_dir", None)
        self.data_dir = Path(raw_data_dir).expanduser() if raw_data_dir else None

        raw_allowlist = (
            allowlist_file if allowlist_file is not None else getattr(settings, "allowlist_file", None)
        )
        self.allowlist_file = Path(raw_allowlist).expanduser() if raw_allowlist else None
        self.feedback_outbox_dir = (
            Path(feedback_outbox_dir).expanduser() if feedback_outbox_dir else None
        )
        self.sentry_release = (
            sentry_release or str(getattr(settings, "sentry_release", "") or "")
        ).strip()
        self.repo_root = Path(repo_root).expanduser() if repo_root else None
        self._feedback_module = feedback_module
        self.capabilities = capabilities

        self._active_runs: dict[str, dict[str, Any]] = {}

    def is_running(self, scope_id: str) -> bool:
        return scope_id in self._active_runs

    async def cancel(self, scope_id: str) -> bool:
        info = self._active_runs.get(scope_id)
        if not info:
            return False
        info["cancelled"] = True
        cancel_event = info.get("cancel_event")
        if isinstance(cancel_event, threading.Event):
            cancel_event.set()
        container_name = info.get("container")
        if container_name:
            proc = await asyncio.create_subprocess_exec(
                "docker",
                "kill",
                str(container_name),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
        return True

    def auth_mode_for_role(self, user_role: str) -> str:
        if (user_role or "").strip().lower() == "admin" and self.admin_auth_mode not in {
            "api_key",
            "api-key",
            "gemini",
        }:
            return "subscription"
        return "api_key"

    def _get_feedback_module(self) -> Any | None:
        if not self.enable_feedback:
            return None
        if self._feedback_module is not None:
            return self._feedback_module
        return load_suite_feedback(self.repo_root)

    def build_effective_prompt(
        self,
        prompt: str,
        *,
        is_followup: bool = False,
        fb_mod: Any | None = None,
    ) -> str:
        """Assemble the effective turn prompt with proposal schema, ``custom_prompt.md``, and feedback hook."""
        effective = prompt or ""

        if self.inject_proposal_instructions and self.proposal_registry is not None:
            schema_block = self.proposal_registry.render_prompt_instructions(self.proposal_fence_tag)
            if schema_block.strip() and schema_block.strip() not in effective:
                effective = f"{effective.rstrip()}\n\n{schema_block.strip()}"

        if self.inject_custom_prompt and self.data_dir is not None:
            custom_text = load_custom_prompt(self.data_dir)
            if custom_text and custom_text not in effective:
                effective = f"{effective.rstrip()}\n\n## User Custom Instructions\n\n{custom_text}"

        if fb_mod is not None and callable(getattr(fb_mod, "append_feedback_instructions", None)):
            effective = fb_mod.append_feedback_instructions(
                effective,
                app_key=self.app_key or "app",
                is_followup=is_followup,
            )

        return effective

    def prepare_workspace(
        self,
        workspace_dir: Path | str,
        *,
        user_role: str = "",
        active_tab: str = "",
        bridges_status: Mapping[str, Any] | None = None,
        capabilities: Mapping[str, Any] | Sequence[str] | None = None,
    ) -> Path:
        """Ensure ``workspace_dir`` exists and write secret-free ``_toolbox_manifest.json``."""
        ws_path = Path(workspace_dir).expanduser()
        ws_path.mkdir(parents=True, exist_ok=True)
        if not self.write_manifest:
            return ws_path

        proposal_actions = (
            self.proposal_registry.list_actions() if self.proposal_registry is not None else []
        )
        bridges_arg: Mapping[str, Any] | BridgeHub | None = (
            bridges_status if bridges_status is not None else self.bridge_hub
        )
        caps_arg = capabilities if capabilities is not None else self.capabilities
        overrides = _discover_active_override_names(self.data_dir)

        write_workspace_manifest(
            ws_path,
            app_key=self.app_key or "app",
            capabilities=caps_arg,
            bridges=bridges_arg,
            proposal_actions=proposal_actions,
            active_tab=active_tab,
            user_role=user_role,
            active_overrides=overrides,
        )
        return ws_path

    def build_docker_cmd(
        self,
        *,
        container_name: str,
        user_id: str,
        user_role: str,
        scope_id: str,
        workspace_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        timeout_str: str | None = None,
        memory: str | None = None,
        cpus: str | None = None,
        isolate_gemini_dir: Path | str | None = None,
        feedback_dir: Path | None = None,
        extra_mounts: Sequence[str | tuple[Path | str, str] | tuple[Path | str, str, str]] = (),
    ) -> tuple[list[str], Path | None, str]:
        """Build hardened Docker sandbox + ``agy`` CLI invocation args."""
        use_admin_oauth = self.auth_mode_for_role(user_role) == "subscription"
        env_file_path: Path | None = None
        safe_uid = _safe_path_component(user_id, "user")
        safe_scope = _safe_path_component(scope_id, "default")
        base_users_dir = self.users_dir or (workspace_dir.parent / ".toolbox-users")

        if use_admin_oauth:
            src_gemini_dir = self.admin_gemini_dir or (Path.home() / ".gemini")
            src_gemini_dir.mkdir(parents=True, exist_ok=True)
            gemini_dir = (
                Path(isolate_gemini_dir).expanduser()
                if isolate_gemini_dir is not None
                else (base_users_dir / safe_uid / "gemini-state" / "admin-oauth" / safe_scope)
            )
            prepare_isolated_oauth_dir(src_gemini_dir, gemini_dir)
            agy_settings: dict[str, Any] = {
                "showThinking": True,
                "disableSlashCommands": True,
            }
        else:
            api_key = self.gemini_api_key or os.environ.get("GEMINI_API_KEY", "").strip()
            if not api_key:
                raise RuntimeError("GEMINI_API_KEY is not configured on the server.")
            gemini_dir = (
                Path(isolate_gemini_dir).expanduser()
                if isolate_gemini_dir is not None
                else (base_users_dir / safe_uid / "gemini-state")
            )
            gemini_dir.mkdir(parents=True, exist_ok=True)
            agy_settings = _build_api_agy_settings()
            prefix = f"{self.app_key or 'toolbox'}-env-"
            fd, tmp_name = tempfile.mkstemp(prefix=prefix, suffix=".env")
            env_file_path = Path(tmp_name)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"GEMINI_API_KEY={api_key}\n")

        workspace_dir.mkdir(parents=True, exist_ok=True)
        mounts: list[str | tuple[Path | str, str] | tuple[Path | str, str, str]] = [
            (workspace_dir, "/workspace"),
            (gemini_dir, "/home/student/.gemini"),
        ]
        if feedback_dir is not None:
            mounts.append((feedback_dir, "/feedback"))
        if extra_mounts:
            mounts.extend(extra_mounts)

        cmd = build_docker_sandbox_args(
            container_name=container_name,
            image=self.agent_image,
            network=self.sandbox_network,
            memory=memory or self.default_memory,
            cpus=cpus or self.default_cpus,
            pids_limit=self.default_pids_limit,
            mounts=mounts,
            env_file=env_file_path,
        )
        cmd.extend(
            [
                "agy",
                "-p",
                prompt,
                "--output-format",
                "stream-json",
                "--dangerously-skip-permissions",
                "--disable-slash-commands",
                "--print-timeout",
                (timeout_str or self.default_timeout),
                "--settings",
                json.dumps(agy_settings),
            ]
        )
        if conversation_id:
            cmd.extend(["--conversation", conversation_id])
        if model:
            cmd.extend(["--model", model])
        is_api_helium = (not use_admin_oauth) and model.startswith("gemini-helium-")
        has_tier_suffix = model.endswith(tuple(f"-{t}" for t in _HELIUM_TIERS))
        if is_api_helium and has_tier_suffix:
            cmd.extend(["--effort", model.rsplit("-", 1)[-1]])
        elif effort and not has_tier_suffix:
            cmd.extend(["--effort", effort])

        return cmd, env_file_path, ("subscription" if use_admin_oauth else "api_key")

    async def _stream_docker_backend(
        self,
        *,
        cmd: list[str],
    ) -> AsyncIterator[dict[str, Any]]:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        assert proc.stdout is not None
        stderr_chunks: list[str] = []

        async def _drain_stderr() -> None:
            if proc.stderr is None:
                return
            while True:
                chunk = await proc.stderr.read(4096)
                if not chunk:
                    break
                stderr_chunks.append(chunk.decode("utf-8", errors="replace"))

        stderr_task = asyncio.create_task(_drain_stderr())
        try:
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue

                # Modern agy stream-json schema ("event": "init" | "step_update" | "result")
                kind = str(ev.get("event") or "").lower()
                if kind == "init":
                    yield {
                        "kind": "init",
                        "conversation_id": str(ev.get("conversation_id") or ""),
                        "model": str((ev.get("init") or {}).get("model") or ""),
                    }
                    continue
                if kind == "step_update":
                    su = ev.get("step_update") or {}
                    step_type = str(su.get("step_type") or "").lower()
                    if step_type == "agent_response" and su.get("text_delta"):
                        yield {"kind": "text", "text": str(su["text_delta"])}
                    elif step_type == "tool":
                        step_summary = summarize_tool_step(su)
                        tool_name = str(step_summary.get("tool") or "tool")
                        detail = str(step_summary.get("detail") or "")
                        step_summary["label"] = f"{tool_name}: {detail}" if detail else tool_name
                        yield {"kind": "tool", "step": step_summary}
                    continue
                if kind == "result":
                    res = ev.get("result") or {}
                    raw_usage = res.get("usage")
                    usage: dict[str, int] = {}
                    if isinstance(raw_usage, Mapping):
                        usage = normalize_usage(raw_usage)
                        usage["total_tokens"] = int(
                            raw_usage.get("total_tokens")
                            or (usage["input_tokens"] + usage["output_tokens"])
                        )
                    yield {
                        "kind": "result",
                        "conversation_id": str(res.get("conversation_id") or ""),
                        "response": str(res.get("response") or "") if isinstance(res.get("response"), str) else "",
                        "usage": usage,
                        "error": (
                            str(res.get("error") or "Agent returned an error.")
                            if res.get("status") == "ERROR" or res.get("error")
                            else ""
                        ),
                    }
                    continue

                # Legacy/mocked stream-json fallback ("type": "delta" | "step" | "result" | "error")
                ev_type = str(ev.get("type") or "").lower()
                if ev.get("conversation_id") or ev.get("model"):
                    yield {
                        "kind": "init",
                        "conversation_id": str(ev.get("conversation_id") or ""),
                        "model": str(ev.get("model") or ""),
                    }
                if ev_type in {"message", "delta", "content", "assistant_delta", "text", "text_delta"}:
                    chunk = str(ev.get("delta") or ev.get("text") or ev.get("content") or "")
                    if chunk:
                        yield {"kind": "text", "text": chunk}
                elif ev_type in {"tool_use", "tool_call", "step"}:
                    step_summary = summarize_tool_step(ev)
                    tool_name = str(ev.get("name") or ev.get("tool") or step_summary.get("tool") or "tool")
                    detail = str(step_summary.get("detail") or "")
                    step_summary["tool"] = tool_name
                    step_summary["label"] = f"{tool_name}: {detail}" if detail else tool_name
                    yield {"kind": "tool", "step": step_summary}
                elif ev_type in {"result", "done", "final"}:
                    final_txt = str(ev.get("result") or ev.get("response") or ev.get("text") or "")
                    raw_usage = ev.get("usage")
                    usage = normalize_usage(raw_usage) if isinstance(raw_usage, Mapping) else {}
                    yield {
                        "kind": "result",
                        "conversation_id": str(ev.get("conversation_id") or ""),
                        "response": final_txt,
                        "usage": usage,
                        "error": "",
                    }
                elif ev_type == "error":
                    yield {
                        "kind": "error",
                        "error": str(ev.get("message") or ev.get("error") or "Agent error"),
                    }

            await stderr_task
            rc = await proc.wait()
            yield {
                "kind": "process_exit",
                "returncode": rc,
                "stderr": "".join(stderr_chunks).strip(),
            }
        finally:
            if not stderr_task.done():
                stderr_task.cancel()

    async def _stream_gemini_api_backend(
        self,
        *,
        prompt: str,
        system_prompt: str,
        model: str,
        cancel_event: threading.Event,
    ) -> AsyncIterator[dict[str, Any]]:
        api_key = self.gemini_api_key or os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            yield {"kind": "error", "error": "GEMINI_API_KEY is not configured on the server."}
            return

        resolved_model = (model or DEFAULT_GEMINI_MODEL).strip()
        # Strip agy synthetic effort suffixes when hitting direct Gemini REST API.
        api_model = resolved_model
        for tier in _HELIUM_TIERS:
            if api_model == f"gemini-helium-{tier}":
                api_model = "gemini-helium"
                break

        url = f"{GEMINI_API_BASE}/{api_model}:streamGenerateContent"
        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        }
        if system_prompt.strip():
            payload["systemInstruction"] = {"parts": [{"text": system_prompt.strip()}]}

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        def _worker() -> None:
            usage: dict[str, int] = {}
            try:
                loop.call_soon_threadsafe(
                    queue.put_nowait,
                    {"kind": "init", "conversation_id": "", "model": resolved_model},
                )
                with requests.post(
                    url,
                    params={"alt": "sse"},
                    headers=headers,
                    json=payload,
                    stream=True,
                    timeout=self.gemini_api_timeout,
                ) as resp:
                    if not resp.ok:
                        detail = ""
                        try:
                            detail = str((resp.json().get("error") or {}).get("message") or "").strip()
                        except ValueError:
                            detail = (resp.text or "").strip()[:240]
                        loop.call_soon_threadsafe(
                            queue.put_nowait,
                            {
                                "kind": "error",
                                "error": detail or f"Gemini API returned HTTP {resp.status_code}.",
                            },
                        )
                        return

                    for raw_line in resp.iter_lines(decode_unicode=True):
                        if cancel_event.is_set():
                            break
                        if not raw_line:
                            continue
                        line = raw_line.strip()
                        if line.startswith("data:"):
                            line = line[5:].strip()
                        if not line or line == "[DONE]":
                            continue
                        try:
                            chunk_obj = json.loads(line)
                        except ValueError:
                            continue
                        if not isinstance(chunk_obj, dict):
                            continue

                        if isinstance(chunk_obj.get("usageMetadata"), Mapping):
                            usage = _normalize_gemini_usage(chunk_obj["usageMetadata"])

                        candidates = chunk_obj.get("candidates") or []
                        if not candidates or not isinstance(candidates[0], Mapping):
                            continue
                        parts = ((candidates[0].get("content") or {}).get("parts") or [])
                        for part in parts:
                            if not isinstance(part, Mapping) or part.get("thought"):
                                continue
                            txt = part.get("text")
                            if isinstance(txt, str) and txt:
                                loop.call_soon_threadsafe(
                                    queue.put_nowait,
                                    {"kind": "text", "text": txt},
                                )

                if usage:
                    loop.call_soon_threadsafe(
                        queue.put_nowait,
                        {"kind": "result", "conversation_id": "", "response": "", "usage": usage, "error": ""},
                    )
            except requests.RequestException as exc:
                loop.call_soon_threadsafe(
                    queue.put_nowait,
                    {"kind": "error", "error": f"Could not reach Gemini API: {exc}"},
                )
            except Exception as exc:
                loop.call_soon_threadsafe(
                    queue.put_nowait,
                    {"kind": "error", "error": str(exc)},
                )
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item

    async def stream_turn(
        self,
        *,
        prompt: str,
        scope_id: str,
        user_id: str = "user",
        user_role: str = "member",
        workspace_dir: Path | str | None = None,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
        turn_id: str = "",
        timeout_str: str | None = None,
        memory: str | None = None,
        cpus: str | None = None,
        isolate_gemini_dir: Path | str | None = None,
        extra_mounts: Sequence[str | tuple[Path | str, str] | tuple[Path | str, str, str]] = (),
        bridges_status: Mapping[str, Any] | None = None,
        capabilities: Mapping[str, Any] | Sequence[str] | None = None,
        system_prompt: str = "",
        backend: Literal["docker", "gemini_api"] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute one agent turn and yield canonical SSE event dicts."""
        if scope_id in self._active_runs:
            msg = "Another advisor turn is already running."
            yield {
                "type": "error",
                "error": msg,
                "message": msg,
                "model": model,
                "duration_seconds": 0.0,
                "elapsed_ms": 0,
            }
            return

        effective_backend = backend or self.backend
        turn_started = time.monotonic()
        cancel_event = threading.Event()
        slug = _safe_path_component(turn_id or scope_id, "turn")[:16]
        container_name = (
            f"app-run-{self.app_key or 'toolbox'}-{slug}-{int(time.time() * 1000) % 100000}"
            if effective_backend == "docker"
            else ""
        )
        self._active_runs[scope_id] = {
            "container": container_name,
            "cancelled": False,
            "cancel_event": cancel_event,
        }

        env_file_path: Path | None = None
        fb_mod = self._get_feedback_module()
        feedback_dir: Path | None = None
        feedback_ingested = False
        resolved_model = model or (DEFAULT_GEMINI_MODEL if effective_backend == "gemini_api" else "")
        conv_out = conversation_id
        auth_mode = (
            "api_key" if effective_backend == "gemini_api" else self.auth_mode_for_role(user_role)
        )

        def _ingest_feedback_once() -> int:
            nonlocal feedback_ingested
            if feedback_ingested or fb_mod is None or feedback_dir is None:
                return 0
            feedback_ingested = True
            ingest_fn = getattr(fb_mod, "ingest_turn_feedback", None)
            if not callable(ingest_fn):
                return 0
            return int(
                ingest_fn(
                    feedback_dir,
                    app_key=self.app_key or "app",
                    allowlist_file=self.allowlist_file,
                    outbox_dir=self.feedback_outbox_dir,
                    release=self.sentry_release,
                    model=resolved_model,
                    user_role=user_role,
                    active_tab=active_tab,
                )
                or 0
            )

        try:
            if fb_mod is not None and callable(getattr(fb_mod, "create_turn_feedback_dir", None)):
                feedback_dir = fb_mod.create_turn_feedback_dir()

            effective_prompt = self.build_effective_prompt(
                prompt,
                is_followup=bool(conversation_id),
                fb_mod=fb_mod,
            )

            ws_path: Path | None = None
            if workspace_dir is not None:
                ws_path = self.prepare_workspace(
                    workspace_dir,
                    user_role=user_role,
                    active_tab=active_tab,
                    bridges_status=bridges_status,
                    capabilities=capabilities,
                )

            yield {
                "type": "status",
                "status": "starting",
                "model": resolved_model,
                "conversation_id": conv_out,
                "auth_mode": auth_mode,
            }

            if effective_backend == "docker":
                if ws_path is None:
                    raise RuntimeError("workspace_dir is required for Docker sandbox runs.")
                cmd, env_file_path, auth_mode = self.build_docker_cmd(
                    container_name=container_name,
                    user_id=user_id,
                    user_role=user_role,
                    scope_id=scope_id,
                    workspace_dir=ws_path,
                    prompt=effective_prompt,
                    conversation_id=conversation_id,
                    model=model,
                    effort=effort,
                    timeout_str=timeout_str,
                    memory=memory,
                    cpus=cpus,
                    isolate_gemini_dir=isolate_gemini_dir,
                    feedback_dir=feedback_dir,
                    extra_mounts=extra_mounts,
                )
                raw_stream = self._stream_docker_backend(cmd=cmd)
            else:
                raw_stream = self._stream_gemini_api_backend(
                    prompt=effective_prompt,
                    system_prompt=system_prompt,
                    model=resolved_model,
                    cancel_event=cancel_event,
                )

            sanitizer = (
                StreamingProposalSanitizer(self.proposal_fence_tag) if self.proposal_fence_tag else None
            )
            raw_parts: list[str] = []
            final_response = ""
            steps_by_idx: dict[int, dict[str, Any]] = {}
            started_tools: set[int] = set()
            ended_tools: set[int] = set()
            usage_out: dict[str, int] = {}
            result_error = ""
            returncode: int | None = 0
            stderr_text = ""

            async for raw_ev in raw_stream:
                kind = raw_ev.get("kind")
                if kind == "init":
                    if raw_ev.get("conversation_id"):
                        conv_out = str(raw_ev["conversation_id"])
                    if raw_ev.get("model"):
                        resolved_model = str(raw_ev["model"])
                    yield {
                        "type": "status",
                        "status": "running",
                        "model": resolved_model,
                        "conversation_id": conv_out,
                        "auth_mode": auth_mode,
                    }
                elif kind == "text":
                    chunk = str(raw_ev.get("text") or "")
                    if not chunk:
                        continue
                    raw_parts.append(chunk)
                    if sanitizer is not None:
                        clean_chunk, building = sanitizer.feed_chunk(chunk)
                        if clean_chunk:
                            yield {"type": "text_delta", "text": clean_chunk}
                        if building is not None:
                            yield {
                                "type": "proposal_building",
                                "building": bool(building.get("building")),
                                "count": int(building.get("count") or 0),
                                "titles": list(building.get("titles") or []),
                            }
                    else:
                        yield {"type": "text_delta", "text": chunk}
                elif kind == "tool":
                    step = dict(raw_ev.get("step") or {})
                    raw_idx = step.get("index")
                    idx = int(raw_idx) if isinstance(raw_idx, int) else len(steps_by_idx)
                    step["index"] = idx
                    steps_by_idx[idx] = step
                    if idx not in started_tools:
                        started_tools.add(idx)
                        yield {
                            "type": "tool_start",
                            "index": idx,
                            "tool": str(step.get("tool") or "tool"),
                            "detail": str(step.get("detail") or ""),
                            "step": step,
                        }
                    state_upper = str(step.get("state") or "").upper()
                    if state_upper in _TERMINAL_TOOL_STATES and idx not in ended_tools:
                        ended_tools.add(idx)
                        yield {
                            "type": "tool_end",
                            "index": idx,
                            "tool": str(step.get("tool") or "tool"),
                            "detail": str(step.get("detail") or ""),
                            "duration": float(step.get("duration") or 0.0),
                            "has_error": bool(step.get("has_error")),
                            "step": step,
                        }
                elif kind == "result":
                    if raw_ev.get("conversation_id"):
                        conv_out = str(raw_ev["conversation_id"])
                    if raw_ev.get("response"):
                        final_response = str(raw_ev["response"])
                    if raw_ev.get("usage"):
                        usage_out = dict(raw_ev["usage"])
                    if raw_ev.get("error"):
                        result_error = str(raw_ev["error"])
                elif kind == "error":
                    result_error = str(raw_ev.get("error") or "Agent error")
                elif kind == "process_exit":
                    returncode = raw_ev.get("returncode")
                    stderr_text = str(raw_ev.get("stderr") or "")

            if sanitizer is not None:
                rem = sanitizer.flush_chunk()
                if rem:
                    yield {"type": "text_delta", "text": rem}

            elapsed_raw = time.monotonic() - turn_started
            elapsed_s = round(elapsed_raw, 3)
            elapsed_ms = int(round(elapsed_raw * 1000))
            out_text = final_response or "".join(raw_parts)
            ordered_steps = [steps_by_idx[k] for k in sorted(steps_by_idx)]
            was_cancelled = bool((self._active_runs.get(scope_id) or {}).get("cancelled"))

            if was_cancelled or (returncode in {137, 143, -9, -15} and not out_text and not result_error):
                _ingest_feedback_once()
                yield {
                    "type": "status",
                    "status": "cancelled",
                    "cancelled": True,
                    "content": out_text,
                    "model": resolved_model,
                    "conversation_id": conv_out,
                    "auth_mode": auth_mode,
                    "duration_seconds": elapsed_s,
                    "elapsed_ms": elapsed_ms,
                }
                return

            if result_error and not out_text:
                _ingest_feedback_once()
                yield {
                    "type": "error",
                    "error": result_error,
                    "message": result_error,
                    "model": resolved_model,
                    "duration_seconds": elapsed_s,
                    "elapsed_ms": elapsed_ms,
                }
                return

            if returncode not in (0, None) and not out_text:
                _ingest_feedback_once()
                err_msg = stderr_text[-400:] if stderr_text else f"Agent exited with code {returncode}."
                yield {
                    "type": "error",
                    "error": err_msg,
                    "message": err_msg,
                    "model": resolved_model,
                    "duration_seconds": elapsed_s,
                    "elapsed_ms": elapsed_ms,
                }
                return

            if self.proposal_fence_tag:
                clean_text, proposals, malformed = extract_proposals_from_text(
                    out_text,
                    self.proposal_fence_tag,
                    extra_fence_tags=self.extra_fence_tags,
                )
            else:
                clean_text, proposals, malformed = out_text.strip(), [], []

            if proposals or malformed:
                yield {
                    "type": "proposals",
                    "items": proposals,
                    "malformed": malformed,
                    "count": len(proposals),
                }

            fb_count = _ingest_feedback_once()
            yield {
                "type": "done",
                "clean_text": clean_text,
                "content": clean_text,
                "raw_text": out_text,
                "proposals": proposals,
                "malformed_proposals": malformed,
                "conversation_id": conv_out,
                "model": resolved_model,
                "auth_mode": auth_mode,
                "steps": ordered_steps,
                "usage": usage_out,
                "duration_seconds": elapsed_s,
                "elapsed_ms": elapsed_ms,
                "feedback_captured": fb_count,
            }
        except Exception as exc:
            elapsed_raw = time.monotonic() - turn_started
            msg = str(exc)
            yield {
                "type": "error",
                "error": msg,
                "message": msg,
                "model": resolved_model,
                "duration_seconds": round(elapsed_raw, 3),
                "elapsed_ms": int(round(elapsed_raw * 1000)),
            }
        finally:
            self._active_runs.pop(scope_id, None)
            _ingest_feedback_once()
            if env_file_path is not None:
                try:
                    env_file_path.unlink(missing_ok=True)
                except OSError:
                    pass

    async def run_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        """Alias for :meth:`stream_turn` matching legacy ``run_turn`` callers."""
        async for ev in self.stream_turn(**kwargs):
            yield ev

    async def stream_sse(self, **kwargs: Any) -> AsyncIterator[str]:
        """Yield canonical SSE-framed strings suitable for FastAPI ``StreamingResponse``."""
        async for ev in self.stream_turn(**kwargs):
            yield format_sse_event(ev)
