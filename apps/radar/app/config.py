"""Configuration loader for Radar (backed by toolbox_core)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from toolbox_core.config import (
    AllowlistPolicyCache,
    build_suite_switcher_payload,
    default_activity_file,
    touch_activity,
    validate_https_runtime,
)

APP_KEY = "radar"
APP_NAME = "Radar"
APP_TAGLINE = (
    "Personal places & events radar with neighborhood lookup, Leaflet maps, "
    "Google Places verification, and AI Scout discovery"
)
ENV_PREFIX = "RADAR"

__all__ = [
    "APP_KEY",
    "APP_NAME",
    "APP_TAGLINE",
    "ENV_PREFIX",
    "Settings",
    "build_suite_switcher_payload",
    "load_settings",
    "touch_activity",
]


def _csv_emails(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    return frozenset(item.strip().lower() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    app_key: str
    app_name: str
    tagline: str
    origin: str
    port: int
    app_secret_key: str
    google_oauth_client_id: str
    admin_emails: frozenset[str]
    member_emails: frozenset[str]
    allowlist_file: Path | None
    wake_origin: str
    base_domain: str
    dev_bypass_email: str
    data_dir: Path
    db_path: Path
    activity_file: Path
    gemini_api_key: str = ""
    google_places_api_key: str = ""
    internal_context_token: str = ""
    fast_model: str = "gemini-helium"
    deep_model: str = "gemini-helium"
    admin_gemini_dir: Path = field(default_factory=lambda: Path.home() / ".gemini")
    agent_image: str = "study-agent:latest"
    sandbox_network: str = "study_sandbox_net"
    admin_auth_mode: str = "antigravity"
    admin_default_model: str = "auto"
    admin_default_effort: str = "high"
    member_default_model: str = "auto"
    member_default_effort: str = "high"
    member_monthly_token_limit: int = 0
    member_monthly_usd_limit: float = 0.0
    app_monthly_token_limit: int = 0
    app_monthly_usd_limit: float = 0.0
    sentry_backend_dsn: str = ""
    sentry_environment: str = "development"
    _policy_cache: AllowlistPolicyCache = field(init=False, repr=False, compare=False)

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
            admin_auth_mode=self.admin_auth_mode,
        )
        object.__setattr__(self, "_policy_cache", cache)

    @property
    def users_dir(self) -> Path:
        return self.data_dir / "users"

    @property
    def secure_cookies(self) -> bool:
        return self.origin.startswith("https://")

    @property
    def google_places_configured(self) -> bool:
        return bool(self.google_places_api_key.strip())

    def user_workspace_dir(self, user_id: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in user_id)[:80] or "user"
        path = self.users_dir / safe / "workspace"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def validate_runtime(self) -> None:
        validate_https_runtime(
            self.app_secret_key,
            self.secure_cookies,
            self.dev_bypass_email,
            dev_bypass_env_name=f"{ENV_PREFIX}_DEV_BYPASS_EMAIL",
        )

    def build_policy_cache(self) -> AllowlistPolicyCache:
        return self._policy_cache

    def role_for_email(self, email: str) -> str | None:
        return self._policy_cache.role_for_email(email)

    def effective_limits(self) -> dict[str, int | float]:
        return self._policy_cache.effective_limits()

    def resolve_auto_model(self, role: str, workflow: str = "chat") -> str:
        return self._policy_cache.resolve_auto_model(role, heavy=(workflow != "chat"))

    def suite_payload(self, email: str, user_role: str) -> dict[str, Any]:
        return build_suite_switcher_payload(
            email,
            self.app_key,
            allowlist_file=self.allowlist_file,
            wake_origin=self.wake_origin,
            base_domain=self.base_domain,
            user_role=user_role,
        )


def load_settings(app_dir: Path | None = None) -> Settings:
    base_dir = (app_dir or Path(__file__).resolve().parents[1]).resolve()
    env_file = base_dir / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)

    raw_port = os.environ.get(f"{ENV_PREFIX}_PORT", "8210").strip()
    try:
        port = int(raw_port)
    except ValueError:
        port = 8210

    origin = (
        os.environ.get(f"{ENV_PREFIX}_ORIGIN", f"http://127.0.0.1:{port}").strip().rstrip("/")
    )
    data_dir = Path(
        os.environ.get(f"{ENV_PREFIX}_DATA_DIR")
        or os.environ.get("DATA_DIR")
        or str(base_dir / "data")
    ).expanduser()
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = Path(
        os.environ.get(f"{ENV_PREFIX}_DB_PATH")
        or os.environ.get("DB_PATH")
        or str(data_dir / f"{APP_KEY}.db")
    ).expanduser()
    al_raw = os.environ.get("ALLOWLIST_FILE", "").strip()
    allowlist_file = Path(al_raw).expanduser() if al_raw else None
    act_raw = os.environ.get(f"{ENV_PREFIX}_ACTIVITY_FILE", "").strip()
    activity_file = Path(act_raw).expanduser() if act_raw else default_activity_file(APP_KEY)
    dev_bypass = (
        os.environ.get(f"{ENV_PREFIX}_DEV_BYPASS_EMAIL")
        or os.environ.get("DEV_BYPASS_EMAIL")
        or ""
    ).strip().lower()
    raw_admin_auth = os.environ.get("ADMIN_AUTH_MODE", "antigravity").strip().lower()
    admin_auth_mode = "api_key" if raw_admin_auth in {"api_key", "api-key", "gemini"} else "antigravity"
    admin_gemini_dir = Path(
        os.environ.get("ADMIN_GEMINI_DIR") or str(Path.home() / ".gemini")
    ).expanduser()

    return Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        origin=origin,
        port=port,
        app_secret_key=os.environ.get("APP_SECRET_KEY", "dev-insecure-change-me").strip(),
        google_oauth_client_id=os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip(),
        admin_emails=_csv_emails(os.environ.get("ADMIN_EMAILS")),
        member_emails=_csv_emails(os.environ.get("MEMBER_EMAILS")),
        allowlist_file=allowlist_file,
        wake_origin=os.environ.get("WAKE_ORIGIN", "").strip().rstrip("/"),
        base_domain=os.environ.get("BASE_DOMAIN", "").strip().lower(),
        dev_bypass_email=dev_bypass,
        data_dir=data_dir,
        db_path=db_path,
        activity_file=activity_file,
        gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
        google_places_api_key=os.environ.get("GOOGLE_PLACES_API_KEY", "").strip(),
        internal_context_token=os.environ.get("INTERNAL_CONTEXT_TOKEN", "").strip(),
        fast_model=os.environ.get("RADAR_FAST_MODEL", "gemini-helium").strip() or "gemini-helium",
        deep_model=os.environ.get("RADAR_DEEP_MODEL", "gemini-helium").strip() or "gemini-helium",
        admin_gemini_dir=admin_gemini_dir,
        agent_image=os.environ.get("RADAR_AGENT_IMAGE", "study-agent:latest").strip()
        or "study-agent:latest",
        sandbox_network=os.environ.get("RADAR_SANDBOX_NETWORK", "study_sandbox_net").strip()
        or "study_sandbox_net",
        admin_auth_mode=admin_auth_mode,
        admin_default_model=os.environ.get("ADMIN_DEFAULT_MODEL", "auto").strip() or "auto",
        admin_default_effort=os.environ.get("ADMIN_DEFAULT_EFFORT", "high").strip() or "high",
        member_default_model=os.environ.get("MEMBER_DEFAULT_MODEL", "auto").strip() or "auto",
        member_default_effort=os.environ.get("MEMBER_DEFAULT_EFFORT", "high").strip() or "high",
        member_monthly_token_limit=int(os.environ.get("MEMBER_MONTHLY_TOKEN_LIMIT", "0") or 0),
        member_monthly_usd_limit=float(os.environ.get("MEMBER_MONTHLY_USD_LIMIT", "0") or 0.0),
        app_monthly_token_limit=int(os.environ.get("APP_MONTHLY_TOKEN_LIMIT", "0") or 0),
        app_monthly_usd_limit=float(os.environ.get("APP_MONTHLY_USD_LIMIT", "0") or 0.0),
        sentry_backend_dsn=os.environ.get("SENTRY_BACKEND_DSN", "").strip(),
        sentry_environment=os.environ.get("SENTRY_ENVIRONMENT", "development").strip(),
    )
