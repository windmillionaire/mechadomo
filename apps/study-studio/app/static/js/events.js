import {
  closeDialog,
  focusIfFinePointer,
  initChatComposer,
  openDialog,
  showToast,
} from "toolbox-ui";
import { api, syncTimezoneCookie } from "./api.js";
import {
  confirmLeavePracticeTestIfNeeded,
  isTrustedArtifactMessage,
  loadArtifactFrameUrl,
  openPreview,
  postToArtifactFrame,
  renderArtifactPickerDialog,
  syncArtifactMobileHeader,
  syncUploadPreviewActions,
} from "./artifacts.js";
import { sendPrompt } from "./chat.js";
import {
  closePopover,
  els,
  getActiveTutorMode,
  previewUrl,
  setArtifactExpanded,
  setArtifactPaneCollapsed,
  setDrawerOpen,
  setMobileView,
  syncEffortVisibility,
  syncTopicTuneSummary,
  syncTutorModeControls,
  toggleAnchoredPopover,
} from "./dom.js";
import { loadTopicMistakes } from "./mistakes.js";
import {
  generatePracticeTest,
  openPracticeTestDialog,
  retakePracticeTest,
  submitPracticeTestFromIframe,
} from "./practice_tests.js";
import {
  clearSavedTestDraft,
  ERROR_LOG_PATH,
  getActivePracticeTestSlug,
  isImageFilename,
  isTypingTarget,
  loadSavedTestDraft,
  readHashState,
  saveTestDraft,
  state,
  STUDY_SHEET_PATH,
  syncUrlHash,
} from "./state.js";
import { printCornellStudySheet } from "./study_sheet.js";
import {
  deleteTopicById,
  ensureActiveTopicForComposer,
  openTopicDialog,
  renderTopicList,
  scheduleFullTextSearch,
  selectTopic,
} from "./topics.js";
import { renderPendingAttachments, uploadFileList } from "./uploads.js";

const ATTACHMENT_QUICK_PROMPTS = {
  explain: "Explain the attached material step by step, clarify any tricky concepts, and highlight what I should focus on.",
  review: "Review my attached work carefully. Point out any mistakes, diagnose why they happened, and walk me through the clean solution.",
};

const ARTIFACT_CREATE_PROMPTS = {
  "formula-sheet": "Build a clean, compact, printable Formula & Cheat Sheet artifact for this topic organizing the essential equations, definitions, identities, edge cases, and common pitfalls with rendered LaTeX math.",
  flashcards: "Build an interactive spaced-repetition flashcards artifact for this topic covering the key definitions, formulas, and common pitfalls from our discussion and uploaded materials.",
  "study-guide": "Build a clean, printable interactive study guide artifact for this topic with structured summaries, worked examples, and quick self-check questions.",
  visualizer: "Build an interactive concept visualizer / formula explorer artifact for this topic with intuitive controls so I can experiment with how the concepts behave.",
};

const HINT_LADDER_PROMPTS = {
  nudge: "Give me a small nudge for the very next step only — do not reveal the final answer.",
  twin: "Show me a complete worked twin problem with different numbers using the same method, so I can apply the pattern to solve my own problem.",
  reveal: "Reveal the complete worked solution and verified final answer for this problem step by step.",
};

export function initEvents() {
  // Keyboard `/` focus shortcut
  document.addEventListener("keydown", (e) => {
    if (els.appShell.hidden) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (isTypingTarget(e.target)) return;
    if (document.querySelector("dialog:modal, dialog[open]")) return;

    if (e.key === "/") {
      e.preventDefault();
      const inSidebar = Boolean(document.activeElement?.closest?.("#sidebar"));
      if (inSidebar && els.topicSearchInput && !els.workspace.classList.contains("sidebar-collapsed")) {
        els.topicSearchInput.focus();
        els.topicSearchInput.select();
      } else if (els.promptInput && !els.composer.hidden) {
        els.promptInput.focus();
      } else if (els.topicSearchInput) {
        els.topicSearchInput.focus();
      }
    }
  });

  // Topic search & pinned export
  els.topicSearchInput?.addEventListener("input", () => {
    state.topicSearchQuery = els.topicSearchInput.value || "";
    renderTopicList();
    scheduleFullTextSearch(state.topicSearchQuery);
  });

  els.openStudySheetBtn?.addEventListener("click", async () => {
    if (!state.activeTopicId) return;
    closePopover(els.pinnedTurnsPopover);
    const opened = await openPreview(STUDY_SHEET_PATH, "Pinned Study Sheet");
    if (opened) setMobileView("artifact");
  });

  els.exportPinnedBtn?.addEventListener("click", () => {
    if (!state.activeTopicId) return;
    closePopover(els.pinnedTurnsPopover);
    window.location.href = `/api/topics/${encodeURIComponent(state.activeTopicId)}/export?format=md&pinned_only=1`;
  });

  // Topic & practice test dialog triggers
  els.newTopicBtn.addEventListener("click", () => openTopicDialog("create"));
  els.newTestBtn.addEventListener("click", () => openPracticeTestDialog(""));
  els.practiceTestDialog.addEventListener("close", async () => {
    const action = els.practiceTestDialog.returnValue;
    els.practiceTestDialog.returnValue = "";
    if (action !== "generate") return;
    await generatePracticeTest({
      questionCount: Number(els.testCountSelect.value) || 5,
      difficulty: els.testDifficultySelect.value || "match",
      questionMix: els.testMixSelect.value || "mixed",
      focus: els.testFocusInput.value.trim(),
    });
  });
  els.mobileNewTopicBtn.addEventListener("click", () => {
    setDrawerOpen(false);
    openTopicDialog("create");
  });
  els.emptyNewTopicBtn.addEventListener("click", () => openTopicDialog("create"));
  els.renameTopicBtn.addEventListener("click", () => {
    closePopover(els.topicActionsMenu);
    setDrawerOpen(false);
    openTopicDialog("rename");
  });
  els.deleteTopicBtn.addEventListener("click", async () => {
    closePopover(els.topicActionsMenu);
    setDrawerOpen(false);
    await deleteTopicById(state.activeTopicId, state.activeTopic?.title);
  });

  // Mobile Topic Tune sheet (Model, Level, Effort)
  els.topicTuneBtn?.addEventListener("click", () => {
    syncTopicTuneSummary();
    openDialog(els.topicTuneDialog);
  });
  els.topicTuneClose?.addEventListener("click", () => closeDialog(els.topicTuneDialog));
  els.mobileModelSelect?.addEventListener("change", () => {
    els.modelSelect.value = els.mobileModelSelect.value;
    els.modelSelect.dispatchEvent(new Event("change"));
  });
  els.mobileLevelSelect?.addEventListener("change", () => {
    els.levelSelect.value = els.mobileLevelSelect.value;
    els.levelSelect.dispatchEvent(new Event("change"));
  });
  els.mobileEffortSelect?.addEventListener("change", () => {
    els.effortSelect.value = els.mobileEffortSelect.value;
    els.effortSelect.dispatchEvent(new Event("change"));
  });

  // Mobile Study Tool Switcher sheet & overflow menu
  els.artifactSwitcherBtn?.addEventListener("click", () => {
    renderArtifactPickerDialog();
    openDialog(els.artifactPickerDialog);
  });
  els.artifactPickerClose?.addEventListener("click", () => closeDialog(els.artifactPickerDialog));
  els.artifactMoreAttach?.addEventListener("click", () => {
    closePopover(els.artifactMorePopover);
    els.artifactAttachBtn?.click();
  });
  els.artifactMoreDownload?.addEventListener("click", () => {
    closePopover(els.artifactMorePopover);
  });
  els.artifactMorePrint?.addEventListener("click", () => {
    closePopover(els.artifactMorePopover);
    els.artifactPrintBtn?.click();
  });
  els.artifactMoreExportPinned?.addEventListener("click", () => {
    closePopover(els.artifactMorePopover);
    if (!state.activeTopicId) return;
    window.location.href = `/api/topics/${encodeURIComponent(state.activeTopicId)}/export?format=md&pinned_only=1`;
  });
  els.artifactMoreReload?.addEventListener("click", () => {
    closePopover(els.artifactMorePopover);
    els.artifactReloadBtn?.click();
  });

  // Topic bar controls (model, level, effort)
  els.modelSelect.addEventListener("change", async () => {
    syncEffortVisibility();
    if (!state.activeTopicId) return;
    try {
      await api(`/api/topics/${state.activeTopicId}`, {
        method: "PATCH",
        body: JSON.stringify({ model: els.modelSelect.value }),
      });
    } catch (err) {
      showToast(err.message || "Failed to update model.");
    }
  });

  els.levelSelect.addEventListener("change", async () => {
    const level = els.levelSelect.value;
    state.defaultLevel = level;
    syncTopicTuneSummary();
    if (!state.activeTopicId) return;
    try {
      const res = await api(`/api/topics/${state.activeTopicId}`, {
        method: "PATCH",
        body: JSON.stringify({ level }),
      });
      state.activeTopic = res.topic;
      const listed = state.topics.find((t) => t.id === res.topic.id);
      if (listed) listed.level = res.topic.level;
      renderTopicList();
      const label = els.levelSelect.selectedOptions[0]?.textContent || level;
      showToast(`Level set to ${label}`);
    } catch (err) {
      showToast(err.message || "Failed to update level.");
    }
  });

  els.effortSelect.addEventListener("change", async () => {
    syncTopicTuneSummary();
    if (!state.activeTopicId) return;
    try {
      await api(`/api/topics/${state.activeTopicId}`, {
        method: "PATCH",
        body: JSON.stringify({ effort: els.effortSelect.value }),
      });
    } catch (err) {
      showToast(err.message || "Failed to update effort.");
    }
  });

  for (const modeBtn of /** @type {NodeListOf<HTMLButtonElement>} */ (document.querySelectorAll("[data-tutor-mode]"))) {
    modeBtn.addEventListener("click", async () => {
      const nextMode = modeBtn.dataset.tutorMode === "coach" ? "coach" : "explain";
      const prevMode = getActiveTutorMode();
      if (nextMode === prevMode) return;
      state.defaultTutorMode = nextMode;
      if (!state.activeTopicId) {
        syncTutorModeControls();
        return;
      }
      if (state.activeTopic) {
        state.activeTopic.tutor_mode = nextMode;
      }
      syncTutorModeControls();
      try {
        const res = await api(`/api/topics/${state.activeTopicId}`, {
          method: "PATCH",
          body: JSON.stringify({ tutor_mode: nextMode }),
        });
        state.activeTopic = res.topic;
        syncTutorModeControls();
        showToast(
          nextMode === "coach"
            ? "Coach mode — guides one step at a time"
            : "Explain mode — direct worked steps",
          { durationMs: 2600 },
        );
      } catch (err) {
        if (state.activeTopic) state.activeTopic.tutor_mode = prevMode;
        state.defaultTutorMode = prevMode;
        syncTutorModeControls();
        showToast(err.message || "Failed to update tutor mode.", { tone: "danger" });
      }
    });
  }

  // Composer focus scroll, submission, paste, and quick actions
  els.promptInput.addEventListener("focus", () => {
    const scroller = els.chatScroll;
    if (!scroller) return;
    const distFromBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight;
    if (distFromBottom > 120) return;
    setTimeout(() => {
      const stillNear = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight <= 240;
      if (stillNear) scroller.scrollTop = scroller.scrollHeight;
    }, 150);
  });

  let composerCtrl = null;
  async function submitComposerPrompt() {
    const rawText = els.promptInput.value.trim();
    const hasAttachments = state.pendingAttachments.length > 0 || state.stagedFiles.length > 0;
    if (!rawText && !hasAttachments) return;
    if (state.streaming || state.bgRunning || state.creatingTopic) {
      if (!state.creatingTopic) showToast("Wait for the current response to finish first.");
      return;
    }

    const effectiveText = rawText || "Review the attached material and explain the key concepts.";
    els.promptInput.value = "";
    composerCtrl.resize();

    if (!state.activeTopicId) {
      try {
        await ensureActiveTopicForComposer({ promptText: rawText });
      } catch (err) {
        els.promptInput.value = rawText;
        composerCtrl.resize();
        showToast(err.message || "Could not create topic or upload files.", { tone: "danger" });
        return;
      }
    }
    await sendPrompt(effectiveText);
  }

  composerCtrl = initChatComposer({
    textarea: els.promptInput,
    form: els.composer,
    onSubmit: () => { submitComposerPrompt(); },
    onPasteFiles: async (files) => {
      await uploadFileList(files);
    },
    onTablePaste: (mdTable) => {
      const start = els.promptInput.selectionStart ?? els.promptInput.value.length;
      const end = els.promptInput.selectionEnd ?? els.promptInput.value.length;
      const before = els.promptInput.value.slice(0, start);
      const prefix = start > 0 && !before.endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${mdTable}\n`;
      els.promptInput.value = before + insert + els.promptInput.value.slice(end);
      const pos = start + insert.length;
      els.promptInput.selectionStart = els.promptInput.selectionEnd = pos;
      composerCtrl.resize();
      showToast("Formatted pasted table as Markdown", { tone: "ok", durationMs: 2600 });
    },
  });

  for (const rungBtn of /** @type {NodeListOf<HTMLButtonElement>} */ (document.querySelectorAll("[data-hint-rung]"))) {
    rungBtn.addEventListener("click", async () => {
      if (state.streaming || state.bgRunning || state.creatingTopic) {
        if (!state.creatingTopic) showToast("Wait for the current response to finish first.");
        return;
      }
      const rung = rungBtn.dataset.hintRung;
      if (rung === "check") {
        if (!els.promptInput.value.trim()) {
          els.promptInput.value = "My next step: ";
        }
        composerCtrl.resize();
        els.promptInput.focus();
        const end = els.promptInput.value.length;
        els.promptInput.selectionStart = els.promptInput.selectionEnd = end;
        return;
      }
      const prompt = HINT_LADDER_PROMPTS[rung];
      if (prompt) {
        await sendPrompt(prompt);
      }
    });
  }

  for (const actionChip of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-attach-action]"))) {
    actionChip.addEventListener("click", async () => {
      if (state.streaming || state.bgRunning || state.creatingTopic) {
        if (!state.creatingTopic) showToast("Wait for the current response to finish first.");
        return;
      }
      const action = actionChip.dataset.attachAction;
      const names = [
        ...state.stagedFiles.map((s) => s.name),
        ...state.pendingAttachments,
      ];
      try {
        if (!state.activeTopicId) {
          await ensureActiveTopicForComposer({
            promptText: "",
            filenames: names,
          });
        }
      } catch (err) {
        showToast(err.message || "Could not create topic or upload files.", { tone: "danger" });
        return;
      }

      if (action === "practice-test") {
        const attachedNames = [...state.pendingAttachments];
        const focus = attachedNames.length
          ? `Based on uploaded material: ${attachedNames.slice(0, 3).join(", ")}`
          : "";
        openPracticeTestDialog(focus);
        return;
      }
      const prompt = ATTACHMENT_QUICK_PROMPTS[action];
      if (prompt) {
        await sendPrompt(prompt);
      }
    });
  }

  // Stop & upload triggers + drag-and-drop
  els.stopBtn.addEventListener("click", async () => {
    if (!state.activeTopicId) return;
    try {
      await api(`/api/topics/${state.activeTopicId}/cancel`, { method: "POST" });
      if (state.bgRunning) {
        showToast("Stopping background turn…");
      }
    } catch (err) {
      showToast(err.message || "Failed to stop turn.");
    }
  });

  els.cameraBtn.addEventListener("click", () => els.cameraInput.click());
  els.attachBtn.addEventListener("click", () => els.fileInput.click());
  els.sidebarUploadBtn.addEventListener("click", () => els.fileInput.click());

  els.cameraInput.addEventListener("change", async () => {
    await uploadFileList(els.cameraInput.files);
    els.cameraInput.value = "";
  });

  els.fileInput.addEventListener("change", async () => {
    await uploadFileList(els.fileInput.files);
    els.fileInput.value = "";
  });

  let composerDragDepth = 0;
  const dropTarget = els.chatPane || els.composer;
  if (dropTarget) {
    dropTarget.addEventListener("dragenter", (e) => {
      if (!e.dataTransfer?.types?.includes("Files")) return;
      e.preventDefault();
      composerDragDepth += 1;
      els.composer.classList.add("drag-over");
    });
    dropTarget.addEventListener("dragover", (e) => {
      if (!e.dataTransfer?.types?.includes("Files")) return;
      e.preventDefault();
      els.composer.classList.add("drag-over");
    });
    dropTarget.addEventListener("dragleave", (e) => {
      if (!e.dataTransfer?.types?.includes("Files")) return;
      composerDragDepth = Math.max(0, composerDragDepth - 1);
      if (composerDragDepth === 0) {
        els.composer.classList.remove("drag-over");
      }
    });
    dropTarget.addEventListener("drop", async (e) => {
      if (!e.dataTransfer?.files?.length) return;
      e.preventDefault();
      composerDragDepth = 0;
      els.composer.classList.remove("drag-over");
      await uploadFileList(e.dataTransfer.files);
    });
  }

  // Starter cards
  for (const card of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".starter-card"))) {
    card.addEventListener("click", () => {
      els.promptInput.value = card.dataset.prompt || "";
      focusIfFinePointer(els.promptInput);
    });
  }

  // Artifact pane controls & topic export/print
  els.artifactExpandBtn.addEventListener("click", () => {
    const next = !els.appShell.classList.contains("artifact-expanded");
    setArtifactExpanded(next);
  });

  els.openStudyToolsBtn?.addEventListener("click", () => {
    setArtifactPaneCollapsed(false);
  });

  els.artifactCollapseBtn?.addEventListener("click", () => {
    setArtifactExpanded(false);
    setArtifactPaneCollapsed(true);
  });

  els.exportTopicBtn?.addEventListener("click", () => {
    if (!state.activeTopicId) return;
    closePopover(els.topicActionsMenu);
    setDrawerOpen(false);
    window.location.href = `/api/topics/${encodeURIComponent(state.activeTopicId)}/export?format=md`;
  });

  els.printTopicBtn?.addEventListener("click", () => {
    if (!state.activeTopicId) return;
    closePopover(els.topicActionsMenu);
    setDrawerOpen(false);
    window.print();
  });

  els.artifactPrintBtn?.addEventListener("click", (e) => {
    if (!state.activePreviewPath) return;
    if (state.activePreviewPath === STUDY_SHEET_PATH) {
      printCornellStudySheet();
      return;
    }
    const testSlug = getActivePracticeTestSlug();
    if (testSlug && els.practicePrintPopover) {
      e.stopPropagation();
      const activeArt = state.artifacts.find((a) => a.slug === testSlug);
      if (els.printGradedReportBtn) {
        els.printGradedReportBtn.hidden = activeArt?.test_meta?.status !== "graded";
      }
      toggleAnchoredPopover(els.artifactPrintBtn, els.practicePrintPopover);
      return;
    }
    if (els.artifactFrame.contentWindow && state.activePreviewPath.startsWith("artifacts/")) {
      postToArtifactFrame({ type: "study-studio:print" });
    } else {
      showToast("Open a practice test or study tool to print it.");
    }
  });

  for (const printOpt of /** @type {NodeListOf<HTMLButtonElement>} */ (document.querySelectorAll("[data-print-test-mode]"))) {
    printOpt.addEventListener("click", async () => {
      closePopover(els.practicePrintPopover);
      closePopover(els.artifactMorePopover);
      const mode = printOpt.dataset.printTestMode || "worksheet";
      const slug = getActivePracticeTestSlug();
      const topicId = state.activeTopicId;
      if (!slug || !topicId || !els.artifactFrame.contentWindow) return;
      if (mode === "worksheet-key") {
        const activeArt = state.artifacts.find((a) => a.slug === slug);
        if (activeArt?.test_meta?.status === "graded") {
          postToArtifactFrame({ type: "study-studio:print", mode: "worksheet-key" });
          return;
        }
        try {
          const answerKey = await api(
            `/api/topics/${encodeURIComponent(topicId)}/tests/${encodeURIComponent(slug)}/answer-key`,
          );
          if (state.activeTopicId !== topicId || getActivePracticeTestSlug() !== slug) return;
          postToArtifactFrame({ type: "study-studio:print", mode: "worksheet-key", answerKey });
        } catch (err) {
          showToast(err?.message || "Could not load answer key for printing.", { tone: "danger" });
        }
        return;
      }
      postToArtifactFrame({ type: "study-studio:print", mode });
    });
  }

  for (const chipBtn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-create-tool]"))) {
    chipBtn.addEventListener("click", async () => {
      if (!state.activeTopicId) return;
      closePopover(els.newArtifactPopover);
      setDrawerOpen(false);
      const tool = chipBtn.dataset.createTool;
      if (tool === "practice-test") {
        openPracticeTestDialog("");
        return;
      }
      const prompt = ARTIFACT_CREATE_PROMPTS[tool];
      if (!prompt) return;
      if (state.turns.length === 0 && state.uploads.length === 0) {
        els.promptInput.value = prompt;
        setMobileView("chat");
        focusIfFinePointer(els.promptInput);
        showToast("Add topic details or press Enter to generate");
        return;
      }
      setMobileView("chat");
      await sendPrompt(prompt);
    });
  }

  els.artifactAttachBtn?.addEventListener("click", () => {
    if (!state.activePreviewPath || !state.activePreviewPath.startsWith("uploads/")) return;
    const fname = state.activePreviewPath.slice("uploads/".length);
    if (!fname) return;
    if (!state.pendingAttachments.includes(fname)) {
      state.pendingAttachments.push(fname);
      renderPendingAttachments();
      showToast(`Attached "${fname}" to chat`, { tone: "ok", durationMs: 2600 });
    } else {
      showToast(`"${fname}" is already attached`, { durationMs: 2000 });
    }
    setMobileView("chat");
    focusIfFinePointer(els.promptInput);
  });

  els.artifactReloadBtn.addEventListener("click", async () => {
    if (!state.activePreviewPath) return;
    if (state.activePreviewPath === ERROR_LOG_PATH) {
      void loadTopicMistakes(state.activeTopicId, { force: true });
      return;
    }
    const ok = await confirmLeavePracticeTestIfNeeded(state.activePreviewPath, { isReload: true });
    if (!ok) return;
    state.artifactContext = state.activePreviewPath.startsWith("uploads/")
      ? `Viewing uploaded file: ${state.activePreviewPath}`
      : "";
    state.activeTestDraft = null;
    const isEmbedImage = state.activePreviewPath.startsWith("uploads/") && isImageFilename(state.activePreviewPath);
    loadArtifactFrameUrl(previewUrl(state.activePreviewPath, Date.now(), { embed: isEmbedImage }));
  });

  // Inline workspace links inside chat prose
  els.turnList.addEventListener("click", async (event) => {
    const btn = event.target.closest(".inline-workspace-link");
    if (!btn) return;
    const relPath = btn.dataset.workspacePath;
    if (!relPath) return;
    const art = state.artifacts.find((a) => a.path === relPath);
    const opened = await openPreview(relPath, btn.textContent || relPath, art?.updated_at || Date.now());
    if (opened) setMobileView("artifact");
  });

  // Hash / history navigation
  let lastNavUrl = "";
  let navDedupeTimer = 0;
  const onHistoryNav = async () => {
    const cur = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    if (cur === lastNavUrl) return;
    lastNavUrl = cur;
    clearTimeout(navDedupeTimer);
    navDedupeTimer = window.setTimeout(() => {
      lastNavUrl = "";
    }, 0);
    if (!state.user) return;
    const hash = readHashState();
    if (hash.topic && hash.topic !== state.activeTopicId && state.topics.some((t) => t.id === hash.topic)) {
      await selectTopic(hash.topic, { initialPreview: hash.preview || "", pushHistory: false });
      return;
    }
    if (hash.topic === state.activeTopicId) {
      if (hash.preview && hash.preview !== state.activePreviewPath) {
        if (hash.preview === ERROR_LOG_PATH) {
          await openPreview(ERROR_LOG_PATH, "Error Log", "", { skipHash: true });
        } else if (hash.preview === STUDY_SHEET_PATH) {
          await openPreview(STUDY_SHEET_PATH, "Pinned Study Sheet", "", { skipHash: true });
        } else {
          const art = state.artifacts.find((a) => a.path === hash.preview);
          const up = state.uploads.find((u) => `uploads/${u.filename}` === hash.preview);
          if (art) {
            await openPreview(art.path, art.title, art.updated_at, { skipHash: true });
          } else if (up) {
            await openPreview(hash.preview, up.filename, "", { skipHash: true });
          }
        }
      } else if (!hash.preview && state.activePreviewPath) {
        const ok = await confirmLeavePracticeTestIfNeeded("");
        if (!ok) {
          syncUrlHash({ replace: true });
          return;
        }
        state.activePreviewPath = "";
        state.artifactContext = "";
        state.activeTestDraft = null;
        els.artifactFrame.hidden = true;
        if (els.errorLogView) els.errorLogView.hidden = true;
        if (els.studySheetView) els.studySheetView.hidden = true;
        els.artifactEmpty.hidden = false;
        if (els.artifactPrintBtn) els.artifactPrintBtn.hidden = true;
        els.artifactExpandBtn.hidden = true;
        els.artifactReloadBtn.hidden = true;
        syncUploadPreviewActions();
        syncArtifactMobileHeader();
        setArtifactExpanded(false);
        setArtifactPaneCollapsed(true);
      }
    }
  };
  window.addEventListener("popstate", onHistoryNav);
  window.addEventListener("hashchange", onHistoryNav);

  // Unsubmitted photo guard
  window.addEventListener("beforeunload", (event) => {
    if (state.activeTestDraft?.pendingPhotoCount > 0) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  // Sandboxed artifact iframe postMessage bridge
  window.addEventListener("message", (event) => {
    if (!isTrustedArtifactMessage(event)) return;
    if (!event.data || typeof event.data !== "object") return;
    if (event.data.type === "study-studio:context") {
      state.artifactContext = String(event.data.summary || "").trim().slice(0, 600);
      if (state.pendingJumpQid) {
        const qid = state.pendingJumpQid;
        state.pendingJumpQid = "";
        postToArtifactFrame({ type: "study-studio:jump-question", qid });
      }
      return;
    }
    if (event.data.type === "study-studio:draft-request") {
      const slug = String(event.data.slug || "");
      if (!slug || slug !== getActivePracticeTestSlug()) return;
      const saved = loadSavedTestDraft(state.activeTopicId, slug);
      if (saved) {
        postToArtifactFrame({
          type: "study-studio:draft-restore",
          slug,
          answers: saved.answers || {},
          flagged: saved.flagged || {},
          timerRemainingSec: saved.timerRemainingSec,
        });
      }
      return;
    }
    if (event.data.type === "study-studio:draft-state") {
      const slug = String(event.data.slug || "");
      if (!slug || slug !== getActivePracticeTestSlug()) return;
      const status = String(event.data.status || "");
      const hasUnsavedDraft = Boolean(event.data.hasUnsavedDraft);
      const pendingPhotoCount = Math.max(0, Number(event.data.pendingPhotoCount || 0));
      const answeredCount = Math.max(0, Number(event.data.answeredCount || 0));
      if (status === "ready") {
        saveTestDraft(state.activeTopicId, slug, {
          answers: event.data.answers || {},
          flagged: event.data.flagged || {},
          timerRemainingSec: typeof event.data.timerRemainingSec === "number"
            ? event.data.timerRemainingSec
            : null,
        });
        state.activeTestDraft = hasUnsavedDraft
          ? { topicId: state.activeTopicId, slug, hasUnsavedDraft: true, pendingPhotoCount, answeredCount }
          : null;
      } else {
        clearSavedTestDraft(state.activeTopicId, slug);
        state.activeTestDraft = null;
      }
      return;
    }
    if (event.data.type === "study-studio:new-test") {
      setArtifactExpanded(false);
      openPracticeTestDialog(String(event.data.focus || "").trim().slice(0, 300));
      return;
    }
    if (event.data.type === "study-studio:retake-test") {
      const slug = String(event.data.slug || "");
      if (!slug || slug !== getActivePracticeTestSlug()) return;
      retakePracticeTest({
        slug,
        mode: String(event.data.mode || "missed"),
      });
      return;
    }
    if (event.data.type === "study-studio:submit-test") {
      const slug = String(event.data.slug || "");
      if (!slug || slug !== getActivePracticeTestSlug()) return;
      submitPracticeTestFromIframe({
        slug,
        answers: event.data.answers || {},
        photos: Array.isArray(event.data.photos) ? event.data.photos : [],
        retry: false,
      });
      return;
    }
    if (event.data.type === "study-studio:retry-grade") {
      const slug = String(event.data.slug || "");
      if (!slug || slug !== getActivePracticeTestSlug()) return;
      submitPracticeTestFromIframe({
        slug,
        retry: true,
      });
      return;
    }
    if (event.data.type !== "study-studio:prompt") return;
    const prompt = String(event.data.prompt || "").trim();
    if (!prompt || prompt.length > 4000) return;
    setArtifactExpanded(false);
    setMobileView("chat");
    showToast("Follow-up sent from study tool to Chat");
    sendPrompt(prompt, { fromArtifact: true });
  });

  // Mobile panel tabs
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-mobile-panel]"))) {
    btn.addEventListener("click", () => setMobileView(btn.dataset.mobilePanel));
  }

  // Timezone cookie sync on focus
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") syncTimezoneCookie();
  });

  return { composerCtrl };
}
