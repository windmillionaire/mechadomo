/* Schedule — Tab 4 (SCHEDULE-3): 14/30-Day Capacity Calibration, Structured Routine Presets & Tag Palette */

import {
  ariaNotify,
  closeDialog,
  confirmDialog,
  createCardActions,
  createQueryEpoch,
  disableAutofill,
  focusIfFinePointer,
  openDialog,
  showToast,
  showUndoToast,
  tbIcon,
} from "toolbox-ui";
import { apiFetch } from "../api.js";
import { $, allLoadedTasks, formatMins, formatShortDay } from "../dom.js";
import { loadBoard, runtime, state } from "../state.js";
import { collectKnownTags, createTagChipInput } from "../tag_input.js";

const WD_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const WD_FULL_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const WD_LETTERS = ["M", "T", "W", "T", "F", "S", "S"];

const rhythmEpoch = createQueryEpoch();

let _routineTagsDirty = false;
let _lastSyncedProfileTagsKey = "";

/** @type {Array<{ title: string, days: number[], start_time: string, end_time: string, note: string }>} */
let _presetAnchorsDraft = [];

/**
 * Format a sorted weekday index list (0=Mon..6=Sun) compactly (e.g., "Mon–Fri", "Tue, Thu", "Daily").
 * @param {number[]} days
 * @returns {string}
 */
export function formatAnchorDays(days) {
  const uniq = Array.from(
    new Set((days || []).map(Number).filter((d) => Number.isInteger(d) && d >= 0 && d <= 6)),
  ).sort((a, b) => a - b);
  if (uniq.length === 0) return "No days";
  if (uniq.length === 7) return "Daily";
  if (uniq.length === 5 && uniq[0] === 0 && uniq[4] === 4) return "Mon–Fri";
  if (uniq.length === 2 && uniq[0] === 5 && uniq[1] === 6) return "Sat–Sun";
  return uniq.map((d) => WD_NAMES[d]).join(", ");
}

/**
 * Format a structured anchor for preset summaries & previews (mirrors `compute_day_capacity`).
 * @param {{ title?: string, days?: number[], start_time?: string, end_time?: string }} anc
 * @param {{ includeDays?: boolean }} [opts]
 * @returns {string}
 */
export function formatAnchorLabel(anc, { includeDays = true } = {}) {
  const title = String(anc?.title || "").trim();
  if (!title) return "";
  const timeSpan =
    anc.start_time && anc.end_time
      ? `${anc.start_time}–${anc.end_time}`
      : anc.start_time
        ? String(anc.start_time)
        : "";
  const metaParts = [];
  if (includeDays && Array.isArray(anc.days) && anc.days.length) {
    metaParts.push(formatAnchorDays(anc.days));
  }
  if (timeSpan) metaParts.push(timeSpan);
  return metaParts.length ? `${title} (${metaParts.join(" · ")})` : title;
}

/**
 * Compute net usable minutes from raw minutes and buffer_pct (mirrors `compute_day_capacity`).
 * @param {number} rawMins
 * @param {number} bufferPct
 * @returns {number}
 */
export function computeNetUsableMins(rawMins, bufferPct) {
  const raw = Math.max(0, Number(rawMins) || 0);
  if (raw === 0) return 0;
  const buf = Math.max(0, Math.min(50, Number(bufferPct) || 0));
  return Math.max(15, Math.round((raw * (100 - buf)) / 100));
}

export function initRoutineTagInput() {
  if (runtime.routineTagInput) return runtime.routineTagInput;
  const widget = $("prof-tags-widget");
  if (!widget) return null;
  runtime.routineTagInput = createTagChipInput(widget, {
    maxTags: 16,
    maxTagLength: 32,
    onChange: () => {
      _routineTagsDirty = true;
    },
    onLimitReached: (limit) => {
      showToast(`Up to ${limit} tags allowed.`, { tone: "warn" });
    },
  });
  return runtime.routineTagInput;
}

// ── 14/30-Day Capacity Calibration (SCHEDULE-3) ──────────────────────────────

export async function loadRhythm({ days = state.rhythmDays, silent = true } = {}) {
  const cleanDays = Number(days) === 30 ? 30 : 14;
  state.rhythmDays = cleanDays;
  state.rhythmLoading = true;
  const token = rhythmEpoch.next();
  try {
    const data = await apiFetch(`/api/rhythm?days=${cleanDays}`, { signal: token.signal });
    if (!token.isCurrent()) return;
    state.rhythmData = data;
    state.rhythmLoading = false;
    // Pick an informative initial weekday if current selection has no data
    const wds = Array.isArray(data?.weekdays) ? data.weekdays : [];
    const curSel = wds[state.rhythmSelectedWd];
    if (wds.length === 7 && (!curSel || !curSel.has_data)) {
      const firstActive = wds.find((w) => w.has_data);
      if (firstActive) state.rhythmSelectedWd = firstActive.weekday;
    }
    renderRhythmCard();
  } catch (err) {
    if (err?.name === "AbortError") return;
    if (!token.isCurrent()) return;
    state.rhythmLoading = false;
    if (!silent) {
      showToast(err.message || "Could not load capacity calibration.", { tone: "danger" });
    }
    renderRhythmCard();
  }
}

export function renderRhythmCard() {
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-rhythm-days]"))) {
    btn.setAttribute("aria-pressed", String(Number(btn.dataset.rhythmDays) === Number(state.rhythmDays)));
  }

  const statsEl = $("rhythm-stats-grid");
  const chartEl = $("rhythm-chart");
  const inspectEl = $("rhythm-inspect");
  const calibBar = $("rhythm-calib-bar");
  const calibText = $("rhythm-calib-text");
  const applyBtn = $("rhythm-apply-btn");
  const droppedDetails = $("rhythm-dropped-details");
  const droppedSummary = $("rhythm-dropped-summary");
  const droppedList = $("rhythm-dropped-list");

  const data = state.rhythmData;
  if (!data) {
    if (calibText) {
      calibText.textContent = state.rhythmLoading
        ? "Loading recent rhythm..."
        : "Open Routine to review recent completed capacity.";
    }
    if (applyBtn) applyBtn.hidden = true;
    return;
  }

  const weekdays = Array.isArray(data.weekdays) ? data.weekdays : [];
  const tier = data.tier_completion || {};
  const avgDone = Number(data.avg_completed_mins || 0);
  const avgTarget = Number(data.avg_target_usable_mins || 0);
  const pctOfTarget = avgTarget > 0 ? Math.round((avgDone / avgTarget) * 100) : 0;

  if (statsEl) {
    statsEl.replaceChildren();
    const mkTile = (label, primaryText, secondaryText = "") => {
      const tile = document.createElement("div");
      tile.className = "rhythm-stat-tile";
      const lbl = document.createElement("span");
      lbl.className = "tiny muted";
      lbl.textContent = label;
      const val = document.createElement("span");
      val.className = "rhythm-stat-val num";
      val.append(document.createTextNode(primaryText));
      if (secondaryText) {
        const sub = document.createElement("span");
        sub.className = "tiny muted";
        sub.textContent = ` ${secondaryText}`;
        val.append(sub);
      }
      tile.append(lbl, val);
      return tile;
    };

    const fmtRate = (k) => (tier[k]?.rate_pct != null ? `${tier[k].rate_pct}%` : "—");
    statsEl.append(
      mkTile(
        "Avg Completed / Day",
        data.active_days_count > 0 ? formatMins(avgDone) : "—",
        data.active_days_count > 0 && avgTarget > 0 ? `/ ${formatMins(avgTarget)} (${pctOfTarget}%)` : "no active days",
      ),
      mkTile(
        "Completion by Tier",
        `Must ${fmtRate("must")} · Should ${fmtRate("should")} · Want ${fmtRate("want")}`,
      ),
      mkTile(
        "Rollover Friction",
        String(Number(data.rollover_friction_count || 0)),
        `item${Number(data.rollover_friction_count || 0) === 1 ? "" : "s"} rolled 2x+`,
      ),
    );
  }

  // 7-Day Pure-CSS Column Chart (compositor scaleY transforms)
  if (chartEl) {
    chartEl.replaceChildren();
    const maxVal = Math.max(
      120,
      ...weekdays.map((w) => Math.max(w.avg_planned_mins || 0, w.avg_completed_mins || 0, w.current_usable_mins || 0)),
    );

    weekdays.forEach((w, idx) => {
      const plannedRatio = Math.min(1, Math.max(0, (w.avg_planned_mins || 0) / maxVal));
      const actualRatio = Math.min(1, Math.max(0, (w.avg_completed_mins || 0) / maxVal));
      const targetPct = Math.min(96, Math.max(0, Math.round(((w.current_usable_mins || 0) / maxVal) * 100)));
      const strain = w.has_data && (w.avg_planned_mins || 0) - (w.avg_completed_mins || 0) >= 35;

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "day-bar-col";
      btn.setAttribute("aria-pressed", String(state.rhythmSelectedWd === idx));
      btn.setAttribute(
        "aria-label",
        `${w.name}: ${w.has_data ? `${formatMins(w.avg_completed_mins)} completed of ${formatMins(w.current_usable_mins)} target` : "no data"}`,
      );

      const track = document.createElement("div");
      track.className = "bar-track";

      const barPlanned = document.createElement("div");
      barPlanned.className = "bar-planned";
      barPlanned.style.setProperty("--bar-scale", String(plannedRatio));

      const barActual = document.createElement("div");
      barActual.className = `bar-actual${strain ? " is-strain" : ""}`;
      barActual.style.setProperty("--bar-scale", String(actualRatio));

      const targetLine = document.createElement("div");
      targetLine.className = "bar-target-line";
      targetLine.style.setProperty("--target-bottom", `${targetPct}%`);

      track.append(barPlanned, barActual, targetLine);

      const dayLbl = document.createElement("span");
      dayLbl.className = "bar-day-lbl";
      dayLbl.textContent = w.name;

      const valLbl = document.createElement("span");
      valLbl.className = "bar-val-lbl num";
      valLbl.textContent = w.has_data ? formatMins(w.avg_completed_mins) : "—";

      btn.append(track, dayLbl, valLbl);
      btn.addEventListener("click", () => {
        state.rhythmSelectedWd = idx;
        renderRhythmCard();
      });
      chartEl.append(btn);
    });
  }

  // Selected weekday inspection readout with CORE-4 `.tb-delta*`
  if (inspectEl && weekdays[state.rhythmSelectedWd]) {
    const cur = weekdays[state.rhythmSelectedWd];
    inspectEl.replaceChildren();

    const left = document.createElement("span");
    const strong = document.createElement("strong");
    strong.textContent = `${cur.name}: `;
    if (cur.has_data) {
      left.append(
        strong,
        document.createTextNode(
          `Avg ${formatMins(cur.avg_completed_mins)} completed · ${formatMins(cur.avg_planned_mins)} planned · Target ${formatMins(cur.current_usable_mins)}`,
        ),
      );
    } else {
      left.append(
        strong,
        document.createTextNode(
          `No scheduled tasks in the last ${data.days_window} days · Target ${formatMins(cur.current_usable_mins)}`,
        ),
      );
    }

    const right = document.createElement("div");
    right.className = "rhythm-inspect-badges";

    if (cur.has_data) {
      const gap = cur.avg_completed_mins - cur.current_usable_mins;
      const delta = document.createElement("span");
      if (gap >= 10) {
        delta.className = "tb-delta tb-delta-pos";
        delta.textContent = `+${formatMins(gap)} vs target`;
      } else if (gap <= -10) {
        delta.className = "tb-delta tb-delta-neg";
        delta.textContent = `-${formatMins(Math.abs(gap))} vs target`;
      } else {
        delta.className = "tb-delta tb-delta-flat";
        delta.textContent = "On target";
      }
      right.append(delta);

      if (cur.rollover_count > 0) {
        const roll = document.createElement("span");
        roll.className = `badge num${cur.rollover_count >= 2 ? " badge-warn" : ""}`;
        roll.textContent = `${cur.rollover_count} rollover${cur.rollover_count === 1 ? "" : "s"}`;
        right.append(roll);
      }
    }

    inspectEl.append(left, right);
  }

  // Calibration suggestion bar
  if (calibBar && calibText && applyBtn) {
    calibText.textContent = data.summary || "";
    const canApply = Boolean(data.has_calibration_delta && state.activePreset?.id);
    applyBtn.hidden = !canApply;
    calibBar.classList.toggle("is-quiet", !canApply);
  }

  // Recently dropped tasks disclosure
  const dropped = Array.isArray(data.dropped_tasks) ? data.dropped_tasks : [];
  if (droppedDetails && droppedSummary && droppedList) {
    droppedDetails.hidden = dropped.length === 0;
    droppedSummary.textContent = `Recently dropped tasks (${dropped.length}) — restore to Backlog if needed`;
    droppedList.replaceChildren();
    for (const t of dropped) {
      const row = document.createElement("div");
      row.className = "dropped-row";

      const info = document.createElement("div");
      info.className = "dropped-row-info";
      const title = document.createElement("strong");
      title.textContent = t.title;
      const meta = document.createElement("span");
      meta.className = "muted tiny num";
      const when = t.scheduled_date ? formatShortDay(t.scheduled_date, state.today) : String(t.updated_at || "").slice(0, 10);
      meta.textContent = `${formatMins(t.est_minutes)}${when ? ` · ${when}` : ""}`;
      info.append(title, meta);

      const restoreBtn = document.createElement("button");
      restoreBtn.type = "button";
      restoreBtn.className = "btn btn-secondary btn-sm";
      const rSpan = document.createElement("span");
      rSpan.textContent = "Restore to Backlog";
      restoreBtn.append(rSpan);
      restoreBtn.addEventListener("click", async () => {
        restoreBtn.disabled = true;
        try {
          await apiFetch(`/api/tasks/${encodeURIComponent(t.id)}`, {
            method: "PATCH",
            body: { status: "todo", scheduled_date: "" },
          });
          await Promise.all([loadBoard({ silent: true }), loadRhythm({ silent: true })]);
          showToast(`Restored "${t.title}" to Backlog.`, { tone: "ok" });
        } catch (err) {
          restoreBtn.disabled = false;
          showToast(err.message || "Could not restore task.", { tone: "danger" });
        }
      });

      row.append(info, restoreBtn);
      droppedList.append(row);
    }
  }
}

export async function applySuggestedCalibration() {
  const data = state.rhythmData;
  const preset = state.activePreset;
  if (!data?.suggested_weekday_mins || !preset?.id) return;

  const prevWeekdayMins = { ...preset.weekday_mins };
  const nextWeekdayMins = { ...data.suggested_weekday_mins };

  try {
    await apiFetch(`/api/presets/${encodeURIComponent(preset.id)}`, {
      method: "PATCH",
      body: { weekday_mins: nextWeekdayMins },
    });
    await Promise.all([loadBoard({ silent: true }), loadRhythm({ silent: true })]);
    showUndoToast(`Updated ${preset.name} weekday targets from recent rhythm.`, {
      tone: "ok",
      durationMs: 5000,
      onUndo: async () => {
        try {
          await apiFetch(`/api/presets/${encodeURIComponent(preset.id)}`, {
            method: "PATCH",
            body: { weekday_mins: prevWeekdayMins },
          });
          await Promise.all([loadBoard({ silent: true }), loadRhythm({ silent: true })]);
          ariaNotify(`Restored previous weekday targets on ${preset.name}.`);
        } catch (undoErr) {
          showToast(undoErr.message || "Could not revert routine targets.", { tone: "danger" });
        }
      },
    });
  } catch (err) {
    showToast(err.message || "Could not apply suggested minutes.", { tone: "danger" });
  }
}

/**
 * Format minutes concisely for range summaries (e.g., 150 -> "2.5h", 240 -> "4h", 45 -> "45m").
 * @param {number} mins
 * @returns {string}
 */
function formatCompactRangeMins(mins) {
  const m = Math.max(0, Math.round(Number(mins) || 0));
  if (m === 0) return "Off";
  if (m < 60) return `${m}m`;
  if (m % 60 === 0) return `${m / 60}h`;
  const hrs = Number((m / 60).toFixed(1));
  return `${hrs}h`;
}

/**
 * Summarize a 7-weekday preset into 1 or 2 clean mobile-friendly blocks (Daily, Mon–Fri / Sat–Sun, or Mon–Thu / Fri–Sun).
 * @param {Record<string, number>} weekdayMins
 * @param {number} bufferPct
 * @returns {Array<{ label: string, rawText: string, netText: string, isOff: boolean }>}
 */
export function summarizePresetWeekGroups(weekdayMins, bufferPct) {
  const wd = weekdayMins || {};
  const raws = [];
  for (let i = 0; i < 7; i += 1) {
    raws.push(Math.max(0, Number(wd[String(i)] ?? 240) || 0));
  }
  const buildGroup = (label, indices) => {
    const vals = indices.map((i) => raws[i]);
    const minRaw = Math.min(...vals);
    const maxRaw = Math.max(...vals);
    const nets = vals.map((v) => computeNetUsableMins(v, bufferPct));
    const minNet = Math.min(...nets);
    const maxNet = Math.max(...nets);
    if (minRaw === maxRaw) {
      return {
        label,
        rawText: minRaw === 0 ? "Day off" : `${formatMins(minRaw)} raw`,
        netText: minRaw === 0 ? "0m net" : `${formatMins(minNet)} net`,
        isOff: minRaw === 0,
      };
    }
    return {
      label,
      rawText: `${formatCompactRangeMins(minRaw)}–${formatCompactRangeMins(maxRaw)} raw`,
      netText: `${formatCompactRangeMins(minNet)}–${formatCompactRangeMins(maxNet)} net`,
      isOff: false,
    };
  };

  if (raws.every((v) => v === raws[0])) {
    return [buildGroup("Daily", [0, 1, 2, 3, 4, 5, 6])];
  }
  const monFriSame = raws.slice(0, 5).every((v) => v === raws[0]);
  const satSunSame = raws[5] === raws[6];
  if (monFriSame && satSunSame) {
    return [
      buildGroup("Mon – Fri", [0, 1, 2, 3, 4]),
      buildGroup("Sat – Sun", [5, 6]),
    ];
  }
  return [
    buildGroup("Mon – Thu", [0, 1, 2, 3]),
    buildGroup("Fri – Sun", [4, 5, 6]),
  ];
}

// ── Routine Presets List & Structured Anchor Editor ──────────────────────────

export async function deletePresetWithConfirm(preset) {
  if (!preset?.id || state.presets.length <= 1) return false;
  const ok = await confirmDialog({
    title: `Delete "${preset.name}"?`,
    message: "Your scheduled tasks will stay intact.",
    confirmLabel: "Delete",
    danger: true,
  });
  if (!ok) return false;
  try {
    await apiFetch(`/api/presets/${encodeURIComponent(preset.id)}`, { method: "DELETE" });
    await loadBoard({ silent: true });
    if (state.activeTab === "routine") loadRhythm({ silent: true });
    showToast("Routine deleted.", { tone: "ok" });
    return true;
  } catch (err) {
    showToast(err.message || "Could not delete routine.", { tone: "danger" });
    return false;
  }
}

export function renderRoutineView() {
  renderRhythmCard();

  const grid = $("presets-grid");
  if (grid) {
    grid.replaceChildren();
    const canDelete = state.presets.length > 1;
    for (const preset of state.presets) {
      const isActive = preset.id === state.profile?.active_preset_id;
      const card = document.createElement("article");
      card.className = `preset-card${isActive ? " active" : ""}`;

      const body = document.createElement("div");
      body.className = "preset-card-body";

      const head = document.createElement("div");
      head.className = "preset-card-head";
      const name = document.createElement("strong");
      name.textContent = preset.name;
      const badge = document.createElement("span");
      badge.className = isActive ? "badge badge-must" : "badge";
      const badgeFull = document.createElement("span");
      badgeFull.className = "lbl-full";
      badgeFull.textContent = isActive ? `Active · ${preset.buffer_pct}% Buffer` : `${preset.buffer_pct}% Buffer`;
      const badgeShort = document.createElement("span");
      badgeShort.className = "lbl-short";
      badgeShort.setAttribute("aria-hidden", "true");
      badgeShort.textContent = isActive ? `Active · ${preset.buffer_pct}% buf` : `${preset.buffer_pct}% buf`;
      badge.append(badgeFull, badgeShort);
      head.append(name, badge);

      // All 7 weekdays strip (raw & net usable)
      const wd = preset.weekday_mins || {};
      const weekStrip = document.createElement("div");
      weekStrip.className = "preset-week-strip";
      for (let i = 0; i < 7; i += 1) {
        const raw = Number(wd[String(i)] ?? 240);
        const net = computeNetUsableMins(raw, preset.buffer_pct);
        const cell = document.createElement("div");
        cell.className = `preset-wd-cell${raw === 0 ? " is-off" : ""}`;
        const dLbl = document.createElement("span");
        dLbl.className = "muted";
        dLbl.textContent = WD_NAMES[i];
        const rLbl = document.createElement("strong");
        rLbl.className = "num";
        rLbl.textContent = raw === 0 ? "Off" : formatMins(raw);
        const nLbl = document.createElement("span");
        nLbl.className = "tiny muted num";
        nLbl.textContent = raw === 0 ? "0m" : `${formatMins(net)} net`;
        cell.append(dLbl, rLbl, nLbl);
        weekStrip.append(cell);
      }

      // Grouped Weekday/Weekend summary blocks (shown on mobile <= 640px)
      const groupsWrap = document.createElement("div");
      groupsWrap.className = "preset-week-groups";
      const groups = summarizePresetWeekGroups(wd, preset.buffer_pct);
      if (groups.length === 1) groupsWrap.classList.add("is-single");
      for (const grp of groups) {
        const box = document.createElement("div");
        box.className = `preset-group-box${grp.isOff ? " is-off" : ""}`;
        const gLbl = document.createElement("span");
        gLbl.className = "tiny muted";
        gLbl.textContent = grp.label;
        const gVal = document.createElement("strong");
        gVal.className = "preset-group-val num";
        gVal.textContent = `${grp.rawText} · ${grp.netText}`;
        box.append(gLbl, gVal);
        groupsWrap.append(box);
      }

      const anc = document.createElement("div");
      anc.className = "muted tiny preset-anchors-summary";
      const formattedAnchors = (preset.anchors || [])
        .map((a) => formatAnchorLabel(a, { includeDays: true }))
        .filter(Boolean);
      anc.textContent = formattedAnchors.length
        ? `Fixed: ${formattedAnchors.join(" · ")}`
        : "No fixed recurring blocks";

      body.append(head, weekStrip, groupsWrap, anc);

      let activeMeta = null;
      if (isActive) {
        activeMeta = document.createElement("span");
        activeMeta.className = "preset-active-meta";
        const activeTxt = document.createElement("span");
        activeTxt.textContent = "Current routine";
        activeMeta.append(tbIcon("check", "sm"), activeTxt);
      }

      /** @type {import("toolbox-ui").ActionMenuItem[]} */
      const presetOverflow = [
        {
          label: "Edit",
          icon: "edit",
          onSelect: () => openPresetDialog(preset),
        },
      ];
      if (canDelete) {
        presetOverflow.push(
          { divider: true },
          {
            label: "Delete",
            icon: "trash",
            tone: "danger",
            onSelect: () => {
              void deletePresetWithConfirm(preset);
            },
          },
        );
      }

      const actions = createCardActions({
        ariaLabel: `Actions for ${preset.name}`,
        moreLabel: `More actions for ${preset.name}`,
        meta: activeMeta,
        primary: isActive
          ? []
          : [
              {
                label: "Switch to this",
                variant: "primary",
                onClick: async (_ev, btn) => {
                  btn.disabled = true;
                  try {
                    await apiFetch(`/api/presets/${encodeURIComponent(preset.id)}/activate`, {
                      method: "POST",
                    });
                    await loadBoard({ silent: true });
                    if (state.activeTab === "routine") loadRhythm({ silent: true });
                    showToast(`Switched routine to ${preset.name}.`, { tone: "ok" });
                  } catch (err) {
                    btn.disabled = false;
                    showToast(err.message || "Could not switch routine.", { tone: "danger" });
                  }
                },
              },
            ],
        overflow: presetOverflow,
      });

      card.append(body, actions);
      grid.append(card);
    }
  }

  const tagCtrl = initRoutineTagInput();
  if (tagCtrl) {
    tagCtrl.setSuggestions(collectKnownTags(state, allLoadedTasks(), { includeDefaults: true }));
    if (state.profile) {
      const serverTags = state.profile.tags || [];
      const serverKey = JSON.stringify(serverTags);
      if (!_routineTagsDirty || serverKey !== _lastSyncedProfileTagsKey) {
        tagCtrl.setTags(serverTags);
        _lastSyncedProfileTagsKey = serverKey;
        _routineTagsDirty = false;
      }
    }
  }
}

export function updatePresetDialogNetPreviews() {
  const buf = Math.max(0, Math.min(50, Number($("pd-buffer")?.value) || 0));
  for (let i = 0; i < 7; i += 1) {
    const inp = $(`pd-wd-${i}`);
    const out = $(`pd-wd-net-${i}`);
    if (!inp || !out) continue;
    const raw = Math.max(0, Math.min(720, Number(inp.value) || 0));
    out.textContent = raw === 0 ? "Day off" : `${formatMins(computeNetUsableMins(raw, buf))} net`;
  }
}

function renderPresetAnchorPreview() {
  const preview = $("pd-anchor-preview");
  if (!preview) return;
  preview.replaceChildren();

  let any = false;
  for (let dIdx = 0; dIdx < 7; dIdx += 1) {
    const hits = _presetAnchorsDraft
      .filter((a) => a.title.trim() && a.days.includes(dIdx))
      .map((a) => formatAnchorLabel(a, { includeDays: false }))
      .filter(Boolean);
    if (!hits.length) continue;
    any = true;
    const item = document.createElement("span");
    const dayStrong = document.createElement("strong");
    dayStrong.textContent = `${WD_NAMES[dIdx]}: `;
    item.append(dayStrong, document.createTextNode(hits.join(", ")));
    preview.append(item);
  }
  if (!any) {
    const empty = document.createElement("span");
    empty.textContent = "No fixed commitments scheduled on any weekday.";
    preview.append(empty);
  }
}

function renderPresetAnchorRows({ focusIndex = -1 } = {}) {
  const rowsWrap = $("pd-anchor-rows");
  if (!rowsWrap) return;
  rowsWrap.replaceChildren();

  if (!_presetAnchorsDraft.length) {
    const hint = document.createElement("div");
    hint.className = "muted tiny anchor-empty-hint";
    hint.textContent = "Add recurring blocks like school, work, or practice.";
    rowsWrap.append(hint);
    renderPresetAnchorPreview();
    return;
  }

  /** @type {HTMLInputElement | null} */
  let focusTarget = null;

  _presetAnchorsDraft.forEach((anc, idx) => {
    const row = document.createElement("div");
    row.className = "anchor-row";

    const titleInp = disableAutofill(document.createElement("input"));
    titleInp.type = "text";
    titleInp.className = "tb-input anchor-title-input";
    titleInp.value = anc.title;
    titleInp.maxLength = 120;
    titleInp.placeholder = "Commitment title";
    titleInp.setAttribute("aria-label", "Commitment title");
    titleInp.addEventListener("input", () => {
      anc.title = titleInp.value;
      renderPresetAnchorPreview();
    });
    if (idx === focusIndex) focusTarget = titleInp;

    const wdWrap = document.createElement("div");
    wdWrap.className = "wd-pills";
    wdWrap.setAttribute("role", "group");
    wdWrap.setAttribute("aria-label", `Days for ${anc.title || "commitment"}`);

    WD_LETTERS.forEach((ltr, dIdx) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "wd-pill";
      b.textContent = ltr;
      b.setAttribute("aria-label", WD_FULL_NAMES[dIdx]);
      b.setAttribute("aria-pressed", String(anc.days.includes(dIdx)));
      b.addEventListener("click", () => {
        if (anc.days.includes(dIdx)) {
          anc.days = anc.days.filter((x) => x !== dIdx);
        } else {
          anc.days = [...anc.days, dIdx].sort((a, b2) => a - b2);
        }
        b.setAttribute("aria-pressed", String(anc.days.includes(dIdx)));
        renderPresetAnchorPreview();
      });
      wdWrap.append(b);
    });

    const timeWrap = document.createElement("div");
    timeWrap.className = "anchor-time-pair";

    const t1 = disableAutofill(document.createElement("input"));
    t1.type = "time";
    t1.className = "tb-input anchor-time-input";
    t1.value = anc.start_time;
    t1.setAttribute("aria-label", "Start time");
    t1.addEventListener("change", () => {
      anc.start_time = t1.value;
      renderPresetAnchorPreview();
    });

    const sep = document.createElement("span");
    sep.className = "muted tiny";
    sep.setAttribute("aria-hidden", "true");
    sep.textContent = "–";

    const t2 = disableAutofill(document.createElement("input"));
    t2.type = "time";
    t2.className = "tb-input anchor-time-input";
    t2.value = anc.end_time;
    t2.setAttribute("aria-label", "End time");
    t2.addEventListener("change", () => {
      anc.end_time = t2.value;
      renderPresetAnchorPreview();
    });
    timeWrap.append(t1, sep, t2);

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn-icon btn-icon-danger";
    rmBtn.setAttribute("aria-label", `Remove ${anc.title || "commitment"}`);
    rmBtn.append(tbIcon("close"));
    rmBtn.addEventListener("click", () => {
      _presetAnchorsDraft.splice(idx, 1);
      renderPresetAnchorRows();
    });

    row.append(titleInp, wdWrap, timeWrap, rmBtn);
    rowsWrap.append(row);
  });

  renderPresetAnchorPreview();
  if (focusTarget) focusIfFinePointer(focusTarget);
}

export function addPresetAnchorRow() {
  _presetAnchorsDraft.push({
    title: "",
    days: [0, 1, 2, 3, 4],
    start_time: "",
    end_time: "",
    note: "",
  });
  renderPresetAnchorRows({ focusIndex: _presetAnchorsDraft.length - 1 });
}

export function openPresetDialog(preset = null) {
  $("preset-dialog-title").textContent = preset ? "Edit Routine" : "New Routine";
  $("pd-id").value = preset ? preset.id : "";
  $("pd-name").value = preset ? preset.name : "";
  $("pd-buffer").value = String(preset ? preset.buffer_pct : 20);
  const wd = preset?.weekday_mins || {};
  for (let i = 0; i < 7; i += 1) {
    const inp = $(`pd-wd-${i}`);
    if (inp) inp.value = String(wd[String(i)] ?? 240);
  }
  _presetAnchorsDraft = (preset?.anchors || []).map((a) => ({
    title: String(a.title || ""),
    days: Array.isArray(a.days)
      ? Array.from(new Set(a.days.map(Number).filter((d) => Number.isInteger(d) && d >= 0 && d <= 6))).sort((x, y) => x - y)
      : [0, 1, 2, 3, 4],
    start_time: String(a.start_time || ""),
    end_time: String(a.end_time || ""),
    note: String(a.note || ""),
  }));
  updatePresetDialogNetPreviews();
  renderPresetAnchorRows();
  $("pd-delete-btn").hidden = !preset || state.presets.length <= 1;
  openDialog($("preset-dialog"));
}

export async function savePresetDialog(e) {
  e.preventDefault();
  const id = $("pd-id").value.trim();
  const weekday_mins = {};
  for (let i = 0; i < 7; i += 1) {
    weekday_mins[String(i)] = Math.max(0, Math.min(720, Number($(`pd-wd-${i}`).value) || 0));
  }
  const anchors = _presetAnchorsDraft
    .map((a) => ({
      title: String(a.title || "").trim(),
      days: a.days.length ? [...a.days].sort((x, y) => x - y) : [0, 1, 2, 3, 4],
      start_time: String(a.start_time || "").trim(),
      end_time: String(a.end_time || "").trim(),
      note: String(a.note || "").trim(),
    }))
    .filter((a) => Boolean(a.title));

  const payload = {
    name: $("pd-name").value.trim(),
    buffer_pct: Math.max(0, Math.min(50, Number($("pd-buffer").value) || 20)),
    weekday_mins,
    anchors,
  };
  try {
    if (id) {
      await apiFetch(`/api/presets/${encodeURIComponent(id)}`, { method: "PATCH", body: payload });
    } else {
      await apiFetch("/api/presets", { method: "POST", body: { ...payload, activate: true } });
    }
    closeDialog($("preset-dialog"));
    await loadBoard({ silent: true });
    if (state.activeTab === "routine") loadRhythm({ silent: true });
    showToast("Routine saved.", { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not save routine.", { tone: "danger" });
  }
}

export async function saveProfileForm(e) {
  e.preventDefault();
  const tagCtrl = initRoutineTagInput();
  tagCtrl?.commitPending();
  const tags = tagCtrl ? tagCtrl.getTags() : [];
  try {
    const res = await apiFetch("/api/profile", {
      method: "PATCH",
      body: { tags },
    });
    _routineTagsDirty = false;
    if (res?.profile?.tags && tagCtrl) {
      _lastSyncedProfileTagsKey = JSON.stringify(res.profile.tags);
      tagCtrl.setTags(res.profile.tags);
    }
    await loadBoard({ silent: true });
    showToast(tags.length === 0 ? "Restored starter tags." : "Tags saved.", { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not save tags.", { tone: "danger" });
  }
}
