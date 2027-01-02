/* Personal Toolbox Shared UI Chassis — D6 2-Column Editorial Jewel Suite Switcher & <tb-suite-menu> */

import { tbIcon } from "./icons.js";
import { animateExit, canTransitionTopLayerExit, rafThrottle } from "./motion.js";
import { enterSampleWorkspace, getSampleWorkspaceState } from "./sample_banner.js";
import { safeHttpUrl } from "./url.js";

/**
 * @typedef {object} SuiteApp
 * @property {string} [key]
 * @property {string} [name]
 * @property {string} [url]
 * @property {boolean} [current]
 * @property {string} [color_light]
 * @property {string} [color_dark]
 * @property {string} [accent]
 * @property {string} [accent_dark]
 */

/**
 * @typedef {object} SuiteUser
 * @property {string} [email]
 * @property {string} [role]
 * @property {boolean} [is_admin]
 */

/**
 * @typedef {object} SuitePayload
 * @property {SuitePayload} [suite]
 * @property {SuiteApp[]} [suite_apps]
 * @property {string} [wake_origin]
 * @property {boolean} [is_admin]
 * @property {SuiteUser | null} [user]
 * @property {string} [email]
 * @property {Record<string, any> | null} [sample_workspace]
 */

/**
 * @typedef {object} SuiteUtility
 * @property {string} [id]
 * @property {string} label
 * @property {string} [icon]
 * @property {string} [shortcut]
 * @property {(() => void) | null} [onClick]
 */

/**
 * @typedef {object} SuiteSwitcherOptions
 * @property {HTMLElement | null} [button]
 * @property {HTMLElement | null} [popover]
 * @property {boolean} [showSettings]
 * @property {(() => void) | null} [onSettings]
 * @property {(() => void) | null} [onShortcuts]
 * @property {(() => void) | null} [onLogout]
 * @property {SuiteUtility[]} [extraUtilities]
 */

/**
 * @typedef {object} SuiteSwitcherController
 * @property {(payload?: SuitePayload | null, user?: SuiteUser | null) => void} render
 * @property {() => void} open
 * @property {() => void} close
 * @property {() => void} destroy
 */

/**
 * @typedef {CSSStyleDeclaration & { anchorName?: string, positionAnchor?: string }} AnchoredStyle
 */

/**
 * @typedef {HTMLElement & {
 *   showPopover?: (options?: { source?: HTMLElement }) => void,
 *   hidePopover?: () => void,
 * }} PopoverCapableElement
 */

const HAS_NATIVE_POPOVER =
  typeof HTMLElement !== "undefined" && Object.hasOwn(HTMLElement.prototype, "popover");

/**
 * @returns {boolean}
 */
function supportsPositionArea() {
  return (
    typeof CSS !== "undefined" &&
    typeof CSS.supports === "function" &&
    CSS.supports("position-area", "block-end")
  );
}

/**
 * @param {PopoverCapableElement | null | undefined} el
 * @param {HTMLElement | null} [source=null]
 * @returns {void}
 */
function showPopoverSafe(el, source = null) {
  if (!el) return;
  el.removeAttribute("data-closing");
  el.removeAttribute("data-instant-close");
  if (HAS_NATIVE_POPOVER && typeof el.showPopover === "function") {
    try {
      if (!el.matches(":popover-open")) {
        if (source) {
          try {
            el.showPopover({ source });
          } catch {
            el.showPopover();
          }
        } else {
          el.showPopover();
        }
      }
      return;
    } catch {
      // fall through to class toggle
    }
  }
  el.classList.add(":popover-open");
}

/**
 * @param {PopoverCapableElement | null | undefined} el
 * @param {{ immediate?: boolean }} [opts]
 * @returns {void}
 */
function hidePopoverSafe(el, { immediate = false } = {}) {
  if (!el) return;
  const finishHide = () => {
    if (immediate) {
      el.setAttribute("data-instant-close", "true");
    }
    if (HAS_NATIVE_POPOVER && typeof el.hidePopover === "function") {
      try {
        if (el.matches(":popover-open")) el.hidePopover();
        return;
      } catch {
        // fall through to class toggle
      }
    }
    el.classList.remove(":popover-open");
  };

  if (immediate || (canTransitionTopLayerExit() && HAS_NATIVE_POPOVER)) {
    finishHide();
    return;
  }

  if (isPopoverOpen(el)) {
    animateExit(el, finishHide, { attr: "data-closing", timeoutMs: 220 });
  } else {
    finishHide();
  }
}

/**
 * @param {HTMLElement | null | undefined} el
 * @returns {boolean}
 */
function isPopoverOpen(el) {
  if (!el) return false;
  try {
    if (HAS_NATIVE_POPOVER && el.matches(":popover-open")) return true;
  } catch {
    // ignore
  }
  return el.classList.contains(":popover-open");
}

/**
 * @param {unknown} raw
 * @param {boolean} [allowRelative=false]
 * @returns {string}
 */
function safeHref(raw, allowRelative = false) {
  return safeHttpUrl(raw, { allowRelative });
}

/**
 * Initialize a 2-column Editorial Jewel Suite & Account popover (D6 locked).
 * Works with payloads from /api/bootstrap or /api/me.
 *
 * @param {SuiteSwitcherOptions} [options]
 * @returns {SuiteSwitcherController}
 */
export function initSuiteSwitcher({
  button = null,
  popover = null,
  showSettings = true,
  onSettings = null,
  onShortcuts = null,
  onLogout = null,
  extraUtilities = [],
} = {}) {
  if (!button || !popover) {
    return { render() {}, open() {}, close() {}, destroy() {} };
  }

  const btnStyle = /** @type {AnchoredStyle} */ (button.style);
  const popStyle = /** @type {AnchoredStyle} */ (popover.style);
  if (!btnStyle.anchorName) {
    btnStyle.anchorName = "--tb-suite";
  }
  if (!popStyle.positionAnchor) {
    popStyle.positionAnchor = "--tb-suite";
  }

  const positionFallback = () => {
    if (supportsPositionArea()) return;
    const rect = button.getBoundingClientRect();
    popover.style.setProperty("--suite-pop-top", `${Math.round(rect.bottom + 6)}px`);
    popover.style.setProperty(
      "--suite-pop-right",
      `${Math.max(8, Math.round(window.innerWidth - rect.right))}px`,
    );
  };

  /** @param {Event} e */
  const onToggle = (e) => {
    const toggleEv = /** @type {ToggleEvent} */ (e);
    if (toggleEv.newState === "open") {
      popover.removeAttribute("data-closing");
      popover.removeAttribute("data-instant-close");
      positionFallback();
    } else {
      popover.removeAttribute("data-instant-close");
    }
  };
  const onResize = rafThrottle(() => {
    if (isPopoverOpen(popover)) positionFallback();
  });
  /** @param {MouseEvent} e */
  const onBtnClick = (e) => {
    if (HAS_NATIVE_POPOVER) return;
    e.stopPropagation();
    if (isPopoverOpen(popover)) {
      hidePopoverSafe(popover);
    } else {
      showPopoverSafe(popover, button);
      positionFallback();
    }
  };
  /** @param {MouseEvent} e */
  const onDocClick = (e) => {
    if (HAS_NATIVE_POPOVER) return;
    const target = /** @type {Node | null} */ (e.target);
    if (isPopoverOpen(popover) && !popover.contains(target) && !button.contains(target)) {
      hidePopoverSafe(popover);
    }
  };
  /** @param {KeyboardEvent} e */
  const onDocKeydown = (e) => {
    if (!HAS_NATIVE_POPOVER && e.key === "Escape" && isPopoverOpen(popover)) {
      hidePopoverSafe(popover);
      button.focus();
    }
  };

  popover.addEventListener("toggle", onToggle);
  window.addEventListener("resize", onResize);
  if (!HAS_NATIVE_POPOVER) {
    button.addEventListener("click", onBtnClick);
    document.addEventListener("click", onDocClick);
    document.addEventListener("keydown", onDocKeydown);
  }

  /**
   * @param {SuitePayload | null} [payload]
   * @param {SuiteUser | null} [user=null]
   * @returns {void}
   */
  function render(payload, user = null) {
    if (!popover) return;
    const suite = payload?.suite || payload || {};
    const apps = Array.isArray(suite.suite_apps) ? suite.suite_apps : [];
    const email = String(user?.email || payload?.user?.email || payload?.email || "").trim();
    const sampleState =
      (payload && typeof payload.sample_workspace === "object" && payload.sample_workspace) ||
      getSampleWorkspaceState();

    const frag = document.createDocumentFragment();

    // 1. Personal Suite 2-column Editorial Jewel tile grid
    if (apps.length > 0) {
      const sec = document.createElement("div");
      sec.className = "suite-section";

      const label = document.createElement("div");
      label.className = "suite-label";
      label.textContent = "Personal Suite";
      sec.append(label);

      const grid = document.createElement("ul");
      grid.className = "suite-grid";

      for (const item of apps) {
        const li = document.createElement("li");
        const link = document.createElement("a");
        link.className = "suite-tile";
        const href = item.url && item.url !== "#" ? safeHref(item.url, true) : "";
        link.href = href || "#";
        if (item.current) link.setAttribute("aria-current", "page");

        const light = String(item.color_light || item.accent || "#5c626b").trim();
        const dark = String(item.color_dark || item.accent_dark || light).trim();
        link.style.setProperty("--tile-accent-light", light);
        link.style.setProperty("--tile-accent-dark", dark);

        const dot = document.createElement("span");
        dot.className = "suite-dot";
        dot.setAttribute("aria-hidden", "true");

        const nameSpan = document.createElement("span");
        nameSpan.textContent = String(item.name || item.key || "App");

        link.append(dot, nameSpan);
        li.append(link);
        grid.append(li);
      }
      sec.append(grid);

      frag.append(sec);
    }

    // 2. Utilities (built-in Settings row + extra app actions + Keyboard Shortcuts)
    const utilsSec = document.createElement("div");
    utilsSec.className = "suite-section suite-utils";

    const hasCustomSettings = extraUtilities.some((u) => u && u.id === "suite-settings-btn");
    if (showSettings && !hasCustomSettings) {
      const settingsBtn = document.createElement("button");
      settingsBtn.type = "button";
      settingsBtn.id = "suite-settings-btn";
      settingsBtn.className = "suite-row";
      const stMain = document.createElement("span");
      stMain.className = "suite-row-main";
      const stLabel = document.createElement("span");
      stLabel.textContent = "Settings";
      stMain.append(tbIcon("settings", "md"), stLabel);
      const stKbd = document.createElement("kbd");
      stKbd.textContent = ",";
      settingsBtn.append(stMain, stKbd);
      settingsBtn.addEventListener("click", () => {
        hidePopoverSafe(popover, { immediate: true });
        if (typeof onSettings === "function") {
          onSettings();
        } else {
          popover.dispatchEvent(new CustomEvent("tb-settings", { bubbles: true }));
        }
      });
      utilsSec.append(settingsBtn);
    }

    for (const util of extraUtilities) {
      if (!util || !util.label) continue;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "suite-row";
      if (util.id) btn.id = util.id;
      const main = document.createElement("span");
      main.className = "suite-row-main";
      if (util.icon) main.append(tbIcon(util.icon, "md"));
      const txt = document.createElement("span");
      txt.textContent = util.label;
      main.append(txt);
      btn.append(main);
      if (util.shortcut) {
        const kbd = document.createElement("kbd");
        kbd.textContent = util.shortcut;
        btn.append(kbd);
      }
      btn.addEventListener("click", () => {
        hidePopoverSafe(popover, { immediate: true });
        if (typeof util.onClick === "function") util.onClick();
      });
      utilsSec.append(btn);
    }

    if (sampleState?.can_enter && !sampleState?.active) {
      const sampleBtn = document.createElement("button");
      sampleBtn.type = "button";
      sampleBtn.id = "suite-sample-enter-btn";
      sampleBtn.className = "suite-row";
      const smMain = document.createElement("span");
      smMain.className = "suite-row-main";
      const smLabel = document.createElement("span");
      smLabel.textContent = "Open Sample Workspace";
      smMain.append(tbIcon("flask", "md"), smLabel);
      sampleBtn.append(smMain);
      sampleBtn.addEventListener("click", () => {
        hidePopoverSafe(popover, { immediate: true });
        void enterSampleWorkspace({
          role: "member",
          scenario: String(sampleState.default_scenario || ""),
        });
      });
      utilsSec.append(sampleBtn);
    }

    const shortcutsBtn = document.createElement("button");
    shortcutsBtn.type = "button";
    shortcutsBtn.id = "suite-shortcuts-btn";
    shortcutsBtn.className = "suite-row";
    const scMain = document.createElement("span");
    scMain.className = "suite-row-main";
    const scLabel = document.createElement("span");
    scLabel.textContent = "Keyboard Shortcuts";
    scMain.append(tbIcon("keyboard", "md"), scLabel);
    const kbd = document.createElement("kbd");
    kbd.textContent = "?";
    shortcutsBtn.append(scMain, kbd);
    shortcutsBtn.addEventListener("click", () => {
      hidePopoverSafe(popover, { immediate: true });
      if (typeof onShortcuts === "function") onShortcuts();
    });
    utilsSec.append(shortcutsBtn);
    frag.append(utilsSec);

    // 3. Account & Sign Out (always visible on desktop and mobile)
    const acctSec = document.createElement("div");
    acctSec.className = "suite-section suite-account";

    const emailEl = document.createElement("span");
    emailEl.id = "suite-account-user";
    emailEl.className = "suite-email";
    if (sampleState?.active) {
      const simRole = String(sampleState.role || user?.role || "member");
      emailEl.textContent = `Sample workspace (${simRole})`;
    } else {
      emailEl.textContent = email || "Signed in";
    }
    acctSec.append(emailEl);

    const logoutBtn = document.createElement("button");
    logoutBtn.type = "button";
    logoutBtn.id = "suite-logout-btn";
    logoutBtn.className = "suite-row suite-logout";
    const loMain = document.createElement("span");
    loMain.className = "suite-row-main";
    const loLabel = document.createElement("span");
    loLabel.textContent = "Sign Out";
    loMain.append(tbIcon("logout", "md"), loLabel);
    logoutBtn.append(loMain);
    logoutBtn.addEventListener("click", () => {
      hidePopoverSafe(popover, { immediate: true });
      if (typeof onLogout === "function") onLogout();
    });
    acctSec.append(logoutBtn);
    frag.append(acctSec);

    popover.replaceChildren(frag);
  }

  return {
    render,
    open() {
      showPopoverSafe(popover, button);
      positionFallback();
    },
    close() {
      hidePopoverSafe(popover);
    },
    destroy() {
      onResize.cancel();
      popover.removeEventListener("toggle", onToggle);
      window.removeEventListener("resize", onResize);
      if (!HAS_NATIVE_POPOVER) {
        button.removeEventListener("click", onBtnClick);
        document.removeEventListener("click", onDocClick);
        document.removeEventListener("keydown", onDocKeydown);
      }
    },
  };
}

const BaseElement = /** @type {typeof HTMLElement} */ (
  typeof HTMLElement !== "undefined" ? HTMLElement : class {}
);

/** Light-DOM Custom Element: <tb-suite-menu></tb-suite-menu> */
export class TbSuiteMenuElement extends BaseElement {
  static get observedAttributes() {
    return ["no-settings"];
  }

  constructor() {
    super();
    /** @type {boolean} */
    this._initialized = false;
    /** @type {SuiteSwitcherController | null} */
    this._ctrl = null;
    /** @type {SuiteUtility[]} */
    this._extraUtilities = [];
    /** @type {HTMLElement | null} */
    this._button = null;
    /** @type {HTMLElement | null} */
    this._popover = null;
    /** @type {SuitePayload | null} */
    this._lastPayload = null;
    /** @type {SuiteUser | null} */
    this._lastUser = null;
    /** @type {boolean} */
    this._hasRendered = false;
  }

  /** @returns {void} */
  _mountController() {
    if (!this._button || !this._popover) return;
    this._ctrl?.destroy();
    this._ctrl = initSuiteSwitcher({
      button: this._button,
      popover: this._popover,
      showSettings: !this.hasAttribute("no-settings"),
      extraUtilities: this._extraUtilities,
      onSettings: () => {
        this.dispatchEvent(new CustomEvent("tb-settings", { bubbles: true }));
      },
      onShortcuts: () => {
        this.dispatchEvent(new CustomEvent("tb-shortcuts", { bubbles: true }));
      },
      onLogout: () => {
        this.dispatchEvent(new CustomEvent("tb-logout", { bubbles: true }));
      },
    });
  }

  connectedCallback() {
    if (this._initialized) {
      if (!this._ctrl && this._button && this._popover) {
        this._mountController();
        if (this._hasRendered) {
          this._ctrl?.render(this._lastPayload, this._lastUser);
        }
      }
      return;
    }
    this._initialized = true;

    const btnId = this.getAttribute("button-id") || "suite-switcher-btn";
    const popId = this.getAttribute("popover-id") || "suite-switcher-popover";

    let btn = /** @type {HTMLElement | null} */ (this.querySelector(`#${CSS.escape(btnId)}`));
    if (!btn) {
      const createdBtn = document.createElement("button");
      createdBtn.type = "button";
      createdBtn.id = btnId;
      createdBtn.className = "btn-icon suite-btn";
      createdBtn.setAttribute("popovertarget", popId);
      createdBtn.setAttribute("aria-label", "App menu and Personal Suite");
      createdBtn.append(tbIcon("grid", "md"));
      this.append(createdBtn);
      btn = createdBtn;
    }

    let pop = /** @type {HTMLElement | null} */ (this.querySelector(`#${CSS.escape(popId)}`));
    if (!pop) {
      const createdPop = document.createElement("nav");
      createdPop.id = popId;
      createdPop.className = "suite-popover";
      createdPop.setAttribute("popover", "auto");
      createdPop.setAttribute("aria-label", "App menu and Personal Suite");
      this.append(createdPop);
      pop = createdPop;
    }

    this._button = btn;
    this._popover = pop;
    this._mountController();
    if (this._hasRendered) {
      this._ctrl?.render(this._lastPayload, this._lastUser);
    }
  }

  disconnectedCallback() {
    this._ctrl?.destroy();
    this._ctrl = null;
  }

  /**
   * @param {string} _name
   * @param {string | null} oldVal
   * @param {string | null} newVal
   * @returns {void}
   */
  attributeChangedCallback(_name, oldVal, newVal) {
    if (oldVal === newVal || !this._initialized) return;
    this._mountController();
    if (this._hasRendered) {
      this._ctrl?.render(this._lastPayload, this._lastUser);
    }
  }

  /**
   * @param {SuiteUtility[]} utilities
   * @returns {void}
   */
  setUtilities(utilities) {
    this._extraUtilities = Array.isArray(utilities) ? utilities : [];
    if (this._initialized && this._button && this._popover) {
      this._mountController();
      if (this._hasRendered) {
        this._ctrl?.render(this._lastPayload, this._lastUser);
      }
    }
  }

  /**
   * @param {SuitePayload | null} payload
   * @param {SuiteUser | null} [user=null]
   * @returns {void}
   */
  setSuite(payload, user = null) {
    this._lastPayload = payload;
    this._lastUser = user;
    this._hasRendered = true;
    if (!this._initialized) this.connectedCallback();
    this._ctrl?.render(payload, user);
  }

  /** @returns {void} */
  open() {
    this._ctrl?.open();
  }

  /** @returns {void} */
  close() {
    this._ctrl?.close();
  }
}

/** @returns {void} */
export function registerSuiteMenuElement() {
  if (typeof customElements !== "undefined" && !customElements.get("tb-suite-menu")) {
    customElements.define("tb-suite-menu", TbSuiteMenuElement);
  }
}

registerSuiteMenuElement();
