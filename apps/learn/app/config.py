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
)
from toolbox_core.config import (
    derive_suite_app_url as _core_derive_suite_app_url,
)
from toolbox_core.runtime import detect_git_release

logger = logging.getLogger("learn.config")

APP_KEY = "learn"
APP_NAME = "Learn"
APP_TAGLINE = "Structured lessons, related topics, flashcards, and curated book & video recommendations."
ENV_PREFIX = "LEARN"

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
    root_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parents[1])
    artifact_origin: str = "http://127.0.0.1:8191"
    artifact_port: int = 8191
    youtube_api_key: str = ""
    fast_model: str = "gemini-helium"
    lesson_model: str = "gemini-helium"
    image_model: str = "gemini-nano-banana-3"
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
    def app_origin(self) -> str:
        return self.origin

    @property
    def activity_touch_path(self) -> Path:
        return self.activity_file

    @property
    def has_wake_hub(self) -> bool:
        return bool((self.wake_origin or "").strip())

    def lesson_dir(self, user_id: str, lesson_id: str) -> Path:
        path = self.users_dir / user_id / "lessons" / lesson_id
        path.mkdir(parents=True, exist_ok=True)
        (path / "artifacts").mkdir(parents=True, exist_ok=True)
        (path / "media").mkdir(parents=True, exist_ok=True)
        return path

    def user_workspace_dir(self, user_id: str) -> Path:
        path = self.users_dir / user_id / "workspace"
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
        8190,
        app_dir=root,
        default_admin_auth_mode="antigravity",
        default_db_filename="learn.db",
        ensure_data_dir=True,
    )
    data_dir = Path(base_kwargs["data_dir"]).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    base_kwargs["data_dir"] = data_dir
    if not os.environ.get("LEARN_DB_PATH") and not os.environ.get("DB_PATH"):
        base_kwargs["db_path"] = data_dir / "learn.db"
    if not os.environ.get("LEARN_ACTIVITY_FILE", "").strip():
        base_kwargs["activity_file"] = default_activity_file("learn")
    if not os.environ.get("ADMIN_GEMINI_DIR", "").strip():
        base_kwargs["admin_gemini_dir"] = Path("~/.gemini-study-admin").expanduser()
    if base_kwargs["allowlist_file"] is not None:
        base_kwargs["allowlist_file"] = Path(base_kwargs["allowlist_file"]).expanduser().resolve()
    base_kwargs["sentry_release"] = detect_git_release("learn", root)

    artifact_port = _safe_int_env("LEARN_ARTIFACT_PORT", 8191)
    artifact_origin = os.environ.get(
        "LEARN_ARTIFACT_ORIGIN", f"http://127.0.0.1:{artifact_port}"
    ).strip().rstrip("/")

    return Settings(
        **base_kwargs,
        root_dir=root,
        artifact_origin=artifact_origin,
        artifact_port=artifact_port,
        youtube_api_key=os.environ.get("YOUTUBE_API_KEY", "").strip(),
        fast_model=os.environ.get("LEARN_FAST_MODEL", "gemini-helium").strip() or "gemini-helium",
        lesson_model=os.environ.get("LEARN_LESSON_MODEL", "gemini-helium").strip() or "gemini-helium",
        image_model=os.environ.get("LEARN_IMAGE_MODEL", "gemini-nano-banana-3").strip()
        or "gemini-nano-banana-3",
        admin_chat_model=os.environ.get("ADMIN_CHAT_MODEL", "").strip(),
        admin_heavy_model=os.environ.get("ADMIN_HEAVY_MODEL", "").strip(),
        member_chat_model=os.environ.get("MEMBER_CHAT_MODEL", "").strip(),
        member_heavy_model=os.environ.get("MEMBER_HEAVY_MODEL", "").strip(),
        sentry_frontend_dsn=os.environ.get("SENTRY_FRONTEND_DSN", "").strip(),
    )
