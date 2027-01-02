/* Giving Planner — Giving Thesis, Cause Bucket Editor & Workspace Settings View */

import { closeDialog, tbIcon } from "toolbox-ui";
import { apiFetch } from "../api.js";
import { $, applyNoAutofill, confirmAction, normalizeHexColor, openModal, showToast } from "../dom.js";
import { appHooks, state } from "../state.js";

const _NEW_CAUSE_PALETTE = [
  "#4a6318",
  "#11645c",
  "#1e663b",
  "#1e4e79",
  "#a84624",
  "#7d2e5c",
  "#4a3b96",
  "#8f510c",
];

export function openCauseModal() {
  const existing = state.overview?.causes || [];
  const nextColor = _NEW_CAUSE_PALETTE[existing.length % _NEW_CAUSE_PALETTE.length];
  const currentSum = existing.reduce((acc, c) => acc + Number(c.target_pct || 0), 0);
  const remaining = Math.max(0, Number((100 - currentSum).toFixed(1)));
  if ($("cs-name")) $("cs-name").value = "";
  if ($("cs-target-pct")) $("cs-target-pct").value = String(remaining);
  if ($("cs-color")) $("cs-color").value = nextColor;
  if ($("cs-description")) $("cs-description").value = "";
  openModal($("cause-modal"), { initialFocus: $("cs-name") });
}

export function renderThesisSettings() {
  const s = state.overview?.settings;
  if (!s) return;
  $("set-annual-target").value = s.annual_giving_target_usd || "";
  $("set-target-pct-portfolio").value = s.target_pct_of_portfolio || "";
  $("set-marginal-rate").value = s.marginal_fed_state_rate_pct ?? 37;
  $("set-ltcg-rate").value = s.ltcg_rate_pct ?? 23.8;
  $("set-thesis-notes").value = s.thesis_notes || "";

  const fin = state.overview?.suite_finance_defaults || null;
  const syncSwitch = $("set-sync-suite-rates");
  const noteEl = $("thesis-suite-rates-note");
  const isSynced = Boolean(s.sync_suite_tax_rates ?? s.tax_rates_source === "suite");
  if (syncSwitch) {
    syncSwitch.checked = isSynced;
  }
  if (noteEl) {
    const parts = [];
    if (fin?.marginal_tax_rate_pct != null) parts.push(`Marginal ${fin.marginal_tax_rate_pct}%`);
    if (fin?.ltcg_rate_pct != null) parts.push(`LTCG ${fin.ltcg_rate_pct}%`);
    if (isSynced) {
      noteEl.textContent = parts.length
        ? `Using Suite defaults (${parts.join(" · ")}).`
        : "Syncs marginal and LTCG rates from Suite Finance Defaults.";
    } else {
      noteEl.textContent = parts.length
        ? `Custom app rates active (Suite defaults: ${parts.join(" · ")}).`
        : "Custom app tax rates active.";
    }
  }

  const causes = state.overview?.causes || [];
  const sum = causes.reduce((acc, c) => acc + Number(c.target_pct || 0), 0);
  const note = $("cause-target-sum-note");
  note.textContent = `Target total: ${sum.toFixed(1)}%${Math.abs(sum - 100) > 0.5 ? " (adjust so targets add up to 100%)" : " (balanced)"}`;
  note.className = Math.abs(sum - 100) > 0.5 ? "card-sub text-warm" : "card-sub text-ok";

  const host = $("causes-editor-list");
  host.replaceChildren();
  for (const c of causes) {
    const item = document.createElement("div");
    item.className = "cause-edit-item";

    const row = document.createElement("div");
    row.className = "cause-edit-row";

    const colorIn = applyNoAutofill(document.createElement("input"));
    colorIn.type = "color";
    colorIn.className = "cause-color-in";
    colorIn.value = normalizeHexColor(c.color, "#4a6318");
    colorIn.setAttribute("aria-label", `Color for ${c.name}`);
    colorIn.title = "Cause bucket color";

    const nameIn = applyNoAutofill(document.createElement("input"));
    nameIn.type = "text";
    nameIn.className = "cause-name-in";
    nameIn.maxLength = 80;
    nameIn.value = c.name;
    nameIn.placeholder = "Cause bucket name";
    nameIn.setAttribute("aria-label", `Cause name for ${c.name}`);

    const pctGroup = document.createElement("div");
    pctGroup.className = "cause-pct-group";

    const pctPrefix = document.createElement("span");
    pctPrefix.className = "muted cause-pct-lbl";
    pctPrefix.textContent = "Target";

    const pctIn = applyNoAutofill(document.createElement("input"));
    pctIn.type = "number";
    pctIn.min = "0";
    pctIn.max = "100";
    pctIn.step = "0.1";
    pctIn.value = String(c.target_pct ?? 0);
    pctIn.className = "cause-pct-in num";
    pctIn.setAttribute("aria-label", `Target percent for ${c.name}`);

    const pctLbl = document.createElement("span");
    pctLbl.className = "muted";
    pctLbl.textContent = "%";
    pctGroup.append(pctPrefix, pctIn, pctLbl);

    const descIn = applyNoAutofill(document.createElement("textarea"));
    descIn.rows = 2;
    descIn.className = "cause-desc-in";
    descIn.maxLength = 400;
    descIn.value = c.description || "";
    descIn.placeholder = "Cause focus & criteria…";
    descIn.setAttribute("aria-label", `Description for ${c.name}`);

    const actionsGroup = document.createElement("div");
    actionsGroup.className = "cause-row-actions";

    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn btn-sm";
    saveBtn.textContent = "Save";

    const saveCause = async () => {
      const nextName = nameIn.value.trim();
      if (!nextName) {
        showToast({ message: "Cause name is required.", tone: "danger" });
        return;
      }
      saveBtn.disabled = true;
      try {
        await apiFetch(`/api/causes/${c.id}`, {
          method: "PATCH",
          body: {
            name: nextName,
            target_pct: Number(pctIn.value || 0),
            color: normalizeHexColor(colorIn.value, "#4a6318"),
            description: descIn.value.trim(),
          },
        });
        await appHooks.refreshAll();
      } catch (err) {
        showToast({ message: err.message, tone: "danger" });
        saveBtn.disabled = false;
      }
    };
    saveBtn.addEventListener("click", saveCause);

    const onEnterSave = (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        saveCause();
      }
    };
    nameIn.addEventListener("keydown", onEnterSave);
    pctIn.addEventListener("keydown", onEnterSave);
    descIn.addEventListener("keydown", onEnterSave);

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
    delBtn.setAttribute("aria-label", `Delete cause ${c.name}`);
    delBtn.append(tbIcon("trash", "sm"));
    delBtn.addEventListener("click", async () => {
      const ok = await confirmAction({
        title: "Delete Cause Bucket",
        message: `Delete "${c.name}"? Organizations in this bucket will become Unassigned.`,
        confirmLabel: "Delete",
      });
      if (!ok) return;
      try {
        await apiFetch(`/api/causes/${c.id}`, { method: "DELETE" });
        await appHooks.refreshAll();
      } catch (err) {
        showToast({ message: err.message, tone: "danger" });
      }
    });

    actionsGroup.append(saveBtn, delBtn);
    row.append(colorIn, nameIn);
    const foot = document.createElement("div");
    foot.className = "cause-edit-foot";
    foot.append(pctGroup, actionsGroup);
    item.append(row, descIn, foot);
    host.append(item);
  }
}

export function wireThesisEvents() {
  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/settings", {
        method: "PATCH",
        body: {
          annual_giving_target_usd: Number($("set-annual-target").value || 0),
          target_pct_of_portfolio: Number($("set-target-pct-portfolio").value || 0),
          marginal_fed_state_rate_pct: Number($("set-marginal-rate").value || 37),
          ltcg_rate_pct: Number($("set-ltcg-rate").value || 23.8),
          thesis_notes: $("set-thesis-notes").value,
        },
      });
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });
  $("set-sync-suite-rates")?.addEventListener("change", async (e) => {
    const enabled = Boolean(e.target.checked);
    try {
      await apiFetch("/api/settings", {
        method: "PATCH",
        body: { sync_suite_tax_rates: enabled },
      });
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });
  const onManualRateInput = () => {
    const syncSwitch = $("set-sync-suite-rates");
    const fin = state.overview?.suite_finance_defaults;
    if (!syncSwitch || !syncSwitch.checked || !fin) return;
    const marg = Number($("set-marginal-rate").value);
    const ltcg = Number($("set-ltcg-rate").value);
    const diverged =
      (fin.marginal_tax_rate_pct != null && Math.abs(marg - Number(fin.marginal_tax_rate_pct)) > 0.01) ||
      (fin.ltcg_rate_pct != null && Math.abs(ltcg - Number(fin.ltcg_rate_pct)) > 0.01);
    if (diverged) syncSwitch.checked = false;
  };
  $("set-marginal-rate")?.addEventListener("input", onManualRateInput);
  $("set-ltcg-rate")?.addEventListener("input", onManualRateInput);
  $("add-cause-btn")?.addEventListener("click", () => {
    openCauseModal();
  });
  $("cause-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = $("cs-name").value.trim();
    if (!name) {
      showToast({ message: "Cause name is required.", tone: "danger" });
      return;
    }
    try {
      await apiFetch("/api/causes", {
        method: "POST",
        body: {
          name,
          target_pct: Number($("cs-target-pct").value || 0),
          color: normalizeHexColor($("cs-color").value, "#4a6318"),
          description: $("cs-description").value.trim(),
        },
      });
      closeDialog($("cause-modal"));
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });
}
