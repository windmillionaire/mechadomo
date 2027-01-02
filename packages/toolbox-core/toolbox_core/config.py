"""Shared configuration, catalog discovery, allowlist policy, and runtime safety guards."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dotenv import load_dotenv

from toolbox_core.preferences import resolve_suite_prefs_db_path

logger = logging.getLogger("toolbox_core.config")

_APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MERGEABLE_SUBDICTS = frozenset({"ports", "subdomains", "accent", "backup"})

DEFAULT_MODEL_DEFAULTS: dict[str, str] = {
    "admin_chat": "gemini-4-neon-medium",
    "admin_heavy": "gemini-4-neon-high",
    "member_chat": "gemini-helium-high",
    "member_heavy": "gemini-4-neon-high",
}

WEAK_APP_SECRETS: frozenset[str] = frozenset(
    {
        "",
        "dev-insecure-change-me",
        "dev-only-giving-secret",
        "dev-only-tax-secret",
        "dev-only-spending-secret",
        "dev-only-portfolio-secret",
        "dev-only-health-secret",
        "dev-only-focus-secret",
        "dev-only-language-secret",
        "dev-only-travel-secret",
        "dev-only-study-secret",
        "dev-only-decisions-secret",
        "dev-only-schedule-secret",
        "dev-only-learn-secret",
        "dev-only-picks-secret",
        "dev-only-secret",
        "replace-me",
        "change-me",
        "changeme",
        "secret",
        "insecure",
    }
)

_FALLBACK_APP_META: dict[str, dict[str, Any]] = {
    "study": {
        "name": "Study Studio",
        "category": "learning",
        "group": "studio",
        "accent_light": "#1e4e79",
        "accent_dark": "#6cb2eb",
        "subdomain": "study",
        "port": 8080,
        "order": 1,
    },
    "travel": {
        "name": "Travel Planner",
        "category": "planning",
        "group": "studio",
        "accent_light": "#a84624",
        "accent_dark": "#f09471",
        "subdomain": "travel",
        "port": 8090,
        "order": 2,
    },
    "portfolio": {
        "name": "Portfolio Planner",
        "category": "finance",
        "group": "advisor",
        "accent_light": "#1e663b",
        "accent_dark": "#6ed494",
        "subdomain": "portfolio",
        "port": 8100,
        "order": 3,
    },
    "spending": {
        "name": "Spending Tracker",
        "category": "finance",
        "group": "advisor",
        "accent_light": "#7d2e5c",
        "accent_dark": "#e38ec0",
        "subdomain": "spending",
        "port": 8110,
        "order": 4,
    },
    "health": {
        "name": "Health Tracker",
        "category": "wellbeing",
        "group": "advisor",
        "accent_light": "#11645c",
        "accent_dark": "#5cd3c5",
        "subdomain": "health",
        "port": 8120,
        "order": 5,
    },
    "habits": {
        "name": "Habits",
        "category": "wellbeing",
        "group": "advisor",
        "accent_light": "#4a3b96",
        "accent_dark": "#a89cf2",
        "subdomain": "habits",
        "port": 8130,
        "order": 6,
    },
    "language": {
        "name": "Language Lab",
        "category": "learning",
        "group": "advisor",
        "accent_light": "#8f510c",
        "accent_dark": "#f0b35c",
        "subdomain": "language",
        "port": 8140,
        "order": 7,
    },
    "giving": {
        "name": "Giving Planner",
        "category": "finance",
        "group": "advisor",
        "accent_light": "#4a6318",
        "accent_dark": "#add468",
        "subdomain": "giving",
        "port": 8150,
        "order": 8,
    },
    "decisions": {
        "name": "Decisions",
        "category": "wellbeing",
        "group": "advisor",
        "accent_light": "#0e6478",
        "accent_dark": "#67d4ec",
        "subdomain": "decisions",
        "port": 8170,
        "order": 10,
    },
    "schedule": {
        "name": "Schedule",
        "category": "planning",
        "group": "advisor",
        "accent_light": "#1d4ed8",
        "accent_dark": "#8ab4ff",
        "subdomain": "schedule",
        "port": 8180,
        "order": 11,
    },
    "learn": {
        "name": "Learn",
        "category": "learning",
        "group": "advisor",
        "accent_light": "#7c2d8f",
        "accent_dark": "#df9bf0",
        "subdomain": "learn",
        "port": 8190,
        "order": 12,
    },
    "picks": {
        "name": "Picks",
        "category": "personal",
        "group": "advisor",
        "accent_light": "#7a4424",
        "accent_dark": "#e8a57d",
        "subdomain": "picks",
        "port": 8200,
        "order": 13,
    },
    "radar": {
        "name": "Radar",
        "category": "personal",
        "group": "advisor",
        "accent_light": "#9b1c31",
        "accent_dark": "#f27c8e",
        "subdomain": "radar",
        "port": 8210,
        "order": 14,
    },
    "memory": {
        "name": "Memory",
        "category": "learning",
        "group": "advisor",
        "accent_light": "#146350",
        "accent_dark": "#66d4b8",
        "subdomain": "memory",
        "port": 8220,
        "order": 15,
    },
}

_CATALOG_CACHE_LOCK = threading.Lock()
_CATALOG_CACHE: dict[
    Path,
    tuple[tuple[int | None, int | None, int | None, int | None], list[dict[str, Any]]],
] = {}
_ALLOWLIST_JSON_CACHE_LOCK = threading.Lock()
_ALLOWLIST_JSON_CACHE: dict[Path, tuple[int, int, dict[str, Any]]] = {}


def _read_cached_allowlist_json(path: Path) -> dict[str, Any] | None:
    try:
        st = path.stat()
    except OSError:
        with _ALLOWLIST_JSON_CACHE_LOCK:
            _ALLOWLIST_JSON_CACHE.pop(path, None)
        return None
    with _ALLOWLIST_JSON_CACHE_LOCK:
        cached = _ALLOWLIST_JSON_CACHE.get(path)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return None
    if not isinstance(doc, dict):
        return None
    with _ALLOWLIST_JSON_CACHE_LOCK:
        _ALLOWLIST_JSON_CACHE[path] = (st.st_mtime_ns, st.st_size, doc)
    return doc


def find_monorepo_root(start_path: Path | str | None = None) -> Path | None:
    """Walk upward from ``start_path`` (or this file) to locate ``catalog.json``."""
    base = Path(start_path if start_path is not None else __file__).expanduser().resolve()
    current = base if base.is_dir() else base.parent
    for candidate in (current, *current.parents):
        if (candidate / "catalog.json").is_file():
            return candidate
    return None


def _stat_sig(path: Path) -> tuple[int | None, int | None]:
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None, None


def _merge_catalog_app(base_entry: dict[str, Any], overlay_entry: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base_entry)
    for field_name, val in overlay_entry.items():
        if (
            field_name in _MERGEABLE_SUBDICTS
            and isinstance(merged.get(field_name), dict)
            and isinstance(val, dict)
        ):
            merged[field_name] = {**merged[field_name], **val}
        else:
            merged[field_name] = val
    return merged


def _parse_port(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        port = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return port if 1 <= port <= 65535 else None


def load_catalog_suite_apps(root_dir: Path | str | None = None) -> list[dict[str, Any]]:
    """Load ordered app descriptors from ``catalog.json`` + optional ``catalog.local.json``.

    Uses stdlib JSON parsing with mtime+size caching. Returns ``[]`` gracefully if
    ``catalog.json`` cannot be located or parsed.
    """
    if root_dir is not None:
        root = Path(root_dir).expanduser().resolve()
    else:
        root = find_monorepo_root(Path.cwd()) or find_monorepo_root(Path(__file__))
        if root is None:
            return []

    cat_path = root / "catalog.json"
    local_path = root / "catalog.local.json"
    cat_sig = _stat_sig(cat_path)
    if cat_sig == (None, None):
        return []
    local_sig = _stat_sig(local_path)
    sig = (cat_sig[0], cat_sig[1], local_sig[0], local_sig[1])

    with _CATALOG_CACHE_LOCK:
        cached = _CATALOG_CACHE.get(root)
        if cached is not None and cached[0] == sig:
            return [dict(item) for item in cached[1]]

    try:
        raw = json.loads(cat_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("apps"), dict):
            return []
    except (OSError, json.JSONDecodeError, TypeError) as exc:
        logger.warning("Failed to parse catalog %s: %s", cat_path, exc)
        return []

    apps_raw: dict[str, dict[str, Any]] = {
        str(k).strip().lower(): dict(v)
        for k, v in raw["apps"].items()
        if isinstance(v, dict)
    }

    if local_sig != (None, None):
        try:
            local_raw = json.loads(local_path.read_text(encoding="utf-8"))
            if isinstance(local_raw, dict) and isinstance(local_raw.get("apps"), dict):
                for raw_key, overlay in local_raw["apps"].items():
                    if not isinstance(overlay, dict):
                        continue
                    key = str(raw_key).strip().lower()
                    if key in apps_raw:
                        apps_raw[key] = _merge_catalog_app(apps_raw[key], overlay)
                    else:
                        apps_raw[key] = dict(overlay)
        except (OSError, json.JSONDecodeError, TypeError) as exc:
            logger.warning("Ignoring unreadable catalog.local.json at %s: %s", local_path, exc)

    descriptors: list[dict[str, Any]] = []
    for key, entry in apps_raw.items():
        if not _APP_KEY_RE.match(key):
            continue
        raw_accent = entry.get("accent")
        accent: dict[str, Any] = raw_accent if isinstance(raw_accent, dict) else {}
        raw_ports = entry.get("ports")
        ports: dict[str, Any] = raw_ports if isinstance(raw_ports, dict) else {}
        raw_subdomains = entry.get("subdomains")
        subdomains: dict[str, Any] = raw_subdomains if isinstance(raw_subdomains, dict) else {}
        env_prefix = str(entry.get("env_prefix") or key.upper().replace("-", "_")).strip()
        service_name = str(entry.get("service_name") or key).strip()
        runtime_dir = str(entry.get("runtime_dir") or service_name).strip()
        port = _parse_port(ports.get("main"))
        subdomain = str(subdomains.get("main") or key).strip().lower()
        provides_bridge = (
            dict(entry["provides_bridge"]) if isinstance(entry.get("provides_bridge"), dict) else None
        )
        raw_consumes = entry.get("consumes_bridges")
        consumes_bridges = (
            [dict(item) for item in raw_consumes if isinstance(item, dict)]
            if isinstance(raw_consumes, list)
            else []
        )
        descriptors.append(
            {
                "key": key,
                "name": str(entry.get("name") or key.replace("-", " ").title()).strip(),
                "tagline": str(entry.get("tagline") or "").strip(),
                "category": str(entry.get("category") or "").strip().lower(),
                "group": str(entry.get("group") or "advisor").strip().lower(),
                "accent_name": str(accent.get("name") or "").strip(),
                "accent_light": str(accent.get("light") or "#5c626b").strip(),
                "accent_dark": str(accent.get("dark") or "#9aa3b2").strip(),
                "subdomain": subdomain,
                "port": port,
                "port_env": str(entry.get("port_env") or f"{env_prefix}_PORT").strip(),
                "runtime_dir": runtime_dir,
                "service_name": service_name,
                "path": str(entry.get("path") or "").strip(),
                "dev_bypass_env": str(
                    entry.get("dev_bypass_env") or f"{env_prefix}_DEV_BYPASS_EMAIL"
                ).strip(),
                "provides_bridge": provides_bridge,
                "consumes_bridges": consumes_bridges,
                "sample_workspace": bool(entry.get("sample_workspace", False)),
            }
        )

    with _CATALOG_CACHE_LOCK:
        _CATALOG_CACHE[root] = (sig, descriptors)

    return [dict(item) for item in descriptors]


def get_catalog_app_meta(app_key: str, *, root_dir: Path | str | None = None) -> dict[str, Any]:
    """Return catalog metadata for ``app_key`` with graceful fallback to ``_FALLBACK_APP_META``."""
    clean_key = (app_key or "").strip().lower()
    for entry in load_catalog_suite_apps(root_dir):
        if entry.get("key") == clean_key:
            return entry
    fb = _FALLBACK_APP_META.get(clean_key) or {}
    return {
        "key": clean_key,
        "name": str(fb.get("name") or clean_key.replace("-", " ").title() or "Toolbox App"),
        "tagline": "",
        "category": str(fb.get("category") or "").strip().lower(),
        "group": str(fb.get("group") or "advisor"),
        "accent_name": "",
        "accent_light": str(fb.get("accent_light") or "#5c626b"),
        "accent_dark": str(fb.get("accent_dark") or "#9aa3b2"),
        "subdomain": str(fb.get("subdomain") or clean_key),
        "port": fb.get("port"),
        "port_env": "",
        "runtime_dir": clean_key,
        "service_name": clean_key,
        "path": "",
        "dev_bypass_env": "",
        "provides_bridge": None,
        "consumes_bridges": [],
        "sample_workspace": False,
    }


def should_show_finance_defaults(
    current_app_key: str,
    suite_apps: Sequence[Mapping[str, Any]] = (),
    *,
    root_dir: Path | str | None = None,
) -> bool:
    """Return True if the current app is in category ``finance`` or user has >= 2 finance apps."""
    catalog_apps = load_catalog_suite_apps(root_dir)
    cat_by_key = {a["key"]: str(a.get("category") or "").strip().lower() for a in catalog_apps}
    cur_key = (current_app_key or "").strip().lower()
    cur_cat = cat_by_key.get(cur_key) or str(
        get_catalog_app_meta(cur_key, root_dir=root_dir).get("category") or ""
    ).strip().lower()
    if cur_cat == "finance":
        return True
    finance_keys: set[str] = set()
    for entry in suite_apps:
        if not isinstance(entry, Mapping):
            continue
        key = str(entry.get("key") or "").strip().lower()
        if not key:
            continue
        entry_cat = (
            str(entry.get("category") or "").strip().lower()
            or cat_by_key.get(key)
            or str((_FALLBACK_APP_META.get(key) or {}).get("category") or "").strip().lower()
        )
        if entry_cat == "finance":
            finance_keys.add(key)
    return len(finance_keys) >= 2


def format_model_tier_label(model_id: str) -> str:
    """Map an internal model ID or tier name to a clean user-facing label without codenames.

    Always returns one of ``"Fast"``, ``"Balanced"``, ``"Deep"``, or ``"Extra Deep"``.
    """
    raw = (model_id or "").strip().lower()
    if not raw or raw in {"auto", "default"}:
        return "Balanced"
    if raw in {"extra deep", "extra_deep", "xhigh"} or raw.endswith("-xhigh") or "carbon" in raw:
        return "Extra Deep"
    if (
        raw == "deep"
        or ("neon" in raw and ("-high" in raw or not any(t in raw for t in ("-low", "-medium"))))
        or "-pro" in raw
    ):
        return "Deep"
    if (
        raw == "fast"
        or raw.endswith("-low")
        or raw in {"gemini-helium", "gemini-4-helium"}
        or "flash-lite" in raw
    ):
        return "Fast"
    if (
        raw == "balanced"
        or "-medium" in raw
        or ("helium" in raw and "-high" in raw)
        or "hydrogen" in raw
        or "flash" in raw
    ):
        return "Balanced"
    if raw.endswith("-high"):
        return "Deep"
    return "Balanced"


def _read_non_secret_env_keys(env_path: Path, keys: Iterable[str]) -> dict[str, str]:
    """Read only explicitly requested non-secret keys from an ``.env`` file."""
    wanted = {k.strip() for k in keys if k and k.strip()}
    if not wanted or not env_path.is_file():
        return {}
    found: dict[str, str] = {}
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            key, raw_val = line.split("=", 1)
            key = key.strip()
            if key not in wanted or not _ENV_KEY_RE.match(key):
                continue
            val = raw_val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
                val = val[1:-1]
            found[key] = val.strip()
    except OSError:
        return {}
    return found


def _csv_emails(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    return frozenset(item.strip().lower() for item in raw.split(",") if item.strip())


def _extract_domain_from_wake(wake_origin: str) -> tuple[str, str, str] | None:
    """Return ``(scheme, base_domain, port_suffix)`` from ``https://wake.<domain>[:port]``."""
    clean = (wake_origin or "").strip().rstrip("/")
    if not clean:
        return None
    parsed = urlsplit(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    if not host.startswith("wake."):
        return None
    domain = host[len("wake.") :]
    if not domain or "." not in domain:
        return None
    port_suffix = f":{parsed.port}" if parsed.port else ""
    return parsed.scheme, domain, port_suffix


def _clean_base_domain(base_domain: str) -> str:
    raw = (base_domain or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        parsed = urlsplit(raw)
        raw = parsed.hostname or ""
    raw = raw.strip().strip("/").lstrip(".").lower()
    if raw.startswith("wake."):
        raw = raw[len("wake.") :]
    return raw


def derive_suite_app_url(
    app_info: Mapping[str, Any] | str,
    *,
    wake_origin: str = "",
    base_domain: str = "",
    root_dir: Path | str | None = None,
) -> str:
    """Derive a suite app URL for either domain/wake mode or local ``127.0.0.1`` mode.

    - When ``base_domain`` is given (or derivable by stripping ``wake.`` from
      ``wake_origin``), returns ``https://<subdomain>.<base_domain>`` using the
      catalog's actual ``subdomain`` (never assuming ``subdomain == key``).
    - Otherwise (local mode), reads effective ``<port_env>`` from the target app's
      ``.env`` when present (falling back to ``app_info["port"]``) and returns
      ``http://127.0.0.1:<port>``.
    """
    info: Mapping[str, Any]
    if isinstance(app_info, str):
        key = app_info.strip().lower()
        catalog_map = {a["key"]: a for a in load_catalog_suite_apps(root_dir)}
        info = catalog_map.get(key) or {"key": key, "subdomain": key}
    else:
        info = app_info

    subdomain = str(info.get("subdomain") or info.get("key") or "").strip().lower()
    if not _APP_KEY_RE.match(subdomain):
        return ""

    clean_domain = _clean_base_domain(base_domain)
    if clean_domain:
        return f"https://{subdomain}.{clean_domain}"

    wake_parts = _extract_domain_from_wake(wake_origin)
    if wake_parts is not None:
        scheme, domain, port_suffix = wake_parts
        return f"{scheme}://{subdomain}.{domain}{port_suffix}"

    # Local mode: resolve effective port from target app's .env if present, else catalog port.
    port = _parse_port(info.get("port"))
    app_rel_path = str(info.get("path") or "").strip()
    port_env = str(info.get("port_env") or "").strip()
    if app_rel_path and port_env:
        resolved_root = (
            Path(root_dir).expanduser().resolve()
            if root_dir is not None
            else (find_monorepo_root(Path.cwd()) or find_monorepo_root(Path(__file__)))
        )
        if resolved_root is not None:
            env_vals = _read_non_secret_env_keys(resolved_root / app_rel_path / ".env", (port_env,))
            env_port = _parse_port(env_vals.get(port_env))
            if env_port is not None:
                port = env_port

    if port is None:
        fallback_meta = _FALLBACK_APP_META.get(str(info.get("key") or "").strip().lower())
        if fallback_meta:
            port = _parse_port(fallback_meta.get("port"))

    return f"http://127.0.0.1:{port}" if port is not None else ""


def _resolve_allowlist_dir(allowlist_dir: Path | str | None) -> Path | None:
    if not allowlist_dir:
        return None
    p = Path(allowlist_dir).expanduser()
    if p.suffix.lower() == ".json" and not p.is_dir():
        return p.parent
    return p


def _portal_managed_dir(directory: Path) -> bool:
    # The systemd service uses the standard path. Custom sync directories
    # carry a durable marker, or just the validator on pre-marker installs.
    return (
        directory.is_relative_to("/var/lib/wake-hub")
        or (directory / ".wake-hub").is_file()
        or (directory / ".etag").is_file()
    )


def get_suite_apps_for_user(
    email: str,
    current_app_key: str,
    *,
    allowlist_dir: Path | str | None = None,
    wake_origin: str = "",
    base_domain: str = "",
    root_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Return ordered suite app switcher entries visible to ``email``.

    In allowlist mode, scans ``<allowlist_dir>/<key>.json`` and returns only apps
    where ``email`` appears in ``admins`` or ``members``.
    In local mode (no allowlist dir or no allowlist JSON files), scans configured
    sibling apps' ``.env`` files for ``ADMIN_EMAILS`` / ``MEMBER_EMAILS`` /
    ``DEV_BYPASS_EMAIL`` (and app-specific ``<PREFIX>_DEV_BYPASS_EMAIL``).
    """
    norm_email = (email or "").strip().lower()
    cur_key = (current_app_key or "").strip().lower()
    if not norm_email:
        return []

    catalog_apps = load_catalog_suite_apps(root_dir)
    catalog_by_key = {a["key"]: a for a in catalog_apps}
    catalog_order = {a["key"]: idx for idx, a in enumerate(catalog_apps)}

    al_dir = _resolve_allowlist_dir(allowlist_dir)
    allowlist_files: list[Path] = []
    if al_dir is not None and al_dir.is_dir():
        try:
            allowlist_files = sorted(
                p for p in al_dir.glob("*.json") if not p.name.startswith(".") and p.is_file()
            )
        except OSError:
            allowlist_files = []

    results: list[tuple[tuple[int, str], dict[str, Any]]] = []

    if allowlist_files or (al_dir is not None and _portal_managed_dir(al_dir)):
        for path in allowlist_files:
            key = path.stem.lower()
            if not _APP_KEY_RE.match(key):
                continue
            doc = _read_cached_allowlist_json(path)
            if doc is None:
                continue
            admins = {str(e).strip().lower() for e in (doc.get("admins") or []) if str(e).strip()}
            members = {str(e).strip().lower() for e in (doc.get("members") or []) if str(e).strip()}
            if norm_email not in admins and norm_email not in members:
                continue
            role = "admin" if norm_email in admins else "member"

            info = catalog_by_key.get(key)
            if info is None:
                fb = _FALLBACK_APP_META.get(key) or {}
                info = {
                    "key": key,
                    "name": fb.get("name") or key.replace("-", " ").title(),
                    "accent_light": fb.get("accent_light") or "#5c626b",
                    "accent_dark": fb.get("accent_dark") or "#9aa3b2",
                    "subdomain": fb.get("subdomain") or key,
                    "port": fb.get("port"),
                    "port_env": "",
                    "path": "",
                }

            url = derive_suite_app_url(
                info,
                wake_origin=wake_origin,
                base_domain=base_domain,
                root_dir=root_dir,
            )
            if not url:
                continue

            order_rank = catalog_order.get(
                key,
                (_FALLBACK_APP_META.get(key) or {}).get("order", 999),
            )
            accent_light = str(info.get("accent_light") or "#5c626b")
            accent_dark = str(info.get("accent_dark") or "#9aa3b2")
            # Wake Hub display name (synced into the allowlist JSON) wins over the catalog name.
            hub_name = " ".join(str(doc.get("name") or "").split())[:80]
            results.append(
                (
                    (order_rank, key),
                    {
                        "key": key,
                        "name": hub_name or str(info.get("name") or key.replace("-", " ").title()),
                        "url": url,
                        "accent": accent_light,
                        "accent_dark": accent_dark,
                        "color_light": accent_light,
                        "color_dark": accent_dark,
                        "current": key == cur_key,
                        "role": role,
                    },
                )
            )
    else:
        # Local mode fallback: check configured sibling apps' .env files.
        resolved_root = (
            Path(root_dir).expanduser().resolve()
            if root_dir is not None
            else (find_monorepo_root(Path.cwd()) or find_monorepo_root(Path(__file__)))
        )
        if resolved_root is None:
            return []

        for idx, info in enumerate(catalog_apps):
            app_rel_path = info.get("path") or ""
            if not app_rel_path:
                continue
            env_path = resolved_root / app_rel_path / ".env"
            if not env_path.is_file():
                continue

            dev_env = str(info.get("dev_bypass_env") or "").strip()
            wanted = ["ADMIN_EMAILS", "MEMBER_EMAILS", "DEV_BYPASS_EMAIL"]
            if dev_env:
                wanted.append(dev_env)
            env_vals = _read_non_secret_env_keys(env_path, wanted)

            admins = _csv_emails(env_vals.get("ADMIN_EMAILS"))
            members = _csv_emails(env_vals.get("MEMBER_EMAILS"))
            bypass_emails = {
                e
                for e in (
                    (env_vals.get("DEV_BYPASS_EMAIL") or "").strip().lower(),
                    (env_vals.get(dev_env) or "").strip().lower() if dev_env else "",
                )
                if e
            }
            if norm_email in admins or norm_email in bypass_emails:
                role = "admin"
            elif norm_email in members:
                role = "member"
            else:
                continue

            url = derive_suite_app_url(
                info,
                wake_origin=wake_origin,
                base_domain=base_domain,
                root_dir=resolved_root,
            )
            if not url:
                continue

            accent_light = str(info.get("accent_light") or "#5c626b")
            accent_dark = str(info.get("accent_dark") or "#9aa3b2")
            key = info["key"]
            results.append(
                (
                    (idx, key),
                    {
                        "key": key,
                        "name": str(info.get("name") or key.replace("-", " ").title()),
                        "url": url,
                        "accent": accent_light,
                        "accent_dark": accent_dark,
                        "color_light": accent_light,
                        "color_dark": accent_dark,
                        "current": key == cur_key,
                        "role": role,
                    },
                )
            )

    results.sort(key=lambda pair: pair[0])
    return [item for _, item in results]


def build_suite_switcher_payload(
    email: str,
    current_app_key: str,
    *,
    allowlist_file: Path | str | None = None,
    allowlist_dir: Path | str | None = None,
    wake_origin: str = "",
    base_domain: str = "",
    root_dir: Path | str | None = None,
    user_role: str = "",
    actor_email: str = "",
    sample_role: str = "",
) -> dict[str, Any]:
    """Build the standard ``{"suite_apps", "wake_origin", "is_admin"}`` response object."""
    effective_dir = allowlist_dir if allowlist_dir is not None else allowlist_file
    lookup_email = (actor_email or email or "").strip().lower()
    apps = get_suite_apps_for_user(
        lookup_email,
        current_app_key,
        allowlist_dir=effective_dir,
        wake_origin=wake_origin,
        base_domain=base_domain,
        root_dir=root_dir,
    )
    clean_sample_role = (sample_role or "").strip().lower()
    if clean_sample_role in {"admin", "member"}:
        is_admin = clean_sample_role == "admin"
    else:
        is_admin = any(a.get("role") == "admin" for a in apps) or (user_role or "").strip().lower() == "admin"
    return {
        "suite_apps": apps,
        "wake_origin": (wake_origin or "").strip().rstrip("/"),
        "is_admin": is_admin,
    }


@dataclass(frozen=True)
class AllowlistPolicy:
    admins: frozenset[str]
    members: frozenset[str]
    limits: dict[str, int | float]
    model_defaults: dict[str, str]
    legacy_models: dict[str, str]


class AllowlistPolicyCache:
    """Thread-safe, mtime+size-cached loader for per-app allowlist JSON policies.

    Parses ``admins``, ``members``, ``limits``, canonical ``model_defaults``
    (``admin_chat``, ``admin_heavy``, ``member_chat``, ``member_heavy``), and
    falls back cleanly to legacy ``models`` blocks (``admin_default_model``,
    ``member_default_model``, etc.) and configured env fallbacks.
    """

    _CANONICAL_MODEL_KEYS = frozenset({"admin_chat", "admin_heavy", "member_chat", "member_heavy"})
    _LEGACY_MODEL_KEYS = frozenset(
        {
            "admin_default_model",
            "admin_default_effort",
            "member_default_model",
            "member_default_effort",
        }
    )

    def __init__(
        self,
        allowlist_file: Path | str | None = None,
        *,
        fallback_admins: Iterable[str] = (),
        fallback_members: Iterable[str] = (),
        fallback_limits: Mapping[str, int | float] | None = None,
        fallback_model_defaults: Mapping[str, str] | None = None,
        admin_auth_mode: str = "antigravity",
    ) -> None:
        self.allowlist_file = Path(allowlist_file).expanduser() if allowlist_file else None
        self.fallback_admins = frozenset(str(e).strip().lower() for e in fallback_admins if str(e).strip())
        self.fallback_members = (
            frozenset(str(e).strip().lower() for e in fallback_members if str(e).strip())
            - self.fallback_admins
        )
        self.fallback_limits: dict[str, int | float] = dict(fallback_limits or {})
        self.fallback_model_defaults: dict[str, str] = {
            str(k): str(v).strip() for k, v in (fallback_model_defaults or {}).items() if str(v or "").strip()
        }
        self.admin_auth_mode = (admin_auth_mode or "antigravity").strip().lower()

        self._lock = threading.Lock()
        self._mtime_ns: int | None = None
        self._size: int | None = None
        self._cached: AllowlistPolicy | None = None

    def _fallback_policy(self) -> AllowlistPolicy:
        if self.allowlist_file is not None and _portal_managed_dir(self.allowlist_file.parent):
            # Missing or unreadable portal policy must not revive installer roles.
            return AllowlistPolicy(frozenset(), frozenset(), {}, {}, {})
        return AllowlistPolicy(
            admins=self.fallback_admins,
            members=self.fallback_members,
            limits={},
            model_defaults={},
            legacy_models={},
        )

    def get_policy(self) -> AllowlistPolicy:
        if self.allowlist_file is None:
            return self._fallback_policy()

        with self._lock:
            try:
                st = self.allowlist_file.stat()
            except FileNotFoundError:
                logger.warning("Allowlist file %s missing.", self.allowlist_file)
                self._cached = None
                self._mtime_ns = None
                self._size = None
                return self._fallback_policy()
            except OSError as exc:
                logger.warning("Allowlist file %s unavailable: %s", self.allowlist_file, exc)
                return self._cached if self._cached is not None else self._fallback_policy()

            if (
                self._cached is not None
                and self._mtime_ns == st.st_mtime_ns
                and self._size == st.st_size
            ):
                return self._cached

            try:
                raw = json.loads(self.allowlist_file.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise TypeError("Allowlist JSON root must be an object.")
                raw_admins = raw.get("admins", [])
                raw_members = raw.get("members", [])
                if not isinstance(raw_admins, list) or not isinstance(raw_members, list):
                    raise TypeError("Allowlist JSON 'admins' and 'members' must be lists.")

                admins = frozenset(str(e).strip().lower() for e in raw_admins if str(e).strip())
                members = (
                    frozenset(str(e).strip().lower() for e in raw_members if str(e).strip()) - admins
                )

                raw_limits = raw.get("limits") if isinstance(raw.get("limits"), dict) else {}
                limits: dict[str, int | float] = {}
                for k in ("member_monthly_token_limit", "app_monthly_token_limit"):
                    if k in raw_limits and raw_limits[k] not in (None, ""):
                        limits[k] = max(0, int(raw_limits[k]))
                for k in ("member_monthly_usd_limit", "app_monthly_usd_limit"):
                    if k in raw_limits and raw_limits[k] not in (None, ""):
                        limits[k] = max(0.0, float(raw_limits[k]))

                raw_defaults = (
                    raw.get("model_defaults") if isinstance(raw.get("model_defaults"), dict) else {}
                )
                raw_legacy = raw.get("models") if isinstance(raw.get("models"), dict) else {}

                model_defaults: dict[str, str] = {}
                # Legacy models block can supply canonical keys as a lower-precedence fallback.
                for k in self._CANONICAL_MODEL_KEYS:
                    if str(raw_legacy.get(k) or "").strip():
                        model_defaults[k] = str(raw_legacy[k]).strip()
                # Canonical model_defaults block always wins.
                for k in self._CANONICAL_MODEL_KEYS:
                    if str(raw_defaults.get(k) or "").strip():
                        model_defaults[k] = str(raw_defaults[k]).strip()

                legacy_models: dict[str, str] = {
                    k: str(raw_legacy[k]).strip()
                    for k in self._LEGACY_MODEL_KEYS
                    if str(raw_legacy.get(k) or "").strip()
                }
            except (OSError, ValueError, TypeError) as exc:
                logger.warning("Failed to parse allowlist file %s: %s", self.allowlist_file, exc)
                return self._cached if self._cached is not None else self._fallback_policy()

            policy = AllowlistPolicy(
                admins=admins,
                members=members,
                limits=limits,
                model_defaults=model_defaults,
                legacy_models=legacy_models,
            )
            self._mtime_ns = st.st_mtime_ns
            self._size = st.st_size
            self._cached = policy
            return policy

    def effective_policy(
        self,
    ) -> tuple[frozenset[str], frozenset[str], dict[str, int | float], dict[str, str]]:
        p = self.get_policy()
        combined_models = {**p.legacy_models, **p.model_defaults}
        return p.admins, p.members, dict(p.limits), combined_models

    def effective_allowlists(self) -> tuple[frozenset[str], frozenset[str]]:
        p = self.get_policy()
        return p.admins, p.members

    def role_for_email(self, email: str) -> str | None:
        norm = (email or "").strip().lower()
        if not norm:
            return None
        admins, members = self.effective_allowlists()
        if norm in admins:
            return "admin"
        if norm in members:
            return "member"
        return None

    def effective_limits(self) -> dict[str, int | float]:
        p = self.get_policy()
        return {
            "member_monthly_token_limit": int(
                p.limits.get(
                    "member_monthly_token_limit",
                    self.fallback_limits.get("member_monthly_token_limit", 0),
                )
            ),
            "member_monthly_usd_limit": float(
                p.limits.get(
                    "member_monthly_usd_limit",
                    self.fallback_limits.get("member_monthly_usd_limit", 0.0),
                )
            ),
            "app_monthly_token_limit": int(
                p.limits.get(
                    "app_monthly_token_limit",
                    self.fallback_limits.get("app_monthly_token_limit", 0),
                )
            ),
            "app_monthly_usd_limit": float(
                p.limits.get(
                    "app_monthly_usd_limit",
                    self.fallback_limits.get("app_monthly_usd_limit", 0.0),
                )
            ),
        }

    def effective_model_defaults(self) -> dict[str, str]:
        p = self.get_policy()
        fb = self.fallback_model_defaults
        legacy_admin = p.legacy_models.get("admin_default_model") or fb.get("admin_default_model") or ""
        legacy_member = p.legacy_models.get("member_default_model") or fb.get("member_default_model") or ""
        return {
            "admin_chat": (
                p.model_defaults.get("admin_chat")
                or fb.get("admin_chat")
                or legacy_admin
                or DEFAULT_MODEL_DEFAULTS["admin_chat"]
            ),
            "admin_heavy": (
                p.model_defaults.get("admin_heavy")
                or fb.get("admin_heavy")
                or legacy_admin
                or DEFAULT_MODEL_DEFAULTS["admin_heavy"]
            ),
            "member_chat": (
                p.model_defaults.get("member_chat")
                or fb.get("member_chat")
                or legacy_member
                or DEFAULT_MODEL_DEFAULTS["member_chat"]
            ),
            "member_heavy": (
                p.model_defaults.get("member_heavy")
                or fb.get("member_heavy")
                or legacy_member
                or DEFAULT_MODEL_DEFAULTS["member_heavy"]
            ),
        }

    def resolve_auto_model(
        self,
        role: str,
        requested: str = "",
        heavy: bool = False,
        *,
        admin_auth_mode: str | None = None,
        tier: str = "auto",
    ) -> str:
        """Resolve an effective model name for ``role``, optional ``requested`` override, and ``tier``."""
        req = (requested or "").strip()
        if req and req.lower() not in {"auto", "default"}:
            return req

        defaults = self.effective_model_defaults()
        mode = (admin_auth_mode if admin_auth_mode is not None else self.admin_auth_mode).strip().lower()
        is_admin_sub = (role or "").strip().lower() == "admin" and mode not in {
            "api_key",
            "api-key",
            "gemini",
        }
        clean_tier = (tier or "auto").strip().lower()
        if clean_tier == "fast":
            return "gemini-helium-low"
        if clean_tier == "balanced":
            return defaults["admin_chat"] if is_admin_sub else defaults["member_chat"]
        if clean_tier == "deep":
            return defaults["admin_heavy"] if is_admin_sub else defaults["member_heavy"]

        if is_admin_sub:
            return defaults["admin_heavy"] if heavy else defaults["admin_chat"]
        return defaults["member_heavy"] if heavy else defaults["member_chat"]


def validate_https_runtime(
    app_secret_key: str,
    secure_cookies: bool,
    dev_bypass_email: str,
    *,
    weak_secrets: Iterable[str] = WEAK_APP_SECRETS,
    min_secret_length: int = 24,
    dev_bypass_env_name: str = "DEV_BYPASS_EMAIL",
) -> None:
    """Refuse to start on HTTPS with weak/short secrets or active dev-bypass auth."""
    if not secure_cookies:
        return

    secret = (app_secret_key or "").strip()
    weak_norm = {str(item).strip().lower() for item in weak_secrets}
    if not secret or secret.lower() in weak_norm or len(secret) < min_secret_length:
        raise RuntimeError(
            "Refusing to start on HTTPS with a missing, weak, or short APP_SECRET_KEY "
            f"(minimum {min_secret_length} chars). "
            'Generate one with: python3 -c "import secrets; print(secrets.token_hex(32))"'
        )

    if (dev_bypass_email or "").strip():
        raise RuntimeError(
            f"Refusing to start on HTTPS with {dev_bypass_env_name} enabled. "
            f"Remove {dev_bypass_env_name} from .env before serving over HTTPS."
        )


def default_activity_file(runtime_dir: str) -> Path:
    """Return a cross-platform default activity heartbeat path (XDG_RUNTIME_DIR or /run)."""
    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if xdg:
        return Path(xdg) / runtime_dir / "last-active"
    return Path("/run") / runtime_dir / "last-active"


def _touch_path_quiet(path: Path) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=True)
        return True
    except OSError:
        return False


def touch_activity(
    activity_file: Path | str | None,
    *,
    data_dir: Path | str | None = None,
) -> bool:
    """Touch the runtime idle-tracker heartbeat file and optional ``data_dir/.last-active``.

    Never raises on permission or filesystem errors.
    """
    touched = False
    if activity_file is not None and str(activity_file).strip():
        primary = Path(activity_file).expanduser()
        if _touch_path_quiet(primary):
            touched = True
        else:
            # If /run/<app>/last-active isn't writable in rootless mode, fall back to XDG_RUNTIME_DIR.
            xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
            if xdg and str(primary).startswith("/run/"):
                rel = primary.relative_to("/run")
                if _touch_path_quiet(Path(xdg) / rel):
                    touched = True

    if data_dir is not None and str(data_dir).strip():
        marker = Path(data_dir).expanduser() / ".last-active"
        if _touch_path_quiet(marker):
            touched = True

    return touched


def parse_csv_emails(raw: str | None) -> frozenset[str]:
    """Parse a comma-separated email env string into a normalized lowercase frozenset."""
    if not raw:
        return frozenset()
    return frozenset(item.strip().lower() for item in raw.split(",") if item.strip())


def _parse_csv_hosts(*raw_values: str | None) -> tuple[str, ...]:
    """Parse one or more comma-separated host allowlist strings into a deduplicated tuple."""
    hosts: list[str] = []
    seen: set[str] = set()
    for raw in raw_values:
        if not raw:
            continue
        for item in raw.split(","):
            clean = item.strip().lower().rstrip(".")
            if clean and clean not in seen:
                seen.add(clean)
                hosts.append(clean)
    return tuple(hosts)


def _safe_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _safe_float_env(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class BaseToolboxSettings:
    """Canonical base settings dataclass shared by Personal Toolbox web apps.

    Apps can use ``BaseToolboxSettings`` directly or subclass it to add app-specific
    fields (e.g., ``google_places_api_key``, ``tiingo_api_key``) while inheriting
    standard allowlist caching, HTTPS safety checks, model routing, and Suite Switcher
    payload construction.
    """

    app_key: str
    app_name: str
    tagline: str
    origin: str
    port: int
    app_secret_key: str
    google_oauth_client_id: str
    admin_emails: frozenset[str]
    member_emails: frozenset[str]
    allowlist_file: Path | None
    wake_origin: str
    base_domain: str
    dev_bypass_email: str
    data_dir: Path
    db_path: Path
    activity_file: Path
    env_prefix: str = ""
    gemini_api_key: str = ""
    internal_context_token: str = ""
    admin_gemini_dir: Path | None = None
    agent_image: str = "study-agent:latest"
    sandbox_network: str = "study_sandbox_net"
    admin_auth_mode: str = "antigravity"
    admin_default_model: str = "auto"
    admin_default_effort: str = "high"
    member_default_model: str = "auto"
    member_default_effort: str = "high"
    member_monthly_token_limit: int = 0
    member_monthly_usd_limit: float = 0.0
    app_monthly_token_limit: int = 0
    app_monthly_usd_limit: float = 0.0
    sentry_backend_dsn: str = ""
    sentry_environment: str = "development"
    sentry_release: str = ""
    sandbox_egress: str = ""
    restricted_network: str = ""
    egress_allow_hosts: tuple[str, ...] = ()
    push_worker_url: str = ""
    push_api_token: str = ""
    vapid_public_key: str = ""
    share_worker_url: str = ""
    share_public_origin: str = ""
    share_api_token: str = ""
    memory_bridge_url: str = ""
    memory_bridge_token: str = ""
    suite_prefs_db: Path | None = None
    _policy_cache: AllowlistPolicyCache = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        resolved_prefs_db = (
            Path(self.suite_prefs_db).expanduser()
            if self.suite_prefs_db is not None
            else resolve_suite_prefs_db_path(self.data_dir)
        )
        object.__setattr__(self, "suite_prefs_db", resolved_prefs_db)
        cache = AllowlistPolicyCache(
            self.allowlist_file,
            fallback_admins=self.admin_emails,
            fallback_members=self.member_emails,
            fallback_limits={
                "member_monthly_token_limit": self.member_monthly_token_limit,
                "member_monthly_usd_limit": self.member_monthly_usd_limit,
                "app_monthly_token_limit": self.app_monthly_token_limit,
                "app_monthly_usd_limit": self.app_monthly_usd_limit,
            },
            admin_auth_mode=self.admin_auth_mode,
        )
        object.__setattr__(self, "_policy_cache", cache)

    @property
    def users_dir(self) -> Path:
        return self.data_dir / "users"

    @property
    def secure_cookies(self) -> bool:
        return self.origin.startswith("https://")

    @property
    def effective_push_worker_url(self) -> str:
        raw = (self.push_worker_url or "").strip().rstrip("/")
        if raw:
            return raw
        if (self.origin or "").strip().startswith("https://"):
            return self.origin.strip().rstrip("/")
        return ""

    @property
    def push_configured(self) -> bool:
        return bool(
            self.effective_push_worker_url
            and (self.push_api_token or "").strip()
            and (self.vapid_public_key or "").strip()
        )

    @property
    def effective_share_public_origin(self) -> str:
        raw = (self.share_public_origin or "").strip().rstrip("/")
        if raw:
            return raw
        clean_domain = _clean_base_domain(self.base_domain)
        if clean_domain:
            return f"https://public.{clean_domain}"
        wake_parts = _extract_domain_from_wake(self.wake_origin)
        if wake_parts is not None:
            scheme, domain, port_suffix = wake_parts
            return f"{scheme}://public.{domain}{port_suffix}"
        return ""

    @property
    def effective_share_worker_url(self) -> str:
        raw = (self.share_worker_url or "").strip().rstrip("/")
        if raw:
            return raw
        pub = self.effective_share_public_origin
        if pub.startswith(("https://", "http://")):
            return pub
        if (self.origin or "").strip().startswith("https://"):
            return self.origin.strip().rstrip("/")
        return ""

    @property
    def share_configured(self) -> bool:
        return bool(
            self.effective_share_worker_url
            and self.effective_share_public_origin
            and (self.share_api_token or "").strip()
        )

    @property
    def memory_configured(self) -> bool:
        return bool(
            (self.memory_bridge_url or "").strip() and (self.memory_bridge_token or "").strip()
        )

    @property
    def effective_memory_origin(self) -> str:
        clean_domain = _clean_base_domain(self.base_domain)
        if clean_domain:
            return f"https://memory.{clean_domain}"
        wake_parts = _extract_domain_from_wake(self.wake_origin)
        if wake_parts is not None:
            scheme, domain, port_suffix = wake_parts
            return f"{scheme}://memory.{domain}{port_suffix}"
        from toolbox_core.bridges import derive_bridge_base_url

        return derive_bridge_base_url(self.memory_bridge_url)

    def resolve_suite_prefs_db(self) -> Path:
        if self.suite_prefs_db is not None:
            return Path(self.suite_prefs_db).expanduser()
        return resolve_suite_prefs_db_path(self.data_dir)

    def user_workspace_dir(self, user_id: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(user_id))[:80] or "user"
        path = self.users_dir / safe / "workspace"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def validate_runtime(self) -> None:
        prefix = (self.env_prefix or self.app_key.upper().replace("-", "_")).strip()
        validate_https_runtime(
            self.app_secret_key,
            self.secure_cookies,
            self.dev_bypass_email,
            dev_bypass_env_name=f"{prefix}_DEV_BYPASS_EMAIL" if prefix else "DEV_BYPASS_EMAIL",
        )

    def build_policy_cache(self) -> AllowlistPolicyCache:
        return self._policy_cache

    def role_for_email(self, email: str) -> str | None:
        return self._policy_cache.role_for_email(email)

    def is_super_admin(self, email: str) -> bool:
        from toolbox_core.sample_workspace import load_super_admins

        norm = (email or "").strip().lower()
        return bool(norm and norm in load_super_admins(self))

    def effective_limits(self) -> dict[str, int | float]:
        return self._policy_cache.effective_limits()

    def resolve_auto_model(
        self,
        role: str,
        workflow: str = "chat",
        requested: str = "",
        *,
        tier: str = "auto",
    ) -> str:
        return self._policy_cache.resolve_auto_model(
            role,
            requested=requested,
            heavy=(workflow != "chat"),
            tier=tier,
        )

    def suite_payload(self, email: str, user_role: str) -> dict[str, Any]:
        return build_suite_switcher_payload(
            email,
            self.app_key,
            allowlist_file=self.allowlist_file,
            wake_origin=self.wake_origin,
            base_domain=self.base_domain,
            user_role=user_role,
        )


def load_base_settings_kwargs(
    app_key: str,
    app_name: str,
    tagline: str,
    env_prefix: str,
    default_port: int,
    *,
    app_dir: Path | str | None = None,
    default_admin_auth_mode: str = "antigravity",
    default_db_filename: str | None = None,
    ensure_data_dir: bool = False,
) -> dict[str, Any]:
    """Load standard Personal Toolbox env vars into kwargs for ``BaseToolboxSettings`` (or a subclass)."""
    base_dir = Path(app_dir).expanduser().resolve() if app_dir is not None else Path.cwd().resolve()
    env_file = base_dir / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)

    prefix = env_prefix.strip().upper()
    port = _safe_int_env(f"{prefix}_PORT", int(default_port))
    origin = os.environ.get(f"{prefix}_ORIGIN", f"http://127.0.0.1:{port}").strip().rstrip("/")

    data_dir = Path(
        os.environ.get(f"{prefix}_DATA_DIR")
        or os.environ.get("DATA_DIR")
        or str(base_dir / "data")
    ).expanduser()
    if ensure_data_dir:
        data_dir.mkdir(parents=True, exist_ok=True)

    db_name = default_db_filename or f"{app_key}.db"
    db_path = Path(
        os.environ.get(f"{prefix}_DB_PATH")
        or os.environ.get("DB_PATH")
        or str(data_dir / db_name)
    ).expanduser()

    al_raw = os.environ.get("ALLOWLIST_FILE", "").strip()
    allowlist_file = Path(al_raw).expanduser() if al_raw else None

    act_raw = os.environ.get(f"{prefix}_ACTIVITY_FILE", "").strip()
    activity_file = Path(act_raw).expanduser() if act_raw else default_activity_file(app_key)

    dev_bypass = (
        os.environ.get(f"{prefix}_DEV_BYPASS_EMAIL")
        or os.environ.get("DEV_BYPASS_EMAIL")
        or ""
    ).strip().lower()

    raw_admin_auth = os.environ.get("ADMIN_AUTH_MODE", default_admin_auth_mode).strip().lower()
    admin_auth_mode = "api_key" if raw_admin_auth in {"api_key", "api-key", "gemini"} else "antigravity"

    admin_gemini_raw = os.environ.get("ADMIN_GEMINI_DIR", "").strip()
    if admin_gemini_raw:
        admin_gemini_dir: Path | None = Path(admin_gemini_raw).expanduser()
    elif admin_auth_mode == "antigravity":
        admin_gemini_dir = Path.home() / ".gemini"
    else:
        admin_gemini_dir = None

    from toolbox_core.sandbox import resolve_egress_mode

    sandbox_egress = resolve_egress_mode(None, app_key=app_key, env_prefix=prefix)
    restricted_network = (
        os.environ.get(f"{prefix}_SANDBOX_RESTRICTED_NETWORK", "").strip()
        or os.environ.get("TOOLBOX_SANDBOX_RESTRICTED_NETWORK", "").strip()
    )
    egress_allow_hosts = _parse_csv_hosts(
        os.environ.get("TOOLBOX_EGRESS_ALLOW_HOSTS"),
        os.environ.get(f"{prefix}_EGRESS_ALLOW_HOSTS"),
    )

    return {
        "app_key": app_key,
        "app_name": app_name,
        "tagline": tagline,
        "env_prefix": prefix,
        "origin": origin,
        "port": port,
        "app_secret_key": os.environ.get("APP_SECRET_KEY", "dev-insecure-change-me").strip(),
        "google_oauth_client_id": os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip(),
        "admin_emails": parse_csv_emails(os.environ.get("ADMIN_EMAILS")),
        "member_emails": parse_csv_emails(os.environ.get("MEMBER_EMAILS")),
        "allowlist_file": allowlist_file,
        "wake_origin": os.environ.get("WAKE_ORIGIN", "").strip().rstrip("/"),
        "base_domain": os.environ.get("BASE_DOMAIN", "").strip().lower(),
        "dev_bypass_email": dev_bypass,
        "data_dir": data_dir,
        "db_path": db_path,
        "activity_file": activity_file,
        "gemini_api_key": os.environ.get("GEMINI_API_KEY", "").strip(),
        "internal_context_token": os.environ.get("INTERNAL_CONTEXT_TOKEN", "").strip(),
        "admin_gemini_dir": admin_gemini_dir,
        "agent_image": os.environ.get(f"{prefix}_AGENT_IMAGE", "study-agent:latest").strip()
        or "study-agent:latest",
        "sandbox_network": os.environ.get(f"{prefix}_SANDBOX_NETWORK", "study_sandbox_net").strip()
        or "study_sandbox_net",
        "sandbox_egress": sandbox_egress,
        "restricted_network": restricted_network,
        "egress_allow_hosts": egress_allow_hosts,
        "admin_auth_mode": admin_auth_mode,
        "admin_default_model": os.environ.get("ADMIN_DEFAULT_MODEL", "auto").strip() or "auto",
        "admin_default_effort": os.environ.get("ADMIN_DEFAULT_EFFORT", "high").strip() or "high",
        "member_default_model": os.environ.get("MEMBER_DEFAULT_MODEL", "auto").strip() or "auto",
        "member_default_effort": os.environ.get("MEMBER_DEFAULT_EFFORT", "high").strip() or "high",
        "member_monthly_token_limit": _safe_int_env("MEMBER_MONTHLY_TOKEN_LIMIT", 0),
        "member_monthly_usd_limit": _safe_float_env("MEMBER_MONTHLY_USD_LIMIT", 0.0),
        "app_monthly_token_limit": _safe_int_env("APP_MONTHLY_TOKEN_LIMIT", 0),
        "app_monthly_usd_limit": _safe_float_env("APP_MONTHLY_USD_LIMIT", 0.0),
        "sentry_backend_dsn": os.environ.get("SENTRY_BACKEND_DSN", "").strip(),
        "sentry_environment": os.environ.get("SENTRY_ENVIRONMENT", "development").strip(),
        "push_worker_url": os.environ.get("PUSH_WORKER_URL", "").strip().rstrip("/"),
        "push_api_token": os.environ.get("PUSH_API_TOKEN", "").strip(),
        "vapid_public_key": os.environ.get("VAPID_PUBLIC_KEY", "").strip(),
        "share_worker_url": os.environ.get("SHARE_WORKER_URL", "").strip().rstrip("/"),
        "share_public_origin": os.environ.get("SHARE_PUBLIC_ORIGIN", "").strip().rstrip("/"),
        "share_api_token": os.environ.get("SHARE_API_TOKEN", "").strip(),
        "memory_bridge_url": os.environ.get("MEMORY_BRIDGE_URL", "").strip().rstrip("/"),
        "memory_bridge_token": os.environ.get("MEMORY_BRIDGE_TOKEN", "").strip(),
        "suite_prefs_db": resolve_suite_prefs_db_path(data_dir),
    }


def load_base_settings(
    app_key: str,
    app_name: str,
    tagline: str,
    env_prefix: str,
    default_port: int,
    *,
    app_dir: Path | str | None = None,
    default_admin_auth_mode: str = "antigravity",
    default_db_filename: str | None = None,
    ensure_data_dir: bool = False,
) -> BaseToolboxSettings:
    """Convenience wrapper returning a ``BaseToolboxSettings`` instance directly."""
    return BaseToolboxSettings(
        **load_base_settings_kwargs(
            app_key,
            app_name,
            tagline,
            env_prefix,
            default_port,
            app_dir=app_dir,
            default_admin_auth_mode=default_admin_auth_mode,
            default_db_filename=default_db_filename,
            ensure_data_dir=ensure_data_dir,
        )
    )


def check_usage_budget(
    settings: Any,
    user: Mapping[str, Any],
    get_monthly_usage: Callable[[str | None], Mapping[str, Any]],
) -> None:
    """Raise HTTP 429 when monthly app or non-admin member token/USD limits are reached."""
    from fastapi import HTTPException

    limits = (
        settings.effective_limits()
        if hasattr(settings, "effective_limits")
        else settings.build_policy_cache().effective_limits()
    )
    app_tok_lim = int(limits.get("app_monthly_token_limit") or 0)
    app_usd_lim = float(limits.get("app_monthly_usd_limit") or 0.0)
    if app_tok_lim > 0 or app_usd_lim > 0.0:
        app_u = get_monthly_usage(None)
        if app_tok_lim > 0 and int(app_u.get("total_tokens") or 0) >= app_tok_lim:
            raise HTTPException(status_code=429, detail="Monthly app AI token limit reached.")
        if app_usd_lim > 0.0 and float(app_u.get("cost_usd") or 0.0) >= app_usd_lim:
            raise HTTPException(status_code=429, detail="Monthly app AI spend limit reached.")

    if str(user.get("role") or "") != "admin":
        mem_tok_lim = int(limits.get("member_monthly_token_limit") or 0)
        mem_usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
        if mem_tok_lim > 0 or mem_usd_lim > 0.0:
            email = str(user.get("email") or "").strip().lower()
            mem_u = get_monthly_usage(email)
            if mem_tok_lim > 0 and int(mem_u.get("total_tokens") or 0) >= mem_tok_lim:
                raise HTTPException(status_code=429, detail="Monthly member AI token limit reached.")
            if mem_usd_lim > 0.0 and float(mem_u.get("cost_usd") or 0.0) >= mem_usd_lim:
                raise HTTPException(status_code=429, detail="Monthly member AI spend limit reached.")
