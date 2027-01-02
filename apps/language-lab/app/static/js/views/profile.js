import {
  confirmDialog,
  createCardActions,
  flushPendingUndoCommits,
  preserveViewportState,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { cancelRecording } from "../audio.js";
import { $, computeDaysUntil, setCountBadge } from "../dom.js";
import { actions, getActiveProfile, refs, state } from "../state.js";

// ── Shared Active-Profile Switcher Bar & TAB 3: PROFILE ──────────────────────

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

export function renderWorkspaceProfileBar() {
  const bar = $("workspace-profile-bar");
  const chipsHost = $("workspace-profile-chips");
  const pickerLabel = $("profile-picker-label");
  const pickerDue = $("profile-picker-due");
  const pickerList = $("profile-picker-list");
  if (!bar) return;

  const p = getActiveProfile();
  const hasMultiple = state.profiles.length > 1;
  const showBar = Boolean(p && hasMultiple && state.activeTab !== "profile");
  bar.hidden = !showBar;

  if (!p || !hasMultiple) {
    chipsHost?.replaceChildren();
    pickerList?.replaceChildren();
    return;
  }

  if (pickerLabel) {
    const shortName = String(p.name || "").split(/\s*[—–-]\s*/)[0].trim() || p.name;
    pickerLabel.textContent = `${shortName} · ${p.cefr_level || "A2"}`;
  }
  if (pickerDue) {
    const activeDue = Math.max(0, Number(p.due_count ?? 0));
    setCountBadge(pickerDue, activeDue);
    pickerDue.hidden = !state.memoryEnabled || activeDue === 0;
  }

  if (chipsHost) {
    chipsHost.replaceChildren();
    for (const prof of state.profiles) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "tb-chip";
      chip.setAttribute("aria-pressed", String(prof.id === p.id));
      const label = document.createElement("span");
      label.textContent = prof.name;
      chip.append(label);
      const due = Math.max(0, Number(prof.due_count ?? 0));
      if (state.memoryEnabled && due > 0) {
        const cnt = document.createElement("span");
        cnt.className = "tb-count";
        const inner = document.createElement("span");
        inner.textContent = String(due);
        cnt.append(inner);
        chip.append(cnt);
      }
      chip.addEventListener("click", () => {
        if (prof.id === p.id) return;
        void actions.switchActiveProfile?.(prof.id);
      });
      chipsHost.append(chip);
    }
  }

  if (pickerList) {
    pickerList.replaceChildren();
    for (const prof of state.profiles) {
      const item = document.createElement("button");
      item.type = "button";
      item.className = `list-item-card interactive profile-picker-item${prof.id === p.id ? " active" : ""}`;
      item.setAttribute("aria-pressed", String(prof.id === p.id));

      const topRow = document.createElement("div");
      topRow.className = "row-between";
      const nameEl = document.createElement("strong");
      nameEl.textContent = prof.name;
      const rightBadges = document.createElement("div");
      rightBadges.className = "row-inline";
      const lvl = document.createElement("span");
      lvl.className = "badge badge-quiet";
      lvl.textContent = `${String(prof.target_lang || "es").toUpperCase()} · ${prof.cefr_level || "A2"}`;
      rightBadges.append(lvl);
      const due = Math.max(0, Number(prof.due_count ?? 0));
      if (state.memoryEnabled && due > 0) {
        const cnt = document.createElement("span");
        cnt.className = "tb-count tb-count-accent";
        const inner = document.createElement("span");
        inner.textContent = String(due);
        cnt.append(inner);
        rightBadges.append(cnt);
      }
      topRow.append(nameEl, rightBadges);

      const subRow = document.createElement("div");
      subRow.className = "muted tiny";
      subRow.textContent = `Speak: ${prof.spoken_dialect} · Listen: ${prof.listening_dialect}`;

      item.append(topRow, subRow);
      item.addEventListener("click", () => {
        actions.closeDialogById?.("profile-picker-dialog");
        if (prof.id === p.id) return;
        void actions.switchActiveProfile?.(prof.id);
      });
      pickerList.append(item);
    }
  }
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
  state.activeVideo = null;
  state.pendingAutoLoop = null;
  state.activeDrill = null;
  state.drills = [];
  state.attempts = [];
  state.troubleSpots = [];
  state.freeSpeakMode = false;
  state.speakSoundFilter = "";
  const speakRes = $("speak-result-host");
  if (speakRes) {
    speakRes.hidden = true;
    speakRes.replaceChildren();
  }
  const speakTimer = $("speak-timer");
  if (speakTimer) {
    speakTimer.classList?.remove("is-recording");
    speakTimer.textContent = "0:00";
    speakTimer.hidden = true;
  }
  const theater = $("video-theater");
  if (theater) theater.hidden = true;
}

export async function loadProfiles() {
  try {
    const data = await apiJson("/api/profiles");
    state.profiles = data.profiles || [];
    state.profile = data.active_profile || state.profiles[0] || null;
    if (data.presets) state.presets = data.presets;
    actions.syncProfileChrome?.();
    renderProfilesTab();
  } catch (err) {
    showToast(err.message || "Could not load language profiles.", { tone: "danger" });
  }
}

export async function activateProfileById(profileId) {
  flushPendingUndoCommits({ keepalive: true });
  resetTransientProfileViews();
  try {
    const res = await apiJson(`/api/profiles/${encodeURIComponent(profileId)}/activate`, {
      method: "POST",
    });
    state.profile = res.active_profile || res.profile || state.profile;
    state.profiles = res.profiles || state.profiles;
    actions.syncProfileChrome?.();
    renderProfilesTab();
    if (refs.advisorDrawer?.isOpen()) {
      actions.loadTutorThreads?.();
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
    message:
      "This permanently deletes this language profile, its videos, and speaking drills. Cards already saved in Memory remain in Memory.",
    confirmLabel: "Delete Profile",
    danger: true,
  });
  if (!ok) return;
  flushPendingUndoCommits({ keepalive: true });
  try {
    const wasActive = state.profile?.id === prof.id;
    const res = await apiJson(`/api/profiles/${encodeURIComponent(prof.id)}`, {
      method: "DELETE",
    });
    state.profile = res.active_profile || null;
    state.profiles = res.profiles || [];
    if (wasActive) {
      resetTransientProfileViews();
    }
    actions.syncProfileChrome?.();
    renderProfilesTab();
    if (refs.advisorDrawer?.isOpen()) {
      actions.loadTutorThreads?.();
    }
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
    const memBase = state.memoryOrigin ? state.memoryOrigin.replace(/\/+$/, "") : "";

    if (!state.profiles.length) {
      const tr = document.createElement("tr");
      tr.className = "profile-empty-row";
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
        tr.dataset.profileRow = "true";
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

        // Col 3: Memory deck link for this profile
        const tdDeck = document.createElement("td");
        tdDeck.className = "profile-col-deck";
        tdDeck.dataset.label = "Deck";
        const deckCell = document.createElement("div");
        deckCell.className = "profile-deck-cell";

        const dueCount = Number(prof.due_count ?? 0);
        const cardCount = Number(prof.card_count ?? 0);

        if (state.memoryEnabled && memBase) {
          const cardsCount = document.createElement("span");
          cardsCount.className = "muted tiny num profile-deck-count";
          cardsCount.textContent = `${cardCount} card${cardCount === 1 ? "" : "s"}`;

          const sep = document.createElement("span");
          sep.className = "muted tiny profile-deck-sep";
          sep.setAttribute("aria-hidden", "true");
          sep.textContent = "·";

          const deckLink = document.createElement("a");
          deckLink.className = "profile-deck-link";
          deckLink.href = `${memBase}/#tab=review&deck=${encodeURIComponent(prof.name)}`;
          deckLink.target = "_blank";
          deckLink.rel = "noopener noreferrer";
          deckLink.dataset.focusKey = `prof-deck:${prof.id}`;
          deckLink.setAttribute("aria-label", `Review ${prof.name} in Memory`);
          const dlSpan = document.createElement("span");
          dlSpan.textContent = "Open in Memory";
          deckLink.append(dlSpan);
          if (dueCount > 0) {
            const duePill = document.createElement("span");
            duePill.className = "tb-count tb-count-accent";
            const inner = document.createElement("span");
            inner.textContent = String(dueCount);
            duePill.append(inner);
            deckLink.append(duePill);
          }
          deckLink.append(tbIcon("external", "sm"));

          deckCell.append(cardsCount, sep, deckLink);
        } else {
          const wrap = document.createElement("div");
          wrap.className = "profile-memory-disconnected";
          const muted = document.createElement("span");
          muted.className = "muted tiny";
          muted.textContent = "Memory not connected";
          const hint = document.createElement("span");
          hint.className = "muted tiny profile-memory-hint";
          hint.textContent =
            "Configure Memory app bridge in Settings → Data & AI to sync FSRS flashcards.";
          wrap.append(muted, hint);
          deckCell.append(wrap);
        }
        tdDeck.append(deckCell);

        // Col 4: Daily New Limit
        const tdPace = document.createElement("td");
        tdPace.dataset.label = "Daily New";
        tdPace.className = "num profile-col-pace";
        tdPace.textContent = `${prof.daily_new_limit || 12} / day`;

        // Col 5: Actions (<= 3 actions inline on desktop table, flush .tb-card-actions on mobile cards)
        const tdAct = document.createElement("td");
        tdAct.dataset.label = "Actions";
        tdAct.className = "actions-col profile-col-actions";

        /** @type {import("toolbox-ui").CardPrimaryAction[]} */
        const profileActions = [];
        if (!isActive) {
          profileActions.push({
            label: "Set Active",
            icon: "check",
            variant: "primary",
            dataset: { focusKey: `prof-use:${prof.id}` },
            onClick: () => activateProfileById(prof.id),
          });
        }
        profileActions.push(
          {
            label: "Edit",
            icon: "edit",
            ariaLabel: `Edit profile ${prof.name}`,
            title: `Edit ${prof.name}`,
            dataset: { focusKey: `prof-edit:${prof.id}` },
            onClick: () => actions.openProfileDialog?.("edit", prof),
          },
          {
            label: "Delete",
            icon: "trash",
            variant: "danger",
            disabled: !canDelete,
            ariaLabel: `Delete profile ${prof.name}`,
            title: canDelete ? `Delete ${prof.name}` : "Keep at least one profile",
            dataset: { focusKey: `prof-del:${prof.id}` },
            onClick: () => confirmDeleteProfile(prof),
          },
        );

        const rowActions = createCardActions({
          ariaLabel: `Actions for ${prof.name}`,
          primary: profileActions,
          className: "profile-row-actions",
        });

        tdAct.append(rowActions);
        tr.append(th, tdLang, tdDeck, tdPace, tdAct);
        tbody.append(tr);
      }
    }

    // Active profile notes summary card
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
  $("profile-picker-btn")?.addEventListener("click", () => {
    actions.openDialogById?.("profile-picker-dialog");
  });
  $("profile-picker-manage-btn")?.addEventListener("click", () => {
    actions.closeDialogById?.("profile-picker-dialog");
    actions.switchTab?.("profile");
  });
}
