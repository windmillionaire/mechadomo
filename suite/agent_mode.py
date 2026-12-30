"""Non-interactive multi-app agent installer driver (`./setup.sh --agent`).

Accepts strictly non-secret choices from `.setup/answers.json`, rejects any
secret-like keys or credential values (exit code 2), returns structured
`needs_input` / `needs_action` JSON (exit code 3), reuses existing sibling
shared credentials in-process when adding apps, collects any missing shared
credentials ONCE via the one-shot 127.0.0.1 browser vault, fans them out
cleanly across selected apps (generating unique per-app APP_SECRET_KEYs and
auto-wiring cross-app bridges across all configured apps), builds the shared
sandbox image, renders ops/generated/ (including rootless systemd --user units
and flat auditable apply-host.sh), configures optional backups, and verifies
everything via read-only doctor.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from suite.backup import load_backup_config, save_backup_config
from suite.catalog import (
    Catalog,
    catalog_optional_secret_apps,
    discover_configured_apps,
    load_catalog,
)
from suite.doctor import run_doctor
from suite.envfile import is_configured_value, parse_env_file, upsert_env_file
from suite.ops_render import (
    consumed_bridges,
    default_system_systemd_dir,
    default_user_systemd_dir,
    is_portal_allowlist_dir,
    plan_ops_files,
    render_ops_files,
    resolve_effective_extra_ports,
    resolve_effective_main_port,
    resolve_host_user_group,
    resolve_service_scope,
)
from suite.secret_vault import (
    SENTRY_DSN_RE,
    VaultError,
    VaultSubmitResult,
    build_suite_vault_sections,
    extract_google_client_id,
    optional_secret_field_name,
    probe_gemini_api_key,
    run_secret_vault,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INVALID_ANSWERS = 2
EXIT_NEEDS_INPUT = 3

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_ORIGIN_RE = re.compile(r"^https?://[a-z0-9.-]+(?::\d+)?$")
_GEMINI_KEY_VALUE_RE = re.compile(r"AIza[0-9A-Za-z_-]{12,}")
_GOOGLE_OAUTH_SECRET_RE = re.compile(r"GOCSPX-[0-9A-Za-z_-]{8,}")
_GOOGLE_ACCESS_TOKEN_RE = re.compile(r"ya29\.[0-9A-Za-z_-]{16,}")
_GOOGLE_CLIENT_ID_RE = re.compile(r"\d+-[0-9A-Za-z._-]+\.apps\.googleusercontent\.com")
_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", re.IGNORECASE)
_SENTRY_DSN_UNANCHORED_RE = re.compile(r"https?://[^@\s:]+(?::[^@\s]+)?@[^/\s]+/\d+")
_HEX_64_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64,}(?![0-9a-fA-F])")

_ALLOWED_NON_SECRET_KEYS = frozenset(
    {
        "apps",
        "hosting_mode",
        "service_scope",
        "base_domain",
        "wake_mode",
        "wake_origin",
        "allowlist_dir",
        "admin_emails",
        "member_emails",
        "app_access",
        "admin_auth_mode",
        "admin_gemini_dir",
        "member_monthly_token_limit",
        "enable_portfolio_spending_bridge",
        "enable_cross_app_bridges",
        "local_dev_bypass",
        "tiingo_enabled",
        "youtube_enabled",
        "tmdb_enabled",
        "google_places_enabled",
        "sentry_enabled",
        "sentry_environment",
        "build_image",
        "skip_image_build",
        "rebuild_image",
        "setup_firewall",
        "install_systemd",
        "firewall_configured",
        "systemd_installed",
        "open_browser",
        "rotate_secrets",
        "backup",
    }
)

_FORBIDDEN_SECRET_MARKERS = (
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


def get_answers_schema(
    root_dir: Path | None = None,
    catalog: Catalog | None = None,
) -> dict[str, Any]:
    """Return a machine-readable JSON schema of all valid non-secret answers.json fields."""
    app_choices: list[str] = []
    try:
        cat = catalog or load_catalog(root_dir)
        app_choices = list(cat.apps.keys())
    except (FileNotFoundError, OSError, ValueError, TypeError):
        app_choices = []

    properties: dict[str, Any] = {
        "apps": {
            "type": ["array", "string"],
            "items": {"type": "string", **({"enum": app_choices} if app_choices else {})},
            "choices": [*app_choices, "all"] if app_choices else ["all"],
            "default": "all",
            "description": "List of app keys to install/configure, comma-separated string, or 'all'.",
        },
        "hosting_mode": {
            "type": "string",
            "enum": ["local", "domain"],
            "choices": ["local", "domain"],
            "default": "local",
            "description": "Run locally on 127.0.0.1 ('local') or behind a custom HTTPS domain ('domain').",
        },
        "service_scope": {
            "type": "string",
            "enum": ["auto", "user", "system", "local"],
            "choices": ["auto", "user", "system", "local"],
            "default": "auto",
            "description": (
                "Process management scope. 'auto' resolves to 'local' on macOS or local hosting, "
                "'system' if legacy /etc/systemd/system units already exist, otherwise rootless 'user'."
            ),
        },
        "base_domain": {
            "type": "string",
            "default": "",
            "description": "Base domain for HTTPS subdomains when hosting_mode is 'domain' (e.g. example.com).",
        },
        "wake_mode": {
            "type": "string",
            "enum": ["none", "gce"],
            "choices": ["none", "gce"],
            "default": "none",
            "description": "Always-on local allowlists ('none') or optional GCE Wake Portal sleep/wake ('gce').",
        },
        "wake_origin": {
            "type": "string",
            "default": "",
            "description": "Explicit Wake Portal HTTPS origin when wake_mode is 'gce' (defaults to https://wake.<base_domain>).",
        },
        "allowlist_dir": {
            "type": "string",
            "default": "~/.config/toolbox/allowlists",
            "description": "Directory storing per-app <app>.json allowlist files for Suite Switcher.",
        },
        "admin_emails": {
            "type": ["array", "string"],
            "items": {"type": "string", "format": "email"},
            "description": "One or more Google email addresses granted admin access across selected apps.",
        },
        "member_emails": {
            "type": ["array", "string"],
            "items": {"type": "string", "format": "email"},
            "default": [],
            "description": "Optional non-admin family/member Google email addresses.",
        },
        "app_access": {
            "type": "object",
            "default": {},
            "additionalProperties": {
                "type": "object",
                "properties": {
                    "admins": {"type": ["array", "string"]},
                    "members": {"type": ["array", "string"]},
                },
            },
            "description": "Optional per-app admin/member email overrides keyed by app key.",
        },
        "admin_auth_mode": {
            "type": "string",
            "enum": ["api_key", "antigravity"],
            "choices": ["api_key", "antigravity"],
            "default": "api_key",
            "description": "Admin Gemini authentication mode ('api_key' or 'antigravity').",
        },
        "admin_gemini_dir": {
            "type": "string",
            "default": "",
            "description": "Optional host path to admin Gemini CLI credential directory when using antigravity auth.",
        },
        "member_monthly_token_limit": {
            "type": ["integer", "string"],
            "default": 0,
            "description": "Optional per-member monthly Gemini token quota (0 disables cap).",
        },
        "enable_cross_app_bridges": {
            "type": "boolean",
            "default": True,
            "description": "Auto-wire internal localhost read-only bridges across all installed Toolbox apps.",
        },
        "enable_portfolio_spending_bridge": {
            "type": "boolean",
            "default": True,
            "description": "Legacy alias for enable_cross_app_bridges.",
        },
        "local_dev_bypass": {
            "type": "boolean",
            "default": False,
            "description": "When hosting_mode is 'local', bypass Google Sign-In using the first admin email.",
        },
        "tiingo_enabled": {
            "type": "boolean",
            "default": False,
            "description": "Prompt for optional Tiingo API token in the localhost browser vault for Portfolio Planner.",
        },
        "youtube_enabled": {
            "type": "boolean",
            "default": False,
            "description": "Prompt for optional YouTube Data API v3 key in the localhost browser vault for enabled YouTube-capable apps.",
        },
        "tmdb_enabled": {
            "type": "boolean",
            "default": False,
            "description": "Prompt for optional TMDB API key in the localhost browser vault for Picks.",
        },
        "google_places_enabled": {
            "type": "boolean",
            "default": False,
            "description": "Prompt for optional Google Places API (New) key in the localhost browser vault for Radar.",
        },
        "sentry_enabled": {
            "type": "boolean",
            "default": False,
            "description": "Prompt for optional Sentry backend/frontend DSNs in the localhost browser vault.",
        },
        "sentry_environment": {
            "type": "string",
            "default": "development",
            "description": "Sentry environment label ('production' in domain mode, 'development' in local mode).",
        },
        "build_image": {
            "type": "boolean",
            "default": True,
            "description": "Build the shared sandbox Docker image matching host UID/GID when needed.",
        },
        "skip_image_build": {
            "type": "boolean",
            "default": False,
            "description": "Skip building the sandbox Docker image during install (decoupled build via ./setup.sh build-image).",
        },
        "rebuild_image": {
            "type": "boolean",
            "default": False,
            "description": "Force rebuilding the sandbox Docker image even if it already matches host UID/GID.",
        },
        "setup_firewall": {
            "type": "boolean",
            "default": True,
            "description": "Configure the isolated Docker sandbox network (and iptables metadata firewall on Linux).",
        },
        "install_systemd": {
            "type": "boolean",
            "default": None,
            "description": "Install/enable systemd services on Linux (defaults to true when resolved service_scope is 'user' or 'system').",
        },
        "firewall_configured": {
            "type": "boolean",
            "default": False,
            "deprecated": True,
            "description": "Deprecated and ignored; installer always checks live Docker network and firewall status.",
        },
        "systemd_installed": {
            "type": "boolean",
            "default": False,
            "deprecated": True,
            "description": "Deprecated and ignored; installer always checks live installed unit files and hashes.",
        },
        "open_browser": {
            "type": "boolean",
            "default": True,
            "description": "Auto-open the one-shot 127.0.0.1 browser vault when missing secrets are needed.",
        },
        "rotate_secrets": {
            "type": "boolean",
            "default": False,
            "description": "Force reopening the browser vault to rotate credentials instead of reusing sibling app keys.",
        },
        "backup": {
            "type": "object",
            "default": None,
            "description": "Optional automated WAL-safe backup configuration.",
            "properties": {
                "enabled": {"type": "boolean", "default": False},
                "backend": {
                    "type": "string",
                    "enum": ["local", "gcs", "rsync", "rclone"],
                    "choices": ["local", "gcs", "rsync", "rclone"],
                    "default": "local",
                },
                "target": {"type": "string", "default": ""},
                "encrypt": {
                    "type": "string",
                    "enum": ["none", "age"],
                    "choices": ["none", "age"],
                    "default": "none",
                },
                "age_recipient": {"type": "string", "default": ""},
                "gcloud_account": {"type": "string", "default": ""},
            },
        },
    }

    return {
        "ok": True,
        "status": "ok",
        "schema_version": 1,
        "title": "Personal Toolbox Non-Secret Answers Schema",
        "description": (
            "Strictly non-secret configuration fields accepted by .setup/answers.json. "
            "Secrets and credentials are rejected and must only be entered via the localhost browser vault."
        ),
        "type": "object",
        "additionalProperties": False,
        "required": ["apps", "hosting_mode", "admin_emails"],
        "forbidden_secret_markers": list(_FORBIDDEN_SECRET_MARKERS),
        "properties": properties,
    }


class SetupError(RuntimeError):
    exit_code: int = EXIT_ERROR


class AgentAnswersError(SetupError):
    """Raised when an answers file is invalid or contains secret fields/values."""

    exit_code = EXIT_INVALID_ANSWERS


@dataclass(frozen=True)
class MissingField:
    field: str
    question: str
    options: tuple[str, ...] = ()
    default: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"field": self.field, "question": self.question}
        if self.options:
            out["options"] = list(self.options)
        if self.default:
            out["default"] = self.default
        return out


class AgentNeedsInputError(SetupError):
    exit_code = EXIT_NEEDS_INPUT

    def __init__(
        self,
        message: str,
        missing_fields: list[MissingField],
        *,
        context: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.missing_fields = missing_fields
        self.context = dict(context) if context else {}


class AgentNeedsActionError(SetupError):
    exit_code = EXIT_NEEDS_INPUT

    def __init__(
        self,
        message: str,
        *,
        action: str,
        instructions: tuple[str, ...] = (),
        links: tuple[Mapping[str, str], ...] = (),
        details: Mapping[str, object] | None = None,
        resume_command: str = "",
        resume_answers_hint: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.action = action
        self.instructions = instructions
        self.links = links
        self.details = dict(details) if details else {}
        self.resume_command = resume_command
        self.resume_answers_hint = dict(resume_answers_hint) if resume_answers_hint else {}


def _parse_bool(value: Any, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"true", "1", "yes", "y", "on"}:
            return True
        if low in {"false", "0", "no", "n", "off"}:
            return False
    return bool(value)


def _parse_emails(raw: Any, field_name: str) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        items = [part.strip().lower() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, list):
        items = [str(part).strip().lower() for part in raw if str(part).strip()]
    else:
        raise AgentAnswersError(f"Field '{field_name}' must be a list of emails or comma-separated string.")
    for email in items:
        if not _EMAIL_RE.match(email):
            raise AgentAnswersError(f"Invalid email address in '{field_name}': {email!r}")
    return list(dict.fromkeys(items))


def _scan_value_for_secrets(key: str, value: Any) -> None:
    if isinstance(value, str):
        if (
            _GEMINI_KEY_VALUE_RE.search(value)
            or _GOOGLE_OAUTH_SECRET_RE.search(value)
            or _GOOGLE_ACCESS_TOKEN_RE.search(value)
            or _GOOGLE_CLIENT_ID_RE.search(value)
            or _PRIVATE_KEY_RE.search(value)
            or _SENTRY_DSN_UNANCHORED_RE.search(value)
            or SENTRY_DSN_RE.match(value.strip())
            or _HEX_64_RE.search(value)
        ):
            raise AgentAnswersError(
                f"Refusing answers file: field '{key}' appears to contain a raw credential or DSN. "
                "Remove it from answers.json and enter secrets only in the localhost browser vault."
            )
    elif isinstance(value, list):
        for item in value:
            _scan_value_for_secrets(key, item)
    elif isinstance(value, dict):
        for sub_k, sub_v in value.items():
            upper = str(sub_k).upper()
            if any(marker in upper for marker in _FORBIDDEN_SECRET_MARKERS):
                raise AgentAnswersError(
                    f"Refusing answers file containing secret or credential key '{key}.{sub_k}'. "
                    "Enter secrets only in the localhost browser vault."
                )
            _scan_value_for_secrets(f"{key}.{sub_k}", sub_v)


def load_agent_answers(answers_path: Path | None) -> dict[str, Any]:
    """Load and validate a strictly non-secret agent answers JSON file."""
    if answers_path is None:
        return {}
    if not answers_path.is_file():
        raise AgentAnswersError(f"Answers file not found: {answers_path}")
    try:
        loaded = json.loads(answers_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AgentAnswersError(f"Answers file is not valid JSON: {exc}") from exc
    if not isinstance(loaded, dict):
        raise AgentAnswersError("Answers file must contain a top-level JSON object.")

    forbidden_keys: list[str] = []
    unknown_keys: list[str] = []
    for raw_key, value in loaded.items():
        key = str(raw_key).strip()
        if key in _ALLOWED_NON_SECRET_KEYS:
            _scan_value_for_secrets(key, value)
            continue
        upper = key.upper()
        if any(marker in upper for marker in _FORBIDDEN_SECRET_MARKERS):
            forbidden_keys.append(key)
            continue
        unknown_keys.append(key)

    if forbidden_keys:
        raise AgentAnswersError(
            "Refusing answers file containing secret or credential keys: "
            f"{', '.join(sorted(forbidden_keys))}. "
            "Secrets must be entered only in the one-shot localhost browser vault."
        )
    if unknown_keys:
        raise AgentAnswersError(
            f"Unknown field(s) in answers file: {', '.join(sorted(unknown_keys))}. "
            "Check docs/INSTALL_WITH_AI.md for supported non-secret fields."
        )
    return loaded


def emit_agent_result(payload: Mapping[str, object], *, json_output: bool) -> None:
    if json_output:
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        sys.stdout.flush()
        return
    status = str(payload.get("status", "ok"))
    message = str(payload.get("message", ""))
    if message:
        print(f"[{status.upper()}] {message}")
    missing_fields = payload.get("missing_fields")
    if isinstance(missing_fields, Sequence) and not isinstance(missing_fields, (str, bytes)) and missing_fields:
        print("Missing choices:")
        for item in missing_fields:
            if isinstance(item, Mapping):
                print(f"  - {item.get('field', '')}: {item.get('question', '')}")
    instructions = payload.get("instructions")
    next_steps = payload.get("next_steps")
    if isinstance(instructions, Sequence) and not isinstance(instructions, (str, bytes)) and instructions:
        print("Next steps:")
        for idx, step in enumerate(instructions, start=1):
            print(f"  {idx}. {step}")
    elif isinstance(next_steps, Sequence) and not isinstance(next_steps, (str, bytes)) and next_steps:
        print("Next steps:")
        for idx, step in enumerate(next_steps, start=1):
            print(f"  {idx}. {step}")


def _build_vault_ready_callback(*, json_output: bool) -> Callable[[str], None]:
    def _on_ready(url: str) -> None:
        msg = f"\n[Personal Toolbox Vault] Open this one-shot localhost URL in your browser:\n  {url}\n"
        stream = sys.stderr if json_output else sys.stdout
        stream.write(msg)
        stream.flush()

    return _on_ready


def _atomic_write_json(path: Path, doc: Mapping[str, Any], mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    data = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        os.write(fd, data)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)
    os.replace(tmp_name, path)


def _file_sha256(path: Path) -> bytes | None:
    if not path.is_file():
        return None
    try:
        return hashlib.sha256(path.read_bytes()).digest()
    except OSError:
        return None


def _files_match(src: Path, dst: Path) -> bool:
    src_hash = _file_sha256(src)
    dst_hash = _file_sha256(dst)
    return src_hash is not None and dst_hash is not None and src_hash == dst_hash


def _systemctl_is_active(unit_name: str, *, user: bool = False) -> bool:
    cmd = ["systemctl", "--user", "is-active", unit_name] if user else ["systemctl", "is-active", unit_name]
    try:
        return subprocess.run(cmd, capture_output=True, check=False).returncode == 0
    except OSError:
        return False


_SAFE_SANDBOX_PKG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+\-=<>\[\],~:/@]*$")


def _parse_sandbox_pkg_list(raw: Any, field_name: str) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        tokens = [tok.strip() for tok in raw.split() if tok.strip()]
    elif isinstance(raw, list):
        tokens = [str(tok).strip() for tok in raw if str(tok).strip()]
    else:
        raise SetupError(f".setup/sandbox.json field '{field_name}' must be a list of package names or string.")
    for tok in tokens:
        if not _SAFE_SANDBOX_PKG_RE.match(tok):
            raise SetupError(f"Unsafe package specifier in .setup/sandbox.json '{field_name}': {tok!r}")
    return list(dict.fromkeys(tokens))


def _load_sandbox_overrides(root: Path) -> dict[str, list[str]]:
    cfg_path = root / ".setup" / "sandbox.json"
    if not cfg_path.is_file():
        return {"extra_apt_packages": [], "extra_pip_packages": []}
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SetupError(f"Invalid .setup/sandbox.json: {exc}") from exc
    if not isinstance(loaded, dict):
        raise SetupError(".setup/sandbox.json must contain a top-level JSON object.")
    return {
        "extra_apt_packages": _parse_sandbox_pkg_list(
            loaded.get("extra_apt_packages"), "extra_apt_packages"
        ),
        "extra_pip_packages": _parse_sandbox_pkg_list(
            loaded.get("extra_pip_packages"), "extra_pip_packages"
        ),
    }


def compute_agent_image_hash(
    root: Path,
    *,
    uid: int | None = None,
    gid: int | None = None,
) -> str:
    """Compute canonical SHA-256 over host UID/GID, `docker/**`, and `.setup/sandbox.json`."""
    if uid is None or gid is None:
        _, _, host_uid, host_gid = resolve_host_user_group()
        eff_uid = host_uid if uid is None else uid
        eff_gid = host_gid if gid is None else gid
    else:
        eff_uid = uid
        eff_gid = gid

    docker_dir = root / "docker"
    sandbox_cfg = root / ".setup" / "sandbox.json"
    docker_files: list[Path] = []
    if docker_dir.is_dir():
        for path in sorted(docker_dir.rglob("*")):
            if not path.is_file():
                continue
            if "__pycache__" in path.parts or path.name == ".DS_Store":
                continue
            docker_files.append(path)

    has_sandbox_cfg = sandbox_cfg.is_file()
    if not docker_files and not has_sandbox_cfg:
        return ""

    hasher = hashlib.sha256()
    hasher.update(f"uid={eff_uid}:gid={eff_gid}\n".encode())
    for path in docker_files:
        rel = path.relative_to(root).as_posix()
        hasher.update(rel.encode("utf-8") + b"\0")
        with contextlib.suppress(OSError):
            hasher.update(path.read_bytes())
        hasher.update(b"\n")
    if has_sandbox_cfg:
        hasher.update(b".setup/sandbox.json\0")
        with contextlib.suppress(OSError):
            hasher.update(sandbox_cfg.read_bytes())
        hasher.update(b"\n")
    return hasher.hexdigest()


def _compute_agent_image_hash(root: Path, *, uid: int, gid: int) -> str:
    return compute_agent_image_hash(root, uid=uid, gid=gid)


def _local_dockerfile_stacks_on_base(local_dockerfile: Path, base_tags: Sequence[str]) -> bool:
    try:
        lines = local_dockerfile.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    tag_set = {t.strip().lower() for t in base_tags if t.strip()}
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or line.upper().startswith("ARG "):
            continue
        if line.upper().startswith("FROM "):
            rest = line[5:].strip()
            # Handle `FROM --platform=... <image> [AS ...]`
            parts = [p for p in rest.split() if not p.startswith("--")]
            if not parts:
                return False
            first_img = parts[0].strip().lower()
            return (
                first_img in tag_set
                or first_img in {"${base_image}", "$base_image"}
            )
        break
    return False


def build_agent_image(root: Path, catalog: Catalog | None = None) -> None:
    """Build the shared sandboxed agent image matching host UID/GID and apply aliases.

    Reads optional gitignored ``.setup/sandbox.json`` (``extra_apt_packages``,
    ``extra_pip_packages``) for ``--build-arg`` overrides, supports optional gitignored
    ``docker/agent.local.Dockerfile`` (stacking cleanly on the base image when its
    ``FROM`` references the base tag or ``${BASE_IMAGE}``), and records the
    ``docker/`` content hash in ``.setup/agent-image.sha`` on success.
    """
    cat = catalog or load_catalog(root)
    _, _, uid, gid = resolve_host_user_group()
    overrides = _load_sandbox_overrides(root)
    base_dockerfile = root / cat.sandbox.dockerfile
    local_dockerfile = root / "docker" / "agent.local.Dockerfile"

    extra_args: list[str] = []
    if overrides["extra_apt_packages"]:
        extra_args.extend(["--build-arg", f"EXTRA_APT_PACKAGES={' '.join(overrides['extra_apt_packages'])}"])
    if overrides["extra_pip_packages"]:
        extra_args.extend(["--build-arg", f"EXTRA_PIP_PACKAGES={' '.join(overrides['extra_pip_packages'])}"])

    def _run_docker_build(dockerfile_path: Path, build_args: list[str]) -> None:
        cmd = [
            "docker",
            "build",
            "--build-arg",
            f"HOST_UID={uid}",
            "--build-arg",
            f"HOST_GID={gid}",
            *build_args,
            "-f",
            str(dockerfile_path),
            "-t",
            cat.sandbox.image,
        ]
        for alias in cat.sandbox.image_aliases:
            cmd.extend(["-t", alias])
        cmd.append(str(root))
        proc = subprocess.run(cmd, stdout=sys.stderr, check=False)
        if proc.returncode != 0:
            raise SetupError(f"Docker build failed with exit code {proc.returncode}.")

    if local_dockerfile.is_file():
        base_tags = (cat.sandbox.image, *cat.sandbox.image_aliases)
        if _local_dockerfile_stacks_on_base(local_dockerfile, base_tags):
            _run_docker_build(base_dockerfile, extra_args)
            _run_docker_build(
                local_dockerfile,
                [*extra_args, "--build-arg", f"BASE_IMAGE={cat.sandbox.image}"],
            )
        else:
            _run_docker_build(local_dockerfile, extra_args)
    else:
        _run_docker_build(base_dockerfile, extra_args)

    image_sha = _compute_agent_image_hash(root, uid=uid, gid=gid)
    sha_file = root / ".setup" / "agent-image.sha"
    with contextlib.suppress(OSError):
        sha_file.parent.mkdir(parents=True, exist_ok=True)
        sha_file.write_text(f"{image_sha}\n", encoding="utf-8")


def _docker_image_needs_build(image_name: str, root: Path | None = None) -> bool:
    _, _, uid, gid = resolve_host_user_group()
    proc = subprocess.run(
        ["docker", "image", "inspect", image_name, "--format", "{{.Config.User}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return True
    actual = (proc.stdout or "").strip()
    if actual and actual != f"{uid}:{gid}":
        return True
    if root is not None:
        sha_file = root / ".setup" / "agent-image.sha"
        if sha_file.is_file():
            try:
                recorded = sha_file.read_text(encoding="utf-8").strip()
            except OSError:
                recorded = ""
            if recorded and recorded != _compute_agent_image_hash(root, uid=uid, gid=gid):
                return True
    return False


RESTRICTED_SANDBOX_NETWORK = "study_sandbox_restricted_net"
RESTRICTED_SANDBOX_BRIDGE = "br-sbx-strict"
INSTALLED_FIREWALL_SCRIPT = Path("/usr/local/sbin/toolbox-sandbox-firewall")


def _docker_network_exists(network_name: str) -> bool:
    return (
        subprocess.run(
            ["docker", "network", "inspect", network_name],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )


def _docker_restricted_network_ready(
    network_name: str = RESTRICTED_SANDBOX_NETWORK,
    *,
    expected_bridge: str = RESTRICTED_SANDBOX_BRIDGE,
) -> bool:
    """Return True when the internal restricted sandbox Docker network has expected options."""
    try:
        proc = subprocess.run(
            [
                "docker",
                "network",
                "inspect",
                network_name,
                "--format",
                '{{.Internal}}|{{index .Options "com.docker.network.bridge.name"}}|{{index .Options "com.docker.network.bridge.enable_icc"}}',
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    if proc.returncode != 0:
        return False
    parts = [p.strip() for p in (proc.stdout or "").strip().split("|")]
    return (
        len(parts) == 3
        and parts[0].lower() == "true"
        and parts[1] == expected_bridge
        and parts[2].lower() == "false"
    )


def _ensure_app_venv(app_dir: Path, root_dir: Path | None = None) -> None:
    venv_py = app_dir / ".venv" / "bin" / "python"
    has_uv = shutil.which("uv") is not None
    if not venv_py.is_file():
        if has_uv:
            proc = subprocess.run(["uv", "venv", str(app_dir / ".venv")], capture_output=True, text=True, check=False)
        else:
            proc = subprocess.run(
                [sys.executable, "-m", "venv", str(app_dir / ".venv")], capture_output=True, text=True, check=False
            )
        if proc.returncode != 0:
            raise SetupError(f"Failed creating .venv for {app_dir.name}: {proc.stderr.strip()}")
    repo_root = (root_dir or app_dir.resolve().parents[1]).resolve()
    core_dir = repo_root / "packages" / "toolbox-core"
    has_core = (core_dir / "pyproject.toml").is_file()

    # Install local packages/toolbox-core + app editable package together when fastapi isn't importable yet
    # so personal-toolbox-core always resolves locally before any PyPI lookup.
    chk = subprocess.run([str(venv_py), "-c", "import fastapi"], capture_output=True, check=False)
    if chk.returncode != 0:
        install_specs = ["-e", str(core_dir), "-e", ".[dev]"] if has_core else ["-e", ".[dev]"]
        cmd = (
            ["uv", "pip", "install", "--quiet", "--python", str(venv_py), *install_specs]
            if has_uv
            else [str(venv_py), "-m", "pip", "install", "--quiet", *install_specs]
        )
        proc = subprocess.run(cmd, cwd=app_dir, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SetupError(f"Failed installing dependencies for {app_dir.name}: {proc.stderr.strip()[:300]}")

    # Ensure shared editable personal-toolbox-core package is installed into pre-existing app venvs
    if has_core:
        core_chk = subprocess.run(
            [
                str(venv_py),
                "-c",
                "import pathlib, toolbox_core; print(pathlib.Path(toolbox_core.__file__).resolve())",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        expected_prefix = str(core_dir.resolve())
        already_editable = core_chk.returncode == 0 and core_chk.stdout.strip().startswith(expected_prefix)
        if not already_editable:
            core_cmd = (
                [
                    "uv",
                    "pip",
                    "install",
                    "--quiet",
                    "--python",
                    str(venv_py),
                    "--no-deps",
                    "-e",
                    str(core_dir),
                ]
                if has_uv
                else [str(venv_py), "-m", "pip", "install", "--quiet", "--no-deps", "-e", str(core_dir)]
            )
            core_proc = subprocess.run(core_cmd, cwd=repo_root, capture_output=True, text=True, check=False)
            if core_proc.returncode != 0:
                raise SetupError(
                    f"Failed installing personal-toolbox-core into {app_dir.name} .venv: "
                    f"{(core_proc.stderr or core_proc.stdout).strip()[:300]}"
                )


_FALLBACK_OPTIONAL_SECRET_OWNERS: Mapping[str, tuple[str, ...]] = {
    "TIINGO_API_KEY": ("portfolio",),
    "YOUTUBE_API_KEY": ("language", "learn", "picks"),
    "TMDB_API_KEY": ("picks",),
    "GOOGLE_PLACES_API_KEY": ("radar",),
}


def _collect_shared_vault_credentials(
    *,
    env_paths: Sequence[tuple[str, Path]],
    authorized_origins: Sequence[tuple[str, str]],
    need_gemini_key: bool,
    need_google_client_id: bool,
    need_tiingo_key: bool,
    need_youtube_key: bool = False,
    need_tmdb_key: bool = False,
    need_google_places_key: bool = False,
    need_sentry_backend: bool = False,
    need_sentry_frontend: bool = False,
    optional_secret_keys: Sequence[str] = (),
    catalog: Catalog | None = None,
    open_browser: bool,
    json_output: bool,
    vault_runner: Callable[..., VaultSubmitResult] = run_secret_vault,
    key_prober: Callable[[str], tuple[bool, str]] = probe_gemini_api_key,
) -> tuple[str, ...]:
    selected_app_keys = [app_key for app_key, _ in env_paths]
    requested_optional: list[str] = []
    if need_tiingo_key:
        requested_optional.append("TIINGO_API_KEY")
    if need_youtube_key:
        requested_optional.append("YOUTUBE_API_KEY")
    if need_tmdb_key:
        requested_optional.append("TMDB_API_KEY")
    if need_google_places_key:
        requested_optional.append("GOOGLE_PLACES_API_KEY")
    for raw_opt in optional_secret_keys:
        norm_opt = str(raw_opt).strip().upper()
        if norm_opt and norm_opt not in requested_optional:
            requested_optional.append(norm_opt)

    sections = build_suite_vault_sections(
        authorized_origins=authorized_origins,
        need_gemini_key=need_gemini_key,
        need_google_client_id=need_google_client_id,
        need_tiingo_key=need_tiingo_key,
        need_youtube_key=need_youtube_key,
        need_tmdb_key=need_tmdb_key,
        need_google_places_key=need_google_places_key,
        need_sentry_backend=need_sentry_backend,
        need_sentry_frontend=need_sentry_frontend,
        optional_secret_keys=optional_secret_keys,
        catalog=catalog,
        app_keys=selected_app_keys,
    )
    if not sections:
        return ()

    secret_owners = (
        catalog_optional_secret_apps(catalog, selected_app_keys)
        if catalog is not None
        else {}
    )

    def _on_submit(values: Mapping[str, str]) -> VaultSubmitResult:
        shared_updates: dict[str, str] = {}
        per_app_optional: dict[str, dict[str, str]] = {app_key: {} for app_key in selected_app_keys}
        summary: list[str] = []
        field_errors: dict[str, str] = {}

        if need_gemini_key:
            raw_key = values.get("gemini_api_key", "").strip()
            if not raw_key:
                field_errors["gemini_api_key"] = "Gemini API key is required."
            else:
                ok_key, msg = key_prober(raw_key)
                if not ok_key:
                    field_errors["gemini_api_key"] = msg
                else:
                    shared_updates["GEMINI_API_KEY"] = raw_key
                    summary.append(msg)

        if need_google_client_id:
            raw_cid = values.get("google_oauth_client_id", "").strip()
            if not raw_cid:
                field_errors["google_oauth_client_id"] = "Google OAuth Web Client ID is required."
            else:
                try:
                    shared_updates["GOOGLE_OAUTH_CLIENT_ID"] = extract_google_client_id(raw_cid)
                    summary.append(f"Google OAuth Web Client ID saved across {len(env_paths)} app(s).")
                except ValueError as exc:
                    field_errors["google_oauth_client_id"] = str(exc)

        for env_key in requested_optional:
            fname = optional_secret_field_name(env_key)
            val = values.get(fname, "").strip()
            if not val:
                continue
            owners = secret_owners.get(env_key)
            if not owners:
                fallback = _FALLBACK_OPTIONAL_SECRET_OWNERS.get(env_key)
                owners = (
                    [k for k in selected_app_keys if k in fallback]
                    if fallback is not None
                    else list(selected_app_keys)
                )
            targeted: list[str] = []
            for owner_key in owners:
                if owner_key in per_app_optional:
                    per_app_optional[owner_key][env_key] = val
                    targeted.append(owner_key)
            if targeted:
                if catalog is not None:
                    owner_label = ", ".join(catalog.get(k).name for k in targeted)
                else:
                    owner_label = ", ".join(targeted)
                summary.append(f"{env_key} saved to {owner_label}.")

        if need_sentry_backend:
            dsn = values.get("sentry_backend_dsn", "").strip()
            if dsn and not SENTRY_DSN_RE.match(dsn):
                field_errors["sentry_backend_dsn"] = "Expected a valid https://...@.../project_id Sentry DSN."
            elif dsn:
                shared_updates["SENTRY_BACKEND_DSN"] = dsn
                summary.append("Sentry backend DSN saved.")

        if need_sentry_frontend:
            dsn = values.get("sentry_frontend_dsn", "").strip()
            if dsn and not SENTRY_DSN_RE.match(dsn):
                field_errors["sentry_frontend_dsn"] = "Expected a valid https://...@.../project_id Sentry DSN."
            elif dsn:
                shared_updates["SENTRY_FRONTEND_DSN"] = dsn
                summary.append("Sentry frontend DSN saved.")

        if field_errors:
            return VaultSubmitResult(
                ok=False,
                error="Please fix the highlighted fields below.",
                field_errors=field_errors,
            )

        gen_count = 0
        for app_key, path in env_paths:
            per_app = dict(shared_updates)
            per_app.update(per_app_optional.get(app_key, {}))
            generated, _ = upsert_env_file(path, per_app, ensure_app_secret=True)
            if generated:
                gen_count += 1
        if gen_count:
            summary.append(f"Generated distinct 64-hex APP_SECRET_KEY for {gen_count} app(s) (chmod 600).")
        return VaultSubmitResult(ok=True, summary=tuple(summary))

    result = vault_runner(
        title="Personal Toolbox Credentials",
        subtitle=(
            f"Enter credentials once to configure {len(env_paths)} selected app(s) "
            "(written directly to chmod 600 .env files)."
        ),
        sections=sections,
        on_submit=_on_submit,
        open_browser=open_browser,
        on_ready=_build_vault_ready_callback(json_output=json_output),
    )
    return result.summary


def _resolve_selected_apps(raw_apps: Any, catalog: Catalog) -> list[str]:
    if raw_apps is None:
        return []
    if isinstance(raw_apps, str):
        if raw_apps.strip().lower() == "all":
            return list(catalog.apps.keys())
        keys = [k.strip().lower() for k in raw_apps.split(",") if k.strip()]
    elif isinstance(raw_apps, list):
        keys = [str(k).strip().lower() for k in raw_apps if str(k).strip()]
    else:
        raise AgentAnswersError("Field 'apps' must be a list of app keys or 'all'.")
    deduped = list(dict.fromkeys(keys))
    for k in deduped:
        if k not in catalog.apps:
            raise AgentAnswersError(
                f"Unknown app key '{k}' in 'apps'. Valid keys: {', '.join(catalog.apps)}"
            )
    return deduped


def _read_existing_allowlist(al_file: Path | None, env_map: Mapping[str, str]) -> dict[str, Any]:
    """Retain the full policy when changing roles. Never overwrite unreadable policies."""
    if al_file is not None:
        try:
            doc = json.loads(al_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            raise SetupError(f"Cannot read allowlist {al_file}: {exc}") from exc
        else:
            if not isinstance(doc, dict) or any(
                not isinstance(doc.get(field, {}), dict) for field in ("limits", "model_defaults", "models")
            ):
                raise SetupError(f"Invalid allowlist policy in {al_file}.")
            for role in ("admins", "members"):
                raw = doc.get(role, [])
                if not isinstance(raw, list) or not all(isinstance(email, str) for email in raw):
                    raise SetupError(f"Expected a list of emails for {role} in {al_file}.")
                doc[role] = _parse_emails(raw, role)
            return doc
    return {
        "admins": _parse_emails(env_map.get("ADMIN_EMAILS"), "ADMIN_EMAILS"),
        "members": _parse_emails(env_map.get("MEMBER_EMAILS"), "MEMBER_EMAILS"),
    }


def _resolve_activity_file_path(
    app_dir: Path,
    runtime_dir: str,
    *,
    is_macos: bool,
    is_linux: bool,
    service_scope: str,
) -> str:
    if is_macos or not is_linux or service_scope == "local":
        return str(app_dir / "data" / ".last-active")
    if service_scope == "user":
        _, _, uid, _ = resolve_host_user_group()
        xdg_runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip() or f"/run/user/{uid}"
        return f"{xdg_runtime.rstrip('/')}/{runtime_dir}/last-active"
    return f"/run/{runtime_dir}/last-active"


def _compute_host_apply_reasons(
    root: Path,
    cat: Catalog,
    *,
    union_apps: Sequence[str],
    service_scope: str,
    setup_firewall: bool,
    install_systemd: bool,
    check_docker: bool,
    backup_cfg: Mapping[str, Any] | None,
    wake_mode: str,
    system_systemd_dir: Path,
    pre_shutdown_hook_path: Path,
    dry_run: bool,
    installed_firewall_script_path: Path | None = None,
) -> list[str]:
    """Check live host state (unit existence/content hash & firewall) to see if apply-host.sh is needed."""
    reasons: list[str] = []
    out_dir = root / "ops" / "generated"
    backup_enabled = bool(
        backup_cfg
        and (
            backup_cfg.get("enabled") is True
            or (backup_cfg.get("enabled", True) and str(backup_cfg.get("target") or "").strip())
        )
    )

    def _needs_file(gen_path: Path, dst_path: Path) -> bool:
        if dry_run:
            return not dst_path.is_file() or (gen_path.is_file() and not _files_match(gen_path, dst_path))
        return not _files_match(gen_path, dst_path)

    # 1. Sandbox firewall networks (open + restricted internal), installed script hash, & service
    if setup_firewall:
        fw_src = root / cat.sandbox.firewall_script
        fw_dst = (
            installed_firewall_script_path
            if installed_firewall_script_path is not None
            else INSTALLED_FIREWALL_SCRIPT
        )
        fw_gen = out_dir / "study-sandbox-firewall.service"
        fw_sys = system_systemd_dir / "study-sandbox-firewall.service"
        net_missing = check_docker and not _docker_network_exists(cat.sandbox.network)
        restricted_net_missing = check_docker and not _docker_restricted_network_ready(
            RESTRICTED_SANDBOX_NETWORK,
            expected_bridge=RESTRICTED_SANDBOX_BRIDGE,
        )
        fw_script_stale = install_systemd and fw_src.is_file() and _needs_file(fw_src, fw_dst)
        fw_unit_needed = install_systemd and (
            _needs_file(fw_gen, fw_sys)
            or fw_script_stale
            or not _systemctl_is_active("study-sandbox-firewall.service")
        )
        if net_missing or restricted_net_missing or fw_unit_needed:
            detail_parts: list[str] = []
            if net_missing:
                detail_parts.append(f"missing {cat.sandbox.network}")
            if restricted_net_missing:
                detail_parts.append(
                    f"missing/misconfigured {RESTRICTED_SANDBOX_NETWORK} ({RESTRICTED_SANDBOX_BRIDGE})"
                )
            if fw_script_stale:
                detail_parts.append(f"stale {fw_dst}")
            if detail_parts:
                reasons.append(
                    f"study-sandbox-firewall.service / Docker sandbox network ({', '.join(detail_parts)})"
                )
            else:
                reasons.append("study-sandbox-firewall.service / Docker sandbox network")

    # 2. System app units (ONLY when service_scope == "system" and install_systemd)
    if install_systemd and service_scope == "system":
        for key in union_apps:
            svc = f"{cat.get(key).service_name}.service"
            if _needs_file(out_dir / svc, system_systemd_dir / svc) or not _systemctl_is_active(svc):
                reasons.append(f"{svc} (system unit)")

    # 3. Backup timer & pre-shutdown hook
    if install_systemd and backup_enabled:
        bkp_needs = (
            _needs_file(out_dir / "suite-backup.service", system_systemd_dir / "suite-backup.service")
            or _needs_file(out_dir / "suite-backup.timer", system_systemd_dir / "suite-backup.timer")
            or _needs_file(out_dir / "toolbox-pre-shutdown-backup", pre_shutdown_hook_path)
            or not _systemctl_is_active("suite-backup.timer")
        )
        if bkp_needs:
            reasons.append("suite-backup.timer & pre-shutdown backup hook")

    # 4. GCE Wake sync & idle-shutdown timers
    if install_systemd and wake_mode == "gce":
        wake_needs = (
            _needs_file(root / "host" / "allowlist_sync.py", Path("/usr/local/bin/wake-hub-sync"))
            or _needs_file(out_dir / "wake-hub-sync.service", system_systemd_dir / "wake-hub-sync.service")
            or _needs_file(out_dir / "wake-hub-sync.timer", system_systemd_dir / "wake-hub-sync.timer")
            or _needs_file(root / "host" / "devbox-idle-shutdown", Path("/usr/local/sbin/devbox-idle-shutdown"))
            or _needs_file(out_dir / "devbox-idle-shutdown.service", system_systemd_dir / "devbox-idle-shutdown.service")
            or _needs_file(out_dir / "devbox-idle-shutdown.timer", system_systemd_dir / "devbox-idle-shutdown.timer")
            or not _systemctl_is_active("wake-hub-sync.timer")
            or not _systemctl_is_active("devbox-idle-shutdown.timer")
        )
        if wake_needs:
            reasons.append("GCE wake-hub-sync.timer & devbox-idle-shutdown.timer")

    return reasons


def run_agent_install(
    root_dir: Path,
    *,
    answers_path: Path | None,
    json_output: bool = False,
    dry_run: bool = False,
    vault_runner: Callable[..., VaultSubmitResult] = run_secret_vault,
    key_prober: Callable[[str], tuple[bool, str]] = probe_gemini_api_key,
    docker_runner: Callable[..., None] = build_agent_image,
    check_docker: bool = True,
    bootstrap_venvs: bool = True,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
    pre_shutdown_hook_path: Path | None = None,
    cloudflared_system_config: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    """Execute one resumable, non-interactive multi-app install pass (or read-only dry-run plan)."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    u_dir = user_systemd_dir if user_systemd_dir is not None else default_user_systemd_dir()
    s_dir = system_systemd_dir if system_systemd_dir is not None else default_system_systemd_dir()
    hook_bin = (
        pre_shutdown_hook_path
        if pre_shutdown_hook_path is not None
        else Path("/usr/local/bin/toolbox-pre-shutdown-backup")
    )
    resume_cmd = (
        f"./setup.sh --agent --answers {answers_path} --json"
        if answers_path is not None
        else "./setup.sh --agent --json"
    )

    try:
        answers = load_agent_answers(answers_path)
        warnings: list[str] = []
        next_steps: list[str] = []

        # 1. Validate required non-secret choices
        missing: list[MissingField] = []
        selected_apps = _resolve_selected_apps(answers.get("apps"), cat)
        if not selected_apps:
            existing = [
                k for k in discover_configured_apps(root, cat) if cat.get(k).env_path(root).is_file()
            ]
            if existing:
                selected_apps = existing
            else:
                missing.append(
                    MissingField(
                        field="apps",
                        question="Which Personal Toolbox apps would you like to install?",
                        options=tuple(cat.apps.keys()),
                        default="all",
                    )
                )

        hosting_mode = str(answers.get("hosting_mode") or "").strip().lower()
        if not hosting_mode:
            missing.append(
                MissingField(
                    field="hosting_mode",
                    question="Run locally on 127.0.0.1 or behind your own HTTPS domain (e.g. Cloudflare Tunnel)?",
                    options=("local", "domain"),
                    default="local",
                )
            )
        elif hosting_mode not in {"local", "domain"}:
            raise AgentAnswersError("hosting_mode must be 'local' or 'domain'.")

        base_domain = str(answers.get("base_domain") or "").strip().lower().strip(".")
        if hosting_mode == "domain":
            if not base_domain:
                missing.append(
                    MissingField(
                        field="base_domain",
                        question="What base domain will host your Toolbox apps (e.g. example.com -> study.example.com, spending.example.com)?",
                    )
                )
            elif not _DOMAIN_RE.match(base_domain):
                raise AgentAnswersError(f"Invalid base_domain: {base_domain!r}")

        admin_emails = _parse_emails(answers.get("admin_emails"), "admin_emails")
        if not admin_emails:
            missing.append(
                MissingField(
                    field="admin_emails",
                    question="Which Google email address(es) should have admin access?",
                )
            )

        if missing:
            raise AgentNeedsInputError(
                "One or more non-secret installation choices are needed before continuing.",
                missing,
                context={"resume_command": resume_cmd},
            )

        member_emails = _parse_emails(answers.get("member_emails"), "member_emails")
        wake_mode = str(answers.get("wake_mode") or "none").strip().lower()
        if wake_mode not in {"none", "gce"}:
            raise AgentAnswersError("wake_mode must be 'none' or 'gce'.")

        if wake_mode == "none":
            wake_origin = ""
        else:
            wake_origin = str(answers.get("wake_origin") or "").strip().rstrip("/")
            if not wake_origin and hosting_mode == "domain" and base_domain:
                wake_origin = f"https://wake.{base_domain}"
            if wake_origin and not _ORIGIN_RE.match(wake_origin):
                raise AgentAnswersError(f"Invalid wake_origin URL: {wake_origin!r}")

        raw_auth_mode = str(answers.get("admin_auth_mode") or "api_key").strip().lower()
        if raw_auth_mode not in {"api_key", "antigravity"}:
            raise AgentAnswersError("admin_auth_mode must be 'api_key' or 'antigravity'.")

        is_macos = sys.platform == "darwin"
        is_linux = sys.platform.startswith("linux")
        if is_macos:
            warnings.append(
                "macOS Docker Desktop bridge lacks Linux iptables egress/metadata firewall isolation; "
                "sandbox containers are not restricted from host/LAN traffic by iptables."
            )

        try:
            service_scope = resolve_service_scope(
                answers.get("service_scope"),
                hosting_mode=hosting_mode,
                catalog=cat,
                platform_name=sys.platform,
                system_systemd_dir=s_dir,
            )
        except ValueError as exc:
            raise AgentAnswersError(str(exc)) from exc

        local_dev_bypass = hosting_mode == "local" and _parse_bool(answers.get("local_dev_bypass"), default=False)
        if "enable_cross_app_bridges" in answers:
            enable_bridge = _parse_bool(answers.get("enable_cross_app_bridges"), default=True)
        else:
            enable_bridge = _parse_bool(answers.get("enable_portfolio_spending_bridge"), default=True)
        tiingo_enabled = _parse_bool(answers.get("tiingo_enabled"), default=False)
        youtube_enabled = _parse_bool(answers.get("youtube_enabled"), default=False)
        tmdb_enabled = _parse_bool(answers.get("tmdb_enabled"), default=False)
        google_places_enabled = _parse_bool(answers.get("google_places_enabled"), default=False)
        sentry_enabled = _parse_bool(answers.get("sentry_enabled"), default=False)
        open_browser = _parse_bool(answers.get("open_browser"), default=True)
        rotate_secrets = _parse_bool(answers.get("rotate_secrets"), default=False)
        skip_image_build = _parse_bool(answers.get("skip_image_build"), default=False)
        build_image = (not skip_image_build) and _parse_bool(answers.get("build_image"), default=True)
        rebuild_image = _parse_bool(answers.get("rebuild_image"), default=False)
        setup_firewall = _parse_bool(answers.get("setup_firewall"), default=True)
        install_systemd = _parse_bool(
            answers.get("install_systemd"),
            default=(is_linux and service_scope in {"user", "system"}),
        )

        # Discover existing configured siblings so bridges, secret reuse, allowlist dir & ops cover the whole suite
        configured_existing = [
            k for k in discover_configured_apps(root, cat) if cat.get(k).env_path(root).is_file()
        ]
        union_apps = list(dict.fromkeys([*selected_apps, *configured_existing]))
        pre_existing_envs: dict[str, dict[str, str]] = {
            k: parse_env_file(cat.get(k).env_path(root)) for k in union_apps
        }

        # Resolve per-app allowlist directory (inheriting sibling allowlist dir when omitted in wake_mode='none')
        if answers.get("allowlist_dir"):
            allowlist_dir = Path(str(answers["allowlist_dir"])).expanduser().resolve()
        elif wake_mode == "gce":
            allowlist_dir = Path("/var/lib/wake-hub/allowlists")
        else:
            inherited_dir: Path | None = None
            for sib_key in configured_existing:
                raw_al = pre_existing_envs.get(sib_key, {}).get("ALLOWLIST_FILE", "").strip()
                if raw_al and not is_portal_allowlist_dir(Path(raw_al).expanduser().parent):
                    inherited_dir = Path(raw_al).expanduser().resolve().parent
                    break
            allowlist_dir = inherited_dir or (Path.home() / ".config" / "toolbox" / "allowlists").resolve()

        if wake_mode == "none" and is_portal_allowlist_dir(allowlist_dir):
            raise AgentAnswersError(
                f"Wake Portal manages {allowlist_dir}. Choose a separate allowlist_dir for local policies."
            )

        # Resolve per-app allowlists, preserving existing allowlist members/admins on re-run
        raw_access = answers.get("app_access") or {}
        if not isinstance(raw_access, dict):
            raise AgentAnswersError("Field 'app_access' must be a JSON object keyed by app key.")
        per_app_access: dict[str, dict[str, list[str]]] = {}
        existing_policies: dict[str, dict[str, Any]] = {}
        for key in selected_apps:
            ov = raw_access.get(key) or {}
            if not isinstance(ov, dict):
                raise AgentAnswersError(f"app_access.{key} must be an object with admins/members.")
            desired_admins = (
                _parse_emails(ov.get("admins"), f"app_access.{key}.admins")
                if "admins" in ov
                else list(admin_emails)
            ) or list(admin_emails)
            desired_members = (
                _parse_emails(ov.get("members"), f"app_access.{key}.members")
                if "members" in ov
                else list(member_emails)
            )
            al_file = allowlist_dir / f"{key}.json"
            existing_policies[key] = _read_existing_allowlist(
                al_file, pre_existing_envs.get(key, {})
            )
            existing_admins = existing_policies[key]["admins"]
            existing_members = existing_policies[key]["members"]
            merged_admins = list(dict.fromkeys([*existing_admins, *desired_admins]))
            admin_set = set(merged_admins)
            merged_members = [
                m for m in dict.fromkeys([*existing_members, *desired_members]) if m not in admin_set
            ]
            per_app_access[key] = {"admins": merged_admins, "members": merged_members}

        # 2. Check Docker prerequisite before changing host state (non-fatal during dry-run)
        docker_ready = False
        if check_docker:
            if shutil.which("docker") is None:
                if dry_run:
                    warnings.append("Docker CLI not found in PATH.")
                else:
                    raise AgentNeedsActionError(
                        "Docker is required to run sandboxed AI turns.",
                        action="install_docker",
                        instructions=(
                            "Install Docker Engine (Linux) or Docker Desktop (macOS/Windows WSL2).",
                            "Verify `docker info` succeeds for your user, then rerun setup.",
                        ),
                        links=({"label": "Docker Install Guide", "url": "https://docs.docker.com/engine/install/"},),
                        resume_command=resume_cmd,
                    )
            else:
                dproc = subprocess.run(["docker", "info"], capture_output=True, text=True, check=False)
                if dproc.returncode != 0:
                    if dry_run:
                        warnings.append("Docker daemon is not currently reachable.")
                    else:
                        raise AgentNeedsActionError(
                            "Docker is installed, but the Docker daemon is not reachable.",
                            action="start_docker",
                            instructions=(
                                "Start Docker (`sudo systemctl enable --now docker` on Linux, or open Docker Desktop).",
                                "Ensure your user is in the docker group (`sudo usermod -aG docker $USER`) and start a fresh shell.",
                            ),
                            resume_command=resume_cmd,
                        )
                else:
                    docker_ready = True

        # 3. Bootstrap app virtualenvs & prepare/write non-secret .env updates
        env_paths: list[tuple[str, Path]] = []
        authorized_origins: list[tuple[str, str]] = []
        app_origin_map: dict[str, str] = {}
        app_extra_origins_map: dict[str, dict[str, str]] = {}
        existing_envs: dict[str, dict[str, str]] = {k: dict(v) for k, v in pre_existing_envs.items()}
        env_plan: dict[str, dict[str, Any]] = {}

        for key in selected_apps:
            spec = cat.get(key)
            app_dir = spec.app_dir(root)
            if not app_dir.is_dir():
                raise SetupError(f"App directory missing in monorepo: {app_dir}")
            if bootstrap_venvs and not dry_run:
                _ensure_app_venv(app_dir, root_dir=root)

            env_path = spec.env_path(root)
            env_paths.append((key, env_path))
            existing_env = dict(existing_envs.get(key, {}))

            eff_main_port = resolve_effective_main_port(spec, existing_env)
            eff_extra_ports = resolve_effective_extra_ports(spec, existing_env)
            origin = (
                spec.domain_origin(base_domain)
                if hosting_mode == "domain"
                else f"http://127.0.0.1:{eff_main_port}"
            )
            authorized_origins.append((spec.name, origin))
            app_origin_map[key] = origin

            al_file = allowlist_dir / f"{key}.json"
            if wake_mode == "none" and not dry_run:
                _atomic_write_json(
                    al_file,
                    {
                        **existing_policies[key],
                        **per_app_access[key],
                        "updated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    },
                    mode=0o600,
                )

            activity_path = _resolve_activity_file_path(
                app_dir,
                spec.runtime_dir,
                is_macos=is_macos,
                is_linux=is_linux,
                service_scope=service_scope,
            )

            updates: dict[str, str] = {
                spec.origin_env: origin,
                spec.port_env: str(eff_main_port),
                "BASE_DOMAIN": base_domain if hosting_mode == "domain" else "",
                "WAKE_ORIGIN": wake_origin,
                "ALLOWLIST_FILE": str(al_file),
                "ADMIN_EMAILS": ",".join(per_app_access[key]["admins"]),
                "MEMBER_EMAILS": ",".join(per_app_access[key]["members"]),
                "ADMIN_AUTH_MODE": raw_auth_mode,
                spec.agent_image_env: cat.sandbox.image,
                spec.sandbox_network_env: cat.sandbox.network,
                spec.activity_env: activity_path,
                "MEMBER_MONTHLY_TOKEN_LIMIT": str(
                    answers.get(
                        "member_monthly_token_limit",
                        existing_env.get("MEMBER_MONTHLY_TOKEN_LIMIT", "0"),
                    )
                ).strip(),
                "SENTRY_ENVIRONMENT": str(
                    answers.get(
                        "sentry_environment",
                        existing_env.get(
                            "SENTRY_ENVIRONMENT",
                            "production" if hosting_mode == "domain" else "development",
                        ),
                    )
                ).strip(),
            }
            if answers.get("admin_gemini_dir"):
                updates["ADMIN_GEMINI_DIR"] = str(answers["admin_gemini_dir"]).strip()

            extra_origins = (
                spec.extra_domain_origins(base_domain)
                if hosting_mode == "domain"
                else {ek: f"http://127.0.0.1:{ep}" for ek, ep in eff_extra_ports.items()}
            )
            app_extra_origins_map[key] = extra_origins
            for extra_key, extra_env in spec.extra_origin_envs.items():
                if extra_key in extra_origins:
                    updates[extra_env] = extra_origins[extra_key]

            if local_dev_bypass:
                updates[spec.dev_bypass_env] = per_app_access[key]["admins"][0]
            elif hosting_mode == "domain" or ("local_dev_bypass" in answers and not local_dev_bypass):
                updates[spec.dev_bypass_env] = ""

            set_keys = sorted(k for k, v in updates.items() if v != "")
            clear_keys = sorted(k for k, v in updates.items() if v == "")
            env_plan[key] = {
                "env_path": str(env_path),
                "set_keys": set_keys,
                "clear_keys": clear_keys,
                "ensure_app_secret": True,
            }

            if dry_run:
                merged_sim = dict(existing_env)
                merged_sim.update(updates)
                existing_envs[key] = merged_sim
            else:
                upsert_env_file(env_path, updates, ensure_app_secret=True)
                existing_envs[key] = parse_env_file(env_path)

        if wake_mode == "gce" and wake_origin:
            authorized_origins.append(("Wake Portal", wake_origin))

        # Auto-wire cross-app localhost bridges across the UNION of configured + selected apps
        bridges_wired: list[str] = []
        if enable_bridge:
            union_set = set(union_apps)
            for key in union_apps:
                spec = cat.get(key)
                for bridge in consumed_bridges(spec):
                    if bridge.from_app not in union_set:
                        continue
                    prov_key = bridge.from_app
                    prov_spec = cat.get(prov_key)
                    if not prov_spec.provides_bridge:
                        continue
                    prov_env = existing_envs.setdefault(prov_key, parse_env_file(prov_spec.env_path(root)))
                    cons_env = existing_envs.setdefault(key, parse_env_file(spec.env_path(root)))
                    prov_port = resolve_effective_main_port(prov_spec, prov_env)
                    bridge_url = prov_spec.provides_bridge.url_template.format(port=prov_port)
                    tok = (
                        prov_env.get(prov_spec.provides_bridge.token_env, "").strip()
                        or cons_env.get(bridge.token_env, "").strip()
                        or secrets.token_hex(32)
                    )
                    if dry_run:
                        prov_plan = env_plan.setdefault(
                            prov_key,
                            {
                                "env_path": str(prov_spec.env_path(root)),
                                "set_keys": [],
                                "clear_keys": [],
                                "ensure_app_secret": True,
                            },
                        )
                        if prov_spec.provides_bridge.token_env not in prov_plan["set_keys"]:
                            prov_plan["set_keys"] = sorted(
                                {*prov_plan["set_keys"], prov_spec.provides_bridge.token_env}
                            )
                        cons_plan = env_plan.setdefault(
                            key,
                            {
                                "env_path": str(spec.env_path(root)),
                                "set_keys": [],
                                "clear_keys": [],
                                "ensure_app_secret": True,
                            },
                        )
                        cons_plan["set_keys"] = sorted(
                            {*cons_plan["set_keys"], bridge.url_env, bridge.token_env}
                        )
                    else:
                        upsert_env_file(
                            prov_spec.env_path(root),
                            {prov_spec.provides_bridge.token_env: tok},
                            ensure_app_secret=True,
                        )
                        upsert_env_file(
                            spec.env_path(root),
                            {
                                bridge.url_env: bridge_url,
                                bridge.token_env: tok,
                            },
                            ensure_app_secret=True,
                        )
                    prov_env[prov_spec.provides_bridge.token_env] = tok
                    cons_env[bridge.url_env] = bridge_url
                    cons_env[bridge.token_env] = tok
                    bridges_wired.append(f"{prov_key}->{key}")

        # 4. Sibling secret reuse (in-process) + shared localhost browser vault for missing creds
        refreshed_envs = (
            {k: dict(existing_envs[k]) for k, _ in env_paths}
            if dry_run
            else {k: parse_env_file(p) for k, p in env_paths}
        )
        any_members = any(bool(per_app_access[k]["members"]) for k in selected_apps)
        gemini_required = raw_auth_mode == "api_key" or any_members
        oauth_required = not local_dev_bypass

        reusable_gemini_source = ""
        reusable_gemini_value = ""
        reusable_oauth_source = ""
        reusable_oauth_value = ""
        if not rotate_secrets:
            for sib_key in union_apps:
                sib_env = existing_envs.get(sib_key, {})
                if not reusable_gemini_value and is_configured_value(sib_env.get("GEMINI_API_KEY")):
                    reusable_gemini_source = sib_key
                    reusable_gemini_value = sib_env["GEMINI_API_KEY"].strip()
                if not reusable_oauth_value and is_configured_value(sib_env.get("GOOGLE_OAUTH_CLIENT_ID")):
                    reusable_oauth_source = sib_key
                    reusable_oauth_value = sib_env["GOOGLE_OAUTH_CLIENT_ID"].strip()

        secrets_reused: dict[str, dict[str, Any]] = {}
        reused_oauth_apps: list[str] = []
        reused_gemini_apps: list[str] = []
        if not rotate_secrets:
            for app_key, ep in env_paths:
                reuse_updates: dict[str, str] = {}
                if (
                    not is_configured_value(refreshed_envs[app_key].get("GEMINI_API_KEY"))
                    and reusable_gemini_value
                ):
                    reuse_updates["GEMINI_API_KEY"] = reusable_gemini_value
                    reused_gemini_apps.append(app_key)
                if (
                    oauth_required
                    and not is_configured_value(refreshed_envs[app_key].get("GOOGLE_OAUTH_CLIENT_ID"))
                    and reusable_oauth_value
                ):
                    reuse_updates["GOOGLE_OAUTH_CLIENT_ID"] = reusable_oauth_value
                    reused_oauth_apps.append(app_key)
                if reuse_updates:
                    if dry_run:
                        env_plan[app_key]["set_keys"] = sorted(
                            {*env_plan[app_key]["set_keys"], *reuse_updates.keys()}
                        )
                        refreshed_envs[app_key].update(reuse_updates)
                    else:
                        # Always generates a fresh distinct per-app APP_SECRET_KEY via ensure_app_secret=True
                        upsert_env_file(ep, reuse_updates, ensure_app_secret=True)
                        refreshed_envs[app_key] = parse_env_file(ep)

        if reused_gemini_apps:
            secrets_reused["GEMINI_API_KEY"] = {
                "from_app": reusable_gemini_source,
                "to_apps": reused_gemini_apps,
            }
        if reused_oauth_apps:
            secrets_reused["GOOGLE_OAUTH_CLIENT_ID"] = {
                "from_app": reusable_oauth_source,
                "to_apps": reused_oauth_apps,
            }

        need_gemini = gemini_required and (
            rotate_secrets or any(not is_configured_value(e.get("GEMINI_API_KEY")) for e in refreshed_envs.values())
        )
        need_oauth = oauth_required and (
            rotate_secrets
            or any(not is_configured_value(e.get("GOOGLE_OAUTH_CLIENT_ID")) for e in refreshed_envs.values())
        )
        opt_secret_apps = catalog_optional_secret_apps(cat, list(refreshed_envs.keys()))
        tiingo_apps = opt_secret_apps.get("TIINGO_API_KEY", [])
        need_tiingo = (
            tiingo_enabled
            and bool(tiingo_apps)
            and (
                rotate_secrets
                or any(
                    not is_configured_value(refreshed_envs[k].get("TIINGO_API_KEY"))
                    for k in tiingo_apps
                )
            )
        )
        youtube_apps = opt_secret_apps.get("YOUTUBE_API_KEY", [])
        need_youtube = (
            youtube_enabled
            and bool(youtube_apps)
            and (
                rotate_secrets
                or any(
                    not is_configured_value(refreshed_envs[k].get("YOUTUBE_API_KEY"))
                    for k in youtube_apps
                )
            )
        )
        tmdb_apps = opt_secret_apps.get("TMDB_API_KEY", [])
        need_tmdb = (
            tmdb_enabled
            and bool(tmdb_apps)
            and (
                rotate_secrets
                or any(
                    not is_configured_value(refreshed_envs[k].get("TMDB_API_KEY"))
                    for k in tmdb_apps
                )
            )
        )
        places_apps = opt_secret_apps.get("GOOGLE_PLACES_API_KEY", [])
        need_google_places = (
            google_places_enabled
            and bool(places_apps)
            and (
                rotate_secrets
                or any(
                    not is_configured_value(refreshed_envs[k].get("GOOGLE_PLACES_API_KEY"))
                    for k in places_apps
                )
            )
        )
        need_sentry_be = sentry_enabled and (
            rotate_secrets or any(not is_configured_value(e.get("SENTRY_BACKEND_DSN")) for e in refreshed_envs.values())
        )
        need_sentry_fe = sentry_enabled and (
            rotate_secrets
            or any(not is_configured_value(e.get("SENTRY_FRONTEND_DSN")) for e in refreshed_envs.values())
        )

        missing_secret_names: list[str] = []
        if need_gemini:
            missing_secret_names.append("GEMINI_API_KEY")
        if need_oauth:
            missing_secret_names.append("GOOGLE_OAUTH_CLIENT_ID")
        if need_tiingo:
            missing_secret_names.append("TIINGO_API_KEY")
        if need_youtube:
            missing_secret_names.append("YOUTUBE_API_KEY")
        if need_tmdb:
            missing_secret_names.append("TMDB_API_KEY")
        if need_google_places:
            missing_secret_names.append("GOOGLE_PLACES_API_KEY")
        if need_sentry_be:
            missing_secret_names.append("SENTRY_BACKEND_DSN")
        if need_sentry_fe:
            missing_secret_names.append("SENTRY_FRONTEND_DSN")

        # Whenever sibling OAuth reuse skips the vault, remind user to register Authorized JS Origin(s) & DNS
        if reused_oauth_apps and not need_oauth:
            new_origins = [app_origin_map[k] for k in reused_oauth_apps if k in app_origin_map]
            next_steps.append(
                f"Reused GOOGLE_OAUTH_CLIENT_ID from '{reusable_oauth_source}'. "
                "Add these Authorized JavaScript origin(s) in Google Cloud Console "
                f"(APIs & Services -> Credentials): {', '.join(new_origins)}."
            )
            if hosting_mode == "domain" and base_domain:
                dns_hosts: list[str] = []
                for app_key in reused_oauth_apps:
                    sp = cat.get(app_key)
                    dns_hosts.append(f"{sp.main_subdomain}.{base_domain}")
                    for extra_sub in sp.extra_subdomains.values():
                        dns_hosts.append(f"{extra_sub}.{base_domain}")
                dns_hosts = list(dict.fromkeys(dns_hosts))
                dns_cmds = " && ".join(f"cloudflared tunnel route dns <tunnel-name> {h}" for h in dns_hosts)
                next_steps.append(f"Route DNS for the newly added hostname(s): {dns_cmds}")

        explicit_backup_cfg = answers.get("backup") if isinstance(answers.get("backup"), dict) else None
        if explicit_backup_cfg is not None:
            backup_cfg: dict[str, Any] | None = explicit_backup_cfg
        else:
            existing_bkp = load_backup_config(root)
            backup_cfg = existing_bkp if existing_bkp else None
        image_needs_build = (
            docker_ready and (rebuild_image or _docker_image_needs_build(cat.sandbox.image, root=root))
        )

        # Dry-run short-circuit: compute full plan without mutating disk or executing host commands
        if dry_run:
            ops_plan = plan_ops_files(
                root,
                cat,
                selected_apps=selected_apps,
                hosting_mode=hosting_mode,
                base_domain=base_domain,
                wake_mode=wake_mode,
                backup_cfg=backup_cfg,
                service_scope=service_scope,
            )
            host_apply_reasons = (
                _compute_host_apply_reasons(
                    root,
                    cat,
                    union_apps=union_apps,
                    service_scope=service_scope,
                    setup_firewall=setup_firewall,
                    install_systemd=install_systemd,
                    check_docker=docker_ready,
                    backup_cfg=backup_cfg,
                    wake_mode=wake_mode,
                    system_systemd_dir=s_dir,
                    pre_shutdown_hook_path=hook_bin,
                    dry_run=True,
                )
                if is_linux
                else []
            )
            user_units_planned = (
                [f"{cat.get(k).service_name}.service" for k in union_apps]
                if (is_linux and install_systemd and service_scope == "user")
                else []
            )
            if skip_image_build and image_needs_build:
                next_steps.append(
                    "Sandbox image build is skipped; run `./setup.sh build-image` before starting AI turns."
                )
            if hosting_mode == "domain":
                next_steps.append(
                    f"Configure Cloudflare Tunnel using {root}/ops/generated/cloudflared-config.yml."
                )
            return EXIT_OK, {
                "ok": True,
                "status": "dry_run",
                "dry_run": True,
                "message": (
                    f"Dry-run plan for {len(selected_apps)} Personal Toolbox app(s): "
                    f"{', '.join(selected_apps)} (no files modified)."
                ),
                "apps": selected_apps,
                "all_suite_apps": union_apps,
                "hosting_mode": hosting_mode,
                "service_scope": service_scope,
                "env_plan": env_plan,
                "bridges_wired": bridges_wired,
                "secrets": {
                    "missing": missing_secret_names,
                    "reusable_from_siblings": secrets_reused,
                    "vault_required": bool(missing_secret_names),
                },
                "ops_files": ops_plan["planned_files"],
                "stale_ops_to_prune": ops_plan["stale_files"],
                "service_actions": {
                    "scope": service_scope,
                    "install_systemd": install_systemd,
                    "user_units": user_units_planned,
                    "host_apply_required": bool(host_apply_reasons),
                    "host_apply_script": str(root / "ops" / "generated" / "apply-host.sh"),
                    "host_apply_reasons": host_apply_reasons,
                    "image_build_needed": bool(build_image and image_needs_build),
                },
                "warnings": warnings,
                "next_steps": next_steps,
            }

        # Execute browser vault ONLY if missing credentials remain after sibling reuse
        vault_summary = _collect_shared_vault_credentials(
            env_paths=env_paths,
            authorized_origins=authorized_origins,
            need_gemini_key=need_gemini,
            need_google_client_id=need_oauth,
            need_tiingo_key=need_tiingo,
            need_youtube_key=need_youtube,
            need_tmdb_key=need_tmdb,
            need_google_places_key=need_google_places,
            need_sentry_backend=need_sentry_be,
            need_sentry_frontend=need_sentry_fe,
            catalog=cat,
            open_browser=open_browser,
            json_output=json_output,
            vault_runner=vault_runner,
            key_prober=key_prober,
        )

        # 5. Build shared sandbox image once (decoupled via skip_image_build / build_image)
        image_built = False
        if check_docker and build_image and image_needs_build:
            docker_runner(root, cat)
            image_built = True
        elif check_docker and not build_image and image_needs_build:
            next_steps.append(
                "Sandbox Docker image not built yet (skipped); run `./setup.sh build-image` before starting AI turns."
            )

        # 6. Persist optional backup config (preserving existing .setup/backup.json when answers omit "backup")
        if explicit_backup_cfg is not None and (
            explicit_backup_cfg.get("enabled") or (root / ".setup" / "backup.json").is_file()
        ):
            save_backup_config(root, dict(explicit_backup_cfg))

        # 7. Render ops/generated/ (unions all configured + selected apps, prunes stale units, generates apply-host.sh)
        generated_ops = render_ops_files(
            root,
            cat,
            selected_apps=selected_apps,
            hosting_mode=hosting_mode,
            base_domain=base_domain,
            wake_mode=wake_mode,
            wake_origin=wake_origin,
            app_access=per_app_access,
            backup_cfg=backup_cfg,
            service_scope=service_scope,
            cloudflared_system_config=cloudflared_system_config,
        )

        # 8. Host-level pieces (firewall, system units if scope=='system', backup/wake timers):
        #    Check live state (no sticky skip traps!) and emit AT MOST ONE apply-host.sh action.
        apply_host_script = root / "ops" / "generated" / "apply-host.sh"
        if is_linux:
            host_apply_reasons = _compute_host_apply_reasons(
                root,
                cat,
                union_apps=union_apps,
                service_scope=service_scope,
                setup_firewall=setup_firewall,
                install_systemd=install_systemd,
                check_docker=check_docker,
                backup_cfg=backup_cfg,
                wake_mode=wake_mode,
                system_systemd_dir=s_dir,
                pre_shutdown_hook_path=hook_bin,
                dry_run=False,
            )
            if host_apply_reasons:
                apply_proc = subprocess.run(
                    ["sudo", "-n", str(apply_host_script)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if apply_proc.returncode != 0:
                    raise AgentNeedsActionError(
                        "Host-level systemd/firewall updates require one auditable sudo command.",
                        action="apply_host_ops",
                        instructions=(
                            f"Review and run: sudo {shlex.quote(str(apply_host_script))}",
                            "Then rerun setup to verify health across all enabled apps.",
                        ),
                        details={
                            "apply_script": str(apply_host_script),
                            "reasons": host_apply_reasons,
                            "generated_files": generated_ops,
                        },
                        resume_command=resume_cmd,
                    )
        elif check_docker and setup_firewall and not _docker_network_exists(cat.sandbox.network):
            net_proc = subprocess.run(
                [
                    "docker",
                    "network",
                    "create",
                    "--driver",
                    "bridge",
                    "--opt",
                    "com.docker.network.bridge.enable_icc=false",
                    cat.sandbox.network,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if net_proc.returncode != 0:
                raise SetupError(
                    f"Could not create Docker network '{cat.sandbox.network}': {net_proc.stderr.strip()}"
                )

        # 9. Rootless systemd --user installation & enablement (ZERO sudo!)
        user_services_installed: list[str] = []
        linger_enabled: bool | None = None
        if is_linux and install_systemd and service_scope == "user":
            out_dir = root / "ops" / "generated"
            u_dir.mkdir(parents=True, exist_ok=True)
            changed_units: set[str] = set()
            all_unit_names: list[str] = []
            for key in union_apps:
                svc_name = f"{cat.get(key).service_name}.service"
                src_unit = out_dir / svc_name
                dst_unit = u_dir / svc_name
                all_unit_names.append(svc_name)
                if not _files_match(src_unit, dst_unit):
                    shutil.copyfile(src_unit, dst_unit)
                    os.chmod(dst_unit, 0o644)
                    changed_units.add(svc_name)
                user_services_installed.append(svc_name)

            if all_unit_names:
                reload_proc = subprocess.run(
                    ["systemctl", "--user", "daemon-reload"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if reload_proc.returncode != 0:
                    enable_line = "systemctl --user daemon-reload && systemctl --user enable --now " + " ".join(
                        all_unit_names
                    )
                    raise AgentNeedsActionError(
                        "Installed user systemd units into ~/.config/systemd/user/, but `systemctl --user` is unreachable in this session.",
                        action="enable_user_systemd",
                        instructions=(
                            f"Run in your login shell: {enable_line}",
                            "Or set service_scope to 'system' in answers.json to manage units via /etc/systemd/system.",
                        ),
                        details={
                            "user_systemd_dir": str(u_dir),
                            "units": all_unit_names,
                            "stderr": (reload_proc.stderr or "").strip(),
                        },
                        resume_command=resume_cmd,
                    )

                for svc_name in all_unit_names:
                    was_active = _systemctl_is_active(svc_name, user=True)
                    en_proc = subprocess.run(
                        ["systemctl", "--user", "enable", "--now", svc_name],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if en_proc.returncode != 0:
                        raise SetupError(
                            f"Failed enabling user service {svc_name}: {(en_proc.stderr or en_proc.stdout).strip()}"
                        )
                    if was_active and svc_name in changed_units:
                        subprocess.run(
                            ["systemctl", "--user", "restart", svc_name],
                            capture_output=True,
                            text=True,
                            check=False,
                        )

            # Attempt loginctl enable-linger cleanly (non-fatal if unavailable)
            user_name, _, _, _ = resolve_host_user_group()
            if shutil.which("loginctl"):
                l_proc = subprocess.run(
                    ["loginctl", "enable-linger", user_name],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if l_proc.returncode == 0:
                    linger_enabled = True
                else:
                    linger_enabled = False
                    note = (
                        f"Could not enable systemd user lingering automatically for {user_name}; "
                        f"run `sudo loginctl enable-linger {user_name}` so services survive logout."
                    )
                    warnings.append(note)
                    next_steps.append(note)
            else:
                linger_enabled = False
                warnings.append("loginctl not found; ensure systemd user lingering is enabled for boot/logout persistence.")

        doctor_report = run_doctor(
            root,
            apps=selected_apps,
            check_runtime=True,
            catalog=cat,
            user_systemd_dir=u_dir,
            system_systemd_dir=s_dir,
            pre_shutdown_hook_path=hook_bin,
        )
        if hosting_mode == "domain":
            next_steps.append(
                f"Configure Cloudflare Tunnel using {root}/ops/generated/cloudflared-config.yml."
            )
        if "spending" in selected_apps or "portfolio" in selected_apps:
            next_steps.append(
                "Optional: customize banks/credit cards or brokerages via `./setup.sh customize inspect-csv <file> --json` (see docs/CUSTOMIZATION.md)."
            )

        return EXIT_OK, {
            "status": "ok" if doctor_report["ok"] else "warning",
            "message": f"Configured {len(selected_apps)} Personal Toolbox app(s): {', '.join(selected_apps)}.",
            "apps": selected_apps,
            "all_suite_apps": union_apps,
            "service_scope": service_scope,
            "user_services_installed": user_services_installed,
            "linger_enabled": linger_enabled,
            "bridges_wired": bridges_wired,
            "secrets_reused": secrets_reused,
            "image_built": image_built,
            "vault_summary": list(vault_summary),
            "generated_ops": generated_ops,
            "doctor": doctor_report,
            "warnings": warnings,
            "next_steps": next_steps,
        }

    except AgentNeedsInputError as exc:
        return exc.exit_code, {
            "status": "needs_input",
            "message": str(exc),
            "missing_fields": [f.to_dict() for f in exc.missing_fields],
            **exc.context,
        }
    except AgentNeedsActionError as exc:
        return exc.exit_code, {
            "status": "needs_action",
            "action": exc.action,
            "message": str(exc),
            "instructions": list(exc.instructions),
            "links": [dict(link) for link in exc.links],
            "details": exc.details,
            "resume_command": exc.resume_command,
            "resume_answers_hint": exc.resume_answers_hint,
        }
    except (SetupError, VaultError) as exc:
        code = getattr(exc, "exit_code", EXIT_ERROR)
        return code, {"status": "error", "message": str(exc)}


def run_agent_secrets(
    root_dir: Path,
    *,
    apps: Sequence[str] | None = None,
    open_browser: bool = True,
    json_output: bool = False,
    need_gemini_key: bool = True,
    need_google_client_id: bool = True,
    include_tiingo: bool = False,
    include_youtube: bool = False,
    include_tmdb: bool = False,
    include_google_places: bool = False,
    include_sentry: bool = False,
    vault_runner: Callable[..., VaultSubmitResult] = run_secret_vault,
    key_prober: Callable[[str], tuple[bool, str]] = probe_gemini_api_key,
) -> tuple[int, dict[str, Any]]:
    """Open the shared localhost browser vault to set or rotate credentials across apps."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    keys = list(apps) if apps else discover_configured_apps(root, cat)
    if not keys:
        return EXIT_ERROR, {"status": "error", "message": "No configured apps found. Run install first."}

    env_paths: list[tuple[str, Path]] = []
    origins: list[tuple[str, str]] = []
    for k in keys:
        spec = cat.get(k)
        ep = spec.env_path(root)
        env_paths.append((k, ep))
        em = parse_env_file(ep)
        origins.append((spec.name, em.get(spec.origin_env, spec.local_origin())))

    opt_secret_apps = catalog_optional_secret_apps(cat, keys)
    try:
        summary = _collect_shared_vault_credentials(
            env_paths=env_paths,
            authorized_origins=origins,
            need_gemini_key=need_gemini_key,
            need_google_client_id=need_google_client_id,
            need_tiingo_key=include_tiingo and bool(opt_secret_apps.get("TIINGO_API_KEY")),
            need_youtube_key=include_youtube and bool(opt_secret_apps.get("YOUTUBE_API_KEY")),
            need_tmdb_key=include_tmdb and bool(opt_secret_apps.get("TMDB_API_KEY")),
            need_google_places_key=include_google_places and bool(opt_secret_apps.get("GOOGLE_PLACES_API_KEY")),
            need_sentry_backend=include_sentry,
            need_sentry_frontend=include_sentry,
            catalog=cat,
            open_browser=open_browser,
            json_output=json_output,
            vault_runner=vault_runner,
            key_prober=key_prober,
        )
        return EXIT_OK, {
            "status": "ok",
            "message": f"Updated credentials across {len(keys)} app(s).",
            "apps": keys,
            "summary": list(summary),
        }
    except VaultError as exc:
        return EXIT_ERROR, {"status": "error", "message": str(exc)}


def run_agent_users(
    root_dir: Path,
    *,
    action: str,
    emails: Sequence[str] = (),
    apps: Sequence[str] | None = None,
    role: str = "member",
) -> tuple[int, dict[str, Any]]:
    """List, add/promote/demote, or remove allowlisted users atomically across target apps."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    keys = list(apps) if apps else discover_configured_apps(root, cat)
    if not keys:
        return EXIT_ERROR, {"status": "error", "message": "No configured apps found."}

    action_norm = action.strip().lower()
    if action_norm not in {"list", "add", "remove", "demote", "promote"}:
        return EXIT_INVALID_ANSWERS, {"status": "error", "message": f"Unknown users action: {action!r}"}
    effective_role = role
    if action_norm == "demote":
        effective_role = "member"
    elif action_norm == "promote":
        effective_role = "admin"
    if effective_role not in {"admin", "member"}:
        return EXIT_INVALID_ANSWERS, {"status": "error", "message": "Role must be 'admin' or 'member'."}

    try:
        parsed_emails = _parse_emails(list(emails), "emails") if emails else []
    except AgentAnswersError as exc:
        return EXIT_INVALID_ANSWERS, {"status": "error", "message": str(exc)}

    is_mutating = action_norm in {"add", "remove", "demote", "promote"}
    if is_mutating and not parsed_emails:
        return EXIT_INVALID_ANSWERS, {"status": "error", "message": "Specify at least one email address."}

    # Phase 1: Validate ALL target apps before writing ANY file on disk
    planned: list[dict[str, Any]] = []
    result_apps: dict[str, Any] = {}
    for raw_key in keys:
        try:
            spec = cat.get(raw_key)
        except KeyError as exc:
            return EXIT_INVALID_ANSWERS, {"status": "error", "message": str(exc)}
        key = spec.key
        env_path = spec.env_path(root)
        env_map = parse_env_file(env_path)
        al_raw = env_map.get("ALLOWLIST_FILE", "").strip()
        al_path = Path(al_raw).expanduser() if al_raw else None

        # Detect Wake Portal policies, including custom sync directories.
        if al_path and is_portal_allowlist_dir(al_path.parent):
            if not is_mutating:
                data = json.loads(al_path.read_text(encoding="utf-8")) if al_path.is_file() else {}
                result_apps[key] = {
                    "source": str(al_path),
                    "managed_by": "wake_portal",
                    "admins": data.get("admins", []),
                    "members": data.get("members", []),
                }
                continue
            return EXIT_ERROR, {
                "status": "error",
                "message": (
                    f"{key} uses Wake Portal synced allowlist ({al_path}). "
                    "Manage users at your Wake Portal /admin page so changes sync cleanly."
                ),
            }

        try:
            policy = _read_existing_allowlist(al_path, env_map)
        except SetupError as exc:
            return EXIT_ERROR, {"status": "error", "message": str(exc)}
        admins, members = policy["admins"], policy["members"]

        if action_norm in {"add", "demote", "promote"}:
            for email in parsed_emails:
                if effective_role == "admin":
                    if email not in admins:
                        admins.append(email)
                    members = [m for m in members if m != email]
                else:
                    # Cleanly supports admin -> member demotion with last-admin protection
                    admins = [a for a in admins if a != email]
                    if email not in members:
                        members.append(email)
            if not admins:
                return EXIT_ERROR, {
                    "status": "error",
                    "message": f"Refusing to demote the last admin from {key}.",
                }
        elif action_norm == "remove":
            admins = [a for a in admins if a not in parsed_emails]
            members = [m for m in members if m not in parsed_emails]
            if not admins:
                return EXIT_ERROR, {
                    "status": "error",
                    "message": f"Refusing to remove the last admin from {key}.",
                }

        sorted_admins = sorted(set(admins))
        sorted_members = sorted(set(members) - set(sorted_admins))
        planned.append(
            {
                "key": key,
                "env_path": env_path,
                "al_path": al_path,
                "policy": policy,
                "admins": sorted_admins,
                "members": sorted_members,
            }
        )

    # Phase 2: Commit all validated changes atomically
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    for item in planned:
        key = item["key"]
        al_path = item["al_path"]
        env_path = item["env_path"]
        sorted_admins = item["admins"]
        sorted_members = item["members"]
        if is_mutating:
            if al_path:
                _atomic_write_json(
                    al_path,
                    {
                        **item["policy"],
                        "admins": sorted_admins,
                        "members": sorted_members,
                        "updated_at": now_iso,
                    },
                    mode=0o600,
                )
            upsert_env_file(
                env_path,
                {
                    "ADMIN_EMAILS": ",".join(sorted_admins),
                    "MEMBER_EMAILS": ",".join(sorted_members),
                },
                ensure_app_secret=True,
            )
        result_apps[key] = {
            "admins": sorted_admins,
            "members": sorted_members,
            "allowlist_file": str(al_path) if al_path else "",
        }

    return EXIT_OK, {"status": "ok", "action": action_norm, "apps": result_apps}
