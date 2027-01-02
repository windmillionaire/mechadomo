import { ariaNotify, openRememberDialog, printSection, showToast, tbIcon } from "toolbox-ui";
import { memoryApiFetch } from "./api.js";
import { els, setMobileView } from "./dom.js";
import { renderStudyMarkdown, sanitizeDefensiveStream } from "./markdown.js";
import {
  formatStudyLevelLabel,
  isImageFilename,
  shortFilename,
  state,
} from "./state.js";

const CAUSE_LABELS = Object.freeze({
  concept: "Concept Gap",
  setup: "Setup / Method",
  slip: "Sign / Arithmetic",
  misread: "Misread Prompt",
});

/**
 * Inspect a turn's existing tool trace (`turn.steps`) to extract verification provenance.
 * Pure function with zero backend calls.
 *
 * @param {any} turn
 * @returns {{
 *   pythonVerified: boolean,
 *   filesRead: string[],
 *   filesReadCount: number,
 *   filesReadLabel: string,
 *   hasTrace: boolean,
 * }}
 */
export function extractTurnProvenance(turn) {
  const steps = Array.isArray(turn?.steps) ? turn.steps : [];
  let pythonVerified = false;
  /** @type {string[]} */
  const filesRead = [];
  const seenFiles = new Set();

  for (const st of steps) {
    if (!st || st.has_error || st.state === "ACTIVE") continue;
    const tool = String(st.tool || "").trim().toLowerCase();
    const detail = String(st.detail || "").trim();
    if (tool === "run_command" && /\bpython3?\b/i.test(detail)) {
      pythonVerified = true;
    }
    if ((tool.includes("read") || tool.includes("view")) && /(?:^|\/)uploads\/[^\s]+/i.test(detail)) {
      const name = shortFilename(detail);
      if (name && !seenFiles.has(name)) {
        seenFiles.add(name);
        filesRead.push(name);
      }
    }
  }

  const count = filesRead.length;
  let filesReadLabel = "";
  if (count > 0) {
    const allImages = filesRead.every((f) => isImageFilename(f));
    const noun = allImages ? (count === 1 ? "photo" : "photos") : (count === 1 ? "file" : "files");
    filesReadLabel = `Read ${count} ${noun}`;
  }

  return {
    pythonVerified,
    filesRead,
    filesReadCount: count,
    filesReadLabel,
    hasTrace: steps.length > 0,
  };
}

/** @type {Map<string, { mode: "read" | "recall", foldGuide: boolean, revealed: Map<string, boolean>, marks: Map<string, "" | "got" | "again"> }>} */
const sheetStateByTopic = new Map();

/** @type {Record<string, (...args: any[]) => any>} */
const studySheetHandlers = {
  onJumpToTurn: () => {},
  onOpenErrorLog: () => {},
};

export function configureStudySheetHandlers(handlers = {}) {
  Object.assign(studySheetHandlers, handlers);
}

function sheetRecallStorageKey(topicId) {
  return `study.sheetRecall.${topicId || "default"}`;
}

function loadPersistedRecallMarks(topicId) {
  const out = new Map();
  if (!topicId) return out;
  try {
    const raw = localStorage.getItem(sheetRecallStorageKey(topicId));
    if (!raw) return out;
    const parsed = JSON.parse(raw);
    const marksObj = parsed && typeof parsed === "object" ? (parsed.marks || parsed) : null;
    if (marksObj && typeof marksObj === "object") {
      for (const [k, v] of Object.entries(marksObj)) {
        if (v === "got" || v === "again") {
          out.set(String(k), v);
        }
      }
    }
  } catch { /* ignore */ }
  return out;
}

function persistRecallMarks(topicId, marksMap) {
  if (!topicId) return;
  try {
    /** @type {Record<string, string>} */
    const clean = {};
    for (const [k, v] of marksMap.entries()) {
      if (v === "got" || v === "again") clean[k] = v;
    }
    if (Object.keys(clean).length > 0) {
      localStorage.setItem(sheetRecallStorageKey(topicId), JSON.stringify({ marks: clean }));
    } else {
      localStorage.removeItem(sheetRecallStorageKey(topicId));
    }
  } catch { /* ignore */ }
}

function getTopicSheetState(topicId) {
  const key = String(topicId || "default");
  let entry = sheetStateByTopic.get(key);
  if (!entry) {
    entry = {
      mode: "read",
      foldGuide: false,
      revealed: new Map(),
      marks: loadPersistedRecallMarks(topicId),
    };
    sheetStateByTopic.set(key, entry);
  }
  return entry;
}

export function getPinnedTurns() {
  if (!state.activeTopicId) return [];
  const out = [];
  (state.turns || []).forEach((turn, idx) => {
    if (turn && turn.is_pinned) {
      out.push({ turn, turnNumber: idx + 1 });
    }
  });
  return out;
}

export function getOpenMistakeRules() {
  if (!state.activeTopicId) return [];
  if (!state.mistakesNeedsRefresh && Array.isArray(state.mistakes) && state.mistakes.length > 0) {
    return state.mistakes
      .filter((m) => m && m.status !== "cleared" && String(m.prevention_note || "").trim())
      .map((m) => ({
        test_slug: String(m.test_slug || ""),
        test_number: Number(m.test_number || 0),
        question_id: String(m.question_id || ""),
        question_number: Number(m.question_number || 0),
        topic_tag: String(m.topic_tag || ""),
        cause: String(m.cause || ""),
        prevention_note: String(m.prevention_note || "").trim(),
      }));
  }
  const summaryRules = state.mistakesSummary?.open_rules;
  if (!Array.isArray(summaryRules)) return [];
  return summaryRules.filter((r) => r && String(r.prevention_note || "").trim());
}

export function printCornellStudySheet() {
  const sheetEl = els.studySheetView?.querySelector(".cornell-page");
  if (!sheetEl) {
    showToast("Open the Study Sheet first.");
    return false;
  }
  const topicTitle = String(state.activeTopic?.title || "Study Sheet").trim();
  const s = getTopicSheetState(state.activeTopicId);
  const printTitle = s.foldGuide
    ? `${topicTitle} — Fold-Over Cornell Quiz`
    : `${topicTitle} — Cornell Study Sheet`;
  return printSection(sheetEl, { title: printTitle });
}

export function renderStudySheetView() {
  const container = els.studySheetView;
  if (!container) return;
  container.replaceChildren();

  if (!state.activeTopicId || !state.activeTopic) {
    const empty = document.createElement("div");
    empty.className = "native-tool-empty";
    empty.textContent = "Select a topic to open its Study Sheet.";
    container.append(empty);
    return;
  }

  const pinned = getPinnedTurns();
  const openRules = getOpenMistakeRules();
  const topic = state.activeTopic;
  const s = getTopicSheetState(state.activeTopicId);

  const shell = document.createElement("div");
  shell.className = "study-sheet-shell";

  const toolbar = document.createElement("div");
  toolbar.className = "study-sheet-toolbar tb-no-print";

  const tbLeft = document.createElement("div");
  tbLeft.className = "study-sheet-toolbar-group";

  const modeSeg = document.createElement("div");
  modeSeg.className = "tb-segmented";
  modeSeg.setAttribute("role", "group");
  modeSeg.setAttribute("aria-label", "Study sheet mode");

  const readBtn = document.createElement("button");
  readBtn.type = "button";
  readBtn.setAttribute("aria-pressed", String(s.mode === "read"));
  const readSpan = document.createElement("span");
  readSpan.textContent = "Read";
  readBtn.append(readSpan);
  readBtn.addEventListener("click", () => {
    s.mode = "read";
    renderStudySheetView();
  });

  const recallBtn = document.createElement("button");
  recallBtn.type = "button";
  recallBtn.setAttribute("aria-pressed", String(s.mode === "recall"));
  const recallSpan = document.createElement("span");
  recallSpan.textContent = "Cover & Recall";
  recallBtn.append(recallSpan);
  recallBtn.addEventListener("click", () => {
    s.mode = "recall";
    s.revealed.clear();
    renderStudySheetView();
    ariaNotify("Cover and Recall mode active");
  });
  modeSeg.append(readBtn, recallBtn);

  const pinBadge = document.createElement("span");
  pinBadge.className = "tb-badge tb-badge-warm num";
  pinBadge.textContent = `${pinned.length} pinned`;

  tbLeft.append(modeSeg, pinBadge);
  if (openRules.length > 0) {
    const rulesBadge = document.createElement("span");
    rulesBadge.className = "tb-badge tb-badge-accent num";
    rulesBadge.textContent = `${openRules.length} rule${openRules.length === 1 ? "" : "s"}`;
    tbLeft.append(rulesBadge);
  }

  const tbRight = document.createElement("div");
  tbRight.className = "study-sheet-toolbar-group study-sheet-toolbar-actions";

  const foldBtn = document.createElement("button");
  foldBtn.type = "button";
  foldBtn.className = `btn btn-ghost btn-sm study-sheet-fold-btn${s.foldGuide ? " is-active" : ""}`;
  foldBtn.setAttribute("aria-pressed", String(s.foldGuide));
  const foldSpan = document.createElement("span");
  foldSpan.textContent = "Fold-Over Print Guide";
  foldBtn.append(foldSpan);
  foldBtn.addEventListener("click", () => {
    s.foldGuide = !s.foldGuide;
    renderStudySheetView();
  });

  const exportBtn = document.createElement("button");
  exportBtn.type = "button";
  exportBtn.className = "btn btn-ghost btn-sm study-sheet-export-btn";
  exportBtn.disabled = pinned.length === 0 && openRules.length === 0;
  const exportSpan = document.createElement("span");
  exportSpan.textContent = "Export .md";
  exportBtn.append(exportSpan);
  exportBtn.addEventListener("click", () => {
    if (!state.activeTopicId) return;
    window.location.href = `/api/topics/${encodeURIComponent(state.activeTopicId)}/export?format=md&pinned_only=1`;
  });

  tbRight.append(foldBtn, exportBtn);
  toolbar.append(tbLeft, tbRight);
  shell.append(toolbar);

  if (pinned.length === 0 && openRules.length === 0) {
    const empty = document.createElement("div");
    empty.className = "card-well mistake-empty-well";
    empty.textContent = "Pin explanations in Chat or add Error Log rules to build your Study Sheet.";
    shell.append(empty);
    container.append(shell);
    return;
  }

  const isRecall = s.mode === "recall" && pinned.length > 0;

  if (isRecall) {
    const revealedCount = pinned.filter(({ turn }) => Boolean(s.revealed.get(turn.id))).length;
    const gotCount = pinned.filter(({ turn }) => s.marks.get(turn.id) === "got").length;
    const againCount = pinned.filter(({ turn }) => s.marks.get(turn.id) === "again").length;

    const recallStrip = document.createElement("div");
    recallStrip.className = "recall-strip tb-no-print";

    const progress = document.createElement("span");
    progress.className = "num";
    const strong = document.createElement("strong");
    strong.textContent = "Cover & Recall: ";
    const detailText = `${revealedCount} of ${pinned.length} revealed`
      + (gotCount > 0 ? ` · ${gotCount} got it` : "");
    progress.append(strong, document.createTextNode(detailText));

    const recallActions = document.createElement("div");
    recallActions.className = "study-sheet-toolbar-group";

    if (againCount > 0) {
      const retestBtn = document.createElement("button");
      retestBtn.type = "button";
      retestBtn.className = "btn btn-sm";
      const sp = document.createElement("span");
      sp.textContent = `Re-cover Another Pass (${againCount})`;
      retestBtn.append(sp);
      retestBtn.addEventListener("click", () => {
        for (const { turn } of pinned) {
          if (s.marks.get(turn.id) === "again") {
            s.revealed.set(turn.id, false);
          }
        }
        renderStudySheetView();
        ariaNotify("Re-covered items marked Another pass");
      });
      recallActions.append(retestBtn);
    }

    const revealAllBtn = document.createElement("button");
    revealAllBtn.type = "button";
    revealAllBtn.className = "btn btn-sm";
    const revSpan = document.createElement("span");
    revSpan.textContent = "Reveal All";
    revealAllBtn.append(revSpan);
    revealAllBtn.addEventListener("click", () => {
      for (const { turn } of pinned) s.revealed.set(turn.id, true);
      renderStudySheetView();
    });

    const coverAllBtn = document.createElement("button");
    coverAllBtn.type = "button";
    coverAllBtn.className = "btn btn-ghost btn-sm";
    const covSpan = document.createElement("span");
    covSpan.textContent = "Cover All";
    coverAllBtn.append(covSpan);
    coverAllBtn.addEventListener("click", () => {
      for (const { turn } of pinned) s.revealed.set(turn.id, false);
      renderStudySheetView();
    });

    recallActions.append(revealAllBtn, coverAllBtn);
    if (gotCount + againCount > 0) {
      const resetMarksBtn = document.createElement("button");
      resetMarksBtn.type = "button";
      resetMarksBtn.className = "btn btn-ghost btn-sm";
      const rSpan = document.createElement("span");
      rSpan.textContent = "Reset Marks";
      resetMarksBtn.append(rSpan);
      resetMarksBtn.addEventListener("click", () => {
        s.marks.clear();
        persistRecallMarks(state.activeTopicId, s.marks);
        renderStudySheetView();
      });
      recallActions.append(resetMarksBtn);
    }

    recallStrip.append(progress, recallActions);
    shell.append(recallStrip);
  }

  if (s.foldGuide && pinned.length > 0) {
    const foldBanner = document.createElement("div");
    foldBanner.className = "fold-banner tb-no-print";
    foldBanner.textContent = "Fold-Over layout active — print and fold vertically along the dashed crease to hide answers.";
    shell.append(foldBanner);
  }

  const page = document.createElement("article");
  page.className = `cornell-page tb-print-sheet${s.foldGuide ? " fold-preview" : ""}`;

  const pageHead = document.createElement("header");
  pageHead.className = "cornell-page-head tb-print-header";
  const pageTitle = document.createElement("h2");
  pageTitle.textContent = topic.title || "Study Sheet";
  const pageSub = document.createElement("span");
  pageSub.className = "cornell-sub num";
  const lvl = formatStudyLevelLabel(topic.level);
  const subParts = [];
  if (lvl) subParts.push(lvl);
  if (pinned.length > 0) {
    const totalTurns = (state.turns || []).length;
    subParts.push(`${pinned.length} of ${totalTurns} turns pinned`);
  }
  if (openRules.length > 0) {
    subParts.push(`${openRules.length} open Error Log rule${openRules.length === 1 ? "" : "s"}`);
  }
  pageSub.textContent = subParts.join(" · ");
  pageHead.append(pageTitle, pageSub);
  page.append(pageHead);

  if (pinned.length > 0) {
    const colHeaders = document.createElement("div");
    colHeaders.className = "cornell-col-headers";
    colHeaders.setAttribute("aria-hidden", "true");
    const cueH = document.createElement("div");
    cueH.textContent = "Cue / Question";
    const notesH = document.createElement("div");
    notesH.textContent = "Pinned Notes & Formulas";
    colHeaders.append(cueH, notesH);
    page.append(colHeaders);

    const rowsWrap = document.createElement("div");
    rowsWrap.className = "cornell-rows";

    for (const { turn, turnNumber } of pinned) {
      const row = document.createElement("section");
      row.className = "cornell-row tb-print-keep";

      const cueCol = document.createElement("div");
      cueCol.className = "cornell-cue-col";

      const cueQuestion = document.createElement("div");
      cueQuestion.className = "cornell-cue-question prose";
      renderStudyMarkdown(cueQuestion, turn.user_prompt || "Pinned explanation");

      const cueMeta = document.createElement("div");
      cueMeta.className = "cornell-cue-meta";

      const jumpBtn = document.createElement("button");
      jumpBtn.type = "button";
      jumpBtn.className = "cornell-cue-link tb-no-print";
      const jumpLabel = document.createElement("span");
      jumpLabel.className = "num";
      jumpLabel.textContent = `Turn #${turnNumber}`;
      jumpBtn.append(jumpLabel, tbIcon("arrow-right", "sm"));
      jumpBtn.addEventListener("click", () => {
        setMobileView("chat");
        studySheetHandlers.onJumpToTurn(turn.id);
      });
      cueMeta.append(jumpBtn);

      if (state.memoryEnabled) {
        const remBtn = document.createElement("button");
        remBtn.type = "button";
        remBtn.className = "cornell-cue-link tb-no-print";
        const remSpan = document.createElement("span");
        remSpan.textContent = "Remember";
        remBtn.append(tbIcon("memory", "sm"), remSpan);
        remBtn.addEventListener("click", () => {
          const cleanMd = sanitizeDefensiveStream(turn.response_md || "", { isFinal: true }).text.trim();
          const promptText = String(turn.user_prompt || "").trim();
          const sourceText = [
            promptText ? `Question:\n${promptText}` : "",
            cleanMd ? `Pinned Notes:\n${cleanMd}` : "",
          ]
            .filter(Boolean)
            .join("\n\n");
          const sourceUrl = state.activeTopicId
            ? `${window.location.origin}/#topic=${encodeURIComponent(state.activeTopicId)}&turn=${encodeURIComponent(turn.id)}`
            : "";
          void openRememberDialog({
            defaultDeck: topic.title || "Study",
            sourceHeading: promptText.slice(0, 180) || topic.title || "Study Sheet",
            sourceText,
            sourceId: state.activeTopicId || "",
            sourceRef: { turn_id: turn.id, source: "study_sheet" },
            sourceLabel: `${topic.title || "Study"} — Study Sheet`,
            sourceUrl,
            autoDraft: true,
            apiFetch: memoryApiFetch,
          });
        });
        cueMeta.append(remBtn);
      }

      const turnLvl = formatStudyLevelLabel(turn.level);
      if (turnLvl) {
        const lvlBadge = document.createElement("span");
        lvlBadge.className = "tb-badge";
        lvlBadge.textContent = turnLvl;
        cueMeta.append(lvlBadge);
      }

      const prov = extractTurnProvenance(turn);
      if (prov.pythonVerified) {
        const vBadge = document.createElement("span");
        vBadge.className = "tb-badge tb-badge-ok";
        vBadge.append(tbIcon("check", "sm"));
        const vSpan = document.createElement("span");
        vSpan.textContent = "Python verified";
        vBadge.append(vSpan);
        cueMeta.append(vBadge);
      }

      cueCol.append(cueQuestion, cueMeta);

      const notesCol = document.createElement("div");
      notesCol.className = "cornell-notes-col";

      const isRevealed = !isRecall || Boolean(s.revealed.get(turn.id));
      const notesProse = document.createElement("div");
      notesProse.className = `cornell-notes-prose prose${isRevealed ? "" : " is-covered"}`;
      const cleanMd = sanitizeDefensiveStream(turn.response_md || "", { isFinal: true }).text;
      renderStudyMarkdown(notesProse, cleanMd || turn.error || "_(No response recorded)_");
      notesCol.append(notesProse);

      if (isRecall && !isRevealed) {
        const veil = document.createElement("button");
        veil.type = "button";
        veil.className = "cornell-cover-veil tb-no-print";
        const veilTitle = document.createElement("strong");
        veilTitle.textContent = "Covered for self-test";
        const veilSub = document.createElement("span");
        veilSub.textContent = "Recite or sketch first, then tap to reveal";
        veil.append(veilTitle, veilSub);
        veil.addEventListener("click", () => {
          s.revealed.set(turn.id, true);
          renderStudySheetView();
        });
        notesCol.append(veil);
      } else if (isRecall && isRevealed) {
        const bar = document.createElement("div");
        bar.className = "cornell-revealed-bar tb-no-print";

        const checkGroup = document.createElement("div");
        checkGroup.className = "cornell-self-check";
        const currentMark = s.marks.get(turn.id) || "";

        const gotBtn = document.createElement("button");
        gotBtn.type = "button";
        gotBtn.className = "cornell-self-btn is-got";
        gotBtn.setAttribute("aria-pressed", String(currentMark === "got"));
        gotBtn.textContent = "Got it";
        gotBtn.addEventListener("click", () => {
          s.marks.set(turn.id, currentMark === "got" ? "" : "got");
          persistRecallMarks(state.activeTopicId, s.marks);
          renderStudySheetView();
        });

        const againBtn = document.createElement("button");
        againBtn.type = "button";
        againBtn.className = "cornell-self-btn is-again";
        againBtn.setAttribute("aria-pressed", String(currentMark === "again"));
        againBtn.textContent = "Another pass";
        againBtn.addEventListener("click", () => {
          s.marks.set(turn.id, currentMark === "again" ? "" : "again");
          persistRecallMarks(state.activeTopicId, s.marks);
          renderStudySheetView();
        });

        checkGroup.append(gotBtn, againBtn);

        const hideBtn = document.createElement("button");
        hideBtn.type = "button";
        hideBtn.className = "cornell-cue-link";
        hideBtn.textContent = "Cover again";
        hideBtn.addEventListener("click", () => {
          s.revealed.set(turn.id, false);
          renderStudySheetView();
        });

        bar.append(checkGroup, hideBtn);
        notesCol.append(bar);
      }

      row.append(cueCol, notesCol);
      rowsWrap.append(row);
    }

    page.append(rowsWrap);
  } else {
    const note = document.createElement("p");
    note.className = "cornell-empty-pins-note tb-no-print";
    note.textContent = "Pin explanations in Chat to add Cornell Q&A rows above.";
    page.append(note);
  }

  if (openRules.length > 0) {
    const rulesSection = document.createElement("section");
    rulesSection.className = "cornell-rules-section tb-print-keep";
    rulesSection.setAttribute("aria-label", "Error Log Next-Time Rules");

    const rulesHead = document.createElement("div");
    rulesHead.className = "cornell-rules-head";
    const rulesTitle = document.createElement("h3");
    rulesTitle.className = "cornell-summary-kicker";
    rulesTitle.textContent = `Error Log — Next-Time Rules (${openRules.length})`;

    const openLogBtn = document.createElement("button");
    openLogBtn.type = "button";
    openLogBtn.className = "text-btn tb-no-print";
    openLogBtn.textContent = "Open Error Log";
    openLogBtn.addEventListener("click", () => {
      studySheetHandlers.onOpenErrorLog();
    });
    rulesHead.append(rulesTitle, openLogBtn);
    rulesSection.append(rulesHead);

    const rulesList = document.createElement("ul");
    rulesList.className = "cornell-rules-list";
    for (const r of openRules) {
      const li = document.createElement("li");
      li.className = "cornell-rule-item";

      const meta = document.createElement("div");
      meta.className = "cornell-rule-meta";
      const refBadge = document.createElement("span");
      refBadge.className = "tb-badge tb-badge-accent num";
      refBadge.textContent = r.test_number && r.question_number
        ? `Test #${r.test_number} · Q${r.question_number}`
        : `${r.test_slug} · ${r.question_id}`;
      meta.append(refBadge);

      if (r.topic_tag) {
        const tagBadge = document.createElement("span");
        tagBadge.className = "tb-badge";
        tagBadge.textContent = r.topic_tag;
        meta.append(tagBadge);
      }
      if (r.cause && CAUSE_LABELS[r.cause]) {
        const causeBadge = document.createElement("span");
        causeBadge.className = "tb-badge tb-badge-warm";
        causeBadge.textContent = CAUSE_LABELS[r.cause];
        meta.append(causeBadge);
      }

      const textEl = document.createElement("p");
      textEl.className = "cornell-rule-text";
      textEl.textContent = r.prevention_note;

      li.append(meta, textEl);
      rulesList.append(li);
    }
    rulesSection.append(rulesList);
    page.append(rulesSection);
  }

  const summaryText = String(topic.description || "").trim();
  if (summaryText) {
    const summaryFooter = document.createElement("footer");
    summaryFooter.className = "cornell-summary-box tb-print-keep";
    const kicker = document.createElement("span");
    kicker.className = "cornell-summary-kicker";
    kicker.textContent = "Topic Synthesis";
    const p = document.createElement("p");
    p.textContent = summaryText;
    summaryFooter.append(kicker, p);
    page.append(summaryFooter);
  }

  shell.append(page);
  container.append(shell);
}
