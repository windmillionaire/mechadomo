import {
  closeDialog,
  focusIfFinePointer,
  openDialog,
  tbIcon,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { $, showToast } from "../dom.js";
import {
  detectClientTimezone,
  fmtMetricVal,
  localDateIso,
  localTimeHHMM,
  localTimestampIso,
  prettyShortDate,
} from "../format.js";
import {
  buildPendingCheckinMap,
  enqueueOfflineAction,
  makeClientId,
  updateOfflineBadge,
} from "../offline.js";
import { actions, state, tagLabelFor } from "../state.js";

// ── Inline 1-Tap Metric Recording (for Experiment Cards & Detail Workbench) ──

export async function recordQuickScaleMetric(metric, level) {
  if (!metric || ![1, 2, 3].includes(Number(level))) return;
  const dateStr = state.selectedDate || localDateIso();
  const timeStr = localTimeHHMM();
  const occurredAt = localTimestampIso(dateStr, timeStr);
  const val = Number(level);
  const optLabel = metric.options?.[String(val)] || String(val);

  const payload = {
    local_date: dateStr,
    occurred_at: occurredAt,
    time_label: timeStr,
    tz: detectClientTimezone(),
    focus: metric.slot === "focus" ? val : null,
    mood: metric.slot === "mood" ? val : null,
    energy: metric.slot === "energy" ? val : null,
    metric_values: metric.slot ? {} : { [metric.key]: val },
    note: "",
    client_id: makeClientId("pls"),
  };

  try {
    if (!navigator.onLine) throw new TypeError("offline");
    const res = await apiJson("/api/pulses", { method: "POST", body: JSON.stringify(payload) });
    const createdPulseId = res?.pulse?.id || "";
    const createdMvId = res?.metric_values?.[0]?.id || "";
    await actions.loadDashboard();
    showToast(`Recorded ${metric.label}: ${optLabel}`, {
      tone: "ok",
      onUndo:
        createdPulseId || createdMvId
          ? async () => {
              if (createdPulseId) {
                await apiJson(`/api/pulses/${encodeURIComponent(createdPulseId)}`, {
                  method: "DELETE",
                });
              } else if (createdMvId) {
                await apiJson(`/api/metric-values/${encodeURIComponent(createdMvId)}`, {
                  method: "DELETE",
                });
              }
              await actions.loadDashboard();
            }
          : undefined,
    });
  } catch (err) {
    if (err instanceof TypeError || !navigator.onLine || (err.status && err.status >= 500)) {
      await enqueueOfflineAction("pulse", payload, payload.client_id);
      await updateOfflineBadge();
      showToast(`Saved ${metric.label}: ${optLabel} offline`, { tone: "warm" });
    } else {
      showToast(err.message || "Could not record rating", { tone: "danger" });
    }
  }
}

export async function recordQuickNumberMetric(metric, rawNum) {
  if (!metric) return;
  const num = Number(rawNum);
  if (rawNum === "" || Number.isNaN(num)) {
    showToast("Enter a number first.", { tone: "warm" });
    return;
  }
  const dateStr = state.selectedDate || localDateIso();
  try {
    await apiJson("/api/metric-values", {
      method: "POST",
      body: JSON.stringify({
        local_date: dateStr,
        metric_key: metric.key,
        value_num: num,
        note: "",
      }),
    });
    showToast(`Recorded ${metric.label}: ${fmtMetricVal(num, metric)}`, { tone: "ok" });
    await actions.loadDashboard();
  } catch (err) {
    showToast(err.message || "Could not record reading", { tone: "danger" });
  }
}

export async function syncHealthNow(btn = null) {
  if (btn) btn.disabled = true;
  try {
    const res = await apiJson("/api/health-sync", { method: "POST" });
    showToast(
      res.synced_points > 0
        ? `Synced ${res.synced_points} readings from Health`
        : "Health metrics are up to date",
      { tone: "ok" },
    );
    await actions.loadDashboard();
  } catch (err) {
    showToast(err.message || "Could not sync from Health", { tone: "warm" });
  } finally {
    if (btn) btn.disabled = false;
  }
}

// ── Daily Check-In Modal (AI Auto-Tagging + Un-reminded Habits + Quick Tag Add) ──

function checkinUnremindedHabits() {
  const exps = state.dashboard?.analytics?.experiments || [];
  const remindedIds = new Set(
    (state.reminders || [])
      .filter((r) => r.enabled && r.target_id)
      .map((r) => r.target_id),
  );
  return exps.filter((e) => e.status === "playbook" && !remindedIds.has(e.id));
}

function renderDailyCheckinHabits() {
  const wrap = $("daily-checkin-habits-wrap");
  const row = $("daily-checkin-habits-row");
  if (!wrap || !row) return;
  row.replaceChildren();
  const habits = checkinUnremindedHabits();
  if (!habits.length) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;
  const targetDate = state.dailyCheckin.date || state.selectedDate || localDateIso();
  const pendingMap = buildPendingCheckinMap();
  for (const h of habits) {
    const queued = pendingMap.get(`${h.id}:${targetDate}`);
    const effStatus =
      queued !== undefined
        ? queued === "clear"
          ? ""
          : queued
        : targetDate === localDateIso()
          ? h.today_status
          : (h.done_dates || []).includes(targetDate)
            ? "done"
            : "";
    const isDone = effStatus === "done" || effStatus === "partial";
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "chip-btn chip-btn-xs";
    chip.setAttribute("aria-pressed", String(isDone));
    if (isDone) {
      chip.append(tbIcon("check", "sm"), document.createTextNode(h.title));
    } else {
      chip.textContent = h.title;
    }
    chip.addEventListener("click", async () => {
      await toggleExperimentCheckin(h.id, isDone ? "clear" : "done", { dateOverride: targetDate });
      renderDailyCheckinHabits();
    });
    row.append(chip);
  }
}

export function renderDailyCheckinButton() {
  const lbl = $("daily-checkin-btn-label");
  const btn = $("open-daily-checkin-btn");
  if (!lbl || !btn) return;
  const log = state.dashboard?.today_log;
  const sameDay = log && String(log.local_date || "").slice(0, 10) === state.selectedDate;
  const hasCheckin = Boolean(
    sameDay && (String(log.note || "").trim() || (log.context_tags || []).length > 0),
  );
  lbl.textContent = hasCheckin ? "Checked in" : "Daily Check-In";
  btn.setAttribute("aria-label", hasCheckin ? "Checked in — edit Daily Check-In" : "Daily Check-In");
  btn.title = hasCheckin ? "Checked in today — edit Daily Check-In" : "Daily Check-In";
  btn.classList.toggle("is-done", hasCheckin);
}

function visibleTagSuggestions() {
  const existingSlugs = new Set((state.userTags || []).map((t) => t.slug));
  return (state.tagSuggestions || []).filter((s) => s && s.slug && !existingSlugs.has(s.slug));
}

function renderDailyCheckinTags() {
  const wrap = $("daily-checkin-tags-wrap");
  const matchedBox = $("daily-checkin-matched-tags");
  const pickerBox = $("daily-checkin-tag-picker");
  const allBox = $("daily-checkin-all-tags");
  const editBtn = $("daily-checkin-edit-tags-btn");
  const sugWrap = $("daily-checkin-suggestions-wrap");
  const sugRow = $("daily-checkin-suggestions-row");
  if (!wrap || !matchedBox || !pickerBox || !allBox) return;

  const selected = state.dailyCheckin.tags || [];
  const suggestions = visibleTagSuggestions();
  wrap.hidden = selected.length === 0 && !state.dailyCheckin.pickerOpen && suggestions.length === 0;
  if (editBtn) {
    editBtn.setAttribute("aria-expanded", String(Boolean(state.dailyCheckin.pickerOpen)));
  }

  matchedBox.replaceChildren();
  if (!selected.length) {
    const empty = document.createElement("span");
    empty.className = "muted tiny";
    empty.textContent = "No tags matched yet.";
    matchedBox.append(empty);
  } else {
    for (const slug of selected) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip-btn chip-btn-xs";
      chip.setAttribute("aria-pressed", "true");
      chip.textContent = tagLabelFor(slug);
      chip.title = "Tap to remove tag";
      chip.addEventListener("click", () => toggleCheckinTag(slug));
      matchedBox.append(chip);
    }
  }

  pickerBox.hidden = !state.dailyCheckin.pickerOpen;
  if (state.dailyCheckin.pickerOpen) {
    allBox.replaceChildren();
    const selSet = new Set(selected);
    for (const t of state.userTags || []) {
      const isSelected = selSet.has(t.slug);
      const pill = document.createElement("span");
      pill.className = "checkin-tag-pill";
      pill.dataset.selected = String(isSelected);

      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = "checkin-tag-toggle";
      toggleBtn.setAttribute("aria-pressed", String(isSelected));
      toggleBtn.textContent = t.label;
      toggleBtn.addEventListener("click", () => toggleCheckinTag(t.slug));

      const rmBtn = document.createElement("button");
      rmBtn.type = "button";
      rmBtn.className = "btn-chip-close";
      rmBtn.setAttribute("aria-label", `Remove tag ${t.label}`);
      rmBtn.title = `Remove "${t.label}"`;
      rmBtn.append(tbIcon("close", "sm"));
      rmBtn.addEventListener("click", () => removeTagFromPicker(t));

      pill.append(toggleBtn, rmBtn);
      allBox.append(pill);
    }

    if (sugWrap && sugRow) {
      sugRow.replaceChildren();
      if (!suggestions.length) {
        sugWrap.hidden = true;
      } else {
        sugWrap.hidden = false;
        for (const sug of suggestions) {
          const chip = document.createElement("button");
          chip.type = "button";
          chip.className = "tb-chip checkin-suggestion-chip";
          chip.dataset.suggestedSlug = sug.slug;
          const labelText = sug.label || tagLabelFor(sug.slug);
          chip.setAttribute("aria-label", `Add tag ${labelText}`);
          chip.title = sug.count
            ? `Seen ${sug.count}× in recent notes — tap to add`
            : "Tap to add tag";
          const lbl = document.createElement("span");
          lbl.textContent = labelText;
          chip.append(tbIcon("plus", "sm"), lbl);
          chip.addEventListener("click", () => addSuggestedTagFromCheckin(sug, chip));
          sugRow.append(chip);
        }
      }
    }
  }
}

async function addSuggestedTagFromCheckin(sug, btn = null) {
  if (!sug || !sug.slug) return;
  const label = String(sug.label || tagLabelFor(sug.slug)).trim();
  if (!label) return;
  const existing = (state.userTags || []).find((t) => t.slug === sug.slug);
  if (existing) {
    if (!state.dailyCheckin.tags.includes(existing.slug)) {
      await toggleCheckinTag(existing.slug);
    }
    return;
  }
  if (btn) btn.disabled = true;
  try {
    const res = await apiJson("/api/tags", {
      method: "POST",
      body: JSON.stringify({
        label,
        slug: sug.slug,
        category: sug.category || "context",
      }),
    });
    const createdTag = res?.tag;
    const createdSlug = createdTag?.slug || sug.slug;
    if (createdTag && !(state.userTags || []).some((t) => t.slug === createdSlug)) {
      state.userTags = [...(state.userTags || []), createdTag];
    }
    state.tagSuggestions = (state.tagSuggestions || []).filter((s) => s.slug !== sug.slug);
    if (createdSlug && !state.dailyCheckin.tags.includes(createdSlug)) {
      await toggleCheckinTag(createdSlug);
    } else {
      await actions.loadDashboard();
      renderDailyCheckinTags();
    }
    showToast(`Added tag "${label}"`, { tone: "ok" });
  } catch (err) {
    if (btn) btn.disabled = false;
    showToast(err.message || "Could not add tag", { tone: "danger" });
  }
}

async function toggleCheckinTag(slug) {
  const cur = new Set(state.dailyCheckin.tags || []);
  if (cur.has(slug)) cur.delete(slug);
  else cur.add(slug);
  state.dailyCheckin.tags = [...cur];
  renderDailyCheckinTags();
  try {
    await apiJson(`/api/daily/${encodeURIComponent(state.dailyCheckin.date)}`, {
      method: "PUT",
      body: JSON.stringify({
        note: $("daily-checkin-note")?.value.trim() || state.dailyCheckin.note || "",
        context_tags: state.dailyCheckin.tags,
      }),
    });
    await actions.loadDashboard();
    renderDailyCheckinTags();
  } catch (err) {
    showToast(err.message || "Could not update tags", { tone: "danger" });
  }
}

async function removeTagFromPicker(tag) {
  if (!tag || !tag.slug) return;
  const slug = tag.slug;
  const label = tag.label || tagLabelFor(slug);
  const category = tag.category || "context";
  const wasSelected = (state.dailyCheckin.tags || []).includes(slug);
  state.userTags = (state.userTags || []).filter((t) => t.slug !== slug);
  if (wasSelected) {
    state.dailyCheckin.tags = state.dailyCheckin.tags.filter((s) => s !== slug);
  }
  renderDailyCheckinTags();
  try {
    await apiJson(`/api/tags/${encodeURIComponent(slug)}`, { method: "DELETE" });
    if (wasSelected) {
      await apiJson(`/api/daily/${encodeURIComponent(state.dailyCheckin.date)}`, {
        method: "PUT",
        body: JSON.stringify({
          note: $("daily-checkin-note")?.value.trim() || state.dailyCheckin.note || "",
          context_tags: state.dailyCheckin.tags,
        }),
      });
    }
    await actions.loadDashboard();
    renderDailyCheckinTags();
    showToast(`Removed tag "${label}"`, {
      tone: "warm",
      onUndo: async () => {
        await apiJson("/api/tags", {
          method: "POST",
          body: JSON.stringify({ label, slug, category }),
        });
        if (wasSelected) {
          const nextTags = [...new Set([...(state.dailyCheckin.tags || []), slug])];
          state.dailyCheckin.tags = nextTags;
          await apiJson(`/api/daily/${encodeURIComponent(state.dailyCheckin.date)}`, {
            method: "PUT",
            body: JSON.stringify({
              note: $("daily-checkin-note")?.value.trim() || state.dailyCheckin.note || "",
              context_tags: nextTags,
            }),
          });
        }
        await actions.loadDashboard();
        renderDailyCheckinTags();
      },
    });
  } catch (err) {
    await actions.loadDashboard();
    renderDailyCheckinTags();
    showToast(err.message || "Could not remove tag", { tone: "danger" });
  }
}

async function addInlineTagFromCheckin() {
  const inp = $("checkin-new-tag-input");
  const label = inp?.value.trim() || "";
  if (!label) return;
  try {
    const res = await apiJson("/api/tags", {
      method: "POST",
      body: JSON.stringify({ label, category: "context" }),
    });
    inp.value = "";
    const createdSlug = res?.tag?.slug || "";
    if (createdSlug && !state.dailyCheckin.tags.includes(createdSlug)) {
      await toggleCheckinTag(createdSlug);
    } else {
      await actions.loadDashboard();
      renderDailyCheckinTags();
    }
    showToast(`Added tag "${label}"`, { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not add tag", { tone: "danger" });
  }
}

export function openDailyCheckinDialog() {
  const d = state.selectedDate || localDateIso();
  const log = state.dashboard?.today_log;
  const sameDay = log && String(log.local_date || "").slice(0, 10) === d;
  state.dailyCheckin = {
    date: d,
    note: sameDay ? String(log.note || "") : "",
    tags: sameDay && Array.isArray(log.context_tags) ? [...log.context_tags] : [],
    pickerOpen: false,
    busy: false,
  };
  const dateEl = $("daily-checkin-date");
  if (dateEl) dateEl.textContent = prettyShortDate(d);
  const noteEl = $("daily-checkin-note");
  if (noteEl) noteEl.value = state.dailyCheckin.note;
  const resEl = $("daily-checkin-result");
  if (resEl) {
    resEl.hidden = true;
    resEl.textContent = "";
  }
  renderDailyCheckinHabits();
  renderDailyCheckinTags();
  openDialog($("daily-checkin-dialog"));
  focusIfFinePointer(noteEl);
}

async function submitDailyCheckin(e) {
  e.preventDefault();
  const note = $("daily-checkin-note")?.value.trim() || "";
  if (!note) {
    showToast("Write a quick note about today first.", { tone: "warm" });
    return;
  }
  const btn = $("daily-checkin-save-btn");
  if (btn) {
    btn.dataset.loading = "true";
    btn.disabled = true;
  }
  try {
    const res = await apiJson("/api/daily-checkin", {
      method: "POST",
      body: JSON.stringify({ text: note, local_date: state.dailyCheckin.date }),
    });
    state.dailyCheckin.note = note;
    state.dailyCheckin.tags = (res.matched_tags || []).map((t) => t.slug);
    if (Array.isArray(res.user_tags)) state.userTags = res.user_tags;
    const resEl = $("daily-checkin-result");
    if (resEl) {
      resEl.textContent = res.summary || "Saved check-in.";
      resEl.hidden = false;
    }
    await actions.loadDashboard();
    renderDailyCheckinHabits();
    renderDailyCheckinTags();
    showToast(res.summary || "Daily check-in saved", { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not save check-in", { tone: "danger" });
  } finally {
    if (btn) {
      btn.dataset.loading = "false";
      btn.disabled = false;
    }
  }
}

// ── Experiment / Habit Check-In & Per-Session Logging ────────────────────────

export async function toggleExperimentCheckin(
  expId,
  nextStatus,
  { dateOverride = "", helpful = "", loggedTime = "", variableNum = null, note = null } = {},
) {
  const todayIso = localDateIso();
  const targetDate = dateOverride || todayIso;
  const isToday = targetDate === todayIso;
  const exp = (state.dashboard?.analytics?.experiments || []).find((e) => e.id === expId);

  if (nextStatus === "clear") {
    try {
      if (!navigator.onLine) throw new TypeError("offline");
      await apiJson(
        `/api/experiments/${encodeURIComponent(expId)}/checkin/${encodeURIComponent(targetDate)}`,
        { method: "DELETE" },
      );
      await actions.loadDashboard();
    } catch (err) {
      if (err instanceof TypeError || !navigator.onLine || (err.status && err.status >= 500)) {
        await enqueueOfflineAction(
          "experiment_checkin",
          { experiment_id: expId, local_date: targetDate, status: "clear" },
          makeClientId("exp"),
        );
        await updateOfflineBadge();
        actions.renderCurrentView();
        actions.updateNavBadges();
        showToast("Cleared check-in offline.", { tone: "warm" });
      } else {
        showToast(err.message || "Could not clear check-in", { tone: "danger" });
      }
    }
    return;
  }

  // Never stamp today's current clock onto past dates during backfill
  const existingRow = (exp?.recent_checkins || []).find((r) => r.date === targetDate) || null;
  const effectiveTime =
    loggedTime !== ""
      ? loggedTime
      : isToday && exp?.track_time && nextStatus !== "skipped"
        ? localTimeHHMM()
        : existingRow?.source === "manual"
          ? existingRow.logged_time || ""
          : "";

  const effectiveNote =
    note !== null ? String(note) : existingRow?.source === "manual" ? existingRow.note || "" : "";

  /** @type {Record<string, any>} */
  const payload = {
    local_date: targetDate,
    status: nextStatus,
    helpful: helpful || "",
    logged_time: nextStatus === "skipped" ? "" : effectiveTime,
    note: effectiveNote,
  };
  if (variableNum !== null && variableNum !== "" && !Number.isNaN(Number(variableNum))) {
    payload.variable_num = Number(variableNum);
  } else if (
    variableNum === null &&
    existingRow?.source === "manual" &&
    existingRow.variable_num != null &&
    nextStatus !== "skipped"
  ) {
    payload.variable_num = Number(existingRow.variable_num);
  }

  try {
    if (!navigator.onLine) throw new TypeError("offline");
    await apiJson(`/api/experiments/${encodeURIComponent(expId)}/checkin`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    await actions.loadDashboard();
  } catch (err) {
    if (err instanceof TypeError || !navigator.onLine || (err.status && err.status >= 500)) {
      await enqueueOfflineAction(
        "experiment_checkin",
        { ...payload, experiment_id: expId },
        makeClientId("exp"),
      );
      await updateOfflineBadge();
      actions.renderCurrentView();
      actions.updateNavBadges();
      showToast("Saved check-in offline.", { tone: "warm" });
    } else {
      showToast(err.message || "Could not save check-in", { tone: "danger" });
    }
  }
}

/**
 * @param {string} expId
 * @param {{ exposure?: string, outcomeNum?: number | string | null, variableNum?: number | string | null, note?: string, metric?: any, dateOverride?: string, timeOverride?: string }} [opts]
 */
export async function logExperimentSession(
  expId,
  {
    exposure = "with",
    outcomeNum = null,
    variableNum = null,
    note = "",
    metric = null,
    dateOverride = "",
    timeOverride = "",
  } = {},
) {
  const num = Number(outcomeNum);
  if (outcomeNum === "" || outcomeNum === null || outcomeNum === undefined || Number.isNaN(num)) {
    showToast("Pick or enter an outcome value first.", { tone: "warm" });
    return;
  }
  const todayIso = localDateIso();
  const dateStr = dateOverride || state.selectedDate || todayIso;
  const isToday = dateStr === todayIso;
  const timeStr = timeOverride || (isToday ? localTimeHHMM() : "");
  const occurredAt = localTimestampIso(dateStr, timeStr || "12:00");
  const expLbl = exposure === "without" ? "Without" : "With";
  const valLbl =
    metric?.type === "scale_1_3"
      ? metric.options?.[String(num)] || `${num}/3`
      : metric
        ? fmtMetricVal(num, metric)
        : String(num);

  const sessionPayload = {
    local_date: dateStr,
    occurred_at: occurredAt,
    time_label: timeStr,
    exposure: exposure === "without" ? "without" : "with",
    outcome_num: num,
    variable_num:
      variableNum !== null && variableNum !== "" && !Number.isNaN(Number(variableNum))
        ? Number(variableNum)
        : null,
    note: String(note || "").trim(),
  };

  try {
    if (!navigator.onLine) throw new TypeError("offline");
    const res = await apiJson(`/api/experiments/${encodeURIComponent(expId)}/sessions`, {
      method: "POST",
      body: JSON.stringify(sessionPayload),
    });
    const createdId = res?.session?.id || "";
    await actions.loadDashboard();
    showToast(`Logged ${expLbl} block · ${metric?.label || "Outcome"}: ${valLbl}`, {
      tone: "ok",
      onUndo: createdId
        ? async () => {
            await apiJson(
              `/api/experiments/${encodeURIComponent(expId)}/sessions/${encodeURIComponent(createdId)}`,
              { method: "DELETE" },
            );
            await actions.loadDashboard();
          }
        : undefined,
    });
  } catch (err) {
    if (err instanceof TypeError || !navigator.onLine || (err.status && err.status >= 500)) {
      await enqueueOfflineAction(
        "experiment_session",
        { ...sessionPayload, experiment_id: expId },
        makeClientId("ses"),
      );
      await updateOfflineBadge();
      actions.renderCurrentView();
      actions.updateNavBadges();
      showToast(`Saved ${expLbl} block offline`, { tone: "warm" });
    } else {
      showToast(err.message || "Could not log session", { tone: "danger" });
    }
  }
}

export async function deleteExperimentSession(expId, sessionId) {
  try {
    await apiJson(
      `/api/experiments/${encodeURIComponent(expId)}/sessions/${encodeURIComponent(sessionId)}`,
      { method: "DELETE" },
    );
    showToast("Removed session", { tone: "warm" });
    await actions.loadDashboard();
  } catch (err) {
    showToast(err.message || "Could not remove session", { tone: "danger" });
  }
}

export function wireLogCaptureEvents() {
  $("open-daily-checkin-btn")?.addEventListener("click", openDailyCheckinDialog);
  $("daily-checkin-form")?.addEventListener("submit", submitDailyCheckin);
  $("daily-checkin-edit-tags-btn")?.addEventListener("click", () => {
    state.dailyCheckin.pickerOpen = !state.dailyCheckin.pickerOpen;
    renderDailyCheckinTags();
  });
  $("checkin-new-tag-btn")?.addEventListener("click", addInlineTagFromCheckin);
  $("checkin-new-tag-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      addInlineTagFromCheckin();
    }
  });
  $("daily-checkin-talk-btn")?.addEventListener("click", () => {
    const note = $("daily-checkin-note")?.value.trim() || state.dailyCheckin.note || "";
    closeDialog($("daily-checkin-dialog"), "");
    const prompt = note
      ? `Here's my check-in for today: "${note}". Help me spot any patterns or small adjustments worth trying.`
      : "Let's do a quick daily check-in — ask me 1–2 brief questions about how today went.";
    actions.openAdvisorWithPrompt(prompt);
  });
}
