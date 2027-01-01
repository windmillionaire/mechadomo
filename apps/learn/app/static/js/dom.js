/* Learn — DOM References, KaTeX Markdown Rendering & UI Atom Helpers */

import {
  confirmDialog,
  flushPendingUndoCommits,
  prefersReducedMotion,
  renderInlineMarkdown as renderSharedInlineMarkdown,
  renderMarkdown as renderSharedMarkdown,
  safeHttpUrl,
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
  lessonPrintBtn: $("lesson-print-btn"),
  lessonDeleteBtn: $("lesson-delete-btn"),
  lessonDomainBadge: $("lesson-domain-badge"),
  lessonCuesBadge: $("lesson-cues-badge"),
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
  lessonSavedCuesPanel: $("lesson-saved-cues-panel"),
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
  reviewPanelHeading: $("review-panel-heading"),
  reviewDeckToggleBtn: $("review-deck-toggle-btn"),
  addManualCardBtn: $("add-manual-card-btn"),
  reviewDomainFilters: $("review-domain-filters"),
  reviewSubbar: $("review-subbar"),
  reviewDomainSelect: $("review-domain-select"),
  reviewProgressLeft: $("review-progress-left"),
  reviewSessionView: $("review-session-view"),
  reviewBrowseView: $("review-browse-view"),
  reviewEmpty: $("review-empty"),
  reviewEmptyIcon: $("review-empty-icon"),
  reviewEmptyTitle: $("review-empty-title"),
  reviewEmptySub: $("review-empty-sub"),
  reviewEmptyUndoBtn: $("review-empty-undo-btn"),
  reviewEmptyInsights: $("review-empty-insights"),
  practiceUpcomingBtn: $("practice-upcoming-btn"),
  reviewGoExploreBtn: $("review-go-explore-btn"),
  reviewStage: $("review-stage"),
  reviewProgressLabel: $("review-progress-label"),
  reviewUndoBtn: $("review-undo-btn"),
  flashcardSourceHeader: $("flashcard-source-header"),
  reviewCardDomain: $("review-card-domain"),
  reviewCardLesson: $("review-card-lesson"),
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
  flashcardPauseBtn: $("flashcard-pause-btn"),
  reviewFlipDock: $("review-flip-dock"),
  revealAnswerBtn: $("reveal-answer-btn"),
  reviewGradeDock: $("review-grade-dock"),
  deckInsightsSlot: $("deck-insights-slot"),
  deckTriageFilters: $("deck-triage-filters"),
  cardSearchInput: $("card-search-input"),
  deckList: $("deck-list"),
  // Atlas
  atlasTopBar: $("atlas-top-bar"),
  atlasPanelHeading: $("atlas-panel-heading"),
  atlasSummarySub: $("atlas-summary-sub"),
  atlasShelfToggleBtn: $("atlas-shelf-toggle-btn"),
  atlasFilterToggleBtn: $("atlas-filter-toggle-btn"),
  atlasFilterBadge: $("atlas-filter-badge"),
  atlasFilterDrawer: $("atlas-filter-drawer"),
  atlasDomainFilters: $("atlas-domain-filters"),
  atlasLayoutTrails: $("atlas-layout-trails"),
  atlasLayoutRecent: $("atlas-layout-recent"),
  atlasStatusFilters: $("atlas-status-filters"),
  atlasDomainRecBar: $("atlas-domain-rec-bar"),
  atlasDomainRecLabel: $("atlas-domain-rec-label"),
  atlasDomainRecBtn: $("atlas-domain-rec-btn"),
  atlasDomainRecPanel: $("atlas-domain-rec-panel"),
  atlasTrailsView: $("atlas-trails-view"),
  atlasShelfView: $("atlas-shelf-view"),
  atlasSearchInput: $("atlas-search-input"),
  atlasTopicsList: $("atlas-topics-list"),
  shelfKindFilters: $("shelf-kind-filters"),
  shelfStatusFilters: $("shelf-status-filters"),
  shelfAddToggleBtn: $("shelf-add-toggle-btn"),
  shelfAddPanel: $("shelf-add-panel"),
  shelfAddForm: $("shelf-add-form"),
  shelfAddKindToggle: $("shelf-add-kind-toggle"),
  shelfAddKindBook: $("shelf-add-kind-book"),
  shelfAddKindVideo: $("shelf-add-kind-video"),
  shelfAddDomain: $("shelf-add-domain"),
  shelfAddTitle: $("shelf-add-title"),
  shelfAddCreatorLabel: $("shelf-add-creator-label"),
  shelfAddCreator: $("shelf-add-creator"),
  shelfAddMetaPrimaryLabel: $("shelf-add-meta-primary-label"),
  shelfAddMetaPrimary: $("shelf-add-meta-primary"),
  shelfAddAngle: $("shelf-add-angle"),
  shelfAddUrl: $("shelf-add-url"),
  shelfAddThumb: $("shelf-add-thumb"),
  shelfAddNote: $("shelf-add-note"),
  shelfAddCancelBtn: $("shelf-add-cancel-btn"),
  shelfAddSubmitBtn: $("shelf-add-submit-btn"),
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
  artifactDialogSub: $("artifact-dialog-sub"),
  artifactPrintBtn: $("artifact-print-btn"),
  artifactShareBtn: $("artifact-share-btn"),
  artifactOpenTab: $("artifact-open-tab"),
  artifactDeleteBtn: $("artifact-delete-btn"),
  artifactMoreBtn: $("artifact-more-btn"),
  artifactMorePopover: $("artifact-more-popover"),
  artifactMenuShareBtn: $("artifact-menu-share-btn"),
  artifactMenuPrintBtn: $("artifact-menu-print-btn"),
  artifactMenuDeleteBtn: $("artifact-menu-delete-btn"),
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
  shareSentDisclosure: $("share-sent-disclosure"),
  shareSentCount: $("share-sent-count"),
  shareSentList: $("share-sent-list"),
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
  cardVisualWrap: $("card-visual-wrap"),
  cardVisualPreview: $("card-visual-preview"),
  cardRemoveVisualBtn: $("card-remove-visual-btn"),
  cardVisualRemovedNote: $("card-visual-removed-note"),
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
  return safeHttpUrl(raw);
}

export function safeThumbnailUrl(raw) {
  const text = String(raw ?? "").trim();
  if (!text) return "";
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    if (code <= 0x1f || code === 0x7f) return "";
  }
  if (text.startsWith("//") || text.includes("\\")) return "";
  if (text.startsWith("/")) {
    const resolved = safeHttpUrl(text, { allowRelative: true });
    if (!resolved) return "";
    try {
      const baseOrigin =
        typeof window !== "undefined" &&
        window.location?.origin &&
        window.location.origin !== "null"
          ? window.location.origin
          : "http://localhost";
      const parsed = new URL(resolved, baseOrigin);
      if (parsed.origin !== baseOrigin) return "";
      return `${parsed.pathname}${parsed.search}${parsed.hash}`;
    } catch {
      return "";
    }
  }
  return safeHttpUrl(text);
}

const SVG_NS = "http://www.w3.org/2000/svg";
const XLINK_NS = "http://www.w3.org/1999/xlink";
const MAX_SVG_DEPTH = 24;
const MAX_SVG_NODES = 1500;

const SVG_ALLOWED_TAGS = new Map([
  ["svg", "svg"],
  ["g", "g"],
  ["path", "path"],
  ["circle", "circle"],
  ["ellipse", "ellipse"],
  ["rect", "rect"],
  ["line", "line"],
  ["polyline", "polyline"],
  ["polygon", "polygon"],
  ["text", "text"],
  ["tspan", "tspan"],
  ["textpath", "textPath"],
  ["defs", "defs"],
  ["lineargradient", "linearGradient"],
  ["radialgradient", "radialGradient"],
  ["stop", "stop"],
  ["clippath", "clipPath"],
  ["mask", "mask"],
  ["marker", "marker"],
  ["pattern", "pattern"],
  ["symbol", "symbol"],
  ["use", "use"],
  ["title", "title"],
  ["desc", "desc"],
]);

const SVG_TEXT_TAGS = new Set(["text", "tspan", "textpath", "title", "desc"]);
const SVG_HREF_TAGS = new Set(["use", "textpath"]);

const SVG_ALLOWED_ATTRS = new Map([
  // Layout & geometry
  ["viewbox", "viewBox"],
  ["width", "width"],
  ["height", "height"],
  ["x", "x"],
  ["y", "y"],
  ["x1", "x1"],
  ["y1", "y1"],
  ["x2", "x2"],
  ["y2", "y2"],
  ["cx", "cx"],
  ["cy", "cy"],
  ["r", "r"],
  ["rx", "rx"],
  ["ry", "ry"],
  ["d", "d"],
  ["points", "points"],
  ["dx", "dx"],
  ["dy", "dy"],
  ["rotate", "rotate"],
  ["preserveaspectratio", "preserveAspectRatio"],
  ["gradientunits", "gradientUnits"],
  ["gradienttransform", "gradientTransform"],
  ["patternunits", "patternUnits"],
  ["patterntransform", "patternTransform"],
  ["markerunits", "markerUnits"],
  ["markerwidth", "markerWidth"],
  ["markerheight", "markerHeight"],
  ["refx", "refX"],
  ["refy", "refY"],
  ["orient", "orient"],
  ["offset", "offset"],
  ["spreadmethod", "spreadMethod"],
  ["fx", "fx"],
  ["fy", "fy"],
  ["fr", "fr"],
  ["startoffset", "startOffset"],
  ["method", "method"],
  ["spacing", "spacing"],
  // Presentation
  ["fill", "fill"],
  ["fill-opacity", "fill-opacity"],
  ["fill-rule", "fill-rule"],
  ["stroke", "stroke"],
  ["stroke-width", "stroke-width"],
  ["stroke-opacity", "stroke-opacity"],
  ["stroke-dasharray", "stroke-dasharray"],
  ["stroke-dashoffset", "stroke-dashoffset"],
  ["stroke-linecap", "stroke-linecap"],
  ["stroke-linejoin", "stroke-linejoin"],
  ["opacity", "opacity"],
  ["color", "color"],
  ["transform", "transform"],
  ["font-size", "font-size"],
  ["font-weight", "font-weight"],
  ["font-style", "font-style"],
  ["font-family", "font-family"],
  ["text-anchor", "text-anchor"],
  ["dominant-baseline", "dominant-baseline"],
  ["letter-spacing", "letter-spacing"],
  ["stop-color", "stop-color"],
  ["stop-opacity", "stop-opacity"],
  ["clip-rule", "clip-rule"],
  ["vector-effect", "vector-effect"],
  // Local paint / clip / marker references
  ["clip-path", "clip-path"],
  ["mask", "mask"],
  ["marker-start", "marker-start"],
  ["marker-mid", "marker-mid"],
  ["marker-end", "marker-end"],
  // Identity & accessibility
  ["id", "id"],
  ["class", "class"],
  ["role", "role"],
  ["aria-label", "aria-label"],
  ["aria-labelledby", "aria-labelledby"],
  ["aria-hidden", "aria-hidden"],
  ["focusable", "focusable"],
]);

const SVG_URL_CAPABLE_ATTRS = new Set([
  "fill",
  "stroke",
  "clip-path",
  "mask",
  "marker-start",
  "marker-mid",
  "marker-end",
]);

const SVG_UNSAFE_XML_DECL_RE = /<!\s*(?:DOCTYPE|ENTITY)\b/i;
const SVG_LOCAL_FRAGMENT_RE = /^#[A-Za-z_][A-Za-z0-9_.:-]*$/;
const SVG_LOCAL_URL_INNER_RE =
  /^(?:#[A-Za-z_][A-Za-z0-9_.:-]*|'#[A-Za-z_][A-Za-z0-9_.:-]*'|"#[A-Za-z_][A-Za-z0-9_.:-]*")$/;
const SVG_URL_FUNC_RE = /url\s*\(\s*([^)]*)\)/gi;
const SVG_DANGEROUS_VAL_RE = /(?:javascript|vbscript|data)\s*:|expression\s*\(|@import/i;

function hasUnsafeSvgControlChar(text) {
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    if ((code < 0x20 && code !== 0x09 && code !== 0x0a && code !== 0x0d) || code === 0x7f) {
      return true;
    }
  }
  return false;
}

function isSafeSvgAttrValue(canonicalAttr, value) {
  if (hasUnsafeSvgControlChar(value)) return false;
  if (SVG_DANGEROUS_VAL_RE.test(value)) return false;
  if (/url\s*\(/i.test(value)) {
    if (!SVG_URL_CAPABLE_ATTRS.has(canonicalAttr)) return false;
    SVG_URL_FUNC_RE.lastIndex = 0;
    const matches = [...value.matchAll(SVG_URL_FUNC_RE)];
    if (!matches.length) return false;
    for (const m of matches) {
      if (!SVG_LOCAL_URL_INNER_RE.test(String(m[1] || "").trim())) {
        return false;
      }
    }
    const stripped = value.replace(SVG_URL_FUNC_RE, "");
    if (/url\s*\(/i.test(stripped)) return false;
  }
  return true;
}

export function renderSafeSvg(container, svgMarkup) {
  container.replaceChildren();
  if (typeof svgMarkup !== "string" || !svgMarkup.trim()) return false;
  if (SVG_UNSAFE_XML_DECL_RE.test(svgMarkup)) return false;
  try {
    const doc = new DOMParser().parseFromString(svgMarkup, "image/svg+xml");
    const svg = doc.documentElement;
    if (
      !svg ||
      doc.querySelector?.("parsererror") ||
      (doc.getElementsByTagName && doc.getElementsByTagName("parsererror").length > 0)
    ) {
      return false;
    }
    const rootName = String(svg.localName || svg.nodeName || "").toLowerCase();
    if (rootName !== "svg") return false;
    if (svg.namespaceURI && svg.namespaceURI !== SVG_NS) return false;

    let nodeCount = 0;
    let aborted = false;

    const rebuildElement = (srcEl, depth) => {
      if (aborted) return null;
      if (depth > MAX_SVG_DEPTH) {
        aborted = true;
        return null;
      }
      if (srcEl.namespaceURI && srcEl.namespaceURI !== SVG_NS) {
        return null;
      }
      const tagLower = String(srcEl.localName || srcEl.nodeName || "").toLowerCase();
      const canonicalTag = SVG_ALLOWED_TAGS.get(tagLower);
      if (!canonicalTag) return null;

      nodeCount += 1;
      if (nodeCount > MAX_SVG_NODES) {
        aborted = true;
        return null;
      }

      const out = document.createElementNS(SVG_NS, canonicalTag);
      for (const attr of Array.from(srcEl.attributes || [])) {
        const rawName = String(attr.name || "").trim();
        const nameLower = rawName.toLowerCase();
        const localLower = String(attr.localName || rawName).toLowerCase();
        if (!nameLower || nameLower === "xmlns" || nameLower.startsWith("xmlns:")) {
          continue;
        }
        if (nameLower.startsWith("on") || localLower.startsWith("on") || nameLower === "style") {
          continue;
        }

        const val = String(attr.value ?? "").trim();
        const isHrefAttr =
          nameLower === "href" ||
          nameLower === "xlink:href" ||
          (localLower === "href" && (!attr.namespaceURI || attr.namespaceURI === XLINK_NS));
        if (isHrefAttr) {
          if (SVG_HREF_TAGS.has(tagLower) && SVG_LOCAL_FRAGMENT_RE.test(val)) {
            out.setAttribute("href", val);
          }
          continue;
        }

        if (rawName.includes(":")) continue;
        const canonicalAttr = SVG_ALLOWED_ATTRS.get(nameLower);
        if (!canonicalAttr) continue;
        if (!isSafeSvgAttrValue(canonicalAttr, val)) continue;
        out.setAttribute(canonicalAttr, val);
      }

      const allowText = SVG_TEXT_TAGS.has(tagLower);
      for (const child of Array.from(srcEl.childNodes || [])) {
        if (aborted) return null;
        if (child.nodeType === 1) {
          const rebuiltChild = rebuildElement(child, depth + 1);
          if (rebuiltChild) out.append(rebuiltChild);
        } else if (child.nodeType === 3 && allowText) {
          const txt = String(child.nodeValue ?? "");
          if (txt) out.append(document.createTextNode(txt));
        }
      }
      return out;
    };

    const safeRoot = rebuildElement(svg, 0);
    if (aborted || !safeRoot) return false;
    container.append(safeRoot);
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
