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

export function hasPlacementReport(placement) {
  if (!placement || typeof placement !== "object") return false;
  return Boolean(
    String(placement.cefr_level || "").trim() ||
      String(placement.summary || "").trim() ||
      (Array.isArray(placement.strengths) && placement.strengths.length > 0) ||
      (Array.isArray(placement.focus_areas) && placement.focus_areas.length > 0),
  );
}

export function renderPlacementReport(container, placement) {
  if (!container) return;
  container.replaceChildren();
  if (!hasPlacementReport(placement)) return;

  const head = document.createElement("div");
  head.className = "row-inline wrap";
  if (placement.cefr_level) {
    const levelPill = document.createElement("span");
    levelPill.className = "pill pill-ok";
    levelPill.textContent = `Calibrated Level: ${placement.cefr_level}`;
    head.append(levelPill);
  }
  const recDaily = Number(placement.recommended_daily_new || 0);
  if (recDaily > 0) {
    const paceBadge = document.createElement("span");
    paceBadge.className = "badge num";
    paceBadge.textContent = `Recommended: ${recDaily} new / day`;
    head.append(paceBadge);
  }
  if (head.childElementCount > 0) container.append(head);

  if (placement.summary) {
    const sum = document.createElement("p");
    sum.className = "small-copy placement-summary";
    sum.textContent = String(placement.summary);
    container.append(sum);
  }

  const strengths = Array.isArray(placement.strengths)
    ? placement.strengths.map((x) => String(x || "").trim()).filter(Boolean)
    : [];
  const focusAreas = Array.isArray(placement.focus_areas)
    ? placement.focus_areas.map((x) => String(x || "").trim()).filter(Boolean)
    : [];

  if (strengths.length || focusAreas.length) {
    const cols = document.createElement("div");
    cols.className = "placement-cols";

    if (strengths.length) {
      const col = document.createElement("div");
      col.className = "placement-col";
      const title = document.createElement("div");
      title.className = "placement-col-title";
      title.textContent = "Strengths";
      const ul = document.createElement("ul");
      ul.className = "placement-list";
      for (const item of strengths) {
        const li = document.createElement("li");
        li.textContent = item;
        ul.append(li);
      }
      col.append(title, ul);
      cols.append(col);
    }

    if (focusAreas.length) {
      const col = document.createElement("div");
      col.className = "placement-col";
      const title = document.createElement("div");
      title.className = "placement-col-title";
      title.textContent = "Focus Areas";
      const ul = document.createElement("ul");
      ul.className = "placement-list";
      for (const item of focusAreas) {
        const li = document.createElement("li");
        li.textContent = item;
        ul.append(li);
      }
      col.append(title, ul);
      cols.append(col);
    }

    container.append(cols);
  }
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
        tdLang.className = "profile-col-lang";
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
        tdDeck.className = "profile-col-deck";
        tdDeck.dataset.label = "Deck";
        const deckCell = document.createElement("div");
        deckCell.className = "profile-deck-cell";

        const dueCount = Number(prof.due_count ?? 0);
        const cardCount = Number(prof.card_count ?? 0);

        const deckLink = document.createElement("a");
        deckLink.className = `btn ${isActive ? "btn-primary" : "btn-secondary"} btn-sm profile-deck-link`;
        deckLink.href = `#tab=review&profile=${encodeURIComponent(prof.id)}`;
        deckLink.dataset.focusKey = `prof-deck:${prof.id}`;
        deckLink.setAttribute("aria-label", `Open ${prof.name} deck`);
        const dlSpan = document.createElement("span");
        dlSpan.textContent = "Open Deck";
        deckLink.append(dlSpan);
        if (dueCount > 0) {
          const duePill = document.createElement("span");
          duePill.className = isActive ? "tb-count" : "tb-count tb-count-accent";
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
        cardsLink.className = "btn btn-secondary btn-sm profile-cards-link num";
        cardsLink.href = `#tab=review&profile=${encodeURIComponent(prof.id)}&view=cards`;
        const clSpan = document.createElement("span");
        clSpan.textContent = `${cardCount} Card${cardCount === 1 ? "" : "s"}`;
        cardsLink.append(clSpan);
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
        tdPace.className = "num profile-col-pace";
        tdPace.textContent = `${prof.daily_new_limit || 12} / day`;

        // Col 5: Actions
        const tdAct = document.createElement("td");
        tdAct.dataset.label = "Actions";
        tdAct.className = "actions-col profile-col-actions";
        const rowActions = document.createElement("div");
        rowActions.className = "row-actions profile-row-actions";

        if (!isActive) {
          const actBtn = document.createElement("button");
          actBtn.type = "button";
          actBtn.className = "btn btn-secondary btn-sm profile-set-active-btn";
          actBtn.dataset.focusKey = `prof-use:${prof.id}`;
          const aSpan = document.createElement("span");
          aSpan.textContent = "Set Active";
          actBtn.append(aSpan);
          actBtn.addEventListener("click", () => activateProfileById(prof.id));
          rowActions.append(actBtn);
        }

        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "btn btn-ghost btn-sm profile-edit-btn";
        editBtn.dataset.focusKey = `prof-edit:${prof.id}`;
        editBtn.setAttribute("aria-label", `Edit profile ${prof.name}`);
        editBtn.title = `Edit ${prof.name}`;
        const eSpan = document.createElement("span");
        eSpan.className = "profile-edit-label";
        eSpan.textContent = "Edit";
        editBtn.append(tbIcon("edit", "sm"), eSpan);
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

      const interestsHost = $("profile-interests-list");
      if (interestsHost) {
        interestsHost.replaceChildren();
        const interests = Array.isArray(active.interests)
          ? active.interests.map((x) => String(x || "").trim()).filter(Boolean)
          : [];
        if (interests.length) {
          for (const topic of interests) {
            const chip = document.createElement("span");
            chip.className = "badge";
            chip.textContent = topic;
            interestsHost.append(chip);
          }
        } else {
          const empty = document.createElement("span");
          empty.className = "muted small-copy";
          empty.textContent = "No topics added yet.";
          interestsHost.append(empty);
        }
      }

      const placementSec = $("profile-placement-section");
      const placementHost = $("profile-placement-report");
      const placementDate = $("profile-placement-date");
      if (placementSec && placementHost) {
        if (hasPlacementReport(active.placement)) {
          placementSec.hidden = false;
          if (placementDate) {
            const evalAt = String(active.placement?.evaluated_at || "").slice(0, 10);
            placementDate.textContent = evalAt ? `Calibrated ${evalAt}` : "";
          }
          renderPlacementReport(placementHost, active.placement);
        } else {
          placementSec.hidden = true;
          placementHost.replaceChildren();
          if (placementDate) placementDate.textContent = "";
        }
      }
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
  $("profile-edit-interests-btn")?.addEventListener("click", () => {
    if (!state.profile) return;
    actions.openProfileDialog?.("edit", state.profile, { focusField: "interests" });
  });
}
