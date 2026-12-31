/* Personal Toolbox Shared UI Chassis — Sample Workspace Banner (<tb-sample-banner>) */

import { disableAutofill } from "./autofill.js";
import { confirmDialog } from "./dialog.js";
import { tbIcon } from "./icons.js";
import { purgeOnSignOut } from "./offline_queue.js";
import { showToast } from "./toast.js";
import { safeHttpUrl } from "./url.js";

/**
 * @typedef {object} SampleScenarioMeta
 * @property {string} key
 * @property {string} label
 * @property {string} [description]
 * @property {string} [default_role]
 */

/**
 * @typedef {object} SampleWorkspaceState
 * @property {boolean} [active]
 * @property {boolean} [can_enter]
 * @property {string} [actor_email]
 * @property {string} [sample_email]
 * @property {string} [role]
 * @property {string} [scenario]
 * @property {string} [default_scenario]
 * @property {SampleScenarioMeta[]} [scenarios]
 */

/** @type {SampleWorkspaceState | null} */
let _currentSampleState = null;

/** @type {string} */
let _currentAppKey = "";

/**
 * @param {string} url
 * @param {Record<string, any> | null} [body]
 * @returns {Promise<Record<string, any>>}
 */
async function postSampleJson(url, body = null) {
  const init = /** @type {RequestInit} */ ({
    method: "POST",
    credentials: "same-origin",
    cache: "no-store",
    headers: {
      Accept: "application/json",
      ...(body !== null ? { "Content-Type": "application/json" } : {}),
    },
    ...(body !== null ? { body: JSON.stringify(body) } : {}),
  });
  const resp = await fetch(url, init);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(
      typeof data?.detail === "string" && data.detail
        ? data.detail
        : `Request failed (${resp.status})`,
    );
  }
  return data && typeof data === "object" ? data : {};
}

/**
 * Clear app-specific Service Worker data caches before reloading into a new workspace/scenario.
 * @returns {Promise<void>}
 */
async function clearSampleDataCaches() {
  const prefix = _currentAppKey ? `${_currentAppKey}-data-` : "";
  await purgeOnSignOut({ dataCachePrefix: prefix }).catch(() => {});
}

/**
 * Enter Sample Workspace directly from an authenticated admin session.
 *
 * @param {{ role?: "member" | "admin", scenario?: string }} [options]
 * @returns {Promise<void>}
 */
export async function enterSampleWorkspace({ role = "member", scenario = "" } = {}) {
  try {
    await postSampleJson("/api/sample-workspace/enter", { role, scenario });
    await clearSampleDataCaches();
    window.location.reload();
  } catch (err) {
    const msg = err instanceof Error ? err.message : "Could not open sample workspace.";
    showToast(msg, { tone: "danger" });
  }
}

/**
 * @param {string} raw
 * @returns {string}
 */
function safeRedirectTarget(raw) {
  const clean = String(raw || "").trim();
  if (!clean || clean.startsWith("/")) return clean || "/";
  const checked = safeHttpUrl(clean, { allowRelative: true });
  return checked || "/";
}

/**
 * @param {string} label
 * @param {string} [className="btn btn-sm"]
 * @returns {HTMLButtonElement}
 */
function makeActionButton(label, className = "btn btn-sm") {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = `${className} btn-loadable`;
  const content = document.createElement("span");
  content.className = "btn-content";
  const text = document.createElement("span");
  text.textContent = label;
  content.append(text);
  const spinner = document.createElement("progress");
  spinner.className = "tb-spinner tb-spinner-sm";
  spinner.setAttribute("aria-label", "Working");
  btn.append(content, spinner);
  return btn;
}

/**
 * @param {HTMLButtonElement | null} btn
 * @param {boolean} loading
 */
function setLoading(btn, loading) {
  if (!btn) return;
  btn.dataset.loading = loading ? "true" : "false";
  btn.disabled = loading;
  if (loading) {
    btn.setAttribute("aria-busy", "true");
  } else {
    btn.removeAttribute("aria-busy");
  }
}

const BaseElement = /** @type {typeof HTMLElement} */ (
  typeof HTMLElement !== "undefined" ? HTMLElement : class {}
);

/** Light-DOM Custom Element: <tb-sample-banner></tb-sample-banner> */
export class TbSampleBannerElement extends BaseElement {
  constructor() {
    super();
    /** @type {SampleWorkspaceState | null} */
    this._state = null;
    /** @type {boolean} */
    this._busy = false;
    /** @type {ResizeObserver | null} */
    this._ro = null;
    /** @type {HTMLSelectElement | null} */
    this._roleSelect = null;
    /** @type {HTMLSelectElement | null} */
    this._scenarioSelect = null;
    /** @type {HTMLButtonElement | null} */
    this._resetBtn = null;
    /** @type {HTMLButtonElement | null} */
    this._exitBtn = null;
    /** @type {HTMLElement | null} */
    this._metaEl = null;
    /** @type {boolean} */
    this._rendered = false;
  }

  connectedCallback() {
    this.classList.add("tb-sample-banner-host", "tb-no-print");
    this._observeHeight();
    if (this._state) {
      this._renderState();
    } else {
      this.hidden = true;
      this._syncHeightVar(0);
    }
  }

  disconnectedCallback() {
    if (this._ro) {
      this._ro.disconnect();
      this._ro = null;
    }
    this._syncHeightVar(0);
  }

  _observeHeight() {
    if (typeof ResizeObserver === "undefined" || this._ro) return;
    this._ro = new ResizeObserver(() => {
      const h = this.hidden ? 0 : Math.ceil(this.getBoundingClientRect().height || 0);
      this._syncHeightVar(h);
    });
    this._ro.observe(this);
  }

  /** @param {number} px */
  _syncHeightVar(px) {
    if (typeof document === "undefined") return;
    document.documentElement.style.setProperty("--tb-sample-banner-h", `${Math.max(0, px)}px`);
  }

  /** @param {boolean} busy */
  _setControlsBusy(busy) {
    this._busy = busy;
    if (this._roleSelect) this._roleSelect.disabled = busy;
    if (this._scenarioSelect) this._scenarioSelect.disabled = busy;
    if (this._resetBtn) this._resetBtn.disabled = busy;
    if (this._exitBtn) this._exitBtn.disabled = busy;
  }

  /**
   * @param {SampleWorkspaceState | null} state
   * @returns {void}
   */
  setSampleState(state) {
    this._state = state && state.active ? state : null;
    this._renderState();
  }

  _ensureShell() {
    if (this._rendered) return;
    this._rendered = true;

    const bar = document.createElement("div");
    bar.className = "tb-sample-banner";
    bar.setAttribute("role", "region");
    bar.setAttribute("aria-label", "Sample workspace controls");

    const lead = document.createElement("div");
    lead.className = "tb-sample-banner-lead";
    const badge = document.createElement("span");
    badge.className = "tb-sample-banner-badge";
    badge.append(tbIcon("flask", "sm"));
    const badgeLabel = document.createElement("span");
    badgeLabel.textContent = "Sample workspace";
    badge.append(badgeLabel);

    const meta = document.createElement("span");
    meta.className = "tb-sample-banner-meta";
    this._metaEl = meta;
    lead.append(badge, meta);

    const controls = document.createElement("div");
    controls.className = "tb-sample-banner-controls";

    const roleWrap = document.createElement("label");
    roleWrap.className = "tb-sample-control";
    const roleLbl = document.createElement("span");
    roleLbl.className = "tb-sample-control-label";
    roleLbl.textContent = "Role";
    const roleSel = document.createElement("select");
    roleSel.className = "tb-sample-select";
    roleSel.setAttribute("aria-label", "Sample workspace role");
    disableAutofill(roleSel);
    for (const [val, txt] of [
      ["member", "Member"],
      ["admin", "Admin"],
    ]) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = txt;
      roleSel.append(opt);
    }
    roleSel.addEventListener("change", () => {
      void this._handleSwitch({ role: roleSel.value });
    });
    this._roleSelect = roleSel;
    roleWrap.append(roleLbl, roleSel);

    const scWrap = document.createElement("label");
    scWrap.className = "tb-sample-control";
    const scLbl = document.createElement("span");
    scLbl.className = "tb-sample-control-label";
    scLbl.textContent = "Scenario";
    const scSel = document.createElement("select");
    scSel.className = "tb-sample-select";
    scSel.setAttribute("aria-label", "Sample workspace scenario");
    disableAutofill(scSel);
    scSel.addEventListener("change", () => {
      void this._handleSwitch({ scenario: scSel.value });
    });
    this._scenarioSelect = scSel;
    scWrap.append(scLbl, scSel);

    const resetBtn = makeActionButton("Reset", "btn btn-sm");
    resetBtn.addEventListener("click", () => {
      void this._handleReset();
    });
    this._resetBtn = resetBtn;

    const exitBtn = makeActionButton("Exit", "btn btn-sm");
    exitBtn.addEventListener("click", () => {
      void this._handleExit();
    });
    this._exitBtn = exitBtn;

    controls.append(roleWrap, scWrap, resetBtn, exitBtn);
    bar.append(lead, controls);
    this.replaceChildren(bar);
  }

  _renderState() {
    if (!this._state || !this._state.active) {
      this.hidden = true;
      this._syncHeightVar(0);
      return;
    }
    this._ensureShell();
    this.hidden = false;

    const role = String(this._state.role || "member").toLowerCase();
    const scenario = String(this._state.scenario || this._state.default_scenario || "");
    const scenarios = Array.isArray(this._state.scenarios) ? this._state.scenarios : [];

    if (this._roleSelect) {
      this._roleSelect.value = role === "admin" ? "admin" : "member";
    }
    if (this._scenarioSelect) {
      const existingKeys = Array.from(this._scenarioSelect.options).map((o) => o.value);
      const nextKeys = scenarios.map((s) => String(s.key || ""));
      if (existingKeys.join("|") !== nextKeys.join("|")) {
        this._scenarioSelect.replaceChildren();
        for (const sc of scenarios) {
          const opt = document.createElement("option");
          opt.value = String(sc.key || "");
          opt.textContent = String(sc.label || sc.key || "");
          if (sc.description) opt.title = String(sc.description);
          this._scenarioSelect.append(opt);
        }
      }
      if (scenario) {
        this._scenarioSelect.value = scenario;
      }
    }
    if (this._metaEl) {
      this._metaEl.textContent = this._state.sample_email ? String(this._state.sample_email) : "";
    }

    const h = Math.ceil(this.getBoundingClientRect().height || 0);
    if (h > 0) this._syncHeightVar(h);
  }

  /** @param {{ role?: string, scenario?: string }} patch */
  async _handleSwitch(patch) {
    if (this._busy) return;
    this._setControlsBusy(true);
    try {
      await postSampleJson("/api/sample-workspace/switch", patch);
      await clearSampleDataCaches();
      window.location.reload();
    } catch (err) {
      this._setControlsBusy(false);
      this._renderState();
      const msg = err instanceof Error ? err.message : "Could not update sample workspace.";
      showToast(msg, { tone: "danger" });
    }
  }

  async _handleReset() {
    if (this._busy) return;
    const scenario = this._scenarioSelect?.value || this._state?.scenario || "";
    const ok = await confirmDialog({
      title: "Reset sample workspace?",
      message: "Replaces your changes in this sample workspace with fresh demo data. Your real account is untouched.",
      confirmLabel: "Reset",
    });
    if (!ok) return;
    this._setControlsBusy(true);
    setLoading(this._resetBtn, true);
    try {
      await postSampleJson("/api/sample-workspace/reset", { scenario });
      await clearSampleDataCaches();
      window.location.reload();
    } catch (err) {
      setLoading(this._resetBtn, false);
      this._setControlsBusy(false);
      const msg = err instanceof Error ? err.message : "Could not reset sample workspace.";
      showToast(msg, { tone: "danger" });
    }
  }

  async _handleExit() {
    if (this._busy) return;
    this._setControlsBusy(true);
    setLoading(this._exitBtn, true);
    try {
      const res = await postSampleJson("/api/sample-workspace/exit", {});
      await clearSampleDataCaches();
      window.location.assign(safeRedirectTarget(res?.redirect || "/"));
    } catch (err) {
      setLoading(this._exitBtn, false);
      this._setControlsBusy(false);
      const msg = err instanceof Error ? err.message : "Could not exit sample workspace.";
      showToast(msg, { tone: "danger" });
    }
  }
}

/** @returns {void} */
export function registerSampleBannerElement() {
  if (typeof customElements !== "undefined" && !customElements.get("tb-sample-banner")) {
    customElements.define("tb-sample-banner", TbSampleBannerElement);
  }
}

/**
 * Resolve or auto-mount the singleton `<tb-sample-banner>` above the app top bar.
 * @returns {TbSampleBannerElement | null}
 */
function ensureBannerElement() {
  if (typeof document === "undefined") return null;
  registerSampleBannerElement();
  let el = /** @type {TbSampleBannerElement | null} */ (
    document.querySelector("tb-sample-banner")
  );
  if (el) return el;

  el = /** @type {TbSampleBannerElement} */ (document.createElement("tb-sample-banner"));
  const shell = document.getElementById("app-shell") || document.querySelector(".app-shell");
  if (shell) {
    shell.prepend(el);
  } else if (document.body) {
    document.body.prepend(el);
  }
  return el;
}

/**
 * Synchronize the shared `<tb-sample-banner>` and cached state from a bootstrap/auth payload.
 *
 * @param {Record<string, any> | null | undefined} payload
 * @returns {SampleWorkspaceState | null}
 */
export function syncSampleBanner(payload) {
  const raw = payload?.raw && typeof payload.raw === "object" ? payload.raw : payload;
  const appKey = String(raw?.app?.key || payload?.app?.key || "").trim().toLowerCase();
  if (appKey) _currentAppKey = appKey;

  const sw =
    raw && typeof raw.sample_workspace === "object" && raw.sample_workspace !== null
      ? /** @type {SampleWorkspaceState} */ (raw.sample_workspace)
      : payload && typeof payload.sample_workspace === "object" && payload.sample_workspace !== null
        ? /** @type {SampleWorkspaceState} */ (payload.sample_workspace)
        : null;

  _currentSampleState = sw;

  if (typeof document !== "undefined") {
    const existing = /** @type {TbSampleBannerElement | null} */ (
      document.querySelector("tb-sample-banner")
    );
    if (sw?.active) {
      const el = existing || ensureBannerElement();
      el?.setSampleState(sw);
    } else if (existing) {
      existing.setSampleState(null);
    }
  }
  return sw;
}

/** @returns {SampleWorkspaceState | null} */
export function getSampleWorkspaceState() {
  return _currentSampleState;
}

registerSampleBannerElement();
