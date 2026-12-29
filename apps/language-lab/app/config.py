"""Configuration loader for Language Lab (backed by toolbox_core)."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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
from toolbox_core.runtime import detect_git_release

logger = logging.getLogger("language_lab.config")

APP_KEY = "language"
APP_NAME = "Language Lab"
APP_TAGLINE = (
    "Mobile-first AI language PWA with FSRS flashcards, two-pass Gemini accent coaching, "
    "curated YouTube shadowing, and an AI Tutor"
)
ENV_PREFIX = "LANGUAGE"
DEFAULT_PORT = 8140

SESSION_COOKIE = "language_lab_session"
SESSION_SALT = "language-lab-session-v1"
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
    """Create the Language Lab session TokenSigner preserving cookie name and salt."""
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
    root_dir: Path | str | None = None,
) -> str:
    """Derive a suite app URL from ``base_domain``, ``wake_origin``, or local port catalog."""
    return _core_derive_suite_app_url(
        app_key,
        wake_origin=wake_origin,
        base_domain=base_domain,
        root_dir=root_dir,
    )


def get_suite_apps_for_user(
    email: str,
    allowlist_file: Path | str | None,
    wake_origin: str,
    current_app_key: str,
    *,
    base_domain: str = "",
    root_dir: Path | str | None = None,
    user_role: str = "",
) -> dict[str, Any]:
    """Return authorized suite switcher apps from catalog + allowlists (or local .env fallback)."""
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
    """Language Lab runtime settings built on ``BaseToolboxSettings``."""

    root_dir: Path | None = None
    youtube_api_key: str = ""
    accent_model: str = "gemini-4-neon"
    fast_accent_model: str = "gemini-helium"
    tts_model: str = "gemini-3.8-flash-tts"
    youtube_breakdown_model: str = "gemini-4-neon"
    admin_chat_model: str = ""
    admin_heavy_model: str = ""
    member_chat_model: str = ""
    member_heavy_model: str = ""
    sentry_frontend_dsn: str = ""

    def __post_init__(self) -> None:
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
    def language_origin(self) -> str:
        return self.origin

    @property
    def activity_touch_path(self) -> Path:
        return self.activity_file

    def user_tts_dir(self, user_id: str) -> Path:
        path = self.users_dir / user_id / "tts"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def user_recordings_dir(self, user_id: str) -> Path:
        path = self.users_dir / user_id / "recordings"
        path.mkdir(parents=True, exist_ok=True)
        return path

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
    kwargs = load_base_settings_kwargs(
        APP_KEY,
        APP_NAME,
        APP_TAGLINE,
        ENV_PREFIX,
        DEFAULT_PORT,
        app_dir=root,
        default_admin_auth_mode="api_key",
        default_db_filename="language.db",
        ensure_data_dir=True,
    )
    data_dir = Path(kwargs["data_dir"]).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    kwargs["data_dir"] = data_dir
    if not os.environ.get("LANGUAGE_DB_PATH") and not os.environ.get("DB_PATH"):
        kwargs["db_path"] = data_dir / "language.db"
    if not os.environ.get("LANGUAGE_ACTIVITY_FILE", "").strip():
        kwargs["activity_file"] = default_activity_file("language-lab")
    if not os.environ.get("ADMIN_GEMINI_DIR", "").strip():
        kwargs["admin_gemini_dir"] = Path("~/.gemini-study-admin").expanduser()
    if kwargs["allowlist_file"] is not None:
        kwargs["allowlist_file"] = Path(kwargs["allowlist_file"]).resolve()
    if not os.environ.get("MEMBER_DEFAULT_MODEL", "").strip():
        kwargs["member_default_model"] = "gemini-helium-high"
    if not os.environ.get("MEMBER_DEFAULT_EFFORT", "").strip():
        kwargs["member_default_effort"] = "high"
    if not os.environ.get("ADMIN_DEFAULT_MODEL", "").strip():
        kwargs["admin_default_model"] = "gemini-4-neon-medium"
    if not os.environ.get("ADMIN_DEFAULT_EFFORT", "").strip():
        kwargs["admin_default_effort"] = "medium"
    kwargs["sentry_release"] = detect_git_release("language-lab", root)

    return Settings(
        **kwargs,
        root_dir=root,
        youtube_api_key=os.environ.get("YOUTUBE_API_KEY", "").strip(),
        accent_model=os.environ.get("ACCENT_MODEL", "gemini-4-neon").strip() or "gemini-4-neon",
        fast_accent_model=os.environ.get("FAST_ACCENT_MODEL", "gemini-helium").strip() or "gemini-helium",
        tts_model=os.environ.get("TTS_MODEL", "gemini-3.8-flash-tts").strip() or "gemini-3.8-flash-tts",
        youtube_breakdown_model=(
            os.environ.get("YOUTUBE_BREAKDOWN_MODEL", "gemini-4-neon").strip() or "gemini-4-neon"
        ),
        admin_chat_model=os.environ.get("ADMIN_CHAT_MODEL", "").strip(),
        admin_heavy_model=os.environ.get("ADMIN_HEAVY_MODEL", "").strip(),
        member_chat_model=os.environ.get("MEMBER_CHAT_MODEL", "").strip(),
        member_heavy_model=os.environ.get("MEMBER_HEAVY_MODEL", "").strip(),
        sentry_frontend_dsn=os.environ.get("SENTRY_FRONTEND_DSN", "").strip(),
    )
