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
    validate_https_runtime,
)
from toolbox_core.config import (
    derive_suite_app_url as _core_derive_suite_app_url,
)
from toolbox_core.runtime import detect_git_release

logger = logging.getLogger("spending_tracker.config")

APP_KEY = "spending"
APP_NAME = "Spending Tracker"
APP_TAGLINE = (
    "Personal & LLC cashflow tracker with local Chase/Schwab CSV parsing, "
    "parallel AI categorization, and Portfolio Planner runway context"
)
ENV_PREFIX = "SPENDING"
DEFAULT_PORT = 8110
_DEFAULT_ORIGIN = f"http://127.0.0.1:{DEFAULT_PORT}"
_UNSET_PATH = Path("__spending_unset__")


def _detect_release(root: Path) -> str:
    return detect_git_release("spending-tracker", root)


@dataclass(frozen=True)
class Settings(BaseToolboxSettings):
    """Spending Tracker settings extending ``toolbox_core.config.BaseToolboxSettings``."""

    app_key: str = APP_KEY
    app_name: str = APP_NAME
    tagline: str = APP_TAGLINE
    origin: str = _DEFAULT_ORIGIN
    port: int = DEFAULT_PORT
    app_secret_key: str = "dev-insecure-change-me"
    google_oauth_client_id: str = ""
    admin_emails: frozenset[str] = frozenset()
    member_emails: frozenset[str] = frozenset()
    allowlist_file: Path | None = None
    wake_origin: str = ""
    base_domain: str = ""
    dev_bypass_email: str = ""
    data_dir: Path = field(default_factory=lambda: Path("data"))
    db_path: Path = _UNSET_PATH
    activity_file: Path = _UNSET_PATH
    env_prefix: str = ENV_PREFIX
    admin_gemini_dir: Path = field(default_factory=lambda: Path("~/.gemini-study-admin").expanduser())
    admin_default_model: str = "gemini-4-neon-high"
    member_default_model: str = "gemini-helium-high"
    sentry_release: str = "spending-tracker@0.1.0"
    # Spending-specific fields & backward-compatible aliases
    root_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parents[1])
    spending_origin: str = ""
    activity_touch_path: Path | None = None
    categorize_model: str = "gemini-helium-low"
    categorize_max_workers: int = 4
    categorize_chunk_size: int = 25
    portfolio_bridge_url: str = ""
    portfolio_bridge_token: str = ""
    admin_chat_model: str = ""
    admin_heavy_model: str = ""
    member_chat_model: str = ""
    member_heavy_model: str = ""
    sentry_frontend_dsn: str = ""

    def __post_init__(self) -> None:
        if self.spending_origin:
            clean_spending_origin = self.spending_origin.strip().rstrip("/")
            object.__setattr__(self, "spending_origin", clean_spending_origin)
            if self.origin == _DEFAULT_ORIGIN:
                object.__setattr__(self, "origin", clean_spending_origin)
        else:
            object.__setattr__(self, "spending_origin", self.origin.strip().rstrip("/"))

        if self.db_path == _UNSET_PATH:
            object.__setattr__(self, "db_path", self.data_dir / "spending.db")

        if self.activity_touch_path is not None:
            if self.activity_file == _UNSET_PATH:
                object.__setattr__(self, "activity_file", self.activity_touch_path)
        else:
            resolved_activity = (
                default_activity_file("spending-tracker")
                if self.activity_file == _UNSET_PATH
                else self.activity_file
            )
            object.__setattr__(self, "activity_file", resolved_activity)
            object.__setattr__(self, "activity_touch_path", resolved_activity)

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

    def user_jobs_dir(self, user_id: str) -> Path:
        path = self.users_dir / user_id / "categorize-jobs"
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

    def validate_runtime(self) -> None:
        validate_https_runtime(
            self.app_secret_key,
            self.secure_cookies,
            self.dev_bypass_email,
            dev_bypass_env_name="SPENDING_DEV_BYPASS_EMAIL",
        )


def load_settings(root_dir: Path | None = None) -> Settings:
    root = (root_dir or Path(__file__).resolve().parents[1]).resolve()
    base = load_base_settings_kwargs(
        APP_KEY,
        APP_NAME,
        APP_TAGLINE,
        ENV_PREFIX,
        DEFAULT_PORT,
        app_dir=root,
        default_db_filename="spending.db",
        ensure_data_dir=True,
    )
    data_dir = Path(base["data_dir"]).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    base["data_dir"] = data_dir
    if not (os.environ.get("SPENDING_DB_PATH") or os.environ.get("DB_PATH")):
        base["db_path"] = data_dir / "spending.db"

    allowlist_file = base.get("allowlist_file")
    if allowlist_file is not None:
        base["allowlist_file"] = Path(allowlist_file).expanduser().resolve()

    if not os.environ.get("SPENDING_ACTIVITY_FILE", "").strip():
        base["activity_file"] = default_activity_file("spending-tracker")

    if not os.environ.get("ADMIN_GEMINI_DIR", "").strip():
        base["admin_gemini_dir"] = Path("~/.gemini-study-admin").expanduser()
    elif base.get("admin_gemini_dir") is None:
        base["admin_gemini_dir"] = Path("~/.gemini-study-admin").expanduser()

    if not os.environ.get("MEMBER_DEFAULT_MODEL", "").strip():
        base["member_default_model"] = "gemini-helium-high"
    if not os.environ.get("ADMIN_DEFAULT_MODEL", "").strip():
        base["admin_default_model"] = "gemini-4-neon-high"

    return Settings(
        **base,
        root_dir=root,
        spending_origin=str(base["origin"]),
        activity_touch_path=Path(base["activity_file"]),
        categorize_model=os.environ.get("CATEGORIZE_MODEL", "gemini-helium-low").strip()
        or "gemini-helium-low",
        categorize_max_workers=max(1, min(8, int(os.environ.get("CATEGORIZE_MAX_WORKERS", "4") or 4))),
        categorize_chunk_size=max(5, min(60, int(os.environ.get("CATEGORIZE_CHUNK_SIZE", "25") or 25))),
        portfolio_bridge_url=os.environ.get("PORTFOLIO_BRIDGE_URL", "").strip(),
        portfolio_bridge_token=os.environ.get("PORTFOLIO_BRIDGE_TOKEN", "").strip(),
        admin_chat_model=os.environ.get("ADMIN_CHAT_MODEL", "").strip(),
        admin_heavy_model=os.environ.get("ADMIN_HEAVY_MODEL", "").strip(),
        member_chat_model=os.environ.get("MEMBER_CHAT_MODEL", "").strip(),
        member_heavy_model=os.environ.get("MEMBER_HEAVY_MODEL", "").strip(),
        sentry_frontend_dsn=os.environ.get("SENTRY_FRONTEND_DSN", "").strip(),
        sentry_release=_detect_release(root),
    )


def derive_suite_app_url(
    wake_origin: str,
    app_key: str,
    *,
    base_domain: str = "",
    root_dir: Path | str | None = None,
) -> str:
    """Derive a suite app URL from BASE_DOMAIN, WAKE_ORIGIN, or local catalog port."""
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
    """Scan sibling allowlist JSONs (or local app .env files) and return visible suite apps."""
    return build_suite_switcher_payload(
        email=email,
        current_app_key=current_app_key,
        allowlist_file=allowlist_file,
        wake_origin=wake_origin,
        base_domain=base_domain,
        root_dir=root_dir,
        user_role=user_role,
    )


__all__ = [
    "APP_KEY",
    "APP_NAME",
    "APP_TAGLINE",
    "DEFAULT_PORT",
    "ENV_PREFIX",
    "Settings",
    "derive_suite_app_url",
    "get_suite_apps_for_user",
    "load_catalog_suite_apps",
    "load_settings",
    "touch_activity",
]
