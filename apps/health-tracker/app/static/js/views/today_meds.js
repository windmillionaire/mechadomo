/* Health Tracker — Today Tab Medication Stacks & PRN Quick-Log */

import { showToast } from "toolbox-ui";
import { apiJson, loadAllData } from "../api.js";
import {
  $,
  beginAppBusy,
  endAppBusy,
  localIsoDate,
  localIsoDatetime,
  setButtonBusy,
  setChipBusy,
} from "../dom.js";
import {
  createMedScheduleBadge,
  formatMedScheduleLabel,
  formatMedSingleStatus,
  formatMedStackProgress,
  getMedScheduleStatus,
} from "../format.js";

export async function logSingleMedTaken(med, slot, btn = null) {
  const isChip = Boolean(btn?.classList?.contains("med-chip"));
  const busyTok = beginAppBusy(`Logging ${med.name}`, { immediate: true });
  if (isChip) setChipBusy(btn, true);
  else if (btn) setButtonBusy(btn, true, "Saving…");
  try {
    const ev = await apiJson("/api/med-events", {
      method: "POST",
      body: JSON.stringify({
        regimen_id: med.id,
        med_name: med.name,
        dose: med.dose || "",
        schedule_slot: slot || "morning",
        local_date: localIsoDate(),
        taken_at: localIsoDatetime(),
        status: "taken",
      }),
    });
    await loadAllData();
    showToast(`Logged ${med.name}${med.dose ? ` ${med.dose}` : ""}`, {
      tone: "ok",
      durationMs: 5000,
      undoLabel: "Undo",
      onUndo: async () => {
        try {
          await apiJson(`/api/med-events/${ev.id}`, { method: "DELETE" });
          showToast(`Undid ${med.name}`, { tone: "info" });
          await loadAllData();
        } catch (err) {
          showToast(`Could not undo: ${err.message}`, { tone: "danger" });
        }
      },
    });
  } catch (err) {
    showToast(`Could not log ${med.name}: ${err.message}`, { tone: "danger" });
  } finally {
    if (isChip) setChipBusy(btn, false);
    else if (btn) setButtonBusy(btn, false);
    endAppBusy(busyTok);
  }
}

export async function undoSingleMedTaken(med, slot, eventId, btn = null) {
  if (!eventId) return;
  const isChip = Boolean(btn?.classList?.contains("med-chip"));
  const busyTok = beginAppBusy(`Undoing ${med.name}`, { immediate: true });
  if (isChip) setChipBusy(btn, true);
  else if (btn) setButtonBusy(btn, true, "Undoing…");
  try {
    await apiJson(`/api/med-events/${eventId}`, { method: "DELETE" });
    await loadAllData();
    showToast(`Unchecked ${med.name}`, {
      tone: "info",
      durationMs: 5000,
      undoLabel: "Undo",
      onUndo: async () => {
        await logSingleMedTaken(med, slot);
      },
    });
  } catch (err) {
    showToast(`Could not undo ${med.name}: ${err.message}`, { tone: "danger" });
  } finally {
    if (isChip) setChipBusy(btn, false);
    else if (btn) setButtonBusy(btn, false);
    endAppBusy(busyTok);
  }
}

export function renderMedStacks(stacks, prnMeds = []) {
  const list = $("med-stacks-list");
  list.replaceChildren();
  const hasStacks = Array.isArray(stacks) && stacks.length > 0;
  const hasPrn = Array.isArray(prnMeds) && prnMeds.length > 0;
  if (!hasStacks && !hasPrn) {
    const p = document.createElement("p");
    p.className = "muted";
    p.style.fontSize = "0.85rem";
    p.textContent = "No recurring medications or supplements set up yet.";
    list.append(p);
    return;
  }

  for (const st of stacks || []) {
    const meds = Array.isArray(st.meds) ? st.meds : [];
    if (!meds.length) continue;

    const schedLabel = formatMedScheduleLabel(st.slot, st.schedule_day);
    const status = getMedScheduleStatus(st);
    const allTaken = st.taken_count >= st.total_count && st.total_count > 0;

    // 1-med stack: sleek single-line timeline-style row
    if (meds.length === 1) {
      const m = meds[0];
      const medLabel = `${m.name}${m.dose ? ` ${m.dose}` : ""}`.trim();
      const row = document.createElement("div");
      row.className = "med-stack-block med-stack-single";
      row.dataset.medStatus = status;

      const main = document.createElement("div");
      main.className = "med-row-main";
      main.append(createMedScheduleBadge(st.slot, st.schedule_day, status));

      const title = document.createElement("strong");
      title.className = "med-row-title";
      title.textContent = medLabel;
      main.append(title);

      const singleStatus = formatMedSingleStatus(st);
      if (singleStatus.text) {
        const statusEl = document.createElement("span");
        statusEl.className = `med-row-status${singleStatus.tone !== "muted" ? ` is-${singleStatus.tone}` : ""}`;
        statusEl.textContent = singleStatus.text;
        if (singleStatus.title) statusEl.title = singleStatus.title;
        main.append(statusEl);
      }

      const actions = document.createElement("div");
      actions.className = "med-row-actions";
      if (!m.taken) {
        const markBtn = document.createElement("button");
        markBtn.type = "button";
        markBtn.className = `btn btn-sm med-action-btn med-action-mark${st.due_today || st.overdue ? " is-due" : ""}`;
        markBtn.textContent = "Mark Taken";
        markBtn.setAttribute("aria-label", `Mark Taken: ${medLabel}`);
        markBtn.addEventListener("click", () => logSingleMedTaken(m, st.slot, markBtn));
        actions.append(markBtn);
      } else if (m.today_event_id) {
        const undoBtn = document.createElement("button");
        undoBtn.type = "button";
        undoBtn.className = "btn btn-ghost btn-sm med-action-btn med-action-undo";
        undoBtn.textContent = "Undo";
        undoBtn.setAttribute("aria-label", `Undo ${medLabel}`);
        undoBtn.title = `Undo ${medLabel}`;
        undoBtn.addEventListener("click", () => undoSingleMedTaken(m, st.slot, m.today_event_id, undoBtn));
        actions.append(undoBtn);
      }

      row.append(main, actions);
      list.append(row);
      continue;
    }

    // Multi-med stack (2+ meds): editorial header + compact rectangular toggle chips
    const block = document.createElement("div");
    block.className = "med-stack-block";
    block.dataset.medStatus = status;

    const head = document.createElement("div");
    head.className = "med-stack-head";

    const main = document.createElement("div");
    main.className = "med-row-main";
    main.append(createMedScheduleBadge(st.slot, st.schedule_day, status));

    const prog = formatMedStackProgress(st);
    const progEl = document.createElement("span");
    progEl.className = `med-stack-progress num${prog.tone !== "muted" ? ` is-${prog.tone}` : ""}`;
    progEl.textContent = prog.text;
    main.append(progEl);

    const actions = document.createElement("div");
    actions.className = "med-row-actions";
    if (!allTaken) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `btn btn-sm med-action-btn med-action-mark${st.due_today || st.overdue ? " is-due" : ""}`;
      const btnText = st.taken_count > 0 ? "Mark Rest" : "Mark All";
      btn.textContent = btnText;
      btn.setAttribute("aria-label", `${btnText} ${schedLabel}`);
      btn.addEventListener("click", async () => {
        const busyTok = beginAppBusy(`Logging ${schedLabel}`, { immediate: true });
        setButtonBusy(btn, true, "Saving…");
        const alreadyIds = new Set(meds.map((m) => m.today_event_id).filter(Boolean));
        try {
          const res = await apiJson("/api/meds/log-stack", {
            method: "POST",
            body: JSON.stringify({
              schedule_slot: st.slot,
              schedule_day: st.schedule_day || "",
              local_date: localIsoDate(),
              taken_at: localIsoDatetime(),
            }),
          });
          const createdIds = (res.events || []).map((ev) => ev.id).filter((id) => id && !alreadyIds.has(id));
          await loadAllData();
          showToast(`Logged ${schedLabel}`, {
            tone: "ok",
            durationMs: 5000,
            undoLabel: createdIds.length ? "Undo" : undefined,
            onUndo: createdIds.length
              ? async () => {
                  try {
                    await Promise.all(createdIds.map((eid) => apiJson(`/api/med-events/${eid}`, { method: "DELETE" })));
                    showToast(`Undid ${schedLabel}`, { tone: "info" });
                    await loadAllData();
                  } catch (err) {
                    showToast(`Could not undo stack: ${err.message}`, { tone: "danger" });
                  }
                }
              : null,
          });
        } catch (err) {
          setButtonBusy(btn, false);
          showToast(`Could not log medications: ${err.message}`, { tone: "danger" });
        } finally {
          endAppBusy(busyTok);
        }
      });
      actions.append(btn);
    } else {
      const evIds = meds.map((m) => m.today_event_id).filter(Boolean);
      if (evIds.length) {
        const undoAllBtn = document.createElement("button");
        undoAllBtn.type = "button";
        undoAllBtn.className = "btn btn-ghost btn-sm med-action-btn med-action-undo";
        undoAllBtn.textContent = "Undo";
        undoAllBtn.setAttribute("aria-label", `Undo ${schedLabel}`);
        undoAllBtn.title = `Undo ${schedLabel}`;
        undoAllBtn.addEventListener("click", async () => {
          const busyTok = beginAppBusy(`Undoing ${schedLabel}`, { immediate: true });
          setButtonBusy(undoAllBtn, true, "Undoing…");
          try {
            await Promise.all(evIds.map((eid) => apiJson(`/api/med-events/${eid}`, { method: "DELETE" })));
            await loadAllData();
            showToast(`Unchecked ${schedLabel}`, {
              tone: "info",
              durationMs: 5000,
              undoLabel: "Undo",
              onUndo: async () => {
                try {
                  await apiJson("/api/meds/log-stack", {
                    method: "POST",
                    body: JSON.stringify({
                      schedule_slot: st.slot,
                      schedule_day: st.schedule_day || "",
                      local_date: localIsoDate(),
                      taken_at: localIsoDatetime(),
                    }),
                  });
                  showToast(`Restored ${schedLabel}`, { tone: "ok" });
                  await loadAllData();
                } catch (err) {
                  showToast(`Could not restore stack: ${err.message}`, { tone: "danger" });
                }
              },
            });
          } catch (err) {
            setButtonBusy(undoAllBtn, false);
            showToast(`Could not undo stack: ${err.message}`, { tone: "danger" });
          } finally {
            endAppBusy(busyTok);
          }
        });
        actions.append(undoAllBtn);
      }
    }

    head.append(main, actions);
    block.append(head);

    // Per-med compact rectangular toggle chips
    const chips = document.createElement("div");
    chips.className = "med-chip-row";
    for (const m of meds) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = `med-chip${m.taken ? " is-taken" : ""}`;
      chip.setAttribute("aria-pressed", String(Boolean(m.taken)));
      const lbl = `${m.name}${m.dose ? ` ${m.dose}` : ""}`.trim();
      chip.title = m.taken
        ? `${lbl} marked taken — click to undo`
        : `Click to mark ${lbl} taken`;
      if (m.taken) {
        const chk = document.createElement("span");
        chk.className = "med-chip-check";
        chk.setAttribute("aria-hidden", "true");
        chk.textContent = "✓";
        chip.append(chk);
      }
      const chipLabel = document.createElement("span");
      chipLabel.className = "med-chip-label";
      chipLabel.textContent = lbl;
      chip.append(chipLabel);
      chip.addEventListener("click", () => {
        if (m.taken && m.today_event_id) {
          undoSingleMedTaken(m, st.slot, m.today_event_id, chip);
        } else {
          logSingleMedTaken(m, st.slot, chip);
        }
      });
      chips.append(chip);
    }
    block.append(chips);
    list.append(block);
  }

  // PRN ("As Needed") medications in matching compact timeline-row style
  for (const pm of prnMeds || []) {
    const lbl = `${pm.name}${pm.dose ? ` ${pm.dose}` : ""}`.trim();
    const prnStatus = pm.today_count > 0 ? "taken" : "prn";
    const row = document.createElement("div");
    row.className = "med-stack-block med-stack-single med-prn-row";
    row.dataset.medStatus = prnStatus;

    const main = document.createElement("div");
    main.className = "med-row-main";
    main.append(createMedScheduleBadge("prn", "", prnStatus));

    const title = document.createElement("strong");
    title.className = "med-row-title";
    title.textContent = lbl;
    main.append(title);

    if (pm.today_count > 0) {
      const statusEl = document.createElement("span");
      statusEl.className = "med-row-status is-ok num";
      statusEl.textContent = `Logged ${pm.today_count}× today`;
      if (pm.latest_today_time) {
        statusEl.title = `Last logged today at ${pm.latest_today_time}`;
      }
      main.append(statusEl);
    }

    const actions = document.createElement("div");
    actions.className = "med-row-actions";

    const logBtn = document.createElement("button");
    logBtn.type = "button";
    logBtn.className = "btn btn-sm med-action-btn med-action-mark";
    logBtn.setAttribute("aria-label", `Log ${lbl}`);
    logBtn.title = pm.latest_today_time
      ? `Log another dose of ${lbl} (last today at ${pm.latest_today_time})`
      : `Log dose of ${lbl}`;
    const plus = document.createElement("span");
    plus.setAttribute("aria-hidden", "true");
    plus.textContent = "+ ";
    logBtn.append(plus, document.createTextNode("Log"));
    logBtn.addEventListener("click", () => logSingleMedTaken(pm, "prn", logBtn));
    actions.append(logBtn);

    if (pm.today_count > 0 && pm.latest_today_event_id) {
      const undoBtn = document.createElement("button");
      undoBtn.type = "button";
      undoBtn.className = "btn btn-ghost btn-sm med-action-btn med-action-undo";
      undoBtn.textContent = "Undo";
      undoBtn.setAttribute("aria-label", `Undo latest ${pm.name} dose`);
      undoBtn.title = `Undo latest ${pm.name} dose`;
      undoBtn.addEventListener("click", () => undoSingleMedTaken(pm, "prn", pm.latest_today_event_id, undoBtn));
      actions.append(undoBtn);
    }

    row.append(main, actions);
    list.append(row);
  }
}
