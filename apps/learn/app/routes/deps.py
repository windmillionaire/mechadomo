"""Shared FastAPI route dependencies and runtime helpers for Learn."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request, Response

from app import learn_ai
from app.agent_runner import LearnAgentRunner
from app.artifact_auth import LearnTokenSigner
from app.config import Settings
from app.db import Database
from app.domains import load_domains_catalog, merge_user_domains
from app.prompts import list_lesson_artifacts
from app.proposals import LearnProposalContext
from app.wikimedia import fetch_and_cache_wikimedia_media
from toolbox_core.app_routes import check_usage_budget
from toolbox_core.auth import is_dev_bypass_allowed
from toolbox_core.gemini_extract import DEFAULT_MAX_MEDIA_BYTES
from toolbox_core.memory import MemoryBridgeClient
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.uploads import parse_multipart_or_json

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_signer(request: Request) -> LearnTokenSigner:
    return request.app.state.signer


def get_runner(request: Request) -> LearnAgentRunner:
    return request.app.state.runner


def get_proposal_registry(request: Request) -> ProposalRegistry:
    return request.app.state.proposal_registry


def get_suite_prefs_db(request: Request) -> SuitePrefsDB:
    return request.app.state.suite_prefs_db


def get_memory_client(request: Request) -> MemoryBridgeClient:
    return request.app.state.memory_bridge_client


def overlay_lesson_memory_cards(
    mem_client: MemoryBridgeClient,
    user: dict[str, Any],
    bundle: dict[str, Any],
) -> dict[str, Any]:
    """Overlay Memory-backed flashcards onto a lesson bundle for inline saved-cue rendering."""
    if not mem_client.is_configured:
        bundle["cards"] = []
        return bundle
    origin = mem_client.resolve_public_origin()
    raw_cards = mem_client.list_source_cards(
        str(user["email"]),
        source_app="learn",
        source_id=str(bundle.get("id") or ""),
    )
    normalized: list[dict[str, Any]] = []
    for c in raw_cards:
        raw_ref = c.get("source_ref")
        sref = raw_ref if isinstance(raw_ref, dict) else {}
        media_url = str(c.get("front_media_url") or "")
        if media_url.startswith("/") and origin:
            media_url = f"{origin}{media_url}"
        normalized.append(
            {
                **c,
                "lesson_id": str(c.get("source_id") or bundle.get("id") or ""),
                "section_id": str(sref.get("section_id") or ""),
                "media_url": media_url,
                "memory_origin": origin,
            }
        )
    bundle["cards"] = normalized
    return bundle


def require_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.require_user(request, response)


def public_config_payload(cfg: Settings, *, request: Request | None = None) -> dict[str, Any]:
    dev_bypass = is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request)
    return {
        "google_oauth_client_id": cfg.google_oauth_client_id,
        "dev_bypass_enabled": dev_bypass,
        "dev_bypass_active": dev_bypass,
        "artifact_origin": cfg.artifact_origin,
        "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
        "sentry_environment": cfg.sentry_environment,
        "sentry_release": cfg.sentry_release,
    }


def check_usage_caps(cfg: Settings, db: Database, user: dict[str, Any]) -> None:
    def _usage_for_budget(email: str | None) -> dict[str, Any]:
        raw = db.get_monthly_usage(None if email is None else user["id"])
        return {
            "total_tokens": raw["total_tokens"],
            "cost_usd": raw["est_usd"],
        }

    check_usage_budget(cfg, user, _usage_for_budget)


def user_domains(cfg: Settings, db: Database, user_id: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    prefs = db.get_preferences(user_id)
    base = load_domains_catalog(cfg.data_dir)
    merged = merge_user_domains(
        base,
        pinned=prefs["pinned_domains"],
        hidden=prefs["hidden_domains"],
        custom_domains=prefs["custom_domains"],
    )
    return merged, prefs


def enrich_lesson_response(
    cfg: Settings,
    signer: LearnTokenSigner,
    user_id: str,
    bundle: dict[str, Any],
) -> dict[str, Any]:
    lesson_dir = cfg.lesson_dir(user_id, bundle["id"])
    bundle["artifacts"] = list_lesson_artifacts(lesson_dir)
    bundle["artifact_token"] = signer.sign_artifact_scope(user_id, bundle["id"])
    bundle["artifact_origin"] = cfg.artifact_origin
    return bundle


def safe_copy_tree_no_symlinks(src_root: Path, dst_root: Path) -> None:
    if not src_root.is_dir() or src_root.is_symlink():
        return
    resolved_src_root = src_root.resolve()
    for dirpath, dirnames, filenames in os.walk(src_root, followlinks=False):
        cur_dir = Path(dirpath)
        safe_dirs: list[str] = []
        for dname in dirnames:
            dpath = cur_dir / dname
            if dpath.is_symlink():
                continue
            try:
                if not dpath.resolve().is_relative_to(resolved_src_root):
                    continue
            except OSError:
                continue
            safe_dirs.append(dname)
        dirnames[:] = safe_dirs

        rel_dir = cur_dir.relative_to(src_root)
        out_dir = dst_root / rel_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        for fname in filenames:
            fpath = cur_dir / fname
            if fpath.is_symlink() or not fpath.is_file():
                continue
            try:
                resolved_file = fpath.resolve()
                if not resolved_file.is_relative_to(resolved_src_root):
                    continue
            except OSError:
                continue
            shutil.copy2(resolved_file, out_dir / fname)


def copy_lesson_assets(
    cfg: Settings,
    owner_uid: str,
    src_lesson_id: str,
    dst_uid: str,
    dst_lesson_id: str,
) -> None:
    src_dir = (cfg.users_dir / owner_uid / "lessons" / src_lesson_id).resolve()
    if not src_dir.is_dir():
        return
    dst_dir = cfg.lesson_dir(dst_uid, dst_lesson_id)
    src_media = src_dir / "media"
    if src_media.is_dir() and not src_media.is_symlink() and src_media.resolve().is_relative_to(src_dir):
        safe_copy_tree_no_symlinks(src_media, dst_dir / "media")
    src_artifacts = src_dir / "artifacts"
    if (
        src_artifacts.is_dir()
        and not src_artifacts.is_symlink()
        and src_artifacts.resolve().is_relative_to(src_dir)
    ):
        safe_copy_tree_no_symlinks(src_artifacts, dst_dir / "artifacts")


def maybe_fetch_wikimedia(cfg: Settings, db: Database, user_id: str, lesson_id: str, queries: list[str]) -> None:
    if not queries:
        return
    lesson_dir = cfg.lesson_dir(user_id, lesson_id)
    media_dir = lesson_dir / "media"
    added = 0
    for q in queries[:2]:
        hit = fetch_and_cache_wikimedia_media(q, media_dir, timeout=8)
        if hit:
            db.add_lesson_media(
                user_id,
                lesson_id,
                source="wikimedia",
                title=hit["title"],
                caption=hit["caption"],
                attribution=hit["attribution"],
                source_url=hit["source_url"],
                filename=hit["filename"],
                mime_type=hit["mime_type"],
            )
            added += 1
            if added >= 2:
                break


def delete_lesson_workspace(cfg: Settings, user_id: str, lesson_id: str) -> None:
    lesson_path = cfg.users_dir / user_id / "lessons" / lesson_id
    if lesson_path.is_dir():
        shutil.rmtree(lesson_path, ignore_errors=True)


def unlink_media_file(cfg: Settings, user_id: str, lesson_id: str, filename: str) -> None:
    if not filename:
        return
    media_dir = (cfg.users_dir / user_id / "lessons" / lesson_id / "media").resolve()
    target = (media_dir / filename).resolve()
    try:
        target.relative_to(media_dir)
    except ValueError:
        return
    if target.is_file():
        try:
            target.unlink()
        except OSError:
            pass


def create_lesson_sync(
    cfg: Settings,
    db: Database,
    signer: LearnTokenSigner,
    user: dict[str, Any],
    *,
    topic: str,
    domain_key: str = "general",
    domain_name: str = "",
    parent_lesson_id: str | None = None,
    parent_section_id: str = "",
    deep: bool = False,
    force_new: bool = False,
) -> tuple[dict[str, Any], bool]:
    if not force_new:
        existing_id = db.find_existing_lesson_by_title(
            user["id"],
            topic,
            parent_lesson_id=parent_lesson_id,
        )
        if existing_id:
            existing_bundle = db.get_lesson_bundle(user["id"], existing_id)
            if existing_bundle:
                db.touch_lesson_opened(user["id"], existing_id)
                return enrich_lesson_response(cfg, signer, user["id"], existing_bundle), True

    check_usage_caps(cfg, db, user)
    all_domains, _prefs = user_domains(cfg, db, user["id"])
    d_key = (domain_key or "general").strip().lower()
    d_match = next((d for d in all_domains if d["key"] == d_key), None)
    d_name = domain_name.strip() or (d_match["name"] if d_match else d_key.replace("_", " ").title())

    parent_ctx = ""
    if parent_lesson_id:
        parent_row = db.get_lesson_row(user["id"], parent_lesson_id)
        if parent_row:
            parent_ctx = str(parent_row["title"])

    use_admin_sub = user.get("role") == "admin" and cfg.admin_auth_mode != "api_key"
    generated, usage, model_used, auth_mode = learn_ai.generate_lesson(
        cfg,
        topic=topic.strip(),
        domain_key=d_key,
        domain_name=d_name,
        parent_context=parent_ctx,
        deep=deep,
        use_admin_subscription=use_admin_sub,
        user_id=user["id"],
    )
    if usage.get("total_tokens"):
        db.record_usage(
            user["id"],
            workflow="lesson_generate",
            model=model_used,
            usage=usage,
            auth_mode=auth_mode,
        )

    bundle = db.create_lesson(
        user["id"],
        domain_key=generated["domain_key"],
        domain_name=generated["domain_name"],
        title=generated["title"],
        subtitle=generated["subtitle"],
        hook=generated["hook"],
        connections=generated["connections"],
        key_takeaways=generated["key_takeaways"],
        threads=generated["threads"],
        sections=generated["sections"],
        parent_lesson_id=parent_lesson_id,
        parent_section_id=parent_section_id,
        depth_mode="deep" if deep else "standard",
        model_used=model_used,
    )
    if generated.get("wikimedia_queries"):
        maybe_fetch_wikimedia(cfg, db, user["id"], bundle["id"], generated["wikimedia_queries"])
        bundle = db.get_lesson_bundle(user["id"], bundle["id"]) or bundle
    return enrich_lesson_response(cfg, signer, user["id"], bundle), False


def generate_lesson_media_sync(
    cfg: Settings,
    db: Database,
    user: dict[str, Any],
    lesson_id: str,
    *,
    section_id: str = "",
    prompt_hint: str = "",
    style: str = "diagram",
    replace_media_id: str = "",
) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    check_usage_caps(cfg, db, user)
    bundle = db.get_lesson_bundle(user["id"], lesson_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Lesson not found.")

    clean_replace_id = (replace_media_id or "").strip()
    old_media: dict[str, Any] | None = None
    if clean_replace_id:
        old_media = db.get_lesson_media_item(user["id"], lesson_id, clean_replace_id)
        if not old_media:
            raise HTTPException(status_code=404, detail="Illustration to replace not found.")

    clean_section_id = (section_id or "").strip()
    section = (
        next((s for s in bundle["sections"] if s["id"] == clean_section_id), None)
        if clean_section_id
        else None
    )
    if clean_section_id and not section:
        clean_section_id = ""

    clean_style = (style or "diagram").strip().lower()
    if clean_style not in {"diagram", "drawing", "painting", "photorealistic"}:
        clean_style = "diagram"

    img_bytes, mime_type, caption, usage, model_used = learn_ai.generate_static_illustration(
        cfg,
        lesson_bundle=bundle,
        section=section,
        prompt_hint=prompt_hint,
        style=clean_style,
    )
    if usage.get("total_tokens"):
        db.record_usage(user["id"], workflow="image_generate", model=model_used, usage=usage)
    if not img_bytes:
        raise HTTPException(
            status_code=503,
            detail="Image generation is currently unavailable (check GEMINI_API_KEY / LEARN_IMAGE_MODEL).",
        )
    ext = ".jpg" if "jpeg" in mime_type else (".webp" if "webp" in mime_type else ".png")
    filename = f"gen_{uuid.uuid4().hex[:10]}{ext}"
    media_dir = cfg.lesson_dir(user["id"], lesson_id) / "media"
    (media_dir / filename).write_bytes(img_bytes)
    media = db.add_lesson_media(
        user["id"],
        lesson_id,
        section_id=clean_section_id,
        source="gemini_image",
        title=(section["heading"] if section else bundle["title"]),
        caption=caption,
        attribution="Generated illustration",
        source_url="",
        filename=filename,
        mime_type=mime_type,
        created_at=old_media["created_at"] if old_media else None,
    )
    replaced_id = ""
    if old_media:
        deleted = db.delete_lesson_media(user["id"], lesson_id, old_media["id"])
        if deleted:
            replaced_id = deleted["id"]
            unlink_media_file(cfg, user["id"], lesson_id, deleted.get("filename", ""))
    all_media = db.list_lesson_media(user["id"], lesson_id)
    return media, replaced_id, all_media


async def generate_lesson_media(
    cfg: Settings,
    db: Database,
    user: dict[str, Any],
    lesson_id: str,
    *,
    section_id: str = "",
    prompt_hint: str = "",
    style: str = "diagram",
    replace_media_id: str = "",
) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    return await asyncio.to_thread(
        generate_lesson_media_sync,
        cfg,
        db,
        user,
        lesson_id,
        section_id=section_id,
        prompt_hint=prompt_hint,
        style=style,
        replace_media_id=replace_media_id,
    )


def make_proposal_ctx(
    cfg: Settings,
    db: Database,
    signer: LearnTokenSigner,
    user: dict[str, Any],
    lesson_id: str | None = None,
    memory_client: MemoryBridgeClient | None = None,
) -> LearnProposalContext:
    return LearnProposalContext(
        user=user,
        db=db,
        cfg=cfg,
        lesson_id=lesson_id,
        memory_client=memory_client,
        generate_media_sync=lambda u, lid, **kw: generate_lesson_media_sync(cfg, db, u, lid, **kw),
        create_lesson_sync=lambda u, **kw: create_lesson_sync(cfg, db, signer, u, **kw),
        unlink_media_file=lambda uid, lid, fname: unlink_media_file(cfg, uid, lid, fname),
        delete_lesson_workspace=lambda uid, lid: delete_lesson_workspace(cfg, uid, lid),
    )


async def parse_card_draft_form(
    request: Request,
    content_type: str = "",
) -> tuple[str, str, bytes | None, str, str]:
    """Parse multipart or urlencoded card autofill payloads via capped streaming parser."""
    _ = content_type
    parsed = await parse_multipart_or_json(
        request,
        max_file_bytes=DEFAULT_MAX_MEDIA_BYTES,
        max_total_bytes=DEFAULT_MAX_MEDIA_BYTES + 512 * 1024,
        max_files=4,
        allow_json=False,
        file_field_hints=("file", "image", "media"),
    )
    raw_text = parsed.first_field("text", "source_text", default="")
    raw_lesson_id = parsed.first_field("lesson_id", default="")
    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""
    upload = parsed.first_file("file") or parsed.first_file()
    if upload is not None:
        filename = upload.filename.strip()
        mime_type = upload.content_type.strip()
        if upload.data:
            media_bytes = upload.data
        elif filename:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    return raw_text.strip(), raw_lesson_id.strip(), media_bytes, mime_type, filename
