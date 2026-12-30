import {
  ariaNotify,
  confirmDialog,
  flushPendingUndoCommits,
  renderMarkdown,
  showToast as sharedShowToast,
  showUndoToast,
} from "toolbox-ui";
import { copyText } from "../travel_utils.js";
import { ARTIFACT_LINK_SENTINEL, state } from "./state.js";

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);

// Cached shell DOM references
export const authView = document.getElementById("auth-view");
export const appShell = document.getElementById("app-shell");
export const authError = document.getElementById("auth-error");
export const googleSlot = document.getElementById("google-signin-slot");

export const topbarEl = document.querySelector(".topbar");
export const activeTripTitleEl = document.getElementById("active-trip-title");
export const stageBar = document.getElementById("stage-bar");
export const mobileStageBar = document.getElementById("mobile-stage-bar");
/** @type {HTMLAnchorElement | null} */
export const offlinePlanLink = /** @type {HTMLAnchorElement | null} */ (document.getElementById("offline-plan-link"));
/** @type {any} */
export const suiteMenu = document.getElementById("suite-menu");
export const studioSplitEl = document.getElementById("studio-split");

export const sidebar = document.getElementById("sidebar");
export const sidebarScrim = document.getElementById("sidebar-scrim");
export const sidebarToggleBtn = document.getElementById("sidebar-toggle-btn");
export const newTripBtn = document.getElementById("new-trip-btn");
export const emptyNewTripBtn = document.getElementById("empty-new-trip-btn");
export const tripListEl = document.getElementById("trip-list");
export const sidebarActiveGroup = document.getElementById("sidebar-active-trip-group");
export const sidebarTripName = document.getElementById("sidebar-active-trip-name");
export const sidebarTripMeta = document.getElementById("sidebar-trip-meta");
export const sidebarTripCost = document.getElementById("sidebar-trip-cost");
export const sidebarParticipants = document.getElementById("sidebar-participants");
export const editTripBtn = document.getElementById("edit-trip-btn");
export const deleteTripBtn = document.getElementById("delete-trip-btn");
export const sidebarArtifactList = document.getElementById("sidebar-artifact-list");
export const uploadListEl = document.getElementById("upload-list");
export const memberQuotaCard = document.getElementById("member-quota-card");
export const memberQuotaPct = document.getElementById("member-quota-pct");
export const memberQuotaFill = document.getElementById("member-quota-fill");
export const memberQuotaDetail = document.getElementById("member-quota-detail");

export const chatBar = document.getElementById("chat-bar");
/** @type {HTMLSelectElement | null} */
export const modelSelect = /** @type {HTMLSelectElement | null} */ (document.getElementById("model-select"));
export const liveSyncPill = document.getElementById("live-sync-pill");
export const chatEmptyState = document.getElementById("chat-empty-state");
export const emptyStateCopy = document.getElementById("empty-state-copy");
export const activeSpeakerBanner = document.getElementById("active-speaker-banner");
export const chatScroll = document.getElementById("chat-scroll");
export const starterCards = document.getElementById("starter-cards");
export const turnListEl = document.getElementById("turn-list");
/** @type {HTMLFormElement | null} */
export const composerForm = /** @type {HTMLFormElement | null} */ (document.getElementById("composer"));
/** @type {HTMLTextAreaElement | null} */
export const promptInput = /** @type {HTMLTextAreaElement | null} */ (document.getElementById("prompt-input"));
export const pendingAttachEl = document.getElementById("pending-attachments");
/** @type {HTMLInputElement | null} */
export const fileInput = /** @type {HTMLInputElement | null} */ (document.getElementById("file-input"));
export const uploadStatus = document.getElementById("upload-status");
/** @type {HTMLButtonElement | null} */
export const sendBtn = /** @type {HTMLButtonElement | null} */ (document.getElementById("send-btn"));
/** @type {HTMLButtonElement | null} */
export const stopBtn = /** @type {HTMLButtonElement | null} */ (document.getElementById("stop-btn"));
export const mobileChatCount = document.getElementById("mobile-chat-count");

export const boardPaneBar = document.getElementById("board-pane-bar");
export const boardPaneLabel = document.getElementById("board-pane-label");
export const boardCostChip = document.getElementById("board-cost-chip");
export const boardExpandBtn = document.getElementById("board-expand-btn");
export const boardEmpty = document.getElementById("board-empty");
export const pendingUpdatesHost = document.getElementById("pending-updates-host");
/** @type {HTMLElement | null} */
export const boardPaneScroll = /** @type {HTMLElement | null} */ (document.querySelector(".board-pane-scroll"));
export const boardContent = document.getElementById("board-content");
/** @type {HTMLElement | null} */
export const workspaceEl = /** @type {HTMLElement | null} */ (document.querySelector(".workspace"));

export function resetBoardScroll() {
  if (boardPaneScroll) boardPaneScroll.scrollTop = 0;
}

// ── 5-Second Undo Toast & Canonical Confirm Dialog ──────────────────────

export function flushPendingToastCommit() {
  flushPendingUndoCommits({ keepalive: true });
  return Promise.resolve();
}

export function announceToast(message, hasAction = false) {
  ariaNotify(hasAction ? `${message}. Actions available.` : message);
}

export function showToast(
  message,
  { undoLabel = "Undo", onUndo = null, onCommit = null, durationMs = 5000, tone = "info" } = {},
) {
  const mappedTone = tone === "info" ? "accent" : tone;
  const safeCommit = typeof onCommit === "function"
    ? (opts = {}) => {
      Promise.resolve(onCommit(opts)).catch((err) => {
        if (err?.message) sharedShowToast(err.message, { tone: "danger" });
      });
    }
    : null;

  if (typeof onUndo === "function") {
    return showUndoToast(message, {
      tone: mappedTone,
      durationMs: Math.max(durationMs, 5000),
      undoLabel,
      onUndo: () => {
        Promise.resolve(onUndo()).catch((err) => {
          if (err?.message) sharedShowToast(err.message, { tone: "danger" });
        });
      },
      onCommit: safeCommit,
    });
  }
  return sharedShowToast(message, {
    tone: mappedTone,
    durationMs,
    onCommit: safeCommit,
  });
}

export function confirmAction({
  title = "Confirm action",
  body = "",
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  danger = false,
} = {}) {
  return confirmDialog({
    title,
    message: body,
    confirmLabel,
    cancelLabel,
    danger,
  });
}

export function copyTextToClipboard(text) {
  return copyText(text);
}

export function setMobileChatCount(count) {
  if (!mobileChatCount) return;
  const inner = mobileChatCount.querySelector("span") || mobileChatCount;
  inner.textContent = String(count);
  mobileChatCount.hidden = count === 0;
}

export function fillAttachmentSelect(selectEl, current = "") {
  selectEl.replaceChildren(new Option("None", ""));
  for (const u of state.tripDetail?.uploads || []) {
    selectEl.append(new Option(u.original_name || u.filename, u.filename));
  }
  selectEl.value = current || "";
}

export function renderTravelMarkdown(container, source) {
  if (!container) return;
  const raw = String(source || "");
  // Convert [Label](artifact://slug) and [Label](artifacts/slug[/data.json]) outside fenced code blocks
  const parts = raw.split(/(```[\s\S]*?```|`[^`\n]+`)/g);
  const rewritten = parts
    .map((segment, idx) => {
      if (idx % 2 === 1) return segment;
      return segment.replace(
        /\[([^\]\n]+)\]\(((?:artifact:\/\/|(?:file:\/\/\/workspace\/)?artifacts\/)([a-z0-9_-]+)(?:\/data\.json)?)\)/gi,
        (_, label, _href, slug) => `[${label}](${ARTIFACT_LINK_SENTINEL}${encodeURIComponent(slug)})`,
      );
    })
    .join("");
  renderMarkdown(container, rewritten);
  for (const link of container.querySelectorAll(`a[href^="${ARTIFACT_LINK_SENTINEL}"]`)) {
    const slug = decodeURIComponent(link.getAttribute("href").slice(ARTIFACT_LINK_SENTINEL.length));
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "inline-artifact-link";
    btn.dataset.artifactSlug = slug;
    btn.textContent = link.textContent || slug;
    link.replaceWith(btn);
  }
}
