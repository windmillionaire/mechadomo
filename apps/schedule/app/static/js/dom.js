/* Schedule — DOM Helpers, Formatters, Capacity Bars & Attachment Previews */

import { getEffectiveTimezone, tbIcon } from "toolbox-ui";
import { state } from "./state.js";

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);

export const MAX_UPLOAD_BYTES = 12 * 1024 * 1024;
const ALLOWED_UPLOAD_MIMES = new Set([
  "image/png",
  "image/jpeg",
  "image/jpg",
  "image/webp",
  "image/gif",
  "image/heic",
  "image/heif",
  "application/pdf",
]);
const ALLOWED_UPLOAD_EXTS = [".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif", ".pdf"];

export function browserTimezone() {
  return getEffectiveTimezone(state.suitePrefs);
}

export function formatMins(mins) {
  const m = Math.max(0, Math.round(Number(mins) || 0));
  if (m === 0) return "0m";
  const h = Math.floor(m / 60);
  const rem = m % 60;
  if (h && rem) return `${h}h ${rem}m`;
  if (h) return `${h}h`;
  return `${rem}m`;
}

export function addDaysIso(iso, delta) {
  const [y, m, d] = String(iso).split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + delta));
  return dt.toISOString().slice(0, 10);
}

export function formatDayLabel(iso, todayIso) {
  if (!iso) return "Backlog";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  const wd = dt.toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" });
  const md = dt.toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
  if (iso === todayIso) return `Today · ${wd}, ${md}`;
  if (todayIso && iso === addDaysIso(todayIso, 1)) return `Tomorrow · ${wd}, ${md}`;
  return `${wd}, ${md}`;
}

export function formatShortDay(iso, todayIso) {
  if (!iso) return "Backlog";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  const wd = dt.toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" });
  const dayNum = dt.getUTCDate();
  if (iso === todayIso) return "Today";
  if (todayIso && iso === addDaysIso(todayIso, 1)) return "Tmrw";
  return `${wd} ${dayNum}`;
}

export function setCountBadge(id, count, { hideZero = false } = {}) {
  const el = $(id);
  if (!el) return;
  const inner = el.querySelector("span") || el;
  inner.textContent = String(count);
  if (hideZero) el.hidden = count === 0;
}

export function setButtonLoading(btn, loading) {
  if (!btn) return;
  btn.dataset.loading = loading ? "true" : "false";
  btn.disabled = Boolean(loading);
  if (loading) {
    btn.setAttribute("aria-busy", "true");
  } else {
    btn.removeAttribute("aria-busy");
  }
}

export function allLoadedTasks() {
  const map = new Map();
  if (state.taskParents && typeof state.taskParents === "object") {
    for (const parent of Object.values(state.taskParents)) {
      if (parent && parent.id) map.set(parent.id, parent);
      for (const sub of parent?.subtasks || []) {
        if (sub && sub.id && !map.has(sub.id)) map.set(sub.id, sub);
      }
    }
  }
  for (const t of state.carryover) map.set(t.id, t);
  if (state.todayDay) {
    for (const t of state.todayDay.tasks || []) map.set(t.id, t);
  }
  for (const d of state.days) {
    for (const t of d.tasks || []) map.set(t.id, t);
  }
  for (const t of state.backlog) map.set(t.id, t);
  return map;
}

/**
 * Render a CORE-4 `.tb-stacked-bar` segment list for day capacity (leading Done + open Must/Should/Want).
 * @param {HTMLElement | null} bar
 * @param {{ doneEl?: HTMLElement | null, mustEl: HTMLElement | null, shouldEl: HTMLElement | null, wantEl: HTMLElement | null }} segs
 * @param {{ usable_mins?: number, planned_mins?: number, done_mins?: number, total_mins?: number, must_mins?: number, should_mins?: number, want_mins?: number, status?: string, load_pct?: number }} summary
 */
export function setStackedCapacityBar(bar, { doneEl = null, mustEl, shouldEl, wantEl }, summary) {
  if (!bar || !mustEl || !shouldEl || !wantEl) return;

  const doneMins = Math.max(0, Number(summary.done_mins) || 0);
  const mustMins = Math.max(0, Number(summary.must_mins) || 0);
  const shouldMins = Math.max(0, Number(summary.should_mins) || 0);
  const wantMins = Math.max(0, Number(summary.want_mins) || 0);
  const openSum = mustMins + shouldMins + wantMins;
  const totalMins = Math.max(
    Number(summary.total_mins) || 0,
    (doneEl ? doneMins : 0) + Math.max(Number(summary.planned_mins) || 0, openSum),
  );
  const usable = Math.max(1, Number(summary.usable_mins) || 0);
  const denom = Math.max(usable, totalMins);

  let rem = 100;
  const alloc = (mins, el) => {
    if (!el) return;
    const rawPct = mins > 0 ? Math.max(1, Math.round((mins / denom) * 100)) : 0;
    const pct = Math.min(rem, rawPct);
    rem -= pct;
    el.hidden = pct <= 0;
    el.style.setProperty("--seg", `${pct}%`);
  };

  alloc(doneEl ? doneMins : 0, doneEl);
  alloc(mustMins, mustEl);
  alloc(shouldMins, shouldEl);
  alloc(wantMins, wantEl);

  bar.classList.toggle("over", summary.status === "over");
  bar.setAttribute("aria-valuenow", String(Math.min(100, Number(summary.load_pct) || 0)));
}

/**
 * Create a self-contained CORE-4 `.tb-stacked-bar` element for day capacity (used in Matrix headers & Board columns).
 * @param {{ usable_mins?: number, planned_mins?: number, done_mins?: number, total_mins?: number, must_mins?: number, should_mins?: number, want_mins?: number, status?: string, load_pct?: number }} summary
 * @param {{ compact?: boolean }} [opts]
 * @returns {HTMLDivElement}
 */
export function buildStackedCapacityBar(summary, { compact = false } = {}) {
  const bar = document.createElement("div");
  bar.className = `tb-stacked-bar capacity-bar${compact ? " capacity-bar-compact" : ""}`;
  const doneEl = document.createElement("span");
  doneEl.className = "tb-stacked-seg seg-done";
  doneEl.dataset.series = "done";
  const mustEl = document.createElement("span");
  mustEl.className = "tb-stacked-seg seg-must";
  const shouldEl = document.createElement("span");
  shouldEl.className = "tb-stacked-seg seg-should";
  const wantEl = document.createElement("span");
  wantEl.className = "tb-stacked-seg seg-want";
  bar.append(doneEl, mustEl, shouldEl, wantEl);
  setStackedCapacityBar(bar, { doneEl, mustEl, shouldEl, wantEl }, summary);
  return bar;
}

export function applyCapacityBar(prefix, summary) {
  setStackedCapacityBar(
    $(`${prefix}-bar`),
    {
      doneEl: $(`${prefix}-fill-done`),
      mustEl: $(`${prefix}-fill-must`),
      shouldEl: $(`${prefix}-fill-should`),
      wantEl: $(`${prefix}-fill-want`),
    },
    summary,
  );
}

export function statusBadgeMeta(status, overByMins) {
  if (status === "off") return { text: "Day Off", cls: "badge" };
  if (status === "empty") return { text: "Open", cls: "badge" };
  if (status === "over") return { text: `Over by ${formatMins(overByMins)}`, cls: "badge badge-warn" };
  if (status === "full") return { text: "Full", cls: "badge badge-must" };
  return { text: "Balanced", cls: "badge badge-ok" };
}

export function validateUploadFile(file) {
  if (!file) return { ok: false, error: "No file selected." };
  if (file.size > MAX_UPLOAD_BYTES) {
    return { ok: false, error: "File is too large (12 MB max)." };
  }
  const mime = String(file.type || "").toLowerCase().split(";")[0].trim();
  const name = String(file.name || "").toLowerCase();
  const mimeOk = ALLOWED_UPLOAD_MIMES.has(mime);
  const extOk = ALLOWED_UPLOAD_EXTS.some((ext) => name.endsWith(ext));
  if (!mimeOk && !extOk) {
    return { ok: false, error: "Unsupported file type. Use PNG, JPEG, WebP, GIF, HEIC, or PDF." };
  }
  return { ok: true, error: "" };
}

export function formatFileSize(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export function extractPastedMediaFile(clipboardData) {
  if (!clipboardData) return null;
  const types = Array.from(clipboardData.types || []);
  if (types.includes("text/html")) {
    const html = clipboardData.getData("text/html") || "";
    if (/<table\b/i.test(html)) return null;
  }
  const items = Array.from(clipboardData.items || []);
  for (const item of items) {
    if (item.kind === "file") {
      const f = item.getAsFile();
      if (f && validateUploadFile(f).ok) return f;
    }
  }
  const files = Array.from(clipboardData.files || []);
  for (const f of files) {
    if (validateUploadFile(f).ok) return f;
  }
  return null;
}

export function renderAttachmentPreview(container, file, objectUrl, onRemove) {
  if (!container) return;
  container.replaceChildren();
  if (!file) {
    container.hidden = true;
    return;
  }
  const chip = document.createElement("div");
  chip.className = "attach-chip";

  const isPdf = String(file.type || "").toLowerCase() === "application/pdf" || /\.pdf$/i.test(file.name || "");
  if (!isPdf && objectUrl && String(file.type || "").toLowerCase().startsWith("image/")) {
    const img = document.createElement("img");
    img.className = "attach-chip-thumb";
    img.src = objectUrl;
    img.alt = "";
    chip.append(img);
  } else {
    const badge = document.createElement("span");
    badge.className = "attach-chip-badge";
    badge.textContent = isPdf ? "PDF" : "IMG";
    chip.append(badge);
  }

  const nameSpan = document.createElement("span");
  nameSpan.className = "attach-chip-name";
  nameSpan.textContent = file.name || (isPdf ? "document.pdf" : "pasted-image.png");
  nameSpan.title = nameSpan.textContent;

  const sizeSpan = document.createElement("span");
  sizeSpan.className = "attach-chip-size num";
  sizeSpan.textContent = formatFileSize(file.size);

  const removeBtn = document.createElement("button");
  removeBtn.type = "button";
  removeBtn.className = "btn-chip-close btn-icon-danger";
  removeBtn.setAttribute("aria-label", `Remove ${nameSpan.textContent}`);
  removeBtn.append(tbIcon("close", "sm"));
  removeBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    onRemove();
  });

  chip.append(nameSpan, sizeSpan, removeBtn);
  container.append(chip);
  container.hidden = false;
}
