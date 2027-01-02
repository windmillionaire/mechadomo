/* Health Tracker — Zero-LLM Catch-Up Daily Check-In Modal */

import { closeDialog, focusIfFinePointer, openDialog, showToast } from "toolbox-ui";
import { openAdvisorWithPrompt } from "../advisor.js";
import { apiJson, loadAllData } from "../api.js";
import {
  $,
  activeTodayIso,
  beginAppBusy,
  endAppBusy,
  formatDayGroupHeading,
  localIsoDate,
  localIsoDatetime,
  setButtonBusy,
  setText,
} from "../dom.js";
import { currentProfile, formatWeight } from "../format.js";
import { submitOmniPayload } from "../omni.js";
import { state } from "../state.js";
import { buildTrackerTapControl } from "../views/trackers.js";

const REVIEW_DAY_PROMPT =
  "Review my day against my 14-day rhythm, clinical goals, medications, and custom trackers. Keep it brief and practical, and only include an Apply card if something should be logged or updated.";

export function renderDailyCheckinModalBody() {
  const dlg = $("daily-checkin-dialog");
  if (!dlg) return;
  const dash = state.dashboard || {};
  const ts = dash.today_summary || {};
  const ec = dash.evening_checkin || {};
  const openItems = ts.open_items || {};
  const prof = currentProfile();
  const todayStr = ts.date || activeTodayIso();

  setText("daily-checkin-title", ec.is_evening ? "Evening Check-In" : "Daily Check-In");
  setText("daily-checkin-date", formatDayGroupHeading(todayStr));

  // 1-line compact summary of what's already logged today
  const bits = [];
  if (ts.sleep_hours != null) bits.push(`${Number(Number(ts.sleep_hours).toFixed(1))}h sleep`);
  if (ts.bp_systolic != null && ts.bp_diastolic != null) {
    bits.push(`BP ${Math.round(ts.bp_systolic)}/${Math.round(ts.bp_diastolic)}`);
  }
  if (ts.weight_lb != null) bits.push(formatWeight(ts.weight_lb, prof));
  if ((ts.meal_count || 0) > 0) {
    bits.push(`${ts.meal_count} ${ts.meal_count === 1 ? "meal" : "meals"}`);
  }
  if ((ts.active_min || 0) > 0) bits.push(`${Math.round(ts.active_min)}m active`);
  const summaryEl = $("daily-checkin-summary");
  if (summaryEl) {
    summaryEl.textContent = bits.length ? `Logged today: ${bits.join(" · ")}` : "Nothing logged yet today.";
  }

  // 1. Open Medications
  const medStacks = Array.isArray(openItems.med_stacks) ? openItems.med_stacks : [];
  const medsWrap = $("daily-checkin-meds-wrap");
  const medsList = $("daily-checkin-meds-list");
  medsList.replaceChildren();
  medsWrap.hidden = !medStacks.length;
  for (const st of medStacks) {
    const row = document.createElement("div");
    row.className = "checkin-item-row";
    const info = document.createElement("div");
    info.className = "checkin-item-copy";
    const title = document.createElement("strong");
    title.textContent = st.display_name || st.label || "Medications";
    const sub = document.createElement("span");
    sub.className = "muted tiny";
    const rem = Number(st.remaining || 1);
    sub.textContent = `${rem} ${rem === 1 ? "dose" : "doses"} remaining`;
    info.append(title, sub);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-secondary btn-sm";
    btn.textContent = "Mark Taken";
    btn.addEventListener("click", async () => {
      const busyTok = beginAppBusy(`Logging ${title.textContent}`, { immediate: true });
      setButtonBusy(btn, true, "Saving…");
      try {
        const res = await apiJson("/api/meds/log-stack", {
          method: "POST",
          body: JSON.stringify({
            schedule_slot: st.slot || "morning",
            schedule_day: st.schedule_day || "",
            local_date: localIsoDate(),
            taken_at: localIsoDatetime(),
          }),
        });
        const created = res.events || [];
        await loadAllData();
        renderDailyCheckinModalBody();
        showToast(`Logged ${title.textContent}`, {
          tone: "ok",
          durationMs: 5000,
          undoLabel: created.length ? "Undo" : "",
          onUndo: created.length
            ? async () => {
                await Promise.all(created.map((ev) => apiJson(`/api/med-events/${ev.id}`, { method: "DELETE" })));
                await loadAllData();
                if ($("daily-checkin-dialog")?.open) renderDailyCheckinModalBody();
              }
            : null,
        });
      } catch (err) {
        setButtonBusy(btn, false);
        showToast(`Could not log meds: ${err.message}`, { tone: "danger" });
      } finally {
        endAppBusy(busyTok);
      }
    });
    row.append(info, btn);
    medsList.append(row);
  }

  // 2. Open Custom Trackers
  const openTrackers = Array.isArray(openItems.trackers) ? openItems.trackers : [];
  const trackersById = new Map((dash.custom_trackers || []).map((t) => [t.id, t]));
  const trkWrap = $("daily-checkin-trackers-wrap");
  const trkList = $("daily-checkin-trackers-list");
  trkList.replaceChildren();
  trkWrap.hidden = !openTrackers.length;
  for (const ot of openTrackers) {
    const fullTrk = trackersById.get(ot.id) || ot;
    const block = document.createElement("div");
    block.className = "checkin-tracker-block";

    const head = document.createElement("div");
    head.className = "row-between";
    const copy = document.createElement("div");
    copy.className = "checkin-item-copy";
    const title = document.createElement("strong");
    title.textContent = ot.label;
    const sub = document.createElement("span");
    sub.className = "muted tiny";
    sub.textContent = ot.reason || "Not logged today";
    copy.append(title, sub);

    const skipBtn = document.createElement("button");
    skipBtn.type = "button";
    skipBtn.className = "btn btn-ghost btn-sm";
    skipBtn.textContent = "Skip";
    skipBtn.addEventListener("click", async () => {
      skipBtn.disabled = true;
      try {
        await apiJson("/api/daily-checkin/skip", {
          method: "POST",
          body: JSON.stringify({ key: ot.skip_key, local_date: todayStr, skipped: true }),
        });
        await loadAllData();
        renderDailyCheckinModalBody();
      } catch (err) {
        skipBtn.disabled = false;
        showToast(`Could not skip: ${err.message}`, { tone: "danger" });
      }
    });
    head.append(copy, skipBtn);
    block.append(
      head,
      buildTrackerTapControl(fullTrk, {
        compact: true,
        onLogged: () => {
          if ($("daily-checkin-dialog")?.open) renderDailyCheckinModalBody();
        },
      }),
    );
    trkList.append(block);
  }

  // 3. Routine Gaps (14-day rhythm)
  const gaps = Array.isArray(openItems.routine_gaps) ? openItems.routine_gaps : [];
  const gapsWrap = $("daily-checkin-gaps-wrap");
  const gapsList = $("daily-checkin-gaps-list");
  gapsList.replaceChildren();
  gapsWrap.hidden = !gaps.length;
  for (const gap of gaps) {
    const row = document.createElement("div");
    row.className = "checkin-item-row";
    const info = document.createElement("div");
    info.className = "checkin-item-copy";
    const title = document.createElement("strong");
    title.textContent = gap.label;
    const sub = document.createElement("span");
    sub.className = "muted tiny";
    sub.textContent = gap.detail || "";
    info.append(title, sub);

    const acts = document.createElement("div");
    acts.className = "row-inline";
    const logBtn = document.createElement("button");
    logBtn.type = "button";
    logBtn.className = "btn btn-secondary btn-sm";
    logBtn.textContent = "Log";
    logBtn.addEventListener("click", () => {
      const inp = $("daily-checkin-omni-input");
      if (!inp) return;
      const pre = String(gap.prefill || "");
      const cur = inp.value;
      if (!cur.trim()) inp.value = pre;
      else if (pre && !cur.toLowerCase().includes(pre.trim().toLowerCase())) {
        inp.value = `${cur.trimEnd()}, ${pre}`;
      }
      if (focusIfFinePointer(inp)) {
        const pos = inp.value.length;
        inp.setSelectionRange(pos, pos);
      }
    });

    const skipBtn = document.createElement("button");
    skipBtn.type = "button";
    skipBtn.className = "btn btn-ghost btn-sm";
    skipBtn.textContent = "Skip";
    skipBtn.addEventListener("click", async () => {
      skipBtn.disabled = true;
      try {
        await apiJson("/api/daily-checkin/skip", {
          method: "POST",
          body: JSON.stringify({ key: gap.skip_key, local_date: todayStr, skipped: true }),
        });
        await loadAllData();
        renderDailyCheckinModalBody();
      } catch (err) {
        skipBtn.disabled = false;
        showToast(`Could not skip: ${err.message}`, { tone: "danger" });
      }
    });
    acts.append(logBtn, skipBtn);
    row.append(info, acts);
    gapsList.append(row);
  }

  const allCaughtUp = !medStacks.length && !openTrackers.length && !gaps.length;
  const emptyEl = $("daily-checkin-empty");
  if (emptyEl) emptyEl.hidden = !allCaughtUp;
}

export function openDailyCheckinModal() {
  if (!state.user) {
    showToast("Server is asleep or offline — log quick items in Omni-Log (queued locally).", {
      tone: "warm",
      durationMs: 5000,
    });
    return;
  }
  const dlg = $("daily-checkin-dialog");
  if (!dlg) return;
  setText("daily-checkin-omni-status", "");
  renderDailyCheckinModalBody();
  openDialog(dlg);
}

export function wireDailyCheckinModal() {
  $("daily-checkin-omni-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const inp = $("daily-checkin-omni-input");
    const btn = $("daily-checkin-omni-submit");
    const text = String(inp?.value || "").trim();
    if (!text) return;
    if (btn) setButtonBusy(btn, true, "Logging…");
    setText("daily-checkin-omni-status", "Logging…");
    try {
      const res = await submitOmniPayload({
        text,
        queued: [],
        localDate: localIsoDate(),
        occurredAt: localIsoDatetime(),
        preserveMainInput: true,
      });
      if (res?.ok) {
        if (inp) inp.value = "";
        setText("daily-checkin-omni-status", res.queuedOffline ? "Saved to offline queue." : "Logged.");
        renderDailyCheckinModalBody();
      } else {
        setText("daily-checkin-omni-status", "Could not log entry.");
      }
    } catch (err) {
      setText("daily-checkin-omni-status", err.message || "Could not log entry.");
    } finally {
      if (btn) setButtonBusy(btn, false);
    }
  });

  $("daily-checkin-omni-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      $("daily-checkin-omni-form")?.requestSubmit();
    }
  });

  $("daily-checkin-review-btn")?.addEventListener("click", async () => {
    closeDialog($("daily-checkin-dialog"));
    await openAdvisorWithPrompt(REVIEW_DAY_PROMPT);
  });

  $("daily-checkin-done-btn")?.addEventListener("click", async () => {
    const btn = $("daily-checkin-done-btn");
    if (btn) setButtonBusy(btn, true, "Saving…");
    try {
      await apiJson("/api/daily-checkin/complete", {
        method: "POST",
        body: JSON.stringify({}),
      });
      closeDialog($("daily-checkin-dialog"));
      await loadAllData();
      showToast("Daily check-in marked complete", { tone: "ok" });
    } catch (err) {
      showToast(`Could not complete check-in: ${err.message}`, { tone: "danger" });
    } finally {
      if (btn) setButtonBusy(btn, false);
    }
  });
}
