import {
  confirmDialog,
  flushPendingUndoCommits,
  preserveViewportState,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { cancelRecording } from "../audio.js";
import { $, computeDaysUntil } from "../dom.js";
import { actions, refs, state } from "../state.js";

// ── TAB 4: PROFILE (Multi-Profile Table + Per-Profile Deck Links) ────────────

function isPlainLeftClick(e) {
  return !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && e.button === 0;
}

function formatDialectSummary(prof) {
  const spoken = prof.spoken_dialect || "";
  const listening = prof.listening_dialect || "";
  const parts = [];
  if (spoken && listening && spoken !== listening) {
    parts.push(`Speak ${spoken} · Listen ${listening}`);
  } else if (spoken || listening) {
    parts.push(spoken || listening);
  }
  if (prof.secondary_lang) {
    parts.push(`+${String(prof.secondary_lang).toUpperCase()}`);
  }
  return parts.join(" · ");
}

export function resetTransientProfileViews() {
  cancelRecording();
  actions.stopVideoLoop?.();
  actions.clearLastReviewUndo?.();
  state.reviewDeckFilter = "";
  state.listenTranscriptPeeked = false;
  state.activeVideo = null;
  state.pendingAutoLoop = null;
  state.activeDrill = null;
  state.drills = [];
  state.attempts = [];
  state.troubleSpots = [];
  state.freeSpeakMode = false;
  state.speakSoundFilter = "";
  state.allCards = [];
  state.allCardsProfileId = "";
  state.cardsLeitnerFilter = "";
  const speakRes = $("speak-result-host");
  if (speakRes) {
    speakRes.hidden = true;
    speakRes.replaceChildren();
  }
  const theater = $("video-theater");
  if (theater) theater.hidden = true;
  const searchInput = $("cards-search-input");
  if (searchInput) searchInput.value = "";
  const deckSel = $("cards-deck-filter");
  if (deckSel) deckSel.value = "";
  const typeSel = $("cards-type-filter");
  if (typeSel) typeSel.value = "";
}

export async function loadProfiles() {
  try {
    const data = await apiJson("/api/profiles");
    state.profiles = data.profiles || [];
    state.profile = data.active_profile || state.profiles[0] || null;
    if (data.presets) state.presets = data.presets;
    if (!state.viewedProfileId || !state.profiles.some((p) => p.id === state.viewedProfileId)) {
      state.viewedProfileId = state.profile?.id || "";
    }
    actions.syncProfileChrome?.();
    renderProfilesTab();
  } catch (err) {
    showToast(err.message || "Could not load language profiles.", { tone: "danger" });
  }
}

export async function activateProfileById(profileId, { silent = false, reloadReview = true } = {}) {
  flushPendingUndoCommits({ keepalive: true });
  resetTransientProfileViews();
  try {
    const res = await apiJson(`/api/profiles/${encodeURIComponent(profileId)}/activate`, {
      method: "POST",
    });
    state.profile = res.active_profile || res.profile || state.profile;
    state.profiles = res.profiles || state.profiles;
    state.viewedProfileId = state.profile?.id || profileId;
    actions.syncProfileChrome?.();
    renderProfilesTab();
    if (refs.advisorDrawer?.isOpen()) {
      actions.loadTutorThreads?.();
    }
    if (reloadReview) {
      await actions.loadReviewQueue?.();
    }
    if (!silent && state.profile?.name) {
      showToast(`Switched active profile to ${state.profile.name}.`, { tone: "ok" });
    }
    return state.profile;
  } catch (err) {
    showToast(err.message || "Could not switch language profile.", { tone: "danger" });
    return null;
  }
}

async function confirmDeleteProfile(prof) {
  if (state.profiles.length <= 1) return;
  const ok = await confirmDialog({
    title: `Delete “${prof.name}”?`,
    message: "This permanently deletes this language profile, its cards, review history, videos, and drills.",
    confirmLabel: "Delete Profile",
    danger: true,
  });
  if (!ok) return;
  flushPendingUndoCommits({ keepalive: true });
  try {
    const wasViewed = state.viewedProfileId === prof.id;
    const wasActive = state.profile?.id === prof.id;
    const res = await apiJson(`/api/profiles/${encodeURIComponent(prof.id)}`, {
      method: "DELETE",
    });
    state.profile = res.active_profile || null;
    state.profiles = res.profiles || [];
    if (wasViewed || wasActive || !state.profiles.some((p) => p.id === state.viewedProfileId)) {
      resetTransientProfileViews();
      state.viewedProfileId = state.profile?.id || "";
    }
    actions.syncProfileChrome?.();
    renderProfilesTab();
    if (refs.advisorDrawer?.isOpen()) {
      actions.loadTutorThreads?.();
    }
    await actions.loadReviewQueue?.();
    showToast(`Deleted profile “${prof.name}”.`, { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not delete profile.", { tone: "danger" });
  }
}

export function renderProfilesTab() {
  const scroller = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
  const panel = $("panel-profile");
  const tableWrap = /** @type {HTMLElement | null} */ (panel?.querySelector(".tb-table-wrapper"));

  const renderBody = () => {
    const tbody = $("profiles-table-body");
    if (!tbody) return;
    tbody.replaceChildren();

    const activeId = state.profile?.id || "";
    const canDelete = state.profiles.length > 1;

    if (!state.profiles.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 5;
      td.className = "muted";
      td.textContent = "Add a language profile to start studying.";
      tr.append(td);
      tbody.append(tr);
    } else {
      for (const prof of state.profiles) {
        const isActive = prof.id === activeId;
        const tr = document.createElement("tr");
        if (isActive) tr.className = "profile-row-active";

        // Col 1: Profile name, Active badge, goal countdown
        const th = document.createElement("th");
        th.scope = "row";
        const nameCell = document.createElement("div");
        nameCell.className = "profile-name-cell";
        const titleRow = document.createElement("div");
        titleRow.className = "row-inline wrap";
        const nameStrong = document.createElement("strong");
        nameStrong.textContent = prof.name;
        titleRow.append(nameStrong);
        if (isActive) {
          const activeBadge = document.createElement("span");
          activeBadge.className = "badge badge-accent";
          activeBadge.textContent = "Active";
          titleRow.append(activeBadge);
        }
        nameCell.append(titleRow);

        const days = computeDaysUntil(prof.goal_date);
        if (prof.goal_title || (days !== null && days >= 0)) {
          const goalLine = document.createElement("div");
          goalLine.className = "muted tiny";
          if (days !== null && days >= 0) {
            goalLine.textContent = `${prof.goal_title || "Goal"} · ${days}d`;
          } else {
            goalLine.textContent = prof.goal_title;
          }
          nameCell.append(goalLine);
        }
        th.append(nameCell);

        // Col 2: Language, CEFR, dialects
        const tdLang = document.createElement("td");
        tdLang.dataset.label = "Language";
        const langCell = document.createElement("div");
        langCell.className = "profile-lang-cell";
        const langBadge = document.createElement("span");
        langBadge.className = "badge badge-quiet";
        langBadge.textContent = `${String(prof.target_lang || "es").toUpperCase()} · ${prof.cefr_level || "A2"}`;
        langCell.append(langBadge);
        const dialectSummary = formatDialectSummary(prof);
        if (dialectSummary) {
          const dSub = document.createElement("span");
          dSub.className = "muted tiny";
          dSub.textContent = dialectSummary;
          langCell.append(dSub);
        }
        tdLang.append(langCell);

        // Col 3: Direct Deck link for this profile (review separately + jump to cards)
        const tdDeck = document.createElement("td");
        tdDeck.dataset.label = "Deck";
        const deckCell = document.createElement("div");
        deckCell.className = "profile-deck-cell";

        const dueCount = Number(prof.due_count ?? 0);
        const cardCount = Number(prof.card_count ?? 0);

        const deckLink = document.createElement("a");
        deckLink.className = "btn btn-secondary btn-sm profile-deck-link";
        deckLink.href = `#tab=review&profile=${encodeURIComponent(prof.id)}`;
        deckLink.dataset.focusKey = `prof-deck:${prof.id}`;
        deckLink.setAttribute("aria-label", `Open ${prof.name} deck`);
        const dlSpan = document.createElement("span");
        dlSpan.textContent = "Open Deck";
        deckLink.append(dlSpan);
        if (dueCount > 0) {
          const duePill = document.createElement("span");
          duePill.className = "tb-count tb-count-accent";
          const inner = document.createElement("span");
          inner.textContent = String(dueCount);
          duePill.append(inner);
          deckLink.append(duePill);
        }
        deckLink.addEventListener("click", (e) => {
          if (!isPlainLeftClick(e)) return;
          e.preventDefault();
          actions.openProfileDeck?.(prof.id, { view: "study" });
        });

        const cardsLink = document.createElement("a");
        cardsLink.className = "profile-cards-link muted tiny num";
        cardsLink.href = `#tab=review&profile=${encodeURIComponent(prof.id)}&view=cards`;
        cardsLink.textContent = `${cardCount} card${cardCount === 1 ? "" : "s"}`;
        cardsLink.addEventListener("click", (e) => {
          if (!isPlainLeftClick(e)) return;
          e.preventDefault();
          actions.openProfileDeck?.(prof.id, { view: "cards" });
        });

        deckCell.append(deckLink, cardsLink);
        tdDeck.append(deckCell);

        // Col 4: Daily New Limit
        const tdPace = document.createElement("td");
        tdPace.dataset.label = "Daily New";
        tdPace.className = "num";
        tdPace.textContent = `${prof.daily_new_limit || 12} / day`;

        // Col 5: Actions
        const tdAct = document.createElement("td");
        tdAct.dataset.label = "Actions";
        tdAct.className = "actions-col";
        const rowActions = document.createElement("div");
        rowActions.className = "row-actions";

        if (!isActive) {
          const actBtn = document.createElement("button");
          actBtn.type = "button";
          actBtn.className = "btn btn-ghost btn-sm";
          actBtn.dataset.focusKey = `prof-use:${prof.id}`;
          const aSpan = document.createElement("span");
          aSpan.textContent = "Set Active";
          actBtn.append(aSpan);
          actBtn.addEventListener("click", () => activateProfileById(prof.id));
          rowActions.append(actBtn);
        }

        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "btn btn-ghost btn-sm";
        editBtn.dataset.focusKey = `prof-edit:${prof.id}`;
        const eSpan = document.createElement("span");
        eSpan.textContent = "Edit";
        editBtn.append(eSpan);
        editBtn.addEventListener("click", () => actions.openProfileDialog?.("edit", prof));
        rowActions.append(editBtn);

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn-icon btn-icon-danger";
        delBtn.dataset.focusKey = `prof-del:${prof.id}`;
        delBtn.disabled = !canDelete;
        delBtn.title = canDelete ? `Delete ${prof.name}` : "Keep at least one profile";
        delBtn.setAttribute("aria-label", `Delete profile ${prof.name}`);
        delBtn.append(tbIcon("trash", "sm"));
        delBtn.addEventListener("click", () => confirmDeleteProfile(prof));
        rowActions.append(delBtn);

        tdAct.append(rowActions);
        tr.append(th, tdLang, tdDeck, tdPace, tdAct);
        tbody.append(tr);
      }
    }

    // Active profile notes & export summary card
    const active = state.profile;
    if (active) {
      $("profile-active-heading").textContent = active.name;
      $("profile-active-badge").textContent = `${String(active.target_lang || "es").toUpperCase()} · ${active.cefr_level || "A2"}`;
      const parts = [
        `Speak: ${active.spoken_dialect}`,
        `Listen: ${active.listening_dialect}`,
        `Level: ${active.cefr_level}`,
      ];
      if (active.secondary_lang) parts.push(`Survival: ${String(active.secondary_lang).toUpperCase()}`);
      $("profile-active-dialects").textContent = parts.join(" · ");
      $("profile-detail-notes").textContent = active.notes || "No background notes yet.";
      const qs = `profile_id=${encodeURIComponent(active.id)}`;
      $("profile-export-json-link").setAttribute("href", `/api/export?format=json&${qs}`);
      $("profile-export-csv-link").setAttribute("href", `/api/export?format=csv&${qs}`);
    }
  };

  preserveViewportState(
    scroller,
    () => {
      if (tableWrap) {
        preserveViewportState(tableWrap, renderBody, { focusContainer: panel });
      } else {
        renderBody();
      }
    },
    { focusContainer: panel },
  );
}

export function wireProfileEvents() {
  $("add-profile-btn").addEventListener("click", () => actions.openProfileDialog?.("new"));
  $("open-placement-btn").addEventListener("click", () =>
    actions.openPlacementDialog?.(state.profile?.id || ""),
  );
}
