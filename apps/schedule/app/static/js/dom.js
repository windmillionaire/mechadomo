/* Schedule — DOM Helpers, Formatters, Capacity Bars & Attachment Previews */

import { tbIcon } from "toolbox-ui";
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
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  } catch {
    return "";
  }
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

export function applyCapacityBar(prefix, summary) {
  const bar = $(`${prefix}-bar`);
  const fMust = $(`${prefix}-fill-must`);
  const fShould = $(`${prefix}-fill-should`);
  const fWant = $(`${prefix}-fill-want`);
  if (!bar || !fMust || !fShould || !fWant) return;

  const usable = Math.max(1, summary.usable_mins || 0);
  const denom = Math.max(usable, summary.planned_mins || 0);
  const mPct = Math.min(100, Math.round(((summary.must_mins || 0) / denom) * 100));
  const sPct = Math.min(100 - mPct, Math.round(((summary.should_mins || 0) / denom) * 100));
  const wPct = Math.min(100 - mPct - sPct, Math.round(((summary.want_mins || 0) / denom) * 100));

  fMust.style.setProperty("--seg-start", "0%");
  fMust.style.setProperty("--seg-scale", String(mPct / 100));
  fShould.style.setProperty("--seg-start", `${mPct}%`);
  fShould.style.setProperty("--seg-scale", String(sPct / 100));
  fWant.style.setProperty("--seg-start", `${mPct + sPct}%`);
  fWant.style.setProperty("--seg-scale", String(wPct / 100));
  bar.classList.toggle("over", summary.status === "over");
  bar.setAttribute("aria-valuenow", String(Math.min(100, summary.load_pct || 0)));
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
