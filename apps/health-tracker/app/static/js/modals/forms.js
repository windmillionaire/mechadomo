/* Health Tracker — Modal Form Submissions, Autofill Controllers & Lab PDF Upload */

import { closeDialog, openDialog, showToast } from "toolbox-ui";
import { apiJson, loadAllData } from "../api.js";
import {
  $,
  confirmRawImageUpload,
  localIsoDate,
  localIsoDatetime,
  setButtonText,
  setText,
  toDatetimeLocalValue,
  tzHeaders,
} from "../dom.js";
import {
  displayWeightToLb,
  inferOutcomeLagDaysClient,
  isMetric,
  parseInterventionQuickFill,
  parseMedQuickFill,
} from "../format.js";
import { LOWER_IS_BETTER_METRICS, appHooks, state } from "../state.js";
import {
  applyInterventionFields,
  applyLabItemFields,
  applyMedFields,
  applyProtocolFields,
  clearExtractedLabItems,
  createEntryAutofillController,
  entryAutofillControllers,
  getExtractedLabItems,
  openNewIdeaDialog,
  openNewProtocolDialog,
  renderExtractedLabMultiStrip,
  setExtractedLabItems,
  syncCurrentLabFormIntoExtractedList,
} from "./editors.js";

export function wireModalForms() {
  // Edit entry modal submit (merge into existing metrics so unlisted metrics are preserved!)
  $("entry-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("ef-id").value;
    const occ = toDatetimeLocalValue($("ef-occurred").value.trim());
    const metrics = { ...state.editingEntryMetrics };
    const syncNumMetric = (inputId, key) => {
      const raw = $(inputId).value.trim();
      if (raw !== "") {
        metrics[key] = Number(raw);
      } else {
        delete metrics[key];
      }
    };
    syncNumMetric("ef-kcal", "kcal");
    syncNumMetric("ef-protein", "protein_g");
    syncNumMetric("ef-fiber", "fiber_g");
    syncNumMetric("ef-sodium", "sodium_mg");
    syncNumMetric("ef-dur", "duration_min");
    const tags = $("ef-tags")
      .value.split(",")
      .map((t) => t.trim().toLowerCase().replaceAll(" ", "_"))
      .filter(Boolean);
    try {
      await apiJson(`/api/entries/${id}`, {
        method: "PATCH",
        body: JSON.stringify({
          title: $("ef-title").value.trim(),
          entry_type: $("ef-type").value,
          local_date: occ.slice(0, 10),
          occurred_at: occ,
          tags,
          metrics,
          needs_review: false,
          notes: $("ef-notes").value.trim(),
        }),
      });
      state.editingEntryMetrics = null;
      closeDialog($("entry-dialog"));
      showToast("Saved entry changes", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save entry: ${err.message}`, { tone: "danger" });
    }
  });

  // Edit vital modal submit (PATCH /api/vitals/{id})
  $("edit-vital-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("vf-id").value;
    const vt = $("vf-type").value;
    const rec = toDatetimeLocalValue($("vf-recorded").value.trim());
    const numOrNull = (inputId) => ($(inputId).value.trim() !== "" ? Number($(inputId).value) : null);
    const body = {
      local_date: rec.slice(0, 10),
      recorded_at: rec,
      notes: $("vf-notes").value.trim(),
      needs_review: false,
    };
    if (vt === "weight") {
      const units = isMetric() ? "metric" : "us";
      const wLb = displayWeightToLb(numOrNull("vf-weight"), units);
      const bf = numOrNull("vf-bf");
      if (wLb === null && bf === null) {
        showToast("Enter weight or body fat percentage.", { tone: "warm" });
        return;
      }
      body.weight_lb = wLb;
      body.body_fat_pct = bf;
    } else if (vt === "bp") {
      const sys = numOrNull("vf-sys");
      const dia = numOrNull("vf-dia");
      const pulse = numOrNull("vf-pulse");
      if (sys === null || dia === null) {
        showToast("Enter both systolic and diastolic values.", { tone: "warm" });
        return;
      }
      body.systolic = sys;
      body.diastolic = dia;
      body.pulse = pulse;
      body.time_of_day = $("vf-tod").value;
    } else if (vt === "sleep") {
      const hrs = numOrNull("vf-sleep-hrs");
      const qual = numOrNull("vf-sleep-qual");
      const bed = $("vf-bedtime").value.trim();
      const wake = $("vf-wake-time").value.trim();
      const awk = numOrNull("vf-awakenings");
      const rhr = numOrNull("vf-rhr");
      const hrv = numOrNull("vf-hrv");
      if (qual !== null && (!Number.isInteger(qual) || qual < 1 || qual > 5)) {
        showToast("Sleep quality must be between 1 and 5.", { tone: "warm" });
        return;
      }
      if (
        hrs === null &&
        qual === null &&
        !bed &&
        !wake &&
        awk === null &&
        rhr === null &&
        hrv === null &&
        !body.notes
      ) {
        showToast("Enter at least one sleep metric or time.", { tone: "warm" });
        return;
      }
      body.sleep_hours = hrs;
      body.sleep_quality = qual;
      body.bedtime = bed;
      body.wake_time = wake;
      body.awakenings = awk;
      body.resting_hr = rhr;
      body.hrv_ms = hrv;
    } else if (vt === "checkin") {
      const energy = numOrNull("vf-energy");
      const mood = numOrNull("vf-mood");
      const stress = numOrNull("vf-stress");
      if (energy === null && mood === null && stress === null && !body.notes) {
        showToast("Enter at least one check-in rating (1–5) or note.", { tone: "warm" });
        return;
      }
      for (const [label, val] of [
        ["Energy", energy],
        ["Mood", mood],
        ["Stress", stress],
      ]) {
        if (val !== null && (!Number.isInteger(val) || val < 1 || val > 5)) {
          showToast(`${label} must be between 1 and 5.`, { tone: "warm" });
          return;
        }
      }
      body.energy = energy;
      body.mood = mood;
      body.stress = stress;
    }
    try {
      await apiJson(`/api/vitals/${id}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      });
      closeDialog($("edit-vital-dialog"));
      showToast("Saved vital changes", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save vital: ${err.message}`, { tone: "danger" });
    }
  });

  // Canonical [ Autofill | Manual ] modal controllers (Meds, Labs, Interventions, Protocols)
  entryAutofillControllers.intervention = createEntryAutofillController({
    dialogId: "intervention-dialog",
    prefix: "if",
    endpoint: "/api/interventions/extract",
    defaultFocusManualId: "if-title",
    applyExtracted: (res) => applyInterventionFields(res?.extracted),
    offlineFallback: (rawText) => {
      const parsed = parseInterventionQuickFill(rawText);
      if (!parsed) return { touched: [] };
      return applyInterventionFields(parsed);
    },
  });

  entryAutofillControllers.med = createEntryAutofillController({
    dialogId: "med-dialog",
    prefix: "mf",
    endpoint: "/api/meds/extract",
    defaultFocusManualId: "mf-name",
    applyExtracted: (res) => applyMedFields(res?.extracted),
    offlineFallback: (rawText) => {
      const parsed = parseMedQuickFill(rawText);
      if (!parsed) return { touched: [] };
      return applyMedFields(parsed);
    },
  });

  entryAutofillControllers.lab = createEntryAutofillController({
    dialogId: "lab-dialog",
    prefix: "lf",
    endpoint: "/api/labs/extract",
    defaultFocusManualId: "lf-bio",
    onReset: clearExtractedLabItems,
    applyExtracted: (res) => {
      const items =
        Array.isArray(res?.items) && res.items.length
          ? res.items
          : res?.extracted?.biomarker || res?.extracted?.value
            ? [res.extracted]
            : [];
      setExtractedLabItems(items);
      const extracted = getExtractedLabItems();
      const primary = extracted[0] || res?.extracted;
      const out = applyLabItemFields(primary);
      renderExtractedLabMultiStrip();
      if (extracted.length > 1) {
        out.bannerText = `Autofilled ${extracted.length} biomarkers${res.photo_purged ? " (image purged)" : ""} — review below or click Save All.`;
      }
      return out;
    },
  });

  entryAutofillControllers.protocol = createEntryAutofillController({
    dialogId: "protocol-modal",
    prefix: "pf",
    endpoint: "/api/protocols/extract",
    defaultFocusManualId: "pf-title",
    applyExtracted: (res) => applyProtocolFields(res?.extracted),
  });

  const syncInferredLag = () => {
    if ($("if-id").value || !$("if-lag")) return;
    $("if-lag").value = String(
      inferOutcomeLagDaysClient({
        target_metric: $("if-metric").value,
        auto_detect_rule: $("if-auto").value,
        title: $("if-title").value,
        rule_text: $("if-rule").value,
        hypothesis: $("if-hyp").value,
      }),
    );
  };
  $("if-metric")?.addEventListener("change", () => {
    if (!$("if-id").value) {
      $("if-dir").value = LOWER_IS_BETTER_METRICS.has($("if-metric").value) ? "lower" : "higher";
      syncInferredLag();
    }
  });
  $("if-auto")?.addEventListener("change", syncInferredLag);
  $("new-intervention-btn").addEventListener("click", () => {
    $("intervention-form").reset();
    $("int-dialog-title").textContent = "New Intervention";
    setButtonText($("if-submit-btn"), "Save Intervention");
    $("if-id").value = "";
    if ($("if-lag")) $("if-lag").value = "0";
    if ($("if-start-date")) $("if-start-date").value = localIsoDate();
    if ($("if-baseline-days")) $("if-baseline-days").value = "14";
    $("if-days-wrap").hidden = false;
    $("if-edit-extras").hidden = true;
    entryAutofillControllers.intervention?.reset({ mode: "autofill" });
    openDialog($("intervention-dialog"));
    entryAutofillControllers.intervention?.focusActive();
  });
  $("new-idea-btn")?.addEventListener("click", () => openNewIdeaDialog());
  $("new-protocol-btn")?.addEventListener("click", () => openNewProtocolDialog());
  $("protocol-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("pf-id").value.trim();
    const tags = $("pf-tags")
      .value.split(",")
      .map((t) => t.trim().toLowerCase().replaceAll(" ", "_"))
      .filter(Boolean);
    const payload = {
      title: $("pf-title").value.trim(),
      when_to_use: $("pf-when").value.trim(),
      tags,
      body_md: $("pf-body").value.trim(),
    };
    if (!editId) {
      payload.source = $("pf-source").value.trim() || "manual";
    }
    try {
      await apiJson(editId ? `/api/protocols/${editId}` : "/api/protocols", {
        method: editId ? "PATCH" : "POST",
        body: JSON.stringify(payload),
      });
      closeDialog($("protocol-modal"));
      showToast(editId ? "Saved protocol changes" : "Saved to Protocols & Guides", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save protocol: ${err.message}`, { tone: "danger" });
    }
  });
  $("intervention-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("if-id").value.trim();
    const fd = new FormData(e.target);
    const lagDays = Number(fd.get("outcome_lag_days") || 0);
    const statusVal = String(fd.get("status") || "testing");
    const startVal = String(fd.get("start_date") || "").trim() || localIsoDate();
    const durationVal = Math.max(3, Math.min(180, Number(fd.get("duration_days") || 14)));
    const baselineVal = Math.max(5, Math.min(60, Number(fd.get("baseline_days") || 14)));
    try {
      if (editId) {
        await apiJson(`/api/interventions/${editId}`, {
          method: "PATCH",
          body: JSON.stringify({
            title: String(fd.get("title") || "").trim(),
            rule_text: String(fd.get("rule_text") || "").trim(),
            status: statusVal,
            target_metric: String(fd.get("target_metric") || "sleep_hours"),
            target_direction: String(fd.get("target_direction") || "higher"),
            auto_detect_rule: String(fd.get("auto_detect_rule") || ""),
            outcome_lag_days: lagDays,
            start_date: startVal,
            duration_days: durationVal,
            baseline_days: baselineVal,
            hypothesis: String(fd.get("hypothesis") || "").trim(),
            proven_effect_summary: String(fd.get("proven_effect_summary") || "").trim(),
            outcome_notes: String(fd.get("outcome_notes") || "").trim(),
          }),
        });
        showToast("Saved habit / experiment changes", { tone: "ok" });
      } else {
        await apiJson("/api/interventions", {
          method: "POST",
          body: JSON.stringify({
            title: String(fd.get("title") || "").trim(),
            rule_text: String(fd.get("rule_text") || "").trim(),
            status: statusVal,
            target_metric: String(fd.get("target_metric") || "sleep_hours"),
            target_direction: String(fd.get("target_direction") || "higher"),
            auto_detect_rule: String(fd.get("auto_detect_rule") || ""),
            outcome_lag_days: lagDays,
            duration_days: durationVal,
            baseline_days: baselineVal,
            hypothesis: String(fd.get("hypothesis") || "").trim(),
            start_date: startVal,
          }),
        });
        showToast(statusVal === "idea" ? "Saved to Ideas / Up Next" : "Created habit / experiment", { tone: "ok" });
      }
      closeDialog($("intervention-dialog"));
      await loadAllData();
    } catch (err) {
      showToast(`Could not save intervention: ${err.message}`, { tone: "danger" });
    }
  });

  // Meds & Labs modals (Add + Edit + Multimodal Autofill) + direct PDF upload
  const syncMedDayVisibility = () => {
    $("mf-day-wrap").hidden = $("mf-slot").value !== "weekly";
  };
  const syncMedDoseDateVisibility = () => {
    const wrap = $("mf-dose-effective-wrap");
    if (!wrap) return;
    const isEditing = Boolean($("mf-id").value.trim());
    const curDose = String($("mf-dose").value || "").trim();
    const changed = isEditing && curDose !== "" && curDose !== state.editingMedOrigDose;
    wrap.hidden = !changed;
    if (changed && $("mf-dose-effective") && !$("mf-dose-effective").value) {
      $("mf-dose-effective").value = localIsoDate();
    }
  };
  $("mf-slot").addEventListener("change", syncMedDayVisibility);
  $("mf-dose")?.addEventListener("input", syncMedDoseDateVisibility);
  $("new-med-btn").addEventListener("click", () => {
    $("med-form").reset();
    $("med-dialog-title").textContent = "Add Medication / Supplement";
    setButtonText($("mf-submit-btn"), "Add to Regimen");
    $("mf-id").value = "";
    state.editingMedOrigDose = "";
    $("mf-started").value = localIsoDate();
    $("mf-ended-wrap").hidden = true;
    if ($("mf-dose-effective-wrap")) $("mf-dose-effective-wrap").hidden = true;
    syncMedDayVisibility();
    entryAutofillControllers.med?.reset({ mode: "autofill" });
    openDialog($("med-dialog"));
    entryAutofillControllers.med?.focusActive();
  });
  $("med-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("mf-id").value.trim();
    const fd = new FormData(e.target);
    const slot = String(fd.get("schedule_slot") || "morning");
    const nextDose = String(fd.get("dose") || "").trim();
    const payload = {
      name: String(fd.get("name") || "").trim(),
      kind: String(fd.get("kind") || "medication"),
      dose: nextDose,
      schedule_slot: slot,
      schedule_day: slot === "weekly" ? String(fd.get("schedule_day") || "friday") : "",
      started_on: String(fd.get("started_on") || localIsoDate()),
      intended_effect: String(fd.get("intended_effect") || "").trim(),
      change_note: String(fd.get("change_note") || "").trim(),
      notes: String(fd.get("notes") || "").trim(),
    };
    if (editId) {
      payload.ended_on = String(fd.get("ended_on") || "");
      const effDate = String(fd.get("dose_effective_on") || "").trim();
      if (effDate && nextDose && nextDose !== state.editingMedOrigDose) {
        payload.dose_effective_on = effDate;
      }
    }
    try {
      await apiJson(editId ? `/api/meds/${editId}` : "/api/meds", {
        method: editId ? "PATCH" : "POST",
        body: JSON.stringify(payload),
      });
      closeDialog($("med-dialog"));
      showToast(editId ? "Saved medication changes" : "Added to regimen", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save medication: ${err.message}`, { tone: "danger" });
    }
  });

  $("upload-lab-pdf-btn")?.addEventListener("click", () => $("lab-pdf-file-input")?.click());
  $("lab-pdf-file-input")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const isPdf = file.name.toLowerCase().endsWith(".pdf");
    let allowRawImage = false;
    if (!isPdf) {
      const ok = await confirmRawImageUpload("lab screenshot");
      if (!ok) return;
      allowRawImage = true;
    }
    const btn = $("upload-lab-pdf-btn");
    btn.disabled = true;
    setText("lab-upload-status", `Extracting lab biomarkers from ${file.name}...`);
    try {
      const postLabUpload = async (rawConsent) => {
        const fd = new FormData();
        fd.append("text", "");
        fd.append("local_date", localIsoDate());
        fd.append("occurred_at", localIsoDatetime());
        fd.append("keep_lab_file", "true");
        fd.append("allow_raw_image", rawConsent ? "true" : "false");
        fd.append("file", file, file.name);
        return fetch("/api/omni-log", {
          method: "POST",
          body: fd,
          credentials: "same-origin",
          headers: tzHeaders(),
        });
      };
      let resp = await postLabUpload(allowRawImage);
      if (resp.status === 400 && !allowRawImage) {
        const errBody = await resp.json().catch(() => ({}));
        if (String(errBody.detail || "").includes("allow_raw_image")) {
          const ok = await confirmRawImageUpload("scanned lab PDF");
          if (!ok) {
            setText("lab-upload-status", "Cancelled — scanned PDF was not sent to Gemini.");
            return;
          }
          resp = await postLabUpload(true);
        } else {
          throw new Error(errBody.detail || `Upload failed (${resp.status})`);
        }
      }
      if (resp.status === 401) {
        appHooks.showAuthGate();
        $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
        appHooks.initGoogleSignIn();
        return;
      }
      if (!resp.ok) {
        const errBody = await resp.json().catch(() => ({}));
        throw new Error(errBody.detail || `Upload failed (${resp.status})`);
      }
      const res = await resp.json();
      const labCount = res.created?.labs?.length || 0;
      const msg = labCount
        ? `Extracted ${labCount} lab biomarker${labCount === 1 ? "" : "s"} from ${file.name}`
        : res.summary || "No lab biomarkers extracted from that file.";
      setText("lab-upload-status", msg);
      showToast(msg, { tone: labCount ? "ok" : "warm" });
      await loadAllData();
    } catch (err) {
      setText("lab-upload-status", `Error: ${err.message}`);
      showToast(`Lab upload failed: ${err.message}`, { tone: "danger" });
    } finally {
      btn.disabled = false;
    }
  });

  $("new-lab-btn").addEventListener("click", () => {
    $("lab-form").reset();
    $("lab-dialog-title").textContent = "Add Lab Result";
    setButtonText($("lf-submit-btn"), "Save Lab");
    $("lf-id").value = "";
    $("lf-date").value = localIsoDate();
    entryAutofillControllers.lab?.reset({ mode: "autofill" });
    openDialog($("lab-dialog"));
    entryAutofillControllers.lab?.focusActive();
  });
  $("lf-save-all-btn")?.addEventListener("click", async () => {
    syncCurrentLabFormIntoExtractedList();
    const toSave = getExtractedLabItems().filter((it) => it && it.biomarker && String(it.value ?? "").trim() !== "");
    if (!toSave.length) {
      showToast("No complete lab items to save.", { tone: "warm" });
      return;
    }
    const btn = $("lf-save-all-btn");
    if (btn) btn.disabled = true;
    try {
      for (const item of toSave) {
        const valText = String(item.value ?? "").trim();
        const valNum = /^[+-]?\d+(?:\.\d+)?$/.test(valText) ? Number(valText) : null;
        await apiJson("/api/labs", {
          method: "POST",
          body: JSON.stringify({
            test_date: item.test_date || localIsoDate(),
            panel_name: item.panel || "General",
            biomarker: item.biomarker,
            value_num: valNum,
            value_text: valText,
            unit: item.unit || "",
            ref_low: item.ref_low ?? null,
            ref_high: item.ref_high ?? null,
            flag: item.flag || "normal",
            notes: item.notes || "",
          }),
        });
      }
      clearExtractedLabItems();
      closeDialog($("lab-dialog"));
      showToast(`Saved ${toSave.length} lab result${toSave.length === 1 ? "" : "s"}`, { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save lab results: ${err.message}`, { tone: "danger" });
    } finally {
      if (btn) btn.disabled = false;
    }
  });
  $("lab-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("lf-id").value.trim();
    const fd = new FormData(e.target);
    const valText = String(fd.get("value_text") || "").trim();
    const numericMatch = /^[+-]?\d+(?:\.\d+)?$/.test(valText);
    const valNum = numericMatch ? Number(valText) : null;
    const rawLow = String(fd.get("ref_low") || "").trim();
    const rawHigh = String(fd.get("ref_high") || "").trim();
    const payload = {
      test_date: String(fd.get("test_date") || localIsoDate()),
      panel_name: String(fd.get("panel_name") || "General").trim() || "General",
      biomarker: String(fd.get("biomarker") || "").trim(),
      value_num: valNum,
      value_text: valText,
      unit: String(fd.get("unit") || "").trim(),
      ref_low: rawLow ? Number(rawLow) : null,
      ref_high: rawHigh ? Number(rawHigh) : null,
      flag: String(fd.get("flag") || "normal"),
      notes: String(fd.get("notes") || "").trim(),
    };
    try {
      await apiJson(editId ? `/api/labs/${editId}` : "/api/labs", {
        method: editId ? "PATCH" : "POST",
        body: JSON.stringify(payload),
      });
      closeDialog($("lab-dialog"));
      showToast(editId ? "Saved lab result changes" : "Saved lab result", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save lab result: ${err.message}`, { tone: "danger" });
    }
  });
}
