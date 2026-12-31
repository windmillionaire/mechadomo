from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.catalog import EFFORTS, GOALS, normalize_effort
from app.db import FACET_SLOTS, MED_TYPE_LABELS, default_facet_config, slugify_tag
from toolbox_core.tz import validate_tz

_POSITIVE_MED_EVENTS = frozenset({"took_med", "kicking_in", "peaking", "wearing_off", "crash"})
_DOSE_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")


def _med_display(med: dict[str, Any]) -> str:
    return f"{med.get('name', '')} {med.get('dose', '')}".strip()


def _parse_dose_number(dose: str) -> float | None:
    m = _DOSE_NUM_RE.search(str(dose or ""))
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _format_titration_labels(ch: dict[str, Any]) -> tuple[str, str, str]:
    """Return (direction, short_tag, title) without leading/trailing arrow chrome glyphs."""
    ctype = str(ch.get("change_type") or "dose_changed").strip().lower()
    mname = str(ch.get("med_name") or "").strip() or "Medication"
    prev_d = str(ch.get("prev_dose") or "").strip()
    next_d = str(ch.get("next_dose") or "").strip()

    if ctype == "started":
        full = f"{mname} {next_d}".strip()
        return "started", f"+ {full}", f"Started {full}"
    if ctype == "paused":
        full = f"{mname} {prev_d}".strip()
        return "paused", f"Paused {mname}", f"Paused {full}"
    if ctype == "resumed":
        full = f"{mname} {next_d}".strip()
        return "resumed", f"Resumed {full}", f"Resumed {full}"

    # dose_changed
    prev_num = _parse_dose_number(prev_d)
    next_num = _parse_dose_number(next_d)
    direction = "changed"
    if prev_num is not None and next_num is not None:
        if next_num > prev_num:
            direction = "up"
        elif next_num < prev_num:
            direction = "down"

    short_tag = f"{mname} {next_d}".strip() if next_d else f"{mname} adjusted"
    if prev_d and next_d:
        title = f"{mname} {prev_d} → {next_d}"
    elif next_d:
        title = f"{mname} adjusted to {next_d}"
    else:
        title = f"{mname} dose changed"
    return direction, short_tag, title


def _pulse_med_events(pulse: dict[str, Any]) -> list[dict[str, str]]:
    raw = pulse.get("med_events")
    out: list[dict[str, str]] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            ev = str(item.get("event") or item.get("med_event") or "").strip().lower()
            if not ev:
                continue
            out.append(
                {
                    "med_id": str(item.get("med_id") or "").strip(),
                    "med_name": str(item.get("med_name") or "").strip(),
                    "med_type": str(item.get("med_type") or "").strip().lower(),
                    "event": ev,
                }
            )
    if not out and str(pulse.get("med_event") or "").strip():
        out.append(
            {
                "med_id": str(pulse.get("med_id") or "").strip(),
                "med_name": str(pulse.get("med_name") or "").strip(),
                "med_type": "",
                "event": str(pulse.get("med_event") or "").strip().lower(),
            }
        )
    return out


def _canonical_med_key(
    ev: dict[str, str],
    meds_by_id: dict[str, dict[str, Any]],
    meds_by_name: dict[str, dict[str, Any]],
) -> tuple[str, str, str, str]:
    """Returns (canonical_key, med_id, display_name, med_type) for a med event."""
    mid = str(ev.get("med_id") or "").strip()
    mname = str(ev.get("med_name") or "").strip()
    mtype = str(ev.get("med_type") or "").strip().lower()

    if mid and mid in meds_by_id:
        m = meds_by_id[mid]
        mname = _med_display(m) or mname
        mtype = str(m.get("med_type") or mtype or "").strip().lower()
        return f"id:{mid}", mid, mname, mtype

    if mname and mname.lower() in meds_by_name:
        m = meds_by_name[mname.lower()]
        mid = str(m["id"])
        mname = _med_display(m) or mname
        mtype = str(m.get("med_type") or mtype or "").strip().lower()
        return f"id:{mid}", mid, mname, mtype

    if mid:
        return f"id:{mid}", mid, mname, mtype
    if mname:
        return f"name:{mname.lower()}", "", mname, mtype
    return "", "", "", mtype

_STOPWORDS = frozenset(
    {
        "a", "an", "the", "and", "or", "but", "if", "in", "on", "at", "to", "for", "of", "with",
        "by", "from", "up", "about", "into", "over", "after", "before", "between", "out", "off",
        "is", "am", "are", "was", "were", "be", "been", "being", "have", "has", "had", "do",
        "does", "did", "will", "would", "could", "should", "can", "may", "might", "must",
        "i", "me", "my", "we", "you", "your", "it", "its", "this", "that", "these", "those",
        "just", "very", "really", "pretty", "kind", "sort", "like", "bit", "lot", "much", "more",
        "most", "some", "any", "all", "no", "not", "too", "so", "than", "then", "now", "today",
        "still", "again", "feel", "feeling", "felt", "get", "got", "getting", "going", "went",
        "make", "made", "thing", "things", "stuff", "time", "day", "hour", "hours", "right",
        "little", "super", "actually", "maybe", "okay", "good", "bad", "low", "high", "hard",
    }
)
_WORD_RE = re.compile(r"[a-z][a-z0-9'-]{1,24}")


def suggest_tags_from_history(
    *,
    pulses: list[dict[str, Any]],
    existing_tag_slugs: set[str],
    limit: int = 6,
) -> list[dict[str, Any]]:
    """
    Finds recurring activities or repeated short phrases from quick notes (>=2 occurrences)
    that are not yet active context tags, so the user can promote them with 1 tap.
    """
    act_counts: Counter[str] = Counter()
    act_display: dict[str, str] = {}
    bigram_counts: Counter[str] = Counter()
    word_counts: Counter[str] = Counter()

    for p in pulses[:250]:
        act = str(p.get("activity") or "").strip()
        if act:
            slug = slugify_tag(act)
            if slug and slug not in existing_tag_slugs:
                act_counts[slug] += 1
                act_display.setdefault(slug, act[:36])

        note = str(p.get("note") or "").strip().lower()
        if note:
            words = _WORD_RE.findall(note)
            seen_in_note: set[str] = set()
            meaningful_indices: list[tuple[int, str]] = []
            for idx, w in enumerate(words):
                w_clean = w.strip("'-")
                if len(w_clean) >= 3 and w_clean not in _STOPWORDS:
                    meaningful_indices.append((idx, w_clean))
                    if w_clean not in seen_in_note:
                        word_counts[w_clean] += 1
                        seen_in_note.add(w_clean)
            seen_bigrams: set[str] = set()
            for a_i in range(len(meaningful_indices) - 1):
                pos1, w1 = meaningful_indices[a_i]
                pos2, w2 = meaningful_indices[a_i + 1]
                if pos2 == pos1 + 1:
                    bg = f"{w1} {w2}"
                    if bg not in seen_bigrams:
                        bigram_counts[bg] += 1
                        seen_bigrams.add(bg)

    suggestions: list[dict[str, Any]] = []
    used_slugs = set(existing_tag_slugs)
    used_words: set[str] = set()

    # 1. Recurring activities first (cleanest signal)
    for slug, cnt in act_counts.most_common(limit):
        if cnt < 2 or slug in used_slugs:
            continue
        label = act_display[slug].strip()
        if label.islower():
            label = label.capitalize()
        suggestions.append({"slug": slug, "label": label, "count": cnt, "source": "activity"})
        used_slugs.add(slug)
        used_words.update(slug.split("_"))

    # 2. Recurring 2-word phrases in notes
    for bg, cnt in bigram_counts.most_common(limit * 2):
        if len(suggestions) >= limit:
            break
        if cnt < 2:
            continue
        slug = slugify_tag(bg)
        if not slug or slug in used_slugs:
            continue
        suggestions.append({"slug": slug, "label": bg.capitalize(), "count": cnt, "source": "notes"})
        used_slugs.add(slug)
        used_words.update(bg.split())

    # 3. Recurring single words in notes not already covered by a bigram/activity
    for w, cnt in word_counts.most_common(limit * 2):
        if len(suggestions) >= limit:
            break
        if cnt < 2 or w in used_words:
            continue
        slug = slugify_tag(w)
        if not slug or slug in used_slugs:
            continue
        suggestions.append({"slug": slug, "label": w.capitalize(), "count": cnt, "source": "notes"})
        used_slugs.add(slug)

    suggestions.sort(key=lambda x: (-int(x["count"]), x["label"]))
    return suggestions[:limit]

FOCUS_LABELS = {1: "Low", 2: "Okay", 3: "High"}
MOOD_LABELS = {1: "Low", 2: "Flat", 3: "Good"}
ENERGY_LABELS = {1: "Low", 2: "Steady", 3: "Wired"}

CONTEXT_TAG_LABELS: dict[str, str] = {
    "bad_sleep": "Rough sleep",
    "good_sleep": "Good sleep",
    "ate_protein": "Ate protein",
    "skipped_meal": "Skipped meal",
    "caffeine": "Caffeine",
    "got_outside": "Outside",
    "moved": "Moved",
    "phone_spiral": "Screen spiral",
    "in_flow": "In flow",
    "stuck": "Stuck",
    "social": "Social",
}

MED_FEEL_LABELS: dict[str, str] = {
    "smooth": "Smooth",
    "flat": "Flat / blunted",
    "wired": "Wired",
    "anxious": "Anxious",
    "crash": "Crash",
    "no_appetite": "No appetite",
    "headache": "Headache",
}


def _avg(vals: list[float | int]) -> float | None:
    if not vals:
        return None
    return round(sum(vals) / len(vals), 2)


def _local_hour_from_timestamp(time_label: str, occurred_at: str, tz_name: str = "UTC") -> int | None:
    if time_label and ":" in time_label:
        try:
            hh = int(time_label.split(":", 1)[0])
            if 0 <= hh <= 23:
                return hh
        except ValueError:
            pass
    dt = _parse_iso(occurred_at)
    if dt is not None:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        tz = ZoneInfo(validate_tz(tz_name) or "UTC")
        return dt.astimezone(tz).hour
    return None


def _time_bucket(time_label: str, occurred_at: str, tz_name: str = "UTC") -> str:
    hh = _local_hour_from_timestamp(time_label, occurred_at, tz_name)
    if hh is None or hh < 0:
        return "afternoon"
    if hh < 12:
        return "morning"
    if hh < 17:
        return "afternoon"
    return "evening"


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _resolve_facets(facet_config: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    base = default_facet_config()["facets"]
    if not isinstance(facet_config, dict):
        return base
    raw_f = facet_config.get("facets") if isinstance(facet_config.get("facets"), dict) else facet_config
    if not isinstance(raw_f, dict):
        return base
    for slot in FACET_SLOTS:
        item = raw_f.get(slot)
        if not isinstance(item, dict):
            continue
        if str(item.get("label") or "").strip():
            base[slot]["label"] = str(item["label"]).strip()
        opts = item.get("options")
        if isinstance(opts, dict):
            for k in ("1", "2", "3"):
                v = opts.get(k) if opts.get(k) is not None else opts.get(int(k))
                if v and str(v).strip():
                    base[slot]["options"][k] = str(v).strip()
        if "enabled" in item:
            base[slot]["enabled"] = bool(item.get("enabled"))
        if item.get("effective_from"):
            base[slot]["effective_from"] = str(item["effective_from"]).strip()
    return base


def _slot_cutoffs(facets: dict[str, dict[str, Any]]) -> dict[str, tuple[str, datetime | None]]:
    out: dict[str, tuple[str, datetime | None]] = {}
    for slot in FACET_SLOTS:
        eff = str((facets.get(slot) or {}).get("effective_from") or "").strip()
        out[slot] = (eff, _parse_iso(eff) if eff else None)
    return out


def _pulse_meets_cutoff(pulse: dict[str, Any], cutoff: tuple[str, datetime | None]) -> bool:
    eff_str, eff_dt = cutoff
    if not eff_str:
        return True
    p_occ = str(pulse.get("occurred_at") or "").strip()
    if eff_dt is not None and p_occ:
        p_dt = _parse_iso(p_occ)
        if p_dt is not None:
            if p_dt.tzinfo is None and eff_dt.tzinfo is not None:
                p_dt = p_dt.replace(tzinfo=eff_dt.tzinfo)
            elif p_dt.tzinfo is not None and eff_dt.tzinfo is None:
                eff_dt = eff_dt.replace(tzinfo=p_dt.tzinfo)
            return p_dt >= eff_dt
    p_day = str(pulse.get("local_date") or "")[:10]
    return bool(p_day and p_day >= eff_str[:10])


def _daily_meets_cutoff(local_date: str, cutoff: tuple[str, datetime | None]) -> bool:
    eff_str, _ = cutoff
    if not eff_str:
        return True
    return str(local_date)[:10] >= eff_str[:10]


def _effective_day_map(
    daily_logs: list[dict[str, Any]],
    pulses: list[dict[str, Any]],
    medications: list[dict[str, Any]] | None = None,
    cutoffs: dict[str, tuple[str, datetime | None]] | None = None,
) -> dict[str, dict[str, Any]]:
    """
    Aggregates all timestamped entries (`moment_pulses`) per day, while seamlessly
    merging any legacy `daily_logs` rows if present.
    """
    meds_by_id = {str(m["id"]): m for m in (medications or []) if m.get("id")}
    meds_by_name = {
        _med_display(m).lower(): m for m in (medications or []) if _med_display(m)
    }
    slot_cuts = cutoffs or {s: ("", None) for s in FACET_SLOTS}

    by_day: dict[str, dict[str, Any]] = {}
    pulses_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in pulses:
        pulses_by_day[str(p["local_date"])[:10]].append(p)

    all_days = set(pulses_by_day.keys()) | {str(d["local_date"])[:10] for d in daily_logs}
    daily_index = {str(d["local_date"])[:10]: d for d in daily_logs}

    for day in sorted(all_days):
        dl = daily_index.get(day) or {}
        ps = pulses_by_day.get(day) or []

        p_focus = [p["focus"] for p in ps if p.get("focus") in {1, 2, 3} and _pulse_meets_cutoff(p, slot_cuts["focus"])]
        p_mood = [p["mood"] for p in ps if p.get("mood") in {1, 2, 3} and _pulse_meets_cutoff(p, slot_cuts["mood"])]
        p_energy = [p["energy"] for p in ps if p.get("energy") in {1, 2, 3} and _pulse_meets_cutoff(p, slot_cuts["energy"])]

        if dl.get("focus") in {1, 2, 3} and _daily_meets_cutoff(day, slot_cuts["focus"]):
            p_focus.append(dl["focus"])
        if dl.get("mood") in {1, 2, 3} and _daily_meets_cutoff(day, slot_cuts["mood"]):
            p_mood.append(dl["mood"])
        if dl.get("energy") in {1, 2, 3} and _daily_meets_cutoff(day, slot_cuts["energy"]):
            p_energy.append(dl["energy"])

        focus = _avg(p_focus)
        mood = _avg(p_mood)
        energy = _avg(p_energy)

        taken_med_keys: set[str] = set()
        skipped_med_keys: set[str] = set()
        taken_med_names: list[str] = []
        skipped_med_names: list[str] = []
        any_positive_event = False
        any_no_med_event = False
        any_crash_event = False
        any_wear_off_event = False
        crash_count = 0

        for p in ps:
            p_is_crash = "crash" in (p.get("tags") or [])
            p_is_wear = False
            for ev in _pulse_med_events(p):
                e_val = ev["event"]
                mkey, _mid, mname, _mtype = _canonical_med_key(ev, meds_by_id, meds_by_name)
                if e_val in _POSITIVE_MED_EVENTS:
                    any_positive_event = True
                    if e_val == "crash":
                        p_is_crash = True
                    elif e_val == "wearing_off":
                        p_is_wear = True
                    if mkey:
                        taken_med_keys.add(mkey)
                    if mname and mname not in taken_med_names:
                        taken_med_names.append(mname)
                elif e_val == "no_med":
                    any_no_med_event = True
                    if mkey:
                        skipped_med_keys.add(mkey)
                    if mname and mname not in skipped_med_names:
                        skipped_med_names.append(mname)
            if p_is_crash:
                any_crash_event = True
                crash_count += 1
            if p_is_wear:
                any_wear_off_event = True

        # If a med was marked taken later on the same day, taken supersedes skipped
        skipped_med_keys -= taken_med_keys
        skipped_med_names = [n for n in skipped_med_names if n not in taken_med_names]

        med_status = str(dl.get("med_status") or "")
        if any_positive_event:
            med_status = "taken"
        elif not med_status and any_no_med_event:
            med_status = "none"

        med_feel_tags = list(dl.get("med_feel_tags") or [])
        if any_crash_event and "crash" not in med_feel_tags:
            med_feel_tags.append("crash")
        for p in ps:
            for t in p.get("tags") or []:
                if t in MED_FEEL_LABELS and t not in med_feel_tags and med_status in {"taken", "half"}:
                    med_feel_tags.append(t)

        context_tags = list(dl.get("context_tags") or [])
        for p in ps:
            for t in p.get("tags") or []:
                if t and t not in context_tags:
                    context_tags.append(t)

        activities = [str(p.get("activity") or "").strip().lower() for p in ps if str(p.get("activity") or "").strip()]
        has_signal = any(x is not None for x in (focus, mood, energy)) or bool(med_status) or bool(ps)
        by_day[day] = {
            "local_date": day,
            "focus": focus,
            "mood": mood,
            "energy": energy,
            "med_status": med_status,
            "med_names": taken_med_names,
            "skipped_med_names": skipped_med_names,
            "taken_med_keys": taken_med_keys,
            "skipped_med_keys": skipped_med_keys,
            "med_time_slot": str(dl.get("med_time_slot") or ""),
            "med_feel_tags": med_feel_tags,
            "context_tags": context_tags,
            "activities": activities,
            "pulse_count": len(ps),
            "any_crash_event": any_crash_event,
            "any_wear_off_event": any_wear_off_event,
            "crash_count": crash_count,
            "note": str(dl.get("note") or ""),
            "has_signal": has_signal,
        }
    return by_day


def build_analytics_bundle(
    *,
    daily_logs: list[dict[str, Any]],
    pulses: list[dict[str, Any]],
    experiments: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    today_str: str,
    window_days: int = 30,
    user_tags: list[dict[str, Any]] | None = None,
    medications: list[dict[str, Any]] | None = None,
    medication_changes: list[dict[str, Any]] | None = None,
    facet_config: dict[str, Any] | None = None,
    tz_name: str = "UTC",
    filter_med_id: str = "",
) -> dict[str, Any]:
    today = date.fromisoformat(today_str[:10])
    since_7 = (today - timedelta(days=6)).isoformat()
    since_14 = (today - timedelta(days=13)).isoformat()
    since_win = (today - timedelta(days=max(6, window_days - 1))).isoformat()

    resolved_facets = _resolve_facets(facet_config)
    slot_cuts = _slot_cutoffs(resolved_facets)

    meds_list = list(medications or [])
    active_meds = [m for m in meds_list if int(m.get("active", 1)) == 1]
    meds_by_id = {str(m["id"]): m for m in meds_list if m.get("id")}
    meds_by_name = {_med_display(m).lower(): m for m in meds_list if _med_display(m)}

    clean_filter_med_id = str(filter_med_id or "").strip()
    filter_med = meds_by_id.get(clean_filter_med_id) if clean_filter_med_id else None
    filter_mkey = f"id:{filter_med['id']}" if filter_med else ""
    active_med_filter = (
        {
            "id": str(filter_med["id"]),
            "name": _med_display(filter_med),
            "med_type": str(filter_med.get("med_type") or "other").strip().lower(),
        }
        if filter_med
        else None
    )

    day_map = _effective_day_map(daily_logs, pulses, medications=meds_list, cutoffs=slot_cuts)

    logged_7 = sum(1 for d, r in day_map.items() if d >= since_7 and r["has_signal"])
    logged_14 = sum(1 for d, r in day_map.items() if d >= since_14 and r["has_signal"])
    logged_win = [r for d, r in day_map.items() if d >= since_win and r["has_signal"]]
    pulses_win = [p for p in pulses if str(p["local_date"])[:10] >= since_win]
    pulses_7 = sum(1 for p in pulses if str(p["local_date"])[:10] >= since_7)

    pulses_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in pulses_win:
        pulses_by_day[str(p["local_date"])[:10]].append(p)

    def _pulse_drop_flags(p: dict[str, Any], day_rec: dict[str, Any] | None) -> tuple[bool, bool]:
        p_evs = _pulse_med_events(p)
        if not filter_mkey:
            is_c = any(ev["event"] == "crash" for ev in p_evs) or "crash" in (p.get("tags") or [])
            is_w = any(ev["event"] == "wearing_off" for ev in p_evs)
            return is_c, is_w
        ev_keys = [
            (ev["event"], _canonical_med_key(ev, meds_by_id, meds_by_name)[0])
            for ev in p_evs
        ]
        is_c = any(e == "crash" and mk == filter_mkey for e, mk in ev_keys)
        is_w = any(e == "wearing_off" and mk == filter_mkey for e, mk in ev_keys)
        other_claimed_drop = any(
            e in {"crash", "wearing_off"} and mk and mk != filter_mkey for e, mk in ev_keys
        )
        day_took_filter = bool(day_rec and filter_mkey in day_rec.get("taken_med_keys", set()))
        if not other_claimed_drop and day_took_filter:
            if not is_c and (
                "crash" in (p.get("tags") or [])
                or any(e == "crash" and not mk for e, mk in ev_keys)
            ):
                is_c = True
            if not is_w and any(e == "wearing_off" and not mk for e, mk in ev_keys):
                is_w = True
        return is_c, is_w

    series: list[dict[str, Any]] = []
    for offset in range(window_days - 1, -1, -1):
        d_str = (today - timedelta(days=offset)).isoformat()
        rec = day_map.get(d_str)
        if filter_mkey and rec:
            is_taken_f = filter_mkey in rec["taken_med_keys"]
            is_skip_f = filter_mkey in rec["skipped_med_keys"]
            s_med_status = "taken" if is_taken_f else ("none" if is_skip_f else "")
            day_ps = pulses_by_day.get(d_str) or []
            s_crash_cnt = 0
            s_has_wear = False
            for dp in day_ps:
                dp_c, dp_w = _pulse_drop_flags(dp, rec)
                if dp_c:
                    s_crash_cnt += 1
                if dp_w:
                    s_has_wear = True
            s_has_crash = s_crash_cnt > 0
        else:
            s_med_status = rec["med_status"] if rec else ""
            s_has_crash = bool(rec["any_crash_event"]) if rec else False
            s_has_wear = bool(rec["any_wear_off_event"]) if rec else False
            s_crash_cnt = int(rec["crash_count"]) if rec else 0

        series.append(
            {
                "date": d_str,
                "focus": rec["focus"] if rec else None,
                "mood": rec["mood"] if rec else None,
                "energy": rec["energy"] if rec else None,
                "med_status": s_med_status,
                "med_names_taken": list(rec["med_names"]) if rec else [],
                "skipped_med_names": list(rec["skipped_med_names"]) if rec else [],
                "has_crash": s_has_crash,
                "has_wear_off": s_has_wear,
                "crash_count": s_crash_cnt,
                "pulse_count": rec["pulse_count"] if rec else 0,
            }
        )

    # Med vs. No-Med comparison (scoped when filter_med_id is selected)
    if filter_mkey:
        med_logged_days_all = [r for r in logged_win if r["med_status"]]
        med_days = [r for r in logged_win if filter_mkey in r["taken_med_keys"]]
        nomed_days = [r for r in med_logged_days_all if filter_mkey not in r["taken_med_keys"]]
        scoped_day_set = {r["local_date"] for r in med_days}
        scoped_logged_win = med_days
        scoped_pulses_win = [p for p in pulses_win if str(p["local_date"])[:10] in scoped_day_set]
        med_feel_counts: Counter[str] = Counter()
        for r in med_days:
            day_feel: set[str] = set()
            day_ps = pulses_by_day.get(r["local_date"]) or []
            for p in day_ps:
                p_evs = _pulse_med_events(p)
                ev_mkeys = {_canonical_med_key(ev, meds_by_id, meds_by_name)[0] for ev in p_evs}
                ev_mkeys.discard("")
                if ev_mkeys and filter_mkey not in ev_mkeys:
                    continue
                for t in p.get("tags") or []:
                    if t in MED_FEEL_LABELS:
                        day_feel.add(t)
                dp_c, _dp_w = _pulse_drop_flags(p, r)
                if dp_c:
                    day_feel.add("crash")
            for t in (r["med_feel_tags"] or []):
                if t != "crash" and t in MED_FEEL_LABELS and not day_ps:
                    day_feel.add(t)
            for t in day_feel:
                med_feel_counts[t] += 1
    else:
        med_days = [r for r in logged_win if r["med_status"] in {"taken", "half"}]
        nomed_days = [r for r in logged_win if r["med_status"] == "none"]
        scoped_logged_win = logged_win
        scoped_pulses_win = pulses_win
        med_feel_counts = Counter()
        for r in med_days:
            for t in r["med_feel_tags"]:
                med_feel_counts[t] += 1

    med_with_protein = [r for r in med_days if "ate_protein" in r["context_tags"]]
    med_no_protein = [r for r in med_days if "ate_protein" not in r["context_tags"]]
    med_with_caffeine = [r for r in med_days if "caffeine" in r["context_tags"]]
    med_no_caffeine = [r for r in med_days if "caffeine" not in r["context_tags"]]

    # Same-day hours from took_med -> wearing_off/crash (overall + per-med)
    # plus 2-hour post-dose response curve & crash-window fingerprint (F2)
    med_lag_hours: list[float] = []
    med_lag_by_key: dict[str, list[float]] = defaultdict(list)

    post_dose_bucket_defs: list[tuple[str, str, float, float]] = [
        ("0_2", "0–2h", 0.0, 2.0),
        ("2_4", "2–4h", 2.0, 4.0),
        ("4_6", "4–6h", 4.0, 6.0),
        ("6_8", "6–8h", 6.0, 8.0),
        ("8_10", "8–10h", 8.0, 10.0),
        ("10_plus", "10h+", 10.0, 18.01),
    ]
    post_dose_buckets_raw: dict[str, dict[str, Any]] = {
        bkey: {
            "key": bkey,
            "label": blabel,
            "focus_vals": [],
            "mood_vals": [],
            "energy_vals": [],
            "count": 0,
            "crash_count": 0,
            "wear_off_count": 0,
            "drop_count": 0,
        }
        for bkey, blabel, _lo, _hi in post_dose_bucket_defs
    }

    drop_hours_local: list[int] = []
    crash_day_set: set[str] = set()
    exact_crash_pulses_fp = 0
    drop_pulses_fp = 0

    def _local_hour_from_pulse(p: dict[str, Any]) -> int | None:
        return _local_hour_from_timestamp(
            str(p.get("time_label") or "").strip(),
            str(p.get("occurred_at") or "").strip(),
            str(p.get("tz") or tz_name or "UTC"),
        )

    def _format_hour_12(h24: int) -> str:
        h = h24 % 24
        suffix = "PM" if h >= 12 else "AM"
        h12 = h % 12 or 12
        return f"{h12} {suffix}"

    # Global timeline of took_med instants so cross-midnight / eastbound travel pulses still pair accurately
    global_took_instants: list[tuple[datetime, str, str]] = []
    for p in pulses_win:
        dt = _parse_iso(str(p.get("occurred_at") or ""))
        if not dt:
            continue
        for ev in _pulse_med_events(p):
            if ev["event"] == "took_med":
                mkey, _mid, _mname, mtype = _canonical_med_key(ev, meds_by_id, meds_by_name)
                global_took_instants.append((dt, mkey, mtype))
    global_took_instants.sort(key=lambda t: t[0])

    def _prior_took_instant(
        target_dt: datetime, *, mkey: str = "", prefer_stimulant: bool = False
    ) -> datetime | None:
        best: datetime | None = None
        for t_dt, t_key, t_type in global_took_instants:
            diff_h = (target_dt - t_dt).total_seconds() / 3600.0
            if diff_h < 0.0 or diff_h > 18.0:
                continue
            if mkey and t_key != mkey:
                continue
            if prefer_stimulant and t_type != "stimulant":
                continue
            best = t_dt
        return best

    for day_str, day_ps in pulses_by_day.items():
        day_rec = day_map.get(day_str)
        took_by_key: dict[str, list[datetime]] = defaultdict(list)
        drop_by_key: dict[str, list[datetime]] = defaultdict(list)
        stim_took: list[datetime] = []
        all_took: list[datetime] = []
        all_drop: list[datetime] = []
        for p in day_ps:
            p_evs = _pulse_med_events(p)
            p_is_crash, p_is_wear = _pulse_drop_flags(p, day_rec)
            if p_is_crash or p_is_wear:
                drop_pulses_fp += 1
                if p_is_crash:
                    exact_crash_pulses_fp += 1
                crash_day_set.add(day_str)
                lh = _local_hour_from_pulse(p)
                if lh is not None:
                    drop_hours_local.append(lh)

            dt = _parse_iso(str(p.get("occurred_at") or ""))
            if not dt:
                continue
            for ev in p_evs:
                mkey, _mid, _mname, mtype = _canonical_med_key(ev, meds_by_id, meds_by_name)
                if ev["event"] == "took_med":
                    all_took.append(dt)
                    if mtype == "stimulant":
                        stim_took.append(dt)
                    if mkey:
                        took_by_key[mkey].append(dt)
                elif ev["event"] in {"wearing_off", "crash"}:
                    all_drop.append(dt)
                    if mkey:
                        drop_by_key[mkey].append(dt)
        matched_specific = False
        for mkey, drops in drop_by_key.items():
            tooks = took_by_key.get(mkey)
            if tooks and drops:
                diff_h = (min(drops) - min(tooks)).total_seconds() / 3600.0
                if 0.5 <= diff_h <= 18.0:
                    med_lag_by_key[mkey].append(round(diff_h, 1))
                    if not filter_mkey or mkey == filter_mkey:
                        med_lag_hours.append(round(diff_h, 1))
                    matched_specific = True
        if not filter_mkey and not matched_specific and all_took and all_drop:
            diff_h = (min(all_drop) - min(all_took)).total_seconds() / 3600.0
            if 0.5 <= diff_h <= 18.0:
                med_lag_hours.append(round(diff_h, 1))

        # Populate post-dose 2h response curve buckets for this day (falling back to prior 18h dose across midnight/travel)
        if filter_mkey:
            base_took = min(took_by_key[filter_mkey]) if took_by_key.get(filter_mkey) else None
        else:
            base_took = min(stim_took) if stim_took else (min(all_took) if all_took else None)
        for p in day_ps:
            dt = _parse_iso(str(p.get("occurred_at") or ""))
            if not dt:
                continue
            p_evs = _pulse_med_events(p)
            ref_took = base_took
            if filter_mkey:
                if ref_took is None:
                    ref_took = _prior_took_instant(dt, mkey=filter_mkey)
            else:
                for ev in p_evs:
                    if ev["event"] in {"wearing_off", "crash"}:
                        mkey, _mid, _mname, _mtype = _canonical_med_key(ev, meds_by_id, meds_by_name)
                        if mkey and took_by_key.get(mkey):
                            ref_took = min(took_by_key[mkey])
                            break
                        if mkey:
                            prior_specific = _prior_took_instant(dt, mkey=mkey)
                            if prior_specific is not None:
                                ref_took = prior_specific
                                break
                if ref_took is None:
                    ref_took = _prior_took_instant(dt, prefer_stimulant=True) or _prior_took_instant(dt)
            if ref_took is None:
                continue
            diff_h = (dt - ref_took).total_seconds() / 3600.0
            if diff_h < 0.0 or diff_h > 18.0:
                continue
            target_bkey = ""
            for bkey, _blabel, lo, hi in post_dose_bucket_defs:
                if lo <= diff_h < hi:
                    target_bkey = bkey
                    break
            if not target_bkey:
                continue
            b = post_dose_buckets_raw[target_bkey]
            b["count"] += 1
            if p.get("focus") in {1, 2, 3} and _pulse_meets_cutoff(p, slot_cuts["focus"]):
                b["focus_vals"].append(p["focus"])
            if p.get("mood") in {1, 2, 3} and _pulse_meets_cutoff(p, slot_cuts["mood"]):
                b["mood_vals"].append(p["mood"])
            if p.get("energy") in {1, 2, 3} and _pulse_meets_cutoff(p, slot_cuts["energy"]):
                b["energy_vals"].append(p["energy"])
            p_is_crash, p_is_wear = _pulse_drop_flags(p, day_rec)
            if p_is_crash:
                b["crash_count"] += 1
            if p_is_wear:
                b["wear_off_count"] += 1
            if p_is_crash or p_is_wear:
                b["drop_count"] += 1

    def _summary_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "days": len(rows),
            "focus": _avg([r["focus"] for r in rows if r["focus"] is not None]),
            "mood": _avg([r["mood"] for r in rows if r["mood"] is not None]),
            "energy": _avg([r["energy"] for r in rows if r["energy"] is not None]),
        }

    # Per-medication registry + pulse event counts in window
    med_meta_by_key: dict[str, dict[str, str]] = {}
    for m in active_meds:
        mkey = f"id:{m['id']}"
        med_meta_by_key[mkey] = {
            "med_id": str(m["id"]),
            "med_name": _med_display(m),
            "med_type": str(m.get("med_type") or "other").strip().lower(),
        }

    med_event_counts: dict[str, Counter[str]] = defaultdict(Counter)
    for p in pulses_win:
        for ev in _pulse_med_events(p):
            mkey, mid, mname, mtype = _canonical_med_key(ev, meds_by_id, meds_by_name)
            if not mkey or not mname:
                continue
            med_meta_by_key.setdefault(
                mkey,
                {"med_id": mid, "med_name": mname, "med_type": mtype or "other"},
            )
            if mtype and med_meta_by_key[mkey]["med_type"] in {"", "other"}:
                med_meta_by_key[mkey]["med_type"] = mtype
            med_event_counts[mkey]["pulses"] += 1
            med_event_counts[mkey][ev["event"]] += 1

    # Per-medication breakdown (With <Med> vs Without <Med>)
    med_logged_days_win = [r for r in logged_win if r["med_status"]]
    by_medication: list[dict[str, Any]] = []
    for mkey, meta in med_meta_by_key.items():
        taken_rows = [r for r in logged_win if mkey in r["taken_med_keys"]]
        skipped_rows = [
            r for r in logged_win if mkey in r["skipped_med_keys"] and mkey not in r["taken_med_keys"]
        ]
        without_rows = [
            r for r in med_logged_days_win if mkey not in r["taken_med_keys"]
        ]
        counts = med_event_counts.get(mkey, Counter())
        if not taken_rows and not skipped_rows and counts["pulses"] == 0:
            continue
        mfeel = Counter()
        for r in taken_rows:
            for t in r["med_feel_tags"]:
                mfeel[t] += 1
        with_metrics = _summary_metrics(taken_rows)
        without_metrics = _summary_metrics(without_rows)
        mtype = meta["med_type"] or "other"
        by_medication.append(
            {
                "med_id": meta["med_id"],
                "med_name": meta["med_name"],
                "med_type": mtype,
                "med_type_label": MED_TYPE_LABELS.get(mtype, mtype.replace("_", " ").capitalize()),
                "days": with_metrics["days"],
                "days_taken": len(taken_rows),
                "days_skipped": len(skipped_rows),
                "days_without": len(without_rows),
                "adherence_pct": round(100 * len(taken_rows) / max(1, window_days)),
                "pulse_count": int(counts["pulses"]),
                "wearing_off_count": int(counts["wearing_off"]),
                "crash_count": int(counts["crash"]),
                "avg_hours_to_drop": _avg(med_lag_by_key.get(mkey) or []),
                "focus": with_metrics["focus"],
                "mood": with_metrics["mood"],
                "energy": with_metrics["energy"],
                "with": with_metrics,
                "without": without_metrics,
                "sufficient": len(taken_rows) >= 4 and len(without_rows) >= 4,
                "top_feel_tags": [
                    {"tag": tag, "label": MED_FEEL_LABELS.get(tag, tag.replace("_", " ").capitalize()), "count": cnt}
                    for tag, cnt in mfeel.most_common(4)
                ],
            }
        )
    by_medication.sort(key=lambda x: (x["days_taken"], x["days_skipped"], x["pulse_count"]), reverse=True)

    # Daily combination breakdown when user has >=2 active meds or >=2 distinct meds logged
    multi_med = len(active_meds) >= 2 or len(by_medication) >= 2
    combinations: list[dict[str, Any]] = []
    if multi_med:
        combo_groups: dict[str, tuple[str, list[str], list[dict[str, Any]]]] = {}
        for r in med_logged_days_win:
            taken_items: list[tuple[int, str, str]] = []
            for mkey in r["taken_med_keys"]:
                meta = med_meta_by_key.get(mkey)
                if not meta or not meta["med_name"]:
                    continue
                is_stim = 1 if meta["med_type"] == "stimulant" else 0
                taken_items.append((is_stim, meta["med_name"], mkey))
            taken_items.sort(key=lambda x: (x[0], x[1].lower()))
            if not taken_items:
                if r["med_status"] == "none":
                    ckey = "none"
                    clabel = "No meds"
                    cnames: list[str] = []
                else:
                    continue
            elif len(taken_items) == 1:
                ckey = taken_items[0][2]
                clabel = f"{taken_items[0][1]} only"
                cnames = [taken_items[0][1]]
            else:
                ckey = "+".join(x[2] for x in taken_items)
                cnames = [x[1] for x in taken_items]
                clabel = " + ".join(cnames)
            if ckey not in combo_groups:
                combo_groups[ckey] = (clabel, cnames, [])
            combo_groups[ckey][2].append(r)

        for ckey, (clabel, cnames, rows) in combo_groups.items():
            combinations.append(
                {
                    "key": ckey,
                    "label": clabel,
                    "med_names": cnames,
                    **_summary_metrics(rows),
                }
            )
        combinations.sort(key=lambda x: (x["key"] == "none", -x["days"], x["label"].lower()))

    # Per-dose-era breakdown (preserves logged dose-specific med_name so prior titration
    # eras such as "Vyvanse 20mg" stay separate from current "Vyvanse 30mg" days)
    era_meta: dict[tuple[str, str], tuple[str, str, str, bool]] = {}
    era_taken_days: dict[tuple[str, str], set[str]] = defaultdict(set)
    era_wear_counts: Counter[tuple[str, str]] = Counter()
    era_crash_counts: Counter[tuple[str, str]] = Counter()
    era_lags: dict[tuple[str, str], list[float]] = defaultdict(list)

    def _era_for_event(ev: dict[str, str]) -> tuple[tuple[str, str], str, str, str, bool] | None:
        mkey, mid, cur_display, _mtype = _canonical_med_key(ev, meds_by_id, meds_by_name)
        raw_name = str(ev.get("med_name") or "").strip()
        era_label = raw_name or cur_display
        if not era_label:
            return None
        med_obj = meds_by_id.get(mid) if mid else None
        base_name = str(med_obj.get("name") or "").strip() if med_obj else era_label
        is_current = bool(
            med_obj is not None
            and int(med_obj.get("active", 1)) == 1
            and cur_display
            and era_label.lower() == cur_display.lower()
        )
        group_id = f"id:{mid}" if mid else (mkey or f"base:{base_name.lower()}")
        ekey = (group_id, era_label.lower())
        return ekey, mid, base_name, era_label, is_current

    for day_str, day_ps in pulses_by_day.items():
        era_tooks: dict[tuple[str, str], list[datetime]] = defaultdict(list)
        era_drops: dict[tuple[str, str], list[datetime]] = defaultdict(list)
        for p in day_ps:
            dt = _parse_iso(str(p.get("occurred_at") or ""))
            for ev in _pulse_med_events(p):
                if ev["event"] not in _POSITIVE_MED_EVENTS:
                    continue
                resolved = _era_for_event(ev)
                if resolved is None:
                    continue
                ekey, mid, base_name, era_label, is_current = resolved
                if ekey not in era_meta:
                    era_meta[ekey] = (mid, base_name, era_label, is_current)
                era_taken_days[ekey].add(day_str)
                if ev["event"] == "wearing_off":
                    era_wear_counts[ekey] += 1
                    if dt is not None:
                        era_drops[ekey].append(dt)
                elif ev["event"] == "crash":
                    era_crash_counts[ekey] += 1
                    if dt is not None:
                        era_drops[ekey].append(dt)
                elif ev["event"] == "took_med" and dt is not None:
                    era_tooks[ekey].append(dt)
        for ekey, drops in era_drops.items():
            tooks = era_tooks.get(ekey)
            if tooks and drops:
                diff_h = (min(drops) - min(tooks)).total_seconds() / 3600.0
                if 0.5 <= diff_h <= 18.0:
                    era_lags[ekey].append(round(diff_h, 1))

    dose_eras: list[dict[str, Any]] = []
    for ekey, (mid, base_name, era_label, is_current) in era_meta.items():
        taken_dates = sorted(era_taken_days[ekey])
        if not taken_dates:
            continue
        rows = [day_map[d] for d in taken_dates if d in day_map]
        metrics = _summary_metrics(rows)
        wear_n = int(era_wear_counts[ekey])
        crash_n = int(era_crash_counts[ekey])
        dose_eras.append(
            {
                "med_id": mid,
                "med_base_name": base_name,
                "era_label": era_label,
                "is_current": bool(is_current),
                "first_date": taken_dates[0],
                "last_date": taken_dates[-1],
                "days_taken": len(taken_dates),
                "wearing_off_count": wear_n,
                "crash_count": crash_n,
                "drop_count": wear_n + crash_n,
                "avg_hours_to_drop": _avg(era_lags.get(ekey) or []),
                "focus": metrics["focus"],
                "mood": metrics["mood"],
                "energy": metrics["energy"],
            }
        )
    dose_eras.sort(
        key=lambda x: (0 if x["is_current"] else 1, -int(x["last_date"].replace("-", "")), -x["days_taken"])
    )

    if filter_mkey:
        dose_eras = [e for e in dose_eras if str(e.get("med_id") or "") == clean_filter_med_id]

    # Titration milestones & Before/After comparison windows (±7d and ±14d)
    all_changes = sorted(
        [c for c in (medication_changes or []) if isinstance(c, dict) and str(c.get("effective_date") or "").strip()],
        key=lambda c: (str(c.get("effective_date") or "")[:10], str(c.get("created_at") or "")),
    )
    window_changes = [
        c for c in all_changes if since_win <= str(c.get("effective_date") or "")[:10] <= today_str[:10]
    ]
    if filter_mkey:
        window_changes = [c for c in window_changes if str(c.get("med_id") or "") == clean_filter_med_id]

    pulses_all_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in pulses:
        pulses_all_by_day[str(p["local_date"])[:10]].append(p)

    def _slice_stats(start_iso: str, end_iso: str, target_med_key: str) -> dict[str, Any]:
        slice_days = [r for d, r in day_map.items() if start_iso <= d <= end_iso and r["has_signal"]]
        drop_entries = 0
        crash_entries = 0
        target_lags: list[float] = []
        overall_lags: list[float] = []
        for d_iso, day_ps in pulses_all_by_day.items():
            if not (start_iso <= d_iso <= end_iso):
                continue
            took_by_k: dict[str, list[datetime]] = defaultdict(list)
            drop_by_k: dict[str, list[datetime]] = defaultdict(list)
            all_t: list[datetime] = []
            all_d: list[datetime] = []
            for p in day_ps:
                p_evs = _pulse_med_events(p)
                p_is_crash = any(ev["event"] == "crash" for ev in p_evs) or "crash" in (p.get("tags") or [])
                p_is_wear = any(ev["event"] == "wearing_off" for ev in p_evs)
                if p_is_crash or p_is_wear:
                    drop_entries += 1
                    if p_is_crash:
                        crash_entries += 1
                dt = _parse_iso(str(p.get("occurred_at") or ""))
                if not dt:
                    continue
                for ev in p_evs:
                    mkey, _mid, _mname, _mtype = _canonical_med_key(ev, meds_by_id, meds_by_name)
                    if ev["event"] == "took_med":
                        all_t.append(dt)
                        if mkey:
                            took_by_k[mkey].append(dt)
                    elif ev["event"] in {"wearing_off", "crash"}:
                        all_d.append(dt)
                        if mkey:
                            drop_by_k[mkey].append(dt)
            if target_med_key and took_by_k.get(target_med_key) and drop_by_k.get(target_med_key):
                dh = (min(drop_by_k[target_med_key]) - min(took_by_k[target_med_key])).total_seconds() / 3600.0
                if 0.5 <= dh <= 18.0:
                    target_lags.append(round(dh, 1))
            if all_t and all_d:
                dh = (min(all_d) - min(all_t)).total_seconds() / 3600.0
                if 0.5 <= dh <= 18.0:
                    overall_lags.append(round(dh, 1))
        cal_days = max(1, (date.fromisoformat(end_iso) - date.fromisoformat(start_iso)).days + 1)
        return {
            "start_date": start_iso,
            "end_date": end_iso,
            "calendar_days": cal_days,
            "logged_days": len(slice_days),
            "focus": _avg([r["focus"] for r in slice_days if r["focus"] is not None]),
            "mood": _avg([r["mood"] for r in slice_days if r["mood"] is not None]),
            "energy": _avg([r["energy"] for r in slice_days if r["energy"] is not None]),
            "drop_entries": drop_entries,
            "crash_entries": crash_entries,
            "avg_hours_to_drop": _avg(target_lags if target_lags else overall_lags),
        }

    def _diff_opt(a: float | None, b: float | None, digits: int = 2) -> float | None:
        if a is None or b is None:
            return None
        return round(a - b, digits)

    titration_comparisons: list[dict[str, Any]] = []
    for ch in window_changes:
        eff_str = str(ch.get("effective_date") or "")[:10]
        try:
            eff_d = date.fromisoformat(eff_str)
        except ValueError:
            continue
        direction, short_tag, title = _format_titration_labels(ch)
        mid = str(ch.get("med_id") or "").strip()
        target_mkey = f"id:{mid}" if mid else ""

        windows_out: dict[str, dict[str, Any]] = {}
        for span in (7, 14):
            before_start = (eff_d - timedelta(days=span)).isoformat()
            before_end = (eff_d - timedelta(days=1)).isoformat()
            after_start = eff_d.isoformat()
            after_end = min(today, eff_d + timedelta(days=span - 1)).isoformat()
            before_st = _slice_stats(before_start, before_end, target_mkey)
            after_st = _slice_stats(after_start, after_end, target_mkey)
            b_drops = int(before_st["drop_entries"])
            a_drops = int(after_st["drop_entries"])
            drop_pct: int | None
            if b_drops > 0:
                drop_pct = round(100 * (a_drops - b_drops) / b_drops)
            elif a_drops == 0:
                drop_pct = 0
            else:
                drop_pct = None
            windows_out[str(span)] = {
                "span_days": span,
                "before": before_st,
                "after": after_st,
                "deltas": {
                    "focus": _diff_opt(after_st["focus"], before_st["focus"], 2),
                    "mood": _diff_opt(after_st["mood"], before_st["mood"], 2),
                    "energy": _diff_opt(after_st["energy"], before_st["energy"], 2),
                    "drop_entries": a_drops - b_drops,
                    "drop_pct_change": drop_pct,
                    "avg_hours_to_drop": _diff_opt(
                        after_st["avg_hours_to_drop"], before_st["avg_hours_to_drop"], 1
                    ),
                },
            }

        titration_comparisons.append(
            {
                "id": str(ch.get("id") or ""),
                "med_id": mid,
                "med_name": str(ch.get("med_name") or ""),
                "change_type": str(ch.get("change_type") or "dose_changed"),
                "prev_dose": str(ch.get("prev_dose") or ""),
                "next_dose": str(ch.get("next_dose") or ""),
                "effective_date": eff_str,
                "note": str(ch.get("note") or ""),
                "direction": direction,
                "short_tag": short_tag,
                "title": title,
                "windows": windows_out,
            }
        )

    med_comparison = {
        "sufficient": len(med_days) >= 4 and len(nomed_days) >= 4,
        "multi_med": multi_med,
        "med": _summary_metrics(med_days),
        "no_med": _summary_metrics(nomed_days),
        "by_medication": by_medication,
        "dose_eras": dose_eras,
        "combinations": combinations,
        "avg_hours_to_drop": _avg(med_lag_hours),
        "top_feel_tags": [
            {"tag": tag, "label": MED_FEEL_LABELS.get(tag, tag), "count": cnt}
            for tag, cnt in med_feel_counts.most_common(6)
        ],
        "med_protein_split": {
            "sufficient": len(med_with_protein) >= 4 and len(med_no_protein) >= 4,
            "with_protein": _summary_metrics(med_with_protein),
            "without_protein": _summary_metrics(med_no_protein),
        },
        "med_caffeine_split": {
            "sufficient": len(med_with_caffeine) >= 4 and len(med_no_caffeine) >= 4,
            "with_caffeine": _summary_metrics(med_with_caffeine),
            "without_caffeine": _summary_metrics(med_no_caffeine),
        },
    }

    # Within-day time-of-day breakdown (scoped to filter_med days when filtered)
    buckets: dict[str, list[dict[str, Any]]] = {"morning": [], "afternoon": [], "evening": []}
    crash_pulses = 0
    for p in scoped_pulses_win:
        b = _time_bucket(
            str(p.get("time_label") or ""),
            str(p.get("occurred_at") or ""),
            str(p.get("tz") or tz_name or "UTC"),
        )
        buckets[b].append(p)
        p_is_c, _p_is_w = _pulse_drop_flags(p, day_map.get(str(p["local_date"])[:10]))
        if p_is_c:
            crash_pulses += 1

    time_of_day = {
        name: {
            "count": len(items),
            "focus": _avg([p["focus"] for p in items if p.get("focus") in {1, 2, 3} and _pulse_meets_cutoff(p, slot_cuts["focus"])]),
            "mood": _avg([p["mood"] for p in items if p.get("mood") in {1, 2, 3} and _pulse_meets_cutoff(p, slot_cuts["mood"])]),
            "energy": _avg([p["energy"] for p in items if p.get("energy") in {1, 2, 3} and _pulse_meets_cutoff(p, slot_cuts["energy"])]),
        }
        for name, items in buckets.items()
    }

    # Activity signals (grouped by normalized activity label when logged >=2 times)
    act_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in scoped_pulses_win:
        act = str(p.get("activity") or "").strip().lower()
        if act:
            act_groups[act].append(p)
    activity_signals: list[dict[str, Any]] = []
    for act, items in act_groups.items():
        if len(items) >= 2:
            activity_signals.append(
                {
                    "activity": act,
                    "count": len(items),
                    "focus": _avg([p["focus"] for p in items if p.get("focus") in {1, 2, 3} and _pulse_meets_cutoff(p, slot_cuts["focus"])]),
                    "mood": _avg([p["mood"] for p in items if p.get("mood") in {1, 2, 3} and _pulse_meets_cutoff(p, slot_cuts["mood"])]),
                    "energy": _avg([p["energy"] for p in items if p.get("energy") in {1, 2, 3} and _pulse_meets_cutoff(p, slot_cuts["energy"])]),
                }
            )
    activity_signals.sort(key=lambda x: x["count"], reverse=True)

    # Context tag correlations across both built-in AND custom user/research tags
    tag_label_map: dict[str, str] = {**CONTEXT_TAG_LABELS, **MED_FEEL_LABELS}
    for ut in user_tags or []:
        tag_label_map[str(ut["slug"])] = str(ut["label"])
    observed_tags = {t for r in scoped_logged_win for t in r["context_tags"]}
    for t in observed_tags:
        tag_label_map.setdefault(t, t.replace("_", " ").capitalize())

    min_sig_days = 2 if (filter_mkey and len(scoped_logged_win) < 12) else 4
    context_signals: list[dict[str, Any]] = []
    for tag, label in tag_label_map.items():
        with_t = [r for r in scoped_logged_win if tag in r["context_tags"]]
        without_t = [r for r in scoped_logged_win if tag not in r["context_tags"]]
        if len(with_t) >= min_sig_days and len(without_t) >= min_sig_days:
            f_with = _avg([r["focus"] for r in with_t if r["focus"] is not None])
            f_out = _avg([r["focus"] for r in without_t if r["focus"] is not None])
            m_with = _avg([r["mood"] for r in with_t if r["mood"] is not None])
            m_out = _avg([r["mood"] for r in without_t if r["mood"] is not None])
            e_with = _avg([r["energy"] for r in with_t if r["energy"] is not None])
            e_out = _avg([r["energy"] for r in without_t if r["energy"] is not None])
            f_delta = round(f_with - f_out, 2) if f_with is not None and f_out is not None else None
            m_delta = round(m_with - m_out, 2) if m_with is not None and m_out is not None else None
            e_delta = round(e_with - e_out, 2) if e_with is not None and e_out is not None else None
            mags = []
            if resolved_facets["focus"]["enabled"]:
                mags.append(abs(f_delta or 0))
            if resolved_facets["mood"]["enabled"]:
                mags.append(abs(m_delta or 0))
            if resolved_facets["energy"]["enabled"]:
                mags.append(abs(e_delta or 0))
            best_mag = max(mags) if mags else max(abs(f_delta or 0), abs(m_delta or 0), abs(e_delta or 0))
            context_signals.append(
                {
                    "tag": tag,
                    "label": label,
                    "days_with": len(with_t),
                    "days_without": len(without_t),
                    "focus_with": f_with,
                    "focus_without": f_out,
                    "focus_delta": f_delta,
                    "mood_with": m_with,
                    "mood_without": m_out,
                    "mood_delta": m_delta,
                    "energy_with": e_with,
                    "energy_without": e_out,
                    "energy_delta": e_delta,
                    "magnitude": round(best_mag, 2),
                }
            )
    context_signals.sort(key=lambda x: x["magnitude"], reverse=True)

    # Finalize Post-Dose Response Curve & Crash-Window Fingerprint (F2)
    post_dose_buckets: list[dict[str, Any]] = []
    for bkey, _blabel, _lo, _hi in post_dose_bucket_defs:
        raw_b = post_dose_buckets_raw[bkey]
        post_dose_buckets.append(
            {
                "key": raw_b["key"],
                "label": raw_b["label"],
                "count": raw_b["count"],
                "focus": _avg(raw_b["focus_vals"]),
                "mood": _avg(raw_b["mood_vals"]),
                "energy": _avg(raw_b["energy_vals"]),
                "crash_count": raw_b["crash_count"],
                "wear_off_count": raw_b["wear_off_count"],
                "drop_count": raw_b["drop_count"],
            }
        )

    post_dose_total_entries = sum(b["count"] for b in post_dose_buckets)
    populated_curve_buckets = [b for b in post_dose_buckets if b["focus"] is not None or b["mood"] is not None]
    peak_focus_bucket = ""
    focus_buckets = [b for b in post_dose_buckets if b["focus"] is not None]
    if len(focus_buckets) >= 2:
        peak_focus_bucket = max(focus_buckets, key=lambda b: (b["focus"], b["count"]))["label"]
    post_dose_curve = {
        "sufficient": len(populated_curve_buckets) >= 2,
        "total_entries": post_dose_total_entries,
        "peak_focus_window": peak_focus_bucket,
        "buckets": post_dose_buckets,
    }

    # Crash-Window Fingerprint (typical clock window, post-dose window, co-occurring tags vs baseline)
    typical_clock_window = ""
    if drop_hours_local:
        best_start_h = max(
            range(24),
            key=lambda h: (
                sum(1 for x in drop_hours_local if x == h or x == (h + 1) % 24),
                -abs(h - (sum(drop_hours_local) / len(drop_hours_local))),
            ),
        )
        end_h = (best_start_h + 2) % 24
        s_str = _format_hour_12(best_start_h)
        e_str = _format_hour_12(end_h)
        if s_str[-2:] == e_str[-2:]:
            typical_clock_window = f"{s_str[:-3]}–{e_str}"
        else:
            typical_clock_window = f"{s_str}–{e_str}"

    drop_buckets = [b for b in post_dose_buckets if b["drop_count"] > 0]
    typical_post_dose_window = (
        max(drop_buckets, key=lambda b: (b["drop_count"], b["crash_count"]))["label"]
        if drop_buckets
        else ""
    )

    crash_day_rows = [r for r in logged_win if r["local_date"] in crash_day_set]
    baseline_med_rows = [r for r in med_days if r["local_date"] not in crash_day_set]
    baseline_rows = baseline_med_rows if baseline_med_rows else [
        r for r in logged_win if r["local_date"] not in crash_day_set
    ]
    crash_tag_counts: Counter[str] = Counter()
    for r in crash_day_rows:
        for t in r["context_tags"]:
            if t and t != "crash":
                crash_tag_counts[t] += 1
    baseline_tag_counts: Counter[str] = Counter()
    for r in baseline_rows:
        for t in r["context_tags"]:
            if t and t != "crash":
                baseline_tag_counts[t] += 1

    co_occurring_tags: list[dict[str, Any]] = []
    if crash_day_rows:
        min_hits = 2 if len(crash_day_rows) >= 2 else 1
        for tag, cnt in crash_tag_counts.items():
            if cnt < min_hits:
                continue
            c_pct = round(100 * cnt / len(crash_day_rows))
            b_pct = round(100 * baseline_tag_counts[tag] / len(baseline_rows)) if baseline_rows else 0
            lift = c_pct - b_pct
            if lift > 0 or not baseline_rows:
                co_occurring_tags.append(
                    {
                        "tag": tag,
                        "label": tag_label_map.get(tag, tag.replace("_", " ").capitalize()),
                        "crash_days": cnt,
                        "crash_pct": c_pct,
                        "baseline_pct": b_pct,
                        "lift_pct": lift,
                    }
                )
        co_occurring_tags.sort(key=lambda x: (-x["lift_pct"], -x["crash_days"], x["label"]))

    fp_parts: list[str] = []
    if drop_pulses_fp > 0:
        where_bits: list[str] = []
        if typical_clock_window:
            where_bits.append(f"around {typical_clock_window}")
        if typical_post_dose_window:
            where_bits.append(f"{typical_post_dose_window} post-dose")
        elif med_lag_hours:
            where_bits.append(f"~{_avg(med_lag_hours)}h post-dose")
        if where_bits:
            fp_parts.append(f"Drops cluster {' ('.join(where_bits)}{')' if len(where_bits) > 1 else ''}")
        else:
            fp_parts.append(f"{drop_pulses_fp} wear-off/crash {'entry' if drop_pulses_fp == 1 else 'entries'} logged")
        if co_occurring_tags:
            top_t = co_occurring_tags[:2]
            tag_desc = ", ".join(
                f"{t['label']} ({t['crash_pct']}% vs {t['baseline_pct']}% baseline)"
                if baseline_rows
                else f"{t['label']} ({t['crash_pct']}%)"
                for t in top_t
            )
            fp_parts.append(f"most paired with {tag_desc}")

    crash_fingerprint = {
        "has_signal": drop_pulses_fp > 0,
        "crash_pulses": exact_crash_pulses_fp,
        "drop_pulses": drop_pulses_fp,
        "crash_days": len(crash_day_rows),
        "typical_clock_window": typical_clock_window,
        "typical_post_dose_window": typical_post_dose_window,
        "avg_hours_to_drop": _avg(med_lag_hours),
        "top_tags": co_occurring_tags[:4],
        "summary": "; ".join(fp_parts) + "." if fp_parts else "",
    }

    # Experiment summaries
    checkins_by_exp: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in checkins:
        checkins_by_exp[str(c["experiment_id"])].append(c)

    enriched_experiments: list[dict[str, Any]] = []
    rotate_ready: list[dict[str, Any]] = []

    for exp in experiments:
        eid = exp["id"]
        effort_key = normalize_effort(exp.get("lift"))
        c_list = checkins_by_exp.get(eid) or []
        done_dates = {c["local_date"] for c in c_list if c["status"] in {"done", "partial"}}
        partial_dates = {c["local_date"] for c in c_list if c["status"] == "partial"}
        skipped_dates = {c["local_date"] for c in c_list if c["status"] == "skipped"}

        start_d = date.fromisoformat(exp["start_date"][:10])
        start_iso = start_d.isoformat()
        elapsed_days = max(1, (today - start_d).days + 1)
        target_days = int(exp.get("target_days") or 7)
        target_end_date = (start_d + timedelta(days=max(1, target_days) - 1)).isoformat()
        days_remaining = max(0, target_days - elapsed_days)
        cycle_done = sum(1 for d in done_dates if d >= start_iso)
        cycle_partial = sum(1 for d in partial_dates if d >= start_iso)
        cycle_logged = sum(1 for d in (done_dates | skipped_dates) if d >= start_iso)

        # Consecutive done/partial days ending today (or yesterday if today is still unlogged)
        current_streak = 0
        today_iso = today.isoformat()
        if today_iso in done_dates:
            cursor = today
            while cursor.isoformat() in done_dates:
                current_streak += 1
                cursor -= timedelta(days=1)
        elif today_iso not in skipped_dates:
            cursor = today - timedelta(days=1)
            while cursor.isoformat() in done_dates:
                current_streak += 1
                cursor -= timedelta(days=1)

        # Matched 7-day pre-trial baseline [start_d - 7d .. start_d - 1d],
        # falling back to non-done logged days when the pre-trial week has <2 rated days.
        pre_start = (start_d - timedelta(days=7)).isoformat()
        pre_end = (start_d - timedelta(days=1)).isoformat()
        if int(exp.get("rotated_count") or 0) > 0:
            on_days = [day_map[d] for d in done_dates if d >= start_iso and d in day_map]
        else:
            on_days = [day_map[d] for d in done_dates if d in day_map]

        pre_trial_days = [
            r
            for d, r in day_map.items()
            if pre_start <= d <= pre_end
            and d not in done_dates
            and r["has_signal"]
            and any(r[slot] is not None for slot in FACET_SLOTS)
        ]
        all_off_rated = [
            r
            for d, r in day_map.items()
            if d not in done_dates
            and r["has_signal"]
            and any(r[slot] is not None for slot in FACET_SLOTS)
        ]
        all_off_days = (
            all_off_rated
            if all_off_rated
            else [r for d, r in day_map.items() if d not in done_dates and r["has_signal"]]
        )

        use_pre_trial = len(pre_trial_days) >= 2
        off_days = pre_trial_days if use_pre_trial else all_off_days
        baseline_mode = "pre_trial_7d" if use_pre_trial else "all_off_days"
        baseline_label = "Pre-trial 7d" if use_pre_trial else "Non-done days"

        focus_on = _avg([r["focus"] for r in on_days if r["focus"] is not None])
        focus_off = _avg([r["focus"] for r in off_days if r["focus"] is not None])
        mood_on = _avg([r["mood"] for r in on_days if r["mood"] is not None])
        mood_off = _avg([r["mood"] for r in off_days if r["mood"] is not None])
        energy_on = _avg([r["energy"] for r in on_days if r["energy"] is not None])
        energy_off = _avg([r["energy"] for r in off_days if r["energy"] is not None])

        impact = {
            "sufficient": len(on_days) >= 2 and len(off_days) >= 2,
            "baseline_mode": baseline_mode,
            "baseline_label": baseline_label,
            "baseline_start": pre_start if use_pre_trial else "",
            "baseline_end": pre_end if use_pre_trial else "",
            "pre_trial_days": len(pre_trial_days),
            "on_days": len(on_days),
            "off_days": len(off_days),
            "focus_on": focus_on,
            "focus_off": focus_off,
            "focus_delta": _diff_opt(focus_on, focus_off, 2),
            "mood_on": mood_on,
            "mood_off": mood_off,
            "mood_delta": _diff_opt(mood_on, mood_off, 2),
            "energy_on": energy_on,
            "energy_off": energy_off,
            "energy_delta": _diff_opt(energy_on, energy_off, 2),
        }

        today_checkin = next((c for c in c_list if c["local_date"] == today_str[:10]), None)
        ready_for_verdict = (
            exp["status"] == "active"
            and (elapsed_days >= target_days or cycle_logged >= max(4, target_days - 2))
        )
        is_rotate_ready = (
            exp["status"] == "shelved"
            and bool(exp.get("rotate_after_date"))
            and str(exp["rotate_after_date"])[:10] <= today_str[:10]
        )

        item = {
            **exp,
            "effort": effort_key,
            "goal_label": (GOALS.get(exp["goal"]) or {}).get("short", "General"),
            "effort_label": (EFFORTS.get(effort_key) or {}).get("short", "Low"),
            "target_end_date": target_end_date,
            "elapsed_days": elapsed_days,
            "days_remaining": days_remaining,
            "current_streak": current_streak,
            "cycle_done": cycle_done,
            "cycle_partial": cycle_partial,
            "cycle_logged": cycle_logged,
            "total_done": len(done_dates),
            "done_dates": sorted(done_dates),
            "partial_dates": sorted(partial_dates),
            "today_status": today_checkin["status"] if today_checkin else "",
            "ready_for_verdict": ready_for_verdict,
            "rotate_ready": is_rotate_ready,
            "impact": impact,
            "recent_dates": [
                {
                    "date": (today - timedelta(days=o)).isoformat(),
                    "status": next(
                        (
                            c["status"]
                            for c in c_list
                            if c["local_date"] == (today - timedelta(days=o)).isoformat()
                        ),
                        "",
                    ),
                }
                for o in range(6, -1, -1)
            ],
        }
        enriched_experiments.append(item)
        if is_rotate_ready:
            rotate_ready.append(item)

    # Objective Mood Pattern Observation
    mood_14_vals = [
        r["mood"] for d, r in day_map.items() if d >= since_14 and r["mood"] is not None
    ]
    low_mood_14 = sum(1 for m in mood_14_vals if m <= 1.25)
    avg_mood_14 = _avg(mood_14_vals)
    mood_watch_active = len(mood_14_vals) >= 5 and low_mood_14 >= 5 and (avg_mood_14 or 3) <= 1.45
    mood_lbl = resolved_facets["mood"]["label"]
    mood_low_lbl = resolved_facets["mood"]["options"]["1"]
    mood_watch = {
        "active": mood_watch_active,
        "heavy_days_14": low_mood_14,
        "logged_mood_days_14": len(mood_14_vals),
        "avg_mood_14": avg_mood_14,
        "message": (
            f"{mood_lbl} logged as {mood_low_lbl} on {low_mood_14} of the last {len(mood_14_vals)} logged days "
            f"(avg {avg_mood_14}/3). Included in the Doctor Summary if you want to review it with a clinician."
            if mood_watch_active
            else ""
        ),
    }

    return {
        "today": today_str[:10],
        "window_days": window_days,
        "active_med_filter": active_med_filter,
        "facets": resolved_facets,
        "coverage": {
            "logged_7": logged_7,
            "logged_14": logged_14,
            "logged_window": len(logged_win),
            "scoped_logged_days": len(scoped_logged_win),
            "pulses_7": pulses_7,
            "total_pulses_window": len(pulses_win),
            "crash_pulses_window": crash_pulses,
        },
        "averages_window": _summary_metrics(scoped_logged_win),
        "series": series,
        "med_comparison": med_comparison,
        "medication_changes": window_changes,
        "titration_comparisons": titration_comparisons,
        "post_dose_curve": post_dose_curve,
        "crash_fingerprint": crash_fingerprint,
        "time_of_day": time_of_day,
        "activity_signals": activity_signals,
        "context_signals": context_signals,
        "experiments": enriched_experiments,
        "rotate_ready": rotate_ready,
        "mood_watch": mood_watch,
    }


def build_prescriber_summary_markdown(
    *,
    profile: dict[str, Any],
    analytics: dict[str, Any],
    daily_logs: list[dict[str, Any]],
    pulses: list[dict[str, Any]],
    medications: list[dict[str, Any]] | None = None,
    medication_changes: list[dict[str, Any]] | None = None,
    facet_config: dict[str, Any] | None = None,
) -> str:
    today = analytics["today"]
    win = analytics["window_days"]
    cov = analytics["coverage"]
    avg = analytics["averages_window"]
    med = analytics["med_comparison"]
    tod = analytics["time_of_day"]
    exps = analytics["experiments"]
    facets = _resolve_facets(facet_config or analytics.get("facets"))
    f_lbl = facets["focus"]["label"]
    m_lbl = facets["mood"]["label"]
    e_lbl = facets["energy"]["label"]
    scale_parts = []
    for slot in FACET_SLOTS:
        sp = facets[slot]
        if sp["enabled"]:
            o = sp["options"]
            scale_parts.append(f"{sp['label']} 1={o['1']} / 2={o['2']} / 3={o['3']}")

    lines: list[str] = [
        f"# {f_lbl}, {m_lbl} & Medication Summary ({win} Days ending {today})",
        "",
        f"> Self-tracked timestamped log (1–3 scales: {'; '.join(scale_parts)}).",
        "",
    ]
    reset_notes = [
        f"{facets[s]['label']} started fresh on `{facets[s]['effective_from'][:10]}`"
        for s in FACET_SLOTS
        if facets[s]["enabled"] and facets[s].get("effective_from")
    ]
    if reset_notes:
        lines.append(f"> Scale note: {'; '.join(reset_notes)}. Earlier entries under previous labels are excluded from those averages.")
        lines.append("")

    active_meds = [m for m in (medications or []) if int(m.get("active", 1)) == 1]
    if active_meds:
        med_items: list[str] = []
        for m in active_meds:
            label = f"{m.get('name', '')} {m.get('dose', '')}".strip()
            note_txt = str(m.get("notes") or "").strip()
            mtype = str(m.get("med_type") or "").strip().lower()
            type_lbl = MED_TYPE_LABELS.get(mtype, "")
            if note_txt:
                label = f"{label} ({note_txt})"
            if type_lbl:
                label = f"{label} [{type_lbl}]"
            if label:
                med_items.append(label)
        if med_items:
            lines.append(f"**Medications on file:** {', '.join(med_items)}")
            lines.append("")
    elif profile.get("med_name") or profile.get("med_typical_dose"):
        med_desc = f"{profile.get('med_name', '')} {profile.get('med_typical_dose', '')}".strip()
        lines.append(f"**Medication on file:** {med_desc}")
        lines.append("")

    lines.extend(
        [
            "## Overview",
            f"- **Days with entries:** {cov['logged_window']} of last {win} days ({cov['total_pulses_window']} timestamped entries)",
            f"- **Overall averages:** {f_lbl} `{avg['focus'] or '—'}/3`, {m_lbl} `{avg['mood'] or '—'}/3`, {e_lbl} `{avg['energy'] or '—'}/3`",
        ]
    )
    if analytics["mood_watch"]["active"]:
        mw = analytics["mood_watch"]
        lines.append(
            f"- **{m_lbl} trend (last 14d):** Rated *{facets['mood']['options']['1']}* on **{mw['heavy_days_14']} of {mw['logged_mood_days_14']}** logged days (avg `{mw['avg_mood_14']}/3`)."
        )
    lines.append("")

    profile_notes = str(profile.get("notes") or "").strip()
    if profile_notes:
        lines.extend(
            [
                "## Background & Context Notes",
                profile_notes,
                "",
            ]
        )

    lines.append("## Medication vs. No-Medication Days")
    if med["med"]["days"] == 0 and med["no_med"]["days"] == 0:
        lines.append("- No medication status logged in this window.")
    else:
        m = med["med"]
        nm = med["no_med"]
        lines.append(
            f"- **Med days ({m['days']}):** {f_lbl} `{m['focus'] or '—'}/3`, {m_lbl} `{m['mood'] or '—'}/3`, {e_lbl} `{m['energy'] or '—'}/3`"
        )
        lines.append(
            f"- **No-med days ({nm['days']}):** {f_lbl} `{nm['focus'] or '—'}/3`, {m_lbl} `{nm['mood'] or '—'}/3`, {e_lbl} `{nm['energy'] or '—'}/3`"
        )
        if med.get("by_medication"):
            for bm in med["by_medication"]:
                count_parts = [f"taken {bm.get('days_taken', bm['days'])}d"]
                if bm.get("days_skipped"):
                    count_parts.append(f"skipped {bm['days_skipped']}d")
                if bm.get("wearing_off_count"):
                    count_parts.append(f"{bm['wearing_off_count']} wearing-off")
                if bm.get("crash_count"):
                    count_parts.append(f"{bm['crash_count']} crash")
                type_prefix = f"{bm['med_type_label']}; " if bm.get("med_type_label") else ""
                tags_s = ", ".join(f"{t['label']} ({t['count']}x)" for t in bm.get("top_feel_tags") or [])
                without_b = bm.get("without") or {}
                vs_part = ""
                if without_b.get("days", 0) > 0:
                    vs_part = (
                        f" · without ({without_b['days']}d): "
                        f"Focus `{without_b.get('focus') or '—'}/3`, Mood `{without_b.get('mood') or '—'}/3`"
                    )
                suffix = f" — feel: {tags_s}" if tags_s else ""
                lines.append(
                    f"- **{bm['med_name']}** ({type_prefix}{', '.join(count_parts)}): "
                    f"{f_lbl} `{bm['focus'] or '—'}/3`, {m_lbl} `{bm['mood'] or '—'}/3`, {e_lbl} `{bm['energy'] or '—'}/3`"
                    f"{vs_part}{suffix}"
                )
        if med.get("combinations") and len(med["combinations"]) >= 2:
            lines.append("")
            lines.append("### Daily Medication Combinations")
            for combo in med["combinations"]:
                lines.append(
                    f"- **{combo['label']} ({combo['days']}d):** "
                    f"{f_lbl} `{combo['focus'] or '—'}/3`, {m_lbl} `{combo['mood'] or '—'}/3`, {e_lbl} `{combo['energy'] or '—'}/3`"
                )
        dose_eras = med.get("dose_eras") or []
        era_counts_by_med: Counter[str] = Counter(
            str(e.get("med_id") or e.get("med_base_name") or "").lower() for e in dose_eras
        )
        has_multi_era = any(cnt >= 2 for cnt in era_counts_by_med.values())
        if has_multi_era:
            lines.append("")
            lines.append("### Dose-Era Breakdown")
            for era in dose_eras:
                tag_txt = "current" if era.get("is_current") else "prior"
                dur_txt = f", ~{era['avg_hours_to_drop']}h duration" if era.get("avg_hours_to_drop") is not None else ""
                lines.append(
                    f"- **{era['era_label']}** ({tag_txt}, {era['first_date']} to {era['last_date']}, {era['days_taken']}d"
                    f", {era['drop_count']} drops{dur_txt}): "
                    f"{f_lbl} `{era['focus'] or '—'}/3`, {m_lbl} `{era['mood'] or '—'}/3`, {e_lbl} `{era['energy'] or '—'}/3`"
                )
        titrations = analytics.get("titration_comparisons") or []
        if not titrations and medication_changes:
            titrations = [
                {
                    "effective_date": str(c.get("effective_date") or "")[:10],
                    "title": _format_titration_labels(c)[2],
                    "note": str(c.get("note") or ""),
                }
                for c in medication_changes[:6]
            ]
        if titrations:
            lines.append("")
            lines.append("### Regimen & Titration Changes")
            for tc in titrations:
                note_s = f" — {tc['note']}" if tc.get("note") else ""
                lines.append(f"- `{tc['effective_date']}` **{tc['title']}**{note_s}")
        if med.get("avg_hours_to_drop") is not None:
            lines.append(f"- **Average time from dose to wearing-off/crash entry:** `{med['avg_hours_to_drop']} hrs`")
        if med["top_feel_tags"]:
            tags_str = ", ".join(f"{t['label']} ({t['count']}x)" for t in med["top_feel_tags"])
            lines.append(f"- **Reported med effects:** {tags_str}")
        if med["med_protein_split"]["sufficient"]:
            wp = med["med_protein_split"]["with_protein"]
            np_ = med["med_protein_split"]["without_protein"]
            lines.append(
                f"- **Med + morning protein ({wp['days']}d) vs. without ({np_['days']}d):** "
                f"Mood `{wp['mood'] or '—'}` vs `{np_['mood'] or '—'}`, Focus `{wp['focus'] or '—'}` vs `{np_['focus'] or '—'}`"
            )
        if med["med_caffeine_split"]["sufficient"]:
            wc = med["med_caffeine_split"]["with_caffeine"]
            nc = med["med_caffeine_split"]["without_caffeine"]
            lines.append(
                f"- **Med + caffeine ({wc['days']}d) vs. no caffeine ({nc['days']}d):** "
                f"Mood `{wc['mood'] or '—'}` vs `{nc['mood'] or '—'}`, Energy `{wc['energy'] or '—'}` vs `{nc['energy'] or '—'}`"
            )
    lines.append("")

    if cov["total_pulses_window"] > 0:
        lines.append("## Within-Day Timing")
        for label, key in (("Morning", "morning"), ("Afternoon", "afternoon"), ("Evening", "evening")):
            b = tod[key]
            if b["count"] > 0:
                lines.append(
                    f"- **{label} ({b['count']} entries):** Focus `{b['focus'] or '—'}`, Mood `{b['mood'] or '—'}`, Energy `{b['energy'] or '—'}`"
                )
        if cov["crash_pulses_window"] > 0:
            lines.append(f"- **Crash / rebound entries:** {cov['crash_pulses_window']}")
        pdc = analytics.get("post_dose_curve") or {}
        if pdc.get("sufficient"):
            b_strs = [
                f"{b['label']} F `{b['focus'] if b['focus'] is not None else '—'}`/M `{b['mood'] if b['mood'] is not None else '—'}`"
                + (f" ({b['drop_count']} drop{'s' if b['drop_count'] != 1 else ''})" if b.get("drop_count") else "")
                for b in pdc.get("buckets") or []
                if b.get("count", 0) > 0
            ]
            if b_strs:
                lines.append(f"- **Post-dose response curve:** {' · '.join(b_strs)}")
        cfp = analytics.get("crash_fingerprint") or {}
        if cfp.get("has_signal") and cfp.get("summary"):
            lines.append(f"- **Crash / wear-off fingerprint:** {cfp['summary']}")
        lines.append("")

    kept = [e for e in exps if e["status"] in {"playbook", "shelved"}]
    archived = [e for e in exps if e["status"] == "archived"]
    active = [e for e in exps if e["status"] == "active"]
    lines.append("## Habits & Experiments")
    if kept:
        lines.append("**Kept (Habits / Paused for later):**")
        for e in kept:
            extra = f" — {e['verdict_note']}" if e.get("verdict_note") else ""
            lines.append(f"- {e['title']} (Effort: {e['effort_label']}, {e['total_done']} days done){extra}")
    if active:
        lines.append("**Currently testing:**")
        for e in active:
            lines.append(f"- {e['title']} (day {e['elapsed_days']}/{e['target_days']}, {e['cycle_done']} done)")
    if archived:
        lines.append("**Archived:**")
        for e in archived[:8]:
            extra = f" — {e['verdict_note']}" if e.get("verdict_note") else ""
            lines.append(f"- {e['title']}{extra}")
    if not (kept or active or archived):
        lines.append("- No interventions tested yet.")
    lines.append("")

    pulse_notes = [
        f"- `{p['local_date']} {p.get('time_label', '')}`"
        + (f" [{p['activity']}]" if p.get("activity") else "")
        + (f": {p['note']}" if p.get("note") else "")
        for p in pulses[:15]
        if str(p.get("note") or "").strip() or str(p.get("activity") or "").strip()
    ]
    legacy_notes = [
        f"- `{d['local_date']}`: {d['note']}"
        for d in daily_logs[:10]
        if str(d.get("note") or "").strip()
    ]
    if pulse_notes or legacy_notes:
        lines.append("## Recent Timestamped Notes")
        lines.extend((pulse_notes + legacy_notes)[:12])
        lines.append("")

    return "\n".join(lines)
