/* Schedule — Tab 2: Alastair Week Matrix, Tag/Urgency Filters, Slot Context & Deadline Guardrails */

import { disableAutofill, preserveViewportState, tbIcon } from "toolbox-ui";
import { buildParentLinkChip, buildParentRollupDisclosure } from "../chunks.js";
import {
  $,
  addDaysIso,
  buildStackedCapacityBar,
  formatMins,
  formatShortDay,
} from "../dom.js";
import { SLOT_LABELS, TIER_LABELS, appHooks, state } from "../state.js";
import { batchMoveTasksWithUndo, moveTaskToDate, toggleTaskDone } from "../tasks.js";

const TIER_RANK = { must: 0, should: 1, want: 2 };

/**
 * Compute inclusive YYYY-MM-DD cutoff for "Due Soon" (today + 3 days).
 * @param {string} todayIso
 * @returns {string}
 */
export function getDueSoonCutoff(todayIso) {
  if (!todayIso) return "";
  return addDaysIso(todayIso, 3);
}

/**
 * True when an open task is scheduled strictly after its due date.
 * @param {Record<string, any>} task
 * @returns {boolean}
 */
export function isPastDueConflict(task) {
  return Boolean(
    task &&
      task.status === "todo" &&
      task.due_date &&
      task.scheduled_date &&
      task.scheduled_date > task.due_date,
  );
}

/**
 * True when an open Backlog task has a due date on or before the due-soon cutoff.
 * @param {Record<string, any>} task
 * @param {string} cutoffIso
 * @returns {boolean}
 */
export function isUnscheduledDueSoon(task, cutoffIso) {
  return Boolean(
    task &&
      task.status === "todo" &&
      task.due_date &&
      !task.scheduled_date &&
      cutoffIso &&
      task.due_date <= cutoffIso,
  );
}

/**
 * Check whether a task matches the active Upcoming filter key.
 * @param {Record<string, any>} task
 * @param {string} filterKey
 * @param {string} cutoffIso
 * @returns {boolean}
 */
export function matchesUpcomingFilter(task, filterKey, cutoffIso) {
  if (!filterKey || filterKey === "all") return true;
  if (filterKey === "due") {
    return Boolean(task.due_date && cutoffIso && task.due_date <= cutoffIso);
  }
  if (filterKey === "deep") {
    return task.effort === "deep";
  }
  if (filterKey.startsWith("tag:")) {
    const wanted = filterKey.slice(4).toLowerCase();
    return String(task.tag || "").trim().toLowerCase() === wanted;
  }
  return true;
}

/**
 * Sort tasks deterministically for the Alastair Matrix ledger.
 * @param {Array<Record<string, any>>} tasks
 * @param {string} sortMode
 * @returns {Array<Record<string, any>>}
 */
export function sortUpcomingTasks(tasks, sortMode = "due") {
  return [...tasks].sort((a, b) => {
    if (sortMode === "backlog") {
      const aBl = a.scheduled_date ? 1 : 0;
      const bBl = b.scheduled_date ? 1 : 0;
      if (aBl !== bBl) return aBl - bBl;
    } else if (sortMode === "day") {
      const aDay = a.scheduled_date || "9999-99-99";
      const bDay = b.scheduled_date || "9999-99-99";
      if (aDay !== bDay) return aDay.localeCompare(bDay);
    } else {
      const aConf = isPastDueConflict(a) ? 0 : 1;
      const bConf = isPastDueConflict(b) ? 0 : 1;
      if (aConf !== bConf) return aConf - bConf;
    }

    const aDue = a.due_date || "9999-99-99";
    const bDue = b.due_date || "9999-99-99";
    if (aDue !== bDue) return aDue.localeCompare(bDue);

    const aTier = TIER_RANK[a.tier] ?? 1;
    const bTier = TIER_RANK[b.tier] ?? 1;
    if (aTier !== bTier) return aTier - bTier;

    const aSched = a.scheduled_date || "9999-99-99";
    const bSched = b.scheduled_date || "9999-99-99";
    if (aSched !== bSched) return aSched.localeCompare(bSched);

    return (Number(a.sort_order) || 0) - (Number(b.sort_order) || 0);
  });
}

/**
 * Collect deduplicated open tasks across visible days + Backlog.
 * @param {Array<Record<string, any>>} visibleDays
 * @param {Array<Record<string, any>>} backlog
 * @returns {Array<Record<string, any>>}
 */
export function collectUpcomingOpenTasks(visibleDays, backlog) {
  const seen = new Set();
  const out = [];
  for (const day of visibleDays || []) {
    for (const t of day.tasks || []) {
      if (t.status === "todo" && !seen.has(t.id)) {
        seen.add(t.id);
        out.push(t);
      }
    }
  }
  for (const t of backlog || []) {
    if (t.status === "todo" && !seen.has(t.id)) {
      seen.add(t.id);
      out.push(t);
    }
  }
  return out;
}

/**
 * Collect deduplicated completed tasks across visible days.
 * @param {Array<Record<string, any>>} visibleDays
 * @returns {Array<Record<string, any>>}
 */
export function collectUpcomingDoneTasks(visibleDays) {
  const seen = new Set();
  const out = [];
  for (const day of visibleDays || []) {
    for (const t of day.tasks || []) {
      if (t.status === "done" && !seen.has(t.id)) {
        seen.add(t.id);
        out.push(t);
      }
    }
  }
  return out;
}

/**
 * Format honest open/usable + completed-work accounting for a Matrix day header so
 * headers never contradict an empty open-task table.
 * @param {Record<string, any>} day
 */
export function formatMatrixDayCapSummary(day) {
  const plannedMins = Math.max(0, Number(day?.summary?.planned_mins ?? 0));
  const doneMins = Math.max(0, Number(day?.summary?.done_mins ?? 0));
  const totalMins = Math.max(0, Number(day?.summary?.total_mins ?? (plannedMins + doneMins)));
  const usableMins = Math.max(0, Number(day?.capacity?.usable_mins ?? 0));
  const isOff = Boolean(day?.capacity?.is_off);
  const doneNote = doneMins > 0 ? `${formatMins(doneMins)} done` : "";
  const primary = isOff
    ? (plannedMins > 0 ? `${formatMins(plannedMins)} open on Off` : "Day off")
    : doneMins > 0
      ? `${formatMins(plannedMins)} open / ${formatMins(usableMins)}`
      : `${formatMins(plannedMins)} / ${formatMins(usableMins)}`;
  const mobilePrimary = isOff
    ? (plannedMins > 0 ? "Off!" : "Off")
    : doneMins > 0
      ? `${formatMins(plannedMins)} open`
      : formatMins(plannedMins);
  return { plannedMins, doneMins, totalMins, usableMins, isOff, primary, mobilePrimary, doneNote };
}

/**
 * Choose the best open date on or before a task's due date (clamped to >= today).
 * @param {Record<string, any>} task
 * @param {Array<Record<string, any>>} visibleDays
 * @param {string} todayIso
 * @returns {string}
 */
export function pickOnTimeTargetDate(task, visibleDays, todayIso) {
  const due = String(task.due_date || "");
  if (!due || (todayIso && due < todayIso)) return todayIso || due;
  const openEligible = (visibleDays || []).filter(
    (d) => !d.capacity?.is_off && d.date <= due && (!todayIso || d.date >= todayIso),
  );
  if (openEligible.length > 0) {
    // Prefer the eligible open day with the most remaining room, leaning toward due_date
    const best = [...openEligible].sort(
      (a, b) => (Number(b.summary?.remaining_mins) || 0) - (Number(a.summary?.remaining_mins) || 0),
    )[0];
    return best.date;
  }
  return due;
}

/**
 * Collect unique filter tags from profile.tags + loaded upcoming open tasks.
 * @param {Array<Record<string, any>>} allOpenTasks
 * @returns {string[]}
 */
function collectFilterTags(allOpenTasks) {
  const seen = new Set();
  const out = [];
  const push = (raw) => {
    const clean = String(raw || "").trim();
    if (!clean) return;
    const key = clean.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    out.push(clean);
  };
  for (const tag of state.profile?.tags || []) push(tag);
  for (const t of allOpenTasks) {
    if (t.tag) push(t.tag);
  }
  return out;
}

function shortDayCode(iso, todayIso) {
  if (!iso) return "BL";
  if (iso === todayIso) return "Today";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  return dt.toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" });
}

export function renderUpcomingFilterStrip(allOpenTasks) {
  const bar = $("upcoming-filter-chips");
  if (!bar) return;
  const cutoff = getDueSoonCutoff(state.today);
  const tags = collectFilterTags(allOpenTasks);

  if (state.upcomingFilter.startsWith("tag:")) {
    const activeTag = state.upcomingFilter.slice(4).toLowerCase();
    if (!tags.some((t) => t.toLowerCase() === activeTag)) {
      state.upcomingFilter = "all";
    }
  }

  const dueCount = allOpenTasks.filter((t) => matchesUpcomingFilter(t, "due", cutoff)).length;
  const deepCount = allOpenTasks.filter((t) => t.effort === "deep").length;

  const chips = [{ key: "all", label: `All (${allOpenTasks.length})` }];
  for (const tag of tags) {
    chips.push({ key: `tag:${tag}`, label: tag });
  }
  chips.push({ key: "due", label: dueCount > 0 ? `Due Soon (${dueCount})` : "Due Soon" });
  chips.push({ key: "deep", label: deepCount > 0 ? `Deep Focus (${deepCount})` : "Deep Focus" });

  bar.replaceChildren();
  for (const item of chips) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    btn.dataset.upcomingFilter = item.key;
    btn.setAttribute("aria-pressed", String(state.upcomingFilter === item.key));
    const sp = document.createElement("span");
    sp.textContent = item.label;
    btn.append(sp);
    btn.addEventListener("click", () => {
      if (state.upcomingFilter === item.key) return;
      state.upcomingFilter = item.key;
      appHooks.renderUpcomingView();
    });
    bar.append(btn);
  }

  const sortSel = $("upcoming-sort");
  if (sortSel && sortSel.value !== state.upcomingSort) {
    sortSel.value = state.upcomingSort;
  }

  const filterStrip = $("upcoming-filter-strip");
  if (filterStrip) {
    filterStrip.classList.toggle("is-open", Boolean(state.upcomingFiltersOpen));
  }
  const filterToggle = $("upcoming-filters-toggle");
  if (filterToggle) {
    filterToggle.setAttribute("aria-expanded", String(Boolean(state.upcomingFiltersOpen)));
    filterToggle.classList.toggle("is-filtered", state.upcomingFilter !== "all");
  }
  const filterCount = $("upcoming-filter-count");
  if (filterCount) {
    const inner = filterCount.querySelector("span") || filterCount;
    inner.textContent = String(allOpenTasks.length);
  }
}

export function renderUpcomingTriageAlert(allOpenTasks, visibleDays) {
  const alertEl = $("upcoming-triage-alert");
  if (!alertEl) return;

  const cutoff = getDueSoonCutoff(state.today);
  const conflicts = allOpenTasks.filter((t) => isPastDueConflict(t));
  const unschedDue = allOpenTasks.filter((t) => isUnscheduledDueSoon(t, cutoff));
  const hasAnyDue = allOpenTasks.some((t) => Boolean(t.due_date));

  alertEl.replaceChildren();

  if (!conflicts.length && !unschedDue.length) {
    if (!hasAnyDue) {
      alertEl.hidden = true;
      return;
    }
    alertEl.hidden = false;
    alertEl.className = "triage-alert is-clear no-print";
    const left = document.createElement("span");
    left.className = "triage-alert-left";
    const msg = document.createElement("span");
    msg.textContent = "All upcoming deadlines are scheduled on or before their due dates.";
    left.append(tbIcon("check", "sm"), msg);
    alertEl.append(left);
    return;
  }

  alertEl.hidden = false;
  alertEl.className = "triage-alert no-print";

  const parts = [];
  if (conflicts.length) {
    parts.push(`${conflicts.length} scheduled past due`);
  }
  if (unschedDue.length) {
    parts.push(`${unschedDue.length} in Backlog due soon`);
  }

  const left = document.createElement("span");
  left.className = "triage-alert-left";
  const textWrap = document.createElement("span");
  const strong = document.createElement("strong");
  strong.className = "triage-prefix";
  strong.textContent = "Deadline check: ";
  textWrap.append(strong, document.createTextNode(parts.join(" · ")));
  left.append(tbIcon("alert", "sm"), textWrap);

  const actions = document.createElement("div");
  actions.className = "triage-alert-actions";

  if (state.upcomingFilter !== "due") {
    const filterBtn = document.createElement("button");
    filterBtn.type = "button";
    filterBtn.className = "btn btn-ghost btn-sm triage-filter-btn";
    const fSpan = document.createElement("span");
    fSpan.textContent = "Filter due";
    filterBtn.append(fSpan);
    filterBtn.addEventListener("click", () => {
      state.upcomingFilter = "due";
      appHooks.renderUpcomingView();
    });
    actions.append(filterBtn);
  }

  const affected = [...conflicts, ...unschedDue];
  const pullBtn = document.createElement("button");
  pullBtn.type = "button";
  pullBtn.className = "btn btn-secondary btn-sm";
  const pullFullLabel = affected.length === 1 ? "Schedule on time" : `Schedule ${affected.length} on time`;
  pullBtn.setAttribute("aria-label", pullFullLabel);
  const pFull = document.createElement("span");
  pFull.className = "lbl-full";
  pFull.textContent = pullFullLabel;
  const pShort = document.createElement("span");
  pShort.className = "lbl-short";
  pShort.setAttribute("aria-hidden", "true");
  pShort.textContent = "Auto-place";
  pullBtn.append(pFull, pShort);
  pullBtn.addEventListener("click", () => {
    const moves = affected.map((task) => ({
      task,
      targetDate: pickOnTimeTargetDate(task, visibleDays, state.today),
    }));
    batchMoveTasksWithUndo(
      moves,
      `Scheduled ${moves.length} deadline item${moves.length === 1 ? "" : "s"} on or before due date.`,
    );
  });
  actions.append(pullBtn);

  alertEl.append(left, actions);
}

function renderMobileCapSummary(visibleDays) {
  const wrap = $("matrix-mobile-cap-summary");
  if (!wrap) return;
  wrap.replaceChildren();
  wrap.dataset.dayCount = String(visibleDays.length);
  wrap.style.setProperty("--mobile-cap-cols", String(Math.min(visibleDays.length, 4)));

  for (const day of visibleDays) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `mobile-cap-pill${day.is_today ? " is-today" : ""}`;
    btn.setAttribute("aria-label", `Adjust capacity for ${formatShortDay(day.date, state.today)}`);
    btn.addEventListener("click", () => appHooks.openDayDialog(day));

    const name = document.createElement("strong");
    name.textContent = shortDayCode(day.date, state.today);

    const capInfo = formatMatrixDayCapSummary(day);
    const val = document.createElement("span");
    const over = day.summary?.status === "over";
    val.className = `tiny num${over ? " is-over" : " muted"}`;
    val.textContent = capInfo.mobilePrimary;

    const bar = buildStackedCapacityBar(day.summary || {}, { compact: true });
    btn.append(name, val);
    if (capInfo.doneNote) {
      const doneSpan = document.createElement("span");
      doneSpan.className = "mobile-cap-done tiny num";
      doneSpan.textContent = capInfo.doneNote;
      btn.append(doneSpan);
    }
    btn.append(bar);
    wrap.append(btn);
  }
}

export function renderUpcomingView() {
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-board-span]"))) {
    const active = Number(btn.dataset.boardSpan) === state.boardSpan;
    btn.setAttribute("aria-pressed", String(active));
  }

  const visibleDays = state.days.slice(0, state.boardSpan);
  const allOpenTasks = collectUpcomingOpenTasks(visibleDays, state.backlog || []);
  const allDoneTasks = collectUpcomingDoneTasks(visibleDays);
  renderUpcomingFilterStrip(allOpenTasks);
  renderUpcomingTriageAlert(allOpenTasks, visibleDays);
  renderAlastairMatrix(visibleDays, allOpenTasks, allDoneTasks);
}

function renderMatrixDoneDisclosure(filteredDone) {
  const details = $("matrix-done-details");
  const summary = $("matrix-done-summary");
  const list = $("matrix-done-list");
  if (!details || !summary || !list) return;

  if (!filteredDone.length) {
    details.hidden = true;
    list.replaceChildren();
    return;
  }

  const doneMinsTotal = filteredDone.reduce((acc, t) => acc + Math.max(0, Number(t.est_minutes) || 0), 0);
  details.hidden = false;
  summary.textContent = `Show done (${filteredDone.length} · ${formatMins(doneMinsTotal)})`;
  list.replaceChildren();

  for (const task of filteredDone) {
    const row = document.createElement("div");
    row.className = `matrix-done-row tier-${task.tier || "should"}`;

    const checkLabel = document.createElement("label");
    checkLabel.className = "task-check-wrap matrix-check-wrap";
    const cb = disableAutofill(document.createElement("input"));
    cb.type = "checkbox";
    cb.checked = true;
    cb.dataset.focusKey = `matrix-done-check:${task.id}`;
    cb.setAttribute("aria-label", `Mark "${task.title}" not done`);
    cb.addEventListener("change", () => toggleTaskDone(task));
    checkLabel.append(cb);

    const copy = document.createElement("div");
    copy.className = "matrix-done-copy";

    const titleBtn = document.createElement("button");
    titleBtn.type = "button";
    titleBtn.className = "task-title-btn matrix-done-title";
    titleBtn.dataset.focusKey = `matrix-done-title:${task.id}`;
    titleBtn.textContent = task.title;
    titleBtn.addEventListener("click", () => appHooks.openTaskDialog(task));

    const meta = document.createElement("div");
    meta.className = "matrix-done-meta";

    const daySpan = document.createElement("span");
    daySpan.className = "badge";
    daySpan.textContent = formatShortDay(task.scheduled_date, state.today);
    meta.append(daySpan);

    const minsSpan = document.createElement("span");
    minsSpan.className = "tiny muted num";
    minsSpan.textContent = formatMins(task.est_minutes);
    meta.append(minsSpan);

    if (task.time_slot && task.time_slot !== "anytime" && SLOT_LABELS[task.time_slot]) {
      const slotBadge = document.createElement("span");
      slotBadge.className = "badge matrix-slot-badge";
      slotBadge.dataset.timeSlot = task.time_slot;
      slotBadge.textContent = SLOT_LABELS[task.time_slot];
      meta.append(slotBadge);
    }

    if (task.tag) {
      const tagBadge = document.createElement("span");
      tagBadge.className = "badge";
      tagBadge.textContent = task.tag;
      meta.append(tagBadge);
    }

    const parentChip = buildParentLinkChip(task, {
      onOpenParent: (parent) => appHooks.openTaskDialog(parent),
    });
    if (parentChip) meta.append(parentChip);

    copy.append(titleBtn, meta);
    row.append(checkLabel, copy);
    list.append(row);
  }
}

export function renderAlastairMatrix(visibleDays, allOpenTasks, allDoneTasks = null) {
  const shell = $("matrix-view-wrap");
  const head = $("matrix-head");
  const body = $("matrix-body");
  if (!shell || !head || !body) return;

  const totalDotCols = visibleDays.length + 1; // visible days + Backlog
  const mobileCols = totalDotCols <= 6 ? totalDotCols : 4;
  shell.style.setProperty("--matrix-mobile-cols", String(mobileCols));

  renderMobileCapSummary(visibleDays);

  const cutoff = getDueSoonCutoff(state.today);
  const filtered = sortUpcomingTasks(
    allOpenTasks.filter((t) => matchesUpcomingFilter(t, state.upcomingFilter, cutoff)),
    state.upcomingSort,
  );
  const resolvedDone = Array.isArray(allDoneTasks) ? allDoneTasks : collectUpcomingDoneTasks(visibleDays);
  const filteredDone = resolvedDone.filter((t) => matchesUpcomingFilter(t, state.upcomingFilter, cutoff));
  const blCount = (state.backlog || []).filter((t) => t.status === "todo").length;

  preserveViewportState(
    $("workspace-main"),
    () => {
      // Table Head
      head.replaceChildren();
      const headRow = document.createElement("tr");

      const taskTh = document.createElement("th");
      taskTh.scope = "col";
      taskTh.className = "col-task";
      taskTh.textContent = "Task & Signals";
      headRow.append(taskTh);

      for (const day of visibleDays) {
        const th = document.createElement("th");
        th.scope = "col";
        th.className = `col-day${day.is_today ? " is-today" : ""}${day.capacity?.is_off ? " is-off" : ""}`;

        const dayBtn = document.createElement("button");
        dayBtn.type = "button";
        dayBtn.className = "col-day-btn";
        dayBtn.title = `Adjust capacity for ${day.date}`;
        dayBtn.addEventListener("click", () => appHooks.openDayDialog(day));

        const titleRow = document.createElement("div");
        titleRow.className = "col-day-title";
        const lbl = document.createElement("span");
        lbl.textContent = formatShortDay(day.date, state.today);
        titleRow.append(lbl);

        const capInfo = formatMatrixDayCapSummary(day);
        const capSpan = document.createElement("span");
        capSpan.className = `col-day-cap num${day.summary?.status === "over" ? " is-over" : ""}`;
        capSpan.textContent = capInfo.primary;

        const bar = buildStackedCapacityBar(day.summary || {}, { compact: true });
        dayBtn.append(titleRow, capSpan);
        if (capInfo.doneNote) {
          const doneSpan = document.createElement("span");
          doneSpan.className = "col-day-done num";
          doneSpan.textContent = capInfo.doneNote;
          dayBtn.append(doneSpan);
        }
        dayBtn.append(bar);
        th.append(dayBtn);
        headRow.append(th);
      }

      const blTh = document.createElement("th");
      blTh.scope = "col";
      blTh.className = "col-day col-backlog";
      const blHead = document.createElement("div");
      blHead.className = "col-day-btn is-static";
      const blTitle = document.createElement("div");
      blTitle.className = "col-day-title";
      const blLbl = document.createElement("span");
      blLbl.textContent = "Backlog";
      blTitle.append(blLbl);
      const blCap = document.createElement("span");
      blCap.className = "col-day-cap num";
      blCap.textContent = `${blCount} open`;
      blHead.append(blTitle, blCap);
      blTh.append(blHead);
      headRow.append(blTh);

      head.append(headRow);

      // Table Body
      body.replaceChildren();
      if (!filtered.length) {
        const emptyTr = document.createElement("tr");
        emptyTr.className = "matrix-empty-row";
        const emptyTd = document.createElement("td");
        emptyTd.colSpan = visibleDays.length + 2;
        if (filteredDone.length > 0) {
          emptyTd.textContent =
            state.upcomingFilter === "all"
              ? `No open tasks in this range or Backlog — ${filteredDone.length} completed below.`
              : `No open tasks match this filter — ${filteredDone.length} completed below.`;
        } else {
          emptyTd.textContent =
            state.upcomingFilter === "all"
              ? "No open tasks in this range or Backlog."
              : "No tasks match this filter.";
        }
        emptyTr.append(emptyTd);
        body.append(emptyTr);
        renderMatrixDoneDisclosure(filteredDone);
        return;
      }

      for (const task of filtered) {
        const conflict = isPastDueConflict(task);
        const unschedDue = isUnscheduledDueSoon(task, cutoff);
        const tr = document.createElement("tr");
        if (conflict) tr.className = "is-conflict";

        // Row header: Task + Signals
        const th = document.createElement("th");
        th.scope = "row";
        th.className = `task-cell tier-${task.tier || "should"}`;

        const top = document.createElement("div");
        top.className = "matrix-task-top";

        const checkLabel = document.createElement("label");
        checkLabel.className = "task-check-wrap matrix-check-wrap";
        const cb = disableAutofill(document.createElement("input"));
        cb.type = "checkbox";
        cb.checked = task.status === "done";
        cb.dataset.focusKey = `matrix-check:${task.id}`;
        cb.setAttribute("aria-label", `Mark "${task.title}" done`);
        cb.addEventListener("change", () => toggleTaskDone(task));
        checkLabel.append(cb);

        const titleBtn = document.createElement("button");
        titleBtn.type = "button";
        titleBtn.className = "task-title-btn matrix-task-title";
        titleBtn.dataset.focusKey = `matrix-title:${task.id}`;
        titleBtn.textContent = task.title;
        titleBtn.addEventListener("click", () => appHooks.openTaskDialog(task));

        top.append(checkLabel, titleBtn);

        if (task.notes) {
          const isOpen = state.expandedNoteTaskId === task.id;
          const noteBtn = document.createElement("button");
          noteBtn.type = "button";
          noteBtn.className = "btn-icon btn-icon-ghost matrix-note-btn";
          noteBtn.dataset.focusKey = `matrix-note:${task.id}`;
          noteBtn.setAttribute("aria-expanded", String(isOpen));
          noteBtn.setAttribute("aria-label", `Toggle notes for ${task.title}`);
          noteBtn.title = "Toggle notes";
          noteBtn.append(tbIcon("info", "sm"));
          noteBtn.addEventListener("click", () => {
            state.expandedNoteTaskId = state.expandedNoteTaskId === task.id ? "" : task.id;
            appHooks.renderUpcomingView();
          });
          top.append(noteBtn);
        }

        const meta = document.createElement("div");
        meta.className = "matrix-task-meta";

        const tierBadge = document.createElement("span");
        tierBadge.className = `badge badge-${task.tier || "should"}`;
        tierBadge.textContent = TIER_LABELS[task.tier] || "Should";
        meta.append(tierBadge);

        const details = document.createElement("span");
        details.className = "matrix-meta-line tiny muted num";
        let detailCount = 0;

        /** @param {string | HTMLElement} part */
        const pushDetail = (part) => {
          if (detailCount > 0) {
            details.append(" · ");
          }
          details.append(part);
          detailCount += 1;
        };

        pushDetail(formatMins(task.est_minutes));
        if (task.time_slot && task.time_slot !== "anytime" && SLOT_LABELS[task.time_slot]) {
          const slotEl = document.createElement("span");
          slotEl.className = "matrix-slot-badge";
          slotEl.dataset.timeSlot = task.time_slot;
          slotEl.textContent = SLOT_LABELS[task.time_slot];
          pushDetail(slotEl);
        }
        if (task.tag) pushDetail(task.tag);
        if (task.effort === "deep") pushDetail("Deep focus");
        if (!conflict && !unschedDue && task.due_date) {
          pushDetail(`Due ${formatShortDay(task.due_date, state.today)}`);
        }
        meta.append(details);

        const flags = document.createElement("div");
        flags.className = "matrix-task-flags";
        if (Number(task.rollover_count || 0) >= 2) {
          const rollBadge = document.createElement("span");
          rollBadge.className = "badge badge-warn num";
          rollBadge.textContent = `Moved ${task.rollover_count}x`;
          flags.append(rollBadge);
        }
        if (conflict) {
          const dueBadge = document.createElement("span");
          dueBadge.className = "badge badge-danger";
          dueBadge.textContent = `Past due ${formatShortDay(task.due_date, state.today)}`;
          flags.append(dueBadge);
        } else if (unschedDue) {
          const dueBadge = document.createElement("span");
          dueBadge.className = "badge badge-warn";
          dueBadge.textContent = `Due ${formatShortDay(task.due_date, state.today)} · Unscheduled`;
          flags.append(dueBadge);
        }

        const parentChip = buildParentLinkChip(task, {
          onOpenParent: (parent) => appHooks.openTaskDialog(parent),
        });
        if (parentChip) flags.append(parentChip);

        th.append(top, meta);
        if (flags.childElementCount > 0) th.append(flags);
        const rollupEl = buildParentRollupDisclosure(task, {
          onToggleSubtask: (sub) => toggleTaskDone(sub),
          onOpenTask: (sub) => appHooks.openTaskDialog(sub),
        });
        if (rollupEl) th.append(rollupEl);
        if (task.notes && state.expandedNoteTaskId === task.id) {
          const preview = document.createElement("div");
          preview.className = "task-note-preview";
          preview.textContent = task.notes;
          th.append(preview);
        }
        tr.append(th);

        // Day Dot Cells
        for (const day of visibleDays) {
          const td = document.createElement("td");
          const pastDueCol = Boolean(task.due_date && day.date > task.due_date);
          td.className = `dot-cell${pastDueCol ? " past-due-col" : ""}${day.capacity?.is_off ? " off-col" : ""}`;

          const active = task.scheduled_date === day.date;
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = `dot-btn${active && pastDueCol ? " is-conflict-dot" : ""}`;
          btn.dataset.focusKey = `matrix-dot:${task.id}:${day.date}`;
          btn.setAttribute("aria-pressed", String(active));
          btn.setAttribute(
            "aria-label",
            `Schedule ${task.title} on ${formatShortDay(day.date, state.today)}${pastDueCol ? " (past due date)" : ""}`,
          );

          const mobLbl = document.createElement("span");
          mobLbl.className = "dot-mobile-label";
          mobLbl.setAttribute("aria-hidden", "true");
          mobLbl.textContent = shortDayCode(day.date, state.today);

          const dot = document.createElement("span");
          dot.className = "alastair-dot";
          dot.setAttribute("aria-hidden", "true");

          btn.append(mobLbl, dot);
          btn.addEventListener("click", () => {
            if (task.scheduled_date === day.date) return;
            moveTaskToDate(task, day.date, null, { undo: true });
          });
          td.append(btn);
          tr.append(td);
        }

        // Backlog Dot Cell
        const blTd = document.createElement("td");
        blTd.className = "dot-cell";
        const blActive = !task.scheduled_date;
        const blBtn = document.createElement("button");
        blBtn.type = "button";
        blBtn.className = "dot-btn is-backlog";
        blBtn.dataset.focusKey = `matrix-dot:${task.id}:backlog`;
        blBtn.setAttribute("aria-pressed", String(blActive));
        blBtn.setAttribute("aria-label", `Move ${task.title} to Backlog`);

        const blMobLbl = document.createElement("span");
        blMobLbl.className = "dot-mobile-label";
        blMobLbl.setAttribute("aria-hidden", "true");
        blMobLbl.textContent = "BL";

        const blDot = document.createElement("span");
        blDot.className = "alastair-dot";
        blDot.setAttribute("aria-hidden", "true");

        blBtn.append(blMobLbl, blDot);
        blBtn.addEventListener("click", () => {
          if (!task.scheduled_date) return;
          moveTaskToDate(task, "", "anytime", { undo: true });
        });
        blTd.append(blBtn);
        tr.append(blTd);

        body.append(tr);
      }
      renderMatrixDoneDisclosure(filteredDone);
    },
    { focusContainer: shell },
  );
}
