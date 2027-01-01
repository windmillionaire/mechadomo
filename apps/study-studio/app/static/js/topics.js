import {
  attachAutofillPane,
  closeDialog,
  confirmDialog,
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
  renderPinnedPopover,
  renderTurns,
  scrollToAndHighlightTurn,
  startRunningTopicPoll,
  stopRunningTopicPoll,
} from "./chat.js";
import {
  closePopover,
  els,
  getActiveTutorMode,
  setArtifactPaneCollapsed,
  setDrawerOpen,
  setMobileView,
  syncComposerBusyControls,
  syncEffortVisibility,
  syncTopicTuneSummary,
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
  renderTopicFilterBar();
  els.topicList.replaceChildren();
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
      emptyLi.className = "sidebar-empty-hint topic-filter-empty";
      const txt = document.createElement("span");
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
  let visible = (query || hasFacetFilter || state.showAllTopics)
    ? filtered
    : filtered.slice(0, VISIBLE_TOPICS_LIMIT);
  if (!query && !hasFacetFilter && !state.showAllTopics && state.activeTopicId && !visible.some((t) => t.id === state.activeTopicId)) {
    const active = filtered.find((t) => t.id === state.activeTopicId);
    if (active) visible = [...visible, active];
  }

  for (const t of visible) {
    const li = document.createElement("li");
    li.className = "topic-row" + (t.id === state.activeTopicId ? " active" : "");

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "topic-item";
    const levelShort = formatShortStudyLevelLabel(t.level);
    const countsLabel = formatTopicCountsLabel(t.turn_count, t.upload_count);
    btn.title = [t.title, levelShort, countsLabel, t.description].filter(Boolean).join(" — ");

    const topRow = document.createElement("span");
    topRow.className = "topic-item-top";

    const titleSpan = document.createElement("span");
    titleSpan.className = "topic-title";
    titleSpan.textContent = t.title;
    topRow.append(titleSpan);

    const timeText = formatRelativeTime(t.updated_at || t.created_at);
    if (timeText) {
      const timeSpan = document.createElement("span");
      timeSpan.className = "topic-time num";
      timeSpan.textContent = timeText;
      topRow.append(timeSpan);
    }

    const metaRow = document.createElement("span");
    metaRow.className = "topic-item-meta";
    if (levelShort) {
      const lvlTag = document.createElement("span");
      lvlTag.className = "topic-level-tag";
      lvlTag.textContent = levelShort;
      metaRow.append(lvlTag);
    }
    const countsSpan = document.createElement("span");
    countsSpan.className = "topic-counts num";
    countsSpan.textContent = countsLabel;
    metaRow.append(countsSpan);

    btn.append(topRow, metaRow);

    btn.addEventListener("click", async () => {
      const switched = await selectTopic(t.id, { pushHistory: true });
      if (switched) {
        setDrawerOpen(false);
        setMobileView("chat");
      }
    });

    li.append(btn);
    els.topicList.append(li);
  }

  const hiddenCount = total - visible.length;
  if (!query && !hasFacetFilter && (hiddenCount > 0 || (state.showAllTopics && total > VISIBLE_TOPICS_LIMIT))) {
    const toggleLi = document.createElement("li");
    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "topics-toggle-btn";
    toggleBtn.textContent = state.showAllTopics ? "Show less" : `Show ${hiddenCount} More`;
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
    showToast(cleared ? "Cleared topic rules" : "Saved topic rules", { tone: "ok", durationMs: 2400 });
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
        setDrawerOpen(false);
        setMobileView("chat");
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
        setDrawerOpen(false);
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
  closePopover(els.pinnedTurnsPopover);
  closePopover(els.newArtifactPopover);
  closePopover(els.practicePrintPopover);
  closePopover(els.topicActionsMenu);
  closePopover(els.artifactMorePopover);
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

  els.emptyState.hidden = true;
  els.topicBar.hidden = false;
  els.chatScroll.hidden = false;
  els.composer.hidden = false;
  els.activeTopicTitle.textContent = data.topic.title;
  document.title = `${data.topic.title} — Study Studio`;
  els.sidebarActiveTopicName.textContent = data.topic.title;
  els.sidebarActiveTopicName.title = data.topic.title;
  const descText = String(data.topic.description || "").trim();
  if (els.sidebarActiveTopicDesc) {
    els.sidebarActiveTopicDesc.textContent = descText;
    els.sidebarActiveTopicDesc.title = descText;
    els.sidebarActiveTopicDesc.hidden = !descText;
  }
  els.sidebarActiveTopicGroup.hidden = false;
  els.appShell.classList.add("has-active-topic");
  updateComposerPlaceholder();
  const topicModel = data.topic.model ?? state.defaultModel ?? "";
  if (Array.from(els.modelSelect.options).some((o) => o.value === topicModel)) {
    els.modelSelect.value = topicModel;
  } else if (els.modelSelect.options.length > 0) {
    els.modelSelect.selectedIndex = 0;
  }
  const topicLevel = data.topic.level || state.defaultLevel || "college";
  if (Array.from(els.levelSelect.options).some((o) => o.value === topicLevel)) {
    els.levelSelect.value = topicLevel;
  }
  els.effortSelect.value = data.topic.effort || "high";
  syncEffortVisibility();
  syncTopicTuneSummary();
  syncTutorModeControls();

  renderTopicList();
  renderUploads();
  renderPendingAttachments();
  renderTurns();

  if (initialPreview) {
    if (initialPreview === ERROR_LOG_PATH) {
      await openPreview(ERROR_LOG_PATH, "Error Log", "", { force: true, skipHash: true });
    } else if (initialPreview === STUDY_SHEET_PATH) {
      await openPreview(STUDY_SHEET_PATH, "Pinned Study Sheet", "", { force: true, skipHash: true });
    } else {
      const matchedArt = state.artifacts.find((a) => a.path === initialPreview);
      const matchedUpload = state.uploads.find((u) => `uploads/${u.filename}` === initialPreview);
      if (matchedArt) {
        await openPreview(matchedArt.path, matchedArt.title, matchedArt.updated_at, { force: true, skipHash: true });
      } else if (matchedUpload) {
        await openPreview(initialPreview, matchedUpload.filename, "", { force: true, skipHash: true });
      }
    }
    if (reqSeq !== selectTopicSeq || !state.user) return false;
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
    renderTopicList();
    if (deletedActive) {
      if (state.topics.length > 0) {
        await selectTopic(state.topics[0].id, { force: true });
      } else {
        els.emptyState.hidden = false;
        els.topicBar.hidden = false;
        els.chatScroll.hidden = true;
        els.composer.hidden = false;
        els.sidebarActiveTopicGroup.hidden = true;
        els.sidebarActiveTopicName.textContent = "";
        if (els.sidebarActiveTopicDesc) {
          els.sidebarActiveTopicDesc.textContent = "";
          els.sidebarActiveTopicDesc.hidden = true;
        }
        state.artifacts = [];
        state.uploads = [];
        state.turns = [];
        state.mistakesSummary = null;
        resetMistakesViewState();
        resetTopicNotesEditor({ hasNotes: false });
        state.pendingAttachments = [];
        clearStagedFiles();
        state.activePreviewPath = "";
        state.pendingJumpQid = "";
        state.artifactContext = "";
        els.activeTopicTitle.textContent = "";
        document.title = "Study Studio";
        els.appShell.classList.remove("has-active-topic");
        syncUrlHash({ replace: true });
        syncTutorModeControls();
        renderPendingAttachments();
        renderPinnedPopover();
        renderArtifacts();
        renderUploads();
      }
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
  const model = els.modelSelect.value || "";
  const effort = els.effortSelect.value || "high";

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
        model,
        effort,
      }),
    });
    state.defaultLevel = res.topic.level || level;
    const list = await api("/api/topics");
    state.topics = list.topics;
    await selectTopic(res.topic.id, { force: true, pushHistory: true });
    if (stagedBackup.length > 0) {
      await uploadFileList(stagedBackup, { throwOnError: true });
    }
    showToast(`Created topic "${res.topic.title}"`, { tone: "ok", durationMs: 2600 });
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

export function openTopicDialog(mode) {
  state.dialogMode = mode;
  els.topicDialogTitle.textContent = mode === "rename" ? "Edit Topic" : "New Topic";
  els.topicTitleInput.value = mode === "rename" && state.activeTopic ? state.activeTopic.title : "";
  els.topicDescInput.value = mode === "rename" && state.activeTopic ? state.activeTopic.description : "";
  const chosenLevel = mode === "rename" && state.activeTopic?.level
    ? state.activeTopic.level
    : (state.defaultLevel || "college");
  if (Array.from(els.topicLevelSelect.options).some((o) => o.value === chosenLevel)) {
    els.topicLevelSelect.value = chosenLevel;
  }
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
      if (state.dialogMode === "rename" && state.activeTopicId) {
        const res = await api(`/api/topics/${state.activeTopicId}`, {
          method: "PATCH",
          body: JSON.stringify({ title, description, level }),
        });
        state.activeTopic = res.topic;
        state.defaultLevel = res.topic.level || level;
        els.activeTopicTitle.textContent = res.topic.title;
        document.title = `${res.topic.title} — Study Studio`;
        els.sidebarActiveTopicName.textContent = res.topic.title;
        els.sidebarActiveTopicName.title = res.topic.title;
        const descText = String(res.topic.description || "").trim();
        if (els.sidebarActiveTopicDesc) {
          els.sidebarActiveTopicDesc.textContent = descText;
          els.sidebarActiveTopicDesc.title = descText;
          els.sidebarActiveTopicDesc.hidden = !descText;
        }
        if (Array.from(els.levelSelect.options).some((o) => o.value === res.topic.level)) {
          els.levelSelect.value = res.topic.level;
        }
        updateComposerPlaceholder();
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
        await selectTopic(res.topic.id, { force: true });
      }
    } catch (err) {
      showToast(err.message || "Could not save topic.", { tone: "danger" });
    }
  });
}

export async function loadInitialTopics() {
  const list = await api("/api/topics");
  state.topics = list.topics;
  renderTopicList();
  if (state.topics.length > 0) {
    const hash = readHashState();
    const initialTopic = hash.topic && state.topics.some((t) => t.id === hash.topic)
      ? hash.topic
      : state.topics[0].id;
    const initialPreview = initialTopic === hash.topic ? (hash.preview || "") : "";
    await selectTopic(initialTopic, { force: true, initialPreview, pushHistory: false });
  } else {
    els.activeTopicTitle.textContent = "";
    els.appShell.classList.remove("has-active-topic");
    syncTutorModeControls();
    els.emptyState.hidden = false;
    els.topicBar.hidden = false;
    els.chatScroll.hidden = true;
    els.composer.hidden = false;
    renderPendingAttachments();
    renderPinnedPopover();
    setArtifactPaneCollapsed(true);
    syncUrlHash({ replace: true });
  }
}
