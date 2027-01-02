/* Health Tracker — Today Tab Views & Quick Actions */

import { focusIfFinePointer, makeUiIcon, scrollIntoViewSafe, showToast } from "toolbox-ui";
import { apiJson, loadAllData } from "../api.js";
import {
  $,
  activeTodayIso,
  beginAppBusy,
  endAppBusy,
  localIsoDate,
  localIsoDatetime,
  setChipBusy,
} from "../dom.js";
import {
  formatQuickRepeatMeta,
  formatSignedInt,
  formatWeight,
  formatWeightDelta,
} from "../format.js";
import { openDailyCheckinModal } from "../modals/checkin_modal.js";

export async function quickLogEntryAgain(template, triggerBtn = null) {
  if (!template?.title && !template?.med_name) return;
  const displayTitle = template.title || `${template.med_name}${template.dose ? ` ${template.dose}` : ""}`;
  const busyTok = beginAppBusy(`Logging "${displayTitle}"`, { immediate: true });
  setChipBusy(triggerBtn, true);
  try {
    if (template.kind === "med_event") {
      const ev = await apiJson("/api/med-events", {
        method: "POST",
        body: JSON.stringify({
          regimen_id: template.regimen_id || null,
          med_name: template.med_name || template.title,
          dose: template.dose || "",
          schedule_slot: template.schedule_slot || "prn",
          local_date: localIsoDate(),
          taken_at: localIsoDatetime(),
          status: "taken",
          notes: template.notes || "",
        }),
      });
      await loadAllData();
      showToast(`Logged ${displayTitle}`, {
        tone: "ok",
        durationMs: 5000,
        undoLabel: "Undo",
        onUndo: async () => {
          try {
            await apiJson(`/api/med-events/${ev.id}`, { method: "DELETE" });
            showToast(`Removed ${displayTitle}`, { tone: "info" });
            await loadAllData();
          } catch (err) {
            showToast(`Could not undo: ${err.message}`, { tone: "danger" });
          }
        },
      });
      return;
    }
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
  const shortLbl = $("evening-checkin-short");
  if (!btn || !lbl) return;
  const iconEl = btn.querySelector("tb-icon");
  const completed = Boolean(info?.completed);
  const isEvening = Boolean(info?.is_evening);
  const openCount = Number(info?.open_count || 0);
  btn.classList.remove("btn-primary", "btn-secondary", "is-done");
  if (iconEl) {
    iconEl.setAttribute("name", "check");
    iconEl.setAttribute("size", "sm");
  }
  if (completed) {
    lbl.textContent = "Checked In";
    if (shortLbl) shortLbl.textContent = "Checked In";
    btn.classList.add("btn-secondary", "is-done");
    btn.title = "Reopen today's catch-up check-in";
  } else if (isEvening) {
    lbl.textContent = openCount > 0 ? `Evening Check-In (${openCount})` : "Evening Check-In";
    if (shortLbl) shortLbl.textContent = openCount > 0 ? `Check-In (${openCount})` : "Check-In";
    btn.classList.add("btn-primary");
    btn.title = "Catch up on anything still open tonight";
  } else {
    lbl.textContent = openCount > 0 ? `Check-In (${openCount})` : "Daily Check-In";
    if (shortLbl) shortLbl.textContent = openCount > 0 ? `Check-In (${openCount})` : "Check-In";
    btn.classList.add("btn-secondary");
    btn.title = "Review open meds, trackers, and routine items";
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
        ? "Open daily catch-up check-in"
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
        openDailyCheckinModal();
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
          showToast(`Logged ${nudge.label.replace(/\s+due(?:\s+\([^)]*\))?$/i, "")}`, {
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
    btn.title = `1-tap log "${item.title}"${metaTxt ? ` (${metaTxt})` : ""}`;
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

export function renderDailyGuardrails(kpis, isEmpty) {
  const strip = $("daily-guardrails");
  if (!strip) return;
  strip.replaceChildren();
  if (isEmpty) {
    strip.hidden = true;
    return;
  }
  strip.hidden = false;

  const pro = Math.round(Number(kpis.today_protein_g || 0));
  const fib = Math.round(Number(kpis.today_fiber_g || 0));
  const act = Math.round(Number(kpis.today_active_min || 0));
  const sod = Math.round(Number(kpis.today_sodium_mg || 0));
  const caf = Math.round(Number(kpis.today_caffeine_mg || 0));
  const drinks = Number(kpis.today_std_drinks || 0);
  const lateCaf = Boolean(kpis.today_late_caffeine_13);
  const highSodMeal = Boolean(kpis.today_has_high_sodium_meal);
  const highSodMealCount = Number(kpis.today_high_sodium_meal_count || (highSodMeal ? 1 : 0));

  const actGoal = 30;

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
      note: pro >= 100 ? "Goal met" : "",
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
      tone: caf >= 400 ? "danger" : caf >= 300 || lateCaf ? "warm" : "ok",
      note: lateCaf ? "After 1 PM" : caf >= 400 ? "Over cap" : "",
    },
    {
      label: "Alcohol",
      valText: `${drinks} / 2 drinks`,
      value: Math.min(drinks, 2),
      max: 2,
      tone: drinks === 0 ? "ok" : drinks > 2 ? "danger" : "warm",
      note: drinks === 0 ? "Dry today" : drinks > 2 ? "Over cap" : "",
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
