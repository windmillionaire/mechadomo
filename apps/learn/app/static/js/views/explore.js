/* Learn — Explore Home, Topic Suggestions, Shared Inbox & Active Lesson Reader */

import {
  createCardActions,
  disableAutofill,
  focusIfFinePointer,
  openRememberDialog,
  printSection,
  scrollIntoViewSafe,
  showToast,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  els,
  makeUiIcon,
  openConfirmDialog,
  renderFinishButton,
  renderInlineMarkdown,
  renderMarkdown,
  renderSafeSvg,
  safeExternalUrl,
  setTileLabel,
} from "../dom.js";
import { openArtifactDialog, openIllustrationDialog, openLightbox } from "../modals/media_artifact.js";
import { openDomainsDialog, openShareDialog } from "../modals/share_domains.js";
import {
  scheduleScrollJumpSync,
  switchTab,
  syncNavTabHighlight,
  syncTopbarShareVisibility,
  updateDueBadges,
  updateHash,
} from "../nav.js";
import { appHooks, state } from "../state.js";
import {
  generateLessonCardsPanel,
  renderQuizPanel,
  startLessonQuiz,
} from "./lesson_panels.js";
import {
  renderRecommendationsInto,
  syncLessonActionTilesExpanded,
  toggleOrLoadLessonRecs,
} from "./recommendations.js";

// ── Explore Home & Shared Inbox ─────────────────────────────────────────────

export function renderHomeQuickBanners() {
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
        visTag.textContent = item.target_artifact_title
          ? `Visual: ${item.target_artifact_title}`
          : "Interactive visual";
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

  if (state.memoryEnabled && state.dueCount > 0 && showHome) {
    els.dueBanner.hidden = false;
    els.dueBannerText.textContent = `${state.dueCount} flashcard${state.dueCount === 1 ? "" : "s"} due in Memory`;
  } else {
    els.dueBanner.hidden = true;
  }
}

export async function loadSharedInbox() {
  try {
    const data = await apiJson("/api/shares/inbox");
    state.sharedInbox = data.shares || [];
    renderHomeQuickBanners();
  } catch {
    // non-fatal
  }
}

let _sectionHighlightTimer = 0;

function highlightAndScrollToSection(sectionId) {
  if (!sectionId) return;
  const secEl = els.lessonSections.querySelector(`[data-section-id="${CSS.escape(sectionId)}"]`);
  if (!secEl) return;
  els.lessonSections
    .querySelectorAll(".lesson-section-card.is-section-highlight")
    .forEach((node) => node.classList.remove("is-section-highlight"));
  secEl.classList.add("is-section-highlight");
  scrollIntoViewSafe(secEl, { block: "start" });
  if (_sectionHighlightTimer) clearTimeout(_sectionHighlightTimer);
  _sectionHighlightTimer = window.setTimeout(() => {
    secEl.classList.remove("is-section-highlight");
    _sectionHighlightTimer = 0;
  }, 2400);
}

function formatCueDueSummary(card) {
  if (card.suspended) return "Paused";
  const stateLabel = card.state
    ? card.state.charAt(0).toUpperCase() + card.state.slice(1)
    : "New";
  let duePart = "Due now";
  if (card.due_at) {
    const dueMs = Date.parse(card.due_at);
    if (!Number.isNaN(dueMs)) {
      const diffMs = dueMs - Date.now();
      if (diffMs > 3600_000) {
        const days = Math.max(1, Math.round(diffMs / 86_400_000));
        duePart = diffMs < 86_400_000 ? "Due later today" : `Due in ${days}d`;
      }
    }
  }
  const bits = [`FSRS: ${stateLabel}`, duePart];
  if (card.media_url) bits.push("Attached image");
  else if (card.svg_markup) bits.push("Attached diagram");
  return bits.join(" · ");
}

function syncLessonCuesBadgeExpanded() {
  if (!els.lessonCuesBadge || !els.lessonSavedCuesPanel) return;
  const det = els.lessonSavedCuesPanel.querySelector(":scope > details.lesson-saved-cues-details");
  els.lessonCuesBadge.setAttribute("aria-expanded", String(Boolean(det?.open)));
}

function updateLessonCuesBadge(lsn) {
  const count = (lsn?.cards || []).length;
  if (count > 0) {
    const span = document.createElement("span");
    span.textContent = `${count} saved ${count === 1 ? "cue" : "cues"}`;
    els.lessonCuesBadge.replaceChildren(span);
    els.lessonCuesBadge.hidden = false;
    syncLessonCuesBadgeExpanded();
  } else {
    els.lessonCuesBadge.hidden = true;
    els.lessonCuesBadge.replaceChildren();
    els.lessonCuesBadge.setAttribute("aria-expanded", "false");
  }
}

function buildCueCardElement(card, { sectionHeading = "" } = {}) {
  const item = document.createElement("div");
  item.className = "cue-card";

  const head = document.createElement("div");
  head.className = "cue-card-head";

  const qWrap = document.createElement("div");
  qWrap.className = "cue-q-wrap";
  if (sectionHeading) {
    const secBadge = document.createElement("span");
    secBadge.className = "badge cue-section-badge";
    secBadge.textContent = sectionHeading;
    qWrap.append(secBadge);
  }
  const qEl = document.createElement("div");
  qEl.className = "cue-q";
  renderInlineMarkdown(qEl, card.front || "");
  qWrap.append(qEl);

  const headActions = document.createElement("div");
  headActions.className = "cue-card-actions no-print";

  const revealBtn = document.createElement("button");
  revealBtn.type = "button";
  revealBtn.className = "btn btn-secondary btn-sm";
  revealBtn.setAttribute("aria-expanded", "false");
  const revealSpan = document.createElement("span");
  revealSpan.textContent = "Reveal";
  revealBtn.append(revealSpan);

  const memOrigin = state.memoryOrigin || card.memory_origin || "";
  if (memOrigin && card.id) {
    const openMemLink = document.createElement("a");
    openMemLink.className = "btn btn-ghost btn-sm";
    openMemLink.href = `${memOrigin}/#tab=decks&card=${encodeURIComponent(card.id)}`;
    openMemLink.target = "_blank";
    openMemLink.rel = "noopener noreferrer";
    const openSpan = document.createElement("span");
    openSpan.textContent = "Open in Memory";
    openMemLink.append(openSpan, makeUiIcon("external"));
    headActions.append(revealBtn, openMemLink);
  } else {
    headActions.append(revealBtn);
  }
  head.append(qWrap, headActions);

  const ansEl = document.createElement("div");
  ansEl.className = "cue-a prose";
  ansEl.hidden = true;
  renderMarkdown(ansEl, card.back || "");
  if (card.hint) {
    const hintLine = document.createElement("div");
    hintLine.className = "cue-hint muted tiny";
    const strong = document.createElement("strong");
    strong.textContent = "Hint: ";
    const hVal = document.createElement("span");
    renderInlineMarkdown(hVal, card.hint);
    hintLine.append(strong, hVal);
    ansEl.append(hintLine);
  }

  revealBtn.addEventListener("click", () => {
    const show = ansEl.hidden;
    ansEl.hidden = !show;
    revealBtn.setAttribute("aria-expanded", String(show));
    revealSpan.textContent = show ? "Hide" : "Reveal";
    scheduleScrollJumpSync();
  });

  const meta = document.createElement("div");
  meta.className = "cue-meta num";
  meta.textContent = formatCueDueSummary(card);

  item.append(head, ansEl, meta);
  return item;
}

function renderLessonSavedCuesPanel(lsn, { autoOpen = false } = {}) {
  const host = els.lessonSavedCuesPanel;
  if (!host) return;
  const cards = lsn?.cards || [];
  const existingDet = host.querySelector(":scope > details.lesson-saved-cues-details");
  const keepOpen = autoOpen || Boolean(existingDet?.open);
  host.replaceChildren();
  if (!cards.length) {
    host.hidden = true;
    syncLessonCuesBadgeExpanded();
    return;
  }
  host.hidden = false;

  const sectionHeadings = new Map(
    (lsn?.sections || []).map((s) => [String(s.id || ""), String(s.heading || "")]),
  );

  const details = document.createElement("details");
  details.className = "tb-disclosure lesson-saved-cues-details";
  details.open = keepOpen;

  const summary = document.createElement("summary");
  summary.className = "lesson-saved-cues-summary";
  const left = document.createElement("span");
  left.className = "section-cue-summary-left";
  left.append(makeUiIcon("chevron-right", "section-cue-chevron"));
  const label = document.createElement("span");
  label.textContent = "Saved Cues";
  const countBadge = document.createElement("span");
  countBadge.className = "badge num";
  countBadge.textContent = String(cards.length);
  left.append(label, countBadge);

  const toggleLbl = document.createElement("span");
  toggleLbl.className = "quiz-summary-toggle";
  summary.append(left, toggleLbl);
  details.append(summary);

  const list = document.createElement("div");
  list.className = "section-cue-list";
  for (const card of cards) {
    const secHeading = card.section_id ? sectionHeadings.get(String(card.section_id)) || "" : "";
    list.append(buildCueCardElement(card, { sectionHeading: secHeading }));
  }

  details.append(list);
  details.addEventListener("toggle", () => {
    syncLessonCuesBadgeExpanded();
    scheduleScrollJumpSync();
  });
  host.append(details);
  syncLessonCuesBadgeExpanded();
}

function renderSectionCueStrip(cueHost, lsn, sec, { autoOpen = false } = {}) {
  const cards = (lsn?.cards || []).filter((c) => c.section_id === sec.id);
  const existingDet = cueHost.querySelector(":scope > details.section-cue-strip");
  const keepOpen = autoOpen || Boolean(existingDet?.open);
  cueHost.replaceChildren();
  if (!cards.length) {
    cueHost.hidden = true;
    return;
  }
  cueHost.hidden = false;

  const details = document.createElement("details");
  details.className = "tb-disclosure section-cue-strip";
  details.open = keepOpen;

  const summary = document.createElement("summary");
  summary.className = "section-cue-summary";
  const left = document.createElement("span");
  left.className = "section-cue-summary-left";
  left.append(makeUiIcon("chevron-right", "section-cue-chevron"));
  const label = document.createElement("span");
  label.textContent = `${cards.length} saved ${cards.length === 1 ? "cue" : "cues"} in this section`;
  left.append(label);

  const hintBadge = document.createElement("span");
  hintBadge.className = "badge";
  hintBadge.textContent = "Self-check";
  summary.append(left, hintBadge);
  details.append(summary);

  const list = document.createElement("div");
  list.className = "section-cue-list";
  for (const card of cards) {
    list.append(buildCueCardElement(card));
  }

  details.append(list);
  details.addEventListener("toggle", () => scheduleScrollJumpSync());
  cueHost.append(details);
}

export function refreshActiveLessonCues({ openSectionId = "", openLessonCues = false } = {}) {
  const lsn = state.activeLesson;
  if (!lsn || els.lessonReader.hidden) return;
  renderLessonSavedCuesPanel(lsn, { autoOpen: openLessonCues });
  updateLessonCuesBadge(lsn);
  for (const sec of lsn.sections || []) {
    const host = els.lessonSections.querySelector(
      `.section-cue-host[data-section-id="${CSS.escape(sec.id)}"]`,
    );
    if (host) {
      renderSectionCueStrip(host, lsn, sec, { autoOpen: openSectionId === sec.id });
    }
  }
  scheduleScrollJumpSync();
}

export async function openSharedTopic(shareId) {
  state.lessonReturnTab = "";
  await switchTab("explore", { skipHash: true });
  setLessonLoading("Opening shared topic...", "Copying topic and visuals into your Atlas.");
  try {
    const data = await apiJson(`/api/shares/${encodeURIComponent(shareId)}/open`, {
      method: "POST",
    });
    state.activeLesson = data.lesson;
    state.lessonReturnTab = "";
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
      highlightAndScrollToSection(data.target_section_id);
    }
    if (!data.is_owner && !data.reused) {
      const from = data.shared_by_name ? ` from ${data.shared_by_name}` : "";
      showToast(`Added shared topic${from} to your Atlas.`, { durationMs: 3000 });
    }
  } catch (err) {
    showExploreHome({ pushHistory: false });
    updateHash({ push: false });
    showToast(err.message, { tone: "danger" });
  }
}

export function showExploreHome({ skipHash = false, pushHistory = true } = {}) {
  const hadLesson = Boolean(state.activeLesson);
  state.activeLesson = null;
  state.lessonReturnTab = "";
  els.lessonLoading.hidden = true;
  els.lessonReader.hidden = true;
  els.exploreHome.hidden = false;
  syncNavTabHighlight();
  syncTopbarShareVisibility();
  renderHomeQuickBanners();
  appHooks.syncAdvisorContext();
  if (!skipHash) updateHash({ push: pushHistory && hadLesson });
  scheduleScrollJumpSync();
}

export async function loadDomains() {
  try {
    const data = await apiJson("/api/domains?count=8");
    state.domainsFeatured = data.featured || [];
    state.domainsAll = data.all || [];
    if (data.preferences) {
      state.preferences = data.preferences;
    }
    renderDomainsGrid();
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

export function renderDomainsGrid() {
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

export async function dealForDomain(domain) {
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

export function renderTopicDeal() {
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

export function setLessonLoading(titleText, subText = "Assembling sections and reference visuals.") {
  els.exploreHome.hidden = true;
  els.lessonReader.hidden = true;
  els.lessonLoading.hidden = false;
  els.lessonLoadingTitle.textContent = titleText;
  els.lessonLoadingSub.textContent = subText;
  els.workspaceMain.scrollTo({ top: 0, behavior: "smooth" });
}

export async function startLesson({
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

  state.lessonReturnTab = "";
  await switchTab("explore", { skipHash: true });
  setLessonLoading(`Opening “${cleanTopic}”...`, "Preparing your lesson...");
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
    state.lessonReturnTab = "";
    if (data.lesson.status === "reading") {
      state.continueLesson = data.lesson;
    }
    els.topicDealPanel.hidden = true;
    renderActiveLesson();
    updateHash({ push: true });
  } catch (err) {
    showExploreHome({ pushHistory: false });
    showToast(err.message, { tone: "danger" });
  }
}

export async function startSurpriseLesson() {
  state.lessonReturnTab = "";
  await switchTab("explore", { skipHash: true });
  setLessonLoading("Choosing a topic...", "Picking a new topic and preparing your lesson.");
  try {
    const data = await apiJson("/api/surprise", {
      method: "POST",
      body: {},
    });
    state.activeLesson = data.lesson;
    state.lessonReturnTab = "";
    state.continueLesson = data.lesson;
    els.topicDealPanel.hidden = true;
    renderActiveLesson();
    updateHash({ push: true });
  } catch (err) {
    showExploreHome({ pushHistory: false });
    showToast(err.message, { tone: "danger" });
  }
}

export async function openLesson(
  lessonId,
  { skipHash = false, pushHistory = true, sectionId = "", fromTab = "" } = {},
) {
  const changed = state.activeLesson?.id !== lessonId;
  state.lessonReturnTab = fromTab === "atlas" ? "atlas" : "";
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
    if (sectionId) {
      highlightAndScrollToSection(sectionId);
    }
  } catch (err) {
    showExploreHome({ pushHistory: false });
    showToast(err.message, { tone: "danger" });
  }
}

export function renderActiveLesson() {
  const lsn = state.activeLesson;
  if (!lsn) {
    showExploreHome();
    return;
  }
  els.exploreHome.hidden = true;
  els.lessonLoading.hidden = true;
  els.lessonReader.hidden = false;
  syncNavTabHighlight();

  const backSpan = els.backToExploreBtn.querySelector("span");
  if (backSpan) {
    backSpan.textContent = state.lessonReturnTab === "atlas" ? "Back to Atlas" : "Explore";
  }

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
      btn.addEventListener("click", () => openLesson(c.id, { fromTab: state.lessonReturnTab }));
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
  updateLessonCuesBadge(lsn);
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
  els.genCardsBtn.hidden = !state.memoryEnabled;
  renderFinishButton(lsn.status === "completed");
  appHooks.syncAdvisorContext();

  // Structured Sections (with section-anchored media hosts)
  renderLessonSections(lsn);

  // Media Strip (unanchored Wikimedia + whole-lesson visuals; also syncs section-anchored illustrations)
  renderLessonMediaStrip(lsn);

  // Unified Lesson-Level Saved Cues Disclosure (includes unanchored cards)
  renderLessonSavedCuesPanel(lsn);
  updateLessonCuesBadge(lsn);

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

export function partitionLessonMedia(mediaList, sections) {
  const validSectionIds = new Set(
    (Array.isArray(sections) ? sections : []).map((s) => String(s?.id || "")).filter(Boolean),
  );
  const topMedia = [];
  const bySection = new Map();
  for (const item of Array.isArray(mediaList) ? mediaList : []) {
    if (!item) continue;
    const sid = String(item.section_id || "").trim();
    if (sid && validSectionIds.has(sid)) {
      if (!bySection.has(sid)) bySection.set(sid, []);
      bySection.get(sid).push(item);
    } else {
      topMedia.push(item);
    }
  }
  return { topMedia, bySection };
}

function buildMediaFigure(m, lsn, { anchored = false } = {}) {
  const fig = document.createElement("figure");
  fig.className = anchored ? "media-figure is-anchored tb-print-keep" : "media-figure tb-print-keep";
  if (m.id) fig.dataset.mediaId = m.id;
  if (m.section_id) fig.dataset.sectionId = m.section_id;

  const imgBtn = document.createElement("button");
  imgBtn.type = "button";
  imgBtn.className = "media-img-btn";
  imgBtn.setAttribute("aria-label", `Inspect image: ${m.title || lsn.title}`);
  const img = document.createElement("img");
  img.src = m.url;
  img.alt = m.caption || m.title || lsn.title;
  img.loading = "lazy";
  img.decoding = "async";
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
  return fig;
}

function renderSectionMediaHost(contentGrid, mediaHost, items, lsn) {
  mediaHost.replaceChildren();
  const hasMedia = Array.isArray(items) && items.length > 0;
  mediaHost.hidden = !hasMedia;
  contentGrid.classList.toggle("has-section-media", hasMedia);
  if (!hasMedia) return;
  for (const m of items) {
    mediaHost.append(buildMediaFigure(m, lsn, { anchored: true }));
  }
}

export function renderLessonMediaStrip(lsn) {
  const { topMedia, bySection } = partitionLessonMedia(lsn.media || [], lsn.sections || []);
  els.lessonMediaStrip.replaceChildren();
  els.lessonMediaStrip.hidden = topMedia.length === 0;
  for (const m of topMedia) {
    els.lessonMediaStrip.append(buildMediaFigure(m, lsn, { anchored: false }));
  }

  for (const host of els.lessonSections.querySelectorAll(".section-media-host[data-section-id]")) {
    const sid = /** @type {HTMLElement} */ (host).dataset.sectionId || "";
    const grid = host.closest(".section-content-grid");
    if (grid) {
      renderSectionMediaHost(grid, host, bySection.get(sid) || [], lsn);
    }
  }
}

export function renderLessonArtifacts(lsn) {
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

function renderLessonSections(lsn) {
  els.lessonSections.replaceChildren();

  for (const sec of lsn.sections || []) {
    const card = document.createElement("section");
    card.className = `lesson-section-card${sec.is_deep_addition ? " is-deep" : ""}`;
    card.dataset.sectionId = sec.id;

    const body = document.createElement("div");
    body.className = "lesson-section-body";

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
    body.append(headRow);

    const contentGrid = document.createElement("div");
    contentGrid.className = "section-content-grid";

    const prose = document.createElement("div");
    prose.className = "prose";
    renderMarkdown(prose, sec.body_md);

    const mediaHost = document.createElement("aside");
    mediaHost.className = "section-media-host";
    mediaHost.dataset.sectionId = sec.id;
    mediaHost.setAttribute("aria-label", `Illustrations for ${sec.heading}`);
    mediaHost.hidden = true;

    contentGrid.append(prose, mediaHost);
    body.append(contentGrid);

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
        body.append(svgBox);
      }
    }

    // Inline "Expand on this" continuations (no nested card)
    const expStack = document.createElement("div");
    expStack.className = "expansions-stack";
    const expansions = sec.expansions || [];
    expStack.hidden = expansions.length === 0;
    for (const exp of expansions) {
      expStack.append(buildExpansionNode(exp));
    }
    body.append(expStack);

    // Per-Section Cornell Cue Strip (bundle.cards anchored to sec.id)
    const cueHost = document.createElement("div");
    cueHost.className = "section-cue-host";
    cueHost.dataset.sectionId = sec.id;
    renderSectionCueStrip(cueHost, lsn, sec);
    body.append(cueHost);

    // Unified Related Topics Table (merges section + expansion related topics)
    const relatedHost = document.createElement("div");
    relatedHost.className = "section-related-host";
    renderSectionRelatedTable(relatedHost, lsn, sec);
    body.append(relatedHost);

    // Focused Expand Drawer (optional question; submitting blank triggers general zoom-in)
    const focusDrawer = document.createElement("div");
    focusDrawer.className = "tb-card-drawer focus-expand-drawer no-print";
    focusDrawer.hidden = true;

    const focusForm = document.createElement("form");
    focusForm.className = "focus-expand-form";
    focusForm.autocomplete = "off";

    const focusInputId = `section-focus-${sec.id}`;
    const focusLabel = document.createElement("label");
    focusLabel.className = "visually-hidden";
    focusLabel.htmlFor = focusInputId;
    focusLabel.textContent = `Ask a question about ${sec.heading}`;

    const focusInput = disableAutofill(document.createElement("input"));
    focusInput.id = focusInputId;
    focusInput.type = "text";
    focusInput.maxLength = 240;
    focusInput.placeholder = "Ask a question (or leave blank)...";

    const focusSubmit = document.createElement("button");
    focusSubmit.type = "submit";
    focusSubmit.className = "btn btn-primary btn-sm";
    const focusSubmitLbl = document.createElement("span");
    focusSubmitLbl.textContent = "Expand";
    focusSubmit.append(focusSubmitLbl);

    focusForm.append(focusLabel, focusInput, focusSubmit);

    const limitNote = document.createElement("p");
    limitNote.className = "focus-expand-meta muted tiny num";
    limitNote.hidden = true;

    focusDrawer.append(focusForm, limitNote);

    // Canonical Flush Section Action Footer (<= 3 actions directly in .tb-card-actions, zero overflow)
    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const sectionActions = [
      {
        label: "Expand",
        icon: "plus",
        className: "section-expand-btn",
        title: "Expand this section or ask a specific question",
        onClick: (_ev, btn) => {
          const opening = Boolean(focusDrawer.hidden);
          focusDrawer.hidden = !opening;
          btn.setAttribute("aria-expanded", String(opening));
          btn.classList.toggle("is-active", opening);
          if (opening) {
            focusIfFinePointer(focusInput);
          }
          scheduleScrollJumpSync();
        },
      },
    ];

    if (state.memoryEnabled) {
      sectionActions.push({
        label: "Remember",
        icon: "memory",
        variant: "ai",
        onClick: () => {
          const anchoredMedia = (lsn.media || []).find((m) => m.section_id === sec.id);
          const sourceUrl = `${window.location.origin}/#lesson=${encodeURIComponent(lsn.id)}&section=${encodeURIComponent(sec.id)}`;
          void openRememberDialog({
            defaultDeck: lsn.domain_name || "General",
            sourceHeading: sec.heading,
            sourceText: sec.body_md,
            sourceId: lsn.id,
            sourceRef: { section_id: sec.id },
            sourceLabel: `${lsn.title} — ${sec.heading}`,
            sourceUrl,
            sourceMediaId: anchoredMedia?.id || "",
            svgMarkup: sec.svg_markup || "",
            autoDraft: true,
            apiFetch: apiJson,
            draftFn: async ({ sourceText, sourceHeading }) => {
              const res = await apiJson("/api/cards/draft", {
                method: "POST",
                body: {
                  lesson_id: lsn.id,
                  section_id: sec.id,
                  source_heading: sourceHeading,
                  source_text: sourceText,
                },
              });
              return res?.draft || null;
            },
            onSaved: (createdCard) => {
              if (createdCard) {
                const normalized = {
                  ...createdCard,
                  lesson_id: lsn.id,
                  section_id: sec.id,
                  memory_origin: state.memoryOrigin,
                };
                lsn.cards = lsn.cards || [];
                if (!lsn.cards.some((c) => c.id === normalized.id)) {
                  lsn.cards.push(normalized);
                }
              }
              state.dueCount += 1;
              state.totalCards += 1;
              updateDueBadges();
              renderSectionCueStrip(cueHost, lsn, sec, { autoOpen: true });
              updateLessonCuesBadge(lsn);
            },
            onUndone: (cardId) => {
              if (Array.isArray(lsn.cards)) {
                lsn.cards = lsn.cards.filter((c) => c.id !== cardId);
              }
              state.dueCount = Math.max(0, state.dueCount - 1);
              state.totalCards = Math.max(0, state.totalCards - 1);
              updateDueBadges();
              renderSectionCueStrip(cueHost, lsn, sec);
              updateLessonCuesBadge(lsn);
            },
          });
        },
      });
    }

    sectionActions.push({
      label: "Share",
      icon: "share",
      ariaLabel: `Share section: ${sec.heading}`,
      title: "Share link anchored to this section",
      onClick: () => {
        openShareDialog({ lesson: lsn, section: sec });
      },
    });

    const studyBar = createCardActions({
      primary: sectionActions,
      ariaLabel: `Actions for ${sec.heading}`,
      className: "section-actions-footer no-print",
    });

    const expandToggleBtn = /** @type {HTMLButtonElement | null} */ (
      studyBar.querySelector(".section-expand-btn")
    );
    if (expandToggleBtn) {
      expandToggleBtn.setAttribute("aria-expanded", "false");
    }

    card.append(body, studyBar, focusDrawer);

    const syncExpandControls = () => {
      const exps = sec.expansions || [];
      const focusedCount = exps.filter((e) => String(e.prompt_focus || "").trim()).length;
      const atLimit = focusedCount >= 3;
      focusInput.placeholder =
        exps.length > 0 ? "Ask a follow-up question..." : "Ask a question (or leave blank)...";
      if (atLimit) {
        if (expandToggleBtn) {
          expandToggleBtn.disabled = true;
          expandToggleBtn.setAttribute("aria-disabled", "true");
          expandToggleBtn.title = "Limit of 3 focused questions reached for this section";
          expandToggleBtn.setAttribute("aria-expanded", "false");
          expandToggleBtn.classList.remove("is-active");
        }
        focusDrawer.hidden = true;
        limitNote.textContent = "3 of 3 questions used";
      } else {
        if (expandToggleBtn) {
          expandToggleBtn.disabled = false;
          expandToggleBtn.removeAttribute("aria-disabled");
          expandToggleBtn.title = "Expand this section or ask a specific question";
        }
        const left = 3 - focusedCount;
        limitNote.textContent = focusedCount > 0 ? `${left} of 3 questions left` : "";
      }
      limitNote.hidden = !limitNote.textContent;
    };
    syncExpandControls();

    const submitSectionExpand = async (focusText) => {
      const cleanFocus = String(focusText || "").trim();
      if (!cleanFocus && (sec.expansions || []).length > 0) {
        showToast("Enter a specific question to add another focused note.", {
          tone: "warm",
          durationMs: 2400,
        });
        focusIfFinePointer(focusInput);
        return;
      }
      focusSubmit.disabled = true;
      focusSubmitLbl.textContent = "Expanding...";
      try {
        const res = await apiJson(
          `/api/lessons/${encodeURIComponent(lsn.id)}/sections/${encodeURIComponent(sec.id)}/expand`,
          {
            method: "POST",
            body: { focus: cleanFocus },
          },
        );
        sec.expansions = sec.expansions || [];
        if (res.expansion && !sec.expansions.some((e) => e.id === res.expansion.id)) {
          sec.expansions.push(res.expansion);
          expStack.append(buildExpansionNode(res.expansion));
        }
        expStack.hidden = false;
        focusInput.value = "";
        focusDrawer.hidden = true;
        if (expandToggleBtn) {
          expandToggleBtn.setAttribute("aria-expanded", "false");
          expandToggleBtn.classList.remove("is-active");
        }
        renderSectionRelatedTable(relatedHost, lsn, sec);
        syncExpandControls();
        scheduleScrollJumpSync();
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      } finally {
        focusSubmit.disabled = false;
        focusSubmitLbl.textContent = "Expand";
      }
    };

    focusForm.addEventListener("submit", (ev) => {
      ev.preventDefault();
      submitSectionExpand(focusInput.value);
    });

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
  const focus = String(exp.prompt_focus || "").trim();
  if (focus) {
    const quote = document.createElement("div");
    quote.className = "expansion-focus-quote";
    quote.textContent = `Question: “${focus}”`;
    wrap.append(quote);
  }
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

export function wireExploreEvents() {
  els.continueBanner.addEventListener("click", () => {
    if (state.continueLesson?.id) openLesson(state.continueLesson.id);
  });
  els.dueBanner.addEventListener("click", () => {
    if (state.memoryOrigin) {
      window.open(`${state.memoryOrigin}/#tab=review&source=learn`, "_blank", "noopener,noreferrer");
    }
  });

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
  els.backToExploreBtn.addEventListener("click", () => {
    if (state.lessonReturnTab === "atlas") {
      state.lessonReturnTab = "";
      switchTab("atlas");
      return;
    }
    showExploreHome();
  });
  els.lessonCuesBadge.addEventListener("click", () => {
    const det = els.lessonSavedCuesPanel?.querySelector(":scope > details.lesson-saved-cues-details");
    if (!det) return;
    const nextOpen = !det.open;
    det.open = nextOpen;
    syncLessonCuesBadgeExpanded();
    if (nextOpen) {
      scrollIntoViewSafe(els.lessonSavedCuesPanel, { block: "start" });
    }
    scheduleScrollJumpSync();
  });
  if (els.lessonPrintBtn) {
    els.lessonPrintBtn.addEventListener("click", () => {
      if (!state.activeLesson) return;
      printSection(els.lessonReader, { title: state.activeLesson.title || "Learn" });
    });
  }
  els.lessonDeleteBtn.addEventListener("click", async () => {
    const lsn = state.activeLesson;
    if (!lsn) return;
    const ok = await openConfirmDialog({
      title: "Delete lesson?",
      message: `Remove “${lsn.title}” and its cached media? Flashcards you saved will remain in Memory.`,
      confirmLabel: "Delete",
    });
    if (!ok) return;
    try {
      await apiJson(`/api/lessons/${encodeURIComponent(lsn.id)}`, { method: "DELETE" });
      if (state.continueLesson?.id === lsn.id) state.continueLesson = null;
      const returnToAtlas = state.lessonReturnTab === "atlas";
      showExploreHome({ skipHash: returnToAtlas });
      if (returnToAtlas) {
        await switchTab("atlas");
      }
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
    appHooks.sendAdvisorMessage(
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
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  els.startQuizBtn.addEventListener("click", () => startLessonQuiz({ forceNew: false }));
  els.genCardsBtn.addEventListener("click", generateLessonCardsPanel);
  els.lessonRecsBtn.addEventListener("click", () => toggleOrLoadLessonRecs({ forceRefresh: false }));
}
