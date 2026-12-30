import {
  ariaNotify,
  copyText,
  flashAutofilled,
  focusIfFinePointer,
  initAdvisorDrawer,
  initChatAutoScroll,
  initChatComposer,
  initPaneResizer,
  readSSEStream,
  renderLiveActivity,
  renderMarkdown,
  renderProposalBatchBar,
  renderProposalCard,
  renderTurnFooter,
  sanitizeStreamingProposals,
  syncPendingProposalPlaceholder,
} from "toolbox-ui";
import { apiJson } from "./api.js";
import { $, showToast } from "./dom.js";
import { FACET_SLOTS, effortDisplay, localDateIso, tzHeaders } from "./format.js";
import { actions, facetSpec, refs, state, tagLabelFor } from "./state.js";

let _advisorThreadsInFlight = null;

export function setAdvisorOpenSafe(open, { persist = true } = {}) {
  if (!refs.advisorPaneCtl) return;
  const allowed = state.config.advisor_enabled !== false;
  refs.advisorPaneCtl.setOpen(Boolean(open) && allowed, { persist });
}

export function friendlyToolLabel(step) {
  const raw = String(step?.tool || "").toLowerCase();
  const detail = String(step?.detail || "").toLowerCase();
  if (raw.includes("python") || detail.includes("python") || raw.includes("command") || raw.includes("bash") || raw.includes("shell")) {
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

export function buildStepsDetails(steps, { open = false } = {}) {
  const details = document.createElement("details");
  details.className = "tb-tool-trace";
  details.open = Boolean(open);
  const summary = document.createElement("summary");
  summary.textContent = `Analysis steps (${steps.length})`;
  const body = document.createElement("div");
  body.className = "tb-tool-body";
  for (const st of steps) {
    const row = document.createElement("div");
    const lbl = friendlyToolLabel(st).replace(/\.\.\.$/, "");
    const dur = st.duration ? `${st.duration}s` : st.state === "DONE" ? "done" : "...";
    row.textContent = `${lbl} (${dur})`;
    body.append(row);
  }
  details.append(summary, body);
  return details;
}

export function appendMalformedProposals(container, blocks) {
  for (const raw of blocks || []) {
    container.append(
      renderProposalCard({
        state: "malformed",
        title: "Unparsed proposal block (click to inspect)",
        malformedRaw: raw,
      }),
    );
  }
}

export function renderThreadSelect() {
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  const visibleThreads = (state.advisorThreads || []).filter(
    (th) => !state.pendingDeletes.threads.has(th.id),
  );
  for (const th of visibleThreads) {
    const opt = document.createElement("option");
    opt.value = th.id;
    opt.textContent = th.title || "Advisor";
    if (th.id === state.activeThreadId) opt.selected = true;
    sel.append(opt);
  }
  $("chat-delete-thread-btn").hidden = visibleThreads.length <= 1;
}

export async function loadAdvisorThreads() {
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  _advisorThreadsInFlight = (async () => {
    try {
      const res = await apiJson("/api/advisor/threads");
      state.advisorThreads = res.threads || [];
      if (!state.advisorThreads.length) {
        const created = await apiJson("/api/advisor/threads", {
          method: "POST",
          body: JSON.stringify({ title: "Advisor" }),
        });
        state.advisorThreads = [created.thread];
      }
      if (!state.activeThreadId || !state.advisorThreads.some((t) => t.id === state.activeThreadId)) {
        state.activeThreadId = state.advisorThreads[0].id;
      }
      renderThreadSelect();
      await loadAdvisorThread(state.activeThreadId);
    } catch (err) {
      $("advisor-status").textContent = err.message;
    } finally {
      _advisorThreadsInFlight = null;
    }
  })();
  return _advisorThreadsInFlight;
}

function buildChatActionBar({ cleanMarkdown = "", model = "", retryPrompt = "" } = {}) {
  return renderTurnFooter({
    text: cleanMarkdown,
    model,
    onCopy: async (txt) => {
      const ok = await copyText(txt);
      if (ok) ariaNotify("Copied response to clipboard");
      else showToast("Could not copy automatically", { tone: "warm" });
    },
    onRetry: retryPrompt
      ? () => {
          if (!state.advisorStreaming) sendAdvisorMessage(retryPrompt);
        }
      : null,
  });
}

function buildProposalPreview(pr) {
  const p = pr.payload || {};
  const action = pr.action || pr.action_type || "";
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
      rows.push([cur.label === nextLbl ? nextLbl : `${cur.label} → ${nextLbl}`, `${optsList.join(" / ")}${visText}`]);
    }
    if ("show_meds" in p) {
      rows.push(["Medication bar", p.show_meds === true ? "Show" : p.show_meds === false ? "Hide" : "Auto"]);
    }
    const isFresh = ["discontinuous", "fresh", "reset", "new", "new_metric", "break"].includes(
      String(p.continuity || "").toLowerCase(),
    );
    rows.push(["History", isFresh ? "Start fresh from today (older logs stay separate)" : "Keep mapped onto existing logs"]);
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
        const from = (Array.isArray(rawFrom) ? rawFrom : [rawFrom]).map((s) => tagLabelFor(String(s))).filter(Boolean);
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
  return wrap;
}

function proposalActionLabel(actionType) {
  if (actionType === "update_facets") return "Update buttons";
  if (actionType === "manage_tags") return "Update tags";
  if (actionType === "add_context_tag") return "Add tag";
  if (actionType === "add_catalog_idea") return "Save idea";
  if (actionType === "start_experiment") return "Start 7-day test";
  if (actionType === "graduate_experiment") return "Move to Habits";
  if (actionType === "shelve_experiment") return "Pause for later";
  if (actionType === "archive_experiment") return "Archive";
  return "Apply";
}

function buildProposalCard(pr) {
  const action = pr.action || pr.action_type || "";
  const envelope = {
    ...pr,
    action,
    actionLabel: proposalActionLabel(action),
    summary: pr.summary || pr.payload?.rule_text || "",
  };

  const card = renderProposalCard(envelope, {
    undoWindowMs: 10000,
    onApply: async (prop) => {
      try {
        const res = await apiJson("/api/advisor/apply-proposal", {
          method: "POST",
          body: JSON.stringify({
            proposal_id: prop.id || "",
            action: prop.action || prop.action_type || "",
            title: prop.title || "",
            summary: prop.summary || "",
            payload: prop.payload || {},
          }),
        });
        if (res.proposal) {
          Object.assign(prop, res.proposal);
          Object.assign(pr, res.proposal);
        }
        state.fullCatalogLoaded = false;
        showToast(res.summary || "Applied", { tone: "ok" });
        await actions.loadDashboard();
        if (action === "add_catalog_idea") {
          await actions.dealLabCards(false);
        }
      } catch (err) {
        showToast(err.message || "Failed to apply proposal", { tone: "danger" });
        throw err;
      }
    },
    onDismiss: async (prop) => {
      try {
        const res = await apiJson("/api/advisor/proposals/dismiss", {
          method: "POST",
          body: JSON.stringify({ proposal_id: prop.id || "" }),
        });
        const updated = res.dismissed?.[0];
        if (updated) {
          Object.assign(prop, updated);
          Object.assign(pr, updated);
        }
      } catch (err) {
        showToast(err.message || "Failed to dismiss proposal", { tone: "danger" });
        throw err;
      }
    },
    onUndo: async (prop) => {
      try {
        const res = await apiJson(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/undo`, {
          method: "POST",
        });
        if (res.proposal) {
          Object.assign(prop, res.proposal);
          Object.assign(pr, res.proposal);
        }
        state.fullCatalogLoaded = false;
        showToast(res.summary || "Undid change", { tone: "warm" });
        await actions.loadDashboard();
        if (action === "add_catalog_idea") {
          await actions.dealLabCards(false);
        }
      } catch (err) {
        showToast(err.message || "Undo window expired", { tone: "danger" });
        throw err;
      }
    },
  });

  const wrap = document.createElement("div");
  wrap.className = "stack-xs";
  const preview = buildProposalPreview(pr);
  wrap.append(card);
  if (preview.childElementCount > 0) {
    wrap.append(preview);
  }
  return { wrap, card, envelope };
}

function appendProposalsWithBulkBar(container, proposals) {
  if (!proposals || !proposals.length) return;
  const pending = proposals.filter((p) => p.status !== "applied" && p.status !== "dismissed" && p.status !== "undone");
  const cardById = new Map();
  let batchBar = null;

  if (pending.length >= 2) {
    batchBar = renderProposalBatchBar(pending.length, {
      onApplyAll: async () => {
        try {
          const ids = pending.map((p) => p.id).filter(Boolean);
          const res = await apiJson("/api/advisor/proposals/batch-apply", {
            method: "POST",
            body: JSON.stringify({ proposal_ids: ids }),
          });
          for (const updated of res.applied || []) {
            const target = cardById.get(updated.id);
            if (target) {
              Object.assign(target.envelope, updated);
              target.card.setProposalState?.("applied");
            }
          }
          batchBar?.remove();
          state.fullCatalogLoaded = false;
          showToast(`Applied ${res.applied_count || ids.length} proposals`, { tone: "ok" });
          await actions.loadDashboard();
          if (pending.some((p) => (p.action || p.action_type) === "add_catalog_idea")) {
            await actions.dealLabCards(false);
          }
        } catch (err) {
          showToast(err.message || "Some proposals failed to apply", { tone: "danger" });
          await loadAdvisorThread(state.activeThreadId);
          await actions.loadDashboard();
        }
      },
      onDismissAll: async () => {
        try {
          const ids = pending.map((p) => p.id).filter(Boolean);
          await apiJson("/api/advisor/proposals/dismiss", {
            method: "POST",
            body: JSON.stringify({ proposal_ids: ids }),
          });
          for (const id of ids) {
            cardById.get(id)?.card.setProposalState?.("dismissed");
          }
          batchBar?.remove();
          showToast("Dismissed all proposals");
        } catch (err) {
          showToast(err.message || "Failed to dismiss proposals", { tone: "danger" });
        }
      },
    });
    container.append(batchBar);
  }

  for (const pr of proposals) {
    const built = buildProposalCard(pr);
    if (pr.id) cardById.set(pr.id, built);
    container.append(built.wrap);
  }
}

export async function loadAdvisorThread(threadId) {
  state.activeThreadId = threadId;
  const res = await apiJson(`/api/advisor/threads/${threadId}`);
  const box = $("advisor-messages");
  box.replaceChildren();
  const msgs = res.messages || [];
  const proposals = res.proposals || [];
  const propsByMsg = new Map();
  for (const p of proposals) {
    const arr = propsByMsg.get(p.message_id) || [];
    arr.push(p);
    propsByMsg.set(p.message_id, arr);
  }

  if (!msgs.length) {
    const welcome = document.createElement("div");
    welcome.className = "chat-msg chat-msg-assistant";
    welcome.textContent =
      "Ask if any patterns show up in your logs, tell me something you want to try for a week, or let me know if you want to rename any buttons or clean up tags.";
    box.append(welcome);
    return;
  }

  let lastAssistantIdx = -1;
  msgs.forEach((m, idx) => {
    if (m.role === "assistant") lastAssistantIdx = idx;
  });

  let lastUserPrompt = "";
  msgs.forEach((m, idx) => {
    const el = document.createElement("div");
    el.className = m.role === "user" ? "chat-msg chat-msg-user" : "chat-msg chat-msg-assistant";
    if (m.role === "assistant") {
      if (Array.isArray(m.steps) && m.steps.length) {
        el.append(buildStepsDetails(m.steps, { open: false }));
      }
      const proseEl = document.createElement("div");
      proseEl.className = "prose";
      const sanitized = sanitizeStreamingProposals(m.content || "", "focus-proposal", { isFinal: true });
      renderMarkdown(proseEl, sanitized.text);
      el.append(proseEl);
      appendMalformedProposals(el, sanitized.malformedBlocks);
      appendProposalsWithBulkBar(el, propsByMsg.get(m.id) || []);
      el.append(
        buildChatActionBar({
          cleanMarkdown: sanitized.text,
          model: m.model || "",
          retryPrompt: idx === lastAssistantIdx ? lastUserPrompt : "",
        }),
      );
    } else {
      lastUserPrompt = m.content || "";
      el.textContent = m.content;
    }
    box.append(el);
  });
  box.scrollTop = box.scrollHeight;
}

export async function sendAdvisorMessage(rawText) {
  const text = String(rawText || "").trim();
  if (!text || state.advisorStreaming) return;
  if (!state.activeThreadId) {
    await loadAdvisorThreads();
  }

  state.advisorStreaming = true;
  state.advisorCancelRequested = false;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").disabled = false;
  $("chat-cancel-btn").hidden = false;
  $("advisor-status").textContent = "Thinking...";

  const box = $("advisor-messages");
  const userEl = document.createElement("div");
  userEl.className = "chat-msg chat-msg-user";
  userEl.textContent = text;
  box.append(userEl);

  const botEl = document.createElement("div");
  botEl.className = "chat-msg chat-msg-assistant";

  const activityBar = document.createElement("div");
  const stepsSlot = document.createElement("div");
  const proseEl = document.createElement("div");
  proseEl.className = "prose";
  const pendingSlot = document.createElement("div");
  const proposalsSlot = document.createElement("div");
  proposalsSlot.className = "stack-xs";

  botEl.append(activityBar, stepsSlot, proseEl, pendingSlot, proposalsSlot);
  box.append(botEl);

  const scroller = initChatAutoScroll(box);
  scroller.scrollToBottom(true);

  const startedAt = performance.now();
  let activityCtl = renderLiveActivity(activityBar, { text: "Thinking...", startedAt, active: true });
  let renderTimer = null;

  let rawAccumulated = "";
  let wireProposalState = { building: false, count: 0, titles: [] };
  let activeSteps = [];
  let stepsDetailsEl = null;
  let hasProse = false;
  let statusLabel = "Thinking...";

  const setActivityLabel = (nextLabel) => {
    if (nextLabel === statusLabel) return;
    statusLabel = nextLabel;
    activityCtl.stop();
    activityCtl = renderLiveActivity(activityBar, { text: statusLabel, startedAt, active: true });
    $("advisor-status").textContent = statusLabel;
  };

  const stopLiveTimers = () => {
    if (renderTimer !== null) {
      window.clearTimeout(renderTimer);
      renderTimer = null;
    }
    activityCtl.stop();
    renderLiveActivity(activityBar, { active: false });
  };

  const syncLiveBubble = () => {
    const sanitized = sanitizeStreamingProposals(rawAccumulated, "focus-proposal", { isFinal: false });
    const isBuildingProposal =
      wireProposalState.building || sanitized.buildingProposal || sanitized.pendingCount > 0;
    const pendingCount = Math.max(
      wireProposalState.count || 0,
      sanitized.pendingCount || 0,
      isBuildingProposal ? 1 : 0,
    );
    const mergedTitles = wireProposalState.titles?.length ? wireProposalState.titles : sanitized.titles;

    if (sanitized.text) {
      if (!hasProse) {
        hasProse = true;
        if (stepsDetailsEl) stepsDetailsEl.open = false;
      }
      renderMarkdown(proseEl, sanitized.text);
    }

    syncPendingProposalPlaceholder(pendingSlot, {
      buildingProposal: isBuildingProposal,
      pendingCount,
      titles: mergedTitles,
    });

    if (isBuildingProposal) {
      setActivityLabel(pendingCount > 1 ? "Preparing 1-click proposals..." : "Preparing 1-click proposal...");
    } else if (hasProse) {
      setActivityLabel("Writing response...");
    }
    scroller.scrollToBottom();
  };

  const scheduleRender = () => {
    if (renderTimer !== null) return;
    renderTimer = window.setTimeout(() => {
      renderTimer = null;
      syncLiveBubble();
    }, 65);
  };

  const recordStep = (stepObj) => {
    if (!stepObj) return;
    const idx = Number(stepObj.index ?? activeSteps.length);
    const pos = activeSteps.findIndex((s) => Number(s.index) === idx);
    if (pos >= 0) activeSteps[pos] = stepObj;
    else activeSteps.push(stepObj);
    stepsDetailsEl = buildStepsDetails(activeSteps, { open: !hasProse });
    stepsSlot.replaceChildren(stepsDetailsEl);
    setActivityLabel(friendlyToolLabel(stepObj));
    scroller.scrollToBottom();
  };

  const abortCtl = new AbortController();
  refs.activeStreamAbort = abortCtl;

  const renderCancelled = (partialText = "") => {
    stopLiveTimers();
    syncPendingProposalPlaceholder(pendingSlot, { buildingProposal: false });
    if (stepsDetailsEl) stepsDetailsEl.open = false;
    const sanitized = sanitizeStreamingProposals(partialText || rawAccumulated, "focus-proposal", { isFinal: true });
    if (sanitized.text) {
      renderMarkdown(proseEl, sanitized.text);
      const note = document.createElement("p");
      note.className = "muted tiny";
      note.textContent = "Response stopped.";
      proposalsSlot.replaceChildren(note);
    } else {
      proseEl.replaceChildren();
      const note = document.createElement("p");
      note.className = "muted";
      note.textContent = "Request stopped.";
      proseEl.append(note);
    }
    proposalsSlot.append(buildChatActionBar({ cleanMarkdown: sanitized.text, retryPrompt: text }));
    $("advisor-status").textContent = "Stopped";
    scroller.scrollToBottom();
  };

  try {
    const resp = await fetch(`/api/advisor/threads/${state.activeThreadId}/chat`, {
      method: "POST",
      credentials: "same-origin",
      headers: tzHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        message: text,
        today: localDateIso(),
        model: "auto",
        active_tab: state.activeTab || "",
      }),
      signal: abortCtl.signal,
    });
    if (!resp.ok || !resp.body) {
      const data = await resp.json().catch(() => ({}));
      throw new Error(data.detail || `Advisor error (${resp.status})`);
    }

    let finalized = false;
    let shouldRefreshThreads = false;

    await readSSEStream(
      resp,
      (_evType, ev) => {
        if (!ev || typeof ev !== "object") return;
        if (ev.type === "text_delta" && typeof ev.text === "string") {
          rawAccumulated += ev.text;
          scheduleRender();
        } else if (ev.type === "delta" && typeof ev.content === "string") {
          rawAccumulated = ev.content;
          scheduleRender();
        } else if (ev.type === "proposal_building") {
          const building = Boolean(ev.building);
          wireProposalState = {
            building,
            count: building ? Number(ev.count) || 1 : 0,
            titles: building && Array.isArray(ev.titles) ? ev.titles : [],
          };
          scheduleRender();
        } else if ((ev.type === "tool_start" || ev.type === "tool_end" || ev.type === "step") && (ev.step || ev.tool)) {
          recordStep(ev.step || { index: ev.index, tool: ev.tool, detail: ev.detail, duration: ev.duration });
        } else if (ev.type === "cancelled") {
          finalized = true;
          renderCancelled(ev.content || "");
        } else if (ev.type === "error") {
          finalized = true;
          stopLiveTimers();
          syncPendingProposalPlaceholder(pendingSlot, { buildingProposal: false });
          if (stepsDetailsEl) stepsDetailsEl.open = false;
          if (state.advisorCancelRequested) {
            renderCancelled("");
          } else {
            const msg = String(ev.error || ev.message || "Advisor error.");
            proseEl.textContent = /status 137|sigkill/i.test(msg) ? "Request stopped." : msg;
            $("advisor-status").textContent = /status 137|sigkill/i.test(msg) ? "Stopped" : "Error";
            proposalsSlot.replaceChildren(buildChatActionBar({ retryPrompt: text }));
          }
        } else if (ev.type === "done") {
          finalized = true;
          if (ev.cancelled) {
            renderCancelled(ev.clean_text || ev.content || "");
            return;
          }
          stopLiveTimers();
          syncPendingProposalPlaceholder(pendingSlot, { buildingProposal: false });
          if (stepsDetailsEl) stepsDetailsEl.open = false;

          const finalSanitized = sanitizeStreamingProposals(
            ev.message?.content ?? ev.clean_text ?? rawAccumulated,
            "focus-proposal",
            { isFinal: true },
          );
          renderMarkdown(proseEl, finalSanitized.text);
          proposalsSlot.replaceChildren();
          appendMalformedProposals(proposalsSlot, finalSanitized.malformedBlocks);
          appendProposalsWithBulkBar(proposalsSlot, ev.proposals || []);
          proposalsSlot.append(
            buildChatActionBar({
              cleanMarkdown: finalSanitized.text,
              model: ev.message?.model || ev.model || "",
              retryPrompt: text,
            }),
          );
          const secs = ev.duration_seconds ?? ev.elapsed_s ?? 0;
          $("advisor-status").textContent = `Done (${secs}s)`;
          scroller.scrollToBottom();
          shouldRefreshThreads = true;
        }
      },
      { signal: abortCtl.signal },
    );

    if (shouldRefreshThreads) {
      const thRes = await apiJson("/api/advisor/threads").catch(() => null);
      if (thRes?.threads) {
        state.advisorThreads = thRes.threads;
        renderThreadSelect();
      }
    }

    if (!finalized) {
      if (state.advisorCancelRequested) {
        renderCancelled("");
      } else {
        stopLiveTimers();
        syncPendingProposalPlaceholder(pendingSlot, { buildingProposal: false });
        if (stepsDetailsEl) stepsDetailsEl.open = false;
        syncLiveBubble();
        $("advisor-status").textContent = "Ready";
      }
    }
  } catch (err) {
    if (state.advisorCancelRequested || err?.name === "AbortError") {
      renderCancelled("");
    } else {
      stopLiveTimers();
      syncPendingProposalPlaceholder(pendingSlot, { buildingProposal: false });
      proseEl.textContent = err.message || "Advisor unavailable.";
      proposalsSlot.replaceChildren(buildChatActionBar({ retryPrompt: text }));
      $("advisor-status").textContent = "Unavailable";
    }
  } finally {
    stopLiveTimers();
    scroller.destroy();
    if (refs.activeStreamAbort === abortCtl) refs.activeStreamAbort = null;
    state.advisorStreaming = false;
    state.advisorCancelRequested = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
  }
}

export function openAdvisorWithPrompt(promptText) {
  if (state.config.advisor_enabled === false) {
    showToast("AI Advisor is not enabled.", { tone: "warm" });
    return;
  }
  const clean = String(promptText || "").trim();
  if (!clean) return;
  setAdvisorOpenSafe(true);
  const input = $("advisor-input");
  if (!input) return;
  input.value = clean;
  refs.composerCtl?.resize?.();
  flashAutofilled([input]);
  if (focusIfFinePointer(input)) {
    try {
      input.setSelectionRange(clean.length, clean.length);
    } catch {
      /* ignore */
    }
  }
  showToast("Prompt ready in AI Advisor — press Enter to send", { tone: "accent", durationMs: 3200 });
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
        loadAdvisorThreads();
      }
    },
    onClose: () => {
      state.advisorOpen = false;
      document.documentElement.classList.remove("advisor-drawer-open");
    },
  });
  state.advisorOpen = refs.advisorPaneCtl.isOpen();

  refs.composerCtl = initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onSubmit: (raw) => {
      const val = String(raw || "").trim();
      if (!val) return;
      $("advisor-input").value = "";
      refs.composerCtl?.resize?.();
      sendAdvisorMessage(val);
    },
    onTablePaste: (mdTable) => {
      const ta = $("advisor-input");
      const start = ta.selectionStart ?? ta.value.length;
      const end = ta.selectionEnd ?? ta.value.length;
      const before = ta.value.slice(0, start);
      const after = ta.value.slice(end);
      const prefix = before && !before.endsWith("\n") ? "\n" : "";
      ta.value = `${before}${prefix}${mdTable}${after}`;
      const caret = before.length + prefix.length + mdTable.length;
      ta.selectionStart = ta.selectionEnd = caret;
      refs.composerCtl?.resize?.();
      showToast("Formatted pasted table as Markdown.", { tone: "ok", durationMs: 2600 });
    },
  });

  $("chat-reset-btn").addEventListener("click", async () => {
    const created = await apiJson("/api/advisor/threads", {
      method: "POST",
      body: JSON.stringify({ title: "Advisor" }),
    });
    state.activeThreadId = created.thread.id;
    await loadAdvisorThreads();
  });
  $("chat-thread-select").addEventListener("change", (e) => {
    loadAdvisorThread(e.target.value);
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    const targetId = state.activeThreadId;
    if (!targetId) return;
    const targetThread = state.advisorThreads.find((t) => t.id === targetId);
    const nextThread = state.advisorThreads.find(
      (t) => t.id !== targetId && !state.pendingDeletes.threads.has(t.id),
    );
    state.pendingDeletes.threads.add(targetId);
    renderThreadSelect();
    if (nextThread) {
      await loadAdvisorThread(nextThread.id);
    }
    showToast(`Deleted thread "${targetThread?.title || "Advisor"}"`, {
      tone: "warm",
      onUndo: async () => {
        state.pendingDeletes.threads.delete(targetId);
        state.activeThreadId = targetId;
        renderThreadSelect();
        await loadAdvisorThread(targetId);
      },
      onCommit: async () => {
        try {
          await fetch(`/api/advisor/threads/${targetId}`, {
            method: "DELETE",
            credentials: "same-origin",
            keepalive: true,
          });
          state.pendingDeletes.threads.delete(targetId);
          state.advisorThreads = state.advisorThreads.filter((t) => t.id !== targetId);
          renderThreadSelect();
        } catch (err) {
          state.pendingDeletes.threads.delete(targetId);
          renderThreadSelect();
          showToast(err.message || "Failed to delete thread", { tone: "danger" });
        }
      },
    });
  });

  for (const chip of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-quick-prompt]"))) {
    chip.addEventListener("click", () => sendAdvisorMessage(chip.dataset.quickPrompt));
  }

  $("chat-cancel-btn").addEventListener("click", async () => {
    if (!state.advisorStreaming || state.advisorCancelRequested) return;
    state.advisorCancelRequested = true;
    $("chat-cancel-btn").disabled = true;
    $("advisor-status").textContent = "Stopping...";
    await apiJson("/api/advisor/cancel", { method: "POST" }).catch(() => {});
    window.setTimeout(() => {
      if (state.advisorStreaming && state.advisorCancelRequested) {
        refs.activeStreamAbort?.abort();
      }
    }, 1500);
  });
}
