/* Schedule — Tab 1: Today View, Slot Reassignment, Chunk Rollups & Calm Carryover Strip */

import { createCardActions, disableAutofill, preserveViewportState, tbIcon } from "toolbox-ui";
import { buildParentLinkChip, buildParentRollupDisclosure } from "../chunks.js";
import {
  $,
  addDaysIso,
  allLoadedTasks,
  applyCapacityBar,
  formatDayLabel,
  formatMins,
  formatShortDay,
  statusBadgeMeta,
} from "../dom.js";
import { SLOT_LABELS, SLOT_ORDER, TIER_LABELS, appHooks, state } from "../state.js";
import {
  moveTaskInOrder,
  moveTaskToDate,
  moveTaskToSlot,
  performRollover,
  scheduleTaskDelete,
  toggleTaskDone,
} from "../tasks.js";
import { syncTodayPrintSheet } from "./print_card.js";

export function renderCarryoverStrip() {
  const strip = $("carryover-strip");
  const list = $("carryover-list");
  const countNote = $("carryover-count-note");
  const mobileTitle = $("carryover-mobile-title");
  const mobileSub = $("carryover-mobile-sub");
  const toggleBtn = $("carryover-toggle-btn");
  if (!strip || !list) return;

  if (!state.carryover.length) {
    strip.hidden = true;
    state.carryoverExpanded = false;
    return;
  }
  strip.hidden = false;
  strip.classList.toggle("is-expanded", Boolean(state.carryoverExpanded));
  const mins = state.carryover.reduce((acc, t) => acc + (t.est_minutes || 0), 0);
  if (countNote) {
    countNote.textContent = ` · ${state.carryover.length} item${state.carryover.length === 1 ? "" : "s"} (${formatMins(mins)})`;
  }
  if (mobileTitle) {
    mobileTitle.textContent = `${state.carryover.length} unfinished from earlier`;
  }
  if (mobileSub) {
    const names = state.carryover
      .slice(0, 2)
      .map((t) => String(t.title || "").trim())
      .filter(Boolean);
    const suffix = state.carryover.length > 2 ? ` +${state.carryover.length - 2}` : "";
    mobileSub.textContent = names.length
      ? `${formatMins(mins)} total · ${names.join(", ")}${suffix}`
      : `${formatMins(mins)} total`;
  }
  if (toggleBtn) {
    toggleBtn.setAttribute("aria-expanded", String(Boolean(state.carryoverExpanded)));
    const lbl = toggleBtn.querySelector("span") || toggleBtn;
    lbl.textContent = state.carryoverExpanded ? "Hide" : "Review";
  }
  list.replaceChildren();
  for (const task of state.carryover) {
    const row = document.createElement("article");
    row.className = "carryover-item";

    const info = document.createElement("div");
    info.className = "carryover-item-info";
    const title = document.createElement("div");
    title.className = "carryover-item-title";
    title.textContent = task.title;
    const meta = document.createElement("div");
    meta.className = "muted tiny";
    const rollText = Number(task.rollover_count || 0) >= 2 ? ` · Moved ${task.rollover_count}x` : "";
    meta.textContent = `${formatMins(task.est_minutes)} · from ${formatShortDay(task.scheduled_date, state.today)}${rollText}`;
    info.append(title, meta);

    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const carryoverPrimary = [
      {
        label: "Today",
        variant: "primary",
        className: "carryover-act-btn",
        onClick: () => performRollover([task.id], "today"),
      },
      {
        label: "Tomorrow",
        className: "carryover-act-btn",
        onClick: () => performRollover([task.id], "tomorrow"),
      },
    ];
    /** @type {() => import("toolbox-ui").ActionMenuItem[]} */
    const carryoverOverflow = () => [
      {
        label: "Backlog",
        icon: "archive",
        onSelect: () => performRollover([task.id], "backlog"),
      },
      { divider: true },
      {
        label: "Drop",
        icon: "trash",
        tone: "danger",
        onSelect: () => performRollover([task.id], "drop"),
      },
    ];
    const actions = createCardActions({
      ariaLabel: `Actions for "${task.title}"`,
      moreLabel: `More actions for "${task.title}"`,
      className: "carryover-item-actions",
      primary: carryoverPrimary,
      overflow: carryoverOverflow,
    });
    const moreBtn = /** @type {HTMLButtonElement | null} */ (
      actions.querySelector?.(".tb-card-act-more") ?? null
    );
    if (moreBtn) {
      moreBtn.classList.add("carryover-row-more-btn");
    }
    row.append(info, actions);
    list.append(row);
  }
}

function setTodayDragDockVisible(visible) {
  const dock = $("today-slot-dock");
  if (!dock) return;
  dock.hidden = !visible;
  if (!visible) {
    for (const z of dock.querySelectorAll(".drag-over")) {
      z.classList.remove("drag-over");
    }
  }
}

function renderTodaySlotDock(dateIso) {
  const dock = $("today-slot-dock");
  if (!dock) return;
  dock.replaceChildren();

  const label = document.createElement("span");
  label.className = "eyebrow today-slot-dock-label";
  label.textContent = "Drop into time of day";

  const targets = document.createElement("div");
  targets.className = "today-slot-dock-targets";

  for (const slot of SLOT_ORDER) {
    const zone = document.createElement("div");
    zone.className = "today-slot-dropzone";
    zone.dataset.slotDrop = slot;
    zone.textContent = SLOT_LABELS[slot];
    zone.addEventListener("dragover", (e) => {
      if (!state.todayDragTaskId) return;
      e.preventDefault();
      zone.classList.add("drag-over");
    });
    zone.addEventListener("dragleave", (e) => {
      if (!(e.relatedTarget instanceof Node) || !zone.contains(e.relatedTarget)) {
        zone.classList.remove("drag-over");
      }
    });
    zone.addEventListener("drop", async (e) => {
      if (!state.todayDragTaskId) return;
      e.preventDefault();
      zone.classList.remove("drag-over");
      const taskObj = allLoadedTasks().get(state.todayDragTaskId);
      state.todayDragTaskId = "";
      state.todayDragSourceSlot = "";
      setTodayDragDockVisible(false);
      if (taskObj) {
        await moveTaskToSlot(taskObj, slot, { dateIso });
      }
    });
    targets.append(zone);
  }

  dock.append(label, targets);
  dock.hidden = !state.todayDragTaskId;
}

export function syncQuickAddOptionsUi() {
  const meta = $("quick-add-meta");
  const btn = $("quick-add-options-btn");
  const summary = $("quick-add-defaults-summary");
  const slotVal = $("quick-add-slot")?.value || "anytime";
  if (summary) {
    summary.textContent = `Defaults: ${formatMins(state.quickAddMins)} · ${TIER_LABELS[state.quickAddTier] || "Should"} · ${SLOT_LABELS[slotVal] || "Anytime"}`;
  }
  if (meta) {
    meta.classList.toggle("is-open", Boolean(state.quickAddOptionsOpen));
  }
  if (btn) {
    btn.setAttribute("aria-expanded", String(Boolean(state.quickAddOptionsOpen)));
  }
}

export function renderTodayView() {
  renderCarryoverStrip();
  syncQuickAddOptionsUi();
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

  const doneMins = Number(summ.done_mins || 0);
  const totalMins = Number(summ.total_mins ?? ((Number(summ.planned_mins) || 0) + doneMins));
  const deepCount = Number(summ.deep_count || 0);

  const labelEl = $("today-capacity-label");
  if (labelEl) {
    labelEl.textContent = cap.is_off
      ? `${formatMins(totalMins)} planned · Day off`
      : `${formatMins(totalMins)} / ${formatMins(cap.usable_mins)} usable`;
  }
  const doneDeltaEl = $("today-done-delta");
  if (doneDeltaEl) {
    doneDeltaEl.hidden = doneMins <= 0;
    doneDeltaEl.textContent = `${formatMins(doneMins)} done`;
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
    bd.replaceChildren();
    const addLegend = (text, colorClass = "") => {
      const span = document.createElement("span");
      span.className = "capacity-legend-item num";
      if (colorClass) {
        const dot = document.createElement("span");
        dot.className = `capacity-legend-dot ${colorClass}`;
        dot.setAttribute("aria-hidden", "true");
        span.append(dot);
      }
      span.append(document.createTextNode(text));
      bd.append(span);
    };
    if (doneMins > 0) addLegend(`Done ${formatMins(doneMins)}`, "seg-done");
    if (summ.must_mins) addLegend(`Must ${formatMins(summ.must_mins)}`, "seg-must");
    if (summ.should_mins) addLegend(`Should ${formatMins(summ.should_mins)}`, "seg-should");
    if (summ.want_mins) addLegend(`Want ${formatMins(summ.want_mins)}`, "seg-want");
    if (deepCount >= 2) {
      const deepBadge = document.createElement("span");
      deepBadge.className = "badge badge-warn num";
      deepBadge.textContent = `${deepCount} deep blocks`;
      bd.append(deepBadge);
    }
    if (!cap.is_off && Number(summ.remaining_mins || 0) > 0) {
      addLegend(`${formatMins(summ.remaining_mins)} room left`);
    }
    if (Number(cap.buffer_pct || 0) > 0 && !cap.is_off) {
      addLegend(`${cap.buffer_pct}% buffer built in`);
    }
  }

  const allTasks = todayObj.tasks || [];
  const openTasks = allTasks.filter((t) => t.status === "todo");
  const doneTasks = allTasks.filter((t) => t.status === "done");

  if (state.expandedSlotTaskId && !openTasks.some((t) => t.id === state.expandedSlotTaskId)) {
    state.expandedSlotTaskId = "";
  }

  const wrapupBtn = $("today-wrapup-btn");
  const wrapupLabel = $("today-wrapup-label");
  const wrapupFullText =
    openTasks.length > 0 ? `Wrap Up Day (${openTasks.length} open)` : "Wrap Up Day";
  const wrapupShortText =
    openTasks.length > 0 ? `Wrap Up (${openTasks.length})` : "Wrap Up";
  if (wrapupLabel) {
    wrapupLabel.replaceChildren();
    const fullSp = document.createElement("span");
    fullSp.className = "lbl-full";
    fullSp.textContent = wrapupFullText;
    const shortSp = document.createElement("span");
    shortSp.className = "lbl-short";
    shortSp.setAttribute("aria-hidden", "true");
    shortSp.textContent = wrapupShortText;
    wrapupLabel.append(fullSp, shortSp);
  }
  if (wrapupBtn) {
    wrapupBtn.setAttribute("aria-label", wrapupFullText);
    wrapupBtn.classList.toggle("btn-accent-soft", openTasks.length > 0);
  }

  renderTodaySlotDock(todayObj.date);

  const groupsWrap = $("today-task-groups");
  preserveViewportState(
    $("workspace-main"),
    () => {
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
        const showHeaders =
          nonEmptySlots.length > 1 || (nonEmptySlots.length === 1 && nonEmptySlots[0] !== "anytime");

        for (const slot of nonEmptySlots) {
          const groupTasks = grouped.get(slot);
          const sec = document.createElement("section");
          sec.className = "slot-group";
          sec.dataset.slotGroup = slot;

          sec.addEventListener("dragover", (e) => {
            if (!state.todayDragTaskId) return;
            e.preventDefault();
            sec.classList.add("drag-over");
          });
          sec.addEventListener("dragleave", (e) => {
            if (!(e.relatedTarget instanceof Node) || !sec.contains(e.relatedTarget)) {
              sec.classList.remove("drag-over");
            }
          });
          sec.addEventListener("drop", async (e) => {
            if (!state.todayDragTaskId) return;
            e.preventDefault();
            sec.classList.remove("drag-over");
            const taskObj = allLoadedTasks().get(state.todayDragTaskId);
            state.todayDragTaskId = "";
            state.todayDragSourceSlot = "";
            setTodayDragDockVisible(false);
            if (taskObj) {
              await moveTaskToSlot(taskObj, slot, { dateIso: todayObj.date });
            }
          });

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
    },
    { focusContainer: groupsWrap },
  );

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

  syncTodayPrintSheet();
}

export function buildTodayTaskCard(task, idx, siblings, dateIso) {
  const isTodo = task.status === "todo";
  const currentSlot = SLOT_ORDER.includes(task.time_slot) ? task.time_slot : "anytime";
  const card = document.createElement("article");
  card.className = `task-card today-task-card tier-${task.tier || "should"}${task.status === "done" ? " is-done" : ""}`;
  card.dataset.taskId = task.id;
  card.dataset.slot = currentSlot;

  if (isTodo) {
    card.draggable = true;
    card.addEventListener("dragstart", (e) => {
      state.todayDragTaskId = task.id;
      state.todayDragSourceSlot = currentSlot;
      card.classList.add("dragging");
      setTodayDragDockVisible(true);
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", task.id);
      }
    });
    card.addEventListener("dragend", () => {
      card.classList.remove("dragging");
      for (const el of document.querySelectorAll(".drag-over, .drop-before")) {
        el.classList.remove("drag-over", "drop-before");
      }
      state.todayDragTaskId = "";
      state.todayDragSourceSlot = "";
      setTodayDragDockVisible(false);
    });
    card.addEventListener("dragover", (e) => {
      if (!state.todayDragTaskId || state.todayDragTaskId === task.id) return;
      e.preventDefault();
      card.classList.add("drop-before");
    });
    card.addEventListener("dragleave", () => {
      card.classList.remove("drop-before");
    });
    card.addEventListener("drop", async (e) => {
      if (!state.todayDragTaskId || state.todayDragTaskId === task.id) return;
      e.preventDefault();
      e.stopPropagation();
      card.classList.remove("drop-before");
      const dragged = allLoadedTasks().get(state.todayDragTaskId);
      state.todayDragTaskId = "";
      state.todayDragSourceSlot = "";
      setTodayDragDockVisible(false);
      if (dragged) {
        await moveTaskToSlot(dragged, currentSlot, { beforeTaskId: task.id, dateIso });
      }
    });
  }

  const body = document.createElement("div");
  body.className = "today-task-body";

  if (isTodo) {
    const handle = document.createElement("span");
    handle.className = "drag-handle today-drag-handle";
    handle.setAttribute("aria-hidden", "true");
    handle.append(tbIcon("more", "sm"));
    body.append(handle);
  }

  const head = document.createElement("div");
  head.className = "today-task-head";

  const checkLabel = document.createElement("label");
  checkLabel.className = "task-check-wrap";
  const cb = disableAutofill(document.createElement("input"));
  cb.type = "checkbox";
  cb.checked = task.status === "done";
  cb.dataset.focusKey = `today-check:${task.id}`;
  cb.setAttribute("aria-label", `Mark "${task.title}" ${task.status === "done" ? "not done" : "done"}`);
  cb.addEventListener("change", () => toggleTaskDone(task));
  checkLabel.append(cb);

  const titleBtn = document.createElement("button");
  titleBtn.type = "button";
  titleBtn.className = "task-title-btn task-title";
  titleBtn.dataset.focusKey = `today-title:${task.id}`;
  titleBtn.textContent = task.title;
  titleBtn.addEventListener("click", () => appHooks.openTaskDialog(task));
  head.append(checkLabel, titleBtn);
  body.append(head);

  const meta = document.createElement("div");
  meta.className = "task-meta-line today-task-meta";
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

  const parentChip = buildParentLinkChip(task, {
    onOpenParent: (parent) => appHooks.openTaskDialog(parent),
  });
  if (parentChip) meta.append(parentChip);

  if (isTodo && Number(task.rollover_count || 0) >= 2) {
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
  body.append(meta);

  const rollupEl = buildParentRollupDisclosure(task, {
    onToggleSubtask: (sub) => toggleTaskDone(sub),
    onOpenTask: (sub) => appHooks.openTaskDialog(sub),
  });
  if (rollupEl) body.append(rollupEl);

  if (isTodo) {
    const slotOpen = state.expandedSlotTaskId === task.id;
    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const primaryActions = [
      {
        label: SLOT_LABELS[currentSlot],
        active: slotOpen,
        className: "today-slot-toggle-btn",
        ariaLabel: `Change time of day for "${task.title}" (currently ${SLOT_LABELS[currentSlot]})`,
        dataset: {
          todaySlotToggle: task.id,
          focusKey: `today-slot-toggle:${task.id}`,
        },
        onClick: () => {
          state.expandedSlotTaskId = slotOpen ? "" : task.id;
          renderTodayView();
        },
      },
      {
        label: "Tomorrow",
        icon: "arrow-right",
        title: "Move to tomorrow",
        className: "today-tmrw-btn",
        onClick: () => moveTaskToDate(task, addDaysIso(state.today, 1), null, { undo: true }),
      },
    ];
    /** @type {() => import("toolbox-ui").ActionMenuItem[]} */
    const overflowItems = () => [
      {
        label: "Move…",
        icon: "chevron-right",
        onSelect: () => appHooks.openMoveDialog(task),
      },
      {
        label: "Move up",
        icon: "arrow-up",
        disabled: idx === 0,
        onSelect: () => moveTaskInOrder(dateIso, siblings, idx, -1, currentSlot),
      },
      {
        label: "Move down",
        icon: "arrow-down",
        disabled: idx >= siblings.length - 1,
        onSelect: () => moveTaskInOrder(dateIso, siblings, idx, 1, currentSlot),
      },
      { divider: true },
      {
        label: "Edit",
        icon: "edit",
        onSelect: () => appHooks.openTaskDialog(task),
      },
      {
        label: "Delete",
        icon: "trash",
        tone: "danger",
        onSelect: () => scheduleTaskDelete(task),
      },
    ];

    const actionsBar = createCardActions({
      ariaLabel: `Actions for "${task.title}"`,
      moreLabel: `More actions for "${task.title}"`,
      className: "today-task-actions",
      primary: primaryActions,
      overflow: overflowItems,
    });

    const slotBtn = /** @type {HTMLButtonElement | null} */ (
      actionsBar.querySelector?.(".today-slot-toggle-btn") ?? null
    );
    if (slotBtn) {
      slotBtn.setAttribute("aria-expanded", String(slotOpen));
      slotBtn.append(tbIcon("chevron-down", "sm"));
    }

    const moreBtn = /** @type {HTMLButtonElement | null} */ (
      actionsBar.querySelector?.(".tb-card-act-more") ?? null
    );
    if (moreBtn) {
      moreBtn.classList.add("today-row-more-btn");
      moreBtn.dataset.focusKey = `today-more:${task.id}`;
    }

    card.append(body, actionsBar);

    if (slotOpen) {
      const drawer = document.createElement("div");
      drawer.className = "tb-card-drawer today-slot-drawer";

      const slotBar = document.createElement("div");
      slotBar.className = "today-slot-bar";
      slotBar.setAttribute("role", "group");
      slotBar.setAttribute("aria-label", `Move "${task.title}" to time of day`);

      for (const slotKey of SLOT_ORDER) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "today-slot-choice-btn";
        btn.dataset.slotTarget = slotKey;
        btn.dataset.focusKey = `today-slot-choice:${task.id}:${slotKey}`;
        btn.setAttribute("aria-pressed", String(currentSlot === slotKey));
        const sp = document.createElement("span");
        sp.textContent = SLOT_LABELS[slotKey];
        btn.append(sp);
        btn.addEventListener("click", () => {
          if (currentSlot === slotKey) {
            state.expandedSlotTaskId = "";
            renderTodayView();
            return;
          }
          moveTaskToSlot(task, slotKey, { dateIso });
        });
        slotBar.append(btn);
      }
      drawer.append(slotBar);
      card.append(drawer);
    }
  } else {
    card.append(body);
  }
  return card;
}
