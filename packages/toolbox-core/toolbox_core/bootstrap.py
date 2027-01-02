"""Unified authenticated bootstrap and session routes (``/api/bootstrap`` + ``/api/me``)."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response

from toolbox_core.config import build_suite_switcher_payload, get_catalog_app_meta
from toolbox_core.preferences import (
    SuitePrefsDB,
    default_bootstrap_prefs,
    resolve_suite_prefs_db_path,
)


def _resolve_bootstrap_suite_prefs(
    email: str,
    *,
    suite_prefs: Mapping[str, Any] | None = None,
    suite_prefs_db: SuitePrefsDB | Path | str | None = None,
) -> dict[str, Any]:
    if suite_prefs is not None:
        return dict(suite_prefs)
    clean_email = (email or "").strip().lower()
    if not clean_email:
        return default_bootstrap_prefs()
    if isinstance(suite_prefs_db, SuitePrefsDB):
        return suite_prefs_db.get_bootstrap_prefs(clean_email)
    if suite_prefs_db is not None:
        target = Path(suite_prefs_db).expanduser()
        if target.is_file():
            return SuitePrefsDB(target).get_bootstrap_prefs(clean_email)
        return default_bootstrap_prefs()
    target = resolve_suite_prefs_db_path()
    if target.is_file():
        return SuitePrefsDB(target).get_bootstrap_prefs(clean_email)
    return default_bootstrap_prefs()


def _get_ui_version_hash_lazy() -> str:
    """Lazily resolve ``toolbox_core.ui.get_ui_version_hash()`` without hard import coupling."""
    try:
        from toolbox_core.ui import get_ui_version_hash  # type: ignore[import-not-found]

        return str(get_ui_version_hash())
    except Exception:
        return ""


def _invoke_optional_callback(fn: Callable[..., Any], user: Any, request: Request | None = None) -> Any:
    sig = inspect.signature(fn)
    params = list(sig.parameters.values())
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    if has_varargs or len(positional) >= 2:
        return fn(user, request)
    if len(positional) == 1:
        return fn(user)
    return fn()


def _extract_user_identity(user: Any) -> tuple[str, str, str, bool, dict[str, Any]]:
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in required.")

    if isinstance(user, Mapping):
        raw_email = user.get("email")
        raw_name = user.get("name")
        raw_role = user.get("role")
        raw_is_admin = user.get("is_admin")
        extra = {
            str(k): v
            for k, v in user.items()
            if k not in {"email", "name", "role", "is_admin"}
        }
    else:
        raw_email = getattr(user, "email", None)
        raw_name = getattr(user, "name", None)
        raw_role = getattr(user, "role", None)
        raw_is_admin = getattr(user, "is_admin", None)
        extra = {}

    email = str(raw_email or "").strip().lower()
    if not email:
        raise HTTPException(status_code=401, detail="Sign in required.")

    role = str(raw_role or "").strip().lower()
    if raw_is_admin is not None:
        is_admin = bool(raw_is_admin)
        if not role:
            role = "admin" if is_admin else "member"
    else:
        is_admin = role == "admin"
        if not role:
            role = "member"

    name = str(raw_name or "").strip() or (email.split("@")[0] if "@" in email else email)
    return email, name, role, is_admin, extra


def build_bootstrap_payload(
    app_key: str,
    user_email: str,
    *,
    is_admin: bool = False,
    user_name: str = "",
    user_role: str = "",
    user_extra: Mapping[str, Any] | None = None,
    suite: Mapping[str, Any] | None = None,
    allowlist_file: Path | str | None = None,
    allowlist_dir: Path | str | None = None,
    wake_origin: str = "",
    base_domain: str = "",
    root_dir: Path | str | None = None,
    capabilities: Mapping[str, Any] | None = None,
    extra: Mapping[str, Any] | None = None,
    suite_prefs: Mapping[str, Any] | None = None,
    suite_prefs_db: SuitePrefsDB | Path | str | None = None,
    sample_workspace: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the canonical authenticated bootstrap payload for a Personal Toolbox app."""
    clean_key = (app_key or "").strip().lower()
    clean_email = (user_email or "").strip().lower()
    role = (user_role or "").strip().lower() or ("admin" if is_admin else "member")
    effective_is_admin = bool(is_admin) or role == "admin"
    is_sample_ws = bool(user_extra and user_extra.get("is_sample_workspace") is True)
    actor_email = (
        str(user_extra.get("actor_email") or "").strip().lower()
        if isinstance(user_extra, Mapping)
        else ""
    )

    meta = get_catalog_app_meta(clean_key, root_dir=root_dir)
    app_info: dict[str, Any] = {
        "key": clean_key,
        "name": str(meta.get("name") or clean_key.replace("-", " ").title()),
        "tagline": str(meta.get("tagline") or ""),
        "accent": {
            "light": str(meta.get("accent_light") or "#5c626b"),
            "dark": str(meta.get("accent_dark") or "#9aa3b2"),
        },
        "group": str(meta.get("group") or "advisor"),
    }

    if suite is not None:
        suite_payload = dict(suite)
        if is_sample_ws:
            suite_payload["is_admin"] = effective_is_admin
    else:
        suite_payload = build_suite_switcher_payload(
            clean_email,
            clean_key,
            allowlist_file=allowlist_file,
            allowlist_dir=allowlist_dir,
            wake_origin=wake_origin,
            base_domain=base_domain,
            root_dir=root_dir,
            user_role=role,
            actor_email=actor_email if is_sample_ws else "",
            sample_role=role if is_sample_ws else "",
        )

    # Keep app-local admin authority strictly scoped to the current app (suite.is_admin
    # only controls Wake Portal admin links in the suite switcher).
    user_obj: dict[str, Any] = {
        "email": clean_email,
        "name": (user_name or "").strip() or (clean_email.split("@")[0] if "@" in clean_email else clean_email),
        "role": role,
        "is_admin": effective_is_admin,
    }
    if user_extra:
        for k, v in user_extra.items():
            user_obj.setdefault(str(k), v)

    payload: dict[str, Any] = {
        "authenticated": True,
        "user": user_obj,
        "suite": suite_payload,
        "suite_prefs": _resolve_bootstrap_suite_prefs(
            clean_email,
            suite_prefs=suite_prefs,
            suite_prefs_db=suite_prefs_db,
        ),
        "app": app_info,
        "capabilities": dict(capabilities) if capabilities is not None else {},
        "ui_version": _get_ui_version_hash_lazy(),
    }
    if sample_workspace is not None:
        payload["sample_workspace"] = dict(sample_workspace)
    if extra:
        for k, v in extra.items():
            if k == "authenticated":
                continue
            payload[str(k)] = v

    return payload


def register_bootstrap_routes(
    app: FastAPI,
    *,
    app_key: str,
    get_current_user: Callable[..., Any],
    capabilities: Mapping[str, Any] | Callable[..., Mapping[str, Any]] | None = None,
    extra_builder: Callable[..., Mapping[str, Any] | None] | None = None,
    suite_builder: Callable[..., Mapping[str, Any]] | None = None,
    sample_workspace_builder: Callable[..., Mapping[str, Any] | None] | None = None,
    allowlist_file: Path | str | None = None,
    allowlist_dir: Path | str | None = None,
    wake_origin: str = "",
    base_domain: str = "",
    root_dir: Path | str | None = None,
    suite_prefs_db: SuitePrefsDB | Path | str | None = None,
) -> None:
    """Mount strict ``401`` ``GET /api/bootstrap`` and ``GET /api/me``.

    Unauthenticated callers ALWAYS receive ``HTTP 401`` and NEVER receive ``suite`` or ``user`` data.
    """

    def _build_payload(request: Request, user: Any) -> dict[str, Any]:
        email, name, role, is_admin, user_extra = _extract_user_identity(user)

        if callable(capabilities):
            resolved_caps = _invoke_optional_callback(capabilities, user, request) or {}
        else:
            resolved_caps = dict(capabilities) if capabilities is not None else {}

        suite_user = user
        if (
            isinstance(user, Mapping)
            and user.get("is_sample_workspace") is True
            and user.get("actor_email")
        ):
            suite_user = {**user, "email": str(user["actor_email"]).strip().lower()}

        resolved_suite = (
            _invoke_optional_callback(suite_builder, suite_user, request)
            if callable(suite_builder)
            else None
        )
        resolved_extra = (
            _invoke_optional_callback(extra_builder, user, request)
            if callable(extra_builder)
            else None
        )
        resolved_sample = (
            _invoke_optional_callback(sample_workspace_builder, user, request)
            if callable(sample_workspace_builder)
            else None
        )
        resolved_extra_map = dict(resolved_extra) if isinstance(resolved_extra, Mapping) else {}
        mem_client = getattr(app.state, "memory_bridge_client", None)
        if mem_client is not None:
            mem_configured = bool(getattr(mem_client, "is_configured", False))
            resolved_caps = dict(resolved_caps)
            resolved_caps.setdefault("memory", mem_configured)
            if mem_configured and "memory_origin" not in resolved_extra_map:
                origin_resolver = getattr(app.state, "memory_origin_resolver", None)
                mem_origin = str(origin_resolver() if callable(origin_resolver) else "").strip()
                if mem_origin:
                    resolved_extra_map["memory_origin"] = mem_origin

        state_prefs_db = getattr(app.state, "suite_prefs_db", None)
        if isinstance(suite_prefs_db, SuitePrefsDB):
            effective_prefs_db: SuitePrefsDB | Path | str | None = suite_prefs_db
        elif isinstance(state_prefs_db, SuitePrefsDB):
            effective_prefs_db = state_prefs_db
        else:
            effective_prefs_db = suite_prefs_db

        return build_bootstrap_payload(
            app_key,
            email,
            is_admin=is_admin,
            user_name=name,
            user_role=role,
            user_extra=user_extra,
            suite=resolved_suite,
            allowlist_file=allowlist_file,
            allowlist_dir=allowlist_dir,
            wake_origin=wake_origin,
            base_domain=base_domain,
            root_dir=root_dir,
            capabilities=resolved_caps,
            extra=resolved_extra_map or None,
            suite_prefs_db=effective_prefs_db,
            sample_workspace=resolved_sample,
        )

    user_dep = Depends(get_current_user)

    @app.get("/api/bootstrap")
    def api_bootstrap(request: Request, response: Response, user: Any = user_dep) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return _build_payload(request, user)

    @app.get("/api/me")
    def api_me(request: Request, response: Response, user: Any = user_dep) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return _build_payload(request, user)
