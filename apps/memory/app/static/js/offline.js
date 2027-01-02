/* Offline IndexedDB FSRS review queue and reconnect synchronization for Memory. */

import { checkServerAwake, createOfflineQueue, showToast } from "toolbox-ui";
import { apiJson } from "./api.js";
import { $, state } from "./state.js";

export const reviewOfflineQueue = createOfflineQueue(
  "memory-offline-reviews-v1",
  "pending_reviews",
);

export function updateOfflinePill() {
  const pill = $("offline-pill");
  if (!pill) return;
  if (state.pendingSyncCount > 0) {
    pill.textContent = `Offline (${state.pendingSyncCount})`;
    pill.hidden = false;
  } else if (state.offlineMode) {
    pill.textContent = "Offline";
    pill.hidden = false;
  } else {
    pill.hidden = true;
  }
}

/**
 * Queue a review payload locally when the server is unreachable.
 * @param {Record<string, any>} payload
 * @param {string} ownerId
 */
export async function enqueuePendingReview(payload, ownerId) {
  reviewOfflineQueue.setUserScope(ownerId);
  await reviewOfflineQueue.enqueue("review", payload, String(payload.client_review_id || ""), ownerId);
  const items = await listPendingReviews();
  state.pendingSyncCount = items.length;
  state.offlineMode = true;
  updateOfflinePill();
}

export async function listPendingReviews() {
  const uid = String(state.user?.id || "");
  if (!uid) return [];
  reviewOfflineQueue.setUserScope(uid);
  const all = await reviewOfflineQueue.list();
  return all.filter((item) => String(item.user_scope || "") === uid);
}

/**
 * @param {string} clientReviewId
 */
export async function removePendingReview(clientReviewId) {
  const uid = String(state.user?.id || "");
  if (uid) reviewOfflineQueue.setUserScope(uid);
  await reviewOfflineQueue.remove([clientReviewId], uid);
  const items = await listPendingReviews();
  state.pendingSyncCount = items.length;
  updateOfflinePill();
}

export async function syncPendingReviews({ quiet = true } = {}) {
  const pending = await listPendingReviews();
  state.pendingSyncCount = pending.length;
  updateOfflinePill();
  if (!pending.length) return 0;

  const awake = await checkServerAwake();
  if (!awake) {
    state.offlineMode = true;
    updateOfflinePill();
    return 0;
  }
  state.offlineMode = false;

  const owner = String(state.user?.id || "");
  let totalSynced = 0;
  try {
    for (let i = 0; i < pending.length; i += 200) {
      const chunk = pending.slice(i, i + 200);
      const reviews = chunk.map((rec) => rec.payload || {});
      const res = await apiJson("/api/review/sync", {
        method: "POST",
        headers: { "X-Toolbox-Queue-Owner": owner },
        body: { reviews },
      });
      const doneIds = [...new Set([...(res.accepted_ids || []), ...(res.duplicate_ids || [])])];
      if (doneIds.length) {
        await reviewOfflineQueue.remove(doneIds, owner);
      }
      totalSynced += Number(res.synced || 0);
    }
    const remaining = await listPendingReviews();
    state.pendingSyncCount = remaining.length;
    updateOfflinePill();
    if (totalSynced > 0 && !quiet) {
      showToast(`Synced ${totalSynced} offline review${totalSynced === 1 ? "" : "s"}.`, {
        durationMs: 2400,
      });
    }
    return totalSynced;
  } catch {
    const remaining = await listPendingReviews();
    state.pendingSyncCount = remaining.length;
    state.offlineMode = true;
    updateOfflinePill();
    return totalSynced;
  }
}
