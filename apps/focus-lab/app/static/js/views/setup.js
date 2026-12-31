import { disableAutofill, focusIfFinePointer, makeUiIcon, openDialog } from "toolbox-ui";
import { apiJson } from "../api.js";
import { $, confirmAction, showToast } from "../dom.js";
import {
  FACET_SLOTS,
  MED_TYPE_TEXT,
  defaultFacetConfig,
  formatReminderSchedule,
  localDateIso,
  medDisplayName,
} from "../format.js";
import { actions, facetSpec, state } from "../state.js";

export function renderFacetsEditor() {
  const container = $("facets-editor-rows");
  if (!container) return;
  container.replaceChildren();
  const defaults = defaultFacetConfig().facets;

  for (const slot of FACET_SLOTS) {
    const spec = facetSpec(slot);
    const dflt = defaults[slot];
    const row = document.createElement("div");
    row.className = "facet-editor-row";
    row.dataset.facetEditor = slot;

    const top = document.createElement("div");
    top.className = "facet-editor-top";

    const togLabel = document.createElement("label");
    togLabel.className = "facet-toggle-label";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.setAttribute("role", "switch");
    cb.checked = Boolean(spec.enabled);
    cb.dataset.fcheck = slot;
    togLabel.append(cb, document.createTextNode("Show"));

    const titleInp = disableAutofill(document.createElement("input"));
    titleInp.type = "text";
    titleInp.maxLength = 24;
    titleInp.value = spec.label;
    titleInp.placeholder = dflt.label;
    titleInp.setAttribute("aria-label", `${dflt.label} bar title`);
    titleInp.dataset.ftitle = slot;

    top.append(togLabel, titleInp);
    row.append(top);

    const grid = document.createElement("div");
    grid.className = "facet-options-grid";
    for (const k of ["1", "2", "3"]) {
      const optInp = disableAutofill(document.createElement("input"));
      optInp.type = "text";
      optInp.maxLength = 20;
      optInp.value = spec.options?.[k] || dflt.options[k];
      optInp.placeholder = dflt.options[k];
      optInp.setAttribute("aria-label", `${spec.label} button ${k}`);
      optInp.dataset.foptSlot = slot;
      optInp.dataset.foptKey = k;
      grid.append(optInp);
    }
    row.append(grid);

    if (spec.effective_from) {
      const meta = document.createElement("div");
      meta.className = "facet-slot-meta";
      meta.textContent = `Fresh history starting ${spec.effective_from.slice(0, 10)}`;
      row.append(meta);
    }

    container.append(row);
  }

  const medsVis = $("facets-meds-vis-select");
  if (medsVis) {
    const pref = state.facetConfig?.show_meds;
    medsVis.value = pref === true ? "show" : pref === false ? "hide" : "auto";
  }
}

const SETUP_REMINDER_TYPE_LABELS = {
  habit: "Habit",
  experiment: "Experiment",
  medication: "Medication",
  checkin: "Daily Check-In",
  custom: "Custom",
};

function renderSetupReminders() {
  const box = $("setup-reminders-list");
  if (!box) return;
  box.replaceChildren();
  const rems = state.reminders || [];
  if (!rems.length) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "No custom reminders scheduled yet.";
    box.append(p);
    return;
  }

  for (const rem of rems) {
    const row = document.createElement("div");
    row.className = `med-list-row ${rem.enabled ? "" : "inactive"}`.trim();

    const info = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = rem.title;
    const meta = document.createElement("div");
    meta.className = "muted tiny num";
    const typeLbl = SETUP_REMINDER_TYPE_LABELS[rem.target_type] || "Custom";
    const bits = [
      formatReminderSchedule(rem),
      typeLbl,
      rem.enabled ? "" : "Paused",
    ].filter(Boolean);
    meta.textContent = bits.join(" · ");
    info.append(title, meta);

    const rowActions = document.createElement("div");
    rowActions.className = "med-list-actions";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () =>
      actions.openReminderDialog({
        targetType: rem.target_type || "custom",
        targetId: rem.target_id || "",
        title: rem.title || "",
        body: rem.body || "",
        url: rem.url || "",
        existingReminder: rem,
      }),
    );
    rowActions.append(editBtn);

    row.append(info, rowActions);
    box.append(row);
  }
}

export function renderSetupTab() {
  renderFacetsEditor();

  const sugBox = $("tag-suggestions-box");
  const sugRow = $("tag-suggestions-row");
  sugRow.replaceChildren();
  if (state.tagSuggestions.length) {
    sugBox.hidden = false;
    for (const sug of state.tagSuggestions) {
      const pill = document.createElement("span");
      pill.className = "suggestion-pill";

      const addBtn = document.createElement("button");
      addBtn.type = "button";
      addBtn.className = "suggestion-add-btn";
      addBtn.textContent = `+ ${sug.label} (${sug.count}×)`;
      addBtn.title = `Seen ${sug.count} times in your ${sug.source} — click to add as 1-tap tag`;
      addBtn.addEventListener("click", async () => {
        try {
          await apiJson("/api/tags", {
            method: "POST",
            body: JSON.stringify({ label: sug.label, slug: sug.slug, category: "context" }),
          });
          showToast(`Added tag "${sug.label}"`, { tone: "ok" });
          await actions.loadDashboard();
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });

      const dismissBtn = document.createElement("button");
      dismissBtn.type = "button";
      dismissBtn.className = "btn-chip-close btn-icon-danger suggestion-dismiss-btn";
      dismissBtn.ariaLabel = `Dismiss suggestion ${sug.label}`;
      dismissBtn.title = "Dismiss suggestion";
      dismissBtn.append(makeUiIcon("close", "ui-icon-sm"));
      dismissBtn.addEventListener("click", async () => {
        try {
          await apiJson(`/api/tags/suggestions/${encodeURIComponent(sug.slug)}/dismiss`, {
            method: "POST",
          });
          await actions.loadDashboard();
          showToast(`Dismissed "${sug.label}"`, {
            onUndo: async () => {
              await apiJson(`/api/tags/suggestions/${encodeURIComponent(sug.slug)}/dismiss`, {
                method: "DELETE",
              });
              await actions.loadDashboard();
            },
          });
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });

      pill.append(addBtn, dismissBtn);
      sugRow.append(pill);
    }
  } else {
    sugBox.hidden = true;
  }

  const list = $("manage-tags-list");
  list.replaceChildren();
  for (const tag of state.userTags || []) {
    if (state.pendingDeletes.tags.has(tag.slug)) continue;
    const pill = document.createElement("span");
    pill.className = "removable-chip";
    const lblBtn = document.createElement("button");
    lblBtn.type = "button";
    lblBtn.className = "chip-rename-btn";
    lblBtn.title = `Rename "${tag.label}"`;
    lblBtn.textContent = tag.label;
    lblBtn.addEventListener("click", () => {
      state.renameTagSlug = tag.slug;
      const inp = $("rename-tag-label");
      const dlg = $("rename-tag-dialog");
      if (!inp || !dlg) return;
      inp.value = tag.label;
      openDialog(dlg, { initialFocus: inp });
      if (focusIfFinePointer(inp)) inp.select();
    });
    const x = document.createElement("button");
    x.type = "button";
    x.className = "btn-chip-close btn-icon-danger chip-x";
    x.ariaLabel = `Remove ${tag.label}`;
    x.append(makeUiIcon("close", "ui-icon-sm"));
    x.addEventListener("click", () => {
      state.pendingDeletes.tags.add(tag.slug);
      renderSetupTab();
      showToast(`Removed tag "${tag.label}"`, {
        tone: "warm",
        onUndo: () => {
          state.pendingDeletes.tags.delete(tag.slug);
          renderSetupTab();
        },
        onCommit: async () => {
          try {
            await fetch(`/api/tags/${encodeURIComponent(tag.slug)}`, {
              method: "DELETE",
              credentials: "same-origin",
              keepalive: true,
            });
            state.pendingDeletes.tags.delete(tag.slug);
            await actions.loadDashboard();
          } catch (err) {
            state.pendingDeletes.tags.delete(tag.slug);
            renderSetupTab();
            showToast(err.message || "Failed to remove tag", { tone: "danger" });
          }
        },
      });
    });
    pill.append(lblBtn, x);
    list.append(pill);
  }
  $("restore-tags-btn").hidden = !state.hasHiddenDefaults;

  const importBtn = $("import-health-meds-btn");
  if (importBtn) {
    importBtn.hidden = !(
      state.dashboard?.health_bridge_configured || state.capabilities?.health_bridge_configured
    );
  }

  renderHealthDoseDiffs();

  renderSetupReminders();

  const box = $("meds-list");
  box.replaceChildren();
  const visibleMeds = (state.medications || []).filter((m) => !state.pendingDeletes.meds.has(m.id));
  if (!visibleMeds.length) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "No medications added yet.";
    box.append(p);
    return;
  }

  for (const med of visibleMeds) {
    const isActive = Number(med.active) === 1;
    const row = document.createElement("div");
    row.className = `med-list-row ${isActive ? "" : "inactive"}`.trim();

    const info = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = medDisplayName(med);
    const meta = document.createElement("div");
    meta.className = "muted tiny";
    const typeLabel = MED_TYPE_TEXT[med.med_type] || med.med_type;
    meta.textContent = [typeLabel, isActive ? "Active" : "Paused", med.notes].filter(Boolean).join(" · ");
    info.append(title, meta);

    const rowActions = document.createElement("div");
    rowActions.className = "med-list-actions";

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => actions.openEditMedDialog(med));

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "btn btn-ghost btn-sm";
    toggleBtn.textContent = isActive ? "Pause" : "Resume";
    toggleBtn.addEventListener("click", async () => {
      try {
        await apiJson(`/api/medications/${med.id}`, {
          method: "PATCH",
          body: JSON.stringify({ active: !isActive }),
        });
        await actions.loadDashboard();
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
    delBtn.ariaLabel = `Delete ${med.name}`;
    delBtn.append(makeUiIcon("close"));
    delBtn.addEventListener("click", () => {
      state.pendingDeletes.meds.add(med.id);
      renderSetupTab();
      actions.renderPulseMedControls();
      showToast(`Removed "${medDisplayName(med)}"`, {
        tone: "warm",
        onUndo: () => {
          state.pendingDeletes.meds.delete(med.id);
          renderSetupTab();
          actions.renderPulseMedControls();
        },
        onCommit: async () => {
          try {
            await fetch(`/api/medications/${med.id}`, {
              method: "DELETE",
              credentials: "same-origin",
              keepalive: true,
            });
            state.pendingDeletes.meds.delete(med.id);
            await actions.loadDashboard();
          } catch (err) {
            state.pendingDeletes.meds.delete(med.id);
            renderSetupTab();
            actions.renderPulseMedControls();
            showToast(err.message || "Failed to delete medication", { tone: "danger" });
          }
        },
      });
    });

    rowActions.append(editBtn, toggleBtn, delBtn);
    row.append(info, rowActions);
    box.append(row);
  }
}

function renderHealthDoseDiffs() {
  const box = $("health-dose-diffs-box");
  if (!box) return;
  box.replaceChildren();
  const diffs = Array.isArray(state.healthDoseDiffs) ? state.healthDoseDiffs : [];
  box.hidden = diffs.length === 0;
  if (!diffs.length) return;

  const head = document.createElement("div");
  head.className = "dose-diffs-head";
  const title = document.createElement("strong");
  title.className = "tiny";
  title.textContent = "Dose updates detected in Health Tracker";
  const badge = document.createElement("span");
  badge.className = "badge badge-accent";
  badge.textContent = "Titration prompt";
  head.append(title, badge);
  box.append(head);

  for (const diff of diffs) {
    const row = document.createElement("div");
    row.className = "dose-diff-row";

    const info = document.createElement("div");
    info.className = "tiny";
    const strong = document.createElement("strong");
    strong.textContent = diff.med_name;
    const fromTxt = diff.current_dose || "none";
    info.append(
      strong,
      document.createTextNode(`: ${fromTxt} → ${diff.health_dose} in Health Tracker`),
    );

    const acts = document.createElement("div");
    acts.className = "med-list-actions";

    const applyBtn = document.createElement("button");
    applyBtn.type = "button";
    applyBtn.className = "btn btn-primary btn-sm";
    const applySpan = document.createElement("span");
    applySpan.textContent = `Update to ${diff.health_dose}`;
    applyBtn.append(applySpan);
    applyBtn.addEventListener("click", async () => {
      applyBtn.disabled = true;
      try {
        await apiJson(`/api/medications/${encodeURIComponent(diff.med_id)}`, {
          method: "PATCH",
          body: JSON.stringify({
            dose: diff.health_dose,
            effective_date: localDateIso(),
            change_note: "Synced from Health Tracker",
          }),
        });
        state.healthDoseDiffs = (state.healthDoseDiffs || []).filter((d) => d.med_id !== diff.med_id);
        showToast(`Updated ${diff.med_name} to ${diff.health_dose} and logged titration milestone`, {
          tone: "ok",
        });
        await actions.loadDashboard();
      } catch (err) {
        showToast(err.message || "Could not update medication dose", { tone: "danger" });
      } finally {
        applyBtn.disabled = false;
      }
    });

    const dismissBtn = document.createElement("button");
    dismissBtn.type = "button";
    dismissBtn.className = "btn btn-ghost btn-sm";
    const dismissSpan = document.createElement("span");
    dismissSpan.textContent = "Keep current";
    dismissBtn.append(dismissSpan);
    dismissBtn.addEventListener("click", () => {
      state.healthDoseDiffs = (state.healthDoseDiffs || []).filter((d) => d.med_id !== diff.med_id);
      renderHealthDoseDiffs();
    });

    acts.append(applyBtn, dismissBtn);
    row.append(info, acts);
    box.append(row);
  }
}

export function wireSetupEvents() {
  $("facets-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const facetsPayload = {};
    for (const slot of FACET_SLOTS) {
      const cb = /** @type {HTMLInputElement | null} */ (document.querySelector(`[data-fcheck="${slot}"]`));
      const titleEl = /** @type {HTMLInputElement | null} */ (document.querySelector(`[data-ftitle="${slot}"]`));
      const opts = {};
      for (const k of ["1", "2", "3"]) {
        const inp = /** @type {HTMLInputElement | null} */ (
          document.querySelector(`[data-fopt-slot="${slot}"][data-fopt-key="${k}"]`)
        );
        opts[k] = (inp?.value || "").trim();
      }
      facetsPayload[slot] = {
        label: (titleEl?.value || "").trim(),
        options: opts,
        enabled: cb ? cb.checked : true,
      };
    }
    const continuity = $("facets-continuity-select")?.value || "mapped";
    const medsSel = $("facets-meds-vis-select")?.value || "auto";
    const showMeds = medsSel === "show" ? true : medsSel === "hide" ? false : null;
    try {
      await apiJson("/api/facets", {
        method: "PATCH",
        body: JSON.stringify({ facets: facetsPayload, show_meds: showMeds, continuity }),
      });
      showToast("Buttons updated", { tone: "ok" });
      await actions.loadDashboard();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("reset-facets-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Reset button bars?",
      body: "Restore default Focus, Mood, and Energy titles and button labels? Past entries are kept.",
      confirmLabel: "Reset defaults",
    });
    if (!ok) return;
    try {
      await apiJson("/api/facets/reset", { method: "POST" });
      showToast("Restored default buttons", { tone: "ok" });
      await actions.loadDashboard();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("doctor-back-btn").addEventListener("click", () =>
    actions.switchTab(state.doctorReturnTab || "patterns"),
  );

  $("add-tag-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const label = $("new-tag-label").value.trim();
    if (!label) return;
    try {
      await apiJson("/api/tags", {
        method: "POST",
        body: JSON.stringify({ label, category: $("new-tag-cat").value }),
      });
      $("new-tag-label").value = "";
      showToast(`Added tag "${label}"`, { tone: "ok" });
      await actions.loadDashboard();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("restore-tags-btn").addEventListener("click", async () => {
    await apiJson("/api/tags/restore", { method: "POST" });
    showToast("Default tags restored", { tone: "ok" });
    await actions.loadDashboard();
  });

  $("open-add-med-btn")?.addEventListener("click", () => actions.openAddMedDialog());
  $("open-checkin-reminder-btn")?.addEventListener("click", () => {
    const existingCheckin = (state.reminders || []).find((r) => r.target_type === "checkin") || null;
    actions.openReminderDialog({
      targetType: "checkin",
      targetId: "daily_checkin",
      title: "Daily Check-In",
      body: "Jot how today went and auto-match tags.",
      url: "/#tab=log&checkin=1",
      existingReminder: existingCheckin,
    });
  });
  $("open-add-reminder-btn")?.addEventListener("click", () =>
    actions.openReminderDialog({ targetType: "custom", url: "/#tab=log" }),
  );
  $("setup-plan-reminders-btn")?.addEventListener("click", () => {
    const habits = (state.dashboard?.analytics?.experiments || []).filter((e) => e.status === "playbook");
    const names = habits.map((h) => h.title).join(", ");
    const prompt = habits.length
      ? `Look at my current habits (${names}) and any existing reminders, then propose a light, low-nag reminder plan I can approve with one click.`
      : "Help me set up a simple, low-nag reminder plan for my daily focus habits and check-ins that I can approve with one click.";
    actions.openAdvisorWithPrompt(prompt);
  });

  $("import-health-meds-btn")?.addEventListener("click", async () => {
    const btn = $("import-health-meds-btn");
    if (btn) btn.disabled = true;
    try {
      const res = await apiJson("/api/medications/import-health", { method: "POST" });
      const added = Number(res.imported_count || 0);
      const skipped = Number(res.skipped_count || 0);
      const diffs = Array.isArray(res.dose_diffs) ? res.dose_diffs : [];
      state.healthDoseDiffs = diffs;
      if (added > 0 && diffs.length > 0) {
        showToast(
          `Imported ${added} new · ${diffs.length} dose update${diffs.length === 1 ? "" : "s"} ready to review`,
          { tone: "ok" },
        );
      } else if (diffs.length > 0) {
        showToast(
          `${diffs.length} medication dose change${diffs.length === 1 ? "" : "s"} found in Health — review below`,
          { tone: "accent" },
        );
      } else if (added > 0) {
        showToast(
          `Imported ${added} medication${added === 1 ? "" : "s"} from Health`,
          { tone: "ok" },
        );
      } else if (skipped > 0) {
        showToast("All Health medications match Focus Lab", { tone: "info" });
      } else {
        showToast("No active medications found in Health Tracker", { tone: "info" });
      }
      await actions.loadDashboard();
    } catch (err) {
      showToast(err.message || "Could not import from Health Tracker", { tone: "danger" });
    } finally {
      if (btn) btn.disabled = false;
    }
  });
}
