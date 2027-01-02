import {
  ariaNotify,
  closeActionMenu,
  createCardActions,
  createQueryEpoch,
  disableAutofill,
  fetchMemoryRefs,
  openRememberDialog,
  printSection,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { api, memoryApiFetch } from "./api.js";
import { els, setMobileView } from "./dom.js";
import { renderStudyMarkdown } from "./markdown.js";
import { ERROR_LOG_PATH, state } from "./state.js";

export const MISTAKE_CAUSES = Object.freeze([
  { id: "concept", label: "Concept Gap", cls: "cause-concept", color: "var(--danger)" },
  { id: "setup", label: "Setup / Method", cls: "cause-setup", color: "var(--warm)" },
  { id: "slip", label: "Sign / Arithmetic", cls: "cause-slip", color: "var(--accent)" },
  { id: "misread", label: "Misread Prompt", cls: "cause-misread", color: "var(--muted)" },
]);

const CAUSE_LABEL_BY_ID = Object.fromEntries(MISTAKE_CAUSES.map((c) => [c.id, c.label]));
const MAX_DRILL_QUESTIONS = 8;

const mistakesEpoch = createQueryEpoch();

let statusFilter = "open";
let causeFilter = "all";
let loadedTopicId = "";
let loadingMistakes = false;
let creatingDrill = false;

/** @type {Map<string, number>} */
const noteSaveTimers = new Map();

/** @type {Record<string, (...args: any[]) => any>} */
const mistakesHandlers = {
  onSendPrompt: () => {},
  onOpenTestQuestion: () => {},
  onOpenUpload: () => {},
  onSummaryChanged: () => {},
  onDrillCreated: () => {},
};

export function configureMistakesHandlers(handlers = {}) {
  Object.assign(mistakesHandlers, handlers);
}

export function resetMistakesViewState() {
  closeActionMenu();
  for (const timer of noteSaveTimers.values()) {
    clearTimeout(timer);
  }
  noteSaveTimers.clear();
  mistakesEpoch.next();
  statusFilter = "open";
  causeFilter = "all";
  loadedTopicId = "";
  loadingMistakes = false;
  creatingDrill = false;
  state.mistakes = [];
  state.memoryMistakeRefs = new Set();
}

function mistakeKey(m) {
  return `${m.test_slug}::${m.question_id}`;
}

function computeSummaryFromItems(items) {
  const openItems = items.filter((m) => m.status !== "cleared");
  const clearedItems = items.filter((m) => m.status === "cleared");
  const countCauses = (pool) => {
    const counts = { concept: 0, setup: 0, slip: 0, misread: 0, unclassified: 0 };
    for (const it of pool) {
      const c = it.cause || "";
      counts[CAUSE_LABEL_BY_ID[c] ? c : "unclassified"] += 1;
    }
    return counts;
  };
  const openTagCounts = {};
  const canonicalTagLabels = {};
  const openTagsBySlug = new Map();
  const untaggedOpenSlugs = new Set();

  for (const it of openItems) {
    const slug = String(it.test_slug || "");
    const rawTag = String(it.topic_tag || "").trim();
    if (rawTag) {
      const key = rawTag.toLowerCase();
      if (!canonicalTagLabels[key]) canonicalTagLabels[key] = rawTag;
      const lbl = canonicalTagLabels[key];
      openTagCounts[lbl] = (openTagCounts[lbl] || 0) + 1;
      if (!openTagsBySlug.has(slug)) openTagsBySlug.set(slug, new Set());
      openTagsBySlug.get(slug).add(key);
    } else if (slug) {
      untaggedOpenSlugs.add(slug);
    }
  }

  for (const slug of untaggedOpenSlugs) {
    const art = (state.artifacts || []).find((a) => a.slug === slug);
    const focusAreas = Array.isArray(art?.test_meta?.focus_areas) ? art.test_meta.focus_areas : [];
    const seenForSlug = openTagsBySlug.get(slug) || new Set();
    for (const rawFocus of focusAreas) {
      const cleanFocus = String(rawFocus || "").trim();
      if (!cleanFocus) continue;
      const fkey = cleanFocus.toLowerCase();
      if (seenForSlug.has(fkey)) continue;
      seenForSlug.add(fkey);
      if (!canonicalTagLabels[fkey]) canonicalTagLabels[fkey] = cleanFocus;
      const lbl = canonicalTagLabels[fkey];
      openTagCounts[lbl] = (openTagCounts[lbl] || 0) + 1;
    }
  }

  const openRules = openItems
    .filter((it) => String(it.prevention_note || "").trim())
    .map((it) => ({
      test_slug: String(it.test_slug || ""),
      test_number: Number(it.test_number || 0),
      question_id: String(it.question_id || ""),
      question_number: Number(it.question_number || 0),
      topic_tag: String(it.topic_tag || ""),
      cause: String(it.cause || ""),
      prevention_note: String(it.prevention_note || "").trim(),
    }));

  const testSlugs = new Set(items.map((m) => m.test_slug));
  return {
    total: items.length,
    open_count: openItems.length,
    cleared_count: clearedItems.length,
    graded_test_count: Math.max(testSlugs.size, Number(state.mistakesSummary?.graded_test_count || 0)),
    open_cause_counts: countCauses(openItems),
    cleared_cause_counts: countCauses(clearedItems),
    open_tag_counts: openTagCounts,
    open_rules: openRules,
  };
}

export function printErrorLog() {
  const shellEl = els.errorLogView?.querySelector(".mistake-shell");
  if (!shellEl) {
    showToast("Open the Error Log first.");
    return false;
  }
  const topicTitle = String(state.activeTopic?.title || "Error Log").trim();
  return printSection(shellEl, { title: `${topicTitle} — Error Log` });
}

export async function loadTopicMistakes(topicId = state.activeTopicId, { force = false } = {}) {
  if (!topicId) {
    state.mistakes = [];
    state.mistakesSummary = null;
    renderErrorLogView();
    return;
  }
  if (!force && loadedTopicId === topicId && !loadingMistakes) {
    renderErrorLogView();
    return;
  }
  const token = mistakesEpoch.next();
  loadingMistakes = true;
  renderErrorLogView();
  try {
    const [data, memRefs] = await Promise.all([
      api(`/api/topics/${encodeURIComponent(topicId)}/mistakes`),
      state.memoryEnabled
        ? fetchMemoryRefs(topicId, { apiFetch: memoryApiFetch })
        : Promise.resolve({ configured: false, cards: [], memory_origin: "" }),
    ]);
    if (!token.isCurrent() || state.activeTopicId !== topicId) return;
    loadedTopicId = topicId;
    state.mistakes = Array.isArray(data.mistakes) ? data.mistakes : [];
    state.mistakesSummary = data.summary || computeSummaryFromItems(state.mistakes);
    const refKeys = new Set();
    for (const c of memRefs.cards || []) {
      const ref = c?.source_ref;
      if (!ref || typeof ref !== "object") continue;
      if (ref.mistake_id) refKeys.add(String(ref.mistake_id));
      if (ref.test_slug && ref.question_id) refKeys.add(`${ref.test_slug}::${ref.question_id}`);
    }
    state.memoryMistakeRefs = refKeys;
    state.mistakesNeedsRefresh = false;
    loadingMistakes = false;
    mistakesHandlers.onSummaryChanged();
    renderErrorLogView();
  } catch (err) {
    if (!token.isCurrent() || state.activeTopicId !== topicId) return;
    loadingMistakes = false;
    showToast(err.message || "Could not load Error Log.", { tone: "danger" });
    renderErrorLogView();
  }
}

async function patchMistake(m, patch, { rerender = true, statusEl = null } = {}) {
  const topicId = state.activeTopicId;
  if (!topicId || !m) return;
  const prev = {
    cause: m.cause,
    prevention_note: m.prevention_note,
    status: m.status,
    cleared_by_slug: m.cleared_by_slug,
  };
  Object.assign(m, patch);
  if (patch.status === "open") m.cleared_by_slug = "";
  state.mistakesSummary = computeSummaryFromItems(state.mistakes);
  mistakesHandlers.onSummaryChanged();
  if (rerender) renderErrorLogView();

  try {
    const res = await api(
      `/api/topics/${encodeURIComponent(topicId)}/mistakes/${encodeURIComponent(m.test_slug)}/${encodeURIComponent(m.question_id)}`,
      {
        method: "PATCH",
        body: JSON.stringify(patch),
      },
    );
    if (state.activeTopicId !== topicId) return;
    if (res?.mistake) {
      Object.assign(m, res.mistake);
    }
    if (res?.summary) {
      state.mistakesSummary = res.summary;
    }
    mistakesHandlers.onSummaryChanged();
    if (statusEl) {
      statusEl.textContent = "Saved";
      setTimeout(() => {
        if (statusEl.textContent === "Saved") statusEl.textContent = "";
      }, 1400);
    }
    if (rerender) renderErrorLogView();
  } catch (err) {
    Object.assign(m, prev);
    state.mistakesSummary = computeSummaryFromItems(state.mistakes);
    mistakesHandlers.onSummaryChanged();
    if (statusEl) statusEl.textContent = "";
    showToast(err.message || "Could not save mistake update.", { tone: "danger" });
    if (rerender) renderErrorLogView();
  }
}

function flushNoteSave(m, value, statusEl) {
  const key = mistakeKey(m);
  const existing = noteSaveTimers.get(key);
  if (existing !== undefined) {
    clearTimeout(existing);
    noteSaveTimers.delete(key);
  }
  const clean = String(value || "").trim().slice(0, 300);
  if (clean === String(m.prevention_note || "").trim()) return;
  void patchMistake(m, { prevention_note: clean }, { rerender: false, statusEl });
}

function scheduleNoteSave(m, value, statusEl) {
  const key = mistakeKey(m);
  const existing = noteSaveTimers.get(key);
  if (existing !== undefined) clearTimeout(existing);
  const timer = window.setTimeout(() => {
    noteSaveTimers.delete(key);
    flushNoteSave(m, value, statusEl);
  }, 550);
  noteSaveTimers.set(key, timer);
}

async function startMistakeDrill(drillPool) {
  const topicId = state.activeTopicId;
  if (!topicId || creatingDrill || !drillPool.length) return;
  creatingDrill = true;
  renderErrorLogView();
  try {
    const selected = drillPool.slice(0, MAX_DRILL_QUESTIONS);
    const body = {
      cause: statusFilter === "open" && causeFilter !== "all" ? causeFilter : "",
      limit: MAX_DRILL_QUESTIONS,
      items: selected.map((m) => ({
        test_slug: m.test_slug,
        question_id: m.question_id,
      })),
    };
    const res = await api(`/api/topics/${encodeURIComponent(topicId)}/tests/retake-mistakes`, {
      method: "POST",
      body: JSON.stringify(body),
    });
    if (state.activeTopicId !== topicId) return;
    await mistakesHandlers.onDrillCreated(res);
  } catch (err) {
    showToast(err.message || "Could not create mistake drill.", { tone: "danger" });
  } finally {
    creatingDrill = false;
    renderErrorLogView();
  }
}

function formatTestLabel(slug) {
  const m = /^practice-test-(\d+)$/.exec(String(slug || ""));
  return m ? `Test #${m[1]}` : slug;
}

export function renderErrorLogView() {
  closeActionMenu();
  const container = els.errorLogView;
  if (!container) return;
  container.replaceChildren();

  if (!state.activeTopicId) {
    const empty = document.createElement("div");
    empty.className = "native-tool-empty";
    empty.textContent = "Select a topic to view its Error Log.";
    container.append(empty);
    return;
  }

  if (loadingMistakes && state.mistakes.length === 0) {
    const skel = document.createElement("div");
    skel.className = "mistake-skeleton tb-skeleton";
    skel.setAttribute("aria-busy", "true");
    skel.textContent = "Loading mistakes across graded tests…";
    container.append(skel);
    return;
  }

  const allMistakes = state.mistakes || [];
  const openItems = allMistakes.filter((m) => m.status !== "cleared");
  const clearedItems = allMistakes.filter((m) => m.status === "cleared");

  const shell = document.createElement("div");
  shell.className = "mistake-shell tb-print-sheet";

  const head = document.createElement("header");
  head.className = "mistake-head-bar tb-print-header";

  const titleGroup = document.createElement("div");
  const h2 = document.createElement("h2");
  h2.textContent = "Error Log";
  const meta = document.createElement("div");
  meta.className = "mistake-summary-meta num";
  const gradedCount = Number(state.mistakesSummary?.graded_test_count || 0);
  const testLabel = gradedCount > 0 ? `Across ${gradedCount} graded test${gradedCount === 1 ? "" : "s"}` : "Graded practice tests";
  meta.textContent = `${testLabel} · ${openItems.length} open, ${clearedItems.length} cleared`;
  titleGroup.append(h2, meta);

  const headControls = document.createElement("div");
  headControls.className = "mistake-head-controls tb-no-print";

  const seg = document.createElement("div");
  seg.className = "tb-segmented";
  seg.setAttribute("role", "group");
  seg.setAttribute("aria-label", "Mistake status filter");

  const openBtn = document.createElement("button");
  openBtn.type = "button";
  openBtn.setAttribute("aria-pressed", String(statusFilter === "open"));
  const openSpan = document.createElement("span");
  openSpan.className = "num";
  openSpan.textContent = `Open (${openItems.length})`;
  openBtn.append(openSpan);
  openBtn.addEventListener("click", () => {
    statusFilter = "open";
    causeFilter = "all";
    renderErrorLogView();
  });

  const clearedBtn = document.createElement("button");
  clearedBtn.type = "button";
  clearedBtn.setAttribute("aria-pressed", String(statusFilter === "cleared"));
  const clearedSpan = document.createElement("span");
  clearedSpan.className = "num";
  clearedSpan.textContent = `Cleared (${clearedItems.length})`;
  clearedBtn.append(clearedSpan);
  clearedBtn.addEventListener("click", () => {
    statusFilter = "cleared";
    causeFilter = "all";
    renderErrorLogView();
  });
  seg.append(openBtn, clearedBtn);

  const filteredOpenForDrill = statusFilter === "open" && causeFilter !== "all"
    ? openItems.filter((m) => (causeFilter === "unclassified" ? !m.cause : m.cause === causeFilter))
    : openItems;
  const drillTarget = filteredOpenForDrill.length > 0 ? filteredOpenForDrill : openItems;
  const drillCount = Math.min(MAX_DRILL_QUESTIONS, drillTarget.length);

  const drillBtn = document.createElement("button");
  drillBtn.type = "button";
  drillBtn.className = "btn btn-primary btn-sm btn-loadable";
  drillBtn.disabled = drillTarget.length === 0 || creatingDrill;
  if (creatingDrill) drillBtn.dataset.loading = "true";
  const drillContent = document.createElement("span");
  drillContent.className = "btn-content";
  const drillLblFull = document.createElement("span");
  drillLblFull.className = "drill-label-full";
  const drillLblShort = document.createElement("span");
  drillLblShort.className = "drill-label-short";
  if (drillTarget.length === 0) {
    drillLblFull.textContent = "All Mistakes Cleared";
    drillLblShort.textContent = "Cleared";
  } else if (drillTarget.length > MAX_DRILL_QUESTIONS) {
    drillLblFull.textContent = `Drill ${drillCount} of ${drillTarget.length} · 0 tokens`;
    drillLblShort.textContent = `Drill (${drillCount})`;
  } else {
    drillLblFull.textContent = `Drill Open Mistakes (${drillCount}) · 0 tokens`;
    drillLblShort.textContent = `Drill (${drillCount})`;
  }
  drillContent.append(tbIcon("retry", "sm"), drillLblFull, drillLblShort);
  const drillSpinner = document.createElement("progress");
  drillSpinner.className = "tb-spinner tb-spinner-sm";
  drillSpinner.setAttribute("aria-label", "Creating mistake drill");
  drillBtn.append(drillContent, drillSpinner);
  drillBtn.addEventListener("click", () => {
    void startMistakeDrill(drillTarget);
  });

  headControls.append(seg, drillBtn);
  head.append(titleGroup, headControls);
  shell.append(head);

  if (allMistakes.length === 0) {
    const empty = document.createElement("div");
    empty.className = "card-well mistake-empty-well";
    empty.textContent = gradedCount > 0
      ? "No missed questions across your graded tests."
      : "Missed practice test questions appear here once a test is graded.";
    shell.append(empty);
    container.append(shell);
    return;
  }

  const pool = statusFilter === "open" ? openItems : clearedItems;
  const counts = { concept: 0, setup: 0, slip: 0, misread: 0, unclassified: 0 };
  for (const item of pool) {
    const c = item.cause || "";
    counts[CAUSE_LABEL_BY_ID[c] ? c : "unclassified"] += 1;
  }

  if (pool.length > 0) {
    const bar = document.createElement("div");
    bar.className = "tb-stacked-bar mistake-cause-bar tb-no-print";
    bar.setAttribute("role", "img");
    const descParts = [
      ...MISTAKE_CAUSES.filter((c) => counts[c.id] > 0).map((c) => `${c.label}: ${counts[c.id]}`),
      ...(counts.unclassified > 0 ? [`Unclassified: ${counts.unclassified}`] : []),
    ];
    bar.setAttribute("aria-label", `Root-cause breakdown: ${descParts.join(", ")}`);

    for (const segDef of [
      ...MISTAKE_CAUSES.map((c) => ({ key: c.id, color: c.color })),
      { key: "unclassified", color: "var(--tb-viz-track, var(--border))" },
    ]) {
      if (counts[segDef.key] <= 0) continue;
      const segEl = document.createElement("div");
      segEl.className = "tb-stacked-seg";
      segEl.style.setProperty("--seg", String(counts[segDef.key]));
      segEl.style.setProperty("--seg-color", segDef.color);
      if (causeFilter !== "all" && causeFilter !== segDef.key) {
        segEl.dataset.dim = "true";
      }
      bar.append(segEl);
    }
    shell.append(bar);
  }

  const filterBar = document.createElement("div");
  filterBar.className = "tb-chip-bar mistake-filter-bar tb-no-print";
  filterBar.setAttribute("role", "group");
  filterBar.setAttribute("aria-label", "Filter by root cause");

  const filterDefs = [
    { id: "all", label: `All (${pool.length})`, cls: "" },
    ...MISTAKE_CAUSES.map((c) => ({ id: c.id, label: `${c.label} (${counts[c.id]})`, cls: c.cls })),
    { id: "unclassified", label: `Unclassified (${counts.unclassified})`, cls: "" },
  ];
  for (const def of filterDefs) {
    if (def.id !== "all" && counts[def.id] === 0 && causeFilter !== def.id) continue;
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = `tb-chip ${def.cls}`.trim();
    chip.setAttribute("aria-pressed", String(causeFilter === def.id));
    const span = document.createElement("span");
    span.textContent = def.label;
    chip.append(span);
    chip.addEventListener("click", () => {
      causeFilter = def.id;
      renderErrorLogView();
    });
    filterBar.append(chip);
  }
  shell.append(filterBar);

  const visible = pool.filter((m) => {
    if (causeFilter === "all") return true;
    if (causeFilter === "unclassified") return !m.cause;
    return m.cause === causeFilter;
  });

  const listForm = document.createElement("form");
  listForm.className = "mistake-list";
  disableAutofill(listForm);
  listForm.addEventListener("submit", (e) => e.preventDefault());

  if (visible.length === 0) {
    const empty = document.createElement("div");
    empty.className = "card-well mistake-empty-well";
    empty.textContent = statusFilter === "open"
      ? "No open mistakes match this filter."
      : "No cleared mistakes yet.";
    listForm.append(empty);
  } else {
    for (const m of visible) {
      const card = document.createElement("article");
      const isCleared = m.status === "cleared";
      card.className = "mistake-card tb-print-keep"
        + (isCleared ? " is-cleared" : m.result_status === "incorrect" ? " is-incorrect" : "");

      const cardBody = document.createElement("div");
      cardBody.className = "mistake-card-body";

      const cardHead = document.createElement("div");
      cardHead.className = "mistake-card-head";

      const badges = document.createElement("div");
      badges.className = "mistake-badges";

      const testBadge = document.createElement("span");
      testBadge.className = "tb-badge tb-badge-accent num";
      testBadge.textContent = `Test #${m.test_number} · Q${m.question_number}`;
      badges.append(testBadge);

      if (m.topic_tag) {
        const tagBadge = document.createElement("span");
        tagBadge.className = "tb-badge";
        tagBadge.textContent = m.topic_tag;
        badges.append(tagBadge);
      }

      const ptsBadge = document.createElement("span");
      ptsBadge.className = `tb-badge num ${m.result_status === "incorrect" ? "tb-badge-danger" : "tb-badge-warm"}`;
      ptsBadge.textContent = `${m.earned_points}/${m.max_points} pts`;
      badges.append(ptsBadge);

      if (isCleared) {
        const clrBadge = document.createElement("span");
        clrBadge.className = "tb-badge tb-badge-ok";
        clrBadge.append(tbIcon("check", "sm"));
        const clrText = document.createElement("span");
        clrText.textContent = m.cleared_by_slug
          ? `Cleared in ${formatTestLabel(m.cleared_by_slug)}`
          : "Cleared";
        clrBadge.append(clrText);
        badges.append(clrBadge);
      }

      const mKey = mistakeKey(m);
      if (state.memoryEnabled && state.memoryMistakeRefs?.has?.(mKey)) {
        const memBadge = document.createElement("span");
        memBadge.className = "tb-badge tb-badge-ok";
        memBadge.append(tbIcon("memory", "sm"));
        const memText = document.createElement("span");
        memText.textContent = "In Memory";
        memBadge.append(memText);
        badges.append(memBadge);
      }

      cardHead.append(badges);

      const promptBox = document.createElement("div");
      promptBox.className = "mistake-prompt prose";
      renderStudyMarkdown(promptBox, m.prompt || "");

      const causeRow = document.createElement("div");
      causeRow.className = "mistake-cause-row tb-no-print";
      const causeLabel = document.createElement("span");
      causeLabel.className = "mistake-row-label";
      causeLabel.textContent = "Why missed";
      causeRow.append(causeLabel);

      for (const c of MISTAKE_CAUSES) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = `tb-chip ${c.cls}`;
        chip.setAttribute("aria-pressed", String(m.cause === c.id));
        const sp = document.createElement("span");
        sp.textContent = c.label;
        chip.append(sp);
        chip.addEventListener("click", () => {
          const nextCause = m.cause === c.id ? "" : c.id;
          void patchMistake(m, { cause: nextCause });
        });
        causeRow.append(chip);
      }

      const causeSelectWrap = document.createElement("div");
      causeSelectWrap.className = "mistake-cause-select-wrap tb-no-print";
      const causeSelectId = `mistake-cause-${m.test_slug}-${m.question_id}`;
      const causeSelectLbl = document.createElement("label");
      causeSelectLbl.className = "mistake-row-label";
      causeSelectLbl.htmlFor = causeSelectId;
      causeSelectLbl.textContent = "Why missed";
      const causeSelect = document.createElement("select");
      causeSelect.id = causeSelectId;
      causeSelect.className = "mistake-cause-select";
      causeSelect.setAttribute("aria-label", "Why missed");
      const noneOpt = document.createElement("option");
      noneOpt.value = "";
      noneOpt.textContent = "Unclassified";
      causeSelect.append(noneOpt);
      for (const c of MISTAKE_CAUSES) {
        const opt = document.createElement("option");
        opt.value = c.id;
        opt.textContent = c.label;
        causeSelect.append(opt);
      }
      causeSelect.value = m.cause && CAUSE_LABEL_BY_ID[m.cause] ? m.cause : "";
      causeSelect.addEventListener("change", () => {
        void patchMistake(m, { cause: causeSelect.value });
      });
      causeSelectWrap.append(causeSelectLbl, causeSelect);

      const prevRow = document.createElement("div");
      prevRow.className = "mistake-prevention-row tb-no-print";
      const inputId = `mistake-rule-${m.test_slug}-${m.question_id}`;
      const prevLabel = document.createElement("label");
      prevLabel.className = "mistake-row-label";
      prevLabel.htmlFor = inputId;
      prevLabel.textContent = "Next-time rule";

      const prevInput = document.createElement("textarea");
      prevInput.id = inputId;
      prevInput.className = "mistake-prevention-input";
      prevInput.rows = 2;
      prevInput.maxLength = 300;
      prevInput.value = m.prevention_note || "";
      prevInput.placeholder = "e.g. Check sign before moving";
      disableAutofill(prevInput);

      const savedStatus = document.createElement("span");
      savedStatus.className = "mistake-save-status";
      savedStatus.setAttribute("role", "status");
      savedStatus.setAttribute("aria-live", "polite");

      prevInput.addEventListener("input", () => {
        scheduleNoteSave(m, prevInput.value, savedStatus);
      });
      prevInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          prevInput.blur();
        }
      });
      prevInput.addEventListener("blur", () => {
        flushNoteSave(m, prevInput.value, savedStatus);
      });
      prevRow.append(prevLabel, prevInput, savedStatus);

      const printSummary = document.createElement("div");
      printSummary.className = "mistake-print-summary tb-print-only";
      const causeText = m.cause && CAUSE_LABEL_BY_ID[m.cause] ? CAUSE_LABEL_BY_ID[m.cause] : "";
      const ruleText = String(m.prevention_note || "").trim();
      if (causeText || ruleText) {
        if (causeText) {
          const cLine = document.createElement("div");
          const cStrong = document.createElement("strong");
          cStrong.textContent = "Cause: ";
          cLine.append(cStrong, document.createTextNode(causeText));
          printSummary.append(cLine);
        }
        if (ruleText) {
          const rLine = document.createElement("div");
          const rStrong = document.createElement("strong");
          rStrong.textContent = "Next-time rule: ";
          rLine.append(rStrong, document.createTextNode(ruleText));
          printSummary.append(rLine);
        }
      }

      const details = document.createElement("details");
      details.className = "tb-disclosure mistake-disclosure";
      const summary = document.createElement("summary");
      summary.textContent = "Your attempt, feedback & worked solution";
      const body = document.createElement("div");
      body.className = "mistake-disclosure-body";

      const attemptWrap = document.createElement("div");
      attemptWrap.className = "mistake-detail-block";
      const attemptTitle = document.createElement("strong");
      attemptTitle.textContent = "Your attempt:";
      attemptWrap.append(attemptTitle);

      const sub = m.submitted || {};
      const attemptParts = [];
      if (sub.choice) attemptParts.push(`Choice ${sub.choice}`);
      if (sub.text) attemptParts.push(sub.text);
      if (attemptParts.length > 0) {
        const p = document.createElement("p");
        p.textContent = attemptParts.join(" — ");
        attemptWrap.append(p);
      } else if (!(sub.photos && sub.photos.length)) {
        const p = document.createElement("p");
        p.className = "muted";
        p.textContent = "No typed answer recorded.";
        attemptWrap.append(p);
      }
      if (Array.isArray(sub.photos) && sub.photos.length > 0) {
        const photoRow = document.createElement("div");
        photoRow.className = "mistake-attempt-photos";
        for (const fname of sub.photos) {
          const pBtn = document.createElement("button");
          pBtn.type = "button";
          pBtn.className = "file-chip";
          const nSpan = document.createElement("span");
          nSpan.textContent = fname;
          pBtn.append(tbIcon("upload", "sm"), nSpan);
          pBtn.addEventListener("click", () => {
            mistakesHandlers.onOpenUpload(`uploads/${fname}`, fname);
          });
          photoRow.append(pBtn);
        }
        attemptWrap.append(photoRow);
      }
      body.append(attemptWrap);

      if (m.feedback) {
        const fbWrap = document.createElement("div");
        fbWrap.className = "mistake-detail-block";
        const fbTitle = document.createElement("strong");
        fbTitle.textContent = "Feedback:";
        const fbProse = document.createElement("div");
        fbProse.className = "prose";
        renderStudyMarkdown(fbProse, m.feedback);
        fbWrap.append(fbTitle, fbProse);
        body.append(fbWrap);
      }

      if (m.solution) {
        const solWrap = document.createElement("div");
        solWrap.className = "mistake-detail-block";
        const solTitle = document.createElement("strong");
        solTitle.textContent = "Worked solution:";
        const solProse = document.createElement("div");
        solProse.className = "prose";
        renderStudyMarkdown(solProse, m.solution);
        solWrap.append(solTitle, solProse);
        body.append(solWrap);
      }

      details.append(summary, body);

      const onAskTutor = () => {
        const causeNote = m.cause && CAUSE_LABEL_BY_ID[m.cause]
          ? ` (tagged: ${CAUSE_LABEL_BY_ID[m.cause]})`
          : "";
        const tagNote = m.topic_tag ? ` (${m.topic_tag})` : "";
        const prompt = `Walk me through Test #${m.test_number} Q${m.question_number}${tagNote}${causeNote} one step at a time, then give me one check problem.`;
        setMobileView("chat");
        mistakesHandlers.onSendPrompt(prompt);
      };

      const onToggleCleared = () => {
        const nextStatus = isCleared ? "open" : "cleared";
        ariaNotify(nextStatus === "cleared" ? "Marked mistake cleared" : "Reopened mistake");
        void patchMistake(m, { status: nextStatus });
      };

      const onOpenTest = () => {
        mistakesHandlers.onOpenTestQuestion(m.test_slug, m.question_id);
      };

      const onRemember = () => {
        const rule = String(m.prevention_note || "").trim();
        const sol = String(m.solution || m.feedback || "").trim();
        const prefillBack = [rule ? `Next-time rule: ${rule}` : "", sol].filter(Boolean).join("\n\n");
        const tags = [String(m.topic_tag || "").trim(), "error-log"].filter(Boolean);
        const sourceUrl = state.activeTopicId
          ? `${window.location.origin}/#topic=${encodeURIComponent(state.activeTopicId)}&preview=${encodeURIComponent(ERROR_LOG_PATH)}`
          : "";
        void openRememberDialog({
          defaultDeck: state.activeTopic?.title || "Study",
          front: String(m.prompt || "").trim().slice(0, 1000),
          back: prefillBack.slice(0, 1800),
          hint: rule.slice(0, 260),
          tags,
          sourceText: [m.prompt, rule, m.feedback, m.solution].filter(Boolean).join("\n\n"),
          sourceHeading: `Test #${m.test_number} Q${m.question_number}${m.topic_tag ? ` (${m.topic_tag})` : ""}`,
          sourceId: state.activeTopicId || "",
          sourceRef: {
            mistake_id: mKey,
            test_slug: m.test_slug,
            question_id: m.question_id,
          },
          sourceLabel: `${state.activeTopic?.title || "Study"} — Test #${m.test_number} Q${m.question_number}`,
          sourceUrl,
          apiFetch: memoryApiFetch,
          onSaved: () => {
            state.memoryMistakeRefs.add(mKey);
            renderErrorLogView();
          },
          onUndone: () => {
            state.memoryMistakeRefs.delete(mKey);
            renderErrorLogView();
          },
        });
      };

      const hasLinkedTest = Boolean(m.test_slug);
      const hasMemory = Boolean(state.memoryEnabled);
      const itemRef = `Test #${m.test_number} Q${m.question_number}`;

      /** @type {import("toolbox-ui").CardPrimaryAction[]} */
      const primaryActions = [
        {
          label: "Ask Tutor",
          icon: "robot",
          variant: "ai",
          ariaLabel: `Ask Tutor about ${itemRef}`,
          onClick: onAskTutor,
        },
        {
          label: isCleared ? "Reopen" : "Mark Cleared",
          icon: isCleared ? "undo" : "check",
          ariaLabel: isCleared ? `Reopen ${itemRef}` : `Mark ${itemRef} cleared`,
          onClick: onToggleCleared,
        },
      ];

      /** @type {import("toolbox-ui").ActionMenuItem[]} */
      const overflowActions = [];
      if (hasMemory && hasLinkedTest) {
        overflowActions.push(
          {
            label: "Remember",
            icon: "memory",
            onSelect: onRemember,
          },
          {
            label: `Open Test #${m.test_number}`,
            icon: "arrow-right",
            onSelect: onOpenTest,
          },
        );
      } else if (hasMemory) {
        primaryActions.push({
          label: "Remember",
          icon: "memory",
          ariaLabel: `Save ${itemRef} to Memory`,
          onClick: onRemember,
        });
      } else if (hasLinkedTest) {
        primaryActions.push({
          label: `Test #${m.test_number}`,
          icon: "arrow-right",
          title: `Open Test #${m.test_number}`,
          ariaLabel: `Open Test #${m.test_number} Q${m.question_number}`,
          onClick: onOpenTest,
        });
      }

      const actions = createCardActions({
        primary: primaryActions,
        overflow: overflowActions,
        ariaLabel: `Actions for ${itemRef}`,
        moreLabel: `More actions for ${itemRef}`,
        className: "tb-no-print",
      });

      cardBody.append(cardHead, promptBox, causeRow, causeSelectWrap, prevRow);
      if (printSummary.childNodes.length > 0) {
        cardBody.append(printSummary);
      }
      cardBody.append(details);
      card.append(cardBody, actions);
      listForm.append(card);
    }
  }

  shell.append(listForm);
  container.append(shell);
}
