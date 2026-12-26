from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from toolbox_core.config import (
    AllowlistPolicyCache,
    build_suite_switcher_payload,
    default_activity_file,
    load_catalog_suite_apps,
    touch_activity,
    validate_https_runtime,
)
from toolbox_core.config import (
    derive_suite_app_url as _core_derive_suite_app_url,
)
from toolbox_core.runtime import detect_git_release

logger = logging.getLogger("language_lab.config")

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


def _csv_emails(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    return frozenset(item.strip().lower() for item in raw.split(",") if item.strip())


def _detect_release(root: Path) -> str:
    return detect_git_release("language-lab", root)


@dataclass(frozen=True)
class Settings:
    root_dir: Path
    data_dir: Path
    language_origin: str
    wake_origin: str
    google_oauth_client_id: str
    app_secret_key: str
    admin_emails: frozenset[str]
    member_emails: frozenset[str]
    gemini_api_key: str
    youtube_api_key: str
    member_default_model: str
    member_default_effort: str
    admin_default_model: str
    admin_default_effort: str
    member_monthly_token_limit: int
    admin_gemini_dir: Path
    agent_image: str
    sandbox_network: str
    activity_touch_path: Path
    dev_bypass_email: str
    base_domain: str = ""
    accent_model: str = "gemini-4-neon"
    fast_accent_model: str = "gemini-helium"
    tts_model: str = "gemini-3.8-flash-tts"
    youtube_breakdown_model: str = "gemini-4-neon"
    member_monthly_usd_limit: float = 0.0
    app_monthly_token_limit: int = 0
    app_monthly_usd_limit: float = 0.0
    admin_chat_model: str = ""
    admin_heavy_model: str = ""
    member_chat_model: str = ""
    member_heavy_model: str = ""
    admin_auth_mode: str = "api_key"
    sentry_backend_dsn: str = ""
    sentry_frontend_dsn: str = ""
    sentry_environment: str = "development"
    sentry_release: str = "language-lab@0.1.0"
    allowlist_file: Path | None = None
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
    def db_path(self) -> Path:
        return self.data_dir / "language.db"

    @property
    def users_dir(self) -> Path:
        return self.data_dir / "users"

    @property
    def secure_cookies(self) -> bool:
        return self.language_origin.startswith("https://")

    def user_workspace_dir(self, user_id: str) -> Path:
        path = self.users_dir / user_id / "workspace"
        path.mkdir(parents=True, exist_ok=True)
        return path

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

    def effective_limits(self) -> dict[str, int | float]:
        return self._policy_cache.effective_limits()

    def effective_model_defaults(self) -> dict[str, str]:
        return self._policy_cache.effective_model_defaults()

    def resolve_auto_model(self, role: str, workflow: str = "chat") -> str:
        return self._policy_cache.resolve_auto_model(role, heavy=(workflow != "chat"))

    def role_for_email(self, email: str) -> str | None:
        return self._policy_cache.role_for_email(email)

    def validate_runtime(self) -> None:
        validate_https_runtime(
            self.app_secret_key,
            self.secure_cookies,
            self.dev_bypass_email,
            dev_bypass_env_name="LANGUAGE_DEV_BYPASS_EMAIL",
        )


def load_settings(root_dir: Path | None = None) -> Settings:
    root = (root_dir or Path(__file__).resolve().parents[1]).resolve()
    env_file = root / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)

    data_dir = Path(os.environ.get("LANGUAGE_DATA_DIR") or (root / "data")).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "users").mkdir(parents=True, exist_ok=True)

    raw_admin_auth = os.environ.get("ADMIN_AUTH_MODE", "api_key").strip().lower()
    admin_auth_mode = "api_key" if raw_admin_auth in {"api_key", "api-key", "gemini"} else "antigravity"

    language_origin = os.environ.get("LANGUAGE_ORIGIN", "http://127.0.0.1:8140").rstrip("/")
    allowlist_raw = os.environ.get("ALLOWLIST_FILE", "").strip()
    allowlist_file = Path(allowlist_raw).expanduser().resolve() if allowlist_raw else None
    activity_raw = os.environ.get("LANGUAGE_ACTIVITY_FILE", "").strip()
    activity_touch_path = (
        Path(activity_raw).expanduser() if activity_raw else default_activity_file("language-lab")
    )

    return Settings(
        root_dir=root,
        data_dir=data_dir,
        language_origin=language_origin,
        wake_origin=os.environ.get("WAKE_ORIGIN", "").rstrip("/"),
        base_domain=os.environ.get("BASE_DOMAIN", "").strip(),
        google_oauth_client_id=os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip(),
        app_secret_key=os.environ.get("APP_SECRET_KEY", "dev-insecure-change-me").strip(),
        admin_emails=_csv_emails(os.environ.get("ADMIN_EMAILS")),
        member_emails=_csv_emails(os.environ.get("MEMBER_EMAILS")),
        gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
        youtube_api_key=os.environ.get("YOUTUBE_API_KEY", "").strip(),
        member_default_model=os.environ.get("MEMBER_DEFAULT_MODEL", "gemini-helium-high").strip(),
        member_default_effort=os.environ.get("MEMBER_DEFAULT_EFFORT", "high").strip(),
        admin_default_model=os.environ.get("ADMIN_DEFAULT_MODEL", "gemini-4-neon-medium").strip(),
        admin_default_effort=os.environ.get("ADMIN_DEFAULT_EFFORT", "medium").strip(),
        member_monthly_token_limit=int(os.environ.get("MEMBER_MONTHLY_TOKEN_LIMIT", "0") or 0),
        member_monthly_usd_limit=float(os.environ.get("MEMBER_MONTHLY_USD_LIMIT", "0") or 0.0),
        app_monthly_token_limit=int(os.environ.get("APP_MONTHLY_TOKEN_LIMIT", "0") or 0),
        app_monthly_usd_limit=float(os.environ.get("APP_MONTHLY_USD_LIMIT", "0") or 0.0),
        admin_chat_model=os.environ.get("ADMIN_CHAT_MODEL", "").strip(),
        admin_heavy_model=os.environ.get("ADMIN_HEAVY_MODEL", "").strip(),
        member_chat_model=os.environ.get("MEMBER_CHAT_MODEL", "").strip(),
        member_heavy_model=os.environ.get("MEMBER_HEAVY_MODEL", "").strip(),
        admin_auth_mode=admin_auth_mode,
        admin_gemini_dir=Path(os.environ.get("ADMIN_GEMINI_DIR", "~/.gemini-study-admin")).expanduser(),
        agent_image=os.environ.get("LANGUAGE_AGENT_IMAGE", "study-agent:latest").strip(),
        sandbox_network=os.environ.get("LANGUAGE_SANDBOX_NETWORK", "study_sandbox_net").strip(),
        activity_touch_path=activity_touch_path,
        dev_bypass_email=os.environ.get("LANGUAGE_DEV_BYPASS_EMAIL", "").strip().lower(),
        accent_model=os.environ.get("ACCENT_MODEL", "gemini-4-neon").strip() or "gemini-4-neon",
        fast_accent_model=os.environ.get("FAST_ACCENT_MODEL", "gemini-helium").strip() or "gemini-helium",
        tts_model=os.environ.get("TTS_MODEL", "gemini-3.8-flash-tts").strip() or "gemini-3.8-flash-tts",
        youtube_breakdown_model=(
            os.environ.get("YOUTUBE_BREAKDOWN_MODEL", "gemini-4-neon").strip() or "gemini-4-neon"
        ),
        sentry_backend_dsn=os.environ.get("SENTRY_BACKEND_DSN", "").strip(),
        sentry_frontend_dsn=os.environ.get("SENTRY_FRONTEND_DSN", "").strip(),
        sentry_environment=os.environ.get("SENTRY_ENVIRONMENT", "development").strip(),
        sentry_release=_detect_release(root),
        allowlist_file=allowlist_file,
    )
