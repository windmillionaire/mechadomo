/* Personal Toolbox Shared UI Chassis — D6 2-Column Editorial Jewel Suite Switcher & <tb-suite-menu> */

import { tbIcon } from "./icons.js";
import { animateExit, canTransitionTopLayerExit, rafThrottle } from "./motion.js";

const HAS_NATIVE_POPOVER =
  typeof HTMLElement !== "undefined" && Object.hasOwn(HTMLElement.prototype, "popover");

function supportsPositionArea() {
  return (
    typeof CSS !== "undefined" &&
    typeof CSS.supports === "function" &&
    CSS.supports("position-area", "block-end")
  );
}

function showPopoverSafe(el, source = null) {
  if (!el) return;
  el.removeAttribute("data-closing");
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

function hidePopoverSafe(el) {
  if (!el) return;
  const finishHide = () => {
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

  if (canTransitionTopLayerExit() && HAS_NATIVE_POPOVER) {
    finishHide();
    return;
  }

  if (isPopoverOpen(el)) {
    animateExit(el, finishHide, { attr: "data-closing", timeoutMs: 220 });
  } else {
    finishHide();
  }
}

function isPopoverOpen(el) {
  if (!el) return false;
  try {
    if (HAS_NATIVE_POPOVER && el.matches(":popover-open")) return true;
  } catch {
    // ignore
  }
  return el.classList.contains(":popover-open");
}

function safeHref(raw) {
  try {
    const u = new URL(String(raw || ""), window.location.origin);
    if (u.protocol === "http:" || u.protocol === "https:") return u.href;
  } catch {
    return "";
  }
  return "";
}

/**
 * Initialize a 2-column Editorial Jewel Suite & Account popover (D6 locked).
 * Works with payloads from /api/bootstrap or legacy /api/me / /api/auth/me.
 */
export function initSuiteSwitcher({
  button,
  popover,
  onShortcuts = null,
  onLogout = null,
  extraUtilities = [],
} = {}) {
  if (!button || !popover) {
    return { render() {}, open() {}, close() {}, destroy() {} };
  }

  if (!button.style.anchorName) {
    button.style.anchorName = "--tb-suite";
  }
  if (!popover.style.positionAnchor) {
    popover.style.positionAnchor = "--tb-suite";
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

  const onToggle = (e) => {
    if (e.newState === "open") {
      popover.removeAttribute("data-closing");
      positionFallback();
    }
  };
  const onResize = rafThrottle(() => {
    if (isPopoverOpen(popover)) positionFallback();
  });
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
  const onDocClick = (e) => {
    if (HAS_NATIVE_POPOVER) return;
    if (isPopoverOpen(popover) && !popover.contains(e.target) && !button.contains(e.target)) {
      hidePopoverSafe(popover);
    }
  };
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

  function render(payload, user = null) {
    const suite = payload?.suite || payload || {};
    const apps = Array.isArray(suite.suite_apps) ? suite.suite_apps : [];
    const wakeOrigin = safeHref(suite.wake_origin || "");
    const isAdmin = Boolean(suite.is_admin || user?.is_admin || user?.role === "admin");
    const email = String(user?.email || payload?.user?.email || payload?.email || "").trim();

    const frag = document.createDocumentFragment();

    // 1. Personal Suite 2-column Editorial Jewel tile grid
    if (apps.length > 0 || wakeOrigin) {
      const sec = document.createElement("div");
      sec.className = "suite-section";

      const label = document.createElement("div");
      label.className = "suite-label";
      label.textContent = "Personal Suite";
      sec.append(label);

      if (apps.length > 0) {
        const grid = document.createElement("ul");
        grid.className = "suite-grid";

        for (const item of apps) {
          const li = document.createElement("li");
          const link = document.createElement("a");
          link.className = "suite-tile";
          const href = safeHref(item.url || "#");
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
      }

      if (wakeOrigin) {
        const hubLink = document.createElement("a");
        hubLink.className = "suite-row";
        hubLink.href = wakeOrigin;
        const hubMain = document.createElement("span");
        hubMain.className = "suite-row-main";
        const hubLabel = document.createElement("span");
        hubLabel.textContent = "Wake Hub";
        hubMain.append(hubLabel);
        hubLink.append(hubMain, tbIcon("external", "sm"));
        sec.append(hubLink);

        if (isAdmin) {
          const alLink = document.createElement("a");
          alLink.className = "suite-row";
          alLink.href = `${wakeOrigin.replace(/\/+$/, "")}/admin`;
          const alMain = document.createElement("span");
          alMain.className = "suite-row-main";
          const alLabel = document.createElement("span");
          alLabel.textContent = "Manage Allowlists";
          alMain.append(alLabel);
          alLink.append(alMain, tbIcon("external", "sm"));
          sec.append(alLink);
        }
      }

      frag.append(sec);
    }

    // 2. Utilities (extra app actions + Keyboard Shortcuts)
    const utilsSec = document.createElement("div");
    utilsSec.className = "suite-section suite-utils";

    for (const util of extraUtilities) {
      if (!util || !util.label) continue;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "suite-row";
      if (util.id) btn.id = util.id;
      const main = document.createElement("span");
      main.className = "suite-row-main";
      if (util.icon) main.append(tbIcon(util.icon, "sm"));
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
        hidePopoverSafe(popover);
        if (typeof util.onClick === "function") util.onClick();
      });
      utilsSec.append(btn);
    }

    const shortcutsBtn = document.createElement("button");
    shortcutsBtn.type = "button";
    shortcutsBtn.id = "suite-shortcuts-btn";
    shortcutsBtn.className = "suite-row";
    const scMain = document.createElement("span");
    scMain.className = "suite-row-main";
    const scLabel = document.createElement("span");
    scLabel.textContent = "Keyboard Shortcuts";
    scMain.append(tbIcon("keyboard", "sm"), scLabel);
    const kbd = document.createElement("kbd");
    kbd.textContent = "?";
    shortcutsBtn.append(scMain, kbd);
    shortcutsBtn.addEventListener("click", () => {
      hidePopoverSafe(popover);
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
    emailEl.textContent = email || "Signed in";
    acctSec.append(emailEl);

    const logoutBtn = document.createElement("button");
    logoutBtn.type = "button";
    logoutBtn.id = "suite-logout-btn";
    logoutBtn.className = "suite-row suite-logout";
    const loMain = document.createElement("span");
    loMain.className = "suite-row-main";
    const loLabel = document.createElement("span");
    loLabel.textContent = "Sign Out";
    loMain.append(tbIcon("logout", "sm"), loLabel);
    logoutBtn.append(loMain);
    logoutBtn.addEventListener("click", () => {
      hidePopoverSafe(popover);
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

const BaseElement = typeof HTMLElement !== "undefined" ? HTMLElement : class {};

/** Light-DOM Custom Element: <tb-suite-menu></tb-suite-menu> */
export class TbSuiteMenuElement extends BaseElement {
  constructor() {
    super();
    this._ctrl = null;
    this._extraUtilities = [];
  }

  connectedCallback() {
    if (this._initialized) return;
    this._initialized = true;

    const btnId = this.getAttribute("button-id") || "suite-switcher-btn";
    const popId = this.getAttribute("popover-id") || "suite-switcher-popover";

    let btn = this.querySelector(`#${CSS.escape(btnId)}`);
    if (!btn) {
      btn = document.createElement("button");
      btn.type = "button";
      btn.id = btnId;
      btn.className = "btn-icon suite-btn";
      btn.setAttribute("popovertarget", popId);
      btn.setAttribute("aria-label", "App menu and Personal Suite");
      btn.append(tbIcon("grid", "md"));
      this.append(btn);
    }

    let pop = this.querySelector(`#${CSS.escape(popId)}`);
    if (!pop) {
      pop = document.createElement("nav");
      pop.id = popId;
      pop.className = "suite-popover";
      pop.setAttribute("popover", "auto");
      pop.setAttribute("aria-label", "App menu and Personal Suite");
      this.append(pop);
    }

    this._button = btn;
    this._popover = pop;
    this._ctrl = initSuiteSwitcher({
      button: btn,
      popover: pop,
      extraUtilities: this._extraUtilities,
      onShortcuts: () => {
        this.dispatchEvent(new CustomEvent("tb-shortcuts", { bubbles: true }));
      },
      onLogout: () => {
        this.dispatchEvent(new CustomEvent("tb-logout", { bubbles: true }));
      },
    });
  }

  disconnectedCallback() {
    this._ctrl?.destroy();
  }

  setUtilities(utilities) {
    this._extraUtilities = Array.isArray(utilities) ? utilities : [];
    if (this._initialized && this._button && this._popover) {
      this._ctrl?.destroy();
      this._ctrl = initSuiteSwitcher({
        button: this._button,
        popover: this._popover,
        extraUtilities: this._extraUtilities,
        onShortcuts: () => {
          this.dispatchEvent(new CustomEvent("tb-shortcuts", { bubbles: true }));
        },
        onLogout: () => {
          this.dispatchEvent(new CustomEvent("tb-logout", { bubbles: true }));
        },
      });
    }
  }

  setSuite(payload, user = null) {
    if (!this._initialized) this.connectedCallback();
    this._ctrl?.render(payload, user);
  }

  open() {
    this._ctrl?.open();
  }

  close() {
    this._ctrl?.close();
  }
}

export function registerSuiteMenuElement() {
  if (typeof customElements !== "undefined" && !customElements.get("tb-suite-menu")) {
    customElements.define("tb-suite-menu", TbSuiteMenuElement);
  }
}

registerSuiteMenuElement();
