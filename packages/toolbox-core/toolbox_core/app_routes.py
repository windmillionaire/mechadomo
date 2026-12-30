"""Reusable FastAPI route registration helpers for Personal Toolbox apps.

Eliminates repeated shell, authentication, bootstrap, and AI advisor streaming/proposal
endpoint boilerplate across apps so bug fixes and security hardening land in one place.
"""

from __future__ import annotations

import hashlib
import inspect
import json
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable, Mapping
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
)
from toolbox_core.auth import (
    AuthError,
    TokenSigner,
    healthz_response,
    is_dev_bypass_allowed,
    verify_google_id_token,
)
from toolbox_core.bootstrap import build_bootstrap_payload, register_bootstrap_routes
from toolbox_core.config import check_usage_budget, touch_activity
from toolbox_core.proposals import (
    ProposalError,
    ProposalRegistry,
    ProposalUndoExpiredError,
    normalize_proposal,
)
from toolbox_core.ui import (
    get_ui_version_hash,
    manifest_response,
    mount_app_static,
    mount_toolbox_ui,
    sw_response,
    toolbox_ui_head_tags,
)

_HEAD_MARKERS: tuple[str, ...] = ("<!-- TOOLBOX_UI_HEAD -->", "<!-- toolbox:ui-head -->")
_OPTIONAL_BODY = Body(default=None)


def _invoke_cb(fn: Callable[..., Any], *args: Any) -> Any:
    """Invoke a callback passing only as many positional arguments as its signature accepts."""
    sig = inspect.signature(fn)
    params = list(sig.parameters.values())
    if any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params):
        return fn(*args)
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    return fn(*args[: len(positional)])


async def _maybe_await(val: Any) -> Any:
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
    if callable(suite_builder):
        return dict(_invoke_cb(suite_builder, user, request))
    if hasattr(settings, "suite_payload"):
        return dict(settings.suite_payload(str(user["email"]), str(user["role"])))
    return None


def make_current_user_dependency(
    settings: Any,
    signer: TokenSigner,
    *,
    on_authenticated: Callable[[dict[str, Any]], Any] | None = None,
) -> Callable[[Request, Response], dict[str, Any]]:
    """Build a standard FastAPI ``current_user`` dependency backed by signed cookies and dev-bypass."""

    def current_user(request: Request, response: Response) -> dict[str, Any]:
        claims = signer.read_session_from_request(request)
        if claims:
            email = str(claims.get("email") or "").strip().lower()
            role = _role_for_email(settings, email)
            if role:
                touch_activity(settings.activity_file, data_dir=settings.data_dir)
                user: dict[str, Any] = {
                    "email": email,
                    "name": str(claims.get("name") or email.split("@")[0]),
                    "role": role,
                }
                if claims.get("uid"):
                    user["uid"] = str(claims["uid"])
                if on_authenticated is not None:
                    enriched = on_authenticated(user)
                    if isinstance(enriched, Mapping):
                        user = dict(enriched)
                return user
            signer.clear_session_cookie(response, secure=settings.secure_cookies)

        if is_dev_bypass_allowed(settings.dev_bypass_email, settings.secure_cookies, request=request):
            email = str(settings.dev_bypass_email).strip().lower()
            role = _role_for_email(settings, email) or "admin"
            touch_activity(settings.activity_file, data_dir=settings.data_dir)
            user = {
                "email": email,
                "name": email.split("@")[0],
                "role": role,
            }
            if on_authenticated is not None:
                enriched = on_authenticated(user)
                if isinstance(enriched, Mapping):
                    user = dict(enriched)
            return user

        raise HTTPException(status_code=401, detail="Sign in required.")

    return current_user


def register_shell_routes(
    app: FastAPI,
    *,
    settings: Any,
    static_dir: Path | str,
    include_advisor: bool = True,
    extra_precache: list[str] | None = None,
    extra_sw_routes_js: str = "",
    auto_precache_static: bool = True,
    html_transform: Callable[[str, Callable[[str], str]], str] | None = None,
    ui_prefix: str = "/_toolbox/ui",
    static_prefix: str = "/static",
    extra_imports: Mapping[str, str] | None = None,
) -> Callable[[str], str]:
    """Mount shared UI chassis, content-hashed static files, ``/healthz``, ``/``, ``/manifest.json``, and ``/sw.js``.

    Returns the ``static_url(filename)`` helper (also stored on ``app.state.static_url``).
    """
    static_root = Path(static_dir).expanduser().resolve()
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
        import_map = json.dumps({"imports": imports_map}, separators=(",", ":"))
        head_block = f'{head_tags}\n  <script type="importmap">{import_map}</script>'

        rendered = (static_root / "index.html").read_text(encoding="utf-8")
        for marker in _HEAD_MARKERS:
            if marker in rendered:
                rendered = rendered.replace(marker, head_block)
                break
        rendered = rendered.replace(
            f'href="{static_prefix.rstrip("/")}/styles.css"',
            f'href="{static_url("styles.css")}"',
        )
        rendered = rendered.replace(
            f'src="{static_prefix.rstrip("/")}/app.js"',
            f'src="{static_url("app.js")}"',
        )
        if html_transform is not None:
            rendered = html_transform(rendered, static_url)
        return HTMLResponse(content=rendered, headers={"Cache-Control": "no-store"})

    @app.get("/manifest.json")
    def manifest_file() -> Response:
        return manifest_response(static_root / "manifest.json", static_url=static_url)

    @app.get("/sw.js")
    def service_worker_file() -> Response:
        base_precache = list(extra_precache) if extra_precache is not None else ["/", "/manifest.json"]
        return sw_response(
            settings.app_key,
            app_static_dir=static_root,
            extra_precache=base_precache,
            extra_routes_js=extra_sw_routes_js,
            prefix=ui_prefix,
            static_prefix=static_prefix,
            static_url=static_url,
            auto_precache_static=auto_precache_static,
        )

    return static_url


class _GoogleAuthPayload(BaseModel):
    credential: str


class _DevLoginPayload(BaseModel):
    email: str = ""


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
    on_login: Callable[[dict[str, Any]], Any] | None = None,
    also_auth_me: bool = False,
    include_dev_login: bool = True,
    root_dir: Path | str | None = None,
) -> None:
    """Register ``/api/public-config``, ``/api/auth/{google,dev,logout}``, and ``/api/bootstrap`` + ``/api/me``."""
    verifier = google_verifier or verify_google_id_token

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
        also_auth_me=also_auth_me,
        allowlist_file=settings.allowlist_file,
        wake_origin=settings.wake_origin,
        base_domain=settings.base_domain,
        root_dir=root_dir,
    )

    def _build_login_payload(user: dict[str, Any], request: Request) -> dict[str, Any]:
        resolved_caps = (
            dict(_invoke_cb(capabilities, user, request) or {})
            if callable(capabilities)
            else (dict(capabilities) if capabilities is not None else {})
        )
        resolved_extra = (
            dict(_invoke_cb(extra_builder, user, request) or {})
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
        )

    @app.get("/api/public-config")
    def public_config(request: Request) -> dict[str, Any]:
        return {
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

    @app.post("/api/auth/google")
    def auth_google(body: _GoogleAuthPayload, request: Request, response: Response) -> dict[str, Any]:
        try:
            profile = verifier(body.credential, settings.google_oauth_client_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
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
            updated = on_login(user)
            if isinstance(updated, Mapping):
                user = dict(updated)
        uid = str(user.get("uid") or user.get("id") or email)
        token = signer.sign_session(uid, email, role, name=name)
        signer.set_session_cookie(response, token, secure=settings.secure_cookies)
        touch_activity(settings.activity_file, data_dir=settings.data_dir)
        return _build_login_payload(user, request)

    if include_dev_login:

        @app.post("/api/auth/dev")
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
                updated = on_login(user)
                if isinstance(updated, Mapping):
                    user = dict(updated)
            uid = str(user.get("uid") or user.get("id") or email)
            token = signer.sign_session(uid, email, role, name=name)
            signer.set_session_cookie(response, token, secure=settings.secure_cookies)
            touch_activity(settings.activity_file, data_dir=settings.data_dir)
            return _build_login_payload(user, request)

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        signer.clear_session_cookie(response, secure=settings.secure_cookies)
        return {"ok": True}


class _ThreadCreatePayload(BaseModel):
    title: str = ""


class _AdvisorCancelPayload(BaseModel):
    thread_id: str = ""


class _AdvisorStreamPayload(BaseModel):
    message: str = Field(min_length=1, max_length=32000)
    thread_id: str = ""
    model: str = ""
    effort: str = ""
    active_tab: str = ""
    today: str = ""


class _ApplyProposalPayload(BaseModel):
    proposal: dict[str, Any] | None = None
    proposal_id: str = ""
    id: str = ""
    action: str = ""
    title: str = ""
    summary: str = ""
    payload: dict[str, Any] | None = None


class _BatchApplyProposalsPayload(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)


class _DismissProposalsPayload(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


class _UndoProposalPayload(BaseModel):
    proposal: dict[str, Any] | None = None
    proposal_id: str = ""


def register_advisor_routes(
    app: FastAPI,
    *,
    settings: Any,
    get_current_user: Callable[..., Any],
    runner: Any,
    proposal_registry: ProposalRegistry,
    store: Any = None,
    system_prompt_builder: Callable[..., str] | None = None,
    proposal_context_builder: Callable[[dict[str, Any]], Any] | None = None,
    prepare_turn: Callable[..., Any] | None = None,
    enrich_proposals: Callable[..., Any] | None = None,
    default_thread_title: str = "AI Advisor",
    get_monthly_usage: Callable[[str | None], Mapping[str, Any]] | None = None,
    record_usage: Callable[..., Any] | None = None,
    max_proposal_cache: int = 256,
    prefix: str = "/api/advisor",
) -> APIRouter:
    """Register standard AI Advisor streaming, cancel, thread, and proposal apply/batch/dismiss/undo routes."""
    router = APIRouter(prefix=prefix)
    user_dep = Depends(get_current_user)
    proposal_cache: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()

    has_threads = store is not None and hasattr(store, "list_threads") and hasattr(store, "get_or_create_thread")
    has_store_proposals = (
        store is not None
        and hasattr(store, "find_advisor_proposal")
        and hasattr(store, "replace_advisor_proposal")
    )

    def _remember_proposal(user_email: str, proposal: dict[str, Any]) -> None:
        pid = str(proposal.get("id") or "").strip()
        if not pid:
            return
        if has_store_proposals:
            store.replace_advisor_proposal(user_email, pid, proposal)
        key = (user_email, pid)
        proposal_cache[key] = dict(proposal)
        proposal_cache.move_to_end(key)
        while len(proposal_cache) > max_proposal_cache:
            proposal_cache.popitem(last=False)

    def _load_proposal(user_email: str, proposal_id: str) -> dict[str, Any] | None:
        pid = (proposal_id or "").strip()
        if not pid:
            return None
        if has_store_proposals:
            found = store.find_advisor_proposal(user_email, pid)
            if found is not None:
                return found[1] if isinstance(found, tuple) else found
        key = (user_email, pid)
        cached = proposal_cache.get(key)
        if cached is not None:
            proposal_cache.move_to_end(key)
            return dict(cached)
        return None

    def _proposal_ctx(user: dict[str, Any]) -> Any:
        if proposal_context_builder is not None:
            return proposal_context_builder(user)
        return {"user_email": user["email"], "user_role": user.get("role", "member")}

    def _workspace_dir_for(user_email: str) -> Path:
        if hasattr(settings, "user_workspace_dir"):
            return Path(settings.user_workspace_dir(user_email))
        ws_slug = hashlib.sha256(user_email.encode("utf-8")).hexdigest()[:16]
        ws_dir = Path(settings.data_dir) / "advisor-workspaces" / ws_slug
        ws_dir.mkdir(parents=True, exist_ok=True)
        return ws_dir

    if has_threads:

        @router.get("/threads")
        def list_threads(user: dict[str, Any] = user_dep) -> dict[str, Any]:
            return {"ok": True, "threads": store.list_threads(user["email"])}

        @router.post("/threads")
        def create_thread(
            body: _ThreadCreatePayload | None = _OPTIONAL_BODY,
            user: dict[str, Any] = user_dep,
        ) -> dict[str, Any]:
            title = (body.title.strip() if body is not None else "") or default_thread_title
            return {"ok": True, "thread": store.create_thread(user["email"], title=title)}

        @router.delete("/threads/{thread_id}")
        def delete_thread(thread_id: str, user: dict[str, Any] = user_dep) -> dict[str, Any]:
            if not store.delete_thread(user["email"], thread_id):
                raise HTTPException(status_code=404, detail="Thread not found.")
            return {"ok": True, "deleted": True}

        @router.get("/threads/{thread_id}/messages")
        def list_messages(thread_id: str, user: dict[str, Any] = user_dep) -> dict[str, Any]:
            thread = store.get_or_create_thread(user["email"], thread_id)
            if thread["id"] != thread_id:
                raise HTTPException(status_code=404, detail="Thread not found.")
            msgs = store.list_messages(user["email"], thread_id)
            for msg in msgs:
                for prop in msg.get("proposals") or []:
                    if isinstance(prop, dict):
                        _remember_proposal(user["email"], prop)
            return {"ok": True, "thread": thread, "messages": msgs}

    @router.post("/cancel")
    async def cancel_advisor(
        body: _AdvisorCancelPayload | None = _OPTIONAL_BODY,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        thread_id = body.thread_id.strip() if body is not None else ""
        scope_id = thread_id or f"{user['email']}:advisor"
        cancelled = await runner.cancel(scope_id) if hasattr(runner, "cancel") else False
        return {"ok": True, "cancelled": bool(cancelled)}

    @router.post("/stream")
    async def stream_advisor(
        body: _AdvisorStreamPayload,
        user: dict[str, Any] = user_dep,
    ) -> StreamingResponse:
        if get_monthly_usage is not None:
            check_usage_budget(settings, user, get_monthly_usage)

        msg_text = body.message.strip()
        if not msg_text:
            raise HTTPException(status_code=400, detail="Message is required.")

        thread: dict[str, Any] | None = None
        prior_msgs: list[dict[str, Any]] = []
        user_msg: dict[str, Any] | None = None
        if has_threads:
            thread = store.get_or_create_thread(user["email"], body.thread_id or None)
            thread_id = str(thread["id"])
            prior_msgs = list(store.list_messages(user["email"], thread_id))
            user_msg = store.append_message(user["email"], thread_id, role="user", content=msg_text)
            scope_id = thread_id
        else:
            thread_id = body.thread_id.strip()
            scope_id = thread_id or f"{user['email']}:advisor"

        workspace_dir = _workspace_dir_for(user["email"])
        prompt_text = msg_text
        if system_prompt_builder is not None:
            sys_prompt = str(_invoke_cb(system_prompt_builder, user, body) or "").strip()
            if sys_prompt:
                prompt_text = f"{sys_prompt}\n\nUser: {msg_text}"

        if prepare_turn is not None:
            prep = await _maybe_await(
                _invoke_cb(prepare_turn, user, body, workspace_dir, thread)
            )
            if isinstance(prep, str) and prep.strip():
                prompt_text = prep

        role = str(user.get("role") or "member")
        if body.model.strip():
            model = body.model.strip()
        elif hasattr(settings, "resolve_auto_model"):
            model = settings.resolve_auto_model(role, "chat")
        else:
            model = "gemini-helium-medium"

        effort = body.effort.strip() or (
            getattr(settings, "admin_default_effort", "high")
            if role == "admin"
            else getattr(settings, "member_default_effort", "high")
        )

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
                    "user_id": user["email"],
                    "user_role": role,
                    "workspace_dir": workspace_dir,
                    "model": model,
                }
                if effort:
                    stream_kwargs["effort"] = effort
                if thread is not None and thread.get("conversation_id"):
                    stream_kwargs["conversation_id"] = str(thread["conversation_id"])
                if body.active_tab:
                    stream_kwargs["active_tab"] = body.active_tab
                if has_threads and isinstance(runner, ToolboxAgentRunner):
                    stream_kwargs["fallback_prompt"] = _build_recovery_prompt

                async for ev in runner.stream_turn(**stream_kwargs):
                    ev_type = ev.get("type")
                    if ev_type == "proposals":
                        for prop in ev.get("items") or []:
                            if isinstance(prop, dict):
                                _remember_proposal(user["email"], prop)
                        yield format_sse_event(ev)
                    elif ev_type == "done":
                        if has_threads and ev.get("conversation_id") and hasattr(store, "update_thread_conversation_id"):
                            store.update_thread_conversation_id(
                                user["email"],
                                thread_id,
                                str(ev["conversation_id"]),
                            )
                        raw_props = list(ev.get("proposals") or [])
                        if raw_props and enrich_proposals is not None:
                            enriched = await _maybe_await(_invoke_cb(enrich_proposals, raw_props, user))
                            final_props = list(enriched) if enriched is not None else raw_props
                        else:
                            final_props = raw_props
                        for prop in final_props:
                            if isinstance(prop, dict):
                                _remember_proposal(user["email"], prop)

                        clean_text = str(ev.get("clean_text") or ev.get("text") or "")
                        steps = list(ev.get("steps") or [])
                        used_model = str(ev.get("model") or model)
                        usage = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}

                        saved_msg = None
                        if has_threads:
                            saved_msg = store.append_message(
                                user["email"],
                                thread_id,
                                role="assistant",
                                content=clean_text,
                                proposals=final_props,
                                tool_trace=steps,
                                model=used_model,
                                usage=usage,
                            )
                        if usage and record_usage is not None:
                            await _maybe_await(_invoke_cb(record_usage, user, used_model, usage))

                        done_ev: dict[str, Any] = {
                            **ev,
                            "clean_text": clean_text,
                            "proposals": final_props,
                        }
                        if has_threads:
                            done_ev["thread"] = store.get_or_create_thread(user["email"], thread_id)
                            done_ev["message"] = saved_msg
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

    @router.post("/apply-proposal")
    @router.post("/proposals/apply")
    def apply_proposal(
        body: _ApplyProposalPayload,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        lookup_id = (
            body.proposal_id
            or body.id
            or (str(body.proposal.get("id") or "") if isinstance(body.proposal, dict) else "")
        ).strip()
        stored = _load_proposal(user["email"], lookup_id) if lookup_id else None
        if stored is not None:
            envelope = stored
        elif isinstance(body.proposal, dict):
            try:
                envelope = normalize_proposal(body.proposal)
            except ProposalError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        else:
            raw: dict[str, Any] = {"action": body.action.strip(), "payload": body.payload or {}}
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

        try:
            res = proposal_registry.apply_one(envelope, context=_proposal_ctx(user), raise_on_error=True)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        applied_prop = res["proposal"]
        _remember_proposal(user["email"], applied_prop)
        extra_data = dict(res.get("data") or {})
        return {
            "ok": True,
            "action": applied_prop["action"],
            "proposal": applied_prop,
            "summary": res.get("summary", ""),
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or []),
            **extra_data,
        }

    @router.post("/proposals/batch-apply")
    def batch_apply_proposals(
        body: _BatchApplyProposalsPayload,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        targets: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for pid in body.proposal_ids:
            clean_pid = str(pid or "").strip()
            if not clean_pid or clean_pid in seen_ids:
                continue
            found = _load_proposal(user["email"], clean_pid)
            if found is not None:
                targets.append(found)
                seen_ids.add(clean_pid)
        for raw_prop in body.proposals:
            if not isinstance(raw_prop, dict):
                continue
            pid = str(raw_prop.get("id") or "").strip()
            if pid and pid in seen_ids:
                continue
            stored = _load_proposal(user["email"], pid) if pid else None
            targets.append(stored if stored is not None else raw_prop)
            if pid:
                seen_ids.add(pid)
        if not targets:
            raise HTTPException(status_code=400, detail="No proposals provided to apply.")

        batch_res = proposal_registry.apply_batch(targets, context=_proposal_ctx(user))
        for prop in batch_res.get("applied") or []:
            if isinstance(prop, dict):
                _remember_proposal(user["email"], prop)
        for prop in batch_res.get("failed") or []:
            if isinstance(prop, dict) and prop.get("id"):
                _remember_proposal(user["email"], prop)
        return batch_res

    @router.post("/proposals/dismiss")
    def dismiss_proposals(
        body: _DismissProposalsPayload,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
        if body.proposal_id.strip():
            ids.insert(0, body.proposal_id.strip())
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")
        dismissed: list[dict[str, Any]] = []
        for pid in ids:
            stored = _load_proposal(user["email"], pid)
            if stored is None or stored.get("status") != "pending":
                continue
            res = proposal_registry.dismiss_one(stored, reason=body.reason)
            updated = res["proposal"]
            _remember_proposal(user["email"], updated)
            dismissed.append(updated)
        return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}

    def _run_undo(envelope: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
        try:
            res = proposal_registry.undo_applied(envelope, context=_proposal_ctx(user))
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        updated = res["proposal"]
        _remember_proposal(user["email"], updated)
        return {
            "ok": True,
            "proposal": updated,
            "summary": res.get("summary", ""),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
        }

    @router.post("/proposals/undo")
    def undo_proposal_body(
        body: _UndoProposalPayload,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        lookup_id = (
            body.proposal_id
            or (str(body.proposal.get("id") or "") if isinstance(body.proposal, dict) else "")
        ).strip()
        stored = _load_proposal(user["email"], lookup_id) if lookup_id else None
        if stored is not None:
            return _run_undo(stored, user)
        if isinstance(body.proposal, dict):
            return _run_undo(body.proposal, user)
        raise HTTPException(status_code=404, detail="Proposal not found.")

    @router.post("/proposals/{proposal_id}/undo")
    def undo_proposal_by_id(
        proposal_id: str,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        stored = _load_proposal(user["email"], proposal_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        return _run_undo(stored, user)

    app.include_router(router)
    return router


__all__ = [
    "make_current_user_dependency",
    "register_advisor_routes",
    "register_auth_routes",
    "register_shell_routes",
]
