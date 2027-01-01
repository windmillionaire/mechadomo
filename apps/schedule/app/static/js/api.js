/* Schedule — HTTP API Fetch & Offline Queue Replay */

import { checkServerAwake, getTimezoneHeaders, showToast } from "toolbox-ui";
import {
  offlineQueue,
  refreshOfflineQueueCount,
  setOfflineStatus,
  updateOfflineBanner,
} from "./offline.js";
import { loadBoard, state } from "./state.js";

export async function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  const tzHeaders = getTimezoneHeaders(state.suitePrefs);
  if (tzHeaders["X-Timezone"] && !headers.has("X-Timezone")) {
    headers.set("X-Timezone", tzHeaders["X-Timezone"]);
  }
  if (options.body && typeof options.body === "object" && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
    options = { ...options, body: JSON.stringify(options.body) };
  }
  let resp;
  try {
    resp = await fetch(path, {
      credentials: "same-origin",
      redirect: "manual",
      ...options,
      headers,
    });
  } catch (err) {
    if (err.name === "AbortError") throw err;
    /** @type {any} */
    const offline = new Error("Server unavailable.", { cause: err });
    offline.offline = true;
    throw offline;
  }
  if (resp.type === "opaqueredirect" || resp.status === 530) {
    /** @type {any} */
    const e = new Error("Server is waking up or offline.");
    e.offline = true;
    throw e;
  }
  const isOfflineCached =
    resp.headers.get("X-Toolbox-Offline-Cache") === "1" ||
    resp.headers.get("X-Schedule-Offline-Cache") === "1";
  let data = null;
  const ct = resp.headers.get("Content-Type") || "";
  if (ct.includes("application/json")) {
    data = await resp.json().catch(() => null);
  }
  if (!resp.ok) {
    const msg = (data && (data.detail || data.error)) || `Request failed (${resp.status})`;
    /** @type {any} */
    const e = new Error(msg);
    e.status = resp.status;
    e.offline = resp.status === 503 || Boolean(data && data.offline);
    throw e;
  }
  if (isOfflineCached) {
    setOfflineStatus(true);
  } else if (state.offlineMode && state.pendingOfflineCount === 0) {
    setOfflineStatus(false);
  }
  return data;
}

export async function flushOfflineQueue() {
  const ops = await offlineQueue.list();
  if (!ops.length) {
    state.pendingOfflineCount = 0;
    updateOfflineBanner();
    return false;
  }
  const awake = await checkServerAwake();
  if (!awake) {
    setOfflineStatus(true);
    return false;
  }
  let flushedAny = false;
  for (const op of ops) {
    const req = op.payload || {};
    try {
      const result = await apiFetch(req.url, {
        method: req.method || "POST",
        headers: { "X-Toolbox-Queue-Owner": op.user_scope },
        body: req.body,
      });
      if (result?.ok !== true && !result?.task?.id) break;
      await offlineQueue.remove([op.client_id], op.user_scope);
      flushedAny = true;
    } catch (err) {
      if (err && err.offline) {
        setOfflineStatus(true);
        break;
      }
      if (err.status === 401 || err.status === 403) {
        showToast("Sign in again to sync your queued changes.", { tone: "warn" });
        break;
      }
      // Preserve rejected edits, but don't let stale task references block other tasks.
      if (![400, 404, 422].includes(err.status)) break;
      showToast("A queued edit was rejected and is still saved locally.", { tone: "warn" });
    }
  }
  await refreshOfflineQueueCount();
  if (flushedAny) {
    if (!state.pendingOfflineCount) setOfflineStatus(false);
    await loadBoard({ silent: true });
    if (!state.pendingOfflineCount) showToast("Synced offline changes.", { tone: "ok" });
  }
  return flushedAny;
}
