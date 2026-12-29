/* Health Tracker — AI Health Advisor Split-Pane, Threads & Zero-Leak Streaming (D9) */

import {
  ariaNotify,
  focusIfFinePointer,
  initAdvisorDrawer,
  initChatAutoScroll,
  initPaneResizer,
  readSSEStream,
  renderLiveActivity,
  renderMarkdown,
  renderProposalBatchBar,
  renderProposalCard,
  renderTurnFooter,
  sanitizeStreamingProposals,
  showToast,
  syncPendingProposalPlaceholder,
  tbIcon,
} from "toolbox-ui";
import { apiJson, loadAllData } from "./api.js";
import { $, copyTextSafe, setText, tzHeaders } from "./dom.js";
import { extractDefaultTitleFromMarkdown, formatWeight, getBubbleSelectedText } from "./format.js";
import { openNewIdeaDialog, openNewProtocolDialog } from "./modals/editors.js";
import { AUTO_RULE_LABELS, METRIC_LABELS, pendingDeletes, state } from "./state.js";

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

export function buildStepsDetails(steps, { open = false } = {}) {
  const det = document.createElement("details");
  det.className = "tb-tool-trace";
  det.open = Boolean(open);
  const sum = document.createElement("summary");
  sum.textContent = `Analysis steps (${steps.length})`;
  const body = document.createElement("div");
  body.className = "tb-tool-body";
  const chips = document.createElement("div");
  chips.className = "step-chips";
  for (const s of steps) {
    const chip = document.createElement("span");
    chip.className = "step-chip";
    chip.textContent = `${s.tool}${s.duration ? ` (${s.duration}s)` : ""}`;
    if (s.detail) chip.title = s.detail;
    chips.append(chip);
  }
  body.append(chips);
  det.append(sum, body);
  return det;
}

export async function openAdvisorWithPrompt(promptText) {
  setAdvisorOpen(true);
  if (!state.activeThreadId) {
    await createNewThread();
  }
  $("advisor-input").value = promptText;
  $("advisor-form").requestSubmit();
}

export async function loadThreads() {
  try {
    const res = await apiJson("/api/advisor/threads");
    state.threads = (res.threads || []).filter((t) => !pendingDeletes.has(`thread:${t.id}`));
    const sel = $("chat-thread-select");
    sel.replaceChildren();
    if (!state.threads.length) {
      const th = await apiJson("/api/advisor/threads", {
        method: "POST",
        body: JSON.stringify({ title: "Health Advisor" }),
      });
      state.threads = [th];
    }
    for (const th of state.threads) {
      const opt = document.createElement("option");
      opt.value = th.id;
      opt.textContent = th.title || "Health Advisor";
      sel.append(opt);
    }
    if (!state.activeThreadId || !state.threads.some((t) => t.id === state.activeThreadId)) {
      state.activeThreadId = state.threads[0].id;
    }
    sel.value = state.activeThreadId;
    $("chat-delete-thread-btn").hidden = state.threads.length <= 1;
    await loadThreadDetail(state.activeThreadId);
  } catch {
    // Offline
  }
}

export async function createNewThread() {
  try {
    const th = await apiJson("/api/advisor/threads", {
      method: "POST",
      body: JSON.stringify({ title: "New Health Thread" }),
    });
    state.activeThreadId = th.id;
    await loadThreads();
  } catch (err) {
    showToast(`Could not create thread: ${err.message}`, { tone: "danger" });
  }
}

export async function loadThreadDetail(threadId) {
  const res = await apiJson(`/api/advisor/threads/${threadId}`);
  state.activeMessages = res.messages || [];
  state.activeProposals = res.proposals || [];
  renderAdvisorMessages();
}

export function buildProposalPreview(pr) {
  const p = pr.payload || {};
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

export function renderAdvisorMessages() {
  const box = $("advisor-messages");
  box.replaceChildren();
  if (!state.activeMessages.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.style.fontSize = "0.86rem";
    p.textContent =
      "Ask about your sleep, weight, blood pressure, labs, or habits. The advisor runs Python over your exact logs and can propose 1-click experiments or habits.";
    box.append(p);
    return;
  }

  const propsByMsg = new Map();
  for (const p of state.activeProposals) {
    const arr = propsByMsg.get(p.message_id) || [];
    arr.push(p);
    propsByMsg.set(p.message_id, arr);
  }

  let lastAssistantIdx = -1;
  for (let i = state.activeMessages.length - 1; i >= 0; i -= 1) {
    if (state.activeMessages[i].role === "assistant") {
      lastAssistantIdx = i;
      break;
    }
  }

  for (let idx = 0; idx < state.activeMessages.length; idx += 1) {
    const m = state.activeMessages[idx];
    const bubble = document.createElement("div");
    bubble.className = `chat-msg ${m.role === "user" ? "chat-msg-user" : "chat-msg-assistant"}`;

    if (m.steps && m.steps.length) {
      bubble.append(buildStepsDetails(m.steps, { open: false }));
    }

    const body = document.createElement("div");
    body.className = "chat-md md-body";
    let cleanCopyText = m.content || "";
    if (m.role === "user") {
      body.textContent = m.content;
      bubble.append(body);
    } else {
      const sanitized = sanitizeStreamingProposals(m.content, "health-proposal", { isFinal: true });
      cleanCopyText = sanitized.text;
      renderMarkdown(body, sanitized.text);
      bubble.append(body);
      for (const rawBlock of sanitized.malformedBlocks || []) {
        bubble.append(renderProposalCard({ state: "malformed", malformedRaw: rawBlock }));
      }
    }

    const props = propsByMsg.get(m.id) || [];
    const pendingProps = props.filter((pr) => pr.status === "pending" || pr.status === "ready");
    if (pendingProps.length >= 2) {
      const batchBar = renderProposalBatchBar(pendingProps.length, {
        onApplyAll: async () => {
          try {
            const res = await apiJson("/api/advisor/proposals/batch-apply", {
              method: "POST",
              body: JSON.stringify({ proposal_ids: pendingProps.map((p) => p.id) }),
            });
            const applied = Number(res.applied || 0);
            const failed = Number(res.failed || 0);
            await loadThreadDetail(state.activeThreadId);
            await loadAllData();
            showToast(
              failed ? `Applied ${applied} proposal(s); ${failed} failed` : `Applied all ${applied} proposals`,
              { tone: failed ? "warm" : "ok" },
            );
          } catch (err) {
            showToast(`Apply all failed: ${err.message}`, { tone: "danger" });
          }
        },
        onDismissAll: async () => {
          try {
            await apiJson("/api/advisor/proposals/dismiss", {
              method: "POST",
              body: JSON.stringify({ proposal_ids: pendingProps.map((p) => p.id) }),
            });
            await loadThreadDetail(state.activeThreadId);
            showToast(`Dismissed ${pendingProps.length} proposals`, { tone: "accent" });
          } catch (err) {
            showToast(`Dismiss failed: ${err.message}`, { tone: "danger" });
            await loadThreadDetail(state.activeThreadId);
          }
        },
      });
      bubble.append(batchBar);
    }

    for (const pr of props) {
      const card = renderProposalCard(pr, {
        undoWindowMs: 10000,
        onApply: async (proposal) => {
          try {
            const res = await apiJson(`/api/advisor/proposals/${proposal.id}/apply`, { method: "POST" });
            proposal.status = "applied";
            proposal.meta = res.proposal?.meta || res.meta || proposal.meta || {};
            showToast(`Applied "${proposal.title}"`, { tone: "ok" });
            await loadAllData();
          } catch (err) {
            setText("advisor-status", `Apply failed: ${err.message}`);
            showToast(`Apply failed: ${err.message}`, { tone: "danger" });
            throw err;
          }
        },
        onDismiss: async (proposal) => {
          try {
            await apiJson(`/api/advisor/proposals/${proposal.id}/dismiss`, { method: "POST" });
            proposal.status = "dismissed";
            showToast(`Dismissed "${proposal.title}"`, { tone: "accent" });
          } catch (err) {
            setText("advisor-status", `Dismiss failed: ${err.message}`);
            showToast(`Dismiss failed: ${err.message}`, { tone: "danger" });
            throw err;
          }
        },
        onUndo: async (proposal) => {
          try {
            await apiJson(`/api/advisor/proposals/${proposal.id}/undo`, { method: "POST" });
            proposal.status = "undone";
            showToast(`Undid "${proposal.title}"`, { tone: "warm" });
            await loadAllData();
          } catch (err) {
            showToast(`Undo failed: ${err.message}`, { tone: "danger" });
            throw err;
          }
        },
      });
      const preview = buildProposalPreview(pr);
      if (preview) {
        const actionsEl = card.querySelector(".tb-proposal-actions, .tb-proposal-undo-bar");
        if (actionsEl) card.insertBefore(preview, actionsEl);
        else card.append(preview);
      }
      bubble.append(card);
    }

    if (m.role === "assistant") {
      let prevUserText = "";
      if (idx === lastAssistantIdx) {
        for (let j = idx - 1; j >= 0; j -= 1) {
          if (state.activeMessages[j].role === "user") {
            prevUserText = state.activeMessages[j].content || "";
            break;
          }
        }
      }

      const actBar = renderTurnFooter({
        text: cleanCopyText,
        model: m.model || "",
        onCopy: async (txt) => {
          const ok = await copyTextSafe(txt);
          if (ok) ariaNotify("Copied response to clipboard");
        },
        onRetry: prevUserText
          ? () => {
              if (state.advisorStreaming) return;
              $("advisor-input").value = prevUserText;
              $("advisor-form").requestSubmit();
            }
          : null,
      });

      let capturedBubbleSelection = "";
      const captureSelection = () => {
        capturedBubbleSelection = getBubbleSelectedText(body);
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
        const chosen = capturedBubbleSelection || getBubbleSelectedText(body) || cleanCopyText;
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
        const chosen = capturedBubbleSelection || getBubbleSelectedText(body) || cleanCopyText;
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

      const modelPill = actBar.querySelector(".chat-model-pill");
      if (modelPill) {
        actBar.insertBefore(saveProtoBtn, modelPill);
        actBar.insertBefore(saveIdeaBtn, modelPill);
      } else {
        actBar.append(saveProtoBtn, saveIdeaBtn);
      }

      bubble.append(actBar);
    }

    box.append(bubble);
  }
  box.scrollTop = box.scrollHeight;
}

export async function streamSse(url, opts, onEvent) {
  const resp = await fetch(url, {
    credentials: "same-origin",
    ...opts,
    headers: tzHeaders(opts?.headers || {}),
  });
  if (!resp.ok || !resp.body) {
    const errBody = await resp.json().catch(() => ({}));
    throw new Error(errBody.detail || `Stream failed (${resp.status})`);
  }
  await readSSEStream(
    resp,
    (evType, payload) => {
      if (!payload || typeof payload !== "object") return;
      onEvent(payload.type ? payload : { type: evType, ...payload });
    },
    { signal: opts?.signal || null },
  );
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
  if (state.advisorStreaming) return;

  const existing = state.dashboard?.evening_checkin;
  if (!forceNew && existing?.thread_id && existing?.has_messages) {
    state.activeThreadId = existing.thread_id;
    const sel = $("chat-thread-select");
    if (sel && [...sel.options].some((o) => o.value === existing.thread_id)) {
      sel.value = existing.thread_id;
      await loadThreadDetail(existing.thread_id);
    } else {
      await loadThreads();
    }
    focusIfFinePointer($("advisor-input"));
    return;
  }

  state.advisorStreaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  setText("advisor-status", "Preparing your daily check-in...");

  const box = $("advisor-messages");
  box.replaceChildren();

  const userBubble = document.createElement("div");
  userBubble.className = "chat-msg chat-msg-user";
  const userBody = document.createElement("div");
  userBody.className = "chat-md md-body";
  userBody.textContent = "Evening Check-In";
  userBubble.append(userBody);

  const liveBubble = document.createElement("div");
  liveBubble.className = "chat-msg chat-msg-assistant";
  const activityEl = document.createElement("div");
  const stepsSlot = document.createElement("div");
  const liveBody = document.createElement("div");
  liveBody.className = "chat-md md-body";
  const pendingWrap = document.createElement("div");
  liveBubble.append(activityEl, stepsSlot, liveBody, pendingWrap);
  box.append(userBubble, liveBubble);

  const startedAt = performance.now();
  let lastActivityText = "Reviewing today's logs...";
  let activityCtrl = renderLiveActivity(activityEl, { text: lastActivityText, startedAt, active: true });
  const scrollCtrl = initChatAutoScroll(box);
  scrollCtrl.scrollToBottom(true);

  let rawContent = "";
  let liveSteps = [];
  let serverProposalState = { count: 0, titles: [] };
  let activityText = "Reviewing today's logs...";
  let proseStarted = false;
  let streamError = "";
  let reusedThread = null;

  const renderLive = () => {
    const sanitized = sanitizeStreamingProposals(rawContent, "health-proposal", { isFinal: false });
    if (sanitized.text) proseStarted = true;
    if (liveSteps.length) {
      stepsSlot.replaceChildren(buildStepsDetails(liveSteps, { open: !proseStarted }));
    }
    const totalPending = Math.max(sanitized.pendingCount, serverProposalState.count);
    const mergedTitles = sanitized.titles.length ? sanitized.titles : serverProposalState.titles;
    const isBuildingProposal = sanitized.buildingProposal || totalPending > 0;

    if (streamError) {
      activityCtrl.stop();
      renderLiveActivity(activityEl, { active: false });
      renderMarkdown(liveBody, `**Error:** ${streamError}`);
      syncPendingProposalPlaceholder(pendingWrap, { buildingProposal: false });
    } else {
      if (isBuildingProposal) activityText = "Preparing 1-click proposal...";
      else if (proseStarted) activityText = "Writing check-in...";
      if (activityText !== lastActivityText) {
        lastActivityText = activityText;
        activityCtrl = renderLiveActivity(activityEl, { text: activityText, startedAt, active: true });
      }
      if (sanitized.text) renderMarkdown(liveBody, sanitized.text);
      else liveBody.replaceChildren();
      syncPendingProposalPlaceholder(pendingWrap, {
        buildingProposal: isBuildingProposal,
        pendingCount: isBuildingProposal ? Math.max(1, totalPending) : 0,
        titles: mergedTitles,
      });
    }
    scrollCtrl.scrollToBottom();
  };

  const liveCtrl = createLiveTurnController(renderLive);

  try {
    await streamSse(
      "/api/advisor/daily-checkin",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ force_new: forceNew }),
      },
      (ev) => {
        if (ev.type === "thread" && ev.thread?.id) {
          state.activeThreadId = ev.thread.id;
        } else if (ev.type === "reused" && ev.thread?.id) {
          reusedThread = ev.thread;
          state.activeThreadId = ev.thread.id;
          state.activeMessages = ev.messages || [];
          state.activeProposals = ev.proposals || [];
        } else if (ev.type === "delta") {
          rawContent = ev.content || "";
          liveCtrl.scheduleRender();
        } else if (ev.type === "proposal_building") {
          if (ev.building === false || Number(ev.count || 0) <= 0) {
            serverProposalState = { count: 0, titles: [] };
          } else {
            serverProposalState = {
              count: Number(ev.count || 1),
              titles: Array.isArray(ev.titles) ? ev.titles : [],
            };
          }
          liveCtrl.scheduleRender();
        } else if (ev.type === "step") {
          liveSteps = [...liveSteps.filter((s) => s.index !== ev.step.index), ev.step];
          activityText = formatToolStepLabel(ev.step);
          setText("advisor-status", activityText);
          liveCtrl.scheduleRender();
        } else if (ev.type === "error") {
          streamError = ev.error || "Check-in error";
          setText("advisor-status", "Error");
          renderLive();
        } else if (ev.type === "done") {
          if (ev.thread?.id) state.activeThreadId = ev.thread.id;
          setText("advisor-status", `Ready (${ev.duration_seconds || 0}s)`);
        }
      },
    );
    liveCtrl.finish();
    activityCtrl.stop();
    scrollCtrl.destroy();
    if (reusedThread) {
      setText("advisor-status", "Ready");
      await loadThreads();
    } else if (!streamError) {
      await loadThreads();
      await loadAllData();
    }
    focusIfFinePointer($("advisor-input"));
  } catch (err) {
    liveCtrl.finish();
    activityCtrl.stop();
    scrollCtrl.destroy();
    streamError = err.message;
    setText("advisor-status", err.message);
    renderLive();
  } finally {
    liveCtrl.finish();
    activityCtrl.stop();
    scrollCtrl.destroy();
    state.advisorStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
  }
}

export async function handleAdvisorSubmit(e) {
  e.preventDefault();
  if (state.advisorStreaming) return;
  const input = $("advisor-input");
  const text = input.value.trim();
  if (!text) return;
  if (!state.activeThreadId) await createNewThread();

  input.value = "";
  if (!CSS.supports("field-sizing", "content")) {
    input.style.height = "";
  }
  state.advisorStreaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  setText("advisor-status", "Thinking...");

  const box = $("advisor-messages");
  if (!state.activeMessages.length) {
    box.replaceChildren();
  }
  state.activeMessages.push({ id: "tmp_u", role: "user", content: text, steps: [] });

  // Append ONE user bubble + ONE live assistant bubble (no full-thread replaceChildren on deltas!)
  const userBubble = document.createElement("div");
  userBubble.className = "chat-msg chat-msg-user";
  const userBody = document.createElement("div");
  userBody.className = "chat-md md-body";
  userBody.textContent = text;
  userBubble.append(userBody);

  const liveBubble = document.createElement("div");
  liveBubble.className = "chat-msg chat-msg-assistant";
  const activityEl = document.createElement("div");
  const stepsSlot = document.createElement("div");
  const liveBody = document.createElement("div");
  liveBody.className = "chat-md md-body";
  const pendingWrap = document.createElement("div");
  liveBubble.append(activityEl, stepsSlot, liveBody, pendingWrap);

  box.append(userBubble, liveBubble);

  const startedAt = performance.now();
  let lastActivityText = "Thinking...";
  let activityCtrl = renderLiveActivity(activityEl, { text: lastActivityText, startedAt, active: true });
  const scrollCtrl = initChatAutoScroll(box);
  scrollCtrl.scrollToBottom(true);

  let rawContent = "";
  let liveSteps = [];
  let serverProposalState = { count: 0, titles: [] };
  let activityText = "Thinking...";
  let proseStarted = false;
  let streamError = "";

  const renderLiveBubble = () => {
    const sanitized = sanitizeStreamingProposals(rawContent, "health-proposal", { isFinal: false });
    if (sanitized.text) {
      proseStarted = true;
    }

    if (liveSteps.length) {
      stepsSlot.replaceChildren(buildStepsDetails(liveSteps, { open: !proseStarted }));
    }

    const totalPending = Math.max(sanitized.pendingCount, serverProposalState.count);
    const mergedTitles = sanitized.titles.length ? sanitized.titles : serverProposalState.titles;
    const isBuildingProposal = sanitized.buildingProposal || totalPending > 0;

    if (streamError) {
      activityCtrl.stop();
      renderLiveActivity(activityEl, { active: false });
      renderMarkdown(liveBody, `**Error:** ${streamError}`);
      syncPendingProposalPlaceholder(pendingWrap, { buildingProposal: false });
      if (!liveBubble.querySelector(".chat-msg-actions")) {
        liveBubble.append(
          renderTurnFooter({
            text: streamError,
            onRetry: () => {
              if (state.advisorStreaming) return;
              $("advisor-input").value = text;
              $("advisor-form").requestSubmit();
            },
          }),
        );
      }
    } else {
      if (isBuildingProposal) {
        activityText = "Preparing 1-click proposal...";
      } else if (proseStarted) {
        activityText = "Writing response...";
      } else if (activityText === "Preparing 1-click proposal...") {
        activityText = "Thinking...";
      }
      if (activityText !== lastActivityText) {
        lastActivityText = activityText;
        activityCtrl = renderLiveActivity(activityEl, { text: activityText, startedAt, active: true });
      }
      if (sanitized.text) {
        renderMarkdown(liveBody, sanitized.text);
      } else {
        liveBody.replaceChildren();
      }
      syncPendingProposalPlaceholder(pendingWrap, {
        buildingProposal: isBuildingProposal,
        pendingCount: isBuildingProposal ? Math.max(1, totalPending) : 0,
        titles: mergedTitles,
      });
    }
    scrollCtrl.scrollToBottom();
  };

  const liveCtrl = createLiveTurnController(renderLiveBubble);

  try {
    await streamSse(
      `/api/advisor/threads/${state.activeThreadId}/chat`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text, active_tab: state.activeTab }),
      },
      (ev) => {
        if (ev.type === "delta") {
          rawContent = ev.content || "";
          liveCtrl.scheduleRender();
        } else if (ev.type === "proposal_building") {
          if (ev.building === false || Number(ev.count || 0) <= 0) {
            serverProposalState = { count: 0, titles: [] };
            if (activityText === "Preparing 1-click proposal...") {
              activityText = proseStarted ? "Writing response..." : "Thinking...";
              setText("advisor-status", activityText);
            }
          } else {
            serverProposalState = {
              count: Number(ev.count || 1),
              titles: Array.isArray(ev.titles) ? ev.titles : [],
            };
            activityText = "Preparing 1-click proposal...";
            setText("advisor-status", activityText);
          }
          liveCtrl.scheduleRender();
        } else if (ev.type === "step") {
          liveSteps = [...liveSteps.filter((s) => s.index !== ev.step.index), ev.step];
          activityText = formatToolStepLabel(ev.step);
          setText("advisor-status", activityText);
          liveCtrl.scheduleRender();
        } else if (ev.type === "error") {
          streamError = ev.error || "Unknown advisor error";
          setText("advisor-status", "Error");
          renderLiveBubble();
        } else if (ev.type === "done") {
          setText("advisor-status", `Done (${ev.duration_seconds || 0}s)`);
        }
      },
    );
    liveCtrl.finish();
    activityCtrl.stop();
    scrollCtrl.destroy();
    if (!streamError) {
      await loadThreads();
    }
  } catch (err) {
    liveCtrl.finish();
    activityCtrl.stop();
    scrollCtrl.destroy();
    streamError = err.message;
    setText("advisor-status", err.message);
    renderLiveBubble();
  } finally {
    liveCtrl.finish();
    activityCtrl.stop();
    scrollCtrl.destroy();
    state.advisorStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
  }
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

  return initAdvisorDrawer({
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
}
