import { createAdvisorController, formatModelLabel, renderMarkdown } from "toolbox-ui";
import { tzHeaders } from "./api.js";
import { $, confirmAction, llcLabel, scopeLabel, showToast } from "./dom.js";
import { actions, controllers, state } from "./state.js";

// ── AI Finance Advisor Split-Pane Adapter (D9 createAdvisorController) ──────

/** @type {import("toolbox-ui").AdvisorController | null} */
let advisorCtrl = null;

/** @param {import("toolbox-ui").ToolTraceStep} step */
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

/** @param {import("toolbox-ui").ProposalEnvelope} prop */
function buildProposalPreview(prop) {
  const p = prop.payload || {};
  const action = prop.action || prop.proposal_type || "";
  /** @type {Array<{ label: string, value: string, code: boolean, color: string }>} */
  const rows = [];
  const addRow = (label, value, { code = false, color = "" } = {}) => {
    if (value === undefined || value === null || value === "") return;
    rows.push({ label, value: String(value), code, color });
  };
  const catName = (slug) => {
    if (!slug) return "";
    const found = state.categories.find(
      (c) => c.slug === slug || c.name.toLowerCase() === String(slug).toLowerCase(),
    );
    return found ? found.name : slug;
  };

  if (action === "create_category") {
    addRow("Name", p.name, { color: p.color || "" });
    addRow("Scope", scopeLabel(p.entity_scope || "personal"));
    const moveCount = (p.tx_ids?.length || 0) + (p.merchant_keys?.length || 0);
    if (moveCount > 0) {
      addRow(
        "Moves",
        `${p.tx_ids?.length || 0} tx(s)${p.merchant_keys?.length ? ` + ${p.merchant_keys.length} merchant key(s)` : ""}`,
      );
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

function ensureAdvisorCtrl() {
  if (advisorCtrl) return advisorCtrl;
  advisorCtrl = createAdvisorController({
    messagesEl: $("advisor-messages"),
    formEl: $("advisor-form"),
    inputEl: $("advisor-input"),
    sendBtn: $("chat-send-btn"),
    stopBtn: $("chat-cancel-btn"),
    activityEl: $("advisor-live-activity"),
    statusEl: $("advisor-status"),
    threadSelectEl: $("chat-thread-select"),
    threadBarEl: $("advisor-thread-bar"),
    newThreadBtn: $("chat-reset-btn"),
    deleteThreadBtn: $("chat-delete-thread-btn"),
    starterPromptsEl: $("advisor-prompts"),
    drawerCtrl: controllers.advisorPaneCtrl,
    fenceTag: "spending-proposal",
    useThreads: true,
    defaultThreadTitle: "Finance Advisor",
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
    getRequestBody: ({ message, threadId }) => ({
      message,
      thread_id: threadId,
      scope: state.scope,
      timeframe: state.timeframe,
      year: state.year,
      month: state.month,
      date_from: state.customFrom,
      date_to: state.customTo,
      context: { active_tab: state.activeTab },
    }),
    formatThreadOption: (t) => `${t.title || "Finance Advisor"} (${t.message_count || 0})`,
    confirmDeleteThread: () =>
      confirmAction({
        title: "Delete advisor thread?",
        body: "Remove this saved conversation and its pending proposals?",
        confirmLabel: "Delete Thread",
        danger: true,
      }),
    onThreadsChanged: (nextThreads, nextActiveId) => {
      state.threads = nextThreads;
      state.activeThreadId = nextActiveId;
    },
    renderEmptyState: () => {
      const welcome = document.createElement("div");
      welcome.className = "chat-empty-state";
      welcome.textContent = `Ask about Personal or ${llcLabel()} spending, merchants, rules, or runway scenarios.`;
      return welcome;
    },
    starterPrompts: () => {
      const lbl = llcLabel();
      return [
        {
          label: "Baseline spend",
          prompt: `Break down my true baseline annual living spend (Personal vs. ${lbl}) excluding one-offs and taxes, and highlight the biggest drivers.`,
        },
        {
          label: `Runway & ${lbl} impact`,
          prompt: `Using my Portfolio Planner net worth and fixed-income runway, compare my implied withdrawal rate and runway with vs. without ${lbl} spend.`,
        },
        {
          label: "Spot spikes & subs",
          prompt: "Scan my transactions for recurring subscriptions, creeping categories, or unusual spikes over the last few months.",
        },
        {
          label: "Cleanup check",
          prompt: "Check for any miscategorized, uncategorized, or suspiciously large items that should be flagged as one-offs or turned into merchant rules.",
        },
      ];
    },
    formatToolStep: friendlyToolLabel,
    formatToolSummary: (steps, live) =>
      live
        ? `Running workspace tools (${steps.length})`
        : `Used ${steps.length} workspace tool${steps.length === 1 ? "" : "s"}`,
    renderMarkdownFn: (container, text) => {
      container.classList.add("chat-md");
      renderMarkdown(container, text);
    },
    renderProposalPreview: (prop) => buildProposalPreview(prop),
    decorateTurnFooter: (footerEl, msg) => {
      const ctxModel = msg.model || /** @type {any} */ (msg).context?.model || "";
      if (ctxModel && !footerEl.querySelector(".chat-model-pill")) {
        const pill = document.createElement("span");
        pill.className = "chat-model-pill";
        pill.textContent = formatModelLabel(ctxModel);
        footerEl.append(pill);
      }
    },
    notify: (msg, opts) => showToast(msg, opts),
    onDataChanged: async () => {
      await actions.refreshAll({ preserveTxScroll: true });
    },
    onEvent: (evType, ev) => {
      if (evType === "meta" && ev?.model && $("advisor-subhead")) {
        $("advisor-subhead").textContent = `${formatModelLabel(ev.model)} · Spending + Portfolio context`;
      }
      if (evType === "done" || evType === "error") {
        state.messages = advisorCtrl?.getMessages() || [];
      }
    },
    onTablePaste: (mdTable) => {
      const ta = $("advisor-input");
      if (!ta) return;
      const start = ta.selectionStart ?? ta.value.length;
      const end = ta.selectionEnd ?? start;
      const prefix = start > 0 && !ta.value.slice(0, start).endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${mdTable}\n`;
      ta.value = ta.value.slice(0, start) + insert + ta.value.slice(end);
      const pos = start + insert.length;
      ta.setSelectionRange(pos, pos);
      ta.dispatchEvent(new Event("input", { bubbles: true }));
    },
    onUnauthorized: () => {
      actions.showAuthGate("Session expired — please sign in again.");
    },
  });
  return advisorCtrl;
}

export async function loadAdvisorThread(threadId = "") {
  const ctrl = ensureAdvisorCtrl();
  try {
    if (threadId) {
      await ctrl.selectThread(threadId);
    } else {
      await ctrl.loadThreads();
    }
    state.activeThreadId = ctrl.getThreadId();
    state.threads = ctrl.getThreads();
    state.messages = ctrl.getMessages();
  } catch {
    // ignore before login
  }
}

export function renderAdvisorSidebar() {
  if (!advisorCtrl || advisorCtrl.isStreaming()) return;
  if (advisorCtrl.getMessages().length === 0) {
    advisorCtrl.clear();
  }
}

export function refreshAdvisorPrompts() {
  advisorCtrl?.renderStarterPrompts();
}

export function onAdvisorOpened() {
  const msgsEl = $("advisor-messages");
  if (!msgsEl) return;
  window.requestAnimationFrame(() => {
    if (msgsEl.scrollHeight > msgsEl.clientHeight) {
      msgsEl.scrollTop = msgsEl.scrollHeight;
    }
  });
}

export async function sendAdvisorMessage(text) {
  controllers.advisorPaneCtrl?.setOpen(true);
  await ensureAdvisorCtrl().send(text);
}

export function openAdvisorWithPrefill(promptText) {
  void ensureAdvisorCtrl().openWithPrompt(promptText, { autoSend: false, focus: true });
}

export function wireAdvisorEvents() {
  ensureAdvisorCtrl();
}
