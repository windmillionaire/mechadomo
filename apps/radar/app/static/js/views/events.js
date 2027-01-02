/* Radar — Tab 2 (Saved): Events Timeline & "Goings On" Dispatch Cards */

import { createCardActions, preserveViewportState, tbIcon } from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  formatEventDateLabel,
  getEventDeadlineInfo,
  localTodayIso,
  parsePlainDate,
} from "../dates.js";
import { $, formatDistanceShort, formatShortCost, safeExternalEventUrl } from "../dom.js";
import { ARCHIVE_EVENT_STATUSES, appHooks, state } from "../state.js";

function _hasCoords(ev) {
  return (
    typeof ev?.lat === "number" &&
    typeof ev?.lng === "number" &&
    !Number.isNaN(ev.lat) &&
    !Number.isNaN(ev.lng)
  );
}

export function buildEventCard(ev, { showPairAction = false } = {}) {
  const card = document.createElement("article");
  card.className = "shelf-item-card";

  const deadline = getEventDeadlineInfo(ev);
  if (ev.closing_soon || deadline?.urgent) {
    card.classList.add("is-urgent");
  }

  const head = document.createElement("div");
  head.className = "shelf-item-head";
  const titleBtn = document.createElement("button");
  titleBtn.type = "button";
  titleBtn.className = "shelf-item-title-btn";
  const titleMain = document.createElement("span");
  titleMain.className = "shelf-item-title-main";
  const titleText = document.createElement("span");
  titleText.className = "shelf-item-title-text";
  titleText.textContent = ev.title;
  titleMain.append(titleText);

  if (deadline && deadline.isWant) {
    const dlPill = document.createElement("span");
    dlPill.className = deadline.urgent ? "badge pill-danger" : "badge pill-warn";
    dlPill.textContent = deadline.label;
    titleMain.append(dlPill);
  }
  if (ev.closing_soon) {
    const pill = document.createElement("span");
    pill.className = "badge pill-danger";
    pill.textContent = ev.days_until_end === 0 ? "Ends today" : `Closes in ${ev.days_until_end}d`;
    titleMain.append(pill);
  } else if (ev.is_ongoing) {
    const b = document.createElement("span");
    b.className = "badge pill-accent";
    b.textContent = "Ongoing";
    titleMain.append(b);
  }
  if (ev.rating) {
    const rPill = document.createElement("span");
    rPill.className = ev.rating === "Great" ? "badge pill-ok" : ev.rating === "Bad" ? "badge pill-danger" : "badge";
    rPill.textContent = ev.rating;
    titleMain.append(rPill);
  } else if (ev.status === "ticketed") {
    const gPill = document.createElement("span");
    gPill.className = "badge pill-ok";
    gPill.textContent = "Going";
    titleMain.append(gPill);
  } else if (ARCHIVE_EVENT_STATUSES.has(ev.status)) {
    const sPill = document.createElement("span");
    sPill.className = "badge badge-quiet";
    sPill.textContent =
      ev.status === "attended" ? "Attended" : ev.status === "missed" ? "Missed" : "Passed";
    titleMain.append(sPill);
  }
  const shortCost = formatShortCost(ev.cost_note);
  if (shortCost) {
    const cPill = document.createElement("span");
    cPill.className = "badge badge-quiet";
    cPill.textContent = shortCost;
    titleMain.append(cPill);
  }

  titleBtn.append(titleMain);
  titleBtn.addEventListener("click", () => appHooks.openEventDetailDialog(ev.id));
  head.append(titleBtn);

  const body = document.createElement("div");
  body.className = "shelf-item-body";

  const line = document.createElement("div");
  line.className = "shelf-item-meta";
  const datePart = document.createElement("span");
  datePart.textContent = formatEventDateLabel(ev);
  line.append(datePart);

  const locShort = [ev.neighborhood, ev.area].filter(Boolean).join(", ") || ev.city;
  const distText =
    typeof ev.distance_miles === "number" ? formatDistanceShort({ distance_miles: ev.distance_miles }) : "";

  if (ev.linked_place) {
    const sep = document.createElement("span");
    sep.textContent = "·";
    const linkBtn = document.createElement("button");
    linkBtn.type = "button";
    linkBtn.className = "inline-icon-link inline-link-btn shelf-via-desktop";
    const sp = document.createElement("span");
    sp.textContent = ev.linked_place.name;
    linkBtn.append(tbIcon("pin", "sm"), sp);
    linkBtn.addEventListener("click", () => appHooks.openPlaceDetailDialog(ev.linked_place.id));
    const mobileVenue = document.createElement("span");
    mobileVenue.className = "shelf-meta-via-mobile";
    mobileVenue.textContent = ev.linked_place.name;
    line.append(sep, linkBtn, mobileVenue);
    const tailParts = [locShort, distText].filter(Boolean);
    if (tailParts.length) {
      const rest = document.createElement("span");
      rest.textContent = `· ${tailParts.join(" · ")}`;
      line.append(rest);
    }
  } else {
    const restParts = [ev.venue_name, locShort, distText].filter(Boolean);
    if (restParts.length) {
      const rest = document.createElement("span");
      rest.textContent = `· ${restParts.join(" · ")}`;
      line.append(rest);
    }
  }
  if (ev.recommended_by) {
    const mobileVia = document.createElement("span");
    mobileVia.className = "shelf-meta-via-mobile";
    mobileVia.textContent = `· Via ${ev.recommended_by}`;
    line.append(mobileVia);
  }
  body.append(line);

  const evBlurb = ev.description || ev.notes;
  if (evBlurb) {
    const desc = document.createElement("p");
    desc.className = "tiny";
    desc.textContent = evBlurb.length > 220 ? `${evBlurb.slice(0, 218)}...` : evBlurb;
    body.append(desc);
  }
  if (ev.recommended_by) {
    const rec = document.createElement("div");
    rec.className = "muted tiny shelf-via-desktop";
    const viaPrefix = document.createTextNode("Via ");
    const viaBtn = document.createElement("button");
    viaBtn.type = "button";
    viaBtn.className = "inline-icon-link inline-link-btn via-source-btn";
    viaBtn.textContent = ev.recommended_by;
    viaBtn.addEventListener("click", () => {
      appHooks.filterByRecommendedSource(ev.recommended_by, { preferredMode: "event" });
    });
    rec.append(viaPrefix, viaBtn);
    body.append(rec);
  }

  /** @type {import("toolbox-ui").CardPrimaryAction[]} */
  const primaryActions = [];
  if (ev.status === "want") {
    primaryActions.push({
      label: "Going",
      variant: "primary",
      onClick: async () => {
        await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ status: "ticketed" }),
        });
        await appHooks.refreshAllData();
      },
    });
  } else if (ev.status === "ticketed") {
    primaryActions.push({
      label: "Attended",
      variant: "primary",
      onClick: async () => {
        await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ status: "attended" }),
        });
        await appHooks.refreshAllData();
        appHooks.openEventDetailDialog(ev.id);
      },
    });
  }
  if ((showPairAction || !ev.is_past) && _hasCoords(ev) && !ev.is_past) {
    primaryActions.push({
      label: "Pair Nearby",
      onClick: () => appHooks.openEventDetailDialog(ev.id, { scrollToWalkable: true }),
    });
  }
  /** @type {import("toolbox-ui").ActionMenuItem[]} */
  const overflowActions = [];
  const extUrl = safeExternalEventUrl(ev.ticket_url) || safeExternalEventUrl(ev.info_url);
  if (extUrl) {
    overflowActions.push({
      label: ev.ticket_url ? "Tickets" : "Event Info",
      icon: "external",
      href: extUrl,
      target: "_blank",
    });
  }

  if (primaryActions.length === 0 && overflowActions.length === 0) {
    card.addEventListener("click", (e) => {
      const target = /** @type {Element | null} */ (e.target instanceof Element ? e.target : null);
      if (target?.closest("button, a")) return;
      appHooks.openEventDetailDialog(ev.id);
    });
    card.append(head, body);
    return card;
  }

  const actions = createCardActions({
    ariaLabel: `Actions for ${ev.title}`,
    moreLabel: `More actions for ${ev.title}`,
    primary: primaryActions,
    overflow: overflowActions,
  });

  card.addEventListener("click", (e) => {
    const target = /** @type {Element | null} */ (e.target instanceof Element ? e.target : null);
    if (target?.closest("button, a")) return;
    appHooks.openEventDetailDialog(ev.id);
  });

  card.append(head, body, actions);
  return card;
}

function _compareEventsChronologically(a, b) {
  const sa = a?.start_date || "9999-12-31";
  const sb = b?.start_date || "9999-12-31";
  if (sa !== sb) return sa.localeCompare(sb);
  const ta = a?.start_time || "99:99";
  const tb = b?.start_time || "99:99";
  return ta.localeCompare(tb);
}

export function renderEventsTimeline() {
  const wrap = $("events-timeline");
  preserveViewportState(
    $("workspace-main"),
    () => {
      wrap.replaceChildren();
      if (!state.events.length) {
        const f = state.eventFilters || {};
        const hasFilter = Boolean(
          f.month ||
            f.city ||
            f.area ||
            f.neighborhood ||
            f.category ||
            (f.status && f.status !== "all") ||
            f.rating ||
            f.tag ||
            f.recommended_by ||
            String(f.q || "").trim(),
        );
        const empty = document.createElement("div");
        empty.className = "empty-state";
        const msg = document.createElement("p");
        if (hasFilter || (f.window && f.window !== "active")) {
          msg.textContent = "No matching events in this window.";
          empty.append(msg);
        } else {
          msg.textContent = "No upcoming events saved yet.";
          const addBtn = document.createElement("button");
          addBtn.type = "button";
          addBtn.className = "btn btn-primary btn-sm";
          const sp = document.createElement("span");
          sp.textContent = "Add Event";
          addBtn.append(tbIcon("plus", "sm"), sp);
          addBtn.addEventListener("click", () => appHooks.openAddDialog({ kindHint: "event" }));
          empty.append(msg, addBtn);
        }
        wrap.append(empty);
        return;
      }

      if (
        state.eventFilters.window === "archive" ||
        state.eventFilters.month ||
        state.eventFilters.rating ||
        state.eventFilters.recommended_by ||
        ARCHIVE_EVENT_STATUSES.has(state.eventFilters.status)
      ) {
        const list = document.createElement("div");
        list.className = "shelf-list";
        for (const ev of state.events) list.append(buildEventCard(ev));
        wrap.append(list);
        return;
      }

      const todayIso = localTodayIso();
      const today = parsePlainDate(todayIso);
      const groups = {
        "This Week": [],
        "This Month": [],
        "Next Month": [],
        "Later & Ongoing": [],
      };

      for (const ev of state.events) {
        const sd = parsePlainDate(ev.start_date);
        const dl = getEventDeadlineInfo(ev, todayIso);
        if (dl?.urgent || ev.closing_soon) {
          groups["This Week"].push(ev);
          continue;
        }
        if (!sd || !today) {
          groups["Later & Ongoing"].push(ev);
          continue;
        }
        const dStart = typeof ev.days_until_start === "number" ? ev.days_until_start : 999;
        if (dStart <= 7) {
          groups["This Week"].push(ev);
        } else if (sd.year === today.year && sd.month === today.month) {
          groups["This Month"].push(ev);
        } else if (
          (today.month === 12 && sd.year === today.year + 1 && sd.month === 1) ||
          (sd.year === today.year && sd.month === today.month + 1)
        ) {
          groups["Next Month"].push(ev);
        } else {
          groups["Later & Ongoing"].push(ev);
        }
      }

      for (const [label, items] of Object.entries(groups)) {
        if (!items.length) continue;
        items.sort(_compareEventsChronologically);
        const sec = document.createElement("div");
        sec.className = "timeline-group";
        const bar = document.createElement("div");
        bar.className = "section-bar";
        const h = document.createElement("h2");
        h.textContent = label;
        const cnt = document.createElement("span");
        cnt.className = "muted tiny num";
        cnt.textContent = String(items.length);
        bar.append(h, cnt);
        const list = document.createElement("div");
        list.className = "shelf-list";
        for (const ev of items) list.append(buildEventCard(ev));
        sec.append(bar, list);
        wrap.append(sec);
      }
    },
    { focusContainer: wrap },
  );
}
