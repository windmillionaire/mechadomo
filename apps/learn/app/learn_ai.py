"""Direct Gemini JSON pipelines for Learn: topic deals, structured lessons, deep-dives, cards, quizzes & illustrations."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import requests

from app.config import Settings
from app.domains import fallback_topic_picks
from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    ExtractionError,
    extract_structured_json,
)
from toolbox_core.sandbox import (
    build_docker_sandbox_args,
    normalize_usage,
    prepare_isolated_oauth_dir,
)

logger = logging.getLogger("learn.ai")

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

ADULT_VOICE = """Voice and audience rules (MANDATORY):
- Target audience is ALWAYS a sharp, college-educated adult reading for genuine curiosity.
- Never alter or downgrade the target audience, even when choosing a shorter length or tighter scope.
- Write peer-to-peer: crisp, concrete, intellectually substantive, and vivid — like a top-tier museum wall essay or longform explainer.
- Zero textbook clichés, zero condescension, zero filler ("Let's dive in!", "Fascinating question!", "In summary", exclamation marks, or pep talk).
- Anchor abstractions in concrete examples, historical actors, specific mechanisms, or visual mental models.
- Never invent fabricated citations, fake dates, or bogus statistics. Distinguish consensus fact from scholarly debate.
- Adapt the number of sections and length naturally to fit the subject — never pad a tight concept or rush a rich one.
- Math & notation: lessons, takeaways, quizzes, and flashcards render LaTeX natively via KaTeX — use `$...$` for inline math and `$$...$$` on its own line for display equations whenever notation clarifies a concept, and escape literal currency dollars as `\\$` when another `$` appears in the same paragraph."""

# ── Response Schemas ────────────────────────────────────────────────────────

TOPIC_DEAL_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "topics": {
            "type": "ARRAY",
            "description": "4 concrete, snack-sized topics within the requested domain — specific enough to wrap your head around as one coherent 'thing' (e.g. 'Mannerism', 'Noether's Theorem', 'The Bretton Woods System'), not vague mega-surveys.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING", "description": "Crisp specific topic title (2-6 words)."},
                    "hook": {"type": "STRING", "description": "One sharp, intriguing sentence explaining why this is worth knowing right now."},
                    "angle": {"type": "STRING", "description": "Short 2-3 word label for the lens (e.g., 'Art movement', 'Mental model', 'Turning point', 'Hidden mechanism')."},
                },
                "required": ["title", "hook", "angle"],
            },
        }
    },
    "required": ["topics"],
}

THREAD_ITEM_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING", "description": "Specific rabbit-hole topic worth its own lesson (2-6 words)."},
        "teaser": {"type": "STRING", "description": "Short 6-14 word teaser explaining the connection."},
        "domain_key": {"type": "STRING", "description": "Best-fitting domain key (e.g. history, art, science, biology, architecture, philosophy, music, economics, math, psychology, literature, tech, politics, film, earth, food, medicine, geography)."},
    },
    "required": ["title", "teaser", "domain_key"],
}

LESSON_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING", "description": "Canonical crisp topic title."},
        "subtitle": {"type": "STRING", "description": "Sharp 1-line framing subtitle (<= 18 words)."},
        "domain_key": {"type": "STRING", "description": "Best-fitting broad domain key."},
        "domain_name": {"type": "STRING", "description": "Human-readable broad domain name."},
        "hook": {"type": "STRING", "description": "2-3 gripping sentences that establish why this concept/event matters and what tension or puzzle sits at its core."},
        "sections": {
            "type": "ARRAY",
            "description": "3 to 5 scannable, intellectually substantive sections adapted naturally to the topic.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "heading": {"type": "STRING", "description": "Distinctive, concrete section heading."},
                    "body_md": {"type": "STRING", "description": "1-3 tight paragraphs (or crisp bullets where helpful) in clean Markdown. Concrete, vivid, college-educated adult level."},
                    "svg_markup": {"type": "STRING", "description": "Optional clean, minimalist inline <svg viewBox='0 0 640 300' ...> conceptual diagram ONLY when a spatial/structural diagram genuinely clarifies this section (e.g. composition grid, timeline, mechanism, tradeoff). Use currentColor and CSS variables var(--accent), var(--border), var(--muted), var(--surface-2). Otherwise empty string."},
                    "svg_caption": {"type": "STRING", "description": "Short caption if svg_markup is present, else empty string."},
                    "threads": {
                        "type": "ARRAY",
                        "description": "1-2 clickable rabbit-hole sub-topics naturally spinning out of this section.",
                        "items": THREAD_ITEM_SCHEMA,
                    },
                },
                "required": ["heading", "body_md", "svg_markup", "svg_caption", "threads"],
            },
        },
        "connections": {"type": "STRING", "description": "One tight paragraph explaining how this topic echoes in other fields or still shows up today."},
        "key_takeaways": {
            "type": "ARRAY",
            "description": "3-4 crisp mental-model takeaways worth retaining.",
            "items": {"type": "STRING"},
        },
        "threads": {
            "type": "ARRAY",
            "description": "3-4 juicy next rabbit holes spanning adjacent or surprising angles.",
            "items": THREAD_ITEM_SCHEMA,
        },
        "wikimedia_queries": {
            "type": "ARRAY",
            "description": "0 to 2 very specific Wikimedia Commons search queries ONLY if real public-domain paintings, historical photographs, architecture, organisms, or maps would enrich this topic (e.g. 'Parmigianino Madonna with the Long Neck', 'Notre Dame flying buttresses'). Empty array for abstract concepts.",
            "items": {"type": "STRING"},
        },
    },
    "required": [
        "title",
        "subtitle",
        "domain_key",
        "domain_name",
        "hook",
        "sections",
        "connections",
        "key_takeaways",
        "threads",
        "wikimedia_queries",
    ],
}

DEEPEN_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "sections": {
            "type": "ARRAY",
            "description": "2 to 3 deeper, more rigorous sections exploring underlying mechanisms, scholarly debates, primary-source nuance, or edge cases without repeating the existing lesson.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "heading": {"type": "STRING"},
                    "body_md": {"type": "STRING"},
                    "svg_markup": {"type": "STRING"},
                    "svg_caption": {"type": "STRING"},
                    "threads": {"type": "ARRAY", "items": THREAD_ITEM_SCHEMA},
                },
                "required": ["heading", "body_md", "svg_markup", "svg_caption", "threads"],
            },
        },
        "extra_takeaways": {"type": "ARRAY", "items": {"type": "STRING"}},
        "extra_threads": {"type": "ARRAY", "items": THREAD_ITEM_SCHEMA},
    },
    "required": ["sections", "extra_takeaways", "extra_threads"],
}

EXPANSION_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING", "description": "Crisp 3-7 word heading for this inline zoom-in."},
        "body_md": {"type": "STRING", "description": "1-2 tight, rich paragraphs (plus optional crisp bullet points) zooming deeper into the mechanics, story, or nuance of this specific section."},
        "threads": {
            "type": "ARRAY",
            "description": "2-3 clickable rabbit-hole threads spinning off from this zoom-in.",
            "items": THREAD_ITEM_SCHEMA,
        },
    },
    "required": ["title", "body_md", "threads"],
}

CARD_DRAFT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "front": {"type": "STRING", "description": "A sharp, unambiguous active-recall prompt or conceptual question (<= 24 words) that tests genuine understanding rather than trivial trivia."},
        "back": {"type": "STRING", "description": "Crisp, memorable answer (1-3 sentences max) that nails the core mechanism or distinguishing feature."},
        "hint": {"type": "STRING", "description": "Optional short memory cue/trigger (<= 10 words) or empty string."},
    },
    "required": ["front", "back", "hint"],
}

LESSON_CARDS_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "cards": {
            "type": "ARRAY",
            "description": "3 to 5 distinct, high-retention spaced-repetition flashcards covering the most important concepts and any expanded notes from the lesson.",
            "items": CARD_DRAFT_SCHEMA,
        }
    },
    "required": ["cards"],
}

QUIZ_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "questions": {
            "type": "ARRAY",
            "description": "4 questions total: 3 conceptual/scenario multiple-choice questions ('mc') + 1 concise active-recall synthesis question ('short').",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "id": {"type": "STRING", "description": "q1, q2, q3, q4"},
                    "type": {"type": "STRING", "enum": ["mc", "short"]},
                    "prompt": {"type": "STRING", "description": "Sharp, non-trivial question testing genuine grasp of the lesson."},
                    "options": {
                        "type": "ARRAY",
                        "description": "4 plausible options for 'mc' questions; empty array for 'short'.",
                        "items": {"type": "STRING"},
                    },
                    "correct_index": {"type": "INTEGER", "description": "0-based index of the correct option for 'mc'; -1 for 'short'."},
                    "explanation": {"type": "STRING", "description": "1-2 sentence explanation of why the answer holds (also used as reference takeaway for 'short')."},
                    "card_front": {"type": "STRING", "description": "Ready-to-save flashcard front distilled from this question."},
                    "card_back": {"type": "STRING", "description": "Ready-to-save flashcard back distilled from this question."},
                },
                "required": ["id", "type", "prompt", "options", "correct_index", "explanation", "card_front", "card_back"],
            },
        }
    },
    "required": ["questions"],
}

SHORT_GRADE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "verdict": {"type": "STRING", "enum": ["strong", "partial", "missed"]},
        "feedback": {"type": "STRING", "description": "1-2 crisp sentences reacting directly to what the reader got right and any key nuance missed."},
        "ideal_takeaway": {"type": "STRING", "description": "One tight synthesis sentence."},
    },
    "required": ["verdict", "feedback", "ideal_takeaway"],
}


# ── SVG Sanitizer (Defense in Depth) ────────────────────────────────────────

_ALLOWED_SVG_TAGS = frozenset(
    {
        "svg",
        "g",
        "path",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "text",
        "tspan",
        "defs",
        "marker",
        "title",
        "desc",
        "lineargradient",
        "radialgradient",
        "stop",
        "clippath",
    }
)
_ALLOWED_SVG_ATTRS = frozenset(
    {
        "viewbox",
        "width",
        "height",
        "xmlns",
        "role",
        "aria-label",
        "x",
        "y",
        "x1",
        "y1",
        "x2",
        "y2",
        "cx",
        "cy",
        "r",
        "rx",
        "ry",
        "d",
        "points",
        "fill",
        "fill-opacity",
        "stroke",
        "stroke-width",
        "stroke-dasharray",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-opacity",
        "opacity",
        "transform",
        "font-size",
        "font-weight",
        "font-family",
        "text-anchor",
        "dominant-baseline",
        "dx",
        "dy",
        "id",
        "offset",
        "stop-color",
        "stop-opacity",
        "markerwidth",
        "markerheight",
        "refx",
        "refy",
        "orient",
        "marker-end",
        "marker-start",
        "clip-path",
        "preserveaspectratio",
    }
)
_DANGEROUS_VAL_RE = re.compile(r"(javascript:|data:|vbscript:|expression\(|url\(\s*['\"]?https?:)", re.IGNORECASE)
_SVG_FENCE_RE = re.compile(r"^```(?:svg|xml|html)?\s*|\s*```$", re.IGNORECASE)


def sanitize_svg(raw: str | None) -> str:
    """Strictly allowlist-sanitize an inline SVG diagram so untrusted markup cannot run scripts or fetch external URLs."""
    text = _SVG_FENCE_RE.sub("", (raw or "").strip()).strip()
    if not text or "<svg" not in text.lower():
        return ""
    start = text.lower().find("<svg")
    end = text.lower().rfind("</svg>")
    if start < 0 or end < 0:
        return ""
    candidate = text[start : end + 6]
    if len(candidate) > 35_000:
        return ""
    try:
        root = ET.fromstring(candidate)
    except ET.ParseError:
        return ""

    def _local_name(tag: str) -> str:
        if "}" in tag:
            return tag.rsplit("}", 1)[1].lower()
        return tag.lower()

    if _local_name(root.tag) != "svg":
        return ""

    def _clean(elem: ET.Element) -> ET.Element | None:
        tag_name = _local_name(elem.tag)
        if tag_name not in _ALLOWED_SVG_TAGS:
            return None
        new_el = ET.Element(tag_name)
        new_el.text = elem.text
        new_el.tail = elem.tail
        for k, v in elem.attrib.items():
            attr_name = _local_name(k)
            if attr_name.startswith("on") or attr_name not in _ALLOWED_SVG_ATTRS:
                continue
            val = str(v or "").strip()
            if _DANGEROUS_VAL_RE.search(val):
                continue
            # Restore canonical camelCase for key SVG attrs
            canonical = {
                "viewbox": "viewBox",
                "markerwidth": "markerWidth",
                "markerheight": "markerHeight",
                "refx": "refX",
                "refy": "refY",
                "preserveaspectratio": "preserveAspectRatio",
            }.get(attr_name, attr_name)
            new_el.set(canonical, val)
        for child in list(elem):
            cleaned = _clean(child)
            if cleaned is not None:
                new_el.append(cleaned)
        return new_el

    cleaned_root = _clean(root)
    if cleaned_root is None:
        return ""
    if "viewBox" not in cleaned_root.attrib:
        cleaned_root.set("viewBox", "0 0 640 300")
    cleaned_root.set("xmlns", "http://www.w3.org/2000/svg")
    # Remove fixed pixel width/height so CSS scales responsively
    cleaned_root.attrib.pop("width", None)
    cleaned_root.attrib.pop("height", None)
    return ET.tostring(cleaned_root, encoding="unicode")


# ── Low-Level Gemini Helpers ────────────────────────────────────────────────


def _extract_usage(data: dict[str, Any]) -> dict[str, int]:
    meta = data.get("usageMetadata") or {}
    in_tok = int(meta.get("promptTokenCount") or 0)
    out_tok = int(meta.get("candidatesTokenCount") or 0)
    cached_tok = int(meta.get("cachedContentTokenCount") or 0)
    tot_tok = int(meta.get("totalTokenCount") or (in_tok + out_tok))
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_tokens": cached_tok,
        "total_tokens": tot_tok,
    }


def _strip_json_fences(raw: str) -> str:
    txt = (raw or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    return txt.strip()


def _extract_json_dict(raw: str) -> dict[str, Any] | None:
    """Parse a JSON object from raw model output, tolerating code fences or stray wrapper prose."""
    cleaned = _strip_json_fences(raw)
    if not cleaned:
        return None
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    first = cleaned.find("{")
    last = cleaned.rfind("}")
    if 0 <= first < last:
        try:
            parsed = json.loads(cleaned[first : last + 1])
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return None


def _to_json_schema(obj: Any) -> Any:
    """Convert Gemini OpenAPI-style uppercase types into standard JSON Schema lowercase types."""
    if isinstance(obj, dict):
        return {
            k: (v.lower() if k == "type" and isinstance(v, str) else _to_json_schema(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_to_json_schema(item) for item in obj]
    return obj


def _resolve_agy_model(base_model: str, *, tier: str = "medium") -> str:
    clean = (base_model or "gemini-helium").strip()
    if clean.endswith(("-low", "-medium", "-high", "-xhigh")):
        return clean
    return f"{clean}-{tier.lower()}"


def _has_admin_oauth_creds(admin_gemini_dir: Path) -> bool:
    src = Path(admin_gemini_dir).expanduser()
    return (
        (src / "oauth_creds.json").is_file()
        or (src / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
        or (src / "antigravity-cli" / "antigravity-oauth-token-unified-session").is_file()
    )


def call_agy_json(
    settings: Settings,
    *,
    user_id: str,
    model: str,
    system_instruction: str,
    user_prompt: str,
    response_schema: dict[str, Any],
    tier: str = "medium",
    timeout: int = 150,
) -> tuple[dict[str, Any] | None, dict[str, int], str]:
    """Run a sandboxed one-shot Docker `agy` call using admin subscription OAuth for structured JSON."""
    agy_model = _resolve_agy_model(model, tier=tier)
    if settings.admin_auth_mode == "api_key" or not _has_admin_oauth_creds(settings.admin_gemini_dir):
        return None, {}, agy_model

    schema_json = json.dumps(_to_json_schema(response_schema), separators=(",", ":"))
    full_prompt = (
        f"{system_instruction.strip()}\n\n"
        f"{user_prompt.strip()}\n\n"
        "IMPORTANT: Do NOT call any tools, do NOT read or write files, and do NOT browse the web. "
        "Respond immediately with ONLY a single raw JSON object (no markdown fences, no commentary) "
        f"conforming strictly to this JSON schema:\n{schema_json}"
    )

    state_parent = settings.users_dir / (user_id or "_admin") / "gemini-state"
    state_parent.mkdir(parents=True, exist_ok=True)
    tmp_root = Path(tempfile.mkdtemp(prefix="agy-json-", dir=str(state_parent)))
    container_name = f"app-run-learn-json-{os.getpid()}-{int(time.time() * 1000) % 100000}"
    try:
        oauth_dir = tmp_root / "oauth"
        ws_dir = tmp_root / "ws"
        ws_dir.mkdir(parents=True, exist_ok=True)
        prepare_isolated_oauth_dir(settings.admin_gemini_dir, oauth_dir)

        agy_settings = json.dumps({"showThinking": False, "disableSlashCommands": True})
        cmd = build_docker_sandbox_args(
            container_name=container_name,
            image=settings.agent_image,
            network=settings.sandbox_network,
            memory="2g",
            cpus="1.5",
            pids_limit=256,
            mounts=[
                (ws_dir, "/workspace"),
                (oauth_dir, "/home/student/.gemini"),
            ],
        )
        cmd.extend(
            [
                "agy",
                "-p",
                full_prompt,
                "--model",
                agy_model,
                "--output-format",
                "stream-json",
                "--dangerously-skip-permissions",
                "--disable-slash-commands",
                "--print-timeout",
                "3m",
                "--settings",
                agy_settings,
            ]
        )

        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        accumulated: list[str] = []
        final_response = ""
        usage_out: dict[str, int] = {}
        resolved_model = agy_model
        for raw_line in (res.stdout or "").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            kind = str(ev.get("event") or "").lower()
            if kind == "init":
                init_model = (ev.get("init") or {}).get("model")
                if init_model:
                    resolved_model = str(init_model)
            elif kind == "step_update":
                su = ev.get("step_update") or {}
                if str(su.get("step_type") or "").lower() == "agent_response" and su.get("text_delta"):
                    accumulated.append(str(su["text_delta"]))
            elif kind == "result":
                payload = ev.get("result") or {}
                if isinstance(payload.get("response"), str) and payload["response"]:
                    final_response = payload["response"]
                raw_usage = payload.get("usage")
                if isinstance(raw_usage, dict):
                    norm = normalize_usage(raw_usage)
                    norm["total_tokens"] = int(
                        raw_usage.get("total_tokens")
                        or (norm["input_tokens"] + norm["output_tokens"])
                    )
                    usage_out = norm

        text = final_response or "".join(accumulated)
        parsed = _extract_json_dict(text)
        if parsed is not None:
            return parsed, usage_out, resolved_model
        logger.warning(
            "agy structured JSON call returned unparseable output (rc=%s, model=%s): %s",
            res.returncode,
            resolved_model,
            (res.stderr or text or "")[:240],
        )
        return None, usage_out, resolved_model
    except (subprocess.SubprocessError, OSError) as exc:
        logger.warning("agy structured JSON call failed on %s: %s", agy_model, exc)
        return None, {}, agy_model
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def call_gemini_json(
    settings: Settings,
    *,
    model: str,
    system_instruction: str,
    user_prompt: str,
    response_schema: dict[str, Any],
    thinking_level: str = "",
    temperature: float = 0.7,
    timeout: int = 75,
) -> tuple[dict[str, Any] | None, dict[str, int], str]:
    """Call Gemini REST API requesting strict JSON; returns (parsed_dict_or_None, usage, model_used)."""
    api_key = (settings.gemini_api_key or "").strip()
    if not api_key:
        return None, {}, ""

    gen_cfg: dict[str, Any] = {
        "temperature": temperature,
        "responseMimeType": "application/json",
        "responseSchema": response_schema,
    }
    low_model = model.lower()
    if thinking_level and ("helium" in low_model or "neon" in low_model or "2.5" in low_model):
        gen_cfg["thinkingConfig"] = {"thinkingLevel": thinking_level.upper()}

    payload = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": gen_cfg,
    }
    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    try:
        resp = requests.post(
            url,
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            json=payload,
            timeout=timeout,
        )
        if resp.status_code == 400 and "thinkingConfig" in gen_cfg and "thinking" in resp.text.lower():
            gen_cfg.pop("thinkingConfig", None)
            resp = requests.post(
                url,
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                json=payload,
                timeout=timeout,
            )
        if resp.status_code >= 400:
            logger.warning("Gemini JSON call failed (%s) on %s: %s", resp.status_code, model, resp.text[:300])
            return None, {}, model
        data = resp.json()
        usage = _extract_usage(data)
        candidates = data.get("candidates") or []
        if not candidates:
            return None, usage, model
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(str(p.get("text") or "") for p in parts if not p.get("thought"))
        parsed = json.loads(_strip_json_fences(text))
        if isinstance(parsed, dict):
            return parsed, usage, model
        return None, usage, model
    except (requests.RequestException, ValueError, KeyError) as exc:
        logger.warning("Gemini JSON call error on %s: %s", model, exc)
        return None, {}, model


# ── High-Level Learn AI Pipelines ───────────────────────────────────────────


def _clean_threads(raw_threads: Any, default_domain: str = "general") -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    if not isinstance(raw_threads, list):
        return out
    for item in raw_threads:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:120]
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        out.append(
            {
                "title": title,
                "teaser": str(item.get("teaser") or "").strip()[:180],
                "domain_key": str(item.get("domain_key") or default_domain).strip().lower() or default_domain,
            }
        )
    return out[:6]


def deal_topics(
    settings: Settings,
    *,
    domain: dict[str, Any],
    explored_titles: list[str] | None = None,
    count: int = 4,
) -> tuple[list[dict[str, str]], dict[str, int], str]:
    """Ask Helium to pitch 3-4 concrete, snack-sized topics in a broad domain."""
    domain_key = str(domain.get("key") or "general")
    domain_name = str(domain.get("name") or "General Knowledge")
    explored = [t.strip() for t in (explored_titles or []) if t.strip()][:50]

    avoid_block = (
        "\nAlready explored by this reader (DO NOT repeat or closely duplicate these):\n- "
        + "\n- ".join(explored)
        if explored
        else ""
    )
    prompt = (
        f"Broad domain: {domain_name} ({domain.get('blurb') or ''})\n"
        f"Pick {count} distinct, concrete, snack-sized topics inside this domain that a curious "
        "college-educated adult can wrap their mind around as one memorable 'thing' — e.g., a distinct "
        "movement, theorem, turning point, mechanism, technique, or intellectual puzzle.\n"
        "Mix well-known cornerstones with at least 1-2 surprising, lesser-known gems. "
        "Avoid overly broad textbook chapters like 'Ancient Rome' or 'Quantum Mechanics'."
        f"{avoid_block}"
    )
    parsed, usage, model_used = call_gemini_json(
        settings,
        model=settings.fast_model,
        system_instruction=ADULT_VOICE,
        user_prompt=prompt,
        response_schema=TOPIC_DEAL_SCHEMA,
        thinking_level="MEDIUM",
        temperature=0.95,
        timeout=35,
    )
    if parsed and isinstance(parsed.get("topics"), list) and parsed["topics"]:
        seen = {t.lower() for t in explored}
        picks: list[dict[str, str]] = []
        for item in parsed["topics"]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()[:120]
            hook = str(item.get("hook") or "").strip()[:240]
            angle = str(item.get("angle") or "Concept").strip()[:40]
            if not title or title.lower() in seen:
                continue
            seen.add(title.lower())
            picks.append(
                {
                    "title": title,
                    "hook": hook,
                    "angle": angle,
                    "domain_key": domain_key,
                    "domain_name": domain_name,
                }
            )
        if picks:
            return picks[:count], usage, model_used

    return (
        fallback_topic_picks(domain, explored_titles=set(explored), count=count),
        usage,
        "fallback",
    )


def generate_lesson(
    settings: Settings,
    *,
    topic: str,
    domain_key: str = "general",
    domain_name: str = "General",
    parent_context: str = "",
    deep: bool = False,
    fast_mode: bool = False,
    use_admin_subscription: bool = False,
    user_id: str = "",
) -> tuple[dict[str, Any], dict[str, int], str, str]:
    """Generate a structured, topic-adaptive adult lesson (with optional inline SVG & Wikimedia cues)."""
    model = settings.fast_model if fast_mode else settings.lesson_model
    thinking = "MEDIUM"
    depth_instruction = (
        "Go noticeably deeper than an overview: include key mechanisms, historiography or competing schools of thought, concrete primary examples, and subtle edge cases."
        if deep
        else "Keep it crisp, vivid, and snackable (~3-5 minute read) while still intellectually substantive."
    )
    parent_block = (
        f"\nRabbit-hole context: the reader branched here from '{parent_context}'. "
        "Acknowledge the thread smoothly without over-explaining the parent topic."
        if parent_context
        else ""
    )
    prompt = (
        f"Topic to explain: {topic.strip()}\n"
        f"Suggested broad domain: {domain_name} (key: {domain_key})\n"
        f"{depth_instruction}{parent_block}\n\n"
        "Guidelines:\n"
        "- Choose the natural section structure and length for this specific topic (typically 3-5 sections).\n"
        "- Keep each section tight and scannable for comfortable reading on a phone as well as desktop.\n"
        "- Include an inline SVG diagram (`svg_markup`) in at most ONE section ONLY if a crisp schematic/layout/timeline genuinely makes the concept click (use clean geometric shapes, legible 12-14px sans labels, viewBox='0 0 640 300', colors using currentColor / var(--accent) / var(--muted) / var(--border)). Otherwise leave `svg_markup` empty.\n"
        "- Populate `wikimedia_queries` with 1-2 exact, specific Wikimedia Commons search queries ONLY when real-world paintings, historical photos, architecture, artifacts, or species meaningfully illustrate the topic."
    )
    parsed: dict[str, Any] | None = None
    usage: dict[str, int] = {}
    model_used = ""
    auth_mode = "api_key"

    if use_admin_subscription and settings.admin_auth_mode != "api_key":
        parsed, usage, model_used = call_agy_json(
            settings,
            user_id=user_id,
            model=model,
            system_instruction=ADULT_VOICE,
            user_prompt=prompt,
            response_schema=LESSON_SCHEMA,
            tier="medium",
            timeout=150,
        )
        if parsed and isinstance(parsed.get("sections"), list) and parsed["sections"]:
            auth_mode = "subscription"
        else:
            parsed = None

    if parsed is None:
        parsed, usage, model_used = call_gemini_json(
            settings,
            model=model,
            system_instruction=ADULT_VOICE,
            user_prompt=prompt,
            response_schema=LESSON_SCHEMA,
            thinking_level=thinking,
            temperature=0.65,
            timeout=90,
        )
        auth_mode = "api_key"

    if parsed and isinstance(parsed.get("sections"), list) and parsed["sections"]:
        clean_sections: list[dict[str, Any]] = []
        for idx, sec in enumerate(parsed["sections"][:7]):
            if not isinstance(sec, dict):
                continue
            body = str(sec.get("body_md") or "").strip()
            if not body:
                continue
            svg = sanitize_svg(str(sec.get("svg_markup") or ""))
            clean_sections.append(
                {
                    "heading": str(sec.get("heading") or f"Part {idx + 1}").strip()[:160],
                    "body_md": body,
                    "svg_markup": svg,
                    "svg_caption": str(sec.get("svg_caption") or "").strip()[:240] if svg else "",
                    "threads": _clean_threads(sec.get("threads"), domain_key)[:3],
                }
            )
        if clean_sections:
            d_key = str(parsed.get("domain_key") or domain_key).strip().lower() or domain_key
            d_name = str(parsed.get("domain_name") or domain_name).strip() or domain_name
            wiki_q = [
                str(q).strip()[:120]
                for q in (parsed.get("wikimedia_queries") or [])
                if str(q).strip()
            ][:2]
            return (
                {
                    "title": str(parsed.get("title") or topic).strip()[:180],
                    "subtitle": str(parsed.get("subtitle") or "").strip()[:240],
                    "domain_key": d_key,
                    "domain_name": d_name,
                    "hook": str(parsed.get("hook") or "").strip(),
                    "sections": clean_sections,
                    "connections": str(parsed.get("connections") or "").strip(),
                    "key_takeaways": [
                        str(t).strip()[:240]
                        for t in (parsed.get("key_takeaways") or [])
                        if str(t).strip()
                    ][:5],
                    "threads": _clean_threads(parsed.get("threads"), d_key)[:5],
                    "wikimedia_queries": wiki_q,
                },
                usage,
                model_used,
                auth_mode,
            )

    # Clean deterministic fallback when offline / no API key configured
    clean_topic = topic.strip() or "Curiosity Topic"
    fallback = {
        "title": clean_topic,
        "subtitle": f"A focused mental model inside {domain_name}",
        "domain_key": domain_key,
        "domain_name": domain_name,
        "hook": (
            f"{clean_topic} sits at an interesting crossroads in {domain_name.lower()}. "
            "Configure GEMINI_API_KEY to generate full live lessons, deep-dives, and quizzes."
        ),
        "sections": [
            {
                "heading": "Core Idea",
                "body_md": (
                    f"**{clean_topic}** can be understood by isolating the central tension or mechanism "
                    "that separates it from neighboring ideas."
                ),
                "svg_markup": "",
                "svg_caption": "",
                "threads": [
                    {
                        "title": f"Origins of {clean_topic}",
                        "teaser": "Trace the earliest historical roots behind the idea.",
                        "domain_key": domain_key,
                    }
                ],
            },
            {
                "heading": "Why It Matters",
                "body_md": (
                    "Once you recognize the underlying pattern, you start spotting its fingerprints "
                    "across adjacent fields and contemporary debates."
                ),
                "svg_markup": "",
                "svg_caption": "",
                "threads": [],
            },
        ],
        "connections": f"Connects broader patterns in {domain_name} to adjacent disciplines.",
        "key_takeaways": [
            f"Identify the defining mechanism behind {clean_topic}.",
            "Connect concrete examples back to the broader structural shift.",
        ],
        "threads": [
            {
                "title": f"Counterarguments to {clean_topic}",
                "teaser": "Where critics pushed back and what came next.",
                "domain_key": domain_key,
            }
        ],
        "wikimedia_queries": [],
    }
    return fallback, usage, "fallback", "api_key"


def deepen_lesson(
    settings: Settings,
    *,
    lesson_bundle: dict[str, Any],
    fast_mode: bool = False,
    use_admin_subscription: bool = False,
    user_id: str = "",
) -> tuple[dict[str, Any], dict[str, int], str, str]:
    """Generate 2-3 additional rigorous sections for '+ More in depth'."""
    model = settings.fast_model if fast_mode else settings.lesson_model
    existing_headings = [s["heading"] for s in lesson_bundle.get("sections", [])]
    summary_text = "\n".join(
        f"- {s['heading']}: {s['body_md'][:260]}" for s in lesson_bundle.get("sections", [])[:8]
    )
    prompt = (
        f"Lesson title: {lesson_bundle['title']} ({lesson_bundle['domain_name']})\n"
        f"Existing sections already read:\n{summary_text}\n\n"
        "The reader clicked '+ More in depth'. Add 2-3 genuinely deeper sections that go beyond the "
        "overview: e.g., primary mechanisms, historiographical or theoretical debates, edge cases, "
        "counterintuitive consequences, or technical/structural detail. Do NOT repeat points already "
        f"covered in {', '.join(existing_headings)}."
    )
    parsed: dict[str, Any] | None = None
    usage: dict[str, int] = {}
    model_used = ""
    auth_mode = "api_key"

    if use_admin_subscription and settings.admin_auth_mode != "api_key":
        parsed, usage, model_used = call_agy_json(
            settings,
            user_id=user_id,
            model=model,
            system_instruction=ADULT_VOICE,
            user_prompt=prompt,
            response_schema=DEEPEN_SCHEMA,
            tier="medium",
            timeout=150,
        )
        if parsed and isinstance(parsed.get("sections"), list) and parsed["sections"]:
            auth_mode = "subscription"
        else:
            parsed = None

    if parsed is None:
        parsed, usage, model_used = call_gemini_json(
            settings,
            model=model,
            system_instruction=ADULT_VOICE,
            user_prompt=prompt,
            response_schema=DEEPEN_SCHEMA,
            thinking_level="MEDIUM",
            temperature=0.6,
            timeout=90,
        )
        auth_mode = "api_key"

    if parsed and isinstance(parsed.get("sections"), list) and parsed["sections"]:
        clean_sections: list[dict[str, Any]] = []
        for idx, sec in enumerate(parsed["sections"][:4]):
            if not isinstance(sec, dict):
                continue
            body = str(sec.get("body_md") or "").strip()
            if not body:
                continue
            svg = sanitize_svg(str(sec.get("svg_markup") or ""))
            clean_sections.append(
                {
                    "heading": str(sec.get("heading") or f"Deeper Angle {idx + 1}").strip()[:160],
                    "body_md": body,
                    "svg_markup": svg,
                    "svg_caption": str(sec.get("svg_caption") or "").strip()[:240] if svg else "",
                    "threads": _clean_threads(sec.get("threads"), lesson_bundle["domain_key"])[:3],
                }
            )
        if clean_sections:
            return (
                {
                    "sections": clean_sections,
                    "extra_takeaways": [
                        str(t).strip()[:240]
                        for t in (parsed.get("extra_takeaways") or [])
                        if str(t).strip()
                    ][:4],
                    "extra_threads": _clean_threads(
                        parsed.get("extra_threads"), lesson_bundle["domain_key"]
                    )[:4],
                },
                usage,
                model_used,
                auth_mode,
            )

    return (
        {
            "sections": [
                {
                    "heading": f"Nuances & Debates in {lesson_bundle['title']}",
                    "body_md": (
                        "A deeper layer examines the primary tensions, boundary conditions, and competing "
                        "interpretations that experts still argue over."
                    ),
                    "svg_markup": "",
                    "svg_caption": "",
                    "threads": [],
                }
            ],
            "extra_takeaways": [],
            "extra_threads": [],
        },
        usage,
        "fallback",
        "api_key",
    )


def expand_section(
    settings: Settings,
    *,
    lesson_bundle: dict[str, Any],
    section: dict[str, Any],
    focus: str = "",
    fast_mode: bool = False,
) -> tuple[dict[str, Any], dict[str, int], str]:
    """Inline 'Expand on this' zoom-in on a specific lesson section."""
    model = settings.fast_model if fast_mode else settings.lesson_model
    existing_threads = [t.get("title", "") for t in section.get("threads", []) if t.get("title")]
    avoid_threads = (
        f"\nAlready listed as related topics for this section (suggest different ones): {', '.join(existing_threads)}"
        if existing_threads
        else ""
    )
    focus_line = f"\nSpecific reader question/focus: {focus.strip()}" if focus.strip() else ""
    prompt = (
        f"Lesson: {lesson_bundle['title']} ({lesson_bundle['domain_name']})\n"
        f"Section heading: {section['heading']}\n"
        f"Section text:\n{section['body_md']}\n"
        f"{focus_line}{avoid_threads}\n\n"
        "The reader clicked 'Expand on this'. Give a tight, illuminating 1-2 paragraph continuation that unpacks "
        "a concrete example, underlying mechanism, or surprising consequence of this section, plus 1-2 additional "
        "related topics (each with a concise one-line teaser) that could become standalone lessons."
    )
    parsed, usage, model_used = call_gemini_json(
        settings,
        model=model,
        system_instruction=ADULT_VOICE,
        user_prompt=prompt,
        response_schema=EXPANSION_SCHEMA,
        thinking_level="MEDIUM",
        temperature=0.7,
        timeout=60,
    )
    if parsed and str(parsed.get("body_md") or "").strip():
        return (
            {
                "title": str(parsed.get("title") or f"Closer look: {section['heading']}").strip()[:160],
                "body_md": str(parsed.get("body_md") or "").strip(),
                "threads": _clean_threads(parsed.get("threads"), lesson_bundle["domain_key"])[:3],
            },
            usage,
            model_used,
        )

    return (
        {
            "title": f"Closer look: {section['heading']}",
            "body_md": (
                f"Zooming into **{section['heading']}** highlights the specific historical and conceptual "
                f"mechanics driving {lesson_bundle['title']}."
            ),
            "threads": [
                {
                    "title": f"{section['heading']} in detail",
                    "teaser": "Spin this thread off into its own dedicated lesson.",
                    "domain_key": lesson_bundle["domain_key"],
                }
            ],
        },
        usage,
        "fallback",
    )


def draft_flashcard(
    settings: Settings,
    *,
    lesson_title: str,
    domain_name: str,
    source_heading: str,
    source_text: str,
) -> tuple[dict[str, str], dict[str, int], str]:
    """Use Helium to draft a crisp memory-trigger flashcard for inline confirmation."""
    prompt = (
        f"Lesson: {lesson_title} ({domain_name})\n"
        f"Section: {source_heading}\n"
        f"Excerpt:\n{source_text[:1800]}\n\n"
        "Draft ONE high-retention spaced-repetition flashcard (Anki style) for a college-educated adult. "
        "Front: a crisp, self-contained question or memory trigger that makes sense weeks from now without "
        "seeing the lesson (explicitly name the concept/movement/person). "
        "Back: concise, punchy answer capturing the exact mechanism or takeaway."
    )
    parsed, usage, model_used = call_gemini_json(
        settings,
        model=settings.fast_model,
        system_instruction=ADULT_VOICE,
        user_prompt=prompt,
        response_schema=CARD_DRAFT_SCHEMA,
        thinking_level="MEDIUM",
        temperature=0.45,
        timeout=35,
    )
    if parsed and str(parsed.get("front") or "").strip() and str(parsed.get("back") or "").strip():
        return (
            {
                "front": str(parsed["front"]).strip()[:400],
                "back": str(parsed["back"]).strip()[:900],
                "hint": str(parsed.get("hint") or "").strip()[:200],
            },
            usage,
            model_used,
        )

    clean_excerpt = " ".join(source_text.split())[:260]
    return (
        {
            "front": f"In {lesson_title}, what is the core idea behind {source_heading or 'this concept'}?",
            "back": clean_excerpt or f"Key mechanism from {lesson_title}.",
            "hint": domain_name,
        },
        usage,
        "fallback",
    )


CARD_AUTOFILL_SYSTEM_PROMPT = (
    f"{ADULT_VOICE}\n\n"
    "Task: Extract ONE high-retention spaced-repetition flashcard (Anki style) from the provided "
    "excerpt, URL/concept, photo of a book page, diagram, museum plaque, or PDF.\n"
    "- front: a crisp, self-contained active-recall question or memory trigger (<= 24 words) that "
    "makes sense weeks from now on its own (explicitly name the concept, work, figure, or mechanism).\n"
    "- back: a concise, memorable answer (1-3 sentences max) capturing the core mechanism, "
    "distinguishing feature, or takeaway.\n"
    "- hint: an optional short memory cue/trigger (<= 10 words), or empty string if unnecessary.\n"
    "- Stay grounded in the provided text/media; never invent fabricated dates, quotes, or citations."
)


def extract_flashcard_draft(
    settings: Settings,
    *,
    text: str = "",
    media_bytes: bytes | None = None,
    mime_type: str = "",
    filename: str = "",
    lesson_title: str = "",
    domain_name: str = "",
) -> tuple[dict[str, str], str]:
    """Extract a structured flashcard draft from pasted text/URL and/or an image/PDF."""
    clean_text = (text or "").strip()[:12000]
    has_media = media_bytes is not None and len(media_bytes) > 0
    if not clean_text and not has_media:
        raise ExtractionError(
            "Provide text, a URL, or an image/PDF to extract a flashcard.",
            status_code=400,
        )

    prompt_parts: list[str] = []
    if lesson_title.strip():
        ctx = f"Lesson context: {lesson_title.strip()}"
        if domain_name.strip():
            ctx += f" ({domain_name.strip()})"
        prompt_parts.append(ctx)
    if clean_text:
        prompt_parts.append(clean_text)

    model = (settings.fast_model or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    parsed = extract_structured_json(
        api_key=settings.gemini_api_key,
        system_prompt=CARD_AUTOFILL_SYSTEM_PROMPT,
        response_schema=CARD_DRAFT_SCHEMA,
        text="\n\n".join(prompt_parts),
        media_bytes=media_bytes if has_media else None,
        mime_type=mime_type,
        filename=filename,
        model=model,
        temperature=0.25,
    )
    front = str(parsed.get("front") or "").strip()[:400]
    back = str(parsed.get("back") or "").strip()[:900]
    hint = str(parsed.get("hint") or "").strip()[:200]
    if not front or not back:
        raise ExtractionError(
            "Could not extract a complete flashcard from the provided input.",
            status_code=502,
        )
    return {"front": front, "back": back, "hint": hint}, model


def generate_lesson_cards(
    settings: Settings,
    *,
    lesson_bundle: dict[str, Any],
) -> tuple[list[dict[str, str]], dict[str, int], str]:
    """Generate 3-5 distinct high-retention candidate flashcards for the entire lesson."""
    parts = [
        f"Lesson: {lesson_bundle['title']} ({lesson_bundle['domain_name']})",
        f"Hook: {lesson_bundle.get('hook', '')}",
    ]
    for sec in lesson_bundle.get("sections", []):
        parts.append(f"\n## {sec['heading']}\n{sec['body_md'][:800]}")
        for exp in sec.get("expansions", []):
            parts.append(f"### Expanded ({exp['title']}):\n{exp['body_md'][:500]}")
    if lesson_bundle.get("key_takeaways"):
        parts.append("\nKey takeaways:\n- " + "\n- ".join(lesson_bundle["key_takeaways"][:6]))

    prompt = (
        "\n".join(parts)
        + "\n\nDraft 4 distinct, non-overlapping Anki-style flashcards covering the core ideas from this "
        "lesson (and any expanded notes above). Every card front must explicitly name the topic or concept "
        "so it makes sense standalone weeks later."
    )
    parsed, usage, model_used = call_gemini_json(
        settings,
        model=settings.lesson_model,
        system_instruction=ADULT_VOICE,
        user_prompt=prompt,
        response_schema=LESSON_CARDS_SCHEMA,
        thinking_level="MEDIUM",
        temperature=0.45,
        timeout=45,
    )
    if parsed and isinstance(parsed.get("cards"), list):
        clean: list[dict[str, str]] = []
        for item in parsed["cards"][:6]:
            if not isinstance(item, dict):
                continue
            front = str(item.get("front") or "").strip()[:400]
            back = str(item.get("back") or "").strip()[:900]
            hint = str(item.get("hint") or "").strip()[:200]
            if front and back:
                clean.append({"front": front, "back": back, "hint": hint})
        if clean:
            return clean, usage, model_used

    fallback: list[dict[str, str]] = []
    title = lesson_bundle["title"]
    for sec in (lesson_bundle.get("sections") or [])[:4]:
        body_clean = " ".join(str(sec.get("body_md") or "").split())[:260]
        if body_clean:
            fallback.append(
                {
                    "front": f"In {title}, what is the core mechanism behind {sec['heading']}?",
                    "back": body_clean,
                    "hint": lesson_bundle["domain_name"],
                }
            )
    if not fallback:
        fallback.append(
            {
                "front": f"What is the defining idea of {title}?",
                "back": lesson_bundle.get("hook") or f"Core concept of {title}.",
                "hint": lesson_bundle["domain_name"],
            }
        )
    return fallback, usage, "fallback"


def generate_quiz(
    settings: Settings,
    *,
    lesson_bundle: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, int], str]:
    """Use Helium to generate a 4-question end-of-lesson quiz (3 MC + 1 optional short recall)."""
    parts = [f"Lesson: {lesson_bundle['title']} ({lesson_bundle['domain_name']})", f"Hook: {lesson_bundle['hook']}"]
    for sec in lesson_bundle.get("sections", []):
        parts.append(f"\n## {sec['heading']}\n{sec['body_md'][:900]}")
        for exp in sec.get("expansions", []):
            parts.append(f"### Expanded note ({exp['title']}):\n{exp['body_md'][:600]}")
    if lesson_bundle.get("connections"):
        parts.append(f"\nConnections: {lesson_bundle['connections'][:500]}")

    prompt = (
        "\n".join(parts)
        + "\n\nCreate a crisp 4-question end-of-lesson quiz covering the core lesson AND any expanded notes above:\n"
        "- Questions 1-3 (`type: 'mc'`): conceptual or scenario-based multiple choice with 4 plausible options "
        "(no jokey distractors, no 'all of the above').\n"
        "- Question 4 (`type: 'short'`): 1 concise active-recall synthesis prompt the reader can answer in 1 sentence.\n"
        "- For every question, include a clean `card_front` and `card_back` so the reader can save missed or favorite items straight to flashcards."
    )
    parsed, usage, model_used = call_gemini_json(
        settings,
        model=settings.fast_model,
        system_instruction=ADULT_VOICE,
        user_prompt=prompt,
        response_schema=QUIZ_SCHEMA,
        thinking_level="MEDIUM",
        temperature=0.55,
        timeout=45,
    )
    if parsed and isinstance(parsed.get("questions"), list) and parsed["questions"]:
        clean_qs: list[dict[str, Any]] = []
        for idx, q in enumerate(parsed["questions"][:5]):
            if not isinstance(q, dict):
                continue
            qtype = "short" if q.get("type") == "short" else "mc"
            prompt_txt = str(q.get("prompt") or "").strip()
            if not prompt_txt:
                continue
            opts = [str(o).strip() for o in (q.get("options") or []) if str(o).strip()][:4]
            cidx = int(q.get("correct_index") if q.get("correct_index") is not None else 0)
            if qtype == "mc":
                if len(opts) < 2:
                    continue
                cidx = max(0, min(len(opts) - 1, cidx))
            else:
                opts = []
                cidx = -1
            clean_qs.append(
                {
                    "id": str(q.get("id") or f"q{idx + 1}"),
                    "type": qtype,
                    "prompt": prompt_txt,
                    "options": opts,
                    "correct_index": cidx,
                    "explanation": str(q.get("explanation") or "").strip(),
                    "card_front": str(q.get("card_front") or prompt_txt).strip()[:400],
                    "card_back": str(q.get("card_back") or q.get("explanation") or "").strip()[:900],
                }
            )
        if clean_qs:
            return clean_qs, usage, model_used

    title = lesson_bundle["title"]
    first_sec = (lesson_bundle.get("sections") or [{}])[0]
    fallback_qs = [
        {
            "id": "q1",
            "type": "mc",
            "prompt": f"Which framing best captures the core idea of {title}?",
            "options": [
                f"It explains the defining shift or mechanism highlighted in {first_sec.get('heading', 'the lesson')}.",
                "It is purely a modern branding term with no historical or structural basis.",
                "It applies only to isolated exceptions with no broader connections.",
                "It rejects any relationship with neighboring domains.",
            ],
            "correct_index": 0,
            "explanation": f"{title} centers on the core pattern outlined in {first_sec.get('heading', 'the overview')}.",
            "card_front": f"What is the defining mechanism behind {title}?",
            "card_back": lesson_bundle.get("hook") or f"Core idea of {title}.",
        },
        {
            "id": "q2",
            "type": "short",
            "prompt": f"In one sentence, how would you explain {title} to a curious friend?",
            "options": [],
            "correct_index": -1,
            "explanation": lesson_bundle.get("hook") or f"{title} captures a distinct concept in {lesson_bundle['domain_name']}.",
            "card_front": f"Summarize {title} in one clear sentence.",
            "card_back": lesson_bundle.get("hook") or f"Summary of {title}.",
        },
    ]
    return fallback_qs, usage, "fallback"


def grade_short_answer(
    settings: Settings,
    *,
    lesson_title: str,
    question: str,
    reference_answer: str,
    user_answer: str,
) -> tuple[dict[str, str], dict[str, int], str]:
    """Grade a 1-sentence short-answer quiz response quickly with Helium."""
    if not user_answer.strip():
        return (
            {
                "verdict": "missed",
                "feedback": "Skipped — review the synthesis takeaway below.",
                "ideal_takeaway": reference_answer,
            },
            {},
            "fallback",
        )
    prompt = (
        f"Lesson: {lesson_title}\n"
        f"Question: {question}\n"
        f"Reference explanation: {reference_answer}\n"
        f"Reader's 1-sentence answer: {user_answer.strip()}\n\n"
        "Grade fairly and concisely (strong / partial / missed) for a college-educated adult. "
        "Focus on conceptual accuracy, not exact wording."
    )
    parsed, usage, model_used = call_gemini_json(
        settings,
        model=settings.fast_model,
        system_instruction=ADULT_VOICE,
        user_prompt=prompt,
        response_schema=SHORT_GRADE_SCHEMA,
        thinking_level="MEDIUM",
        temperature=0.25,
        timeout=35,
    )
    if parsed and parsed.get("verdict") in {"strong", "partial", "missed"}:
        return (
            {
                "verdict": str(parsed["verdict"]),
                "feedback": str(parsed.get("feedback") or "").strip(),
                "ideal_takeaway": str(parsed.get("ideal_takeaway") or reference_answer).strip(),
            },
            usage,
            model_used,
        )
    return (
        {
            "verdict": "partial",
            "feedback": "Compare your phrasing with the reference synthesis below.",
            "ideal_takeaway": reference_answer,
        },
        usage,
        "fallback",
    )


ILLUSTRATION_STYLES: dict[str, tuple[str, str]] = {
    "diagram": (
        "visual diagram",
        "Style: clean, crisp editorial visual diagram with clear hierarchy, accurate concise labels where helpful, and minimal clutter.",
    ),
    "drawing": (
        "drawing",
        "Style: expressive editorial ink-and-wash or pen drawing with crisp linework, visual wit, and clear composition.",
    ),
    "painting": (
        "painting",
        "Style: rich, evocative fine-art editorial painting with strong composition, brushwork, and lighting.",
    ),
    "photorealistic": (
        "photorealistic scene",
        "Style: grounded, high-detail photorealistic editorial photograph or scene with natural lighting and authentic textures.",
    ),
}


def generate_static_illustration(
    settings: Settings,
    *,
    lesson_bundle: dict[str, Any],
    section: dict[str, Any] | None = None,
    prompt_hint: str = "",
    style: str = "diagram",
) -> tuple[bytes | None, str, str, dict[str, int], str]:
    """On-demand static illustration via Gemini native image generation API (Nano Banana 3).

    Returns (image_bytes_or_None, mime_type, caption, usage, model_used).
    """
    api_key = (settings.gemini_api_key or "").strip()
    if not api_key:
        return None, "", "", {}, ""

    focus_title = section["heading"] if section else lesson_bundle["title"]
    focus_context = (section["body_md"] if section else lesson_bundle["hook"])[:500]
    style_key = (style or "diagram").strip().lower()
    if style_key not in ILLUSTRATION_STYLES:
        style_key = "diagram"
    style_noun, style_directive = ILLUSTRATION_STYLES[style_key]
    clean_hint = (prompt_hint or "").strip()

    if clean_hint:
        img_prompt = (
            f"Create a {style_noun} for the lesson '{lesson_bundle['title']}' "
            f"({lesson_bundle['domain_name']}), focused on '{focus_title}'. "
            f"User request (follow this tone, humor, or creative angle faithfully): {clean_hint}. "
            f"Lesson context: {focus_context}. {style_directive}"
        )
    else:
        img_prompt = (
            f"Create a clear, memorable {style_noun} illustrating '{focus_title}' "
            f"in the context of '{lesson_bundle['title']}' ({lesson_bundle['domain_name']}). "
            f"Context: {focus_context}. {style_directive}"
        )

    model = settings.image_model
    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    payload = {
        "contents": [{"role": "user", "parts": [{"text": img_prompt}]}],
        "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]},
    }
    try:
        resp = requests.post(
            url,
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            json=payload,
            timeout=90,
        )
        if resp.status_code >= 400:
            logger.warning("Gemini image gen failed (%s) on %s: %s", resp.status_code, model, resp.text[:300])
            return None, "", "", {}, model
        data = resp.json()
        usage = _extract_usage(data)
        candidates = data.get("candidates") or []
        if not candidates:
            return None, "", "", usage, model
        parts = (candidates[0].get("content") or {}).get("parts") or []
        caption = ""
        img_bytes: bytes | None = None
        mime_type = "image/png"
        for p in parts:
            if p.get("text") and not p.get("thought"):
                caption = (caption + " " + str(p["text"])).strip()
            inline = p.get("inlineData") or p.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                raw_b64 = str(inline["data"])
                mime_type = str(inline.get("mimeType") or inline.get("mime_type") or "image/png")
                img_bytes = base64.b64decode(raw_b64)
        if img_bytes:
            default_cap = f"{style_noun.capitalize()}: {focus_title}"
            clean_caption = caption[:240] or default_cap
            return img_bytes, mime_type, clean_caption, usage, model
        return None, "", "", usage, model
    except (requests.RequestException, ValueError, KeyError) as exc:
        logger.warning("Gemini image gen error on %s: %s", model, exc)
        return None, "", "", {}, model
