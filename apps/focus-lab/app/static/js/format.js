import {
  detectBrowserTimezone,
  getEffectiveTimezone,
  getTimezoneHeaders,
  syncTimezoneCookie as syncCoreTimezoneCookie,
} from "toolbox-ui";

export const FALLBACK_TAGS = [
  { slug: "bad_sleep", label: "Rough sleep", category: "context" },
  { slug: "good_sleep", label: "Good sleep", category: "context" },
  { slug: "ate_protein", label: "Ate protein", category: "context" },
  { slug: "skipped_meal", label: "Skipped meal", category: "context" },
  { slug: "caffeine", label: "Caffeine", category: "context" },
  { slug: "got_outside", label: "Outside", category: "context" },
  { slug: "moved", label: "Moved", category: "context" },
  { slug: "phone_spiral", label: "Screen spiral", category: "context" },
  { slug: "in_flow", label: "In flow", category: "context" },
  { slug: "stuck", label: "Stuck", category: "context" },
  { slug: "smooth", label: "Smooth", category: "feel" },
  { slug: "flat", label: "Flat", category: "feel" },
  { slug: "wired", label: "Wired", category: "feel" },
  { slug: "anxious", label: "Anxious", category: "feel" },
  { slug: "no_appetite", label: "No appetite", category: "feel" },
  { slug: "headache", label: "Headache", category: "feel" },
];

export const FACET_SLOTS = ["focus", "mood", "energy"];

export const GOAL_FILTERS = [
  ["all", "All"],
  ["start", "Starting"],
  ["focus", "Focus"],
  ["mood", "Mood"],
  ["meds", "Med Effects"],
  ["sleep", "Sleep"],
];

export const GOAL_SHORT_TEXT = {
  start: "Starting",
  focus: "Focus",
  mood: "Mood",
  meds: "Med Effects",
  sleep: "Sleep",
  custom: "General",
};

export const EXPERIMENT_STATUS_TEXT = {
  active: "Active",
  playbook: "Habit",
  shelved: "Paused",
  archived: "Archived",
};

export const MED_EVENT_TEXT = {
  no_med: "No Med",
  took_med: "Took Med",
  kicking_in: "Kicking In",
  peaking: "Peaking",
  wearing_off: "Wearing Off",
  crash: "Crash",
};

export const MED_TYPE_TEXT = {
  stimulant: "Stimulant",
  non_stimulant: "Non-Stimulant",
  antidepressant: "Antidepressant",
  mood: "Antidepressant",
  mood_anxiety: "Anxiety / Sleep",
  anxiety_sleep: "Anxiety / Sleep",
  sleep: "Sleep",
  supplement: "Supplement",
  other: "Other",
};

export const TAB_ORDER = ["log", "lab", "habits", "patterns", "setup"];
export const ALL_PANELS = ["log", "lab", "habits", "patterns", "setup", "doctor"];
export const VALID_WINDOWS = new Set([14, 30, 60, 90]);

export function defaultFacetConfig() {
  return {
    facets: {
      focus: { label: "Focus", options: { 1: "Low", 2: "Okay", 3: "High" }, enabled: true, effective_from: "" },
      mood: { label: "Mood", options: { 1: "Low", 2: "Flat", 3: "Good" }, enabled: true, effective_from: "" },
      energy: { label: "Energy", options: { 1: "Low", 2: "Steady", 3: "Wired" }, enabled: true, effective_from: "" },
    },
    show_meds: null,
    history: [],
  };
}

export function normalizeFacetConfig(raw) {
  const base = defaultFacetConfig();
  if (!raw || typeof raw !== "object") return base;
  const src = raw.facets && typeof raw.facets === "object" ? raw.facets : raw;
  for (const slot of FACET_SLOTS) {
    const item = src?.[slot];
    if (!item || typeof item !== "object") continue;
    const cur = base.facets[slot];
    if (typeof item.label === "string" && item.label.trim()) cur.label = item.label.trim().slice(0, 24);
    if (item.options && typeof item.options === "object") {
      for (const k of ["1", "2", "3"]) {
        const v = item.options[k] ?? item.options[Number(k)];
        if (typeof v === "string" && v.trim()) cur.options[k] = v.trim().slice(0, 20);
      }
    }
    if ("enabled" in item) cur.enabled = Boolean(item.enabled);
    if (typeof item.effective_from === "string") cur.effective_from = item.effective_from.trim();
  }
  if ("show_meds" in raw) {
    base.show_meds = raw.show_meds === null || raw.show_meds === undefined ? null : Boolean(raw.show_meds);
  }
  if (Array.isArray(raw.history)) {
    base.history = raw.history.filter((h) => h && typeof h === "object");
  }
  return base;
}

export function titleCaseLabel(raw) {
  return String(raw || "")
    .trim()
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export function experimentStatusLabel(status) {
  const key = String(status || "").trim().toLowerCase();
  return EXPERIMENT_STATUS_TEXT[key] || titleCaseLabel(key);
}

export function experimentStatusBadgeClass(status) {
  const key = String(status || "").trim().toLowerCase();
  if (key === "playbook") return "badge badge-ok";
  if (key === "active") return "badge badge-accent";
  return "badge";
}

export function normalizeMedTypeForSelect(raw) {
  const t = String(raw || "stimulant").trim().toLowerCase();
  if (t === "mood") return "antidepressant";
  if (t === "mood_anxiety" || t === "sleep") return "anxiety_sleep";
  if (t === "other") return "supplement";
  if (["stimulant", "non_stimulant", "antidepressant", "anxiety_sleep", "supplement"].includes(t)) {
    return t;
  }
  return "supplement";
}

export function isStimulantMed(med) {
  return String(med?.med_type || "").trim().toLowerCase() === "stimulant";
}

export function medButtonsFor(med) {
  if (isStimulantMed(med)) {
    return [
      ["no_med", "Skipped"],
      ["took_med", "Took"],
      ["wearing_off", "Wearing off"],
      ["crash", "Crash"],
    ];
  }
  return [
    ["took_med", "Took"],
    ["no_med", "Skipped"],
  ];
}

export function formatMedEventPill(ev) {
  const name = String(ev?.med_name || "").trim();
  const kind = String(ev?.event || "").trim().toLowerCase();
  if (!name) return MED_EVENT_TEXT[kind] || titleCaseLabel(kind);
  if (kind === "took_med") return `Took ${name}`;
  if (kind === "no_med") return `Skipped ${name}`;
  if (kind === "wearing_off") return `${name} Wearing Off`;
  if (kind === "crash") return `${name} Crash`;
  if (kind === "kicking_in") return `${name} Kicking In`;
  if (kind === "peaking") return `${name} Peaking`;
  return `${MED_EVENT_TEXT[kind] || titleCaseLabel(kind)} · ${name}`;
}

export function medEventBadgeClass(kind) {
  if (kind === "no_med") return "badge badge-med-skip";
  if (kind === "crash") return "badge badge-danger";
  if (kind === "wearing_off") return "badge badge-warn";
  return "badge badge-accent";
}

export function pulseMedEventsList(item) {
  if (Array.isArray(item?.med_events) && item.med_events.length) {
    return item.med_events.filter((e) => e && e.event);
  }
  if (item?.med_event) {
    return [
      {
        med_id: item.med_id || "",
        med_name: item.med_name || "",
        med_type: "",
        event: item.med_event,
      },
    ];
  }
  return [];
}

export function medDisplayName(med) {
  if (!med) return "";
  return `${med.name || ""} ${med.dose || ""}`.trim();
}

export function buildMedPayloadFromDraft(draft, medsList) {
  if (!medsList.length) {
    const ev = String(draft.med_event || "").trim();
    return {
      med_event: ev,
      med_id: "",
      med_name: "",
      med_events: ev ? [{ med_id: "", med_name: "", med_type: "", event: ev }] : [],
    };
  }
  const events = [];
  const map = draft.med_events || {};
  for (const med of medsList) {
    const ev = String(map[med.id] || "").trim();
    if (!ev) continue;
    events.push({
      med_id: String(med.id || "").startsWith("__legacy__:") ? "" : String(med.id || ""),
      med_name: med._unspecified ? "" : medDisplayName(med),
      med_type: med.med_type || "",
      event: ev,
    });
  }
  const primary = events.find((e) => e.med_type === "stimulant") || events[0] || null;
  return {
    med_event: primary ? primary.event : "",
    med_id: primary ? primary.med_id : "",
    med_name: primary ? primary.med_name : "",
    med_events: events,
  };
}

export function detectClientTimezone() {
  return detectBrowserTimezone();
}

export function syncTimezoneCookie() {
  const tz = getEffectiveTimezone();
  syncCoreTimezoneCookie(tz);
  return tz;
}

export function tzHeaders(extra = {}) {
  return { ...getTimezoneHeaders(), ...extra };
}

export function shortTzAbbr(tzName, occurredAt = "") {
  if (!tzName) return "";
  try {
    const dt = occurredAt ? new Date(occurredAt) : new Date();
    const safeDt = Number.isNaN(dt.getTime()) ? new Date() : dt;
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: tzName,
      timeZoneName: "short",
    }).formatToParts(safeDt);
    return parts.find((p) => p.type === "timeZoneName")?.value || tzName;
  } catch {
    return tzName;
  }
}

export function localDateIso(d = new Date()) {
  if (
    arguments.length === 0 &&
    typeof globalThis.Temporal !== "undefined" &&
    globalThis.Temporal.Now?.plainDateISO
  ) {
    try {
      return globalThis.Temporal.Now.plainDateISO().toString();
    } catch {
      /* fall through */
    }
  }
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function localTimeHHMM(d = new Date()) {
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

export function formatClock(hhmm) {
  if (!hhmm || !hhmm.includes(":")) return "";
  const [hStr, mStr] = hhmm.split(":");
  const h = Number(hStr);
  if (Number.isNaN(h)) return hhmm;
  const suffix = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 || 12;
  return `${h12}:${mStr} ${suffix}`;
}

const SHORT_DAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

export function formatReminderDays(daysOfWeek) {
  if (!Array.isArray(daysOfWeek) || !daysOfWeek.length || daysOfWeek.length >= 7) {
    return "Daily";
  }
  const norm = [...new Set(daysOfWeek.map((d) => Number(d)).filter((d) => d >= 0 && d <= 6))].sort(
    (a, b) => a - b,
  );
  if (!norm.length || norm.length === 7) return "Daily";
  if (norm.length === 5 && norm.join(",") === "1,2,3,4,5") return "Weekdays";
  if (norm.length === 2 && norm.join(",") === "0,6") return "Weekends";
  return norm.map((d) => SHORT_DAY_NAMES[d]).join(", ");
}

export function formatReminderSchedule(rem, { compact = false } = {}) {
  const clock = formatClock(rem?.time_hhmm || rem?.time || "");
  const days = formatReminderDays(rem?.days_of_week);
  if (!clock) return days;
  if (compact && days === "Daily") return clock;
  return `${clock} · ${days}`;
}

export function shiftDate(iso, deltaDays) {
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d + deltaDays);
  return localDateIso(dt);
}

export function humanDateLabel(iso) {
  const today = localDateIso();
  if (iso === today) return "Today's entries";
  if (iso === shiftDate(today, -1)) return "Yesterday's entries";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  return dt.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

export function effortDisplay(effort) {
  const e = String(effort || "low").toLowerCase();
  if (e === "high") return "Effort: High";
  if (e === "medium" || e === "light") return "Effort: Medium";
  return "Effort: Low";
}

export function fmtScore(val) {
  if (val == null || val === "") return "—";
  const n = Number(val);
  return Number.isFinite(n) ? n.toFixed(2) : "—";
}

export function fmtDelta(val) {
  if (val == null || !Number.isFinite(Number(val))) return "";
  const n = Number(val);
  return `${n > 0 ? "+" : ""}${n.toFixed(2)}`;
}

export function pulseTimestampMs(pulse) {
  if (!pulse) return null;
  if (pulse.occurred_at) {
    const parsed = Date.parse(pulse.occurred_at);
    if (Number.isFinite(parsed)) return parsed;
  }
  if (pulse.local_date && pulse.time_label && pulse.time_label.includes(":")) {
    const [y, m, d] = String(pulse.local_date).slice(0, 10).split("-").map(Number);
    const [hh, mm] = String(pulse.time_label).split(":").map(Number);
    const dt = new Date(y, (m || 1) - 1, d || 1, Number.isFinite(hh) ? hh : 12, Number.isFinite(mm) ? mm : 0);
    if (!Number.isNaN(dt.getTime())) return dt.getTime();
  }
  return null;
}

export function formatElapsedDuration(ms) {
  if (!Number.isFinite(ms) || ms < 0) return "";
  const totalMins = Math.floor(ms / 60_000);
  if (totalMins < 1) return "just now";
  const hrs = Math.floor(totalMins / 60);
  const mins = totalMins % 60;
  if (hrs === 0) return `${mins}m ago`;
  return mins > 0 ? `${hrs}h ${mins}m ago` : `${hrs}h ago`;
}

export function formatPostDoseDelta(diffHours) {
  if (!Number.isFinite(diffHours) || diffHours < 0.1 || diffHours > 18) return "";
  const rounded = Math.round(diffHours * 10) / 10;
  const txt = Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
  return `+${txt}h`;
}

export function weekdayLetter(iso) {
  if (!iso || iso.length < 10) return "";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return "";
  return ["S", "M", "T", "W", "T", "F", "S"][dt.getDay()] || "";
}

export function prettyShortDate(iso) {
  if (!iso || iso.length < 10) return iso || "";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

export function pulseTimeOfDayBucket(pulse) {
  let hh = -1;
  const tl = String(pulse?.time_label || "");
  if (tl.includes(":")) {
    const parsed = Number(tl.split(":")[0]);
    if (Number.isFinite(parsed)) hh = parsed;
  }
  if (hh < 0 && pulse?.occurred_at) {
    const dt = new Date(pulse.occurred_at);
    if (!Number.isNaN(dt.getTime())) hh = dt.getHours();
  }
  if (hh < 0) return "afternoon";
  if (hh < 12) return "morning";
  if (hh < 17) return "afternoon";
  return "evening";
}

export function buildOccurredAtIso(localDateStr, hhmmStr) {
  const [y, m, d] = String(localDateStr || localDateIso()).split("-").map(Number);
  const [hh, mm] = String(hhmmStr || localTimeHHMM()).split(":").map(Number);
  const dt = new Date(y, (m || 1) - 1, d || 1, Number.isFinite(hh) ? hh : 12, Number.isFinite(mm) ? mm : 0);
  return Number.isNaN(dt.getTime()) ? new Date().toISOString() : dt.toISOString();
}
