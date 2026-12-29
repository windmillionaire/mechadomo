import { checkServerAwake, createOfflineQueue, showToast } from "toolbox-ui";
import { apiJson } from "./api.js";
import { $ } from "./dom.js";

export const reviewQueue = createOfflineQueue("language-lab-offline-v2", "pending_reviews");

export async function refreshOfflineBadge() {
  const count = await reviewQueue.count();
  const pill = $("offline-pill");
  if (count > 0) {
    pill.textContent = `Offline Queue (${count})`;
    pill.hidden = false;
  } else {
    pill.hidden = true;
  }
}

export async function syncPendingReviews() {
  const pending = await reviewQueue.list();
  if (!pending.length) return;
  const awake = await checkServerAwake();
  if (!awake) return;
  let acknowledged = 0;
  for (let start = 0; start < pending.length; start += 200) {
    const batch = pending.slice(start, start + 200);
    try {
      const result = await apiJson("/api/review/sync", {
        method: "POST",
        headers: { "X-Toolbox-Queue-Owner": batch[0].user_scope },
        body: JSON.stringify({ reviews: batch.map((item) => item.payload) }),
      });
      const saved = new Set([...(result.accepted_ids || []), ...(result.duplicate_ids || [])]);
      const ids = batch.filter((item) => saved.has(item.payload.client_review_id)).map((item) => item.client_id);
      await reviewQueue.remove(ids, batch[0].user_scope);
      acknowledged += ids.length;
    } catch {
      break;
    }
  }
  await refreshOfflineBadge();
  if (acknowledged < pending.length) {
    showToast(`${pending.length - acknowledged} offline review(s) are still queued.`, { tone: "warm" });
  } else {
    showToast(`Synced ${acknowledged} offline review(s).`, { tone: "ok" });
  }
}
