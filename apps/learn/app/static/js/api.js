/* Learn — Authenticated JSON API Fetch Wrapper */

import { getTimezoneHeaders } from "toolbox-ui";
import { appHooks, state } from "./state.js";

export async function apiJson(path, options = {}) {
  const headers = { ...getTimezoneHeaders(state.suitePrefs ?? undefined), ...options.headers };
  let body = options.body;
  if (body && typeof body === "object" && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const resp = await fetch(path, {
    ...options,
    headers,
    body,
    credentials: "same-origin",
  });
  if (resp.status === 401) {
    appHooks.showAuthGate();
    throw new Error("Sign in required.");
  }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || data.error || `Request failed (${resp.status})`);
  }
  return data;
}
