import { initPaneResizer, swapPanel } from "toolbox-ui";
import { invalidateMapSize } from "../map_view.js";
import {
  appShell,
  boardExpandBtn,
  sidebar,
  sidebarScrim,
  sidebarToggleBtn,
  studioSplitEl,
  workspaceEl,
} from "./dom.js";
import { EXPANDED_STORAGE_KEY } from "./state.js";

/** @type {{ setSidebarOpen: (open: boolean, opts?: { persist?: boolean }) => void, closeDrawer: () => void, applyPct: (v: number) => void }} */
let studioSplit = {
  setSidebarOpen() {},
  closeDrawer() {},
  applyPct() {},
};

// ── Flexible Group B Studio Split-Pane & Mobile Navigation ──────────────

export function initStudioSplit(appPrefix = "travel", defaultChatPct = 42) {
  const ws = workspaceEl;
  const splitContainer = studioSplitEl || ws;
  const resizer = document.getElementById("pane-resizer");
  const toggleBtn = sidebarToggleBtn;
  const scrim = sidebarScrim;
  if (!ws) {
    studioSplit = { setSidebarOpen() {}, closeDrawer() {}, applyPct() {} };
    return studioSplit;
  }
  if (appShell) appShell.dataset.mobileView = ws.dataset.mobileView || "board";

  const SIDEBAR_KEY = `${appPrefix}.sidebarCollapsed`;
  const PCT_KEY = `${appPrefix}.chatPanePct`;
  const TABLET_BP = 1180;
  const MOBILE_BP = 820;
  const MIN_PCT = 32;
  const MAX_PCT = 68;
  const isTablet = () => window.innerWidth <= TABLET_BP;
  const isMobileFilesView = () => window.innerWidth <= MOBILE_BP && ws.dataset.mobileView === "files";

  const resizerCtrl = initPaneResizer({
    resizer,
    container: splitContainer,
    cssVar: "--chat-pane-pct",
    storageKey: PCT_KEY,
    mode: "percent",
    minPct: MIN_PCT,
    maxPct: MAX_PCT,
    defaultPct: defaultChatPct,
    onResize: () => invalidateMapSize(),
  });

  const setSidebarOpen = (open, { persist = true } = {}) => {
    const next = Boolean(open);
    if (isMobileFilesView()) {
      ws.classList.remove("drawer-open");
      if (scrim) scrim.hidden = true;
      toggleBtn?.setAttribute("aria-expanded", "false");
      return;
    }
    if (next && appShell.classList.contains("board-expanded") && window.innerWidth > MOBILE_BP) {
      setBoardExpanded(false);
    }
    if (isTablet()) {
      ws.classList.toggle("drawer-open", next);
      if (scrim) scrim.hidden = !next;
    } else {
      ws.classList.remove("drawer-open");
      ws.classList.toggle("sidebar-collapsed", !next);
      if (scrim) scrim.hidden = true;
      if (persist) {
        try {
          localStorage.setItem(SIDEBAR_KEY, next ? "0" : "1");
        } catch {
          // ignore
        }
      }
    }
    toggleBtn?.setAttribute("aria-expanded", next ? "true" : "false");
    invalidateMapSize();
  };

  const closeDrawerImpl = () => {
    if (isTablet()) setSidebarOpen(false, { persist: false });
  };

  // Restore saved sidebar preference
  try {
    const collapsed = localStorage.getItem(SIDEBAR_KEY) === "1";
    setSidebarOpen(isTablet() ? false : !collapsed, { persist: false });
  } catch {
    setSidebarOpen(!isTablet(), { persist: false });
  }

  toggleBtn?.addEventListener("click", () => {
    if (isMobileFilesView()) return;
    if (appShell.classList.contains("board-expanded") && window.innerWidth > MOBILE_BP) {
      setBoardExpanded(false);
      setSidebarOpen(true);
      return;
    }
    const openNow = isTablet()
      ? ws.classList.contains("drawer-open")
      : !ws.classList.contains("sidebar-collapsed");
    setSidebarOpen(!openNow);
  });
  scrim?.addEventListener("click", () => setSidebarOpen(false, { persist: false }));

  document.addEventListener("keydown", (e) => {
    if (appShell.hidden || document.querySelector("dialog:modal, dialog[open]")) return;
    if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "b") {
      e.preventDefault();
      if (isMobileFilesView()) return;
      if (appShell.classList.contains("board-expanded") && window.innerWidth > MOBILE_BP) {
        setBoardExpanded(false);
        setSidebarOpen(true);
        return;
      }
      const openNow = isTablet()
        ? ws.classList.contains("drawer-open")
        : !ws.classList.contains("sidebar-collapsed");
      setSidebarOpen(!openNow);
    } else if (e.key === "Escape" && isTablet() && ws.classList.contains("drawer-open")) {
      setSidebarOpen(false, { persist: false });
      toggleBtn?.focus();
    }
  });

  window.addEventListener("resize", () => {
    if (!isTablet()) {
      if (scrim) scrim.hidden = true;
      ws.classList.remove("drawer-open");
      const collapsed = ws.classList.contains("sidebar-collapsed");
      toggleBtn?.setAttribute("aria-expanded", collapsed ? "false" : "true");
    } else if (isMobileFilesView()) {
      ws.classList.remove("drawer-open");
      if (scrim) scrim.hidden = true;
      toggleBtn?.setAttribute("aria-expanded", "false");
    } else {
      const openNow = ws.classList.contains("drawer-open");
      if (scrim) scrim.hidden = !openNow;
      toggleBtn?.setAttribute("aria-expanded", openNow ? "true" : "false");
    }
    invalidateMapSize();
  }, { passive: true });

  studioSplit = {
    setSidebarOpen,
    closeDrawer: closeDrawerImpl,
    applyPct: (v) => {
      resizerCtrl.setValue(v);
    },
  };
  return studioSplit;
}

export function closeDrawer() {
  studioSplit.closeDrawer();
}

export function setMobilePanel(panel) {
  closeDrawer();
  const changed = workspaceEl.dataset.mobileView !== panel;
  const apply = () => {
    workspaceEl.dataset.mobileView = panel;
    if (appShell) appShell.dataset.mobileView = panel;
    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".mobile-tabs .tab-btn"))) {
      const active = btn.dataset.mobilePanel === panel;
      btn.classList.toggle("active", active);
      if (active) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    }
  };
  if (changed && window.innerWidth <= 820) {
    const targetPane =
      panel === "files"
        ? sidebar
        : panel === "chat"
          ? workspaceEl.querySelector(".chat-pane")
          : workspaceEl.querySelector(".board-pane");
    targetPane?.removeAttribute("data-tb-reveal");
    swapPanel(workspaceEl, apply, { revealSelector: ".tb-panel-swap" });
    if (targetPane && !targetPane.hasAttribute("data-tb-reveal")) {
      const cleanup = () => targetPane.removeAttribute("data-tb-reveal");
      targetPane.addEventListener("animationend", cleanup, { once: true });
      targetPane.addEventListener("animationcancel", cleanup, { once: true });
      targetPane.setAttribute("data-tb-reveal", "");
    }
  } else {
    apply();
  }
  if (panel === "board") {
    invalidateMapSize();
  }
}

export function setBoardExpanded(expanded, { persist = true } = {}) {
  const next = Boolean(expanded);
  appShell.classList.toggle("board-expanded", next);
  boardExpandBtn.textContent = next ? "Split view" : "Expand";
  boardExpandBtn.setAttribute("aria-pressed", String(next));
  if (persist) {
    try {
      localStorage.setItem(EXPANDED_STORAGE_KEY, next ? "1" : "0");
    } catch {
      // ignore
    }
  }
  invalidateMapSize();
}
