/* Picks — Library / Shelf Tab, Filters, Counts & Optimistic Delete with 5s Undo */

import {
  openShareModal,
  preserveViewportState,
  safeHttpUrl,
  showToast,
  showUndoToast,
  swapPanel,
  tbIcon,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { $, setCountBadge } from "../dom.js";
import { RATING_TIERS, appHooks, state } from "../state.js";

export function updateCountsUi() {
  const counts = state.taste?.counts || { want: 0, consumed: 0, passed: 0 };
  const wantBadge = $("desktop-want-badge");
  setCountBadge(wantBadge, counts.want);
  wantBadge.hidden = counts.want === 0;
  setCountBadge($("pill-want-count"), counts.want);
  setCountBadge($("pill-consumed-count"), counts.consumed);
  setCountBadge($("pill-passed-count"), counts.passed);
  const word = state.medium === "book" ? "books" : "movies";
  $("shelf-subheading").textContent = `${state.taste?.total || 0} ${word} tracked (${counts.consumed} ${state.medium === "book" ? "read" : "watched"}, ${counts.want} up next)`;
}

export function renderShelfFilterControls() {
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

export async function loadShelf() {
  const params = new URLSearchParams({ medium: state.medium, limit: "300" });
  if (state.shelfStatus !== "all") params.set("status", state.shelfStatus);
  if (state.shelfRating) params.set("rating", state.shelfRating);
  if (state.shelfGenre) params.set("genre", state.shelfGenre);
  if (state.shelfSearch.trim()) params.set("search", state.shelfSearch.trim());
  try {
    const data = await apiJson(`/api/library?${params.toString()}`);
    state.shelfItems = data.items || [];
    state.shelfGenres = data.genres || [];
    renderShelfFilterControls();
    renderShelfList();
  } catch (err) {
    showToast(err.message || "Could not load library.", { tone: "danger" });
  }
}

export function renderShelfList() {
  const scroller = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
  const panel = $("panel-shelf");
  preserveViewportState(
    scroller,
    () => {
      const list = $("shelf-list");
      list.replaceChildren();
      if (!state.shelfItems.length) {
        const empty = document.createElement("div");
        empty.className = "empty-state";
        const msg = document.createElement("p");
        msg.textContent =
          state.shelfStatus === "want"
            ? "Your Next list is empty. Add from Suggestions or import a CSV."
            : "No matching items in this view.";
        empty.append(msg);
        list.append(empty);
        return;
      }

      for (const item of state.shelfItems) {
        const card = document.createElement("article");
        card.className = "shelf-item-card";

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
        ].filter(Boolean);
        const meta = document.createElement("div");
        meta.className = "muted tiny";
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

        if (item.status !== "consumed") {
          const markBtn = document.createElement("button");
          markBtn.type = "button";
          markBtn.className = "btn btn-primary btn-sm";
          markBtn.dataset.focusKey = `shelf-mark:${item.id}`;
          const ms = document.createElement("span");
          ms.textContent = item.medium === "book" ? "Mark Read" : "Mark Watched";
          markBtn.append(ms);
          markBtn.addEventListener("click", () => appHooks.openItemDialog?.(item, { defaultStatus: "consumed" }));
          actions.append(markBtn);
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
          renderShelfList();
          showUndoToast(`Deleted "${item.title}"`, {
            durationMs: 5000,
            tone: "danger",
            keepaliveUrl: `/api/library/${encodeURIComponent(item.id)}`,
            keepaliveMethod: "DELETE",
            onUndo: () => {
              state.shelfItems.unshift(removed);
              renderShelfList();
            },
            onCommit: ({ keepalive } = {}) => {
              if (!keepalive) {
                apiJson(`/api/taste?medium=${encodeURIComponent(state.medium)}`)
                  .then((t) => {
                    state.taste = t.taste;
                    updateCountsUi();
                  })
                  .catch(() => undefined);
              }
            },
          });
        });

        actions.append(delBtn);
        card.append(head, actions, body);
        list.append(card);
      }
    },
    { focusContainer: panel },
  );
}

export function wireLibraryEvents() {
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".filter-pill")).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.shelfStatus = btn.dataset.shelfStatus;
      state.shelfGenres = null;
      if (state.shelfStatus !== "consumed" && state.shelfStatus !== "all") {
        state.shelfRating = "";
      }
      document.querySelectorAll(".filter-pill").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      renderShelfFilterControls();
      loadShelf();
    });
  });

  let searchTimer = null;
  $("shelf-search-input").addEventListener("input", (e) => {
    state.shelfSearch = e.target.value;
    clearTimeout(searchTimer);
    searchTimer = window.setTimeout(loadShelf, 180);
  });
  $("shelf-filters-toggle-btn").addEventListener("click", () => {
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
  $("shelf-filters-clear-btn").addEventListener("click", () => {
    state.shelfRating = "";
    state.shelfGenre = "";
    state.shelfGenres = null;
    renderShelfFilterControls();
    loadShelf();
  });
  renderShelfFilterControls();
}
