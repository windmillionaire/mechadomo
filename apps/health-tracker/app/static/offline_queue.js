/* IndexedDB offline/asleep capture queue, shared-image cache pickup, and client-side image compression for Health Tracker PWA. */
const DB_NAME = "health-tracker-offline-v1";
const STORE_NAME = "pending_logs";
export const SHARE_CACHE_NAME = "health-tracker-share-v1";
const SHARE_META_PATH_RE = /^\/_share-cache\/([^/]+)\/meta$/;

function openDb() {
  return new Promise((resolve, reject) => {
    if (!("indexedDB" in window)) {
      reject(new Error("IndexedDB unavailable"));
      return;
    }
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: "client_id" });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export async function enqueuePendingLog(item) {
  const db = await openDb();
  const record = {
    client_id: item.client_id || `q_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
    text: String(item.text || ""),
    local_date: String(item.local_date || ""),
    occurred_at: String(item.occurred_at || ""),
    image_data_url: String(item.image_data_url || ""),
    image_name: String(item.image_name || ""),
    keep_lab_file: Boolean(item.keep_lab_file),
    created_at: new Date().toISOString(),
  };
  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readwrite");
    tx.objectStore(STORE_NAME).put(record);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
  return record;
}

export async function listPendingLogs() {
  try {
    const db = await openDb();
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, "readonly");
      const req = tx.objectStore(STORE_NAME).getAll();
      req.onsuccess = () => {
        const items = req.result || [];
        items.sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)));
        resolve(items);
      };
      req.onerror = () => reject(req.error);
    });
  } catch {
    return [];
  }
}

export async function removePendingLog(clientId) {
  const db = await openDb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readwrite");
    tx.objectStore(STORE_NAME).delete(clientId);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function clearPendingLogs() {
  const db = await openDb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readwrite");
    tx.objectStore(STORE_NAME).clear();
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

// ── Pending Web Share Target Cache Helpers (written by sw.js) ────────────────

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

export async function checkServerAwake(timeoutMs = 2500) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const resp = await fetch("/healthz", {
      method: "GET",
      cache: "no-store",
      redirect: "manual",
      signal: ctrl.signal,
    });
    if (resp.type === "opaqueredirect" || resp.status !== 200) return false;
    const data = await resp.json().catch(() => null);
    return Boolean(data && data.ok === true);
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}
