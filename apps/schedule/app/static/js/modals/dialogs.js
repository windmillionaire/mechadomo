/* Schedule — Task Modal (attachAutofillPane), Move Modal & Day Adjust Modal */

import {
  ariaNotify,
  attachAutofillPane,
  closeDialog,
  getTimezoneHeaders,
  openDialog,
  showToast,
} from "toolbox-ui";
import { apiFetch } from "../api.js";
import {
  $,
  addDaysIso,
  allLoadedTasks,
  formatDayLabel,
  formatMins,
  formatShortDay,
  setButtonLoading,
} from "../dom.js";
import { loadBoard, runtime, state } from "../state.js";
import { collectKnownTags, createTagChipInput } from "../tag_input.js";
import { moveTaskToDate } from "../tasks.js";

export function initTaskTagInput() {
  if (runtime.taskTagInput) return runtime.taskTagInput;
  const widget = $("td-tag-widget");
  if (!widget) return null;
  runtime.taskTagInput = createTagChipInput(widget, {
    maxTags: 1,
    maxTagLength: 32,
  });
  return runtime.taskTagInput;
}

export function refreshTaskTagSuggestions() {
  const tagCtrl = initTaskTagInput();
  if (!tagCtrl) return;
  tagCtrl.setSuggestions(collectKnownTags(state, allLoadedTasks(), { includeDefaults: false }));
}

export function initTaskAutofillController() {
  initTaskTagInput();
  const dialog = $("task-dialog");
  if (!dialog) return;
  runtime.taskAutofill = attachAutofillPane(dialog, {
    endpoint: "/api/tasks/extract",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const headers = { ...getTimezoneHeaders(state.suitePrefs) };
      if (file) {
        const fd = new FormData();
        if (text) fd.append("text", text);
        if (state.today) fd.append("today", state.today);
        fd.append("file", file, file.name || "attachment");
        return { method: "POST", credentials: "same-origin", headers, body: fd, signal };
      }
      return {
        method: "POST",
        credentials: "same-origin",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ text, today: state.today || "" }),
        signal,
      };
    },
    onExtracted: (res) => {
      const data = res?.task || res?.fields || res || {};
      const touched = [];
      if (data.title) {
        $("td-title").value = data.title;
        touched.push($("td-title"));
      }
      if (["must", "should", "want"].includes(data.tier)) {
        $("td-tier").value = data.tier;
        touched.push($("td-tier"));
      }
      if (data.est_minutes) {
        $("td-mins").value = String(data.est_minutes);
        touched.push($("td-mins"));
      }
      if (data.scheduled_date) {
        $("td-date").value = data.scheduled_date;
        touched.push($("td-date"));
      }
      const slotVal = data.slot || data.time_slot || "";
      if (["anytime", "morning", "afternoon", "evening"].includes(slotVal)) {
        $("td-slot").value = slotVal;
        touched.push($("td-slot"));
      }
      if (["light", "medium", "deep"].includes(data.effort)) {
        $("td-effort").value = data.effort;
        touched.push($("td-effort"));
      }
      const tagCtrl = initTaskTagInput();
      if (tagCtrl && data.tag !== undefined) {
        tagCtrl.setTags(data.tag ? [data.tag] : []);
        if (data.tag) touched.push(tagCtrl.control);
      }
      if (data.due_date !== undefined) {
        $("td-due").value = data.due_date || "";
        if (data.due_date) touched.push($("td-due"));
      }
      if (data.notes !== undefined) {
        $("td-notes").value = data.notes || "";
        if (data.notes) touched.push($("td-notes"));
      }
      ariaNotify("Autofilled task details. Review and save.");
      return touched;
    },
  });
}

export function openTaskDialog(task = null, defaultDate = "") {
  refreshTaskTagSuggestions();
  const dialog = $("task-dialog");
  $("task-dialog-title").textContent = task ? "Edit Task" : "New Task";
  $("td-id").value = task ? task.id : "";
  $("td-title").value = task ? task.title : "";
  $("td-tier").value = task ? task.tier : "should";
  $("td-mins").value = String(task ? task.est_minutes : 30);
  $("td-date").value = task ? (task.scheduled_date || "") : defaultDate;
  $("td-slot").value = task ? (task.time_slot || "anytime") : "anytime";
  $("td-effort").value = task ? (task.effort || "medium") : "medium";
  initTaskTagInput()?.setTags(task?.tag ? [task.tag] : []);
  $("td-due").value = task ? (task.due_date || "") : "";
  $("td-notes").value = task ? (task.notes || "") : "";
  $("td-delete-btn").hidden = !task;
  $("td-split-ai-btn").hidden = !task || task.status !== "todo";

  if (runtime.taskAutofill) {
    runtime.taskAutofill.reset();
    runtime.taskAutofill.setMode(task ? "manual" : "autofill", { animate: false });
  }
  openDialog(dialog, { initialFocus: task ? $("td-title") : $("td-af-text") });
}

export async function saveTaskDialog(e) {
  e.preventDefault();
  if (!$("td-autofill-pane").hidden) {
    $("td-af-extract-btn")?.click();
    return;
  }
  const tagCtrl = initTaskTagInput();
  tagCtrl?.commitPending();
  const selectedTags = tagCtrl ? tagCtrl.getTags() : [];
  const id = $("td-id").value.trim();
  const payload = {
    title: $("td-title").value.trim(),
    tier: $("td-tier").value,
    est_minutes: Math.max(5, Math.min(480, Number($("td-mins").value) || 30)),
    scheduled_date: $("td-date").value.trim(),
    time_slot: $("td-slot").value,
    effort: $("td-effort").value,
    tag: selectedTags[0] || "",
    due_date: $("td-due").value.trim(),
    notes: $("td-notes").value.trim(),
  };
  if (!payload.title) {
    $("td-title")?.focus();
    return;
  }
  const saveBtn = $("td-save-btn");
  setButtonLoading(saveBtn, true);
  try {
    if (id) {
      await apiFetch(`/api/tasks/${encodeURIComponent(id)}`, { method: "PATCH", body: payload });
    } else {
      await apiFetch("/api/tasks", { method: "POST", body: payload });
    }
    closeDialog($("task-dialog"));
    await loadBoard({ silent: true });
    showToast(id ? "Task updated." : "Task added.", { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not save task.", { tone: "danger" });
  } finally {
    setButtonLoading(saveBtn, false);
  }
}

export function openMoveDialog(task) {
  state.movingTaskId = task.id;
  $("move-task-label").textContent = `"${task.title}" (${formatMins(task.est_minutes)})`;
  $("move-slot-select").value = task.time_slot || "anytime";
  $("move-custom-date").value = task.scheduled_date || addDaysIso(state.today, 1);

  const opts = $("move-day-options");
  opts.replaceChildren();
  for (const day of state.days.slice(0, 5)) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "move-day-btn";
    const left = document.createElement("span");
    left.textContent = formatDayLabel(day.date, state.today);
    const right = document.createElement("span");
    right.className = "muted tiny num";
    right.textContent = day.capacity.is_off
      ? "Day off"
      : `${formatMins(day.summary.remaining_mins)} free`;
    btn.append(left, right);
    btn.addEventListener("click", async () => {
      const slot = $("move-slot-select").value;
      closeDialog($("move-dialog"));
      await moveTaskToDate(task, day.date, slot);
    });
    opts.append(btn);
  }
  openDialog($("move-dialog"));
}

export function highlightDayMinsChip(mins) {
  for (const chip of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-dd-mins]"))) {
    chip.setAttribute("aria-pressed", String(Number(chip.dataset.ddMins) === Number(mins)));
  }
}

export function openDayDialog(dayObj) {
  $("day-dialog-title").textContent = `Adjust ${formatDayLabel(dayObj.date, state.today)}`;
  $("dd-date").value = dayObj.date;
  $("dd-mins-input").value = String(dayObj.capacity.raw_mins);
  $("dd-energy").value = dayObj.capacity.energy || "normal";
  $("dd-anchors").value = (dayObj.setting?.anchors || []).join("\n");
  $("dd-note").value = dayObj.setting?.note || "";
  highlightDayMinsChip(dayObj.capacity.raw_mins);
  openDialog($("day-dialog"));
}

export async function saveDayDialog(e) {
  e.preventDefault();
  const dateIso = $("dd-date").value;
  const mins = Math.max(0, Math.min(720, Number($("dd-mins-input").value) || 0));
  const energy = $("dd-energy").value;
  const anchors = $("dd-anchors").value
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
  const note = $("dd-note").value.trim();
  try {
    await apiFetch(`/api/days/${encodeURIComponent(dateIso)}`, {
      method: "PUT",
      body: { available_mins: mins, energy, anchors, note },
    });
    closeDialog($("day-dialog"));
    await loadBoard({ silent: true });
    showToast(`Updated ${formatShortDay(dateIso, state.today)}.`, { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not update day.", { tone: "danger" });
  }
}
