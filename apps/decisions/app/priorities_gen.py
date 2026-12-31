from __future__ import annotations

import json
import logging
import time
from typing import Any

import requests

from app.config import Settings

logger = logging.getLogger("decisions.priorities_gen")

DRAFT_MODEL = "gemini-4-neon"
DRAFT_THINKING_LEVEL = "HIGH"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

OPTIONS_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "options": {
            "type": "ARRAY",
            "description": "3 to 4 concrete, distinct paths the user can react to, edit, or delete.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {
                        "type": "STRING",
                        "description": "Clear, concrete option description in plain English (1-2 short sentences max).",
                    },
                    "summary": {
                        "type": "STRING",
                        "description": "Optional brief clarifying detail (or empty string).",
                    },
                },
                "required": ["title", "summary"],
            },
        }
    },
    "required": ["options"],
}

PRIORITIES_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "priorities": {
            "type": "ARRAY",
            "description": "3 to 5 concrete, plain-English decision priorities tailored to the user's specific dilemma and options.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {
                        "type": "STRING",
                        "description": "Short 2-4 word single-pole priority where higher is clearly better (e.g. 'Creative Autonomy', 'Financial Safety', 'Daily Energy'). NEVER frame a priority as a tradeoff or tension (never use 'vs.', 'vs', 'versus', 'or', or 'balance' between opposing goals).",
                    },
                    "description": {
                        "type": "STRING",
                        "description": "One short plain-English sentence describing what scoring high (5/5) on this single priority looks like.",
                    },
                    "weight": {
                        "type": "INTEGER",
                        "description": "Initial importance from 2 to 5.",
                    },
                    "is_dealbreaker": {
                        "type": "BOOLEAN",
                        "description": "True only if this represents a hard floor/must-have constraint.",
                    },
                },
                "required": ["name", "description", "weight", "is_dealbreaker"],
            },
        }
    },
    "required": ["priorities"],
}

SCORES_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "scores": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "option_id": {"type": "STRING"},
                    "criterion_id": {"type": "STRING"},
                    "score": {
                        "type": "INTEGER",
                        "description": "Tentative score from 1 (weak) to 5 (strong) for the user to react to and adjust.",
                    },
                    "note": {
                        "type": "STRING",
                        "description": "Very short rationale (<= 12 words).",
                    },
                },
                "required": ["option_id", "criterion_id", "score", "note"],
            },
        }
    },
    "required": ["scores"],
}

COMMIT_DRAFT_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "decision_reason": {
            "type": "STRING",
            "description": "Calm 1-2 sentence rationale explaining why the selected option makes sense right now.",
        },
        "first_step": {
            "type": "STRING",
            "description": "One tiny, concrete first action taking under 10 minutes.",
        },
        "pivot_trigger": {
            "type": "STRING",
            "description": "One clear condition under which it would make sense to reconsider later.",
        },
    },
    "required": ["decision_reason", "first_step", "pivot_trigger"],
}


def _call_gemini_json(
    settings: Settings,
    *,
    prompt: str,
    schema: dict[str, Any],
    model: str = DRAFT_MODEL,
    thinking_level: str = DRAFT_THINKING_LEVEL,
    timeout_seconds: float = 75.0,
    temperature: float = 1.0,
    retries: int = 1,
) -> tuple[dict[str, Any] | None, dict[str, int]]:
    api_key = settings.gemini_api_key.strip()
    if not api_key:
        return None, {}

    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": schema,
            "temperature": temperature,
            "thinkingConfig": {"thinkingLevel": thinking_level.upper()},
        },
    }
    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    attempts = max(1, 1 + int(retries))
    for attempt in range(1, attempts + 1):
        try:
            resp = requests.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=payload,
                timeout=timeout_seconds,
            )
            if not resp.ok:
                logger.warning(
                    "Gemini draft request (%s/%s, attempt %s/%s) returned HTTP %s: %s",
                    model,
                    thinking_level,
                    attempt,
                    attempts,
                    resp.status_code,
                    resp.text[:240].strip(),
                )
                if attempt < attempts and (resp.status_code == 429 or resp.status_code >= 500):
                    time.sleep(1.0)
                    continue
                return None, {}

            body = resp.json()
            candidates = body.get("candidates") or []
            res_parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            text_part = ""
            for part in res_parts:
                if not isinstance(part, dict) or part.get("thought"):
                    continue
                if isinstance(part.get("text"), str) and part["text"].strip():
                    text_part = part["text"].strip()
                    break
            if not text_part:
                finish = candidates[0].get("finishReason") if candidates else "none"
                logger.warning(
                    "Gemini draft request (%s/%s, attempt %s/%s) returned empty text (finishReason=%s)",
                    model,
                    thinking_level,
                    attempt,
                    attempts,
                    finish,
                )
                if attempt < attempts:
                    time.sleep(0.5)
                    continue
                return None, {}
            parsed = json.loads(text_part)
            raw_usage = body.get("usageMetadata") or {}
            usage = {
                "input_tokens": int(raw_usage.get("promptTokenCount") or 0),
                "output_tokens": int(raw_usage.get("candidatesTokenCount") or 0),
                "total_tokens": int(raw_usage.get("totalTokenCount") or 0),
            }
            if isinstance(parsed, dict):
                return parsed, usage
            return None, {}
        except Exception as exc:
            logger.warning(
                "Gemini draft generation failed (attempt %s/%s): %s",
                attempt,
                attempts,
                exc,
            )
            if attempt < attempts:
                time.sleep(0.8)
                continue
            return None, {}
    return None, {}


def _fallback_options(bundle: dict[str, Any], *, existing_titles: set[str]) -> list[dict[str, Any]]:
    title = str(bundle.get("title") or "this change").strip()
    candidates = [
        {"title": f"Go ahead with: {title}", "summary": "Commit directly to the main change you're considering."},
        {"title": "Stay as-is for now", "summary": "Keep your current setup and avoid disruption right now."},
        {
            "title": "Run a small low-risk trial first",
            "summary": "Test a smaller, reversible version for 30–90 days before committing fully.",
        },
        {
            "title": "Pause and revisit in 3–6 months",
            "summary": "Set a clear future check-in date instead of deciding under pressure today.",
        },
    ]
    return [c for c in candidates if c["title"].strip().lower() not in existing_titles]


def _fallback_priorities(bundle: dict[str, Any], *, existing_names: set[str]) -> list[dict[str, Any]]:
    text_blob = " ".join(
        [
            str(bundle.get("title") or ""),
            str(bundle.get("brain_dump") or ""),
            " ".join(str(o.get("title") or "") for o in (bundle.get("options") or [])),
        ]
    ).lower()

    candidates: list[dict[str, Any]]
    if any(w in text_blob for w in ("school", "major", "college", "university", "degree", "class", "study")):
        candidates = [
            {
                "name": "Day-to-Day Fulfillment",
                "description": "How much you actually enjoy the daily work and time spent.",
                "weight": 5,
                "is_dealbreaker": False,
            },
            {
                "name": "Free Time & Energy",
                "description": "How much unscheduled time and energy you keep for what matters to you.",
                "weight": 4,
                "is_dealbreaker": False,
            },
            {
                "name": "Financial Safety",
                "description": "Manageable tuition, living costs, debt load, and financial breathing room.",
                "weight": 4,
                "is_dealbreaker": False,
            },
            {
                "name": "Long-Term Career Fit",
                "description": "Meaningful doors this opens (or keeps open) 2–5 years from now.",
                "weight": 4,
                "is_dealbreaker": False,
            },
            {
                "name": "Smooth Transition",
                "description": "How low-stress and manageable the switch is to pull off.",
                "weight": 3,
                "is_dealbreaker": False,
            },
        ]
    else:
        candidates = [
            {
                "name": "Day-to-Day Energy",
                "description": "How good an ordinary week actually feels under each option.",
                "weight": 5,
                "is_dealbreaker": False,
            },
            {
                "name": "Affordability & Feasibility",
                "description": "How comfortably the cost, time, and resources fit your life.",
                "weight": 4,
                "is_dealbreaker": False,
            },
            {
                "name": "Long-Term Upside",
                "description": "How strongly this puts you where you want to be 1–3 years from now.",
                "weight": 4,
                "is_dealbreaker": False,
            },
            {
                "name": "Future Flexibility",
                "description": "How easily you can adjust course if reality surprises you.",
                "weight": 3,
                "is_dealbreaker": False,
            },
            {
                "name": "Peace of Mind",
                "description": "Lower mental drag, low regret risk, and calmer day-to-day stress.",
                "weight": 3,
                "is_dealbreaker": False,
            },
        ]

    return [c for c in candidates if c["name"].strip().lower() not in existing_names][:5]


def _normalize_options(raw_items: Any, *, existing_titles: set[str], limit: int = 4) -> list[dict[str, Any]]:
    if not isinstance(raw_items, list):
        return []
    seen = set(existing_titles)
    out: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:500]
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        out.append({"title": title, "summary": str(item.get("summary") or "").strip()[:500]})
        if len(out) >= limit:
            break
    return out


def _normalize_priorities(raw_items: Any, *, existing_names: set[str], limit: int = 5) -> list[dict[str, Any]]:
    if not isinstance(raw_items, list):
        return []
    seen = set(existing_names)
    out: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()[:120]
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        desc = str(item.get("description") or "").strip()[:300]
        try:
            weight = max(1, min(5, int(item.get("weight") or 3)))
        except (TypeError, ValueError):
            weight = 3
        out.append(
            {
                "name": name,
                "description": desc,
                "weight": weight,
                "is_dealbreaker": bool(item.get("is_dealbreaker")),
            }
        )
        if len(out) >= limit:
            break
    return out


class GeminiPriorityGenerator:
    """Direct Gemini 4 Neon (High thinking) generator for draft-first options, priorities, scores, and commitments."""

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

    def generate_options(self, bundle: dict[str, Any], *, count: int = 4) -> tuple[list[dict[str, Any]], str, dict[str, int]]:
        existing = bundle.get("options") or []
        existing_titles = {str(o.get("title") or "").strip().lower() for o in existing if o.get("title")}
        target = max(2, min(5, int(count or 4)))

        lines = [
            "You are helping someone with decision paralysis by drafting thoughtful, realistic options they can keep, edit, or delete.",
            f"Generate {target} distinct, concrete options specifically tailored to their situation — avoid generic boilerplate.",
            "Include the main choice they're weighing, a realistic status-quo or stay-put option (if not already listed), and at least one creative lower-risk middle ground or staged experiment.",
            "Keep each option title clear and plain-English (no numbering prefixes like '1.'), and use summary for one crisp sentence explaining the key trade-off or concrete shape of that path.",
        ]
        if existing:
            lines.append("Do NOT repeat options already on the board:")
            for o in existing[:12]:
                lines.append(f"- {o['title']}")
        lines.append("")
        lines.append(f"Decision: {bundle.get('title') or ''}")
        if bundle.get("brain_dump"):
            lines.append(f"Notes:\n{str(bundle['brain_dump'])[:2500]}")

        parsed, usage = _call_gemini_json(
            self.settings,
            prompt="\n".join(lines),
            schema=OPTIONS_RESPONSE_SCHEMA,
            model=self.model,
            thinking_level=self.thinking_level,
            timeout_seconds=self.timeout_seconds,
        )
        if parsed:
            items = _normalize_options(parsed.get("options"), existing_titles=existing_titles, limit=target)
            if items:
                return items, "gemini", usage
        return _fallback_options(bundle, existing_titles=existing_titles)[:target], "fallback", {}

    def generate(self, bundle: dict[str, Any], *, count: int = 5) -> tuple[list[dict[str, Any]], str, dict[str, int]]:
        existing = bundle.get("criteria") or []
        existing_names = {str(c.get("name") or "").strip().lower() for c in existing if c.get("name")}
        target_count = max(2, min(6, int(count or 5)))

        options = [o for o in (bundle.get("options") or []) if o.get("status", "active") == "active"]
        parked = [p for p in (bundle.get("parked") or []) if not p.get("resolved")]

        lines = [
            "You are helping someone choose what matters most for a concrete decision.",
            f"Generate up to {target_count} genuinely independent, concrete, plain-English priorities that separate the options below along different axes.",
            "Rules:",
            "- SINGLE-POLE ONLY (NEVER A TRADEOFF): Each priority must represent ONE clear, standalone goal or value where scoring higher (5/5) unambiguously means more of that thing. NEVER put 'vs.', 'vs', 'versus', 'or', or two opposing goals in one priority (e.g. NEVER 'Creative Autonomy vs. Structure' or 'Speed vs. Quality'). Tradeoffs happen BETWEEN separate priorities in pairwise comparison.",
            "- STRICTLY ORTHOGONAL (ZERO DOUBLE-COUNTING): Every priority must measure an independent axis that ranks the options differently. If two candidate priorities would score the same options high and the same options low (two facets of the same underlying goal or safety net), merge them into one clearer priority and use the slot for a genuinely distinct dimension.",
            "- HONOR PARKED WORRIES & OPTION DOWNSIDES FIRST: Make sure any major open worry, constraint, or option downside raised by the user is represented as its own clear priority rather than omitted.",
            "- Frame every priority positively so higher = better (e.g. 'Financial Safety' or 'Career Viability' instead of 'Cost' or 'Risk').",
            "- Keep names short and clear (2–4 words, no MBA jargon) and descriptions to one concrete sentence explaining what scoring 5/5 looks like.",
            "- Set weight 2–5 based on how central the priority seems from their notes/options; set is_dealbreaker=true only for a clear hard non-negotiable floor.",
        ]
        if existing_names:
            lines.append(
                "- Do NOT repeat or overlap with priorities already listed: "
                + ", ".join(sorted(str(c.get("name") or "") for c in existing))
            )

        lines.append("")
        lines.append(f"Decision: {bundle.get('title') or ''}")
        if bundle.get("core_question") and bundle["core_question"] != bundle.get("title"):
            lines.append(f"Question: {bundle['core_question']}")
        if bundle.get("brain_dump"):
            lines.append(f"User notes:\n{str(bundle['brain_dump'])[:2500]}")
        if options:
            lines.append("Options being considered:")
            for idx, opt in enumerate(options[:12], 1):
                entry = f"{idx}. {opt['title']}"
                if opt.get("summary"):
                    entry += f" ({opt['summary']})"
                if opt.get("pros"):
                    entry += f" | Upsides: {'; '.join(opt['pros'])}"
                if opt.get("cons"):
                    entry += f" | Downsides/worries: {'; '.join(opt['cons'])}"
                lines.append(entry)
        if parked:
            lines.append("Open worries, unknowns, and constraints the user parked:")
            for p in parked[:8]:
                kind = str(p.get("kind") or "worry").capitalize()
                lines.append(f"- [{kind}] {p['text']}")

        parsed, usage = _call_gemini_json(
            self.settings,
            prompt="\n".join(lines),
            schema=PRIORITIES_RESPONSE_SCHEMA,
            model=self.model,
            thinking_level=self.thinking_level,
            timeout_seconds=self.timeout_seconds,
            temperature=0.6,
        )
        if parsed:
            normalized = _normalize_priorities(
                parsed.get("priorities"),
                existing_names=existing_names,
                limit=target_count,
            )
            if normalized:
                return normalized, "gemini", usage
        return _fallback_priorities(bundle, existing_names=existing_names)[:target_count], "fallback", {}

    def generate_scores(
        self,
        bundle: dict[str, Any],
        *,
        only_missing: bool = False,
    ) -> tuple[list[dict[str, Any]], str, dict[str, int]]:
        active_opts = [o for o in (bundle.get("options") or []) if o.get("status", "active") == "active"]
        criteria = bundle.get("criteria") or []
        if not active_opts or not criteria:
            return [], "fallback", {}

        existing_pairs = {
            (str(s.get("option_id") or ""), str(s.get("criterion_id") or ""))
            for s in (bundle.get("scores") or [])
        }
        target_pairs = [
            (o["id"], c["id"])
            for o in active_opts
            for c in criteria
            if (not only_missing) or (o["id"], c["id"]) not in existing_pairs
        ]
        if not target_pairs:
            return [], "noop", {}
        target_pair_set = set(target_pairs)

        needed_opt_ids = {oid for oid, _ in target_pairs}
        needed_crit_ids = {cid for _, cid in target_pairs}
        target_opts = [o for o in active_opts if o["id"] in needed_opt_ids]
        target_crits = [c for c in criteria if c["id"] in needed_crit_ids]

        lines = [
            f"Draft tentative 1-5 scores for EVERY ONE of the {len(target_pairs)} required (option, priority) pairs below so the user can react and tweak instead of starting from blank.",
            "1 = weak/poor fit, 3 = mixed/okay, 5 = strong fit. Be realistic and differentiate options where trade-offs exist.",
            f"IMPORTANT: You MUST return exactly {len(target_pairs)} items in the scores array — do NOT omit any option or priority.",
            f"Decision: {bundle.get('title') or ''}",
        ]
        if bundle.get("brain_dump"):
            lines.append(f"Notes:\n{str(bundle['brain_dump'])[:2000]}")
        lines.append("Options:")
        for o in target_opts:
            entry = f"- option_id={o['id']}: {o['title']}" + (f" ({o['summary']})" if o.get("summary") else "")
            if o.get("pros"):
                entry += f" | User upsides: {'; '.join(o['pros'])}"
            if o.get("cons"):
                entry += f" | User downsides/worries: {'; '.join(o['cons'])}"
            lines.append(entry)
        lines.append("Priorities:")
        for c in target_crits:
            lines.append(
                f"- criterion_id={c['id']}: {c['name']} (weight {c['weight']}/5)"
                + (f" — {c['description']}" if c.get("description") else "")
            )
        if only_missing and len(target_pairs) < len(active_opts) * len(criteria):
            lines.append("Required pairs to score:")
            for oid, cid in target_pairs:
                lines.append(f"- ({oid}, {cid})")

        parsed, usage = _call_gemini_json(
            self.settings,
            prompt="\n".join(lines),
            schema=SCORES_RESPONSE_SCHEMA,
            model=self.model,
            thinking_level=self.thinking_level,
            timeout_seconds=max(self.timeout_seconds, 75.0),
            temperature=1.0,
        )
        if parsed and isinstance(parsed.get("scores"), list):
            out: list[dict[str, Any]] = []
            seen: set[tuple[str, str]] = set()
            for item in parsed["scores"]:
                if not isinstance(item, dict):
                    continue
                oid = str(item.get("option_id") or "").strip().removeprefix("option_id=").strip()
                cid = str(item.get("criterion_id") or "").strip().removeprefix("criterion_id=").strip()
                if (oid, cid) not in target_pair_set or (oid, cid) in seen:
                    continue
                seen.add((oid, cid))
                try:
                    sc = max(1, min(5, int(item.get("score") or 3)))
                except (TypeError, ValueError):
                    sc = 3
                if bundle.get("mode") == "quick":
                    sc = 1 if sc <= 2 else (5 if sc >= 4 else 3)
                out.append({"option_id": oid, "criterion_id": cid, "score": sc, "note": str(item.get("note") or "").strip()[:200]})
            if out:
                # Guarantee 100% coverage even if the model omits an edge pair
                for oid, cid in target_pairs:
                    if (oid, cid) not in seen:
                        out.append(
                            {
                                "option_id": oid,
                                "criterion_id": cid,
                                "score": 3,
                                "note": "Neutral starting point — adjust if needed",
                            }
                        )
                return out, "gemini", usage

        fallback = [
            {"option_id": oid, "criterion_id": cid, "score": 3, "note": "Starting neutral baseline"}
            for oid, cid in target_pairs
        ]
        return fallback, "fallback", {}

    def generate_commit_draft(
        self,
        bundle: dict[str, Any],
        *,
        chosen_option_id: str = "",
    ) -> tuple[dict[str, str], str, dict[str, int]]:
        options = [o for o in (bundle.get("options") or []) if o.get("status", "active") == "active"] or (
            bundle.get("options") or []
        )
        chosen = next((o for o in options if o["id"] == chosen_option_id), None) or (options[0] if options else None)
        chosen_title = chosen["title"] if chosen else str(bundle.get("title") or "this choice")

        lines = [
            "Draft a calm, plain-English closing summary so the user can edit it and commit without staring at blank boxes.",
            f"Decision: {bundle.get('title') or ''}",
            f"Selected option: {chosen_title}",
        ]
        if bundle.get("brain_dump"):
            lines.append(f"Notes: {str(bundle['brain_dump'])[:1500]}")
        if bundle.get("criteria"):
            lines.append(
                "Top priorities: "
                + ", ".join(f"{c['name']} ({c['weight']}/5)" for c in sorted(bundle["criteria"], key=lambda x: -int(x["weight"]))[:5])
            )

        parsed, usage = _call_gemini_json(
            self.settings,
            prompt="\n".join(lines),
            schema=COMMIT_DRAFT_RESPONSE_SCHEMA,
            model=self.model,
            thinking_level=self.thinking_level,
            timeout_seconds=self.timeout_seconds,
            temperature=0.3,
        )
        if parsed and str(parsed.get("decision_reason") or "").strip():
            return (
                {
                    "decision_reason": str(parsed.get("decision_reason") or "").strip()[:800],
                    "first_step": str(parsed.get("first_step") or "").strip()[:300],
                    "pivot_trigger": str(parsed.get("pivot_trigger") or "").strip()[:300],
                },
                "gemini",
                usage,
            )
        return (
            {
                "decision_reason": f"Choosing '{chosen_title}' gives the clearest balance of my top priorities right now.",
                "first_step": "Spend 10 minutes writing down or scheduling the first concrete action.",
                "pivot_trigger": "Revisit and adjust if it still feels clearly wrong at my check-in date.",
            },
            "fallback",
            {},
        )
