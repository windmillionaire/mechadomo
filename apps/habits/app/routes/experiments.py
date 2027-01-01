from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.analytics import build_analytics_bundle
from app.catalog import CATALOG_BY_KEY, EFFORTS, EXPERIMENT_CATALOG, GOALS, deal_experiments, normalize_effort
from app.extractor import design_experiment_locally
from app.presets import normalize_metric
from app.routes.deps import (
    check_usage_limits,
    fire_focus_push_mark_done,
    get_current_user,
    get_runtime,
    parse_extract_request,
    sync_health_metrics_for_user,
    user_tz,
    validate_date,
)
from app.routes.reminders import resync_user_push_safe
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.tz import today_in_tz, today_iso_in_tz

router = APIRouter()


class CatalogIdeaCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=140)
    rule_text: str = ""
    why_it_helps: str = ""
    goal: str = "custom"
    effort: str = "low"
    kind: str = "lever"
    cadence: str = ""
    target_metric: str = ""
    track_time: bool = False
    target_days: int = 7


class GenerateIdeasRequest(BaseModel):
    hint: str = Field(default="", max_length=240)


class DesignExperimentRequest(BaseModel):
    goal_text: str = Field(default="", max_length=400)
    preset_hint: str = Field(default="", max_length=40)


class ExperimentCreateRequest(BaseModel):
    catalog_key: str = ""
    title: str = ""
    rule_text: str = ""
    why_it_helps: str = ""
    goal: str = "custom"
    effort: str = ""
    lift: str = ""
    kind: str = "lever"
    cadence: str = ""
    variable_config: dict[str, Any] | None = None
    variable: dict[str, Any] | None = None
    outcome_config: dict[str, Any] | None = None
    outcome: dict[str, Any] | None = None
    target_metric: str = ""
    track_time: bool = False
    status: str = "active"
    waiting_on_experiment_id: str = ""
    parent_experiment_id: str = ""
    evidence_summary: str = ""
    start_date: str = ""
    target_days: int = 7
    metric: dict[str, Any] | None = None
    reminder_time: str = ""
    reminder_days: list[int] | None = None
    reminder_skip_if_done: bool = True


class ExperimentPatchRequest(BaseModel):
    title: str | None = None
    rule_text: str | None = None
    why_it_helps: str | None = None
    goal: str | None = None
    effort: str | None = None
    lift: str | None = None
    kind: str | None = None
    cadence: str | None = None
    variable_config: dict[str, Any] | None = None
    variable: dict[str, Any] | None = None
    outcome_config: dict[str, Any] | None = None
    outcome: dict[str, Any] | None = None
    target_metric: str | None = None
    track_time: bool | None = None
    status: str | None = None
    waiting_on_experiment_id: str | None = None
    parent_experiment_id: str | None = None
    evidence_summary: str | None = None
    start_date: str | None = None
    target_days: int | None = None
    verdict_helped: str | None = None
    verdict_effort: str | None = None
    verdict_note: str | None = None
    rotate_days: int | None = None
    rotate_after_date: str | None = None


class ExperimentExtendRequest(BaseModel):
    days: int = Field(default=7, ge=1, le=30)


class ExperimentCheckinRequest(BaseModel):
    local_date: str = ""
    status: str = "done"
    helpful: str = ""
    logged_time: str = ""
    variable_num: float | None = None
    note: str = ""


class ExperimentSessionCreateRequest(BaseModel):
    local_date: str = ""
    occurred_at: str = ""
    time_label: str = ""
    exposure: str = "with"
    outcome_num: float
    variable_num: float | None = None
    note: str = ""


class ExperimentSessionPatchRequest(BaseModel):
    local_date: str | None = None
    time_label: str | None = None
    exposure: str | None = None
    outcome_num: float | None = None
    variable_num: float | None = None
    note: str | None = None


class ExperimentRetestRequest(BaseModel):
    target_days: int | None = Field(default=None, ge=3, le=90)
    start_date: str = ""


@router.get("/api/catalog/deal")
def get_catalog_deal(
    request: Request,
    goal: str = Query(default="all"),
    effort: str = Query(default=""),
    lift: str = Query(default=""),
    exclude: str = Query(default=""),
    count: int = Query(default=3, ge=1, le=6),
    today: str = Query(default=""),
    window_days: int = Query(default=30, ge=7, le=90),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    tz = user_tz(rt, request, uid)
    experiments = rt.db.list_experiments(uid)
    existing = {str(e["catalog_key"]) for e in experiments if e.get("catalog_key")}
    custom_ideas = rt.db.list_custom_ideas(uid)
    today_str = validate_date(today, fallback=today_iso_in_tz(tz))
    since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days))).isoformat()
    gm = rt.db.get_goal_and_metrics(uid)
    analytics = build_analytics_bundle(
        daily_logs=rt.db.list_daily_logs(uid, since_date=since, limit=120),
        pulses=rt.db.list_pulses(uid, since_date=since, limit=1000),
        experiments=experiments,
        checkins=rt.db.list_experiment_checkins(uid, since_date=since),
        today_str=today_str,
        window_days=window_days,
        user_tags=rt.db.list_user_tags(uid),
        metric_values=rt.db.list_metric_values(uid, since_date=since, limit=1000),
        metrics_config=gm["metrics"],
        goal_preset=gm["goal_preset"],
        goal_statement=gm["goal_statement"],
        facet_config=rt.db.get_facet_config(uid),
        tz_name=tz,
    )
    excluded = {k.strip() for k in exclude.split(",") if k.strip()}
    chosen_effort = (effort or lift or "all").strip().lower()
    result = deal_experiments(
        existing_catalog_keys=existing,
        goal=goal.strip().lower(),
        effort=chosen_effort,
        exclude_keys=excluded,
        count=count,
        custom_ideas=custom_ideas,
        analytics=analytics,
        preset_key=gm["goal_preset"],
    )
    return {**result, "goals": GOALS, "efforts": EFFORTS}


@router.post("/api/ideas/generate")
async def generate_ideas_for_goal(
    request: Request,
    req: GenerateIdeasRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    auth_mode = rt.coach.auth_mode_for_role(user["role"])
    await asyncio.to_thread(check_usage_limits, rt, user, auth_mode)

    def _gather() -> dict[str, Any]:
        gm = rt.db.get_goal_and_metrics(uid)
        exps = rt.db.list_experiments(uid)
        daily_logs = rt.db.list_daily_logs(uid, limit=20)
        pulses = rt.db.list_pulses(uid, limit=30)
        notes = [str(d.get("note") or "").strip() for d in daily_logs if str(d.get("note") or "").strip()]
        notes.extend(str(p.get("note") or "").strip() for p in pulses if str(p.get("note") or "").strip())
        return {
            "goal_preset": gm["goal_preset"],
            "goal_statement": gm["goal_statement"],
            "metrics": gm["metrics"],
            "active_titles": [e["title"] for e in exps if e["status"] == "active"],
            "habit_titles": [e["title"] for e in exps if e["status"] == "playbook"],
            "archived_titles": [e["title"] for e in exps if e["status"] == "archived"],
            "recent_notes": notes[:10],
        }

    ctx = await asyncio.to_thread(_gather)
    try:
        res = await asyncio.to_thread(
            rt.extractor.generate_experiment_ideas,
            goal_preset=ctx["goal_preset"],
            goal_statement=ctx["goal_statement"],
            metrics=ctx["metrics"],
            active_titles=ctx["active_titles"],
            habit_titles=ctx["habit_titles"],
            archived_titles=ctx["archived_titles"],
            recent_notes=ctx["recent_notes"],
            user_hint=req.hint,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    saved: list[dict[str, Any]] = []
    for idea in res.get("ideas") or []:
        saved.append(
            rt.db.create_custom_idea(
                uid,
                {**idea, "source": "advisor"},
            )
        )
    return {
        "ok": True,
        "ideas": saved,
        "model": str(res.get("model") or "gemini-helium"),
    }


@router.get("/api/catalog/all")
def get_catalog_all(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    existing = {
        str(e["catalog_key"]): e["status"]
        for e in rt.db.list_experiments(uid)
        if e.get("catalog_key")
    }
    custom_ideas = rt.db.list_custom_ideas(uid)
    items = [
        {
            **idea,
            "effort": normalize_effort(idea.get("effort")),
            "is_custom": True,
            "user_status": existing.get(idea["key"], ""),
        }
        for idea in custom_ideas
    ] + [
        {**item, "is_custom": False, "source": "builtin", "user_status": existing.get(item["key"], "")}
        for item in EXPERIMENT_CATALOG
    ]
    return {"items": items, "goals": GOALS, "efforts": EFFORTS}


@router.post("/api/catalog/ideas")
def create_catalog_idea(
    request: Request,
    req: CatalogIdeaCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    try:
        idea = rt.db.create_custom_idea(user["id"], {**req.model_dump(), "source": "user"})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"idea": idea}


@router.delete("/api/catalog/ideas/{idea_id}")
def delete_catalog_idea(
    request: Request,
    idea_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    if not rt.db.delete_custom_idea(user["id"], idea_id):
        raise HTTPException(status_code=404, detail="Idea not found.")
    return {"ok": True}


@router.get("/api/experiments")
def list_experiments(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    rt = get_runtime(request)
    return {"experiments": rt.db.list_experiments(user["id"])}


@router.post("/api/experiments/design")
async def design_experiment_guided(
    request: Request,
    req: DesignExperimentRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Guided agent experimental designer: proposes 2–3 structured N-of-1 study options."""
    rt = get_runtime(request)
    uid = user["id"]
    goal_text = str(req.goal_text or "").strip()[:400]
    preset_hint = str(req.preset_hint or "").strip().lower()[:40]
    if not goal_text and not preset_hint:
        raise HTTPException(status_code=400, detail="Tell me what you want to improve or pick a preset.")

    health_bridge_cfg = bool(
        rt.bridge_hub is not None and "health" in rt.bridge_hub.configured_apps()
    )

    def _gather() -> dict[str, Any]:
        gm = rt.db.get_goal_and_metrics(uid)
        exps = rt.db.list_experiments(uid)
        daily_logs = rt.db.list_daily_logs(uid, limit=14)
        pulses = rt.db.list_pulses(uid, limit=20)
        notes = [str(d.get("note") or "").strip() for d in daily_logs if str(d.get("note") or "").strip()]
        notes.extend(str(p.get("note") or "").strip() for p in pulses if str(p.get("note") or "").strip())
        return {
            "metrics": gm["metrics"],
            "active_experiments": [e for e in exps if e["status"] == "active"],
            "habit_titles": [e["title"] for e in exps if e["status"] == "playbook"],
            "archived_titles": [e["title"] for e in exps if e["status"] == "archived"],
            "all_titles": {e["title"] for e in exps},
            "recent_notes": notes[:8],
        }

    ctx = await asyncio.to_thread(_gather)
    used_ai = False
    fallback_reason = ""
    design: dict[str, Any] | None = None

    auth_mode = rt.coach.auth_mode_for_role(user["role"])
    try:
        await asyncio.to_thread(check_usage_limits, rt, user, auth_mode)
        design = await asyncio.to_thread(
            rt.extractor.design_experiment,
            goal_text=goal_text or f"Improve {preset_hint}",
            preset_hint=preset_hint,
            existing_metrics=ctx["metrics"],
            health_bridge_configured=health_bridge_cfg,
            active_experiments=ctx["active_experiments"],
            habit_titles=ctx["habit_titles"],
            archived_titles=ctx["archived_titles"],
            recent_notes=ctx["recent_notes"],
        )
        used_ai = True
    except HTTPException as exc:
        fallback_reason = str(exc.detail or "AI budget limit reached")
    except ExtractionError as exc:
        fallback_reason = str(exc)
    except Exception:
        fallback_reason = "AI designer temporarily unavailable"

    if not design:
        design = design_experiment_locally(
            goal_text=goal_text,
            preset_hint=preset_hint,
            existing_metrics=ctx["metrics"],
            health_bridge_configured=health_bridge_cfg,
            active_experiments=ctx["active_experiments"],
            exclude_titles=ctx["all_titles"],
        )

    return {
        "ok": True,
        "used_ai": used_ai,
        "fallback_reason": fallback_reason,
        "health_bridge_configured": health_bridge_cfg,
        "summary": design.get("summary", ""),
        "confounding_note": design.get("confounding_note", ""),
        "options": design.get("options", []),
    }


@router.post("/api/experiments")
def create_experiment(
    request: Request,
    req: ExperimentCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    tz = user_tz(rt, request, uid)
    data = req.model_dump(exclude={"metric", "reminder_time", "reminder_days", "reminder_skip_if_done"})
    tpl: dict[str, Any] | None = None
    if req.catalog_key:
        if req.catalog_key in CATALOG_BY_KEY:
            tpl = CATALOG_BY_KEY[req.catalog_key]
        else:
            tpl = next((i for i in rt.db.list_custom_ideas(uid) if i["key"] == req.catalog_key), None)
    if tpl:
        data["title"] = req.title.strip() or tpl["title"]
        data["rule_text"] = req.rule_text.strip() or tpl["rule_text"]
        data["why_it_helps"] = req.why_it_helps.strip() or tpl.get("why_it_helps", "")
        data["goal"] = tpl["goal"]
        data["effort"] = normalize_effort(tpl.get("effort"))
        data["kind"] = "lever"
        data["cadence"] = req.cadence or str(tpl.get("cadence") or ("session" if req.kind == "tactic" else "daily"))
        data["target_metric"] = req.target_metric or str(tpl.get("target_metric") or "")
        data["track_time"] = bool(req.track_time or tpl.get("track_time"))
        data["target_days"] = req.target_days or tpl.get("target_days", 7)
    else:
        data["effort"] = normalize_effort(req.effort or req.lift or "low")
    if not str(data.get("title") or "").strip():
        raise HTTPException(status_code=400, detail="Experiment title is required.")
    data["start_date"] = validate_date(req.start_date, fallback=today_iso_in_tz(tz))

    # Atomically attach/enable the experiment's target outcome metric when supplied
    health_bridge_cfg = bool(
        rt.bridge_hub is not None and "health" in rt.bridge_hub.configured_apps()
    )
    raw_outcome_metric = req.outcome_config or req.outcome or req.metric
    needs_health_sync = False
    v_spec = req.variable_config or req.variable
    if isinstance(v_spec, dict) and str(v_spec.get("source") or "").lower() == "health":
        needs_health_sync = True

    if raw_outcome_metric and isinstance(raw_outcome_metric, dict):
        norm_m = normalize_metric(raw_outcome_metric)
        if norm_m is not None:
            gm = rt.db.get_goal_and_metrics(uid)
            cur_metrics = list(gm["metrics"])
            existing_idx = next(
                (idx for idx, m in enumerate(cur_metrics) if m["key"] == norm_m["key"]),
                None,
            )
            if existing_idx is not None:
                cur_metrics[existing_idx] = {**cur_metrics[existing_idx], **norm_m, "enabled": True}
            else:
                cur_metrics.append({**norm_m, "enabled": True})
            rt.db.update_goal_and_metrics(
                uid,
                metrics=cur_metrics,
                health_bridge_available=health_bridge_cfg,
            )
            data["target_metric"] = norm_m["key"]
            data["outcome_config"] = norm_m
            if norm_m.get("source") == "health":
                needs_health_sync = True

    created = rt.db.create_experiment(uid, data)
    if health_bridge_cfg and needs_health_sync:
        gm_after = rt.db.get_goal_and_metrics(uid)
        sync_health_metrics_for_user(
            rt, user, gm_after["metrics"], force=True, experiments=rt.db.list_experiments(uid)
        )

    # Optional auto-linked reminder from guided designer
    rem_time = str(req.reminder_time or "").strip()
    created_reminder: dict[str, Any] | None = None
    if rem_time:
        try:
            is_habit = str(created.get("status") or "") == "playbook"
            created_reminder = rt.db.create_reminder(
                uid,
                {
                    "target_type": "habit" if is_habit else "experiment",
                    "target_id": created["id"],
                    "title": created["title"],
                    "body": str(created.get("rule_text") or "")[:260],
                    "time_hhmm": rem_time,
                    "days_of_week": req.reminder_days if isinstance(req.reminder_days, list) else [],
                    "skip_if_done": bool(req.reminder_skip_if_done),
                    "enabled": True,
                    "url": "/#tab=habits" if is_habit else f"/#tab=experiments&exp={created['id']}",
                },
                upsert_by_target=True,
            )
            resync_user_push_safe(request, user)
        except ValueError:
            pass

    return {"experiment": created, "reminder": created_reminder}


@router.post("/api/experiments/extract")
async def extract_experiment_from_input(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    file_bytes, mime_type, filename, text, mode = await parse_extract_request(
        request, empty_detail="Paste a therapy note, ADHD tip screenshot, or idea first."
    )
    auth_mode = rt.coach.auth_mode_for_role(user["role"])
    await asyncio.to_thread(check_usage_limits, rt, user, auth_mode)
    clean_mode = "habit" if str(mode or "").strip().lower() == "habit" else "experiment"
    try:
        res = await asyncio.to_thread(
            rt.extractor.extract_experiment,
            raw_bytes=file_bytes,
            mime_type=mime_type,
            filename=filename,
            snippet_text=text,
            mode=clean_mode,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {
        "ok": True,
        "extracted": res.get("extracted") or {},
        "model": str(res.get("model") or "gemini-helium"),
        "photo_purged": bool(file_bytes),
    }


@router.patch("/api/experiments/{experiment_id}")
def patch_experiment(
    request: Request,
    experiment_id: str,
    req: ExperimentPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    today_dt = today_in_tz(tz)
    updates = req.model_dump(exclude_none=True)
    if "start_date" in updates:
        updates["start_date"] = validate_date(updates["start_date"], fallback=today_dt.isoformat())

    # When graduating to Habits without an explicit evidence_summary, snapshot current trial evidence
    if updates.get("status") == "playbook" and not updates.get("evidence_summary"):
        existing = rt.db.get_experiment(user["id"], experiment_id)
        if existing and not existing.get("evidence_summary") and existing.get("target_metric"):
            uid = user["id"]
            today_str = today_dt.isoformat()
            since = (today_dt - timedelta(days=90)).isoformat()
            gm = rt.db.get_goal_and_metrics(uid)
            bundle = build_analytics_bundle(
                daily_logs=rt.db.list_daily_logs(uid, since_date=since, limit=120),
                pulses=rt.db.list_pulses(uid, since_date=since, limit=800),
                experiments=[existing],
                checkins=rt.db.list_experiment_checkins(uid, experiment_id=experiment_id, since_date=since),
                today_str=today_str,
                window_days=90,
                user_tags=rt.db.list_user_tags(uid),
                metric_values=rt.db.list_metric_values(uid, since_date=since, limit=1500),
                metrics_config=gm["metrics"],
                goal_preset=gm["goal_preset"],
                goal_statement=gm["goal_statement"],
                facet_config=rt.db.get_facet_config(uid),
                tz_name=tz,
                experiment_sessions=rt.db.list_experiment_sessions(uid, experiment_id=experiment_id, since_date=since),
                health_daily_cache=rt.db.list_health_daily_cache(uid, since_date=since),
                health_catalog=rt.db.get_cached_health_catalog(uid),
            )
            ev_exp = next((e for e in bundle["experiments"] if e["id"] == experiment_id), None)
            if ev_exp:
                imp = ev_exp.get("impact") or {}
                t_lbl = str(ev_exp.get("target_metric_label") or "")
                delta = imp.get("delta")
                if ev_exp.get("cadence") == "session" and ev_exp.get("session_count", 0) > 0:
                    if delta is not None and imp.get("sufficient"):
                        sign = "+" if delta > 0 else ""
                        updates["evidence_summary"] = f"{t_lbl} {sign}{delta:.2f} · {ev_exp['session_count']} sessions"
                    else:
                        updates["evidence_summary"] = f"{t_lbl} · {ev_exp['session_count']} sessions"
                elif delta is not None and imp.get("sufficient"):
                    unit = str(imp.get("target_unit") or "").strip()
                    sep = "" if (not unit or unit.startswith("/")) else " "
                    sign = "+" if delta > 0 else ""
                    updates["evidence_summary"] = f"{t_lbl} {sign}{delta:.1f}{sep}{unit} · {ev_exp.get('total_done', 0)}d trial".strip()
                elif ev_exp.get("total_done", 0) > 0:
                    updates["evidence_summary"] = f"{t_lbl} · {ev_exp['total_done']}d trial"

    updated = rt.db.update_experiment(user["id"], experiment_id, updates, today_date=today_dt)
    if not updated:
        raise HTTPException(status_code=404, detail="Experiment not found.")

    health_bridge_cfg = bool(
        rt.bridge_hub is not None and "health" in rt.bridge_hub.configured_apps()
    )
    raw_outcome_patch = updates.get("outcome_config") or updates.get("outcome")
    needs_health_sync = isinstance(updated.get("variable_config"), dict) and (
        str(updated["variable_config"].get("source") or "").lower() == "health"
    )
    if isinstance(raw_outcome_patch, dict) and raw_outcome_patch:
        norm_m = normalize_metric(raw_outcome_patch)
        if norm_m is not None:
            gm = rt.db.get_goal_and_metrics(user["id"])
            cur_metrics = list(gm["metrics"])
            existing_idx = next(
                (idx for idx, m in enumerate(cur_metrics) if m["key"] == norm_m["key"]),
                None,
            )
            if existing_idx is not None:
                cur_metrics[existing_idx] = {**cur_metrics[existing_idx], **norm_m, "enabled": True}
            else:
                cur_metrics.append({**norm_m, "enabled": True})
            rt.db.update_goal_and_metrics(
                user["id"],
                metrics=cur_metrics,
                health_bridge_available=health_bridge_cfg,
            )
            if norm_m.get("source") == "health":
                needs_health_sync = True

    if health_bridge_cfg and needs_health_sync and ("variable_config" in updates or "variable" in updates or "outcome_config" in updates or "outcome" in updates or "target_metric" in updates):
        gm_after = rt.db.get_goal_and_metrics(user["id"])
        sync_health_metrics_for_user(
            rt, user, gm_after["metrics"], force=True, experiments=rt.db.list_experiments(user["id"])
        )

    if str(updated.get("status") or "") in {"shelved", "archived"}:
        if rt.db.disable_reminders_for_target(user["id"], experiment_id) > 0:
            resync_user_push_safe(request, user)
    return {"experiment": updated}


@router.post("/api/experiments/{experiment_id}/retest")
def retest_habit_as_experiment(
    request: Request,
    experiment_id: str,
    req: ExperimentRetestRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Spawn a new linked active experiment from a Habit while keeping the Habit card intact."""
    rt = get_runtime(request)
    uid = user["id"]
    tz = user_tz(rt, request, uid)
    source_exp = rt.db.get_experiment(uid, experiment_id)
    if not source_exp:
        raise HTTPException(status_code=404, detail="Habit or experiment not found.")
    # If an active retest already exists for this habit, return it instead of duplicating
    existing_retest = next(
        (
            e
            for e in rt.db.list_experiments(uid)
            if e.get("parent_experiment_id") == experiment_id and e.get("status") in {"active", "queued"}
        ),
        None,
    )
    if existing_retest is not None:
        return {"experiment": existing_retest, "already_active": True}

    start_iso = validate_date(req.start_date, fallback=today_iso_in_tz(tz))
    gm = rt.db.get_goal_and_metrics(uid)
    default_metric = str(source_exp.get("target_metric") or "") or (
        gm["metrics"][0]["key"] if gm.get("metrics") else "focus"
    )
    created = rt.db.create_experiment(
        uid,
        {
            "catalog_key": source_exp.get("catalog_key") or "",
            "title": source_exp["title"],
            "rule_text": source_exp.get("rule_text") or source_exp["title"],
            "why_it_helps": source_exp.get("why_it_helps") or "",
            "goal": source_exp.get("goal") or "custom",
            "effort": source_exp.get("lift") or "low",
            "kind": "lever",
            "cadence": source_exp.get("cadence") or "daily",
            "variable_config": source_exp.get("variable_config"),
            "outcome_config": source_exp.get("outcome_config"),
            "target_metric": default_metric,
            "track_time": bool(source_exp.get("track_time")),
            "parent_experiment_id": experiment_id,
            "status": "active",
            "start_date": start_iso,
            "target_days": int(req.target_days or source_exp.get("target_days") or 7),
        },
    )
    return {"experiment": created, "already_active": False}


@router.post("/api/experiments/{experiment_id}/extend")
def extend_experiment(
    request: Request,
    experiment_id: str,
    req: ExperimentExtendRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    today_dt = today_in_tz(tz)
    try:
        updated = rt.db.extend_experiment(
            user["id"],
            experiment_id,
            days=req.days,
            today_date=today_dt,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Experiment not found.")
    start_d = date.fromisoformat(str(updated["start_date"])[:10])
    target_end_date = (start_d + timedelta(days=max(1, int(updated["target_days"])) - 1)).isoformat()
    return {
        "experiment": updated,
        "extended_by": req.days,
        "target_end_date": target_end_date,
    }


@router.delete("/api/experiments/{experiment_id}")
def delete_experiment(
    request: Request,
    experiment_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    if not rt.db.delete_experiment(user["id"], experiment_id):
        raise HTTPException(status_code=404, detail="Experiment not found.")
    if rt.db.delete_reminders_for_target(user["id"], experiment_id) > 0:
        resync_user_push_safe(request, user)
    return {"ok": True}


@router.put("/api/experiments/{experiment_id}/checkin")
def put_experiment_checkin(
    request: Request,
    experiment_id: str,
    req: ExperimentCheckinRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    day = validate_date(req.local_date, fallback=today_iso_in_tz(tz))
    saved = rt.db.upsert_experiment_checkin(
        user["id"],
        experiment_id,
        day,
        req.status,
        req.note,
        helpful=req.helpful,
        logged_time=req.logged_time,
        variable_num=req.variable_num,
    )
    if not saved:
        raise HTTPException(status_code=404, detail="Experiment not found.")
    if str(req.status or "").strip().lower() in {"done", "partial", "skipped"}:
        fire_focus_push_mark_done(rt, user["email"], day, slot=experiment_id.strip().lower())
    return {"checkin": saved}


@router.post("/api/experiments/{experiment_id}/sessions")
def post_experiment_session(
    request: Request,
    experiment_id: str,
    req: ExperimentSessionCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    day = validate_date(req.local_date, fallback=today_iso_in_tz(tz))
    saved = rt.db.create_experiment_session(
        user["id"],
        experiment_id,
        local_date=day,
        exposure=req.exposure,
        outcome_num=req.outcome_num,
        variable_num=req.variable_num,
        occurred_at=req.occurred_at,
        time_label=req.time_label,
        note=req.note,
    )
    if not saved:
        raise HTTPException(status_code=404, detail="Experiment not found.")
    fire_focus_push_mark_done(rt, user["email"], day, slot=experiment_id.strip().lower())
    return {"session": saved}


@router.patch("/api/experiments/{experiment_id}/sessions/{session_id}")
def patch_experiment_session(
    request: Request,
    experiment_id: str,
    session_id: str,
    req: ExperimentSessionPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    updates = req.model_dump(exclude_unset=True)
    if "local_date" in updates and updates["local_date"] is not None:
        updates["local_date"] = validate_date(str(updates["local_date"]), fallback=today_iso_in_tz(tz))
    updated = rt.db.update_experiment_session(user["id"], experiment_id, session_id, updates)
    if not updated:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"session": updated}


@router.delete("/api/experiments/{experiment_id}/sessions/{session_id}")
def delete_experiment_session(
    request: Request,
    experiment_id: str,
    session_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    if not rt.db.delete_experiment_session(user["id"], session_id):
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"ok": True}


@router.delete("/api/experiments/{experiment_id}/checkin/{local_date}")
def delete_experiment_checkin(
    request: Request,
    experiment_id: str,
    local_date: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    rt.db.delete_experiment_checkin(
        user["id"], experiment_id, validate_date(local_date, fallback=today_iso_in_tz(tz))
    )
    return {"ok": True}
