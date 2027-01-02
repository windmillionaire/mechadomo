import {
  closeDialog,
  focusIfFinePointer,
  initChatComposer,
  openActionMenu,
  openDialog,
  openRememberDialog,
  showToast,
} from "toolbox-ui";
import { api, memoryApiFetch, syncTimezoneCookie } from "./api.js";
import {
  confirmLeavePracticeTestIfNeeded,
  ensureActiveStudyTool,
  initArtifactTabsOverflow,
  isTrustedArtifactMessage,
  loadArtifactFrameUrl,
  openPreview,
  postToArtifactFrame,
  renderArtifactPickerDialog,
  syncArtifactMobileHeader,
  syncUploadPreviewActions,
} from "./artifacts.js";
import { scrollToAndHighlightTurn, sendPrompt } from "./chat.js";
import {
  closePopover,
  els,
  getActiveTutorMode,
  isMobileViewport,
  isTutorOpen,
  openTutorChat,
  previewUrl,
  setArtifactExpanded,
  setMobileView,
  setWorkspaceTab,
  syncTutorModeControls,
  toggleAnchoredPopover,
} from "./dom.js";
import { loadTopicMistakes, printErrorLog } from "./mistakes.js";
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
import {
  getOpenMistakeRules,
  getPinnedTurns,
  printCornellStudySheet,
} from "./study_sheet.js";
import {
  deleteTopicById,
  ensureActiveTopicForComposer,
  leaveTopicToHub,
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
  "study-guide": "Build a clean, printable interactive study guide artifact for this topic with structured summaries, worked examples, and quick self-check questions.",
  visualizer: "Build an interactive concept visualizer / formula explorer artifact for this topic with intuitive controls so I can experiment with how the concepts behave.",
};

const HINT_LADDER_PROMPTS = {
  nudge: "Give me a small nudge for the very next step only — do not reveal the final answer.",
  twin: "Show me a complete worked twin problem with different numbers using the same method, so I can apply the pattern to solve my own problem.",
  reveal: "Reveal the complete worked solution and verified final answer for this problem step by step.",
};

/**
 * Wire click + ArrowDown keyboard trigger behavior on a static `⋯` button onto the shared action menu.
 * @param {HTMLButtonElement | null} btn
 * @param {() => import("toolbox-ui").ActionMenuItem[]} getItems
 * @param {string} ariaLabel
 */
function wireStaticActionMenuButton(btn, getItems, ariaLabel) {
  if (!btn) return;
  btn.setAttribute("aria-haspopup", "menu");
  btn.setAttribute("aria-expanded", "false");
  btn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    openActionMenu(btn, getItems(), {
      ariaLabel,
      align: "end",
      keyboard: ev.detail === 0,
    });
  });
  btn.addEventListener("keydown", (ev) => {
    if (ev.key !== "ArrowDown") return;
    ev.preventDefault();
    ev.stopPropagation();
    openActionMenu(btn, getItems(), {
      ariaLabel,
      align: "end",
      keyboard: true,
    });
  });
}

async function printPracticeTestMode(mode) {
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
}

export function initEvents() {
  initArtifactTabsOverflow();

  // Keyboard `/` focus shortcut
  document.addEventListener("keydown", (e) => {
    if (els.appShell.hidden) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (isTypingTarget(e.target)) return;
    if (document.querySelector("dialog:modal, dialog[open]")) return;

    if (e.key === "/") {
      e.preventDefault();
      if (!state.activeTopicId && els.topicSearchInput && !els.hubToolbar?.hidden) {
        els.topicSearchInput.focus();
        els.topicSearchInput.select();
      } else if (state.activeTopicId && els.promptInput) {
        if (!isTutorOpen() && !isMobileViewport()) {
          openTutorChat();
        }
        if (isTutorOpen()) {
          els.promptInput.focus();
        }
      }
    }
  });

  // Master <-> Detail navigation & Workspace Tabs (Desktop top tabs + Mobile bottom nav)
  els.backToTopicsBtn?.addEventListener("click", () => {
    void leaveTopicToHub({ pushHistory: true });
  });

  for (const tabBtn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("[data-workspace-tab]")
  )) {
    tabBtn.addEventListener("click", () => {
      const targetTab = tabBtn.dataset.workspaceTab === "tools" ? "tools" : "overview";
      setWorkspaceTab(targetTab);
      if (targetTab === "tools") {
        void ensureActiveStudyTool();
      }
    });
  }

  // Topic search & Study Sheet shortcut
  els.topicSearchInput?.addEventListener("input", () => {
    state.topicSearchQuery = els.topicSearchInput.value || "";
    renderTopicList();
    scheduleFullTextSearch(state.topicSearchQuery);
  });

  els.openStudySheetBtn?.addEventListener("click", async () => {
    if (!state.activeTopicId) return;
    const opened = await openPreview(STUDY_SHEET_PATH, "Study Sheet");
    if (opened) setMobileView("artifact");
  });

  // Topic & practice test dialog triggers
  els.newTopicBtn?.addEventListener("click", () => openTopicDialog("create"));
  els.topbarNewTopicBtn?.addEventListener("click", () => openTopicDialog("create"));
  els.emptyNewTopicBtn?.addEventListener("click", () => openTopicDialog("create"));
  els.newTestBtn?.addEventListener("click", () => openPracticeTestDialog(""));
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

  // Current topic overflow menu (shared toolbox-ui action menu)
  wireStaticActionMenuButton(
    els.topicActionsBtn,
    () => {
      /** @type {import("toolbox-ui").ActionMenuItem[]} */
      const items = [
        {
          label: "Edit / Rename",
          icon: "edit",
          onSelect: () => openTopicDialog("rename", state.activeTopic),
        },
        {
          label: "Export transcript (.md)",
          icon: "download",
          href: state.activeTopicId
            ? `/api/topics/${encodeURIComponent(state.activeTopicId)}/export?format=md`
            : undefined,
          disabled: !state.activeTopicId,
        },
        {
          label: "Print transcript",
          icon: "external",
          onSelect: () => {
            if (!state.activeTopicId) return;
            window.print();
          },
        },
        { divider: true },
        {
          label: "Delete topic",
          icon: "trash",
          tone: "danger",
          onSelect: () => {
            void deleteTopicById(state.activeTopicId, state.activeTopic?.title);
          },
        },
      ];
      return items;
    },
    "Topic actions",
  );

  // Mobile Study Tool Switcher sheet & shared overflow menu
  els.artifactSwitcherBtn?.addEventListener("click", () => {
    renderArtifactPickerDialog();
    openDialog(els.artifactPickerDialog);
  });
  els.artifactPickerClose?.addEventListener("click", () => closeDialog(els.artifactPickerDialog));

  wireStaticActionMenuButton(
    els.artifactMoreBtn,
    () => {
      const p = state.activePreviewPath || "";
      const isUpload = p.startsWith("uploads/");
      const isErrorLog = p === ERROR_LOG_PATH;
      const isStudySheet = p === STUDY_SHEET_PATH;
      const testSlug = getActivePracticeTestSlug();
      const activeTestArt = testSlug ? state.artifacts.find((a) => a.slug === testSlug) : null;
      const isGradedTest = activeTestArt?.test_meta?.status === "graded";
      const isGenericHtmlArtifact = p.startsWith("artifacts/") && p.toLowerCase().endsWith(".html") && !testSlug;
      const pinnedCount = getPinnedTurns().length;
      const openRulesCount = getOpenMistakeRules().length;

      /** @type {import("toolbox-ui").ActionMenuItem[]} */
      const items = [];
      if (isUpload) {
        const fname = p.slice("uploads/".length);
        const attached = state.pendingAttachments.includes(fname);
        const rec = state.uploads.find((u) => u.filename === fname);
        const dlHref = rec && state.activeTopicId
          ? `/api/topics/${encodeURIComponent(state.activeTopicId)}/uploads/${encodeURIComponent(rec.id)}/download`
          : "";
        items.push({
          label: attached ? "Attached to Chat" : "Attach to Chat",
          icon: attached ? "check" : "upload",
          onSelect: () => els.artifactAttachBtn?.click(),
        });
        items.push(
          dlHref
            ? {
              label: "Download",
              icon: "download",
              href: dlHref,
            }
            : {
              label: "Download",
              icon: "download",
              onSelect: () => els.artifactDownloadBtn?.click(),
            },
        );
      }
      if (isStudySheet || isErrorLog || isGenericHtmlArtifact) {
        items.push({
          label: "Print",
          icon: "external",
          onSelect: () => els.artifactPrintBtn?.click(),
        });
      }
      if (testSlug) {
        items.push(
          {
            label: "Print Blank Worksheet",
            icon: "external",
            onSelect: () => void printPracticeTestMode("worksheet"),
          },
          {
            label: "Print Worksheet + Key",
            icon: "external",
            onSelect: () => void printPracticeTestMode("worksheet-key"),
          },
        );
        if (isGradedTest) {
          items.push({
            label: "Print Graded Report",
            icon: "external",
            onSelect: () => void printPracticeTestMode("graded"),
          });
        }
      }
      if (isStudySheet && (pinnedCount > 0 || openRulesCount > 0) && state.activeTopicId) {
        items.push({
          label: "Export .md",
          icon: "download",
          href: `/api/topics/${encodeURIComponent(state.activeTopicId)}/export?format=md&pinned_only=1`,
        });
      }
      if (p && !isStudySheet) {
        if (items.length > 0) items.push({ divider: true });
        items.push({
          label: "Reload",
          icon: "retry",
          onSelect: () => els.artifactReloadBtn?.click(),
        });
      }
      return items;
    },
    "Study tool actions",
  );

  // Tutor bar controls (level, tutor mode)
  els.levelSelect.addEventListener("change", async () => {
    const level = els.levelSelect.value;
    state.defaultLevel = level;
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
    } catch (err) {
      showToast(err.message || "Failed to update level.", { tone: "danger" });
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
      if (state.bgRunning && els.bgRunningText) {
        els.bgRunningText.textContent = "Stopping…";
      }
    } catch (err) {
      showToast(err.message || "Failed to stop turn.", { tone: "danger" });
    }
  });

  els.cameraBtn.addEventListener("click", () => els.cameraInput.click());
  els.attachBtn.addEventListener("click", () => els.fileInput.click());
  els.overviewUploadBtn?.addEventListener("click", () => els.fileInput.click());

  els.cameraInput.addEventListener("change", async () => {
    await uploadFileList(els.cameraInput.files);
    els.cameraInput.value = "";
  });

  els.fileInput.addEventListener("change", async () => {
    await uploadFileList(els.fileInput.files);
    els.fileInput.value = "";
  });

  let composerDragDepth = 0;
  const dropTarget = els.advisorPane || els.composer;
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

  // Drag-and-drop directly onto Overview Files card
  if (els.overviewFilesSection) {
    els.overviewFilesSection.addEventListener("dragover", (e) => {
      if (!e.dataTransfer?.types?.includes("Files")) return;
      e.preventDefault();
      els.overviewFilesSection.classList.add("drag-over");
    });
    els.overviewFilesSection.addEventListener("dragleave", () => {
      els.overviewFilesSection.classList.remove("drag-over");
    });
    els.overviewFilesSection.addEventListener("drop", async (e) => {
      els.overviewFilesSection.classList.remove("drag-over");
      if (!e.dataTransfer?.files?.length) return;
      e.preventDefault();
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

  // Print & Study Tool creation controls
  els.artifactPrintBtn?.addEventListener("click", (e) => {
    if (!state.activePreviewPath) return;
    if (state.activePreviewPath === STUDY_SHEET_PATH) {
      printCornellStudySheet();
      return;
    }
    if (state.activePreviewPath === ERROR_LOG_PATH) {
      printErrorLog();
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
      const mode = printOpt.dataset.printTestMode || "worksheet";
      await printPracticeTestMode(mode);
    });
  }

  for (const chipBtn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-create-tool]"))) {
    chipBtn.addEventListener("click", async () => {
      if (!state.activeTopicId) return;
      closePopover(els.newArtifactPopover);
      const tool = chipBtn.dataset.createTool;
      if (tool === "practice-test") {
        openPracticeTestDialog("");
        return;
      }
      const prompt = ARTIFACT_CREATE_PROMPTS[tool];
      if (!prompt) return;
      openTutorChat();
      if (state.turns.length === 0 && state.uploads.length === 0) {
        els.promptInput.value = prompt;
        focusIfFinePointer(els.promptInput);
        showToast("Add topic details or press Enter to generate");
        return;
      }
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
    }
    openTutorChat();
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

  // Hash / history navigation (Master Hub <-> Detail Topic <-> Study Tool)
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
    if (!hash.topic) {
      if (state.activeTopicId) {
        const left = await leaveTopicToHub({ pushHistory: false });
        if (!left) syncUrlHash({ replace: true });
      }
      return;
    }
    if (hash.topic !== state.activeTopicId && state.topics.some((t) => t.id === hash.topic)) {
      const switched = await selectTopic(hash.topic, { initialPreview: hash.preview || "", pushHistory: false });
      if (switched && hash.turn) {
        openTutorChat();
        scrollToAndHighlightTurn(hash.turn);
      }
      return;
    }
    if (hash.topic === state.activeTopicId) {
      if (hash.turn) {
        openTutorChat();
        scrollToAndHighlightTurn(hash.turn);
      }
      if (hash.preview && hash.preview !== state.activePreviewPath) {
        if (hash.preview === ERROR_LOG_PATH) {
          await openPreview(ERROR_LOG_PATH, "Error Log", "", { skipHash: true });
        } else if (hash.preview === STUDY_SHEET_PATH) {
          await openPreview(STUDY_SHEET_PATH, "Study Sheet", "", { skipHash: true });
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
        els.artifactReloadBtn.hidden = true;
        syncUploadPreviewActions();
        syncArtifactMobileHeader();
        setWorkspaceTab("overview");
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
    if (event.data.type === "study-studio:remember") {
      if (!state.memoryEnabled) {
        showToast("Memory is not connected.", { tone: "warm", durationMs: 2400 });
        return;
      }
      const p = event.data.payload && typeof event.data.payload === "object" ? event.data.payload : {};
      const slug = String(p.slug || getActivePracticeTestSlug() || "").trim();
      const qid = String(p.questionId || "").trim();
      const qNum = Number(p.questionNumber || 0);
      const tag = String(p.topicTag || "").trim();
      const prompt = String(p.prompt || "").trim();
      const answer = [String(p.solution || "").trim(), String(p.feedback || "").trim()].filter(Boolean).join("\n\n");
      const mKey = slug && qid ? `${slug}::${qid}` : "";
      const sourceUrl = state.activeTopicId
        ? `${window.location.origin}/#topic=${encodeURIComponent(state.activeTopicId)}${slug ? `&preview=${encodeURIComponent(`artifacts/${slug}/index.html`)}` : ""}`
        : "";
      void openRememberDialog({
        defaultDeck: state.activeTopic?.title || "Study",
        front: prompt.slice(0, 1000),
        back: answer.slice(0, 1800),
        tags: [tag, "practice-test"].filter(Boolean),
        sourceHeading: `${p.testTitle || "Practice Test"}${qNum ? ` Q${qNum}` : ""}`,
        sourceText: [prompt, p.feedback, p.solution].filter(Boolean).join("\n\n"),
        sourceId: state.activeTopicId || "",
        sourceRef: {
          mistake_id: mKey,
          test_slug: slug,
          question_id: qid,
        },
        sourceLabel: `${state.activeTopic?.title || "Study"} — ${p.testTitle || "Practice Test"}${qNum ? ` Q${qNum}` : ""}`,
        sourceUrl,
        apiFetch: memoryApiFetch,
        onSaved: () => {
          if (mKey) state.memoryMistakeRefs.add(mKey);
        },
        onUndone: () => {
          if (mKey) state.memoryMistakeRefs.delete(mKey);
        },
      });
      return;
    }
    if (event.data.type !== "study-studio:prompt") return;
    const prompt = String(event.data.prompt || "").trim();
    if (!prompt || prompt.length > 4000) return;
    setArtifactExpanded(false);
    openTutorChat();
    sendPrompt(prompt, { fromArtifact: true });
  });

  // Timezone cookie sync on focus
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") syncTimezoneCookie();
  });

  return { composerCtrl };
}
