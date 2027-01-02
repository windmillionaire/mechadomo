from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from toolbox_core.config import (
    WEAK_APP_SECRETS,
    load_catalog_suite_apps,
    validate_https_runtime,
)

_APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
VALID_TRUSTED_PROXY_MODES: frozenset[str] = frozenset({"cloud_run", "cloudflare", "direct"})

DEFAULT_ACCENT_LIGHT = "#5c626b"
DEFAULT_ACCENT_DARK = "#9aa3b2"

_FALLBACK_CATALOG_APPS: dict[str, dict[str, Any]] = {
    "decisions": {
        "name": "Decisions",
        "accent_light": "#0e6478",
        "accent_dark": "#67d4ec",
        "tagline": "Guided decision workbench with pairwise ranking and calibration log",
        "sample_workspace": True,
    },
    "habits": {
        "name": "Habits",
        "accent_light": "#4a3b96",
        "accent_dark": "#a89cf2",
        "tagline": "Quick daily tracking, N-of-1 experiments, and personal habits",
        "sample_workspace": True,
    },
    "giving": {
        "name": "Giving Planner",
        "accent_light": "#4a6318",
        "accent_dark": "#add468",
        "tagline": "DAF & charitable giving portfolio and AI Giving Advisor",
        "sample_workspace": True,
    },
    "health": {
        "name": "Health Tracker",
        "accent_light": "#11645c",
        "accent_dark": "#5cd3c5",
        "tagline": "Quick health logger, lab extractor, and AI Health Advisor",
        "sample_workspace": True,
    },
    "language": {
        "name": "Language Lab",
        "accent_light": "#8f510c",
        "accent_dark": "#f0b35c",
        "tagline": "Accent coaching, YouTube shadowing, and AI language tutor",
        "sample_workspace": True,
    },
    "learn": {
        "name": "Learn",
        "accent_light": "#7c2d8f",
        "accent_dark": "#df9bf0",
        "tagline": "Structured micro-lessons, topic atlas, and reading shelf",
        "sample_workspace": True,
    },
    "memory": {
        "name": "Memory",
        "accent_light": "#146350",
        "accent_dark": "#66d4b8",
        "tagline": "Unified spaced-repetition flashcards, decks, and quick recall",
        "sample_workspace": True,
    },
    "picks": {
        "name": "Picks",
        "accent_light": "#7a4424",
        "accent_dark": "#e8a57d",
        "tagline": "Book and movie recommendations matched to your library and taste",
        "sample_workspace": True,
    },
    "portfolio": {
        "name": "Portfolio Planner",
        "accent_light": "#1e663b",
        "accent_dark": "#6ed494",
        "tagline": "Asset allocation, rebalancing, and AI Portfolio Advisor",
        "sample_workspace": True,
    },
    "radar": {
        "name": "Radar",
        "accent_light": "#9b1c31",
        "accent_dark": "#f27c8e",
        "tagline": "Saved places and local events with maps and neighborhood search",
        "sample_workspace": True,
    },
    "schedule": {
        "name": "Schedule",
        "accent_light": "#1d4ed8",
        "accent_dark": "#8ab4ff",
        "tagline": "Day-bucket scheduler with rolling multi-day guided planning and AI Advisor",
        "sample_workspace": True,
    },
    "spending": {
        "name": "Spending Tracker",
        "accent_light": "#7d2e5c",
        "accent_dark": "#e38ec0",
        "tagline": "Local CSV spending ledger and AI Finance Advisor",
        "sample_workspace": True,
    },
    "study": {
        "name": "Study Studio",
        "accent_light": "#1e4e79",
        "accent_dark": "#6cb2eb",
        "tagline": "Private family & student AI tutor",
        "sample_workspace": True,
    },
    "travel": {
        "name": "Travel Planner",
        "accent_light": "#a84624",
        "accent_dark": "#f09471",
        "tagline": "Collaborative multi-stage trip workbench",
        "sample_workspace": True,
    },
}


def _safe_hex_color(raw: Any, default: str) -> str:
    val = str(raw or "").strip()
    if _HEX_COLOR_RE.match(val):
        return val
    return default


def load_portal_catalog(root_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load app metadata & jewel accents from catalog.json (+ optional catalog.local.json).

    Returns ``{key: {name, accent_light, accent_dark, tagline[, sample_workspace]}}``
    containing strictly non-secret, non-URL catalog metadata safe for public UI rendering.
    """
    root = (root_dir or Path(__file__).resolve().parents[1]).resolve()
    descriptors = load_catalog_suite_apps(root)
    if not descriptors:
        return {k: dict(v) for k, v in _FALLBACK_CATALOG_APPS.items()}

    out: dict[str, dict[str, Any]] = {}
    for entry in descriptors:
        key = str(entry.get("key") or "").strip().lower()
        if not _APP_KEY_RE.match(key):
            continue
        item: dict[str, Any] = {
            "name": str(entry.get("name") or key.replace("-", " ").title()).strip(),
            "accent_light": _safe_hex_color(entry.get("accent_light"), DEFAULT_ACCENT_LIGHT),
            "accent_dark": _safe_hex_color(entry.get("accent_dark"), DEFAULT_ACCENT_DARK),
            "tagline": str(entry.get("tagline") or "").strip(),
        }
        if bool(entry.get("sample_workspace", False)):
            item["sample_workspace"] = True
        out[key] = item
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
    trusted_proxy_mode: str = "cloud_run"
    edge_shared_secret: str = ""

    def __post_init__(self) -> None:
        mode = (self.trusted_proxy_mode or "cloud_run").strip().lower()
        if mode not in VALID_TRUSTED_PROXY_MODES:
            raise ValueError(
                f"PORTAL_TRUSTED_PROXY_MODE must be one of "
                f"{', '.join(sorted(VALID_TRUSTED_PROXY_MODES))} (got {self.trusted_proxy_mode!r})."
            )
        if mode != self.trusted_proxy_mode:
            object.__setattr__(self, "trusted_proxy_mode", mode)
        secret = (self.edge_shared_secret or "").strip()
        if secret != self.edge_shared_secret:
            object.__setattr__(self, "edge_shared_secret", secret)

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
        validate_https_runtime(
            self.app_secret_key,
            self.secure_cookies,
            self.dev_bypass_email,
            weak_secrets=WEAK_APP_SECRETS,
            min_secret_length=24,
            dev_bypass_env_name="WAKE_HUB_DEV_BYPASS_EMAIL",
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
        trusted_proxy_mode=(
            os.environ.get("PORTAL_TRUSTED_PROXY_MODE", "cloud_run").strip().lower() or "cloud_run"
        ),
        edge_shared_secret=os.environ.get("PORTAL_EDGE_SHARED_SECRET", "").strip(),
    )
