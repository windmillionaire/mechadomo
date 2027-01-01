"""Reusable FastAPI route registration helpers for Personal Toolbox apps.

Eliminates repeated shell, authentication, bootstrap, and AI advisor streaming/proposal
endpoint boilerplate across apps so bug fixes and security hardening land in one place.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import html as html_lib
import inspect
import io
import json
import logging
import math
import os
import re
import tempfile
import threading
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
    suppress_feedback_scope,
)
from toolbox_core.auth import (
    GOOGLE_REDIRECT_AUTH_PATH,
    AuthError,
    TokenSigner,
    check_queue_owner,
    healthz_response,
    is_dev_bypass_allowed,
    parse_google_redirect_credential,
    render_auth_redirect_error_html,
    verify_google_id_token,
)
from toolbox_core.bootstrap import build_bootstrap_payload, register_bootstrap_routes
from toolbox_core.config import (
    check_usage_budget,
    get_catalog_app_meta,
    should_show_finance_defaults,
    touch_activity,
)
from toolbox_core.csp import CSPPolicy, build_csp_header
from toolbox_core.csv_safe import sanitize_csv_row
from toolbox_core.overrides import clear_override_caches, get_override_errors
from toolbox_core.preferences import (
    MAX_APP_AI_NOTES_LEN,
    SuitePrefsDB,
    default_suite_prefs,
    resolve_settings_suite_prefs_db,
)
from toolbox_core.proposals import (
    ProposalError,
    ProposalRegistry,
    ProposalUndoExpiredError,
    normalize_proposal,
)
from toolbox_core.ratelimit import SlidingWindowRateLimiter, extract_client_ip
from toolbox_core.runtime import install_gzip_middleware
from toolbox_core.sample_workspace import (
    DEFAULT_SAMPLE_LAUNCH_TTL_SEC,
    VALID_SAMPLE_ROLES,
    NonceReplayCache,
    SampleLaunchError,
    SampleWorkspaceProvider,
    is_sample_actor_authorized,
    is_sample_user,
    load_sample_launch_key,
    make_sample_email,
    verify_sample_launch_ticket,
)
from toolbox_core.ui import (
    _resolve_extra_sw_routes_file,
    collect_modulepreload_urls,
    get_ui_version_hash,
    manifest_response,
    mount_app_static,
    mount_toolbox_ui,
    rewrite_static_asset_attrs,
    sw_response,
    toolbox_modulepreload_tags,
    toolbox_ui_head_tags,
)

logger = logging.getLogger("toolbox_core.app_routes")

_HEAD_MARKERS: tuple[str, ...] = ("<!-- TOOLBOX_UI_HEAD -->", "<!-- toolbox:ui-head -->")
_OPTIONAL_BODY = Body(default=None)
_REQUIRED_BODY = Body(...)
_MONTH_KEY_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_TIME_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_MAX_CUSTOM_PROMPT_LEN = 8000
_PUSH_RESYNC_PREF_KEYS: frozenset[str] = frozenset(
    {
        "timezone_mode",
        "timezone",
        "quiet_hours_start",
        "quiet_hours_end",
        "reminder_morning_time",
        "reminder_evening_time",
    }
)


def _normalize_path_aliases(aliases: Sequence[str] | str) -> list[str]:
    raw_items: Sequence[str] = (aliases,) if isinstance(aliases, str) else aliases
    out: list[str] = []
    for item in raw_items:
        clean = str(item or "").strip()
        if clean and clean not in out:
            out.append(clean)
    return out


def _invoke_cb(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Invoke a callback passing only positional and keyword arguments its signature accepts."""
    sig = inspect.signature(fn)
    params = list(sig.parameters.values())
    has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    pos_args = args if has_var_pos else args[: len(positional)]
    bound_pos_names = {p.name for p in positional[: len(pos_args)]}
    kw_names = {
        p.name
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    call_kwargs: dict[str, Any] = {}
    for key, value in kwargs.items():
        if key in bound_pos_names:
            continue
        if key in kw_names:
            call_kwargs[key] = value
        elif has_var_kw and not any(arg is value for arg in pos_args):
            call_kwargs[key] = value
    return fn(*pos_args, **call_kwargs)


def _is_async_callable(fn: Callable[..., Any]) -> bool:
    if inspect.iscoroutinefunction(fn):
        return True
    return not inspect.isroutine(fn) and callable(fn) and inspect.iscoroutinefunction(fn.__call__)


async def _call_offloaded(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Await async callbacks directly and offload synchronous callbacks via ``asyncio.to_thread``."""
    if _is_async_callable(fn):
        return await _invoke_cb(fn, *args, **kwargs)
    val = await asyncio.to_thread(_invoke_cb, fn, *args, **kwargs)
    if inspect.isawaitable(val):
        return await val
    return val


def _role_for_email(settings: Any, email: str) -> str | None:
    if hasattr(settings, "role_for_email"):
        return settings.role_for_email(email)
    return settings.build_policy_cache().role_for_email(email)


def _suite_for_user(
    settings: Any,
    user: Mapping[str, Any],
    request: Request | None,
    suite_builder: Callable[..., Mapping[str, Any]] | None,
) -> dict[str, Any] | None:
    is_sample = is_sample_user(user)
    actor_email = str(user.get("actor_email") or "").strip().lower() if is_sample else ""
    sim_role = str(user.get("role") or "").strip().lower()
    if callable(suite_builder):
        builder_user: Mapping[str, Any] = (
            {**user, "email": actor_email} if (is_sample and actor_email) else user
        )
        out = dict(_invoke_cb(suite_builder, builder_user, request, request=request))
        if is_sample:
            out["is_admin"] = sim_role == "admin"
        return out
    if hasattr(settings, "suite_payload"):
        lookup_email = actor_email if (is_sample and actor_email) else str(user["email"])
        out = dict(settings.suite_payload(lookup_email, str(user["role"])))
        if is_sample:
            out["is_admin"] = sim_role == "admin"
        return out
    return None


def make_current_user_dependency(
    settings: Any,
    signer: TokenSigner,
    *,
    on_authenticated: Callable[..., Any] | None = None,
    allow_implicit_dev_bypass: bool = True,
    allow_dev_bypass_session_email: bool = False,
    revoked_status_code: int = 401,
    enforce_queue_owner: bool = False,
) -> Callable[[Request, Response], dict[str, Any]]:
    """Build a standard FastAPI ``current_user`` dependency backed by signed cookies and dev-bypass."""

    def _finalize_user(user: dict[str, Any], request: Request) -> dict[str, Any]:
        if on_authenticated is not None:
            enriched = _invoke_cb(on_authenticated, user, request, request=request)
            if isinstance(enriched, Mapping):
                user = dict(enriched)
        if enforce_queue_owner:
            owner_id = str(user.get("id") or user.get("uid") or user["email"])
            check_queue_owner(request, owner_id)
        return user

    def current_user(request: Request, response: Response) -> dict[str, Any]:
        claims = signer.read_session_from_request(request)
        revoked_clear_header: str | None = None
        if claims and claims.get("sample") is True:
            actor_email = str(claims.get("actor_email") or "").strip().lower()
            sample_email = str(claims.get("email") or "").strip().lower()
            expected_sample = ""
            if actor_email and "@" in actor_email:
                try:
                    expected_sample = make_sample_email(actor_email)
                except ValueError:
                    expected_sample = ""
            if (
                actor_email
                and expected_sample
                and sample_email == expected_sample
                and is_sample_actor_authorized(settings, actor_email)
            ):
                raw_role = str(claims.get("role") or "member").strip().lower()
                sim_role = raw_role if raw_role in VALID_SAMPLE_ROLES else "member"
                scenario = str(claims.get("sample_scenario") or "").strip().lower()
                actor_name = str(claims.get("actor_name") or actor_email.split("@")[0]).strip()
                touch_activity(settings.activity_file, data_dir=settings.data_dir)
                user: dict[str, Any] = {
                    "email": sample_email,
                    "name": str(claims.get("name") or f"{actor_name} (Sample)"),
                    "role": sim_role,
                    "is_admin": sim_role == "admin",
                    "is_sample_workspace": True,
                    "actor_email": actor_email,
                    "actor_name": actor_name,
                    "sample_scenario": scenario,
                }
                if claims.get("uid"):
                    user["uid"] = str(claims["uid"])
                finalized = _finalize_user(user, request)
                finalized["role"] = sim_role
                finalized["is_admin"] = sim_role == "admin"
                finalized["is_sample_workspace"] = True
                finalized["actor_email"] = actor_email
                finalized["actor_name"] = actor_name
                finalized["sample_scenario"] = scenario
                return finalized

            signer.clear_session_cookie(response, secure=settings.secure_cookies)
            revoked_clear_header = signer.build_clear_cookie_header(secure=settings.secure_cookies)
            raise HTTPException(
                status_code=401,
                detail="Sample workspace session expired or unauthorized.",
                headers={"Set-Cookie": revoked_clear_header},
            )

        if claims:
            email = str(claims.get("email") or "").strip().lower()
            role = _role_for_email(settings, email)
            if (
                not role
                and allow_dev_bypass_session_email
                and is_dev_bypass_allowed(settings.dev_bypass_email, settings.secure_cookies, request=request)
                and email == str(settings.dev_bypass_email or "").strip().lower()
            ):
                role = "admin"
            if role:
                touch_activity(settings.activity_file, data_dir=settings.data_dir)
                user: dict[str, Any] = {
                    "email": email,
                    "name": str(claims.get("name") or email.split("@")[0]),
                    "role": role,
                }
                if claims.get("uid"):
                    user["uid"] = str(claims["uid"])
                return _finalize_user(user, request)

            signer.clear_session_cookie(response, secure=settings.secure_cookies)
            revoked_clear_header = signer.build_clear_cookie_header(secure=settings.secure_cookies)
            if revoked_status_code != 401:
                raise HTTPException(
                    status_code=int(revoked_status_code),
                    detail="Access removed from allowlist.",
                    headers={"Set-Cookie": revoked_clear_header},
                )

        if allow_implicit_dev_bypass and is_dev_bypass_allowed(
            settings.dev_bypass_email, settings.secure_cookies, request=request
        ):
            email = str(settings.dev_bypass_email).strip().lower()
            role = _role_for_email(settings, email) or "admin"
            touch_activity(settings.activity_file, data_dir=settings.data_dir)
            user = {
                "email": email,
                "name": email.split("@")[0],
                "role": role,
            }
            return _finalize_user(user, request)

        err_headers = {"Set-Cookie": revoked_clear_header} if revoked_clear_header else None
        raise HTTPException(status_code=401, detail="Sign in required.", headers=err_headers)

    return current_user


def register_shell_routes(
    app: FastAPI,
    *,
    settings: Any,
    static_dir: Path | str,
    include_advisor: bool = True,
    extra_precache: list[str] | None = None,
    extra_sw_routes_js: str = "",
    extra_sw_routes_file: Path | str | None = None,
    sw_cacheable_api_paths: Sequence[str] | None = None,
    sw_offline_header: str = "",
    sw_extra_keep_caches: Sequence[str] | None = None,
    auto_precache_static: bool = True,
    html_transform: Callable[[str, Callable[[str], str]], str] | None = None,
    ui_prefix: str = "/_toolbox/ui",
    static_prefix: str = "/static",
    extra_imports: Mapping[str, str] | None = None,
    modulepreload_entry: str | None = "app.js",
    enable_gzip: bool = True,
    csp_policy: CSPPolicy | None = None,
    enable_push: bool = False,
    push_default_title: str = "",
    push_default_url: str = "/",
    push_default_badge: str = "/icon.svg",
    push_default_icon: str = "",
    push_rule_icons: Mapping[str, str] | None = None,
) -> Callable[[str], str]:
    """Mount shared UI chassis, content-hashed static files, ``/healthz``, ``/``, ``/manifest.json``, and ``/sw.js``.

    Returns the ``static_url(filename)`` helper (also stored on ``app.state.static_url``).
    """
    static_root = Path(static_dir).expanduser().resolve()
    if extra_sw_routes_file is not None:
        _resolve_extra_sw_routes_file(extra_sw_routes_file, app_static_dir=static_root)
    if enable_gzip:
        install_gzip_middleware(app)
    if csp_policy is not None:
        app.state.csp_policy = csp_policy
    mount_toolbox_ui(app, prefix=ui_prefix)
    static_url = mount_app_static(app, static_root, prefix=static_prefix)
    app.state.static_url = static_url

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return healthz_response(settings.app_key, settings.wake_origin)

    @app.get("/")
    def index_page() -> HTMLResponse:
        ui_hash = get_ui_version_hash()
        ui_base = f"{ui_prefix.rstrip('/')}/v/{ui_hash}"
        head_tags = toolbox_ui_head_tags(
            settings.app_key,
            include_advisor=include_advisor,
            prefix=ui_prefix,
        )
        imports_map: dict[str, str] = {
            "toolbox-ui": f"{ui_base}/ui.js",
            "toolbox-ui/": f"{ui_base}/",
        }
        if extra_imports:
            imports_map.update({str(k): str(v) for k, v in extra_imports.items()})
        import_map = json.dumps({"imports": imports_map}, separators=(",", ":")).replace("</", "<\\/")
        head_parts = [head_tags, f'  <script type="importmap">{import_map}</script>']
        if modulepreload_entry:
            preload_urls = collect_modulepreload_urls(
                static_root,
                modulepreload_entry,
                static_url,
                ui_prefix=ui_prefix,
                extra_imports=extra_imports,
            )
            preload_tags = toolbox_modulepreload_tags(preload_urls)
            if preload_tags:
                head_parts.append("\n".join(f"  {line}" for line in preload_tags.splitlines()))
        head_block = "\n".join(head_parts)

        rendered = (static_root / "index.html").read_text(encoding="utf-8")
        for marker in _HEAD_MARKERS:
            if marker in rendered:
                rendered = rendered.replace(marker, head_block)
                break
        rendered = rewrite_static_asset_attrs(
            rendered,
            static_dir=static_root,
            static_url=static_url,
            static_prefix=static_prefix,
        )
        if html_transform is not None:
            rendered = html_transform(rendered, static_url)
        effective_csp = csp_policy or getattr(app.state, "csp_policy", None)
        csp_name, csp_val = build_csp_header(effective_csp, html_doc=rendered)
        return HTMLResponse(
            content=rendered,
            headers={"Cache-Control": "no-store", csp_name: csp_val},
        )

    @app.get("/manifest.json")
    def manifest_file() -> Response:
        return manifest_response(static_root / "manifest.json", static_url=static_url)

    @app.get("/sw.js")
    def service_worker_file() -> Response:
        base_precache = list(extra_precache) if extra_precache is not None else ["/", "/manifest.json"]
        sw_kwargs: dict[str, Any] = {
            "app_static_dir": static_root,
            "extra_precache": base_precache,
            "extra_routes_js": extra_sw_routes_js,
            "extra_sw_routes_file": extra_sw_routes_file,
            "sw_cacheable_api_paths": sw_cacheable_api_paths,
            "sw_offline_header": sw_offline_header,
            "sw_extra_keep_caches": sw_extra_keep_caches,
            "prefix": ui_prefix,
            "static_prefix": static_prefix,
            "static_url": static_url,
            "auto_precache_static": auto_precache_static,
        }
        sw_params = inspect.signature(sw_response).parameters
        if "enable_push" in sw_params:
            sw_kwargs["enable_push"] = enable_push
        if "push_default_title" in sw_params:
            sw_kwargs["push_default_title"] = push_default_title or str(
                getattr(settings, "app_name", "") or ""
            )
        if "push_default_url" in sw_params:
            sw_kwargs["push_default_url"] = push_default_url
        if "push_default_badge" in sw_params:
            sw_kwargs["push_default_badge"] = push_default_badge
        if "push_default_icon" in sw_params and push_default_icon:
            sw_kwargs["push_default_icon"] = push_default_icon
        if "push_rule_icons" in sw_params and push_rule_icons:
            sw_kwargs["push_rule_icons"] = push_rule_icons
        return sw_response(settings.app_key, **sw_kwargs)

    return static_url


class _GoogleAuthPayload(BaseModel):
    credential: str


class _DevLoginPayload(BaseModel):
    email: str = ""


class _SampleEnterPayload(BaseModel):
    role: str = "member"
    scenario: str = ""


class _SampleSwitchPayload(BaseModel):
    role: str | None = None
    scenario: str | None = None


class _SampleResetPayload(BaseModel):
    scenario: str | None = None


def _render_sample_launch_error_html(detail: str, wake_origin: str = "") -> HTMLResponse:
    safe_msg = html_lib.escape(detail or "Unable to open sample workspace.")
    back_href = html_lib.escape(wake_origin or "/")
    back_label = "Return to Wake Hub" if wake_origin else "Return to app"
    doc = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<meta name='color-scheme' content='light dark'>"
        "<title>Sample Workspace</title>"
        "<style>body{font-family:system-ui,sans-serif;margin:0;min-height:100svh;display:grid;"
        "place-items:center;padding:1.5rem;background:Canvas;color:CanvasText}"
        "main{max-width:28rem;padding:1.5rem;border:1px solid color-mix(in oklab,CanvasText 16%,transparent);"
        "border-radius:12px}h1{margin:0 0 .5rem;font-size:1.15rem}p{margin:0 0 1rem;opacity:.85}"
        "a{color:LinkText;font-weight:600}</style></head><body><main>"
        f"<h1>Could not open sample workspace</h1><p>{safe_msg}</p>"
        f"<a href='{back_href}'>{back_label}</a></main></body></html>"
    )
    return HTMLResponse(
        content=doc,
        status_code=403,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def register_auth_routes(
    app: FastAPI,
    *,
    settings: Any,
    signer: TokenSigner,
    get_current_user: Callable[..., Any],
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
    capabilities: Mapping[str, Any] | Callable[..., Mapping[str, Any]] | None = None,
    extra_builder: Callable[..., Mapping[str, Any] | None] | None = None,
    suite_builder: Callable[..., Mapping[str, Any]] | None = None,
    on_login: Callable[..., Any] | None = None,
    also_auth_me: bool = False,
    include_dev_login: bool = True,
    root_dir: Path | str | None = None,
    public_config_extra: Mapping[str, Any] | Callable[..., Mapping[str, Any]] | None = None,
    public_config_aliases: Sequence[str] = (),
    dev_login_aliases: Sequence[str] = (),
    auth_error_status_code: int = 403,
    auth_rate_limit: tuple[int, float] | None = (20, 60.0),
    rate_limiter: SlidingWindowRateLimiter | None = None,
    suite_prefs_db: SuitePrefsDB | Path | str | None = None,
    sample_provider: SampleWorkspaceProvider | None = None,
    sample_launch_max_age: int = DEFAULT_SAMPLE_LAUNCH_TTL_SEC,
) -> None:
    """Register ``/api/public-config``, ``/api/auth/{google,dev,logout}``, and ``/api/bootstrap`` + ``/api/me``."""
    verifier = google_verifier or verify_google_id_token

    existing_limiter = getattr(app.state, "rate_limiter", None)
    limiter: SlidingWindowRateLimiter = (
        rate_limiter
        if rate_limiter is not None
        else (existing_limiter if isinstance(existing_limiter, SlidingWindowRateLimiter) else SlidingWindowRateLimiter())
    )
    app.state.rate_limiter = limiter
    app.state.sample_provider = sample_provider
    replay_cache = NonceReplayCache(ttl_sec=max(120.0, float(sample_launch_max_age) * 2.0))
    app.state.sample_launch_replay_cache = replay_cache

    def _effective_prefs_db() -> SuitePrefsDB | Path | str:
        if suite_prefs_db is not None:
            return suite_prefs_db
        state_db = getattr(app.state, "suite_prefs_db", None)
        if isinstance(state_db, SuitePrefsDB):
            return state_db
        return resolve_settings_suite_prefs_db(settings)

    def _sample_workspace_payload(user: Mapping[str, Any], _request: Request | None = None) -> dict[str, Any] | None:
        if sample_provider is None:
            return None
        scenarios = [s.to_dict() for s in sample_provider.normalized_scenarios()]
        if is_sample_user(user):
            return {
                "active": True,
                "can_enter": True,
                "actor_email": str(user.get("actor_email") or ""),
                "sample_email": str(user.get("email") or ""),
                "role": str(user.get("role") or "member"),
                "scenario": str(user.get("sample_scenario") or sample_provider.default_scenario_key),
                "default_scenario": sample_provider.default_scenario_key,
                "scenarios": scenarios,
            }
        email = str(user.get("email") or "").strip().lower()
        if is_sample_actor_authorized(settings, email):
            return {
                "active": False,
                "can_enter": True,
                "default_scenario": sample_provider.default_scenario_key,
                "scenarios": scenarios,
            }
        return None

    register_bootstrap_routes(
        app,
        app_key=settings.app_key,
        get_current_user=get_current_user,
        capabilities=capabilities,
        extra_builder=extra_builder,
        suite_builder=suite_builder
        or (lambda user: settings.suite_payload(user["email"], user["role"]))
        if hasattr(settings, "suite_payload")
        else None,
        sample_workspace_builder=_sample_workspace_payload if sample_provider is not None else None,
        also_auth_me=also_auth_me,
        allowlist_file=settings.allowlist_file,
        wake_origin=settings.wake_origin,
        base_domain=settings.base_domain,
        root_dir=root_dir,
        suite_prefs_db=suite_prefs_db
        if suite_prefs_db is not None
        else resolve_settings_suite_prefs_db(settings),
    )

    def _build_login_payload(user: dict[str, Any], request: Request) -> dict[str, Any]:
        resolved_caps = (
            dict(_invoke_cb(capabilities, user, request, request=request) or {})
            if callable(capabilities)
            else (dict(capabilities) if capabilities is not None else {})
        )
        resolved_extra = (
            dict(_invoke_cb(extra_builder, user, request, request=request) or {})
            if callable(extra_builder)
            else None
        )
        resolved_suite = _suite_for_user(settings, user, request, suite_builder)
        role = str(user["role"])
        user_extra = {k: v for k, v in user.items() if k not in {"email", "name", "role", "is_admin"}}
        return build_bootstrap_payload(
            settings.app_key,
            str(user["email"]),
            is_admin=(role == "admin"),
            user_name=str(user.get("name") or ""),
            user_role=role,
            user_extra=user_extra or None,
            suite=resolved_suite,
            allowlist_file=settings.allowlist_file,
            wake_origin=settings.wake_origin,
            base_domain=settings.base_domain,
            root_dir=root_dir,
            capabilities=resolved_caps,
            extra=resolved_extra,
            suite_prefs_db=_effective_prefs_db(),
            sample_workspace=_sample_workspace_payload(user, request),
        )

    def public_config(request: Request) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "app_key": settings.app_key,
            "app_name": settings.app_name,
            "tagline": settings.tagline,
            "google_oauth_client_id": settings.google_oauth_client_id,
            "dev_bypass_active": is_dev_bypass_allowed(
                settings.dev_bypass_email,
                settings.secure_cookies,
                request=request,
            ),
        }
        if public_config_extra is not None:
            extra_data = (
                _invoke_cb(public_config_extra, request, request=request)
                if callable(public_config_extra)
                else public_config_extra
            )
            if isinstance(extra_data, Mapping):
                payload.update(dict(extra_data))
        return payload

    pub_paths = ["/api/public-config"]
    for alias in _normalize_path_aliases(public_config_aliases):
        if alias not in pub_paths:
            pub_paths.append(alias)
    for pub_path in pub_paths:
        app.add_api_route(pub_path, public_config, methods=["GET"])

    def _check_google_rate_limit(request: Request) -> int | None:
        if auth_rate_limit is None:
            return None
        limit, window_sec = auth_rate_limit
        client_ip = extract_client_ip(request)
        allowed, retry_after = limiter.check_and_record(
            f"auth_google:{client_ip}",
            limit=int(limit),
            window_sec=float(window_sec),
        )
        return None if allowed else int(retry_after)

    def _complete_google_login(
        credential: str,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        profile = verifier(credential, settings.google_oauth_client_id)
        email = str(profile["email"]).strip().lower()
        role = _role_for_email(settings, email)
        if not role:
            raise HTTPException(status_code=403, detail="This Google account is not on the allowlist.")
        name = str(profile.get("name") or email.split("@")[0])
        user: dict[str, Any] = {
            "email": email,
            "name": name,
            "picture": str(profile.get("picture") or ""),
            "role": role,
        }
        if on_login is not None:
            updated = _invoke_cb(on_login, user, request, request=request)
            if isinstance(updated, Mapping):
                user = dict(updated)
        uid = str(user.get("uid") or user.get("id") or email)
        session_name = str(user.get("name") or name)
        token = signer.sign_session(uid, email, role, name=session_name)
        signer.set_session_cookie(response, token, secure=settings.secure_cookies)
        touch_activity(settings.activity_file, data_dir=settings.data_dir)
        return user

    @app.post("/api/auth/google")
    def auth_google(body: _GoogleAuthPayload, request: Request, response: Response) -> dict[str, Any]:
        retry_after = _check_google_rate_limit(request)
        if retry_after is not None:
            raise HTTPException(
                status_code=429,
                detail="Too many sign-in attempts. Please try again shortly.",
                headers={"Retry-After": str(retry_after)},
            )
        try:
            user = _complete_google_login(body.credential, request, response)
        except AuthError as exc:
            raise HTTPException(status_code=int(auth_error_status_code), detail=str(exc)) from exc
        return _build_login_payload(user, request)

    @app.post(GOOGLE_REDIRECT_AUTH_PATH)
    async def auth_google_redirect(request: Request) -> Response:
        retry_after = _check_google_rate_limit(request)
        if retry_after is not None:
            return render_auth_redirect_error_html(
                "Too many sign-in attempts. Please try again shortly.",
                status_code=429,
                retry_after=retry_after,
            )
        configured_origins = [
            str(getattr(settings, attr, "") or "").strip()
            for attr in ("origin", "app_origin", "health_origin", "public_origin")
            if str(getattr(settings, attr, "") or "").strip()
        ]
        try:
            credential = await parse_google_redirect_credential(
                request,
                allowed_origins=configured_origins,
            )
        except AuthError as exc:
            return render_auth_redirect_error_html(str(exc), status_code=403)

        redirect_resp = RedirectResponse(
            url="/",
            status_code=303,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
        try:
            _complete_google_login(credential, request, redirect_resp)
        except AuthError as exc:
            return render_auth_redirect_error_html(str(exc), status_code=int(auth_error_status_code))
        except HTTPException as exc:
            return render_auth_redirect_error_html(
                str(exc.detail or "Sign-in failed."),
                status_code=int(exc.status_code),
            )
        redirect_resp.delete_cookie("g_csrf_token", path="/")
        return redirect_resp

    if include_dev_login:

        def auth_dev(
            request: Request,
            response: Response,
            body: _DevLoginPayload | None = _OPTIONAL_BODY,
        ) -> dict[str, Any]:
            if not is_dev_bypass_allowed(
                settings.dev_bypass_email,
                settings.secure_cookies,
                request=request,
            ):
                raise HTTPException(status_code=403, detail="Local dev bypass is disabled.")
            raw_email = (body.email if body is not None else "") or settings.dev_bypass_email
            email = str(raw_email).strip().lower()
            role = _role_for_email(settings, email) or "admin"
            name = email.split("@")[0]
            user: dict[str, Any] = {"email": email, "name": name, "role": role}
            if on_login is not None:
                updated = _invoke_cb(on_login, user, request, request=request)
                if isinstance(updated, Mapping):
                    user = dict(updated)
            uid = str(user.get("uid") or user.get("id") or email)
            session_name = str(user.get("name") or name)
            token = signer.sign_session(uid, email, role, name=session_name)
            signer.set_session_cookie(response, token, secure=settings.secure_cookies)
            touch_activity(settings.activity_file, data_dir=settings.data_dir)
            return _build_login_payload(user, request)

        dev_paths = ["/api/auth/dev"]
        for alias in _normalize_path_aliases(dev_login_aliases):
            if alias not in dev_paths:
                dev_paths.append(alias)
        for dev_path in dev_paths:
            app.add_api_route(dev_path, auth_dev, methods=["POST"])

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        signer.clear_session_cookie(response, secure=settings.secure_cookies)
        return {"ok": True}

    if sample_provider is not None:
        sample_user_dep = Depends(get_current_user)

        def _provision_sample_user(
            *,
            actor_email: str,
            actor_name: str,
            role: str,
            scenario: str,
            request: Request,
        ) -> dict[str, Any]:
            sample_email = make_sample_email(actor_email)
            display_name = f"{(actor_name or actor_email.split('@')[0]).strip()} (Sample)"
            sample_user: dict[str, Any] = {
                "email": sample_email,
                "name": display_name,
                "picture": "",
                "role": role,
            }
            if on_login is not None:
                updated = _invoke_cb(on_login, sample_user, request, request=request)
                if isinstance(updated, Mapping):
                    sample_user = dict(updated)
            sample_user["role"] = role
            sample_user["is_admin"] = role == "admin"
            sample_user["is_sample_workspace"] = True
            sample_user["actor_email"] = actor_email
            sample_user["actor_name"] = (actor_name or actor_email.split("@")[0]).strip()
            sample_user["sample_scenario"] = scenario
            return sample_user

        def _sign_sample_cookie(response: Response, sample_user: Mapping[str, Any]) -> None:
            uid = str(sample_user.get("uid") or sample_user.get("id") or sample_user["email"])
            token = signer.sign_session(
                uid,
                str(sample_user["email"]),
                str(sample_user["role"]),
                name=str(sample_user.get("name") or ""),
                sample=True,
                actor_email=str(sample_user["actor_email"]),
                actor_name=str(sample_user.get("actor_name") or ""),
                sample_scenario=str(sample_user.get("sample_scenario") or ""),
            )
            signer.set_session_cookie(response, token, secure=settings.secure_cookies)

        def _apply_sample_seed(
            sample_user: dict[str, Any],
            scenario_key: str,
            request: Request,
            *,
            force_reset: bool,
        ) -> dict[str, Any]:
            already_has_data = False
            if not force_reset and callable(sample_provider.has_data):
                already_has_data = bool(_invoke_cb(sample_provider.has_data, sample_user, request, request=request))
            if already_has_data and not force_reset:
                return {}
            _invoke_cb(sample_provider.reset, sample_user, request, request=request)
            if scenario_key == "empty":
                return {}
            res = _invoke_cb(sample_provider.seed, sample_user, scenario_key, request, request=request)
            return dict(res) if isinstance(res, Mapping) else {}

        @app.get("/api/auth/sample-launch")
        def auth_sample_launch(
            request: Request,
            ticket: str = Query(default=""),
        ) -> Response:
            accept = (request.headers.get("accept") or "").lower()
            wants_html = "text/html" in accept and "application/json" not in accept

            def _launch_error(status: int, detail: str, headers: dict[str, str] | None = None) -> Response:
                if wants_html:
                    resp = _render_sample_launch_error_html(detail, getattr(settings, "wake_origin", ""))
                    resp.status_code = status
                    if headers:
                        for k, v in headers.items():
                            resp.headers[k] = v
                    return resp
                raise HTTPException(status_code=status, detail=detail, headers=headers)

            if auth_rate_limit is not None:
                limit, window_sec = auth_rate_limit
                client_ip = extract_client_ip(request)
                allowed, retry_after = limiter.check_and_record(
                    f"sample_launch:{client_ip}",
                    limit=int(limit),
                    window_sec=float(window_sec),
                )
                if not allowed:
                    return _launch_error(
                        429,
                        "Too many sample launch attempts. Please try again shortly.",
                        headers={"Retry-After": str(retry_after)},
                    )

            launch_key = load_sample_launch_key(settings)
            try:
                verified = verify_sample_launch_ticket(
                    launch_key,
                    ticket,
                    expected_app_key=settings.app_key,
                    replay_cache=replay_cache,
                    max_age_sec=sample_launch_max_age,
                )
            except SampleLaunchError as exc:
                return _launch_error(403, str(exc))

            actor_email = verified["actor"]
            if not is_sample_actor_authorized(settings, actor_email):
                return _launch_error(403, "This account is not authorized to launch a sample workspace.")

            explicit_scenario = verified["scenario"]
            try:
                sc = sample_provider.resolve_scenario(explicit_scenario or None)
            except ValueError:
                sc = sample_provider.resolve_scenario(None)
                explicit_scenario = ""

            sample_user = _provision_sample_user(
                actor_email=actor_email,
                actor_name=verified["actor_name"],
                role=verified["role"],
                scenario=sc.key,
                request=request,
            )
            _apply_sample_seed(
                sample_user,
                sc.key,
                request,
                force_reset=bool(explicit_scenario),
            )
            touch_activity(settings.activity_file, data_dir=settings.data_dir)
            redirect = RedirectResponse(
                url="/",
                status_code=303,
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )
            _sign_sample_cookie(redirect, sample_user)
            return redirect

        @app.get("/api/sample-workspace/state")
        def sample_workspace_state(
            request: Request,
            user: dict[str, Any] = sample_user_dep,
        ) -> dict[str, Any]:
            return _sample_workspace_payload(user, request) or {
                "active": False,
                "can_enter": False,
                "scenarios": [],
            }

        @app.post("/api/sample-workspace/enter")
        def sample_workspace_enter(
            request: Request,
            response: Response,
            body: _SampleEnterPayload | None = _OPTIONAL_BODY,
            user: dict[str, Any] = sample_user_dep,
        ) -> dict[str, Any]:
            actor_email = (
                str(user.get("actor_email") or "").strip().lower()
                if is_sample_user(user)
                else str(user.get("email") or "").strip().lower()
            )
            actor_name = (
                str(user.get("actor_name") or "").strip()
                if is_sample_user(user)
                else str(user.get("name") or "").strip()
            ) or actor_email.split("@")[0]
            if not is_sample_actor_authorized(settings, actor_email):
                raise HTTPException(status_code=403, detail="Admin access is required for Sample Workspace.")

            raw_role = (body.role if body is not None else "member").strip().lower() or "member"
            if raw_role not in VALID_SAMPLE_ROLES:
                raise HTTPException(status_code=400, detail="Role must be 'member' or 'admin'.")
            explicit_scenario = (body.scenario if body is not None else "").strip().lower()
            try:
                sc = sample_provider.resolve_scenario(explicit_scenario or None)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            sample_user = _provision_sample_user(
                actor_email=actor_email,
                actor_name=actor_name,
                role=raw_role,
                scenario=sc.key,
                request=request,
            )
            _apply_sample_seed(
                sample_user,
                sc.key,
                request,
                force_reset=bool(explicit_scenario),
            )
            _sign_sample_cookie(response, sample_user)
            touch_activity(settings.activity_file, data_dir=settings.data_dir)
            return _build_login_payload(sample_user, request)

        @app.post("/api/sample-workspace/switch")
        def sample_workspace_switch(
            request: Request,
            response: Response,
            body: _SampleSwitchPayload,
            user: dict[str, Any] = sample_user_dep,
        ) -> dict[str, Any]:
            if not is_sample_user(user):
                raise HTTPException(status_code=403, detail="Not currently in a Sample Workspace.")
            actor_email = str(user.get("actor_email") or "").strip().lower()
            actor_name = str(user.get("actor_name") or actor_email.split("@")[0]).strip()
            if not is_sample_actor_authorized(settings, actor_email):
                raise HTTPException(status_code=403, detail="Sample workspace authorization revoked.")

            next_role = str(user.get("role") or "member").strip().lower()
            if body.role is not None:
                cand_role = body.role.strip().lower()
                if cand_role not in VALID_SAMPLE_ROLES:
                    raise HTTPException(status_code=400, detail="Role must be 'member' or 'admin'.")
                next_role = cand_role

            cur_scenario = str(user.get("sample_scenario") or sample_provider.default_scenario_key).strip().lower()
            scenario_changed = False
            next_scenario = cur_scenario
            if body.scenario is not None and body.scenario.strip():
                try:
                    sc = sample_provider.resolve_scenario(body.scenario)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                next_scenario = sc.key
                scenario_changed = next_scenario != cur_scenario

            sample_user = _provision_sample_user(
                actor_email=actor_email,
                actor_name=actor_name,
                role=next_role,
                scenario=next_scenario,
                request=request,
            )
            if scenario_changed:
                _apply_sample_seed(sample_user, next_scenario, request, force_reset=True)
            _sign_sample_cookie(response, sample_user)
            touch_activity(settings.activity_file, data_dir=settings.data_dir)
            return _build_login_payload(sample_user, request)

        @app.post("/api/sample-workspace/reset")
        def sample_workspace_reset(
            request: Request,
            response: Response,
            body: _SampleResetPayload | None = _OPTIONAL_BODY,
            user: dict[str, Any] = sample_user_dep,
        ) -> dict[str, Any]:
            if not is_sample_user(user):
                raise HTTPException(status_code=403, detail="Not currently in a Sample Workspace.")
            actor_email = str(user.get("actor_email") or "").strip().lower()
            actor_name = str(user.get("actor_name") or actor_email.split("@")[0]).strip()
            raw_scenario = (
                body.scenario.strip().lower()
                if body is not None and body.scenario is not None and body.scenario.strip()
                else str(user.get("sample_scenario") or sample_provider.default_scenario_key)
            )
            try:
                sc = sample_provider.resolve_scenario(raw_scenario)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            sample_user = _provision_sample_user(
                actor_email=actor_email,
                actor_name=actor_name,
                role=str(user.get("role") or "member"),
                scenario=sc.key,
                request=request,
            )
            counts = _apply_sample_seed(sample_user, sc.key, request, force_reset=True)
            _sign_sample_cookie(response, sample_user)
            touch_activity(settings.activity_file, data_dir=settings.data_dir)
            return {"ok": True, "scenario": sc.key, "counts": counts}

        @app.post("/api/sample-workspace/exit")
        def sample_workspace_exit(
            request: Request,
            response: Response,
            user: dict[str, Any] = sample_user_dep,
        ) -> dict[str, Any]:
            if not is_sample_user(user):
                raise HTTPException(status_code=403, detail="Not currently in a Sample Workspace.")
            actor_email = str(user.get("actor_email") or "").strip().lower()
            actor_name = str(user.get("actor_name") or actor_email.split("@")[0]).strip()
            real_role = _role_for_email(settings, actor_email)
            if real_role:
                real_user: dict[str, Any] = {
                    "email": actor_email,
                    "name": actor_name,
                    "picture": "",
                    "role": real_role,
                }
                if on_login is not None:
                    updated = _invoke_cb(on_login, real_user, request, request=request)
                    if isinstance(updated, Mapping):
                        real_user = dict(updated)
                uid = str(real_user.get("uid") or real_user.get("id") or actor_email)
                session_name = str(real_user.get("name") or actor_name)
                token = signer.sign_session(uid, actor_email, real_role, name=session_name)
                signer.set_session_cookie(response, token, secure=settings.secure_cookies)
                return {"ok": True, "restored": True, "redirect": "/"}

            signer.clear_session_cookie(response, secure=settings.secure_cookies)
            wake_url = str(getattr(settings, "wake_origin", "") or "").strip().rstrip("/")
            return {"ok": True, "restored": False, "redirect": wake_url or "/"}


@dataclass
class TurnPrepResult:
    """Optional structured return value for ``register_advisor_routes(..., prepare_turn=...)``."""

    prompt: str = ""
    workspace_dir: Path | str | None = None
    model: str = ""
    effort: str = ""
    active_tab: str = ""
    bridges_status: Mapping[str, Any] | None = None
    extra_done_data: dict[str, Any] = field(default_factory=dict)
    fallback_prompt: str | Callable[[], str] | None = None


class _ThreadCreatePayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    title: str = ""


class _AdvisorCancelPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    thread_id: str = ""


class _AdvisorStreamPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    message: str = Field(min_length=1, max_length=32000)
    thread_id: str = ""
    model: str = ""
    effort: str = ""
    active_tab: str = ""
    today: str = ""


class _ApplyProposalPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    proposal: dict[str, Any] | None = None
    proposal_id: str = ""
    id: str = ""
    action: str = ""
    proposal_type: str = ""
    action_type: str = ""
    title: str = ""
    summary: str = ""
    payload: dict[str, Any] | None = None


class _BatchApplyProposalsPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    proposal_ids: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)


class _DismissProposalsPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


class _UndoProposalPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    proposal: dict[str, Any] | None = None
    proposal_id: str = ""


def _call_store_with_extra(
    fn: Callable[..., Any],
    owner_key: str,
    *,
    base_kwargs: Mapping[str, Any],
    extra: Mapping[str, Any] | None,
    extra_param_name: str = "extra",
) -> Any:
    """Call a store helper passing ``extra`` either as a single dict or matching keyword args."""
    kwargs = dict(base_kwargs)
    if extra:
        sig = inspect.signature(fn)
        params = sig.parameters
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if extra_param_name in params:
            kwargs[extra_param_name] = dict(extra)
        else:
            for k, v in extra.items():
                if k in params or has_var_kw:
                    kwargs[k] = v
    return fn(owner_key, **kwargs)


def register_advisor_routes(
    app: FastAPI,
    *,
    settings: Any,
    get_current_user: Callable[..., Any],
    runner: Any,
    proposal_registry: ProposalRegistry,
    store: Any = None,
    system_prompt_builder: Callable[..., str] | None = None,
    proposal_context_builder: Callable[..., Any] | None = None,
    prepare_turn: Callable[..., Any] | None = None,
    enrich_proposals: Callable[..., Any] | None = None,
    default_thread_title: str = "AI Advisor",
    get_monthly_usage: Callable[..., Mapping[str, Any]] | None = None,
    record_usage: Callable[..., Any] | None = None,
    max_proposal_cache: int = 256,
    prefix: str = "/api/advisor",
    legacy_prefixes: Sequence[str] = (),
    owner_key_fn: Callable[[dict[str, Any]], str] | None = None,
    scope_id_builder: Callable[..., str] | None = None,
    thread_list_filter: Callable[..., Mapping[str, Any] | None] | None = None,
    check_budget: Callable[..., None] | None = None,
    on_turn_done: Callable[..., Any] | None = None,
    proposal_filter: Callable[[dict[str, Any]], bool] | None = None,
    filter_unregistered_proposals: bool = False,
    proposal_error_status: Callable[[ProposalError, Any], int] | None = None,
    async_apply: bool = False,
    include_thread_chat_aliases: bool = True,
    auto_title_threads: bool = True,
    suite_prefs_db: SuitePrefsDB | None = None,
) -> APIRouter:
    """Register standard AI Advisor streaming, cancel, thread, and proposal apply/batch/dismiss/undo routes."""
    core_router = APIRouter()
    user_dep = Depends(get_current_user)
    proposal_cache: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
    cache_lock = threading.Lock()

    has_threads = (
        store is not None
        and hasattr(store, "list_threads")
        and hasattr(store, "list_messages")
        and (hasattr(store, "get_or_create_thread") or hasattr(store, "create_thread"))
    )
    has_store_proposals = (
        store is not None
        and hasattr(store, "find_advisor_proposal")
        and hasattr(store, "replace_advisor_proposal")
    )

    def _owner_key(user: dict[str, Any]) -> str:
        if owner_key_fn is not None:
            return str(owner_key_fn(user))
        owner_col = getattr(store, "owner_column", None)
        if owner_col is None:
            store_cfg = getattr(store, "advisor_store_config", None) or getattr(
                store, "_advisor_store_config", None
            )
            if store_cfg is not None:
                owner_col = getattr(store_cfg, "owner_col", None)
        if owner_col == "user_id":
            return str(user.get("id") or user.get("uid") or user["email"])
        return str(user["email"])

    def _resolve_auth_mode(user: dict[str, Any]) -> str:
        role = str(user.get("role") or "member")
        if hasattr(runner, "auth_mode_for_role") and callable(runner.auth_mode_for_role):
            return str(runner.auth_mode_for_role(role))
        admin_auth = str(getattr(settings, "admin_auth_mode", "antigravity") or "antigravity")
        return "subscription" if (role == "admin" and admin_auth != "api_key") else "api_key"

    def _build_scope_id(user: dict[str, Any], thread_id: str, owner_key: str, request: Request) -> str:
        if scope_id_builder is not None:
            return str(_invoke_cb(scope_id_builder, user, thread_id, request, request=request))
        if thread_id:
            return thread_id
        return f"{owner_key}:advisor"

    def _cache_proposal(owner_key: str, proposal: Mapping[str, Any]) -> None:
        pid = str(proposal.get("id") or "").strip()
        if not pid:
            return
        key = (owner_key, pid)
        with cache_lock:
            proposal_cache[key] = dict(proposal)
            proposal_cache.move_to_end(key)
            while len(proposal_cache) > max_proposal_cache:
                proposal_cache.popitem(last=False)

    def _persist_proposal(owner_key: str, proposal: Mapping[str, Any]) -> None:
        pid = str(proposal.get("id") or "").strip()
        if not pid or not has_store_proposals:
            return
        store.replace_advisor_proposal(owner_key, pid, dict(proposal))

    def _remember_proposal(owner_key: str, proposal: Mapping[str, Any]) -> None:
        _persist_proposal(owner_key, proposal)
        _cache_proposal(owner_key, proposal)

    def _load_proposal(owner_key: str, proposal_id: str) -> dict[str, Any] | None:
        pid = (proposal_id or "").strip()
        if not pid:
            return None
        if has_store_proposals:
            found = store.find_advisor_proposal(owner_key, pid)
            if found is not None:
                raw_found = found[1] if isinstance(found, tuple) else found
                if isinstance(raw_found, Mapping):
                    return dict(raw_found)
        key = (owner_key, pid)
        with cache_lock:
            cached = proposal_cache.get(key)
            if cached is not None:
                proposal_cache.move_to_end(key)
                return dict(cached)
        return None

    def _get_existing_thread(owner_key: str, thread_id: str) -> dict[str, Any] | None:
        if not has_threads or not thread_id:
            return None
        if hasattr(store, "get_thread"):
            found = store.get_thread(owner_key, thread_id)
            return dict(found) if isinstance(found, Mapping) else None
        for item in store.list_threads(owner_key):
            if isinstance(item, Mapping) and str(item.get("id") or "") == thread_id:
                return dict(item)
        return None

    def _get_or_create_thread(owner_key: str, thread_id: str | None) -> dict[str, Any]:
        if hasattr(store, "get_or_create_thread"):
            return dict(store.get_or_create_thread(owner_key, thread_id))
        if thread_id:
            existing = _get_existing_thread(owner_key, thread_id)
            if existing is not None:
                return existing
        return dict(store.create_thread(owner_key, title=default_thread_title))

    def _filter_proposals(raw_items: Sequence[Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, Mapping):
                continue
            prop = dict(item)
            if proposal_filter is not None:
                if not proposal_filter(prop):
                    continue
            elif filter_unregistered_proposals:
                action_name = str(prop.get("action") or "").strip()
                if not proposal_registry.has(action_name):
                    continue
            out.append(prop)
        return out

    def _proposal_ctx(user: dict[str, Any], request: Request, body: Any = None) -> Any:
        if proposal_context_builder is not None:
            return _invoke_cb(
                proposal_context_builder,
                user,
                request,
                body,
                request=request,
                body=body,
            )
        return {
            "user_email": user["email"],
            "user_role": user.get("role", "member"),
            "owner_key": _owner_key(user),
        }

    def _raise_proposal_error(exc: ProposalError, ctx: Any) -> NoReturn:
        if proposal_error_status is not None:
            status = int(_invoke_cb(proposal_error_status, exc, ctx))
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        cause = exc.__cause__
        if isinstance(cause, HTTPException):
            raise cause from exc
        if isinstance(cause, ProposalError):
            raise HTTPException(status_code=cause.status_code, detail=str(cause)) from exc
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    def _run_in_tx(fn: Callable[[], Any]) -> Any:
        if store is not None and hasattr(store, "transaction") and callable(store.transaction):
            with store.transaction():
                return fn()
        return fn()

    def _workspace_dir_for(owner_key: str) -> Path:
        if hasattr(settings, "user_workspace_dir"):
            return Path(settings.user_workspace_dir(owner_key))
        ws_slug = hashlib.sha256(owner_key.encode("utf-8")).hexdigest()[:16]
        ws_dir = Path(settings.data_dir) / "advisor-workspaces" / ws_slug
        ws_dir.mkdir(parents=True, exist_ok=True)
        return ws_dir

    def _auto_title_thread(owner_key: str, thread: dict[str, Any], msg_text: str) -> dict[str, Any]:
        if not auto_title_threads:
            return thread
        cur_title = str(thread.get("title") or "").strip()
        if cur_title not in {"", default_thread_title}:
            return thread
        first_line = next((ln.strip() for ln in msg_text.splitlines() if ln.strip()), "")
        auto_title = first_line[:64].strip()
        if not auto_title or auto_title == cur_title:
            return thread
        tid = str(thread["id"])
        if hasattr(store, "update_thread"):
            updated = store.update_thread(owner_key, tid, title=auto_title)
            if isinstance(updated, Mapping):
                return dict(updated)
            return {**thread, "title": auto_title}
        if hasattr(store, "update_thread_title"):
            store.update_thread_title(owner_key, tid, auto_title)
            return {**thread, "title": auto_title}
        return thread

    async def _stream_advisor_impl(
        body: _AdvisorStreamPayload,
        request: Request,
        user: dict[str, Any],
        *,
        require_existing_thread: bool = False,
    ) -> StreamingResponse:
        owner_key = _owner_key(user)
        if check_budget is not None:
            auth_mode = _resolve_auth_mode(user)
            await _call_offloaded(check_budget, user, auth_mode, request, request=request)
        elif get_monthly_usage is not None:
            await asyncio.to_thread(
                check_usage_budget,
                settings,
                user,
                lambda who: _invoke_cb(get_monthly_usage, who, request, request=request),
            )

        msg_text = body.message.strip()
        if not msg_text:
            raise HTTPException(status_code=400, detail="Message is required.")

        thread: dict[str, Any] | None = None
        prior_msgs: list[dict[str, Any]] = []
        user_msg: dict[str, Any] | None = None
        if has_threads:
            req_tid = body.thread_id.strip()
            if require_existing_thread:
                thread = await asyncio.to_thread(_get_existing_thread, owner_key, req_tid)
                if thread is None:
                    raise HTTPException(status_code=404, detail="Thread not found.")
            else:
                thread = await asyncio.to_thread(_get_or_create_thread, owner_key, req_tid or None)
            thread_id = str(thread["id"])
            prior_msgs = list(await asyncio.to_thread(store.list_messages, owner_key, thread_id))
            if not prior_msgs:
                thread = await asyncio.to_thread(_auto_title_thread, owner_key, thread, msg_text)
            user_msg = await asyncio.to_thread(
                store.append_message,
                owner_key,
                thread_id,
                role="user",
                content=msg_text,
            )
            if not prior_msgs:
                refreshed_first = await asyncio.to_thread(_get_existing_thread, owner_key, thread_id)
                if refreshed_first is not None:
                    thread = refreshed_first
        else:
            thread_id = body.thread_id.strip()

        scope_id = _build_scope_id(user, thread_id, owner_key, request)
        workspace_dir = await asyncio.to_thread(_workspace_dir_for, owner_key)
        prompt_text = msg_text
        if system_prompt_builder is not None:
            sys_prompt = str(
                await _call_offloaded(system_prompt_builder, user, body, request, request=request) or ""
            ).strip()
            if sys_prompt:
                prompt_text = f"{sys_prompt}\n\nUser: {msg_text}"

        prep_model = ""
        prep_effort = ""
        prep_active_tab = ""
        prep_bridges_status: Mapping[str, Any] | None = None
        prep_extra_done_data: dict[str, Any] = {}
        prep_fallback_prompt: str | Callable[[], str] | None = None

        if prepare_turn is not None:
            prep = await _call_offloaded(
                prepare_turn,
                user,
                body,
                workspace_dir,
                thread,
                request,
                request=request,
            )
            if isinstance(prep, TurnPrepResult):
                if prep.prompt.strip():
                    prompt_text = prep.prompt
                if prep.workspace_dir is not None:
                    workspace_dir = Path(prep.workspace_dir)
                prep_model = prep.model.strip()
                prep_effort = prep.effort.strip()
                prep_active_tab = prep.active_tab.strip()
                prep_bridges_status = prep.bridges_status
                if prep.extra_done_data:
                    prep_extra_done_data = dict(prep.extra_done_data)
                prep_fallback_prompt = prep.fallback_prompt
            elif isinstance(prep, str) and prep.strip():
                prompt_text = prep

        role = str(user.get("role") or "member")
        user_email = str(user.get("email") or "").strip().lower()

        def _load_user_suite_prefs() -> dict[str, Any]:
            if not user_email:
                return default_suite_prefs()
            db_inst = suite_prefs_db or getattr(app.state, "suite_prefs_db", None)
            if isinstance(db_inst, SuitePrefsDB):
                return db_inst.get_prefs(user_email)
            prefs_path = resolve_settings_suite_prefs_db(settings)
            if prefs_path.is_file():
                return SuitePrefsDB(prefs_path).get_prefs(user_email)
            return default_suite_prefs()

        user_suite_prefs = await asyncio.to_thread(_load_user_suite_prefs)
        suite_ai_tier = str(user_suite_prefs.get("ai_tier") or "auto").strip().lower()
        user_suite_notes = str(user_suite_prefs.get("suite_ai_notes") or "").strip()

        req_model = body.model.strip()
        if prep_model:
            model = prep_model
        elif req_model and req_model != "auto":
            model = req_model
        elif hasattr(settings, "resolve_auto_model"):
            resolve_fn = settings.resolve_auto_model
            resolve_params = inspect.signature(resolve_fn).parameters
            has_tier = "tier" in resolve_params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in resolve_params.values()
            )
            if has_tier:
                model = str(await asyncio.to_thread(resolve_fn, role, "chat", tier=suite_ai_tier))
            else:
                model = str(await asyncio.to_thread(resolve_fn, role, "chat"))
        else:
            model = "gemini-helium-medium"

        effort = (
            prep_effort
            or body.effort.strip()
            or (
                getattr(settings, "admin_default_effort", "high")
                if role == "admin"
                else getattr(settings, "member_default_effort", "high")
            )
        )
        effective_active_tab = prep_active_tab or body.active_tab.strip()

        def _build_recovery_prompt() -> str:
            transcript = format_recovery_transcript(prior_msgs[-12:])
            return f"{transcript}\n\n{prompt_text}" if transcript else prompt_text

        async def _event_stream() -> AsyncIterator[str]:
            if thread is not None:
                yield format_sse_event({"type": "meta", "thread": thread, "user_message": user_msg})
            try:
                stream_kwargs: dict[str, Any] = {
                    "prompt": prompt_text,
                    "scope_id": scope_id,
                    "user_id": owner_key,
                    "user_role": role,
                    "workspace_dir": workspace_dir,
                    "model": model,
                }
                if effort:
                    stream_kwargs["effort"] = effort
                if thread is not None and thread.get("conversation_id"):
                    stream_kwargs["conversation_id"] = str(thread["conversation_id"])
                if effective_active_tab:
                    stream_kwargs["active_tab"] = effective_active_tab
                if prep_bridges_status is not None:
                    stream_kwargs["bridges_status"] = prep_bridges_status
                if prep_fallback_prompt is not None and isinstance(runner, ToolboxAgentRunner):
                    stream_kwargs["fallback_prompt"] = prep_fallback_prompt
                elif has_threads and isinstance(runner, ToolboxAgentRunner):
                    stream_kwargs["fallback_prompt"] = _build_recovery_prompt
                if user_suite_notes:
                    if isinstance(runner, ToolboxAgentRunner):
                        stream_kwargs["user_suite_notes"] = user_suite_notes
                    else:
                        try:
                            st_params = inspect.signature(runner.stream_turn).parameters
                            if "user_suite_notes" in st_params or any(
                                p.kind == inspect.Parameter.VAR_KEYWORD
                                for p in st_params.values()
                            ):
                                stream_kwargs["user_suite_notes"] = user_suite_notes
                        except (TypeError, ValueError):
                            pass

                with suppress_feedback_scope(is_sample_user(user)):
                    async for ev in runner.stream_turn(**stream_kwargs):
                        ev_type = ev.get("type")
                        if ev_type == "proposals":
                            filtered_items = _filter_proposals(ev.get("items") or [])
                            for prop in filtered_items:
                                await asyncio.to_thread(_remember_proposal, owner_key, prop)
                            yield format_sse_event({**ev, "items": filtered_items})
                        elif ev_type == "done":
                            if has_threads and ev.get("conversation_id"):
                                conv_id = str(ev["conversation_id"])
                                if hasattr(store, "update_thread_conversation_id"):
                                    await asyncio.to_thread(
                                        store.update_thread_conversation_id,
                                        owner_key,
                                        thread_id,
                                        conv_id,
                                    )
                                elif hasattr(store, "update_thread"):
                                    await asyncio.to_thread(
                                        store.update_thread,
                                        owner_key,
                                        thread_id,
                                        conversation_id=conv_id,
                                    )

                            raw_props = _filter_proposals(ev.get("proposals") or [])
                            if raw_props and enrich_proposals is not None:
                                enriched = await _call_offloaded(
                                    enrich_proposals,
                                    raw_props,
                                    user,
                                    request,
                                    request=request,
                                )
                                final_props = list(enriched) if enriched is not None else raw_props
                            else:
                                final_props = raw_props

                            clean_text = str(ev.get("clean_text") or ev.get("text") or "")
                            steps = list(ev.get("steps") or [])
                            used_model = str(ev.get("model") or model)
                            usage = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}

                            saved_msg = None
                            persisted_props = final_props
                            if has_threads:
                                saved_msg = await asyncio.to_thread(
                                    store.append_message,
                                    owner_key,
                                    thread_id,
                                    role="assistant",
                                    content=clean_text,
                                    proposals=final_props,
                                    tool_trace=steps,
                                    model=used_model,
                                    usage=usage,
                                )
                                if isinstance(saved_msg, Mapping) and isinstance(saved_msg.get("proposals"), list):
                                    persisted_props = list(saved_msg["proposals"])
                                for prop in persisted_props:
                                    if isinstance(prop, Mapping):
                                        _cache_proposal(owner_key, prop)
                            else:
                                for prop in final_props:
                                    if isinstance(prop, Mapping):
                                        await asyncio.to_thread(_remember_proposal, owner_key, prop)

                            if usage and record_usage is not None:
                                ev_auth_mode = str(ev.get("auth_mode") or _resolve_auth_mode(user))
                                await _call_offloaded(
                                    record_usage,
                                    user,
                                    used_model,
                                    usage,
                                    request,
                                    request=request,
                                    auth_mode=ev_auth_mode,
                                    body=body,
                                )

                            done_ev: dict[str, Any] = {
                                **ev,
                                "clean_text": clean_text,
                                "proposals": persisted_props,
                            }
                            if has_threads:
                                refreshed = await asyncio.to_thread(_get_existing_thread, owner_key, thread_id)
                                done_ev["thread"] = refreshed if refreshed is not None else thread
                                done_ev["message"] = saved_msg
                            if prep_extra_done_data:
                                done_ev.update(prep_extra_done_data)
                            if on_turn_done is not None:
                                extra_done = await _call_offloaded(
                                    on_turn_done,
                                    user,
                                    body,
                                    done_ev,
                                    done_ev.get("thread"),
                                    workspace_dir,
                                    request,
                                    request=request,
                                )
                                if isinstance(extra_done, Mapping):
                                    done_ev.update(dict(extra_done))
                            yield format_sse_event(done_ev)
                        else:
                            yield format_sse_event(ev)
            except Exception as exc:  # noqa: BLE001
                yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})

        return StreamingResponse(
            _event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _collect_thread_proposals(owner_key: str, thread_id: str, msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if hasattr(store, "list_proposals"):
            props = [dict(p) for p in store.list_proposals(owner_key, thread_id) if isinstance(p, Mapping)]
        else:
            props = [
                dict(prop)
                for msg in msgs
                for prop in (msg.get("proposals") or [])
                if isinstance(prop, Mapping)
            ]
        for msg in msgs:
            for prop in msg.get("proposals") or []:
                if isinstance(prop, Mapping):
                    _cache_proposal(owner_key, prop)
        for prop in props:
            _cache_proposal(owner_key, prop)
        return props

    if has_threads:

        @core_router.get("/threads")
        def list_threads(request: Request, user: dict[str, Any] = user_dep) -> dict[str, Any]:
            owner_key = _owner_key(user)
            filters: dict[str, Any] | None = None
            if thread_list_filter is not None:
                raw_filters = _invoke_cb(thread_list_filter, user, request, request=request)
                if isinstance(raw_filters, Mapping):
                    filters = dict(raw_filters)
            threads = _call_store_with_extra(
                store.list_threads,
                owner_key,
                base_kwargs={},
                extra=filters,
                extra_param_name="filters",
            )
            return {"ok": True, "threads": threads}

        @core_router.post("/threads")
        def create_thread(
            body: _ThreadCreatePayload | None = _OPTIONAL_BODY,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            owner_key = _owner_key(user)
            title = (body.title.strip() if body is not None else "") or default_thread_title
            extra_fields = dict(body.model_extra or {}) if body is not None else None
            created = _call_store_with_extra(
                store.create_thread,
                owner_key,
                base_kwargs={"title": title},
                extra=extra_fields,
                extra_param_name="extra",
            )
            return {"ok": True, "thread": created}

        @core_router.get("/threads/{thread_id}")
        def get_thread(thread_id: str, user: dict[str, Any] = user_dep) -> dict[str, Any]:
            owner_key = _owner_key(user)
            thread = _get_existing_thread(owner_key, thread_id)
            if thread is None:
                raise HTTPException(status_code=404, detail="Thread not found.")
            msgs = list(store.list_messages(owner_key, thread_id))
            flat_props = _collect_thread_proposals(owner_key, thread_id, msgs)
            return {
                "ok": True,
                "thread": {**thread, "messages": msgs, "proposals": flat_props},
                "messages": msgs,
                "proposals": flat_props,
            }

        @core_router.delete("/threads/{thread_id}")
        def delete_thread(thread_id: str, user: dict[str, Any] = user_dep) -> dict[str, Any]:
            owner_key = _owner_key(user)
            if not store.delete_thread(owner_key, thread_id):
                raise HTTPException(status_code=404, detail="Thread not found.")
            return {"ok": True, "deleted": True}

        @core_router.get("/threads/{thread_id}/messages")
        def list_messages(thread_id: str, user: dict[str, Any] = user_dep) -> dict[str, Any]:
            owner_key = _owner_key(user)
            thread = _get_existing_thread(owner_key, thread_id)
            if thread is None:
                raise HTTPException(status_code=404, detail="Thread not found.")
            msgs = list(store.list_messages(owner_key, thread_id))
            for msg in msgs:
                for prop in msg.get("proposals") or []:
                    if isinstance(prop, Mapping):
                        _cache_proposal(owner_key, prop)
            return {"ok": True, "thread": thread, "messages": msgs}

        @core_router.post("/threads/{thread_id}/cancel")
        async def cancel_thread(
            thread_id: str,
            request: Request,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            owner_key = _owner_key(user)
            thread = await asyncio.to_thread(_get_existing_thread, owner_key, thread_id)
            if thread is None:
                raise HTTPException(status_code=404, detail="Thread not found.")
            scope_id = _build_scope_id(user, thread_id, owner_key, request)
            cancelled = await runner.cancel(scope_id) if hasattr(runner, "cancel") else False
            if not cancelled and scope_id != thread_id and hasattr(runner, "cancel"):
                cancelled = await runner.cancel(thread_id)
            return {"ok": True, "cancelled": bool(cancelled)}

        if include_thread_chat_aliases:

            @core_router.post("/threads/{thread_id}/chat")
            @core_router.post("/threads/{thread_id}/messages")
            async def stream_thread_chat(
                thread_id: str,
                body: _AdvisorStreamPayload,
                request: Request,
                user: dict[str, Any] = user_dep,
            ) -> StreamingResponse:
                bound_body = body.model_copy(update={"thread_id": thread_id})
                return await _stream_advisor_impl(
                    bound_body,
                    request,
                    user,
                    require_existing_thread=True,
                )

    @core_router.post("/cancel")
    async def cancel_advisor(
        request: Request,
        body: _AdvisorCancelPayload | None = _OPTIONAL_BODY,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        owner_key = _owner_key(user)
        thread_id = body.thread_id.strip() if body is not None else ""
        scope_id = _build_scope_id(user, thread_id, owner_key, request)
        cancelled = await runner.cancel(scope_id) if hasattr(runner, "cancel") else False
        return {"ok": True, "cancelled": bool(cancelled)}

    @core_router.post("/stream")
    async def stream_advisor(
        body: _AdvisorStreamPayload,
        request: Request,
        user: dict[str, Any] = user_dep,
    ) -> StreamingResponse:
        return await _stream_advisor_impl(body, request, user, require_existing_thread=False)

    def _apply_body_sync(
        body: _ApplyProposalPayload,
        request: Request,
        user: dict[str, Any],
    ) -> dict[str, Any]:
        owner_key = _owner_key(user)
        lookup_id = (
            body.proposal_id
            or body.id
            or (str(body.proposal.get("id") or "") if isinstance(body.proposal, dict) else "")
        ).strip()
        ctx = _proposal_ctx(user, request, body)

        def _tx() -> dict[str, Any]:
            stored = _load_proposal(owner_key, lookup_id) if lookup_id else None
            if stored is not None:
                envelope = stored
            elif isinstance(body.proposal, dict):
                try:
                    envelope = normalize_proposal(body.proposal)
                except ProposalError as exc:
                    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            else:
                raw_action = (body.action or body.proposal_type or body.action_type).strip()
                raw: dict[str, Any] = {"action": raw_action, "payload": body.payload or {}}
                if lookup_id:
                    raw["id"] = lookup_id
                if body.title.strip():
                    raw["title"] = body.title.strip()
                if body.summary.strip():
                    raw["summary"] = body.summary.strip()
                try:
                    envelope = normalize_proposal(raw)
                except ProposalError as exc:
                    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

            res = proposal_registry.apply_one(envelope, context=ctx, raise_on_error=True)
            _persist_proposal(owner_key, res["proposal"])
            return res

        try:
            res = _run_in_tx(_tx)
        except ProposalError as exc:
            _raise_proposal_error(exc, ctx)

        applied_prop = res["proposal"]
        _cache_proposal(owner_key, applied_prop)
        extra_data = dict(res.get("data") or {})
        summary = str(res.get("summary") or "")
        return {
            "ok": True,
            "action": applied_prop["action"],
            "proposal": applied_prop,
            "summary": summary,
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or []),
            **extra_data,
        }

    def _apply_by_id_sync(
        proposal_id: str,
        body: _ApplyProposalPayload | None,
        request: Request,
        user: dict[str, Any],
    ) -> dict[str, Any]:
        owner_key = _owner_key(user)
        ctx = _proposal_ctx(user, request, body)

        def _tx() -> tuple[bool, dict[str, Any]]:
            stored = _load_proposal(owner_key, proposal_id)
            if stored is None:
                raise HTTPException(status_code=404, detail="Proposal not found.")
            if stored.get("status") == "applied":
                return True, stored
            res = proposal_registry.apply_one(stored, context=ctx, raise_on_error=True)
            _persist_proposal(owner_key, res["proposal"])
            return False, res

        try:
            already_applied, outcome = _run_in_tx(_tx)
        except ProposalError as exc:
            _raise_proposal_error(exc, ctx)

        if already_applied:
            raw_meta = outcome.get("meta")
            meta: Mapping[str, Any] = raw_meta if isinstance(raw_meta, Mapping) else {}
            note = str(
                meta.get("result_summary")
                or outcome.get("result_note")
                or outcome.get("summary")
                or "Already applied."
            )
            return {
                "ok": True,
                "already_applied": True,
                "action": str(outcome.get("action") or ""),
                "proposal": outcome,
                "summary": note,
                "note": note,
                "undoable": bool(meta.get("undoable")),
                "undo_window_seconds": float(meta.get("undo_window_seconds") or 0.0),
                "refresh_hints": list(meta.get("refresh_hints") or []),
            }

        applied_prop = outcome["proposal"]
        _cache_proposal(owner_key, applied_prop)
        extra_data = dict(outcome.get("data") or {})
        summary = str(outcome.get("summary") or "")
        return {
            "ok": True,
            "action": applied_prop["action"],
            "proposal": applied_prop,
            "summary": summary,
            "undoable": bool(outcome.get("undoable")),
            "undo_window_seconds": float(outcome.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(outcome.get("refresh_hints") or []),
            **extra_data,
        }

    def _batch_apply_sync(
        body: _BatchApplyProposalsPayload,
        request: Request,
        user: dict[str, Any],
    ) -> dict[str, Any]:
        owner_key = _owner_key(user)
        ctx = _proposal_ctx(user, request, body)

        def _tx() -> dict[str, Any]:
            targets: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            for pid in body.proposal_ids:
                clean_pid = str(pid or "").strip()
                if not clean_pid or clean_pid in seen_ids:
                    continue
                found = _load_proposal(owner_key, clean_pid)
                if found is not None:
                    targets.append(found)
                    seen_ids.add(clean_pid)
            for raw_prop in body.proposals:
                if not isinstance(raw_prop, dict):
                    continue
                pid = str(raw_prop.get("id") or "").strip()
                if pid and pid in seen_ids:
                    continue
                stored = _load_proposal(owner_key, pid) if pid else None
                targets.append(stored if stored is not None else raw_prop)
                if pid:
                    seen_ids.add(pid)
            if not targets:
                raise HTTPException(status_code=400, detail="No proposals provided to apply.")

            batch_res = proposal_registry.apply_batch(targets, context=ctx)
            for prop in batch_res.get("applied") or []:
                if isinstance(prop, Mapping):
                    _persist_proposal(owner_key, prop)
            for prop in batch_res.get("failed") or []:
                if isinstance(prop, Mapping) and prop.get("id"):
                    _persist_proposal(owner_key, prop)
            return batch_res

        batch_res = _run_in_tx(_tx)
        for prop in batch_res.get("applied") or []:
            if isinstance(prop, Mapping):
                _cache_proposal(owner_key, prop)
        for prop in batch_res.get("failed") or []:
            if isinstance(prop, Mapping) and prop.get("id"):
                _cache_proposal(owner_key, prop)
        return batch_res

    def _dismiss_body_sync(
        body: _DismissProposalsPayload,
        user: dict[str, Any],
    ) -> dict[str, Any]:
        owner_key = _owner_key(user)
        ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
        if body.proposal_id.strip():
            ids.insert(0, body.proposal_id.strip())
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")

        def _tx() -> list[dict[str, Any]]:
            dismissed_items: list[dict[str, Any]] = []
            for pid in ids:
                stored = _load_proposal(owner_key, pid)
                if stored is None or stored.get("status") != "pending":
                    continue
                res = proposal_registry.dismiss_one(stored, reason=body.reason)
                updated = res["proposal"]
                _persist_proposal(owner_key, updated)
                dismissed_items.append(updated)
            return dismissed_items

        dismissed = _run_in_tx(_tx)
        for prop in dismissed:
            _cache_proposal(owner_key, prop)
        return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}

    def _dismiss_by_id_sync(
        proposal_id: str,
        body: _DismissProposalsPayload | None,
        user: dict[str, Any],
    ) -> dict[str, Any]:
        owner_key = _owner_key(user)
        reason = body.reason if body is not None else ""

        def _tx() -> tuple[bool, dict[str, Any]]:
            stored = _load_proposal(owner_key, proposal_id)
            if stored is None:
                raise HTTPException(status_code=404, detail="Proposal not found.")
            if stored.get("status") == "dismissed":
                return True, stored
            res = proposal_registry.dismiss_one(stored, reason=reason)
            updated = res["proposal"]
            _persist_proposal(owner_key, updated)
            return False, updated

        try:
            already_dismissed, updated = _run_in_tx(_tx)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        if already_dismissed:
            return {"ok": True, "proposal": updated, "dismissed": [updated], "count": 0}
        _cache_proposal(owner_key, updated)
        return {"ok": True, "proposal": updated, "dismissed": [updated], "count": 1}

    def _undo_body_sync(
        body: _UndoProposalPayload,
        request: Request,
        user: dict[str, Any],
    ) -> dict[str, Any]:
        owner_key = _owner_key(user)
        lookup_id = (
            body.proposal_id
            or (str(body.proposal.get("id") or "") if isinstance(body.proposal, dict) else "")
        ).strip()
        ctx = _proposal_ctx(user, request, body)

        def _tx() -> dict[str, Any]:
            stored = _load_proposal(owner_key, lookup_id) if lookup_id else None
            if stored is not None:
                envelope = stored
            elif isinstance(body.proposal, dict):
                envelope = body.proposal
            else:
                raise HTTPException(status_code=404, detail="Proposal not found.")
            res = proposal_registry.undo_applied(envelope, context=ctx)
            _persist_proposal(owner_key, res["proposal"])
            return res

        try:
            res = _run_in_tx(_tx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            _raise_proposal_error(exc, ctx)

        updated = res["proposal"]
        _cache_proposal(owner_key, updated)
        return {
            "ok": True,
            "proposal": updated,
            "summary": res.get("summary", ""),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
        }

    def _undo_by_id_sync(
        proposal_id: str,
        request: Request,
        user: dict[str, Any],
    ) -> dict[str, Any]:
        owner_key = _owner_key(user)
        ctx = _proposal_ctx(user, request)

        def _tx() -> dict[str, Any]:
            stored = _load_proposal(owner_key, proposal_id)
            if stored is None:
                raise HTTPException(status_code=404, detail="Proposal not found.")
            res = proposal_registry.undo_applied(stored, context=ctx)
            _persist_proposal(owner_key, res["proposal"])
            return res

        try:
            res = _run_in_tx(_tx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            _raise_proposal_error(exc, ctx)

        updated = res["proposal"]
        _cache_proposal(owner_key, updated)
        return {
            "ok": True,
            "proposal": updated,
            "summary": res.get("summary", ""),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
        }

    if async_apply:

        @core_router.post("/apply-proposal")
        @core_router.post("/proposals/apply")
        async def apply_proposal_async(
            body: _ApplyProposalPayload,
            request: Request,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return await asyncio.to_thread(_apply_body_sync, body, request, user)

        @core_router.post("/proposals/{proposal_id}/apply")
        async def apply_proposal_by_id_async(
            proposal_id: str,
            request: Request,
            body: _ApplyProposalPayload | None = _OPTIONAL_BODY,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return await asyncio.to_thread(_apply_by_id_sync, proposal_id, body, request, user)

        @core_router.post("/proposals/batch-apply")
        async def batch_apply_proposals_async(
            body: _BatchApplyProposalsPayload,
            request: Request,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return await asyncio.to_thread(_batch_apply_sync, body, request, user)

        @core_router.post("/proposals/dismiss")
        async def dismiss_proposals_async(
            body: _DismissProposalsPayload,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return await asyncio.to_thread(_dismiss_body_sync, body, user)

        @core_router.post("/proposals/{proposal_id}/dismiss")
        async def dismiss_proposal_by_id_async(
            proposal_id: str,
            body: _DismissProposalsPayload | None = _OPTIONAL_BODY,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return await asyncio.to_thread(_dismiss_by_id_sync, proposal_id, body, user)

        @core_router.post("/proposals/undo")
        async def undo_proposal_body_async(
            body: _UndoProposalPayload,
            request: Request,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return await asyncio.to_thread(_undo_body_sync, body, request, user)

        @core_router.post("/proposals/{proposal_id}/undo")
        async def undo_proposal_by_id_async(
            proposal_id: str,
            request: Request,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return await asyncio.to_thread(_undo_by_id_sync, proposal_id, request, user)

    else:

        @core_router.post("/apply-proposal")
        @core_router.post("/proposals/apply")
        def apply_proposal(
            body: _ApplyProposalPayload,
            request: Request,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return _apply_body_sync(body, request, user)

        @core_router.post("/proposals/{proposal_id}/apply")
        def apply_proposal_by_id(
            proposal_id: str,
            request: Request,
            body: _ApplyProposalPayload | None = _OPTIONAL_BODY,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return _apply_by_id_sync(proposal_id, body, request, user)

        @core_router.post("/proposals/batch-apply")
        def batch_apply_proposals(
            body: _BatchApplyProposalsPayload,
            request: Request,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return _batch_apply_sync(body, request, user)

        @core_router.post("/proposals/dismiss")
        def dismiss_proposals(
            body: _DismissProposalsPayload,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return _dismiss_body_sync(body, user)

        @core_router.post("/proposals/{proposal_id}/dismiss")
        def dismiss_proposal_by_id(
            proposal_id: str,
            body: _DismissProposalsPayload | None = _OPTIONAL_BODY,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return _dismiss_by_id_sync(proposal_id, body, user)

        @core_router.post("/proposals/undo")
        def undo_proposal_body(
            body: _UndoProposalPayload,
            request: Request,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return _undo_body_sync(body, request, user)

        @core_router.post("/proposals/{proposal_id}/undo")
        def undo_proposal_by_id(
            proposal_id: str,
            request: Request,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            return _undo_by_id_sync(proposal_id, request, user)

    clean_prefix = prefix.rstrip("/")
    primary_router = APIRouter(prefix=clean_prefix)
    primary_router.include_router(core_router)
    app.include_router(primary_router)

    seen_prefixes = {clean_prefix}
    for raw_legacy in _normalize_path_aliases(legacy_prefixes):
        clean_legacy = raw_legacy.rstrip("/")
        if not clean_legacy or clean_legacy in seen_prefixes:
            continue
        seen_prefixes.add(clean_legacy)
        app.include_router(core_router, prefix=clean_legacy)

    return primary_router


class _SuiteAppSettingsPatchPayload(BaseModel):
    values: dict[str, Any] | None = None
    ai_notes: str | None = None


class _AdminCustomPromptPayload(BaseModel):
    content: str = ""


def _user_is_admin(user: Mapping[str, Any]) -> bool:
    if bool(user.get("is_admin")):
        return True
    return str(user.get("role") or "").strip().lower() == "admin"


def _validate_app_schema_values(
    schema: Sequence[Mapping[str, Any]],
    values: Mapping[str, Any],
) -> dict[str, Any]:
    if not schema:
        return dict(values)
    field_map = {
        str(item.get("key") or "").strip(): item
        for item in schema
        if isinstance(item, Mapping) and str(item.get("key") or "").strip()
    }
    validated: dict[str, Any] = {}
    for raw_key, raw_val in values.items():
        key = str(raw_key).strip()
        spec = field_map.get(key)
        if spec is None:
            raise ValueError(f"Unknown app setting {key!r}.")
        ftype = str(spec.get("type") or "text").strip().lower()
        if ftype == "switch":
            validated[key] = bool(raw_val)
        elif ftype == "number":
            if raw_val is None or raw_val == "":
                validated[key] = None
            elif isinstance(raw_val, bool):
                raise ValueError(f"{key} must be a number.")
            else:
                try:
                    num = float(raw_val)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"{key} must be a number.") from exc
                if not math.isfinite(num):
                    raise ValueError(f"{key} must be a finite number.")
                if spec.get("min") is not None and num < float(spec["min"]):
                    raise ValueError(f"{key} must be >= {spec['min']}.")
                if spec.get("max") is not None and num > float(spec["max"]):
                    raise ValueError(f"{key} must be <= {spec['max']}.")
                validated[key] = int(num) if isinstance(raw_val, int) or num.is_integer() else num
        elif ftype == "select":
            options = spec.get("options")
            str_val = "" if raw_val is None else str(raw_val)
            if isinstance(options, Sequence) and not isinstance(options, (str, bytes)):
                allowed = {
                    str(opt["value"] if isinstance(opt, Mapping) else opt) for opt in options
                }
                if allowed and str_val not in allowed:
                    raise ValueError(f"Invalid option for {key!r}.")
            validated[key] = str_val
        elif ftype == "time":
            val = "" if raw_val is None else str(raw_val).strip()
            if val and not _TIME_HHMM_RE.match(val):
                raise ValueError(f"{key} must be in HH:MM 24-hour format.")
            validated[key] = val
        else:  # text / textarea
            val = "" if raw_val is None else str(raw_val).strip()
            max_len = spec.get("max_length")
            if max_len is not None and len(val) > int(max_len):
                raise ValueError(f"{key} must be at most {int(max_len)} characters.")
            validated[key] = val
    return validated


def _discover_custom_hooks(data_dir: Path | None) -> list[dict[str, Any]]:
    if data_dir is None or not data_dir.is_dir():
        return []
    errors = get_override_errors(data_dir)
    seen: set[str] = set()
    hooks: list[dict[str, Any]] = []
    try:
        for path in sorted(data_dir.iterdir()):
            name = path.name
            if name == "custom_prompt.md" or not name.startswith("custom_"):
                continue
            seen.add(name)
            err = errors.get(name, "")
            hooks.append(
                {
                    "filename": name,
                    "status": "error" if err else "ok",
                    "error": err,
                }
            )
    except OSError:
        pass
    for name, err in sorted(errors.items()):
        if name == "custom_prompt.md" or name in seen:
            continue
        hooks.append({"filename": name, "status": "error", "error": err})
    return hooks


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".custom_prompt.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def register_settings_routes(
    app: FastAPI,
    *,
    settings: Any,
    get_current_user: Callable[..., Any],
    suite_prefs_db: SuitePrefsDB | None = None,
    app_schema: Sequence[Mapping[str, Any]] = (),
    get_app_settings: Callable[..., Mapping[str, Any]] | None = None,
    patch_app_settings: Callable[..., Mapping[str, Any]] | None = None,
    ai_notes_config: Mapping[str, Any] | None = None,
    deep_links: Sequence[Mapping[str, Any]] | Callable[..., Sequence[Mapping[str, Any]]] = (),
    push_status_builder: Callable[..., Mapping[str, Any]] | None = None,
    share_status_builder: Callable[..., Mapping[str, Any]] | None = None,
    bridges_builder: Callable[..., Mapping[str, Any]] | None = None,
    usage_builder: Callable[..., Mapping[str, Any]] | None = None,
    usage_aliases: Sequence[str] = (),
    data_actions: Mapping[str, Any] | Callable[..., Mapping[str, Any]] | None = None,
    custom_hooks_builder: Callable[..., Sequence[Mapping[str, Any]]] | None = None,
    on_suite_prefs_changed: Callable[..., Any] | None = None,
    allow_admin_prompt_edit: bool = True,
    root_dir: Path | str | None = None,
    suite_builder: Callable[..., Mapping[str, Any]] | None = None,
) -> None:
    """Register unified Tier-1/Tier-2 settings, admin prompt, and standardized usage routes."""
    if suite_prefs_db is not None:
        prefs_db = suite_prefs_db
    elif isinstance(getattr(app.state, "suite_prefs_db", None), SuitePrefsDB):
        prefs_db = app.state.suite_prefs_db
    else:
        prefs_db = SuitePrefsDB(resolve_settings_suite_prefs_db(settings))
    app.state.suite_prefs_db = prefs_db

    user_dep = Depends(get_current_user)
    schema_list: list[dict[str, Any]] = [dict(item) for item in app_schema if isinstance(item, Mapping)]
    schema_defaults: dict[str, Any] = {
        str(item["key"]): item["default"]
        for item in schema_list
        if "key" in item and "default" in item
    }
    app_key = str(getattr(settings, "app_key", "") or "").strip().lower()
    app_name = str(getattr(settings, "app_name", "") or app_key.replace("-", " ").title())
    data_dir = Path(settings.data_dir).expanduser() if getattr(settings, "data_dir", None) else None

    def _effective_limits() -> dict[str, int | float]:
        if hasattr(settings, "effective_limits") and callable(settings.effective_limits):
            return dict(settings.effective_limits())
        if hasattr(settings, "build_policy_cache") and callable(settings.build_policy_cache):
            return dict(settings.build_policy_cache().effective_limits())
        return {
            "member_monthly_token_limit": 0,
            "member_monthly_usd_limit": 0.0,
            "app_monthly_token_limit": 0,
            "app_monthly_usd_limit": 0.0,
        }

    async def _read_app_values_and_notes(
        user: Mapping[str, Any],
        request: Request,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        email = str(user["email"]).strip().lower()
        override: dict[str, Any] | None = None

        if get_app_settings is not None:
            raw_vals = await _call_offloaded(get_app_settings, user, request, request=request)
            values = dict(raw_vals) if isinstance(raw_vals, Mapping) else {}
        else:
            override = await asyncio.to_thread(prefs_db.get_app_override, email, app_key)
            values = {**schema_defaults, **dict(override.get("values") or {})}

        notes_cfg = dict(ai_notes_config) if isinstance(ai_notes_config, Mapping) else None
        if notes_cfg is not None and notes_cfg.get("supported") is False:
            ai_notes_block: dict[str, Any] = {
                "supported": False,
                "label": str(notes_cfg.get("label") or ""),
                "placeholder": str(notes_cfg.get("placeholder") or ""),
                "value": "",
                "max_length": int(notes_cfg.get("max_length") or MAX_APP_AI_NOTES_LEN),
            }
        else:
            label = str((notes_cfg or {}).get("label") or "App AI notes")
            placeholder = str((notes_cfg or {}).get("placeholder") or "Context for this advisor")
            max_len = int((notes_cfg or {}).get("max_length") or MAX_APP_AI_NOTES_LEN)
            getter = (notes_cfg or {}).get("get")
            if callable(getter):
                val = str(await _call_offloaded(getter, user, request, request=request) or "")
            else:
                if override is None:
                    override = await asyncio.to_thread(prefs_db.get_app_override, email, app_key)
                val = str(override.get("ai_notes") or "")
            ai_notes_block = {
                "supported": True,
                "label": label,
                "placeholder": placeholder,
                "value": val,
                "max_length": max_len,
            }
        return values, ai_notes_block

    async def _build_usage_section(
        user: Mapping[str, Any],
        request: Request,
        *,
        month: str,
        is_admin: bool,
    ) -> dict[str, Any]:
        limits = _effective_limits()
        if usage_builder is None:
            return {
                "supported": False,
                "month": month,
                "me": None,
                "app": None,
                "limits": limits,
                "csv_url": "",
            }
        raw = await _call_offloaded(
            usage_builder,
            user,
            month,
            request,
            month=month,
            is_admin=is_admin,
            request=request,
        )
        data = dict(raw) if isinstance(raw, Mapping) else {}
        supported = bool(data.get("supported", True))
        if isinstance(data.get("limits"), Mapping):
            limits = {**limits, **dict(data["limits"])}

        raw_me = data.get("me")
        if isinstance(raw_me, Mapping):
            me_block: dict[str, Any] | None = {
                "total_tokens": int(raw_me.get("total_tokens") or 0),
                "cost_usd": round(
                    float(raw_me.get("cost_usd", raw_me.get("total_usd", 0.0)) or 0.0), 6
                ),
                "token_limit": int(
                    raw_me.get("token_limit", limits.get("member_monthly_token_limit", 0)) or 0
                ),
                "usd_limit": float(
                    raw_me.get("usd_limit", limits.get("member_monthly_usd_limit", 0.0)) or 0.0
                ),
                **{
                    k: v
                    for k, v in raw_me.items()
                    if k not in {"total_tokens", "cost_usd", "token_limit", "usd_limit"}
                },
            }
        else:
            me_block = (
                {
                    "total_tokens": 0,
                    "cost_usd": 0.0,
                    "token_limit": int(limits.get("member_monthly_token_limit", 0) or 0),
                    "usd_limit": float(limits.get("member_monthly_usd_limit", 0.0) or 0.0),
                }
                if supported
                else None
            )

        app_block: dict[str, Any] | None = None
        if is_admin and isinstance(data.get("app"), Mapping):
            raw_app = data["app"]
            by_user_out: list[dict[str, Any]] = []
            for row in raw_app.get("by_user") or []:
                if not isinstance(row, Mapping):
                    continue
                by_user_out.append(
                    {
                        "email": str(row.get("email") or ""),
                        "total_tokens": int(row.get("total_tokens") or 0),
                        "cost_usd": round(
                            float(row.get("cost_usd", row.get("total_usd", 0.0)) or 0.0), 6
                        ),
                        "calls": int(row.get("calls", row.get("events", 0)) or 0),
                    }
                )
            app_block = {
                "total_tokens": int(raw_app.get("total_tokens") or 0),
                "cost_usd": round(
                    float(raw_app.get("cost_usd", raw_app.get("total_usd", 0.0)) or 0.0), 6
                ),
                "token_limit": int(
                    raw_app.get("token_limit", limits.get("app_monthly_token_limit", 0)) or 0
                ),
                "usd_limit": float(
                    raw_app.get("usd_limit", limits.get("app_monthly_usd_limit", 0.0)) or 0.0
                ),
                "by_user": by_user_out,
            }

        return {
            "supported": supported,
            "month": month,
            "me": me_block,
            "app": app_block,
            "limits": limits,
            "csv_url": "/api/usage?format=csv" if (supported and is_admin) else "",
        }

    def _default_bridges() -> dict[str, list[dict[str, Any]]]:
        meta = get_catalog_app_meta(app_key, root_dir=root_dir)
        provides: list[dict[str, Any]] = []
        pb = meta.get("provides_bridge")
        if isinstance(pb, Mapping) and pb.get("name"):
            provides.append(
                {
                    "name": str(pb["name"]),
                    "active": bool(str(getattr(settings, "internal_context_token", "") or "").strip()),
                }
            )
        consumes: list[dict[str, Any]] = []
        for cb in meta.get("consumes_bridges") or []:
            if not isinstance(cb, Mapping):
                continue
            from_app = str(cb.get("from_app") or "").strip().lower()
            if not from_app:
                continue
            consumes.append(
                {
                    "from_app": from_app,
                    "name": str(cb.get("name") or f"{from_app}_context"),
                    "configured": False,
                    "status": "unconfigured",
                    "last_synced_at": "",
                    "refresh_url": "",
                    "refresh_method": "GET",
                }
            )
        return {"provides": provides, "consumes": consumes}

    def _build_admin_section(user: Mapping[str, Any], request: Request) -> dict[str, Any]:
        wake_origin = str(getattr(settings, "wake_origin", "") or "").strip().rstrip("/")
        prompt_exists = False
        prompt_content = ""
        if data_dir is not None:
            prompt_path = data_dir / "custom_prompt.md"
            if prompt_path.is_file():
                prompt_exists = True
                try:
                    prompt_content = prompt_path.read_text(encoding="utf-8")[:_MAX_CUSTOM_PROMPT_LEN]
                except OSError:
                    prompt_content = ""
        if custom_hooks_builder is not None:
            raw_hooks = _invoke_cb(custom_hooks_builder, user, request, request=request) or []
            hooks = [dict(h) for h in raw_hooks if isinstance(h, Mapping)]
        else:
            hooks = _discover_custom_hooks(data_dir)
        return {
            "wake_origin": wake_origin,
            "wake_admin_url": f"{wake_origin}/admin" if wake_origin else "",
            "wake_feedback_url": f"{wake_origin}/feedback" if wake_origin else "",
            "custom_prompt": {
                "exists": prompt_exists,
                "content": prompt_content,
                "editable": bool(allow_admin_prompt_edit) and not is_sample_user(user),
                "max_length": _MAX_CUSTOM_PROMPT_LEN,
            },
            "custom_hooks": hooks,
            "cli_hints": [
                "./setup.sh doctor --json",
                f"./setup.sh logs {app_key} --lines 100",
                f"./setup.sh reload --app {app_key} --json",
                "./setup.sh feedback list --json",
            ],
        }

    @app.get("/api/suite/settings")
    async def get_suite_settings(
        request: Request,
        user: dict[str, Any] = user_dep,
    ) -> JSONResponse:
        email = str(user["email"]).strip().lower()
        is_admin = _user_is_admin(user)
        suite_prefs = await asyncio.to_thread(prefs_db.get_prefs, email)
        suite_payload = await asyncio.to_thread(
            _suite_for_user, settings, user, request, suite_builder
        )
        raw_suite_apps = (
            suite_payload.get("suite_apps") if isinstance(suite_payload, Mapping) else None
        )
        suite_apps: list[Mapping[str, Any]] = (
            list(raw_suite_apps) if isinstance(raw_suite_apps, list) else []
        )
        show_finance = should_show_finance_defaults(app_key, suite_apps, root_dir=root_dir)

        app_values, ai_notes_block = await _read_app_values_and_notes(user, request)

        if callable(deep_links):
            resolved_links_raw = await _call_offloaded(deep_links, user, request, request=request) or ()
        else:
            resolved_links_raw = deep_links
        resolved_links = [dict(item) for item in resolved_links_raw if isinstance(item, Mapping)]

        effective_push_builder = push_status_builder or getattr(
            app.state, "_push_status_builder", None
        )
        if callable(effective_push_builder):
            raw_push = await _call_offloaded(effective_push_builder, user, request, request=request)
            push_block = (
                dict(raw_push) if isinstance(raw_push, Mapping) else {"supported": False}
            )
            push_block.setdefault("supported", True)
        else:
            push_block = {"supported": False}

        effective_share_builder = share_status_builder or getattr(
            app.state, "_share_status_builder", None
        )
        if callable(effective_share_builder):
            raw_shares = await _call_offloaded(
                effective_share_builder, user, request, request=request
            )
            shares_block = (
                dict(raw_shares) if isinstance(raw_shares, Mapping) else {"supported": False}
            )
            shares_block.setdefault("supported", True)
        else:
            shares_block = {"supported": False}

        if bridges_builder is not None:
            raw_bridges = await _call_offloaded(bridges_builder, user, request, request=request)
            bridges_block = (
                {
                    "provides": list(raw_bridges.get("provides") or []),
                    "consumes": list(raw_bridges.get("consumes") or []),
                }
                if isinstance(raw_bridges, Mapping)
                else {"provides": [], "consumes": []}
            )
        else:
            bridges_block = _default_bridges()

        month = datetime.now(UTC).strftime("%Y-%m")
        usage_block = await _build_usage_section(user, request, month=month, is_admin=is_admin)

        if callable(data_actions):
            raw_actions = await _call_offloaded(data_actions, user, request, request=request)
            actions_block = (
                dict(raw_actions)
                if isinstance(raw_actions, Mapping)
                else {"exports": [], "print": False, "sample": None, "reset": None}
            )
        elif isinstance(data_actions, Mapping):
            actions_block = dict(data_actions)
        else:
            actions_block = {"exports": [], "print": False, "sample": None, "reset": None}

        admin_block: dict[str, Any] | None = None
        if is_admin:
            admin_block = await asyncio.to_thread(_build_admin_section, user, request)

        app_block: dict[str, Any] = {
            "key": app_key,
            "name": app_name,
            "schema": schema_list,
            "values": app_values,
            "ai_notes": ai_notes_block,
            "deep_links": resolved_links,
        }
        if is_admin and admin_block is not None:
            app_block["custom_hooks"] = list(admin_block.get("custom_hooks") or [])

        payload: dict[str, Any] = {
            "suite_prefs": suite_prefs,
            "show_finance_defaults": show_finance,
            "app": app_block,
            "push": push_block,
            "shares": shares_block,
            "bridges": bridges_block,
            "usage": {
                "supported": usage_block["supported"],
                "month": usage_block["month"],
                "me": usage_block["me"],
                "app": usage_block["app"],
                "csv_url": usage_block["csv_url"],
            },
            "data_actions": actions_block,
            "admin": admin_block,
        }
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    @app.patch("/api/suite/settings")
    async def patch_suite_settings(
        request: Request,
        body: dict[str, Any] = _REQUIRED_BODY,
        user: dict[str, Any] = user_dep,
    ) -> JSONResponse:
        email = str(user["email"]).strip().lower()
        try:
            updated = await asyncio.to_thread(prefs_db.update_prefs, email, body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if on_suite_prefs_changed is not None:
            await _call_offloaded(
                on_suite_prefs_changed,
                user,
                updated,
                request,
                user=user,
                suite_prefs=updated,
                request=request,
            )
        elif any(k in body for k in _PUSH_RESYNC_PREF_KEYS):
            resync_fn = getattr(app.state, "_push_resync_user", None)
            if callable(resync_fn):
                try:
                    await _call_offloaded(resync_fn, user, request)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Push resync after suite settings update skipped: %s", exc)

        return JSONResponse(
            content={"ok": True, "suite_prefs": updated},
            headers={"Cache-Control": "no-store"},
        )

    @app.patch("/api/suite/app-settings")
    async def patch_suite_app_settings(
        request: Request,
        body: _SuiteAppSettingsPatchPayload,
        user: dict[str, Any] = user_dep,
    ) -> JSONResponse:
        email = str(user["email"]).strip().lower()
        if body.values is not None:
            try:
                if patch_app_settings is not None:
                    await _call_offloaded(
                        patch_app_settings,
                        user,
                        body.values,
                        request,
                        user=user,
                        values=body.values,
                        request=request,
                    )
                else:
                    validated_vals = _validate_app_schema_values(schema_list, body.values)
                    await asyncio.to_thread(
                        prefs_db.update_app_override,
                        email,
                        app_key,
                        values=validated_vals,
                    )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        if body.ai_notes is not None:
            notes_cfg = dict(ai_notes_config) if isinstance(ai_notes_config, Mapping) else None
            if notes_cfg is not None and notes_cfg.get("supported") is False:
                raise HTTPException(status_code=400, detail="App AI notes are not supported.")
            max_len = int((notes_cfg or {}).get("max_length") or MAX_APP_AI_NOTES_LEN)
            clean_notes = body.ai_notes.strip()
            if len(clean_notes) > max_len:
                raise HTTPException(
                    status_code=400,
                    detail=f"App AI notes must be at most {max_len} characters.",
                )
            setter = (notes_cfg or {}).get("set")
            try:
                if callable(setter):
                    await _call_offloaded(
                        setter,
                        user,
                        clean_notes,
                        request,
                        user=user,
                        ai_notes=clean_notes,
                        request=request,
                    )
                else:
                    await asyncio.to_thread(
                        prefs_db.update_app_override,
                        email,
                        app_key,
                        ai_notes=clean_notes,
                        max_ai_notes_length=max_len,
                    )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        final_values, final_notes_block = await _read_app_values_and_notes(user, request)
        return JSONResponse(
            content={
                "ok": True,
                "values": final_values,
                "ai_notes": str(final_notes_block.get("value") or ""),
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.put("/api/suite/admin/custom-prompt")
    async def put_suite_admin_custom_prompt(
        body: _AdminCustomPromptPayload,
        user: dict[str, Any] = user_dep,
    ) -> JSONResponse:
        if not _user_is_admin(user):
            raise HTTPException(status_code=403, detail="Admin access required.")
        if is_sample_user(user):
            raise HTTPException(
                status_code=403,
                detail="System prompt cannot be edited from a Sample Workspace.",
            )
        if not allow_admin_prompt_edit:
            raise HTTPException(status_code=403, detail="Custom prompt editing is disabled.")
        if data_dir is None:
            raise HTTPException(status_code=500, detail="App data directory is not configured.")
        content = body.content
        if len(content) > _MAX_CUSTOM_PROMPT_LEN:
            raise HTTPException(
                status_code=400,
                detail=f"Custom prompt must be at most {_MAX_CUSTOM_PROMPT_LEN} characters.",
            )
        prompt_path = data_dir / "custom_prompt.md"
        if not content.strip():
            await asyncio.to_thread(prompt_path.unlink, missing_ok=True)
            exists = False
        else:
            await asyncio.to_thread(_atomic_write_text, prompt_path, content)
            exists = True
        clear_override_caches()
        return JSONResponse(
            content={"ok": True, "exists": exists},
            headers={"Cache-Control": "no-store"},
        )

    async def get_usage_summary(
        request: Request,
        month: str = Query(default=""),
        fmt: str = Query(default="json", alias="format"),
        user: dict[str, Any] = user_dep,
    ) -> Response:
        clean_month = month.strip() or datetime.now(UTC).strftime("%Y-%m")
        if not _MONTH_KEY_RE.match(clean_month):
            raise HTTPException(status_code=400, detail="month must be in YYYY-MM format.")
        clean_fmt = (fmt or "json").strip().lower()
        if clean_fmt not in {"json", "csv"}:
            raise HTTPException(status_code=400, detail="format must be 'json' or 'csv'.")

        is_admin = _user_is_admin(user)
        if clean_fmt == "csv" and not is_admin:
            raise HTTPException(status_code=403, detail="Admin access required for CSV export.")

        usage_data = await _build_usage_section(
            user, request, month=clean_month, is_admin=is_admin
        )

        if clean_fmt == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(["month", "email", "total_tokens", "cost_usd", "calls"])
            app_info = usage_data.get("app") or {}
            by_user = app_info.get("by_user") or []
            for row in by_user:
                writer.writerow(
                    sanitize_csv_row(
                        [
                            clean_month,
                            row.get("email") or "",
                            int(row.get("total_tokens") or 0),
                            round(float(row.get("cost_usd") or 0.0), 6),
                            int(row.get("calls") or 0),
                        ]
                    )
                )
            return Response(
                content=buf.getvalue(),
                media_type="text/csv; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="{app_key}-usage-{clean_month}.csv"',
                    "Cache-Control": "no-store",
                },
            )

        return JSONResponse(
            content={
                "supported": usage_data["supported"],
                "month": usage_data["month"],
                "me": usage_data["me"],
                "app": usage_data["app"],
                "limits": usage_data["limits"],
            },
            headers={"Cache-Control": "no-store"},
        )

    usage_paths = ["/api/usage"]
    for alias in _normalize_path_aliases(usage_aliases):
        if alias not in usage_paths:
            usage_paths.append(alias)
    for usage_path in usage_paths:
        app.add_api_route(usage_path, get_usage_summary, methods=["GET"])


__all__ = [
    "TurnPrepResult",
    "make_current_user_dependency",
    "register_advisor_routes",
    "register_auth_routes",
    "register_settings_routes",
    "register_shell_routes",
]
