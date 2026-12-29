/* Schedule — Offline Queue & Banner Status */

import { createOfflineQueue } from "toolbox-ui";
import { $ } from "./dom.js";
import { state } from "./state.js";

export const offlineQueue = createOfflineQueue("schedule-offline-v2", "pending_actions");

export function setOfflineStatus(isOffline) {
  state.offlineMode = Boolean(isOffline);
  updateOfflineBanner();
}

export function updateOfflineBanner() {
  const banner = $("offline-banner");
  const text = $("offline-banner-text");
  if (!banner || !text) return;
  if (!state.offlineMode && state.pendingOfflineCount === 0) {
    banner.hidden = true;
    return;
  }
  banner.hidden = false;
  if (state.pendingOfflineCount > 0) {
    text.textContent = `${state.pendingOfflineCount} offline change${state.pendingOfflineCount === 1 ? "" : "s"} queued — will sync automatically.`;
  } else {
    text.textContent = "Showing cached schedule while offline or waking host.";
  }
}

export async function refreshOfflineQueueCount() {
  const ops = await offlineQueue.list();
  state.pendingOfflineCount = ops.length;
  updateOfflineBanner();
}

export async function queueHttpOp(method, url, body, owner) {
  await offlineQueue.enqueue("http", { method, url, body }, "", owner);
  await refreshOfflineQueueCount();
  setOfflineStatus(true);
}
