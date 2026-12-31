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

export function daysBetweenPlainDates(fromIso, toIso) {
  const a = parsePlainDate(fromIso);
  const b = parsePlainDate(toIso);
  if (!a || !b) return null;
  if (a.temporal && b.temporal && typeof a.temporal.until === "function") {
    try {
      return a.temporal.until(b.temporal, { largestUnit: "day" }).days;
    } catch {
      // fall through
    }
  }
  const msA = Date.UTC(a.year, a.month - 1, a.day);
  const msB = Date.UTC(b.year, b.month - 1, b.day);
  return Math.round((msB - msA) / 86_400_000);
}

export function formatTime12h(hhmm, { alwaysMinutes = false } = {}) {
  const clean = String(hhmm || "").trim();
  if (!/^\d{2}:\d{2}$/.test(clean)) return "";
  const [h, m] = clean.split(":").map(Number);
  if (h > 23 || m > 59) return "";
  const ampm = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 || 12;
  return !alwaysMinutes && m === 0 ? `${h12} ${ampm}` : `${h12}:${String(m).padStart(2, "0")} ${ampm}`;
}

export function formatTimeRange12h(startHhmm, endHhmm) {
  const sClean = String(startHhmm || "").trim();
  const eClean = String(endHhmm || "").trim();
  const sOk = /^\d{2}:\d{2}$/.test(sClean);
  const eOk = /^\d{2}:\d{2}$/.test(eClean);
  if (!sOk && !eOk) return "";
  if (sOk && !eOk) return formatTime12h(sClean);
  if (!sOk && eOk) return `Until ${formatTime12h(eClean)}`;

  const [sh, sm] = sClean.split(":").map(Number);
  const [eh, em] = eClean.split(":").map(Number);
  if (sh > 23 || sm > 59 || eh > 23 || em > 59) return formatTime12h(sClean) || formatTime12h(eClean);
  if (sClean === eClean) return formatTime12h(sClean);

  const sAmPm = sh >= 12 ? "PM" : "AM";
  const eAmPm = eh >= 12 ? "PM" : "AM";
  const sh12 = sh % 12 || 12;
  const eh12 = eh % 12 || 12;
  const sNum = `${sh12}:${String(sm).padStart(2, "0")}`;
  const eNum = `${eh12}:${String(em).padStart(2, "0")}`;
  if (sAmPm === eAmPm) {
    return `${sNum}\u2013${eNum} ${eAmPm}`;
  }
  return `${sNum} ${sAmPm}\u2013${eNum} ${eAmPm}`;
}

export function formatEventDateLabel(ev) {
  const s = formatPlainDate(ev?.start_date);
  const e = ev?.end_date && ev.end_date !== ev.start_date ? formatPlainDate(ev.end_date) : "";
  const t = formatTimeRange12h(ev?.start_time, ev?.end_time);
  const recur = String(ev?.recurrence_note || "").trim();
  const parts = [];
  if (s && e) parts.push(`${s} \u2013 ${e}`);
  else if (s) parts.push(s);
  if (t) parts.push(t);
  if (recur) parts.push(recur);
  return parts.join(" · ") || "Date TBD";
}

export function getEventDeadlineInfo(ev, todayIso = "") {
  const td = String(ev?.ticket_deadline || "").trim();
  if (!td || ev?.is_past) return null;
  const daysLeft =
    typeof ev?.days_until_deadline === "number"
      ? ev.days_until_deadline
      : daysBetweenPlainDates(todayIso || localTodayIso(), td);
  if (daysLeft === null || daysLeft < 0) return null;
  const isWant = ev?.status === "want";
  const urgent = Boolean(ev?.deadline_soon || (isWant && daysLeft <= 7));
  let label = "";
  if (daysLeft === 0) label = "RSVP today";
  else if (daysLeft === 1) label = "RSVP tomorrow";
  else {
    const formatted = formatPlainDate(td);
    label = formatted ? `RSVP by ${formatted}` : `RSVP by ${td}`;
  }
  return { daysLeft, urgent, isWant, label };
}
