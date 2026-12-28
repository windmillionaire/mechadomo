"""FastAPI entrypoint for Picks (backed by toolbox_core)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from toolbox_core.auth import (
    AuthError,
    TokenSigner,
    healthz_response,
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
    verify_google_id_token,
)
from toolbox_core.config import touch_activity
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.runtime import detect_git_release, init_sentry

from app.agent_runner import DockerAgyRunner
from app.config import Settings, load_settings
from app.csv_io import export_csv_text, import_csv_text
from app.db import VALID_MEDIA, VALID_RATINGS, VALID_STATUSES, PicksDB
from app.picks_ai import (
    deal_recommendations,
    explain_pick_deep_look,
    research_library_item,
    research_library_item_preview,
)
from app.prompts import write_workspace_context
from app.sync_hooks import ExternalSyncManager

STATIC_DIR = Path(__file__).resolve().parent / "static"


class GoogleAuthPayload(BaseModel):
    credential: str


class UpsertLibraryPayload(BaseModel):
    medium: str
    title: str
    creator: str = ""
    translator: str = ""
    release_year: int | str | None = None
    genres: list[str] | str = Field(default_factory=list)
    subgenre: str = ""
    description: str = ""
    cover_url: str = ""
    trailer_url: str = ""
    runtime_or_pages: str = ""
    status: str = "want"
    rating: str = ""
    pass_reason: str = ""
    notes: str = ""
    source: str = "manual"
    item_id: str | None = None


class PatchLibraryPayload(BaseModel):
    title: str | None = None
    creator: str | None = None
    translator: str | None = None
    release_year: int | str | None = None
    genres: list[str] | str | None = None
    subgenre: str | None = None
    description: str | None = None
    cover_url: str | None = None
    trailer_url: str | None = None
    runtime_or_pages: str | None = None
    status: str | None = None
    rating: str | None = None
    pass_reason: str | None = None
    notes: str | None = None


class QuickAddPayload(BaseModel):
    medium: str = "book"
    title: str
    status: str = "want"
    rating: str = ""
    verify_external: bool = True


class CsvImportPayload(BaseModel):
    medium: str
    csv_text: str


class ExploreStartPayload(BaseModel):
    medium: str = "book"
    genre: str = ""
    query: str = ""
    surprise: bool = False
    refiners: dict[str, Any] = Field(default_factory=dict)
    verify_external: bool = True


class ExploreRefinePayload(BaseModel):
    trail_id: str
    parent_step_id: str = ""
    label: str = ""
    steer_prompt: str = ""
    anchor_title: str = ""
    anchor_creator: str = ""
    reroll: bool = False
    refiners: dict[str, Any] = Field(default_factory=dict)
    verify_external: bool = True


class DeepLookPayload(BaseModel):
    medium: str
    title: str
    creator: str = ""
    release_year: int | None = None
    description: str = ""


class TasteNotesPayload(BaseModel):
    medium: str
    notes: str = ""


class PullSyncPayload(BaseModel):
    full: bool = False


class CreateThreadPayload(BaseModel):
    medium: str = "book"
    title: str = "Curator Chat"


class AdvisorChatPayload(BaseModel):
    message: str
    medium: str = "book"
    trail_id: str = ""


class ApplyProposalPayload(BaseModel):
    action: str
    payload: dict[str, Any] = Field(default_factory=dict)


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app(
    *,
    settings: Settings | None = None,
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
    sync_debounce_seconds: float = 5.0,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()
    db = PicksDB(cfg.db_path)
    sync_mgr = ExternalSyncManager(cfg.data_dir, db, debounce_seconds=sync_debounce_seconds)
    runner = DockerAgyRunner(cfg)

    if cfg.sentry_backend_dsn:
        init_sentry(
            cfg.sentry_backend_dsn,
            environment=cfg.sentry_environment,
            release=detect_git_release(cfg.app_key, Path(__file__).resolve().parents[1]),
        )

    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=f"{cfg.app_key}_session",
        salt=f"{cfg.app_key}-session-v1",
    )
    verifier = google_verifier or verify_google_id_token

    app = FastAPI(title=cfg.app_name, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    install_origin_csrf_middleware(
        app,
        get_allowed_origins=[cfg.origin],
        exempt_prefixes=("/healthz",),
    )

    def current_user(request: Request, response: Response) -> dict[str, str]:
        claims = signer.read_session_from_request(request)
        if claims:
            role = cfg.role_for_email(claims["email"])
            if role:
                touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
                return {
                    "email": claims["email"],
                    "name": str(claims.get("name") or claims["email"].split("@")[0]),
                    "role": role,
                }
            signer.clear_session_cookie(response, secure=cfg.secure_cookies)

        if is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies):
            email = cfg.dev_bypass_email
            role = cfg.role_for_email(email) or "admin"
            touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
            return {"email": email, "name": email.split("@")[0], "role": role}

        raise HTTPException(status_code=401, detail="Sign in required.")

    # ── Static & Health ───────────────────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return healthz_response(cfg.app_key, cfg.wake_origin)

    @app.get("/")
    def index_page() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "index.html",
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/manifest.json")
    def manifest_file() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js")
    def service_worker_file() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "sw.js",
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    # ── Auth ──────────────────────────────────────────────────────────────────

    @app.get("/api/public-config")
    def public_config() -> dict[str, Any]:
        return {
            "app_key": cfg.app_key,
            "app_name": cfg.app_name,
            "tagline": cfg.tagline,
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "dev_bypass_active": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies),
        }

    @app.post("/api/auth/google")
    def auth_google(body: GoogleAuthPayload, response: Response) -> dict[str, Any]:
        try:
            profile = verifier(body.credential, cfg.google_oauth_client_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        role = cfg.role_for_email(profile["email"])
        if not role:
            raise HTTPException(status_code=403, detail="This Google account is not on the allowlist.")

        token = signer.sign_session(
            profile["email"],
            profile["email"],
            role,
            name=profile.get("name") or profile["email"].split("@")[0],
        )
        signer.set_session_cookie(response, token, secure=cfg.secure_cookies)
        return {
            "user": {"email": profile["email"], "name": profile["name"], "role": role},
            "suite": cfg.suite_payload(profile["email"], role),
            "capabilities": {
                "tmdb_configured": cfg.tmdb_configured,
                "gemini_configured": bool(cfg.gemini_api_key),
                "admin_subscription_active": role == "admin" and cfg.admin_auth_mode != "api_key",
            },
        }

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        signer.clear_session_cookie(response, secure=cfg.secure_cookies)
        return {"ok": True}

    @app.get("/api/me")
    def api_me(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        return {
            "user": user,
            "suite": cfg.suite_payload(user["email"], user["role"]),
            "capabilities": {
                "tmdb_configured": cfg.tmdb_configured,
                "gemini_configured": bool(cfg.gemini_api_key),
                "admin_subscription_active": user["role"] == "admin" and cfg.admin_auth_mode != "api_key",
            },
            "sync": sync_mgr.get_status(user["email"]),
        }

    # ── Library & Shelf ───────────────────────────────────────────────────────

    @app.get("/api/library")
    def list_library(
        medium: str | None = Query(default=None),
        status: str | None = Query(default=None),
        rating: str | None = Query(default=None),
        genre: str | None = Query(default=None),
        search: str = Query(default=""),
        limit: int = Query(default=200, ge=1, le=2000),
        offset: int = Query(default=0, ge=0),
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        items, total = db.list_items(
            user["email"],
            medium=medium,
            status=status,
            rating=rating,
            genre=genre,
            search=search,
            limit=limit,
            offset=offset,
        )
        genres = db.count_genres(
            user["email"],
            medium=medium,
            status=status,
            rating=rating,
            search=search,
        )
        return {"items": items, "total": total, "genres": genres}

    @app.post("/api/library")
    def upsert_library(
        body: UpsertLibraryPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if body.medium not in VALID_MEDIA:
            raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
        if body.status not in VALID_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid status.")
        if body.rating and body.rating not in VALID_RATINGS:
            raise HTTPException(status_code=400, detail="Rating must be Great, Good, Meh, or Bad.")
        hook_active = sync_mgr.hook_path.is_file()
        # Write-back strictly on consumed (Read/Watched) items!
        queue_writeback = hook_active and body.status == "consumed"
        try:
            item, created = db.upsert_item(
                user["email"],
                medium=body.medium,
                title=body.title,
                creator=body.creator,
                translator=body.translator,
                release_year=body.release_year,
                genres=body.genres,
                subgenre=body.subgenre,
                description=body.description,
                cover_url=body.cover_url,
                trailer_url=body.trailer_url,
                runtime_or_pages=body.runtime_or_pages,
                status=body.status,
                rating=body.rating,
                pass_reason=body.pass_reason,
                notes=body.notes,
                source=body.source,
                mark_consumed_sync_pending=queue_writeback,
                item_id=body.item_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if queue_writeback:
            sync_mgr.schedule_push(user["email"])
        return {"item": item, "created": created, "sync_queued": queue_writeback}

    @app.post("/api/library/quick-add")
    async def quick_add_library(
        body: QuickAddPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if body.medium not in VALID_MEDIA:
            raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
        clean_title = " ".join(body.title.split())
        if not clean_title:
            raise HTTPException(status_code=400, detail="Title is required.")
        status = body.status if body.status in ("want", "consumed") else "want"
        rating = body.rating.strip() if status == "consumed" else ""
        if rating and rating not in VALID_RATINGS:
            raise HTTPException(status_code=400, detail="Rating must be Great, Good, Meh, or Bad.")

        use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        researched = await asyncio.to_thread(
            research_library_item,
            cfg,
            medium=body.medium,
            title=clean_title,
            use_admin_subscription=use_admin_sub,
            user_id=user["email"],
            verify_external=body.verify_external,
        )

        hook_active = sync_mgr.hook_path.is_file()
        try:
            item, created = db.upsert_item(
                user["email"],
                medium=body.medium,
                title=researched["title"],
                creator=researched.get("creator", ""),
                translator=researched.get("translator", ""),
                release_year=researched.get("release_year"),
                genres=researched.get("genres") or [],
                subgenre=researched.get("subgenre", ""),
                description=researched.get("description", ""),
                cover_url=researched.get("cover_url", ""),
                trailer_url=researched.get("trailer_url", ""),
                runtime_or_pages=researched.get("runtime_or_pages", ""),
                status=status,
                rating=rating,
                source="manual",
                mark_sync_pending=hook_active,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if hook_active:
            sync_mgr.schedule_push(user["email"])
        return {
            "item": item,
            "created": created,
            "sync_queued": hook_active,
            "researched": {
                "model_used": researched.get("model_used", ""),
                "auth_mode": researched.get("auth_mode", ""),
            },
        }

    @app.post("/api/library/research-preview")
    async def research_preview_library(
        medium: Annotated[str, Form()] = "",
        query: Annotated[str, Form()] = "",
        text: Annotated[str, Form()] = "",
        verify_external: Annotated[bool, Form()] = True,
        file: Annotated[UploadFile | None, File()] = None,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        raw_medium = medium.strip().lower()
        if raw_medium and raw_medium not in ("book", "movie", "auto"):
            raise HTTPException(status_code=400, detail="Medium must be 'book', 'movie', or 'auto'.")
        combined_query = " ".join((query or text or "").split())[:2000]
        media_bytes: bytes | None = None
        mime_type = ""
        filename = ""
        if file is not None and (file.filename or file.content_type):
            media_bytes = await file.read()
            mime_type = str(file.content_type or "")
            filename = str(file.filename or "")
            if not media_bytes and not combined_query:
                raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        if not combined_query and not media_bytes:
            raise HTTPException(
                status_code=400,
                detail="Provide a title, URL, text snippet, or cover/poster image to autofill.",
            )

        use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        try:
            researched = await asyncio.to_thread(
                research_library_item_preview,
                cfg,
                medium="" if raw_medium == "auto" else raw_medium,
                query=combined_query,
                media_bytes=media_bytes if media_bytes else None,
                mime_type=mime_type,
                filename=filename,
                use_admin_subscription=use_admin_sub,
                user_id=user["email"],
                verify_external=verify_external,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        resolved_medium = researched.get("medium") or ("movie" if raw_medium == "movie" else "book")
        return {
            "item": {
                "medium": resolved_medium,
                "title": researched.get("title", ""),
                "creator": researched.get("creator", ""),
                "translator": researched.get("translator", "") if resolved_medium == "book" else "",
                "release_year": researched.get("release_year"),
                "genres": researched.get("genres") or [],
                "subgenre": researched.get("subgenre", ""),
                "description": researched.get("description", ""),
                "cover_url": researched.get("cover_url", ""),
                "trailer_url": researched.get("trailer_url", "") if resolved_medium == "movie" else "",
                "runtime_or_pages": researched.get("runtime_or_pages", ""),
                "verified": bool(researched.get("verified", False)),
            },
            "researched": {
                "model_used": researched.get("model_used", ""),
                "auth_mode": researched.get("auth_mode", ""),
            },
        }

    @app.patch("/api/library/{item_id}")
    def patch_library(
        item_id: str,
        body: PatchLibraryPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        updates = body.model_dump(exclude_unset=True)
        existing = db.get_item(user["email"], item_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Item not found.")
        next_status = updates.get("status", existing["status"])
        hook_active = sync_mgr.hook_path.is_file()
        queue_writeback = hook_active and next_status == "consumed"
        item = db.patch_item(
            user["email"],
            item_id,
            updates,
            mark_consumed_sync_pending=queue_writeback,
        )
        assert item is not None
        if queue_writeback:
            sync_mgr.schedule_push(user["email"])
        return {"item": item, "sync_queued": queue_writeback}

    @app.delete("/api/library/{item_id}")
    def delete_library(
        item_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, bool]:
        if not db.delete_item(user["email"], item_id):
            raise HTTPException(status_code=404, detail="Item not found.")
        return {"ok": True}

    @app.post("/api/library/import-csv")
    def import_library_csv(
        body: CsvImportPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if len(body.csv_text.encode("utf-8")) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="CSV exceeds 5 MB limit.")
        try:
            result = import_csv_text(db, user["email"], body.medium, body.csv_text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result

    @app.get("/api/export")
    def export_data(
        format: str = Query(default="json"),
        medium: str = Query(default="book"),
        user: dict[str, str] = Depends(current_user),
    ) -> Response:
        fmt = format.strip().lower()
        if fmt == "csv":
            if medium not in VALID_MEDIA:
                raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
            items, _ = db.list_items(user["email"], medium=medium, limit=2000)
            csv_str = export_csv_text(items, medium)
            return PlainTextResponse(
                csv_str,
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="picks-{medium}s.csv"'},
            )
        payload = db.export_user_data(user["email"])
        return JSONResponse(
            payload,
            headers={"Content-Disposition": 'attachment; filename="picks-export.json"'},
        )

    # ── Taste & Summary ───────────────────────────────────────────────────────

    @app.get("/api/taste")
    def get_taste(
        medium: str = Query(default="book"),
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if medium not in VALID_MEDIA:
            raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
        return {
            "taste": db.compute_taste_summary(user["email"], medium),
            "trails": db.list_trails(user["email"], medium=medium, limit=10),
            "sync": sync_mgr.get_status(user["email"]),
        }

    @app.put("/api/taste/notes")
    def save_taste_notes(
        body: TasteNotesPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if body.medium not in VALID_MEDIA:
            raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
        saved = db.set_taste_notes(user["email"], body.medium, body.notes)
        return {"medium": body.medium, "notes": saved}

    # ── Interactive Exploration Trails ────────────────────────────────────────

    @app.get("/api/trails")
    def list_trails(
        medium: str | None = Query(default=None),
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        return {"trails": db.list_trails(user["email"], medium=medium, limit=20)}

    @app.get("/api/trails/{trail_id}")
    def get_trail(
        trail_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        trail = db.get_trail(user["email"], trail_id)
        if not trail:
            raise HTTPException(status_code=404, detail="Trail not found.")
        for step in trail.get("steps") or []:
            for pick in step.get("picks") or []:
                match = db.find_matching_item(
                    user["email"],
                    trail["medium"],
                    title=str(pick.get("title") or ""),
                    creator=str(pick.get("creator") or ""),
                )
                if match:
                    pick["library_id"] = match["id"]
                    pick["library_status"] = match["status"]
                    pick["on_shelf"] = match["status"] == "want"
        return {"trail": trail}

    @app.delete("/api/trails/{trail_id}")
    def delete_trail(
        trail_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, bool]:
        if not db.delete_trail(user["email"], trail_id):
            raise HTTPException(status_code=404, detail="Trail not found.")
        return {"ok": True}

    @app.post("/api/explore/start")
    async def explore_start(
        body: ExploreStartPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if body.medium not in VALID_MEDIA:
            raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
        query = body.query.strip()
        genre = body.genre.strip()
        if body.surprise and not query:
            query = (
                "Surprise me with an unexpected, high-craft direction based on the edges of my Great favorites."
            )
        use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        deal = await asyncio.to_thread(
            deal_recommendations,
            cfg,
            db,
            user["email"],
            medium=body.medium,
            genre=genre,
            query=query,
            refiners=body.refiners,
            verify_external=body.verify_external,
            use_admin_subscription=use_admin_sub,
            user_id=user["email"],
        )
        trail = db.create_trail(
            user["email"],
            medium=body.medium,
            title=deal["trail_title"],
            seed_query=query,
            seed_genre=genre,
            refiners=body.refiners,
        )
        label = genre or ("Surprise Me" if body.surprise else (query[:42] or deal["trail_title"]))
        step = db.add_trail_step(
            user["email"],
            trail["id"],
            parent_step_id="",
            depth=0,
            label=label,
            steer_prompt=query,
            picks=deal["picks"],
            pivot_chips=deal["pivot_chips"],
            excluded_titles=[p["title"] for p in deal["picks"]],
            model_used=deal["model_used"],
        )
        full_trail = db.get_trail(user["email"], trail["id"])
        return {"trail": full_trail, "active_step": step}

    @app.post("/api/explore/refine")
    async def explore_refine(
        body: ExploreRefinePayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        trail = db.get_trail(user["email"], body.trail_id)
        if not trail:
            raise HTTPException(status_code=404, detail="Trail not found.")
        steps_by_id = {s["id"]: s for s in trail["steps"]}
        parent = steps_by_id.get(body.parent_step_id) or (trail["steps"][-1] if trail["steps"] else None)

        # Accumulate excluded titles across the whole trail so rerolls & branches stay fresh
        excluded: list[str] = []
        for s in trail["steps"]:
            for p in s.get("picks") or []:
                if p.get("title"):
                    excluded.append(str(p["title"]))
        if body.anchor_title:
            excluded.append(body.anchor_title)

        merged_refiners = dict(trail.get("refiners") or {})
        merged_refiners.update(body.refiners or {})
        steer_text = body.steer_prompt.strip()
        if body.reroll and parent and not steer_text:
            steer_text = parent.get("steer_prompt") or "Deal 4 fresh alternatives with the same vibe."

        # Build concise trail lineage summary for continuity
        lineage_labels: list[str] = []
        cur = parent
        while cur is not None:
            lineage_labels.append(cur["label"])
            cur = steps_by_id.get(cur.get("parent_step_id", ""))
        lineage_labels.reverse()
        lineage_context = " -> ".join(lineage_labels[-4:])
        combined_steer = f"Previous trail: {lineage_context}. Next step: {steer_text}" if lineage_context and steer_text else (steer_text or lineage_context)

        use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        deal = await asyncio.to_thread(
            deal_recommendations,
            cfg,
            db,
            user["email"],
            medium=trail["medium"],
            genre=trail.get("seed_genre", ""),
            query=trail.get("seed_query", ""),
            refiners=merged_refiners,
            anchor_title=body.anchor_title.strip(),
            anchor_creator=body.anchor_creator.strip(),
            steer_prompt=combined_steer,
            excluded_titles=excluded,
            verify_external=body.verify_external,
            use_admin_subscription=use_admin_sub,
            user_id=user["email"],
        )

        if body.reroll and parent:
            parent_id = parent.get("parent_step_id", "")
            depth = int(parent.get("depth") or 0)
            step_label = body.label.strip() or f"{parent['label']} (reroll)"
        else:
            parent_id = parent["id"] if parent else ""
            depth = (int(parent.get("depth") or 0) + 1) if parent else 0
            if body.label.strip():
                step_label = body.label.strip()
            elif body.anchor_title.strip():
                step_label = f"Like {body.anchor_title.strip()}"
            else:
                step_label = steer_text[:44] or "Refined"

        step = db.add_trail_step(
            user["email"],
            trail["id"],
            parent_step_id=parent_id,
            depth=depth,
            label=step_label,
            steer_prompt=steer_text,
            anchor_title=body.anchor_title.strip(),
            anchor_creator=body.anchor_creator.strip(),
            picks=deal["picks"],
            pivot_chips=deal["pivot_chips"],
            excluded_titles=list(dict.fromkeys([*excluded, *(p["title"] for p in deal["picks"])])),
            model_used=deal["model_used"],
        )
        full_trail = db.get_trail(user["email"], trail["id"])
        return {"trail": full_trail, "active_step": step}

    @app.post("/api/explore/deep-look")
    async def explore_deep_look(
        body: DeepLookPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if body.medium not in VALID_MEDIA:
            raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
        use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        info = await asyncio.to_thread(
            explain_pick_deep_look,
            cfg,
            db,
            user["email"],
            medium=body.medium,
            title=body.title,
            creator=body.creator,
            release_year=body.release_year,
            description=body.description,
            use_admin_subscription=use_admin_sub,
            user_id=user["email"],
        )
        return {"deep_look": info}

    # ── External Sync Connector Endpoints ─────────────────────────────────────

    @app.get("/api/sync/status")
    def sync_status(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        return {"sync": sync_mgr.get_status(user["email"])}

    @app.post("/api/sync/flush")
    async def sync_flush(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        result = await asyncio.to_thread(sync_mgr.flush_push, user["email"])
        return {"result": result, "sync": sync_mgr.get_status(user["email"])}

    @app.post("/api/sync/pull")
    async def sync_pull(
        body: PullSyncPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if body.full:
            result = sync_mgr.pull_now(user["email"], full=True, background=True)
        else:
            result = await asyncio.to_thread(sync_mgr.pull_now, user["email"], full=False)
        return {"result": result, "sync": sync_mgr.get_status(user["email"])}

    # ── AI Curator Split-Pane Advisor ─────────────────────────────────────────

    @app.get("/api/advisor/threads")
    def list_threads(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        return {"threads": db.list_advisor_threads(user["email"])}

    @app.post("/api/advisor/threads")
    def create_thread(
        body: CreateThreadPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        thread = db.create_advisor_thread(user["email"], medium=body.medium, title=body.title)
        return {"thread": thread}

    @app.get("/api/advisor/threads/{thread_id}")
    def get_thread(
        thread_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        thread = db.get_advisor_thread(user["email"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"thread": thread}

    @app.delete("/api/advisor/threads/{thread_id}")
    def delete_thread(
        thread_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, bool]:
        if not db.delete_advisor_thread(user["email"], thread_id):
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"ok": True}

    @app.post("/api/advisor/threads/{thread_id}/cancel")
    async def cancel_thread(
        thread_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, bool]:
        thread = db.get_advisor_thread(user["email"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found.")
        cancelled = await runner.cancel(thread_id)
        return {"ok": True, "cancelled": cancelled}

    @app.post("/api/advisor/threads/{thread_id}/chat")
    async def advisor_chat(
        thread_id: str,
        body: AdvisorChatPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> StreamingResponse:
        thread = db.get_advisor_thread(user["email"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found.")
        msg_text = body.message.strip()
        if not msg_text:
            raise HTTPException(status_code=400, detail="Message is required.")

        medium = body.medium if body.medium in VALID_MEDIA else thread.get("medium", "book")
        if thread["title"] == "Curator Chat":
            db.update_advisor_thread(user["email"], thread_id, title=msg_text[:60])
        db.append_advisor_message(thread_id, role="user", content=msg_text)

        workspace_dir = cfg.user_workspace_dir(user["email"])
        taste_summary = db.compute_taste_summary(user["email"], medium)
        active_trail = db.get_trail(user["email"], body.trail_id) if body.trail_id else None
        write_workspace_context(
            workspace_dir,
            data_dir=cfg.data_dir,
            medium=medium,
            taste_summary=taste_summary,
            active_trail=active_trail,
        )

        role = user["role"]
        model = cfg.resolve_auto_model(role, "chat")
        effort = cfg.admin_default_effort if role == "admin" else cfg.member_default_effort

        async def event_stream() -> AsyncIterator[str]:
            try:
                async for ev in runner.stream_turn(
                    user_id=user["email"],
                    user_role=role,
                    scope_id=thread_id,
                    workspace_dir=workspace_dir,
                    prompt=msg_text,
                    conversation_id=str(thread.get("conversation_id") or ""),
                    model=model,
                    effort=effort,
                ):
                    etype = ev.get("type")
                    if etype == "delta":
                        yield _sse("delta", {"text": ev["text"]})
                    elif etype == "proposal_building":
                        yield _sse("proposal_building", {"building": True})
                    elif etype == "step":
                        yield _sse("step", {"step": ev["step"]})
                    elif etype == "error":
                        yield _sse("error", {"message": ev["message"]})
                    elif etype == "done":
                        if ev.get("conversation_id"):
                            db.update_advisor_thread(
                                user["email"],
                                thread_id,
                                conversation_id=str(ev["conversation_id"]),
                            )
                        saved_msg = db.append_advisor_message(
                            thread_id,
                            role="assistant",
                            content=ev.get("clean_text") or "",
                            proposals=ev.get("proposals") or [],
                            steps=ev.get("steps") or [],
                            model_used=str(ev.get("model") or model),
                        )
                        yield _sse("done", {"message": saved_msg})
            except Exception as exc:
                yield _sse("error", {"message": str(exc)})

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/advisor/apply-proposal")
    def apply_proposal(
        body: ApplyProposalPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        action = body.action.strip()
        p = body.payload or {}
        if action in ("save_want", "log_consumed"):
            medium = str(p.get("medium") or "book")
            if medium not in VALID_MEDIA:
                medium = "book"
            status = "want" if action == "save_want" else "consumed"
            hook_active = sync_mgr.hook_path.is_file()
            queue_wb = hook_active and status == "consumed"
            item, created = db.upsert_item(
                user["email"],
                medium=medium,
                title=str(p.get("title") or ""),
                creator=str(p.get("creator") or ""),
                translator=str(p.get("translator") or ""),
                release_year=p.get("release_year"),
                genres=p.get("genres") or [],
                subgenre=str(p.get("subgenre") or ""),
                description=str(p.get("description") or ""),
                status=status,
                rating=str(p.get("rating") or ""),
                notes=str(p.get("notes") or ""),
                source="advisor",
                mark_consumed_sync_pending=queue_wb,
            )
            if queue_wb:
                sync_mgr.schedule_push(user["email"])
            return {"ok": True, "action": action, "item": item, "created": created}
        if action == "start_trail":
            return {"ok": True, "action": "start_trail", "payload": p}
        raise HTTPException(status_code=400, detail=f"Unsupported proposal action: {action}")

    return app


app = create_app()
