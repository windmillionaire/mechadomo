/* Schedule — Tab 2: Upcoming Multi-Day Board, Backlog & Drag-and-Drop */

import { preserveViewportState, scrollIntoViewSafe, tbIcon } from "toolbox-ui";
import { $, formatMins, formatShortDay, statusBadgeMeta } from "../dom.js";
import { SLOT_LABELS, TIER_LABELS, appHooks, state } from "../state.js";
import { handleDropTaskOnDate, moveTaskInOrder, toggleTaskDone } from "../tasks.js";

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
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-board-span]"))) {
    const active = Number(btn.dataset.boardSpan) === state.boardSpan;
    btn.setAttribute("aria-pressed", String(active));
  }
  const wrap = $("days-board-wrap");
  wrap.classList.toggle("backlog-hidden", !state.backlogOpen);
  $("board-toggle-backlog-btn").setAttribute("aria-pressed", String(state.backlogOpen));

  const visibleDays = state.days.slice(0, state.boardSpan);
  if (!visibleDays.some((d) => d.date === state.mobileSelectedDate) && state.mobileSelectedDate !== "__backlog__") {
    state.mobileSelectedDate = visibleDays[0]?.date || state.today;
  }

  const strip = $("mobile-day-strip");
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
          cnt.textContent = formatMins(day.summary.planned_mins);
          const bar = document.createElement("span");
          bar.className = "mobile-day-pill-bar";
          const fill = document.createElement("span");
          fill.className = `mobile-day-pill-fill${day.summary.status === "over" ? " over" : ""}`;
          fill.style.setProperty("--load-scale", String(Math.min(1, Math.max(0, (day.summary.load_pct || 0) / 100))));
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
        const meta = statusBadgeMeta(day.summary.status, day.summary.over_by_mins);
        const badge = document.createElement("span");
        badge.className = meta.cls;
        badge.textContent = day.summary.status === "empty" ? formatMins(day.capacity.usable_mins) : meta.text;
        titleRow.append(h3, badge);

        const sub = document.createElement("div");
        sub.className = "muted tiny num";
        sub.textContent = day.capacity.is_off
          ? "Day off"
          : `${formatMins(day.summary.planned_mins)} / ${formatMins(day.capacity.usable_mins)}`;
        headLeft.append(titleRow, sub);
        if (day.capacity.anchors?.length || day.capacity.note) {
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

        const bar = document.createElement("div");
        bar.className = `capacity-bar${day.summary.status === "over" ? " over" : ""}`;
        const denom = Math.max(1, day.capacity.usable_mins || 1, day.summary.planned_mins || 0);
        const mPct = Math.min(100, Math.round(((day.summary.must_mins || 0) / denom) * 100));
        const sPct = Math.min(100 - mPct, Math.round(((day.summary.should_mins || 0) / denom) * 100));
        const wPct = Math.min(100 - mPct - sPct, Math.round(((day.summary.want_mins || 0) / denom) * 100));
        const segM = document.createElement("div");
        segM.className = "capacity-seg seg-must";
        segM.style.setProperty("--seg-start", "0%");
        segM.style.setProperty("--seg-scale", String(mPct / 100));
        const segS = document.createElement("div");
        segS.className = "capacity-seg seg-should";
        segS.style.setProperty("--seg-start", `${mPct}%`);
        segS.style.setProperty("--seg-scale", String(sPct / 100));
        const segW = document.createElement("div");
        segW.className = "capacity-seg seg-want";
        segW.style.setProperty("--seg-start", `${mPct + sPct}%`);
        segW.style.setProperty("--seg-scale", String(wPct / 100));
        bar.append(segM, segS, segW);

        const list = document.createElement("div");
        list.className = "day-col-list";
        list.dataset.dropDate = day.date;

        const openTasks = (day.tasks || []).filter((t) => t.status === "todo");
        const doneTasks = (day.tasks || []).filter((t) => t.status === "done");
        if (!openTasks.length && !doneTasks.length) {
          const empty = document.createElement("div");
          empty.className = "day-col-empty";
          empty.textContent = "Drop a task here or add one";
          list.append(empty);
        } else {
          openTasks.forEach((task, idx) => {
            list.append(buildBoardTaskCard(task, idx, openTasks, day.date));
          });
          for (const task of doneTasks) {
            list.append(buildBoardTaskCard(task, 0, doneTasks, day.date));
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
      if (!state.backlog.length) {
        const empty = document.createElement("div");
        empty.className = "day-col-empty";
        empty.textContent = "No backlog items";
        blList.append(empty);
      } else {
        state.backlog.forEach((task, idx) => {
          blList.append(buildBoardTaskCard(task, idx, state.backlog, ""));
        });
      }
    },
    { focusContainer: wrap },
  );
}

export function buildBoardTaskCard(task, idx, siblings, dateIso) {
  const card = document.createElement("article");
  card.className = `task-card board-card tier-${task.tier || "should"}${task.status === "done" ? " is-done" : ""}`;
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
  if (task.due_date) parts.push(`Due ${formatShortDay(task.due_date, state.today)}`);
  meta.textContent = parts.join(" · ");
  main.append(meta);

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
