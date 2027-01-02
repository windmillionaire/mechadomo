/* Health Tracker — Custom Trackers Today Card, Profile Manager & Guided/Manual Modals */

import {
  closeDialog,
  createOverflowButton,
  focusIfFinePointer,
  openDialog,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { openAdvisorWithPrompt } from "../advisor.js";
import { apiJson, loadAllData, scheduleUndoableDelete } from "../api.js";
import {
  $,
  beginAppBusy,
  endAppBusy,
  formatTimelineShortTime,
  localIsoDate,
  localIsoDatetime,
  setButtonText,
  setChipBusy,
  toDatetimeLocalValue,
} from "../dom.js";
import { formatTrackerValue } from "../format.js";
import { state } from "../state.js";

const DEFAULT_SCALE_3 = { 1: "Low", 2: "Steady", 3: "High" };
const DEFAULT_SCALE_5 = { 1: "Drained", 2: "Low", 3: "Steady", 4: "Good", 5: "High" };

const TRACKER_PRESET_PROMPTS = {
  energy: "I'd like to track my energy throughout the day so I can spot dips and patterns.",
  hydration: "I'd like to track my daily water intake in ounces.",
  pain: "I'd like to track my joint / back pain or stiffness day to day.",
  fog: "I'd like to track mental clarity / brain fog during the day.",
};

function applyNoAutofill(el) {
  el.setAttribute("autocomplete", "off");
  el.setAttribute("data-1p-ignore", "true");
  el.setAttribute("data-lpignore", "true");
  el.setAttribute("data-bwignore", "true");
  el.setAttribute("data-form-type", "other");
  return el;
}

export async function logTrackerReading(tracker, valueNum, { note = "", triggerBtn = null, silent = false } = {}) {
  const replaceDaily = tracker.cadence === "daily" && tracker.aggregation !== "sum";
  const busyTok = beginAppBusy(`Logging ${tracker.label}`, { immediate: true });
  setChipBusy(triggerBtn, true);
  try {
    const created = await apiJson(`/api/trackers/${encodeURIComponent(tracker.id)}/logs`, {
      method: "POST",
      body: JSON.stringify({
        value_num: Number(valueNum),
        local_date: localIsoDate(),
        occurred_at: localIsoDatetime(),
        note,
        source: "tap",
        replace_daily: replaceDaily,
      }),
    });
    await loadAllData();
    if (!silent) {
      showToast(`Logged ${tracker.label}: ${formatTrackerValue(created.value_num, tracker)}`, {
        tone: "ok",
        durationMs: 5000,
        undoLabel: "Undo",
        onUndo: async () => {
          try {
            await apiJson(`/api/tracker-logs/${encodeURIComponent(created.id)}`, { method: "DELETE" });
            showToast(`Removed ${tracker.label} reading`, { tone: "info" });
            await loadAllData();
          } catch (err) {
            showToast(`Could not undo: ${err.message}`, { tone: "danger" });
          }
        },
      });
    }
    return created;
  } catch (err) {
    showToast(`Could not log ${tracker.label}: ${err.message}`, { tone: "danger" });
    return null;
  } finally {
    setChipBusy(triggerBtn, false);
    endAppBusy(busyTok);
  }
}

export async function deleteTrackerLogImmediate(logId, label, triggerBtn = null) {
  setChipBusy(triggerBtn, true);
  try {
    await apiJson(`/api/tracker-logs/${encodeURIComponent(logId)}`, { method: "DELETE" });
    await loadAllData();
    showToast(`Removed ${label} reading`, { tone: "info" });
  } catch (err) {
    showToast(`Could not remove reading: ${err.message}`, { tone: "danger" });
  } finally {
    setChipBusy(triggerBtn, false);
  }
}

export function buildTrackerTapControl(tracker, { compact = false, onLogged = null } = {}) {
  const wrap = document.createElement("div");
  wrap.className = "tracker-control";
  const todayLogs = Array.isArray(tracker.today_logs) ? tracker.today_logs : [];
  const latestToday = todayLogs.length ? todayLogs[todayLogs.length - 1] : null;
  const isDailyReplace = tracker.cadence === "daily" && tracker.aggregation !== "sum";

  if (tracker.input_type === "scale") {
    const smin = Number(tracker.scale_min || 1);
    const smax = Number(tracker.scale_max || 5);
    const bar = document.createElement("div");
    bar.className = "tracker-scale-bar";
    bar.setAttribute("role", "group");
    bar.setAttribute("aria-label", `Log ${tracker.label}`);

    for (let v = smin; v <= smax; v += 1) {
      const btn = document.createElement("button");
      btn.type = "button";
      const anchor = tracker.scale_labels?.[String(v)] || "";
      const isActive = isDailyReplace && latestToday && Math.round(Number(latestToday.value_num)) === v;
      btn.className = `tracker-scale-btn${isActive ? " is-active" : ""}`;
      btn.setAttribute("aria-pressed", String(Boolean(isActive)));
      btn.title = anchor ? `${v} — ${anchor}` : `${v}/${smax}`;

      const numSpan = document.createElement("span");
      numSpan.className = "tracker-scale-num num";
      numSpan.textContent = String(v);
      btn.append(numSpan);
      if (anchor && (smax <= 3 || !compact)) {
        const lblSpan = document.createElement("span");
        lblSpan.className = "tracker-scale-lbl";
        lblSpan.textContent = anchor;
        btn.append(lblSpan);
      }

      btn.addEventListener("click", async () => {
        if (isActive && latestToday?.id) {
          await deleteTrackerLogImmediate(latestToday.id, tracker.label, btn);
          onLogged?.();
          return;
        }
        const res = await logTrackerReading(tracker, v, { triggerBtn: btn });
        if (res) onLogged?.();
      });
      bar.append(btn);
    }
    wrap.append(bar);
  } else if (tracker.input_type === "boolean") {
    const doneToday = todayLogs.some((lg) => Number(lg.value_num) > 0);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `btn btn-sm ${doneToday ? "btn-ok" : "btn-secondary"}`;
    btn.setAttribute("aria-pressed", String(doneToday));
    const lbl = document.createElement("span");
    lbl.textContent = doneToday ? "Logged" : "Log";
    if (doneToday) btn.append(tbIcon("check", "sm"));
    btn.append(lbl);
    btn.addEventListener("click", async () => {
      if (doneToday && latestToday?.id) {
        await deleteTrackerLogImmediate(latestToday.id, tracker.label, btn);
        onLogged?.();
        return;
      }
      const res = await logTrackerReading(tracker, 1, { triggerBtn: btn });
      if (res) onLogged?.();
    });
    wrap.append(btn);
  } else {
    const form = document.createElement("form");
    form.className = "tracker-num-form";
    form.setAttribute("autocomplete", "off");
    const inp = applyNoAutofill(document.createElement("input"));
    inp.type = "number";
    inp.step = "any";
    inp.inputMode = "decimal";
    inp.className = "tracker-num-input num";
    inp.placeholder = tracker.unit ? `${tracker.unit}` : "Value";
    inp.setAttribute("aria-label", `${tracker.label}${tracker.unit ? ` (${tracker.unit})` : ""}`);
    const submitBtn = document.createElement("button");
    submitBtn.type = "submit";
    submitBtn.className = "btn btn-secondary btn-sm";
    const sLbl = document.createElement("span");
    sLbl.textContent = tracker.aggregation === "sum" ? "+ Add" : "Log";
    submitBtn.append(sLbl);
    form.append(inp, submitBtn);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const raw = inp.value.trim();
      if (!raw || Number.isNaN(Number(raw))) return;
      const res = await logTrackerReading(tracker, Number(raw), { triggerBtn: submitBtn });
      if (res) {
        inp.value = "";
        onLogged?.();
      }
    });
    wrap.append(form);
  }

  return wrap;
}

export function renderTodayTrackers(trackers) {
  const card = $("trackers-card");
  const list = $("trackers-list");
  if (!card || !list) return;
  const activeList = (Array.isArray(trackers) ? trackers : []).filter((t) => t && t.active !== false);
  list.replaceChildren();
  if (!activeList.length) {
    card.hidden = true;
    return;
  }
  card.hidden = false;

  for (const trk of activeList) {
    const row = document.createElement("div");
    row.className = "tracker-row";

    const head = document.createElement("div");
    head.className = "row-between tracker-row-head";

    const headLeft = document.createElement("div");
    headLeft.className = "row-inline tracker-row-title-wrap";
    const title = document.createElement("strong");
    title.textContent = trk.label;
    headLeft.append(title);

    if (trk.today_value !== null && trk.today_value !== undefined) {
      const todayPill = document.createElement("span");
      todayPill.className = "tracker-today-pill num";
      const prefix =
        trk.cadence === "multi_daily" && trk.aggregation === "avg" && (trk.today_count || 0) > 1
          ? "Avg "
          : trk.aggregation === "sum"
            ? "Today "
            : "";
      todayPill.textContent = `${prefix}${formatTrackerValue(trk.today_value, trk)}`;
      headLeft.append(todayPill);
    } else if (trk.avg_7d !== null && trk.avg_7d !== undefined) {
      const avgSpan = document.createElement("span");
      avgSpan.className = "muted tiny num";
      avgSpan.textContent = `7d: ${formatTrackerValue(trk.avg_7d, trk)}`;
      headLeft.append(avgSpan);
    }

    const moreBtn = createOverflowButton({
      ariaLabel: `Actions for ${trk.label}`,
      items: [
        {
          label: "Edit tracker",
          icon: "edit",
          onSelect: () => openTrackerDialog(trk),
        },
        {
          label: "Pause tracker",
          icon: "pause",
          onSelect: async () => {
            try {
              await apiJson(`/api/trackers/${encodeURIComponent(trk.id)}`, {
                method: "PATCH",
                body: JSON.stringify({ active: false }),
              });
              showToast(`Paused "${trk.label}"`, { tone: "info" });
              await loadAllData();
            } catch (err) {
              showToast(`Could not pause tracker: ${err.message}`, { tone: "danger" });
            }
          },
        },
        { divider: true },
        {
          label: "Delete tracker",
          icon: "trash",
          tone: "danger",
          onSelect: () => {
            const snap = trk;
            scheduleUndoableDelete({
              key: `tracker:${trk.id}`,
              label: `tracker "${trk.label}"`,
              deleteUrl: `/api/trackers/${encodeURIComponent(trk.id)}`,
              removeLocal: () => {
                state.trackers = state.trackers.filter((x) => x.id !== trk.id);
                renderTodayTrackers(
                  (state.dashboard?.custom_trackers || []).filter((x) => x.id !== trk.id),
                );
              },
              restoreLocal: () => {
                if (!state.trackers.some((x) => x.id === snap.id)) {
                  state.trackers = [...state.trackers, snap];
                }
                loadAllData().catch(() => {});
              },
              onCommitted: () => loadAllData(),
            });
          },
        },
      ],
    });

    head.append(headLeft, moreBtn);
    row.append(head, buildTrackerTapControl(trk, { compact: true }));

    // For multi_daily or sum trackers, show today's timestamped readings trail
    const todayLogs = Array.isArray(trk.today_logs) ? trk.today_logs : [];
    if (todayLogs.length && (trk.cadence === "multi_daily" || trk.aggregation === "sum")) {
      const trail = document.createElement("div");
      trail.className = "tracker-trail num";
      for (const lg of todayLogs.slice(-6)) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "tracker-trail-chip";
        const tStr = formatTimelineShortTime(lg.occurred_at);
        chip.textContent = tStr
          ? `${tStr}: ${formatTrackerValue(lg.value_num, trk)}`
          : formatTrackerValue(lg.value_num, trk);
        chip.title = "Edit this reading";
        chip.addEventListener("click", () => openEditTrackerLogDialog(lg, trk));
        trail.append(chip);
      }
      row.append(trail);
    }

    list.append(row);
  }
}

export function renderProfileTrackers(trackers) {
  const list = $("profile-trackers-list");
  if (!list) return;
  list.replaceChildren();
  const items = Array.isArray(trackers) ? trackers : [];
  if (!items.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Add ongoing body metrics like energy, hydration, or stiffness.";
    list.append(p);
    return;
  }

  for (const trk of items) {
    const row = document.createElement("div");
    row.className = "row-between profile-tracker-row";

    const info = document.createElement("div");
    info.className = "stack-2xs";
    const top = document.createElement("div");
    top.className = "row-inline";
    const name = document.createElement("strong");
    name.textContent = trk.label;
    top.append(name);
    if (!trk.active) {
      const badge = document.createElement("span");
      badge.className = "badge";
      const s = document.createElement("span");
      s.textContent = "Paused";
      badge.append(s);
      top.append(badge);
    }
    const meta = document.createElement("span");
    meta.className = "muted tiny";
    const typeTxt =
      trk.input_type === "scale"
        ? `1–${trk.scale_max} scale`
        : trk.input_type === "boolean"
          ? "Yes / No"
          : `Number${trk.unit ? ` (${trk.unit})` : ""}`;
    const cadTxt =
      trk.cadence === "multi_daily"
        ? "Multiple / day"
        : trk.cadence === "as_needed"
          ? "As needed"
          : "Daily";
    meta.textContent = `${typeTxt} · ${cadTxt} · Syncs to Habits`;
    info.append(top, meta);

    const acts = document.createElement("div");
    acts.className = "row-inline";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openTrackerDialog(trk));

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "btn btn-ghost btn-sm";
    toggleBtn.textContent = trk.active ? "Pause" : "Resume";
    toggleBtn.addEventListener("click", async () => {
      try {
        await apiJson(`/api/trackers/${encodeURIComponent(trk.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ active: !trk.active }),
        });
        showToast(`${trk.active ? "Paused" : "Resumed"} "${trk.label}"`, { tone: "ok" });
        await loadAllData();
      } catch (err) {
        showToast(`Could not update tracker: ${err.message}`, { tone: "danger" });
      }
    });

    acts.append(editBtn, toggleBtn);
    row.append(info, acts);
    list.append(row);
  }
}

// ── Guided / Manual Tracker Dialog ───────────────────────────────────────────

let trackerDialogMode = "guided";

function renderScaleAnchorInputs(scaleMax, existingLabels = {}) {
  const grid = $("tf-scale-labels-grid");
  if (!grid) return;
  grid.replaceChildren();
  const defaults = scaleMax <= 3 ? DEFAULT_SCALE_3 : DEFAULT_SCALE_5;
  for (let i = 1; i <= scaleMax; i += 1) {
    const cell = document.createElement("div");
    cell.className = "tracker-anchor-cell";
    const lbl = document.createElement("label");
    lbl.className = "muted tiny num";
    lbl.setAttribute("for", `tf-anchor-${i}`);
    lbl.textContent = String(i);
    const inp = applyNoAutofill(document.createElement("input"));
    inp.id = `tf-anchor-${i}`;
    inp.type = "text";
    inp.maxLength = 24;
    inp.placeholder = defaults[i] || String(i);
    inp.value = existingLabels?.[String(i)] || defaults[i] || "";
    cell.append(lbl, inp);
    grid.append(cell);
  }
}

function syncTrackerManualFields(existingLabels = null) {
  const rawType = $("tf-input-type")?.value || "scale_5";
  const isScale = rawType === "scale_5" || rawType === "scale_3";
  const isNumber = rawType === "number";
  const isBool = rawType === "boolean";
  if ($("tf-scale-labels-wrap")) $("tf-scale-labels-wrap").hidden = !isScale;
  if ($("tf-unit-wrap")) $("tf-unit-wrap").hidden = !isNumber;
  if ($("tf-agg-wrap")) $("tf-agg-wrap").hidden = isBool;
  if (isScale) {
    const smax = rawType === "scale_3" ? 3 : 5;
    const currentVals = {};
    if (!existingLabels) {
      for (let i = 1; i <= smax; i += 1) {
        const el = $(`tf-anchor-${i}`);
        if (el?.value.trim()) currentVals[String(i)] = el.value.trim();
      }
    }
    renderScaleAnchorInputs(smax, existingLabels || currentVals);
  }
}

function setTrackerDialogMode(mode) {
  trackerDialogMode = mode === "manual" ? "manual" : "guided";
  const isManual = trackerDialogMode === "manual";
  $("tracker-mode-guided-btn")?.setAttribute("aria-pressed", String(!isManual));
  $("tracker-mode-manual-btn")?.setAttribute("aria-pressed", String(isManual));
  if ($("tracker-guided-pane")) $("tracker-guided-pane").hidden = isManual;
  if ($("tracker-manual-pane")) $("tracker-manual-pane").hidden = !isManual;
  if ($("tracker-guided-btn")) $("tracker-guided-btn").hidden = isManual;
  if ($("tracker-manual-submit-btn")) $("tracker-manual-submit-btn").hidden = !isManual;
}

export function openTrackerDialog(existing = null) {
  const dlg = $("tracker-dialog");
  if (!dlg) return;
  $("tracker-form")?.reset();
  const isEdit = Boolean(existing?.id);
  $("tf-id").value = existing?.id || "";
  $("tracker-dialog-title").textContent = isEdit ? `Edit ${existing.label}` : "New Tracker";
  setButtonText($("tracker-manual-submit-btn"), isEdit ? "Save Changes" : "Save Tracker");
  if ($("tracker-mode-switch")) $("tracker-mode-switch").hidden = isEdit;

  if (isEdit) {
    $("tf-label").value = existing.label || "";
    const ttype =
      existing.input_type === "scale"
        ? Number(existing.scale_max || 5) <= 3
          ? "scale_3"
          : "scale_5"
        : existing.input_type || "number";
    $("tf-input-type").value = ttype;
    $("tf-cadence").value = existing.cadence || "daily";
    $("tf-unit").value = existing.unit || "";
    $("tf-aggregation").value = existing.aggregation || "avg";
    $("tf-good-dir").value = existing.good_dir || "higher";
    $("tf-prompt-checkin").checked = existing.prompt_in_checkin !== false;
    syncTrackerManualFields(existing.scale_labels || {});
    setTrackerDialogMode("manual");
  } else {
    $("tracker-goal-input").value = "";
    $("tf-input-type").value = "scale_5";
    $("tf-cadence").value = "daily";
    $("tf-aggregation").value = "avg";
    $("tf-good-dir").value = "higher";
    $("tf-prompt-checkin").checked = true;
    syncTrackerManualFields(DEFAULT_SCALE_5);
    setTrackerDialogMode("guided");
  }

  openDialog(dlg);
  window.requestAnimationFrame(() => {
    focusIfFinePointer(isEdit ? $("tf-label") : $("tracker-goal-input"));
  });
}

// ── Edit Tracker Log & Edit One-Off Med Event Dialogs ────────────────────────

export function openEditTrackerLogDialog(log, tracker) {
  const dlg = $("tracker-log-dialog");
  if (!dlg || !log) return;
  $("tlf-id").value = log.id;
  $("tracker-log-dialog-title").textContent = `Edit ${tracker?.label || "Tracker"} Reading`;
  $("tlf-occurred").value = toDatetimeLocalValue(log.occurred_at, log.local_date);
  $("tlf-note").value = log.note || "";

  const isScale = tracker?.input_type === "scale";
  const isBool = tracker?.input_type === "boolean";
  $("tlf-value-wrap").hidden = isScale || isBool;
  $("tlf-scale-wrap").hidden = !(isScale || isBool);
  $("tlf-value").value = String(log.value_num ?? "");

  if (isScale || isBool) {
    const pills = $("tlf-scale-pills");
    pills.replaceChildren();
    const options = isBool
      ? [
          { v: 1, lbl: "Yes" },
          { v: 0, lbl: "No" },
        ]
      : Array.from(
          { length: Number(tracker.scale_max || 5) - Number(tracker.scale_min || 1) + 1 },
          (_, idx) => {
            const v = Number(tracker.scale_min || 1) + idx;
            return { v, lbl: tracker.scale_labels?.[String(v)] || String(v) };
          },
        );
    for (const opt of options) {
      const btn = document.createElement("button");
      btn.type = "button";
      const active = Math.round(Number(log.value_num)) === opt.v;
      btn.className = `tracker-scale-btn${active ? " is-active" : ""}`;
      btn.setAttribute("aria-pressed", String(active));
      btn.dataset.scaleVal = String(opt.v);
      btn.textContent = isBool ? opt.lbl : `${opt.v} · ${opt.lbl}`;
      btn.addEventListener("click", () => {
        $("tlf-value").value = String(opt.v);
        for (const sib of pills.querySelectorAll("button")) {
          const isCur = sib === btn;
          sib.classList.toggle("is-active", isCur);
          sib.setAttribute("aria-pressed", String(isCur));
        }
      });
      pills.append(btn);
    }
  } else {
    $("tlf-value-label").textContent = tracker?.unit ? `Value (${tracker.unit})` : "Value";
  }
  openDialog(dlg);
}

export function openEditMedEventDialog(ev) {
  const dlg = $("med-event-dialog");
  if (!dlg || !ev) return;
  $("mef-id").value = ev.id;
  $("mef-name").value = ev.med_name || "";
  $("mef-dose").value = ev.dose || "";
  $("mef-taken-at").value = toDatetimeLocalValue(ev.taken_at, ev.local_date);
  $("mef-notes").value = ev.notes || "";
  openDialog(dlg);
}

export function wireTrackerModals() {
  $("new-tracker-btn")?.addEventListener("click", () => openTrackerDialog());
  $("trackers-add-btn")?.addEventListener("click", () => openTrackerDialog());
  $("profile-trackers-add-btn")?.addEventListener("click", () => openTrackerDialog());

  $("tracker-mode-guided-btn")?.addEventListener("click", () => setTrackerDialogMode("guided"));
  $("tracker-mode-manual-btn")?.addEventListener("click", () => setTrackerDialogMode("manual"));
  $("tf-input-type")?.addEventListener("change", () => syncTrackerManualFields(null));
  $("tf-cadence")?.addEventListener("change", () => {
    const cad = $("tf-cadence").value;
    if (cad === "as_needed") $("tf-prompt-checkin").checked = false;
    else $("tf-prompt-checkin").checked = true;
    if ($("tf-input-type").value === "number") {
      $("tf-aggregation").value = cad === "multi_daily" ? "sum" : "latest";
    }
  });

  for (const chip of document.querySelectorAll("#tracker-preset-chips [data-tracker-hint]")) {
    if (!(chip instanceof HTMLElement)) continue;
    chip.addEventListener("click", () => {
      const hint = chip.dataset.trackerHint || "";
      const txt = TRACKER_PRESET_PROMPTS[hint] || "";
      if (txt && $("tracker-goal-input")) {
        $("tracker-goal-input").value = txt;
        focusIfFinePointer($("tracker-goal-input"));
      }
    });
  }

  $("tracker-guided-btn")?.addEventListener("click", async () => {
    const goal = String($("tracker-goal-input")?.value || "").trim();
    if (!goal) {
      showToast("Describe what you want to track first.", { tone: "warm" });
      focusIfFinePointer($("tracker-goal-input"));
      return;
    }
    closeDialog($("tracker-dialog"));
    await openAdvisorWithPrompt(
      `Help me set up an ongoing custom tracker in Health Tracker: "${goal}". Recommend the cleanest measurement (scale 1-3 or 1-5 with crisp anchors, number + unit, or yes/no; multi-daily vs daily vs as-needed; daily rollup) in 2-4 short sentences and emit a create_tracker proposal card.`,
    );
  });

  $("tracker-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (trackerDialogMode !== "manual") {
      $("tracker-guided-btn")?.click();
      return;
    }
    const editId = $("tf-id").value.trim();
    const label = $("tf-label").value.trim();
    if (!label) {
      showToast("Tracker name is required.", { tone: "warm" });
      return;
    }
    const rawType = $("tf-input-type").value;
    const isScale = rawType === "scale_5" || rawType === "scale_3";
    const scaleMax = rawType === "scale_3" ? 3 : 5;
    const inputType = isScale ? "scale" : rawType;
    const scaleLabels = {};
    if (isScale) {
      for (let i = 1; i <= scaleMax; i += 1) {
        const val = $(`tf-anchor-${i}`)?.value.trim();
        if (val) scaleLabels[String(i)] = val;
      }
    }
    const payload = {
      label,
      input_type: inputType,
      scale_max: scaleMax,
      scale_labels: isScale ? scaleLabels : null,
      unit: inputType === "number" ? $("tf-unit").value.trim() : "",
      cadence: $("tf-cadence").value,
      aggregation: inputType === "boolean" ? "any" : $("tf-aggregation").value,
      good_dir: $("tf-good-dir").value,
      prompt_in_checkin: Boolean($("tf-prompt-checkin").checked),
    };
    try {
      if (editId) {
        await apiJson(`/api/trackers/${encodeURIComponent(editId)}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        showToast(`Updated "${label}"`, { tone: "ok" });
      } else {
        await apiJson("/api/trackers", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        showToast(`Added tracker "${label}"`, { tone: "ok" });
      }
      closeDialog($("tracker-dialog"));
      await loadAllData();
    } catch (err) {
      showToast(`Could not save tracker: ${err.message}`, { tone: "danger" });
    }
  });

  $("tracker-log-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const logId = $("tlf-id").value.trim();
    if (!logId) return;
    const occ = toDatetimeLocalValue($("tlf-occurred").value.trim());
    const val = Number($("tlf-value").value);
    if (Number.isNaN(val)) {
      showToast("Enter a valid numeric value.", { tone: "warm" });
      return;
    }
    try {
      await apiJson(`/api/tracker-logs/${encodeURIComponent(logId)}`, {
        method: "PATCH",
        body: JSON.stringify({
          value_num: val,
          local_date: occ.slice(0, 10),
          occurred_at: occ,
          note: $("tlf-note").value.trim(),
        }),
      });
      closeDialog($("tracker-log-dialog"));
      showToast("Saved reading changes", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save reading: ${err.message}`, { tone: "danger" });
    }
  });

  $("med-event-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const evId = $("mef-id").value.trim();
    if (!evId) return;
    const takenAt = toDatetimeLocalValue($("mef-taken-at").value.trim());
    try {
      await apiJson(`/api/med-events/${encodeURIComponent(evId)}`, {
        method: "PATCH",
        body: JSON.stringify({
          med_name: $("mef-name").value.trim(),
          dose: $("mef-dose").value.trim(),
          local_date: takenAt.slice(0, 10),
          taken_at: takenAt,
          notes: $("mef-notes").value.trim(),
        }),
      });
      closeDialog($("med-event-dialog"));
      showToast("Saved medication event", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save medication event: ${err.message}`, { tone: "danger" });
    }
  });
}
