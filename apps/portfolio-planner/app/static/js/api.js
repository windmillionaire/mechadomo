/* Timezone header/cookie sync, plain-date arithmetic, and authenticated JSON/FormData fetch helper. */

import { actions } from "./state.js";

export function detectClientTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  } catch {
    return "";
  }
}

export function syncTimezoneCookie() {
  const tz = detectClientTimezone();
  if (!tz) return "";
  try {
    const sec = window.location?.protocol === "https:" ? "; Secure" : "";
    document.cookie = `toolbox_tz=${encodeURIComponent(tz)}; Path=/; Max-Age=31536000; SameSite=Lax${sec}`;
  } catch {
    // ignore cookie restrictions
  }
  return tz;
}

export function tzHeaders(extra = {}) {
  const tz = detectClientTimezone();
  return tz ? { "X-Timezone": tz, ...extra } : { ...extra };
}

export function localPlainDateIso() {
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.Now?.plainDateISO) {
    try {
      return globalThis.Temporal.Now.plainDateISO().toString();
    } catch {
      // fall through
    }
  }
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function diffPlainDaysFromToday(isoDate) {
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

export async function api(path, options = {}) {
  /** @type {any} */
  const opts = { credentials: "same-origin", ...options };
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
    opts.headers = tzHeaders({ "Content-Type": "application/json", ...opts.headers });
    opts.body = JSON.stringify(opts.body);
  } else {
    opts.headers = tzHeaders(opts.headers || {});
  }
  const resp = await fetch(path, opts);
  if (resp.status === 401 && path !== "/api/me" && path !== "/api/bootstrap") {
    actions.showAuthView();
    throw new Error("Please sign in.");
  }
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    throw new Error((data && (data.detail || data.error)) || `Request failed (${resp.status})`);
  }
  return data;
}
