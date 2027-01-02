import {
  ariaNotify,
  copyText,
  createCardActions,
  openRememberDialog,
  rafThrottle,
  readSSEStream,
  renderProposalCard,
  scrollIntoViewSafe,
  showToast,
  syncPendingProposalPlaceholder,
  tbIcon,
} from "toolbox-ui";
import { api, memoryApiFetch, tzHeaders } from "./api.js";
import { openPreview, renderArtifacts } from "./artifacts.js";
import { refreshMemberQuota } from "./auth.js";
import {
  els,
  previewUrl,
  setMobileView,
  syncComposerBusyControls,
  syncRetryButtonsState,
  syncTutorModeControls,
  updateComposerPlaceholder,
} from "./dom.js";
import { renderProseSafe, sanitizeDefensiveStream } from "./markdown.js";
import { loadTopicMistakes } from "./mistakes.js";
import {
  ERROR_LOG_PATH,
  STUDY_SHEET_PATH,
  formatElapsed,
  formatModelLabel,
  formatStudyLevelLabel,
  shortFilename,
  state,
} from "./state.js";
import {
  extractTurnProvenance,
  getOpenMistakeRules,
  renderStudySheetView,
} from "./study_sheet.js";
import { renderPendingAttachments, renderUploads } from "./uploads.js";

const chatHandlers = {
  renderTopicList: () => {},
};

export function configureChatHandlers(handlers = {}) {
  Object.assign(chatHandlers, handlers);
}

function renderTopicList() {
  chatHandlers.renderTopicList();
}

export function describeLiveActivity(turn) {
  const steps = turn.steps || [];
  const activeStep = [...steps].reverse().find((st) => st && st.state === "ACTIVE");
  if (activeStep) {
    const tool = String(activeStep.tool || "").toLowerCase();
    const detail = String(activeStep.detail || "");
    if (tool.includes("read") || tool.includes("view")) {
      const name = shortFilename(detail);
      return name ? `Reading ${name}…` : "Reading file…";
    }
    if (tool.includes("write") || tool.includes("edit") || tool.includes("replace")) {
      if (detail.includes("artifacts/")) {
        return tool.includes("edit") || tool.includes("replace")
          ? "Updating interactive study tool…"
          : "Building interactive study tool…";
      }
      const name = shortFilename(detail);
      return name ? `Writing ${name}…` : "Writing files…";
    }
    if (tool === "run_command") {
      if (/\bpython3?\b/i.test(detail)) return "Running Python…";
      return "Running command…";
    }
    if (tool.includes("search")) return "Searching the web…";
    if (tool.includes("url") || tool.includes("browser")) return "Checking source…";
    return `Running ${activeStep.tool}…`;
  }
  if (turn.response_md && turn.response_md.trim()) {
    return "Writing response…";
  }
  return "Thinking…";
}

let _turnHighlightTimer = null;

export function scrollToAndHighlightTurn(turnId) {
  if (!turnId) return;
  const escaped = typeof CSS !== "undefined" && typeof CSS.escape === "function"
    ? CSS.escape(String(turnId))
    : String(turnId).replace(/"/g, '\\"');
  const el = els.turnList.querySelector(`article.turn-block[data-turn-id="${escaped}"]`);
  if (!el) return;
  scrollIntoViewSafe(el, { behavior: "smooth", block: "center" });
  for (const prev of els.turnList.querySelectorAll(".turn-block.turn-highlight")) {
    prev.classList.remove("turn-highlight");
  }
  el.classList.add("turn-highlight");
  if (_turnHighlightTimer !== null) clearTimeout(_turnHighlightTimer);
  _turnHighlightTimer = setTimeout(() => {
    el.classList.remove("turn-highlight");
    _turnHighlightTimer = null;
  }, 2200);
}

export function renderPinnedTrigger() {
  const btn = els.openStudySheetBtn;
  const countEl = els.pinnedTurnsCount;
  if (!btn || !countEl) return;
  const pinnedCount = state.activeTopicId
    ? (state.turns || []).filter((t) => Boolean(t.is_pinned)).length
    : 0;
  const openRulesCount = state.activeTopicId ? getOpenMistakeRules().length : 0;
  const total = pinnedCount + openRulesCount;
  countEl.textContent = String(total);
  btn.hidden = total === 0;
}

export function renderTurnElement(turn) {
  const wrap = document.createElement("article");
  wrap.className = "turn-block" + (turn.is_pinned ? " is-pinned" : "");
  wrap.dataset.turnId = turn.id;

  const userBubble = document.createElement("div");
  userBubble.className = "user-bubble";
  if (turn.attachments && turn.attachments.length) {
    const filesRow = document.createElement("div");
    filesRow.className = "bubble-files";
    for (const f of turn.attachments) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "file-chip";
      chip.title = f;
      const nameSpan = document.createElement("span");
      nameSpan.className = "file-chip-name";
      nameSpan.textContent = f;
      chip.append(tbIcon("upload", "sm"), nameSpan);
      chip.addEventListener("click", async () => {
        const opened = await openPreview(`uploads/${f}`, f);
        if (opened) setMobileView("artifact");
      });
      filesRow.append(chip);
    }
    userBubble.append(filesRow);
  }
  if (turn.badgeLabel || turn.fromArtifact) {
    const badge = document.createElement("span");
    badge.className = "bridge-badge";
    badge.textContent = turn.badgeLabel || "From Study Tool";
    userBubble.append(badge);
  }
  const promptText = document.createElement("div");
  promptText.textContent = turn.user_prompt;
  userBubble.append(promptText);
  wrap.append(userBubble);

  const card = document.createElement("div");
  card.className = "assistant-card" + (String(turn.tutor_mode || "").toLowerCase() === "coach" ? " coach-turn" : "");

  const liveSteps = document.createElement("div");
  liveSteps.className = "chat-live-steps muted tiny";
  liveSteps.hidden = true;

  const renderSteps = (steps) => {
    const isRunning = turn.status === "RUNNING";
    const hasProse = Boolean((turn.response_md || "").trim());
    if (!isRunning || hasProse) {
      liveSteps.hidden = true;
      liveSteps.textContent = "";
      return;
    }
    const list = (steps || []).filter(Boolean);
    const active = [...list].reverse().find((st) => st.state === "ACTIVE") || list[list.length - 1];
    if (!active) {
      liveSteps.hidden = true;
      liveSteps.textContent = "";
      return;
    }
    const label = active.detail ? `${active.tool}: ${active.detail}` : String(active.tool || "");
    liveSteps.textContent = label;
    liveSteps.hidden = !label;
  };
  renderSteps(turn.steps || []);
  card.append(liveSteps);

  const prose = document.createElement("div");
  prose.className = "prose";
  if (turn.error) {
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = turn.error;
    prose.append(errP);
  } else if (turn.response_md) {
    renderProseSafe(prose, turn.response_md, { isFinal: turn.status !== "RUNNING" });
  }
  card.append(prose);

  const proposalsHost = document.createElement("div");
  proposalsHost.className = "chat-proposals";
  const renderTurnProposals = (list = []) => {
    proposalsHost.replaceChildren();
    const topicId = state.activeTopicId;
    if (!topicId || !Array.isArray(list) || !list.length) return;
    for (const prop of list) {
      if (!prop || typeof prop !== "object") continue;
      const pCard = renderProposalCard(prop, {
        onApply: async (p) => {
          const selectedDeck = String(p?._selectedDeck || "").trim();
          const res = await api(`/api/topics/${encodeURIComponent(topicId)}/proposals/apply`, {
            method: "POST",
            body: JSON.stringify({
              proposal_id: p.id || "",
              proposal: p,
              ...(selectedDeck ? { payload_overrides: { deck: selectedDeck } } : {}),
            }),
          });
          if (res?.proposal) Object.assign(prop, res.proposal);
          showToast(res?.summary || "Saved to Memory.", { tone: "ok" });
        },
        onDismiss: async (p) => {
          if (!p?.id) return;
          const res = await api(`/api/topics/${encodeURIComponent(topicId)}/proposals/dismiss`, {
            method: "POST",
            body: JSON.stringify({ proposal_id: p.id }),
          });
          if (res?.proposal) Object.assign(prop, res.proposal);
        },
        onUndo: async (p) => {
          if (!p?.id) return;
          const res = await api(`/api/topics/${encodeURIComponent(topicId)}/proposals/undo`, {
            method: "POST",
            body: JSON.stringify({ proposal_id: p.id }),
          });
          if (res?.proposal) Object.assign(prop, res.proposal);
          showToast(res?.summary || "Removed from Memory.", { tone: "ok" });
        },
      });
      proposalsHost.append(pCard);
    }
  };
  if (Array.isArray(turn.proposals) && turn.proposals.length) {
    renderTurnProposals(turn.proposals);
  }
  card.append(proposalsHost);

  const liveStatus = document.createElement("div");
  liveStatus.className = "chat-live-activity";
  liveStatus.hidden = turn.status !== "RUNNING";
  const spinner = document.createElement("progress");
  spinner.className = "tb-spinner tb-spinner-sm";
  spinner.setAttribute("aria-label", "Working");
  const liveLabel = document.createElement("span");
  liveLabel.className = "live-status-text";
  liveLabel.textContent = turn.status === "RUNNING" ? "Working in background…" : "Thinking…";
  const liveElapsed = document.createElement("span");
  liveElapsed.className = "chat-live-elapsed num";
  liveStatus.append(spinner, liveLabel, liveElapsed);
  card.append(liveStatus);

  const setLiveStatus = ({ active, label = undefined, elapsed = undefined }) => {
    liveStatus.hidden = !active;
    if (label !== undefined) liveLabel.textContent = label;
    if (elapsed !== undefined) liveElapsed.textContent = elapsed;
  };
  const collapseSteps = () => {
    liveSteps.hidden = true;
    liveSteps.textContent = "";
  };

  const metaLine = document.createElement("div");
  metaLine.className = "turn-meta num";
  metaLine.hidden = true;
  card.append(metaLine);

  /** @type {HTMLDivElement | null} */
  let actionsBar = null;
  let copyResetTimer = null;
  let currentIsLatest = Boolean(turn._isLatest);

  const handleCopyTurn = async (t, btn) => {
    const clean = sanitizeDefensiveStream(t.response_md || "", { isFinal: true }).text;
    const textToCopy = clean || t.error || "";
    if (!textToCopy) return;
    try {
      await copyText(textToCopy);
      btn.replaceChildren(tbIcon("check", "md"));
      btn.classList.add("is-copied");
      btn.setAttribute("aria-label", "Copied response");
      btn.title = "Copied";
      ariaNotify("Copied response to clipboard");
      clearTimeout(copyResetTimer);
      copyResetTimer = setTimeout(() => {
        btn.replaceChildren(tbIcon("copy", "md"));
        btn.classList.remove("is-copied");
        btn.setAttribute("aria-label", "Copy response");
        btn.title = "Copy response";
      }, 1600);
    } catch {
      showToast("Could not copy to clipboard.", { tone: "warm" });
    }
  };

  const handleTogglePin = async (t, btn) => {
    if (!state.activeTopicId || !t.id || t.id === "live") return;
    const nextPinned = !t.is_pinned;
    const hadFocus = document.activeElement === btn;
    btn.disabled = true;
    btn.setAttribute("aria-disabled", "true");
    try {
      const res = await api(`/api/topics/${state.activeTopicId}/turns/${encodeURIComponent(t.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ is_pinned: nextPinned }),
      });
      const updatedPinned = Boolean(res?.turn?.is_pinned ?? nextPinned);
      t.is_pinned = updatedPinned;
      const stored = state.turns.find((x) => x.id === t.id);
      if (stored) stored.is_pinned = updatedPinned;
      updateFooter(t, { isLatest: currentIsLatest });
      if (hadFocus) {
        /** @type {HTMLElement | null} */ (actionsBar?.querySelector(".chat-pin-btn"))?.focus({ preventScroll: true });
      }
      renderPinnedTrigger();
      renderArtifacts();
      if (state.activePreviewPath === STUDY_SHEET_PATH) {
        renderStudySheetView();
      }
      ariaNotify(updatedPinned ? "Pinned explanation" : "Removed pin");
    } catch (err) {
      btn.disabled = false;
      btn.removeAttribute("aria-disabled");
      showToast(err.message || "Could not update pin.", { tone: "danger" });
    }
  };

  const openRememberForTurn = (t) => {
    const topicTitle = String(state.activeTopic?.title || "Study").trim();
    const promptTextVal = String(t.user_prompt || "").trim();
    const responseText = sanitizeDefensiveStream(t.response_md || "", { isFinal: true }).text.trim();
    const sourceText = [
      promptTextVal ? `Question:\n${promptTextVal}` : "",
      responseText ? `Explanation:\n${responseText}` : "",
    ]
      .filter(Boolean)
      .join("\n\n");
    const sourceUrl = state.activeTopicId && t.id && t.id !== "live"
      ? `${window.location.origin}/#topic=${encodeURIComponent(state.activeTopicId)}&turn=${encodeURIComponent(t.id)}`
      : state.activeTopicId
        ? `${window.location.origin}/#topic=${encodeURIComponent(state.activeTopicId)}`
        : "";
    void openRememberDialog({
      defaultDeck: topicTitle || "Study",
      sourceHeading: promptTextVal.slice(0, 180) || topicTitle,
      sourceText,
      sourceId: state.activeTopicId || "",
      sourceRef: t.id && t.id !== "live" ? { turn_id: t.id } : {},
      sourceLabel: topicTitle || "Study Chat",
      sourceUrl,
      autoDraft: true,
      apiFetch: memoryApiFetch,
    });
  };

  const handleRetryTurn = async (t) => {
    if (state.streaming || state.bgRunning) return;
    const prompt = String(t.user_prompt || "").trim();
    if (!prompt) return;
    const validFiles = new Set(state.uploads.map((u) => u.filename));
    const reattach = (t.attachments || []).filter((name) => validFiles.has(name));
    await sendPrompt(prompt, { attachments: reattach });
  };

  const updateFooter = (t, { isLatest = currentIsLatest } = {}) => {
    currentIsLatest = isLatest;
    clearTimeout(copyResetTimer);
    copyResetTimer = null;
    actionsBar?.remove();
    actionsBar = null;

    card.classList.toggle("coach-turn", String(t.tutor_mode || "").toLowerCase() === "coach");
    wrap.classList.toggle("is-pinned", Boolean(t.is_pinned));

    const finalized = t.status !== "RUNNING";
    const metaParts = [];
    let filesTooltip = "";
    if (finalized) {
      if (String(t.tutor_mode || "").toLowerCase() === "coach") {
        metaParts.push("Coach");
      }
      const lvlLabel = formatStudyLevelLabel(t.level);
      if (lvlLabel) metaParts.push(lvlLabel);
    }

    const modelLabel = formatModelLabel(t.model);
    if (modelLabel) metaParts.push(modelLabel);

    if (t.duration_seconds) metaParts.push(`${Number(t.duration_seconds).toFixed(1)}s`);
    const totalTok = (t.input_tokens || 0) + (t.output_tokens || 0);
    if (totalTok) metaParts.push(`${totalTok.toLocaleString()} tokens`);

    if (finalized) {
      const prov = extractTurnProvenance(t);
      if (prov.filesReadCount > 0) {
        metaParts.push(`${prov.filesReadCount} ${prov.filesReadCount === 1 ? "file" : "files"}`);
        if (prov.filesRead.length) {
          filesTooltip = `Files read: ${prov.filesRead.join(", ")}`;
        }
      }
    }

    metaLine.textContent = metaParts.join(" · ");
    if (filesTooltip) metaLine.title = filesTooltip;
    else metaLine.removeAttribute("title");
    metaLine.hidden = metaParts.length === 0;

    if (finalized) {
      /** @type {import("toolbox-ui").CardPrimaryAction[]} */
      const primaryActions = [];

      if (t.id && t.id !== "live") {
        const pinned = Boolean(t.is_pinned);
        primaryActions.push({
          label: pinned ? "Pinned" : "Pin",
          icon: "pin",
          active: pinned,
          pressed: pinned,
          title: pinned ? "Unpin this explanation" : "Pin this explanation",
          className: "chat-pin-btn",
          onClick: (_ev, btn) => {
            void handleTogglePin(t, btn);
          },
        });
      }

      if (state.memoryEnabled && ((t.response_md || "").trim() || (t.user_prompt || "").trim())) {
        primaryActions.push({
          label: "Remember",
          icon: "memory",
          title: "Save flashcard from this explanation to Memory",
          className: "chat-remember-btn",
          onClick: () => openRememberForTurn(t),
        });
      }

      if ((t.response_md || "").trim() || (t.error || "").trim()) {
        primaryActions.push({
          label: "",
          icon: "copy",
          ariaLabel: "Copy response",
          title: "Copy response",
          className: "chat-copy-btn",
          onClick: (_ev, btn) => {
            void handleCopyTurn(t, btn);
          },
        });
      }

      const isFailed = t.status === "ERROR" || Boolean(t.error);
      if ((isFailed || isLatest) && (t.user_prompt || "").trim()) {
        primaryActions.push({
          label: "",
          icon: "retry",
          ariaLabel: "Retry this prompt",
          title: "Retry this prompt",
          disabled: state.streaming || state.bgRunning,
          className: "chat-retry-btn",
          onClick: () => {
            void handleRetryTurn(t);
          },
        });
      }

      if (primaryActions.length > 0) {
        actionsBar = createCardActions({
          primary: primaryActions,
          ariaLabel: "Response actions",
          className: "tb-no-print",
        });
        card.append(actionsBar);
      }
    }
  };
  updateFooter(turn, { isLatest: Boolean(turn._isLatest) });

  wrap.append(card);
  return {
    wrap,
    promptText,
    prose,
    proposalsHost,
    renderProposals: renderTurnProposals,
    renderSteps,
    updateFooter,
    setLiveStatus,
    collapseSteps,
  };
}

export function renderTurns() {
  els.turnList.replaceChildren();
  els.starterCards.hidden = state.turns.length > 0;
  const lastIdx = state.turns.length - 1;
  state.turns.forEach((t, idx) => {
    const turnWithFlag = { ...t, _isLatest: idx === lastIdx };
    els.turnList.append(renderTurnElement(turnWithFlag).wrap);
  });
  syncRetryButtonsState();
  renderPinnedTrigger();
  syncTutorModeControls();
  els.chatScroll.scrollTop = els.chatScroll.scrollHeight;
}

let bgPollTimer = null;
let bgElapsedTimer = null;
let bgPollTopicId = null;

export function stopRunningTopicPoll() {
  if (bgPollTimer !== null) {
    clearTimeout(bgPollTimer);
    bgPollTimer = null;
  }
  if (bgElapsedTimer !== null) {
    clearInterval(bgElapsedTimer);
    bgElapsedTimer = null;
  }
  bgPollTopicId = null;
  state.bgRunning = false;
  if (els.bgRunningBanner) els.bgRunningBanner.hidden = true;
  syncComposerBusyControls();
  if (!state.streaming) {
    els.stopBtn.hidden = true;
  }
  syncRetryButtonsState();
}

export function startRunningTopicPoll(topicId, turns = []) {
  stopRunningTopicPoll();
  if (!topicId || state.streaming) return;
  bgPollTopicId = topicId;
  state.bgRunning = true;
  syncComposerBusyControls();
  els.stopBtn.hidden = false;
  syncRetryButtonsState();

  const runningTurn = [...(turns || [])].reverse().find((t) => t && t.status === "RUNNING");
  let startedAtMs = Date.now();
  if (runningTurn?.created_at) {
    const iso = runningTurn.created_at;
    const parsed = Date.parse(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
    if (!Number.isNaN(parsed)) startedAtMs = parsed;
  }

  const updateElapsed = () => {
    const elapsedText = formatElapsed(Date.now() - startedAtMs);
    if (els.bgRunningElapsed) els.bgRunningElapsed.textContent = elapsedText;
    const runningCardElapsed = els.turnList.querySelector(".turn-block:last-child .chat-live-elapsed");
    if (runningCardElapsed) runningCardElapsed.textContent = elapsedText;
  };

  if (els.bgRunningBanner) {
    if (els.bgRunningText) els.bgRunningText.textContent = "Working in background…";
    els.bgRunningBanner.hidden = false;
  }
  updateElapsed();
  bgElapsedTimer = setInterval(updateElapsed, 1000);

  const pollOnce = async () => {
    if (bgPollTopicId !== topicId || state.activeTopicId !== topicId || state.streaming) {
      stopRunningTopicPoll();
      return;
    }
    try {
      const prevByPath = new Map(state.artifacts.map((a) => [a.path, a.updated_at]));
      const polled = await api(`/api/topics/${topicId}`);
      if (bgPollTopicId !== topicId || state.activeTopicId !== topicId || state.streaming) {
        return;
      }
      if (!polled.running) {
        stopRunningTopicPoll();
        state.activeTopic = polled.topic;
        state.turns = polled.turns;
        state.uploads = polled.uploads;
        state.artifacts = polled.artifacts;
        if (polled.mistakes_summary) {
          state.mistakesSummary = polled.mistakes_summary;
          state.mistakesNeedsRefresh = true;
        }
        state.artifactToken = polled.artifact_token;
        state.artifactOrigin = polled.artifact_origin;
        renderTurns();
        renderUploads();
        if (state.artifacts.length > 0) {
          const newest = state.artifacts[0];
          const activeItem = state.artifacts.find((a) => a.path === state.activePreviewPath);
          if (!state.activePreviewPath || !prevByPath.has(newest.path)) {
            await openPreview(newest.path, newest.title, newest.updated_at, { force: true });
          } else if (activeItem && activeItem.updated_at !== prevByPath.get(state.activePreviewPath)) {
            await openPreview(state.activePreviewPath, activeItem.title, activeItem.updated_at, { force: true });
          }
        }
        renderArtifacts();
        if (state.activePreviewPath === ERROR_LOG_PATH) {
          void loadTopicMistakes(state.activeTopicId, { force: true });
        }
        syncTutorModeControls();
        refreshMemberQuota();
        try {
          const list = await api("/api/topics");
          state.topics = list.topics;
          renderTopicList();
        } catch { /* ignore */ }
        showToast("Background response finished", { tone: "ok" });
        return;
      }
    } catch {
      // Transient error: keep polling while topic stays active
    }
    if (bgPollTopicId === topicId && state.activeTopicId === topicId && !state.streaming) {
      bgPollTimer = setTimeout(pollOnce, 2500);
    }
  };

  bgPollTimer = setTimeout(pollOnce, 2500);
}

export async function streamTurnRequest({
  url,
  body,
  initialPrompt,
  attachments = [],
  fromArtifact = false,
  badgeLabel = "",
  doneToast = "",
  onStarted = undefined,
}) {
  if (!state.activeTopicId) return false;
  if (state.streaming || state.bgRunning) {
    showToast("Wait for the current response to finish first.");
    return false;
  }
  stopRunningTopicPoll();

  state.streaming = true;
  syncComposerBusyControls();
  els.stopBtn.hidden = false;
  els.starterCards.hidden = true;
  syncRetryButtonsState();

  const liveTurn = {
    id: "live",
    fromArtifact: Boolean(fromArtifact),
    badgeLabel,
    user_prompt: initialPrompt,
    attachments,
    response_md: "",
    steps: [],
    status: "RUNNING",
    level: state.activeTopic?.level || state.defaultLevel || "",
    tutor_mode: String(state.activeTopic?.tutor_mode || state.defaultTutorMode || "explain").toLowerCase() === "coach"
      ? "coach"
      : "explain",
    error: "",
  };
  const ui = renderTurnElement(liveTurn);
  els.turnList.append(ui.wrap);

  let autoScrollTurn = true;
  const disableAutoScroll = () => { autoScrollTurn = false; };
  els.chatScroll.addEventListener("wheel", disableAutoScroll, { passive: true });
  els.chatScroll.addEventListener("touchmove", disableAutoScroll, { passive: true });

  const keepTurnTopInView = () => {
    if (!autoScrollTurn) return;
    const scroller = els.chatScroll;
    const turnTop = scroller.scrollTop
      + (ui.wrap.getBoundingClientRect().top - scroller.getBoundingClientRect().top)
      - 12;
    const maxScroll = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
    scroller.scrollTop = Math.max(0, Math.min(maxScroll, turnTop));
  };
  keepTurnTopInView();

  const turnStartedAt = Date.now();
  const refreshLiveStatus = () => {
    ui.setLiveStatus({
      active: true,
      label: describeLiveActivity(liveTurn),
      elapsed: formatElapsed(Date.now() - turnStartedAt),
    });
  };
  refreshLiveStatus();
  const elapsedTimer = setInterval(refreshLiveStatus, 1000);
  const stopLiveIndicators = () => {
    clearInterval(elapsedTimer);
    ui.setLiveStatus({ active: false });
    ui.collapseSteps();
  };

  const flushLiveMarkdown = rafThrottle(() => {
    renderProseSafe(ui.prose, liveTurn.response_md, { isFinal: false });
    keepTurnTopInView();
  });

  try {
    const resp = await fetch(url, {
      method: "POST",
      headers: tzHeaders({
        "Content-Type": "application/json",
        "X-Requested-With": "StudyStudio",
      }),
      credentials: "same-origin",
      body: JSON.stringify(body),
    });

    if (!resp.ok) {
      let msg = `Error (${resp.status})`;
      try { msg = (await resp.json()).detail || msg; } catch { /* ignore */ }
      throw new Error(msg);
    }

    let donePayload = null;
    const handleEvent = (evName, payload) => {
      if (evName === "turn_started") {
        onStarted?.();
        if (payload.display_prompt) {
          liveTurn.user_prompt = payload.display_prompt;
          ui.promptText.textContent = payload.display_prompt;
        }
      } else if (evName === "delta") {
        const hadProse = Boolean((liveTurn.response_md || "").trim());
        liveTurn.response_md += payload.text || "";
        if (!hadProse && (liveTurn.response_md || "").trim()) {
          ui.collapseSteps();
        }
        refreshLiveStatus();
        flushLiveMarkdown();
      } else if (evName === "proposal_building") {
        syncPendingProposalPlaceholder(ui.proposalsHost, {
          buildingProposal: Boolean(payload?.building),
          pendingCount: Number(payload?.count || 0),
          titles: Array.isArray(payload?.titles) ? payload.titles : [],
        });
      } else if (evName === "step") {
        const st = payload.step;
        const existingIdx = st && st.index !== undefined && st.index !== null
          ? liveTurn.steps.findIndex((x) => x.index === st.index)
          : -1;
        if (existingIdx >= 0) {
          liveTurn.steps[existingIdx] = st;
        } else if (st) {
          liveTurn.steps.push(st);
        }
        ui.renderSteps(liveTurn.steps);
        refreshLiveStatus();
        keepTurnTopInView();
      } else if (evName === "error") {
        flushLiveMarkdown.cancel();
        liveTurn.error = payload.error || "Agent error";
        const errP = document.createElement("p");
        errP.className = "error-banner";
        errP.textContent = liveTurn.error;
        ui.prose.append(errP);
      } else if (evName === "done") {
        flushLiveMarkdown.cancel();
        donePayload = payload;
      }
    };

    await readSSEStream(resp, handleEvent);

    if (donePayload) {
      const payload = donePayload;
      flushLiveMarkdown.cancel();
      liveTurn.id = payload.turn_id;
      liveTurn.is_pinned = false;
      ui.wrap.dataset.turnId = payload.turn_id;
      liveTurn.status = payload.status;
      liveTurn.model = payload.model || liveTurn.model || "";
      liveTurn.level = payload.level || liveTurn.level;
      liveTurn.tutor_mode = payload.tutor_mode || liveTurn.tutor_mode;
      stopLiveIndicators();
      liveTurn.response_md = payload.response || liveTurn.response_md;
      liveTurn.proposals = Array.isArray(payload.proposals) ? payload.proposals : [];
      liveTurn.steps = payload.steps || liveTurn.steps;
      liveTurn.error = payload.error || "";
      liveTurn.duration_seconds = payload.duration_seconds || 0;
      liveTurn.input_tokens = payload.usage?.input_tokens || 0;
      liveTurn.output_tokens = payload.usage?.output_tokens || 0;

      ui.renderSteps(liveTurn.steps);
      if (liveTurn.error && !liveTurn.response_md) {
        ui.prose.replaceChildren();
        const errP = document.createElement("p");
        errP.className = "error-banner";
        errP.textContent = liveTurn.error;
        ui.prose.append(errP);
      } else {
        renderProseSafe(ui.prose, liveTurn.response_md, { isFinal: true });
      }
      ui.renderProposals?.(liveTurn.proposals);
      ui.updateFooter(liveTurn, { isLatest: true });
      keepTurnTopInView();

      const prevByPath = new Map(state.artifacts.map((a) => [a.path, a.updated_at]));
      state.artifacts = payload.artifacts || [];
      if (payload.mistakes_summary) {
        state.mistakesSummary = payload.mistakes_summary;
        state.mistakesNeedsRefresh = true;
      }
      state.artifactToken = payload.artifact_token || state.artifactToken;

      if (payload.open_artifact_path) {
        const targetArt = state.artifacts.find((a) => a.path === payload.open_artifact_path);
        await openPreview(
          payload.open_artifact_path,
          targetArt?.title || "",
          targetArt?.updated_at || Date.now(),
          { force: true },
        );
        if (doneToast) showToast(doneToast, { tone: "ok" });
      } else if (state.artifacts.length > 0) {
        const newest = state.artifacts[0];
        const activeItem = state.artifacts.find((a) => a.path === state.activePreviewPath);
        if (!state.activePreviewPath || !prevByPath.has(newest.path)) {
          await openPreview(newest.path, newest.title, newest.updated_at, { force: true });
        } else if (activeItem && activeItem.updated_at !== prevByPath.get(state.activePreviewPath)) {
          state.artifactContext = "";
          els.artifactFrame.src = previewUrl(state.activePreviewPath, activeItem.updated_at);
        }
      }
      renderArtifacts();
      state.turns.push(liveTurn);
      const listed = state.topics.find((t) => t.id === state.activeTopicId);
      if (listed) {
        listed.turn_count = state.turns.length;
        listed.updated_at = new Date().toISOString();
        renderTopicList();
      }
      renderPinnedTrigger();
      updateComposerPlaceholder();
      refreshMemberQuota();
    }
    return true;
  } catch (err) {
    flushLiveMarkdown.cancel();
    liveTurn.status = "ERROR";
    liveTurn.error = err.message || "Request failed.";
    ui.prose.replaceChildren();
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = liveTurn.error;
    ui.prose.append(errP);
    ui.updateFooter(liveTurn, { isLatest: true });
    return false;
  } finally {
    flushLiveMarkdown.cancel();
    els.chatScroll.removeEventListener("wheel", disableAutoScroll);
    els.chatScroll.removeEventListener("touchmove", disableAutoScroll);
    stopLiveIndicators();
    state.streaming = false;
    syncComposerBusyControls();
    els.stopBtn.hidden = true;
    syncRetryButtonsState();
    try {
      const topicsRes = await api("/api/topics");
      state.topics = topicsRes.topics;
      renderTopicList();
    } catch { /* ignore */ }
  }
}

export async function sendPrompt(promptText, opts = {}) {
  if (!state.activeTopicId) return;
  const prompt = promptText.trim();
  if (!prompt) return;
  if (state.streaming || state.bgRunning) {
    showToast("Wait for the current response to finish first.");
    return;
  }

  const attachments = Array.isArray(opts.attachments) ? [...opts.attachments] : [...state.pendingAttachments];
  if (!Array.isArray(opts.attachments)) {
    state.pendingAttachments = [];
    renderPendingAttachments();
  }

  await streamTurnRequest({
    url: `/api/topics/${state.activeTopicId}/turns`,
    body: {
      prompt,
      attachments,
      artifact_context: state.artifactContext || "",
    },
    initialPrompt: prompt,
    attachments,
    fromArtifact: Boolean(opts.fromArtifact),
  });
}
