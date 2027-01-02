/* Personal Toolbox Shared UI Chassis — Unified Light-DOM Settings Modal (<tb-settings-modal>) */

import { disableAutofill } from "./autofill.js";
import { closeDialog, confirmDialog, openDialog } from "./dialog.js";
import { tbIcon } from "./icons.js";
import { copyText } from "./markdown.js";
import { createQueryEpoch, scrollIntoViewSafe, swapPanel } from "./motion.js";
import { renderPushSettingsSection } from "./push.js";
import { renderShareSettingsSection } from "./share.js";
import { showToast } from "./toast.js";
import { detectBrowserTimezone, getTimezoneHeaders, initToolboxTimezone, isValidIanaTimezone } from "./tz.js";
import { safeHttpUrl } from "./url.js";

/**
 * @typedef {"app" | "suite" | "data" | "admin"} SettingsTabId
 */

/**
 * @typedef {(url: string, opts?: RequestInit) => Promise<any>} SettingsApiFetchFn
 */

/**
 * @typedef {object} SettingsModalOptions
 * @property {((suitePrefs: Record<string, any>, resp: Record<string, any>) => void) | null} [onSuiteSaved]
 * @property {((resp: Record<string, any>) => void) | null} [onAppSaved]
 * @property {((detail: { tab: string, hash: string, action: string, url: string, link: Record<string, any> }) => void) | null} [onDeepLink]
 * @property {((detail: { action: string, data?: any }) => void) | null} [onDataChanged]
 * @property {((bridge: Record<string, any>, result: any) => void) | null} [onBridgeRefreshed]
 * @property {SettingsApiFetchFn | null} [apiFetch]
 * @property {HTMLElement | null} [appShell]
 */

/**
 * @typedef {object} SettingsModalController
 * @property {TbSettingsModalElement} element
 * @property {HTMLDialogElement | null} dialog
 * @property {(opts?: { tab?: SettingsTabId | string }) => void} open
 * @property {() => void} close
 * @property {(tab: SettingsTabId | string) => void} setTab
 * @property {() => Promise<void>} refresh
 * @property {() => void} destroy
 */

const TAB_ORDER = /** @type {const} */ (["app", "suite", "data", "admin"]);

const COMMON_CURRENCIES = [
  "USD",
  "EUR",
  "GBP",
  "CAD",
  "AUD",
  "JPY",
  "CHF",
  "INR",
  "MXN",
  "SGD",
];

const FALLBACK_TIMEZONES = [
  "UTC",
  "America/New_York",
  "America/Chicago",
  "America/Denver",
  "America/Los_Angeles",
  "America/Anchorage",
  "Pacific/Honolulu",
  "America/Toronto",
  "America/Vancouver",
  "Europe/London",
  "Europe/Paris",
  "Europe/Berlin",
  "Asia/Tokyo",
  "Asia/Singapore",
  "Asia/Kolkata",
  "Australia/Sydney",
];

const FILING_STATUS_OPTIONS = [
  { value: "", label: "Not set" },
  { value: "single", label: "Single" },
  { value: "mfj", label: "Married Filing Jointly" },
  { value: "hoh", label: "Head of Household" },
  { value: "mfs", label: "Married Filing Separately" },
];

const AI_TIER_OPTIONS = [
  { value: "auto", label: "Auto" },
  { value: "fast", label: "Fast" },
  { value: "balanced", label: "Balanced" },
  { value: "deep", label: "Deep" },
];

/** @returns {string[]} */
function getAvailableTimezones() {
  try {
    const intlObj = /** @type {typeof Intl & { supportedValuesOf?: (key: string) => string[] }} */ (
      Intl
    );
    if (typeof intlObj.supportedValuesOf === "function") {
      const list = intlObj.supportedValuesOf("timeZone");
      if (Array.isArray(list) && list.length > 0) return list;
    }
  } catch {
    // Fallback below
  }
  return FALLBACK_TIMEZONES;
}

/**
 * @param {EventTarget | null} target
 * @returns {boolean}
 */
function isEditableTarget(target) {
  if (!target) return false;
  const el = /** @type {HTMLElement} */ (target);
  const tag = String(el.tagName || "").toUpperCase();
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  return Boolean(el.isContentEditable);
}

/**
 * @param {SettingsApiFetchFn | null | undefined} apiFetch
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
 * @param {number | null | undefined} value
 * @returns {string}
 */
function formatInt(value) {
  const num = Number(value || 0);
  if (!Number.isFinite(num)) return "0";
  try {
    return new Intl.NumberFormat("en-US").format(Math.round(num));
  } catch {
    return String(Math.round(num));
  }
}

/**
 * @param {number | null | undefined} value
 * @returns {string}
 */
function formatUsd(value) {
  const num = Number(value || 0);
  if (!Number.isFinite(num)) return "$0.00";
  return `$${num.toFixed(num > 0 && num < 0.01 ? 4 : 2)}`;
}

/**
 * Validate a same-origin API/export path and return a clean relative path+query+hash,
 * rejecting unsafe schemes, protocol-relative URLs, and cross-origin targets.
 *
 * @param {unknown} rawUrl
 * @returns {string}
 */
function safeSameOriginPath(rawUrl) {
  const resolved = safeHttpUrl(rawUrl, { allowRelative: true });
  if (!resolved) return "";
  try {
    const origin =
      typeof window !== "undefined" && window.location?.origin
        ? window.location.origin
        : "http://localhost";
    const parsed = new URL(resolved, origin);
    if (parsed.origin !== origin) return "";
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return "";
  }
}

/**
 * @param {string} rawUrl
 * @param {string} month
 * @returns {string}
 */
function buildCsvDownloadUrl(rawUrl, month) {
  const base = safeSameOriginPath(rawUrl || "/api/usage?format=csv");
  if (!base) return "";
  try {
    const parsed = new URL(
      base,
      typeof window !== "undefined" && window.location?.origin
        ? window.location.origin
        : "http://localhost",
    );
    if (!parsed.searchParams.has("format")) parsed.searchParams.set("format", "csv");
    if (month) parsed.searchParams.set("month", month);
    return `${parsed.pathname}${parsed.search}`;
  } catch {
    return base;
  }
}

/**
 * Create a zero-width-jump loadable button with `<progress class="tb-spinner">`.
 * @param {{ label: string, className: string, icon?: string, type?: "button" | "submit" }} opts
 * @returns {HTMLButtonElement}
 */
function makeLoadableButton({ label, className, icon = "", type = "button" }) {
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
  spinner.setAttribute("aria-label", "Saving");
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
 * @param {HTMLButtonElement | null} btn
 * @param {string} label
 * @returns {void}
 */
function setLoadableLabel(btn, label) {
  if (!btn) return;
  const span = btn.querySelector(".btn-content > span:last-child");
  if (span) span.textContent = label;
}

/**
 * Build a compositor-only usage/quota progress bar (`.tb-quota-bar`).
 * @param {{ total_tokens?: number, cost_usd?: number, token_limit?: number, usd_limit?: number }} usageObj
 * @param {string} label
 * @returns {HTMLElement}
 */
function buildQuotaBar(usageObj, label) {
  const tokens = Number(usageObj?.total_tokens || 0);
  const cost = Number(usageObj?.cost_usd || 0);
  const tokenLimit = Number(usageObj?.token_limit || 0);
  const usdLimit = Number(usageObj?.usd_limit || 0);

  let ratio = 0;
  let limitText = "No monthly cap";
  if (usdLimit > 0 && tokenLimit > 0) {
    ratio = Math.max(cost / usdLimit, tokens / tokenLimit);
    limitText = `${formatUsd(cost)} / ${formatUsd(usdLimit)} · ${formatInt(tokens)} / ${formatInt(tokenLimit)} tokens`;
  } else if (usdLimit > 0) {
    ratio = cost / usdLimit;
    limitText = `${formatUsd(cost)} / ${formatUsd(usdLimit)} · ${formatInt(tokens)} tokens`;
  } else if (tokenLimit > 0) {
    ratio = tokens / tokenLimit;
    limitText = `${formatInt(tokens)} / ${formatInt(tokenLimit)} tokens · ${formatUsd(cost)}`;
  } else {
    limitText = `${formatInt(tokens)} tokens · ${formatUsd(cost)} · No monthly cap`;
  }

  const clamped = Math.max(0, Math.min(1, Number.isFinite(ratio) ? ratio : 0));
  const pct = Math.round(clamped * 100);
  const tone = clamped >= 0.9 ? "danger" : clamped >= 0.75 ? "warm" : "ok";

  const wrap = document.createElement("div");
  wrap.className = "tb-quota-bar";
  wrap.dataset.tone = tone;

  const meta = document.createElement("div");
  meta.className = "tb-quota-meta";
  const lblEl = document.createElement("span");
  lblEl.className = "tb-quota-label";
  lblEl.textContent = label;
  const valEl = document.createElement("span");
  valEl.className = "tb-quota-values num muted tiny";
  valEl.textContent = limitText;
  meta.append(lblEl, valEl);
  wrap.append(meta);

  if (usdLimit > 0 || tokenLimit > 0) {
    const track = document.createElement("div");
    track.className = "tb-progress";
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-label", label);
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    track.setAttribute("aria-valuenow", String(pct));

    const fill = document.createElement("span");
    fill.className = "tb-progress-fill";
    fill.style.setProperty("--progress", String(clamped));
    track.append(fill);
    wrap.append(track);
  }

  return wrap;
}

/**
 * Create a `.tb-segmented` exclusive option group.
 * @param {{
 *   ariaLabel: string,
 *   options: ReadonlyArray<{ value: string, label: string }>,
 *   value: string,
 *   onChange: (nextVal: string) => void,
 * }} cfg
 * @returns {{ el: HTMLDivElement, getValue: () => string, setValue: (v: string) => void }}
 */
function createSegmentedControl({ ariaLabel, options, value, onChange }) {
  let current = value;
  const group = document.createElement("div");
  group.className = "tb-segmented";
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", ariaLabel);

  /** @type {HTMLButtonElement[]} */
  const buttons = [];

  /** @param {string} nextVal */
  const setValue = (nextVal) => {
    current = String(nextVal);
    for (const btn of buttons) {
      btn.setAttribute("aria-pressed", String(btn.dataset.segValue === current));
    }
  };

  for (const opt of options) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.dataset.segValue = opt.value;
    btn.setAttribute("aria-pressed", String(opt.value === current));
    const span = document.createElement("span");
    span.textContent = opt.label;
    btn.append(span);
    btn.addEventListener("click", () => {
      if (current === opt.value) return;
      setValue(opt.value);
      onChange(opt.value);
    });
    buttons.push(btn);
    group.append(btn);
  }

  return {
    el: group,
    getValue: () => current,
    setValue,
  };
}

const BaseElement = /** @type {typeof HTMLElement} */ (
  typeof HTMLElement !== "undefined" ? HTMLElement : class {}
);

/**
 * Light-DOM Custom Element: `<tb-settings-modal id="settings-modal"></tb-settings-modal>`
 * Unified 4-tab Settings modal (`This App`, `Suite`, `Data & AI`, conditional `Admin`).
 */
export class TbSettingsModalElement extends BaseElement {
  constructor() {
    super();
    this._ensureState();
  }

  /** @returns {void} */
  _ensureState() {
    if (this._stateReady) return;
    /** @type {boolean} */
    this._stateReady = true;
    /** @type {boolean} */
    this._initialized = false;
    /** @type {HTMLDialogElement | null} */
    this._dialog = null;
    /** @type {HTMLElement | null} */
    this._tablistEl = null;
    /** @type {HTMLElement | null} */
    this._bodyEl = null;
    /** @type {HTMLElement | null} */
    this._footStatusEl = null;
    /** @type {HTMLButtonElement | null} */
    this._saveBtn = null;
    /** @type {HTMLElement | null} */
    this._stateBannerEl = null;
    /** @type {Record<SettingsTabId, HTMLButtonElement | null>} */
    this._tabBtns = { app: null, suite: null, data: null, admin: null };
    /** @type {Record<SettingsTabId, HTMLElement | null>} */
    this._panels = { app: null, suite: null, data: null, admin: null };
    /** @type {SettingsTabId} */
    this._activeTab = "app";
    /** @type {SettingsTabId | null} */
    this._requestedTab = null;
    /** @type {Record<string, any> | null} */
    this._data = null;
    /** @type {SettingsModalOptions} */
    this._opts = {};
    /** @type {ReturnType<typeof createQueryEpoch>} */
    this._fetchEpoch = createQueryEpoch();
    /** @type {ReturnType<typeof createQueryEpoch>} */
    this._usageEpoch = createQueryEpoch();
    /** @type {{ refresh: (d?: any) => Promise<void>, destroy: () => void } | null} */
    this._pushCtrl = null;
    /** @type {{ refresh: () => Promise<void>, destroy: () => void } | null} */
    this._shareCtrl = null;
    /** @type {(() => Promise<void>) | null} */
    this._appSubmitHandler = null;
    /** @type {(() => Promise<void>) | null} */
    this._suiteSubmitHandler = null;
    /** @type {(() => Promise<void>) | null} */
    this._adminPromptSubmitHandler = null;
    /** @type {boolean} */
    this._hasAppSaveable = false;
    /** @type {boolean} */
    this._hasAdminPromptEditable = false;
  }

  connectedCallback() {
    this._ensureState();
    if (this._initialized) return;
    this._initialized = true;
    this._buildShell();
  }

  disconnectedCallback() {
    this._ensureState();
    this._fetchEpoch.abort();
    this._usageEpoch.abort();
    this._pushCtrl?.destroy();
    this._pushCtrl = null;
    this._shareCtrl?.destroy();
    this._shareCtrl = null;
  }

  /** @returns {HTMLDialogElement | null} */
  get dialog() {
    this._ensureState();
    if (!this._initialized) this.connectedCallback();
    return this._dialog;
  }

  /**
   * @param {SettingsModalOptions} [opts]
   * @returns {this}
   */
  configure(opts = {}) {
    this._ensureState();
    this._opts = { ...this._opts, ...opts };
    return this;
  }

  /** @returns {void} */
  _buildShell() {
    const existing = /** @type {HTMLDialogElement | null} */ (
      this.querySelector("dialog#tb-settings-dialog, dialog")
    );
    if (existing) {
      this._dialog = existing;
      if (!this._dialog.id) this._dialog.id = "tb-settings-dialog";
      this._dialog.classList.add("tb-dialog", "tb-dialog-lg", "tb-settings-dialog");
      if (!this._dialog.hasAttribute("closedby")) this._dialog.setAttribute("closedby", "any");
    } else {
      const dlg = document.createElement("dialog");
      dlg.id = "tb-settings-dialog";
      dlg.className = "tb-dialog tb-dialog-lg tb-settings-dialog";
      dlg.setAttribute("closedby", "any");
      dlg.setAttribute("aria-labelledby", "tb-settings-title");
      this.append(dlg);
      this._dialog = dlg;
    }

    const dlg = /** @type {HTMLDialogElement} */ (this._dialog);

    const shell = document.createElement("div");
    shell.className = "modal-shell tb-settings-shell";

    // Header
    const head = document.createElement("div");
    head.className = "modal-head";
    const title = document.createElement("h2");
    title.id = "tb-settings-title";
    title.className = "modal-title";
    title.textContent = "Settings";

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "btn-icon";
    closeBtn.dataset.settingsClose = "true";
    closeBtn.setAttribute("aria-label", "Close settings");
    closeBtn.append(tbIcon("close"));
    closeBtn.addEventListener("click", () => this.close());
    head.append(title, closeBtn);

    // Tab strip
    const tabsWrap = document.createElement("div");
    tabsWrap.className = "tb-tabs-wrap tb-settings-tabs-wrap";
    const tablist = document.createElement("div");
    tablist.className = "tb-tabs";
    tablist.setAttribute("role", "tablist");
    tablist.setAttribute("aria-label", "Settings sections");

    /** @type {Array<{ id: SettingsTabId, label: string }>} */
    const tabDefs = [
      { id: "app", label: "This App" },
      { id: "suite", label: "Suite" },
      { id: "data", label: "Data & AI" },
      { id: "admin", label: "Admin" },
    ];

    for (const def of tabDefs) {
      const tabBtn = document.createElement("button");
      tabBtn.type = "button";
      tabBtn.id = `tb-settings-tab-${def.id}`;
      tabBtn.className = "tb-settings-tab";
      tabBtn.setAttribute("role", "tab");
      tabBtn.dataset.settingsTab = def.id;
      const isInitial = def.id === this._activeTab;
      tabBtn.setAttribute("aria-selected", String(isInitial));
      tabBtn.tabIndex = isInitial ? 0 : -1;
      if (def.id === "admin") tabBtn.hidden = true;
      const labelSpan = document.createElement("span");
      labelSpan.textContent = def.label;
      tabBtn.append(labelSpan);
      tabBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this.setTab(def.id);
      });
      tablist.append(tabBtn);
      this._tabBtns[def.id] = tabBtn;
    }

    tablist.addEventListener("click", (ev) => {
      ev.stopPropagation();
    });

    tablist.addEventListener("keydown", (e) => {
      const keyEv = /** @type {KeyboardEvent} */ (e);
      const visibleTabs = TAB_ORDER.map((id) => this._tabBtns[id]).filter(
        /** @returns {b is HTMLButtonElement} */ (b) => Boolean(b && !b.hidden),
      );
      if (visibleTabs.length === 0) return;
      const activeIdx = visibleTabs.findIndex(
        (b) => b === document.activeElement || b.getAttribute("aria-selected") === "true",
      );
      let nextIdx = -1;
      if (keyEv.key === "ArrowRight") {
        nextIdx = (activeIdx + 1) % visibleTabs.length;
      } else if (keyEv.key === "ArrowLeft") {
        nextIdx = (activeIdx - 1 + visibleTabs.length) % visibleTabs.length;
      } else if (keyEv.key === "Home") {
        nextIdx = 0;
      } else if (keyEv.key === "End") {
        nextIdx = visibleTabs.length - 1;
      }
      if (nextIdx >= 0) {
        keyEv.preventDefault();
        const nextBtn = visibleTabs[nextIdx];
        const nextId = /** @type {SettingsTabId} */ (nextBtn.dataset.settingsTab || "app");
        this.setTab(nextId);
        nextBtn.focus();
      }
    });

    tabsWrap.append(tablist);

    // Body
    const body = document.createElement("div");
    body.className = "modal-body tb-settings-body";

    const stateBanner = document.createElement("div");
    stateBanner.className = "tb-settings-state";
    stateBanner.hidden = true;
    body.append(stateBanner);

    for (const def of tabDefs) {
      const panel = document.createElement("section");
      panel.id = `tb-settings-panel-${def.id}`;
      panel.className = "tb-settings-panel tb-panel-swap";
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", `tb-settings-tab-${def.id}`);
      panel.dataset.settingsPanel = def.id;
      panel.hidden = def.id !== this._activeTab;
      body.append(panel);
      this._panels[def.id] = panel;
    }

    // Footer
    const foot = document.createElement("div");
    foot.className = "modal-foot tb-settings-foot";

    const footStatus = document.createElement("span");
    footStatus.className = "tb-settings-foot-status muted tiny";
    footStatus.setAttribute("role", "status");
    footStatus.setAttribute("aria-live", "polite");

    const footActions = document.createElement("div");
    footActions.className = "tb-settings-foot-actions";

    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "btn btn-ghost";
    const cancelSpan = document.createElement("span");
    cancelSpan.textContent = "Close";
    cancelBtn.append(cancelSpan);
    cancelBtn.addEventListener("click", () => this.close());

    const saveBtn = makeLoadableButton({
      label: "Save Changes",
      className: "btn btn-primary",
    });
    saveBtn.dataset.settingsSave = "true";
    saveBtn.hidden = true;
    saveBtn.addEventListener("click", () => {
      void this._handleFooterSave();
    });

    footActions.append(cancelBtn, saveBtn);
    foot.append(footStatus, footActions);

    shell.append(head, tabsWrap, body, foot);
    dlg.replaceChildren(shell);

    dlg.addEventListener("close", () => {
      this._fetchEpoch.abort();
      this._usageEpoch.abort();
      this._setFooterStatus("");
    });

    this._tablistEl = tablist;
    this._bodyEl = body;
    this._stateBannerEl = stateBanner;
    this._footStatusEl = footStatus;
    this._saveBtn = saveBtn;
  }

  /** @param {string} msg */
  _setFooterStatus(msg) {
    if (this._footStatusEl) {
      this._footStatusEl.textContent = String(msg || "");
    }
  }

  /** @returns {void} */
  _syncFooterButton() {
    const saveBtn = this._saveBtn;
    if (!saveBtn) return;
    if (!this._data) {
      saveBtn.hidden = true;
      return;
    }
    if (this._activeTab === "app") {
      saveBtn.hidden = !this._hasAppSaveable;
      setLoadableLabel(saveBtn, "Save App Settings");
    } else if (this._activeTab === "suite") {
      saveBtn.hidden = false;
      setLoadableLabel(saveBtn, "Save Suite Defaults");
    } else if (this._activeTab === "admin") {
      saveBtn.hidden = !this._hasAdminPromptEditable;
      setLoadableLabel(saveBtn, "Save Custom Prompt");
    } else {
      saveBtn.hidden = true;
    }
  }

  /** @returns {Promise<void>} */
  async _handleFooterSave() {
    if (this._activeTab === "app" && typeof this._appSubmitHandler === "function") {
      await this._appSubmitHandler();
    } else if (this._activeTab === "suite" && typeof this._suiteSubmitHandler === "function") {
      await this._suiteSubmitHandler();
    } else if (
      this._activeTab === "admin" &&
      typeof this._adminPromptSubmitHandler === "function"
    ) {
      await this._adminPromptSubmitHandler();
    }
  }

  /**
   * Switch the active Settings tab.
   * @param {SettingsTabId | string} tab
   * @param {{ animate?: boolean }} [opts]
   * @returns {void}
   */
  setTab(tab, { animate = true } = {}) {
    if (!this._initialized) this.connectedCallback();
    let target = /** @type {SettingsTabId} */ (
      TAB_ORDER.includes(/** @type {SettingsTabId} */ (tab)) ? tab : "app"
    );
    if (target === "admin" && this._tabBtns.admin?.hidden) {
      target = "app";
    }
    this._activeTab = target;

    const apply = () => {
      for (const id of TAB_ORDER) {
        const btn = this._tabBtns[id];
        const panel = this._panels[id];
        const selected = id === target;
        if (btn) {
          btn.setAttribute("aria-selected", String(selected));
          btn.tabIndex = selected ? 0 : -1;
        }
        if (panel) {
          panel.hidden = !selected || Boolean(this._stateBannerEl && !this._stateBannerEl.hidden);
        }
      }
      this._syncFooterButton();
      this._setFooterStatus("");
    };

    if (animate && this._bodyEl) {
      swapPanel(this._bodyEl, apply, { lockHeight: false });
    } else {
      apply();
    }

    const activeBtn = this._tabBtns[target];
    if (activeBtn) {
      scrollIntoViewSafe(activeBtn, { block: "nearest", inline: "nearest" });
    }
  }

  /**
   * Open the Settings modal (optionally targeting a specific tab) and fetch live settings.
   * Uses `openDialog()` with zero unconditional focus on touch devices.
   *
   * @param {{ tab?: SettingsTabId | string }} [opts]
   * @returns {void}
   */
  open({ tab } = {}) {
    this._ensureState();
    if (!this._initialized) this.connectedCallback();
    if (tab && TAB_ORDER.includes(/** @type {SettingsTabId} */ (tab))) {
      this._requestedTab = /** @type {SettingsTabId} */ (tab);
      if (this._data || tab !== "admin") {
        this.setTab(tab, { animate: false });
      }
    } else {
      this._requestedTab = null;
    }
    const focusTarget = this._tabBtns[this._activeTab] || this._tabBtns.app;
    openDialog(this._dialog, { initialFocus: focusTarget });
    void this.refresh();
  }

  /** @returns {void} */
  close() {
    if (this._dialog) closeDialog(this._dialog);
  }

  /**
   * Fetch `GET /api/suite/settings` and re-render all panels.
   * @returns {Promise<void>}
   */
  async refresh() {
    if (!this._initialized) this.connectedCallback();
    const token = this._fetchEpoch.next();

    if (!this._data && this._stateBannerEl) {
      this._renderLoadingState();
    }

    try {
      const data = await requestJson(this._opts.apiFetch, "/api/suite/settings", {
        method: "GET",
        signal: token.signal,
      });
      if (!token.isCurrent()) return;
      this._data = data && typeof data === "object" ? data : {};
      if (this._data.suite_prefs) {
        initToolboxTimezone(this._data.suite_prefs);
      }
      if (this._stateBannerEl) {
        this._stateBannerEl.hidden = true;
        this._stateBannerEl.replaceChildren();
      }
      this._renderAllPanels();
    } catch (err) {
      if (!token.isCurrent()) return;
      const errObj = /** @type {{ name?: string, message?: string } | null} */ (err);
      if (errObj?.name === "AbortError") return;
      this._renderErrorState(errObj?.message || "Could not load settings.");
    }
  }

  /** @returns {void} */
  _renderLoadingState() {
    if (!this._stateBannerEl) return;
    const skel = document.createElement("div");
    skel.className = "tb-settings-section tb-skeleton";
    skel.setAttribute("aria-busy", "true");
    const h = document.createElement("h3");
    h.textContent = "Loading settings";
    const p1 = document.createElement("p");
    p1.textContent = "Fetching preferences and connections.";
    const p2 = document.createElement("p");
    p2.textContent = "Preparing configuration sections.";
    skel.append(h, p1, p2);
    this._stateBannerEl.replaceChildren(skel);
    this._stateBannerEl.hidden = false;
    for (const id of TAB_ORDER) {
      if (this._panels[id]) this._panels[id].hidden = true;
    }
    this._syncFooterButton();
  }

  /** @param {string} message */
  _renderErrorState(message) {
    if (!this._stateBannerEl) return;
    const box = document.createElement("div");
    box.className = "empty-state";
    const p = document.createElement("p");
    p.textContent = message;
    const retryBtn = document.createElement("button");
    retryBtn.type = "button";
    retryBtn.className = "btn btn-secondary btn-sm";
    const rSpan = document.createElement("span");
    rSpan.textContent = "Retry";
    retryBtn.append(tbIcon("retry", "sm"), rSpan);
    retryBtn.addEventListener("click", () => {
      void this.refresh();
    });
    box.append(p, retryBtn);
    this._stateBannerEl.replaceChildren(box);
    this._stateBannerEl.hidden = false;
    for (const id of TAB_ORDER) {
      if (this._panels[id]) this._panels[id].hidden = true;
    }
    if (this._saveBtn) this._saveBtn.hidden = true;
  }

  /** @returns {void} */
  _renderAllPanels() {
    const data = this._data || {};
    const hasAdmin = Boolean(data.admin && typeof data.admin === "object");
    if (this._tabBtns.admin) {
      this._tabBtns.admin.hidden = !hasAdmin;
    }
    if (this._requestedTab) {
      this._activeTab =
        this._requestedTab === "admin" && !hasAdmin ? "app" : this._requestedTab;
      this._requestedTab = null;
    }
    if (!hasAdmin && this._activeTab === "admin") {
      this._activeTab = "app";
    }

    this._renderAppTab(data);
    this._renderSuiteTab(data);
    this._renderDataTab(data);
    if (hasAdmin) {
      this._renderAdminTab(data);
    } else if (this._panels.admin) {
      this._panels.admin.replaceChildren();
      this._adminPromptSubmitHandler = null;
      this._hasAdminPromptEditable = false;
    }

    this.setTab(this._activeTab, { animate: false });
  }

  /**
   * Render Tab 1: `This App` (declarative app schema, Per-App AI Notes, Push Reminders,
   * Public Shares, Deep Links, Custom Hooks).
   * @param {Record<string, any>} data
   * @returns {void}
   */
  _renderAppTab(data) {
    const panel = this._panels.app;
    if (!panel) return;
    this._pushCtrl?.destroy();
    this._pushCtrl = null;
    this._shareCtrl?.destroy();
    this._shareCtrl = null;
    this._appSubmitHandler = null;

    const appData = (data.app && typeof data.app === "object" && data.app) || {};
    const adminData = (data.admin && typeof data.admin === "object" && data.admin) || {};
    const schema = Array.isArray(appData.schema) ? appData.schema : [];
    const values = (appData.values && typeof appData.values === "object" && appData.values) || {};
    const aiNotes = (appData.ai_notes && typeof appData.ai_notes === "object" && appData.ai_notes) || {};
    const deepLinks = Array.isArray(appData.deep_links) ? appData.deep_links : [];
    const customHooks = Array.isArray(appData.custom_hooks)
      ? appData.custom_hooks
      : Array.isArray(adminData.custom_hooks)
        ? adminData.custom_hooks
        : [];
    const pushData = (data.push && typeof data.push === "object" && data.push) || {};
    const shareData = (data.shares && typeof data.shares === "object" && data.shares) || {};

    const hasAiNotes = Boolean(aiNotes.supported);
    const hasSchema = schema.length > 0;
    const hasPush = Boolean(pushData.supported);
    const hasShares = Boolean(shareData.supported);
    const hasDeepLinks = deepLinks.length > 0;
    const hasCustomHooks = customHooks.length > 0;
    this._hasAppSaveable = hasSchema || hasAiNotes;

    const frag = document.createDocumentFragment();

    if (hasSchema || hasAiNotes) {
      const form = document.createElement("form");
      disableAutofill(form);
      form.className = "tb-settings-form";
      form.dataset.settingsForm = "app";

      /** @type {Array<{ key: string, type: string, read: () => any }>} */
      const fieldReaders = [];
      /** @type {HTMLTextAreaElement | null} */
      let aiNotesTextarea = null;

      if (hasSchema) {
        const sec = document.createElement("section");
        sec.className = "tb-settings-section";
        const heading = document.createElement("h3");
        heading.className = "tb-settings-heading";
        heading.textContent = String(appData.name || "App Settings");
        sec.append(heading);

        for (const field of schema) {
          if (!field || typeof field !== "object" || !field.key) continue;
          const key = String(field.key);
          const type = String(field.type || "text").toLowerCase();
          const fieldId = `tb-app-field-${key.replace(/[^A-Za-z0-9_-]/g, "_")}`;
          const rawVal = key in values ? values[key] : field.default;
          const helpText = String(field.help || "").trim();
          const helpId = helpText ? `${fieldId}-help` : "";

          if (type === "switch") {
            const row = document.createElement("label");
            row.className = "tb-switch-row";
            const copy = document.createElement("span");
            copy.className = "tb-switch-copy";
            const titleEl = document.createElement("span");
            titleEl.textContent = String(field.label || key);
            copy.append(titleEl);
            if (helpText) {
              const helpEl = document.createElement("span");
              helpEl.id = helpId;
              helpEl.className = "tb-settings-help muted tiny";
              helpEl.textContent = helpText;
              copy.append(helpEl);
            }
            const sw = document.createElement("input");
            sw.type = "checkbox";
            sw.id = fieldId;
            sw.name = key;
            sw.setAttribute("role", "switch");
            sw.className = "tb-switch";
            sw.checked = Boolean(rawVal);
            if (helpId) sw.setAttribute("aria-describedby", helpId);
            row.append(copy, sw);
            sec.append(row);
            fieldReaders.push({ key, type, read: () => Boolean(sw.checked) });
            continue;
          }

          const wrap = document.createElement("div");
          wrap.className = "tb-field";
          const lbl = document.createElement("label");
          lbl.htmlFor = fieldId;
          lbl.textContent = String(field.label || key);
          wrap.append(lbl);

          if (type === "select") {
            const select = document.createElement("select");
            select.id = fieldId;
            select.name = key;
            select.className = "tb-select";
            const options = Array.isArray(field.options) ? field.options : [];
            const strVal = rawVal == null ? "" : String(rawVal);
            let matched = false;
            for (const opt of options) {
              const optObj =
                opt && typeof opt === "object"
                  ? { value: String(opt.value ?? ""), label: String(opt.label ?? opt.value ?? "") }
                  : { value: String(opt ?? ""), label: String(opt ?? "") };
              const o = document.createElement("option");
              o.value = optObj.value;
              o.textContent = optObj.label;
              if (optObj.value === strVal) matched = true;
              select.append(o);
            }
            if (strVal && !matched) {
              const extra = document.createElement("option");
              extra.value = strVal;
              extra.textContent = strVal;
              select.append(extra);
            }
            select.value = strVal;
            if (helpId) select.setAttribute("aria-describedby", helpId);
            wrap.append(select);
            fieldReaders.push({ key, type, read: () => select.value });
          } else if (type === "textarea") {
            const ta = document.createElement("textarea");
            disableAutofill(ta);
            ta.id = fieldId;
            ta.name = key;
            ta.className = "tb-textarea tb-autogrow tb-settings-textarea";
            ta.rows = Number(field.rows || 3);
            if (field.placeholder) ta.placeholder = String(field.placeholder);
            if (field.max_length) ta.maxLength = Number(field.max_length);
            ta.value = rawVal == null ? "" : String(rawVal);
            if (helpId) ta.setAttribute("aria-describedby", helpId);
            wrap.append(ta);
            fieldReaders.push({ key, type, read: () => ta.value });
          } else {
            const inp = document.createElement("input");
            disableAutofill(inp);
            inp.type = type === "number" || type === "time" ? type : "text";
            inp.id = fieldId;
            inp.name = key;
            inp.className = "tb-input";
            if (type === "number") {
              inp.inputMode = "decimal";
              if (field.min !== undefined && field.min !== null) inp.min = String(field.min);
              if (field.max !== undefined && field.max !== null) inp.max = String(field.max);
              if (field.step !== undefined && field.step !== null) inp.step = String(field.step);
            }
            if (field.placeholder) inp.placeholder = String(field.placeholder);
            if (field.max_length && type === "text") inp.maxLength = Number(field.max_length);
            inp.value = rawVal == null ? "" : String(rawVal);
            if (helpId) inp.setAttribute("aria-describedby", helpId);
            wrap.append(inp);
            fieldReaders.push({
              key,
              type,
              read: () => {
                if (type === "number") {
                  const trimmed = inp.value.trim();
                  if (!trimmed) return null;
                  const num = Number(trimmed);
                  return Number.isFinite(num) ? num : null;
                }
                return inp.value;
              },
            });
          }

          if (helpText) {
            const helpEl = document.createElement("span");
            helpEl.id = helpId;
            helpEl.className = "tb-settings-help muted tiny";
            helpEl.textContent = helpText;
            wrap.append(helpEl);
          }

          sec.append(wrap);
        }

        form.append(sec);
      }

      if (hasAiNotes) {
        const notesSec = document.createElement("section");
        notesSec.className = "tb-settings-section";
        const notesField = document.createElement("div");
        notesField.className = "tb-field";
        const notesLbl = document.createElement("label");
        notesLbl.htmlFor = "tb-app-ai-notes";
        notesLbl.textContent = String(aiNotes.label || "AI Context Notes");
        const ta = document.createElement("textarea");
        disableAutofill(ta);
        ta.id = "tb-app-ai-notes";
        ta.name = "ai_notes";
        ta.className = "tb-textarea tb-autogrow tb-settings-textarea";
        ta.rows = 4;
        ta.maxLength = Number(aiNotes.max_length || 4000);
        ta.placeholder = String(aiNotes.placeholder || "Preferences for this advisor");
        ta.value = String(aiNotes.value || "");
        notesField.append(notesLbl, ta);
        notesSec.append(notesField);
        form.append(notesSec);
        aiNotesTextarea = ta;
      }

      const submitApp = async () => {
        setBtnLoading(this._saveBtn, true);
        this._setFooterStatus("Saving...");
        try {
          /** @type {Record<string, any>} */
          const body = {};
          if (hasSchema) {
            /** @type {Record<string, any>} */
            const nextValues = {};
            for (const f of fieldReaders) {
              nextValues[f.key] = f.read();
            }
            body.values = nextValues;
          }
          if (hasAiNotes && aiNotesTextarea) {
            body.ai_notes = aiNotesTextarea.value;
          }
          const resp = await requestJson(this._opts.apiFetch, "/api/suite/app-settings", {
            method: "PATCH",
            body: JSON.stringify(body),
          });
          if (this._data?.app) {
            if (resp?.values && typeof resp.values === "object") {
              this._data.app.values = resp.values;
            }
            if (typeof resp?.ai_notes === "string" && this._data.app.ai_notes) {
              this._data.app.ai_notes.value = resp.ai_notes;
            }
          }
          this._setFooterStatus("Saved.");
          this._opts.onAppSaved?.(resp);
          this.dispatchEvent(
            new CustomEvent("tb-settings-saved", {
              bubbles: true,
              detail: { scope: "app", data: resp },
            }),
          );
        } catch (err) {
          const msg = err instanceof Error ? err.message : "Could not save app settings.";
          this._setFooterStatus(msg);
          showToast(msg, { tone: "danger" });
        } finally {
          setBtnLoading(this._saveBtn, false);
        }
      };

      form.addEventListener("submit", (e) => {
        e.preventDefault();
        void submitApp();
      });
      this._appSubmitHandler = submitApp;
      frag.append(form);
    }

    if (hasPush) {
      const pushMount = document.createElement("div");
      pushMount.dataset.tbSettingsPushMount = "true";
      frag.append(pushMount);
      this._pushCtrl = renderPushSettingsSection(pushMount, {
        pushData,
        apiFetch: this._opts.apiFetch,
        onUpdated: (nextPush) => {
          if (this._data) this._data.push = nextPush;
          this.dispatchEvent(
            new CustomEvent("tb-settings-saved", {
              bubbles: true,
              detail: { scope: "push", data: nextPush },
            }),
          );
        },
      });
    }

    if (hasShares) {
      const shareMount = document.createElement("div");
      shareMount.dataset.tbSettingsShareMount = "true";
      frag.append(shareMount);
      this._shareCtrl = renderShareSettingsSection(shareMount, {
        shareData,
        apiFetch: this._opts.apiFetch,
        onUpdated: (nextShares) => {
          if (this._data) this._data.shares = nextShares;
          this.dispatchEvent(
            new CustomEvent("tb-settings-saved", {
              bubbles: true,
              detail: { scope: "shares", data: nextShares },
            }),
          );
        },
      });
    }

    if (hasDeepLinks) {
      const dlSec = document.createElement("section");
      dlSec.className = "tb-settings-section";
      const dlHeading = document.createElement("h3");
      dlHeading.className = "tb-settings-heading";
      dlHeading.textContent = "Manage in App";
      dlSec.append(dlHeading);

      const dlList = document.createElement("div");
      dlList.className = "tb-settings-deeplink-list";

      for (const link of deepLinks) {
        if (!link || typeof link !== "object" || !link.label) continue;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "tb-settings-deeplink";
        const copy = document.createElement("span");
        copy.className = "tb-settings-deeplink-copy";
        const lbl = document.createElement("span");
        lbl.className = "tb-settings-deeplink-label";
        lbl.textContent = String(link.label);
        copy.append(lbl);
        if (link.description) {
          const desc = document.createElement("span");
          desc.className = "tb-settings-help muted tiny";
          desc.textContent = String(link.description);
          copy.append(desc);
        }
        btn.append(copy, tbIcon("chevron-right", "md"));
        btn.addEventListener("click", () => {
          const detail = {
            tab: String(link.tab || ""),
            hash: String(link.hash || ""),
            action: String(link.action || ""),
            url: String(link.url || ""),
            link,
          };
          this.close();
          const ev = new CustomEvent("tb-settings-deeplink", {
            bubbles: true,
            cancelable: true,
            detail,
          });
          this.dispatchEvent(ev);
          this._opts.onDeepLink?.(detail);
          if (!ev.defaultPrevented && !this._opts.onDeepLink) {
            if (detail.hash && typeof window !== "undefined") {
              window.location.hash = detail.hash;
            } else if (detail.url && typeof window !== "undefined") {
              const safeUrl = safeHttpUrl(detail.url, { allowRelative: true });
              if (safeUrl) window.location.assign(safeUrl);
            }
          }
        });
        dlList.append(btn);
      }

      dlSec.append(dlList);
      frag.append(dlSec);
    }

    if (hasCustomHooks) {
      const hooksSec = document.createElement("section");
      hooksSec.className = "tb-settings-section";
      hooksSec.dataset.tbCustomHooks = "true";
      const h = document.createElement("h3");
      h.className = "tb-settings-heading";
      h.textContent = "Custom Hooks";
      hooksSec.append(h);

      for (const hook of customHooks) {
        if (!hook || typeof hook !== "object") continue;
        const row = document.createElement("div");
        row.className = "tb-settings-row";

        const copy = document.createElement("div");
        copy.className = "tb-settings-row-copy";
        const code = document.createElement("code");
        code.className = "tb-settings-hook-name";
        code.textContent = String(hook.filename || "hook");
        copy.append(code);
        if (hook.error) {
          const errEl = document.createElement("span");
          errEl.className = "tb-settings-help tb-text-danger tiny";
          errEl.textContent = String(hook.error);
          copy.append(errEl);
        }

        const st = String(hook.status || "ok").toLowerCase();
        const pill = document.createElement("span");
        pill.className =
          st === "ok" || st === "loaded"
            ? "pill pill-ok"
            : st === "error" || st === "failed"
              ? "pill pill-danger"
              : "pill";
        pill.textContent = st;

        row.append(copy, pill);
        hooksSec.append(row);
      }

      frag.append(hooksSec);
    }

    if (!hasSchema && !hasAiNotes && !hasPush && !hasShares && !hasDeepLinks && !hasCustomHooks) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      const p = document.createElement("p");
      p.textContent = "No app-specific settings here.";
      empty.append(p);
      frag.append(empty);
    }

    panel.replaceChildren(frag);
  }

  /**
   * Render Tab 2: `Suite` (Timezone, Units, Currency, Home City/Area, AI Tier, Suite AI Notes,
   * Reminder Defaults & Quiet Hours, conditional Shared Finance Tax Assumptions).
   * @param {Record<string, any>} data
   * @returns {void}
   */
  _renderSuiteTab(data) {
    const panel = this._panels.suite;
    if (!panel) return;
    this._suiteSubmitHandler = null;

    const prefs = (data.suite_prefs && typeof data.suite_prefs === "object" && data.suite_prefs) || {};
    const showFinance = Boolean(data.show_finance_defaults);
    const fin =
      (prefs.finance_defaults && typeof prefs.finance_defaults === "object" && prefs.finance_defaults) ||
      {};

    const form = document.createElement("form");
    disableAutofill(form);
    form.className = "tb-settings-form";
    form.dataset.settingsForm = "suite";

    // 1. Locale & Location
    const localeSec = document.createElement("section");
    localeSec.className = "tb-settings-section";
    const localeH = document.createElement("h3");
    localeH.className = "tb-settings-heading";
    localeH.textContent = "Locale & Location";
    localeSec.append(localeH);

    // Timezone row
    const browserTz = detectBrowserTimezone();
    let tzMode = String(prefs.timezone_mode || "auto").toLowerCase() === "pinned" ? "pinned" : "auto";

    const tzRow = document.createElement("div");
    tzRow.className = "tb-settings-row";
    const tzCopy = document.createElement("div");
    tzCopy.className = "tb-settings-row-copy";
    const tzLabel = document.createElement("span");
    tzLabel.className = "tb-settings-row-label";
    tzLabel.textContent = "Timezone";
    const tzDetected = document.createElement("span");
    tzDetected.className = "tb-settings-help muted tiny";
    tzDetected.textContent = `Browser: ${browserTz}`;
    tzCopy.append(tzLabel, tzDetected);

    const tzPinWrap = document.createElement("div");
    tzPinWrap.className = "tb-settings-tz-pin";
    tzPinWrap.hidden = tzMode !== "pinned";

    const tzInput = document.createElement("input");
    disableAutofill(tzInput);
    tzInput.type = "text";
    tzInput.id = "tb-suite-timezone";
    tzInput.name = "timezone";
    tzInput.className = "tb-input";
    tzInput.setAttribute("list", "tb-suite-tz-list");
    tzInput.placeholder = "America/New_York";
    tzInput.value = String(prefs.timezone || (tzMode === "pinned" ? browserTz : ""));
    tzInput.addEventListener("input", () => {
      tzInput.removeAttribute("aria-invalid");
    });

    const tzDatalist = document.createElement("datalist");
    tzDatalist.id = "tb-suite-tz-list";
    for (const tzName of getAvailableTimezones()) {
      const opt = document.createElement("option");
      opt.value = tzName;
      tzDatalist.append(opt);
    }

    const useBrowserTzBtn = document.createElement("button");
    useBrowserTzBtn.type = "button";
    useBrowserTzBtn.className = "btn btn-secondary btn-sm";
    useBrowserTzBtn.dataset.tbUseBrowserTz = "true";
    const tzBtnSpan = document.createElement("span");
    tzBtnSpan.textContent = "Use current browser TZ";
    useBrowserTzBtn.append(tzBtnSpan);
    useBrowserTzBtn.addEventListener("click", () => {
      tzInput.value = detectBrowserTimezone();
    });

    tzPinWrap.append(tzInput, tzDatalist, useBrowserTzBtn);

    const tzSeg = createSegmentedControl({
      ariaLabel: "Timezone mode",
      options: [
        { value: "auto", label: "Auto" },
        { value: "pinned", label: "Pin" },
      ],
      value: tzMode,
      onChange: (nextMode) => {
        tzMode = nextMode === "pinned" ? "pinned" : "auto";
        tzPinWrap.hidden = tzMode !== "pinned";
        if (tzMode === "pinned" && !tzInput.value.trim()) {
          tzInput.value = detectBrowserTimezone();
        }
      },
    });
    tzRow.append(tzCopy, tzSeg.el);
    localeSec.append(tzRow, tzPinWrap);

    // Units + Default Currency
    const unitsRow = document.createElement("div");
    unitsRow.className = "tb-settings-row";
    const unitsLabel = document.createElement("span");
    unitsLabel.className = "tb-settings-row-label";
    unitsLabel.textContent = "Units";
    let unitsVal = String(prefs.units || "us").toLowerCase() === "metric" ? "metric" : "us";
    const unitsSeg = createSegmentedControl({
      ariaLabel: "Measurement units",
      options: [
        { value: "us", label: "US" },
        { value: "metric", label: "Metric" },
      ],
      value: unitsVal,
      onChange: (nextVal) => {
        unitsVal = nextVal === "metric" ? "metric" : "us";
      },
    });
    unitsRow.append(unitsLabel, unitsSeg.el);
    localeSec.append(unitsRow);

    const currencyField = document.createElement("div");
    currencyField.className = "tb-field";
    const currencyLbl = document.createElement("label");
    currencyLbl.htmlFor = "tb-suite-currency";
    currencyLbl.textContent = "Default currency";
    const currencySelect = document.createElement("select");
    currencySelect.id = "tb-suite-currency";
    currencySelect.name = "default_currency";
    currencySelect.className = "tb-select";
    const currentCurr = String(prefs.default_currency || "USD").trim().toUpperCase() || "USD";
    const currList = COMMON_CURRENCIES.includes(currentCurr)
      ? COMMON_CURRENCIES
      : [currentCurr, ...COMMON_CURRENCIES];
    for (const code of currList) {
      const o = document.createElement("option");
      o.value = code;
      o.textContent = code;
      currencySelect.append(o);
    }
    currencySelect.value = currentCurr;
    currencyField.append(currencyLbl, currencySelect);

    const locGrid = document.createElement("div");
    locGrid.className = "tb-settings-grid";

    const cityField = document.createElement("div");
    cityField.className = "tb-field";
    const cityLbl = document.createElement("label");
    cityLbl.htmlFor = "tb-suite-home-city";
    cityLbl.textContent = "Home city";
    const cityInput = document.createElement("input");
    disableAutofill(cityInput);
    cityInput.type = "text";
    cityInput.id = "tb-suite-home-city";
    cityInput.name = "home_city";
    cityInput.className = "tb-input";
    cityInput.maxLength = 80;
    cityInput.placeholder = "Seattle";
    cityInput.value = String(prefs.home_city || "");
    cityField.append(cityLbl, cityInput);

    const areaField = document.createElement("div");
    areaField.className = "tb-field";
    const areaLbl = document.createElement("label");
    areaLbl.htmlFor = "tb-suite-home-area";
    areaLbl.textContent = "Home area";
    const areaInput = document.createElement("input");
    disableAutofill(areaInput);
    areaInput.type = "text";
    areaInput.id = "tb-suite-home-area";
    areaInput.name = "home_area";
    areaInput.className = "tb-input";
    areaInput.maxLength = 80;
    areaInput.placeholder = "Capitol Hill";
    areaInput.value = String(prefs.home_area || "");
    areaField.append(areaLbl, areaInput);

    locGrid.append(cityField, areaField);
    localeSec.append(currencyField, locGrid);
    form.append(localeSec);

    // 2. AI Assistant Defaults
    const aiSec = document.createElement("section");
    aiSec.className = "tb-settings-section";
    const aiH = document.createElement("h3");
    aiH.className = "tb-settings-heading";
    aiH.textContent = "AI Assistant";
    aiSec.append(aiH);

    const tierRow = document.createElement("div");
    tierRow.className = "tb-settings-row";
    const tierLabel = document.createElement("span");
    tierLabel.className = "tb-settings-row-label";
    tierLabel.textContent = "Default speed & depth";
    let aiTier = AI_TIER_OPTIONS.some((o) => o.value === prefs.ai_tier)
      ? String(prefs.ai_tier)
      : "auto";
    const tierSeg = createSegmentedControl({
      ariaLabel: "Default AI speed and depth",
      options: AI_TIER_OPTIONS,
      value: aiTier,
      onChange: (nextTier) => {
        aiTier = nextTier;
      },
    });
    tierRow.append(tierLabel, tierSeg.el);

    const suiteNotesField = document.createElement("div");
    suiteNotesField.className = "tb-field";
    const suiteNotesLbl = document.createElement("label");
    suiteNotesLbl.htmlFor = "tb-suite-ai-notes";
    suiteNotesLbl.textContent = "Suite AI notes";
    const suiteNotesTa = document.createElement("textarea");
    disableAutofill(suiteNotesTa);
    suiteNotesTa.id = "tb-suite-ai-notes";
    suiteNotesTa.name = "suite_ai_notes";
    suiteNotesTa.className = "tb-textarea tb-autogrow tb-settings-textarea";
    suiteNotesTa.rows = 3;
    suiteNotesTa.maxLength = 2000;
    suiteNotesTa.placeholder = "Shared context across your advisors";
    suiteNotesTa.value = String(prefs.suite_ai_notes || "");
    suiteNotesField.append(suiteNotesLbl, suiteNotesTa);

    aiSec.append(tierRow, suiteNotesField);
    form.append(aiSec);

    // 3. Reminder Default Times & Quiet Hours
    const remSec = document.createElement("section");
    remSec.className = "tb-settings-section";
    const remH = document.createElement("h3");
    remH.className = "tb-settings-heading";
    remH.textContent = "Reminders & Quiet Hours";
    remSec.append(remH);

    const remGrid = document.createElement("div");
    remGrid.className = "tb-settings-grid";

    const amField = document.createElement("div");
    amField.className = "tb-field";
    const amLbl = document.createElement("label");
    amLbl.htmlFor = "tb-suite-morning-time";
    amLbl.textContent = "Morning default";
    const amInput = document.createElement("input");
    disableAutofill(amInput);
    amInput.type = "time";
    amInput.id = "tb-suite-morning-time";
    amInput.name = "reminder_morning_time";
    amInput.className = "tb-input";
    amInput.value = String(prefs.reminder_morning_time || "08:30");
    amField.append(amLbl, amInput);

    const pmField = document.createElement("div");
    pmField.className = "tb-field";
    const pmLbl = document.createElement("label");
    pmLbl.htmlFor = "tb-suite-evening-time";
    pmLbl.textContent = "Evening default";
    const pmInput = document.createElement("input");
    disableAutofill(pmInput);
    pmInput.type = "time";
    pmInput.id = "tb-suite-evening-time";
    pmInput.name = "reminder_evening_time";
    pmInput.className = "tb-input";
    pmInput.value = String(prefs.reminder_evening_time || "20:30");
    pmField.append(pmLbl, pmInput);

    const qStartField = document.createElement("div");
    qStartField.className = "tb-field";
    const qStartLbl = document.createElement("label");
    qStartLbl.htmlFor = "tb-suite-quiet-start";
    qStartLbl.textContent = "Quiet hours start";
    const qStartInput = document.createElement("input");
    disableAutofill(qStartInput);
    qStartInput.type = "time";
    qStartInput.id = "tb-suite-quiet-start";
    qStartInput.name = "quiet_hours_start";
    qStartInput.className = "tb-input";
    qStartInput.value = String(prefs.quiet_hours_start || "");
    qStartField.append(qStartLbl, qStartInput);

    const qEndField = document.createElement("div");
    qEndField.className = "tb-field";
    const qEndLbl = document.createElement("label");
    qEndLbl.htmlFor = "tb-suite-quiet-end";
    qEndLbl.textContent = "Quiet hours end";
    const qEndInput = document.createElement("input");
    disableAutofill(qEndInput);
    qEndInput.type = "time";
    qEndInput.id = "tb-suite-quiet-end";
    qEndInput.name = "quiet_hours_end";
    qEndInput.className = "tb-input";
    qEndInput.value = String(prefs.quiet_hours_end || "");
    qEndField.append(qEndLbl, qEndInput);

    remGrid.append(amField, pmField, qStartField, qEndField);

    const clearQuietBtn = document.createElement("button");
    clearQuietBtn.type = "button";
    clearQuietBtn.className = "btn btn-ghost btn-sm";
    const cqSpan = document.createElement("span");
    cqSpan.textContent = "Clear Quiet Hours";
    clearQuietBtn.append(cqSpan);
    clearQuietBtn.addEventListener("click", () => {
      qStartInput.value = "";
      qEndInput.value = "";
    });

    const remFoot = document.createElement("div");
    remFoot.className = "tb-settings-actions";
    remFoot.append(clearQuietBtn);
    remSec.append(remGrid, remFoot);
    form.append(remSec);

    // 4. Public Sharing Attribution
    const shareSec = document.createElement("section");
    shareSec.className = "tb-settings-section";
    const shareH = document.createElement("h3");
    shareH.className = "tb-settings-heading";
    shareH.textContent = "Public Sharing";
    const shareNameField = document.createElement("div");
    shareNameField.className = "tb-field";
    const shareNameLbl = document.createElement("label");
    shareNameLbl.htmlFor = "tb-suite-share-name";
    shareNameLbl.textContent = "Public share name";
    const shareNameInput = document.createElement("input");
    disableAutofill(shareNameInput);
    shareNameInput.type = "text";
    shareNameInput.id = "tb-suite-share-name";
    shareNameInput.name = "share_name";
    shareNameInput.className = "tb-input";
    shareNameInput.maxLength = 40;
    shareNameInput.placeholder = "e.g. Chris";
    shareNameInput.value = String(prefs.share_name || "");
    const shareNameHelp = document.createElement("span");
    shareNameHelp.className = "tb-settings-help muted tiny";
    shareNameHelp.textContent = "Optional name shown on shared links. Leave blank to share anonymously.";
    shareNameField.append(shareNameLbl, shareNameInput, shareNameHelp);
    shareSec.append(shareH, shareNameField);
    form.append(shareSec);

    // 5. Conditional Shared Finance Tax Assumptions
    /** @type {HTMLSelectElement | null} */
    let filingSelect = null;
    /** @type {HTMLInputElement | null} */
    let marginalInput = null;
    /** @type {HTMLInputElement | null} */
    let ltcgInput = null;
    /** @type {HTMLInputElement | null} */
    let stcgInput = null;

    if (showFinance) {
      const finSec = document.createElement("section");
      finSec.className = "tb-settings-section";
      finSec.dataset.tbFinanceDefaults = "true";
      const finH = document.createElement("h3");
      finH.className = "tb-settings-heading";
      finH.textContent = "Shared Tax Assumptions";
      finSec.append(finH);

      const filingField = document.createElement("div");
      filingField.className = "tb-field";
      const filingLbl = document.createElement("label");
      filingLbl.htmlFor = "tb-suite-filing-status";
      filingLbl.textContent = "Filing status";
      filingSelect = document.createElement("select");
      filingSelect.id = "tb-suite-filing-status";
      filingSelect.name = "filing_status";
      filingSelect.className = "tb-select";
      for (const opt of FILING_STATUS_OPTIONS) {
        const o = document.createElement("option");
        o.value = opt.value;
        o.textContent = opt.label;
        filingSelect.append(o);
      }
      filingSelect.value = String(fin.filing_status || "");
      filingField.append(filingLbl, filingSelect);

      const ratesGrid = document.createElement("div");
      ratesGrid.className = "tb-settings-grid tb-settings-grid-3";

      const mField = document.createElement("div");
      mField.className = "tb-field";
      const mLbl = document.createElement("label");
      mLbl.htmlFor = "tb-suite-marginal-pct";
      mLbl.textContent = "Marginal %";
      marginalInput = document.createElement("input");
      disableAutofill(marginalInput);
      marginalInput.type = "number";
      marginalInput.inputMode = "decimal";
      marginalInput.id = "tb-suite-marginal-pct";
      marginalInput.name = "marginal_tax_rate_pct";
      marginalInput.className = "tb-input";
      marginalInput.min = "0";
      marginalInput.max = "60";
      marginalInput.step = "0.1";
      marginalInput.placeholder = "32";
      marginalInput.value =
        fin.marginal_tax_rate_pct == null ? "" : String(fin.marginal_tax_rate_pct);
      mField.append(mLbl, marginalInput);

      const lField = document.createElement("div");
      lField.className = "tb-field";
      const lLbl = document.createElement("label");
      lLbl.htmlFor = "tb-suite-ltcg-pct";
      lLbl.textContent = "LTCG %";
      ltcgInput = document.createElement("input");
      disableAutofill(ltcgInput);
      ltcgInput.type = "number";
      ltcgInput.inputMode = "decimal";
      ltcgInput.id = "tb-suite-ltcg-pct";
      ltcgInput.name = "ltcg_rate_pct";
      ltcgInput.className = "tb-input";
      ltcgInput.min = "0";
      ltcgInput.max = "45";
      ltcgInput.step = "0.1";
      ltcgInput.placeholder = "15";
      ltcgInput.value = fin.ltcg_rate_pct == null ? "" : String(fin.ltcg_rate_pct);
      lField.append(lLbl, ltcgInput);

      const sField = document.createElement("div");
      sField.className = "tb-field";
      const sLbl = document.createElement("label");
      sLbl.htmlFor = "tb-suite-stcg-pct";
      sLbl.textContent = "STCG %";
      stcgInput = document.createElement("input");
      disableAutofill(stcgInput);
      stcgInput.type = "number";
      stcgInput.inputMode = "decimal";
      stcgInput.id = "tb-suite-stcg-pct";
      stcgInput.name = "stcg_rate_pct";
      stcgInput.className = "tb-input";
      stcgInput.min = "0";
      stcgInput.max = "60";
      stcgInput.step = "0.1";
      stcgInput.placeholder = "32";
      stcgInput.value = fin.stcg_rate_pct == null ? "" : String(fin.stcg_rate_pct);
      sField.append(sLbl, stcgInput);

      ratesGrid.append(mField, lField, sField);
      finSec.append(filingField, ratesGrid);

      if (fin.synced_from) {
        const syncNote = document.createElement("span");
        syncNote.className = "tb-settings-help muted tiny";
        syncNote.textContent = `Synced from ${String(fin.synced_from)}`;
        finSec.append(syncNote);
      }
      form.append(finSec);
    }

    /** @param {HTMLInputElement | null} inp */
    const readOptNum = (inp) => {
      if (!inp) return null;
      const trimmed = inp.value.trim();
      if (!trimmed) return null;
      const num = Number(trimmed);
      return Number.isFinite(num) ? num : null;
    };

    const submitSuite = async () => {
      if (tzMode === "pinned" && !isValidIanaTimezone(tzInput.value.trim())) {
        tzInput.setAttribute("aria-invalid", "true");
        this._setFooterStatus("Enter a valid IANA timezone (e.g. America/New_York).");
        showToast("Enter a valid IANA timezone", { tone: "danger" });
        return;
      }
      tzInput.removeAttribute("aria-invalid");
      setBtnLoading(this._saveBtn, true);
      this._setFooterStatus("Saving...");
      try {
        /** @type {Record<string, any>} */
        const patch = {
          timezone_mode: tzMode,
          timezone: tzMode === "pinned" ? tzInput.value.trim() : "",
          units: unitsVal,
          default_currency: currencySelect.value,
          home_city: cityInput.value.trim(),
          home_area: areaInput.value.trim(),
          share_name: shareNameInput.value.trim(),
          ai_tier: aiTier,
          suite_ai_notes: suiteNotesTa.value,
          reminder_morning_time: amInput.value || "08:30",
          reminder_evening_time: pmInput.value || "20:30",
          quiet_hours_start: qStartInput.value || "",
          quiet_hours_end: qEndInput.value || "",
        };
        if (showFinance && filingSelect) {
          patch.finance_defaults = {
            filing_status: filingSelect.value,
            marginal_tax_rate_pct: readOptNum(marginalInput),
            ltcg_rate_pct: readOptNum(ltcgInput),
            stcg_rate_pct: readOptNum(stcgInput),
          };
        }

        const resp = await requestJson(this._opts.apiFetch, "/api/suite/settings", {
          method: "PATCH",
          body: JSON.stringify(patch),
        });
        const savedPrefs = resp?.suite_prefs || patch;
        if (this._data) this._data.suite_prefs = savedPrefs;
        initToolboxTimezone(savedPrefs);
        void this._pushCtrl?.refresh();
        void this._shareCtrl?.refresh();
        this._setFooterStatus("Saved.");
        this._opts.onSuiteSaved?.(savedPrefs, resp);
        this.dispatchEvent(
          new CustomEvent("tb-settings-saved", {
            bubbles: true,
            detail: { scope: "suite", data: resp },
          }),
        );
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Could not save suite defaults.";
        this._setFooterStatus(msg);
        showToast(msg, { tone: "danger" });
      } finally {
        setBtnLoading(this._saveBtn, false);
      }
    };

    form.addEventListener("submit", (e) => {
      e.preventDefault();
      void submitSuite();
    });
    this._suiteSubmitHandler = submitSuite;
    panel.replaceChildren(form);
  }

  /**
   * Render Tab 3: `Data & AI` (Member Usage/Quota, Connected Bridges, Export, Print, Sample, Reset).
   * @param {Record<string, any>} data
   * @returns {void}
   */
  _renderDataTab(data) {
    const panel = this._panels.data;
    if (!panel) return;

    const usage = (data.usage && typeof data.usage === "object" && data.usage) || {};
    const bridges = (data.bridges && typeof data.bridges === "object" && data.bridges) || {};
    const actions =
      (data.data_actions && typeof data.data_actions === "object" && data.data_actions) || {};

    const frag = document.createDocumentFragment();
    let sectionsCount = 0;

    // 1. Monthly Usage & Quota
    if (usage.supported && usage.me) {
      sectionsCount += 1;
      const sec = document.createElement("section");
      sec.className = "tb-settings-section";
      const head = document.createElement("div");
      head.className = "tb-settings-section-head";
      const h = document.createElement("h3");
      h.className = "tb-settings-heading";
      h.textContent = "Monthly AI Usage";
      head.append(h);
      if (usage.month) {
        const badge = document.createElement("span");
        badge.className = "badge";
        badge.textContent = String(usage.month);
        head.append(badge);
      }
      sec.append(head, buildQuotaBar(usage.me, "Your usage"));
      frag.append(sec);
    }

    // 2. Connected Bridges
    const consumes = Array.isArray(bridges.consumes) ? bridges.consumes : [];
    const provides = Array.isArray(bridges.provides) ? bridges.provides : [];
    if (consumes.length > 0 || provides.length > 0) {
      sectionsCount += 1;
      const sec = document.createElement("section");
      sec.className = "tb-settings-section";
      const h = document.createElement("h3");
      h.className = "tb-settings-heading";
      h.textContent = "Connected Bridges";
      sec.append(h);

      for (const br of consumes) {
        if (!br || typeof br !== "object") continue;
        const row = document.createElement("div");
        row.className = "tb-settings-row";

        const copy = document.createElement("div");
        copy.className = "tb-settings-row-copy";
        const titleEl = document.createElement("span");
        titleEl.className = "tb-settings-row-label";
        titleEl.textContent = String(br.from_app || br.name || "Bridge");
        const metaEl = document.createElement("span");
        metaEl.className = "tb-settings-help muted tiny";
        const parts = [];
        if (br.name && br.from_app) parts.push(String(br.name));
        if (br.last_synced_at) parts.push(`Synced ${String(br.last_synced_at)}`);
        metaEl.textContent = parts.join(" · ");
        copy.append(titleEl);
        if (metaEl.textContent) copy.append(metaEl);

        const right = document.createElement("div");
        right.className = "tb-settings-actions";

        const statusStr = String(br.status || (br.configured ? "ok" : "off")).toLowerCase();
        const badge = document.createElement("span");
        badge.className = "badge badge-quiet";
        badge.dataset.tone =
          statusStr === "ok" || statusStr === "active"
            ? "ok"
            : statusStr === "error" || statusStr === "failed"
              ? "danger"
              : "warm";
        const dot = document.createElement("span");
        dot.className = "badge-dot";
        dot.setAttribute("aria-hidden", "true");
        const stLabel = document.createElement("span");
        stLabel.textContent = statusStr === "ok" ? "Connected" : statusStr;
        badge.append(dot, stLabel);
        right.append(badge);

        const refreshUrl = safeSameOriginPath(br.refresh_url || "");
        if (refreshUrl) {
          const refBtn = makeLoadableButton({
            label: "Refresh",
            className: "btn btn-secondary btn-sm",
            icon: "retry",
          });
          refBtn.dataset.tbBridgeRefresh = String(br.name || br.from_app || "");
          refBtn.addEventListener("click", async () => {
            setBtnLoading(refBtn, true);
            try {
              const method = String(br.refresh_method || "GET").toUpperCase();
              /** @type {RequestInit} */
              const fetchOpts = { method };
              if (br.refresh_body !== undefined && br.refresh_body !== null) {
                fetchOpts.body =
                  typeof br.refresh_body === "string"
                    ? br.refresh_body
                    : JSON.stringify(br.refresh_body);
              }
              const res = await requestJson(this._opts.apiFetch, refreshUrl, fetchOpts);
              showToast(`Refreshed ${String(br.from_app || br.name || "bridge")}`, { tone: "ok" });
              this._opts.onBridgeRefreshed?.(br, res);
              await this.refresh();
            } catch (err) {
              const msg = err instanceof Error ? err.message : "Could not refresh bridge.";
              showToast(msg, { tone: "danger" });
            } finally {
              setBtnLoading(refBtn, false);
            }
          });
          right.append(refBtn);
        }

        row.append(copy, right);
        sec.append(row);
      }

      for (const prov of provides) {
        if (!prov || typeof prov !== "object") continue;
        const row = document.createElement("div");
        row.className = "tb-settings-row";
        const lbl = document.createElement("span");
        lbl.className = "tb-settings-row-label";
        lbl.textContent = `Provides ${String(prov.name || "context")}`;
        const pill = document.createElement("span");
        pill.className = prov.active ? "pill pill-ok" : "pill";
        pill.textContent = prov.active ? "Active" : "Inactive";
        row.append(lbl, pill);
        sec.append(row);
      }

      frag.append(sec);
    }

    // 3. Export, Print, Sample Data & Reset
    const exportsList = Array.isArray(actions.exports) ? actions.exports : [];
    const hasPrint = Boolean(actions.print);
    const sample = actions.sample && typeof actions.sample === "object" ? actions.sample : null;
    const reset = actions.reset && typeof actions.reset === "object" ? actions.reset : null;

    if (exportsList.length > 0 || hasPrint || sample || reset) {
      sectionsCount += 1;
      const sec = document.createElement("section");
      sec.className = "tb-settings-section";
      const h = document.createElement("h3");
      h.className = "tb-settings-heading";
      h.textContent = "Data & Export";
      sec.append(h);

      if (exportsList.length > 0 || hasPrint) {
        const exportRow = document.createElement("div");
        exportRow.className = "tb-settings-actions";

        for (const item of exportsList) {
          if (!item || typeof item !== "object") continue;
          const href = safeSameOriginPath(item.url || "");
          if (!href) continue;
          const a = document.createElement("a");
          a.className = "btn btn-secondary btn-sm";
          a.href = href;
          a.setAttribute("download", "");
          const span = document.createElement("span");
          span.textContent = String(item.label || "Export");
          a.append(tbIcon("download", "sm"), span);
          exportRow.append(a);
        }

        if (hasPrint) {
          const printBtn = document.createElement("button");
          printBtn.type = "button";
          printBtn.className = "btn btn-secondary btn-sm";
          printBtn.dataset.tbSettingsPrint = "true";
          const pSpan = document.createElement("span");
          pSpan.textContent = "Print";
          printBtn.append(pSpan);
          printBtn.addEventListener("click", () => {
            this.close();
            if (typeof window !== "undefined" && typeof window.print === "function") {
              window.print();
            }
          });
          exportRow.append(printBtn);
        }

        sec.append(exportRow);
      }

      if (sample) {
        const sampleRow = document.createElement("div");
        sampleRow.className = "tb-settings-row";
        const sampleCopy = document.createElement("div");
        sampleCopy.className = "tb-settings-row-copy";
        const sLbl = document.createElement("span");
        sLbl.className = "tb-settings-row-label";
        sLbl.textContent = "Sample Data";
        const sState = document.createElement("span");
        sState.className = "tb-settings-help muted tiny";
        sState.textContent = sample.active ? "Sample data loaded" : "No sample data active";
        sampleCopy.append(sLbl, sState);

        const sampleActions = document.createElement("div");
        sampleActions.className = "tb-settings-actions";

        const seedUrl = safeSameOriginPath(sample.seed_url || "");
        if (seedUrl && !sample.active) {
          const seedBtn = makeLoadableButton({
            label: "Load Sample Data",
            className: "btn btn-secondary btn-sm",
          });
          seedBtn.dataset.tbSampleSeed = "true";
          seedBtn.addEventListener("click", async () => {
            setBtnLoading(seedBtn, true);
            try {
              const res = await requestJson(this._opts.apiFetch, seedUrl, { method: "POST" });
              showToast("Sample data loaded", { tone: "ok" });
              this._opts.onDataChanged?.({ action: "sample_seed", data: res });
              await this.refresh();
            } catch (err) {
              const msg = err instanceof Error ? err.message : "Could not load sample data.";
              showToast(msg, { tone: "danger" });
            } finally {
              setBtnLoading(seedBtn, false);
            }
          });
          sampleActions.append(seedBtn);
        }

        const clearUrl = safeSameOriginPath(sample.clear_url || "");
        if (clearUrl && sample.active) {
          const clearBtn = makeLoadableButton({
            label: "Clear Sample Data",
            className: "btn btn-danger-ghost btn-sm",
          });
          clearBtn.dataset.tbSampleClear = "true";
          clearBtn.addEventListener("click", async () => {
            const accepted = await confirmDialog({
              title: "Clear sample data?",
              message: "Removes seeded sample records while keeping your own entries.",
              confirmLabel: "Clear Sample Data",
              danger: true,
            });
            if (!accepted) return;
            setBtnLoading(clearBtn, true);
            try {
              const method = String(sample.clear_method || "POST").toUpperCase();
              const res = await requestJson(this._opts.apiFetch, clearUrl, {
                method,
                ...(sample.clear_body ? { body: JSON.stringify(sample.clear_body) } : {}),
              });
              showToast("Sample data cleared", { tone: "ok" });
              this._opts.onDataChanged?.({ action: "sample_clear", data: res });
              await this.refresh();
            } catch (err) {
              const msg = err instanceof Error ? err.message : "Could not clear sample data.";
              showToast(msg, { tone: "danger" });
            } finally {
              setBtnLoading(clearBtn, false);
            }
          });
          sampleActions.append(clearBtn);
        }

        sampleRow.append(sampleCopy, sampleActions);
        sec.append(sampleRow);
      }

      if (reset) {
        const resetUrl = safeSameOriginPath(reset.url || "");
        if (resetUrl) {
          const dangerWell = document.createElement("div");
          dangerWell.className = "card-well tb-settings-row tb-settings-danger";
          const dCopy = document.createElement("div");
          dCopy.className = "tb-settings-row-copy";
          const dLbl = document.createElement("span");
          dLbl.className = "tb-settings-row-label";
          dLbl.textContent = String(reset.label || "Reset All Data");
          const dHelp = document.createElement("span");
          dHelp.className = "tb-settings-help muted tiny";
          dHelp.textContent = String(
            reset.description || "Permanently deletes your stored records in this app.",
          );
          dCopy.append(dLbl, dHelp);

          const resetBtn = makeLoadableButton({
            label: String(reset.label || "Reset All Data"),
            className: "btn btn-danger-ghost btn-sm",
            icon: "trash",
          });
          resetBtn.dataset.tbSettingsReset = "true";
          resetBtn.addEventListener("click", async () => {
            const accepted = await confirmDialog({
              title: String(reset.confirm_title || reset.label || "Reset all data?"),
              message: String(
                reset.confirm_message ||
                  "This permanently deletes your stored data in this app and cannot be undone.",
              ),
              confirmLabel: String(reset.label || "Reset All Data"),
              danger: true,
            });
            if (!accepted) return;
            setBtnLoading(resetBtn, true);
            try {
              const method = String(reset.method || "POST").toUpperCase();
              const res = await requestJson(this._opts.apiFetch, resetUrl, {
                method,
                ...(reset.body ? { body: JSON.stringify(reset.body) } : {}),
              });
              showToast("Data reset complete", { tone: "ok" });
              this._opts.onDataChanged?.({ action: "reset", data: res });
              await this.refresh();
            } catch (err) {
              const msg = err instanceof Error ? err.message : "Could not reset data.";
              showToast(msg, { tone: "danger" });
            } finally {
              setBtnLoading(resetBtn, false);
            }
          });

          dangerWell.append(dCopy, resetBtn);
          sec.append(dangerWell);
        }
      }

      frag.append(sec);
    }

    if (sectionsCount === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      const p = document.createElement("p");
      p.textContent = "No data tools or bridges configured here.";
      empty.append(p);
      frag.append(empty);
    }

    panel.replaceChildren(frag);
  }

  /**
   * Render Tab 4: `Admin` (Monthly per-user usage table + CSV export, `data/custom_prompt.md` editor,
   * Wake Hub `/admin` & `/feedback` links or CLI hints).
   * @param {Record<string, any>} data
   * @returns {void}
   */
  _renderAdminTab(data) {
    const panel = this._panels.admin;
    if (!panel) return;
    this._adminPromptSubmitHandler = null;

    const admin = (data.admin && typeof data.admin === "object" && data.admin) || {};
    const usage = (data.usage && typeof data.usage === "object" && data.usage) || {};
    const customPrompt =
      (admin.custom_prompt && typeof admin.custom_prompt === "object" && admin.custom_prompt) ||
      null;
    const cliHints = Array.isArray(admin.cli_hints) ? admin.cli_hints : [];

    this._hasAdminPromptEditable = Boolean(customPrompt && customPrompt.editable !== false);

    const frag = document.createDocumentFragment();

    // 1. Admin Monthly Usage + Per-User Table + CSV Export
    if (usage.supported && (usage.app || usage.csv_url)) {
      const usageSec = document.createElement("section");
      usageSec.className = "tb-settings-section";

      const head = document.createElement("div");
      head.className = "tb-settings-section-head";
      const h = document.createElement("h3");
      h.className = "tb-settings-heading";
      h.textContent = "App Usage";

      const controls = document.createElement("div");
      controls.className = "tb-settings-actions";

      const monthInput = document.createElement("input");
      disableAutofill(monthInput);
      monthInput.type = "month";
      monthInput.id = "tb-admin-usage-month";
      monthInput.name = "usage_month";
      monthInput.className = "tb-input tb-settings-month-input";
      monthInput.setAttribute("aria-label", "Usage month");
      monthInput.value = String(usage.month || "");

      const csvLink = document.createElement("a");
      csvLink.className = "btn btn-secondary btn-sm";
      csvLink.dataset.tbAdminUsageCsv = "true";
      csvLink.href = buildCsvDownloadUrl(usage.csv_url || "/api/usage?format=csv", monthInput.value);
      csvLink.setAttribute("download", "");
      const csvSpan = document.createElement("span");
      csvSpan.textContent = "Export CSV";
      csvLink.append(tbIcon("download", "sm"), csvSpan);

      controls.append(monthInput, csvLink);
      head.append(h, controls);

      const usageBody = document.createElement("div");
      usageBody.className = "tb-admin-usage-body";

      /** @param {Record<string, any> | null} appUsage */
      const renderUsageBody = (appUsage) => {
        usageBody.replaceChildren();
        if (!appUsage || typeof appUsage !== "object") {
          const empty = document.createElement("p");
          empty.className = "muted tiny";
          empty.textContent = "No usage recorded for this month.";
          usageBody.append(empty);
          return;
        }
        usageBody.append(buildQuotaBar(appUsage, "App total"));

        const rows = Array.isArray(appUsage.by_user) ? appUsage.by_user : [];
        if (rows.length === 0) {
          const none = document.createElement("p");
          none.className = "muted tiny";
          none.textContent = "No per-user usage entries for this month.";
          usageBody.append(none);
          return;
        }

        const tableWrap = document.createElement("div");
        tableWrap.className = "tb-table-wrapper stackable";
        const table = document.createElement("table");

        const thead = document.createElement("thead");
        const hr = document.createElement("tr");
        for (const [label, isNum] of [
          ["User", false],
          ["Calls", true],
          ["Tokens", true],
          ["Cost", true],
        ]) {
          const th = document.createElement("th");
          th.scope = "col";
          if (isNum) th.className = "num";
          th.textContent = String(label);
          hr.append(th);
        }
        thead.append(hr);

        const tbody = document.createElement("tbody");
        for (const row of rows) {
          const tr = document.createElement("tr");
          const thUser = document.createElement("th");
          thUser.scope = "row";
          thUser.textContent = String(row.email || "unknown");

          const tdCalls = document.createElement("td");
          tdCalls.className = "num";
          tdCalls.dataset.label = "Calls";
          tdCalls.textContent = formatInt(row.calls);

          const tdTokens = document.createElement("td");
          tdTokens.className = "num";
          tdTokens.dataset.label = "Tokens";
          tdTokens.textContent = formatInt(row.total_tokens);

          const tdCost = document.createElement("td");
          tdCost.className = "num";
          tdCost.dataset.label = "Cost";
          tdCost.textContent = formatUsd(row.cost_usd);

          tr.append(thUser, tdCalls, tdTokens, tdCost);
          tbody.append(tr);
        }

        table.append(thead, tbody);
        tableWrap.append(table);
        usageBody.append(tableWrap);
      };

      renderUsageBody(usage.app || null);

      monthInput.addEventListener("change", async () => {
        const nextMonth = monthInput.value.trim();
        csvLink.href = buildCsvDownloadUrl(usage.csv_url || "/api/usage?format=csv", nextMonth);
        if (!nextMonth) return;
        const token = this._usageEpoch.next();
        try {
          const nextUsage = await requestJson(
            this._opts.apiFetch,
            `/api/usage?month=${encodeURIComponent(nextMonth)}`,
            { method: "GET", signal: token.signal },
          );
          if (!token.isCurrent()) return;
          renderUsageBody(nextUsage?.app || null);
        } catch (err) {
          if (!token.isCurrent()) return;
          const errObj = /** @type {{ name?: string, message?: string } | null} */ (err);
          if (errObj?.name === "AbortError") return;
          showToast(errObj?.message || "Could not load usage.", { tone: "danger" });
        }
      });

      usageSec.append(head, usageBody);
      frag.append(usageSec);
    }

    // 2. Host Custom Prompt Editor (data/custom_prompt.md)
    if (customPrompt) {
      const promptSec = document.createElement("section");
      promptSec.className = "tb-settings-section";

      const head = document.createElement("div");
      head.className = "tb-settings-section-head";
      const h = document.createElement("h3");
      h.className = "tb-settings-heading";
      h.textContent = "Custom Instructions";
      const pathBadge = document.createElement("span");
      pathBadge.className = "badge";
      pathBadge.textContent = "data/custom_prompt.md";
      head.append(h, pathBadge);

      const form = document.createElement("form");
      disableAutofill(form);
      form.className = "tb-settings-form";
      form.dataset.settingsForm = "admin-prompt";

      const field = document.createElement("div");
      field.className = "tb-field";
      const lbl = document.createElement("label");
      lbl.htmlFor = "tb-admin-custom-prompt";
      lbl.textContent = "App-wide prompt override";
      const ta = document.createElement("textarea");
      disableAutofill(ta);
      ta.id = "tb-admin-custom-prompt";
      ta.name = "custom_prompt";
      ta.className = "tb-textarea tb-autogrow tb-settings-prompt";
      ta.rows = 5;
      ta.maxLength = 8000;
      ta.placeholder = "App-wide advisor instructions";
      ta.value = String(customPrompt.content || "");
      ta.readOnly = customPrompt.editable === false;
      field.append(lbl, ta);
      form.append(field);

      const submitPrompt = async () => {
        if (customPrompt.editable === false) return;
        setBtnLoading(this._saveBtn, true);
        this._setFooterStatus("Saving...");
        try {
          const resp = await requestJson(this._opts.apiFetch, "/api/suite/admin/custom-prompt", {
            method: "PUT",
            body: JSON.stringify({ content: ta.value }),
          });
          if (this._data?.admin?.custom_prompt) {
            this._data.admin.custom_prompt.content = ta.value;
            this._data.admin.custom_prompt.exists = Boolean(resp?.exists);
          }
          this._setFooterStatus("Saved.");
          this.dispatchEvent(
            new CustomEvent("tb-settings-saved", {
              bubbles: true,
              detail: { scope: "prompt", data: resp },
            }),
          );
        } catch (err) {
          const msg = err instanceof Error ? err.message : "Could not save custom prompt.";
          this._setFooterStatus(msg);
          showToast(msg, { tone: "danger" });
        } finally {
          setBtnLoading(this._saveBtn, false);
        }
      };

      form.addEventListener("submit", (e) => {
        e.preventDefault();
        void submitPrompt();
      });
      this._adminPromptSubmitHandler = submitPrompt;

      promptSec.append(head, form);
      frag.append(promptSec);
    }

    // 3. Wake Hub Links & CLI Hints
    const wakeAdminUrl = safeHttpUrl(admin.wake_admin_url || "");
    const wakeFeedbackUrl = safeHttpUrl(admin.wake_feedback_url || "");
    if (wakeAdminUrl || wakeFeedbackUrl || cliHints.length > 0) {
      const adminLinksSec = document.createElement("section");
      adminLinksSec.className = "tb-settings-section";
      const h = document.createElement("h3");
      h.className = "tb-settings-heading";
      h.textContent = "Suite Administration";
      adminLinksSec.append(h);

      if (wakeAdminUrl || wakeFeedbackUrl) {
        const linksRow = document.createElement("div");
        linksRow.className = "tb-settings-actions";
        if (wakeAdminUrl) {
          const a = document.createElement("a");
          a.className = "btn btn-secondary btn-sm";
          a.href = wakeAdminUrl;
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          const s = document.createElement("span");
          s.textContent = "Manage Allowlists";
          a.append(s, tbIcon("external", "sm"));
          linksRow.append(a);
        }
        if (wakeFeedbackUrl) {
          const a = document.createElement("a");
          a.className = "btn btn-secondary btn-sm";
          a.href = wakeFeedbackUrl;
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          const s = document.createElement("span");
          s.textContent = "Feedback Inbox";
          a.append(s, tbIcon("external", "sm"));
          linksRow.append(a);
        }
        adminLinksSec.append(linksRow);
      }

      for (const hint of cliHints) {
        const cmd =
          typeof hint === "string"
            ? hint
            : hint && typeof hint === "object"
              ? String(hint.command || hint.cmd || "")
              : "";
        const label =
          hint && typeof hint === "object" ? String(hint.label || "") : "";
        if (!cmd) continue;

        const well = document.createElement("div");
        well.className = "card-well tb-settings-row tb-cli-hint";
        const copy = document.createElement("div");
        copy.className = "tb-settings-row-copy";
        if (label) {
          const lEl = document.createElement("span");
          lEl.className = "tb-settings-help muted tiny";
          lEl.textContent = label;
          copy.append(lEl);
        }
        const code = document.createElement("code");
        code.textContent = cmd;
        copy.append(code);

        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "btn-icon btn-icon-ghost";
        copyBtn.setAttribute("aria-label", `Copy ${cmd}`);
        copyBtn.append(tbIcon("copy"));
        copyBtn.addEventListener("click", async () => {
          await copyText(cmd);
          copyBtn.replaceChildren(tbIcon("check"));
          window.setTimeout(() => {
            copyBtn.replaceChildren(tbIcon("copy"));
          }, 1500);
        });

        well.append(copy, copyBtn);
        adminLinksSec.append(well);
      }

      frag.append(adminLinksSec);
    }

    panel.replaceChildren(frag);
  }
}

/** @returns {void} */
export function registerSettingsModalElement() {
  if (typeof customElements !== "undefined" && !customElements.get("tb-settings-modal")) {
    customElements.define("tb-settings-modal", TbSettingsModalElement);
  }
}

/** @type {TbSettingsModalElement | null} */
let _activeModalEl = null;
/** @type {SettingsModalOptions} */
let _activeModalOpts = {};
let _globalListenersWired = false;

/** @param {Event} e */
function _onGlobalSettingsEvent(e) {
  const customEv = /** @type {CustomEvent<{ tab?: string }>} */ (e);
  openSettingsModal({ tab: customEv.detail?.tab });
}

/** @param {KeyboardEvent} e */
function _onGlobalCommaKeydown(e) {
  if (e.key !== "," || e.ctrlKey || e.metaKey || e.altKey) return;
  const appShell = _activeModalOpts.appShell || document.getElementById("app-shell");
  if (appShell?.hidden) return;
  if (document.querySelector("dialog:modal")) return;
  if (isEditableTarget(e.target)) return;
  e.preventDefault();
  openSettingsModal();
}

/** @returns {void} */
function _ensureGlobalListeners() {
  if (_globalListenersWired || typeof document === "undefined") return;
  _globalListenersWired = true;
  document.addEventListener("tb-settings", _onGlobalSettingsEvent);
  document.addEventListener("keydown", _onGlobalCommaKeydown);
}

/**
 * Find or auto-create `<tb-settings-modal id="settings-modal">`, configure callbacks,
 * and wire document `tb-settings` + `,` shortcut listeners once.
 *
 * @param {SettingsModalOptions} [options]
 * @returns {SettingsModalController}
 */
export function initSettingsModal(options = {}) {
  registerSettingsModalElement();
  _activeModalOpts = { ..._activeModalOpts, ...options };

  let el = /** @type {TbSettingsModalElement | null} */ (
    document.querySelector("tb-settings-modal") || document.getElementById("settings-modal")
  );
  if (!el) {
    el = /** @type {TbSettingsModalElement} */ (document.createElement("tb-settings-modal"));
    el.id = "settings-modal";
    document.body.append(el);
  }
  if (typeof el.configure !== "function") {
    Object.setPrototypeOf(el, TbSettingsModalElement.prototype);
    if (!el._initialized) el.connectedCallback();
  }
  el.configure(_activeModalOpts);
  _activeModalEl = el;
  _ensureGlobalListeners();

  return {
    element: el,
    dialog: el.dialog,
    open: (opts) => el.open(opts),
    close: () => el.close(),
    setTab: (tab) => el.setTab(tab),
    refresh: () => el.refresh(),
    destroy() {
      if (_globalListenersWired && typeof document !== "undefined") {
        document.removeEventListener("tb-settings", _onGlobalSettingsEvent);
        document.removeEventListener("keydown", _onGlobalCommaKeydown);
        _globalListenersWired = false;
      }
      if (_activeModalEl === el) {
        _activeModalEl = null;
      }
    },
  };
}

/**
 * Open the unified Settings modal (auto-initializing `<tb-settings-modal>` if needed).
 *
 * @param {{ tab?: SettingsTabId | string }} [options]
 * @returns {void}
 */
export function openSettingsModal({ tab } = {}) {
  if (!_activeModalEl || !_activeModalEl.isConnected) {
    initSettingsModal(_activeModalOpts);
  }
  _activeModalEl?.open({ tab });
}

registerSettingsModalElement();
