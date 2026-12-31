"""Public ShareCard builders for Decisions (read-only Decision Briefs via ``toolbox_core.shares``)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from app.analytics import GUT_LABELS, MODE_LABELS, evaluate_decision
from app.db import DecisionsDB
from toolbox_core.shares import (
    MAX_DESCRIPTION_LEN,
    ShareCard,
    ShareFact,
    ShareOptions,
    SharePreview,
)

_REV_SHORT: dict[str, str] = {
    "two_way": "Easy to undo",
    "costly": "Costly to undo",
    "one_way": "Hard to undo",
}

_STATUS_SHORT: dict[str, str] = {
    "active": "In Progress",
    "decided": "Decided",
    "archived": "Archived",
}


def _clean_text(raw: Any, limit: int) -> str:
    text = " ".join(str(raw or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _format_decision_subtitle(bundle: Mapping[str, Any], analysis: Mapping[str, Any]) -> str:
    title = str(bundle.get("title") or "").strip()
    core_q = str(bundle.get("core_question") or "").strip()
    if core_q and core_q.casefold() != title.casefold():
        return _clean_text(core_q, 200)

    status = str(bundle.get("status") or "active").strip().lower()
    rev = _REV_SHORT.get(str(bundle.get("reversibility") or "two_way"), "Easy to undo")
    options = bundle.get("options") or []
    chosen_id = str(bundle.get("chosen_option_id") or "")
    chosen_title = next((str(o.get("title") or "") for o in options if o.get("id") == chosen_id), "")
    if status in {"decided", "archived"} and chosen_title:
        return _clean_text(f"{_STATUS_SHORT.get(status, 'Decided')} · Chose: {chosen_title}", 200)
    active_count = int(analysis.get("active_option_count") or 0)
    crit_count = int(analysis.get("criteria_count") or 0)
    bits = [_STATUS_SHORT.get(status, "In Progress"), rev]
    if active_count:
        bits.append(f"{active_count} option{'s' if active_count != 1 else ''}")
    if crit_count:
        bits.append(f"{crit_count} priorit{'ies' if crit_count != 1 else 'y'}")
    return _clean_text(" · ".join(bits), 200)


def _format_brief_description(bundle: Mapping[str, Any], analysis: Mapping[str, Any]) -> str:
    """Assemble a concise, read-only Decision Brief within ``MAX_DESCRIPTION_LEN``."""
    options = list(bundle.get("options") or [])
    rankings = list(analysis.get("rankings") or [])
    rank_by_id = {str(r["option_id"]): r for r in rankings}
    chosen_id = str(bundle.get("chosen_option_id") or "")

    # Order active options by weighted ranking first, then unranked active, then ruled-out
    rank_order = {str(r["option_id"]): idx for idx, r in enumerate(rankings)}
    active_opts = [o for o in options if o.get("status", "active") == "active"]
    active_opts.sort(key=lambda o: (rank_order.get(str(o["id"]), 999), int(o.get("sort_order") or 0)))
    ruled_out = [o for o in options if o.get("status") == "eliminated"]

    sections: list[str] = []

    if active_opts or ruled_out:
        opt_lines = ["Options:"]
        for opt in active_opts[:6]:
            oid = str(opt["id"])
            r = rank_by_id.get(oid)
            parts = [f"• {_clean_text(opt.get('title'), 90)}"]
            if oid == chosen_id:
                parts.append("[Chosen]")
            if r and r.get("weighted_score") is not None:
                parts.append(f"— {float(r['weighted_score']):.1f}/100")
            if r and r.get("dealbreaker_failed"):
                parts.append("(Fails must-have)")
            line = " ".join(parts)
            details: list[str] = []
            pros = [str(p).strip() for p in (opt.get("pros") or []) if str(p).strip()]
            cons = [str(c).strip() for c in (opt.get("cons") or []) if str(c).strip()]
            if pros:
                details.append("Pros: " + "; ".join(_clean_text(p, 55) for p in pros[:2]))
            if cons:
                details.append("Cons: " + "; ".join(_clean_text(c, 55) for c in cons[:2]))
            if not details and opt.get("summary"):
                details.append(_clean_text(opt.get("summary"), 90))
            gut = str(opt.get("gut_reaction") or "").strip()
            gut_note = _clean_text(opt.get("gut_note"), 70)
            if gut or gut_note:
                g_lbl = GUT_LABELS.get(gut, gut)
                details.append(
                    f"Gut: {g_lbl} ({gut_note})" if (g_lbl and gut_note) else (f"Gut: {g_lbl}" if g_lbl else f"Gut: {gut_note}")
                )
            if details:
                line += "\n  " + " | ".join(details)
            opt_lines.append(line)

        if ruled_out:
            ruled_names = ", ".join(_clean_text(o.get("title"), 45) for o in ruled_out[:4])
            opt_lines.append(f"• Ruled out: {ruled_names}")
        sections.append("\n".join(opt_lines))

    # Summary / rationale / framing boundaries
    summary_lines: list[str] = []
    reason = _clean_text(bundle.get("decision_reason"), 240)
    if reason:
        summary_lines.append(f"Why: {reason}")
    good_enough = _clean_text(bundle.get("good_enough_bar"), 140)
    if good_enough:
        summary_lines.append(f"Good enough: {good_enough}")
    out_of_scope = _clean_text(bundle.get("out_of_scope"), 140)
    if out_of_scope:
        summary_lines.append(f"Out of scope: {out_of_scope}")
    if summary_lines:
        sections.append("\n".join(summary_lines))

    # Worries & risks (premortem + open parked worries/unknowns/constraints)
    stress = bundle.get("stress_test") or {}
    premortem = _clean_text(stress.get("premortem"), 160)
    mitigation = _clean_text(stress.get("mitigation"), 120)
    parked = [p for p in (bundle.get("parked") or []) if not p.get("resolved")]
    worry_bits: list[str] = []
    if premortem:
        worry_bits.append(f"Main risk: {premortem}")
    if mitigation:
        worry_bits.append(f"Safeguard: {mitigation}")
    for item in parked[:3]:
        txt = _clean_text(item.get("text"), 90)
        if txt:
            worry_bits.append(f"({item.get('kind', 'worry')}) {txt}")
    if worry_bits:
        sections.append("Worries & Safeguards:\n" + "\n".join(f"• {w}" for w in worry_bits))

    combined = "\n\n".join(sections).strip()
    if len(combined) <= MAX_DESCRIPTION_LEN:
        return combined
    return combined[: MAX_DESCRIPTION_LEN - 1].rstrip() + "…"


def build_decisions_share_handlers(
    db: DecisionsDB,
) -> tuple[
    dict[str, Callable[..., ShareCard | None]],
    dict[str, Callable[..., SharePreview | None]],
]:
    """Return ``(card_builders, preview_builders)`` for read-only ``decision`` briefs."""

    def _load_owned(user: Mapping[str, Any], item_id: str) -> dict[str, Any] | None:
        uid = str(user.get("id") or "").strip()
        if not uid:
            return None
        return db.get_decision_bundle(uid, item_id)

    def _preview_decision(user: Mapping[str, Any], item_id: str) -> SharePreview | None:
        bundle = _load_owned(user, item_id)
        if not bundle:
            return None
        analysis = evaluate_decision(bundle)
        status = str(bundle.get("status") or "active").strip().lower()
        conf = bundle.get("confidence")
        rating_str = f"Confidence {int(conf)}/5" if conf is not None else ""
        return SharePreview(
            item_type="decision",
            item_id=str(bundle["id"]),
            title=str(bundle.get("title") or "Untitled decision"),
            subtitle=_format_decision_subtitle(bundle, analysis),
            badge="Decided Brief" if status in {"decided", "archived"} else "Decision Brief",
            rating=rating_str,
            notes=str(bundle.get("decision_reason") or "").strip(),
        )

    def _build_decision(
        user: Mapping[str, Any],
        item_id: str,
        options: ShareOptions,
    ) -> ShareCard | None:
        bundle = _load_owned(user, item_id)
        if not bundle:
            return None

        analysis = evaluate_decision(bundle)
        title = str(bundle.get("title") or "Untitled decision").strip()
        status = str(bundle.get("status") or "active").strip().lower()
        rev_key = str(bundle.get("reversibility") or "two_way")
        rev_label = _REV_SHORT.get(rev_key, "Easy to undo")
        mode_label = MODE_LABELS.get(str(bundle.get("mode") or "guided"), "Guided Decision")

        opts = list(bundle.get("options") or [])
        criteria = list(bundle.get("criteria") or [])
        rankings = list(analysis.get("rankings") or [])
        rank_by_id = {str(r["option_id"]): r for r in rankings}

        chosen_id = str(bundle.get("chosen_option_id") or "")
        chosen_opt = next((o for o in opts if o.get("id") == chosen_id), None)
        leader_id = str(analysis.get("leader_id") or "")
        leader_rank = rank_by_id.get(leader_id)

        pills: list[str] = [
            _STATUS_SHORT.get(status, "In Progress"),
            rev_label,
            mode_label,
        ]
        if bundle.get("deadline"):
            pills.append(f"Deadline: {_clean_text(bundle['deadline'], 36)}")
        active_cnt = int(analysis.get("active_option_count") or 0)
        if active_cnt:
            pills.append(f"{active_cnt} option{'s' if active_cnt != 1 else ''}")
        if criteria:
            pills.append(f"{len(criteria)} priorit{'ies' if len(criteria) != 1 else 'y'}")

        facts: list[ShareFact] = []
        status_val = _STATUS_SHORT.get(status, "In Progress")
        decided_at = str(bundle.get("decided_at") or "").strip()[:10]
        if status in {"decided", "archived"} and decided_at:
            status_val = f"{status_val} ({decided_at})"
        facts.append(ShareFact("Status", status_val))

        if status in {"decided", "archived"} and chosen_opt is not None:
            cr = rank_by_id.get(str(chosen_opt["id"]))
            score_bit = f" ({float(cr['weighted_score']):.1f}/100)" if cr and cr.get("weighted_score") is not None else ""
            facts.append(ShareFact("Choice", _clean_text(f"{chosen_opt['title']}{score_bit}", 180)))
        elif leader_rank and leader_rank.get("weighted_score") is not None:
            facts.append(
                ShareFact(
                    "Leading Option",
                    _clean_text(f"{leader_rank['title']} ({float(leader_rank['weighted_score']):.1f}/100)", 180),
                )
            )

        if criteria:
            sorted_crits = sorted(criteria, key=lambda c: -int(c.get("weight") or 3))
            crit_text = ", ".join(
                f"{c['name']} ({c['weight']}/5{' · Must-Have' if c.get('is_dealbreaker') else ''})"
                for c in sorted_crits[:6]
            )
            facts.append(ShareFact("Priorities", _clean_text(crit_text, 180)))

        kd = analysis.get("key_driver")
        if isinstance(kd, Mapping) and kd.get("criterion_name"):
            facts.append(
                ShareFact(
                    "Key Driver",
                    _clean_text(
                        f"{kd['criterion_name']} (+{float(kd['swing_points']):.1f} pts for {kd['favors_title']})",
                        180,
                    ),
                )
            )

        if status in {"decided", "archived"} and bundle.get("first_step"):
            facts.append(ShareFact("First Step", _clean_text(bundle["first_step"], 180)))
        if bundle.get("pivot_trigger"):
            facts.append(ShareFact("Reconsider If", _clean_text(bundle["pivot_trigger"], 180)))
        if bundle.get("revisit_date"):
            facts.append(ShareFact("Revisit Date", str(bundle["revisit_date"])[:10]))

        conf = bundle.get("confidence")
        rating = f"Confidence {int(conf)}/5" if (options.include_rating and conf is not None) else ""

        return ShareCard(
            kind="item",
            badge="Decided Brief" if status in {"decided", "archived"} else "Decision Brief",
            title=title,
            subtitle=_format_decision_subtitle(bundle, analysis),
            rating=rating,
            meta_pills=tuple(pills),
            facts=tuple(facts),
            description=_format_brief_description(bundle, analysis),
            personal_note=options.personal_note,
            shared_by=options.shared_by if options.include_byline else "",
            actions=(),
            title_slug=title,
        )

    return {"decision": _build_decision}, {"decision": _preview_decision}


__all__ = ["build_decisions_share_handlers"]
