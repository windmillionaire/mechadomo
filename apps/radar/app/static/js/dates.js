/* Radar — Location-Agnostic Calendar Date Utilities (Timezone-Aware, UTC-Drift-Free) */

import { getEffectiveTimezone } from "toolbox-ui";
import { state } from "./state.js";

export function localTodayIso() {
  const tz = getEffectiveTimezone(state.suitePrefs);
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: tz,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(new Date());
    const y = parts.find((p) => p.type === "year")?.value;
    const m = parts.find((p) => p.type === "month")?.value;
    const d = parts.find((p) => p.type === "day")?.value;
    if (y && m && d) return `${y}-${m}-${d}`;
  } catch {
    // Fall through to browser local date
  }
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal?.Now?.plainDateISO) {
    return globalThis.Temporal.Now.plainDateISO().toString();
  }
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function parsePlainDate(iso) {
  const clean = String(iso || "").trim().slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(clean)) return null;
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal?.PlainDate?.from) {
    try {
      const pd = globalThis.Temporal.PlainDate.from(clean);
      return { year: pd.year, month: pd.month, day: pd.day, temporal: pd, iso: clean };
    } catch {
      return null;
    }
  }
  const [y, m, d] = clean.split("-").map(Number);
  return { year: y, month: m, day: d, temporal: null, iso: clean };
}

export function formatPlainDate(iso, { includeYear = false } = {}) {
  const pd = parsePlainDate(iso);
  if (!pd) return "";
  if (pd.temporal && typeof pd.temporal.toLocaleString === "function") {
    try {
      return pd.temporal.toLocaleString(undefined, {
        weekday: "short",
        month: "short",
        day: "numeric",
        ...(includeYear ? { year: "numeric" } : {}),
      });
    } catch {
      // fall through
    }
  }
  const localMidnight = new Date(pd.year, pd.month - 1, pd.day);
  return localMidnight.toLocaleDateString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
    ...(includeYear ? { year: "numeric" } : {}),
  });
}

export function formatTime12h(hhmm) {
  const clean = String(hhmm || "").trim();
  if (!/^\d{2}:\d{2}$/.test(clean)) return "";
  const [h, m] = clean.split(":").map(Number);
  const ampm = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 || 12;
  return m === 0 ? `${h12} ${ampm}` : `${h12}:${String(m).padStart(2, "0")} ${ampm}`;
}

export function formatEventDateLabel(ev) {
  const s = formatPlainDate(ev.start_date);
  const e = ev.end_date && ev.end_date !== ev.start_date ? formatPlainDate(ev.end_date) : "";
  const t = formatTime12h(ev.start_time);
  const parts = [];
  if (s && e) parts.push(`${s} - ${e}`);
  else if (s) parts.push(s);
  if (t) parts.push(t);
  if (!parts.length && ev.recurrence_note) parts.push(ev.recurrence_note);
  return parts.join(" · ") || "Date TBD";
}
