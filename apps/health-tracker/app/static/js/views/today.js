/* Health Tracker — Today Tab Views & Quick Actions */

import { focusIfFinePointer, makeUiIcon, scrollIntoViewSafe, showToast, tbIcon } from "toolbox-ui";
import { startOrOpenDailyCheckin } from "../advisor.js";
import { apiJson, loadAllData } from "../api.js";
import {
  $,
  activeTodayIso,
  beginAppBusy,
  endAppBusy,
  localIsoDate,
  localIsoDatetime,
  setButtonBusy,
  setChipBusy,
  weekdayMetaForIso,
} from "../dom.js";
import {
  formatHabitTimingLine,
  formatQuickRepeatMeta,
  formatSignedInt,
  formatWeight,
  formatWeightDelta,
} from "../format.js";
import { AUTO_RULE_LABELS, state } from "../state.js";

export function renderRegressionWatch(alerts) {
  const card = $("regression-watch-card");
  const list = $("regression-watch-list");
  list.replaceChildren();
  if (!alerts.length) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  for (const al of alerts) {
    const row = document.createElement("div");
    row.className = "regression-row";
    const left = document.createElement("div");
    left.className = "regression-copy";
    const strong = document.createElement("strong");
    strong.textContent = al.title;
    const msg = document.createElement("div");
    msg.className = "muted";
    msg.style.fontSize = "0.82rem";
    msg.textContent = al.message;
    left.append(strong, msg);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-ok btn-sm";
    btn.textContent = "Mark Done";
    btn.setAttribute("aria-label", `Mark "${al.title}" done today`);
    btn.addEventListener("click", () => toggleInterventionToday(al.intervention_id, "done", btn));
    row.append(left, btn);
    list.append(row);
  }
}

export async function quickLogEntryAgain(template, triggerBtn = null) {
  if (!template?.title) return;
  const busyTok = beginAppBusy(`Logging "${template.title}"`, { immediate: true });
  setChipBusy(triggerBtn, true);
  try {
    const created = await apiJson("/api/entries", {
      method: "POST",
      body: JSON.stringify({
        entry_type: template.entry_type || "meal",
        title: template.title,
        meal_slot: template.meal_slot || "",
        tags: Array.isArray(template.tags) ? template.tags : [],
        metrics: template.metrics && typeof template.metrics === "object" ? template.metrics : {},
        local_date: localIsoDate(),
        occurred_at: localIsoDatetime(),
        confidence: "high",
        needs_review: false,
        notes: "",
      }),
    });
    await loadAllData();
    showToast(`Logged "${created.title}"`, {
      tone: "ok",
      durationMs: 5000,
      undoLabel: "Undo",
      onUndo: async () => {
        try {
          await apiJson(`/api/entries/${created.id}`, { method: "DELETE" });
          showToast(`Removed "${created.title}"`, { tone: "info" });
          await loadAllData();
        } catch (err) {
          showToast(`Could not undo: ${err.message}`, { tone: "danger" });
        }
      },
    });
  } catch (err) {
    showToast(`Could not log entry: ${err.message}`, { tone: "danger" });
  } finally {
    setChipBusy(triggerBtn, false);
    endAppBusy(busyTok);
  }
}

export function readDismissedNudges() {
  const key = `health.dismissedNudges.${activeTodayIso()}`;
  try {
    const parsed = JSON.parse(localStorage.getItem(key) || "[]");
    return new Set(Array.isArray(parsed) ? parsed : []);
  } catch {
    return new Set();
  }
}

export function saveDismissedNudge(dismissKey) {
  if (!dismissKey) return;
  const key = `health.dismissedNudges.${activeTodayIso()}`;
  const set = readDismissedNudges();
  set.add(dismissKey);
  try {
    localStorage.setItem(key, JSON.stringify([...set]));
  } catch {
    /* ignore */
  }
}

export function renderEveningCheckinButton(info) {
  const btn = $("evening-checkin-btn");
  const lbl = $("evening-checkin-label");
  if (!btn || !lbl) return;
  const iconEl = btn.querySelector("tb-icon");
  const completed = Boolean(info?.completed);
  const isEvening = Boolean(info?.is_evening);
  btn.classList.remove("btn-primary", "is-done");
  if (completed) {
    if (iconEl) {
      iconEl.setAttribute("name", "check");
      iconEl.removeAttribute("size");
    }
    lbl.textContent = "Checked In";
    btn.classList.add("is-done");
    btn.title = "Reopen today's Evening Check-In thread";
  } else if (isEvening) {
    if (iconEl) {
      iconEl.setAttribute("name", "robot");
      iconEl.setAttribute("size", "md");
    }
    lbl.textContent = "Evening Check-In";
    btn.classList.add("btn-primary");
    btn.title = "Start or resume tonight's guided AI Check-In";
  } else {
    if (iconEl) {
      iconEl.setAttribute("name", "robot");
      iconEl.setAttribute("size", "md");
    }
    lbl.textContent = "Daily Check-In";
    btn.title = "Start a guided AI Check-In for today";
  }
}

export function prefillOmniInput(prefixText) {
  const input = $("omni-input");
  if (!input) return;
  const trimmed = String(prefixText || "");
  if (trimmed) {
    const cur = input.value;
    if (!cur.trim()) {
      input.value = trimmed;
    } else if (!cur.toLowerCase().includes(trimmed.trim().toLowerCase())) {
      input.value = `${cur.trimEnd()}, ${trimmed}`;
    }
  }
  if (focusIfFinePointer(input)) {
    const pos = input.value.length;
    input.setSelectionRange(pos, pos);
  }
  scrollIntoViewSafe(input, { block: "nearest", behavior: "smooth" });
}

export function renderOmniNudges(nudges) {
  const wrap = $("omni-nudges-wrap");
  const container = $("omni-nudges");
  if (!wrap || !container) return;
  container.replaceChildren();
  const dismissed = readDismissedNudges();
  const visible = (Array.isArray(nudges) ? nudges : []).filter(
    (n) => n && n.label && !dismissed.has(n.dismiss_key),
  );
  if (!visible.length) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;

  for (const nudge of visible) {
    const chip = document.createElement("div");
    chip.className = "nudge-chip";
    chip.dataset.tone = nudge.tone || "neutral";

    const actBtn = document.createElement("button");
    actBtn.type = "button";
    actBtn.className = "nudge-chip-action";
    actBtn.title =
      nudge.action === "open_checkin" || nudge.action === "focus_checkin"
        ? "Open AI Advisor Evening Check-In"
        : nudge.action === "log_med_stack"
          ? `1-tap mark ${nudge.label}`
          : `Prefill "${nudge.prefill_text || ""}" in Quick Omni-Log`;

    const dot = document.createElement("span");
    dot.className = "nudge-chip-dot";
    dot.setAttribute("aria-hidden", "true");
    const lbl = document.createElement("span");
    lbl.className = "nudge-chip-label";
    lbl.textContent = nudge.label;
    actBtn.append(dot, lbl);

    actBtn.addEventListener("click", async () => {
      if (nudge.action === "open_checkin" || nudge.action === "focus_checkin") {
        await startOrOpenDailyCheckin();
      } else if (nudge.action === "prefill_omni") {
        prefillOmniInput(nudge.prefill_text || "");
      } else if (nudge.action === "log_med_stack") {
        const busyTok = beginAppBusy(`Logging ${nudge.label}`, { immediate: true });
        setChipBusy(chip, true);
        try {
          const res = await apiJson("/api/meds/log-stack", {
            method: "POST",
            body: JSON.stringify({
              schedule_slot: nudge.med_slot || "morning",
              schedule_day: nudge.med_schedule_day || "",
              local_date: localIsoDate(),
              taken_at: localIsoDatetime(),
            }),
          });
          const created = res.events || [];
          await loadAllData();
          showToast(`Logged ${nudge.label.replace(/\s+due$/i, "")}`, {
            tone: "ok",
            durationMs: 5000,
            undoLabel: created.length ? "Undo" : "",
            onUndo: created.length
              ? async () => {
                  await Promise.all(created.map((ev) => apiJson(`/api/med-events/${ev.id}`, { method: "DELETE" })));
                  await loadAllData();
                }
              : null,
          });
        } catch (err) {
          showToast(`Could not log meds: ${err.message}`, { tone: "danger" });
        } finally {
          setChipBusy(chip, false);
          endAppBusy(busyTok);
        }
      }
    });

    const disBtn = document.createElement("button");
    disBtn.type = "button";
    disBtn.className = "btn-chip-close nudge-chip-dismiss";
    disBtn.setAttribute("aria-label", `Dismiss reminder "${nudge.label}"`);
    disBtn.title = nudge.source === "advisor" ? "Remove reminder" : "Dismiss for today";
    disBtn.append(makeUiIcon("close", "ui-icon-sm"));
    disBtn.addEventListener("click", async () => {
      if (nudge.source === "advisor" && nudge.nudge_note_id) {
        try {
          await apiJson(`/api/nudges/${encodeURIComponent(nudge.nudge_note_id)}`, { method: "DELETE" });
        } catch {
          /* ignore */
        }
      }
      saveDismissedNudge(nudge.dismiss_key);
      chip.remove();
      if (!container.children.length) wrap.hidden = true;
    });

    chip.append(actBtn, disBtn);
    container.append(chip);
  }
}

export function renderFrequentChips(frequent) {
  const wrap = $("frequent-chips-wrap");
  const container = $("frequent-chips");
  if (!wrap || !container) return;
  container.replaceChildren();
  const list = Array.isArray(frequent) ? frequent : [];
  if (!list.length) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;
  for (const item of list) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "frequent-chip";
    btn.dataset.tlType = String(item.entry_type || "meal").toLowerCase();
    const metaTxt = formatQuickRepeatMeta(item);
    btn.title = `1-tap log "${item.title}"${metaTxt ? ` (${metaTxt})` : ""}${item.count > 1 ? ` · logged ${item.count}×` : ""}`;
    btn.setAttribute("aria-label", `Log ${item.title} again`);

    const dot = document.createElement("span");
    dot.className = "tl-type-dot";
    dot.setAttribute("aria-hidden", "true");

    const title = document.createElement("span");
    title.className = "frequent-chip-title";
    title.textContent = item.title;

    btn.append(dot, title);
    if (metaTxt) {
      const meta = document.createElement("span");
      meta.className = "frequent-chip-meta num";
      meta.textContent = metaTxt;
      btn.append(meta);
    }
    if (item.count >= 2) {
      const cnt = document.createElement("span");
      cnt.className = "frequent-chip-count num";
      cnt.textContent = `×${item.count}`;
      btn.append(cnt);
    }
    btn.addEventListener("click", () => quickLogEntryAgain(item, btn));
    container.append(btn);
  }
}

export function renderKpis(kpis, prof) {
  const grid = $("today-kpis");
  grid.replaceChildren();

  const targetBpStr = `${prof.target_bp_sys || 120}/${prof.target_bp_dia || 80}`;
  let bpSub = `Target < ${targetBpStr} mmHg`;
  let bpSubTone = "";
  if (
    kpis.bp_sys_delta_7d_vs_30d !== null &&
    kpis.bp_sys_delta_7d_vs_30d !== undefined &&
    kpis.bp_dia_delta_7d_vs_30d !== null &&
    kpis.bp_dia_delta_7d_vs_30d !== undefined &&
    kpis.bp_sys_30d != null &&
    kpis.bp_dia_30d != null
  ) {
    const sDelta = kpis.bp_sys_delta_7d_vs_30d;
    const dDelta = kpis.bp_dia_delta_7d_vs_30d;
    if (sDelta === 0 && dDelta === 0) {
      bpSub = `Flat vs 30d (${kpis.bp_sys_30d}/${kpis.bp_dia_30d}) · Goal <${targetBpStr}`;
    } else {
      bpSub = `${formatSignedInt(sDelta)}/${formatSignedInt(dDelta)} vs 30d (${kpis.bp_sys_30d}/${kpis.bp_dia_30d}) · Goal <${targetBpStr}`;
      if (sDelta <= -2) bpSubTone = "text-ok";
      else if (sDelta >= 2) bpSubTone = "text-warm";
    }
  } else if (kpis.bp_sys_30d != null && kpis.bp_dia_30d != null) {
    bpSub = `30d avg ${kpis.bp_sys_30d}/${kpis.bp_dia_30d} · Goal <${targetBpStr}`;
  }

  const bpBadgeToneClass =
    kpis.bp_aha_tone === "danger" ? "pill-danger" : kpis.bp_aha_tone === "warn" ? "pill-warn" : "pill-ok";

  const items = [
    {
      label: "Weight (7d MA)",
      val: formatWeight(kpis.weight_ma7_lb ?? kpis.latest_weight_lb, prof),
      sub:
        kpis.weight_delta_7d_lb !== null && kpis.weight_delta_7d_lb !== undefined
          ? `${formatWeightDelta(kpis.weight_delta_7d_lb, prof)} vs prior wk`
          : "Log weight to track trend",
    },
    {
      label: "7d Avg BP",
      val: kpis.bp_sys_7d != null && kpis.bp_dia_7d != null ? `${kpis.bp_sys_7d}/${kpis.bp_dia_7d}` : "—",
      badge: kpis.bp_aha_stage
        ? {
            text: kpis.bp_aha_stage,
            cls: bpBadgeToneClass,
            title: "AHA/ACC blood pressure category based on 7-day average",
          }
        : null,
      sub: bpSub,
      subTone: bpSubTone,
    },
    {
      label: "7d Avg Sleep",
      val: kpis.sleep_7d_hrs != null ? `${kpis.sleep_7d_hrs} hrs` : "—",
      sub:
        kpis.sleep_delta_7d_hrs !== null && kpis.sleep_delta_7d_hrs !== undefined
          ? `${kpis.sleep_delta_7d_hrs > 0 ? "+" : ""}${kpis.sleep_delta_7d_hrs}h vs prior wk`
          : `Goal ${prof.target_sleep_hours || 7.5} hrs`,
    },
    {
      label: "7d Activity",
      val: `${kpis.active_7d_min || 0} min`,
      sub: `Today: ${kpis.today_active_min || 0} min`,
    },
    {
      label: "Today Ballpark",
      val: kpis.today_kcal_est ? `~${kpis.today_kcal_est} kcal` : "—",
      sub: `~${Math.round(kpis.today_protein_g || 0)}g pro · ~${Math.round(kpis.today_fiber_g || 0)}g fib · ~${kpis.today_sodium_mg || 0}mg Na`,
    },
    {
      label: "Active Habits",
      val: `${kpis.playbook_count || 0} active`,
      sub: `${kpis.testing_count || 0} testing · ${kpis.regression_count || 0} slipping`,
    },
  ];
  for (const it of items) {
    const card = document.createElement("div");
    card.className = "kpi-card";
    const lbl = document.createElement("div");
    lbl.className = "kpi-label";
    lbl.textContent = it.label;

    const valRow = document.createElement("div");
    valRow.className = "kpi-value-row";
    const val = document.createElement("div");
    val.className = "kpi-value";
    val.textContent = it.val;
    valRow.append(val);
    if (it.badge) {
      const b = document.createElement("span");
      b.className = `pill kpi-stage-pill ${it.badge.cls}`;
      b.textContent = it.badge.text;
      b.title = it.badge.title;
      valRow.append(b);
    }

    const sub = document.createElement("div");
    sub.className = `kpi-sub num${it.subTone ? ` ${it.subTone}` : ""}`;
    sub.textContent = it.sub;
    card.append(lbl, valRow, sub);
    grid.append(card);
  }
}

export function renderDailyGuardrails(kpis, interventions, isEmpty) {
  const strip = $("daily-guardrails");
  if (!strip) return;
  strip.replaceChildren();
  if (isEmpty) {
    strip.hidden = true;
    return;
  }
  strip.hidden = false;

  const activeRules = new Set(
    (interventions || [])
      .filter((i) => i.status === "playbook" || i.status === "testing")
      .map((i) => i.auto_detect_rule)
      .filter(Boolean),
  );

  const pro = Math.round(Number(kpis.today_protein_g || 0));
  const fib = Math.round(Number(kpis.today_fiber_g || 0));
  const act = Math.round(Number(kpis.today_active_min || 0));
  const sod = Math.round(Number(kpis.today_sodium_mg || 0));
  const caf = Math.round(Number(kpis.today_caffeine_mg || 0));
  const drinks = Number(kpis.today_std_drinks || 0);
  const lateCaf = Boolean(kpis.today_late_caffeine_13);
  const highSodMeal = Boolean(kpis.today_has_high_sodium_meal);
  const highSodMealCount = Number(kpis.today_high_sodium_meal_count || (highSodMeal ? 1 : 0));

  const actGoal = activeRules.has("walk_30m") || activeRules.has("activity_30m") ? 25 : 30;
  const noAlcRule = activeRules.has("no_alcohol");
  const noLateCafRule = activeRules.has("no_caffeine_after_13");

  let sodTone = "ok";
  let sodNote = "";
  let sodNoteTone = "ok";
  if (sod >= 2300) {
    sodTone = "danger";
    sodNote = "Over limit";
    sodNoteTone = "danger";
  } else if (sod >= 1725) {
    sodTone = "warm";
    sodNote = "Nearing cap";
    sodNoteTone = "warm";
  } else if (sod === 0 && highSodMeal) {
    sodTone = "warm";
    sodNote = highSodMealCount > 1 ? `${highSodMealCount} high-Na meals` : "High-Na meal";
    sodNoteTone = "warm";
  } else if (sod > 0 && highSodMeal) {
    sodTone = "ok";
    sodNote = highSodMealCount > 1 ? `${highSodMealCount} high-Na meals` : "1 high-Na meal";
    sodNoteTone = "muted";
  }

  const items = [
    {
      label: "Protein",
      valText: `${pro} / 100g`,
      value: Math.min(pro, 100),
      max: 100,
      tone: pro >= 100 ? "ok" : "accent",
      note: pro >= 100 ? "Goal met" : activeRules.has("protein_100g") ? "Habit target" : "",
    },
    {
      label: "Fiber",
      valText: `${fib} / 30g`,
      value: Math.min(fib, 30),
      max: 30,
      tone: fib >= 28 ? "ok" : "accent",
      note: fib >= 28 ? "Goal met" : "",
    },
    {
      label: "Activity",
      valText: `${act} / ${actGoal}m`,
      value: Math.min(act, actGoal),
      max: actGoal,
      tone: act >= actGoal ? "ok" : "accent",
      note: act >= actGoal ? "Goal met" : "",
    },
    {
      label: "Sodium",
      valText: `${sod.toLocaleString()} / 2,300mg`,
      value: Math.min(sod, 2300),
      max: 2300,
      tone: sodTone,
      note: sodNote,
      noteTone: sodNoteTone,
    },
    {
      label: "Caffeine",
      valText: `${caf} / 400mg`,
      value: Math.min(caf, 400),
      max: 400,
      tone: caf >= 400 || (lateCaf && noLateCafRule) ? "danger" : caf >= 300 || lateCaf ? "warm" : "ok",
      note: lateCaf ? "After 1 PM" : caf >= 400 ? "Over cap" : "",
    },
    {
      label: "Alcohol",
      valText: noAlcRule ? `${drinks} / 0 drinks` : `${drinks} / 2 drinks`,
      value: noAlcRule ? (drinks > 0 ? 1 : 0) : Math.min(drinks, 2),
      max: noAlcRule ? 1 : 2,
      tone: drinks === 0 ? "ok" : noAlcRule || drinks > 2 ? "danger" : "warm",
      note: drinks === 0 ? "Dry today" : noAlcRule ? "Habit slip" : drinks > 2 ? "Over cap" : "",
    },
  ];

  for (const g of items) {
    const cell = document.createElement("div");
    cell.className = "guardrail-item";
    cell.dataset.tone = g.tone;

    const head = document.createElement("div");
    head.className = "guardrail-head";
    const lbl = document.createElement("span");
    lbl.className = "guardrail-label";
    lbl.textContent = g.label;
    const val = document.createElement("span");
    val.className = "guardrail-val num";
    val.textContent = g.valText;
    head.append(lbl, val);

    const prog = document.createElement("div");
    prog.className = "tb-progress guardrail-progress";
    prog.setAttribute("role", "progressbar");
    prog.setAttribute("aria-valuemin", "0");
    prog.setAttribute("aria-valuemax", String(g.max));
    prog.setAttribute("aria-valuenow", String(g.value));
    prog.setAttribute("aria-label", `${g.label}: ${g.valText}${g.note ? ` (${g.note})` : ""}`);
    const progFill = document.createElement("span");
    progFill.className = "tb-progress-fill guardrail-progress-fill";
    const pct = g.max > 0 ? Math.max(0, Math.min(1, Number(g.value || 0) / Number(g.max))) : 0;
    progFill.style.setProperty("--progress", String(pct));
    prog.append(progFill);

    cell.append(head, prog);
    if (g.note) {
      const note = document.createElement("div");
      note.className = `guardrail-note guardrail-note-${g.noteTone || g.tone}`;
      note.textContent = g.note;
      cell.append(note);
    }
    strip.append(cell);
  }
}

const DOT_STATUS_WORDS = Object.freeze({
  done: "Done",
  missed: "Missed",
  partial: "Partial",
  on_track: "On track",
  pre_start: "Before start date",
  none: "Not logged",
});

export function buildDots7d(dots, interventionId = "") {
  const wrap = document.createElement("div");
  wrap.className = "dots-7d";
  wrap.title = interventionId ? "Last 7 days adherence — tap any active day to toggle" : "Last 7 days adherence";
  const todayStr = state.dashboard?.today || localIsoDate();

  for (const d of dots || []) {
    const cur = d.status || "none";
    const isToday = d.date === todayStr;
    const wd = weekdayMetaForIso(d.date);
    const dayDesc = isToday ? "Today" : wd.short || d.date;
    const statusWord = DOT_STATUS_WORDS[cur] || cur;
    const sourceTag = d.source ? ` (${d.source})` : "";

    const col = document.createElement("div");
    col.className = `dot-day-col${isToday ? " is-today" : ""}`;

    if (cur === "pre_start") {
      const el = document.createElement("span");
      el.className = "dot-day pre_start";
      const tip = `${d.date} (${dayDesc}): Before start date`;
      el.title = tip;
      el.setAttribute("aria-label", tip);
      col.append(el);
    } else if (interventionId) {
      const btn = document.createElement("button");
      btn.type = "button";
      const nextStatus =
        cur === "done"
          ? "missed"
          : cur === "missed"
            ? d.source === "auto"
              ? "done"
              : "clear"
            : "done";
      const actionDesc = nextStatus === "clear" ? "clear override" : `mark ${nextStatus}`;
      btn.className = `dot-day dot-day-btn ${cur}${isToday ? " is-today" : ""}`;
      const tip = `${d.date} (${dayDesc}): ${statusWord}${sourceTag} — tap to ${actionDesc}`;
      btn.title = tip;
      btn.setAttribute("aria-label", tip);
      btn.addEventListener("click", () => toggleInterventionOnDate(interventionId, d.date, nextStatus, btn));
      col.append(btn);
    } else {
      const el = document.createElement("span");
      el.className = `dot-day ${cur}${isToday ? " is-today" : ""}`;
      el.title = `${d.date} (${dayDesc}): ${statusWord}${sourceTag}`;
      col.append(el);
    }

    const lbl = document.createElement("span");
    lbl.className = "dot-day-lbl";
    lbl.setAttribute("aria-hidden", "true");
    lbl.textContent = isToday ? "Today" : wd.letter;
    col.append(lbl);
    wrap.append(col);
  }
  return wrap;
}

export function buildTodayStatusBadge(iv) {
  const autoDesc =
    iv.auto_detect_rule && Object.hasOwn(AUTO_RULE_LABELS, iv.auto_detect_rule)
      ? AUTO_RULE_LABELS[iv.auto_detect_rule]
      : "today's logs";
  if (iv.today_status === "on_track") {
    const b = document.createElement("span");
    b.className = "pill pill-accent";
    b.textContent = "On track (Auto)";
    b.title = `Auto-rule (${autoDesc}) has no violations yet today — tap Done tonight to confirm.`;
    return b;
  }
  if (iv.today_source === "auto" && iv.today_status === "done") {
    const b = document.createElement("span");
    b.className = "pill";
    b.textContent = "Auto-detected";
    b.title = `Auto-detected as done (${autoDesc}).`;
    return b;
  }
  if (iv.today_source === "auto" && iv.today_status === "missed") {
    const b = document.createElement("span");
    b.className = "pill pill-warn";
    b.textContent = "Auto-flagged";
    b.title = `Flagged from today's logs (${autoDesc}) — tap Done to override if needed.`;
    return b;
  }
  return null;
}

export function renderDailyPlaybook(interventions) {
  const list = $("daily-playbook-list");
  list.replaceChildren();
  const pinned = interventions.filter((i) => i.status === "playbook" || i.status === "testing");
  if (!pinned.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No active habits or experiments.";
    list.append(p);
    return;
  }
  for (const iv of pinned) {
    const row = document.createElement("div");
    row.className = `playbook-item${iv.regression_alert ? " has-regression" : ""}`;

    const top = document.createElement("div");
    top.className = "habit-row-head";

    const titleWrap = document.createElement("div");
    titleWrap.className = "habit-row-title";
    const title = document.createElement("strong");
    title.textContent = iv.title;
    const badges = document.createElement("span");
    badges.className = "habit-row-badges";
    const badge = document.createElement("span");
    badge.className = `pill ${iv.status === "playbook" ? "pill-ok" : ""}`;
    badge.textContent = iv.status === "playbook" ? "Habit" : "Testing";
    badges.append(badge);
    const statusBadge = buildTodayStatusBadge(iv);
    if (statusBadge) badges.append(statusBadge);
    titleWrap.append(title, badges);

    const actions = document.createElement("div");
    actions.className = "row-inline habit-row-actions";
    const isDone = iv.today_status === "done";
    const isMissed = iv.today_status === "missed";
    const isManualDone = isDone && iv.today_source === "manual";
    const isManualMiss = isMissed && iv.today_source === "manual";

    const doneBtn = document.createElement("button");
    doneBtn.type = "button";
    doneBtn.className = isDone ? "btn btn-ok btn-sm" : "btn btn-sm";
    const doneLbl = document.createElement("span");
    doneLbl.textContent = "Done";
    if (isDone) {
      doneBtn.append(tbIcon("check", "sm"), doneLbl);
    } else {
      doneBtn.append(doneLbl);
    }
    doneBtn.title = isManualDone
      ? "Marked done manually — tap again to clear override"
      : iv.today_status === "on_track"
        ? "Confirm done for today"
        : "Mark done for today";
    doneBtn.addEventListener("click", () =>
      toggleInterventionToday(iv.id, isManualDone ? "clear" : "done", doneBtn),
    );

    const missBtn = document.createElement("button");
    missBtn.type = "button";
    missBtn.className = isMissed ? "btn btn-danger btn-sm" : "btn btn-ghost btn-sm";
    const missLbl = document.createElement("span");
    missLbl.textContent = "Miss";
    missBtn.append(missLbl);
    missBtn.title = isManualMiss
      ? "Marked missed manually — tap again to clear override"
      : "Mark missed for today";
    missBtn.addEventListener("click", () =>
      toggleInterventionToday(iv.id, isManualMiss ? "clear" : "missed", missBtn),
    );
    actions.append(doneBtn, missBtn);
    top.append(titleWrap, actions);

    const meta = document.createElement("div");
    meta.className = "habit-meta-row";
    const leftMeta = document.createElement("div");
    leftMeta.className = "habit-meta-left";
    const ruleLine = document.createElement("span");
    ruleLine.className = "muted";
    ruleLine.style.fontSize = "0.8rem";
    ruleLine.textContent = iv.proven_effect_summary || iv.rule_text;
    const timingLine = document.createElement("span");
    timingLine.className = "habit-timing-line";
    timingLine.textContent = formatHabitTimingLine(iv);
    leftMeta.append(ruleLine, timingLine);

    const rightMeta = document.createElement("div");
    rightMeta.className = "habit-meta-right";
    const adhTxt = document.createElement("span");
    adhTxt.className = "muted num";
    adhTxt.style.fontSize = "0.78rem";
    adhTxt.textContent = `7d: ${iv.adherence_7d_done}/${iv.adherence_7d_total}`;
    rightMeta.append(buildDots7d(iv.recent_dots, iv.id), adhTxt);
    meta.append(leftMeta, rightMeta);

    row.append(top, meta);
    if (iv.regression_alert) {
      const warn = document.createElement("div");
      warn.className = "text-warm regression-alert-line";
      warn.style.fontSize = "0.8rem";
      const warnText = document.createElement("span");
      warnText.textContent = iv.regression_alert.message;
      warn.append(tbIcon("alert", "sm"), warnText);
      row.append(warn);
    }
    list.append(row);
  }
}

export async function toggleInterventionOnDate(id, localDate, status, triggerBtn = null) {
  const busyTok = beginAppBusy("Updating habit", { immediate: true });
  const isDot = Boolean(triggerBtn?.classList?.contains("dot-day-btn"));
  if (isDot) triggerBtn.disabled = true;
  else if (triggerBtn) setButtonBusy(triggerBtn, true, "Saving…");
  try {
    await apiJson(`/api/interventions/${id}/checkin`, {
      method: "POST",
      body: JSON.stringify({ local_date: localDate, status }),
    });
    const label = status === "clear" ? "Cleared" : `Marked ${status}`;
    showToast(`${localDate}: ${label}`, { tone: status === "done" ? "ok" : "info" });
    await loadAllData();
  } catch (err) {
    showToast(`Could not update habit check-in: ${err.message}`, { tone: "danger" });
  } finally {
    if (isDot && triggerBtn?.isConnected) triggerBtn.disabled = false;
    else if (triggerBtn?.isConnected) setButtonBusy(triggerBtn, false);
    endAppBusy(busyTok);
  }
}

export async function toggleInterventionToday(id, status, triggerBtn = null) {
  await toggleInterventionOnDate(id, activeTodayIso(), status, triggerBtn);
}
