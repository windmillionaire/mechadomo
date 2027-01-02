/* Memory — App Boot, Auth, Routing, Settings, Push, Share Target & Shortcuts */

import {
  closeDialog,
  fetchBootstrap,
  initGoogleSignIn,
  initSettingsModal,
  initShortcutsDialog,
  initToolboxTimezone,
  openDialog,
  openSettingsModal,
  purgeOnSignOut,
  showToast,
  syncPushSubscriptionOnLoad,
  syncSampleBanner,
} from "toolbox-ui";
import { apiJson } from "./js/api.js";
import { initMemoryAdvisor, loadAdvisorThreads } from "./js/advisor.js";
import { initCardDialogEvents, openCardDialog } from "./js/modals/card_dialog.js";
import { reviewOfflineQueue, syncPendingReviews } from "./js/offline.js";
import { consumePendingShareTarget } from "./js/share_target.js";
import { $, actions, setCountBadge, state } from "./js/state.js";
import { initDecksEvents, loadDecksAndCards, syncDeckSelects } from "./js/views/decks.js";
import {
  gradeCurrentCard,
  loadReviewQueue,
  moveGradeFocus,
  playCurrentCardAudio,
  revealCard,
  revealHintOrPeek,
  stepReviewQueue,
  stopActiveAudio,
  undoLastReview,
} from "./js/views/review.js";

function parseHash() {
  const raw = String(window.location.hash || "").replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const tab = params.get("tab") === "decks" ? "decks" : "review";
  const deck = params.get("deck") || "";
  const source = params.get("source") || "";
  return { tab, deck, source };
}

function syncUrlHash() {
  const params = new URLSearchParams();
  params.set("tab", state.activeTab);
  if (state.reviewDeckFilter) params.set("deck", state.reviewDeckFilter);
  if (state.reviewSourceFilter) params.set("source", state.reviewSourceFilter);
  const next = `#${params.toString()}`;
  if (window.location.hash !== next) {
    window.history.replaceState(null, "", next);
  }
}

function switchTab(tab, { updateHash = true } = {}) {
  stopActiveAudio();
  const next = tab === "decks" ? "decks" : "review";
  state.activeTab = next;
  $("panel-review").hidden = next !== "review";
  $("panel-decks").hidden = next !== "decks";

  document.querySelectorAll(".tab-btn[data-tab], .bottom-nav-btn[data-tab]").forEach((node) => {
    const btn = /** @type {HTMLElement} */ (node);
    const active = btn.dataset.tab === next;
    btn.classList.toggle("active", active);
    if (btn.getAttribute("role") === "tab") {
      btn.setAttribute("aria-selected", String(active));
    } else {
      btn.removeAttribute("aria-selected");
      if (active) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    }
  });

  if (updateHash) syncUrlHash();
  if (next === "decks") {
    void loadDecksAndCards();
  } else {
    void loadReviewQueue();
  }
}

async function refreshAll() {
  if (state.activeTab === "decks") {
    await loadDecksAndCards();
  } else {
    await loadReviewQueue();
  }
}

async function showAuthGate() {
  $("app-view").hidden = true;
  $("auth-view").hidden = false;
  try {
    const pub = await apiJson("/api/public-config");
    const devBtn = $("dev-login-btn");
    if (devBtn) devBtn.hidden = !pub.dev_bypass_enabled;
    if (pub.google_oauth_client_id) {
      const gis = initGoogleSignIn({
        clientId: pub.google_oauth_client_id,
        slot: $("google-signin-btn"),
        onCredential: async (credential) => {
          $("auth-error").hidden = true;
          try {
            await apiJson("/api/auth/google", { method: "POST", body: { credential } });
            await bootAuthenticated();
          } catch (err) {
            $("auth-error").textContent = err?.message || "Sign-in failed.";
            $("auth-error").hidden = false;
          }
        },
      });
      gis.render();
    }
  } catch (err) {
    $("auth-error").textContent = err?.message || "Unable to load auth configuration.";
    $("auth-error").hidden = false;
  }
}

async function bootAuthenticated() {
  const boot = await fetchBootstrap();
  if (!boot || !boot.authenticated) {
    await showAuthGate();
    return;
  }
  const raw = boot.raw || {};
  const caps = boot.capabilities || raw.capabilities || {};
  state.bootstrap = raw;
  state.capabilities = caps;
  state.geminiConfigured = caps.gemini_configured !== false;
  state.user = boot.user;
  state.dialects = raw.dialects || {};
  state.dueTotal = Number(raw.due_total || 0);
  reviewOfflineQueue.setUserScope(state.user?.id);

  setCountBadge($("tab-due-badge"), state.dueTotal);
  setCountBadge($("mobile-due-badge"), state.dueTotal);
  setCountBadge($("tab-decks-badge"), Number(raw.deck_count || 0));
  setCountBadge($("mobile-decks-badge"), Number(raw.deck_count || 0));

  $("auth-view").hidden = true;
  $("app-view").hidden = false;

  initToolboxTimezone(raw.suite_prefs || null);
  syncSampleBanner(boot);

  const suiteMenu = $("suite-menu");
  suiteMenu?.setSuite?.(
    { suite: boot.suite, user: boot.user, sample_workspace: boot.sample_workspace || raw.sample_workspace },
    boot.user,
  );

  initSettingsModal({
    apiFetch: apiJson,
    appShell: $("app-view"),
    onSuiteSaved: (suitePrefs) => {
      initToolboxTimezone(suitePrefs || null);
    },
    onDataChanged: () => void refreshAll(),
  });

  syncDeckSelects();
  initMemoryAdvisor();
  void loadAdvisorThreads();
  void syncPushSubscriptionOnLoad({ apiFetch: apiJson });

  const initial = parseHash();
  state.reviewDeckFilter = initial.deck;
  state.reviewSourceFilter = initial.source;
  const srcSel = $("review-source-filter");
  if (srcSel) srcSel.value = state.reviewSourceFilter;

  switchTab(initial.tab, { updateHash: false });

  const shared = await consumePendingShareTarget();
  if (shared) {
    if (shared.error) {
      showToast("Could not read shared item.", { tone: "warm" });
    } else {
      openCardDialog({ sharePayload: shared });
    }
  }
}

function isEditableTarget(el) {
  if (!el || !(el instanceof HTMLElement)) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable;
}

function wireGlobalEvents() {
  actions.switchTab = switchTab;
  actions.syncUrlHash = syncUrlHash;
  actions.refreshAll = refreshAll;
  actions.openCardDialog = openCardDialog;
  actions.onUnauthorized = () => void showAuthGate();

  document.querySelectorAll(".tab-btn[data-tab], .bottom-nav-btn[data-tab]").forEach((node) => {
    const btn = /** @type {HTMLElement} */ (node);
    btn.addEventListener("click", () => switchTab(btn.dataset.tab || "review"));
  });

  // Standard ARIA tablist arrow-key navigation
  const desktopTabs = /** @type {HTMLButtonElement[]} */ (
    Array.from(document.querySelectorAll('.tabs-bar [role="tab"]'))
  );
  desktopTabs.forEach((tabEl, idx) => {
    tabEl.addEventListener("keydown", (ev) => {
      if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
      ev.preventDefault();
      const next = desktopTabs[(idx + (ev.key === "ArrowRight" ? 1 : -1) + desktopTabs.length) % desktopTabs.length];
      if (!next) return;
      next.focus();
      switchTab(next.dataset.tab || "review");
    });
  });

  $("topbar-add-btn")?.addEventListener("click", () => openCardDialog({}));
  $("empty-add-card-btn")?.addEventListener("click", () => openCardDialog({}));
  $("practice-upcoming-btn")?.addEventListener("click", () => void loadReviewQueue({ includeUpcoming: true }));
  $("review-undo-btn")?.addEventListener("click", () => void undoLastReview());

  $("review-source-filter")?.addEventListener("change", (ev) => {
    state.reviewSourceFilter = ev.target.value;
    syncUrlHash();
    void loadReviewQueue();
  });

  $("dev-login-btn")?.addEventListener("click", async () => {
    try {
      await apiJson("/api/auth/dev", { method: "POST" });
      await bootAuthenticated();
    } catch (err) {
      $("auth-error").textContent = err?.message || "Dev sign-in failed.";
      $("auth-error").hidden = false;
    }
  });

  const suiteMenu = $("suite-menu");
  suiteMenu?.addEventListener("tb-settings", () => openSettingsModal());
  suiteMenu?.addEventListener("tb-shortcuts", () => openDialog($("shortcuts-dialog")));
  suiteMenu?.addEventListener("tb-logout", async () => {
    try {
      await apiJson("/api/auth/logout", { method: "POST" });
    } catch {
      // ignore
    }
    await purgeOnSignOut({ queue: reviewOfflineQueue, dataCachePrefix: "memory-" });
    await showAuthGate();
  });

  $("shortcuts-close-btn")?.addEventListener("click", () => closeDialog($("shortcuts-dialog")));
  initShortcutsDialog({ dialog: $("shortcuts-dialog") });
  initDecksEvents();
  initCardDialogEvents();

  window.addEventListener("online", () => void syncPendingReviews({ quiet: false }));

  document.addEventListener("keydown", (ev) => {
    if (ev.metaKey || ev.ctrlKey || ev.altKey) return;
    if (document.querySelector("dialog[open]")) return;
    if (isEditableTarget(ev.target)) return;

    if (ev.key === ",") {
      ev.preventDefault();
      openSettingsModal();
      return;
    }
    if (ev.key === "n" || ev.key === "N") {
      ev.preventDefault();
      openCardDialog({});
      return;
    }
    if (state.activeTab !== "review") return;
    if (ev.key === " ") {
      const targetEl = ev.target instanceof HTMLElement ? ev.target : null;
      const isInteractive = Boolean(targetEl?.closest("button, a, summary"));
      if (!isInteractive && !state.reviewRevealed && state.reviewQueue[state.reviewIndex]) {
        ev.preventDefault();
        revealCard();
      }
    } else if (ev.key === "ArrowDown") {
      if (!state.reviewRevealed && state.reviewQueue[state.reviewIndex]) {
        ev.preventDefault();
        revealCard();
      } else if (state.reviewRevealed) {
        ev.preventDefault();
        moveGradeFocus(0);
      }
    } else if (ev.key === "ArrowUp") {
      if (!state.reviewRevealed && state.reviewQueue[state.reviewIndex]) {
        ev.preventDefault();
        revealHintOrPeek();
      }
    } else if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") {
      const delta = ev.key === "ArrowRight" ? 1 : -1;
      if (state.reviewRevealed) {
        ev.preventDefault();
        moveGradeFocus(delta);
      } else if (state.reviewQueue[state.reviewIndex]) {
        ev.preventDefault();
        stepReviewQueue(delta);
      }
    } else if (state.reviewRevealed && ["1", "2", "3", "4"].includes(ev.key)) {
      ev.preventDefault();
      void gradeCurrentCard(Number(ev.key));
    } else if (ev.key === "r" || ev.key === "R") {
      ev.preventDefault();
      playCurrentCardAudio("normal");
    } else if (ev.key === "s" || ev.key === "S") {
      ev.preventDefault();
      playCurrentCardAudio("slow");
    } else if (ev.key === "z" || ev.key === "Z") {
      if (state.lastReviewUndo) {
        ev.preventDefault();
        void undoLastReview();
      }
    }
  });
}

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}

wireGlobalEvents();
void bootAuthenticated();
