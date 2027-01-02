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
import contextlib
import contextvars
import errno
import inspect
import json
import logging
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Callable, Coroutine, Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx

from toolbox_core.bridges import BridgeHub, write_workspace_manifest
from toolbox_core.egress_proxy import (
    DEFAULT_RESTRICTED_NETWORK,
    SandboxEgressProxy,
    proxy_environment,
    resolve_egress_allow_hosts,
)
from toolbox_core.gemini_extract import DEFAULT_GEMINI_MODEL, GEMINI_API_BASE
from toolbox_core.memory import MemoryBridgeClient, build_memory_proposal_instructions
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalRegistry, extract_proposals_from_text
from toolbox_core.sandbox import (
    StreamingProposalSanitizer,
    build_docker_sandbox_args,
    load_suite_feedback,
    normalize_usage,
    prepare_isolated_oauth_dir,
    resolve_egress_mode,
    summarize_tool_step,
)

logger = logging.getLogger("toolbox_core.agent_runner")

_SUPPRESS_FEEDBACK: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "toolbox_suppress_feedback",
    default=False,
)


@contextlib.contextmanager
def suppress_feedback_scope(enabled: bool = True) -> Generator[None, None, None]:
    """Temporarily suppress agent feedback outbox capture in the current async/thread context."""
    token = _SUPPRESS_FEEDBACK.set(bool(enabled))
    try:
        yield
    finally:
        _SUPPRESS_FEEDBACK.reset(token)


_TURN_USER_EMAIL: contextvars.ContextVar[str] = contextvars.ContextVar(
    "toolbox_turn_user_email",
    default="",
)


@contextlib.contextmanager
def turn_user_email_scope(email: str) -> Generator[None, None, None]:
    """Temporarily bind the active user's email for Memory deck injection without altering stream_turn's signature."""
    token = _TURN_USER_EMAIL.set((email or "").strip().lower())
    try:
        yield
    finally:
        _TURN_USER_EMAIL.reset(token)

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

_MODEL_TIERS = ("low", "medium", "high", "xhigh")
_HELIUM_TIERS = _MODEL_TIERS
_TIERED_BASE_MODELS = ("gemini-helium", "gemini-4-neon")
_TERMINAL_TOOL_STATES = frozenset({"DONE", "COMPLETED", "ERROR", "FAILED", "CANCELLED"})
_PERSISTENT_POISON_CONFIGS = (
    "settings.json",
    "config/mcp_config.json",
    "config/config.json",
)
_CONVERSATION_NOT_FOUND_RE = re.compile(
    r'conversation\s+(?:["\']?[\w-]+["\']?\s+)?not\s+found',
    re.IGNORECASE,
)


def is_conversation_not_found_error(text: str) -> bool:
    """Return True when ``agy`` reports that a ``--conversation`` ID does not exist."""
    return bool(text and _CONVERSATION_NOT_FOUND_RE.search(text))


def format_recovery_transcript(
    turns: Sequence[Mapping[str, Any]],
    *,
    max_turns: int = 8,
    max_chars_per_side: int = 1200,
    max_total_chars: int = 8000,
) -> str:
    """Format recent SQLite turns or messages into a compact session-recovery preamble.

    Supports both ``{"user_prompt", "response_md"}`` turn dicts (Study Studio,
    Travel Planner) and ``{"role", "content"}`` message dicts (Advisor drawers).
    """

    def _clip(raw: Any, limit: int) -> str:
        text = str(raw or "").strip()
        if len(text) <= limit:
            return text
        return text[: max(1, limit - 1)].rstrip() + "…"

    entries: list[str] = []
    for item in turns:
        if not isinstance(item, Mapping):
            continue
        if "role" in item and ("content" in item or "text" in item):
            role = str(item.get("role") or "").strip().lower()
            content = _clip(item.get("content") or item.get("text") or "", max_chars_per_side)
            if not content or role not in {"user", "assistant"}:
                continue
            if role == "assistant" and is_conversation_not_found_error(content):
                continue
            label = "User" if role == "user" else "Assistant"
            entries.append(f"{label}: {content}")
        elif "user_prompt" in item or "response_md" in item:
            if str(item.get("status") or "").upper() == "ERROR" and not str(item.get("response_md") or "").strip():
                continue
            user_txt = _clip(item.get("user_prompt") or "", max_chars_per_side)
            asst_txt = _clip(item.get("response_md") or "", max_chars_per_side)
            if asst_txt and is_conversation_not_found_error(asst_txt):
                asst_txt = ""
            if user_txt:
                entries.append(f"User: {user_txt}")
            if asst_txt:
                entries.append(f"Assistant: {asst_txt}")

    if not entries:
        return ""

    # Keep the most recent entries up to max_turns pairs (2 * max_turns entries) and max_total_chars.
    recent = entries[-(max(1, max_turns) * 2) :]
    selected_rev: list[str] = []
    total = 0
    for block in reversed(recent):
        if selected_rev and total + len(block) + 2 > max_total_chars:
            break
        selected_rev.append(block)
        total += len(block) + 2
    if not selected_rev:
        return ""
    body = "\n\n".join(reversed(selected_rev))
    return (
        "[Session Recovery Note: The previous CLI conversation session could not be resumed "
        "(e.g., after OAuth directory isolation, auth-mode switch, or backup restore), so a fresh "
        "session was started in the same workspace. Workspace files and artifacts are intact. "
        "Recent conversation history for continuity:]\n\n"
        f"{body}\n\n"
        "[End of recent conversation history — continue seamlessly from the user's new request below.]"
    )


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
    custom_models: dict[str, dict[str, str]] = {}
    for base in _TIERED_BASE_MODELS:
        for tier in _MODEL_TIERS:
            key = f"{base}-{tier}"
            custom_models[key] = {
                "modelName": f"gemini-api://{base}",
                "label": key,
            }
    return {
        "modelProvider": "gemini",
        "showThinking": True,
        "disableSlashCommands": True,
        "customModelsConfig": {
            "customModels": custom_models,
        },
    }


def _strip_model_tier(model_name: str) -> tuple[str, str]:
    """Split a synthetic ``<base>-<tier>`` model ID into ``(api_model, thinking_level)``."""
    clean = (model_name or DEFAULT_GEMINI_MODEL).strip()
    for base in _TIERED_BASE_MODELS:
        for tier in _MODEL_TIERS:
            if clean == f"{base}-{tier}":
                level = "HIGH" if tier == "xhigh" else tier.upper()
                return base, level
    return clean, ""


def _scrub_container_config_files(gemini_dir: Path) -> None:
    """Remove container-mutable config/MCP files before API-key runs to prevent cross-turn poisoning."""
    for rel in _PERSISTENT_POISON_CONFIGS:
        target = gemini_dir / rel
        try:
            if target.is_symlink() or target.is_file():
                target.unlink(missing_ok=True)
        except OSError:
            pass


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


def _parse_egress_hosts(raw: Any) -> list[str]:
    if not raw:
        return []
    items: Iterable[Any] = raw.split(",") if isinstance(raw, str) else raw
    out: list[str] = []
    for entry in items:
        clean = str(entry).strip().lower().rstrip(".")
        if clean and clean not in out:
            out.append(clean)
    return out


def _is_restricted_network_bind_error(exc: BaseException) -> bool:
    if not isinstance(exc, OSError):
        return False
    err_no = getattr(exc, "errno", None)
    if err_no == errno.EADDRINUSE:
        return False
    if err_no in {errno.EADDRNOTAVAIL, errno.ENETUNREACH, errno.EHOSTUNREACH}:
        return True
    msg = str(exc).lower()
    if "address already in use" in msg:
        return False
    return any(
        marker in msg
        for marker in (
            "cannot assign requested address",
            "can't assign requested address",
            "eaddrnotavail",
            f"[errno {errno.EADDRNOTAVAIL}]",
            "network is unreachable",
        )
    )


def _is_missing_restricted_network_stderr(stderr_text: str, network_name: str) -> bool:
    low = (stderr_text or "").lower()
    net = (network_name or DEFAULT_RESTRICTED_NETWORK).strip().lower()
    if not low or net not in low:
        return False
    return ("not found" in low) or ("no such network" in low)


async def _kill_container_async(container_name: str, *, timeout: float = 5.0) -> None:
    """Force-remove a Docker container asynchronously without blocking the event loop."""
    if not container_name:
        return
    try:
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "rm",
            "-f",
            str(container_name),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=timeout)
    except TimeoutError:
        kill = getattr(proc, "kill", None)
        if callable(kill):
            try:
                kill()
            except ProcessLookupError:
                pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except Exception:
            pass


async def _run_cleanup_shielded(coro: Coroutine[Any, Any, Any]) -> None:
    """Run an async cleanup coroutine to completion even under repeated cancellation."""
    task = asyncio.ensure_future(coro)
    pending_cancel = False
    while True:
        try:
            await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            pending_cancel = True
        except Exception:
            break
    if pending_cancel:
        raise asyncio.CancelledError


async def _to_thread_wait_on_cancel(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run ``func`` in a worker thread and wait for the OS thread to exit before propagating cancellation.

    Cancelling ``asyncio.to_thread(...)`` directly cancels the wrapper future immediately while
    the OS thread is still running, allowing ``finally`` cleanup (e.g. ``shutil.rmtree`` or env
    file unlinking) to race with in-flight filesystem writes.
    """
    loop = asyncio.get_running_loop()
    done_evt = asyncio.Event()
    result_box: list[Any] = []
    exc_box: list[BaseException] = []

    def _runner() -> None:
        try:
            result_box.append(func(*args, **kwargs))
        except BaseException as exc:  # noqa: BLE001
            exc_box.append(exc)
        finally:
            if not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(done_evt.set)
                except RuntimeError:
                    pass

    thread_task = asyncio.create_task(asyncio.to_thread(_runner))
    try:
        await asyncio.shield(thread_task)
    except asyncio.CancelledError:
        async def _wait_os_thread() -> None:
            await done_evt.wait()
            await asyncio.gather(thread_task, return_exceptions=True)

        await _run_cleanup_shielded(_wait_os_thread())
        raise
    if exc_box:
        raise exc_box[0]
    return result_box[0]


@dataclass
class SwarmItemSpec:
    """Per-worker container specification returned by ``run_managed_swarm`` builders."""

    container_name: str
    workspace_dir: Path
    prompt: str
    user_id: str
    user_role: str
    scope_id: str
    model: str = ""
    effort: str = "low"
    timeout_str: str | None = None
    memory: str | None = None
    cpus: str | None = None
    isolate_gemini_dir: Path | None = None
    extra_mounts: Sequence[str | tuple[Path | str, str] | tuple[Path | str, str, str]] = ()
    start_event: dict[str, Any] | None = None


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
        sandbox_egress: str = "",
        restricted_network: str = "",
        extra_egress_hosts: Iterable[str] | None = None,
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
        self._env_prefix = str(getattr(settings, "env_prefix", "") or "").strip().upper()
        prefix_for_env = (
            self._env_prefix
            or (self.app_key.upper().replace("-", "_") if self.app_key else "")
        )
        explicit_egress = (
            (sandbox_egress or "").strip()
            or str(getattr(settings, "sandbox_egress", "") or "").strip()
            or None
        )
        self.sandbox_egress = resolve_egress_mode(
            explicit_egress,
            app_key=self.app_key,
            env_prefix=self._env_prefix,
        )
        per_app_restricted_net = (
            os.environ.get(f"{prefix_for_env}_SANDBOX_RESTRICTED_NETWORK", "").strip()
            if prefix_for_env
            else ""
        )
        self.restricted_network = (
            (restricted_network or "").strip()
            or str(getattr(settings, "restricted_network", "") or "").strip()
            or per_app_restricted_net
            or os.environ.get("TOOLBOX_SANDBOX_RESTRICTED_NETWORK", "").strip()
            or DEFAULT_RESTRICTED_NETWORK
        )
        combined_extra_hosts: list[str] = []
        for host in (
            *_parse_egress_hosts(getattr(settings, "egress_allow_hosts", ())),
            *_parse_egress_hosts(
                os.environ.get(f"{prefix_for_env}_EGRESS_ALLOW_HOSTS", "")
                if prefix_for_env
                else ""
            ),
            *_parse_egress_hosts(extra_egress_hosts),
        ):
            if host not in combined_extra_hosts:
                combined_extra_hosts.append(host)
        self._extra_egress_hosts: tuple[str, ...] = tuple(combined_extra_hosts)
        self.egress_allow_hosts: frozenset[str] = resolve_egress_allow_hosts(
            self._extra_egress_hosts
        )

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
        self._active_swarms: dict[str, set[str]] = {}
        self._swarm_cancel_events: dict[str, asyncio.Event] = {}

    def is_running(self, scope_id: str) -> bool:
        return scope_id in self._active_runs

    async def cancel(self, scope_id: str) -> bool:
        info = self._active_runs.get(scope_id)
        if not info:
            return False
        info["cancelled"] = True
        cancel_event = info.get("cancel_event")
        if isinstance(cancel_event, (asyncio.Event, threading.Event)):
            cancel_event.set()
        container_name = str(info.get("container") or "")
        if container_name:
            killed = info.get("killed")
            if isinstance(killed, set):
                killed.add(container_name)
            await _kill_container_async(container_name)
        return True

    async def cancel_swarm(self, swarm_key: str) -> int:
        cancel_ev = self._swarm_cancel_events.get(swarm_key)
        if cancel_ev is not None:
            cancel_ev.set()
        names = list(self._active_swarms.get(swarm_key) or [])
        if not names:
            return 0
        await asyncio.gather(*(_kill_container_async(name) for name in names), return_exceptions=True)
        return len(names)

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
        user_suite_notes: str = "",
        memory_decks: Sequence[str] = (),
    ) -> str:
        """Assemble the effective turn prompt with proposal schema, Memory tool, ``custom_prompt.md``, suite notes, and feedback hook."""
        effective = prompt or ""

        if self.inject_proposal_instructions and self.proposal_registry is not None:
            schema_block = self.proposal_registry.render_prompt_instructions(self.proposal_fence_tag)
            if schema_block.strip() and schema_block.strip() not in effective:
                effective = f"{effective.rstrip()}\n\n{schema_block.strip()}"

        if (
            self.app_key != "memory"
            and self.proposal_fence_tag
            and bool(getattr(self.settings, "memory_configured", False))
            and '"save_memory_card"' not in effective
        ):
            mem_block = build_memory_proposal_instructions(
                self.proposal_fence_tag,
                existing_decks=memory_decks,
            )
            if mem_block.strip():
                effective = f"{effective.rstrip()}\n\n{mem_block.strip()}"

        if self.inject_custom_prompt and self.data_dir is not None:
            custom_text = load_custom_prompt(self.data_dir)
            if custom_text and custom_text not in effective:
                effective = f"{effective.rstrip()}\n\n## App Custom Instructions\n\n{custom_text}"

        clean_suite_notes = (user_suite_notes or "").strip()
        if clean_suite_notes and clean_suite_notes not in effective:
            effective = (
                f"{effective.rstrip()}\n\n## Personal Suite Instructions\n\n{clean_suite_notes}"
            )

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
        memory_decks: Sequence[str] = (),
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
        extra_manifest: dict[str, Any] | None = (
            {"memory_decks": list(memory_decks)[:20]} if memory_decks else None
        )

        write_workspace_manifest(
            ws_path,
            app_key=self.app_key or "app",
            capabilities=caps_arg,
            bridges=bridges_arg,
            proposal_actions=proposal_actions,
            active_tab=active_tab,
            user_role=user_role,
            active_overrides=overrides,
            extra=extra_manifest,
        )
        return ws_path

    def _format_restricted_network_error(self, *, detail: str = "") -> str:
        base = (
            f"Restricted sandbox network '{self.restricted_network}' is not active. "
            "Run: sudo ./host/setup-firewall.sh "
            "(or set TOOLBOX_SANDBOX_EGRESS=open temporarily)."
        )
        clean_detail = (detail or "").strip()
        if clean_detail:
            return f"{base} ({clean_detail})"
        return base

    async def _start_egress_proxy(self) -> tuple[SandboxEgressProxy, str]:
        allowed_hosts = resolve_egress_allow_hosts(self._extra_egress_hosts)
        proxy = SandboxEgressProxy.for_sandbox(allowed_hosts=allowed_hosts)
        try:
            proxy_url = await proxy.start()
        except OSError as exc:
            with contextlib.suppress(Exception):
                await proxy.close()
            if _is_restricted_network_bind_error(exc):
                raise RuntimeError(self._format_restricted_network_error(detail=str(exc))) from exc
            raise
        return proxy, proxy_url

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
        egress_mode: str | None = None,
        proxy_url: str | None = None,
        read_only: bool | None = None,
    ) -> tuple[list[str], Path | None, str]:
        """Build hardened Docker sandbox + ``agy`` CLI invocation args."""
        use_admin_oauth = self.auth_mode_for_role(user_role) == "subscription"
        env_file_path: Path | None = None
        safe_uid = _safe_path_component(user_id, "user")
        safe_scope = _safe_path_component(scope_id, "default")
        base_users_dir = self.users_dir or (workspace_dir.parent / ".toolbox-users")
        eff_egress = (
            resolve_egress_mode(egress_mode, app_key=self.app_key, env_prefix=self._env_prefix)
            if egress_mode is not None
            else self.sandbox_egress
        )
        env_lines: list[str] = []

        if use_admin_oauth:
            src_gemini_dir = self.admin_gemini_dir or (Path.home() / ".gemini")
            src_gemini_dir.mkdir(parents=True, exist_ok=True)
            gemini_dir = (
                Path(isolate_gemini_dir).expanduser()
                if isolate_gemini_dir is not None
                else (base_users_dir / safe_uid / "gemini-state" / "admin-oauth" / safe_scope)
            )
            prepare_isolated_oauth_dir(
                src_gemini_dir,
                gemini_dir,
                conversation_id=conversation_id,
            )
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
            _scrub_container_config_files(gemini_dir)
            agy_settings = _build_api_agy_settings()
            env_lines.append(f"GEMINI_API_KEY={api_key}")

        if eff_egress == "restricted" and proxy_url:
            env_lines.extend(f"{key}={value}" for key, value in proxy_environment(proxy_url).items())

        if env_lines:
            prefix = f"{self.app_key or 'toolbox'}-env-"
            fd, tmp_name = tempfile.mkstemp(prefix=prefix, suffix=".env")
            env_file_path = Path(tmp_name)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write("\n".join(env_lines) + "\n")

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
            egress_mode=eff_egress,
            restricted_network=self.restricted_network,
            read_only=read_only,
            app_key=self.app_key,
            env_prefix=self._env_prefix,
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
        is_api_tiered = (not use_admin_oauth) and any(
            model.startswith(f"{base}-") for base in _TIERED_BASE_MODELS
        )
        has_tier_suffix = model.endswith(tuple(f"-{t}" for t in _MODEL_TIERS))
        if is_api_tiered and has_tier_suffix:
            cmd.extend(["--effort", model.rsplit("-", 1)[-1]])
        elif effort and not has_tier_suffix:
            cmd.extend(["--effort", effort])

        return cmd, env_file_path, ("subscription" if use_admin_oauth else "api_key")

    def _invoke_docker_backend(
        self,
        *,
        cmd: list[str],
        container_name: str = "",
        killed_containers: set[str] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        backend_fn = self._stream_docker_backend
        kwargs: dict[str, Any] = {"cmd": cmd}
        try:
            sig = inspect.signature(backend_fn)
            has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
            if has_var_kw or "container_name" in sig.parameters:
                kwargs["container_name"] = container_name
            if has_var_kw or "_killed_containers" in sig.parameters:
                kwargs["_killed_containers"] = killed_containers
        except (TypeError, ValueError):
            pass
        return backend_fn(**kwargs)

    async def _stream_docker_backend(
        self,
        *,
        cmd: list[str],
        container_name: str = "",
        _killed_containers: set[str] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        effective_container = container_name
        if not effective_container and "--name" in cmd:
            idx = cmd.index("--name")
            if idx + 1 < len(cmd):
                effective_container = str(cmd[idx + 1])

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
        exited = False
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
                    detail = str(ev.get("detail") or step_summary.get("detail") or "")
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
                        "error": str(ev.get("error") or ("Agent returned an error." if ev.get("status") == "ERROR" else "")),
                    }
                elif kind == "error" or ev_type == "error":
                    yield {
                        "kind": "error",
                        "error": str(ev.get("message") or ev.get("error") or "Agent error"),
                    }

            await stderr_task
            rc = await proc.wait()
            exited = True
            yield {
                "kind": "process_exit",
                "returncode": rc,
                "stderr": "".join(stderr_chunks).strip(),
            }
        finally:
            async def _cleanup_proc() -> None:
                if not exited:
                    if effective_container and (
                        _killed_containers is None or effective_container not in _killed_containers
                    ):
                        if _killed_containers is not None:
                            _killed_containers.add(effective_container)
                        await _kill_container_async(effective_container)
                    if proc.returncode is None:
                        terminate = getattr(proc, "terminate", None)
                        if callable(terminate):
                            try:
                                terminate()
                            except ProcessLookupError:
                                pass
                        try:
                            await asyncio.wait_for(proc.wait(), timeout=2.0)
                        except TimeoutError:
                            kill = getattr(proc, "kill", None)
                            if callable(kill):
                                try:
                                    kill()
                                except ProcessLookupError:
                                    pass
                            try:
                                await asyncio.wait_for(proc.wait(), timeout=2.0)
                            except Exception:
                                pass
                        except Exception:
                            pass
                if not stderr_task.done():
                    stderr_task.cancel()
                await asyncio.gather(stderr_task, return_exceptions=True)

            await _run_cleanup_shielded(_cleanup_proc())

    async def _stream_gemini_api_backend(
        self,
        *,
        prompt: str,
        system_prompt: str,
        model: str,
        cancel_event: asyncio.Event | threading.Event,
    ) -> AsyncIterator[dict[str, Any]]:
        api_key = self.gemini_api_key or os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            yield {"kind": "error", "error": "GEMINI_API_KEY is not configured on the server."}
            return

        resolved_model = (model or DEFAULT_GEMINI_MODEL).strip()
        api_model, thinking_level = _strip_model_tier(resolved_model)

        url = f"{GEMINI_API_BASE}/{api_model}:streamGenerateContent"
        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        }
        if thinking_level:
            payload["generationConfig"] = {"thinkingConfig": {"thinkingLevel": thinking_level}}
        if system_prompt.strip():
            payload["systemInstruction"] = {"parts": [{"text": system_prompt.strip()}]}

        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def _stream_worker() -> None:
            usage: dict[str, int] = {}
            try:
                await queue.put({"kind": "init", "conversation_id": "", "model": resolved_model})
                timeout = httpx.Timeout(
                    connect=15.0,
                    read=self.gemini_api_timeout,
                    write=30.0,
                    pool=15.0,
                )
                async with httpx.AsyncClient(timeout=timeout) as client:
                    async with client.stream(
                        "POST",
                        url,
                        params={"alt": "sse"},
                        headers=headers,
                        json=payload,
                    ) as resp:
                        if not resp.is_success:
                            raw_err = await resp.aread()
                            detail = ""
                            try:
                                err_obj = json.loads(raw_err.decode("utf-8", errors="replace"))
                                if isinstance(err_obj, Mapping):
                                    err_inner = err_obj.get("error")
                                    if isinstance(err_inner, Mapping):
                                        detail = str(err_inner.get("message") or "").strip()
                            except ValueError:
                                detail = raw_err.decode("utf-8", errors="replace").strip()[:240]
                            await queue.put(
                                {
                                    "kind": "error",
                                    "error": detail or f"Gemini API returned HTTP {resp.status_code}.",
                                }
                            )
                            return

                        complete = False
                        async for raw_line in resp.aiter_lines():
                            if cancel_event.is_set():
                                return
                            if not raw_line:
                                continue
                            line = raw_line.strip()
                            if line.startswith("data:"):
                                line = line[5:].strip()
                            if line == "[DONE]":
                                complete = True
                                break
                            if not line:
                                continue
                            try:
                                chunk_obj = json.loads(line)
                            except ValueError:
                                continue
                            if not isinstance(chunk_obj, dict):
                                continue
                            if error := chunk_obj.get("error"):
                                message = error.get("message") if isinstance(error, Mapping) else error
                                await queue.put(
                                    {"kind": "error", "error": str(message or "Gemini stream failed.")}
                                )
                                return

                            if isinstance(chunk_obj.get("usageMetadata"), Mapping):
                                usage = _normalize_gemini_usage(chunk_obj["usageMetadata"])

                            candidates = chunk_obj.get("candidates") or []
                            if not candidates or not isinstance(candidates[0], Mapping):
                                continue
                            finish = candidates[0].get("finishReason")
                            if finish == "STOP":
                                complete = True
                            elif finish:
                                await queue.put(
                                    {"kind": "error", "error": f"Gemini response interrupted: {finish}."}
                                )
                                return
                            parts = (candidates[0].get("content") or {}).get("parts") or []
                            for part in parts:
                                if not isinstance(part, Mapping) or part.get("thought"):
                                    continue
                                txt = part.get("text")
                                if isinstance(txt, str) and txt:
                                    await queue.put({"kind": "text", "text": txt})

                        # Legacy streams can end with usage metadata alone. A bare
                        # EOF after text deltas gives no indication of completion.
                        if not (complete or usage or cancel_event.is_set()):
                            await queue.put(
                                {"kind": "error", "error": "Gemini stream ended before completion."}
                            )
                            return
                        if usage:
                            await queue.put(
                                {
                                    "kind": "result",
                                    "conversation_id": "",
                                    "response": "",
                                    "usage": usage,
                                    "error": "",
                                }
                            )
            except asyncio.CancelledError:
                raise
            except httpx.HTTPError as exc:
                await queue.put({"kind": "error", "error": f"Could not reach Gemini API: {exc}"})
            except Exception as exc:
                await queue.put({"kind": "error", "error": str(exc)})
            finally:
                await queue.put(None)

        worker_task = asyncio.create_task(_stream_worker())
        cancel_waiter: asyncio.Task[bool] | None = (
            asyncio.create_task(cancel_event.wait())
            if isinstance(cancel_event, asyncio.Event)
            else None
        )
        try:
            while True:
                if cancel_event.is_set():
                    break
                if cancel_waiter is None:
                    item = await queue.get()
                else:
                    get_task = asyncio.create_task(queue.get())
                    done, _pending = await asyncio.wait(
                        {get_task, cancel_waiter},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if cancel_waiter in done:
                        if not get_task.done():
                            get_task.cancel()
                        await asyncio.gather(get_task, return_exceptions=True)
                        break
                    item = get_task.result()
                if item is None:
                    break
                yield item
        finally:
            async def _cleanup_stream() -> None:
                if cancel_waiter is not None and not cancel_waiter.done():
                    cancel_waiter.cancel()
                if not worker_task.done():
                    worker_task.cancel()
                tasks_to_await: list[asyncio.Task[Any]] = [worker_task]
                if cancel_waiter is not None:
                    tasks_to_await.append(cancel_waiter)
                await asyncio.gather(*tasks_to_await, return_exceptions=True)

            await _run_cleanup_shielded(_cleanup_stream())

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
        fallback_prompt: str | Callable[[], str] | None = None,
        user_suite_notes: str = "",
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
        cancel_event = asyncio.Event()
        killed_containers: set[str] = set()
        slug = _safe_path_component(turn_id or scope_id, "turn")[:16]

        def _make_container_name() -> str:
            return (
                f"app-run-{self.app_key or 'toolbox'}-{slug}-{secrets.token_hex(4)}"
                if effective_backend == "docker"
                else ""
            )

        container_name = _make_container_name()
        self._active_runs[scope_id] = {
            "container": container_name,
            "cancelled": False,
            "cancel_event": cancel_event,
            "killed": killed_containers,
        }

        created_env_files: list[Path] = []
        egress_proxy: SandboxEgressProxy | None = None
        turn_completed = False
        fb_mod = None if _SUPPRESS_FEEDBACK.get() else self._get_feedback_module()
        feedback_dir: Path | None = None
        feedback_ingested = False
        resolved_model = model or (DEFAULT_GEMINI_MODEL if effective_backend == "gemini_api" else "")
        conv_out = conversation_id
        conversation_reset = False
        auth_mode = (
            "api_key" if effective_backend == "gemini_api" else self.auth_mode_for_role(user_role)
        )

        def _cleanup_env_files() -> None:
            while created_env_files:
                path = created_env_files.pop()
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass

        def _resolve_fallback_prompt() -> str:
            if callable(fallback_prompt):
                try:
                    resolved = str(fallback_prompt() or "").strip()
                    if resolved:
                        return resolved
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[%s] fallback_prompt builder failed: %s", self.app_key, exc)
            elif isinstance(fallback_prompt, str) and fallback_prompt.strip():
                return fallback_prompt.strip()
            return prompt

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

        async def _ingest_feedback_async() -> int:
            if feedback_ingested or fb_mod is None or feedback_dir is None:
                return 0
            return await asyncio.to_thread(_ingest_feedback_once)

        try:
            if fb_mod is not None and callable(getattr(fb_mod, "create_turn_feedback_dir", None)):
                feedback_dir = await _to_thread_wait_on_cancel(fb_mod.create_turn_feedback_dir)

            memory_decks: list[str] = []
            if (
                self.app_key != "memory"
                and self.proposal_fence_tag
                and bool(getattr(self.settings, "memory_configured", False))
            ):
                deck_email = (_TURN_USER_EMAIL.get() or (user_id if "@" in str(user_id) else "")).strip().lower()
                if deck_email:
                    def _fetch_mem_decks() -> list[str]:
                        try:
                            return MemoryBridgeClient(
                                settings=self.settings,
                                timeout=1.5,
                            ).list_deck_names(deck_email)
                        except Exception:  # noqa: BLE001
                            return []

                    memory_decks = await _to_thread_wait_on_cancel(_fetch_mem_decks)

            ws_path: Path | None = None
            if workspace_dir is not None:
                ws_path = await _to_thread_wait_on_cancel(
                    self.prepare_workspace,
                    workspace_dir,
                    user_role=user_role,
                    active_tab=active_tab,
                    bridges_status=bridges_status,
                    capabilities=capabilities,
                    memory_decks=memory_decks,
                )

            yield {
                "type": "status",
                "status": "starting",
                "model": resolved_model,
                "conversation_id": conv_out,
                "conversation_reset": False,
                "auth_mode": auth_mode,
            }

            proxy_url: str | None = None
            if effective_backend == "docker":
                if ws_path is None:
                    raise RuntimeError("workspace_dir is required for Docker sandbox runs.")
                if self.sandbox_egress == "restricted":
                    egress_proxy, proxy_url = await self._start_egress_proxy()

            raw_parts: list[str] = []
            final_response = ""
            steps_by_idx: dict[int, dict[str, Any]] = {}
            started_tools: set[int] = set()
            ended_tools: set[int] = set()
            usage_out: dict[str, int] = {}
            result_error = ""
            returncode: int | None = 0
            stderr_text = ""
            out_text = ""
            ordered_steps: list[dict[str, Any]] = []
            was_cancelled = False

            max_attempts = 2 if (effective_backend == "docker" and bool(conversation_id)) else 1
            for attempt in range(max_attempts):
                active_conv_id = conversation_id if attempt == 0 else ""
                conversation_reset = attempt > 0
                if attempt == 0:
                    attempt_base_prompt = prompt
                else:
                    conv_out = ""
                    container_name = _make_container_name()
                    if scope_id in self._active_runs:
                        self._active_runs[scope_id]["container"] = container_name
                    attempt_base_prompt = _resolve_fallback_prompt()

                effective_prompt = self.build_effective_prompt(
                    attempt_base_prompt,
                    is_followup=bool(active_conv_id),
                    fb_mod=fb_mod,
                    user_suite_notes=user_suite_notes,
                    memory_decks=memory_decks,
                )

                if effective_backend == "docker":
                    assert ws_path is not None
                    _cleanup_env_files()

                    def _build_turn_cmd(
                        _container_name: str = container_name,
                        _ws_path: Path = ws_path,
                        _effective_prompt: str = effective_prompt,
                        _active_conv_id: str = active_conv_id,
                    ) -> tuple[list[str], Path | None, str]:
                        built_cmd, built_env, built_auth = self.build_docker_cmd(
                            container_name=_container_name,
                            user_id=user_id,
                            user_role=user_role,
                            scope_id=scope_id,
                            workspace_dir=_ws_path,
                            prompt=_effective_prompt,
                            conversation_id=_active_conv_id,
                            model=model,
                            effort=effort,
                            timeout_str=timeout_str,
                            memory=memory,
                            cpus=cpus,
                            isolate_gemini_dir=isolate_gemini_dir,
                            feedback_dir=feedback_dir,
                            extra_mounts=extra_mounts,
                            egress_mode=self.sandbox_egress,
                            proxy_url=proxy_url,
                        )
                        if built_env is not None:
                            created_env_files.append(built_env)
                        return built_cmd, built_env, built_auth

                    cmd, _built_env_path, auth_mode = await _to_thread_wait_on_cancel(_build_turn_cmd)
                    raw_stream = self._invoke_docker_backend(
                        cmd=cmd,
                        container_name=container_name,
                        killed_containers=killed_containers,
                    )
                else:
                    raw_stream = self._stream_gemini_api_backend(
                        prompt=effective_prompt,
                        system_prompt=system_prompt,
                        model=resolved_model,
                        cancel_event=cancel_event,
                    )

                sanitizer = (
                    StreamingProposalSanitizer(
                        self.proposal_fence_tag,
                        extra_fence_tags=self.extra_fence_tags,
                    )
                    if self.proposal_fence_tag
                    else None
                )
                raw_parts = []
                final_response = ""
                steps_by_idx = {}
                started_tools = set()
                ended_tools = set()
                usage_out = {}
                result_error = ""
                returncode = 0
                stderr_text = ""

                try:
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
                                "conversation_reset": conversation_reset,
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
                finally:
                    aclose = getattr(raw_stream, "aclose", None)
                    if callable(aclose):
                        await _run_cleanup_shielded(aclose())

                if sanitizer is not None:
                    rem = sanitizer.flush_chunk()
                    if rem:
                        yield {"type": "text_delta", "text": rem}

                out_text = final_response or "".join(raw_parts)
                ordered_steps = [steps_by_idx[k] for k in sorted(steps_by_idx)]
                was_cancelled = bool((self._active_runs.get(scope_id) or {}).get("cancelled"))

                if (
                    attempt == 0
                    and effective_backend == "docker"
                    and bool(active_conv_id)
                    and not was_cancelled
                    and not out_text
                    and not ordered_steps
                    and (
                        is_conversation_not_found_error(result_error)
                        or is_conversation_not_found_error(stderr_text)
                    )
                ):
                    logger.warning(
                        "[%s] Conversation %s not found; retrying with a fresh session.",
                        self.app_key or "toolbox",
                        active_conv_id,
                    )
                    _cleanup_env_files()
                    continue
                break

            elapsed_raw = time.monotonic() - turn_started
            elapsed_s = round(elapsed_raw, 3)
            elapsed_ms = int(round(elapsed_raw * 1000))

            if was_cancelled or (returncode in {137, 143, -9, -15} and not out_text and not result_error):
                turn_completed = True
                await _ingest_feedback_async()
                yield {
                    "type": "status",
                    "status": "cancelled",
                    "cancelled": True,
                    "content": out_text,
                    "model": resolved_model,
                    "conversation_id": conv_out,
                    "conversation_reset": conversation_reset,
                    "auth_mode": auth_mode,
                    "duration_seconds": elapsed_s,
                    "elapsed_ms": elapsed_ms,
                }
                return

            # Deltas are provisional. A failed turn must not publish actions or a completed answer.
            if result_error or returncode not in (0, None):
                turn_completed = True
                await _ingest_feedback_async()
                if (
                    self.sandbox_egress == "restricted"
                    and returncode not in (0, None)
                    and _is_missing_restricted_network_stderr(stderr_text, self.restricted_network)
                ):
                    err_msg = self._format_restricted_network_error(detail=stderr_text[-240:])
                else:
                    err_msg = result_error or stderr_text[-400:] or f"Agent exited with code {returncode}."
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

            turn_completed = True
            fb_count = await _ingest_feedback_async()
            yield {
                "type": "done",
                "clean_text": clean_text,
                "content": clean_text,
                "raw_text": out_text,
                "proposals": proposals,
                "malformed_proposals": malformed,
                "conversation_id": conv_out,
                "conversation_reset": conversation_reset,
                "model": resolved_model,
                "auth_mode": auth_mode,
                "steps": ordered_steps,
                "usage": usage_out,
                "duration_seconds": elapsed_s,
                "elapsed_ms": elapsed_ms,
                "feedback_captured": fb_count,
            }
        except Exception as exc:
            turn_completed = True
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
            async def _cleanup_turn() -> None:
                self._active_runs.pop(scope_id, None)
                if not turn_completed:
                    cancel_event.set()
                    if container_name and container_name not in killed_containers:
                        killed_containers.add(container_name)
                        await _kill_container_async(container_name)
                if egress_proxy is not None:
                    try:
                        await egress_proxy.close()
                    except Exception:
                        pass
                try:
                    await _ingest_feedback_async()
                except Exception:
                    pass
                _cleanup_env_files()

            await _run_cleanup_shielded(_cleanup_turn())

    async def run_managed_docker_oneshot(
        self,
        *,
        scope_id: str,
        container_name: str,
        user_id: str,
        user_role: str,
        workspace_dir: Path | str,
        prompt: str,
        model: str = "",
        effort: str = "low",
        timeout_str: str | None = None,
        memory: str | None = None,
        cpus: str | None = None,
        isolate_gemini_dir: Path | str | None = None,
        extra_mounts: Sequence[str | tuple[Path | str, str] | tuple[Path | str, str, str]] = (),
        egress_mode: str | None = None,
        wall_timeout: float | None = None,
        cleanup_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        """Run a managed one-shot Docker container with proxy lifecycle, container kill & safe dir purge."""
        if scope_id in self._active_runs:
            raise RuntimeError("An identical job is already running.")

        ws_path = Path(workspace_dir).expanduser()
        cleanup_path = Path(cleanup_dir).expanduser() if cleanup_dir is not None else None
        eff_egress = (
            resolve_egress_mode(egress_mode, app_key=self.app_key, env_prefix=self._env_prefix)
            if egress_mode is not None
            else self.sandbox_egress
        )

        killed_containers: set[str] = set()
        created_env_files: list[Path] = []
        egress_proxy: SandboxEgressProxy | None = None
        proxy_url: str | None = None
        started_container = False
        exited = False
        timed_out = False
        accumulated = ""
        final_text = ""
        usage: dict[str, int] = {}
        rc: int | None = 0
        stderr_text = ""
        result_error = ""
        resolved_model = model
        auth_mode = self.auth_mode_for_role(user_role)
        steps: list[dict[str, Any]] = []

        self._active_runs[scope_id] = {
            "container": container_name,
            "cancelled": False,
            "killed": killed_containers,
        }

        try:
            if eff_egress == "restricted":
                egress_proxy, proxy_url = await self._start_egress_proxy()

            def _build_oneshot_cmd() -> tuple[list[str], Path | None, str]:
                built_cmd, built_env, built_auth = self.build_docker_cmd(
                    container_name=container_name,
                    user_id=user_id,
                    user_role=user_role,
                    scope_id=scope_id,
                    workspace_dir=ws_path,
                    prompt=prompt,
                    model=model,
                    effort=effort,
                    timeout_str=timeout_str,
                    memory=memory,
                    cpus=cpus,
                    isolate_gemini_dir=isolate_gemini_dir,
                    extra_mounts=extra_mounts,
                    egress_mode=eff_egress,
                    proxy_url=proxy_url,
                )
                if built_env is not None:
                    created_env_files.append(built_env)
                return built_cmd, built_env, built_auth

            cmd, _built_env_path, auth_mode = await _to_thread_wait_on_cancel(_build_oneshot_cmd)

            started_container = True
            raw_stream = self._invoke_docker_backend(
                cmd=cmd,
                container_name=container_name,
                killed_containers=killed_containers,
            )

            async def _consume() -> None:
                nonlocal accumulated, final_text, usage, rc, stderr_text, result_error, resolved_model, exited
                try:
                    async for ev in raw_stream:
                        kind = ev.get("kind")
                        if kind == "init":
                            if ev.get("model"):
                                resolved_model = str(ev["model"])
                        elif kind == "text":
                            accumulated += str(ev.get("text") or "")
                        elif kind == "tool":
                            steps.append(dict(ev.get("step") or {}))
                        elif kind == "result":
                            if ev.get("response"):
                                final_text = str(ev["response"])
                            if ev.get("usage"):
                                usage = dict(ev["usage"])
                            if ev.get("error"):
                                result_error = str(ev["error"])
                        elif kind == "error":
                            result_error = str(ev.get("error") or "Agent error")
                        elif kind == "process_exit":
                            rc = ev.get("returncode")
                            stderr_text = str(ev.get("stderr") or "")
                            exited = True
                finally:
                    aclose = getattr(raw_stream, "aclose", None)
                    if callable(aclose):
                        await _run_cleanup_shielded(aclose())

            if wall_timeout is not None and wall_timeout > 0:
                try:
                    await asyncio.wait_for(_consume(), timeout=wall_timeout)
                except TimeoutError:
                    timed_out = True
                    result_error = f"Job timed out after {wall_timeout:.0f}s."
            else:
                await _consume()

            if (
                eff_egress == "restricted"
                and rc not in (0, None)
                and _is_missing_restricted_network_stderr(stderr_text, self.restricted_network)
            ):
                result_error = self._format_restricted_network_error(detail=stderr_text[-240:])

            was_cancelled = bool((self._active_runs.get(scope_id) or {}).get("cancelled"))
            return {
                "text": final_text or accumulated,
                "final_text": final_text,
                "accumulated": accumulated,
                "usage": usage,
                "returncode": rc,
                "stderr": stderr_text,
                "error": result_error,
                "cancelled": was_cancelled,
                "timed_out": timed_out,
                "model": resolved_model,
                "auth_mode": auth_mode,
                "steps": steps,
            }
        finally:
            async def _cleanup_oneshot() -> None:
                if started_container and not exited and container_name and container_name not in killed_containers:
                    killed_containers.add(container_name)
                    await _kill_container_async(container_name)
                self._active_runs.pop(scope_id, None)
                if egress_proxy is not None:
                    try:
                        await egress_proxy.close()
                    except Exception:
                        pass
                while created_env_files:
                    env_path = created_env_files.pop()
                    try:
                        env_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                if cleanup_path is not None:
                    await asyncio.to_thread(shutil.rmtree, cleanup_path, True)

            await _run_cleanup_shielded(_cleanup_oneshot())

    async def run_managed_swarm(
        self,
        *,
        swarm_key: str,
        items: Sequence[Any],
        max_workers: int,
        build_item_spec: Callable[[int, Any], SwarmItemSpec],
        job_root: Path | str | None = None,
        start_event: dict[str, Any] | None = None,
        on_item_event: Callable[[int, Any, dict[str, Any]], dict[str, Any] | None] | None = None,
        on_item_done: Callable[[int, Any, dict[str, Any]], dict[str, Any] | None] | None = None,
        on_item_error: Callable[[int, Any, Exception], dict[str, Any] | None] | None = None,
        on_swarm_done: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
        already_running_error: str = "A swarm job is already running for your workspace.",
        egress_mode: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Fan out bounded Docker workers with one shared egress proxy and strict teardown order."""
        if swarm_key in self._active_swarms:
            yield {"type": "error", "error": already_running_error}
            return

        eff_egress = (
            resolve_egress_mode(egress_mode, app_key=self.app_key, env_prefix=self._env_prefix)
            if egress_mode is not None
            else self.sandbox_egress
        )
        job_root_path = Path(job_root).expanduser() if job_root is not None else None
        started = time.monotonic()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        sem = asyncio.Semaphore(max(1, int(max_workers)))
        cancel_event = asyncio.Event()

        self._active_swarms[swarm_key] = set()
        self._swarm_cancel_events[swarm_key] = cancel_event

        egress_proxy: SandboxEgressProxy | None = None
        proxy_url: str | None = None
        driver_task: asyncio.Task[None] | None = None
        worker_tasks: list[asyncio.Task[None]] = []
        killed_containers: set[str] = set()
        agg_usage = {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0}
        auth_mode_used = ""
        completed_normally = False

        try:
            if job_root_path is not None:
                await _to_thread_wait_on_cancel(job_root_path.mkdir, parents=True, exist_ok=True)

            if eff_egress == "restricted":
                egress_proxy, proxy_url = await self._start_egress_proxy()

            async def _run_item(idx: int, item: Any) -> None:
                nonlocal auth_mode_used
                async with sem:
                    if cancel_event.is_set():
                        return
                    spec = build_item_spec(idx, item)
                    container_name = spec.container_name
                    item_env_files: list[Path] = []
                    started_container = False
                    exited = False
                    try:
                        if spec.start_event is not None:
                            await queue.put(spec.start_event)

                        def _build_item_cmd() -> tuple[list[str], Path | None, str]:
                            built_cmd, built_env, built_auth = self.build_docker_cmd(
                                container_name=container_name,
                                user_id=spec.user_id,
                                user_role=spec.user_role,
                                scope_id=spec.scope_id,
                                workspace_dir=spec.workspace_dir,
                                prompt=spec.prompt,
                                model=spec.model,
                                effort=spec.effort,
                                timeout_str=spec.timeout_str,
                                memory=spec.memory,
                                cpus=spec.cpus,
                                isolate_gemini_dir=spec.isolate_gemini_dir,
                                extra_mounts=spec.extra_mounts,
                                egress_mode=eff_egress,
                                proxy_url=proxy_url,
                            )
                            if built_env is not None:
                                item_env_files.append(built_env)
                            return built_cmd, built_env, built_auth

                        cmd, _built_env_path, auth_mode_used = await _to_thread_wait_on_cancel(_build_item_cmd)
                        if cancel_event.is_set():
                            return

                        self._active_swarms.setdefault(swarm_key, set()).add(container_name)
                        started_container = True
                        raw_stream = self._invoke_docker_backend(
                            cmd=cmd,
                            container_name=container_name,
                            killed_containers=killed_containers,
                        )
                        accumulated = ""
                        final_text = ""
                        item_usage: dict[str, int] = {}
                        rc: int | None = 0
                        stderr_text = ""
                        result_error = ""
                        try:
                            async for raw_ev in raw_stream:
                                kind = raw_ev.get("kind")
                                if kind == "text":
                                    accumulated += str(raw_ev.get("text") or "")
                                elif kind == "result":
                                    if raw_ev.get("response"):
                                        final_text = str(raw_ev["response"])
                                    if raw_ev.get("usage"):
                                        u = normalize_usage(raw_ev["usage"])
                                        item_usage = u
                                        agg_usage["input_tokens"] += u["input_tokens"]
                                        agg_usage["output_tokens"] += u["output_tokens"]
                                        agg_usage["cached_tokens"] += u["cached_tokens"]
                                    if raw_ev.get("error"):
                                        result_error = str(raw_ev["error"])
                                elif kind == "error":
                                    result_error = str(raw_ev.get("error") or "Agent error")
                                elif kind == "process_exit":
                                    rc = raw_ev.get("returncode")
                                    stderr_text = str(raw_ev.get("stderr") or "")
                                    exited = True

                                if on_item_event is not None:
                                    mapped = on_item_event(idx, item, raw_ev)
                                    if mapped is not None:
                                        await queue.put(mapped)
                        finally:
                            aclose = getattr(raw_stream, "aclose", None)
                            if callable(aclose):
                                await _run_cleanup_shielded(aclose())

                        if (
                            eff_egress == "restricted"
                            and rc not in (0, None)
                            and _is_missing_restricted_network_stderr(stderr_text, self.restricted_network)
                        ):
                            result_error = self._format_restricted_network_error(detail=stderr_text[-240:])

                        item_result = {
                            "text": final_text or accumulated,
                            "final_text": final_text,
                            "accumulated": accumulated,
                            "usage": item_usage,
                            "returncode": rc,
                            "stderr": stderr_text,
                            "error": result_error,
                            "auth_mode": auth_mode_used,
                        }
                        if on_item_done is not None:
                            done_ev = on_item_done(idx, item, item_result)
                            if done_ev is not None:
                                await queue.put(done_ev)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        if on_item_error is not None:
                            err_ev = on_item_error(idx, item, exc)
                            if err_ev is not None:
                                await queue.put(err_ev)
                        else:
                            await queue.put({"type": "chunk_error", "chunk_index": idx, "error": str(exc)})
                    finally:
                        async def _cleanup_worker() -> None:
                            if (
                                started_container
                                and not exited
                                and container_name
                                and container_name not in killed_containers
                            ):
                                killed_containers.add(container_name)
                                await _kill_container_async(container_name)
                            self._active_swarms.get(swarm_key, set()).discard(container_name)
                            while item_env_files:
                                env_path = item_env_files.pop()
                                try:
                                    env_path.unlink(missing_ok=True)
                                except OSError:
                                    pass

                        await _run_cleanup_shielded(_cleanup_worker())

            async def _driver() -> None:
                nonlocal worker_tasks
                worker_tasks = [asyncio.create_task(_run_item(i, it)) for i, it in enumerate(items)]
                try:
                    await asyncio.gather(*worker_tasks)
                except asyncio.CancelledError:
                    for wt in worker_tasks:
                        if not wt.done():
                            wt.cancel()
                    await asyncio.gather(*worker_tasks, return_exceptions=True)
                    raise
                finally:
                    await queue.put(None)

            if start_event is not None:
                yield start_event

            driver_task = asyncio.create_task(_driver())
            while True:
                item_ev = await queue.get()
                if item_ev is None:
                    break
                yield item_ev
            await driver_task
            completed_normally = True
        except Exception as exc:
            yield {"type": "error", "error": str(exc)}
        finally:
            async def _cleanup_swarm() -> None:
                cancel_event.set()
                if driver_task is not None and not driver_task.done():
                    driver_task.cancel()
                for wt in worker_tasks:
                    if not wt.done():
                        wt.cancel()

                remaining = [
                    name
                    for name in list(self._active_swarms.get(swarm_key) or ())
                    if name not in killed_containers
                ]
                for name in remaining:
                    killed_containers.add(name)
                if remaining:
                    await asyncio.gather(
                        *(_kill_container_async(name) for name in remaining),
                        return_exceptions=True,
                    )

                if driver_task is not None:
                    await asyncio.gather(driver_task, return_exceptions=True)
                if worker_tasks:
                    await asyncio.gather(*worker_tasks, return_exceptions=True)

                self._active_swarms.pop(swarm_key, None)
                self._swarm_cancel_events.pop(swarm_key, None)

                if egress_proxy is not None:
                    try:
                        await egress_proxy.close()
                    except Exception:
                        pass

                if job_root_path is not None:
                    await asyncio.to_thread(shutil.rmtree, job_root_path, True)

            await _run_cleanup_shielded(_cleanup_swarm())

        if completed_normally and on_swarm_done is not None:
            elapsed = round(time.monotonic() - started, 2)
            done_ev = on_swarm_done(
                {
                    "usage": agg_usage,
                    "auth_mode": auth_mode_used,
                    "duration_seconds": elapsed,
                }
            )
            if done_ev is not None:
                yield done_ev

    async def run_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        """Alias for :meth:`stream_turn` matching legacy ``run_turn`` callers."""
        stream = self.stream_turn(**kwargs)
        try:
            async for ev in stream:
                yield ev
        finally:
            aclose = getattr(stream, "aclose", None)
            if callable(aclose):
                await _run_cleanup_shielded(aclose())

    async def stream_sse(self, **kwargs: Any) -> AsyncIterator[str]:
        """Yield canonical SSE-framed strings suitable for FastAPI ``StreamingResponse``."""
        stream = self.stream_turn(**kwargs)
        try:
            async for ev in stream:
                yield format_sse_event(ev)
        finally:
            aclose = getattr(stream, "aclose", None)
            if callable(aclose):
                await _run_cleanup_shielded(aclose())
