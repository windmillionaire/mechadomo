/* Schedule — Printable Daily Focus Card & Emergent Task Sheet (POLISH-SCHEDULE-1 / CORE-1) */

import { closeDialog, openDialog, printSection } from "toolbox-ui";
import { $, formatDayLabel, formatMins } from "../dom.js";
import { SLOT_LABELS, SLOT_ORDER, TIER_LABELS, state } from "../state.js";

/**
 * Compute 15-minute tracking bubble count for a duration (1 bubble = 15m, capped at 16 bubbles = 4h).
 * @param {number | string | null | undefined} estMinutes
 * @returns {{ count: number, overflow: number, totalBlocks: number }}
 */
export function calcTimeBubbles(estMinutes) {
  const mins = Math.max(5, Number(estMinutes) || 15);
  const totalBlocks = Math.max(1, Math.ceil(mins / 15));
  const count = Math.min(16, totalBlocks);
  return { count, overflow: Math.max(0, totalBlocks - count), totalBlocks };
}

/**
 * Normalize Today's data into a clean printable Focus Card model for Half-Page or 3x5 Index Card layouts.
 * @param {Record<string, any> | null | undefined} todayObj
 * @param {{ size?: string, activePreset?: Record<string, any> | null, todayIso?: string }} [opts]
 */
export function buildFocusCardModel(
  todayObj,
  { size = "half-page", activePreset = null, todayIso = "" } = {},
) {
  const cardSize = size === "index-3x5" ? "index-3x5" : "half-page";
  const dateIso = String(todayObj?.date || todayIso || "");
  const cap = todayObj?.capacity || {};
  const summ = todayObj?.summary || {};
  const allTasks = Array.isArray(todayObj?.tasks) ? todayObj.tasks : [];

  const slotIdx = (slot) => {
    const idx = SLOT_ORDER.indexOf(slot);
    return idx >= 0 ? idx : SLOT_ORDER.length;
  };

  const openSorted = allTasks
    .filter((t) => t.status === "todo")
    .sort((a, b) => {
      const sDiff = slotIdx(a.time_slot) - slotIdx(b.time_slot);
      if (sDiff !== 0) return sDiff;
      return (Number(a.sort_order) || 0) - (Number(b.sort_order) || 0);
    });
  const doneTasks = allTasks.filter((t) => t.status === "done");

  const maxVisibleOpen = cardSize === "index-3x5" ? 7 : openSorted.length;
  const visibleOpen = openSorted.slice(0, maxVisibleOpen);
  const hiddenOpenCount = Math.max(0, openSorted.length - visibleOpen.length);

  const plannedMins = Number(summ.planned_mins || 0);
  const doneMins = Number(summ.done_mins || 0);
  const totalMins = Number(summ.total_mins ?? (plannedMins + doneMins));
  const usableMins = Number(cap.usable_mins || 0);

  return {
    size: cardSize,
    dateIso,
    heading: dateIso ? formatDayLabel(dateIso, todayIso || dateIso) : "Today",
    presetName: String(activePreset?.name || "Routine"),
    isOff: Boolean(cap.is_off),
    energy: String(cap.energy || "normal"),
    anchors: Array.isArray(cap.anchors) ? cap.anchors : [],
    note: String(cap.note || ""),
    plannedMins,
    doneMins,
    totalMins,
    usableMins,
    openTasks: visibleOpen,
    totalOpenCount: openSorted.length,
    hiddenOpenCount,
    doneTasks,
    emergedRows: cardSize === "index-3x5" ? 3 : 6,
    emergedBubblesPerRow: cardSize === "index-3x5" ? 3 : 4,
  };
}

/**
 * Build a bubble strip element representing 15-minute increments.
 * @param {number} count
 * @param {number} [overflow]
 * @returns {HTMLSpanElement}
 */
function buildBubbleStrip(count, overflow = 0) {
  const wrap = document.createElement("span");
  wrap.className = "fc-bubbles";
  wrap.setAttribute("aria-hidden", "true");
  for (let i = 0; i < count; i += 1) {
    const b = document.createElement("span");
    b.className = "fc-bubble";
    wrap.append(b);
  }
  if (overflow > 0) {
    const more = document.createElement("span");
    more.className = "fc-bubble-more num";
    more.textContent = `+${overflow}`;
    wrap.append(more);
  }
  return wrap;
}

/**
 * Populate a `.tb-print-sheet` container with the Daily Focus Card & Emergent Task Sheet markup.
 * @param {HTMLElement | null} container
 * @param {Record<string, any> | null | undefined} todayObj
 * @param {{ size?: string, activePreset?: Record<string, any> | null, todayIso?: string }} [opts]
 */
export function renderFocusCardMarkup(container, todayObj, opts = {}) {
  if (!container) return;
  const model = buildFocusCardModel(todayObj, opts);
  container.replaceChildren();
  container.dataset.cardSize = model.size;

  // 1. Header
  const header = document.createElement("header");
  header.className = "tb-print-header focus-card-header";

  const headLeft = document.createElement("div");
  headLeft.className = "focus-card-head-left";
  const eyebrow = document.createElement("div");
  eyebrow.className = "eyebrow";
  const paceSuffix =
    model.energy === "light"
      ? " · Light pace"
      : model.energy === "high"
        ? " · High focus"
        : "";
  eyebrow.textContent = `Daily Focus Card · ${model.presetName}${paceSuffix}`;
  const title = document.createElement("h2");
  title.className = "focus-card-title";
  title.textContent = model.heading;
  headLeft.append(eyebrow, title);

  if (model.anchors.length || model.note) {
    const sub = document.createElement("div");
    sub.className = "focus-card-anchors";
    const parts = [];
    if (model.anchors.length) parts.push(`Fixed: ${model.anchors.join(" · ")}`);
    if (model.note) parts.push(model.note);
    sub.textContent = parts.join(" · ");
    headLeft.append(sub);
  }

  const headRight = document.createElement("div");
  headRight.className = "focus-card-head-right num";
  const capLine = document.createElement("div");
  capLine.className = "focus-card-cap";
  capLine.textContent = model.isOff
    ? `${formatMins(model.totalMins)} planned · Day off`
    : `${formatMins(model.totalMins)} / ${formatMins(model.usableMins)} usable`;

  const keyLine = document.createElement("div");
  keyLine.className = "focus-card-legend";
  const sampleBubble = document.createElement("span");
  sampleBubble.className = "fc-bubble";
  sampleBubble.setAttribute("aria-hidden", "true");
  const keyText = document.createElement("span");
  keyText.textContent = "= 15m";
  keyLine.append(sampleBubble, keyText);
  headRight.append(capLine, keyLine);

  header.append(headLeft, headRight);
  container.append(header);

  // 2. Main Body (2-column Half-Page spread or compact 3x5 single column)
  const body = document.createElement("div");
  body.className = model.size === "half-page" ? "tb-print-cols-2 focus-card-body" : "focus-card-body is-compact";

  // Left / Top: Planned Focus tasks with 15-min bubbles
  const planSec = document.createElement("section");
  planSec.className = "focus-card-section tb-print-keep";

  const planHead = document.createElement("div");
  planHead.className = "focus-card-sec-head";
  const planTitle = document.createElement("strong");
  planTitle.className = "eyebrow";
  planTitle.textContent =
    model.totalOpenCount > 0 ? `Planned Focus (${model.totalOpenCount})` : "Planned Focus";
  const planMeta = document.createElement("span");
  planMeta.className = "focus-card-sec-meta num";
  planMeta.textContent = model.plannedMins > 0 ? formatMins(model.plannedMins) : "";
  planHead.append(planTitle, planMeta);
  planSec.append(planHead);

  const taskList = document.createElement("ol");
  taskList.className = "fc-task-list";

  if (model.openTasks.length > 0) {
    for (const task of model.openTasks) {
      const li = document.createElement("li");
      li.className = `fc-task-row tier-${task.tier || "should"} tb-print-keep`;

      const box = document.createElement("span");
      box.className = "fc-check";
      box.setAttribute("aria-hidden", "true");

      const copy = document.createElement("div");
      copy.className = "fc-task-copy";

      const tTitle = document.createElement("div");
      tTitle.className = "fc-task-title";
      tTitle.textContent = task.title;

      const metaParts = [TIER_LABELS[task.tier] || "Should", formatMins(task.est_minutes)];
      if (task.time_slot && task.time_slot !== "anytime") {
        metaParts.push(SLOT_LABELS[task.time_slot] || task.time_slot);
      }
      if (task.tag) metaParts.push(task.tag);
      if (task.parent_summary) {
        metaParts.push(`${task.parent_summary.title} (${task.parent_summary.done}/${task.parent_summary.total})`);
      } else if (task.chunk_progress?.total) {
        metaParts.push(`${task.chunk_progress.done}/${task.chunk_progress.total} chunks`);
      }

      const tMeta = document.createElement("div");
      tMeta.className = "fc-task-meta num";
      tMeta.textContent = metaParts.join(" · ");
      copy.append(tTitle, tMeta);

      const bubbles = calcTimeBubbles(task.est_minutes);
      const bubbleEl = buildBubbleStrip(bubbles.count, bubbles.overflow);

      li.append(box, copy, bubbleEl);
      taskList.append(li);
    }
    if (model.hiddenOpenCount > 0) {
      const extra = document.createElement("li");
      extra.className = "fc-overflow-note";
      extra.textContent = `+${model.hiddenOpenCount} more scheduled today (switch to Half-Page for full list)`;
      taskList.append(extra);
    }
  } else {
    const blankCount = model.size === "index-3x5" ? 3 : 4;
    for (let i = 0; i < blankCount; i += 1) {
      const li = document.createElement("li");
      li.className = "fc-emerged-row";
      const box = document.createElement("span");
      box.className = "fc-check";
      box.setAttribute("aria-hidden", "true");
      const rule = document.createElement("span");
      rule.className = "fc-rule-line";
      li.append(box, rule, buildBubbleStrip(model.emergedBubblesPerRow));
      taskList.append(li);
    }
  }

  planSec.append(taskList);

  if (model.doneTasks.length > 0) {
    const doneNote = document.createElement("div");
    doneNote.className = "fc-done-strip num";
    const names = model.doneTasks.slice(0, 4).map((t) => t.title).join(" · ");
    const more = model.doneTasks.length > 4 ? ` +${model.doneTasks.length - 4}` : "";
    doneNote.textContent = `Done (${model.doneTasks.length} · ${formatMins(model.doneMins)}): ${names}${more}`;
    planSec.append(doneNote);
  }

  // Right / Bottom: Ruled "Emerged today" capture zone
  const emergedSec = document.createElement("section");
  emergedSec.className = "focus-card-section focus-card-emerged tb-print-keep";

  const emergedHead = document.createElement("div");
  emergedHead.className = "focus-card-sec-head";
  const emergedTitle = document.createElement("strong");
  emergedTitle.className = "eyebrow";
  emergedTitle.textContent = "Emerged Today";
  const emergedHint = document.createElement("span");
  emergedHint.className = "focus-card-sec-meta";
  emergedHint.textContent = "Unplanned tasks & notes";
  emergedHead.append(emergedTitle, emergedHint);
  emergedSec.append(emergedHead);

  const emergedList = document.createElement("ul");
  emergedList.className = "fc-emerged-list";
  for (let i = 0; i < model.emergedRows; i += 1) {
    const li = document.createElement("li");
    li.className = "fc-emerged-row";
    const box = document.createElement("span");
    box.className = "fc-check";
    box.setAttribute("aria-hidden", "true");
    const rule = document.createElement("span");
    rule.className = "fc-rule-line";
    li.append(box, rule, buildBubbleStrip(model.emergedBubblesPerRow));
    emergedList.append(li);
  }
  emergedSec.append(emergedList);

  const footNote = document.createElement("div");
  footNote.className = "fc-footer-note";
  const footLbl = document.createElement("span");
  footLbl.className = "eyebrow";
  footLbl.textContent = "End-of-day carry / note";
  const footLine = document.createElement("span");
  footLine.className = "fc-rule-line";
  footNote.append(footLbl, footLine);
  emergedSec.append(footNote);

  body.append(planSec, emergedSec);
  container.append(body);
}

function getTodayDayObj() {
  return state.todayDay || state.days.find((d) => d.date === state.today) || state.days[0] || null;
}

export function syncTodayPrintSheet() {
  const sheet = $("today-print-card");
  if (!sheet) return;
  renderFocusCardMarkup(sheet, getTodayDayObj(), {
    size: state.printCardSize,
    activePreset: state.activePreset,
    todayIso: state.today,
  });
}

export function renderPrintCardPreview() {
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-print-card-size]"))) {
    btn.setAttribute("aria-pressed", String(btn.dataset.printCardSize === state.printCardSize));
  }
  const preview = $("print-card-preview");
  if (preview) {
    renderFocusCardMarkup(preview, getTodayDayObj(), {
      size: state.printCardSize,
      activePreset: state.activePreset,
      todayIso: state.today,
    });
  }
  syncTodayPrintSheet();
}

export function openFocusCardDialog() {
  renderPrintCardPreview();
  const dlg = $("print-card-dialog");
  if (dlg) openDialog(dlg);
}

export function printTodayFocusCard() {
  syncTodayPrintSheet();
  const dlg = $("print-card-dialog");
  if (dlg && dlg.open) {
    closeDialog(dlg);
  }
  const todayObj = getTodayDayObj();
  const label = todayObj?.date ? formatDayLabel(todayObj.date, state.today) : "Today";
  return printSection("#today-print-card", { title: `Schedule — ${label} Focus Card` });
}
