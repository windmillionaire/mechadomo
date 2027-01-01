"""Practice test generation, retake, submission/grading, and Error Log routes."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from app.db import VALID_MISTAKE_CAUSES, VALID_MISTAKE_STATUSES
from app.practice_tests import (
    build_generate_test_prompts,
    build_grade_test_prompts,
    collect_topic_mistakes,
    create_mistakes_drill_test,
    create_retake_test,
    extract_cleared_mistake_sources,
    finalize_generated_test,
    finalize_graded_test,
    find_graded_mistake_question,
    is_valid_practice_test_slug,
    list_prior_test_paths,
    load_practice_test_answer_key,
    load_test_and_submission,
    next_practice_test_slug,
    save_submission_and_mark_grading,
)
from app.prompts import (
    DEFAULT_STUDY_LEVEL,
    DEFAULT_TUTOR_MODE,
    ensure_topic_workspace,
    normalize_study_level,
    write_topic_study_state,
)
from app.routes.deps import (
    check_member_budget,
    get_artifact_signer,
    get_current_user,
    get_db,
    get_runner,
    get_settings,
    load_user_ai_prefs,
    resolve_model,
)
from app.routes.schemas import (
    MistakeNoteUpdateRequest,
    PracticeTestCreateRequest,
    PracticeTestMistakeDrillRequest,
    PracticeTestRetakeRequest,
    PracticeTestSubmitRequest,
)
from app.routes.turns import stream_topic_turn
from app.uploads import discover_artifacts

router = APIRouter()


@router.post("/api/topics/{topic_id}/tests/generate")
async def generate_practice_test(
    request: Request,
    topic_id: str,
    body: PracticeTestCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    artifact_signer = get_artifact_signer(request)
    agent_runner = get_runner(request)

    def _prepare_generate() -> tuple[dict[str, Any], Path, str, int, Path, str, str, str, str, str]:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        if agent_runner.is_running(topic_id):
            raise HTTPException(status_code=409, detail="Another turn is already running in this topic.")

        check_member_budget(cfg, db, user)

        question_count = max(3, min(15, int(body.question_count or 5)))
        ai_tier, user_suite_notes = load_user_ai_prefs(request, user)
        model = resolve_model(cfg, user, body.model, topic["model"], "test_generate", tier=ai_tier)
        effort = (body.effort if body.effort is not None else topic["effort"]) or "high"
        topic_level = normalize_study_level(topic.get("level"))
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic_level,
            topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
        )
        mistakes_data = collect_topic_mistakes(topic_dir, db.list_mistake_notes(topic_id))
        study_snapshot = write_topic_study_state(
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
            topic_level=topic_level,
            topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
            study_snapshot=study_snapshot,
        )

        slug, test_number = next_practice_test_slug(topic_dir)
        test_dir = topic_dir / "artifacts" / slug
        test_dir.mkdir(parents=True, exist_ok=True)

        prior_slugs = list_prior_test_paths(topic_dir, exclude_slug=slug)
        upload_filenames = [u["filename"] for u in db.list_uploads(topic_id)]
        is_first_turn = not bool(topic["agy_conversation_id"])

        display_prompt, effective_prompt = build_generate_test_prompts(
            slug=slug,
            test_number=test_number,
            question_count=question_count,
            difficulty=body.difficulty,
            question_mix=body.question_mix,
            focus=body.focus,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic_level,
            is_first_turn=is_first_turn,
            prior_slugs=prior_slugs,
            upload_filenames=upload_filenames,
            open_mistakes=study_snapshot["open_mistakes"],
            cleared_mistake_count=study_snapshot["summary"]["cleared_count"],
            pinned_turns=study_snapshot["pinned_turns"],
        )
        return (
            topic,
            topic_dir,
            slug,
            test_number,
            test_dir,
            display_prompt,
            effective_prompt,
            model,
            effort,
            user_suite_notes,
        )

    (
        topic,
        topic_dir,
        slug,
        test_number,
        test_dir,
        display_prompt,
        effective_prompt,
        model,
        effort,
        user_suite_notes,
    ) = await asyncio.to_thread(_prepare_generate)

    def _finalize() -> str | None:
        meta = finalize_generated_test(topic_dir, slug, test_number)
        if meta is not None:
            return f"artifacts/{slug}/index.html"
        if test_dir.is_dir() and not (test_dir / "index.html").is_file():
            shutil.rmtree(test_dir, ignore_errors=True)
        return None

    return await stream_topic_turn(
        cfg=cfg,
        db=db,
        artifact_signer=artifact_signer,
        agent_runner=agent_runner,
        user=user,
        topic=topic,
        topic_dir=topic_dir,
        display_prompt=display_prompt,
        effective_prompt=effective_prompt,
        attachments=[],
        model=model,
        effort=effort,
        on_complete=_finalize,
        user_suite_notes=user_suite_notes,
    )


@router.post("/api/topics/{topic_id}/tests/{slug}/retake")
def retake_practice_test(
    request: Request,
    topic_id: str,
    slug: str,
    body: PracticeTestRetakeRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    artifact_signer = get_artifact_signer(request)

    if not is_valid_practice_test_slug(slug):
        raise HTTPException(status_code=400, detail="Invalid practice test identifier.")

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

    try:
        new_slug, meta = create_retake_test(topic_dir, slug, mode=body.mode)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "slug": new_slug,
        "path": f"artifacts/{new_slug}/index.html",
        "title": meta["title"],
        "question_count": meta["test_meta"]["question_count"],
        "mode": (body.mode or "missed").strip().lower(),
        "source_slug": slug,
        "artifacts": discover_artifacts(topic_dir),
        "artifact_token": artifact_signer.sign_artifact_scope(user["id"], topic_id),
    }


@router.get("/api/topics/{topic_id}/tests/{slug}/answer-key")
def get_practice_test_answer_key(
    request: Request,
    response: Response,
    topic_id: str,
    slug: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)

    if not is_valid_practice_test_slug(slug):
        raise HTTPException(status_code=400, detail="Invalid practice test identifier.")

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

    try:
        payload = load_practice_test_answer_key(topic_dir, slug)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid practice test data: {exc}") from exc

    response.headers["Cache-Control"] = "no-store"
    return payload


@router.post("/api/topics/{topic_id}/tests/{slug}/submit")
async def submit_practice_test(
    request: Request,
    topic_id: str,
    slug: str,
    body: PracticeTestSubmitRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    artifact_signer = get_artifact_signer(request)
    agent_runner = get_runner(request)

    if not is_valid_practice_test_slug(slug):
        raise HTTPException(status_code=400, detail="Invalid practice test identifier.")

    def _prepare_submit() -> tuple[dict[str, Any], Path, list[str], str, str, str, str, str]:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        if agent_runner.is_running(topic_id):
            raise HTTPException(status_code=409, detail="Another turn is already running in this topic.")

        check_member_budget(cfg, db, user)

        ai_tier, user_suite_notes = load_user_ai_prefs(request, user)
        model = resolve_model(cfg, user, body.model, topic["model"], "test_grade", tier=ai_tier)
        effort = (body.effort if body.effort is not None else topic["effort"]) or "high"
        topic_level = normalize_study_level(topic.get("level"))
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic_level,
            topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
        )

        known_files = {u["filename"] for u in db.list_uploads(topic_id)}
        attached_photos: list[str] = []
        seen_photos: set[str] = set()

        try:
            if body.retry:
                test_data, submission = load_test_and_submission(topic_dir, slug)
                for ans in (submission.get("answers") or {}).values():
                    for fname in (ans or {}).get("photos") or []:
                        if fname in known_files and fname not in seen_photos:
                            seen_photos.add(fname)
                            attached_photos.append(fname)
            else:
                cleaned_answers: dict[str, dict[str, Any]] = {}
                for qid, payload in body.answers.items():
                    valid_photos: list[str] = []
                    for fname in payload.photos:
                        if fname in known_files:
                            valid_photos.append(fname)
                            if fname not in seen_photos:
                                seen_photos.add(fname)
                                attached_photos.append(fname)
                    cleaned_answers[str(qid)] = {
                        "choice": payload.choice.strip(),
                        "text": payload.text.strip(),
                        "photos": valid_photos,
                    }
                test_data, submission = save_submission_and_mark_grading(topic_dir, slug, cleaned_answers)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid practice test data: {exc}") from exc

        display_prompt, effective_prompt = build_grade_test_prompts(
            slug=slug,
            test_data=test_data,
            submission=submission,
            attached_photos=attached_photos,
            is_retry=body.retry,
        )
        return (
            topic,
            topic_dir,
            attached_photos,
            display_prompt,
            effective_prompt,
            model,
            effort,
            user_suite_notes,
        )

    (
        topic,
        topic_dir,
        attached_photos,
        display_prompt,
        effective_prompt,
        model,
        effort,
        user_suite_notes,
    ) = await asyncio.to_thread(_prepare_submit)

    def _finalize() -> str | None:
        meta = finalize_graded_test(topic_dir, slug)
        if meta is not None and meta.get("test_meta", {}).get("status") == "graded":
            cleared_sources = extract_cleared_mistake_sources(topic_dir, slug)
            if cleared_sources:
                db.auto_clear_mistakes(topic_id, cleared_sources, cleared_by_slug=slug)
            snapshot = write_topic_study_state(
                topic_dir,
                mistakes_data=collect_topic_mistakes(topic_dir, db.list_mistake_notes(topic_id)),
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
        return f"artifacts/{slug}/index.html" if meta is not None else None

    return await stream_topic_turn(
        cfg=cfg,
        db=db,
        artifact_signer=artifact_signer,
        agent_runner=agent_runner,
        user=user,
        topic=topic,
        topic_dir=topic_dir,
        display_prompt=display_prompt,
        effective_prompt=effective_prompt,
        attachments=attached_photos,
        model=model,
        effort=effort,
        on_complete=_finalize,
        user_suite_notes=user_suite_notes,
    )


@router.get("/api/topics/{topic_id}/mistakes")
def list_topic_mistakes(
    request: Request,
    topic_id: str,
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
    data = collect_topic_mistakes(topic_dir, db.list_mistake_notes(topic_id))
    return {"topic_id": topic_id, **data}


@router.patch("/api/topics/{topic_id}/mistakes/{slug}/{question_id}")
def patch_topic_mistake(
    request: Request,
    topic_id: str,
    slug: str,
    question_id: str,
    body: MistakeNoteUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)

    if not is_valid_practice_test_slug(slug):
        raise HTTPException(status_code=400, detail="Invalid practice test identifier.")
    clean_qid = (question_id or "").strip()
    if not clean_qid or len(clean_qid) > 64 or "/" in clean_qid or ".." in clean_qid:
        raise HTTPException(status_code=400, detail="Invalid question identifier.")

    clean_cause: str | None = None
    if body.cause is not None:
        clean_cause = body.cause.strip().lower()
        if clean_cause not in VALID_MISTAKE_CAUSES:
            raise HTTPException(status_code=400, detail="Invalid mistake cause.")

    clean_status: str | None = None
    if body.status is not None:
        clean_status = body.status.strip().lower()
        if clean_status not in VALID_MISTAKE_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid mistake status.")

    clean_note: str | None = None
    if body.prevention_note is not None:
        clean_note = " ".join(body.prevention_note.split()).strip()[:300]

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
    if find_graded_mistake_question(topic_dir, slug, clean_qid) is None:
        raise HTTPException(status_code=404, detail="Graded practice test question not found.")

    note = db.upsert_mistake_note(
        topic_id,
        slug,
        clean_qid,
        cause=clean_cause,
        prevention_note=clean_note,
        status=clean_status,
    )
    data = collect_topic_mistakes(topic_dir, db.list_mistake_notes(topic_id))
    snapshot = write_topic_study_state(
        topic_dir,
        mistakes_data=data,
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
    matched = next(
        (m for m in data["mistakes"] if m["test_slug"] == slug and m["question_id"] == clean_qid),
        None,
    )
    return {
        "note": note,
        "mistake": matched,
        "summary": data["summary"],
    }


@router.post("/api/topics/{topic_id}/tests/retake-mistakes")
def retake_topic_mistakes(
    request: Request,
    topic_id: str,
    body: PracticeTestMistakeDrillRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    artifact_signer = get_artifact_signer(request)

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

    clean_cause = (body.cause or "").strip().lower()
    if clean_cause and clean_cause not in VALID_MISTAKE_CAUSES and clean_cause != "unclassified":
        raise HTTPException(status_code=400, detail="Invalid mistake cause filter.")

    data = collect_topic_mistakes(topic_dir, db.list_mistake_notes(topic_id))
    open_mistakes = [m for m in data["mistakes"] if m["status"] == "open"]

    selected_pairs: list[tuple[str, str]]
    if body.items:
        allowed_open = {(m["test_slug"], m["question_id"]) for m in open_mistakes}
        selected_pairs = []
        for ref in body.items:
            pair = (ref.test_slug.strip(), ref.question_id.strip())
            if pair in allowed_open:
                selected_pairs.append(pair)
    else:
        if clean_cause == "unclassified":
            pool = [m for m in open_mistakes if not m["cause"]]
        elif clean_cause:
            pool = [m for m in open_mistakes if m["cause"] == clean_cause]
        else:
            pool = open_mistakes
        selected_pairs = [(m["test_slug"], m["question_id"]) for m in pool]

    try:
        new_slug, meta, source_refs = create_mistakes_drill_test(
            topic_dir,
            selected_pairs,
            cause_filter="" if clean_cause == "unclassified" else clean_cause,
            limit=body.limit,
        )
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "slug": new_slug,
        "path": f"artifacts/{new_slug}/index.html",
        "title": meta["title"],
        "question_count": meta["test_meta"]["question_count"],
        "source_mistakes": source_refs,
        "artifacts": discover_artifacts(topic_dir),
        "mistakes_summary": data["summary"],
        "artifact_token": artifact_signer.sign_artifact_scope(user["id"], topic_id),
    }
