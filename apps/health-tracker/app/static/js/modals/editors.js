/* Health Tracker — Edit & Multimodal Autofill Modal Controllers */

import { attachAutofillPane, flashAutofilled, focusIfFinePointer, openDialog } from "toolbox-ui";
import { $, confirmRawImageUpload, localIsoDate, setButtonText, setText, toDatetimeLocalValue, tzHeaders } from "../dom.js";
import {
  currentProfile,
  formatTimelineTypeLabel,
  inferOutcomeLagDaysClient,
  isMetric,
  lbToDisplay,
  parseInterventionQuickFill,
  toTimeInputValue,
} from "../format.js";
import { LOWER_IS_BETTER_METRICS, appHooks, state } from "../state.js";

export const entryAutofillControllers = {};
let extractedLabItems = [];
let activeExtractedLabIdx = 0;

export function getExtractedLabItems() {
  return extractedLabItems;
}

export function setExtractedLabItems(items) {
  extractedLabItems = Array.isArray(items) ? items.map((it) => ({ ...it })) : [];
  activeExtractedLabIdx = 0;
}

export function createEntryAutofillController({
  dialogId,
  prefix,
  endpoint,
  defaultFocusManualId,
  applyExtracted,
  offlineFallback = null,
  onReset = null,
}) {
  const dialog = $(dialogId);
  const textEl = $(`${prefix}-autofill-text`);
  let currentMode = "autofill";
  let lastSubmittedFile = null;
  let consentedFile = null;

  const ctrl = attachAutofillPane(dialog, {
    endpoint,
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      lastSubmittedFile = file || null;
      const fd = new FormData();
      if (text) fd.append("text", text);
      if (file) {
        fd.append("file", file, file.name || "attachment.png");
        fd.append("allow_raw_image", consentedFile === file ? "true" : "false");
      }
      return {
        method: "POST",
        body: fd,
        credentials: "same-origin",
        headers: tzHeaders(),
        signal,
      };
    },
    onExtracted: (res, { setStatus }) => {
      consentedFile = null;
      const outcome = applyExtracted(res, { offline: false });
      const touched = outcome?.touched || [];
      if (!touched.length) {
        throw new Error("Could not detect fields from that input — switch to Manual or try another snippet.");
      }
      const msg =
        outcome?.bannerText ||
        `Autofilled ${touched.length} field${touched.length === 1 ? "" : "s"}${res.photo_purged ? " (image purged)" : ""} — review & save.`;
      setStatus(msg, { tone: "ok" });
      return touched;
    },
    onError: async (/** @type {any} */ err) => {
      const errMsg = String(err?.message || "");
      if (lastSubmittedFile && consentedFile !== lastSubmittedFile && errMsg.includes("allow_raw_image")) {
        const kindLabel = lastSubmittedFile.name?.toLowerCase().endsWith(".pdf")
          ? "scanned PDF"
          : "raw photo or screenshot";
        const approved = await confirmRawImageUpload(kindLabel);
        if (approved) {
          consentedFile = lastSubmittedFile;
          ctrl.runExtract();
        } else {
          ctrl.setStatus("Cancelled — raw image/PDF was not sent to Gemini.", { tone: "warm" });
        }
        return;
      }
      const rawText = String(textEl?.value || "").trim();
      const fileInput = dialog?.querySelector("[data-autofill-file]");
      const hasFile = Boolean(fileInput?.files?.length);
      if (!hasFile && rawText && typeof offlineFallback === "function") {
        const fallbackOutcome = offlineFallback(rawText);
        const touched = fallbackOutcome?.touched || [];
        if (touched.length) {
          ctrl.setMode("manual");
          ctrl.setStatus(
            fallbackOutcome.bannerText ||
              `Autofilled ${touched.length} field${touched.length === 1 ? "" : "s"} offline — review & save.`,
            { tone: "ok" },
          );
          flashAutofilled(touched);
          window.requestAnimationFrame(() => {
            focusIfFinePointer(fallbackOutcome.focusEl || touched[0] || $(defaultFocusManualId));
          });
          return;
        }
      }
      if (errMsg.includes("401")) {
        appHooks.showAuthGate();
        $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
        appHooks.initGoogleSignIn();
      }
    },
  });

  textEl?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      ctrl.runExtract();
    }
  });

  dialog?.addEventListener("close", () => {
    lastSubmittedFile = null;
    consentedFile = null;
    ctrl.reset();
    if (typeof onReset === "function") onReset();
  });

  return {
    reset({ mode: startMode = "autofill", bannerText = "" } = {}) {
      currentMode = startMode === "manual" ? "manual" : "autofill";
      lastSubmittedFile = null;
      consentedFile = null;
      ctrl.reset();
      if (typeof onReset === "function") onReset();
      ctrl.setMode(currentMode, { animate: false });
      if (bannerText) ctrl.setStatus(bannerText, { tone: "ok" });
    },
    focusActive() {
      window.requestAnimationFrame(() => {
        focusIfFinePointer(currentMode === "autofill" ? textEl : $(defaultFocusManualId));
      });
    },
    setMode(nextMode) {
      currentMode = nextMode === "manual" ? "manual" : "autofill";
      ctrl.setMode(currentMode);
    },
    setBanner(msg) {
      ctrl.setStatus(msg || "", { tone: "ok" });
    },
    isOpen: () => Boolean(dialog?.open),
  };
}

export function applyMedFields(fields) {
  if (!fields || typeof fields !== "object") return { touched: [] };
  const touched = [];
  if (fields.name) {
    $("mf-name").value = fields.name;
    touched.push($("mf-name"));
  }
  if (fields.kind && ["medication", "supplement"].includes(fields.kind)) {
    $("mf-kind").value = fields.kind;
    touched.push($("mf-kind"));
  }
  if (fields.dose) {
    $("mf-dose").value = fields.dose;
    touched.push($("mf-dose"));
  }
  if (fields.schedule_slot) {
    $("mf-slot").value = fields.schedule_slot;
    touched.push($("mf-slot"));
    $("mf-day-wrap").hidden = $("mf-slot").value !== "weekly";
  }
  if (fields.schedule_slot === "weekly" && fields.schedule_day) {
    $("mf-day").value = fields.schedule_day;
    touched.push($("mf-day"));
  }
  if (fields.started_on) {
    $("mf-started").value = fields.started_on;
    touched.push($("mf-started"));
  }
  if (fields.intended_effect && $("mf-intended")) {
    $("mf-intended").value = fields.intended_effect;
    touched.push($("mf-intended"));
  }
  if (fields.change_note && $("mf-change-note")) {
    $("mf-change-note").value = fields.change_note;
    touched.push($("mf-change-note"));
  }
  if (fields.notes) {
    $("mf-notes").value = fields.notes;
    touched.push($("mf-notes"));
  }
  return { touched, focusEl: touched[0] || $("mf-name") };
}

export function applyInterventionFields(fields) {
  if (!fields || typeof fields !== "object") return { touched: [] };
  const touched = [];
  if (fields.title) {
    $("if-title").value = fields.title;
    touched.push($("if-title"));
  }
  if (fields.rule_text) {
    $("if-rule").value = fields.rule_text;
    touched.push($("if-rule"));
  }
  const stage = fields.stage || fields.status;
  if (stage && ["testing", "playbook", "idea", "paused", "archived"].includes(stage)) {
    $("if-status").value = stage;
    touched.push($("if-status"));
  }
  if (fields.target_metric && $("if-metric").querySelector(`option[value="${fields.target_metric}"]`)) {
    $("if-metric").value = fields.target_metric;
    touched.push($("if-metric"));
  }
  const dir = fields.goal_direction || fields.target_direction;
  if (dir && ["higher", "lower"].includes(dir)) {
    $("if-dir").value = dir;
    touched.push($("if-dir"));
  }
  if (fields.auto_detect_rule !== undefined) {
    $("if-auto").value = fields.auto_detect_rule || "";
    if (fields.auto_detect_rule) touched.push($("if-auto"));
  }
  if (fields.outcome_lag_days !== undefined && $("if-lag")) {
    $("if-lag").value = String(Number(fields.outcome_lag_days) >= 1 ? 1 : 0);
    touched.push($("if-lag"));
  }
  const days = fields.trial_days || fields.duration_days;
  if (days && $("if-days")) {
    $("if-days").value = String(Math.max(3, Math.min(180, Number(days) || 14)));
    touched.push($("if-days"));
  }
  if (fields.baseline_days && $("if-baseline-days")) {
    const bVal = String(fields.baseline_days);
    if ($("if-baseline-days").querySelector(`option[value="${bVal}"]`)) {
      $("if-baseline-days").value = bVal;
      touched.push($("if-baseline-days"));
    }
  }
  if (fields.hypothesis) {
    $("if-hyp").value = fields.hypothesis;
    touched.push($("if-hyp"));
  }
  return { touched, focusEl: touched[0] || $("if-title") };
}

export function applyLabItemFields(item) {
  if (!item || typeof item !== "object") return { touched: [] };
  const touched = [];
  if (item.test_date) {
    $("lf-date").value = item.test_date;
    touched.push($("lf-date"));
  }
  const panel = item.panel || item.panel_name;
  if (panel) {
    $("lf-panel").value = panel;
    touched.push($("lf-panel"));
  }
  if (item.biomarker) {
    $("lf-bio").value = item.biomarker;
    touched.push($("lf-bio"));
  }
  const val = item.value ?? item.value_text;
  if (val !== undefined && val !== null && String(val).trim() !== "") {
    $("lf-val").value = String(val).trim();
    touched.push($("lf-val"));
  }
  if (item.unit !== undefined) {
    $("lf-unit").value = item.unit || "";
    if (item.unit) touched.push($("lf-unit"));
  }
  if (item.ref_low !== undefined && item.ref_low !== null && item.ref_low !== "") {
    $("lf-ref-low").value = String(item.ref_low);
    touched.push($("lf-ref-low"));
  } else {
    $("lf-ref-low").value = "";
  }
  if (item.ref_high !== undefined && item.ref_high !== null && item.ref_high !== "") {
    $("lf-ref-high").value = String(item.ref_high);
    touched.push($("lf-ref-high"));
  } else {
    $("lf-ref-high").value = "";
  }
  if (item.flag && ["normal", "high", "low", "borderline", "abnormal"].includes(item.flag)) {
    $("lf-flag").value = item.flag;
    touched.push($("lf-flag"));
  }
  if (item.notes !== undefined) {
    $("lf-notes").value = item.notes || "";
    if (item.notes) touched.push($("lf-notes"));
  }
  return { touched, focusEl: touched[0] || $("lf-bio") };
}

export function syncCurrentLabFormIntoExtractedList() {
  if (!extractedLabItems.length || !extractedLabItems[activeExtractedLabIdx]) return;
  const rawLow = $("lf-ref-low").value.trim();
  const rawHigh = $("lf-ref-high").value.trim();
  extractedLabItems[activeExtractedLabIdx] = {
    test_date: $("lf-date").value.trim() || localIsoDate(),
    panel: $("lf-panel").value.trim() || "General",
    biomarker: $("lf-bio").value.trim(),
    value: $("lf-val").value.trim(),
    unit: $("lf-unit").value.trim(),
    ref_low: rawLow !== "" ? Number(rawLow) : null,
    ref_high: rawHigh !== "" ? Number(rawHigh) : null,
    flag: $("lf-flag").value || "normal",
    notes: $("lf-notes").value.trim(),
  };
}

export function renderExtractedLabMultiStrip() {
  const strip = $("lf-multi-strip");
  const chips = $("lf-multi-chips");
  const saveAllBtn = $("lf-save-all-btn");
  if (!strip || !chips) return;
  chips.replaceChildren();
  if (extractedLabItems.length <= 1) {
    strip.hidden = true;
    return;
  }
  strip.hidden = false;
  if (saveAllBtn) setButtonText(saveAllBtn, `Save All (${extractedLabItems.length})`);
  extractedLabItems.forEach((item, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip autofill-multi-chip";
    btn.setAttribute("aria-pressed", String(idx === activeExtractedLabIdx));
    const lbl = document.createElement("span");
    lbl.textContent = item.value ? `${item.biomarker || "Lab"}: ${item.value}` : item.biomarker || `Lab ${idx + 1}`;
    btn.append(lbl);
    btn.addEventListener("click", () => {
      syncCurrentLabFormIntoExtractedList();
      activeExtractedLabIdx = idx;
      const { touched } = applyLabItemFields(extractedLabItems[idx]);
      flashAutofilled(touched);
      renderExtractedLabMultiStrip();
    });
    chips.append(btn);
  });
}

export function clearExtractedLabItems() {
  extractedLabItems = [];
  activeExtractedLabIdx = 0;
  if ($("lf-multi-strip")) $("lf-multi-strip").hidden = true;
  if ($("lf-multi-chips")) $("lf-multi-chips").replaceChildren();
}

export function applyProtocolFields(fields) {
  if (!fields || typeof fields !== "object") return { touched: [] };
  const touched = [];
  if (fields.title) {
    $("pf-title").value = fields.title;
    touched.push($("pf-title"));
  }
  if (fields.when_to_use) {
    $("pf-when").value = fields.when_to_use;
    touched.push($("pf-when"));
  }
  if (Array.isArray(fields.tags) && fields.tags.length) {
    $("pf-tags").value = fields.tags.join(", ");
    touched.push($("pf-tags"));
  }
  const body = fields.body || fields.body_md;
  if (body) {
    $("pf-body").value = body;
    touched.push($("pf-body"));
  }
  return { touched, focusEl: touched[0] || $("pf-title") };
}

export function openEditEntryDialog(entry) {
  const dlg = $("entry-dialog");
  state.editingEntryMetrics = { ...entry.metrics };
  $("ef-id").value = entry.id;
  $("ef-title").value = entry.title || "";
  $("ef-type").value = entry.entry_type || "meal";
  $("ef-occurred").value = toDatetimeLocalValue(entry.occurred_at, entry.local_date);
  $("ef-tags").value = (entry.tags || []).join(", ");
  const m = entry.metrics || {};
  $("ef-kcal").value = m.kcal ?? "";
  $("ef-protein").value = m.protein_g ?? "";
  $("ef-fiber").value = m.fiber_g ?? "";
  $("ef-sodium").value = m.sodium_mg ?? "";
  $("ef-dur").value = m.duration_min ?? "";
  $("ef-notes").value = entry.notes || "";
  openDialog(dlg);
}

export function openEditVitalDialog(vital) {
  const dlg = $("edit-vital-dialog");
  const prof = currentProfile();
  const metric = isMetric(prof);
  $("edit-vital-dialog-title").textContent = `Edit ${formatTimelineTypeLabel(vital.vital_type)} Vital`;
  $("vf-id").value = vital.id;
  $("vf-type").value = vital.vital_type;
  $("vf-recorded").value = toDatetimeLocalValue(vital.recorded_at, vital.local_date);
  $("vf-notes").value = vital.notes || "";

  $("vf-weight-fields").hidden = vital.vital_type !== "weight";
  $("vf-bp-fields").hidden = vital.vital_type !== "bp";
  $("vf-sleep-fields").hidden = vital.vital_type !== "sleep";

  if (vital.vital_type === "weight") {
    setText("vf-weight-label", metric ? "Weight (kg)" : "Weight (lb)");
    $("vf-weight").value = lbToDisplay(vital.weight_lb, prof) ?? "";
    $("vf-bf").value = vital.body_fat_pct ?? "";
  } else if (vital.vital_type === "bp") {
    $("vf-sys").value = vital.systolic ?? "";
    $("vf-dia").value = vital.diastolic ?? "";
    $("vf-pulse").value = vital.pulse ?? "";
    $("vf-tod").value = vital.time_of_day || "am";
  } else if (vital.vital_type === "sleep") {
    $("vf-sleep-hrs").value = vital.sleep_hours ?? "";
    $("vf-sleep-qual").value = vital.sleep_quality ?? "";
    $("vf-bedtime").value = toTimeInputValue(vital.bedtime);
    $("vf-wake-time").value = toTimeInputValue(vital.wake_time);
    $("vf-awakenings").value = vital.awakenings ?? "";
    $("vf-rhr").value = vital.resting_hr ?? "";
    $("vf-hrv").value = vital.hrv_ms ?? "";
  }
  openDialog(dlg);
}

export function openEditInterventionDialog(iv) {
  $("intervention-form").reset();
  $("int-dialog-title").textContent = iv.regimen_id ? "Edit Linked Trial" : "Edit Habit / Experiment";
  setButtonText($("if-submit-btn"), "Save Changes");
  $("if-id").value = iv.id;
  if ($("if-regimen-id")) $("if-regimen-id").value = iv.regimen_id || "";
  if ($("if-target-biomarker")) $("if-target-biomarker").value = iv.target_biomarker || "";
  const linkedWrap = $("if-linked-meta");
  const linkedPill = $("if-linked-meta-pill");
  if (linkedWrap && linkedPill) {
    const bits = [];
    if (iv.linked_med_name) bits.push(`Linked regimen: ${iv.linked_med_name}`);
    else if (iv.regimen_id) bits.push("Linked to medication regimen");
    if (iv.target_biomarker) bits.push(`Lab biomarker: ${iv.target_biomarker}`);
    linkedPill.textContent = bits.join(" · ");
    linkedWrap.hidden = !bits.length;
  }
  $("if-title").value = iv.title || "";
  $("if-rule").value = iv.rule_text || "";
  $("if-status").value = iv.status || "testing";
  const metricSel = $("if-metric");
  metricSel.value =
    iv.target_metric && metricSel.querySelector(`option[value="${iv.target_metric}"]`)
      ? iv.target_metric
      : "sleep_hours";
  $("if-dir").value = iv.target_direction || "higher";
  $("if-auto").value = iv.auto_detect_rule || "";
  if ($("if-lag")) $("if-lag").value = String(Number(iv.outcome_lag_days || 0) >= 1 ? 1 : 0);
  $("if-days").value = iv.planned_days || 14;
  $("if-days-wrap").hidden = false;
  if ($("if-start-date")) $("if-start-date").value = String(iv.start_date || localIsoDate()).slice(0, 10);
  if ($("if-baseline-days")) {
    const bd = String(iv.baseline_days || 14);
    $("if-baseline-days").value = $("if-baseline-days").querySelector(`option[value="${bd}"]`) ? bd : "14";
  }
  $("if-hyp").value = iv.hypothesis || "";
  $("if-proven").value = iv.proven_effect_summary || "";
  $("if-outcome").value = iv.outcome_notes || "";
  $("if-edit-extras").hidden = false;
  entryAutofillControllers.intervention?.reset({ mode: "manual" });
  openDialog($("intervention-dialog"));
  entryAutofillControllers.intervention?.focusActive();
}

export function openNewProtocolDialog({ title = "", when_to_use = "", tags = "", body_md = "", source = "manual" } = {}) {
  $("protocol-form").reset();
  $("protocol-modal-title").textContent = "New Protocol / Guide";
  setButtonText($("pf-submit-btn"), "Save Protocol");
  $("pf-id").value = "";
  $("pf-source").value = source || "manual";
  $("pf-title").value = title || "";
  $("pf-when").value = when_to_use || "";
  $("pf-tags").value = Array.isArray(tags) ? tags.join(", ") : String(tags || "");
  $("pf-body").value = body_md || "";
  const prefilled = Boolean(title || body_md);
  entryAutofillControllers.protocol?.reset({
    mode: prefilled ? "manual" : "autofill",
    bannerText: prefilled ? "Prefilled from Advisor — review & save." : "",
  });
  openDialog($("protocol-modal"));
  entryAutofillControllers.protocol?.focusActive();
  if (prefilled) {
    flashAutofilled([$("pf-title"), $("pf-body")]);
  }
}

export function openEditProtocolDialog(proto) {
  $("protocol-form").reset();
  $("protocol-modal-title").textContent = "Edit Protocol / Guide";
  setButtonText($("pf-submit-btn"), "Save Changes");
  $("pf-id").value = proto.id || "";
  $("pf-source").value = proto.source || "manual";
  $("pf-title").value = proto.title || "";
  $("pf-when").value = proto.when_to_use || "";
  $("pf-tags").value = Array.isArray(proto.tags) ? proto.tags.join(", ") : "";
  $("pf-body").value = proto.body_md || "";
  entryAutofillControllers.protocol?.reset({ mode: "manual" });
  openDialog($("protocol-modal"));
  entryAutofillControllers.protocol?.focusActive();
}

export function openNewIdeaDialog({ title = "", rule_text = "", hypothesis = "", rawText = "" } = {}) {
  $("intervention-form").reset();
  $("int-dialog-title").textContent = "New Experiment Idea";
  setButtonText($("if-submit-btn"), "Save Idea");
  $("if-id").value = "";
  if ($("if-regimen-id")) $("if-regimen-id").value = "";
  if ($("if-target-biomarker")) $("if-target-biomarker").value = "";
  if ($("if-linked-meta")) $("if-linked-meta").hidden = true;
  $("if-days-wrap").hidden = false;
  $("if-edit-extras").hidden = true;

  const parsed = rawText ? parseInterventionQuickFill(title || rawText.slice(0, 220)) : null;
  const finalTitle = title || parsed?.title || "";
  const finalRule = rule_text || finalTitle;
  const finalMetric = parsed?.target_metric || "sleep_hours";
  const finalDir = parsed?.target_direction || (LOWER_IS_BETTER_METRICS.has(finalMetric) ? "lower" : "higher");
  const finalAuto = parsed?.auto_detect_rule || "";
  const finalLag = inferOutcomeLagDaysClient({
    target_metric: finalMetric,
    auto_detect_rule: finalAuto,
    title: finalTitle,
    rule_text: finalRule,
    hypothesis: hypothesis || rawText.slice(0, 300),
  });

  $("if-title").value = finalTitle;
  $("if-rule").value = finalRule;
  $("if-status").value = "idea";
  $("if-metric").value = finalMetric;
  $("if-dir").value = finalDir;
  $("if-auto").value = finalAuto;
  if ($("if-lag")) $("if-lag").value = String(finalLag);
  $("if-days").value = String(parsed?.duration_days || 14);
  if ($("if-start-date")) $("if-start-date").value = localIsoDate();
  if ($("if-baseline-days")) $("if-baseline-days").value = "14";
  $("if-hyp").value = hypothesis || "";
  const prefilled = Boolean(rawText || title);
  entryAutofillControllers.intervention?.reset({
    mode: prefilled ? "manual" : "autofill",
    bannerText: rawText ? "Prefilled from Advisor reply — review & save to Ideas / Up Next." : "",
  });
  openDialog($("intervention-dialog"));
  entryAutofillControllers.intervention?.focusActive();
  if (rawText) {
    flashAutofilled([$("if-title"), $("if-rule"), $("if-status"), $("if-hyp")]);
  }
}

export function openEditMedDialog(med) {
  $("med-form").reset();
  $("med-dialog-title").textContent = "Edit Medication / Supplement";
  setButtonText($("mf-submit-btn"), "Save Changes");
  $("mf-id").value = med.id;
  state.editingMedOrigDose = String(med.dose || "").trim();
  $("mf-name").value = med.name || "";
  $("mf-kind").value = med.kind || "medication";
  $("mf-dose").value = med.dose || "";
  $("mf-slot").value = med.schedule_slot || "morning";
  $("mf-day").value = med.schedule_day || "friday";
  $("mf-day-wrap").hidden = $("mf-slot").value !== "weekly";
  $("mf-started").value = med.started_on || localIsoDate();
  $("mf-ended").value = med.ended_on || "";
  $("mf-ended-wrap").hidden = false;
  if ($("mf-dose-effective")) $("mf-dose-effective").value = localIsoDate();
  if ($("mf-dose-effective-wrap")) $("mf-dose-effective-wrap").hidden = true;
  if ($("mf-intended")) $("mf-intended").value = med.intended_effect || "";
  if ($("mf-change-note")) $("mf-change-note").value = med.change_note || "";
  $("mf-notes").value = med.notes || "";
  entryAutofillControllers.med?.reset({ mode: "manual" });
  openDialog($("med-dialog"));
  entryAutofillControllers.med?.focusActive();
}

export function openEditLabDialog(lb) {
  $("lab-form").reset();
  $("lab-dialog-title").textContent = "Edit Lab Result";
  setButtonText($("lf-submit-btn"), "Save Changes");
  $("lf-id").value = lb.id;
  $("lf-date").value = lb.test_date || localIsoDate();
  $("lf-panel").value = lb.panel_name || "General";
  $("lf-bio").value = lb.biomarker || "";
  $("lf-val").value = lb.value_text || (lb.value_num != null ? String(lb.value_num) : "");
  $("lf-unit").value = lb.unit || "";
  $("lf-ref-low").value = lb.ref_low ?? "";
  $("lf-ref-high").value = lb.ref_high ?? "";
  $("lf-flag").value = lb.flag || "normal";
  $("lf-notes").value = lb.notes || "";
  entryAutofillControllers.lab?.reset({ mode: "manual" });
  openDialog($("lab-dialog"));
  entryAutofillControllers.lab?.focusActive();
}
