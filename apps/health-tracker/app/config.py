from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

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

logger = logging.getLogger("health_tracker.config")

APP_KEY = "health"
APP_NAME = "Health Tracker"
APP_TAGLINE = "Fast personal health quick-tracker with correlations, habits & AI Health Advisor"
ENV_PREFIX = "HEALTH"

__all__ = [
    "APP_KEY",
    "APP_NAME",
    "APP_TAGLINE",
    "ENV_PREFIX",
    "Settings",
    "derive_suite_app_url",
    "get_suite_apps_for_user",
    "load_catalog_suite_apps",
    "load_settings",
    "touch_activity",
]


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
    root_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parents[1])
    parse_model: str = "gemini-helium-low"
    admin_chat_model: str = ""
    admin_heavy_model: str = ""
    member_chat_model: str = ""
    member_heavy_model: str = ""
    sentry_frontend_dsn: str = ""
    push_worker_url: str = ""
    push_api_token: str = ""
    vapid_public_key: str = ""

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
    def health_origin(self) -> str:
        return self.origin

    @property
    def activity_touch_path(self) -> Path:
        return self.activity_file

    @property
    def effective_push_worker_url(self) -> str:
        raw = self.push_worker_url.strip().rstrip("/")
        if raw:
            return raw
        if self.origin.startswith("https://"):
            return self.origin.rstrip("/")
        return ""

    @property
    def push_configured(self) -> bool:
        return bool(
            self.effective_push_worker_url and self.push_api_token.strip() and self.vapid_public_key.strip()
        )

    def user_parse_dir(self, user_id: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(user_id))[:80] or "user"
        path = self.users_dir / safe / "parse-jobs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def user_labs_dir(self, user_id: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(user_id))[:80] or "user"
        path = self.users_dir / safe / "lab-files"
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
    base_kwargs = load_base_settings_kwargs(
        APP_KEY,
        APP_NAME,
        APP_TAGLINE,
        ENV_PREFIX,
        8120,
        app_dir=root,
        default_admin_auth_mode="antigravity",
        default_db_filename="health.db",
        ensure_data_dir=True,
    )
    data_dir = Path(base_kwargs["data_dir"]).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    base_kwargs["data_dir"] = data_dir
    if not os.environ.get("HEALTH_DB_PATH") and not os.environ.get("DB_PATH"):
        base_kwargs["db_path"] = data_dir / "health.db"
    if not os.environ.get("HEALTH_ACTIVITY_FILE", "").strip():
        base_kwargs["activity_file"] = default_activity_file("health-tracker")
    if not os.environ.get("ADMIN_GEMINI_DIR", "").strip():
        base_kwargs["admin_gemini_dir"] = Path("~/.gemini-study-admin").expanduser()
    if not os.environ.get("ADMIN_DEFAULT_MODEL", "").strip():
        base_kwargs["admin_default_model"] = "gemini-4-neon-high"
    if not os.environ.get("MEMBER_DEFAULT_MODEL", "").strip():
        base_kwargs["member_default_model"] = "gemini-helium-high"
    if base_kwargs["allowlist_file"] is not None:
        base_kwargs["allowlist_file"] = Path(base_kwargs["allowlist_file"]).expanduser().resolve()
    base_kwargs["sentry_release"] = detect_git_release("health-tracker", root)

    return Settings(
        **base_kwargs,
        root_dir=root,
        parse_model=os.environ.get("PARSE_MODEL", "gemini-helium-low").strip() or "gemini-helium-low",
        admin_chat_model=os.environ.get("ADMIN_CHAT_MODEL", "").strip(),
        admin_heavy_model=os.environ.get("ADMIN_HEAVY_MODEL", "").strip(),
        member_chat_model=os.environ.get("MEMBER_CHAT_MODEL", "").strip(),
        member_heavy_model=os.environ.get("MEMBER_HEAVY_MODEL", "").strip(),
        sentry_frontend_dsn=os.environ.get("SENTRY_FRONTEND_DSN", "").strip(),
        push_worker_url=os.environ.get("PUSH_WORKER_URL", "").strip().rstrip("/"),
        push_api_token=os.environ.get("PUSH_API_TOKEN", "").strip(),
        vapid_public_key=os.environ.get("VAPID_PUBLIC_KEY", "").strip(),
    )
