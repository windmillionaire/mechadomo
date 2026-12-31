import {
  attachAutofillPane,
  closeDialog,
  confirmDialog,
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
  syncTutorModeControls,
  updateComposerPlaceholder,
} from "./dom.js";
import { hideSelectionPopover } from "./markdown.js";
import { resetMistakesViewState } from "./mistakes.js";
import {
  ERROR_LOG_PATH,
  STUDY_SHEET_PATH,
  VISIBLE_TOPICS_LIMIT,
  cleanPreviewText,
  formatRelativeTime,
  inferTopicTitle,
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

export function bumpSelectTopicSeq() {
  selectTopicSeq += 1;
}

export function renderTopicList() {
  els.topicList.replaceChildren();
  const query = String(state.topicSearchQuery || "").trim().toLowerCase();
  const filtered = query
    ? state.topics.filter((t) =>
      String(t.title || "").toLowerCase().includes(query)
      || String(t.description || "").toLowerCase().includes(query))
    : state.topics;

  if (query && filtered.length === 0) {
    const hasRemoteHits = Boolean(
      state.searchResults
      && state.searchResults.query.toLowerCase() === query
      && ((state.searchResults.turns?.length || 0) > 0 || (state.searchResults.uploads?.length || 0) > 0),
    );
    if (!hasRemoteHits) {
      const emptyLi = document.createElement("li");
      emptyLi.className = "sidebar-empty-hint";
      emptyLi.textContent = state.searchResults?.loading ? "Searching…" : "No matching topics";
      els.topicList.append(emptyLi);
    }
    return;
  }

  const total = filtered.length;
  let visible = (query || state.showAllTopics) ? filtered : filtered.slice(0, VISIBLE_TOPICS_LIMIT);
  if (!query && !state.showAllTopics && state.activeTopicId && !visible.some((t) => t.id === state.activeTopicId)) {
    const active = filtered.find((t) => t.id === state.activeTopicId);
    if (active) visible = [...visible, active];
  }

  for (const t of visible) {
    const li = document.createElement("li");
    li.className = "topic-row" + (t.id === state.activeTopicId ? " active" : "");

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "topic-item";
    btn.title = `${t.title} — ${t.turn_count || 0} turns · ${t.upload_count || 0} files`;

    const titleSpan = document.createElement("span");
    titleSpan.className = "topic-title";
    titleSpan.textContent = t.title;
    btn.append(titleSpan);

    const timeText = formatRelativeTime(t.updated_at || t.created_at);
    if (timeText) {
      const timeSpan = document.createElement("span");
      timeSpan.className = "topic-time";
      timeSpan.textContent = timeText;
      btn.append(timeSpan);
    }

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
  if (!query && (hiddenCount > 0 || (state.showAllTopics && total > VISIBLE_TOPICS_LIMIT))) {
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
  resetMistakesViewState();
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
