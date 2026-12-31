from __future__ import annotations

from typing import Any

REVERSIBILITY_LABELS: dict[str, str] = {
    "two_way": "Two-Way Door (Reversible)",
    "costly": "Costly to Reverse",
    "one_way": "One-Way Door (Hard to Reverse)",
}

GUT_LABELS: dict[str, str] = {
    "relief": "Relief",
    "neutral": "Neutral",
    "dread": "Dread",
}

OUTCOME_LABELS: dict[str, str] = {
    "glad": "Glad I chose this",
    "mixed": "Mixed",
    "regret": "Would choose differently",
}

WORRY_LABELS: dict[str, str] = {
    "no": "Main worry did not happen",
    "partly": "Partly happened, manageable",
    "yes": "Worry happened",
}


MODE_LABELS = {"guided": "Guided Decision", "deep": "Deep Decision", "quick": "Quick Choice"}


def evaluate_decision(bundle: dict[str, Any]) -> dict[str, Any]:
    """Compute weighted scores, dealbreaker flags, sensitivity driver, and gentle next hints."""
    options = bundle.get("options") or []
    criteria = bundle.get("criteria") or []
    scores = bundle.get("scores") or []
    parked = bundle.get("parked") or []

    active_options = [o for o in options if o.get("status", "active") == "active"]
    eliminated_options = [o for o in options if o.get("status") == "eliminated"]

    score_map: dict[tuple[str, str], dict[str, Any]] = {
        (s["option_id"], s["criterion_id"]): s for s in scores
    }

    total_criteria = len(criteria)
    total_pairs = len(active_options) * total_criteria
    scored_pairs = 0

    rankings: list[dict[str, Any]] = []
    for opt in active_options:
        oid = opt["id"]
        weighted_sum = 0.0
        weight_total = 0.0
        scored_count = 0
        failed_criteria: list[dict[str, Any]] = []
        per_criterion: dict[str, dict[str, Any]] = {}

        for crit in criteria:
            cid = crit["id"]
            w = max(1, min(5, int(crit.get("weight") or 3)))
            entry = score_map.get((oid, cid))
            if entry is not None:
                scored_pairs += 1
                scored_count += 1
                raw_score = max(1, min(5, int(entry.get("score") or 3)))
                # Normalize 1..5 onto 0..100 so 1->0, 3->50, 5->100
                norm = (raw_score - 1) * 25.0
                weighted_sum += norm * w
                weight_total += w
                is_failed = bool(entry.get("dealbreaker_failed"))
                if is_failed:
                    failed_criteria.append({"criterion_id": cid, "name": crit["name"]})
                per_criterion[cid] = {
                    "score": raw_score,
                    "normalized": norm,
                    "weight": w,
                    "dealbreaker_failed": is_failed,
                    "note": entry.get("note", ""),
                }

        weighted_score = round(weighted_sum / weight_total, 1) if weight_total > 0 else None
        rankings.append(
            {
                "option_id": oid,
                "title": opt["title"],
                "summary": opt.get("summary", ""),
                "weighted_score": weighted_score,
                "scored_count": scored_count,
                "total_criteria": total_criteria,
                "dealbreaker_failed": bool(failed_criteria),
                "failed_criteria": failed_criteria,
                "gut_reaction": opt.get("gut_reaction", ""),
                "per_criterion": per_criterion,
            }
        )

    gut_rank = {"relief": 2, "neutral": 1, "": 0, "dread": -1}
    rankings.sort(
        key=lambda r: (
            1 if r["dealbreaker_failed"] else 0,
            -(r["weighted_score"] if r["weighted_score"] is not None else -1.0),
            -gut_rank.get(r["gut_reaction"], 0),
        )
    )

    eligible = [r for r in rankings if not r["dealbreaker_failed"] and r["weighted_score"] is not None]
    leader = eligible[0] if eligible else (rankings[0] if rankings and rankings[0]["weighted_score"] is not None else None)
    runner_up = eligible[1] if len(eligible) >= 2 else None

    gap_points: float | None = None
    closeness = "none"
    key_driver: dict[str, Any] | None = None

    if len(active_options) == 0:
        closeness = "none"
    elif len(active_options) == 1:
        closeness = "single"
    elif leader is None:
        closeness = "unscored"
    elif runner_up is None:
        closeness = "clear_lead" if eligible else "unscored"
    else:
        assert leader["weighted_score"] is not None and runner_up["weighted_score"] is not None
        gap = round(float(leader["weighted_score"]) - float(runner_up["weighted_score"]), 1)
        gap_points = gap
        if gap >= 12.0:
            closeness = "clear_lead"
        elif gap >= 5.0:
            closeness = "moderate_lead"
        else:
            closeness = "close_call"

        # Find which criterion drove the largest weighted swing between leader and runner_up
        total_shared_w = 0.0
        diffs: list[tuple[float, dict[str, Any], float]] = []
        for crit in criteria:
            cid = crit["id"]
            l_c = leader["per_criterion"].get(cid)
            r_c = runner_up["per_criterion"].get(cid)
            if l_c and r_c:
                w = float(l_c["weight"])
                total_shared_w += w
                diffs.append((abs((l_c["normalized"] - r_c["normalized"]) * w), crit, (l_c["normalized"] - r_c["normalized"]) * w))
        if diffs and total_shared_w > 0:
            diffs.sort(key=lambda item: item[0], reverse=True)
            top_abs, top_crit, signed_delta = diffs[0]
            if top_abs > 0:
                swing_pts = round(top_abs / total_shared_w, 1)
                favors = leader if signed_delta >= 0 else runner_up
                key_driver = {
                    "criterion_id": top_crit["id"],
                    "criterion_name": top_crit["name"],
                    "swing_points": swing_pts,
                    "favors_option_id": favors["option_id"],
                    "favors_title": favors["title"],
                }

    unscored_pairs = max(0, total_pairs - scored_pairs)
    coverage_pct = round((scored_pairs / total_pairs) * 100) if total_pairs > 0 else 0
    open_worries = [p for p in parked if not p.get("resolved")]

    hints: list[str] = []
    if len(active_options) < 2:
        hints.append("Add at least 2 concrete options (including 'Stay as-is' if relevant).")
    elif total_criteria == 0:
        hints.append("Pick 2–4 factors that actually matter so you are not weighing everything at once.")
    elif unscored_pairs > 0:
        hints.append(f"{unscored_pairs} rating{'s' if unscored_pairs != 1 else ''} left — take them one factor at a time.")
    elif closeness == "close_call" and leader and runner_up:
        hints.append(
            f"Close call ({gap_points} pts between {leader['title']} and {runner_up['title']}). "
            "Try the Gut-Check Flip or pick the more reversible option."
        )
    elif closeness == "clear_lead" and leader:
        if key_driver:
            hints.append(
                f"{leader['title']} leads clearly (+{gap_points} pts), driven mostly by {key_driver['criterion_name']}."
            )
        else:
            hints.append(f"{leader['title']} leads clearly — ready to sanity-check and commit.")
    elif closeness == "moderate_lead" and leader and key_driver:
        hints.append(
            f"{leader['title']} is ahead (+{gap_points} pts), mainly on {key_driver['criterion_name']}."
        )

    if any(r["dealbreaker_failed"] for r in rankings):
        failed_names = ", ".join(r["title"] for r in rankings if r["dealbreaker_failed"])
        hints.append(f"Dealbreaker triggered on: {failed_names}.")

    return {
        "rankings": rankings,
        "active_option_count": len(active_options),
        "eliminated_option_count": len(eliminated_options),
        "criteria_count": total_criteria,
        "coverage_pct": coverage_pct,
        "unscored_pairs": unscored_pairs,
        "leader_id": leader["option_id"] if leader else "",
        "leader_title": leader["title"] if leader else "",
        "runner_up_id": runner_up["option_id"] if runner_up else "",
        "runner_up_title": runner_up["title"] if runner_up else "",
        "gap_points": gap_points,
        "closeness": closeness,
        "key_driver": key_driver,
        "open_worries_count": len(open_worries),
        "readiness_hints": hints,
    }


def compute_pairwise_weights(
    criterion_ids: list[str],
    comparisons: list[dict[str, str]],
) -> dict[str, int]:
    """Convert pairwise head-to-head comparisons into clean 1..5 integer weights."""
    clean_ids = [cid for cid in criterion_ids if cid]
    if not clean_ids:
        return {}
    if len(clean_ids) == 1:
        return {clean_ids[0]: 3}

    scores: dict[str, float] = {cid: 0.0 for cid in clean_ids}
    seen_pairs: set[tuple[str, str]] = set()
    for comp in comparisons:
        a = str(comp.get("a") or "").strip()
        b = str(comp.get("b") or "").strip()
        winner = str(comp.get("winner") or "tie").strip()
        if a not in scores or b not in scores or a == b:
            continue
        pair_key = (min(a, b), max(a, b))
        if pair_key in seen_pairs:
            continue
        seen_pairs.add(pair_key)
        if winner == a:
            scores[a] += 1.0
        elif winner == b:
            scores[b] += 1.0
        else:
            scores[a] += 0.5
            scores[b] += 0.5

    vals = list(scores.values())
    lo, hi = min(vals), max(vals)
    if hi - lo < 1e-9:
        return {cid: 3 for cid in clean_ids}

    weights: dict[str, int] = {}
    for cid, val in scores.items():
        scaled = 1.0 + 4.0 * ((val - lo) / (hi - lo))
        weights[cid] = max(1, min(5, round(scaled)))
    return weights


def build_calibration_summary(
    decisions: list[dict[str, Any]],
    outcomes: list[dict[str, Any]],
    today_str: str,
) -> dict[str, Any]:
    """Summarize past choices, revisit queue, and worry-vs-reality calibration."""
    active = [d for d in decisions if d.get("status") == "active"]
    decided = [d for d in decisions if d.get("status") == "decided"]
    archived = [d for d in decisions if d.get("status") == "archived"]

    reviewed_dec_ids = {o["decision_id"] for o in outcomes}
    revisit_due = [
        d
        for d in decided
        if d.get("revisit_date")
        and str(d["revisit_date"])[:10] <= today_str
        and d["id"] not in reviewed_dec_ids
    ]
    revisit_upcoming = [
        d
        for d in decided
        if d.get("revisit_date")
        and str(d["revisit_date"])[:10] > today_str
        and d["id"] not in reviewed_dec_ids
    ]
    revisit_due.sort(key=lambda d: str(d.get("revisit_date") or ""))
    revisit_upcoming.sort(key=lambda d: str(d.get("revisit_date") or ""))

    # Use latest outcome per decision for clean percentages
    latest_by_dec: dict[str, dict[str, Any]] = {}
    for o in outcomes:
        if o["decision_id"] not in latest_by_dec:
            latest_by_dec[o["decision_id"]] = o
    unique_outcomes = list(latest_by_dec.values())
    reviewed_count = len(unique_outcomes)

    glad_count = sum(1 for o in unique_outcomes if o.get("outcome_rating") == "glad")
    ok_or_glad = sum(1 for o in unique_outcomes if o.get("outcome_rating") in {"glad", "mixed"})
    worry_no = sum(1 for o in unique_outcomes if o.get("worry_happened") == "no")
    worry_no_or_partly = sum(1 for o in unique_outcomes if o.get("worry_happened") in {"no", "partly"})

    glad_rate_pct = round((glad_count / reviewed_count) * 100) if reviewed_count else None
    worry_false_alarm_pct = round((worry_no / reviewed_count) * 100) if reviewed_count else None

    confidences = [
        int(d["confidence"])
        for d in decisions
        if d.get("status") in {"decided", "archived"} and d.get("confidence") is not None
    ]
    avg_confidence = round(sum(confidences) / len(confidences), 1) if confidences else None

    dec_by_id = {d["id"]: d for d in decisions}
    bucket_defs: tuple[tuple[str, str, tuple[int, ...]], ...] = (
        ("high", "High (4–5)", (4, 5)),
        ("mid", "Medium (3)", (3,)),
        ("low", "Low (1–2)", (1, 2)),
    )
    confidence_buckets: list[dict[str, Any]] = []
    for b_key, b_label, b_vals in bucket_defs:
        matched: list[dict[str, Any]] = []
        for o in unique_outcomes:
            parent = dec_by_id.get(o["decision_id"])
            if parent is None or parent.get("confidence") is None:
                continue
            try:
                conf_val = int(parent["confidence"])
            except (TypeError, ValueError):
                continue
            if conf_val in b_vals:
                matched.append(o)
        b_reviewed = len(matched)
        b_glad = sum(1 for o in matched if o.get("outcome_rating") == "glad")
        b_mixed = sum(1 for o in matched if o.get("outcome_rating") == "mixed")
        b_regret = sum(1 for o in matched if o.get("outcome_rating") == "regret")
        b_worry_no = sum(1 for o in matched if o.get("worry_happened") == "no")
        confidence_buckets.append(
            {
                "key": b_key,
                "label": b_label,
                "min_confidence": min(b_vals),
                "max_confidence": max(b_vals),
                "reviewed": b_reviewed,
                "glad": b_glad,
                "mixed": b_mixed,
                "regret": b_regret,
                "glad_rate_pct": round((b_glad / b_reviewed) * 100) if b_reviewed else None,
                "worry_false_alarm_pct": round((b_worry_no / b_reviewed) * 100) if b_reviewed else None,
            }
        )

    if reviewed_count == 0:
        insight_line = (
            "Calibration metrics appear after your first decision check-in."
        )
    elif worry_no >= reviewed_count * 0.5:
        insight_line = (
            f"In {worry_no} of {reviewed_count} reviewed decisions, your top worry did not happen — "
            f"and {ok_or_glad} of {reviewed_count} turned out well or manageable."
        )
    else:
        insight_line = (
            f"Across {reviewed_count} reviewed decisions, {glad_count} felt clearly right "
            f"and {worry_no_or_partly} had manageable or zero predicted downside."
        )

    return {
        "today": today_str,
        "counts": {
            "total": len(decisions),
            "active": len(active),
            "decided": len(decided),
            "archived": len(archived),
            "quick": sum(1 for d in decisions if d.get("mode") == "quick"),
            "deep": sum(1 for d in decisions if d.get("mode") == "deep"),
            "guided": sum(1 for d in decisions if d.get("mode") == "guided"),
            "revisit_due": len(revisit_due),
            "reviewed": reviewed_count,
        },
        "metrics": {
            "glad_rate_pct": glad_rate_pct,
            "worry_false_alarm_pct": worry_false_alarm_pct,
            "avg_confidence": avg_confidence,
        },
        "confidence_buckets": confidence_buckets,
        "insight_line": insight_line,
        "revisit_due": revisit_due,
        "revisit_upcoming": revisit_upcoming[:10],
        "recent_outcomes": outcomes[:25],
    }


def render_decision_markdown(bundle: dict[str, Any], analysis: dict[str, Any]) -> str:
    """Render a calm, portable Markdown brief for printing or saving."""
    lines = [
        f"# {bundle['title']}",
        "",
        f"- **Mode:** {MODE_LABELS.get(str(bundle.get('mode') or ''), 'Quick Choice')}",
        f"- **Status:** {str(bundle.get('status') or 'active').title()}",
        f"- **Reversibility:** {REVERSIBILITY_LABELS.get(bundle.get('reversibility', 'two_way'), 'Two-Way Door')}",
    ]
    if bundle.get("deadline"):
        lines.append(f"- **Deadline:** {bundle['deadline']}")
    if bundle.get("core_question") and bundle["core_question"] != bundle["title"]:
        lines.append(f"- **Core Question:** {bundle['core_question']}")
    if bundle.get("good_enough_bar"):
        lines.append(f"- **Good-Enough Bar:** {bundle['good_enough_bar']}")
    lines.append("")

    if bundle.get("brain_dump"):
        lines.extend(["## Brain Dump", "", bundle["brain_dump"], ""])

    options = bundle.get("options") or []
    if options:
        lines.extend(["## Options", ""])
        rank_by_id = {r["option_id"]: r for r in analysis.get("rankings") or []}
        for opt in options:
            r = rank_by_id.get(opt["id"])
            score_tag = f" — **{r['weighted_score']} / 100**" if r and r.get("weighted_score") is not None else ""
            elim_tag = " *(Eliminated)*" if opt.get("status") == "eliminated" else ""
            chosen_tag = " **[Chosen]**" if opt["id"] == bundle.get("chosen_option_id") else ""
            lines.append(f"### {opt['title']}{chosen_tag}{elim_tag}{score_tag}")
            if opt.get("summary"):
                lines.append(opt["summary"])
            if opt.get("pros"):
                lines.append("- **Upsides:** " + "; ".join(opt["pros"]))
            if opt.get("cons"):
                lines.append("- **Downsides:** " + "; ".join(opt["cons"]))
            if opt.get("gut_reaction") or opt.get("gut_note"):
                gut_lbl = GUT_LABELS.get(opt.get("gut_reaction", ""), opt.get("gut_reaction", ""))
                gut_note = str(opt.get("gut_note") or "").strip()
                if gut_lbl and gut_note:
                    lines.append(f"- **Gut check:** {gut_lbl} — {gut_note}")
                elif gut_lbl:
                    lines.append(f"- **Gut check:** {gut_lbl}")
                elif gut_note:
                    lines.append(f"- **Gut note:** {gut_note}")
            lines.append("")

    criteria = bundle.get("criteria") or []
    if criteria:
        lines.extend(["## Criteria", ""])
        for c in criteria:
            db_tag = " *(Dealbreaker)*" if c.get("is_dealbreaker") else ""
            desc = f" — {c['description']}" if c.get("description") else ""
            lines.append(f"- **{c['name']}** (weight {c['weight']}/5){db_tag}{desc}")
        lines.append("")

    stress = bundle.get("stress_test") or {}
    if any(stress.get(k) for k in ("premortem", "mitigation", "ten_days", "ten_months", "ten_years", "info_check")):
        lines.extend(["## Stress-Test", ""])
        if stress.get("premortem"):
            lines.append(f"- **Premortem (how it could go wrong):** {stress['premortem']}")
        if stress.get("mitigation"):
            lines.append(f"- **Mitigation:** {stress['mitigation']}")
        if stress.get("ten_days") or stress.get("ten_months") or stress.get("ten_years"):
            lines.append(
                f"- **10 / 10 / 10:** 10 days: {stress.get('ten_days') or '—'} | "
                f"10 months: {stress.get('ten_months') or '—'} | 10 years: {stress.get('ten_years') or '—'}"
            )
        if stress.get("info_check"):
            done_tag = " [done]" if stress.get("info_check_done") else ""
            lines.append(f"- **15-min info check{done_tag}:** {stress['info_check']}")
        lines.append("")

    parked = bundle.get("parked") or []
    if parked:
        lines.extend(["## Worries Jar / Parked Thoughts", ""])
        for p in parked:
            mark = "x" if p.get("resolved") else " "
            lines.append(f"- [{mark}] ({p['kind']}) {p['text']}")
        lines.append("")

    if bundle.get("status") in {"decided", "archived"} or bundle.get("decision_reason"):
        chosen_title = next(
            (o["title"] for o in options if o["id"] == bundle.get("chosen_option_id")),
            "Not selected",
        )
        lines.extend(
            [
                "## Commitment",
                "",
                f"- **Choice:** {chosen_title}",
                f"- **Why:** {bundle.get('decision_reason') or '—'}",
                f"- **First tiny step:** {bundle.get('first_step') or '—'}",
            ]
        )
        if bundle.get("pivot_trigger"):
            lines.append(f"- **Reconsider if:** {bundle['pivot_trigger']}")
        if bundle.get("confidence"):
            lines.append(f"- **Confidence:** {bundle['confidence']} / 5")
        if bundle.get("revisit_date"):
            lines.append(f"- **Revisit date:** {bundle['revisit_date']}")
        lines.append("")

    return "\n".join(lines).strip() + "\n"
