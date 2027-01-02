import {
  ariaNotify,
  confirmDialog,
  flushPendingUndoCommits,
  renderMarkdown,
  scrollIntoViewSafe,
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
export const toggleAdvisorBtn = document.getElementById("toggle-advisor-btn");
export const advisorToggleCount = document.getElementById("advisor-toggle-count");
/** @type {HTMLAnchorElement | null} */
export const offlinePlanLink = /** @type {HTMLAnchorElement | null} */ (document.getElementById("offline-plan-link"));
/** @type {any} */
export const suiteMenu = document.getElementById("suite-menu");

export const workspaceLayoutEl = document.getElementById("workspace-layout");
export const advisorPaneEl = document.getElementById("advisor-pane");
export const advisorResizerEl = document.getElementById("advisor-resizer");
export const advisorScrimEl = document.getElementById("advisor-scrim");
export const chatCloseBtn = document.getElementById("chat-close-btn");

export const tripsHubView = document.getElementById("trips-hub-view");
export const hubFilterBar = document.getElementById("hub-filter-bar");
/** @type {HTMLInputElement | null} */
export const hubSearchInput = /** @type {HTMLInputElement | null} */ (document.getElementById("hub-search-input"));
export const tripsHubEmpty = document.getElementById("trips-hub-empty");
export const tripsHubGrid = document.getElementById("trips-hub-grid");
export const newTripBtn = document.getElementById("new-trip-btn");
export const emptyNewTripBtn = document.getElementById("empty-new-trip-btn");
export const emptyStateCopy = document.getElementById("empty-state-copy");

export const tripWorkspaceView = document.getElementById("trip-workspace-view");
export const backToTripsBtn = document.getElementById("back-to-trips-btn");
export const activeTripTitleEl = document.getElementById("active-trip-title");
export const tripContextMetaEl = document.getElementById("trip-context-meta");
export const contextTripSettingsBtn = document.getElementById("context-trip-settings-btn");
export const boardCostChip = document.getElementById("board-cost-chip");
export const tripTabsWrap = document.getElementById("trip-tabs-wrap");
export const tripTabsBar = document.getElementById("trip-tabs-bar");
export const tripDetailsPanel = document.getElementById("trip-details-panel");
export const mobileBottomNav = document.getElementById("mobile-bottom-nav");

export const sidebarTripName = document.getElementById("sidebar-active-trip-name");
export const sidebarTripMeta = document.getElementById("sidebar-trip-meta");
export const detailsTripDesc = document.getElementById("details-trip-desc");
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
export const liveSyncPill = document.getElementById("live-sync-pill");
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

export const pendingUpdatesHost = document.getElementById("pending-updates-host");
/** @type {HTMLElement | null} */
export const boardPaneScroll = /** @type {HTMLElement | null} */ (document.getElementById("board-pane"));
export const boardContent = document.getElementById("board-content");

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

export function setChatBadgeCount(count) {
  if (!advisorToggleCount) return;
  const n = Math.max(0, Number(count || 0));
  advisorToggleCount.dataset.count = String(n);
  const inner = advisorToggleCount.querySelector("span") || advisorToggleCount;
  inner.textContent = n > 99 ? "99+" : String(n);
  const expanded = toggleAdvisorBtn?.getAttribute("aria-expanded") === "true";
  advisorToggleCount.hidden = n === 0 || expanded || !state.activeTripId;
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

// ── App-Styled Inline Form Validation (replaces native dark-on-dark popups) ─

function linkFieldErrorId(control, errorId, shown) {
  if (!control || !errorId) return;
  const ids = (control.getAttribute("aria-describedby") || "")
    .split(/\s+/)
    .filter((id) => id && id !== errorId);
  if (shown) ids.push(errorId);
  if (ids.length) control.setAttribute("aria-describedby", ids.join(" "));
  else control.removeAttribute("aria-describedby");
}

function getFieldErrorContainer(control) {
  return control.closest(".field") || control.parentElement;
}

function setFieldError(control, message) {
  if (!control) return;
  const host = getFieldErrorContainer(control);
  const errorId = `${control.id || control.name || "field"}-validation-error`;
  let errEl = host?.querySelector(`.field-error[data-for="${errorId}"]`) || null;
  if (message) {
    if (!errEl && host) {
      errEl = document.createElement("span");
      errEl.id = errorId;
      errEl.className = "field-error";
      errEl.dataset.for = errorId;
      host.append(errEl);
    }
    if (errEl) {
      errEl.textContent = message;
      errEl.hidden = false;
    }
    control.setAttribute("aria-invalid", "true");
    linkFieldErrorId(control, errorId, true);
  } else {
    if (errEl) {
      errEl.textContent = "";
      errEl.hidden = true;
    }
    control.setAttribute("aria-invalid", "false");
    linkFieldErrorId(control, errorId, false);
  }
}

function getControlValidationMessage(control) {
  if (!control || control.disabled || control.closest("[hidden]")) return "";
  const isTextLike =
    control.tagName === "TEXTAREA" ||
    (control.tagName === "INPUT" && !["checkbox", "radio", "file", "hidden", "submit", "button", "reset"].includes(control.type));
  if (control.required && isTextLike && !String(control.value || "").trim()) {
    return control.dataset.requiredMsg || "This field is required.";
  }
  if (!control.validity) return "";
  if (control.validity.valueMissing) {
    return control.dataset.requiredMsg || "This field is required.";
  }
  if (control.validity.typeMismatch && control.type === "url") {
    return "Enter a valid URL starting with https:// or http://.";
  }
  if (control.validity.badInput && control.type === "number") {
    return "Enter a valid number.";
  }
  if (control.validity.rangeUnderflow) {
    return control.min !== "" ? `Enter ${control.min} or greater.` : "Value is too low.";
  }
  if (control.validity.rangeOverflow) {
    return control.max !== "" ? `Enter ${control.max} or less.` : "Value is too high.";
  }
  if (control.validity.patternMismatch || control.validity.tooShort || control.validity.tooLong) {
    return control.validationMessage || "Check this value.";
  }
  return "";
}

export function clearFormValidation(form) {
  if (!form) return;
  for (const el of form.querySelectorAll("input, select, textarea")) {
    setFieldError(el, "");
  }
}

export function wireFormValidation(form, { customValidate = null } = {}) {
  if (!form || form.dataset.validationWired === "1") return;
  form.dataset.validationWired = "1";
  form.noValidate = true;

  for (const el of form.querySelectorAll("input, select, textarea")) {
    if (!el.hasAttribute("aria-invalid")) {
      el.setAttribute("aria-invalid", "false");
    }
  }

  const revalidateControl = (control) => {
    if (!control?.matches?.("input, select, textarea")) return;
    if (control.getAttribute("aria-invalid") !== "true") return;
    const msg = getControlValidationMessage(control);
    setFieldError(control, msg);
  };

  form.addEventListener("input", (ev) => {
    revalidateControl(ev.target);
  });
  form.addEventListener("change", (ev) => {
    revalidateControl(ev.target);
  });

  form.addEventListener("submit", (ev) => {
    const submitter = ev.submitter instanceof HTMLElement ? ev.submitter : null;
    if (
      submitter &&
      (submitter.hasAttribute("formnovalidate") || submitter.getAttribute("value") === "cancel")
    ) {
      clearFormValidation(form);
      return;
    }

    let firstInvalid = null;
    const controls = Array.from(form.querySelectorAll("input, select, textarea"));
    for (const control of controls) {
      const msg = getControlValidationMessage(control);
      setFieldError(control, msg);
      if (msg && !firstInvalid) firstInvalid = control;
    }

    if (typeof customValidate === "function") {
      const customErrors = customValidate(form) || [];
      for (const { el: ctrl, message } of customErrors) {
        if (!ctrl || !message) continue;
        setFieldError(ctrl, message);
        if (!firstInvalid) firstInvalid = ctrl;
      }
    }

    if (firstInvalid) {
      ev.preventDefault();
      const closedDetails = firstInvalid.closest("details:not([open])");
      if (closedDetails) closedDetails.open = true;
      firstInvalid.focus();
      scrollIntoViewSafe(firstInvalid, { behavior: "smooth", block: "center" });
    }
  });
}
