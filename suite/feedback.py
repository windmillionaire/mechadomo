"""Shared feedback capture, PII scrubbing, outbox spooling, local store, and CLI query helpers.

Standard-library only so both the root `toolbox` CLI and every isolated app `.venv`
under `apps/*` can import/load this module without extra dependencies.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import stat
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger("toolbox.feedback")

APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
EVENT_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{4,80}$")
ATTACHMENT_ID_RE = re.compile(r"^att_[a-f0-9]{16}$")
ALLOWED_ATTACHMENT_TYPES: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")
VALID_CATEGORIES = frozenset(
    {
        "missing_tool",
        "ux_friction",
        "bug_or_parser",
        "feature_idea",
        "prompt_or_context",
    }
)
VALID_SEVERITIES = frozenset({"low", "medium", "high"})
VALID_TRIGGERS = frozenset({"agent_observation", "user_request", "manual"})
USER_INITIATED_TRIGGERS = frozenset({"user_request", "manual"})
VALID_STATUSES = frozenset({"new", "triaged", "planned", "done", "wontfix"})
OPEN_STATUSES = frozenset({"new", "triaged", "planned"})
MERGEABLE_STATUSES = frozenset({"new", "triaged", "planned"})
_SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2}
MAX_LOCAL_ITEMS = 1000
MAX_SEEN_IDS_PER_ITEM = 50
INTERNAL_ADMIN_NOTES_MAX_LEN = 1000

_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_EIN_RE = re.compile(r"\b\d{2}-\d{7}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_LONG_DIGITS_RE = re.compile(r"\b(?:\d[ -]?){9,19}\d\b")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_feedback_prompt_section(app_key: str) -> str:
    """Return the calibrated feedback-tool instructions appended to an app's agent prompt."""
    clean_key = (app_key or "app").strip().lower()
    return f"""
## Suite Feedback Tool (`toolbox-feedback`)
You have an optional CLI tool `toolbox-feedback` for logging high-signal improvement feedback to the developer's central inbox for `{clean_key}`.
- **When to call it (be selective — skip on routine turns):**
  1. **Agent observation (`--trigger agent_observation`):** You genuinely lack a tool, proposal type, data field, or cross-app bridge needed to help the user well; a parser/calculation/export appears broken; or you spot a concrete high-value workflow improvement.
  2. **On behalf of the user (`--trigger user_request`):** The user explicitly wishes the app could do something, reports friction, or asks to log a feature/bug idea (e.g., "I wish I could…"). Include `--user-context` explaining what the user was trying to accomplish.
- **Usage:**
  `toolbox-feedback --category <missing_tool|ux_friction|bug_or_parser|feature_idea|prompt_or_context> --severity <low|medium|high> --trigger <agent_observation|user_request> --title "Short title" --detail "Structural description of the gap or snag" --user-context "What the user was doing (optional)" --suggestion "Concrete tool, proposal, or UI fix (optional)"`
- **Strict rules:**
  - **Zero PII / private data:** Describe issues structurally. NEVER include dollar balances, account numbers, SSNs, emails, personal names, merchant specifics, or private health/tax facts.
  - **Low noise:** At most one call per distinct issue; never log generic platitudes.
  - **Quiet by default:** Do not mention logging internal feedback in your reply unless the user specifically asked you to log feedback/a feature request (then briefly confirm it was noted).
"""


def append_feedback_instructions(
    prompt: str,
    *,
    app_key: str,
    is_followup: bool = False,
) -> str:
    """Append suite feedback CLI instructions (full on turn 1, brief reminder on follow-ups)."""
    if is_followup:
        return (
            prompt
            + "\n\n(Note: `toolbox-feedback` CLI is available if you hit a concrete app capability gap "
            "or the user asks to log feedback — never include PII.)"
        )
    return prompt + "\n" + build_feedback_prompt_section(app_key)


def scrub_feedback_text(raw: Any, *, max_len: int) -> str:
    text = str(raw or "")
    text = _CTRL_RE.sub("", text).strip()
    if not text:
        return ""
    text = _SSN_RE.sub("[REDACTED-SSN]", text)
    text = _EIN_RE.sub("[REDACTED-EIN]", text)
    text = _EMAIL_RE.sub("[REDACTED-EMAIL]", text)
    text = _LONG_DIGITS_RE.sub("[REDACTED-NUM]", text)
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def compute_feedback_fingerprint(app_key: str, category: str, title: str) -> str:
    norm_title = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
    digest = hashlib.sha256(f"{app_key}|{category}|{norm_title}".encode()).hexdigest()
    return digest[:16]


def _load_answers_quiet(root_dir: Path | None) -> dict[str, Any]:
    if root_dir is None:
        return {}
    ans_path = Path(root_dir).expanduser().resolve() / ".setup" / "answers.json"
    if not ans_path.is_file():
        return {}
    try:
        data = json.loads(ans_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_env_key_quiet(env_path: Path, target_key: str) -> str:
    """Read a single non-secret key (e.g. ALLOWLIST_FILE) from an .env file without loading secrets."""
    if not env_path.is_file():
        return ""
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            k, v = line.split("=", 1)
            if k.strip() != target_key:
                continue
            val = v.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
                val = val[1:-1]
            return val.strip()
    except OSError:
        return ""
    return ""


def resolve_configured_allowlist_dir(root_dir: Path | str | None = None) -> Path:
    """Resolve the configured allowlist directory from env, .setup/answers.json, app .env, or default."""
    env_al_dir = os.environ.get("ALLOWLIST_DIR", "").strip()
    if env_al_dir:
        return Path(env_al_dir).expanduser()

    root = Path(root_dir).expanduser().resolve() if root_dir is not None else None
    answers = _load_answers_quiet(root)

    raw_al = str(answers.get("allowlist_dir") or "").strip()
    if raw_al:
        return Path(raw_al).expanduser()

    if root is not None:
        for base_name in ("apps", "apps-local"):
            apps_dir = root / base_name
            if apps_dir.is_dir():
                for env_path in sorted(apps_dir.glob("*/.env")):
                    al_file = _read_env_key_quiet(env_path, "ALLOWLIST_FILE")
                    if al_file:
                        return Path(al_file).expanduser().parent

        wake_mode = str(answers.get("wake_mode") or "").strip().lower()
        if wake_mode == "gce":
            wake_al = Path("/var/lib/wake-hub/allowlists")
            if wake_al.is_dir():
                return wake_al
    else:
        wake_al = Path("/var/lib/wake-hub/allowlists")
        if wake_al.is_dir():
            return wake_al

    return Path.home() / ".config" / "toolbox" / "allowlists"


def resolve_outbox_dir(
    allowlist_file: Path | str | None = None,
    explicit_outbox: Path | str | None = None,
    *,
    root_dir: Path | str | None = None,
) -> Path:
    """Resolve the host feedback outbox spool directory.

    Priority: explicit argument -> FEEDBACK_OUTBOX_DIR env -> sibling of ALLOWLIST_FILE
    (e.g. /var/lib/wake-hub/allowlists/<app>.json -> /var/lib/wake-hub/feedback-outbox)
    -> configured allowlist_dir parent (when root_dir is passed)
    -> ~/.config/toolbox/feedback-outbox.
    """
    if explicit_outbox:
        return Path(explicit_outbox).expanduser()
    env_dir = os.environ.get("FEEDBACK_OUTBOX_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    if allowlist_file:
        al = Path(allowlist_file).expanduser()
        return al.parent.parent / "feedback-outbox"
    if root_dir is not None:
        al_dir = resolve_configured_allowlist_dir(root_dir)
        return al_dir.parent / "feedback-outbox"
    return Path.home() / ".config" / "toolbox" / "feedback-outbox"


def resolve_feedback_outbox_for_root(
    root_dir: Path | str | None = None,
    *,
    explicit_outbox: Path | str | None = None,
) -> Path:
    """Resolve the feedback outbox directory for a Toolbox root installation."""
    if explicit_outbox:
        return Path(explicit_outbox).expanduser()
    env_dir = os.environ.get("FEEDBACK_OUTBOX_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    al_dir = resolve_configured_allowlist_dir(root_dir)
    return al_dir.parent / "feedback-outbox"


def resolve_local_feedback_store_path(
    root_dir: Path | str | None = None,
    *,
    explicit_store: Path | str | None = None,
    outbox_dir: Path | str | None = None,
) -> Path:
    """Resolve the local feedback store JSON file path for wake_mode='none' installs."""
    if explicit_store:
        return Path(explicit_store).expanduser()
    env_store = os.environ.get("FEEDBACK_STORE_FILE", "").strip()
    if env_store:
        return Path(env_store).expanduser()
    if outbox_dir:
        return Path(outbox_dir).expanduser().parent / "feedback-store.json"
    al_dir = resolve_configured_allowlist_dir(root_dir)
    return al_dir.parent / "feedback-store.json"


def create_turn_feedback_dir() -> Path:
    """Create a per-turn private host temp dir mounted at `/feedback` in the sandbox."""
    return Path(tempfile.mkdtemp(prefix="toolbox-fb-"))


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".fb.", suffix=".tmp", dir=str(path.parent))
    try:
        os.write(fd, encoded)
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    os.replace(tmp_name, path)


@contextlib.contextmanager
def _store_lock(store_path: Path) -> Generator[None, None, None]:
    store_path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(store_path.parent, 0o700)
    lock_path = store_path.parent / f".{store_path.name}.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    with contextlib.suppress(OSError):
        os.fchmod(fd, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


_MAX_FEEDBACK_FILE_BYTES = 64 * 1024


def _read_regular_file_capped(path: Path, max_bytes: int = _MAX_FEEDBACK_FILE_BYTES) -> str | None:
    """Safely read a regular non-symlink file up to ``max_bytes`` using ``O_NOFOLLOW``."""
    if path.is_symlink():
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        chunks: list[bytes] = []
        remaining = max_bytes
        while remaining > 0:
            chunk = os.read(fd, min(8192, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks).decode("utf-8", errors="replace")
    except OSError:
        return None
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def ingest_turn_feedback(
    feedback_dir: Path | None,
    *,
    app_key: str,
    allowlist_file: Path | str | None = None,
    outbox_dir: Path | str | None = None,
    release: str = "",
    model: str = "",
    user_role: str = "",
    active_tab: str = "",
    max_per_turn: int = 3,
) -> int:
    """Read `/feedback/events.jsonl` from a finished turn, scrub PII, spool to outbox, and clean up.

    Never raises so feedback capture can never break an app's chat turn.
    """
    if feedback_dir is None:
        return 0
    written = 0
    try:
        events_file = feedback_dir / "events.jsonl"
        raw_text = _read_regular_file_capped(events_file)
        if raw_text is None:
            return 0
        clean_app = (app_key or "").strip().lower()
        if not APP_KEY_RE.match(clean_app):
            return 0

        raw_lines = raw_text.splitlines()
        target_outbox = resolve_outbox_dir(allowlist_file=allowlist_file, explicit_outbox=outbox_dir)
        role_norm = (user_role or "").strip().lower()
        if role_norm not in {"admin", "member"}:
            role_norm = ""

        for raw_line in raw_lines:
            if written >= max_per_turn:
                break
            line = raw_line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue

            category = str(entry.get("category") or "").strip().lower()
            if category not in VALID_CATEGORIES:
                continue
            severity = str(entry.get("severity") or "medium").strip().lower()
            if severity not in VALID_SEVERITIES:
                severity = "medium"
            trigger = str(entry.get("trigger") or "agent_observation").strip().lower()
            if trigger not in VALID_TRIGGERS:
                trigger = "agent_observation"

            title = scrub_feedback_text(entry.get("title"), max_len=140)
            detail = scrub_feedback_text(entry.get("detail"), max_len=1600)
            if len(title) < 3 or len(detail) < 5:
                continue

            now = datetime.now(UTC)
            ts_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            ts_slug = now.strftime("%Y%m%dT%H%M%SZ")
            event_id = f"ev_{secrets.token_hex(10)}"

            record = {
                "event_id": event_id,
                "app_key": clean_app,
                "category": category,
                "severity": severity,
                "trigger": trigger,
                "title": title,
                "detail": detail,
                "user_context": scrub_feedback_text(entry.get("user_context"), max_len=600),
                "suggested_fix": scrub_feedback_text(entry.get("suggested_fix"), max_len=800),
                "created_at": ts_iso,
                "meta": {
                    "model": scrub_feedback_text(model, max_len=64),
                    "release": scrub_feedback_text(release, max_len=64),
                    "user_role": role_norm,
                    "active_tab": scrub_feedback_text(active_tab, max_len=48),
                },
            }
            _atomic_write_json(target_outbox / f"{ts_slug}-{clean_app}-{event_id}.json", record)
            written += 1
    except Exception:
        logger.exception("Failed ingesting turn feedback for %s", app_key)
    finally:
        shutil.rmtree(feedback_dir, ignore_errors=True)
    return written


def read_local_outbox(outbox_dir: Path) -> list[dict[str, Any]]:
    if not outbox_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(outbox_dir.glob("*.json")):
        if path.name.startswith("."):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                out.append(data)
        except (OSError, json.JSONDecodeError):
            continue
    return out


# ---------------------------------------------------------------------------
# Local feedback store (used when wake_mode == "none" / no Wake Hub sync)
# ---------------------------------------------------------------------------


def _sanitize_meta(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {"model": "", "release": "", "user_role": "", "active_tab": ""}
    role = str(raw.get("user_role") or "").strip().lower()
    if role not in {"admin", "member", ""}:
        role = ""
    return {
        "model": scrub_feedback_text(raw.get("model"), max_len=64),
        "release": scrub_feedback_text(raw.get("release"), max_len=64),
        "user_role": role,
        "active_tab": scrub_feedback_text(raw.get("active_tab"), max_len=48),
    }


def _normalize_event_for_store(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    app_key = str(raw.get("app_key") or "").strip().lower()
    if not APP_KEY_RE.match(app_key):
        return None
    category = str(raw.get("category") or "").strip().lower()
    if category not in VALID_CATEGORIES:
        return None
    severity = str(raw.get("severity") or "medium").strip().lower()
    if severity not in VALID_SEVERITIES:
        severity = "medium"
    trigger = str(raw.get("trigger") or "agent_observation").strip().lower()
    if trigger not in VALID_TRIGGERS:
        trigger = "agent_observation"

    title = scrub_feedback_text(raw.get("title"), max_len=140)
    detail = scrub_feedback_text(raw.get("detail"), max_len=1600)
    if len(title) < 3 or len(detail) < 5:
        return None

    created_at = str(raw.get("created_at") or "").strip()
    if not created_at or len(created_at) > 32:
        created_at = _utc_now_iso()

    raw_event_id = str(raw.get("event_id") or "").strip()
    if raw_event_id and EVENT_ID_RE.match(raw_event_id):
        event_id = raw_event_id
    else:
        basis = f"{app_key}|{category}|{title}|{detail[:120]}|{created_at}"
        event_id = f"ev_{hashlib.sha256(basis.encode('utf-8')).hexdigest()[:16]}"

    return {
        "event_id": event_id,
        "app_key": app_key,
        "category": category,
        "severity": severity,
        "trigger": trigger,
        "title": title,
        "detail": detail,
        "user_context": scrub_feedback_text(raw.get("user_context"), max_len=600),
        "suggested_fix": scrub_feedback_text(raw.get("suggested_fix"), max_len=800),
        "created_at": created_at,
        "meta": _sanitize_meta(raw.get("meta")),
        "fingerprint": compute_feedback_fingerprint(app_key, category, title),
    }


def _sanitize_attachment_filename(raw_name: Any, ext: str) -> str:
    base = Path(str(raw_name or "")).name
    base = _CTRL_RE.sub("", base).strip()
    base = _SAFE_FILENAME_RE.sub("-", base)
    base = re.sub(r"\s+", "-", base)
    base = re.sub(r"-{2,}", "-", base).strip(".- ")
    stem = Path(base).stem if base else ""
    stem = stem.strip(".- ") or "screenshot"
    max_stem = max(1, 72 - len(ext) - 1)
    if len(stem) > max_stem:
        stem = stem[:max_stem].rstrip(".- ") or "screenshot"
    return f"{stem}.{ext}"


def _normalize_stored_attachments(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        att_id = str(entry.get("id") or "").strip()
        mime = str(entry.get("content_type") or "").strip().lower()
        ext = ALLOWED_ATTACHMENT_TYPES.get(mime)
        if not ATTACHMENT_ID_RE.match(att_id) or not ext or att_id in seen:
            continue
        seen.add(att_id)
        try:
            size_bytes = max(0, int(entry.get("size_bytes") or 0))
        except (TypeError, ValueError):
            size_bytes = 0
        out.append(
            {
                "id": att_id,
                "filename": _sanitize_attachment_filename(entry.get("filename"), ext),
                "content_type": mime,
                "size_bytes": size_bytes,
                "created_at": str(entry.get("created_at") or "")[:32],
            }
        )
    return out


def _normalize_stored_item(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    item_id = str(raw.get("id") or "").strip()
    app_key = str(raw.get("app_key") or "").strip().lower()
    category = str(raw.get("category") or "").strip().lower()
    if not item_id or not APP_KEY_RE.match(app_key) or category not in VALID_CATEGORIES:
        return None
    severity = str(raw.get("severity") or "medium").strip().lower()
    if severity not in VALID_SEVERITIES:
        severity = "medium"
    trigger = str(raw.get("trigger") or "agent_observation").strip().lower()
    if trigger not in VALID_TRIGGERS:
        trigger = "agent_observation"
    status = str(raw.get("status") or "new").strip().lower()
    if status not in VALID_STATUSES:
        status = "new"
    title = scrub_feedback_text(raw.get("title"), max_len=140)
    detail = scrub_feedback_text(raw.get("detail"), max_len=1600)
    if not title or not detail:
        return None

    created_at = str(raw.get("created_at") or _utc_now_iso())[:32]
    last_seen_at = str(raw.get("last_seen_at") or created_at)[:32]
    updated_at = str(raw.get("updated_at") or last_seen_at)[:32]
    occurrences = max(1, int(raw.get("occurrences") or 1))
    raw_seen = raw.get("seen_event_ids")
    seen_ids = (
        [str(x).strip() for x in raw_seen if isinstance(x, str) and x.strip()][-MAX_SEEN_IDS_PER_ITEM:]
        if isinstance(raw_seen, list)
        else []
    )
    fingerprint = str(raw.get("fingerprint") or "").strip() or compute_feedback_fingerprint(
        app_key, category, title
    )
    return {
        "id": item_id,
        "app_key": app_key,
        "category": category,
        "severity": severity,
        "trigger": trigger,
        "status": status,
        "title": title,
        "detail": detail,
        "user_context": scrub_feedback_text(raw.get("user_context"), max_len=600),
        "suggested_fix": scrub_feedback_text(raw.get("suggested_fix"), max_len=800),
        "admin_notes": scrub_feedback_text(raw.get("admin_notes"), max_len=INTERNAL_ADMIN_NOTES_MAX_LEN),
        "fingerprint": fingerprint,
        "occurrences": occurrences,
        "seen_event_ids": seen_ids,
        "created_at": created_at,
        "last_seen_at": last_seen_at,
        "updated_at": updated_at,
        "meta": _sanitize_meta(raw.get("meta")),
        "attachments": _normalize_stored_attachments(raw.get("attachments")),
    }


def _public_item(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k != "seen_event_ids"}


def _trim_local_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(items) <= MAX_LOCAL_ITEMS:
        return items
    open_items = [it for it in items if it["status"] in OPEN_STATUSES]
    closed_items = [it for it in items if it["status"] not in OPEN_STATUSES]
    closed_items.sort(key=lambda x: x.get("last_seen_at", ""), reverse=True)
    keep_closed = max(0, MAX_LOCAL_ITEMS - len(open_items))
    combined = open_items + closed_items[:keep_closed]
    if len(combined) > MAX_LOCAL_ITEMS:
        combined.sort(key=lambda x: x.get("last_seen_at", ""), reverse=True)
        combined = combined[:MAX_LOCAL_ITEMS]
    return combined


def _load_local_store_doc(store_path: Path) -> dict[str, Any]:
    if not store_path.is_file():
        return {"version": 1, "updated_at": "", "items": []}
    try:
        parsed = json.loads(store_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": 1, "updated_at": "", "items": []}
    if not isinstance(parsed, dict):
        return {"version": 1, "updated_at": "", "items": []}
    items: list[dict[str, Any]] = []
    raw_items = parsed.get("items")
    if isinstance(raw_items, list):
        for entry in raw_items:
            norm = _normalize_stored_item(entry)
            if norm is not None:
                items.append(norm)
    items.sort(key=lambda x: x.get("last_seen_at", ""), reverse=True)
    return {
        "version": int(parsed.get("version", 1)),
        "updated_at": str(parsed.get("updated_at") or ""),
        "items": items,
    }


def _detailed_counts(items: list[dict[str, Any]]) -> dict[str, Any]:
    new_count = 0
    open_count = 0
    user_req_open = 0
    by_status = {s: 0 for s in ("new", "triaged", "planned", "done", "wontfix")}
    by_category = {
        c: 0
        for c in ("missing_tool", "ux_friction", "bug_or_parser", "feature_idea", "prompt_or_context")
    }
    by_trigger = {"agent_observation": 0, "user_request": 0, "manual": 0}
    by_app: dict[str, int] = {}
    open_by_app: dict[str, int] = {}
    for item in items:
        st = item["status"]
        if st == "new":
            new_count += 1
        if st in OPEN_STATUSES:
            open_count += 1
            if item.get("trigger") in USER_INITIATED_TRIGGERS:
                user_req_open += 1
        by_status[st] = by_status.get(st, 0) + 1
        by_category[item["category"]] = by_category.get(item["category"], 0) + 1
        by_trigger[item["trigger"]] = by_trigger.get(item["trigger"], 0) + 1
        app = item["app_key"]
        by_app[app] = by_app.get(app, 0) + 1
        if st in OPEN_STATUSES:
            open_by_app[app] = open_by_app.get(app, 0) + 1
    return {
        "new": new_count,
        "open": open_count,
        "user_requests_open": user_req_open,
        "total": len(items),
        "by_status": by_status,
        "by_category": by_category,
        "by_trigger": by_trigger,
        "by_app": by_app,
        "open_by_app": open_by_app,
    }


def _filter_items(
    items: list[dict[str, Any]],
    *,
    status: str = "",
    app_key: str = "",
    category: str = "",
    trigger: str = "",
    limit: int = 0,
) -> list[dict[str, Any]]:
    filtered = list(items)
    st = (status or "").strip().lower()
    if st == "open":
        filtered = [it for it in filtered if it["status"] in OPEN_STATUSES]
    elif st in VALID_STATUSES:
        filtered = [it for it in filtered if it["status"] == st]
    if app_key:
        ak = app_key.strip().lower()
        filtered = [it for it in filtered if it["app_key"] == ak]
    cat = (category or "").strip().lower()
    if cat in VALID_CATEGORIES:
        filtered = [it for it in filtered if it["category"] == cat]
    trig = (trigger or "").strip().lower()
    if trig in VALID_TRIGGERS:
        filtered = [it for it in filtered if it["trigger"] == trig]
    if limit > 0:
        filtered = filtered[:limit]
    return [_public_item(it) for it in filtered]


def ingest_outbox_to_local_store(
    outbox_dir: Path,
    store_path: Path,
    *,
    remove_ingested: bool = True,
) -> dict[str, int]:
    """Ingest & deduplicate spooled outbox JSON files into the local feedback store."""
    summary = {"accepted": 0, "merged": 0, "deduped": 0, "rejected": 0, "quarantined": 0}
    if not outbox_dir.is_dir():
        return summary

    files = sorted(
        p for p in outbox_dir.iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix == ".json"
    )
    if not files:
        return summary

    corrupt_dir = outbox_dir / ".corrupt"
    parsed_files: list[tuple[Path, dict[str, Any]]] = []
    for path in files:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise TypeError("Not a JSON object")
            parsed_files.append((path, raw))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            with contextlib.suppress(OSError):
                corrupt_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(path), str(corrupt_dir / path.name))
                summary["quarantined"] += 1

    if not parsed_files:
        return summary

    with _store_lock(store_path):
        doc = _load_local_store_doc(store_path)
        items: list[dict[str, Any]] = doc["items"]
        seen_global: set[str] = set()
        open_by_fp: dict[str, dict[str, Any]] = {}
        for item in items:
            for eid in item.get("seen_event_ids") or []:
                seen_global.add(eid)
            if item["status"] in MERGEABLE_STATUSES:
                open_by_fp.setdefault(item["fingerprint"], item)

        now_iso = _utc_now_iso()
        changed = False
        handled_paths: list[Path] = []

        for path, raw in parsed_files:
            ev = _normalize_event_for_store(raw)
            if ev is None:
                summary["rejected"] += 1
                handled_paths.append(path)
                continue

            eid = ev["event_id"]
            if eid in seen_global:
                summary["deduped"] += 1
                handled_paths.append(path)
                continue

            seen_global.add(eid)
            changed = True
            existing = open_by_fp.get(ev["fingerprint"])
            if existing is not None:
                existing["occurrences"] = int(existing.get("occurrences") or 1) + 1
                existing["last_seen_at"] = max(existing["last_seen_at"], ev["created_at"])
                existing["updated_at"] = now_iso
                if _SEVERITY_RANK[ev["severity"]] > _SEVERITY_RANK[existing["severity"]]:
                    existing["severity"] = ev["severity"]
                if ev["trigger"] == "user_request":
                    existing["trigger"] = "user_request"
                if ev["user_context"] and ev["user_context"] not in existing.get("user_context", ""):
                    prev_ctx = existing.get("user_context", "").strip()
                    combined_ctx = f"{prev_ctx}\n• {ev['user_context']}" if prev_ctx else ev["user_context"]
                    existing["user_context"] = scrub_feedback_text(combined_ctx, max_len=600)
                if ev["suggested_fix"] and not existing.get("suggested_fix"):
                    existing["suggested_fix"] = ev["suggested_fix"]
                seen_list = list(existing.get("seen_event_ids") or [])
                seen_list.append(eid)
                existing["seen_event_ids"] = seen_list[-MAX_SEEN_IDS_PER_ITEM:]
                summary["merged"] += 1
            else:
                new_item = {
                    "id": f"fb_{secrets.token_hex(8)}",
                    "app_key": ev["app_key"],
                    "category": ev["category"],
                    "severity": ev["severity"],
                    "trigger": ev["trigger"],
                    "status": "new",
                    "title": ev["title"],
                    "detail": ev["detail"],
                    "user_context": ev["user_context"],
                    "suggested_fix": ev["suggested_fix"],
                    "admin_notes": "",
                    "fingerprint": ev["fingerprint"],
                    "occurrences": 1,
                    "seen_event_ids": [eid],
                    "created_at": ev["created_at"],
                    "last_seen_at": ev["created_at"],
                    "updated_at": now_iso,
                    "meta": ev["meta"],
                    "attachments": [],
                }
                items.append(new_item)
                open_by_fp[ev["fingerprint"]] = new_item
                summary["accepted"] += 1
            handled_paths.append(path)

        if changed:
            doc["items"] = _trim_local_items(items)
            doc["items"].sort(key=lambda x: x.get("last_seen_at", ""), reverse=True)
            doc["updated_at"] = now_iso
            _atomic_write_json(store_path, doc)

        if remove_ingested:
            for path in handled_paths:
                with contextlib.suppress(OSError):
                    path.unlink(missing_ok=True)

    return summary


def update_local_feedback_item(
    store_path: Path,
    item_id: str,
    *,
    status: str | None = None,
    admin_notes: str | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Update status and/or PII-scrubbed admin_notes on an item in the local feedback store."""
    clean_id = (item_id or "").strip()
    if not clean_id:
        raise ValueError("item_id is required.")
    norm_status: str | None = None
    if status is not None:
        norm_status = status.strip().lower()
        if norm_status not in VALID_STATUSES:
            raise ValueError(
                f"Invalid feedback status: {status!r} (valid: {', '.join(sorted(VALID_STATUSES))})"
            )
    if norm_status is None and admin_notes is None:
        raise ValueError("Specify at least one of status or admin_notes.")

    with _store_lock(store_path):
        doc = _load_local_store_doc(store_path)
        items: list[dict[str, Any]] = doc["items"]
        updated_item: dict[str, Any] | None = None
        changed = False
        now_iso = _utc_now_iso()

        for item in items:
            if item["id"] != clean_id:
                continue
            if norm_status is not None and item["status"] != norm_status:
                item["status"] = norm_status
                changed = True
            if admin_notes is not None:
                cleaned = scrub_feedback_text(admin_notes, max_len=INTERNAL_ADMIN_NOTES_MAX_LEN)
                if item.get("admin_notes", "") != cleaned:
                    item["admin_notes"] = cleaned
                    changed = True
            if changed:
                item["updated_at"] = now_iso
            updated_item = _public_item(item)
            break

        if changed:
            doc["updated_at"] = now_iso
            _atomic_write_json(store_path, doc)

        return updated_item, _detailed_counts(items)


# ---------------------------------------------------------------------------
# Wake Hub sync helpers + unified list_feedback / resolve_feedback
# ---------------------------------------------------------------------------


def _read_sync_env_file(path: Path = Path("/etc/wake-hub/sync.env")) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        return {}
    return values


def resolve_sync_credentials() -> tuple[str, str]:
    hub_url = os.environ.get("WAKE_HUB_URL", "").strip()
    sync_token = os.environ.get("SYNC_TOKEN", "").strip()
    if not hub_url or not sync_token:
        file_env = _read_sync_env_file()
        hub_url = hub_url or file_env.get("WAKE_HUB_URL", "").strip()
        sync_token = sync_token or file_env.get("SYNC_TOKEN", "").strip()
    return hub_url.rstrip("/"), sync_token


def _resolve_mode_credentials(
    root_dir: Path | str | None,
    *,
    hub_url: str | None = None,
    sync_token: str | None = None,
) -> tuple[str, str]:
    if hub_url is not None or sync_token is not None:
        return (hub_url or "").strip().rstrip("/"), (sync_token or "").strip()
    if root_dir is not None:
        answers = _load_answers_quiet(Path(root_dir))
        if str(answers.get("wake_mode") or "").strip().lower() == "none":
            env_url = os.environ.get("WAKE_HUB_URL", "").strip().rstrip("/")
            env_tok = os.environ.get("SYNC_TOKEN", "").strip()
            return env_url, env_tok
    return resolve_sync_credentials()


def fetch_remote_feedback(
    *,
    hub_url: str,
    sync_token: str,
    status: str = "open",
    app_key: str = "",
    category: str = "",
    trigger: str = "",
    limit: int = 100,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    params: dict[str, str] = {}
    if status and status != "all":
        params["status"] = status
    if app_key:
        params["app_key"] = app_key
    if category:
        params["category"] = category
    if trigger:
        params["trigger"] = trigger
    if limit > 0:
        params["limit"] = str(limit)

    qs = urllib.parse.urlencode(params)
    url = f"{hub_url.rstrip('/')}/internal/feedback" + (f"?{qs}" if qs else "")
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {sync_token}",
            "Accept": "application/json",
            "User-Agent": "toolbox-cli/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Feedback fetch HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Feedback fetch network error: {exc.reason}") from exc


def patch_remote_feedback(
    *,
    hub_url: str,
    sync_token: str,
    item_id: str,
    status: str | None = None,
    admin_notes: str | None = None,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    """PATCH /internal/feedback/{item_id} authenticated by bearer SYNC_TOKEN."""
    clean_id = (item_id or "").strip()
    if not clean_id:
        raise ValueError("item_id is required.")

    payload: dict[str, Any] = {}
    if status is not None:
        norm_status = status.strip().lower()
        if norm_status not in VALID_STATUSES:
            raise ValueError(
                f"Invalid feedback status: {status!r} (valid: {', '.join(sorted(VALID_STATUSES))})"
            )
        payload["status"] = norm_status
    if admin_notes is not None:
        payload["admin_notes"] = scrub_feedback_text(admin_notes, max_len=INTERNAL_ADMIN_NOTES_MAX_LEN)
    if not payload:
        raise ValueError("Specify at least one of status or admin_notes.")

    encoded_id = urllib.parse.quote(clean_id, safe="")
    url = f"{hub_url.rstrip('/')}/internal/feedback/{encoded_id}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {sync_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "toolbox-cli/1.0",
        },
        method="PATCH",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        with contextlib.suppress(Exception):
            parsed = json.loads(exc.read().decode("utf-8", errors="replace"))
            if isinstance(parsed, dict) and parsed.get("detail"):
                detail = f": {parsed['detail']}"
        raise RuntimeError(f"Feedback update HTTP {exc.code}: {exc.reason}{detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Feedback update network error: {exc.reason}") from exc


def fetch_remote_feedback_attachment(
    *,
    hub_url: str,
    sync_token: str,
    item_id: str,
    attachment_id: str,
    timeout_sec: float = 15.0,
) -> tuple[bytes, str]:
    """Download a feedback screenshot via GET /internal/feedback/{item_id}/attachments/{attachment_id}."""
    clean_item = (item_id or "").strip()
    clean_att = (attachment_id or "").strip()
    if not clean_item or not ATTACHMENT_ID_RE.match(clean_att):
        raise ValueError("Valid item_id and attachment_id are required.")
    url = (
        f"{hub_url.rstrip('/')}/internal/feedback/"
        f"{urllib.parse.quote(clean_item, safe='')}/attachments/"
        f"{urllib.parse.quote(clean_att, safe='')}"
    )
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {sync_token}",
            "Accept": "image/*",
            "User-Agent": "toolbox-cli/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            content_type = str(resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            return resp.read(), content_type
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Attachment fetch HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Attachment fetch network error: {exc.reason}") from exc


def _atomic_write_bytes_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=".att.", suffix=".tmp", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
    except BaseException:
        with contextlib.suppress(OSError):
            Path(tmp_name).unlink(missing_ok=True)
        raise
    os.replace(tmp_name, path)


def download_feedback_attachments(
    root_dir: Path | str | None,
    item_id: str,
    *,
    out_dir: Path | str | None = None,
    hub_url: str | None = None,
    sync_token: str | None = None,
    outbox_dir: Path | str | None = None,
    store_path: Path | str | None = None,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    """Download all screenshot attachments for a feedback item into a local directory."""
    clean_id = (item_id or "").strip()
    if not clean_id or not re.match(r"^[A-Za-z0-9._-]{3,80}$", clean_id):
        raise ValueError(f"Invalid feedback item_id: {item_id!r}")

    listed = list_feedback(
        root_dir,
        status="all",
        limit=500,
        hub_url=hub_url,
        sync_token=sync_token,
        outbox_dir=outbox_dir,
        store_path=store_path,
        timeout_sec=timeout_sec,
    )
    items = listed.get("items") or []
    target = next((it for it in items if it.get("id") == clean_id), None)
    if target is None:
        raise KeyError(f"Feedback item not found: {clean_id!r}")

    source = str(listed.get("source") or "local")
    attachments = _normalize_stored_attachments(target.get("attachments"))

    if out_dir:
        dest_dir = Path(out_dir).expanduser().resolve()
    elif root_dir is not None:
        dest_dir = (Path(root_dir).expanduser().resolve() / ".setup" / "feedback-attachments" / clean_id)
    else:
        dest_dir = Path(tempfile.gettempdir()) / f"toolbox-feedback-{clean_id}"

    if not attachments:
        return {
            "ok": True,
            "source": source,
            "item_id": clean_id,
            "out_dir": str(dest_dir),
            "files": [],
        }

    eff_hub_url, eff_sync_token = _resolve_mode_credentials(
        root_dir,
        hub_url=hub_url,
        sync_token=sync_token,
    )
    eff_store = (
        Path(listed["store_path"])
        if listed.get("store_path")
        else resolve_local_feedback_store_path(root_dir, explicit_store=store_path, outbox_dir=outbox_dir)
    )

    downloaded: list[dict[str, Any]] = []
    used_names: set[str] = set()
    for att in attachments:
        att_id = att["id"]
        mime = att["content_type"]
        ext = ALLOWED_ATTACHMENT_TYPES[mime]
        if source == "wake_hub":
            raw_bytes, _resp_mime = fetch_remote_feedback_attachment(
                hub_url=eff_hub_url,
                sync_token=eff_sync_token,
                item_id=clean_id,
                attachment_id=att_id,
                timeout_sec=timeout_sec,
            )
        else:
            local_file = eff_store.parent / "feedback-attachments" / f"{att_id}.{ext}"
            if not local_file.is_file():
                raise FileNotFoundError(f"Local attachment file missing: {local_file}")
            raw_bytes = local_file.read_bytes()

        fname = att["filename"]
        if fname in used_names:
            stem = Path(fname).stem
            fname = f"{stem}-{att_id[-4:]}.{ext}"
        used_names.add(fname)
        dest_path = dest_dir / fname
        _atomic_write_bytes_private(dest_path, raw_bytes)
        downloaded.append(
            {
                "id": att_id,
                "filename": fname,
                "path": str(dest_path),
                "content_type": mime,
                "size_bytes": len(raw_bytes),
            }
        )

    return {
        "ok": True,
        "source": source,
        "item_id": clean_id,
        "out_dir": str(dest_dir),
        "files": downloaded,
    }


def list_feedback(
    root_dir: Path | str | None = None,
    *,
    status: str = "open",
    app_key: str = "",
    category: str = "",
    trigger: str = "",
    limit: int = 100,
    hub_url: str | None = None,
    sync_token: str | None = None,
    outbox_dir: Path | str | None = None,
    store_path: Path | str | None = None,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    """List feedback seamlessly in both Wake Hub mode and local wake_mode='none' mode."""
    eff_outbox = resolve_feedback_outbox_for_root(root_dir, explicit_outbox=outbox_dir)
    eff_hub_url, eff_sync_token = _resolve_mode_credentials(
        root_dir,
        hub_url=hub_url,
        sync_token=sync_token,
    )

    if eff_hub_url and eff_sync_token:
        remote = fetch_remote_feedback(
            hub_url=eff_hub_url,
            sync_token=eff_sync_token,
            status=status,
            app_key=app_key,
            category=category,
            trigger=trigger,
            limit=limit,
            timeout_sec=timeout_sec,
        )
        local_queued = read_local_outbox(eff_outbox)
        return {
            "ok": True,
            "source": "wake_hub",
            "counts": remote.get("counts") or {},
            "items": remote.get("items") or [],
            "local_outbox_queued": local_queued,
            "outbox_dir": str(eff_outbox),
        }

    eff_store = resolve_local_feedback_store_path(
        root_dir,
        explicit_store=store_path,
        outbox_dir=eff_outbox,
    )
    ingested = ingest_outbox_to_local_store(eff_outbox, eff_store, remove_ingested=True)
    with _store_lock(eff_store):
        doc = _load_local_store_doc(eff_store)
    all_items = doc["items"]
    filtered = _filter_items(
        all_items,
        status=status,
        app_key=app_key,
        category=category,
        trigger=trigger,
        limit=limit,
    )
    return {
        "ok": True,
        "source": "local",
        "counts": _detailed_counts(all_items),
        "items": filtered,
        "local_outbox_queued": [],
        "ingested": ingested,
        "store_path": str(eff_store),
        "outbox_dir": str(eff_outbox),
    }


def resolve_feedback(
    root_dir: Path | str | None,
    item_id: str,
    status: str = "done",
    notes: str = "",
    *,
    hub_url: str | None = None,
    sync_token: str | None = None,
    outbox_dir: Path | str | None = None,
    store_path: Path | str | None = None,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    """Update a feedback item's status/notes via Wake Hub PATCH or the local feedback store."""
    clean_id = (item_id or "").strip()
    if not clean_id:
        raise ValueError("item_id is required.")
    norm_status = (status or "").strip().lower()
    if norm_status not in VALID_STATUSES:
        raise ValueError(
            f"Invalid feedback status: {status!r} (valid: {', '.join(sorted(VALID_STATUSES))})"
        )
    eff_notes: str | None = notes if notes != "" else None

    eff_hub_url, eff_sync_token = _resolve_mode_credentials(
        root_dir,
        hub_url=hub_url,
        sync_token=sync_token,
    )

    if eff_hub_url and eff_sync_token:
        resp = patch_remote_feedback(
            hub_url=eff_hub_url,
            sync_token=eff_sync_token,
            item_id=clean_id,
            status=norm_status,
            admin_notes=eff_notes,
            timeout_sec=timeout_sec,
        )
        return {
            "ok": True,
            "source": "wake_hub",
            "item": resp.get("item"),
            "counts": resp.get("counts") or {},
        }

    eff_outbox = resolve_feedback_outbox_for_root(root_dir, explicit_outbox=outbox_dir)
    eff_store = resolve_local_feedback_store_path(
        root_dir,
        explicit_store=store_path,
        outbox_dir=eff_outbox,
    )
    ingest_outbox_to_local_store(eff_outbox, eff_store, remove_ingested=True)
    updated, counts = update_local_feedback_item(
        eff_store,
        clean_id,
        status=norm_status,
        admin_notes=eff_notes,
    )
    if updated is None:
        raise KeyError(f"Feedback item not found: {clean_id!r}")
    return {
        "ok": True,
        "source": "local",
        "item": updated,
        "counts": counts,
        "store_path": str(eff_store),
    }
