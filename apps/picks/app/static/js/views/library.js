/* Picks — Library Tab: Nightstand Stack, Draw 3 Picker, Inline Finish & Rate, Sort & Undo */

import {
  disableAutofill,
  focusIfFinePointer,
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
import { $, parseLengthValue, setCountBadge } from "../dom.js";
import { RATING_TIERS, SHORT_LIMITS, STACK_CAPS, appHooks, state } from "../state.js";

function stackLabel(medium = state.medium) {
  return medium === "book" ? "On the Nightstand" : "Up Next Queue";
}

function stackShortLabel(medium = state.medium) {
  return medium === "book" ? "Nightstand" : "Queue";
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
  const wantBadge = $("desktop-want-badge");
  if (wantBadge) {
    setCountBadge(wantBadge, counts.want);
    wantBadge.hidden = counts.want === 0;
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
  const box = document.createElement("div");
  box.className = "stack-cover-placeholder";
  box.setAttribute("aria-hidden", "true");
  const t = document.createElement("span");
  t.className = "stack-cover-ph-title";
  t.textContent = String(item.title || "").slice(0, 22);
  box.append(t);
  if (item.release_year) {
    const y = document.createElement("span");
    y.className = "stack-cover-ph-year num";
    y.textContent = String(item.release_year);
    box.append(y);
  }
  return box;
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
  const name = stackLabel(item.medium || state.medium);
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
    showToast(`Pinned "${updated.title}" to ${name}.`, { tone: "ok" });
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
    showToast(`Moved "${updated.title}" back to saved backlog.`, { tone: "accent" });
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
  if (state.finishingItemId === item.id) {
    state.finishingItemId = "";
    state.finishingRating = "";
    state.finishingNote = "";
  } else {
    state.finishingItemId = item.id;
    state.finishingRating = "";
    state.finishingNote = "";
  }
  renderShelfList();
  if (state.finishingItemId === item.id) {
    const escapedId =
      typeof CSS !== "undefined" && typeof CSS.escape === "function" ? CSS.escape(item.id) : item.id;
    const noteInput = /** @type {HTMLElement | null} */ (
      document.querySelector(`[data-finish-note="${escapedId}"]`)
    );
    if (noteInput) focusIfFinePointer(noteInput);
  }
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
        ? ` — slot freed on ${stackLabel(item.medium)}.`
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
  const slip = document.createElement("form");
  slip.className = "finish-slip";
  slip.setAttribute("autocomplete", "off");
  slip.setAttribute("aria-label", `Finish and rate ${item.title}`);

  const lbl = document.createElement("div");
  lbl.className = "finish-slip-head tiny";
  lbl.textContent = "Finish & Rate";

  const rateRow = document.createElement("div");
  rateRow.className = "finish-rating-row";
  rateRow.setAttribute("role", "group");
  rateRow.setAttribute("aria-label", item.medium === "book" ? "Rate book" : "Rate movie");

  /** @type {HTMLButtonElement[]} */
  const rateButtons = [];
  for (const r of RATING_TIERS) {
    const rb = document.createElement("button");
    rb.type = "button";
    rb.className = "shelf-rating-chip finish-rate-btn";
    rb.dataset.ratingTier = r.tier;
    rb.setAttribute("aria-pressed", String(state.finishingRating === r.value));
    const em = document.createElement("span");
    em.className = "rating-emoji";
    em.setAttribute("aria-hidden", "true");
    em.textContent = r.emoji;
    const text = document.createElement("span");
    text.textContent = r.value;
    rb.append(em, text);
    rb.addEventListener("click", () => {
      state.finishingRating = state.finishingRating === r.value ? "" : r.value;
      for (const btn of rateButtons) {
        btn.setAttribute("aria-pressed", String(btn.dataset.ratingTier === r.tier && state.finishingRating === r.value));
      }
    });
    rateButtons.push(rb);
    rateRow.append(rb);
  }

  const noteRow = document.createElement("div");
  noteRow.className = "slip-note-row";

  const inputId = `finish-note-${item.id}`;
  const noteLabel = document.createElement("label");
  noteLabel.htmlFor = inputId;
  noteLabel.className = "visually-hidden";
  noteLabel.textContent = "One-line impression";

  const inp = document.createElement("input");
  inp.id = inputId;
  inp.type = "text";
  inp.className = "tb-input";
  inp.dataset.finishNote = item.id;
  inp.placeholder = "One-line impression...";
  inp.value = state.finishingNote || "";
  disableAutofill(inp);
  inp.addEventListener("input", () => {
    state.finishingNote = inp.value;
  });

  const btnGroup = document.createElement("div");
  btnGroup.className = "slip-btn-group";

  const logBtn = document.createElement("button");
  logBtn.type = "submit";
  logBtn.className = "btn btn-primary btn-sm";
  const logSpan = document.createElement("span");
  logSpan.textContent = "Log";
  logBtn.append(logSpan);

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn btn-ghost btn-sm";
  const cancelSpan = document.createElement("span");
  cancelSpan.textContent = "Cancel";
  cancelBtn.append(cancelSpan);
  cancelBtn.addEventListener("click", () => {
    state.finishingItemId = "";
    state.finishingRating = "";
    state.finishingNote = "";
    renderShelfList();
  });

  btnGroup.append(logBtn, cancelBtn);
  noteRow.append(noteLabel, inp, btnGroup);
  slip.append(lbl, rateRow, noteRow);

  slip.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (logBtn.disabled) return;
    logBtn.disabled = true;
    try {
      await submitFinishSlip(item, state.finishingRating, inp.value);
    } finally {
      logBtn.disabled = false;
    }
  });
  return slip;
}

function renderNightstandStack() {
  const section = $("nightstand-section");
  const grid = $("nightstand-grid");
  if (!section || !grid) return;

  const isNext = state.shelfStatus === "want";
  const hasAnyNext =
    state.stackItems.length > 0 ||
    state.unpinnedWantPool.length > 0 ||
    state.shelfItems.some((it) => it.status === "want");
  section.hidden = !isNext || !hasAnyNext;
  if (section.hidden) return;

  const isBook = state.medium === "book";
  const cap = currentStackCap();
  const pinned = sortRows(state.stackItems, {
    key: "stack_rank",
    type: "number",
    direction: "ascending",
  });

  const heading = $("nightstand-heading");
  if (heading) heading.textContent = stackLabel(state.medium);
  const badge = $("nightstand-cap-badge");
  if (badge) badge.textContent = `${pinned.length} / ${cap} slots`;
  const hint = $("nightstand-hint");
  if (hint) {
    hint.textContent =
      pinned.length >= cap
        ? "Stack full — finish or shelve one to make room."
        : `Cap keeps ${cap} active choices so the backlog stays calm.`;
  }

  grid.replaceChildren();

  pinned.forEach((item, idx) => {
    const slot = document.createElement("article");
    slot.className = `stack-slot${item.in_progress ? " is-in-progress" : ""}`;

    const top = document.createElement("div");
    top.className = "slot-top";
    top.append(makeStackCover(item));

    const meta = document.createElement("div");
    meta.className = "slot-meta";

    const badges = document.createElement("div");
    badges.className = "slot-badges";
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
    if (badges.childElementCount > 0) meta.append(badges);

    const titleBtn = document.createElement("button");
    titleBtn.type = "button";
    titleBtn.className = "shelf-item-title-btn slot-title";
    titleBtn.dataset.focusKey = `stack-open:${item.id}`;
    titleBtn.textContent = item.title;
    titleBtn.addEventListener("click", () => appHooks.openItemDetailDialog?.(item));
    meta.append(titleBtn);

    const subParts = [
      item.creator,
      item.release_year ? String(item.release_year) : "",
      item.runtime_or_pages || "",
    ].filter(Boolean);
    if (subParts.length) {
      const subEl = document.createElement("div");
      subEl.className = "muted tiny num";
      subEl.textContent = subParts.join(" · ");
      meta.append(subEl);
    }

    top.append(meta);
    slot.append(top);

    if (state.finishingItemId === item.id) {
      slot.append(buildFinishSlip(item));
    } else {
      const actions = document.createElement("div");
      actions.className = "slot-actions";

      const finishBtn = document.createElement("button");
      finishBtn.type = "button";
      finishBtn.className = "btn btn-primary btn-sm";
      finishBtn.dataset.focusKey = `stack-finish:${item.id}`;
      const fs = document.createElement("span");
      fs.textContent = "Finish & Rate";
      finishBtn.append(fs);
      finishBtn.addEventListener("click", () => openFinishSlip(item));

      const progBtn = document.createElement("button");
      progBtn.type = "button";
      progBtn.className = "btn btn-ghost btn-sm";
      progBtn.dataset.focusKey = `stack-prog:${item.id}`;
      progBtn.setAttribute("aria-pressed", String(Boolean(item.in_progress)));
      const ps = document.createElement("span");
      ps.textContent = item.in_progress ? "Pause" : "Start";
      progBtn.append(ps);
      progBtn.addEventListener("click", () => toggleInProgress(item));

      const shelveBtn = document.createElement("button");
      shelveBtn.type = "button";
      shelveBtn.className = "btn btn-sm";
      shelveBtn.dataset.focusKey = `stack-shelve:${item.id}`;
      const ss = document.createElement("span");
      ss.textContent = "Shelve";
      shelveBtn.append(ss);
      shelveBtn.addEventListener("click", () => shelveStackItem(item));

      actions.append(finishBtn, progBtn, shelveBtn);

      if (pinned.length > 1) {
        const moveWrap = document.createElement("div");
        moveWrap.className = "slot-move-controls";

        const prevBtn = document.createElement("button");
        prevBtn.type = "button";
        prevBtn.className = "btn-icon btn-icon-ghost";
        prevBtn.disabled = idx === 0;
        prevBtn.setAttribute("aria-label", `Move ${item.title} earlier`);
        prevBtn.title = "Move earlier";
        prevBtn.append(tbIcon("arrow-left", "sm"));
        prevBtn.addEventListener("click", () => moveStackItem(item, -1));

        const nextBtn = document.createElement("button");
        nextBtn.type = "button";
        nextBtn.className = "btn-icon btn-icon-ghost";
        nextBtn.disabled = idx === pinned.length - 1;
        nextBtn.setAttribute("aria-label", `Move ${item.title} later`);
        nextBtn.title = "Move later";
        nextBtn.append(tbIcon("arrow-right", "sm"));
        nextBtn.addEventListener("click", () => moveStackItem(item, 1));

        moveWrap.append(prevBtn, nextBtn);
        actions.append(moveWrap);
      }

      slot.append(actions);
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
    p.textContent = "Pin from Draw 3 or your saved Next list.";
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
  if (state.drawGenre && state.drawGenre !== "All") {
    out = out.filter((it) => Array.isArray(it.genres) && it.genres.includes(state.drawGenre));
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
  const genreWrap = $("draw-genre-chips");
  if (!section || !grid || !genreWrap) return;

  const isNext = state.shelfStatus === "want";
  const pool = isNext ? getUnpinnedPool() : [];
  section.hidden = !isNext || pool.length === 0;
  if (section.hidden) return;

  const shortLabel = $("draw-short-label");
  if (shortLabel) {
    shortLabel.textContent = state.medium === "book" ? "Under 250 pp." : "Under 1h 50m";
  }

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".draw-len-chip")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.drawLen === state.drawLength));
  });

  const genreSet = new Set();
  for (const it of pool) {
    for (const g of it.genres || []) {
      if (g) genreSet.add(g);
    }
  }
  const genres = ["All", ...Array.from(genreSet).sort((a, b) => a.localeCompare(b))];
  if (!genres.includes(state.drawGenre)) state.drawGenre = "All";

  genreWrap.replaceChildren();
  for (const g of genres) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    btn.setAttribute("aria-pressed", String(state.drawGenre === g));
    const span = document.createElement("span");
    span.textContent = g;
    btn.append(span);
    btn.addEventListener("click", () => {
      state.drawGenre = g;
      renderDrawSection({ forceShuffle: true });
    });
    genreWrap.append(btn);
  }

  const filtered = filterDrawPool(pool);
  const drawn = pickDrawItems(filtered, { forceShuffle });
  const cap = currentStackCap();
  const isFull = state.stackItems.length >= cap;

  grid.replaceChildren();
  if (!drawn.length) {
    const empty = document.createElement("div");
    empty.className = "card-well muted tiny";
    empty.textContent = "No unpinned items match this length and genre filter.";
    grid.append(empty);
    return;
  }

  for (const item of drawn) {
    const slip = document.createElement("article");
    slip.className = "draw-slip";

    const topWrap = document.createElement("div");
    topWrap.className = "draw-slip-top";

    const head = document.createElement("div");
    head.className = "draw-slip-head";
    const titleBtn = document.createElement("button");
    titleBtn.type = "button";
    titleBtn.className = "shelf-item-title-btn draw-slip-title";
    titleBtn.textContent = item.title;
    titleBtn.addEventListener("click", () => appHooks.openItemDetailDialog?.(item));
    head.append(titleBtn);

    if (item.runtime_or_pages) {
      const lenBadge = document.createElement("span");
      lenBadge.className = "badge num";
      lenBadge.textContent = item.runtime_or_pages;
      head.append(lenBadge);
    }

    const subParts = [
      item.creator,
      item.release_year ? String(item.release_year) : "",
      (item.genres || [])[0] || "",
    ].filter(Boolean);
    topWrap.append(head);
    if (subParts.length) {
      const sub = document.createElement("div");
      sub.className = "muted tiny num";
      sub.textContent = subParts.join(" · ");
      topWrap.append(sub);
    }

    const pinBtn = document.createElement("button");
    pinBtn.type = "button";
    pinBtn.className = "btn btn-sm draw-pin-btn";
    const lbl = document.createElement("span");
    lbl.textContent = isFull
      ? `Stack full (${cap}/${cap})`
      : `Pin to ${stackShortLabel(state.medium)}`;
    pinBtn.append(tbIcon("pin", "sm"), lbl);
    pinBtn.addEventListener("click", () => pinItemToStack(item));

    slip.append(topWrap, pinBtn);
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
      const hasActiveFilter = Boolean(state.shelfSearch.trim() || state.shelfGenre);
      const pinnedIds = new Set(state.stackItems.map((it) => it.id));

      const visibleItems =
        isNext && !hasActiveFilter
          ? state.shelfItems.filter((it) => !pinnedIds.has(it.id) && it.stack_rank == null)
          : state.shelfItems;

      const backlogHeader = $("backlog-header");
      if (backlogHeader) {
        backlogHeader.hidden = !isNext;
        const backlogHeading = $("backlog-heading");
        if (backlogHeading) {
          backlogHeading.textContent = hasActiveFilter ? "Matching Next Items" : "Saved Next Backlog";
        }
        setCountBadge($("backlog-count"), visibleItems.length);
      }

      if (!visibleItems.length) {
        const empty = document.createElement("div");
        empty.className = "empty-state";
        const msg = document.createElement("p");
        if (isNext && !hasActiveFilter && state.stackItems.length > 0) {
          msg.textContent = `Everything in Next is on your ${stackShortLabel(state.medium)}.`;
        } else if (isNext) {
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

        const coverUrl = safeHttpUrl(item.cover_url);
        if (coverUrl) {
          const thumb = document.createElement("img");
          thumb.className = "shelf-cover-thumb";
          thumb.src = coverUrl;
          thumb.alt = `${item.title} cover`;
          thumb.loading = "lazy";
          thumb.onerror = () => thumb.remove();
          card.append(thumb);
        }

        const body = document.createElement("div");
        body.className = "shelf-item-body";

        const head = document.createElement("div");
        head.className = "shelf-item-head";

        const title = document.createElement("button");
        title.type = "button";
        title.className = "shelf-item-title-btn";
        title.dataset.focusKey = `shelf-open:${item.id}`;
        title.textContent = item.title;
        title.addEventListener("click", () => appHooks.openItemDetailDialog?.(item));
        head.append(title);

        if (isPinned && item.status === "want") {
          const pb = document.createElement("span");
          pb.className = "badge pill-accent";
          pb.textContent = state.medium === "book" ? "Nightstand" : "Up Next";
          head.append(pb);
        }

        if (item.rating) {
          const rb = document.createElement("span");
          rb.className =
            item.rating === "Great" ? "badge pill-ok" : item.rating === "Bad" ? "badge pill-danger" : "badge";
          rb.textContent = item.rating;
          head.append(rb);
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
            head.append(a);
          } else {
            const sb = document.createElement("span");
            sb.className = "badge pill-ok";
            sb.textContent = "Synced";
            head.append(sb);
          }
        } else if (item.external_sync_status === "pending") {
          const pb = document.createElement("span");
          pb.className = "badge pill-warn";
          pb.textContent = "Sync pending";
          head.append(pb);
        } else if (item.external_sync_status === "error") {
          const eb = document.createElement("span");
          eb.className = "badge pill-danger";
          eb.title = item.external_sync_error || "Sync failed";
          eb.textContent = "Sync error";
          head.append(eb);
        }

        const metaParts = [
          item.creator,
          item.release_year ? String(item.release_year) : "",
          ...(item.genres || []),
          item.subgenre || "",
          item.runtime_or_pages || "",
        ].filter(Boolean);
        const meta = document.createElement("div");
        meta.className = "muted tiny num";
        meta.textContent = metaParts.join(" · ");
        body.append(meta);

        if (item.notes || item.description) {
          const desc = document.createElement("p");
          desc.className = "tiny";
          desc.textContent = item.notes || item.description;
          body.append(desc);
        }

        const actions = document.createElement("div");
        actions.className = "shelf-item-actions";

        if (item.status === "want") {
          if (isPinned) {
            const shelveBtn = document.createElement("button");
            shelveBtn.type = "button";
            shelveBtn.className = "btn btn-sm";
            shelveBtn.dataset.focusKey = `shelf-shelve:${item.id}`;
            const ss = document.createElement("span");
            ss.textContent = "Shelve";
            shelveBtn.append(ss);
            shelveBtn.addEventListener("click", () => shelveStackItem(item));
            actions.append(shelveBtn);
          } else {
            const pinBtn = document.createElement("button");
            pinBtn.type = "button";
            pinBtn.className = "btn btn-sm";
            pinBtn.dataset.focusKey = `shelf-pin:${item.id}`;
            pinBtn.title = stackIsFull
              ? `${stackLabel(item.medium)} is full (${cap}/${cap})`
              : `Pin to ${stackLabel(item.medium)}`;
            const ps = document.createElement("span");
            ps.textContent = "Pin";
            pinBtn.append(tbIcon("pin", "sm"), ps);
            pinBtn.addEventListener("click", () => pinItemToStack(item));
            actions.append(pinBtn);
          }
        }

        if (item.status !== "consumed") {
          const finishBtn = document.createElement("button");
          finishBtn.type = "button";
          finishBtn.className = "btn btn-primary btn-sm";
          finishBtn.dataset.focusKey = `shelf-mark:${item.id}`;
          finishBtn.setAttribute("aria-expanded", String(state.finishingItemId === item.id));
          const ms = document.createElement("span");
          ms.textContent = "Finish & Rate";
          finishBtn.append(ms);
          finishBtn.addEventListener("click", () => openFinishSlip(item));
          actions.append(finishBtn);
        }

        const moreBtn = document.createElement("button");
        moreBtn.type = "button";
        moreBtn.className = "btn btn-ghost btn-sm";
        moreBtn.dataset.focusKey = `shelf-sim:${item.id}`;
        const simSpan = document.createElement("span");
        simSpan.textContent = "Similar";
        moreBtn.append(simSpan);
        moreBtn.addEventListener("click", () => {
          appHooks.setActiveTab?.("explore");
          appHooks.startExploration?.({
            query: `Recommendations inspired by ${item.title} (${item.creator || ""})`,
            label: `Like ${item.title}`,
            genre: (item.genres && item.genres[0]) || "",
          });
        });

        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "btn btn-ghost btn-sm";
        editBtn.dataset.focusKey = `shelf-edit:${item.id}`;
        const edSpan = document.createElement("span");
        edSpan.textContent = "Edit";
        editBtn.append(edSpan);
        editBtn.addEventListener("click", () => appHooks.openItemDialog?.(item));

        actions.append(moreBtn, editBtn);

        if (state.capabilities?.share_enabled) {
          const shareBtn = document.createElement("button");
          shareBtn.type = "button";
          shareBtn.className = "btn-icon";
          shareBtn.dataset.focusKey = `shelf-share:${item.id}`;
          shareBtn.title = "Share";
          shareBtn.setAttribute("aria-label", `Share ${item.title}`);
          shareBtn.append(tbIcon("share", "sm"));
          shareBtn.addEventListener("click", () => {
            void openShareModal({
              itemType: item.medium,
              itemId: item.id,
              itemTitle: item.title,
              itemSubtitle: [item.creator, item.release_year ? String(item.release_year) : ""]
                .filter(Boolean)
                .join(" · "),
              apiFetch: apiJson,
            });
          });
          actions.append(shareBtn);
        }

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn-icon btn-icon-danger";
        delBtn.dataset.focusKey = `shelf-del:${item.id}`;
        delBtn.title = "Delete";
        delBtn.setAttribute("aria-label", `Delete ${item.title}`);
        delBtn.append(tbIcon("close"));
        delBtn.addEventListener("click", () => {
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
        });

        actions.append(delBtn);
        card.append(head, actions, body);

        if (state.finishingItemId === item.id) {
          const slipWrap = document.createElement("div");
          slipWrap.className = "shelf-finish-wrap";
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
