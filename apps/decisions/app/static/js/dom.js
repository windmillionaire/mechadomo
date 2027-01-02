/* Decisions — DOM, Hygiene, Date & UI Building Helpers */

import { disableAutofill, getEffectiveTimezone, tbIcon } from "toolbox-ui";

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);

export function makeUiIcon(kind, extraClass = "") {
  const mapped = kind === "arrow-up-right" ? "external" : kind;
  const size = extraClass.includes("sm") ? "sm" : extraClass.includes("md") ? "md" : extraClass.includes("lg") ? "lg" : "";
  return tbIcon(mapped, size ? { size } : {});
}

export function setLabelWithIcon(node, label, kind, position = "end") {
  const span = document.createElement("span");
  span.textContent = label;
  const icon = makeUiIcon(kind);
  node.replaceChildren(...(position === "start" ? [icon, span] : [span, icon]));
}

export function setLabelWithRobotIcon(node, label, size = null) {
  const resolved = size ?? (node?.classList?.contains("btn-sm") ? 14 : "md");
  const span = document.createElement("span");
  span.textContent = label;
  node.replaceChildren(tbIcon("robot", resolved), span);
}

export function setCountBadge(el, count) {
  if (!el) return;
  const span = el.querySelector("span");
  if (span) span.textContent = String(count);
  else el.textContent = String(count);
}

export function setBtnLoading(btn, loading) {
  if (!btn) return;
  btn.dataset.loading = String(Boolean(loading));
  btn.setAttribute("aria-busy", String(Boolean(loading)));
  if (loading) btn.setAttribute("aria-disabled", "true");
  else btn.removeAttribute("aria-disabled");
}

export function makeGeneratingCard(title, subtitle) {
  const loading = document.createElement("div");
  loading.className = "generating-card";
  loading.setAttribute("aria-busy", "true");
  const head = document.createElement("div");
  head.className = "generating-card-head";
  const sp = document.createElement("progress");
  sp.className = "tb-spinner tb-spinner-sm";
  sp.setAttribute("aria-label", "Loading");
  const strong = document.createElement("strong");
  strong.textContent = title;
  head.append(sp, strong);
  loading.append(head);
  if (subtitle) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = subtitle;
    loading.append(p);
  }
  return loading;
}

export function makeInput(type = "text", placeholder = "") {
  const el = document.createElement("input");
  el.type = type;
  if (placeholder) el.placeholder = placeholder;
  if (type !== "checkbox" && type !== "radio" && type !== "hidden" && type !== "range") {
    disableAutofill(el);
  }
  return el;
}

export function makeTextarea(placeholder = "", rows = 2, className = "auto-textarea") {
  const el = document.createElement("textarea");
  el.rows = rows;
  if (className) el.className = className;
  if (placeholder) el.placeholder = placeholder;
  disableAutofill(el);
  return el;
}

export function makeForm(className = "") {
  const form = document.createElement("form");
  form.setAttribute("autocomplete", "off");
  if (className) form.className = className;
  return form;
}

export function getClientTz() {
  return getEffectiveTimezone();
}

export function addDaysIso(baseIso, days) {
  const base = baseIso && /^\d{4}-\d{2}-\d{2}$/.test(baseIso) ? new Date(`${baseIso}T12:00:00Z`) : new Date();
  base.setUTCDate(base.getUTCDate() + days);
  return base.toISOString().slice(0, 10);
}

export function formatShortDate(iso) {
  if (!iso) return "";
  const m = String(iso).match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return String(iso).slice(0, 10);
  const dateOnly = `${m[1]}-${m[2]}-${m[3]}`;
  if (typeof Temporal !== "undefined" && Temporal?.PlainDate) {
    try {
      return Temporal.PlainDate.from(dateOnly).toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        year: "numeric",
      });
    } catch {
      // fall through to Intl.DateTimeFormat
    }
  }
  try {
    const dt = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
    return new Intl.DateTimeFormat(undefined, {
      month: "short",
      day: "numeric",
      year: "numeric",
      timeZone: "UTC",
    }).format(dt);
  } catch {
    return dateOnly;
  }
}

export function makeChoiceChip(label, pressed, onClick) {
  const chip = document.createElement("button");
  chip.type = "button";
  chip.className = "tb-chip";
  const span = document.createElement("span");
  span.textContent = label;
  chip.append(span);
  chip.setAttribute("aria-pressed", String(Boolean(pressed)));
  chip.addEventListener("click", onClick);
  return chip;
}

export function makeDisclosureSummary(label, detail = "") {
  const sum = document.createElement("summary");
  const span = document.createElement("span");
  span.append(document.createTextNode(label));
  if (detail) {
    const det = document.createElement("span");
    det.className = "disclosure-summary-detail";
    det.textContent = ` · ${detail}`;
    span.append(det);
  }
  sum.append(span);
  return sum;
}

export function stepCardHead(title, subText) {
  const head = document.createElement("div");
  head.className = "card-head";
  const wrap = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = title;
  wrap.append(h3);
  if (subText) {
    const sub = document.createElement("p");
    sub.className = "muted tiny";
    sub.textContent = subText;
    wrap.append(sub);
  }
  head.append(wrap);
  return head;
}

export function splitFrameAnswer(raw, choices = []) {
  const val = String(raw || "").trim();
  if (!val) return { choice: "", note: "" };
  for (const c of choices) {
    if (val === c) return { choice: c, note: "" };
    if (val.startsWith(`${c} — `)) return { choice: c, note: val.slice(c.length + 3).trim() };
  }
  return { choice: "", note: val };
}

export function composeFrameAnswer(choice, note) {
  const c = String(choice || "").trim();
  const n = String(note || "").trim();
  if (c && n) return `${c} — ${n}`;
  return c || n;
}
