"""Curated scenario seeders and clean reset for Decisions Sample Workspace."""

from __future__ import annotations

import shutil
from datetime import date, timedelta
from typing import Any

from fastapi import Request

from app.config import Settings
from app.db import DecisionsDB
from app.routes.deps import user_tz
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider
from toolbox_core.tz import today_in_tz

DECISIONS_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Full workbench",
        description="Active guided, deep, and quick decisions, revisit-due calibration, outcomes, and a pending AI proposal",
        default_role="member",
    ),
    SampleScenario(
        key="near_cap",
        label="Near budget cap",
        description="Full workbench plus synthetic monthly AI usage near the member budget cap",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Blank workspace for reviewing templates and first-decision onboarding",
        default_role="member",
    ),
)


def reset_decisions_sample(db: DecisionsDB, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all domain rows and ephemeral workspace files owned by the sample user."""
    uid = str(user["id"])
    removed: dict[str, int] = {}
    with db._connect() as conn:
        for table in ("decisions", "advisor_threads", "usage_events"):
            cur = conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
            removed[table] = cur.rowcount
    db.update_profile(uid, timezone="", default_mode="guided", notes="")
    ws_parent = cfg.users_dir / uid
    if ws_parent.is_dir():
        shutil.rmtree(ws_parent, ignore_errors=True)
    return removed


def has_decisions_sample_data(db: DecisionsDB, user: dict[str, Any]) -> bool:
    uid = str(user["id"])
    return bool(db.list_decisions(uid))


def _seed_rich_workbench(db: DecisionsDB, uid: str, today: date) -> dict[str, int]:
    db.update_profile(
        uid,
        default_mode="guided",
        notes=(
            "Prefer reversible experiments when uncertain. "
            "Protect weekday evenings and cap fixed monthly commitments."
        ),
    )

    # 1. Active Guided Decision (Step 4 — Check / Tensions with gut reactions, dealbreaker, & parked thoughts)
    guided_dec = db.create_decision(
        uid,
        title="Pick a summer robotics or coding program",
        mode="guided",
        template_key="quick_choice",
        brain_dump=(
            "We want a 2-week July program that builds real hands-on skills without burning out "
            "the whole family on cross-town commuting."
        ),
        core_question="Which July STEM program gives the best hands-on experience within a 25-minute commute?",
        reversibility="two_way",
        deadline=(today + timedelta(days=10)).isoformat(),
        good_enough_bar="Engaging hands-on project, manageable drop-off logistics, and total cost under $950.",
        out_of_scope="Overnight sleepaway camps or August sessions.",
        options=[
            {
                "title": "Maker Lab Robotics (Local)",
                "summary": "10 minutes away, small 8-kid teams building and programming rover kits.",
                "pros": ["10-minute drive", "Take-home rover kit", "Small 1:4 mentor ratio"],
                "cons": ["Shorter afternoon hours (ends 2:30 PM)", "Waitlist for late pickup"],
            },
            {
                "title": "University Youth Coding Intensive",
                "summary": "Full-day campus program covering Python games and microcontrollers.",
                "pros": ["Full 9 AM–4 PM schedule", "Strong syllabus and showcase day"],
                "cons": ["35-minute traffic commute each way", "Higher tuition ($1,150)"],
            },
            {
                "title": "Community Center Game Jam + Self-Paced",
                "summary": "Half-day neighborhood workshop paired with home electronics projects.",
                "pros": ["Budget-friendly ($380)", "Friends from school already signed up"],
                "cons": ["Less structured hardware guidance"],
            },
            {
                "title": "Online Live Bootcamp",
                "summary": "Remote Zoom cohorts with daily coding challenges.",
                "pros": ["Zero commute", "Flexible start weeks"],
                "cons": ["Too much screen time after a long school year"],
            },
        ],
        criteria=[
            {
                "name": "Hands-on excitement",
                "description": "Genuine enthusiasm to show up every morning and build things",
                "weight": 5,
                "is_dealbreaker": False,
            },
            {
                "name": "Commute & pickup sanity",
                "description": "Manageable weekday drop-off and pickup without daily rush-hour stress",
                "weight": 4,
                "is_dealbreaker": False,
            },
            {
                "name": "Fits $950 budget",
                "description": "All-in cost including supplies and extended care",
                "weight": 4,
                "is_dealbreaker": True,
            },
            {
                "name": "Social fit",
                "description": "Friendly cohort size or familiar faces",
                "weight": 3,
                "is_dealbreaker": False,
            },
        ],
        parked=[
            {"kind": "worry", "text": "What if 2:30 PM pickup clashes with Tuesday meetings?"},
            {"kind": "unknown", "text": "Confirm whether Maker Lab offers sibling/carpool matching."},
            {"kind": "constraint", "text": "Registration deposits close next Friday."},
        ],
    )
    g_id = guided_dec["id"]
    g_opts = guided_dec["options"]
    g_crits = guided_dec["criteria"]

    # Gut reactions & eliminate option 4 (Online)
    db.update_option(uid, g_id, g_opts[0]["id"], {"gut_reaction": "relief", "gut_note": "Feels calm and exciting"})
    db.update_option(uid, g_id, g_opts[1]["id"], {"gut_reaction": "neutral", "gut_note": "Impressive, but heavy drive"})
    db.update_option(uid, g_id, g_opts[2]["id"], {"gut_reaction": "relief", "gut_note": "Easy logistics with friends"})
    db.update_option(
        uid,
        g_id,
        g_opts[3]["id"],
        {"status": "eliminated", "gut_reaction": "dread", "gut_note": "Another Zoom week feels draining"},
    )
    # Mark one parked item resolved
    if guided_dec.get("parked"):
        db.update_parked(uid, g_id, guided_dec["parked"][2]["id"], resolved=True)

    # Scores creating realistic tension between Maker Lab (strongest excitement) and Community Center (easiest budget/social)
    score_matrix = [
        # (opt_idx, crit_idx, score, failed, note)
        (0, 0, 5, False, "Rover build is top interest"),
        (0, 1, 4, False, "10-min drive, early pickup"),
        (0, 2, 4, False, "$820 all-in"),
        (0, 3, 4, False, "Small collaborative groups"),
        (1, 0, 4, False, "Strong syllabus"),
        (1, 1, 2, False, "70 min/day in traffic"),
        (1, 2, 1, True, "$1,150 exceeds $950 ceiling"),
        (1, 3, 3, False, "Larger lecture-style cohort"),
        (2, 0, 3, False, "Fun, less hardware depth"),
        (2, 1, 5, False, "Walkable neighborhood center"),
        (2, 2, 5, False, "$380 leaves room for home kits"),
        (2, 3, 5, False, "Two classmates enrolled"),
    ]
    for oi, ci, sc, failed, note in score_matrix:
        db.upsert_score(
            uid,
            g_id,
            option_id=g_opts[oi]["id"],
            criterion_id=g_crits[ci]["id"],
            score=sc,
            dealbreaker_failed=failed,
            note=note,
        )

    db.update_decision(
        uid,
        g_id,
        {
            "current_step": 4,
            "pairwise_completed_at": (today - timedelta(days=1)).isoformat() + "T18:00:00Z",
        },
    )
    db.update_guided(
        uid,
        g_id,
        {
            "rank_base_weights": {c["id"]: c["weight"] for c in g_crits},
            "notes": {
                "frame": {
                    "summary": "Your real trade-off is rover hardware depth versus effortless pickup logistics.",
                    "source": "sample",
                },
                "check": {
                    "summary": "Maker Lab leads on excitement while Community Center wins on commute and cost.",
                    "source": "sample",
                },
            },
        },
    )

    # 2. Active Deep Decision (Step 4 — Stress Test with premortem & 10-10-10)
    deep_dec = db.create_decision(
        uid,
        title="Replace the 2016 sedan or keep it two more years",
        mode="deep",
        template_key="big_purchase",
        core_question="Should we buy a certified used hybrid now or put $1,800 into maintenance and revisit in 2 years?",
        reversibility="costly",
        deadline=(today + timedelta(days=25)).isoformat(),
        good_enough_bar="Reliable family transport with predictable total cost and zero payment stress.",
        options=[
            {
                "title": "Keep 2016 sedan + do 90k service",
                "summary": "Spend ~$1,800 on tires, brakes, and fluids; save $550/mo toward next car.",
                "pros": ["No monthly car payment", "Lower insurance and registration"],
                "cons": ["Missing modern driver-assist safety tech", "Occasional repair surprises"],
            },
            {
                "title": "Buy 3-year-old certified hybrid SUV",
                "summary": "Pay cash + small credit-union loan for a 2023 hybrid with 32k miles.",
                "pros": ["42 MPG and modern safety suite", "3-year CPO powertrain warranty"],
                "cons": ["$29,500 outlay plus higher insurance"],
            },
            {
                "title": "Lease a compact EV for 24 months",
                "summary": "Bridge two years while battery/charging options mature.",
                "pros": ["Predictable monthly outlay", "Zero maintenance worries"],
                "cons": ["Mileage cap on road trips", "No equity at turn-in"],
            },
        ],
        criteria=[
            {"name": "Total 3-year cost", "weight": 5, "is_dealbreaker": True, "description": "Cash flow comfort"},
            {"name": "Safety & reliability", "weight": 5, "is_dealbreaker": False, "description": "Highway confidence"},
            {"name": "Everyday simplicity", "weight": 3, "is_dealbreaker": False, "description": "Low hassle"},
        ],
    )
    d_id = deep_dec["id"]
    d_opts = deep_dec["options"]
    d_crits = deep_dec["criteria"]
    for oi, scores in enumerate(((5, 3, 4), (3, 5, 4), (2, 4, 3))):
        for ci, val in enumerate(scores):
            db.upsert_score(uid, d_id, option_id=d_opts[oi]["id"], criterion_id=d_crits[ci]["id"], score=val)
    db.update_decision(
        uid,
        d_id,
        {
            "current_step": 4,
            "stress_test": {
                "premortem": "If we regret keeping the sedan, it will be because an unexpected transmission repair hits before a summer road trip.",
                "mitigation": "Get an independent pre-road-trip inspection before committing to the 90k service.",
                "ten_days": "Keeping it feels calm and avoids dealership fatigue.",
                "ten_months": "An extra $5,500 sitting in the car replacement fund feels great.",
                "ten_years": "Completely indifferent—both paths are minor blips.",
                "info_check": "Ask our independent mechanic for a 15-minute undercarriage & battery health check.",
                "info_check_done": False,
            },
        },
    )

    # 3. Active Quick Decision (Step 2 — Compare)
    quick_dec = db.create_decision(
        uid,
        title="Keep, shrink, or drop Thursday evening league",
        mode="quick",
        template_key="keep_or_drop",
        core_question="Is Thursday evening league still energizing or just adding mid-week rush?",
        reversibility="two_way",
        options=[
            {"title": "Keep full season", "summary": "Play every Thursday through spring."},
            {"title": "Drop to sub roster", "summary": "Play 1–2 Thursdays a month when energy is high."},
            {"title": "Sit out this season", "summary": "Free up Thursday nights and re-evaluate in fall."},
        ],
        criteria=[
            {"name": "Return on energy", "weight": 4, "is_dealbreaker": False},
            {"name": "Weeknight calm", "weight": 4, "is_dealbreaker": False},
        ],
    )
    db.update_decision(uid, quick_dec["id"], {"current_step": 2})

    # 4. Decided — Revisit Due (populates Calibration due-for-review badge!)
    revisit_dec = db.create_decision(
        uid,
        title="Switch home fiber internet tier",
        mode="quick",
        core_question="Drop from 1 Gbps to 300 Mbps to save $35/month?",
        reversibility="two_way",
        options=[
            {"title": "Downgrade to 300 Mbps", "summary": "Saves $420/year; upgradeable anytime online."},
            {"title": "Keep 1 Gbps plan", "summary": "Keep headroom for large backups."},
        ],
    )
    db.update_decision(
        uid,
        revisit_dec["id"],
        {
            "status": "decided",
            "chosen_option_id": revisit_dec["options"][0]["id"],
            "decision_reason": "Two-way door saving $420/year with zero contract lock-in.",
            "first_step": "Switch tier in provider portal on Saturday morning.",
            "first_step_done": True,
            "pivot_trigger": "Upgrade back immediately if video calls stutter twice in a week.",
            "confidence": 4,
            "revisit_date": (today - timedelta(days=3)).isoformat(),
            "decided_at": (today - timedelta(days=45)).isoformat() + "T14:30:00Z",
        },
    )

    # 5. Three Decided + Reviewed Decisions (drives Calibration Journal stats & outcomes)
    reviewed_specs = [
        (
            "Hire bi-weekly lawn service vs DIY",
            "Hire local crew for peak growing season",
            "Reclaim 3 hours every other weekend during busy spring months.",
            4,
            "glad",
            "no",
            "Best trade-off of the quarter—weekends felt noticeably calmer.",
            95,
        ),
        (
            "Join downtown coworking pass",
            "10-day flex pass instead of dedicated desk",
            "Test whether working outside the house boosts deep focus.",
            3,
            "mixed",
            "partly",
            "Great for writing days, but commuting ate more time than expected.",
            72,
        ),
        (
            "Buy espresso grinder upgrade right away",
            "Order mid-tier burr grinder immediately",
            "Thought faster workflow would cut morning friction.",
            5,
            "regret",
            "yes",
            "Over-confident on a small annoyance; should have waited 2 weeks to test if the urge passed.",
            55,
        ),
    ]
    for title, opt_title, reason, conf, rating, worry, takeaway, days_ago in reviewed_specs:
        d = db.create_decision(
            uid,
            title=title,
            mode="quick",
            options=[
                {"title": opt_title, "summary": reason},
                {"title": "Keep status quo", "summary": "No change for now."},
            ],
        )
        db.update_decision(
            uid,
            d["id"],
            {
                "status": "decided",
                "chosen_option_id": d["options"][0]["id"],
                "decision_reason": reason,
                "first_step": "Complete setup within 48 hours.",
                "first_step_done": True,
                "confidence": conf,
                "revisit_date": (today - timedelta(days=max(7, days_ago - 30))).isoformat(),
                "decided_at": (today - timedelta(days=days_ago)).isoformat() + "T16:00:00Z",
            },
        )
        db.add_outcome(
            uid,
            d["id"],
            outcome_rating=rating,
            worry_happened=worry,
            takeaway=takeaway,
        )

    # 6. Archived decision (for Archived filter coverage)
    arch = db.create_decision(
        uid,
        title="Host neighborhood block potluck in April",
        mode="quick",
        options=[{"title": "Co-host on Saturday afternoon", "summary": "Split setup with two neighbors."}],
    )
    db.update_decision(uid, arch["id"], {"status": "archived"})

    # 7. Pre-seeded AI Adviser thread with a live pending proposal card (ready to test Apply + Undo!)
    thread = db.create_thread(uid, title="Summer program trade-offs", decision_id=g_id)
    db.add_message(
        uid,
        thread["id"],
        role="user",
        content="Maker Lab looks more exciting, but the 2:30 PM pickup worries me. What should I check before deciding?",
    )
    asst_msg = db.add_message(
        uid,
        thread["id"],
        role="assistant",
        content=(
            "Since Maker Lab leads on hands-on excitement and stays under your $950 cap, the main "
            "hinge is the 2:30 PM pickup gap. Before ruling it out, verify two concrete logistics "
            "questions—I drafted them for your Worries Jar below so you can track them alongside the board."
        ),
        model="gemini-4-neon-medium",
    )
    db.create_proposals(
        uid,
        thread["id"],
        asst_msg["id"],
        [
            {
                "action": "add_parked_thoughts",
                "title": "Park 2 pickup-logistics checks",
                "summary": "Add carpool and extended-care questions to the Worries Jar for Maker Lab.",
                "payload": {
                    "decision_id": g_id,
                    "items": [
                        {
                            "kind": "unknown",
                            "text": "Check whether Maker Lab waitlist for 4:30 PM pickup usually clears before June.",
                        },
                        {
                            "kind": "constraint",
                            "text": "Ask two neighborhood parents if they want to split afternoon pickup.",
                        },
                    ],
                },
            }
        ],
        decision_id=g_id,
    )

    return {
        "decisions": 8,
        "outcomes": 3,
        "proposals": 1,
    }


def _seed_near_cap_usage(db: DecisionsDB, cfg: Settings, uid: str) -> None:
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
        usage={"input_tokens": in_tok, "output_tokens": out_tok, "total_tokens": target_tokens},
        cost_usd=target_usd,
    )


def seed_decisions_sample(
    db: DecisionsDB,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    request: Request | None = None,
) -> dict[str, int]:
    """Seed one curated Decisions scenario into the sample user's isolated workspace."""
    uid = str(user["id"])
    tz = user_tz(request, db, uid, user=user) if request is not None else "UTC"
    ref_today = today_in_tz(tz)

    if scenario == "empty":
        return {"decisions": 0}
    counts = _seed_rich_workbench(db, uid, ref_today)
    if scenario == "near_cap":
        _seed_near_cap_usage(db, cfg, uid)
        counts["usage_events"] = 1
    return counts


def build_decisions_sample_provider(db: DecisionsDB, cfg: Settings) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=DECISIONS_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_decisions_sample(db, cfg, user, scenario, request),
        reset=lambda user, _request=None: reset_decisions_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_decisions_sample_data(db, user),
    )
