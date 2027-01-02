/* Learn — Atlas Trails & Reading/Watch Shelf */

import {
  createCardActions,
  createOverflowButton,
  disableAutofill,
  focusIfFinePointer,
  preserveViewportState,
  showToast,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  els,
  makeUiIcon,
  openConfirmDialog,
  queueUndoableDelete,
  safeExternalUrl,
  safeThumbnailUrl,
} from "../dom.js";
import { openArtifactDialog } from "../modals/media_artifact.js";
import { openShareDialog } from "../modals/share_domains.js";
import { updateHash } from "../nav.js";
import { appHooks, state } from "../state.js";
import { generateRecommendationsFor, renderRecommendationsInto } from "./recommendations.js";

export async function loadAtlasData() {
  setAtlasSubView(state.atlasView);
  try {
    state.atlas = await apiJson("/api/atlas");
    hydrateAtlasRecCaches(state.atlas?.recent_recommendations || []);
    renderAtlas();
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
  els.atlasTopBar.hidden = false;
  els.atlasTrailsView.hidden = clean !== "trails";
  els.atlasShelfView.hidden = clean !== "shelf";
  syncAtlasShelfToggle();
  updateHash();
}

async function deleteLessonFromAtlas(lesson) {
  const ok = await openConfirmDialog({
    title: "Delete lesson?",
    message: `Delete “${lesson.title}” and its sections, visuals, and quiz? Your saved flashcards remain in Memory.`,
    confirmLabel: "Delete",
  });
  if (!ok) return;
  try {
    await apiJson(`/api/lessons/${encodeURIComponent(lesson.id)}`, { method: "DELETE" });
    if (state.continueLesson?.id === lesson.id) state.continueLesson = null;
    if (state.activeLesson?.id === lesson.id) state.activeLesson = null;
    await loadAtlasData();
    showToast("Lesson deleted.", { durationMs: 2500 });
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

/**
 * Build an optional Visual badge/pill button cleanly inside a topic or trail row body.
 * @param {any} lesson
 * @returns {HTMLButtonElement | null}
 */
function buildAtlasVisualPill(lesson) {
  const arts = Array.isArray(lesson?.artifacts) ? lesson.artifacts : [];
  if (!arts.length) return null;
  const visBtn = document.createElement("button");
  visBtn.type = "button";
  visBtn.className = "atlas-visual-pill no-print";
  visBtn.setAttribute(
    "aria-label",
    `Open interactive visual ${arts[0].title || ""} for ${lesson.title}`.replace(/\s+/g, " ").trim(),
  );
  visBtn.title = arts[0].title ? `Visual: ${arts[0].title}` : "Open interactive visual";
  const visLbl = document.createElement("span");
  visLbl.textContent = arts.length > 1 ? `${arts.length} Visuals` : "Visual";
  visBtn.append(visLbl);
  visBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    openArtifactDialog(lesson, arts[0]);
  });
  return visBtn;
}

/**
 * Build canonical `.tb-card-actions` for a standalone Atlas topic row (2 actions, zero overflow).
 * @param {any} lesson
 * @returns {HTMLDivElement}
 */
function buildAtlasTopicRowActions(lesson) {
  /** @type {import("toolbox-ui").CardPrimaryAction[]} */
  const primary = [
    {
      label: "Share",
      icon: "share",
      ariaLabel: `Share ${lesson.title}`,
      title: "Share",
      dataset: { focusKey: `atlas-share:${lesson.id}` },
      onClick: () => openShareDialog({ lesson }),
    },
    {
      label: "Delete",
      icon: "trash",
      variant: "danger",
      ariaLabel: `Delete ${lesson.title}`,
      title: "Delete",
      dataset: { focusKey: `atlas-del:${lesson.id}` },
      onClick: () => deleteLessonFromAtlas(lesson),
    },
  ];
  return createCardActions({
    primary,
    ariaLabel: `Actions for ${lesson.title}`,
    className: "atlas-row-actions no-print",
  });
}

/**
 * Build a compact shared `⋯` overflow menu button for a dense Folgezettel trail node row.
 * @param {any} lesson
 * @returns {HTMLButtonElement}
 */
function buildTrailNodeOverflowButton(lesson) {
  /** @type {import("toolbox-ui").ActionMenuItem[]} */
  const items = [
    {
      label: "Share",
      icon: "share",
      onSelect: () => openShareDialog({ lesson }),
    },
    { divider: true },
    {
      label: "Delete",
      icon: "trash",
      tone: "danger",
      onSelect: () => deleteLessonFromAtlas(lesson),
    },
  ];
  const btn = createOverflowButton({
    items,
    ariaLabel: `Actions for ${lesson.title}`,
    title: "More actions",
    className: "trail-node-more-btn no-print",
  });
  btn.dataset.focusKey = `trail-more:${lesson.id}`;
  return btn;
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
        const row = document.createElement("div");
        row.className = "atlas-topic-row";

        const openBtn = document.createElement("button");
        openBtn.type = "button";
        openBtn.className = "atlas-row-open";
        openBtn.dataset.focusKey = `atlas:${lesson.id}`;
        openBtn.addEventListener("click", () =>
          appHooks.openLesson(lesson.id, { fromTab: "atlas" }),
        );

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

        openBtn.append(copy, right);
        const rowMain = document.createElement("div");
        rowMain.className = "atlas-row-main";
        rowMain.append(openBtn);
        const visualPill = buildAtlasVisualPill(lesson);
        if (visualPill) rowMain.append(visualPill);
        row.append(rowMain, buildAtlasTopicRowActions(lesson));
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
          const row = document.createElement("div");
          row.className = "trail-node-row";
          row.dataset.depth = String(clampedDepth);
          row.style.setProperty("--depth", String(clampedDepth));

          const openBtn = document.createElement("button");
          openBtn.type = "button";
          openBtn.className = "trail-node-open";
          openBtn.dataset.focusKey = `atlas:${lsn.id}`;
          openBtn.addEventListener("click", () =>
            appHooks.openLesson(lsn.id, { fromTab: "atlas" }),
          );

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

          openBtn.append(main, right);
          const nodeBody = document.createElement("div");
          nodeBody.className = "trail-node-body";
          nodeBody.append(openBtn);
          const visualPill = buildAtlasVisualPill(lsn);
          if (visualPill) nodeBody.append(visualPill);
          row.append(nodeBody, buildTrailNodeOverflowButton(lsn));
          list.append(row);
        }
        card.append(list);

        const isRecsOpen = state.atlasOpenTrailRecs.has(trail.rootId);
        const recsHost = document.createElement("div");
        recsHost.className = "tb-card-drawer trail-recs-panel";
        recsHost.hidden = !isRecsOpen;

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

        /** @type {import("toolbox-ui").CardPrimaryAction[]} */
        const trailPrimary = [
          {
            label: isRecsOpen ? "Hide Picks" : "Books & Videos",
            icon: "robot",
            variant: "ai",
            active: isRecsOpen,
            className: "trail-recs-toggle-btn",
            onClick: (_ev, btn) => {
              if (state.atlasOpenTrailRecs.has(trail.rootId)) {
                state.atlasOpenTrailRecs.delete(trail.rootId);
                recsHost.hidden = true;
                btn.setAttribute("aria-expanded", "false");
                btn.classList.remove("is-active");
                const lblSpan = btn.querySelector("span");
                if (lblSpan) lblSpan.textContent = "Books & Videos";
              } else {
                state.atlasOpenTrailRecs.add(trail.rootId);
                recsHost.hidden = false;
                btn.setAttribute("aria-expanded", "true");
                btn.classList.add("is-active");
                const lblSpan = btn.querySelector("span");
                if (lblSpan) lblSpan.textContent = "Hide Picks";
                loadTrailRecs({ forceRefresh: false });
              }
            },
          },
          {
            label: `Share Trail (${trail.shareChainCount})`,
            icon: "share",
            onClick: () => {
              openShareDialog({
                lesson: trail.shareLeaf,
                includeTrail: true,
                trailCount: trail.shareChainCount,
              });
            },
          },
        ];

        const foot = createCardActions({
          primary: trailPrimary,
          ariaLabel: `Trail actions for ${nodes[0]?.lesson?.title || "trail"}`,
          className: "no-print",
        });
        const recBtn = /** @type {HTMLButtonElement | null} */ (
          foot.querySelector(".trail-recs-toggle-btn")
        );
        if (recBtn) recBtn.setAttribute("aria-expanded", String(isRecsOpen));

        card.append(foot, recsHost);

        stack.append(card);
      }

      if (singleList.length > 0) {
        const singleBox = document.createElement("section");
        singleBox.className = "atlas-topics-table";
        if (visibleTrails.length > 0) {
          const sHead = document.createElement("div");
          sHead.className = "atlas-section-head";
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
        const isVideo = item.kind === "video";
        const doneLabel = isVideo ? "Watched" : "Read";
        const doneTitle = isDone
          ? isVideo
            ? "Mark as unwatched"
            : "Mark as unread"
          : isVideo
            ? "Mark as watched"
            : "Mark as read";
        const doneAriaLabel = isDone
          ? `Mark ${item.title} as ${isVideo ? "unwatched" : "unread"}`
          : `Mark ${item.title} as ${isVideo ? "watched" : "read"}`;

        const row = document.createElement("article");
        row.className = `shelf-row${isDone ? " is-done" : ""}`;
        row.dataset.shelfId = item.id;

        const main = document.createElement("div");
        main.className = "shelf-row-main";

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
          lessonBtn.addEventListener("click", () =>
            appHooks.openLesson(item.lesson_id, { fromTab: "atlas" }),
          );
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
        if (!isEditingNote && item.note) {
          const noteBlock = document.createElement("div");
          noteBlock.className = "shelf-note-block";
          const noteText = document.createElement("p");
          noteText.className = "shelf-note-text";
          noteText.textContent = item.note;
          noteBlock.append(noteText);
          textCol.append(noteBlock);
        }

        if (thumbEl) {
          main.append(thumbEl, textCol);
        } else {
          main.append(textCol);
        }

        /** @type {import("toolbox-ui").CardPrimaryAction[]} */
        const shelfPrimary = [
          {
            label: doneLabel,
            icon: "check",
            active: isDone,
            pressed: isDone,
            className: "shelf-done-btn",
            ariaLabel: doneAriaLabel,
            title: doneTitle,
            dataset: { focusKey: `shelf-done:${item.id}` },
            onClick: async (_ev, btn) => {
              const nextStatus = item.status === "done" ? "saved" : "done";
              btn.disabled = true;
              try {
                const res = await apiJson(`/api/shelf/${encodeURIComponent(item.id)}`, {
                  method: "PATCH",
                  body: { status: nextStatus },
                });
                item.status = res.item.status;
                syncShelfStats();
                renderShelfList();
              } catch (err) {
                btn.disabled = false;
                showToast(err.message);
              }
            },
          },
          {
            label: item.note ? "Edit note" : "Add note",
            icon: "edit",
            active: isEditingNote,
            className: "shelf-note-toggle-btn",
            ariaLabel: `${item.note ? "Edit" : "Add"} note for ${item.title}`,
            dataset: { focusKey: `shelf-note:${item.id}` },
            onClick: () => {
              state.shelfEditingNoteId = isEditingNote ? "" : item.id;
              renderShelfList();
            },
          },
          {
            label: "",
            icon: "trash",
            variant: "danger",
            ariaLabel: `Remove ${item.title} from shelf`,
            title: "Remove from shelf",
            dataset: { focusKey: `shelf-del:${item.id}` },
            onClick: () => {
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
            },
          },
        ];

        const actions = createCardActions({
          primary: shelfPrimary,
          ariaLabel: `Actions for ${item.title}`,
          className: "no-print",
        });
        const noteToggleBtn = /** @type {HTMLButtonElement | null} */ (
          actions.querySelector(".shelf-note-toggle-btn")
        );
        if (noteToggleBtn) noteToggleBtn.setAttribute("aria-expanded", String(isEditingNote));

        if (isEditingNote) {
          const noteDrawer = document.createElement("div");
          noteDrawer.className = "tb-card-drawer shelf-note-drawer no-print";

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

          noteDrawer.append(noteForm);
          row.append(main, actions, noteDrawer);
          requestAnimationFrame(() => focusIfFinePointer(noteInput));
        } else {
          row.append(main, actions);
        }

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
