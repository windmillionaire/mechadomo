import {
  fetchBootstrap,
  flushPendingUndoCommits,
  initGoogleSignIn,
  initToolboxTimezone,
  purgeOnSignOut,
  showToast,
} from "toolbox-ui";
import { apiJson, loadPublicConfig } from "./api.js";
import { cancelRecording, stopActiveAudio } from "./audio.js";
import { $, computeDaysUntil } from "./dom.js";
import { refreshOfflineBadge, reviewQueue, syncPendingReviews } from "./offline.js";
import { actions, refs, state } from "./state.js";

// ── Auth Gate & Live-Reactive Dark-Mode Google Sign-In ───────────────────────

export function ensureGoogleSignIn() {
  const clientId = state.config?.google_oauth_client_id;
  if (!clientId) return;
  if (!refs.gsiCtrl) {
    refs.gsiCtrl = initGoogleSignIn({
      slot: "google-signin-slot",
      clientId,
      onCredential: async (credential) => {
        $("auth-error").hidden = true;
        try {
          await apiJson("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential }),
          });
          await bootAuthenticated();
        } catch (err) {
          $("auth-error").textContent = err.message || "Sign-in failed.";
          $("auth-error").hidden = false;
        }
      },
    });
  }
  let attempts = 0;
  const tryRender = () => {
    if ($("auth-view").hidden) return;
    if (refs.gsiCtrl.render() || attempts >= 30) return;
    attempts += 1;
    window.setTimeout(tryRender, 180);
  };
  tryRender();
}

export function showAuthGate() {
  flushPendingUndoCommits({ keepalive: true });
  state.user = null;
  state.suitePrefs = null;
  reviewQueue.setUserScope(state.user?.id);
  state.suite = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  $("auth-error").hidden = true;
  $("dev-login-wrap").hidden = !state.config?.dev_bypass_enabled;
  ensureGoogleSignIn();
}

export async function signOut() {
  $("suite-menu")?.close?.();
  cancelRecording();
  flushPendingUndoCommits({ keepalive: true });
  stopActiveAudio();
  actions.stopVideoLoop?.();
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch {
    // ignore logout transport error
  }
  await purgeOnSignOut({ queue: reviewQueue, dataCachePrefix: "language-data-" });
  showAuthGate();
}

// ── Profile Chrome & Accent Mode ─────────────────────────────────────────────

export function syncProfileChrome() {
  const p = state.profile;
  if (!p) return;
  $("profile-chip").textContent = `${(p.target_lang || "es").toUpperCase()} · ${p.cefr_level || "A2"}`;

  const days = computeDaysUntil(p.goal_date);
  const cdChip = $("countdown-chip");
  if (days !== null && days >= 0) {
    cdChip.textContent = `${p.goal_title || "Trip"} · ${days}d`;
    cdChip.hidden = false;
    $("kpi-goal-label").textContent = p.goal_title || "Goal";
    $("kpi-goal-value").textContent = `${days}d`;
  } else {
    cdChip.hidden = true;
    $("kpi-goal-label").textContent = "Level";
    $("kpi-goal-value").textContent = p.cefr_level || "A2";
  }

  const mode = state.user?.accent_mode === "fast" ? "fast" : "deep";
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#speak-mode-toggle button[data-accent-mode]")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.accentMode === mode));
  });

  $("profile-detail-name").textContent = p.name;
  const parts = [`Speak: ${p.spoken_dialect}`, `Listen: ${p.listening_dialect}`, `Level: ${p.cefr_level}`];
  if (p.secondary_lang) parts.push(`Survival: ${p.secondary_lang.toUpperCase()}`);
  $("profile-detail-dialects").textContent = parts.join(" · ");
  $("profile-detail-notes").textContent = p.notes || "No background notes yet.";

  const sel = $("profile-switcher");
  sel.replaceChildren();
  for (const prof of state.profiles) {
    const opt = document.createElement("option");
    opt.value = prof.id;
    opt.textContent = prof.name;
    opt.selected = prof.id === p.id;
    sel.append(opt);
  }
}

export async function setAccentMode(targetMode) {
  const next = targetMode === "fast" ? "fast" : "deep";
  if ((state.user?.accent_mode === "fast" ? "fast" : "deep") === next) return;
  try {
    const res = await apiJson("/api/preferences", {
      method: "PATCH",
      body: JSON.stringify({ accent_mode: next }),
    });
    const normalized = res.accent_mode === "fast" ? "fast" : "deep";
    if (state.user) state.user.accent_mode = normalized;
    syncProfileChrome();
    if (state.activeTab === "review" && !state.recorder) {
      actions.renderReviewTab?.();
    }
    showToast(
      normalized === "fast"
        ? "Switched to Fast (~1s flashcard checks)."
        : "Switched to Detailed 2-Pass (deep accent coaching).",
      { tone: "accent" },
    );
  } catch (err) {
    showToast(err.message || "Could not update accent mode.", { tone: "danger" });
  }
}

export function toggleAccentMode() {
  const next = state.user?.accent_mode === "fast" ? "deep" : "fast";
  return setAccentMode(next);
}

// ── Authenticated Boot Sequence ──────────────────────────────────────────────

export async function bootAuthenticated() {
  const boot = await fetchBootstrap({ urls: ["/api/bootstrap", "/api/me", "/api/auth/me"] });
  if (boot.raw?.config) state.config = boot.raw.config;
  if (!boot.authenticated || !boot.user) {
    if (!state.config?.google_oauth_client_id && !state.config?.dev_bypass_enabled) {
      await loadPublicConfig();
    }
    showAuthGate();
    return false;
  }

  const raw = boot.raw || {};
  state.user = boot.user;
  if (state.user) {
    state.user.accent_mode = state.user.accent_mode === "fast" ? "fast" : "deep";
  }
  state.suitePrefs = raw.suite_prefs || null;
  initToolboxTimezone(state.suitePrefs ?? undefined);
  reviewQueue.setUserScope(state.user?.id);
  await reviewQueue.claimUnowned(state.user.email);
  state.profile = raw.profile || null;
  state.profiles = raw.profiles || [];
  state.presets = raw.presets || [];
  state.suite = boot.suite || raw.suite || null;
  state.capabilities = boot.capabilities || raw.capabilities || {};

  $("auth-view").hidden = true;
  $("app-shell").hidden = false;

  syncProfileChrome();
  $("suite-menu")?.setSuite?.(state.suite || {}, state.user);

  if (refs.advisorDrawer?.isOpen()) {
    actions.loadTutorThreads?.();
  }

  actions.applyHashState?.({ resetDefaults: false });
  await Promise.all([actions.loadReviewQueue?.(), refreshOfflineBadge()]);
  syncPendingReviews();
  return true;
}

export function wireAuthEvents() {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await apiJson("/api/auth/dev-login", { method: "POST" });
      await bootAuthenticated();
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").hidden = false;
    }
  });

  const suiteMenu = $("suite-menu");
  suiteMenu?.addEventListener("tb-shortcuts", () => refs.shortcutsCtrl?.open());
  suiteMenu?.addEventListener("tb-logout", signOut);

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#speak-mode-toggle button[data-accent-mode]")).forEach((btn) => {
    btn.addEventListener("click", () => setAccentMode(btn.dataset.accentMode));
  });
}
