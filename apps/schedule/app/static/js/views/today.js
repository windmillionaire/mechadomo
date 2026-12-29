/* Schedule — Tab 1: Today View & Calm Carryover Strip */

import { tbIcon } from "toolbox-ui";
import {
  $,
  addDaysIso,
  applyCapacityBar,
  formatDayLabel,
  formatMins,
  formatShortDay,
  statusBadgeMeta,
} from "../dom.js";
import { SLOT_LABELS, SLOT_ORDER, TIER_LABELS, appHooks, state } from "../state.js";
import { moveTaskInOrder, moveTaskToDate, performRollover, toggleTaskDone } from "../tasks.js";

export function renderCarryoverStrip() {
  const strip = $("carryover-strip");
  const list = $("carryover-list");
  const countNote = $("carryover-count-note");
  if (!strip || !list) return;

  if (!state.carryover.length) {
    strip.hidden = true;
    return;
  }
  strip.hidden = false;
  if (countNote) {
    const mins = state.carryover.reduce((acc, t) => acc + (t.est_minutes || 0), 0);
    countNote.textContent = ` · ${state.carryover.length} item${state.carryover.length === 1 ? "" : "s"} (${formatMins(mins)})`;
  }
  list.replaceChildren();
  for (const task of state.carryover) {
    const row = document.createElement("div");
    row.className = "carryover-item";

    const info = document.createElement("div");
    info.className = "carryover-item-info";
    const title = document.createElement("div");
    title.className = "carryover-item-title";
    title.textContent = task.title;
    const meta = document.createElement("div");
    meta.className = "muted tiny";
    meta.textContent = `${formatMins(task.est_minutes)} · from ${formatShortDay(task.scheduled_date, state.today)}`;
    info.append(title, meta);

    const actions = document.createElement("div");
    actions.className = "carryover-item-actions";
    const mkBtn = (label, action) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "task-mini-btn";
      b.textContent = label;
      b.addEventListener("click", () => performRollover([task.id], action));
      return b;
    };
    actions.append(
      mkBtn("Today", "today"),
      mkBtn("Tomorrow", "tomorrow"),
      mkBtn("Backlog", "backlog"),
      mkBtn("Drop", "drop"),
    );
    row.append(info, actions);
    list.append(row);
  }
}

export function renderTodayView() {
  renderCarryoverStrip();
  const todayObj = state.todayDay || state.days.find((d) => d.date === state.today) || state.days[0];
  if (!todayObj) return;

  const cap = todayObj.capacity;
  const summ = todayObj.summary;
  $("today-heading").textContent = formatDayLabel(todayObj.date, state.today);
  const presetBadge = $("today-preset-badge");
  if (presetBadge) {
    presetBadge.textContent = state.activePreset ? state.activePreset.name : "Routine";
  }

  const anchorsRow = $("today-anchors-row");
  if (anchorsRow) {
    const parts = [];
    if (cap.anchors?.length) parts.push(`Fixed: ${cap.anchors.join(" · ")}`);
    if (cap.note) parts.push(cap.note);
    if (cap.energy && cap.energy !== "normal") parts.push(cap.energy === "light" ? "Light pace" : "High focus");
    anchorsRow.textContent = parts.join(" · ");
    anchorsRow.hidden = parts.length === 0;
  }

  const labelEl = $("today-capacity-label");
  if (labelEl) {
    labelEl.textContent = cap.is_off
      ? `${formatMins(summ.total_mins)} planned · Day off`
      : `${formatMins(summ.total_mins)} / ${formatMins(cap.usable_mins)} usable`;
  }
  const statusEl = $("today-capacity-status");
  if (statusEl) {
    const meta = statusBadgeMeta(summ.status, summ.over_by_mins);
    statusEl.textContent = meta.text;
    statusEl.className = meta.cls;
  }
  $("today-rebalance-btn").hidden = summ.status !== "over";
  applyCapacityBar("today-capacity", summ);

  const bd = $("today-capacity-breakdown");
  if (bd) {
    const parts = [];
    if (summ.must_mins) parts.push(`Must ${formatMins(summ.must_mins)}`);
    if (summ.should_mins) parts.push(`Should ${formatMins(summ.should_mins)}`);
    if (summ.want_mins) parts.push(`Want ${formatMins(summ.want_mins)}`);
    if (!cap.is_off && summ.remaining_mins > 0) parts.push(`${formatMins(summ.remaining_mins)} room left`);
    if (cap.buffer_pct > 0 && !cap.is_off) parts.push(`${cap.buffer_pct}% buffer built in`);
    bd.textContent = parts.join(" · ");
  }

  const allTasks = todayObj.tasks || [];
  const openTasks = allTasks.filter((t) => t.status === "todo");
  const doneTasks = allTasks.filter((t) => t.status === "done");

  const groupsWrap = $("today-task-groups");
  groupsWrap.replaceChildren();
  $("today-empty").hidden = openTasks.length > 0 || doneTasks.length > 0;

  if (openTasks.length > 0) {
    const grouped = new Map();
    for (const s of SLOT_ORDER) grouped.set(s, []);
    for (const t of openTasks) {
      const slot = SLOT_ORDER.includes(t.time_slot) ? t.time_slot : "anytime";
      grouped.get(slot).push(t);
    }
    const nonEmptySlots = SLOT_ORDER.filter((s) => grouped.get(s).length > 0);
    const showHeaders = nonEmptySlots.length > 1 || (nonEmptySlots.length === 1 && nonEmptySlots[0] !== "anytime");

    for (const slot of nonEmptySlots) {
      const groupTasks = grouped.get(slot);
      const sec = document.createElement("section");
      sec.className = "slot-group";
      if (showHeaders) {
        const head = document.createElement("div");
        head.className = "slot-group-head";
        const lbl = document.createElement("span");
        lbl.className = "eyebrow";
        lbl.textContent = SLOT_LABELS[slot];
        const mins = document.createElement("span");
        mins.className = "muted tiny num";
        mins.textContent = formatMins(groupTasks.reduce((a, t) => a + t.est_minutes, 0));
        head.append(lbl, mins);
        sec.append(head);
      }
      const list = document.createElement("div");
      list.className = "task-list";
      groupTasks.forEach((task, idx) => {
        list.append(buildTodayTaskCard(task, idx, groupTasks, todayObj.date));
      });
      sec.append(list);
      groupsWrap.append(sec);
    }
  }

  const doneDetails = $("today-done-details");
  const doneSummary = $("today-done-summary");
  const doneList = $("today-done-list");
  if (doneTasks.length > 0) {
    doneDetails.hidden = false;
    doneSummary.textContent = `Completed today (${doneTasks.length} · ${formatMins(summ.done_mins)})`;
    doneList.replaceChildren();
    for (const task of doneTasks) {
      doneList.append(buildTodayTaskCard(task, 0, doneTasks, todayObj.date));
    }
  } else {
    doneDetails.hidden = true;
  }
}

export function buildTodayTaskCard(task, idx, siblings, dateIso) {
  const card = document.createElement("article");
  card.className = `task-card tier-${task.tier || "should"}${task.status === "done" ? " is-done" : ""}`;

  const checkLabel = document.createElement("label");
  checkLabel.className = "task-check-wrap";
  const cb = document.createElement("input");
  cb.type = "checkbox";
  cb.checked = task.status === "done";
  cb.setAttribute("aria-label", `Mark "${task.title}" ${task.status === "done" ? "not done" : "done"}`);
  cb.addEventListener("change", () => toggleTaskDone(task));
  checkLabel.append(cb);

  const main = document.createElement("div");
  main.className = "task-main";

  const titleBtn = document.createElement("button");
  titleBtn.type = "button";
  titleBtn.className = "task-title-btn task-title";
  titleBtn.textContent = task.title;
  titleBtn.addEventListener("click", () => appHooks.openTaskDialog(task));
  main.append(titleBtn);

  const meta = document.createElement("div");
  meta.className = "task-meta-line";
  const tierBadge = document.createElement("span");
  tierBadge.className = `badge badge-${task.tier || "should"}`;
  tierBadge.textContent = TIER_LABELS[task.tier] || "Should";
  meta.append(tierBadge);

  const infoParts = [formatMins(task.est_minutes)];
  if (task.tag) infoParts.push(task.tag);
  if (task.effort === "deep") infoParts.push("Deep focus");
  if (task.due_date) infoParts.push(`Due ${formatShortDay(task.due_date, state.today)}`);
  const infoText = document.createElement("span");
  infoText.className = "num";
  infoText.textContent = infoParts.join(" · ");
  meta.append(infoText);

  if (task.status === "todo" && Number(task.rollover_count || 0) >= 3) {
    const splitBtn = document.createElement("button");
    splitBtn.type = "button";
    splitBtn.className = "stuck-split-btn";
    const splitLbl = document.createElement("span");
    splitLbl.textContent = `Moved ${task.rollover_count}x — split?`;
    splitBtn.append(tbIcon("robot", "sm"), splitLbl);
    splitBtn.addEventListener("click", () => {
      appHooks.openAdvisorWithPrompt(
        `I've rolled "${task.title}" (${task.est_minutes}m) over ${task.rollover_count} times. Break it into a tiny 10-15 minute starter step plus 1-2 short follow-up chunks.`,
      );
    });
    meta.append(splitBtn);
  }
  main.append(meta);

  const actions = document.createElement("div");
  actions.className = "task-actions";
  if (task.status === "todo") {
    const tmrwBtn = document.createElement("button");
    tmrwBtn.type = "button";
    tmrwBtn.className = "task-mini-btn";
    const tmrwLabel = document.createElement("span");
    tmrwLabel.textContent = "Tmrw";
    tmrwBtn.append(tbIcon("arrow-right", "sm"), tmrwLabel);
    tmrwBtn.title = "Move to tomorrow";
    tmrwBtn.addEventListener("click", () => moveTaskToDate(task, addDaysIso(state.today, 1)));

    const moveBtn = document.createElement("button");
    moveBtn.type = "button";
    moveBtn.className = "task-mini-btn";
    moveBtn.textContent = "Move...";
    moveBtn.addEventListener("click", () => appHooks.openMoveDialog(task));

    const upBtn = document.createElement("button");
    upBtn.type = "button";
    upBtn.className = "btn-icon";
    upBtn.append(tbIcon("chevron-down", { className: "ui-icon-up" }));
    upBtn.setAttribute("aria-label", `Move "${task.title}" up`);
    upBtn.disabled = idx === 0;
    upBtn.addEventListener("click", () => moveTaskInOrder(dateIso, siblings, idx, -1));

    const downBtn = document.createElement("button");
    downBtn.type = "button";
    downBtn.className = "btn-icon";
    downBtn.append(tbIcon("chevron-down"));
    downBtn.setAttribute("aria-label", `Move "${task.title}" down`);
    downBtn.disabled = idx >= siblings.length - 1;
    downBtn.addEventListener("click", () => moveTaskInOrder(dateIso, siblings, idx, 1));

    actions.append(tmrwBtn, moveBtn, upBtn, downBtn);
  }
  card.append(checkLabel, main, actions);
  return card;
}
