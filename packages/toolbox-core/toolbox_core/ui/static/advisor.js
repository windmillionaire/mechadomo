/* Personal Toolbox Shared UI Chassis — D9 Advisor Shell, Resizer, Zero-Leak Proposals & Composer */

import { tbIcon } from "./icons.js";
import { copyText } from "./markdown.js";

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

  const onPointerDown = (e) => {
    if (e.button !== 0 && e.pointerType === "mouse") return;
    activePointerId = e.pointerId;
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
    const rect = container.getBoundingClientRect();
    if (rect.width <= 0) return;
    if (mode === "percent") {
      const relX = e.clientX - rect.left;
      const pct = (relX / rect.width) * 100;
      applyValue(pct, true);
    } else {
      const px = e.clientX - rect.left;
      applyValue(px, true);
    }
  };

  const endDrag = (e) => {
    if (activePointerId === null) return;
    if (e && e.pointerId !== undefined && e.pointerId !== activePointerId) return;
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

  function syncDom() {
    layout.classList.toggle("advisor-collapsed", !open);
    if (toggleBtn) toggleBtn.setAttribute("aria-expanded", String(open));
    if (scrim) scrim.hidden = !(open && isMobile());
  }

  function setOpen(nextOpen, { persist = true } = {}) {
    const target = Boolean(nextOpen);
    const changed = target !== open;
    open = target;
    syncDom();
    if (persist && storageKeyOpen && !isMobile()) {
      try {
        localStorage.setItem(storageKeyOpen, open ? "1" : "0");
      } catch {
        // ignore
      }
    }
    if (changed) {
      if (open && typeof onOpen === "function") onOpen();
      if (!open && typeof onClose === "function") onClose();
    }
  }

  const onToggleClick = () => setOpen(!open);
  const onCloseClick = () => setOpen(false);
  const onScrimClick = () => setOpen(false);
  const onResize = () => syncDom();

  const onKeyDown = (e) => {
    if (appShell?.hidden) return;
    if (document.querySelector("dialog:modal")) return;

    if (e.key === "Escape" && open && isMobile()) {
      e.preventDefault();
      setOpen(false);
      toggleBtn?.focus?.();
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

  syncDom();

  return {
    isOpen: () => open,
    setOpen,
    toggle: () => setOpen(!open),
    destroy() {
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

  const clearUndoTimer = () => {
    if (undoTimerId !== null) {
      window.clearTimeout(undoTimerId);
      undoTimerId = null;
    }
  };

  function render() {
    clearUndoTimer();
    card.onmouseenter = null;
    card.onmouseleave = null;
    card.onfocusin = null;
    card.onfocusout = null;
    card.dataset.state = state;
    card.replaceChildren();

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

        const scheduleExpire = () => {
          if (hovered || focused || state !== "applied") return;
          clearUndoTimer();
          undoStarted = performance.now();
          undoTimerId = window.setTimeout(() => {
            undoTimerId = null;
            undoBtn.remove();
            bar.remove();
          }, undoRemaining);
        };

        const pauseExpire = () => {
          if (undoTimerId === null) return;
          clearUndoTimer();
          undoRemaining = Math.max(250, undoRemaining - (performance.now() - undoStarted));
        };

        undoBtn.addEventListener("click", async () => {
          clearUndoTimer();
          undoBtn.disabled = true;
          try {
            await onUndo(proposal, card);
            state = "undone";
            render();
          } catch {
            undoBtn.disabled = false;
          }
        });

        card.onmouseenter = () => {
          hovered = true;
          pauseExpire();
        };
        card.onmouseleave = () => {
          hovered = false;
          scheduleExpire();
        };
        card.onfocusin = () => {
          focused = true;
          pauseExpire();
        };
        card.onfocusout = (e) => {
          if (!card.contains(e.relatedTarget)) {
            focused = false;
            scheduleExpire();
          }
        };

        row.append(undoBtn);
        card.append(row, bar);
        scheduleExpire();
        return;
      }

      card.append(row);
      return;
    }

    const doneRow = document.createElement("div");
    const statusBadge = document.createElement("span");
    statusBadge.className = "badge";
    statusBadge.textContent = state === "undone" ? "Undone" : "Dismissed";
    doneRow.append(statusBadge);
    card.append(doneRow);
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

  const onInput = () => resize();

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

  const isNearBottom = () =>
    scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight <= bottomThresholdPx;

  const onWheel = (e) => {
    if (e.deltaY < 0) following = false;
  };
  const onTouchMove = () => {
    if (!isNearBottom()) following = false;
  };
  const onScroll = () => {
    if (isNearBottom()) following = true;
  };

  scrollEl.addEventListener("wheel", onWheel, { passive: true });
  scrollEl.addEventListener("touchmove", onTouchMove, { passive: true });
  scrollEl.addEventListener("scroll", onScroll, { passive: true });

  return {
    scrollToBottom(force = false) {
      if (force) following = true;
      if (!following) return;
      scrollEl.scrollTop = scrollEl.scrollHeight;
    },
    isFollowing: () => following,
    reset() {
      following = true;
      scrollEl.scrollTop = scrollEl.scrollHeight;
    },
    destroy() {
      scrollEl.removeEventListener("wheel", onWheel);
      scrollEl.removeEventListener("touchmove", onTouchMove);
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
