import { closeDialog, flashAutofilled, openDialog } from "toolbox-ui";
import { diffPlainDays, formatPlainDate, parsePlainDate } from "../dates.js";
import { apiJson } from "./api.js";
import { confirmAction, fillAttachmentSelect, showToast } from "./dom.js";
import { createScreenshotExtractor } from "./extractor.js";
import { setCurrencySelectValue, state } from "./state.js";
import { applyScheduleBundle, renderUploads } from "./workspace.js";

const legDialog = document.getElementById("leg-dialog");
const legStartInput = document.getElementById("leg-start-input");
const legEndInput = document.getElementById("leg-end-input");
const legNightsInput = document.getElementById("leg-nights-input");
const legDeleteBtn = document.getElementById("leg-delete-btn");
const scheduleDialog = document.getElementById("schedule-dialog");

let editingLeg = null;
let editingScheduleItem = null;
let scheduleSeedMeta = {};
let schedExtractor = null;

function formatUtcIsoDate(ms) {
  const d = new Date(ms);
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, "0");
  const day = String(d.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function addPlainDays(iso, deltaDays) {
  const parts = parsePlainDate(iso);
  if (!parts) return "";
  const ms = Date.UTC(parts.year, parts.month - 1, parts.day) + Math.round(Number(deltaDays)) * 86400000;
  return formatUtcIsoDate(ms);
}

function ensureDayOption(daySel, isoDate) {
  if (!isoDate) return "";
  const prefix = `date:${isoDate}:`;
  const existing = Array.from(daySel.options).find((opt) => opt.value.startsWith(prefix));
  if (existing) return existing.value;
  const matchingLeg = (state.tripDetail?.legs || []).find(
    (l) => l.start_date && l.end_date && l.start_date <= isoDate && isoDate <= l.end_date,
  );
  const legId = matchingLeg?.id || "";
  const val = `date:${isoDate}:${legId}`;
  const label = matchingLeg
    ? `${formatPlainDate(isoDate)} (${matchingLeg.name})`
    : formatPlainDate(isoDate);
  daySel.append(new Option(label, val));
  return val;
}

// ── Leg Dialog ──────────────────────────────────────────────────────────

export function openLegDialog(leg) {
  editingLeg = leg;
  document.getElementById("leg-dialog-title").textContent = leg ? `Edit Stop: ${leg.name}` : "Add Trip Stop / Leg";
  document.getElementById("leg-name-input").value = leg?.name || "";
  document.getElementById("leg-country-input").value = leg?.country || "";
  const legTzInput = document.getElementById("leg-tz-input");
  if (legTzInput) legTzInput.value = leg?.timezone || "";
  legStartInput.value = leg?.start_date || "";
  legEndInput.value = leg?.end_date || "";
  legNightsInput.value = leg?.nights ?? 3;
  document.getElementById("leg-notes-input").value = leg?.notes || "";
  legDeleteBtn.hidden = !leg;
  openDialog(legDialog, { initialFocus: "#leg-name-input" });
}

// ── Schedule Item Dialog ────────────────────────────────────────────────

export function openScheduleDialog(itemOrDefaults = null) {
  const isExisting = Boolean(itemOrDefaults?.id);
  editingScheduleItem = isExisting ? itemOrDefaults : null;
  scheduleSeedMeta = itemOrDefaults ? { ...itemOrDefaults } : {};

  document.getElementById("schedule-dialog-title").textContent = isExisting ? "Edit Schedule Item" : "Add Schedule Item";
  const daySel = document.getElementById("sched-day-select");
  daySel.replaceChildren(new Option("Ideas Pool (unscheduled)", "pool"));
  for (const d of state.tripDetail?.days || []) {
    const val = d.day_date ? `date:${d.day_date}:${d.leg_id || ""}` : `idx:${d.day_index}:${d.leg_id || ""}`;
    const label = d.day_date
      ? `Day ${d.day_index} · ${formatPlainDate(d.day_date)} (${d.leg_name || ""})`
      : `Day ${d.day_index} (${d.leg_name || ""})`;
    daySel.append(new Option(label, val));
  }

  let selectedDay = "pool";
  if (scheduleSeedMeta.day_date) {
    selectedDay = ensureDayOption(daySel, scheduleSeedMeta.day_date) || "pool";
  } else if (scheduleSeedMeta.day_index !== null && scheduleSeedMeta.day_index !== undefined) {
    const match = (state.tripDetail?.days || []).find((d) => d.day_index === scheduleSeedMeta.day_index);
    if (match) selectedDay = match.day_date ? `date:${match.day_date}:${match.leg_id || ""}` : `idx:${match.day_index}:${match.leg_id || ""}`;
  }
  daySel.value = selectedDay;

  document.getElementById("sched-title-input").value = scheduleSeedMeta.title || "";
  document.getElementById("sched-slot-select").value = scheduleSeedMeta.time_slot || "anytime";
  document.getElementById("sched-start-input").value = scheduleSeedMeta.start_time || "";
  document.getElementById("sched-end-input").value = scheduleSeedMeta.end_time || "";
  const catSel = document.getElementById("sched-category-select");
  catSel.value = Array.from(catSel.options).some((o) => o.value === scheduleSeedMeta.category)
    ? scheduleSeedMeta.category
    : "sight";
  document.getElementById("sched-status-select").value = scheduleSeedMeta.booking_status || "idea";
  document.getElementById("sched-loc-input").value = scheduleSeedMeta.location_name || "";
  document.getElementById("sched-addr-input").value = scheduleSeedMeta.address || "";
  document.getElementById("sched-conf-input").value = scheduleSeedMeta.confirmation_code || "";
  document.getElementById("sched-cost-input").value = scheduleSeedMeta.estimated_cost ?? "";
  setCurrencySelectValue(document.getElementById("sched-currency-select"), scheduleSeedMeta.currency || "USD");
  document.getElementById("sched-url-input").value = scheduleSeedMeta.booking_url || "";
  document.getElementById("sched-notes-input").value = scheduleSeedMeta.notes || "";
  fillAttachmentSelect(document.getElementById("sched-attach-select"), scheduleSeedMeta.attachment_filename || "");

  schedExtractor?.reset();
  const initialSchedMode = (isExisting || Boolean(scheduleSeedMeta.title)) ? "manual" : "autofill";
  schedExtractor?.setMode(initialSchedMode);
  openDialog(scheduleDialog, {
    initialFocus: initialSchedMode === "autofill" ? "#sched-snippet-input" : "#sched-title-input",
  });
  if (scheduleSeedMeta._flashPrefill) {
    flashAutofilled([
      document.getElementById("sched-title-input"),
      daySel,
      scheduleSeedMeta.start_time ? document.getElementById("sched-start-input") : null,
      scheduleSeedMeta.confirmation_code ? document.getElementById("sched-conf-input") : null,
      scheduleSeedMeta.estimated_cost !== null && scheduleSeedMeta.estimated_cost !== undefined
        ? document.getElementById("sched-cost-input")
        : null,
    ]);
  }
}

// ── Event Binding ───────────────────────────────────────────────────────

export function initScheduleDialogs() {
  legStartInput.addEventListener("change", () => {
    const start = legStartInput.value;
    if (!parsePlainDate(start)) return;
    const end = legEndInput.value;
    const diff = diffPlainDays(start, end);
    if (diff !== null && diff >= 0) {
      legNightsInput.value = String(diff);
      return;
    }
    const nights = Number(legNightsInput.value);
    if (legNightsInput.value !== "" && Number.isFinite(nights) && nights >= 0) {
      legEndInput.value = addPlainDays(start, nights);
    }
  });

  legEndInput.addEventListener("change", () => {
    const start = legStartInput.value;
    const end = legEndInput.value;
    const diff = diffPlainDays(start, end);
    if (diff !== null && diff >= 0) {
      legNightsInput.value = String(diff);
    } else if (parsePlainDate(end) && !start) {
      const nights = Number(legNightsInput.value);
      if (legNightsInput.value !== "" && Number.isFinite(nights) && nights > 0) {
        legStartInput.value = addPlainDays(end, -nights);
      }
    }
  });

  legNightsInput.addEventListener("input", () => {
    const start = legStartInput.value;
    const nights = Number(legNightsInput.value);
    if (parsePlainDate(start) && legNightsInput.value !== "" && Number.isFinite(nights) && nights >= 0) {
      legEndInput.value = addPlainDays(start, nights);
    }
  });

  legDeleteBtn.addEventListener("click", async () => {
    const leg = editingLeg;
    if (!leg || !state.activeTripId) return;
    closeDialog(legDialog, "cancel");
    const ok = await confirmAction({
      title: `Delete stop "${leg.name}"?`,
      body: "Remove this stop from the trip itinerary? Linked schedule items will stay in your trip.",
      confirmLabel: "Delete stop",
      danger: true,
    });
    if (!ok) return;
    try {
      const bundle = await apiJson(
        `/api/trips/${encodeURIComponent(state.activeTripId)}/legs/${encodeURIComponent(leg.id)}`,
        { method: "DELETE" },
      );
      applyScheduleBundle(bundle);
      showToast(`Removed stop "${leg.name}".`);
    } catch (err) {
      showToast(err.message);
    }
  });

  legDialog.addEventListener("close", async () => {
    const rv = legDialog.returnValue;
    legDialog.returnValue = "";
    if (rv !== "save" || !state.activeTripId) return;
    const payload = {
      name: document.getElementById("leg-name-input").value.trim(),
      country: document.getElementById("leg-country-input").value.trim(),
      timezone: (document.getElementById("leg-tz-input")?.value || "").trim(),
      start_date: legStartInput.value,
      end_date: legEndInput.value,
      nights: Number(legNightsInput.value || 0),
      notes: document.getElementById("leg-notes-input").value.trim(),
    };
    if (!payload.name) return;
    try {
      const bundle = editingLeg
        ? await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/legs/${encodeURIComponent(editingLeg.id)}`, { method: "PATCH", body: JSON.stringify(payload) })
        : await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/legs`, { method: "POST", body: JSON.stringify(payload) });
      applyScheduleBundle(bundle);
      showToast("Stop saved.");
    } catch (err) {
      showToast(err.message);
    }
  });

  schedExtractor = createScreenshotExtractor({
    dialog: scheduleDialog,
    prefix: "sched",
    primaryInputEl: document.getElementById("sched-title-input"),
    attachSelectEl: document.getElementById("sched-attach-select"),
    snippetInputEl: document.getElementById("sched-snippet-input"),
    snippetBtnEl: document.getElementById("sched-extract-text-btn"),
    saveBtnEl: document.getElementById("sched-submit-btn"),
    target: "schedule",
    getStage: () => "schedule",
    getExistingTitle: () => document.getElementById("sched-title-input").value.trim(),
    onUploadsUpdated: renderUploads,
    onExtracted(ext) {
      const filled = [];
      const titleEl = document.getElementById("sched-title-input");
      const dayEl = document.getElementById("sched-day-select");
      const slotEl = document.getElementById("sched-slot-select");
      const startEl = document.getElementById("sched-start-input");
      const endEl = document.getElementById("sched-end-input");
      const catEl = document.getElementById("sched-category-select");
      const statusEl = document.getElementById("sched-status-select");
      const locEl = document.getElementById("sched-loc-input");
      const addrEl = document.getElementById("sched-addr-input");
      const confEl = document.getElementById("sched-conf-input");
      const costEl = document.getElementById("sched-cost-input");
      const urlEl = document.getElementById("sched-url-input");
      const notesEl = document.getElementById("sched-notes-input");

      const wasBlankForm = !titleEl.value.trim();

      if (ext.title && wasBlankForm) {
        titleEl.value = ext.title;
        filled.push({ el: titleEl, label: "Title" });
      }
      if (ext.day_date) {
        const optVal = ensureDayOption(dayEl, ext.day_date);
        if (optVal) {
          dayEl.value = optVal;
          filled.push({ el: dayEl, label: "Day" });
        }
      }
      if (ext.time_slot && ["morning", "afternoon", "evening", "dinner", "anytime"].includes(ext.time_slot)) {
        if (ext.time_slot !== "anytime" || slotEl.value === "anytime") {
          slotEl.value = ext.time_slot;
          if (ext.time_slot !== "anytime") filled.push({ el: slotEl, label: "Time block" });
        }
      }
      if (ext.start_time) {
        startEl.value = ext.start_time;
        filled.push({ el: startEl, label: "Start time" });
      }
      if (ext.end_time) {
        endEl.value = ext.end_time;
        filled.push({ el: endEl, label: "End time" });
      }
      if (ext.category && Array.from(catEl.options).some((o) => o.value === ext.category)) {
        if (wasBlankForm || (catEl.value === "sight" && ext.category !== "sight")) {
          catEl.value = ext.category;
          filled.push({ el: catEl, label: "Category" });
        }
      }
      if (ext.booking_status && ["idea", "to_book", "booked"].includes(ext.booking_status)) {
        statusEl.value = ext.booking_status;
        filled.push({ el: statusEl, label: ext.booking_status === "booked" ? "Booked" : "Status" });
      }
      if (ext.location_name && (wasBlankForm || !locEl.value.trim())) {
        locEl.value = ext.location_name;
        filled.push({ el: locEl, label: "Venue" });
      }
      if (ext.address && (wasBlankForm || !addrEl.value.trim())) {
        addrEl.value = ext.address;
        filled.push({ el: addrEl, label: "Address" });
      }
      if (ext.confirmation_code) {
        confEl.value = ext.confirmation_code;
        filled.push({ el: confEl, label: "Confirmation code" });
      }
      if (ext.estimated_cost !== null && ext.estimated_cost !== undefined) {
        costEl.value = String(ext.estimated_cost);
        filled.push({ el: costEl, label: "Cost" });
      }
      if (ext.currency) {
        scheduleSeedMeta = { ...scheduleSeedMeta, currency: ext.currency };
        const curSel = document.getElementById("sched-currency-select");
        setCurrencySelectValue(curSel, ext.currency);
        filled.push({ el: curSel, label: "Currency" });
      }
      if (ext.booking_url && !urlEl.value.trim()) {
        urlEl.value = ext.booking_url;
        filled.push({ el: urlEl, label: "Link" });
      }
      if (ext.notes) {
        const existing = notesEl.value.trim();
        if (!existing) {
          notesEl.value = ext.notes.slice(0, 400);
          filled.push({ el: notesEl, label: "Notes" });
        } else if (!existing.includes(ext.notes)) {
          notesEl.value = `${ext.notes}\n${existing}`.slice(0, 400);
          filled.push({ el: notesEl, label: "Notes" });
        }
      }
      return filled;
    },
  });

  scheduleDialog.addEventListener("close", async () => {
    const rv = scheduleDialog.returnValue;
    scheduleDialog.returnValue = "";
    schedExtractor?.reset();
    if (rv !== "save" || !state.activeTripId) return;
    const target = document.getElementById("sched-day-select").value;
    let day_date = "";
    let day_index = null;
    let leg_id = scheduleSeedMeta.leg_id || "";
    let clear_day = false;
    if (target === "pool") {
      clear_day = true;
    } else if (target.startsWith("date:")) {
      const [, dd, lid] = target.split(":");
      day_date = dd;
      if (lid) leg_id = lid;
    } else if (target.startsWith("idx:")) {
      const [, idx, lid] = target.split(":");
      day_index = Number(idx);
      if (lid) leg_id = lid;
    }

    const costRaw = document.getElementById("sched-cost-input").value;
    const payload = {
      title: document.getElementById("sched-title-input").value.trim(),
      leg_id,
      day_date,
      day_index,
      time_slot: document.getElementById("sched-slot-select").value,
      start_time: document.getElementById("sched-start-input").value,
      end_time: document.getElementById("sched-end-input").value,
      category: document.getElementById("sched-category-select").value,
      booking_status: document.getElementById("sched-status-select").value,
      location_name: document.getElementById("sched-loc-input").value.trim(),
      address: document.getElementById("sched-addr-input").value.trim(),
      confirmation_code: document.getElementById("sched-conf-input").value.trim(),
      estimated_cost: costRaw !== "" ? Number(costRaw) : null,
      currency: document.getElementById("sched-currency-select").value || "USD",
      booking_url: document.getElementById("sched-url-input").value.trim(),
      attachment_filename: document.getElementById("sched-attach-select").value,
      notes: document.getElementById("sched-notes-input").value.trim(),
      lat: scheduleSeedMeta.lat ?? null,
      lng: scheduleSeedMeta.lng ?? null,
      source_artifact_id: scheduleSeedMeta.source_artifact_id || "",
      source_option_id: scheduleSeedMeta.source_option_id || "",
    };
    if (!payload.title) return;

    try {
      const bundle = editingScheduleItem
        ? await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items/${encodeURIComponent(editingScheduleItem.id)}`, {
            method: "PATCH",
            body: JSON.stringify({ ...payload, clear_day }),
          })
        : await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items`, {
            method: "POST",
            body: JSON.stringify(payload),
          });
      applyScheduleBundle(bundle);
      const verb = payload.booking_status === "booked" ? "Booked" : "Scheduled";
      if (day_date) showToast(`${verb} "${payload.title}" on ${formatPlainDate(day_date)}.`);
      else if (day_index !== null) showToast(`${verb} "${payload.title}" on Day ${day_index}.`);
      else showToast(`Saved "${payload.title}" to Ideas Pool.`);
    } catch (err) {
      showToast(err.message);
    }
  });
}
