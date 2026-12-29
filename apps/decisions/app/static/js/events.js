/* Decisions — Global Event Wiring, Shell Controls & Keyboard Shortcuts */

import {
  closeDialog,
  confirmDialog,
  disableAutofill,
  focusIfFinePointer,
  initAdvisorDrawer,
  initChatAutoScroll,
  initChatComposer,
  initPaneResizer,
  initShortcutsDialog,
  showToast,
} from "toolbox-ui";
import {
  ensureAdvisorThreadsLoaded,
  loadAdvisorThread,
  renderAdvisorQuickChips,
  renderAdvisorThreadSelect,
  sendAdvisorMessage,
} from "./advisor.js";
import { api, refreshDecisions, setCurrentBundle } from "./api.js";
import { onAuthenticated, signOut } from "./auth.js";
import { $, getClientTz } from "./dom.js";
import { initNewDecisionDialog, openNewDecisionDialog, renderPairwiseStep } from "./modals/dialogs.js";
import { runtime, state, STORAGE_PREFIX } from "./state.js";
import { renderCalibrationTab, renderDecisionsList } from "./views/list_calibration.js";
import {
  applyUrlHash,
  goToStep,
  renderTemplatesGrid,
  renderWorkbench,
  setActiveTab,
  syncUrlHash,
} from "./views/workbench.js";

let _shortcutsCtrl = null;

export function bindEvents() {
  initNewDecisionDialog();

  _shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { description: "Toggle AI Adviser", keys: ["Ctrl/Cmd", ".", "or", "a"] },
      { description: "Switch tabs (Workbench / Decisions / Calibration / Settings)", keys: ["1", "2", "3", "4"] },
      { description: "New Decision (Autofill / Manual)", keys: ["n"] },
      { description: "Show keyboard shortcuts", keys: ["?"] },
      { description: "Close dialog / drawer", keys: ["Esc"] },
    ],
  });

  const suiteMenu = $("suite-menu");
  if (suiteMenu) {
    suiteMenu.setUtilities([
      {
        id: "suite-export-btn",
        label: "Export JSON",
        icon: "download",
        onClick: () => {
          window.location.href = "/api/export?format=json";
        },
      },
    ]);
    suiteMenu.addEventListener("tb-shortcuts", () => _shortcutsCtrl?.open());
    suiteMenu.addEventListener("tb-logout", () => signOut());
  }

  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: `${STORAGE_PREFIX}advisorWidthPx`,
    minPx: 340,
    maxRatio: 0.72,
    minMainPx: 360,
  });

  runtime.advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: `${STORAGE_PREFIX}advisorOpen`,
    breakpointPx: 960,
    onOpen: () => {
      state.advisorOpen = true;
      ensureAdvisorThreadsLoaded();
    },
    onClose: () => {
      state.advisorOpen = false;
    },
  });

  runtime.chatAutoScroll = initChatAutoScroll($("advisor-messages"));

  initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onSubmit: (val) => {
      const msg = String(val || "").trim();
      if (!msg) return;
      const input = $("advisor-input");
      input.value = "";
      if (!CSS.supports("field-sizing", "content")) input.style.height = "";
      sendAdvisorMessage(msg);
    },
  });
  disableAutofill($("advisor-input"));

  // Dev login
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const payload = await api("/api/auth/dev", { method: "POST", allowUnauth: true });
      await onAuthenticated(payload);
    } catch (err) {
      const errEl = $("auth-error");
      errEl.textContent = err.message || "Local dev login failed.";
      errEl.hidden = false;
    }
  });

  // Topbar & quick-start actions
  $("topbar-new-btn").addEventListener("click", () => openNewDecisionDialog({ mode: "autofill" }));
  $("list-new-btn").addEventListener("click", () => openNewDecisionDialog({ mode: "autofill" }));
  $("start-autofill-btn")?.addEventListener("click", () => openNewDecisionDialog({ mode: "autofill" }));

  // Tabs
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
  });
  $("resume-see-all-btn").addEventListener("click", () => setActiveTab("list"));

  // Start form mode selector
  document.querySelectorAll("[data-start-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.startMode = btn.dataset.startMode;
      document.querySelectorAll("[data-start-mode]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b.dataset.startMode === state.startMode));
      });
      renderTemplatesGrid();
    });
  });

  // Start manual guided flow
  $("new-decision-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const dump = $("start-dump").value.trim();
    if (!dump) {
      $("start-dump").focus();
      showToast("Write a short question or thought to begin.");
      return;
    }
    try {
      const data = await api("/api/decisions", {
        method: "POST",
        body: {
          brain_dump: dump,
          mode: state.startMode,
          reversibility: state.startMode === "deep" ? "costly" : "two_way",
          ...(state.startMode === "guided" && dump.length <= 160 && !dump.includes("\n")
            ? { title: dump, brain_dump: "" }
            : {}),
        },
      });
      $("start-dump").value = "";
      setCurrentBundle(data.decision, data.analysis);
      await refreshDecisions();
      renderWorkbench();
      renderAdvisorQuickChips();
      syncUrlHash();
    } catch (err) {
      showToast(err.message || "Could not create decision.");
    }
  });

  // Active decision header buttons
  $("dec-close-btn").addEventListener("click", () => {
    state.currentDecision = null;
    state.currentAnalysis = null;
    renderWorkbench();
    renderAdvisorQuickChips();
    syncUrlHash();
  });
  $("dec-promote-btn").addEventListener("click", async () => {
    if (!state.currentDecision) return;
    const data = await api(`/api/decisions/${encodeURIComponent(state.currentDecision.id)}/promote`, {
      method: "POST",
    });
    setCurrentBundle(data.decision, data.analysis);
    await refreshDecisions();
    renderWorkbench();
    syncUrlHash();
    showToast("Upgraded to Deep Mode (5 steps).");
  });
  $("dec-export-md-btn").addEventListener("click", () => {
    if (!state.currentDecision) return;
    window.location.href = `/api/export?format=md&decision_id=${encodeURIComponent(state.currentDecision.id)}`;
  });

  // Step Prev / Next
  $("step-prev-btn").addEventListener("click", () => {
    if (state.currentDecision) goToStep(Number(state.currentDecision.current_step) - 1);
  });
  $("step-next-btn").addEventListener("click", () => {
    if (state.currentDecision) goToStep(Number(state.currentDecision.current_step) + 1);
  });

  // Decisions list filters & search
  document.querySelectorAll("[data-list-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.listFilter = btn.dataset.listFilter;
      document.querySelectorAll("[data-list-filter]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b.dataset.listFilter === state.listFilter));
      });
      renderDecisionsList();
    });
  });
  $("list-search-input").addEventListener("input", (e) => {
    state.listSearch = e.target.value;
    renderDecisionsList();
  });

  // Pairwise dialog controls
  $("pairwise-back-btn").addEventListener("click", () => {
    if (state.pairwise && state.pairwise.index > 0) {
      state.pairwise.index -= 1;
      renderPairwiseStep();
    }
  });
  $("pairwise-apply-btn").addEventListener("click", async () => {
    const pw = state.pairwise;
    if (!pw) return;
    try {
      const comparisons = pw.pairs.map((p) => ({
        a: p.a.id,
        b: p.b.id,
        winner: p.winner || "tie",
      }));
      const data = await api(`/api/decisions/${encodeURIComponent(pw.decisionId)}/criteria/pairwise`, {
        method: "POST",
        body: { comparisons },
      });
      setCurrentBundle(data.decision, data.analysis);
      const nextStep = pw.advanceToStep;
      closeDialog($("pairwise-dialog"), "ok");
      if (nextStep) {
        await goToStep(nextStep, { bypassPairwiseGuard: true });
        showToast("Priorities ranked — now compare options one factor at a time.");
      } else {
        renderWorkbench();
        showToast("Priorities ranked from your pairwise choices.");
      }
    } catch (err) {
      showToast(err.message || "Could not apply pairwise weights.");
    }
  });

  // Outcome check-in dialog
  document.querySelectorAll("[data-outcome-rating]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-outcome-rating]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
    });
  });
  document.querySelectorAll("[data-worry-happened]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-worry-happened]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
    });
  });
  $("outcome-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const decId = $("outcome-decision-id").value;
    const ratingBtn = document.querySelector('[data-outcome-rating][aria-pressed="true"]');
    const worryBtn = document.querySelector('[data-worry-happened][aria-pressed="true"]');
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(decId)}/outcomes`, {
        method: "POST",
        body: {
          outcome_rating: ratingBtn?.dataset.outcomeRating || "glad",
          worry_happened: worryBtn?.dataset.worryHappened || "no",
          takeaway: $("outcome-takeaway").value.trim(),
        },
      });
      if (state.currentDecision?.id === decId) {
        setCurrentBundle(data.decision, data.analysis);
      }
      state.calibration = data.calibration;
      closeDialog($("outcome-dialog"), "ok");
      await refreshDecisions();
      renderCalibrationTab();
      showToast("Check-in saved to Calibration Journal.");
    } catch (err) {
      showToast(err.message || "Could not save check-in.");
    }
  });

  // Settings form
  $("detect-tz-btn").addEventListener("click", () => {
    $("settings-timezone").value = getClientTz();
  });
  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const data = await api("/api/profile", {
        method: "PATCH",
        body: {
          default_mode: $("settings-default-mode").value,
          timezone: $("settings-timezone").value.trim(),
          notes: $("settings-notes").value.trim(),
        },
      });
      state.profile = data.profile;
      state.startMode = data.profile.default_mode || "guided";
      document.querySelectorAll("[data-start-mode]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b.dataset.startMode === state.startMode));
      });
      renderTemplatesGrid();
      $("settings-saved-msg").textContent = "Saved.";
      window.setTimeout(() => {
        $("settings-saved-msg").textContent = "";
      }, 2000);
    } catch (err) {
      showToast(err.message || "Could not save preferences.");
    }
  });

  // Advisor thread controls & cancel
  $("chat-reset-btn").addEventListener("click", async () => {
    if (state.advisorMessages.length === 0) {
      focusIfFinePointer($("advisor-input"));
      showToast("Already in a fresh chat.");
      return;
    }
    const created = await api("/api/advisor/threads", {
      method: "POST",
      body: { title: "New chat", decision_id: state.currentDecision?.id || "" },
    });
    state.advisorThreads.unshift(created.thread);
    state.activeThreadId = created.thread.id;
    renderAdvisorThreadSelect();
    await loadAdvisorThread(created.thread.id);
    focusIfFinePointer($("advisor-input"));
  });
  $("chat-thread-select").addEventListener("change", (e) => loadAdvisorThread(e.target.value));
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId || state.advisorThreads.length <= 1) return;
    const ok = await confirmDialog({
      title: "Delete Thread",
      message: "Delete this AI Adviser conversation?",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await api(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}`, { method: "DELETE" });
    state.advisorThreads = state.advisorThreads.filter((t) => t.id !== state.activeThreadId);
    state.activeThreadId = state.advisorThreads[0]?.id || "";
    renderAdvisorThreadSelect();
    if (state.activeThreadId) await loadAdvisorThread(state.activeThreadId);
  });
  $("advisor-cancel-btn").addEventListener("click", async () => {
    state.advisorAbortController?.abort();
    try {
      const url = state.activeThreadId
        ? `/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/cancel`
        : "/api/advisor/cancel";
      await api(url, { method: "POST" });
    } catch {
      // ignore
    }
  });

  // Global keyboard shortcuts (guarded — advisor a / Cmd+. and ? handled by shared controllers)
  document.addEventListener("keydown", (e) => {
    const appShell = $("app-shell");
    if (appShell?.hidden) return;
    const tag = (e.target?.tagName || "").toLowerCase();
    const inEditable = tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable;
    if (document.querySelector("dialog:modal")) return;
    if (inEditable || e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "1") {
      setActiveTab("work");
    } else if (e.key === "2") {
      setActiveTab("list");
    } else if (e.key === "3") {
      setActiveTab("journal");
    } else if (e.key === "4") {
      setActiveTab("settings");
    } else if (e.key === "n") {
      e.preventDefault();
      openNewDecisionDialog({ mode: "autofill" });
    }
  });

  window.addEventListener("hashchange", () => applyUrlHash({ resetDefaults: true }));
}
