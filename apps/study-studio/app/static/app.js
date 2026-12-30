import { disableAutofill, initSettingsModal, initToolboxTimezone } from "toolbox-ui";
import { configureArtifactsHandlers } from "./js/artifacts.js";
import {
  bootAuthenticated,
  configureAuthHandlers,
  initShortcuts,
  showAuthView,
} from "./js/auth.js";
import {
  configureChatHandlers,
  sendPrompt,
  stopRunningTopicPoll,
} from "./js/chat.js";
import {
  els,
  wireAnchoredPopover,
  wireStudioSplitPane,
} from "./js/dom.js";
import { initEvents } from "./js/events.js";
import { hideSelectionPopover, initSelectionPopover } from "./js/markdown.js";
import { openPracticeTestDialog } from "./js/practice_tests.js";
import { initSentry, state } from "./js/state.js";
import {
  bumpSelectTopicSeq,
  initTopicDialog,
  loadInitialTopics,
  renderTopicList,
} from "./js/topics.js";
import { clearStagedFiles } from "./js/uploads.js";

// ── Boot & Acyclic Cross-Module Wiring ──────────────────────────────────

initSentry();
wireStudioSplitPane("study", 50);
wireAnchoredPopover(els.pinnedTurnsBtn, els.pinnedTurnsPopover, "pinned-pop", { alignEnd: true, maxWidth: 360 });
wireAnchoredPopover(els.newArtifactBtn, els.newArtifactPopover, "artifact-pop", { alignEnd: false, maxWidth: 300 });
initShortcuts();
initTopicDialog();
initSettingsModal({
  appShell: els.appShell,
  onSuiteSaved: (suitePrefs) => {
    state.suitePrefs = suitePrefs || null;
    initToolboxTimezone(state.suitePrefs);
  },
  onAppSaved: (resp) => {
    const lvl = resp?.values?.default_level;
    if (lvl) {
      state.defaultLevel = lvl;
      if (!state.activeTopicId && els.levelSelect) {
        els.levelSelect.value = lvl;
      }
    }
  },
});

configureAuthHandlers({
  onShowAuthView: () => {
    bumpSelectTopicSeq();
    stopRunningTopicPoll();
    hideSelectionPopover();
  },
  onAfterAuth: loadInitialTopics,
  onLogoutCleanup: () => {
    stopRunningTopicPoll();
    clearStagedFiles();
  },
});

configureArtifactsHandlers({
  onOpenPracticeTestDialog: openPracticeTestDialog,
});

configureChatHandlers({
  renderTopicList,
});

const { composerCtrl } = initEvents();
initSelectionPopover({
  sendPrompt,
  resizeComposer: () => composerCtrl?.resize(),
});

for (const node of document.querySelectorAll(
  "form:not([data-auth-form]), input:not([type='hidden']):not([type='file']):not([type='checkbox']):not([type='radio']), textarea",
)) {
  disableAutofill(node);
}

initToolboxTimezone();

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

(async () => {
  try {
    await bootAuthenticated();
  } catch {
    showAuthView();
  }
})();
