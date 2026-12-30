import {
  getEffectiveTimezone,
  syncTimezoneCookie as syncCoreTimezoneCookie,
} from "toolbox-ui";
import { state } from "./state.js";

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);

export function setCountBadge(el, count) {
  if (!el) return;
  const span = el.querySelector("span");
  if (span) span.textContent = String(count);
  else el.textContent = String(count);
}

export function setBtnLoading(btn, loading) {
  if (!btn) return;
  btn.dataset.loading = String(Boolean(loading));
  btn.setAttribute("aria-busy", String(Boolean(loading)));
  if (loading) btn.setAttribute("aria-disabled", "true");
  else btn.removeAttribute("aria-disabled");
}

export function setSelectValueWithFallback(selectEl, value) {
  const val = String(value || "").trim();
  if (!val) return;
  const hasOpt = Array.from(selectEl.options).some((o) => o.value === val);
  if (!hasOpt) {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = val;
    selectEl.append(opt);
  }
  selectEl.value = val;
}

export function detectClientTimezone() {
  return getEffectiveTimezone(state.suitePrefs ?? undefined);
}

export function syncTimezoneCookie() {
  const tz = detectClientTimezone();
  syncCoreTimezoneCookie(tz);
  return tz;
}

export function localPlainDateIso() {
  const tz = detectClientTimezone();
  if (typeof Intl !== "undefined" && typeof Intl.DateTimeFormat === "function") {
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
      // fall through
    }
  }
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

export function computeDaysUntil(isoDate) {
  const s = String(isoDate || "").trim().slice(0, 10);
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return null;
  const todayIso = localPlainDateIso();
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.PlainDate) {
    try {
      return globalThis.Temporal.PlainDate.from(todayIso).until(
        globalThis.Temporal.PlainDate.from(s),
        { largestUnit: "day" },
      ).days;
    } catch {
      // fall through
    }
  }
  const tm = todayIso.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!tm) return null;
  const startMs = Date.UTC(Number(tm[1]), Number(tm[2]) - 1, Number(tm[3]));
  const endMs = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Math.round((endMs - startMs) / 86400000);
}

export function formatDuration(sec) {
  const s = Math.max(0, Number(sec || 0));
  if (!s) return "";
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}
