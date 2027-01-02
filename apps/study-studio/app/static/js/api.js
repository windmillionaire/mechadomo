import {
  getEffectiveTimezone,
  getTimezoneHeaders,
  syncTimezoneCookie as syncCoreTimezoneCookie,
} from "toolbox-ui";
import { state } from "./state.js";

export function detectClientTimezone() {
  return getEffectiveTimezone(state.suitePrefs ?? undefined);
}

export function syncTimezoneCookie() {
  syncCoreTimezoneCookie(getEffectiveTimezone(state.suitePrefs ?? undefined));
  return detectClientTimezone();
}

export function tzHeaders(extra = {}) {
  return { ...getTimezoneHeaders(state.suitePrefs ?? undefined), ...extra };
}

export async function api(path, options = {}) {
  const headers = tzHeaders({ "X-Requested-With": "StudyStudio", ...options.headers });
  if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(path, { ...options, headers, credentials: "same-origin" });
  if (!resp.ok) {
    let msg = `Request failed (${resp.status})`;
    try {
      const data = await resp.json();
      if (data.detail) msg = data.detail;
    } catch { /* ignore */ }
    throw new Error(msg);
  }
  return resp.json();
}

/**
 * @param {string} path
 * @param {Omit<RequestInit, "body"> & { body?: any }} [options]
 * @returns {Promise<any>}
 */
export async function memoryApiFetch(path, options = {}) {
  /** @type {Omit<RequestInit, "body"> & { body?: any }} */
  const init = { ...options };
  if (
    init.body !== undefined
    && init.body !== null
    && typeof init.body === "object"
    && !(init.body instanceof FormData)
    && !(init.body instanceof Blob)
  ) {
    init.body = JSON.stringify(init.body);
  }
  return api(path, init);
}
