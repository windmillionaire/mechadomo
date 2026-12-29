/* Personal Toolbox Shared UI Chassis — IndexedDB Offline Queue & Sign-Out Cache Purge */

/**
 * Create a scoped IndexedDB offline mutation queue for resilient PWA capture
 * while offline or while the host devbox is asleep behind Wake Portal.
 */
export function createOfflineQueue(
  dbName = "toolbox-offline-v1",
  storeName = "pending_actions",
  { userScope = "" } = {},
) {
  let activeScope = String(userScope || "").trim().toLowerCase();

  function openDb() {
    return new Promise((resolve, reject) => {
      if (typeof window === "undefined" || !("indexedDB" in window)) {
        reject(new Error("IndexedDB unavailable"));
        return;
      }
      const req = indexedDB.open(dbName, 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(storeName)) {
          db.createObjectStore(storeName, { keyPath: "client_id" });
        }
      };
      req.onsuccess = () => {
        const db = req.result;
        db.onversionchange = () => db.close();
        resolve(db);
      };
      req.onerror = () => reject(req.error);
    });
  }

  async function withDb(fn) {
    const db = await openDb();
    try {
      return await fn(db);
    } finally {
      try {
        db.close();
      } catch {
        // ignore close errors
      }
    }
  }

  function setUserScope(nextScope) {
    activeScope = String(nextScope || "").trim().toLowerCase();
  }

  async function enqueue(kind, payload = {}, clientId = "") {
    const record = {
      client_id: clientId || `tbq_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
      kind: String(kind),
      payload: payload || {},
      user_scope: activeScope,
      created_at: new Date().toISOString(),
    };
    await withDb(
      (db) =>
        new Promise((resolve, reject) => {
          const tx = db.transaction(storeName, "readwrite");
          tx.objectStore(storeName).put(record);
          tx.oncomplete = () => resolve();
          tx.onerror = () => reject(tx.error);
        }),
    );
    return record;
  }

  async function list() {
    try {
      const items = await withDb(
        (db) =>
          new Promise((resolve, reject) => {
            const tx = db.transaction(storeName, "readonly");
            const req = tx.objectStore(storeName).getAll();
            req.onsuccess = () => resolve(req.result || []);
            req.onerror = () => reject(req.error);
          }),
      );
      const filtered = activeScope
        ? items.filter((item) => !item.user_scope || item.user_scope === activeScope)
        : items;
      filtered.sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)));
      return filtered;
    } catch {
      return [];
    }
  }

  async function remove(clientIds) {
    if (!clientIds || !clientIds.length) return;
    await withDb(
      (db) =>
        new Promise((resolve, reject) => {
          const tx = db.transaction(storeName, "readwrite");
          const store = tx.objectStore(storeName);
          for (const id of clientIds) store.delete(id);
          tx.oncomplete = () => resolve();
          tx.onerror = () => reject(tx.error);
        }),
    );
  }

  async function clear() {
    try {
      await withDb(
        (db) =>
          new Promise((resolve, reject) => {
            const tx = db.transaction(storeName, "readwrite");
            tx.objectStore(storeName).clear();
            tx.oncomplete = () => resolve();
            tx.onerror = () => reject(tx.error);
          }),
      );
    } catch {
      // ignore when IndexedDB unavailable
    }
  }

  async function count() {
    const items = await list();
    return items.length;
  }

  return { enqueue, list, remove, clear, count, setUserScope };
}

/** Probe /healthz with redirect:"manual" so Wake Portal 302/530 responses read cleanly as asleep. */
export async function checkServerAwake(timeoutMs = 2500) {
  const ctrl = new AbortController();
  const timer = window.setTimeout(() => ctrl.abort(), timeoutMs);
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
    window.clearTimeout(timer);
  }
}

/**
 * Purge offline queue and cached user API responses on Sign Out.
 */
export async function purgeOnSignOut({
  queue = null,
  dataCachePrefix = "",
  clearCacheMessage = "CLEAR_USER_CACHES",
} = {}) {
  if (queue && typeof queue.clear === "function") {
    await queue.clear();
  }
  try {
    if (typeof navigator !== "undefined" && navigator.serviceWorker?.controller) {
      navigator.serviceWorker.controller.postMessage({ type: clearCacheMessage });
    }
  } catch {
    // ignore SW messaging failures
  }
  try {
    if (typeof caches !== "undefined") {
      const keys = await caches.keys();
      await Promise.all(
        keys
          .filter((k) => k.includes("-data-") || (dataCachePrefix && k.startsWith(dataCachePrefix)))
          .map((k) => caches.delete(k)),
      );
    }
  } catch {
    // ignore CacheStorage errors
  }
}
