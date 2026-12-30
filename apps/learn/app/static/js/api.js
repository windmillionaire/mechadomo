/* Learn — Authenticated JSON API Fetch Wrapper */

import { getTimezoneHeaders } from "toolbox-ui";
import { setOfflineBanner } from "./offline.js";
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
  const isOfflineCached = resp.headers.get("X-Learn-Offline-Cache") === "1";
  if (isOfflineCached) {
    setOfflineBanner(true);
  }
  if (resp.status === 401) {
    appHooks.showAuthGate();
    throw new Error("Sign in required.");
  }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    if (resp.status === 503 && data.offline) {
      setOfflineBanner(true);
    }
    throw new Error(data.detail || data.error || `Request failed (${resp.status})`);
  }
  if (!isOfflineCached && state.offlineMode && path.startsWith("/api/")) {
    setOfflineBanner(false);
  }
  return data;
}
