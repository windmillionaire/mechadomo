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

logger = logging.getLogger("giving_planner.config")

APP_KEY = "giving"
APP_NAME = "Giving Planner"
APP_TAGLINE = (
    "Private DAF & charitable giving portfolio planner with drop-in Schwab CSV history, "
    "live IRS Form 990 financials, multi-axis charity audits & AI Giving Advisor"
)
ENV_PREFIX = "GIVING"


def _detect_release(root: Path) -> str:
    return detect_git_release("giving-planner", root)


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


@dataclass(frozen=True)
class Settings(BaseToolboxSettings):
    root_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parents[1])
    portfolio_bridge_url: str = ""
    portfolio_bridge_token: str = ""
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
                "admin_default_model": self.admin_default_model,
                "member_default_model": self.member_default_model,
            },
            admin_auth_mode=self.admin_auth_mode,
        )
        object.__setattr__(self, "_policy_cache", cache)

    @property
    def giving_origin(self) -> str:
        return self.origin

    @property
    def activity_touch_path(self) -> Path:
        return self.activity_file

    def user_org_docs_dir(self, user_id: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(user_id))[:80] or "user"
        path = self.users_dir / safe / "org-docs"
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

    def effective_models_for_role(self, role: str, workflow: str = "chat") -> tuple[str, str]:
        _, _, _, overrides = self.effective_policy()
        is_heavy = workflow != "chat"
        if role == "admin":
            key = "admin_heavy" if is_heavy else "admin_chat"
            model = (
                overrides.get(key)
                or (self.admin_heavy_model if is_heavy else self.admin_chat_model)
                or overrides.get("admin_default_model")
                or self.admin_default_model
            )
            effort = overrides.get("admin_default_effort") or self.admin_default_effort
        else:
            key = "member_heavy" if is_heavy else "member_chat"
            model = (
                overrides.get(key)
                or (self.member_heavy_model if is_heavy else self.member_chat_model)
                or overrides.get("member_default_model")
                or self.member_default_model
            )
            effort = overrides.get("member_default_effort") or self.member_default_effort
        for tier in ("low", "medium", "high", "xhigh"):
            if model.endswith(f"-{tier}"):
                effort = tier
                break
        return model, effort


def load_settings(root_dir: Path | None = None) -> Settings:
    root = (root_dir or Path(__file__).resolve().parents[1]).resolve()
    base_kwargs = load_base_settings_kwargs(
        APP_KEY,
        APP_NAME,
        APP_TAGLINE,
        ENV_PREFIX,
        8150,
        app_dir=root,
        default_admin_auth_mode="api_key",
        default_db_filename="giving.db",
        ensure_data_dir=True,
    )
    data_dir = Path(base_kwargs["data_dir"]).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    base_kwargs["data_dir"] = data_dir
    if not os.environ.get("GIVING_DB_PATH") and not os.environ.get("DB_PATH"):
        base_kwargs["db_path"] = data_dir / "giving.db"
    if not os.environ.get("APP_SECRET_KEY", "").strip():
        base_kwargs["app_secret_key"] = "dev-only-giving-secret"
    if not os.environ.get("GIVING_ACTIVITY_FILE", "").strip():
        base_kwargs["activity_file"] = default_activity_file("giving-planner")
    if not os.environ.get("ADMIN_GEMINI_DIR", "").strip():
        base_kwargs["admin_gemini_dir"] = Path("~/.gemini-study-admin").expanduser()
    if not os.environ.get("ADMIN_DEFAULT_MODEL", "").strip():
        base_kwargs["admin_default_model"] = "gemini-4-neon-medium"
    if not os.environ.get("ADMIN_DEFAULT_EFFORT", "").strip():
        base_kwargs["admin_default_effort"] = "medium"
    if not os.environ.get("MEMBER_DEFAULT_MODEL", "").strip():
        base_kwargs["member_default_model"] = "gemini-helium-high"
    if not os.environ.get("MEMBER_DEFAULT_EFFORT", "").strip():
        base_kwargs["member_default_effort"] = "high"
    base_kwargs["member_monthly_token_limit"] = max(0, int(base_kwargs["member_monthly_token_limit"]))
    base_kwargs["member_monthly_usd_limit"] = max(0.0, float(base_kwargs["member_monthly_usd_limit"]))
    base_kwargs["app_monthly_token_limit"] = max(0, int(base_kwargs["app_monthly_token_limit"]))
    base_kwargs["app_monthly_usd_limit"] = max(0.0, float(base_kwargs["app_monthly_usd_limit"]))
    base_kwargs["sentry_release"] = _detect_release(root)

    return Settings(
        **base_kwargs,
        root_dir=root,
        portfolio_bridge_url=os.environ.get("PORTFOLIO_BRIDGE_URL", "").strip(),
        portfolio_bridge_token=os.environ.get("PORTFOLIO_BRIDGE_TOKEN", "").strip(),
        admin_chat_model=os.environ.get("ADMIN_CHAT_MODEL", "").strip(),
        admin_heavy_model=os.environ.get("ADMIN_HEAVY_MODEL", "").strip(),
        member_chat_model=os.environ.get("MEMBER_CHAT_MODEL", "").strip(),
        member_heavy_model=os.environ.get("MEMBER_HEAVY_MODEL", "").strip(),
        sentry_frontend_dsn=os.environ.get("SENTRY_FRONTEND_DSN", "").strip(),
    )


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
