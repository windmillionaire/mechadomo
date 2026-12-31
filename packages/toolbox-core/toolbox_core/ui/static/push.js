/* Personal Toolbox Shared UI Chassis — Shared Per-Origin Web Push Reminders Module */

import { disableAutofill } from "./autofill.js";
import { tbIcon } from "./icons.js";
import { showToast } from "./toast.js";
import { detectBrowserTimezone, getTimezoneHeaders } from "./tz.js";

/**
 * @typedef {(url: string, opts?: RequestInit) => Promise<any>} PushApiFetchFn
 */

/**
 * @typedef {object} PushSlotConfig
 * @property {string} id
 * @property {string} [label]
 * @property {string} [description]
 * @property {boolean} [enabled]
 * @property {boolean} [default_enabled]
 * @property {string} [time]
 * @property {string} [default_time]
 * @property {boolean} [supports_skip_if_done]
 */

/**
 * @typedef {object} PushSettingsPayload
 * @property {boolean} [supported]
 * @property {boolean} [configured]
 * @property {boolean} [sample_disabled]
 * @property {string} [vapid_public_key]
 * @property {string} [effective_timezone]
 * @property {number} [subscriptions_count]
 * @property {number} [pruned_expired]
 * @property {Array<{ sub_id?: string, device_label?: string, updated_at?: string }>} [devices]
 * @property {Record<string, any>} [preferences]
 * @property {PushSlotConfig[]} [slots]
 */

/**
 * @typedef {object} RenderPushSectionOptions
 * @property {PushSettingsPayload | null} [pushData]
 * @property {((nextData: PushSettingsPayload) => void) | null} [onUpdated]
 * @property {PushApiFetchFn | null} [apiFetch]
 */

/**
 * @typedef {object} SyncPushOptions
 * @property {PushApiFetchFn | null} [apiFetch]
 * @property {((cfg: PushSettingsPayload) => void) | null} [onExpiredToast]
 */

/**
 * @typedef {object} DisablePushOptions
 * @property {PushApiFetchFn | null} [apiFetch]
 * @property {boolean} [silent]
 */

let _autoResyncAttempted = false;

/**
 * Convert a URL-safe base64 VAPID public key into a Uint8Array for PushManager.subscribe().
 * @param {string} base64String
 * @returns {Uint8Array}
 */
export function urlBase64ToUint8Array(base64String) {
  const clean = String(base64String || "").trim();
  const padding = "=".repeat((4 - (clean.length % 4)) % 4);
  const base64 = (clean + padding).replaceAll("-", "+").replaceAll("_", "/");
  const rawData =
    typeof window !== "undefined" && typeof window.atob === "function"
      ? window.atob(base64)
      : globalThis.atob(base64);
  const outputArray = new Uint8Array(rawData.length);
  for (let i = 0; i < rawData.length; i += 1) {
    outputArray[i] = rawData.charCodeAt(i);
  }
  return outputArray;
}

/**
 * True when running on iOS / iPadOS browsers where Web Push requires Home Screen PWA install.
 * @returns {boolean}
 */
export function isIosBrowser() {
  if (typeof navigator === "undefined") return false;
  const ua = navigator.userAgent || "";
  return (
    /iPad|iPhone|iPod/i.test(ua) ||
    (navigator.platform === "MacIntel" && Number(navigator.maxTouchPoints || 0) > 1)
  );
}

/**
 * True when running as an installed standalone PWA.
 * @returns {boolean}
 */
export function isStandalonePwa() {
  if (typeof window === "undefined") return false;
  const nav = /** @type {Navigator & { standalone?: boolean }} */ (window.navigator);
  return Boolean(
    nav?.standalone || window.matchMedia?.("(display-mode: standalone)")?.matches,
  );
}

/**
 * Return a human-readable device label for the current browser/PWA environment.
 * @returns {string}
 */
export function detectDeviceLabel() {
  if (typeof navigator === "undefined") return "Browser Device";
  const ua = navigator.userAgent || "";
  if (/Android/i.test(ua)) return isStandalonePwa() ? "Android PWA" : "Android Browser";
  if (isIosBrowser()) return isStandalonePwa() ? "iOS Home Screen PWA" : "iOS Safari";
  if (/Mac/i.test(ua)) return "macOS Browser";
  if (/Win/i.test(ua)) return "Windows Browser";
  if (/Linux/i.test(ua)) return "Linux Browser";
  return "Browser Device";
}

/**
 * Inspect the active browser PushSubscription for this origin.
 * @returns {Promise<PushSubscription | null>}
 */
export async function getCurrentBrowserPushSubscription() {
  if (
    typeof navigator === "undefined" ||
    typeof window === "undefined" ||
    !("serviceWorker" in navigator) ||
    !("PushManager" in window)
  ) {
    return null;
  }
  try {
    const reg = await navigator.serviceWorker.ready;
    return await reg.pushManager.getSubscription();
  } catch {
    return null;
  }
}

/**
 * Compute the deterministic `sub_<28 hex>` identifier matching `toolbox_core.push.subscription_id_for_endpoint`.
 * @param {string} endpoint
 * @returns {Promise<string>}
 */
export async function subIdForEndpoint(endpoint) {
  const clean = String(endpoint || "").trim();
  const subtle =
    typeof window !== "undefined" ? window.crypto?.subtle : globalThis.crypto?.subtle;
  if (!clean || !subtle) return "";
  try {
    const digest = await subtle.digest("SHA-256", new TextEncoder().encode(clean));
    const hex = Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
    return `sub_${hex.slice(0, 28)}`;
  } catch {
    return "";
  }
}

/**
 * @param {PushApiFetchFn | null | undefined} apiFetch
 * @param {string} url
 * @param {RequestInit} [opts]
 * @returns {Promise<any>}
 */
async function requestJson(apiFetch, url, opts = {}) {
  const headers = {
    Accept: "application/json",
    ...getTimezoneHeaders(),
    ...(opts.body && typeof opts.body === "string" ? { "Content-Type": "application/json" } : {}),
    .../** @type {Record<string, string>} */ (opts.headers),
  };
  const init = {
    credentials: /** @type {RequestCredentials} */ ("same-origin"),
    cache: /** @type {RequestCache} */ ("no-store"),
    ...opts,
    headers,
  };

  const res =
    typeof apiFetch === "function" ? await apiFetch(url, init) : await fetch(url, init);

  if (res && typeof res === "object" && "ok" in res && typeof res.json === "function") {
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data?.detail || data?.error || `Request failed (${res.status})`);
    }
    return data;
  }
  return res;
}

/**
 * Mint a fresh browser PushSubscription and register it with `POST /api/push/subscribe`.
 * @param {string} vapidPublicKey
 * @param {PushSubscription | null} [existingSub=null]
 * @param {PushApiFetchFn | null} [apiFetch=null]
 * @param {ServiceWorkerRegistration | null} [swReg=null]
 * @returns {Promise<PushSubscription>}
 */
async function subscribeFreshPushEndpoint(
  vapidPublicKey,
  existingSub = null,
  apiFetch = null,
  swReg = null,
) {
  const reg = swReg || (await navigator.serviceWorker.ready);
  if (existingSub) {
    try {
      await existingSub.unsubscribe();
    } catch {
      // Ignore stale unsubscribe error
    }
  }
  const freshSub = await reg.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: /** @type {BufferSource} */ (urlBase64ToUint8Array(vapidPublicKey)),
  });
  const json = freshSub.toJSON();
  await requestJson(apiFetch, "/api/push/subscribe", {
    method: "POST",
    body: JSON.stringify({
      endpoint: json.endpoint,
      p256dh: json.keys?.p256dh || "",
      auth: json.keys?.auth || "",
      device_label: detectDeviceLabel(),
    }),
  });
  return freshSub;
}

/**
 * Normalize push reminder slots from either the declarative `slots` array or legacy `preferences` keys.
 * @param {PushSettingsPayload | null | undefined} cfg
 * @returns {Array<{
 *   id: string,
 *   label: string,
 *   description: string,
 *   enabled: boolean,
 *   time: string,
 *   supports_skip_if_done: boolean,
 * }>}
 */
function normalizePushSlots(cfg) {
  const prefs = (cfg && typeof cfg.preferences === "object" && cfg.preferences) || {};
  /** @type {Record<string, Record<string, any>>} */
  const prefSlotMap = {};
  if (Array.isArray(prefs.slots)) {
    for (const item of prefs.slots) {
      if (item && typeof item === "object" && item.id) {
        prefSlotMap[String(item.id)] = item;
      }
    }
  } else if (prefs.slots && typeof prefs.slots === "object") {
    for (const [k, v] of Object.entries(prefs.slots)) {
      if (v && typeof v === "object") {
        prefSlotMap[String(k)] = v;
      }
    }
  }

  const sourceSlots =
    Array.isArray(cfg?.slots) && cfg.slots.length > 0
      ? cfg.slots
      : Array.isArray(prefs.slots) && prefs.slots.length > 0
        ? prefs.slots
        : null;

  if (sourceSlots) {
    return sourceSlots
      .filter((s) => s && typeof s === "object" && s.id)
      .map((slot) => {
        const id = String(slot.id);
        const saved = prefSlotMap[id] || {};
        const enabledKey = `${id}_enabled`;
        const timeKey = `${id}_time`;
        const enabled =
          typeof saved.enabled === "boolean"
            ? saved.enabled
            : typeof prefs[enabledKey] === "boolean"
              ? prefs[enabledKey]
              : typeof slot.enabled === "boolean"
                ? slot.enabled
                : Boolean(slot.default_enabled);
        const time = String(
          saved.time || prefs[timeKey] || slot.time || slot.default_time || "08:30",
        );
        return {
          id,
          label: String(slot.label || saved.label || id),
          description: String(slot.description || saved.description || ""),
          enabled,
          time,
          supports_skip_if_done:
            slot.supports_skip_if_done !== undefined
              ? slot.supports_skip_if_done !== false
              : saved.supports_skip_if_done !== false,
        };
      });
  }

  // Fallback for legacy health-style payloads lacking explicit slots metadata
  if ("evening_enabled" in prefs || "morning_enabled" in prefs) {
    return [
      {
        id: "evening",
        label: "Evening reminder",
        description: "",
        enabled: prefs.evening_enabled !== false,
        time: String(prefs.evening_time || "20:30"),
        supports_skip_if_done: true,
      },
      {
        id: "morning",
        label: "Morning reminder",
        description: "",
        enabled: Boolean(prefs.morning_enabled),
        time: String(prefs.morning_time || "08:30"),
        supports_skip_if_done: true,
      },
    ];
  }

  return [];
}

/**
 * Check and self-heal this browser's Web Push subscription on app startup.
 * Automatically re-subscribes if permission is granted but the server pruned an expired endpoint.
 *
 * @param {SyncPushOptions} [options]
 * @returns {Promise<{ config: PushSettingsPayload | null, subscribedOnThisDevice: boolean, endpoint: string }>}
 */
export async function syncPushSubscriptionOnLoad({ apiFetch = null, onExpiredToast = null } = {}) {
  try {
    /** @type {PushSettingsPayload} */
    let cfg = await requestJson(apiFetch, "/api/push/settings");
    let browserSub = await getCurrentBrowserPushSubscription();
    let localSubId = browserSub?.endpoint ? await subIdForEndpoint(browserSub.endpoint) : "";
    let serverSubIds = new Set((cfg?.devices || []).map((d) => String(d.sub_id || "")));

    const notifPermission =
      typeof window !== "undefined" && "Notification" in window
        ? window.Notification.permission
        : "default";

    const needsResync = Boolean(
      browserSub &&
        cfg?.configured &&
        cfg?.vapid_public_key &&
        notifPermission === "granted" &&
        localSubId &&
        !serverSubIds.has(localSubId) &&
        !_autoResyncAttempted,
    );

    if (needsResync) {
      _autoResyncAttempted = true;
      try {
        browserSub = await subscribeFreshPushEndpoint(
          String(cfg.vapid_public_key),
          browserSub,
          apiFetch,
        );
        localSubId = browserSub?.endpoint ? await subIdForEndpoint(browserSub.endpoint) : "";
        cfg = await requestJson(apiFetch, "/api/push/settings");
        serverSubIds = new Set((cfg?.devices || []).map((d) => String(d.sub_id || "")));
        showToast("Push reminders reconnected on this device", { tone: "ok" });
      } catch {
        // Leave unsubscribed state visible so the user can re-enable manually
      }
    }

    const subscribedOnThisDevice = Boolean(
      browserSub && (!localSubId || serverSubIds.has(localSubId)),
    );
    if (!subscribedOnThisDevice && Number(cfg?.pruned_expired || 0) > 0) {
      if (typeof onExpiredToast === "function") {
        onExpiredToast(cfg);
      } else {
        showToast("A push subscription expired. Re-enable Push Reminders in Settings.", {
          tone: "warm",
        });
      }
    }

    return {
      config: cfg,
      subscribedOnThisDevice,
      endpoint: subscribedOnThisDevice ? browserSub?.endpoint || "" : "",
    };
  } catch {
    return {
      config: null,
      subscribedOnThisDevice: false,
      endpoint: "",
    };
  }
}

/**
 * Unsubscribe the current browser device from Web Push and delete its endpoint on the server.
 *
 * @param {DisablePushOptions} [options]
 * @returns {Promise<{ ok: boolean, endpoint: string }>}
 */
export async function disablePushOnThisDevice({ apiFetch = null, silent = false } = {}) {
  const sub = await getCurrentBrowserPushSubscription();
  const endpoint = sub?.endpoint || "";
  if (sub) {
    try {
      await sub.unsubscribe();
    } catch {
      // ignore unsubscribe error
    }
  }
  if (endpoint) {
    try {
      await requestJson(apiFetch, `/api/push/subscribe?endpoint=${encodeURIComponent(endpoint)}`, {
        method: "DELETE",
      });
    } catch {
      // ignore unauthenticated / network errors during sign-out cleanup
    }
  }
  if (!silent) {
    showToast("Push reminders turned off on this device", { tone: "accent" });
  }
  return { ok: true, endpoint };
}

/**
 * Create a zero-width-jump loadable button with icon + label + `<progress class="tb-spinner">`.
 * @param {{ label: string, className: string, icon?: string, type?: "button" | "submit" }} opts
 * @returns {HTMLButtonElement}
 */
function makeLoadableBtn({ label, className, icon = "", type = "button" }) {
  const btn = document.createElement("button");
  btn.type = type;
  btn.className = `${className} btn-loadable`;
  const content = document.createElement("span");
  content.className = "btn-content";
  if (icon) content.append(tbIcon(icon, "sm"));
  const textSpan = document.createElement("span");
  textSpan.textContent = label;
  content.append(textSpan);
  const spinner = document.createElement("progress");
  spinner.className = "tb-spinner tb-spinner-sm";
  spinner.setAttribute("aria-label", "Working");
  btn.append(content, spinner);
  return btn;
}

/**
 * @param {HTMLButtonElement | null} btn
 * @param {boolean} loading
 * @returns {void}
 */
function setBtnLoading(btn, loading) {
  if (!btn) return;
  btn.dataset.loading = loading ? "true" : "false";
  btn.disabled = loading;
  if (loading) {
    btn.setAttribute("aria-busy", "true");
    btn.setAttribute("aria-disabled", "true");
  } else {
    btn.removeAttribute("aria-busy");
    btn.removeAttribute("aria-disabled");
  }
}

/**
 * Render the declarative Web Push Reminders section inside a Settings container.
 * Handles device status pill, iOS Home Screen hint, Enable / Send Test / Disable controls,
 * and reminder slot switches + time inputs + `skip_if_done` switch (all autofill-guarded).
 *
 * @param {HTMLElement | null} container
 * @param {RenderPushSectionOptions} [options]
 * @returns {{ refresh: (nextData?: PushSettingsPayload | null) => Promise<void>, destroy: () => void }}
 */
export function renderPushSettingsSection(
  container,
  { pushData = null, onUpdated = null, apiFetch = null } = {},
) {
  if (!container) {
    return { async refresh() {}, destroy() {} };
  }

  let destroyed = false;
  /** @type {PushSettingsPayload | null} */
  let currentCfg = pushData;
  let subscribedOnThisDevice = false;
  /** @type {ServiceWorkerRegistration | null} */
  let cachedSwReg = null;
  if (typeof navigator !== "undefined" && "serviceWorker" in navigator) {
    navigator.serviceWorker.ready
      .then((reg) => {
        cachedSwReg = reg;
      })
      .catch(() => {});
  }

  const section = document.createElement("section");
  section.className = "tb-settings-section";
  section.dataset.tbPushSection = "true";

  const head = document.createElement("div");
  head.className = "tb-settings-section-head";
  const titleWrap = document.createElement("div");
  titleWrap.className = "tb-settings-title-wrap";
  const h3 = document.createElement("h3");
  h3.className = "tb-settings-heading";
  h3.textContent = "Push Reminders";
  titleWrap.append(tbIcon("bell", "md"), h3);

  const statusPill = document.createElement("span");
  statusPill.className = "pill";
  statusPill.dataset.tbPushStatusPill = "true";
  statusPill.textContent = "Checking...";
  head.append(titleWrap, statusPill);

  const summaryEl = document.createElement("p");
  summaryEl.className = "tb-settings-meta muted tiny";
  summaryEl.dataset.tbPushSummary = "true";

  const iosHint = document.createElement("div");
  iosHint.className = "banner";
  iosHint.dataset.tbPushIosHint = "true";
  iosHint.hidden = true;
  const iosText = document.createElement("span");
  iosText.textContent = "Add this app to your iOS Home Screen to enable push reminders.";
  iosHint.append(iosText);

  const uncfgHint = document.createElement("p");
  uncfgHint.className = "tb-settings-help muted tiny";
  uncfgHint.dataset.tbPushUnconfiguredHint = "true";
  uncfgHint.hidden = true;
  uncfgHint.textContent = "Run ./setup.sh push-setup on your host to configure Web Push keys.";

  const actionsRow = document.createElement("div");
  actionsRow.className = "tb-settings-actions";

  const enableBtn = makeLoadableBtn({
    label: "Enable on This Device",
    className: "btn btn-primary btn-sm",
    icon: "bell",
  });
  enableBtn.dataset.tbPushEnable = "true";

  const testBtn = makeLoadableBtn({
    label: "Send Test",
    className: "btn btn-secondary btn-sm",
  });
  testBtn.dataset.tbPushTest = "true";
  testBtn.hidden = true;

  const disableBtn = makeLoadableBtn({
    label: "Disable on This Device",
    className: "btn btn-danger-ghost btn-sm",
  });
  disableBtn.dataset.tbPushDisable = "true";
  disableBtn.hidden = true;

  actionsRow.append(enableBtn, testBtn, disableBtn);

  const scheduleForm = document.createElement("form");
  disableAutofill(scheduleForm);
  scheduleForm.className = "tb-push-form";
  scheduleForm.dataset.tbPushForm = "true";

  const slotsList = document.createElement("div");
  slotsList.className = "tb-push-slots";

  const skipWrap = document.createElement("label");
  skipWrap.className = "tb-switch-row";
  skipWrap.hidden = true;
  const skipCopy = document.createElement("span");
  skipCopy.className = "tb-switch-copy";
  const skipTitle = document.createElement("span");
  skipTitle.textContent = "Skip if already logged today";
  skipCopy.append(skipTitle);
  const skipInput = document.createElement("input");
  skipInput.type = "checkbox";
  skipInput.setAttribute("role", "switch");
  skipInput.className = "tb-switch";
  skipInput.dataset.tbPushSkipDone = "true";
  skipWrap.append(skipCopy, skipInput);

  const formFoot = document.createElement("div");
  formFoot.className = "tb-settings-actions";
  const saveScheduleBtn = makeLoadableBtn({
    label: "Save Schedule",
    className: "btn btn-secondary btn-sm",
    type: "submit",
  });
  saveScheduleBtn.dataset.tbPushSave = "true";
  const inlineStatus = document.createElement("span");
  inlineStatus.className = "muted tiny";
  inlineStatus.setAttribute("role", "status");
  inlineStatus.dataset.tbPushStatusText = "true";
  formFoot.append(saveScheduleBtn, inlineStatus);

  scheduleForm.append(slotsList, skipWrap, formFoot);
  section.append(head, summaryEl, iosHint, uncfgHint, actionsRow, scheduleForm);
  container.replaceChildren(section);

  /** @type {Array<{ id: string, toggle: HTMLInputElement, timeInput: HTMLInputElement }>} */
  let slotControls = [];

  /** @param {string} msg */
  function setInlineStatus(msg) {
    inlineStatus.textContent = String(msg || "");
  }

  /** @returns {void} */
  function renderState() {
    if (destroyed) return;
    const cfg = currentCfg;
    const supported =
      typeof navigator !== "undefined" &&
      typeof window !== "undefined" &&
      "serviceWorker" in navigator &&
      "PushManager" in window &&
      "Notification" in window;
    const iosNeedsInstall = isIosBrowser() && !isStandalonePwa();
    const permission =
      typeof window !== "undefined" && "Notification" in window
        ? window.Notification.permission
        : "unsupported";
    const serverConfigured = Boolean(cfg?.configured);
    const sampleDisabled = Boolean(cfg?.sample_disabled);
    const subCount = Number(cfg?.subscriptions_count || 0);
    const tzTxt = String(cfg?.effective_timezone || detectBrowserTimezone() || "UTC");

    iosHint.hidden = sampleDisabled || !iosNeedsInstall;
    uncfgHint.textContent = sampleDisabled
      ? "Push reminders are disabled in Sample Workspace."
      : "Run ./setup.sh push-setup on your host to configure Web Push keys.";
    uncfgHint.hidden = serverConfigured || !cfg;

    summaryEl.textContent = sampleDisabled
      ? "Disabled while previewing sample data"
      : subCount
        ? `${subCount} subscribed device${subCount === 1 ? "" : "s"} · ${tzTxt}`
        : `No devices subscribed · ${tzTxt}`;

    statusPill.className = "pill";
    if (!cfg) {
      statusPill.textContent = "Unavailable";
      statusPill.classList.add("pill-warn");
      enableBtn.disabled = true;
      enableBtn.hidden = false;
      testBtn.hidden = true;
      disableBtn.hidden = true;
    } else if (sampleDisabled) {
      statusPill.textContent = "Sample Mode";
      enableBtn.disabled = true;
      enableBtn.hidden = true;
      testBtn.hidden = true;
      disableBtn.hidden = true;
    } else if (!serverConfigured) {
      statusPill.textContent = "Setup Needed";
      statusPill.classList.add("pill-warn");
      enableBtn.disabled = true;
      enableBtn.hidden = false;
      testBtn.hidden = true;
      disableBtn.hidden = true;
    } else if (iosNeedsInstall) {
      statusPill.textContent = "Add to Home Screen";
      statusPill.classList.add("pill-warn");
      enableBtn.disabled = true;
      enableBtn.hidden = false;
      testBtn.hidden = subCount === 0;
      disableBtn.hidden = true;
    } else if (!supported) {
      statusPill.textContent = "Browser Unsupported";
      enableBtn.disabled = true;
      enableBtn.hidden = false;
      testBtn.hidden = subCount === 0;
      disableBtn.hidden = true;
    } else if (permission === "denied") {
      statusPill.textContent = "Blocked in Browser";
      statusPill.classList.add("pill-danger");
      enableBtn.disabled = true;
      enableBtn.hidden = false;
      testBtn.hidden = subCount === 0;
      disableBtn.hidden = true;
    } else if (subscribedOnThisDevice) {
      statusPill.textContent = "Active on This Device";
      statusPill.classList.add("pill-ok");
      enableBtn.hidden = true;
      testBtn.hidden = false;
      disableBtn.hidden = false;
    } else {
      statusPill.textContent = subCount > 0 ? "Active Elsewhere" : "Off";
      enableBtn.disabled = false;
      enableBtn.hidden = false;
      testBtn.hidden = subCount === 0;
      disableBtn.hidden = true;
    }

    // Render declarative reminder slots
    const slots = normalizePushSlots(cfg);
    slotsList.replaceChildren();
    slotControls = [];

    if (slots.length === 0) {
      scheduleForm.hidden = true;
      return;
    }
    scheduleForm.hidden = false;

    const anySkipSupported = slots.some((s) => s.supports_skip_if_done);
    skipWrap.hidden = !anySkipSupported;
    if (anySkipSupported) {
      skipInput.checked = cfg?.preferences?.skip_if_done !== false;
    }

    for (const slot of slots) {
      const row = document.createElement("div");
      row.className = "tb-settings-row tb-push-slot-row";
      row.dataset.pushSlot = slot.id;

      const copy = document.createElement("div");
      copy.className = "tb-settings-row-copy";
      const lbl = document.createElement("label");
      lbl.className = "tb-settings-row-label";
      const toggleId = `tb-push-slot-${slot.id}-enabled`;
      lbl.htmlFor = toggleId;
      lbl.textContent = slot.label;
      copy.append(lbl);
      if (slot.description) {
        const desc = document.createElement("span");
        desc.className = "tb-settings-help muted tiny";
        desc.textContent = slot.description;
        copy.append(desc);
      }

      const controls = document.createElement("div");
      controls.className = "tb-push-slot-controls";

      const timeInput = document.createElement("input");
      timeInput.type = "time";
      disableAutofill(timeInput);
      timeInput.className = "tb-input tb-push-time";
      timeInput.id = `tb-push-slot-${slot.id}-time`;
      timeInput.name = `${slot.id}_time`;
      timeInput.value = slot.time || "08:30";
      timeInput.disabled = !slot.enabled;
      timeInput.setAttribute("aria-label", `${slot.label} time`);

      const toggle = document.createElement("input");
      toggle.type = "checkbox";
      toggle.setAttribute("role", "switch");
      toggle.className = "tb-switch";
      toggle.id = toggleId;
      toggle.name = `${slot.id}_enabled`;
      toggle.checked = Boolean(slot.enabled);
      toggle.addEventListener("change", () => {
        timeInput.disabled = !toggle.checked;
      });

      controls.append(timeInput, toggle);
      row.append(copy, controls);
      slotsList.append(row);
      slotControls.push({ id: slot.id, toggle, timeInput });
    }
  }

  /** @param {PushSettingsPayload | null} [nextData] */
  async function refresh(nextData = undefined) {
    if (destroyed) return;
    if (nextData !== undefined) {
      currentCfg = nextData;
    } else {
      try {
        currentCfg = await requestJson(apiFetch, "/api/push/settings");
      } catch {
        // Keep last known config if refresh failed
      }
    }
    const browserSub = await getCurrentBrowserPushSubscription();
    const localSubId = browserSub?.endpoint ? await subIdForEndpoint(browserSub.endpoint) : "";
    const serverSubIds = new Set((currentCfg?.devices || []).map((d) => String(d.sub_id || "")));
    subscribedOnThisDevice = Boolean(browserSub && (!localSubId || serverSubIds.has(localSubId)));
    renderState();
  }

  enableBtn.addEventListener("click", async () => {
    if (!currentCfg?.configured || !currentCfg?.vapid_public_key) {
      showToast("Web Push is not configured on this host.", { tone: "warm" });
      return;
    }
    if (
      typeof navigator === "undefined" ||
      !("serviceWorker" in navigator) ||
      !("PushManager" in window) ||
      !("Notification" in window)
    ) {
      showToast("This browser does not support Web Push.", { tone: "warm" });
      return;
    }
    setBtnLoading(enableBtn, true);
    setInlineStatus("Requesting notification permission...");
    try {
      const perm = await window.Notification.requestPermission();
      if (perm !== "granted") {
        setInlineStatus("Notification permission not granted.");
        renderState();
        return;
      }
      const reg = cachedSwReg || (await navigator.serviceWorker.ready);
      cachedSwReg = reg;
      const existingSub = await reg.pushManager.getSubscription();
      const existingSubId = existingSub?.endpoint ? await subIdForEndpoint(existingSub.endpoint) : "";
      const serverSubIds = new Set((currentCfg?.devices || []).map((d) => String(d.sub_id || "")));
      if (!existingSub || (existingSubId && !serverSubIds.has(existingSubId))) {
        await subscribeFreshPushEndpoint(
          String(currentCfg.vapid_public_key),
          existingSub,
          apiFetch,
          reg,
        );
      } else {
        const json = existingSub.toJSON();
        await requestJson(apiFetch, "/api/push/subscribe", {
          method: "POST",
          body: JSON.stringify({
            endpoint: json.endpoint,
            p256dh: json.keys?.p256dh || "",
            auth: json.keys?.auth || "",
            device_label: detectDeviceLabel(),
          }),
        });
      }
      setInlineStatus("Enabled on this device.");
      showToast("Push reminders enabled on this device", { tone: "ok" });
      await refresh();
      if (currentCfg && typeof onUpdated === "function") onUpdated(currentCfg);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Could not enable reminders.";
      setInlineStatus(msg);
      showToast(msg, { tone: "danger" });
    } finally {
      setBtnLoading(enableBtn, false);
      renderState();
    }
  });

  testBtn.addEventListener("click", async () => {
    setBtnLoading(testBtn, true);
    setInlineStatus("Sending test...");
    try {
      await requestJson(apiFetch, "/api/push/test", { method: "POST" });
      setInlineStatus("Test notification sent.");
      showToast("Test notification sent", { tone: "ok" });
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Could not send test notification.";
      setInlineStatus(msg);
      showToast(msg, { tone: "danger" });
    } finally {
      setBtnLoading(testBtn, false);
    }
  });

  disableBtn.addEventListener("click", async () => {
    setBtnLoading(disableBtn, true);
    try {
      await disablePushOnThisDevice({ apiFetch, silent: false });
      setInlineStatus("Disabled on this device.");
      await refresh();
      if (currentCfg && typeof onUpdated === "function") onUpdated(currentCfg);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Could not disable reminders.";
      setInlineStatus(msg);
      showToast(msg, { tone: "danger" });
    } finally {
      setBtnLoading(disableBtn, false);
    }
  });

  scheduleForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    setBtnLoading(saveScheduleBtn, true);
    setInlineStatus("Saving schedule...");
    try {
      /** @type {Record<string, any>} */
      const slotsMap = {};
      /** @type {Record<string, any>} */
      const payload = {
        enabled: slotControls.some((c) => c.toggle.checked),
        slots: slotsMap,
      };
      for (const ctrl of slotControls) {
        const enabled = Boolean(ctrl.toggle.checked);
        const time = String(ctrl.timeInput.value || "08:30");
        slotsMap[ctrl.id] = { enabled, time };
        payload[`${ctrl.id}_enabled`] = enabled;
        payload[`${ctrl.id}_time`] = time;
      }
      if (!skipWrap.hidden) {
        payload.skip_if_done = Boolean(skipInput.checked);
      }
      const res = await requestJson(apiFetch, "/api/push/preferences", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      const syncedCount = Number(res?.synced_count || 0);
      setInlineStatus(
        syncedCount > 0
          ? `Saved and synced to ${syncedCount} device${syncedCount === 1 ? "" : "s"}.`
          : "Reminder schedule saved.",
      );
      showToast("Reminder schedule saved", { tone: "ok" });
      await refresh();
      if (currentCfg && typeof onUpdated === "function") onUpdated(currentCfg);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Could not save schedule.";
      setInlineStatus(msg);
      showToast(msg, { tone: "danger" });
    } finally {
      setBtnLoading(saveScheduleBtn, false);
    }
  });

  renderState();
  const hasFullPushData = Boolean(
    pushData &&
      typeof pushData === "object" &&
      ("configured" in pushData || "preferences" in pushData || Array.isArray(pushData.slots)),
  );
  void refresh(hasFullPushData ? pushData : undefined);

  return {
    refresh,
    destroy() {
      destroyed = true;
    },
  };
}
