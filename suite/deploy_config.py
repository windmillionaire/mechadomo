"""Gitignored, backup-safe, secret-checked deployment coordinates registry (`.setup/deploy.json`).

Stores strictly non-secret cloud deployment coordinates (GCP project, Cloud Run
service/region, Cloudflare Worker name, KV namespace ID, Tunnel UUID, etc.) so
AI assistants and CLI helpers can emit exact, ready-to-copy-paste deploy commands
without placeholders or guessing.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import tempfile
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from suite.catalog import discover_configured_apps, load_catalog

ALLOWED_DEPLOY_KEYS: frozenset[str] = frozenset(
    {
        "gcp_project",
        "cloud_run_service",
        "cloud_run_region",
        "gcs_bucket",
        "gce_vm_name",
        "gce_zone",
        "sync_token_secret_name",
        "app_secret_name",
        "cloudflare_worker_name",
        "cloudflare_zone",
        "wake_url",
        "push_kv_id",
        "vapid_subject",
        "cloudflared_tunnel_id",
        "notes",
    }
)

PORTAL_DEPLOY_REQUIRED_KEYS: tuple[str, ...] = (
    "gcp_project",
    "cloud_run_service",
    "cloud_run_region",
)

WORKER_DEPLOY_REQUIRED_KEYS: tuple[str, ...] = (
    "cloudflare_worker_name",
    "cloudflare_zone",
    "wake_url",
)

# Kept in sync with suite.agent_mode._FORBIDDEN_SECRET_MARKERS (without importing agent_mode).
_FORBIDDEN_SECRET_MARKERS: tuple[str, ...] = (
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "API_KEY",
    "APIKEY",
    "TOKEN",
    "CREDENTIAL",
    "PRIVATE_KEY",
    "DSN",
    "CLIENT_ID",
)

_GEMINI_KEY_VALUE_RE = re.compile(r"AIza[0-9A-Za-z_-]{12,}")
_GOOGLE_OAUTH_SECRET_RE = re.compile(r"GOCSPX-[0-9A-Za-z_-]{8,}")
_GOOGLE_ACCESS_TOKEN_RE = re.compile(r"ya29\.[0-9A-Za-z_-]{16,}")
_GOOGLE_CLIENT_ID_RE = re.compile(r"\d+-[0-9A-Za-z._-]+\.apps\.googleusercontent\.com")
_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", re.IGNORECASE)
_SENTRY_DSN_RE = re.compile(r"https?://[^@\s:]+(?::[^@\s]+)?@[^/\s]+/\d+")
_HEX_64_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64,}(?![0-9a-fA-F])")
_HEX_32_EXACT_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_HEX_32_EMBEDDED_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32,}(?![0-9a-fA-F])")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

_TUNNEL_PLACEHOLDER = "REPLACE_WITH_TUNNEL_UUID"
_TUNNEL_LINE_RE = re.compile(r'^\s*tunnel\s*:\s*(?:"([^"]+)"|\'([^\']+)\'|([^\s#]+))')
_WORKER_DEPLOY_VAR_RE = re.compile(
    r"(?:^|\s)(?:export\s+)?"
    r"(WORKER_NAME|PUSH_KV_ID|CLOUDFLARE_ZONE|WAKE_URL)="
    r"(?:'([^']*)'|\"([^\"]*)\"|([^\s\\]+))",
    re.MULTILINE,
)

GCE_METADATA_BASE_URL = "http://metadata.google.internal/computeMetadata/v1"
DEFAULT_CLOUDFLARED_SYSTEM_CONFIG = Path("/etc/cloudflared/config.yml")


class DeployConfigError(ValueError):
    """Raised when `.setup/deploy.json` contains unknown keys, invalid formats, or secret values."""


def deploy_config_path(root_dir: Path) -> Path:
    return root_dir.resolve() / ".setup" / "deploy.json"


def _check_key_allowed(key: str) -> str:
    if not isinstance(key, str) or not key.strip():
        raise DeployConfigError(f"Invalid key in deploy.json: {key!r}")
    norm = key.strip()
    if norm in ALLOWED_DEPLOY_KEYS:
        return norm
    upper = norm.upper()
    if any(marker in upper for marker in _FORBIDDEN_SECRET_MARKERS):
        raise DeployConfigError(
            f"Refusing secret-like key {norm!r} in deploy.json. "
            "Store only non-secret deployment coordinates in .setup/deploy.json; "
            "keep secrets in .env, Secret Manager, or the localhost browser vault."
        )
    allowed = ", ".join(sorted(ALLOWED_DEPLOY_KEYS))
    raise DeployConfigError(
        f"Unknown key {norm!r} in deploy.json. Allowed non-secret keys: {allowed}"
    )


def _check_value_not_secret(key: str, val: str) -> None:
    if (
        _GEMINI_KEY_VALUE_RE.search(val)
        or _GOOGLE_OAUTH_SECRET_RE.search(val)
        or _GOOGLE_ACCESS_TOKEN_RE.search(val)
        or _GOOGLE_CLIENT_ID_RE.search(val)
        or _PRIVATE_KEY_RE.search(val)
        or _SENTRY_DSN_RE.search(val)
    ):
        raise DeployConfigError(
            f"Refusing secret-looking value for field {key!r} in deploy.json. "
            "Never store API keys, OAuth credentials, private keys, or DSNs in .setup/deploy.json."
        )

    # 64+ char hex tokens (e.g. APP_SECRET_KEY, SYNC_TOKEN, PUSH_API_TOKEN) are forbidden everywhere.
    if _HEX_64_RE.search(val):
        raise DeployConfigError(
            f"Refusing 64-character hex token in field {key!r} of deploy.json. "
            "Store only resource names/IDs, never secret token values."
        )

    # push_kv_id is a 32-char hex Cloudflare KV namespace ID (explicitly allowed).
    # cloudflared_tunnel_id is a UUID (explicitly allowed).
    # In other structured fields (especially secret names), reject 32+ char raw hex strings.
    if key == "push_kv_id":
        if _HEX_32_EXACT_RE.match(val):
            return
    elif key == "cloudflared_tunnel_id":
        if _UUID_RE.match(val):
            return
    elif key != "notes" and _HEX_32_EMBEDDED_RE.search(val):
        raise DeployConfigError(
            f"Refusing hex token-like value in field {key!r} of deploy.json. "
            "Store only non-secret deployment coordinates (names/IDs), never raw tokens."
        )


def _validate_and_normalize_field(key: str, value: Any) -> str:
    norm_key = _check_key_allowed(key)
    if not isinstance(value, str):
        raise DeployConfigError(
            f"Field {norm_key!r} in deploy.json must be a string, got {type(value).__name__}."
        )
    val = value.strip()
    if not val:
        return ""
    if norm_key != "notes" and ("\n" in val or "\r" in val):
        raise DeployConfigError(f"Field {norm_key!r} in deploy.json must be a single line.")

    _check_value_not_secret(norm_key, val)

    if norm_key == "cloudflare_zone":
        val = val.lower().strip(".")
    elif norm_key == "wake_url":
        if not val.startswith(("https://", "http://")):
            raise DeployConfigError(
                f"Field 'wake_url' must start with https:// or http:// (got {val!r})."
            )
        val = val.rstrip("/")
    elif norm_key == "gcs_bucket":
        val = val.rstrip("/")
    elif norm_key == "vapid_subject":
        if not val.startswith(("mailto:", "https://")):
            raise DeployConfigError(
                f"Field 'vapid_subject' must be a mailto: or https:// URI (got {val!r})."
            )
    elif norm_key == "cloudflared_tunnel_id" and _TUNNEL_PLACEHOLDER in val:
        raise DeployConfigError(
            f"Field 'cloudflared_tunnel_id' cannot contain placeholder {_TUNNEL_PLACEHOLDER!r}."
        )
    return val


def validate_deploy_config(raw: Mapping[str, Any]) -> dict[str, str]:
    """Validate and normalize a deploy.json mapping, rejecting unknown keys and secret values."""
    if not isinstance(raw, Mapping):
        raise DeployConfigError("deploy.json root must be a JSON object.")
    cleaned: dict[str, str] = {}
    for raw_key, raw_val in raw.items():
        norm_key = _check_key_allowed(str(raw_key))
        if raw_val is None:
            continue
        norm_val = _validate_and_normalize_field(norm_key, raw_val)
        if norm_val:
            cleaned[norm_key] = norm_val
    return cleaned


def load_deploy_config(root_dir: Path) -> dict[str, str]:
    """Read and validate `.setup/deploy.json`, returning `{}` if absent."""
    cfg_path = deploy_config_path(root_dir)
    if not cfg_path.is_file():
        return {}
    try:
        parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DeployConfigError(f"Invalid JSON in {cfg_path}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise DeployConfigError(f"Expected JSON object in {cfg_path}.")
    return validate_deploy_config(parsed)


def save_deploy_config(
    root_dir: Path,
    updates: Mapping[str, Any],
    *,
    clear_keys: Sequence[str] = (),
) -> dict[str, str]:
    """Validate updates, merge into `.setup/deploy.json` atomically (mode 0600), and return config."""
    if not isinstance(updates, Mapping):
        raise DeployConfigError("updates must be a mapping.")

    # Validate all clear_keys and updates BEFORE mutating anything on disk.
    norm_clears = [_check_key_allowed(str(k)) for k in clear_keys]
    validated_updates: dict[str, str] = {}
    for raw_key, raw_val in updates.items():
        norm_key = _check_key_allowed(str(raw_key))
        if raw_val is None:
            validated_updates[norm_key] = ""
        else:
            validated_updates[norm_key] = _validate_and_normalize_field(norm_key, raw_val)

    merged = load_deploy_config(root_dir)
    for key in norm_clears:
        merged.pop(key, None)
    for key, val in validated_updates.items():
        if val:
            merged[key] = val
        else:
            merged.pop(key, None)

    ordered = dict(sorted(merged.items()))
    target = deploy_config_path(root_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(target.parent, 0o700)

    payload = (json.dumps(ordered, indent=2) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        os.write(fd, payload)
        os.fchmod(fd, 0o600)
    except Exception:
        os.close(fd)
        Path(tmp_name).unlink(missing_ok=True)
        raise
    else:
        os.close(fd)
    os.replace(tmp_name, target)
    return ordered


def _discover_from_answers(root: Path) -> dict[str, str]:
    ans_path = root / ".setup" / "answers.json"
    if not ans_path.is_file():
        return {}
    try:
        parsed = json.loads(ans_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return {}
    if not isinstance(parsed, dict):
        return {}

    found: dict[str, str] = {}
    base_domain = str(parsed.get("base_domain") or "").strip().lower().strip(".")
    if base_domain:
        found["cloudflare_zone"] = base_domain
    wake_origin = str(parsed.get("wake_origin") or "").strip().rstrip("/")
    if wake_origin.startswith(("https://", "http://")):
        found["wake_url"] = wake_origin
    return found


def _discover_from_worker_deploy_sh(root: Path) -> dict[str, str]:
    ws_path = root / "ops" / "generated" / "worker-deploy.sh"
    if not ws_path.is_file():
        return {}
    try:
        raw_text = ws_path.read_text(encoding="utf-8")
    except OSError:
        return {}

    non_comment_lines = [
        line for line in raw_text.splitlines() if not line.lstrip().startswith("#")
    ]
    text = "\n".join(non_comment_lines)

    raw_vars: dict[str, str] = {}
    for match in _WORKER_DEPLOY_VAR_RE.finditer(text):
        key = match.group(1)
        val = (
            match.group(2)
            if match.group(2) is not None
            else (match.group(3) if match.group(3) is not None else (match.group(4) or ""))
        ).strip()
        if val:
            raw_vars[key] = val

    found: dict[str, str] = {}
    if raw_vars.get("WORKER_NAME"):
        found["cloudflare_worker_name"] = raw_vars["WORKER_NAME"]
    if raw_vars.get("PUSH_KV_ID"):
        found["push_kv_id"] = raw_vars["PUSH_KV_ID"]
    if raw_vars.get("CLOUDFLARE_ZONE"):
        found["cloudflare_zone"] = raw_vars["CLOUDFLARE_ZONE"].lower().strip(".")
    if raw_vars.get("WAKE_URL"):
        wake_val = raw_vars["WAKE_URL"].rstrip("/")
        if wake_val.startswith(("https://", "http://")):
            found["wake_url"] = wake_val
    return found


def _extract_tunnel_id_from_file(path: Path) -> str:
    try:
        if not path.is_file():
            return ""
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        match = _TUNNEL_LINE_RE.match(line)
        if match:
            val = (match.group(1) or match.group(2) or match.group(3) or "").strip()
            if val and _TUNNEL_PLACEHOLDER not in val:
                return val
    return ""


def _probe_gce_metadata(timeout: float = 0.5) -> dict[str, str]:
    """Best-effort query of GCE instance metadata with short timeout."""
    endpoints = (
        ("gcp_project", "project/project-id"),
        ("gce_vm_name", "instance/name"),
        ("gce_zone", "instance/zone"),
    )
    found: dict[str, str] = {}
    for field_name, suffix in endpoints:
        url = f"{GCE_METADATA_BASE_URL}/{suffix}"
        req = urllib.request.Request(url, headers={"Metadata-Flavor": "Google"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace").strip()
        except (OSError, TimeoutError, urllib.error.URLError, ValueError):
            if not found:
                # First request failed (likely not running on GCE); avoid stalling on remaining probes.
                break
            continue
        if not raw:
            continue
        if field_name == "gce_zone":
            raw = raw.rsplit("/", 1)[-1].strip()
        if raw:
            found[field_name] = raw
    return found


def discover_deploy_config(
    root_dir: Path,
    *,
    probe_gce_metadata: bool = True,
    cloudflared_system_config: Path | None = None,
) -> dict[str, Any]:
    """Merge `.setup/deploy.json` (highest priority) with non-secret auto-discovered coordinates."""
    root = root_dir.resolve()
    config: dict[str, str] = {}
    sources: dict[str, str] = {}

    def _merge(values: Mapping[str, str], source_label: str) -> None:
        for k, v in values.items():
            if k in config or not v:
                continue
            try:
                norm_val = _validate_and_normalize_field(k, v)
            except DeployConfigError:
                continue
            if norm_val:
                config[k] = norm_val
                sources[k] = source_label

    # 1. Explicit .setup/deploy.json (highest priority; raises DeployConfigError on invalid/secret data)
    explicit = load_deploy_config(root)
    for k, v in explicit.items():
        config[k] = v
        sources[k] = ".setup/deploy.json"

    # 2. .setup/answers.json
    _merge(_discover_from_answers(root), ".setup/answers.json")

    # 3. ops/generated/worker-deploy.sh
    _merge(_discover_from_worker_deploy_sh(root), "ops/generated/worker-deploy.sh")

    # 4. ops/generated/cloudflared-config.yml or /etc/cloudflared/config.yml
    if "cloudflared_tunnel_id" not in config:
        gen_cf = root / "ops" / "generated" / "cloudflared-config.yml"
        sys_cf = (
            cloudflared_system_config
            if cloudflared_system_config is not None
            else DEFAULT_CLOUDFLARED_SYSTEM_CONFIG
        )
        gen_tunnel = _extract_tunnel_id_from_file(gen_cf)
        if gen_tunnel:
            _merge({"cloudflared_tunnel_id": gen_tunnel}, "ops/generated/cloudflared-config.yml")
        else:
            sys_tunnel = _extract_tunnel_id_from_file(sys_cf)
            if sys_tunnel:
                _merge({"cloudflared_tunnel_id": sys_tunnel}, str(sys_cf))

    # 5. GCE instance metadata (only if any of the 3 GCE fields is still missing)
    gce_fields = ("gcp_project", "gce_vm_name", "gce_zone")
    if probe_gce_metadata and any(f not in config for f in gce_fields):
        _merge(_probe_gce_metadata(timeout=0.5), "gce_metadata")

    missing_portal = [f for f in PORTAL_DEPLOY_REQUIRED_KEYS if not config.get(f)]
    missing_worker = [f for f in WORKER_DEPLOY_REQUIRED_KEYS if not config.get(f)]

    return {
        "config": dict(sorted(config.items())),
        "sources": dict(sorted(sources.items())),
        "missing_for_portal_deploy": missing_portal,
        "missing_for_worker_deploy": missing_worker,
    }


def format_portal_deploy_command(
    root_dir: Path,
    *,
    gcp_project: str,
    cloud_run_service: str,
    cloud_run_region: str,
) -> str:
    """Format an exact, ready-to-copy-paste Cloud Run source deploy command for `portal/`."""
    return (
        f"cd {shlex.quote(str(root_dir.resolve()))} && "
        f"gcloud run deploy {shlex.quote(cloud_run_service)} "
        f"--project={shlex.quote(gcp_project)} "
        f"--region={shlex.quote(cloud_run_region)} "
        "--source=."
    )


def format_worker_deploy_command(
    root_dir: Path,
    *,
    cloudflare_zone: str,
    wake_url: str,
    app_routes_json: str,
    worker_name: str = "",
    push_kv_id: str = "",
) -> str:
    """Format an exact, ready-to-copy-paste Cloudflare Worker deploy command for `worker/`."""
    env_parts: list[str] = []
    if worker_name:
        env_parts.append(f"WORKER_NAME={shlex.quote(worker_name)}")
    if push_kv_id:
        env_parts.append(f"PUSH_KV_ID={shlex.quote(push_kv_id)}")
    env_parts.extend(
        [
            f"CLOUDFLARE_ZONE={shlex.quote(cloudflare_zone)}",
            f"WAKE_URL={shlex.quote(wake_url.rstrip('/') + '/')}",
            f"APP_ROUTES={shlex.quote(app_routes_json)}",
        ]
    )
    return f"cd {shlex.quote(str(root_dir.resolve() / 'worker'))} && {' '.join(env_parts)} npm run deploy"


def build_deploy_commands(
    root_dir: Path,
    *,
    probe_gce_metadata: bool = False,
    cloudflared_system_config: Path | None = None,
) -> dict[str, Any]:
    """Generate ready-to-copy-paste deploy commands from discovered config and live catalog."""
    root = root_dir.resolve()
    discovered = discover_deploy_config(
        root,
        probe_gce_metadata=probe_gce_metadata,
        cloudflared_system_config=cloudflared_system_config,
    )
    cfg: dict[str, str] = discovered["config"]
    missing_portal: list[str] = discovered["missing_for_portal_deploy"]
    missing_worker: list[str] = discovered["missing_for_worker_deploy"]

    cat = load_catalog(root)
    configured = discover_configured_apps(root, cat)
    target_apps = configured if configured else list(cat.apps.keys())

    cloudflare_zone = cfg.get("cloudflare_zone", "")
    app_routes: dict[str, str] = {}
    if cloudflare_zone:
        for key in target_apps:
            spec = cat.get(key)
            app_routes[f"{spec.main_subdomain}.{cloudflare_zone}"] = key
    routes_json = json.dumps(app_routes, separators=(",", ":")) if app_routes else ""

    gcp_project = cfg.get("gcp_project", "")
    cloud_run_service = cfg.get("cloud_run_service", "")
    cloud_run_region = cfg.get("cloud_run_region", "")
    portal_deploy_ready = not missing_portal
    portal_deploy: str | None = (
        format_portal_deploy_command(
            root,
            gcp_project=gcp_project,
            cloud_run_service=cloud_run_service,
            cloud_run_region=cloud_run_region,
        )
        if portal_deploy_ready
        else None
    )

    portal_list_services = (
        f"gcloud run services list --project={shlex.quote(gcp_project)}"
        if gcp_project
        else "gcloud run services list"
    )

    worker_deploy_ready = not missing_worker and bool(app_routes)
    worker_deploy: str | None = (
        format_worker_deploy_command(
            root,
            cloudflare_zone=cloudflare_zone,
            wake_url=cfg["wake_url"],
            app_routes_json=routes_json,
            worker_name=cfg.get("cloudflare_worker_name", ""),
            push_kv_id=cfg.get("push_kv_id", ""),
        )
        if worker_deploy_ready
        else None
    )

    tunnel_id = cfg.get("cloudflared_tunnel_id", "")
    if tunnel_id and cloudflare_zone:
        cloudflared_route_dns_template: str | None = (
            f"cloudflared tunnel route dns {shlex.quote(tunnel_id)} <subdomain>.{cloudflare_zone}"
        )
    elif tunnel_id:
        cloudflared_route_dns_template = (
            f"cloudflared tunnel route dns {shlex.quote(tunnel_id)} <hostname>"
        )
    else:
        cloudflared_route_dns_template = None

    missing_fields: list[str] = []
    for field_name in (*missing_portal, *missing_worker):
        if field_name not in missing_fields:
            missing_fields.append(field_name)
    if not tunnel_id and "cloudflared_tunnel_id" not in missing_fields:
        missing_fields.append("cloudflared_tunnel_id")

    return {
        "config": cfg,
        "sources": discovered["sources"],
        "apps": target_apps,
        "app_routes": app_routes,
        "app_routes_json": routes_json,
        "portal_deploy": portal_deploy,
        "portal_deploy_ready": portal_deploy_ready,
        "portal_list_services": portal_list_services,
        "worker_deploy": worker_deploy,
        "worker_deploy_ready": worker_deploy_ready,
        "cloudflared_route_dns_template": cloudflared_route_dns_template,
        "missing_for_portal_deploy": missing_portal,
        "missing_for_worker_deploy": missing_worker,
        "missing_fields": missing_fields,
    }


def init_deploy_config(
    root_dir: Path,
    *,
    probe_gce_metadata: bool = True,
    cloudflared_system_config: Path | None = None,
) -> dict[str, Any]:
    """Auto-discover host/GCE/ops values and write `.setup/deploy.json` without overwriting existing entries."""
    root = root_dir.resolve()
    existing = load_deploy_config(root)
    discovered = discover_deploy_config(
        root,
        probe_gce_metadata=probe_gce_metadata,
        cloudflared_system_config=cloudflared_system_config,
    )
    added_updates = {k: v for k, v in discovered["config"].items() if k not in existing}
    saved = save_deploy_config(root, added_updates)
    cmd_info = build_deploy_commands(
        root,
        probe_gce_metadata=False,
        cloudflared_system_config=cloudflared_system_config,
    )
    return {
        "ok": True,
        "status": "ok",
        "action": "init",
        "deploy_file": str(deploy_config_path(root)),
        "added_keys": sorted(added_updates.keys()),
        "preserved_keys": sorted(existing.keys()),
        "discovered_sources": discovered["sources"],
        "saved_config": saved,
        **cmd_info,
    }
