/* Schedule — Tab 1 (SCHEDULE-2): Evening Wrap-Up & Daily Migration Dialog */

import {
  ariaNotify,
  closeDialog,
  createQueryEpoch,
  disableAutofill,
  openDialog,
  showToast,
  showUndoToast,
  tbIcon,
} from "toolbox-ui";
import { apiFetch } from "../api.js";
import {
  $,
  addDaysIso,
  formatDayLabel,
  formatMins,
  setButtonLoading,
} from "../dom.js";
import { TIER_LABELS, loadBoard, state } from "../state.js";

const wrapupHydrateEpoch = createQueryEpoch();

/** @type {any} */
const wrapupState = {
  todayIso: "",
  tomorrowIso: "",
  doneTasks: [],
  doneBaseMins: 0,
  tmrwRawMins: 240,
  tmrwBufferPct: 20,
  tmrwIsOverride: false,
  tmrwIsOff: false,
  tmrwExistingMins: 0,
  tmrwAnchors: [],
  tmrwOrigEnergy: "normal",
  tmrwOrigNote: "",
  tmrwEnergy: "normal",
  tmrwNote: "",
  items: [],
};

/**
 * Mirror `app/planner.py:compute_day_capacity` usable minutes calculation for live Tomorrow preview.
 * @param {{ rawMins: number, bufferPct: number, isOverride: boolean, energy: string }} params
 * @returns {number}
 */
export function computeWrapUpTomorrowUsable({ rawMins, bufferPct, isOverride, energy }) {
  const raw = Math.max(0, Number(rawMins) || 0);
  if (raw === 0) return 0;
  let effRaw = raw;
  if (!isOverride && energy === "light") {
    effRaw = Math.max(30, Math.round(raw * 0.75));
  } else if (!isOverride && energy === "high") {
    effRaw = Math.min(600, Math.round(raw * 1.15));
  }
  const buf = Math.max(0, Math.min(50, Number(bufferPct) || 0));
  return Math.max(15, Math.round((effRaw * (100 - buf)) / 100));
}

function hydrateTomorrowFromDayObj(dayObj, tomorrowIso) {
  if (dayObj && dayObj.capacity) {
    wrapupState.tmrwRawMins = Number(dayObj.capacity.raw_mins ?? dayObj.capacity.usable_mins ?? 240);
    wrapupState.tmrwBufferPct = Number(dayObj.capacity.buffer_pct ?? state.profile?.buffer_pct ?? 20);
    wrapupState.tmrwIsOverride = Boolean(dayObj.capacity.is_override);
    wrapupState.tmrwIsOff = Boolean(dayObj.capacity.is_off || wrapupState.tmrwRawMins === 0);
    wrapupState.tmrwExistingMins = Number(dayObj.summary?.total_mins ?? dayObj.summary?.planned_mins ?? 0);
    wrapupState.tmrwAnchors = Array.isArray(dayObj.capacity.anchors) ? [...dayObj.capacity.anchors] : [];
    wrapupState.tmrwOrigEnergy = String(dayObj.capacity.energy || "normal");
    wrapupState.tmrwOrigNote = String(dayObj.setting?.note ?? dayObj.capacity.note ?? "");
  } else {
    const [y, m, d] = tomorrowIso.split("-").map(Number);
    const jsWd = new Date(Date.UTC(y, m - 1, d)).getUTCDay();
    const pyWd = (jsWd + 6) % 7;
    const preset = state.activePreset;
    const raw = Number(preset?.weekday_mins?.[String(pyWd)] ?? state.profile?.default_daily_mins ?? 240);
    wrapupState.tmrwRawMins = raw;
    wrapupState.tmrwBufferPct = Number(preset?.buffer_pct ?? state.profile?.buffer_pct ?? 20);
    wrapupState.tmrwIsOverride = false;
    wrapupState.tmrwIsOff = raw === 0;
    wrapupState.tmrwExistingMins = 0;
    wrapupState.tmrwAnchors = (preset?.anchors || [])
      .filter((a) => Array.isArray(a.days) && a.days.includes(pyWd) && a.title)
      .map((a) => {
        const span = a.start_time && a.end_time ? ` (${a.start_time}–${a.end_time})` : a.start_time ? ` (${a.start_time})` : "";
        return `${a.title}${span}`;
      });
    wrapupState.tmrwOrigEnergy = "normal";
    wrapupState.tmrwOrigNote = "";
  }
  wrapupState.tmrwEnergy = wrapupState.tmrwOrigEnergy;
  wrapupState.tmrwNote = wrapupState.tmrwOrigNote;
}

function defaultSplitSizes(totalMins) {
  const mins = Math.max(15, Number(totalMins) || 30);
  const starter = Math.max(10, Math.min(20, Math.round((mins * 0.35) / 5) * 5));
  const remainder = Math.max(10, mins - starter);
  return [starter, remainder];
}

export function openWrapUpDialog() {
  const todayObj = state.todayDay || state.days.find((d) => d.date === state.today) || state.days[0];
  if (!todayObj) return;

  const todayIso = todayObj.date;
  const tomorrowIso = addDaysIso(todayIso, 1);
  wrapupState.todayIso = todayIso;
  wrapupState.tomorrowIso = tomorrowIso;

  const allTasks = todayObj.tasks || [];
  const openTasks = allTasks.filter((t) => t.status === "todo");
  const doneTasks = allTasks.filter((t) => t.status === "done");
  wrapupState.doneTasks = doneTasks;
  wrapupState.doneBaseMins = doneTasks.reduce((a, t) => a + (Number(t.est_minutes) || 0), 0);

  const loadedTmrw = state.days.find((d) => d.date === tomorrowIso) || null;
  hydrateTomorrowFromDayObj(loadedTmrw, tomorrowIso);

  wrapupState.items = openTasks.map((task) => {
    const [c1m, c2m] = defaultSplitSizes(task.est_minutes);
    const defaultChoice =
      wrapupState.tmrwIsOff || task.tier === "want" ? "backlog" : "tmrw";
    return {
      task,
      choice: defaultChoice,
      splitOpen: false,
      splitApplied: false,
      keepParent: !task.parent_id,
      chunk1Title: `${task.title}: starter step`,
      chunk1Mins: c1m,
      chunk2Title: `${task.title}: follow-up`,
      chunk2Mins: c2m,
    };
  });

  $("wrapup-dialog-title").textContent = `Wrap Up ${formatDayLabel(todayIso, state.today)}`;
  $("wrapup-tmrw-heading").textContent = formatDayLabel(tomorrowIso, state.today);
  const noteInput = $("wrapup-tmrw-note");
  if (noteInput) noteInput.value = wrapupState.tmrwNote;

  renderWrapUpDialog();
  openDialog($("wrapup-dialog"));

  // If Tomorrow wasn't in the currently shifted Upcoming window, fetch it read-only to hydrate live capacity.
  if (!loadedTmrw) {
    const token = wrapupHydrateEpoch.next();
    apiFetch(`/api/board?start=${encodeURIComponent(tomorrowIso)}&days=1`, { signal: token.signal })
      .then((res) => {
        if (!token.isCurrent()) return;
        const fetched = (res?.days || []).find((d) => d.date === tomorrowIso);
        if (!fetched) return;
        const noteUntouched = wrapupState.tmrwNote === wrapupState.tmrwOrigNote;
        const energyUntouched = wrapupState.tmrwEnergy === wrapupState.tmrwOrigEnergy;
        const userEnergy = wrapupState.tmrwEnergy;
        const userNote = wrapupState.tmrwNote;
        hydrateTomorrowFromDayObj(fetched, tomorrowIso);
        if (!energyUntouched) {
          wrapupState.tmrwEnergy = userEnergy;
        }
        if (!noteUntouched) {
          wrapupState.tmrwNote = userNote;
        } else if ($("wrapup-tmrw-note")) {
          $("wrapup-tmrw-note").value = wrapupState.tmrwNote;
        }
        renderWrapUpDialog();
      })
      .catch(() => {});
  }
}

export function renderWrapUpTomorrowPreview() {
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-wrapup-energy]"))) {
    btn.setAttribute("aria-pressed", String(btn.dataset.wrapupEnergy === wrapupState.tmrwEnergy));
  }

  const usable = computeWrapUpTomorrowUsable({
    rawMins: wrapupState.tmrwRawMins,
    bufferPct: wrapupState.tmrwBufferPct,
    isOverride: wrapupState.tmrwIsOverride,
    energy: wrapupState.tmrwEnergy,
  });

  let incoming = 0;
  for (const item of wrapupState.items) {
    if (item.choice === "tmrw") {
      incoming += item.splitApplied ? item.chunk1Mins : (Number(item.task.est_minutes) || 0);
    }
  }

  const existing = wrapupState.tmrwExistingMins;
  const total = existing + incoming;
  const denom = Math.max(usable, total, 1);
  const exPct = existing > 0 ? Math.min(100, Math.max(1, Math.round((existing / denom) * 100))) : 0;
  const inPct = incoming > 0 ? Math.min(100 - exPct, Math.max(1, Math.round((incoming / denom) * 100))) : 0;
  const overBy = usable === 0 ? total : Math.max(0, total - usable);

  const bar = $("wrapup-tmrw-bar");
  const fEx = $("wrapup-tmrw-fill-existing");
  const fIn = $("wrapup-tmrw-fill-incoming");
  if (fEx) {
    fEx.hidden = exPct <= 0;
    fEx.style.setProperty("--seg", `${exPct}%`);
  }
  if (fIn) {
    fIn.hidden = inPct <= 0;
    fIn.style.setProperty("--seg", `${inPct}%`);
  }
  if (bar) {
    bar.classList.toggle("over", overBy > 0);
    const loadPct = usable > 0 ? Math.min(100, Math.round((total / usable) * 100)) : (total > 0 ? 100 : 0);
    bar.setAttribute("aria-valuenow", String(loadPct));
  }

  const capLabel = $("wrapup-tmrw-cap-label");
  if (capLabel) {
    capLabel.textContent = wrapupState.tmrwIsOff
      ? `${formatMins(total)} projected · Day off`
      : `${formatMins(total)} / ${formatMins(usable)} usable`;
  }

  const deltaEl = $("wrapup-tmrw-delta");
  if (deltaEl) {
    if (wrapupState.tmrwIsOff) {
      deltaEl.className = total > 0 ? "tb-delta tb-delta-neg" : "tb-delta tb-delta-flat";
      deltaEl.textContent = total > 0 ? `Over by ${formatMins(total)}` : "Day off";
    } else if (overBy > 0) {
      deltaEl.className = "tb-delta tb-delta-neg";
      deltaEl.textContent = `Over by ${formatMins(overBy)}`;
    } else if (usable > 0 && total >= usable * 0.85) {
      deltaEl.className = "tb-delta tb-delta-flat";
      deltaEl.textContent = "Full";
    } else {
      deltaEl.className = "tb-delta tb-delta-pos";
      deltaEl.textContent = `${formatMins(Math.max(0, usable - total))} free`;
    }
  }

  const ancEl = $("wrapup-tmrw-anchors");
  if (ancEl) {
    const parts = [];
    if (wrapupState.tmrwAnchors.length) parts.push(`Fixed: ${wrapupState.tmrwAnchors.join(", ")}`);
    parts.push(`Already scheduled: ${formatMins(existing)}`);
    if (wrapupState.tmrwNote.trim()) parts.push(`Note: ${wrapupState.tmrwNote.trim()}`);
    ancEl.textContent = parts.join(" · ");
  }

  const subEl = $("wrapup-tmrw-cap-sub");
  if (subEl) {
    const paceLabel =
      wrapupState.tmrwEnergy === "light"
        ? "Light pace"
        : wrapupState.tmrwEnergy === "high"
          ? "High focus"
          : "Normal pace";
    subEl.textContent = `Existing ${formatMins(existing)} + Migrating ${formatMins(incoming)} · ${paceLabel} (${wrapupState.tmrwBufferPct}% buffer)`;
  }
}

export function renderWrapUpDialog() {
  const extraDoneItems = wrapupState.items.filter((i) => i.choice === "done");
  const totalDoneCount = wrapupState.doneTasks.length + extraDoneItems.length;
  const totalDoneMins =
    wrapupState.doneBaseMins +
    extraDoneItems.reduce((a, i) => a + (Number(i.task.est_minutes) || 0), 0);

  const ledgerBadge = $("wrapup-ledger-badge");
  if (ledgerBadge) {
    ledgerBadge.textContent = `${totalDoneCount} completed · ${formatMins(totalDoneMins)}`;
  }

  const doneDetails = $("wrapup-done-details");
  const doneSummary = $("wrapup-done-summary");
  const doneList = $("wrapup-done-list");
  if (doneDetails && doneSummary && doneList) {
    const combinedDone = [
      ...wrapupState.doneTasks.map((t) => ({ title: t.title, mins: t.est_minutes, tier: t.tier })),
      ...extraDoneItems.map((i) => ({ title: i.task.title, mins: i.task.est_minutes, tier: i.task.tier })),
    ];
    doneDetails.hidden = combinedDone.length === 0;
    doneSummary.textContent = `Completed today (${combinedDone.length} item${combinedDone.length === 1 ? "" : "s"} · ${formatMins(totalDoneMins)})`;
    doneList.replaceChildren();
    for (const d of combinedDone) {
      const li = document.createElement("li");
      const left = document.createElement("span");
      left.textContent = d.title;
      const right = document.createElement("span");
      right.className = "num muted";
      right.textContent = `${formatMins(d.mins)} · ${TIER_LABELS[d.tier] || "Should"}`;
      li.append(left, right);
      doneList.append(li);
    }
  }

  renderWrapUpTomorrowPreview();

  const list = $("wrapup-mig-list");
  const allDoneEl = $("wrapup-all-done");
  if (!list) return;
  list.replaceChildren();

  if (allDoneEl) allDoneEl.hidden = wrapupState.items.length > 0;

  let tmrwCount = 0;
  let blCount = 0;
  let doneCount = 0;
  let dropCount = 0;

  for (const item of wrapupState.items) {
    if (item.choice === "tmrw") tmrwCount += 1;
    else if (item.choice === "backlog") blCount += 1;
    else if (item.choice === "done") doneCount += 1;
    else if (item.choice === "drop") dropCount += 1;

    const task = item.task;
    const card = document.createElement("div");
    card.className = `wrapup-mig-item tier-${task.tier || "should"}`;

    const rowTop = document.createElement("div");
    rowTop.className = "wrapup-mig-top";

    const info = document.createElement("div");
    const title = document.createElement("div");
    title.className = "wrapup-mig-title";
    title.textContent = task.title;

    const meta = document.createElement("div");
    meta.className = "wrapup-mig-meta";
    const tierBadge = document.createElement("span");
    tierBadge.className = `badge badge-${task.tier || "should"}`;
    tierBadge.textContent = TIER_LABELS[task.tier] || "Should";
    meta.append(tierBadge);

    const durSpan = document.createElement("span");
    durSpan.className = "tiny muted num";
    durSpan.textContent = item.splitApplied
      ? `${formatMins(item.chunk1Mins)} tmrw + ${formatMins(item.chunk2Mins)} backlog`
      : [formatMins(task.est_minutes), task.tag].filter(Boolean).join(" · ");
    meta.append(durSpan);

    if (task.effort === "deep") {
      const deepBadge = document.createElement("span");
      deepBadge.className = "badge";
      deepBadge.textContent = "Deep";
      meta.append(deepBadge);
    }
    if (Number(task.rollover_count || 0) >= 2) {
      const rollBadge = document.createElement("span");
      rollBadge.className = "badge badge-warn num";
      rollBadge.textContent = `Moved ${task.rollover_count}x`;
      meta.append(rollBadge);
    }
    if (item.splitApplied) {
      const splitBadge = document.createElement("span");
      splitBadge.className = "badge badge-ok";
      splitBadge.textContent = "Split into 2 chunks";
      meta.append(splitBadge);
    }
    info.append(title, meta);
    rowTop.append(info);

    const canSplit = Number(task.rollover_count || 0) >= 2 || Number(task.est_minutes || 0) >= 45;
    if (canSplit) {
      const splitBtn = document.createElement("button");
      splitBtn.type = "button";
      splitBtn.className = "btn btn-secondary btn-sm";
      const sp = document.createElement("span");
      sp.textContent = item.splitApplied ? "Unsplit" : "Split (2)";
      splitBtn.append(sp);
      splitBtn.addEventListener("click", () => {
        if (item.splitApplied) {
          item.splitApplied = false;
          item.splitOpen = false;
        } else {
          item.splitOpen = !item.splitOpen;
        }
        renderWrapUpDialog();
      });
      rowTop.append(splitBtn);
    }
    card.append(rowTop);

    if (item.splitOpen) {
      const panel = document.createElement("div");
      panel.className = "wrapup-split-panel";

      const intro = document.createElement("div");
      intro.className = "tiny";
      const introStrong = document.createElement("strong");
      introStrong.textContent = "Split into 2 steps: ";
      intro.append(introStrong, document.createTextNode("starter chunk tomorrow, follow-up in Backlog."));

      const chunksGrid = document.createElement("div");
      chunksGrid.className = "wrapup-split-chunks";

      const buildChunkBox = (labelText, titleVal, minsVal, onTitle, onMins) => {
        const box = document.createElement("div");
        box.className = "wrapup-split-box";
        const lbl = document.createElement("span");
        lbl.className = "tiny muted";
        lbl.textContent = labelText;

        const row = document.createElement("div");
        row.className = "wrapup-split-inputs";

        const tInp = disableAutofill(document.createElement("input"));
        tInp.type = "text";
        tInp.className = "tb-input";
        tInp.value = titleVal;
        tInp.placeholder = "Chunk title";
        tInp.maxLength = 240;
        tInp.setAttribute("aria-label", `${labelText} title`);
        tInp.addEventListener("input", () => onTitle(tInp.value));

        const mInp = disableAutofill(document.createElement("input"));
        mInp.type = "number";
        mInp.className = "tb-input wrapup-split-mins";
        mInp.min = "5";
        mInp.max = "240";
        mInp.step = "5";
        mInp.value = String(minsVal);
        mInp.setAttribute("aria-label", `${labelText} minutes`);
        mInp.addEventListener("input", () => onMins(Math.max(5, Math.min(240, Number(mInp.value) || 15))));

        row.append(tInp, mInp);
        box.append(lbl, row);
        return box;
      };

      const box1 = buildChunkBox(
        "Starter (Tomorrow)",
        item.chunk1Title,
        item.chunk1Mins,
        (v) => { item.chunk1Title = v; },
        (v) => { item.chunk1Mins = v; },
      );
      const box2 = buildChunkBox(
        "Follow-up (Backlog)",
        item.chunk2Title,
        item.chunk2Mins,
        (v) => { item.chunk2Title = v; },
        (v) => { item.chunk2Mins = v; },
      );
      chunksGrid.append(box1, box2);

      const panelActions = document.createElement("div");
      panelActions.className = "wrapup-split-actions";
      const cancelSplit = document.createElement("button");
      cancelSplit.type = "button";
      cancelSplit.className = "btn btn-ghost btn-sm";
      cancelSplit.textContent = "Cancel";
      cancelSplit.addEventListener("click", () => {
        item.splitOpen = false;
        renderWrapUpDialog();
      });

      const applySplit = document.createElement("button");
      applySplit.type = "button";
      applySplit.className = "btn btn-primary btn-sm";
      applySplit.textContent = "Apply Split";
      applySplit.addEventListener("click", () => {
        item.chunk1Title = item.chunk1Title.trim() || `${task.title}: starter step`;
        item.chunk2Title = item.chunk2Title.trim() || `${task.title}: follow-up`;
        item.splitApplied = true;
        item.splitOpen = false;
        item.choice = "tmrw";
        renderWrapUpDialog();
      });
      panelActions.append(cancelSplit, applySplit);

      const keepRow = document.createElement("label");
      keepRow.className = "wrapup-keep-parent-row tiny";
      const keepCb = disableAutofill(document.createElement("input"));
      keepCb.type = "checkbox";
      keepCb.checked = Boolean(item.keepParent);
      keepCb.addEventListener("change", () => {
        item.keepParent = keepCb.checked;
      });
      const keepTxt = document.createElement("span");
      keepTxt.textContent = "Keep parent task in Backlog for chunk progress tracking";
      keepRow.append(keepCb, keepTxt);

      panel.append(intro, chunksGrid, keepRow, panelActions);
      card.append(panel);
    }

    const actions = document.createElement("div");
    actions.className = "wrapup-mig-actions";
    actions.setAttribute("role", "group");
    actions.setAttribute("aria-label", `Migrate ${task.title}`);

    const choices = [
      { key: "tmrw", label: "Tmrw", icon: "arrow-right" },
      { key: "backlog", label: "Backlog", icon: "chevron-down" },
      { key: "done", label: "Done", icon: "check" },
      { key: "drop", label: "Drop", icon: "close" },
    ];
    for (const c of choices) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "wrapup-mig-btn";
      b.dataset.choice = c.key;
      b.setAttribute("aria-pressed", String(item.choice === c.key));
      const sp = document.createElement("span");
      sp.textContent = c.label;
      b.append(tbIcon(c.icon, "sm"), sp);
      b.addEventListener("click", () => {
        item.choice = c.key;
        if (c.key !== "tmrw") item.splitApplied = false;
        renderWrapUpDialog();
      });
      actions.append(b);
    }
    card.append(actions);
    list.append(card);
  }

  const summaryEl = $("wrapup-summary");
  if (summaryEl) {
    summaryEl.textContent = wrapupState.items.length
      ? `${tmrwCount} to Tomorrow · ${blCount} to Backlog · ${doneCount} done · ${dropCount} dropped`
      : "Tomorrow settings ready to save";
  }
}

export async function commitWrapUpDialog(e) {
  e.preventDefault();
  const commitBtn = $("wrapup-commit-btn");
  setButtonLoading(commitBtn, true);

  const tomorrowIso = wrapupState.tomorrowIso;
  const energyChanged = wrapupState.tmrwEnergy !== wrapupState.tmrwOrigEnergy;
  const noteChanged = wrapupState.tmrwNote.trim() !== wrapupState.tmrwOrigNote.trim();
  const prevEnergy = wrapupState.tmrwOrigEnergy;
  const prevNote = wrapupState.tmrwOrigNote;

  const splitItems = wrapupState.items.filter((i) => i.choice === "tmrw" && i.splitApplied);
  const tmrwIds = wrapupState.items.filter((i) => i.choice === "tmrw" && !i.splitApplied).map((i) => i.task.id);
  const backlogIds = wrapupState.items.filter((i) => i.choice === "backlog").map((i) => i.task.id);
  const doneIds = wrapupState.items.filter((i) => i.choice === "done").map((i) => i.task.id);
  const dropIds = wrapupState.items.filter((i) => i.choice === "drop").map((i) => i.task.id);

  const movedSnapshots = wrapupState.items
    .filter((i) => !(i.choice === "tmrw" && i.splitApplied))
    .map((i) => ({
      id: i.task.id,
      scheduled_date: i.task.scheduled_date || "",
      time_slot: i.task.time_slot || "anytime",
      status: i.task.status || "todo",
    }));
  /** @type {Array<{ origId: string, origSlot: string, createdIds: string[] }>} */
  const splitUndoRecords = [];

  try {
    for (const item of splitItems) {
      const res = await apiFetch(`/api/tasks/${encodeURIComponent(item.task.id)}/split`, {
        method: "POST",
        body: {
          replace_original: !item.keepParent,
          chunks: [
            {
              title: item.chunk1Title,
              est_minutes: item.chunk1Mins,
              scheduled_date: tomorrowIso,
              tier: item.task.tier,
              tag: item.task.tag,
              effort: item.task.effort,
              due_date: item.task.due_date || "",
            },
            {
              title: item.chunk2Title,
              est_minutes: item.chunk2Mins,
              scheduled_date: "",
              tier: item.task.tier,
              tag: item.task.tag,
              effort: item.task.effort,
              due_date: item.task.due_date || "",
            },
          ],
        },
      });
      splitUndoRecords.push({
        origId: item.task.id,
        origSlot: item.task.time_slot || "anytime",
        createdIds: (res?.tasks || []).map((t) => t.id),
      });
    }

    if (tmrwIds.length) {
      await apiFetch("/api/tasks/rollover", {
        method: "POST",
        body: { action: "date", target_date: tomorrowIso, task_ids: tmrwIds },
      });
    }
    if (backlogIds.length) {
      await apiFetch("/api/tasks/rollover", {
        method: "POST",
        body: { action: "backlog", task_ids: backlogIds },
      });
    }
    if (doneIds.length) {
      await apiFetch("/api/tasks/rollover", {
        method: "POST",
        body: { action: "done", task_ids: doneIds },
      });
    }
    if (dropIds.length) {
      await apiFetch("/api/tasks/rollover", {
        method: "POST",
        body: { action: "drop", task_ids: dropIds },
      });
    }

    if (energyChanged || noteChanged) {
      await apiFetch(`/api/days/${encodeURIComponent(tomorrowIso)}`, {
        method: "PUT",
        body: { energy: wrapupState.tmrwEnergy, note: wrapupState.tmrwNote.trim() },
      });
    }

    closeDialog($("wrapup-dialog"));
    await loadBoard({ silent: true });

    if (wrapupState.items.length === 0) {
      ariaNotify("Saved tomorrow settings.");
      return;
    }

    const summaryText = $("wrapup-summary")?.textContent || "Day wrapped up";
    showUndoToast(`Wrapped up ${formatDayLabel(wrapupState.todayIso, state.today)}: ${summaryText}.`, {
      tone: "ok",
      durationMs: 5000,
      onUndo: async () => {
        try {
          for (const rec of splitUndoRecords) {
            for (const cid of rec.createdIds) {
              await apiFetch(`/api/tasks/${encodeURIComponent(cid)}`, { method: "DELETE" });
            }
            await apiFetch(`/api/tasks/${encodeURIComponent(rec.origId)}`, {
              method: "PATCH",
              body: {
                status: "todo",
                scheduled_date: wrapupState.todayIso,
                time_slot: rec.origSlot || "anytime",
              },
            });
          }
          for (const snap of movedSnapshots) {
            await apiFetch(`/api/tasks/${encodeURIComponent(snap.id)}`, {
              method: "PATCH",
              body: {
                scheduled_date: snap.scheduled_date,
                time_slot: snap.time_slot,
                status: snap.status,
              },
            });
          }
          if (energyChanged || noteChanged) {
            await apiFetch(`/api/days/${encodeURIComponent(tomorrowIso)}`, {
              method: "PUT",
              body: { energy: prevEnergy, note: prevNote },
            });
          }
          await loadBoard({ silent: true });
          ariaNotify("Undid daily wrap-up.");
        } catch (undoErr) {
          showToast(undoErr.message || "Could not undo wrap-up.", { tone: "danger" });
        }
      },
    });
  } catch (err) {
    showToast(err.message || "Could not finish wrap-up.", { tone: "danger" });
  } finally {
    setButtonLoading(commitBtn, false);
  }
}

export function wireWrapUpEvents() {
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-wrapup-energy]"))) {
    btn.addEventListener("click", () => {
      wrapupState.tmrwEnergy = btn.dataset.wrapupEnergy || "normal";
      renderWrapUpTomorrowPreview();
    });
  }
  $("wrapup-tmrw-note")?.addEventListener("input", (e) => {
    wrapupState.tmrwNote = e.target.value;
    renderWrapUpTomorrowPreview();
  });
  $("wrapup-dialog-form")?.addEventListener("submit", commitWrapUpDialog);
}
