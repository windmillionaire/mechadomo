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

logger = logging.getLogger("portfolio_planner.config")

__all__ = [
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


def _detect_release(root: Path) -> str:
    return detect_git_release("portfolio-planner", root)


@dataclass(frozen=True)
class Settings(BaseToolboxSettings):
    root_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parents[1])
    admin_chat_model: str = ""
    admin_heavy_model: str = ""
    member_chat_model: str = ""
    member_heavy_model: str = ""
    sentry_frontend_dsn: str = ""
    tiingo_api_key: str = ""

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
    def portfolio_origin(self) -> str:
        return self.origin

    @property
    def activity_touch_path(self) -> Path:
        return self.activity_file

    def user_statements_dir(self, user_id: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(user_id))[:80] or "user"
        path = self.users_dir / safe / "statements"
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
        "portfolio",
        "Portfolio Planner",
        "Privacy-first asset allocation, tax-aware rebalancing, What-If flyer sizing, and AI Portfolio Advisor",
        "PORTFOLIO",
        8100,
        app_dir=root,
        default_db_filename="portfolio.db",
        ensure_data_dir=True,
    )
    data_dir = Path(base_kwargs["data_dir"]).resolve()
    base_kwargs["data_dir"] = data_dir
    (data_dir / "users").mkdir(parents=True, exist_ok=True)

    if not os.environ.get("PORTFOLIO_ACTIVITY_FILE", "").strip():
        base_kwargs["activity_file"] = default_activity_file("portfolio-planner")

    if not os.environ.get("ADMIN_GEMINI_DIR", "").strip() and base_kwargs["admin_auth_mode"] == "antigravity":
        base_kwargs["admin_gemini_dir"] = Path("~/.gemini-study-admin").expanduser()

    if base_kwargs["allowlist_file"] is not None:
        base_kwargs["allowlist_file"] = Path(base_kwargs["allowlist_file"]).resolve()

    base_kwargs["sentry_release"] = _detect_release(root)

    return Settings(
        **base_kwargs,
        root_dir=root,
        admin_chat_model=os.environ.get("ADMIN_CHAT_MODEL", "").strip(),
        admin_heavy_model=os.environ.get("ADMIN_HEAVY_MODEL", "").strip(),
        member_chat_model=os.environ.get("MEMBER_CHAT_MODEL", "").strip(),
        member_heavy_model=os.environ.get("MEMBER_HEAVY_MODEL", "").strip(),
        sentry_frontend_dsn=os.environ.get("SENTRY_FRONTEND_DSN", "").strip(),
        tiingo_api_key=os.environ.get("TIINGO_API_KEY", "").strip(),
    )
