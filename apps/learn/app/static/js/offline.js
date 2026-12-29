/* Learn — IndexedDB Offline Review Queue & Offline Banner */

import { createOfflineQueue } from "toolbox-ui";
import { els } from "./dom.js";
import { state } from "./state.js";

export const offlineReviewQueue = createOfflineQueue("learn-offline-v1", "pending_reviews");

export async function enqueuePendingReview(payload, owner) {
  const id = payload?.client_review_id || `lrev_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  return offlineReviewQueue.enqueue("review_grade", { ...payload, client_review_id: id }, id, owner);
}

export async function listPendingReviews() {
  const records = await offlineReviewQueue.list();
  return records.map((rec) => ({
    ...(rec.payload || {}),
    user_scope: rec.user_scope,
    client_review_id: rec.payload?.client_review_id || rec.client_id,
  }));
}

export async function removePendingReview(clientReviewId, owner) {
  if (!clientReviewId) return;
  await offlineReviewQueue.remove([clientReviewId], owner);
}

export function setOfflineBanner(isOffline) {
  state.offlineMode = Boolean(isOffline);
  const show = state.offlineMode || state.pendingSyncCount > 0;
  els.offlineBanner.hidden = !show;
  if (state.offlineMode) {
    els.offlineBannerText.textContent =
      state.pendingSyncCount > 0
        ? `Offline/asleep — ${state.pendingSyncCount} flashcard review(s) queued locally.`
        : "Offline or sleeping host — saved flashcards & cached lessons remain available.";
    els.offlineSyncBtn.hidden = false;
  } else if (state.pendingSyncCount > 0) {
    els.offlineBannerText.textContent = `${state.pendingSyncCount} queued flashcard review(s) ready to sync.`;
    els.offlineSyncBtn.hidden = false;
  }
}
