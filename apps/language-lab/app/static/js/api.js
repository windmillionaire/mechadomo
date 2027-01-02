import { getTimezoneHeaders } from "toolbox-ui";
import { actions, state } from "./state.js";

export async function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  const tzHdrs = getTimezoneHeaders(state.suitePrefs ?? undefined);
  for (const [k, v] of Object.entries(tzHdrs)) {
    if (v && !headers.has(k)) headers.set(k, v);
  }
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(url, { credentials: "same-origin", ...options, headers });
  if (resp.status === 401 && !url.startsWith("/api/auth/")) {
    actions.showAuthGate?.();
    throw new Error("Session expired. Please sign in again.");
  }
  return resp;
}

export async function apiJson(url, options = {}) {
  const resp = await apiFetch(url, options);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || data.error || `Request failed (${resp.status})`);
  }
  return data;
}

/**
 * @param {string} url
 * @param {Omit<RequestInit, "body"> & { body?: any }} [options]
 * @returns {Promise<any>}
 */
export async function memoryApiFetch(url, options = {}) {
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
  return apiJson(url, init);
}

export async function loadPublicConfig() {
  try {
    const resp = await fetch("/api/public-config", { credentials: "same-origin", cache: "no-store" });
    if (resp.ok) {
      state.config = await resp.json();
    }
  } catch {
    // ignore network error
  }
}
