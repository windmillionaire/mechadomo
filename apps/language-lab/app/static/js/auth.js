import {
  fetchBootstrap,
  flushPendingUndoCommits,
  getMemoryOrigin,
  initGoogleSignIn,
  initToolboxTimezone,
  isMemoryEnabled,
  purgeOnSignOut,
  showToast,
  syncSampleBanner,
} from "toolbox-ui";
import { apiJson, loadPublicConfig } from "./api.js";
import { cancelRecording, clearPhraseAudioCache, stopActiveAudio } from "./audio.js";
import { $, setCountBadge } from "./dom.js";
import { actions, getActiveProfile, refs, state } from "./state.js";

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
  state.suite = null;
  state.memoryEnabled = false;
  state.memoryOrigin = "";
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  syncSampleBanner(null);
  $("suite-menu")?.setSuite?.({}, null);
  $("auth-error").hidden = true;
  $("dev-login-wrap").hidden = !state.config?.dev_bypass_enabled;
  ensureGoogleSignIn();
}

export async function signOut() {
  $("suite-menu")?.close?.();
  cancelRecording();
  flushPendingUndoCommits({ keepalive: true });
  stopActiveAudio();
  clearPhraseAudioCache();
  actions.stopVideoLoop?.();
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch {
    // ignore logout transport error
  }
  await purgeOnSignOut({ dataCachePrefix: "language-data-" });
  showAuthGate();
}

// ── Profile Chrome, Memory Link & Accent Mode ────────────────────────────────

export function syncProfileChrome() {
  const mode = state.user?.accent_mode === "fast" ? "fast" : "deep";
  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#speak-mode-toggle button[data-accent-mode]")
  ).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.accentMode === mode));
  });

  const memLink = /** @type {HTMLAnchorElement | null} */ ($("open-memory-link"));
  const dueBadge = $("memory-due-badge");
  const activeProf = getActiveProfile();
  if (memLink) {
    const showMemory = Boolean(state.memoryEnabled && state.memoryOrigin);
    memLink.hidden = !showMemory;
    if (showMemory) {
      const deckHash = activeProf?.name
        ? `/#tab=review&deck=${encodeURIComponent(activeProf.name)}`
        : "/";
      memLink.href = `${state.memoryOrigin.replace(/\/+$/, "")}${deckHash}`;
    }
    if (dueBadge) {
      const due = Math.max(0, Number(activeProf?.due_count ?? 0));
      setCountBadge(dueBadge, due);
      dueBadge.hidden = !showMemory || due === 0;
    }
  }

  actions.renderWorkspaceProfileBar?.();
  actions.renderProfilesTab?.();
}

export async function setAccentMode(targetMode) {
  const next = targetMode === "fast" ? "fast" : "deep";
  if ((state.user?.accent_mode === "fast" ? "fast" : "deep") === next) return;
  try {
    const res = await apiJson("/api/suite/app-settings", {
      method: "PATCH",
      body: JSON.stringify({ values: { accent_mode: next } }),
    });
    const saved = res?.values?.accent_mode ?? next;
    const normalized = saved === "fast" ? "fast" : "deep";
    if (state.user) state.user.accent_mode = normalized;
    syncProfileChrome();
    showToast(
      normalized === "fast"
        ? "Switched to Fast (~1s checks)."
        : "Switched to Detailed 2-Pass (deep accent coaching).",
      { tone: "accent" },
    );
  } catch (err) {
    showToast(err.message || "Could not update accent mode.", { tone: "danger" });
  }
}

// ── Authenticated Boot Sequence ──────────────────────────────────────────────

export async function bootAuthenticated() {
  const boot = await fetchBootstrap();
  if (boot.raw?.config) state.config = boot.raw.config;
  if (!boot.authenticated || !boot.user) {
    if (!state.config?.google_oauth_client_id && !state.config?.dev_bypass_enabled) {
      await loadPublicConfig();
    }
    showAuthGate();
    return false;
  }

  const raw = boot.raw || {};
  const sampleWorkspace = boot.sample_workspace || raw.sample_workspace || null;
  syncSampleBanner(boot);
  state.user = boot.user;
  if (state.user) {
    state.user.accent_mode = state.user.accent_mode === "fast" ? "fast" : "deep";
  }
  state.suitePrefs = raw.suite_prefs || null;
  initToolboxTimezone(state.suitePrefs ?? undefined);
  state.profile = raw.profile || null;
  state.profiles = raw.profiles || [];
  state.presets = raw.presets || [];
  state.suite = boot.suite || raw.suite || null;
  state.capabilities = boot.capabilities || raw.capabilities || {};
  state.youtubeSearchConfigured = Boolean(state.capabilities?.youtube_search_configured);
  state.memoryEnabled = isMemoryEnabled(raw);
  state.memoryOrigin = getMemoryOrigin(raw);

  const hashParams = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const hashProfile = hashParams.get("profile") || "";
  if (hashProfile && hashProfile !== state.profile?.id && state.profiles.some((p) => p.id === hashProfile)) {
    try {
      const activated = await apiJson(`/api/profiles/${encodeURIComponent(hashProfile)}/activate`, {
        method: "POST",
      });
      if (activated.active_profile || activated.profile) {
        state.profile = activated.active_profile || activated.profile;
      }
      if (activated.profiles) {
        state.profiles = activated.profiles;
      }
    } catch {
      // Keep active server profile if deep-link activation fails
    }
  }

  $("auth-view").hidden = true;
  $("app-shell").hidden = false;

  actions.syncWatchCurateVisibility?.(state.youtubeSearchConfigured);
  syncProfileChrome();
  const suitePayload = state.suite
    ? { ...state.suite, sample_workspace: sampleWorkspace }
    : { sample_workspace: sampleWorkspace };
  $("suite-menu")?.setSuite?.(suitePayload, state.user);

  if (refs.advisorDrawer?.isOpen()) {
    actions.loadTutorThreads?.();
  }

  await actions.applyHashState?.({ resetDefaults: false });
  return true;
}

export function wireAuthEvents() {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await apiJson("/api/auth/dev", { method: "POST" });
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
