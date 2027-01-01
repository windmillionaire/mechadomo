/* Shared Wake Portal client helpers (deduplicated across app.js, admin.js, feedback.js). */

import {
  ariaNotify,
  attachBackdropDismiss,
  closeDialog,
  copyText as tbCopyText,
  disableAutofill,
  initGoogleSignIn,
  openDialog,
  purgeOnSignOut,
  scrollIntoViewSafe,
  showToast,
  tbIcon,
} from "toolbox-ui";

export {
  ariaNotify,
  attachBackdropDismiss,
  closeDialog,
  disableAutofill,
  openDialog,
  scrollIntoViewSafe,
  showToast,
  tbIcon,
};

const HEX_COLOR_RE = /^#[0-9a-f]{3,8}$/i;

let _swRegistered = false;

export function registerPortalServiceWorker() {
  if (_swRegistered) return;
  _swRegistered = true;
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
  }
}

export async function purgePortalCachesOnSignOut() {
  await purgeOnSignOut({ dataCachePrefix: "wake-hub-share-" });
}

registerPortalServiceWorker();

export function createAccentStore() {
  const accents = {};

  function merge(payload) {
    const map = payload?.accents || payload?.catalog_apps;
    if (!map || typeof map !== "object") return;
    for (const [key, meta] of Object.entries(map)) {
      if (meta && typeof meta === "object") {
        accents[key] = meta;
      }
    }
  }

  /**
   * @param {HTMLElement} el
   * @param {string} appKey
   * @param {readonly [string, string]} [vars]
   */
  function apply(el, appKey, [lightVar, darkVar] = ["--app-accent-light", "--app-accent-dark"]) {
    const meta = accents[appKey];
    const light =
      typeof meta?.accent_light === "string" && HEX_COLOR_RE.test(meta.accent_light)
        ? meta.accent_light
        : "";
    const dark =
      typeof meta?.accent_dark === "string" && HEX_COLOR_RE.test(meta.accent_dark)
        ? meta.accent_dark
        : "";
    if (light) el.style.setProperty(lightVar, light);
    else el.style.removeProperty(lightVar);
    if (dark) el.style.setProperty(darkVar, dark);
    else el.style.removeProperty(darkVar);
  }

  return { map: accents, merge, apply };
}

export async function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("X-Requested-With", "WakeHub");
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  return fetch(url, { credentials: "same-origin", ...options, headers });
}

export function announce(msg, announcerEl = null) {
  const clean = String(msg || "").trim();
  if (!clean) return;
  ariaNotify(clean);
  if (announcerEl) {
    announcerEl.textContent = "";
    window.setTimeout(() => {
      announcerEl.textContent = clean;
    }, 50);
  }
}

export function setCountPill(el, count) {
  if (!el) return;
  const text = String(count);
  let inner = el.querySelector(":scope > span");
  if (!inner) {
    inner = document.createElement("span");
    el.replaceChildren(inner);
  }
  inner.textContent = text;
}

export function createBannerController({ bannerEl = null, errorEl = null, announcerEl = null } = {}) {
  function showBanner(msg, kind = "ok", { toast = true } = {}) {
    if (errorEl) errorEl.hidden = true;
    if (bannerEl) {
      bannerEl.className = "banner";
      bannerEl.dataset.tone = kind === "warn" ? "warm" : kind;
      bannerEl.textContent = msg;
      bannerEl.hidden = false;
    }
    if (toast) {
      const tone = kind === "error" || kind === "danger" ? "danger" : kind === "warn" || kind === "warm" ? "warm" : "ok";
      showToast(msg, { tone });
    } else {
      announce(msg, announcerEl);
    }
  }

  function showError(msg) {
    if (bannerEl) bannerEl.hidden = true;
    if (errorEl) {
      errorEl.className = "banner";
      errorEl.dataset.tone = "danger";
      errorEl.textContent = msg;
      errorEl.hidden = false;
    }
    announce(msg, announcerEl);
  }

  function clear() {
    if (bannerEl) bannerEl.hidden = true;
    if (errorEl) errorEl.hidden = true;
  }

  return { showBanner, showError, clear };
}

export function createPortalSignIn({
  signinView,
  gsiSlot,
  signinError,
  getClientId,
  onSignedIn,
}) {
  let gsiCtrl = null;
  let retryTimer = null;

  function stopRetry() {
    if (retryTimer !== null) {
      window.clearTimeout(retryTimer);
      retryTimer = null;
    }
  }

  async function handleCredential(credential) {
    if (signinError) signinError.hidden = true;
    try {
      const resp = await apiFetch("/api/auth/google", {
        method: "POST",
        body: JSON.stringify({ credential }),
      });
      if (!resp.ok) {
        const data = await resp.json().catch(() => ({}));
        if (signinError) {
          signinError.textContent = data.detail || "Sign-in failed.";
          signinError.hidden = false;
        }
        return;
      }
      const session = await resp.json();
      await onSignedIn(session);
    } catch {
      if (signinError) {
        signinError.textContent = "Network error while signing in.";
        signinError.hidden = false;
      }
    }
  }

  function render() {
    stopRetry();
    const clientId = String(getClientId?.() || "").trim();
    if (!clientId) {
      if (signinError) {
        signinError.textContent = "Google Sign-In is not configured on this server.";
        signinError.hidden = false;
      }
      return;
    }
    if (!gsiCtrl) {
      gsiCtrl = initGoogleSignIn({
        slot: gsiSlot,
        clientId,
        width: 280,
        onCredential: handleCredential,
      });
    }
    const rendered = gsiCtrl.render();
    if (!rendered && signinView && !signinView.hidden) {
      retryTimer = window.setTimeout(render, 150);
    }
  }

  return { render, stopRetry };
}

export function renderVmStatusBadge({
  vmBadge,
  vmBadgeText,
  wakeVmBtn,
  vmStatus,
  vmHint = null,
}) {
  const status = vmStatus || "UNKNOWN";
  vmBadge.className = "badge";
  if (status === "RUNNING") {
    vmBadge.classList.add("badge-ok");
    vmBadgeText.textContent = "VM Running";
    if (vmHint) vmHint.textContent = "";
    wakeVmBtn.hidden = true;
  } else if (status === "STAGING" || status === "PROVISIONING") {
    vmBadge.classList.add("badge-warm");
    vmBadgeText.textContent = `VM Starting (${status})`;
    if (vmHint) vmHint.textContent = "Waiting for apps to come online…";
    wakeVmBtn.hidden = true;
  } else if (status === "STOPPING") {
    vmBadge.classList.add("badge-warm");
    vmBadgeText.textContent = "VM Stopping";
    if (vmHint) vmHint.textContent = "Wait a moment before waking.";
    wakeVmBtn.hidden = true;
  } else if (status === "UNCONFIGURED") {
    vmBadge.classList.add("badge-warm");
    vmBadgeText.textContent = "VM Unconfigured";
    if (vmHint) vmHint.textContent = "";
    wakeVmBtn.hidden = true;
  } else {
    vmBadgeText.textContent = "VM Asleep";
    if (vmHint) vmHint.textContent = "";
    wakeVmBtn.hidden = false;
  }
}

export function wireToggleAllControl({
  button,
  container,
  rowSelector = "details.disclosure-row",
  onRowToggled = null,
}) {
  if (!button || !container) {
    return { sync() {} };
  }

  function sync() {
    const items = [...container.querySelectorAll(rowSelector)];
    button.hidden = items.length === 0;
    if (items.length === 0) return;
    const allOpen = items.every((d) => d.open);
    button.setAttribute("aria-expanded", String(allOpen));
  }

  function runToggle() {
    const items = [...container.querySelectorAll(rowSelector)];
    if (items.length === 0) return;
    const expand = button.getAttribute("aria-expanded") !== "true";
    // Skip animating dozens of simultaneous block-size disclosures on bulk toggle
    container.setAttribute("data-no-animate", "");
    for (const details of items) {
      details.open = expand;
      if (typeof onRowToggled === "function") onRowToggled(details, expand);
    }
    sync();
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        container.removeAttribute("data-no-animate");
      });
    });
  }

  if ("CommandEvent" in window) {
    document.addEventListener(
      "command",
      (event) => {
        const cmdEvent = /** @type {Event & { command?: string }} */ (event);
        if (cmdEvent.command === "--toggle-all" && cmdEvent.target === container) {
          runToggle();
        }
      },
      { capture: true },
    );
  } else {
    button.addEventListener("click", runToggle);
  }

  return { sync };
}

export function wirePortalDialogs(root = document) {
  for (const dialog of root.querySelectorAll('dialog[closedby="any"]')) {
    if (dialog instanceof HTMLDialogElement) {
      attachBackdropDismiss(dialog);
    }
  }
}

const copyTimers = new WeakMap();
let lastCopyMessage = "";

export async function copyPromptText(button, text) {
  if (!text) return;
  const tip = button?.nextElementSibling;
  const report = (ok) => {
    if (!button) return;
    window.clearTimeout(copyTimers.get(button));
    button.removeAttribute("data-copied");
    button.removeAttribute("data-failed");
    let message = ok ? "Copied" : "Copy failed";
    if (message === lastCopyMessage) message += "\u00A0";
    lastCopyMessage = message;
    if (tip) tip.textContent = "";
    requestAnimationFrame(() => {
      button.setAttribute(ok ? "data-copied" : "data-failed", "");
      if (tip) tip.textContent = message;
    });
    copyTimers.set(
      button,
      window.setTimeout(() => {
        button.removeAttribute("data-copied");
        button.removeAttribute("data-failed");
        if (tip) tip.textContent = "";
      }, 2000),
    );
  };

  try {
    await tbCopyText(text);
    report(true);
    showToast("Copied prompt to clipboard.", { tone: "ok", durationMs: 2600 });
  } catch {
    report(false);
    showToast("Could not copy to clipboard.", { tone: "danger" });
  }
}
