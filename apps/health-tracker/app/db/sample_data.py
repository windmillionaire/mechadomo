"""Realistic sample data seeder and selective sample-only cleanup."""

from __future__ import annotations

import json
import shutil
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.db.entries import EntriesMixin
from app.db.interventions import InterventionsMixin
from app.db.meds_labs import MedsLabsMixin
from app.db.schema import (
    _SAMPLE_DOCTOR_QUESTIONS,
    _SAMPLE_GOALS_TEXT,
    _SAMPLE_HEALTH_NOTES,
    _SAMPLE_TABLES,
    _json_dumps,
    _json_loads,
    utc_now,
)
from app.db.users import UsersMixin
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider
from toolbox_core.tz import today_in_tz

if TYPE_CHECKING:
    from fastapi import Request

    from app.config import Settings
    from app.db import Database


class SampleDataMixin(UsersMixin, EntriesMixin, MedsLabsMixin, InterventionsMixin):
    def clear_sample_data(self, user_id: str) -> dict[str, int]:
        """Remove ONLY rows tagged is_sample=1; real user entries, vitals, meds, labs, and notes are preserved."""
        removed: dict[str, int] = {}
        with self.connect() as conn:
            for tbl in _SAMPLE_TABLES:
                cur = conn.execute(f"DELETE FROM {tbl} WHERE user_id = ? AND is_sample = 1", (user_id,))
                removed[tbl] = cur.rowcount

            prof = conn.execute("SELECT * FROM user_profile WHERE user_id = ?", (user_id,)).fetchone()
            if prof and prof["sample_seeded"]:
                saved = conn.execute(
                    "SELECT changes_json FROM sample_profile_changes WHERE user_id = ?", (user_id,)
                ).fetchone()
                # Older installations have no provenance for numeric values.
                changes = (
                    json.loads(saved[0])
                    if saved
                    else {
                        "goals_text": ["", _SAMPLE_GOALS_TEXT],
                        "health_notes": ["", _SAMPLE_HEALTH_NOTES],
                        "questions_added": _SAMPLE_DOCTOR_QUESTIONS,
                    }
                )
                for field in ("age", "sex", "height_in", "target_weight_lb", "goals_text", "health_notes"):
                    if field in changes and prof[field] == changes[field][1]:
                        conn.execute(
                            f"UPDATE user_profile SET {field} = ? WHERE user_id = ?", (changes[field][0], user_id)
                        )
                questions = _json_loads(prof["doctor_questions_json"], [])
                kept = [q for q in questions if q not in changes["questions_added"]]
                conn.execute(
                    "UPDATE user_profile SET sample_seeded = 0, doctor_questions_json = ?, updated_at = ? "
                    "WHERE user_id = ?",
                    (_json_dumps(kept), utc_now(), user_id),
                )
                conn.execute("DELETE FROM sample_profile_changes WHERE user_id = ?", (user_id,))
        return removed

    def clear_user_health_data(self, user_id: str) -> None:
        with self.transaction() as conn:
            self.clear_sample_data(user_id)
            conn.execute("DELETE FROM omni_receipts WHERE user_id = ?", (user_id,))
            for tbl in _SAMPLE_TABLES:
                conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (user_id,))
            conn.execute(
                "UPDATE user_profile SET sample_seeded = 0, goals_text = '', health_notes = '', "
                "doctor_questions_json = '[]', updated_at = ? WHERE user_id = ?",
                (utc_now(), user_id),
            )

    def seed_sample_data(self, user_id: str, today: date | None = None) -> dict[str, int]:
        with self.transaction():
            return self._seed_sample_data(user_id, today)

    def _seed_sample_data(self, user_id: str, today: date | None) -> dict[str, int]:
        """Populate 35 days of realistic personal health data showcasing correlations & playbook drift."""
        self.clear_sample_data(user_id)
        ref = today or date.today()
        existing_prof = self.get_profile(user_id)
        merged_qs = list(existing_prof.get("doctor_questions") or [])
        for sq in _SAMPLE_DOCTOR_QUESTIONS:
            if sq not in merged_qs:
                merged_qs.append(sq)
        prof_updates: dict[str, Any] = {
            "sample_seeded": True,
            "doctor_questions": merged_qs,
        }
        if existing_prof.get("age") is None:
            prof_updates["age"] = 41
        if not (existing_prof.get("sex") or "").strip():
            prof_updates["sex"] = "M"
        if existing_prof.get("height_in") is None:
            prof_updates["height_in"] = 70.0
        if existing_prof.get("target_weight_lb") is None:
            prof_updates["target_weight_lb"] = 178.0
        if not (existing_prof.get("goals_text") or "").strip():
            prof_updates["goals_text"] = _SAMPLE_GOALS_TEXT
        if not (existing_prof.get("health_notes") or "").strip():
            prof_updates["health_notes"] = _SAMPLE_HEALTH_NOTES
        seeded = self.update_profile(user_id, prof_updates)
        changes = {
            field: [existing_prof.get(field), seeded[field]]
            for field in prof_updates
            if field not in {"sample_seeded", "doctor_questions"}
        }
        changes["questions_added"] = [q for q in merged_qs if q not in existing_prof["doctor_questions"]]
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO sample_profile_changes (user_id, changes_json) VALUES (?, ?)",
                (user_id, _json_dumps(changes)),
            )

        # Medications & Supplements (with realistic titration & change dates)
        m1 = self.create_med(
            user_id,
            {
                "name": "Amlodipine",
                "kind": "medication",
                "dose": "5 mg",
                "schedule_slot": "morning",
                "started_on": (ref - timedelta(days=120)).isoformat(),
                "intended_effect": "Maintenance morning blood pressure control (<125/80 mmHg)",
                "notes": "BP management — take with breakfast",
                "is_sample": True,
            },
        )
        m2 = self.create_med(
            user_id,
            {
                "name": "Vitamin D3",
                "kind": "supplement",
                "dose": "2000 IU",
                "schedule_slot": "morning",
                "started_on": (ref - timedelta(days=90)).isoformat(),
                "intended_effect": "Raise serum 25-OH Vitamin D above 50 ng/mL",
                "is_sample": True,
            },
        )
        m3 = self.create_med(
            user_id,
            {
                "name": "Magnesium Glycinate",
                "kind": "supplement",
                "dose": "200 mg",
                "schedule_slot": "bedtime",
                "started_on": (ref - timedelta(days=26)).isoformat(),
                "intended_effect": "Reduce 3 AM awakenings and improve overnight sleep continuity",
                "change_note": "Started 200 mg before bed to establish baseline tolerance",
                "is_sample": True,
            },
        )
        self.record_med_dose_change(
            user_id,
            m3["id"],
            dose="400 mg",
            effective_on=(ref - timedelta(days=18)).isoformat(),
            change_reason="Increased to 400 mg before bed to test sleep continuity",
            is_sample=True,
        )
        m3 = self.get_med(user_id, m3["id"]) or m3

        # Labs
        lab_dt = (ref - timedelta(days=48)).isoformat()
        for row in (
            ("Lipid Panel", "LDL Cholesterol", 128.0, "mg/dL", 0.0, 99.0, "high"),
            ("Lipid Panel", "HDL Cholesterol", 54.0, "mg/dL", 40.0, 100.0, "normal"),
            ("Lipid Panel", "Triglycerides", 118.0, "mg/dL", 0.0, 149.0, "normal"),
            ("Metabolic", "HbA1c", 5.4, "%", 4.0, 5.6, "normal"),
            ("Metabolic", "Fasting Glucose", 94.0, "mg/dL", 70.0, 99.0, "normal"),
            ("Vitamins", "Vitamin D, 25-OH", 36.0, "ng/mL", 30.0, 100.0, "normal"),
        ):
            self.create_lab(
                user_id,
                {
                    "test_date": lab_dt,
                    "panel_name": row[0],
                    "biomarker": row[1],
                    "value_num": row[2],
                    "value_text": str(row[2]),
                    "unit": row[3],
                    "ref_low": row[4],
                    "ref_high": row[5],
                    "flag": row[6],
                    "is_sample": True,
                },
            )

        # Interventions showcasing ALL 3 lifecycle states!
        # 1. Graduated Playbook habit (recently slipping -> triggers Regression Watch!)
        i_play = self.create_intervention(
            user_id,
            {
                "title": "No caffeine after 1:00 PM",
                "rule_text": "Keep all coffee/tea/espresso before 1:00 PM",
                "hypothesis": "Afternoon caffeine delays deep sleep and causes 3 AM awakenings.",
                "status": "playbook",
                "target_metric": "sleep_hours",
                "target_direction": "higher",
                "auto_detect_rule": "no_caffeine_after_13",
                "start_date": (ref - timedelta(days=34)).isoformat(),
                "planned_end_date": (ref - timedelta(days=20)).isoformat(),
                "graduated_at": (ref - timedelta(days=20)).isoformat() + "T12:00:00Z",
                "proven_effect_summary": "+0.7h avg sleep & fewer awakenings vs. baseline",
                "outcome_notes": "Clear win during 14-day trial. Graduated to permanent Playbook.",
                "is_sample": True,
            },
        )
        # 2. Currently Testing N-of-1 Experiment
        i_test = self.create_intervention(
            user_id,
            {
                "title": "30-min brisk walk after dinner",
                "rule_text": "Walk at least 30 minutes most evenings after dinner",
                "hypothesis": "Post-dinner walks lower next-morning systolic BP and help weight trend.",
                "status": "testing",
                "target_metric": "bp_systolic",
                "target_direction": "lower",
                "auto_detect_rule": "walk_30m",
                "start_date": (ref - timedelta(days=10)).isoformat(),
                "planned_end_date": (ref + timedelta(days=4)).isoformat(),
                "baseline_days": 14,
                "is_sample": True,
            },
        )
        # 3. Tried & Archived (didn't help — AI won't re-suggest)
        self.create_intervention(
            user_id,
            {
                "title": "Tart cherry juice before bed",
                "rule_text": "Drink 4 oz unsweetened tart cherry juice 60 min before bed",
                "hypothesis": "Natural melatonin might improve sleep duration.",
                "status": "archived",
                "target_metric": "sleep_hours",
                "target_direction": "higher",
                "start_date": (ref - timedelta(days=60)).isoformat(),
                "planned_end_date": (ref - timedelta(days=46)).isoformat(),
                "archived_at": (ref - timedelta(days=45)).isoformat() + "T12:00:00Z",
                "proven_effect_summary": "No measurable change (+0.05h sleep) and added sugar",
                "outcome_notes": "Did not improve sleep continuity; added unnecessary evening carbs.",
                "is_sample": True,
            },
        )

        # 35 days of realistic logs with genuine, discoverable statistical signals:
        # - Late caffeine (>13:00) reduces sleep by ~0.75h & sleep quality by 1
        # - Days with 30m walk lower next-morning systolic BP by ~5 mmHg
        # - High-sodium dinners raise next-morning systolic BP by ~4 mmHg
        # - Playbook adherence on "No caffeine after 1 PM" was strong in weeks 2-4, slipped in last 5 days!
        entries_count = 0
        vitals_count = 0
        for offset in range(34, -1, -1):
            d = ref - timedelta(days=offset)
            ds = d.isoformat()
            day_idx = 34 - offset

            # Morning coffee every day
            self.create_entry(
                user_id,
                {
                    "entry_type": "caffeine",
                    "local_date": ds,
                    "occurred_at": f"{ds}T07:45",
                    "title": "Black coffee",
                    "tags": ["coffee", "caffeine"],
                    "metrics": {"caffeine_mg": 140},
                    "source": "sample",
                    "is_sample": True,
                },
            )
            entries_count += 1

            # Afternoon caffeine pattern: frequent in baseline (days 0-12), rare in playbook peak (13-28),
            # slipping again in last 6 days (29-34) to demonstrate Regression Watch!
            late_caffeine = (
                (day_idx <= 12 and day_idx % 2 == 0)
                or (day_idx in {19, 25})
                or (day_idx >= 29 and day_idx % 2 == 1)
            )
            if late_caffeine:
                self.create_entry(
                    user_id,
                    {
                        "entry_type": "caffeine",
                        "local_date": ds,
                        "occurred_at": f"{ds}T15:15",
                        "title": "Afternoon iced latte",
                        "tags": ["coffee", "caffeine", "dairy"],
                        "metrics": {"caffeine_mg": 120, "kcal": 140},
                        "source": "sample",
                        "is_sample": True,
                    },
                )
                entries_count += 1

            # Alcohol ~2 nights/week
            had_alcohol = day_idx % 4 == 3
            if had_alcohol:
                self.create_entry(
                    user_id,
                    {
                        "entry_type": "alcohol",
                        "local_date": ds,
                        "occurred_at": f"{ds}T20:15",
                        "title": "2 craft IPAs",
                        "tags": ["alcohol", "beer", "evening"],
                        "metrics": {"std_drinks": 2.2, "kcal": 380},
                        "source": "sample",
                        "is_sample": True,
                    },
                )
                entries_count += 1

            # Lunch (occasional French dip sandwich / high sodium)
            high_sodium_day = day_idx % 3 == 1
            if high_sodium_day:
                self.create_entry(
                    user_id,
                    {
                        "entry_type": "meal",
                        "local_date": ds,
                        "occurred_at": f"{ds}T12:40",
                        "title": "French dip sandwich with au jus",
                        "meal_slot": "lunch",
                        "tags": ["beef", "refined_carbs", "high_sodium", "restaurant"],
                        "metrics": {"kcal": 780, "protein_g": 44, "fiber_g": 3, "sodium_mg": 1650},
                        "source": "sample",
                        "is_sample": True,
                    },
                )
            else:
                self.create_entry(
                    user_id,
                    {
                        "entry_type": "meal",
                        "local_date": ds,
                        "occurred_at": f"{ds}T12:30",
                        "title": "Grilled chicken grain bowl",
                        "meal_slot": "lunch",
                        "tags": ["poultry", "high_protein", "high_fiber", "whole_foods"],
                        "metrics": {"kcal": 560, "protein_g": 46, "fiber_g": 11, "sodium_mg": 620},
                        "source": "sample",
                        "is_sample": True,
                    },
                )
            entries_count += 1

            # Dinner
            self.create_entry(
                user_id,
                {
                    "entry_type": "meal",
                    "local_date": ds,
                    "occurred_at": f"{ds}T19:00" if not had_alcohol else f"{ds}T20:30",
                    "title": "Salmon, roasted broccoli & rice" if day_idx % 2 == 0 else "Turkey chili with avocado",
                    "meal_slot": "dinner",
                    "tags": ["high_protein", "vegetables", "whole_foods"],
                    "metrics": {"kcal": 640, "protein_g": 42, "fiber_g": 9, "sodium_mg": 680},
                    "source": "sample",
                    "is_sample": True,
                },
            )
            entries_count += 1

            # Activity: 30m walk (sparse before experiment day 24, consistent during experiment!)
            did_walk = (day_idx < 24 and day_idx % 3 == 0) or (day_idx >= 24 and day_idx % 5 != 0)
            if did_walk:
                self.create_entry(
                    user_id,
                    {
                        "entry_type": "activity",
                        "local_date": ds,
                        "occurred_at": f"{ds}T19:45",
                        "title": "30-min evening walk",
                        "tags": ["walking", "cardio", "low_impact"],
                        "metrics": {"duration_min": 32, "intensity": "moderate", "distance_mi": 1.8, "active_kcal": 165},
                        "source": "sample",
                        "is_sample": True,
                    },
                )
                entries_count += 1

            # Weight trend: slowly dropping from 186.8 -> 183.4 with realistic daily noise
            if day_idx % 2 == 0 or offset == 0:
                w = round(186.8 - (day_idx * 0.095) + (0.45 if high_sodium_day else -0.2), 1)
                self.create_vital(
                    user_id,
                    {
                        "vital_type": "weight",
                        "local_date": ds,
                        "recorded_at": f"{ds}T07:15",
                        "time_of_day": "am",
                        "weight_lb": w,
                        "source": "sample",
                        "is_sample": True,
                    },
                )
                vitals_count += 1

            # Blood Pressure & morning Sleep (driven by yesterday's walk, sodium, caffeine, alcohol, late dinner)
            prev_idx = day_idx - 1
            prev_walk = prev_idx >= 0 and (
                (prev_idx < 24 and prev_idx % 3 == 0) or (prev_idx >= 24 and prev_idx % 5 != 0)
            )
            prev_sodium = prev_idx >= 0 and (prev_idx % 3 == 1)
            prev_late_caffeine = prev_idx >= 0 and (
                (prev_idx <= 12 and prev_idx % 2 == 0)
                or (prev_idx in {19, 25})
                or (prev_idx >= 29 and prev_idx % 2 == 1)
            )
            prev_had_alcohol = prev_idx >= 0 and (prev_idx % 4 == 3)
            prev_late_dinner = prev_had_alcohol
            sys_bp = int(round(127 - (5 if prev_walk else 0) + (4 if prev_sodium else 0) + ((day_idx % 3) - 1)))
            dia_bp = int(round(81 - (3 if prev_walk else 0) + (2 if prev_sodium else 0)))
            self.create_vital(
                user_id,
                {
                    "vital_type": "bp",
                    "local_date": ds,
                    "recorded_at": f"{ds}T07:25",
                    "time_of_day": "am",
                    "systolic": sys_bp,
                    "diastolic": dia_bp,
                    "pulse": 64 if prev_walk else 68,
                    "source": "sample",
                    "is_sample": True,
                },
            )
            vitals_count += 1

            # Sleep (recorded in morning on day ds -> reflects previous day's caffeine/alcohol/walk/late-dinner)
            sleep_h = round(
                7.6
                - (0.85 if prev_late_caffeine else 0.0)
                - (0.45 if prev_had_alcohol else 0.0)
                - (0.15 if prev_late_dinner else 0.0)
                + (0.25 if prev_walk else 0.0)
                + (((day_idx % 5) - 2) * 0.08),
                2,
            )
            sleep_q = max(
                1,
                min(
                    5,
                    int(
                        round(
                            4
                            - (1 if prev_late_caffeine else 0)
                            - (1 if prev_had_alcohol else 0)
                            + (0.4 if prev_walk else 0)
                        )
                    ),
                ),
            )
            self.create_vital(
                user_id,
                {
                    "vital_type": "sleep",
                    "local_date": ds,
                    "recorded_at": f"{ds}T07:05",
                    "sleep_hours": sleep_h,
                    "sleep_quality": sleep_q,
                    "bedtime": "22:45" if not prev_had_alcohol else "23:30",
                    "wake_time": "06:30",
                    "awakenings": 2 if prev_late_caffeine else 0,
                    "resting_hr": 58 + (4 if prev_had_alcohol else 0),
                    "source": "sample",
                    "is_sample": True,
                },
            )
            vitals_count += 1

            # Daily Check-in
            energy = max(1, min(5, 4 if sleep_h >= 7.2 else 2))
            mood = max(1, min(5, 4 if did_walk else 3))
            stress = 3 if late_caffeine else 2
            self.create_vital(
                user_id,
                {
                    "vital_type": "checkin",
                    "local_date": ds,
                    "recorded_at": f"{ds}T21:00",
                    "energy": energy,
                    "mood": mood,
                    "stress": stress,
                    "source": "sample",
                    "is_sample": True,
                },
            )
            vitals_count += 1

            # Med stack check-offs (most days)
            if day_idx % 9 != 0:
                self.log_med_event(
                    user_id,
                    {
                        "regimen_id": m1["id"],
                        "med_name": m1["name"],
                        "dose": m1["dose"],
                        "schedule_slot": "morning",
                        "local_date": ds,
                        "taken_at": f"{ds}T08:00",
                        "is_sample": True,
                    },
                )
                self.log_med_event(
                    user_id,
                    {
                        "regimen_id": m2["id"],
                        "med_name": m2["name"],
                        "dose": m2["dose"],
                        "schedule_slot": "morning",
                        "local_date": ds,
                        "taken_at": f"{ds}T08:00",
                        "is_sample": True,
                    },
                )
            if day_idx >= 16:
                self.log_med_event(
                    user_id,
                    {
                        "regimen_id": m3["id"],
                        "med_name": m3["name"],
                        "dose": m3["dose"],
                        "schedule_slot": "bedtime",
                        "local_date": ds,
                        "taken_at": f"{ds}T22:00",
                        "is_sample": True,
                    },
                )

            # Intervention check-ins for playbook & active experiment
            if day_idx >= 0:
                self.upsert_intervention_checkin(
                    user_id,
                    i_play["id"],
                    local_date=ds,
                    status="missed" if late_caffeine else "done",
                    source="auto",
                    is_sample=True,
                )
            if day_idx >= 24:
                self.upsert_intervention_checkin(
                    user_id,
                    i_test["id"],
                    local_date=ds,
                    status="done" if did_walk else "missed",
                    source="auto",
                    is_sample=True,
                )

        return {"entries": entries_count, "vitals": vitals_count}


HEALTH_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="35-day health & labs",
        description="35 days of meals, vitals, sleep, medications, labs, habits, and a pending AI Health Advisor proposal",
        default_role="member",
    ),
    SampleScenario(
        key="near_cap",
        label="Near budget cap",
        description="35-day health & labs plus synthetic monthly AI usage near the member budget cap",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Blank workspace for reviewing first-log onboarding and empty states",
        default_role="member",
    ),
)


def _remove_user_dirs(cfg: Settings, uid: str) -> None:
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(uid))[:80] or "user"
    for name in {uid, safe}:
        target = cfg.users_dir / name
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)


def reset_health_sample(db: Database, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all domain rows, advisor history, usage events, and workspace files for the sample user."""
    uid = str(user["id"])
    removed: dict[str, int] = {}
    db.clear_user_health_data(uid)
    with db.connect() as conn:
        for table in ("protocols", "advisor_threads", "usage_events", "push_subscriptions", "push_preferences"):
            cur = conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
            removed[table] = cur.rowcount
        conn.execute(
            """
            UPDATE user_profile
            SET age = NULL,
                sex = '',
                height_in = NULL,
                timezone = '',
                target_weight_lb = NULL,
                goals_text = '',
                health_notes = '',
                doctor_questions_json = '[]',
                nudge_notes_json = '[]',
                sample_seeded = 0,
                updated_at = ?
            WHERE user_id = ?
            """,
            (utc_now(), uid),
        )
    _remove_user_dirs(cfg, uid)
    return removed


def has_health_sample_data(db: Database, user: dict[str, Any]) -> bool:
    uid = str(user["id"])
    return bool(
        db.list_entries(uid, limit=1)
        or db.list_vitals(uid, limit=1)
        or db.list_meds(uid)
        or db.list_interventions(uid)
        or db.list_labs(uid, limit=1)
    )


def _seed_sample_advisor_thread(db: Database, uid: str) -> None:
    thread = db.create_thread(uid, title="Sleep continuity & evening walk check-in")
    db.add_message(
        uid,
        thread["id"],
        role="user",
        content=(
            "My sleep continuity feels better since bumping Magnesium Glycinate to 400 mg, "
            "and afternoon lattes crept back in this week. What should I flag for my next checkup?"
        ),
    )
    asst_msg = db.add_message(
        uid,
        thread["id"],
        role="assistant",
        content=(
            "Your last 35 days show a clear pattern: nights after a 3 PM latte average ~0.8h less sleep "
            "with more 3 AM awakenings, while evening walks line up with ~5 mmHg lower next-morning systolic BP. "
            "Since you recently stepped Magnesium Glycinate up to 400 mg alongside Amlodipine 5 mg, "
            "I drafted a focused doctor question below so you can add it to your clinician brief."
        ),
        model="gemini-4-neon-medium",
    )
    db.create_proposals(
        uid,
        thread["id"],
        asst_msg["id"],
        [
            {
                "action": "add_doctor_question",
                "title": "Add Magnesium & sleep question to Doctor Brief",
                "summary": "Confirm whether continuing 400 mg Magnesium Glycinate at bedtime is ideal alongside Amlodipine 5 mg.",
                "payload": {
                    "question": (
                        "Sleep continuity improved after increasing Magnesium Glycinate to 400 mg at bedtime — "
                        "any interactions or labs to watch alongside Amlodipine 5 mg?"
                    ),
                },
            }
        ],
    )


def _seed_near_cap_usage(db: Database, cfg: Settings, uid: str) -> None:
    limits = cfg.effective_limits()
    usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
    tok_lim = int(limits.get("member_monthly_token_limit") or 0)
    target_usd = round(usd_lim * 0.85, 2) if usd_lim > 0 else 4.25
    target_tokens = int(tok_lim * 0.85) if tok_lim > 0 else 1_700_000
    in_tok = int(target_tokens * 0.75)
    out_tok = max(1, target_tokens - in_tok)
    db.record_usage(
        uid,
        workflow="sample_advisor_turn",
        model="gemini-4-neon-medium",
        auth_mode="api_key",
        usage={"input_tokens": in_tok, "output_tokens": out_tok},
        cost_usd=target_usd,
    )


def seed_health_sample(
    db: Database,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    request: Request | None = None,
) -> dict[str, int]:
    """Seed one curated Health Tracker scenario into the sample user's isolated workspace."""
    uid = str(user["id"])
    if request is not None:
        from app.routes.deps import user_tz

        tz = user_tz(request, db, uid, user=user)
    else:
        tz = "UTC"
    ref_today = today_in_tz(tz)

    if scenario == "empty":
        return {"entries": 0, "vitals": 0}
    counts = db.seed_sample_data(uid, today=ref_today)
    _seed_sample_advisor_thread(db, uid)
    counts["proposals"] = 1
    if scenario == "near_cap":
        _seed_near_cap_usage(db, cfg, uid)
        counts["usage_events"] = 1
    return counts


def build_health_sample_provider(db: Database, cfg: Settings) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=HEALTH_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_health_sample(db, cfg, user, scenario, request),
        reset=lambda user, _request=None: reset_health_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_health_sample_data(db, user),
    )
