/* Learn — DOM References, KaTeX Markdown Rendering & UI Atom Helpers */

import {
  confirmDialog,
  flushPendingUndoCommits,
  prefersReducedMotion,
  renderInlineMarkdown as renderSharedInlineMarkdown,
  renderMarkdown as renderSharedMarkdown,
  showUndoToast,
  tbIcon,
} from "toolbox-ui";

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);

// ── DOM References ──────────────────────────────────────────────────────────

export const els = {
  authView: $("auth-view"),
  googleSlot: $("google-signin-slot"),
  devLoginWrap: $("dev-login-wrap"),
  devLoginBtn: $("dev-login-btn"),
  authError: $("auth-error"),
  appShell: $("app-shell"),
  suiteMenu: $("suite-menu"),
  toggleAdvisorBtn: $("toggle-advisor-btn"),
  topbarShareBtn: $("topbar-share-btn"),
  topbarNewBtn: $("topbar-new-btn"),
  shortcutsDialog: $("shortcuts-dialog"),
  workspaceLayout: $("workspace-layout"),
  workspaceMain: $("workspace-main"),
  scrollJumpControls: $("scroll-jump-controls"),
  scrollTopBtn: $("scroll-top-btn"),
  scrollBottomBtn: $("scroll-bottom-btn"),
  advisorPane: $("advisor-pane"),
  advisorResizer: $("advisor-resizer"),
  advisorScrim: $("advisor-scrim"),
  advisorContextSubtitle: $("advisor-context-subtitle"),
  chatResetBtn: $("chat-reset-btn"),
  chatCloseBtn: $("chat-close-btn"),
  advisorThreadBar: $("advisor-thread-bar"),
  chatThreadSelect: $("chat-thread-select"),
  chatDeleteThreadBtn: $("chat-delete-thread-btn"),
  advisorMessages: $("advisor-messages"),
  advisorPrompts: $("advisor-prompts"),
  advisorForm: $("advisor-form"),
  advisorInput: $("advisor-input"),
  advisorCancelBtn: $("advisor-cancel-btn"),
  advisorSendBtn: $("advisor-send-btn"),
  offlineBanner: $("offline-banner"),
  offlineBannerText: $("offline-banner-text"),
  offlineSyncBtn: $("offline-sync-btn"),
  desktopDueBadge: $("desktop-due-badge"),
  mobileDueBadge: $("mobile-due-badge"),
  panelExplore: $("panel-explore"),
  panelReview: $("panel-review"),
  panelAtlas: $("panel-atlas"),
  exploreHome: $("explore-home"),
  sharedInboxList: $("shared-inbox-list"),
  continueBanner: $("continue-banner"),
  continueTitle: $("continue-title"),
  dueBanner: $("due-banner"),
  dueBannerText: $("due-banner-text"),
  customTopicForm: $("custom-topic-form"),
  customTopicInput: $("custom-topic-input"),
  customTopicSubmit: $("custom-topic-submit"),
  surpriseBtn: $("surprise-btn"),
  topicDealPanel: $("topic-deal-panel"),
  dealDomainTitle: $("deal-domain-title"),
  dealRerollBtn: $("deal-reroll-btn"),
  dealCloseBtn: $("deal-close-btn"),
  dealCards: $("deal-cards"),
  shuffleDomainsBtn: $("shuffle-domains-btn"),
  manageDomainsBtn: $("manage-domains-btn"),
  domainsGrid: $("domains-grid"),
  lessonLoading: $("lesson-loading"),
  lessonLoadingTitle: $("lesson-loading-title"),
  lessonLoadingSub: $("lesson-loading-sub"),
  lessonReader: $("lesson-reader"),
  backToExploreBtn: $("back-to-explore-btn"),
  lessonBreadcrumbs: $("lesson-breadcrumbs"),
  lessonDeleteBtn: $("lesson-delete-btn"),
  lessonDomainBadge: $("lesson-domain-badge"),
  lessonDepthBadge: $("lesson-depth-badge"),
  lessonStatusBadge: $("lesson-status-badge"),
  lessonSharedBadge: $("lesson-shared-badge"),
  lessonTitle: $("lesson-title"),
  lessonSubtitle: $("lesson-subtitle"),
  lessonSharedNote: $("lesson-shared-note"),
  lessonHook: $("lesson-hook"),
  lessonMediaStrip: $("lesson-media-strip"),
  lessonSections: $("lesson-sections"),
  deepenLessonBtn: $("deepen-lesson-btn"),
  genIllustrationBtn: $("gen-illustration-btn"),
  buildArtifactBtn: $("build-artifact-btn"),
  lessonArtifactsBox: $("lesson-artifacts-box"),
  lessonArtifactsList: $("lesson-artifacts-list"),
  lessonSynthesis: $("lesson-synthesis"),
  lessonConnectionsWrap: $("lesson-connections-wrap"),
  lessonConnectionsBody: $("lesson-connections-body"),
  lessonTakeawaysWrap: $("lesson-takeaways-wrap"),
  lessonTakeawaysList: $("lesson-takeaways-list"),
  lessonThreadsSection: $("lesson-threads-section"),
  lessonThreadsList: $("lesson-threads-list"),
  finishLessonBtn: $("finish-lesson-btn"),
  startQuizBtn: $("start-quiz-btn"),
  genCardsBtn: $("gen-cards-btn"),
  lessonRecsBtn: $("lesson-recs-btn"),
  lessonQuizPanel: $("lesson-quiz-panel"),
  lessonCardsPanel: $("lesson-cards-panel"),
  lessonRecsPanel: $("lesson-recs-panel"),
  // Review
  reviewDeckToggleBtn: $("review-deck-toggle-btn"),
  addManualCardBtn: $("add-manual-card-btn"),
  reviewDomainFilters: $("review-domain-filters"),
  reviewSessionView: $("review-session-view"),
  reviewBrowseView: $("review-browse-view"),
  reviewEmpty: $("review-empty"),
  reviewEmptyIcon: $("review-empty-icon"),
  reviewEmptyTitle: $("review-empty-title"),
  reviewEmptySub: $("review-empty-sub"),
  practiceUpcomingBtn: $("practice-upcoming-btn"),
  reviewGoExploreBtn: $("review-go-explore-btn"),
  reviewStage: $("review-stage"),
  reviewProgressLabel: $("review-progress-label"),
  reviewCardDomain: $("review-card-domain"),
  flashcardSurface: $("flashcard-surface"),
  flashcardVisual: $("flashcard-visual"),
  flashcardFront: $("flashcard-front"),
  flashcardHintWrap: $("flashcard-hint-wrap"),
  flashcardHintBtn: $("flashcard-hint-btn"),
  flashcardHintText: $("flashcard-hint-text"),
  flashcardBackWrap: $("flashcard-back-wrap"),
  flashcardBack: $("flashcard-back"),
  flashcardReopenLessonBtn: $("flashcard-reopen-lesson-btn"),
  flashcardEditBtn: $("flashcard-edit-btn"),
  reviewFlipDock: $("review-flip-dock"),
  revealAnswerBtn: $("reveal-answer-btn"),
  reviewGradeDock: $("review-grade-dock"),
  cardSearchInput: $("card-search-input"),
  deckList: $("deck-list"),
  // Atlas
  atlasTopBar: $("atlas-top-bar"),
  atlasSummarySub: $("atlas-summary-sub"),
  atlasShelfToggleBtn: $("atlas-shelf-toggle-btn"),
  atlasDomainFilters: $("atlas-domain-filters"),
  atlasTrailsView: $("atlas-trails-view"),
  atlasTopicDetail: $("atlas-topic-detail"),
  atlasShelfView: $("atlas-shelf-view"),
  atlasSearchInput: $("atlas-search-input"),
  atlasTopicsList: $("atlas-topics-list"),
  shelfKindFilters: $("shelf-kind-filters"),
  shelfStatusFilters: $("shelf-status-filters"),
  shelfList: $("shelf-list"),
  mobileBottomNav: $("mobile-bottom-nav"),
  // Dialogs
  lightboxDialog: $("lightbox-dialog"),
  lightboxTitle: $("lightbox-title"),
  lightboxImg: $("lightbox-img"),
  lightboxCaption: $("lightbox-caption"),
  lightboxAttribution: $("lightbox-attribution"),
  lightboxCloseBtn: $("lightbox-close-btn"),
  lightboxFoot: $("lightbox-foot"),
  lightboxDeleteBtn: $("lightbox-delete-btn"),
  lightboxReplaceBtn: $("lightbox-replace-btn"),
  illustrationDialog: $("illustration-dialog"),
  illustrationForm: $("illustration-form"),
  illustrationDialogTitle: $("illustration-dialog-title"),
  illustrationDialogClose: $("illustration-dialog-close"),
  illustrationStyleChips: $("illustration-style-chips"),
  illustrationSectionSelect: $("illustration-section-select"),
  illustrationPromptInput: $("illustration-prompt-input"),
  illustrationReplaceWrap: $("illustration-replace-wrap"),
  illustrationReplaceCheck: $("illustration-replace-check"),
  illustrationReplaceLabel: $("illustration-replace-label"),
  illustrationReplaceSelect: $("illustration-replace-select"),
  illustrationCancelBtn: $("illustration-cancel-btn"),
  illustrationSubmitBtn: $("illustration-submit-btn"),
  artifactDialog: $("artifact-dialog"),
  artifactDialogTitle: $("artifact-dialog-title"),
  artifactShareBtn: $("artifact-share-btn"),
  artifactOpenTab: $("artifact-open-tab"),
  artifactDeleteBtn: $("artifact-delete-btn"),
  artifactCloseBtn: $("artifact-close-btn"),
  artifactFrame: $("artifact-frame"),
  artifactAskForm: $("artifact-ask-form"),
  artifactAskInput: $("artifact-ask-input"),
  artifactAskSubmit: $("artifact-ask-submit"),
  shareDialog: $("share-dialog"),
  shareForm: $("share-form"),
  shareDialogTitle: $("share-dialog-title"),
  shareDialogClose: $("share-dialog-close"),
  shareTargetSummary: $("share-target-summary"),
  shareRecipientsWrap: $("share-recipients-wrap"),
  shareRecipientsList: $("share-recipients-list"),
  shareRecipientsEmpty: $("share-recipients-empty"),
  shareNoteInput: $("share-note-input"),
  shareIncludeTrailWrap: $("share-include-trail-wrap"),
  shareIncludeTrail: $("share-include-trail"),
  shareTrailLabel: $("share-trail-label"),
  shareLinkBox: $("share-link-box"),
  shareLinkInput: $("share-link-input"),
  shareCopyBtn: $("share-copy-btn"),
  shareSubmitBtn: $("share-submit-btn"),
  shareCancelBtn: $("share-cancel-btn"),
  domainsDialog: $("domains-dialog"),
  domainsCloseBtn: $("domains-close-btn"),
  domainsDoneBtn: $("domains-done-btn"),
  addDomainForm: $("add-domain-form"),
  newDomainName: $("new-domain-name"),
  domainsManageList: $("domains-manage-list"),
  cardEditDialog: $("card-edit-dialog"),
  cardEditForm: $("card-edit-form"),
  cardDialogTitle: $("card-dialog-title"),
  cardDialogClose: $("card-dialog-close"),
  cardDialogCancel: $("card-dialog-cancel"),
  cardModeToggle: $("card-mode-toggle"),
  cardModeAutofillBtn: $("card-mode-autofill-btn"),
  cardModeManualBtn: $("card-mode-manual-btn"),
  cardAutofillPane: $("card-autofill-pane"),
  cardAutofillText: $("card-autofill-text"),
  cardAutofillDropzone: $("card-autofill-dropzone"),
  cardAutofillFile: $("card-autofill-file"),
  cardAutofillBrowseBtn: $("card-autofill-browse-btn"),
  cardAutofillFileChipWrap: $("card-autofill-file-chip-wrap"),
  cardAutofillSubmit: $("card-autofill-submit"),
  cardManualPane: $("card-manual-pane"),
  cardAutofillStatus: $("card-autofill-status"),
  cardSaveBtn: $("card-save-btn"),
  cardFrontInput: $("card-front-input"),
  cardBackInput: $("card-back-input"),
  cardHintInput: $("card-hint-input"),
};

// ── KaTeX Math Rendering Post-Hook on Shared Markdown ───────────────────────

const MATH_TOKEN_RE =
  /(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\((?:\\.|[^\\)\n])+?\\\)|\$(?!\s)(?:\\.|[^$\\\n])+?(?<!\s)\$)/g;

export function renderMathNode(tex, displayMode = false) {
  const clean = String(tex || "").trim();
  const host = document.createElement(displayMode ? "div" : "span");
  host.className = displayMode ? "math-block" : "math-inline";
  if (typeof window !== "undefined" && window.katex && typeof window.katex.render === "function") {
    try {
      window.katex.render(clean, host, {
        displayMode,
        throwOnError: false,
        strict: false,
        trust: false,
      });
      return host;
    } catch {
      // fall through to clean code fallback
    }
  }
  const code = document.createElement("code");
  code.textContent = clean;
  host.append(code);
  return host;
}

export function renderMathInContainer(container) {
  if (!container) return;
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
  const textNodes = [];
  let node;
  while ((node = walker.nextNode())) {
    const val = node.nodeValue || "";
    if (!val.includes("$") && !val.includes("\\(") && !val.includes("\\[")) continue;
    const parent = node.parentElement;
    if (!parent || parent.closest("code, pre, script, style, .katex, .math-block, .math-inline")) {
      continue;
    }
    textNodes.push(node);
  }
  for (const textNode of textNodes) {
    const src = textNode.nodeValue || "";
    MATH_TOKEN_RE.lastIndex = 0;
    let last = 0;
    let match;
    const frag = document.createDocumentFragment();
    let changed = false;
    while ((match = MATH_TOKEN_RE.exec(src)) !== null) {
      const token = match[0];
      if (match.index > last) {
        frag.append(document.createTextNode(src.slice(last, match.index)));
      }
      let displayMode = false;
      let inner = "";
      if (token.startsWith("$$") && token.endsWith("$$")) {
        displayMode = true;
        inner = token.slice(2, -2);
      } else if (token.startsWith("\\[") && token.endsWith("\\]")) {
        displayMode = true;
        inner = token.slice(2, -2);
      } else if (token.startsWith("\\(") && token.endsWith("\\)")) {
        displayMode = false;
        inner = token.slice(2, -2);
      } else if (token.startsWith("$") && token.endsWith("$")) {
        displayMode = false;
        inner = token.slice(1, -1);
      }
      if (inner.trim()) {
        frag.append(renderMathNode(inner, displayMode));
        changed = true;
      } else {
        frag.append(document.createTextNode(token));
      }
      last = MATH_TOKEN_RE.lastIndex;
    }
    if (!changed) continue;
    if (last < src.length) {
      frag.append(document.createTextNode(src.slice(last)));
    }
    textNode.parentNode?.replaceChild(frag, textNode);
  }
}

export function renderMarkdown(container, source) {
  renderSharedMarkdown(container, source, { renderMath: renderMathInContainer });
}

export function renderInlineMarkdown(container, text) {
  renderSharedInlineMarkdown(container, text);
  renderMathInContainer(container);
}

// ── Hygiene, Icons & Platform Helpers ───────────────────────────────────────

export function safeExternalUrl(raw) {
  try {
    const parsed = new URL(String(raw || ""), window.location.origin);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return parsed.href;
    }
  } catch {
    return "";
  }
  return "";
}

export function renderSafeSvg(container, svgMarkup) {
  container.replaceChildren();
  if (!svgMarkup || !svgMarkup.trim()) return false;
  try {
    const doc = new DOMParser().parseFromString(svgMarkup, "image/svg+xml");
    const svg = doc.documentElement;
    if (!svg || svg.nodeName.toLowerCase() !== "svg" || doc.querySelector("parsererror")) {
      return false;
    }
    svg.querySelectorAll("script, foreignObject, iframe, object, embed").forEach((n) => n.remove());
    svg.querySelectorAll("*").forEach((node) => {
      for (const attr of Array.from(node.attributes)) {
        if (attr.name.toLowerCase().startsWith("on")) {
          node.removeAttribute(attr.name);
        }
      }
    });
    container.append(document.importNode(svg, true));
    return true;
  } catch {
    return false;
  }
}

export function openConfirmDialog({ title, message, confirmLabel = "Delete", danger = true }) {
  return confirmDialog({ title, message, confirmLabel, danger });
}

export function queueUndoableDelete({ label, commit, undo }) {
  flushPendingUndoCommits();
  showUndoToast(label, {
    durationMs: 5000,
    undoLabel: "Undo",
    onUndo: undo,
    onCommit: () => commit(),
  });
}

const ICON_ALIAS = {
  "arrow-up-right": "external",
  x: "close",
  "corner-down-right": "arrow-right",
};

export function makeUiIcon(kind, extraClass = "") {
  return tbIcon(ICON_ALIAS[kind] || kind, { className: extraClass });
}

export function makeCheckSvg() {
  return tbIcon("check", { className: "check-icon" });
}

export function setButtonWithCheck(btn, label) {
  btn.replaceChildren();
  const span = document.createElement("span");
  span.textContent = label;
  btn.append(makeCheckSvg(), span);
}

export function setTileLabel(btn, text) {
  const span = btn.querySelector("span:last-of-type") || btn.querySelector("span");
  if (span) span.textContent = text;
  else btn.textContent = text;
}

export function makeRobotIcon(size = 14) {
  return tbIcon("robot", { size });
}

export function setLabelWithRobotIcon(btn, label) {
  const span = document.createElement("span");
  span.textContent = label;
  btn.replaceChildren(makeRobotIcon(14), span);
}

export function renderFinishButton(isFinished) {
  els.finishLessonBtn.className = isFinished ? "btn btn-finished btn-block" : "btn btn-primary btn-block";
  if (isFinished) {
    setButtonWithCheck(els.finishLessonBtn, "Finished");
  } else {
    els.finishLessonBtn.replaceChildren();
    const span = document.createElement("span");
    span.textContent = "Finish Lesson";
    els.finishLessonBtn.append(span);
  }
}

export function preferredScrollBehavior() {
  return prefersReducedMotion() ? "instant" : "smooth";
}
