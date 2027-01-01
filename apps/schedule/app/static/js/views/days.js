/* Schedule — Tab 2: Upcoming Alastair Matrix, Rolling Multi-Day Board, Backlog & Drag-and-Drop */

import { preserveViewportState, scrollIntoViewSafe, tbIcon } from "toolbox-ui";
import { buildParentLinkChip, buildParentRollupDisclosure } from "../chunks.js";
import { $, buildStackedCapacityBar, formatMins, formatShortDay, statusBadgeMeta } from "../dom.js";
import { SLOT_LABELS, TIER_LABELS, appHooks, state } from "../state.js";
import { handleDropTaskOnDate, moveTaskInOrder, toggleTaskDone } from "../tasks.js";
import {
  collectUpcomingOpenTasks,
  getDueSoonCutoff,
  isPastDueConflict,
  isUnscheduledDueSoon,
  matchesUpcomingFilter,
  renderAlastairMatrix,
  renderUpcomingFilterStrip,
  renderUpcomingTriageAlert,
} from "./matrix.js";

export function syncMobileSelectedDayUi() {
  const strip = $("mobile-day-strip");
  if (strip) {
    for (const pill of strip.querySelectorAll(".mobile-day-pill")) {
      const isActive = pill.dataset.mobileDate === state.mobileSelectedDate;
      pill.classList.toggle("active", isActive);
      pill.setAttribute("aria-selected", String(isActive));
      if (isActive) {
        scrollIntoViewSafe(pill, { inline: "center", block: "nearest" });
      }
    }
  }
  const colsWrap = $("days-columns");
  if (colsWrap) {
    for (const col of colsWrap.querySelectorAll(".day-column")) {
      col.dataset.mobileHidden = String(state.mobileSelectedDate !== col.dataset.dropDate);
    }
  }
  const blCol = $("backlog-column");
  if (blCol) {
    blCol.dataset.mobileHidden = String(state.mobileSelectedDate !== "__backlog__");
  }
  const wrap = $("days-board-wrap");
  if (wrap) {
    wrap.classList.toggle("backlog-hidden", !state.backlogOpen);
  }
  $("board-toggle-backlog-btn")?.setAttribute("aria-pressed", String(state.backlogOpen));
}

export function renderDaysView() {
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-upcoming-view]"))) {
    btn.setAttribute("aria-pressed", String(btn.dataset.upcomingView === state.upcomingView));
  }
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-board-span]"))) {
    const active = Number(btn.dataset.boardSpan) === state.boardSpan;
    btn.setAttribute("aria-pressed", String(active));
  }

  const isMatrix = state.upcomingView === "matrix";
  const matrixWrap = $("matrix-view-wrap");
  const wrap = $("days-board-wrap");
  const strip = $("mobile-day-strip");
  const blToggleBtn = $("board-toggle-backlog-btn");

  if (matrixWrap) matrixWrap.hidden = !isMatrix;
  if (wrap) {
    wrap.hidden = isMatrix;
    wrap.classList.toggle("backlog-hidden", !state.backlogOpen);
  }
  if (strip) strip.hidden = isMatrix;
  if (blToggleBtn) {
    blToggleBtn.hidden = isMatrix;
    blToggleBtn.setAttribute("aria-pressed", String(state.backlogOpen));
  }

  const visibleDays = state.days.slice(0, state.boardSpan);
  if (!visibleDays.some((d) => d.date === state.mobileSelectedDate) && state.mobileSelectedDate !== "__backlog__") {
    state.mobileSelectedDate = visibleDays[0]?.date || state.today;
  }

  const allOpenTasks = collectUpcomingOpenTasks(visibleDays, state.backlog || []);
  renderUpcomingFilterStrip(allOpenTasks);
  renderUpcomingTriageAlert(allOpenTasks, visibleDays);

  if (isMatrix) {
    renderAlastairMatrix(visibleDays, allOpenTasks);
    return;
  }

  const cutoff = getDueSoonCutoff(state.today);
  const mainScroller = $("workspace-main");

  preserveViewportState(
    mainScroller,
    () => {
      preserveViewportState(strip, () => {
        // Mobile Day Strip
        strip.replaceChildren();
        for (const day of visibleDays) {
          const pill = document.createElement("button");
          pill.type = "button";
          pill.role = "tab";
          pill.dataset.mobileDate = day.date;
          pill.dataset.focusKey = `day-pill:${day.date}`;
          pill.className = `mobile-day-pill${state.mobileSelectedDate === day.date ? " active" : ""}`;
          pill.setAttribute("aria-selected", String(state.mobileSelectedDate === day.date));
          const lbl = document.createElement("span");
          lbl.textContent = formatShortDay(day.date, state.today);
          const cnt = document.createElement("span");
          cnt.className = "tiny muted num";
          cnt.textContent = formatMins(day.summary?.total_mins ?? day.summary?.planned_mins ?? 0);
          const bar = document.createElement("span");
          bar.className = "mobile-day-pill-bar";
          const fill = document.createElement("span");
          fill.className = `mobile-day-pill-fill${day.summary?.status === "over" ? " over" : ""}`;
          fill.style.setProperty("--load-scale", String(Math.min(1, Math.max(0, (day.summary?.load_pct || 0) / 100))));
          bar.append(fill);
          pill.append(lbl, cnt, bar);
          pill.addEventListener("click", () => {
            if (state.mobileSelectedDate === day.date) return;
            state.mobileSelectedDate = day.date;
            syncMobileSelectedDayUi();
          });
          strip.append(pill);
        }

        const blPill = document.createElement("button");
        blPill.type = "button";
        blPill.role = "tab";
        blPill.dataset.mobileDate = "__backlog__";
        blPill.dataset.focusKey = "day-pill:__backlog__";
        blPill.className = `mobile-day-pill${state.mobileSelectedDate === "__backlog__" ? " active" : ""}`;
        blPill.setAttribute("aria-selected", String(state.mobileSelectedDate === "__backlog__"));
        const blLbl = document.createElement("span");
        blLbl.textContent = "Backlog";
        const blCnt = document.createElement("span");
        blCnt.className = "tiny muted num";
        blCnt.textContent = `${state.backlog.length}`;
        blPill.append(blLbl, blCnt);
        blPill.addEventListener("click", () => {
          state.mobileSelectedDate = "__backlog__";
          state.backlogOpen = true;
          syncMobileSelectedDayUi();
        });
        strip.append(blPill);
      });

      // Day Columns
      const colsWrap = $("days-columns");
      colsWrap.replaceChildren();
      for (const day of visibleDays) {
        const col = document.createElement("section");
        col.className = `day-column${day.is_today ? " is-today" : ""}`;
        col.dataset.dropDate = day.date;
        col.dataset.mobileHidden = String(state.mobileSelectedDate !== day.date);
        wireColumnDropEvents(col, day.date);

        const head = document.createElement("div");
        head.className = "day-col-head";
        const headLeft = document.createElement("div");
        const titleRow = document.createElement("div");
        titleRow.className = "day-col-title-row";
        const h3 = document.createElement("h3");
        h3.textContent = formatShortDay(day.date, state.today);
        const meta = statusBadgeMeta(day.summary?.status, day.summary?.over_by_mins);
        const badge = document.createElement("span");
        badge.className = meta.cls;
        badge.textContent = day.summary?.status === "empty" ? formatMins(day.capacity?.usable_mins) : meta.text;
        titleRow.append(h3, badge);

        const totalMins = Number(day.summary?.total_mins ?? day.summary?.planned_mins ?? 0);
        const sub = document.createElement("div");
        sub.className = "muted tiny num";
        sub.textContent = day.capacity?.is_off
          ? "Day off"
          : `${formatMins(totalMins)} / ${formatMins(day.capacity?.usable_mins)}`;
        headLeft.append(titleRow, sub);
        if (day.capacity?.anchors?.length || day.capacity?.note) {
          const noteEl = document.createElement("div");
          noteEl.className = "muted tiny";
          noteEl.textContent = [day.capacity.anchors?.join(", "), day.capacity.note].filter(Boolean).join(" · ");
          headLeft.append(noteEl);
        }

        const headRight = document.createElement("div");
        headRight.className = "inline-row";
        const adjBtn = document.createElement("button");
        adjBtn.type = "button";
        adjBtn.className = "btn-icon";
        adjBtn.append(tbIcon("settings"));
        adjBtn.title = `Adjust time for ${day.date}`;
        adjBtn.setAttribute("aria-label", `Adjust time for ${day.date}`);
        adjBtn.addEventListener("click", () => appHooks.openDayDialog(day));

        const addBtn = document.createElement("button");
        addBtn.type = "button";
        addBtn.className = "btn-icon";
        addBtn.append(tbIcon("plus"));
        addBtn.title = `Add task on ${day.date}`;
        addBtn.setAttribute("aria-label", `Add task on ${day.date}`);
        addBtn.addEventListener("click", () => appHooks.openTaskDialog(null, day.date));
        headRight.append(adjBtn, addBtn);
        head.append(headLeft, headRight);

        const bar = buildStackedCapacityBar(day.summary || {});

        const list = document.createElement("div");
        list.className = "day-col-list";
        list.dataset.dropDate = day.date;

        const openTasks = (day.tasks || []).filter(
          (t) => t.status === "todo" && matchesUpcomingFilter(t, state.upcomingFilter, cutoff),
        );
        const doneTasks = (day.tasks || []).filter(
          (t) => t.status === "done" && matchesUpcomingFilter(t, state.upcomingFilter, cutoff),
        );
        if (!openTasks.length && !doneTasks.length) {
          const empty = document.createElement("div");
          empty.className = "day-col-empty";
          empty.textContent =
            state.upcomingFilter === "all" ? "Drop a task here or add one" : "No matching tasks";
          list.append(empty);
        } else {
          openTasks.forEach((task, idx) => {
            list.append(buildBoardTaskCard(task, idx, openTasks, day.date, cutoff));
          });
          for (const task of doneTasks) {
            list.append(buildBoardTaskCard(task, 0, doneTasks, day.date, cutoff));
          }
        }
        col.append(head, bar, list);
        colsWrap.append(col);
      }

      // Backlog Column
      const blCol = $("backlog-column");
      blCol.dataset.mobileHidden = String(state.mobileSelectedDate !== "__backlog__");
      wireColumnDropEvents(blCol, "");
      const blList = $("backlog-list");
      blList.replaceChildren();
      const filteredBacklog = (state.backlog || []).filter((t) =>
        matchesUpcomingFilter(t, state.upcomingFilter, cutoff),
      );
      if (!filteredBacklog.length) {
        const empty = document.createElement("div");
        empty.className = "day-col-empty";
        empty.textContent = state.upcomingFilter === "all" ? "No backlog items" : "No matching backlog items";
        blList.append(empty);
      } else {
        filteredBacklog.forEach((task, idx) => {
          blList.append(buildBoardTaskCard(task, idx, filteredBacklog, "", cutoff));
        });
      }
    },
    { focusContainer: wrap },
  );
}

export function buildBoardTaskCard(task, idx, siblings, dateIso, cutoffIso = "") {
  const conflict = isPastDueConflict(task);
  const unschedDue = isUnscheduledDueSoon(task, cutoffIso || getDueSoonCutoff(state.today));

  const card = document.createElement("article");
  card.className = `task-card board-card tier-${task.tier || "should"}${task.status === "done" ? " is-done" : ""}${conflict ? " is-conflict" : ""}`;
  card.dataset.taskId = task.id;
  card.dataset.dateIso = dateIso;

  const isTodo = task.status === "todo";
  if (isTodo) {
    card.draggable = true;
    card.addEventListener("dragstart", (e) => {
      state.dragTaskId = task.id;
      state.dragSourceDate = dateIso;
      card.classList.add("dragging");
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
      state.dragTaskId = "";
      state.dragSourceDate = "";
    });
    card.addEventListener("dragover", (e) => {
      if (!state.dragTaskId || state.dragTaskId === task.id) return;
      e.preventDefault();
      card.classList.add("drop-before");
    });
    card.addEventListener("dragleave", () => {
      card.classList.remove("drop-before");
    });
    card.addEventListener("drop", async (e) => {
      if (!state.dragTaskId || state.dragTaskId === task.id) return;
      e.preventDefault();
      e.stopPropagation();
      card.classList.remove("drop-before");
      await handleDropTaskOnDate(state.dragTaskId, dateIso, task.id);
    });
  }

  const handle = document.createElement("span");
  handle.className = "drag-handle";
  handle.setAttribute("aria-hidden", "true");
  handle.append(tbIcon("more", "sm"));

  const checkLabel = document.createElement("label");
  checkLabel.className = "task-check-wrap";
  const cb = document.createElement("input");
  cb.type = "checkbox";
  cb.checked = task.status === "done";
  cb.dataset.focusKey = `board-check:${task.id}`;
  cb.setAttribute("aria-label", `Mark "${task.title}" ${task.status === "done" ? "not done" : "done"}`);
  cb.addEventListener("change", () => toggleTaskDone(task));
  checkLabel.append(cb);

  const main = document.createElement("div");
  main.className = "task-main";

  const titleBtn = document.createElement("button");
  titleBtn.type = "button";
  titleBtn.className = "task-title-btn task-title";
  titleBtn.dataset.focusKey = `board-title:${task.id}`;
  titleBtn.textContent = task.title;
  titleBtn.addEventListener("click", () => appHooks.openTaskDialog(task));
  main.append(titleBtn);

  const meta = document.createElement("div");
  meta.className = "task-meta-line";
  const parts = [TIER_LABELS[task.tier] || "Should", formatMins(task.est_minutes)];
  if (task.tag) parts.push(task.tag);
  if (task.time_slot && task.time_slot !== "anytime") parts.push(SLOT_LABELS[task.time_slot]);
  if (task.due_date && !conflict && !unschedDue) {
    parts.push(`Due ${formatShortDay(task.due_date, state.today)}`);
  }
  const metaText = document.createElement("span");
  metaText.className = "num";
  metaText.textContent = parts.join(" · ");
  meta.append(metaText);

  if (task.effort === "deep") {
    const deepBadge = document.createElement("span");
    deepBadge.className = "badge";
    deepBadge.textContent = "Deep";
    meta.append(deepBadge);
  }
  if (task.notes) {
    const isOpen = state.expandedNoteTaskId === task.id;
    const noteBtn = document.createElement("button");
    noteBtn.type = "button";
    noteBtn.className = "task-mini-btn board-note-btn";
    noteBtn.dataset.focusKey = `board-note:${task.id}`;
    noteBtn.setAttribute("aria-expanded", String(isOpen));
    noteBtn.setAttribute("aria-label", `Toggle notes for ${task.title}`);
    const noteLbl = document.createElement("span");
    noteLbl.textContent = "Note";
    noteBtn.append(tbIcon("info", "sm"), noteLbl);
    noteBtn.addEventListener("click", () => {
      state.expandedNoteTaskId = state.expandedNoteTaskId === task.id ? "" : task.id;
      appHooks.renderDaysView();
    });
    meta.append(noteBtn);
  }
  if (Number(task.rollover_count || 0) >= 2) {
    const rollBadge = document.createElement("span");
    rollBadge.className = "badge badge-warn num";
    rollBadge.textContent = `Moved ${task.rollover_count}x`;
    meta.append(rollBadge);
  }
  if (conflict) {
    const dueBadge = document.createElement("span");
    dueBadge.className = "badge badge-danger";
    dueBadge.textContent = `Past due ${formatShortDay(task.due_date, state.today)}`;
    meta.append(dueBadge);
  } else if (unschedDue) {
    const dueBadge = document.createElement("span");
    dueBadge.className = "badge badge-warn";
    dueBadge.textContent = `Due ${formatShortDay(task.due_date, state.today)}`;
    meta.append(dueBadge);
  }
  const parentChip = buildParentLinkChip(task, {
    onOpenParent: (parent) => appHooks.openTaskDialog(parent),
  });
  if (parentChip) meta.append(parentChip);
  main.append(meta);

  const rollupEl = buildParentRollupDisclosure(task, {
    onToggleSubtask: (sub) => toggleTaskDone(sub),
    onOpenTask: (sub) => appHooks.openTaskDialog(sub),
  });
  if (rollupEl) main.append(rollupEl);

  if (task.notes && state.expandedNoteTaskId === task.id) {
    const preview = document.createElement("div");
    preview.className = "task-note-preview";
    preview.textContent = task.notes;
    main.append(preview);
  }

  if (isTodo) {
    const row = document.createElement("div");
    row.className = "task-actions-row";
    const moveBtn = document.createElement("button");
    moveBtn.type = "button";
    moveBtn.className = "task-mini-btn";
    moveBtn.dataset.focusKey = `board-move:${task.id}`;
    moveBtn.textContent = dateIso ? "Move..." : "Schedule...";
    moveBtn.addEventListener("click", () => appHooks.openMoveDialog(task));
    row.append(moveBtn);

    if (idx > 0) {
      const upBtn = document.createElement("button");
      upBtn.type = "button";
      upBtn.className = "task-mini-btn";
      upBtn.dataset.focusKey = `board-up:${task.id}`;
      upBtn.append(tbIcon("chevron-down", { size: "sm", className: "ui-icon-up" }));
      upBtn.setAttribute("aria-label", `Move "${task.title}" up`);
      upBtn.addEventListener("click", () => moveTaskInOrder(dateIso, siblings, idx, -1));
      row.append(upBtn);
    }
    if (idx < siblings.length - 1) {
      const dnBtn = document.createElement("button");
      dnBtn.type = "button";
      dnBtn.className = "task-mini-btn";
      dnBtn.dataset.focusKey = `board-dn:${task.id}`;
      dnBtn.append(tbIcon("chevron-down", "sm"));
      dnBtn.setAttribute("aria-label", `Move "${task.title}" down`);
      dnBtn.addEventListener("click", () => moveTaskInOrder(dateIso, siblings, idx, 1));
      row.append(dnBtn);
    }
    main.append(row);
  }

  card.append(handle, checkLabel, main);
  return card;
}

export function wireColumnDropEvents(col, targetDate) {
  if (col.dataset.dropWired === "1") return;
  col.dataset.dropWired = "1";
  col.addEventListener("dragover", (e) => {
    if (!state.dragTaskId) return;
    e.preventDefault();
    col.classList.add("drag-over");
  });
  col.addEventListener("dragleave", (e) => {
    if (!col.contains(e.relatedTarget)) {
      col.classList.remove("drag-over");
    }
  });
  col.addEventListener("drop", async (e) => {
    if (!state.dragTaskId) return;
    e.preventDefault();
    col.classList.remove("drag-over");
    await handleDropTaskOnDate(state.dragTaskId, targetDate, null);
  });
}
