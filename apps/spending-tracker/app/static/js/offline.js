import { checkServerAwake, createOfflineQueue } from "toolbox-ui";
import { api } from "./api.js";
import { $, showToast } from "./dom.js";
import { actions, state } from "./state.js";

// ── Wake-Hub-Aware Offline Queue & Sync ───────────────────────────────────────

export const offlineQueue = createOfflineQueue("spending-tracker-offline-v1", "pending_actions");
export const enqueueOfflineAction = (kind, payload, clientId, owner) => offlineQueue.enqueue(kind, payload, clientId, owner);
export const listOfflineActions = () => offlineQueue.list();
export const removeOfflineActions = (ids, owner) => offlineQueue.remove(ids, owner);

let _offlineSyncInFlight = false;

export function updateOfflineUi() {
  const pendingCount = state.pendingOfflineActions.length;
  const pill = $("offline-status-pill");
  const banner = $("offline-queue-banner");
  const titleEl = $("offline-banner-title");
  const msgEl = $("offline-banner-msg");
  const syncBtn = $("offline-sync-btn");

  if (pill) {
    if (pendingCount > 0) {
      pill.textContent = `${pendingCount} Queued`;
      pill.hidden = false;
    } else if (state.offlineMode) {
      pill.textContent = "Offline";
      pill.hidden = false;
    } else {
      pill.hidden = true;
    }
  }

  if (banner) {
    if (pendingCount > 0) {
      banner.hidden = false;
      if (titleEl) {
        titleEl.textContent = `${pendingCount} manual transaction${pendingCount === 1 ? "" : "s"} queued offline`;
      }
      if (msgEl) {
        msgEl.textContent = state.offlineMode
          ? "Server is asleep or offline — queued items sync automatically as soon as it wakes."
          : "Ready to sync queued transactions to your ledger.";
      }
      if (syncBtn) syncBtn.textContent = "Sync Now";
    } else if (state.offlineMode) {
      banner.hidden = false;
      if (titleEl) titleEl.textContent = "Offline / Server Asleep";
      if (msgEl) {
        msgEl.textContent = "Showing cached data. Manual transactions will queue locally and sync on wake.";
      }
      if (syncBtn) syncBtn.textContent = "Check Connection";
    } else {
      banner.hidden = true;
    }
  }
}

export async function refreshPendingOfflineActions() {
  state.pendingOfflineActions = await listOfflineActions();
  updateOfflineUi();
  return state.pendingOfflineActions;
}

export async function syncOfflineQueue({ silent = false } = {}) {
  if (_offlineSyncInFlight) return 0;
  const pending = await refreshPendingOfflineActions();
  const awake = await checkServerAwake(2500);
  if (!awake) {
    state.offlineMode = true;
    updateOfflineUi();
    if (!silent) {
      showToast("Server is still waking up — queued items remain safe locally.", { tone: "warm" });
    }
    return 0;
  }

  state.offlineMode = false;
  if (!pending.length) {
    updateOfflineUi();
    if (!silent) {
      showToast("Connected to Spending Tracker.", { tone: "ok" });
      await actions.refreshAll({ preserveTxScroll: true }).catch(() => {});
    }
    return 0;
  }

  _offlineSyncInFlight = true;
  const syncedIds = [];
  let droppedInvalid = 0;
  try {
    for (const item of pending) {
      if (item.kind !== "create_transaction") {
        syncedIds.push(item.client_id);
        continue;
      }
      const cleanBody = {};
      for (const [k, v] of Object.entries(item.payload || {})) {
        if (!k.startsWith("_")) cleanBody[k] = v;
      }
      try {
        await api("/api/transactions", {
          method: "POST",
          headers: actions.queueOwnerHeaders(item.user_scope),
          body: { ...cleanBody, client_id: item.client_id },
        });
        syncedIds.push(item.client_id);
      } catch (err) {
        if (err?.isOffline) {
          state.offlineMode = true;
          break;
        }
        if ([401, 403, 409, 429].includes(err?.status)) {
          break;
        }
        if (err?.status && err.status >= 400 && err.status < 500) {
          // Drop permanently invalid queued payload (e.g. deleted account)
          syncedIds.push(item.client_id);
          droppedInvalid += 1;
        } else {
          break;
        }
      }
    }
    if (syncedIds.length) {
      await removeOfflineActions(syncedIds, pending[0].user_scope);
    }
  } finally {
    _offlineSyncInFlight = false;
  }

  await refreshPendingOfflineActions();
  const okCount = syncedIds.length - droppedInvalid;
  if (okCount > 0) {
    showToast(`Synced ${okCount} queued transaction${okCount === 1 ? "" : "s"}.`, { tone: "ok" });
    await actions.refreshAll({ preserveTxScroll: true }).catch(() => {});
  } else if (droppedInvalid > 0) {
    showToast(`Removed ${droppedInvalid} queued item${droppedInvalid === 1 ? "" : "s"} that could no longer be applied.`, { tone: "warm" });
    actions.renderTransactionsTable();
  }
  return okCount;
}
