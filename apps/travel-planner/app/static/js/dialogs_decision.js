import { flashAutofilled, focusIfFinePointer, openDialog } from "toolbox-ui";
import { apiJson } from "./api.js";
import { $, clearFormValidation, fillAttachmentSelect, showToast, wireFormValidation } from "./dom.js";
import { createScreenshotExtractor } from "./extractor.js";
import { escapeRegExp, getDefaultCurrency, setCurrencySelectValue, state } from "./state.js";
import { applyScheduleBundle, renderUploads } from "./workspace.js";

const decisionDialog = $("decision-dialog");
const decForm = $("decision-form");
const decModeToggle = $("dec-mode-toggle");
const decExtractZone = $("dec-extract-zone");
const decPrefillBar = $("dec-prefill-bar");
const decPrefillDot = $("dec-prefill-dot");
const decPrefillStatus = $("dec-prefill-status");
const decPrefillBtn = $("dec-prefill-btn");
const decPrefillLabel = $("dec-prefill-label");
const decApplyLegsBox = $("dec-apply-legs-box");
const decApplyLegsCheck = $("dec-apply-legs-check");
const decStartDateWrap = $("dec-start-date-wrap");
const decMetaRow = $("dec-meta-row");
const decStatusSelect = $("dec-status-select");
const decBookingDetails = $("dec-booking-details");

let decisionCtx = {};
let decPrefillAbort = null;
const decDirtyFields = new Set();
let decExtractor = null;

function inferLegIdForDecision(legs = [], { stage = "", artifact = null, option = null } = {}) {
  if (stage === "destinations" || !Array.isArray(legs) || !legs.length) return "";
  if (artifact?.leg_id && legs.some((l) => l.id === artifact.leg_id)) {
    return artifact.leg_id;
  }
  const optText = [
    option?.address,
    option?.neighborhood,
    option?.name,
    option?.title,
    option?.direction_or_leg,
    option?.route_label,
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  const fullText = [optText, artifact?.title, artifact?.summary].filter(Boolean).join(" ").toLowerCase();

  const sortedLegs = [...legs]
    .filter((l) => l?.id && String(l.name || "").trim())
    .sort((a, b) => String(b.name || "").length - String(a.name || "").length);

  for (const hay of [optText, fullText]) {
    if (!hay) continue;
    for (const leg of sortedLegs) {
      const name = String(leg.name || "").trim().toLowerCase();
      if (name.length < 2) continue;
      const rx = new RegExp(`(^|[^\\p{L}\\p{N}])${escapeRegExp(name)}([^\\p{L}\\p{N}]|$)`, "u");
      if (rx.test(hay)) return leg.id;
    }
    for (const leg of sortedLegs) {
      const name = String(leg.name || "").trim().toLowerCase();
      if (name.length >= 3 && hay.includes(name)) return leg.id;
    }
  }
  if (stage === "accommodations" && sortedLegs.length === 1) {
    return sortedLegs[0].id;
  }
  return "";
}

function computeFallbackOptionCost(option, matchedLeg) {
  if (!option) return "";
  if (option.total_estimate !== null && option.total_estimate !== undefined && option.total_estimate !== "") {
    return option.total_estimate;
  }
  if (option.estimated_price !== null && option.estimated_price !== undefined && option.estimated_price !== "") {
    return option.estimated_price;
  }
  if (option.nightly_rate !== null && option.nightly_rate !== undefined && option.nightly_rate !== "") {
    const rate = Number(option.nightly_rate);
    const nights = Number(matchedLeg?.nights || 0);
    if (Number.isFinite(rate) && rate > 0 && Number.isFinite(nights) && nights > 0) {
      return Math.round(rate * nights * 100) / 100;
    }
    return option.nightly_rate;
  }
  return "";
}

export function cancelDecisionPrefill() {
  if (decPrefillAbort) {
    decPrefillAbort.abort();
    decPrefillAbort = null;
  }
  if (decPrefillDot) decPrefillDot.hidden = true;
  if (decPrefillBtn) decPrefillBtn.disabled = false;
}

export async function runDecisionPrefill({ force = false, flipToManual = false } = {}) {
  if (!state.activeTripId || !decisionDialog.open) return;
  cancelDecisionPrefill();
  const ctrl = new AbortController();
  decPrefillAbort = ctrl;

  const isDestinationStage = decisionCtx.stage === "destinations";
  if (decPrefillBar) {
    decPrefillBar.hidden = false;
    decPrefillBar.classList.remove("is-ready");
  }
  if (decPrefillDot) decPrefillDot.hidden = false;
  if (decPrefillStatus) {
    decPrefillStatus.textContent = "Synthesizing decision from trip chat & boards…";
  }
  if (decPrefillBtn) {
    decPrefillBtn.disabled = true;
    if (decPrefillLabel) decPrefillLabel.textContent = "Filling…";
  }
  if (!flipToManual && decExtractor?.getMode() === "manual") {
    decExtractor.showBanner("Filling details from trip context…", { tone: "info" });
  }

  try {
    const res = await apiJson(
      `/api/trips/${encodeURIComponent(state.activeTripId)}/decisions/prefill`,
      {
        method: "POST",
        signal: ctrl.signal,
        body: JSON.stringify({
          stage: decisionCtx.stage || state.activeStage,
          artifact_id: decisionCtx.artifact?.id || "",
          option_id: decisionCtx.option?.id || "",
          decision_id: decisionCtx.decision?.id || "",
          title_hint: $("dec-title-input").value.trim(),
          summary_hint: $("dec-summary-input").value.trim(),
        }),
      },
    );
    if (ctrl.signal.aborted || !decisionDialog.open) return;

    const pf = res?.prefill || {};
    const filled = [];
    const canFill = (el) => Boolean(el && (force || !decDirtyFields.has(el.id)));

    const titleEl = $("dec-title-input");
    const summaryEl = $("dec-summary-input");
    const legEl = $("dec-leg-select");
    const statusEl = decStatusSelect;
    const confEl = $("dec-conf-input");
    const costEl = $("dec-cost-input");
    const curEl = $("dec-currency-select");
    const urlEl = $("dec-url-input");
    const attachEl = $("dec-attach-select");
    const addrEl = $("dec-addr-input");
    const localAddrEl = $("dec-local-addr-input");
    const startDateEl = $("dec-start-date-input");

    if (pf.title && canFill(titleEl) && (force || !titleEl.value.trim())) {
      if (titleEl.value.trim() !== pf.title) {
        titleEl.value = pf.title;
        filled.push({ el: titleEl, label: "Title" });
      }
    }
    if (pf.summary && canFill(summaryEl) && summaryEl.value.trim() !== pf.summary) {
      summaryEl.value = pf.summary;
      filled.push({ el: summaryEl, label: "Summary" });
    }

    if (isDestinationStage) {
      if (
        pf.trip_start_date
        && canFill(startDateEl)
        && decStartDateWrap
        && !decStartDateWrap.hidden
        && startDateEl.value !== pf.trip_start_date
      ) {
        startDateEl.value = pf.trip_start_date;
        filled.push({ el: startDateEl, label: "Start date" });
      }
    } else {
      if (
        pf.leg_id
        && canFill(legEl)
        && Array.from(legEl.options).some((o) => o.value === pf.leg_id)
        && legEl.value !== pf.leg_id
      ) {
        legEl.value = pf.leg_id;
        filled.push({ el: legEl, label: "Stop" });
      }
      if (
        pf.booking_status
        && ["decided", "to_book", "booked"].includes(pf.booking_status)
        && canFill(statusEl)
        && statusEl.value !== pf.booking_status
      ) {
        statusEl.value = pf.booking_status;
        filled.push({ el: statusEl, label: "Status" });
      }
      let revealBookingDetails = pf.booking_status === "booked";
      if (pf.confirmation_code && canFill(confEl) && confEl.value.trim() !== pf.confirmation_code) {
        confEl.value = pf.confirmation_code;
        filled.push({ el: confEl, label: "Confirmation code" });
        revealBookingDetails = true;
      }
      if (
        pf.estimated_cost !== null
        && pf.estimated_cost !== undefined
        && canFill(costEl)
        && String(pf.estimated_cost) !== costEl.value
      ) {
        costEl.value = String(pf.estimated_cost);
        filled.push({ el: costEl, label: "Cost" });
      }
      if (pf.currency && canFill(curEl) && curEl.value !== pf.currency) {
        setCurrencySelectValue(curEl, pf.currency);
        filled.push({ el: curEl, label: "Currency" });
      }
      if (pf.booking_url && canFill(urlEl) && urlEl.value.trim() !== pf.booking_url) {
        urlEl.value = pf.booking_url;
        filled.push({ el: urlEl, label: "Booking URL" });
      }
      if (pf.address && canFill(addrEl) && addrEl.value.trim() !== pf.address) {
        addrEl.value = pf.address;
        filled.push({ el: addrEl, label: "Address" });
      }
      if (pf.local_address && canFill(localAddrEl) && localAddrEl.value.trim() !== pf.local_address) {
        localAddrEl.value = pf.local_address;
        filled.push({ el: localAddrEl, label: "Local address" });
      }
      if (
        pf.attachment_filename
        && canFill(attachEl)
        && Array.from(attachEl.options).some((o) => o.value === pf.attachment_filename)
        && attachEl.value !== pf.attachment_filename
      ) {
        attachEl.value = pf.attachment_filename;
        decExtractor?.syncAttachBtn();
        filled.push({ el: attachEl, label: "Attachment" });
        revealBookingDetails = true;
      }
      if (revealBookingDetails && decBookingDetails && !decBookingDetails.hidden) {
        decBookingDetails.open = true;
      }
    }

    decisionCtx.extractedDetails = {
      ...decisionCtx.extractedDetails,
      ...(pf.date ? { date: pf.date } : {}),
      ...(pf.address ? { address: pf.address } : {}),
      ...(pf.local_address ? { local_address: pf.local_address } : {}),
    };

    const labels = filled.map((f) => f.label).filter(Boolean);
    if (decPrefillBar) decPrefillBar.classList.add("is-ready");
    if (decPrefillDot) decPrefillDot.hidden = true;
    const statusText = labels.length
      ? `Autofilled from trip chat — review & save (${labels.join(", ")})`
      : "Verified from trip context — review & save";
    if (decPrefillStatus) decPrefillStatus.textContent = statusText;
    if (decPrefillBtn) {
      decPrefillBtn.disabled = false;
      if (decPrefillLabel) decPrefillLabel.textContent = "Re-fill from chat";
    }
    decExtractor?.showBanner(statusText, { tone: "ok" });
    if (flipToManual) {
      decExtractor?.setMode("manual");
      const focusTarget = filled[0]?.el || titleEl;
      focusIfFinePointer(focusTarget);
    }
    flashAutofilled(filled.map((f) => f.el));
  } catch (err) {
    if (err?.name === "AbortError" || ctrl.signal.aborted) return;
    if (decPrefillDot) decPrefillDot.hidden = true;
    if (decPrefillStatus) {
      decPrefillStatus.textContent = "Using local trip defaults — click Fill from trip chat to retry.";
    }
    if (decPrefillBtn) {
      decPrefillBtn.disabled = false;
      if (decPrefillLabel) decPrefillLabel.textContent = "Fill from trip chat";
    }
    if (!flipToManual) decExtractor?.hideBanner();
  } finally {
    if (decPrefillAbort === ctrl) decPrefillAbort = null;
  }
}

export function openDecisionDialog({ stage = state.activeStage, artifact = null, option = null, decision = null } = {}) {
  cancelDecisionPrefill();
  decDirtyFields.clear();
  const resolvedStage = decision?.stage || stage;
  const isDestinationStage = resolvedStage === "destinations";
  const legs = state.tripDetail?.legs || [];
  decisionCtx = {
    stage: resolvedStage,
    artifact,
    option,
    decision,
    extractedCurrency: decision?.currency || option?.currency || "",
    extractedDetails: {},
  };
  $("decision-dialog-title").textContent = decision ? "Edit Saved Decision" : "Save Trip Decision";

  const legSel = $("dec-leg-select");
  legSel.replaceChildren(new Option("Trip-wide", ""));
  for (const l of legs) {
    legSel.append(new Option(l.name, l.id));
  }

  const title = decision?.title || option?.name || option?.title || option?.route_label || "";
  const summary = decision?.summary || option?.tagline || option?.summary || option?.neighborhood || option?.carrier || "";
  $("dec-title-input").value = title;
  $("dec-summary-input").value = summary;

  if (decModeToggle) decModeToggle.hidden = isDestinationStage;
  if (decExtractZone) decExtractZone.hidden = isDestinationStage;
  if (decMetaRow) decMetaRow.hidden = isDestinationStage;
  if (decBookingDetails) decBookingDetails.hidden = isDestinationStage;

  if (isDestinationStage) {
    legSel.value = "";
    decStatusSelect.value = "decided";
    $("dec-conf-input").value = "";
    $("dec-cost-input").value = "";
    setCurrencySelectValue($("dec-currency-select"), getDefaultCurrency());
    $("dec-url-input").value = "";
    if ($("dec-addr-input")) $("dec-addr-input").value = "";
    if ($("dec-local-addr-input")) $("dec-local-addr-input").value = "";
    fillAttachmentSelect($("dec-attach-select"), "");
    if (decBookingDetails) decBookingDetails.open = false;
  } else {
    const inferredLegId = decision?.leg_id || inferLegIdForDecision(legs, { stage: resolvedStage, artifact, option });
    const matchedLeg = legs.find((l) => l.id === inferredLegId) || null;
    legSel.value = inferredLegId;
    decStatusSelect.value = decision?.booking_status || "decided";
    $("dec-conf-input").value = decision?.confirmation_code || "";
    $("dec-cost-input").value =
      decision?.estimated_cost ?? computeFallbackOptionCost(option, matchedLeg);
    setCurrencySelectValue($("dec-currency-select"), decision?.currency || option?.currency || getDefaultCurrency());
    $("dec-url-input").value = decision?.booking_url || option?.booking_url || "";
    if ($("dec-addr-input")) $("dec-addr-input").value = decision?.details?.address || option?.address || "";
    if ($("dec-local-addr-input")) $("dec-local-addr-input").value = decision?.details?.local_address || option?.local_address || "";
    fillAttachmentSelect($("dec-attach-select"), decision?.attachment_filename || "");
    // Exploratory option from a board starts collapsed; editing a saved decision or adding manually starts expanded.
    if (decBookingDetails) decBookingDetails.open = Boolean(decision) || !option;
  }

  const canApplyLegs = Boolean(
    !decision
    && isDestinationStage
    && artifact
    && ["destination_comparison", "route_options"].includes(artifact.template_type),
  );
  decApplyLegsBox.hidden = !canApplyLegs;
  decApplyLegsCheck.checked = canApplyLegs;
  if (decStartDateWrap) decStartDateWrap.hidden = !decApplyLegsCheck.checked;
  $("dec-start-date-input").value =
    canApplyLegs ? (legs.find((l) => l.start_date)?.start_date || "") : "";

  decExtractor?.reset();
  clearFormValidation(decForm);
  const initialDecMode = (!decision && !option && !isDestinationStage) ? "autofill" : "manual";
  decExtractor?.setMode(initialDecMode);
  openDialog(decisionDialog, {
    initialFocus: initialDecMode === "autofill" ? "#dec-snippet-input" : "#dec-title-input",
  });

  if (decPrefillBar) {
    decPrefillBar.hidden = false;
    decPrefillBar.classList.remove("is-ready");
  }
  if (!decision && option) {
    runDecisionPrefill({ force: false, flipToManual: false });
  } else {
    if (decPrefillDot) decPrefillDot.hidden = true;
    if (decPrefillStatus) {
      decPrefillStatus.textContent = decision
        ? "Refresh details from your trip chat & boards."
        : "Fill fields from trip chat and boards.";
    }
    if (decPrefillBtn) {
      decPrefillBtn.disabled = false;
      if (decPrefillLabel) decPrefillLabel.textContent = "Fill from trip chat";
    }
  }
}

export function initDecisionDialog() {
  decExtractor = createScreenshotExtractor({
    dialog: decisionDialog,
    prefix: "dec",
    primaryInputEl: $("dec-title-input"),
    attachSelectEl: $("dec-attach-select"),
    snippetInputEl: $("dec-snippet-input"),
    snippetBtnEl: $("dec-extract-text-btn"),
    saveBtnEl: $("dec-submit-btn"),
    target: "decision",
    getStage: () => decisionCtx.stage || state.activeStage,
    getExistingTitle: () => $("dec-title-input").value.trim(),
    canAttach: () => decisionCtx.stage !== "destinations",
    onUploadsUpdated: renderUploads,
    onExtracted(ext, upload) {
      const isDestinationStage = decisionCtx.stage === "destinations";
      cancelDecisionPrefill();
      const filled = [];
      const titleEl = $("dec-title-input");
      const summaryEl = $("dec-summary-input");
      if (ext.title && !titleEl.value.trim()) {
        titleEl.value = ext.title;
        filled.push({ el: titleEl, label: "Title" });
      }
      if (ext.summary) {
        const cur = summaryEl.value.trim();
        if (!cur) {
          summaryEl.value = ext.summary;
          filled.push({ el: summaryEl, label: "Summary" });
        } else if (!cur.includes(ext.summary)) {
          summaryEl.value = `${ext.summary} · ${cur}`.slice(0, 300);
          filled.push({ el: summaryEl, label: "Summary" });
        }
      }
      if (isDestinationStage) {
        return filled;
      }
      const legEl = $("dec-leg-select");
      const statusEl = $("dec-status-select");
      const confEl = $("dec-conf-input");
      const costEl = $("dec-cost-input");
      const urlEl = $("dec-url-input");
      const addrEl = $("dec-addr-input");
      const localAddrEl = $("dec-local-addr-input");
      const bookingDet = $("dec-booking-details");
      let revealBookingDetails = Boolean(upload?.filename);
      if (ext.leg_name && !legEl.value) {
        const targetLeg = ext.leg_name.trim().toLowerCase();
        const match = (state.tripDetail?.legs || []).find((l) => {
          const ln = (l.name || "").trim().toLowerCase();
          return ln === targetLeg || ln.includes(targetLeg) || targetLeg.includes(ln);
        });
        if (match) {
          legEl.value = match.id;
          filled.push({ el: legEl, label: "Stop" });
        }
      }
      if (ext.booking_status && ["decided", "to_book", "booked"].includes(ext.booking_status)) {
        statusEl.value = ext.booking_status;
        filled.push({ el: statusEl, label: "Status" });
        if (ext.booking_status === "booked") revealBookingDetails = true;
      }
      if (ext.confirmation_code) {
        confEl.value = ext.confirmation_code;
        filled.push({ el: confEl, label: "Confirmation code" });
        revealBookingDetails = true;
      }
      if (ext.estimated_cost !== null && ext.estimated_cost !== undefined) {
        costEl.value = String(ext.estimated_cost);
        filled.push({ el: costEl, label: "Cost" });
        revealBookingDetails = true;
      }
      if (ext.currency) {
        decisionCtx.extractedCurrency = ext.currency;
        const curSel = $("dec-currency-select");
        setCurrencySelectValue(curSel, ext.currency);
        filled.push({ el: curSel, label: "Currency" });
      }
      if (ext.booking_url && !urlEl.value.trim()) {
        urlEl.value = ext.booking_url;
        filled.push({ el: urlEl, label: "Booking URL" });
        revealBookingDetails = true;
      }
      if (ext.address && addrEl && !addrEl.value.trim()) {
        addrEl.value = ext.address;
        filled.push({ el: addrEl, label: "Address" });
        revealBookingDetails = true;
      }
      if (ext.local_address && localAddrEl && !localAddrEl.value.trim()) {
        localAddrEl.value = ext.local_address;
        filled.push({ el: localAddrEl, label: "Local address" });
        revealBookingDetails = true;
      }
      if (revealBookingDetails && bookingDet && !bookingDet.hidden) {
        bookingDet.open = true;
      }
      decisionCtx.extractedDetails = {
        ...decisionCtx.extractedDetails,
        ...(ext.date ? { date: ext.date } : {}),
        ...(ext.address ? { address: ext.address } : {}),
        ...(ext.local_address ? { local_address: ext.local_address } : {}),
      };
      return filled;
    },
  });

  wireFormValidation(decForm);

  decForm?.addEventListener("input", (event) => {
    const id = event.target instanceof Element ? event.target.id : "";
    if (id) decDirtyFields.add(id);
  });
  decForm?.addEventListener("change", (event) => {
    const id = event.target instanceof Element ? event.target.id : "";
    if (id) decDirtyFields.add(id);
  });
  decPrefillBtn?.addEventListener("click", () => {
    runDecisionPrefill({ force: true, flipToManual: true });
  });

  decApplyLegsCheck?.addEventListener("change", () => {
    if (decStartDateWrap) decStartDateWrap.hidden = !decApplyLegsCheck.checked;
  });

  decStatusSelect?.addEventListener("change", () => {
    if (decStatusSelect.value === "booked" && decBookingDetails && !decBookingDetails.hidden) {
      decBookingDetails.open = true;
    }
  });

  decForm?.addEventListener(
    "invalid",
    (event) => {
      if (
        decBookingDetails &&
        !decBookingDetails.hidden &&
        !decBookingDetails.open &&
        event.target instanceof Node &&
        decBookingDetails.contains(event.target)
      ) {
        decBookingDetails.open = true;
      }
    },
    true,
  );

  decisionDialog.addEventListener("close", async () => {
    const rv = decisionDialog.returnValue;
    decisionDialog.returnValue = "";
    cancelDecisionPrefill();
    decExtractor?.reset();
    if (rv !== "save" || !state.activeTripId) return;
    const isDestinationStage = decisionCtx.stage === "destinations";
    const prev = decisionCtx.decision;
    const costVal = $("dec-cost-input").value;
    const extraDetails = decisionCtx.extractedDetails || {};
    const addrVal = ($("dec-addr-input")?.value || "").trim();
    const localAddrVal = ($("dec-local-addr-input")?.value || "").trim();
    const hadPrevAddr = Boolean(prev?.details?.address || prev?.details?.local_address);
    const hasDetailsUpdate =
      Object.keys(extraDetails).length > 0
      || Boolean(addrVal)
      || Boolean(localAddrVal)
      || hadPrevAddr;
    const mergedDetails = hasDetailsUpdate
      ? {
          ...prev?.details,
          ...extraDetails,
          address: addrVal,
          local_address: localAddrVal,
        }
      : undefined;
    let base;
    if (isDestinationStage) {
      base = prev
        ? {
            title: $("dec-title-input").value.trim(),
            summary: $("dec-summary-input").value.trim(),
            leg_id: prev.leg_id || "",
            booking_status: prev.booking_status || "decided",
            confirmation_code: prev.confirmation_code || "",
            estimated_cost: prev.estimated_cost ?? null,
            currency: prev.currency || getDefaultCurrency(),
            booking_url: prev.booking_url || "",
            attachment_filename: prev.attachment_filename || "",
          }
        : {
            title: $("dec-title-input").value.trim(),
            summary: $("dec-summary-input").value.trim(),
            leg_id: "",
            booking_status: "decided",
            confirmation_code: "",
            estimated_cost: null,
            currency: getDefaultCurrency(),
            booking_url: "",
            attachment_filename: "",
          };
    } else {
      base = {
        title: $("dec-title-input").value.trim(),
        summary: $("dec-summary-input").value.trim(),
        leg_id: $("dec-leg-select").value,
        booking_status: $("dec-status-select").value,
        confirmation_code: $("dec-conf-input").value.trim(),
        estimated_cost: costVal !== "" ? Number(costVal) : null,
        currency: $("dec-currency-select").value || getDefaultCurrency(),
        booking_url: $("dec-url-input").value.trim(),
        attachment_filename: $("dec-attach-select").value,
        ...(mergedDetails ? { details: mergedDetails } : {}),
      };
    }
    const applyLegs = !decApplyLegsBox.hidden && decApplyLegsCheck.checked;
    try {
      let bundle;
      if (prev) {
        bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/decisions/${encodeURIComponent(prev.id)}`, {
          method: "PATCH",
          body: JSON.stringify(base),
        });
      } else {
        bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/decisions`, {
          method: "POST",
          body: JSON.stringify({
            ...base,
            stage: decisionCtx.stage,
            artifact_id: decisionCtx.artifact?.id || "",
            option_id: decisionCtx.option?.id || "",
            replace_existing: decisionCtx.stage !== "flights",
            apply_legs: applyLegs,
            trip_start_date: applyLegs ? $("dec-start-date-input").value : "",
          }),
        });
      }
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });
}
