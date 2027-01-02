import { initAdvisorDrawer, initPaneResizer } from "toolbox-ui";
import { invalidateMapSize } from "../map_view.js";
import {
  advisorPaneEl,
  advisorResizerEl,
  advisorScrimEl,
  advisorToggleCount,
  appShell,
  chatCloseBtn,
  toggleAdvisorBtn,
  workspaceLayoutEl,
} from "./dom.js";
import { state } from "./state.js";

const ADVISOR_OPEN_KEY = "travel.advisorOpen";
const ADVISOR_WIDTH_KEY = "travel.advisorWidthPx";
const MOBILE_BP = 960;

/** @type {{ isOpen: () => boolean, setOpen: (open: boolean, opts?: { persist?: boolean, restoreFocus?: boolean }) => void, toggle: () => void, destroy: () => void }} */
let advisorDrawer = {
  isOpen: () => false,
  setOpen() {},
  toggle() {},
  destroy() {},
};

let initialized = false;

export function syncChatToggleButton() {
  if (!toggleAdvisorBtn) return;
  const open = advisorDrawer.isOpen();
  toggleAdvisorBtn.setAttribute("aria-label", open ? "Close Shared Trip Chat" : "Open Shared Trip Chat");
  toggleAdvisorBtn.title = open
    ? "Close Shared Trip Chat (Ctrl/Cmd+. or A)"
    : "Shared Trip Chat (Ctrl/Cmd+. or A)";
  if (advisorToggleCount) {
    const count = Number(advisorToggleCount.dataset.count || 0);
    advisorToggleCount.hidden = count === 0 || open || !state.activeTripId;
  }
}

export function initTravelShellLayout() {
  if (initialized) return advisorDrawer;
  initialized = true;

  initPaneResizer({
    resizer: advisorResizerEl,
    container: workspaceLayoutEl,
    cssVar: "--advisor-width",
    storageKey: ADVISOR_WIDTH_KEY,
    minPx: 340,
    maxRatio: 0.68,
    minMainPx: 360,
    onResize: () => invalidateMapSize(),
  });

  advisorDrawer = initAdvisorDrawer({
    layout: workspaceLayoutEl,
    pane: advisorPaneEl,
    scrim: advisorScrimEl,
    toggleBtn: toggleAdvisorBtn,
    closeBtn: chatCloseBtn,
    appShell,
    storageKeyOpen: ADVISOR_OPEN_KEY,
    defaultOpen: false,
    breakpointPx: MOBILE_BP,
    onOpen: () => {
      if (!state.activeTripId) {
        advisorDrawer.setOpen(false, { persist: false });
        return;
      }
      syncChatToggleButton();
      invalidateMapSize();
    },
    onClose: () => {
      syncChatToggleButton();
      invalidateMapSize();
    },
  });

  // Start collapsed in Trips Hub until a trip is opened
  if (!state.activeTripId) {
    setHubLayoutMode(true);
  } else {
    syncChatToggleButton();
  }
  return advisorDrawer;
}

export function isChatOpen() {
  return advisorDrawer.isOpen();
}

export function setChatOpen(open, { persist = true, restoreFocus = false } = {}) {
  if (open && !state.activeTripId) return;
  advisorDrawer.setOpen(Boolean(open), { persist, restoreFocus });
  syncChatToggleButton();
}

export function openChatDrawer() {
  if (!state.activeTripId) return;
  const desktop = typeof window !== "undefined" ? window.innerWidth > MOBILE_BP : true;
  setChatOpen(true, { persist: desktop });
}

export function closeChatDrawerIfMobile() {
  const mobile = typeof window !== "undefined" && window.innerWidth <= MOBILE_BP;
  if (mobile && advisorDrawer.isOpen()) {
    setChatOpen(false, { persist: false, restoreFocus: false });
  }
}

export function setHubLayoutMode(isHub) {
  const hub = Boolean(isHub);
  workspaceLayoutEl?.classList.toggle("is-hub-view", hub);
  if (toggleAdvisorBtn) {
    toggleAdvisorBtn.hidden = hub;
  }
  if (hub) {
    advisorDrawer.setOpen(false, { persist: false });
  } else {
    let savedOpen = false;
    const desktop = typeof window !== "undefined" ? window.innerWidth > MOBILE_BP : true;
    if (desktop) {
      try {
        savedOpen = localStorage.getItem(ADVISOR_OPEN_KEY) === "1";
      } catch {
        savedOpen = false;
      }
    }
    advisorDrawer.setOpen(savedOpen, { persist: false });
  }
  syncChatToggleButton();
  invalidateMapSize();
}
