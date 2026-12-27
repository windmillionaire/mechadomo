from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

logger = logging.getLogger("wake_hub.config")

_APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")

DEFAULT_ACCENT_LIGHT = "#5c626b"
DEFAULT_ACCENT_DARK = "#9aa3b2"

_FALLBACK_CATALOG_APPS: dict[str, dict[str, str]] = {
    "decisions": {
        "name": "Decisions",
        "accent_light": "#0e6478",
        "accent_dark": "#67d4ec",
        "tagline": "Low-cognitive-load Quick & Deep decision workbench and AI Adviser",
    },
    "focus": {
        "name": "Focus Lab",
        "accent_light": "#4a3b96",
        "accent_dark": "#a89cf2",
        "tagline": "Timestamped focus/mood/energy/meds notebook and AI Coach",
    },
    "giving": {
        "name": "Giving Planner",
        "accent_light": "#4a6318",
        "accent_dark": "#add468",
        "tagline": "DAF & charitable giving portfolio and AI Giving Advisor",
    },
    "health": {
        "name": "Health Tracker",
        "accent_light": "#11645c",
        "accent_dark": "#5cd3c5",
        "tagline": "Quick health logger, lab extractor, and AI Health Advisor",
    },
    "language": {
        "name": "Language Lab",
        "accent_light": "#8f510c",
        "accent_dark": "#f0b35c",
        "tagline": "AI language PWA with FSRS flashcards and AI Tutor",
    },
    "portfolio": {
        "name": "Portfolio Planner",
        "accent_light": "#1e663b",
        "accent_dark": "#6ed494",
        "tagline": "Asset allocation, rebalancing, and AI Portfolio Advisor",
    },
    "schedule": {
        "name": "Schedule",
        "accent_light": "#1d4ed8",
        "accent_dark": "#8ab4ff",
        "tagline": "Day-bucket scheduler with rolling multi-day guided planning and AI Advisor",
    },
    "spending": {
        "name": "Spending Tracker",
        "accent_light": "#7d2e5c",
        "accent_dark": "#e38ec0",
        "tagline": "Local CSV spending ledger and AI Finance Advisor",
    },
    "study": {
        "name": "Study Studio",
        "accent_light": "#1e4e79",
        "accent_dark": "#6cb2eb",
        "tagline": "Private family & student AI tutor",
    },
    "tax": {
        "name": "Tax Checkup",
        "accent_light": "#96233a",
        "accent_dark": "#f08da0",
        "tagline": "1040 workbench and AI Tax Advisor",
    },
    "travel": {
        "name": "Travel Planner",
        "accent_light": "#a84624",
        "accent_dark": "#f09471",
        "tagline": "Collaborative multi-stage trip workbench",
    },
}


def _safe_hex_color(raw: Any, default: str) -> str:
    val = str(raw or "").strip()
    if _HEX_COLOR_RE.match(val):
        return val
    return default


def load_portal_catalog(root_dir: Path | None = None) -> dict[str, dict[str, str]]:
    """Load app metadata & jewel accents from catalog.json (+ optional catalog.local.json).

    Returns ``{key: {name, accent_light, accent_dark, tagline}}`` containing strictly
    non-secret, non-URL catalog metadata safe for public UI accent rendering.
    """
    root = (root_dir or Path(__file__).resolve().parents[1]).resolve()
    cat_path = root / "catalog.json"
    local_path = root / "catalog.local.json"

    if not cat_path.is_file():
        return {k: dict(v) for k, v in _FALLBACK_CATALOG_APPS.items()}

    try:
        raw = json.loads(cat_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("apps"), dict):
            return {k: dict(v) for k, v in _FALLBACK_CATALOG_APPS.items()}
    except (OSError, json.JSONDecodeError, TypeError) as exc:
        logger.warning("Failed to read %s; falling back to built-in accents: %s", cat_path, exc)
        return {k: dict(v) for k, v in _FALLBACK_CATALOG_APPS.items()}

    merged_apps: dict[str, dict[str, Any]] = {
        str(k).strip().lower(): dict(v)
        for k, v in raw["apps"].items()
        if isinstance(v, dict)
    }

    if local_path.is_file():
        try:
            local_raw = json.loads(local_path.read_text(encoding="utf-8"))
            if isinstance(local_raw, dict) and isinstance(local_raw.get("apps"), dict):
                for raw_key, overlay in local_raw["apps"].items():
                    if not isinstance(overlay, dict):
                        continue
                    key = str(raw_key).strip().lower()
                    if key in merged_apps:
                        merged_entry = dict(merged_apps[key])
                        if isinstance(merged_entry.get("accent"), dict) and isinstance(
                            overlay.get("accent"), dict
                        ):
                            merged_entry["accent"] = {
                                **merged_entry["accent"],
                                **overlay["accent"],
                            }
                        for field_name, val in overlay.items():
                            if field_name != "accent":
                                merged_entry[field_name] = val
                        merged_apps[key] = merged_entry
                    else:
                        merged_apps[key] = dict(overlay)
        except (OSError, json.JSONDecodeError, TypeError) as exc:
            logger.warning("Ignoring unreadable %s: %s", local_path, exc)

    out: dict[str, dict[str, str]] = {}
    for key, entry in merged_apps.items():
        if not _APP_KEY_RE.match(key):
            continue
        accent = entry.get("accent") if isinstance(entry.get("accent"), dict) else {}
        out[key] = {
            "name": str(entry.get("name") or key.replace("-", " ").title()).strip(),
            "accent_light": _safe_hex_color(accent.get("light"), DEFAULT_ACCENT_LIGHT),
            "accent_dark": _safe_hex_color(accent.get("dark"), DEFAULT_ACCENT_DARK),
            "tagline": str(entry.get("tagline") or "").strip(),
        }
    return out


def _csv_emails(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    return frozenset(item.strip().lower() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    public_origin: str
    hub_title: str
    google_oauth_client_id: str
    app_secret_key: str
    super_admin_emails: frozenset[str]
    sync_token: str
    gcs_bucket: str
    gcs_object: str
    local_config_file: Path
    vm_project: str
    vm_zone: str
    vm_instance: str
    health_probe_timeout_sec: float = 2.0
    config_cache_ttl_sec: float = 30.0
    dev_bypass_email: str = ""
    gcs_feedback_object: str = "feedback.json"
    local_feedback_file: Path | None = None
    catalog_root: Path | None = None

    @property
    def effective_local_feedback_file(self) -> Path:
        if self.local_feedback_file is not None:
            return self.local_feedback_file
        return self.local_config_file.parent / "feedback.json"

    @property
    def secure_cookies(self) -> bool:
        return self.public_origin.startswith("https://")

    def is_super_admin(self, email: str) -> bool:
        return email.strip().lower() in self.super_admin_emails

    def validate_runtime(self) -> None:
        weak_keys = {"", "dev-insecure-change-me", "replace-me"}
        if self.secure_cookies and (
            self.app_secret_key in weak_keys or len(self.app_secret_key) < 16
        ):
            raise RuntimeError(
                "Refusing to start on HTTPS with a missing or default APP_SECRET_KEY. "
                'Generate one with: python3 -c "import secrets; print(secrets.token_hex(32))"'
            )
        if self.secure_cookies and self.dev_bypass_email:
            raise RuntimeError(
                "Refusing to start on HTTPS with WAKE_HUB_DEV_BYPASS_EMAIL enabled."
            )


def load_settings(root_dir: Path | None = None) -> Settings:
    root = (root_dir or Path(__file__).resolve().parents[1]).resolve()
    env_file = root / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)

    public_origin = os.environ.get("PUBLIC_ORIGIN", "http://127.0.0.1:8080").strip().rstrip("/")
    vm_project = (
        os.environ.get("VM_PROJECT") or os.environ.get("DEVBOX_PROJECT") or ""
    ).strip()
    vm_zone = (
        os.environ.get("VM_ZONE") or os.environ.get("DEVBOX_ZONE") or "us-central1-a"
    ).strip()
    vm_instance = (
        os.environ.get("VM_INSTANCE") or os.environ.get("DEVBOX_INSTANCE") or ""
    ).strip()
    local_config = Path(
        os.environ.get("LOCAL_CONFIG_FILE") or str(root / "data" / "apps.json")
    ).expanduser()
    local_feedback = Path(
        os.environ.get("LOCAL_FEEDBACK_FILE") or str(local_config.parent / "feedback.json")
    ).expanduser()

    return Settings(
        public_origin=public_origin,
        hub_title=os.environ.get("HUB_TITLE", "Wake Hub").strip() or "Wake Hub",
        google_oauth_client_id=os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip(),
        app_secret_key=os.environ.get("APP_SECRET_KEY", "dev-insecure-change-me").strip(),
        super_admin_emails=_csv_emails(os.environ.get("SUPER_ADMIN_EMAILS")),
        sync_token=os.environ.get("SYNC_TOKEN", "").strip(),
        gcs_bucket=os.environ.get("GCS_BUCKET", "").strip(),
        gcs_object=os.environ.get("GCS_OBJECT", "apps.json").strip() or "apps.json",
        gcs_feedback_object=(
            os.environ.get("GCS_FEEDBACK_OBJECT", "feedback.json").strip() or "feedback.json"
        ),
        local_config_file=local_config,
        local_feedback_file=local_feedback,
        vm_project=vm_project,
        vm_zone=vm_zone,
        vm_instance=vm_instance,
        health_probe_timeout_sec=float(
            os.environ.get("HEALTH_PROBE_TIMEOUT_SEC", "2.0") or "2.0"
        ),
        config_cache_ttl_sec=float(os.environ.get("CONFIG_CACHE_TTL_SEC", "30.0") or "30.0"),
        dev_bypass_email=os.environ.get("WAKE_HUB_DEV_BYPASS_EMAIL", "").strip().lower(),
        catalog_root=root,
    )
