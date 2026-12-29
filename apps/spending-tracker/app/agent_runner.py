"""Spending Tracker AI runner built on toolbox_core.agent_runner.ToolboxAgentRunner."""

from __future__ import annotations

import asyncio
import json
import shutil
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from app.config import Settings
from app.prompts import build_categorize_chunk_prompt, extract_categorize_json
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.bridges import BridgeHub
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.sandbox import normalize_usage, summarize_tool_step


class SpendingAgentRunner(ToolboxAgentRunner):
    """Spending Tracker advisor runner + parallel merchant categorization swarm."""

    def __init__(
        self,
        settings: Settings,
        *,
        proposal_registry: ProposalRegistry | None = None,
        bridge_hub: BridgeHub | None = None,
    ) -> None:
        super().__init__(
            app_key="spending",
            settings=settings,
            proposal_registry=proposal_registry,
            bridge_hub=bridge_hub,
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            inject_proposal_instructions=False,
            write_manifest=True,
            proposal_fence_tag="spending-proposal",
            default_timeout="8m",
            default_memory="2g",
            default_cpus="1.5",
            capabilities=(
                "advisor_chat",
                "proposals_with_undo",
                "csv_import",
                "receipt_autofill",
                "categorize_swarm",
                "portfolio_bridge",
                "offline_queue",
            ),
        )
        self._active_swarms: dict[str, set[str]] = {}

    async def cancel_swarm(self, user_id: str) -> int:
        names = list(self._active_swarms.get(user_id) or [])
        if not names:
            return 0
        for name in names:
            proc = await asyncio.create_subprocess_exec(
                "docker",
                "kill",
                name,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
        return len(names)

    def _build_docker_cmd(
        self,
        *,
        container_name: str,
        user_id: str,
        user_role: str,
        workspace_dir: Path,
        prompt: str,
        model: str,
        effort: str,
        conversation_id: str = "",
        timeout_str: str = "8m",
        memory: str = "2g",
        cpus: str = "1.5",
        isolate_gemini_dir: Path | None = None,
        feedback_dir: Path | None = None,
    ) -> tuple[list[str], Path | None, str]:
        """Backwards-compatible wrapper delegating to ``ToolboxAgentRunner.build_docker_cmd``."""
        return self.build_docker_cmd(
            container_name=container_name,
            user_id=user_id,
            user_role=user_role,
            scope_id=f"advisor:{user_id}",
            workspace_dir=workspace_dir,
            prompt=prompt,
            conversation_id=conversation_id,
            model=model,
            effort=effort,
            timeout_str=timeout_str,
            memory=memory,
            cpus=cpus,
            isolate_gemini_dir=isolate_gemini_dir,
            feedback_dir=feedback_dir,
        )

    async def run_categorize_swarm(
        self,
        *,
        job_id: str,
        user_id: str,
        user_role: str,
        merchant_groups: list[dict[str, Any]],
        categories: list[dict[str, Any]],
    ) -> AsyncIterator[dict[str, Any]]:
        """Fan out parallel web-enabled containers across chunks of unrecognized merchants."""
        if user_id in self._active_swarms and self._active_swarms[user_id]:
            yield {
                "type": "error",
                "error": "An AI categorization swarm is already running for your workspace.",
            }
            return

        chunk_size = self.settings.categorize_chunk_size
        max_workers = self.settings.categorize_max_workers
        model = self.settings.categorize_model or "gemini-helium-low"

        chunks = [
            merchant_groups[i : i + chunk_size]
            for i in range(0, len(merchant_groups), chunk_size)
        ]
        total_chunks = len(chunks)
        if total_chunks == 0:
            yield {
                "type": "done",
                "suggestions": [],
                "usage": {},
                "duration_seconds": 0.0,
                "model": model,
                "auth_mode": self.auth_mode_for_role(user_role),
            }
            return

        started = time.monotonic()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        sem = asyncio.Semaphore(max_workers)
        self._active_swarms[user_id] = set()
        job_root = self.settings.user_jobs_dir(user_id) / job_id
        job_root.mkdir(parents=True, exist_ok=True)

        all_suggestions: list[dict[str, Any]] = []
        agg_usage = {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0}
        errors: list[str] = []
        auth_mode_used = self.auth_mode_for_role(user_role)

        async def _run_chunk(idx: int, chunk: list[dict[str, Any]]) -> None:
            nonlocal auth_mode_used
            async with sem:
                container_name = f"app-run-spending-cat-{job_id}-{idx}"
                ws = job_root / f"chunk-{idx}" / "workspace"
                iso_gemini = job_root / f"chunk-{idx}" / "gemini"
                env_file_path: Path | None = None
                self._active_swarms.setdefault(user_id, set()).add(container_name)
                await queue.put(
                    {
                        "type": "chunk_start",
                        "chunk_index": idx,
                        "total_chunks": total_chunks,
                        "merchant_count": len(chunk),
                    }
                )
                try:
                    prompt = build_categorize_chunk_prompt(merchants=chunk, categories=categories)
                    cmd, env_file_path, auth_mode_used = self._build_docker_cmd(
                        container_name=container_name,
                        user_id=user_id,
                        user_role=user_role,
                        workspace_dir=ws,
                        prompt=prompt,
                        model=model,
                        effort="low",
                        timeout_str="4m",
                        memory="1g",
                        cpus="1.0",
                        isolate_gemini_dir=iso_gemini,
                    )
                    proc = await asyncio.create_subprocess_exec(
                        *cmd,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        limit=4 * 1024 * 1024,
                    )
                    assert proc.stdout is not None
                    assert proc.stderr is not None

                    stderr_chunks: list[str] = []

                    async def _drain_stderr() -> None:
                        assert proc.stderr is not None
                        while True:
                            b = await proc.stderr.read(4096)
                            if not b:
                                break
                            stderr_chunks.append(b.decode("utf-8", errors="replace"))

                    stderr_task = asyncio.create_task(_drain_stderr())

                    accumulated = ""
                    final_text = ""
                    web_lookups = 0
                    seen_tool_idx: set[int] = set()

                    while True:
                        raw_line = await proc.stdout.readline()
                        if not raw_line:
                            break
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except json.JSONDecodeError:
                            continue

                        kind = ev.get("event")
                        if kind == "step_update":
                            su = ev.get("step_update") or {}
                            step_type = su.get("step_type")
                            if step_type == "agent_response" and su.get("text_delta"):
                                accumulated += str(su["text_delta"])
                            elif step_type == "tool":
                                s = summarize_tool_step(su)
                                sidx = int(s.get("index") or 0)
                                if sidx not in seen_tool_idx and (
                                    "search" in s["tool"].lower() or "web" in s["tool"].lower()
                                ):
                                    seen_tool_idx.add(sidx)
                                    web_lookups += 1
                                    await queue.put(
                                        {
                                            "type": "chunk_step",
                                            "chunk_index": idx,
                                            "tool": s["tool"],
                                            "detail": s["detail"],
                                        }
                                    )
                        elif kind == "result":
                            res = ev.get("result") or {}
                            if isinstance(res.get("response"), str) and res["response"]:
                                final_text = res["response"]
                            u = normalize_usage(res.get("usage"))
                            agg_usage["input_tokens"] += u["input_tokens"]
                            agg_usage["output_tokens"] += u["output_tokens"]
                            agg_usage["cached_tokens"] += u["cached_tokens"]

                    await stderr_task
                    rc = await proc.wait()
                    parsed = extract_categorize_json(final_text or accumulated)
                    if rc != 0 and not parsed:
                        err_msg = "".join(stderr_chunks).strip()[-240:] or f"exit {rc}"
                        errors.append(f"Worker {idx + 1}: {err_msg}")
                        await queue.put({"type": "chunk_error", "chunk_index": idx, "error": err_msg})
                    else:
                        all_suggestions.extend(parsed)
                        await queue.put(
                            {
                                "type": "chunk_done",
                                "chunk_index": idx,
                                "total_chunks": total_chunks,
                                "classified_count": len(parsed),
                                "web_lookups": web_lookups,
                            }
                        )
                except Exception as exc:
                    errors.append(f"Worker {idx + 1}: {exc}")
                    await queue.put({"type": "chunk_error", "chunk_index": idx, "error": str(exc)})
                finally:
                    self._active_swarms.get(user_id, set()).discard(container_name)
                    if env_file_path is not None:
                        try:
                            env_file_path.unlink(missing_ok=True)
                        except OSError:
                            pass

        async def _driver() -> None:
            try:
                await asyncio.gather(*(_run_chunk(i, c) for i, c in enumerate(chunks)))
            finally:
                await queue.put(None)

        yield {
            "type": "swarm_start",
            "job_id": job_id,
            "model": model,
            "total_merchants": len(merchant_groups),
            "total_chunks": total_chunks,
            "max_workers": min(max_workers, total_chunks),
        }

        driver_task = asyncio.create_task(_driver())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item
            await driver_task
        finally:
            self._active_swarms.pop(user_id, None)
            try:
                shutil.rmtree(job_root, ignore_errors=True)
            except OSError:
                pass

        elapsed = round(time.monotonic() - started, 2)
        yield {
            "type": "done",
            "suggestions": all_suggestions,
            "errors": errors,
            "usage": agg_usage,
            "model": model,
            "auth_mode": auth_mode_used,
            "duration_seconds": elapsed,
        }


# Backwards-compatible alias for existing callers & unit tests
DockerAgyRunner = SpendingAgentRunner
