/* Learn — Mobile-First Micro-Learning PWA (Shared Toolbox UI Chassis) */

import {
  attachAutofillPane,
  attachBackdropDismiss,
  checkServerAwake,
  closeDialog,
  confirmDialog,
  createOfflineQueue,
  disableAutofill,
  fetchBootstrap,
  flushPendingUndoCommits,
  focusIfFinePointer,
  initAdvisorDrawer,
  initChatAutoScroll,
  initChatComposer,
  initGoogleSignIn,
  initPaneResizer,
  initShortcutsDialog,
  openDialog,
  prefersReducedMotion,
  preserveViewportState,
  purgeOnSignOut,
  renderInlineMarkdown as renderSharedInlineMarkdown,
  renderLiveActivity,
  renderMarkdown as renderSharedMarkdown,
  renderProposalBatchBar,
  renderProposalCard,
  renderTurnFooter,
  sanitizeStreamingProposals,
  scrollIntoViewSafe,
  showToast,
  showUndoToast,
  swapPanel,
  syncPendingProposalPlaceholder,
  tbIcon,
} from "toolbox-ui";

const $ = (id) => document.getElementById(id);

const PROPOSAL_FENCE_TAG = "learn-proposal";
const STORAGE_KEYS = {
  advisorWidth: "learn.advisorWidthPx",
  advisorOpen: "learn.advisorOpen",
};

const offlineReviewQueue = createOfflineQueue("learn-offline-v1", "pending_reviews");

async function enqueuePendingReview(payload, owner) {
  const id = payload?.client_review_id || `lrev_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  return offlineReviewQueue.enqueue("review_grade", { ...payload, client_review_id: id }, id, owner);
}

async function listPendingReviews() {
  const records = await offlineReviewQueue.list();
  return records.map((rec) => ({
    ...(rec.payload || {}),
    user_scope: rec.user_scope,
    client_review_id: rec.payload?.client_review_id || rec.client_id,
  }));
}

async function removePendingReview(clientReviewId, owner) {
  if (!clientReviewId) return;
  await offlineReviewQueue.remove([clientReviewId], owner);
}

// ── KaTeX Math Rendering Post-Hook on Shared Markdown ───────────────────────

const MATH_TOKEN_RE = /(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\((?:\\.|[^\\)\n])+?\\\)|\$(?!\s)(?:\\.|[^$\\\n])+?(?<!\s)\$)/g;

function renderMathNode(tex, displayMode = false) {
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

function renderMathInContainer(container) {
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

function renderMarkdown(container, source) {
  renderSharedMarkdown(container, source, { renderMath: renderMathInContainer });
}

function renderInlineMarkdown(container, text) {
  renderSharedInlineMarkdown(container, text);
  renderMathInContainer(container);
}

const state = {
  user: null,
  suite: null,
  googleClientId: "",
  devBypassEnabled: false,
  artifactOrigin: "",
  youtubeEnabled: false,
  preferences: {
    fast_mode: false,
    pinned_domains: [],
    hidden_domains: [],
    custom_domains: [],
  },
  activeTab: "explore",
  reviewView: "session",
  atlasView: "trails",
  domainsFeatured: [],
  domainsAll: [],
  activeDeal: null,
  activeLesson: null,
  continueLesson: null,
  sharedInbox: [],
  shareRecipients: null,
  shareContext: null,
  shareSelectedEmails: new Set(),
  dueCount: 0,
  totalCards: 0,
  reviewDomainFilter: "",
  reviewQueue: [],
  reviewIndex: 0,
  reviewFlipped: false,
  grading: false,
  reviewShownAt: 0,
  reviewReviewedToday: 0,
  allCards: [],
  atlas: null,
  atlasDomainFilter: "",
  atlasPageLimit: 40,
  atlasDetailLesson: null,
  shelfKindFilter: "",
  shelfStatusFilter: "",
  // AI Guide drawer
  advisorOpen: false,
  advisorThreads: [],
  activeThreadId: null,
  advisorStreaming: false,
  artifactContext: "",
  activeArtifact: null,
  activeArtifactLesson: null,
  activeLightboxMedia: null,
  activeLightboxLesson: null,
  illustrationContext: null,
  editingCardId: null,
  offlineMode: false,
  pendingSyncCount: 0,
  quizLoading: false,
  recsLoading: false,
};

let _advisorThreadsInFlight = null;
let _gisCtrl = null;
let _gisInitTimer = null;
let _shortcutsCtrl = null;
let _advisorDrawerCtrl = null;
let _advisorResizerCtrl = null;
let _advisorScrollCtrl = null;
let _advisorComposerCtrl = null;
let _cardAutofillCtrl = null;

// ── DOM References ──────────────────────────────────────────────────────────

const els = {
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

// ── Hygiene & Platform Helpers ──────────────────────────────────────────────

function safeExternalUrl(raw) {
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

function renderSafeSvg(container, svgMarkup) {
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

function openConfirmDialog({ title, message, confirmLabel = "Delete", danger = true }) {
  return confirmDialog({ title, message, confirmLabel, danger });
}

function queueUndoableDelete({ label, commit, undo }) {
  flushPendingUndoCommits();
  showUndoToast(label, {
    durationMs: 5000,
    undoLabel: "Undo",
    onUndo: undo,
    onCommit: () => commit(),
  });
}

// ── API Fetch Wrapper ───────────────────────────────────────────────────────

async function apiJson(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  let body = options.body;
  if (body && typeof body === "object" && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const resp = await fetch(path, {
    ...options,
    headers,
    body,
    credentials: "same-origin",
  });
  const isOfflineCached = resp.headers.get("X-Learn-Offline-Cache") === "1";
  if (isOfflineCached) {
    setOfflineBanner(true);
  }
  if (resp.status === 401) {
    showAuthGate();
    throw new Error("Sign in required.");
  }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    if (resp.status === 503 && data.offline) {
      setOfflineBanner(true);
    }
    throw new Error(data.detail || data.error || `Request failed (${resp.status})`);
  }
  if (!isOfflineCached && state.offlineMode && path.startsWith("/api/")) {
    setOfflineBanner(false);
  }
  return data;
}

function setOfflineBanner(isOffline) {
  state.offlineMode = Boolean(isOffline);
  const show = state.offlineMode || state.pendingSyncCount > 0;
  els.offlineBanner.hidden = !show;
  if (state.offlineMode) {
    els.offlineBannerText.textContent =
      state.pendingSyncCount > 0
        ? `Offline/asleep — ${state.pendingSyncCount} flashcard review(s) queued locally.`
        : "Offline or sleeping host — saved flashcards & cached lessons remain available.";
    els.offlineSyncBtn.hidden = false;
  } else if (state.pendingSyncCount > 0) {
    els.offlineBannerText.textContent = `${state.pendingSyncCount} queued flashcard review(s) ready to sync.`;
    els.offlineSyncBtn.hidden = false;
  }
}

// ── Auth Gate & Dark-Mode Google Sign-In ────────────────────────────────────

function showAuthGate(errorMsg = "") {
  flushPendingUndoCommits();
  state.user = null;
  offlineReviewQueue.setUserScope(state.user?.id);
  state.suite = null;
  els.appShell.hidden = true;
  els.authView.hidden = false;
  els.devLoginWrap.hidden = !state.devBypassEnabled;
  els.authError.hidden = !errorMsg;
  els.authError.textContent = errorMsg;
  mountGoogleSignIn();
  scheduleScrollJumpSync();
}

function mountGoogleSignIn() {
  if (!state.googleClientId || !els.googleSlot) return;
  if (!_gisCtrl) {
    _gisCtrl = initGoogleSignIn({
      slot: els.googleSlot,
      clientId: state.googleClientId,
      onCredential: async (credential) => {
        try {
          els.authError.hidden = true;
          await apiJson("/api/auth/google", {
            method: "POST",
            body: { credential },
          });
          await bootstrapApp();
        } catch (err) {
          els.authError.textContent = err.message || "Google sign-in failed.";
          els.authError.hidden = false;
        }
      },
    });
  }
  if (_gisCtrl.render()) return;
  if (_gisInitTimer) clearInterval(_gisInitTimer);
  let tries = 0;
  _gisInitTimer = setInterval(() => {
    tries += 1;
    if (!els.authView.hidden && _gisCtrl?.render()) {
      clearInterval(_gisInitTimer);
      _gisInitTimer = null;
    } else if (tries > 40) {
      clearInterval(_gisInitTimer);
      _gisInitTimer = null;
    }
  }, 150);
}

function renderSuiteSwitcher() {
  els.suiteMenu?.setSuite({ suite: state.suite, user: state.user }, state.user);
}

// ── Tabs, Icons & URL Hash State Persistence ────────────────────────────────

let _applyingHistory = false;

const ICON_ALIAS = {
  "arrow-up-right": "external",
  x: "close",
  "corner-down-right": "arrow-right",
};

function makeUiIcon(kind, extraClass = "") {
  return tbIcon(ICON_ALIAS[kind] || kind, { className: extraClass });
}

function makeCheckSvg() {
  return tbIcon("check", { className: "check-icon" });
}

function setButtonWithCheck(btn, label) {
  btn.replaceChildren();
  const span = document.createElement("span");
  span.textContent = label;
  btn.append(makeCheckSvg(), span);
}

function setTileLabel(btn, text) {
  const span = btn.querySelector("span:last-of-type") || btn.querySelector("span");
  if (span) span.textContent = text;
  else btn.textContent = text;
}

function makeRobotIcon(size = 14) {
  return tbIcon("robot", { size });
}

function setLabelWithRobotIcon(btn, label) {
  const span = document.createElement("span");
  span.textContent = label;
  btn.replaceChildren(makeRobotIcon(14), span);
}

function renderFinishButton(isFinished) {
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

function updateHash({ push = false } = {}) {
  const params = new URLSearchParams();
  if (state.activeTab !== "explore") params.set("tab", state.activeTab);
  if (state.activeTab === "explore" && state.activeLesson?.id) {
    params.set("lesson", state.activeLesson.id);
  }
  if (state.activeTab === "atlas") {
    if (state.atlasView !== "trails") {
      params.set("atlas", state.atlasView);
    } else if (state.atlasDetailLesson?.id) {
      params.set("topic", state.atlasDetailLesson.id);
    }
  }
  if (state.activeTab === "review" && state.reviewView !== "session") {
    params.set("review", state.reviewView);
  }
  const next = params.toString() ? `#${params.toString()}` : "";
  if (window.location.hash !== next) {
    const url = `${window.location.pathname}${next}`;
    if (push) {
      history.pushState({ hash: next }, "", url);
    } else {
      history.replaceState({ hash: next }, "", url);
    }
  }
}

async function applyHashState({ resetDefaults = false } = {}) {
  if (_applyingHistory) return;
  _applyingHistory = true;
  try {
    const raw = window.location.hash.replace(/^#/, "");
    const params = new URLSearchParams(raw);
    const shareId = params.get("share");
    if (shareId) {
      await openSharedTopic(shareId);
      return;
    }
    const tab = params.get("tab") || (resetDefaults ? "explore" : state.activeTab);
    const lessonId = params.get("lesson");
    const atlasTopicId = params.get("topic");
    const atlasView = params.get("atlas") || (resetDefaults ? "trails" : state.atlasView);
    const reviewView = params.get("review") || (resetDefaults ? "session" : state.reviewView);

    if (["trails", "shelf"].includes(atlasView)) {
      state.atlasView = atlasView;
    } else if (resetDefaults) {
      state.atlasView = "trails";
    }
    if (["session", "browse"].includes(reviewView)) {
      state.reviewView = reviewView;
    }

    const resolvedTab = ["explore", "review", "atlas"].includes(tab) ? tab : "explore";
    if (resolvedTab === "atlas" && !atlasTopicId && resetDefaults && state.atlasDetailLesson) {
      state.atlasDetailLesson = null;
    }

    await switchTab(resolvedTab, { skipHash: true });
    if (lessonId && (!state.activeLesson || state.activeLesson.id !== lessonId)) {
      await openLesson(lessonId, { skipHash: true });
    } else if (!lessonId && resetDefaults && state.activeTab === "explore") {
      showExploreHome({ skipHash: true });
    }
    if (state.activeTab === "atlas") {
      if (atlasTopicId) {
        await openAtlasTopicDetail(atlasTopicId, { skipHash: true });
      } else if (resetDefaults && state.atlasDetailLesson) {
        closeAtlasTopicDetail({ skipHash: true });
      }
    }
  } finally {
    _applyingHistory = false;
  }
}

async function switchTab(tab, { skipHash = false, pushHistory = true } = {}) {
  const changed = state.activeTab !== tab;
  state.activeTab = tab;
  swapPanel(
    els.workspaceMain,
    () => {
      els.panelExplore.hidden = tab !== "explore";
      els.panelReview.hidden = tab !== "review";
      els.panelAtlas.hidden = tab !== "atlas";
    },
    { revealSelector: ".tab-panel" },
  );

  document.querySelectorAll(".tab-btn, .bottom-nav-btn").forEach((btn) => {
    const active = btn.dataset.tab === tab;
    btn.classList.toggle("active", active);
    if (btn.getAttribute("role") === "tab") {
      btn.setAttribute("aria-selected", String(active));
    }
    if (active) {
      btn.setAttribute("aria-current", "page");
    } else {
      btn.removeAttribute("aria-current");
    }
  });

  if (!skipHash) updateHash({ push: pushHistory && changed });
  syncTopbarShareVisibility();
  els.workspaceMain.scrollTo({ top: 0, behavior: "instant" });

  if (tab === "review") {
    await loadReviewData();
  } else if (tab === "atlas") {
    await loadAtlasData({ refreshDetail: changed && Boolean(state.atlasDetailLesson) });
  } else if (tab === "explore" && !state.activeLesson) {
    renderHomeQuickBanners();
    loadSharedInbox();
  }
  scheduleScrollJumpSync();
}

// ── Floating Scroll Top / Bottom Carets & Quiz Collapse ─────────────────────

const SCROLL_JUMP_MIN_OVERFLOW_PX = 120;
let _scrollJumpRaf = 0;

function preferredScrollBehavior() {
  return prefersReducedMotion() ? "instant" : "smooth";
}

function isLessonQuizOpen() {
  if (state.activeTab !== "explore" || els.lessonReader.hidden || els.lessonQuizPanel.hidden) {
    return false;
  }
  const details = els.lessonQuizPanel.querySelector(".quiz-results-details");
  if (details) {
    return details.open;
  }
  return els.lessonQuizPanel.childElementCount > 0;
}

function closeOpenQuizIfAny() {
  if (!isLessonQuizOpen()) return false;
  const details = els.lessonQuizPanel.querySelector(".quiz-results-details");
  if (details) {
    details.open = false;
  } else {
    els.lessonQuizPanel.hidden = true;
  }
  return true;
}

function syncScrollJumpControls() {
  const dock = els.scrollJumpControls;
  const scroller = els.workspaceMain;
  if (!dock || !scroller) return;

  const maxScroll = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
  const hasOverflow = maxScroll >= SCROLL_JUMP_MIN_OVERFLOW_PX;
  const quizOpen = isLessonQuizOpen();
  const shouldShow = !els.appShell.hidden && (hasOverflow || quizOpen);

  const wasVisible = dock.dataset.visible === "true";
  dock.dataset.visible = shouldShow ? "true" : "false";
  dock.dataset.hasOverflow = hasOverflow ? "true" : "false";
  dock.dataset.quizOpen = quizOpen ? "true" : "false";

  const canScrollUp = scroller.scrollTop > 4;
  const canScrollDown = maxScroll - scroller.scrollTop > 4;
  const upActive = shouldShow && canScrollUp;
  const downActive = shouldShow && (canScrollDown || quizOpen);

  els.scrollTopBtn.setAttribute("aria-disabled", String(!upActive));
  els.scrollBottomBtn.setAttribute("aria-disabled", String(!downActive));

  const downLabel = quizOpen ? "Close quiz and scroll to bottom" : "Scroll to bottom";
  els.scrollBottomBtn.setAttribute("aria-label", downLabel);
  els.scrollBottomBtn.title = downLabel;

  if (wasVisible && !shouldShow && dock.contains(document.activeElement)) {
    scroller.focus({ preventScroll: true });
  }
}

function scheduleScrollJumpSync() {
  if (_scrollJumpRaf) return;
  _scrollJumpRaf = requestAnimationFrame(() => {
    _scrollJumpRaf = 0;
    syncScrollJumpControls();
  });
}

function getContextLesson() {
  if (state.activeArtifactLesson && els.artifactDialog?.open) {
    return state.activeArtifactLesson;
  }
  if (state.activeTab === "atlas" && state.atlasDetailLesson) {
    return state.atlasDetailLesson;
  }
  return state.activeLesson || null;
}

function syncTopbarShareVisibility() {
  els.topbarShareBtn.hidden = !(state.activeTab === "explore" && Boolean(state.activeLesson));
}

function updateDueBadges() {
  const n = Math.max(0, Number(state.dueCount || 0));
  const txt = n > 99 ? "99+" : String(n);
  const deskSpan = els.desktopDueBadge.querySelector("span");
  if (deskSpan) deskSpan.textContent = txt;
  else els.desktopDueBadge.textContent = txt;
  els.desktopDueBadge.hidden = n === 0;
  const mobSpan = els.mobileDueBadge.querySelector("span");
  if (mobSpan) mobSpan.textContent = txt;
  else els.mobileDueBadge.textContent = txt;
  els.mobileDueBadge.hidden = n === 0;
  renderHomeQuickBanners();
}

// ── Explore Landing & Topic Suggestions ─────────────────────────────────────

function renderHomeQuickBanners() {
  const showHome = !state.activeLesson;
  els.sharedInboxList.replaceChildren();
  if (showHome && state.sharedInbox.length > 0) {
    els.sharedInboxList.hidden = false;
    for (const item of state.sharedInbox) {
      const row = document.createElement("div");
      row.className = "shared-inbox-row";

      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "shared-inbox-open";

      const copy = document.createElement("span");
      copy.className = "shared-inbox-copy";

      const tags = document.createElement("span");
      tags.className = "shared-inbox-tags";
      const fromPill = document.createElement("span");
      fromPill.className = "pill pill-accent";
      fromPill.textContent = `Shared by ${item.owner_name || "Family"}`;
      tags.append(fromPill);
      if (item.target_artifact_slug) {
        const visTag = document.createElement("span");
        visTag.className = "badge";
        visTag.textContent = item.target_artifact_title ? `Visual: ${item.target_artifact_title}` : "Interactive visual";
        tags.append(visTag);
      } else if (item.include_trail && item.trail_count > 1) {
        const trailTag = document.createElement("span");
        trailTag.className = "badge";
        trailTag.textContent = `${item.trail_count}-topic trail`;
        tags.append(trailTag);
      }

      const title = document.createElement("strong");
      title.className = "shared-inbox-title";
      title.textContent = item.lesson_title;
      copy.append(tags, title);

      if (item.note) {
        const noteEl = document.createElement("span");
        noteEl.className = "shared-inbox-note";
        noteEl.textContent = `“${item.note}”`;
        copy.append(noteEl);
      }

      openBtn.append(copy, makeUiIcon("arrow-right", "resume-banner-arrow"));
      openBtn.addEventListener("click", () => openSharedTopic(item.id));

      const dismissBtn = document.createElement("button");
      dismissBtn.type = "button";
      dismissBtn.className = "btn-icon btn-icon-ghost shared-inbox-dismiss";
      dismissBtn.setAttribute("aria-label", `Dismiss shared topic ${item.lesson_title}`);
      dismissBtn.title = "Dismiss";
      dismissBtn.append(makeUiIcon("close"));
      dismissBtn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        state.sharedInbox = state.sharedInbox.filter((s) => s.id !== item.id);
        renderHomeQuickBanners();
        try {
          await apiJson(`/api/shares/${encodeURIComponent(item.id)}/dismiss`, { method: "POST" });
        } catch {
          // best-effort dismiss
        }
      });

      row.append(openBtn, dismissBtn);
      els.sharedInboxList.append(row);
    }
  } else {
    els.sharedInboxList.hidden = true;
  }

  if (state.continueLesson && showHome) {
    els.continueBanner.hidden = false;
    els.continueTitle.textContent = state.continueLesson.title;
  } else {
    els.continueBanner.hidden = true;
  }

  if (state.dueCount > 0 && showHome) {
    els.dueBanner.hidden = false;
    els.dueBannerText.textContent = `${state.dueCount} flashcard${state.dueCount === 1 ? "" : "s"} due for review`;
  } else {
    els.dueBanner.hidden = true;
  }
}

async function loadSharedInbox() {
  try {
    const data = await apiJson("/api/shares/inbox");
    state.sharedInbox = data.shares || [];
    renderHomeQuickBanners();
  } catch {
    // non-fatal
  }
}

async function openSharedTopic(shareId) {
  await switchTab("explore", { skipHash: true });
  setLessonLoading("Opening shared topic...", "Copying topic and visuals into your Atlas.");
  try {
    const data = await apiJson(`/api/shares/${encodeURIComponent(shareId)}/open`, {
      method: "POST",
    });
    state.activeLesson = data.lesson;
    if (data.lesson.status === "reading") {
      state.continueLesson = data.lesson;
    }
    state.sharedInbox = state.sharedInbox.filter((s) => s.id !== shareId);
    renderActiveLesson();
    updateHash({ push: false });

    if (data.target_artifact_slug) {
      const matched = (data.lesson.artifacts || []).find((a) => a.slug === data.target_artifact_slug);
      if (matched) {
        openArtifactDialog(data.lesson, matched);
      }
    } else if (data.target_section_id) {
      const secEl = els.lessonSections.querySelector(`[data-section-id="${CSS.escape(data.target_section_id)}"]`);
      if (secEl) scrollIntoViewSafe(secEl, { block: "start" });
    }
    if (!data.is_owner && !data.reused) {
      const from = data.shared_by_name ? ` from ${data.shared_by_name}` : "";
      showToast(`Added shared topic${from} to your Atlas.`, { durationMs: 3000 });
    }
  } catch (err) {
    showExploreHome({ pushHistory: false });
    updateHash({ push: false });
    showToast(err.message);
  }
}

function showExploreHome({ skipHash = false, pushHistory = true } = {}) {
  const hadLesson = Boolean(state.activeLesson);
  state.activeLesson = null;
  els.lessonLoading.hidden = true;
  els.lessonReader.hidden = true;
  els.exploreHome.hidden = false;
  syncTopbarShareVisibility();
  renderHomeQuickBanners();
  els.advisorContextSubtitle.textContent = "Ask follow-ups or explore a topic";
  if (!skipHash) updateHash({ push: pushHistory && hadLesson });
  scheduleScrollJumpSync();
}

async function loadDomains() {
  try {
    const data = await apiJson("/api/domains?count=8");
    state.domainsFeatured = data.featured || [];
    state.domainsAll = data.all || [];
    if (data.preferences) {
      state.preferences = data.preferences;
    }
    renderDomainsGrid();
  } catch (err) {
    showToast(err.message);
  }
}

function renderDomainsGrid() {
  els.domainsGrid.replaceChildren();
  for (const dom of state.domainsFeatured) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "domain-tile";
    const head = document.createElement("div");
    head.className = "domain-tile-head";
    const name = document.createElement("span");
    name.className = "domain-tile-name";
    name.textContent = dom.name;
    head.append(name);
    if (dom.pinned) {
      const pin = document.createElement("span");
      pin.className = "badge";
      pin.textContent = "Pinned";
      head.append(pin);
    }
    const blurb = document.createElement("span");
    blurb.className = "domain-tile-blurb";
    blurb.textContent = dom.blurb || "Browse suggested topics";
    btn.append(head, blurb);
    btn.addEventListener("click", () => dealForDomain(dom));
    els.domainsGrid.append(btn);
  }
}

async function dealForDomain(domain) {
  state.activeDeal = { domain, topics: [], loading: true };
  els.topicDealPanel.hidden = false;
  els.dealDomainTitle.textContent = domain.name;
  els.dealCards.replaceChildren();
  const loadingMsg = document.createElement("p");
  loadingMsg.className = "muted";
  loadingMsg.textContent = "Finding topics...";
  els.dealCards.append(loadingMsg);
  scrollIntoViewSafe(els.topicDealPanel, { block: "nearest" });

  try {
    const data = await apiJson(`/api/domains/${encodeURIComponent(domain.key)}/deal`, {
      method: "POST",
      body: { count: 4 },
    });
    state.activeDeal = { domain: data.domain || domain, topics: data.topics || [], loading: false };
    renderTopicDeal();
  } catch (err) {
    els.dealCards.replaceChildren();
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message;
    els.dealCards.append(errP);
  }
}

function renderTopicDeal() {
  els.dealCards.replaceChildren();
  const deal = state.activeDeal;
  if (!deal || !deal.topics.length) return;
  for (const item of deal.topics) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "deal-card";

    const top = document.createElement("div");
    top.className = "deal-card-top";
    const angle = document.createElement("span");
    angle.className = "badge";
    angle.textContent = item.angle || "Concept";
    const title = document.createElement("div");
    title.className = "deal-card-title";
    title.textContent = item.title;
    const hook = document.createElement("p");
    hook.className = "deal-card-hook";
    hook.textContent = item.hook;
    top.append(angle, title, hook);

    const foot = document.createElement("div");
    foot.className = "deal-card-foot";
    const cta = document.createElement("span");
    cta.textContent = "Read lesson";
    foot.append(cta, makeUiIcon("arrow-right"));

    card.append(top, foot);
    card.addEventListener("click", () => {
      startLesson({
        topic: item.title,
        domain_key: item.domain_key || deal.domain.key,
        domain_name: item.domain_name || deal.domain.name,
      });
    });
    els.dealCards.append(card);
  }
}

// ── Lessons: Generate, Open, Deepen, Related Topics & Media ─────────────────

function setLessonLoading(titleText, subText = "Assembling sections and reference visuals.") {
  els.exploreHome.hidden = true;
  els.lessonReader.hidden = true;
  els.lessonLoading.hidden = false;
  els.lessonLoadingTitle.textContent = titleText;
  els.lessonLoadingSub.textContent = subText;
  els.workspaceMain.scrollTo({ top: 0, behavior: "smooth" });
}

async function startLesson({
  topic,
  domain_key = "general",
  domain_name = "",
  parent_lesson_id = null,
  parent_section_id = "",
  deep = false,
}) {
  const cleanTopic = (topic || "").trim();
  if (!cleanTopic) return;

  // If this topic already exists as a child of the active lesson, open it directly without regenerating
  const existingChild = (state.activeLesson?.children || []).find(
    (c) => String(c.title || "").trim().toLowerCase() === cleanTopic.toLowerCase(),
  );
  if (existingChild) {
    await openLesson(existingChild.id);
    return;
  }

  await switchTab("explore", { skipHash: true });
  setLessonLoading(
    `Opening “${cleanTopic}”...`,
    "Preparing your lesson...",
  );
  try {
    const data = await apiJson("/api/lessons", {
      method: "POST",
      body: {
        topic: cleanTopic,
        domain_key,
        domain_name,
        parent_lesson_id,
        parent_section_id,
        deep,
      },
    });
    state.activeLesson = data.lesson;
    if (data.lesson.status === "reading") {
      state.continueLesson = data.lesson;
    }
    els.topicDealPanel.hidden = true;
    renderActiveLesson();
    updateHash({ push: true });
  } catch (err) {
    showExploreHome({ pushHistory: false });
    showToast(err.message);
  }
}

async function startSurpriseLesson() {
  await switchTab("explore", { skipHash: true });
  setLessonLoading(
    "Choosing a topic...",
    "Picking a new topic and preparing your lesson.",
  );
  try {
    const data = await apiJson("/api/surprise", {
      method: "POST",
      body: {},
    });
    state.activeLesson = data.lesson;
    state.continueLesson = data.lesson;
    els.topicDealPanel.hidden = true;
    renderActiveLesson();
    updateHash({ push: true });
  } catch (err) {
    showExploreHome({ pushHistory: false });
    showToast(err.message);
  }
}

async function openLesson(lessonId, { skipHash = false, pushHistory = true, autoAction = "" } = {}) {
  const changed = state.activeLesson?.id !== lessonId;
  await switchTab("explore", { skipHash: true });
  setLessonLoading("Loading lesson...", "");
  try {
    const data = await apiJson(`/api/lessons/${encodeURIComponent(lessonId)}`);
    state.activeLesson = data.lesson;
    if (data.lesson.status === "reading") {
      state.continueLesson = data.lesson;
    }
    renderActiveLesson();
    if (!skipHash) updateHash({ push: pushHistory && changed });
    if (autoAction === "view-quiz" && data.lesson.quiz) {
      renderQuizPanel(data.lesson.quiz, { expandCompleted: true, expandActive: true });
      scrollIntoViewSafe(els.lessonQuizPanel, { block: "start" });
    } else if (autoAction === "new-quiz") {
      startLessonQuiz({ forceNew: true });
    } else if (autoAction === "gen-cards") {
      generateLessonCardsPanel();
    } else if (autoAction === "deepen") {
      els.deepenLessonBtn.click();
    } else if (autoAction === "build-artifact") {
      els.buildArtifactBtn.click();
    }
  } catch (err) {
    showExploreHome({ pushHistory: false });
    showToast(err.message);
  }
}

function renderActiveLesson() {
  const lsn = state.activeLesson;
  if (!lsn) {
    showExploreHome();
    return;
  }
  els.exploreHome.hidden = true;
  els.lessonLoading.hidden = true;
  els.lessonReader.hidden = false;

  // Breadcrumbs for related topic chains
  els.lessonBreadcrumbs.replaceChildren();
  const crumbs = lsn.breadcrumbs || [];
  if (crumbs.length > 0) {
    els.lessonBreadcrumbs.hidden = false;
    for (const c of crumbs) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "crumb-btn";
      btn.textContent = c.title;
      btn.addEventListener("click", () => openLesson(c.id));
      const sep = makeUiIcon("chevron-right", "muted");
      els.lessonBreadcrumbs.append(btn, sep);
    }
    const cur = document.createElement("span");
    cur.className = "crumb-current";
    cur.textContent = lsn.title;
    els.lessonBreadcrumbs.append(cur);
    requestAnimationFrame(() => {
      els.lessonBreadcrumbs.scrollLeft = els.lessonBreadcrumbs.scrollWidth;
    });
  } else {
    els.lessonBreadcrumbs.hidden = true;
  }

  // Header
  els.lessonDomainBadge.textContent = lsn.domain_name || "General";
  els.lessonDepthBadge.hidden = lsn.depth_mode !== "deep";
  els.lessonStatusBadge.hidden = lsn.status !== "completed";
  if (lsn.shared_by_name) {
    els.lessonSharedBadge.textContent = `Shared by ${lsn.shared_by_name}`;
    els.lessonSharedBadge.hidden = false;
  } else {
    els.lessonSharedBadge.hidden = true;
  }
  els.lessonTitle.textContent = lsn.title;
  els.lessonSubtitle.textContent = lsn.subtitle || "";
  els.lessonSubtitle.hidden = !lsn.subtitle;
  if (lsn.shared_note) {
    const who = lsn.shared_by_name ? `${lsn.shared_by_name}: ` : "";
    els.lessonSharedNote.textContent = `${who}“${lsn.shared_note}”`;
    els.lessonSharedNote.hidden = false;
  } else {
    els.lessonSharedNote.hidden = true;
  }
  renderMarkdown(els.lessonHook, lsn.hook || "");

  syncTopbarShareVisibility();
  renderFinishButton(lsn.status === "completed");
  els.advisorContextSubtitle.textContent = `Context: ${lsn.title}`;

  // Media Strip (Wikimedia + generated illustrations)
  renderLessonMediaStrip(lsn);

  // Structured Sections
  renderLessonSections(lsn);

  // Interactive HTML Artifacts
  renderLessonArtifacts(lsn);

  // Connections & Key Takeaways
  const hasConn = Boolean((lsn.connections || "").trim());
  const takeaways = lsn.key_takeaways || [];
  els.lessonSynthesis.hidden = !hasConn && takeaways.length === 0;
  els.lessonConnectionsWrap.hidden = !hasConn;
  if (hasConn) renderMarkdown(els.lessonConnectionsBody, lsn.connections);
  els.lessonTakeawaysWrap.hidden = takeaways.length === 0;
  els.lessonTakeawaysList.replaceChildren();
  for (const t of takeaways) {
    const li = document.createElement("li");
    renderInlineMarkdown(li, t);
    els.lessonTakeawaysList.append(li);
  }

  // Related Topics (Option B table at bottom of lesson)
  const threads = lsn.threads || [];
  els.lessonThreadsSection.hidden = threads.length === 0;
  els.lessonThreadsList.replaceChildren();
  if (threads.length) {
    els.lessonThreadsList.append(
      buildRelatedTableElement(threads, {
        heading: "More to explore",
        onSelect: (th) =>
          startLesson({
            topic: th.title,
            domain_key: th.domain_key || lsn.domain_key,
            parent_lesson_id: lsn.id,
          }),
      }),
    );
  }

  // Quiz, Generated Cards & Recs panels
  if (lsn.quiz) {
    renderQuizPanel(lsn.quiz, { expandCompleted: false, expandActive: false });
  } else {
    els.lessonQuizPanel.hidden = true;
    els.lessonQuizPanel.replaceChildren();
  }

  els.lessonCardsPanel.hidden = true;
  els.lessonCardsPanel.replaceChildren();

  if (lsn.recommendations) {
    renderRecommendationsInto(els.lessonRecsPanel, lsn.recommendations, {
      lessonId: lsn.id,
      lessonTitle: lsn.title,
      collapsible: true,
      open: false,
      onRefresh: () => toggleOrLoadLessonRecs({ forceRefresh: true }),
    });
  } else {
    els.lessonRecsPanel.hidden = true;
    els.lessonRecsPanel.replaceChildren();
  }
  syncLessonActionTilesExpanded();

  els.workspaceMain.scrollTo({ top: 0, behavior: "instant" });
  scheduleScrollJumpSync();
}

function renderLessonMediaStrip(lsn) {
  const media = lsn.media || [];
  els.lessonMediaStrip.replaceChildren();
  els.lessonMediaStrip.hidden = media.length === 0;
  for (const m of media) {
    const fig = document.createElement("figure");
    fig.className = "media-figure";
    const imgBtn = document.createElement("button");
    imgBtn.type = "button";
    imgBtn.className = "media-img-btn";
    imgBtn.setAttribute("aria-label", `Inspect image: ${m.title || lsn.title}`);
    const img = document.createElement("img");
    img.src = m.url;
    img.alt = m.caption || m.title || lsn.title;
    img.loading = "lazy";
    imgBtn.append(img);
    imgBtn.addEventListener("click", () => openLightbox(m, lsn));

    const cap = document.createElement("figcaption");
    cap.className = "media-caption";
    const cTitle = document.createElement("div");
    cTitle.className = "media-caption-title";
    cTitle.textContent = m.caption || m.title;
    const cAttr = document.createElement("div");
    cAttr.className = "media-caption-attr";
    cAttr.textContent = m.attribution || (m.source === "wikimedia" ? "Wikimedia Commons" : "Generated illustration");
    cap.append(cTitle, cAttr);
    if (m.source_url) {
      const href = safeExternalUrl(m.source_url);
      if (href) {
        const a = document.createElement("a");
        a.href = href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.className = "tiny inline-link-icon";
        const aLbl = document.createElement("span");
        aLbl.textContent = "Source";
        a.append(aLbl, makeUiIcon("arrow-up-right"));
        cap.append(a);
      }
    }
    fig.append(imgBtn, cap);
    els.lessonMediaStrip.append(fig);
  }
}

function openLightbox(media, lesson = null) {
  state.activeLightboxMedia = media || null;
  state.activeLightboxLesson = lesson || state.activeLesson || null;
  els.lightboxTitle.textContent = media.title || "Reference visual";
  els.lightboxImg.src = media.url;
  els.lightboxImg.alt = media.caption || media.title || "";
  els.lightboxCaption.textContent = media.caption || "";
  els.lightboxAttribution.textContent = media.attribution || "";
  els.lightboxFoot.hidden = !(state.activeLightboxLesson && media?.id);
  openDialog(els.lightboxDialog);
}

const ILLUSTRATION_STYLE_NOUNS = {
  diagram: "visual diagram",
  drawing: "drawing",
  painting: "painting",
  photorealistic: "photorealistic scene",
};

function defaultIllustrationPlaceholder(lesson, sectionId, style) {
  const styleNoun = ILLUSTRATION_STYLE_NOUNS[style] || "visual diagram";
  const sec = sectionId ? (lesson?.sections || []).find((s) => s.id === sectionId) : null;
  const focusTitle = sec?.heading || lesson?.title || "this topic";
  return `Create a clear, memorable ${styleNoun} illustrating “${focusTitle}”`;
}

function setIllustrationStyle(style) {
  if (!state.illustrationContext) return;
  const clean = Object.hasOwn(ILLUSTRATION_STYLE_NOUNS, style) ? style : "diagram";
  state.illustrationContext.style = clean;
  els.illustrationStyleChips.querySelectorAll("[data-style]").forEach((btn) => {
    const active = btn.dataset.style === clean;
    btn.setAttribute("aria-pressed", String(active));
  });
  syncIllustrationModalUi();
}

function syncIllustrationModalUi() {
  const ctx = state.illustrationContext;
  if (!ctx?.lesson) return;
  const lsn = ctx.lesson;
  const mediaList = lsn.media || [];
  els.illustrationPromptInput.placeholder = defaultIllustrationPlaceholder(
    lsn,
    els.illustrationSectionSelect.value || "",
    ctx.style || "diagram",
  );
  const replacing = !els.illustrationReplaceWrap.hidden && els.illustrationReplaceCheck.checked;
  els.illustrationReplaceSelect.hidden = !(replacing && mediaList.length > 1);
  els.illustrationDialogTitle.textContent = replacing ? "Replace Illustration" : "Create Illustration";
  if (!els.illustrationSubmitBtn.disabled) {
    setTileLabel(els.illustrationSubmitBtn, replacing ? "Replace" : "Generate");
  }
}

function openIllustrationDialog({ lesson, replaceMedia = null } = {}) {
  const lsn = lesson || state.activeLesson;
  if (!lsn) return;
  state.illustrationContext = {
    lesson: lsn,
    style: "diagram",
  };

  // Focus dropdown: Whole lesson or specific section
  els.illustrationSectionSelect.replaceChildren();
  const wholeOpt = document.createElement("option");
  wholeOpt.value = "";
  wholeOpt.textContent = `Whole lesson — ${lsn.title}`;
  els.illustrationSectionSelect.append(wholeOpt);
  for (const sec of lsn.sections || []) {
    const opt = document.createElement("option");
    opt.value = sec.id;
    opt.textContent = sec.heading;
    els.illustrationSectionSelect.append(opt);
  }
  els.illustrationSectionSelect.value =
    replaceMedia?.section_id && (lsn.sections || []).some((s) => s.id === replaceMedia.section_id)
      ? replaceMedia.section_id
      : "";

  els.illustrationPromptInput.value = "";

  // Replace existing option (only when the lesson already has illustrations)
  const mediaList = lsn.media || [];
  els.illustrationReplaceSelect.replaceChildren();
  if (mediaList.length > 0) {
    els.illustrationReplaceWrap.hidden = false;
    for (const m of mediaList) {
      const opt = document.createElement("option");
      opt.value = m.id;
      const rawLbl = (m.caption || m.title || "Illustration").trim();
      opt.textContent = rawLbl.length > 64 ? `${rawLbl.slice(0, 61)}...` : rawLbl;
      els.illustrationReplaceSelect.append(opt);
    }
    const defaultTarget =
      replaceMedia ||
      [...mediaList].reverse().find((m) => m.source === "gemini_image") ||
      mediaList[mediaList.length - 1];
    els.illustrationReplaceSelect.value = defaultTarget.id;
    els.illustrationReplaceCheck.checked = Boolean(replaceMedia);
    if (replaceMedia) {
      const targetText = (replaceMedia.caption || replaceMedia.title || "this illustration").trim();
      const shortLbl = targetText.length > 42 ? `${targetText.slice(0, 39)}...` : targetText;
      els.illustrationReplaceLabel.textContent = `Replace “${shortLbl}”`;
    } else {
      els.illustrationReplaceLabel.textContent =
        mediaList.length === 1 ? "Replace existing illustration" : "Replace an existing illustration";
    }
  } else {
    els.illustrationReplaceWrap.hidden = true;
    els.illustrationReplaceCheck.checked = false;
  }

  els.illustrationSubmitBtn.disabled = false;
  setIllustrationStyle("diagram");
  openDialog(els.illustrationDialog, { initialFocus: els.illustrationPromptInput });
}

function renderLessonSections(lsn) {
  els.lessonSections.replaceChildren();
  const firstMediaId = (lsn.media && lsn.media[0]?.id) || "";

  for (const sec of lsn.sections || []) {
    const card = document.createElement("section");
    card.className = `lesson-section-card${sec.is_deep_addition ? " is-deep" : ""}`;
    card.dataset.sectionId = sec.id;

    const headRow = document.createElement("div");
    headRow.className = "section-heading-row";
    const h2 = document.createElement("h2");
    h2.textContent = sec.heading;
    headRow.append(h2);
    if (sec.is_deep_addition) {
      const tag = document.createElement("span");
      tag.className = "pill pill-accent";
      tag.textContent = "In Depth";
      headRow.append(tag);
    }
    card.append(headRow);

    const prose = document.createElement("div");
    prose.className = "prose";
    renderMarkdown(prose, sec.body_md);
    card.append(prose);

    if (sec.svg_markup) {
      const svgBox = document.createElement("div");
      svgBox.className = "svg-diagram-box";
      const svgHost = document.createElement("div");
      if (renderSafeSvg(svgHost, sec.svg_markup)) {
        svgBox.append(svgHost);
        if (sec.svg_caption) {
          const cap = document.createElement("div");
          cap.className = "muted tiny";
          cap.textContent = sec.svg_caption;
          svgBox.append(cap);
        }
        card.append(svgBox);
      }
    }

    // Inline "Expand on this" continuation (no nested card)
    const expStack = document.createElement("div");
    expStack.className = "expansions-stack";
    const expansions = sec.expansions || [];
    expStack.hidden = expansions.length === 0;
    for (const exp of expansions) {
      expStack.append(buildExpansionNode(exp));
    }
    card.append(expStack);

    // Unified Related Topics Table (merges section + expansion related topics)
    const relatedHost = document.createElement("div");
    relatedHost.className = "section-related-host";
    renderSectionRelatedTable(relatedHost, lsn, sec);
    card.append(relatedHost);

    // Single-level "Expand on this" button (hidden once expanded)
    if (expansions.length === 0) {
      const actions = document.createElement("div");
      actions.className = "section-actions-bar no-print";

      const expandBtn = document.createElement("button");
      expandBtn.type = "button";
      expandBtn.className = "btn btn-secondary btn-sm";
      expandBtn.textContent = "Expand on this";
      expandBtn.addEventListener("click", async () => {
        expandBtn.disabled = true;
        expandBtn.textContent = "Expanding...";
        try {
          const res = await apiJson(
            `/api/lessons/${encodeURIComponent(lsn.id)}/sections/${encodeURIComponent(sec.id)}/expand`,
            {
              method: "POST",
              body: {},
            },
          );
          sec.expansions = sec.expansions || [];
          if (!sec.expansions.some((e) => e.id === res.expansion.id)) {
            sec.expansions.push(res.expansion);
            expStack.append(buildExpansionNode(res.expansion));
          }
          expStack.hidden = false;
          renderSectionRelatedTable(relatedHost, lsn, sec);
          actions.remove();
        } catch (err) {
          showToast(err.message);
          expandBtn.disabled = false;
          expandBtn.textContent = "Expand on this";
        }
      });

      actions.append(expandBtn);
      card.append(actions);
    }

    els.lessonSections.append(card);
  }
}

function collectSectionThreads(sec) {
  const merged = [];
  const seen = new Set();
  const sources = [...(sec.threads || [])];
  for (const exp of sec.expansions || []) {
    if (exp && Array.isArray(exp.threads)) {
      sources.push(...exp.threads);
    }
  }
  for (const th of sources) {
    const title = String(th?.title || "").trim();
    if (!title) continue;
    const key = title.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    merged.push(th);
  }
  return merged;
}

function buildRelatedTableElement(threads, { heading = "Related", onSelect }) {
  const table = document.createElement("div");
  table.className = "related-table";

  const head = document.createElement("div");
  head.className = "related-table-head";
  const label = document.createElement("span");
  label.className = "related-table-label";
  label.textContent = heading;
  const count = document.createElement("span");
  count.className = "related-table-count";
  count.textContent = `${threads.length} ${threads.length === 1 ? "topic" : "topics"}`;
  head.append(label, count);

  const rows = document.createElement("div");
  rows.className = "related-table-rows";
  for (const th of threads) {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "related-row";

    const copy = document.createElement("span");
    copy.className = "related-row-copy";
    const titleEl = document.createElement("span");
    titleEl.className = "related-row-title";
    titleEl.textContent = th.title;
    copy.append(titleEl);
    if (th.teaser) {
      const teaserEl = document.createElement("span");
      teaserEl.className = "related-row-teaser";
      teaserEl.textContent = th.teaser;
      copy.append(teaserEl);
    }

    row.append(copy, makeUiIcon("arrow-right", "related-row-arrow"));
    row.addEventListener("click", () => onSelect(th));
    rows.append(row);
  }

  table.append(head, rows);
  return table;
}

function renderSectionRelatedTable(hostEl, lsn, sec) {
  const threads = collectSectionThreads(sec);
  hostEl.replaceChildren();
  if (!threads.length) {
    hostEl.hidden = true;
    return;
  }
  hostEl.hidden = false;
  hostEl.append(
    buildRelatedTableElement(threads, {
      heading: "Related",
      onSelect: (th) =>
        startLesson({
          topic: th.title,
          domain_key: th.domain_key || lsn.domain_key,
          parent_lesson_id: lsn.id,
          parent_section_id: sec.id,
        }),
    }),
  );
}

function buildExpansionNode(exp) {
  const wrap = document.createElement("div");
  wrap.className = "section-expansion";
  if (exp.title) {
    const h3 = document.createElement("h3");
    h3.textContent = exp.title;
    wrap.append(h3);
  }
  const body = document.createElement("div");
  body.className = "prose";
  renderMarkdown(body, exp.body_md);
  wrap.append(body);
  return wrap;
}

function buildCardPreviewSurface(draft) {
  const surface = document.createElement("div");
  surface.className = "card-preview-surface";

  const frontEl = document.createElement("div");
  frontEl.className = "card-preview-front";
  renderInlineMarkdown(frontEl, draft.front || "");
  surface.append(frontEl);

  const backEl = document.createElement("div");
  backEl.className = "card-preview-back";
  renderMarkdown(backEl, draft.back || "");
  surface.append(backEl);

  if (draft.hint) {
    const hintEl = document.createElement("div");
    hintEl.className = "card-preview-hint";
    const prefix = document.createElement("strong");
    prefix.textContent = "Hint: ";
    const hText = document.createElement("span");
    renderInlineMarkdown(hText, draft.hint);
    hintEl.append(prefix, hText);
    surface.append(hintEl);
  }
  return surface;
}

async function openInlineCardDraft(mountEl, ctx) {
  // Toggle closed if already open on this mount
  if (mountEl.childElementCount > 0) {
    mountEl.replaceChildren();
    return;
  }

  mountEl.replaceChildren();
  const box = document.createElement("div");
  box.className = "inline-card-draft";
  const loading = document.createElement("div");
  loading.className = "muted tiny";
  loading.textContent = "Preparing card preview...";
  box.append(loading);
  mountEl.append(box);

  let draft = { front: "", back: "", hint: "" };
  try {
    if (ctx.prefillFront && ctx.prefillBack) {
      draft = { front: ctx.prefillFront, back: ctx.prefillBack, hint: ctx.prefillHint || "" };
    } else {
      const res = await apiJson("/api/cards/draft", {
        method: "POST",
        body: {
          lesson_id: ctx.lessonId || "",
          section_id: ctx.sectionId || "",
          source_heading: ctx.sourceHeading || "",
          source_text: ctx.sourceText || "",
        },
      });
      draft = res.draft || draft;
    }
  } catch (err) {
    box.replaceChildren();
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message;
    box.append(errP);
    return;
  }

  box.replaceChildren();
  const title = document.createElement("div");
  title.className = "card-preview-label";
  title.textContent = "Flashcard preview";

  const preview = buildCardPreviewSurface(draft);

  const btnRow = document.createElement("div");
  btnRow.className = "inline-card-draft-actions";
  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn btn-ghost btn-sm";
  cancelBtn.textContent = "Cancel";
  cancelBtn.addEventListener("click", () => mountEl.replaceChildren());

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "btn btn-primary btn-sm";
  saveBtn.textContent = "Save Card";
  saveBtn.addEventListener("click", async () => {
    const f = (draft.front || "").trim();
    const b = (draft.back || "").trim();
    if (!f || !b) return;
    saveBtn.disabled = true;
    saveBtn.textContent = "Saving...";
    try {
      await apiJson("/api/cards", {
        method: "POST",
        body: {
          front: f,
          back: b,
          hint: (draft.hint || "").trim(),
          lesson_id: ctx.lessonId || null,
          section_id: ctx.sectionId || "",
          domain_key: ctx.domainKey || "general",
          domain_name: ctx.domainName || "General",
          lesson_title: ctx.lessonTitle || "",
          media_id: ctx.mediaId || "",
          svg_markup: ctx.svgMarkup || "",
        },
      });
      state.dueCount += 1;
      state.totalCards += 1;
      updateDueBadges();
      mountEl.replaceChildren();
      if (typeof ctx.onSaved === "function") ctx.onSaved();
      showToast("Saved to your Review deck.", { durationMs: 2600 });
    } catch (err) {
      saveBtn.disabled = false;
      saveBtn.textContent = "Save Card";
      showToast(err.message);
    }
  });

  btnRow.append(cancelBtn, saveBtn);
  box.append(title, preview, btnRow);
}

// ── Interactive HTML Artifacts (Shared artifacts.<domain>/learn) ────────────

function artifactUrlFor(lsn, relPath) {
  const origin = (lsn.artifact_origin || state.artifactOrigin || "").replace(/\/$/, "");
  const token = lsn.artifact_token || "";
  if (!origin || !token || !relPath) return "";
  return `${origin}/learn/p/${encodeURIComponent(token)}/${relPath}`;
}

function renderLessonArtifacts(lsn) {
  const arts = lsn.artifacts || [];
  els.lessonArtifactsList.replaceChildren();
  els.lessonArtifactsBox.hidden = arts.length === 0;
  for (const art of arts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "artifact-launch-btn";
    btn.textContent = `Interactive: ${art.title}`;
    btn.addEventListener("click", () => openArtifactDialog(lsn, art));
    els.lessonArtifactsList.append(btn);
  }
}

function openArtifactDialog(lsn, art) {
  state.activeArtifact = art;
  state.activeArtifactLesson = lsn;
  const url = artifactUrlFor(lsn, art.path);
  if (!url) {
    showToast("Artifact preview origin is unavailable.");
    return;
  }
  els.artifactDialogTitle.textContent = art.title || "Interactive visual";
  els.artifactDialogTitle.title = art.summary || art.title || "";
  els.artifactOpenTab.href = url;
  els.artifactFrame.src = url;
  els.artifactAskInput.value = "";
  state.artifactContext = art.title ? `Viewing interactive visual: ${art.title}` : "";
  openDialog(els.artifactDialog);
}

async function copyShareUrlText(url) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(url);
      return true;
    } catch {
      // fall through
    }
  }
  try {
    els.shareLinkInput.focus();
    els.shareLinkInput.select();
    return document.execCommand("copy");
  } catch {
    return false;
  }
}

function updateShareSubmitLabel() {
  const count = state.shareSelectedEmails.size;
  if (count === 0) {
    setTileLabel(els.shareSubmitBtn, "Copy Link");
  } else if (count === 1) {
    const onlyEmail = Array.from(state.shareSelectedEmails)[0];
    const match = (state.shareRecipients || []).find((r) => r.email === onlyEmail);
    setTileLabel(els.shareSubmitBtn, match ? `Send to ${match.name}` : "Send");
  } else {
    setTileLabel(els.shareSubmitBtn, `Send (${count})`);
  }
}

function renderShareRecipientChips() {
  const list = state.shareRecipients || [];
  els.shareRecipientsList.replaceChildren();
  els.shareRecipientsEmpty.hidden = list.length > 0;
  for (const r of list) {
    const btn = document.createElement("button");
    btn.type = "button";
    const selected = state.shareSelectedEmails.has(r.email);
    btn.className = "tb-chip";
    btn.setAttribute("aria-pressed", String(selected));
    btn.title = r.email;
    const span = document.createElement("span");
    span.textContent = r.name || r.email;
    btn.append(span);
    btn.addEventListener("click", () => {
      if (state.shareSelectedEmails.has(r.email)) {
        state.shareSelectedEmails.delete(r.email);
      } else {
        state.shareSelectedEmails.add(r.email);
      }
      renderShareRecipientChips();
      updateShareSubmitLabel();
    });
    els.shareRecipientsList.append(btn);
  }
}

async function openShareDialog({ lesson, artifact = null } = {}) {
  const lsn = lesson || state.activeLesson;
  if (!lsn) return;
  state.shareContext = { lesson: lsn, artifact };
  state.shareSelectedEmails = new Set();

  els.shareDialogTitle.textContent = artifact ? "Share Visual" : "Share Topic";
  els.shareTargetSummary.textContent = artifact
    ? `${artifact.title} · inside ${lsn.title}`
    : lsn.title;
  els.shareNoteInput.value = "";
  els.shareLinkBox.hidden = true;
  els.shareLinkInput.value = "";

  const crumbs = lsn.breadcrumbs || [];
  if (crumbs.length > 0) {
    els.shareIncludeTrailWrap.hidden = false;
    els.shareIncludeTrail.checked = true;
    els.shareTrailLabel.textContent = `Include earlier trail (${crumbs.length} ${crumbs.length === 1 ? "topic" : "topics"})`;
  } else {
    els.shareIncludeTrailWrap.hidden = true;
    els.shareIncludeTrail.checked = false;
  }

  updateShareSubmitLabel();
  openDialog(els.shareDialog);

  try {
    const data = await apiJson("/api/share/recipients");
    state.shareRecipients = data.recipients || [];
  } catch {
    state.shareRecipients = state.shareRecipients || [];
  }
  renderShareRecipientChips();
  updateShareSubmitLabel();
}

// ── End-of-Lesson Quick Quiz & Batch Flashcard Generator ────────────────────

function syncLessonActionTilesExpanded() {
  const quizDet = els.lessonQuizPanel.querySelector(":scope > .quiz-results-details");
  const recsDet = els.lessonRecsPanel.querySelector(":scope > .recs-details");
  const quizOpen = Boolean(!els.lessonQuizPanel.hidden && quizDet?.open);
  const recsOpen = Boolean(!els.lessonRecsPanel.hidden && recsDet?.open);
  els.startQuizBtn.setAttribute("aria-expanded", String(quizOpen));
  els.lessonRecsBtn.setAttribute("aria-expanded", String(recsOpen));
}

function renderQuizPanel(quiz, { expandCompleted = false, expandActive = true } = {}) {
  els.lessonQuizPanel.hidden = false;
  els.lessonQuizPanel.replaceChildren();
  const lsn = state.activeLesson;
  const isCompleted = quiz.status === "completed";

  const details = document.createElement("details");
  details.className = isCompleted ? "quiz-results-details" : "quiz-results-details is-active";
  details.open = isCompleted ? Boolean(expandCompleted) : Boolean(expandActive);

  const summary = document.createElement("summary");
  summary.className = "quiz-results-summary";
  const left = document.createElement("span");
  left.className = "quiz-summary-left";
  const titleSpan = document.createElement("span");
  titleSpan.textContent = "Quick Quiz";
  const statusBadge = document.createElement("span");
  statusBadge.className = "badge";
  statusBadge.textContent = isCompleted ? `${quiz.score} / ${quiz.total}` : "In progress";
  left.append(titleSpan, statusBadge);

  const toggleLabel = document.createElement("span");
  toggleLabel.className = "quiz-summary-toggle";
  summary.append(left, toggleLabel);
  details.append(summary);

  const body = document.createElement("div");
  body.className = "quiz-results-body";
  if (isCompleted) {
    const retakeRow = document.createElement("div");
    retakeRow.className = "recs-details-bar";
    const retakeNote = document.createElement("span");
    retakeNote.className = "muted tiny";
    retakeNote.textContent = "Saved quiz results";
    const retakeBtn = document.createElement("button");
    retakeBtn.type = "button";
    retakeBtn.className = "btn btn-ai btn-sm";
    setLabelWithRobotIcon(retakeBtn, "New quiz");
    retakeBtn.addEventListener("click", () => startLessonQuiz({ forceNew: true }));
    retakeRow.append(retakeNote, retakeBtn);
    body.append(retakeRow);
  }

  const questionsStack = document.createElement("div");
  questionsStack.className = "quiz-questions-stack";
  body.append(questionsStack);

  details.append(body);
  details.addEventListener("toggle", () => {
    syncLessonActionTilesExpanded();
    scheduleScrollJumpSync();
  });
  els.lessonQuizPanel.append(details);
  const targetContainer = questionsStack;

  const localAnswers = {};
  const gradedMap = quiz.answers || {};

  for (const q of quiz.questions || []) {
    const qCard = document.createElement("div");
    qCard.className = "quiz-question-card";
    const promptEl = document.createElement("strong");
    renderInlineMarkdown(promptEl, q.prompt);
    qCard.append(promptEl);

    const g = gradedMap[q.id] || null;
    const draftMount = document.createElement("div");

    if (q.type === "mc") {
      const optsWrap = document.createElement("div");
      optsWrap.className = "quiz-options-list";
      (q.options || []).forEach((optText, idx) => {
        const optBtn = document.createElement("button");
        optBtn.type = "button";
        optBtn.className = "quiz-opt-btn";
        const optSpan = document.createElement("span");
        renderInlineMarkdown(optSpan, optText);
        optBtn.append(optSpan);
        if (isCompleted && g) {
          optBtn.disabled = true;
          if (idx === g.correct_index) optBtn.classList.add("correct");
          else if (idx === g.chosen_index && !g.correct) optBtn.classList.add("wrong");
        } else {
          optBtn.addEventListener("click", () => {
            localAnswers[q.id] = idx;
            optsWrap.querySelectorAll(".quiz-opt-btn").forEach((b, bIdx) => {
              b.classList.toggle("selected", bIdx === idx);
            });
          });
        }
        optsWrap.append(optBtn);
      });
      qCard.append(optsWrap);
    } else if (isCompleted && g) {
      const submitted = String(g.answer || "").trim();
      if (submitted) {
        const ansBox = document.createElement("div");
        ansBox.className = "quiz-submitted-answer";
        const ansLbl = document.createElement("span");
        ansLbl.className = "muted tiny";
        ansLbl.textContent = "Your answer";
        const ansText = document.createElement("p");
        ansText.textContent = submitted;
        ansBox.append(ansLbl, ansText);
        qCard.append(ansBox);
      }
    } else {
      const hintLine = document.createElement("span");
      hintLine.className = "muted tiny";
      hintLine.textContent = "Optional 1-sentence synthesis (leave blank to skip when scrolling one-handed).";
      qCard.append(hintLine);

      const ta = disableAutofill(document.createElement("textarea"));
      ta.rows = 2;
      ta.placeholder = "In one sentence...";
      ta.setAttribute("aria-label", q.prompt);
      ta.addEventListener("input", () => {
        localAnswers[q.id] = ta.value;
      });
      qCard.append(ta);
    }

    if (isCompleted && g) {
      const fb = document.createElement("div");
      fb.className = "quiz-feedback";

      const fbHead = document.createElement("div");
      fbHead.className = "quiz-feedback-head";

      const verdict = document.createElement("span");
      let verdictTone = "is-muted";
      let verdictText = "";
      let verdictIcon = "";
      if (q.type === "mc") {
        verdictTone = g.correct ? "is-ok" : "is-danger";
        verdictText = g.correct ? "Correct" : "Missed";
        verdictIcon = g.correct ? "check" : "x";
      } else if (g.verdict === "strong") {
        verdictTone = "is-ok";
        verdictText = "Strong grasp";
        verdictIcon = "check";
      } else if (g.verdict === "partial") {
        verdictTone = "is-warn";
        verdictText = "Partially there";
      } else if (g.verdict === "skipped") {
        verdictTone = "is-muted";
        verdictText = "Skipped";
      } else {
        verdictTone = "is-danger";
        verdictText = "Needs review";
        verdictIcon = "x";
      }
      verdict.className = `quiz-verdict ${verdictTone}`;
      if (verdictIcon) verdict.append(makeUiIcon(verdictIcon));
      const vLabel = document.createElement("span");
      vLabel.textContent = verdictText;
      verdict.append(vLabel);

      const remBtn = document.createElement("button");
      remBtn.type = "button";
      remBtn.className = "quiz-remember-btn";
      const remLabel = document.createElement("span");
      remLabel.textContent = "Remember";
      remBtn.append(makeUiIcon("bookmark"), remLabel);
      remBtn.addEventListener("click", () =>
        openInlineCardDraft(draftMount, {
          lessonId: lsn?.id,
          domainKey: lsn?.domain_key,
          domainName: lsn?.domain_name,
          lessonTitle: lsn?.title,
          prefillFront: q.card_front || q.prompt,
          prefillBack: q.card_back || q.explanation,
          onSaved: () => {
            const savedBadge = document.createElement("span");
            savedBadge.className = "pill pill-ok";
            const sLbl = document.createElement("span");
            sLbl.textContent = "Saved";
            savedBadge.append(makeCheckSvg(), sLbl);
            remBtn.replaceWith(savedBadge);
          },
        }),
      );

      fbHead.append(verdict, remBtn);

      const expP = document.createElement("p");
      expP.className = "quiz-feedback-body";
      renderInlineMarkdown(expP, q.type === "mc" ? g.explanation : `${g.feedback} ${g.ideal_takeaway || ""}`.trim());

      fb.append(fbHead, expP);
      qCard.append(fb, draftMount);
    }

    targetContainer.append(qCard);
  }

  if (!isCompleted) {
    const submitBtn = document.createElement("button");
    submitBtn.type = "button";
    submitBtn.className = "btn btn-primary";
    submitBtn.textContent = "Check Answers";
    submitBtn.addEventListener("click", async () => {
      submitBtn.disabled = true;
      submitBtn.textContent = "Grading...";
      try {
        const res = await apiJson(`/api/quizzes/${encodeURIComponent(quiz.id)}/submit`, {
          method: "POST",
          body: { answers: localAnswers },
        });
        if (state.activeLesson) {
          state.activeLesson.quiz = res.quiz;
          state.activeLesson.status = "completed";
          els.lessonStatusBadge.hidden = false;
          renderFinishButton(true);
        }
        renderQuizPanel(res.quiz, { expandCompleted: true });
      } catch (err) {
        submitBtn.disabled = false;
        submitBtn.textContent = "Check Answers";
        showToast(err.message);
      }
    });
    targetContainer.append(submitBtn);
  }
  syncLessonActionTilesExpanded();
  scheduleScrollJumpSync();
}

async function generateLessonCardsPanel() {
  const lsn = state.activeLesson;
  if (!lsn) return;
  els.lessonCardsPanel.hidden = false;
  els.lessonCardsPanel.replaceChildren();
  const loading = document.createElement("p");
  loading.className = "muted";
  loading.textContent = "Generating flashcards from this lesson...";
  els.lessonCardsPanel.append(loading);
  scrollIntoViewSafe(els.lessonCardsPanel, { block: "nearest" });

  let drafts = [];
  try {
    const res = await apiJson(`/api/lessons/${encodeURIComponent(lsn.id)}/cards/generate`, {
      method: "POST",
    });
    drafts = res.cards || [];
  } catch (err) {
    els.lessonCardsPanel.replaceChildren();
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message;
    els.lessonCardsPanel.append(errP);
    return;
  }

  els.lessonCardsPanel.replaceChildren();
  const head = document.createElement("div");
  head.className = "section-bar";
  const h3 = document.createElement("h3");
  h3.textContent = "Suggested Flashcards";
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn btn-ghost btn-sm";
  closeBtn.textContent = "Dismiss";
  closeBtn.addEventListener("click", () => {
    els.lessonCardsPanel.hidden = true;
    els.lessonCardsPanel.replaceChildren();
  });
  head.append(h3, closeBtn);
  els.lessonCardsPanel.append(head);

  const list = document.createElement("div");
  list.className = "generated-cards-list";
  const entries = [];

  drafts.forEach((d, idx) => {
    const item = document.createElement("div");
    item.className = "gen-card-item is-selected";

    const checkLabel = document.createElement("label");
    checkLabel.className = "gen-card-check";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = true;
    const lblText = document.createElement("span");
    lblText.textContent = `Card ${idx + 1}`;
    checkLabel.append(cb, lblText);
    cb.addEventListener("change", () => {
      item.classList.toggle("is-selected", cb.checked);
    });

    const preview = buildCardPreviewSurface({
      front: d.front || "",
      back: d.back || "",
      hint: d.hint || "",
    });
    preview.addEventListener("click", () => {
      cb.checked = !cb.checked;
      item.classList.toggle("is-selected", cb.checked);
    });

    item.append(checkLabel, preview);
    list.append(item);
    entries.push({ cb, front: (d.front || "").trim(), back: (d.back || "").trim(), hint: (d.hint || "").trim() });
  });

  const saveAllBtn = document.createElement("button");
  saveAllBtn.type = "button";
  saveAllBtn.className = "btn btn-primary";
  saveAllBtn.textContent = "Save Selected Cards";
  saveAllBtn.addEventListener("click", async () => {
    const selected = entries
      .filter((e) => e.cb.checked && e.front && e.back)
      .map((e) => ({
        front: e.front,
        back: e.back,
        hint: e.hint,
      }));
    if (!selected.length) {
      showToast("Select at least one card to save.");
      return;
    }
    saveAllBtn.disabled = true;
    saveAllBtn.textContent = "Saving...";
    let saved = 0;
    try {
      const firstMediaId = (lsn.media && lsn.media[0]?.id) || "";
      for (const c of selected) {
        await apiJson("/api/cards", {
          method: "POST",
          body: {
            front: c.front,
            back: c.back,
            hint: c.hint,
            lesson_id: lsn.id,
            domain_key: lsn.domain_key,
            domain_name: lsn.domain_name,
            lesson_title: lsn.title,
            media_id: saved === 0 ? firstMediaId : "",
          },
        });
        saved += 1;
      }
      state.dueCount += saved;
      state.totalCards += saved;
      updateDueBadges();
      els.lessonCardsPanel.hidden = true;
      els.lessonCardsPanel.replaceChildren();
      showToast(`Saved ${saved} card${saved === 1 ? "" : "s"} to your Review deck.`, { durationMs: 2600 });
    } catch (err) {
      saveAllBtn.disabled = false;
      saveAllBtn.textContent = "Save Selected Cards";
      showToast(err.message);
    }
  });

  els.lessonCardsPanel.append(list, saveAllBtn);
}

async function startLessonQuiz({ forceNew = false } = {}) {
  const lsn = state.activeLesson;
  if (!lsn || state.quizLoading) return;

  if (!forceNew && lsn.quiz) {
    let details = els.lessonQuizPanel.querySelector(":scope > .quiz-results-details");
    if (!details || els.lessonQuizPanel.hidden) {
      renderQuizPanel(lsn.quiz, { expandCompleted: false, expandActive: false });
      details = els.lessonQuizPanel.querySelector(":scope > .quiz-results-details");
    }
    if (details) {
      details.open = !details.open;
      if (details.open) {
        scrollIntoViewSafe(els.lessonQuizPanel, { block: "nearest" });
      }
    }
    syncLessonActionTilesExpanded();
    scheduleScrollJumpSync();
    return;
  }

  state.quizLoading = true;
  els.lessonQuizPanel.hidden = false;
  els.lessonQuizPanel.replaceChildren();
  const p = document.createElement("p");
  p.className = "muted recs-status-msg";
  p.textContent = "Generating quiz...";
  els.lessonQuizPanel.append(p);
  scrollIntoViewSafe(els.lessonQuizPanel, { block: "nearest" });
  scheduleScrollJumpSync();

  try {
    const res = await apiJson(`/api/lessons/${encodeURIComponent(lsn.id)}/quiz`, { method: "POST" });
    lsn.quiz = res.quiz;
    renderQuizPanel(res.quiz, { expandActive: true });
  } catch (err) {
    els.lessonQuizPanel.replaceChildren();
    const wrap = document.createElement("div");
    wrap.className = "recs-status-wrap";
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message;
    wrap.append(errP);
    els.lessonQuizPanel.append(wrap);
    scheduleScrollJumpSync();
  } finally {
    state.quizLoading = false;
  }
}

// ── Book & YouTube Recommendations + Reading/Watch Shelf ────────────────────

function renderRecommendationsInto(
  container,
  batch,
  {
    lessonId = null,
    lessonTitle = "",
    showHeader = true,
    collapsible = false,
    open = true,
    onRefresh = null,
  } = {},
) {
  const books = Array.isArray(batch?.books) ? batch.books : [];
  const videos = Array.isArray(batch?.videos) ? batch.videos : [];
  container.hidden = false;
  container.replaceChildren();

  const totalCount = books.length + videos.length;
  const countBits = [];
  if (books.length) countBits.push(`${books.length} ${books.length === 1 ? "book" : "books"}`);
  if (videos.length) countBits.push(`${videos.length} ${videos.length === 1 ? "video" : "videos"}`);
  const hasBothGroups = books.length > 0 && videos.length > 0;
  const titleLabel =
    hasBothGroups || totalCount === 0 ? "Books & Videos" : books.length ? "Books" : "Videos";

  let targetEl = container;
  if (collapsible) {
    const details = document.createElement("details");
    details.className = "recs-details";
    details.open = Boolean(open);

    const summary = document.createElement("summary");
    summary.className = "recs-details-summary";
    const left = document.createElement("span");
    left.className = "recs-summary-left";
    const lbl = document.createElement("span");
    lbl.textContent = titleLabel;
    left.append(lbl);
    if (countBits.length) {
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = countBits.join(" · ");
      left.append(badge);
    }
    const toggleLbl = document.createElement("span");
    toggleLbl.className = "recs-summary-toggle";
    summary.append(left, toggleLbl);
    details.append(summary);

    const body = document.createElement("div");
    body.className = "recs-details-body";
    if (typeof onRefresh === "function") {
      const bar = document.createElement("div");
      bar.className = "recs-details-bar";
      const note = document.createElement("span");
      note.className = "muted tiny";
      note.textContent = "Saved recommendations";
      const refreshBtn = document.createElement("button");
      refreshBtn.type = "button";
      refreshBtn.className = "btn btn-ghost btn-sm";
      refreshBtn.textContent = "Refresh";
      refreshBtn.addEventListener("click", () => onRefresh());
      bar.append(note, refreshBtn);
      body.append(bar);
    }
    details.append(body);
    details.addEventListener("toggle", () => {
      syncLessonActionTilesExpanded();
      scheduleScrollJumpSync();
    });
    container.append(details);
    targetEl = body;
  } else if (showHeader) {
    const head = document.createElement("div");
    head.className = "related-table-head";
    const label = document.createElement("span");
    label.className = "related-table-label";
    label.textContent = titleLabel;
    const count = document.createElement("span");
    count.className = "related-table-count";
    count.textContent = countBits.join(" · ");
    head.append(label, count);
    container.append(head);
  }

  if (totalCount === 0) {
    const empty = document.createElement("p");
    empty.className = "muted recs-status-msg";
    empty.textContent = "No recommendations found for this topic yet.";
    targetEl.append(empty);
    syncLessonActionTilesExpanded();
    scheduleScrollJumpSync();
    return;
  }

  const renderGroup = (label, items, kind) => {
    if (!items.length) return;
    const block = document.createElement("div");
    block.className = "recs-section-block";

    if (hasBothGroups || !showHeader || collapsible) {
      const sub = document.createElement("div");
      sub.className = "recs-group-head";
      const subLbl = document.createElement("span");
      subLbl.className = "related-table-label";
      subLbl.textContent = label;
      const subCnt = document.createElement("span");
      subCnt.className = "related-table-count";
      subCnt.textContent = String(items.length);
      sub.append(subLbl, subCnt);
      block.append(sub);
    }

    const rows = document.createElement("div");
    rows.className = "related-table-rows";
    for (const item of items) {
      const row = document.createElement("div");
      row.className = "rec-row";

      const lead = document.createElement("div");
      lead.className = "rec-row-lead";

      if (item.thumbnail_url) {
        const safeThumb = safeExternalUrl(item.thumbnail_url);
        if (safeThumb) {
          const img = document.createElement("img");
          img.src = safeThumb;
          img.alt = "";
          img.loading = "lazy";
          img.className = kind === "video" ? "rec-thumb video-thumb" : "rec-thumb";
          lead.append(img);
        }
      }

      const copy = document.createElement("div");
      copy.className = "rec-row-copy";
      const href = safeExternalUrl(item.url);
      const titleEl = href ? document.createElement("a") : document.createElement("div");
      titleEl.className = "rec-card-title";
      titleEl.textContent = item.title;
      if (href) {
        titleEl.href = href;
        titleEl.target = "_blank";
        titleEl.rel = "noopener noreferrer";
      }
      copy.append(titleEl);

      const bits = [item.creator, item.year, item.duration].filter(Boolean);
      if (kind === "video" && !bits.some((b) => /youtube/i.test(b))) {
        bits.push("YouTube");
      }
      if (bits.length) {
        const byline = document.createElement("div");
        byline.className = "rec-row-meta";
        byline.textContent = bits.join(" · ");
        copy.append(byline);
      }

      if (item.why) {
        const why = document.createElement("p");
        why.className = "rec-row-why";
        why.textContent = item.why;
        copy.append(why);
      }

      lead.append(copy);

      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "quiz-remember-btn rec-save-btn";
      const saveLbl = document.createElement("span");
      saveLbl.textContent = "Save";
      saveBtn.append(saveLbl);
      saveBtn.addEventListener("click", async () => {
        saveBtn.disabled = true;
        saveLbl.textContent = "Saving...";
        try {
          await apiJson("/api/shelf", {
            method: "POST",
            body: {
              kind,
              title: item.title,
              creator: item.creator || "",
              why: item.why || "",
              url: item.url || "",
              thumbnail_url: item.thumbnail_url || "",
              meta: {
                year: item.year || "",
                duration: item.duration || "",
                angle: item.angle || "",
              },
              domain_key: item.domain_key || "general",
              domain_name: item.domain_name || "General",
              lesson_id: lessonId,
              lesson_title: lessonTitle,
            },
          });
          const savedBadge = document.createElement("span");
          savedBadge.className = "pill pill-ok";
          const sLbl = document.createElement("span");
          sLbl.textContent = "Saved";
          savedBadge.append(makeCheckSvg(), sLbl);
          saveBtn.replaceWith(savedBadge);
          if (state.atlas) {
            loadAtlasData();
          }
          showToast("Saved to your Shelf.", { durationMs: 2400 });
        } catch (err) {
          saveBtn.disabled = false;
          saveLbl.textContent = "Save";
          showToast(err.message);
        }
      });

      row.append(lead, saveBtn);
      rows.append(row);
    }
    block.append(rows);
    targetEl.append(block);
  };

  renderGroup("Books", books, "book");
  renderGroup("Videos", videos, "video");
  syncLessonActionTilesExpanded();
  scheduleScrollJumpSync();
}

async function toggleOrLoadLessonRecs({ forceRefresh = false } = {}) {
  const lsn = state.activeLesson;
  if (!lsn || state.recsLoading) return;

  if (!forceRefresh && lsn.recommendations) {
    let details = els.lessonRecsPanel.querySelector(":scope > .recs-details");
    if (!details || els.lessonRecsPanel.hidden) {
      renderRecommendationsInto(els.lessonRecsPanel, lsn.recommendations, {
        lessonId: lsn.id,
        lessonTitle: lsn.title,
        collapsible: true,
        open: false,
        onRefresh: () => toggleOrLoadLessonRecs({ forceRefresh: true }),
      });
      details = els.lessonRecsPanel.querySelector(":scope > .recs-details");
    }
    if (details) {
      details.open = !details.open;
      if (details.open) {
        scrollIntoViewSafe(els.lessonRecsPanel, { block: "nearest" });
      }
    }
    syncLessonActionTilesExpanded();
    scheduleScrollJumpSync();
    return;
  }

  state.recsLoading = true;
  try {
    await generateRecommendationsFor(els.lessonRecsPanel, {
      scopeType: "lesson",
      scopeKey: lsn.id,
      lessonId: lsn.id,
      lessonTitle: lsn.title,
      collapsible: true,
      open: true,
      onRefresh: () => toggleOrLoadLessonRecs({ forceRefresh: true }),
    });
  } finally {
    state.recsLoading = false;
  }
}

async function generateRecommendationsFor(
  targetContainer,
  {
    scopeType,
    scopeKey = "",
    lessonId = null,
    lessonTitle = "",
    showHeader = true,
    scrollIntoView = true,
    collapsible = false,
    open = true,
    onRefresh = null,
  } = {},
) {
  targetContainer.hidden = false;
  targetContainer.replaceChildren();
  const p = document.createElement("p");
  p.className = "muted recs-status-msg";
  p.textContent = "Finding books & videos...";
  targetContainer.append(p);
  if (scrollIntoView) {
    scrollIntoViewSafe(targetContainer, { block: "nearest" });
  }
  scheduleScrollJumpSync();

  try {
    const res = await apiJson("/api/recommendations", {
      method: "POST",
      body: { scope_type: scopeType, scope_key: scopeKey },
    });
    if (scopeType === "lesson") {
      if (state.activeLesson && state.activeLesson.id === scopeKey) {
        state.activeLesson.recommendations = res.recommendations;
      }
      if (state.atlasDetailLesson && state.atlasDetailLesson.id === scopeKey) {
        state.atlasDetailLesson.recommendations = res.recommendations;
      }
    }
    renderRecommendationsInto(targetContainer, res.recommendations, {
      lessonId,
      lessonTitle,
      showHeader,
      collapsible,
      open,
      onRefresh,
    });
    return res.recommendations;
  } catch (err) {
    targetContainer.replaceChildren();
    const wrap = document.createElement("div");
    wrap.className = "recs-status-wrap";
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message;
    wrap.append(errP);
    targetContainer.append(wrap);
    scheduleScrollJumpSync();
    return null;
  }
}

// ── Review Tab (Offline-Capable FSRS-4.5) ───────────────────────────────────

async function syncPendingOfflineReviews({ quiet = true } = {}) {
  const pending = await listPendingReviews();
  state.pendingSyncCount = pending.length;
  setOfflineBanner(state.offlineMode);
  if (!pending.length) return;
  const awake = await checkServerAwake();
  if (!awake) {
    setOfflineBanner(true);
    return;
  }
  let synced = 0;
  for (const item of pending) {
    try {
      const { user_scope, ...payload } = item;
      await apiJson("/api/review/grade", {
        method: "POST",
        headers: { "X-Toolbox-Queue-Owner": user_scope },
        body: payload,
      });
      await removePendingReview(item.client_review_id, user_scope);
      synced += 1;
    } catch {
      break;
    }
  }
  const remaining = await listPendingReviews();
  state.pendingSyncCount = remaining.length;
  setOfflineBanner(false);
  if (synced > 0 && !quiet) {
    showToast(`Synced ${synced} offline flashcard review${synced === 1 ? "" : "s"}.`, { durationMs: 2500 });
  }
}

async function loadReviewData({ includeUpcoming = false } = {}) {
  await syncPendingOfflineReviews({ quiet: true });
  setReviewSubView(state.reviewView);
  const qParams = new URLSearchParams();
  if (state.reviewDomainFilter) qParams.set("domain_key", state.reviewDomainFilter);
  if (includeUpcoming) qParams.set("include_upcoming", "true");

  try {
    const [queueData, cardsData] = await Promise.all([
      apiJson(`/api/review/queue?${qParams.toString()}`),
      apiJson("/api/cards"),
    ]);
    state.dueCount = queueData.due_count || 0;
    state.totalCards = queueData.total_cards || 0;
    state.reviewReviewedToday = queueData.reviewed_today || 0;
    state.reviewQueue = queueData.cards || [];
    state.reviewIndex = 0;
    state.reviewFlipped = false;
    state.allCards = cardsData.cards || [];
    updateDueBadges();
    renderReviewDomainFilters();
    renderReviewSession();
    renderDeckBrowser();
  } catch (err) {
    showToast(err.message);
  }
}

function syncReviewDeckToggle() {
  els.reviewDeckToggleBtn.replaceChildren();
  if (state.reviewView === "browse") {
    const lbl = document.createElement("span");
    lbl.textContent = "Session";
    els.reviewDeckToggleBtn.append(makeUiIcon("arrow-left"), lbl);
  } else {
    const n = Math.max(state.totalCards || 0, state.allCards.length);
    const lbl = document.createElement("span");
    lbl.textContent = n > 0 ? `Deck (${n})` : "Deck";
    els.reviewDeckToggleBtn.append(lbl);
  }
}

function setReviewSubView(view) {
  state.reviewView = view;
  els.reviewSessionView.hidden = view !== "session";
  els.reviewBrowseView.hidden = view !== "browse";
  syncReviewDeckToggle();
  updateHash();
}

function renderReviewDomainFilters() {
  els.reviewDomainFilters.replaceChildren();
  const domainMap = new Map();
  for (const c of state.allCards) {
    if (!c.suspended && c.domain_key) {
      domainMap.set(c.domain_key, c.domain_name || c.domain_key);
    }
  }
  if (domainMap.size < 2 && !state.reviewDomainFilter) {
    els.reviewDomainFilters.hidden = true;
    return;
  }
  els.reviewDomainFilters.hidden = false;

  const allBtn = document.createElement("button");
  allBtn.type = "button";
  allBtn.className = "tb-chip";
  allBtn.setAttribute("aria-pressed", String(!state.reviewDomainFilter));
  const allSpan = document.createElement("span");
  allSpan.textContent = "All domains";
  allBtn.append(allSpan);
  allBtn.addEventListener("click", () => {
    state.reviewDomainFilter = "";
    loadReviewData();
  });
  els.reviewDomainFilters.append(allBtn);

  for (const [key, name] of domainMap.entries()) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    btn.setAttribute("aria-pressed", String(state.reviewDomainFilter === key));
    const span = document.createElement("span");
    span.textContent = name;
    btn.append(span);
    btn.addEventListener("click", () => {
      state.reviewDomainFilter = key;
      loadReviewData();
    });
    els.reviewDomainFilters.append(btn);
  }
}

function renderReviewSession() {
  syncReviewDeckToggle();
  const card = state.reviewQueue[state.reviewIndex];
  if (!card) {
    els.reviewStage.hidden = true;
    els.reviewEmpty.hidden = false;
    els.reviewEmptyIcon.hidden = state.totalCards === 0;
    els.reviewEmptyTitle.textContent = state.totalCards > 0 ? "All caught up" : "No flashcards yet";
    if (state.totalCards > 0) {
      const cardWord = state.totalCards === 1 ? "card" : "cards";
      els.reviewEmptySub.textContent = `${state.reviewReviewedToday} reviewed today · ${state.totalCards} ${cardWord} saved`;
    } else {
      els.reviewEmptySub.textContent = "Tap Remember on quiz questions or Generate Cards after a lesson.";
    }
    els.practiceUpcomingBtn.hidden = state.totalCards === 0;
    return;
  }

  els.reviewEmpty.hidden = true;
  els.reviewStage.hidden = false;
  state.reviewFlipped = false;
  state.reviewShownAt = Date.now();

  els.reviewProgressLabel.textContent = `Card ${state.reviewIndex + 1} of ${state.reviewQueue.length}`;
  els.reviewCardDomain.textContent = card.lesson_title
    ? `${card.domain_name} · ${card.lesson_title}`
    : card.domain_name || "General";

  els.flashcardVisual.replaceChildren();
  if (card.media_url) {
    els.flashcardVisual.hidden = false;
    const img = document.createElement("img");
    img.src = card.media_url;
    img.alt = card.lesson_title || "Card visual";
    els.flashcardVisual.append(img);
  } else if (card.svg_markup && renderSafeSvg(els.flashcardVisual, card.svg_markup)) {
    els.flashcardVisual.hidden = false;
  } else {
    els.flashcardVisual.hidden = true;
  }

  renderInlineMarkdown(els.flashcardFront, card.front);
  els.flashcardHintWrap.hidden = !card.hint;
  els.flashcardHintText.hidden = true;
  renderInlineMarkdown(els.flashcardHintText, card.hint || "");
  els.flashcardHintBtn.hidden = !card.hint;

  renderMarkdown(els.flashcardBack, card.back);
  els.flashcardBackWrap.hidden = true;
  els.flashcardReopenLessonBtn.hidden = !card.lesson_id;
  els.reviewFlipDock.hidden = false;
  els.reviewGradeDock.hidden = true;

  const previews = card.interval_previews || {};
  els.reviewGradeDock.querySelectorAll("[data-interval-for]").forEach((span) => {
    const g = span.dataset.intervalFor;
    span.textContent = previews[g] || "";
  });
}

function flipFlashcard() {
  if (state.reviewFlipped || !state.reviewQueue[state.reviewIndex]) return;
  state.reviewFlipped = true;
  swapPanel(
    els.reviewStage,
    () => {
      els.flashcardBackWrap.hidden = false;
      els.reviewFlipDock.hidden = true;
      els.reviewGradeDock.hidden = false;
    },
    { revealSelector: "#flashcard-back-wrap, #review-grade-dock" },
  );
}

async function gradeCurrentCard(grade) {
  const card = state.reviewQueue[state.reviewIndex];
  if (!card || !state.reviewFlipped || state.grading) return;
  state.grading = true;
  const owner = state.user?.id || "";
  const elapsedMs = Math.max(0, Date.now() - state.reviewShownAt);
  // Reuse the request ID if both network and local persistence fail.
  card.pendingReviewId ||= `lrev_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  const payload = {
    card_id: card.id,
    grade,
    elapsed_ms: elapsedMs,
    client_review_id: card.pendingReviewId,
    reviewed_at: new Date().toISOString(),
  };

  try {
    await apiJson("/api/review/grade", {
      method: "POST",
      headers: { "X-Toolbox-Queue-Owner": owner },
      body: payload,
    });
  } catch {
    try {
      await enqueuePendingReview(payload, owner);
    } catch {
      showToast("Could not save this review. Please retry.");
      return;
    }
    state.pendingSyncCount += 1;
    setOfflineBanner(true);
  } finally {
    state.grading = false;
  }

  delete card.pendingReviewId;
  if (state.reviewQueue[state.reviewIndex] !== card) return;
  // If "Again", re-show later in the same session for immediate reinforcement
  if (grade === 1) {
    state.reviewQueue.push(card);
  } else {
    state.dueCount = Math.max(0, state.dueCount - 1);
  }
  state.reviewReviewedToday += 1;
  state.reviewIndex += 1;
  updateDueBadges();
  renderReviewSession();
}

function renderDeckBrowser() {
  preserveViewportState(
    els.workspaceMain,
    () => {
      const q = (els.cardSearchInput.value || "").trim().toLowerCase();
      const filtered = state.allCards.filter((c) => {
        if (state.reviewDomainFilter && c.domain_key !== state.reviewDomainFilter) return false;
        if (!q) return true;
        return (
          (c.front || "").toLowerCase().includes(q) ||
          (c.back || "").toLowerCase().includes(q) ||
          (c.lesson_title || "").toLowerCase().includes(q)
        );
      });

      els.deckList.replaceChildren();
      if (!filtered.length) {
        const empty = document.createElement("p");
        empty.className = "muted";
        empty.textContent = "No matching flashcards.";
        els.deckList.append(empty);
        return;
      }

      for (const card of filtered) {
        const row = document.createElement("div");
        row.className = "deck-card-row";

        const head = document.createElement("div");
        head.className = "deck-card-head";
        const left = document.createElement("div");
        const front = document.createElement("strong");
        renderInlineMarkdown(front, card.front);
        const meta = document.createElement("div");
        meta.className = "muted tiny";
        meta.textContent = [
          card.domain_name,
          card.lesson_title,
          card.suspended ? "Suspended" : `${card.state} · ${card.reps} reps`,
        ]
          .filter(Boolean)
          .join(" · ");
        left.append(front, meta);

        const actions = document.createElement("div");
        actions.className = "deck-card-actions";
        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "btn btn-ghost btn-sm";
        editBtn.dataset.focusKey = `deck-edit:${card.id}`;
        editBtn.textContent = "Edit";
        editBtn.addEventListener("click", () => openCardEditDialog(card));

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-danger-ghost btn-sm";
        delBtn.dataset.focusKey = `deck-del:${card.id}`;
        delBtn.textContent = "Delete";
        delBtn.addEventListener("click", () => deleteCardWithUndo(card));

        actions.append(editBtn, delBtn);
        head.append(left, actions);

        const back = document.createElement("div");
        back.className = "muted tiny";
        renderInlineMarkdown(back, card.back);
        row.append(head, back);
        els.deckList.append(row);
      }
    },
    { focusContainer: els.panelReview },
  );
}

function runCardAutofill() {
  return _cardAutofillCtrl?.runExtract();
}

function openCardEditDialog(card = null) {
  state.editingCardId = card ? card.id : null;
  els.cardDialogTitle.textContent = card ? "Edit Flashcard" : "Add Flashcard";
  els.cardFrontInput.value = card ? card.front : "";
  els.cardBackInput.value = card ? card.back : "";
  els.cardHintInput.value = card ? card.hint || "" : "";
  _cardAutofillCtrl?.reset();
  _cardAutofillCtrl?.open({ mode: card ? "manual" : "autofill" });
  focusIfFinePointer(card ? els.cardFrontInput : els.cardAutofillText);
}

function deleteCardWithUndo(card) {
  const prevCards = state.allCards.slice();
  state.allCards = state.allCards.filter((c) => c.id !== card.id);
  renderDeckBrowser();
  queueUndoableDelete({
    label: "Flashcard deleted.",
    commit: () => {
      fetch(`/api/cards/${encodeURIComponent(card.id)}`, {
        method: "DELETE",
        credentials: "same-origin",
        keepalive: true,
      }).catch(() => {});
    },
    undo: () => {
      state.allCards = prevCards;
      renderDeckBrowser();
    },
  });
}

// ── Atlas Tab (Domain Trails + Visual SVG Trail Map + Shelf) ────────────────

async function loadAtlasData({ refreshDetail = false } = {}) {
  setAtlasSubView(state.atlasView);
  try {
    state.atlas = await apiJson("/api/atlas");
    renderAtlas();
    if (refreshDetail && state.atlasDetailLesson?.id && state.atlasView === "trails") {
      const detailId = state.atlasDetailLesson.id;
      const fresh = await apiJson(`/api/lessons/${encodeURIComponent(detailId)}`).catch(() => null);
      if (fresh?.lesson && state.atlasDetailLesson?.id === detailId) {
        state.atlasDetailLesson = fresh.lesson;
        renderAtlasTopicDetail();
      }
    }
  } catch (err) {
    showToast(err.message);
  }
}

function syncAtlasShelfToggle() {
  const savedCount = (state.atlas?.stats?.shelf_saved) || 0;
  els.atlasShelfToggleBtn.replaceChildren();
  if (state.atlasView === "shelf") {
    const lbl = document.createElement("span");
    lbl.textContent = "Topics";
    els.atlasShelfToggleBtn.append(makeUiIcon("arrow-left"), lbl);
  } else {
    const lbl = document.createElement("span");
    lbl.textContent = savedCount > 0 ? `Shelf (${savedCount})` : "Shelf";
    els.atlasShelfToggleBtn.append(lbl);
  }
}

function setAtlasSubView(view) {
  const clean = view === "shelf" ? "shelf" : "trails";
  state.atlasView = clean;
  if (clean === "shelf") {
    state.atlasDetailLesson = null;
  }
  const showingDetail = clean === "trails" && Boolean(state.atlasDetailLesson);
  els.atlasTopBar.hidden = showingDetail;
  els.atlasTrailsView.hidden = clean !== "trails" || showingDetail;
  els.atlasTopicDetail.hidden = !showingDetail;
  els.atlasShelfView.hidden = clean !== "shelf";
  syncAtlasShelfToggle();
  updateHash();
}

function closeAtlasTopicDetail({ skipHash = false, pushHistory = false } = {}) {
  state.atlasDetailLesson = null;
  els.atlasTopBar.hidden = false;
  els.atlasTopicDetail.hidden = true;
  els.atlasTopicDetail.replaceChildren();
  els.atlasTrailsView.hidden = state.atlasView !== "trails";
  els.atlasShelfView.hidden = state.atlasView !== "shelf";
  els.advisorContextSubtitle.textContent = state.activeLesson
    ? `Context: ${state.activeLesson.title}`
    : "Ask follow-ups or explore a topic";
  if (!skipHash) updateHash({ push: pushHistory });
}

async function openAtlasTopicDetail(lessonId, { skipHash = false, pushHistory = true } = {}) {
  const changed = state.atlasDetailLesson?.id !== lessonId;
  state.atlasView = "trails";
  els.atlasTopBar.hidden = true;
  els.atlasTrailsView.hidden = true;
  els.atlasShelfView.hidden = true;
  els.atlasTopicDetail.hidden = false;
  els.atlasTopicDetail.replaceChildren();
  const loading = document.createElement("p");
  loading.className = "muted";
  loading.textContent = "Loading topic overview...";
  els.atlasTopicDetail.append(loading);
  els.workspaceMain.scrollTo({ top: 0, behavior: "instant" });

  try {
    const data = await apiJson(`/api/lessons/${encodeURIComponent(lessonId)}`);
    state.atlasDetailLesson = data.lesson;
    renderAtlasTopicDetail();
    if (!skipHash) updateHash({ push: pushHistory && changed });
  } catch (err) {
    closeAtlasTopicDetail({ skipHash: true });
    showToast(err.message);
  }
}

function renderAtlasTopicDetail() {
  const lsn = state.atlasDetailLesson;
  if (!lsn) {
    closeAtlasTopicDetail({ skipHash: true });
    return;
  }
  els.advisorContextSubtitle.textContent = `Context: ${lsn.title}`;
  els.atlasTopicDetail.replaceChildren();

  // Top nav: <- Atlas | Share | Delete
  const nav = document.createElement("div");
  nav.className = "reader-nav-bar no-print";

  const backBtn = document.createElement("button");
  backBtn.type = "button";
  backBtn.className = "btn btn-ghost btn-sm";
  const backLbl = document.createElement("span");
  backLbl.textContent = "Atlas";
  backBtn.append(makeUiIcon("arrow-left"), backLbl);
  backBtn.addEventListener("click", () => closeAtlasTopicDetail({ pushHistory: false }));

  const navRight = document.createElement("div");
  navRight.className = "reader-nav-right";

  const shareBtn = document.createElement("button");
  shareBtn.type = "button";
  shareBtn.className = "btn btn-ghost btn-sm";
  shareBtn.textContent = "Share";
  shareBtn.addEventListener("click", () => openShareDialog({ lesson: lsn }));

  const delBtn = document.createElement("button");
  delBtn.type = "button";
  delBtn.className = "btn btn-danger-ghost btn-sm";
  delBtn.textContent = "Delete";
  delBtn.addEventListener("click", async () => {
    const ok = await openConfirmDialog({
      title: "Delete lesson?",
      message: `Delete “${lsn.title}” and its sections, visuals, and quiz? Your saved flashcards remain in your Review deck.`,
      confirmLabel: "Delete",
    });
    if (!ok) return;
    try {
      await apiJson(`/api/lessons/${encodeURIComponent(lsn.id)}`, { method: "DELETE" });
      if (state.continueLesson?.id === lsn.id) state.continueLesson = null;
      if (state.activeLesson?.id === lsn.id) state.activeLesson = null;
      closeAtlasTopicDetail({ pushHistory: false });
      await loadAtlasData();
      showToast("Lesson deleted.", { durationMs: 2500 });
    } catch (err) {
      showToast(err.message);
    }
  });

  navRight.append(shareBtn, delBtn);
  nav.append(backBtn, navRight);
  els.atlasTopicDetail.append(nav);

  // Header Overview Card
  const card = document.createElement("section");
  card.className = "atlas-detail-card";

  const metaRow = document.createElement("div");
  metaRow.className = "lesson-meta-row";
  const domBadge = document.createElement("span");
  domBadge.className = "badge";
  domBadge.textContent = lsn.domain_name || "General";
  metaRow.append(domBadge);
  if (lsn.depth_mode === "deep") {
    const dp = document.createElement("span");
    dp.className = "pill pill-accent";
    dp.textContent = "Deep";
    metaRow.append(dp);
  }
  if (lsn.status === "completed") {
    const fin = document.createElement("span");
    fin.className = "pill pill-ok";
    fin.textContent = "Finished";
    metaRow.append(fin);
  }
  if (lsn.shared_by_name) {
    const sh = document.createElement("span");
    sh.className = "pill pill-accent";
    sh.textContent = `Shared by ${lsn.shared_by_name}`;
    metaRow.append(sh);
  }

  const h1 = document.createElement("h1");
  h1.textContent = lsn.title;
  card.append(metaRow, h1);

  if (lsn.subtitle) {
    const sub = document.createElement("p");
    sub.className = "lesson-subtitle";
    sub.textContent = lsn.subtitle;
    card.append(sub);
  }

  const crumbs = lsn.breadcrumbs || [];
  if (crumbs.length > 0) {
    const trailLine = document.createElement("div");
    trailLine.className = "atlas-detail-trail";
    const fromTxt = document.createElement("span");
    fromTxt.textContent = "From:";
    trailLine.append(fromTxt);
    crumbs.forEach((c, idx) => {
      if (idx > 0) {
        trailLine.append(makeUiIcon("chevron-right", "muted"));
      }
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "crumb-btn";
      btn.textContent = c.title;
      btn.addEventListener("click", () => openAtlasTopicDetail(c.id));
      trailLine.append(btn);
    });
    card.append(trailLine);
  }

  const statsBits = [];
  statsBits.push(lsn.status === "completed" ? "Finished" : "In progress");
  if (lsn.quiz?.status === "completed") {
    statsBits.push(`Quiz ${lsn.quiz.score}/${lsn.quiz.total}`);
  } else {
    statsBits.push("No quiz yet");
  }
  const cardCount = (lsn.cards || []).length;
  if (cardCount > 0) statsBits.push(`${cardCount} ${cardCount === 1 ? "card" : "cards"}`);
  const artCount = (lsn.artifacts || []).length;
  if (artCount > 0) statsBits.push(`${artCount} ${artCount === 1 ? "visual" : "visuals"}`);
  const mediaCount = (lsn.media || []).length;
  if (mediaCount > 0) statsBits.push(`${mediaCount} ${mediaCount === 1 ? "image" : "images"}`);

  const statsLine = document.createElement("div");
  statsLine.className = "atlas-detail-stats";
  statsLine.textContent = statsBits.join(" · ");
  card.append(statsLine);

  const openLessonBtn = document.createElement("button");
  openLessonBtn.type = "button";
  openLessonBtn.className = "btn btn-primary btn-block";
  const openLbl = document.createElement("span");
  openLbl.textContent = "Open Lesson";
  openLessonBtn.append(openLbl, makeUiIcon("arrow-right"));
  openLessonBtn.addEventListener("click", () => openLesson(lsn.id));
  card.append(openLessonBtn);

  els.atlasTopicDetail.append(card);

  // Interactive Visuals (if any generated for this topic)
  const arts = lsn.artifacts || [];
  if (arts.length > 0) {
    const sec = document.createElement("section");
    sec.className = "atlas-detail-section";
    const head = document.createElement("div");
    head.className = "atlas-detail-section-head";
    const lbl = document.createElement("span");
    lbl.className = "related-table-label";
    lbl.textContent = "Interactive Visuals";
    const cnt = document.createElement("span");
    cnt.className = "related-table-count";
    cnt.textContent = String(arts.length);
    head.append(lbl, cnt);
    sec.append(head);

    const rows = document.createElement("div");
    rows.className = "related-table-rows";
    for (const art of arts) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "related-row";
      const copy = document.createElement("span");
      copy.className = "related-row-copy";
      const t = document.createElement("span");
      t.className = "related-row-title";
      t.textContent = art.title;
      copy.append(t);
      if (art.summary) {
        const s = document.createElement("span");
        s.className = "related-row-teaser";
        s.textContent = art.summary;
        copy.append(s);
      }
      row.append(copy, makeUiIcon("arrow-right", "related-row-arrow"));
      row.addEventListener("click", () => openArtifactDialog(lsn, art));
      rows.append(row);
    }
    sec.append(rows);
    els.atlasTopicDetail.append(sec);
  }

  // What you did & what you can still do
  const actSec = document.createElement("section");
  actSec.className = "atlas-detail-section";
  const actHead = document.createElement("div");
  actHead.className = "atlas-detail-section-head";
  const actLbl = document.createElement("span");
  actLbl.className = "related-table-label";
  actLbl.textContent = "Quiz & Next Steps";
  actHead.append(actLbl);
  actSec.append(actHead);

  const actRows = document.createElement("div");
  actRows.className = "related-table-rows";

  // 1. Quiz row
  if (lsn.quiz?.status === "completed") {
    const qRow = document.createElement("div");
    qRow.className = "atlas-detail-action-row";
    const qCopy = document.createElement("div");
    qCopy.className = "related-row-copy";
    const qT = document.createElement("span");
    qT.className = "atlas-row-title";
    qT.textContent = `Quiz · ${lsn.quiz.score}/${lsn.quiz.total}`;
    const qS = document.createElement("span");
    qS.className = "related-row-teaser";
    qS.textContent = "Review saved answers or take a fresh quiz";
    qCopy.append(qT, qS);

    const qBtns = document.createElement("div");
    qBtns.className = "atlas-detail-row-btns";
    const viewBtn = document.createElement("button");
    viewBtn.type = "button";
    viewBtn.className = "btn btn-secondary btn-sm";
    viewBtn.textContent = "View";
    viewBtn.addEventListener("click", () => openLesson(lsn.id, { autoAction: "view-quiz" }));
    const retakeBtn = document.createElement("button");
    retakeBtn.type = "button";
    retakeBtn.className = "btn btn-ghost btn-sm";
    retakeBtn.textContent = "New quiz";
    retakeBtn.addEventListener("click", () => openLesson(lsn.id, { autoAction: "new-quiz" }));
    qBtns.append(viewBtn, retakeBtn);
    qRow.append(qCopy, qBtns);
    actRows.append(qRow);
  } else {
    const qRow = document.createElement("button");
    qRow.type = "button";
    qRow.className = "related-row";
    const qCopy = document.createElement("span");
    qCopy.className = "related-row-copy";
    const qT = document.createElement("span");
    qT.className = "related-row-title";
    qT.textContent = "Take Quick Quiz";
    const qS = document.createElement("span");
    qS.className = "related-row-teaser";
    qS.textContent = "Not taken yet";
    qCopy.append(qT, qS);
    qRow.append(qCopy, makeUiIcon("arrow-right", "related-row-arrow"));
    qRow.addEventListener("click", () => openLesson(lsn.id, { autoAction: "new-quiz" }));
    actRows.append(qRow);
  }

  // 2. Flashcards row
  if (cardCount > 0) {
    const cRow = document.createElement("div");
    cRow.className = "atlas-detail-action-row";
    const cCopy = document.createElement("div");
    cCopy.className = "related-row-copy";
    const cT = document.createElement("span");
    cT.className = "atlas-row-title";
    cT.textContent = `Flashcards · ${cardCount} saved`;
    const cS = document.createElement("span");
    cS.className = "related-row-teaser";
    cS.textContent = "Browse your deck or generate more cards";
    cCopy.append(cT, cS);

    const cBtns = document.createElement("div");
    cBtns.className = "atlas-detail-row-btns";
    const deckBtn = document.createElement("button");
    deckBtn.type = "button";
    deckBtn.className = "btn btn-secondary btn-sm";
    deckBtn.textContent = "View";
    deckBtn.addEventListener("click", async () => {
      state.reviewView = "browse";
      els.cardSearchInput.value = lsn.title;
      await switchTab("review");
      renderDeckBrowser();
    });
    const moreCardsBtn = document.createElement("button");
    moreCardsBtn.type = "button";
    moreCardsBtn.className = "btn btn-ai btn-sm";
    setLabelWithRobotIcon(moreCardsBtn, "Generate");
    moreCardsBtn.addEventListener("click", () => openLesson(lsn.id, { autoAction: "gen-cards" }));
    cBtns.append(deckBtn, moreCardsBtn);
    cRow.append(cCopy, cBtns);
    actRows.append(cRow);
  } else {
    const cRow = document.createElement("button");
    cRow.type = "button";
    cRow.className = "related-row";
    const cCopy = document.createElement("span");
    cCopy.className = "related-row-copy";
    const cT = document.createElement("span");
    cT.className = "related-row-title";
    cT.textContent = "Generate Flashcards";
    const cS = document.createElement("span");
    cS.className = "related-row-teaser";
    cS.textContent = "No cards saved for this topic yet";
    cCopy.append(cT, cS);
    cRow.append(cCopy, makeUiIcon("arrow-right", "related-row-arrow"));
    cRow.addEventListener("click", () => openLesson(lsn.id, { autoAction: "gen-cards" }));
    actRows.append(cRow);
  }

  // 3. Optional still-available enrichments
  if (lsn.depth_mode !== "deep") {
    const dRow = document.createElement("button");
    dRow.type = "button";
    dRow.className = "related-row";
    const dCopy = document.createElement("span");
    dCopy.className = "related-row-copy";
    const dT = document.createElement("span");
    dT.className = "related-row-title";
    dT.textContent = "Go Deeper";
    const dS = document.createElement("span");
    dS.className = "related-row-teaser";
    dS.textContent = "Add deeper sections to this lesson";
    dCopy.append(dT, dS);
    dRow.append(dCopy, makeUiIcon("arrow-right", "related-row-arrow"));
    dRow.addEventListener("click", () => openLesson(lsn.id, { autoAction: "deepen" }));
    actRows.append(dRow);
  }

  if (arts.length === 0) {
    const vRow = document.createElement("button");
    vRow.type = "button";
    vRow.className = "related-row";
    const vCopy = document.createElement("span");
    vCopy.className = "related-row-copy";
    const vT = document.createElement("span");
    vT.className = "related-row-title";
    vT.textContent = "Build Interactive Visual";
    const vS = document.createElement("span");
    vS.className = "related-row-teaser";
    vS.textContent = "Create an interactive diagram or explorer";
    vCopy.append(vT, vS);
    vRow.append(vCopy, makeUiIcon("arrow-right", "related-row-arrow"));
    vRow.addEventListener("click", () => openLesson(lsn.id, { autoAction: "build-artifact" }));
    actRows.append(vRow);
  }

  actSec.append(actRows);
  els.atlasTopicDetail.append(actSec);

  // Books & Videos for THIS topic (cached collapsible disclosure, or on-demand)
  const recSec = document.createElement("section");
  recSec.className = "atlas-detail-section";

  const recBody = document.createElement("div");
  recBody.className = "atlas-detail-recs-body";
  const triggerRecs = async () => {
    await generateRecommendationsFor(recBody, {
      scopeType: "lesson",
      scopeKey: lsn.id,
      lessonId: lsn.id,
      lessonTitle: lsn.title,
      collapsible: true,
      open: true,
      scrollIntoView: false,
      onRefresh: triggerRecs,
    });
  };

  if (lsn.recommendations) {
    renderRecommendationsInto(recBody, lsn.recommendations, {
      lessonId: lsn.id,
      lessonTitle: lsn.title,
      collapsible: true,
      open: false,
      onRefresh: triggerRecs,
    });
    recSec.append(recBody);
  } else {
    const recHead = document.createElement("div");
    recHead.className = "atlas-detail-section-head";
    const recLbl = document.createElement("span");
    recLbl.className = "related-table-label";
    recLbl.textContent = "Books & Videos";
    recHead.append(recLbl);
    recSec.append(recHead);

    const findRow = document.createElement("button");
    findRow.type = "button";
    findRow.className = "related-row";
    const fCopy = document.createElement("span");
    fCopy.className = "related-row-copy";
    const fT = document.createElement("span");
    fT.className = "related-row-title";
    fT.textContent = "Find Books & Videos";
    const fS = document.createElement("span");
    fS.className = "related-row-teaser";
    fS.textContent = `Get tailored reading & YouTube recommendations for ${lsn.title}`;
    fCopy.append(fT, fS);
    findRow.append(fCopy, makeUiIcon("arrow-right", "related-row-arrow"));
    findRow.addEventListener("click", () => {
      recHead.remove();
      findRow.remove();
      recSec.append(recBody);
      triggerRecs();
    });
    recSec.append(findRow);
  }
  els.atlasTopicDetail.append(recSec);

  // Child topics explored from here (if any)
  const children = lsn.children || [];
  if (children.length > 0) {
    const chSec = document.createElement("section");
    chSec.className = "atlas-detail-section";
    const chHead = document.createElement("div");
    chHead.className = "atlas-detail-section-head";
    const chLbl = document.createElement("span");
    chLbl.className = "related-table-label";
    chLbl.textContent = "Explored From Here";
    const chCnt = document.createElement("span");
    chCnt.className = "related-table-count";
    chCnt.textContent = String(children.length);
    chHead.append(chLbl, chCnt);
    chSec.append(chHead);

    const chRows = document.createElement("div");
    chRows.className = "related-table-rows";
    for (const child of children) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "atlas-topic-row";
      const copy = document.createElement("span");
      copy.className = "atlas-row-copy";
      const t = document.createElement("span");
      t.className = "atlas-row-title";
      t.textContent = child.title;
      copy.append(t);
      const right = document.createElement("span");
      right.className = "atlas-row-right";
      if (child.status === "completed") {
        const dot = document.createElement("span");
        dot.className = "ok-dot";
        dot.title = "Finished";
        right.append(dot);
      }
      right.append(makeUiIcon("chevron-right", "muted"));
      row.append(copy, right);
      row.addEventListener("click", () => openAtlasTopicDetail(child.id));
      chRows.append(row);
    }
    chSec.append(chRows);
    els.atlasTopicDetail.append(chSec);
  }
}

function renderAtlas() {
  const atlas = state.atlas;
  if (!atlas) return;

  const st = atlas.stats || {};
  const totalTopics = st.total_lessons || 0;
  const totalCards = st.total_cards || 0;
  els.atlasSummarySub.textContent = `${totalTopics} ${totalTopics === 1 ? "topic" : "topics"} · ${totalCards} ${totalCards === 1 ? "card" : "cards"}`;
  syncAtlasShelfToggle();

  renderAtlasDomainFilters();
  renderAtlasTopicsList();
  renderShelfList();
}

function renderAtlasDomainFilters() {
  const domains = state.atlas?.domains || [];
  const totalLessons = (state.atlas?.lessons || []).length;
  els.atlasDomainFilters.replaceChildren();

  if (domains.length < 2 && !state.atlasDomainFilter) {
    els.atlasDomainFilters.hidden = true;
    return;
  }
  els.atlasDomainFilters.hidden = false;

  const allBtn = document.createElement("button");
  allBtn.type = "button";
  allBtn.className = "tb-chip";
  allBtn.setAttribute("aria-pressed", String(!state.atlasDomainFilter));
  const allSpan = document.createElement("span");
  allSpan.textContent = `All (${totalLessons})`;
  allBtn.append(allSpan);
  allBtn.addEventListener("click", () => {
    state.atlasDomainFilter = "";
    state.atlasPageLimit = 40;
    renderAtlasDomainFilters();
    renderAtlasTopicsList();
  });
  els.atlasDomainFilters.append(allBtn);

  for (const dom of domains) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    btn.setAttribute("aria-pressed", String(state.atlasDomainFilter === dom.domain_key));
    const span = document.createElement("span");
    span.textContent = `${dom.domain_name} (${dom.lesson_count})`;
    btn.append(span);
    btn.addEventListener("click", () => {
      state.atlasDomainFilter = dom.domain_key;
      state.atlasPageLimit = 40;
      renderAtlasDomainFilters();
      renderAtlasTopicsList();
    });
    els.atlasDomainFilters.append(btn);
  }
}

function renderAtlasTopicsList() {
  const atlas = state.atlas;
  if (!atlas) return;
  preserveViewportState(
    els.workspaceMain,
    () => {
      const q = (els.atlasSearchInput.value || "").trim().toLowerCase();
      els.atlasTopicsList.replaceChildren();

      // Deduplicate strictly by lesson id (one row per topic)
      const allLessons = [];
      const byId = new Map();
      for (const item of atlas.lessons || []) {
        if (!item?.id || byId.has(item.id)) continue;
        byId.set(item.id, item);
        allLessons.push(item);
      }

      if (!allLessons.length) {
        const empty = document.createElement("div");
        empty.className = "empty-card";
        const h = document.createElement("h2");
        h.textContent = "Your Atlas is empty";
        const p = document.createElement("p");
        p.className = "muted";
        p.textContent = "Topics you explore will collect here so you can revisit them anytime.";
        empty.append(h, p);
        els.atlasTopicsList.append(empty);
        return;
      }

      const trailPathFor = (lesson) => {
        const names = [];
        const seen = new Set([lesson.id]);
        let cur = lesson.parent_lesson_id;
        while (cur && !seen.has(cur) && names.length < 4) {
          seen.add(cur);
          const p = byId.get(cur);
          if (!p) break;
          names.push(p.title);
          cur = p.parent_lesson_id;
        }
        names.reverse();
        return names;
      };

      const filtered = allLessons.filter((l) => {
        if (state.atlasDomainFilter && l.domain_key !== state.atlasDomainFilter) return false;
        if (!q) return true;
        const trailText = trailPathFor(l).join(" ").toLowerCase();
        return (
          l.title.toLowerCase().includes(q) ||
          (l.subtitle || "").toLowerCase().includes(q) ||
          (l.domain_name || "").toLowerCase().includes(q) ||
          trailText.includes(q)
        );
      });

      if (!filtered.length) {
        const empty = document.createElement("p");
        empty.className = "muted";
        empty.textContent = "No topics match that filter.";
        els.atlasTopicsList.append(empty);
        return;
      }

      const table = document.createElement("div");
      table.className = "atlas-topics-table";

      const visible = filtered.slice(0, state.atlasPageLimit);
      for (const lesson of visible) {
        const row = document.createElement("button");
        row.type = "button";
        row.className = "atlas-topic-row";
        row.dataset.focusKey = `atlas:${lesson.id}`;
        row.addEventListener("click", () => openAtlasTopicDetail(lesson.id));

        const copy = document.createElement("span");
        copy.className = "atlas-row-copy";

        const title = document.createElement("span");
        title.className = "atlas-row-title";
        title.textContent = lesson.title;

        const sub = document.createElement("span");
        sub.className = "atlas-row-sub";
        const trail = trailPathFor(lesson);
        const bits = [];
        if (trail.length > 0) {
          bits.push(`From ${trail.join(" / ")}`);
        } else if (lesson.domain_name) {
          bits.push(lesson.domain_name);
        }
        if (lesson.shared_by_name) {
          bits.push(`Shared by ${lesson.shared_by_name}`);
        }
        sub.textContent = bits.join(" · ");
        copy.append(title, sub);

        const right = document.createElement("span");
        right.className = "atlas-row-right";
        if (lesson.status === "completed") {
          const dot = document.createElement("span");
          dot.className = "ok-dot";
          dot.title = "Finished";
          dot.setAttribute("aria-label", "Finished");
          right.append(dot);
        }
        if (lesson.quiz_total) {
          const qz = document.createElement("span");
          qz.className = "atlas-row-stat";
          qz.textContent = `${lesson.quiz_score}/${lesson.quiz_total}`;
          right.append(qz);
        }
        right.append(makeUiIcon("chevron-right", "muted"));

        row.append(copy, right);
        table.append(row);
      }

      if (filtered.length > visible.length) {
        const remaining = filtered.length - visible.length;
        const moreBtn = document.createElement("button");
        moreBtn.type = "button";
        moreBtn.className = "atlas-load-more";
        moreBtn.textContent = `Show more (${remaining} remaining)`;
        moreBtn.addEventListener("click", () => {
          state.atlasPageLimit += 40;
          renderAtlasTopicsList();
        });
        table.append(moreBtn);
      }

      els.atlasTopicsList.append(table);
    },
    { focusContainer: els.panelAtlas },
  );
}

function renderShelfList() {
  preserveViewportState(
    els.workspaceMain,
    () => {
      const items = (state.atlas?.shelf || []).filter((item) => {
        if (state.shelfKindFilter && item.kind !== state.shelfKindFilter) return false;
        if (state.shelfStatusFilter && item.status !== state.shelfStatusFilter) return false;
        return true;
      });
      els.shelfList.replaceChildren();
      if (!items.length) {
        const empty = document.createElement("div");
        empty.className = "empty-card";
        const h = document.createElement("h2");
        h.textContent = "Your Reading & Watch Shelf is empty";
        const p = document.createElement("p");
        p.className = "muted";
        p.textContent = "Open any topic in Atlas or finish a lesson and tap “Books & Videos” to save picks here.";
        empty.append(h, p);
        els.shelfList.append(empty);
        return;
      }

      for (const item of items) {
        const row = document.createElement("div");
        row.className = `shelf-row${item.status === "done" ? " is-done" : ""}`;

        const main = document.createElement("div");
        main.className = "shelf-row-main";

        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = item.status === "done";
        cb.dataset.focusKey = `shelf-cb:${item.id}`;
        cb.setAttribute("aria-label", `Mark ${item.title} done`);
        cb.addEventListener("change", async () => {
          const nextStatus = cb.checked ? "done" : "saved";
          try {
            const res = await apiJson(`/api/shelf/${encodeURIComponent(item.id)}`, {
              method: "PATCH",
              body: { status: nextStatus },
            });
            item.status = res.item.status;
            renderShelfList();
          } catch (err) {
            cb.checked = !cb.checked;
            showToast(err.message);
          }
        });

        const textCol = document.createElement("div");
        const kindBadge = document.createElement("span");
        kindBadge.className = item.kind === "book" ? "badge" : "pill pill-accent";
        kindBadge.textContent = item.kind === "book" ? "Book" : "Video";

        const href = safeExternalUrl(item.url);
        const titleEl = href ? document.createElement("a") : document.createElement("strong");
        titleEl.className = "rec-card-title";
        titleEl.style.marginLeft = "0.45rem";
        titleEl.textContent = item.title;
        if (href) {
          titleEl.href = href;
          titleEl.target = "_blank";
          titleEl.rel = "noopener noreferrer";
        }

        const sub = document.createElement("div");
        sub.className = "muted tiny";
        sub.textContent = [item.creator, item.domain_name, item.lesson_title].filter(Boolean).join(" · ");

        const why = document.createElement("div");
        why.className = "tiny";
        why.textContent = item.why || "";

        textCol.append(kindBadge, titleEl, sub, why);
        main.append(cb, textCol);

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-danger-ghost btn-sm";
        delBtn.dataset.focusKey = `shelf-del:${item.id}`;
        delBtn.textContent = "Remove";
        delBtn.addEventListener("click", () => {
          const prevShelf = state.atlas.shelf.slice();
          state.atlas.shelf = state.atlas.shelf.filter((s) => s.id !== item.id);
          renderShelfList();
          queueUndoableDelete({
            label: "Removed from shelf.",
            commit: () => {
              fetch(`/api/shelf/${encodeURIComponent(item.id)}`, {
                method: "DELETE",
                credentials: "same-origin",
                keepalive: true,
              }).catch(() => {});
            },
            undo: () => {
              state.atlas.shelf = prevShelf;
              renderShelfList();
            },
          });
        });

        row.append(main, delBtn);
        els.shelfList.append(row);
      }
    },
    { focusContainer: els.panelAtlas },
  );
}

// ── Domains Customize Dialog ────────────────────────────────────────────────

function openDomainsDialog() {
  renderDomainsManageList();
  openDialog(els.domainsDialog);
}

function renderDomainsManageList() {
  els.domainsManageList.replaceChildren();
  for (const dom of state.domainsAll) {
    const row = document.createElement("div");
    row.className = "domain-manage-row";
    const label = document.createElement("span");
    label.textContent = dom.name;

    const actions = document.createElement("div");
    actions.className = "domain-manage-actions";

    const pinBtn = document.createElement("button");
    pinBtn.type = "button";
    pinBtn.className = `btn btn-sm ${dom.pinned ? "btn-primary" : "btn-ghost"}`;
    pinBtn.textContent = dom.pinned ? "Pinned" : "Pin";
    pinBtn.addEventListener("click", async () => {
      const pinned = new Set(state.preferences.pinned_domains || []);
      if (pinned.has(dom.key)) pinned.delete(dom.key);
      else pinned.add(dom.key);
      await saveDomainPrefs({ pinned_domains: Array.from(pinned) });
    });

    const hideBtn = document.createElement("button");
    hideBtn.type = "button";
    hideBtn.className = `btn btn-sm ${dom.hidden ? "btn-secondary" : "btn-ghost"}`;
    hideBtn.textContent = dom.hidden ? "Hidden" : "Hide";
    hideBtn.addEventListener("click", async () => {
      const hidden = new Set(state.preferences.hidden_domains || []);
      if (hidden.has(dom.key)) hidden.delete(dom.key);
      else hidden.add(dom.key);
      await saveDomainPrefs({ hidden_domains: Array.from(hidden) });
    });

    actions.append(pinBtn, hideBtn);
    row.append(label, actions);
    els.domainsManageList.append(row);
  }
}

async function saveDomainPrefs(patch) {
  try {
    const res = await apiJson("/api/preferences", { method: "PATCH", body: patch });
    state.preferences = res.preferences;
    await loadDomains();
    renderDomainsManageList();
  } catch (err) {
    showToast(err.message);
  }
}

// ── Group A AI Guide Split-Pane, Zero-Leak Proposal Streaming & Canonical Proposals v1 ──

function setAdvisorOpen(open) {
  state.advisorOpen = Boolean(open);
  _advisorDrawerCtrl?.setOpen(state.advisorOpen);
  els.toggleAdvisorBtn.setAttribute("aria-label", state.advisorOpen ? "Close AI Guide" : "Open AI Guide");
  els.toggleAdvisorBtn.title = state.advisorOpen ? "Close AI Guide (Ctrl/⌘+. or A)" : "AI Guide (Ctrl/⌘+. or A)";
  if (state.advisorOpen) {
    ensureAdvisorThreadsLoaded();
    renderAdvisorQuickPrompts();
  }
}

async function ensureAdvisorThreadsLoaded(overrideLesson = null) {
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  const ctxLesson = overrideLesson || getContextLesson();
  _advisorThreadsInFlight = (async () => {
    try {
      const lsnParam = ctxLesson ? `?lesson_id=${encodeURIComponent(ctxLesson.id)}` : "";
      const res = await apiJson(`/api/advisor/threads${lsnParam}`);
      state.advisorThreads = res.threads || [];
      if (!state.advisorThreads.length) {
        const created = await apiJson("/api/advisor/threads", {
          method: "POST",
          body: {
            lesson_id: ctxLesson?.id || null,
            title: ctxLesson ? ctxLesson.title : "Guide",
          },
        });
        state.advisorThreads = [created.thread];
      }
      if (!state.activeThreadId || !state.advisorThreads.some((t) => t.id === state.activeThreadId)) {
        state.activeThreadId = state.advisorThreads[0].id;
      }
      renderAdvisorThreadSelect();
      await loadActiveAdvisorThread(ctxLesson);
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    } finally {
      _advisorThreadsInFlight = null;
    }
  })();
  return _advisorThreadsInFlight;
}

function renderAdvisorThreadSelect() {
  els.chatThreadSelect.replaceChildren();
  for (const t of state.advisorThreads) {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.title || "Guide";
    opt.selected = t.id === state.activeThreadId;
    els.chatThreadSelect.append(opt);
  }
  els.advisorThreadBar.hidden = state.advisorThreads.length <= 1;
  els.chatDeleteThreadBtn.hidden = state.advisorThreads.length <= 1;
}

async function loadActiveAdvisorThread(overrideLesson = null) {
  if (!state.activeThreadId) return;
  const ctxLesson = overrideLesson || getContextLesson();
  const res = await apiJson(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}`);
  const msgs = res.thread?.messages || [];
  els.advisorMessages.replaceChildren();
  if (!msgs.length) {
    const welcome = document.createElement("div");
    welcome.className = "muted tiny";
    welcome.textContent = ctxLesson
      ? `Ask anything about “${ctxLesson.title}”, compare it with another concept, or build an interactive visual.`
      : "Ask a follow-up question, explore connections across topics, or ask for flashcards & book ideas.";
    els.advisorMessages.append(welcome);
    return;
  }
  let lastUserPrompt = "";
  for (const m of msgs) {
    if (m.role === "user") {
      lastUserPrompt = String(m.content || "");
      els.advisorMessages.append(renderAdvisorBubble(m));
    } else {
      els.advisorMessages.append(renderAdvisorBubble(m, { retryPrompt: lastUserPrompt }));
    }
  }
  _advisorScrollCtrl?.scrollToBottom(true);
}

function renderAdvisorQuickPrompts() {
  els.advisorPrompts.replaceChildren();
  const ctxLesson = getContextLesson();
  const prompts = ctxLesson
    ? [
        `Compare ${ctxLesson.title} to its closest rival idea`,
        `Build an interactive visual for ${ctxLesson.title}`,
        `Suggest 2 sharp flashcards I shouldn't miss`,
      ]
    : [
        "Connect two of my recent Atlas topics",
        "Suggest an interesting topic to explore next",
      ];
  for (const text of prompts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    const span = document.createElement("span");
    span.textContent = text;
    btn.append(span);
    btn.addEventListener("click", () => sendAdvisorMessage(text));
    els.advisorPrompts.append(btn);
  }
}

function applyLearnProposalSideEffects(res) {
  if (!res) return;
  const action = res.action || res.proposal?.action || "";
  if (action === "add_card") {
    state.dueCount += 1;
    state.totalCards += 1;
    updateDueBadges();
  } else if (action === "branch_lesson" && res.lesson) {
    state.activeLesson = res.lesson;
    renderActiveLesson();
    updateHash();
  } else if (
    (action === "generate_illustration" || action === "remove_illustration") &&
    state.activeLesson
  ) {
    if (Array.isArray(res.all_media)) {
      state.activeLesson.media = res.all_media;
    } else if (action === "generate_illustration" && res.media) {
      state.activeLesson.media = [...(state.activeLesson.media || []), res.media];
    } else if (action === "remove_illustration" && res.removed_media_id) {
      state.activeLesson.media = (state.activeLesson.media || []).filter(
        (m) => m.id !== res.removed_media_id,
      );
    }
    renderLessonMediaStrip(state.activeLesson);
    scheduleScrollJumpSync();
  } else if (action === "save_shelf_item" && state.activeTab === "atlas") {
    loadAtlasData();
  }
}

function applyLearnProposalUndoEffects(prop, res) {
  const action = prop?.action || res?.proposal?.action || "";
  const data = res?.data || {};
  if (action === "add_card" && data.deleted) {
    state.dueCount = Math.max(0, state.dueCount - 1);
    state.totalCards = Math.max(0, state.totalCards - 1);
    updateDueBadges();
    if (state.activeTab === "review") loadReviewData();
  } else if (action === "generate_illustration" && state.activeLesson) {
    if (Array.isArray(data.all_media)) {
      state.activeLesson.media = data.all_media;
      renderLessonMediaStrip(state.activeLesson);
      scheduleScrollJumpSync();
    }
  } else if (action === "branch_lesson" && data.deleted) {
    if (state.activeLesson?.id === data.lesson_id) {
      showExploreHome();
    }
    if (state.activeTab === "atlas") loadAtlasData();
  } else if (action === "save_shelf_item" && state.activeTab === "atlas") {
    loadAtlasData();
  }
}

function buildProposalActionLabel(prop) {
  const map = {
    add_card: "Flashcard",
    save_shelf_item: "Shelf",
    branch_lesson: "Branch Topic",
    generate_illustration: prop?.payload?.replace_media_id ? "Replace Visual" : "Illustration",
    remove_illustration: "Remove Visual",
  };
  return map[prop?.action] || prop?.action || "Action";
}

function appendProposalsCluster(container, proposals, malformedBlocks = []) {
  const list = Array.isArray(proposals) ? proposals : [];
  const cardById = new Map();
  let batchBarEl = null;

  const updateBatchBar = () => {
    const pending = list.filter((p) => {
      const st = String(p.status || p.state || "pending").toLowerCase();
      return st === "pending" || st === "ready";
    });
    if (pending.length < 2) {
      if (batchBarEl) {
        batchBarEl.remove();
        batchBarEl = null;
      }
      return;
    }
    const nextBar = renderProposalBatchBar(pending.length, {
      onApplyAll: async () => {
        try {
          const res = await apiJson("/api/advisor/proposals/batch-apply", {
            method: "POST",
            body: {
              proposal_ids: pending.map((p) => p.id).filter(Boolean),
              proposals: pending,
              lesson_id: getContextLesson()?.id || null,
            },
          });
          for (const item of res.results || []) {
            if (item?.ok && item.proposal) {
              const local = list.find((p) => p.id === item.proposal.id);
              if (local) Object.assign(local, item.proposal);
              applyLearnProposalSideEffects({ ...item, ...(item.data || {}) });
              const cardEl = cardById.get(item.proposal.id);
              cardEl?.setProposalState?.("applied");
            } else if (item?.proposal) {
              const cardEl = cardById.get(item.proposal.id);
              cardEl?.setProposalState?.("failed");
            }
          }
          updateBatchBar();
          showToast(
            `Applied ${res.count || 0} proposal${res.count === 1 ? "" : "s"}.`,
            { tone: "ok", durationMs: 2600 },
          );
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      },
      onDismissAll: async () => {
        const ids = pending.map((p) => p.id).filter(Boolean);
        if (ids.length) {
          await apiJson("/api/advisor/proposals/dismiss", {
            method: "POST",
            body: { proposal_ids: ids },
          }).catch(() => {});
        }
        for (const p of pending) {
          p.status = "dismissed";
          const cardEl = cardById.get(p.id);
          cardEl?.setProposalState?.("dismissed");
        }
        updateBatchBar();
      },
    });
    if (batchBarEl) {
      batchBarEl.replaceWith(nextBar);
    } else {
      container.append(nextBar);
    }
    batchBarEl = nextBar;
  };

  if (list.length >= 2) {
    updateBatchBar();
  }

  for (const prop of list) {
    const viewProp = Object.assign(prop, {
      actionLabel: buildProposalActionLabel(prop),
    });
    const card = renderProposalCard(viewProp, {
      undoWindowMs: 10000,
      onApply: async (target) => {
        const res = await apiJson("/api/proposals/apply", {
          method: "POST",
          body: {
            proposal_id: target.id || "",
            action: target.action,
            title: target.title || "",
            summary: target.summary || "",
            payload: target.payload || {},
            lesson_id: getContextLesson()?.id || null,
          },
        });
        if (res.proposal) {
          Object.assign(target, res.proposal);
        }
        applyLearnProposalSideEffects(res);
        updateBatchBar();
        showToast(res.summary || "Applied proposal.", { tone: "ok", durationMs: 2600 });
      },
      onDismiss: async (target) => {
        if (target.id) {
          await apiJson("/api/advisor/proposals/dismiss", {
            method: "POST",
            body: { proposal_id: target.id },
          }).catch(() => {});
        }
        target.status = "dismissed";
        updateBatchBar();
      },
      onUndo: async (target) => {
        if (!target.id) throw new Error("Proposal cannot be undone.");
        const res = await apiJson(`/api/advisor/proposals/${encodeURIComponent(target.id)}/undo`, {
          method: "POST",
        });
        if (res.proposal) {
          Object.assign(target, res.proposal);
        }
        applyLearnProposalUndoEffects(target, res);
        showToast(res.summary || "Proposal undone.", { tone: "accent", durationMs: 2400 });
      },
    });
    if (prop.id) cardById.set(prop.id, card);
    container.append(card);
  }

  for (const bad of malformedBlocks || []) {
    container.append(renderProposalCard({ state: "malformed", malformedRaw: bad }));
  }
}

function buildToolTraceDetails(steps) {
  const det = document.createElement("details");
  det.className = "tb-tool-trace";
  const sum = document.createElement("summary");
  sum.textContent = `${steps.length} tool step${steps.length === 1 ? "" : "s"}`;
  const body = document.createElement("div");
  body.className = "tb-tool-body";
  for (const s of steps) {
    const line = document.createElement("div");
    line.textContent = s.label || s.summary || s.tool || "Tool step";
    body.append(line);
  }
  det.append(sum, body);
  return det;
}

function renderAdvisorBubble(msg, { retryPrompt = "" } = {}) {
  const wrap = document.createElement("article");
  wrap.className = `chat-msg ${msg.role === "user" ? "chat-msg-user" : "chat-msg-assistant"}`;
  if (msg.role === "user") {
    wrap.textContent = msg.content;
    return wrap;
  }

  const storedProposals = Array.isArray(msg.proposals) ? msg.proposals : [];
  const parsed = sanitizeStreamingProposals(msg.content || "", PROPOSAL_FENCE_TAG, { isFinal: true });
  const cleanText = parsed.text;

  if (Array.isArray(msg.steps) && msg.steps.length) {
    wrap.append(buildToolTraceDetails(msg.steps));
  }

  const prose = document.createElement("div");
  prose.className = "chat-md prose";
  if (cleanText) {
    renderMarkdown(prose, cleanText);
  }
  wrap.append(prose);

  const proposalsHost = document.createElement("div");
  proposalsHost.className = "form-stack";
  appendProposalsCluster(proposalsHost, storedProposals, parsed.malformedBlocks);
  if (proposalsHost.childElementCount > 0) {
    wrap.append(proposalsHost);
  }

  wrap.append(
    renderTurnFooter({
      text: cleanText,
      model: msg.model || "",
      onRetry: retryPrompt
        ? () => sendAdvisorMessage(retryPrompt)
        : null,
    }),
  );
  return wrap;
}

async function sendAdvisorMessage(rawText, { buildArtifact = false, lesson = null } = {}) {
  const message = (rawText || "").trim();
  if (!message || state.advisorStreaming) return;
  const ctxLesson = lesson || getContextLesson();
  if (!state.advisorOpen) setAdvisorOpen(true);
  await ensureAdvisorThreadsLoaded(ctxLesson);
  if (!state.activeThreadId) return;

  state.advisorStreaming = true;
  els.advisorSendBtn.disabled = true;
  els.advisorCancelBtn.hidden = false;

  const userBubble = document.createElement("article");
  userBubble.className = "chat-msg chat-msg-user";
  userBubble.textContent = message;
  els.advisorMessages.append(userBubble);

  const liveBubble = document.createElement("article");
  liveBubble.className = "chat-msg chat-msg-assistant";

  const activityEl = document.createElement("div");
  const startedAt = performance.now();
  let liveActivity = renderLiveActivity(activityEl, {
    text: buildArtifact ? "Building interactive visual..." : "Thinking...",
    startedAt,
    active: true,
  });

  const stepsDet = document.createElement("details");
  stepsDet.className = "tb-tool-trace";
  stepsDet.open = true;
  stepsDet.hidden = true;
  const stepsSummary = document.createElement("summary");
  stepsSummary.textContent = "Tool activity";
  const stepsBody = document.createElement("div");
  stepsBody.className = "tb-tool-body";
  stepsDet.append(stepsSummary, stepsBody);

  const proseHost = document.createElement("div");
  proseHost.className = "chat-md prose";

  const proposalsHost = document.createElement("div");
  proposalsHost.className = "form-stack";

  liveBubble.append(activityEl, stepsDet, proseHost, proposalsHost);
  els.advisorMessages.append(liveBubble);
  _advisorScrollCtrl?.reset();

  let rawAccum = "";
  let stepCount = 0;
  let finalProposals = [];
  let finalMalformed = [];
  let finalModel = "";
  let finalCleanText = "";
  let lastRender = 0;
  let pendingRenderTimer = null;

  const addToolStep = (label) => {
    stepCount += 1;
    stepsDet.hidden = false;
    stepsSummary.textContent = `${stepCount} tool step${stepCount === 1 ? "" : "s"}`;
    const stepDiv = document.createElement("div");
    stepDiv.textContent = label || "Working...";
    stepsBody.append(stepDiv);
    liveActivity.stop();
    liveActivity = renderLiveActivity(activityEl, {
      text: label || "Working...",
      startedAt,
      active: true,
    });
  };

  const flushRender = (isFinal = false) => {
    const parsed = sanitizeStreamingProposals(rawAccum, PROPOSAL_FENCE_TAG, { isFinal });
    if (parsed.text) {
      renderMarkdown(proseHost, parsed.text);
    } else if (isFinal) {
      proseHost.replaceChildren();
    }
    syncPendingProposalPlaceholder(liveBubble, parsed);
    _advisorScrollCtrl?.scrollToBottom();
    return parsed;
  };

  try {
    const resp = await fetch(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({
        message,
        lesson_id: ctxLesson?.id || null,
        artifact_context: state.artifactContext || "",
        build_artifact: buildArtifact,
        model: "auto",
        active_tab: state.activeTab || "explore",
      }),
    });
    if (!resp.ok || !resp.body) {
      const errData = await resp.json().catch(() => ({}));
      throw new Error(errData.detail || `Guide request failed (${resp.status})`);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() || "";

      for (const line of lines) {
        if (!line.startsWith("data: ")) continue;
        let ev;
        try {
          ev = JSON.parse(line.slice(6));
        } catch {
          continue;
        }
        if (ev.type === "status") {
          const msgTxt = ev.message || (ev.status === "cancelled" ? "Stopped." : "");
          if (msgTxt) {
            liveActivity.stop();
            liveActivity = renderLiveActivity(activityEl, {
              text: msgTxt,
              startedAt,
              active: ev.status !== "cancelled",
            });
          }
        } else if (ev.type === "tool_start" || ev.type === "tool_end" || ev.type === "step") {
          const label = ev.summary || ev.label || ev.step?.label || ev.tool || "Working...";
          if (ev.type !== "tool_start") {
            addToolStep(label);
          } else {
            liveActivity.stop();
            liveActivity = renderLiveActivity(activityEl, {
              text: label,
              startedAt,
              active: true,
            });
          }
        } else if (ev.type === "proposal_building") {
          syncPendingProposalPlaceholder(liveBubble, {
            buildingProposal: Boolean(ev.building),
            pendingCount: ev.count || 1,
            titles: Array.isArray(ev.titles) ? ev.titles : [],
          });
        } else if (ev.type === "proposals") {
          if (Array.isArray(ev.items)) finalProposals = ev.items;
          if (Array.isArray(ev.malformed)) finalMalformed = ev.malformed;
        } else if (ev.type === "text_delta" || ev.type === "delta") {
          if (!rawAccum && !stepsDet.hidden) {
            stepsDet.open = false;
          }
          rawAccum += ev.text || "";
          const now = Date.now();
          if (now - lastRender >= 65) {
            lastRender = now;
            flushRender(false);
          } else if (!pendingRenderTimer) {
            pendingRenderTimer = setTimeout(() => {
              pendingRenderTimer = null;
              lastRender = Date.now();
              flushRender(false);
            }, 65);
          }
        } else if (ev.type === "error") {
          showToast(ev.message || ev.error || "Guide error", { tone: "danger" });
        } else if (ev.type === "done") {
          if (typeof ev.clean_text === "string") finalCleanText = ev.clean_text;
          else if (typeof ev.content === "string") finalCleanText = ev.content;
          if (ev.raw_text) rawAccum = ev.raw_text;
          if (Array.isArray(ev.proposals)) finalProposals = ev.proposals;
          if (Array.isArray(ev.malformed_proposals)) finalMalformed = ev.malformed_proposals;
          if (ev.model) finalModel = String(ev.model);

          if (ctxLesson && Array.isArray(ev.artifacts)) {
            if (state.activeLesson?.id === ctxLesson.id) {
              state.activeLesson.artifacts = ev.artifacts;
              if (ev.artifact_token) state.activeLesson.artifact_token = ev.artifact_token;
              if (ev.artifact_origin) state.activeLesson.artifact_origin = ev.artifact_origin;
              renderLessonArtifacts(state.activeLesson);
            }
            if (state.atlasDetailLesson?.id === ctxLesson.id) {
              state.atlasDetailLesson.artifacts = ev.artifacts;
              if (ev.artifact_token) state.atlasDetailLesson.artifact_token = ev.artifact_token;
              if (ev.artifact_origin) state.atlasDetailLesson.artifact_origin = ev.artifact_origin;
              renderAtlasTopicDetail();
            }
            if (buildArtifact && ev.artifacts.length > 0) {
              const target =
                (state.activeLesson?.id === ctxLesson.id && state.activeLesson) ||
                (state.atlasDetailLesson?.id === ctxLesson.id && state.atlasDetailLesson) ||
                ctxLesson;
              openArtifactDialog(target, ev.artifacts[0]);
            }
          }
        }
      }
    }
  } catch (err) {
    showToast(err.message, { tone: "danger" });
    if (!rawAccum && !finalCleanText) {
      proseHost.textContent = err.message;
    }
  } finally {
    liveActivity.stop();
    if (pendingRenderTimer) clearTimeout(pendingRenderTimer);
    activityEl.remove();
    const parsed = flushRender(true);
    const displayText = finalCleanText || parsed.text;
    if (displayText) {
      renderMarkdown(proseHost, displayText);
    }
    syncPendingProposalPlaceholder(liveBubble, { buildingProposal: false });
    const badBlocks = finalMalformed.length ? finalMalformed : parsed.malformedBlocks;
    appendProposalsCluster(proposalsHost, finalProposals, badBlocks);
    if (!proposalsHost.childElementCount) {
      proposalsHost.remove();
    }
    if (!stepsDet.hidden) {
      stepsDet.open = false;
    }
    liveBubble.append(
      renderTurnFooter({
        text: displayText,
        model: finalModel,
        onRetry: () => sendAdvisorMessage(message, { buildArtifact, lesson: ctxLesson }),
      }),
    );
    _advisorScrollCtrl?.scrollToBottom();
    state.advisorStreaming = false;
    els.advisorSendBtn.disabled = false;
    els.advisorCancelBtn.hidden = true;
  }
}

// ── Event Wiring & Bootstrap ────────────────────────────────────────────────

function wireEvents() {
  [
    els.lightboxDialog,
    els.illustrationDialog,
    els.artifactDialog,
    els.shareDialog,
    els.domainsDialog,
    els.cardEditDialog,
  ].forEach((dlg) => attachBackdropDismiss(dlg));

  _shortcutsCtrl = initShortcutsDialog({
    dialog: els.shortcutsDialog,
    appShell: els.appShell,
    title: "Keyboard Shortcuts",
    shortcuts: [
      { keys: ["Ctrl/⌘", "."], description: "Toggle AI Guide (or press a)" },
      { keys: ["1", "2", "3"], description: "Switch Explore / Review / Atlas" },
      { keys: ["n"], description: "New Topic" },
      { keys: ["Space"], description: "Flip flashcard (Review)" },
      { keys: ["1", "4"], description: "Rate flashcard Again to Easy (Review)" },
      { keys: ["?"], description: "Keyboard shortcuts" },
      { keys: ["Esc"], description: "Close drawer or dialog" },
    ],
  });

  _advisorResizerCtrl = initPaneResizer({
    resizer: els.advisorResizer,
    container: els.workspaceLayout,
    cssVar: "--advisor-width",
    storageKey: STORAGE_KEYS.advisorWidth,
    minPx: 340,
    maxRatio: 0.72,
    minMainPx: 360,
  });

  _advisorDrawerCtrl = initAdvisorDrawer({
    layout: els.workspaceLayout,
    pane: els.advisorPane,
    scrim: els.advisorScrim,
    toggleBtn: els.toggleAdvisorBtn,
    closeBtn: els.chatCloseBtn,
    appShell: els.appShell,
    storageKeyOpen: STORAGE_KEYS.advisorOpen,
    onOpen: () => {
      state.advisorOpen = true;
      els.toggleAdvisorBtn.setAttribute("aria-label", "Close AI Guide");
      ensureAdvisorThreadsLoaded();
      renderAdvisorQuickPrompts();
    },
    onClose: () => {
      state.advisorOpen = false;
      els.toggleAdvisorBtn.setAttribute("aria-label", "Open AI Guide");
    },
  });

  _advisorScrollCtrl = initChatAutoScroll(els.advisorMessages);
  _advisorComposerCtrl = initChatComposer({
    textarea: els.advisorInput,
    form: els.advisorForm,
    onSubmit: (txt) => {
      const clean = String(txt || "").trim();
      if (!clean) return;
      els.advisorInput.value = "";
      _advisorComposerCtrl?.resize();
      sendAdvisorMessage(clean);
    },
  });

  // Shared Suite Menu utilities + shortcuts + logout
  els.suiteMenu?.setUtilities([
    { id: "suite-domains-btn", label: "Manage Domains", icon: "settings", onClick: openDomainsDialog },
    {
      id: "suite-export-btn",
      label: "Export JSON",
      icon: "download",
      onClick: () => {
        window.location.href = "/api/export";
      },
    },
  ]);
  els.suiteMenu?.addEventListener("tb-shortcuts", () => _shortcutsCtrl?.open());
  els.suiteMenu?.addEventListener("tb-logout", async () => {
    flushPendingUndoCommits();
    await purgeOnSignOut({ queue: offlineReviewQueue, dataCachePrefix: "learn-" });
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
    showAuthGate();
  });

  // Dev login
  els.devLoginBtn.addEventListener("click", async () => {
    try {
      await apiJson("/api/auth/dev", { method: "POST" });
      await bootstrapApp();
    } catch (err) {
      els.authError.textContent = err.message;
      els.authError.hidden = false;
    }
  });

  const goNewTopic = () => {
    els.suiteMenu?.close?.();
    switchTab("explore");
    showExploreHome();
    els.customTopicInput.focus();
  };
  els.topbarNewBtn.addEventListener("click", goNewTopic);

  // Tabs (Desktop + Mobile Bottom Nav)
  document.querySelectorAll(".tab-btn, .bottom-nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetTab = btn.dataset.tab;
      if (!targetTab) return;
      if (targetTab === "atlas" && state.activeTab === "atlas" && state.atlasDetailLesson) {
        closeAtlasTopicDetail({ pushHistory: false });
        return;
      }
      switchTab(targetTab);
    });
  });

  // Explore Home events
  els.continueBanner.addEventListener("click", () => {
    if (state.continueLesson?.id) openLesson(state.continueLesson.id);
  });
  els.dueBanner.addEventListener("click", () => switchTab("review"));

  els.customTopicForm.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const val = els.customTopicInput.value.trim();
    if (!val) return;
    els.customTopicInput.value = "";
    startLesson({ topic: val });
  });
  els.surpriseBtn.addEventListener("click", startSurpriseLesson);
  els.shuffleDomainsBtn.addEventListener("click", loadDomains);
  els.manageDomainsBtn.addEventListener("click", openDomainsDialog);
  els.dealRerollBtn.addEventListener("click", () => {
    if (state.activeDeal?.domain) dealForDomain(state.activeDeal.domain);
  });
  els.dealCloseBtn.addEventListener("click", () => {
    els.topicDealPanel.hidden = true;
    state.activeDeal = null;
  });

  // Lesson Reader events
  els.backToExploreBtn.addEventListener("click", () => showExploreHome());
  els.lessonDeleteBtn.addEventListener("click", async () => {
    const lsn = state.activeLesson;
    if (!lsn) return;
    const ok = await openConfirmDialog({
      title: "Delete lesson?",
      message: `Remove “${lsn.title}” and its cached media? Flashcards you saved will remain in your Review deck.`,
      confirmLabel: "Delete",
    });
    if (!ok) return;
    try {
      await apiJson(`/api/lessons/${encodeURIComponent(lsn.id)}`, { method: "DELETE" });
      if (state.continueLesson?.id === lsn.id) state.continueLesson = null;
      showExploreHome();
      showToast("Lesson deleted.", { durationMs: 2500 });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  els.deepenLessonBtn.addEventListener("click", async () => {
    const lsn = state.activeLesson;
    if (!lsn) return;
    els.deepenLessonBtn.disabled = true;
    setTileLabel(els.deepenLessonBtn, "Adding depth...");
    try {
      const res = await apiJson(`/api/lessons/${encodeURIComponent(lsn.id)}/deepen`, {
        method: "POST",
        body: {},
      });
      state.activeLesson = res.lesson;
      renderActiveLesson();
      showToast("Added deeper sections.", { tone: "ok", durationMs: 2500 });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    } finally {
      els.deepenLessonBtn.disabled = false;
      setTileLabel(els.deepenLessonBtn, "Go Deeper");
    }
  });

  els.genIllustrationBtn.addEventListener("click", () => {
    const lsn = state.activeLesson;
    if (!lsn) return;
    openIllustrationDialog({ lesson: lsn });
  });

  els.buildArtifactBtn.addEventListener("click", () => {
    const lsn = state.activeLesson;
    if (!lsn) return;
    sendAdvisorMessage(
      `Build a clean, interactive HTML visual/explorer for “${lsn.title}” that makes its key mechanism intuitive on both phone and desktop.`,
      { buildArtifact: true },
    );
  });

  els.finishLessonBtn.addEventListener("click", async () => {
    const lsn = state.activeLesson;
    if (!lsn) return;
    const nextStatus = lsn.status === "completed" ? "reading" : "completed";
    try {
      const res = await apiJson(`/api/lessons/${encodeURIComponent(lsn.id)}`, {
        method: "PATCH",
        body: { status: nextStatus },
      });
      state.activeLesson = res.lesson;
      if (nextStatus === "completed" && state.continueLesson?.id === lsn.id) {
        state.continueLesson = null;
      }
      renderActiveLesson();
      showToast(nextStatus === "completed" ? "Marked finished in Atlas." : "Reopened as in-progress.", {
        tone: "ok",
        durationMs: 2200,
      });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  els.startQuizBtn.addEventListener("click", () => startLessonQuiz({ forceNew: false }));
  els.genCardsBtn.addEventListener("click", generateLessonCardsPanel);
  els.lessonRecsBtn.addEventListener("click", () => toggleOrLoadLessonRecs({ forceRefresh: false }));

  // Review Tab events
  els.reviewDeckToggleBtn.addEventListener("click", () => {
    setReviewSubView(state.reviewView === "browse" ? "session" : "browse");
  });
  els.flashcardSurface.addEventListener("click", (ev) => {
    if (ev.target.closest("button, a")) return;
    flipFlashcard();
  });
  els.flashcardSurface.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      flipFlashcard();
    }
  });
  els.revealAnswerBtn.addEventListener("click", flipFlashcard);
  els.flashcardHintBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    els.flashcardHintBtn.hidden = true;
    els.flashcardHintText.hidden = false;
  });
  els.flashcardReopenLessonBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const card = state.reviewQueue[state.reviewIndex];
    if (card?.lesson_id) openLesson(card.lesson_id);
  });
  els.flashcardEditBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const card = state.reviewQueue[state.reviewIndex];
    if (card) openCardEditDialog(card);
  });
  els.reviewGradeDock.querySelectorAll("[data-grade]").forEach((btn) => {
    btn.addEventListener("click", () => gradeCurrentCard(Number(btn.dataset.grade)));
  });
  els.practiceUpcomingBtn.addEventListener("click", () => loadReviewData({ includeUpcoming: true }));
  els.reviewGoExploreBtn.addEventListener("click", () => switchTab("explore"));
  els.addManualCardBtn.addEventListener("click", () => openCardEditDialog(null));
  els.cardSearchInput.addEventListener("input", renderDeckBrowser);
  els.offlineSyncBtn.addEventListener("click", () => syncPendingOfflineReviews({ quiet: false }));

  // Card Edit Dialog — Shared [ 🤖 Autofill | Manual ] Controller
  _cardAutofillCtrl = attachAutofillPane(els.cardEditDialog, {
    endpoint: "/api/cards/draft",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const fd = new FormData();
      if (text) fd.append("text", text);
      if (file) fd.append("file", file, file.name || "pasted-media");
      return {
        method: "POST",
        credentials: "same-origin",
        body: fd,
        signal,
      };
    },
    onExtracted: (data) => {
      const draft = data?.draft || {};
      els.cardFrontInput.value = draft.front || "";
      els.cardBackInput.value = draft.back || "";
      els.cardHintInput.value = draft.hint || "";
      return [els.cardFrontInput, els.cardBackInput, els.cardHintInput].filter(
        (el) => el && el.value.trim().length > 0,
      );
    },
  });

  els.cardAutofillDropzone.addEventListener("click", (ev) => {
    if (ev.target.closest("button, input")) return;
    els.cardAutofillFile.click();
  });
  els.cardAutofillText.addEventListener("keydown", (ev) => {
    if (ev.isComposing || ev.keyCode === 229) return;
    if ((ev.metaKey || ev.ctrlKey) && ev.key === "Enter") {
      ev.preventDefault();
      runCardAutofill();
    }
  });
  els.cardEditForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (!els.cardAutofillPane.hidden) {
      runCardAutofill();
      return;
    }
    const front = els.cardFrontInput.value.trim();
    const back = els.cardBackInput.value.trim();
    const hint = els.cardHintInput.value.trim();
    if (!front || !back) return;
    try {
      if (state.editingCardId) {
        await apiJson(`/api/cards/${encodeURIComponent(state.editingCardId)}`, {
          method: "PATCH",
          body: { front, back, hint },
        });
      } else {
        await apiJson("/api/cards", {
          method: "POST",
          body: { front, back, hint },
        });
      }
      closeDialog(els.cardEditDialog, "ok");
      await loadReviewData();
      showToast("Flashcard saved.", { tone: "ok", durationMs: 2200 });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  // Atlas Tab events
  els.atlasShelfToggleBtn.addEventListener("click", () => {
    setAtlasSubView(state.atlasView === "shelf" ? "trails" : "shelf");
  });
  els.atlasSearchInput.addEventListener("input", () => {
    state.atlasPageLimit = 40;
    renderAtlasTopicsList();
  });
  els.shelfKindFilters.querySelectorAll("[data-shelf-kind]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.shelfKindFilter = btn.dataset.shelfKind || "";
      els.shelfKindFilters.querySelectorAll(".tb-chip").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      renderShelfList();
    });
  });
  els.shelfStatusFilters.querySelectorAll("[data-shelf-status]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.shelfStatusFilter = btn.dataset.shelfStatus || "";
      els.shelfStatusFilters.querySelectorAll(".tb-chip").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      renderShelfList();
    });
  });

  // Domains Dialog
  els.addDomainForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const name = els.newDomainName.value.trim();
    if (!name) return;
    const key = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
    if (!key) return;
    const existing = Array.isArray(state.preferences.custom_domains)
      ? state.preferences.custom_domains.slice()
      : [];
    if (!existing.some((d) => d.key === key)) {
      existing.push({ key, name, blurb: "Custom domain" });
    }
    const pinned = Array.from(new Set([...(state.preferences.pinned_domains || []), key]));
    els.newDomainName.value = "";
    await saveDomainPrefs({ custom_domains: existing, pinned_domains: pinned });
  });

  // Lightbox, Illustration & Artifact Dialogs
  els.lightboxReplaceBtn.addEventListener("click", () => {
    const media = state.activeLightboxMedia;
    const lsn = state.activeLightboxLesson || state.activeLesson;
    if (!media || !lsn) return;
    closeDialog(els.lightboxDialog, "replace");
    openIllustrationDialog({ lesson: lsn, replaceMedia: media });
  });
  els.lightboxDeleteBtn.addEventListener("click", async () => {
    const media = state.activeLightboxMedia;
    const lsn = state.activeLightboxLesson || state.activeLesson;
    if (!media || !lsn) return;
    const ok = await openConfirmDialog({
      title: "Delete illustration?",
      message: "Remove this illustration from the lesson?",
      confirmLabel: "Delete",
    });
    if (!ok) return;
    els.lightboxDeleteBtn.disabled = true;
    try {
      const res = await apiJson(
        `/api/lessons/${encodeURIComponent(lsn.id)}/media/${encodeURIComponent(media.id)}`,
        { method: "DELETE" },
      );
      lsn.media = Array.isArray(res.all_media)
        ? res.all_media
        : (lsn.media || []).filter((item) => item.id !== media.id);
      renderLessonMediaStrip(lsn);
      scheduleScrollJumpSync();
      closeDialog(els.lightboxDialog, "delete");
      showToast("Removed illustration.", { durationMs: 2200 });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    } finally {
      els.lightboxDeleteBtn.disabled = false;
    }
  });

  els.illustrationStyleChips.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-style]");
    if (!btn) return;
    setIllustrationStyle(btn.dataset.style);
  });
  els.illustrationSectionSelect.addEventListener("change", syncIllustrationModalUi);
  els.illustrationReplaceCheck.addEventListener("change", syncIllustrationModalUi);
  els.illustrationForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const ctx = state.illustrationContext;
    if (!ctx?.lesson) return;
    const lsn = ctx.lesson;
    const replacing = !els.illustrationReplaceWrap.hidden && els.illustrationReplaceCheck.checked;
    const replaceMediaId = replacing ? els.illustrationReplaceSelect.value || "" : "";

    els.illustrationSubmitBtn.disabled = true;
    setTileLabel(els.illustrationSubmitBtn, replacing ? "Replacing..." : "Generating...");
    try {
      const res = await apiJson(`/api/lessons/${encodeURIComponent(lsn.id)}/media/generate`, {
        method: "POST",
        body: {
          style: ctx.style || "diagram",
          section_id: els.illustrationSectionSelect.value || "",
          prompt_hint: els.illustrationPromptInput.value.trim(),
          replace_media_id: replaceMediaId,
        },
      });
      lsn.media = Array.isArray(res.all_media)
        ? res.all_media
        : [...(lsn.media || []), res.media];
      renderLessonMediaStrip(lsn);
      scheduleScrollJumpSync();
      closeDialog(els.illustrationDialog, "ok");
      if (!els.lessonMediaStrip.hidden) {
        scrollIntoViewSafe(els.lessonMediaStrip, { block: "nearest" });
      }
      showToast(replaceMediaId ? "Replaced illustration." : "Generated illustration.", {
        tone: "ok",
        durationMs: 2500,
      });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    } finally {
      els.illustrationSubmitBtn.disabled = false;
      syncIllustrationModalUi();
    }
  });
  els.artifactDialog.addEventListener("close", () => {
    els.artifactFrame.src = "about:blank";
  });
  els.topbarShareBtn.addEventListener("click", () => {
    if (state.activeLesson) openShareDialog({ lesson: state.activeLesson });
  });
  els.artifactShareBtn.addEventListener("click", () => {
    const lsn = state.activeArtifactLesson || state.activeLesson;
    if (lsn && state.activeArtifact) {
      openShareDialog({ lesson: lsn, artifact: state.activeArtifact });
    }
  });
  els.shareCopyBtn.addEventListener("click", async () => {
    const url = els.shareLinkInput.value.trim();
    if (!url) return;
    const ok = await copyShareUrlText(url);
    showToast(ok ? "Share link copied." : "Select the link to copy.", { durationMs: 2200 });
  });
  els.shareForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const ctx = state.shareContext;
    if (!ctx?.lesson) return;
    const recipients = Array.from(state.shareSelectedEmails);
    const note = els.shareNoteInput.value.trim();
    const includeTrail = !els.shareIncludeTrailWrap.hidden && els.shareIncludeTrail.checked;

    els.shareSubmitBtn.disabled = true;
    setTileLabel(els.shareSubmitBtn, recipients.length ? "Sending..." : "Creating link...");
    try {
      const res = await apiJson(`/api/lessons/${encodeURIComponent(ctx.lesson.id)}/share`, {
        method: "POST",
        body: {
          recipient_emails: recipients,
          note,
          include_trail: includeTrail,
          target_artifact_slug: ctx.artifact?.slug || "",
        },
      });
      const share = res.share;
      const shareUrl = `${window.location.origin}/#share=${encodeURIComponent(share.id)}`;
      els.shareLinkInput.value = shareUrl;
      els.shareLinkBox.hidden = false;

      const copied = await copyShareUrlText(shareUrl);
      if (recipients.length > 0) {
        const names = recipients.map((em) => {
          const hit = (state.shareRecipients || []).find((r) => r.email === em);
          return hit ? hit.name : em;
        });
        const who = names.length <= 2 ? names.join(" & ") : `${names.length} family members`;
        showToast(copied ? `Shared with ${who} — link also copied.` : `Shared with ${who}.`, {
          tone: "ok",
          durationMs: 3000,
        });
      } else {
        showToast(copied ? "Share link copied." : "Share link ready.", { tone: "ok", durationMs: 2500 });
      }
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    } finally {
      els.shareSubmitBtn.disabled = false;
      updateShareSubmitLabel();
    }
  });
  els.artifactAskForm.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const q = els.artifactAskInput.value.trim();
    if (!q) {
      els.artifactAskInput.focus();
      return;
    }
    const artLesson = state.activeArtifactLesson || getContextLesson();
    els.artifactAskInput.value = "";
    els.artifactFrame.src = "about:blank";
    if (els.artifactDialog.open) closeDialog(els.artifactDialog, "cancel");
    sendAdvisorMessage(q, { lesson: artLesson });
  });
  els.artifactDeleteBtn.addEventListener("click", async () => {
    const lsn = state.activeArtifactLesson || state.activeLesson;
    const art = state.activeArtifact;
    if (!lsn || !art) return;
    closeDialog(els.artifactDialog, "cancel");
    const ok = await openConfirmDialog({
      title: "Delete interactive visual?",
      message: `Remove “${art.title}” from this lesson?`,
      confirmLabel: "Delete",
    });
    if (!ok) return;
    try {
      const res = await apiJson(
        `/api/lessons/${encodeURIComponent(lsn.id)}/artifacts/${encodeURIComponent(art.slug)}`,
        { method: "DELETE" },
      );
      lsn.artifacts = res.artifacts || [];
      if (state.activeLesson?.id === lsn.id) {
        state.activeLesson.artifacts = lsn.artifacts;
        renderLessonArtifacts(state.activeLesson);
      }
      if (state.atlasDetailLesson?.id === lsn.id) {
        state.atlasDetailLesson.artifacts = lsn.artifacts;
        renderAtlasTopicDetail();
      }
      showToast("Interactive visual deleted.", { durationMs: 2400 });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  // AI Guide Thread Management
  els.advisorCancelBtn.addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    await apiJson(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/cancel`, {
      method: "POST",
    }).catch(() => {});
  });
  els.chatResetBtn.addEventListener("click", async () => {
    try {
      const ctxLesson = getContextLesson();
      const created = await apiJson("/api/advisor/threads", {
        method: "POST",
        body: {
          lesson_id: ctxLesson?.id || null,
          title: ctxLesson ? ctxLesson.title : "Guide",
        },
      });
      state.advisorThreads.unshift(created.thread);
      state.activeThreadId = created.thread.id;
      renderAdvisorThreadSelect();
      await loadActiveAdvisorThread(ctxLesson);
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });
  els.chatThreadSelect.addEventListener("change", () => {
    state.activeThreadId = els.chatThreadSelect.value;
    loadActiveAdvisorThread();
  });
  els.chatDeleteThreadBtn.addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    await apiJson(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}`, {
      method: "DELETE",
    }).catch(() => {});
    state.advisorThreads = state.advisorThreads.filter((t) => t.id !== state.activeThreadId);
    state.activeThreadId = state.advisorThreads[0]?.id || null;
    await ensureAdvisorThreadsLoaded();
  });

  // postMessage bridge from isolated interactive HTML artifacts
  function isTrustedArtifactMessage(ev) {
    const frame = els.artifactFrame;
    if (!frame?.contentWindow || ev.source !== frame.contentWindow) return false;
    const sandbox = frame.getAttribute("sandbox");
    const isOpaqueSandboxed =
      sandbox !== null &&
      sandbox !== undefined &&
      !sandbox.toLowerCase().split(/\s+/).includes("allow-same-origin");
    if (ev.origin === "null") {
      return isOpaqueSandboxed;
    }
    const rawExpected = String(
      state.activeArtifactLesson?.artifact_origin || state.artifactOrigin || "",
    ).trim();
    if (!rawExpected) return false;
    try {
      const expectedOrigin = new URL(rawExpected, window.location.origin).origin;
      if (!expectedOrigin || expectedOrigin === "null") return false;
      if ("Origin" in globalThis) {
        let senderOrigin;
        try {
          senderOrigin = Origin.from(ev);
        } catch {
          senderOrigin = Origin.from(ev.origin);
        }
        return senderOrigin.isSameOrigin(Origin.from(expectedOrigin));
      }
      const senderUrl = new URL(ev.origin);
      return senderUrl.origin !== "null" && senderUrl.origin === expectedOrigin;
    } catch {
      return false;
    }
  }

  window.addEventListener("message", (ev) => {
    if (!isTrustedArtifactMessage(ev)) return;
    const data = ev.data;
    if (!data || typeof data !== "object") return;
    if (data.type === "learn:context" && typeof data.summary === "string") {
      state.artifactContext = data.summary.slice(0, 400);
    } else if (data.type === "learn:prompt" && typeof data.prompt === "string") {
      const artLesson = state.activeArtifactLesson || getContextLesson();
      if (els.artifactDialog.open) closeDialog(els.artifactDialog, "cancel");
      sendAdvisorMessage(data.prompt, { lesson: artLesson });
    }
  });

  // App-specific keyboard shortcuts (Advisor & `?` shortcuts handled by shared controllers)
  document.addEventListener("keydown", (ev) => {
    if (els.appShell.hidden) return;
    const active = document.activeElement;
    const inEditable =
      active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA" || active.tagName === "SELECT" || active.isContentEditable);
    if (document.querySelector("dialog:modal")) return;
    if (inEditable || ev.metaKey || ev.ctrlKey || ev.altKey) return;

    if (ev.key === "n") {
      ev.preventDefault();
      goNewTopic();
    } else if (state.activeTab === "review" && state.reviewView === "session" && state.reviewQueue[state.reviewIndex]) {
      if (ev.key === " ") {
        ev.preventDefault();
        flipFlashcard();
      } else if (state.reviewFlipped && ["1", "2", "3", "4"].includes(ev.key)) {
        ev.preventDefault();
        gradeCurrentCard(Number(ev.key));
      }
    } else if (ev.key === "1") {
      switchTab("explore");
    } else if (ev.key === "2") {
      switchTab("review");
    } else if (ev.key === "3") {
      switchTab("atlas");
    }
  });

  window.addEventListener("popstate", () => {
    if (!els.appShell.hidden) applyHashState({ resetDefaults: true });
  });
  window.addEventListener("hashchange", () => {
    if (!els.appShell.hidden) applyHashState({ resetDefaults: true });
  });
  window.addEventListener("online", () => syncPendingOfflineReviews({ quiet: false }));

  // Floating Scroll Top / Bottom Carets
  if (els.scrollJumpControls && els.scrollTopBtn && els.scrollBottomBtn) {
    els.scrollTopBtn.addEventListener("click", () => {
      if (els.scrollTopBtn.getAttribute("aria-disabled") === "true") return;
      els.workspaceMain.scrollTo({ top: 0, behavior: preferredScrollBehavior() });
      scheduleScrollJumpSync();
    });
    els.scrollBottomBtn.addEventListener("click", () => {
      if (els.scrollBottomBtn.getAttribute("aria-disabled") === "true") return;
      if (closeOpenQuizIfAny()) {
        syncScrollJumpControls();
      }
      els.workspaceMain.scrollTo({
        top: els.workspaceMain.scrollHeight,
        behavior: preferredScrollBehavior(),
      });
      scheduleScrollJumpSync();
    });
    els.scrollJumpControls.addEventListener("focusout", (ev) => {
      if (!ev.relatedTarget && els.scrollJumpControls.dataset.visible !== "true") {
        els.workspaceMain.focus({ preventScroll: true });
      }
    });
    els.workspaceMain.addEventListener("scroll", scheduleScrollJumpSync, { passive: true });
    els.workspaceMain.addEventListener("scrollend", scheduleScrollJumpSync, { passive: true });
    window.addEventListener("resize", scheduleScrollJumpSync, { passive: true });
    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(scheduleScrollJumpSync);
      [els.workspaceMain, els.panelExplore, els.panelReview, els.panelAtlas].forEach((node) => {
        if (node) ro.observe(node);
      });
    }
  }
}

async function bootstrapApp() {
  try {
    const pubResp = await fetch("/api/public-config", { credentials: "same-origin", cache: "no-store" });
    if (pubResp.ok) {
      const pub = await pubResp.json().catch(() => ({}));
      state.googleClientId = pub.google_oauth_client_id || "";
      state.devBypassEnabled = Boolean(pub.dev_bypass_enabled);
      state.artifactOrigin = pub.artifact_origin || "";
      state.youtubeEnabled = Boolean(pub.youtube_enabled);
    }
  } catch {
    // proceed to bootstrap probe
  }

  const boot = await fetchBootstrap({ urls: ["/api/bootstrap", "/api/me", "/api/auth/me"] });
  if (boot.status === 0 && boot.error) {
    showAuthGate("Could not reach server.");
    return;
  }
  if (!boot.authenticated) {
    showAuthGate();
    return;
  }

  const raw = boot.raw || {};
  state.googleClientId = raw.google_oauth_client_id || state.googleClientId;
  state.devBypassEnabled = Boolean(raw.dev_bypass_enabled ?? state.devBypassEnabled);
  state.artifactOrigin = raw.artifact_origin || state.artifactOrigin;
  state.youtubeEnabled = Boolean(raw.youtube_enabled ?? state.youtubeEnabled);
  state.user = boot.user;
  offlineReviewQueue.setUserScope(state.user?.id);
  await offlineReviewQueue.claimUnowned(state.user.email);
  state.suite = boot.suite || null;
  state.preferences = raw.preferences || state.preferences;
  state.continueLesson = raw.continue_lesson || null;
  state.dueCount = raw.due_count || 0;
  state.totalCards = raw.total_cards || 0;

  els.authView.hidden = true;
  els.appShell.hidden = false;

  renderSuiteSwitcher();
  updateDueBadges();

  // Desktop remembers advisor open state; mobile defaults closed
  const isDesktop = window.matchMedia("(min-width: 961px)").matches;
  const savedOpen = (() => {
    try {
      return localStorage.getItem(STORAGE_KEYS.advisorOpen) === "1";
    } catch {
      return false;
    }
  })();
  setAdvisorOpen(isDesktop && savedOpen);

  await Promise.all([loadDomains(), loadSharedInbox()]);
  await syncPendingOfflineReviews({ quiet: true });
  await applyHashState({ resetDefaults: false });
  scheduleScrollJumpSync();
}

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

wireEvents();
bootstrapApp();
