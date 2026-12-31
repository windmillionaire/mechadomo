import { makeUiIcon, scrollIntoViewSafe } from "toolbox-ui";
import { apiJson } from "../api.js";
import { $, confirmAction, setBtnLabel, showToast } from "../dom.js";
import {
  GOAL_FILTERS,
  GOAL_SHORT_TEXT,
  effortDisplay,
  experimentStatusBadgeClass,
  experimentStatusLabel,
  fmtDelta,
  fmtScore,
  formatClock,
  formatReminderSchedule,
  localDateIso,
  prettyShortDate,
  titleCaseLabel,
  weekdayLetter,
} from "../format.js";
import { buildPendingCheckinMap } from "../offline.js";
import { actions, facetSpec, state } from "../state.js";

function nextDotCheckinStatus(curStatus) {
  if (!curStatus) return "done";
  if (curStatus === "done") return "partial";
  if (curStatus === "partial") return "skipped";
  return "clear";
}

export function renderLabActiveExperiments() {
  const box = $("lab-active-exp-container");
  if (!box) return;
  box.replaceChildren();
  const exps = (state.dashboard?.analytics?.experiments || []).filter((e) => e.status === "active");
  if (!exps.length) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  const todayIso = localDateIso();
  const pendingCheckinByKey = buildPendingCheckinMap();
  const fLbl = facetSpec("focus").label;
  const mLbl = facetSpec("mood").label;

  for (const exp of exps) {
    const queuedToday = pendingCheckinByKey.get(`${exp.id}:${todayIso}`);
    const effectiveStatus =
      queuedToday !== undefined
        ? queuedToday === "clear"
          ? ""
          : queuedToday
        : exp.today_status;

    const hasAnyQueued = (exp.recent_dates || []).some((d) =>
      pendingCheckinByKey.has(`${exp.id}:${d.date}`),
    );
    const needsCheckin = !effectiveStatus;
    const needsAction = needsCheckin || Boolean(exp.ready_for_verdict);
    const linkedRem = (state.reminders || []).find((r) => r.target_id === exp.id) || null;

    const card = document.createElement("article");
    card.className = needsAction ? "exp-active-card is-needs-action" : "exp-active-card";

    const cardHead = document.createElement("div");
    cardHead.className = "exp-card-head";

    const titleRow = document.createElement("div");
    titleRow.className = "exp-title-row";

    const title = document.createElement("h2");
    title.className = "exp-title";
    title.textContent = exp.title;
    titleRow.append(title);

    if (exp.ready_for_verdict) {
      const bReview = document.createElement("span");
      bReview.className = "badge badge-warn";
      bReview.textContent = "Ready to review";
      titleRow.append(bReview);
    } else if (needsCheckin) {
      const bCheckin = document.createElement("span");
      bCheckin.className = "badge badge-warn";
      bCheckin.textContent = "Check in today";
      titleRow.append(bCheckin);
    }
    if (hasAnyQueued) {
      const bq = document.createElement("span");
      bq.className = "badge badge-warn";
      bq.textContent = "Queued Offline";
      titleRow.append(bq);
    }

    const meta = document.createElement("div");
    meta.className = "exp-meta-row";
    const b1 = document.createElement("span");
    b1.className = "badge badge-accent num";
    b1.textContent = `Day ${exp.elapsed_days} of ${exp.target_days}`;
    const b2 = document.createElement("span");
    b2.className = "badge";
    b2.textContent = effortDisplay(exp.effort || exp.lift);
    meta.append(b1, b2);

    const remBtn = document.createElement("button");
    remBtn.type = "button";
    if (linkedRem) {
      remBtn.className = linkedRem.enabled
        ? "btn btn-reminder-active btn-sm exp-bell-btn"
        : "btn btn-ghost btn-sm exp-bell-btn";
      const lbl = linkedRem.enabled
        ? formatReminderSchedule(linkedRem, { compact: true })
        : `${formatClock(linkedRem.time_hhmm)} (paused)`;
      setBtnLabel(remBtn, lbl, { icon: "bell" });
      remBtn.title = `Edit reminder for ${exp.title}`;
    } else {
      remBtn.className = "btn-icon btn-icon-ghost exp-bell-icon-btn";
      remBtn.setAttribute("aria-label", `Set reminder for ${exp.title}`);
      remBtn.title = `Set reminder for ${exp.title}`;
      remBtn.append(makeUiIcon("bell"));
    }
    remBtn.addEventListener("click", () =>
      actions.openReminderDialog({
        targetType: "experiment",
        targetId: exp.id,
        title: exp.title,
        body: exp.rule_text || "",
        url: "/#tab=lab",
        existingReminder: linkedRem,
      }),
    );
    meta.append(remBtn);

    cardHead.append(titleRow, meta);

    const rule = document.createElement("p");
    rule.className = "exp-rule";
    rule.textContent = exp.rule_text;

    const progWrap = document.createElement("div");
    progWrap.className = "exp-progress-wrap";
    const progHead = document.createElement("div");
    progHead.className = "exp-progress-head num";
    const progLeft = document.createElement("span");
    const targetDays = Math.max(1, Number(exp.target_days) || 7);
    const cycleDone = Number(exp.cycle_done) || 0;
    const cyclePartial = Number(exp.cycle_partial) || 0;
    progLeft.textContent =
      cyclePartial > 0
        ? `${cycleDone}/${targetDays} done (${cyclePartial} partial)`
        : `${cycleDone}/${targetDays} done`;

    const progRight = document.createElement("span");
    const rightBits = [];
    if ((exp.current_streak || 0) > 0) rightBits.push(`${exp.current_streak}d streak`);
    if ((exp.days_remaining ?? 0) > 0) rightBits.push(`${exp.days_remaining}d left`);
    else rightBits.push("Trial window complete");
    progRight.textContent = rightBits.join(" · ");
    progHead.append(progLeft, progRight);

    const progBar = document.createElement("div");
    progBar.className = "tb-progress exp-progress";
    progBar.setAttribute("role", "progressbar");
    progBar.setAttribute("aria-valuemin", "0");
    progBar.setAttribute("aria-valuemax", String(targetDays));
    progBar.setAttribute("aria-valuenow", String(Math.min(cycleDone, targetDays)));
    progBar.setAttribute("aria-label", `${exp.title}: ${cycleDone} of ${targetDays} days done`);
    const progFill = document.createElement("span");
    progFill.className = "tb-progress-fill exp-progress-fill";
    progFill.style.setProperty("--progress", String(Math.max(0, Math.min(1, cycleDone / targetDays))));
    progBar.append(progFill);
    progWrap.append(progHead, progBar);

    const checkRow = document.createElement("div");
    checkRow.className = "exp-check-row";

    const pair = document.createElement("div");
    pair.className = "exp-btn-pair";

    const doneBtn = document.createElement("button");
    doneBtn.type = "button";
    doneBtn.className =
      effectiveStatus === "done" ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
    doneBtn.setAttribute("aria-pressed", String(effectiveStatus === "done"));
    setBtnLabel(doneBtn, "Done today", { icon: effectiveStatus === "done" ? "check" : "" });
    doneBtn.addEventListener("click", () =>
      actions.toggleExperimentCheckin(exp.id, effectiveStatus === "done" ? "clear" : "done", todayIso),
    );

    const partialBtn = document.createElement("button");
    partialBtn.type = "button";
    partialBtn.className =
      effectiveStatus === "partial" ? "btn btn-partial-active btn-sm" : "btn btn-secondary btn-sm";
    partialBtn.setAttribute("aria-pressed", String(effectiveStatus === "partial"));
    setBtnLabel(partialBtn, "Partial", { icon: effectiveStatus === "partial" ? "check" : "" });
    partialBtn.addEventListener("click", () =>
      actions.toggleExperimentCheckin(
        exp.id,
        effectiveStatus === "partial" ? "clear" : "partial",
        todayIso,
      ),
    );

    const skipBtn = document.createElement("button");
    skipBtn.type = "button";
    skipBtn.className =
      effectiveStatus === "skipped" ? "btn btn-secondary btn-sm" : "btn btn-ghost btn-sm";
    skipBtn.setAttribute("aria-pressed", String(effectiveStatus === "skipped"));
    setBtnLabel(skipBtn, effectiveStatus === "skipped" ? "Skipped" : "Skip");
    skipBtn.addEventListener("click", () =>
      actions.toggleExperimentCheckin(
        exp.id,
        effectiveStatus === "skipped" ? "clear" : "skipped",
        todayIso,
      ),
    );

    pair.append(doneBtn, partialBtn, skipBtn);

    if (exp.ready_for_verdict) {
      const verdictBtn = document.createElement("button");
      verdictBtn.type = "button";
      verdictBtn.className = "btn btn-warm btn-sm";
      setBtnLabel(verdictBtn, "Review");
      verdictBtn.addEventListener("click", () => actions.openVerdictDialog(exp));
      pair.append(verdictBtn);
    }

    const dots = document.createElement("div");
    dots.className = "dot-strip";
    dots.setAttribute("role", "group");
    dots.setAttribute("aria-label", `${exp.title} last 7 days check-ins`);
    for (const d of exp.recent_dates || []) {
      const qDot = pendingCheckinByKey.get(`${exp.id}:${d.date}`);
      const st = qDot !== undefined ? (qDot === "clear" ? "" : qDot) : d.status || "";
      const nextSt = nextDotCheckinStatus(st);

      const dotBtn = document.createElement("button");
      dotBtn.type = "button";
      dotBtn.className = `day-dot-btn${d.date === todayIso ? " is-selected" : ""}`;
      const statusText = st || "unlogged";
      const nextText = nextSt === "clear" ? "clear" : nextSt;
      dotBtn.title = `${prettyShortDate(d.date)}: ${statusText} (click to set ${nextText})`;
      dotBtn.setAttribute(
        "aria-label",
        `${prettyShortDate(d.date)}: ${statusText}. Activate to mark ${nextText}.`,
      );
      dotBtn.addEventListener("click", () => actions.toggleExperimentCheckin(exp.id, nextSt, d.date));

      const dot = document.createElement("span");
      dot.className = `day-dot ${st}`.trim();
      dot.setAttribute("aria-hidden", "true");
      const dayLbl = document.createElement("span");
      dayLbl.className = "day-dot-label";
      dayLbl.setAttribute("aria-hidden", "true");
      dayLbl.textContent = weekdayLetter(d.date);
      dotBtn.append(dot, dayLbl);
      dots.append(dotBtn);
    }

    checkRow.append(pair, dots);
    card.append(cardHead, rule, progWrap, checkRow);

    if (exp.impact?.sufficient) {
      const impRow = document.createElement("div");
      impRow.className = "exp-impact-preview num";
      const fOn = exp.impact.focus_on;
      const fOff = exp.impact.focus_off;
      const mOn = exp.impact.mood_on;
      const mOff = exp.impact.mood_off;
      const baseShort =
        exp.impact.baseline_mode === "pre_trial_7d" ? "pre-trial 7d" : "non-done days";

      const baseTag = document.createElement("span");
      baseTag.className = "badge exp-baseline-badge";
      baseTag.textContent =
        exp.impact.baseline_mode === "pre_trial_7d"
          ? `vs pre-trial 7d (${exp.impact.off_days}d)`
          : `vs non-done (${exp.impact.off_days}d)`;
      impRow.append(baseTag);

      const fGroup = document.createElement("span");
      fGroup.className = "exp-impact-item";
      const fSpan = document.createElement("span");
      fSpan.textContent = `${fLbl} ${fmtScore(fOn)} vs ${fmtScore(fOff)}`;
      fGroup.append(fSpan);

      if (fOn != null && fOff != null) {
        const fDelta = Math.round((fOn - fOff) * 100) / 100;
        if (Math.abs(fDelta) >= 0.1) {
          const dBadge = document.createElement("span");
          dBadge.className = fDelta > 0 ? "delta-pos" : "delta-neg";
          dBadge.textContent = `(${fmtDelta(fDelta)})`;
          fGroup.append(dBadge);
        }
      }
      impRow.append(fGroup);

      if (mOn != null || mOff != null) {
        const mGroup = document.createElement("span");
        mGroup.className = "exp-impact-item muted";
        mGroup.textContent = `${mLbl} ${fmtScore(mOn)} vs ${fmtScore(mOff)}`;
        if (mOn != null && mOff != null) {
          const mDelta = Math.round((mOn - mOff) * 100) / 100;
          if (Math.abs(mDelta) >= 0.1) {
            const mdBadge = document.createElement("span");
            mdBadge.className = mDelta > 0 ? "delta-pos" : "delta-neg";
            mdBadge.textContent = `(${fmtDelta(mDelta)})`;
            mGroup.append(mdBadge);
          }
        }
        impRow.append(mGroup);
      }
      impRow.title = `Comparing ${exp.impact.on_days} done days against ${baseShort}`;
      card.append(impRow);
    } else if ((exp.impact?.on_days || 0) > 0) {
      const hint = document.createElement("div");
      hint.className = "tiny muted num";
      hint.textContent = `Comparison shows after 2 done & 2 baseline days (${exp.impact.on_days} done · ${exp.impact.off_days} baseline so far).`;
      card.append(hint);
    }

    box.append(card);
  }
}

export function renderRotateReady() {
  const box = $("rotate-ready-container");
  if (!box) return;
  box.replaceChildren();
  const ready = state.dashboard?.analytics?.rotate_ready || [];
  if (!ready.length) return;

  for (const exp of ready) {
    const card = document.createElement("div");
    card.className = "exp-active-card rotate-ready-card is-needs-action";

    const head = document.createElement("div");
    head.className = "exp-card-head";

    const titleRow = document.createElement("div");
    titleRow.className = "exp-title-row";

    const h = document.createElement("h2");
    h.className = "exp-title";
    h.textContent = exp.title;

    const b = document.createElement("span");
    b.className = "badge badge-warn";
    b.textContent = "Ready to retest";
    titleRow.append(h, b);

    head.append(titleRow);

    const foot = document.createElement("div");
    foot.className = "rotate-ready-foot";

    const p = document.createElement("p");
    p.className = "exp-rule";
    p.textContent = exp.verdict_note || exp.rule_text;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-warm btn-sm";
    setBtnLabel(btn, "Run again (7 days)");
    btn.addEventListener("click", async () => {
      await apiJson(`/api/experiments/${exp.id}`, {
        method: "PATCH",
        body: JSON.stringify({ status: "active", start_date: localDateIso() }),
      });
      showToast(`Started "${exp.title}"`);
      await actions.loadDashboard();
      const box = $("lab-active-exp-container");
      if (box) scrollIntoViewSafe(box, { behavior: "smooth", block: "start" });
    });

    foot.append(p, btn);
    card.append(head, foot);
    box.append(card);
  }
}

export async function quickUpdateExperiment(
  expId,
  updates,
  { toastMessage = "Updated", onSuccess = null } = {},
) {
  try {
    await apiJson(`/api/experiments/${expId}`, {
      method: "PATCH",
      body: JSON.stringify(updates),
    });
    showToast(toastMessage, { tone: "ok" });
    await actions.loadDashboard();
    if (typeof onSuccess === "function") onSuccess();
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

export function renderExperimentsList() {
  const listBox = $("experiments-list");
  if (!listBox) return;
  listBox.replaceChildren();
  const analytics = state.dashboard?.analytics;
  if (!analytics) return;

  const nonHabits = (analytics.experiments || []).filter((e) => e.status !== "playbook");
  const exps = nonHabits.filter(
    (e) => state.experimentsFilter === "all" || e.status === state.experimentsFilter,
  );
  if (!exps.length) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    const labelMap = { shelved: "Paused", active: "Active", archived: "Archived" };
    p.textContent =
      state.experimentsFilter === "all"
        ? "No experiments yet. Pick one below to try for a week."
        : `Nothing in "${labelMap[state.experimentsFilter] || state.experimentsFilter}" yet.`;
    listBox.append(p);
    return;
  }

  const fLbl = facetSpec("focus").label;
  const mLbl = facetSpec("mood").label;

  for (const exp of exps) {
    const card = document.createElement("div");
    card.className = "playbook-item";

    const head = document.createElement("div");
    head.className = "playbook-item-head";
    const title = document.createElement("strong");
    title.textContent = exp.title;
    const badges = document.createElement("div");
    badges.className = "exp-meta-row";
    const sb = document.createElement("span");
    sb.className = experimentStatusBadgeClass(exp.status);
    sb.textContent =
      exp.status === "active"
        ? `Testing · Day ${exp.elapsed_days}/${exp.target_days}`
        : experimentStatusLabel(exp.status);
    const eb = document.createElement("span");
    eb.className = "badge";
    eb.textContent = effortDisplay(exp.effort || exp.lift);
    badges.append(sb, eb);
    head.append(title, badges);

    const rule = document.createElement("div");
    rule.className = "muted tiny";
    rule.textContent = exp.rule_text;

    card.append(head, rule);

    if (exp.verdict_note) {
      const vn = document.createElement("div");
      vn.className = "tiny";
      vn.textContent = `Notes: ${exp.verdict_note}`;
      card.append(vn);
    }

    if (exp.impact?.sufficient) {
      const imp = document.createElement("div");
      imp.className = "tiny muted num";
      const baseLbl =
        exp.impact.baseline_mode === "pre_trial_7d" ? "pre-trial 7d" : "non-done days";
      imp.textContent = `Done ${exp.impact.on_days}d vs ${baseLbl} (${exp.impact.off_days}d) · ${fLbl} ${fmtScore(exp.impact.focus_on)} vs ${fmtScore(exp.impact.focus_off)} · ${mLbl} ${fmtScore(exp.impact.mood_on)} vs ${fmtScore(exp.impact.mood_off)}`;
      card.append(imp);
    }

    const rowActions = document.createElement("div");
    rowActions.className = "playbook-actions";

    if (exp.status === "active") {
      const vBtn = document.createElement("button");
      vBtn.type = "button";
      vBtn.className = "btn btn-secondary btn-sm";
      vBtn.textContent = "Review";
      vBtn.addEventListener("click", () => actions.openVerdictDialog(exp));
      rowActions.append(vBtn);
    }
    if (exp.status === "shelved" || exp.status === "archived") {
      const reBtn = document.createElement("button");
      reBtn.type = "button";
      reBtn.className = "btn btn-secondary btn-sm";
      reBtn.textContent = `Run again (${exp.target_days || 7}d)`;
      reBtn.addEventListener("click", () =>
        quickUpdateExperiment(exp.id, { status: "active", start_date: localDateIso() }),
      );
      rowActions.append(reBtn);

      const keepBtn = document.createElement("button");
      keepBtn.type = "button";
      keepBtn.className = "btn btn-ghost btn-sm";
      keepBtn.textContent = "Move to Habits";
      keepBtn.addEventListener("click", () => quickUpdateExperiment(exp.id, { status: "playbook" }));
      rowActions.append(keepBtn);
    }
    if (exp.status !== "active") {
      const editRevBtn = document.createElement("button");
      editRevBtn.type = "button";
      editRevBtn.className = "btn btn-ghost btn-sm";
      editRevBtn.textContent = "Edit review";
      editRevBtn.addEventListener("click", () => actions.openVerdictDialog(exp));
      rowActions.append(editRevBtn);
    }
    if (exp.status !== "archived") {
      const archBtn = document.createElement("button");
      archBtn.type = "button";
      archBtn.className = "btn btn-ghost btn-sm";
      archBtn.textContent = "Archive";
      archBtn.addEventListener("click", () => quickUpdateExperiment(exp.id, { status: "archived" }));
      rowActions.append(archBtn);
    }

    const editExpBtn = document.createElement("button");
    editExpBtn.type = "button";
    editExpBtn.className = "btn btn-ghost btn-sm";
    editExpBtn.textContent = "Edit";
    editExpBtn.addEventListener("click", () => actions.openEditExperimentDialog(exp));
    rowActions.append(editExpBtn);

    const delExpBtn = document.createElement("button");
    delExpBtn.type = "button";
    delExpBtn.className = "btn btn-danger-ghost btn-sm";
    delExpBtn.textContent = "Delete";
    delExpBtn.addEventListener("click", async () => {
      const ok = await confirmAction({
        title: "Delete experiment?",
        body: `Permanently delete "${exp.title}" and its daily check-ins? This cannot be undone.`,
        confirmLabel: "Delete",
        danger: true,
      });
      if (!ok) return;
      try {
        await apiJson(`/api/experiments/${exp.id}`, { method: "DELETE" });
        state.fullCatalogLoaded = false;
        showToast(`Deleted "${exp.title}"`, { tone: "warm" });
        await actions.loadDashboard();
        await dealLabCards(false);
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
    rowActions.append(delExpBtn);

    card.append(rowActions);
    listBox.append(card);
  }
}

export function renderHabitsTab() {
  const listBox = $("habits-list");
  if (!listBox) return;
  listBox.replaceChildren();
  const analytics = state.dashboard?.analytics;
  const habits = (analytics?.experiments || []).filter((e) => e.status === "playbook");

  if (!habits.length) {
    const empty = document.createElement("section");
    empty.className = "card stack-sm";
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "No habits yet. Graduated experiments appear here.";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-secondary btn-sm";
    btn.style.alignSelf = "flex-start";
    const btnLabel = document.createElement("span");
    btnLabel.textContent = "Browse experiments";
    btn.append(btnLabel, makeUiIcon("arrow-right"));
    btn.addEventListener("click", () => actions.switchTab("lab"));
    empty.append(p, btn);
    listBox.append(empty);
    return;
  }

  const todayIso = localDateIso();
  const pendingCheckinByKey = buildPendingCheckinMap();
  const fLbl = facetSpec("focus").label;
  const mLbl = facetSpec("mood").label;

  for (const habit of habits) {
    const queuedToday = pendingCheckinByKey.get(`${habit.id}:${todayIso}`);
    const effectiveStatus =
      queuedToday !== undefined
        ? queuedToday === "clear"
          ? ""
          : queuedToday
        : habit.today_status;

    const linkedRem = (state.reminders || []).find((r) => r.target_id === habit.id) || null;

    const card = document.createElement("article");
    card.className = "card habit-card";

    const head = document.createElement("div");
    head.className = "exp-card-head";
    const title = document.createElement("h2");
    title.className = "exp-title";
    title.textContent = habit.title;
    const badges = document.createElement("div");
    badges.className = "exp-meta-row";
    const eb = document.createElement("span");
    eb.className = "badge";
    eb.textContent = effortDisplay(habit.effort || habit.lift);
    badges.append(eb);
    if ((habit.total_done || 0) > 0) {
      const db = document.createElement("span");
      db.className = "badge num";
      db.textContent = `${habit.total_done}d done`;
      badges.append(db);
    }
    head.append(title, badges);

    const rule = document.createElement("p");
    rule.className = "exp-rule";
    rule.textContent = habit.rule_text;
    card.append(head, rule);

    if (habit.verdict_note) {
      const vn = document.createElement("div");
      vn.className = "tiny";
      vn.textContent = `Notes: ${habit.verdict_note}`;
      card.append(vn);
    }

    if (habit.impact?.sufficient) {
      const imp = document.createElement("div");
      imp.className = "tiny muted num";
      imp.textContent = `${fLbl} ${fmtScore(habit.impact.focus_on)} vs ${fmtScore(habit.impact.focus_off)} · ${mLbl} ${fmtScore(habit.impact.mood_on)} vs ${fmtScore(habit.impact.mood_off)}`;
      card.append(imp);
    }

    const rowActions = document.createElement("div");
    rowActions.className = "playbook-actions";

    const didBtn = document.createElement("button");
    didBtn.type = "button";
    didBtn.className =
      effectiveStatus === "done" ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
    didBtn.setAttribute("aria-pressed", String(effectiveStatus === "done"));
    setBtnLabel(didBtn, "Did today", { icon: effectiveStatus === "done" ? "check" : "" });
    didBtn.addEventListener("click", () =>
      actions.toggleExperimentCheckin(habit.id, effectiveStatus === "done" ? "clear" : "done", todayIso),
    );
    rowActions.append(didBtn);

    const remBtn = document.createElement("button");
    remBtn.type = "button";
    if (linkedRem) {
      remBtn.className = linkedRem.enabled
        ? "btn btn-reminder-active btn-sm"
        : "btn btn-secondary btn-sm";
      const schedLbl = linkedRem.enabled
        ? formatReminderSchedule(linkedRem, { compact: true })
        : `${formatClock(linkedRem.time_hhmm)} (paused)`;
      setBtnLabel(remBtn, schedLbl, { icon: "bell" });
      remBtn.title = `Edit reminder for ${habit.title}`;
    } else {
      remBtn.className = "btn btn-secondary btn-sm";
      setBtnLabel(remBtn, "Remind", { icon: "bell" });
      remBtn.title = `Set reminder for ${habit.title}`;
    }
    remBtn.addEventListener("click", () =>
      actions.openReminderDialog({
        targetType: "habit",
        targetId: habit.id,
        title: habit.title,
        body: habit.rule_text || "",
        url: "/#tab=habits",
        existingReminder: linkedRem,
      }),
    );
    rowActions.append(remBtn);

    const pauseBtn = document.createElement("button");
    pauseBtn.type = "button";
    pauseBtn.className = "btn btn-ghost btn-sm";
    pauseBtn.textContent = "Pause";
    pauseBtn.addEventListener("click", () =>
      quickUpdateExperiment(
        habit.id,
        { status: "shelved" },
        { toastMessage: `Paused "${habit.title}"` },
      ),
    );
    rowActions.append(pauseBtn);

    const retestBtn = document.createElement("button");
    retestBtn.type = "button";
    retestBtn.className = "btn btn-ghost btn-sm";
    retestBtn.textContent = "Re-test";
    retestBtn.addEventListener("click", () =>
      quickUpdateExperiment(
        habit.id,
        { status: "active", start_date: todayIso },
        {
          toastMessage: `Moved "${habit.title}" to Experiments for re-testing`,
          onSuccess: () => {
            actions.switchTab("lab");
            const activeBox = $("lab-active-exp-container");
            if (activeBox) scrollIntoViewSafe(activeBox, { behavior: "smooth", block: "start" });
          },
        },
      ),
    );
    rowActions.append(retestBtn);

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => actions.openEditExperimentDialog(habit));
    rowActions.append(editBtn);

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger-ghost btn-sm";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", async () => {
      const ok = await confirmAction({
        title: "Delete habit?",
        body: `Permanently delete "${habit.title}" and its check-ins?`,
        confirmLabel: "Delete",
        danger: true,
      });
      if (!ok) return;
      try {
        await apiJson(`/api/experiments/${habit.id}`, { method: "DELETE" });
        state.fullCatalogLoaded = false;
        showToast(`Deleted "${habit.title}"`, { tone: "warm" });
        await actions.loadDashboard();
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
    rowActions.append(delBtn);

    card.append(rowActions);
    listBox.append(card);
  }
}

export async function dealLabCards(advance = false) {
  if (!advance) state.labExcluded = [];
  const params = new URLSearchParams({
    goal: state.labGoal,
    effort: state.labEffort,
    count: "3",
    today: localDateIso(),
    window_days: String(state.windowDays),
  });
  if (state.labExcluded.length) params.set("exclude", state.labExcluded.join(","));
  try {
    const data = await apiJson(`/api/catalog/deal?${params.toString()}`);
    if (data.wrapped) state.labExcluded = [];
    state.labDealt = data.items || [];
    for (const item of state.labDealt) {
      if (!state.labExcluded.includes(item.key)) state.labExcluded.push(item.key);
    }
    renderDealtCards(data);
  } catch {
    const box = $("dealt-cards");
    box.replaceChildren();
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Reconnect to load experiment options.";
    box.append(p);
  }
}

function renderDealtCards(meta) {
  const box = $("dealt-cards");
  box.replaceChildren();

  if (!state.labDealt.length) {
    const card = document.createElement("div");
    card.className = "card";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No untried options match this filter. Switch Area to All or add a custom trial.";
    card.append(p);
    box.append(card);
    return;
  }

  for (const item of state.labDealt) {
    const card = document.createElement("article");
    card.className = "deal-card";

    const badges = document.createElement("div");
    badges.className = "exp-meta-row";
    const effB = document.createElement("span");
    effB.className = "badge";
    effB.textContent = effortDisplay(item.effort);
    const goalB = document.createElement("span");
    goalB.className = "badge";
    goalB.textContent = GOAL_SHORT_TEXT[item.goal] || meta.goals?.[item.goal]?.short || titleCaseLabel(item.goal);
    badges.append(effB, goalB);
    if (item.is_custom) {
      const srcB = document.createElement("span");
      srcB.className = "badge badge-accent";
      srcB.textContent = item.source === "advisor" || item.source === "research" ? "Advisor" : "Custom";
      badges.append(srcB);
    }

    const h = document.createElement("h3");
    h.textContent = item.title;

    const rule = document.createElement("p");
    rule.className = "exp-rule";
    rule.textContent = item.rule_text;

    const why = document.createElement("p");
    why.className = "deal-why";
    why.textContent = item.why_it_helps || "";

    const foot = document.createElement("div");
    foot.className = "deal-card-foot";

    const hint = document.createElement("span");
    hint.className = "muted tiny";
    const tDays = Number(item.target_days) || 7;
    hint.textContent = `${tDays}-day trial`;

    const startBtn = document.createElement("button");
    startBtn.type = "button";
    startBtn.className = "btn btn-primary btn-sm";
    startBtn.textContent = "Start 7-day test";
    startBtn.addEventListener("click", () => startCatalogExperiment(item));

    foot.append(hint, startBtn);
    card.append(badges);
    if (item.match_reason) {
      const matchRow = document.createElement("div");
      matchRow.className = "deal-match-row";
      const mb = document.createElement("span");
      mb.className = "badge badge-ok";
      mb.textContent = item.match_reason;
      matchRow.append(mb);
      card.append(matchRow);
    }
    card.append(h, rule);
    if (item.why_it_helps) card.append(why);
    card.append(foot);
    box.append(card);
  }
}

async function startCatalogExperiment(item) {
  try {
    await apiJson("/api/experiments", {
      method: "POST",
      body: JSON.stringify({
        catalog_key: item.key,
        start_date: localDateIso(),
        target_days: item.target_days || 7,
      }),
    });
    showToast(`Started "${item.title}"`);
    state.fullCatalogLoaded = false;
    await actions.loadDashboard();
    await dealLabCards(false);
    const box = $("lab-active-exp-container");
    if (box) scrollIntoViewSafe(box, { behavior: "smooth", block: "start" });
  } catch (err) {
    showToast(err.message);
  }
}

export async function loadFullCatalog() {
  if (state.fullCatalogLoaded) return;
  try {
    const data = await apiJson("/api/catalog/all");
    const box = $("full-catalog-list");
    box.replaceChildren();
    for (const item of data.items || []) {
      const row = document.createElement("div");
      row.className = "catalog-row";

      const left = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = item.title;
      const meta = document.createElement("div");
      meta.className = "muted tiny";
      const prefix = item.is_custom
        ? `[${item.source === "advisor" || item.source === "research" ? "Advisor" : "Custom"}] `
        : "";
      meta.textContent = `${prefix}${effortDisplay(item.effort)} · ${item.rule_text}`;
      left.append(title, meta);

      const right = document.createElement("div");
      right.className = "med-list-actions";
      if (item.user_status) {
        const b = document.createElement("span");
        b.className = experimentStatusBadgeClass(item.user_status);
        b.textContent = experimentStatusLabel(item.user_status);
        right.append(b);
      } else {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-secondary btn-sm";
        btn.textContent = "Start";
        btn.addEventListener("click", () => startCatalogExperiment(item));
        right.append(btn);
      }
      if (item.is_custom && item.id) {
        if (state.pendingDeletes.ideas.has(item.id)) continue;
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
        delBtn.ariaLabel = `Remove ${item.title}`;
        delBtn.append(makeUiIcon("close"));
        delBtn.addEventListener("click", () => {
          state.pendingDeletes.ideas.add(item.id);
          row.remove();
          showToast(`Removed idea "${item.title}"`, {
            tone: "warm",
            onUndo: () => {
              state.pendingDeletes.ideas.delete(item.id);
              state.fullCatalogLoaded = false;
              loadFullCatalog();
            },
            onCommit: async () => {
              try {
                await fetch(`/api/catalog/ideas/${item.id}`, {
                  method: "DELETE",
                  credentials: "same-origin",
                  keepalive: true,
                });
                state.pendingDeletes.ideas.delete(item.id);
                state.fullCatalogLoaded = false;
                await loadFullCatalog();
                await dealLabCards(false);
              } catch (err) {
                state.pendingDeletes.ideas.delete(item.id);
                state.fullCatalogLoaded = false;
                await loadFullCatalog();
                showToast(err.message || "Failed to remove idea", { tone: "danger" });
              }
            },
          });
        });
        right.append(delBtn);
      }

      row.append(left, right);
      box.append(row);
    }
    state.fullCatalogLoaded = true;
  } catch {
    // ignore offline
  }
}

export function wireExperimentsEvents() {
  const goalBox = $("lab-goal-chips");
  for (const [val, label] of GOAL_FILTERS) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip-btn";
    b.dataset.goal = val;
    b.setAttribute("aria-pressed", String(val === "all"));
    b.textContent = label;
    b.addEventListener("click", () => {
      state.labGoal = val;
      for (const sib of goalBox.querySelectorAll(".chip-btn")) {
        sib.setAttribute("aria-pressed", String(sib.dataset.goal === val));
      }
      dealLabCards(false);
    });
    goalBox.append(b);
  }

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#lab-effort-chips .chip-btn"))) {
    btn.addEventListener("click", () => {
      state.labEffort = btn.dataset.effort;
      for (const sib of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#lab-effort-chips .chip-btn"))) {
        sib.setAttribute("aria-pressed", String(sib.dataset.effort === state.labEffort));
      }
      dealLabCards(false);
    });
  }
  $("deal-more-btn").addEventListener("click", () => dealLabCards(true));
  $("open-custom-exp-btn").addEventListener("click", () => actions.openCreateExperimentDialog());
  $("full-catalog-details").addEventListener("toggle", (e) => {
    if (e.target.open) loadFullCatalog();
  });

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#experiments-filter-chips .chip-btn"))) {
    btn.addEventListener("click", () => {
      state.experimentsFilter = btn.dataset.status;
      for (const sib of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#experiments-filter-chips .chip-btn"))) {
        sib.setAttribute("aria-pressed", String(sib.dataset.status === state.experimentsFilter));
      }
      renderExperimentsList();
    });
  }
}
