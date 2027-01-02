"""Topic CRUD, search, autofill extraction, artifact deletion, and transcript export routes."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response

from app.config import Settings
from app.db import Database, utc_now
from app.practice_tests import (
    MISTAKE_CAUSE_LABELS,
    collect_topic_mistakes,
    is_valid_practice_test_slug,
)
from app.prompts import (
    DEFAULT_STUDY_LEVEL,
    DEFAULT_TUTOR_MODE,
    MAX_TOPIC_USER_NOTES_CHARS,
    STUDY_LEVELS,
    ensure_topic_workspace,
    extract_topic_user_notes,
    normalize_study_level,
    normalize_tutor_mode,
    read_topic_user_notes,
    write_topic_study_state,
    write_topic_user_notes,
)
from app.routes.deps import (
    check_member_budget,
    default_model_for,
    delete_topic_artifact,
    get_artifact_signer,
    get_current_user,
    get_db,
    get_runner,
    get_settings,
    get_suite_prefs_db,
)
from app.routes.schemas import (
    TopicCreateRequest,
    TopicNotesUpdateRequest,
    TopicUpdateRequest,
)
from app.uploads import discover_artifacts
from toolbox_core.gemini_extract import register_extract_endpoint
from toolbox_core.preferences import effective_suite_tz
from toolbox_core.tz import resolve_request_tz, today_iso_in_tz

router = APIRouter()

_SAFE_EXPORT_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_LEADING_FILLER_RE = re.compile(
    r"^(?:(?:hi|hey|hello|please|can you|could you|would you|help me|i need help with|i want to|"
    r"walk me through|explain|review|summarize|build|create|make|generate|write)\b[\s,:-]*)+",
    re.IGNORECASE,
)
_GENERIC_FILENAME_RE = re.compile(
    r"^(?:image|photo|img|screenshot|pasted[-_ ]?(?:image|note)?)[-_ ]*\d*$",
    re.IGNORECASE,
)

_TOPIC_EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING"},
        "level": {
            "type": "STRING",
            "enum": [lid for lid, _, _ in STUDY_LEVELS],
        },
        "description": {"type": "STRING"},
    },
    "required": ["title", "level", "description"],
}

_TOPIC_EXTRACT_PROMPT = (
    "You extract a concise study topic outline from pasted syllabus text, homework or exam notes, "
    "URLs, or an uploaded photo/PDF. Return JSON matching the schema with: "
    "(1) title: clear, concise study topic title (max 80 characters, no surrounding quotes); "
    "(2) level: best-matching academic level from elementary, middle, high_school, college, graduate; "
    "(3) description: crisp 1-2 sentence study focus or goals summary (max 240 characters)."
)


def infer_topic_title(prompt: str = "", filenames: list[str] | None = None) -> str:
    """Deterministically derive a concise topic title from the first prompt or filename."""
    cleaned_chars = re.sub(r"[`*_#>[\]()]+", " ", prompt or "")
    segments = [
        " ".join(seg.split()).strip()
        for seg in re.split(r"[\r\n?!.]+", cleaned_chars)
    ]
    segments = [s for s in segments if s]
    if segments:
        first_line = segments[0]
        cleaned = _LEADING_FILLER_RE.sub("", first_line).strip(" :-–—\"'")
        candidate = cleaned if len(cleaned) >= 4 else first_line
        if len(candidate) > 56:
            cut = candidate[:56].rsplit(" ", 1)[0].strip(" ,;:-")
            candidate = (cut or candidate[:56]).strip() + "…"
        if candidate:
            return candidate[0].upper() + candidate[1:]

    for fname in filenames or []:
        stem = Path(str(fname or "")).stem.strip()
        if not stem or _GENERIC_FILENAME_RE.match(stem):
            continue
        pretty = " ".join(re.sub(r"[-_]+", " ", stem).split()).strip()
        if pretty:
            return pretty[:56].title() if pretty.islower() else pretty[:56]

    return "Study Session"


def _slugify_filename(text: str, fallback: str = "topic") -> str:
    cleaned = _SAFE_EXPORT_NAME_RE.sub("-", (text or "").strip().lower()).strip(".-_")[:64]
    return cleaned or fallback


def _load_topic_export_extras(
    cfg: Settings,
    db: Database,
    user_id: str,
    topic: dict[str, Any],
) -> tuple[str, list[dict[str, Any]]]:
    """Return ``(topic_notes, mistake_notes_entries)`` for a topic export."""
    topic_id = str(topic["id"])
    topic_dir = (cfg.users_dir / user_id / "topics" / topic_id).resolve()
    topic_notes = ""
    agents_file = topic_dir / "AGENTS.md"
    if agents_file.is_file() and not agents_file.is_symlink():
        try:
            topic_notes = extract_topic_user_notes(agents_file.read_text(encoding="utf-8"))
        except OSError:
            topic_notes = ""

    notes_map = db.list_mistake_notes(topic_id)
    mistakes: list[dict[str, Any]] = []
    if topic_dir.is_dir():
        mistakes = collect_topic_mistakes(topic_dir, notes_map)["mistakes"]

    seen_keys = {(str(m["test_slug"]), str(m["question_id"])) for m in mistakes}
    for (slug, qid), raw_note in sorted(notes_map.items()):
        if (slug, qid) in seen_keys:
            continue
        mistakes.append({
            "test_slug": slug,
            "question_id": qid,
            "cause": str(raw_note.get("cause") or ""),
            "prevention_note": str(raw_note.get("prevention_note") or ""),
            "status": str(raw_note.get("status") or "open"),
            "cleared_by_slug": str(raw_note.get("cleared_by_slug") or ""),
            "updated_at": str(raw_note.get("updated_at") or ""),
        })
    return topic_notes, mistakes


def _render_topic_markdown(
    topic: dict[str, Any],
    turns: list[dict[str, Any]],
    uploads: list[dict[str, Any]],
    *,
    pinned_only: bool = False,
    topic_notes: str = "",
    mistake_notes: list[dict[str, Any]] | None = None,
) -> str:
    heading = f"# {topic['title']} — Pinned Cheat Sheet" if pinned_only else f"# {topic['title']}"
    lines: list[str] = [heading]
    meta_bits = [f"Level: {topic.get('level') or DEFAULT_STUDY_LEVEL}"]
    if topic.get("updated_at"):
        meta_bits.append(f"Updated: {topic['updated_at']}")
    meta_bits.append(f"Exported: {utc_now()}")
    lines.append("")
    lines.append(" · ".join(meta_bits))
    if (topic.get("description") or "").strip():
        lines.append("")
        lines.append(f"> {topic['description'].strip()}")
    if (topic_notes or "").strip():
        lines.append("")
        lines.append("## Tutor Rules & Rubric")
        lines.append("")
        lines.append(topic_notes.strip())
    if uploads and not pinned_only:
        lines.append("")
        lines.append("## Uploaded Files")
        for u in uploads:
            lines.append(f"- `{u['filename']}` ({u.get('original_name') or u['filename']})")
    lines.append("")
    lines.append("## Pinned Explanations & Formulas" if pinned_only else "## Conversation")
    if not turns:
        lines.append("")
        lines.append("_No pinned turns yet._" if pinned_only else "_No turns recorded yet._")
    for idx, t in enumerate(turns, start=1):
        lines.append("")
        header = f"### Pinned #{idx}" if pinned_only else f"### Turn {idx}"
        if t.get("created_at"):
            header += f" — {t['created_at']}"
        lines.append(header)
        turn_meta: list[str] = []
        if t.get("model"):
            turn_meta.append(f"Model: `{t['model']}`")
        if t.get("duration_seconds"):
            turn_meta.append(f"{float(t['duration_seconds']):.1f}s")
        tok_total = int(t.get("input_tokens") or 0) + int(t.get("output_tokens") or 0)
        if tok_total:
            turn_meta.append(f"{tok_total:,} tokens")
        if turn_meta:
            lines.append(f"*{' · '.join(turn_meta)}*")
        lines.append("")
        lines.append("#### Prompt")
        attachments = t.get("attachments") or []
        if attachments:
            lines.append("Attachments: " + ", ".join(f"`{a}`" for a in attachments))
            lines.append("")
        lines.append((t.get("user_prompt") or "").strip())
        lines.append("")
        lines.append("#### Response")
        if t.get("response_md"):
            lines.append(str(t["response_md"]).strip())
        elif t.get("error"):
            lines.append(f"**Error:** {t['error']}")
        else:
            lines.append("_(No response recorded)_")

    clean_mistakes = list(mistake_notes or [])
    if clean_mistakes:
        lines.append("")
        lines.append("## Error Log — Next-Time Rules" if pinned_only else "## Error Log")
        lines.append("")
        for m in clean_mistakes:
            test_num = m.get("test_number")
            q_num = m.get("question_number")
            ref = (
                f"Test #{test_num} · Q{q_num}"
                if test_num and q_num
                else f"{m.get('test_slug', '')} / {m.get('question_id', '')}".strip(" /")
            )
            meta_parts: list[str] = []
            if m.get("topic_tag"):
                meta_parts.append(str(m["topic_tag"]))
            cause_key = str(m.get("cause") or "")
            if cause_key:
                meta_parts.append(MISTAKE_CAUSE_LABELS.get(cause_key, cause_key))
            if not pinned_only:
                st = str(m.get("status") or "open")
                meta_parts.append("Cleared" if st == "cleared" else "Open")
            meta_str = f" ({' · '.join(meta_parts)})" if meta_parts else ""
            rule = str(m.get("prevention_note") or "").strip()
            if rule:
                lines.append(f"- **{ref}**{meta_str}: {rule}")
            else:
                prompt_snip = " ".join(str(m.get("prompt") or "").split()).strip()[:140]
                if prompt_snip:
                    lines.append(f"- **{ref}**{meta_str}: {prompt_snip}")
                else:
                    lines.append(f"- **{ref}**{meta_str}")
    lines.append("")
    return "\n".join(lines)


def register_topic_extract_route(
    app: FastAPI,
    *,
    settings: Settings,
    current_user_fn: Callable[[Request, Response], dict[str, Any]],
    db: Database | None = None,
) -> None:
    """Register ``POST /api/topics/extract`` with usage budget enforcement and study-level normalization."""
    resolved_db: Database = db if db is not None else app.state.db

    def _postprocess_topic_extract(raw_fields: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
        user_default_level = normalize_study_level(user.get("default_level"))
        title = " ".join(str(raw_fields.get("title") or "").split())[:120]
        description = " ".join(str(raw_fields.get("description") or "").split())[:240]
        level = normalize_study_level(raw_fields.get("level"), default=user_default_level)
        return {
            "title": title,
            "level": level,
            "description": description,
        }

    def _record_extract_usage(user: dict[str, Any], model_used: str, usage: dict[str, int]) -> None:
        resolved_db.record_api_usage(
            user["id"],
            workflow="topic_extract",
            model=model_used,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(usage.get("cached_tokens") or 0),
        )

    register_extract_endpoint(
        app,
        "/api/topics/extract",
        schema=_TOPIC_EXTRACT_SCHEMA,
        system_prompt=_TOPIC_EXTRACT_PROMPT,
        get_current_user=current_user_fn,
        postprocess=_postprocess_topic_extract,
        api_key_getter=lambda: settings.gemini_api_key,
        check_budget=lambda u: check_member_budget(settings, resolved_db, u, api_key_call=True),
        record_usage=_record_extract_usage,
    )


def _enrich_topic_hub_summary(
    cfg: Settings,
    db: Database,
    user_id: str,
    topic: dict[str, Any],
) -> dict[str, Any]:
    """Attach lightweight practice-test mastery, open Error Log, and artifact counts for Hub cards."""
    enriched = dict(topic)
    enriched.setdefault("pinned_count", 0)
    enriched["artifact_count"] = 0
    enriched["practice_test_count"] = 0
    enriched["graded_test_count"] = 0
    enriched["practice_test_avg"] = None
    enriched["open_mistakes_count"] = 0

    topic_dir = (cfg.users_dir / user_id / "topics" / str(topic["id"])).resolve()
    if not topic_dir.is_dir():
        return enriched

    artifacts = discover_artifacts(topic_dir)
    tests = [a for a in artifacts if a.get("kind") == "practice-test"]
    graded_scores: list[int] = []
    for t in tests:
        tm = t.get("test_meta") or {}
        if tm.get("status") == "graded" and tm.get("percent") is not None:
            try:
                graded_scores.append(max(0, min(100, int(tm["percent"]))))
            except (TypeError, ValueError):
                pass
    mistakes_data = collect_topic_mistakes(topic_dir, db.list_mistake_notes(str(topic["id"])))
    summary = mistakes_data.get("summary") or {}

    enriched["artifact_count"] = len(artifacts)
    enriched["practice_test_count"] = len(tests)
    enriched["graded_test_count"] = len(graded_scores)
    enriched["practice_test_avg"] = (
        round(sum(graded_scores) / len(graded_scores)) if graded_scores else None
    )
    enriched["open_mistakes_count"] = int(summary.get("open_count") or 0)
    return enriched


@router.get("/api/topics")
def list_topics(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    topics = [
        _enrich_topic_hub_summary(cfg, db, user["id"], t)
        for t in db.list_topics(user["id"])
    ]
    return {"topics": topics}


@router.get("/api/search")
def search_content(
    request: Request,
    q: str = Query(default=""),
    limit: int = Query(default=20, ge=1, le=50),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    return db.search_user_content(user["id"], q, limit=limit)


@router.post("/api/topics")
def create_topic(
    request: Request,
    body: TopicCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    default_model = default_model_for(cfg, user)
    default_effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
    user_default_level = normalize_study_level(user.get("default_level"))
    level = normalize_study_level(body.level, default=user_default_level) if body.level else user_default_level
    tutor_mode = normalize_tutor_mode(body.tutor_mode, default=DEFAULT_TUTOR_MODE) if body.tutor_mode else DEFAULT_TUTOR_MODE
    resolved_title = body.title.strip() or infer_topic_title(body.prompt, body.filenames)
    topic = db.create_topic(
        user_id=user["id"],
        title=resolved_title,
        description=body.description,
        model=body.model or default_model,
        effort=body.effort or default_effort,
        level=level,
        tutor_mode=tutor_mode,
    )
    db.set_user_default_level(user["id"], level)
    ensure_topic_workspace(
        cfg.users_dir,
        user["id"],
        topic["id"],
        topic_title=topic["title"],
        topic_description=topic["description"],
        topic_level=topic["level"],
        topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
    )
    return {"topic": topic}


@router.get("/api/topics/{topic_id}")
def get_topic_detail(
    request: Request,
    topic_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    artifact_signer = get_artifact_signer(request)
    agent_runner = get_runner(request)
    topic = db.get_topic(topic_id, user["id"])
    if not topic:
        raise HTTPException(status_code=404, detail="Topic not found.")
    topic_dir = ensure_topic_workspace(
        cfg.users_dir,
        user["id"],
        topic_id,
        topic_title=topic["title"],
        topic_description=topic["description"],
        topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
        topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
    )
    artifact_token = artifact_signer.sign_artifact_scope(user["id"], topic_id)
    mistakes_data = collect_topic_mistakes(topic_dir, db.list_mistake_notes(topic_id))
    agents_file = topic_dir / "AGENTS.md"
    has_user_notes = False
    if agents_file.is_file() and not agents_file.is_symlink():
        has_user_notes = bool(extract_topic_user_notes(agents_file.read_text(encoding="utf-8")))
    return {
        "topic": topic,
        "turns": db.list_turns(topic_id),
        "uploads": db.list_uploads(topic_id),
        "artifacts": discover_artifacts(topic_dir),
        "mistakes_summary": mistakes_data["summary"],
        "has_user_notes": has_user_notes,
        "artifact_token": artifact_token,
        "artifact_origin": cfg.artifact_origin,
        "running": agent_runner.is_running(topic_id),
    }


@router.get("/api/topics/{topic_id}/notes")
def get_topic_notes(
    request: Request,
    response: Response,
    topic_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    topic = db.get_topic(topic_id, user["id"])
    if not topic:
        raise HTTPException(status_code=404, detail="Topic not found.")
    try:
        notes = read_topic_user_notes(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
            topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response.headers["Cache-Control"] = "no-store"
    return {
        "topic_id": topic_id,
        "notes": notes,
        "max_length": MAX_TOPIC_USER_NOTES_CHARS,
    }


@router.put("/api/topics/{topic_id}/notes")
def put_topic_notes(
    request: Request,
    response: Response,
    topic_id: str,
    body: TopicNotesUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    topic = db.get_topic(topic_id, user["id"])
    if not topic:
        raise HTTPException(status_code=404, detail="Topic not found.")
    try:
        saved_notes = write_topic_user_notes(
            cfg.users_dir,
            user["id"],
            topic_id,
            body.notes,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
            topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response.headers["Cache-Control"] = "no-store"
    return {
        "topic_id": topic_id,
        "notes": saved_notes,
        "max_length": MAX_TOPIC_USER_NOTES_CHARS,
    }


@router.patch("/api/topics/{topic_id}")
def patch_topic(
    request: Request,
    topic_id: str,
    body: TopicUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    normalized_level = normalize_study_level(body.level) if body.level is not None else None
    normalized_tutor_mode = normalize_tutor_mode(body.tutor_mode) if body.tutor_mode is not None else None
    topic = db.update_topic(
        topic_id,
        user["id"],
        title=body.title,
        description=body.description,
        model=body.model,
        effort=body.effort,
        level=normalized_level,
        tutor_mode=normalized_tutor_mode,
    )
    if not topic:
        raise HTTPException(status_code=404, detail="Topic not found.")
    if normalized_level is not None:
        db.set_user_default_level(user["id"], normalized_level)
    ensure_topic_workspace(
        cfg.users_dir,
        user["id"],
        topic_id,
        topic_title=topic["title"],
        topic_description=topic["description"],
        topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
        topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
    )
    return {"topic": topic}


@router.delete("/api/topics/{topic_id}")
async def delete_topic(
    request: Request,
    topic_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    cfg = get_settings(request)
    db = get_db(request)
    agent_runner = get_runner(request)
    existing = await asyncio.to_thread(db.get_topic, topic_id, user["id"])
    if not existing:
        raise HTTPException(status_code=404, detail="Topic not found.")
    if agent_runner.is_running(topic_id):
        await agent_runner.cancel(topic_id)

    def _delete_and_purge() -> bool:
        if not db.delete_topic(topic_id, user["id"]):
            return False
        topic_dir = (cfg.users_dir / user["id"] / "topics" / topic_id).resolve()
        if topic_dir.is_dir():
            shutil.rmtree(topic_dir, ignore_errors=True)
        return True

    if not await asyncio.to_thread(_delete_and_purge):
        raise HTTPException(status_code=404, detail="Topic not found.")
    return {"ok": True}


@router.delete("/api/topics/{topic_id}/artifacts/{slug}")
def delete_artifact(
    request: Request,
    topic_id: str,
    slug: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    topic = db.get_topic(topic_id, user["id"])
    if not topic:
        raise HTTPException(status_code=404, detail="Topic not found.")
    topic_dir = ensure_topic_workspace(
        cfg.users_dir,
        user["id"],
        topic_id,
        topic_title=topic["title"],
        topic_description=topic["description"],
        topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
        topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
    )
    if not delete_topic_artifact(topic_dir, slug):
        raise HTTPException(status_code=404, detail="Artifact not found.")
    if is_valid_practice_test_slug(slug):
        db.delete_mistake_notes_for_test(topic_id, slug)
    mistakes_data = collect_topic_mistakes(topic_dir, db.list_mistake_notes(topic_id))
    snapshot = write_topic_study_state(
        topic_dir,
        mistakes_data=mistakes_data,
        turns=db.list_turns(topic_id),
    )
    ensure_topic_workspace(
        cfg.users_dir,
        user["id"],
        topic_id,
        topic_title=topic["title"],
        topic_description=topic["description"],
        topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
        topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
        study_snapshot=snapshot,
    )
    return {
        "ok": True,
        "slug": slug,
        "artifacts": discover_artifacts(topic_dir),
        "mistakes_summary": mistakes_data["summary"],
    }


@router.get("/api/topics/{topic_id}/export")
def export_topic(
    request: Request,
    topic_id: str,
    export_format: str = Query(default="md", alias="format"),
    pinned_only: bool = Query(default=False),
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    cfg = get_settings(request)
    db = get_db(request)
    topic = db.get_topic(topic_id, user["id"])
    if not topic:
        raise HTTPException(status_code=404, detail="Topic not found.")
    turns = db.list_turns(topic_id, pinned_only=pinned_only)
    uploads = db.list_uploads(topic_id)
    topic_notes, all_mistakes = _load_topic_export_extras(cfg, db, user["id"], topic)
    export_mistakes = (
        [m for m in all_mistakes if str(m.get("status") or "open") != "cleared"]
        if pinned_only
        else all_mistakes
    )
    suite_tz = effective_suite_tz(get_suite_prefs_db(request).get_prefs(user["email"]))
    today = today_iso_in_tz(resolve_request_tz(request, suite_tz=suite_tz))
    slug = _slugify_filename(topic["title"], fallback=topic_id)
    suffix = "-pinned" if pinned_only else ""
    fmt = (export_format or "md").strip().lower()
    if fmt == "json":
        data_block: dict[str, Any] = {
            "topic": topic,
            "turns": turns,
            "uploads": uploads,
            "mistake_notes": export_mistakes,
        }
        if topic_notes:
            data_block["topic_notes"] = topic_notes
        payload = {
            "schema_version": 1,
            "app": "study",
            "exported_at": utc_now(),
            "pinned_only": pinned_only,
            "user": {"id": user["id"], "email": user["email"]},
            "data": data_block,
        }
        return Response(
            content=json.dumps(payload, indent=2, ensure_ascii=False),
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="study-{slug}{suffix}-{today}.json"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    if fmt != "md":
        raise HTTPException(status_code=400, detail="Unsupported export format. Use 'md' or 'json'.")
    md_content = _render_topic_markdown(
        topic,
        turns,
        uploads,
        pinned_only=pinned_only,
        topic_notes=topic_notes,
        mistake_notes=export_mistakes,
    )
    return Response(
        content=md_content,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="study-{slug}{suffix}-{today}.md"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/api/export")
def export_user_data(
    request: Request,
    export_format: str = Query(default="json", alias="format"),
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    cfg = get_settings(request)
    db = get_db(request)
    if (export_format or "json").strip().lower() != "json":
        raise HTTPException(status_code=400, detail="Unsupported export format. Use 'json'.")
    topics = db.list_topics(user["id"])
    exported_topics: list[dict[str, Any]] = []
    for t in topics:
        t_notes, t_mistakes = _load_topic_export_extras(cfg, db, user["id"], t)
        entry: dict[str, Any] = {
            **t,
            "turns": db.list_turns(t["id"]),
            "uploads": db.list_uploads(t["id"]),
            "mistake_notes": t_mistakes,
        }
        if t_notes:
            entry["topic_notes"] = t_notes
        exported_topics.append(entry)
    suite_tz = effective_suite_tz(get_suite_prefs_db(request).get_prefs(user["email"]))
    today = today_iso_in_tz(resolve_request_tz(request, suite_tz=suite_tz))
    payload = {
        "schema_version": 1,
        "app": "study",
        "exported_at": utc_now(),
        "user": {"id": user["id"], "email": user["email"]},
        "data": {"topics": exported_topics},
    }
    return Response(
        content=json.dumps(payload, indent=2, ensure_ascii=False),
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="study-export-{today}.json"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
