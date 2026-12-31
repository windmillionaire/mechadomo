/* Focus Lab — AI Advisor Split-Pane backed by toolbox-ui createAdvisorController */

import {
  createAdvisorController,
  initAdvisorDrawer,
  initPaneResizer,
} from "toolbox-ui";
import { $, showToast } from "./dom.js";
import {
  FACET_SLOTS,
  effortDisplay,
  formatReminderSchedule,
  localDateIso,
  tzHeaders,
} from "./format.js";
import { actions, facetSpec, refs, state, tagLabelFor } from "./state.js";

/** @type {ReturnType<typeof createAdvisorController> | null} */
let _advisorCtrl = null;
let _initialized = false;

export function setAdvisorOpenSafe(open, { persist = true } = {}) {
  if (!refs.advisorPaneCtl) return;
  const allowed = state.config.advisor_enabled !== false;
  refs.advisorPaneCtl.setOpen(Boolean(open) && allowed, { persist });
}

/** @param {Record<string, any> | null | undefined} step @returns {string} */
export function friendlyToolLabel(step) {
  const raw = String(step?.tool || "").toLowerCase();
  const detail = String(step?.detail || "").toLowerCase();
  if (
    raw.includes("python") ||
    detail.includes("python") ||
    raw.includes("command") ||
    raw.includes("bash") ||
    raw.includes("shell")
  ) {
    return "Looking for patterns...";
  }
  if (raw.includes("read") || raw.includes("view") || detail.includes("focus_snapshot")) {
    return "Checking your logs...";
  }
  if (raw.includes("grep") || raw.includes("search") || raw.includes("find")) {
    return "Scanning entries...";
  }
  if (raw.includes("write") || raw.includes("edit")) {
    return "Checking numbers...";
  }
  return "Reviewing your logs...";
}

/** @param {Record<string, any>} pr @returns {HTMLElement | null} */
function buildProposalPreview(pr) {
  const p = pr.payload || {};
  const action = pr.action || pr.action_type || "";
  /** @type {Array<[string, string]>} */
  const rows = [];
  if (action === "update_facets") {
    const fObj = p.facets && typeof p.facets === "object" ? p.facets : p;
    for (const slot of FACET_SLOTS) {
      const patch = fObj?.[slot];
      if (!patch || typeof patch !== "object") continue;
      const cur = facetSpec(slot);
      const nextLbl = patch.label || cur.label;
      let optsList = [];
      if (Array.isArray(patch.options) && patch.options.length === 3) {
        optsList = patch.options;
      } else if (patch.options && typeof patch.options === "object") {
        optsList = ["1", "2", "3"].map((k) => patch.options[k] ?? patch.options[Number(k)] ?? cur.options[k]);
      } else {
        optsList = ["1", "2", "3"].map((k) => cur.options[k]);
      }
      const visText = patch.enabled === false ? " (hidden)" : "";
      rows.push([
        cur.label === nextLbl ? nextLbl : `${cur.label} → ${nextLbl}`,
        `${optsList.join(" / ")}${visText}`,
      ]);
    }
    if ("show_meds" in p) {
      rows.push(["Medication bar", p.show_meds === true ? "Show" : p.show_meds === false ? "Hide" : "Auto"]);
    }
    const isFresh = ["discontinuous", "fresh", "reset", "new", "new_metric", "break"].includes(
      String(p.continuity || "").toLowerCase(),
    );
    rows.push([
      "History",
      isFresh ? "Start fresh from today (older logs stay separate)" : "Keep mapped onto existing logs",
    ]);
  } else if (action === "manage_tags") {
    const addList = (Array.isArray(p.add) ? p.add : Array.isArray(p.tags) ? p.tags : [])
      .map((i) => (typeof i === "string" ? i : i?.label || i?.tag || i?.slug || ""))
      .filter(Boolean);
    const renList = (Array.isArray(p.rename) ? p.rename : [])
      .map((i) => `${i?.from_slug || i?.from || i?.old_slug || ""} → ${i?.to_label || i?.to || i?.label || ""}`)
      .filter((s) => s.length > 3);
    const remList = (Array.isArray(p.remove) ? p.remove : [])
      .map((i) => (typeof i === "string" ? tagLabelFor(i) : i?.label || i?.slug || ""))
      .filter(Boolean);
    const mergeList = (Array.isArray(p.merge) ? p.merge : [])
      .map((m) => {
        if (!m || typeof m !== "object") return "";
        const rawFrom = m.from_slugs || m.from || [];
        const from = (Array.isArray(rawFrom) ? rawFrom : [rawFrom])
          .map((s) => tagLabelFor(String(s)))
          .filter(Boolean);
        const into = m.into_label || (m.into_slug || m.into ? tagLabelFor(String(m.into_slug || m.into)) : "");
        return from.length && into ? `${from.join(" + ")} → ${into}` : "";
      })
      .filter(Boolean);
    if (addList.length) rows.push(["Add", addList.join(", ")]);
    if (mergeList.length) rows.push(["Merge (past entries re-tagged)", mergeList.join("; ")]);
    if (renList.length) rows.push(["Rename", renList.join(", ")]);
    if (remList.length) rows.push(["Remove", remList.join(", ")]);
  } else if (action === "add_context_tag") {
    const list = Array.isArray(p.tags) ? p.tags : [p];
    const labels = list
      .map((item) =>
        typeof item === "string"
          ? item
          : `${item.label || item.tag || item.slug || pr.title} (${item.category === "feel" ? "Med effect" : "General"})`,
      )
      .filter(Boolean);
    if (labels.length) rows.push(["Tags", labels.join(", ")]);
  } else if (action === "add_catalog_idea" || action === "start_experiment") {
    if (p.rule_text) rows.push(["Rule", p.rule_text]);
    const meta = [
      p.goal ? `Area: ${p.goal}` : "",
      p.effort || p.lift ? effortDisplay(p.effort || p.lift) : "",
      p.target_days ? `${p.target_days}d trial` : "7d trial",
    ].filter(Boolean);
    if (meta.length) rows.push(["Setup", meta.join(" · ")]);
    if (p.why_it_helps) rows.push(["Why", p.why_it_helps]);
  } else if (
    action === "graduate_experiment" ||
    action === "shelve_experiment" ||
    action === "archive_experiment"
  ) {
    const targetExp = (state.dashboard?.analytics?.experiments || []).find((e) => e.id === p.experiment_id);
    rows.push(["Experiment", targetExp ? targetExp.title : p.experiment_id || pr.title]);
    const nextStatus =
      action === "graduate_experiment"
        ? "Habits"
        : action === "shelve_experiment"
          ? "Paused"
          : "Archived";
    rows.push(["Status", nextStatus]);
    if (p.verdict_note) rows.push(["Note", p.verdict_note]);
  } else if (action === "manage_reminders") {
    const upserts = Array.isArray(p.upsert)
      ? p.upsert
      : Array.isArray(p.reminders)
        ? p.reminders
        : [];
    for (const item of upserts) {
      if (!item || typeof item !== "object") continue;
      const sched = formatReminderSchedule(item);
      const label = item.title || pr.title || "Reminder";
      const extras = [];
      if (item.enabled === false) extras.push("paused");
      if (item.skip_if_done !== false) extras.push("skips if done");
      rows.push([label, extras.length ? `${sched} (${extras.join(", ")})` : sched]);
    }
    const removes = Array.isArray(p.remove) ? p.remove : [];
    if (removes.length) {
      const remLabels = removes.map((r) => {
        const rid = typeof r === "string" ? r : r?.id || r?.target_id || "";
        const found = (state.reminders || []).find((x) => x.id === rid || x.target_id === rid);
        return found ? found.title : rid;
      }).filter(Boolean);
      if (remLabels.length) rows.push(["Remove", remLabels.join(", ")]);
    }
  }

  const wrap = document.createElement("div");
  if (rows.length) {
    const box = document.createElement("div");
    box.className = "proposal-preview";
    for (const [k, v] of rows) {
      const r = document.createElement("div");
      r.className = "proposal-preview-row";
      const ks = document.createElement("span");
      ks.className = "proposal-preview-key";
      ks.textContent = `${k}:`;
      const vs = document.createElement("span");
      vs.textContent = String(v);
      r.append(ks, vs);
      box.append(r);
    }
    wrap.append(box);
  }

  if (Object.keys(p).length > 0) {
    const details = document.createElement("details");
    details.className = "proposal-payload-details";
    const summary = document.createElement("summary");
    summary.textContent = "Inspect payload";
    const pre = document.createElement("pre");
    const code = document.createElement("code");
    code.textContent = JSON.stringify(p, null, 2);
    pre.append(code);
    details.append(summary, pre);
    wrap.append(details);
  }
  return wrap.childElementCount > 0 ? wrap : null;
}

/** @param {string} actionType @returns {string} */
function proposalActionLabel(actionType) {
  if (actionType === "update_facets") return "Update buttons";
  if (actionType === "manage_tags") return "Update tags";
  if (actionType === "add_context_tag") return "Add tag";
  if (actionType === "add_catalog_idea") return "Save idea";
  if (actionType === "start_experiment") return "Start 7-day test";
  if (actionType === "graduate_experiment") return "Move to Habits";
  if (actionType === "shelve_experiment") return "Pause for later";
  if (actionType === "archive_experiment") return "Archive";
  if (actionType === "manage_reminders") return "Save reminder plan";
  return "Apply";
}

function syncVisibleThreadSelect() {
  const sel = $("chat-thread-select");
  if (!sel) return;
  const visibleThreads = (state.advisorThreads || []).filter(
    (th) => !state.pendingDeletes.threads.has(th.id),
  );
  sel.replaceChildren();
  for (const th of visibleThreads) {
    const opt = document.createElement("option");
    opt.value = th.id;
    opt.textContent = th.title || "Advisor";
    if (th.id === state.activeThreadId) opt.selected = true;
    sel.append(opt);
  }
  const delBtn = $("chat-delete-thread-btn");
  if (delBtn) delBtn.hidden = visibleThreads.length <= 1;
}

/**
 * @param {Record<string, any>} prop
 * @param {Record<string, any>} data
 */
async function refreshAfterProposal(prop, data) {
  state.fullCatalogLoaded = false;
  await actions.loadDashboard();
  const act = String(prop?.action || prop?.action_type || "");
  const addedIdea =
    act === "add_catalog_idea" ||
    (Array.isArray(data?.applied) &&
      data.applied.some((p) => String(p?.action || p?.action_type || "") === "add_catalog_idea")) ||
    (Array.isArray(prop?.payload?.proposals) &&
      prop.payload.proposals.some((p) => String(p?.action || p?.action_type || "") === "add_catalog_idea"));
  if (addedIdea) {
    await actions.dealLabCards(false);
  }
}

export async function loadAdvisorThreads() {
  if (!_advisorCtrl) return;
  await _advisorCtrl.ensureLoaded({ force: true });
}

export async function loadAdvisorThread(threadId) {
  if (!_advisorCtrl || !threadId) return;
  await _advisorCtrl.selectThread(threadId);
}

export async function sendAdvisorMessage(rawText) {
  if (!_advisorCtrl) return;
  if (!_advisorCtrl.getThreadId()) {
    await _advisorCtrl.ensureLoaded();
  }
  await _advisorCtrl.send(rawText);
}

export async function openAdvisorWithPrompt(
  promptText,
  { newThread = true, autoSend = true } = {},
) {
  if (state.config.advisor_enabled === false) {
    showToast("AI Advisor is not enabled.", { tone: "warm" });
    return;
  }
  const clean = String(promptText || "").trim();
  if (!clean || !_advisorCtrl) return;
  setAdvisorOpenSafe(true);
  await _advisorCtrl.ensureLoaded();
  if (_advisorCtrl.isStreaming()) {
    _advisorCtrl.prefill(clean, { focus: true, flash: true });
    showToast("Advisor is still replying — prompt is ready below.", {
      tone: "warm",
      durationMs: 3200,
    });
    return;
  }
  if (newThread && (_advisorCtrl.getMessages() || []).length > 0) {
    await _advisorCtrl.createThread();
  }
  if (autoSend) {
    await _advisorCtrl.send(clean);
    return;
  }
  _advisorCtrl.prefill(clean, { focus: true, flash: true });
  showToast("Prompt ready in AI Advisor — press Enter to send", {
    tone: "accent",
    durationMs: 3200,
  });
}

export function buildMoodWatchPrompt() {
  const mLbl = facetSpec("mood").label.toLowerCase();
  return `My recent ${mLbl} ratings have been lower lately. In a few short sentences, what seems connected to those rougher days over the last ${state.windowDays} days, and is there one small thing worth trying?`;
}

export function buildMedComparePrompt() {
  return `Briefly compare my med days vs. no-med days over the last ${state.windowDays} days (focus, mood, and any wear-off timing). Keep it short.`;
}

export function buildPostDosePrompt() {
  return `Briefly summarize how my ratings shift after taking meds over the last ${state.windowDays} days, and what tends to show up around wear-off or crash times.`;
}

export function buildTagSignalsPrompt() {
  return `Look at my tag correlations over the last ${state.windowDays} days. In a few short sentences, what tags seem most linked to better or rougher days?`;
}

export function buildPrescriberQuestionsPrompt() {
  return `Based on my last ${state.windowDays} days of logs, draft 4–5 short, practical questions I could bring to a doctor or prescriber visit.`;
}

export function wireAdvisorEvents() {
  if (_initialized) return;
  _initialized = true;

  refs.advisorResizerCtl = initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: "focus.advisorWidthPx",
    minPx: 340,
    maxRatio: 0.72,
    minMainPx: 360,
  });

  refs.advisorPaneCtl = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: "focus.advisorOpen",
    breakpointPx: 960,
    onOpen: () => {
      state.advisorOpen = true;
      document.documentElement.classList.toggle("advisor-drawer-open", window.innerWidth <= 960);
      if (state.user && !state.activeThreadId) {
        _advisorCtrl?.ensureLoaded();
      }
    },
    onClose: () => {
      state.advisorOpen = false;
      document.documentElement.classList.remove("advisor-drawer-open");
    },
  });
  state.advisorOpen = refs.advisorPaneCtl.isOpen();

  _advisorCtrl = createAdvisorController({
    messagesEl: $("advisor-messages"),
    formEl: $("advisor-form"),
    inputEl: $("advisor-input"),
    sendBtn: $("chat-send-btn"),
    stopBtn: $("chat-cancel-btn"),
    statusEl: $("advisor-status"),
    threadSelectEl: $("chat-thread-select"),
    newThreadBtn: $("chat-reset-btn"),
    deleteThreadBtn: null,
    drawerCtrl: refs.advisorPaneCtl,
    fenceTag: "focus-proposal",
    useThreads: true,
    defaultThreadTitle: "Advisor",
    cancelGraceMs: 1500,
    streamUrl: "/api/advisor/stream",
    cancelUrl: "/api/advisor/cancel",
    applyProposalUrl: "/api/advisor/proposals/apply",
    batchApplyUrl: "/api/advisor/proposals/batch-apply",
    dismissUrl: "/api/advisor/proposals/dismiss",
    undoProposalUrl: "/api/advisor/proposals/undo",
    threadsUrl: "/api/advisor/threads",
    getThreadMessagesUrl: (id) => `/api/advisor/threads/${encodeURIComponent(id)}`,
    getCreateThreadBody: () => ({ title: "Advisor" }),
    getRequestBody: ({ message, threadId }) => ({
      message,
      thread_id: threadId,
      today: localDateIso(),
      model: "auto",
      active_tab: state.activeTab || "",
    }),
    getHeaders: () => tzHeaders(),
    quickPromptSelector: "[data-quick-prompt]",
    onThreadsChanged: (nextThreads, activeId) => {
      state.advisorThreads = nextThreads;
      state.activeThreadId = activeId;
      syncVisibleThreadSelect();
    },
    renderEmptyState: () => {
      const welcome = document.createElement("div");
      welcome.className = "chat-msg chat-msg-assistant";
      welcome.textContent =
        "Ask about patterns in your logs, draft a 7-day experiment, or adjust button labels and tags.";
      return welcome;
    },
    formatToolStep: (st) => {
      const lbl = friendlyToolLabel(st).replace(/\.\.\.$/, "");
      const dur = st.duration ? `${st.duration}s` : st.state === "DONE" ? "done" : "...";
      return `${lbl} (${dur})`;
    },
    formatProposal: (pr) => {
      const action = pr.action || pr.action_type || "";
      return {
        ...pr,
        action,
        actionLabel: proposalActionLabel(action),
        summary: pr.summary || pr.payload?.rule_text || "",
      };
    },
    renderProposalPreview: (pr) => buildProposalPreview(pr),
    onProposalApplied: async (prop, data) => {
      await refreshAfterProposal(prop, data);
    },
    onProposalUndone: async (prop, data) => {
      await refreshAfterProposal(prop, data);
    },
    notify: (msg, opts) => showToast(msg, opts),
    onTablePaste: (mdTable) => {
      const ta = $("advisor-input");
      if (!ta) return;
      const start = ta.selectionStart ?? ta.value.length;
      const end = ta.selectionEnd ?? ta.value.length;
      const before = ta.value.slice(0, start);
      const after = ta.value.slice(end);
      const prefix = before && !before.endsWith("\n") ? "\n" : "";
      ta.value = `${before}${prefix}${mdTable}${after}`;
      const caret = before.length + prefix.length + mdTable.length;
      ta.selectionStart = ta.selectionEnd = caret;
      ta.dispatchEvent(new Event("input", { bubbles: true }));
      showToast("Formatted pasted table as Markdown.", { tone: "ok", durationMs: 2600 });
    },
    onEvent: (evType, ev) => {
      if (evType === "done") {
        const secs = ev.duration_seconds ?? ev.elapsed_s;
        if (secs !== undefined && secs !== null) {
          const statusEl = $("advisor-status");
          if (statusEl) statusEl.textContent = `Done (${secs}s)`;
        }
      }
    },
  });

  $("chat-delete-thread-btn")?.addEventListener("click", async () => {
    const targetId = state.activeThreadId;
    if (!targetId || !_advisorCtrl) return;
    const targetThread = state.advisorThreads.find((t) => t.id === targetId);
    const nextThread = state.advisorThreads.find(
      (t) => t.id !== targetId && !state.pendingDeletes.threads.has(t.id),
    );
    state.pendingDeletes.threads.add(targetId);
    syncVisibleThreadSelect();
    if (nextThread) {
      await _advisorCtrl.selectThread(nextThread.id);
    }
    showToast(`Deleted thread "${targetThread?.title || "Advisor"}"`, {
      tone: "warm",
      onUndo: async () => {
        state.pendingDeletes.threads.delete(targetId);
        state.activeThreadId = targetId;
        syncVisibleThreadSelect();
        await _advisorCtrl?.selectThread(targetId);
      },
      onCommit: async () => {
        try {
          await fetch(`/api/advisor/threads/${encodeURIComponent(targetId)}`, {
            method: "DELETE",
            credentials: "same-origin",
            keepalive: true,
          });
          state.pendingDeletes.threads.delete(targetId);
          state.advisorThreads = state.advisorThreads.filter((t) => t.id !== targetId);
          syncVisibleThreadSelect();
          if (_advisorCtrl && !_advisorCtrl.isStreaming()) {
            await _advisorCtrl.loadThreads();
          }
        } catch (err) {
          state.pendingDeletes.threads.delete(targetId);
          syncVisibleThreadSelect();
          showToast(/** @type {any} */ (err)?.message || "Failed to delete thread", { tone: "danger" });
        }
      },
    });
  });
}
