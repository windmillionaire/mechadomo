import { getTimezoneHeaders } from "toolbox-ui";
import { state } from "./state.js";

let unauthorizedHandler = null;

export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = fn;
}

export async function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("X-Requested-With", "TravelPlanner");
  const tzHeaders = getTimezoneHeaders(state.suitePrefs);
  if (tzHeaders["X-Timezone"] && !headers.has("X-Timezone")) {
    headers.set("X-Timezone", tzHeaders["X-Timezone"]);
  }
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(url, { credentials: "same-origin", ...options, headers });
  if (resp.status === 401) {
    if (typeof unauthorizedHandler === "function") unauthorizedHandler();
    throw new Error("Sign in required.");
  }
  if (!resp.ok) {
    let detail = `Request failed (${resp.status})`;
    try {
      const data = await resp.json();
      if (data.detail) detail = data.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return resp;
}

export async function apiJson(url, options = {}) {
  const resp = await apiFetch(url, options);
  return resp.json();
}
