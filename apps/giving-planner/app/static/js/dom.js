/* Giving Planner — DOM, Dialog, Toast, URL, Verdict & Audit Markdown Helpers */

import {
  confirmDialog,
  disableAutofill,
  flushPendingUndoCommits,
  openDialog,
  showToast as tbShowToast,
  showUndoToast,
} from "toolbox-ui";
import { EXTERNAL_RATING_LABELS, LS_PREFIX, SCORE_AXES } from "./state.js";

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);
export const applyNoAutofill = disableAutofill;
export const openModal = openDialog;

export function lsGet(key, fallback = null) {
  try {
    const v = window.localStorage.getItem(`${LS_PREFIX}${key}`);
    return v === null ? fallback : v;
  } catch {
    return fallback;
  }
}

export function confirmAction({ title = "Confirm Action", message = "", confirmLabel = "Confirm", danger = true } = {}) {
  return confirmDialog({ title, message, confirmLabel, danger });
}

export function showToast(msgOrOpts, opts = {}) {
  if (typeof msgOrOpts === "object" && msgOrOpts !== null) {
    const toneMap = { danger: "danger", ok: "ok", warm: "warm", accent: "accent" };
    return tbShowToast(msgOrOpts.message || "", {
      tone: toneMap[msgOrOpts.tone] || "accent",
      durationMs: msgOrOpts.durationMs || 4500,
    });
  }
  return tbShowToast(String(msgOrOpts || ""), opts);
}

export function scheduleUndoableDelete(_key, { label, url, onOptimisticRemove, onRestore }) {
  onOptimisticRemove();
  showUndoToast(`Deleted ${label}.`, {
    durationMs: 5000,
    keepaliveUrl: url,
    keepaliveMethod: "DELETE",
    onUndo: () => {
      onRestore();
    },
  });
}

export function flushAllPendingDeletes() {
  flushPendingUndoCommits({ keepalive: true });
}

export function resetAutofillCtrl(ctrl, { mode = "autofill", banner = "" } = {}) {
  if (!ctrl) return;
  ctrl.reset();
  ctrl.setMode(mode, { animate: false });
  if (banner) ctrl.setStatus(banner, { tone: "ok" });
}

export function safeExternalUrl(raw) {
  if (!raw) return null;
  try {
    const parsed = new URL(String(raw).trim());
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

export function isModifiedLinkClick(e) {
  return Boolean(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0);
}

export function verdictPillClass(verdict) {
  if (verdict === "core") return "pill-accent";
  if (verdict === "keep") return "pill-ok";
  if (verdict === "watch") return "pill-warn";
  if (verdict === "trim" || verdict === "sunset") return "pill-danger";
  return "pill-muted";
}

export function verdictLabel(verdict) {
  return (
    {
      core: "Core",
      keep: "Keep",
      watch: "Watch",
      trim: "Trim",
      sunset: "Sunset",
      unreviewed: "Unreviewed",
    }[verdict] || "Unreviewed"
  );
}

export function computeAuditAverage(audit) {
  if (!audit) return null;
  const vals = SCORE_AXES.map((a) => audit[a.key]).filter(
    (v) => v !== null && v !== undefined && !Number.isNaN(Number(v)),
  );
  if (!vals.length) return null;
  return vals.reduce((sum, v) => sum + Number(v), 0) / vals.length;
}

export function formatExternalRatingKey(rawKey) {
  const norm = String(rawKey || "").trim().toLowerCase().replace(/\s+/g, "_");
  if (EXTERNAL_RATING_LABELS[norm]) return EXTERNAL_RATING_LABELS[norm];
  return String(rawKey || "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function scoreToneClass(score) {
  const n = Number(score);
  if (n >= 4) return "tone-ok";
  if (n <= 2) return "tone-danger";
  return "tone-warn";
}

const _ABBREV_END_RE = /\b(?:U\.S|U\.K|Dr|Mr|Mrs|Ms|St|vs|etc|e\.g|i\.e|Inc|Corp|Ltd|No|FY)$/i;

function _splitTrailingSentence(text) {
  const re = /\.\s+(?=[A-Z*])/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    const before = text.slice(0, m.index);
    if (_ABBREV_END_RE.test(before)) continue;
    return [text.slice(0, m.index + 1).trim(), text.slice(m.index + m[0].length).trim()];
  }
  return [text.trim(), ""];
}

function _expandInlineNumberedList(para) {
  const firstMatch = /(?:^|[\s:—–-])\(1\)\s+/.exec(para);
  if (!firstMatch) return para;
  const marker1Idx = firstMatch.index + firstMatch[0].indexOf("(1)");
  const secondCheck = /(?:^|[\s;,—–-])\(2\)\s+/.exec(para.slice(marker1Idx + 3));
  if (!secondCheck) return para;

  const lead = para.slice(0, marker1Idx).trim();
  const body = para.slice(marker1Idx);

  const items = [];
  let cursor = 0;
  let expected = 1;
  let usedSemicolons = false;

  while (expected <= 12) {
    const curRe = new RegExp(`^\\(${expected}\\)\\s+`);
    const curM = curRe.exec(body.slice(cursor));
    if (!curM) break;
    const itemStart = cursor + curM[0].length;
    const nextRe = new RegExp(`(?:^|[\\s;,—–-])\\(${expected + 1}\\)\\s+`);
    const nextM = nextRe.exec(body.slice(itemStart));
    if (!nextM) {
      items.push(body.slice(itemStart).trim());
      break;
    }
    const rawSlice = body.slice(
      itemStart,
      itemStart + nextM.index + nextM[0].indexOf(`(${expected + 1})`),
    );
    if (/;\s*(?:and|or)?\s*$/i.test(rawSlice)) usedSemicolons = true;
    const cleaned = rawSlice
      .replace(/[;,]\s*(?:and|or)\s*$/i, "")
      .replace(/[;,]\s*$/, "")
      .trim();
    items.push(cleaned);
    cursor = itemStart + nextM.index + nextM[0].indexOf(`(${expected + 1})`);
    expected += 1;
  }

  if (items.length < 2) return para;

  let trailing = "";
  if (usedSemicolons) {
    const [lastItem, after] = _splitTrailingSentence(items[items.length - 1]);
    items[items.length - 1] = lastItem;
    trailing = after;
  }

  const out = [];
  if (lead) out.push(lead);
  out.push(items.map((it, idx) => `${idx + 1}. ${it}`).join("\n"));
  if (trailing) out.push(trailing);
  return out.join("\n\n");
}

export function formatAuditMarkdown(source) {
  const normalized = String(source || "").replace(/\r\n/g, "\n").trim();
  if (!normalized) return "";

  const lines = normalized.split("\n");
  const blocks = [];
  let buf = [];
  let inCode = false;

  const flushBuf = () => {
    if (!buf.length) return;
    blocks.push({ isCode: inCode, text: buf.join("\n") });
    buf = [];
  };

  for (const line of lines) {
    if (line.trimStart().startsWith("```")) {
      if (inCode) {
        buf.push(line);
        flushBuf();
        inCode = false;
      } else {
        flushBuf();
        inCode = true;
        buf.push(line);
      }
      continue;
    }
    if (inCode) {
      buf.push(line);
      continue;
    }
    if (!line.trim()) {
      flushBuf();
      continue;
    }
    buf.push(line);
  }
  flushBuf();

  const formatted = [];
  for (const b of blocks) {
    if (b.isCode) {
      formatted.push(b.text);
      continue;
    }
    const firstLine = b.text.trimStart();
    if (
      /^#{1,6}\s+/.test(firstLine) ||
      firstLine.startsWith(">") ||
      /^\s*([-*]|\d+\.)\s+/.test(firstLine) ||
      firstLine.includes("|")
    ) {
      formatted.push(b.text);
      continue;
    }
    const withBreaks = b.text
      .replace(/\n(?=\*\*[^*\n]{2,72}(?::\*\*|\*\*:))/g, "\n\n")
      .replace(/([.!?)\]"'])\s+(?=\*\*[^*\n]{2,72}(?::\*\*|\*\*:))/g, "$1\n\n");

    const subParas = withBreaks.split(/\n{2,}/);
    for (const sp of subParas) {
      formatted.push(_expandInlineNumberedList(sp.trim()));
    }
  }
  return formatted.filter(Boolean).join("\n\n");
}
