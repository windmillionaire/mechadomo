/* Habits — AI Advisor Split-Pane backed by toolbox-ui createAdvisorController */

import {
  createAdvisorController,
  initAdvisorDrawer,
  initPaneResizer,
} from "toolbox-ui";
import { $, showToast } from "./dom.js";
import {
  effortDisplay,
  formatReminderSchedule,
  localDateIso,
  prettyShortDate,
  tzHeaders,
} from "./format.js";
import { actions, metricByKey, refs, state, tagLabelFor } from "./state.js";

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
  if (raw.includes("read") || raw.includes("view") || detail.includes("habits_snapshot")) {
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
  if (action === "update_metrics") {
    if (p.goal_preset) rows.push(["Preset", String(p.goal_preset)]);
    if (p.goal_statement) rows.push(["Goal", String(p.goal_statement)]);
    if (Array.isArray(p.metrics) && p.metrics.length) {
      const names = p.metrics
        .map((m) => {
          const lbl = m?.label || m?.key || "Metric";
          const lag = Number(m?.lag_days || 0) >= 1 ? " (+1d)" : "";
          const src = m?.source === "health" ? " [Health]" : "";
          return `${lbl}${lag}${src}`;
        })
        .join(", ");
      rows.push(["Metrics", names]);
    }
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
      .map((item) => (typeof item === "string" ? item : item.label || item.tag || item.slug || pr.title))
      .filter(Boolean);
    if (labels.length) rows.push(["Tags", labels.join(", ")]);
  } else if (action === "update_experiment") {
    const targetExp = (state.dashboard?.analytics?.experiments || []).find(
      (e) => e.id === p.experiment_id,
    );
    rows.push(["Experiment", targetExp ? targetExp.title : p.title || p.experiment_id || pr.title]);
    if (p.start_date) {
      const sd = String(p.start_date).slice(0, 10);
      rows.push(["Start date", /^\d{4}-\d{2}-\d{2}$/.test(sd) ? `${prettyShortDate(sd)} (${sd})` : sd]);
    }
    if (p.target_days) rows.push(["Trial length", `${p.target_days} days`]);
    if (p.rule_text) rows.push(["Rule", String(p.rule_text)]);
    const vcfg = p.variable_config || p.variable || null;
    if (vcfg && typeof vcfg === "object") {
      const vSrc = vcfg.source === "health" ? "Health" : "Manual";
      rows.push(["Variable", `${vcfg.label || p.title || "Input"} (${vSrc})`]);
    }
    const outObj = p.outcome_config || p.outcome || null;
    const tm =
      outObj?.label ||
      (p.target_metric ? metricByKey(p.target_metric)?.label || p.target_metric : "");
    if (tm) {
      const lagTxt = Number(outObj?.lag_days || 0) >= 1 ? " (+1d)" : "";
      const outSrc = outObj?.source === "health" ? " · Health" : "";
      rows.push(["Outcome", `${tm}${lagTxt}${outSrc}`]);
    }
  } else if (action === "start_experiment" || action === "pause_and_start_experiment") {
    if (action === "pause_and_start_experiment" && p.pause_experiment_id) {
      const pausedExp = (state.dashboard?.analytics?.experiments || []).find(
        (e) => e.id === p.pause_experiment_id,
      );
      rows.push(["Pauses", pausedExp ? pausedExp.title : String(p.pause_experiment_id)]);
    }
    if (p.status === "queued") {
      const blk = (state.dashboard?.analytics?.experiments || []).find(
        (e) => e.id === p.waiting_on_experiment_id,
      );
      rows.push(["Status", blk ? `Queued behind "${blk.title}"` : "Queued"]);
    }
    const vcfg = p.variable_config || p.variable || null;
    if (vcfg && typeof vcfg === "object") {
      const vSrc = vcfg.source === "health" ? "Health" : "Manual";
      rows.push(["Variable", `${vcfg.label || p.title || "Input"} (${vSrc})`]);
    }
    const outObj = p.outcome_config || p.outcome || p.metric || null;
    const tm =
      outObj?.label ||
      (p.target_metric ? metricByKey(p.target_metric)?.label || p.target_metric : "");
    if (tm) {
      const lagTxt = Number(outObj?.lag_days || 0) >= 1 ? " (+1d)" : "";
      const outSrc = outObj?.source === "health" ? " · Health" : "";
      rows.push(["Outcome", `${tm}${lagTxt}${outSrc}`]);
    }
    if (p.rule_text) rows.push(["Rule", p.rule_text]);
    const cadLbl = p.cadence === "session" ? "Per-session" : "Daily";
    const sd = p.start_date ? String(p.start_date).slice(0, 10) : "";
    const meta = [
      cadLbl,
      sd ? `Start ${sd}` : "",
      p.effort || p.lift ? effortDisplay(p.effort || p.lift) : "",
      p.target_days ? `${p.target_days}d trial` : "7d trial",
      p.reminder_time ? `Remind ${p.reminder_time}` : "",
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
      const remLabels = removes
        .map((r) => {
          const rid = typeof r === "string" ? r : r?.id || r?.target_id || "";
          const found = (state.reminders || []).find((x) => x.id === rid || x.target_id === rid);
          return found ? found.title : rid;
        })
        .filter(Boolean);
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
function proposalActionLabel(actionType, payload = null) {
  if (actionType === "update_metrics") return "Update metrics";
  if (actionType === "manage_tags") return "Update tags";
  if (actionType === "add_context_tag") return "Add tag";
  if (actionType === "update_experiment") return "Update trial";
  if (actionType === "start_experiment") {
    if (payload?.status === "queued") return "Queue trial";
    if (payload?.status === "playbook") return "Add habit";
    return "Start trial";
  }
  if (actionType === "pause_and_start_experiment") return "Pause & start";
  if (actionType === "graduate_experiment") return "Move to Habits";
  if (actionType === "shelve_experiment") return "Pause";
  if (actionType === "archive_experiment") return "Archive";
  if (actionType === "manage_reminders") return "Save reminders";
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

async function refreshAfterProposal() {
  await actions.loadDashboard();
}

export async function loadAdvisorThreads() {
  if (!_advisorCtrl) return;
  await _advisorCtrl.ensureLoaded({ force: true });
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
  showToast("Prompt ready in AI Advisor", { tone: "accent", durationMs: 2800 });
}

export function buildTagSignalsPrompt(metricLabel = "") {
  const scope = metricLabel ? ` for ${metricLabel}` : "";
  return `Look at my tag correlations${scope} over the last ${state.windowDays} days. In a few short sentences, what stands out and what single experiment might be worth testing?`;
}

export function wireAdvisorEvents() {
  if (_initialized) return;
  _initialized = true;

  refs.advisorResizerCtl = initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: "habits.advisorWidthPx",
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
    storageKeyOpen: "habits.advisorOpen",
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
    starterPromptsEl: $("advisor-prompts"),
    starterPrompts: [
      {
        label: "Design an experiment",
        prompt: "Help me design a simple experiment for what I want to improve next.",
      },
      {
        label: "Any patterns?",
        prompt: "Look at my active experiments, recent check-ins, and notes. What stands out?",
      },
      {
        label: "Review trials",
        prompt: "Review my active trials and habits. What should stay, pause, or change?",
      },
      {
        label: "Plan reminders",
        prompt: "Propose a calm, low-nag reminder plan for my active habits and daily check-in.",
      },
    ],
    drawerCtrl: refs.advisorPaneCtl,
    fenceTag: "habits-proposal",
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
      active_tab: state.activeView || "experiments",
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
        "Ask about patterns in your logs, brainstorm experiments for your goal, or tune your metrics and tags.";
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
        actionLabel: proposalActionLabel(action, pr.payload),
        summary: pr.summary || pr.payload?.rule_text || "",
      };
    },
    renderProposalPreview: (pr) => buildProposalPreview(pr),
    onProposalApplied: async () => {
      await refreshAfterProposal();
    },
    onProposalUndone: async () => {
      await refreshAfterProposal();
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
