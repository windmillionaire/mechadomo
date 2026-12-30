/* Schedule — Tab 4: Routine Presets & Tag Palette */

import { closeDialog, openDialog, showToast } from "toolbox-ui";
import { apiFetch } from "../api.js";
import { $, allLoadedTasks, formatMins } from "../dom.js";
import { loadBoard, runtime, state } from "../state.js";
import { collectKnownTags, createTagChipInput } from "../tag_input.js";

let _routineTagsDirty = false;
let _lastSyncedProfileTagsKey = "";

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

export function renderRoutineView() {
  const grid = $("presets-grid");
  if (grid) {
    grid.replaceChildren();
    for (const preset of state.presets) {
      const isActive = preset.id === state.profile?.active_preset_id;
      const card = document.createElement("div");
      card.className = `preset-card${isActive ? " active" : ""}`;

      const head = document.createElement("div");
      head.className = "preset-card-head";
      const name = document.createElement("strong");
      name.textContent = preset.name;
      const badge = document.createElement("span");
      badge.className = isActive ? "badge badge-must" : "badge";
      badge.textContent = isActive ? "Active" : `${preset.buffer_pct}% Buffer`;
      head.append(name, badge);

      const summary = document.createElement("div");
      summary.className = "muted tiny num";
      const wd = preset.weekday_mins || {};
      summary.textContent = `Mon–Fri: ${formatMins(wd["0"] ?? 240)} · Sat–Sun: ${formatMins(wd["5"] ?? 240)} · Buffer ${preset.buffer_pct}%`;

      const anc = document.createElement("div");
      anc.className = "muted tiny";
      anc.textContent = preset.anchors?.length
        ? `Fixed: ${preset.anchors.map((a) => a.title).join(", ")}`
        : "No fixed recurring blocks";

      const actions = document.createElement("div");
      actions.className = "preset-card-actions";
      if (!isActive) {
        const useBtn = document.createElement("button");
        useBtn.type = "button";
        useBtn.className = "btn btn-primary btn-sm";
        useBtn.textContent = "Switch to this";
        useBtn.addEventListener("click", async () => {
          await apiFetch(`/api/presets/${encodeURIComponent(preset.id)}/activate`, { method: "POST" });
          await loadBoard({ silent: true });
          showToast(`Switched routine to ${preset.name}.`, { tone: "ok" });
        });
        actions.append(useBtn);
      }
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-secondary btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openPresetDialog(preset));
      actions.append(editBtn);

      card.append(head, summary, anc, actions);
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

export function openPresetDialog(preset = null) {
  $("preset-dialog-title").textContent = preset ? "Edit Routine" : "New Routine";
  $("pd-id").value = preset ? preset.id : "";
  $("pd-name").value = preset ? preset.name : "";
  $("pd-kind").value = preset ? preset.kind : "custom";
  $("pd-buffer").value = String(preset ? preset.buffer_pct : 20);
  const wd = preset?.weekday_mins || {};
  for (let i = 0; i < 7; i += 1) {
    const inp = $(`pd-wd-${i}`);
    if (inp) inp.value = String(wd[String(i)] ?? 240);
  }
  $("pd-anchors").value = (preset?.anchors || []).map((a) => a.title).join("\n");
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
  const anchors = $("pd-anchors").value
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((title) => ({ title, days: [0, 1, 2, 3, 4], start_time: "", end_time: "", note: "" }));

  const payload = {
    name: $("pd-name").value.trim(),
    kind: $("pd-kind").value,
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
