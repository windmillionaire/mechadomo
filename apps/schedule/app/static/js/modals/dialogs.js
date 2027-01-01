/* Schedule — Task Modal (attachAutofillPane + Chunk Split & Rollup), Move Modal & Day Adjust Modal */

import {
  ariaNotify,
  attachAutofillPane,
  closeDialog,
  disableAutofill,
  getTimezoneHeaders,
  openDialog,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { apiFetch } from "../api.js";
import { formatChunkProgressLabel, resolveParentTask, resolveSubtaskObj } from "../chunks.js";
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
import { moveTaskToDate, toggleTaskDone } from "../tasks.js";

/** @type {{ taskId: string, rows: Array<{ title: string, est_minutes: number, scheduled_date: string }>, keepParent: boolean }} */
const splitDraft = {
  taskId: "",
  rows: [],
  keepParent: true,
};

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

function defaultChunkRowsForTask(task) {
  const total = Math.max(15, Number(task?.est_minutes) || 45);
  const firstMins = Math.max(10, Math.min(45, Math.round((total * 0.4) / 5) * 5));
  const secondMins = Math.max(10, total - firstMins);
  const firstDate = task?.scheduled_date || state.today || "";
  const secondDate = firstDate ? addDaysIso(firstDate, 1) : "";
  return [
    { title: `${task.title}: part 1`, est_minutes: firstMins, scheduled_date: firstDate },
    { title: `${task.title}: part 2`, est_minutes: secondMins, scheduled_date: secondDate },
  ];
}

function renderTaskSplitRows() {
  const rowsWrap = $("td-split-rows");
  if (!rowsWrap) return;
  rowsWrap.replaceChildren();

  const todayIso = state.today || "";
  const tmrwIso = todayIso ? addDaysIso(todayIso, 1) : "";

  splitDraft.rows.forEach((row, idx) => {
    const line = document.createElement("div");
    line.className = "td-split-row";

    const onSplitKeydown = (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        void applyTaskSplitPanel();
      }
    };

    const titleInp = disableAutofill(document.createElement("input"));
    titleInp.type = "text";
    titleInp.className = "tb-input td-split-title-input";
    titleInp.value = row.title;
    titleInp.placeholder = "Chunk title";
    titleInp.maxLength = 240;
    titleInp.setAttribute("enterkeyhint", "done");
    titleInp.setAttribute("aria-label", `Chunk ${idx + 1} title`);
    titleInp.addEventListener("input", () => {
      row.title = titleInp.value;
    });
    titleInp.addEventListener("keydown", onSplitKeydown);

    const minsInp = disableAutofill(document.createElement("input"));
    minsInp.type = "number";
    minsInp.className = "tb-input td-split-mins-input";
    minsInp.min = "5";
    minsInp.max = "240";
    minsInp.step = "5";
    minsInp.value = String(row.est_minutes || 20);
    minsInp.setAttribute("aria-label", `Chunk ${idx + 1} minutes`);
    minsInp.addEventListener("input", () => {
      row.est_minutes = Math.max(5, Math.min(240, Number(minsInp.value) || 20));
    });
    minsInp.addEventListener("keydown", onSplitKeydown);

    const daySel = document.createElement("select");
    daySel.className = "compact-select td-split-day-select";
    daySel.setAttribute("aria-label", `Chunk ${idx + 1} day`);
    const dayOptions = [
      ["", "Backlog"],
      ...(todayIso ? [[todayIso, "Today"]] : []),
      ...(tmrwIso ? [[tmrwIso, "Tomorrow"]] : []),
    ];
    for (const d of state.days.slice(2, 5)) {
      if (d.date && d.date !== todayIso && d.date !== tmrwIso) {
        dayOptions.push([d.date, formatShortDay(d.date, todayIso)]);
      }
    }
    if (row.scheduled_date && !dayOptions.some(([v]) => v === row.scheduled_date)) {
      dayOptions.push([row.scheduled_date, formatShortDay(row.scheduled_date, todayIso)]);
    }
    for (const [val, lbl] of dayOptions) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = lbl;
      daySel.append(opt);
    }
    daySel.value = row.scheduled_date || "";
    daySel.addEventListener("change", () => {
      row.scheduled_date = daySel.value;
    });

    line.append(titleInp, minsInp, daySel);

    if (splitDraft.rows.length > 2) {
      const rmBtn = document.createElement("button");
      rmBtn.type = "button";
      rmBtn.className = "btn-icon btn-icon-danger";
      rmBtn.append(tbIcon("close", "sm"));
      rmBtn.setAttribute("aria-label", `Remove chunk ${idx + 1}`);
      rmBtn.addEventListener("click", () => {
        splitDraft.rows.splice(idx, 1);
        renderTaskSplitRows();
      });
      line.append(rmBtn);
    }

    rowsWrap.append(line);
  });

  const keepCb = $("td-split-keep-parent");
  if (keepCb) keepCb.checked = splitDraft.keepParent;
}

export function openTaskSplitPanel() {
  const id = $("td-id").value.trim();
  const task = allLoadedTasks().get(id);
  const panel = $("td-split-panel");
  if (!task || !panel) return;
  splitDraft.taskId = task.id;
  splitDraft.rows = defaultChunkRowsForTask(task);
  splitDraft.keepParent = true;
  renderTaskSplitRows();
  panel.hidden = false;
}

export function addTaskSplitRow() {
  const id = $("td-id").value.trim();
  const task = allLoadedTasks().get(id);
  if (!task || splitDraft.rows.length >= 6) return;
  splitDraft.rows.push({
    title: `${task.title}: part ${splitDraft.rows.length + 1}`,
    est_minutes: 25,
    scheduled_date: "",
  });
  renderTaskSplitRows();
}

export async function applyTaskSplitPanel() {
  const applyBtn = $("td-split-apply-btn");
  if (applyBtn?.disabled) return;
  const id = splitDraft.taskId || $("td-id").value.trim();
  const task = allLoadedTasks().get(id);
  if (!task) return;
  const keepParent = Boolean($("td-split-keep-parent")?.checked);
  const chunks = splitDraft.rows
    .map((r) => ({
      title: String(r.title || "").trim(),
      est_minutes: Math.max(5, Math.min(240, Number(r.est_minutes) || 20)),
      scheduled_date: String(r.scheduled_date || "").trim(),
      tier: task.tier,
      tag: task.tag,
      effort: task.effort,
      due_date: task.due_date || "",
    }))
    .filter((c) => c.title);

  if (!chunks.length) {
    showToast("Add at least one chunk title.", { tone: "warn" });
    return;
  }

  setButtonLoading(applyBtn, true);
  try {
    await apiFetch(`/api/tasks/${encodeURIComponent(task.id)}/split`, {
      method: "POST",
      body: {
        chunks,
        replace_original: !keepParent,
      },
    });
    const panel = $("td-split-panel");
    if (panel) panel.hidden = true;
    await loadBoard({ silent: true });
    if (keepParent) {
      const refreshedParent = resolveParentTask(task.id) || allLoadedTasks().get(task.id);
      if (refreshedParent) {
        if ($("td-date")) $("td-date").value = refreshedParent.scheduled_date || "";
        if ($("td-slot")) $("td-slot").value = refreshedParent.time_slot || "anytime";
        renderTaskDialogChunkSections(refreshedParent);
      }
      showToast(`Created ${chunks.length} linked chunks under "${task.title}".`, { tone: "ok" });
    } else {
      closeDialog($("task-dialog"));
      showToast(`Split "${task.title}" into ${chunks.length} chunks.`, { tone: "ok" });
    }
  } catch (err) {
    showToast(err.message || "Could not split task.", { tone: "danger" });
  } finally {
    setButtonLoading(applyBtn, false);
  }
}

function renderTaskDialogChunkSections(task) {
  const parentBanner = $("td-parent-banner");
  const chunksSec = $("td-chunks-section");
  const splitPanel = $("td-split-panel");
  const splitBtn = $("td-split-btn");

  if (splitPanel) splitPanel.hidden = true;

  // 1. Parent linkage banner when editing a sub-chunk
  if (parentBanner) {
    parentBanner.replaceChildren();
    if (task?.parent_summary?.id) {
      const ps = task.parent_summary;
      parentBanner.hidden = false;

      const copy = document.createElement("div");
      copy.className = "td-parent-banner-copy";
      const lbl = document.createElement("span");
      lbl.className = "eyebrow";
      lbl.textContent = "Linked Parent Task";
      const titleRow = document.createElement("div");
      titleRow.className = "td-parent-banner-title";
      const strong = document.createElement("strong");
      strong.textContent = ps.title;
      const badge = document.createElement("span");
      badge.className = `badge ${ps.done >= ps.total ? "badge-ok" : "badge-must"} num`;
      badge.textContent = formatChunkProgressLabel(ps);
      titleRow.append(strong, badge);
      copy.append(lbl, titleRow);

      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "btn btn-secondary btn-sm";
      const openSpan = document.createElement("span");
      openSpan.textContent = "Open parent";
      openBtn.append(openSpan);
      openBtn.addEventListener("click", () => {
        const parent = resolveParentTask(ps.id);
        if (parent) openTaskDialog(parent);
      });

      parentBanner.append(copy, openBtn);
    } else {
      parentBanner.hidden = true;
    }
  }

  // 2. Sub-chunk progress rollup when editing a parent task
  if (chunksSec) {
    chunksSec.replaceChildren();
    const prog = task?.chunk_progress;
    const subtasks = Array.isArray(task?.subtasks) ? task.subtasks : [];
    if (task && prog && prog.total > 0 && subtasks.length > 0) {
      chunksSec.hidden = false;

      const head = document.createElement("div");
      head.className = "td-chunks-head";
      const lbl = document.createElement("span");
      lbl.className = "eyebrow";
      lbl.textContent = "Sub-Chunks Progress";
      const badge = document.createElement("span");
      badge.className = `badge ${prog.done >= prog.total ? "badge-ok" : "badge-must"} num`;
      badge.textContent = `${formatChunkProgressLabel(prog)} · ${formatMins(prog.done_mins)} / ${formatMins(prog.total_mins)}`;
      head.append(lbl, badge);

      const bar = document.createElement("progress");
      bar.className = "chunk-progress-bar td-chunks-progress";
      bar.value = Math.max(0, Number(prog.done) || 0);
      bar.max = Math.max(1, Number(prog.total) || 1);
      bar.setAttribute("aria-label", `${task.title}: ${formatChunkProgressLabel(prog)}`);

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
        cb.addEventListener("change", async () => {
          await toggleTaskDone(resolveSubtaskObj(sub));
          const refreshed = resolveParentTask(task.id) || allLoadedTasks().get(task.id);
          if (refreshed) renderTaskDialogChunkSections(refreshed);
        });
        checkWrap.append(cb);

        const titleBtn = document.createElement("button");
        titleBtn.type = "button";
        titleBtn.className = "chunk-row-title-btn";
        titleBtn.textContent = sub.title;
        titleBtn.addEventListener("click", () => openTaskDialog(resolveSubtaskObj(sub)));

        const meta = document.createElement("span");
        meta.className = "chunk-row-meta tiny muted num";
        meta.textContent = `${formatShortDay(sub.scheduled_date, state.today)} · ${formatMins(sub.est_minutes)}`;

        li.append(checkWrap, titleBtn, meta);
        list.append(li);
      }

      // Quick inline add sub-chunk row
      const addRow = document.createElement("div");
      addRow.className = "td-add-chunk-row";
      const addTitle = disableAutofill(document.createElement("input"));
      addTitle.type = "text";
      addTitle.className = "tb-input td-split-title-input";
      addTitle.placeholder = "Add sub-chunk...";
      addTitle.maxLength = 240;
      addTitle.setAttribute("enterkeyhint", "done");
      addTitle.setAttribute("aria-label", "New sub-chunk title");

      const addMins = disableAutofill(document.createElement("input"));
      addMins.type = "number";
      addMins.className = "tb-input td-split-mins-input";
      addMins.min = "5";
      addMins.max = "240";
      addMins.step = "5";
      addMins.value = "25";
      addMins.setAttribute("aria-label", "New sub-chunk minutes");

      const addBtn = document.createElement("button");
      addBtn.type = "button";
      addBtn.className = "btn btn-secondary btn-sm";
      const addSpan = document.createElement("span");
      addSpan.textContent = "Add";
      addBtn.append(tbIcon("plus", "sm"), addSpan);

      const submitAddSubChunk = async () => {
        if (addBtn.disabled) return;
        const cleanTitle = addTitle.value.trim();
        if (!cleanTitle) {
          addTitle.focus();
          return;
        }
        addBtn.disabled = true;
        try {
          await apiFetch("/api/tasks", {
            method: "POST",
            body: {
              title: cleanTitle,
              parent_id: task.id,
              est_minutes: Math.max(5, Math.min(240, Number(addMins.value) || 25)),
              tier: task.tier,
              tag: task.tag,
              effort: task.effort,
              due_date: task.due_date || "",
              scheduled_date: "",
              time_slot: "anytime",
            },
          });
          await loadBoard({ silent: true });
          const refreshed = resolveParentTask(task.id) || allLoadedTasks().get(task.id);
          if (refreshed) renderTaskDialogChunkSections(refreshed);
          showToast(`Added chunk "${cleanTitle}".`, { tone: "ok" });
        } catch (err) {
          showToast(err.message || "Could not add sub-chunk.", { tone: "danger" });
        } finally {
          addBtn.disabled = false;
        }
      };

      const onAddChunkKeydown = (e) => {
        if (e.key === "Enter" && !e.isComposing) {
          e.preventDefault();
          void submitAddSubChunk();
        }
      };
      addTitle.addEventListener("keydown", onAddChunkKeydown);
      addMins.addEventListener("keydown", onAddChunkKeydown);
      addBtn.addEventListener("click", () => {
        void submitAddSubChunk();
      });

      addRow.append(addTitle, addMins, addBtn);
      chunksSec.append(head, bar, list, addRow);
    } else {
      chunksSec.hidden = true;
    }
  }

  if (splitBtn) {
    const canSplit = Boolean(
      task && task.status === "todo" && !task.parent_id && !(task.chunk_progress?.total > 0),
    );
    splitBtn.hidden = !canSplit;
    const mobSplitBtn = $("td-mobile-split-btn");
    if (mobSplitBtn) mobSplitBtn.hidden = !canSplit;
  }
  syncMobileTaskActionsSection(task);
}

function syncMobileTaskActionsSection(task) {
  const sec = $("td-mobile-actions");
  if (!sec) return;
  const splitHidden = $("td-mobile-split-btn")?.hidden !== false;
  const aiHidden = $("td-mobile-split-ai-btn")?.hidden !== false;
  const delHidden = $("td-mobile-delete-btn")?.hidden !== false;
  sec.hidden = !task || (splitHidden && aiHidden && delHidden);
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
  const mobDelBtn = $("td-mobile-delete-btn");
  if (mobDelBtn) mobDelBtn.hidden = !task;
  const mobAiBtn = $("td-mobile-split-ai-btn");
  if (mobAiBtn) mobAiBtn.hidden = !task || task.status !== "todo";

  renderTaskDialogChunkSections(task);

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
