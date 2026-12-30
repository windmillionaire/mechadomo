/* IndexedDB offline/asleep capture queue, shared-image cache pickup, and client-side image compression for Health Tracker PWA. */
import { createOfflineQueue } from "toolbox-ui";
export { checkServerAwake } from "toolbox-ui";

const DB_NAME = "health-tracker-offline-v1";
const STORE_NAME = "pending_logs";
export const SHARE_CACHE_NAME = "health-tracker-share-v1";
const SHARE_META_PATH_RE = /^\/_share-cache\/([^/]+)\/meta$/;

export const logQueue = createOfflineQueue(DB_NAME, STORE_NAME);

export function enqueuePendingLog(item, owner) {
  const { client_id, ...payload } = item;
  return logQueue.enqueue("omni", payload, client_id, owner);
}

/** @returns {Promise<Array<Record<string, any>>>} */
export async function listPendingLogs() {
  const records = await logQueue.list();
  // Health v1 captures predate the shared queue and stored fields at the top level.
  return records.map((row) => ({
    ...(row.payload || row),
    client_id: row.client_id,
    user_scope: row.user_scope,
  }));
}

export const clearPendingLogs = () => logQueue.clear();

export async function syncPendingLogs(pending, confirmImages, sendBatch) {
  const needsConsent = (item) => item.image_data_url && !item.allow_raw_image;
  const approved = pending.some(needsConsent) && confirmImages && await confirmImages();
  const eligible = [];
  for (const item of pending) {
    if (needsConsent(item)) {
      if (!approved) continue;
      item.allow_raw_image = true;
      await enqueuePendingLog(item, item.user_scope);
    }
    eligible.push(item);
  }
  let synced = 0;
  for (let offset = 0; offset < eligible.length; offset += 25) {
    const items = eligible.slice(offset, offset + 25);
    const owner = items[0].user_scope;
    const res = await sendBatch(items, owner);
    const accepted = new Set((res.results || []).filter((r) => r.ok).map((r) => r.client_id));
    const ids = items.filter((item) => accepted.has(item.client_id)).map((item) => item.client_id);
    await logQueue.remove(ids, owner);
    synced += ids.length;
  }
  return synced;
}

// ── Pending Web Share Target Cache Helpers (written by /sw.js) ───────────────

export async function listPendingShares() {
  if (typeof caches === "undefined") return [];
  try {
    const cache = await caches.open(SHARE_CACHE_NAME);
    const reqs = await cache.keys();
    const metas = [];
    for (const req of reqs) {
      let pathname = "";
      try {
        pathname = new URL(req.url).pathname;
      } catch {
        continue;
      }
      if (!SHARE_META_PATH_RE.test(pathname)) continue;
      const resp = await cache.match(req);
      if (!resp) continue;
      try {
        const meta = await resp.json();
        if (meta && typeof meta === "object" && meta.share_id) {
          metas.push(meta);
        }
      } catch {
        // Ignore corrupted metadata entry
      }
    }
    metas.sort((a, b) => Number(a.shared_at_ms || 0) - Number(b.shared_at_ms || 0));
    return metas;
  } catch {
    return [];
  }
}

export async function loadPendingShare(shareId) {
  if (!shareId || typeof caches === "undefined") return null;
  try {
    const cache = await caches.open(SHARE_CACHE_NAME);
    const metaResp = await cache.match(`/_share-cache/${shareId}/meta`);
    if (!metaResp) return null;
    const meta = await metaResp.json();
    const files = [];
    for (const f of meta.files || []) {
      const fileResp = await cache.match(f.key);
      if (!fileResp) continue;
      const blob = await fileResp.blob();
      if (!blob || blob.size <= 0) continue;
      const fileName = String(f.name || "shared_screenshot.png");
      const fileType = String(f.type || blob.type || "image/png");
      const lastModified = Number(f.last_modified) || Number(meta.shared_at_ms) || Date.now();
      files.push(new File([blob], fileName, { type: fileType, lastModified }));
    }
    return { ...meta, files };
  } catch {
    return null;
  }
}

export async function deletePendingShare(shareId) {
  if (!shareId || typeof caches === "undefined") return;
  try {
    const cache = await caches.open(SHARE_CACHE_NAME);
    const prefix = `/_share-cache/${shareId}/`;
    const reqs = await cache.keys();
    await Promise.all(
      reqs
        .filter((req) => {
          try {
            return new URL(req.url).pathname.startsWith(prefix);
          } catch {
            return false;
          }
        })
        .map((req) => cache.delete(req)),
    );
  } catch {
    // Ignore cache cleanup errors
  }
}

export async function clearPendingShares() {
  if (typeof caches === "undefined") return;
  try {
    await caches.delete(SHARE_CACHE_NAME);
  } catch {
    // Ignore cache cleanup errors
  }
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

/**
 * Downscale a pasted/picked/shared phone screenshot to max 1600px JPEG so mobile uploads
 * and IndexedDB offline storage stay fast and crisp enough for reading tiny numbers.
 */
export async function compressImageToDataUrl(file, maxDim = 1600, quality = 0.84) {
  if (!file || !file.type.startsWith("image/")) {
    return await readFileAsDataUrl(file);
  }
  return await new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      try {
        let { width, height } = img;
        if (width > maxDim || height > maxDim) {
          const scale = maxDim / Math.max(width, height);
          width = Math.max(1, Math.round(width * scale));
          height = Math.max(1, Math.round(height * scale));
        }
        const canvas = document.createElement("canvas");
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(img, 0, 0, width, height);
        const out = canvas.toDataURL("image/jpeg", quality);
        resolve(out);
      } catch (err) {
        reject(err);
      } finally {
        URL.revokeObjectURL(url);
      }
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      readFileAsDataUrl(file).then(resolve, reject);
    };
    img.src = url;
  });
}
