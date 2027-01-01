/* Health Tracker — Pure Formatters, Unit Conversions, Badges & Quick-Fill Parsers */

import {
  AUTO_RULE_LABELS,
  BP_LAG_AUTO_RULES,
  KM_PER_MI,
  LB_PER_KG,
  LOWER_IS_BETTER_METRICS,
  METRIC_LABELS,
  SLEEP_LAG_AUTO_RULES,
  WEEKDAY_MAP,
  state,
} from "./state.js";

export function currentProfile() {
  return state.dashboard?.profile || {};
}

export function isMetric(prof = currentProfile()) {
  return Boolean(prof && prof.units === "metric");
}

export function lbToDisplay(lb, prof = currentProfile()) {
  if (lb === null || lb === undefined || lb === "") return null;
  const n = Number(lb);
  if (Number.isNaN(n)) return null;
  return isMetric(prof) ? Number((n / LB_PER_KG).toFixed(1)) : Number(n.toFixed(1));
}

export function displayWeightToLb(val, units = "us") {
  if (val === null || val === undefined || val === "") return null;
  const n = Number(val);
  if (Number.isNaN(n)) return null;
  return units === "metric" ? Number((n * LB_PER_KG).toFixed(1)) : Number(n.toFixed(1));
}

export function formatWeight(lb, prof = currentProfile()) {
  const v = lbToDisplay(lb, prof);
  if (v === null) return "—";
  return `${v.toFixed(1)} ${isMetric(prof) ? "kg" : "lb"}`;
}

export function formatWeightDelta(deltaLb, prof = currentProfile()) {
  if (deltaLb === null || deltaLb === undefined) return "";
  const val = isMetric(prof) ? Number((Number(deltaLb) / LB_PER_KG).toFixed(1)) : Number(deltaLb);
  return `${val > 0 ? "+" : ""}${val} ${isMetric(prof) ? "kg" : "lb"}`;
}

export function formatDistance(mi, prof = currentProfile()) {
  if (mi === null || mi === undefined) return "";
  return isMetric(prof) ? `${(Number(mi) * KM_PER_MI).toFixed(1)} km` : `${mi} mi`;
}

export function formatBpReading(systolic, diastolic, pulse = null) {
  const hasSys = systolic !== null && systolic !== undefined && systolic !== "";
  const hasDia = diastolic !== null && diastolic !== undefined && diastolic !== "";
  const hasPulse = pulse !== null && pulse !== undefined && pulse !== "";
  const bpPart =
    hasSys && hasDia
      ? `${systolic}/${diastolic} mmHg`
      : hasSys || hasDia
        ? `${hasSys ? systolic : "—"}/${hasDia ? diastolic : "—"} mmHg`
        : "";
  if (bpPart && hasPulse) return `${bpPart} · pulse ${pulse} bpm`;
  if (bpPart) return bpPart;
  if (hasPulse) return `Pulse ${pulse} bpm`;
  return "Incomplete reading — click Edit";
}

export function formatSignedInt(n) {
  const num = Math.round(Number(n));
  if (num > 0) return `+${num}`;
  return String(num);
}

export function formatFileSize(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatQuickRepeatMeta(item) {
  const m = item?.metrics || {};
  if (m.kcal) return `~${Math.round(m.kcal)} kcal`;
  if (m.duration_min) return `${Math.round(m.duration_min)}m`;
  if (m.caffeine_mg) return `${Math.round(m.caffeine_mg)}mg`;
  if (m.std_drinks) return `${m.std_drinks} drk`;
  if (m.protein_g) return `${Math.round(m.protein_g)}g pro`;
  return "";
}

export const TIMELINE_TYPE_LABELS = Object.freeze({
  bp: "BP",
  sleep: "Sleep",
  weight: "Weight",
  checkin: "Check-in",
  meal: "Meal",
  activity: "Activity",
  caffeine: "Caffeine",
  alcohol: "Alcohol",
  symptom: "Symptom",
  water: "Water",
  note: "Note",
});

export function formatTimelineTypeLabel(rawType) {
  const key = String(rawType || "").trim().toLowerCase();
  if (!key) return "Note";
  if (Object.hasOwn(TIMELINE_TYPE_LABELS, key)) return TIMELINE_TYPE_LABELS[key];
  const clean = key.replaceAll("_", " ");
  return clean.charAt(0).toUpperCase() + clean.slice(1);
}

export function createTimelineTypeBadge(rawType, kind = "entry") {
  const key = String(rawType || "").trim().toLowerCase() || (kind === "vital" ? "vital" : "note");
  const badge = document.createElement("span");
  badge.className = "tl-type-badge";
  badge.dataset.tlType = key;
  badge.dataset.tlKind = kind === "vital" ? "vital" : "entry";

  const dot = document.createElement("span");
  dot.className = "tl-type-dot";
  dot.setAttribute("aria-hidden", "true");

  const label = document.createElement("span");
  label.className = "tl-type-label";
  label.textContent = formatTimelineTypeLabel(key);

  badge.append(dot, label);
  return badge;
}

export function formatTimelineTags(tags, entryType = "") {
  const typeNorm = String(entryType || "").trim().toLowerCase().replaceAll("_", " ");
  const typeLabelNorm = formatTimelineTypeLabel(entryType).toLowerCase();
  const seen = new Set();
  const out = [];
  for (const raw of tags || []) {
    const clean = String(raw || "").trim().replaceAll("_", " ").replace(/\s+/g, " ");
    if (!clean) continue;
    const norm = clean.toLowerCase();
    if (norm === typeNorm || norm === typeLabelNorm || seen.has(norm)) continue;
    seen.add(norm);
    out.push(clean);
  }
  return out;
}

export function toTimeInputValue(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  const m24 = s.match(/^(\d{1,2}):(\d{2})(?::\d{2})?$/);
  if (m24) {
    const hh = Number(m24[1]);
    const mm = Number(m24[2]);
    if (hh >= 0 && hh <= 23 && mm >= 0 && mm <= 59) {
      return `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
    }
    return "";
  }
  const m12 = s.match(/^(\d{1,2}):(\d{2})\s*([ap]\.?m\.?)$/i);
  if (m12) {
    let hh = Number(m12[1]);
    const mm = Number(m12[2]);
    const isPm = m12[3].toLowerCase().startsWith("p");
    if (hh >= 1 && hh <= 12 && mm >= 0 && mm <= 59) {
      if (isPm && hh !== 12) hh += 12;
      if (!isPm && hh === 12) hh = 0;
      return `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
    }
  }
  return "";
}

export function formatClockTime(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  const norm24 = toTimeInputValue(s);
  if (!norm24) return s;
  const hh = Number(norm24.slice(0, 2));
  const mm = norm24.slice(3, 5);
  const ampm = hh >= 12 ? "PM" : "AM";
  const h12 = hh % 12 || 12;
  return `${h12}:${mm} ${ampm}`;
}

export function formatSleepSummary(v) {
  const bits = [];
  if (v.sleep_hours !== null && v.sleep_hours !== undefined && v.sleep_hours !== "") {
    const hrs = Number(v.sleep_hours);
    bits.push(`${v.sleep_hours} ${hrs === 1 ? "hr" : "hrs"}`);
  }
  const bed = formatClockTime(v.bedtime);
  const wake = formatClockTime(v.wake_time);
  if (bed && wake) {
    bits.push(`${bed}–${wake}`);
  } else if (bed) {
    bits.push(`bed ${bed}`);
  } else if (wake) {
    bits.push(`woke ${wake}`);
  }
  if (v.sleep_quality) bits.push(`quality ${v.sleep_quality}/5`);
  if (v.awakenings) {
    const n = Number(v.awakenings);
    bits.push(`${v.awakenings} ${n === 1 ? "wakeup" : "wakeups"}`);
  }
  if (v.hrv_ms !== null && v.hrv_ms !== undefined && v.hrv_ms !== "") bits.push(`HRV ${v.hrv_ms} ms`);
  if (v.resting_hr !== null && v.resting_hr !== undefined && v.resting_hr !== "") bits.push(`RHR ${v.resting_hr}`);
  return bits.length ? bits.join(" · ") : "Incomplete sleep log — click Edit";
}

export function formatCheckinSummary(v) {
  const bits = [];
  if (v?.energy !== null && v?.energy !== undefined && v?.energy !== "") bits.push(`Energy ${v.energy}/5`);
  if (v?.mood !== null && v?.mood !== undefined && v?.mood !== "") bits.push(`Mood ${v.mood}/5`);
  if (v?.stress !== null && v?.stress !== undefined && v?.stress !== "") bits.push(`Stress ${v.stress}/5`);
  return bits.length ? bits.join(" · ") : "Incomplete check-in — click Edit";
}

export const MED_SCHEDULE_LABELS = Object.freeze({
  morning: "Morning",
  evening: "Evening",
  bedtime: "Bedtime",
  with_meals: "With Meals",
  prn: "As Needed",
});

export const MED_WEEKDAY_SHORT = Object.freeze({
  monday: "Mon",
  tuesday: "Tue",
  wednesday: "Wed",
  thursday: "Thu",
  friday: "Fri",
  saturday: "Sat",
  sunday: "Sun",
});

export function formatMedScheduleLabel(slot, scheduleDay = "") {
  const key = String(slot || "").trim().toLowerCase();
  if (key === "weekly") {
    const dayKey = String(scheduleDay || "").trim().toLowerCase();
    const shortDay = Object.hasOwn(MED_WEEKDAY_SHORT, dayKey)
      ? MED_WEEKDAY_SHORT[dayKey]
      : dayKey
        ? dayKey.slice(0, 3).replace(/^\w/, (c) => c.toUpperCase())
        : "";
    return shortDay ? `Weekly · ${shortDay}` : "Weekly";
  }
  if (Object.hasOwn(MED_SCHEDULE_LABELS, key)) return MED_SCHEDULE_LABELS[key];
  const clean = key.replaceAll("_", " ").trim();
  if (!clean) return "Daily";
  return clean.replace(/\b\w/g, (c) => c.toUpperCase());
}

export function getMedScheduleStatus(st) {
  const total = Number(st?.total_count || (st?.meds || []).length || 0);
  const taken = Number(st?.taken_count || 0);
  if (total > 0 && taken >= total) return "taken";
  if (st?.overdue || st?.due_today) return "due";
  return "upcoming";
}

export function formatMedSingleStatus(st) {
  const status = getMedScheduleStatus(st);
  if (status === "taken") {
    return {
      text: "Taken",
      tone: "ok",
      title: st?.slot === "weekly" ? "Taken this week" : "Taken today",
    };
  }
  if (st?.overdue) {
    return { text: "Overdue", tone: "warm", title: "Weekly dose overdue" };
  }
  if (st?.due_today) {
    return {
      text: "Due today",
      tone: st?.slot === "weekly" ? "warm" : "muted",
      title: "",
    };
  }
  return { text: "", tone: "muted", title: "" };
}

export function formatMedStackProgress(st) {
  const total = Number(st?.total_count || (st?.meds || []).length || 0);
  const taken = Number(st?.taken_count || 0);
  if (total > 0 && taken >= total) {
    return { text: `${taken} of ${total} taken`, tone: "ok" };
  }
  const base = `${taken} of ${total} taken`;
  if (st?.overdue) return { text: `${base} · Overdue`, tone: "warm" };
  if (st?.slot === "weekly" && st?.due_today) return { text: `${base} · Due today`, tone: "warm" };
  return { text: base, tone: "muted" };
}

export function createMedScheduleBadge(slot, scheduleDay = "", status = "upcoming") {
  const badge = document.createElement("span");
  badge.className = "tl-type-badge med-schedule-badge";
  badge.dataset.medSlot = String(slot || "").trim().toLowerCase() || "morning";
  badge.dataset.medStatus = status || "upcoming";

  const dot = document.createElement("span");
  dot.className = "tl-type-dot";
  dot.setAttribute("aria-hidden", "true");

  const label = document.createElement("span");
  label.className = "tl-type-label";
  label.textContent = formatMedScheduleLabel(slot, scheduleDay);

  badge.append(dot, label);
  return badge;
}

export const LAB_FLAG_LABELS = Object.freeze({
  normal: "Normal",
  high: "High",
  low: "Low",
  borderline: "Borderline",
  abnormal: "Abnormal",
  critical: "Critical",
});

export function formatLabFlagLabel(rawFlag) {
  const key = String(rawFlag || "").trim().toLowerCase();
  if (!key) return "Normal";
  if (Object.hasOwn(LAB_FLAG_LABELS, key)) return LAB_FLAG_LABELS[key];
  const clean = key.replaceAll("_", " ").replace(/\s+/g, " ");
  return clean.replace(/\b\w/g, (c) => c.toUpperCase());
}

export function getLabFlagToneClass(rawFlag) {
  const key = String(rawFlag || "").trim().toLowerCase();
  if (key === "abnormal" || key === "critical") return "pill-danger";
  if (key === "high" || key === "low" || key === "borderline") return "pill-warn";
  return "pill-ok";
}

export const LAB_FLAG_SEVERITY = Object.freeze({
  critical: 4,
  abnormal: 3,
  high: 2,
  low: 2,
  borderline: 1,
  normal: 0,
});

export function getLabFlagSeverity(rawFlag) {
  const key = String(rawFlag || "").trim().toLowerCase();
  if (!key) return 0;
  return Object.hasOwn(LAB_FLAG_SEVERITY, key) ? LAB_FLAG_SEVERITY[key] : 1;
}

export function computeLabDeltaNumeric(latest, prev) {
  if (!latest || !prev) return null;
  if (
    latest.value_num === null ||
    latest.value_num === undefined ||
    latest.value_num === "" ||
    prev.value_num === null ||
    prev.value_num === undefined ||
    prev.value_num === ""
  ) {
    return null;
  }
  const diff = Number(latest.value_num) - Number(prev.value_num);
  return Number.isFinite(diff) ? diff : null;
}

export function computeLabDeltaMagnitude(latest, prev) {
  const diff = computeLabDeltaNumeric(latest, prev);
  return diff === null ? null : Math.abs(diff);
}

export function formatStatusLabel(rawStatus) {
  const key = String(rawStatus || "").trim().toLowerCase();
  if (!key) return "";
  if (key === "playbook") return "Habit";
  return key.replaceAll("_", " ").replace(/\s+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function inferOutcomeLagDaysClient({
  target_metric = "",
  auto_detect_rule = "",
  title = "",
  rule_text = "",
  hypothesis = "",
} = {}) {
  const m = String(target_metric || "").trim().toLowerCase();
  const r = String(auto_detect_rule || "").trim().toLowerCase();
  if (
    m === "sleep_hours" ||
    m === "sleep_quality" ||
    m === "awakenings" ||
    m === "hrv_ms" ||
    m === "resting_hr"
  ) {
    if (SLEEP_LAG_AUTO_RULES.has(r)) return 1;
    if (
      /\b(night|evening|bed|bedtime|pre[- ]?bed|alcohol|caffeine|coffee|dinner|wind[- ]?down|brain\s*dump)\b/i.test(
        `${title} ${rule_text} ${hypothesis}`,
      )
    ) {
      return 1;
    }
  }
  if ((m === "bp_systolic" || m === "bp_diastolic") && BP_LAG_AUTO_RULES.has(r)) {
    return 1;
  }
  return 0;
}

export function formatHabitTimingLine(iv) {
  const rule = String(iv?.auto_detect_rule || "").trim();
  const hasLinkedMed = Boolean(iv?.regimen_id);
  const slotLabel = iv?.linked_med_slot ? formatMedScheduleLabel(iv.linked_med_slot) : "";
  const autoPart = hasLinkedMed
    ? `Auto: Today's ${slotLabel ? `${slotLabel} ` : ""}med log`
    : rule && Object.hasOwn(AUTO_RULE_LABELS, rule)
      ? `Auto: ${AUTO_RULE_LABELS[rule]}`
      : "Manual check-off";
  if (iv?.target_biomarker) {
    return `${autoPart} · Linked to Lab Results (${iv.target_biomarker})`;
  }
  const lag = Number(iv?.outcome_lag_days || 0);
  const metric = String(iv?.target_metric || "").toLowerCase();
  let timingPart = "Same-day metric";
  if (lag >= 1) {
    if (
      metric === "sleep_hours" ||
      metric === "sleep_quality" ||
      metric === "awakenings" ||
      metric === "hrv_ms" ||
      metric === "resting_hr"
    ) {
      const textBlob = `${iv?.title || ""} ${iv?.rule_text || ""} ${rule}`;
      const isEvening =
        /\b(night|evening|bed|bedtime|pre[- ]?bed|alcohol|dinner|wind[- ]?down|brain\s*dump|no_alcohol|dinner_before_1930)\b/i.test(
          textBlob,
        );
      const metricWord =
        metric === "awakenings"
          ? "awakenings"
          : metric === "hrv_ms"
            ? "HRV"
            : metric === "resting_hr"
              ? "resting HR"
              : "sleep";
      timingPart = `${isEvening ? "Tonight" : "Today"} → tomorrow's ${metricWord} (+${lag}d lag)`;
    } else if (metric === "bp_systolic" || metric === "bp_diastolic") {
      timingPart = `Today → next-morning BP (+${lag}d lag)`;
    } else {
      const mLbl = (iv?.metric_label || METRIC_LABELS[metric] || "metric").replace(/\s*\([^)]*\)/g, "").toLowerCase();
      timingPart = `Today → next-day ${mLbl} (+${lag}d lag)`;
    }
  }
  return `${autoPart} · ${timingPart}`;
}

export function extractDefaultTitleFromMarkdown(rawText, fallback = "Saved Note") {
  const src = String(rawText || "").trim();
  if (!src) return fallback;
  const headingMatch = src.match(/^#{1,6}\s+(.+)$/m);
  let candidate = headingMatch ? headingMatch[1] : "";
  if (!candidate) {
    for (const line of src.split(/\r?\n/)) {
      const cleaned = line.trim();
      if (cleaned && !/^[-*_]{3,}$/.test(cleaned)) {
        candidate = cleaned;
        break;
      }
    }
  }
  candidate = candidate
    .replace(/^[-*•]\s+/, "")
    .replace(/^\d+[.)]\s+/, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\*([^*]+)\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/[:;.\s]+$/, "")
    .trim();
  if (!candidate) return fallback;
  return candidate.length > 88 ? `${candidate.slice(0, 85).trimEnd()}…` : candidate;
}

export function getBubbleSelectedText(bodyEl) {
  try {
    const sel = window.getSelection?.();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) return "";
    const txt = sel.toString().trim();
    if (!txt) return "";
    const range = sel.getRangeAt(0);
    if (bodyEl && (bodyEl.contains(range.commonAncestorContainer) || range.intersectsNode(bodyEl))) {
      return txt;
    }
  } catch {
    /* ignore */
  }
  return "";
}

const SUPPLEMENT_KEYWORDS_RE =
  /\b(supplement|vitamin|vit\s+[a-ek]\d?|magnesium|omega[\s-]?3|fish\s+oil|creatine|probiotic|prebiotic|zinc|melatonin|electrolyte|ashwagandha|coq10|berberine|psyllium|collagen|iron|b12|b-complex|d3|k2|folate|l-theanine|theanine|glycinate|citrate|curcumin|turmeric|multivitamin|calcium|potassium|biotin|nac|taurine|fiber)\b/i;

export function parseMedQuickFill(rawText) {
  const src = String(rawText || "").trim();
  if (!src) return null;

  const notesParts = [];
  let work = src;

  // 1. Extract dose (e.g., "500mg", "2000 IU", "0.5 mg", "5/10 mg")
  let dose = "";
  const doseRe =
    /\b(\d+(?:\.\d+)?(?:\s*\/\s*\d+(?:\.\d+)?)?)\s*(mcg|mg|g|iu|ml|units?|meq|%|pills?|tabs?|tablets?|caps?|capsules?|drops?|sprays?|puffs?)\b/i;
  const doseMatch = work.match(doseRe);
  if (doseMatch) {
    const unitRaw = doseMatch[2];
    const unitNorm = /^iu$/i.test(unitRaw) ? "IU" : /^ml$/i.test(unitRaw) ? "mL" : unitRaw.toLowerCase();
    dose = `${doseMatch[1].replace(/\s+/g, "")} ${unitNorm}`;
    work = work.replace(doseMatch[0], " ");
  }

  // 2. Extract reason phrase ("for sleep", "for blood pressure", etc.)
  const reasonMatch = work.match(/\bfor\s+([^,.;]+)$/i);
  if (reasonMatch) {
    notesParts.push(`For ${reasonMatch[1].trim()}`);
    work = work.slice(0, reasonMatch.index).trim();
  }

  // 3. Detect kind
  const kind = SUPPLEMENT_KEYWORDS_RE.test(src) ? "supplement" : "medication";

  // 4. Detect schedule slot, weekday & frequency notes
  let schedule_slot = "morning";
  let schedule_day = "";

  const freqMatch = work.match(
    /\b(twice\s+(?:a\s+)?daily|two\s+times\s+(?:a\s+)?day|2x\s*(?:\/?\s*day|daily)|three\s+times\s+(?:a\s+)?day|3x\s*(?:\/?\s*day|daily)|every\s+other\s+day|bid|tid|qid)\b/i,
  );
  if (freqMatch) {
    const fTxt = freqMatch[0].trim();
    notesParts.unshift(fTxt.charAt(0).toUpperCase() + fTxt.slice(1));
  }

  const mealMatch = work.match(/\bwith\s+(?:meals?|food|dinner|breakfast|lunch)\b/i);
  if (mealMatch) {
    schedule_slot = "with_meals";
    if (!notesParts.some((p) => p.toLowerCase().includes(mealMatch[0].toLowerCase()))) {
      if (freqMatch) {
        notesParts[0] = `${notesParts[0]} ${mealMatch[0].toLowerCase()}`;
      } else {
        const mTxt = mealMatch[0].trim();
        notesParts.push(mTxt.charAt(0).toUpperCase() + mTxt.slice(1));
      }
    }
  } else if (/\b(prn|as\s+needed|when\s+needed|if\s+needed)\b/i.test(work)) {
    schedule_slot = "prn";
  } else if (
    /\b(weekly|once\s+a\s+week|every\s+(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun|monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b/i.test(
      work,
    )
  ) {
    schedule_slot = "weekly";
    const dayMatch = work.match(
      /\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues|tue|wed|thurs|thur|thu|fri|sat|sun)\b/i,
    );
    if (dayMatch) {
      schedule_day = WEEKDAY_MAP[dayMatch[1].toLowerCase()] || "friday";
    }
  } else if (/\b(bedtime|before\s+bed|at\s+night|qhs|hs)\b/i.test(work)) {
    schedule_slot = "bedtime";
  } else if (/\b(evening|pm|dinner|night)\b/i.test(work)) {
    schedule_slot = "evening";
  } else if (/\b(morning|am|breakfast|daily|once\s+daily|qday)\b/i.test(work)) {
    schedule_slot = "morning";
  }

  // 5. Strip schedule, frequency, dosage filler words to isolate clean medication/supplement name
  let cleanedName = work
    .replace(/^(?:take|add|start)\s+/i, "")
    .replace(
      /\b(twice\s+(?:a\s+)?daily|two\s+times\s+(?:a\s+)?day|three\s+times\s+(?:a\s+)?day|once\s+(?:a\s+)?(?:daily|day|week)|every\s+other\s+day|every\s+(?:morning|evening|night|day|monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues?|wed|thurs?|fri|sat|sun)|(?:on\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|with\s+(?:meals?|food|dinner|breakfast|lunch)|before\s+bed|at\s+(?:bedtime|night)|in\s+the\s+(?:morning|evening)|as\s+needed|when\s+needed|if\s+needed|2x\s*(?:\/?\s*day|daily)|3x\s*(?:\/?\s*day|daily)|daily|weekly|morning|evening|bedtime|prn|qhs|qday|bid|tid|qid|supplement|medication|rx)\b/gi,
      " ",
    );
  if (schedule_slot === "weekly") {
    cleanedName = cleanedName.replace(/(?:\bon\s+)?\b(?:mon|tues?|wed|thurs?|fri|sat|sun)\b/gi, " ");
  }
  cleanedName = cleanedName
    .replace(/^[\s,;:\-–—]+/g, "")
    .replace(/[\s,;:\-–—]+$/g, "")
    .replace(/\s+/g, " ")
    .trim();

  if (!cleanedName) {
    cleanedName = src.split(/[,;]/)[0].trim().slice(0, 80);
  }
  if (cleanedName === cleanedName.toLowerCase()) {
    cleanedName = cleanedName.replace(/\b[a-z]/g, (c) => c.toUpperCase());
  }

  return {
    name: cleanedName.slice(0, 120),
    kind,
    dose,
    schedule_slot,
    schedule_day,
    notes: notesParts.join(" · ").slice(0, 400),
  };
}

export function parseInterventionQuickFill(rawText) {
  const src = String(rawText || "").trim();
  if (!src) return null;

  let work = src;
  let duration_days = null;

  // 1. Duration (e.g., "14 days", "for 21 days", "3 weeks", "30d", "1 month")
  const durDaysMatch = work.match(/\b(?:for\s+)?(\d{1,3})\s*(?:days?|d)\b/i);
  const durWeeksMatch = work.match(/\b(?:for\s+)?(\d{1,2})\s*(?:weeks?|wks?)\b/i);
  const durMonthMatch = work.match(/\b(?:for\s+)?(\d)\s*(?:months?|mos?)\b/i);
  if (durDaysMatch) {
    duration_days = Math.max(5, Math.min(90, Number(durDaysMatch[1])));
    work = work.replace(durDaysMatch[0], " ");
  } else if (durWeeksMatch) {
    duration_days = Math.max(5, Math.min(90, Number(durWeeksMatch[1]) * 7));
    work = work.replace(durWeeksMatch[0], " ");
  } else if (durMonthMatch) {
    duration_days = Math.max(5, Math.min(90, Number(durMonthMatch[1]) * 30));
    work = work.replace(durMonthMatch[0], " ");
  }

  // 2. Target metric & hypothesis extraction
  let target_metric = "";
  let target_direction = "";
  let hypothesis = "";

  const targetClause = work.match(
    /(?:[,;]\s*|\s+)(?:target(?:ing)?|goal|(?:to\s+)?(?:improve|lower|reduce|decrease|drop|raise|increase|boost|stabilize)|for)\s+([^,;]+)$/i,
  );
  const metricText = targetClause ? targetClause[1] : src;
  const dirText = targetClause ? targetClause[0] : src;
  if (targetClause) {
    const rawClause = targetClause[0].replace(/^[,;\s]+/, "").trim();
    hypothesis = rawClause.charAt(0).toUpperCase() + rawClause.slice(1);
    work = work.slice(0, targetClause.index).trim();
  }

  const pickMetric = (txt) => {
    const t = txt.toLowerCase();
    if (/\b(awakenings?|wake\s*ups?|3\s*am|middle\s+of\s+(?:the\s+)?night)\b/.test(t)) return "awakenings";
    if (/\bhrv\b/.test(t)) return "hrv_ms";
    if (/\b(resting\s+hr|resting\s+heart|rhr)\b/.test(t)) return "resting_hr";
    if (/\b(symptoms?|headaches?|reflux|migraine)\b/.test(t)) return "symptom_count";
    if (/\b(sleep\s+quality|deep\s+sleep|restful)\b/.test(t)) return "sleep_quality";
    if (/\b(sleep|insomnia|rem)\b/.test(t)) return "sleep_hours";
    if (/\bdiastolic\b/.test(t)) return "bp_diastolic";
    if (/\b(bp|blood\s+pressure|systolic|hypertension)\b/.test(t)) return "bp_systolic";
    if (/\b(weight|lbs?|kg|body\s+fat)\b/.test(t)) return "weight_lb";
    if (/\b(active|steps|cardio|fitness|activity)\b/.test(t)) return "active_min";
    return "";
  };

  target_metric = pickMetric(metricText) || pickMetric(src) || "sleep_hours";
  if (/\b(lower|reduce|decrease|drop|cut|less)\b/i.test(dirText)) {
    target_direction = "lower";
  } else if (/\b(higher|increase|boost|raise|more)\b/i.test(dirText)) {
    target_direction = "higher";
  } else {
    target_direction = LOWER_IS_BETTER_METRICS.has(target_metric) ? "lower" : "higher";
  }

  // 3. Auto-detect rule inference
  const low = src.toLowerCase();
  let auto_detect_rule = "";
  if (/\bno\s+caffeine\b/.test(low) && /\b(1(?::00)?\s*pm|13(?::00)?)\b/.test(low)) {
    auto_detect_rule = "no_caffeine_after_13";
  } else if (/\bno\s+caffeine\b/.test(low) && /\b(2(?::00)?\s*pm|14(?::00)?)\b/.test(low)) {
    auto_detect_rule = "no_caffeine_after_14";
  } else if (/\b(no\s+alcohol|alcohol[\s-]free|dry\s+|zero\s+alcohol)\b/.test(low)) {
    auto_detect_rule = "no_alcohol";
  } else if (
    /\bwalk(?:ing)?\b/.test(low) &&
    (/\b(2[5-9]|[3-9]\d)\s*(?:m|min|mins|minutes?)\b/.test(low) || /\bhalf\s*(?:an?\s*)?hour\b/.test(low))
  ) {
    auto_detect_rule = "walk_30m";
  } else if (
    /\b(workout|exercise|run|jog|bike|cycling|active|cardio)\b/.test(low) &&
    /\b(2[5-9]|[3-9]\d)\s*(?:m|min|mins|minutes?)\b/.test(low)
  ) {
    auto_detect_rule = "activity_30m";
  } else if (/\bdinner\s+before\s+(?:7(?::30)?|19(?::30)?)\b/.test(low)) {
    auto_detect_rule = "dinner_before_1930";
  } else if (/\b1\d{2}\s*g\+?\s*protein\b|\bprotein\s*(?:>=?|over|at\s+least)?\s*1\d{2}\s*g\b/.test(low)) {
    auto_detect_rule = "protein_100g";
  } else if (/\bsodium\b/.test(low) && /\b(under|below|less|<|low)\b/.test(low)) {
    auto_detect_rule = "sodium_under_2300";
  } else if (/\b(7\+?\s*(?:h|hrs?|hours?)\s+sleep|sleep\s+(?:7|8)\+?\s*(?:h|hrs?|hours?))\b/.test(low)) {
    auto_detect_rule = "sleep_7h";
  }

  // 4. Clean title & rule text
  const status = /\b(proven|playbook|already\s+works)\b/i.test(low)
    ? "playbook"
    : /\b(idea|backlog|up\s+next|later)\b/i.test(low)
      ? "idea"
      : "testing";
  const cleanedCore = work
    .replace(/\b(proven\s+habit|playbook|experiment|trial|idea|backlog)\b/gi, " ")
    .replace(/^[\s,;:\-–—]+/g, "")
    .replace(/[\s,;:\-–—]+$/g, "")
    .replace(/\s+/g, " ")
    .trim();

  const title = (cleanedCore || src).slice(0, 140);
  const formattedTitle = title.charAt(0).toUpperCase() + title.slice(1);
  const rule_text = formattedTitle;

  if (!hypothesis && target_metric && METRIC_LABELS[target_metric]) {
    hypothesis = `Target: ${target_direction} ${METRIC_LABELS[target_metric]}`;
  }

  const outcome_lag_days = inferOutcomeLagDaysClient({
    target_metric,
    auto_detect_rule,
    title: formattedTitle,
    rule_text,
    hypothesis,
  });

  return {
    title: formattedTitle,
    rule_text,
    status,
    target_metric,
    target_direction,
    auto_detect_rule,
    outcome_lag_days,
    duration_days: duration_days ?? 14,
    hypothesis,
  };
}
