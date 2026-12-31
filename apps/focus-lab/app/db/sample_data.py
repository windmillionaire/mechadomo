"""Curated scenario seeders and clean reset for Habits Sample Workspace."""

from __future__ import annotations

import shutil
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import Request

from app.config import Settings
from app.db import FocusDB
from app.routes.deps import user_tz
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider
from toolbox_core.tz import today_in_tz, zoneinfo_or_default

FOCUS_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Sleep & focus lab (28d)",
        description="28 days of continuous Sleep (+1d lag), concurrent overlapping levers, a timed lever, an in-the-moment tactic, kept habits, and a pending AI proposal",
        default_role="member",
    ),
    SampleScenario(
        key="student_nomed",
        label="Student focus (14d)",
        description="Fast 1–3 tap bars, a focus tactic + daily lever, kept habit, and member usage meter",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Blank Habits workspace ready for the guided experiment designer",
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
            "experiments",
            "coach_threads",
            "usage_events",
            "user_tags",
            "medications",
            "medication_changes",
            "capture_stamps",
            "catalog_ideas",
            "dismissed_tag_suggestions",
            "reminders",
            "metric_values",
        ):
            cur = conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
            removed[table] = cur.rowcount
    db.update_profile(uid, {"timezone": "", "med_name": "", "med_typical_dose": "", "notes": ""})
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
    """Showcase Habits workspace: continuous Sleep (+1d lag), overlapping levers, timed lever, tactic, kept habits."""
    db.update_profile(
        uid,
        {
            "notes": (
                "Optimizing deep sleep duration (7.5+ hrs) and afternoon focus stability. "
                "Testing caffeine cutoff and evening magnesium timing."
            ),
        },
    )

    # 1. Mixed metrics: Health-synced Sleep (continuous hrs, +1d lag) + Focus & Energy 1-3 tap bars
    db.update_goal_and_metrics(
        uid,
        goal_preset="sleep",
        goal_statement="Get 7.5+ hrs restful sleep and keep afternoon focus steady.",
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

    # 2. 28 days of realistic Sleep telemetry (+1d lag), quick Focus/Energy check-ins, and tagged daily reflections
    #    - Pre-trial baseline (offsets 27..9): frequent late_caffeine -> next-morning sleep ~6.3 hrs
    #    - Trial window (offsets 8..0): no late caffeine -> next-morning sleep ~7.6–8.2 hrs!
    pulses_created = 0
    metric_rows: list[tuple[str, str, float]] = []

    for offset in range(27, -1, -1):
        d = today - timedelta(days=offset)
        ds = d.isoformat()
        idx = 27 - offset

        # Evening behaviors on day `d` drive NEXT morning's sleep (`d + 1`)
        in_caffeine_trial = offset <= 8
        had_late_caffeine = (not in_caffeine_trial and idx % 2 == 0) or (offset == 5)
        had_screens_in_bed = (idx % 5 == 1) and offset > 6
        cool_room = idx % 3 != 0
        got_outside = idx % 2 == 0
        ate_protein = idx % 3 != 1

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

        # Next morning's sleep duration derived from prior evening's habits + realistic variance
        prev_offset = offset + 1
        prev_idx = max(0, idx - 1)
        prev_in_caff_trial = prev_offset <= 8
        prev_late_caff = (not prev_in_caff_trial and prev_idx % 2 == 0) or (prev_offset == 5)
        prev_screens = (prev_idx % 5 == 1) and prev_offset > 6
        prev_early_mag = prev_offset in {5, 4, 2}
        prev_late_mag = prev_offset in {6, 3, 1}

        sleep_val = 7.4
        if prev_late_caff:
            sleep_val -= 1.15
        if prev_screens:
            sleep_val -= 0.45
        if prev_in_caff_trial and not prev_late_caff:
            sleep_val += 0.35
        if prev_early_mag:
            sleep_val += 0.45
        elif prev_late_mag:
            sleep_val -= 0.25
        sleep_val += ((idx % 3) - 1) * 0.15
        sleep_val = round(max(5.4, min(8.6, sleep_val)), 2)
        metric_rows.append((ds, "sleep_hours", sleep_val))

        focus_val = 3 if (sleep_val >= 7.4 and ate_protein) else (2 if sleep_val >= 6.6 else 1)
        energy_val = 3 if (sleep_val >= 7.5 and got_outside) else (2 if sleep_val >= 6.7 else 1)

        note_text = (
            "Cut coffee before 1 PM and slept straight through."
            if (in_caffeine_trial and not had_late_caffeine)
            else "Had a 3 PM iced coffee — took forever to wind down."
            if had_late_caffeine
            else "Solid afternoon block after getting outside."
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

        if offset in {0, 1, 2}:
            db.create_pulse(
                uid,
                {
                    "local_date": ds,
                    "occurred_at": _occurred_at_iso(d, 15, 0, tz_name),
                    "time_label": "15:00",
                    "tz": tz_name,
                    "focus": max(1, focus_val - (0 if ate_protein else 1)),
                    "energy": energy_val,
                    "tags": ["got_outside"] if got_outside else [],
                    "note": "Afternoon check-in",
                },
            )
            pulses_created += 1

    db.bulk_upsert_health_metrics(uid, metric_rows)

    # 3. Three Active Concurrent Experiments (showcasing levers, +1d lag, confounding overlaps, timed lever & tactic!)
    # (a) Lever 1 — Complete & ready for review (Day 10 of 10, 8 done days -> clear Early lift on Sleep + overlaps Lever 2!)
    exp_caff = db.create_experiment(
        uid,
        {
            "catalog_key": "sleep_no_caffeine_1pm",
            "title": "No caffeine after 1 PM",
            "rule_text": "Finish all coffee, tea, and energy drinks before 1:00 PM.",
            "why_it_helps": "Caffeine stays active for 8–10 hours and fragments deep sleep.",
            "goal": "sleep",
            "effort": "medium",
            "kind": "lever",
            "target_metric": "sleep_hours",
            "track_time": False,
            "status": "active",
            "start_date": (today - timedelta(days=9)).isoformat(),
            "target_days": 10,
        },
    )
    for delta, st in (
        (9, "done"),
        (8, "done"),
        (7, "done"),
        (6, "done"),
        (5, "skipped"),
        (4, "done"),
        (3, "done"),
        (2, "done"),
        (1, "done"),
    ):
        db.upsert_experiment_checkin(uid, exp_caff["id"], (today - timedelta(days=delta)).isoformat(), st)

    # (b) Lever 2 — Timed lever overlapping Lever 1 on Sleep! (Demonstrates timing split + confounding badge!)
    exp_mag = db.create_experiment(
        uid,
        {
            "catalog_key": "sleep_magnesium_timing",
            "title": "Evening magnesium",
            "rule_text": "Take magnesium glycinate in the evening and log the exact clock time.",
            "why_it_helps": "Tests whether earlier evening timing improves sleep duration more than right at bedtime.",
            "goal": "sleep",
            "effort": "low",
            "kind": "lever",
            "target_metric": "sleep_hours",
            "track_time": True,
            "status": "active",
            "start_date": (today - timedelta(days=6)).isoformat(),
            "target_days": 10,
        },
    )
    for delta, hhmm in (
        (6, "22:45"),
        (5, "20:30"),
        (4, "20:40"),
        (3, "22:55"),
        (2, "20:35"),
        (1, "22:30"),
    ):
        db.upsert_experiment_checkin(
            uid,
            exp_mag["id"],
            (today - timedelta(days=delta)).isoformat(),
            "done",
            logged_time=hhmm,
        )

    # (c) Tactic — In-the-moment tool rated directly by Helped / Meh / Didn't
    exp_noise = db.create_experiment(
        uid,
        {
            "catalog_key": "brown_noise_start",
            "title": "Brown noise while working",
            "rule_text": "Put steady brown noise on headphones when starting a focus block.",
            "why_it_helps": "Masks background noise without lyrics pulling your attention away.",
            "goal": "focus",
            "effort": "low",
            "kind": "tactic",
            "target_metric": "focus",
            "track_time": False,
            "status": "active",
            "start_date": (today - timedelta(days=4)).isoformat(),
            "target_days": 7,
        },
    )
    for delta, rating in (
        (4, "helped"),
        (3, "helped"),
        (2, "meh"),
        (1, "helped"),
        (0, "helped"),
    ):
        db.upsert_experiment_checkin(
            uid,
            exp_noise["id"],
            (today - timedelta(days=delta)).isoformat(),
            "done",
            helpful=rating,
        )

    # 4. Two Kept Habits (one with an active reminder, one un-reminded so Daily Check-In asks about it!)
    habit_light = db.create_experiment(
        uid,
        {
            "catalog_key": "morning_daylight_2m",
            "title": "2 minutes of daylight",
            "rule_text": "Step outside or sit by an open window for 2 minutes after waking up.",
            "why_it_helps": "Anchors circadian rhythm and wakes your brain up faster.",
            "goal": "sleep",
            "effort": "low",
            "kind": "lever",
            "target_metric": "sleep_hours",
            "status": "active",
            "start_date": (today - timedelta(days=24)).isoformat(),
            "target_days": 7,
        },
    )
    db.update_experiment(
        uid,
        habit_light["id"],
        {
            "status": "playbook",
            "verdict_helped": "helped",
            "verdict_effort": "easy",
            "verdict_note": "Easy anchor before checking messages.",
        },
        today_date=today,
    )
    for delta in (4, 3, 2, 1):
        db.upsert_experiment_checkin(uid, habit_light["id"], (today - timedelta(days=delta)).isoformat(), "done")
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
            "title": "Morning protein",
            "rule_text": "Eat 25g+ protein before noon (eggs, Greek yogurt, or a shake).",
            "why_it_helps": "Prevents mid-afternoon fog and energy dips.",
            "goal": "focus",
            "effort": "low",
            "kind": "lever",
            "target_metric": "energy",
            "status": "active",
            "start_date": (today - timedelta(days=20)).isoformat(),
            "target_days": 7,
        },
    )
    db.update_experiment(
        uid,
        habit_protein["id"],
        {
            "status": "playbook",
            "verdict_helped": "helped",
            "verdict_effort": "easy",
            "verdict_note": "Big difference in 2 PM energy.",
        },
        today_date=today,
    )

    # 5. One Paused experiment
    exp_shelved = db.create_experiment(
        uid,
        {
            "catalog_key": "phone_other_room_20m",
            "title": "Phone out of reach for 20 min",
            "rule_text": "Leave phone in another room for the first 20-minute focus block.",
            "why_it_helps": "Breaks automatic phone checking without willpower.",
            "goal": "focus",
            "effort": "low",
            "kind": "tactic",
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

    # 6. Pre-seeded AI Advisor thread with a live pending proposal
    thread = db.create_thread(uid, "Sleep & timing patterns")
    db.add_message(
        uid,
        thread["id"],
        role="user",
        content="Does magnesium timing seem to matter, or is the caffeine cutoff doing most of the work?",
    )
    asst_msg = db.add_message(
        uid,
        thread["id"],
        role="assistant",
        content=(
            "Both show early movement, though they overlapped on 5 nights so it's hard to split them cleanly yet. "
            "Your earlier magnesium nights (around 8:30–8:45 PM) averaged noticeably longer sleep than 10:30 PM+ nights. "
            "Once you finish reviewing the caffeine cutoff, you could test a simple bedroom temperature cue next."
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
                "title": "Test cool bedroom (66°F) before bed",
                "summary": "10-day lever testing whether cooling the bedroom 1 hour before bed adds sleep duration.",
                "payload": {
                    "title": "Cool bedroom 1 hr before bed",
                    "rule_text": "Drop bedroom temp to ~66°F (or crack a window) an hour before lights out.",
                    "why_it_helps": "Core body temperature drop signals sleep onset and reduces 3 AM awakenings.",
                    "goal": "sleep",
                    "kind": "lever",
                    "target_metric": "sleep_hours",
                    "effort": "low",
                    "target_days": 10,
                },
            }
        ],
    )

    return {
        "metric_values": len(metric_rows),
        "pulses": pulses_created,
        "experiments": 6,
        "reminders": 1,
        "proposals": 1,
    }


def _seed_student_nomed(db: FocusDB, cfg: Settings, uid: str, today: date, tz_name: str) -> dict[str, int]:
    """Student focus workspace: fast 1–3 tap bars, 1 tactic + 1 lever, kept habit, near-cap usage meter."""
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

    exp_tactic = db.create_experiment(
        uid,
        {
            "catalog_key": "two_minute_start",
            "title": "2-minute start rule",
            "rule_text": "Open the assignment and do just 2 minutes — you can stop after if you want.",
            "why_it_helps": "Lowers the activation wall so starting feels easy.",
            "goal": "start",
            "kind": "tactic",
            "target_metric": "focus",
            "effort": "low",
            "status": "active",
            "start_date": (today - timedelta(days=4)).isoformat(),
            "target_days": 7,
        },
    )
    for delta, rating in ((4, "helped"), (3, "helped"), (2, "meh"), (1, "helped"), (0, "helped")):
        db.upsert_experiment_checkin(
            uid, exp_tactic["id"], (today - timedelta(days=delta)).isoformat(), "done", helpful=rating
        )

    exp_lever = db.create_experiment(
        uid,
        {
            "catalog_key": "walk_outside_5m",
            "title": "5-min walk before homework",
            "rule_text": "Walk outside for 5 minutes right after getting home before opening laptop.",
            "why_it_helps": "Resets attention after school.",
            "goal": "focus",
            "kind": "lever",
            "target_metric": "focus",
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
            "kind": "tactic",
            "effort": "low",
            "status": "active",
            "start_date": (today - timedelta(days=14)).isoformat(),
            "target_days": 7,
        },
    )
    db.update_experiment(
        uid,
        habit["id"],
        {"status": "playbook", "verdict_helped": "helped", "verdict_effort": "easy"},
        today_date=today,
    )

    # Add synthetic usage near member monthly cap so member usage meter is visible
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
