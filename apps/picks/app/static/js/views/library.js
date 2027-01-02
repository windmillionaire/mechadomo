/* Picks — Library Tab: In Progress Stack, Draw 3 Picker, 1-Tap Finish & Rate, Sort & Undo */

import {
  createCardActions,
  openShareModal,
  preserveViewportState,
  safeHttpUrl,
  showToast,
  showUndoToast,
  sortRows,
  swapPanel,
  tbIcon,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { $, buildCoverMonogramTile, parseLengthValue, setCountBadge } from "../dom.js";
import { RATING_TIERS, SHORT_LIMITS, STACK_CAPS, appHooks, state } from "../state.js";

function stackLabel() {
  return "In Progress";
}

function stackShortLabel() {
  return "In Progress";
}

function currentStackCap() {
  return Number(state.stackCap) || STACK_CAPS[state.medium] || 3;
}

/**
 * Client-side sort helper powered by CORE-2 `sortRows`, mirroring backend `GET /api/library?sort=`.
 */
export function sortLibraryItems(items, sortMode = state.shelfSort, medium = state.medium) {
  const list = Array.isArray(items) ? [...items] : [];
  if (list.length <= 1) return list;
  const mode = String(sortMode || "").trim().toLowerCase();
  if (mode === "shortest") {
    return sortRows(list, {
      type: "number",
      direction: "ascending",
      getValue: (it) => parseLengthValue(it?.runtime_or_pages, it?.medium || medium),
    });
  }
  if (mode === "year") {
    return sortRows(list, {
      key: "release_year",
      type: "number",
      direction: "ascending",
    });
  }
  if (mode === "title") {
    return sortRows(list, {
      key: "title",
      type: "text",
      direction: "ascending",
    });
  }
  if (mode === "recent") {
    return sortRows(list, {
      key: "created_at",
      type: "date",
      direction: "descending",
    });
  }
  return list;
}

function syncSortSelectOptions() {
  const sel = $("shelf-sort-select");
  if (!sel) return;
  const allowDefault = state.shelfStatus === "consumed" || state.shelfStatus === "all";
  const defaultOpt = sel.querySelector('option[value=""]');
  if (defaultOpt) {
    defaultOpt.hidden = !allowDefault;
    defaultOpt.disabled = !allowDefault;
  }
  if (!allowDefault && !state.shelfSort) {
    state.shelfSort = "recent";
  }
  if (sel.value !== state.shelfSort) {
    sel.value = state.shelfSort;
  }
}

export function updateCountsUi() {
  const counts = state.taste?.counts || { want: 0, consumed: 0, passed: 0 };
  for (const id of ["desktop-want-badge", "mobile-want-badge"]) {
    const wantBadge = $(id);
    if (wantBadge) {
      setCountBadge(wantBadge, counts.want);
      wantBadge.hidden = counts.want === 0;
    }
  }
  setCountBadge($("pill-want-count"), counts.want);
  setCountBadge($("pill-consumed-count"), counts.consumed);
  setCountBadge($("pill-passed-count"), counts.passed);
  const sub = $("shelf-subheading");
  if (sub) {
    const word = state.medium === "book" ? "books" : "movies";
    sub.textContent = `${state.taste?.total || 0} ${word} tracked (${counts.consumed} ${state.medium === "book" ? "read" : "watched"}, ${counts.want} up next)`;
  }
}

export function renderShelfFilterControls() {
  syncSortSelectOptions();
  const showRating = state.shelfStatus === "consumed" || state.shelfStatus === "all";
  if (!showRating && state.shelfRating) state.shelfRating = "";

  const ratingWrap = $("shelf-rating-pills");
  if (ratingWrap) {
    ratingWrap.hidden = !showRating;
    ratingWrap.replaceChildren();
    if (showRating) {
      for (const r of RATING_TIERS) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "shelf-rating-chip";
        btn.dataset.ratingTier = r.tier;
        btn.setAttribute("aria-pressed", String(state.shelfRating === r.value));
        const em = document.createElement("span");
        em.className = "rating-emoji";
        em.setAttribute("aria-hidden", "true");
        em.textContent = r.emoji;
        const lbl = document.createElement("span");
        lbl.textContent = r.value;
        btn.append(em, lbl);
        btn.addEventListener("click", () => {
          state.shelfRating = state.shelfRating === r.value ? "" : r.value;
          renderShelfFilterControls();
          loadShelf();
        });
        ratingWrap.append(btn);
      }
    }
  }

  const genreWrap = $("shelf-genre-pills");
  if (genreWrap) {
    genreWrap.replaceChildren();
    const rawGenres = Array.isArray(state.shelfGenres)
      ? state.shelfGenres
      : state.taste?.genres_by_status?.[state.shelfStatus] || [];
    const genres = [...rawGenres];
    if (state.shelfGenre && !genres.some((g) => g.name === state.shelfGenre)) {
      genres.unshift({ name: state.shelfGenre, count: 0 });
    }
    genreWrap.hidden = genres.length === 0;
    for (const g of genres) {
      const btn = document.createElement("button");
      btn.type = "button";
      const active = state.shelfGenre === g.name;
      btn.className = "tb-chip";
      btn.setAttribute("aria-pressed", String(active));
      const lbl = document.createElement("span");
      lbl.textContent = g.name;
      const cnt = document.createElement("span");
      cnt.className = "genre-chip-count num";
      cnt.textContent = String(g.count);
      btn.append(lbl, cnt);
      btn.addEventListener("click", () => {
        state.shelfGenre = state.shelfGenre === g.name ? "" : g.name;
        renderShelfFilterControls();
        loadShelf();
      });
      genreWrap.append(btn);
    }
  }

  const activeCount = (state.shelfRating ? 1 : 0) + (state.shelfGenre ? 1 : 0);
  const hasAnyFilterChoices = showRating || (genreWrap && !genreWrap.hidden);
  const toggleBtn = $("shelf-filters-toggle-btn");
  const drawer = $("shelf-filters-drawer");
  const badge = $("shelf-filters-badge");
  const footer = $("shelf-filters-footer");
  if (toggleBtn) {
    toggleBtn.classList.toggle("has-filters", activeCount > 0);
    toggleBtn.disabled = !hasAnyFilterChoices;
    if (!hasAnyFilterChoices && drawer && !drawer.hidden) {
      drawer.hidden = true;
      toggleBtn.setAttribute("aria-expanded", "false");
    }
  }
  if (badge) {
    setCountBadge(badge, activeCount);
    badge.hidden = activeCount === 0;
  }
  if (footer) footer.hidden = activeCount === 0;
}

async function refreshTasteCountsOnly() {
  try {
    const t = await apiJson(`/api/taste?medium=${encodeURIComponent(state.medium)}`);
    state.taste = t.taste;
    state.trails = t.trails || state.trails;
    state.sync = t.sync || state.sync;
    updateCountsUi();
    appHooks.renderSyncBadges?.();
  } catch {
    // non-fatal background refresh
  }
}

export async function loadShelf() {
  syncSortSelectOptions();
  const params = new URLSearchParams({ medium: state.medium, limit: "300" });
  if (state.shelfStatus !== "all") params.set("status", state.shelfStatus);
  if (state.shelfRating) params.set("rating", state.shelfRating);
  if (state.shelfGenre) params.set("genre", state.shelfGenre);
  if (state.shelfSearch.trim()) params.set("search", state.shelfSearch.trim());
  if (state.shelfSort) params.set("sort", state.shelfSort);
  try {
    const data = await apiJson(`/api/library?${params.toString()}`);
    state.shelfItems = data.items || [];
    state.shelfGenres = data.genres || [];
    state.stackCap = Number(data.stack_cap) || STACK_CAPS[state.medium] || 3;
    state.stackItems = sortRows(data.stack_items || [], {
      key: "stack_rank",
      type: "number",
      direction: "ascending",
    });
    if (state.shelfStatus === "want") {
      const pinnedIds = new Set(state.stackItems.map((it) => it.id));
      const unpinnedNow = state.shelfItems.filter((it) => !pinnedIds.has(it.id) && it.stack_rank == null);
      if (!state.shelfSearch.trim() && !state.shelfGenre) {
        state.unpinnedWantPool = unpinnedNow;
      } else if (!state.unpinnedWantPool.length) {
        state.unpinnedWantPool = unpinnedNow;
      }
    }
    renderShelfFilterControls();
    renderShelfList();
  } catch (err) {
    showToast(err.message || "Could not load library.", { tone: "danger" });
  }
}

function makeStackCoverPlaceholder(item) {
  return buildCoverMonogramTile(item, { className: "stack-cover-placeholder" });
}

function makeStackCover(item) {
  const coverUrl = safeHttpUrl(item.cover_url);
  if (!coverUrl) return makeStackCoverPlaceholder(item);
  const img = document.createElement("img");
  img.className = "stack-cover-thumb";
  img.src = coverUrl;
  img.alt = `${item.title} cover`;
  img.loading = "lazy";
  img.onerror = () => img.replaceWith(makeStackCoverPlaceholder(item));
  return img;
}

async function pinItemToStack(item) {
  const cap = currentStackCap();
  const name = stackLabel();
  if (state.stackItems.length >= cap) {
    showToast(`${name} is full (${cap}/${cap}). Finish or shelve one item first.`, { tone: "warm" });
    return;
  }
  const maxRank = state.stackItems.reduce((acc, it) => Math.max(acc, Number(it.stack_rank) || 0), 0);
  try {
    const res = await apiJson(`/api/library/${encodeURIComponent(item.id)}`, {
      method: "PATCH",
      body: JSON.stringify({ stack_rank: maxRank + 1 }),
    });
    const updated = res.item;
    state.stackItems = sortRows(
      [...state.stackItems.filter((x) => x.id !== updated.id), updated],
      { key: "stack_rank", type: "number", direction: "ascending" },
    );
    state.shelfItems = state.shelfItems.map((x) => (x.id === updated.id ? updated : x));
    state.unpinnedWantPool = state.unpinnedWantPool.filter((x) => x.id !== updated.id);
    state.drawItemIds = state.drawItemIds.filter((id) => id !== updated.id);
    renderShelfList();
  } catch (err) {
    showToast(err.message || `Could not pin to ${name}.`, { tone: "warm" });
  }
}

async function shelveStackItem(item) {
  try {
    const res = await apiJson(`/api/library/${encodeURIComponent(item.id)}`, {
      method: "PATCH",
      body: JSON.stringify({ stack_rank: null, in_progress: false }),
    });
    const updated = res.item;
    if (state.finishingItemId === updated.id) {
      state.finishingItemId = "";
      state.finishingRating = "";
      state.finishingNote = "";
    }
    state.stackItems = state.stackItems.filter((x) => x.id !== updated.id);
    state.unpinnedWantPool = [
      updated,
      ...state.unpinnedWantPool.filter((x) => x.id !== updated.id),
    ];
    const hasItem = state.shelfItems.some((x) => x.id === updated.id);
    const hasFilter = Boolean(state.shelfSearch.trim() || state.shelfGenre);
    if (hasItem) {
      state.shelfItems = sortLibraryItems(
        state.shelfItems.map((x) => (x.id === updated.id ? updated : x)),
      );
    } else if (!hasFilter && state.shelfStatus === "want") {
      state.shelfItems = sortLibraryItems([updated, ...state.shelfItems]);
    }
    renderShelfList();
  } catch (err) {
    showToast(err.message || "Could not shelve item.", { tone: "danger" });
  }
}

async function toggleInProgress(item) {
  try {
    const res = await apiJson(`/api/library/${encodeURIComponent(item.id)}`, {
      method: "PATCH",
      body: JSON.stringify({ in_progress: !item.in_progress }),
    });
    const updated = res.item;
    state.stackItems = state.stackItems.map((x) => (x.id === updated.id ? updated : x));
    state.shelfItems = state.shelfItems.map((x) => (x.id === updated.id ? updated : x));
    renderShelfList();
  } catch (err) {
    showToast(err.message || "Could not update progress state.", { tone: "danger" });
  }
}

async function moveStackItem(item, delta) {
  const ordered = sortRows(state.stackItems, {
    key: "stack_rank",
    type: "number",
    direction: "ascending",
  });
  const idx = ordered.findIndex((x) => x.id === item.id);
  const targetIdx = idx + delta;
  if (idx < 0 || targetIdx < 0 || targetIdx >= ordered.length) return;
  const reordered = [...ordered];
  const [moved] = reordered.splice(idx, 1);
  reordered.splice(targetIdx, 0, moved);

  const updates = reordered.map((entry, i) => ({ item: entry, rank: i + 1 }));
  const changed = updates.filter((u) => Number(u.item.stack_rank) !== u.rank);
  try {
    const results = await Promise.all(
      changed.map((u) =>
        apiJson(`/api/library/${encodeURIComponent(u.item.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ stack_rank: u.rank }),
        }),
      ),
    );
    const byId = new Map(results.map((r) => [r.item.id, r.item]));
    state.stackItems = sortRows(
      reordered.map((entry) => byId.get(entry.id) || entry),
      { key: "stack_rank", type: "number", direction: "ascending" },
    );
    state.shelfItems = state.shelfItems.map((x) => byId.get(x.id) || x);
    renderShelfList();
  } catch (err) {
    showToast(err.message || "Could not reorder stack.", { tone: "danger" });
  }
}

function openFinishSlip(item) {
  state.finishingItemId = state.finishingItemId === item.id ? "" : item.id;
  state.finishingRating = "";
  state.finishingNote = "";
  renderShelfList();
}

async function submitFinishSlip(item, rating, rawNote) {
  const prev = {
    status: item.status,
    rating: item.rating || "",
    notes: item.notes || "",
    stack_rank: item.stack_rank ?? null,
    in_progress: Boolean(item.in_progress),
  };
  const wasPinned = prev.stack_rank !== null;
  const note = String(rawNote || "").trim();
  const nextNotes = note || item.notes || "";

  try {
    const res = await apiJson(`/api/library/${encodeURIComponent(item.id)}`, {
      method: "PATCH",
      body: JSON.stringify({
        status: "consumed",
        rating,
        notes: nextNotes,
        stack_rank: null,
        in_progress: false,
      }),
    });
    state.finishingItemId = "";
    state.finishingRating = "";
    state.finishingNote = "";
    state.stackItems = state.stackItems.filter((x) => x.id !== item.id);
    state.unpinnedWantPool = state.unpinnedWantPool.filter((x) => x.id !== item.id);
    state.drawItemIds = state.drawItemIds.filter((id) => id !== item.id);
    if (state.shelfStatus === "want") {
      state.shelfItems = state.shelfItems.filter((x) => x.id !== item.id);
    } else {
      state.shelfItems = state.shelfItems.map((x) => (x.id === item.id ? res.item : x));
    }
    renderShelfList();
    void refreshTasteCountsOnly();

    const verb = item.medium === "book" ? "Read" : "Watched";
    const verdict = rating || verb;
    const syncTarget = state.sync?.name || "connector";
    const suffix = res.sync_queued
      ? ` — syncing to ${syncTarget}.`
      : wasPinned
        ? ` — slot freed in ${stackLabel()}.`
        : ".";
    showUndoToast(`Logged "${item.title}" (${verdict})${suffix}`, {
      durationMs: 5000,
      tone: "ok",
      onUndo: async () => {
        try {
          await apiJson(`/api/library/${encodeURIComponent(item.id)}`, {
            method: "PATCH",
            body: JSON.stringify(prev),
          });
        } catch {
          // If the stack filled during the 5s undo window, restore cleanly to unpinned backlog.
          await apiJson(`/api/library/${encodeURIComponent(item.id)}`, {
            method: "PATCH",
            body: JSON.stringify({ ...prev, stack_rank: null, in_progress: false }),
          }).catch(() => undefined);
        }
        await Promise.all([loadShelf(), refreshTasteCountsOnly()]);
      },
    });
  } catch (err) {
    showToast(err.message || "Could not log item.", { tone: "danger" });
  }
}

function buildFinishSlip(item) {
  const slip = document.createElement("div");
  slip.className = "finish-slip";
  slip.setAttribute("role", "group");
  slip.setAttribute("aria-label", item.medium === "book" ? `Rate ${item.title}` : `Rate ${item.title}`);

  const rateRow = document.createElement("div");
  rateRow.className = "rating-strip finish-rating-row";

  let submitting = false;
  for (const r of RATING_TIERS) {
    const rb = document.createElement("button");
    rb.type = "button";
    rb.className = "rating-btn finish-rate-btn";
    rb.dataset.ratingTier = r.tier;
    const em = document.createElement("span");
    em.className = "rating-emoji";
    em.setAttribute("aria-hidden", "true");
    em.textContent = r.emoji;
    const text = document.createElement("span");
    text.textContent = r.value;
    rb.append(em, text);
    rb.addEventListener("click", async () => {
      if (submitting) return;
      submitting = true;
      for (const child of rateRow.querySelectorAll("button")) {
        child.disabled = true;
      }
      try {
        await submitFinishSlip(item, r.value, "");
      } finally {
        submitting = false;
        for (const child of rateRow.querySelectorAll("button")) {
          child.disabled = false;
        }
      }
    });
    rateRow.append(rb);
  }

  slip.append(rateRow);
  return slip;
}

function hasActiveNextFilter() {
  return Boolean(state.shelfSearch.trim() || state.shelfGenre);
}

function renderNightstandStack() {
  const section = $("nightstand-section");
  const grid = $("nightstand-grid");
  if (!section || !grid) return;

  const isNext = state.shelfStatus === "want";
  const hasActiveFilter = hasActiveNextFilter();
  const hasAnyNext =
    state.stackItems.length > 0 ||
    state.unpinnedWantPool.length > 0 ||
    state.shelfItems.some((it) => it.status === "want");
  section.hidden = !isNext || hasActiveFilter || !hasAnyNext;
  if (section.hidden) return;

  const isBook = state.medium === "book";
  const cap = currentStackCap();
  const pinned = sortRows(state.stackItems, {
    key: "stack_rank",
    type: "number",
    direction: "ascending",
  });

  const heading = $("nightstand-heading");
  if (heading) heading.textContent = stackLabel();
  const badge = $("nightstand-cap-badge");
  if (badge) badge.textContent = `${pinned.length} / ${cap} slots`;

  grid.replaceChildren();

  pinned.forEach((item, idx) => {
    const slot = document.createElement("article");
    slot.className = `stack-slot${item.in_progress ? " is-in-progress" : ""}`;

    const slotBody = document.createElement("div");
    slotBody.className = "slot-body";

    const slotHeader = document.createElement("div");
    slotHeader.className = "slot-header";

    const badges = document.createElement("div");
    badges.className = "slot-badges";

    const rankBadge = document.createElement("span");
    rankBadge.className = "badge num slot-rank-badge";
    rankBadge.textContent = `#${idx + 1}`;
    badges.append(rankBadge);

    if (item.genres?.length) {
      const gb = document.createElement("span");
      gb.className = "badge";
      gb.textContent = item.genres[0];
      badges.append(gb);
    }
    if (item.in_progress) {
      const pb = document.createElement("span");
      pb.className = "badge pill-accent";
      pb.dataset.tone = "accent";
      const dot = document.createElement("i");
      dot.className = "badge-dot";
      dot.setAttribute("aria-hidden", "true");
      const lbl = document.createElement("span");
      lbl.textContent = isBook ? "Reading" : "Watching";
      pb.append(dot, lbl);
      badges.append(pb);
    }
    slotHeader.append(badges);
    slotBody.append(slotHeader);

    const top = document.createElement("div");
    top.className = "slot-top";
    top.append(makeStackCover(item));

    const meta = document.createElement("div");
    meta.className = "slot-meta";

    const titleBtn = document.createElement("button");
    titleBtn.type = "button";
    titleBtn.className = "shelf-item-title-btn shelf-item-trigger slot-trigger";
    titleBtn.dataset.focusKey = `stack-open:${item.id}`;
    const titleSpan = document.createElement("span");
    titleSpan.className = "shelf-item-title-text slot-title";
    titleSpan.textContent = item.title;
    titleBtn.append(titleSpan);

    const subParts = [
      item.creator,
      item.release_year ? String(item.release_year) : "",
      item.runtime_or_pages || "",
    ].filter(Boolean);
    if (subParts.length) {
      const subEl = document.createElement("span");
      subEl.className = "shelf-item-sub muted tiny num";
      subEl.textContent = subParts.join(" · ");
      titleBtn.append(subEl);
    }
    titleBtn.addEventListener("click", () => appHooks.openItemDetailDialog?.(item));
    meta.append(titleBtn);

    top.append(meta);
    slotBody.append(top);
    slot.append(slotBody);

    /** @type {import("toolbox-ui").ActionMenuItem[]} */
    const overflow = [];
    if (pinned.length > 1) {
      overflow.push(
        {
          label: "Move earlier",
          icon: "arrow-left",
          disabled: idx === 0,
          onSelect: () => moveStackItem(item, -1),
        },
        {
          label: "Move later",
          icon: "arrow-right",
          disabled: idx === pinned.length - 1,
          onSelect: () => moveStackItem(item, 1),
        },
        { divider: true },
      );
    }
    overflow.push(
      {
        label: "Shelve",
        icon: "bookmark",
        onSelect: () => shelveStackItem(item),
      },
      {
        label: "Edit",
        icon: "edit",
        onSelect: () => appHooks.openItemDialog?.(item),
      },
    );

    const isFinishing = state.finishingItemId === item.id;
    slot.append(
      createCardActions({
        ariaLabel: `Actions for ${item.title}`,
        moreLabel: `More actions for ${item.title}`,
        primary: [
          {
            label: "Finish & Rate",
            variant: "primary",
            pressed: isFinishing,
            dataset: { focusKey: `stack-finish:${item.id}` },
            onClick: () => openFinishSlip(item),
          },
          {
            label: item.in_progress ? "Pause" : "Start",
            dataset: { focusKey: `stack-prog:${item.id}` },
            onClick: () => toggleInProgress(item),
          },
        ],
        overflow,
      }),
    );

    if (isFinishing) {
      const drawer = document.createElement("div");
      drawer.className = "tb-card-drawer";
      drawer.append(buildFinishSlip(item));
      slot.append(drawer);
    }

    grid.append(slot);
  });

  if (pinned.length < cap) {
    const empty = document.createElement("div");
    empty.className = "stack-slot is-empty";
    const box = document.createElement("div");
    const strong = document.createElement("strong");
    strong.textContent = `Open Slot (${pinned.length + 1} of ${cap})`;
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "Pin from Suggestions or Up Next below.";
    box.append(strong, p);
    empty.append(box);
    grid.append(empty);
  }
}

function getUnpinnedPool() {
  const pinnedIds = new Set(state.stackItems.map((it) => it.id));
  const base = state.unpinnedWantPool.length
    ? state.unpinnedWantPool
    : state.shelfItems.filter((it) => it.status === "want");
  return base.filter((it) => it.status === "want" && !pinnedIds.has(it.id) && it.stack_rank == null);
}

function filterDrawPool(pool) {
  let out = pool;
  if (state.drawLength === "short") {
    const limit = SHORT_LIMITS[state.medium] || 250;
    out = out.filter((it) => {
      const val = parseLengthValue(it.runtime_or_pages, it.medium || state.medium);
      return val !== null && val <= limit;
    });
  }
  return out;
}

function shuffleArray(items) {
  const copy = [...items];
  for (let i = copy.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1));
    [copy[i], copy[j]] = [copy[j], copy[i]];
  }
  return copy;
}

function pickDrawItems(filteredPool, { forceShuffle = false } = {}) {
  if (!filteredPool.length) {
    state.drawItemIds = [];
    return [];
  }
  const byId = new Map(filteredPool.map((it) => [it.id, it]));
  if (forceShuffle) {
    const prevSet = new Set(state.drawItemIds);
    const fresh = shuffleArray(filteredPool.filter((it) => !prevSet.has(it.id)));
    const repeat = shuffleArray(filteredPool.filter((it) => prevSet.has(it.id)));
    const picked = [...fresh, ...repeat].slice(0, 3);
    state.drawItemIds = picked.map((it) => it.id);
    return picked;
  }
  const kept = state.drawItemIds.map((id) => byId.get(id)).filter(Boolean);
  if (kept.length >= Math.min(3, filteredPool.length)) {
    const trimmed = kept.slice(0, 3);
    state.drawItemIds = trimmed.map((it) => it.id);
    return trimmed;
  }
  const keptIds = new Set(kept.map((it) => it.id));
  const extras = shuffleArray(filteredPool.filter((it) => !keptIds.has(it.id)));
  const picked = [...kept, ...extras].slice(0, 3);
  state.drawItemIds = picked.map((it) => it.id);
  return picked;
}

function renderDrawSection({ forceShuffle = false } = {}) {
  const section = $("draw-section");
  const grid = $("draw-grid");
  if (!section || !grid) return;

  const isNext = state.shelfStatus === "want";
  const hasActiveFilter = hasActiveNextFilter();
  const pool = isNext && !hasActiveFilter ? getUnpinnedPool() : [];
  section.hidden = !isNext || hasActiveFilter || pool.length === 0;
  if (section.hidden) return;

  const shortLabel = $("draw-short-label");
  if (shortLabel) {
    shortLabel.textContent = state.medium === "book" ? "Under 250 pp." : "Under 1h 50m";
  }

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".draw-len-chip")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.drawLen === state.drawLength));
  });

  const filtered = filterDrawPool(pool);
  const drawn = pickDrawItems(filtered, { forceShuffle });
  const cap = currentStackCap();
  const isFull = state.stackItems.length >= cap;

  grid.replaceChildren();
  if (!drawn.length) {
    const empty = document.createElement("div");
    empty.className = "card-well muted tiny";
    empty.textContent = "No unpinned items match this length filter.";
    grid.append(empty);
    return;
  }

  for (const item of drawn) {
    const slip = document.createElement("article");
    slip.className = "draw-slip";

    const topWrap = document.createElement("div");
    topWrap.className = "draw-slip-top";

    const titleBtn = document.createElement("button");
    titleBtn.type = "button";
    titleBtn.className = "shelf-item-title-btn shelf-item-trigger draw-slip-trigger";
    const titleSpan = document.createElement("span");
    titleSpan.className = "shelf-item-title-text draw-slip-title";
    titleSpan.textContent = item.title;
    titleBtn.append(titleSpan);

    const subParts = [
      item.creator,
      item.release_year ? String(item.release_year) : "",
      (item.genres || [])[0] || "",
      item.runtime_or_pages || "",
    ].filter(Boolean);
    if (subParts.length) {
      const sub = document.createElement("span");
      sub.className = "shelf-item-sub muted tiny num";
      sub.textContent = subParts.join(" · ");
      titleBtn.append(sub);
    }
    titleBtn.addEventListener("click", () => appHooks.openItemDetailDialog?.(item));
    topWrap.append(titleBtn);

    const actions = createCardActions({
      ariaLabel: `Actions for ${item.title}`,
      primary: [
        {
          label: isFull ? `Full (${cap}/${cap})` : "Pin",
          icon: "pin",
          variant: isFull ? "default" : "primary",
          title: isFull
            ? `${stackLabel()} is full (${cap}/${cap})`
            : `Pin to ${stackShortLabel()}`,
          onClick: () => pinItemToStack(item),
        },
      ],
    });

    slip.append(topWrap, actions);
    grid.append(slip);
  }
}

export function renderShelfList() {
  const scroller = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
  const panel = $("panel-shelf");
  preserveViewportState(
    scroller,
    () => {
      renderNightstandStack();
      renderDrawSection();

      const list = $("shelf-list");
      if (!list) return;
      list.replaceChildren();

      const isNext = state.shelfStatus === "want";
      const hasActiveFilter = hasActiveNextFilter();
      const pinnedIds = new Set(state.stackItems.map((it) => it.id));

      const visibleItems =
        isNext && !hasActiveFilter
          ? state.shelfItems.filter((it) => !pinnedIds.has(it.id) && it.stack_rank == null)
          : state.shelfItems;

      const hideEmptyUpNext =
        isNext && !hasActiveFilter && !visibleItems.length && state.stackItems.length > 0;

      const backlogHeader = $("backlog-header");
      if (backlogHeader) {
        backlogHeader.hidden = !isNext || hideEmptyUpNext;
        const backlogHeading = $("backlog-heading");
        if (backlogHeading) {
          backlogHeading.textContent = hasActiveFilter ? "Matching Up Next" : "Up Next";
        }
        setCountBadge($("backlog-count"), visibleItems.length);
      }

      if (hideEmptyUpNext) {
        return;
      }

      if (!visibleItems.length) {
        const empty = document.createElement("div");
        empty.className = "empty-state";
        const msg = document.createElement("p");
        if (isNext) {
          msg.textContent = "Your Next list is empty. Add from Suggestions or import a CSV.";
        } else {
          msg.textContent = "No matching items in this view.";
        }
        empty.append(msg);
        list.append(empty);
        return;
      }

      const cap = currentStackCap();
      const stackIsFull = state.stackItems.length >= cap;

      for (const item of visibleItems) {
        const isPinned = pinnedIds.has(item.id) || item.stack_rank != null;
        const card = document.createElement("article");
        card.className = "shelf-item-card";

        const main = document.createElement("div");
        main.className = "shelf-item-main";

        const coverUrl = safeHttpUrl(item.cover_url);
        if (coverUrl) {
          main.classList.add("has-cover");
          const thumb = document.createElement("img");
          thumb.className = "shelf-cover-thumb";
          thumb.src = coverUrl;
          thumb.alt = `${item.title} cover`;
          thumb.loading = "lazy";
          thumb.onerror = () => {
            thumb.remove();
            main.classList.remove("has-cover");
          };
          main.append(thumb);
        }

        const content = document.createElement("div");
        content.className = "shelf-item-content";

        const titleBtn = document.createElement("button");
        titleBtn.type = "button";
        titleBtn.className = "shelf-item-title-btn shelf-item-trigger";
        titleBtn.dataset.focusKey = `shelf-open:${item.id}`;
        const titleSpan = document.createElement("span");
        titleSpan.className = "shelf-item-title-text";
        titleSpan.textContent = item.title;
        titleBtn.append(titleSpan);

        const metaParts = [
          item.creator,
          item.release_year ? String(item.release_year) : "",
          ...(item.genres || []),
          item.subgenre || "",
          item.runtime_or_pages || "",
        ].filter(Boolean);
        if (metaParts.length) {
          const meta = document.createElement("span");
          meta.className = "shelf-item-sub muted tiny num";
          meta.textContent = metaParts.join(" · ");
          titleBtn.append(meta);
        }
        titleBtn.addEventListener("click", () => appHooks.openItemDetailDialog?.(item));
        content.append(titleBtn);

        const badgesRow = document.createElement("div");
        badgesRow.className = "shelf-item-badges";

        if (isPinned && item.status === "want") {
          const pb = document.createElement("span");
          pb.className = "badge pill-accent";
          pb.textContent = stackLabel();
          badgesRow.append(pb);
        }

        if (item.status === "passed" && state.shelfStatus === "all") {
          const passBadge = document.createElement("span");
          passBadge.className = "badge badge-quiet";
          passBadge.textContent = "Passed";
          badgesRow.append(passBadge);
        }

        if (item.rating) {
          const rb = document.createElement("span");
          rb.className =
            item.rating === "Great" ? "badge pill-ok" : item.rating === "Bad" ? "badge pill-danger" : "badge";
          rb.textContent = item.rating;
          badgesRow.append(rb);
        }

        if (item.external_sync_status === "synced" && item.external_url) {
          const externalUrl = safeHttpUrl(item.external_url);
          if (externalUrl) {
            const a = document.createElement("a");
            a.className = "badge pill-ok";
            a.href = externalUrl;
            a.target = "_blank";
            a.rel = "noopener noreferrer";
            const lbl = document.createElement("span");
            lbl.textContent = "Synced";
            a.append(lbl, tbIcon("external", "sm"));
            badgesRow.append(a);
          } else {
            const sb = document.createElement("span");
            sb.className = "badge pill-ok";
            sb.textContent = "Synced";
            badgesRow.append(sb);
          }
        } else if (item.external_sync_status === "pending") {
          const pb = document.createElement("span");
          pb.className = "badge pill-warn";
          pb.textContent = "Sync pending";
          badgesRow.append(pb);
        } else if (item.external_sync_status === "error") {
          const eb = document.createElement("span");
          eb.className = "badge pill-danger";
          eb.title = item.external_sync_error || "Sync failed";
          eb.textContent = "Sync error";
          badgesRow.append(eb);
        }

        if (badgesRow.childElementCount > 0) {
          content.append(badgesRow);
        }

        if (item.notes || item.description) {
          const desc = document.createElement("p");
          desc.className = "shelf-item-desc tiny";
          desc.textContent = item.notes || item.description;
          content.append(desc);
        }

        main.append(content);

        /** @type {import("toolbox-ui").CardPrimaryAction[]} */
        const primaryActions = [];
        if (item.status !== "consumed") {
          primaryActions.push({
            label: "Finish & Rate",
            variant: "primary",
            pressed: state.finishingItemId === item.id,
            dataset: { focusKey: `shelf-mark:${item.id}` },
            onClick: () => openFinishSlip(item),
          });
        }
        if (item.status === "want" && !isPinned) {
          primaryActions.push({
            label: "Pin",
            icon: "pin",
            title: stackIsFull
              ? `${stackLabel()} is full (${cap}/${cap})`
              : `Pin to ${stackLabel()}`,
            dataset: { focusKey: `shelf-pin:${item.id}` },
            onClick: () => pinItemToStack(item),
          });
        }
        primaryActions.push({
          label: "Similar",
          dataset: { focusKey: `shelf-sim:${item.id}` },
          onClick: () => {
            appHooks.setActiveTab?.("explore");
            appHooks.startExploration?.({
              query: `Recommendations inspired by ${item.title} (${item.creator || ""})`,
              label: `Like ${item.title}`,
              genre: (item.genres && item.genres[0]) || "",
            });
          },
        });

        /** @type {import("toolbox-ui").ActionMenuItem[]} */
        const overflowActions = [];
        if (item.status === "want" && isPinned) {
          overflowActions.push({
            label: "Shelve",
            icon: "bookmark",
            onSelect: () => shelveStackItem(item),
          });
        }
        overflowActions.push({
          label: "Edit",
          icon: "edit",
          onSelect: () => appHooks.openItemDialog?.(item),
        });
        if (state.capabilities?.share_enabled) {
          overflowActions.push({
            label: "Share",
            icon: "share",
            onSelect: () => {
              void openShareModal({
                itemType: item.medium,
                itemId: item.id,
                itemTitle: item.title,
                itemSubtitle: [item.creator, item.release_year ? String(item.release_year) : ""]
                  .filter(Boolean)
                  .join(" · "),
                apiFetch: apiJson,
              });
            },
          });
        }
        overflowActions.push(
          { divider: true },
          {
            label: "Delete",
            icon: "trash",
            tone: "danger",
            onSelect: () => {
              const removed = item;
              state.shelfItems = state.shelfItems.filter((x) => x.id !== item.id);
              state.stackItems = state.stackItems.filter((x) => x.id !== item.id);
              state.unpinnedWantPool = state.unpinnedWantPool.filter((x) => x.id !== item.id);
              state.drawItemIds = state.drawItemIds.filter((id) => id !== item.id);
              if (state.finishingItemId === item.id) {
                state.finishingItemId = "";
                state.finishingRating = "";
                state.finishingNote = "";
              }
              renderShelfList();
              showUndoToast(`Deleted "${item.title}"`, {
                durationMs: 5000,
                tone: "danger",
                keepaliveUrl: `/api/library/${encodeURIComponent(item.id)}`,
                keepaliveMethod: "DELETE",
                onUndo: () => {
                  state.shelfItems = sortLibraryItems([removed, ...state.shelfItems]);
                  if (removed.status === "want") {
                    if (removed.stack_rank != null) {
                      state.stackItems = sortRows([...state.stackItems, removed], {
                        key: "stack_rank",
                        type: "number",
                        direction: "ascending",
                      });
                    } else {
                      state.unpinnedWantPool = [removed, ...state.unpinnedWantPool];
                    }
                  }
                  renderShelfList();
                },
                onCommit: ({ keepalive } = {}) => {
                  if (!keepalive) {
                    void refreshTasteCountsOnly();
                  }
                },
              });
            },
          },
        );

        const actions = createCardActions({
          ariaLabel: `Actions for ${item.title}`,
          moreLabel: `More actions for ${item.title}`,
          primary: primaryActions,
          overflow: overflowActions,
        });

        card.append(main, actions);

        if (state.finishingItemId === item.id) {
          const slipWrap = document.createElement("div");
          slipWrap.className = "tb-card-drawer";
          slipWrap.append(buildFinishSlip(item));
          card.append(slipWrap);
        }

        list.append(card);
      }
    },
    { focusContainer: panel },
  );
}

export function wireLibraryEvents() {
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".filter-pill")).forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextStatus = btn.dataset.shelfStatus;
      state.shelfStatus = nextStatus;
      state.shelfGenres = null;
      state.finishingItemId = "";
      state.finishingRating = "";
      state.finishingNote = "";
      if (nextStatus !== "consumed" && nextStatus !== "all") {
        state.shelfRating = "";
        if (!state.shelfSort) state.shelfSort = "recent";
      }
      document.querySelectorAll(".filter-pill").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      renderShelfFilterControls();
      loadShelf();
    });
  });

  let searchTimer = null;
  $("shelf-search-input")?.addEventListener("input", (e) => {
    state.shelfSearch = e.target.value;
    clearTimeout(searchTimer);
    searchTimer = window.setTimeout(loadShelf, 180);
  });

  $("shelf-sort-select")?.addEventListener("change", (e) => {
    state.shelfSort = e.target.value;
    loadShelf();
  });

  $("shelf-filters-toggle-btn")?.addEventListener("click", () => {
    const drawer = $("shelf-filters-drawer");
    const open = drawer.hidden;
    swapPanel(
      $("panel-shelf"),
      () => {
        drawer.hidden = !open;
      },
      { revealSelector: "#shelf-filters-drawer" },
    );
    $("shelf-filters-toggle-btn").setAttribute("aria-expanded", String(open));
  });

  $("shelf-filters-clear-btn")?.addEventListener("click", () => {
    state.shelfRating = "";
    state.shelfGenre = "";
    state.shelfGenres = null;
    renderShelfFilterControls();
    loadShelf();
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".draw-len-chip")).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.drawLength = btn.dataset.drawLen || "any";
      renderDrawSection({ forceShuffle: true });
    });
  });

  $("draw-redraw-btn")?.addEventListener("click", () => {
    renderDrawSection({ forceShuffle: true });
  });

  renderShelfFilterControls();
}
