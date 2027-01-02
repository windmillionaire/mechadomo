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

const CURRENT_VALUE = "__current__";
const SCENARIO_PREFIX = "scenario:";
const ROLE_PREFIX = "role:";
const ACTION_RESET = "action:reset";
const ACTION_EXIT = "action:exit";

/** @returns {boolean} */
function supportsBaseSelect() {
  return (
    typeof CSS !== "undefined" &&
    typeof CSS.supports === "function" &&
    CSS.supports("appearance", "base-select")
  );
}

/**
 * @param {string} role
 * @returns {string}
 */
function formatRoleLabel(role) {
  return role === "admin" ? "Admin" : "Member";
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
    /** @type {HTMLElement | null} */
    this._labelEl = null;
    /** @type {HTMLSelectElement | null} */
    this._select = null;
    /** @type {HTMLButtonElement | null} */
    this._triggerBtn = null;
    /** @type {HTMLOptionElement | null} */
    this._summaryOpt = null;
    /** @type {string} */
    this._stateSignature = "";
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

  /**
   * @param {boolean} busy
   * @param {string} [statusText]
   */
  _setControlsBusy(busy, statusText = "") {
    this._busy = busy;
    if (this._select) {
      this._select.disabled = busy;
      if (busy) {
        this._select.setAttribute("aria-busy", "true");
      } else {
        this._select.removeAttribute("aria-busy");
      }
    }
    if (busy && statusText && this._summaryOpt) {
      this._summaryOpt.textContent = statusText;
      if (this._select) this._select.value = CURRENT_VALUE;
    }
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
    bar.setAttribute("aria-label", "Sample workspace");

    const label = document.createElement("span");
    label.className = "tb-sample-banner-label";
    label.append(tbIcon("flask", "sm"));
    const labelText = document.createElement("span");
    labelText.textContent = "Sample";
    label.append(labelText);
    this._labelEl = label;

    const sel = document.createElement("select");
    sel.className = "tb-sample-select";
    sel.name = "sample_workspace_control";
    sel.setAttribute("aria-label", "Sample workspace controls");
    disableAutofill(sel);

    if (supportsBaseSelect()) {
      const trigger = document.createElement("button");
      trigger.type = "button";
      trigger.className = "tb-sample-select-trigger";
      const val = document.createElement("selectedcontent");
      val.className = "tb-sample-select-value";
      const caret = tbIcon("chevron-down", "sm");
      caret.classList.add("tb-sample-select-caret");
      trigger.append(val, caret);
      sel.append(trigger);
      this._triggerBtn = trigger;
    }

    sel.addEventListener("change", () => {
      sel.blur();
      void this._handleSelectChange();
    });
    sel.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        requestAnimationFrame(() => sel.blur());
      }
    });
    this._select = sel;

    bar.append(label, sel);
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

    const role = String(this._state.role || "member").toLowerCase() === "admin" ? "admin" : "member";
    const roleLabel = formatRoleLabel(role);
    const scenario = String(this._state.scenario || this._state.default_scenario || "");
    const scenarios = Array.isArray(this._state.scenarios) ? this._state.scenarios : [];
    const activeScenario = scenarios.find((s) => String(s.key || "") === scenario);
    const scenarioLabel = activeScenario
      ? String(activeScenario.label || activeScenario.key || "")
      : scenario;
    const summaryText = scenarioLabel ? `${roleLabel} · ${scenarioLabel}` : roleLabel;

    if (this._labelEl) {
      this._labelEl.title = this._state.sample_email
        ? `Sample workspace (${String(this._state.sample_email)})`
        : "Sample workspace";
    }

    if (this._select) {
      this._select.title = summaryText;
      const baseSelect = supportsBaseSelect();
      const sig = JSON.stringify([
        role,
        scenario,
        baseSelect,
        scenarios.map((s) => [String(s.key || ""), String(s.label || ""), String(s.description || "")]),
      ]);

      if (sig !== this._stateSignature || !this._summaryOpt) {
        this._stateSignature = sig;
        for (const child of Array.from(this._select.children)) {
          if (child !== this._triggerBtn) child.remove();
        }

        const summaryOpt = document.createElement("option");
        summaryOpt.value = CURRENT_VALUE;
        summaryOpt.hidden = true;
        summaryOpt.disabled = true;
        summaryOpt.selected = true;
        summaryOpt.textContent = summaryText;
        this._summaryOpt = summaryOpt;
        this._select.append(summaryOpt);

        if (scenarios.length > 0) {
          const scGroup = document.createElement("optgroup");
          scGroup.label = "Scenario";
          for (const sc of scenarios) {
            const key = String(sc.key || "");
            const txt = String(sc.label || key);
            const isCurrent = key === scenario;
            const opt = document.createElement("option");
            opt.value = `${SCENARIO_PREFIX}${key}`;
            opt.textContent = !baseSelect && isCurrent ? `✓ ${txt}` : txt;
            if (isCurrent) opt.dataset.current = "true";
            if (sc.description) opt.title = String(sc.description);
            scGroup.append(opt);
          }
          this._select.append(scGroup);
        }

        const roleGroup = document.createElement("optgroup");
        roleGroup.label = "Role";
        for (const [val, txt] of [
          ["member", "Member"],
          ["admin", "Admin"],
        ]) {
          const isCurrent = val === role;
          const opt = document.createElement("option");
          opt.value = `${ROLE_PREFIX}${val}`;
          opt.textContent = !baseSelect && isCurrent ? `✓ ${txt}` : txt;
          if (isCurrent) opt.dataset.current = "true";
          roleGroup.append(opt);
        }
        this._select.append(roleGroup);

        const actionsGroup = document.createElement("optgroup");
        actionsGroup.label = "Workspace";
        const resetOpt = document.createElement("option");
        resetOpt.value = ACTION_RESET;
        resetOpt.textContent = "Reset sample data";
        const exitOpt = document.createElement("option");
        exitOpt.value = ACTION_EXIT;
        exitOpt.textContent = "Exit sample workspace";
        actionsGroup.append(resetOpt, exitOpt);
        this._select.append(actionsGroup);
      } else {
        this._summaryOpt.textContent = summaryText;
      }

      this._select.value = CURRENT_VALUE;
    }

    const h = Math.ceil(this.getBoundingClientRect().height || 0);
    if (h > 0) this._syncHeightVar(h);
  }

  async _handleSelectChange() {
    if (!this._select) return;
    const choice = String(this._select.value || "");
    this._select.value = CURRENT_VALUE;
    if (this._busy || !choice || choice === CURRENT_VALUE) return;

    const currentRole =
      String(this._state?.role || "member").toLowerCase() === "admin" ? "admin" : "member";
    const currentScenario = String(this._state?.scenario || this._state?.default_scenario || "");

    if (choice.startsWith(SCENARIO_PREFIX)) {
      const nextScenario = choice.slice(SCENARIO_PREFIX.length);
      if (!nextScenario || nextScenario === currentScenario) return;
      await this._handleSwitch({ scenario: nextScenario }, "Switching scenario…");
      return;
    }

    if (choice.startsWith(ROLE_PREFIX)) {
      const nextRole = choice.slice(ROLE_PREFIX.length);
      if (!nextRole || nextRole === currentRole) return;
      await this._handleSwitch({ role: nextRole }, "Switching role…");
      return;
    }

    if (choice === ACTION_RESET) {
      await this._handleReset();
      return;
    }

    if (choice === ACTION_EXIT) {
      await this._handleExit();
    }
  }

  /**
   * @param {{ role?: string, scenario?: string }} patch
   * @param {string} [statusText]
   */
  async _handleSwitch(patch, statusText = "Switching…") {
    if (this._busy) return;
    this._setControlsBusy(true, statusText);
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
    const scenario = String(this._state?.scenario || this._state?.default_scenario || "");
    const ok = await confirmDialog({
      title: "Reset sample workspace?",
      message: "Replaces your changes in this sample workspace with fresh demo data. Your real account is untouched.",
      confirmLabel: "Reset",
    });
    if (!ok) return;
    this._setControlsBusy(true, "Resetting…");
    try {
      await postSampleJson("/api/sample-workspace/reset", { scenario });
      await clearSampleDataCaches();
      window.location.reload();
    } catch (err) {
      this._setControlsBusy(false);
      this._renderState();
      const msg = err instanceof Error ? err.message : "Could not reset sample workspace.";
      showToast(msg, { tone: "danger" });
    }
  }

  async _handleExit() {
    if (this._busy) return;
    this._setControlsBusy(true, "Exiting…");
    try {
      const res = await postSampleJson("/api/sample-workspace/exit", {});
      await clearSampleDataCaches();
      window.location.assign(safeRedirectTarget(res?.redirect || "/"));
    } catch (err) {
      this._setControlsBusy(false);
      this._renderState();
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
