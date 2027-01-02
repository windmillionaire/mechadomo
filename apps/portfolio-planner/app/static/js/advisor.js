/* AI Portfolio Advisor split-pane adapter (D9 createAdvisorController + attachments). */

import {
  createAdvisorController,
  formatModelLabel,
  initAdvisorDrawer,
  initPaneResizer,
  renderMarkdown,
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

const DEFAULT_ATTACHMENT_PROMPT =
  "Please read the attached image/notes and propose 1-click target bucket and Investment Policy updates to match my plan.";

/** @type {import("toolbox-ui").AdvisorDrawerController | null} */
let advisorDrawerCtrl = null;
/** @type {import("toolbox-ui").AdvisorController | null} */
let advisorCtrl = null;

export function setAdvisorOpen(open, opts) {
  advisorDrawerCtrl?.setOpen(open, opts);
}

export function syncAdvisorQuickPrompts() {
  const btn = $("quick-prompt-whatif");
  if (!btn) return;
  if (state.whatifResult) {
    btn.hidden = false;
    btn.setAttribute(
      "data-quick-prompt",
      "Review my active What-If flyer scenario: is the sizing sensible, what am I overlooking, and should it go in Roth or Taxable?",
    );
    return;
  }
  if ((state.whatifScenarios || []).length > 0) {
    btn.hidden = false;
    btn.setAttribute(
      "data-quick-prompt",
      "Review my saved What-If flyer scenarios: compare their sizing, hidden ETF/sector overlap, and whether Roth or Taxable makes more sense.",
    );
    return;
  }
  btn.hidden = true;
}

export function openAdvisorWithPrompt(promptText) {
  if (advisorCtrl) {
    void advisorCtrl.openWithPrompt(String(promptText || ""), { autoSend: false, focus: true });
    return;
  }
  setAdvisorOpen(true);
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
    defaultOpen: false,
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

// ── Attachment Upload, Drag-and-Drop & Chip Adapter ──────────────────────────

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
  if (!wrap) return;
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

function wireAttachmentControls() {
  const advisorFileIn = $("advisor-file-input");
  $("chat-attach-btn")?.addEventListener("click", () => advisorFileIn?.click());
  advisorFileIn?.addEventListener("change", async () => {
    const files = Array.from(advisorFileIn.files || []);
    advisorFileIn.value = "";
    if (files.length) await uploadAdvisorFiles(files);
  });

  // Allow submitting with attachments even when the textarea is empty
  const advisorInput = $("advisor-input");
  const advisorForm = $("advisor-form");
  const ensureAttachmentPrompt = () => {
    if (advisorInput && !advisorInput.value.trim() && state.chatAttachments.length > 0) {
      advisorInput.value = DEFAULT_ATTACHMENT_PROMPT;
    }
  };
  advisorForm?.addEventListener("submit", ensureAttachmentPrompt);
  advisorInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
      ensureAttachmentPrompt();
    }
  });

  // Drag-and-drop images/notes directly onto the AI Advisor pane
  const advisorPane = $("advisor-pane");
  advisorPane?.addEventListener("dragover", (e) => {
    if (e.dataTransfer?.types?.includes("Files")) {
      e.preventDefault();
      advisorPane.style.outline = "2px dashed var(--accent)";
    }
  });
  advisorPane?.addEventListener("dragleave", () => {
    advisorPane.style.outline = "";
  });
  advisorPane?.addEventListener("drop", async (e) => {
    advisorPane.style.outline = "";
    const files = Array.from(e.dataTransfer?.files || []);
    if (files.length) {
      e.preventDefault();
      await uploadAdvisorFiles(files);
    }
  });
}

// ── Domain Formatters & Proposal Previews ────────────────────────────────────

function updateAdvisorModelSubtitle(modelName) {
  const sub = $("advisor-model-subtitle");
  if (!sub) return;
  const label = modelName ? formatModelLabel(modelName) : "";
  sub.textContent = label ? `Live context · ${label}` : "Live portfolio context";
}

/** @param {import("toolbox-ui").ToolTraceStep} st */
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

/**
 * @param {string} rawContent
 * @param {string[]} [extraAttachments=[]]
 */
function buildUserMessageEl(rawContent, extraAttachments = []) {
  const parsed = parseUserMessageAttachments(rawContent);
  const attachments = parsed.attachments.length ? parsed.attachments : extraAttachments;
  const msgEl = el("div", { className: "chat-msg chat-msg-user" });
  if (parsed.body) {
    msgEl.append(el("div", { style: { whiteSpace: "pre-wrap", overflowX: "auto" }, textContent: parsed.body }));
  }
  if (attachments.length) {
    msgEl.append(
      el(
        "div",
        { className: "chat-user-attachments" },
        attachments.map((name) =>
          el("span", { className: "attach-chip" }, tbIcon("upload", "sm"), el("span", { textContent: name })),
        ),
      ),
    );
  }
  return msgEl;
}

/** @param {import("toolbox-ui").ProposalEnvelope} prop */
function renderProposalPayloadPreview(prop) {
  const p = prop.payload || {};
  const ptype = prop.action || prop.proposal_type;
  /** @type {Array<[string, string]>} */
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
    if (p.expense_ratio_pct != null) rows.push(["Expense Ratio", `${Number(p.expense_ratio_pct).toFixed(2)}%`]);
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

function ensureAdvisorCtrl() {
  if (advisorCtrl) return advisorCtrl;
  const advisorInput = $("advisor-input");
  advisorCtrl = createAdvisorController({
    messagesEl: $("advisor-messages"),
    formEl: $("advisor-form"),
    inputEl: advisorInput,
    sendBtn: $("chat-send-btn"),
    stopBtn: $("chat-cancel-btn"),
    statusEl: $("advisor-status"),
    threadSelectEl: $("chat-thread-select"),
    threadBarEl: /** @type {HTMLElement | null} */ (document.querySelector(".advisor-thread-bar")),
    newThreadBtn: $("chat-reset-btn"),
    deleteThreadBtn: $("chat-delete-thread-btn"),
    starterPromptsEl: $("advisor-prompts"),
    drawerCtrl: advisorDrawerCtrl,
    fenceTag: "portfolio-proposal",
    useThreads: true,
    defaultThreadTitle: "Portfolio Advisor",
    hideThreadBarWhenSingle: false,
    streamUrl: "/api/advisor/stream",
    cancelUrl: "/api/advisor/cancel",
    threadsUrl: "/api/advisor/threads",
    getThreadMessagesUrl: (tid) => `/api/advisor/threads/${encodeURIComponent(tid)}/messages`,
    applyProposalUrl: "/api/advisor/proposals/apply",
    batchApplyUrl: "/api/advisor/proposals/batch-apply",
    dismissUrl: "/api/advisor/proposals/dismiss",
    undoProposalUrl: "/api/advisor/proposals/undo",
    getHeaders: () => tzHeaders(),
    getApplyBody: (p) => ({
      ...(p?.id ? { proposal_id: p.id, proposal: p } : { proposal: p }),
      selected_plan_id: state.selectedPlanId || "",
      pricing_mode: state.pricingMode || "statement",
    }),
    getBatchApplyBody: (pendingProps) => {
      const ids = pendingProps.map((p) => p.id).filter(Boolean);
      return {
        proposal_ids: ids,
        proposals: ids.length ? [] : pendingProps,
        selected_plan_id: state.selectedPlanId || "",
        pricing_mode: state.pricingMode || "statement",
      };
    },
    getCreateThreadBody: () => {
      state.chatAttachments = [];
      renderAdvisorAttachments();
      return { title: "New Thread" };
    },
    formatThreadOption: (t) => {
      const dt = (t.updated_at || t.created_at || "").slice(0, 10);
      const cnt = t.message_count ?? 0;
      const title = t.display_title || t.title || "Thread";
      return `${dt} · ${title} (${cnt})`;
    },
    confirmDeleteThread: () =>
      confirmAction({
        title: "Delete this advisor thread?",
        body: "All messages and proposal cards in this thread will be removed permanently.",
        confirmLabel: "Delete Thread",
        danger: true,
      }),
    onThreadsChanged: (nextThreads, nextActiveId) => {
      state.chatThreads = nextThreads;
      state.activeThreadId = nextActiveId;
    },
    getRequestBody: ({ message, threadId }) => {
      const pendingAttachments = [...state.chatAttachments];
      state.chatAttachments = [];
      renderAdvisorAttachments();
      const cleanMessage = parseUserMessageAttachments(message).body || message;
      return {
        message: cleanMessage,
        thread_id: threadId,
        pricing_mode: state.pricingMode,
        attachments: pendingAttachments,
        context: {
          active_tab: state.activeTab,
          selected_plan_id: state.selectedPlanId || "",
          whatif: state.whatifResult || null,
        },
      };
    },
    renderEmptyState: () =>
      el(
        "div",
        { className: "chat-msg chat-msg-assistant" },
        el("strong", { textContent: "Portfolio Advisor" }),
        el("p", {
          className: "muted",
          textContent:
            "Ask about allocation drift, target buckets, IPS rules, fund look-throughs, or your What-If scenario.",
        }),
      ),
    renderMarkdownFn: (container, text) => {
      container.classList.add("chat-md");
      renderMarkdown(container, text);
    },
    renderUserBubble: (msg) => {
      const extraNames = !msg.id && state.chatAttachments.length
        ? state.chatAttachments.map((a) => a.filename)
        : [];
      return buildUserMessageEl(msg.content || "", extraNames);
    },
    formatToolStep: friendlyToolStep,
    formatToolSummary: (steps, live) =>
      live
        ? `Working (${steps.length} tool step${steps.length === 1 ? "" : "s"} so far)`
        : `Verified with ${steps.length} tool step${steps.length === 1 ? "" : "s"}`,
    formatProposal: (prop) => ({
      ...prop,
      action: prop.action || prop.proposal_type,
      actionLabel: formatProposalTypeLabel(prop.action || prop.proposal_type),
    }),
    renderProposalPreview: (prop) => renderProposalPayloadPreview(prop),
    decorateTurnFooter: (footerEl, msg) => {
      const modelLabel = msg.model || /** @type {any} */ (msg).context?.model || state.defaultModel;
      if (modelLabel && !footerEl.querySelector(".chat-model-pill")) {
        const pill = document.createElement("span");
        pill.className = "chat-model-pill";
        pill.textContent = formatModelLabel(modelLabel);
        footerEl.append(pill);
      }
    },
    notify: (msg, opts) => showToast(msg, opts),
    onDataChanged: async () => {
      await refreshAfterProposalMutation();
    },
    onEvent: (evType, ev) => {
      if ((evType === "init" || evType === "meta" || evType === "done") && ev?.model) {
        state.defaultModel = String(ev.model);
        updateAdvisorModelSubtitle(state.defaultModel);
      }
      if (evType === "done" || evType === "error") {
        state.chatMessages = advisorCtrl?.getMessages() || [];
      }
    },
    onTablePaste: (mdTable) => {
      if (!advisorInput) return;
      const start = advisorInput.selectionStart ?? advisorInput.value.length;
      const end = advisorInput.selectionEnd ?? advisorInput.value.length;
      const prefix = start > 0 && !advisorInput.value.slice(0, start).endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${mdTable}\n`;
      advisorInput.value = advisorInput.value.slice(0, start) + insert + advisorInput.value.slice(end);
      const pos = start + insert.length;
      advisorInput.setSelectionRange(pos, pos);
      advisorInput.dispatchEvent(new Event("input", { bubbles: true }));
    },
    onPasteFiles: async (rawFiles) => {
      const namedFiles = rawFiles.map((f) => {
        if (f.name && f.name !== "image.png") return f;
        const ext = (f.type || "").split("/")[1] || "png";
        return new File([f], `pasted_note_${Date.now()}.${ext}`, { type: f.type || "image/png" });
      });
      if (namedFiles.length) await uploadAdvisorFiles(namedFiles);
    },
    onUnauthorized: () => {
      actions.showAuthView("Session expired — please sign in again.");
    },
  });
  return advisorCtrl;
}

export function wireAdvisorSidebar() {
  wireAdvisorSplitPane("portfolio");
  wireAttachmentControls();
  ensureAdvisorCtrl();
}

export async function loadChatThread(threadId = "", _opts = {}) {
  if (state.defaultModel) updateAdvisorModelSubtitle(state.defaultModel);
  const ctrl = ensureAdvisorCtrl();
  if (threadId) {
    await ctrl.selectThread(threadId);
  } else {
    await ctrl.ensureLoaded({ force: true });
  }
  state.activeThreadId = ctrl.getThreadId();
  state.chatThreads = ctrl.getThreads();
  state.chatMessages = ctrl.getMessages();
}

export function renderChatMessages() {
  if (!advisorCtrl || advisorCtrl.isStreaming()) return;
  if (advisorCtrl.getMessages().length === 0) {
    advisorCtrl.clear();
  }
}

export async function sendAdvisorMessage(message) {
  const clean = String(message || "").trim() || (state.chatAttachments.length > 0 ? DEFAULT_ATTACHMENT_PROMPT : "");
  if (!clean) return;
  setAdvisorOpen(true);
  await ensureAdvisorCtrl().send(clean);
}
