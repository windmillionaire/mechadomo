from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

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

logger = logging.getLogger("wake_hub.store")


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

APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
RESERVED_APP_KEYS = frozenset({"admin", "api", "internal", "static", "healthz", "auth", "feedback"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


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


class ConfigValidationError(ValueError):
    pass


class ConflictError(RuntimeError):
    pass


def normalize_email(raw: str) -> str:
    email = raw.strip().lower()
    if not email or not EMAIL_RE.match(email):
        raise ConfigValidationError(f"Invalid email address: {raw!r}")
    return email


def _validate_url(
    raw: str,
    field_name: str,
    *,
    strict: bool = True,
    allow_loopback_http: bool = True,
) -> str:
    url = raw.strip().rstrip("/")
    err_msg = (
        f"{field_name} must be a valid https:// URL (or http://localhost for local dev)."
        if allow_loopback_http
        else f"{field_name} must be a valid non-loopback https:// URL."
    )
    if not url:
        raise ConfigValidationError(err_msg)
    if any(ch.isspace() for ch in url):
        if strict:
            raise ConfigValidationError(f"{field_name} must not contain whitespace.")
        cleaned = re.sub(r"\s+", "", url).rstrip("/")
        logger.warning(
            "Stripped legacy whitespace from %s (%r -> %r)",
            field_name,
            url,
            cleaned,
        )
        url = cleaned
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and parsed.netloc and host:
        if not allow_loopback_http and host in _LOOPBACK_HOSTS:
            raise ConfigValidationError(err_msg)
        return url
    if allow_loopback_http and parsed.scheme == "http" and host in {"127.0.0.1", "localhost"}:
        return url
    raise ConfigValidationError(err_msg)


MODEL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
LIMIT_INT_KEYS = ("member_monthly_token_limit", "app_monthly_token_limit")
LIMIT_FLOAT_KEYS = ("member_monthly_usd_limit", "app_monthly_usd_limit")
MODEL_DEFAULT_KEYS = ("admin_chat", "admin_heavy", "member_chat", "member_heavy")


def _validate_limits(raw: Any, app_key: str) -> dict[str, int | float]:
    out: dict[str, int | float] = {
        "member_monthly_token_limit": 0,
        "member_monthly_usd_limit": 0.0,
        "app_monthly_token_limit": 0,
        "app_monthly_usd_limit": 0.0,
    }
    if raw is None or raw == {}:
        return out
    if not isinstance(raw, dict):
        raise ConfigValidationError(f"App {app_key!r} limits must be a JSON object.")
    for k in LIMIT_INT_KEYS:
        val = raw.get(k, 0)
        if val in (None, ""):
            val = 0
        try:
            num = int(val)
        except (TypeError, ValueError) as exc:
            raise ConfigValidationError(f"App {app_key!r} {k} must be a non-negative integer.") from exc
        if num < 0 or num > 10_000_000_000:
            raise ConfigValidationError(f"App {app_key!r} {k} out of valid range.")
        out[k] = num
    for k in LIMIT_FLOAT_KEYS:
        val = raw.get(k, 0.0)
        if val in (None, ""):
            val = 0.0
        try:
            num = round(float(val), 2)
        except (TypeError, ValueError) as exc:
            raise ConfigValidationError(f"App {app_key!r} {k} must be a non-negative number.") from exc
        if num < 0 or num > 100_000.0:
            raise ConfigValidationError(f"App {app_key!r} {k} out of valid range.")
        out[k] = num
    return out


def _validate_model_defaults(raw: Any, app_key: str) -> dict[str, str]:
    out: dict[str, str] = {k: "" for k in MODEL_DEFAULT_KEYS}
    if raw is None or raw == {}:
        return out
    if not isinstance(raw, dict):
        raise ConfigValidationError(f"App {app_key!r} model_defaults must be a JSON object.")
    for k in MODEL_DEFAULT_KEYS:
        val = str(raw.get(k) or "").strip()
        if val and not MODEL_ID_RE.match(val):
            raise ConfigValidationError(f"App {app_key!r} model_defaults.{k} has invalid model ID {val!r}.")
        out[k] = val
    return out


def _compact_limits(limits: dict[str, Any] | None) -> dict[str, int | float]:
    if not isinstance(limits, dict):
        return {}
    return {k: v for k, v in limits.items() if v and float(v) > 0}


def _compact_model_defaults(defaults: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(defaults, dict):
        return {}
    return {k: v for k, v in defaults.items() if isinstance(v, str) and v.strip()}


def validate_apps_payload(
    raw_apps: Any,
    *,
    strict: bool = True,
    allow_loopback_health_url: bool = True,
) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_apps, dict):
        raise ConfigValidationError("'apps' must be a JSON object keyed by app slug.")
    if len(raw_apps) > 50:
        raise ConfigValidationError("At most 50 apps are supported.")

    cleaned: dict[str, dict[str, Any]] = {}
    for raw_key, entry in raw_apps.items():
        if not isinstance(raw_key, str):
            raise ConfigValidationError("App keys must be strings.")
        key = raw_key.strip().lower()
        if not APP_KEY_RE.match(key) or key in RESERVED_APP_KEYS:
            raise ConfigValidationError(
                f"Invalid app key {raw_key!r}. Use lowercase letters, digits, and hyphens."
            )
        if key in cleaned:
            raise ConfigValidationError(f"Duplicate app key: {key!r}")
        if not isinstance(entry, dict):
            raise ConfigValidationError(f"App {key!r} must be an object.")

        name = str(entry.get("name") or "").strip()
        if not name or len(name) > 80:
            raise ConfigValidationError(f"App {key!r} requires a name (1–80 characters).")

        description = str(entry.get("description") or "").strip()
        if len(description) > 240:
            raise ConfigValidationError(f"App {key!r} description must be 240 characters or less.")

        url = _validate_url(str(entry.get("url") or ""), f"App {key!r} url", strict=strict)
        raw_health = str(entry.get("health_url") or "").strip()
        health_candidate = raw_health if raw_health else f"{url}/healthz"
        health_url = _validate_url(
            health_candidate,
            f"App {key!r} health_url",
            strict=strict,
            allow_loopback_http=allow_loopback_health_url,
        )

        raw_admins = entry.get("admins", [])
        raw_members = entry.get("members", [])
        if not isinstance(raw_admins, list) or not isinstance(raw_members, list):
            raise ConfigValidationError(f"App {key!r} admins and members must be lists of emails.")

        admins = sorted({normalize_email(str(e)) for e in raw_admins if str(e).strip()})
        admin_set = set(admins)
        members = sorted(
            {
                normalize_email(str(e))
                for e in raw_members
                if str(e).strip() and normalize_email(str(e)) not in admin_set
            }
        )

        limits = _validate_limits(entry.get("limits"), key)
        model_defaults = _validate_model_defaults(entry.get("model_defaults"), key)

        cleaned[key] = {
            "name": name,
            "description": description,
            "url": url,
            "health_url": health_url,
            "admins": admins,
            "members": members,
            "limits": limits,
            "model_defaults": model_defaults,
        }

    return cleaned


def default_config_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "updated_at": "",
        "updated_by": "",
        "apps": {},
    }


def _compute_etag(doc: dict[str, Any]) -> str:
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f'"{hashlib.sha256(canonical).hexdigest()[:24]}"'


@dataclass(frozen=True)
class ConfigSnapshot:
    doc: dict[str, Any]
    generation: str
    etag: str

    @property
    def apps(self) -> dict[str, dict[str, Any]]:
        return self.doc["apps"]

    def role_for_app(self, app_key: str, email: str) -> str | None:
        entry = self.apps.get(app_key)
        if not entry:
            return None
        norm = email.strip().lower()
        if norm in entry["admins"]:
            return "admin"
        if norm in entry["members"]:
            return "member"
        return None

    def apps_for_user(self, email: str) -> list[dict[str, Any]]:
        norm = email.strip().lower()
        visible: list[dict[str, Any]] = []
        for key, entry in self.apps.items():
            if norm in entry["admins"]:
                role = "admin"
            elif norm in entry["members"]:
                role = "member"
            else:
                continue
            visible.append(
                {
                    "key": key,
                    "name": entry["name"],
                    "description": entry["description"],
                    "url": entry["url"],
                    "role": role,
                }
            )
        return visible

    def is_user_in_any_app(self, email: str) -> bool:
        norm = email.strip().lower()
        return any(
            norm in entry["admins"] or norm in entry["members"] for entry in self.apps.values()
        )

    def allowlists_payload(self) -> dict[str, Any]:
        apps_out: dict[str, dict[str, Any]] = {}
        for key, entry in self.apps.items():
            item: dict[str, Any] = {
                "name": entry.get("name", ""),
                "admins": list(entry["admins"]),
                "members": list(entry["members"]),
            }
            compact_lim = _compact_limits(entry.get("limits"))
            if compact_lim:
                item["limits"] = compact_lim
            compact_mod = _compact_model_defaults(entry.get("model_defaults"))
            if compact_mod:
                item["model_defaults"] = compact_mod
            apps_out[key] = item
        return {
            "version": self.doc.get("version", 1),
            "updated_at": self.doc.get("updated_at", ""),
            "apps": apps_out,
        }


class _RefreshFlight:
    __slots__ = ("error", "event", "snapshot")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.snapshot: ConfigSnapshot | None = None
        self.error: BaseException | None = None


class AppConfigStore:
    """Stores canonical apps.json in GCS (with generation locking) or a local JSON file."""

    def __init__(
        self,
        *,
        gcs_bucket: str = "",
        gcs_object: str = "apps.json",
        local_path: Path | None = None,
        cache_ttl_sec: float = 30.0,
        allow_loopback_health_url: bool = True,
    ) -> None:
        self._gcs_bucket = gcs_bucket.strip()
        self._gcs_object = gcs_object.strip() or "apps.json"
        self._local_path = local_path
        self._cache_ttl_sec = max(0.0, cache_ttl_sec)
        self._allow_loopback_health_url = allow_loopback_health_url
        self._lock = threading.Lock()
        self._client_lock = threading.Lock()
        self._local_write_lock = threading.Lock()
        self._cached: ConfigSnapshot | None = None
        self._cached_at: float = 0.0
        self._seq: int = 0
        self._cached_from_seq: int = 0
        self._inflight_refresh: _RefreshFlight | None = None
        self._gcs_client: Any = None

    def _next_seq_locked(self) -> int:
        self._seq += 1
        return self._seq

    def _get_gcs_blob(self) -> Any:
        client = self._gcs_client
        if client is None:
            with self._client_lock:
                client = self._gcs_client
                if client is None:
                    from google.cloud import storage

                    client = storage.Client()
                    self._gcs_client = client
        return client.bucket(self._gcs_bucket).blob(self._gcs_object)

    def _parse_doc(self, raw_bytes: bytes) -> dict[str, Any]:
        parsed = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ConfigValidationError("Config root must be a JSON object.")
        apps = validate_apps_payload(parsed.get("apps", {}), strict=False)
        return {
            "version": int(parsed.get("version", 1)),
            "updated_at": str(parsed.get("updated_at") or ""),
            "updated_by": str(parsed.get("updated_by") or ""),
            "apps": apps,
        }

    def _read_uncached(self) -> ConfigSnapshot:
        if self._gcs_bucket:
            blob = self._get_gcs_blob()
            try:
                raw = blob.download_as_bytes()
                generation = str(blob.generation or 0)
                doc = self._parse_doc(raw)
                return ConfigSnapshot(doc=doc, generation=generation, etag=_compute_etag(doc))
            except Exception as exc:
                if _is_not_found(exc):
                    doc = default_config_doc()
                    return ConfigSnapshot(doc=doc, generation="0", etag=_compute_etag(doc))
                raise

        assert self._local_path is not None
        if not self._local_path.is_file():
            doc = default_config_doc()
            return ConfigSnapshot(doc=doc, generation="0", etag=_compute_etag(doc))
        raw = self._local_path.read_bytes()
        doc = self._parse_doc(raw)
        generation = hashlib.sha256(raw).hexdigest()[:16]
        return ConfigSnapshot(doc=doc, generation=generation, etag=_compute_etag(doc))

    def load(self, *, force_refresh: bool = False) -> ConfigSnapshot:
        flight_to_wait: _RefreshFlight | None = None
        my_flight: _RefreshFlight | None = None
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
                my_flight = _RefreshFlight()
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

    def save(
        self,
        *,
        apps: Any,
        updated_by: str,
        expected_generation: str | None = None,
        allow_loopback_health_url: bool | None = None,
    ) -> ConfigSnapshot:
        effective_allow_loopback = (
            self._allow_loopback_health_url
            if allow_loopback_health_url is None
            else allow_loopback_health_url
        )
        cleaned_apps = validate_apps_payload(
            apps,
            strict=True,
            allow_loopback_health_url=effective_allow_loopback,
        )
        doc = {
            "version": 1,
            "updated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "updated_by": updated_by.strip().lower(),
            "apps": cleaned_apps,
        }
        payload = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")

        if self._gcs_bucket:
            kwargs: dict[str, Any] = {"content_type": "application/json"}
            if expected_generation is not None and expected_generation != "":
                try:
                    gen_int = int(expected_generation)
                except (TypeError, ValueError) as exc:
                    raise ConfigValidationError(
                        f"Invalid generation token: {expected_generation!r}"
                    ) from exc
                if gen_int < 0:
                    raise ConfigValidationError(
                        f"Invalid generation token: {expected_generation!r}"
                    )
                kwargs["if_generation_match"] = gen_int
            blob = self._get_gcs_blob()
            try:
                blob.upload_from_string(payload, **kwargs)
            except Exception as exc:
                if _is_precondition_failed(exc):
                    raise ConflictError(
                        "Configuration was modified by another request. Reload and try again."
                    ) from exc
                raise
            snap = ConfigSnapshot(
                doc=doc,
                generation=str(blob.generation or 0),
                etag=_compute_etag(doc),
            )
        else:
            assert self._local_path is not None
            with self._local_write_lock, _local_file_lock(self._local_path):
                current = self._read_uncached()
                if (
                    expected_generation is not None
                    and expected_generation != ""
                    and expected_generation != current.generation
                ):
                    raise ConflictError(
                        "Configuration was modified by another request. Reload and try again."
                    )
                _atomic_write_bytes(self._local_path, payload, prefix=".apps.")
            generation = hashlib.sha256(payload).hexdigest()[:16]
            snap = ConfigSnapshot(doc=doc, generation=generation, etag=_compute_etag(doc))

        with self._lock:
            if not (
                self._gcs_bucket
                and self._cached is not None
                and _is_older_gcs_generation(snap.generation, self._cached.generation)
            ):
                self._cached = snap
                self._cached_at = time.monotonic()
                self._cached_from_seq = self._next_seq_locked()
        return snap
