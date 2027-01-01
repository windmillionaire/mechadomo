"""Curated scenario seeders and clean reset for Schedule Sample Workspace."""

from __future__ import annotations

import shutil
from datetime import date, timedelta
from typing import Any

from fastapi import Request

from app.config import Settings
from app.db import ScheduleDB
from app.routes.deps import user_today
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider
from toolbox_core.tz import today_in_tz

SCHEDULE_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Active week & routines",
        description=(
            "Balanced Today with morning/afternoon/evening slots, done & remaining tasks, "
            "upcoming week, carryover, Backlog, routines, a rolling plan, and a pending AI Advisor proposal"
        ),
        default_role="member",
    ),
    SampleScenario(
        key="overbooked",
        label="Over-capacity day & triage",
        description=(
            "Over-capacity Today bucket, multiple overdue carryovers, triage proposal, "
            "and synthetic AI usage near the member budget cap"
        ),
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Clean blank workspace for reviewing first-run routines and empty board states",
        default_role="member",
    ),
)


def reset_schedule_sample(db: ScheduleDB, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all tasks, routines, day settings, plans, advisor threads, usage rows, and files."""
    uid = str(user["id"])
    removed: dict[str, int] = {}
    with db.transaction() as conn:
        for table in (
            "tasks",
            "planning_sessions",
            "day_settings",
            "routine_presets",
            "advisor_threads",
            "usage_events",
            "user_profiles",
        ):
            cur = conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
            removed[table] = cur.rowcount
    ws_parent = cfg.users_dir / uid
    if ws_parent.is_dir():
        shutil.rmtree(ws_parent, ignore_errors=True)
    return removed


def has_schedule_sample_data(db: ScheduleDB, user: dict[str, Any]) -> bool:
    uid = str(user["id"])
    if db.list_tasks(uid):
        return True
    if db.list_threads(uid):
        return True
    return db.get_active_planning_session(uid) is not None


def _set_rollover_count(db: ScheduleDB, uid: str, task_id: str, rollover_count: int) -> None:
    with db._connect() as conn:
        conn.execute(
            "UPDATE tasks SET rollover_count = ? WHERE id = ? AND user_id = ?",
            (int(rollover_count), task_id, uid),
        )


def _seed_rich_week(db: ScheduleDB, uid: str, today: date) -> tuple[dict[str, Any], dict[str, int]]:
    today_iso = today.isoformat()
    tomorrow_iso = (today + timedelta(days=1)).isoformat()
    day2_iso = (today + timedelta(days=2)).isoformat()
    day3_iso = (today + timedelta(days=3)).isoformat()

    # Profile & custom active routine preset
    db.update_profile(
        uid,
        {
            "buffer_pct": 20,
            "default_daily_mins": 240,
            "tags": ["Work", "Project", "School", "Errand", "Health", "Fun", "Rest"],
            "notes": (
                "Best deep focus window is 9:00–11:30 AM. Keep evenings light after 7 PM "
                "and protect a 20% realism buffer so unexpected errands do not derail the day."
            ),
        },
    )
    db.create_preset(
        uid,
        name="Balanced Focus Week",
        kind="work",
        weekday_mins={"0": 240, "1": 240, "2": 240, "3": 240, "4": 210, "5": 180, "6": 150},
        anchors=[
            {
                "title": "Morning standup",
                "days": [0, 1, 2, 3, 4],
                "start_time": "09:00",
                "end_time": "09:30",
                "note": "Daily team sync",
            },
            {
                "title": "Family dinner",
                "days": [0, 1, 2, 3, 4, 5, 6],
                "start_time": "18:30",
                "end_time": "19:30",
                "note": "Unplugged evening anchor",
            },
        ],
        buffer_pct=20,
        activate=True,
    )

    # Day settings for Today (240m raw -> 192m usable) & Tomorrow (210m raw -> 168m usable)
    db.upsert_day_setting(
        uid,
        today_iso,
        available_mins=240,
        energy="normal",
        anchors=["Dentist checkup (14:00–14:45)"],
        note="Protect the morning block for deep work before the afternoon appointment.",
    )
    db.upsert_day_setting(
        uid,
        tomorrow_iso,
        available_mins=210,
        energy="normal",
        note="Lighter afternoon for errands and demo prep.",
    )

    # 1. Today's day bucket (170m active / 192m usable = 89% healthy near-capacity load)
    db.create_task(
        uid,
        title="Draft Q3 roadmap priorities",
        notes="Outline top 3 initiatives and open risks.",
        tier="must",
        tag="Work",
        effort="deep",
        est_minutes=45,
        scheduled_date=today_iso,
        time_slot="morning",
        status="done",
    )
    db.create_task(
        uid,
        title="Review architecture PR & leave feedback",
        notes="Focus on storage schema and retry boundaries.",
        tier="must",
        tag="Work",
        effort="deep",
        est_minutes=45,
        due_date=today_iso,
        scheduled_date=today_iso,
        time_slot="morning",
        status="todo",
    )
    slides_task = db.create_task(
        uid,
        title="Prepare slides for Thursday demo",
        notes="Keep to 6 slides with one live walkthrough clip.",
        tier="should",
        tag="Project",
        effort="medium",
        est_minutes=35,
        due_date=day2_iso,
        scheduled_date=today_iso,
        time_slot="afternoon",
        status="todo",
    )
    db.create_task(
        uid,
        title="Book summer flights & check seat map",
        notes="Compare nonstop morning departures.",
        tier="should",
        tag="Errand",
        effort="light",
        est_minutes=20,
        scheduled_date=today_iso,
        time_slot="afternoon",
        status="done",
    )
    db.create_task(
        uid,
        title="Evening walk & 15-min stretch",
        notes="Loop through the neighborhood park before dinner.",
        tier="want",
        tag="Health",
        effort="light",
        est_minutes=25,
        scheduled_date=today_iso,
        time_slot="evening",
        status="todo",
    )

    # 2. Recent past history (4 days back) for Rhythm calibration metrics
    past_specs = [
        (1, "Ship telemetry cleanup PR", "must", "Work", "deep", 50, "done"),
        (1, "Weekly grocery run", "should", "Errand", "light", 35, "done"),
        (2, "Write onboarding checklist doc", "must", "Work", "medium", 45, "done"),
        (2, "Strength workout", "want", "Health", "medium", 40, "done"),
        (3, "Pay utility bills & archive receipts", "should", "Errand", "light", 25, "done"),
        (4, "Sprint retro & backlog pruning", "must", "Work", "medium", 45, "done"),
    ]
    for days_ago, title, tier, tag, effort, mins, status in past_specs:
        db.create_task(
            uid,
            title=title,
            tier=tier,
            tag=tag,
            effort=effort,
            est_minutes=mins,
            scheduled_date=(today - timedelta(days=days_ago)).isoformat(),
            time_slot="morning",
            status=status,
        )

    # 3. Overdue carryover items (2 open tasks scheduled in past days)
    carry_1 = db.create_task(
        uid,
        title="Renew passport & scan old visa pages",
        notes="Form DS-82 plus photo printout.",
        tier="must",
        tag="Errand",
        effort="medium",
        est_minutes=30,
        due_date=(today + timedelta(days=4)).isoformat(),
        scheduled_date=(today - timedelta(days=2)).isoformat(),
        time_slot="afternoon",
        status="todo",
    )
    _set_rollover_count(db, uid, carry_1["id"], 2)

    carry_2 = db.create_task(
        uid,
        title="Sort garage camping bins",
        notes="Check tent stakes and stove fuel canisters.",
        tier="should",
        tag="Errand",
        effort="light",
        est_minutes=35,
        scheduled_date=(today - timedelta(days=1)).isoformat(),
        time_slot="afternoon",
        status="todo",
    )
    _set_rollover_count(db, uid, carry_2["id"], 1)

    # 4. Tomorrow & upcoming week (including a parent project split into sub-chunks)
    parent_proj = db.create_task(
        uid,
        title="Home Network Upgrade",
        notes="Switch router to Wi-Fi 7 and label patch cables.",
        tier="should",
        tag="Project",
        effort="medium",
        est_minutes=90,
        due_date=day3_iso,
        scheduled_date="",
        time_slot="anytime",
        status="todo",
    )
    db.create_task(
        uid,
        title="Label ethernet cables & map switch ports",
        tier="should",
        tag="Project",
        effort="light",
        est_minutes=30,
        scheduled_date=tomorrow_iso,
        time_slot="afternoon",
        status="done",
        parent_id=parent_proj["id"],
    )
    db.create_task(
        uid,
        title="Swap router & verify smart-home VLAN",
        tier="should",
        tag="Project",
        effort="medium",
        est_minutes=45,
        scheduled_date=tomorrow_iso,
        time_slot="morning",
        status="todo",
        parent_id=parent_proj["id"],
    )
    db.create_task(
        uid,
        title="Rehearse Thursday demo flow",
        tier="must",
        tag="Work",
        effort="medium",
        est_minutes=30,
        due_date=day2_iso,
        scheduled_date=tomorrow_iso,
        time_slot="morning",
        status="todo",
    )
    db.create_task(
        uid,
        title="Call parents & finalize Sunday brunch",
        tier="want",
        tag="Fun",
        effort="light",
        est_minutes=20,
        scheduled_date=tomorrow_iso,
        time_slot="evening",
        status="todo",
    )

    db.create_task(
        uid,
        title="Deliver Thursday product demo",
        tier="must",
        tag="Work",
        effort="deep",
        est_minutes=45,
        due_date=day2_iso,
        scheduled_date=day2_iso,
        time_slot="morning",
        status="todo",
    )
    db.create_task(
        uid,
        title="Pick up dry cleaning & drop off library books",
        tier="should",
        tag="Errand",
        effort="light",
        est_minutes=25,
        scheduled_date=day2_iso,
        time_slot="afternoon",
        status="todo",
    )
    db.create_task(
        uid,
        title="Weekly review & clear inbox to zero",
        tier="should",
        tag="Work",
        effort="medium",
        est_minutes=35,
        scheduled_date=day3_iso,
        time_slot="morning",
        status="todo",
    )
    db.create_task(
        uid,
        title="Bike ride along the river trail",
        tier="want",
        tag="Health",
        effort="medium",
        est_minutes=50,
        scheduled_date=day3_iso,
        time_slot="afternoon",
        status="todo",
    )

    # 5. Backlog / Someday items
    backlog_specs = [
        ("Audit home backup drive & test restore", "must", "Project", "medium", 40),
        ("Organize spring trip photo album", "want", "Fun", "light", 35),
        ("Compare car insurance renewal quotes", "should", "Errand", "medium", 30),
        ("Read chapter 4 of Designing Data-Intensive Apps", "want", "School", "deep", 45),
    ]
    for title, tier, tag, effort, mins in backlog_specs:
        db.create_task(
            uid,
            title=title,
            tier=tier,
            tag=tag,
            effort=effort,
            est_minutes=mins,
            scheduled_date="",
            time_slot="anytime",
            status="todo",
        )

    # 6. Rolling multi-day draft planning session
    plan = db.create_planning_session(
        uid,
        horizon_start=today_iso,
        horizon_days=3,
        brain_dump=(
            "Need to keep today realistic around the 2 PM dentist checkup, clear the overdue passport "
            "renewal before Friday, and stay fresh for Thursday's demo."
        ),
        state={
            "day_hints": [
                {"date": today_iso, "anchor": "Dentist at 2 PM — protect morning focus", "suggested_energy": "light"},
                {"date": tomorrow_iso, "anchor": "Good window for demo rehearsal", "suggested_energy": "normal"},
            ],
            "selected_backlog_ids": [],
        },
    )
    db.update_planning_session(uid, plan["id"], {"current_step": 2})

    # 7. Pre-seeded AI Advisor thread with a live pending proposal card
    thread = db.create_thread(uid, title="Protect Today's Breathing Room")
    db.add_message(
        uid,
        thread["id"],
        role="user",
        content="Today is sitting near 90% capacity with my dentist appointment. What should I shift so I finish calmly?",
    )
    asst_msg = db.add_message(
        uid,
        thread["id"],
        role="assistant",
        content=(
            "Today is at **170m out of 192m usable (89%)** once your 20% buffer is reserved. "
            "Moving **Prepare slides for Thursday demo (35m)** to tomorrow afternoon keeps your morning PR review "
            "intact while bringing Today down to a calm **70% load**.\n\n"
            "Apply the rebalance card below to shift it cleanly."
        ),
        model="gemini-4-neon-medium",
    )
    db.create_proposals(
        uid,
        thread["id"],
        asst_msg["id"],
        [
            {
                "action": "rebalance_days",
                "title": "Shift demo slides to tomorrow afternoon",
                "summary": "Frees 35m today so your afternoon around the dentist checkup stays calm.",
                "payload": {
                    "moves": [
                        {
                            "task_id": slides_task["id"],
                            "task_title": slides_task["title"],
                            "scheduled_date": tomorrow_iso,
                            "time_slot": "afternoon",
                        }
                    ]
                },
            }
        ],
    )

    return {"slides_task": slides_task}, {
        "tasks": 25,
        "presets": 3,
        "planning_sessions": 1,
        "proposals": 1,
    }


def _seed_overbooked_overlay(
    db: ScheduleDB,
    cfg: Settings,
    uid: str,
    today: date,
) -> dict[str, int]:
    today_iso = today.isoformat()
    tomorrow_iso = (today + timedelta(days=1)).isoformat()

    # Tighten Today's capacity to 150m raw (120m usable) with light energy & heavy anchors
    db.upsert_day_setting(
        uid,
        today_iso,
        available_mins=150,
        energy="light",
        anchors=["All-hands sync (10:00–11:30)", "Dentist checkup (14:00–14:45)", "School pickup (15:15)"],
        note="Packed day — needs ruthless triage before noon.",
    )

    # Pile 3 heavy tasks onto Today so load exceeds 250% of usable capacity
    heavy_1 = db.create_task(
        uid,
        title="Rewrite customer onboarding guide",
        notes="Full pass across setup screenshots and troubleshooting.",
        tier="should",
        tag="Work",
        effort="deep",
        est_minutes=75,
        scheduled_date=today_iso,
        time_slot="afternoon",
        status="todo",
    )
    heavy_2 = db.create_task(
        uid,
        title="Reconcile quarterly expense receipts",
        notes="Export card statements and match PDF invoices.",
        tier="should",
        tag="Errand",
        effort="medium",
        est_minutes=50,
        scheduled_date=today_iso,
        time_slot="afternoon",
        status="todo",
    )
    heavy_3 = db.create_task(
        uid,
        title="Fix backyard patio drip irrigation zone",
        notes="Replace cracked emitter line along planter.",
        tier="want",
        tag="Project",
        effort="medium",
        est_minutes=45,
        scheduled_date=today_iso,
        time_slot="evening",
        status="todo",
    )

    # Add 2 more overdue carryovers for triage review
    ov_1 = db.create_task(
        uid,
        title="Submit dental insurance reimbursement claim",
        tier="must",
        tag="Errand",
        effort="light",
        est_minutes=20,
        scheduled_date=(today - timedelta(days=3)).isoformat(),
        time_slot="morning",
        status="todo",
    )
    _set_rollover_count(db, uid, ov_1["id"], 3)

    ov_2 = db.create_task(
        uid,
        title="Schedule annual car inspection",
        tier="should",
        tag="Errand",
        effort="light",
        est_minutes=15,
        scheduled_date=(today - timedelta(days=2)).isoformat(),
        time_slot="afternoon",
        status="todo",
    )
    _set_rollover_count(db, uid, ov_2["id"], 2)

    # Add a triage Advisor thread with a pending park_to_backlog proposal
    triage_thread = db.create_thread(uid, title="Overbooked Day Triage")
    db.add_message(
        uid,
        triage_thread["id"],
        role="user",
        content="Today is way over capacity and I have 4 carryovers. Help me cut it back to what's actually doable.",
    )
    asst_msg = db.add_message(
        uid,
        triage_thread["id"],
        role="assistant",
        content=(
            "Today has **340m scheduled against 120m usable** — nearly 3x capacity. "
            "Let's park two non-urgent items (**patio drip irrigation** and **expense receipts**) to Backlog "
            "and shift the onboarding guide rewrite to tomorrow so your must-do PR review stays protected."
        ),
        model="gemini-4-neon-medium",
    )
    db.create_proposals(
        uid,
        triage_thread["id"],
        asst_msg["id"],
        [
            {
                "action": "park_to_backlog",
                "title": "Park 2 non-urgent tasks to Backlog",
                "summary": "Moves drip irrigation and expense receipts off Today's overloaded board.",
                "payload": {
                    "action": "backlog",
                    "tasks": [
                        {"task_id": heavy_2["id"], "task_title": heavy_2["title"]},
                        {"task_id": heavy_3["id"], "task_title": heavy_3["title"]},
                    ],
                },
            },
            {
                "action": "rebalance_days",
                "title": "Move onboarding guide rewrite to tomorrow",
                "summary": "Frees 75m today by shifting the deep writing block to tomorrow morning.",
                "payload": {
                    "moves": [
                        {
                            "task_id": heavy_1["id"],
                            "task_title": heavy_1["title"],
                            "scheduled_date": tomorrow_iso,
                            "time_slot": "morning",
                        }
                    ]
                },
            },
        ],
    )

    # Synthetic usage near member monthly cap
    limits = cfg.effective_limits()
    usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
    tok_lim = int(limits.get("member_monthly_token_limit") or 0)
    target_usd = round(usd_lim * 0.85, 2) if usd_lim > 0 else 4.25
    target_tokens = int(tok_lim * 0.85) if tok_lim > 0 else 1_700_000
    in_tok = int(target_tokens * 0.75)
    out_tok = max(1, target_tokens - in_tok)
    db.record_usage(
        uid,
        workflow="sample_triage_turn",
        model="gemini-4-neon-medium",
        auth_mode="api_key",
        input_tokens=in_tok,
        output_tokens=out_tok,
        total_tokens=target_tokens,
        cost_usd=target_usd,
    )
    return {"extra_tasks": 5, "triage_proposals": 2, "usage_events": 1}


def seed_schedule_sample(
    db: ScheduleDB,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    request: Request | None = None,
) -> dict[str, int]:
    """Seed one curated Schedule scenario into the sample user's isolated workspace."""
    uid = str(user["id"])
    if request is not None:
        today_str = user_today(request, db, uid, user_email=str(user.get("email") or ""))
        ref_today = date.fromisoformat(today_str)
    else:
        ref_today = today_in_tz("UTC")

    if scenario == "empty":
        return {"tasks": 0}

    _refs, counts = _seed_rich_week(db, uid, ref_today)
    if scenario == "overbooked":
        extra = _seed_overbooked_overlay(db, cfg, uid, ref_today)
        counts["tasks"] = counts.get("tasks", 0) + extra["extra_tasks"]
        counts["proposals"] = counts.get("proposals", 0) + extra["triage_proposals"]
        counts["usage_events"] = extra["usage_events"]
    return counts


def build_schedule_sample_provider(db: ScheduleDB, cfg: Settings) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=SCHEDULE_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_schedule_sample(db, cfg, user, scenario, request),
        reset=lambda user, _request=None: reset_schedule_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_schedule_sample_data(db, user),
    )


__all__ = [
    "SCHEDULE_SAMPLE_SCENARIOS",
    "build_schedule_sample_provider",
    "has_schedule_sample_data",
    "reset_schedule_sample",
    "seed_schedule_sample",
]
