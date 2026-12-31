/* Health Tracker — AI Health Advisor Split-Pane Adapter (D9 createAdvisorController) */

import {
  createAdvisorController,
  initAdvisorDrawer,
  initPaneResizer,
  readSSEStream,
  renderMarkdown,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { apiJson, loadAllData, scheduleUndoableDelete } from "./api.js";
import { $, activeTodayIso, localIsoDate, localIsoDatetime, setText, tzHeaders } from "./dom.js";
import {
  extractDefaultTitleFromMarkdown,
  formatMedScheduleLabel,
  formatWeight,
  getBubbleSelectedText,
} from "./format.js";
import { openNewIdeaDialog, openNewProtocolDialog } from "./modals/editors.js";
import { AUTO_RULE_LABELS, METRIC_LABELS, appHooks, pendingDeletes, state } from "./state.js";

/** @type {import("toolbox-ui").AdvisorController | null} */
let advisorCtrl = null;
let checkinComposerOpen = false;
let lastRenderedThreadId = "";
let energySaving = false;

const REVIEW_DAY_PROMPT =
  "Review my day against my 14-day rhythm, goals, and active habits. Keep it brief and practical, and only include an Apply card if something should be logged, updated, or tried.";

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

/** @param {Array<{ label: string, oldVal: string, newVal: string }>} diffRows */
function renderProposalDiffTable(diffRows) {
  if (!diffRows.length) return null;
  const dl = document.createElement("dl");
  dl.className = "proposal-payload-preview proposal-diff-table";
  for (const row of diffRows) {
    const item = document.createElement("div");
    const dt = document.createElement("dt");
    dt.textContent = row.label;
    const dd = document.createElement("dd");
    if (row.oldVal) {
      const oldSpan = document.createElement("span");
      oldSpan.className = "proposal-diff-old";
      oldSpan.textContent = row.oldVal;
      const newSpan = document.createElement("span");
      newSpan.className = "proposal-diff-new";
      newSpan.textContent = row.newVal;
      dd.append(oldSpan, document.createTextNode(" → "), newSpan);
    } else {
      const newSpan = document.createElement("span");
      newSpan.className = "proposal-diff-new";
      newSpan.textContent = row.newVal;
      dd.append(newSpan);
    }
    item.append(dt, dd);
    dl.append(item);
  }
  return dl;
}

/** @param {import("toolbox-ui").ProposalEnvelope} pr */
export function buildProposalPreview(pr) {
  if (pr?.meta?.confirm_style === "yes_no") return null;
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
  } else if (pr.action === "graduate_intervention") {
    const targetIv = (state.dashboard?.interventions || []).find((i) => i.id === p.intervention_id);
    if (targetIv) rows.push(["Habit", targetIv.title]);
    if (p.proven_effect_summary) rows.push(["Effect", p.proven_effect_summary]);
    if (p.outcome_notes) rows.push(["Notes", p.outcome_notes]);
  } else if (pr.action === "update_intervention") {
    const targetIv = (state.dashboard?.interventions || []).find((i) => i.id === p.intervention_id);
    /** @type {Array<{ label: string, oldVal: string, newVal: string }>} */
    const diffRows = [];
    const fmtAuto = (r) => (r ? AUTO_RULE_LABELS[r] || String(r).replaceAll("_", " ") : "Manual");
    const fmtMetric = (m) => (m ? METRIC_LABELS[m] || String(m).replaceAll("_", " ") : "");
    const fmtLag = (v) => (Number(v || 0) >= 1 ? `Next-day (+${Number(v)}d lag)` : "Same-day (0d)");
    const addDiff = (label, oldRaw, newRaw) => {
      const nextStr = String(newRaw ?? "").trim();
      const prevStr = String(oldRaw ?? "").trim();
      diffRows.push({ label, oldVal: prevStr && prevStr !== nextStr ? prevStr : "", newVal: nextStr || "—" });
    };

    if (targetIv && p.title === undefined) {
      diffRows.push({ label: "Experiment", oldVal: "", newVal: targetIv.title });
    }
    if (p.title !== undefined && p.title !== null) addDiff("Title", targetIv?.title, p.title);
    if (p.rule_text !== undefined && p.rule_text !== null) addDiff("Rule", targetIv?.rule_text, p.rule_text);
    if (p.hypothesis !== undefined && p.hypothesis !== null) addDiff("Hypothesis", targetIv?.hypothesis, p.hypothesis);
    if (p.status !== undefined && p.status !== null) addDiff("Stage", targetIv?.status, p.status);
    if (p.target_metric !== undefined && p.target_metric !== null) {
      addDiff("Target", fmtMetric(targetIv?.target_metric), fmtMetric(p.target_metric));
    }
    if (p.target_direction !== undefined && p.target_direction !== null) {
      addDiff("Direction", targetIv?.target_direction, `${p.target_direction} is better`);
    }
    if (p.target_biomarker !== undefined && p.target_biomarker !== null) {
      addDiff("Biomarker", targetIv?.target_biomarker, p.target_biomarker || "None");
    }
    if (p.auto_detect_rule !== undefined && p.auto_detect_rule !== null) {
      addDiff("Auto-detect", targetIv ? fmtAuto(targetIv.auto_detect_rule) : "", fmtAuto(p.auto_detect_rule));
    }
    if (p.outcome_lag_days !== undefined && p.outcome_lag_days !== null) {
      addDiff("Timing", targetIv ? fmtLag(targetIv.outcome_lag_days) : "", fmtLag(p.outcome_lag_days));
    }
    if (p.start_date !== undefined && p.start_date !== null) addDiff("Start date", targetIv?.start_date, p.start_date);
    if (p.duration_days !== undefined && p.duration_days !== null) {
      const oldDur = targetIv?.planned_days ? `${targetIv.planned_days} days` : "";
      addDiff("Duration", oldDur, `${p.duration_days} days`);
    }
    if (p.planned_end_date !== undefined && p.planned_end_date !== null) {
      addDiff("Planned end", targetIv?.planned_end_date, p.planned_end_date);
    }
    if (p.baseline_days !== undefined && p.baseline_days !== null) {
      const oldBase = targetIv?.baseline_days ? `${targetIv.baseline_days} days` : "";
      addDiff("Baseline", oldBase, `${p.baseline_days} days`);
    }
    if (p.proven_effect_summary !== undefined && p.proven_effect_summary !== null) {
      addDiff("Effect", targetIv?.proven_effect_summary, p.proven_effect_summary);
    }
    if (p.outcome_notes !== undefined && p.outcome_notes !== null) {
      addDiff("Notes", targetIv?.outcome_notes, p.outcome_notes);
    }
    return renderProposalDiffTable(diffRows);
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
      rows.push(["Schedule", formatMedScheduleLabel(p.schedule_slot, p.schedule_day || "")]);
    }
    if (p.intended_effect) rows.push(["Intended effect", p.intended_effect]);
    if (p.notes) rows.push(["Notes", p.notes]);
  } else if (pr.action === "update_med_regimen") {
    const medId = String(p.med_id || p.regimen_id || "").trim();
    const targetMed = (state.meds || []).find((m) => m.id === medId);
    /** @type {Array<{ label: string, oldVal: string, newVal: string }>} */
    const diffRows = [];
    const addDiff = (label, oldRaw, newRaw) => {
      const nextStr = String(newRaw ?? "").trim();
      const prevStr = String(oldRaw ?? "").trim();
      diffRows.push({ label, oldVal: prevStr && prevStr !== nextStr ? prevStr : "", newVal: nextStr || "—" });
    };
    const fmtKind = (k) => (k === "supplement" ? "Supplement" : k === "medication" ? "Medication" : String(k || ""));
    const fmtActive = (v) => (v ? "Active" : "Stopped");

    if (targetMed && p.name === undefined) {
      diffRows.push({ label: "Regimen", oldVal: "", newVal: targetMed.name });
    }
    if (p.name !== undefined && p.name !== null) addDiff("Name", targetMed?.name, p.name);
    if (p.kind !== undefined && p.kind !== null) addDiff("Type", targetMed ? fmtKind(targetMed.kind) : "", fmtKind(p.kind));
    if (p.dose !== undefined && p.dose !== null) addDiff("Dose", targetMed?.dose, p.dose);
    if (p.effective_on !== undefined && p.effective_on !== null && String(p.effective_on).trim()) {
      addDiff("Effective date", "", p.effective_on);
    }
    if (
      (p.schedule_slot !== undefined && p.schedule_slot !== null) ||
      (p.schedule_day !== undefined && p.schedule_day !== null)
    ) {
      const nextSlot = p.schedule_slot ?? targetMed?.schedule_slot ?? "morning";
      const nextDay =
        nextSlot === "weekly" ? (p.schedule_day ?? targetMed?.schedule_day ?? "") : "";
      const prevSched = targetMed ? formatMedScheduleLabel(targetMed.schedule_slot, targetMed.schedule_day) : "";
      addDiff("Schedule", prevSched, formatMedScheduleLabel(nextSlot, nextDay));
    }
    if (p.active !== undefined && p.active !== null) {
      const parsedNext =
        typeof p.active === "boolean"
          ? p.active
          : !["false", "0", "no", "stopped", "inactive"].includes(String(p.active).trim().toLowerCase());
      addDiff("Status", targetMed ? fmtActive(targetMed.active) : "", fmtActive(parsedNext));
    }
    if (p.started_on !== undefined && p.started_on !== null) addDiff("Started on", targetMed?.started_on, p.started_on);
    if (p.ended_on !== undefined && p.ended_on !== null) {
      addDiff("Ended on", targetMed?.ended_on, String(p.ended_on).trim() || "Cleared");
    }
    if (p.intended_effect !== undefined && p.intended_effect !== null) {
      addDiff("Intended effect", targetMed?.intended_effect, p.intended_effect);
    }
    if (p.change_note !== undefined && p.change_note !== null) {
      addDiff("Change note", targetMed?.change_note, p.change_note);
    }
    if (p.notes !== undefined && p.notes !== null) {
      addDiff("Notes", targetMed?.notes, p.notes);
    }
    return renderProposalDiffTable(diffRows);
  } else if (pr.action === "log_checkin_items") {
    if (p.local_date) rows.push(["Date", p.local_date]);
    if (Array.isArray(p.entries) && p.entries.length) {
      const titles = p.entries.map((e) => e?.title || e?.entry_type || "Entry").filter(Boolean);
      rows.push(["Entries", titles.join(", ")]);
    }
    if (Array.isArray(p.entry_updates) && p.entry_updates.length) {
      const desc = p.entry_updates
        .map((u) => {
          if (!u || typeof u !== "object") return "";
          const lbl = u.new_title || u.title || "Entry";
          const m = u.metrics && typeof u.metrics === "object" ? u.metrics : {};
          const bits = [];
          if (m.duration_min != null) bits.push(`${m.duration_min}m`);
          if (m.kcal != null) bits.push(`~${m.kcal} kcal`);
          if (m.protein_g != null) bits.push(`${m.protein_g}g P`);
          if (m.fiber_g != null) bits.push(`${m.fiber_g}g F`);
          if (m.sodium_mg != null) bits.push(`${m.sodium_mg}mg Na`);
          return bits.length ? `${lbl} (${bits.join(", ")})` : lbl;
        })
        .filter(Boolean);
      if (desc.length) rows.push(["Updated", desc.join(", ")]);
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
 * Customize Yes/No check-in proposal cards with crisp binary button labels.
 * @param {HTMLElement} card
 * @param {import("toolbox-ui").ProposalEnvelope} proposal
 * @param {string} cardState
 */
function decorateHealthProposalCard(card, proposal, cardState) {
  if (proposal?.meta?.confirm_style !== "yes_no") return;
  card.classList.add("tb-proposal-yesno");
  if (cardState === "ready" || cardState === "failed") {
    const applyLbl = card.querySelector(".tb-proposal-actions .btn-primary .btn-content > span");
    if (applyLbl) applyLbl.textContent = cardState === "failed" ? "Retry" : "Yes";
    const dismissLbl = card.querySelector(".tb-proposal-actions .btn-ghost > span");
    if (dismissLbl) dismissLbl.textContent = "No";
  } else if (cardState === "applied") {
    const okSpan = card.querySelector(".badge-ok > span");
    if (okSpan) okSpan.textContent = "Logged";
  } else if (cardState === "dismissed") {
    const disSpan = card.querySelector(".badge > span");
    if (disSpan) disSpan.textContent = "Skipped";
  }
}

/**
 * Append Health Tracker's "Protocol" & "Idea" action buttons with selection capture to assistant turn footers.
 * @param {HTMLElement} footerEl
 * @param {import("toolbox-ui").AdvisorMessage} msg
 * @param {HTMLElement} bodyEl
 */
function decorateHealthTurnFooter(footerEl, msg, bodyEl) {
  if (msg.model === "instant") {
    footerEl.hidden = true;
    footerEl.closest(".chat-msg")?.classList.add("chat-msg-instant");
    return;
  }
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

function getActiveThreadMeta() {
  const tid = state.activeThreadId || advisorCtrl?.getThreadId() || "";
  return (state.threads || []).find((t) => t.id === tid) || null;
}

export function syncCheckinBar() {
  const bar = $("checkin-bar");
  const promptsEl = $("advisor-prompts");
  const formEl = $("advisor-form");
  const energyRow = $("checkin-energy-row");
  const energyStateEl = $("checkin-energy-state");
  const energyPills = $("checkin-energy-pills");
  const followupBtn = $("checkin-followup-btn");
  const reviewBtn = $("checkin-review-btn");
  if (!bar) return;

  const activeThread = getActiveThreadMeta();
  const isCheckin = activeThread?.kind === "daily_checkin";

  if (!isCheckin) {
    bar.hidden = true;
    if (promptsEl) promptsEl.hidden = false;
    if (formEl) formEl.hidden = false;
    return;
  }

  bar.hidden = false;
  if (promptsEl) promptsEl.hidden = true;
  if (formEl) formEl.hidden = !checkinComposerOpen;
  if (followupBtn) followupBtn.hidden = checkinComposerOpen;
  if (reviewBtn) reviewBtn.disabled = Boolean(advisorCtrl?.isStreaming());

  const todayIso = activeTodayIso();
  const threadDate = String(activeThread?.checkin_date || todayIso).slice(0, 10);
  const isTodayCheckin = threadDate === todayIso;
  if (energyRow) energyRow.hidden = !isTodayCheckin;

  if (isTodayCheckin && energyPills) {
    const curEnergy = state.dashboard?.today_checkin?.energy;
    const hasEnergy = curEnergy !== null && curEnergy !== undefined;
    if (energyStateEl) {
      energyStateEl.textContent = hasEnergy ? `${curEnergy}/5 logged` : "1–5";
      energyStateEl.classList.toggle("text-ok", hasEnergy);
    }
    for (const btn of energyPills.querySelectorAll("button[data-energy-val]")) {
      const val = Number(btn.dataset.energyVal);
      btn.setAttribute("aria-pressed", String(hasEnergy && Number(curEnergy) === val));
      btn.disabled = energySaving;
    }
  }
}

export async function logCheckinEnergy(val) {
  const num = Number(val);
  if (!Number.isInteger(num) || num < 1 || num > 5 || energySaving) return;
  energySaving = true;
  const activeThread = getActiveThreadMeta();
  const targetDate = String(activeThread?.checkin_date || activeTodayIso() || localIsoDate()).slice(0, 10);
  if (state.dashboard) {
    state.dashboard.today_checkin = { ...state.dashboard.today_checkin, energy: num };
  }
  syncCheckinBar();
  try {
    await apiJson("/api/vitals", {
      method: "POST",
      body: JSON.stringify({
        vital_type: "checkin",
        energy: num,
        local_date: targetDate,
        recorded_at: localIsoDatetime(),
      }),
    });
    showToast(`Energy ${num}/5 logged`, { tone: "ok", durationMs: 3000 });
    await loadAllData();
  } catch (err) {
    showToast(`Could not save energy: ${err.message}`, { tone: "danger" });
  } finally {
    energySaving = false;
    syncCheckinBar();
  }
}

export function openCheckinFollowupComposer() {
  checkinComposerOpen = true;
  syncCheckinBar();
  const input = $("advisor-input");
  if (input) {
    window.requestAnimationFrame(() => input.focus());
  }
}

export async function requestCheckinDayReview() {
  const ctrl = ensureAdvisorCtrl();
  if (ctrl.isStreaming()) return;
  checkinComposerOpen = true;
  syncCheckinBar();
  await ctrl.send(REVIEW_DAY_PROMPT);
  syncCheckinBar();
}

export async function completeDailyCheckin() {
  setAdvisorOpen(false);
  try {
    await apiJson("/api/advisor/daily-checkin/complete", {
      method: "POST",
      body: JSON.stringify({}),
    });
    await loadAllData();
  } catch {
    /* ignore background completion error */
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
      if (nextActiveId !== lastRenderedThreadId) {
        lastRenderedThreadId = nextActiveId;
        checkinComposerOpen = false;
      }
      syncCheckinBar();
    },
    renderEmptyState: () => {
      const p = document.createElement("p");
      p.className = "muted";
      p.style.fontSize = "0.86rem";
      p.textContent =
        "Ask about sleep, weight, blood pressure, labs, or habits. Runs Python over your logs and can propose experiments.";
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
    decorateProposalCard: decorateHealthProposalCard,
    decorateTurnFooter: decorateHealthTurnFooter,
    notify: (msg, opts) => showToast(msg, opts),
    onDataChanged: async () => {
      await loadAllData();
    },
    onEvent: (evType, ev) => {
      if (evType === "done") {
        state.activeMessages = advisorCtrl?.getMessages() || [];
        if (ev?.duration_seconds !== undefined) {
          setText("advisor-status", `Ready (${ev.duration_seconds || 0}s)`);
        }
        syncCheckinBar();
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
      "Server is asleep or offline — log quick items in Omni-Log (queued locally) or tap Wake Server to start your Check-In.",
      { tone: "warm", durationMs: 6000 },
    );
    return;
  }
  setAdvisorOpen(true);
  const ctrl = ensureAdvisorCtrl();
  if (ctrl.isStreaming()) return;

  const existing = state.dashboard?.evening_checkin;
  if (!forceNew && existing?.thread_id && existing?.has_messages) {
    const hasInList = ctrl.getThreads().some((t) => t.id === existing.thread_id);
    if (!hasInList) await ctrl.loadThreads();
    if (ctrl.getThreads().some((t) => t.id === existing.thread_id)) {
      await ctrl.selectThread(existing.thread_id);
      checkinComposerOpen = false;
      syncCheckinBar();
      return;
    }
  }

  let targetTid = "";
  try {
    await streamSse(
      "/api/advisor/daily-checkin",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ force_new: Boolean(forceNew) }),
      },
      (ev) => {
        if ((ev.type === "thread" || ev.type === "reused" || ev.type === "done") && ev.thread?.id) {
          targetTid = String(ev.thread.id);
        }
      },
    );
  } catch (err) {
    showToast(`Could not open check-in: ${err.message}`, { tone: "danger" });
    return;
  }

  await ctrl.loadThreads();
  if (targetTid) {
    await ctrl.selectThread(targetTid);
  }
  checkinComposerOpen = false;
  syncCheckinBar();
  await loadAllData();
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
