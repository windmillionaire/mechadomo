"""Shared loopback verification, BridgeHub discovery, and workspace manifest helpers."""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests
from fastapi import HTTPException, Request

from toolbox_core.config import get_catalog_app_meta

logger = logging.getLogger("toolbox_core.bridges")

INTERNAL_TOKEN_HEADER = "X-Internal-Context-Token"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1", "testclient"})
FORBIDDEN_PROXY_HEADERS = (
    "cf-connecting-ip",
    "cf-ray",
    "x-forwarded-for",
    "x-real-ip",
)
WORKSPACE_MANIFEST_FILENAME = "_toolbox_manifest.json"
DEFAULT_BRIDGE_TIMEOUT = 2.5

_SECRET_KEY_FRAGMENTS = (
    "token",
    "secret",
    "api_key",
    "apikey",
    "password",
    "passwd",
    "credential",
    "oauth",
    "cookie",
    "authorization",
    "private_key",
    "dsn",
    "bridge_url",
    "email",
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_BENIGN_TOKEN_COUNTER_KEYS = frozenset(
    {
        "max_tokens",
        "token_count",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
        "total_tokens",
        "monthly_token_limit",
        "member_monthly_token_limit",
        "app_monthly_token_limit",
    }
)
_LOOPBACK_BRIDGE_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "::1"})


_SECRET_VALUE_RE = re.compile(
    r"(?:AIza[0-9A-Za-z\-_]{20,}|ya29\.[0-9A-Za-z\-_]+|GOCSPX-[0-9A-Za-z\-_]{8,}|sk-[A-Za-z0-9]{16,}|Bearer\s+[A-Za-z0-9._\-]{12,})"
)


def _is_loopback_bridge_url(raw_url: str) -> bool:
    parsed = urlsplit(raw_url)
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").strip().lower()
    return host in _LOOPBACK_BRIDGE_HOSTNAMES


def _extract_bridge_token(request: Request) -> str:
    direct = (request.headers.get(INTERNAL_TOKEN_HEADER) or "").strip()
    if direct:
        return direct
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return ""


def verify_internal_bridge_request(request: Request, expected_token: str | None) -> None:
    """Enforce loopback origin, reject proxy headers, and verify bridge token in constant time.

    Raises ``HTTPException(503)`` when the bridge token is not configured and
    ``HTTPException(403)`` when the caller is non-loopback, proxied, or unauthorized.
    """
    expected = (expected_token or "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="Internal context bridge is not configured.")

    client_host = (request.client.host if request.client else "").strip().lower()
    if client_host not in LOOPBACK_HOSTS:
        raise HTTPException(status_code=403, detail="Internal bridge requires loopback access.")

    for hdr in FORBIDDEN_PROXY_HEADERS:
        if (request.headers.get(hdr) or "").strip():
            raise HTTPException(
                status_code=403,
                detail="Proxied access to internal context bridge is forbidden.",
            )

    provided = _extract_bridge_token(request)
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="Invalid internal bridge token.")


def fetch_internal_bridge(
    url: str | None,
    token: str | None,
    *,
    params: Mapping[str, Any] | None = None,
    timeout: float = 4.0,
) -> dict[str, Any] | None:
    """Fetch JSON dict from a sibling app's loopback internal bridge, degrading to ``None``."""
    clean_url = (url or "").strip()
    clean_token = (token or "").strip()
    if not clean_url or not clean_token:
        return None
    if not _is_loopback_bridge_url(clean_url):
        logger.warning("Refusing internal bridge request to non-loopback URL: %s", clean_url)
        return None

    try:
        resp = requests.get(
            clean_url,
            params=dict(params) if params is not None else None,
            headers={INTERNAL_TOKEN_HEADER: clean_token},
            timeout=timeout,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        logger.warning("Internal bridge request failed for %s: %s", clean_url, exc)
        return None

    if resp.status_code != 200:
        logger.warning("Internal bridge %s returned HTTP %s", clean_url, resp.status_code)
        return None

    try:
        payload = resp.json()
    except ValueError as exc:
        logger.warning("Internal bridge %s returned invalid JSON: %s", clean_url, exc)
        return None

    if not isinstance(payload, dict):
        logger.warning("Internal bridge %s returned non-object JSON payload", clean_url)
        return None

    return payload


def derive_bridge_base_url(raw_url: str | None) -> str:
    """Derive a loopback origin/base URL from a ``/internal/context`` bridge URL.

    Returns an empty string when ``raw_url`` is empty or non-loopback.
    """
    clean = (raw_url or "").strip().rstrip("/")
    if not clean or not _is_loopback_bridge_url(clean):
        return ""
    if clean.endswith("/internal/context"):
        clean = clean[: -len("/internal/context")].rstrip("/")
    return clean


def request_internal_bridge(
    method: str,
    url: str | None,
    token: str | None,
    *,
    params: Mapping[str, Any] | None = None,
    json_body: Any = None,
    files: Any = None,
    data: Any = None,
    timeout: float = 6.0,
) -> tuple[int, dict[str, Any] | None]:
    """Send an authenticated loopback HTTP request (GET/POST/PATCH/DELETE) to a sibling bridge.

    Returns ``(status_code, payload_dict_or_none)``, or ``(0, None)`` when unconfigured,
    non-loopback, or unreachable.
    """
    clean_url = (url or "").strip()
    clean_token = (token or "").strip()
    clean_method = (method or "GET").strip().upper()
    if not clean_url or not clean_token:
        return 0, None
    if not _is_loopback_bridge_url(clean_url):
        logger.warning("Refusing internal bridge %s to non-loopback URL: %s", clean_method, clean_url)
        return 0, None

    try:
        resp = requests.request(
            clean_method,
            clean_url,
            params=dict(params) if params is not None else None,
            json=json_body if files is None and data is None else None,
            data=data,
            files=files,
            headers={INTERNAL_TOKEN_HEADER: clean_token},
            timeout=timeout,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        logger.warning("Internal bridge %s failed for %s: %s", clean_method, clean_url, exc)
        return 0, None

    try:
        payload = resp.json()
    except ValueError:
        payload = None
    return resp.status_code, payload if isinstance(payload, dict) else None


def build_context_envelope(
    app_key: str,
    *,
    found: bool,
    data: Mapping[str, Any] | None = None,
    highlights: Sequence[str] = (),
    scope: Mapping[str, Any] | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Build a canonical v1 ``/internal/context`` provider response envelope."""
    clean_key = (app_key or "").strip().lower()
    timestamp = (as_of or "").strip() or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "schema_version": 1,
        "app_key": clean_key,
        "found": bool(found),
        "as_of": timestamp,
        "scope": dict(scope) if scope is not None else {},
        "highlights": [str(item).strip() for item in highlights if str(item).strip()],
        "data": dict(data) if data is not None else {},
    }


def _is_secret_key(key: str) -> bool:
    norm = re.sub(r"[^a-z0-9]+", "_", (key or "").strip().lower()).strip("_")
    if norm in _BENIGN_TOKEN_COUNTER_KEYS:
        return False
    return any(frag in norm for frag in _SECRET_KEY_FRAGMENTS)


def _sanitize_manifest_string(raw: str) -> str:
    cleaned = _EMAIL_RE.sub("[REDACTED-EMAIL]", raw)
    cleaned = _SECRET_VALUE_RE.sub("[REDACTED-SECRET]", cleaned)
    return cleaned


def sanitize_manifest_value(value: Any) -> Any:
    """Recursively remove secret/PII keys and redact credential-like strings for manifests."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _sanitize_manifest_string(value)
    if isinstance(value, Path):
        return _sanitize_manifest_string(value.name)
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_secret_key(key_str):
                continue
            sanitized[key_str] = sanitize_manifest_value(v)
        return sanitized
    if isinstance(value, (list, tuple, set, frozenset)):
        return [sanitize_manifest_value(item) for item in value]
    return _sanitize_manifest_string(str(value))


@dataclass(frozen=True)
class BridgeSpec:
    """Declarative specification for a consumed sibling loopback bridge."""

    from_app: str
    url_env: str
    token_env: str
    name: str = ""


class BridgeHub:
    """Catalog-driven cross-app internal bridge discovery and concurrent fetcher.

    Discovers ``consumes_bridges`` from ``catalog.json`` (+ ``catalog.local.json``) or
    explicit ``bridge_specs``, resolves ``<APP>_BRIDGE_URL`` / ``<APP>_BRIDGE_TOKEN`` from
    ``settings`` or environment variables, fetches sibling context concurrently with a
    bounded timeout, and exposes strictly secret-free summaries for ``_toolbox_manifest.json``.
    """

    def __init__(
        self,
        app_key: str,
        *,
        settings: Any = None,
        env: Mapping[str, str] | None = None,
        bridge_specs: Sequence[BridgeSpec | Mapping[str, Any]] | None = None,
        root_dir: Path | str | None = None,
        timeout: float = DEFAULT_BRIDGE_TIMEOUT,
    ) -> None:
        self.app_key = (app_key or "").strip().lower()
        self.settings = settings
        self.env: Mapping[str, str] = env if env is not None else os.environ
        self.root_dir = root_dir
        self.timeout = float(timeout)
        self._specs: dict[str, BridgeSpec] = {}

        if bridge_specs is not None:
            raw_specs = list(bridge_specs)
        else:
            meta = get_catalog_app_meta(self.app_key, root_dir=self.root_dir)
            raw_specs = list(meta.get("consumes_bridges") or [])

        for item in raw_specs:
            if isinstance(item, BridgeSpec):
                spec = item
            elif isinstance(item, Mapping):
                target = str(item.get("from_app") or "").strip().lower()
                if not target:
                    continue
                target_meta = get_catalog_app_meta(target, root_dir=self.root_dir)
                spec = BridgeSpec(
                    from_app=target,
                    url_env=str(item.get("url_env") or f"{target.upper()}_BRIDGE_URL").strip(),
                    token_env=str(item.get("token_env") or f"{target.upper()}_BRIDGE_TOKEN").strip(),
                    name=str(item.get("name") or target_meta.get("name") or target.title()).strip(),
                )
            else:
                continue
            self._specs[spec.from_app] = spec

    @property
    def specs(self) -> dict[str, BridgeSpec]:
        return dict(self._specs)

    def _resolve_setting_or_env(self, env_name: str) -> str:
        if self.settings is not None:
            attr = env_name.lower()
            val = getattr(self.settings, attr, None)
            if isinstance(val, str) and val.strip():
                return val.strip()
        raw = self.env.get(env_name, "")
        return str(raw).strip()

    def _resolve_credentials(self, spec: BridgeSpec) -> tuple[str, str]:
        return (
            self._resolve_setting_or_env(spec.url_env),
            self._resolve_setting_or_env(spec.token_env),
        )

    def configured_apps(self) -> list[str]:
        configured: list[str] = []
        for key, spec in self._specs.items():
            url, token = self._resolve_credentials(spec)
            if url and token:
                configured.append(key)
        return configured

    def describe(self) -> dict[str, dict[str, Any]]:
        """Return a strictly secret-free map of declared bridges and whether they are configured."""
        summary: dict[str, dict[str, Any]] = {}
        for key, spec in self._specs.items():
            url, token = self._resolve_credentials(spec)
            is_cfg = bool(url and token)
            summary[key] = {
                "app_key": key,
                "name": spec.name or key.title(),
                "configured": is_cfg,
                "status": "configured" if is_cfg else "not_configured",
            }
        return summary

    def fetch_one(
        self,
        target_app: str,
        *,
        email: str,
        params: Mapping[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Fetch context from a single declared sibling bridge, degrading gracefully."""
        key = (target_app or "").strip().lower()
        spec = self._specs.get(key)
        if spec is None:
            return {
                "app_key": key,
                "name": key.title(),
                "configured": False,
                "connected": False,
                "found": False,
                "reason": f"No bridge declared for {key}.",
            }

        url, token = self._resolve_credentials(spec)
        display_name = spec.name or key.title()
        if not url or not token:
            return {
                "app_key": key,
                "name": display_name,
                "configured": False,
                "connected": False,
                "found": False,
                "reason": f"{display_name} bridge is not configured.",
            }

        req_params: dict[str, Any] = {"email": (email or "").strip().lower()}
        if params:
            for k, v in params.items():
                if v is not None:
                    req_params[str(k)] = v

        data = fetch_internal_bridge(
            url,
            token,
            params=req_params,
            timeout=self.timeout if timeout is None else float(timeout),
        )
        if data is None:
            return {
                "app_key": key,
                "name": display_name,
                "configured": True,
                "connected": False,
                "found": False,
                "reason": f"{display_name} is currently unreachable.",
            }

        if not data.get("found"):
            return {
                "app_key": key,
                "name": display_name,
                "configured": True,
                "connected": True,
                "found": False,
                "as_of": str(data.get("as_of") or ""),
                "reason": f"No matching user data found in {display_name} yet.",
            }

        result: dict[str, Any] = {
            "app_key": key,
            "name": display_name,
            "configured": True,
            "connected": True,
            "found": True,
        }
        result.update(data)
        return result

    def fetch_all(
        self,
        *,
        email: str,
        params_by_app: Mapping[str, Mapping[str, Any]] | None = None,
        common_params: Mapping[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Fetch all declared sibling bridges concurrently with bounded timeout."""
        if not self._specs:
            return {}

        def _fetch_target(target_key: str) -> tuple[str, dict[str, Any]]:
            merged_params: dict[str, Any] = {}
            if common_params:
                merged_params.update(common_params)
            if params_by_app and target_key in params_by_app:
                merged_params.update(params_by_app[target_key])
            return target_key, self.fetch_one(
                target_key,
                email=email,
                params=merged_params,
                timeout=timeout,
            )

        workers = max(1, min(len(self._specs), 6))
        out: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_fetch_target, key) for key in self._specs]
            for fut in futures:
                target_key, res = fut.result()
                out[target_key] = res
        return out

    def manifest_summary(
        self,
        fetched: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Build a strictly secret-free bridge status summary suitable for ``_toolbox_manifest.json``."""
        base = self.describe()
        if not fetched:
            return base
        out: dict[str, dict[str, Any]] = {}
        for key, info in base.items():
            row = dict(info)
            live = fetched.get(key)
            if isinstance(live, Mapping):
                row["configured"] = bool(live.get("configured", row["configured"]))
                row["connected"] = bool(live.get("connected", False))
                row["found"] = bool(live.get("found", False))
                if row["connected"]:
                    row["status"] = "connected" if row["found"] else "connected_empty"
                elif row["configured"]:
                    row["status"] = "unreachable"
                else:
                    row["status"] = "not_configured"
                if live.get("as_of"):
                    row["as_of"] = str(live["as_of"])
                highlights = live.get("highlights")
                if isinstance(highlights, Sequence) and not isinstance(highlights, (str, bytes)):
                    row["highlights"] = [
                        _sanitize_manifest_string(str(h)) for h in highlights[:10] if str(h).strip()
                    ]
                if live.get("reason") and not row["found"]:
                    row["reason"] = _sanitize_manifest_string(str(live["reason"]))
            out[key] = sanitize_manifest_value(row)
        return out


def _normalize_manifest_actions(
    proposal_actions: Sequence[str | Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    for item in proposal_actions or ():
        if isinstance(item, str):
            clean = item.strip()
            if clean:
                actions.append({"action": clean})
        elif isinstance(item, Mapping):
            clean_item = sanitize_manifest_value(dict(item))
            if clean_item:
                actions.append(clean_item)
    return actions


def write_workspace_manifest(
    workspace_dir: Path | str,
    *,
    app_key: str,
    capabilities: Mapping[str, Any] | Sequence[str] | None = None,
    bridges: Mapping[str, Any] | BridgeHub | None = None,
    proposal_actions: Sequence[str | Mapping[str, Any]] | None = None,
    group: str | None = None,
    active_tab: str = "",
    user_role: str = "",
    active_overrides: Sequence[str] = (),
    workspace_files: Sequence[str] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> Path:
    """Atomically write a strictly secret-free ``/workspace/_toolbox_manifest.json``.

    Declares the tool's capabilities, available sibling bridges, registered proposal
    actions, active overrides, and mounted workspace files so sandboxed in-app agents
    can discover them declaratively without leaking secrets or PII.
    """
    ws_path = Path(workspace_dir).expanduser()
    ws_path.mkdir(parents=True, exist_ok=True)
    clean_key = (app_key or "").strip().lower()
    meta = get_catalog_app_meta(clean_key)

    if isinstance(bridges, BridgeHub):
        bridges_block: dict[str, Any] = bridges.manifest_summary()
    elif isinstance(bridges, Mapping):
        bridges_block = sanitize_manifest_value(dict(bridges))
    else:
        bridges_block = {}

    if isinstance(capabilities, Mapping):
        caps_block: Any = sanitize_manifest_value(dict(capabilities))
    elif capabilities is not None:
        caps_block = sanitize_manifest_value(list(capabilities))
    else:
        caps_block = {}

    if workspace_files is not None:
        files_list = sorted(
            str(f).strip()
            for f in workspace_files
            if str(f).strip() and str(f).strip() != WORKSPACE_MANIFEST_FILENAME
        )
    else:
        files_list = sorted(
            p.name
            for p in ws_path.iterdir()
            if not p.name.startswith(".") and p.name != WORKSPACE_MANIFEST_FILENAME
        )

    role_norm = (user_role or "").strip().lower()
    if role_norm not in {"admin", "member"}:
        role_norm = ""

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "app": {
            "key": clean_key,
            "name": str(meta.get("name") or clean_key.title()),
            "group": (group or str(meta.get("group") or "advisor")).strip().lower(),
        },
        "capabilities": caps_block,
        "bridges": bridges_block,
        "proposal_actions": _normalize_manifest_actions(proposal_actions),
        "workspace_files": files_list,
        "active_overrides": [
            _sanitize_manifest_string(str(o).strip()) for o in active_overrides if str(o).strip()
        ],
    }
    if active_tab:
        manifest["active_tab"] = _sanitize_manifest_string(str(active_tab).strip())
    if role_norm:
        manifest["user_role"] = role_norm
    if extra:
        sanitized_extra = sanitize_manifest_value(dict(extra))
        for k, v in sanitized_extra.items():
            manifest.setdefault(k, v)

    target = ws_path / WORKSPACE_MANIFEST_FILENAME
    encoded = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".manifest.", suffix=".tmp", dir=str(ws_path))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target
