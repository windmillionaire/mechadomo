/* Schedule — Task Mutations, Ordering, Rollover & 5s Undo Delete */

import { ariaNotify, showToast, showUndoToast } from "toolbox-ui";
import { apiFetch } from "./api.js";
import { $, allLoadedTasks, formatDayLabel } from "./dom.js";
import { queueHttpOp } from "./offline.js";
import { SLOT_LABELS, loadBoard, renderAllViews, state } from "./state.js";

export function scheduleTaskDelete(task) {
  state.carryover = state.carryover.filter((t) => t.id !== task.id);
  state.backlog = state.backlog.filter((t) => t.id !== task.id);
  if (state.todayDay) {
    state.todayDay.tasks = (state.todayDay.tasks || []).filter((t) => t.id !== task.id);
  }
  for (const d of state.days) {
    d.tasks = (d.tasks || []).filter((t) => t.id !== task.id);
  }
  renderAllViews();

  showUndoToast(`Deleted "${task.title}"`, {
    durationMs: 5000,
    keepaliveUrl: `/api/tasks/${encodeURIComponent(task.id)}`,
    keepaliveMethod: "DELETE",
    onCommit: () => {
      loadBoard({ silent: true });
    },
    onUndo: () => {
      loadBoard({ silent: true });
      ariaNotify(`Restored ${task.title}`);
    },
  });
}

export async function handleDropTaskOnDate(taskId, targetDate, beforeTaskId) {
  const targetTasks = targetDate
    ? (state.days.find((d) => d.date === targetDate)?.tasks || []).filter((t) => t.status === "todo")
    : [...state.backlog];
  const ids = targetTasks.map((t) => t.id).filter((id) => id !== taskId);
  if (beforeTaskId && ids.includes(beforeTaskId)) {
    ids.splice(ids.indexOf(beforeTaskId), 0, taskId);
  } else {
    ids.push(taskId);
  }
  const taskObj = allLoadedTasks().get(taskId);
  try {
    await apiFetch("/api/tasks/reorder", {
      method: "POST",
      body: { scheduled_date: targetDate, ordered_ids: ids },
    });
    ariaNotify(`Moved ${taskObj ? taskObj.title : "task"} to ${formatDayLabel(targetDate, state.today)}.`);
    await loadBoard({ silent: true });
  } catch (err) {
    showToast(err.message || "Could not reorder task.", { tone: "danger" });
  }
}

export function buildSlotReorderPayload(dateIso, dayTasks, taskId, targetSlot, beforeTaskId = null) {
  const slot = SLOT_LABELS[targetSlot] ? targetSlot : "anytime";
  const ids = (dayTasks || [])
    .filter((t) => t.status === "todo" && (t.time_slot || "anytime") === slot && t.id !== taskId)
    .map((t) => t.id);
  if (beforeTaskId && ids.includes(beforeTaskId)) {
    ids.splice(ids.indexOf(beforeTaskId), 0, taskId);
  } else {
    ids.push(taskId);
  }
  return { scheduled_date: dateIso, time_slot: slot, ordered_ids: ids };
}

export async function moveTaskToSlot(task, targetSlot, { beforeTaskId = null, dateIso = "" } = {}) {
  const owner = state.user?.id || "";
  const headers = { "X-Toolbox-Queue-Owner": owner };
  const effDate = dateIso || task.scheduled_date || state.today;
  const dayObj =
    (state.todayDay && state.todayDay.date === effDate ? state.todayDay : null) ||
    state.days.find((d) => d.date === effDate);
  const body = buildSlotReorderPayload(effDate, dayObj?.tasks || [], task.id, targetSlot, beforeTaskId);
  const slotLabel = SLOT_LABELS[body.time_slot] || body.time_slot;
  state.expandedSlotTaskId = "";

  try {
    await apiFetch("/api/tasks/reorder", { method: "POST", headers, body });
    ariaNotify(`Moved "${task.title}" to ${slotLabel}.`);
    await loadBoard({ silent: true });
  } catch (err) {
    if (err.offline) {
      await queueHttpOp("POST", "/api/tasks/reorder", body, owner);
      task.time_slot = body.time_slot;
      renderAllViews();
      showToast("Slot change queued offline — will sync automatically.", { tone: "warn" });
    } else {
      showToast(err.message || "Could not move task to slot.", { tone: "danger" });
    }
  }
}

export async function moveTaskInOrder(dateIso, siblings, idx, delta, timeSlot = null) {
  const nextIdx = idx + delta;
  if (nextIdx < 0 || nextIdx >= siblings.length) return;
  const ids = siblings.map((t) => t.id);
  const [moved] = ids.splice(idx, 1);
  ids.splice(nextIdx, 0, moved);
  const body = { scheduled_date: dateIso, ordered_ids: ids };
  if (timeSlot && SLOT_LABELS[timeSlot]) {
    body.time_slot = timeSlot;
  }
  try {
    await apiFetch("/api/tasks/reorder", {
      method: "POST",
      body,
    });
    ariaNotify(`Reordered ${siblings[idx].title}.`);
    await loadBoard({ silent: true });
  } catch (err) {
    showToast(err.message || "Could not reorder.", { tone: "danger" });
  }
}

export async function createQuickTask(e) {
  const owner = state.user?.id || "";
  const headers = { "X-Toolbox-Queue-Owner": owner };
  e.preventDefault();
  const input = $("quick-add-title");
  const title = (input.value || "").trim();
  if (!title) return;
  const slot = $("quick-add-slot").value || "anytime";
  const clientId = `qa_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
  const payload = {
    title,
    tier: state.quickAddTier,
    est_minutes: state.quickAddMins,
    scheduled_date: state.today,
    time_slot: slot,
    client_id: clientId,
  };
  input.value = "";

  try {
    await apiFetch("/api/tasks", { method: "POST", headers, body: payload });
    await loadBoard({ silent: true });
    ariaNotify(`Added ${title} to Today.`);
  } catch (err) {
    if (err.offline) {
      await queueHttpOp("POST", "/api/tasks", payload, owner);
      const todayObj = state.todayDay || state.days.find((d) => d.date === state.today);
      if (todayObj) {
        const optimistic = {
          id: clientId,
          ...payload,
          tag: "",
          effort: "medium",
          due_date: "",
          notes: "",
          status: "todo",
          rollover_count: 0,
        };
        todayObj.tasks.push(optimistic);
        const dayEntry = state.days.find((d) => d.date === state.today);
        if (dayEntry && dayEntry !== todayObj) dayEntry.tasks.push(optimistic);
        renderAllViews();
      }
      showToast("Saved offline — will sync automatically.", { tone: "warn" });
    } else {
      input.value = title;
      showToast(err.message || "Could not add task.", { tone: "danger" });
    }
  }
}

export async function toggleTaskDone(task) {
  const owner = state.user?.id || "";
  const headers = { "X-Toolbox-Queue-Owner": owner };
  const nextStatus = task.status === "done" ? "todo" : "done";
  const prevStatus = task.status;
  task.status = nextStatus;
  renderAllViews();

  try {
    await apiFetch(`/api/tasks/${encodeURIComponent(task.id)}`, {
      method: "PATCH",
      headers,
      body: { status: nextStatus },
    });
    await loadBoard({ silent: true });
    ariaNotify(nextStatus === "done" ? `Completed ${task.title}` : `Reopened ${task.title}`);
  } catch (err) {
    if (err.offline) {
      await queueHttpOp("PATCH", `/api/tasks/${encodeURIComponent(task.id)}`, { status: nextStatus }, owner);
      showToast("Queued offline — will sync automatically.", { tone: "warn" });
    } else {
      task.status = prevStatus;
      renderAllViews();
      showToast(err.message || "Could not update task.", { tone: "danger" });
    }
  }
}

export async function moveTaskToDate(task, targetDate, slot = null, { undo = false } = {}) {
  const owner = state.user?.id || "";
  const headers = { "X-Toolbox-Queue-Owner": owner };
  const prevDate = task.scheduled_date || "";
  const prevSlot = task.time_slot || "anytime";
  const body = { scheduled_date: targetDate };
  if (slot) body.time_slot = slot;
  try {
    await apiFetch(`/api/tasks/${encodeURIComponent(task.id)}`, { method: "PATCH", headers, body });
    await loadBoard({ silent: true });
    const msg = targetDate
      ? `Moved "${task.title}" to ${formatDayLabel(targetDate, state.today)}.`
      : `Parked "${task.title}" in Backlog.`;
    if (undo) {
      showUndoToast(msg, {
        tone: "ok",
        durationMs: 5000,
        onUndo: async () => {
          try {
            await apiFetch(`/api/tasks/${encodeURIComponent(task.id)}`, {
              method: "PATCH",
              headers,
              body: { scheduled_date: prevDate, time_slot: prevSlot },
            });
            await loadBoard({ silent: true });
            ariaNotify(`Restored "${task.title}" to ${formatDayLabel(prevDate, state.today)}.`);
          } catch (undoErr) {
            showToast(undoErr.message || "Could not undo move.", { tone: "danger" });
          }
        },
      });
    } else {
      showToast(msg, { tone: "ok" });
    }
  } catch (err) {
    if (err.offline) {
      await queueHttpOp("PATCH", `/api/tasks/${encodeURIComponent(task.id)}`, body, owner);
      showToast("Move queued offline — will sync automatically.", { tone: "warn" });
    } else {
      showToast(err.message || "Could not move task.", { tone: "danger" });
    }
  }
}

export async function batchMoveTasksWithUndo(moves, summaryMsg) {
  if (!moves.length) return;
  const owner = state.user?.id || "";
  const headers = { "X-Toolbox-Queue-Owner": owner };
  const snapshots = moves.map(({ task, targetDate }) => ({
    id: task.id,
    prevDate: task.scheduled_date || "",
    prevSlot: task.time_slot || "anytime",
    targetDate,
  }));
  try {
    for (const snap of snapshots) {
      await apiFetch(`/api/tasks/${encodeURIComponent(snap.id)}`, {
        method: "PATCH",
        headers,
        body: { scheduled_date: snap.targetDate },
      });
    }
    await loadBoard({ silent: true });
    showUndoToast(summaryMsg, {
      tone: "ok",
      durationMs: 5000,
      onUndo: async () => {
        try {
          for (const snap of snapshots) {
            await apiFetch(`/api/tasks/${encodeURIComponent(snap.id)}`, {
              method: "PATCH",
              headers,
              body: { scheduled_date: snap.prevDate, time_slot: snap.prevSlot },
            });
          }
          await loadBoard({ silent: true });
          ariaNotify("Restored previous task dates.");
        } catch (undoErr) {
          showToast(undoErr.message || "Could not undo schedule change.", { tone: "danger" });
        }
      },
    });
  } catch (err) {
    showToast(err.message || "Could not reschedule tasks.", { tone: "danger" });
  }
}

export async function performRollover(taskIds, action, targetDate = "") {
  if (!taskIds.length) return;
  try {
    await apiFetch("/api/tasks/rollover", {
      method: "POST",
      body: { action, task_ids: taskIds, target_date: targetDate },
    });
    await loadBoard({ silent: true });
    const labelMap = { today: "Today", tomorrow: "Tomorrow", backlog: "Backlog", drop: "dropped" };
    showToast(
      action === "drop"
        ? `Dropped ${taskIds.length} item${taskIds.length === 1 ? "" : "s"}.`
        : `Moved ${taskIds.length} item${taskIds.length === 1 ? "" : "s"} to ${labelMap[action] || targetDate}.`,
      { tone: "ok" },
    );
  } catch (err) {
    showToast(err.message || "Could not update rollover tasks.", { tone: "danger" });
  }
}
