import { checkServerAwake, createOfflineQueue } from "toolbox-ui";
import { apiJson } from "./api.js";
import { $, showToast } from "./dom.js";
import { actions, state } from "./state.js";

export const offlineQueue = createOfflineQueue("focus-lab-offline-v1", "pending_actions");

export function makeClientId(prefix = "act") {
  const rand = Math.random().toString(36).slice(2, 8);
  return `${prefix}_${Date.now()}_${rand}`;
}

export const enqueueOfflineAction = (kind, payload, clientId, owner) =>
  offlineQueue.enqueue(kind, payload, clientId, owner);

export const listOfflineActions = () => offlineQueue.list();

export const removeOfflineActions = (ids, owner) => offlineQueue.remove(ids, owner);

export async function updateOfflineBadge() {
  const pending = await listOfflineActions();
  state.pendingOfflineActions = pending;
  state.pendingCount = pending.length;
  const pill = $("offline-pill");
  if (state.pendingCount > 0) {
    pill.textContent = `${state.pendingCount} Queued`;
    pill.hidden = false;
  } else if (state.offlineMode) {
    pill.textContent = "Offline";
    pill.hidden = false;
  } else {
    pill.hidden = true;
  }
}

export async function flushOfflineQueue() {
  const pending = await listOfflineActions();
  if (!pending.length) {
    await updateOfflineBadge();
    return false;
  }
  const awake = await checkServerAwake(2500);
  if (!awake) {
    state.offlineMode = true;
    await updateOfflineBadge();
    return false;
  }
  try {
    const res = await apiJson("/api/offline/sync", {
      headers: actions.queueOwnerHeaders(pending[0].user_scope),
      method: "POST",
      body: JSON.stringify({
        items: pending.map((p) => ({
          kind: p.kind,
          client_id: p.client_id,
          payload: p.payload,
        })),
      }),
    });
    if (Array.isArray(res.synced) && res.synced.length) {
      await removeOfflineActions(res.synced, pending[0].user_scope);
      state.offlineMode = false;
      showToast(`Synced ${res.synced.length} queued ${res.synced.length === 1 ? "entry" : "entries"}`);
      await updateOfflineBadge();
      return true;
    }
  } catch {
    state.offlineMode = true;
  }
  await updateOfflineBadge();
  return false;
}

export function buildPendingCheckinMap() {
  const map = new Map();
  for (const act of state.pendingOfflineActions || []) {
    if (act.kind === "experiment_checkin" && act.payload?.experiment_id && act.payload?.local_date) {
      map.set(`${act.payload.experiment_id}:${act.payload.local_date}`, act.payload.status);
    }
  }
  return map;
}
