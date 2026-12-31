import {
  getEffectiveTimezone,
  getTimezoneHeaders,
  syncTimezoneCookie as syncCoreTimezoneCookie,
} from "toolbox-ui";

export const TAB_ORDER = ["experiments", "habits"];
export const ALL_PANELS = ["experiments", "detail", "habits"];
export const VALID_WINDOWS = new Set([14, 30, 60, 90]);
export const FACET_SLOTS = ["focus", "mood", "energy"];

export const FALLBACK_TAGS = [
  { slug: "good_sleep", label: "Good sleep", category: "context" },
  { slug: "ate_protein", label: "Protein", category: "context" },
  { slug: "caffeine", label: "Caffeine", category: "context" },
  { slug: "moved", label: "Moved", category: "context" },
  { slug: "got_outside", label: "Outside", category: "context" },
  { slug: "stressed", label: "Stressed", category: "context" },
];

export const REMINDER_DAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const WEEKDAY_LETTERS = ["S", "M", "T", "W", "T", "F", "S"];

export const GOAL_SHORT_TEXT = {
  start: "Starting",
  focus: "Focus",
  mood: "Mood",
  sleep: "Sleep",
  energy: "Energy",
  custom: "Custom",
};

export const EXPERIMENT_STATUS_TEXT = {
  active: "Testing",
  queued: "Queued",
  playbook: "Habit",
  shelved: "Paused",
  archived: "Archived",
};

export function effortDisplay(effort) {
  const e = String(effort || "low").trim().toLowerCase();
  if (e === "high" || e === "big") return "Effort: High";
  if (e === "medium" || e === "med") return "Effort: Medium";
  return "Effort: Low";
}

export function experimentStatusLabel(status) {
  return EXPERIMENT_STATUS_TEXT[status] || titleCaseLabel(status);
}

export function experimentStatusBadgeClass(status) {
  if (status === "active") return "badge badge-accent";
  if (status === "queued") return "badge";
  if (status === "playbook") return "badge badge-ok";
  if (status === "shelved") return "badge badge-warn";
  return "badge";
}

export function detectClientTimezone() {
  return getEffectiveTimezone();
}

export function syncTimezoneCookie() {
  syncCoreTimezoneCookie();
}

export function tzHeaders(extra = {}) {
  return { ...getTimezoneHeaders(), ...(extra && typeof extra === "object" ? extra : {}) };
}

export function defaultFacetConfig() {
  return {
    facets: {
      focus: { label: "Focus", options: { 1: "Low", 2: "Okay", 3: "High" }, enabled: true, effective_from: "" },
      mood: { label: "Mood", options: { 1: "Low", 2: "Flat", 3: "Good" }, enabled: true, effective_from: "" },
      energy: { label: "Energy", options: { 1: "Low", 2: "Steady", 3: "Wired" }, enabled: true, effective_from: "" },
    },
    show_meds: false,
    history: [],
  };
}

export function normalizeFacetConfig(raw) {
  const base = defaultFacetConfig();
  if (!raw || typeof raw !== "object") return base;
  const srcF = raw.facets && typeof raw.facets === "object" ? raw.facets : {};
  for (const slot of FACET_SLOTS) {
    const sp = srcF[slot];
    if (!sp || typeof sp !== "object") continue;
    const opts = sp.options && typeof sp.options === "object" ? sp.options : {};
    base.facets[slot] = {
      label: String(sp.label || base.facets[slot].label).trim() || base.facets[slot].label,
      options: {
        1: String(opts["1"] || base.facets[slot].options["1"]).trim() || base.facets[slot].options["1"],
        2: String(opts["2"] || base.facets[slot].options["2"]).trim() || base.facets[slot].options["2"],
        3: String(opts["3"] || base.facets[slot].options["3"]).trim() || base.facets[slot].options["3"],
      },
      enabled: sp.enabled !== undefined ? Boolean(sp.enabled) : true,
      effective_from: String(sp.effective_from || ""),
    };
  }
  base.show_meds = false;
  base.history = Array.isArray(raw.history) ? raw.history : [];
  return base;
}

export function localDateIso(d = new Date()) {
  const tz = detectClientTimezone();
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: tz,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(d);
    const get = (t) => parts.find((p) => p.type === t)?.value || "";
    const iso = `${get("year")}-${get("month")}-${get("day")}`;
    if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) return iso;
  } catch {
    /* fallback below */
  }
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function localTimeHHMM(d = new Date()) {
  const tz = detectClientTimezone();
  try {
    const parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: tz,
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).formatToParts(d);
    const hh = parts.find((p) => p.type === "hour")?.value || "";
    const mm = parts.find((p) => p.type === "minute")?.value || "";
    if (hh && mm) return `${hh === "24" ? "00" : hh}:${mm}`;
  } catch {
    /* fallback below */
  }
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

export function localTimestampIso(isoDate, hhmm) {
  const [y, m, day] = isoDate.split("-").map(Number);
  const [hh, mm] = (hhmm || "12:00").split(":").map(Number);
  const dt = new Date(y, m - 1, day, hh || 0, mm || 0, 0);
  const offsetMin = -dt.getTimezoneOffset();
  const sign = offsetMin >= 0 ? "+" : "-";
  const abs = Math.abs(offsetMin);
  const oh = String(Math.floor(abs / 60)).padStart(2, "0");
  const om = String(abs % 60).padStart(2, "0");
  return `${isoDate}T${String(hh || 0).padStart(2, "0")}:${String(mm || 0).padStart(2, "0")}:00${sign}${oh}:${om}`;
}

export function buildOccurredAtIso(isoDate, hhmm) {
  return localTimestampIso(isoDate, hhmm);
}

export function formatClock(hhmm) {
  if (!hhmm || !hhmm.includes(":")) return "";
  const [hStr, mStr] = hhmm.split(":");
  const h = Number(hStr);
  if (Number.isNaN(h)) return hhmm;
  const ampm = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 || 12;
  return `${h12}:${mStr.slice(0, 2)} ${ampm}`;
}

export function formatReminderDays(days) {
  const clean = [...new Set((Array.isArray(days) ? days : []).map(Number).filter((d) => d >= 0 && d <= 6))].sort(
    (a, b) => a - b,
  );
  if (!clean.length || clean.length >= 7) return "Every day";
  const key = clean.join(",");
  if (key === "1,2,3,4,5") return "Weekdays";
  if (key === "0,6") return "Weekends";
  return clean.map((d) => REMINDER_DAY_NAMES[d]).join(", ");
}

export function formatReminderSchedule(rem, { compact = false } = {}) {
  if (!rem) return "";
  const t = formatClock(rem.time_hhmm) || rem.time_hhmm || "";
  const d = formatReminderDays(rem.days_of_week);
  if (compact && d === "Every day") return t;
  return d === "Every day" ? t : `${t} · ${d}`;
}

export function shiftDate(iso, deltaDays) {
  const d = new Date(`${iso}T12:00:00`);
  d.setDate(d.getDate() + deltaDays);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function prettyShortDate(iso) {
  const d = new Date(`${iso}T12:00:00`);
  return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

export function weekdayLetter(iso) {
  const d = new Date(`${iso}T12:00:00`);
  return WEEKDAY_LETTERS[d.getDay()] || "";
}

export function fmtScore(val) {
  if (val == null || Number.isNaN(Number(val))) return "—";
  return Number(val).toFixed(2);
}

export function fmtMetricVal(val, metric) {
  if (val == null || Number.isNaN(Number(val))) return "—";
  const n = Number(val);
  if (metric?.type === "scale_1_3") return n.toFixed(2);
  const unit = String(metric?.unit || "").trim();
  const sep = !unit || unit.startsWith("/") ? "" : " ";
  const step = Number(metric?.step || 1);
  const dec = step >= 1 && Math.abs(n - Math.round(n)) < 0.05 ? 0 : 1;
  return `${n.toFixed(dec)}${sep}${unit}`;
}

export function fmtDelta(delta) {
  if (delta === null || delta === undefined) return "";
  const sign = delta > 0 ? "+" : "";
  return `${sign}${Number(delta).toFixed(2)}`;
}

export function titleCaseLabel(str) {
  return String(str || "")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export function pulseTimeOfDayBucket(pulse) {
  const raw = String(pulse?.time_label || "").trim();
  let h = null;
  if (raw && raw.includes(":")) {
    const parsed = Number(raw.split(":")[0]);
    if (!Number.isNaN(parsed)) h = parsed % 24;
  }
  if (h === null && pulse?.occurred_at) {
    const d = new Date(pulse.occurred_at);
    if (!Number.isNaN(d.getTime())) h = d.getHours();
  }
  if (h === null) return "afternoon";
  if (h < 12) return "morning";
  if (h < 17) return "afternoon";
  return "evening";
}

export function formatDayCount(n) {
  return `${n} ${n === 1 ? "day" : "days"}`;
}
