"""Shared virtual ``+sample`` workspace identity, Wake Hub launch tickets, and scenario contracts."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SAMPLE_LAUNCH_KEY_FILENAME = ".sample-launch.key"
SUPER_ADMINS_FILENAME = ".super-admins.json"
SAMPLE_LAUNCH_DERIVE_CONTEXT = b"mechadomo:sample-launch-key:v1"
SAMPLE_LAUNCH_TICKET_SALT = "toolbox-sample-launch-v1"
DEFAULT_SAMPLE_LAUNCH_TTL_SEC = 60
VALID_SAMPLE_ROLES = frozenset({"member", "admin"})

_FILE_CACHE_LOCK = threading.Lock()
_TEXT_FILE_CACHE: dict[Path, tuple[int, int, str]] = {}
_SUPER_ADMINS_CACHE: dict[Path, tuple[int, int, frozenset[str]]] = {}


class SampleLaunchError(ValueError):
    """Raised when a Wake Hub sample-launch ticket is missing, invalid, expired, or replayed."""


@dataclass(frozen=True)
class SampleScenario:
    """Declarative sample dataset preset exposed in the Sample Workspace banner and API."""

    key: str
    label: str
    description: str = ""
    default_role: Literal["member", "admin"] = "member"

    def to_dict(self) -> dict[str, str]:
        return {
            "key": self.key,
            "label": self.label,
            "description": self.description,
            "default_role": self.default_role,
        }


EMPTY_SCENARIO = SampleScenario(
    key="empty",
    label="Empty state",
    description="Blank workspace for reviewing onboarding and empty states",
    default_role="member",
)


@dataclass(frozen=True)
class SampleWorkspaceProvider:
    """Per-app contract for seeding, resetting, and inspecting a virtual ``+sample`` workspace."""

    scenarios: Sequence[SampleScenario]
    seed: Callable[..., Any]
    reset: Callable[..., Any]
    has_data: Callable[..., bool] | None = None
    default_scenario: str = ""

    def normalized_scenarios(self) -> tuple[SampleScenario, ...]:
        seen: set[str] = set()
        items: list[SampleScenario] = []
        for sc in self.scenarios:
            key = (sc.key or "").strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            role: Literal["member", "admin"] = "admin" if sc.default_role == "admin" else "member"
            items.append(
                SampleScenario(
                    key=key,
                    label=(sc.label or key.replace("_", " ").title()).strip(),
                    description=(sc.description or "").strip(),
                    default_role=role,
                )
            )
        if "empty" not in seen:
            items.append(EMPTY_SCENARIO)
        return tuple(items)

    @property
    def default_scenario_key(self) -> str:
        items = self.normalized_scenarios()
        requested = (self.default_scenario or "").strip().lower()
        if requested and any(s.key == requested for s in items):
            return requested
        for sc in items:
            if sc.key != "empty":
                return sc.key
        return "empty"

    def resolve_scenario(self, raw_key: str | None) -> SampleScenario:
        items = self.normalized_scenarios()
        clean = (raw_key or "").strip().lower()
        if not clean:
            clean = self.default_scenario_key
        for sc in items:
            if sc.key == clean:
                return sc
        raise ValueError(f"Unknown sample scenario: {raw_key!r}")


def make_sample_email(actor_email: str) -> str:
    """Derive the deterministic virtual ``+sample`` workspace email for ``actor_email``."""
    clean = (actor_email or "").strip().lower()
    local, sep, domain = clean.partition("@")
    if not sep or not local or not domain:
        raise ValueError("Actor email must be a valid email address.")
    if local.endswith("+sample") or local.endswith("-sample"):
        return f"{local}@{domain}"
    if "+" in local:
        return f"{local}-sample@{domain}"
    return f"{local}+sample@{domain}"


def is_sample_email(email: str | None) -> bool:
    """Return True if ``email`` matches the virtual ``+sample`` / ``-sample`` naming convention.

    Note: Use ``is_sample_user(user)`` (backed by signed session claims) for authorization
    decisions; ``is_sample_email`` is intended only for secondary filtering such as admin
    usage rollups.
    """
    local, sep, _domain = (email or "").strip().lower().partition("@")
    if not sep or not local:
        return False
    return local.endswith("+sample") or local.endswith("-sample")


def is_sample_user(user: Mapping[str, Any] | None) -> bool:
    """Return True when ``user`` represents a verified virtual Sample Workspace session."""
    return bool(isinstance(user, Mapping) and user.get("is_sample_workspace") is True)


def derive_sample_launch_key(sync_token: str) -> str:
    """Derive the purpose-scoped HMAC signing key for Wake Hub sample-launch tickets."""
    clean = (sync_token or "").strip()
    if not clean:
        return ""
    return hmac.new(
        clean.encode("utf-8"),
        SAMPLE_LAUNCH_DERIVE_CONTEXT,
        hashlib.sha256,
    ).hexdigest()


def _resolve_allowlist_dir_from_settings(settings: Any) -> Path | None:
    al_file = getattr(settings, "allowlist_file", None)
    if not al_file:
        return None
    p = Path(al_file).expanduser()
    if p.suffix.lower() == ".json":
        return p.parent
    return p


def _is_portal_managed_dir(directory: Path | None) -> bool:
    if directory is None:
        return False
    try:
        return (directory / ".wake-hub").is_file()
    except OSError:
        return False


def _read_cached_text_file(path: Path) -> str:
    try:
        st = path.stat()
    except OSError:
        with _FILE_CACHE_LOCK:
            _TEXT_FILE_CACHE.pop(path, None)
        return ""
    with _FILE_CACHE_LOCK:
        cached = _TEXT_FILE_CACHE.get(path)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
    try:
        val = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    with _FILE_CACHE_LOCK:
        _TEXT_FILE_CACHE[path] = (st.st_mtime_ns, st.st_size, val)
    return val


def load_sample_launch_key(settings: Any) -> str:
    """Load the derived Wake Hub sample-launch verification key for ``settings``."""
    direct = str(getattr(settings, "sample_launch_key", "") or "").strip()
    if direct:
        return direct
    env_key = os.environ.get("SAMPLE_LAUNCH_KEY", "").strip()
    if env_key:
        return env_key
    al_dir = _resolve_allowlist_dir_from_settings(settings)
    if al_dir is not None:
        key_val = _read_cached_text_file(al_dir / SAMPLE_LAUNCH_KEY_FILENAME)
        if key_val:
            return key_val
    return ""


def load_super_admins(settings: Any) -> frozenset[str]:
    """Load Wake Hub super-admin emails from ``.super-admins.json`` (with local env fallback)."""
    al_dir = _resolve_allowlist_dir_from_settings(settings)
    portal_managed = _is_portal_managed_dir(al_dir)
    synced: frozenset[str] = frozenset()

    if al_dir is not None:
        target = al_dir / SUPER_ADMINS_FILENAME
        try:
            st = target.stat()
        except OSError:
            with _FILE_CACHE_LOCK:
                _SUPER_ADMINS_CACHE.pop(target, None)
        else:
            with _FILE_CACHE_LOCK:
                cached = _SUPER_ADMINS_CACHE.get(target)
                if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                    synced = cached[2]
                else:
                    cached = None
            if cached is None:
                try:
                    raw = json.loads(target.read_text(encoding="utf-8"))
                    if isinstance(raw, dict) and isinstance(raw.get("super_admins"), list):
                        parsed = frozenset(
                            str(e).strip().lower() for e in raw["super_admins"] if str(e).strip()
                        )
                        with _FILE_CACHE_LOCK:
                            _SUPER_ADMINS_CACHE[target] = (st.st_mtime_ns, st.st_size, parsed)
                        synced = parsed
                except (OSError, json.JSONDecodeError, TypeError):
                    synced = frozenset()

    if portal_managed:
        return synced

    fallback_raw = getattr(settings, "super_admin_emails", None)
    fallback: set[str] = set()
    if isinstance(fallback_raw, (set, frozenset, list, tuple)):
        fallback.update(str(e).strip().lower() for e in fallback_raw if str(e).strip())
    env_raw = os.environ.get("SUPER_ADMIN_EMAILS", "").strip()
    if env_raw:
        fallback.update(item.strip().lower() for item in env_raw.split(",") if item.strip())
    return synced | frozenset(fallback)


def is_sample_actor_authorized(settings: Any, actor_email: str) -> bool:
    """Return True iff ``actor_email`` is an app admin or Wake Hub super-admin."""
    norm = (actor_email or "").strip().lower()
    if not norm or "@" not in norm or is_sample_email(norm):
        return False
    role_fn = getattr(settings, "role_for_email", None)
    if callable(role_fn):
        if role_fn(norm) == "admin":
            return True
    elif hasattr(settings, "build_policy_cache"):
        if settings.build_policy_cache().role_for_email(norm) == "admin":
            return True
    return norm in load_super_admins(settings)


class NonceReplayCache:
    """Bounded, thread-safe TTL cache ensuring single-use Wake Hub launch tickets."""

    def __init__(
        self,
        *,
        ttl_sec: float = 120.0,
        max_entries: int = 1024,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ttl_sec = max(10.0, float(ttl_sec))
        self._max_entries = max(32, int(max_entries))
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._seen: dict[str, float] = {}

    def consume(self, nonce: str) -> bool:
        """Record ``nonce`` once; return False if already consumed within TTL."""
        clean = (nonce or "").strip()
        if not clean:
            return False
        now = self._clock()
        with self._lock:
            expired = [k for k, exp in self._seen.items() if exp <= now]
            for k in expired:
                del self._seen[k]
            if clean in self._seen:
                return False
            if len(self._seen) >= self._max_entries:
                oldest = min(self._seen, key=self._seen.__getitem__)
                del self._seen[oldest]
            self._seen[clean] = now + self._ttl_sec
            return True

    def reset(self) -> None:
        with self._lock:
            self._seen.clear()


def sign_sample_launch_ticket(
    launch_key: str,
    *,
    app_key: str,
    actor_email: str,
    actor_name: str = "",
    role: str = "member",
    scenario: str = "",
    nonce: str = "",
) -> str:
    """Mint a short-lived, app-scoped signed ticket for 1-click Wake Hub sample launch."""
    clean_key = (launch_key or "").strip()
    if not clean_key:
        raise SampleLaunchError("Sample launch signing key is not configured.")
    clean_app = (app_key or "").strip().lower()
    clean_actor = (actor_email or "").strip().lower()
    clean_role = (role or "member").strip().lower()
    if not clean_app:
        raise SampleLaunchError("Target app key is required.")
    if not clean_actor or "@" not in clean_actor or is_sample_email(clean_actor):
        raise SampleLaunchError("Valid actor email is required.")
    if clean_role not in VALID_SAMPLE_ROLES:
        raise SampleLaunchError("Role must be 'member' or 'admin'.")

    serializer = URLSafeTimedSerializer(clean_key, salt=SAMPLE_LAUNCH_TICKET_SALT)
    payload = {
        "v": 1,
        "app": clean_app,
        "actor": clean_actor,
        "actor_name": (actor_name or "").strip()[:80] or clean_actor.split("@")[0],
        "role": clean_role,
        "scenario": (scenario or "").strip().lower()[:64],
        "nonce": (nonce or "").strip() or secrets.token_urlsafe(16),
    }
    return serializer.dumps(payload)


def verify_sample_launch_ticket(
    launch_key: str,
    ticket: str,
    *,
    expected_app_key: str,
    replay_cache: NonceReplayCache | None = None,
    max_age_sec: int = DEFAULT_SAMPLE_LAUNCH_TTL_SEC,
) -> dict[str, str]:
    """Verify signature, TTL, audience, role, and single-use nonce of a Wake Hub launch ticket."""
    clean_key = (launch_key or "").strip()
    if not clean_key:
        raise SampleLaunchError("Sample launch verification key is not configured on this app.")
    clean_ticket = (ticket or "").strip()
    if not clean_ticket:
        raise SampleLaunchError("Missing sample launch ticket.")

    serializer = URLSafeTimedSerializer(clean_key, salt=SAMPLE_LAUNCH_TICKET_SALT)
    try:
        data = serializer.loads(clean_ticket, max_age=max(1, int(max_age_sec)))
    except SignatureExpired as exc:
        raise SampleLaunchError("Sample launch link expired. Try launching again from Wake Hub.") from exc
    except BadSignature as exc:
        raise SampleLaunchError("Invalid sample launch ticket.") from exc

    if not isinstance(data, dict) or data.get("v") != 1:
        raise SampleLaunchError("Malformed sample launch ticket.")

    clean_expected = (expected_app_key or "").strip().lower()
    ticket_app = str(data.get("app") or "").strip().lower()
    if not clean_expected or ticket_app != clean_expected:
        raise SampleLaunchError("Sample launch ticket does not match this app.")

    actor = str(data.get("actor") or "").strip().lower()
    if not actor or "@" not in actor or is_sample_email(actor):
        raise SampleLaunchError("Invalid actor identity in sample launch ticket.")

    role = str(data.get("role") or "member").strip().lower()
    if role not in VALID_SAMPLE_ROLES:
        raise SampleLaunchError("Invalid sample role in ticket.")

    nonce = str(data.get("nonce") or "").strip()
    if len(nonce) < 8:
        raise SampleLaunchError("Missing ticket nonce.")

    if replay_cache is not None and not replay_cache.consume(nonce):
        raise SampleLaunchError("Sample launch link has already been used.")

    return {
        "app": ticket_app,
        "actor": actor,
        "actor_name": str(data.get("actor_name") or actor.split("@")[0]).strip()[:80],
        "role": role,
        "scenario": str(data.get("scenario") or "").strip().lower()[:64],
        "nonce": nonce,
    }


def clear_sample_caches() -> None:
    """Clear internal mtime file caches (intended for tests)."""
    with _FILE_CACHE_LOCK:
        _TEXT_FILE_CACHE.clear()
        _SUPER_ADMINS_CACHE.clear()


__all__ = [
    "DEFAULT_SAMPLE_LAUNCH_TTL_SEC",
    "EMPTY_SCENARIO",
    "SAMPLE_LAUNCH_DERIVE_CONTEXT",
    "SAMPLE_LAUNCH_KEY_FILENAME",
    "SAMPLE_LAUNCH_TICKET_SALT",
    "SUPER_ADMINS_FILENAME",
    "VALID_SAMPLE_ROLES",
    "NonceReplayCache",
    "SampleLaunchError",
    "SampleScenario",
    "SampleWorkspaceProvider",
    "clear_sample_caches",
    "derive_sample_launch_key",
    "is_sample_actor_authorized",
    "is_sample_email",
    "is_sample_user",
    "load_sample_launch_key",
    "load_super_admins",
    "make_sample_email",
    "sign_sample_launch_ticket",
    "verify_sample_launch_ticket",
]
