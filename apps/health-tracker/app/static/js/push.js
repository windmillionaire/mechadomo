/* Health Tracker — Web Push Notifications (Android, iOS Home Screen PWA & Desktop) */

import { showToast } from "toolbox-ui";
import { apiJson } from "./api.js";
import { $, detectClientTimezone, setText } from "./dom.js";
import { state } from "./state.js";

export function urlBase64ToUint8Array(base64String) {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replaceAll("-", "+").replaceAll("_", "/");
  const rawData = window.atob(base64);
  const outputArray = new Uint8Array(rawData.length);
  for (let i = 0; i < rawData.length; i += 1) {
    outputArray[i] = rawData.charCodeAt(i);
  }
  return outputArray;
}

export function isIosBrowser() {
  const ua = navigator.userAgent || "";
  return /iPad|iPhone|iPod/i.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

export function isStandalonePwa() {
  return Boolean(
    /** @type {Navigator & { standalone?: boolean }} */ (window.navigator)?.standalone ||
      window.matchMedia?.("(display-mode: standalone)")?.matches,
  );
}

export function detectDeviceLabel() {
  const ua = navigator.userAgent || "";
  if (/Android/i.test(ua)) return isStandalonePwa() ? "Android PWA" : "Android Browser";
  if (isIosBrowser()) return isStandalonePwa() ? "iOS Home Screen PWA" : "iOS Safari";
  if (/Mac/i.test(ua)) return "macOS Browser";
  if (/Win/i.test(ua)) return "Windows Browser";
  if (/Linux/i.test(ua)) return "Linux Browser";
  return "Browser Device";
}

export async function getCurrentBrowserPushSubscription() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return null;
  try {
    const reg = await navigator.serviceWorker.ready;
    return await reg.pushManager.getSubscription();
  } catch {
    return null;
  }
}

export async function subIdForEndpoint(endpoint) {
  const clean = String(endpoint || "").trim();
  if (!clean || !window.crypto?.subtle) return "";
  try {
    const digest = await window.crypto.subtle.digest("SHA-256", new TextEncoder().encode(clean));
    const hex = Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
    return `sub_${hex.slice(0, 28)}`;
  } catch {
    return "";
  }
}

export async function subscribeFreshPushEndpoint(vapidPublicKey, existingSub = null) {
  const reg = await navigator.serviceWorker.ready;
  if (existingSub) {
    try {
      await existingSub.unsubscribe();
    } catch {
      /* ignore stale unsubscribe error */
    }
  }
  const freshSub = await reg.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: urlBase64ToUint8Array(vapidPublicKey),
  });
  const json = freshSub.toJSON();
  await apiJson("/api/push/subscribe", {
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

export async function loadPushConfig() {
  try {
    let cfg = await apiJson("/api/push/settings");
    state.pushConfig = cfg;
    let browserSub = await getCurrentBrowserPushSubscription();
    let localSubId = browserSub?.endpoint ? await subIdForEndpoint(browserSub.endpoint) : "";
    let serverSubIds = new Set((cfg?.devices || []).map((d) => String(d.sub_id || "")));

    // Self-heal rotated or expired browser subscriptions (e.g. after Android PWA install or FCM 410)
    const needsResync = Boolean(
      browserSub &&
        cfg?.configured &&
        cfg?.vapid_public_key &&
        "Notification" in window &&
        Notification.permission === "granted" &&
        localSubId &&
        !serverSubIds.has(localSubId) &&
        !state.pushAutoResyncAttempted,
    );
    if (needsResync) {
      state.pushAutoResyncAttempted = true;
      try {
        browserSub = await subscribeFreshPushEndpoint(cfg.vapid_public_key, browserSub);
        localSubId = browserSub?.endpoint ? await subIdForEndpoint(browserSub.endpoint) : "";
        cfg = await apiJson("/api/push/settings");
        state.pushConfig = cfg;
        serverSubIds = new Set((cfg?.devices || []).map((d) => String(d.sub_id || "")));
        showToast("Push notifications reconnected on this device", { tone: "ok" });
      } catch {
        /* leave unsubscribed state visible so user can re-enable manually */
      }
    }

    const registeredOnServer = Boolean(browserSub && (!localSubId || serverSubIds.has(localSubId)));
    state.pushSubscribedOnThisDevice = registeredOnServer;
    state.pushCurrentEndpoint = registeredOnServer ? browserSub?.endpoint || "" : "";
    if (!registeredOnServer && Number(cfg?.pruned_expired || 0) > 0) {
      showToast("A push subscription expired — open Settings to re-enable Push Reminders.", { tone: "warm" });
    }
    renderPushCard();
  } catch (err) {
    const pill = $("push-status-pill");
    if (pill && !state.pushConfig) {
      pill.className = "pill pill-warn";
      pill.textContent = "Unavailable";
      pill.title = err?.message || "Could not load push settings";
    }
  }
}

export function renderPushCard() {
  const card = $("push-card");
  if (!card) return;
  const cfg = state.pushConfig;
  const pill = $("push-status-pill");
  const iosHint = $("push-ios-hint");
  const uncfgHint = $("push-unconfigured-hint");
  const enableBtn = $("push-enable-btn");
  const testBtn = $("push-test-btn");
  const disableBtn = $("push-disable-btn");
  const summaryEl = $("push-devices-summary");

  const supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const iosNeedsInstall = isIosBrowser() && !isStandalonePwa();
  const permission = "Notification" in window ? Notification.permission : "unsupported";
  const serverConfigured = Boolean(cfg?.configured);

  iosHint.hidden = !iosNeedsInstall;
  uncfgHint.hidden = serverConfigured || !cfg;

  const prefs = cfg?.preferences || {};
  const evChk = $("push-evening-enabled");
  const evTime = $("push-evening-time");
  const amChk = $("push-morning-enabled");
  const amTime = $("push-morning-time");
  const skipChk = $("push-skip-done");
  if (evChk) evChk.checked = prefs.evening_enabled !== false;
  if (evTime && prefs.evening_time) evTime.value = prefs.evening_time;
  if (amChk) amChk.checked = Boolean(prefs.morning_enabled);
  if (amTime && prefs.morning_time) amTime.value = prefs.morning_time;
  if (skipChk) skipChk.checked = prefs.skip_if_done !== false;
  if (evTime && evChk) evTime.disabled = !evChk.checked;
  if (amTime && amChk) amTime.disabled = !amChk.checked;

  const subCount = Number(cfg?.subscriptions_count || 0);
  const tzTxt = cfg?.effective_timezone || detectClientTimezone() || "UTC";
  if (summaryEl) {
    summaryEl.textContent = subCount
      ? `${subCount} subscribed device${subCount === 1 ? "" : "s"} · Timezone: ${tzTxt}`
      : `No devices subscribed yet · Timezone: ${tzTxt}`;
  }

  pill.className = "pill";
  if (!serverConfigured) {
    pill.textContent = "Server Setup Needed";
    pill.classList.add("pill-warn");
    enableBtn.disabled = true;
    enableBtn.hidden = false;
    testBtn.hidden = true;
    disableBtn.hidden = true;
    return;
  }

  if (iosNeedsInstall) {
    pill.textContent = "Add to Home Screen First";
    pill.classList.add("pill-warn");
    enableBtn.disabled = true;
    enableBtn.hidden = false;
    testBtn.hidden = subCount === 0;
    disableBtn.hidden = true;
    return;
  }

  if (!supported) {
    pill.textContent = "Browser Unsupported";
    enableBtn.disabled = true;
    enableBtn.hidden = false;
    testBtn.hidden = subCount === 0;
    disableBtn.hidden = true;
    return;
  }

  if (permission === "denied") {
    pill.textContent = "Blocked in Browser";
    pill.classList.add("pill-danger");
    enableBtn.disabled = true;
    enableBtn.hidden = false;
    testBtn.hidden = subCount === 0;
    disableBtn.hidden = true;
    return;
  }

  if (state.pushSubscribedOnThisDevice) {
    pill.textContent = "Active on This Device";
    pill.classList.add("pill-ok");
    enableBtn.hidden = true;
    testBtn.hidden = false;
    disableBtn.hidden = false;
  } else {
    pill.textContent = subCount > 0 ? "Active on Another Device" : "Off";
    enableBtn.disabled = false;
    enableBtn.hidden = false;
    testBtn.hidden = subCount === 0;
    disableBtn.hidden = true;
  }
}

export async function enablePushOnThisDevice() {
  const btn = $("push-enable-btn");
  if (!state.pushConfig?.configured || !state.pushConfig?.vapid_public_key) {
    showToast("Push notifications are not configured on the server yet.", { tone: "warm" });
    return;
  }
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    showToast("This browser does not support Web Push notifications.", { tone: "warm" });
    return;
  }
  btn.disabled = true;
  setText("push-save-status", "Requesting notification permission...");
  try {
    const perm = await Notification.requestPermission();
    if (perm !== "granted") {
      setText("push-save-status", "Permission not granted.");
      renderPushCard();
      return;
    }
    const reg = await navigator.serviceWorker.ready;
    const existingSub = await reg.pushManager.getSubscription();
    const existingSubId = existingSub?.endpoint ? await subIdForEndpoint(existingSub.endpoint) : "";
    const serverSubIds = new Set((state.pushConfig?.devices || []).map((d) => String(d.sub_id || "")));
    // Always mint a fresh push token when existing browser subscription isn't active on the server
    if (!existingSub || (existingSubId && !serverSubIds.has(existingSubId))) {
      await subscribeFreshPushEndpoint(state.pushConfig.vapid_public_key, existingSub);
    } else {
      const json = existingSub.toJSON();
      await apiJson("/api/push/subscribe", {
        method: "POST",
        body: JSON.stringify({
          endpoint: json.endpoint,
          p256dh: json.keys?.p256dh || "",
          auth: json.keys?.auth || "",
          device_label: detectDeviceLabel(),
        }),
      });
    }
    setText("push-save-status", "Notifications enabled on this device!");
    showToast("Push notifications enabled on this device", { tone: "ok" });
    await loadPushConfig();
  } catch (err) {
    setText("push-save-status", `Enable failed: ${err.message}`);
    showToast(`Could not enable notifications: ${err.message}`, { tone: "danger" });
  } finally {
    btn.disabled = false;
    renderPushCard();
  }
}

export async function disablePushOnThisDevice({ silent = false } = {}) {
  const btn = $("push-disable-btn");
  if (btn) btn.disabled = true;
  try {
    const sub = await getCurrentBrowserPushSubscription();
    const endpoint = sub?.endpoint || state.pushCurrentEndpoint;
    if (sub) {
      try {
        await sub.unsubscribe();
      } catch {
        /* ignore */
      }
    }
    if (endpoint && state.user) {
      try {
        await apiJson(`/api/push/subscribe?endpoint=${encodeURIComponent(endpoint)}`, {
          method: "DELETE",
        });
      } catch {
        /* ignore */
      }
    }
    state.pushSubscribedOnThisDevice = false;
    state.pushCurrentEndpoint = "";
    if (!silent) {
      setText("push-save-status", "Notifications disabled on this device.");
      showToast("Push notifications disabled on this device", { tone: "info" });
      await loadPushConfig();
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}

export async function savePushPreferences(e) {
  e.preventDefault();
  const btn = $("push-save-btn");
  btn.disabled = true;
  setText("push-save-status", "Saving schedule...");
  try {
    const payload = {
      enabled: true,
      evening_enabled: Boolean($("push-evening-enabled")?.checked),
      evening_time: $("push-evening-time")?.value || "20:30",
      morning_enabled: Boolean($("push-morning-enabled")?.checked),
      morning_time: $("push-morning-time")?.value || "08:30",
      skip_if_done: Boolean($("push-skip-done")?.checked),
    };
    const res = await apiJson("/api/push/preferences", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    setText(
      "push-save-status",
      res.synced_count
        ? `Saved & synced to ${res.synced_count} device${res.synced_count === 1 ? "" : "s"}.`
        : "Reminder schedule saved.",
    );
    showToast("Reminder schedule saved", { tone: "ok" });
    await loadPushConfig();
  } catch (err) {
    setText("push-save-status", `Save failed: ${err.message}`);
    showToast(`Could not save schedule: ${err.message}`, { tone: "danger" });
  } finally {
    btn.disabled = false;
  }
}
