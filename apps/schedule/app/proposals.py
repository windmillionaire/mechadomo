"""Canonical Proposal Envelope v1 registry and 10s compensating Undo handlers for Schedule."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import BaseModel, Field

from app.db import ScheduleDB
from toolbox_core.proposals import ProposalApplyResult, ProposalError, ProposalRegistry

PROPOSAL_FENCE_TAG = "schedule-proposal"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class ScheduleProposalContext:
    user_id: str
    db: ScheduleDB
    today_iso: str = ""


class AddTasksPayload(BaseModel):
    tasks: list[dict[str, Any]] = Field(default_factory=list, description="Tasks to create.")


class BreakDownTaskPayload(BaseModel):
    task_id: str = Field(default="", description="Existing task ID to split.")
    task_title: str = Field(default="", description="Existing task title fallback.")
    id: str = Field(default="", description="Alias for task_id.")
    title: str = Field(default="", description="Alias for task_title.")
    replace_original: bool = Field(default=True, description="Mark original task dropped when split.")
    chunks: list[dict[str, Any]] = Field(default_factory=list, description="Smaller task chunks to create.")


class RebalanceDaysPayload(BaseModel):
    moves: list[dict[str, Any]] = Field(default_factory=list, description="Task reschedule updates.")


class UpdateDayCapacityPayload(BaseModel):
    days: list[dict[str, Any]] = Field(default_factory=list, description="Day capacity/anchor updates.")


class ParkToBacklogPayload(BaseModel):
    action: str = Field(default="backlog", description="'backlog' or 'drop'.")
    tasks: list[Any] = Field(default_factory=list, description="Tasks to move to Backlog or drop.")
    task_ids: list[Any] = Field(default_factory=list, description="Alias list of task IDs.")


def _validate_iso_date(raw: Any) -> str:
    txt = str(raw or "").strip()
    if not txt:
        return ""
    if not _DATE_RE.match(txt):
        raise ProposalError(f"Invalid date {txt!r}; expected YYYY-MM-DD.", status_code=400)
    try:
        date.fromisoformat(txt)
    except ValueError as exc:
        raise ProposalError(f"Invalid calendar date {txt!r}.", status_code=400) from exc
    return txt


def resolve_task_id(tasks: list[dict[str, Any]], raw: Any) -> str:
    """Resolve a task ID or title reference against the user's open tasks."""
    if isinstance(raw, str):
        val = raw.strip()
        if any(t["id"] == val for t in tasks):
            return val
        low = val.lower()
        for t in tasks:
            if t["title"].strip().lower() == low:
                return t["id"]
        return ""
    if isinstance(raw, dict):
        tid = str(raw.get("task_id") or raw.get("id") or "").strip()
        if tid and any(t["id"] == tid for t in tasks):
            return tid
        title = str(raw.get("task_title") or raw.get("title") or "").strip().lower()
        if title:
            for t in tasks:
                if t["title"].strip().lower() == title:
                    return t["id"]
            for t in tasks:
                if title in t["title"].strip().lower():
                    return t["id"]
    return ""


def _snapshot_task(task: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": task["id"],
        "scheduled_date": task["scheduled_date"],
        "time_slot": task["time_slot"],
        "est_minutes": int(task["est_minutes"]),
        "tier": task["tier"],
        "status": task["status"],
        "sort_order": int(task["sort_order"]),
        "rollover_count": int(task["rollover_count"]),
        "completed_at": task.get("completed_at", ""),
    }


def _apply_add_tasks(payload: AddTasksPayload, ctx: ScheduleProposalContext) -> ProposalApplyResult:
    created: list[dict[str, Any]] = []
    for item in payload.tasks:
        if not isinstance(item, dict) or not str(item.get("title") or "").strip():
            continue
        sdate = _validate_iso_date(item.get("scheduled_date")) if item.get("scheduled_date") else ""
        ddate = _validate_iso_date(item.get("due_date")) if item.get("due_date") else ""
        created.append(
            ctx.db.create_task(
                ctx.user_id,
                title=str(item["title"]),
                notes=str(item.get("notes") or ""),
                tier=str(item.get("tier") or "should"),
                tag=str(item.get("tag") or ""),
                effort=str(item.get("effort") or "medium"),
                est_minutes=int(item.get("est_minutes") or 30),
                due_date=ddate,
                scheduled_date=sdate,
                time_slot=str(item.get("time_slot") or "anytime"),
            )
        )
    if not created:
        raise ProposalError("No valid tasks found in proposal.", status_code=400)
    return ProposalApplyResult(
        summary=f"Added {len(created)} task{'s' if len(created) != 1 else ''}.",
        undo_payload={"created_ids": [t["id"] for t in created]},
        data={"added_count": len(created), "tasks": created},
        refresh_hints=["board"],
    )


def _undo_add_tasks(undo_payload: dict[str, Any], ctx: ScheduleProposalContext) -> ProposalApplyResult:
    created_ids = [str(tid) for tid in (undo_payload.get("created_ids") or []) if str(tid).strip()]
    removed = 0
    for tid in created_ids:
        if ctx.db.delete_task(ctx.user_id, tid):
            removed += 1
    return ProposalApplyResult(
        summary=f"Removed {removed} added task{'s' if removed != 1 else ''}.",
        data={"removed_count": removed, "removed_ids": created_ids},
        refresh_hints=["board"],
    )


def _apply_break_down_task(payload: BreakDownTaskPayload, ctx: ScheduleProposalContext) -> ProposalApplyResult:
    if not payload.chunks:
        raise ProposalError("Proposal missing chunks.", status_code=400)

    all_todo = ctx.db.list_tasks(ctx.user_id, statuses=("todo",))
    tid = resolve_task_id(all_todo, payload.model_dump())
    orig_snapshot: dict[str, Any] | None = None
    if tid:
        orig_task = ctx.db.get_task(ctx.user_id, tid)
        if orig_task:
            orig_snapshot = _snapshot_task(orig_task)
        created = ctx.db.split_task(
            ctx.user_id,
            tid,
            payload.chunks,
            replace_original=bool(payload.replace_original),
        )
    else:
        created = []
        for ch in payload.chunks:
            if isinstance(ch, dict) and str(ch.get("title") or "").strip():
                sdate = _validate_iso_date(ch.get("scheduled_date")) if ch.get("scheduled_date") else ""
                created.append(
                    ctx.db.create_task(
                        ctx.user_id,
                        title=str(ch["title"]),
                        notes=str(ch.get("notes") or ""),
                        tier=str(ch.get("tier") or "should"),
                        tag=str(ch.get("tag") or ""),
                        effort=str(ch.get("effort") or "medium"),
                        est_minutes=int(ch.get("est_minutes") or 30),
                        scheduled_date=sdate,
                        time_slot=str(ch.get("time_slot") or "anytime"),
                    )
                )
    if not created:
        raise ProposalError("Could not create breakdown chunks.", status_code=400)

    return ProposalApplyResult(
        summary=f"Created {len(created)} breakdown chunk{'s' if len(created) != 1 else ''}.",
        undo_payload={
            "created_ids": [t["id"] for t in created],
            "original_snapshot": orig_snapshot if (orig_snapshot and payload.replace_original) else None,
        },
        data={"source_task_id": tid, "created_count": len(created), "tasks": created},
        refresh_hints=["board"],
    )


def _undo_break_down_task(undo_payload: dict[str, Any], ctx: ScheduleProposalContext) -> ProposalApplyResult:
    created_ids = [str(tid) for tid in (undo_payload.get("created_ids") or []) if str(tid).strip()]
    removed = 0
    for tid in created_ids:
        if ctx.db.delete_task(ctx.user_id, tid):
            removed += 1
    orig = undo_payload.get("original_snapshot")
    restored = None
    if isinstance(orig, dict) and orig.get("id"):
        restored = ctx.db.restore_task_snapshot(ctx.user_id, str(orig["id"]), orig)
    return ProposalApplyResult(
        summary="Restored original task and removed split chunks." if restored else f"Removed {removed} split chunks.",
        data={"removed_count": removed, "restored_task": restored},
        refresh_hints=["board"],
    )


def _apply_rebalance_days(payload: RebalanceDaysPayload, ctx: ScheduleProposalContext) -> ProposalApplyResult:
    all_todo = ctx.db.list_tasks(ctx.user_id, statuses=("todo",))
    by_id = {t["id"]: t for t in all_todo}
    moved: list[dict[str, Any]] = []
    previous: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for mv in payload.moves:
        if not isinstance(mv, dict):
            continue
        tid = resolve_task_id(all_todo, mv)
        if not tid:
            continue
        updates: dict[str, Any] = {}
        if "scheduled_date" in mv:
            updates["scheduled_date"] = _validate_iso_date(mv["scheduled_date"]) if mv["scheduled_date"] else ""
        if mv.get("time_slot"):
            updates["time_slot"] = str(mv["time_slot"])
        if mv.get("est_minutes") is not None:
            updates["est_minutes"] = int(mv["est_minutes"])
        if mv.get("tier"):
            updates["tier"] = str(mv["tier"])
        if updates:
            if tid not in seen_ids and tid in by_id:
                previous.append(_snapshot_task(by_id[tid]))
                seen_ids.add(tid)
            upd = ctx.db.update_task(
                ctx.user_id,
                tid,
                updates,
                today_iso=ctx.today_iso,
                count_rollover=False,
            )
            if upd:
                moved.append(upd)

    if not moved:
        raise ProposalError("No matching tasks found to rebalance.", status_code=400)

    return ProposalApplyResult(
        summary=f"Rebalanced {len(moved)} task{'s' if len(moved) != 1 else ''}.",
        undo_payload={"previous_tasks": previous},
        data={"moved_count": len(moved), "tasks": moved},
        refresh_hints=["board"],
    )


def _undo_restore_tasks(undo_payload: dict[str, Any], ctx: ScheduleProposalContext) -> ProposalApplyResult:
    prev_list = undo_payload.get("previous_tasks") or []
    restored: list[dict[str, Any]] = []
    for snap in prev_list:
        if not isinstance(snap, dict) or not snap.get("id"):
            continue
        res = ctx.db.restore_task_snapshot(ctx.user_id, str(snap["id"]), snap)
        if res:
            restored.append(res)
    return ProposalApplyResult(
        summary=f"Restored {len(restored)} task{'s' if len(restored) != 1 else ''} to previous schedule.",
        data={"restored_count": len(restored), "tasks": restored},
        refresh_hints=["board"],
    )


def _apply_update_day_capacity(
    payload: UpdateDayCapacityPayload,
    ctx: ScheduleProposalContext,
) -> ProposalApplyResult:
    updated_days: list[dict[str, Any]] = []
    previous_days: list[dict[str, Any]] = []
    seen_dates: set[str] = set()

    for d in payload.days:
        if not isinstance(d, dict) or not d.get("date"):
            continue
        d_iso = _validate_iso_date(d["date"])
        if d_iso not in seen_dates:
            existing = ctx.db.get_day_setting(ctx.user_id, d_iso)
            previous_days.append({"date": d_iso, "existed": existing is not None, "setting": existing})
            seen_dates.add(d_iso)
        updated_days.append(
            ctx.db.upsert_day_setting(
                ctx.user_id,
                d_iso,
                available_mins=int(d["available_mins"]) if d.get("available_mins") is not None else None,
                energy=str(d["energy"]) if d.get("energy") else None,
                anchors=d.get("anchors") if isinstance(d.get("anchors"), list) else None,
                note=str(d["note"]) if d.get("note") is not None else None,
            )
        )

    if not updated_days:
        raise ProposalError("No valid day capacity updates found.", status_code=400)

    return ProposalApplyResult(
        summary=f"Updated capacity for {len(updated_days)} day{'s' if len(updated_days) != 1 else ''}.",
        undo_payload={"previous_days": previous_days},
        data={"updated_days": updated_days},
        refresh_hints=["board"],
    )


def _undo_update_day_capacity(
    undo_payload: dict[str, Any],
    ctx: ScheduleProposalContext,
) -> ProposalApplyResult:
    restored = 0
    for entry in undo_payload.get("previous_days") or []:
        if not isinstance(entry, dict) or not entry.get("date"):
            continue
        d_iso = str(entry["date"])
        if entry.get("existed") and isinstance(entry.get("setting"), dict):
            prev = entry["setting"]
            ctx.db.upsert_day_setting(
                ctx.user_id,
                d_iso,
                available_mins=prev.get("available_mins"),
                clear_available_mins=prev.get("available_mins") is None,
                energy=prev.get("energy"),
                anchors=prev.get("anchors") if isinstance(prev.get("anchors"), list) else [],
                note=prev.get("note", ""),
            )
        else:
            ctx.db.delete_day_setting(ctx.user_id, d_iso)
        restored += 1
    return ProposalApplyResult(
        summary=f"Restored capacity for {restored} day{'s' if restored != 1 else ''}.",
        data={"restored_count": restored},
        refresh_hints=["board"],
    )


def _apply_park_to_backlog(payload: ParkToBacklogPayload, ctx: ScheduleProposalContext) -> ProposalApplyResult:
    all_todo = ctx.db.list_tasks(ctx.user_id, statuses=("todo",))
    by_id = {t["id"]: t for t in all_todo}
    raw_items = payload.tasks or payload.task_ids or []
    park_action = "drop" if str(payload.action or "backlog").lower() == "drop" else "backlog"

    valid_ids: list[str] = []
    previous: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_items:
        tid = resolve_task_id(all_todo, item)
        if tid and tid not in seen:
            seen.add(tid)
            valid_ids.append(tid)
            if tid in by_id:
                previous.append(_snapshot_task(by_id[tid]))

    if not valid_ids:
        raise ProposalError("No matching tasks found to park.", status_code=400)

    updated = ctx.db.rollover_tasks(
        ctx.user_id,
        task_ids=valid_ids,
        action=park_action,
        today_iso=ctx.today_iso,
    )
    verb = "Dropped" if park_action == "drop" else "Parked"
    return ProposalApplyResult(
        summary=f"{verb} {len(updated)} task{'s' if len(updated) != 1 else ''}.",
        undo_payload={"previous_tasks": previous},
        data={"action": park_action, "updated_count": len(updated), "tasks": updated},
        refresh_hints=["board"],
    )


def build_proposal_registry(*, undo_window_seconds: float = 10.0) -> ProposalRegistry:
    """Create the canonical Schedule ProposalRegistry with 10-second compensating Undo."""
    registry = ProposalRegistry(
        app_key="schedule",
        fence_tag=PROPOSAL_FENCE_TAG,
        undo_window_seconds=undo_window_seconds,
    )

    registry.register(
        "add_tasks",
        schema=AddTasksPayload,
        description="Add one or more concrete tasks to scheduled days or Backlog.",
        apply_fn=_apply_add_tasks,
        undo_fn=_undo_add_tasks,
        risk="low",
        refresh_hints=("board",),
    )
    registry.register(
        "break_down_task",
        schema=BreakDownTaskPayload,
        description="Split a large or stuck task into smaller actionable chunks.",
        apply_fn=_apply_break_down_task,
        undo_fn=_undo_break_down_task,
        risk="low",
        refresh_hints=("board",),
    )
    registry.register(
        "rebalance_days",
        schema=RebalanceDaysPayload,
        description="Move or resize tasks across days to keep capacity realistic.",
        apply_fn=_apply_rebalance_days,
        undo_fn=_undo_restore_tasks,
        risk="low",
        refresh_hints=("board",),
    )
    registry.register(
        "update_day_capacity",
        schema=UpdateDayCapacityPayload,
        description="Update available hours, energy pace, anchors, or notes on specific days.",
        apply_fn=_apply_update_day_capacity,
        undo_fn=_undo_update_day_capacity,
        risk="low",
        refresh_hints=("board",),
    )
    registry.register(
        "park_to_backlog",
        schema=ParkToBacklogPayload,
        description="Park lower-priority tasks into Backlog or drop them.",
        apply_fn=_apply_park_to_backlog,
        undo_fn=_undo_restore_tasks,
        risk="medium",
        refresh_hints=("board",),
    )

    return registry
