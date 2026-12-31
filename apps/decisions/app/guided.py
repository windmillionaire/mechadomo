"""Guided mode: deterministic tension-finding plus neutral-observer AI phrasing.

The guided flow walks a decision through six steps (Frame → Options → Priorities →
Rank → Check → Decide). At each step the guide writes a short observation and,
where useful, forces a concrete choice. Choice *selection* (which priority pairs or
option head-to-heads are worth asking about) is deterministic so it stays cheap,
testable, and focused on real conflicts; the model only phrases things and surfaces
ideas the user may not have considered. Every call has a plain fallback so the flow
works without an API key.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from app.analytics import evaluate_decision
from app.config import Settings
from app.priorities_gen import (
    DRAFT_MODEL,
    DRAFT_THINKING_LEVEL,
    _call_gemini_json,
    _fallback_options,
    _fallback_priorities,
    _normalize_options,
    _normalize_priorities,
)

logger = logging.getLogger("decisions.guided")

GUIDED_STEPS: tuple[str, ...] = ("frame", "options", "priorities", "rank", "check", "decide")
MAX_RANK_QUESTIONS = 5
MAX_CHECK_QUESTIONS = 3

GUIDE_VOICE = """You are a neutral decision guide: an observant, even-handed helper, not a friend, coach, cheerleader, therapist, or parent.
Voice rules:
- Plain, matter-of-fact, curious. Short sentences. No praise, reassurance, exclamation marks, emoji, or pep talk ("Great question", "You've got this", "Don't worry").
- Never tell the user what to choose and never moralize. Point things out and ask.
- Good phrasings: "Have you considered...?", "Which of these matters more to you right now?", "X and Y pull in opposite directions here.", "One thing not on the list yet: ..."
- Your two jobs: (a) make tradeoffs concrete and clarify the user's thinking; (b) surface possibilities, options, or factors that may not have occurred to them.
- Refer to options and priorities by their exact names. Plain English only; never mention JSON, IDs, scores as numbers, or internal mechanics."""


# ── Shared helpers ──────────────────────────────────────────────────────────


def clarification_lines(bundle: dict[str, Any]) -> list[str]:
    guided = bundle.get("guided") or {}
    answers = guided.get("frame_answers") or {}
    out: list[str] = []
    if isinstance(answers, dict):
        for q, a in answers.items():
            q_txt, a_txt = str(q or "").strip(), str(a or "").strip()
            if q_txt and a_txt:
                out.append(f"- {q_txt} → {a_txt}")
    return out[:8]


def ai_context_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    """Copy of the bundle with guided clarifications folded into brain_dump for the draft generators."""
    lines = clarification_lines(bundle)
    if not lines:
        return bundle
    out = dict(bundle)
    base = str(bundle.get("brain_dump") or "").strip()
    out["brain_dump"] = (base + "\n\n" if base else "") + "Clarifications the user gave:\n" + "\n".join(lines)
    return out


def _decision_context(bundle: dict[str, Any], *, include_board: bool = True) -> list[str]:
    lines = [f"Decision: {bundle.get('title') or ''}"]
    if bundle.get("core_question") and bundle["core_question"] != bundle.get("title"):
        lines.append(f"Question: {bundle['core_question']}")
    rev = {"two_way": "easy to undo", "costly": "costly to undo", "one_way": "hard to undo"}.get(
        str(bundle.get("reversibility") or ""), ""
    )
    if rev:
        lines.append(f"Reversibility: {rev}")
    if bundle.get("deadline"):
        lines.append(f"Deadline: {bundle['deadline']}")
    if bundle.get("good_enough_bar"):
        lines.append(f"Good-enough bar: {bundle['good_enough_bar']}")
    if bundle.get("out_of_scope"):
        lines.append(f"Out of scope: {bundle['out_of_scope']}")
    if bundle.get("brain_dump"):
        lines.append(f"User notes:\n{str(bundle['brain_dump'])[:2000]}")
    clar = clarification_lines(bundle)
    if clar:
        lines.append("Clarifications the user gave:")
        lines.extend(clar)
    if include_board:
        opts = [o for o in (bundle.get("options") or []) if o.get("status", "active") == "active"]
        if opts:
            lines.append("Options on the board:")
            for o in opts[:10]:
                entry = f"- {o['title']}" + (f" ({o['summary']})" if o.get("summary") else "")
                if o.get("pros"):
                    entry += f" | User upsides: {'; '.join(o['pros'])}"
                if o.get("cons"):
                    entry += f" | User downsides/worries: {'; '.join(o['cons'])}"
                if o.get("gut_note"):
                    entry += f" | Gut note: {o['gut_note']}"
                lines.append(entry)
        crits = bundle.get("criteria") or []
        if crits:
            lines.append("Priorities on the board:")
            for c in crits[:10]:
                lines.append(f"- {c['name']}" + (f": {c['description']}" if c.get("description") else ""))
        parked = [p for p in (bundle.get("parked") or []) if not p.get("resolved")]
        if parked:
            lines.append("Open worries, unknowns, and constraints the user parked:")
            for p in parked[:8]:
                kind = str(p.get("kind") or "worry").capitalize()
                lines.append(f"- [{kind}] {p['text']}")
    return lines


def _score_map(bundle: dict[str, Any]) -> dict[tuple[str, str], int]:
    return {
        (str(s["option_id"]), str(s["criterion_id"])): int(s.get("score") or 3)
        for s in (bundle.get("scores") or [])
    }


def step_fingerprint(bundle: dict[str, Any], step: str) -> str:
    """Hash of the board content a step's guidance depends on (used to cache notes)."""
    guided = bundle.get("guided") or {}
    parts: dict[str, Any] = {
        "step": step,
        "title": bundle.get("title"),
        "q": bundle.get("core_question"),
        "dump": bundle.get("brain_dump"),
        "rev": bundle.get("reversibility"),
        "deadline": bundle.get("deadline"),
        "good_enough_bar": bundle.get("good_enough_bar"),
        "out_of_scope": bundle.get("out_of_scope"),
    }
    if step != "frame":
        parts["frame"] = guided.get("frame_answers") or {}
        parts["parked"] = sorted(
            (p["id"], p.get("kind") or "worry", p.get("text") or "")
            for p in (bundle.get("parked") or [])
            if not p.get("resolved")
        )
        parts["opts"] = sorted(
            (
                o["id"],
                o["title"],
                o.get("summary") or "",
                tuple(o.get("pros") or ()),
                tuple(o.get("cons") or ()),
                o.get("status"),
            )
            for o in (bundle.get("options") or [])
        )
    if step not in ("frame", "options"):
        parts["crits"] = sorted(
            (c["id"], c["name"], c.get("description") or "", bool(c.get("is_dealbreaker")))
            for c in (bundle.get("criteria") or [])
        )
    if step in ("rank", "check", "decide"):
        parts["scores"] = sorted(
            (str(s["option_id"]), str(s["criterion_id"]), int(s.get("score") or 3), bool(s.get("dealbreaker_failed")))
            for s in (bundle.get("scores") or [])
        )
    if step in ("check", "decide"):
        parts["weights"] = sorted((c["id"], c.get("weight")) for c in (bundle.get("criteria") or []))
    if step == "check":
        parts["answered"] = sorted(guided.get("check_answered") or [])
    if step == "decide":
        parts["gut"] = sorted(
            (o["id"], o.get("gut_reaction") or "", o.get("gut_note") or "")
            for o in (bundle.get("options") or [])
        )
    raw = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# ── Deterministic selection ─────────────────────────────────────────────────


def find_priority_tensions(
    bundle: dict[str, Any], *, limit: int = MAX_RANK_QUESTIONS
) -> list[dict[str, Any]]:
    """Priority pairs whose option ratings pull in opposite directions.

    For each pair of priorities (A, B) we look at every pair of options (X, Y). If X beats Y
    on A but loses on B, choosing between X and Y forces a trade between A and B; the
    strength of that conflict is the product of the two gaps. Pairs with no such conflict
    are skipped — ranking them would not change the result much.
    """
    criteria = bundle.get("criteria") or []
    opts = [o for o in (bundle.get("options") or []) if o.get("status", "active") == "active"]
    scores = _score_map(bundle)
    found: list[dict[str, Any]] = []
    for i, ca in enumerate(criteria):
        for cb in criteria[i + 1 :]:
            strength = 0.0
            best: tuple[float, dict[str, Any] | None, dict[str, Any] | None] = (0.0, None, None)
            for xi, ox in enumerate(opts):
                for oy in opts[xi + 1 :]:
                    keys = [
                        (ox["id"], ca["id"]),
                        (oy["id"], ca["id"]),
                        (ox["id"], cb["id"]),
                        (oy["id"], cb["id"]),
                    ]
                    if any(k not in scores for k in keys):
                        continue
                    da = scores[(ox["id"], ca["id"])] - scores[(oy["id"], ca["id"])]
                    db_ = scores[(ox["id"], cb["id"])] - scores[(oy["id"], cb["id"])]
                    if da * db_ < 0:
                        mag = float(abs(da * db_))
                        strength += mag
                        if mag > best[0]:
                            # favors_a = option stronger on A; favors_b = option stronger on B
                            best = (mag, ox, oy) if da > 0 else (mag, oy, ox)
            if strength > 0 and best[1] is not None and best[2] is not None:
                found.append(
                    {
                        "a_id": ca["id"],
                        "b_id": cb["id"],
                        "a_name": ca["name"],
                        "b_name": cb["name"],
                        "strength": strength,
                        "favors_a_title": best[1]["title"],
                        "favors_b_title": best[2]["title"],
                    }
                )
    found.sort(key=lambda t: -t["strength"])
    # Coverage-first selection: guarantee every priority that has at least one conflict
    # appears in the Rank questions (e.g., a newly user-added priority is never silently dropped).
    if not found:
        return []
    conflicting_ids = {t["a_id"] for t in found} | {t["b_id"] for t in found}
    min_needed = (len(conflicting_ids) + 1) // 2
    cap = max(int(limit), min_needed)

    selected: list[dict[str, Any]] = []
    used_idx: set[int] = set()
    covered: set[str] = set()

    # Pass 1: strongest pair covering TWO uncovered priorities at once
    for idx, t in enumerate(found):
        if len(selected) >= cap:
            break
        if t["a_id"] not in covered and t["b_id"] not in covered:
            selected.append(t)
            used_idx.add(idx)
            covered.add(t["a_id"])
            covered.add(t["b_id"])

    # Pass 2: strongest pair covering any still-uncovered priority
    for idx, t in enumerate(found):
        if len(selected) >= cap or len(covered) >= len(conflicting_ids):
            break
        if idx in used_idx:
            continue
        if t["a_id"] not in covered or t["b_id"] not in covered:
            selected.append(t)
            used_idx.add(idx)
            covered.add(t["a_id"])
            covered.add(t["b_id"])

    # Pass 3: fill remaining slots with highest-strength conflicts
    for idx, t in enumerate(found):
        if len(selected) >= cap:
            break
        if idx in used_idx:
            continue
        selected.append(t)
        used_idx.add(idx)

    selected.sort(key=lambda t: -t["strength"])
    return selected


def detect_intransitive_cycles(
    criterion_ids: list[str],
    answers: list[dict[str, str]],
) -> list[list[str]]:
    """Return strongly connected preference cycles (size >= 2) where A > ... > B > ... > A."""
    ids = [cid for cid in criterion_ids if cid]
    idset = set(ids)
    beats: dict[str, set[str]] = {cid: set() for cid in ids}
    for ans in answers:
        a, b = str(ans.get("a") or ""), str(ans.get("b") or "")
        winner = str(ans.get("winner") or "tie")
        if a not in idset or b not in idset or a == b:
            continue
        if winner == a:
            beats[a].add(b)
        elif winner == b:
            beats[b].add(a)

    def reaches(src: str, dst: str) -> bool:
        seen, stack = {src}, [src]
        while stack:
            cur = stack.pop()
            for nxt in beats.get(cur, ()):
                if nxt == dst:
                    return True
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return False

    visited: set[str] = set()
    cycles: list[list[str]] = []
    for cid in ids:
        if cid in visited:
            continue
        comp = [other for other in ids if other == cid or (reaches(cid, other) and reaches(other, cid))]
        for member in comp:
            visited.add(member)
        if len(comp) >= 2:
            cycles.append(comp)
    return cycles


def infer_full_comparisons(
    criterion_ids: list[str],
    answers: list[dict[str, str]],
    base_weights: dict[str, int],
) -> list[dict[str, Any]]:
    """Fill in every priority pair: user answers first, then transitivity, then starting weights.

    Detects intransitive preference cycles (``reaches(a, b) and reaches(b, a)``) and flags
    cyclic pairs with ``intransitive_cycle=True`` and ``intransitive_cycles`` so callers can
    surface a warning instead of silently ignoring cycles.
    """
    ids = [cid for cid in criterion_ids if cid]
    idset = set(ids)
    asked: dict[tuple[str, str], str] = {}
    beats: dict[str, set[str]] = {cid: set() for cid in ids}
    for ans in answers:
        a, b = str(ans.get("a") or ""), str(ans.get("b") or "")
        winner = str(ans.get("winner") or "tie")
        if a not in idset or b not in idset or a == b:
            continue
        asked[(min(a, b), max(a, b))] = winner
        if winner == a:
            beats[a].add(b)
        elif winner == b:
            beats[b].add(a)

    def reaches(src: str, dst: str) -> bool:
        seen, stack = {src}, [src]
        while stack:
            cur = stack.pop()
            for nxt in beats.get(cur, ()):
                if nxt == dst:
                    return True
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return False

    cycles = detect_intransitive_cycles(ids, answers)
    out: list[dict[str, Any]] = []
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            key = (min(a, b), max(a, b))
            ab, ba = reaches(a, b), reaches(b, a)
            in_cycle = ab and ba
            if key in asked:
                winner = asked[key]
            elif ab and not ba:
                winner = a
            elif ba and not ab:
                winner = b
            else:
                wa, wb = int(base_weights.get(a, 3)), int(base_weights.get(b, 3))
                winner = a if wa > wb else b if wb > wa else "tie"
            entry: dict[str, Any] = {"a": a, "b": b, "winner": winner}
            if in_cycle:
                entry["intransitive_cycle"] = True
                entry["intransitive_cycles"] = [c for c in cycles if a in c and b in c]
            out.append(entry)
    return out


def check_key(option_a: str, option_b: str, criterion_id: str) -> str:
    lo, hi = sorted([option_a, option_b])
    return f"{lo}|{hi}|{criterion_id}"


def find_decisive_calls(bundle: dict[str, Any], *, limit: int = MAX_CHECK_QUESTIONS) -> list[dict[str, Any]]:
    """The few ratings that most decide the gap between the top two options."""
    analysis = evaluate_decision(bundle)
    rankings = [r for r in (analysis.get("rankings") or []) if r.get("weighted_score") is not None]
    viable = [r for r in rankings if not r.get("dealbreaker_failed")] or rankings
    if len(viable) < 2:
        return []
    top_a, top_b = viable[0], viable[1]
    scores = _score_map(bundle)
    notes = {
        (str(s["option_id"]), str(s["criterion_id"])): str(s.get("note") or "")
        for s in (bundle.get("scores") or [])
    }
    answered = set((bundle.get("guided") or {}).get("check_answered") or [])
    calls: list[dict[str, Any]] = []
    for c in bundle.get("criteria") or []:
        ka, kb = (top_a["option_id"], c["id"]), (top_b["option_id"], c["id"])
        if ka not in scores or kb not in scores:
            continue
        if check_key(top_a["option_id"], top_b["option_id"], c["id"]) in answered:
            continue
        sa, sb = scores[ka], scores[kb]
        w = max(1, min(5, int(c.get("weight") or 3)))
        impact = w * abs(sa - sb)
        # Equal ratings on a heavy priority are worth a sanity check too (often an unexamined assumption).
        if sa == sb:
            impact = w * 0.6 if w >= 4 else 0
        if impact <= 0:
            continue
        calls.append(
            {
                "option_a": top_a["option_id"],
                "option_b": top_b["option_id"],
                "option_a_title": top_a["title"],
                "option_b_title": top_b["title"],
                "criterion_id": c["id"],
                "criterion_name": c["name"],
                "assumed": "a" if sa > sb else "b" if sb > sa else "same",
                "note_a": notes.get(ka, ""),
                "note_b": notes.get(kb, ""),
                "impact": impact,
            }
        )
    calls.sort(key=lambda x: -x["impact"])
    return calls[:limit]


def apply_check_answer(score_a: int, score_b: int, answer: str) -> tuple[int, int]:
    """Adjust two 1-5 ratings so they agree with the user's head-to-head call."""
    sa, sb = max(1, min(5, int(score_a))), max(1, min(5, int(score_b)))
    if answer == "same":
        mid = round((sa + sb) / 2)
        return mid, mid
    if answer == "a" and sa <= sb:
        if sa < sb:
            return sb, sa
        return (sa + 1, sb) if sa < 5 else (sa, sb - 1)
    if answer == "b" and sb <= sa:
        if sb < sa:
            return sb, sa
        return (sa, sb + 1) if sb < 5 else (sa - 1, sb)
    return sa, sb


# ── Response schemas ────────────────────────────────────────────────────────

_STR = {"type": "STRING"}

FRAME_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "observation": {
            "type": "STRING",
            "description": "1-2 sharp, non-obvious neutral sentences naming the real underlying fork or hidden assumption in this specific decision. Never restate what the user already typed or offer generic truisms.",
        },
        "restated_question": {
            "type": "STRING",
            "description": "A sharper or less artificially narrow version of the decision question (<= 20 words), or empty if already crisp.",
        },
        "questions": {
            "type": "ARRAY",
            "description": "2-3 high-leverage clarifying questions whose answers genuinely branch which options or priorities make sense.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "question": {"type": "STRING", "description": "Short, concrete, decision-specific question (<= 14 words)."},
                    "choices": {
                        "type": "ARRAY",
                        "description": "3-4 distinct, concrete tap-to-answer choices (<= 5 words each) that separate meaningfully different paths.",
                        "items": _STR,
                    },
                },
                "required": ["question", "choices"],
            },
        },
    },
    "required": ["observation", "restated_question", "questions"],
}

OPTIONS_DRAFT_GUIDE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "observation": {
            "type": "STRING",
            "description": "1-2 short neutral sentences introducing the drafted options and calling out any non-obvious paths included.",
        },
        "options": {
            "type": "ARRAY",
            "description": "5 distinct, concrete paths tailored to the user's situation: up to 2 straightforward baselines plus 3 genuinely lateral/creative alternatives.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING", "description": "Plain-English option (no numbering prefixes, <= 16 words)."},
                    "summary": {"type": "STRING", "description": "One concrete sentence on the mechanism and main tradeoff of this path."},
                },
                "required": ["title", "summary"],
            },
        },
    },
    "required": ["observation", "options"],
}

OPTIONS_GUIDE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "observation": {
            "type": "STRING",
            "description": "1-2 short neutral sentences about the option set (gaps, overlap, false binaries).",
        },
        "suggestions": {
            "type": "ARRAY",
            "description": "1-2 genuinely different options NOT already on the board that the user may not have considered.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING", "description": "Plain-English option (<= 12 words)."},
                    "summary": {"type": "STRING", "description": "One short sentence on its shape."},
                    "why": {
                        "type": "STRING",
                        "description": "Starts with 'Have you considered' or similar; <= 20 words.",
                    },
                },
                "required": ["title", "summary", "why"],
            },
        },
    },
    "required": ["observation", "suggestions"],
}

OPTION_REFINE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {
            "type": "STRING",
            "description": "Crisp, plain-English option title (<= 16 words, no numbering prefixes) faithful to the user's idea.",
        },
        "summary": {
            "type": "STRING",
            "description": "One concrete sentence explaining the mechanism and main tradeoff of this option.",
        },
        "pros": {
            "type": "ARRAY",
            "description": "0-2 concise upsides ONLY if explicitly mentioned in the user's input; otherwise empty array.",
            "items": _STR,
        },
        "cons": {
            "type": "ARRAY",
            "description": "0-2 concise downsides or risks ONLY if explicitly mentioned in the user's input; otherwise empty array.",
            "items": _STR,
        },
    },
    "required": ["title", "summary", "pros", "cons"],
}

PRIORITY_REFINE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "name": {
            "type": "STRING",
            "description": "Crisp, positively framed, single-pole priority name (<= 6 words, never 'X vs Y').",
        },
        "description": {
            "type": "STRING",
            "description": "One concrete sentence explaining what high (5/5) vs low (1/5) looks like for this decision.",
        },
        "is_dealbreaker": {
            "type": "BOOLEAN",
            "description": "True ONLY if the user explicitly described a hard non-negotiable floor or must-have; otherwise false.",
        },
    },
    "required": ["name", "description", "is_dealbreaker"],
}

PRIORITIES_DRAFT_GUIDE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "observation": {
            "type": "STRING",
            "description": "1-2 short neutral sentences summarizing the distinct trade-off axes covered and noting any parked worry or constraint reflected.",
        },
        "priorities": {
            "type": "ARRAY",
            "description": "4-5 genuinely independent, single-pole priorities that separate the user's options along different axes (never split one concern into overlapping variants).",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {
                        "type": "STRING",
                        "description": "2-4 words, single pole, higher = better. Never 'X vs Y'.",
                    },
                    "description": {
                        "type": "STRING",
                        "description": "One plain-English sentence describing what scoring high (5/5) looks like.",
                    },
                    "weight": {"type": "INTEGER", "description": "Initial importance from 2 to 5."},
                    "is_dealbreaker": {
                        "type": "BOOLEAN",
                        "description": "True only if clearly a hard non-negotiable floor.",
                    },
                },
                "required": ["name", "description", "weight", "is_dealbreaker"],
            },
        },
    },
    "required": ["observation", "priorities"],
}

PRIORITIES_GUIDE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "observation": {
            "type": "STRING",
            "description": "1-2 short neutral sentences about the priority list (overlaps, missing angles).",
        },
        "suggestions": {
            "type": "ARRAY",
            "description": "1-2 single-pole priorities NOT already listed that may matter but are easy to overlook.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {
                        "type": "STRING",
                        "description": "2-4 words, single pole, higher = better. Never 'X vs Y'.",
                    },
                    "description": {
                        "type": "STRING",
                        "description": "One sentence: what scoring high looks like.",
                    },
                    "why": {
                        "type": "STRING",
                        "description": "Starts with 'Have you thought about' or similar; <= 20 words.",
                    },
                },
                "required": ["name", "description", "why"],
            },
        },
    },
    "required": ["observation", "suggestions"],
}

CLARIFY_CRITERION_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "observation": {
            "type": "STRING",
            "description": "1 short neutral sentence on why clarifying this priority helps compare the options (or how it pulls against another priority).",
        },
        "questions": {
            "type": "ARRAY",
            "description": "1-2 quick clarifying questions that pin down what scoring high on this priority actually means for these options.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "question": {"type": "STRING", "description": "Short, concrete question (<= 15 words)."},
                    "choices": {
                        "type": "ARRAY",
                        "description": "2-4 short tap-to-answer choices (<= 6 words each).",
                        "items": _STR,
                    },
                },
                "required": ["question", "choices"],
            },
        },
    },
    "required": ["observation", "questions"],
}

RANK_GUIDE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "observation": {
            "type": "STRING",
            "description": "1-2 short neutral sentences on where the real tension in this decision is.",
        },
        "prompts": {
            "type": "ARRAY",
            "description": "One prompt per listed tension, same order.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "index": {"type": "INTEGER"},
                    "prompt": {
                        "type": "STRING",
                        "description": "Concrete forced-choice question naming the two priorities and the options that embody each side (<= 35 words).",
                    },
                },
                "required": ["index", "prompt"],
            },
        },
    },
    "required": ["observation", "prompts"],
}

CHECK_GUIDE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "observation": {
            "type": "STRING",
            "description": "1-2 short neutral sentences on what the current lead rests on.",
        },
        "prompts": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "index": {"type": "INTEGER"},
                    "prompt": {
                        "type": "STRING",
                        "description": "Head-to-head question: on this one priority, which of the two options is actually stronger? (<= 30 words)",
                    },
                },
                "required": ["index", "prompt"],
            },
        },
    },
    "required": ["observation", "prompts"],
}

DECIDE_GUIDE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "observation": {
            "type": "STRING",
            "description": "1-2 short neutral sentences: where it landed and what would have to be true for a different answer.",
        },
        "considerations": {
            "type": "ARRAY",
            "description": "1-3 'have you thought of' blind spots, unknowns, or cheap ways to test before committing.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "text": {
                        "type": "STRING",
                        "description": "<= 22 words, phrased as a neutral question or observation.",
                    },
                    "kind": {"type": "STRING", "enum": ["worry", "unknown", "constraint"]},
                },
                "required": ["text", "kind"],
            },
        },
        "decision_reason": {
            "type": "STRING",
            "description": "2 concise plain-English sentences explaining why the leading option fits the user's ranked priorities.",
        },
        "first_step": {
            "type": "STRING",
            "description": "One concrete, immediately actionable first step taking ~10-15 minutes.",
        },
        "pivot_trigger": {
            "type": "STRING",
            "description": "One concrete, observable condition that would signal it's time to reconsider or pivot.",
        },
        "premortem": {
            "type": "STRING",
            "description": "One realistic sentence: if this choice went wrong in 6 months, what is the most likely reason?",
        },
        "mitigation": {
            "type": "STRING",
            "description": "One concrete safeguard or exit plan that limits downside for this choice.",
        },
        "info_check": {
            "type": "STRING",
            "description": "One specific fact or policy worth verifying in 15 minutes before locking in.",
        },
    },
    "required": [
        "observation",
        "considerations",
        "decision_reason",
        "first_step",
        "pivot_trigger",
        "premortem",
        "mitigation",
        "info_check",
    ],
}


def _clip(raw: Any, limit: int) -> str:
    return " ".join(str(raw or "").split())[:limit]


# ── Guide generator ─────────────────────────────────────────────────────────


class GuidedAdvisor:
    """Writes step-by-step guide notes and forced-choice prompts (Gemini with plain fallbacks)."""

    def __init__(
        self,
        settings: Settings,
        *,
        model: str = DRAFT_MODEL,
        thinking_level: str = DRAFT_THINKING_LEVEL,
        timeout_seconds: float = 60.0,
    ) -> None:
        self.settings = settings
        self.model = model
        self.thinking_level = thinking_level.upper()
        self.usage_model = f"{model}-{self.thinking_level.lower()}"
        self.timeout_seconds = timeout_seconds

    def _ask(
        self, prompt_lines: list[str], schema: dict[str, Any], *, temperature: float = 1.0
    ) -> tuple[dict[str, Any] | None, dict[str, int]]:
        return _call_gemini_json(
            self.settings,
            prompt=GUIDE_VOICE + "\n\n" + "\n".join(prompt_lines),
            schema=schema,
            model=self.model,
            thinking_level=self.thinking_level,
            timeout_seconds=self.timeout_seconds,
            temperature=temperature,
        )

    # Step 1 — Frame
    def frame(self, bundle: dict[str, Any]) -> tuple[dict[str, Any], str, dict[str, int]]:
        lines = [
            "Step 1 of a guided decision: deep framing.",
            "Before answering, think carefully about the real decision underneath what the user typed:",
            "- Spot any hidden assumption or false binary baked into the wording (for example, treating a big leap as the only way to fix a narrower gap, or conflating a 1-year problem with a 5-year goal).",
            "- In 'observation', name that specific structural tension or hidden assumption in 1-2 crisp sentences. NEVER paraphrase the user's question back at them or write generic truisms ('X has different costs and paths').",
            "- In 'restated_question', propose a sharper, better-scoped question if the current phrasing is vague or artificially narrow (otherwise return empty string).",
            "- Pick 2-3 high-leverage clarifying questions where different answers would meaningfully change WHICH options belong on the board or eliminate whole branches (e.g. the real underlying goal, what's actually missing or broken today, a binding practical gate/constraint, or the time horizon that matters).",
            "- Avoid generic intake trivia ('What prompted this now?', 'How far along are you?') unless the answer would concretely change the options.",
            "- Make every answer choice concrete and domain-specific to this exact decision. Do NOT ask about reversibility — that is asked separately.",
            "",
            *_decision_context(bundle, include_board=False),
        ]
        parsed, usage = self._ask(lines, FRAME_SCHEMA)
        if parsed:
            questions = []
            for q in parsed.get("questions") or []:
                if not isinstance(q, dict):
                    continue
                text = _clip(q.get("question"), 160)
                choices = [_clip(c, 60) for c in (q.get("choices") or []) if _clip(c, 60)][:4]
                if text and len(choices) >= 2:
                    questions.append({"question": text, "choices": choices})
            data = {
                "observation": _clip(parsed.get("observation"), 400),
                "restated_question": _clip(parsed.get("restated_question"), 200),
                "questions": questions[:3],
            }
            if data["observation"] or questions:
                return data, "gemini", usage
        return (
            {
                "observation": "A couple of quick answers will help the guide draft options that fit your actual situation.",
                "restated_question": "",
                "questions": [
                    {
                        "question": "When does this need to be decided?",
                        "choices": ["This week", "This month", "No fixed deadline"],
                    },
                    {
                        "question": "What prompted this now?",
                        "choices": ["Something changed", "Long-standing itch", "Someone asked me"],
                    },
                ],
            },
            "fallback",
            {},
        )

    # Step 2 (initial empty board) — Draft options + neutral intro in ONE call
    def draft_options(
        self, bundle: dict[str, Any], *, count: int = 5
    ) -> tuple[list[dict[str, Any]], dict[str, Any], str, dict[str, int]]:
        target = max(2, min(5, int(count or 5)))
        lines = [
            "Step 2 of a guided decision: drafting a sharp, non-obvious set of options.",
            f"Generate {target} distinct, concrete, realistic options specifically tailored to this user's question and clarifications.",
            "Structure the set carefully:",
            "- Include at most 2 straightforward baseline paths (the main change being weighed and a concrete version of staying put).",
            "- Make the remaining 3 paths genuinely lateral ideas that may NOT have occurred to the user: e.g. a hybrid that captures the best piece of both worlds, sequencing or a temporary leave/deferral, changing one assumed constraint (format, location, timing, cost, scope), or a specific bounded experiment that tests the real underlying goal directly.",
            "- NEVER pad with vague filler like 'pursue it on the side' or 'wait and see' without a concrete mechanism and timeframe.",
            "- Every option must differ meaningfully in what you actually do — no two options should be minor wording variations of each other.",
            "Keep each option title crisp and plain-English (no numbering prefixes like '1.'), and use summary for one concrete sentence explaining the mechanism and key tradeoff.",
            "Also write a 1-2 sentence neutral observation introducing the set and pointing out the non-obvious angles included so the user can keep, edit, or remove what fits.",
            "",
            *_decision_context(bundle, include_board=False),
        ]
        parsed, usage = self._ask(lines, OPTIONS_DRAFT_GUIDE_SCHEMA, temperature=1.0)
        if parsed:
            items = _normalize_options(parsed.get("options"), existing_titles=set(), limit=target)
            if items:
                obs = _clip(parsed.get("observation"), 400) or (
                    "Here are a few distinct paths to react to. Keep what is realistic, edit or remove the rest, and add any of your own."
                )
                return items, {"observation": obs, "suggestions": []}, "gemini", usage
        fallback_items = _fallback_options(bundle, existing_titles=set())[:target]
        return (
            fallback_items,
            {
                "observation": "Here are a few starting paths, including keeping things as-is and running a smaller trial. Keep what fits, cut what doesn't, or add your own.",
                "suggestions": [],
            },
            "fallback",
            {},
        )

    # Step 2 (review existing board) — Options critique + missing ideas
    def options(self, bundle: dict[str, Any]) -> tuple[dict[str, Any], str, dict[str, int]]:
        existing = {str(o.get("title") or "").strip().lower() for o in (bundle.get("options") or [])}
        lines = [
            "Step 2 of a guided decision: options. The user will keep, edit, or remove the options on the board.",
            "Write a short observation about the option set (e.g. a false either/or, two options that are really the same,",
            "a missing 'wait' or 'smaller test' path). Then suggest 1-2 genuinely different options NOT already listed",
            "that the user may not have thought of — hybrids, sequencing, renegotiating a constraint, or asking someone.",
            "",
            *_decision_context(bundle),
        ]
        parsed, usage = self._ask(lines, OPTIONS_GUIDE_SCHEMA, temperature=1.0)
        if parsed:
            sugg = []
            for s in parsed.get("suggestions") or []:
                if not isinstance(s, dict):
                    continue
                title = _clip(s.get("title"), 200)
                if title and title.lower() not in existing:
                    sugg.append(
                        {
                            "title": title,
                            "summary": _clip(s.get("summary"), 300),
                            "why": _clip(s.get("why"), 200),
                        }
                    )
            return (
                {"observation": _clip(parsed.get("observation"), 400), "suggestions": sugg[:2]},
                "gemini",
                usage,
            )
        fallback_sugg = [
            {
                "title": "Try a small, reversible version first",
                "summary": "Test the change for a few weeks before committing fully.",
                "why": "Have you considered whether a trial could answer the biggest unknown cheaply?",
            }
        ]
        return (
            {
                "observation": "Keep 2-4 options that are genuinely different from each other. Remove any that you would never actually pick.",
                "suggestions": [s for s in fallback_sugg if s["title"].lower() not in existing],
            },
            "fallback",
            {},
        )

    # Step 2 single-option AI pass — shape a user's rough option idea into title + concrete summary
    def refine_option(
        self, bundle: dict[str, Any], raw_text: str
    ) -> tuple[dict[str, Any], str, dict[str, int]]:
        clean_raw = " ".join(str(raw_text or "").split()).strip()
        lines = [
            "Single-option refinement pass for a decision board.",
            f"The user entered this rough option idea: “{clean_raw[:1500]}”",
            "Turn it into a clean, concrete option card that fits alongside the rest of the board:",
            "- Preserve the user's actual idea faithfully — do not replace it with a different option.",
            "- Write a crisp plain-English 'title' (<= 16 words, no numbering prefixes).",
            "- Write a single concrete 'summary' sentence describing the mechanism and main tradeoff of this path in the context of this decision.",
            "- Populate 'pros' and 'cons' (0-2 short items each) ONLY if the user explicitly mentioned upsides or drawbacks in their raw text; otherwise return empty arrays.",
            "",
            *_decision_context(bundle),
        ]
        parsed, usage = self._ask(lines, OPTION_REFINE_SCHEMA, temperature=0.8)
        if parsed:
            title = _clip(parsed.get("title"), 200) or _clip(clean_raw, 200)
            summary = _clip(parsed.get("summary"), 360)
            pros = [_clip(p, 200) for p in (parsed.get("pros") or []) if _clip(p, 200)][:3]
            cons = [_clip(c, 200) for c in (parsed.get("cons") or []) if _clip(c, 200)][:3]
            if title:
                return (
                    {"title": title, "summary": summary, "pros": pros, "cons": cons},
                    "gemini",
                    usage,
                )
        fallback_title = _clip(clean_raw, 200) or "New option"
        return (
            {"title": fallback_title, "summary": "", "pros": [], "cons": []},
            "fallback",
            {},
        )

    # Step 3 single-priority AI pass — shape a rough concern into a single-pole priority + concrete description
    def refine_priority(
        self, bundle: dict[str, Any], raw_text: str
    ) -> tuple[dict[str, Any], str, dict[str, int]]:
        clean_raw = " ".join(str(raw_text or "").split()).strip()
        lines = [
            "Single-priority refinement pass for a decision board.",
            f"The user entered this rough priority or concern: “{clean_raw[:1500]}”",
            "Turn it into a clean, single-pole priority card that fits alongside the rest of the board:",
            "- Preserve what the user actually cares about — do not replace it with a different topic.",
            "- SINGLE-POLE ONLY: frame positively so 5/5 clearly means more of this good thing (never 'X vs Y' or 'X or Y').",
            "- Write a crisp plain-English 'name' (<= 6 words, e.g. 'Financial Stability', 'Daily Creative Energy').",
            "- Write one concrete 'description' sentence explaining what high vs. low looks like for this decision.",
            "- Set 'is_dealbreaker' to true ONLY if the user explicitly described a hard non-negotiable requirement or floor.",
            "",
            *_decision_context(bundle),
        ]
        parsed, usage = self._ask(lines, PRIORITY_REFINE_SCHEMA, temperature=0.8)
        if parsed:
            name = _clip(parsed.get("name"), 120) or _clip(clean_raw, 120)
            description = _clip(parsed.get("description"), 360)
            is_dealbreaker = bool(parsed.get("is_dealbreaker", False))
            if name:
                return (
                    {"name": name, "description": description, "is_dealbreaker": is_dealbreaker},
                    "gemini",
                    usage,
                )
        fallback_name = _clip(clean_raw, 120) or "New priority"
        return (
            {"name": fallback_name, "description": "", "is_dealbreaker": False},
            "fallback",
            {},
        )

    # Step 3 (initial empty board) — Draft priorities + neutral intro in ONE call
    def draft_priorities(
        self, bundle: dict[str, Any], *, count: int = 5
    ) -> tuple[list[dict[str, Any]], dict[str, Any], str, dict[str, int]]:
        target = max(2, min(6, int(count or 5)))
        lines = [
            "Step 3 of a guided decision: drafting the starting list of priorities.",
            f"Generate up to {target} (typically 4–{target}) genuinely independent, concrete, single-pole priorities that separate the user's options along different axes.",
            "Rules:",
            "- SINGLE-POLE ONLY: each priority must represent ONE clear goal where higher (5/5) unambiguously means more of that thing. Never frame a priority as a tradeoff ('X vs Y', 'X or Y'). Frame positively (e.g. 'Career & Income Viability', 'Studio Immersion' instead of 'Risk' or 'Cost').",
            "- STRICTLY ORTHOGONAL (ZERO DOUBLE-COUNTING): every priority must test a genuinely independent dimension that ranks the options on the board differently. Before finalizing, check every pair of priorities: if two would score the same options high and the same options low (two facets of the same underlying benefit or safety net), MERGE them into one sharper priority and use the freed slot for a truly separate dimension.",
            "- HONOR PARKED WORRIES & OPTION DOWNSIDES FIRST: read the user's open Worries Jar items, option downsides, and clarifications carefully. Any major unresolved worry, constraint, or downstream risk the user explicitly raised (e.g. career/earning viability, financial exposure, timeline, credential risk) MUST be represented as its own clear priority rather than omitted.",
            "- NO BOILERPLATE PADDING: do not invent generic filler criteria just to hit a count; every priority must meaningfully separate at least two options on the board.",
            "- Set weight 2-5 as an initial estimate; set is_dealbreaker=true only for a clear hard non-negotiable floor.",
            "Also write a 1-2 sentence neutral observation naming the distinct axes these priorities cover so the user can trim or add before ranking.",
            "",
            *_decision_context(bundle),
        ]
        parsed, usage = self._ask(lines, PRIORITIES_DRAFT_GUIDE_SCHEMA, temperature=0.6)
        if parsed:
            items = _normalize_priorities(parsed.get("priorities"), existing_names=set(), limit=target)
            if items:
                obs = _clip(parsed.get("observation"), 400) or (
                    "These priorities reflect what seems to separate your options. Cut any that don't matter to you and add anything missing."
                )
                return items, {"observation": obs, "suggestions": []}, "gemini", usage
        fallback_items = _fallback_priorities(bundle, existing_names=set())[:target]
        return (
            fallback_items,
            {
                "observation": "Here are a few factors that usually separate options like these. Remove any that don't fit and add anything missing before ranking.",
                "suggestions": [],
            },
            "fallback",
            {},
        )

    # Step 3 (review existing board) — Priorities critique + missing angles
    def priorities(self, bundle: dict[str, Any]) -> tuple[dict[str, Any], str, dict[str, int]]:
        existing = {str(c.get("name") or "").strip().lower() for c in (bundle.get("criteria") or [])}
        lines = [
            "Step 3 of a guided decision: reviewing the user's priority list before ranking.",
            "Write a short, concrete observation:",
            "- Call out specifically if two or more listed priorities overlap / double-count the same dimension (would score the same options high and low).",
            "- Call out if any open parked worry, constraint, or major option downside is still unrepresented.",
            "Then suggest 1-2 genuinely orthogonal single-pole priorities NOT already listed — prioritizing any unrepresented parked worry/constraint or an independent dimension that actually separates the options on the board (never suggest near-duplicates of existing priorities).",
            "",
            *_decision_context(bundle),
        ]
        parsed, usage = self._ask(lines, PRIORITIES_GUIDE_SCHEMA, temperature=0.6)
        if parsed:
            sugg = []
            for s in parsed.get("suggestions") or []:
                if not isinstance(s, dict):
                    continue
                name = _clip(s.get("name"), 80)
                if name and name.lower() not in existing and " vs" not in name.lower():
                    sugg.append(
                        {
                            "name": name,
                            "description": _clip(s.get("description"), 300),
                            "why": _clip(s.get("why"), 200),
                        }
                    )
            return (
                {"observation": _clip(parsed.get("observation"), 400), "suggestions": sugg[:2]},
                "gemini",
                usage,
            )
        fallback = [
            {
                "name": "Future Flexibility",
                "description": "How easily you could change course if things turn out differently.",
                "why": "Have you thought about how easy each path is to back out of?",
            }
        ]
        return (
            {
                "observation": "Three to five priorities is usually enough. Remove any that would score about the same for every option.",
                "suggestions": [s for s in fallback if s["name"].lower() not in existing],
            },
            "fallback",
            {},
        )

    # Step 3 inline check-in — Clarify a newly user-added priority
    def clarify_criterion(
        self, bundle: dict[str, Any], criterion: dict[str, Any]
    ) -> tuple[dict[str, Any], str, dict[str, int]]:
        crit_name = str(criterion.get("name") or "").strip()
        lines = [
            f"The user just manually added a new priority: “{crit_name}”.",
            "Because it has no description yet, different interpretations could rate their options in opposite directions.",
            "Write 1 short neutral sentence noting what makes this priority worth pinning down (or which existing priority/option it pulls against),",
            "and ask 1-2 quick tap-to-answer questions whose answers make it unmistakable what scoring high (5/5) on this priority means for their options.",
            "Keep choices concrete and specific to their decision — never generic.",
            "",
            *_decision_context(bundle),
        ]
        parsed, usage = self._ask(lines, CLARIFY_CRITERION_SCHEMA, temperature=1.0)
        if parsed:
            questions = []
            for q in parsed.get("questions") or []:
                if not isinstance(q, dict):
                    continue
                text = _clip(q.get("question"), 160)
                choices = [_clip(c, 70) for c in (q.get("choices") or []) if _clip(c, 70)][:4]
                if text and len(choices) >= 2:
                    questions.append({"question": text, "choices": choices})
            obs = _clip(parsed.get("observation"), 360)
            if obs or questions:
                return {"observation": obs, "questions": questions[:2]}, "gemini", usage
        return (
            {
                "observation": f"Pinning down what “{crit_name}” means to you helps rate each option accurately.",
                "questions": [
                    {
                        "question": f"Which time horizon matters most for {crit_name}?",
                        "choices": ["Immediate (this year)", "Medium term (2–3 years)", "Long term (5+ years)"],
                    },
                    {
                        "question": f"How strict is {crit_name} for you?",
                        "choices": ["Nice upside", "Major factor", "Hard floor / must-have"],
                    },
                ],
            },
            "fallback",
            {},
        )

    # Step 4 — Rank (forced choices on conflicting priorities)
    def rank(
        self, bundle: dict[str, Any], tensions: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], str, dict[str, int]]:
        def fallback_prompt(t: dict[str, Any]) -> str:
            return (
                f"“{t['favors_a_title']}” does better on {t['a_name']}; “{t['favors_b_title']}” does better on {t['b_name']}. "
                f"If you can only have more of one right now, which matters more?"
            )

        base = [dict(t, prompt=fallback_prompt(t)) for t in tensions]
        if not tensions:
            return (
                {
                    "observation": "Your options don't trade these priorities off against each other much, so their order won't change the result.",
                    "questions": [],
                },
                "fallback",
                {},
            )
        lines = [
            "Step 4 of a guided decision: ranking priorities by forced choice.",
            "Below are the priority pairs that genuinely conflict for this user's options (picking the option that is",
            "stronger on one means accepting less of the other). For each, write ONE concrete forced-choice question that",
            "names both priorities and the options that embody each side, ending with something like 'which matters more to you right now?'.",
            "Also write a short observation naming where the core tension in this decision lies.",
            "",
            *_decision_context(bundle),
            "",
            "Tensions:",
        ]
        for idx, t in enumerate(tensions):
            lines.append(
                f"{idx}. {t['a_name']} (favoured by “{t['favors_a_title']}”) vs {t['b_name']} (favoured by “{t['favors_b_title']}”)"
            )
        parsed, usage = self._ask(lines, RANK_GUIDE_SCHEMA)
        if parsed:
            for p in parsed.get("prompts") or []:
                if not isinstance(p, dict):
                    continue
                try:
                    i = int(p.get("index"))
                except (TypeError, ValueError):
                    continue
                txt = _clip(p.get("prompt"), 300)
                if 0 <= i < len(base) and txt:
                    base[i]["prompt"] = txt
            obs = _clip(parsed.get("observation"), 400)
            return {"observation": obs, "questions": base}, "gemini", usage
        return (
            {
                "observation": "These are the places where your options pull in opposite directions. Pick the side that matters more to you right now.",
                "questions": base,
            },
            "fallback",
            {},
        )

    # Step 5 — Check the calls that decide the lead
    def check(
        self, bundle: dict[str, Any], calls: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], str, dict[str, int]]:
        def fallback_prompt(c: dict[str, Any]) -> str:
            return f"On {c['criterion_name']}, which is actually stronger: “{c['option_a_title']}” or “{c['option_b_title']}”?"

        base = [dict(c, prompt=fallback_prompt(c)) for c in calls]
        if not calls:
            return (
                {
                    "observation": "No close calls left to check between the top two options. If the order looks wrong to you, adjust any rating below.",
                    "questions": [],
                },
                "fallback",
                {},
            )
        lines = [
            "Step 5 of a guided decision: checking the ratings that decide the result.",
            "The guide pre-rated each option on each priority. Below are the few head-to-head ratings that most decide",
            "the gap between the top two options. For each, write ONE concrete question asking which option is actually",
            "stronger on that single priority (mention a specific consideration if helpful). Don't reveal what was assumed.",
            "Also write a short observation on what the current lead mainly rests on.",
            "",
            *_decision_context(bundle),
            "",
            "Head-to-heads:",
        ]
        for idx, c in enumerate(calls):
            lines.append(
                f"{idx}. On {c['criterion_name']}: “{c['option_a_title']}” vs “{c['option_b_title']}”"
            )
        parsed, usage = self._ask(lines, CHECK_GUIDE_SCHEMA)
        if parsed:
            for p in parsed.get("prompts") or []:
                if not isinstance(p, dict):
                    continue
                try:
                    i = int(p.get("index"))
                except (TypeError, ValueError):
                    continue
                txt = _clip(p.get("prompt"), 300)
                if 0 <= i < len(base) and txt:
                    base[i]["prompt"] = txt
            return {"observation": _clip(parsed.get("observation"), 400), "questions": base}, "gemini", usage
        lead = calls[0]
        return (
            {
                "observation": f"The gap between “{lead['option_a_title']}” and “{lead['option_b_title']}” rests mostly on these few ratings.",
                "questions": base,
            },
            "fallback",
            {},
        )

    # Step 6 — Decide (single combined pass: blind spots + rationale/next-step + pre-commit safeguards)
    def decide(self, bundle: dict[str, Any]) -> tuple[dict[str, Any], str, dict[str, int]]:
        analysis = evaluate_decision(bundle)
        rankings = analysis.get("rankings") or []
        active_opts = [o for o in (bundle.get("options") or []) if o.get("status", "active") == "active"]
        leader_id = str(
            bundle.get("chosen_option_id")
            or analysis.get("leader_id")
            or (rankings[0]["option_id"] if rankings else "")
            or (active_opts[0]["id"] if active_opts else "")
        )
        leader_title = next(
            (str(o.get("title") or "") for o in active_opts if o["id"] == leader_id),
            rankings[0]["title"] if rankings else "",
        )
        lines = [
            "Step 6 of a guided decision: pre-commit review and drafting.",
            f"Leading option: “{leader_title or bundle.get('title') or 'this choice'}”",
            "In one coherent pass, provide:",
            "- observation: 1-2 neutral sentences on where the comparison landed and what would have to be true for a different option to win.",
            "- considerations: 1-3 neutral 'have you thought of' blind spots, unknowns, or cheap tests before committing.",
            "- decision_reason: 2 concise plain-English sentences explaining why the leading option best fits the ranked priorities (first-person neutral or second-person, direct and non-corny).",
            "- first_step: one concrete ~10-15 minute first action specific to this decision.",
            "- pivot_trigger: one concrete, observable condition under which the user should reconsider or change course.",
            "- premortem: one realistic sentence describing the most likely way this choice could fail in 6 months.",
            "- mitigation: one concrete safeguard or exit plan that limits downside.",
            "- info_check: one specific fact, policy, or number worth checking in 15 minutes before committing.",
            "",
            *_decision_context(bundle),
        ]
        if rankings:
            lines.append("Current standings (best first):")
            for r in rankings[:5]:
                tag = " (fails a must-have)" if r.get("dealbreaker_failed") else ""
                lines.append(f"- {r['title']}{tag}")
        kd = analysis.get("key_driver")
        if kd:
            lines.append(
                f"Biggest swing factor: {kd.get('criterion_name')} (favours {kd.get('favors_title')})"
            )
        weights = sorted(bundle.get("criteria") or [], key=lambda c: -int(c.get("weight") or 3))
        if weights:
            lines.append("Priority order after ranking: " + ", ".join(c["name"] for c in weights))
        parsed, usage = self._ask(lines, DECIDE_GUIDE_SCHEMA, temperature=0.6)
        if parsed:
            cons = []
            for c in parsed.get("considerations") or []:
                if not isinstance(c, dict):
                    continue
                txt = _clip(c.get("text"), 240)
                kind = str(c.get("kind") or "unknown")
                if txt:
                    cons.append(
                        {
                            "text": txt,
                            "kind": kind if kind in ("worry", "unknown", "constraint") else "unknown",
                        }
                    )
            return (
                {
                    "observation": _clip(parsed.get("observation"), 400),
                    "considerations": cons[:3],
                    "drafted_for_option_id": leader_id,
                    "decision_reason": _clip(parsed.get("decision_reason"), 800),
                    "first_step": _clip(parsed.get("first_step"), 300),
                    "pivot_trigger": _clip(parsed.get("pivot_trigger"), 300),
                    "premortem": _clip(parsed.get("premortem"), 400),
                    "mitigation": _clip(parsed.get("mitigation"), 300),
                    "info_check": _clip(parsed.get("info_check"), 300),
                },
                "gemini",
                usage,
            )
        obs = (
            f"“{leader_title}” comes out ahead on the priorities as you ranked them."
            if leader_title
            else "Pick the option that best fits the priorities you ranked."
        )
        return (
            {
                "observation": obs,
                "considerations": [
                    {
                        "text": "Is there one fact you could check in 15 minutes that would change this?",
                        "kind": "unknown",
                    }
                ],
                "drafted_for_option_id": leader_id,
                "decision_reason": (
                    f"Choosing “{leader_title}” aligns best with the priorities ranked highest right now."
                    if leader_title
                    else ""
                ),
                "first_step": "Spend 10 minutes writing down or scheduling the first concrete action.",
                "pivot_trigger": "Reconsider if key assumptions don't hold by the check-in date.",
                "premortem": "Time, cost, or day-to-day follow-through turns out harder than expected.",
                "mitigation": "Set a concrete checkpoint date to review progress before locking in further.",
                "info_check": "Verify the single biggest deadline, cost, or policy detail before committing.",
            },
            "fallback",
            {},
        )
