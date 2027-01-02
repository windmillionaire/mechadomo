import {
  attachAutofillPane,
  closeActionMenu,
  closeDialog,
  confirmDialog,
  createCardActions,
  createQueryEpoch,
  flushPendingUndoCommits,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { api, tzHeaders } from "./api.js";
import {
  confirmLeavePracticeTestIfNeeded,
  openPreview,
  renderArtifacts,
} from "./artifacts.js";
import {
  renderPinnedTrigger,
  renderTurns,
  scrollToAndHighlightTurn,
  startRunningTopicPoll,
  stopRunningTopicPoll,
} from "./chat.js";
import {
  closePopover,
  els,
  getActiveTutorMode,
  openTutorChat,
  setMobileView,
  setWorkspaceTab,
  syncComposerBusyControls,
  syncTutorForTopicEntry,
  syncTutorModeControls,
  updateComposerPlaceholder,
} from "./dom.js";
import { hideSelectionPopover } from "./markdown.js";
import { resetMistakesViewState } from "./mistakes.js";
import {
  ERROR_LOG_PATH,
  STUDY_LEVEL_ORDER,
  STUDY_SHEET_PATH,
  VISIBLE_TOPICS_LIMIT,
  cleanPreviewText,
  formatRelativeTime,
  formatShortStudyLevelLabel,
  inferTopicTitle,
  normalizeStudyLevelKey,
  readHashState,
  state,
  syncUrlHash,
} from "./state.js";
import {
  clearStagedFiles,
  renderPendingAttachments,
  renderUploads,
  uploadFileList,
} from "./uploads.js";

let selectTopicSeq = 0;
let searchDebounceTimer = null;
let searchRequestSeq = 0;
let _creatingTopicPromise = null;
let _topicAutofillCtrl = null;
const topicNotesEpoch = createQueryEpoch();
let topicNotesLoadedTopicId = "";

const GENERIC_COURSE_PREFIXES = new Set([
  "exam",
  "quiz",
  "test",
  "homework",
  "hw",
  "study",
  "notes",
  "chapter",
  "ch",
  "unit",
  "week",
  "lecture",
  "practice",
  "review",
  "lab",
  "module",
  "problem",
  "assignment",
]);

export function extractTopicCoursePrefix(title) {
  const raw = String(title || "").trim();
  if (!raw) return "";
  const match = raw.match(/^([^:—–-]{2,24}?)(?:\s*[:—–]\s*|\s+-\s+).+$/);
  if (!match) return "";
  const prefix = match[1].replace(/\s+/g, " ").trim();
  if (prefix.length < 2 || prefix.length > 24) return "";
  const words = prefix.split(/\s+/);
  if (words.length > 3) return "";
  if (GENERIC_COURSE_PREFIXES.has(prefix.toLowerCase())) return "";
  return prefix;
}

export function extractTopicFilterFacets(topics) {
  const levelCounts = new Map();
  const courseCounts = new Map();
  const courseLabels = new Map();

  for (const t of topics || []) {
    const lvl = normalizeStudyLevelKey(t?.level);
    if (lvl) {
      levelCounts.set(lvl, (levelCounts.get(lvl) || 0) + 1);
    }
    const prefix = extractTopicCoursePrefix(t?.title);
    if (prefix) {
      const key = prefix.toLowerCase();
      if (!courseLabels.has(key)) courseLabels.set(key, prefix);
      courseCounts.set(key, (courseCounts.get(key) || 0) + 1);
    }
  }

  const levels = STUDY_LEVEL_ORDER
    .filter((id) => levelCounts.has(id))
    .map((id) => ({
      id,
      label: formatShortStudyLevelLabel(id),
      count: levelCounts.get(id) || 0,
    }));

  const courses = [...courseCounts.entries()]
    .filter(([, count]) => count >= 2)
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, 6)
    .map(([key, count]) => ({
      id: key,
      label: courseLabels.get(key) || key,
      count,
    }));

  return {
    levels: levels.length >= 2 ? levels : [],
    courses,
  };
}

export function filterTopicsList(topics, { query = "", level = "", course = "" } = {}) {
  const cleanQuery = String(query || "").trim().toLowerCase();
  const cleanLevel = normalizeStudyLevelKey(level);
  const cleanCourse = String(course || "").trim().toLowerCase();

  return (topics || []).filter((t) => {
    if (cleanLevel && normalizeStudyLevelKey(t?.level) !== cleanLevel) {
      return false;
    }
    if (cleanCourse && extractTopicCoursePrefix(t?.title).toLowerCase() !== cleanCourse) {
      return false;
    }
    if (cleanQuery) {
      const hayTitle = String(t?.title || "").toLowerCase();
      const hayDesc = String(t?.description || "").toLowerCase();
      const hayLevel = formatShortStudyLevelLabel(t?.level).toLowerCase();
      if (!hayTitle.includes(cleanQuery) && !hayDesc.includes(cleanQuery) && !hayLevel.includes(cleanQuery)) {
        return false;
      }
    }
    return true;
  });
}

export function formatTopicCountsLabel(turnCount, uploadCount) {
  const turns = Math.max(0, Number(turnCount) || 0);
  const uploads = Math.max(0, Number(uploadCount) || 0);
  const parts = [`${turns} turn${turns === 1 ? "" : "s"}`];
  if (uploads > 0) {
    parts.push(`${uploads} file${uploads === 1 ? "" : "s"}`);
  }
  return parts.join(" · ");
}

export function bumpSelectTopicSeq() {
  selectTopicSeq += 1;
}

function renderTopicFilterBar() {
  const bar = els.topicLevelFilters;
  if (!bar) return;
  bar.replaceChildren();

  const { levels, courses } = extractTopicFilterFacets(state.topics);

  // Clear stale filters if topics were edited or deleted
  if (state.topicLevelFilter && !levels.some((l) => l.id === state.topicLevelFilter)) {
    state.topicLevelFilter = "";
  }
  if (state.topicCourseFilter && !courses.some((c) => c.id === state.topicCourseFilter)) {
    state.topicCourseFilter = "";
  }

  if (levels.length === 0 && courses.length === 0) {
    bar.hidden = true;
    return;
  }

  const allActive = !state.topicLevelFilter && !state.topicCourseFilter;
  const allChip = document.createElement("button");
  allChip.type = "button";
  allChip.className = "tb-chip topic-filter-chip";
  allChip.setAttribute("aria-pressed", String(allActive));
  const allLbl = document.createElement("span");
  allLbl.textContent = "All";
  const allCnt = document.createElement("span");
  allCnt.className = "topic-filter-count num";
  allCnt.textContent = String(state.topics.length);
  allChip.append(allLbl, allCnt);
  allChip.addEventListener("click", () => {
    state.topicLevelFilter = "";
    state.topicCourseFilter = "";
    renderTopicList();
  });
  bar.append(allChip);

  for (const lvl of levels) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "tb-chip topic-filter-chip";
    chip.dataset.filterLevel = lvl.id;
    const pressed = state.topicLevelFilter === lvl.id;
    chip.setAttribute("aria-pressed", String(pressed));
    const lbl = document.createElement("span");
    lbl.textContent = lvl.label;
    const cnt = document.createElement("span");
    cnt.className = "topic-filter-count num";
    cnt.textContent = String(lvl.count);
    chip.append(lbl, cnt);
    chip.addEventListener("click", () => {
      state.topicLevelFilter = state.topicLevelFilter === lvl.id ? "" : lvl.id;
      renderTopicList();
    });
    bar.append(chip);
  }

  for (const course of courses) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "tb-chip topic-filter-chip";
    chip.dataset.filterCourse = course.id;
    const pressed = state.topicCourseFilter === course.id;
    chip.setAttribute("aria-pressed", String(pressed));
    const lbl = document.createElement("span");
    lbl.textContent = course.label;
    const cnt = document.createElement("span");
    cnt.className = "topic-filter-count num";
    cnt.textContent = String(course.count);
    chip.append(lbl, cnt);
    chip.addEventListener("click", () => {
      state.topicCourseFilter = state.topicCourseFilter === course.id ? "" : course.id;
      renderTopicList();
    });
    bar.append(chip);
  }

  bar.hidden = false;
}

export function renderTopicList() {
  closeActionMenu();
  renderTopicFilterBar();
  const hasAnyTopics = state.topics.length > 0;
  if (els.hubToolbar) els.hubToolbar.hidden = !hasAnyTopics;
  if (els.emptyState) els.emptyState.hidden = hasAnyTopics;
  if (els.topicList) els.topicList.hidden = !hasAnyTopics;

  els.topicList.replaceChildren();
  if (!hasAnyTopics) return;

  const query = String(state.topicSearchQuery || "").trim().toLowerCase();
  const hasFacetFilter = Boolean(state.topicLevelFilter || state.topicCourseFilter);
  const filtered = filterTopicsList(state.topics, {
    query,
    level: state.topicLevelFilter,
    course: state.topicCourseFilter,
  });

  if ((query || hasFacetFilter) && filtered.length === 0) {
    const hasRemoteHits = Boolean(
      query
      && !hasFacetFilter
      && state.searchResults
      && state.searchResults.query.toLowerCase() === query
      && ((state.searchResults.turns?.length || 0) > 0 || (state.searchResults.uploads?.length || 0) > 0),
    );
    if (!hasRemoteHits) {
      const emptyLi = document.createElement("li");
      emptyLi.className = "card topic-filter-empty-card";
      const txt = document.createElement("span");
      txt.className = "muted";
      txt.textContent = state.searchResults?.loading ? "Searching…" : "No matching topics";
      emptyLi.append(txt);
      if (hasFacetFilter) {
        const clearBtn = document.createElement("button");
        clearBtn.type = "button";
        clearBtn.className = "text-btn";
        clearBtn.textContent = "Clear filter";
        clearBtn.addEventListener("click", () => {
          state.topicLevelFilter = "";
          state.topicCourseFilter = "";
          renderTopicList();
        });
        emptyLi.append(clearBtn);
      }
      els.topicList.append(emptyLi);
    }
    return;
  }

  const total = filtered.length;
  const visible = (query || hasFacetFilter || state.showAllTopics)
    ? filtered
    : filtered.slice(0, VISIBLE_TOPICS_LIMIT);

  for (const t of visible) {
    const li = document.createElement("li");
    li.className = "topic-card" + (t.id === state.activeTopicId ? " active" : "");

    const body = document.createElement("div");
    body.className = "topic-card-body";

    const metaRow = document.createElement("div");
    metaRow.className = "topic-card-meta";

    const badgesWrap = document.createElement("div");
    badgesWrap.className = "topic-card-badges";

    const levelShort = formatShortStudyLevelLabel(t.level);
    if (levelShort) {
      const lvlTag = document.createElement("span");
      lvlTag.className = "badge topic-level-tag";
      lvlTag.textContent = levelShort;
      badgesWrap.append(lvlTag);
    }

    const gradedCount = Number(t.graded_test_count || 0);
    if (gradedCount > 0 && t.practice_test_avg !== null && t.practice_test_avg !== undefined) {
      const avg = Math.max(0, Math.min(100, Number(t.practice_test_avg)));
      const masteryBadge = document.createElement("span");
      const toneCls = avg >= 80 ? "badge-ok" : avg >= 60 ? "badge-warm" : "badge-danger";
      masteryBadge.className = `badge ${toneCls} num`;
      masteryBadge.textContent = gradedCount === 1 ? `Score ${avg}%` : `Avg ${avg}%`;
      badgesWrap.append(masteryBadge);
    }

    const openMistakes = Number(t.open_mistakes_count || 0);
    if (openMistakes > 0) {
      const errBadge = document.createElement("span");
      errBadge.className = "badge badge-warm num";
      errBadge.textContent = `${openMistakes} open`;
      errBadge.title = `${openMistakes} open Error Log item${openMistakes === 1 ? "" : "s"}`;
      badgesWrap.append(errBadge);
    }

    const pinnedCount = Number(t.pinned_count || 0);
    if (pinnedCount > 0) {
      const pinBadge = document.createElement("span");
      pinBadge.className = "badge num";
      const pinTxt = document.createElement("span");
      pinTxt.textContent = `${pinnedCount} pinned`;
      pinBadge.append(tbIcon("pin", "sm"), pinTxt);
      badgesWrap.append(pinBadge);
    }

    metaRow.append(badgesWrap);

    const timeText = formatRelativeTime(t.updated_at || t.created_at);
    if (timeText) {
      const timeSpan = document.createElement("span");
      timeSpan.className = "topic-time num";
      timeSpan.textContent = timeText;
      metaRow.append(timeSpan);
    }

    // Keep the open-topic button as the FIRST <button> inside the card so keyboard & smoke flows click it cleanly
    const heading = document.createElement("h3");
    heading.className = "topic-card-title-wrap";
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "topic-card-open";
    openBtn.dataset.topicId = t.id;
    const titleSpan = document.createElement("span");
    titleSpan.className = "topic-title";
    titleSpan.textContent = t.title;
    openBtn.append(titleSpan);
    openBtn.addEventListener("click", () => {
      void selectTopic(t.id, { pushHistory: true });
    });
    heading.append(openBtn);

    body.append(metaRow, heading);

    const descText = String(t.description || "").trim();
    if (descText) {
      const descP = document.createElement("p");
      descP.className = "topic-card-desc";
      descP.textContent = descText;
      body.append(descP);
    }

    const countsParts = [formatTopicCountsLabel(t.turn_count, t.upload_count)];
    const testCount = Number(t.practice_test_count || 0);
    const otherArtCount = Math.max(0, Number(t.artifact_count || 0) - testCount);
    if (testCount > 0) {
      countsParts.push(`${testCount} test${testCount === 1 ? "" : "s"}`);
    }
    if (otherArtCount > 0) {
      countsParts.push(`${otherArtCount} tool${otherArtCount === 1 ? "" : "s"}`);
    }
    const countsEl = document.createElement("div");
    countsEl.className = "topic-counts num";
    countsEl.textContent = countsParts.join(" · ");
    body.append(countsEl);

    /** @type {import("toolbox-ui").ActionMenuItem[]} */
    const overflowItems = [
      {
        label: "Edit / Rename",
        icon: "edit",
        onSelect: () => openTopicDialog("rename", t),
      },
      {
        label: "Export transcript (.md)",
        icon: "download",
        href: `/api/topics/${encodeURIComponent(t.id)}/export?format=md`,
      },
      { divider: true },
      {
        label: "Delete",
        icon: "trash",
        tone: "danger",
        onSelect: () => {
          void deleteTopicById(t.id, t.title);
        },
      },
    ];

    const actionsBar = createCardActions({
      ariaLabel: `Actions for ${t.title}`,
      moreLabel: `More actions for ${t.title}`,
      primary: [
        {
          label: "Open",
          icon: "arrow-right",
          onClick: () => {
            void selectTopic(t.id, { pushHistory: true });
          },
        },
      ],
      overflow: overflowItems,
    });

    li.append(body, actionsBar);
    els.topicList.append(li);
  }

  const hiddenCount = total - visible.length;
  if (!query && !hasFacetFilter && (hiddenCount > 0 || (state.showAllTopics && total > VISIBLE_TOPICS_LIMIT))) {
    const toggleLi = document.createElement("li");
    toggleLi.className = "topics-toggle-row";
    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "btn btn-secondary btn-sm";
    const sp = document.createElement("span");
    sp.textContent = state.showAllTopics ? "Show less" : `Show ${hiddenCount} More`;
    toggleBtn.append(sp);
    toggleBtn.addEventListener("click", () => {
      state.showAllTopics = !state.showAllTopics;
      renderTopicList();
    });
    toggleLi.append(toggleBtn);
    els.topicList.append(toggleLi);
  }
}

function syncTopicNotesBadge(hasNotes) {
  state.activeTopicHasUserNotes = Boolean(hasNotes);
  if (els.topicNotesBadge) {
    els.topicNotesBadge.hidden = !state.activeTopicHasUserNotes;
  }
  if (els.topicNotesClearBtn) {
    els.topicNotesClearBtn.hidden = !state.activeTopicHasUserNotes;
  }
}

export function resetTopicNotesEditor({ hasNotes = false } = {}) {
  topicNotesEpoch.next();
  topicNotesLoadedTopicId = "";
  if (els.topicNotesDisclosure) {
    els.topicNotesDisclosure.open = false;
  }
  if (els.topicNotesInput) {
    els.topicNotesInput.value = "";
    els.topicNotesInput.disabled = false;
  }
  if (els.topicNotesStatus) {
    els.topicNotesStatus.textContent = "";
  }
  if (els.topicNotesSaveBtn) {
    els.topicNotesSaveBtn.disabled = false;
  }
  if (els.topicNotesClearBtn) {
    els.topicNotesClearBtn.disabled = false;
  }
  syncTopicNotesBadge(hasNotes);
}

async function loadActiveTopicNotes({ force = false } = {}) {
  const topicId = state.activeTopicId;
  if (!topicId || !els.topicNotesInput) return;
  if (!force && topicNotesLoadedTopicId === topicId) return;
  const token = topicNotesEpoch.next();
  if (els.topicNotesStatus) els.topicNotesStatus.textContent = "Loading…";
  els.topicNotesInput.disabled = true;
  if (els.topicNotesSaveBtn) els.topicNotesSaveBtn.disabled = true;
  try {
    const res = await api(`/api/topics/${encodeURIComponent(topicId)}/notes`);
    if (!token.isCurrent() || state.activeTopicId !== topicId) return;
    const notes = String(res?.notes || "");
    topicNotesLoadedTopicId = topicId;
    els.topicNotesInput.value = notes;
    syncTopicNotesBadge(Boolean(notes.trim()));
    if (els.topicNotesStatus) els.topicNotesStatus.textContent = "";
  } catch (err) {
    if (!token.isCurrent() || state.activeTopicId !== topicId) return;
    if (els.topicNotesStatus) els.topicNotesStatus.textContent = err?.message || "Could not load rules.";
  } finally {
    if (token.isCurrent() && state.activeTopicId === topicId) {
      els.topicNotesInput.disabled = false;
      if (els.topicNotesSaveBtn) els.topicNotesSaveBtn.disabled = false;
    }
  }
}

async function saveActiveTopicNotes(nextNotes, { cleared = false } = {}) {
  const topicId = state.activeTopicId;
  if (!topicId || !els.topicNotesInput) return;
  const token = topicNotesEpoch.next();
  if (els.topicNotesSaveBtn) els.topicNotesSaveBtn.disabled = true;
  if (els.topicNotesClearBtn) els.topicNotesClearBtn.disabled = true;
  if (els.topicNotesStatus) els.topicNotesStatus.textContent = "Saving…";
  try {
    const res = await api(`/api/topics/${encodeURIComponent(topicId)}/notes`, {
      method: "PUT",
      body: JSON.stringify({ notes: String(nextNotes ?? "") }),
    });
    if (!token.isCurrent() || state.activeTopicId !== topicId) return;
    const saved = String(res?.notes || "");
    topicNotesLoadedTopicId = topicId;
    els.topicNotesInput.value = saved;
    syncTopicNotesBadge(Boolean(saved.trim()));
    if (els.topicNotesStatus) els.topicNotesStatus.textContent = cleared ? "Cleared" : "Saved";
  } catch (err) {
    if (!token.isCurrent() || state.activeTopicId !== topicId) return;
    const msg = err?.message || "Could not save rules.";
    if (els.topicNotesStatus) els.topicNotesStatus.textContent = msg;
    showToast(msg, { tone: "danger" });
  } finally {
    if (token.isCurrent() && state.activeTopicId === topicId) {
      if (els.topicNotesSaveBtn) els.topicNotesSaveBtn.disabled = false;
      if (els.topicNotesClearBtn) els.topicNotesClearBtn.disabled = false;
    }
  }
}

export function initTopicNotesEditor() {
  els.topicNotesDisclosure?.addEventListener("toggle", () => {
    if (els.topicNotesDisclosure.open && state.activeTopicId) {
      void loadActiveTopicNotes();
    }
  });

  els.topicNotesInput?.addEventListener("input", () => {
    if (els.topicNotesStatus && els.topicNotesStatus.textContent) {
      els.topicNotesStatus.textContent = "";
    }
  });

  els.topicNotesForm?.addEventListener("submit", (e) => {
    e.preventDefault();
    void saveActiveTopicNotes(els.topicNotesInput?.value || "");
  });

  els.topicNotesClearBtn?.addEventListener("click", () => {
    void saveActiveTopicNotes("", { cleared: true });
  });
}

function appendHighlightedText(container, text, query) {
  const raw = String(text || "");
  const q = String(query || "").replace(/\s+/g, " ").trim();
  if (!q) {
    container.append(document.createTextNode(raw));
    return;
  }
  const lower = raw.toLowerCase();
  const qLower = q.toLowerCase();
  let pos = 0;
  while (pos < raw.length) {
    const idx = lower.indexOf(qLower, pos);
    if (idx === -1) {
      container.append(document.createTextNode(raw.slice(pos)));
      break;
    }
    if (idx > pos) {
      container.append(document.createTextNode(raw.slice(pos, idx)));
    }
    const mark = document.createElement("mark");
    mark.textContent = raw.slice(idx, idx + q.length);
    container.append(mark);
    pos = idx + q.length;
  }
}

export function renderSearchResults() {
  const panel = els.searchResultsPanel;
  if (!panel) return;
  panel.replaceChildren();
  const res = state.searchResults;
  const q = String(state.topicSearchQuery || "").trim();
  if (!q || q.length < 2 || !res || res.query.toLowerCase() !== q.toLowerCase()) {
    panel.hidden = true;
    return;
  }
  const turns = Array.isArray(res.turns) ? res.turns : [];
  const uploads = Array.isArray(res.uploads) ? res.uploads : [];
  if (turns.length === 0 && uploads.length === 0) {
    panel.hidden = true;
    return;
  }

  if (turns.length > 0) {
    const group = document.createElement("div");
    group.className = "search-group";
    const lbl = document.createElement("div");
    lbl.className = "search-group-label";
    lbl.textContent = `Messages (${turns.length})`;
    group.append(lbl);
    for (const hit of turns) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "search-hit-btn";
      const topicEl = document.createElement("span");
      topicEl.className = "search-hit-topic";
      if (hit.is_pinned) {
        topicEl.append(tbIcon("pin", "sm"));
      }
      const topicTxt = document.createElement("span");
      topicTxt.textContent = hit.topic_title || "Topic";
      topicEl.append(topicTxt);
      const snipEl = document.createElement("span");
      snipEl.className = "search-hit-snippet";
      appendHighlightedText(snipEl, cleanPreviewText(hit.snippet || ""), q);
      btn.append(topicEl, snipEl);
      btn.addEventListener("click", async () => {
        if (state.activeTopic?.id !== hit.topic_id) {
          const switched = await selectTopic(hit.topic_id, { pushHistory: true });
          if (!switched) return;
        }
        if (state.activeTopic?.id !== hit.topic_id) return;
        openTutorChat();
        scrollToAndHighlightTurn(hit.id);
      });
      group.append(btn);
    }
    panel.append(group);
  }

  if (uploads.length > 0) {
    const group = document.createElement("div");
    group.className = "search-group";
    const lbl = document.createElement("div");
    lbl.className = "search-group-label";
    lbl.textContent = `Files (${uploads.length})`;
    group.append(lbl);
    for (const hit of uploads) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "search-hit-btn";
      const topicEl = document.createElement("span");
      topicEl.className = "search-hit-topic";
      topicEl.textContent = hit.topic_title || "Topic";
      const fileEl = document.createElement("span");
      fileEl.className = "search-hit-snippet";
      appendHighlightedText(fileEl, hit.original_name || hit.filename || "", q);
      btn.append(topicEl, fileEl);
      btn.addEventListener("click", async () => {
        const relPath = `uploads/${hit.filename}`;
        if (state.activeTopic?.id !== hit.topic_id) {
          const switched = await selectTopic(hit.topic_id, { initialPreview: relPath, pushHistory: true });
          if (!switched) return;
        } else {
          const opened = await openPreview(relPath, hit.filename);
          if (!opened) return;
        }
        if (state.activeTopic?.id !== hit.topic_id) return;
        setMobileView("artifact");
      });
      group.append(btn);
    }
    panel.append(group);
  }

  panel.hidden = false;
}

export function scheduleFullTextSearch(rawQuery) {
  if (searchDebounceTimer !== null) {
    clearTimeout(searchDebounceTimer);
    searchDebounceTimer = null;
  }
  const trimmed = String(rawQuery || "").trim();
  if (trimmed.length < 2) {
    searchRequestSeq += 1;
    state.searchResults = null;
    renderSearchResults();
    renderTopicList();
    return;
  }
  const reqId = ++searchRequestSeq;
  state.searchResults = { query: trimmed, topics: [], turns: [], uploads: [], loading: true };
  renderTopicList();
  searchDebounceTimer = setTimeout(async () => {
    searchDebounceTimer = null;
    if (!state.user || reqId !== searchRequestSeq) return;
    try {
      const data = await api(`/api/search?q=${encodeURIComponent(trimmed)}`);
      if (reqId !== searchRequestSeq) return;
      state.searchResults = {
        query: trimmed,
        topics: Array.isArray(data.topics) ? data.topics : [],
        turns: Array.isArray(data.turns) ? data.turns : [],
        uploads: Array.isArray(data.uploads) ? data.uploads : [],
        loading: false,
      };
      renderSearchResults();
      renderTopicList();
    } catch {
      if (reqId !== searchRequestSeq) return;
      state.searchResults = null;
      renderSearchResults();
      renderTopicList();
    }
  }, 220);
}

export function enterTopicsHub({ pushHistory = false, refresh = false } = {}) {
  stopRunningTopicPoll();
  hideSelectionPopover();
  closePopover(els.newArtifactPopover);
  closePopover(els.practicePrintPopover);
  closeActionMenu();
  resetMistakesViewState();
  resetTopicNotesEditor({ hasNotes: false });

  state.activeTopicId = null;
  state.activeTopic = null;
  state.turns = [];
  state.uploads = [];
  state.artifacts = [];
  state.mistakesSummary = null;
  state.activePreviewPath = "";
  state.pendingJumpQid = "";
  state.artifactContext = "";
  state.activeTestDraft = null;
  state.pendingAttachments = [];
  clearStagedFiles();

  if (els.topicsHubView) els.topicsHubView.hidden = false;
  if (els.topicWorkspaceView) els.topicWorkspaceView.hidden = true;
  if (els.activeTopicTitle) els.activeTopicTitle.textContent = "";
  if (els.topicOverviewDesc) {
    els.topicOverviewDesc.textContent = "";
    els.topicOverviewDesc.hidden = true;
  }
  document.title = "Study Studio";
  els.appShell.classList.remove("has-active-topic");
  syncTutorForTopicEntry();
  setWorkspaceTab("overview", { animate: false });
  syncTutorModeControls();
  renderPendingAttachments();
  renderPinnedTrigger();
  renderTopicList();
  renderSearchResults();
  syncUrlHash({ replace: !pushHistory });

  if (refresh && state.user) {
    const seq = selectTopicSeq;
    api("/api/topics")
      .then((res) => {
        if (seq !== selectTopicSeq || !state.user || state.activeTopicId) return;
        state.topics = Array.isArray(res.topics) ? res.topics : state.topics;
        renderTopicList();
      })
      .catch(() => {});
  }
}

export async function leaveTopicToHub({ force = false, pushHistory = true } = {}) {
  if (!force && state.activeTopicId) {
    const ok = await confirmLeavePracticeTestIfNeeded("");
    if (!ok) return false;
  }
  bumpSelectTopicSeq();
  flushPendingUndoCommits({ keepalive: true });
  enterTopicsHub({ pushHistory, refresh: true });
  return true;
}

export async function selectTopic(topicId, { force = false, initialPreview = "", pushHistory = false } = {}) {
  if (!force && topicId !== state.activeTopicId) {
    const ok = await confirmLeavePracticeTestIfNeeded("");
    if (!ok) return false;
  }
  const reqSeq = ++selectTopicSeq;
  flushPendingUndoCommits({ keepalive: true });
  if (reqSeq !== selectTopicSeq || !state.user) return false;
  stopRunningTopicPoll();
  hideSelectionPopover();
  closePopover(els.newArtifactPopover);
  closePopover(els.practicePrintPopover);
  closeActionMenu();
  resetMistakesViewState();
  resetTopicNotesEditor({ hasNotes: false });
  state.activeTopicId = topicId;
  state.activeTopic = null;
  state.activePreviewPath = "";
  state.pendingJumpQid = "";
  state.artifactContext = "";
  state.activeTestDraft = null;
  state.mistakesSummary = null;
  state.pendingAttachments = [];
  clearStagedFiles();
  const data = await api(`/api/topics/${topicId}`);
  if (reqSeq !== selectTopicSeq || !state.user) return false;
  state.activeTopic = data.topic;
  state.turns = data.turns;
  state.uploads = data.uploads;
  state.artifacts = data.artifacts;
  state.mistakesSummary = data.mistakes_summary || null;
  state.artifactToken = data.artifact_token;
  state.artifactOrigin = data.artifact_origin;
  resetTopicNotesEditor({ hasNotes: Boolean(data.has_user_notes) });

  if (els.topicsHubView) els.topicsHubView.hidden = true;
  if (els.topicWorkspaceView) els.topicWorkspaceView.hidden = false;
  if (els.activeTopicTitle) {
    els.activeTopicTitle.textContent = data.topic.title;
    els.activeTopicTitle.title = data.topic.title;
  }
  document.title = `${data.topic.title} — Study Studio`;
  const descText = String(data.topic.description || "").trim();
  if (els.topicOverviewDesc) {
    els.topicOverviewDesc.textContent = descText;
    els.topicOverviewDesc.hidden = !descText;
  }
  els.appShell.classList.add("has-active-topic");
  syncTutorForTopicEntry();
  updateComposerPlaceholder();
  const topicLevel = data.topic.level || state.defaultLevel || "college";
  if (Array.from(els.levelSelect.options).some((o) => o.value === topicLevel)) {
    els.levelSelect.value = topicLevel;
  }
  syncTutorModeControls();

  renderTopicList();
  renderUploads();
  renderPendingAttachments();
  renderTurns();

  let openedInitial = false;
  if (initialPreview) {
    if (initialPreview === ERROR_LOG_PATH) {
      openedInitial = await openPreview(ERROR_LOG_PATH, "Error Log", "", { force: true, skipHash: true });
    } else if (initialPreview === STUDY_SHEET_PATH) {
      openedInitial = await openPreview(STUDY_SHEET_PATH, "Study Sheet", "", { force: true, skipHash: true });
    } else {
      const matchedArt = state.artifacts.find((a) => a.path === initialPreview);
      const matchedUpload = state.uploads.find((u) => `uploads/${u.filename}` === initialPreview);
      if (matchedArt) {
        openedInitial = await openPreview(matchedArt.path, matchedArt.title, matchedArt.updated_at, { force: true, skipHash: true });
      } else if (matchedUpload) {
        openedInitial = await openPreview(initialPreview, matchedUpload.filename, "", { force: true, skipHash: true });
      }
    }
    if (reqSeq !== selectTopicSeq || !state.user) return false;
  }

  if (!openedInitial) {
    setWorkspaceTab("overview", { animate: false });
  }

  renderArtifacts();
  syncUrlHash({ replace: !pushHistory });

  if (data.running && !state.streaming) {
    startRunningTopicPoll(topicId, data.turns);
  }
  return true;
}

export async function deleteTopicById(topicId, title) {
  if (!topicId) return;
  const ok = await confirmDialog({
    title: "Delete topic?",
    message: `Delete topic "${title || "this topic"}" and all its uploaded files and study tools? This cannot be undone.`,
    confirmLabel: "Delete topic",
    cancelLabel: "Cancel",
    danger: true,
  });
  if (!ok) return;
  flushPendingUndoCommits({ keepalive: true });
  try {
    await api(`/api/topics/${topicId}`, { method: "DELETE" });
    const deletedActive = topicId === state.activeTopicId;
    if (deletedActive) {
      selectTopicSeq += 1;
      stopRunningTopicPoll();
      state.activeTopicId = null;
      state.activeTopic = null;
      state.activeTestDraft = null;
    }
    const list = await api("/api/topics");
    state.topics = list.topics;
    if (deletedActive) {
      enterTopicsHub({ pushHistory: false, refresh: false });
    } else {
      renderTopicList();
    }
  } catch (err) {
    showToast(err.message || "Failed to delete topic.", { tone: "danger" });
  }
}

export async function ensureActiveTopicForComposer({ promptText = "", filenames = [] } = {}) {
  if (state.activeTopicId) return state.activeTopicId;
  if (_creatingTopicPromise) return _creatingTopicPromise;

  state.creatingTopic = true;
  syncComposerBusyControls();
  const stagedBackup = state.stagedFiles.map((s) => s.file);
  const allNames = [
    ...filenames,
    ...stagedBackup.map((f) => f.name || ""),
  ].filter(Boolean);
  const title = inferTopicTitle(promptText, allNames);
  const level = els.levelSelect.value || state.defaultLevel || "college";

  _creatingTopicPromise = (async () => {
    const res = await api("/api/topics", {
      method: "POST",
      body: JSON.stringify({
        title,
        prompt: promptText,
        filenames: allNames,
        description: "",
        level,
        tutor_mode: getActiveTutorMode(),
      }),
    });
    state.defaultLevel = res.topic.level || level;
    const list = await api("/api/topics");
    state.topics = list.topics;
    await selectTopic(res.topic.id, { force: true, pushHistory: true });
    if (stagedBackup.length > 0) {
      await uploadFileList(stagedBackup, { throwOnError: true });
    }
    return res.topic.id;
  })();

  try {
    return await _creatingTopicPromise;
  } finally {
    _creatingTopicPromise = null;
    state.creatingTopic = false;
    syncComposerBusyControls();
  }
}

export function openTopicDialog(mode, targetTopic = null) {
  closeActionMenu();
  state.dialogMode = mode;
  const editing = mode === "rename" ? (targetTopic || state.activeTopic) : null;
  state.editingTopicId = editing?.id || "";
  els.topicDialogTitle.textContent = mode === "rename" ? "Edit Topic" : "New Topic";
  els.topicTitleInput.value = editing ? (editing.title || "") : "";
  els.topicDescInput.value = editing ? (editing.description || "") : "";
  const chosenLevel = editing?.level ? editing.level : (state.defaultLevel || "college");
  if (Array.from(els.topicLevelSelect.options).some((o) => o.value === chosenLevel)) {
    els.topicLevelSelect.value = chosenLevel;
  }
  const dialogBody = /** @type {HTMLElement | null} */ (els.topicDialog?.querySelector(".tb-dialog-body"));
  if (dialogBody) dialogBody.style.minBlockSize = "";
  _topicAutofillCtrl?.reset();
  _topicAutofillCtrl?.open({ mode: mode === "rename" ? "manual" : "autofill" });
}

export function initTopicDialog() {
  _topicAutofillCtrl = attachAutofillPane(els.topicDialog, {
    endpoint: "/api/topics/extract",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      if (file) {
        const fd = new FormData();
        if (text) fd.append("text", text);
        fd.append("file", file);
        return {
          method: "POST",
          credentials: "same-origin",
          headers: tzHeaders({ "X-Requested-With": "StudyStudio" }),
          body: fd,
          signal,
        };
      }
      return {
        method: "POST",
        credentials: "same-origin",
        headers: tzHeaders({ "Content-Type": "application/json", "X-Requested-With": "StudyStudio" }),
        body: JSON.stringify({ text }),
        signal,
      };
    },
    onExtracted: (data) => {
      const fields = data?.fields || data || {};
      const touched = [];
      if (fields.title) {
        els.topicTitleInput.value = String(fields.title).trim().slice(0, 120);
        touched.push(els.topicTitleInput);
      }
      if (fields.level && Array.from(els.topicLevelSelect.options).some((o) => o.value === fields.level)) {
        els.topicLevelSelect.value = fields.level;
        touched.push(els.topicLevelSelect);
      }
      if (fields.description) {
        els.topicDescInput.value = String(fields.description).trim().slice(0, 240);
        touched.push(els.topicDescInput);
      }
      return touched;
    },
  });

  els.topicDialogClose?.addEventListener("click", () => closeDialog(els.topicDialog, "cancel"));
  els.topicCancelBtn?.addEventListener("click", () => closeDialog(els.topicDialog, "cancel"));
  els.topicDialog?.addEventListener("close", () => {
    const dialogBody = /** @type {HTMLElement | null} */ (els.topicDialog.querySelector(".tb-dialog-body"));
    if (dialogBody) dialogBody.style.minBlockSize = "";
    _topicAutofillCtrl?.reset();
  });

  els.topicForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const autofillPane = els.topicDialog.querySelector('[data-pane="autofill"]');
    if (autofillPane && !autofillPane.hidden) {
      _topicAutofillCtrl.runExtract();
      return;
    }
    const title = els.topicTitleInput.value.trim();
    const description = els.topicDescInput.value.trim();
    const level = els.topicLevelSelect.value || state.defaultLevel || "college";
    if (!title) {
      els.topicTitleInput.focus();
      _topicAutofillCtrl.setStatus("Enter a topic or class name first.", { tone: "danger" });
      return;
    }

    closeDialog(els.topicDialog, "save");
    try {
      const targetId = state.editingTopicId || state.activeTopicId;
      if (state.dialogMode === "rename" && targetId) {
        const res = await api(`/api/topics/${targetId}`, {
          method: "PATCH",
          body: JSON.stringify({ title, description, level }),
        });
        state.defaultLevel = res.topic.level || level;
        if (targetId === state.activeTopicId) {
          state.activeTopic = res.topic;
          if (els.activeTopicTitle) {
            els.activeTopicTitle.textContent = res.topic.title;
            els.activeTopicTitle.title = res.topic.title;
          }
          document.title = `${res.topic.title} — Study Studio`;
          const descText = String(res.topic.description || "").trim();
          if (els.topicOverviewDesc) {
            els.topicOverviewDesc.textContent = descText;
            els.topicOverviewDesc.hidden = !descText;
          }
          if (Array.from(els.levelSelect.options).some((o) => o.value === res.topic.level)) {
            els.levelSelect.value = res.topic.level;
          }
          updateComposerPlaceholder();
        }
        const list = await api("/api/topics");
        state.topics = list.topics;
        renderTopicList();
      } else {
        const ok = await confirmLeavePracticeTestIfNeeded("");
        if (!ok) return;
        const res = await api("/api/topics", {
          method: "POST",
          body: JSON.stringify({ title, description, level }),
        });
        state.defaultLevel = res.topic.level || level;
        const list = await api("/api/topics");
        state.topics = list.topics;
        await selectTopic(res.topic.id, { force: true, pushHistory: true });
      }
    } catch (err) {
      showToast(err.message || "Could not save topic.", { tone: "danger" });
    }
  });
}

export async function loadInitialTopics() {
  const list = await api("/api/topics");
  state.topics = Array.isArray(list.topics) ? list.topics : [];
  renderTopicList();
  const hash = readHashState();
  if (hash.topic && state.topics.some((t) => t.id === hash.topic)) {
    const switched = await selectTopic(hash.topic, {
      force: true,
      initialPreview: hash.preview || "",
      pushHistory: false,
    });
    if (switched && hash.turn) {
      openTutorChat();
      scrollToAndHighlightTurn(hash.turn);
    }
  } else {
    enterTopicsHub({ pushHistory: false, refresh: false });
  }
}
