/* Learn — Atlas Trails, Topic Detail Overview & Reading/Watch Shelf */

import { disableAutofill, focusIfFinePointer, preserveViewportState, showToast } from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  els,
  makeUiIcon,
  openConfirmDialog,
  queueUndoableDelete,
  safeExternalUrl,
  safeThumbnailUrl,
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
    hydrateAtlasRecCaches(state.atlas?.recent_recommendations || []);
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

function hydrateAtlasRecCaches(batches) {
  for (const batch of batches || []) {
    if (!batch?.scope_type || !batch?.scope_key) continue;
    if (batch.scope_type === "trail" && !state.atlasTrailRecBatches.has(batch.scope_key)) {
      state.atlasTrailRecBatches.set(batch.scope_key, batch);
    } else if (batch.scope_type === "domain" && !state.atlasDomainRecBatches.has(batch.scope_key)) {
      state.atlasDomainRecBatches.set(batch.scope_key, batch);
    }
  }
}

function indexToFolioLetters(index) {
  let n = Math.max(0, Number(index) || 0);
  let out = "";
  do {
    out = String.fromCharCode(97 + (n % 26)) + out;
    n = Math.floor(n / 26) - 1;
  } while (n >= 0);
  return out;
}

function childFolioLabel(parentFolio, siblingIdx) {
  if (!parentFolio) return String(siblingIdx + 1);
  if (/[0-9]$/.test(parentFolio)) {
    return `${parentFolio}${indexToFolioLetters(siblingIdx)}`;
  }
  return `${parentFolio}${siblingIdx + 1}`;
}

function compareTreeNodes(a, b) {
  const depthDiff = (Number(a.depth_level) || 0) - (Number(b.depth_level) || 0);
  if (depthDiff !== 0) return depthDiff;
  const createdDiff = String(a.created_at || "").localeCompare(String(b.created_at || ""));
  if (createdDiff !== 0) return createdDiff;
  return String(a.title || "").localeCompare(String(b.title || ""));
}

/**
 * Reconstruct Luhmann Folgezettel branching trails from flat `atlas.lessons` rows.
 * Safe against cycles and orphaned descendants whose ancestor was deleted.
 */
export function buildFolgezettelTrails(allLessons) {
  const byId = new Map();
  const unique = [];
  for (const item of allLessons || []) {
    if (!item?.id || byId.has(item.id)) continue;
    byId.set(item.id, item);
    unique.push(item);
  }

  const resolveGroupRoot = (lesson) => {
    const seen = new Set([lesson.id]);
    let cur = lesson;
    while (cur.parent_lesson_id && byId.has(cur.parent_lesson_id)) {
      if (seen.has(cur.parent_lesson_id)) {
        return cur.root_lesson_id || Array.from(seen).sort()[0];
      }
      seen.add(cur.parent_lesson_id);
      cur = byId.get(cur.parent_lesson_id);
    }
    return cur.root_lesson_id || cur.id;
  };

  const groups = new Map();
  for (const lsn of unique) {
    const rootKey = resolveGroupRoot(lsn);
    if (!groups.has(rootKey)) groups.set(rootKey, []);
    groups.get(rootKey).push(lsn);
  }

  const multiGroups = [];
  const singles = [];
  for (const [rootKey, members] of groups.entries()) {
    const latestOpened = members.reduce(
      (best, m) => (String(m.last_opened_at || "") > best ? String(m.last_opened_at || "") : best),
      "",
    );
    if (members.length > 1) {
      multiGroups.push({ rootKey, members, latestOpened });
    } else {
      singles.push(members[0]);
    }
  }

  // Most recently active multi-topic trails first
  multiGroups.sort((a, b) => b.latestOpened.localeCompare(a.latestOpened));

  const trails = [];
  multiGroups.forEach((grp, idx) => {
    const trailNum = idx + 1;
    const memberSet = new Set(grp.members.map((m) => m.id));
    const childrenByParent = new Map();
    const roots = [];

    for (const m of grp.members) {
      const pid = m.parent_lesson_id;
      if (pid && pid !== m.id && memberSet.has(pid)) {
        if (!childrenByParent.has(pid)) childrenByParent.set(pid, []);
        childrenByParent.get(pid).push(m);
      } else {
        roots.push(m);
      }
    }
    roots.sort(compareTreeNodes);
    for (const list of childrenByParent.values()) {
      list.sort(compareTreeNodes);
    }

    const orderedNodes = [];
    const visited = new Set();
    const visit = (node, folio, depth) => {
      if (visited.has(node.id)) return;
      visited.add(node.id);
      orderedNodes.push({ lesson: node, folio, treeDepth: depth });
      const kids = childrenByParent.get(node.id) || [];
      kids.forEach((child, kIdx) => {
        visit(child, childFolioLabel(folio, kIdx), depth + 1);
      });
    };

    roots.forEach((rootNode, rIdx) => {
      const rootFolio = rIdx === 0 ? String(trailNum) : `${trailNum}${indexToFolioLetters(rIdx)}`;
      visit(rootNode, rootFolio, 0);
    });

    // Cycle fallback: ensure any unvisited member still appears deterministically
    const leftovers = grp.members.filter((m) => !visited.has(m.id)).sort(compareTreeNodes);
    leftovers.forEach((node, lIdx) => {
      visit(node, `${trailNum}${indexToFolioLetters(roots.length + lIdx)}`, 0);
    });

    // Determine deepest leaf for Share Trail (tie-break by latest opened)
    let shareLeaf = orderedNodes[orderedNodes.length - 1]?.lesson || grp.members[0];
    let bestLeafDepth = -1;
    let bestLeafOpened = "";
    for (const entry of orderedNodes) {
      const d = Number(entry.treeDepth) || 0;
      const opened = String(entry.lesson.last_opened_at || "");
      if (d > bestLeafDepth || (d === bestLeafDepth && opened > bestLeafOpened)) {
        bestLeafDepth = d;
        bestLeafOpened = opened;
        shareLeaf = entry.lesson;
      }
    }

    // Count exact ancestor chain length from shareLeaf for accurate Share Trail (N)
    let shareChainCount = 1;
    const chainSeen = new Set([shareLeaf.id]);
    let curParent = shareLeaf.parent_lesson_id;
    while (curParent && !chainSeen.has(curParent) && byId.has(curParent) && shareChainCount < 12) {
      chainSeen.add(curParent);
      shareChainCount += 1;
      curParent = byId.get(curParent).parent_lesson_id;
    }

    trails.push({
      rootId: grp.rootKey,
      trailNum,
      nodes: orderedNodes,
      shareLeaf,
      shareChainCount,
      latestOpened: grp.latestOpened,
    });
  });

  singles.sort((a, b) => String(b.last_opened_at || "").localeCompare(String(a.last_opened_at || "")));
  return { trails, singles, byId };
}

export function syncAtlasShelfToggle() {
  const shelf = Array.isArray(state.atlas?.shelf) ? state.atlas.shelf : [];
  const totalShelf = shelf.length;
  const savedCount = state.atlas?.stats?.shelf_saved || 0;
  const isShelf = state.atlasView === "shelf";

  if (els.atlasPanelHeading) {
    els.atlasPanelHeading.textContent = isShelf
      ? totalShelf > 0
        ? `Shelf (${totalShelf})`
        : "Shelf"
      : "Atlas";
  }
  if (els.atlasSummarySub) {
    els.atlasSummarySub.hidden = isShelf;
  }
  if (els.shelfAddToggleBtn) {
    els.shelfAddToggleBtn.hidden = !isShelf;
  }

  els.atlasShelfToggleBtn.replaceChildren();
  if (isShelf) {
    const lbl = document.createElement("span");
    lbl.textContent = "Topics";
    els.atlasShelfToggleBtn.append(makeUiIcon("arrow-left"), lbl);
  } else {
    const lbl = document.createElement("span");
    lbl.textContent = savedCount > 0 ? `Shelf (${savedCount})` : "Shelf";
    els.atlasShelfToggleBtn.append(lbl);
  }
}

function syncShelfStatusLabels() {
  const shelf = Array.isArray(state.atlas?.shelf) ? state.atlas.shelf : [];
  const allCount = shelf.length;
  const savedCount = shelf.filter((s) => s.status === "saved").length;
  const doneCount = shelf.filter((s) => s.status === "done").length;
  els.shelfStatusFilters?.querySelectorAll("[data-shelf-status]").forEach((btn) => {
    const val = /** @type {HTMLElement} */ (btn).dataset.shelfStatus || "";
    const span = btn.querySelector("span");
    if (!span) return;
    if (val === "") span.textContent = allCount > 0 ? `All (${allCount})` : "All";
    else if (val === "saved") span.textContent = savedCount > 0 ? `To Read (${savedCount})` : "To Read";
    else if (val === "done") span.textContent = doneCount > 0 ? `Done (${doneCount})` : "Done";
  });
}

function syncAtlasFilterDrawerUI() {
  const activeCount = (state.atlasDomainFilter ? 1 : 0) + (state.atlasStatusFilter ? 1 : 0);
  if (els.atlasFilterDrawer) {
    els.atlasFilterDrawer.classList.toggle("is-open", Boolean(state.atlasFiltersOpen));
  }
  if (els.atlasFilterToggleBtn) {
    els.atlasFilterToggleBtn.setAttribute("aria-expanded", String(Boolean(state.atlasFiltersOpen)));
    els.atlasFilterToggleBtn.classList.toggle("is-filtered", activeCount > 0);
  }
  if (els.atlasFilterBadge) {
    const span = els.atlasFilterBadge.querySelector("span");
    if (span) span.textContent = String(activeCount);
    els.atlasFilterBadge.hidden = activeCount === 0;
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
    fS.textContent = `Curated books and videos for ${lsn.title}`;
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
  const { trails } = buildFolgezettelTrails(atlas.lessons || []);
  const bits = [
    `${totalTopics} ${totalTopics === 1 ? "topic" : "topics"}`,
    `${totalCards} ${totalCards === 1 ? "card" : "cards"}`,
  ];
  if (trails.length > 0) {
    bits.push(`${trails.length} ${trails.length === 1 ? "trail" : "trails"}`);
  }
  els.atlasSummarySub.textContent = bits.join(" · ");
  syncAtlasShelfToggle();
  syncAtlasControlsUI();

  renderAtlasDomainFilters();
  renderAtlasDomainRecBar();
  renderAtlasTopicsList();
  renderShelfList();
}

function syncAtlasControlsUI() {
  els.atlasLayoutTrails.setAttribute("aria-pressed", String(state.atlasLayout !== "recent"));
  els.atlasLayoutRecent.setAttribute("aria-pressed", String(state.atlasLayout === "recent"));
  els.atlasStatusFilters.querySelectorAll("[data-atlas-status]").forEach((btn) => {
    const val = /** @type {HTMLElement} */ (btn).dataset.atlasStatus || "";
    btn.setAttribute("aria-pressed", String(state.atlasStatusFilter === val));
  });
  syncAtlasFilterDrawerUI();
}

function renderAtlasDomainRecBar() {
  const dk = state.atlasDomainFilter;
  if (!dk) {
    els.atlasDomainRecBar.hidden = true;
    els.atlasDomainRecPanel.hidden = true;
    els.atlasDomainRecPanel.replaceChildren();
    state.atlasDomainRecOpen = false;
    return;
  }
  const dom = (state.atlas?.domains || []).find((d) => d.domain_key === dk);
  const label = dom ? dom.domain_name : dk;
  els.atlasDomainRecBar.hidden = false;
  els.atlasDomainRecLabel.textContent = label;
  const btnSpan = els.atlasDomainRecBtn.querySelector("span");
  if (btnSpan) {
    btnSpan.textContent = state.atlasDomainRecOpen ? "Hide Domain Picks" : "Domain Books & Videos";
  }

  if (!state.atlasDomainRecOpen) {
    els.atlasDomainRecPanel.hidden = true;
    return;
  }
  const cached = state.atlasDomainRecBatches.get(dk);
  if (cached) {
    renderRecommendationsInto(els.atlasDomainRecPanel, cached, {
      lessonId: null,
      lessonTitle: label,
      showHeader: false,
      collapsible: true,
      open: true,
      onRefresh: () => loadDomainRecommendations(dk, { forceRefresh: true }),
    });
  }
}

async function loadDomainRecommendations(domainKey, { forceRefresh = false } = {}) {
  if (!domainKey || state.atlasDomainRecLoading) return;
  const dom = (state.atlas?.domains || []).find((d) => d.domain_key === domainKey);
  const label = dom ? dom.domain_name : domainKey;

  if (!forceRefresh && state.atlasDomainRecOpen) {
    state.atlasDomainRecOpen = false;
    renderAtlasDomainRecBar();
    return;
  }

  state.atlasDomainRecOpen = true;
  if (!forceRefresh && state.atlasDomainRecBatches.has(domainKey)) {
    renderAtlasDomainRecBar();
    return;
  }

  state.atlasDomainRecLoading = true;
  renderAtlasDomainRecBar();
  try {
    const batch = await generateRecommendationsFor(els.atlasDomainRecPanel, {
      scopeType: "domain",
      scopeKey: domainKey,
      lessonId: null,
      lessonTitle: label,
      showHeader: false,
      collapsible: true,
      open: true,
      scrollIntoView: false,
      onRefresh: () => loadDomainRecommendations(domainKey, { forceRefresh: true }),
    });
    if (batch) {
      state.atlasDomainRecBatches.set(domainKey, batch);
    }
  } finally {
    state.atlasDomainRecLoading = false;
    renderAtlasDomainRecBar();
  }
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
    state.atlasDomainRecOpen = false;
    state.atlasPageLimit = 40;
    syncAtlasFilterDrawerUI();
    renderAtlasDomainFilters();
    renderAtlasDomainRecBar();
    renderAtlasTopicsList();
    updateHash();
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
      state.atlasDomainRecOpen = false;
      state.atlasPageLimit = 40;
      syncAtlasFilterDrawerUI();
      renderAtlasDomainFilters();
      renderAtlasDomainRecBar();
      renderAtlasTopicsList();
      updateHash();
    });
    els.atlasDomainFilters.append(btn);
  }
  syncAtlasFilterDrawerUI();
}

export function renderAtlasTopicsList() {
  const atlas = state.atlas;
  if (!atlas) return;
  preserveViewportState(
    els.workspaceMain,
    () => {
      const q = (els.atlasSearchInput.value || "").trim().toLowerCase();
      els.atlasTopicsList.replaceChildren();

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

      const matchesLesson = (l) => {
        if (state.atlasDomainFilter && l.domain_key !== state.atlasDomainFilter) return false;
        if (state.atlasStatusFilter === "reading" && l.status !== "reading") return false;
        if (state.atlasStatusFilter === "shared" && !l.shared_by_name) return false;
        if (state.atlasStatusFilter === "deep" && l.depth_mode !== "deep") return false;
        if (!q) return true;
        const trailText = trailPathFor(l).join(" ").toLowerCase();
        return (
          l.title.toLowerCase().includes(q) ||
          (l.subtitle || "").toLowerCase().includes(q) ||
          (l.domain_name || "").toLowerCase().includes(q) ||
          (l.shared_by_name || "").toLowerCase().includes(q) ||
          trailText.includes(q)
        );
      };

      const filtered = allLessons.filter(matchesLesson);

      if (!filtered.length) {
        const empty = document.createElement("p");
        empty.className = "muted";
        empty.textContent = "No topics match that filter.";
        els.atlasTopicsList.append(empty);
        return;
      }

      const buildFlatRow = (lesson) => {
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
        if (Number(lesson.card_count || 0) > 0) {
          bits.push(`${lesson.card_count} ${lesson.card_count === 1 ? "card" : "cards"}`);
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
        } else {
          const dot = document.createElement("span");
          dot.className = "reading-dot";
          dot.title = "In progress";
          dot.setAttribute("aria-label", "In progress");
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
        return row;
      };

      // Mode 1: Flat chronological Recent view
      if (state.atlasLayout === "recent") {
        const table = document.createElement("div");
        table.className = "atlas-topics-table";
        const visible = filtered.slice(0, state.atlasPageLimit);
        for (const lesson of visible) {
          table.append(buildFlatRow(lesson));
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
        return;
      }

      // Mode 2: Luhmann Folgezettel Branching Trails view
      const filteredIds = new Set(filtered.map((l) => l.id));
      const { trails, singles } = buildFolgezettelTrails(allLessons);
      const visibleTrails = [];
      const singleList = [];

      for (const trail of trails) {
        const matchingNodes = trail.nodes.filter((entry) => filteredIds.has(entry.lesson.id));
        if (matchingNodes.length > 1) {
          visibleTrails.push({ ...trail, visibleNodes: matchingNodes });
        } else if (matchingNodes.length === 1) {
          singleList.push(matchingNodes[0].lesson);
        }
      }
      for (const s of singles) {
        if (filteredIds.has(s.id)) singleList.push(s);
      }

      const stack = document.createElement("div");
      stack.className = "atlas-trails-stack";

      for (const trail of visibleTrails) {
        const nodes = trail.visibleNodes;
        const card = document.createElement("section");
        card.className = "trail-card";

        const uniqueDomains = [];
        const seenDom = new Set();
        for (const entry of nodes) {
          const dName = entry.lesson.domain_name || "General";
          if (!seenDom.has(dName)) {
            seenDom.add(dName);
            uniqueDomains.push(dName);
          }
        }
        const doneCount = nodes.filter((e) => e.lesson.status === "completed").length;
        const cardSum = nodes.reduce((acc, e) => acc + Number(e.lesson.card_count || 0), 0);

        const head = document.createElement("div");
        head.className = "trail-card-head";
        const hLeft = document.createElement("div");
        hLeft.className = "trail-head-left";
        const kicker = document.createElement("span");
        kicker.className = "related-table-label";
        kicker.textContent = "Trail";
        const domBadge = document.createElement("span");
        domBadge.className = "pill pill-accent trail-domains-pill";
        uniqueDomains.forEach((dName, dIdx) => {
          if (dIdx > 0) domBadge.append(makeUiIcon("chevron-right", "trail-domain-sep"));
          const dSpan = document.createElement("span");
          dSpan.textContent = dName;
          domBadge.append(dSpan);
        });
        hLeft.append(kicker, domBadge);

        const stats = document.createElement("span");
        stats.className = "trail-stats num";
        stats.textContent = `${nodes.length} topics · ${doneCount}/${nodes.length} finished · ${cardSum} ${cardSum === 1 ? "card" : "cards"}`;
        head.append(hLeft, stats);
        card.append(head);

        const list = document.createElement("div");
        list.className = "trail-nodes";
        for (const entry of nodes) {
          const lsn = entry.lesson;
          const clampedDepth = Math.min(3, Math.max(0, entry.treeDepth));
          const row = document.createElement("button");
          row.type = "button";
          row.className = "trail-node-row";
          row.dataset.depth = String(clampedDepth);
          row.dataset.focusKey = `atlas:${lsn.id}`;
          row.style.setProperty("--depth", String(clampedDepth));
          row.addEventListener("click", () => openAtlasTopicDetail(lsn.id));

          const main = document.createElement("span");
          main.className = "trail-node-main";
          const folio = document.createElement("span");
          folio.className = "folio-id";
          folio.textContent = entry.folio;
          main.append(folio);

          const copy = document.createElement("span");
          copy.className = "trail-node-copy";
          const title = document.createElement("span");
          title.className = "atlas-row-title";
          title.textContent = lsn.title;

          const sub = document.createElement("span");
          sub.className = "trail-node-sub";
          const subBits = [lsn.domain_name || "General"];
          if (Number(lsn.card_count || 0) > 0) {
            subBits.push(`${lsn.card_count} ${lsn.card_count === 1 ? "card" : "cards"}`);
          }
          const subText = document.createElement("span");
          subText.textContent = subBits.join(" · ");
          sub.append(subText);
          if (lsn.shared_by_name) {
            const sh = document.createElement("span");
            sh.className = "pill pill-accent";
            sh.textContent = `Shared by ${lsn.shared_by_name}`;
            sub.append(sh);
          }
          if (lsn.depth_mode === "deep") {
            const dp = document.createElement("span");
            dp.className = "badge";
            dp.textContent = "Deep";
            sub.append(dp);
          }
          copy.append(title, sub);
          main.append(copy);

          const right = document.createElement("span");
          right.className = "atlas-row-right";
          if (lsn.status === "completed") {
            const dot = document.createElement("span");
            dot.className = "ok-dot";
            dot.title = "Finished";
            dot.setAttribute("aria-label", "Finished");
            right.append(dot);
          } else {
            const dot = document.createElement("span");
            dot.className = "reading-dot";
            dot.title = "In progress";
            dot.setAttribute("aria-label", "In progress");
            right.append(dot);
          }
          if (lsn.quiz_total) {
            const qz = document.createElement("span");
            qz.className = "atlas-row-stat";
            qz.textContent = `${lsn.quiz_score}/${lsn.quiz_total}`;
            right.append(qz);
          }
          right.append(makeUiIcon("chevron-right", "muted"));

          row.append(main, right);
          list.append(row);
        }
        card.append(list);

        const foot = document.createElement("div");
        foot.className = "trail-footer no-print";

        const isRecsOpen = state.atlasOpenTrailRecs.has(trail.rootId);
        const recBtn = document.createElement("button");
        recBtn.type = "button";
        recBtn.className = "btn btn-ai btn-sm";
        recBtn.setAttribute("aria-expanded", String(isRecsOpen));
        setLabelWithRobotIcon(
          recBtn,
          isRecsOpen ? "Hide Picks" : "Books & Videos",
        );

        const shareBtn = document.createElement("button");
        shareBtn.type = "button";
        shareBtn.className = "btn btn-secondary btn-sm";
        const shareSpan = document.createElement("span");
        shareSpan.textContent = `Share Trail (${trail.shareChainCount})`;
        shareBtn.append(makeUiIcon("share"), shareSpan);
        shareBtn.addEventListener("click", () => {
          openShareDialog({
            lesson: trail.shareLeaf,
            includeTrail: true,
            trailCount: trail.shareChainCount,
          });
        });

        foot.append(recBtn, shareBtn);
        card.append(foot);

        const recsHost = document.createElement("div");
        recsHost.className = "trail-recs-panel";
        recsHost.hidden = !isRecsOpen;
        card.append(recsHost);

        const renderTrailRecsContent = (batch) => {
          recsHost.replaceChildren();
          const bar = document.createElement("div");
          bar.className = "trail-recs-bar";
          const lbl = document.createElement("span");
          lbl.className = "related-table-label";
          lbl.textContent = "Trail Books & Videos";
          const refreshBtn = document.createElement("button");
          refreshBtn.type = "button";
          refreshBtn.className = "btn btn-ghost btn-sm";
          const refSpan = document.createElement("span");
          refSpan.textContent = "Refresh";
          refreshBtn.append(refSpan);
          refreshBtn.addEventListener("click", () => loadTrailRecs({ forceRefresh: true }));
          bar.append(lbl, refreshBtn);

          const body = document.createElement("div");
          renderRecommendationsInto(body, batch, {
            lessonId: trail.rootId,
            lessonTitle: nodes[0]?.lesson?.title || "",
            showHeader: false,
            collapsible: false,
          });
          recsHost.append(bar, body);
        };

        const loadTrailRecs = async ({ forceRefresh = false } = {}) => {
          const cached = state.atlasTrailRecBatches.get(trail.rootId);
          if (!forceRefresh && cached) {
            renderTrailRecsContent(cached);
            return;
          }
          const batch = await generateRecommendationsFor(recsHost, {
            scopeType: "trail",
            scopeKey: trail.rootId,
            lessonId: trail.rootId,
            lessonTitle: nodes[0]?.lesson?.title || "",
            showHeader: false,
            collapsible: false,
            scrollIntoView: false,
          });
          if (batch) {
            state.atlasTrailRecBatches.set(trail.rootId, batch);
            renderTrailRecsContent(batch);
          }
        };

        if (isRecsOpen) {
          const cached = state.atlasTrailRecBatches.get(trail.rootId);
          if (cached) {
            renderTrailRecsContent(cached);
          } else {
            loadTrailRecs({ forceRefresh: false });
          }
        }

        recBtn.addEventListener("click", () => {
          if (state.atlasOpenTrailRecs.has(trail.rootId)) {
            state.atlasOpenTrailRecs.delete(trail.rootId);
            recsHost.hidden = true;
            recBtn.setAttribute("aria-expanded", "false");
            setLabelWithRobotIcon(recBtn, "Books & Videos");
          } else {
            state.atlasOpenTrailRecs.add(trail.rootId);
            recsHost.hidden = false;
            recBtn.setAttribute("aria-expanded", "true");
            setLabelWithRobotIcon(recBtn, "Hide Picks");
            loadTrailRecs({ forceRefresh: false });
          }
        });

        stack.append(card);
      }

      if (singleList.length > 0) {
        const singleBox = document.createElement("section");
        singleBox.className = "atlas-topics-table";
        if (visibleTrails.length > 0) {
          const sHead = document.createElement("div");
          sHead.className = "atlas-detail-section-head";
          const sLbl = document.createElement("span");
          sLbl.className = "related-table-label";
          sLbl.textContent = "Single Explorations";
          const sCnt = document.createElement("span");
          sCnt.className = "related-table-count";
          sCnt.textContent = String(singleList.length);
          sHead.append(sLbl, sCnt);
          singleBox.append(sHead);
        }
        const visibleSingles = singleList.slice(0, state.atlasPageLimit);
        for (const lesson of visibleSingles) {
          singleBox.append(buildFlatRow(lesson));
        }
        if (singleList.length > visibleSingles.length) {
          const remaining = singleList.length - visibleSingles.length;
          const moreBtn = document.createElement("button");
          moreBtn.type = "button";
          moreBtn.className = "atlas-load-more";
          moreBtn.textContent = `Show more (${remaining} remaining)`;
          moreBtn.addEventListener("click", () => {
            state.atlasPageLimit += 40;
            renderAtlasTopicsList();
          });
          singleBox.append(moreBtn);
        }
        stack.append(singleBox);
      }

      els.atlasTopicsList.append(stack);
    },
    { focusContainer: els.panelAtlas },
  );
}

export function formatShelfMetaParts(item) {
  const meta = item && typeof item.meta === "object" && item.meta ? item.meta : {};
  return {
    year: String(meta.year || "").trim(),
    duration: String(meta.duration || "").trim(),
    angle: String(meta.angle || "").trim(),
  };
}

function syncShelfStats() {
  if (!state.atlas) return;
  const shelf = Array.isArray(state.atlas.shelf) ? state.atlas.shelf : [];
  state.atlas.stats = state.atlas.stats || {};
  state.atlas.stats.shelf_saved = shelf.filter((s) => s.status === "saved").length;
  state.atlas.stats.shelf_done = shelf.filter((s) => s.status === "done").length;
  syncAtlasShelfToggle();
  syncShelfStatusLabels();
}

function populateShelfDomainSelect() {
  if (!els.shelfAddDomain) return;
  const prev = els.shelfAddDomain.value || "general";
  els.shelfAddDomain.replaceChildren();
  const seen = new Set();
  const addOpt = (key, name) => {
    const cleanKey = String(key || "").trim().toLowerCase();
    if (!cleanKey || seen.has(cleanKey)) return;
    seen.add(cleanKey);
    const opt = document.createElement("option");
    opt.value = cleanKey;
    opt.textContent = String(name || cleanKey);
    els.shelfAddDomain.append(opt);
  };
  addOpt("general", "General");
  for (const dom of state.domainsAll || []) {
    addOpt(dom.key, dom.name);
  }
  for (const dom of state.atlas?.domains || []) {
    addOpt(dom.domain_key, dom.domain_name);
  }
  els.shelfAddDomain.value = seen.has(prev) ? prev : "general";
}

function setShelfAddKind(kind) {
  const clean = kind === "video" ? "video" : "book";
  state.shelfAddKind = clean;
  if (els.shelfAddKindBook) els.shelfAddKindBook.setAttribute("aria-pressed", String(clean === "book"));
  if (els.shelfAddKindVideo) els.shelfAddKindVideo.setAttribute("aria-pressed", String(clean === "video"));
  if (els.shelfAddCreatorLabel) {
    els.shelfAddCreatorLabel.textContent = clean === "video" ? "Channel" : "Author";
  }
  if (els.shelfAddCreator) {
    els.shelfAddCreator.placeholder = clean === "video" ? "e.g. Smarthistory" : "e.g. John Berger";
  }
  if (els.shelfAddMetaPrimaryLabel) {
    els.shelfAddMetaPrimaryLabel.textContent = clean === "video" ? "Duration" : "Year";
  }
  if (els.shelfAddMetaPrimary) {
    els.shelfAddMetaPrimary.placeholder = clean === "video" ? "e.g. 42:15" : "e.g. 1972";
  }
}

function setShelfAddOpen(open) {
  state.shelfAddOpen = Boolean(open);
  if (els.shelfAddPanel) els.shelfAddPanel.hidden = !state.shelfAddOpen;
  if (els.shelfAddToggleBtn) {
    els.shelfAddToggleBtn.setAttribute("aria-expanded", String(state.shelfAddOpen));
  }
  if (state.shelfAddOpen) {
    populateShelfDomainSelect();
    setShelfAddKind(state.shelfAddKind);
    focusIfFinePointer(els.shelfAddTitle);
  }
}

export function renderShelfList() {
  syncShelfStatusLabels();
  preserveViewportState(
    els.workspaceMain,
    () => {
      const allShelf = state.atlas?.shelf || [];
      const items = allShelf.filter((item) => {
        if (state.shelfKindFilter && item.kind !== state.shelfKindFilter) return false;
        if (state.shelfStatusFilter && item.status !== state.shelfStatusFilter) return false;
        return true;
      });
      els.shelfList.replaceChildren();
      if (!items.length) {
        const empty = document.createElement("div");
        empty.className = "empty-card";
        const h = document.createElement("h2");
        h.textContent = allShelf.length ? "No matching shelf items" : "Your Reading & Watch Shelf is empty";
        const p = document.createElement("p");
        p.className = "muted";
        p.textContent = allShelf.length
          ? "Try a different filter or add a new book or video."
          : "Save picks from any lesson or add your own.";
        empty.append(h, p);
        if (!state.shelfAddOpen) {
          const actions = document.createElement("div");
          actions.className = "empty-actions";
          const addBtn = document.createElement("button");
          addBtn.type = "button";
          addBtn.className = "btn btn-secondary btn-sm";
          const lbl = document.createElement("span");
          lbl.textContent = "Add item";
          addBtn.append(makeUiIcon("plus"), lbl);
          addBtn.addEventListener("click", () => setShelfAddOpen(true));
          actions.append(addBtn);
          empty.append(actions);
        }
        els.shelfList.append(empty);
        return;
      }

      for (const item of items) {
        const isDone = item.status === "done";
        const row = document.createElement("article");
        row.className = `shelf-row${isDone ? " is-done" : ""}`;
        row.dataset.shelfId = item.id;

        const main = document.createElement("div");
        main.className = "shelf-row-main";

        const cb = document.createElement("button");
        cb.type = "button";
        cb.className = "shelf-check-btn";
        cb.setAttribute("role", "checkbox");
        cb.setAttribute("aria-checked", String(isDone));
        cb.dataset.focusKey = `shelf-cb:${item.id}`;
        cb.setAttribute("aria-label", `Mark ${item.title} ${isDone ? "to read" : "done"}`);
        cb.append(makeUiIcon("check"));
        cb.addEventListener("click", async () => {
          const nextStatus = item.status === "done" ? "saved" : "done";
          cb.disabled = true;
          try {
            const res = await apiJson(`/api/shelf/${encodeURIComponent(item.id)}`, {
              method: "PATCH",
              body: { status: nextStatus },
            });
            item.status = res.item.status;
            syncShelfStats();
            renderShelfList();
          } catch (err) {
            cb.disabled = false;
            showToast(err.message);
          }
        });

        const safeThumb = safeThumbnailUrl(item.thumbnail_url);
        let thumbEl = null;
        if (safeThumb) {
          const img = document.createElement("img");
          img.src = safeThumb;
          img.alt = "";
          img.loading = "lazy";
          img.decoding = "async";
          if (!safeThumb.startsWith("/")) {
            img.referrerPolicy = "no-referrer";
          }
          img.className = item.kind === "video" ? "shelf-thumb video-thumb" : "shelf-thumb";
          img.addEventListener("error", () => img.remove());
          thumbEl = img;
        }

        const textCol = document.createElement("div");
        textCol.className = "shelf-row-copy";

        const metaParts = formatShelfMetaParts(item);

        const metaTop = document.createElement("div");
        metaTop.className = "shelf-meta-row muted tiny";
        const kindBadge = document.createElement("span");
        kindBadge.className = item.kind === "book" ? "badge" : "pill pill-accent";
        kindBadge.textContent = item.kind === "book" ? "Book" : "Video";
        metaTop.append(kindBadge);

        const metaBits = [item.creator, metaParts.year, metaParts.duration, item.domain_name].filter(
          Boolean,
        );
        if (!item.lesson_id && item.lesson_title) {
          metaBits.push(item.lesson_title);
        }
        if (metaBits.length > 0) {
          const metaText = document.createElement("span");
          metaText.textContent = metaBits.join(" · ");
          metaTop.append(metaText);
        }
        if (metaParts.angle) {
          const angleBadge = document.createElement("span");
          angleBadge.className = "badge";
          angleBadge.textContent = metaParts.angle;
          metaTop.append(angleBadge);
        }
        textCol.append(metaTop);

        const href = safeExternalUrl(item.url);
        const titleEl = href ? document.createElement("a") : document.createElement("strong");
        titleEl.className = "rec-card-title shelf-item-title";
        titleEl.textContent = item.title;
        if (href && titleEl instanceof HTMLAnchorElement) {
          titleEl.href = href;
          titleEl.target = "_blank";
          titleEl.rel = "noopener noreferrer";
        }
        textCol.append(titleEl);

        if (item.lesson_id) {
          const srcWrap = document.createElement("div");
          srcWrap.className = "shelf-source-wrap";
          const lessonBtn = document.createElement("button");
          lessonBtn.type = "button";
          lessonBtn.className = "shelf-source-link";
          lessonBtn.dataset.focusKey = `shelf-lsn:${item.id}`;
          const lsnLabel = item.lesson_title || "Source lesson";
          lessonBtn.setAttribute("aria-label", `From ${lsnLabel}`);
          const lsnSpan = document.createElement("span");
          lsnSpan.textContent = `From ${lsnLabel}`;
          lessonBtn.append(lsnSpan, makeUiIcon("arrow-right", "shelf-source-arrow"));
          lessonBtn.addEventListener("click", () => appHooks.openLesson(item.lesson_id));
          srcWrap.append(lessonBtn);
          textCol.append(srcWrap);
        }

        if (item.why) {
          const why = document.createElement("p");
          why.className = "shelf-why tiny";
          why.textContent = item.why;
          textCol.append(why);
        }

        const isEditingNote = state.shelfEditingNoteId === item.id;
        if (isEditingNote) {
          const noteForm = document.createElement("form");
          noteForm.className = "shelf-note-form";
          noteForm.autocomplete = "off";

          const noteId = `shelf-note-input-${item.id}`;
          const noteLabel = document.createElement("label");
          noteLabel.className = "visually-hidden";
          noteLabel.htmlFor = noteId;
          noteLabel.textContent = `Personal note for ${item.title}`;

          const noteInput = disableAutofill(document.createElement("textarea"));
          noteInput.id = noteId;
          noteInput.className = "shelf-note-textarea";
          noteInput.rows = 2;
          noteInput.maxLength = 500;
          noteInput.placeholder = "Add a personal reflection or takeaway...";
          noteInput.value = item.note || "";

          const noteBtns = document.createElement("div");
          noteBtns.className = "shelf-note-actions";

          const cancelBtn = document.createElement("button");
          cancelBtn.type = "button";
          cancelBtn.className = "btn btn-ghost btn-sm";
          const cancelSpan = document.createElement("span");
          cancelSpan.textContent = "Cancel";
          cancelBtn.append(cancelSpan);
          cancelBtn.addEventListener("click", () => {
            state.shelfEditingNoteId = "";
            renderShelfList();
          });

          const saveBtn = document.createElement("button");
          saveBtn.type = "submit";
          saveBtn.className = "btn btn-primary btn-sm";
          const saveSpan = document.createElement("span");
          saveSpan.textContent = "Save note";
          saveBtn.append(saveSpan);

          noteBtns.append(cancelBtn, saveBtn);
          noteForm.append(noteLabel, noteInput, noteBtns);

          noteInput.addEventListener("keydown", (ev) => {
            if (ev.key === "Escape") {
              ev.preventDefault();
              state.shelfEditingNoteId = "";
              renderShelfList();
            } else if ((ev.metaKey || ev.ctrlKey) && ev.key === "Enter" && !ev.isComposing) {
              ev.preventDefault();
              noteForm.requestSubmit();
            }
          });

          noteForm.addEventListener("submit", async (ev) => {
            ev.preventDefault();
            saveBtn.disabled = true;
            saveSpan.textContent = "Saving...";
            try {
              const nextNote = noteInput.value.trim();
              const res = await apiJson(`/api/shelf/${encodeURIComponent(item.id)}`, {
                method: "PATCH",
                body: { note: nextNote },
              });
              item.note = res.item.note;
              state.shelfEditingNoteId = "";
              renderShelfList();
              showToast(nextNote ? "Note saved." : "Note cleared.", { durationMs: 2200 });
            } catch (err) {
              saveBtn.disabled = false;
              saveSpan.textContent = "Save note";
              showToast(err.message, { tone: "danger" });
            }
          });

          textCol.append(noteForm);
          requestAnimationFrame(() => focusIfFinePointer(noteInput));
        } else if (item.note) {
          const noteBlock = document.createElement("div");
          noteBlock.className = "shelf-note-block";
          const noteText = document.createElement("p");
          noteText.className = "shelf-note-text";
          noteText.textContent = item.note;
          noteBlock.append(noteText);
          textCol.append(noteBlock);
        }

        if (thumbEl) {
          main.append(cb, thumbEl, textCol);
        } else {
          main.append(cb, textCol);
        }

        const actions = document.createElement("div");
        actions.className = "shelf-row-actions";

        if (!isEditingNote) {
          const noteBtn = document.createElement("button");
          noteBtn.type = "button";
          noteBtn.className = "btn btn-ghost btn-sm";
          noteBtn.dataset.focusKey = `shelf-note:${item.id}`;
          noteBtn.setAttribute(
            "aria-label",
            `${item.note ? "Edit" : "Add"} note for ${item.title}`,
          );
          const noteSpan = document.createElement("span");
          noteSpan.textContent = item.note ? "Edit note" : "Add note";
          noteBtn.append(makeUiIcon("edit"), noteSpan);
          noteBtn.addEventListener("click", () => {
            state.shelfEditingNoteId = item.id;
            renderShelfList();
          });
          actions.append(noteBtn);
        }

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-danger-ghost btn-sm";
        delBtn.dataset.focusKey = `shelf-del:${item.id}`;
        delBtn.setAttribute("aria-label", `Remove ${item.title}`);
        const delSpan = document.createElement("span");
        delSpan.textContent = "Remove";
        delBtn.append(delSpan);
        delBtn.addEventListener("click", () => {
          const prevShelf = state.atlas.shelf.slice();
          state.atlas.shelf = state.atlas.shelf.filter((s) => s.id !== item.id);
          if (state.shelfEditingNoteId === item.id) state.shelfEditingNoteId = "";
          syncShelfStats();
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
              syncShelfStats();
              renderShelfList();
            },
          });
        });

        actions.append(delBtn);
        row.append(main, actions);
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
  if (els.atlasFilterToggleBtn) {
    els.atlasFilterToggleBtn.addEventListener("click", () => {
      state.atlasFiltersOpen = !state.atlasFiltersOpen;
      syncAtlasFilterDrawerUI();
    });
  }
  els.atlasSearchInput.addEventListener("input", () => {
    state.atlasPageLimit = 40;
    renderAtlasTopicsList();
    updateHash();
  });
  els.atlasLayoutTrails.addEventListener("click", () => {
    if (state.atlasLayout === "trails") return;
    state.atlasLayout = "trails";
    syncAtlasControlsUI();
    renderAtlasTopicsList();
    updateHash();
  });
  els.atlasLayoutRecent.addEventListener("click", () => {
    if (state.atlasLayout === "recent") return;
    state.atlasLayout = "recent";
    syncAtlasControlsUI();
    renderAtlasTopicsList();
    updateHash();
  });
  els.atlasStatusFilters.querySelectorAll("[data-atlas-status]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.atlasStatusFilter = /** @type {HTMLElement} */ (btn).dataset.atlasStatus || "";
      state.atlasPageLimit = 40;
      syncAtlasControlsUI();
      renderAtlasTopicsList();
      updateHash();
    });
  });
  els.atlasDomainRecBtn.addEventListener("click", () => {
    if (state.atlasDomainFilter) {
      loadDomainRecommendations(state.atlasDomainFilter, { forceRefresh: false });
    }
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
      els.shelfStatusFilters.querySelectorAll("[data-shelf-status]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      renderShelfList();
    });
  });

  if (els.shelfAddToggleBtn) {
    els.shelfAddToggleBtn.addEventListener("click", () => {
      setShelfAddOpen(!state.shelfAddOpen);
    });
  }
  if (els.shelfAddCancelBtn) {
    els.shelfAddCancelBtn.addEventListener("click", () => {
      setShelfAddOpen(false);
    });
  }
  if (els.shelfAddKindToggle) {
    els.shelfAddKindToggle.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-add-kind]");
      if (!btn) return;
      setShelfAddKind(btn.dataset.addKind);
    });
  }
  if (els.shelfAddForm) {
    els.shelfAddForm.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const title = (els.shelfAddTitle.value || "").trim();
      if (!title) {
        focusIfFinePointer(els.shelfAddTitle);
        return;
      }
      const rawUrl = (els.shelfAddUrl.value || "").trim();
      const cleanUrl = rawUrl ? safeExternalUrl(rawUrl) : "";
      if (rawUrl && !cleanUrl) {
        showToast("Enter a valid http:// or https:// link URL.", { tone: "danger" });
        focusIfFinePointer(els.shelfAddUrl);
        return;
      }
      const rawThumb = (els.shelfAddThumb.value || "").trim();
      const cleanThumb = rawThumb ? safeThumbnailUrl(rawThumb) : "";
      if (rawThumb && !cleanThumb) {
        showToast("Cover URL must start with http://, https://, or /.", { tone: "danger" });
        focusIfFinePointer(els.shelfAddThumb);
        return;
      }

      const kind = state.shelfAddKind === "video" ? "video" : "book";
      const primaryMeta = (els.shelfAddMetaPrimary.value || "").trim();
      const angle = (els.shelfAddAngle.value || "").trim();
      const meta = {};
      if (primaryMeta) {
        if (kind === "video") meta.duration = primaryMeta;
        else meta.year = primaryMeta;
      }
      if (angle) meta.angle = angle;

      const domainKey = els.shelfAddDomain.value || "general";
      const selectedOpt = els.shelfAddDomain.selectedOptions?.[0];
      const domainName = selectedOpt ? selectedOpt.textContent || "General" : "General";

      els.shelfAddSubmitBtn.disabled = true;
      const submitSpan = els.shelfAddSubmitBtn.querySelector("span");
      if (submitSpan) submitSpan.textContent = "Saving...";
      try {
        const res = await apiJson("/api/shelf", {
          method: "POST",
          body: {
            kind,
            title,
            creator: (els.shelfAddCreator.value || "").trim(),
            url: cleanUrl,
            thumbnail_url: cleanThumb,
            meta,
            domain_key: domainKey,
            domain_name: domainName,
            note: (els.shelfAddNote.value || "").trim(),
          },
        });
        const created = res.item;
        if (!state.atlas) {
          await loadAtlasData();
        } else if (created) {
          state.atlas.shelf = state.atlas.shelf || [];
          const existingIdx = state.atlas.shelf.findIndex((s) => s.id === created.id);
          if (existingIdx >= 0) {
            state.atlas.shelf[existingIdx] = created;
          } else {
            state.atlas.shelf.unshift(created);
          }
          if (state.shelfKindFilter && state.shelfKindFilter !== created.kind) {
            state.shelfKindFilter = "";
            els.shelfKindFilters.querySelectorAll(".tb-chip").forEach((b) => {
              b.setAttribute("aria-pressed", String((/** @type {HTMLElement} */ (b).dataset.shelfKind || "") === ""));
            });
          }
          if (state.shelfStatusFilter === "done" && created.status !== "done") {
            state.shelfStatusFilter = "";
            els.shelfStatusFilters.querySelectorAll("[data-shelf-status]").forEach((b) => {
              b.setAttribute("aria-pressed", String((/** @type {HTMLElement} */ (b).dataset.shelfStatus || "") === ""));
            });
          }
          syncShelfStats();
          renderShelfList();
        }
        els.shelfAddForm.reset();
        setShelfAddKind("book");
        setShelfAddOpen(false);
        showToast("Saved to your Shelf.", { tone: "ok", durationMs: 2400 });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      } finally {
        els.shelfAddSubmitBtn.disabled = false;
        if (submitSpan) submitSpan.textContent = "Save to Shelf";
      }
    });
  }
}
