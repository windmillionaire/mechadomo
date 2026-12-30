/* Learn — Atlas Trails, Topic Detail Overview & Reading/Watch Shelf */

import { preserveViewportState, showToast } from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  els,
  makeUiIcon,
  openConfirmDialog,
  queueUndoableDelete,
  safeExternalUrl,
  setLabelWithRobotIcon,
} from "../dom.js";
import { openArtifactDialog } from "../modals/media_artifact.js";
import { openShareDialog } from "../modals/share_domains.js";
import { switchTab, updateHash } from "../nav.js";
import { appHooks, state } from "../state.js";
import { generateRecommendationsFor, renderRecommendationsInto } from "./recommendations.js";
import { renderDeckBrowser } from "./review.js";

export async function loadAtlasData({ refreshDetail = false } = {}) {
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

export function syncAtlasShelfToggle() {
  const savedCount = state.atlas?.stats?.shelf_saved || 0;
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

export function setAtlasSubView(view) {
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

export function closeAtlasTopicDetail({ skipHash = false, pushHistory = false } = {}) {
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

export async function openAtlasTopicDetail(lessonId, { skipHash = false, pushHistory = true } = {}) {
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

export function renderAtlasTopicDetail() {
  const lsn = state.atlasDetailLesson;
  if (!lsn) {
    closeAtlasTopicDetail({ skipHash: true });
    return;
  }
  els.advisorContextSubtitle.textContent = `Context: ${lsn.title}`;
  els.atlasTopicDetail.replaceChildren();

  // Top nav: Atlas | Share | Delete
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
  openLessonBtn.addEventListener("click", () => appHooks.openLesson(lsn.id));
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
    viewBtn.addEventListener("click", () => appHooks.openLesson(lsn.id, { autoAction: "view-quiz" }));
    const retakeBtn = document.createElement("button");
    retakeBtn.type = "button";
    retakeBtn.className = "btn btn-ghost btn-sm";
    retakeBtn.textContent = "New quiz";
    retakeBtn.addEventListener("click", () => appHooks.openLesson(lsn.id, { autoAction: "new-quiz" }));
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
    qRow.addEventListener("click", () => appHooks.openLesson(lsn.id, { autoAction: "new-quiz" }));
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
    moreCardsBtn.addEventListener("click", () => appHooks.openLesson(lsn.id, { autoAction: "gen-cards" }));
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
    cRow.addEventListener("click", () => appHooks.openLesson(lsn.id, { autoAction: "gen-cards" }));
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
    dRow.addEventListener("click", () => appHooks.openLesson(lsn.id, { autoAction: "deepen" }));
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
    vRow.addEventListener("click", () => appHooks.openLesson(lsn.id, { autoAction: "build-artifact" }));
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

export function renderAtlas() {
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

export function renderAtlasDomainFilters() {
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

export function renderAtlasTopicsList() {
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

export function renderShelfList() {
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
        if (href && titleEl instanceof HTMLAnchorElement) {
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

export function wireAtlasEvents() {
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
}
