import { ariaNotify, printSection, showToast, tbIcon } from "toolbox-ui";
import { els, setMobileView } from "./dom.js";
import { renderStudyMarkdown, sanitizeDefensiveStream } from "./markdown.js";
import {
  formatStudyLevelLabel,
  isImageFilename,
  shortFilename,
  state,
} from "./state.js";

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
};

export function configureStudySheetHandlers(handlers = {}) {
  Object.assign(studySheetHandlers, handlers);
}

function getTopicSheetState(topicId) {
  const key = String(topicId || "default");
  let entry = sheetStateByTopic.get(key);
  if (!entry) {
    entry = {
      mode: "read",
      foldGuide: false,
      revealed: new Map(),
      marks: new Map(),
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

export function printCornellStudySheet() {
  const sheetEl = els.studySheetView?.querySelector(".cornell-page");
  if (!sheetEl) {
    showToast("Open the Pinned Study Sheet first.");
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
    empty.textContent = "Select a topic to open its Pinned Study Sheet.";
    container.append(empty);
    return;
  }

  const pinned = getPinnedTurns();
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
    s.marks.clear();
    renderStudySheetView();
    ariaNotify("Cover and Recall mode active");
  });
  modeSeg.append(readBtn, recallBtn);

  const pinBadge = document.createElement("span");
  pinBadge.className = "tb-badge tb-badge-warm num";
  pinBadge.textContent = `${pinned.length} pinned turn${pinned.length === 1 ? "" : "s"}`;

  tbLeft.append(modeSeg, pinBadge);

  const tbRight = document.createElement("div");
  tbRight.className = "study-sheet-toolbar-group";

  const foldBtn = document.createElement("button");
  foldBtn.type = "button";
  foldBtn.className = `btn btn-ghost btn-sm${s.foldGuide ? " is-active" : ""}`;
  foldBtn.setAttribute("aria-pressed", String(s.foldGuide));
  const foldSpan = document.createElement("span");
  foldSpan.textContent = "Fold-Over Print Guide";
  foldBtn.append(foldSpan);
  foldBtn.addEventListener("click", () => {
    s.foldGuide = !s.foldGuide;
    renderStudySheetView();
  });

  const printBtn = document.createElement("button");
  printBtn.type = "button";
  printBtn.className = "btn btn-sm";
  printBtn.disabled = pinned.length === 0;
  const printSpan = document.createElement("span");
  printSpan.textContent = "Print Sheet";
  printBtn.append(printSpan);
  printBtn.addEventListener("click", () => {
    printCornellStudySheet();
  });

  const exportBtn = document.createElement("button");
  exportBtn.type = "button";
  exportBtn.className = "btn btn-ghost btn-sm";
  exportBtn.disabled = pinned.length === 0;
  const exportSpan = document.createElement("span");
  exportSpan.textContent = "Export .md";
  exportBtn.append(exportSpan);
  exportBtn.addEventListener("click", () => {
    if (!state.activeTopicId) return;
    window.location.href = `/api/topics/${encodeURIComponent(state.activeTopicId)}/export?format=md&pinned_only=1`;
  });

  tbRight.append(foldBtn, printBtn, exportBtn);
  toolbar.append(tbLeft, tbRight);
  shell.append(toolbar);

  if (pinned.length === 0) {
    const empty = document.createElement("div");
    empty.className = "card-well mistake-empty-well";
    empty.textContent = "Pin explanations in Chat to build a Cornell study sheet.";
    shell.append(empty);
    container.append(shell);
    return;
  }

  const isRecall = s.mode === "recall";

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
    recallStrip.append(progress, recallActions);
    shell.append(recallStrip);
  }

  if (s.foldGuide) {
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
  pageTitle.textContent = topic.title || "Pinned Study Sheet";
  const pageSub = document.createElement("span");
  pageSub.className = "cornell-sub num";
  const lvl = formatStudyLevelLabel(topic.level);
  const totalTurns = (state.turns || []).length;
  pageSub.textContent = lvl
    ? `${lvl} · ${pinned.length} of ${totalTurns} turns`
    : `${pinned.length} of ${totalTurns} turns`;
  pageHead.append(pageTitle, pageSub);
  page.append(pageHead);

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
        renderStudySheetView();
      });

      const againBtn = document.createElement("button");
      againBtn.type = "button";
      againBtn.className = "cornell-self-btn is-again";
      againBtn.setAttribute("aria-pressed", String(currentMark === "again"));
      againBtn.textContent = "Another pass";
      againBtn.addEventListener("click", () => {
        s.marks.set(turn.id, currentMark === "again" ? "" : "again");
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
