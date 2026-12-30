import { disableAutofill, focusIfFinePointer, makeUiIcon, openDialog } from "toolbox-ui";
import { apiJson, downloadExport } from "../api.js";
import { $, confirmAction, showToast } from "../dom.js";
import {
  FACET_SLOTS,
  MED_TYPE_TEXT,
  defaultFacetConfig,
  detectClientTimezone,
  medDisplayName,
} from "../format.js";
import { actions, facetSpec, state, syncProfileTzUi } from "../state.js";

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
      actions.renderPulseTagsRow();
      showToast(`Removed tag "${tag.label}"`, {
        tone: "warm",
        onUndo: () => {
          state.pendingDeletes.tags.delete(tag.slug);
          renderSetupTab();
          actions.renderPulseTagsRow();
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
            actions.renderPulseTagsRow();
            showToast(err.message || "Failed to remove tag", { tone: "danger" });
          }
        },
      });
    });
    pill.append(lblBtn, x);
    list.append(pill);
  }
  $("restore-tags-btn").hidden = !state.hasHiddenDefaults;

  const box = $("meds-list");
  box.replaceChildren();
  const visibleMeds = (state.medications || []).filter((m) => !state.pendingDeletes.meds.has(m.id));
  if (!visibleMeds.length) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "No medications added yet. Click \"+ Add medication\" to scan a bottle or enter one manually.";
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

  $("open-doctor-summary-btn").addEventListener("click", () => actions.switchTab("doctor"));
  $("doctor-back-btn").addEventListener("click", () => actions.switchTab("setup"));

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

  $("profile-notes").addEventListener("input", () => {
    state.profileNotesDirty = $("profile-notes").value !== state.profileNotesSaved;
  });

  $("profile-tz")?.addEventListener("input", () => {
    state.profileTzDirty = $("profile-tz").value.trim() !== (state.profileTzSaved || "");
  });

  $("profile-tz-auto-btn")?.addEventListener("click", () => {
    const el = $("profile-tz");
    if (!el) return;
    el.value = "";
    state.profileTzDirty = "" !== (state.profileTzSaved || "");
    const tz = detectClientTimezone();
    showToast(tz ? `Timezone set to Auto (${tz}) — click Save profile` : "Timezone set to Auto — click Save profile", { tone: "info" });
  });

  $("profile-tz-pin-btn")?.addEventListener("click", () => {
    const el = $("profile-tz");
    const tz = detectClientTimezone();
    if (!el || !tz) {
      showToast("Could not detect browser timezone", { tone: "warm" });
      return;
    }
    el.value = tz;
    state.profileTzDirty = tz !== (state.profileTzSaved || "");
    showToast(`Set timezone to ${tz} — click Save profile`, { tone: "info" });
  });

  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const nextNotes = $("profile-notes").value.trim();
      const nextTz = ($("profile-tz")?.value || "").trim();
      await apiJson("/api/profile", {
        method: "PATCH",
        body: JSON.stringify({ notes: nextNotes, timezone: nextTz }),
      });
      state.profileNotesSaved = nextNotes;
      state.profileNotesDirty = false;
      state.profileTzSaved = nextTz;
      state.profileTzDirty = false;
      $("profile-notes").value = nextNotes;
      syncProfileTzUi(nextTz);
      showToast("Profile saved", { tone: "ok" });
      await actions.loadDashboard();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("export-json-btn").addEventListener("click", () => downloadExport("json"));
  $("export-csv-btn").addEventListener("click", () => downloadExport("csv"));
}
