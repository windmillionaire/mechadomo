"""Shared hardened one-shot Docker `agy` structured-JSON helper."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from toolbox_core.egress_proxy import SandboxEgressProxy, proxy_environment
from toolbox_core.sandbox import (
    build_docker_sandbox_args,
    normalize_usage,
    prepare_isolated_oauth_dir,
    resolve_egress_mode,
)

logger = logging.getLogger("toolbox_core.agy_json")

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def strip_json_fences(raw: str) -> str:
    return _JSON_FENCE_RE.sub("", (raw or "").strip()).strip()


def extract_json_dict(raw: str) -> dict[str, Any] | None:
    cleaned = strip_json_fences(raw)
    if not cleaned:
        return None
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    first = cleaned.find("{")
    last = cleaned.rfind("}")
    if 0 <= first < last:
        try:
            parsed = json.loads(cleaned[first : last + 1])
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return None


def to_json_schema(obj: Any) -> Any:
    """Convert Gemini OpenAPI-style uppercase types into standard JSON Schema lowercase types."""
    if isinstance(obj, dict):
        return {
            k: (v.lower() if k == "type" and isinstance(v, str) else to_json_schema(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [to_json_schema(item) for item in obj]
    return obj


def resolve_agy_model(base_model: str, *, tier: str = "medium") -> str:
    clean = (base_model or "gemini-helium").strip()
    if clean.endswith(("-low", "-medium", "-high", "-xhigh")):
        return clean
    return f"{clean}-{tier.lower()}"


def has_admin_oauth_creds(admin_gemini_dir: Path | str) -> bool:
    src = Path(admin_gemini_dir).expanduser()
    return (
        (src / "oauth_creds.json").is_file()
        or (src / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
        or (src / "antigravity-cli" / "antigravity-oauth-token-unified-session").is_file()
    )


def _safe_uid(user_id: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in (user_id or "_admin"))[:80]
    return cleaned or "_admin"


def _force_remove_container(container_name: str) -> None:
    try:
        subprocess.run(
            ["docker", "rm", "-f", container_name],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (subprocess.SubprocessError, OSError):
        pass


def _run_sandbox(cmd: list[str], timeout: int, proxy_env: Path | None) -> subprocess.CompletedProcess[str]:
    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)

    if proxy_env is None:
        return run()

    async def run_with_proxy() -> subprocess.CompletedProcess[str]:
        async with SandboxEgressProxy.for_sandbox() as proxy:
            # The private file is outside the mounts and keeps per-call credentials out of argv.
            with proxy_env.open("x", encoding="utf-8") as handle:
                proxy_env.chmod(0o600)
                for key, value in proxy_environment(proxy.proxy_url).items():
                    handle.write(f"{key}={value}\n")
            # Keep the loop free to serve CONNECT requests while Docker runs.
            return await asyncio.to_thread(run)

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(run_with_proxy())
    # Also support synchronous callers on an event-loop thread.
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, run_with_proxy()).result()


def call_agy_json(
    *,
    app_key: str,
    users_dir: Path | str,
    admin_gemini_dir: Path | str,
    admin_auth_mode: str,
    agent_image: str,
    sandbox_network: str,
    user_id: str,
    model: str,
    system_instruction: str,
    user_prompt: str,
    response_schema: dict[str, Any],
    tier: str = "medium",
    timeout: int = 150,
    egress_mode: str | None = None,
) -> tuple[dict[str, Any] | None, dict[str, int], str]:
    """Run a hardened sandboxed one-shot Docker ``agy`` call for structured JSON.

    Always sanitizes ``user_id``, generates collision-free container names, kills/removes
    containers on timeout or failure before removing temporary mounts, and returns
    ``(parsed_dict | None, normalized_usage, resolved_model)``.
    """
    agy_model = resolve_agy_model(model, tier=tier)
    if (admin_auth_mode or "").strip().lower() == "api_key" or not has_admin_oauth_creds(admin_gemini_dir):
        return None, {}, agy_model

    schema_json = json.dumps(to_json_schema(response_schema), separators=(",", ":"))
    full_prompt = (
        f"{system_instruction.strip()}\n\n"
        f"{user_prompt.strip()}\n\n"
        "IMPORTANT: Do NOT call any tools, do NOT read or write files, and do NOT browse the web. "
        "Respond immediately with ONLY a single raw JSON object (no markdown fences, no commentary) "
        f"conforming strictly to this JSON schema:\n{schema_json}"
    )

    safe_app = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in (app_key or "app").lower())[:24] or "app"
    state_parent = Path(users_dir).expanduser() / _safe_uid(user_id) / "gemini-state"
    state_parent.mkdir(parents=True, exist_ok=True)
    tmp_root = Path(tempfile.mkdtemp(prefix="agy-json-", dir=str(state_parent)))
    container_name = f"app-run-{safe_app}-json-{secrets.token_hex(6)}"
    timed_out_or_failed = False

    try:
        oauth_dir = tmp_root / "oauth"
        ws_dir = tmp_root / "ws"
        ws_dir.mkdir(parents=True, exist_ok=True)
        prepare_isolated_oauth_dir(admin_gemini_dir, oauth_dir)

        agy_settings = json.dumps({"showThinking": False, "disableSlashCommands": True})
        egress_mode = resolve_egress_mode(egress_mode)
        proxy_env = tmp_root / "proxy.env" if egress_mode == "restricted" else None
        cmd = build_docker_sandbox_args(
            container_name=container_name,
            image=agent_image,
            network=sandbox_network,
            memory="2g",
            cpus="1.5",
            pids_limit=256,
            mounts=[
                (ws_dir, "/workspace"),
                (oauth_dir, "/home/student/.gemini"),
            ],
            egress_mode=egress_mode,
            env_file=proxy_env,
        )
        cmd.extend(
            [
                "agy",
                "-p",
                full_prompt,
                "--model",
                agy_model,
                "--output-format",
                "stream-json",
                "--json-schema",
                schema_json,
                "--dangerously-skip-permissions",
                "--disable-slash-commands",
                "--print-timeout",
                "3m",
                "--settings",
                agy_settings,
            ]
        )

        res = _run_sandbox(cmd, timeout, proxy_env)
        timed_out_or_failed = res.returncode != 0
        accumulated: list[str] = []
        final_response = ""
        usage_out: dict[str, int] = {}
        resolved_model = agy_model
        for raw_line in (res.stdout or "").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            kind = str(ev.get("event") or "").lower()
            if kind == "init":
                init_model = (ev.get("init") or {}).get("model")
                if init_model:
                    resolved_model = str(init_model)
            elif kind == "step_update":
                su = ev.get("step_update") or {}
                if str(su.get("step_type") or "").lower() == "agent_response" and su.get("text_delta"):
                    accumulated.append(str(su["text_delta"]))
            elif kind == "error":
                timed_out_or_failed = True
            elif kind == "result":
                payload = ev.get("result") or {}
                if payload.get("status") == "ERROR" or payload.get("error"):
                    timed_out_or_failed = True
                if isinstance(payload.get("response"), str) and payload["response"]:
                    final_response = payload["response"]
                raw_usage = payload.get("usage")
                if isinstance(raw_usage, dict):
                    norm = normalize_usage(raw_usage)
                    norm["total_tokens"] = int(
                        raw_usage.get("total_tokens")
                        or (norm["input_tokens"] + norm["output_tokens"])
                    )
                    usage_out = norm

        if timed_out_or_failed:
            logger.warning("agy structured JSON call (%s) failed (rc=%s)", safe_app, res.returncode)
            return None, usage_out, resolved_model
        text = final_response or "".join(accumulated)
        parsed = extract_json_dict(text)
        if parsed is not None:
            return parsed, usage_out, resolved_model
        logger.warning(
            "agy structured JSON call (%s) returned unparseable output (rc=%s, model=%s): %s",
            safe_app,
            res.returncode,
            resolved_model,
            (res.stderr or text or "")[:240],
        )
        return None, usage_out, resolved_model
    except subprocess.TimeoutExpired:
        timed_out_or_failed = True
        logger.warning("agy structured JSON call (%s) timed out after %ss on %s", safe_app, timeout, agy_model)
        return None, {}, agy_model
    except (subprocess.SubprocessError, OSError) as exc:
        timed_out_or_failed = True
        logger.warning("agy structured JSON call (%s) failed on %s: %s", safe_app, agy_model, exc)
        return None, {}, agy_model
    finally:
        if timed_out_or_failed:
            _force_remove_container(container_name)
        shutil.rmtree(tmp_root, ignore_errors=True)


__all__ = [
    "call_agy_json",
    "extract_json_dict",
    "has_admin_oauth_creds",
    "resolve_agy_model",
    "strip_json_fences",
    "to_json_schema",
]
