import { disableAutofill, initSettingsModal, initToolboxTimezone, showToast } from "toolbox-ui";
import { configureArtifactsHandlers, openPreview, renderArtifacts } from "./js/artifacts.js";
import {
  bootAuthenticated,
  configureAuthHandlers,
  initShortcuts,
  showAuthView,
} from "./js/auth.js";
import {
  configureChatHandlers,
  renderPinnedTrigger,
  scrollToAndHighlightTurn,
  sendPrompt,
  stopRunningTopicPoll,
} from "./js/chat.js";
import {
  els,
  setMobileView,
  wireAnchoredPopover,
  wireStudioSplitPane,
} from "./js/dom.js";
import { initEvents } from "./js/events.js";
import { hideSelectionPopover, initSelectionPopover } from "./js/markdown.js";
import { configureMistakesHandlers } from "./js/mistakes.js";
import { openPracticeTestDialog } from "./js/practice_tests.js";
import { ERROR_LOG_PATH, initSentry, state, STUDY_SHEET_PATH } from "./js/state.js";
import { configureStudySheetHandlers, renderStudySheetView } from "./js/study_sheet.js";
import {
  bumpSelectTopicSeq,
  initTopicDialog,
  initTopicNotesEditor,
  loadInitialTopics,
  renderTopicList,
} from "./js/topics.js";
import { clearStagedFiles, configureUploadsHandlers } from "./js/uploads.js";

// ── Boot & Acyclic Cross-Module Wiring ──────────────────────────────────

initSentry();
wireStudioSplitPane("study", 50);
wireAnchoredPopover(els.newArtifactBtn, els.newArtifactPopover, "artifact-pop", { alignEnd: false, maxWidth: 300 });
wireAnchoredPopover(els.topicActionsBtn, els.topicActionsMenu, "topic-actions-pop", { alignEnd: true, maxWidth: 230 });
wireAnchoredPopover(els.artifactMoreBtn, els.artifactMorePopover, "artifact-more-pop", { alignEnd: true, maxWidth: 240 });
wireAnchoredPopover(els.artifactPrintBtn, els.practicePrintPopover, "print-pop", {
  alignEnd: true,
  maxWidth: 280,
  manualTrigger: true,
});
initShortcuts();
initTopicDialog();
initTopicNotesEditor();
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

configureUploadsHandlers({
  onUploadCountChanged: renderTopicList,
});

configureMistakesHandlers({
  onSendPrompt: (prompt) => {
    void sendPrompt(prompt, { fromArtifact: true });
  },
  onOpenTestQuestion: async (testSlug, qid) => {
    const art = state.artifacts.find((a) => a.slug === testSlug);
    if (!art) return;
    state.pendingJumpQid = String(qid || "");
    const opened = await openPreview(art.path, art.title, art.updated_at);
    if (opened) setMobileView("artifact");
  },
  onOpenUpload: async (relPath, fname) => {
    const opened = await openPreview(relPath, fname);
    if (opened) setMobileView("artifact");
  },
  onSummaryChanged: () => {
    renderArtifacts();
    renderPinnedTrigger();
    if (state.activePreviewPath === STUDY_SHEET_PATH) {
      renderStudySheetView();
    }
  },
  onDrillCreated: async (res) => {
    state.artifacts = Array.isArray(res.artifacts) ? res.artifacts : state.artifacts;
    state.artifactToken = res.artifact_token || state.artifactToken;
    if (res.mistakes_summary) {
      state.mistakesSummary = res.mistakes_summary;
    }
    await openPreview(res.path, res.title || res.slug, Date.now(), { force: true });
    renderArtifacts();
    setMobileView("artifact");
    const qCount = Number(res.question_count || 0);
    showToast(
      `Ready: mistake drill (${qCount} question${qCount === 1 ? "" : "s"})`,
      { tone: "ok" },
    );
  },
});

configureStudySheetHandlers({
  onJumpToTurn: (turnId) => {
    scrollToAndHighlightTurn(turnId);
  },
  onOpenErrorLog: async () => {
    const opened = await openPreview(ERROR_LOG_PATH, "Error Log");
    if (opened) setMobileView("artifact");
  },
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
