/* Personal Toolbox Shared UI Chassis — IndexedDB Offline Queue, SW Update Lifecycle & Sign-Out Cache Purge */

import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

/**
 * @typedef {object} OfflineQueueOptions
 * @property {string} [userScope]
 */

/**
 * @typedef {object} OfflineQueueRecord
 * @property {string} client_id
 * @property {string} kind
 * @property {Record<string, any>} payload
 * @property {string} user_scope
 * @property {string} created_at
 * @property {string} [action_id]
 */

/**
 * @typedef {object} OfflineQueue
 * @property {(kind: string, payload?: Record<string, any>, clientId?: string, owner?: string) => Promise<OfflineQueueRecord>} enqueue
 * @property {() => Promise<OfflineQueueRecord[]>} list
 * @property {(clientIds: readonly string[], owner?: string) => Promise<void>} remove
 * @property {() => Promise<void>} clear
 * @property {() => Promise<number>} count
 * @property {(nextScope: string) => void} setUserScope
 * @property {(account: string) => Promise<void>} claimUnowned
 */

/**
 * @typedef {object} PurgeOnSignOutOptions
 * @property {{ clear?: () => Promise<void> | void } | null} [queue]
 * @property {string} [dataCachePrefix]
 * @property {string} [clearCacheMessage]
 * @property {readonly string[]} [localStorageKeys]
 */

/**
 * Create a scoped IndexedDB offline mutation queue for resilient PWA capture
 * while offline or while the host devbox is asleep behind Wake Portal.
 *
 * @param {string} [dbName="toolbox-offline-v1"]
 * @param {string} [storeName="pending_actions"]
 * @param {OfflineQueueOptions} [options]
 * @returns {OfflineQueue}
 */
export function createOfflineQueue(
  dbName = "toolbox-offline-v1",
  storeName = "pending_actions",
  { userScope = "" } = {},
) {
  let activeScope = String(userScope || "").trim();

  /** @returns {Promise<IDBDatabase>} */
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

  /**
   * @template T
   * @param {(db: IDBDatabase) => Promise<T>} fn
   * @returns {Promise<T>}
   */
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

  /**
   * @param {string} nextScope
   * @returns {void}
   */
  function setUserScope(nextScope) {
    activeScope = String(nextScope || "").trim();
  }

  // IndexedDB v1 keys are client_id. Namespace the on-disk key so two
  // accounts can use the same deterministic action id without overwriting.
  /**
   * @param {OfflineQueueRecord} record
   * @returns {OfflineQueueRecord}
   */
  function stored(record) {
    return {
      ...record,
      action_id: record.client_id,
      client_id: JSON.stringify([record.user_scope, record.client_id]),
    };
  }

  /**
   * @param {string} kind
   * @param {Record<string, any>} [payload={}]
   * @param {string} [clientId=""]
   * @param {string} [owner=activeScope]
   * @returns {Promise<OfflineQueueRecord>}
   */
  async function enqueue(kind, payload = {}, clientId = "", owner = activeScope) {
    /** @type {OfflineQueueRecord} */
    const record = {
      client_id: clientId || `tbq_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
      kind: String(kind),
      payload: payload || {},
      user_scope: owner,
      created_at: new Date().toISOString(),
    };
    await withDb(
      (db) =>
        /** @type {Promise<void>} */ (
          new Promise((resolve, reject) => {
            const tx = db.transaction(storeName, "readwrite");
            tx.objectStore(storeName).put(stored(record));
            tx.oncomplete = () => resolve();
            tx.onabort = () => reject(tx.error);
          })
        ),
    );
    return record;
  }

  /**
   * @param {string} scope
   * @returns {Promise<OfflineQueueRecord[]>}
   */
  async function readScope(scope) {
    try {
      const items = await withDb(
        (db) =>
          /** @type {Promise<OfflineQueueRecord[]>} */ (
            new Promise((resolve, reject) => {
              const tx = db.transaction(storeName, "readonly");
              const req = tx.objectStore(storeName).getAll();
              req.onsuccess = () => resolve(/** @type {OfflineQueueRecord[]} */ (req.result || []));
              req.onerror = () => reject(req.error);
            })
          ),
      );
      return items
        .filter((item) => (item.user_scope || "") === scope)
        .map((item) => ({ ...item, client_id: item.action_id || item.client_id }))
        .sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)));
    } catch {
      return [];
    }
  }

  /** @returns {Promise<OfflineQueueRecord[]>} */
  async function list() {
    const owner = activeScope;
    if (!owner) return [];
    const items = await readScope(owner);
    return owner === activeScope ? items : [];
  }

  /**
   * @param {string} scope
   * @param {Set<string> | null} ids
   * @param {string} [newOwner=""]
   * @returns {Promise<void>}
   */
  async function changeRecords(scope, ids, newOwner = "") {
    await withDb(
      (db) =>
        /** @type {Promise<void>} */ (
          new Promise((resolve, reject) => {
            const tx = db.transaction(storeName, "readwrite");
            const store = tx.objectStore(storeName);
            const req = store.openCursor();
            req.onsuccess = () => {
              const cursor = req.result;
              if (!cursor) return;
              const item = /** @type {OfflineQueueRecord} */ (cursor.value);
              const id = item.action_id || item.client_id;
              if ((item.user_scope || "") === scope && (!ids || ids.has(id))) {
                cursor.delete();
                if (newOwner) store.add(stored({ ...item, client_id: id, user_scope: newOwner }));
              }
              cursor.continue();
            };
            tx.oncomplete = () => resolve();
            tx.onabort = () => reject(tx.error);
          })
        ),
    );
  }

  /**
   * @param {readonly string[]} clientIds
   * @param {string} [owner=activeScope]
   * @returns {Promise<void>}
   */
  async function remove(clientIds, owner = activeScope) {
    if (!owner || owner !== activeScope || !clientIds?.length) return;
    await changeRecords(owner, new Set(clientIds));
  }

  /** @returns {Promise<void>} */
  async function clear() {
    if (!activeScope) return;
    await changeRecords(activeScope, null).catch(() => {});
  }

  /**
   * @param {string} account
   * @returns {Promise<void>}
   */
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

  /** @returns {Promise<number>} */
  async function count() {
    return (await list()).length;
  }

  return { enqueue, list, remove, clear, count, setUserScope, claimUnowned };
}

/**
 * Probe /healthz with redirect:"manual" so Wake Portal 302/530 responses read cleanly as asleep.
 * @param {number} [timeoutMs=2500]
 * @returns {Promise<boolean>}
 */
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
    /** @type {{ ok?: boolean } | null} */
    const data = await resp.json().catch(() => null);
    return Boolean(data && data.ok === true);
  } catch {
    return false;
  } finally {
    window.clearTimeout(timer);
  }
}

/**
 * @typedef {object} RegisterServiceWorkerOptions
 * @property {string} [scope]
 * @property {((worker: ServiceWorker, applyUpdate: () => void, registration: ServiceWorkerRegistration) => void) | null} [onUpdateReady]
 * @property {string} [updateMessage]
 * @property {string} [reloadLabel]
 * @property {(() => void) | null} [reload]
 */

/**
 * @typedef {object} _SwControllerState
 * @property {boolean} hadController
 * @property {boolean} reloadRequested
 * @property {boolean} reloading
 * @property {boolean} wired
 * @property {(() => void) | null} reloadFn
 */

/** @type {WeakMap<ServiceWorkerContainer, _SwControllerState>} */
const _swContainerState = new WeakMap();
/** @type {WeakSet<ServiceWorkerRegistration>} */
const _watchedRegistrations = new WeakSet();
/** @type {WeakSet<ServiceWorker>} */
const _promptedWorkers = new WeakSet();

/**
 * @param {ServiceWorkerContainer} swContainer
 * @param {(() => void) | null} [reloadFn=null]
 * @returns {_SwControllerState}
 */
function _ensureSwControllerState(swContainer, reloadFn = null) {
  let state = _swContainerState.get(swContainer);
  if (!state) {
    state = {
      hadController: Boolean(swContainer.controller),
      reloadRequested: false,
      reloading: false,
      wired: false,
      reloadFn: null,
    };
    _swContainerState.set(swContainer, state);
  }
  if (typeof reloadFn === "function") {
    state.reloadFn = reloadFn;
  }
  if (!state.wired && typeof swContainer.addEventListener === "function") {
    state.wired = true;
    swContainer.addEventListener("controllerchange", () => {
      if (!state || !state.hadController || !state.reloadRequested || state.reloading) return;
      state.reloading = true;
      if (typeof state.reloadFn === "function") {
        state.reloadFn();
      } else if (
        typeof window !== "undefined" &&
        window.location &&
        typeof window.location.reload === "function"
      ) {
        window.location.reload();
      }
    });
  }
  return state;
}

/**
 * @param {ServiceWorkerRegistration} reg
 * @param {ServiceWorkerContainer} swContainer
 * @param {RegisterServiceWorkerOptions} [options={}]
 * @returns {void}
 */
function _watchSwRegistration(reg, swContainer, options = {}) {
  if (!reg || _watchedRegistrations.has(reg)) return;
  _watchedRegistrations.add(reg);

  const state = _ensureSwControllerState(swContainer, options.reload || null);
  const {
    onUpdateReady = null,
    updateMessage = "App updated",
    reloadLabel = "Reload",
  } = options;

  /** @param {ServiceWorker | null | undefined} worker */
  const promptForWorker = (worker) => {
    if (!worker || !swContainer.controller || _promptedWorkers.has(worker)) return;
    _promptedWorkers.add(worker);
    state.hadController = true;

    const applyUpdate = () => {
      state.reloadRequested = true;
      try {
        worker.postMessage({ type: "SKIP_WAITING" });
      } catch {
        // ignore SW postMessage errors
      }
    };

    if (typeof onUpdateReady === "function") {
      onUpdateReady(worker, applyUpdate, reg);
      return;
    }

    showToast(updateMessage, {
      tone: "accent",
      actionLabel: reloadLabel,
      onAction: applyUpdate,
      persistent: true,
    });
  };

  /** @param {ServiceWorker | null | undefined} worker */
  const observeInstalling = (worker) => {
    if (!worker) return;
    if (worker.state === "installed") {
      promptForWorker(worker);
      return;
    }
    if (typeof worker.addEventListener === "function") {
      worker.addEventListener("statechange", () => {
        if (worker.state === "installed") {
          promptForWorker(worker);
        }
      });
    }
  };

  if (reg.waiting) {
    promptForWorker(reg.waiting);
  }
  if (reg.installing) {
    observeInstalling(reg.installing);
  }
  if (typeof reg.addEventListener === "function") {
    reg.addEventListener("updatefound", () => {
      observeInstalling(reg.installing);
    });
  }
}

/**
 * Passively watch an existing Service Worker registration for waiting updates and
 * surface a non-intrusive "App updated — Reload" toast without interrupting open tabs.
 *
 * @param {RegisterServiceWorkerOptions} [options]
 * @returns {void}
 */
export function watchToolboxServiceWorkerUpdates(options = {}) {
  if (typeof navigator === "undefined" || !navigator || !("serviceWorker" in navigator)) return;
  const sw = navigator.serviceWorker;
  if (!sw) return;
  _ensureSwControllerState(sw, options.reload || null);
  if (typeof sw.getRegistration === "function") {
    try {
      Promise.resolve(sw.getRegistration())
        .then((reg) => {
          if (reg) _watchSwRegistration(reg, sw, options);
        })
        .catch(() => undefined);
    } catch {
      // ignore restricted environments
    }
  }
  if (sw.ready && typeof sw.ready.then === "function") {
    sw.ready
      .then((reg) => {
        if (reg) _watchSwRegistration(reg, sw, options);
      })
      .catch(() => undefined);
  }
}

/**
 * Register a Personal Toolbox Service Worker with safe update lifecycle handling:
 * never forces skipWaiting mid-session; surfaces a non-intrusive "App updated" + "Reload"
 * toast when a waiting worker is installed, posting SKIP_WAITING on click and reloading
 * cleanly once on controllerchange.
 *
 * @param {string} [swUrl="/sw.js"]
 * @param {RegisterServiceWorkerOptions} [options]
 * @returns {Promise<ServiceWorkerRegistration | null>}
 */
export async function registerToolboxServiceWorker(swUrl = "/sw.js", options = {}) {
  if (typeof navigator === "undefined" || !navigator || !("serviceWorker" in navigator)) {
    return null;
  }
  const sw = navigator.serviceWorker;
  if (!sw || typeof sw.register !== "function") return null;

  _ensureSwControllerState(sw, options.reload || null);
  try {
    const reg = await sw.register(swUrl, { scope: options.scope || "/" });
    _watchSwRegistration(reg, sw, options);
    return reg;
  } catch {
    return null;
  }
}

/**
 * Purge offline queue and cached user API responses on Sign Out.
 * @param {PurgeOnSignOutOptions} [options]
 * @returns {Promise<void>}
 */
export async function purgeOnSignOut({
  queue = null,
  dataCachePrefix = "",
  clearCacheMessage = "CLEAR_USER_CACHES",
  localStorageKeys = [],
} = {}) {
  if (queue && typeof queue.clear === "function") {
    await queue.clear();
  }
  if (Array.isArray(localStorageKeys) && localStorageKeys.length && typeof localStorage !== "undefined") {
    for (const key of localStorageKeys) {
      try {
        localStorage.removeItem(key);
      } catch {
        // ignore storage restrictions
      }
    }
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
