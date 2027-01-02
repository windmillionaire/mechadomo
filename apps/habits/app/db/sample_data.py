"""Curated scenario seeders and clean reset for Habits Sample Workspace."""

from __future__ import annotations

import shutil
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import Request

from app.config import Settings
from app.db import FocusDB
from app.presets import HEALTH_BRIDGE_FIELDS
from app.routes.deps import user_tz
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider
from toolbox_core.tz import today_in_tz, zoneinfo_or_default

FOCUS_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Variable → Outcome lab (28d)",
        description="Health-synced caffeine cutoff & magnesium timing scatter, per-session With/Without brown noise trial, queued Sleep trial, and graduated Habits with clickable evidence",
        default_role="member",
    ),
    SampleScenario(
        key="student_nomed",
        label="Student focus (14d)",
        description="Fast 1–3 tap bars, per-session focus trial + daily walk trial, graduated habit with evidence, and member usage meter",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Blank Habits workspace ready for the Guided AI experimental designer",
        default_role="member",
    ),
)


def _occurred_at_iso(day: date, hour: int, minute: int, tz_name: str) -> str:
    zi = zoneinfo_or_default(tz_name)
    local_dt = datetime.combine(day, time(hour=hour, minute=minute), tzinfo=zi)
    return local_dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def reset_focus_sample(db: FocusDB, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all domain rows and ephemeral workspace files owned by the sample user."""
    uid = str(user["id"])
    removed: dict[str, int] = {}
    with db._connect() as conn:
        for table in (
            "daily_logs",
            "moment_pulses",
            "experiment_sessions",
            "experiments",
            "coach_threads",
            "usage_events",
            "user_tags",
            "dismissed_tag_suggestions",
            "reminders",
            "metric_values",
            "health_daily_cache",
        ):
            cur = conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
            removed[table] = cur.rowcount
    db.update_profile(uid, {"timezone": "", "med_name": "", "med_typical_dose": "", "notes": ""})
    db.save_health_bridge_cache(uid, available_fields=[], med_regimen=[], daily_rows=[])
    db.update_goal_and_metrics(uid, goal_preset="focus", apply_preset=True)
    db.reset_facet_config(uid)
    db.restore_default_tags(uid)
    ws_parent = cfg.users_dir / uid
    if ws_parent.is_dir():
        shutil.rmtree(ws_parent, ignore_errors=True)
    return removed


def has_focus_sample_data(db: FocusDB, user: dict[str, Any]) -> bool:
    uid = str(user["id"])
    return bool(
        db.list_pulses(uid, limit=1)
        or db.list_metric_values(uid, limit=1)
        or db.list_daily_logs(uid, limit=1)
        or db.list_experiments(uid)
    )


def _seed_rich_focus(db: FocusDB, uid: str, today: date, tz_name: str) -> dict[str, int]:
    """Full Variable -> Outcome showcase across Health rules, Health scatter, per-session blocks, queuing & linked Habits."""
    db.update_profile(
        uid,
        {
            "notes": (
                "Optimizing deep sleep duration (7.5+ hrs) and work-block focus. "
                "Testing Health-synced caffeine cutoff, evening magnesium timing, and per-session brown noise."
            ),
        },
    )

    # 1. Mixed metrics: Health-synced Sleep & HRV (+1d lag) + manual Focus & Afternoon Energy 1-3 scales
    db.update_goal_and_metrics(
        uid,
        goal_preset="sleep",
        goal_statement="Average 7.5+ hrs restful sleep and stay locked in during work blocks.",
        metrics=[
            {
                "key": "sleep_hours",
                "label": "Sleep",
                "type": "number",
                "unit": "hrs",
                "direction": "higher",
                "lag_days": 1,
                "source": "health",
                "health_field": "sleep_hours",
                "step": 0.25,
                "min_val": 0.0,
                "max_val": 16.0,
                "enabled": True,
            },
            {
                "key": "hrv_ms",
                "label": "Overnight HRV",
                "type": "number",
                "unit": "ms",
                "direction": "higher",
                "lag_days": 1,
                "source": "health",
                "health_field": "hrv_ms",
                "step": 1.0,
                "min_val": 5.0,
                "max_val": 250.0,
                "enabled": True,
            },
            {
                "key": "focus",
                "label": "Focus",
                "type": "scale_1_3",
                "slot": "focus",
                "options": {"1": "Foggy", "2": "Steady", "3": "Locked in"},
                "direction": "higher",
                "lag_days": 0,
                "enabled": True,
            },
            {
                "key": "energy",
                "label": "Afternoon Energy",
                "type": "scale_1_3",
                "slot": "energy",
                "options": {"1": "Slump", "2": "Steady", "3": "High"},
                "direction": "higher",
                "lag_days": 0,
                "enabled": True,
            },
        ],
        apply_preset=False,
    )

    for lbl in ("Late caffeine", "Cool room", "Screens in bed", "Evening walk"):
        db.add_user_tag(uid, label=lbl, category="context")

    # 2. 34 days of realistic Health telemetry so graduated habits have genuine pre-trial baselines
    #    (days -33..-25) + original trial windows (-24..-15 daylight, -20..-14 protein) + active trials (-11..0)
    mag_times_by_offset: dict[int, int] = {
        11: 1200,  # 8:00 PM
        10: 1365,  # 10:45 PM
        9: 1215,   # 8:15 PM
        8: 1380,   # 11:00 PM
        7: 1230,   # 8:30 PM
        6: 1355,   # 10:35 PM
        5: 1210,   # 8:10 PM
        4: 1240,   # 8:40 PM
        3: 1370,   # 10:50 PM
        2: 1225,   # 8:25 PM
        1: 1350,   # 10:30 PM
        0: 1235,   # 8:35 PM (today!)
    }

    pulses_created = 0
    metric_rows: list[tuple[str, str, float]] = []
    health_daily_rows: list[dict[str, Any]] = []

    for offset in range(33, -1, -1):
        d = today - timedelta(days=offset)
        ds = d.isoformat()
        idx = 33 - offset

        # Evening behaviors on day `d` drive NEXT morning's sleep (`d + 1`)
        in_caffeine_trial = offset <= 9
        had_late_caffeine = (not in_caffeine_trial and idx % 2 == 0) or (offset == 5)
        last_caf_min = 900 + (idx % 3) * 20 if had_late_caffeine else (645 + (idx % 4) * 25)
        if offset == 0:
            last_caf_min = 645  # 10:45 AM coffee today -> On track!
        caf_mg = 210 if had_late_caffeine else 120
        had_alcohol = idx % 7 == 2 and offset > 4
        had_screens_in_bed = (idx % 5 == 1) and offset > 6
        cool_room = idx % 3 != 0
        got_outside = idx % 2 == 0
        ate_protein = (20 >= offset >= 14) or (offset < 14 and idx % 3 != 1)
        walk_min = 35 if got_outside else 12
        protein_g = 118.0 if ate_protein else 74.0
        mag_min = mag_times_by_offset.get(offset)

        tags: list[str] = []
        if had_late_caffeine:
            tags.append("late_caffeine")
        if had_screens_in_bed:
            tags.append("screens_in_bed")
        if cool_room:
            tags.append("cool_room")
        if got_outside:
            tags.append("got_outside")
        if ate_protein:
            tags.append("ate_protein")
        if idx % 4 == 0:
            tags.append("evening_walk")

        # Next morning's sleep & HRV derived from prior evening's Health inputs
        prev_offset = offset + 1
        prev_idx = max(0, idx - 1)
        prev_in_caff_trial = prev_offset <= 9
        prev_late_caff = (not prev_in_caff_trial and prev_idx % 2 == 0) or (prev_offset == 5)
        prev_screens = (prev_idx % 5 == 1) and prev_offset > 6
        prev_mag_min = mag_times_by_offset.get(prev_offset)

        if prev_offset >= 25:
            # Pre-trial baseline before "2 minutes of daylight" trial (~6.5 hrs median)
            sleep_val = 6.50 + ((idx % 3) - 1) * 0.14
        elif 15 <= prev_offset <= 24:
            # Original 10d "2 minutes of daylight" trial (~7.1 hrs median -> +0.6 hrs shift!)
            sleep_val = 6.60 if prev_offset == 19 else 7.10 + ((idx % 3) - 1) * 0.14
        else:
            sleep_val = 7.45
            if prev_late_caff:
                sleep_val -= 1.15
            if prev_screens:
                sleep_val -= 0.35
            if prev_in_caff_trial and not prev_late_caff:
                sleep_val += 0.3
            if prev_mag_min is not None:
                # Earlier magnesium (~8:15 PM = 1215) boosts sleep vs late (~10:45 PM = 1365)
                sleep_val += 0.45 if prev_mag_min <= 1260 else -0.45
            sleep_val += ((idx % 3) - 1) * 0.12
        sleep_val = round(max(5.5, min(8.6, sleep_val)), 2)

        hrv_val = round(54.0 + (sleep_val - 7.0) * 6.5 - (8.0 if had_alcohol else 0.0), 1)
        awakenings_val = 2.0 if prev_late_caff else 0.0
        resting_hr_val = round(60.0 - (sleep_val - 7.0) * 1.8, 1)

        metric_rows.append((ds, "sleep_hours", sleep_val))
        metric_rows.append((ds, "hrv_ms", hrv_val))

        h_row: dict[str, Any] = {
            "date": ds,
            "has_any_log": True,
            "sleep_hours": sleep_val,
            "sleep_quality": 4.0 if sleep_val >= 7.3 else 3.0,
            "awakenings": awakenings_val,
            "hrv_ms": hrv_val,
            "resting_hr": resting_hr_val,
            "bedtime_min": 1350.0 if not prev_screens else 1410.0,
            "wake_time_min": 395.0,
            "active_min": float(walk_min + (20 if idx % 3 == 0 else 0)),
            "walk_min": float(walk_min),
            "protein_g": protein_g,
            "caffeine_mg": float(caf_mg),
            "last_caffeine_time_min": float(last_caf_min),
            "had_alcohol": had_alcohol,
            "std_drinks": 1.5 if had_alcohol else 0.0,
            "late_caffeine_13": had_late_caffeine,
            "med_magnesium_glycinate_taken": 1.0 if mag_min is not None else 0.0,
            "med_vitamin_d3_taken": 1.0 if idx % 8 != 0 else 0.0,
        }
        if mag_min is not None:
            h_row["med_magnesium_glycinate_time_min"] = float(mag_min)
        health_daily_rows.append(h_row)

        focus_val = 3 if (sleep_val >= 7.4 and ate_protein) else (2 if sleep_val >= 6.6 else 1)
        if 21 <= offset <= 30:
            # Pre-trial baseline before "Morning protein (30g+)" (~1.7/3)
            energy_val = 1 if (offset in {21, 24, 28}) else 2
        elif 14 <= offset <= 20:
            # Original 7d "Morning protein (30g+)" trial (~2.4/3 -> +0.7 shift!)
            energy_val = 3 if (offset in {20, 18, 16}) else 2
        else:
            energy_val = 3 if (sleep_val >= 7.5 and got_outside) else (2 if sleep_val >= 6.7 else 1)

        note_text = (
            "Finished coffee before 11 AM and slept straight through."
            if (in_caffeine_trial and not had_late_caffeine)
            else "Had a 3 PM iced coffee — took forever to fall asleep."
            if had_late_caffeine
            else "Steady afternoon after getting outside for a walk."
        )
        db.upsert_daily_log(
            uid,
            ds,
            {
                "focus": focus_val,
                "mood": 3 if sleep_val >= 7.3 else 2,
                "energy": energy_val,
                "context_tags": tags,
                "note": note_text,
            },
        )
        db.create_pulse(
            uid,
            {
                "local_date": ds,
                "occurred_at": _occurred_at_iso(d, 10, 30, tz_name),
                "time_label": "10:30",
                "tz": tz_name,
                "focus": focus_val,
                "mood": 3 if sleep_val >= 7.3 else 2,
                "energy": energy_val,
                "tags": tags[:3],
                "note": "Morning check-in",
            },
        )
        pulses_created += 1

    db.bulk_upsert_health_metrics(uid, metric_rows)

    sample_med_regimen = [
        {
            "name": "Magnesium Glycinate",
            "kind": "supplement",
            "dose": "400 mg",
            "schedule_slot": "evening",
            "notes": "Testing earlier evening timing for sleep depth",
            "intended_effect": "Sleep depth & fewer 3 AM wakeups",
        },
        {
            "name": "Vitamin D3",
            "kind": "supplement",
            "dose": "2000 IU",
            "schedule_slot": "morning",
            "notes": "With breakfast",
            "intended_effect": "Vitamin D support",
        },
    ]
    sample_health_fields = [
        {**spec, "sample_days": 28}
        for spec in HEALTH_BRIDGE_FIELDS.values()
    ] + [
        {
            "key": "med_magnesium_glycinate_taken",
            "label": "Magnesium Glycinate (400 mg) taken",
            "category": "medications",
            "value_type": "boolean",
            "unit": "",
            "good_dir": "neutral",
            "default_lag_days": 0,
            "step": 1.0,
            "min_val": 0.0,
            "max_val": 1.0,
            "usable_as": ["variable"],
            "sample_days": 12,
            "med_slug": "magnesium_glycinate",
            "med_name": "Magnesium Glycinate",
            "med_dose": "400 mg",
        },
        {
            "key": "med_magnesium_glycinate_time_min",
            "label": "Magnesium Glycinate (400 mg) time",
            "category": "medications",
            "value_type": "time_min",
            "unit": "time",
            "good_dir": "neutral",
            "default_lag_days": 0,
            "step": 15.0,
            "min_val": 0.0,
            "max_val": 1435.0,
            "usable_as": ["variable"],
            "sample_days": 12,
            "med_slug": "magnesium_glycinate",
            "med_name": "Magnesium Glycinate",
            "med_dose": "400 mg",
        },
        {
            "key": "med_vitamin_d3_taken",
            "label": "Vitamin D3 (2000 IU) taken",
            "category": "medications",
            "value_type": "boolean",
            "unit": "",
            "good_dir": "neutral",
            "default_lag_days": 0,
            "step": 1.0,
            "min_val": 0.0,
            "max_val": 1.0,
            "usable_as": ["variable"],
            "sample_days": 24,
            "med_slug": "vitamin_d3",
            "med_name": "Vitamin D3",
            "med_dose": "2000 IU",
        },
    ]
    db.save_health_bridge_cache(
        uid,
        available_fields=sample_health_fields,
        med_regimen=sample_med_regimen,
        daily_rows=health_daily_rows,
    )

    # 3. Active Experiments covering every Variable -> Outcome archetype!
    # (a) Daily Health-Rule Variable -> Health Outcome (+1d lag), Day 10/10 ready to review!
    exp_caff = db.create_experiment(
        uid,
        {
            "catalog_key": "sleep_no_caffeine_1pm",
            "title": "No caffeine after 1 PM",
            "rule_text": "Finish all coffee, tea, and energy drinks before 1:00 PM (auto-checked from Health).",
            "why_it_helps": "Caffeine stays active 8–10 hours and fragments deep sleep.",
            "goal": "sleep",
            "effort": "medium",
            "cadence": "daily",
            "variable_config": {
                "label": "Caffeine cutoff",
                "source": "health",
                "type": "health_rule",
                "health_field": "last_caffeine_time_min",
                "rule_op": "absent_or_lte",
                "rule_value": 780,
                "unit": "time",
            },
            "target_metric": "sleep_hours",
            "status": "active",
            "start_date": (today - timedelta(days=9)).isoformat(),
            "target_days": 10,
        },
    )

    # (b) Daily Health Timed/Continuous Variable -> Health Outcome (+1d lag) => defaults to Scatter Plot!
    #     Also shares sleep_hours outcome with (a) to demonstrate quiet single-location confounding on Detail.
    db.create_experiment(
        uid,
        {
            "catalog_key": "sleep_magnesium_bedtime",
            "title": "Evening magnesium timing",
            "rule_text": "Log magnesium glycinate time in Health to compare earlier (8 PM) vs bedtime (10:30 PM+) against next-morning sleep.",
            "why_it_helps": "Scatter plot compares exact taken time against next-morning sleep duration.",
            "goal": "sleep",
            "effort": "low",
            "cadence": "daily",
            "variable_config": {
                "label": "Magnesium time",
                "source": "health",
                "type": "health_time",
                "health_field": "med_magnesium_glycinate_time_min",
                "unit": "time",
            },
            "target_metric": "sleep_hours",
            "track_time": True,
            "status": "active",
            "start_date": (today - timedelta(days=11)).isoformat(),
            "target_days": 14,
        },
    )

    # (c) Per-Session (multiple×/day) Manual With/Without -> Manual Focus 1-3 scale!
    #     Targets Focus (NOT Sleep) => zero confounding warnings!
    exp_noise = db.create_experiment(
        uid,
        {
            "catalog_key": "brown_noise_start",
            "title": "Brown noise while working",
            "rule_text": "Log work blocks With vs. Without steady brown noise and rate Focus right after.",
            "why_it_helps": "Masks background distractions without lyrics pulling attention away.",
            "goal": "focus",
            "effort": "low",
            "cadence": "session",
            "variable_config": {
                "label": "Brown noise",
                "source": "manual",
                "type": "session_toggle",
            },
            "target_metric": "focus",
            "status": "active",
            "start_date": (today - timedelta(days=5)).isoformat(),
            "target_days": 7,
        },
    )
    sample_sessions = [
        (5, "09:30", "with", 3.0, "Deep writing sprint"),
        (5, "14:15", "without", 2.0, "Open office chatter"),
        (4, "10:00", "with", 3.0, "Code review block"),
        (4, "13:30", "without", 1.0, "Kept checking messages"),
        (4, "16:00", "with", 2.0, "Late afternoon fatigue"),
        (3, "09:45", "without", 2.0, "Quiet morning"),
        (3, "11:30", "with", 3.0, "Locked in for 45m"),
        (2, "10:15", "with", 3.0, "Zero drift"),
        (2, "15:00", "without", 2.0, "Moderate focus"),
        (1, "09:20", "with", 3.0, "Easy entry into flow"),
        (1, "13:45", "without", 2.0, "Mild distraction"),
        (1, "16:10", "with", 2.0, "End of day wrap"),
        (0, "09:30", "with", 3.0, "Morning deep work"),
        (0, "11:15", "without", 2.0, "Quick admin block"),
    ]
    for d_off, hhmm, exp_mode, score, note in sample_sessions:
        sday = today - timedelta(days=d_off)
        hh, mm = (int(x) for x in hhmm.split(":"))
        db.create_experiment_session(
            uid,
            exp_noise["id"],
            local_date=sday.isoformat(),
            occurred_at=_occurred_at_iso(sday, hh, mm, tz_name),
            time_label=hhmm,
            exposure=exp_mode,
            outcome_num=score,
            note=note,
        )

    # (d) Queued Experiment waiting behind `No caffeine after 1 PM` (same outcome: sleep_hours)!
    #     Graduating or pausing `No caffeine after 1 PM` automatically surfaces this as "Queued trial ready"!
    db.create_experiment(
        uid,
        {
            "title": "Cool bedroom (66°F) before bed",
            "rule_text": "Drop bedroom temp to ~66°F (or crack a window) an hour before lights out.",
            "why_it_helps": "Core body temperature drop accelerates sleep onset and cuts 3 AM wakeups.",
            "goal": "sleep",
            "effort": "low",
            "cadence": "daily",
            "variable_config": {
                "label": "Cool bedroom (66°F)",
                "source": "manual",
                "type": "binary",
            },
            "target_metric": "sleep_hours",
            "status": "queued",
            "waiting_on_experiment_id": exp_caff["id"],
            "start_date": today.isoformat(),
            "target_days": 10,
        },
    )

    # 4. Graduated Habits (linked to their trial evidence!) + 1 Standalone Habit
    habit_light = db.create_experiment(
        uid,
        {
            "catalog_key": "morning_daylight_2m",
            "title": "2 minutes of daylight",
            "rule_text": "Step outside or sit by an open window for 2 minutes after waking up.",
            "why_it_helps": "Anchors circadian rhythm and steadies sleep onset.",
            "goal": "sleep",
            "effort": "low",
            "cadence": "daily",
            "target_metric": "sleep_hours",
            "status": "active",
            "start_date": (today - timedelta(days=24)).isoformat(),
            "target_days": 10,
        },
    )
    for delta in (24, 23, 22, 21, 20, 19, 18, 17, 16, 15, 4, 3, 2, 1):
        db.upsert_experiment_checkin(uid, habit_light["id"], (today - timedelta(days=delta)).isoformat(), "done")
    db.update_experiment(
        uid,
        habit_light["id"],
        {
            "status": "playbook",
            "verdict_helped": "helped",
            "verdict_effort": "easy",
            "verdict_note": "Easy anchor before checking messages.",
            "evidence_summary": "Sleep +0.6 hrs · 10d trial",
        },
        today_date=today,
    )
    db.create_reminder(
        uid,
        {
            "target_type": "habit",
            "target_id": habit_light["id"],
            "title": "2 minutes of daylight",
            "body": "Step outside or sit by an open window for 2 minutes.",
            "time_hhmm": "07:30",
            "days_of_week": [1, 2, 3, 4, 5],
            "skip_if_done": True,
            "enabled": True,
            "url": "/#tab=habits",
        },
    )

    habit_protein = db.create_experiment(
        uid,
        {
            "catalog_key": "protein_first",
            "title": "Morning protein (30g+)",
            "rule_text": "Eat 30g+ protein before noon (eggs, Greek yogurt, or a shake).",
            "why_it_helps": "Prevents mid-afternoon fog and energy dips.",
            "goal": "focus",
            "effort": "low",
            "cadence": "daily",
            "target_metric": "energy",
            "status": "active",
            "start_date": (today - timedelta(days=20)).isoformat(),
            "target_days": 7,
        },
    )
    for delta in (20, 19, 18, 17, 16, 15, 14):
        db.upsert_experiment_checkin(uid, habit_protein["id"], (today - timedelta(days=delta)).isoformat(), "done")
    db.update_experiment(
        uid,
        habit_protein["id"],
        {
            "status": "playbook",
            "verdict_helped": "helped",
            "verdict_effort": "easy",
            "verdict_note": "Noticeably steadier 2 PM energy.",
            "evidence_summary": "Afternoon Energy +0.7/3 · 7d trial",
        },
        today_date=today,
    )

    # Standalone arbitrary Habit (not from an experiment — shows "Test impact" button!)
    habit_vitd = db.create_experiment(
        uid,
        {
            "title": "Take Vitamin D3",
            "rule_text": "Keep bottle next to the coffee grinder.",
            "goal": "custom",
            "effort": "low",
            "cadence": "daily",
            "target_metric": "",
            "status": "playbook",
            "start_date": (today - timedelta(days=14)).isoformat(),
            "target_days": 7,
        },
    )
    db.create_reminder(
        uid,
        {
            "target_type": "habit",
            "target_id": habit_vitd["id"],
            "title": "Take Vitamin D3",
            "body": "With breakfast",
            "time_hhmm": "08:00",
            "days_of_week": [],
            "skip_if_done": True,
            "enabled": True,
            "url": "/#tab=habits",
        },
    )

    # 5. One Paused per-session experiment
    exp_shelved = db.create_experiment(
        uid,
        {
            "catalog_key": "phone_other_room_20m",
            "title": "Phone in another room",
            "rule_text": "Leave phone in another room during 25-min work blocks and compare Focus.",
            "why_it_helps": "Breaks automatic phone checking without willpower.",
            "goal": "focus",
            "effort": "low",
            "cadence": "session",
            "target_metric": "focus",
            "status": "active",
            "start_date": (today - timedelta(days=18)).isoformat(),
            "target_days": 7,
        },
    )
    db.update_experiment(
        uid,
        exp_shelved["id"],
        {
            "status": "shelved",
            "verdict_helped": "meh",
            "verdict_effort": "medium",
            "verdict_note": "Revisit when work travel wraps up.",
        },
        today_date=today,
    )

    # 6. Pre-seeded AI Advisor Designer thread with a structured Variable -> Outcome proposal
    thread = db.create_thread(uid, "Design: Walking & overnight HRV")
    db.add_message(
        uid,
        thread["id"],
        role="user",
        content="Does walking at least 30 minutes improve my overnight HRV?",
    )
    asst_msg = db.add_message(
        uid,
        thread["id"],
        role="assistant",
        content=(
            "You already log both walking minutes and overnight HRV in Health, so we can run this with zero extra manual logging. "
            "None of your active trials target Overnight HRV, so there's no confounding conflict. "
            "Here's a 10-day trial pairing Walking Time ≥ 30 min against next-morning HRV (+1d lag):"
        ),
        model="gemini-4-neon-medium",
    )
    db.create_proposals(
        uid,
        thread["id"],
        asst_msg["id"],
        [
            {
                "action": "start_experiment",
                "title": "Walk 30+ min -> Overnight HRV (+1d)",
                "summary": "10-day Health-synced trial: 30+ min walking vs next-morning HRV.",
                "payload": {
                    "title": "30-min daily walk for HRV",
                    "rule_text": "Log at least 30 minutes of walking in Health each day.",
                    "why_it_helps": "Consistent low-intensity movement supports parasympathetic recovery overnight.",
                    "goal": "sleep",
                    "cadence": "daily",
                    "variable_config": {
                        "label": "Walking Time",
                        "source": "health",
                        "type": "health_rule",
                        "health_field": "walk_min",
                        "rule_op": "gte",
                        "rule_value": 30,
                        "unit": "min",
                    },
                    "target_metric": "hrv_ms",
                    "outcome_config": {
                        "key": "hrv_ms",
                        "label": "Overnight HRV",
                        "type": "number",
                        "unit": "ms",
                        "direction": "higher",
                        "lag_days": 1,
                        "source": "health",
                        "health_field": "hrv_ms",
                    },
                    "effort": "low",
                    "target_days": 10,
                    "status": "active",
                },
            }
        ],
    )

    return {
        "metric_values": len(metric_rows),
        "health_days": len(health_daily_rows),
        "pulses": pulses_created,
        "sessions": len(sample_sessions),
        "experiments": 8,
        "reminders": 2,
        "proposals": 1,
    }


def _seed_student_nomed(db: FocusDB, cfg: Settings, uid: str, today: date, tz_name: str) -> dict[str, int]:
    """Student focus workspace: per-session focus trial + daily walk trial, graduated habit, member usage meter."""
    db.update_profile(
        uid,
        {
            "notes": "After-school study routine: short blocks, instrumentals, and phone in another room.",
        },
    )
    db.update_goal_and_metrics(
        uid,
        goal_preset="focus",
        goal_statement="Start homework faster and stay locked in for 25-minute blocks.",
        metrics=[
            {
                "key": "focus",
                "label": "Focus",
                "type": "scale_1_3",
                "slot": "focus",
                "options": {"1": "Scattered", "2": "Steady", "3": "Locked in"},
                "enabled": True,
            },
            {
                "key": "mood",
                "label": "Calm",
                "type": "scale_1_3",
                "slot": "mood",
                "options": {"1": "Stressed", "2": "Okay", "3": "Calm"},
                "enabled": True,
            },
            {
                "key": "energy",
                "label": "Drive",
                "type": "scale_1_3",
                "slot": "energy",
                "options": {"1": "Tired", "2": "Ready", "3": "Pumped"},
                "enabled": True,
            },
        ],
        apply_preset=False,
    )

    pulses = 0
    for offset in range(13, -1, -1):
        d = today - timedelta(days=offset)
        ds = d.isoformat()
        idx = 13 - offset
        phone_spiral = (idx % 4) == 0
        got_outside = (idx % 2) == 0
        focus_val = 1 if phone_spiral else (3 if got_outside else 2)
        mood_val = 2 if phone_spiral else 3
        energy_val = 2 if not phone_spiral else 1
        tags = ["phone_spiral", "distracted"] if phone_spiral else ["got_outside" if got_outside else "moved"]

        db.upsert_daily_log(
            uid,
            ds,
            {
                "focus": focus_val,
                "mood": mood_val,
                "energy": energy_val,
                "context_tags": tags,
                "note": "Short break outside helped before math set." if got_outside else "Got pulled into phone mid-block.",
            },
        )
        db.create_pulse(
            uid,
            {
                "local_date": ds,
                "occurred_at": _occurred_at_iso(d, 16, 15, tz_name),
                "time_label": "16:15",
                "tz": tz_name,
                "focus": focus_val,
                "mood": mood_val,
                "energy": energy_val,
                "tags": tags,
                "note": "After-school study block",
            },
        )
        pulses += 1

    exp_session = db.create_experiment(
        uid,
        {
            "catalog_key": "two_minute_start",
            "title": "2-minute start rule",
            "rule_text": "Open the assignment and commit to 2 minutes, comparing Focus on blocks With vs Without it.",
            "why_it_helps": "Lowers the activation wall so starting feels easy.",
            "goal": "start",
            "cadence": "session",
            "variable_config": {"label": "2-min start", "source": "manual", "type": "session_toggle"},
            "target_metric": "focus",
            "effort": "low",
            "status": "active",
            "start_date": (today - timedelta(days=4)).isoformat(),
            "target_days": 7,
        },
    )
    for d_off, hhmm, mode, val in (
        (4, "16:10", "with", 3.0),
        (4, "17:30", "without", 2.0),
        (3, "16:00", "with", 3.0),
        (2, "16:20", "without", 1.0),
        (1, "16:15", "with", 3.0),
        (1, "18:00", "without", 2.0),
        (0, "16:05", "with", 3.0),
    ):
        sday = today - timedelta(days=d_off)
        hh, mm = (int(x) for x in hhmm.split(":"))
        db.create_experiment_session(
            uid,
            exp_session["id"],
            local_date=sday.isoformat(),
            occurred_at=_occurred_at_iso(sday, hh, mm, tz_name),
            time_label=hhmm,
            exposure=mode,
            outcome_num=val,
        )

    exp_lever = db.create_experiment(
        uid,
        {
            "catalog_key": "walk_outside_5m",
            "title": "5-min walk before homework",
            "rule_text": "Walk outside for 5 minutes right after getting home before opening laptop.",
            "why_it_helps": "Resets calm and energy after school.",
            "goal": "mood",
            "cadence": "daily",
            "target_metric": "mood",
            "effort": "low",
            "status": "active",
            "start_date": (today - timedelta(days=5)).isoformat(),
            "target_days": 7,
        },
    )
    for delta in (5, 4, 2, 1):
        db.upsert_experiment_checkin(uid, exp_lever["id"], (today - timedelta(days=delta)).isoformat(), "done")

    habit = db.create_experiment(
        uid,
        {
            "title": "Game soundtrack while studying",
            "rule_text": "Play an instrumental video-game soundtrack (no lyrics) during homework.",
            "goal": "focus",
            "cadence": "session",
            "target_metric": "focus",
            "effort": "low",
            "status": "active",
            "start_date": (today - timedelta(days=14)).isoformat(),
            "target_days": 7,
        },
    )
    for d_off, mode, val in ((12, "with", 3.0), (11, "without", 2.0), (10, "with", 3.0), (9, "without", 2.0)):
        sday = today - timedelta(days=d_off)
        db.create_experiment_session(
            uid,
            habit["id"],
            local_date=sday.isoformat(),
            occurred_at=_occurred_at_iso(sday, 16, 30, tz_name),
            time_label="16:30",
            exposure=mode,
            outcome_num=val,
        )
    db.update_experiment(
        uid,
        habit["id"],
        {
            "status": "playbook",
            "verdict_helped": "helped",
            "verdict_effort": "easy",
            "evidence_summary": "Focus +1.0/3 · 4 sessions",
        },
        today_date=today,
    )

    limits = cfg.effective_limits()
    usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
    tok_lim = int(limits.get("member_monthly_token_limit") or 0)
    target_usd = round(usd_lim * 0.85, 2) if usd_lim > 0 else 4.25
    target_tokens = int(tok_lim * 0.85) if tok_lim > 0 else 1_700_000
    in_tok = int(target_tokens * 0.75)
    out_tok = max(1, target_tokens - in_tok)
    db.record_usage(
        uid,
        workflow="sample_coach_turn",
        model="gemini-helium-medium",
        auth_mode="api_key",
        usage={"input_tokens": in_tok, "output_tokens": out_tok},
        cost_usd=target_usd,
    )

    return {"pulses": pulses, "experiments": 3, "usage_events": 1}


def seed_focus_sample(
    db: FocusDB,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    request: Request | None = None,
) -> dict[str, int]:
    """Seed one curated Habits scenario into the sample user's isolated workspace."""
    uid = str(user["id"])
    tz_name = "UTC"
    if request is not None:
        rt = getattr(request.app.state, "runtime", None)
        if rt is not None:
            tz_name = user_tz(rt, request, uid, user=user)
    ref_today = today_in_tz(tz_name)

    if scenario == "empty":
        return {"pulses": 0}
    if scenario == "student_nomed":
        return _seed_student_nomed(db, cfg, uid, ref_today, tz_name)
    return _seed_rich_focus(db, uid, ref_today, tz_name)


def build_focus_sample_provider(db: FocusDB, cfg: Settings) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=FOCUS_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_focus_sample(db, cfg, user, scenario, request),
        reset=lambda user, _request=None: reset_focus_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_focus_sample_data(db, user),
    )
