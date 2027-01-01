/* Picks — Taste Tab: Rating/Genre Stats, Top Creators, Taste Notes & External Sync Connector */

import { showToast } from "toolbox-ui";
import { apiJson, refreshAllData } from "../api.js";
import { $, formatShortTime } from "../dom.js";
import { appHooks, state } from "../state.js";

let _syncPollTimer = null;

export function stopSyncPolling() {
  if (_syncPollTimer) {
    clearInterval(_syncPollTimer);
    _syncPollTimer = null;
  }
}

export function startSyncPolling() {
  stopSyncPolling();
  const fb = $("sync-feedback-msg");
  _syncPollTimer = window.setInterval(async () => {
    try {
      const res = await apiJson("/api/sync/status");
      state.sync = res.sync;
      renderSyncBadges();
      if (res.sync?.syncing) {
        fb.hidden = false;
        fb.textContent = res.sync.progress || "Syncing from external library...";
      } else {
        stopSyncPolling();
        const r = res.sync?.last_pull_result;
        if (r) {
          fb.hidden = false;
          fb.textContent = r.ok === false
            ? r.error || "Pull failed."
            : `Pulled ${r.fetched || 0} record(s): ${r.created || 0} new, ${r.updated || 0} updated.`;
        }
        await refreshAllData();
      }
    } catch {
      stopSyncPolling();
    }
  }, 1500);
}

export async function runSyncPull(full) {
  const fb = $("sync-feedback-msg");
  fb.hidden = false;
  const syncTarget = state.sync?.name || "connector";
  fb.textContent = full
    ? `Starting full backfill from ${syncTarget}...`
    : "Pulling recent updates...";
  try {
    const res = await apiJson("/api/sync/pull", {
      method: "POST",
      body: JSON.stringify({ full }),
    });
    state.sync = res.sync;
    renderSyncBadges();
    const r = res.result || {};
    if (r.started && r.background) {
      fb.textContent = res.sync?.progress || "Fetching your library in the background...";
      startSyncPolling();
      return;
    }
    fb.textContent = r.ok === false
      ? r.error || "Pull failed."
      : `Pulled ${r.fetched || 0} record(s): ${r.created || 0} new, ${r.updated || 0} updated.`;
    await refreshAllData();
  } catch (err) {
    fb.textContent = err.message || "Pull failed.";
  }
}

export function renderSyncBadges() {
  const s = state.sync;
  const syncCard = $("sync-card");
  const syncDetails = $("sync-details");
  const cardBadge = $("sync-status-badge");
  const cardTitle = $("sync-card-title");
  const metaRows = $("sync-meta-rows");
  const pendingList = $("sync-pending-list");
  const pullBtn = $("sync-pull-btn");
  const fullPullBtn = $("sync-full-pull-btn");
  const flushBtn = $("sync-flush-btn");

  if (!s || !s.configured) {
    if (syncCard) syncCard.dataset.configured = "false";
    if (syncDetails) syncDetails.open = false;
    cardTitle.textContent = "External Sync Connector";
    cardBadge.className = "badge";
    cardBadge.textContent = "Not configured";
    metaRows.textContent = "Add data/custom_sync_hook.py to enable two-way sync.";
    pendingList.hidden = true;
    pullBtn.hidden = true;
    fullPullBtn.hidden = true;
    flushBtn.hidden = true;
    return;
  }

  if (syncCard) syncCard.dataset.configured = "true";
  if (syncDetails) syncDetails.open = true;
  cardTitle.textContent = s.name || "External Sync Connector";
  pullBtn.hidden = false;
  fullPullBtn.hidden = false;
  flushBtn.hidden = (s.pending_count + s.error_count) === 0;

  if (!s.ready) {
    cardBadge.className = "badge pill-warn";
    cardBadge.textContent = "Setup needed";
  } else if (s.syncing) {
    cardBadge.className = "badge pill-accent";
    cardBadge.textContent = "Syncing...";
  } else if (s.error_count > 0) {
    cardBadge.className = "badge pill-danger";
    cardBadge.textContent = `${s.error_count} sync error${s.error_count > 1 ? "s" : ""}`;
  } else if (s.pending_count > 0) {
    cardBadge.className = "badge pill-warn";
    cardBadge.textContent = `${s.pending_count} pending`;
  } else {
    cardBadge.className = "badge badge-quiet";
    cardBadge.dataset.tone = "ok";
    const dot = document.createElement("i");
    dot.className = "badge-dot";
    dot.setAttribute("aria-hidden", "true");
    const lbl = document.createElement("span");
    lbl.textContent = "Connected";
    cardBadge.replaceChildren(dot, lbl);
  }

  metaRows.replaceChildren();
  const lines = [];
  if (s.ready_detail && !s.ready) lines.push(s.ready_detail);
  lines.push(`Last pull: ${s.last_pull_at ? formatShortTime(s.last_pull_at) : "Never"}`);
  lines.push(`Last push: ${s.last_push_at ? formatShortTime(s.last_push_at) : "Never"}`);
  if (s.last_error) lines.push(`Last error: ${s.last_error}`);
  for (const line of lines) {
    const d = document.createElement("div");
    d.textContent = line;
    metaRows.append(d);
  }

  if ((s.pending_items || []).length > 0) {
    pendingList.hidden = false;
    pendingList.replaceChildren();
    for (const item of s.pending_items) {
      const row = document.createElement("div");
      row.textContent = `${item.title} (${item.rating || "unrated"}) — ${item.status}${item.error ? `: ${item.error}` : ""}`;
      pendingList.append(row);
    }
  } else {
    pendingList.hidden = true;
  }
}

function buildBarRow(label, count, maxVal) {
  const row = document.createElement("div");
  row.className = "bar-row";
  const lbl = document.createElement("span");
  lbl.textContent = label;
  const track = document.createElement("div");
  track.className = "bar-track";
  const fill = document.createElement("div");
  fill.className = "bar-fill";
  fill.style.width = `${Math.round((count / maxVal) * 100)}%`;
  track.append(fill);
  const num = document.createElement("span");
  num.className = "num muted";
  num.textContent = String(count);
  row.append(lbl, track, num);
  return row;
}

export function renderTasteTab() {
  const taste = state.taste;
  if (!taste) return;
  $("taste-notes-input").value = taste.notes || "";

  const rWrap = $("taste-ratings-bars");
  rWrap.replaceChildren();
  const ratings = taste.ratings || {};
  const maxR = Math.max(1, ...Object.values(ratings));
  for (const label of ["Great", "Good", "Meh", "Bad"]) {
    rWrap.append(buildBarRow(label, ratings[label] || 0, maxR));
  }

  const gWrap = $("taste-genres-bars");
  gWrap.replaceChildren();
  const topGenres = (taste.genres || []).filter((g) => g.count > 0).slice(0, 8);
  const maxG = Math.max(1, ...topGenres.map((g) => g.count));
  if (!topGenres.length) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "No rated items yet.";
    gWrap.append(p);
  } else {
    for (const g of topGenres) {
      gWrap.append(buildBarRow(g.name, g.count, maxG));
    }
  }

  const cWrap = $("taste-creators-chips");
  cWrap.replaceChildren();
  const creators = taste.top_creators || [];
  if (!creators.length) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "Rate items to list your top creators.";
    cWrap.append(p);
  } else {
    for (const c of creators) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "tb-chip";
      const lbl = document.createElement("span");
      lbl.textContent = c.name;
      const cnt = document.createElement("span");
      cnt.className = "genre-chip-count num";
      cnt.textContent = String(c.count);
      btn.append(lbl, cnt);
      btn.addEventListener("click", () => {
        appHooks.setActiveTab?.("explore");
        appHooks.startExploration?.({
          query: `Works with the voice or craft of ${c.name}`,
          label: c.name,
        });
      });
      cWrap.append(btn);
    }
  }

  renderSyncBadges();
}

export function wireSettingsEvents() {
  const statsGroup = document.querySelector(".taste-stats-group");
  if (statsGroup) {
    /** @type {NodeListOf<HTMLElement>} */ (statsGroup.querySelectorAll(".taste-stat-tab")).forEach((tabBtn) => {
      tabBtn.addEventListener("click", () => {
        const nextPanel = tabBtn.dataset.statPanel || "genres";
        statsGroup.setAttribute("data-active-stat", nextPanel);
        statsGroup.querySelectorAll(".taste-stat-tab").forEach((btn) => {
          const active = btn === tabBtn;
          btn.setAttribute("aria-selected", String(active));
          btn.setAttribute("aria-pressed", String(active));
        });
      });
    });
  }

  $("taste-notes-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const notes = $("taste-notes-input").value;
    try {
      await apiJson("/api/taste/notes", {
        method: "PUT",
        body: JSON.stringify({ medium: state.medium, notes }),
      });
      $("taste-notes-status").textContent = "Saved";
      window.setTimeout(() => ($("taste-notes-status").textContent = ""), 2000);
    } catch (err) {
      showToast(err.message || "Could not save notes.", { tone: "danger" });
    }
  });

  $("sync-pull-btn").addEventListener("click", () => runSyncPull(false));
  $("sync-full-pull-btn").addEventListener("click", () => runSyncPull(true));
  $("sync-flush-btn").addEventListener("click", async () => {
    const fb = $("sync-feedback-msg");
    fb.hidden = false;
    fb.textContent = "Pushing pending ratings...";
    try {
      const res = await apiJson("/api/sync/flush", { method: "POST" });
      state.sync = res.sync;
      renderSyncBadges();
      fb.textContent = res.result?.ok
        ? `Pushed ${res.result.synced || 0} item(s).`
        : res.result?.error || "Push finished with errors.";
      if (state.tab === "shelf") await appHooks.loadShelf?.();
    } catch (err) {
      fb.textContent = err.message || "Push failed.";
    }
  });
}
