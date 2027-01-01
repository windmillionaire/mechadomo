/* Picks — External Sync Connector Dialog & Live Polling (launched from Settings -> This App) */

import { openDialog } from "toolbox-ui";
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
        if (fb) {
          fb.hidden = false;
          fb.textContent = res.sync.progress || "Syncing from external library...";
        }
      } else {
        stopSyncPolling();
        const r = res.sync?.last_pull_result;
        if (r && fb) {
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
  const syncTarget = state.sync?.name || "connector";
  if (fb) {
    fb.hidden = false;
    fb.textContent = full
      ? `Starting full backfill from ${syncTarget}...`
      : "Pulling recent updates...";
  }
  try {
    const res = await apiJson("/api/sync/pull", {
      method: "POST",
      body: JSON.stringify({ full }),
    });
    state.sync = res.sync;
    renderSyncBadges();
    const r = res.result || {};
    if (r.started && r.background) {
      if (fb) fb.textContent = res.sync?.progress || "Fetching your library in the background...";
      startSyncPolling();
      return;
    }
    if (fb) {
      fb.textContent = r.ok === false
        ? r.error || "Pull failed."
        : `Pulled ${r.fetched || 0} record(s): ${r.created || 0} new, ${r.updated || 0} updated.`;
    }
    await refreshAllData();
  } catch (err) {
    if (fb) fb.textContent = err.message || "Pull failed.";
  }
}

export function renderSyncBadges() {
  const s = state.sync;
  const syncBody = $("sync-dialog-body");
  const cardBadge = $("sync-status-badge");
  const cardTitle = $("sync-dialog-title");
  const metaRows = $("sync-meta-rows");
  const pendingList = $("sync-pending-list");
  const pullBtn = $("sync-pull-btn");
  const fullPullBtn = $("sync-full-pull-btn");
  const flushBtn = $("sync-flush-btn");
  if (!cardBadge || !cardTitle || !metaRows || !pendingList || !pullBtn || !fullPullBtn || !flushBtn) {
    return;
  }

  if (!s || !s.configured) {
    if (syncBody) syncBody.dataset.configured = "false";
    cardTitle.textContent = "External Sync Connector";
    cardBadge.className = "badge";
    cardBadge.textContent = s?.sample_disabled ? "Sample mode" : "Not configured";
    metaRows.textContent = s?.sample_disabled
      ? s.ready_detail || "External sync is disabled in Sample Workspace."
      : "Add data/custom_sync_hook.py to enable two-way sync.";
    pendingList.hidden = true;
    pullBtn.hidden = true;
    fullPullBtn.hidden = true;
    flushBtn.hidden = true;
    return;
  }

  if (syncBody) syncBody.dataset.configured = "true";
  cardTitle.textContent = s.name || "External Sync Connector";
  pullBtn.hidden = false;
  fullPullBtn.hidden = false;
  flushBtn.hidden = s.pending_count + s.error_count === 0;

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

export function openSyncDialog() {
  const dlg = $("sync-dialog");
  if (!dlg) return;
  const fb = $("sync-feedback-msg");
  if (fb) {
    if (state.sync?.syncing) {
      fb.hidden = false;
      fb.textContent = state.sync.progress || "Syncing from external library...";
    } else {
      fb.hidden = true;
      fb.textContent = "";
    }
  }
  renderSyncBadges();
  openDialog(dlg);
  void apiJson("/api/sync/status")
    .then((res) => {
      if (res?.sync) {
        state.sync = res.sync;
        renderSyncBadges();
        if (res.sync.syncing) startSyncPolling();
      }
    })
    .catch(() => undefined);
}

export function wireSettingsEvents() {
  $("sync-pull-btn")?.addEventListener("click", () => runSyncPull(false));
  $("sync-full-pull-btn")?.addEventListener("click", () => runSyncPull(true));
  $("sync-flush-btn")?.addEventListener("click", async () => {
    const fb = $("sync-feedback-msg");
    if (fb) {
      fb.hidden = false;
      fb.textContent = "Pushing pending ratings...";
    }
    try {
      const res = await apiJson("/api/sync/flush", { method: "POST" });
      state.sync = res.sync;
      renderSyncBadges();
      if (fb) {
        fb.textContent = res.result?.ok
          ? `Pushed ${res.result.synced || 0} item(s).`
          : res.result?.error || "Push finished with errors.";
      }
      if (state.tab === "shelf") await appHooks.loadShelf?.();
    } catch (err) {
      if (fb) fb.textContent = err.message || "Push failed.";
    }
  });
}
