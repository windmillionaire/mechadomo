from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

try:
    from google.api_core.exceptions import NotFound as _GCSNotFound
    from google.api_core.exceptions import PreconditionFailed as _GCSPreconditionFailed
except ImportError:  # pragma: no cover - optional GCS dependency in local-only envs
    _GCSNotFound = None  # type: ignore[assignment]
    _GCSPreconditionFailed = None  # type: ignore[assignment]

logger = logging.getLogger("wake_hub.feedback_store")


def _is_not_found(exc: BaseException) -> bool:
    if _GCSNotFound is not None and isinstance(exc, _GCSNotFound):
        return True
    return exc.__class__.__name__ == "NotFound"


def _is_precondition_failed(exc: BaseException) -> bool:
    if _GCSPreconditionFailed is not None and isinstance(exc, _GCSPreconditionFailed):
        return True
    return exc.__class__.__name__ == "PreconditionFailed"


def _is_older_gcs_generation(candidate: str, current: str) -> bool:
    try:
        cand_int = int(candidate)
        curr_int = int(current)
    except (TypeError, ValueError):
        return False
    return cand_int > 0 and curr_int > 0 and cand_int < curr_int


@contextmanager
def _local_file_lock(target: Path) -> Generator[None, None, None]:
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target.parent / f".{target.name}.lock"
    lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if fcntl is not None:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            if fcntl is not None:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def _atomic_write_bytes(target: Path, payload: bytes, *, prefix: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    fd_owned = True
    try:
        os.fchmod(fd, 0o600)
        handle = os.fdopen(fd, "wb")
        fd_owned = False
        with handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
EVENT_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{4,80}$")
ATTACHMENT_ID_RE = re.compile(r"^att_[a-f0-9]{16}$")

VALID_CATEGORIES = (
    "missing_tool",
    "ux_friction",
    "bug_or_parser",
    "feature_idea",
    "prompt_or_context",
)
VALID_SEVERITIES = ("low", "medium", "high")
VALID_TRIGGERS = ("agent_observation", "user_request", "manual")
VALID_STATUSES = ("new", "triaged", "planned", "done", "wontfix")

ALLOWED_ATTACHMENT_TYPES: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}
MAX_ATTACHMENTS_PER_ITEM = 4
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
MAX_TOTAL_ATTACHMENT_BYTES = 12 * 1024 * 1024
_MAX_ATTACHMENT_B64_CHARS = ((MAX_ATTACHMENT_BYTES * 4) // 3) + 256
_DATA_URL_PREFIX_RE = re.compile(r"^data:[^;,]+;base64,", re.IGNORECASE)
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")

_SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2}
OPEN_STATUSES = frozenset({"new", "triaged", "planned"})
MERGEABLE_STATUSES = frozenset({"new", "triaged", "planned"})
USER_INITIATED_TRIGGERS = frozenset({"user_request", "manual"})
MAX_ITEMS = 1000
MAX_SEEN_IDS_PER_ITEM = 50
INTERNAL_ADMIN_NOTES_MAX_LEN = 1000

# Defense-in-depth PII redaction patterns (mirrors host-side scrubbing)
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_EIN_RE = re.compile(r"\b\d{2}-\d{7}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_LONG_DIGITS_RE = re.compile(r"\b(?:\d[ -]?){9,19}\d\b")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class FeedbackValidationError(ValueError):
    pass


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def scrub_text(raw: Any, *, max_len: int) -> str:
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


def compute_fingerprint(app_key: str, category: str, title: str) -> str:
    norm_title = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
    digest = hashlib.sha256(f"{app_key}|{category}|{norm_title}".encode()).hexdigest()
    return digest[:16]


def detect_image_type(raw: bytes) -> tuple[str, str] | None:
    """Detect allowed raster image types from magic bytes (strictly excludes SVG/HTML)."""
    if len(raw) >= 8 and raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("image/png", "png")
    if len(raw) >= 3 and raw.startswith(b"\xff\xd8\xff"):
        return ("image/jpeg", "jpg")
    if len(raw) >= 6 and (raw.startswith(b"GIF87a") or raw.startswith(b"GIF89a")):
        return ("image/gif", "gif")
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ("image/webp", "webp")
    return None


def _sanitize_attachment_filename(raw_name: Any, ext: str) -> str:
    base = Path(str(raw_name or "")).name
    base = _CTRL_RE.sub("", base).strip()
    base = _SAFE_FILENAME_RE.sub("-", base)
    base = re.sub(r"\s+", "-", base)
    base = re.sub(r"-{2,}", "-", base).strip(".- ")
    stem = Path(base).stem if base else ""
    stem = stem.strip(".- ")
    if not stem:
        stem = "screenshot"
    max_stem = max(1, 72 - len(ext) - 1)
    if len(stem) > max_stem:
        stem = stem[:max_stem].rstrip(".- ") or "screenshot"
    return f"{stem}.{ext}"


def _derive_manual_title(detail: str, *, attachment_count: int) -> str:
    first_line = ""
    for line in detail.splitlines():
        cleaned = line.strip()
        if cleaned:
            first_line = cleaned
            break
    if not first_line:
        return "Screenshot issue" if attachment_count == 1 else f"Screenshot issue ({attachment_count})"
    if len(first_line) <= 84:
        return first_line
    cut = first_line[:83].rsplit(" ", 1)[0].rstrip(" ,;:-")
    if len(cut) < 20:
        cut = first_line[:83].rstrip()
    return cut + "…"


def _decode_incoming_attachments(raw_list: Any) -> list[tuple[dict[str, Any], bytes]]:
    if raw_list is None:
        return []
    if not isinstance(raw_list, list):
        raise FeedbackValidationError("'attachments' must be a list.")
    if len(raw_list) > MAX_ATTACHMENTS_PER_ITEM:
        raise FeedbackValidationError(
            f"At most {MAX_ATTACHMENTS_PER_ITEM} screenshots per issue."
        )

    decoded: list[tuple[dict[str, Any], bytes]] = []
    total_bytes = 0
    now_iso = _utc_now_iso()

    for idx, entry in enumerate(raw_list):
        if not isinstance(entry, dict):
            raise FeedbackValidationError("Each attachment must be an object.")
        raw_b64 = str(entry.get("data_base64") or "").strip()
        if not raw_b64:
            raise FeedbackValidationError(f"Attachment #{idx + 1} is empty.")
        raw_b64 = _DATA_URL_PREFIX_RE.sub("", raw_b64, count=1)
        raw_b64 = re.sub(r"\s+", "", raw_b64)
        if len(raw_b64) > _MAX_ATTACHMENT_B64_CHARS:
            raise FeedbackValidationError(
                f"Attachment #{idx + 1} exceeds the {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB limit."
            )
        try:
            raw_bytes = base64.b64decode(raw_b64, validate=True)
        except Exception as exc:
            raise FeedbackValidationError(f"Attachment #{idx + 1} is not valid base64 data.") from exc
        if not raw_bytes:
            raise FeedbackValidationError(f"Attachment #{idx + 1} is empty.")
        if len(raw_bytes) > MAX_ATTACHMENT_BYTES:
            raise FeedbackValidationError(
                f"Attachment #{idx + 1} exceeds the {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB limit."
            )
        total_bytes += len(raw_bytes)
        if total_bytes > MAX_TOTAL_ATTACHMENT_BYTES:
            raise FeedbackValidationError(
                f"Total attachment size exceeds {MAX_TOTAL_ATTACHMENT_BYTES // (1024 * 1024)} MB."
            )

        detected = detect_image_type(raw_bytes)
        if detected is None:
            raise FeedbackValidationError(
                "Unsupported image format. Use PNG, JPEG, WebP, or GIF screenshots."
            )
        mime, ext = detected
        att_id = f"att_{secrets.token_hex(8)}"
        filename = _sanitize_attachment_filename(entry.get("filename"), ext)
        meta = {
            "id": att_id,
            "filename": filename,
            "content_type": mime,
            "size_bytes": len(raw_bytes),
            "created_at": now_iso,
        }
        decoded.append((meta, raw_bytes))

    return decoded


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
        if len(out) >= MAX_ATTACHMENTS_PER_ITEM:
            break
    return out


def _default_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "updated_at": "",
        "items": [],
    }


def _compute_etag(doc: dict[str, Any]) -> str:
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f'"{hashlib.sha256(canonical).hexdigest()[:24]}"'


def _sanitize_meta(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {"model": "", "release": "", "user_role": "", "active_tab": ""}
    role = str(raw.get("user_role") or "").strip().lower()
    if role not in {"admin", "member", ""}:
        role = ""
    return {
        "model": scrub_text(raw.get("model"), max_len=64),
        "release": scrub_text(raw.get("release"), max_len=64),
        "user_role": role,
        "active_tab": scrub_text(raw.get("active_tab"), max_len=48),
    }


def _normalize_incoming_event(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise FeedbackValidationError("Feedback event must be an object.")

    app_key = str(raw.get("app_key") or "").strip().lower()
    if not APP_KEY_RE.match(app_key):
        raise FeedbackValidationError(f"Invalid app_key: {app_key!r}")

    category = str(raw.get("category") or "").strip().lower()
    if category not in VALID_CATEGORIES:
        raise FeedbackValidationError(f"Invalid category: {category!r}")

    severity = str(raw.get("severity") or "medium").strip().lower()
    if severity not in VALID_SEVERITIES:
        severity = "medium"

    trigger = str(raw.get("trigger") or "agent_observation").strip().lower()
    if trigger not in VALID_TRIGGERS:
        trigger = "agent_observation"

    title = scrub_text(raw.get("title"), max_len=140)
    if len(title) < 3:
        raise FeedbackValidationError("Feedback title must be at least 3 characters.")

    detail = scrub_text(raw.get("detail"), max_len=1600)
    if len(detail) < 5:
        raise FeedbackValidationError("Feedback detail must be at least 5 characters.")

    user_context = scrub_text(raw.get("user_context"), max_len=600)
    suggested_fix = scrub_text(raw.get("suggested_fix"), max_len=800)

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
        "user_context": user_context,
        "suggested_fix": suggested_fix,
        "created_at": created_at,
        "meta": _sanitize_meta(raw.get("meta")),
        "fingerprint": compute_fingerprint(app_key, category, title),
    }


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

    title = scrub_text(raw.get("title"), max_len=140)
    detail = scrub_text(raw.get("detail"), max_len=1600)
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
    fingerprint = str(raw.get("fingerprint") or "").strip() or compute_fingerprint(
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
        "user_context": scrub_text(raw.get("user_context"), max_len=600),
        "suggested_fix": scrub_text(raw.get("suggested_fix"), max_len=800),
        "admin_notes": scrub_text(raw.get("admin_notes"), max_len=2000),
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


def _trim_items(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if len(items) <= MAX_ITEMS:
        return items, []
    # Keep all open items first, then newest closed items up to MAX_ITEMS
    open_items = [it for it in items if it["status"] in OPEN_STATUSES]
    closed_items = [it for it in items if it["status"] not in OPEN_STATUSES]
    closed_items.sort(key=lambda x: x.get("last_seen_at", ""), reverse=True)
    keep_closed = max(0, MAX_ITEMS - len(open_items))
    combined = open_items + closed_items[:keep_closed]
    if len(combined) > MAX_ITEMS:
        combined.sort(key=lambda x: x.get("last_seen_at", ""), reverse=True)
        combined = combined[:MAX_ITEMS]
    kept_ids = {it["id"] for it in combined}
    dropped = [it for it in items if it["id"] not in kept_ids]
    return combined, dropped


@dataclass(frozen=True)
class FeedbackSnapshot:
    doc: dict[str, Any]
    generation: str
    etag: str

    @property
    def items(self) -> list[dict[str, Any]]:
        return self.doc["items"]

    def summary_counts(self) -> dict[str, int]:
        new_count = 0
        open_count = 0
        user_req_open = 0
        for item in self.items:
            st = item["status"]
            if st == "new":
                new_count += 1
            if st in OPEN_STATUSES:
                open_count += 1
                if item.get("trigger") in USER_INITIATED_TRIGGERS:
                    user_req_open += 1
        return {
            "new": new_count,
            "open": open_count,
            "user_requests_open": user_req_open,
            "total": len(self.items),
        }

    def detailed_counts(self) -> dict[str, Any]:
        by_status = {s: 0 for s in VALID_STATUSES}
        by_category = {c: 0 for c in VALID_CATEGORIES}
        by_trigger = {t: 0 for t in VALID_TRIGGERS}
        by_app: dict[str, int] = {}
        open_by_app: dict[str, int] = {}
        for item in self.items:
            st = item["status"]
            by_status[st] = by_status.get(st, 0) + 1
            by_category[item["category"]] = by_category.get(item["category"], 0) + 1
            by_trigger[item["trigger"]] = by_trigger.get(item["trigger"], 0) + 1
            app = item["app_key"]
            by_app[app] = by_app.get(app, 0) + 1
            if st in OPEN_STATUSES:
                open_by_app[app] = open_by_app.get(app, 0) + 1
        return {
            **self.summary_counts(),
            "by_status": by_status,
            "by_category": by_category,
            "by_trigger": by_trigger,
            "by_app": by_app,
            "open_by_app": open_by_app,
        }


class _FeedbackRefreshFlight:
    __slots__ = ("error", "event", "snapshot")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.snapshot: FeedbackSnapshot | None = None
        self.error: BaseException | None = None


class FeedbackStore:
    """Stores categorized agent/user-requested feedback in GCS or a local JSON file."""

    def __init__(
        self,
        *,
        gcs_bucket: str = "",
        gcs_object: str = "feedback.json",
        local_path: Path | None = None,
        cache_ttl_sec: float = 15.0,
    ) -> None:
        self._gcs_bucket = gcs_bucket.strip()
        self._gcs_object = gcs_object.strip() or "feedback.json"
        self._local_path = local_path
        self._cache_ttl_sec = max(0.0, cache_ttl_sec)
        self._lock = threading.Lock()
        self._client_lock = threading.Lock()
        self._local_write_lock = threading.Lock()
        self._cached: FeedbackSnapshot | None = None
        self._cached_at: float = 0.0
        self._seq: int = 0
        self._cached_from_seq: int = 0
        self._inflight_refresh: _FeedbackRefreshFlight | None = None
        self._gcs_client: Any = None

    def _next_seq_locked(self) -> int:
        self._seq += 1
        return self._seq

    def _get_gcs_client(self) -> Any:
        client = self._gcs_client
        if client is None:
            with self._client_lock:
                client = self._gcs_client
                if client is None:
                    from google.cloud import storage

                    client = storage.Client()
                    self._gcs_client = client
        return client

    def _get_gcs_blob(self) -> Any:
        return self._get_gcs_client().bucket(self._gcs_bucket).blob(self._gcs_object)

    def _get_gcs_attachment_blob(self, blob_name: str) -> Any:
        return self._get_gcs_client().bucket(self._gcs_bucket).blob(blob_name)

    def _attachment_blob_name(self, att_id: str, content_type: str) -> str:
        ext = ALLOWED_ATTACHMENT_TYPES.get(content_type)
        if not ATTACHMENT_ID_RE.match(att_id) or not ext:
            raise FeedbackValidationError("Invalid attachment reference.")
        if "/" in self._gcs_object:
            parent = self._gcs_object.rsplit("/", 1)[0].strip("/")
            prefix = f"{parent}/feedback-attachments" if parent else "feedback-attachments"
        else:
            prefix = "feedback-attachments"
        return f"{prefix}/{att_id}.{ext}"

    def _local_attachment_path(self, att_id: str, content_type: str) -> Path:
        ext = ALLOWED_ATTACHMENT_TYPES.get(content_type)
        if not ATTACHMENT_ID_RE.match(att_id) or not ext:
            raise FeedbackValidationError("Invalid attachment reference.")
        assert self._local_path is not None
        return self._local_path.parent / "feedback-attachments" / f"{att_id}.{ext}"

    def _write_attachment_bytes(self, att_meta: dict[str, Any], raw_bytes: bytes) -> None:
        att_id = att_meta["id"]
        mime = att_meta["content_type"]
        if self._gcs_bucket:
            blob_name = self._attachment_blob_name(att_id, mime)
            blob = self._get_gcs_attachment_blob(blob_name)
            blob.upload_from_string(raw_bytes, content_type=mime)
            return
        path = self._local_attachment_path(att_id, mime)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        _atomic_write_bytes(path, raw_bytes, prefix=".att.")

    def _read_attachment_bytes(self, att_meta: dict[str, Any]) -> bytes | None:
        att_id = att_meta["id"]
        mime = att_meta["content_type"]
        if self._gcs_bucket:
            blob_name = self._attachment_blob_name(att_id, mime)
            blob = self._get_gcs_attachment_blob(blob_name)
            try:
                return bytes(blob.download_as_bytes())
            except Exception as exc:
                if _is_not_found(exc):
                    return None
                raise
        path = self._local_attachment_path(att_id, mime)
        if not path.is_file():
            return None
        return path.read_bytes()

    def _delete_attachment_bytes(self, att_meta: dict[str, Any]) -> None:
        att_id = att_meta.get("id", "")
        mime = att_meta.get("content_type", "")
        if not ATTACHMENT_ID_RE.match(att_id) or mime not in ALLOWED_ATTACHMENT_TYPES:
            return
        try:
            if self._gcs_bucket:
                blob_name = self._attachment_blob_name(att_id, mime)
                blob = self._get_gcs_attachment_blob(blob_name)
                try:
                    blob.delete()
                except Exception as exc:
                    if not _is_not_found(exc):
                        raise
                return
            if self._local_path is None:
                return
            path = self._local_attachment_path(att_id, mime)
            path.unlink(missing_ok=True)
        except Exception:
            logger.warning("Failed to delete feedback attachment %s", att_id, exc_info=True)

    def _cleanup_attachments(self, attachments: list[dict[str, Any]]) -> None:
        for att in attachments:
            self._delete_attachment_bytes(att)

    def _parse_doc(self, raw_bytes: bytes) -> dict[str, Any]:
        parsed = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(parsed, dict):
            return _default_doc()
        raw_items = parsed.get("items")
        items: list[dict[str, Any]] = []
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

    def _read_uncached(self) -> FeedbackSnapshot:
        if self._gcs_bucket:
            blob = self._get_gcs_blob()
            try:
                raw = blob.download_as_bytes()
                generation = str(blob.generation or 0)
                doc = self._parse_doc(raw)
                return FeedbackSnapshot(doc=doc, generation=generation, etag=_compute_etag(doc))
            except Exception as exc:
                if _is_not_found(exc):
                    doc = _default_doc()
                    return FeedbackSnapshot(doc=doc, generation="0", etag=_compute_etag(doc))
                raise

        assert self._local_path is not None
        if not self._local_path.is_file():
            doc = _default_doc()
            return FeedbackSnapshot(doc=doc, generation="0", etag=_compute_etag(doc))
        raw = self._local_path.read_bytes()
        doc = self._parse_doc(raw)
        generation = hashlib.sha256(raw).hexdigest()[:16]
        return FeedbackSnapshot(doc=doc, generation=generation, etag=_compute_etag(doc))

    def _write_doc(self, doc: dict[str, Any], expected_generation: str) -> FeedbackSnapshot:
        kept, dropped = _trim_items(doc["items"])
        doc["items"] = kept
        doc["items"].sort(key=lambda x: x.get("last_seen_at", ""), reverse=True)
        doc["updated_at"] = _utc_now_iso()
        payload = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")

        if self._gcs_bucket:
            blob = self._get_gcs_blob()
            kwargs: dict[str, Any] = {"content_type": "application/json"}
            if expected_generation != "":
                kwargs["if_generation_match"] = int(expected_generation)
            blob.upload_from_string(payload, **kwargs)
            snap = FeedbackSnapshot(
                doc=doc,
                generation=str(blob.generation or 0),
                etag=_compute_etag(doc),
            )
        else:
            assert self._local_path is not None
            _atomic_write_bytes(self._local_path, payload, prefix=".feedback.")
            generation = hashlib.sha256(payload).hexdigest()[:16]
            snap = FeedbackSnapshot(doc=doc, generation=generation, etag=_compute_etag(doc))

        with self._lock:
            if not (
                self._gcs_bucket
                and self._cached is not None
                and _is_older_gcs_generation(snap.generation, self._cached.generation)
            ):
                self._cached = snap
                self._cached_at = time.monotonic()
                self._cached_from_seq = self._next_seq_locked()

        for dropped_item in dropped:
            self._cleanup_attachments(list(dropped_item.get("attachments") or []))

        return snap

    def _mutate_with_retry(self, mutator: Any) -> Any:
        # In local-file mode serialize writes via _local_write_lock + flock;
        # in GCS mode perform all network I/O outside self._lock using if_generation_match.
        use_local_lock = not self._gcs_bucket and self._local_path is not None
        write_guard = self._local_write_lock if use_local_lock else nullcontext()
        with write_guard:
            lock_ctx = (
                _local_file_lock(self._local_path)
                if (use_local_lock and self._local_path is not None)
                else nullcontext()
            )
            with lock_ctx:
                for attempt in range(4):
                    with self._lock:
                        read_seq = self._next_seq_locked()
                    snap = self._read_uncached()
                    doc_copy = {
                        "version": snap.doc.get("version", 1),
                        "updated_at": snap.doc.get("updated_at", ""),
                        "items": [
                            {
                                **item,
                                "seen_event_ids": list(item.get("seen_event_ids") or []),
                                "meta": dict(item.get("meta") or {}),
                                "attachments": [
                                    dict(att) for att in (item.get("attachments") or [])
                                ],
                            }
                            for item in snap.items
                        ],
                    }
                    result, changed = mutator(doc_copy)
                    if not changed:
                        with self._lock:
                            if read_seq >= self._cached_from_seq or self._cached is None:
                                self._cached = snap
                                self._cached_at = time.monotonic()
                                self._cached_from_seq = read_seq
                        return result
                    try:
                        self._write_doc(doc_copy, snap.generation)
                        return result
                    except Exception as exc:
                        if _is_precondition_failed(exc) and attempt < 3:
                            continue
                        raise
                raise RuntimeError("Exceeded retry attempts saving feedback store.")

    def load(self, *, force_refresh: bool = False) -> FeedbackSnapshot:
        flight_to_wait: _FeedbackRefreshFlight | None = None
        my_flight: _FeedbackRefreshFlight | None = None
        my_seq = 0

        with self._lock:
            now = time.monotonic()
            if (
                not force_refresh
                and self._cached is not None
                and (now - self._cached_at) < self._cache_ttl_sec
            ):
                return self._cached

            if not force_refresh and self._inflight_refresh is not None:
                flight_to_wait = self._inflight_refresh
            else:
                my_flight = _FeedbackRefreshFlight()
                self._inflight_refresh = my_flight
                my_seq = self._next_seq_locked()

        if flight_to_wait is not None:
            flight_to_wait.event.wait()
            if flight_to_wait.error is not None:
                raise flight_to_wait.error
            assert flight_to_wait.snapshot is not None
            return flight_to_wait.snapshot

        assert my_flight is not None
        try:
            snap = self._read_uncached()
        except BaseException as exc:
            with self._lock:
                my_flight.error = exc
                if self._inflight_refresh is my_flight:
                    self._inflight_refresh = None
                my_flight.event.set()
            raise

        with self._lock:
            is_older_gcs = (
                bool(self._gcs_bucket)
                and self._cached is not None
                and _is_older_gcs_generation(snap.generation, self._cached.generation)
            )
            if (my_seq >= self._cached_from_seq and not is_older_gcs) or self._cached is None:
                self._cached = snap
                self._cached_at = time.monotonic()
                self._cached_from_seq = my_seq
                result_snap = snap
            else:
                result_snap = self._cached
            my_flight.snapshot = result_snap
            if self._inflight_refresh is my_flight:
                self._inflight_refresh = None
            my_flight.event.set()
            return result_snap

    def summary_counts(self) -> dict[str, int]:
        return self.load().summary_counts()

    def list_items(
        self,
        *,
        status: str = "",
        app_key: str = "",
        category: str = "",
        trigger: str = "",
        limit: int = 0,
        force_refresh: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        snap = self.load(force_refresh=force_refresh)
        items = snap.items
        if status == "open":
            items = [it for it in items if it["status"] in OPEN_STATUSES]
        elif status in VALID_STATUSES:
            items = [it for it in items if it["status"] == status]
        if app_key:
            key = app_key.strip().lower()
            items = [it for it in items if it["app_key"] == key]
        if category in VALID_CATEGORIES:
            items = [it for it in items if it["category"] == category]
        if trigger in VALID_TRIGGERS:
            items = [it for it in items if it["trigger"] == trigger]
        if limit > 0:
            items = items[:limit]
        return [_public_item(it) for it in items], snap.detailed_counts()

    def ingest_batch(
        self, raw_events: list[Any], *, rejections: list[dict[str, Any]] | None = None
    ) -> dict[str, int]:
        if not isinstance(raw_events, list):
            raise FeedbackValidationError("'events' must be a list.")
        if len(raw_events) > 100:
            raise FeedbackValidationError("At most 100 feedback events per request.")

        normalized: list[dict[str, Any]] = []
        rejected = 0
        for index, raw in enumerate(raw_events):
            try:
                normalized.append(_normalize_incoming_event(raw))
            except FeedbackValidationError as exc:
                logger.warning("Rejected invalid feedback event: %s", exc)
                rejected += 1
                if rejections is not None:
                    rejections.append({"index": index, "reason": scrub_text(str(exc), max_len=200)})

        if not normalized:
            return {"accepted": 0, "merged": 0, "deduped": 0, "rejected": rejected}

        def _apply(doc: dict[str, Any]) -> tuple[dict[str, int], bool]:
            items: list[dict[str, Any]] = doc["items"]
            seen_global: set[str] = set()
            open_by_fp: dict[str, dict[str, Any]] = {}
            for item in items:
                for eid in item.get("seen_event_ids") or []:
                    seen_global.add(eid)
                if item["status"] in MERGEABLE_STATUSES:
                    open_by_fp.setdefault(item["fingerprint"], item)

            accepted = 0
            merged = 0
            deduped = 0
            changed = False
            now_iso = _utc_now_iso()

            for ev in normalized:
                eid = ev["event_id"]
                if eid in seen_global:
                    deduped += 1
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
                        existing["user_context"] = scrub_text(combined_ctx, max_len=600)
                    if ev["suggested_fix"] and not existing.get("suggested_fix"):
                        existing["suggested_fix"] = ev["suggested_fix"]
                    seen_list = list(existing.get("seen_event_ids") or [])
                    seen_list.append(eid)
                    existing["seen_event_ids"] = seen_list[-MAX_SEEN_IDS_PER_ITEM:]
                    merged += 1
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
                    accepted += 1

            return {
                "accepted": accepted,
                "merged": merged,
                "deduped": deduped,
                "rejected": rejected,
            }, changed

        return self._mutate_with_retry(_apply)

    def update_item(
        self,
        item_id: str,
        *,
        app_key: str | None = None,
        status: str | None = None,
        severity: str | None = None,
        category: str | None = None,
        admin_notes: str | None = None,
        max_notes_len: int = 2000,
    ) -> dict[str, Any] | None:
        clean_app: str | None = None
        if app_key is not None:
            clean_app = str(app_key).strip().lower()
            if not APP_KEY_RE.match(clean_app):
                raise FeedbackValidationError(f"Invalid app_key: {app_key!r}")
        if status is not None and status not in VALID_STATUSES:
            raise FeedbackValidationError(f"Invalid status: {status!r}")
        if severity is not None and severity not in VALID_SEVERITIES:
            raise FeedbackValidationError(f"Invalid severity: {severity!r}")
        if category is not None and category not in VALID_CATEGORIES:
            raise FeedbackValidationError(f"Invalid category: {category!r}")

        notes_cap = max(1, min(int(max_notes_len), 2000))

        def _apply(doc: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
            for item in doc["items"]:
                if item["id"] != item_id:
                    continue
                changed = False
                if clean_app is not None and item["app_key"] != clean_app:
                    item["app_key"] = clean_app
                    item["fingerprint"] = compute_fingerprint(
                        clean_app, item["category"], item["title"]
                    )
                    changed = True
                if status is not None and item["status"] != status:
                    item["status"] = status
                    changed = True
                if severity is not None and item["severity"] != severity:
                    item["severity"] = severity
                    changed = True
                if category is not None and item["category"] != category:
                    item["category"] = category
                    item["fingerprint"] = compute_fingerprint(
                        item["app_key"], category, item["title"]
                    )
                    changed = True
                if admin_notes is not None:
                    cleaned = scrub_text(admin_notes, max_len=notes_cap)
                    if item.get("admin_notes", "") != cleaned:
                        item["admin_notes"] = cleaned
                        changed = True
                if changed:
                    item["updated_at"] = _utc_now_iso()
                return _public_item(item), changed
            return None, False

        return self._mutate_with_retry(_apply)

    def bulk_update(self, item_ids: list[str], *, status: str) -> int:
        if status not in VALID_STATUSES:
            raise FeedbackValidationError(f"Invalid status: {status!r}")
        targets = {str(i).strip() for i in item_ids if str(i).strip()}
        if not targets:
            return 0

        def _apply(doc: dict[str, Any]) -> tuple[int, bool]:
            updated = 0
            now_iso = _utc_now_iso()
            for item in doc["items"]:
                if item["id"] in targets and item["status"] != status:
                    item["status"] = status
                    item["updated_at"] = now_iso
                    updated += 1
            return updated, updated > 0

        return self._mutate_with_retry(_apply)

    def create_item(
        self,
        *,
        app_key: str = "suite",
        category: str = "ux_friction",
        severity: str = "low",
        title: str = "",
        detail: str = "",
        admin_notes: str = "",
        attachments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        clean_app = str(app_key or "suite").strip().lower()
        if not APP_KEY_RE.match(clean_app):
            raise FeedbackValidationError(f"Invalid app_key: {clean_app!r}")

        clean_cat = str(category or "ux_friction").strip().lower()
        if clean_cat not in VALID_CATEGORIES:
            raise FeedbackValidationError(f"Invalid category: {clean_cat!r}")

        clean_sev = str(severity or "low").strip().lower()
        if clean_sev not in VALID_SEVERITIES:
            raise FeedbackValidationError(f"Invalid severity: {clean_sev!r}")

        clean_title = scrub_text(title, max_len=140)
        clean_detail = scrub_text(detail, max_len=1600)
        clean_notes = scrub_text(admin_notes, max_len=2000)
        decoded_atts = _decode_incoming_attachments(attachments)

        if not clean_title and not clean_detail and not decoded_atts:
            raise FeedbackValidationError("Enter a note or attach at least one screenshot.")

        if not clean_title:
            clean_title = _derive_manual_title(clean_detail, attachment_count=len(decoded_atts))

        if not clean_detail:
            if clean_title and not (not detail and decoded_atts and clean_title.startswith("Screenshot issue")):
                clean_detail = clean_title
            else:
                clean_detail = (
                    "See attached screenshot."
                    if len(decoded_atts) == 1
                    else f"See {len(decoded_atts)} attached screenshots."
                )

        if len(clean_title) < 3:
            if decoded_atts:
                clean_title = (
                    f"Screenshot issue: {clean_title}" if clean_title else "Screenshot issue"
                )
            else:
                raise FeedbackValidationError("Enter at least 3 characters for the issue summary.")

        uploaded_metas: list[dict[str, Any]] = []
        try:
            for meta, raw_bytes in decoded_atts:
                self._write_attachment_bytes(meta, raw_bytes)
                uploaded_metas.append(meta)

            now_iso = _utc_now_iso()
            item_id = f"fb_{secrets.token_hex(8)}"
            new_item = {
                "id": item_id,
                "app_key": clean_app,
                "category": clean_cat,
                "severity": clean_sev,
                "trigger": "manual",
                "status": "new",
                "title": clean_title,
                "detail": clean_detail,
                "user_context": "",
                "suggested_fix": "",
                "admin_notes": clean_notes,
                "fingerprint": compute_fingerprint(clean_app, clean_cat, clean_title),
                "occurrences": 1,
                "seen_event_ids": [],
                "created_at": now_iso,
                "last_seen_at": now_iso,
                "updated_at": now_iso,
                "meta": {
                    "model": "",
                    "release": "wake-hub",
                    "user_role": "admin",
                    "active_tab": "",
                },
                "attachments": [dict(m) for m in uploaded_metas],
            }

            def _apply(doc: dict[str, Any]) -> tuple[dict[str, Any], bool]:
                doc["items"].append(dict(new_item))
                return _public_item(new_item), True

            return self._mutate_with_retry(_apply)
        except BaseException:
            if uploaded_metas:
                self._cleanup_attachments(uploaded_metas)
            raise

    def get_attachment(self, item_id: str, attachment_id: str) -> tuple[dict[str, Any], bytes] | None:
        if not ATTACHMENT_ID_RE.match(str(attachment_id or "").strip()):
            return None

        def _find(snap: FeedbackSnapshot) -> dict[str, Any] | None:
            for item in snap.items:
                if item["id"] != item_id:
                    continue
                for att in item.get("attachments") or []:
                    if att.get("id") == attachment_id:
                        return dict(att)
            return None

        att_meta = _find(self.load())
        if att_meta is None:
            att_meta = _find(self.load(force_refresh=True))
        if att_meta is None:
            return None
        raw_bytes = self._read_attachment_bytes(att_meta)
        if raw_bytes is None:
            return None
        return att_meta, raw_bytes

    def add_attachments(
        self,
        item_id: str,
        raw_attachments: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        decoded_atts = _decode_incoming_attachments(raw_attachments)
        if not decoded_atts:
            raise FeedbackValidationError("Attach at least one screenshot.")

        snap = self.load(force_refresh=True)
        existing_item = next((it for it in snap.items if it["id"] == item_id), None)
        if existing_item is None:
            return None
        existing_count = len(existing_item.get("attachments") or [])
        if existing_count + len(decoded_atts) > MAX_ATTACHMENTS_PER_ITEM:
            raise FeedbackValidationError(
                f"At most {MAX_ATTACHMENTS_PER_ITEM} screenshots per issue."
            )

        uploaded_metas: list[dict[str, Any]] = []
        try:
            for meta, raw_bytes in decoded_atts:
                self._write_attachment_bytes(meta, raw_bytes)
                uploaded_metas.append(meta)

            def _apply(doc: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
                for item in doc["items"]:
                    if item["id"] != item_id:
                        continue
                    current = list(item.get("attachments") or [])
                    if len(current) + len(uploaded_metas) > MAX_ATTACHMENTS_PER_ITEM:
                        raise FeedbackValidationError(
                            f"At most {MAX_ATTACHMENTS_PER_ITEM} screenshots per issue."
                        )
                    item["attachments"] = current + [dict(m) for m in uploaded_metas]
                    item["updated_at"] = _utc_now_iso()
                    return _public_item(item), True
                return None, False

            updated = self._mutate_with_retry(_apply)
            if updated is None:
                self._cleanup_attachments(uploaded_metas)
            return updated
        except BaseException:
            if uploaded_metas:
                self._cleanup_attachments(uploaded_metas)
            raise

    def delete_attachment(self, item_id: str, attachment_id: str) -> dict[str, Any] | None:
        if not ATTACHMENT_ID_RE.match(str(attachment_id or "").strip()):
            return None

        removed_meta: list[dict[str, Any]] = []

        def _apply(doc: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
            removed_meta.clear()
            for item in doc["items"]:
                if item["id"] != item_id:
                    continue
                current = list(item.get("attachments") or [])
                kept: list[dict[str, Any]] = []
                for att in current:
                    if att.get("id") == attachment_id:
                        removed_meta.append(dict(att))
                    else:
                        kept.append(att)
                if not removed_meta:
                    return None, False
                item["attachments"] = kept
                item["updated_at"] = _utc_now_iso()
                return _public_item(item), True
            return None, False

        updated = self._mutate_with_retry(_apply)
        if updated is not None and removed_meta:
            self._cleanup_attachments(removed_meta)
        return updated

    def delete_item(self, item_id: str) -> bool:
        removed_attachments: list[dict[str, Any]] = []

        def _apply(doc: dict[str, Any]) -> tuple[bool, bool]:
            removed_attachments.clear()
            kept: list[dict[str, Any]] = []
            removed = False
            for it in doc["items"]:
                if it["id"] == item_id:
                    removed = True
                    removed_attachments.extend(list(it.get("attachments") or []))
                else:
                    kept.append(it)
            doc["items"] = kept
            return removed, removed

        removed = self._mutate_with_retry(_apply)
        if removed and removed_attachments:
            self._cleanup_attachments(removed_attachments)
        return removed
