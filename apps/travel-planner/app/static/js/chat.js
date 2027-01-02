import {
  initChatAutoScroll,
  initChatComposer,
  rafThrottle,
  readSSEStream,
  renderProposalCard,
  renderTurnFooter,
  tbIcon,
} from "toolbox-ui";
import { makeUiIcon } from "../travel_utils.js";
import { apiFetch, apiJson } from "./api.js";
import { refreshMemberQuota } from "./auth.js";
import {
  activeSpeakerBanner,
  announceToast,
  chatScroll,
  composerForm,
  copyTextToClipboard,
  pendingAttachEl,
  promptInput,
  renderTravelMarkdown,
  sendBtn,
  setChatBadgeCount,
  showToast,
  starterCards,
  stopBtn,
  turnListEl,
  uploadStatus,
} from "./dom.js";
import {
  fileTypeBadgeText,
  modelLabelFor,
  normalizeScreenshotFile,
  state,
} from "./state.js";

const GUARDED_FENCE_TAGS = ["plan_updates", "travel-proposal", "artifact", "json"];
const TRAVEL_JSON_KEY_RE = /"(?:template_type|schedule_items|booking_status|plan_updates|decisions|confirmed_plans|day_plan_proposal)"/i;

/** @type {Record<string, (...args: any[]) => any>} */
const chatHandlers = {
  renderTripsHub: () => {},
  renderTripHeaderAndDetails: () => {},
  renderTripTabs: () => {},
  renderSidebarArtifacts: () => {},
  renderUploads: () => {},
  renderPendingUpdates: () => {},
  renderBoardPane: () => {},
  applyScheduleBundle: () => {},
  setActiveTripTab: () => {},
  ensureTripSelected: async () => false,
};

let composerCtrl = null;

export function configureChatHandlers(handlers = {}) {
  Object.assign(chatHandlers, handlers);
}

export function getComposerCtrl() {
  return composerCtrl;
}

export function sanitizeTravelStreamMarkdown(rawText, { isFinal = false } = {}) {
  const src = String(rawText || "");
  const collapsedBlocks = [];
  let buildingStructured = false;

  const completeRe = /```(plan_updates|travel-proposal|artifact|json)(?:[ \t]*(?:\r?\n|\{))[\s\S]*?```/gi;
  let cleaned = src.replace(completeRe, (match, tagRaw) => {
    const tag = String(tagRaw || "").toLowerCase();
    const isTravelBlock = tag !== "json" || TRAVEL_JSON_KEY_RE.test(match);
    if (isTravelBlock) {
      collapsedBlocks.push(match);
      return "";
    }
    return match;
  });

  const openRe = /```(plan_updates|travel-proposal|artifact|json)(?:[ \t]*(?:\r?\n|\{|$))/i;
  const openIdx = cleaned.search(openRe);
  if (openIdx !== -1) {
    const tail = cleaned.slice(openIdx);
    const openMatch = tail.match(openRe);
    const tag = String(openMatch?.[1] || "").toLowerCase();
    if (isFinal) {
      if (tag !== "json" || TRAVEL_JSON_KEY_RE.test(tail)) {
        collapsedBlocks.push(tail);
        cleaned = cleaned.slice(0, openIdx);
      }
    } else {
      buildingStructured = true;
      cleaned = cleaned.slice(0, openIdx);
    }
  } else if (!isFinal) {
    const lower = cleaned.toLowerCase();
    let bestHold = 0;
    for (const tag of GUARDED_FENCE_TAGS) {
      const marker = `\`\`\`${tag}`;
      const maxLen = Math.min(marker.length, cleaned.length);
      for (let k = maxLen; k >= 1; k -= 1) {
        if (marker.startsWith(lower.slice(-k))) {
          if (k > bestHold) bestHold = k;
          if (k >= Math.min(6, marker.length)) buildingStructured = true;
          break;
        }
      }
    }
    if (bestHold > 0) {
      cleaned = cleaned.slice(0, cleaned.length - bestHold);
    }
  }

  return {
    text: cleaned.trimEnd(),
    buildingStructured,
    collapsedBlocks,
  };
}

export function narrateToolStep(step) {
  if (!step) return "Researching trip details…";
  const tool = String(step.tool || "").toLowerCase();
  const detail = String(step.detail || "").trim();
  const detailLow = detail.toLowerCase();

  if (tool.includes("search_web") || tool.includes("web_search")) {
    return detail ? `Searching: ${detail.slice(0, 64)}` : "Searching the web…";
  }
  if (tool.includes("read_url") || tool.includes("fetch")) {
    return "Reading travel reference page…";
  }
  if (tool.includes("read_file") || tool.includes("view_file")) {
    if (detailLow.includes("trip_state.json")) return "Reviewing trip state & votes…";
    if (detailLow.includes("chat_transcript")) return "Catching up on group chat…";
    if (detailLow.includes("uploads/")) return "Inspecting uploaded file…";
    if (detailLow.includes("artifacts/")) return "Reviewing existing stage board…";
    return "Reading trip workspace…";
  }
  if (tool.includes("write") || tool.includes("edit") || tool.includes("replace")) {
    if (detailLow.includes("plan_updates.json")) return "Saving confirmed trip details…";
    if (detailLow.includes("artifacts/")) return "Building structured stage board…";
    return "Updating trip workspace…";
  }
  if (tool.includes("find") || tool.includes("grep") || tool.includes("list")) {
    return "Checking workspace files…";
  }
  return "Researching trip details…";
}

export function createLiveTurnController(renderBubbleFn) {
  const startedAt = Date.now();
  let elapsedTimer = null;

  const scheduleRender = rafThrottle(() => {
    renderBubbleFn({ elapsedSec: Math.max(0, Math.round((Date.now() - startedAt) / 1000)) });
  });

  const startElapsed = (onTick) => {
    elapsedTimer = window.setInterval(() => {
      onTick(Math.max(0, Math.round((Date.now() - startedAt) / 1000)));
    }, 1000);
  };

  const cancelRender = () => {
    scheduleRender.cancel();
  };

  const finish = () => {
    scheduleRender.cancel();
    if (elapsedTimer !== null) {
      window.clearInterval(elapsedTimer);
      elapsedTimer = null;
    }
  };

  return { scheduleRender, cancelRender, startElapsed, finish };
}

export function clearStreamingControllers() {
  for (const rec of state.streamingTurns.values()) {
    rec.controller?.finish();
  }
  state.streamingTurns.clear();
  if (state.scrollController) {
    state.scrollController.destroy();
    state.scrollController = null;
  }
}

export function renderAssistantContent(mdWrap, pendingHost, rawMarkdown, { isFinal = false } = {}) {
  const { text, buildingStructured, collapsedBlocks } = sanitizeTravelStreamMarkdown(rawMarkdown, { isFinal });
  if (text) {
    renderTravelMarkdown(mdWrap, text);
  } else {
    mdWrap.replaceChildren();
  }

  if (pendingHost) {
    pendingHost.replaceChildren();
    if (!isFinal && buildingStructured) {
      const card = document.createElement("article");
      card.className = "tb-proposal proposal-card proposal-pending";
      card.dataset.state = "building";
      const head = document.createElement("div");
      head.className = "tb-proposal-head";
      const spinner = document.createElement("progress");
      spinner.className = "tb-spinner tb-spinner-sm";
      spinner.setAttribute("aria-label", "Formatting structured travel data");
      const label = document.createElement("strong");
      label.className = "tb-proposal-title";
      label.textContent = "Formatting structured travel data…";
      head.append(spinner, label);
      card.append(head);
      pendingHost.append(card);
    }
  }

  if (isFinal && collapsedBlocks.length) {
    for (const block of collapsedBlocks) {
      const det = document.createElement("details");
      det.className = "proposal-malformed tb-proposal-malformed";
      const sum = document.createElement("summary");
      sum.textContent = "Structured data block (hidden)";
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      code.textContent = block;
      pre.append(code);
      det.append(sum, pre);
      mdWrap.append(det);
    }
  }

  return { hasVisibleText: Boolean(text), buildingStructured };
}

export function attachStreamingTurnRecord(turnId, elNode, initialBuffer = "", initialSteps = []) {
  const prevRec = state.streamingTurns.get(turnId);
  if (prevRec) prevRec.controller?.finish();
  if (!state.scrollController) {
    state.scrollController = initChatAutoScroll(chatScroll);
  } else {
    state.scrollController.reset();
  }

  const mdEl = elNode.querySelector(".md-body");
  const pendingHost = elNode.querySelector(".pending-proposal-host");
  const liveActivityEl = elNode.querySelector(".chat-live-activity");
  const liveTextEl = elNode.querySelector(".chat-live-text");
  const liveElapsedEl = elNode.querySelector(".chat-live-elapsed");
  const stepsDetails = elNode.querySelector(".tb-tool-trace");
  const stepsSummary = elNode.querySelector(".tb-tool-trace summary");
  const stepsList = elNode.querySelector(".step-list");

  const rec = {
    el: elNode,
    mdEl,
    pendingHost,
    liveActivityEl,
    liveTextEl,
    liveElapsedEl,
    stepsDetails,
    stepsSummary,
    stepsList,
    buffer: initialBuffer,
    steps: [...initialSteps],
    hasProse: Boolean(initialBuffer && initialBuffer.trim()),
    controller: null,
  };

  const controller = createLiveTurnController(() => {
    const { hasVisibleText, buildingStructured } = renderAssistantContent(
      rec.mdEl,
      rec.pendingHost,
      rec.buffer,
      { isFinal: false },
    );
    if (rec.liveTextEl) {
      if (buildingStructured) {
        rec.liveTextEl.textContent = "Preparing structured update…";
      } else if (hasVisibleText) {
        rec.liveTextEl.textContent = "Writing response…";
      }
    }
    if (hasVisibleText && rec.stepsDetails && rec.stepsDetails.open) {
      rec.stepsDetails.open = false;
    }
    state.scrollController?.scrollToBottom();
  });

  controller.startElapsed((sec) => {
    if (rec.liveElapsedEl) rec.liveElapsedEl.textContent = `${sec}s`;
  });

  rec.controller = controller;
  state.streamingTurns.set(turnId, rec);
  return rec;
}

export function renderTurns() {
  turnListEl.replaceChildren();
  clearStreamingControllers();
  const turns = state.tripDetail?.turns || [];
  starterCards.hidden = turns.length > 0;
  setChatBadgeCount(turns.length);

  turns.forEach((t, idx) => {
    const elNode = createTurnElement(t, { isLatest: idx === turns.length - 1 });
    turnListEl.append(elNode);
    if (t.status === "RUNNING") {
      attachStreamingTurnRecord(t.id, elNode, t.response_md || "", t.steps || []);
    }
  });
  chatScroll.scrollTop = chatScroll.scrollHeight;
}

export function createTurnElement(turn, { isLatest = false } = {}) {
  const wrap = document.createElement("article");
  wrap.className = "turn-block";
  wrap.dataset.turnId = turn.id;

  const userBubble = document.createElement("div");
  userBubble.className = "msg-user";
  const meta = document.createElement("div");
  meta.className = "msg-meta";
  const who = document.createElement("strong");
  who.textContent = turn.user_name || turn.user_email || "Traveler";
  const badge = document.createElement("span");
  badge.textContent = `· ${turn.stage_context || "trip"}`;
  meta.append(who, badge);
  const promptEl = document.createElement("div");
  promptEl.className = "msg-prompt";
  promptEl.textContent = turn.user_prompt || turn.display_prompt || "";
  userBubble.append(meta, promptEl);

  const attachments = Array.isArray(turn.attachments) ? turn.attachments.filter(Boolean) : [];
  if (attachments.length && state.activeTripId) {
    const attachRow = document.createElement("div");
    attachRow.className = "msg-attachments";
    for (const fname of attachments) {
      const link = document.createElement("a");
      link.className = "msg-attach-chip";
      link.href = `/api/trips/${encodeURIComponent(state.activeTripId)}/uploads/${encodeURIComponent(fname)}`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      const lbl = document.createElement("span");
      lbl.textContent = fname;
      link.append(tbIcon("download", "sm"), lbl);
      attachRow.append(link);
    }
    userBubble.append(attachRow);
  }
  wrap.append(userBubble);

  const asst = document.createElement("div");
  asst.className = "msg-assistant";

  if (turn.status === "RUNNING") {
    const liveBar = document.createElement("div");
    liveBar.className = "chat-live-activity";
    liveBar.setAttribute("role", "status");
    liveBar.setAttribute("aria-live", "polite");
    const liveMain = document.createElement("span");
    liveMain.className = "chat-live-main";
    const spinner = document.createElement("progress");
    spinner.className = "tb-spinner tb-spinner-sm";
    spinner.setAttribute("aria-label", "Working");
    const liveText = document.createElement("span");
    liveText.className = "chat-live-text";
    liveText.textContent = (turn.steps && turn.steps.length)
      ? narrateToolStep(turn.steps[turn.steps.length - 1])
      : "Thinking…";
    liveMain.append(spinner, liveText);
    const liveElapsed = document.createElement("span");
    liveElapsed.className = "muted-small num chat-live-elapsed";
    liveElapsed.textContent = "0s";
    liveBar.append(liveMain, liveElapsed);
    asst.append(liveBar);
  }

  const stepsWrap = document.createElement("details");
  stepsWrap.className = "tb-tool-trace";
  stepsWrap.hidden = !(turn.steps && turn.steps.length);
  if (turn.status === "RUNNING" && turn.steps?.length && !turn.response_md) {
    stepsWrap.open = true;
  }
  const summary = document.createElement("summary");
  summary.textContent = `Research steps (${(turn.steps || []).length})`;
  const ul = document.createElement("ul");
  ul.className = "tb-tool-body step-list";
  for (const s of turn.steps || []) {
    const li = document.createElement("li");
    li.className = "step-row";
    li.textContent = `${s.tool}${s.detail ? `: ${s.detail}` : ""}`;
    ul.append(li);
  }
  stepsWrap.append(summary, ul);

  const mdWrap = document.createElement("div");
  mdWrap.className = "md-body chat-md";
  const pendingHost = document.createElement("div");
  pendingHost.className = "pending-proposal-host";
  const proposalsHost = document.createElement("div");
  proposalsHost.className = "chat-proposals";

  if (turn.response_md) {
    renderAssistantContent(mdWrap, pendingHost, turn.response_md, { isFinal: turn.status !== "RUNNING" });
  } else if (turn.error) {
    mdWrap.textContent = `Error: ${turn.error}`;
  }
  if (Array.isArray(turn.proposals) && turn.proposals.length) {
    renderTripProposalsHost(proposalsHost, turn.proposals);
  }

  asst.append(stepsWrap, mdWrap, pendingHost, proposalsHost);
  if (turn.status !== "RUNNING") {
    renderTurnFooterAndActions(asst, turn, { isLatest });
  }
  wrap.append(asst);
  return wrap;
}

function renderTripProposalsHost(host, list = []) {
  if (!host) return;
  host.replaceChildren();
  const tripId = state.activeTripId;
  if (!tripId || !Array.isArray(list) || !list.length) return;
  for (const prop of list) {
    if (!prop || typeof prop !== "object") continue;
    const card = renderProposalCard(prop, {
      onApply: async (p) => {
        const selectedDeck = String(p?._selectedDeck || "").trim();
        const res = await apiJson(`/api/trips/${encodeURIComponent(tripId)}/proposals/apply`, {
          method: "POST",
          body: JSON.stringify({
            proposal_id: p.id || "",
            proposal: p,
            ...(selectedDeck ? { payload_overrides: { deck: selectedDeck } } : {}),
          }),
        });
        if (res?.proposal) Object.assign(prop, res.proposal);
      },
      onDismiss: async (p) => {
        if (!p?.id) return;
        const res = await apiJson(`/api/trips/${encodeURIComponent(tripId)}/proposals/dismiss`, {
          method: "POST",
          body: JSON.stringify({ proposal_id: p.id }),
        });
        if (res?.proposal) Object.assign(prop, res.proposal);
      },
      onUndo: async (p) => {
        if (!p?.id) return;
        const res = await apiJson(`/api/trips/${encodeURIComponent(tripId)}/proposals/undo`, {
          method: "POST",
          body: JSON.stringify({ proposal_id: p.id }),
        });
        if (res?.proposal) Object.assign(prop, res.proposal);
      },
    });
    host.append(card);
  }
}

export async function retryTurn(turn) {
  if (!state.activeTripId || !turn?.user_prompt || sendBtn.disabled) return;
  try {
    await consumeSsePost(`/api/trips/${encodeURIComponent(state.activeTripId)}/turns`, {
      prompt: turn.user_prompt,
      attachments: Array.isArray(turn.attachments) ? turn.attachments : [],
      stage_context: turn.stage_context || state.activeStage,
      viewing_context: getViewingContext(),
    });
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

export function renderTurnFooterAndActions(asstEl, turn, { isLatest = false } = {}) {
  if (!asstEl || !turn) return;
  asstEl.querySelector(".chat-msg-actions")?.remove();

  const cleanText = turn.response_md
    ? sanitizeTravelStreamMarkdown(turn.response_md, { isFinal: true }).text
    : "";
  const canCopy = Boolean(cleanText);
  const canRetry = Boolean(turn.user_prompt) && (isLatest || turn.status === "ERROR" || Boolean(turn.error));
  const modelLabel = turn.model ? modelLabelFor(turn.model) : "";
  const hasMeta = Boolean(modelLabel || turn.duration_seconds);

  if (!canCopy && !canRetry && !hasMeta) return;

  const bar = renderTurnFooter({
    text: cleanText,
    model: modelLabel,
    onCopy: async (txt) => {
      await copyTextToClipboard(txt);
      announceToast("Copied response to clipboard", false);
    },
    onRetry: canRetry ? () => retryTurn(turn) : null,
  });

  const buttons = bar.querySelectorAll("button");
  if (!canCopy && buttons[0]) {
    buttons[0].remove();
  }
  const retryBtn = canRetry ? bar.querySelectorAll("button")[canCopy ? 1 : 0] : null;
  if (retryBtn) {
    retryBtn.classList.add("chat-retry-btn");
    retryBtn.dataset.turnError = (turn.status === "ERROR" || turn.error) ? "1" : "0";
    retryBtn.disabled = sendBtn.disabled;
    retryBtn.setAttribute("aria-label", "Retry this prompt");
  }
  if (turn.duration_seconds) {
    const dur = document.createElement("span");
    dur.className = "muted-small num";
    dur.textContent = `${turn.duration_seconds}s`;
    const pill = bar.querySelector(".chat-model-pill");
    if (pill) bar.insertBefore(dur, pill);
    else bar.append(dur);
  }

  asstEl.append(bar);
}

export function updateRunningState(activeTurn) {
  const running = Boolean(activeTurn);
  sendBtn.disabled = running;
  for (const btn of /** @type {NodeListOf<HTMLButtonElement>} */ (turnListEl.querySelectorAll(".chat-retry-btn"))) {
    btn.disabled = running;
  }
  const isAdmin = state.me?.user?.role === "admin";
  const isSpeaker = Boolean(
    activeTurn && state.me?.user?.email && activeTurn.user_email === state.me.user.email,
  );
  stopBtn.hidden = !(running && (isAdmin || isSpeaker));
  if (running) {
    const name = activeTurn.user_name || activeTurn.user_email || "Someone";
    activeSpeakerBanner.textContent = `${name} is running an AI research turn…`;
    activeSpeakerBanner.hidden = false;
  } else {
    activeSpeakerBanner.hidden = true;
  }
}

export function handleTurnStarted(payload, { isMine }) {
  if (!state.tripDetail) return;
  if (state.streamingTurns.has(payload.turn_id) || state.tripDetail.turns.some((t) => t.id === payload.turn_id)) {
    if (isMine) state.liveTurnId = payload.turn_id;
    return;
  }
  starterCards.hidden = true;
  const turnStub = {
    id: payload.turn_id,
    seq: payload.seq,
    user_email: payload.user_email,
    user_name: payload.user_name,
    stage_context: payload.stage_context,
    user_prompt: payload.display_prompt,
    attachments: payload.attachments || [],
    response_md: "",
    steps: [],
    status: "RUNNING",
  };
  state.tripDetail.turns.push(turnStub);
  setChatBadgeCount(state.tripDetail.turns.length);

  const elNode = createTurnElement(turnStub);
  turnListEl.append(elNode);
  attachStreamingTurnRecord(payload.turn_id, elNode, "", []);
  state.scrollController?.scrollToBottom();

  if (isMine) state.liveTurnId = payload.turn_id;
  updateRunningState({
    turn_id: payload.turn_id,
    user_email: payload.user_email,
    user_name: payload.user_name,
  });
}

export function handleTurnDelta(payload) {
  const rec = state.streamingTurns.get(payload.turn_id);
  if (!rec) return;
  const delta = payload.text || "";
  if (!delta) return;
  rec.buffer += delta;
  if (!rec.hasProse && rec.buffer.trim()) {
    rec.hasProse = true;
    if (rec.stepsDetails) rec.stepsDetails.open = false;
  }
  rec.controller?.scheduleRender();
}

export function handleTurnStep(payload) {
  const rec = state.streamingTurns.get(payload.turn_id);
  if (!rec || !payload.step) return;
  const s = payload.step;
  const idx = rec.steps.findIndex((x) => x.index === s.index);
  if (idx >= 0) rec.steps[idx] = s;
  else rec.steps.push(s);
  rec.stepsDetails.hidden = false;
  if (!rec.hasProse) rec.stepsDetails.open = true;
  rec.stepsSummary.textContent = `Research steps (${rec.steps.length})`;
  rec.stepsList.replaceChildren();
  for (const st of rec.steps) {
    const li = document.createElement("li");
    li.className = "step-row";
    li.textContent = `${st.tool}${st.detail ? `: ${st.detail}` : ""}`;
    rec.stepsList.append(li);
  }
  if (rec.liveTextEl && !rec.hasProse) {
    rec.liveTextEl.textContent = narrateToolStep(s);
  }
  state.scrollController?.scrollToBottom();
}

export function handleTurnDone(payload) {
  if (state.completedTurnIds.has(payload.turn_id)) return;
  state.completedTurnIds.add(payload.turn_id);

  const rec = state.streamingTurns.get(payload.turn_id);
  const turnObj = state.tripDetail?.turns?.find((x) => x.id === payload.turn_id) || null;
  if (turnObj) {
    turnObj.status = payload.status;
    turnObj.response_md = payload.response || rec?.buffer || "";
    turnObj.proposals = Array.isArray(payload.proposals) ? payload.proposals : [];
    turnObj.error = payload.error || "";
    turnObj.steps = payload.steps || rec?.steps || [];
    if (payload.model) turnObj.model = payload.model;
    if (payload.duration_seconds) turnObj.duration_seconds = payload.duration_seconds;
  }

  if (rec) {
    rec.controller?.finish();
    rec.liveActivityEl?.remove();
    if (rec.stepsDetails) {
      rec.stepsDetails.open = false;
      const finalSteps = payload.steps || rec.steps;
      if (finalSteps.length) {
        rec.stepsDetails.hidden = false;
        rec.stepsSummary.textContent = `Research steps (${finalSteps.length})`;
        rec.stepsList.replaceChildren();
        for (const st of finalSteps) {
          const li = document.createElement("li");
          li.className = "step-row";
          li.textContent = `${st.tool}${st.detail ? `: ${st.detail}` : ""}`;
          rec.stepsList.append(li);
        }
      }
    }
    const finalText = payload.response || rec.buffer || "";
    if (finalText) {
      renderAssistantContent(rec.mdEl, rec.pendingHost, finalText, { isFinal: true });
    } else if (payload.error) {
      rec.pendingHost?.replaceChildren();
      rec.mdEl.textContent = `Error: ${payload.error}`;
    }
    const proposalsHost = rec.el.querySelector(".chat-proposals");
    if (proposalsHost) {
      renderTripProposalsHost(proposalsHost, Array.isArray(payload.proposals) ? payload.proposals : []);
    }
    // Remove Retry from earlier non-error turns now that a newer turn finished
    for (const prevRetry of turnListEl.querySelectorAll('.chat-retry-btn[data-turn-error="0"]')) {
      prevRetry.remove();
    }
    const asstEl = rec.el.querySelector(".msg-assistant");
    renderTurnFooterAndActions(
      asstEl,
      turnObj || {
        id: payload.turn_id,
        status: payload.status,
        response_md: finalText,
        error: payload.error || "",
        model: payload.model,
        duration_seconds: payload.duration_seconds,
      },
      { isLatest: true },
    );
    state.streamingTurns.delete(payload.turn_id);
    state.scrollController?.scrollToBottom();
  }
  if (state.streamingTurns.size === 0 && state.scrollController) {
    state.scrollController.destroy();
    state.scrollController = null;
  }
  if (state.liveTurnId === payload.turn_id) state.liveTurnId = "";

  if (state.tripDetail) {
    if (!rec) renderTurns();
    setChatBadgeCount(state.tripDetail.turns.length);
    if (Array.isArray(payload.artifacts)) {
      state.tripDetail.artifacts = payload.artifacts;
      chatHandlers.renderSidebarArtifacts();
    }
    if (payload.trip) {
      state.tripDetail.trip = payload.trip;
      const idx = state.trips.findIndex((x) => x.id === payload.trip.id);
      if (idx >= 0) state.trips[idx] = payload.trip;
      chatHandlers.renderTripsHub();
      chatHandlers.renderTripHeaderAndDetails();
    }
    if (payload.schedule_bundle) {
      chatHandlers.applyScheduleBundle(payload.schedule_bundle);
    }
    if (payload.plan_applied) {
      if (payload.plan_applied.current_stage) {
        state.activeStage = payload.plan_applied.current_stage;
        state.activeTab = payload.plan_applied.current_stage;
        if (state.activeStage === "schedule") state.scheduleSubTab = "timeline";
        chatHandlers.setActiveTripTab(state.activeStage, { pushHash: false, resetScroll: false });
      }
      showToast(`Trip plan updated: ${payload.plan_applied.summary}`);
    }
    if (Array.isArray(payload.pending_plan_updates)) {
      state.tripDetail.pending_plan_updates = payload.pending_plan_updates;
      chatHandlers.renderPendingUpdates();
      if (payload.pending_update_created) {
        showToast("Confirmed details queued for admin approval.");
      }
    }
    if (payload.open_artifact_id) {
      const opened = state.tripDetail.artifacts.find((a) => a.id === payload.open_artifact_id);
      if (opened) {
        state.activeStage = opened.stage;
        state.activeTab = opened.stage;
        state.activeArtifactId = opened.id;
        if (opened.stage === "schedule") state.scheduleSubTab = `art:${opened.id}`;
        chatHandlers.setActiveTripTab(opened.stage, { pushHash: false, resetScroll: false, preserveArtifactId: true });
      }
    }
  }
  updateRunningState(null);
  refreshMemberQuota();
}

export async function consumeSsePost(url, bodyObj) {
  const resp = await apiFetch(url, {
    method: "POST",
    body: JSON.stringify(bodyObj),
  });

  try {
    await readSSEStream(resp, (eventName, payload) => {
      if (eventName === "turn_started") handleTurnStarted(payload, { isMine: true });
      else if (eventName === "delta") handleTurnDelta(payload);
      else if (eventName === "step") handleTurnStep(payload);
      else if (eventName === "done") handleTurnDone(payload);
      else if (eventName === "error") {
        const errTurnId = payload.turn_id || state.liveTurnId;
        const activeRec = errTurnId ? state.streamingTurns.get(errTurnId) : null;
        activeRec?.controller?.cancelRender?.();
        showToast(payload.error || "Agent error", { tone: "danger" });
      }
    });
  } catch (err) {
    if (state.liveTurnId) {
      state.streamingTurns.get(state.liveTurnId)?.controller?.cancelRender?.();
    }
    throw err;
  } finally {
    if (state.liveTurnId) {
      const leftover = state.streamingTurns.get(state.liveTurnId);
      if (leftover) {
        leftover.controller?.finish();
        leftover.liveActivityEl?.remove();
        state.streamingTurns.delete(state.liveTurnId);
      }
      if (state.streamingTurns.size === 0 && state.scrollController) {
        state.scrollController.destroy();
        state.scrollController = null;
      }
      state.liveTurnId = "";
      updateRunningState(null);
    }
  }
}

export function getViewingContext() {
  if (!state.tripDetail) return "";
  const art = (state.tripDetail.artifacts || []).find((a) => a.id === state.activeArtifactId);
  if (art) return `Stage=${state.activeStage}, Open Board="${art.title}" (slug=${art.slug}, template=${art.template_type})`;
  return `Stage=${state.activeStage}`;
}

export function renderPendingAttachments() {
  pendingAttachEl.replaceChildren();
  pendingAttachEl.hidden = state.pendingAttachments.length === 0;
  const uploadMap = new Map((state.tripDetail?.uploads || []).map((u) => [u.filename, u]));
  for (const fname of state.pendingAttachments) {
    const chip = document.createElement("span");
    chip.className = "mini-chip";
    const meta = uploadMap.get(fname);
    if (meta?.mime_type?.startsWith("image/") && state.activeTripId) {
      const thumb = document.createElement("img");
      thumb.className = "attach-chip-thumb";
      thumb.src = `/api/trips/${encodeURIComponent(state.activeTripId)}/uploads/${encodeURIComponent(fname)}`;
      thumb.alt = "";
      chip.append(thumb);
    } else {
      const badge = document.createElement("span");
      badge.className = "file-type-badge";
      badge.textContent = fileTypeBadgeText(meta?.original_name || fname, meta?.mime_type);
      chip.append(badge);
    }
    const label = document.createElement("span");
    label.textContent = meta?.original_name || fname;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "btn-chip-close btn-icon-danger";
    rm.append(makeUiIcon("close", "ui-icon-sm"));
    rm.setAttribute("aria-label", `Remove ${meta?.original_name || fname}`);
    rm.addEventListener("click", () => {
      state.pendingAttachments = state.pendingAttachments.filter((f) => f !== fname);
      renderPendingAttachments();
    });
    chip.append(label, rm);
    pendingAttachEl.append(chip);
  }
}

export async function handleFileUpload(fileList, { attachToComposer = true } = {}) {
  if (!state.activeTripId || !fileList?.length) return;
  const form = new FormData();
  const titleHint = state.tripDetail?.trip?.title || "upload";
  for (const f of fileList) {
    form.append("files", normalizeScreenshotFile(f, titleHint));
  }
  uploadStatus.textContent = "Uploading…";
  try {
    const res = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/uploads`, {
      method: "POST",
      body: form,
    });
    if (Array.isArray(res.uploads) && state.tripDetail) {
      const existing = state.tripDetail.uploads || [];
      const seen = new Set(existing.map((x) => x.id));
      for (const u of res.uploads) {
        if (!seen.has(u.id)) existing.unshift(u);
      }
      state.tripDetail.uploads = existing;
      chatHandlers.renderUploads();
    }
    if (attachToComposer) {
      for (const u of res.uploads || []) {
        if (!state.pendingAttachments.includes(u.filename)) state.pendingAttachments.push(u.filename);
      }
      renderPendingAttachments();
    }
    const count = (res.uploads || []).length;
    uploadStatus.textContent = `Uploaded ${count} ${count === 1 ? "file" : "files"}`;
    setTimeout(() => { uploadStatus.textContent = ""; }, 2500);
  } catch (err) {
    uploadStatus.textContent = "";
    showToast(err.message, { tone: "danger" });
  }
}

export function wireFileDropzone(targetEl, { attachToComposer = true } = {}) {
  if (!targetEl) return;
  let depth = 0;
  const hasFiles = (ev) => Array.from(ev.dataTransfer?.types || []).includes("Files");
  targetEl.addEventListener("dragenter", (ev) => {
    if (!state.activeTripId || !hasFiles(ev)) return;
    ev.preventDefault();
    depth += 1;
    targetEl.classList.add("dropzone-active");
  });
  targetEl.addEventListener("dragover", (ev) => {
    if (!state.activeTripId || !hasFiles(ev)) return;
    ev.preventDefault();
    ev.dataTransfer.dropEffect = "copy";
  });
  targetEl.addEventListener("dragleave", (ev) => {
    if (!hasFiles(ev)) return;
    depth = Math.max(0, depth - 1);
    if (depth === 0) targetEl.classList.remove("dropzone-active");
  });
  targetEl.addEventListener("drop", async (ev) => {
    const files = ev.dataTransfer?.files;
    depth = 0;
    targetEl.classList.remove("dropzone-active");
    if (!state.activeTripId || !files?.length) return;
    ev.preventDefault();
    await handleFileUpload(files, { attachToComposer });
  });
}

export function initComposer() {
  composerCtrl = initChatComposer({
    textarea: promptInput,
    form: composerForm,
    onSubmit: async () => {
      if (!state.activeTripId) {
        const ok = await chatHandlers.ensureTripSelected();
        if (!ok || !state.activeTripId) return;
      }
      const prompt = promptInput.value.trim();
      if (!prompt) return;
      const attachments = [...state.pendingAttachments];
      promptInput.value = "";
      composerCtrl.resize();
      state.pendingAttachments = [];
      renderPendingAttachments();
      try {
        await consumeSsePost(`/api/trips/${encodeURIComponent(state.activeTripId)}/turns`, {
          prompt,
          attachments,
          stage_context: state.activeStage,
          viewing_context: getViewingContext(),
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    },
    onTablePaste: (mdTable) => {
      if (!state.activeTripId || document.querySelector("dialog[open]")) return;
      const start = promptInput.selectionStart ?? promptInput.value.length;
      const end = promptInput.selectionEnd ?? promptInput.value.length;
      const prefix = start > 0 && !promptInput.value.slice(0, start).endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${mdTable}\n`;
      promptInput.value = promptInput.value.slice(0, start) + insert + promptInput.value.slice(end);
      const pos = start + insert.length;
      promptInput.selectionStart = promptInput.selectionEnd = pos;
      composerCtrl.resize();
    },
    onPasteFiles: async (files) => {
      if (!state.activeTripId || document.querySelector("dialog[open]")) return;
      await handleFileUpload(files, { attachToComposer: true });
    },
  });
  return composerCtrl;
}
