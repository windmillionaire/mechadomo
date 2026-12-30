/* AI Advisor split-pane drawer, SSE streaming, thread history, attachments, and 1-click proposals. */

import {
  ariaNotify,
  copyText,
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
  tbIcon,
} from "toolbox-ui";
import { fmtUsd } from "../charts.js";
import { api, tzHeaders } from "./api.js";
import {
  $,
  confirmAction,
  el,
  formatProposalTypeLabel,
  makeUiIcon,
  showToast,
} from "./dom.js";
import { actions, state } from "./state.js";

let advisorDrawerCtrl = null;
let _advisorThreadInFlight = null;

export function setAdvisorOpen(open, opts) {
  advisorDrawerCtrl?.setOpen(open, opts);
}

export function openAdvisorWithPrompt(promptText) {
  setAdvisorOpen(true);
  const input = $("advisor-input");
  if (!input) return;
  input.value = String(promptText || "");
  input.dispatchEvent(new Event("input", { bubbles: true }));
  if (focusIfFinePointer(input)) {
    try {
      input.setSelectionRange(input.value.length, input.value.length);
    } catch {
      /* ignore */
    }
  }
}

export function wireAdvisorSplitPane(appPrefix) {
  const resizerCtrl = initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: `${appPrefix}.advisorWidthPx`,
    minPx: 340,
    maxRatio: 0.72,
    minMainPx: 360,
  });
  advisorDrawerCtrl = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: `${appPrefix}.advisorOpen`,
    breakpointPx: 960,
    onOpen: () => {
      state.advisorOpen = true;
    },
    onClose: () => {
      state.advisorOpen = false;
    },
  });
  state.advisorOpen = advisorDrawerCtrl.isOpen();
  return {
    resizerCtrl,
    setAdvisorOpen: (open, opts) => advisorDrawerCtrl.setOpen(open, opts),
  };
}

export function wireAdvisorSidebar() {
  wireAdvisorSplitPane("portfolio");
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-quick-prompt]")).forEach((btn) => {
    btn.addEventListener("click", () => {
      $("advisor-input").value = btn.dataset.quickPrompt;
      $("advisor-form").requestSubmit();
    });
  });

  $("chat-reset-btn").addEventListener("click", async () => {
    const data = await api("/api/chat/reset", { method: "POST" });
    state.activeThreadId = data.thread?.id || "";
    state.chatThreads = data.threads || [];
    state.chatMessages = [];
    state.chatAttachments = [];
    renderThreadSelector();
    renderAdvisorAttachments();
    renderChatMessages();
    showToast("Started fresh thread (previous threads remain saved in the dropdown).");
  });

  $("chat-thread-select").addEventListener("change", async () => {
    const tid = $("chat-thread-select").value;
    if (!tid || tid === state.activeThreadId) return;
    await loadChatThread(tid);
  });

  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    const ok = await confirmAction({
      title: "Delete this advisor thread?",
      body: "All messages and proposal cards in this thread will be removed permanently.",
      confirmLabel: "Delete Thread",
      danger: true,
    });
    if (!ok) return;
    try {
      const data = await api(`/api/chat/threads/${state.activeThreadId}`, { method: "DELETE" });
      state.activeThreadId = data.thread?.id || "";
      state.chatThreads = data.threads || [];
      state.chatMessages = data.messages || [];
      renderThreadSelector();
      renderChatMessages();
      showToast("Deleted thread.");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("chat-cancel-btn").addEventListener("click", async () => {
    await api("/api/chat/cancel", { method: "POST" });
    showToast("Cancelled running advisor turn.");
  });

  const advisorFileIn = $("advisor-file-input");
  $("chat-attach-btn").addEventListener("click", () => advisorFileIn.click());
  advisorFileIn.addEventListener("change", async () => {
    const files = Array.from(advisorFileIn.files || []);
    advisorFileIn.value = "";
    if (files.length) await uploadAdvisorFiles(files);
  });

  const advisorInput = $("advisor-input");
  const composerCtrl = initChatComposer({
    textarea: advisorInput,
    form: $("advisor-form"),
    onSubmit: async () => {
      if (state.chatStreaming) return;
      let message = advisorInput.value.trim();
      if (!message && state.chatAttachments.length > 0) {
        message = "Please read the attached image/notes and propose 1-click target bucket and Investment Policy updates to match my plan.";
      }
      if (!message) return;
      advisorInput.value = "";
      composerCtrl.resize();
      await sendAdvisorMessage(message);
    },
    onTablePaste: (mdTable) => {
      const start = advisorInput.selectionStart ?? advisorInput.value.length;
      const end = advisorInput.selectionEnd ?? advisorInput.value.length;
      const prefix = start > 0 && !advisorInput.value.slice(0, start).endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${mdTable}\n`;
      advisorInput.value = advisorInput.value.slice(0, start) + insert + advisorInput.value.slice(end);
      const pos = start + insert.length;
      advisorInput.setSelectionRange(pos, pos);
      composerCtrl.resize();
      showToast("Formatted pasted table cleanly for AI Advisor.");
    },
    onPasteFiles: async (rawFiles) => {
      const namedFiles = rawFiles.map((f) => {
        if (f.name && f.name !== "image.png") return f;
        const ext = (f.type || "").split("/")[1] || "png";
        return new File([f], `pasted_note_${Date.now()}.${ext}`, { type: f.type || "image/png" });
      });
      if (namedFiles.length) await uploadAdvisorFiles(namedFiles);
    },
  });

  // Allow dragging images/notes directly onto the AI Advisor pane
  const advisorPane = $("advisor-pane");
  advisorPane.addEventListener("dragover", (e) => {
    if (e.dataTransfer?.types?.includes("Files")) {
      e.preventDefault();
      advisorPane.style.outline = "2px dashed var(--accent)";
    }
  });
  advisorPane.addEventListener("dragleave", () => {
    advisorPane.style.outline = "";
  });
  advisorPane.addEventListener("drop", async (e) => {
    advisorPane.style.outline = "";
    const files = Array.from(e.dataTransfer?.files || []);
    if (files.length) {
      e.preventDefault();
      await uploadAdvisorFiles(files);
    }
  });
}

async function uploadAdvisorFiles(files) {
  for (const file of files) {
    const form = new FormData();
    form.append("file", file);
    $("advisor-status").textContent = `Uploading ${file.name}...`;
    try {
      const data = await api("/api/chat/attachments", { method: "POST", body: form });
      if (data.attachment) {
        state.chatAttachments.push(data.attachment);
        renderAdvisorAttachments();
      }
    } catch (err) {
      showToast(err.message, true);
    }
  }
  $("advisor-status").textContent = "Ready";
}

function renderAdvisorAttachments() {
  const wrap = $("advisor-attachments");
  wrap.replaceChildren();
  if (!state.chatAttachments.length) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;
  state.chatAttachments.forEach((att, idx) => {
    wrap.append(
      el(
        "span",
        { className: "attach-chip" },
        tbIcon("upload", "sm"),
        el("span", { textContent: att.filename }),
        el(
          "button",
          {
            type: "button",
            className: "btn-chip-close btn-icon-danger",
            "aria-label": `Remove ${att.filename}`,
            onClick: () => {
              state.chatAttachments.splice(idx, 1);
              renderAdvisorAttachments();
            },
          },
          makeUiIcon("close", "ui-icon-sm"),
        ),
      ),
    );
  });
}

function renderThreadSelector() {
  const sel = $("chat-thread-select");
  if (!sel) return;
  sel.replaceChildren();
  const threads = state.chatThreads || [];
  for (const t of threads) {
    const dt = (t.updated_at || t.created_at || "").slice(0, 10);
    const cnt = t.message_count ?? 0;
    const title = t.display_title || t.title || "Thread";
    sel.append(el("option", { value: t.id, textContent: `${dt} · ${title} (${cnt})` }));
  }
  if (state.activeThreadId) sel.value = state.activeThreadId;
  const delBtn = $("chat-delete-thread-btn");
  if (delBtn) delBtn.hidden = threads.length <= 1;
}

function updateAdvisorModelSubtitle(modelName) {
  const sub = $("advisor-model-subtitle");
  if (!sub) return;
  sub.textContent = modelName ? `Sandboxed agy · ${modelName}` : "Sandboxed agy · Live context";
}

export async function loadChatThread(threadId = "", { preserveScroll = false } = {}) {
  const targetId = threadId || state.activeThreadId;
  if (_advisorThreadInFlight && _advisorThreadInFlight.targetId === targetId) {
    return _advisorThreadInFlight.promise;
  }
  const qs = targetId ? `?thread_id=${encodeURIComponent(targetId)}` : "";
  const promise = (async () => {
    const data = await api(`/api/chat/thread${qs}`);
    state.activeThreadId = data.thread?.id || "";
    state.chatThreads = data.threads || [];
    state.chatMessages = data.messages || [];
    if (data.default_model) {
      state.defaultModel = data.default_model;
      updateAdvisorModelSubtitle(state.defaultModel);
    }
    renderThreadSelector();
    renderChatMessages({ preserveScroll });
  })().finally(() => {
    if (_advisorThreadInFlight?.promise === promise) {
      _advisorThreadInFlight = null;
    }
  });
  _advisorThreadInFlight = { targetId, promise };
  return promise;
}

function friendlyToolStep(st) {
  const tool = String(st?.tool || "tool");
  const labelMap = {
    read_file: "Reading file",
    run_command: "Running calculation",
    bash: "Running calculation",
    shell: "Running calculation",
    search_web: "Searching web",
    list_dir: "Inspecting workspace",
    find_by_name: "Finding files",
    grep_search: "Searching files",
    write_file: "Writing scratch file",
    edit_file: "Editing scratch file",
  };
  const label = labelMap[tool] || tool;
  const rawDetail = String(st?.detail || "").replace(/\s+/g, " ").trim();
  if (!rawDetail) return label;
  const shortDetail = rawDetail.length > 72 ? `${rawDetail.slice(0, 69)}...` : rawDetail;
  return `${label}: ${shortDetail}`;
}

function parseUserMessageAttachments(rawContent) {
  const text = String(rawContent || "");
  const m = text.match(/\r?\n\r?\n_?\(Attached:\s*([^)]+)\)_?\s*$/);
  if (!m) {
    return { body: text, attachments: [] };
  }
  const body = text.slice(0, m.index).trimEnd();
  const attachments = m[1]
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  return { body, attachments };
}

function buildUserMessageEl(rawContent) {
  const { body, attachments } = parseUserMessageAttachments(rawContent);
  const msgEl = el("div", { className: "chat-msg chat-msg-user" });
  if (body) {
    msgEl.append(el("div", { style: { whiteSpace: "pre-wrap", overflowX: "auto" }, textContent: body }));
  }
  if (attachments.length) {
    msgEl.append(
      el(
        "div",
        { className: "chat-user-attachments" },
        attachments.map((name) => el("span", { className: "attach-chip" }, tbIcon("upload", "sm"), el("span", { textContent: name }))),
      ),
    );
  }
  return msgEl;
}

function renderProposalPayloadPreview(prop) {
  const p = prop.payload || {};
  const ptype = prop.action || prop.proposal_type;
  const rows = [];

  if (ptype === "update_targets" && Array.isArray(p.buckets)) {
    for (const b of p.buckets) {
      const parentTag = b.parent_slug ? ` ↳ ${b.parent_slug}` : "";
      const flyerTag = b.is_flyer_sleeve ? " [Flyer]" : "";
      rows.push([`${b.name || b.slug}${parentTag}${flyerTag}`, `${Number(b.target_pct || 0).toFixed(1)}%`]);
    }
  } else if (ptype === "update_policy") {
    const labelMap = {
      review_cadence: "Review Cadence",
      drift_abs_threshold_pct: "Abs Drift Band",
      drift_rel_threshold_pct: "Rel Drift Band",
      max_flyer_sleeve_pct: "Max Flyer Sleeve",
      max_single_stock_pct: "Max Single Stock",
      max_sector_pct: "Max Sector",
      default_ltcg_rate_pct: "LTCG Rate",
      default_stcg_rate_pct: "STCG Rate",
      min_trade_usd: "Min Trade",
      legacy_handling_mode: "Legacy Mode",
      whatif_basis: "What-If Basis",
      current_age: "Age",
      annual_spending_usd: "Annual Spending",
      other_annual_income_usd: "Other Income",
      ips_notes: "IPS Notes",
    };
    for (const [k, v] of Object.entries(p)) {
      if (k === "outside_assets" && Array.isArray(v)) {
        rows.push(["Outside Assets", `${v.length} item(s): ${v.map((a) => a.name).filter(Boolean).join(", ")}`]);
      } else if (v !== undefined && v !== null) {
        const display =
          k.endsWith("_pct")
            ? `${v}%`
            : k.endsWith("_usd")
              ? fmtUsd(v)
              : String(v).length > 80
                ? `${String(v).slice(0, 77)}…`
                : String(v);
        rows.push([labelMap[k] || k, display]);
      }
    }
  } else if (ptype === "classify_holding") {
    rows.push(["Security", `${p.symbol_key || ""} (${p.asset_kind || "etf"})`]);
    if (p.sector) rows.push(["Sector", p.sector]);
    if (Array.isArray(p.splits)) {
      rows.push(["Splits", p.splits.map((s) => `${s.bucket_slug || s.bucket_id} ${s.weight_pct}%`).join(" / ")]);
    }
  } else if (ptype === "create_whatif") {
    rows.push(["Ticker", String(p.ticker || "").toUpperCase()]);
    rows.push(["Size", `${p.sizing_value ?? ""} (${p.sizing_mode || "pct_portfolio"})`]);
    if (p.funding_source) rows.push(["Funding", p.funding_source]);
  } else if (ptype === "add_rebalance_action") {
    rows.push(["Trade", `${String(p.action || "buy").toUpperCase()} ${String(p.ticker || "").toUpperCase()}`]);
    rows.push(["Amount", fmtUsd(p.amount_usd)]);
    if (p.account_name || p.account_id) rows.push(["Account", p.account_name || p.account_id]);
    if (p.bucket_name) rows.push(["Bucket", p.bucket_name]);
  } else if (ptype === "update_rebalance_action") {
    rows.push(["Action ID", String(p.action_id || "")]);
    if (p.ticker) rows.push(["Ticker", String(p.ticker).toUpperCase()]);
    if (p.amount_usd != null) rows.push(["Amount", fmtUsd(p.amount_usd)]);
    if (p.action) rows.push(["Action", String(p.action).toUpperCase()]);
    if (p.is_completed != null) rows.push(["Completed", p.is_completed ? "Yes" : "No"]);
  } else if (ptype === "remove_rebalance_action") {
    const ids = [...(p.action_id ? [p.action_id] : []), ...(Array.isArray(p.action_ids) ? p.action_ids : [])];
    rows.push(["Remove Checklist Item(s)", ids.join(", ") || "1 item"]);
  }

  const wrap = el("div", { style: { display: "flex", flexDirection: "column", gap: "0.35rem" } });
  if (rows.length) {
    wrap.append(
      el(
        "div",
        { className: "proposal-preview" },
        rows.map(([k, v]) =>
          el(
            "div",
            { className: "proposal-preview-row" },
            el("span", { className: "muted", textContent: k }),
            el("strong", { className: "num", textContent: v }),
          ),
        ),
      ),
    );
  }
  wrap.append(
    el(
      "details",
      { className: "proposal-raw-details" },
      el("summary", { textContent: "Inspect full payload" }),
      el("pre", {}, el("code", { textContent: JSON.stringify(p, null, 2) })),
    ),
  );
  return wrap;
}

async function refreshAfterProposalMutation() {
  await Promise.all([
    actions.refreshOverview(),
    actions.refreshRebalancePlans(),
    actions.refreshWhatIfScenarios(),
  ]);
}

function buildPortfolioProposalCard(prop) {
  const normalized = {
    ...prop,
    action: prop.action || prop.proposal_type,
    actionLabel: formatProposalTypeLabel(prop.action || prop.proposal_type),
  };

  const attachPreview = (card) => {
    if (!card || card.dataset.state === "building" || card.dataset.state === "malformed") return;
    if (card.querySelector(".proposal-preview, .proposal-raw-details")) return;
    const anchor = card.querySelector(".tb-proposal-actions, .tb-proposal-undo-bar") || card.lastElementChild;
    const preview = renderProposalPayloadPreview(normalized);
    if (anchor && anchor !== card.firstElementChild) {
      card.insertBefore(preview, anchor);
    } else {
      card.append(preview);
    }
  };

  const card = renderProposalCard(normalized, {
    undoWindowMs: 10000,
    onApply: async () => {
      const data = await api(`/api/chat/proposals/${prop.id}/apply`, { method: "POST" });
      if (data?.proposal) {
        Object.assign(prop, data.proposal);
        Object.assign(normalized, data.proposal);
      }
      await refreshAfterProposalMutation();
      showToast(data?.summary || `Applied: ${prop.title}`, { tone: "ok" });
      queueMicrotask(() => attachPreview(card));
    },
    onDismiss: async () => {
      const data = await api(`/api/chat/proposals/${prop.id}/dismiss`, { method: "POST" });
      if (data?.proposal) {
        Object.assign(prop, data.proposal);
        Object.assign(normalized, data.proposal);
      }
      queueMicrotask(() => attachPreview(card));
    },
    onUndo: async () => {
      const data = await api(`/api/chat/proposals/${prop.id}/undo`, { method: "POST" });
      if (data?.proposal) {
        Object.assign(prop, data.proposal);
        Object.assign(normalized, data.proposal);
      }
      await refreshAfterProposalMutation();
      showToast(data?.summary || `Undid: ${prop.title}`, { tone: "warm" });
      queueMicrotask(() => attachPreview(card));
    },
  });
  attachPreview(card);
  return card;
}

export function renderChatMessages({ preserveScroll = false } = {}) {
  const box = $("advisor-messages");
  const prevTop = box.scrollTop;
  box.replaceChildren();
  if (!state.chatMessages.length) {
    box.append(
      el(
        "div",
        { className: "chat-msg chat-msg-assistant" },
        el("strong", { textContent: "Portfolio Advisor Ready" }),
        el("p", {
          className: "muted",
          textContent:
            "Ask me to explain your drift, formalize your existing target plan into buckets & IPS guardrails, research a weird 401(k) ticker, or critique your active What-If flyer.",
        }),
      ),
    );
    return;
  }

  let lastAssistantIdx = -1;
  state.chatMessages.forEach((msg, i) => {
    if (msg.role === "assistant") lastAssistantIdx = i;
  });

  state.chatMessages.forEach((m, msgIdx) => {
    if (m.role === "user") {
      box.append(buildUserMessageEl(m.content));
      return;
    }

    const msgEl = el("div", { className: "chat-msg chat-msg-assistant" });
    const steps = m.steps || [];
    const parsed = sanitizeStreamingProposals(m.content, "portfolio-proposal", { isFinal: true });

    if (steps.length > 0) {
      const det = el(
        "details",
        { className: "tb-tool-trace" },
        el("summary", { textContent: `Verified with ${steps.length} tool step${steps.length === 1 ? "" : "s"}` }),
        el(
          "div",
          { className: "tb-tool-body" },
          steps.map((st) => el("div", { textContent: `• ${friendlyToolStep(st)}` })),
        ),
      );
      msgEl.append(det);
    }

    const mdWrap = el("div", { className: "chat-md" });
    renderMarkdown(mdWrap, parsed.text);
    msgEl.append(mdWrap);

    for (const rawBlock of parsed.malformedBlocks || []) {
      msgEl.append(
        renderProposalCard({
          state: "malformed",
          title: "Unparsed proposal block (click to inspect)",
          malformedRaw: rawBlock,
        }),
      );
    }

    const proposals = m.proposals || [];
    const pendingProps = proposals.filter((p) => p.status === "pending");
    if (pendingProps.length >= 2) {
      const batchBar = renderProposalBatchBar(pendingProps.length, {
        onApplyAll: async () => {
          batchBar.querySelectorAll("button").forEach((b) => {
            b.disabled = true;
          });
          try {
            const res = await api("/api/chat/proposals/batch-apply", {
              method: "POST",
              body: { proposal_ids: pendingProps.map((p) => p.id) },
            });
            const appliedCount = (res.applied || []).length;
            await Promise.all([refreshAfterProposalMutation(), loadChatThread("", { preserveScroll: true })]);
            showToast(`Applied ${appliedCount} proposal(s).`, { tone: "ok" });
          } catch (err) {
            showToast(err.message, true);
            await Promise.all([refreshAfterProposalMutation(), loadChatThread("", { preserveScroll: true })]);
          }
        },
        onDismissAll: async () => {
          batchBar.querySelectorAll("button").forEach((b) => {
            b.disabled = true;
          });
          try {
            await api("/api/chat/proposals/dismiss", {
              method: "POST",
              body: { proposal_ids: pendingProps.map((p) => p.id) },
            });
            await loadChatThread("", { preserveScroll: true });
            showToast(`Dismissed ${pendingProps.length} proposal(s).`);
          } catch (err) {
            showToast(err.message, true);
            await loadChatThread("", { preserveScroll: true });
          }
        },
      });
      msgEl.append(batchBar);
    }

    for (const prop of proposals) {
      msgEl.append(buildPortfolioProposalCard(prop));
    }

    const canRetry = msgIdx === lastAssistantIdx || Boolean(m.isError);
    let prevUserText = "";
    if (canRetry) {
      prevUserText = m.retryMessage || "";
      if (!prevUserText) {
        for (let j = msgIdx - 1; j >= 0; j -= 1) {
          if (state.chatMessages[j].role === "user") {
            prevUserText = parseUserMessageAttachments(state.chatMessages[j].content).body;
            break;
          }
        }
      }
    }

    const modelLabel = m.context?.model || state.defaultModel;
    msgEl.append(
      renderTurnFooter({
        text: parsed.text || "",
        model: modelLabel,
        onCopy: async (txt) => {
          const ok = await copyText(txt);
          if (ok) ariaNotify("Copied response to clipboard");
          else showToast("Unable to copy to clipboard.", true);
        },
        onRetry: prevUserText
          ? () => {
              if (!state.chatStreaming) sendAdvisorMessage(prevUserText);
            }
          : null,
      }),
    );

    box.append(msgEl);
  });
  box.scrollTop = preserveScroll ? prevTop : box.scrollHeight;
}

export async function sendAdvisorMessage(message) {
  state.chatStreaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  $("advisor-status").textContent = "Thinking in sandboxed agy...";

  const pendingAttachments = [...state.chatAttachments];
  state.chatAttachments = [];
  renderAdvisorAttachments();

  const userDisplay = pendingAttachments.length
    ? `${message}\n\n_(Attached: ${pendingAttachments.map((a) => a.filename).join(", ")})_`
    : message;

  const box = $("advisor-messages");
  if (!state.chatMessages.length) {
    box.replaceChildren();
  }

  state.chatMessages.push({ role: "user", content: userDisplay, steps: [], proposals: [] });
  box.append(buildUserMessageEl(userDisplay));

  const liveMsg = {
    role: "assistant",
    content: "",
    steps: [],
    proposals: [],
    streaming: true,
    serverProposalEvent: null,
  };
  state.chatMessages.push(liveMsg);

  const startedAt = performance.now();
  const activityHost = el("div", { className: "chat-live-activity" });
  const stepsSummaryEl = el("summary");
  const stepsBodyEl = el("div", { className: "tb-tool-body" });
  const stepsDetailsEl = el("details", { className: "tb-tool-trace", hidden: true }, stepsSummaryEl, stepsBodyEl);
  const mdWrapEl = el("div", { className: "chat-md", hidden: true });
  const pendingWrapEl = el("div");
  const liveBubbleEl = el(
    "div",
    { className: "chat-msg chat-msg-assistant" },
    activityHost,
    stepsDetailsEl,
    mdWrapEl,
    pendingWrapEl,
  );
  box.append(liveBubbleEl);

  const scrollCtrl = initChatAutoScroll(box);
  scrollCtrl.scrollToBottom(true);

  let renderedStepCount = 0;
  let lastRenderedText = "";
  let lastStatusLabel = "";
  let userToggledSteps = false;
  let renderTimer = null;

  stepsSummaryEl.addEventListener("click", () => {
    userToggledSteps = true;
  });

  const liveActivityCtrl = renderLiveActivity(activityHost, {
    text: "Thinking in sandboxed agy...",
    startedAt,
    active: true,
  });

  const renderLiveBubble = () => {
    const parsed = sanitizeStreamingProposals(liveMsg.content, "portfolio-proposal", { isFinal: false });
    const srvProp = liveMsg.serverProposalEvent;
    const isBuildingProposal = Boolean(
      parsed.buildingProposal || parsed.pendingCount > 0 || srvProp?.building || (srvProp?.titles || []).length > 0,
    );
    const pendingCount = Math.max(parsed.pendingCount || 0, Number(srvProp?.count || 0), (srvProp?.titles || []).length);
    const pendingTitles = Array.from(
      new Set([...(srvProp?.titles || []), ...(parsed.titles || [])].filter(Boolean)),
    );
    const hasProse = parsed.text.trim().length > 0;

    let statusLabel = "Thinking in sandboxed agy...";
    if (isBuildingProposal) {
      statusLabel = "Preparing 1-click Apply proposal...";
    } else if (hasProse) {
      statusLabel = "Writing response...";
    } else if (liveMsg.steps.length > 0) {
      statusLabel = friendlyToolStep(liveMsg.steps[liveMsg.steps.length - 1]);
    }

    if (statusLabel !== lastStatusLabel) {
      lastStatusLabel = statusLabel;
      renderLiveActivity(activityHost, { text: statusLabel, startedAt, active: true });
      $("advisor-status").textContent = isBuildingProposal
        ? "Building proposal..."
        : hasProse
          ? "Writing response..."
          : statusLabel;
    }

    if (liveMsg.steps.length > 0) {
      stepsDetailsEl.hidden = false;
      stepsSummaryEl.textContent = `Working (${liveMsg.steps.length} tool step${liveMsg.steps.length === 1 ? "" : "s"} so far)`;
      while (renderedStepCount < liveMsg.steps.length) {
        stepsBodyEl.append(el("div", { textContent: `• ${friendlyToolStep(liveMsg.steps[renderedStepCount])}` }));
        renderedStepCount += 1;
      }
      if (!userToggledSteps) {
        stepsDetailsEl.open = !hasProse;
      }
    }

    if (hasProse && parsed.text !== lastRenderedText) {
      mdWrapEl.hidden = false;
      renderMarkdown(mdWrapEl, parsed.text);
      lastRenderedText = parsed.text;
    }

    syncPendingProposalPlaceholder(pendingWrapEl, {
      buildingProposal: isBuildingProposal,
      pendingCount,
      titles: pendingTitles,
    });

    scrollCtrl.scrollToBottom();
  };

  const scheduleRender = () => {
    if (renderTimer !== null) return;
    renderTimer = window.setTimeout(() => {
      renderTimer = null;
      renderLiveBubble();
    }, 60);
  };

  const stopLive = () => {
    if (renderTimer !== null) {
      window.clearTimeout(renderTimer);
      renderTimer = null;
    }
    liveActivityCtrl.stop();
    renderLiveActivity(activityHost, { active: false });
  };

  try {
    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      credentials: "same-origin",
      headers: tzHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        message,
        thread_id: state.activeThreadId || "",
        pricing_mode: state.pricingMode,
        attachments: pendingAttachments,
        context: {
          active_tab: state.activeTab,
          selected_plan_id: state.selectedPlanId || "",
          whatif: state.whatifResult || null,
        },
      }),
    });
    if (!resp.ok || !resp.body) {
      throw new Error(`Advisor request failed (${resp.status})`);
    }
    let sawDone = false;
    let keepScroll = false;
    await readSSEStream(resp, (evName, payload) => {
      if (evName === "init" && payload?.model) {
        state.defaultModel = payload.model;
        updateAdvisorModelSubtitle(payload.model);
      } else if (evName === "delta" || evName === "text_delta") {
        liveMsg.content += payload?.text || "";
        scheduleRender();
      } else if (evName === "proposal_building") {
        liveMsg.serverProposalEvent = payload;
        scheduleRender();
      } else if (evName === "step" || evName === "tool_start" || evName === "tool_end") {
        liveMsg.steps.push(payload?.step || payload);
        scheduleRender();
      } else if (evName === "error") {
        liveMsg.errorMessage = payload?.error || payload?.message || "Advisor error";
        showToast(liveMsg.errorMessage, true);
      } else if (evName === "done") {
        sawDone = true;
        stopLive();
        keepScroll = !scrollCtrl.isFollowing();
        scrollCtrl.destroy();
        liveMsg.streaming = false;
      }
    });
    if (sawDone) {
      await loadChatThread(state.activeThreadId, { preserveScroll: keepScroll });
    } else {
      await loadChatThread();
      if (liveMsg.errorMessage) {
        state.chatMessages.push({
          role: "assistant",
          content: `**Turn failed:** ${liveMsg.errorMessage}`,
          steps: liveMsg.steps,
          proposals: [],
          isError: true,
          retryMessage: message,
          context: { model: state.defaultModel },
        });
        renderChatMessages();
      }
    }
  } catch (err) {
    showToast(err.message, true);
    await loadChatThread();
    state.chatMessages.push({
      role: "assistant",
      content: `**Turn failed:** ${err.message}`,
      steps: liveMsg.steps,
      proposals: [],
      isError: true,
      retryMessage: message,
      context: { model: state.defaultModel },
    });
    renderChatMessages();
  } finally {
    stopLive();
    scrollCtrl.destroy();
    liveMsg.streaming = false;
    state.chatStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    $("advisor-status").textContent = "Ready";
  }
}
