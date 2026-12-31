"""Lessons, deep-dives, section expansions, media, interactive artifacts, and quizzes routes."""

from __future__ import annotations

import shutil
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse

from app import learn_ai
from app.prompts import list_lesson_artifacts
from app.routes.deps import (
    SLUG_RE,
    check_usage_caps,
    create_lesson_sync,
    delete_lesson_workspace,
    enrich_lesson_response,
    generate_lesson_media,
    get_db,
    get_settings,
    get_signer,
    require_user,
    unlink_media_file,
)
from app.routes.schemas import (
    LessonCreateRequest,
    LessonDeepenRequest,
    LessonPatchRequest,
    MediaGenerateRequest,
    QuizSubmitRequest,
    SectionExpandRequest,
)

router = APIRouter()


@router.get("/api/lessons")
def api_list_lessons(
    request: Request,
    domain_key: str = "",
    q: str = "",
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    return {"lessons": db.list_lessons(user["id"], domain_key=domain_key, query=q)}


@router.post("/api/lessons")
def api_create_lesson(
    body: LessonCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    lesson, reused = create_lesson_sync(
        cfg,
        db,
        signer,
        user,
        topic=body.topic,
        domain_key=body.domain_key,
        domain_name=body.domain_name,
        parent_lesson_id=body.parent_lesson_id,
        parent_section_id=body.parent_section_id,
        deep=body.deep,
        fast_mode=body.fast_mode,
        force_new=body.force_new,
    )
    return {"lesson": lesson, "reused": reused}


@router.get("/api/lessons/{lesson_id}")
def api_get_lesson(
    lesson_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    bundle = db.get_lesson_bundle(user["id"], lesson_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Lesson not found.")
    db.touch_lesson_opened(user["id"], lesson_id)
    return {"lesson": enrich_lesson_response(cfg, signer, user["id"], bundle)}


@router.patch("/api/lessons/{lesson_id}")
def api_patch_lesson(
    lesson_id: str,
    body: LessonPatchRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    bundle = db.mark_lesson_status(user["id"], lesson_id, body.status)
    if not bundle:
        raise HTTPException(status_code=404, detail="Lesson not found.")
    return {"lesson": enrich_lesson_response(cfg, signer, user["id"], bundle)}


@router.delete("/api/lessons/{lesson_id}")
def api_delete_lesson(
    lesson_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, bool]:
    cfg = get_settings(request)
    db = get_db(request)
    ok = db.delete_lesson(user["id"], lesson_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Lesson not found.")
    delete_lesson_workspace(cfg, user["id"], lesson_id)
    return {"ok": True}


@router.post("/api/lessons/{lesson_id}/deepen")
def api_deepen_lesson(
    lesson_id: str,
    body: LessonDeepenRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    check_usage_caps(cfg, db, user)
    bundle = db.get_lesson_bundle(user["id"], lesson_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Lesson not found.")
    prefs = db.get_preferences(user["id"])
    use_fast = prefs["fast_mode"] if body.fast_mode is None else bool(body.fast_mode)
    use_admin_sub = user.get("role") == "admin" and cfg.admin_auth_mode != "api_key"
    extra, usage, model_used, auth_mode = learn_ai.deepen_lesson(
        cfg,
        lesson_bundle=bundle,
        fast_mode=use_fast,
        use_admin_subscription=use_admin_sub,
        user_id=user["id"],
    )
    if usage.get("total_tokens"):
        db.record_usage(
            user["id"],
            workflow="lesson_deepen",
            model=model_used,
            usage=usage,
            auth_mode=auth_mode,
        )
    updated = db.append_deep_sections(
        user["id"],
        lesson_id,
        new_sections=extra["sections"],
        extra_takeaways=extra.get("extra_takeaways"),
        extra_threads=extra.get("extra_threads"),
        model_used=model_used,
    )
    assert updated is not None
    return {"lesson": enrich_lesson_response(cfg, signer, user["id"], updated)}


@router.post("/api/lessons/{lesson_id}/sections/{section_id}/expand")
def api_expand_section(
    lesson_id: str,
    section_id: str,
    body: SectionExpandRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    check_usage_caps(cfg, db, user)
    bundle = db.get_lesson_bundle(user["id"], lesson_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Lesson not found.")
    section = next((s for s in bundle["sections"] if s["id"] == section_id), None)
    if not section:
        raise HTTPException(status_code=404, detail="Section not found.")
    existing_exps = section.get("expansions") or []
    clean_focus = " ".join((body.focus or "").split()).strip()
    if not clean_focus:
        if existing_exps:
            return {"expansion": existing_exps[0], "reused": True}
    else:
        for exp in existing_exps:
            exp_focus = " ".join(str(exp.get("prompt_focus") or "").split()).strip()
            if exp_focus and exp_focus.lower() == clean_focus.lower():
                return {"expansion": exp, "reused": True}
        focused_count = sum(1 for exp in existing_exps if str(exp.get("prompt_focus") or "").strip())
        if focused_count >= 3:
            raise HTTPException(
                status_code=400,
                detail="You have reached the limit of 3 focused expansions for this section.",
            )
    prefs = db.get_preferences(user["id"])
    use_fast = prefs["fast_mode"] if body.fast_mode is None else bool(body.fast_mode)
    expanded, usage, model_used = learn_ai.expand_section(
        cfg,
        lesson_bundle=bundle,
        section=section,
        focus=clean_focus,
        fast_mode=use_fast,
    )
    if usage.get("total_tokens"):
        db.record_usage(user["id"], workflow="section_expand", model=model_used, usage=usage)
    record = db.add_section_expansion(
        user["id"],
        lesson_id,
        section_id,
        prompt_focus=clean_focus,
        title=expanded["title"],
        body_md=expanded["body_md"],
        threads=expanded["threads"],
        model_used=model_used,
    )
    return {"expansion": record, "reused": False}


@router.post("/api/lessons/{lesson_id}/media/generate")
async def api_generate_media(
    lesson_id: str,
    body: MediaGenerateRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    media, replaced_id, all_media = await generate_lesson_media(
        cfg,
        db,
        user,
        lesson_id,
        section_id=body.section_id,
        prompt_hint=body.prompt_hint,
        style=body.style,
        replace_media_id=body.replace_media_id,
    )
    return {
        "media": media,
        "replaced_media_id": replaced_id,
        "all_media": all_media,
    }


@router.delete("/api/lessons/{lesson_id}/media/{media_id}")
def api_delete_media(
    lesson_id: str,
    media_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    deleted = db.delete_lesson_media(user["id"], lesson_id, media_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Media not found.")
    unlink_media_file(cfg, user["id"], lesson_id, deleted.get("filename", ""))
    all_media = db.list_lesson_media(user["id"], lesson_id)
    return {
        "ok": True,
        "removed_media_id": media_id,
        "all_media": all_media,
    }


@router.get("/api/lessons/{lesson_id}/media/{media_id}")
def api_serve_media(
    lesson_id: str,
    media_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> Response:
    cfg = get_settings(request)
    db = get_db(request)
    item = db.get_lesson_media_item(user["id"], lesson_id, media_id)
    if not item:
        raise HTTPException(status_code=404, detail="Media not found.")
    media_dir = (cfg.users_dir / user["id"] / "lessons" / lesson_id / "media").resolve()
    target = (media_dir / item["filename"]).resolve()
    try:
        target.relative_to(media_dir)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Invalid media path.") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Media file missing.")
    resp = FileResponse(target, media_type=item["mime_type"])
    resp.headers["Cache-Control"] = "private, max-age=86400"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@router.get("/api/lessons/{lesson_id}/artifacts")
def api_list_artifacts(
    lesson_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    if not db.get_lesson_row(user["id"], lesson_id):
        raise HTTPException(status_code=404, detail="Lesson not found.")
    lesson_dir = cfg.lesson_dir(user["id"], lesson_id)
    return {
        "artifacts": list_lesson_artifacts(lesson_dir),
        "artifact_token": signer.sign_artifact_scope(user["id"], lesson_id),
        "artifact_origin": cfg.artifact_origin,
    }


@router.delete("/api/lessons/{lesson_id}/artifacts/{slug}")
def api_delete_artifact(
    lesson_id: str,
    slug: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    if not SLUG_RE.match(slug):
        raise HTTPException(status_code=400, detail="Invalid artifact slug.")
    if not db.get_lesson_row(user["id"], lesson_id):
        raise HTTPException(status_code=404, detail="Lesson not found.")
    lesson_dir = cfg.lesson_dir(user["id"], lesson_id)
    target = (lesson_dir / "artifacts" / slug).resolve()
    root = (lesson_dir / "artifacts").resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Invalid artifact path.") from exc
    if target.is_dir():
        shutil.rmtree(target, ignore_errors=True)
    return {"ok": True, "artifacts": list_lesson_artifacts(lesson_dir)}


@router.post("/api/lessons/{lesson_id}/quiz")
def api_create_quiz(
    lesson_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    check_usage_caps(cfg, db, user)
    bundle = db.get_lesson_bundle(user["id"], lesson_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Lesson not found.")
    questions, usage, model_used = learn_ai.generate_quiz(
        cfg,
        lesson_bundle=bundle,
    )
    if usage.get("total_tokens"):
        db.record_usage(user["id"], workflow="quiz_generate", model=model_used, usage=usage)
    quiz = db.create_quiz(user["id"], lesson_id, questions=questions, model_used=model_used)
    return {"quiz": quiz}


@router.post("/api/quizzes/{quiz_id}/submit")
def api_submit_quiz(
    quiz_id: str,
    body: QuizSubmitRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    quiz = db.get_quiz(user["id"], quiz_id)
    if not quiz:
        raise HTTPException(status_code=404, detail="Quiz not found.")
    lesson = db.get_lesson_row(user["id"], quiz["lesson_id"])
    lesson_title = str(lesson["title"]) if lesson else "Lesson"

    graded: dict[str, Any] = {}
    score = 0
    total = 0

    for q in quiz["questions"]:
        qid = str(q["id"])
        raw_ans = body.answers.get(qid)
        if q["type"] == "mc":
            total += 1
            chosen = (
                int(raw_ans)
                if isinstance(raw_ans, (int, float)) or (isinstance(raw_ans, str) and raw_ans.isdigit())
                else -1
            )
            is_right = chosen == int(q["correct_index"])
            if is_right:
                score += 1
            graded[qid] = {
                "type": "mc",
                "chosen_index": chosen,
                "correct_index": int(q["correct_index"]),
                "correct": is_right,
                "explanation": q["explanation"],
            }
        else:
            text_ans = str(raw_ans or "").strip()
            if not text_ans:
                graded[qid] = {
                    "type": "short",
                    "answer": "",
                    "skipped": True,
                    "verdict": "skipped",
                    "feedback": "Skipped — here is the key takeaway if you want to save it as a card.",
                    "ideal_takeaway": q["explanation"],
                }
            else:
                total += 1
                res, usage, model_used = learn_ai.grade_short_answer(
                    cfg,
                    lesson_title=lesson_title,
                    question=q["prompt"],
                    reference_answer=q["explanation"],
                    user_answer=text_ans,
                )
                if usage.get("total_tokens"):
                    db.record_usage(user["id"], workflow="quiz_grade", model=model_used, usage=usage)
                if res["verdict"] == "strong":
                    score += 1
                graded[qid] = {
                    "type": "short",
                    "answer": text_ans,
                    "skipped": False,
                    "verdict": res["verdict"],
                    "feedback": res["feedback"],
                    "ideal_takeaway": res["ideal_takeaway"],
                }

    updated = db.save_quiz_result(
        user["id"],
        quiz_id,
        answers=graded,
        score=score,
        total=max(1, total),
        complete=True,
    )
    return {"quiz": updated}
