/* Schedule — Parent / Sub-Chunk Progress Rollup Helpers (POLISH-SCHEDULE-4) */

import { disableAutofill, tbIcon } from "toolbox-ui";
import { allLoadedTasks, formatMins, formatShortDay } from "./dom.js";
import { state } from "./state.js";

/**
 * Format a concise human-readable progress label for chunked tasks.
 * @param {{ done?: number, total?: number } | null | undefined} progress
 * @returns {string}
 */
export function formatChunkProgressLabel(progress) {
  const done = Math.max(0, Number(progress?.done) || 0);
  const total = Math.max(0, Number(progress?.total) || 0);
  return `${done}/${total} chunk${total === 1 ? "" : "s"} done`;
}

/**
 * Compute aggregate chunk progress metrics from a list of child tasks.
 * @param {Array<Record<string, any>>} subtasks
 * @returns {{ done: number, total: number, done_mins: number, total_mins: number, pct: number }}
 */
export function summarizeSubtaskRollup(subtasks) {
  const list = Array.isArray(subtasks) ? subtasks : [];
  const total = list.length;
  let done = 0;
  let totalMins = 0;
  let doneMins = 0;
  for (const k of list) {
    const mins = Math.max(0, Number(k?.est_minutes) || 0);
    totalMins += mins;
    if (k?.status === "done") {
      done += 1;
      doneMins += mins;
    }
  }
  return {
    done,
    total,
    done_mins: doneMins,
    total_mins: totalMins,
    pct: total > 0 ? Math.round((done / total) * 100) : 0,
  };
}

/**
 * Resolve a parent task object from loaded board state or `state.taskParents`.
 * @param {string} parentId
 * @returns {Record<string, any> | null}
 */
export function resolveParentTask(parentId) {
  if (!parentId) return null;
  if (state.taskParents && state.taskParents[parentId]) {
    return state.taskParents[parentId];
  }
  return allLoadedTasks().get(parentId) || null;
}

/**
 * Resolve a sub-chunk to its full loaded task object when present.
 * @param {Record<string, any>} subtask
 * @returns {Record<string, any>}
 */
export function resolveSubtaskObj(subtask) {
  if (!subtask?.id) return subtask;
  return allLoadedTasks().get(subtask.id) || subtask;
}

/**
 * Render a clickable parent linkage pill with compact progress bar for a sub-chunk task.
 * @param {Record<string, any>} task
 * @param {{ onOpenParent: (parentTask: Record<string, any>) => void }} opts
 * @returns {HTMLButtonElement | null}
 */
export function buildParentLinkChip(task, { onOpenParent }) {
  const ps = task?.parent_summary;
  if (!ps || !ps.id) return null;

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "parent-link-chip";
  btn.dataset.parentId = ps.id;
  btn.setAttribute(
    "aria-label",
    `Open parent task ${ps.title} (${formatChunkProgressLabel(ps)})`,
  );

  const label = document.createElement("span");
  label.className = "parent-link-title";
  label.textContent = `Part of: ${ps.title}`;

  const count = document.createElement("span");
  count.className = "parent-link-count num";
  count.textContent = `${ps.done}/${ps.total}`;

  const prog = document.createElement("progress");
  prog.className = "chunk-progress-bar chunk-progress-mini";
  prog.value = Math.max(0, Number(ps.done) || 0);
  prog.max = Math.max(1, Number(ps.total) || 1);
  prog.setAttribute("aria-hidden", "true");

  btn.append(tbIcon("bookmark", "sm"), label, count, prog);
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    const parent = resolveParentTask(ps.id);
    if (parent && typeof onOpenParent === "function") {
      onOpenParent(parent);
    }
  });
  return btn;
}

/**
 * Render an expandable native `<details class="tb-disclosure">` rollup for a parent task.
 * Keeps `<summary>` heading-free and relies on `.tb-disclosure`'s built-in chevron.
 *
 * @param {Record<string, any>} task
 * @param {{
 *   onToggleSubtask: (subtask: Record<string, any>) => void,
 *   onOpenTask: (subtask: Record<string, any>) => void,
 *   openByDefault?: boolean,
 * }} opts
 * @returns {HTMLDetailsElement | null}
 */
export function buildParentRollupDisclosure(
  task,
  { onToggleSubtask, onOpenTask, openByDefault = false },
) {
  const prog = task?.chunk_progress;
  const subtasks = Array.isArray(task?.subtasks) ? task.subtasks : [];
  if (!prog || !prog.total || !subtasks.length) return null;

  const details = document.createElement("details");
  details.className = "tb-disclosure chunk-rollup-details";
  if (openByDefault) details.open = true;

  const summary = document.createElement("summary");
  summary.className = "chunk-rollup-summary";

  const labelText = formatChunkProgressLabel(prog);
  const badge = document.createElement("span");
  badge.className = `badge ${prog.done >= prog.total ? "badge-ok" : "badge-must"} num`;
  badge.textContent = labelText;

  const bar = document.createElement("progress");
  bar.className = "chunk-progress-bar";
  bar.value = Math.max(0, Number(prog.done) || 0);
  bar.max = Math.max(1, Number(prog.total) || 1);
  bar.setAttribute("aria-label", `${task.title}: ${labelText}`);

  const mins = document.createElement("span");
  mins.className = "tiny muted num";
  mins.textContent = `${formatMins(prog.done_mins)} / ${formatMins(prog.total_mins)}`;

  summary.append(badge, bar, mins);
  details.append(summary);

  const list = document.createElement("ul");
  list.className = "chunk-rollup-list";

  for (const sub of subtasks) {
    const li = document.createElement("li");
    li.className = `chunk-rollup-row${sub.status === "done" ? " is-done" : ""}`;

    const checkWrap = document.createElement("label");
    checkWrap.className = "chunk-check-wrap";
    const cb = disableAutofill(document.createElement("input"));
    cb.type = "checkbox";
    cb.checked = sub.status === "done";
    cb.setAttribute(
      "aria-label",
      `Mark chunk "${sub.title}" ${sub.status === "done" ? "not done" : "done"}`,
    );
    cb.addEventListener("change", () => {
      if (typeof onToggleSubtask === "function") {
        onToggleSubtask(resolveSubtaskObj(sub));
      }
    });
    checkWrap.append(cb);

    const titleBtn = document.createElement("button");
    titleBtn.type = "button";
    titleBtn.className = "chunk-row-title-btn";
    titleBtn.textContent = sub.title;
    titleBtn.addEventListener("click", () => {
      if (typeof onOpenTask === "function") {
        onOpenTask(resolveSubtaskObj(sub));
      }
    });

    const meta = document.createElement("span");
    meta.className = "chunk-row-meta tiny muted num";
    meta.textContent = `${formatShortDay(sub.scheduled_date, state.today)} · ${formatMins(sub.est_minutes)}`;

    li.append(checkWrap, titleBtn, meta);
    list.append(li);
  }

  details.append(list);
  return details;
}
