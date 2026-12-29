/* Learn — Explore Home, Topic Suggestions, Shared Inbox & Active Lesson Reader */

import { scrollIntoViewSafe, showToast } from "toolbox-ui";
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
import { openDomainsDialog } from "../modals/share_domains.js";
import { scheduleScrollJumpSync, switchTab, syncTopbarShareVisibility, updateHash } from "../nav.js";
import { appHooks, state } from "../state.js";
import { generateLessonCardsPanel, renderQuizPanel, startLessonQuiz } from "./lesson_panels.js";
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

  if (state.dueCount > 0 && showHome) {
    els.dueBanner.hidden = false;
    els.dueBannerText.textContent = `${state.dueCount} flashcard${state.dueCount === 1 ? "" : "s"} due for review`;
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

export async function openSharedTopic(shareId) {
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

export function showExploreHome({ skipHash = false, pushHistory = true } = {}) {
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
    showToast(err.message);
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

export async function startSurpriseLesson() {
  await switchTab("explore", { skipHash: true });
  setLessonLoading("Choosing a topic...", "Picking a new topic and preparing your lesson.");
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

export async function openLesson(lessonId, { skipHash = false, pushHistory = true, autoAction = "" } = {}) {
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

export function renderActiveLesson() {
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

export function renderLessonMediaStrip(lsn) {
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

export function wireExploreEvents() {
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
}
