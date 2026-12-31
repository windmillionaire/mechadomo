"""Curated scenario seeders and clean reset for Focus Lab Sample Workspace."""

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
        label="28-day meds & patterns",
        description="28 days of pulses, medication titration flowsheet, active & verdict-ready experiments, and a pending AI Coach proposal",
        default_role="member",
    ),
    SampleScenario(
        key="student_nomed",
        label="Student / no-med facets",
        description="Medication-free UI with custom 3-facet labels, study check-ins, and usage near cap",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Blank Focus Lab workspace with default tags and facets",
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
            "catalog_ideas",
            "dismissed_tag_suggestions",
            "reminders",
        ):
            cur = conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
            removed[table] = cur.rowcount
    db.update_profile(uid, {"timezone": "", "med_name": "", "med_typical_dose": "", "notes": ""})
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
        or db.list_daily_logs(uid, limit=1)
        or db.list_experiments(uid)
        or db.list_medications(uid)
    )


def _seed_rich_focus(db: FocusDB, uid: str, today: date, tz_name: str) -> dict[str, int]:
    db.update_profile(
        uid,
        {
            "notes": (
                "Testing morning protein and 27 mg ER dose stability. "
                "Watch afternoon wearing-off window around 2:30 PM."
            ),
        },
    )

    # 1. Medications + Titration Change (18 mg -> 27 mg 14 days ago for titration flowsheet!)
    start_day = (today - timedelta(days=27)).isoformat()
    titrate_day = (today - timedelta(days=13)).isoformat()

    med_stim = db.create_medication(
        uid,
        {
            "name": "Methylphenidate ER",
            "dose": "18 mg",
            "med_type": "stimulant",
            "active": True,
            "notes": "Take with breakfast before 8:00 AM",
        },
        record_change=True,
        default_effective_date=start_day,
    )
    db.create_medication_change(
        uid,
        {
            "med_id": med_stim["id"],
            "med_name": "Methylphenidate ER",
            "change_type": "dose_changed",
            "prev_dose": "18 mg",
            "next_dose": "27 mg",
            "effective_date": titrate_day,
            "note": "Stepped up to 27 mg after 2 weeks for steadier midday focus",
        },
    )
    db.update_medication(uid, med_stim["id"], {"dose": "27 mg"}, record_change=False)

    med_supp = db.create_medication(
        uid,
        {
            "name": "L-Theanine",
            "dose": "200 mg",
            "med_type": "supplement",
            "active": True,
            "notes": "Optional with morning coffee to smooth jitters",
        },
        record_change=True,
        default_effective_date=(today - timedelta(days=20)).isoformat(),
    )

    # Custom tag & custom Lab idea
    db.add_user_tag(uid, label="Hydrated", category="context")
    db.add_user_tag(uid, label="Afternoon fog", category="feel")
    db.create_custom_idea(
        uid,
        {
            "title": "10-minute reset walk at 2:30 PM",
            "rule_text": "Step outside for 10 minutes right as meds start tapering off.",
            "why_it_helps": "Separates afternoon transition fatigue from genuine focus drop.",
            "goal": "meds",
            "effort": "low",
            "target_days": 7,
        },
    )

    # 2. 28 Days of realistic daily logs & timestamped pulses with genuine statistical signals
    pulses_created = 0
    activities_am = ("Deep work", "Writing", "Coding", "Project planning", "Reading")
    activities_pm = ("Meetings", "Admin & inbox", "Walk", "Errands", "Homework / review")

    for offset in range(27, -1, -1):
        d = today - timedelta(days=offset)
        ds = d.isoformat()
        idx = 27 - offset
        is_higher_dose = idx >= 14
        is_weekend = d.weekday() >= 5
        ate_protein = (idx % 3) != 0
        had_caffeine = (idx % 4) == 0
        good_sleep = (idx % 5) != 1

        # Deterministic realistic signals:
        # - Protein + good sleep + 27mg -> smooth, focus=3, mood=3
        # - Skipped meal + caffeine -> wired/crash afternoon, focus=1-2
        if is_weekend and idx % 2 == 1:
            # Occasional med-free weekend day so On-Med vs Off-Med comparison populates!
            db.upsert_daily_log(
                uid,
                ds,
                {
                    "focus": 2 if good_sleep else 1,
                    "mood": 3 if good_sleep else 2,
                    "energy": 2,
                    "med_status": "none",
                    "context_tags": ["got_outside", "good_sleep" if good_sleep else "bad_sleep"],
                    "note": "Relaxed med-free weekend morning.",
                },
            )
            db.create_pulse(
                uid,
                {
                    "local_date": ds,
                    "occurred_at": _occurred_at_iso(d, 10, 30, tz_name),
                    "time_label": "10:30",
                    "tz": tz_name,
                    "focus": 2 if good_sleep else 1,
                    "mood": 3,
                    "energy": 2,
                    "med_event": "no_med",
                    "tags": ["got_outside", "good_sleep" if good_sleep else "bad_sleep"],
                    "activity": "Walk",
                    "note": "Off-med weekend check-in",
                },
            )
            pulses_created += 1
            continue

        am_focus = 3 if (is_higher_dose and ate_protein and good_sleep) else (2 if ate_protein else 1)
        am_mood = 3 if (ate_protein and not had_caffeine) else 2
        am_energy = 3 if had_caffeine else 2
        pm_focus = 3 if (is_higher_dose and ate_protein and not had_caffeine) else (2 if is_higher_dose else 1)
        pm_mood = 2 if (not ate_protein or had_caffeine) else 3
        pm_energy = 1 if (not ate_protein and had_caffeine) else 2

        am_tags = [
            "ate_protein" if ate_protein else "skipped_meal",
            "good_sleep" if good_sleep else "bad_sleep",
            "smooth" if (ate_protein and not had_caffeine) else "wired",
        ]
        if had_caffeine:
            am_tags.append("caffeine")
        if is_higher_dose and ate_protein:
            am_tags.append("in_flow")
        if idx % 2 == 0:
            am_tags.append("hydrated")

        pm_tags = ["got_outside"] if idx % 2 == 0 else ["phone_spiral"]
        if not ate_protein and had_caffeine:
            pm_tags.extend(["headache", "afternoon_fog"])
        elif is_higher_dose and ate_protein:
            pm_tags.append("smooth")
        else:
            pm_tags.append("flat")

        db.upsert_daily_log(
            uid,
            ds,
            {
                "focus": am_focus,
                "mood": am_mood,
                "energy": am_energy,
                "med_status": "taken",
                "med_time_slot": "morning",
                "med_feel_tags": ["smooth"] if (ate_protein and not had_caffeine) else ["wired"],
                "context_tags": am_tags,
                "note": "Steady morning block with protein." if ate_protein else "Skipped breakfast; felt choppy later.",
            },
        )

        # Morning dose pulse
        db.create_pulse(
            uid,
            {
                "local_date": ds,
                "occurred_at": _occurred_at_iso(d, 7, 45, tz_name),
                "time_label": "07:45",
                "tz": tz_name,
                "focus": 2,
                "mood": am_mood,
                "energy": 2,
                "med_event": "took_med",
                "med_id": med_stim["id"],
                "tags": ["ate_protein" if ate_protein else "skipped_meal", "good_sleep" if good_sleep else "bad_sleep"],
                "activity": "Morning routine",
                "note": "Took dose with breakfast" if ate_protein else "Took dose on empty stomach",
            },
        )
        # Late morning peak pulse
        db.create_pulse(
            uid,
            {
                "local_date": ds,
                "occurred_at": _occurred_at_iso(d, 10, 15, tz_name),
                "time_label": "10:15",
                "tz": tz_name,
                "focus": am_focus,
                "mood": am_mood,
                "energy": am_energy,
                "med_event": "peaking",
                "med_id": med_stim["id"],
                "tags": am_tags,
                "activity": activities_am[idx % len(activities_am)],
                "note": "Locked in on main task" if am_focus == 3 else "Some context switching",
            },
        )
        # Afternoon taper pulse
        db.create_pulse(
            uid,
            {
                "local_date": ds,
                "occurred_at": _occurred_at_iso(d, 14, 30, tz_name),
                "time_label": "14:30",
                "tz": tz_name,
                "focus": pm_focus,
                "mood": pm_mood,
                "energy": pm_energy,
                "med_event": "crash" if (not ate_protein and had_caffeine) else "wearing_off",
                "med_id": med_stim["id"],
                "tags": pm_tags,
                "activity": activities_pm[idx % len(activities_pm)],
                "note": "Noticeable dip after skipping lunch" if (not ate_protein and had_caffeine) else "Gentle taper",
            },
        )
        pulses_created += 3

        # Add a 4th late-afternoon pulse on today so Today's Day Arc is rich
        if offset == 0:
            db.create_pulse(
                uid,
                {
                    "local_date": ds,
                    "occurred_at": _occurred_at_iso(d, 16, 45, tz_name),
                    "time_label": "16:45",
                    "tz": tz_name,
                    "focus": 2,
                    "mood": 3,
                    "energy": 2,
                    "med_id": med_supp["id"],
                    "med_event": "",
                    "tags": ["got_outside", "moved", "smooth"],
                    "activity": "Walk",
                    "note": "Quick walk cleared afternoon fog",
                },
            )
            pulses_created += 1

    # 3. Four Experiments across all lifecycle states + check-ins
    # Active (Day 4 of 7)
    exp_active = db.create_experiment(
        uid,
        {
            "catalog_key": "protein_first",
            "title": "Morning protein",
            "rule_text": "Eat some protein before noon (shake, eggs, PB toast, yogurt, or leftovers).",
            "why_it_helps": "Steadies energy and often makes meds feel smoother later in the day.",
            "goal": "meds",
            "effort": "low",
            "status": "active",
            "start_date": (today - timedelta(days=3)).isoformat(),
            "target_days": 7,
        },
    )
    for delta, st in ((3, "done"), (2, "done"), (1, "partial"), (0, "done")):
        db.upsert_experiment_checkin(uid, exp_active["id"], (today - timedelta(days=delta)).isoformat(), st)

    # Active — Ready for Verdict (Day 7 of 7!)
    exp_ready = db.create_experiment(
        uid,
        {
            "catalog_key": "brown_noise_start",
            "title": "Brown noise while working",
            "rule_text": "Put steady brown noise on headphones or speakers when you sit down to work.",
            "why_it_helps": "Blocks out background distractions without lyrics pulling your attention away.",
            "goal": "focus",
            "effort": "low",
            "status": "active",
            "start_date": (today - timedelta(days=7)).isoformat(),
            "target_days": 7,
        },
    )
    for delta in range(7, 0, -1):
        st = "done" if delta != 4 else "partial"
        db.upsert_experiment_checkin(uid, exp_ready["id"], (today - timedelta(days=delta)).isoformat(), st)

    # Graduated Playbook habit
    exp_playbook = db.create_experiment(
        uid,
        {
            "catalog_key": "morning_daylight_2m",
            "title": "2 minutes of daylight",
            "rule_text": "Step outside or sit by an open window for 2 minutes after waking up.",
            "why_it_helps": "Helps wake your brain up faster and keeps sleep timing steadier.",
            "goal": "mood",
            "effort": "low",
            "status": "active",
            "start_date": (today - timedelta(days=24)).isoformat(),
            "target_days": 7,
        },
    )
    db.update_experiment(
        uid,
        exp_playbook["id"],
        {
            "status": "playbook",
            "verdict_helped": "helped",
            "verdict_effort": "easy",
            "verdict_note": "Easy anchor before checking messages.",
        },
        today_date=today,
    )

    # Shelved experiment
    exp_shelved = db.create_experiment(
        uid,
        {
            "catalog_key": "afternoon_water_snack",
            "title": "2pm water and snack",
            "rule_text": "Have a glass of water and a small snack mid-afternoon even if you aren't hungry.",
            "why_it_helps": "Checks whether afternoon fog or crankiness is actually hunger or dehydration.",
            "goal": "meds",
            "effort": "low",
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
            "verdict_note": "Hard to remember during back-to-back afternoon blocks.",
        },
        today_date=today,
    )

    # 4. Pre-seeded AI Coach thread with a live pending proposal card
    thread = db.create_thread(uid, "Afternoon dip patterns")
    db.add_message(
        uid,
        thread["id"],
        role="user",
        content="Why do some afternoons feel smooth on 27 mg while others feel wired or foggy?",
    )
    asst_msg = db.add_message(
        uid,
        thread["id"],
        role="assistant",
        content=(
            "Across the last 4 weeks, your roughest afternoons (`crash` / `wired`) cluster on days "
            "with both `skipped_meal` and `caffeine`. On days with `ate_protein` and no coffee, "
            "27 mg holds steady through 2:30 PM. Try testing a caffeine-free week on med days below."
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
                "title": "Start 7-day no-caffeine-with-meds test",
                "summary": "Skip coffee on med days for 7 days to test whether afternoon crashes disappear.",
                "payload": {
                    "catalog_key": "no_caffeine_with_meds",
                    "title": "Skip caffeine on med days",
                    "rule_text": "Skip coffee and energy drinks on days you take meds (water or decaf instead).",
                    "why_it_helps": "Caffeine on top of stimulants often causes jitters, tension, or a harder drop.",
                    "goal": "meds",
                    "effort": "low",
                    "target_days": 7,
                },
            }
        ],
    )

    return {
        "medications": 2,
        "pulses": pulses_created,
        "experiments": 4,
        "proposals": 1,
    }


def _seed_student_nomed(db: FocusDB, cfg: Settings, uid: str, today: date, tz_name: str) -> dict[str, int]:
    """Medication-free student workspace with custom 3-facet labels and near-cap usage."""
    db.update_profile(
        uid,
        {
            "notes": "After-school study routine: short blocks, instrumentals, and phone in another room.",
        },
    )
    db.update_facet_config(
        uid,
        {
            "show_meds": False,
            "facets": {
                "focus": {
                    "label": "Focus",
                    "options": {"1": "Scattered", "2": "Steady", "3": "Locked in"},
                    "enabled": True,
                },
                "mood": {
                    "label": "Calm",
                    "options": {"1": "Stressed", "2": "Okay", "3": "Calm"},
                    "enabled": True,
                },
                "energy": {
                    "label": "Drive",
                    "options": {"1": "Tired", "2": "Ready", "3": "Pumped"},
                    "enabled": True,
                },
            },
        },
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
        tags = ["phone_spiral", "stuck"] if phone_spiral else ["in_flow", "got_outside" if got_outside else "moved"]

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
                "activity": "Homework" if idx % 2 == 0 else "Project build",
                "note": "After-school study block",
            },
        )
        pulses += 1

    exp = db.create_experiment(
        uid,
        {
            "catalog_key": "game_ost_focus",
            "title": "Game soundtrack for focus",
            "rule_text": "Play an instrumental video-game soundtrack (no vocals) during focus work.",
            "why_it_helps": "Game music is built to keep your brain engaged without distracting you.",
            "goal": "focus",
            "effort": "low",
            "status": "active",
            "start_date": (today - timedelta(days=4)).isoformat(),
            "target_days": 7,
        },
    )
    for delta in (4, 3, 2, 1, 0):
        db.upsert_experiment_checkin(uid, exp["id"], (today - timedelta(days=delta)).isoformat(), "done")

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

    return {"pulses": pulses, "experiments": 1, "usage_events": 1}


def seed_focus_sample(
    db: FocusDB,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    request: Request | None = None,
) -> dict[str, int]:
    """Seed one curated Focus Lab scenario into the sample user's isolated workspace."""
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
