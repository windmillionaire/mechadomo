/* Personal Toolbox Shared UI Chassis — D9 Advisor Shell, Resizer, Zero-Leak Proposals & Composer */

import { tbIcon } from "./icons.js";
import { copyText, renderMarkdown } from "./markdown.js";
import { animateExit, rafThrottle } from "./motion.js";
import { showToast } from "./toast.js";

function escapeRegExp(value) {
  return String(value || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function isEditableElement(target) {
  if (!target) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || Boolean(target.isContentEditable);
}

/**
 * Initialize a 1px hairline split-pane resizer (Group A pixel width or Group B Studio %).
 * Enforces touch-action: none, pointer capture + pointercancel, keyboard arrows/Home/End,
 * dblclick reset, and localStorage persistence.
 */
export function initPaneResizer({
  resizer,
  container,
  cssVar = "--advisor-width",
  storageKey = "",
  minPx = 340,
  maxRatio = 0.72,
  minMainPx = 360,
  defaultWidth = null,
  mode = "pixels",
  minPct = 32,
  maxPct = 68,
  defaultPct = 50,
  onResize = null,
} = {}) {
  if (!resizer || !container) {
    return { reset() {}, setValue() {}, destroy() {} };
  }

  resizer.style.touchAction = "none";

  function clampPixels(px) {
    const total = container.getBoundingClientRect().width || window.innerWidth || 1200;
    const maxPx = Math.max(460, Math.min(Math.floor(maxRatio * total), total - minMainPx));
    return Math.round(Math.max(minPx, Math.min(maxPx, px)));
  }

  function clampPct(pct) {
    return Math.round(Math.max(minPct, Math.min(maxPct, pct)));
  }

  function applyValue(val, persist = true) {
    if (mode === "percent") {
      const clamped = clampPct(val);
      container.style.setProperty(cssVar, String(clamped));
      resizer.setAttribute("aria-valuenow", String(clamped));
      resizer.setAttribute("aria-valuemin", String(minPct));
      resizer.setAttribute("aria-valuemax", String(maxPct));
      if (persist && storageKey) {
        try {
          localStorage.setItem(storageKey, String(clamped));
        } catch {
          // ignore storage quota errors
        }
      }
      if (typeof onResize === "function") onResize(clamped);
      return clamped;
    }

    const clamped = clampPixels(val);
    container.style.setProperty(cssVar, `${clamped}px`);
    resizer.setAttribute("aria-valuenow", String(clamped));
    resizer.setAttribute("aria-valuemin", String(minPx));
    if (persist && storageKey) {
      try {
        localStorage.setItem(storageKey, String(clamped));
      } catch {
        // ignore storage quota errors
      }
    }
    if (typeof onResize === "function") onResize(clamped);
    return clamped;
  }

  function reset() {
    if (storageKey) {
      try {
        localStorage.removeItem(storageKey);
      } catch {
        // ignore
      }
    }
    if (mode === "percent") {
      applyValue(defaultPct, false);
    } else if (defaultWidth) {
      applyValue(defaultWidth, false);
    } else {
      container.style.removeProperty(cssVar);
      resizer.removeAttribute("aria-valuenow");
      if (typeof onResize === "function") onResize(null);
    }
  }

  // Restore saved width on init
  if (storageKey) {
    try {
      const saved = Number(localStorage.getItem(storageKey));
      if (Number.isFinite(saved) && saved > 0) {
        applyValue(saved, false);
      }
    } catch {
      // ignore
    }
  }

  let activePointerId = null;
  let dragRect = null;
  let lastDraggedValue = null;

  function persistValue(val) {
    if (!storageKey || val === null || !Number.isFinite(val)) return;
    try {
      localStorage.setItem(storageKey, String(val));
    } catch {
      // ignore storage quota errors
    }
  }

  const applyDragClientX = rafThrottle((clientX) => {
    const rect = dragRect && dragRect.width > 0 ? dragRect : container.getBoundingClientRect();
    if (rect.width <= 0) return;
    if (mode === "percent") {
      const relX = clientX - rect.left;
      const pct = (relX / rect.width) * 100;
      lastDraggedValue = applyValue(pct, false);
    } else {
      const px = clientX - rect.left;
      lastDraggedValue = applyValue(px, false);
    }
  });

  const onPointerDown = (e) => {
    if (e.button !== 0 && e.pointerType === "mouse") return;
    activePointerId = e.pointerId;
    dragRect = container.getBoundingClientRect();
    lastDraggedValue = null;
    resizer.classList.add("dragging");
    try {
      resizer.setPointerCapture(e.pointerId);
    } catch {
      // ignore synthetic events
    }
    e.preventDefault();
  };

  const onPointerMove = (e) => {
    if (activePointerId === null || e.pointerId !== activePointerId) return;
    applyDragClientX(e.clientX);
  };

  const endDrag = (e) => {
    if (activePointerId === null) return;
    if (e && e.pointerId !== undefined && e.pointerId !== activePointerId) return;
    applyDragClientX.flush();
    persistValue(lastDraggedValue);
    lastDraggedValue = null;
    dragRect = null;
    try {
      if (resizer.hasPointerCapture?.(activePointerId)) {
        resizer.releasePointerCapture(activePointerId);
      }
    } catch {
      // ignore
    }
    activePointerId = null;
    resizer.classList.remove("dragging");
  };

  const onKeyDown = (e) => {
    const step = e.shiftKey ? (mode === "percent" ? 6 : 64) : mode === "percent" ? 2 : 24;
    const current = Number(resizer.getAttribute("aria-valuenow")) || (mode === "percent" ? defaultPct : 480);
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      applyValue(current - step, true);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      applyValue(current + step, true);
    } else if (e.key === "Home") {
      e.preventDefault();
      applyValue(mode === "percent" ? minPct : minPx, true);
    } else if (e.key === "End") {
      e.preventDefault();
      applyValue(mode === "percent" ? maxPct : window.innerWidth, true);
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      reset();
    }
  };

  const onDblClick = () => reset();

  resizer.addEventListener("pointerdown", onPointerDown);
  resizer.addEventListener("pointermove", onPointerMove);
  resizer.addEventListener("pointerup", endDrag);
  resizer.addEventListener("pointercancel", endDrag);
  resizer.addEventListener("lostpointercapture", endDrag);
  resizer.addEventListener("keydown", onKeyDown);
  resizer.addEventListener("dblclick", onDblClick);

  return {
    reset,
    setValue: (v) => applyValue(v, true),
    destroy() {
      applyDragClientX.cancel();
      resizer.removeEventListener("pointerdown", onPointerDown);
      resizer.removeEventListener("pointermove", onPointerMove);
      resizer.removeEventListener("pointerup", endDrag);
      resizer.removeEventListener("pointercancel", endDrag);
      resizer.removeEventListener("lostpointercapture", endDrag);
      resizer.removeEventListener("keydown", onKeyDown);
      resizer.removeEventListener("dblclick", onDblClick);
    },
  };
}

/**
 * Initialize Group A left AI Advisor drawer & desktop split-pane open/close state,
 * syncing aria-expanded, mobile overlay scrim, Esc, Cmd/Ctrl+., and outside-input `a`.
 */
export function initAdvisorDrawer({
  layout,
  pane,
  scrim = null,
  toggleBtn = null,
  closeBtn = null,
  appShell = null,
  storageKeyOpen = "",
  breakpointPx = 960,
  onOpen = null,
  onClose = null,
} = {}) {
  if (!layout || !pane) {
    return { isOpen: () => false, setOpen() {}, toggle() {}, destroy() {} };
  }

  const isMobile = () => window.innerWidth <= breakpointPx;
  const mainPane = layout.querySelector?.(".workspace-main, .main-pane") || null;
  let open = !isMobile();

  if (storageKeyOpen && !isMobile()) {
    try {
      const saved = localStorage.getItem(storageKeyOpen);
      if (saved === "0" || saved === "false") open = false;
      else if (saved === "1" || saved === "true") open = true;
    } catch {
      // ignore
    }
  }

  function syncDom({ animate = false } = {}) {
    const mobile = isMobile();
    layout.classList.toggle("advisor-collapsed", !open);
    if (toggleBtn) toggleBtn.setAttribute("aria-expanded", String(open));

    if (mobile) {
      pane.inert = !open;
      if (mainPane) mainPane.inert = open;
    } else {
      pane.inert = false;
      if (mainPane) mainPane.inert = false;
    }

    if (scrim) {
      if (open && mobile) {
        scrim.removeAttribute("data-closing");
        scrim.hidden = false;
      } else if (animate && !scrim.hidden) {
        animateExit(
          scrim,
          () => {
            if (!open || !isMobile()) scrim.hidden = true;
          },
          { attr: "data-closing", timeoutMs: 220 },
        );
      } else {
        scrim.removeAttribute("data-closing");
        scrim.hidden = true;
      }
    }
  }

  function restoreTriggerFocus() {
    if (!toggleBtn || typeof toggleBtn.focus !== "function") return;
    try {
      toggleBtn.focus({ preventScroll: true });
    } catch {
      toggleBtn.focus();
    }
  }

  function setOpen(nextOpen, { persist = true, restoreFocus = false } = {}) {
    const target = Boolean(nextOpen);
    const changed = target !== open;
    const focusWasInsidePane =
      !target &&
      typeof document !== "undefined" &&
      document.activeElement &&
      pane.contains(document.activeElement);

    open = target;
    syncDom({ animate: changed });

    if (persist && storageKeyOpen && !isMobile()) {
      try {
        localStorage.setItem(storageKeyOpen, open ? "1" : "0");
      } catch {
        // ignore
      }
    }
    if (changed) {
      if (!open && (restoreFocus || (focusWasInsidePane && isMobile()))) {
        restoreTriggerFocus();
      }
      if (open && typeof onOpen === "function") onOpen();
      if (!open && typeof onClose === "function") onClose();
    }
  }

  const onToggleClick = () => setOpen(!open);
  const onCloseClick = () => setOpen(false, { restoreFocus: isMobile() });
  const onScrimClick = () => setOpen(false, { restoreFocus: true });
  const onResize = rafThrottle(() => syncDom({ animate: false }));

  const onKeyDown = (e) => {
    if (appShell?.hidden) return;
    if (document.querySelector("dialog:modal")) return;

    if (e.key === "Escape" && open && isMobile()) {
      e.preventDefault();
      setOpen(false, { restoreFocus: true });
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key === ".") {
      e.preventDefault();
      setOpen(!open);
      return;
    }
    if (e.key === "a" && !e.metaKey && !e.ctrlKey && !e.altKey && !isEditableElement(e.target)) {
      e.preventDefault();
      setOpen(!open);
    }
  };

  if (toggleBtn) toggleBtn.addEventListener("click", onToggleClick);
  if (closeBtn) closeBtn.addEventListener("click", onCloseClick);
  if (scrim) scrim.addEventListener("click", onScrimClick);
  window.addEventListener("resize", onResize);
  document.addEventListener("keydown", onKeyDown);

  syncDom({ animate: false });

  let readyRafId = null;
  if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
    readyRafId = window.requestAnimationFrame(() => {
      readyRafId = null;
      layout.dataset.drawerReady = "true";
    });
  } else {
    layout.dataset.drawerReady = "true";
  }

  return {
    isOpen: () => open,
    setOpen,
    toggle: () => setOpen(!open),
    destroy() {
      if (readyRafId !== null && typeof window !== "undefined" && typeof window.cancelAnimationFrame === "function") {
        window.cancelAnimationFrame(readyRafId);
        readyRafId = null;
      }
      delete layout.dataset.drawerReady;
      onResize.cancel();
      pane.inert = false;
      if (mainPane) mainPane.inert = false;
      if (toggleBtn) toggleBtn.removeEventListener("click", onToggleClick);
      if (closeBtn) closeBtn.removeEventListener("click", onCloseClick);
      if (scrim) scrim.removeEventListener("click", onScrimClick);
      window.removeEventListener("resize", onResize);
      document.removeEventListener("keydown", onKeyDown);
    },
  };
}

const TITLE_PEEK_RE = /"title"\s*:\s*"((?:[^"\\]|\\.){1,120})"/;

function peekProposalTitle(block) {
  const m = TITLE_PEEK_RE.exec(block);
  if (!m) return "";
  try {
    return String(JSON.parse(`"${m[1]}"`)).trim();
  } catch {
    return m[1].trim();
  }
}

/**
 * Frontend mirror of toolbox_core.sandbox.StreamingProposalSanitizer.
 * Strips complete/unclosed ```<fenceTag> blocks and holds back partial trailing fence prefixes
 * down to a single backtick so raw proposal JSON never flickers in chat prose.
 */
export function sanitizeStreamingProposals(rawText, fenceTag, { isFinal = false } = {}) {
  const source = String(rawText || "");
  const cleanTag = String(fenceTag || "toolbox-proposal").trim().toLowerCase();
  const marker = `\`\`\`${cleanTag}`;
  const escaped = escapeRegExp(cleanTag);
  const completeRe = new RegExp(`\`\`\`${escaped}(?:[ \\t]*(?:\\r?\\n|\\{|\\[))[\\s\\S]*?\`\`\``, "gi");
  const openRe = new RegExp(`\`\`\`${escaped}(?:[ \\t]*(?:\\r?\\n|\\{|\\[|$))`, "i");

  const titles = [];
  const malformedBlocks = [];
  let pendingCount = 0;
  let buildingProposal = false;

  let cleaned = source.replace(completeRe, (match) => {
    pendingCount += 1;
    const title = peekProposalTitle(match);
    if (title) titles.push(title);
    if (isFinal) {
      const inner = match
        .replace(new RegExp(`^\`\`\`${escaped}[ \\t]*\\r?\\n?`, "i"), "")
        .replace(/```$/, "")
        .trim();
      try {
        JSON.parse(inner);
      } catch {
        malformedBlocks.push(inner || match);
      }
    }
    return "";
  });

  const openMatch = openRe.exec(cleaned);
  if (openMatch) {
    const tail = cleaned.slice(openMatch.index);
    const title = peekProposalTitle(tail);
    if (title) titles.push(title);
    if (isFinal) {
      malformedBlocks.push(tail.trim());
    } else {
      buildingProposal = true;
      pendingCount += 1;
    }
    cleaned = cleaned.slice(0, openMatch.index);
  } else if (!isFinal) {
    const lower = cleaned.toLowerCase();
    const maxLen = Math.min(marker.length, cleaned.length);
    for (let k = maxLen; k >= 1; k -= 1) {
      if (marker.startsWith(lower.slice(-k))) {
        cleaned = cleaned.slice(0, cleaned.length - k);
        if (k >= Math.min(6, marker.length)) {
          buildingProposal = true;
        }
        break;
      }
    }
  }

  return {
    text: isFinal ? cleaned.trim() : cleaned,
    buildingProposal: !isFinal && (buildingProposal || pendingCount > 0),
    pendingCount,
    titles,
    malformedBlocks,
  };
}

/**
 * Sync the pulsing pending-proposal placeholder with mandatory `else` re-hide guard
 * so a false-positive prefix never strands a zombie spinner card.
 */
export function syncPendingProposalPlaceholder(container, sanitized) {
  if (!container) return;
  let placeholder = container.querySelector(".tb-proposal-pending-slot");
  if (sanitized?.buildingProposal) {
    const key = `${sanitized.pendingCount || 1}:${(sanitized.titles || []).join("|")}`;
    if (!placeholder) {
      placeholder = document.createElement("article");
      placeholder.className = "tb-proposal proposal-card proposal-pending tb-proposal-pending-slot";
      placeholder.dataset.state = "building";
      container.append(placeholder);
    }
    if (placeholder.dataset.dedupeKey !== key) {
      placeholder.dataset.dedupeKey = key;
      placeholder.hidden = false;
      const head = document.createElement("div");
      head.className = "tb-proposal-head";
      const spinner = document.createElement("progress");
      spinner.className = "tb-spinner tb-spinner-sm";
      spinner.setAttribute("aria-label", "Drafting proposal");
      const label = document.createElement("span");
      const lastTitle = sanitized.titles?.[sanitized.titles.length - 1];
      label.textContent = lastTitle
        ? `Drafting proposal: ${lastTitle}...`
        : "Drafting structured action...";
      head.append(spinner, label);
      placeholder.replaceChildren(head);
    }
  } else if (placeholder) {
    // Mandatory else branch: re-hide and clear dedupe key when buildingProposal flips false
    placeholder.hidden = true;
    placeholder.dataset.dedupeKey = "";
  }
}

function parseTimestampMs(raw) {
  if (raw === null || raw === undefined || raw === "") return null;
  if (raw instanceof Date) {
    const ms = raw.getTime();
    return Number.isFinite(ms) ? ms : null;
  }
  if (typeof raw === "number") {
    if (!Number.isFinite(raw)) return null;
    if (raw <= 0) return 0;
    return raw < 1e12 ? raw * 1000 : raw;
  }
  const text = String(raw).trim();
  if (!text) return null;
  if (/^-?\d+(?:\.\d+)?$/.test(text)) {
    const num = Number(text);
    if (!Number.isFinite(num)) return null;
    if (num <= 0) return 0;
    return num < 1e12 ? num * 1000 : num;
  }
  const isoCandidate = /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(text)
    ? `${text.replace(" ", "T")}Z`
    : text;
  const parsed = Date.parse(isoCandidate);
  return Number.isFinite(parsed) ? parsed : null;
}

function resolveRemainingUndoMs(proposal, baseUndoWindowMs) {
  const baseMs = Number.isFinite(Number(baseUndoWindowMs)) ? Math.max(0, Number(baseUndoWindowMs)) : 0;
  if (baseMs <= 0) return 0;
  if (proposal?.meta?.undoable === false) return 0;
  const rawExpiry = proposal?.meta?.undo_expires_at ?? proposal?.undo_expires_at;
  if (rawExpiry !== null && rawExpiry !== undefined && rawExpiry !== "") {
    const expiresMs = parseTimestampMs(rawExpiry);
    if (expiresMs !== null) {
      return Math.max(0, Math.round(expiresMs - Date.now()));
    }
  }
  return baseMs;
}

/**
 * Render a 5-state Canonical Proposal Card:
 * building -> ready -> applying -> applied (with 10s compensating Undo!) / dismissed / undone / malformed.
 */
export function renderProposalCard(
  proposal,
  { onApply = null, onDismiss = null, onUndo = null, undoWindowMs = 10000 } = {},
) {
  if (proposal?.state === "malformed" || proposal?.malformedRaw) {
    const details = document.createElement("details");
    details.className = "proposal-malformed tb-proposal-malformed";
    const summary = document.createElement("summary");
    summary.textContent = proposal.title || "Malformed AI proposal (click to inspect)";
    const pre = document.createElement("pre");
    pre.textContent = String(proposal.malformedRaw || proposal.raw || "");
    details.append(summary, pre);
    return details;
  }

  const card = document.createElement("article");
  card.className = "tb-proposal proposal-card";
  if (proposal?.id) card.dataset.proposalId = String(proposal.id);

  let state = String(proposal?.state || proposal?.status || "ready").toLowerCase();
  if (state === "pending") state = "ready";
  let undoTimerId = null;
  let undoRemaining =
    state === "applied"
      ? resolveRemainingUndoMs(proposal, undoWindowMs)
      : Math.max(0, Number(undoWindowMs) || 0);
  let undoStarted = 0;
  let hovered = false;
  let focused = false;
  let renderAbort = null;

  const clearUndoTimer = () => {
    if (undoTimerId !== null) {
      window.clearTimeout(undoTimerId);
      undoTimerId = null;
    }
  };

  function render() {
    const hadFocus =
      typeof document !== "undefined" &&
      document.activeElement &&
      card.contains?.(document.activeElement);

    clearUndoTimer();
    renderAbort?.abort();
    renderAbort = null;
    hovered = false;
    focused = false;
    delete card.dataset.paused;
    card.dataset.state = state;
    card.replaceChildren();

    const restoreCardFocus = (preferredEl = null) => {
      if (!hadFocus) return;
      const target = preferredEl || card;
      if (target === card && !card.getAttribute("tabindex")) {
        card.setAttribute("tabindex", "-1");
      }
      if (typeof target.focus === "function") {
        try {
          target.focus({ preventScroll: true });
        } catch {
          target.focus();
        }
      }
    };

    if (state === "building") {
      const head = document.createElement("div");
      head.className = "tb-proposal-head";
      const sp = document.createElement("progress");
      sp.className = "tb-spinner tb-spinner-sm";
      sp.setAttribute("aria-label", "Drafting proposal");
      const txt = document.createElement("span");
      txt.textContent = proposal?.title ? `Drafting: ${proposal.title}...` : "Drafting structured action...";
      head.append(sp, txt);
      card.append(head);
      return;
    }

    const head = document.createElement("div");
    head.className = "tb-proposal-head";

    const actionBadge = document.createElement("span");
    actionBadge.className =
      state === "applied"
        ? "badge badge-ok"
        : state === "failed"
          ? "badge badge-danger"
          : state === "dismissed" || state === "undone"
            ? "badge"
            : "badge badge-accent";
    const actionText = String(proposal?.actionLabel || proposal?.action || "Action")
      .replace(/[_-]+/g, " ")
      .replace(/\b\w/g, (c) => c.toUpperCase());
    actionBadge.textContent = actionText;

    const titleEl = document.createElement("strong");
    titleEl.className = "tb-proposal-title";
    titleEl.textContent = String(proposal?.title || "Proposed Change");

    head.append(actionBadge, titleEl);
    card.append(head);

    if (proposal?.summary) {
      const summaryEl = document.createElement("p");
      summaryEl.className = "tb-proposal-summary";
      summaryEl.textContent = String(proposal.summary);
      card.append(summaryEl);
    }

    if (state === "ready" || state === "applying" || state === "failed") {
      const actions = document.createElement("div");
      actions.className = "tb-proposal-actions";

      const applyBtn = document.createElement("button");
      applyBtn.type = "button";
      applyBtn.className = "btn btn-primary btn-sm btn-loadable";
      if (state === "applying") {
        applyBtn.dataset.loading = "true";
        applyBtn.setAttribute("aria-busy", "true");
        applyBtn.setAttribute("aria-disabled", "true");
      }
      const applyContent = document.createElement("span");
      applyContent.className = "btn-content";
      const applyLabel = document.createElement("span");
      applyLabel.textContent = state === "failed" ? "Retry Apply" : "Apply";
      applyContent.append(tbIcon("check", "sm"), applyLabel);
      const sp = document.createElement("progress");
      sp.className = "tb-spinner tb-spinner-sm";
      sp.setAttribute("aria-label", "Applying");
      applyBtn.append(applyContent, sp);
      applyBtn.addEventListener("click", async () => {
        if (state === "applying") return;
        state = "applying";
        render();
        try {
          if (typeof onApply === "function") await onApply(proposal, card);
          state = "applied";
          undoRemaining = resolveRemainingUndoMs(proposal, undoWindowMs);
          render();
        } catch {
          state = "failed";
          render();
        }
      });

      const dismissBtn = document.createElement("button");
      dismissBtn.type = "button";
      dismissBtn.className = "btn btn-ghost btn-sm";
      dismissBtn.disabled = state === "applying";
      const disSpan = document.createElement("span");
      disSpan.textContent = "Dismiss";
      dismissBtn.append(disSpan);
      dismissBtn.addEventListener("click", async () => {
        if (typeof onDismiss === "function") await onDismiss(proposal, card);
        state = "dismissed";
        render();
      });

      actions.append(applyBtn, dismissBtn);
      card.append(actions);
      restoreCardFocus(applyBtn);
      return;
    }

    if (state === "applied") {
      const row = document.createElement("div");
      row.className = "tb-proposal-undo-bar";

      const okBadge = document.createElement("span");
      okBadge.className = "badge badge-ok";
      const okSpan = document.createElement("span");
      okSpan.textContent = "Applied";
      okBadge.append(tbIcon("check", "sm"), okSpan);
      row.append(okBadge);

      if (typeof onUndo === "function" && undoRemaining > 0) {
        const undoBtn = document.createElement("button");
        undoBtn.type = "button";
        undoBtn.className = "btn btn-ghost btn-sm";
        const uSpan = document.createElement("span");
        uSpan.textContent = "Undo";
        undoBtn.append(tbIcon("undo", "sm"), uSpan);

        const bar = document.createElement("div");
        bar.className = "tb-proposal-undo-timer";
        bar.setAttribute("aria-hidden", "true");
        card.style.setProperty("--undo-ms", `${undoRemaining}ms`);

        const nowMs = () =>
          typeof performance !== "undefined" && typeof performance.now === "function"
            ? performance.now()
            : Date.now();

        const pauseUndo = () => {
          if (state !== "applied" || undoTimerId === null) return;
          clearUndoTimer();
          const elapsed = nowMs() - undoStarted;
          undoRemaining = Math.max(250, undoRemaining - elapsed);
          card.dataset.paused = "true";
        };

        const scheduleExpire = () => {
          if (state !== "applied" || hovered || focused) return;
          clearUndoTimer();
          delete card.dataset.paused;
          undoStarted = nowMs();
          undoTimerId = window.setTimeout(() => {
            undoTimerId = null;
            renderAbort?.abort();
            renderAbort = null;
            undoBtn.remove();
            bar.remove();
          }, undoRemaining);
        };

        const canHover =
          typeof window === "undefined" ||
          typeof window.matchMedia !== "function" ||
          window.matchMedia("(hover: hover)").matches;

        renderAbort = typeof AbortController !== "undefined" ? new AbortController() : null;
        const listenerOpts = renderAbort ? { signal: renderAbort.signal } : undefined;

        if (canHover) {
          card.addEventListener(
            "mouseenter",
            () => {
              hovered = true;
              pauseUndo();
            },
            listenerOpts,
          );
          card.addEventListener(
            "mouseleave",
            () => {
              hovered = false;
              scheduleExpire();
            },
            listenerOpts,
          );
        }
        card.addEventListener(
          "focusin",
          () => {
            focused = true;
            pauseUndo();
          },
          listenerOpts,
        );
        card.addEventListener(
          "focusout",
          (e) => {
            if (!card.contains?.(e?.relatedTarget)) {
              focused = false;
              scheduleExpire();
            }
          },
          listenerOpts,
        );

        undoBtn.addEventListener("click", async () => {
          clearUndoTimer();
          undoBtn.disabled = true;
          try {
            await onUndo(proposal, card);
            state = "undone";
            render();
          } catch {
            undoBtn.disabled = false;
            scheduleExpire();
          }
        });

        row.append(undoBtn);
        card.append(row, bar);
        scheduleExpire();
        restoreCardFocus(undoBtn);
        return;
      }

      card.append(row);
      restoreCardFocus();
      return;
    }

    const doneRow = document.createElement("div");
    const statusBadge = document.createElement("span");
    statusBadge.className = "badge";
    statusBadge.textContent = state === "undone" ? "Undone" : "Dismissed";
    doneRow.append(statusBadge);
    card.append(doneRow);
    restoreCardFocus();
  }

  render();
  card.setProposalState = (nextState) => {
    state = String(nextState || "ready").toLowerCase();
    if (state === "pending") state = "ready";
    if (state === "applied") {
      undoRemaining = resolveRemainingUndoMs(proposal, undoWindowMs);
    }
    render();
  };
  return card;
}

/** Render a multi-proposal Apply All / Dismiss All batch bar. */
export function renderProposalBatchBar(count, { onApplyAll = null, onDismissAll = null } = {}) {
  const bar = document.createElement("div");
  bar.className = "tb-proposal-batch";

  const label = document.createElement("span");
  label.textContent = `${count} proposed changes ready`;

  const btns = document.createElement("div");
  btns.className = "tb-proposal-actions";

  const applyAll = document.createElement("button");
  applyAll.type = "button";
  applyAll.className = "btn btn-primary btn-sm";
  const aSpan = document.createElement("span");
  aSpan.textContent = "Apply All";
  applyAll.append(tbIcon("check", "sm"), aSpan);
  applyAll.addEventListener("click", () => onApplyAll?.());

  const dismissAll = document.createElement("button");
  dismissAll.type = "button";
  dismissAll.className = "btn btn-ghost btn-sm";
  const dSpan = document.createElement("span");
  dSpan.textContent = "Dismiss All";
  dismissAll.append(dSpan);
  dismissAll.addEventListener("click", () => onDismissAll?.());

  btns.append(applyAll, dismissAll);
  bar.append(label, btns);
  return bar;
}

/** Convert pasted HTML <table> markup into clean GFM pipe-table markdown. */
export function htmlTableToMarkdown(html) {
  if (!html || !/<table\b/i.test(html)) return "";
  const doc = new DOMParser().parseFromString(html, "text/html");
  const table = doc.querySelector("table");
  if (!table) return "";

  const rows = [];
  for (const tr of table.querySelectorAll("tr")) {
    const cells = Array.from(tr.querySelectorAll("th, td")).map((cell) =>
      String(cell.textContent || "")
        .replace(/\s+/g, " ")
        .replace(/\|/g, "\\|")
        .trim(),
    );
    if (cells.length > 0 && cells.some((c) => c.length > 0)) {
      rows.push(cells);
    }
  }
  if (rows.length === 0) return "";

  const colCount = Math.max(...rows.map((r) => r.length));
  const pad = (r) => {
    const out = r.slice();
    while (out.length < colCount) out.push("");
    return out;
  };
  const header = pad(rows[0]);
  const sep = new Array(colCount).fill("---");
  const lines = [
    `| ${header.join(" | ")} |`,
    `| ${sep.join(" | ")} |`,
    ...rows.slice(1).map((r) => `| ${pad(r).join(" | ")} |`),
  ];
  return lines.join("\n");
}

/**
 * Initialize a chat composer textarea:
 * - field-sizing: content auto-grow fallback
 * - IME guard (e.isComposing || e.keyCode === 229) BEFORE e.preventDefault()
 * - text/html <table> inspected BEFORE image/* items on paste!
 */
export function initChatComposer({
  textarea,
  form = null,
  onSubmit = null,
  onPasteFiles = null,
  onTablePaste = null,
} = {}) {
  if (!textarea) return { resize() {}, destroy() {} };

  const nativeFieldSizing =
    typeof CSS !== "undefined" && typeof CSS.supports === "function" && CSS.supports("field-sizing", "content");

  const resize = () => {
    if (nativeFieldSizing) return;
    textarea.style.height = "auto";
    const maxPx = 220;
    textarea.style.height = `${Math.min(maxPx, Math.max(44, textarea.scrollHeight))}px`;
  };

  const onInput = rafThrottle(resize);

  const onKeyDown = (e) => {
    // Mandatory IME guard BEFORE preventDefault()
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && !e.shiftKey && !e.altKey) {
      e.preventDefault();
      if (typeof onSubmit === "function") {
        onSubmit(textarea.value);
      } else if (form) {
        form.requestSubmit();
      }
    }
  };

  const onPaste = (e) => {
    const cd = e.clipboardData;
    if (!cd) return;

    // 1. Inspect text/html <table> BEFORE image/* items (Excel/Sheets put both on clipboard!)
    const html = cd.getData("text/html");
    if (html && /<table\b/i.test(html)) {
      const md = htmlTableToMarkdown(html);
      if (md) {
        e.preventDefault();
        if (typeof onTablePaste === "function") {
          onTablePaste(md);
        } else {
          const start = textarea.selectionStart ?? textarea.value.length;
          const end = textarea.selectionEnd ?? start;
          const before = textarea.value.slice(0, start);
          const after = textarea.value.slice(end);
          textarea.value = `${before}${md}${after}`;
          const caret = start + md.length;
          textarea.setSelectionRange(caret, caret);
          textarea.dispatchEvent(new Event("input", { bubbles: true }));
        }
        return;
      }
    }

    // 2. Otherwise forward pasted image/file items
    if (typeof onPasteFiles === "function" && cd.items) {
      const files = [];
      for (const item of cd.items) {
        if (item.kind === "file") {
          const f = item.getAsFile();
          if (f) files.push(f);
        }
      }
      if (files.length > 0) {
        e.preventDefault();
        onPasteFiles(files);
      }
    }
  };

  const onFormSubmit = (e) => {
    if (typeof onSubmit === "function") {
      e.preventDefault();
      onSubmit(textarea.value);
    }
  };

  textarea.addEventListener("input", onInput);
  textarea.addEventListener("keydown", onKeyDown);
  textarea.addEventListener("paste", onPaste);
  if (form) form.addEventListener("submit", onFormSubmit);

  resize();

  return {
    resize,
    destroy() {
      onInput.cancel();
      textarea.removeEventListener("input", onInput);
      textarea.removeEventListener("keydown", onKeyDown);
      textarea.removeEventListener("paste", onPaste);
      if (form) form.removeEventListener("submit", onFormSubmit);
    },
  };
}

/**
 * Passive wheel/touchmove auto-scroll controller for streaming chat feeds.
 * Yields auto-scroll immediately when the user scrolls up, resumes near bottom.
 */
export function initChatAutoScroll(scrollEl, { bottomThresholdPx = 36 } = {}) {
  if (!scrollEl) {
    return { scrollToBottom() {}, isFollowing: () => false, reset() {}, destroy() {} };
  }

  let following = true;
  let lastTouchY = null;

  const isNearBottom = () =>
    scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight <= bottomThresholdPx;

  const flushScroll = rafThrottle(() => {
    if (!following) return;
    scrollEl.scrollTop = scrollEl.scrollHeight;
  });

  const onWheel = (e) => {
    if (e.deltaY < 0) following = false;
  };
  const onTouchStart = (e) => {
    lastTouchY = e.touches?.[0]?.clientY ?? null;
  };
  const onTouchMove = (e) => {
    const y = e.touches?.[0]?.clientY;
    if (typeof y === "number" && typeof lastTouchY === "number") {
      // Finger dragging downward scrolls content upward -> yield auto-scroll without forcing layout read
      if (y - lastTouchY > 4) following = false;
      lastTouchY = y;
    } else if (!isNearBottom()) {
      following = false;
    }
  };
  const onTouchEnd = () => {
    lastTouchY = null;
  };
  const onScroll = () => {
    if (isNearBottom()) following = true;
  };

  scrollEl.addEventListener("wheel", onWheel, { passive: true });
  scrollEl.addEventListener("touchstart", onTouchStart, { passive: true });
  scrollEl.addEventListener("touchmove", onTouchMove, { passive: true });
  scrollEl.addEventListener("touchend", onTouchEnd, { passive: true });
  scrollEl.addEventListener("scroll", onScroll, { passive: true });

  return {
    scrollToBottom(force = false) {
      if (force) following = true;
      if (!following) return;
      flushScroll();
    },
    isFollowing: () => following,
    reset() {
      following = true;
      flushScroll.cancel();
      scrollEl.scrollTop = scrollEl.scrollHeight;
    },
    destroy() {
      flushScroll.cancel();
      scrollEl.removeEventListener("wheel", onWheel);
      scrollEl.removeEventListener("touchstart", onTouchStart);
      scrollEl.removeEventListener("touchmove", onTouchMove);
      scrollEl.removeEventListener("touchend", onTouchEnd);
      scrollEl.removeEventListener("scroll", onScroll);
    },
  };
}

/**
 * Render live activity row (.chat-live-activity) with native spinner and tabular-nums elapsed seconds.
 */
export function renderLiveActivity(container, { text = "", startedAt = 0, active = false } = {}) {
  if (!container) return { stop() {} };
  if (container._tbActivityInterval) {
    window.clearInterval(container._tbActivityInterval);
    container._tbActivityInterval = null;
  }

  if (!active) {
    container.hidden = true;
    container.replaceChildren();
    return { stop() {} };
  }

  container.hidden = false;
  container.className = "chat-live-activity";

  const spinner = document.createElement("progress");
  spinner.className = "tb-spinner tb-spinner-sm";
  spinner.setAttribute("aria-label", "Working");

  const label = document.createElement("span");
  label.textContent = String(text || "Thinking...");

  const elapsed = document.createElement("span");
  elapsed.className = "chat-live-elapsed num";

  const startMs = startedAt || performance.now();
  const updateElapsed = () => {
    const secs = Math.max(0, (performance.now() - startMs) / 1000);
    elapsed.textContent = `${secs.toFixed(1)}s`;
  };
  updateElapsed();

  container.replaceChildren(spinner, label, elapsed);
  container._tbActivityInterval = window.setInterval(updateElapsed, 200);

  return {
    stop() {
      if (container._tbActivityInterval) {
        window.clearInterval(container._tbActivityInterval);
        container._tbActivityInterval = null;
      }
    },
  };
}

/** Render Copy / Retry / Model pill action bar on finalized assistant turns. */
export function renderTurnFooter({ text = "", model = "", onCopy = null, onRetry = null } = {}) {
  const bar = document.createElement("div");
  bar.className = "chat-msg-actions";

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "btn btn-ghost btn-sm";
  const setCopyVisual = (copied) => {
    const span = document.createElement("span");
    span.textContent = copied ? "Copied" : "Copy";
    copyBtn.replaceChildren(tbIcon(copied ? "check" : "copy", "sm"), span);
  };
  setCopyVisual(false);
  copyBtn.addEventListener("click", async () => {
    if (typeof onCopy === "function") await onCopy(text);
    else await copyText(text);
    setCopyVisual(true);
    window.setTimeout(() => setCopyVisual(false), 1600);
  });
  bar.append(copyBtn);

  if (typeof onRetry === "function") {
    const retryBtn = document.createElement("button");
    retryBtn.type = "button";
    retryBtn.className = "btn btn-ghost btn-sm";
    const rSpan = document.createElement("span");
    rSpan.textContent = "Retry";
    retryBtn.append(tbIcon("retry", "sm"), rSpan);
    retryBtn.addEventListener("click", () => onRetry());
    bar.append(retryBtn);
  }

  if (model) {
    const pill = document.createElement("span");
    pill.className = "chat-model-pill";
    pill.textContent = String(model);
    bar.append(pill);
  }

  return bar;
}

/**
 * Parse a Server-Sent Events (SSE) ``Response`` stream and invoke ``onEvent(type, payload)``
 * for each complete frame. Supports CRLF, multi-line ``data:`` blocks, comment keep-alives,
 * EOF flush, and optional ``AbortSignal`` cancellation.
 */
export async function readSSEStream(response, onEvent, { signal = null } = {}) {
  const reader = response?.body?.getReader?.();
  if (!reader) return;
  const decoder = new TextDecoder();
  let buffer = "";
  let eventName = "";
  let dataLines = [];

  const dispatch = () => {
    if (!dataLines.length) {
      eventName = "";
      return;
    }
    const raw = dataLines.join("\n");
    dataLines = [];
    const typeHint = eventName;
    eventName = "";
    try {
      const parsed = JSON.parse(raw);
      const evType = (parsed && typeof parsed === "object" && parsed.type) || typeHint || "message";
      onEvent(evType, parsed);
    } catch {
      onEvent(typeHint || "message", { text: raw });
    }
  };

  try {
    while (true) {
      if (signal?.aborted) {
        await reader.cancel().catch(() => {});
        break;
      }
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        if (line === "") {
          dispatch();
        } else if (line.startsWith(":")) {
          // SSE comment / keep-alive
        } else if (line.startsWith("event:")) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trimStart());
        }
      }
    }
    const tail = buffer + decoder.decode();
    if (tail) {
      for (const line of tail.split(/\r?\n/)) {
        if (line === "") dispatch();
        else if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
      }
    }
    dispatch();
  } finally {
    try {
      reader.releaseLock();
    } catch {
      // ignore if already released
    }
  }
}

/**
 * Reusable AI Advisor chat, SSE streaming, thread switcher, and proposal lifecycle controller.
 * Wires composer, auto-scroll, zero-leak streaming sanitizer, live activity row,
 * proposal cards + batch apply/dismiss bar + 10s undo, and stop/retry actions.
 */
export function createAdvisorController({
  messagesEl,
  formEl = null,
  inputEl = null,
  sendBtn = null,
  stopBtn = null,
  activityEl = null,
  threadSelectEl = null,
  threadBarEl = null,
  newThreadBtn = null,
  deleteThreadBtn = null,
  starterPromptsEl = null,
  fenceTag = "",
  useThreads = false,
  defaultThreadTitle = "AI Advisor",
  streamUrl = "/api/advisor/stream",
  cancelUrl = "/api/advisor/cancel",
  applyProposalUrl = "/api/advisor/proposals/apply",
  batchApplyUrl = "/api/advisor/proposals/batch-apply",
  dismissUrl = "/api/advisor/proposals/dismiss",
  undoProposalUrl = "/api/advisor/proposals/undo",
  threadsUrl = "/api/advisor/threads",
  getRequestBody = null,
  getCancelBody = null,
  starterPrompts = null,
  renderMarkdownFn = renderMarkdown,
  notify = showToast,
  onDataChanged = null,
  onEvent = null,
  onPasteFiles = null,
  fetchImpl = null,
} = {}) {
  const doFetch = fetchImpl || ((url, opts) => fetch(url, opts));
  let streaming = false;
  let activeAbort = null;
  let activeActivityCtrl = null;
  let activeThreadId = "";
  let threads = [];

  const autoScroll = initChatAutoScroll(messagesEl);
  const composerCtrl = inputEl
    ? initChatComposer({
        textarea: inputEl,
        form: formEl,
        onSubmit: (val) => send(val),
        onPasteFiles,
      })
    : { resize() {}, destroy() {} };

  const jsonHeaders = { "Content-Type": "application/json" };

  async function postJson(url, payload) {
    const resp = await doFetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: jsonHeaders,
      body: JSON.stringify(payload ?? {}),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const detail = data?.detail || data?.message || `Request failed (${resp.status})`;
      throw new Error(detail);
    }
    return data;
  }

  function setBusy(busy) {
    streaming = busy;
    if (sendBtn) sendBtn.disabled = busy;
    if (stopBtn) stopBtn.hidden = !busy;
  }

  function stopActivity() {
    activeActivityCtrl?.stop?.();
    activeActivityCtrl = null;
    if (activityEl) {
      activityEl.hidden = true;
      activityEl.replaceChildren();
    }
  }

  function updateActivity(text, startedAt) {
    if (!activityEl) return;
    activeActivityCtrl?.stop?.();
    activeActivityCtrl = renderLiveActivity(activityEl, {
      text: text || "Thinking...",
      startedAt,
      active: true,
    });
  }

  function renderProposalsBlock(proposalsEl, items = [], malformed = []) {
    proposalsEl.replaceChildren();
    const list = Array.isArray(items) ? items : [];
    const bad = Array.isArray(malformed) ? malformed : [];
    if (!list.length && !bad.length) return;

    const rerender = () => renderProposalsBlock(proposalsEl, list, bad);
    const pending = list.filter((p) => (p.status || "pending") === "pending");

    if (pending.length >= 2) {
      const batchBar = renderProposalBatchBar(pending.length, {
        onApplyAll: async () => {
          try {
            const ids = pending.map((p) => p.id).filter(Boolean);
            const data = await postJson(batchApplyUrl, {
              proposal_ids: ids,
              proposals: ids.length ? [] : pending,
            });
            for (const applied of data.applied || []) {
              const target = list.find((p) => p.id && p.id === applied.id);
              if (target) Object.assign(target, applied);
            }
            notify?.(`Applied ${(data.applied || []).length} changes`, { tone: "ok" });
            rerender();
            if (typeof onDataChanged === "function") {
              await onDataChanged(data.refresh_hints || [], data);
            }
          } catch (err) {
            notify?.(err.message || "Batch apply failed", { tone: "danger" });
          }
        },
        onDismissAll: async () => {
          try {
            const ids = pending.map((p) => p.id).filter(Boolean);
            if (ids.length) {
              await postJson(dismissUrl, { proposal_ids: ids });
            }
            for (const p of pending) p.status = "dismissed";
            rerender();
          } catch (err) {
            notify?.(err.message || "Dismiss failed", { tone: "danger" });
          }
        },
      });
      proposalsEl.append(batchBar);
    }

    for (const prop of list) {
      const card = renderProposalCard(prop, {
        onApply: async (p) => {
          try {
            const body = p?.id ? { proposal_id: p.id, proposal: p } : { proposal: p };
            const data = await postJson(applyProposalUrl, body);
            if (data.proposal) Object.assign(p, data.proposal);
            else p.status = "applied";
            notify?.(data.summary || "Applied", { tone: "ok" });
            if (typeof onDataChanged === "function") {
              await onDataChanged(data.refresh_hints || [], data);
            }
            return data;
          } catch (err) {
            notify?.(err.message || "Apply failed", { tone: "danger" });
            throw err;
          }
        },
        onDismiss: async (p) => {
          try {
            if (p?.id) await postJson(dismissUrl, { proposal_id: p.id });
            p.status = "dismissed";
            rerender();
          } catch (err) {
            notify?.(err.message || "Dismiss failed", { tone: "danger" });
            throw err;
          }
        },
        onUndo: async (p) => {
          try {
            const url =
              typeof undoProposalUrl === "function" ? undoProposalUrl(p) : undoProposalUrl;
            const data = await postJson(url, p?.id ? { proposal_id: p.id, proposal: p } : { proposal: p });
            if (data.proposal) Object.assign(p, data.proposal);
            else p.status = "undone";
            notify?.(data.summary || "Reverted", { tone: "ok" });
            if (typeof onDataChanged === "function") {
              await onDataChanged(data.refresh_hints || [], data);
            }
            return data;
          } catch (err) {
            notify?.(err.message || "Undo failed", { tone: "danger" });
            throw err;
          }
        },
      });
      proposalsEl.append(card);
    }

    for (const rawBad of bad) {
      proposalsEl.append(renderProposalCard({ state: "malformed", malformedRaw: rawBad }));
    }
  }

  function appendMessageBubble(role, content, { proposals = [], model = "", retryText = "" } = {}) {
    if (!messagesEl) return null;
    const bubble = document.createElement("div");
    bubble.className = role === "user" ? "chat-msg chat-msg-user" : "chat-msg chat-msg-assistant";
    if (role === "user") {
      bubble.textContent = String(content || "");
      messagesEl.append(bubble);
      return { bubble };
    }
    const bodyEl = document.createElement("div");
    bodyEl.className = "chat-body";
    if (content) renderMarkdownFn(bodyEl, String(content));
    const proposalsEl = document.createElement("div");
    proposalsEl.className = "chat-proposals";
    if (proposals.length) renderProposalsBlock(proposalsEl, proposals);
    bubble.append(bodyEl, proposalsEl);
    if (content) {
      bubble.append(
        renderTurnFooter({
          text: String(content),
          model,
          onRetry: retryText ? () => send(retryText) : null,
        })
      );
    }
    messagesEl.append(bubble);
    return { bubble, bodyEl, proposalsEl };
  }

  function renderStarterPrompts() {
    if (!starterPromptsEl) return;
    const prompts = typeof starterPrompts === "function" ? starterPrompts() : starterPrompts || [];
    starterPromptsEl.replaceChildren();
    for (const text of prompts) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "tb-chip";
      const sp = document.createElement("span");
      sp.textContent = String(text);
      btn.append(sp);
      btn.addEventListener("click", () => send(String(text)));
      starterPromptsEl.append(btn);
    }
  }

  function syncThreadSelect() {
    if (!threadSelectEl) return;
    threadSelectEl.replaceChildren();
    for (const t of threads) {
      const opt = document.createElement("option");
      opt.value = t.id;
      opt.textContent = t.title || defaultThreadTitle;
      threadSelectEl.append(opt);
    }
    if (activeThreadId) threadSelectEl.value = activeThreadId;
    if (threadBarEl) threadBarEl.hidden = threads.length <= 1;
    if (deleteThreadBtn) deleteThreadBtn.hidden = threads.length <= 1;
  }

  async function selectThread(threadId) {
    if (!useThreads || !threadId) return;
    activeThreadId = String(threadId);
    syncThreadSelect();
    const resp = await doFetch(`${threadsUrl}/${encodeURIComponent(activeThreadId)}/messages`, {
      credentials: "same-origin",
      cache: "no-store",
    });
    if (!resp.ok) return;
    const data = await resp.json().catch(() => ({}));
    if (messagesEl) messagesEl.replaceChildren();
    const msgs = data.messages || [];
    let lastUserText = "";
    for (const m of msgs) {
      if (m.role === "user") {
        lastUserText = String(m.content || "");
        appendMessageBubble("user", lastUserText);
      } else {
        appendMessageBubble("assistant", m.content || "", {
          proposals: m.proposals || [],
          model: m.model || "",
          retryText: lastUserText,
        });
      }
    }
    autoScroll.reset();
  }

  async function loadThreads() {
    if (!useThreads) return;
    const resp = await doFetch(threadsUrl, { credentials: "same-origin", cache: "no-store" });
    if (!resp.ok) return;
    const data = await resp.json().catch(() => ({}));
    threads = Array.isArray(data.threads) ? data.threads : [];
    if (!threads.length) {
      const created = await postJson(threadsUrl, { title: defaultThreadTitle });
      if (created.thread) threads = [created.thread];
    }
    activeThreadId = threads[0]?.id || "";
    syncThreadSelect();
    if (activeThreadId) await selectThread(activeThreadId);
    renderStarterPrompts();
  }

  async function createThread() {
    if (!useThreads) return null;
    const created = await postJson(threadsUrl, { title: defaultThreadTitle });
    if (created.thread) {
      threads = [created.thread, ...threads];
      activeThreadId = created.thread.id;
      syncThreadSelect();
      if (messagesEl) messagesEl.replaceChildren();
      renderStarterPrompts();
      return created.thread;
    }
    return null;
  }

  async function deleteThread(threadId = activeThreadId) {
    if (!useThreads || !threadId) return;
    const resp = await doFetch(`${threadsUrl}/${encodeURIComponent(threadId)}`, {
      method: "DELETE",
      credentials: "same-origin",
    });
    if (!resp.ok) return;
    threads = threads.filter((t) => t.id !== threadId);
    if (!threads.length) {
      await loadThreads();
    } else {
      await selectThread(threads[0].id);
    }
  }

  async function stop() {
    activeAbort?.abort?.();
    const payload =
      typeof getCancelBody === "function"
        ? getCancelBody({ threadId: activeThreadId })
        : activeThreadId
          ? { thread_id: activeThreadId }
          : {};
    await doFetch(cancelUrl, {
      method: "POST",
      credentials: "same-origin",
      headers: jsonHeaders,
      body: JSON.stringify(payload),
    }).catch(() => {});
  }

  async function send(rawMessage) {
    if (streaming) return;
    const msg = String(rawMessage ?? inputEl?.value ?? "").trim();
    if (!msg) return;
    if (inputEl) {
      inputEl.value = "";
      composerCtrl.resize();
    }

    appendMessageBubble("user", msg);
    const turn = appendMessageBubble("assistant", "");
    const { bubble, bodyEl, proposalsEl } = turn || {};
    autoScroll.scrollToBottom(true);

    const startedAt = typeof performance !== "undefined" ? performance.now() : Date.now();
    activeAbort = typeof AbortController !== "undefined" ? new AbortController() : null;
    setBusy(true);
    updateActivity("Thinking...", startedAt);

    let fullText = "";
    let buildingCard = null;
    let proposalsRendered = false;

    const clearBuilding = () => {
      if (buildingCard) {
        buildingCard.remove();
        buildingCard = null;
      }
    };

    const flushStreamRender = rafThrottle(() => {
      if (!bodyEl) return;
      if (fenceTag) {
        const san = sanitizeStreamingProposals(fullText, fenceTag, { isFinal: false });
        renderMarkdownFn(bodyEl, san.text);
        if (proposalsEl) syncPendingProposalPlaceholder(proposalsEl, san);
      } else {
        renderMarkdownFn(bodyEl, fullText);
      }
      autoScroll.scrollToBottom();
    });

    try {
      const payload =
        typeof getRequestBody === "function"
          ? getRequestBody({ message: msg, threadId: activeThreadId })
          : activeThreadId
            ? { message: msg, thread_id: activeThreadId }
            : { message: msg };

      const resp = await doFetch(streamUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: jsonHeaders,
        body: JSON.stringify(payload),
        signal: activeAbort?.signal,
      });

      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        const detail = errData?.detail || errData?.message || "Advisor request failed.";
        if (bodyEl) bodyEl.textContent = detail;
        notify?.(detail, { tone: "danger" });
        return;
      }

      await readSSEStream(
        resp,
        (evType, ev) => {
          onEvent?.(evType, ev);
          if (evType === "meta" && ev.thread?.id) {
            activeThreadId = ev.thread.id;
          } else if (evType === "status") {
            if (ev.status === "cancelled" && !fullText && bodyEl) {
              bodyEl.textContent = "Stopped.";
            } else if (ev.message) {
              updateActivity(ev.message, startedAt);
            }
          } else if (evType === "tool_step" && (ev.label || ev.summary)) {
            updateActivity(ev.label || ev.summary, startedAt);
          } else if (evType === "text_delta") {
            fullText += String(ev.text || "");
            flushStreamRender();
          } else if (evType === "proposal_building" && proposalsEl) {
            clearBuilding();
            if (ev.building) {
              buildingCard = renderProposalCard({
                state: "building",
                title: (ev.titles || [])[0] || "",
              });
              proposalsEl.append(buildingCard);
              autoScroll.scrollToBottom();
            }
          } else if (evType === "proposals" && proposalsEl) {
            clearBuilding();
            proposalsRendered = true;
            renderProposalsBlock(proposalsEl, ev.items || [], ev.malformed || []);
            autoScroll.scrollToBottom();
          } else if (evType === "done") {
            flushStreamRender.cancel();
            clearBuilding();
            if (proposalsEl && fenceTag) {
              syncPendingProposalPlaceholder(proposalsEl, { buildingProposal: false });
            }
            const rawFinal = ev.clean_text ?? ev.content ?? fullText;
            const finalTxt = fenceTag
              ? sanitizeStreamingProposals(String(rawFinal), fenceTag, { isFinal: true }).text
              : String(rawFinal);
            if (bodyEl && finalTxt) renderMarkdownFn(bodyEl, finalTxt);
            if (proposalsEl && !proposalsRendered && Array.isArray(ev.proposals) && ev.proposals.length) {
              renderProposalsBlock(proposalsEl, ev.proposals, ev.malformed || []);
            }
            if (bubble && finalTxt) {
              bubble.append(
                renderTurnFooter({
                  text: finalTxt,
                  model: ev.model || "",
                  onRetry: () => send(msg),
                })
              );
            }
            autoScroll.scrollToBottom();
          } else if (evType === "error") {
            flushStreamRender.cancel();
            clearBuilding();
            if (proposalsEl && fenceTag) {
              syncPendingProposalPlaceholder(proposalsEl, { buildingProposal: false });
            }
            const errMsg = ev.message || ev.error || "Advisor request failed.";
            if (bodyEl) bodyEl.textContent = errMsg;
            notify?.(errMsg, { tone: "danger" });
          }
        },
        { signal: activeAbort?.signal }
      );
    } catch (err) {
      flushStreamRender.cancel();
      clearBuilding();
      if (proposalsEl && fenceTag) {
        syncPendingProposalPlaceholder(proposalsEl, { buildingProposal: false });
      }
      if (err?.name === "AbortError") {
        if (!fullText && bodyEl) bodyEl.textContent = "Stopped.";
      } else {
        if (bodyEl) bodyEl.textContent = "Connection error while streaming.";
        notify?.("Connection error while streaming.", { tone: "danger" });
      }
    } finally {
      flushStreamRender.cancel();
      activeAbort = null;
      stopActivity();
      setBusy(false);
    }
  }

  const onStopClick = () => stop();
  const onThreadChange = () => selectThread(threadSelectEl.value);
  const onNewThreadClick = () => createThread();
  const onDeleteThreadClick = () => deleteThread(activeThreadId);

  stopBtn?.addEventListener("click", onStopClick);
  threadSelectEl?.addEventListener("change", onThreadChange);
  newThreadBtn?.addEventListener("click", onNewThreadClick);
  deleteThreadBtn?.addEventListener("click", onDeleteThreadClick);

  renderStarterPrompts();

  return {
    send,
    stop,
    isStreaming: () => streaming,
    getThreadId: () => activeThreadId,
    loadThreads,
    selectThread,
    createThread,
    deleteThread,
    renderStarterPrompts,
    clear() {
      if (messagesEl) messagesEl.replaceChildren();
    },
    destroy() {
      stopActivity();
      composerCtrl.destroy();
      autoScroll.destroy();
      stopBtn?.removeEventListener("click", onStopClick);
      threadSelectEl?.removeEventListener("change", onThreadChange);
      newThreadBtn?.removeEventListener("click", onNewThreadClick);
      deleteThreadBtn?.removeEventListener("click", onDeleteThreadClick);
    },
  };
}
