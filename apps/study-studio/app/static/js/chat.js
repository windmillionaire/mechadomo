import {
  ariaNotify,
  copyText,
  rafThrottle,
  readSSEStream,
  scrollIntoViewSafe,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { api, tzHeaders } from "./api.js";
import { openPreview, renderArtifacts } from "./artifacts.js";
import { refreshMemberQuota } from "./auth.js";
import {
  closePopover,
  els,
  previewUrl,
  setMobileView,
  syncComposerBusyControls,
  syncRetryButtonsState,
  syncTutorModeControls,
  updateComposerPlaceholder,
} from "./dom.js";
import { firstCleanLine, renderProseSafe, sanitizeDefensiveStream } from "./markdown.js";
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
import { extractTurnProvenance, renderStudySheetView } from "./study_sheet.js";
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

export function renderPinnedPopover() {
  const btn = els.pinnedTurnsBtn;
  const countEl = els.pinnedTurnsCount;
  const list = els.pinnedTurnsList;
  if (!btn || !countEl || !list) return;
  list.replaceChildren();
  const pinned = state.activeTopicId ? (state.turns || []).filter((t) => Boolean(t.is_pinned)) : [];
  countEl.textContent = String(pinned.length);
  btn.hidden = pinned.length === 0;
  if (pinned.length === 0) {
    closePopover(els.pinnedTurnsPopover);
    return;
  }
  for (const t of pinned) {
    const li = document.createElement("li");
    const itemBtn = document.createElement("button");
    itemBtn.type = "button";
    itemBtn.className = "pinned-turn-item";
    const title = document.createElement("span");
    title.className = "pinned-turn-title";
    title.textContent = String(t.user_prompt || "Pinned explanation").replace(/\s+/g, " ").trim().slice(0, 80);
    const snippet = document.createElement("span");
    snippet.className = "pinned-turn-snippet";
    snippet.textContent = firstCleanLine(t.response_md || t.error || "");
    itemBtn.append(title);
    if (snippet.textContent) itemBtn.append(snippet);
    itemBtn.addEventListener("click", () => {
      closePopover(els.pinnedTurnsPopover);
      setMobileView("chat");
      scrollToAndHighlightTurn(t.id);
    });
    li.append(itemBtn);
    list.append(li);
  }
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

  const details = document.createElement("details");
  details.className = "tb-tool-trace";
  const summary = document.createElement("summary");
  let userToggledSteps = false;
  summary.addEventListener("click", () => { userToggledSteps = true; });
  details.addEventListener("toggle", () => {
    for (const provBtn of card.querySelectorAll("button.prov-badge[aria-expanded]")) {
      provBtn.setAttribute("aria-expanded", String(details.open));
    }
  });
  const stepsList = document.createElement("ol");
  stepsList.className = "tb-tool-body steps-list";
  details.append(summary, stepsList);

  const renderSteps = (steps) => {
    const deduped = [];
    const byIndex = new Map();
    for (const st of steps || []) {
      if (st && st.index !== undefined && st.index !== null) {
        if (byIndex.has(st.index)) {
          deduped[byIndex.get(st.index)] = st;
        } else {
          byIndex.set(st.index, deduped.length);
          deduped.push(st);
        }
      } else if (st) {
        deduped.push(st);
      }
    }
    details.hidden = deduped.length === 0;
    if (turn.status === "RUNNING" && deduped.length > 0 && !userToggledSteps && !(turn.response_md || "").trim()) {
      details.open = true;
    }
    summary.textContent = `Steps & tools (${deduped.length})`;
    stepsList.replaceChildren();
    for (const st of deduped) {
      const li = document.createElement("li");
      li.className = st.state === "ACTIVE"
        ? "step-active"
        : st.has_error
          ? "step-error"
          : "step-done";
      const base = st.detail ? `${st.tool}: ${st.detail}` : st.tool;
      const suffix = st.state === "ACTIVE"
        ? " …"
        : st.has_error
          ? " (error)"
          : st.duration
            ? ` · ${st.duration}s`
            : "";
      li.textContent = `${base}${suffix}`;
      stepsList.append(li);
    }
  };
  renderSteps(turn.steps || []);
  card.append(details);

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
  const collapseSteps = ({ respectUser = false } = {}) => {
    if (respectUser && userToggledSteps) return;
    details.open = false;
  };

  const footer = document.createElement("div");
  footer.className = "turn-footer";
  const metaWrap = document.createElement("div");
  metaWrap.className = "turn-meta";
  const actionsWrap = document.createElement("div");
  actionsWrap.className = "chat-msg-actions";

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "btn btn-ghost btn-sm";
  copyBtn.setAttribute("aria-label", "Copy response");
  const setCopyVisual = (copied) => {
    const span = document.createElement("span");
    span.textContent = copied ? "Copied" : "Copy";
    copyBtn.replaceChildren(tbIcon(copied ? "check" : "copy", "sm"), span);
  };
  setCopyVisual(false);
  let copyResetTimer = null;
  copyBtn.addEventListener("click", async () => {
    const clean = sanitizeDefensiveStream(turn.response_md || "", { isFinal: true }).text;
    const textToCopy = clean || turn.error || "";
    if (!textToCopy) return;
    try {
      await copyText(textToCopy);
      setCopyVisual(true);
      ariaNotify("Copied response to clipboard");
      clearTimeout(copyResetTimer);
      copyResetTimer = setTimeout(() => setCopyVisual(false), 1600);
    } catch {
      showToast("Could not copy to clipboard.", { tone: "warm" });
    }
  });

  const pinBtn = document.createElement("button");
  pinBtn.type = "button";
  pinBtn.className = "btn btn-ghost btn-sm chat-pin-btn";
  const syncPinBtn = (isPinned) => {
    const pinned = Boolean(isPinned);
    pinBtn.setAttribute("aria-pressed", pinned ? "true" : "false");
    const span = document.createElement("span");
    span.textContent = pinned ? "Pinned" : "Pin";
    pinBtn.replaceChildren(tbIcon("pin", "sm"), span);
    pinBtn.setAttribute("aria-label", pinned ? "Unpin this explanation" : "Pin this explanation");
    wrap.classList.toggle("is-pinned", pinned);
  };
  syncPinBtn(turn.is_pinned);
  pinBtn.addEventListener("click", async () => {
    if (!state.activeTopicId || !turn.id || turn.id === "live") return;
    const nextPinned = !turn.is_pinned;
    pinBtn.disabled = true;
    try {
      const res = await api(`/api/topics/${state.activeTopicId}/turns/${encodeURIComponent(turn.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ is_pinned: nextPinned }),
      });
      const updatedPinned = Boolean(res?.turn?.is_pinned ?? nextPinned);
      turn.is_pinned = updatedPinned;
      const stored = state.turns.find((x) => x.id === turn.id);
      if (stored) stored.is_pinned = updatedPinned;
      syncPinBtn(updatedPinned);
      renderPinnedPopover();
      renderArtifacts();
      if (state.activePreviewPath === STUDY_SHEET_PATH) {
        renderStudySheetView();
      }
      ariaNotify(updatedPinned ? "Pinned explanation" : "Removed pin");
    } catch (err) {
      showToast(err.message || "Could not update pin.", { tone: "danger" });
    } finally {
      pinBtn.disabled = false;
    }
  });

  const retryBtn = document.createElement("button");
  retryBtn.type = "button";
  retryBtn.className = "btn btn-ghost btn-sm chat-retry-btn";
  const retrySpan = document.createElement("span");
  retrySpan.textContent = "Retry";
  retryBtn.append(tbIcon("retry", "sm"), retrySpan);
  retryBtn.setAttribute("aria-label", "Retry this prompt");
  retryBtn.addEventListener("click", async () => {
    if (state.streaming || state.bgRunning) return;
    const prompt = String(turn.user_prompt || "").trim();
    if (!prompt) return;
    const validFiles = new Set(state.uploads.map((u) => u.filename));
    const reattach = (turn.attachments || []).filter((name) => validFiles.has(name));
    await sendPrompt(prompt, { attachments: reattach });
  });

  const updateFooter = (t, { isLatest = false } = {}) => {
    metaWrap.replaceChildren();
    actionsWrap.replaceChildren();
    card.classList.toggle("coach-turn", String(t.tutor_mode || "").toLowerCase() === "coach");

    const finalized = t.status !== "RUNNING";
    if (finalized) {
      const prov = extractTurnProvenance(t);
      const toggleTrace = () => {
        if (details.hidden) return;
        userToggledSteps = true;
        details.open = !details.open;
      };
      if (prov.pythonVerified) {
        const pyBtn = document.createElement("button");
        pyBtn.type = "button";
        pyBtn.className = "prov-badge prov-badge-ok";
        pyBtn.title = "Click to inspect the Python verification step";
        pyBtn.setAttribute("aria-expanded", String(details.open));
        const pySpan = document.createElement("span");
        pySpan.textContent = "Python verified";
        pyBtn.append(tbIcon("check", "sm"), pySpan);
        pyBtn.addEventListener("click", toggleTrace);
        metaWrap.append(pyBtn);
      }
      if (prov.filesReadCount > 0) {
        const filesBtn = document.createElement("button");
        filesBtn.type = "button";
        filesBtn.className = "prov-badge";
        filesBtn.title = `Click to inspect uploaded file reads (${prov.filesRead.join(", ")})`;
        filesBtn.setAttribute("aria-expanded", String(details.open));
        const fSpan = document.createElement("span");
        fSpan.textContent = prov.filesReadLabel;
        filesBtn.append(tbIcon("upload", "sm"), fSpan);
        filesBtn.addEventListener("click", toggleTrace);
        metaWrap.append(filesBtn);
      }

      const lvlLabel = formatStudyLevelLabel(t.level);
      const isCoachTurn = String(t.tutor_mode || "").toLowerCase() === "coach";
      if (isCoachTurn) {
        const modeBadge = document.createElement("span");
        modeBadge.className = "prov-badge prov-badge-accent";
        modeBadge.textContent = lvlLabel ? `Coach · ${lvlLabel}` : "Coach";
        metaWrap.append(modeBadge);
      } else if (lvlLabel) {
        const lvlBadge = document.createElement("span");
        lvlBadge.className = "prov-badge";
        lvlBadge.textContent = lvlLabel;
        metaWrap.append(lvlBadge);
      }
    }

    const modelLabel = formatModelLabel(t.model);
    if (modelLabel) {
      const modelPill = document.createElement("span");
      modelPill.className = "chat-model-pill";
      modelPill.textContent = modelLabel;
      metaWrap.append(modelPill);
    }

    const parts = [];
    if (t.duration_seconds) parts.push(`${Number(t.duration_seconds).toFixed(1)}s`);
    const totalTok = (t.input_tokens || 0) + (t.output_tokens || 0);
    if (totalTok) parts.push(`${totalTok.toLocaleString()} tokens`);
    if (parts.length) {
      const statsSpan = document.createElement("span");
      statsSpan.className = "num";
      statsSpan.textContent = parts.join(" · ");
      metaWrap.append(statsSpan);
    }

    if (finalized) {
      if (t.id && t.id !== "live") {
        syncPinBtn(t.is_pinned);
        actionsWrap.append(pinBtn);
      }
      if ((t.response_md || "").trim() || (t.error || "").trim()) {
        actionsWrap.append(copyBtn);
      }
      const isFailed = t.status === "ERROR" || Boolean(t.error);
      if ((isFailed || isLatest) && (t.user_prompt || "").trim()) {
        retryBtn.disabled = state.streaming || state.bgRunning;
        actionsWrap.append(retryBtn);
      }
    }

    footer.replaceChildren();
    if (metaWrap.childNodes.length) footer.append(metaWrap);
    if (actionsWrap.childNodes.length) footer.append(actionsWrap);
    footer.hidden = footer.childNodes.length === 0;
  };
  updateFooter(turn, { isLatest: Boolean(turn._isLatest) });
  card.append(footer);

  wrap.append(card);
  return { wrap, promptText, prose, renderSteps, updateFooter, setLiveStatus, collapseSteps };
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
  renderPinnedPopover();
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
        state.mistakesSummary = polled.mistakes_summary ?? state.mistakesSummary;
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
          ui.collapseSteps({ respectUser: true });
        }
        refreshLiveStatus();
        flushLiveMarkdown();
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
      liveTurn.model = payload.model || liveTurn.model || els.modelSelect.value;
      liveTurn.level = payload.level || liveTurn.level;
      liveTurn.tutor_mode = payload.tutor_mode || liveTurn.tutor_mode;
      stopLiveIndicators();
      liveTurn.response_md = payload.response || liveTurn.response_md;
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
      renderPinnedPopover();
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
      model: els.modelSelect.value,
      effort: els.effortSelect.value,
    },
    initialPrompt: prompt,
    attachments,
    fromArtifact: Boolean(opts.fromArtifact),
  });
}
