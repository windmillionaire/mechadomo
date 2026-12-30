/* Health Tracker — DOM Utilities, Timezone/Date Helpers & Busy Feedback */

import { ariaNotify, confirmDialog, copyText, htmlTableToMarkdown, showToast } from "toolbox-ui";
import { state } from "./state.js";

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);

export function setText(id, txt) {
  const el = $(id);
  if (el) el.textContent = txt;
}

export function setButtonText(btn, text) {
  if (!btn) return;
  const span = btn.querySelector("span:not(.btn-content)") || btn.querySelector(".btn-content > span") || btn;
  span.textContent = text;
}

export function isTypingTarget(el) {
  if (!el || !(el instanceof HTMLElement)) return false;
  return Boolean(el.closest("input, textarea, select, [contenteditable='true'], [contenteditable='']"));
}

export function detectClientTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  } catch {
    return "";
  }
}

export function syncTimezoneCookie() {
  const tz = detectClientTimezone();
  if (!tz) return "";
  try {
    const sec = window.location?.protocol === "https:" ? "; Secure" : "";
    document.cookie = `toolbox_tz=${encodeURIComponent(tz)}; Path=/; Max-Age=31536000; SameSite=Lax${sec}`;
  } catch {
    /* ignore cookie restrictions */
  }
  return tz;
}

export function tzHeaders(extra = {}) {
  const tz = detectClientTimezone();
  return tz ? { "X-Timezone": tz, ...extra } : { ...extra };
}

export function localIsoDate() {
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.Now?.plainDateISO) {
    try {
      return globalThis.Temporal.Now.plainDateISO().toString();
    } catch {
      /* fall through */
    }
  }
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function activeTodayIso() {
  return state.dashboard?.today || localIsoDate();
}

export function localIsoDatetime() {
  const d = new Date();
  return `${localIsoDate()}T${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

export function toDatetimeLocalValue(raw, fallbackDate = "") {
  const s = String(raw || "").trim().replace(" ", "T");
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(s)) return s.slice(0, 16);
  const d = (fallbackDate || s || localIsoDate()).slice(0, 10);
  if (/^\d{4}-\d{2}-\d{2}$/.test(d)) return `${d}T12:00`;
  return localIsoDatetime();
}

export function addIsoDays(isoDate, deltaDays) {
  const base = String(isoDate || localIsoDate()).slice(0, 10);
  const [y, m, d] = base.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return base;
  dt.setDate(dt.getDate() + Number(deltaDays || 0));
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
}

export function weekdayMetaForIso(isoDate) {
  const [y, m, d] = String(isoDate || "").slice(0, 10).split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return { letter: "?", short: "" };
  const letters = ["S", "M", "T", "W", "T", "F", "S"];
  const shorts = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const idx = dt.getDay();
  return { letter: letters[idx], short: shorts[idx] };
}

export function prevIsoDateStr(isoDate) {
  if (!isoDate || isoDate.length < 10) return "";
  const [y, m, d] = isoDate.slice(0, 10).split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return "";
  dt.setDate(dt.getDate() - 1);
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
}

export function formatDayGroupHeading(isoDate) {
  if (!isoDate || isoDate.length < 10) return isoDate || "Unknown Date";
  const ds = isoDate.slice(0, 10);
  const [y, m, d] = ds.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return ds;
  const nice = dt.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
  const today = localIsoDate();
  if (ds === today) return `Today · ${nice}`;
  if (ds === prevIsoDateStr(today)) return `Yesterday · ${nice}`;
  return nice;
}

export function formatTimelineShortTime(rawTs) {
  const s = String(rawTs || "").trim();
  const idx = s.indexOf("T");
  if (idx === -1 || s.length < idx + 6) return "";
  const hh = Number(s.slice(idx + 1, idx + 3));
  const mm = s.slice(idx + 4, idx + 6);
  if (Number.isNaN(hh)) return s.slice(idx + 1, idx + 6);
  const ampm = hh >= 12 ? "PM" : "AM";
  const h12 = hh % 12 || 12;
  return `${h12}:${mm} ${ampm}`;
}

// ── App & Omni-Log Busy Feedback ─────────────────────────────────────────────

const _appBusyTasks = new Map();
let _appBusySeq = 0;
let _omniBusy = false;
let _omniBusyTimer = null;
let _omniBusyStartMs = 0;
let _omniBusySlowText = "";

export function isOmniBusy() {
  return _omniBusy;
}

export function syncAppBusyBar() {
  const bar = $("app-busy-bar");
  if (!bar) return;
  let visibleLabel = "";
  for (const task of _appBusyTasks.values()) {
    if (task.visible) {
      visibleLabel = task.label || "Working";
      break;
    }
  }
  const show = Boolean(visibleLabel) && !_omniBusy;
  bar.hidden = !show;
  if (show) {
    bar.setAttribute("aria-label", visibleLabel);
  }
}

export function beginAppBusy(label = "Working", { immediate = false, delayMs = 180 } = {}) {
  const token = ++_appBusySeq;
  const entry = { label, visible: Boolean(immediate), timer: null };
  _appBusyTasks.set(token, entry);
  if (immediate || delayMs <= 0) {
    entry.visible = true;
    syncAppBusyBar();
  } else {
    entry.timer = window.setTimeout(() => {
      const cur = _appBusyTasks.get(token);
      if (!cur) return;
      cur.timer = null;
      cur.visible = true;
      syncAppBusyBar();
    }, delayMs);
  }
  return token;
}

export function endAppBusy(token) {
  if (!token) return;
  const entry = _appBusyTasks.get(token);
  if (!entry) return;
  if (entry.timer) window.clearTimeout(entry.timer);
  _appBusyTasks.delete(token);
  syncAppBusyBar();
}

export function createSpinnerEl(extraClass = "") {
  const sp = document.createElement("progress");
  sp.className = extraClass ? `loading-spinner ${extraClass}` : "loading-spinner";
  sp.setAttribute("aria-hidden", "true");
  return sp;
}

export function setButtonBusy(btn, busy, busyLabel = "") {
  if (!btn || !(btn instanceof HTMLElement)) return;
  /** @type {any} */
  const el = btn;
  if (busy) {
    if (!el.dataset.busyActive) {
      el._busySavedNodes = Array.from(el.childNodes);
      el.dataset.busyActive = "1";
    }
    el.disabled = true;
    el.classList.add("is-busy");
    const labelText = busyLabel || (el.textContent || "").trim() || "Working…";
    const sp = createSpinnerEl("btn-spinner");
    const span = document.createElement("span");
    span.textContent = labelText;
    el.replaceChildren(sp, span);
    return;
  }
  el.classList.remove("is-busy");
  el.disabled = false;
  if (el.dataset.busyActive) {
    delete el.dataset.busyActive;
    if (Array.isArray(el._busySavedNodes)) {
      el.replaceChildren(...el._busySavedNodes);
    }
    delete el._busySavedNodes;
  }
}

export function setChipBusy(chipEl, busy) {
  if (!chipEl || !(chipEl instanceof HTMLElement)) return;
  const actBtn = /** @type {HTMLButtonElement | null} */ (
    chipEl.matches("button") ? chipEl : chipEl.querySelector(".nudge-chip-action")
  );
  if (busy) {
    chipEl.classList.add("is-busy");
    if (actBtn) {
      actBtn.disabled = true;
      if (!actBtn.querySelector(".chip-spinner")) {
        actBtn.prepend(createSpinnerEl("chip-spinner"));
      }
    }
    return;
  }
  chipEl.classList.remove("is-busy");
  if (actBtn) {
    actBtn.disabled = false;
    actBtn.querySelector(".chip-spinner")?.remove();
  }
}

export function syncOmniFeedbackSlot() {
  const slot = $("omni-feedback-slot");
  if (!slot) return;
  const hasStatus = Boolean($("omni-status")?.textContent?.trim());
  slot.classList.toggle("has-feedback", _omniBusy || hasStatus);
}

export function setOmniStatus(text, { tone = "muted" } = {}) {
  const el = $("omni-status");
  if (!el) return;
  el.textContent = text || "";
  if (tone && tone !== "muted" && text) {
    el.dataset.tone = tone;
  } else {
    delete el.dataset.tone;
  }
  syncOmniFeedbackSlot();
}

/** @param {Record<string, any>} [opts] */
export function updateOmniBusy({
  phaseText,
  buttonLabel,
  progressLabel,
  progressValue,
  progressMax,
  slowPhaseText,
} = {}) {
  if (phaseText !== undefined) {
    setText("omni-busy-text", phaseText);
  }
  if (slowPhaseText !== undefined) {
    _omniBusySlowText = slowPhaseText || "";
  }
  if (buttonLabel !== undefined) {
    setText("omni-submit-label", buttonLabel);
  }
  const prog = $("omni-progress");
  if (prog) {
    if (progressLabel) prog.setAttribute("aria-label", progressLabel);
    if (typeof progressValue === "number" && typeof progressMax === "number" && progressMax > 0) {
      prog.max = progressMax;
      prog.value = Math.min(progressMax, Math.max(0, progressValue));
    } else if (progressValue === null) {
      prog.removeAttribute("value");
      prog.removeAttribute("max");
    }
  }
}

export function setOmniBusy(active, opts = {}) {
  _omniBusy = Boolean(active);
  if (_omniBusyTimer) {
    window.clearInterval(_omniBusyTimer);
    _omniBusyTimer = null;
  }

  const card = $("omni-card");
  const prog = $("omni-progress");
  const pill = $("omni-busy-pill");
  const elapsedEl = $("omni-busy-elapsed");
  const statusEl = $("omni-status");
  const submitBtn = $("omni-submit-btn");
  const submitSpinner = submitBtn?.querySelector(".btn-spinner");
  const input = $("omni-input");
  const pickBtn = $("omni-pick-file-btn");
  const clearBtn = $("omni-clear-file-btn");

  card?.classList.toggle("is-busy", _omniBusy);
  if (prog) prog.hidden = !_omniBusy;
  if (pill) pill.hidden = !_omniBusy;
  if (statusEl) statusEl.classList.toggle("is-suppressed", _omniBusy);
  if (submitBtn) {
    submitBtn.disabled = _omniBusy;
    submitBtn.classList.toggle("is-busy", _omniBusy);
  }
  if (submitSpinner) submitSpinner.hidden = !_omniBusy;
  if (input) input.readOnly = _omniBusy;
  if (pickBtn) pickBtn.disabled = _omniBusy;
  if (clearBtn) clearBtn.disabled = _omniBusy;

  if (_omniBusy) {
    _omniBusyStartMs = Date.now();
    _omniBusySlowText = opts.slowPhaseText || "";
    if (elapsedEl) {
      elapsedEl.hidden = true;
      elapsedEl.textContent = "";
    }
    updateOmniBusy({
      phaseText: opts.phaseText || "Parsing & saving…",
      buttonLabel: opts.buttonLabel || "Logging…",
      progressLabel: opts.progressLabel || "Logging health entry",
      progressValue: opts.progressValue !== undefined ? opts.progressValue : null,
      progressMax: opts.progressMax,
      slowPhaseText: opts.slowPhaseText || "",
    });
    _omniBusyTimer = window.setInterval(() => {
      if (!_omniBusy) return;
      const secs = Math.floor((Date.now() - _omniBusyStartMs) / 1000);
      if (elapsedEl && secs >= 1) {
        elapsedEl.hidden = false;
        elapsedEl.textContent = `${secs}s`;
      }
      if (secs >= 3 && _omniBusySlowText) {
        setText("omni-busy-text", _omniBusySlowText);
        _omniBusySlowText = "";
      }
    }, 500);
  } else {
    _omniBusySlowText = "";
    setText("omni-submit-label", "Log Entry");
    if (prog) {
      prog.removeAttribute("value");
      prog.removeAttribute("max");
    }
    if (elapsedEl) {
      elapsedEl.hidden = true;
      elapsedEl.textContent = "";
    }
  }

  syncOmniFeedbackSlot();
  syncAppBusyBar();
}

// ── Confirmation Modal (D7), Clipboard, Toast A11y & Suite Menu (D6) ─────────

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

export function confirmRawImageUpload(kindLabel = "medical screenshot or scanned PDF") {
  return confirmAction({
    title: "Send raw image to Gemini?",
    body: `This ${kindLabel} cannot be PII-scrubbed locally. Send the raw image/PDF to Gemini for extraction? Non-lab attachments are purged from the server immediately afterward.`,
    confirmLabel: "Send to Gemini",
    cancelLabel: "Cancel",
  });
}

export async function copyTextSafe(text) {
  return await copyText(text);
}

export function announceToast(message, hasAction = false) {
  ariaNotify(hasAction ? `${message}. Actions available.` : message);
}

export function syncSuiteMenu(suite = state.suite, user = state.user) {
  const menu = $("suite-menu");
  if (menu && typeof menu.setSuite === "function") {
    menu.setSuite(suite || { suite_apps: [] }, user || null);
  }
}

export function closeSuiteSwitcherPopover() {
  $("suite-menu")?.close?.();
}

export function wireTablePaste(textarea, { label = "composer" } = {}) {
  if (!textarea) return;
  textarea.addEventListener("paste", (e) => {
    const html = e.clipboardData?.getData("text/html") || "";
    const mdTable = htmlTableToMarkdown(html);
    if (mdTable) {
      e.preventDefault();
      const start = textarea.selectionStart ?? textarea.value.length;
      const end = textarea.selectionEnd ?? textarea.value.length;
      const prefix = start > 0 && !textarea.value.slice(0, start).endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${mdTable}\n`;
      textarea.value = textarea.value.slice(0, start) + insert + textarea.value.slice(end);
      const pos = start + insert.length;
      textarea.selectionStart = textarea.selectionEnd = pos;
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
      showToast(`Formatted pasted table for ${label}`, { tone: "accent" });
    }
  });
}

export function wireScrollFadeFallbacks() {
  if (CSS.supports("animation-timeline", "scroll()") || typeof IntersectionObserver === "undefined") {
    return;
  }
  for (const scroller of document.querySelectorAll(".tabs-bar, .h-scroll-fade")) {
    const first = scroller.firstElementChild;
    const last = scroller.lastElementChild;
    if (!first || !last || first === last) continue;
    const obs = new IntersectionObserver(
      (entries) => {
        for (const { target, intersectionRatio } of entries) {
          scroller.classList.toggle(target === first ? "more-start" : "more-end", intersectionRatio < 1);
        }
      },
      { root: scroller, threshold: 1, rootMargin: "1px" },
    );
    obs.observe(first);
    obs.observe(last);
  }
}
