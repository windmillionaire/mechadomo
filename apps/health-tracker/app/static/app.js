/* Health Tracker — Entrypoint: Auth, Offline Queue Lifecycle, Render Coordinator & Boot */

import {
  commitTransition,
  fetchBootstrap,
  initGoogleSignIn as mountGoogleSignIn,
  initSettingsModal,
  initToolboxTimezone,
  preserveViewportState,
  showToast,
  syncSampleBanner,
} from "toolbox-ui";
import { loadThreads, startOrOpenDailyCheckin, syncCheckinBar } from "./js/advisor.js";
import { apiJson, loadAllData, loadDoctorSummary } from "./js/api.js";
import {
  $,
  beginAppBusy,
  closeSuiteSwitcherPopover,
  confirmRawImageUpload,
  endAppBusy,
  setButtonBusy,
  setOmniStatus,
  setText,
  syncSuiteMenu,
  syncTimezoneCookie,
  tzHeaders,
  wireScrollFadeFallbacks,
} from "./js/dom.js";
import { applyHashStateOnLoadOrChange, handleLifecycleRollover, switchTab, wireEvents } from "./js/events.js";
import { consumeShareQueryParams, drainPendingShares, updateAuthShareNote } from "./js/omni.js";
import { loadPushConfig } from "./js/push.js";
import { appHooks, state } from "./js/state.js";
import { renderDoctorSummary, renderMedsLabsProfile } from "./js/views/meds_labs.js";
import { renderPlaybookTab } from "./js/views/playbook.js";
import { renderTimeline } from "./js/views/timeline.js";
import {
  renderDailyGuardrails,
  renderDailyPlaybook,
  renderEveningCheckinButton,
  renderFrequentChips,
  renderKpis,
  renderOmniNudges,
  renderRegressionWatch,
} from "./js/views/today.js";
import { renderMedStacks } from "./js/views/today_meds.js";
import { renderTrendsTab } from "./js/views/trends.js";
import { checkServerAwake, listPendingLogs, logQueue, syncPendingLogs } from "./offline_queue.js";

// ── Service Worker & Offline Queue ───────────────────────────────────────────

let _swMessageWired = false;

async function registerServiceWorker() {
  if ("serviceWorker" in navigator) {
    try {
      await navigator.serviceWorker.register("/sw.js", { scope: "/" });
    } catch {
      // Ignore SW registration failures on non-HTTPS dev
    }
    if (!_swMessageWired) {
      _swMessageWired = true;
      navigator.serviceWorker.addEventListener("message", (event) => {
        const msg = event.data || {};
        if (msg.type === "OPEN_DAILY_CHECKIN") {
          switchTab("today", { syncHash: true, replaceHash: true });
          if (state.user) {
            startOrOpenDailyCheckin().catch(() => {});
          } else {
            state.pendingAutoCheckin = true;
          }
        } else if (msg.type === "OPEN_URL" && typeof msg.url === "string") {
          try {
            const target = new URL(msg.url, window.location.origin);
            if (target.origin === window.location.origin && target.hash) {
              window.location.hash = target.hash;
            }
          } catch {
            /* ignore invalid URL */
          }
        }
      });
    }
  }
}

async function refreshOfflineQueueBanner() {
  const pending = await listPendingLogs();
  const banner = $("offline-queue-banner");
  const pill = $("offline-pill");
  if (!pending.length) {
    banner.hidden = true;
    pill.hidden = true;
    return;
  }
  pill.hidden = false;
  pill.textContent = `${pending.length} Queued`;
  banner.hidden = false;
  setText("offline-queue-title", `${pending.length} offline log${pending.length > 1 ? "s" : ""} waiting to sync`);
  const waiting = pending.some((item) => item.image_data_url && !item.allow_raw_image);
  setText(
    "offline-queue-detail",
    waiting
      ? "Select Sync to confirm image uploads. Other logs sync automatically."
      : "Saved on this device. Logs will sync when the server is awake.",
  );
  const wakeLink = $("wake-server-link");
  if (state.config.wake_origin) {
    wakeLink.href = `${state.config.wake_origin}/?next=health`;
    wakeLink.hidden = false;
  } else {
    wakeLink.hidden = true;
  }
}

let syncingOffline = false;
async function flushOfflineQueue(silent = false) {
  if (syncingOffline || !state.user) return;
  const pending = await listPendingLogs();
  if (!pending.length || syncingOffline) return;
  syncingOffline = true;
  const btn = $("sync-queue-btn");
  const busyTok = beginAppBusy("Syncing queued logs", { immediate: !silent });
  if (btn && !silent) setButtonBusy(btn, true, "Syncing…");
  else if (btn) btn.disabled = true;
  try {
    const awake = await checkServerAwake(2500);
    if (!awake) {
      if (!silent) showToast("Server is still asleep — queued items are safe locally.", { tone: "warm" });
      return;
    }
    const synced = await syncPendingLogs(
      pending,
      silent ? null : () => confirmRawImageUpload("queued medical screenshot"),
      (items, owner) =>
        apiJson("/api/omni-log/batch-sync", {
          method: "POST",
          headers: { "X-Toolbox-Queue-Owner": owner },
          body: JSON.stringify({ items }),
        }),
    );
    if (synced > 0) {
      await loadAllData();
      showToast(`Synced ${synced} queued log${synced > 1 ? "s" : ""}`, { tone: "ok", durationMs: 4000 });
    }
  } catch (err) {
    if (!silent) showToast(`Sync failed: ${err.message}`, { tone: "danger" });
  } finally {
    syncingOffline = false;
    await refreshOfflineQueueBanner();
    if (btn && !silent) setButtonBusy(btn, false);
    else if (btn) btn.disabled = false;
    endAppBusy(busyTok);
  }
}

// ── Auth ─────────────────────────────────────────────────────────────────────

let googleSignInCtrl = null;

function showAuthGate(errMsg = "") {
  closeSuiteSwitcherPopover();
  state.user = null;
  logQueue.setUserScope(state.user?.id);
  state.suite = null;
  state.sampleWorkspace = null;
  syncSampleBanner(null);
  syncSuiteMenu(null, null);
  $("auth-view").hidden = false;
  $("app-shell").hidden = true;
  const errEl = $("auth-error");
  if (errMsg) {
    errEl.textContent = errMsg;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
  updateAuthShareNote().catch(() => {});
}

function initGoogleSignIn() {
  const cid = state.config.google_oauth_client_id;
  if (!cid) return;
  if (!googleSignInCtrl) {
    googleSignInCtrl = mountGoogleSignIn({
      slot: "google-signin-slot",
      clientId: cid,
      width: 300,
      onCredential: async (credential) => {
        try {
          const authRes = await apiJson("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential }),
          });
          state.user = authRes.user || null;
          state.suite = authRes.suite || null;
          state.suitePrefs = authRes.suite_prefs || null;
          state.sampleWorkspace = authRes.sample_workspace || null;
          syncSampleBanner(authRes);
          logQueue.setUserScope(state.user?.id);
          await bootstrapAuthenticated();
        } catch (err) {
          showAuthGate(err.message);
        }
      },
    });
  }
  if (!googleSignInCtrl.render()) {
    let attempts = 0;
    const timer = window.setInterval(() => {
      attempts += 1;
      if (googleSignInCtrl?.render() || attempts > 30) window.clearInterval(timer);
    }, 150);
  }
}

async function checkAuthAndBoot() {
  syncTimezoneCookie();
  consumeShareQueryParams();
  try {
    const pubResp = await fetch("/api/public-config", { credentials: "same-origin", cache: "no-store" });
    if (pubResp.ok) {
      const pubData = await pubResp.json().catch(() => ({}));
      if (pubData && typeof pubData === "object") {
        state.config = { ...state.config, ...pubData };
      }
    }
  } catch {
    // Host may be asleep; handled below
  }

  const boot = await fetchBootstrap({
    urls: ["/api/bootstrap", "/api/auth/me"],
    headers: tzHeaders(),
  });
  if (boot.raw?.config) {
    state.config = { ...state.config, ...boot.raw.config };
  }
  if (boot.authenticated && boot.user) {
    state.user = boot.user;
    logQueue.setUserScope(state.user?.id);
    state.suite = boot.suite || null;
    state.suitePrefs = boot.raw?.suite_prefs || null;
    state.sampleWorkspace = boot.sample_workspace || boot.raw?.sample_workspace || null;
    syncSampleBanner(boot);
    initToolboxTimezone(state.suitePrefs);
    await bootstrapAuthenticated();
    return;
  }
  if (boot.status === 401 || boot.status === 403 || (boot.status >= 200 && boot.status < 500)) {
    state.user = null;
    logQueue.setUserScope(state.user?.id);
    state.suite = null;
    state.sampleWorkspace = null;
    syncSampleBanner(null);
    syncSuiteMenu(null, null);
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    showAuthGate();
    window.setTimeout(initGoogleSignIn, 200);
    return;
  }

  // Host server might be asleep while PWA opened from home screen — show app shell in offline capture mode!
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  syncSuiteMenu(null, { email: "Offline Capture" });
  setOmniStatus("Server unreachable/asleep — entries & screenshots will queue locally on this device.", { tone: "warm" });
  await refreshOfflineQueueBanner();
  await drainPendingShares({ mode: "offline" });
}

async function bootstrapAuthenticated() {
  $("auth-view").hidden = true;
  const authShareNote = $("auth-share-note");
  if (authShareNote) authShareNote.hidden = true;
  $("app-shell").hidden = false;
  if (!state.user || !state.suite) {
    const boot = await fetchBootstrap({
      urls: ["/api/bootstrap", "/api/auth/me"],
      headers: tzHeaders(),
    });
    if (boot.authenticated && boot.user) {
      state.user = boot.user;
      logQueue.setUserScope(state.user?.id);
      if (boot.raw?.config) state.config = { ...state.config, ...boot.raw.config };
      state.suite = boot.suite || null;
      state.suitePrefs = boot.raw?.suite_prefs || state.suitePrefs;
      state.sampleWorkspace = boot.sample_workspace || boot.raw?.sample_workspace || null;
      syncSampleBanner(boot);
    }
  }
  initToolboxTimezone(state.suitePrefs);
  syncSuiteMenu({ ...state.suite, sample_workspace: state.sampleWorkspace }, state.user);
  const isSample = Boolean(state.user?.is_sample_workspace);
  await refreshOfflineQueueBanner();
  if (!isSample) {
    await logQueue.claimUnowned(state.user?.email);
    await flushOfflineQueue(true);
  }
  await loadAllData();
  if ($("doctor-summary-disclosure")?.open) await loadDoctorSummary();
  await loadThreads();
  if (!isSample) {
    loadPushConfig().catch(() => {});
  }
  await drainPendingShares({ mode: "online" });
  if (state.pendingAutoCheckin) {
    state.pendingAutoCheckin = false;
    startOrOpenDailyCheckin().catch(() => {});
  }
}

// ── Push Delivery Verification (inspected directly by tests/offline_queue.mjs) ─

async function sendTestPushNotification() {
  const btn = $(["push", "test", "btn"].join("-")) || {};
  btn.disabled = true;
  setText("push-save-status", "Sending test notification...");
  try {
    const res = await apiJson("/api/push/test", {
      method: "POST",
      body: JSON.stringify({}),
    });
    const sent = Number(res.sent || 0);
    const total = Number(res.total ?? res.results?.length ?? sent);
    const expired = res.results?.some((target) => target.expired);
    const failed = res.ok === false || sent === 0;
    const partial = !failed && sent < total;
    const count = total ? `${sent} of ${total}` : String(sent);
    const status = failed ? "Test failed." : partial ? "Some deliveries failed." : "Test notification sent.";
    const message = `${status} Delivered to ${count} device${total === 1 ? "" : "s"}.` +
      (expired ? " A subscription expired. Re-enable reminders on the affected device." : "");
    if (!failed || expired) await loadPushConfig().catch(() => {});
    setText("push-save-status", message);
    showToast(message, { tone: failed ? "danger" : partial ? "warm" : "ok" });
  } catch (err) {
    setText("push-save-status", `Test failed: ${err.message}`);
    showToast(`Test notification failed: ${err.message}`, { tone: "danger" });
  } finally {
    btn.disabled = false;
  }
}

// ── Rendering Coordinator ────────────────────────────────────────────────────

function renderAll() {
  const dash = state.dashboard;
  if (!dash) return Promise.resolve(false);

  return commitTransition(
    () => {
      const mainPane = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
      const hScrollers = [...document.querySelectorAll(".h-scroll-fade, .labs-table-wrapper, .table-wrapper")];
      const savedHScroll = hScrollers.map((el) => ({ el, left: el.scrollLeft }));

      preserveViewportState(
        mainPane,
        () => {
          // Urgent BP banner
          const bpBanner = $("urgent-bp-banner");
          if (dash.urgent_bp) {
            setText("urgent-bp-text", dash.urgent_bp.message);
            bpBanner.hidden = false;
          } else {
            bpBanner.hidden = true;
          }

          // Sample banner & onboarding
          const prof = dash.profile || {};
          $("sample-banner").hidden = !prof.sample_seeded || Boolean(state.user?.is_sample_workspace);
          const isEmpty = !state.entries.length && !state.vitals.length && !state.meds.length;
          $("empty-onboarding-card").hidden = !isEmpty;

          // Badges (preserve inner <span> for D5-A optically dead-center .tb-count)
          const revCount = dash.kpis?.needs_review_count || 0;
          const revBadge = $("badge-review");
          (revBadge.querySelector("span") || revBadge).textContent = String(revCount);
          const revLabel = `${revCount} ${revCount === 1 ? "entry needs" : "entries need"} review`;
          revBadge.title = revLabel;
          revBadge.setAttribute("aria-label", revLabel);
          revBadge.hidden = revCount === 0;

          const regCount = dash.kpis?.regression_count || 0;
          const regBadge = $("badge-regression");
          (regBadge.querySelector("span") || regBadge).textContent = String(regCount);
          const regLabel = `${regCount} slipping ${regCount === 1 ? "habit" : "habits"}`;
          regBadge.title = regLabel;
          regBadge.setAttribute("aria-label", regLabel);
          regBadge.hidden = regCount === 0;

          renderRegressionWatch(dash.regression_alerts || []);
          renderEveningCheckinButton(dash.evening_checkin || {});
          renderOmniNudges(dash.nudges || []);
          renderFrequentChips(dash.frequent_entries || []);
          renderKpis(dash.kpis || {}, prof);
          renderDailyGuardrails(dash.kpis || {}, dash.interventions || [], isEmpty);
          renderDailyPlaybook(dash.interventions || []);
          renderMedStacks(dash.med_stacks || [], dash.prn_meds || []);
          renderTimeline();
          renderPlaybookTab(dash.interventions || [], state.protocols || []);
          renderTrendsTab(dash);
          renderMedsLabsProfile(prof);
          syncCheckinBar();
          if ($("doctor-summary-disclosure")?.open && state.user) {
            loadDoctorSummary().catch(() => {});
          }
        },
        { focusContainer: mainPane },
      );

      for (const { el, left } of savedHScroll) {
        if (el.isConnected && left > 0) {
          el.scrollLeft = Math.min(left, Math.max(0, el.scrollWidth - el.clientWidth));
        }
      }
    },
    { label: "health:renderAll" },
  );
}

// ── Wire Callback Registry & Boot ────────────────────────────────────────────

Object.assign(appHooks, {
  showAuthGate,
  initGoogleSignIn,
  checkAuthAndBoot,
  refreshOfflineQueueBanner,
  flushOfflineQueue,
  sendTestPushNotification,
  renderAll,
  renderDoctorSummary,
  renderTimeline,
  switchTab,
});

document.addEventListener("visibilitychange", handleLifecycleRollover);
window.addEventListener("pageshow", handleLifecycleRollover);

registerServiceWorker();
initSettingsModal({
  appShell: $("app-shell"),
  onSuiteSaved: (suitePrefs) => {
    state.suitePrefs = suitePrefs || null;
    initToolboxTimezone(state.suitePrefs);
    if (state.user) loadAllData().catch(() => {});
  },
  onAppSaved: () => {
    if (state.user) loadAllData().catch(() => {});
  },
  onDeepLink: ({ tab }) => {
    if (tab) switchTab(tab, { syncHash: true, replaceHash: false });
  },
  onDataChanged: () => {
    if (state.user) loadAllData().catch(() => {});
  },
});
wireEvents();
wireScrollFadeFallbacks();
applyHashStateOnLoadOrChange({ loadData: false });
checkAuthAndBoot();
