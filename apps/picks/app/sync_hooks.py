"""Optional upgrade-safe external sync hook loader and debounced background push manager.

Drop an optional gitignored hook module at ``data/custom_sync_hook.py`` exporting:
  - ``CONNECTOR_INFO`` (dict with ``name``, optional ``description``)
  - ``push_items(items, *, db_path, user_email) -> list[dict]``
  - ``pull_items(*, db_path, user_email, full=False) -> dict``

Only items with ``status == "consumed"`` (Read/Watched) are queued for push write-back.
"""

from __future__ import annotations

import importlib.util
import logging
import threading
from pathlib import Path
from types import ModuleType
from typing import Any

from toolbox_core.overrides import get_override_errors
from toolbox_core.sample_workspace import is_sample_email

from app.db import PicksDB, utc_now

logger = logging.getLogger("picks.sync")


class ExternalSyncManager:
    """Loads an optional data/custom_sync_hook.py and manages debounced push + on-demand pull."""

    def __init__(
        self,
        data_dir: Path,
        db: PicksDB,
        *,
        debounce_seconds: float = 5.0,
    ) -> None:
        self.data_dir = data_dir
        self.db = db
        self.debounce_seconds = max(0.0, float(debounce_seconds))
        self._lock = threading.Lock()
        self._module: ModuleType | None = None
        self._module_sig: tuple[int, int] | None = None
        self._load_error: str = ""
        self._timers: dict[str, threading.Timer] = {}
        self._active_users: set[str] = set()
        self._progress: dict[str, str] = {}
        self._last_pull_result: dict[str, dict[str, Any]] = {}

    @property
    def hook_path(self) -> Path:
        return self.data_dir / "custom_sync_hook.py"

    def _load_hook(self) -> ModuleType | None:
        path = self.hook_path
        if not path.is_file():
            with self._lock:
                self._module = None
                self._module_sig = None
                self._load_error = ""
            return None
        try:
            st = path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return None
        with self._lock:
            if self._module is not None and self._module_sig == sig:
                return self._module
        try:
            spec = importlib.util.spec_from_file_location("picks_custom_sync_hook", path)
            if spec is None or spec.loader is None:
                with self._lock:
                    self._load_error = "Could not create module spec for custom_sync_hook.py."
                return None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            with self._lock:
                self._module = mod
                self._module_sig = sig
                self._load_error = ""
            return mod
        except Exception as exc:
            logger.warning("Failed loading custom_sync_hook.py: %s", exc)
            with self._lock:
                self._module = None
                self._module_sig = None
                self._load_error = str(exc)[:300]
            return None

    def get_hook_status_entries(self) -> list[dict[str, Any]]:
        """Return admin-visible status/error entries for data/custom_sync_hook.py and other custom_* hooks."""
        hooks: list[dict[str, Any]] = []
        seen: set[str] = set()
        if self.hook_path.is_file():
            seen.add(self.hook_path.name)
            mod = self._load_hook()
            with self._lock:
                load_err = self._load_error
            if mod is None:
                hooks.append(
                    {
                        "filename": self.hook_path.name,
                        "status": "error",
                        "error": load_err or "Failed to load custom_sync_hook.py.",
                    }
                )
            else:
                status = "ok"
                err_msg = ""
                check_fn = getattr(mod, "check_ready", None)
                if callable(check_fn):
                    try:
                        chk = check_fn()
                        if isinstance(chk, dict) and not bool(chk.get("ready", True)):
                            status = "error"
                            err_msg = str(chk.get("detail") or "Connector setup incomplete.")[:300]
                    except Exception as exc:
                        status = "error"
                        err_msg = str(exc)[:300]
                hooks.append(
                    {
                        "filename": self.hook_path.name,
                        "status": status,
                        "error": err_msg,
                    }
                )

        if self.data_dir.is_dir():
            override_errors = get_override_errors(self.data_dir)
            try:
                for path in sorted(self.data_dir.iterdir()):
                    name = path.name
                    if name == "custom_prompt.md" or name in seen or not name.startswith("custom_"):
                        continue
                    seen.add(name)
                    err = override_errors.get(name, "")
                    hooks.append(
                        {
                            "filename": name,
                            "status": "error" if err else "ok",
                            "error": err,
                        }
                    )
            except OSError:
                pass
            for name, err in sorted(override_errors.items()):
                if name == "custom_prompt.md" or name in seen:
                    continue
                hooks.append({"filename": name, "status": "error", "error": err})
        return hooks

    def get_status(self, user_email: str) -> dict[str, Any]:
        if is_sample_email(user_email):
            return {
                "configured": False,
                "ready": False,
                "ready_detail": "External sync is disabled in Sample Workspace.",
                "sample_disabled": True,
                "name": "",
                "writeback_policy": "consumed_only",
                "syncing": False,
                "progress": "",
                "last_pull_result": None,
                "pending_count": 0,
                "error_count": 0,
                "pending_items": [],
                "last_pull_at": "",
                "last_push_at": "",
                "last_error": "",
            }
        mod = self._load_hook()
        meta = self.db.get_sync_meta(user_email)
        pending = self.db.list_pending_sync_items(user_email)
        info = getattr(mod, "CONNECTOR_INFO", {}) if mod is not None else {}
        if not isinstance(info, dict):
            info = {}
        configured = mod is not None
        ready = configured
        ready_detail = ""
        check_fn = getattr(mod, "check_ready", None) if mod is not None else None
        if callable(check_fn):
            try:
                chk = check_fn()
                if isinstance(chk, dict):
                    ready = bool(chk.get("ready", True))
                    ready_detail = str(chk.get("detail") or "")
            except Exception as exc:
                ready = False
                ready_detail = str(exc)

        with self._lock:
            syncing = user_email in self._active_users
            progress = self._progress.get(user_email, "")
            last_pull_result = self._last_pull_result.get(user_email)

        return {
            "configured": configured,
            "ready": ready,
            "ready_detail": ready_detail,
            "name": str(info.get("name") or ("External Connector" if configured else "")),
            "writeback_policy": str(info.get("writeback_policy") or "consumed_only"),
            "syncing": syncing,
            "progress": progress,
            "last_pull_result": last_pull_result,
            "pending_count": sum(1 for p in pending if p["external_sync_status"] == "pending"),
            "error_count": sum(1 for p in pending if p["external_sync_status"] == "error"),
            "pending_items": [
                {
                    "id": p["id"],
                    "title": p["title"],
                    "medium": p["medium"],
                    "rating": p["rating"],
                    "status": p["external_sync_status"],
                    "error": p["external_sync_error"],
                }
                for p in pending[:20]
            ],
            "last_pull_at": meta.get("last_pull_at", ""),
            "last_push_at": meta.get("last_push_at", ""),
            "last_error": meta.get("last_error", ""),
        }

    def schedule_push(self, user_email: str) -> None:
        """Debounce rapid Read/Watched clicks into a single batch push."""
        if is_sample_email(user_email):
            return
        if self._load_hook() is None:
            return
        with self._lock:
            existing = self._timers.pop(user_email, None)
            if existing is not None:
                existing.cancel()
            if self.debounce_seconds <= 0:
                t = threading.Thread(target=self.flush_push, args=(user_email,), daemon=True)
                t.start()
                return
            timer = threading.Timer(self.debounce_seconds, self.flush_push, args=(user_email,))
            timer.daemon = True
            self._timers[user_email] = timer
            timer.start()

    def flush_push(self, user_email: str) -> dict[str, Any]:
        if is_sample_email(user_email):
            return {"ok": False, "error": "External sync is disabled in Sample Workspace."}
        with self._lock:
            existing = self._timers.pop(user_email, None)
            if existing is not None:
                existing.cancel()
            if user_email in self._active_users:
                return {"ok": True, "skipped": True, "reason": "sync_in_progress"}
            self._active_users.add(user_email)

        try:
            mod = self._load_hook()
            if mod is None:
                return {"ok": False, "error": "No external sync hook configured."}
            push_fn = getattr(mod, "push_items", None)
            if not callable(push_fn):
                return {"ok": False, "error": "Sync hook does not define push_items()."}

            pending = self.db.list_pending_sync_items(user_email)
            if not pending:
                return {"ok": True, "pushed": 0, "synced": 0, "errors": 0}

            results = push_fn(pending, db_path=self.db.db_path, user_email=user_email)
            synced_cnt = 0
            err_cnt = 0
            last_err = ""
            if isinstance(results, list):
                for rec in results:
                    if not isinstance(rec, dict):
                        continue
                    item_id = str(rec.get("item_id") or "")
                    st = str(rec.get("status") or "error")
                    if not item_id:
                        continue
                    err_msg = str(rec.get("error") or "")
                    self.db.update_item_sync_state(
                        user_email,
                        item_id,
                        status=st,
                        external_id=str(rec.get("external_id") or ""),
                        external_url=str(rec.get("external_url") or ""),
                        error=err_msg,
                    )
                    if st == "synced":
                        synced_cnt += 1
                    elif st == "error":
                        err_cnt += 1
                        last_err = err_msg or last_err

            self.db.set_sync_meta(user_email, "last_push_at", utc_now())
            self.db.set_sync_meta(user_email, "last_error", last_err)
            return {
                "ok": err_cnt == 0,
                "pushed": len(pending),
                "synced": synced_cnt,
                "errors": err_cnt,
                "last_error": last_err,
            }
        except Exception as exc:
            logger.exception("External push failed for %s", user_email)
            msg = str(exc)[:400]
            self.db.set_sync_meta(user_email, "last_error", msg)
            for item in self.db.list_pending_sync_items(user_email):
                if item["external_sync_status"] == "pending":
                    self.db.update_item_sync_state(
                        user_email,
                        item["id"],
                        status="error",
                        error=msg,
                    )
            return {"ok": False, "error": msg}
        finally:
            with self._lock:
                self._active_users.discard(user_email)

    def _run_pull(self, user_email: str, *, full: bool) -> dict[str, Any]:
        def _set_progress(msg: str) -> None:
            with self._lock:
                self._progress[user_email] = str(msg)[:160]

        try:
            mod = self._load_hook()
            if mod is None:
                return {"ok": False, "error": "No external sync hook configured."}
            pull_fn = getattr(mod, "pull_items", None)
            if not callable(pull_fn):
                return {"ok": False, "error": "Sync hook does not define pull_items()."}
            _set_progress("Starting full backfill..." if full else "Checking updates...")
            try:
                summary = pull_fn(
                    db_path=self.db.db_path,
                    user_email=user_email,
                    full=full,
                    on_progress=_set_progress,
                )
            except TypeError:
                summary = pull_fn(db_path=self.db.db_path, user_email=user_email, full=full)
            out = summary if isinstance(summary, dict) else {"ok": True}
            self.db.set_sync_meta(user_email, "last_pull_at", utc_now())
            if out.get("error"):
                self.db.set_sync_meta(user_email, "last_error", str(out["error"])[:400])
            else:
                self.db.set_sync_meta(user_email, "last_error", "")
            with self._lock:
                self._last_pull_result[user_email] = out
            return out
        except Exception as exc:
            logger.exception("External pull failed for %s", user_email)
            msg = str(exc)[:400]
            self.db.set_sync_meta(user_email, "last_error", msg)
            err = {"ok": False, "error": msg}
            with self._lock:
                self._last_pull_result[user_email] = err
            return err
        finally:
            with self._lock:
                self._active_users.discard(user_email)
                self._progress.pop(user_email, None)

    def pull_now(self, user_email: str, *, full: bool = False, background: bool = False) -> dict[str, Any]:
        if is_sample_email(user_email):
            return {"ok": False, "error": "External sync is disabled in Sample Workspace."}
        with self._lock:
            if user_email in self._active_users:
                return {"ok": True, "started": True, "already_running": True}
            self._active_users.add(user_email)
            self._progress[user_email] = "Starting full backfill..." if full else "Checking updates..."
            self._last_pull_result.pop(user_email, None)
        if background:
            t = threading.Thread(
                target=self._run_pull,
                args=(user_email,),
                kwargs={"full": full},
                daemon=True,
            )
            t.start()
            return {"ok": True, "started": True, "background": True}
        return self._run_pull(user_email, full=full)
