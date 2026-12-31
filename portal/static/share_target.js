/* Wake Hub — Mobile PWA Web Share Target Cache Helpers (written by /sw.js -> consumed by /feedback) */

export const SHARE_CACHE_NAME = "wake-hub-share-v1";
const SHARE_META_PATH_RE = /^\/_share-cache\/([^/]+)\/meta$/;
const URL_IN_TEXT_RE = /https?:\/\/[^\s<>()]+/gi;

/**
 * Join distinct non-empty shared title, text, and URL fragments into a clean details block.
 * @param {string | null | undefined} title
 * @param {string | null | undefined} text
 * @param {string | null | undefined} url
 * @returns {string}
 */
export function combineSharedText(title, text, url) {
  const parts = [];
  for (const raw of [title, text, url]) {
    const clean = String(raw || "").trim();
    if (!clean) continue;
    if (parts.some((existing) => existing === clean || existing.includes(clean))) continue;
    parts.push(clean);
  }
  return parts.join("\n");
}

/**
 * Infer a configured app key when a shared URL (or URL inside shared text) matches one of
 * the super-admin's apps or Wake Hub itself.
 * @param {string | null | undefined} sharedUrl
 * @param {string | null | undefined} sharedText
 * @param {Array<{ key?: string, url?: string }> | null | undefined} knownApps
 * @returns {string}
 */
export function inferAppKeyFromShared(sharedUrl, sharedText, knownApps = []) {
  const candidates = [];
  const rawUrl = String(sharedUrl || "").trim();
  if (rawUrl) candidates.push(rawUrl);
  const textMatches = String(sharedText || "").match(URL_IN_TEXT_RE) || [];
  for (const m of textMatches) {
    candidates.push(m.replace(/[.,;:!?)]+$/, ""));
  }
  if (!candidates.length) return "";

  const hostToKey = new Map();
  for (const app of knownApps || []) {
    const key = String(app?.key || "").trim().toLowerCase();
    const appUrl = String(app?.url || "").trim();
    if (!key || !appUrl) continue;
    try {
      const host = new URL(appUrl).hostname.toLowerCase();
      if (host) hostToKey.set(host, key);
    } catch {
      // ignore invalid configured URL
    }
  }

  let portalHost = "";
  try {
    portalHost = window.location.hostname.toLowerCase();
  } catch {
    portalHost = "";
  }

  for (const raw of candidates) {
    try {
      const host = new URL(raw).hostname.toLowerCase();
      if (hostToKey.has(host)) return hostToKey.get(host) || "";
      if (portalHost && host === portalHost) return "wake-hub";
    } catch {
      // ignore non-URL candidate
    }
  }
  return "";
}

/**
 * List pending shared payloads stored in CacheStorage by `/sw.js`, oldest first.
 * @returns {Promise<Array<Record<string, any>>>}
 */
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

/**
 * Load metadata and reconstructed File objects for one pending share entry.
 * @param {string} shareId
 * @returns {Promise<(Record<string, any> & { files: File[] }) | null>}
 */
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

/**
 * Delete a consumed pending share (metadata + cached file blobs) from CacheStorage.
 * @param {string} shareId
 * @returns {Promise<void>}
 */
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

/**
 * Clear all pending shares from CacheStorage (used on logout or non-admin access).
 * @returns {Promise<void>}
 */
export async function clearPendingShares() {
  if (typeof caches === "undefined") return;
  try {
    await caches.delete(SHARE_CACHE_NAME);
  } catch {
    // Ignore cache cleanup errors
  }
}
