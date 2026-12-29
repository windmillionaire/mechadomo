/* Personal Toolbox Shared UI Chassis — IndexedDB Offline Queue & Sign-Out Cache Purge */

import { confirmDialog } from "./dialog.js";

/**
 * Create a scoped IndexedDB offline mutation queue for resilient PWA capture
 * while offline or while the host devbox is asleep behind Wake Portal.
 */
export function createOfflineQueue(
  dbName = "toolbox-offline-v1",
  storeName = "pending_actions",
  { userScope = "" } = {},
) {
  let activeScope = String(userScope || "").trim();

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
    activeScope = String(nextScope || "").trim();
  }

  // IndexedDB v1 keys are client_id. Namespace the on-disk key so two
  // accounts can use the same deterministic action id without overwriting.
  function stored(record) {
    return {
      ...record,
      action_id: record.client_id,
      client_id: JSON.stringify([record.user_scope, record.client_id]),
    };
  }

  async function enqueue(kind, payload = {}, clientId = "", owner = activeScope) {
    const record = {
      client_id: clientId || `tbq_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
      kind: String(kind),
      payload: payload || {},
      user_scope: owner,
      created_at: new Date().toISOString(),
    };
    await withDb(
      (db) =>
        new Promise((resolve, reject) => {
          const tx = db.transaction(storeName, "readwrite");
          tx.objectStore(storeName).put(stored(record));
          tx.oncomplete = () => resolve();
          tx.onabort = () => reject(tx.error);
        }),
    );
    return record;
  }

  async function readScope(scope) {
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
      return items
        .filter((item) => (item.user_scope || "") === scope)
        .map((item) => ({ ...item, client_id: item.action_id || item.client_id }))
        .sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)));
    } catch {
      return [];
    }
  }

  async function list() {
    const owner = activeScope;
    if (!owner) return [];
    const items = await readScope(owner);
    return owner === activeScope ? items : [];
  }

  async function changeRecords(scope, ids, newOwner = "") {
    await withDb(
      (db) =>
        new Promise((resolve, reject) => {
          const tx = db.transaction(storeName, "readwrite");
          const store = tx.objectStore(storeName);
          const req = store.openCursor();
          req.onsuccess = () => {
            const cursor = req.result;
            if (!cursor) return;
            const item = cursor.value;
            const id = item.action_id || item.client_id;
            if ((item.user_scope || "") === scope && (!ids || ids.has(id))) {
              cursor.delete();
              if (newOwner) store.add(stored({ ...item, client_id: id, user_scope: newOwner }));
            }
            cursor.continue();
          };
          tx.oncomplete = () => resolve();
          tx.onabort = () => reject(tx.error);
        }),
    );
  }

  async function remove(clientIds, owner = activeScope) {
    if (!owner || owner !== activeScope || !clientIds?.length) return;
    await changeRecords(owner, new Set(clientIds));
  }

  async function clear() {
    if (!activeScope) return;
    await changeRecords(activeScope, null).catch(() => {});
  }

  async function claimUnowned(account) {
    // Cold-start captures and legacy records have no reliable owner. Never
    // expose their contents or replay them based solely on a new login.
    const owner = activeScope;
    if (!owner) return;
    const pending = await readScope("");
    if (owner !== activeScope || !pending.length) return;
    const ok = await confirmDialog({
      title: "Sync unassigned offline items?",
      message: `This device has ${pending.length} offline item(s) without an account. Only sync them to ${account} if they are yours.`,
      confirmLabel: "Sync my items",
      cancelLabel: "Keep separate",
    });
    if (ok && owner === activeScope) {
      await changeRecords("", new Set(pending.map((item) => item.client_id)), owner);
    }
  }

  async function count() {
    return (await list()).length;
  }

  return { enqueue, list, remove, clear, count, setUserScope, claimUnowned };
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
