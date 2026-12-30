from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from toolbox_core.auth import DEFAULT_SESSION_MAX_AGE, TokenSigner
from toolbox_core.config import (
    AllowlistPolicyCache,
    BaseToolboxSettings,
    build_suite_switcher_payload,
    default_activity_file,
    load_base_settings_kwargs,
    load_catalog_suite_apps,
    touch_activity,
)
from toolbox_core.config import (
    derive_suite_app_url as _core_derive_suite_app_url,
)
from toolbox_core.preferences import resolve_suite_prefs_db_path
from toolbox_core.runtime import detect_git_release

logger = logging.getLogger("schedule.config")

APP_KEY = "schedule"
APP_NAME = "Schedule"
APP_TAGLINE = "Plan obligations, projects, and downtime into realistic days."
ENV_PREFIX = "SCHEDULE"
DEFAULT_PORT = 8180

SESSION_COOKIE = "schedule_session"
SESSION_SALT = "schedule-session-v1"
SESSION_MAX_AGE = DEFAULT_SESSION_MAX_AGE

__all__ = [
    "APP_KEY",
    "APP_NAME",
    "APP_TAGLINE",
    "DEFAULT_PORT",
    "ENV_PREFIX",
    "SESSION_COOKIE",
    "SESSION_MAX_AGE",
    "SESSION_SALT",
    "Settings",
    "derive_suite_app_url",
    "get_suite_apps_for_user",
    "load_catalog_suite_apps",
    "load_settings",
    "make_session_signer",
    "touch_activity",
]


def make_session_signer(secret_key: str) -> TokenSigner:
    """Create the Schedule session TokenSigner preserving cookie name and salt."""
    return TokenSigner(
        secret_key,
        cookie_name=SESSION_COOKIE,
        salt=SESSION_SALT,
        max_age_seconds=SESSION_MAX_AGE,
    )


def derive_suite_app_url(
    wake_origin: str,
    app_key: str,
    *,
    base_domain: str = "",
    allow_local: bool = False,
    root_dir: Path | str | None = None,
) -> str:
    clean_wake = (wake_origin or "").strip().rstrip("/")
    clean_domain = (base_domain or "").strip()
    if not allow_local and not clean_domain:
        parsed = urlsplit(clean_wake)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or not parsed.hostname.lower().startswith("wake.")
        ):
            return ""
    return _core_derive_suite_app_url(
        app_key,
        wake_origin=clean_wake,
        base_domain=clean_domain,
        root_dir=root_dir,
    )


def get_suite_apps_for_user(
    email: str,
    allowlist_file: Path | str | None,
    wake_origin: str,
    current_app_key: str,
    *,
    base_domain: str = "",
    user_role: str = "",
    root_dir: Path | str | None = None,
) -> dict[str, Any]:
    return build_suite_switcher_payload(
        email,
        current_app_key,
        allowlist_file=allowlist_file,
        wake_origin=wake_origin,
        base_domain=base_domain,
        root_dir=root_dir,
        user_role=user_role,
    )


@dataclass(frozen=True)
class Settings(BaseToolboxSettings):
    """Schedule runtime settings built on ``BaseToolboxSettings``."""

    root_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parents[1])
    admin_chat_model: str = ""
    admin_heavy_model: str = ""
    member_chat_model: str = ""
    member_heavy_model: str = ""
    sentry_frontend_dsn: str = ""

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
            fallback_model_defaults={
                "admin_chat": self.admin_chat_model,
                "admin_heavy": self.admin_heavy_model,
                "member_chat": self.member_chat_model,
                "member_heavy": self.member_heavy_model,
            },
            admin_auth_mode=self.admin_auth_mode,
        )
        object.__setattr__(self, "_policy_cache", cache)

    @property
    def app_origin(self) -> str:
        return self.origin

    @property
    def activity_touch_path(self) -> Path:
        return self.activity_file

    @property
    def has_wake_hub(self) -> bool:
        return bool((self.wake_origin or "").strip())

    def effective_policy(
        self,
    ) -> tuple[frozenset[str], frozenset[str], dict[str, int | float], dict[str, str]]:
        return self._policy_cache.effective_policy()

    def effective_allowlists(self) -> tuple[frozenset[str], frozenset[str]]:
        return self._policy_cache.effective_allowlists()

    def effective_model_defaults(self) -> dict[str, str]:
        return self._policy_cache.effective_model_defaults()


def load_settings(root_dir: Path | None = None) -> Settings:
    root = (root_dir or Path(__file__).resolve().parents[1]).resolve()
    base_kwargs = load_base_settings_kwargs(
        APP_KEY,
        APP_NAME,
        APP_TAGLINE,
        ENV_PREFIX,
        DEFAULT_PORT,
        app_dir=root,
        default_admin_auth_mode="antigravity",
        default_db_filename="schedule.db",
        ensure_data_dir=True,
    )
    data_dir = Path(base_kwargs["data_dir"]).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    base_kwargs["data_dir"] = data_dir
    if not os.environ.get("SCHEDULE_DB_PATH") and not os.environ.get("DB_PATH"):
        base_kwargs["db_path"] = data_dir / "schedule.db"
    if not os.environ.get("SCHEDULE_ACTIVITY_FILE", "").strip():
        base_kwargs["activity_file"] = default_activity_file("schedule")
    if not os.environ.get("ADMIN_GEMINI_DIR", "").strip():
        base_kwargs["admin_gemini_dir"] = Path("~/.gemini-study-admin").expanduser()
    if base_kwargs["allowlist_file"] is not None:
        base_kwargs["allowlist_file"] = Path(base_kwargs["allowlist_file"]).expanduser().resolve()
    base_kwargs["sentry_release"] = detect_git_release("schedule", root)

    return Settings(
        **base_kwargs,
        root_dir=root,
        admin_chat_model=os.environ.get("ADMIN_CHAT_MODEL", "").strip(),
        admin_heavy_model=os.environ.get("ADMIN_HEAVY_MODEL", "").strip(),
        member_chat_model=os.environ.get("MEMBER_CHAT_MODEL", "").strip(),
        member_heavy_model=os.environ.get("MEMBER_HEAVY_MODEL", "").strip(),
        sentry_frontend_dsn=os.environ.get("SENTRY_FRONTEND_DSN", "").strip(),
    )
