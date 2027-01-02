/* Authenticated JSON & FormData API client for Memory. */

import { getTimezoneHeaders } from "toolbox-ui";
import { actions } from "./state.js";

/**
 * @param {string} url
 * @param {Omit<RequestInit, "body"> & { body?: any }} [opts]
 * @returns {Promise<any>}
 */
export async function apiJson(url, opts = {}) {
  const headers = {
    ...getTimezoneHeaders(),
    ...opts.headers,
  };
  let body = opts.body;
  if (
    body !== undefined &&
    body !== null &&
    typeof body === "object" &&
    !(body instanceof FormData) &&
    !(body instanceof Blob)
  ) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const resp = await fetch(url, {
    credentials: "same-origin",
    ...opts,
    headers,
    body,
  });
  if (resp.status === 401 && !url.startsWith("/api/auth/")) {
    actions.onUnauthorized?.();
  }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(String(data?.detail || data?.error || `Request failed (${resp.status})`));
  }
  return data;
}
