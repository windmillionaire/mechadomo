import {
  ariaNotify,
  copyText,
  focusIfFinePointer,
  initChatAutoScroll,
  initChatComposer,
  readSSEStream,
  renderLiveActivity,
  renderMarkdown,
  renderProposalBatchBar,
  renderProposalCard,
  renderTurnFooter,
  sanitizeStreamingProposals,
  syncPendingProposalPlaceholder,
} from "toolbox-ui";
import { api, tzHeaders } from "./api.js";
import { $, confirmAction, llcLabel, scopeLabel, showToast } from "./dom.js";
import { actions, controllers, state } from "./state.js";

// ── AI Finance Advisor Split-Pane & Zero-Leak Streaming (D9 Shared Chassis) ──

function friendlyToolLabel(step) {
  const tool = String(step?.tool || "").toLowerCase();
  const detail = String(step?.detail || "").toLowerCase();
  if (tool.includes("command") || tool.includes("shell") || tool.includes("bash") || detail.includes("python")) {
    return "Running financial calculation...";
  }
  if (tool.includes("read") || tool.includes("view") || detail.includes("transactions.csv") || detail.includes("spending_state")) {
    return "Checking transaction ledger...";
  }
  if (tool.includes("grep") || tool.includes("find") || tool.includes("list")) {
    return "Searching spending data...";
  }
  if (tool.includes("search") || tool.includes("web") || tool.includes("url")) {
    return "Looking up external context...";
  }
  return "Analyzing workspace data...";
}

export async function loadAdvisorThread(threadId = "") {
  try {
    const q = threadId ? `?thread_id=${encodeURIComponent(threadId)}` : "";
    const res = await api(`/api/chat/thread${q}`);
    state.activeThreadId = res.thread.id;
    state.threads = res.threads || [];
    state.messages = res.messages || [];
    renderAdvisorSidebar();
  } catch {
    // ignore before login
  }
}

function buildProposalPreview(prop) {
  const p = prop.payload || {};
  const action = prop.action || prop.proposal_type || "";
  const rows = [];
  const addRow = (label, value, { code = false, color = "" } = {}) => {
    if (value === undefined || value === null || value === "") return;
    rows.push({ label, value: String(value), code, color });
  };
  const catName = (slug) => {
    if (!slug) return "";
    const found = state.categories.find((c) => c.slug === slug || c.name.toLowerCase() === String(slug).toLowerCase());
    return found ? found.name : slug;
  };

  if (action === "create_category") {
    addRow("Name", p.name, { color: p.color || "" });
    addRow("Scope", scopeLabel(p.entity_scope || "personal"));
    const moveCount = (p.tx_ids?.length || 0) + (p.merchant_keys?.length || 0);
    if (moveCount > 0) {
      addRow("Moves", `${p.tx_ids?.length || 0} tx(s)${p.merchant_keys?.length ? ` + ${p.merchant_keys.length} merchant key(s)` : ""}`);
    }
  } else if (action === "rename_category") {
    addRow("From", catName(p.category_slug || p.old_name));
    addRow("To", p.new_name || p.name, { color: p.color || "" });
  } else if (action === "create_rule") {
    addRow("Pattern", p.pattern, { code: true });
    addRow("Clean Name", p.clean_merchant);
    addRow("Maps To", catName(p.category_slug) || p.flow_kind || "expense");
    addRow("Scope", scopeLabel(p.account_scope || "any"));
    addRow("Apply Existing", p.apply_to_existing === false ? "No" : "Yes");
  } else if (action === "recategorize_transactions") {
    const targets = [];
    if (p.tx_ids?.length) targets.push(`${p.tx_ids.length} transaction(s)`);
    if (p.merchant_keys?.length) targets.push(`${p.merchant_keys.length} merchant key(s)`);
    addRow("Targets", targets.join(" + ") || "Selected rows");
    if (p.category_slug) addRow("Category", catName(p.category_slug));
    if (p.flow_kind) addRow("Flow", p.flow_kind);
    if (p.entity_scope) addRow("Scope", scopeLabel(p.entity_scope));
    if (p.is_one_off !== null && p.is_one_off !== undefined) addRow("One-off", p.is_one_off ? "Yes" : "No");
    if (p.memo) addRow("Memo", p.memo);
  } else if (action === "flag_one_offs") {
    addRow("Transactions", `${(p.tx_ids || []).length} row(s)`);
    addRow("One-off", p.is_one_off === false ? "Clear flag" : "Flag as one-off");
    if (p.memo) addRow("Memo", p.memo);
  } else if (action === "update_life_notes") {
    addRow("Mode", p.mode === "replace" ? "Replace notes" : "Append to notes");
    addRow("Notes", String(p.notes || "").slice(0, 180) + (String(p.notes || "").length > 180 ? "…" : ""));
  }

  if (!rows.length) return null;
  const box = document.createElement("div");
  box.className = "proposal-preview";
  for (const r of rows) {
    const kv = document.createElement("div");
    kv.className = "proposal-preview-row";
    const lbl = document.createElement("span");
    lbl.className = "proposal-preview-key";
    lbl.textContent = r.label;
    const valWrap = document.createElement("span");
    valWrap.className = "row-inline";
    if (r.color) {
      const sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = r.color;
      valWrap.append(sw);
    }
    if (r.code) {
      const codeEl = document.createElement("code");
      codeEl.className = "proposal-preview-code";
      codeEl.textContent = r.value;
      valWrap.append(codeEl);
    } else {
      const val = document.createElement("span");
      val.textContent = r.value;
      valWrap.append(val);
    }
    kv.append(lbl, valWrap);
    box.append(kv);
  }
  return box;
}

function attachProposalPreview(card, prop) {
  const preview = buildProposalPreview(prop);
  if (!preview || !card) return;
  const insertPreview = () => {
    if (card.querySelector(".proposal-preview")) return;
    const target = card.querySelector(".tb-proposal-actions, .tb-proposal-undo-bar");
    if (target) card.insertBefore(preview.cloneNode(true), target);
    else card.append(preview.cloneNode(true));
  };
  insertPreview();
  const obs = new MutationObserver(() => insertPreview());
  obs.observe(card, { childList: true });
}

export function renderAdvisorSidebar() {
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  for (const t of state.threads) {
    const opt = new Option(`${t.title} (${t.message_count || 0})`, t.id);
    if (t.id === state.activeThreadId) opt.selected = true;
    sel.append(opt);
  }
  $("chat-delete-thread-btn").hidden = state.threads.length <= 1;

  const box = $("advisor-messages");
  box.replaceChildren();
  if (!state.messages.length) {
    const welcome = document.createElement("div");
    welcome.className = "chat-empty-state";
    welcome.textContent = `Ask anything about your Personal or ${llcLabel()} spending, specific merchants, or life-planning scenarios using live Portfolio Planner context.`;
    box.append(welcome);
    return;
  }

  let lastAssistantIdx = -1;
  state.messages.forEach((m, idx) => {
    if (m.role === "assistant") lastAssistantIdx = idx;
  });

  state.messages.forEach((msg, idx) => {
    let prevUserText = "";
    if (msg.role === "assistant") {
      for (let j = idx - 1; j >= 0; j -= 1) {
        if (state.messages[j].role === "user") {
          prevUserText = state.messages[j].content || "";
          break;
        }
      }
    }
    box.append(buildMessageNode(msg, { isLatestAssistant: idx === lastAssistantIdx, retryPrompt: prevUserText }));
  });
  box.scrollTop = box.scrollHeight;
}

function buildMessageNode(msg, { isLatestAssistant = false, retryPrompt = "" } = {}) {
  const wrap = document.createElement("div");
  wrap.className = `chat-msg ${msg.role === "user" ? "chat-msg-user" : "chat-msg-assistant"}`;

  if (msg.steps && msg.steps.length) {
    const details = document.createElement("details");
    details.className = "tb-tool-trace";
    const summary = document.createElement("summary");
    summary.textContent = `Used ${msg.steps.length} workspace tool${msg.steps.length === 1 ? "" : "s"}`;
    const bodyEl = document.createElement("div");
    bodyEl.className = "tb-tool-body";
    bodyEl.textContent = msg.steps
      .map((s) => (s.detail ? `${s.tool}: ${s.detail.slice(0, 72)}` : s.tool))
      .join("\n");
    details.append(summary, bodyEl);
    wrap.append(details);
  }

  const body = document.createElement("div");
  body.className = "chat-md";
  let cleanMarkdown = msg.content || "";
  let malformedBlocks = [];
  if (msg.role === "assistant") {
    const sanitized = sanitizeStreamingProposals(msg.content || "", "spending-proposal", { isFinal: true });
    cleanMarkdown = sanitized.text;
    renderMarkdown(body, cleanMarkdown);
    malformedBlocks = sanitized.malformedBlocks;
  } else {
    body.textContent = msg.content || "";
  }
  wrap.append(body);

  for (const rawBlock of malformedBlocks) {
    wrap.append(renderProposalCard({ state: "malformed", malformedRaw: rawBlock }));
  }

  const proposals = msg.proposals || [];
  const pendingProps = proposals.filter((p) => p.status === "pending");
  const cardById = new Map();

  let batchBar = null;
  const syncBatchBarVisibility = () => {
    if (!batchBar) return;
    const remaining = proposals.filter((p) => p.status === "pending").length;
    batchBar.hidden = remaining < 2;
  };

  if (pendingProps.length >= 2) {
    batchBar = renderProposalBatchBar(pendingProps.length, {
      onApplyAll: async () => {
        const ids = proposals.filter((p) => p.status === "pending").map((p) => p.id);
        if (!ids.length) return;
        try {
          const res = await api("/api/advisor/proposals/batch-apply", {
            method: "POST",
            body: { proposal_ids: ids },
          });
          for (const item of res.results || []) {
            const pObj = proposals.find((x) => x.id === item.proposal_id);
            const cardEl = cardById.get(item.proposal_id);
            if (item.ok && item.proposal && pObj) {
              Object.assign(pObj, item.proposal);
              cardEl?.setProposalState?.("applied");
            } else if (!item.ok) {
              cardEl?.setProposalState?.("failed");
            }
          }
          syncBatchBarVisibility();
          const appliedCount = Number(res.applied_count || 0);
          const failedCount = Number(res.failed_count || 0);
          showToast(
            failedCount > 0
              ? `Applied ${appliedCount} proposal(s); ${failedCount} failed.`
              : `Applied ${appliedCount} proposal${appliedCount === 1 ? "" : "s"}.`,
            { tone: failedCount > 0 ? "warm" : "ok" },
          );
          await actions.refreshAll({ preserveTxScroll: true });
        } catch (err) {
          showToast(err.message || "Batch apply failed.", { tone: "danger" });
        }
      },
      onDismissAll: async () => {
        const ids = proposals.filter((p) => p.status === "pending").map((p) => p.id);
        if (!ids.length) return;
        try {
          await api("/api/advisor/proposals/dismiss", {
            method: "POST",
            body: { proposal_ids: ids },
          });
          for (const pid of ids) {
            const pObj = proposals.find((x) => x.id === pid);
            if (pObj) pObj.status = "dismissed";
            cardById.get(pid)?.setProposalState?.("dismissed");
          }
          syncBatchBarVisibility();
          showToast(`Dismissed ${ids.length} proposal${ids.length === 1 ? "" : "s"}.`);
        } catch (err) {
          showToast(err.message || "Batch dismiss failed.", { tone: "danger" });
        }
      },
    });
    wrap.append(batchBar);
  }

  for (const prop of proposals) {
    const card = renderProposalCard(prop, {
      undoWindowMs: 10000,
      onApply: async (p) => {
        const res = await api("/api/advisor/apply-proposal", {
          method: "POST",
          body: { proposal_id: p.id },
        });
        if (res.proposal) Object.assign(p, res.proposal);
        else p.status = "applied";
        syncBatchBarVisibility();
        showToast(res.summary || res.detail || "Proposal applied.", { tone: "ok" });
        await actions.refreshAll({ preserveTxScroll: true });
      },
      onDismiss: async (p) => {
        await api("/api/advisor/proposals/dismiss", {
          method: "POST",
          body: { proposal_id: p.id },
        });
        p.status = "dismissed";
        syncBatchBarVisibility();
      },
      onUndo: async (p) => {
        const res = await api(`/api/advisor/proposals/${encodeURIComponent(p.id)}/undo`, {
          method: "POST",
        });
        if (res.proposal) Object.assign(p, res.proposal);
        else p.status = "undone";
        showToast(res.summary || res.detail || "Reverted proposal.", { tone: "warm" });
        await actions.refreshAll({ preserveTxScroll: true });
      },
    });
    attachProposalPreview(card, prop);
    cardById.set(prop.id, card);
    wrap.append(card);
  }

  if (msg.role === "assistant") {
    const footer = renderTurnFooter({
      text: cleanMarkdown,
      model: msg.context?.model || "",
      onCopy: async (txt) => {
        await copyText(txt);
        ariaNotify("Copied response to clipboard");
      },
      onRetry: isLatestAssistant && retryPrompt && !state.advisorStreaming
        ? () => sendAdvisorMessage(retryPrompt)
        : null,
    });
    wrap.append(footer);
  }

  return wrap;
}

export async function sendAdvisorMessage(text) {
  const clean = text.trim();
  if (!clean || state.advisorStreaming) return;
  controllers.advisorPaneCtrl?.setOpen(true);

  state.advisorStreaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  $("advisor-status").textContent = "Thinking...";

  const box = $("advisor-messages");
  if (!state.messages.length && box.querySelector(".chat-empty-state")) {
    box.replaceChildren();
  }
  box.append(buildMessageNode({ role: "user", content: clean }));

  const liveNode = document.createElement("div");
  liveNode.className = "chat-msg chat-msg-assistant";

  const stepsDetails = document.createElement("details");
  stepsDetails.className = "tb-tool-trace";
  stepsDetails.open = true;
  stepsDetails.hidden = true;
  const stepsSummary = document.createElement("summary");
  stepsSummary.textContent = "Running workspace tools...";
  const liveStepsBody = document.createElement("div");
  liveStepsBody.className = "tb-tool-body";
  stepsDetails.append(stepsSummary, liveStepsBody);

  const liveBody = document.createElement("div");
  liveBody.className = "chat-md";
  const livePending = document.createElement("div");

  liveNode.append(stepsDetails, liveBody, livePending);
  box.append(liveNode);

  const startedAt = performance.now();
  const activityHost = $("advisor-live-activity");
  let activityCtrl = renderLiveActivity(activityHost, { text: "Thinking...", startedAt, active: true });
  const scroller = initChatAutoScroll(box);
  scroller.scrollToBottom(true);

  const stepMap = new Map();
  let latestRawText = "";
  let backendProposalState = null;
  let proseStarted = false;
  let currentActivityText = "Thinking...";
  let renderTimer = null;

  const setActivityText = (nextText) => {
    if (nextText === currentActivityText) return;
    currentActivityText = nextText;
    activityCtrl = renderLiveActivity(activityHost, { text: currentActivityText, startedAt, active: true });
    $("advisor-status").textContent = currentActivityText;
  };

  const renderLiveBubble = () => {
    const sanitized = sanitizeStreamingProposals(latestRawText, "spending-proposal", { isFinal: false });
    if (sanitized.text) {
      if (!proseStarted) {
        proseStarted = true;
        stepsDetails.open = false;
      }
      renderMarkdown(liveBody, sanitized.text);
    }

    const mergedBuilding = Boolean(sanitized.buildingProposal || backendProposalState?.building);
    const mergedCount = Math.max(sanitized.pendingCount || 0, Number(backendProposalState?.count || 0));
    const mergedTitles = sanitized.titles.length
      ? sanitized.titles
      : (backendProposalState?.titles || []);

    syncPendingProposalPlaceholder(livePending, {
      buildingProposal: mergedBuilding || mergedCount > 0,
      pendingCount: mergedCount,
      titles: mergedTitles,
    });

    if (mergedBuilding || mergedCount > 0) {
      setActivityText(
        mergedCount > 1
          ? `Drafting ${mergedCount} 1-click proposals...`
          : "Drafting 1-click proposal...",
      );
    }
    scroller.scrollToBottom();
  };

  const scheduleRender = () => {
    if (renderTimer !== null) return;
    renderTimer = window.setTimeout(() => {
      renderTimer = null;
      renderLiveBubble();
    }, 65);
  };

  const upsertStep = (step) => {
    const key = step.index !== undefined && step.index !== null
      ? `idx:${step.index}`
      : `${step.tool}:${step.detail || ""}`;
    const label = step.detail ? `${step.tool}: ${step.detail.slice(0, 60)}` : (step.tool || "tool");
    stepMap.set(key, step.state === "DONE" ? `${label} (done)` : label);
    liveStepsBody.textContent = Array.from(stepMap.values()).join("\n");
    stepsDetails.hidden = false;
    stepsSummary.textContent = `Running workspace tools (${stepMap.size})`;
  };

  let finishedCleanly = false;
  let shouldReloadThread = false;
  const appendErrorRetry = () => {
    if (liveNode.querySelector(".chat-msg-actions")) return;
    liveNode.append(renderTurnFooter({ text: "", onRetry: () => sendAdvisorMessage(clean) }));
  };

  try {
    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      credentials: "same-origin",
      headers: tzHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        message: clean,
        thread_id: state.activeThreadId,
        scope: state.scope,
        timeframe: state.timeframe,
        year: state.year,
        month: state.month,
        context: { active_tab: state.activeTab },
      }),
    });
    if (!resp.ok) throw new Error(`Advisor error (${resp.status})`);

    await readSSEStream(resp, (evType, payload) => {
      if (!payload || typeof payload !== "object") return;
      if (evType === "meta") {
        if (payload.thread_id) state.activeThreadId = payload.thread_id;
        if (payload.model && $("advisor-subhead")) {
          $("advisor-subhead").textContent = `${payload.model} · Spending + Portfolio context`;
        }
      } else if (evType === "step" && (payload.step || payload.tool)) {
        const stepObj = payload.step || payload;
        upsertStep(stepObj);
        if (!proseStarted) {
          setActivityText(friendlyToolLabel(stepObj));
        }
        scroller.scrollToBottom();
      } else if (evType === "proposal_building") {
        backendProposalState = payload;
        scheduleRender();
      } else if (evType === "delta" && typeof payload.content === "string") {
        latestRawText = payload.content;
        if (!backendProposalState?.building) {
          setActivityText("Writing response...");
        }
        scheduleRender();
      } else if (evType === "error") {
        if (renderTimer !== null) {
          window.clearTimeout(renderTimer);
          renderTimer = null;
        }
        syncPendingProposalPlaceholder(livePending, { buildingProposal: false });
        liveBody.className = "text-danger";
        liveBody.textContent = payload.error || payload.message || "Advisor error";
        appendErrorRetry();
        finishedCleanly = true;
      } else if (evType === "done") {
        if (renderTimer !== null) {
          window.clearTimeout(renderTimer);
          renderTimer = null;
        }
        stepsDetails.open = false;
        finishedCleanly = true;
        shouldReloadThread = true;
      }
    });

    if (shouldReloadThread) {
      await loadAdvisorThread(state.activeThreadId);
    }
    if (!finishedCleanly) {
      renderLiveBubble();
    }
  } catch (err) {
    syncPendingProposalPlaceholder(livePending, { buildingProposal: false });
    liveBody.className = "text-danger";
    liveBody.textContent = err.message;
    appendErrorRetry();
  } finally {
    if (renderTimer !== null) window.clearTimeout(renderTimer);
    activityCtrl?.stop?.();
    renderLiveActivity(activityHost, { active: false });
    scroller.destroy();
    state.advisorStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    $("advisor-status").textContent = "Ready";
  }
}

export function openAdvisorWithPrefill(promptText) {
  controllers.advisorPaneCtrl?.setOpen(true);
  const input = $("advisor-input");
  if (!input) return;
  input.value = promptText;
  input.dispatchEvent(new Event("input", { bubbles: true }));
  if (focusIfFinePointer(input)) {
    const len = input.value.length;
    input.setSelectionRange(len, len);
  }
}

export function wireAdvisorEvents() {
  // Advisor split-pane controls (toggle, close & shortcuts handled by initAdvisorDrawer)
  $("chat-reset-btn").addEventListener("click", async () => {
    const res = await api("/api/chat/reset", { method: "POST" });
    state.activeThreadId = res.thread.id;
    state.threads = res.threads || [];
    state.messages = [];
    renderAdvisorSidebar();
  });
  $("chat-thread-select").addEventListener("change", (e) => loadAdvisorThread(e.target.value));
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Delete advisor thread?",
      body: "Remove this saved conversation and its pending proposals?",
      confirmLabel: "Delete Thread",
      danger: true,
    });
    if (!ok) return;
    const res = await api(`/api/chat/threads/${state.activeThreadId}`, { method: "DELETE" });
    state.activeThreadId = res.thread.id;
    state.threads = res.threads || [];
    state.messages = res.messages || [];
    renderAdvisorSidebar();
  });
  $("chat-cancel-btn").addEventListener("click", async () => {
    await api("/api/chat/cancel", { method: "POST" });
    showToast("Cancelled advisor turn.");
  });

  const advisorComposer = initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onSubmit: (rawText) => {
      const input = $("advisor-input");
      if (!rawText.trim()) return;
      input.value = "";
      advisorComposer.resize();
      sendAdvisorMessage(rawText);
    },
    onTablePaste: (mdTable) => {
      const ta = $("advisor-input");
      const start = ta.selectionStart ?? ta.value.length;
      const end = ta.selectionEnd ?? start;
      const prefix = start > 0 && !ta.value.slice(0, start).endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${mdTable}\n`;
      ta.value = ta.value.slice(0, start) + insert + ta.value.slice(end);
      const pos = start + insert.length;
      ta.setSelectionRange(pos, pos);
      ta.dispatchEvent(new Event("input", { bubbles: true }));
      showToast("Formatted pasted table as Markdown.", { tone: "ok" });
    },
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-quick-prompt]")).forEach((btn) => {
    btn.addEventListener("click", () => sendAdvisorMessage(btn.dataset.quickPrompt));
  });
}
