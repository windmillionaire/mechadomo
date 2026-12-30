"""Configuration loader for Study Studio (backed by ``toolbox_core.config.BaseToolboxSettings``)."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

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

logger = logging.getLogger("study_studio.config")

APP_KEY = "study"
APP_NAME = "Study Studio"
APP_TAGLINE = (
    "Private family & student AI tutor with Python math verification, "
    "photo-graded practice tests, and isolated HTML study tools"
)
ENV_PREFIX = "STUDY"
DEFAULT_PORT = 8080
DEFAULT_ARTIFACT_PORT = 8081

__all__ = [
    "APP_KEY",
    "APP_NAME",
    "APP_TAGLINE",
    "DEFAULT_ARTIFACT_PORT",
    "DEFAULT_PORT",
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
    allow_local: bool = False,
    root_dir: Path | str | None = None,
) -> str:
    """Derive a suite app URL via ``toolbox_core.config.derive_suite_app_url``.

    Preserves the legacy ``(wake_origin, app_key)`` positional signature while
    supporting ``base_domain`` (domain mode without Wake Hub) and local
    ``127.0.0.1`` fallback when ``allow_local=True``.
    """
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
    """Return authorized suite switcher apps via ``toolbox_core.config``."""
    return build_suite_switcher_payload(
        email,
        current_app_key,
        allowlist_file=allowlist_file,
        wake_origin=wake_origin,
        base_domain=base_domain,
        root_dir=root_dir,
        user_role=user_role,
    )


def _safe_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings(BaseToolboxSettings):
    """Study Studio settings extending ``BaseToolboxSettings`` with dual-server artifact isolation and model routing."""

    root_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parents[1])
    artifact_origin: str = "http://127.0.0.1:8081"
    artifact_port: int = DEFAULT_ARTIFACT_PORT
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
    def study_origin(self) -> str:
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
        p = self._policy_cache.get_policy()
        defaults = self._policy_cache.effective_model_defaults()
        return {
            **defaults,
            "_has_admin_heavy_override": (
                "1" if (p.model_defaults.get("admin_heavy") or self.admin_heavy_model) else ""
            ),
        }

    def resolve_auto_model(
        self,
        role: str,
        workflow: str = "chat",
        requested: str = "",
        *,
        tier: str = "auto",
    ) -> str:
        req = (requested or "").strip()
        if req and req.lower() not in {"auto", "default"}:
            return req
        defaults = self.effective_model_defaults()
        is_admin_sub = role == "admin" and self.admin_auth_mode != "api_key"
        clean_tier = (tier or "auto").strip().lower()
        if clean_tier == "fast":
            return "gemini-helium-low"
        if clean_tier == "balanced":
            return defaults["admin_chat"] if is_admin_sub else defaults["member_chat"]
        if clean_tier == "deep":
            return defaults["admin_heavy"] if is_admin_sub else defaults["member_heavy"]
        if is_admin_sub:
            if workflow == "chat":
                return defaults["admin_chat"]
            if workflow == "test_grade" and not defaults["_has_admin_heavy_override"]:
                return "gemini-4-neon-xhigh"
            return defaults["admin_heavy"]
        if workflow == "chat":
            return defaults["member_chat"]
        return defaults["member_heavy"]

    def validate_runtime(self) -> None:
        validate_https_runtime(
            self.app_secret_key,
            self.secure_cookies,
            self.dev_bypass_email,
            dev_bypass_env_name="STUDY_DEV_BYPASS_EMAIL",
        )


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
        default_db_filename="studio.db",
        ensure_data_dir=True,
    )

    studio_port = _safe_int_env("STUDIO_PORT", int(base_kwargs["port"]))
    artifact_port = _safe_int_env("ARTIFACT_PORT", DEFAULT_ARTIFACT_PORT)
    base_kwargs["port"] = studio_port
    if not os.environ.get("STUDY_ORIGIN", "").strip():
        base_kwargs["origin"] = f"http://127.0.0.1:{studio_port}"

    data_dir = Path(base_kwargs["data_dir"]).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    base_kwargs["data_dir"] = data_dir
    if not (os.environ.get("STUDY_DB_PATH") or os.environ.get("DB_PATH")):
        base_kwargs["db_path"] = data_dir / "studio.db"

    raw_activity = os.environ.get("STUDY_ACTIVITY_FILE", "").strip()
    if not raw_activity:
        base_kwargs["activity_file"] = default_activity_file("study-studio")

    if not os.environ.get("ADMIN_GEMINI_DIR", "").strip():
        base_kwargs["admin_gemini_dir"] = (Path.home() / ".gemini-study-admin").expanduser()

    base_kwargs["admin_default_model"] = os.environ.get("ADMIN_DEFAULT_MODEL", "").strip()
    base_kwargs["member_default_model"] = os.environ.get("MEMBER_DEFAULT_MODEL", "").strip()

    origin = str(base_kwargs["origin"])
    base_kwargs["sentry_environment"] = os.environ.get("SENTRY_ENVIRONMENT", "").strip() or (
        "production" if origin.startswith("https://") else "development"
    )
    base_kwargs["sentry_release"] = detect_git_release("study-studio", root)

    artifact_origin = os.environ.get(
        "ARTIFACT_ORIGIN",
        f"http://127.0.0.1:{artifact_port}",
    ).strip().rstrip("/")

    return Settings(
        **base_kwargs,
        root_dir=root,
        artifact_origin=artifact_origin,
        artifact_port=artifact_port,
        admin_chat_model=os.environ.get("ADMIN_CHAT_MODEL", "").strip(),
        admin_heavy_model=os.environ.get("ADMIN_HEAVY_MODEL", "").strip(),
        member_chat_model=os.environ.get("MEMBER_CHAT_MODEL", "").strip(),
        member_heavy_model=os.environ.get("MEMBER_HEAVY_MODEL", "").strip(),
        sentry_frontend_dsn=os.environ.get("SENTRY_FRONTEND_DSN", "").strip(),
    )
