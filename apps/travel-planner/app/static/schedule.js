import {
  disableAutofill as sharedDisableAutofill,
  focusIfFinePointer,
  rafThrottle,
  scrollIntoViewSafe,
  tbIcon,
} from "toolbox-ui";
import {
  formatDateRange,
  formatMoney,
  formatPlainDate,
  formatShortDuration,
  getTripTimingStatus,
  parseNextDayOffset,
  parseTimeMinutes,
} from "./dates.js";
import { destroyMap, googleMapsUrl, renderLeafletMap } from "./map_view.js";
import {
  dayColor,
  formatBookingStatusLabel,
  formatCategoryLabel,
  formatDistanceKm,
  formatTimeSlotLabel,
  googleMapsMultiStopRouteUrl,
  haversineKm,
  makeRobotIcon,
  makeUiIcon,
} from "./travel_utils.js";
import {
  authorColor,
  countUnscheduledShortlistOptions,
  makeCopyAddressButton,
  makeCopyTagButton,
  renderArtifactDetail,
  renderQuickAskBox,
  renderVoteControls,
  renderVoteSummary,
} from "./boards.js";

const SKIP_AUTOFILL_INPUT_TYPES = new Set([
  "hidden",
  "submit",
  "button",
  "reset",
  "checkbox",
  "radio",
  "file",
  "range",
  "color",
]);

function disableAutofill(node, attrs = {}) {
  if (!node || attrs?.["data-auth-form"] === "true") return node;
  const tag = node.tagName?.toLowerCase();
  if (tag === "form" || tag === "textarea") {
    return sharedDisableAutofill(node);
  }
  if (tag === "input") {
    const inputType = String(attrs?.type || "text").toLowerCase();
    if (!SKIP_AUTOFILL_INPUT_TYPES.has(inputType)) {
      return sharedDisableAutofill(node);
    }
  }
  return node;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  disableAutofill(node, attrs);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "className") node.className = v;
    else if (k === "textContent") node.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else node.setAttribute(k, String(v));
  }
  for (const ch of children.flat()) {
    if (ch === null || ch === undefined || ch === false) continue;
    node.append(typeof ch === "string" ? document.createTextNode(ch) : ch);
  }
  return node;
}

function buildScheduleMapData(days, ideasPool, { selectedDay = "all", showStays = true, showIdeas = true } = {}) {
  const points = [];
  const polylines = [];
  const daySummaries = [];
  const seenStayKeys = new Set();

  for (const day of days || []) {
    const color = dayColor(day.day_index);
    const inScope = selectedDay === "all" || Number(selectedDay) === Number(day.day_index);

    const coordStops = [];
    const routeStops = [];
    const legs = [];
    let totalKm = 0;

    let prevCoordStop = null;
    for (const it of day.items || []) {
      const hasCoord = typeof it.lat === "number" && typeof it.lng === "number" && !Number.isNaN(it.lat) && !Number.isNaN(it.lng);
      if (hasCoord || it.address || it.location_name) {
        routeStops.push({
          name: it.location_name || it.title,
          address: it.address,
          lat: hasCoord ? it.lat : null,
          lng: hasCoord ? it.lng : null,
          title: it.title,
        });
      }
      if (hasCoord) {
        const order = coordStops.length + 1;
        let legKm = null;
        if (prevCoordStop) {
          legKm = haversineKm(prevCoordStop.lat, prevCoordStop.lng, it.lat, it.lng);
          if (legKm !== null) {
            totalKm += legKm;
            legs.push({ from: prevCoordStop.title, to: it.title, km: legKm });
          }
        }
        coordStops.push({
          order,
          title: it.title,
          lat: it.lat,
          lng: it.lng,
          address: it.address,
          time: it.start_time || it.time_slot,
          legKm,
        });
        if (inScope) {
          points.push({
            lat: it.lat,
            lng: it.lng,
            order,
            color,
            label: it.title,
            subtitle: `Day ${day.day_index}${day.day_date ? ` (${day.day_date})` : ""} · ${it.start_time || it.time_slot}`,
            legDistanceLabel: legKm !== null ? `${formatDistanceKm(legKm)} from stop #${order - 1}` : "",
            address: it.address,
            kind: it.category === "food" || it.category === "coffee" ? "food" : "sight",
          });
        }
        prevCoordStop = it;
      }
    }

    if (inScope && showStays) {
      for (const stay of day.stays || []) {
        const det = stay.details || {};
        if (typeof det.lat === "number" && typeof det.lng === "number" && !Number.isNaN(det.lat) && !Number.isNaN(det.lng)) {
          const stayKey = stay.id || `${stay.title}:${det.lat}:${det.lng}`;
          if (seenStayKeys.has(stayKey)) continue;
          seenStayKeys.add(stayKey);
          points.push({
            lat: det.lat,
            lng: det.lng,
            label: `Stay: ${stay.title}`,
            subtitle: day.leg_name || "Stay",
            address: det.address,
            kind: "stay",
            primary: true,
          });
        }
      }
    }

    if (inScope && coordStops.length >= 2) {
      polylines.push({
        coords: coordStops.map((s) => [s.lat, s.lng]),
        color,
      });
    }

    // Build Google Maps multi-stop route URL (if 1 stop + 1 stay, route stay -> stop)
    let routeCandidates = routeStops;
    if (routeCandidates.length === 1 && (day.stays || []).length) {
      const st = day.stays[0];
      const det = st.details || {};
      if ((typeof det.lat === "number" && typeof det.lng === "number") || det.address) {
        routeCandidates = [
          { name: st.title, address: det.address, lat: det.lat, lng: det.lng, title: st.title },
          routeCandidates[0],
        ];
      }
    }
    const routeUrl = googleMapsMultiStopRouteUrl(routeCandidates);

    daySummaries.push({
      day,
      color,
      coordStops,
      routeStops: routeCandidates,
      legs,
      totalKm,
      routeUrl,
    });
  }

  if (showIdeas) {
    for (const it of ideasPool || []) {
      if (typeof it.lat === "number" && typeof it.lng === "number" && !Number.isNaN(it.lat) && !Number.isNaN(it.lng)) {
        points.push({
          lat: it.lat,
          lng: it.lng,
          label: `Idea: ${it.title}`,
          subtitle: "Ideas Pool",
          address: it.address,
          kind: "experience",
        });
      }
    }
  }

  return { points, polylines, daySummaries };
}

const SLOT_ANCHOR_MINUTES = {
  morning: 540,
  afternoon: 840,
  evening: 1080,
  dinner: 1140,
  anytime: 1440,
};

export const SPREAD_SLOTS = Object.freeze([
  { key: "morning", label: "Morning" },
  { key: "afternoon", label: "Afternoon" },
  { key: "evening", label: "Evening" },
  { key: "dinner", label: "Dinner" },
]);

const SPREAD_CHAPTER_SERIES = Object.freeze([
  "var(--accent)",
  "var(--tb-series-1, #1e4e79)",
  "var(--tb-series-2, #1b6e3c)",
  "var(--tb-series-4, #7d2e5c)",
  "var(--tb-series-3, #9e5210)",
  "var(--tb-series-5, #11645c)",
]);

export function classifySpreadSlot(item) {
  const raw = String(item?.time_slot || "").trim().toLowerCase();
  if (raw === "morning" || raw === "afternoon" || raw === "evening" || raw === "dinner") {
    return raw;
  }
  const mins = parseTimeMinutes(item?.start_time);
  const cat = String(item?.category || "").trim().toLowerCase();
  if (mins !== null) {
    if (mins < 720) return "morning";
    if (mins < 1020) return "afternoon";
    return cat === "food" ? "dinner" : "evening";
  }
  if (cat === "coffee") return "morning";
  if (cat === "food") return "dinner";
  if (cat === "nightlife") return "evening";
  return "afternoon";
}

export function computeDayPace(day, dayAnalysis = null) {
  const analysis = dayAnalysis || analyzeDaySchedule(day);
  const totalCount = (day?.items || []).length;
  if (analysis.conflictCount > 0) {
    return {
      key: "conflict",
      label: analysis.conflictCount === 1 ? "Conflict" : `Conflicts · ${analysis.conflictCount}`,
      tone: "danger",
      count: totalCount,
    };
  }
  if (totalCount === 0) {
    return { key: "open", label: "Open", tone: "", count: 0 };
  }
  if (totalCount <= 2) {
    return { key: "light", label: `Light · ${totalCount}`, tone: "ok", count: totalCount };
  }
  if (totalCount <= 4) {
    return { key: "balanced", label: `Balanced · ${totalCount}`, tone: "", count: totalCount };
  }
  return { key: "packed", label: `Packed · ${totalCount}`, tone: "warm", count: totalCount };
}

export function analyzeDaySchedule(day) {
  const items = day?.items || [];
  const warningsByItemId = new Map();
  let conflictCount = 0;
  let gapCount = 0;

  const addWarning = (itemId, tone, text) => {
    if (!warningsByItemId.has(itemId)) warningsByItemId.set(itemId, []);
    const list = warningsByItemId.get(itemId);
    if (!list.some((w) => w.text === text)) {
      list.push({ tone, text });
      if (tone === "danger") conflictCount += 1;
      else gapCount += 1;
    }
  };

  const parsed = items.map((item, origIdx) => {
    const startMins = parseTimeMinutes(item.start_time);
    const endMinsRaw = parseTimeMinutes(item.end_time);
    const endMins = startMins !== null && endMinsRaw !== null
      ? (endMinsRaw >= startMins ? endMinsRaw : endMinsRaw + 1440)
      : null;
    const anchor = startMins !== null ? startMins : (SLOT_ANCHOR_MINUTES[item.time_slot] ?? 1440);
    return { item, origIdx, startMins, endMins, anchor };
  });

  // 1. Order drift check (timed items appearing out of ascending start_time order)
  const timedInManualOrder = parsed.filter((p) => p.startMins !== null);
  let isOutOfTimeOrder = false;
  for (let i = 1; i < timedInManualOrder.length; i += 1) {
    if (timedInManualOrder[i].startMins < timedInManualOrder[i - 1].startMins) {
      isOutOfTimeOrder = true;
      break;
    }
  }
  const sortedIds = [...parsed]
    .sort((a, b) => {
      if (a.anchor !== b.anchor) return a.anchor - b.anchor;
      const aTimed = a.startMins !== null ? 0 : 1;
      const bTimed = b.startMins !== null ? 0 : 1;
      if (aTimed !== bTimed) return aTimed - bTimed;
      return a.origIdx - b.origIdx;
    })
    .map((p) => p.item.id);

  // 2. Same-day overlaps (including earlier spanning events) & tight gaps (evaluated chronologically)
  const chronoTimed = [...timedInManualOrder].sort((a, b) => a.startMins - b.startMins || a.origIdx - b.origIdx);
  let maxEndEntry = chronoTimed.length && chronoTimed[0].endMins !== null ? chronoTimed[0] : null;
  for (let i = 1; i < chronoTimed.length; i += 1) {
    const prev = chronoTimed[i - 1];
    const cur = chronoTimed[i];
    const distKm = haversineKm(prev.item.lat, prev.item.lng, cur.item.lat, cur.item.lng);
    const distSuffix = distKm !== null && distKm >= 0.4 ? ` · ${formatDistanceKm(distKm)} apart` : "";

    let hasOverlap = false;
    if (cur.startMins === prev.startMins) {
      addWarning(cur.item.id, "danger", `Overlaps "${prev.item.title}" (same start time)`);
      hasOverlap = true;
    } else if (prev.endMins !== null && cur.startMins < prev.endMins) {
      const overlap = prev.endMins - cur.startMins;
      addWarning(cur.item.id, "danger", `Overlaps "${prev.item.title}" by ${formatShortDuration(overlap)}`);
      hasOverlap = true;
    }
    if (maxEndEntry && maxEndEntry !== prev && cur.startMins < maxEndEntry.endMins) {
      const spanOverlap = maxEndEntry.endMins - cur.startMins;
      addWarning(cur.item.id, "danger", `Overlaps "${maxEndEntry.item.title}" by ${formatShortDuration(spanOverlap)}`);
      hasOverlap = true;
    }

    if (!hasOverlap) {
      if (prev.endMins !== null) {
        const gap = cur.startMins - prev.endMins;
        if (gap >= 0 && gap <= 25) {
          addWarning(cur.item.id, "warm", `${formatShortDuration(gap)} gap after "${prev.item.title}"${distSuffix}`);
        } else if (gap > 25 && gap <= 60 && distKm !== null && distKm >= 4) {
          addWarning(cur.item.id, "warm", `${formatShortDuration(gap)} gap${distSuffix}`);
        }
      } else {
        const delta = cur.startMins - prev.startMins;
        if (delta > 0 && delta <= 25) {
          addWarning(cur.item.id, "warm", `${formatShortDuration(delta)} after "${prev.item.title}"${distSuffix}`);
        } else if (delta > 25 && delta <= 45 && distKm !== null && distKm >= 4) {
          addWarning(cur.item.id, "warm", `${formatShortDuration(delta)} after "${prev.item.title}"${distSuffix}`);
        }
      }
    }

    if (cur.endMins !== null && (!maxEndEntry || cur.endMins > maxEndEntry.endMins)) {
      maxEndEntry = cur;
    }
  }

  // 3. Flight / transit time conflicts
  for (const tr of day?.transit || []) {
    const det = tr.details || {};
    const depMins = parseTimeMinutes(det.depart_time);
    if (depMins === null) continue;
    const arrMinsRaw = parseTimeMinutes(det.arrive_time);
    const arrOffset = parseNextDayOffset(det.arrive_time);
    const flDate = String(det.date || det.depart_date || "").trim();
    const isArrivalDay = Boolean(flDate && day?.day_date && flDate < day.day_date && arrOffset > 0);
    let trStart = depMins;
    let trEnd = depMins + 120;
    if (isArrivalDay) {
      // Overnight transit departed an earlier day and arrives on this day (00:00 -> arrive_time)
      trStart = 0;
      trEnd = arrMinsRaw !== null ? arrMinsRaw : 0;
    } else if (arrOffset > 0) {
      trEnd = 1440;
    } else if (arrMinsRaw !== null) {
      trEnd = arrMinsRaw > depMins ? arrMinsRaw : 1440;
    }
    if (trEnd <= trStart) continue;
    const mode = String(det.mode || "flight").toLowerCase();
    const trTimeLabel = det.arrive_time ? `${det.depart_time}→${det.arrive_time}` : det.depart_time;

    for (const entry of chronoTimed) {
      const itStart = entry.startMins;
      const itEnd = entry.endMins !== null ? entry.endMins : itStart + 60;
      if (itStart < trEnd && itEnd > trStart) {
        addWarning(entry.item.id, "danger", `Conflicts with ${tr.title} (${trTimeLabel})`);
      } else if (!isArrivalDay && mode === "flight" && itEnd <= trStart && (trStart - itEnd) < 60) {
        const beforeGap = trStart - itEnd;
        addWarning(entry.item.id, "warm", `Ends ${formatShortDuration(beforeGap)} before ${tr.title} (${det.depart_time})`);
      }
    }
  }

  return {
    warningsByItemId,
    conflictCount,
    gapCount,
    isOutOfTimeOrder,
    sortedIds,
  };
}

function matchesScheduleFilter(item, filter) {
  if (!filter || filter === "all") return true;
  if (filter === "to_book") return item.booking_status === "to_book";
  if (filter === "booked") return item.booking_status === "booked";
  if (filter === "food") return ["food", "coffee", "nightlife"].includes(item.category);
  if (filter === "sight") return ["sight", "experience", "day_trip"].includes(item.category);
  return true;
}

const MONTH_NAME_MAP = {
  jan: 1, january: 1, feb: 2, february: 2, mar: 3, march: 3, apr: 4, april: 4,
  may: 5, jun: 6, june: 6, jul: 7, july: 7, aug: 8, august: 8,
  sep: 9, sept: 9, september: 9, oct: 10, october: 10, nov: 11, november: 11, dec: 12, december: 12,
};

const WEEKDAY_MAP = {
  sun: "Sun", sunday: "Sun",
  mon: "Mon", monday: "Mon",
  tue: "Tue", tues: "Tue", tuesday: "Tue",
  wed: "Wed", wednesday: "Wed",
  thu: "Thu", thur: "Thu", thurs: "Thu", thursday: "Thu",
  fri: "Fri", friday: "Fri",
  sat: "Sat", saturday: "Sat",
};

function to24h(hourRaw, minRaw, merRaw) {
  let hh = Number(hourRaw);
  const mm = Number(minRaw || 0);
  if (!Number.isFinite(hh) || !Number.isFinite(mm) || mm < 0 || mm > 59) return "";
  if (merRaw) {
    const mer = merRaw.toLowerCase().replace(/\./g, "");
    if (hh < 1 || hh > 12) return "";
    if (mer === "pm" && hh !== 12) hh += 12;
    else if (mer === "am" && hh === 12) hh = 0;
  } else if (hh < 0 || hh > 23) {
    return "";
  }
  return `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
}

export function parseScheduleQuickAdd(rawText, days = []) {
  const input = String(rawText || "").trim();
  if (!input) return null;

  let work = input;
  let day_date = "";
  let day_index = null;
  let leg_id = "";
  let start_time = "";
  let end_time = "";
  let time_slot = "anytime";
  let booking_status = "idea";
  let explicitStatus = false;
  let confirmation_code = "";
  let estimated_cost = null;
  let currency = "USD";
  let category = "";
  let explicitUnscheduled = false;

  const take = (re, fn) => {
    const m = work.match(re);
    if (!m) return false;
    const consumed = fn(m);
    if (consumed !== false) {
      work = `${work.slice(0, m.index)} ${work.slice(m.index + m[0].length)}`;
    }
    return consumed !== false;
  };

  // 1. Confirmation code (#ABC123 or conf:ABC123 / ref:ABC123)
  if (
    !take(/(?:^|\s)(?:conf|ref|confirmation)\s*[:#]\s*([A-Za-z0-9_-]{2,24})\b/i, (m) => {
      confirmation_code = m[1].toUpperCase();
    })
  ) {
    take(/(?:^|\s)#([A-Za-z0-9][A-Za-z0-9_-]{1,20})\b/, (m) => {
      confirmation_code = m[1].toUpperCase();
    });
  }

  // 2. Cost & currency ($120, €85.50, £60, ¥4500, 120 USD, CHF 50)
  const symMap = { "$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY" };
  if (
    !take(/(?:^|\s)([$€£¥])\s*(\d[\d,]*(?:\.\d{1,2})?)\b/, (m) => {
      const val = Number(m[2].replace(/,/g, ""));
      if (!Number.isFinite(val)) return false;
      estimated_cost = val;
      currency = symMap[m[1]] || "USD";
    }) &&
    !take(/(?:^|\s)(\d[\d,]*(?:\.\d{1,2})?)\s*(USD|EUR|GBP|JPY|CAD|AUD|CHF|MXN|THB|KRW|SGD|NZD)\b/i, (m) => {
      const val = Number(m[1].replace(/,/g, ""));
      if (!Number.isFinite(val)) return false;
      estimated_cost = val;
      currency = m[2].toUpperCase();
    })
  ) {
    take(/(?:^|\s)(USD|EUR|GBP|JPY|CAD|AUD|CHF|MXN|THB|KRW|SGD|NZD)\s*(\d[\d,]*(?:\.\d{1,2})?)\b/i, (m) => {
      const val = Number(m[2].replace(/,/g, ""));
      if (!Number.isFinite(val)) return false;
      estimated_cost = val;
      currency = m[1].toUpperCase();
    });
  }

  // 3. Booking status
  if (
    !take(/\b(booked|confirmed|reserved)\b/i, () => {
      booking_status = "booked";
      explicitStatus = true;
    }) &&
    !take(/\b(need to book|to[- ]?book|unbooked)\b/i, () => {
      booking_status = "to_book";
      explicitStatus = true;
    })
  ) {
    take(/\b(idea|maybe)\b/i, () => {
      booking_status = "idea";
      explicitStatus = true;
    });
  }
  if (!explicitStatus && confirmation_code) booking_status = "booked";

  // 4. Day / Date / Weekday / Ideas Pool
  const matchDayObj = (d) => {
    if (!d) return;
    day_date = d.day_date || "";
    day_index = d.day_date ? null : d.day_index;
    leg_id = d.leg_id || "";
  };

  if (take(/(?:^|\s)(?:ideas?\s*pool|unscheduled|pool)\b/i, () => { explicitUnscheduled = true; })) {
    day_date = "";
    day_index = null;
  } else if (take(/(?:^|\s)(\d{4}-\d{2}-\d{2})\b/, (m) => {
    const found = (days || []).find((d) => d.day_date === m[1]);
    if (found) matchDayObj(found);
    else day_date = m[1];
  })) {
    // matched ISO date
  } else if (take(/(?:^|\s)(?:day\s*|d)(\d{1,2})\b/i, (m) => {
    const idx = Number(m[1]);
    if (idx < 1) return false;
    const found = (days || []).find((d) => Number(d.day_index) === idx);
    if (found) matchDayObj(found);
    else day_index = idx;
  })) {
    // matched Day N
  } else if (take(/(?:^|\s)(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})\b/i, (m) => {
    const mo = MONTH_NAME_MAP[m[1].toLowerCase()];
    const dd = Number(m[2]);
    if (!mo || dd < 1 || dd > 31) return false;
    const suffix = `-${String(mo).padStart(2, "0")}-${String(dd).padStart(2, "0")}`;
    const found = (days || []).find((d) => d.day_date && d.day_date.endsWith(suffix));
    if (found) {
      matchDayObj(found);
    } else {
      const refYear = (days || []).find((d) => d.day_date)?.day_date?.slice(0, 4) || String(new Date().getFullYear());
      day_date = `${refYear}${suffix}`;
    }
  })) {
    // matched Month Day
  } else {
    take(/(?:^|\s)(mon(?:day)?|tue(?:s|sday)?|wed(?:nesday)?|thu(?:r|rs|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b/i, (m) => {
      const wd = WEEKDAY_MAP[m[1].toLowerCase()];
      const found = (days || []).find((d) => d.day_date && formatPlainDate(d.day_date).startsWith(wd));
      if (!found) return false;
      matchDayObj(found);
    });
  }

  // 5. Time range or single time (7:30pm-9pm, 19:30-21:00, 7:30pm, 19:30)
  if (
    !take(
      /(?:^|\s)(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*[-–]\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b/i,
      (m) => {
        if (!m[2] && !m[3] && !m[5] && !m[6]) return false;
        const mer1 = m[3] || m[6] || "";
        const mer2 = m[6] || m[3] || "";
        const t1 = to24h(m[1], m[2] || "00", mer1);
        const t2 = to24h(m[4], m[5] || "00", mer2);
        if (!t1 || !t2) return false;
        start_time = t1;
        end_time = t2;
      },
    ) &&
    !take(/(?:^|\s)(\d{1,2}):(\d{2})\s*(am|pm)?\b/i, (m) => {
      const t = to24h(m[1], m[2], m[3] || "");
      if (!t) return false;
      start_time = t;
    })
  ) {
    take(/(?:^|\s)(\d{1,2})\s*(am|pm)\b/i, (m) => {
      const t = to24h(m[1], "00", m[2]);
      if (!t) return false;
      start_time = t;
    });
  }

  // 6. Infer category from remaining text (before stripping optional time-slot word)
  const lowerAll = input.toLowerCase();
  if (/\b(coffee|cafe|café|bakery|espresso|matcha|pastry)\b/.test(lowerAll)) {
    category = "coffee";
  } else if (/\b(dinner|lunch|breakfast|brunch|food|restaurant|osteria|trattoria|bistro|ramen|sushi|izakaya|tacos|pizza|tapas|eat|dining)\b/.test(lowerAll)) {
    category = "food";
  } else if (/\b(bar|drinks|cocktail|pub|nightlife|club|wine bar|speakeasy)\b/.test(lowerAll)) {
    category = "nightlife";
  } else if (/\b(train|flight|ferry|bus|taxi|uber|transfer|shinkansen|metro|transit|airport|stay|hotel|check[- ]?in|check[- ]?out)\b/.test(lowerAll)) {
    category = "transit";
  } else if (/\b(day[- ]?trip|excursion)\b/.test(lowerAll)) {
    category = "day_trip";
  } else if (/\b(shop|shopping|market|boutique|souvenir)\b/.test(lowerAll)) {
    category = "shopping";
  } else if (/\b(activity|tour|show|concert|theater|theatre|opera|cooking class|workshop|experience|spa|onsen|tickets?)\b/.test(lowerAll)) {
    category = "experience";
  } else {
    category = "sight";
  }

  // 7. Time slot keyword (consume bare morning/afternoon/evening only if other title words remain)
  const slotMatch = work.match(/\b(morning|afternoon|evening|dinner)\b/i);
  if (slotMatch) {
    time_slot = slotMatch[1].toLowerCase();
    if (time_slot !== "dinner") {
      const stripped = `${work.slice(0, slotMatch.index)} ${work.slice(slotMatch.index + slotMatch[0].length)}`.trim();
      if (stripped.length >= 2) work = stripped;
    }
  }
  if (time_slot === "anytime" && start_time) {
    const hr = Number(start_time.split(":")[0]);
    if (hr < 12) time_slot = "morning";
    else if (hr < 17) time_slot = "afternoon";
    else time_slot = category === "food" ? "dinner" : "evening";
  }

  // 8. Clean up title & extract venue after "at <Location>"
  let title = work
    .replace(/\s+/g, " ")
    .replace(/^[\s,.;:–-]+|[\s,.;:–-]+$/g, "")
    .replace(/^(?:at|in|on)\s+/i, "")
    .trim();

  if (!title) title = input;
  if (title) title = title.charAt(0).toUpperCase() + title.slice(1);

  let location_name = "";
  const atMatch = title.match(/\bat\s+([^,;]+)$/i);
  if (atMatch && atMatch[1].trim().length >= 2) {
    location_name = atMatch[1].trim();
  }

  return {
    title: title.slice(0, 140),
    day_date: explicitUnscheduled ? "" : day_date,
    day_index: explicitUnscheduled ? null : day_index,
    leg_id: explicitUnscheduled ? "" : leg_id,
    start_time,
    end_time,
    time_slot,
    category,
    booking_status,
    location_name: location_name.slice(0, 120),
    confirmation_code: confirmation_code.slice(0, 80),
    estimated_cost,
    currency,
  };
}

let activeScheduleDrag = null;

function dayTargetKey(day) {
  return day.day_date ? `date:${day.day_date}:${day.leg_id || ""}` : `idx:${day.day_index}:${day.leg_id || ""}`;
}

function clearScheduleDropIndicators(root) {
  if (!root) return;
  for (const node of root.querySelectorAll(".drop-before, .drop-after, .drag-over")) {
    node.classList.remove("drop-before", "drop-after", "drag-over");
  }
}

function renderScheduleItemCard(item, { user, trip, days, callbacks, reorderContext = null, dndContext = null, warnings = [] }) {
  const isAdmin = user?.role === "admin";
  const canDelete = isAdmin || item.created_by_email === user?.email;
  const approvers = item.approvals || [];
  const hasPlaceInfo = Boolean(
    item.address || item.location_name || (typeof item.lat === "number" && typeof item.lng === "number"),
  );
  const gurl = hasPlaceInfo
    ? googleMapsUrl({ name: item.location_name || item.title, address: item.address, lat: item.lat, lng: item.lng })
    : "";

  const isBooked = item.booking_status === "booked";
  const statusClass = isBooked ? "ok" : (item.booking_status === "to_book" ? "warm" : "");
  const timeText = item.start_time
    ? (item.end_time ? `${item.start_time}–${item.end_time}` : item.start_time)
    : formatTimeSlotLabel(item.time_slot || "anytime");

  const askSlot = el("div", { className: "quick-ask-slot" });
  const toggleItemAsk = () => {
    if (askSlot.childElementCount) {
      askSlot.replaceChildren();
      return;
    }
    askSlot.replaceChildren(
      renderQuickAskBox({
        placeholder: "Ask about this item…",
        presets: [
          { label: "Booking tips & timing", prompt: `Give practical tips for "${item.title}"${item.location_name ? ` (${item.location_name})` : ""}: best time of day, whether reservations are needed, and nearby pairings.` },
          { label: "Nearby alternatives", prompt: `Suggest 2–3 strong alternatives to "${item.title}"${item.location_name ? ` near ${item.location_name}` : ""} in case we want to swap it.` },
        ],
        onCancel: () => askSlot.replaceChildren(),
        onAsk: (q) => callbacks.sendQuickPrompt(`Regarding schedule item "${item.title}"${item.day_date ? ` on ${item.day_date}` : ""}: ${q}`),
      }),
    );
  };

  const swapOrder = (dir) => {
    if (!reorderContext) return;
    const { itemIds, index } = reorderContext;
    const target = index + dir;
    if (target < 0 || target >= itemIds.length) return;
    const next = [...itemIds];
    [next[index], next[target]] = [next[target], next[index]];
    callbacks.reorderScheduleItems(next);
  };

  const itemMorePopId = `sched-item-more-${String(item.id || "x").replace(/[^a-zA-Z0-9_-]/g, "_")}`;
  const closeItemPopover = () => {
    const pop = document.getElementById(itemMorePopId);
    if (!pop) return;
    try { pop.hidePopover?.(); } catch { /* ignore */ }
    pop.classList.remove(":popover-open");
  };

  const hasOverflowActions = Boolean(reorderContext || days.length || canDelete);
  const itemMoreBtn = hasOverflowActions
    ? el("button", {
        type: "button",
        className: "btn-icon sched-item-mobile-more",
        popovertarget: itemMorePopId,
        "aria-label": `More actions for ${item.title}`,
        title: "Move, reorder, or remove",
      }, tbIcon("more", "sm"))
    : null;

  let itemMorePopover = null;
  if (hasOverflowActions) {
    const popItems = [];
    if (reorderContext) {
      popItems.push(
        el("button", {
          type: "button",
          className: "sched-popover-item",
          disabled: reorderContext.index === 0,
          onClick: () => {
            closeItemPopover();
            swapOrder(-1);
          },
        }, makeUiIcon("arrow-up"), el("span", { textContent: "Move earlier" })),
        el("button", {
          type: "button",
          className: "sched-popover-item",
          disabled: reorderContext.index === reorderContext.itemIds.length - 1,
          onClick: () => {
            closeItemPopover();
            swapOrder(1);
          },
        }, makeUiIcon("arrow-down"), el("span", { textContent: "Move later" })),
      );
    }
    if (days.length) {
      const popMoveSel = el("select", {
        className: "sched-move-select sched-popover-select",
        "aria-label": `Move ${item.title} to another day`,
        onChange: (ev) => {
          const val = ev.target.value;
          if (!val) return;
          closeItemPopover();
          callbacks.quickMoveScheduleItem(item, val);
        },
      },
        el("option", { value: "", textContent: item.day_date || item.day_index ? "Move to day…" : "Schedule on day…" }),
        el("option", { value: "pool", textContent: "Ideas Pool (unscheduled)" }),
        ...days.map((d) =>
          el("option", {
            value: d.day_date ? `date:${d.day_date}:${d.leg_id || ""}` : `idx:${d.day_index}:${d.leg_id || ""}`,
            textContent: d.day_date
              ? `Day ${d.day_index} · ${formatPlainDate(d.day_date)} (${d.leg_name || ""})`
              : `Day ${d.day_index} (${d.leg_name || ""})`,
          }),
        ),
      );
      popItems.push(
        el("div", { className: "sched-popover-field" },
          el("span", { className: "muted-small", textContent: "Move to day" }),
          popMoveSel,
        ),
      );
    }
    if (canDelete) {
      if (popItems.length) popItems.push(el("div", { className: "sched-popover-divider" }));
      popItems.push(
        el("button", {
          type: "button",
          className: "sched-popover-item sched-popover-danger",
          onClick: () => {
            closeItemPopover();
            callbacks.deleteScheduleItem(item);
          },
        }, makeUiIcon("close"), el("span", { textContent: "Remove item" })),
      );
    }
    itemMorePopover = el("div", {
      id: itemMorePopId,
      className: "suite-popover sched-item-more-popover",
      popover: "auto",
      "aria-label": `Actions for ${item.title}`,
    }, ...popItems);

    if (!Object.hasOwn(HTMLElement.prototype, "popover") && itemMoreBtn) {
      itemMoreBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        itemMorePopover.classList.toggle(":popover-open");
      });
    }
  }

  const editLabel = item.day_date || item.day_index !== null ? "Edit" : "Schedule / Book";

  const card = el("article", { className: "sched-item-card", draggable: dndContext ? "true" : null },
    el("div", { className: "sched-item-top" },
      el("div", { className: "sched-item-head" },
        el("div", { className: "meta-row sched-item-badges", style: "align-items:center" },
          dndContext ? el("span", { className: "drag-handle", "aria-hidden": "true", title: "Drag to reorder or move to another day", textContent: "⠿" }) : null,
          el("span", { className: "tag-chip num", textContent: timeText }),
          el("span", { className: `tag-chip ${statusClass}`, textContent: formatBookingStatusLabel(item.booking_status) }),
          item.confirmation_code
            ? makeCopyTagButton({
                value: item.confirmation_code,
                display: `Conf: ${item.confirmation_code}`,
                ariaLabel: `Copy confirmation code ${item.confirmation_code}`,
                toastLabel: "confirmation code",
                callbacks,
              })
            : null,
          item.estimated_cost ? el("span", { className: "tag-chip num", textContent: formatMoney(item.estimated_cost, item.currency) }) : null,
        ),
        el("strong", { className: "sched-item-title", textContent: item.title }),
      ),
      el("div", { className: "option-actions sched-item-controls" },
        reorderContext
          ? el("div", { className: "sched-item-reorder-btns" },
              el("button", {
                type: "button",
                className: "order-btn",
                title: "Move item up",
                "aria-label": `Move ${item.title} up`,
                disabled: reorderContext.index === 0,
                onClick: () => swapOrder(-1),
              }, makeUiIcon("arrow-up")),
              el("button", {
                type: "button",
                className: "order-btn",
                title: "Move item down",
                "aria-label": `Move ${item.title} down`,
                disabled: reorderContext.index === reorderContext.itemIds.length - 1,
                onClick: () => swapOrder(1),
              }, makeUiIcon("arrow-down")),
            )
          : null,
        !isBooked
          ? el("div", { className: "sched-item-vote-slot" },
              renderVoteControls({
                approvals: approvers,
                currentUser: user,
                compact: true,
                onVote: (v) => callbacks.toggleScheduleApproval(item.id, v),
              }),
            )
          : null,
        el("div", { className: `sched-item-action-bar${hasOverflowActions ? "" : " no-more"}` },
          el("button", {
            type: "button",
            className: "btn btn-ai btn-sm",
            onClick: toggleItemAsk,
          }, makeRobotIcon(), el("span", { textContent: "Ask AI" })),
          el("button", {
            type: "button",
            className: "btn btn-sm",
            "aria-label": `${editLabel} ${item.title}`,
            onClick: () => callbacks.openScheduleDialog(item),
          }, tbIcon("edit", "sm"), el("span", { textContent: editLabel })),
          canDelete
            ? el("button", {
                type: "button",
                className: "btn-icon btn-icon-danger sched-item-desktop-del",
                title: "Remove item",
                "aria-label": `Remove ${item.title}`,
                onClick: () => callbacks.deleteScheduleItem(item),
              }, makeUiIcon("close"))
            : null,
          itemMoreBtn,
          itemMorePopover,
        ),
      ),
    ),
    askSlot,
  );

  if (warnings.length) {
    card.append(
      el("div", { className: "sched-warnings-row" },
        ...warnings.map((w) =>
          el("span", { className: `sched-warning-chip ${w.tone}` }, tbIcon("alert", "sm"), el("span", { textContent: w.text })),
        ),
      ),
    );
  }

  if (item.location_name || item.address) {
    const addrToCopy = item.address || item.location_name;
    const displayAddr = [item.location_name, item.address].filter(Boolean).join(" · ");
    card.append(makeCopyAddressButton({ value: addrToCopy, display: displayAddr, label: "address", callbacks }));
  }
  if (item.notes) {
    card.append(el("div", { className: "muted-small sched-item-notes", textContent: item.notes }));
  }

  const linkRow = el("div", { className: "meta-row sched-item-links" });
  if (gurl) linkRow.append(el("a", { className: "tag-chip", href: gurl, target: "_blank", rel: "noopener noreferrer" }, el("span", { textContent: "Google Maps" }), makeUiIcon("arrow-up-right")));
  if (item.booking_url) linkRow.append(el("a", { className: "tag-chip", href: item.booking_url, target: "_blank", rel: "noopener noreferrer" }, el("span", { textContent: "Booking" }), makeUiIcon("arrow-up-right")));
  if (item.attachment_filename) {
    linkRow.append(
      el("a", {
        className: "tag-chip",
        href: `/api/trips/${encodeURIComponent(trip.id)}/uploads/${encodeURIComponent(item.attachment_filename)}`,
        target: "_blank",
      }, tbIcon("download", "sm"), el("span", { textContent: item.attachment_filename })),
    );
  }
  // Quick Move-to-Day dropdown (desktop inline; on mobile it lives in the overflow menu)
  if (days.length) {
    const moveSel = el("select", {
      className: "sched-move-select desktop-only",
      "aria-label": "Move to day",
      onChange: (ev) => {
        const val = ev.target.value;
        if (!val) return;
        callbacks.quickMoveScheduleItem(item, val);
      },
    },
      el("option", { value: "", textContent: item.day_date || item.day_index ? "Move to…" : "Schedule on day…" }),
      el("option", { value: "pool", textContent: "Ideas Pool (unscheduled)" }),
      ...days.map((d) =>
        el("option", {
          value: d.day_date ? `date:${d.day_date}:${d.leg_id || ""}` : `idx:${d.day_index}:${d.leg_id || ""}`,
          textContent: d.day_date
            ? `Day ${d.day_index} · ${formatPlainDate(d.day_date)} (${d.leg_name || ""})`
            : `Day ${d.day_index} (${d.leg_name || ""})`,
        }),
      ),
    );
    linkRow.append(moveSel);
  }
  if (linkRow.childElementCount) card.append(linkRow);

  if (!isBooked && approvers.length) {
    card.append(renderVoteSummary(approvers));
  }

  // Inline compact comments
  const box = el("div", { className: "comments-box" });
  if ((item.comments || []).length) {
    const list = el("div", { className: "comment-list" });
    for (const cm of item.comments || []) {
      const canDelComment = isAdmin || (user && user.email === cm.user_email);
      list.append(
        el("div", { className: "comment-item" },
          el("div", { className: "comment-content" },
            el("span", {
              className: "comment-author",
              style: `color:${authorColor(cm.user_email)}`,
              textContent: cm.user_name || cm.user_email,
            }),
            el("span", { className: "comment-body", textContent: cm.body }),
          ),
          canDelComment
            ? el("button", {
                type: "button",
                className: "btn-chip-close btn-icon-danger",
                title: "Delete comment",
                "aria-label": "Delete comment",
                onClick: () => callbacks.deleteScheduleComment(item.id, cm.id),
              }, makeUiIcon("close", "ui-icon-sm"))
            : null,
        ),
      );
    }
    box.append(list);
  }
    const input = el("input", {
      type: "text",
      placeholder: "Comment...",
      maxlength: 800,
      autocomplete: "off",
      "data-1p-ignore": "true",
      "data-lpignore": "true",
      "data-bwignore": "true",
      "data-form-type": "other",
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.isComposing || event.keyCode === 229)) event.preventDefault();
    });
    box.append(
      el("form", {
        className: "comment-form",
        autocomplete: "off",
        onSubmit: async (ev) => {
          ev.preventDefault();
          const txt = input.value.trim();
          if (!txt) return;
          input.disabled = true;
          try {
            await callbacks.addScheduleComment(item.id, txt);
            input.value = "";
          } finally {
            input.disabled = false;
          }
        },
      },
        input,
        el("button", { type: "submit", className: "btn btn-sm", textContent: "Post" }),
      ),
    );
    card.append(box);

  if (dndContext) {
    const { containerKey, containerItemIds, allowReorder, rootContainer } = dndContext;
    card.addEventListener("dragstart", (ev) => {
      if (ev.target instanceof Element && ev.target.closest("input, textarea, select, button, a")) {
        ev.preventDefault();
        return;
      }
      activeScheduleDrag = { item, sourceKey: containerKey };
      card.classList.add("dragging");
      rootContainer?.classList.add("is-dragging-schedule");
      if (ev.dataTransfer) {
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", item.id);
      }
    });
    card.addEventListener("dragend", () => {
      card.classList.remove("dragging");
      rootContainer?.classList.remove("is-dragging-schedule");
      clearScheduleDropIndicators(rootContainer);
      activeScheduleDrag = null;
    });
    card.addEventListener("dragover", (ev) => {
      if (!activeScheduleDrag || activeScheduleDrag.item.id === item.id) return;
      ev.preventDefault();
      if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
      const rect = card.getBoundingClientRect();
      const before = ev.clientY - rect.top < rect.height / 2;
      card.classList.toggle("drop-before", before);
      card.classList.toggle("drop-after", !before);
    });
    card.addEventListener("dragleave", () => {
      card.classList.remove("drop-before", "drop-after");
    });
    card.addEventListener("drop", (ev) => {
      if (!activeScheduleDrag || activeScheduleDrag.item.id === item.id) return;
      ev.preventDefault();
      ev.stopPropagation();
      const rect = card.getBoundingClientRect();
      const before = ev.clientY - rect.top < rect.height / 2;
      const dragged = activeScheduleDrag;
      clearScheduleDropIndicators(rootContainer);
      rootContainer?.classList.remove("is-dragging-schedule");
      activeScheduleDrag = null;

      const baseIds = containerItemIds.filter((id) => id !== dragged.item.id);
      const targetIdx = baseIds.indexOf(item.id);
      const insertAt = targetIdx >= 0 ? (before ? targetIdx : targetIdx + 1) : baseIds.length;
      baseIds.splice(insertAt, 0, dragged.item.id);

      if (dragged.sourceKey === containerKey) {
        if (allowReorder && baseIds.join(",") !== containerItemIds.join(",")) {
          callbacks.reorderScheduleItems(baseIds);
        }
      } else {
        callbacks.moveScheduleItemToDay(dragged.item, containerKey, allowReorder ? baseIds : null);
      }
    });
  }

  return card;
}

let _cleanupSchedPopoverListeners = null;
let _cleanupSpreadSnapObserver = null;

function renderScheduleSpread(
  container,
  { days, ideasPool, scheduleFilter, spreadSelectedItemId, spreadActiveSnapDay, callbacks },
) {
  if (!days.length) {
    container.append(
      el("section", { className: "option-card" },
        el("strong", { textContent: "No trip days set up yet" }),
        el("p", { className: "muted-small", textContent: "Add a stop or lock a Stage 1 route to build your day spread." }),
      ),
    );
    return;
  }

  // Assign deterministic city-chapter colors from shared WCAG AA series palette
  const chapterColorByKey = new Map();
  let chapterIdx = 0;
  const colorForDay = (day) => {
    const key = String(day.arrival_leg_id || day.leg_id || day.arrival_leg_name || day.leg_name || "flex").toLowerCase();
    if (!chapterColorByKey.has(key)) {
      chapterColorByKey.set(key, SPREAD_CHAPTER_SERIES[chapterIdx % SPREAD_CHAPTER_SERIES.length]);
      chapterIdx += 1;
    }
    return chapterColorByKey.get(key);
  };

  // Resolve active selected item for touch-friendly Quick-Move Bar
  const allDaysItems = days.flatMap((d) => (d.items || []).map((it) => ({ item: it, day: d })));
  const selectedFromDays = allDaysItems.find((x) => x.item.id === spreadSelectedItemId);
  const selectedFromPool = ideasPool.find((it) => it.id === spreadSelectedItemId);
  const selectedItem = selectedFromDays?.item || selectedFromPool || null;
  const selectedDayTargetKey = selectedFromDays ? dayTargetKey(selectedFromDays.day) : (selectedFromPool ? "pool" : "");
  const selectedCurrentSlot = selectedItem ? classifySpreadSlot(selectedItem) : "";

  const firstDayKey = `d-${days[0].day_index}`;
  let activeSnapKey = days.some((d) => `d-${d.day_index}` === spreadActiveSnapDay)
    ? spreadActiveSnapDay
    : firstDayKey;

  // Compact Legend
  container.append(
    el("div", { className: "spread-legend-row" },
      el("span", { className: "muted-small", textContent: "Drag slips between days or tap any slip to rebalance." }),
      el("div", { className: "spread-legend-badges" },
        el("span", { className: "tb-badge pill-ok" }, el("span", { className: "badge-dot", "aria-hidden": "true" }), el("span", { textContent: "Booked" })),
        el("span", { className: "tb-badge pill-warn" }, el("span", { className: "badge-dot", "aria-hidden": "true" }), el("span", { textContent: "To Book" })),
        el("span", { className: "tb-badge" }, el("span", { className: "badge-dot", "aria-hidden": "true" }), el("span", { textContent: "Idea" })),
      ),
    ),
  );

  // Mobile Day Scrubber (48px pills with stop counts; switches active single-day card on mobile)
  const scrubberNav = el("nav", { className: "spread-deck-scrubber", "aria-label": "Jump to day card" });
  const scrubberButtons = new Map();
  const spreadCards = new Map();
  const syncScrubber = (dayKey) => {
    activeSnapKey = dayKey;
    callbacks.setSpreadActiveSnapDay?.(dayKey);
    for (const [k, btn] of scrubberButtons.entries()) {
      if (k === dayKey) btn.setAttribute("aria-current", "location");
      else btn.removeAttribute("aria-current");
    }
    for (const [k, cardNode] of spreadCards.entries()) {
      cardNode.classList.toggle("is-mobile-active", k === dayKey);
    }
  };

  for (const d of days) {
    const dk = `d-${d.day_index}`;
    const shortDate = d.day_date ? formatPlainDate(d.day_date).replace(/^[A-Za-z]+,\s*/, "") : "";
    const stopCount = (d.items || []).filter((it) => matchesScheduleFilter(it, scheduleFilter)).length;
    const stopLabel = stopCount ? `${stopCount} stop${stopCount === 1 ? "" : "s"}` : "Open";
    const pill = el("button", {
      type: "button",
      className: "tb-chip num spread-scrubber-pill",
      "data-day-key": dk,
      "aria-current": activeSnapKey === dk ? "location" : null,
      onClick: () => {
        syncScrubber(dk);
        const cardEl = document.getElementById(`spread-day-${d.day_index}`);
        if (cardEl && window.innerWidth > 820) {
          scrollIntoViewSafe(cardEl, { behavior: "smooth", inline: "start", block: "nearest" });
        }
      },
    },
      el("strong", { className: "spread-scrubber-day num", textContent: shortDate ? `D${d.day_index} · ${shortDate}` : `D${d.day_index}` }),
      el("span", { className: "spread-scrubber-count", textContent: stopLabel }),
    );
    scrubberButtons.set(dk, pill);
    scrubberNav.append(pill);
  }
  container.append(scrubberNav);

  const gridWrap = el("div", { className: "spread-grid-wrap" });
  const grid = el("div", {
    className: "spread-grid",
    role: "region",
    "aria-label": "Day index cards",
    tabindex: "0",
  });

  for (const day of days) {
    const dk = `d-${day.day_index}`;
    const targetKey = dayTargetKey(day);
    const chapterColor = colorForDay(day);
    const analysis = analyzeDaySchedule(day);
    const pace = computeDayPace(day, analysis);
    const shortDate = day.day_date ? formatPlainDate(day.day_date).replace(/^[A-Za-z]+,\s*/, "") : "";
    const cityLabel = day.arrival_leg_name
      ? `${day.leg_name} → ${day.arrival_leg_name}`
      : (day.leg_name || "Flexible");

    const anchorParts = [];
    if (day.stays?.length) anchorParts.push(day.stays[0].title);
    if (day.transit?.length) {
      const tr = day.transit[0];
      const det = tr.details || {};
      anchorParts.push(det.depart_time ? `${tr.title} ${det.depart_time}` : tr.title);
    }
    const anchorLine = anchorParts.join(" · ") || "No stay locked";

    const card = el("article", {
      id: `spread-day-${day.day_index}`,
      className: `spread-index-card${activeSnapKey === dk ? " is-mobile-active" : ""}`,
      "data-day-key": dk,
      tabindex: "-1",
      style: `--spread-leg-color:${chapterColor}`,
    });
    spreadCards.set(dk, card);

    card.addEventListener("dragover", (ev) => {
      if (!activeScheduleDrag) return;
      ev.preventDefault();
      if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
      card.classList.add("drag-over");
    });
    card.addEventListener("dragleave", (ev) => {
      if (ev.relatedTarget instanceof Node && card.contains(ev.relatedTarget)) return;
      card.classList.remove("drag-over");
    });
    card.addEventListener("drop", (ev) => {
      if (!activeScheduleDrag) return;
      ev.preventDefault();
      const dragged = activeScheduleDrag;
      clearScheduleDropIndicators(container);
      container.classList.remove("is-dragging-schedule");
      activeScheduleDrag = null;
      if (dragged.sourceKey !== targetKey) {
        callbacks.moveScheduleItemToDay(dragged.item, targetKey, null);
      }
    });

    const paceCls = pace.tone === "ok"
      ? "tb-badge pill-ok num"
      : (pace.tone === "warm"
          ? "tb-badge pill-warn num"
          : (pace.tone === "danger" ? "tb-badge pill-danger num" : "tb-badge num"));

    card.append(
      el("div", { className: "spread-card-head" },
        el("div", { className: "spread-card-head-top" },
          el("span", { className: "spread-day-code num", textContent: shortDate ? `D${day.day_index} · ${shortDate}` : `Day ${day.day_index}` }),
          el("span", { className: paceCls },
            pace.key === "conflict" ? tbIcon("alert", "sm") : null,
            el("span", { textContent: pace.label }),
          ),
        ),
        el("div", { className: "spread-day-city", textContent: cityLabel }),
        el("div", { className: "spread-stay-line", title: anchorLine, textContent: anchorLine }),
      ),
    );

    const visibleItems = (day.items || []).filter((it) => matchesScheduleFilter(it, scheduleFilter));
    const slotList = el("div", { className: "spread-slot-list" });

    for (const slot of SPREAD_SLOTS) {
      const band = el("div", { className: "spread-slot-band", "data-slot": slot.key });
      band.addEventListener("dragover", (ev) => {
        if (!activeScheduleDrag) return;
        ev.preventDefault();
        if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
        band.classList.add("drag-over");
      });
      band.addEventListener("dragleave", (ev) => {
        if (ev.relatedTarget instanceof Node && band.contains(ev.relatedTarget)) return;
        band.classList.remove("drag-over");
      });
      band.addEventListener("drop", (ev) => {
        if (!activeScheduleDrag) return;
        ev.preventDefault();
        ev.stopPropagation();
        const dragged = activeScheduleDrag;
        clearScheduleDropIndicators(container);
        container.classList.remove("is-dragging-schedule");
        activeScheduleDrag = null;
        const curSlot = classifySpreadSlot(dragged.item);
        if (dragged.sourceKey === targetKey && curSlot === slot.key) return;
        callbacks.moveScheduleItemToDay(dragged.item, targetKey, null, { timeSlot: slot.key });
      });

      band.append(
        el("div", { className: "spread-slot-head" },
          el("span", { className: "spread-slot-label", textContent: slot.label }),
          el("button", {
            type: "button",
            className: "spread-slot-add-btn",
            title: `Add stop to Day ${day.day_index} ${slot.label}`,
            "aria-label": `Add stop to Day ${day.day_index} ${slot.label}`,
            onClick: () => callbacks.openScheduleDialog({
              day_date: day.day_date,
              day_index: day.day_index,
              leg_id: day.leg_id,
              time_slot: slot.key,
            }),
          }, tbIcon("plus", "sm")),
        ),
      );

      const slotItems = visibleItems.filter((it) => classifySpreadSlot(it) === slot.key);
      if (!slotItems.length) {
        band.append(el("div", { className: "spread-open-hint", textContent: "Open" }));
      } else {
        for (const it of slotItems) {
          const isSelected = selectedItem?.id === it.id;
          const itemWarnings = analysis.warningsByItemId.get(it.id) || [];
          const hasDangerWarn = itemWarnings.some((w) => w.tone === "danger");
          const timeText = it.start_time
            ? (it.end_time ? `${it.start_time}–${it.end_time}` : it.start_time)
            : slot.label;
          const statusKey = it.booking_status === "booked"
            ? "booked"
            : (it.booking_status === "to_book" ? "to_book" : "idea");

          const slip = el("button", {
            type: "button",
            className: `spread-slip status-${statusKey}${isSelected ? " is-selected" : ""}${hasDangerWarn ? " has-conflict" : ""}`,
            draggable: "true",
            "aria-pressed": String(isSelected),
            title: itemWarnings.length
              ? `${it.title} — ${itemWarnings.map((w) => w.text).join("; ")}`
              : `${it.title} (${timeText})`,
            onClick: () => callbacks.setSpreadSelectedItem?.(it.id),
          },
            el("span", { className: `spread-status-dot ${statusKey}`, "aria-hidden": "true" }),
            el("span", { className: "spread-slip-body" },
              el("span", { className: "spread-slip-title", textContent: it.title }),
              el("span", { className: "spread-slip-time num", textContent: timeText }),
            ),
            itemWarnings.length
              ? el("span", { className: `spread-slip-warn ${hasDangerWarn ? "danger" : "warm"}`, "aria-hidden": "true" }, tbIcon("alert", "sm"))
              : null,
            el("span", { className: "spread-slip-more", "aria-hidden": "true" }, tbIcon("more", "sm")),
          );

          slip.addEventListener("dragstart", (ev) => {
            activeScheduleDrag = { item: it, sourceKey: targetKey };
            slip.classList.add("dragging");
            container.classList.add("is-dragging-schedule");
            if (ev.dataTransfer) {
              ev.dataTransfer.effectAllowed = "move";
              ev.dataTransfer.setData("text/plain", it.id);
            }
          });
          slip.addEventListener("dragend", () => {
            slip.classList.remove("dragging");
            container.classList.remove("is-dragging-schedule");
            clearScheduleDropIndicators(container);
            activeScheduleDrag = null;
          });

          band.append(slip);
        }
      }
      slotList.append(band);
    }

    card.append(slotList);
    grid.append(card);
  }

  gridWrap.append(grid);
  container.append(gridWrap);

  // Sync mobile scroll-snap deck with scrubber pills (scrollsnapchange + IntersectionObserver fallback)
  if ("onscrollsnapchange" in HTMLElement.prototype) {
    const onSnap = (ev) => {
      const target = /** @type {HTMLElement | null} */ (ev.snapTargetInline || null);
      const dk = target?.dataset?.dayKey;
      if (dk && dk !== activeSnapKey) syncScrubber(dk);
    };
    grid.addEventListener("scrollsnapchange", onSnap);
    _cleanupSpreadSnapObserver = () => grid.removeEventListener("scrollsnapchange", onSnap);
  } else if (typeof IntersectionObserver !== "undefined") {
    const io = new IntersectionObserver(
      (entries) => {
        const best = entries
          .filter((e) => e.isIntersecting)
          .sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
        const dk = /** @type {HTMLElement | undefined} */ (best?.target)?.dataset?.dayKey;
        if (dk && dk !== activeSnapKey) syncScrubber(dk);
      },
      { root: grid, threshold: [0.6] },
    );
    for (const c of grid.querySelectorAll(".spread-index-card")) io.observe(c);
    _cleanupSpreadSnapObserver = () => io.disconnect();
  }

  // Touch-Friendly Quick-Move Action Bar (coarse-pointer fallback alongside drag-and-drop)
  if (selectedItem) {
    const dayBtns = days.map((d) => {
      const tk = dayTargetKey(d);
      const isCurrentDay = tk === selectedDayTargetKey;
      const cityShort = (d.arrival_leg_name || d.leg_name || "").split(" → ")[0];
      return el("button", {
        type: "button",
        className: `btn btn-sm num${isCurrentDay ? " btn-primary" : ""}`,
        "aria-pressed": String(isCurrentDay),
        textContent: cityShort ? `D${d.day_index} · ${cityShort}` : `D${d.day_index}`,
        onClick: () => callbacks.quickMoveScheduleItem(selectedItem, tk, { timeSlot: selectedCurrentSlot }),
      });
    });

    if (selectedDayTargetKey !== "pool") {
      dayBtns.push(
        el("button", {
          type: "button",
          className: "btn btn-sm",
          textContent: "Ideas Pool",
          onClick: () => callbacks.quickMoveScheduleItem(selectedItem, "pool"),
        }),
      );
    }

    const slotBtns = SPREAD_SLOTS.map((slot) => {
      const isCurrentSlot = selectedCurrentSlot === slot.key;
      return el("button", {
        type: "button",
        className: "tb-chip spread-slot-move-chip",
        "aria-pressed": String(isCurrentSlot),
        textContent: slot.label,
        onClick: () => {
          const targetDay = selectedDayTargetKey === "pool" ? dayTargetKey(days[0]) : selectedDayTargetKey;
          callbacks.quickMoveScheduleItem(selectedItem, targetDay, { timeSlot: slot.key });
        },
      });
    });

    const moveBarEl = el("section", { className: "spread-move-bar", role: "region", "aria-label": "Quick move activity" },
      el("div", { className: "spread-move-bar-head" },
        el("strong", { className: "spread-move-bar-title", textContent: `Move "${selectedItem.title}"` }),
        el("div", { className: "spread-move-bar-utils" },
          el("button", {
            type: "button",
            className: "btn btn-sm",
            onClick: () => callbacks.openScheduleDialog(selectedItem),
          }, tbIcon("edit", "sm"), el("span", { textContent: "Edit" })),
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm",
            textContent: "Done",
            onClick: () => callbacks.setSpreadSelectedItem?.(""),
          }),
        ),
      ),
      el("div", { className: "spread-move-bar-row" },
        el("span", { className: "spread-move-label", textContent: "Day:" }),
        el("div", { className: "spread-move-actions" }, ...dayBtns),
      ),
      el("div", { className: "spread-move-bar-row" },
        el("span", { className: "spread-move-label", textContent: "Band:" }),
        el("div", { className: "spread-move-actions" }, ...slotBtns),
      ),
    );
    container.append(moveBarEl);
    requestAnimationFrame(() => {
      if (moveBarEl.isConnected) {
        scrollIntoViewSafe(moveBarEl, { behavior: "smooth", block: "nearest" });
      }
    });
  }

  // Pinned Ideas Pool Drop Tray beneath the Day Spread
  const filteredPool = (ideasPool || []).filter((it) => matchesScheduleFilter(it, scheduleFilter));
  const poolTray = el("section", { className: "spread-pool-tray", "aria-label": "Unscheduled ideas pool" },
    el("div", { className: "spread-pool-head" },
      el("span", { textContent: "Ideas Pool — Drag onto a day or tap to place" }),
      el("span", { className: "num", textContent: `${filteredPool.length} unscheduled` }),
    ),
  );
  poolTray.addEventListener("dragover", (ev) => {
    if (!activeScheduleDrag || activeScheduleDrag.sourceKey === "pool") return;
    ev.preventDefault();
    if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
    poolTray.classList.add("drag-over");
  });
  poolTray.addEventListener("dragleave", (ev) => {
    if (ev.relatedTarget instanceof Node && poolTray.contains(ev.relatedTarget)) return;
    poolTray.classList.remove("drag-over");
  });
  poolTray.addEventListener("drop", (ev) => {
    if (!activeScheduleDrag || activeScheduleDrag.sourceKey === "pool") return;
    ev.preventDefault();
    const dragged = activeScheduleDrag;
    clearScheduleDropIndicators(container);
    container.classList.remove("is-dragging-schedule");
    activeScheduleDrag = null;
    callbacks.moveScheduleItemToDay(dragged.item, "pool", null);
  });

  const poolChips = el("div", { className: "spread-pool-chips" });
  if (!filteredPool.length) {
    poolChips.append(
      el("span", {
        className: "spread-open-hint",
        textContent: ideasPool.length
          ? "No unscheduled ideas match this filter."
          : "All ideas placed — drag any day slip here to unschedule.",
      }),
    );
  } else {
    for (const it of filteredPool) {
      const isSelected = selectedItem?.id === it.id;
      const statusKey = it.booking_status === "booked"
        ? "booked"
        : (it.booking_status === "to_book" ? "to_book" : "idea");
      const chip = el("button", {
        type: "button",
        className: `spread-pool-chip${isSelected ? " is-selected" : ""}`,
        draggable: "true",
        "aria-pressed": String(isSelected),
        onClick: () => callbacks.setSpreadSelectedItem?.(it.id),
      },
        el("span", { className: `spread-status-dot ${statusKey}`, "aria-hidden": "true" }),
        el("span", { textContent: it.title }),
      );
      chip.addEventListener("dragstart", (ev) => {
        activeScheduleDrag = { item: it, sourceKey: "pool" };
        chip.classList.add("dragging");
        container.classList.add("is-dragging-schedule");
        if (ev.dataTransfer) {
          ev.dataTransfer.effectAllowed = "move";
          ev.dataTransfer.setData("text/plain", it.id);
        }
      });
      chip.addEventListener("dragend", () => {
        chip.classList.remove("dragging");
        container.classList.remove("is-dragging-schedule");
        clearScheduleDropIndicators(container);
        activeScheduleDrag = null;
      });
      poolChips.append(chip);
    }
  }
  poolTray.append(poolChips);
  container.append(poolTray);
}

export function renderScheduleStage(container, state, callbacks) {
  if (_cleanupSchedPopoverListeners) {
    _cleanupSchedPopoverListeners();
    _cleanupSchedPopoverListeners = null;
  }
  if (_cleanupSpreadSnapObserver) {
    _cleanupSpreadSnapObserver();
    _cleanupSpreadSnapObserver = null;
  }
  destroyMap();
  container.replaceChildren();

  const {
    user,
    trip,
    legs = [],
    decisions = [],
    scheduleItems = [],
    days = [],
    ideasPool = [],
    costRollup = {},
    artifacts = [],
    scheduleSubTab = "timeline",
    scheduleTimelineLayout = "timeline",
    spreadSelectedItemId = "",
    spreadActiveSnapDay = "",
    scheduleFilter = "all",
    scheduleMobileFiltersOpen = false,
    scheduleMapDay = "all",
    scheduleMapShowStays = true,
    scheduleMapShowIdeas = true,
    checklistHideChecked = false,
    activeArtifactId = "",
    boardSort = "default",
    boardSortDir = "descending",
    boardHideNo = false,
    boardExpandedOptId = "",
  } = state;
  const isAdmin = user?.role === "admin";
  const scheduleArtifacts = artifacts.filter((a) => a.stage === "schedule");
  const scheduledCount = scheduleItems.filter((it) => it.day_date || it.day_index !== null).length;

  container.classList.toggle("is-mobile-tools-open", Boolean(scheduleMobileFiltersOpen));
  container.classList.toggle(
    "is-spread-mode",
    scheduleSubTab === "timeline" && scheduleTimelineLayout === "spread",
  );

  // Header & Actions (compact single-row toolbar + More popover)
  const costLines = [];
  const compactCostChips = [];
  for (const [cur, totals] of Object.entries(costRollup || {})) {
    if (totals.total > 0) {
      costLines.push(
        `Est. ${formatMoney(totals.total, cur)} · Flights ${formatMoney(totals.flights, cur) || 0} · Stays ${formatMoney(totals.accommodations, cur) || 0} · Activities ${formatMoney(totals.activities, cur) || 0}`,
      );
      compactCostChips.push(formatMoney(totals.total, cur));
    }
  }

  const schedMorePopoverId = "sched-more-popover";
  const closeSchedPopover = () => {
    const pop = document.getElementById(schedMorePopoverId);
    if (!pop) return;
    try { pop.hidePopover?.(); } catch { /* ignore */ }
    pop.classList.remove(":popover-open");
  };
  const schedMoreBtn = el("button", {
    id: "sched-more-btn",
    type: "button",
    className: "btn-icon sched-more-btn",
    popovertarget: schedMorePopoverId,
    "aria-label": "More schedule tools",
    title: "Generate board, checklist, or copy itinerary",
  }, tbIcon("more"));
  const schedMorePopover = el("div", {
    id: schedMorePopoverId,
    className: "suite-popover sched-more-popover",
    popover: "auto",
    "aria-label": "Schedule tools",
  },
    el("div", { className: "suite-label", textContent: "Schedule Tools" }),
    el("button", {
      type: "button",
      className: "sched-popover-item btn-ai-item",
      onClick: () => {
        closeSchedPopover();
        callbacks.openGenerateArtifact({ stage: "schedule", templateType: "activity_food_shortlist" });
      },
    }, makeRobotIcon(), el("span", { textContent: "Generate Plan / Shortlist" })),
    el("button", {
      type: "button",
      className: "sched-popover-item",
      onClick: () => {
        closeSchedPopover();
        callbacks.openGenerateArtifact({ stage: "schedule", templateType: "prep_checklist" });
      },
    }, tbIcon("check", "sm"), el("span", { textContent: "Prep & Packing Checklist" })),
    el("div", { className: "sched-popover-divider" }),
    el("button", {
      type: "button",
      className: "sched-popover-item",
      textContent: "Copy Itinerary Digest",
      onClick: (ev) => {
        closeSchedPopover();
        callbacks.copyItinerary?.(ev.currentTarget);
      },
    }),
  );

  const positionSchedPopoverFallback = () => {
    const r = schedMoreBtn.getBoundingClientRect();
    const vv = window.visualViewport;
    const vw = vv ? vv.width : window.innerWidth;
    const vh = vv ? vv.height : window.innerHeight;
    const vLeft = vv ? vv.offsetLeft : 0;
    const vTop = vv ? vv.offsetTop : 0;
    const estH = Math.min(schedMorePopover.offsetHeight || 190, vh - 16);
    const right = Math.max(8, Math.round(vLeft + vw - r.right));
    const belowTop = r.bottom + 6;
    const top = belowTop + estH <= vTop + vh - 8
      ? belowTop
      : Math.max(vTop + 8, r.top - estH - 6);
    schedMorePopover.style.setProperty("--suite-pop-top", `${Math.round(top)}px`);
    schedMorePopover.style.setProperty("--suite-pop-right", `${right}px`);
  };
  const throttledSchedPos = rafThrottle(() => {
    if (!schedMorePopover.isConnected) {
      detachSchedPopoverListeners();
      return;
    }
    if (schedMorePopover.matches(":popover-open") || schedMorePopover.classList.contains(":popover-open")) {
      positionSchedPopoverFallback();
    }
  });
  let schedListenersBound = false;
  const detachSchedPopoverListeners = () => {
    if (!schedListenersBound) return;
    schedListenersBound = false;
    throttledSchedPos.cancel();
    window.removeEventListener("resize", throttledSchedPos);
    window.visualViewport?.removeEventListener("resize", throttledSchedPos);
    window.visualViewport?.removeEventListener("scroll", throttledSchedPos);
    if (_cleanupSchedPopoverListeners === detachSchedPopoverListeners) {
      _cleanupSchedPopoverListeners = null;
    }
  };
  const attachSchedPopoverListeners = () => {
    if (schedListenersBound) return;
    schedListenersBound = true;
    window.addEventListener("resize", throttledSchedPos, { passive: true });
    window.visualViewport?.addEventListener("resize", throttledSchedPos, { passive: true });
    window.visualViewport?.addEventListener("scroll", throttledSchedPos, { passive: true });
    _cleanupSchedPopoverListeners = detachSchedPopoverListeners;
  };
  if (Object.hasOwn(HTMLElement.prototype, "popover")) {
    if (!CSS.supports("position-area: block-end")) {
      schedMorePopover.addEventListener("toggle", (e) => {
        if (e.newState === "open") {
          positionSchedPopoverFallback();
          attachSchedPopoverListeners();
        } else {
          detachSchedPopoverListeners();
        }
      });
    }
  } else {
    schedMoreBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const open = !schedMorePopover.classList.contains(":popover-open");
      schedMorePopover.classList.toggle(":popover-open", open);
      if (open) {
        positionSchedPopoverFallback();
        attachSchedPopoverListeners();
      } else {
        detachSchedPopoverListeners();
      }
    });
  }

  container.append(
    el("section", { className: "stage-header-card schedule-stage-header" },
      el("div", { className: "stage-header-copy" },
        el("h2", {},
          el("span", { textContent: "4. Schedule" }),
          el("span", { className: "sched-header-title-ext", textContent: " & Reservations" }),
        ),
        costLines.length
          ? el("div", { className: "muted-small num sched-header-subtitle", textContent: costLines.join(" · ") })
          : el("div", { className: "muted-small sched-header-subtitle", textContent: "Day-by-day itinerary synced to /plan." }),
      ),
      el("div", { className: "stage-header-actions schedule-primary-actions" },
        compactCostChips.length
          ? el("span", { className: "tag-chip num sched-mobile-cost-chip", textContent: compactCostChips.join(" + ") })
          : null,
        el("button", {
          type: "button",
          className: "btn btn-primary btn-sm",
          onClick: () => callbacks.openScheduleDialog(null),
        }, tbIcon("plus", "sm"), el("span", {}, "Add", el("span", { className: "sched-add-ext", textContent: " Activity" }))),
        el("a", {
          className: "btn btn-sm pocket-plan-cta",
          href: `/plan/${encodeURIComponent(trip.id)}`,
        }, el("span", { textContent: "Pocket /plan" }), makeUiIcon("arrow-up-right")),
        schedMoreBtn,
        schedMorePopover,
      ),
    ),
  );

  // T4: Pre-Trip Action & Readiness Strip
  const timing = getTripTimingStatus({ days, legs });
  const stayLegIds = new Set(decisions.filter((d) => d.stage === "accommodations" && d.leg_id).map((d) => d.leg_id));
  const missingStayLegs = legs.filter((l) => !stayLegIds.has(l.id));
  const toBookDecs = decisions.filter((d) => d.booking_status === "to_book");
  const toBookSched = scheduleItems.filter((it) => it.booking_status === "to_book");
  const totalToBook = toBookDecs.length + toBookSched.length;
  const missingConfDecs = decisions.filter((d) => d.booking_status === "booked" && !(d.confirmation_code || "").trim());
  const missingConfSched = scheduleItems.filter((it) => it.booking_status === "booked" && !(it.confirmation_code || "").trim());
  const totalMissingConf = missingConfDecs.length + missingConfSched.length;

  const prepChecklists = artifacts.filter((a) => a.template_type === "prep_checklist");
  let prepTotal = 0;
  let prepDone = 0;
  let firstIncompleteChecklist = null;
  for (const cl of prepChecklists) {
    let clTotal = 0;
    let clDone = 0;
    for (const grp of cl.data?.groups || []) {
      for (const it of grp.items || []) {
        clTotal += 1;
        if (it.checked) clDone += 1;
      }
    }
    prepTotal += clTotal;
    prepDone += clDone;
    if (!firstIncompleteChecklist && clDone < clTotal) {
      firstIncompleteChecklist = cl;
    }
  }
  if (!firstIncompleteChecklist && prepChecklists.length) {
    firstIncompleteChecklist = prepChecklists[0];
  }

  const mobileAlertCount =
    (missingStayLegs.length > 0 ? 1 : 0)
    + (totalToBook > 0 ? 1 : 0)
    + (totalMissingConf > 0 ? 1 : 0)
    + (scheduleFilter !== "all" ? 1 : 0);

  const readinessStrip = el("nav", { className: "readiness-strip schedule-mobile-collapsible", "aria-label": "Pre-trip readiness summary" });
  if (timing) {
    const tone = timing.mode === "active" ? "accent" : (timing.mode === "upcoming" ? "accent" : "ok");
    const timingIcon = timing.mode === "active" ? "pin" : (timing.mode === "upcoming" ? "info" : "check");
    readinessStrip.append(
      el("button", {
        type: "button",
        className: `readiness-pill num ${tone}`,
        title: timing.longLabel,
        onClick: () => {
          callbacks.setScheduleSubTab("timeline");
          if (timing.todayDay) {
            window.setTimeout(() => {
              const target = document.getElementById(`schedule-day-${timing.todayDay.day_index}`);
              scrollIntoViewSafe(target, { behavior: "smooth", block: "start" });
            }, 30);
          }
        },
      }, tbIcon(timingIcon, "sm"), el("span", { textContent: timing.mode === "active" ? timing.longLabel : timing.label })),
    );
  } else if (legs.length) {
    readinessStrip.append(
      el("button", {
        type: "button",
        className: "readiness-pill warm",
        onClick: () => {
          const disc = container.querySelector(".shift-dates-disclosure");
          if (disc) disc.open = true;
          const inp = container.querySelector('input[aria-label="Set trip start date"]');
          if (inp) focusIfFinePointer(inp);
          else if (isAdmin) callbacks.openLegDialog(legs[0]);
        },
      }, tbIcon("plus", "sm"), el("span", { textContent: "Set Trip Dates" })),
    );
  }

  if (legs.length) {
    readinessStrip.append(
      el("button", {
        type: "button",
        className: `readiness-pill num ${missingStayLegs.length ? "warm" : "ok"}`,
        title: missingStayLegs.length
          ? `Missing stays: ${missingStayLegs.map((l) => l.name).join(", ")}`
          : "All trip stops have a locked stay",
        onClick: () => callbacks.goToStage?.("accommodations"),
      },
        tbIcon(missingStayLegs.length ? "alert" : "bookmark", "sm"),
        el("span", {
          textContent: missingStayLegs.length
            ? `${missingStayLegs.length} Stop${missingStayLegs.length === 1 ? "" : "s"} Missing Stay`
            : `Stays Locked (${legs.length}/${legs.length})`,
        }),
      ),
    );
  }

  readinessStrip.append(
    el("button", {
      type: "button",
      className: `readiness-pill num ${totalToBook ? "warm" : "ok"}`,
      title: totalToBook
        ? `${toBookDecs.length} decision(s) + ${toBookSched.length} schedule item(s) marked to book`
        : "Nothing marked To Book",
      onClick: () => {
        if (toBookSched.length > 0) {
          const anyOnTimeline = toBookSched.some((it) => it.day_date || it.day_index !== null);
          callbacks.setScheduleSubTab(anyOnTimeline ? "timeline" : "ideas");
          callbacks.setScheduleFilter("to_book");
        } else if (toBookDecs.length > 0) {
          callbacks.goToStage?.(toBookDecs[0].stage);
        } else {
          callbacks.setScheduleSubTab("timeline");
          callbacks.setScheduleFilter("all");
        }
      },
    },
      tbIcon(totalToBook ? "alert" : "check", "sm"),
      el("span", { textContent: totalToBook ? `${totalToBook} To Book` : "0 To Book" }),
    ),
  );

  if (totalMissingConf > 0) {
    readinessStrip.append(
      el("button", {
        type: "button",
        className: "readiness-pill num warm",
        title: "Booked items without a confirmation code yet — click to add",
        onClick: () => {
          if (missingConfSched.length > 0) {
            callbacks.openScheduleDialog(missingConfSched[0]);
          } else if (missingConfDecs.length > 0) {
            if (isAdmin) callbacks.openDecisionDialog({ decision: missingConfDecs[0] });
            else callbacks.goToStage?.(missingConfDecs[0].stage);
          }
        },
      }, tbIcon("info", "sm"), el("span", { textContent: `${totalMissingConf} Missing Ref` })),
    );
  }

  if (prepChecklists.length) {
    const prepDoneAll = prepTotal > 0 && prepDone === prepTotal;
    readinessStrip.append(
      el("button", {
        type: "button",
        className: `readiness-pill num ${prepDoneAll ? "ok" : ""}`,
        title: `Open "${firstIncompleteChecklist?.title || "Prep Checklist"}"`,
        onClick: () => {
          if (firstIncompleteChecklist) {
            callbacks.setScheduleSubTab(`art:${firstIncompleteChecklist.id}`, firstIncompleteChecklist.id);
          }
        },
      }, tbIcon("check", "sm"), el("span", { textContent: `Prep ${prepDone}/${prepTotal}` })),
    );
  } else {
    readinessStrip.append(
      el("button", {
        type: "button",
        className: "readiness-pill",
        title: "Create an instant zero-AI packing & prep checklist",
        textContent: "+ Starter Checklist",
        onClick: () => callbacks.openGenerateArtifact({ stage: "schedule", templateType: "prep_checklist" }),
      }),
    );
  }

  if (readinessStrip.childElementCount) {
    container.append(readinessStrip);
  }

  // Legs & Start-Date Shift Bar
  const legBar = el("div", { className: "legs-strip schedule-mobile-collapsible" },
    el("span", { className: "muted-small", textContent: "Stops:" }),
  );
  legs.forEach((leg, idx) => {
    const range = formatDateRange(leg.start_date, leg.end_date);
    const swapLegs = (dir) => {
      const nextIdx = idx + dir;
      if (nextIdx < 0 || nextIdx >= legs.length) return;
      const ids = legs.map((l) => l.id);
      [ids[idx], ids[nextIdx]] = [ids[nextIdx], ids[idx]];
      callbacks.reorderLegs(ids);
    };
    legBar.append(
      el("span", { className: "leg-pill" },
        el("strong", { textContent: leg.name }),
        el("span", { className: "muted-small", textContent: range || (leg.nights ? `${leg.nights}n` : "") }),
        isAdmin && legs.length > 1
          ? el("button", {
              type: "button",
              className: "order-btn",
              title: "Move stop earlier",
              "aria-label": `Move ${leg.name} earlier`,
              disabled: idx === 0,
              onClick: () => swapLegs(-1),
            }, makeUiIcon("arrow-left"))
          : null,
        isAdmin && legs.length > 1
          ? el("button", {
              type: "button",
              className: "order-btn",
              title: "Move stop later",
              "aria-label": `Move ${leg.name} later`,
              disabled: idx === legs.length - 1,
              onClick: () => swapLegs(1),
            }, makeUiIcon("arrow-right"))
          : null,
        isAdmin
          ? el("button", { type: "button", className: "btn-icon btn-icon-ghost", title: "Edit stop", "aria-label": `Edit ${leg.name}`, onClick: () => callbacks.openLegDialog(leg) }, tbIcon("edit", "sm"))
          : null,
      ),
    );
  });
  if (isAdmin) {
    legBar.append(
      el("button", { type: "button", className: "btn btn-sm", textContent: "+ Add Stop", onClick: () => callbacks.openLegDialog(null) }),
    );
    if (legs.length) {
      const dateInput = el("input", {
        type: "date",
        className: "shift-date-input",
        value: legs[0]?.start_date || "",
        "aria-label": "Set trip start date",
      });
      const hasDatedItems = scheduleItems.some((it) => Boolean(it.day_date));
      const shiftItemsCheck = el("input", { type: "checkbox" });
      shiftItemsCheck.checked = hasDatedItems;
      const shiftDisclosure = el("details", { className: "shift-dates-disclosure" },
        el("summary", { className: "btn btn-sm", textContent: "Shift dates" }),
        el("div", { className: "shift-date-controls" },
          dateInput,
          hasDatedItems
            ? el("label", { className: "shift-check-label" }, shiftItemsCheck, el("span", { textContent: "Shift dated items" }))
            : null,
          el("button", {
            type: "button",
            className: "btn btn-primary btn-sm",
            textContent: "Apply",
            onClick: () => {
              if (dateInput.value) callbacks.shiftTripStartDate(dateInput.value, hasDatedItems && shiftItemsCheck.checked);
            },
          }),
        ),
      );
      legBar.append(shiftDisclosure);
    }
  }
  container.append(legBar);

  // Sub-tabs: Timeline | Ideas Pool | Map | Stage Boards
  const ideasTabBtn = el("button", {
    type: "button",
    className: `board-tab ${scheduleSubTab === "ideas" ? "active" : ""}`,
    onClick: () => callbacks.setScheduleSubTab("ideas"),
  }, el("span", { textContent: `Ideas Pool (${ideasPool.length})` }));
  ideasTabBtn.addEventListener("dragover", (ev) => {
    if (!activeScheduleDrag || activeScheduleDrag.sourceKey === "pool") return;
    ev.preventDefault();
    if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
    ideasTabBtn.classList.add("drag-over");
  });
  ideasTabBtn.addEventListener("dragleave", () => ideasTabBtn.classList.remove("drag-over"));
  ideasTabBtn.addEventListener("drop", (ev) => {
    if (!activeScheduleDrag || activeScheduleDrag.sourceKey === "pool") return;
    ev.preventDefault();
    const dragged = activeScheduleDrag;
    clearScheduleDropIndicators(container);
    container.classList.remove("is-dragging-schedule");
    activeScheduleDrag = null;
    callbacks.moveScheduleItemToDay(dragged.item, "pool", null);
  });

  const subTabs = el("div", { className: "board-tabs" },
    el("button", {
      type: "button",
      className: `board-tab ${scheduleSubTab === "timeline" ? "active" : ""}`,
      onClick: () => callbacks.setScheduleSubTab("timeline"),
    }, el("span", { textContent: scheduledCount ? `Timeline (${days.length}d · ${scheduledCount})` : `Timeline (${days.length}d)` })),
    ideasTabBtn,
    el("button", {
      type: "button",
      className: `board-tab ${scheduleSubTab === "map" ? "active" : ""}`,
      onClick: () => callbacks.setScheduleSubTab("map"),
    }, tbIcon("pin", "sm"), el("span", { textContent: "Trip Map" })),
    ...scheduleArtifacts.map((art) => {
      let tabLabel = art.title;
      if (art.template_type === "activity_food_shortlist" && (art.data?.options || []).length) {
        const rem = countUnscheduledShortlistOptions(art, scheduleItems);
        tabLabel = `${art.title} (${rem ? `${rem}` : "Done"})`;
      }
      return el("button", {
        type: "button",
        className: `board-tab ${scheduleSubTab === `art:${art.id}` ? "active" : ""}`,
        title: art.title,
        onClick: () => callbacks.setScheduleSubTab(`art:${art.id}`, art.id),
      },
        art.template_type === "prep_checklist" ? tbIcon("check", "sm") : null,
        el("span", { textContent: tabLabel }),
      );
    }),
  );
  container.append(subTabs);
  const activeSubTab = subTabs.querySelector(".board-tab.active");
  if (activeSubTab) {
    requestAnimationFrame(() => {
      if (subTabs.scrollWidth > subTabs.clientWidth) {
        const targetLeft = Math.max(0, activeSubTab.offsetLeft - subTabs.offsetLeft - 8);
        subTabs.scrollLeft = targetLeft;
      }
    });
  }

  if (scheduleSubTab.startsWith("art:")) {
    const art = scheduleArtifacts.find((a) => `art:${a.id}` === scheduleSubTab || a.id === activeArtifactId) || scheduleArtifacts[0];
    if (art) {
      renderArtifactDetail(container, art, {
        user,
        trip,
        legs,
        decisions,
        scheduleItems,
        days,
        viewMode: state.viewMode || "list",
        boardSort,
        boardSortDir,
        boardHideNo,
        boardExpandedOptId,
        checklistHideChecked,
        callbacks,
      });
    }
    return;
  }

  if (scheduleSubTab === "map") {
    const validSelectedDay = scheduleMapDay === "all" || days.some((d) => Number(d.day_index) === Number(scheduleMapDay))
      ? scheduleMapDay
      : "all";
    const { points, polylines, daySummaries } = buildScheduleMapData(days, ideasPool, {
      selectedDay: validSelectedDay,
      showStays: scheduleMapShowStays,
      showIdeas: scheduleMapShowIdeas,
    });

    const controlsCard = el("section", { className: "map-controls-card" });
    const dayFilterRow = el("div", { className: "map-controls-row", role: "group", "aria-label": "Filter map by day" },
      el("button", {
        type: "button",
        className: `filter-pill ${validSelectedDay === "all" ? "active" : ""}`,
        "aria-pressed": String(validSelectedDay === "all"),
        textContent: "All Days",
        onClick: () => callbacks.setScheduleMapOptions?.({ day: "all" }),
      }),
      ...daySummaries.map((sum) => {
        const isActive = validSelectedDay !== "all" && Number(validSelectedDay) === Number(sum.day.day_index);
        return el("button", {
          type: "button",
          className: `filter-pill num ${isActive ? "active" : ""}`,
          "aria-pressed": String(isActive),
          title: sum.day.day_date ? `Day ${sum.day.day_index} · ${formatPlainDate(sum.day.day_date)}` : `Day ${sum.day.day_index}`,
          onClick: () => callbacks.setScheduleMapOptions?.({ day: sum.day.day_index }),
        },
          el("span", { className: "map-day-dot", style: `background:${sum.color}`, "aria-hidden": "true" }),
          el("span", { textContent: sum.coordStops.length ? `Day ${sum.day.day_index} (${sum.coordStops.length})` : `Day ${sum.day.day_index}` }),
        );
      }),
    );

    const toggleRow = el("div", { className: "map-controls-row", role: "group", "aria-label": "Map layers" },
      el("button", {
        type: "button",
        className: `filter-pill ${scheduleMapShowStays ? "active" : ""}`,
        "aria-pressed": String(Boolean(scheduleMapShowStays)),
        onClick: () => callbacks.setScheduleMapOptions?.({ showStays: !scheduleMapShowStays }),
      }, tbIcon("bookmark", "sm"), el("span", { textContent: "Stays" })),
      el("button", {
        type: "button",
        className: `filter-pill ${scheduleMapShowIdeas ? "active" : ""}`,
        "aria-pressed": String(Boolean(scheduleMapShowIdeas)),
        onClick: () => callbacks.setScheduleMapOptions?.({ showIdeas: !scheduleMapShowIdeas }),
      }, tbIcon("pin", "sm"), el("span", { textContent: `Ideas (${ideasPool.length})` })),
    );

    controlsCard.append(dayFilterRow, toggleRow);
    container.append(controlsCard);

    const mapPanel = el("div", { className: "map-panel" });
    container.append(mapPanel);
    renderLeafletMap(mapPanel, points, { polylines });

    // Route & Haversine leg-distance breakdown
    if (validSelectedDay !== "all") {
      const activeSum = daySummaries.find((s) => Number(s.day.day_index) === Number(validSelectedDay));
      if (activeSum) {
        const dayHeading = activeSum.day.day_date
          ? `Day ${activeSum.day.day_index} · ${formatPlainDate(activeSum.day.day_date)}`
          : `Day ${activeSum.day.day_index}`;
        const summaryCard = el("section", { className: "map-route-summary" },
          el("div", { className: "option-head", style: "align-items:center" },
            el("div", { className: "meta-row", style: "align-items:center" },
              el("span", { className: "map-day-dot", style: `background:${activeSum.color}`, "aria-hidden": "true" }),
              el("strong", { textContent: dayHeading }),
              activeSum.coordStops.length >= 2 && activeSum.totalKm > 0
                ? el("span", { className: "tag-chip num", textContent: `${activeSum.coordStops.length} Pinned Stops · ${formatDistanceKm(activeSum.totalKm)}` })
                : el("span", { className: "tag-chip num", textContent: `${activeSum.coordStops.length} Pinned Stop${activeSum.coordStops.length === 1 ? "" : "s"}` }),
            ),
            activeSum.routeUrl
              ? el("a", {
                  className: "btn btn-primary btn-sm",
                  href: activeSum.routeUrl,
                  target: "_blank",
                  rel: "noopener noreferrer",
                }, el("span", { textContent: "Open Day Route in Google Maps" }), makeUiIcon("arrow-up-right"))
              : null,
          ),
        );

        if (activeSum.coordStops.length) {
          const stopStrip = el("ol", { className: "map-route-stops" });
          activeSum.coordStops.forEach((st, idx) => {
            if (idx > 0 && st.legKm !== null) {
              stopStrip.append(
                el("li", { className: "map-route-leg-sep num", "aria-hidden": "true", textContent: `— ${formatDistanceKm(st.legKm)} →` }),
              );
            }
            stopStrip.append(
              el("li", { className: "map-route-stop-chip" },
                el("span", { className: "map-stop-num num", style: `background:${activeSum.color}`, textContent: String(st.order) }),
                el("span", { textContent: st.title }),
              ),
            );
          });
          summaryCard.append(stopStrip);
        } else {
          summaryCard.append(
            el("div", { className: "muted-small", textContent: "No geocoded stops on this day yet." }),
          );
        }
        container.append(summaryCard);
      }
    } else if (daySummaries.some((s) => s.coordStops.length > 0 || s.routeUrl)) {
      const legendGrid = el("div", { className: "map-day-legend-grid" });
      for (const sum of daySummaries) {
        if (!sum.coordStops.length && !sum.routeUrl) continue;
        const label = sum.day.day_date
          ? `Day ${sum.day.day_index} · ${formatPlainDate(sum.day.day_date).replace(/^[A-Za-z]+,\s*/, "")}`
          : `Day ${sum.day.day_index}`;
        legendGrid.append(
          el("div", { className: "map-day-legend-card" },
            el("button", {
              type: "button",
              className: "map-legend-focus-btn",
              onClick: () => callbacks.setScheduleMapOptions?.({ day: sum.day.day_index }),
            },
              el("span", { className: "map-day-dot", style: `background:${sum.color}`, "aria-hidden": "true" }),
              el("strong", { textContent: label }),
              el("span", {
                className: "muted-small num",
                textContent: sum.coordStops.length >= 2 && sum.totalKm > 0
                  ? `${sum.coordStops.length} stops · ${formatDistanceKm(sum.totalKm)}`
                  : `${sum.coordStops.length} stop${sum.coordStops.length === 1 ? "" : "s"}`,
              }),
            ),
            sum.routeUrl
              ? el("a", {
                  className: "tag-chip",
                  href: sum.routeUrl,
                  target: "_blank",
                  rel: "noopener noreferrer",
                }, el("span", { textContent: "Day Route" }), makeUiIcon("arrow-up-right"))
              : null,
          ),
        );
      }
      if (legendGrid.childElementCount) {
        container.append(
          el("section", { className: "map-route-summary" },
            el("div", { className: "muted-small", style: "margin-bottom:0.4rem", textContent: "Select a day to filter stops and distances." }),
            legendGrid,
          ),
        );
      }
    }
    return;
  }

  if (scheduleSubTab === "ideas" || scheduleSubTab === "timeline") {
    // 1-line deterministic NL Quick-Add Bar
    const quickInput = el("input", {
      type: "text",
      className: "quick-add-input",
      placeholder: "Day 2 7:30pm dinner #ABC",
      "aria-label": "Quick add schedule item in natural language",
      maxlength: 240,
    });
    const quickPreview = el("div", { className: "quick-add-preview", hidden: true });
    const quickSaveBtn = el("button", { type: "submit", className: "btn btn-primary btn-sm", textContent: "Quick Add", disabled: true });
    const quickEditBtn = el("button", { type: "button", className: "btn btn-sm", textContent: "Edit details", disabled: true, hidden: true });

    const renderQuickPreview = () => {
      const parsed = parseScheduleQuickAdd(quickInput.value, days);
      const hasVal = Boolean(parsed?.title);
      quickSaveBtn.disabled = !hasVal;
      quickEditBtn.disabled = !hasVal;
      quickEditBtn.hidden = !hasVal;
      quickPreview.replaceChildren();
      if (!hasVal) {
        quickPreview.hidden = true;
        return;
      }
      const bits = [];
      if (parsed.day_date) bits.push({ text: formatPlainDate(parsed.day_date), cls: "num" });
      else if (parsed.day_index !== null) bits.push({ text: `Day ${parsed.day_index}`, cls: "num" });
      else bits.push({ text: "Ideas Pool", cls: "" });
      if (parsed.start_time) bits.push({ text: parsed.end_time ? `${parsed.start_time}–${parsed.end_time}` : parsed.start_time, cls: "num" });
      else if (parsed.time_slot && parsed.time_slot !== "anytime") bits.push({ text: formatTimeSlotLabel(parsed.time_slot), cls: "" });
      bits.push({ text: formatCategoryLabel(parsed.category), cls: "" });
      if (parsed.booking_status !== "idea") {
        bits.push({
          text: formatBookingStatusLabel(parsed.booking_status),
          cls: parsed.booking_status === "booked" ? "ok" : "warm",
        });
      }
      if (parsed.confirmation_code) bits.push({ text: `Conf: ${parsed.confirmation_code}`, cls: "" });
      if (parsed.estimated_cost !== null) bits.push({ text: formatMoney(parsed.estimated_cost, parsed.currency), cls: "num" });

      quickPreview.append(el("strong", { textContent: parsed.title }));
      for (const b of bits) {
        quickPreview.append(el("span", { className: `tag-chip ${b.cls}`.trim(), textContent: b.text }));
      }
      quickPreview.hidden = false;
    };

    quickInput.addEventListener("input", renderQuickPreview);
    quickInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.isComposing || event.keyCode === 229)) {
        event.preventDefault();
      }
    });
    quickEditBtn.addEventListener("click", () => {
      const parsed = parseScheduleQuickAdd(quickInput.value, days);
      if (!parsed) return;
      callbacks.openScheduleDialog({ ...parsed, _flashPrefill: true });
    });

    const quickForm = el("form", {
      className: "quick-add-bar schedule-mobile-collapsible",
      autocomplete: "off",
      onSubmit: async (ev) => {
        ev.preventDefault();
        const parsed = parseScheduleQuickAdd(quickInput.value, days);
        if (!parsed?.title) return;
        quickSaveBtn.disabled = true;
        quickEditBtn.disabled = true;
        quickInput.disabled = true;
        try {
          const ok = await callbacks.quickCreateScheduleItem(parsed);
          if (ok) quickInput.value = "";
        } finally {
          quickInput.disabled = false;
          renderQuickPreview();
        }
      },
    },
      el("div", { className: "quick-add-row" }, quickInput, quickSaveBtn, quickEditBtn),
      quickPreview,
    );
    container.append(quickForm);

    const scopeItems = scheduleSubTab === "ideas"
      ? ideasPool
      : days.flatMap((d) => d.items || []);
    const filterDefs = [
      { key: "all", label: "All" },
      { key: "to_book", label: "To Book" },
      { key: "booked", label: "Booked" },
      { key: "food", label: "Food" },
      { key: "sight", label: "Sights" },
    ];
    const filterRow = el("div", { className: "filter-pills-row schedule-mobile-collapsible", role: "group", "aria-label": "Filter schedule items" });
    for (const def of filterDefs) {
      const cnt = scopeItems.filter((it) => matchesScheduleFilter(it, def.key)).length;
      filterRow.append(
        el("button", {
          type: "button",
          className: `filter-pill ${scheduleFilter === def.key ? "active" : ""}`,
          "aria-pressed": String(scheduleFilter === def.key),
          textContent: `${def.label} (${cnt})`,
          onClick: () => callbacks.setScheduleFilter(def.key),
        }),
      );
    }
    const mobileFilterToggleBtn = el("button", {
      type: "button",
      className: `btn btn-sm schedule-mobile-filter-toggle${scheduleMobileFiltersOpen || scheduleFilter !== "all" ? " is-active" : ""}`,
      "aria-expanded": String(Boolean(scheduleMobileFiltersOpen)),
      onClick: () => callbacks.toggleScheduleMobileFilters?.(),
    },
      tbIcon("filter", "sm"),
      el("span", { textContent: mobileAlertCount > 0 ? `Filters (${mobileAlertCount})` : "Filters" }),
    );
    if (scheduleSubTab === "timeline") {
      const isSpread = scheduleTimelineLayout === "spread";
      const layoutToggle = el("div", { className: "tb-segmented schedule-layout-segmented", role: "group", "aria-label": "Schedule layout" },
        el("button", {
          type: "button",
          "aria-pressed": String(!isSpread),
          onClick: () => callbacks.setScheduleTimelineLayout?.("timeline"),
        }, el("span", { textContent: "Timeline" })),
        el("button", {
          type: "button",
          "aria-pressed": String(isSpread),
          onClick: () => callbacks.setScheduleTimelineLayout?.("spread"),
        }, el("span", { textContent: "Spread" })),
      );
      container.append(
        el("div", { className: "schedule-filter-layout-bar" },
          mobileFilterToggleBtn,
          filterRow,
          layoutToggle,
        ),
      );
    } else {
      container.append(
        el("div", { className: "schedule-filter-layout-bar" },
          mobileFilterToggleBtn,
          filterRow,
        ),
      );
    }
  }

  if (scheduleSubTab === "ideas") {
    if (!ideasPool.length) {
      container.append(
        el("section", { className: "option-card" },
          el("strong", { textContent: "Ideas Pool is empty" }),
          el("p", { className: "muted-small", textContent: "Save unscheduled places here to assign to days later." }),
        ),
      );
      return;
    }
    const filteredPool = ideasPool.filter((it) => matchesScheduleFilter(it, scheduleFilter));
    if (!filteredPool.length) {
      container.append(
        el("section", { className: "option-card" },
          el("div", { className: "muted-small", textContent: "No Ideas Pool items match this filter." }),
        ),
      );
      return;
    }
    const list = el("div", { style: "display:flex;flex-direction:column;gap:0.65rem" });
    const poolIds = filteredPool.map((x) => x.id);
    filteredPool.forEach((it, idx) => {
      const reorderContext = scheduleFilter === "all" && poolIds.length > 1 ? { itemIds: poolIds, index: idx } : null;
      const dndContext = {
        containerKey: "pool",
        containerItemIds: poolIds,
        allowReorder: scheduleFilter === "all",
        rootContainer: container,
      };
      list.append(renderScheduleItemCard(it, { user, trip, days, callbacks, reorderContext, dndContext }));
    });
    container.append(list);
    return;
  }

  // Timeline or 3x5 Day Spread view
  if (scheduleTimelineLayout === "spread") {
    renderScheduleSpread(container, {
      days,
      ideasPool,
      scheduleFilter,
      spreadSelectedItemId,
      spreadActiveSnapDay,
      callbacks,
    });
    return;
  }

  if (!days.length) {
    container.append(
      el("section", { className: "option-card" },
        el("strong", { textContent: "No trip days set up yet" }),
        el("p", { className: "muted-small", textContent: "Add a stop or lock a Stage 1 route to build your calendar." }),
      ),
    );
    return;
  }

  if (days.length >= 2) {
    const jumpBar = el("nav", { className: "day-jump-bar schedule-mobile-collapsible", "aria-label": "Jump to day" });
    for (const d of days) {
      const shortLabel = d.day_date
        ? `Day ${d.day_index} · ${formatPlainDate(d.day_date).replace(/^[A-Za-z]+,\s*/, "")}`
        : `Day ${d.day_index}`;
      jumpBar.append(
        el("button", {
          type: "button",
          className: "day-jump-pill",
          textContent: shortLabel,
          onClick: () => {
            const target = document.getElementById(`schedule-day-${d.day_index}`);
            scrollIntoViewSafe(target, { behavior: "smooth", block: "start" });
          },
        }),
      );
    }
    container.append(jumpBar);
  }

  const ideasDropStrip = el("div", {
    className: "ideas-drop-strip",
    textContent: "Drop here to move to Ideas Pool",
  });
  ideasDropStrip.addEventListener("dragover", (ev) => {
    if (!activeScheduleDrag || activeScheduleDrag.sourceKey === "pool") return;
    ev.preventDefault();
    if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
    ideasDropStrip.classList.add("drag-over");
  });
  ideasDropStrip.addEventListener("dragleave", () => ideasDropStrip.classList.remove("drag-over"));
  ideasDropStrip.addEventListener("drop", (ev) => {
    if (!activeScheduleDrag || activeScheduleDrag.sourceKey === "pool") return;
    ev.preventDefault();
    const dragged = activeScheduleDrag;
    clearScheduleDropIndicators(container);
    container.classList.remove("is-dragging-schedule");
    activeScheduleDrag = null;
    callbacks.moveScheduleItemToDay(dragged.item, "pool", null);
  });
  container.append(ideasDropStrip);

  for (const day of days) {
    const dayTitle = day.day_date
      ? `Day ${day.day_index} · ${formatPlainDate(day.day_date)}`
      : `Day ${day.day_index}`;
    const locBadge = day.arrival_leg_name
      ? `${day.leg_name} → ${day.arrival_leg_name}`
      : (day.leg_name || "Flexible");
    const targetKey = dayTargetKey(day);

    const dayAnalysis = analyzeDaySchedule(day);
    const ctx = el("div", { className: "schedule-day-context" });
    if (day.stays?.length) {
      for (const s of day.stays) {
        ctx.append(
          el("span", { className: "day-context-entry" },
            tbIcon("bookmark", "sm"),
            el("span", { textContent: `Stay: ${s.title}` }),
            s.confirmation_code
              ? makeCopyTagButton({
                  value: s.confirmation_code,
                  display: s.confirmation_code,
                  ariaLabel: `Copy stay confirmation code ${s.confirmation_code}`,
                  toastLabel: "stay confirmation",
                  callbacks,
                })
              : null,
          ),
        );
      }
    } else {
      ctx.append(el("span", { className: "day-context-entry" }, tbIcon("bookmark", "sm"), el("span", { textContent: "No stay locked for this stop" })));
    }
    for (const tr of day.transit || []) {
      const det = tr.details || {};
      const tInfo = det.depart_time ? ` (${det.depart_time}${det.arrive_time ? `→${det.arrive_time}` : ""})` : "";
      ctx.append(
        el("span", { className: "day-context-entry" },
          tbIcon("pin", "sm"),
          el("span", { textContent: `Transit: ${tr.title}${tInfo}` }),
          tr.confirmation_code
            ? makeCopyTagButton({
                value: tr.confirmation_code,
                display: tr.confirmation_code,
                ariaLabel: `Copy flight confirmation code ${tr.confirmation_code}`,
                toastLabel: "flight confirmation",
                callbacks,
              })
            : null,
        ),
      );
    }

    const dayItems = (day.items || []).filter((it) => matchesScheduleFilter(it, scheduleFilter));
    const allDayIds = (day.items || []).map((x) => x.id);
    const body = el("div", { className: "schedule-day-body" });
    if (!dayItems.length) {
      body.append(
        el("div", {
          className: "muted-small",
          textContent: scheduleFilter === "all"
            ? "Open day — add an item or request suggestions."
            : "No items on this day match the active filter.",
        }),
      );
    } else {
      const dayItemIds = dayItems.map((x) => x.id);
      dayItems.forEach((it, idx) => {
        const reorderContext = scheduleFilter === "all" && dayItemIds.length > 1 ? { itemIds: dayItemIds, index: idx } : null;
        const dndContext = {
          containerKey: targetKey,
          containerItemIds: allDayIds,
          allowReorder: scheduleFilter === "all",
          rootContainer: container,
        };
        const warnings = dayAnalysis.warningsByItemId.get(it.id) || [];
        body.append(renderScheduleItemCard(it, { user, trip, days, callbacks, reorderContext, dndContext, warnings }));
      });
    }

    const dayCard = el("section", { id: `schedule-day-${day.day_index}`, className: "schedule-day-card" },
      el("div", { className: "schedule-day-head" },
        el("div", { className: "meta-row", style: "align-items:center" },
          el("strong", { textContent: dayTitle }),
          el("span", { className: "tag-chip ok", textContent: locBadge }),
          dayAnalysis.conflictCount > 0
            ? el("span", { className: "tag-chip danger num" }, tbIcon("alert", "sm"), el("span", { textContent: `${dayAnalysis.conflictCount} Conflict${dayAnalysis.conflictCount === 1 ? "" : "s"}` }))
            : null,
          dayAnalysis.gapCount > 0
            ? el("span", { className: "tag-chip warm num" }, tbIcon("alert", "sm"), el("span", { textContent: `${dayAnalysis.gapCount} Tight Gap${dayAnalysis.gapCount === 1 ? "" : "s"}` }))
            : null,
        ),
        el("div", { className: "option-actions" },
          dayAnalysis.isOutOfTimeOrder && scheduleFilter === "all"
            ? el("button", {
                type: "button",
                className: "btn btn-sm sort-time-btn",
                title: "Items on this day are out of start-time order — click to sort chronologically",
                onClick: () => callbacks.reorderScheduleItems(dayAnalysis.sortedIds),
              }, tbIcon("filter", "sm"), el("span", { textContent: "Sort day by time" }))
            : null,
          el("button", {
            type: "button",
            className: "btn btn-ai btn-sm",
            onClick: () => callbacks.suggestForDay(day),
          }, makeRobotIcon(), el("span", { textContent: "Suggest for Day" })),
          el("button", {
            type: "button",
            className: "btn btn-sm",
            textContent: "+ Add",
            onClick: () => callbacks.openScheduleDialog({
              day_date: day.day_date,
              day_index: day.day_index,
              leg_id: day.leg_id,
            }),
          }),
        ),
      ),
      ctx,
      body,
    );

    dayCard.addEventListener("dragover", (ev) => {
      if (!activeScheduleDrag || activeScheduleDrag.sourceKey === targetKey) return;
      ev.preventDefault();
      if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
      dayCard.classList.add("drag-over");
    });
    dayCard.addEventListener("dragleave", (ev) => {
      if (ev.relatedTarget instanceof Node && dayCard.contains(ev.relatedTarget)) return;
      dayCard.classList.remove("drag-over");
    });
    dayCard.addEventListener("drop", (ev) => {
      if (!activeScheduleDrag || activeScheduleDrag.sourceKey === targetKey) return;
      ev.preventDefault();
      const dragged = activeScheduleDrag;
      clearScheduleDropIndicators(container);
      container.classList.remove("is-dragging-schedule");
      activeScheduleDrag = null;
      callbacks.moveScheduleItemToDay(dragged.item, targetKey, null);
    });

    container.append(dayCard);
  }
}
