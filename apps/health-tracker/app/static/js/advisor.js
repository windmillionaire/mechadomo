/* Health Tracker — AI Health Advisor Split-Pane Adapter (D9 createAdvisorController) */

import {
  createAdvisorController,
  focusIfFinePointer,
  initAdvisorDrawer,
  initPaneResizer,
  readSSEStream,
  renderMarkdown,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { loadAllData, scheduleUndoableDelete } from "./api.js";
import { $, setText, tzHeaders } from "./dom.js";
import { extractDefaultTitleFromMarkdown, formatWeight, getBubbleSelectedText } from "./format.js";
import { openNewIdeaDialog, openNewProtocolDialog } from "./modals/editors.js";
import { AUTO_RULE_LABELS, METRIC_LABELS, appHooks, pendingDeletes, state } from "./state.js";

/** @type {import("toolbox-ui").AdvisorController | null} */
let advisorCtrl = null;
let reusedDailyCheckinThreadId = "";
let lastStreamHadError = false;

export function setAdvisorOpen(open, opts) {
  state.advisorOpen = Boolean(open);
  if (state.advisorController) {
    state.advisorController.setOpen(open, opts);
  }
}

export function createLiveTurnController(renderBubbleFn) {
  let renderTimer = null;

  const scheduleRender = () => {
    if (renderTimer !== null) return;
    renderTimer = window.setTimeout(() => {
      renderTimer = null;
      renderBubbleFn();
    }, 65);
  };

  const finish = () => {
    if (renderTimer !== null) {
      window.clearTimeout(renderTimer);
      renderTimer = null;
    }
  };

  return { scheduleRender, finish };
}

/** @param {import("toolbox-ui").ToolTraceStep} step */
export function formatToolStepLabel(step) {
  const raw = String(step?.tool || "").toLowerCase();
  const detail = String(step?.detail || "").toLowerCase();
  if (raw.includes("command") || raw.includes("bash") || raw.includes("shell") || raw.includes("exec")) {
    if (detail.includes("python")) return "Running Python stats on your logs...";
    return "Running health data analysis...";
  }
  if (raw.includes("read") || raw.includes("view") || raw.includes("cat")) {
    if (detail.includes("meds") || detail.includes("lab")) return "Checking medications & labs...";
    if (detail.includes("intervention")) return "Reviewing habits & experiments...";
    return "Reading health logs...";
  }
  if (raw.includes("list") || raw.includes("find") || raw.includes("grep") || raw.includes("search")) {
    return "Inspecting health workspace...";
  }
  return "Analyzing your health data...";
}

/**
 * Shared SSE stream helper retained for Weekly Review live generation.
 * @param {string} url
 * @param {RequestInit} [opts]
 * @param {(ev: Record<string, any>) => void} [onEvent]
 */
export async function streamSse(url, opts, onEvent) {
  const resp = await fetch(url, {
    credentials: "same-origin",
    ...opts,
    headers: tzHeaders(/** @type {Record<string, string>} */ (opts?.headers || {})),
  });
  if (!resp.ok || !resp.body) {
    const errBody = await resp.json().catch(() => ({}));
    throw new Error(errBody.detail || `Stream failed (${resp.status})`);
  }
  await readSSEStream(
    resp,
    (evType, payload) => {
      if (!payload || typeof payload !== "object") return;
      onEvent?.(payload.type ? payload : { type: evType, ...payload });
    },
    { signal: opts?.signal || null },
  );
}

/** @param {import("toolbox-ui").ProposalEnvelope} pr */
export function buildProposalPreview(pr) {
  const p = pr.payload || {};
  /** @type {Array<[string, string]>} */
  const rows = [];
  if (pr.action === "start_experiment" || pr.action === "save_experiment_idea") {
    if (pr.action === "save_experiment_idea") rows.push(["Destination", "Ideas / Up Next backlog"]);
    if (p.rule_text) rows.push(["Rule", p.rule_text]);
    if (p.target_metric) {
      const metricName = METRIC_LABELS[p.target_metric] || p.target_metric.replaceAll("_", " ");
      rows.push(["Target", `${metricName} (${p.target_direction || "higher"} is better)`]);
    }
    if (p.duration_days) rows.push(["Trial", `${p.duration_days} days`]);
    if (p.auto_detect_rule) {
      rows.push(["Auto-detect", AUTO_RULE_LABELS[p.auto_detect_rule] || p.auto_detect_rule.replaceAll("_", " ")]);
    }
    if (Number(p.outcome_lag_days || 0) >= 1) {
      rows.push(["Timing", `Next-morning / overnight (+${p.outcome_lag_days}d lag)`]);
    }
    if (p.hypothesis) rows.push(["Hypothesis", p.hypothesis]);
  } else if (pr.action === "save_protocol") {
    rows.push(["Destination", "Protocols & Guides"]);
    if (p.when_to_use) rows.push(["When to use", p.when_to_use]);
    if (Array.isArray(p.tags) && p.tags.length) rows.push(["Tags", p.tags.join(", ")]);
    const bodyTxt = String(p.body_md || p.body || "").trim();
    if (bodyTxt) rows.push(["Guide", bodyTxt.length > 180 ? `${bodyTxt.slice(0, 177).trimEnd()}…` : bodyTxt]);
  } else if (pr.action === "graduate_intervention" || pr.action === "update_intervention") {
    const targetIv = (state.dashboard?.interventions || []).find((i) => i.id === p.intervention_id);
    if (targetIv) rows.push(["Habit", targetIv.title]);
    if (p.status) rows.push(["New stage", p.status]);
    if (p.proven_effect_summary) rows.push(["Effect", p.proven_effect_summary]);
    if (p.rule_text) rows.push(["Rule", p.rule_text]);
    if (p.outcome_notes) rows.push(["Notes", p.outcome_notes]);
  } else if (pr.action === "add_doctor_question") {
    rows.push(["Question", p.question || pr.summary || pr.title]);
  } else if (pr.action === "update_health_notes") {
    if (p.health_notes !== undefined && p.health_notes !== null) {
      rows.push(["Mode", "Replace Health Notes"]);
      rows.push(["New text", String(p.health_notes).slice(0, 220)]);
    } else {
      rows.push(["Mode", "Append to Health Notes"]);
      rows.push(["Note", String(p.append_note || pr.summary).slice(0, 220)]);
    }
  } else if (pr.action === "add_med_regimen") {
    if (p.name) rows.push(["Name", `${p.name}${p.dose ? ` (${p.dose})` : ""}`]);
    if (p.kind) rows.push(["Type", p.kind]);
    if (p.schedule_slot) {
      rows.push(["Schedule", p.schedule_slot === "weekly" && p.schedule_day ? `weekly (${p.schedule_day})` : p.schedule_slot]);
    }
    if (p.notes) rows.push(["Notes", p.notes]);
  } else if (pr.action === "log_checkin_items") {
    if (p.local_date) rows.push(["Date", p.local_date]);
    if (Array.isArray(p.entries) && p.entries.length) {
      const titles = p.entries.map((e) => e?.title || e?.entry_type || "Entry").filter(Boolean);
      rows.push(["Entries", titles.join(", ")]);
    }
    if (Array.isArray(p.vitals) && p.vitals.length) {
      const vDesc = p.vitals
        .map((v) => {
          if (!v || typeof v !== "object") return "";
          if (v.vital_type === "bp" && v.systolic != null && v.diastolic != null) {
            return `BP ${v.systolic}/${v.diastolic}${v.pulse ? ` (P ${v.pulse})` : ""}`;
          }
          if (v.vital_type === "weight" && v.weight_lb != null) return formatWeight(v.weight_lb);
          if (v.vital_type === "sleep" && v.sleep_hours != null) return `Sleep ${v.sleep_hours}h`;
          if (v.vital_type === "checkin") {
            return [
              v.energy != null ? `Energy ${v.energy}/5` : "",
              v.mood != null ? `Mood ${v.mood}/5` : "",
              v.stress != null ? `Stress ${v.stress}/5` : "",
            ]
              .filter(Boolean)
              .join(" · ");
          }
          return v.vital_type || "";
        })
        .filter(Boolean);
      if (vDesc.length) rows.push(["Vitals", vDesc.join(" · ")]);
    }
    if (p.checkin && typeof p.checkin === "object") {
      const bits = [
        p.checkin.energy != null ? `Energy ${p.checkin.energy}/5` : "",
        p.checkin.mood != null ? `Mood ${p.checkin.mood}/5` : "",
        p.checkin.stress != null ? `Stress ${p.checkin.stress}/5` : "",
      ].filter(Boolean);
      if (bits.length) rows.push(["Check-in", bits.join(" · ")]);
    }
    if (Array.isArray(p.med_stacks) && p.med_stacks.length) {
      rows.push([
        "Med stacks",
        p.med_stacks.map((s) => (typeof s === "string" ? s : s?.schedule_slot || "")).filter(Boolean).join(", "),
      ]);
    }
    if (Array.isArray(p.med_events) && p.med_events.length) {
      rows.push(["Medications", p.med_events.map((m) => m?.med_name || m?.name).filter(Boolean).join(", ")]);
    }
    if (Array.isArray(p.intervention_checkins) && p.intervention_checkins.length) {
      rows.push([
        "Habits",
        p.intervention_checkins
          .map((ic) => {
            const iv = (state.dashboard?.interventions || []).find((i) => i.id === ic?.intervention_id);
            const label = iv?.title || ic?.title || ic?.intervention_id || "Habit";
            return `${label} (${ic?.status || "done"})`;
          })
          .join(", "),
      ]);
    }
  } else if (pr.action === "set_nudge") {
    if (p.text) rows.push(["Reminder", p.text]);
    if (p.prefill) rows.push(["Quick prefill", p.prefill]);
    if (p.expires_on) rows.push(["Until", p.expires_on]);
    else if (p.days) rows.push(["Duration", `${p.days} days`]);
  }
  if (!rows.length) return null;
  const dl = document.createElement("dl");
  dl.className = "proposal-payload-preview";
  for (const [k, v] of rows) {
    const item = document.createElement("div");
    const dt = document.createElement("dt");
    dt.textContent = k;
    const dd = document.createElement("dd");
    dd.textContent = String(v);
    item.append(dt, dd);
    dl.append(item);
  }
  return dl;
}

/**
 * Filter pending undo-deleted threads from GET /api/advisor/threads responses so
 * Health Tracker's undoable soft-delete stays visually consistent inside the controller.
 * @param {string} url
 * @param {RequestInit} [opts]
 * @returns {Promise<Response>}
 */
async function healthAdvisorFetch(url, opts) {
  const resp = await fetch(url, opts);
  const method = String(opts?.method || "GET").toUpperCase();
  if (method === "GET" && url === "/api/advisor/threads" && resp.ok && pendingDeletes.size > 0) {
    const data = await resp.json().catch(() => null);
    if (data && Array.isArray(data.threads)) {
      const filtered = data.threads.filter((t) => !pendingDeletes.has(`thread:${t.id}`));
      return new Response(JSON.stringify({ ...data, threads: filtered }), {
        status: resp.status,
        headers: { "Content-Type": "application/json" },
      });
    }
  }
  return resp;
}

/**
 * Append Health Tracker's "Protocol" & "Idea" action buttons with selection capture to assistant turn footers.
 * @param {HTMLElement} footerEl
 * @param {import("toolbox-ui").AdvisorMessage} msg
 * @param {HTMLElement} bodyEl
 */
function decorateHealthTurnFooter(footerEl, msg, bodyEl) {
  const cleanCopyText = String(msg.content || "");
  if (!cleanCopyText) return;

  let capturedBubbleSelection = "";
  const captureSelection = () => {
    capturedBubbleSelection = getBubbleSelectedText(bodyEl);
  };

  const saveProtoBtn = document.createElement("button");
  saveProtoBtn.type = "button";
  saveProtoBtn.className = "btn btn-ghost btn-sm";
  const spLbl = document.createElement("span");
  spLbl.textContent = "Protocol";
  saveProtoBtn.append(tbIcon("plus", "sm"), spLbl);
  saveProtoBtn.title = "Save this reply (or highlighted text) to Protocols & Guides";
  saveProtoBtn.addEventListener("pointerdown", captureSelection);
  saveProtoBtn.addEventListener("click", () => {
    const chosen = capturedBubbleSelection || getBubbleSelectedText(bodyEl) || cleanCopyText;
    capturedBubbleSelection = "";
    openNewProtocolDialog({
      title: extractDefaultTitleFromMarkdown(chosen, "Saved Advisor Protocol"),
      body_md: chosen,
      source: "advisor_chat",
    });
  });

  const saveIdeaBtn = document.createElement("button");
  saveIdeaBtn.type = "button";
  saveIdeaBtn.className = "btn btn-ghost btn-sm";
  const siLbl = document.createElement("span");
  siLbl.textContent = "Idea";
  saveIdeaBtn.append(tbIcon("plus", "sm"), siLbl);
  saveIdeaBtn.title = "Save this reply (or highlighted text) to Ideas / Up Next";
  saveIdeaBtn.addEventListener("pointerdown", captureSelection);
  saveIdeaBtn.addEventListener("click", () => {
    const chosen = capturedBubbleSelection || getBubbleSelectedText(bodyEl) || cleanCopyText;
    capturedBubbleSelection = "";
    const defaultTitle = extractDefaultTitleFromMarkdown(chosen, "New Experiment Idea");
    const cleanHyp = chosen.replace(/\s+/g, " ").trim().slice(0, 500);
    openNewIdeaDialog({
      title: defaultTitle,
      rule_text: defaultTitle,
      hypothesis: cleanHyp,
      rawText: chosen,
    });
  });

  const modelPill = footerEl.querySelector(".chat-model-pill");
  if (modelPill) {
    footerEl.insertBefore(saveProtoBtn, modelPill);
    footerEl.insertBefore(saveIdeaBtn, modelPill);
  } else {
    footerEl.append(saveProtoBtn, saveIdeaBtn);
  }
}

function ensureAdvisorCtrl() {
  if (advisorCtrl) return advisorCtrl;
  advisorCtrl = createAdvisorController({
    messagesEl: $("advisor-messages"),
    formEl: $("advisor-form"),
    inputEl: $("advisor-input"),
    sendBtn: $("chat-send-btn"),
    stopBtn: $("chat-cancel-btn"),
    statusEl: $("advisor-status"),
    threadSelectEl: $("chat-thread-select"),
    newThreadBtn: $("chat-reset-btn"),
    deleteThreadBtn: $("chat-delete-thread-btn"),
    drawerCtrl: state.advisorController,
    fenceTag: "health-proposal",
    useThreads: true,
    defaultThreadTitle: "Health Advisor",
    hideThreadBarWhenSingle: false,
    streamUrl: ({ threadId, extraCtx }) => {
      if (extraCtx?.dailyCheckin) return "/api/advisor/daily-checkin";
      return threadId
        ? `/api/advisor/threads/${encodeURIComponent(threadId)}/chat`
        : "/api/advisor/stream";
    },
    cancelUrl: "/api/advisor/cancel",
    threadsUrl: "/api/advisor/threads",
    getThreadMessagesUrl: (tid) => `/api/advisor/threads/${encodeURIComponent(tid)}`,
    applyProposalUrl: (p) =>
      p?.id ? `/api/advisor/proposals/${encodeURIComponent(p.id)}/apply` : "/api/advisor/proposals/apply",
    batchApplyUrl: "/api/advisor/proposals/batch-apply",
    dismissUrl: (p) =>
      p?.id ? `/api/advisor/proposals/${encodeURIComponent(p.id)}/dismiss` : "/api/advisor/proposals/dismiss",
    undoProposalUrl: (p) =>
      p?.id ? `/api/advisor/proposals/${encodeURIComponent(p.id)}/undo` : "/api/advisor/proposals/undo",
    getCreateThreadBody: () => ({ title: "New Health Thread" }),
    getHeaders: () => tzHeaders(),
    getRequestBody: ({ message, threadId, extraCtx }) => {
      if (extraCtx?.dailyCheckin) {
        return { force_new: Boolean(extraCtx.forceNew) };
      }
      return { message, thread_id: threadId, active_tab: state.activeTab };
    },
    confirmDeleteThread: (target) => {
      const tid = target?.id;
      if (!tid || (advisorCtrl?.getThreads().length || 0) <= 1) return false;
      scheduleUndoableDelete({
        key: `thread:${tid}`,
        label: `thread "${target?.title || "Health Advisor"}"`,
        deleteUrl: `/api/advisor/threads/${tid}`,
        removeLocal: () => {
          void advisorCtrl?.loadThreads();
        },
        restoreLocal: () => {
          void advisorCtrl?.loadThreads().then(() => advisorCtrl?.selectThread(tid));
        },
        onCommitted: () => advisorCtrl?.loadThreads(),
      });
      return false;
    },
    onThreadsChanged: (nextThreads, nextActiveId) => {
      state.threads = nextThreads;
      state.activeThreadId = nextActiveId;
    },
    renderEmptyState: () => {
      const p = document.createElement("p");
      p.className = "muted";
      p.style.fontSize = "0.86rem";
      p.textContent =
        "Ask about your sleep, weight, blood pressure, labs, or habits. The advisor runs Python over your exact logs and can propose 1-click experiments or habits.";
      return p;
    },
    quickPromptSelector: "[data-quick-prompt]",
    quickPromptRoot: $("advisor-pane"),
    renderMarkdownFn: (container, text) => {
      container.classList.add("chat-md", "md-body");
      renderMarkdown(container, text);
    },
    formatToolStep: formatToolStepLabel,
    renderProposalPreview: (prop) => buildProposalPreview(prop),
    decorateTurnFooter: decorateHealthTurnFooter,
    notify: (msg, opts) => showToast(msg, opts),
    onDataChanged: async () => {
      await loadAllData();
    },
    onEvent: (evType, ev) => {
      if (evType === "reused" && ev?.thread?.id) {
        reusedDailyCheckinThreadId = String(ev.thread.id);
      } else if (evType === "error") {
        lastStreamHadError = true;
      } else if (evType === "done") {
        state.activeMessages = advisorCtrl?.getMessages() || [];
        if (ev?.duration_seconds !== undefined) {
          setText("advisor-status", `Ready (${ev.duration_seconds || 0}s)`);
        }
      }
    },
    onTablePaste: (mdTable) => {
      const textarea = $("advisor-input");
      if (!textarea) return;
      const start = textarea.selectionStart ?? textarea.value.length;
      const end = textarea.selectionEnd ?? textarea.value.length;
      const prefix = start > 0 && !textarea.value.slice(0, start).endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${mdTable}\n`;
      textarea.value = textarea.value.slice(0, start) + insert + textarea.value.slice(end);
      const pos = start + insert.length;
      textarea.selectionStart = textarea.selectionEnd = pos;
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
      showToast("Formatted pasted table for AI Advisor", { tone: "accent" });
    },
    onUnauthorized: () => {
      appHooks.showAuthGate();
      $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
      appHooks.initGoogleSignIn();
    },
    fetchImpl: healthAdvisorFetch,
  });
  return advisorCtrl;
}

export async function openAdvisorWithPrompt(promptText) {
  setAdvisorOpen(true);
  await ensureAdvisorCtrl().openWithPrompt(promptText, { autoSend: true });
}

export async function loadThreads() {
  try {
    const ctrl = ensureAdvisorCtrl();
    await ctrl.loadThreads();
    state.threads = ctrl.getThreads();
    state.activeThreadId = ctrl.getThreadId();
    state.activeMessages = ctrl.getMessages();
  } catch {
    // Offline
  }
}

export async function createNewThread() {
  try {
    await ensureAdvisorCtrl().createThread();
  } catch (err) {
    showToast(`Could not create thread: ${err.message}`, { tone: "danger" });
  }
}

export async function loadThreadDetail(threadId) {
  const ctrl = ensureAdvisorCtrl();
  await ctrl.selectThread(threadId);
  state.activeThreadId = ctrl.getThreadId();
  state.activeMessages = ctrl.getMessages();
}

export async function startOrOpenDailyCheckin({ forceNew = false } = {}) {
  if (!state.user) {
    showToast(
      "Server is asleep or offline — log quick items in Omni-Log (queued locally) or tap Wake Server to start your AI Check-In.",
      { tone: "warm", durationMs: 6000 },
    );
    focusIfFinePointer($("omni-input"));
    return;
  }
  setAdvisorOpen(true);
  const ctrl = ensureAdvisorCtrl();
  if (ctrl.isStreaming()) return;

  const existing = state.dashboard?.evening_checkin;
  if (!forceNew && existing?.thread_id && existing?.has_messages) {
    const hasInList = ctrl.getThreads().some((t) => t.id === existing.thread_id);
    if (hasInList) {
      await ctrl.selectThread(existing.thread_id);
    } else {
      await ctrl.loadThreads();
      if (ctrl.getThreads().some((t) => t.id === existing.thread_id)) {
        await ctrl.selectThread(existing.thread_id);
      }
    }
    focusIfFinePointer($("advisor-input"));
    return;
  }

  reusedDailyCheckinThreadId = "";
  lastStreamHadError = false;
  ctrl.clear();
  setText("advisor-status", "Preparing your daily check-in...");
  await ctrl.send("Evening Check-In", { dailyCheckin: true, forceNew });

  if (reusedDailyCheckinThreadId) {
    const reusedTid = reusedDailyCheckinThreadId;
    reusedDailyCheckinThreadId = "";
    setText("advisor-status", "Ready");
    await ctrl.loadThreads();
    await ctrl.selectThread(reusedTid);
  } else if (!lastStreamHadError && $("advisor-status")?.textContent !== "Error") {
    const newTid = ctrl.getThreadId();
    await ctrl.loadThreads();
    if (newTid && ctrl.getThreadId() !== newTid) {
      await ctrl.selectThread(newTid);
    }
    await loadAllData();
  }
  focusIfFinePointer($("advisor-input"));
}

export function wireAdvisorSplitPane(appPrefix) {
  const layout = $("workspace-layout");
  const pane = $("advisor-pane");
  const resizer = $("advisor-resizer");
  const toggleBtn = $("toggle-advisor-btn");
  const closeBtn = $("chat-close-btn");
  const scrim = $("advisor-scrim");

  initPaneResizer({
    resizer,
    container: layout,
    cssVar: "--advisor-width",
    storageKey: `${appPrefix}.advisorWidthPx`,
    minPx: 340,
    maxRatio: 0.72,
    minMainPx: 360,
    defaultWidth: 520,
  });

  const drawerCtrl = initAdvisorDrawer({
    layout,
    pane,
    scrim,
    toggleBtn,
    closeBtn,
    appShell: $("app-shell"),
    storageKeyOpen: `${appPrefix}.advisorOpen`,
    breakpointPx: 960,
    onOpen: () => {
      state.advisorOpen = true;
      toggleBtn?.setAttribute("aria-label", "Close AI Health Advisor");
    },
    onClose: () => {
      state.advisorOpen = false;
      toggleBtn?.setAttribute("aria-label", "Open AI Health Advisor");
    },
  });
  state.advisorController = drawerCtrl;
  ensureAdvisorCtrl();
  return drawerCtrl;
}
