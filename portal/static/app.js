/* Wake Hub App Chooser & Wake-Redirect Controller */

import {
  announce,
  apiFetch,
  createAccentStore,
  createPortalSignIn,
  purgePortalCachesOnSignOut,
  renderVmStatusBadge,
  setCountPill,
  showToast,
  tbIcon,
} from "./portal_common.js";

const APP_ACCENT_VARS = /** @type {const} */ (["--app-accent-light", "--app-accent-dark"]);

const accents = createAccentStore();
const state = {
  publicConfig: { hub_title: "Wake Hub", google_oauth_client_id: "" },
  session: null,
  status: { vm_status: "UNKNOWN", apps: {} },
  pollTimer: null,
  wakingTarget: null,
};

const els = {
  announcer: document.getElementById("live-announcer"),
  signinView: document.getElementById("signin-view"),
  signinTitle: document.getElementById("signin-title"),
  gsiSlot: document.getElementById("gsi-slot"),
  signinError: document.getElementById("signin-error"),
  wakingView: document.getElementById("waking-view"),
  wakingTitle: document.getElementById("waking-title"),
  wakingMessage: document.getElementById("waking-message"),
  wakingProgress: /** @type {HTMLProgressElement | null} */ (document.getElementById("waking-progress")),
  wakingError: document.getElementById("waking-error"),
  wakingDirectLink: /** @type {HTMLAnchorElement | null} */ (document.getElementById("waking-direct-link")),
  wakingBackBtn: /** @type {HTMLButtonElement | null} */ (document.getElementById("waking-back-btn")),
  chooserView: document.getElementById("chooser-view"),
  hubTitle: document.getElementById("hub-title"),
  userEmail: document.getElementById("user-email"),
  feedbackLink: /** @type {HTMLAnchorElement | null} */ (document.getElementById("feedback-link")),
  feedbackCount: document.getElementById("feedback-count"),
  adminLink: /** @type {HTMLAnchorElement | null} */ (document.getElementById("admin-link")),
  signoutBtn: /** @type {HTMLButtonElement | null} */ (document.getElementById("signout-btn")),
  chooserBanner: document.getElementById("chooser-banner"),
  vmBadge: document.getElementById("vm-badge"),
  vmBadgeText: document.getElementById("vm-badge-text"),
  vmHint: document.getElementById("vm-hint"),
  wakeVmBtn: /** @type {HTMLButtonElement | null} */ (document.getElementById("wake-vm-btn")),
  refreshStatusBtn: /** @type {HTMLButtonElement | null} */ (document.getElementById("refresh-status-btn")),
  appList: document.getElementById("app-list"),
  emptyApps: document.getElementById("empty-apps"),
  emptyAdminLink: /** @type {HTMLAnchorElement | null} */ (document.getElementById("empty-admin-link")),
};

function showView(name) {
  els.signinView.hidden = name !== "signin";
  els.wakingView.hidden = name !== "waking";
  els.chooserView.hidden = name !== "chooser";
}

function stopPolling() {
  if (state.pollTimer) {
    clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }
}

function getRequestedNextKey() {
  const params = new URLSearchParams(window.location.search);
  return (params.get("next") || "").trim().toLowerCase();
}

function getRequestedSampleParams() {
  const params = new URLSearchParams(window.location.search);
  const raw = (params.get("sample") || "").trim().toLowerCase();
  const enabled = raw === "1" || raw === "true" || raw === "yes";
  const rawRole = (params.get("role") || "member").trim().toLowerCase();
  const role = rawRole === "admin" ? "admin" : "member";
  const scenario = (params.get("scenario") || "").trim().toLowerCase();
  return { enabled, role, scenario };
}

function supportsSampleWorkspace(appKey) {
  if (!state.session?.is_super_admin) return false;
  const meta =
    state.session?.catalog_apps?.[appKey] || state.publicConfig?.catalog_apps?.[appKey] || null;
  return Boolean(meta?.sample_workspace);
}

async function requestSampleLaunchUrl(appKey, { role = "member", scenario = "" } = {}) {
  const resp = await apiFetch("/api/sample-launch", {
    method: "POST",
    body: JSON.stringify({ app_key: appKey, role, scenario }),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok || !data?.launch_url) {
    throw new Error(data?.detail || "Could not prepare sample workspace link.");
  }
  return String(data.launch_url);
}

const signIn = createPortalSignIn({
  signinView: els.signinView,
  gsiSlot: els.gsiSlot,
  signinError: els.signinError,
  getClientId: () => state.publicConfig.google_oauth_client_id,
  onSignedIn: async (session) => {
    state.session = session;
    accents.merge(session);
    await routeAuthenticatedUser();
  },
});

async function fetchStatus() {
  const resp = await apiFetch("/api/status", { cache: "no-store" });
  if (resp.status === 401) {
    stopPolling();
    state.session = null;
    showView("signin");
    signIn.render();
    return null;
  }
  if (!resp.ok) {
    throw new Error("Unable to check VM status.");
  }
  state.status = await resp.json();
  return state.status;
}

async function requestWake() {
  const resp = await apiFetch("/api/wake", { method: "POST" });
  if (!resp.ok) {
    const data = await resp.json().catch(() => ({}));
    throw new Error(data.detail || "Failed to wake VM.");
  }
  return resp.json();
}

function updateFeedbackBadge() {
  const isSuper = Boolean(state.session?.is_super_admin);
  els.feedbackLink.hidden = !isSuper;
  if (!isSuper) {
    els.feedbackCount.hidden = true;
    return;
  }
  const newCount = Number(state.session?.feedback_counts?.new || 0);
  if (newCount > 0) {
    setCountPill(els.feedbackCount, newCount);
    els.feedbackCount.hidden = false;
    els.feedbackLink.setAttribute("aria-label", `Feedback (${newCount} new)`);
  } else {
    els.feedbackCount.hidden = true;
    els.feedbackLink.removeAttribute("aria-label");
  }
}

function renderAppList() {
  const apps = state.session?.apps || [];
  els.appList.textContent = "";
  els.appList.hidden = apps.length === 0;
  els.emptyApps.hidden = apps.length > 0;
  els.emptyAdminLink.hidden = !state.session?.is_super_admin;

  const vmStatus = state.status.vm_status;
  for (const app of apps) {
    const li = document.createElement("li");
    li.className = "app-row";
    li.dataset.appKey = app.key;
    accents.apply(li, app.key, APP_ACCENT_VARS);

    const main = document.createElement("div");
    main.className = "app-row-main";

    const headline = document.createElement("div");
    headline.className = "app-row-headline";

    const titleWrap = document.createElement("span");
    titleWrap.className = "app-row-title";
    const swatch = document.createElement("span");
    swatch.className = "app-accent-dot";
    swatch.setAttribute("aria-hidden", "true");
    titleWrap.append(swatch);
    const nameEl = document.createElement("span");
    nameEl.className = "app-row-name";
    nameEl.textContent = app.name;
    titleWrap.append(nameEl);

    const hostSpan = document.createElement("span");
    hostSpan.className = "app-row-host";
    hostSpan.textContent = app.url.replace(/^https?:\/\//, "");

    headline.append(titleWrap, hostSpan);
    main.append(headline);

    if (app.description) {
      const desc = document.createElement("p");
      desc.className = "app-row-desc";
      desc.textContent = app.description;
      main.append(desc);
    }

    const actions = document.createElement("div");
    actions.className = "app-row-actions";

    const health = state.status.apps?.[app.key]?.healthy === true;
    const badge = document.createElement("span");
    badge.className = "badge";
    const dot = document.createElement("span");
    dot.className = "dot";
    dot.setAttribute("aria-hidden", "true");
    const label = document.createElement("span");
    if (health) {
      badge.classList.add("badge-ok");
      label.textContent = "Online";
    } else if (vmStatus === "RUNNING" || vmStatus === "STAGING" || vmStatus === "PROVISIONING") {
      badge.classList.add("badge-warm");
      label.textContent = "Starting";
    } else {
      label.textContent = "Asleep";
    }
    badge.append(dot, label);

    const actionBtn = document.createElement("button");
    actionBtn.type = "button";
    actionBtn.className = health ? "btn btn-primary btn-sm" : "btn btn-sm";
    actionBtn.textContent = health ? "Open" : "Wake & Open";
    actionBtn.setAttribute("aria-label", `${actionBtn.textContent} ${app.name}`);
    actionBtn.addEventListener("click", () => {
      if (state.status.apps?.[app.key]?.healthy) {
        window.location.assign(app.url);
      } else {
        startWakeAndRedirect(app, { allowBackToChooser: true });
      }
    });

    const buttons = document.createElement("div");
    buttons.className = "app-row-buttons";

    actions.append(badge);
    if (supportsSampleWorkspace(app.key)) {
      const sampleBtn = document.createElement("button");
      sampleBtn.type = "button";
      sampleBtn.className = "btn btn-sm";
      sampleBtn.setAttribute("aria-label", `Open ${app.name} sample workspace`);
      sampleBtn.append(tbIcon("flask", "sm"));
      const sampleText = document.createElement("span");
      sampleText.textContent = "Sample";
      sampleBtn.append(sampleText);
      sampleBtn.addEventListener("click", async () => {
        if (state.status.apps?.[app.key]?.healthy) {
          sampleBtn.disabled = true;
          try {
            const launchUrl = await requestSampleLaunchUrl(app.key, { role: "member" });
            window.location.assign(launchUrl);
          } catch (err) {
            sampleBtn.disabled = false;
            showToast(err instanceof Error ? err.message : "Could not launch sample workspace.", {
              tone: "danger",
            });
          }
        } else {
          startWakeAndRedirect(app, {
            allowBackToChooser: true,
            sampleLaunch: { role: "member", scenario: "" },
          });
        }
      });
      buttons.append(sampleBtn);
    }
    buttons.append(actionBtn);
    actions.append(buttons);
    li.append(main, actions);
    els.appList.append(li);
  }
}

async function refreshChooserStatus({ scheduleNext = false } = {}) {
  try {
    const status = await fetchStatus();
    if (!status) return;
    renderVmStatusBadge({
      vmBadge: els.vmBadge,
      vmBadgeText: els.vmBadgeText,
      wakeVmBtn: els.wakeVmBtn,
      vmStatus: status.vm_status,
      vmHint: els.vmHint,
    });
    renderAppList();
    const transitional =
      status.vm_status === "STAGING" ||
      status.vm_status === "PROVISIONING" ||
      status.vm_status === "STOPPING" ||
      (status.vm_status === "RUNNING" &&
        (state.session?.apps || []).some((a) => !status.apps?.[a.key]?.healthy));
    if (scheduleNext && transitional) {
      stopPolling();
      state.pollTimer = setTimeout(() => refreshChooserStatus({ scheduleNext: true }), 3000);
    }
  } catch (err) {
    els.chooserBanner.className = "banner";
    els.chooserBanner.dataset.tone = "danger";
    els.chooserBanner.textContent = err.message;
    els.chooserBanner.hidden = false;
  }
}

async function startWakeAndRedirect(app, { allowBackToChooser, sampleLaunch = null }) {
  stopPolling();
  state.wakingTarget = app;
  showView("waking");
  const titleSuffix = sampleLaunch ? " (Sample)" : "";
  document.title = `Opening ${app.name}${titleSuffix} | ${state.publicConfig.hub_title}`;
  els.wakingTitle.textContent = `Opening ${app.name}${titleSuffix}`;
  els.wakingMessage.textContent = "Checking server status…";
  els.wakingError.hidden = true;
  els.wakingProgress.hidden = false;
  els.wakingDirectLink.href = app.url;
  els.wakingDirectLink.textContent = `Open ${app.name}`;
  els.wakingDirectLink.hidden = true;
  els.wakingBackBtn.hidden = !allowBackToChooser;

  let wakeRequested = false;
  for (let attempt = 0; attempt < 45; attempt++) {
    if (state.wakingTarget?.key !== app.key) return;
    try {
      const status = await fetchStatus();
      if (!status) return;
      if (status.apps?.[app.key]?.healthy) {
        if (sampleLaunch) {
          els.wakingMessage.textContent = "Preparing sample workspace…";
          const launchUrl = await requestSampleLaunchUrl(app.key, sampleLaunch);
          announce(`${app.name} sample workspace is ready. Redirecting.`, els.announcer);
          window.location.replace(launchUrl);
          return;
        }
        els.wakingMessage.textContent = "Ready. Redirecting…";
        announce(`${app.name} is ready. Redirecting.`, els.announcer);
        window.location.replace(app.url);
        return;
      }
      if (status.vm_status === "RUNNING") {
        els.wakingMessage.textContent = `VM is running — waiting for ${app.name}…`;
      } else if (status.vm_status === "STAGING" || status.vm_status === "PROVISIONING") {
        els.wakingMessage.textContent = `Starting VM (${status.vm_status})… (~25 seconds)`;
      } else if (status.vm_status === "STOPPING") {
        els.wakingMessage.textContent = "VM is finishing shutdown — retrying shortly…";
      } else if (!wakeRequested) {
        wakeRequested = true;
        els.wakingMessage.textContent = "Waking server… (~25 seconds)";
        await requestWake();
      } else {
        els.wakingMessage.textContent = `Waiting for VM (${status.vm_status})…`;
      }
    } catch (err) {
      els.wakingError.textContent = err.message;
      els.wakingError.hidden = false;
      els.wakingProgress.hidden = true;
      els.wakingDirectLink.hidden = false;
      return;
    }
    await new Promise((resolve) => {
      state.pollTimer = setTimeout(resolve, 2500);
    });
  }

  els.wakingProgress.hidden = true;
  els.wakingMessage.textContent = `${app.name} is still starting up — try opening it directly in a moment.`;
  els.wakingDirectLink.hidden = false;
}

async function showChooser() {
  stopPolling();
  state.wakingTarget = null;
  document.title = state.publicConfig.hub_title;
  els.hubTitle.textContent = state.publicConfig.hub_title;
  els.userEmail.textContent = state.session.user.email;
  els.adminLink.hidden = !state.session.is_super_admin;
  updateFeedbackBadge();
  els.chooserBanner.hidden = true;
  showView("chooser");
  renderAppList();
  await refreshChooserStatus({ scheduleNext: true });
}

async function routeAuthenticatedUser() {
  const { apps, is_super_admin: isSuperAdmin } = state.session;
  const nextKey = getRequestedNextKey();
  const sampleParams = getRequestedSampleParams();
  const canShowChooser = isSuperAdmin || apps.length !== 1;

  if (nextKey) {
    if (sampleParams.enabled && isSuperAdmin) {
      const allApps = Array.isArray(state.session.all_apps) ? state.session.all_apps : apps;
      const requestedSample = allApps.find((a) => a.key === nextKey);
      if (requestedSample) {
        await startWakeAndRedirect(requestedSample, {
          allowBackToChooser: true,
          sampleLaunch: { role: sampleParams.role, scenario: sampleParams.scenario },
        });
        return;
      }
    }
    const requested = apps.find((a) => a.key === nextKey);
    if (requested) {
      await startWakeAndRedirect(requested, { allowBackToChooser: canShowChooser });
      return;
    }
  }

  if (apps.length === 1 && !isSuperAdmin) {
    await startWakeAndRedirect(apps[0], { allowBackToChooser: false });
    return;
  }

  await showChooser();
}

els.wakingBackBtn.addEventListener("click", () => {
  const cleanUrl = new URL(window.location.href);
  cleanUrl.searchParams.delete("next");
  cleanUrl.searchParams.delete("sample");
  cleanUrl.searchParams.delete("role");
  cleanUrl.searchParams.delete("scenario");
  window.history.replaceState({}, "", cleanUrl.pathname);
  showChooser();
});

els.refreshStatusBtn.addEventListener("click", async () => {
  els.chooserBanner.hidden = true;
  await refreshChooserStatus({ scheduleNext: true });
});

els.wakeVmBtn.addEventListener("click", async () => {
  els.wakeVmBtn.disabled = true;
  els.chooserBanner.hidden = true;
  try {
    await requestWake();
    showToast("Starting VM…", { tone: "accent" });
    await refreshChooserStatus({ scheduleNext: true });
  } catch (err) {
    els.chooserBanner.className = "banner";
    els.chooserBanner.dataset.tone = "danger";
    els.chooserBanner.textContent = err.message;
    els.chooserBanner.hidden = false;
  } finally {
    els.wakeVmBtn.disabled = false;
  }
});

els.signoutBtn.addEventListener("click", async () => {
  stopPolling();
  await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
  await purgePortalCachesOnSignOut().catch(() => {});
  state.session = null;
  showView("signin");
  signIn.render();
});

async function init() {
  try {
    const cfgResp = await fetch("/api/public-config", { cache: "no-store" });
    if (cfgResp.ok) {
      state.publicConfig = await cfgResp.json();
      accents.merge(state.publicConfig);
      document.title = state.publicConfig.hub_title;
      els.signinTitle.textContent = state.publicConfig.hub_title;
      els.hubTitle.textContent = state.publicConfig.hub_title;
    }
  } catch {
    // Keep default title
  }

  try {
    const meResp = await apiFetch("/api/me", { cache: "no-store" });
    if (meResp.ok) {
      state.session = await meResp.json();
      accents.merge(state.session);
      await routeAuthenticatedUser();
      return;
    }
  } catch {
    // Fall through to sign-in
  }

  showView("signin");
  signIn.render();
}

init();
