/* Giving Planner — Authenticated Fetch Client */

import { getTimezoneHeaders } from "toolbox-ui";
import { appHooks, state } from "./state.js";

export function tzHeaders() {
  return getTimezoneHeaders(state.suitePrefs);
}

export async function apiFetch(url, opts = {}) {
  /** @type {any} */
  const fetchOpts = {
    credentials: "same-origin",
    ...opts,
    headers: { ...tzHeaders(), ...opts.headers },
  };
  if (fetchOpts.body && !(fetchOpts.body instanceof FormData) && typeof fetchOpts.body === "object") {
    fetchOpts.headers = { "Content-Type": "application/json", ...fetchOpts.headers };
    fetchOpts.body = JSON.stringify(fetchOpts.body);
  }
  const resp = await fetch(url, fetchOpts);
  if (resp.status === 401) {
    appHooks.showAuthGate();
    throw new Error("Session expired. Please sign in again.");
  }
  let data = null;
  const ct = resp.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    data = await resp.json();
  } else {
    data = await resp.text();
  }
  if (!resp.ok) {
    const detail = (data && typeof data === "object" && data.detail) || `Request failed (${resp.status})`;
    throw new Error(String(detail));
  }
  return data;
}
