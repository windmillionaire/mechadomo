import {
  createCardActions,
  createOverflowButton,
  disableAutofill as sharedDisableAutofill,
  focusIfFinePointer,
  sortRows,
  tbIcon,
  wireSortableTable,
} from "toolbox-ui";
import { formatDateRange, formatMoney, formatPlainDate } from "./dates.js";
import { destroyMap, googleMapsUrl, renderLeafletMap } from "./map_view.js";
import {
  flashCopyButtonState,
  flashTemporaryLabel,
  formatBadgeTitleCase,
  formatBookingStatusLabel,
  formatCategoryLabel,
  formatTimeSlotLabel,
  makeRobotIcon,
  makeUiIcon,
} from "./travel_utils.js";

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
    else if (k === "checked") node.checked = Boolean(v);
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else node.setAttribute(k, String(v));
  }
  for (const ch of children.flat()) {
    if (ch === null || ch === undefined || ch === false) continue;
    node.append(typeof ch === "string" ? document.createTextNode(ch) : ch);
  }
  return node;
}

export function makeCopyTagButton({ value, display, ariaLabel, toastLabel = "", callbacks, className = "tag-chip copyable-chip" }) {
  const clean = String(value || "").trim();
  if (!clean) return null;
  const icon = el("span", { className: "copy-chip-icon", "aria-hidden": "true" }, tbIcon("copy", "sm"));
  const btn = el("button", {
    type: "button",
    className,
    title: `Click to copy ${toastLabel || clean}`,
    "aria-label": ariaLabel || `Copy ${clean}`,
  },
    el("span", { textContent: display || clean }),
    icon,
  );
  btn.addEventListener("click", async () => {
    const ok = callbacks?.copyValue ? await callbacks.copyValue(clean, toastLabel) : false;
    flashCopyButtonState(btn, ok);
    icon.replaceChildren(tbIcon(ok ? "check" : "alert", "sm"));
    window.setTimeout(() => {
      if (icon.isConnected) icon.replaceChildren(tbIcon("copy", "sm"));
    }, 1500);
  });
  return btn;
}

export function makeCopyAddressButton({ value, display = "", label = "address", callbacks }) {
  const clean = String(value || "").trim();
  if (!clean) return null;
  const badge = el("span", { className: "copy-addr-badge", "aria-hidden": "true", textContent: "Copy" });
  const btn = el("button", {
    type: "button",
    className: "copy-addr-btn",
    title: `Click to copy ${label}`,
    "aria-label": `Copy ${label}: ${clean}`,
  },
    el("span", { className: "copy-addr-text", textContent: display || clean }),
    badge,
  );
  btn.addEventListener("click", async () => {
    const ok = callbacks?.copyValue ? await callbacks.copyValue(clean, label) : false;
    flashCopyButtonState(btn, ok);
    flashTemporaryLabel(badge, ok ? "Copied" : "Failed", 1500);
  });
  return btn;
}

const VOTE_DEFS = [
  { key: "yes", label: "Yes", short: "Yes" },
  { key: "maybe", label: "Maybe", short: "Maybe" },
  { key: "no", label: "No", short: "No" },
];

export function renderVoteControls({ approvals = [], currentUser, onVote, compact = false }) {
  const counts = { yes: 0, maybe: 0, no: 0 };
  let myVote = "";
  for (const a of approvals) {
    const v = a.vote === "maybe" || a.vote === "no" ? a.vote : "yes";
    counts[v] += 1;
    if (currentUser && a.user_email === currentUser.email) myVote = v;
  }
  const group = el("div", { className: "vote-group", role: "group", "aria-label": "Vote on option" });
  for (const def of VOTE_DEFS) {
    const active = myVote === def.key;
    const count = counts[def.key];
    const text = compact
      ? `${def.short}${count ? ` ${count}` : ""}`
      : `${def.label}${count ? ` (${count})` : ""}`;
    group.append(
      el("button", {
        type: "button",
        className: `vote-btn ${def.key} ${active ? "active" : ""}`,
        "aria-pressed": String(active),
        title: active ? `Remove "${def.label}" vote` : `Vote ${def.label}`,
        textContent: text,
        onClick: () => onVote(def.key),
      }),
    );
  }
  return group;
}

export function renderVoteSummary(approvals = [], { emptyText = "No votes yet" } = {}) {
  const buckets = { yes: [], maybe: [], no: [] };
  for (const a of approvals) {
    const v = a.vote === "maybe" || a.vote === "no" ? a.vote : "yes";
    buckets[v].push(a.user_name || a.user_email);
  }
  const parts = [];
  if (buckets.yes.length) parts.push(`Yes: ${buckets.yes.join(", ")}`);
  if (buckets.maybe.length) parts.push(`Maybe: ${buckets.maybe.join(", ")}`);
  if (buckets.no.length) parts.push(`No: ${buckets.no.join(", ")}`);
  return el("div", {
    className: "approvers-line",
    textContent: parts.length ? parts.join(" · ") : emptyText,
  });
}

const AUTHOR_PALETTE = [
  "var(--accent)",
  "var(--warm)",
  "#7c8cff",
  "#d977a6",
  "#4fb87a",
  "#d69e2e",
];

export function authorColor(email = "") {
  let hash = 0;
  const s = String(email || "").toLowerCase();
  for (let i = 0; i < s.length; i += 1) {
    hash = ((hash << 5) - hash + s.charCodeAt(i)) | 0;
  }
  return AUTHOR_PALETTE[Math.abs(hash) % AUTHOR_PALETTE.length];
}

export function renderQuickAskBox({ placeholder, presets = [], onAsk, onCancel }) {
  const box = el("div", { className: "quick-ask-box" });
  if (presets.length) {
    const presetRow = el("div", { className: "meta-row" });
    for (const p of presets) {
      presetRow.append(
        el("button", {
          type: "button",
          className: "tag-chip quick-preset-btn btn-ai",
          onClick: () => {
            onCancel();
            onAsk(p.prompt);
          },
        }, makeRobotIcon(), el("span", { textContent: p.label })),
      );
    }
    box.append(presetRow);
  }
  const input = el("input", { type: "text", placeholder, maxlength: 500 });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      onCancel();
    } else if (event.key === "Enter" && (event.isComposing || event.keyCode === 229)) {
      event.preventDefault();
    }
  });
  const form = el("form", {
    className: "comment-form",
    autocomplete: "off",
    onSubmit: (ev) => {
      ev.preventDefault();
      const q = input.value.trim();
      if (!q) return;
      onCancel();
      onAsk(q);
    },
  },
    input,
    el("button", { type: "submit", className: "btn btn-primary btn-sm btn-ai" }, makeRobotIcon(), el("span", { textContent: "Ask AI" })),
    el("button", { type: "button", className: "btn btn-ghost btn-sm", textContent: "Cancel", onClick: onCancel }),
  );
  box.append(form);
  requestAnimationFrame(() => focusIfFinePointer(input));
  return box;
}

function renderCommentsBlock({ comments, currentUser, onSubmit, onDelete, onAskAI = null, placeholder = "Add a comment..." }) {
  const box = el("div", { className: "comments-box" });
  if (comments.length) {
    const list = el("div", { className: "comment-list" });
    for (const cm of comments) {
      const canDel = currentUser && (currentUser.role === "admin" || currentUser.email === cm.user_email);
      const authorEl = el("span", {
        className: "comment-author",
        style: `color:${authorColor(cm.user_email)}`,
        textContent: cm.user_name || cm.user_email,
      });
      list.append(
        el("div", { className: "comment-item" },
          el("div", { className: "comment-content" },
            authorEl,
            el("span", { className: "comment-body", textContent: cm.body }),
          ),
          canDel
            ? el("button", {
                type: "button",
                className: "btn-chip-close btn-icon-danger",
                title: "Delete comment",
                "aria-label": "Delete comment",
                onClick: () => onDelete(cm.id),
              }, makeUiIcon("close", "ui-icon-sm"))
            : null,
        ),
      );
    }
    box.append(list);
  }
  const input = el("input", { type: "text", placeholder, maxlength: 1000 });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      if (event.isComposing || event.keyCode === 229) {
        event.preventDefault();
      }
    }
  });
  const form = el("form", {
    className: "comment-form",
    autocomplete: "off",
    onSubmit: async (ev) => {
      ev.preventDefault();
      const txt = input.value.trim();
      if (!txt) return;
      input.disabled = true;
      try {
        await onSubmit(txt);
        input.value = "";
      } finally {
        input.disabled = false;
      }
    },
  },
    input,
    el("button", { type: "submit", className: "btn btn-sm", textContent: "Post" }),
    onAskAI
      ? el("button", {
          type: "button",
          className: "btn btn-ai btn-sm",
          title: "Send this directly to the AI with board context",
          onClick: () => {
            const txt = input.value.trim();
            if (!txt) {
              input.focus();
              return;
            }
            input.value = "";
            onAskAI(txt);
          },
        }, makeRobotIcon(), el("span", { textContent: "Ask AI" }))
      : null,
  );
  box.append(form);
  return box;
}

export function buildMapPointsForArtifact(artifact, optionsOverride = null) {
  const tpl = artifact.template_type;
  const data = artifact.data || {};
  const opts = Array.isArray(optionsOverride) ? optionsOverride : (data.options || []);
  const points = [];
  const polylines = [];

  if (tpl === "destination_comparison") {
    for (const o of opts) {
      if (typeof o.lat === "number" && typeof o.lng === "number") {
        points.push({ lat: o.lat, lng: o.lng, label: o.name, subtitle: o.tagline, kind: "destination" });
      }
    }
  } else if (tpl === "route_options") {
    const palette = ["#a84624", "#1e4e79", "#1b6e3c", "#7d2e5c"];
    opts.forEach((route, idx) => {
      const coords = [];
      for (const leg of route.legs || []) {
        if (typeof leg.lat === "number" && typeof leg.lng === "number") {
          coords.push([leg.lat, leg.lng]);
          points.push({
            lat: leg.lat,
            lng: leg.lng,
            label: `${leg.name} (${route.title})`,
            subtitle: `${leg.nights} nights`,
            kind: "destination",
          });
        }
      }
      if (coords.length >= 2) {
        polylines.push({ coords, color: palette[idx % palette.length], dashed: idx > 0 });
      }
    });
  } else if (tpl === "stay_comparison") {
    for (const o of opts) {
      if (typeof o.lat === "number" && typeof o.lng === "number") {
        points.push({
          lat: o.lat,
          lng: o.lng,
          label: o.name,
          subtitle: [o.neighborhood, o.nightly_rate ? `${formatMoney(o.nightly_rate, o.currency)}/nt` : ""].filter(Boolean).join(" · "),
          address: o.address,
          kind: "stay",
        });
      }
    }
  } else if (tpl === "activity_food_shortlist") {
    for (const o of opts) {
      if (typeof o.lat === "number" && typeof o.lng === "number") {
        points.push({
          lat: o.lat,
          lng: o.lng,
          label: o.name,
          subtitle: [o.category, o.neighborhood].filter(Boolean).join(" · "),
          address: o.address,
          kind: o.category === "food" || o.category === "coffee" ? "food" : "sight",
        });
      }
    }
  } else if (tpl === "day_plan_proposal") {
    for (const d of data.days || []) {
      const coords = [];
      for (const blk of d.blocks || []) {
        if (typeof blk.lat === "number" && typeof blk.lng === "number") {
          coords.push([blk.lat, blk.lng]);
          points.push({
            lat: blk.lat,
            lng: blk.lng,
            label: blk.title,
            subtitle: `${d.day_label || `Day ${d.day_index}`} · ${blk.start_time || blk.time_slot}`,
            address: blk.address,
            kind: blk.category === "food" ? "food" : "sight",
          });
        }
      }
      if (coords.length >= 2) polylines.push({ coords, color: "#a84624" });
    }
  }
  return { points, polylines };
}

export function partitionBoardOptions(
  artifact,
  {
    approvalsByOpt = new Map(),
    scheduleItems = [],
    boardSort = "default",
    boardSortDir = "descending",
    boardHideNo = false,
  } = {},
) {
  const tpl = artifact?.template_type || "";
  const allOptions = artifact?.data?.options || [];
  const activeOptions = [];
  const handledShortlist = [];
  if (tpl === "activity_food_shortlist") {
    for (const opt of allOptions) {
      const linked = findLinkedScheduleItem(artifact.id, opt, scheduleItems);
      if (linked) handledShortlist.push({ opt, item: linked });
      else activeOptions.push(opt);
    }
  } else {
    activeOptions.push(...allOptions);
  }
  const getApprovals = (id) =>
    approvalsByOpt instanceof Map ? (approvalsByOpt.get(id) || []) : (approvalsByOpt?.[id] || []);
  const leaderOpt = findConsensusLeader(activeOptions, approvalsByOpt, tpl);
  const leaderVotes = leaderOpt ? summarizeOptionVotes(getApprovals(leaderOpt.id)) : null;
  const noVetoCount = activeOptions.filter(
    (o) => summarizeOptionVotes(getApprovals(o.id)).noCount > 0,
  ).length;
  const sortedActive = sortBoardOptions(activeOptions, {
    tpl,
    approvalsByOpt,
    sortKey: boardSort,
    sortDir: boardSortDir,
  });
  const visibleOptions = boardHideNo
    ? sortedActive.filter((o) => summarizeOptionVotes(getApprovals(o.id)).noCount === 0)
    : sortedActive;
  return {
    allOptions,
    activeOptions,
    handledShortlist,
    leaderOpt,
    leaderVotes,
    noVetoCount,
    sortedActive,
    visibleOptions,
  };
}

export function findLinkedScheduleItem(artifactId, opt, scheduleItems = []) {
  if (!opt || !scheduleItems?.length) return null;
  const optId = opt.id || "";
  const rank = (it) => {
    if (it.booking_status === "booked" && (it.day_date || it.day_index !== null)) return 4;
    if (it.day_date || it.day_index !== null) return 3;
    if (it.booking_status === "booked") return 2;
    return 1;
  };
  let best = null;
  if (artifactId && optId) {
    for (const it of scheduleItems) {
      if (it.source_artifact_id === artifactId && it.source_option_id === optId) {
        if (!best || rank(it) > rank(best)) best = it;
      }
    }
  }
  if (best) return best;
  const targetTitle = String(opt.name || opt.title || "").trim().toLowerCase();
  if (!targetTitle) return null;
  for (const it of scheduleItems) {
    if (String(it.title || "").trim().toLowerCase() === targetTitle) {
      if (!best || rank(it) > rank(best)) best = it;
    }
  }
  return best;
}

export function countUnscheduledShortlistOptions(artifact, scheduleItems = []) {
  const opts = artifact?.data?.options || [];
  let remaining = 0;
  for (const opt of opts) {
    if (!findLinkedScheduleItem(artifact.id, opt, scheduleItems)) remaining += 1;
  }
  return remaining;
}

// ── TRAVEL-1: Consensus, Price/Duration Parsing & Matrix Comparison Helpers ──

export const MATRIX_TEMPLATES = new Set([
  "destination_comparison",
  "route_options",
  "flight_transit_matrix",
  "stay_comparison",
  "activity_food_shortlist",
]);

export function summarizeOptionVotes(approvals = []) {
  const yes = [];
  const maybe = [];
  const no = [];
  for (const ap of approvals || []) {
    const v = ap?.vote === "maybe" || ap?.vote === "no" ? ap.vote : "yes";
    const who = ap?.user_name || ap?.user_email || "";
    if (v === "yes") yes.push(who);
    else if (v === "maybe") maybe.push(who);
    else no.push(who);
  }
  return {
    yes,
    maybe,
    no,
    yesCount: yes.length,
    maybeCount: maybe.length,
    noCount: no.length,
    score: yes.length * 10 + maybe.length * 2 - no.length * 12,
  };
}

export function parseDurationMinutes(raw) {
  const s = String(raw || "").trim().toLowerCase();
  if (!s) return null;
  let total = 0;
  let matched = false;
  const hMatch = s.match(/(\d+(?:\.\d+)?)\s*h(?:ours?|rs?)?/);
  if (hMatch) {
    total += Math.round(Number(hMatch[1]) * 60);
    matched = true;
  }
  const mMatch = s.match(/(\d+)\s*m(?:in(?:utes?|s)?)?\b/);
  if (mMatch) {
    total += Number(mMatch[1]);
    matched = true;
  }
  if (!matched) {
    const colon = s.match(/\b(\d{1,2}):(\d{2})\b/);
    if (colon) {
      total = Number(colon[1]) * 60 + Number(colon[2]);
      matched = true;
    }
  }
  return matched && Number.isFinite(total) ? total : null;
}

export function extractOptionPrice(opt, tpl = "") {
  if (!opt || typeof opt !== "object") return null;
  const toNum = (v) => {
    if (v === null || v === undefined || v === "") return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  };
  if (tpl === "flight_transit_matrix") return toNum(opt.estimated_price);
  if (tpl === "stay_comparison") return toNum(opt.nightly_rate) ?? toNum(opt.total_estimate);
  if (tpl === "activity_food_shortlist") return toNum(opt.estimated_cost);
  if (tpl === "destination_comparison") {
    const raw = String(opt.estimated_budget_pp || "").trim();
    const m = raw.match(/(\d[\d,]*(?:\.\d+)?)/);
    if (m) {
      const n = Number(m[1].replace(/,/g, ""));
      if (Number.isFinite(n)) return n;
    }
    return null;
  }
  return (
    toNum(opt.estimated_price)
    ?? toNum(opt.nightly_rate)
    ?? toNum(opt.estimated_cost)
    ?? toNum(opt.total_estimate)
  );
}

export function extractOptionSecondaryMetric(opt, tpl = "") {
  if (!opt || typeof opt !== "object") return null;
  if (tpl === "flight_transit_matrix") return parseDurationMinutes(opt.duration);
  if (tpl === "stay_comparison") {
    const tot = Number(opt.total_estimate);
    return Number.isFinite(tot) && opt.total_estimate !== null && opt.total_estimate !== "" ? tot : null;
  }
  if (tpl === "destination_comparison") {
    return parseDurationMinutes(opt.estimated_flight_time);
  }
  if (tpl === "route_options") {
    const days = Number(opt.total_days);
    return Number.isFinite(days) && days > 0 ? days : null;
  }
  if (tpl === "activity_food_shortlist") {
    return opt.reservation_needed ? 1 : 0;
  }
  return null;
}

export function findConsensusLeader(options = [], approvalsByOpt = new Map(), tpl = "") {
  const getApprovals = (id) =>
    approvalsByOpt instanceof Map ? (approvalsByOpt.get(id) || []) : (approvalsByOpt?.[id] || []);
  const eligible = [];
  for (let idx = 0; idx < (options || []).length; idx += 1) {
    const opt = options[idx];
    const summary = summarizeOptionVotes(getApprovals(opt.id));
    if (summary.yesCount > 0 && summary.noCount === 0) {
      eligible.push({ opt, summary, idx, price: extractOptionPrice(opt, tpl) });
    }
  }
  if (!eligible.length) return null;
  eligible.sort((a, b) => {
    if (b.summary.score !== a.summary.score) return b.summary.score - a.summary.score;
    if (b.summary.yesCount !== a.summary.yesCount) return b.summary.yesCount - a.summary.yesCount;
    if (a.price !== null && b.price !== null && a.price !== b.price) return a.price - b.price;
    return a.idx - b.idx;
  });
  return eligible[0].opt;
}

export function sortBoardOptions(
  options = [],
  { tpl = "", approvalsByOpt = new Map(), sortKey = "default", sortDir = "ascending" } = {},
) {
  const list = Array.from(options || []);
  if (!sortKey || sortKey === "default" || list.length <= 1) return list;
  const getApprovals = (id) =>
    approvalsByOpt instanceof Map ? (approvalsByOpt.get(id) || []) : (approvalsByOpt?.[id] || []);

  if (sortKey === "consensus") {
    const sorted = sortRows(list, {
      type: "number",
      direction: sortDir,
      getValue: (opt) => summarizeOptionVotes(getApprovals(opt.id)).score,
    });
    return sorted;
  }
  if (sortKey === "price") {
    return sortRows(list, {
      type: "number",
      direction: sortDir,
      getValue: (opt) => extractOptionPrice(opt, tpl),
    });
  }
  if (sortKey === "metric") {
    return sortRows(list, {
      type: "number",
      direction: sortDir,
      getValue: (opt) => extractOptionSecondaryMetric(opt, tpl),
    });
  }
  return list;
}

export function getMatrixColumnsForTemplate(tpl) {
  if (tpl === "flight_transit_matrix") {
    return [
      { key: "primary", label: "Route & Carrier", sortable: false },
      { key: "col2", label: "Times", sortable: false },
      { key: "metric", label: "Duration", sortable: true, sortKey: "metric", sortType: "number", defaultDir: "ascending", numeric: true },
      { key: "price", label: "Est. Fare", sortable: true, sortKey: "price", sortType: "number", defaultDir: "ascending", numeric: true },
      { key: "consensus", label: "Votes", sortable: true, sortKey: "consensus", sortType: "number", defaultDir: "descending" },
      { key: "actions", label: "Action", sortable: false },
    ];
  }
  if (tpl === "stay_comparison") {
    return [
      { key: "primary", label: "Stay & Area", sortable: false },
      { key: "col2", label: "Cancellation", sortable: false },
      { key: "metric", label: "Total", sortable: true, sortKey: "metric", sortType: "number", defaultDir: "ascending", numeric: true },
      { key: "price", label: "Nightly", sortable: true, sortKey: "price", sortType: "number", defaultDir: "ascending", numeric: true },
      { key: "consensus", label: "Votes", sortable: true, sortKey: "consensus", sortType: "number", defaultDir: "descending" },
      { key: "actions", label: "Action", sortable: false },
    ];
  }
  if (tpl === "destination_comparison") {
    return [
      { key: "primary", label: "Destination", sortable: false },
      { key: "col2", label: "Weather", sortable: false },
      { key: "metric", label: "Flight Time", sortable: true, sortKey: "metric", sortType: "number", defaultDir: "ascending", numeric: true },
      { key: "price", label: "Budget / Days", sortable: true, sortKey: "price", sortType: "number", defaultDir: "ascending", numeric: true },
      { key: "consensus", label: "Votes", sortable: true, sortKey: "consensus", sortType: "number", defaultDir: "descending" },
      { key: "actions", label: "Action", sortable: false },
    ];
  }
  if (tpl === "route_options") {
    return [
      { key: "primary", label: "Route", sortable: false },
      { key: "col2", label: "Stops & Nights", sortable: false },
      { key: "metric", label: "Days", sortable: true, sortKey: "metric", sortType: "number", defaultDir: "ascending", numeric: true },
      { key: "col4", label: "Pacing", sortable: false },
      { key: "consensus", label: "Votes", sortable: true, sortKey: "consensus", sortType: "number", defaultDir: "descending" },
      { key: "actions", label: "Action", sortable: false },
    ];
  }
  return [
    { key: "primary", label: "Place & Area", sortable: false },
    { key: "col2", label: "Category / Time", sortable: false },
    { key: "metric", label: "Booking", sortable: true, sortKey: "metric", sortType: "number", defaultDir: "ascending" },
    { key: "price", label: "Est. Cost", sortable: true, sortKey: "price", sortType: "number", defaultDir: "ascending", numeric: true },
    { key: "consensus", label: "Votes", sortable: true, sortKey: "consensus", sortType: "number", defaultDir: "descending" },
    { key: "actions", label: "Action", sortable: false },
  ];
}

export function buildDecisionCardActions(dec, { tripId = "", mapUrl = "", isAdmin = false, callbacks }) {
  /** @type {import("toolbox-ui").CardPrimaryAction[]} */
  const linkActions = [];
  if (mapUrl) {
    linkActions.push({
      label: "Google Maps",
      icon: "external",
      href: mapUrl,
      target: "_blank",
      title: "Open in Google Maps",
    });
  }
  if (dec.booking_url) {
    linkActions.push({
      label: "Booking",
      icon: "external",
      href: dec.booking_url,
      target: "_blank",
      title: "Open booking link",
    });
  }
  if (dec.attachment_filename) {
    linkActions.push({
      label: dec.attachment_filename,
      icon: "download",
      href: `/api/trips/${encodeURIComponent(tripId)}/uploads/${encodeURIComponent(dec.attachment_filename)}`,
      target: "_blank",
      title: `Download ${dec.attachment_filename}`,
    });
  }

  const totalActions = linkActions.length + (isAdmin ? 2 : 0);

  /** @type {import("toolbox-ui").CardPrimaryAction[]} */
  const primary = [];
  /** @type {import("toolbox-ui").ActionMenuItem[]} */
  const overflow = [];

  if (totalActions <= 3) {
    primary.push(...linkActions);
    if (isAdmin) {
      primary.push(
        {
          label: "Edit",
          icon: "edit",
          title: `Edit ${dec.title}`,
          onClick: () => callbacks.openDecisionDialog({ decision: dec }),
        },
        {
          label: "Unlock",
          icon: "undo",
          variant: "danger",
          title: `Unlock ${dec.title}`,
          onClick: () => callbacks.deleteDecision(dec.id),
        },
      );
    }
  } else {
    primary.push(...linkActions.slice(0, 2));
    for (const extra of linkActions.slice(2)) {
      overflow.push({
        label: extra.label,
        icon: extra.icon,
        href: extra.href,
        target: extra.target,
      });
    }
    if (isAdmin) {
      if (overflow.length) overflow.push({ divider: true });
      overflow.push(
        {
          label: "Edit",
          icon: "edit",
          onSelect: () => callbacks.openDecisionDialog({ decision: dec }),
        },
        { divider: true },
        {
          label: "Unlock",
          icon: "undo",
          tone: "danger",
          onSelect: () => callbacks.deleteDecision(dec.id),
        },
      );
    }
  }

  return { primary, overflow };
}

/**
 * Build primary + overflow actions for a stage board header card.
 * Keeps <= 3 total actions directly in `.tb-card-actions` (zero 1-item overflow menus),
 * and moves `Apply Votes` + `Delete` into `⋯` when all 4 actions are available.
 *
 * @param {any} artifact
 * @param {{ canDelete?: boolean, callbacks: any }} opts
 * @returns {{ primary: import("toolbox-ui").CardPrimaryAction[], overflow: import("toolbox-ui").ActionMenuItem[] }}
 */
export function buildBoardHeaderActions(artifact, { canDelete = false, callbacks }) {
  const tpl = artifact?.template_type || "";
  const canAdd = tpl !== "day_plan_proposal";
  const canApplyVotes = tpl !== "prep_checklist";
  const addLabel = tpl === "prep_checklist" ? "Item" : "Option";
  const addTitle = tpl === "prep_checklist" ? "Add checklist item" : "Add option manually";
  const applyVotesPrompt = tpl === "day_plan_proposal"
    ? `Update the day plan "${artifact.title}" (artifacts/${artifact.slug}/data.json) in place based on our current Yes/Maybe/No votes and comments in trip_state.json: drop or replace any "No" stops with better alternatives, address questions raised in comments, and preserve the existing block IDs for stops you keep.`
    : `Update the board "${artifact.title}" (artifacts/${artifact.slug}/data.json) in place based on our current Yes/Maybe/No votes and comments in trip_state.json: drop or replace any "No" options with better alternatives, address questions raised in comments, and preserve the existing option IDs for options you keep.`;

  /** @type {import("toolbox-ui").CardPrimaryAction[]} */
  const primary = [
    {
      label: "Refine",
      icon: "robot",
      variant: "ai",
      title: "Refine board with AI",
      onClick: () => callbacks.openGenerateArtifact({ artifact }),
    },
  ];

  if (canAdd) {
    primary.push({
      label: addLabel,
      icon: "plus",
      ariaLabel: addTitle,
      title: addTitle,
      onClick: () => callbacks.openManualOptionDialog(artifact),
    });
  }

  const totalActions = 1 + (canAdd ? 1 : 0) + (canApplyVotes ? 1 : 0) + (canDelete ? 1 : 0);

  /** @type {import("toolbox-ui").ActionMenuItem[]} */
  const overflow = [];

  if (totalActions <= 3) {
    if (canApplyVotes) {
      primary.push({
        label: "Apply Votes",
        icon: "robot",
        variant: "ai",
        title: "Have the AI refine this board based on everyone's votes and comments",
        onClick: () => callbacks.sendQuickPrompt(applyVotesPrompt, { artifact }),
      });
    }
    if (canDelete) {
      primary.push({
        label: "Delete",
        icon: "trash",
        variant: "danger",
        title: `Delete ${artifact.title}`,
        onClick: () => callbacks.deleteArtifact(artifact.id),
      });
    }
  } else {
    if (canApplyVotes) {
      overflow.push({
        label: "Apply Votes",
        icon: "robot",
        tone: "accent",
        onSelect: () => callbacks.sendQuickPrompt(applyVotesPrompt, { artifact }),
      });
    }
    if (canDelete) {
      if (overflow.length) overflow.push({ divider: true });
      overflow.push({
        label: "Delete",
        icon: "trash",
        tone: "danger",
        onSelect: () => callbacks.deleteArtifact(artifact.id),
      });
    }
  }

  return { primary, overflow };
}

export function renderStageBoard(container, state, callbacks) {
  destroyMap();
  container.replaceChildren();

  const {
    stage,
    user,
    trip,
    legs = [],
    decisions = [],
    artifacts = [],
    scheduleItems = [],
    days = [],
    activeArtifactId = "",
    viewMode = "list",
    boardSort = "default",
    boardSortDir = "descending",
    boardHideNo = false,
    boardExpandedOptId = "",
    checklistHideChecked = false,
  } = state;
  const isAdmin = user?.role === "admin";
  const stageMeta = {
    destinations: {
      title: "1. Destinations & Multi-Leg Routes",
      subtitle: "Compare destinations or routes, vote, and lock stops.",
      defaultTemplate: "destination_comparison",
    },
    flights: {
      title: "2. Flights & Inter-City Transit",
      subtitle: "Compare flights, trains, and transfers, then save chosen legs.",
      defaultTemplate: "flight_transit_matrix",
    },
    accommodations: {
      title: "3. Accommodations & Neighborhoods",
      subtitle: "Compare stays and lock lodging for each stop.",
      defaultTemplate: "stay_comparison",
    },
    schedule: {
      title: "Stage Boards",
      subtitle: "Shortlists, day proposals, and prep checklists.",
      defaultTemplate: "activity_food_shortlist",
    },
  }[stage] || { title: "Stage Board", subtitle: "", defaultTemplate: "destination_comparison" };

  const stageDecisions = decisions.filter((d) => d.stage === stage);
  const stageArtifacts = artifacts.filter((a) => a.stage === stage);
  const activeArt =
    stageArtifacts.find((a) => a.id === activeArtifactId)
    || stageArtifacts[0]
    || null;

  // Stage Header
  container.append(
    el("section", { className: "stage-header-card" },
      el("div", {},
        el("h2", { textContent: stageMeta.title }),
        el("div", { className: "muted-small", textContent: stageMeta.subtitle }),
      ),
      el("div", { className: "stage-header-actions" },
        el("button", {
          type: "button",
          className: "btn btn-primary btn-sm btn-ai",
          onClick: () => callbacks.openGenerateArtifact({ stage, templateType: stageMeta.defaultTemplate }),
        }, makeRobotIcon(), el("span", { textContent: "Generate Board" })),
        isAdmin
          ? el("button", {
              type: "button",
              className: "btn btn-sm",
              textContent: "+ Save Manual Decision",
              onClick: () => callbacks.openDecisionDialog({ stage }),
            })
          : null,
      ),
    ),
  );

  // Legs summary strip (helpful on destinations, flights, accommodations)
  if (legs.length || isAdmin) {
    const legRow = el("section", { className: "legs-strip legs-strip-board", "aria-label": "Trip stops" });
    const legHeaderRow = el("div", { className: "legs-strip-head" },
      el("span", { className: "legs-strip-label", textContent: "Trip stops" }),
      isAdmin
        ? el("button", {
            type: "button",
            className: "text-btn legs-add-btn",
            onClick: () => callbacks.openLegDialog(null),
          }, tbIcon("plus", "sm"), el("span", { textContent: "Add Stop" }))
        : null,
    );
    const legList = el("div", { className: "legs-pill-list" });
    legs.forEach((leg, idx) => {
      const range = formatDateRange(leg.start_date, leg.end_date);
      const dateText = range || (leg.nights ? `${leg.nights}n` : "");
      const swapLegs = (dir) => {
        const nextIdx = idx + dir;
        if (nextIdx < 0 || nextIdx >= legs.length) return;
        const ids = legs.map((l) => l.id);
        [ids[idx], ids[nextIdx]] = [ids[nextIdx], ids[idx]];
        callbacks.reorderLegs(ids);
      };
      const controls = isAdmin
        ? el("div", { className: "leg-pill-controls" },
            legs.length > 1
              ? el("button", {
                  type: "button",
                  className: "order-btn",
                  title: "Move stop earlier",
                  "aria-label": `Move ${leg.name} earlier`,
                  disabled: idx === 0,
                  onClick: () => swapLegs(-1),
                }, makeUiIcon("arrow-left"))
              : null,
            legs.length > 1
              ? el("button", {
                  type: "button",
                  className: "order-btn",
                  title: "Move stop later",
                  "aria-label": `Move ${leg.name} later`,
                  disabled: idx === legs.length - 1,
                  onClick: () => swapLegs(1),
                }, makeUiIcon("arrow-right"))
              : null,
            el("button", {
              type: "button",
              className: "btn-icon btn-icon-ghost leg-edit-btn",
              title: "Edit stop",
              "aria-label": `Edit ${leg.name}`,
              onClick: () => callbacks.openLegDialog(leg),
            }, tbIcon("edit", "sm")),
          )
        : null;
      legList.append(
        el("div", { className: "leg-pill" },
          el("div", { className: "leg-pill-info" },
            el("strong", { className: "leg-pill-name", textContent: leg.name }),
            dateText
              ? el("span", { className: "leg-pill-dates muted-small num", textContent: dateText })
              : null,
          ),
          controls,
        ),
      );
    });
    legRow.append(legHeaderRow);
    if (legList.childElementCount) legRow.append(legList);
    container.append(legRow);
  }

  // Locked Decisions Strip
  if (stageDecisions.length) {
    const strip = el("section", { className: "decisions-strip" });
    const legById = Object.fromEntries(legs.map((l) => [l.id, l]));
    for (const dec of stageDecisions) {
      const leg = legById[dec.leg_id];
      const det = dec.details || {};
      const mapUrl = (det.address || (typeof det.lat === "number" && typeof det.lng === "number"))
        ? googleMapsUrl({ name: dec.title, address: det.address, lat: det.lat, lng: det.lng })
        : "";
      const statusTone = dec.booking_status === "to_book" ? "warm" : "ok";
      const statusLabel = formatBookingStatusLabel(dec.booking_status) || "Decided";
      const badges = el("div", { className: "decision-badges" },
        el("span", { className: `tag-chip ${statusTone}` },
          tbIcon("check", "sm"),
          el("span", { textContent: statusLabel }),
        ),
        leg ? el("span", { className: "tag-chip", textContent: leg.name }) : null,
        dec.estimated_cost ? el("span", { className: "tag-chip num", textContent: formatMoney(dec.estimated_cost, dec.currency) }) : null,
        dec.confirmation_code
          ? makeCopyTagButton({
              value: dec.confirmation_code,
              display: `Conf: ${dec.confirmation_code}`,
              ariaLabel: `Copy confirmation code ${dec.confirmation_code}`,
              toastLabel: "confirmation code",
              callbacks,
            })
          : null,
      );
      const { primary: decPrimary, overflow: decOverflow } = buildDecisionCardActions(dec, {
        tripId: trip?.id || "",
        mapUrl,
        isAdmin,
        callbacks,
      });
      const hasDecActions = decPrimary.length > 0 || decOverflow.length > 0;
      strip.append(
        el("article", { className: `decision-banner${hasDecActions ? " has-card-actions" : ""}` },
          el("div", { className: "decision-banner-body" },
            badges,
            el("h3", { className: "decision-title", textContent: dec.title }),
            dec.summary ? el("div", { className: "muted-small decision-summary", textContent: dec.summary }) : null,
            det.address ? makeCopyAddressButton({ value: det.address, label: "address", callbacks }) : null,
          ),
          hasDecActions
            ? createCardActions({
                ariaLabel: `Actions for ${dec.title}`,
                moreLabel: `More actions for ${dec.title}`,
                primary: decPrimary,
                overflow: decOverflow,
              })
            : null,
        ),
      );
    }
    container.append(strip);
  }

  // Artifact tabs if any exist in this stage
  if (stageArtifacts.length) {
    const tabBar = el("div", { className: "board-tabs" });
    for (const art of stageArtifacts) {
      tabBar.append(
        el("button", {
          type: "button",
          className: `board-tab ${activeArt && art.id === activeArt.id ? "active" : ""}`,
          title: `${art.title} (v${art.version})`,
          onClick: () => callbacks.selectArtifact(art.id),
        }, el("span", { textContent: `${art.title} (v${art.version})` })),
      );
    }
    container.append(tabBar);
  }

  if (!activeArt) {
    container.append(
      el("div", { className: "stage-header-card" },
        el("div", {},
          el("strong", { textContent: "No boards yet" }),
          el("p", { className: "muted-small", textContent: "Generate a board or ask in chat to compare options here." }),
        ),
        el("button", {
          type: "button",
          className: "btn btn-primary btn-sm btn-ai",
          onClick: () => callbacks.openGenerateArtifact({ stage, templateType: stageMeta.defaultTemplate }),
        }, makeRobotIcon(), el("span", { textContent: "Generate Board" })),
      ),
    );
    return;
  }

  renderArtifactDetail(container, activeArt, {
    user,
    trip,
    legs,
    decisions,
    scheduleItems,
    days,
    viewMode,
    boardSort,
    boardSortDir,
    boardHideNo,
    boardExpandedOptId,
    checklistHideChecked,
    callbacks,
  });
}

/**
 * @param {HTMLElement} container
 * @param {any} artifact
 * @param {{
 *   user: any,
 *   trip?: any,
 *   legs?: any[],
 *   decisions: any,
 *   scheduleItems?: any[],
 *   days?: any[],
 *   viewMode: any,
 *   boardSort?: string,
 *   boardSortDir?: string,
 *   boardHideNo?: boolean,
 *   boardExpandedOptId?: string,
 *   checklistHideChecked?: boolean,
 *   callbacks: any,
 * }} opts
 */
export function renderArtifactDetail(
  container,
  artifact,
  {
    user,
    decisions,
    scheduleItems = [],
    days = [],
    viewMode = "list",
    boardSort = "default",
    boardSortDir = "descending",
    boardHideNo = false,
    boardExpandedOptId = "",
    checklistHideChecked = false,
    callbacks,
  },
) {
  const isAdmin = user?.role === "admin";
  const tpl = artifact.template_type;
  const data = artifact.data || {};
  const canDeleteArt = isAdmin || artifact.created_by_email === user?.email;
  const hasMap = ["destination_comparison", "route_options", "stay_comparison", "activity_food_shortlist", "day_plan_proposal"].includes(tpl);
  const hasMatrix = MATRIX_TEMPLATES.has(tpl);
  const effectiveViewMode =
    viewMode === "map" && hasMap
      ? "map"
      : (viewMode === "matrix" && hasMatrix ? "matrix" : "list");

  let viewSwitcher = null;
  if (hasMatrix || hasMap) {
    viewSwitcher = el("div", { className: "tb-segmented board-view-segmented", role: "group", "aria-label": "Board layout" },
      el("button", {
        type: "button",
        "aria-pressed": String(effectiveViewMode === "list"),
        onClick: () => callbacks.toggleViewMode("list"),
      }, el("span", { textContent: "Cards" })),
      hasMatrix
        ? el("button", {
            type: "button",
            "aria-pressed": String(effectiveViewMode === "matrix"),
            onClick: () => callbacks.toggleViewMode("matrix"),
          }, el("span", { textContent: "Matrix" }))
        : null,
      hasMap
        ? el("button", {
            type: "button",
            "aria-pressed": String(effectiveViewMode === "map"),
            onClick: () => callbacks.toggleViewMode("map"),
          }, el("span", { textContent: "Map" }))
        : null,
    );
  }

  // Board header card (canonical flush .tb-card-actions layout)
  const { primary: boardPrimary, overflow: boardOverflow } = buildBoardHeaderActions(artifact, {
    canDelete: canDeleteArt,
    callbacks,
  });
  const toolbar = el("section", { className: "board-header-card has-card-actions" },
    el("div", { className: "board-header-body" },
      el("div", { className: "board-header-copy" },
        el("h2", { textContent: artifact.title }),
        el("div", { className: "muted-small", textContent: artifact.summary || `${tpl.replaceAll("_", " ")} · v${artifact.version}` }),
      ),
      viewSwitcher,
    ),
    createCardActions({
      ariaLabel: `Actions for ${artifact.title}`,
      moreLabel: `More actions for ${artifact.title}`,
      primary: boardPrimary,
      overflow: boardOverflow,
    }),
  );
  container.append(toolbar);

  // Group comments & approvals by option_id
  const commentsByOpt = new Map();
  for (const cm of artifact.comments || []) {
    const key = cm.option_id || "";
    if (!commentsByOpt.has(key)) commentsByOpt.set(key, []);
    commentsByOpt.get(key).push(cm);
  }
  const approvalsByOpt = new Map();
  for (const ap of artifact.approvals || []) {
    const key = ap.option_id || "";
    if (!approvalsByOpt.has(key)) approvalsByOpt.set(key, []);
    approvalsByOpt.get(key).push(ap);
  }

  const decidedOptionIds = new Set(
    (decisions || []).filter((d) => d.artifact_id === artifact.id && d.option_id).map((d) => d.option_id),
  );

  // Day-plan proposal map (options-based boards filter options first before rendering map)
  if (tpl === "day_plan_proposal" && hasMap && effectiveViewMode === "map") {
    const mapPanel = el("div", { className: "map-panel" });
    container.append(mapPanel);
    const { points, polylines } = buildMapPointsForArtifact(artifact);
    renderLeafletMap(mapPanel, points, { polylines });
  }

  // Render template body
  if (tpl === "prep_checklist") {
    const groups = data.groups || [];
    let totalItems = 0;
    let doneItems = 0;
    for (const grp of groups) {
      for (const item of grp.items || []) {
        totalItems += 1;
        if (item.checked) doneItems += 1;
      }
    }
    const pct = totalItems ? Math.round((doneItems / totalItems) * 100) : 0;
    const isComplete = totalItems > 0 && doneItems === totalItems;

    const progressEl = el("progress", {
      className: `checklist-progress ${isComplete ? "is-complete" : ""}`,
      max: String(Math.max(1, totalItems)),
      value: String(doneItems),
      "aria-label": "Checklist completion progress",
    });

    container.append(
      el("section", { className: "checklist-progress-card" },
        el("div", { className: "checklist-progress-head" },
          el("div", { className: "meta-row", style: "align-items:center" },
            el("span", {
              className: `tag-chip num ${isComplete ? "ok" : ""}`,
              textContent: `${doneItems}/${totalItems} Checked (${pct}%)`,
            }),
            totalItems > 0 && doneItems < totalItems
              ? el("span", { className: "muted-small num", textContent: `${totalItems - doneItems} remaining` })
              : null,
          ),
          el("button", {
            type: "button",
            className: `filter-pill ${checklistHideChecked ? "active" : ""}`,
            "aria-pressed": String(Boolean(checklistHideChecked)),
            textContent: checklistHideChecked ? `Showing Unchecked (${totalItems - doneItems})` : "Hide Checked",
            onClick: () => callbacks.toggleChecklistHideChecked?.(),
          }),
        ),
        progressEl,
      ),
    );

    let visibleItemCount = 0;
    for (const grp of groups) {
      const grpItems = grp.items || [];
      const grpDone = grpItems.filter((it) => it.checked).length;
      const shownItems = checklistHideChecked ? grpItems.filter((it) => !it.checked) : grpItems;
      if (checklistHideChecked && !shownItems.length) continue;

      const card = el("section", { className: "option-card" },
        el("div", { className: "checklist-group-head" },
          el("h3", { textContent: grp.name }),
          el("span", {
            className: `tag-chip num ${grpItems.length > 0 && grpDone === grpItems.length ? "ok" : ""}`,
            textContent: `${grpDone}/${grpItems.length}`,
          }),
        ),
      );
      for (const item of shownItems) {
        visibleItemCount += 1;
        const chk = el("input", {
          type: "checkbox",
          checked: item.checked,
          onChange: () => callbacks.toggleChecklistItem(artifact, grp.id, item.id, !item.checked),
        });
        const rowMoreBtn = createOverflowButton({
          ariaLabel: `Actions for ${item.text}`,
          title: "Edit or remove checklist item",
          size: "sm",
          items: [
            {
              label: "Edit",
              icon: "edit",
              onSelect: () => callbacks.openManualOptionDialog(artifact, { groupId: grp.id, item }),
            },
            { divider: true },
            {
              label: "Remove",
              icon: "trash",
              tone: "danger",
              onSelect: () => callbacks.deleteChecklistItem(artifact, grp.id, item),
            },
          ],
        });
        card.append(
          el("div", { className: "checklist-row-wrap" },
            el("label", { className: "member-check-row", style: "cursor:pointer" },
              chk,
              el("div", { style: "flex:1" },
                el("div", {
                  style: item.checked ? "text-decoration:line-through;opacity:0.65" : "",
                  textContent: item.text,
                }),
                (item.due_timing || item.notes)
                  ? el("div", { className: "muted-small", textContent: [item.due_timing, item.notes].filter(Boolean).join(" · ") })
                  : null,
              ),
              item.link
                ? el("a", { className: "tag-chip", href: item.link, target: "_blank", rel: "noopener noreferrer" }, el("span", { textContent: "Link" }), makeUiIcon("arrow-up-right"))
                : null,
            ),
            rowMoreBtn,
          ),
        );
      }
      container.append(card);
    }

    if (checklistHideChecked && totalItems > 0 && visibleItemCount === 0) {
      container.append(
        el("section", { className: "option-card all-scheduled-card" },
          el("div", { className: "option-head", style: "align-items:center" },
            el("div", {},
              el("strong", { className: "inline-icon-link" }, tbIcon("check", "sm"), el("span", { textContent: `All ${totalItems} items checked.` })),
            ),
            el("button", {
              type: "button",
              className: "btn btn-sm",
              textContent: "Show all items",
              onClick: () => callbacks.toggleChecklistHideChecked?.(),
            }),
          ),
        ),
      );
    }
  } else if (tpl === "day_plan_proposal") {
    const days = data.days || [];
    const applyAllRow = el("div", { className: "stage-header-actions" },
      el("button", {
        type: "button",
        className: "btn btn-primary btn-sm",
        textContent: "Apply All Days to Schedule (Keep Booked)",
        onClick: () => callbacks.applyProposal(artifact.id, "", true),
      }),
    );
    container.append(applyAllRow);

    for (const day of days) {
      const card = el("section", { className: "schedule-day-card" },
        el("div", { className: "schedule-day-head" },
          el("div", {},
            el("strong", { textContent: day.day_label || (day.day_date ? formatPlainDate(day.day_date) : `Day ${day.day_index}`) }),
            day.theme ? el("div", { className: "muted-small", textContent: day.theme }) : null,
          ),
          el("div", { className: "stage-header-actions" },
            day.leg_name ? el("span", { className: "tag-chip", textContent: day.leg_name }) : null,
            el("button", {
              type: "button",
              className: "btn btn-sm",
              textContent: "+ Apply Day to Schedule",
              onClick: () => callbacks.applyProposal(artifact.id, day.id, false),
            }),
          ),
        ),
      );
      const body = el("div", { className: "schedule-day-body" });
      for (const blk of day.blocks || []) {
        const approvers = approvalsByOpt.get(blk.id) || [];
        const cmts = commentsByOpt.get(blk.id) || [];
        const linkedBlk = findLinkedScheduleItem(artifact.id, blk, scheduleItems);
        const hasBlkPlace = Boolean(
          blk.address || blk.location_name || (typeof blk.lat === "number" && typeof blk.lng === "number"),
        );
        const gurl = hasBlkPlace
          ? googleMapsUrl({
              name: blk.location_name || blk.title,
              address: blk.address || day.leg_name || "",
              lat: blk.lat,
              lng: blk.lng,
            })
          : "";
        body.append(
          el("article", { className: "sched-item-card" },
            el("div", { className: "sched-item-top" },
              el("div", { className: "meta-row", style: "align-items:center" },
                el("span", { className: "tag-chip num", textContent: blk.start_time || formatTimeSlotLabel(blk.time_slot || "anytime") }),
                el("strong", { textContent: blk.title }),
                linkedBlk
                  ? el("span", {
                      className: `tag-chip ${linkedBlk.booking_status === "booked" ? "ok" : ""}`,
                    }, tbIcon("check", "sm"), el("span", { textContent: linkedBlk.booking_status === "booked" ? "Booked" : "On Schedule" }))
                  : null,
              ),
              el("div", { className: "option-actions" },
                renderVoteControls({
                  approvals: approvers,
                  currentUser: user,
                  compact: true,
                  onVote: (v) => callbacks.toggleApproval(artifact.id, blk.id, v),
                }),
                gurl ? el("a", { className: "tag-chip", href: gurl, target: "_blank", rel: "noopener noreferrer" }, el("span", { textContent: "Google Maps" }), makeUiIcon("arrow-up-right")) : null,
              ),
            ),
            blk.address ? makeCopyAddressButton({ value: blk.address, display: [blk.location_name, blk.address].filter(Boolean).join(" · "), label: "address", callbacks }) : null,
            blk.notes ? el("div", { className: "muted-small", textContent: blk.notes }) : null,
            approvers.length ? renderVoteSummary(approvers) : null,
            renderCommentsBlock({
              comments: cmts,
              currentUser: user,
              placeholder: "Comment on this stop...",
              onSubmit: (txt) => callbacks.addComment(artifact.id, blk.id, txt),
              onDelete: (cid) => callbacks.deleteComment(artifact.id, cid),
            }),
          ),
        );
      }
      card.append(body);
      container.append(card);
    }
  } else {
    // Options-based boards (destination_comparison, route_options, flight_transit_matrix, stay_comparison, activity_food_shortlist)
    const {
      allOptions,
      activeOptions,
      handledShortlist,
      leaderOpt,
      leaderVotes,
      noVetoCount,
      visibleOptions,
    } = partitionBoardOptions(artifact, {
      approvalsByOpt,
      scheduleItems,
      boardSort,
      boardSortDir,
      boardHideNo,
    });

    if (tpl === "activity_food_shortlist" && !activeOptions.length && handledShortlist.length) {
      container.append(
        el("section", { className: "option-card all-scheduled-card" },
          el("div", { className: "option-head", style: "align-items:center" },
            el("div", {},
              el("strong", { className: "inline-icon-link" }, tbIcon("check", "sm"), el("span", { textContent: "All shortlist items scheduled" })),
              el("div", {
                className: "muted-small",
                textContent: `${handledShortlist.length} item${handledShortlist.length === 1 ? "" : "s"} in Timeline or Ideas Pool.`,
              }),
            ),
            el("button", {
              type: "button",
              className: "btn btn-primary btn-sm",
              onClick: () => callbacks.setScheduleSubTab("timeline"),
            }, el("span", { textContent: "Open Timeline" }), makeUiIcon("arrow-right")),
          ),
        ),
      );
    }

    let matrixSortSelect = null;
    let matrixController = null;
    let reorderMatrixRows = null;

    if (activeOptions.length >= 2) {
      const sortOptionDefs = [
        { value: "default", label: "Sort: Board Order" },
        { value: "consensus", label: "Sort: Group Consensus" },
      ];
      if (tpl === "route_options") {
        sortOptionDefs.push({ value: "metric", label: "Sort: Shortest Route" });
      } else {
        sortOptionDefs.push({ value: "price", label: "Sort: Lowest Price" });
        const metricSortLabels = {
          flight_transit_matrix: "Sort: Shortest Duration",
          stay_comparison: "Sort: Lowest Total",
          destination_comparison: "Sort: Shortest Flight",
          activity_food_shortlist: "Sort: Reservation",
        };
        if (metricSortLabels[tpl]) {
          sortOptionDefs.push({ value: "metric", label: metricSortLabels[tpl] });
        }
      }
      matrixSortSelect = el("select", {
        className: "select-sm board-sort-select",
        "aria-label": "Sort board options",
        onChange: (ev) => {
          const val = ev.target.value;
          const nextDir = val === "consensus" ? "descending" : "ascending";
          if (effectiveViewMode === "matrix" && matrixController && val !== "default") {
            matrixController.sortBy(val, nextDir);
          } else if (effectiveViewMode === "matrix" && reorderMatrixRows && val === "default") {
            callbacks.setBoardSort?.("default", "ascending", { rerender: false });
            reorderMatrixRows("default", "ascending", { resetHeaders: true });
          } else {
            callbacks.setBoardSort?.(val, nextDir);
          }
        },
      },
        ...sortOptionDefs.map((optDef) => el("option", { value: optDef.value, textContent: optDef.label })),
      );
      matrixSortSelect.value = sortOptionDefs.some((o) => o.value === boardSort)
        ? boardSort
        : "default";

      const hideNoChip = el("button", {
        type: "button",
        className: "tb-chip board-hide-no-chip",
        "aria-pressed": String(Boolean(boardHideNo)),
        onClick: () => callbacks.toggleBoardHideNo?.(),
      },
        el("span", { className: "badge-dot", "aria-hidden": "true" }),
        el("span", { className: "num", textContent: `Hide "No" (${noVetoCount})` }),
      );

      const leaderTitle = leaderOpt ? (leaderOpt.name || leaderOpt.title || leaderOpt.route_label || leaderOpt.id) : "";
      const leaderBadge = leaderOpt && leaderVotes
        ? el("span", { className: "tb-badge pill-accent num board-leader-badge" },
            el("span", { className: "badge-dot", "aria-hidden": "true" }),
            el("span", { textContent: `Leader: ${leaderTitle} (${leaderVotes.yesCount} Yes)` }),
          )
        : null;

      container.append(
        el("div", { className: "board-compare-toolbar" },
          el("div", { className: "board-compare-toolbar-group" },
            matrixSortSelect,
            hideNoChip,
          ),
          leaderBadge ? el("div", { className: "board-compare-toolbar-group" }, leaderBadge) : null,
        ),
      );
    }

    if (hasMap && effectiveViewMode === "map") {
      const mapPanel = el("div", { className: "map-panel" });
      container.append(mapPanel);
      const { points, polylines } = buildMapPointsForArtifact(artifact, visibleOptions);
      let emptyText = "";
      if (boardHideNo && activeOptions.length > 0 && !visibleOptions.length) {
        emptyText = 'No map pins shown — all options are hidden by Hide "No".';
      } else if (tpl === "activity_food_shortlist" && allOptions.length > 0 && !activeOptions.length) {
        emptyText = "All shortlist places are already scheduled or in the Ideas Pool.";
      }
      renderLeafletMap(mapPanel, points, { polylines, emptyText });
    }

    if (boardHideNo && activeOptions.length > 0 && !visibleOptions.length) {
      container.append(
        el("section", { className: "option-card" },
          el("div", { className: "option-head", style: "align-items:center" },
            el("div", {},
              el("strong", { textContent: "All options have a \"No\" vote" }),
              el("div", { className: "muted-small", textContent: `${activeOptions.length} hidden by the Hide "No" filter.` }),
            ),
            el("button", {
              type: "button",
              className: "btn btn-sm",
              textContent: "Show all options",
              onClick: () => callbacks.toggleBoardHideNo?.(),
            }),
          ),
        ),
      );
    } else if (effectiveViewMode === "matrix" && visibleOptions.length) {
      const cols = getMatrixColumnsForTemplate(tpl);
      const tableId = `board-matrix-${artifact.id}`;
      const captionId = `board-matrix-caption-${artifact.id}`;

      const buildOptionDetailCellContent = (opt, titleText, cmts, approvers = []) => {
        const pros = opt.pros || opt.highlights || [];
        const cons = opt.cons || opt.tradeoffs || [];
        const placeAddress = opt.address || [opt.neighborhood, opt.country].filter(Boolean).join(", ");
        const hasOptionPlace = Boolean(
          placeAddress || (typeof opt.lat === "number" && typeof opt.lng === "number"),
        );
        const gurl = hasOptionPlace
          ? googleMapsUrl({ name: titleText, address: placeAddress, lat: opt.lat, lng: opt.lng })
          : "";

        const askSlot = el("div", { className: "quick-ask-slot" });
        const toggleOptionAsk = () => {
          if (askSlot.childElementCount) {
            askSlot.replaceChildren();
            return;
          }
          askSlot.replaceChildren(
            renderQuickAskBox({
              placeholder: "Ask about this option…",
              presets: [
                {
                  label: "Deep-dive details",
                  prompt: `Give a concise practical deep-dive on "${titleText}" from our "${artifact.title}" board (logistics, hidden tradeoffs, best time/neighborhood, and whether it fits our constraints).`,
                },
                {
                  label: "Swap for alternative",
                  prompt: `In "${artifact.title}" (artifacts/${artifact.slug}/data.json), replace "${titleText}" (id: "${opt.id}") with a better-fitting alternative while keeping all other options and their IDs unchanged.`,
                },
              ],
              onCancel: () => askSlot.replaceChildren(),
              onAsk: (q) => callbacks.sendQuickPrompt(
                `Regarding "${titleText}" (option id "${opt.id}" on board "${artifact.title}", artifacts/${artifact.slug}/data.json): ${q}`,
                { artifact },
              ),
            }),
          );
        };

        const detailGrid = el("div", { className: "matrix-detail-grid" });
        if (pros.length) {
          detailGrid.append(
            el("div", {},
              el("div", { className: "pros-title", textContent: "Highlights" }),
              el("ul", { className: "matrix-detail-list" }, ...pros.map((p) => el("li", { textContent: p }))),
            ),
          );
        }
        if (cons.length) {
          detailGrid.append(
            el("div", {},
              el("div", { className: "cons-title", textContent: "Tradeoffs" }),
              el("ul", { className: "matrix-detail-list" }, ...cons.map((c) => el("li", { textContent: c }))),
            ),
          );
        }

        const extraCol = el("div", { className: "matrix-detail-meta" });
        if (opt.tagline || opt.summary || opt.why_go || opt.notes || opt.tips) {
          extraCol.append(
            el("div", {
              className: "muted-small",
              textContent: [opt.tagline || opt.summary || opt.why_go, opt.notes, opt.tips].filter(Boolean).join(" · "),
            }),
          );
        }
        if (tpl === "route_options" && (opt.legs || []).length) {
          const ul = el("ul", { className: "route-legs-list" });
          for (const leg of opt.legs) {
            ul.append(
              el("li", { className: "route-leg-row" },
                el("strong", { textContent: `${leg.name} (${leg.nights}n)` }),
                leg.transit_from_prev ? el("span", { className: "muted-small", textContent: ` · ${leg.transit_from_prev}` }) : null,
              ),
            );
          }
          extraCol.append(ul);
        }
        if (opt.address) {
          extraCol.append(makeCopyAddressButton({ value: opt.address, label: "address", callbacks }));
        }
        const linksRow = el("div", { className: "meta-row" });
        if (tpl !== "flight_transit_matrix" && tpl !== "route_options" && gurl) {
          linksRow.append(el("a", { className: "tag-chip", href: gurl, target: "_blank", rel: "noopener noreferrer" }, el("span", { textContent: "Google Maps" }), makeUiIcon("arrow-up-right")));
        }
        if (opt.booking_url) {
          linksRow.append(el("a", { className: "tag-chip", href: opt.booking_url, target: "_blank", rel: "noopener noreferrer" }, el("span", { textContent: "Check / Book" }), makeUiIcon("arrow-up-right")));
        }
        for (const lk of opt.links || []) {
          linksRow.append(el("a", { className: "tag-chip", href: lk.url, target: "_blank", rel: "noopener noreferrer" }, el("span", { textContent: lk.label }), makeUiIcon("arrow-up-right")));
        }
        if (linksRow.childElementCount) extraCol.append(linksRow);

        const rowMgmt = el("div", { className: "option-actions" },
          el("button", {
            type: "button",
            className: "btn btn-ai btn-sm",
            title: `Ask AI about ${titleText}`,
            onClick: toggleOptionAsk,
          }, makeRobotIcon(), el("span", { textContent: "Ask AI" })),
          createOverflowButton({
            ariaLabel: `More actions for ${titleText}`,
            title: "Edit or remove option",
            size: "sm",
            items: [
              {
                label: "Edit",
                icon: "edit",
                onSelect: () => callbacks.openManualOptionDialog(artifact, { option: opt }),
              },
              { divider: true },
              {
                label: "Remove",
                icon: "trash",
                tone: "danger",
                onSelect: () => callbacks.deleteBoardOption(artifact, opt),
              },
            ],
          }),
        );
        extraCol.append(rowMgmt, askSlot);
        detailGrid.append(extraCol);

        return el("div", { className: "matrix-detail-body" },
          el("div", { className: "matrix-detail-votes-row" },
            renderVoteControls({
              approvals: approvers,
              currentUser: user,
              compact: false,
              onVote: (v) => callbacks.toggleApproval(artifact.id, opt.id, v),
            }),
            renderVoteSummary(approvers, { emptyText: "No votes yet" }),
          ),
          detailGrid,
          renderCommentsBlock({
            comments: cmts,
            currentUser: user,
            placeholder: "Comment on this option...",
            onSubmit: (txt) => callbacks.addComment(artifact.id, opt.id, txt),
            onDelete: (cid) => callbacks.deleteComment(artifact.id, cid),
          }),
        );
      };

      const renderMatrixCells = (opt) => {
        if (tpl === "flight_transit_matrix") {
          const timeText = opt.depart_time || opt.arrive_time
            ? `${opt.depart_time || ""} → ${opt.arrive_time || ""}`.trim()
            : "—";
          return {
            sub: [opt.direction_or_leg, opt.carrier, opt.mode ? formatBadgeTitleCase(opt.mode) : ""].filter(Boolean).join(" · "),
            col2Main: timeText,
            col2Sub: opt.notes || "",
            col2Num: true,
            col3Main: opt.duration || "—",
            col3Sub: opt.stops ? formatBadgeTitleCase(opt.stops) : "",
            col3Val: extractOptionSecondaryMetric(opt, tpl),
            col4Main: opt.estimated_price !== null && opt.estimated_price !== undefined ? formatMoney(opt.estimated_price, opt.currency) : "—",
            col4Sub: opt.currency || "",
            col4Val: extractOptionPrice(opt, tpl),
          };
        }
        if (tpl === "stay_comparison") {
          return {
            sub: [opt.neighborhood, opt.stay_type].filter(Boolean).join(" · "),
            col2Main: opt.cancellation_policy || "—",
            col2Sub: opt.address || "",
            col2Num: false,
            col3Main: opt.total_estimate !== null && opt.total_estimate !== undefined ? formatMoney(opt.total_estimate, opt.currency) : "—",
            col3Sub: opt.total_estimate ? "Est. total" : "",
            col3Val: extractOptionSecondaryMetric(opt, tpl),
            col4Main: opt.nightly_rate !== null && opt.nightly_rate !== undefined ? `${formatMoney(opt.nightly_rate, opt.currency)}/nt` : "—",
            col4Sub: opt.notes || "",
            col4Val: extractOptionPrice(opt, tpl),
          };
        }
        if (tpl === "destination_comparison") {
          return {
            sub: [opt.country, opt.tagline].filter(Boolean).join(" · "),
            col2Main: opt.weather_summary || "—",
            col2Sub: (opt.best_for || []).slice(0, 3).join(" · "),
            col2Num: false,
            col3Main: opt.estimated_flight_time || "—",
            col3Sub: "",
            col3Val: extractOptionSecondaryMetric(opt, tpl),
            col4Main: opt.estimated_budget_pp || "—",
            col4Sub: opt.suggested_days ? `${opt.suggested_days} days` : "",
            col4Val: extractOptionPrice(opt, tpl),
          };
        }
        if (tpl === "route_options") {
          const legsLine = (opt.legs || []).map((l) => `${l.name} (${l.nights}n)`).join(" → ") || "—";
          return {
            sub: opt.summary || "",
            col2Main: legsLine,
            col2Sub: "",
            col2Num: false,
            col3Main: opt.total_days ? `${opt.total_days}d` : "—",
            col3Sub: `${(opt.legs || []).length} stop${(opt.legs || []).length === 1 ? "" : "s"}`,
            col3Val: extractOptionSecondaryMetric(opt, tpl),
            col4Main: opt.pacing ? formatBadgeTitleCase(opt.pacing) : "—",
            col4Sub: "",
            col4Val: null,
          };
        }
        return {
          sub: opt.neighborhood || "",
          col2Main: formatCategoryLabel(opt.category || "sight"),
          col2Sub: [
            opt.best_time && opt.best_time !== "anytime" ? formatTimeSlotLabel(opt.best_time) : "",
            opt.duration_hours ? `${opt.duration_hours}h` : "",
          ].filter(Boolean).join(" · "),
          col2Num: false,
          col3Main: opt.reservation_needed ? "Reserve" : "Flexible",
          col3Sub: opt.tips || "",
          col3Val: extractOptionSecondaryMetric(opt, tpl),
          col4Main: opt.estimated_cost !== null && opt.estimated_cost !== undefined ? formatMoney(opt.estimated_cost, opt.currency) : "—",
          col4Sub: opt.why_go || "",
          col4Val: extractOptionPrice(opt, tpl),
        };
      };

      const wrap = el("div", {
        className: "tb-table-wrapper stackable board-matrix-wrap",
        tabindex: "0",
        role: "region",
        "aria-labelledby": captionId,
      });
      const table = el("table", { id: tableId, className: "board-matrix-table" });
      table.append(
        el("caption", {
          id: captionId,
          textContent: `${visibleOptions.length} of ${activeOptions.length} option${activeOptions.length === 1 ? "" : "s"} · Expand any row for tradeoffs and comments`,
        }),
      );

      const headTr = el("tr");
      for (const col of cols) {
        if (col.sortable) {
          const thAttrs = {
            scope: "col",
            className: col.numeric ? "num" : "",
            "data-sort-key": col.sortKey,
            "data-sort-type": col.sortType,
            "data-sort-default": col.defaultDir || "ascending",
          };
          if (boardSort === col.sortKey) {
            thAttrs["aria-sort"] = boardSortDir === "ascending" ? "ascending" : "descending";
          }
          headTr.append(
            el("th", thAttrs,
              el("button", {
                type: "button",
                className: "tb-sort-btn",
                commandfor: tableId,
                command: "--sort",
                "data-sort-key": col.sortKey,
              }, el("span", { textContent: col.label })),
            ),
          );
        } else {
          headTr.append(el("th", { scope: "col", textContent: col.label }));
        }
      }
      table.append(el("thead", {}, headTr));

      const tbody = el("tbody");
      /** @type {Map<string, { optRow: HTMLTableRowElement, detailRow: HTMLTableRowElement | null }>} */
      const rowPairsById = new Map();

      for (const opt of visibleOptions) {
        const approvers = approvalsByOpt.get(opt.id) || [];
        const voteSum = summarizeOptionVotes(approvers);
        const cmts = commentsByOpt.get(opt.id) || [];
        const isDecided = decidedOptionIds.has(opt.id);
        const isLeader = Boolean(leaderOpt && leaderOpt.id === opt.id);
        const isVetoed = voteSum.noCount > 0;
        const isExpanded = boardExpandedOptId === opt.id;
        const titleText = opt.name || opt.title || opt.route_label || opt.id;
        const cells = renderMatrixCells(opt);

        const rowTr = el("tr", {
          className: `matrix-opt-row${isLeader ? " is-leader" : ""}${isVetoed ? " is-vetoed" : ""}${isDecided ? " is-decided" : ""}`,
          "data-opt-id": opt.id,
        });

        const titleRow = el("div", { className: "matrix-title-row" },
          el("span", { className: "matrix-opt-title", textContent: titleText }),
          isLeader
            ? el("span", { className: "tb-badge pill-accent" },
                el("span", { className: "badge-dot", "aria-hidden": "true" }),
                el("span", { textContent: "Top" }),
              )
            : null,
          isDecided
            ? el("span", { className: "tb-badge pill-ok" }, tbIcon("check", "sm"), el("span", { textContent: "Saved" }))
            : null,
        );

        const compactVoteText = voteSum.yesCount
          ? `${voteSum.yesCount} Yes`
          : (voteSum.maybeCount
              ? `${voteSum.maybeCount} Maybe`
              : (voteSum.noCount ? `${voteSum.noCount} No` : "Vote"));
        const compactVoteTone = voteSum.noCount
          ? "danger"
          : (voteSum.yesCount ? "ok" : (voteSum.maybeCount ? "warm" : ""));

        rowTr.append(
          el("th", { scope: "row" },
            el("div", { className: "matrix-primary-cell" },
              titleRow,
              cells.sub ? el("span", { className: "matrix-cell-sub", textContent: cells.sub }) : null,
            ),
          ),
          el("td", { "data-label": cols[1].label },
            el("div", { className: "matrix-cell-value" },
              el("div", { className: `matrix-cell-main${cells.col2Num ? " num" : ""}`, textContent: cells.col2Main }),
              cells.col2Sub ? el("div", { className: "matrix-cell-sub", textContent: cells.col2Sub }) : null,
            ),
          ),
          el("td", {
            "data-label": cols[2].label,
            className: cols[2].numeric ? "num" : "",
            "data-sort-value": cells.col3Val !== null && cells.col3Val !== undefined ? String(cells.col3Val) : "",
          },
            el("div", { className: "matrix-cell-value" },
              el("div", { className: `matrix-cell-main${cols[2].numeric ? " num" : ""}`, textContent: cells.col3Main }),
              cells.col3Sub ? el("div", { className: "matrix-cell-sub", textContent: cells.col3Sub }) : null,
            ),
          ),
          el("td", {
            "data-label": cols[3].label,
            className: cols[3].numeric ? "num" : "",
            "data-sort-value": cells.col4Val !== null && cells.col4Val !== undefined ? String(cells.col4Val) : "",
          },
            el("div", { className: "matrix-cell-value" },
              el("div", { className: `matrix-cell-main matrix-price-val${cols[3].numeric ? " num" : ""}`, textContent: cells.col4Main }),
              cells.col4Sub ? el("div", { className: "matrix-cell-sub", textContent: cells.col4Sub }) : null,
            ),
          ),
          el("td", {
            className: "matrix-votes-td",
            "data-label": cols[4].label,
            "data-sort-value": String(voteSum.score),
          },
            el("div", { className: "matrix-votes-cell" },
              el("div", { className: "matrix-votes-full" },
                renderVoteControls({
                  approvals: approvers,
                  currentUser: user,
                  compact: true,
                  onVote: (v) => callbacks.toggleApproval(artifact.id, opt.id, v),
                }),
                renderVoteSummary(approvers, { emptyText: "No votes" }),
              ),
              el("button", {
                type: "button",
                className: `tag-chip num matrix-votes-compact-btn ${compactVoteTone}`.trim(),
                "aria-expanded": String(isExpanded),
                title: "Expand row to vote and view details",
                onClick: () => callbacks.toggleBoardExpandedOption?.(opt.id),
              }, el("span", { textContent: compactVoteText })),
            ),
          ),
        );

        const primaryActionBtn = tpl === "activity_food_shortlist"
          ? el("button", {
              type: "button",
              className: `btn btn-sm ${isLeader ? "btn-primary" : ""}`.trim(),
              textContent: "+ Schedule",
              onClick: () => callbacks.openScheduleDialogFromOption(artifact, opt),
            })
          : (isAdmin
              ? el("button", {
                  type: "button",
                  className: `btn btn-sm ${isLeader || isDecided ? "btn-primary" : ""}`.trim(),
                  textContent: isDecided ? "Update" : "Save",
                  onClick: () => callbacks.openDecisionDialog({ stage: artifact.stage, artifact, option: opt }),
                })
              : null);

        const expandLabelText = cmts.length
          ? `Tradeoffs & ${cmts.length} comment${cmts.length === 1 ? "" : "s"}`
          : "Tradeoffs & comments";
        const expandBtn = el("button", {
          type: "button",
          className: "btn-icon matrix-expand-btn",
          "aria-expanded": String(isExpanded),
          "aria-label": `${isExpanded ? "Hide" : "Show"} details for ${titleText}`,
          title: isExpanded ? "Hide details" : "Show tradeoffs & comments",
          onClick: () => callbacks.toggleBoardExpandedOption?.(opt.id),
        },
          el("span", { className: "matrix-expand-label", textContent: expandLabelText }),
          tbIcon("chevron-right", "sm"),
        );

        rowTr.append(
          el("td", { className: "matrix-actions-cell", "data-label": "" },
            el("div", { className: "matrix-row-actions" },
              expandBtn,
              primaryActionBtn,
            ),
          ),
        );

        tbody.append(rowTr);

        let detailTr = null;
        if (isExpanded) {
          detailTr = el("tr", { className: "matrix-detail-row", "data-detail-for": opt.id },
            el("td", { colSpan: String(cols.length), className: "matrix-detail-cell" },
              buildOptionDetailCellContent(opt, titleText, cmts, approvers),
            ),
          );
          tbody.append(detailTr);
        }
        rowPairsById.set(opt.id, { optRow: rowTr, detailRow: detailTr });
      }

      table.append(tbody);
      wrap.append(table);
      container.append(wrap);

      reorderMatrixRows = (nextKey, nextDir, { resetHeaders = false } = {}) => {
        if (resetHeaders) {
          for (const th of table.tHead.querySelectorAll("th[aria-sort]")) {
            th.setAttribute("aria-sort", "none");
          }
        }
        const baseVisible = boardHideNo
          ? activeOptions.filter((o) => summarizeOptionVotes(approvalsByOpt.get(o.id) || []).noCount === 0)
          : activeOptions;
        const ordered = sortBoardOptions(baseVisible, {
          tpl,
          approvalsByOpt,
          sortKey: nextKey,
          sortDir: nextDir,
        });
        const moveFn = /** @type {((node: Node, before: Node | null) => void) | undefined} */ (
          /** @type {any} */ (tbody).moveBefore
        );
        for (const opt of ordered) {
          const pair = rowPairsById.get(opt.id);
          if (!pair) continue;
          if (typeof moveFn === "function") {
            moveFn.call(tbody, pair.optRow, null);
            if (pair.detailRow) moveFn.call(tbody, pair.detailRow, null);
          } else {
            tbody.append(pair.optRow);
            if (pair.detailRow) tbody.append(pair.detailRow);
          }
        }
      };

      matrixController = wireSortableTable(table, {
        domSort: false,
        announce: true,
        onSort: ({ key, direction }) => {
          callbacks.setBoardSort?.(key, direction, { rerender: false });
          if (matrixSortSelect) {
            const validVals = Array.from(matrixSortSelect.options).map((o) => o.value);
            matrixSortSelect.value = validVals.includes(key) ? key : "default";
          }
          reorderMatrixRows(key, direction);
        },
      });
    } else {
      const grid = el("div", { className: "options-grid" });
      for (const opt of visibleOptions) {
        const approvers = approvalsByOpt.get(opt.id) || [];
        const cmts = commentsByOpt.get(opt.id) || [];
        const isDecided = decidedOptionIds.has(opt.id);
        const isLeader = Boolean(leaderOpt && leaderOpt.id === opt.id);

        const card = el("article", {
          className: `option-card has-card-actions ${isDecided ? "decided" : ""} ${isLeader ? "is-leader" : ""}`.trim(),
        });
        const cardBody = el("div", { className: "option-card-body" });
        const titleText = opt.name || opt.title || opt.route_label || opt.id;

        let priceLabel = "";
        if (opt.estimated_budget_pp) priceLabel = opt.estimated_budget_pp;
        else if (opt.nightly_rate) priceLabel = `${formatMoney(opt.nightly_rate, opt.currency)}/nt`;
        else if (opt.estimated_price) priceLabel = formatMoney(opt.estimated_price, opt.currency);
        else if (opt.estimated_cost) priceLabel = formatMoney(opt.estimated_cost, opt.currency);

        cardBody.append(
          el("div", { className: "option-head" },
            el("div", {},
              el("h3", { textContent: titleText }),
              opt.country || opt.neighborhood || opt.carrier || opt.direction_or_leg
                ? el("div", { className: "muted-small", textContent: [opt.direction_or_leg, opt.carrier, opt.stay_type, opt.neighborhood, opt.country].filter(Boolean).join(" · ") })
                : null,
            ),
            priceLabel ? el("span", { className: `price-tag ${priceLabel.length > 18 ? "long" : ""}`, textContent: priceLabel }) : null,
          ),
        );

        if (opt.tagline || opt.summary || opt.why_go) {
          cardBody.append(el("div", { className: "muted-small", textContent: opt.tagline || opt.summary || opt.why_go }));
        }

        // Template-specific rich details
        const chips = el("div", { className: "meta-row" });
        if (isLeader) chips.append(el("span", { className: "tag-chip accent" }, el("span", { className: "badge-dot", "aria-hidden": "true" }), el("span", { textContent: "Consensus Leader" })));
        if (isDecided) chips.append(el("span", { className: "tag-chip ok" }, tbIcon("check", "sm"), el("span", { textContent: "Selected Decision" })));
        if (opt.suggested_days) chips.append(el("span", { className: "tag-chip num", textContent: `${opt.suggested_days} Days` }));
        if (opt.total_days) chips.append(el("span", { className: "tag-chip num", textContent: `${opt.total_days} Days` }));
        if (opt.pacing) chips.append(el("span", { className: "tag-chip", textContent: formatBadgeTitleCase(opt.pacing) }));
        if (opt.weather_summary) chips.append(el("span", { className: "tag-chip", textContent: `Weather: ${opt.weather_summary}` }));
        if (opt.estimated_flight_time) chips.append(el("span", { className: "tag-chip", textContent: `Flight: ${opt.estimated_flight_time}` }));
        if (opt.mode) chips.append(el("span", { className: "tag-chip", textContent: formatBadgeTitleCase(opt.mode) }));
        if (opt.depart_time || opt.arrive_time) {
          chips.append(el("span", { className: "tag-chip num", textContent: `${opt.depart_time || ""} → ${opt.arrive_time || ""}`.trim() }));
        }
        if (opt.duration) chips.append(el("span", { className: "tag-chip num", textContent: opt.duration }));
        if (opt.stops) chips.append(el("span", { className: "tag-chip", textContent: formatBadgeTitleCase(opt.stops) }));
        if (opt.total_estimate) chips.append(el("span", { className: "tag-chip num", textContent: `Total ~${formatMoney(opt.total_estimate, opt.currency)}` }));
        if (opt.cancellation_policy) chips.append(el("span", { className: "tag-chip", textContent: opt.cancellation_policy }));
        if (opt.category) chips.append(el("span", { className: "tag-chip", textContent: formatCategoryLabel(opt.category) }));
        if (opt.best_time && opt.best_time !== "anytime") chips.append(el("span", { className: "tag-chip", textContent: `Best: ${formatTimeSlotLabel(opt.best_time)}` }));
        if (opt.reservation_needed) chips.append(el("span", { className: "tag-chip warm", textContent: "Reservation Recommended" }));
        for (const bf of (opt.best_for || []).slice(0, 4)) {
          chips.append(el("span", { className: "tag-chip", textContent: formatBadgeTitleCase(bf) }));
        }
        if (chips.childElementCount) cardBody.append(chips);

        // Multi-leg route breakdown
        if (tpl === "route_options" && (opt.legs || []).length) {
          const ul = el("ul", { className: "route-legs-list" });
          for (const leg of opt.legs) {
            ul.append(
              el("li", { className: "route-leg-row" },
                el("strong", { textContent: `${leg.name} (${leg.nights}n)` }),
                leg.transit_from_prev ? el("span", { className: "muted-small", textContent: ` · ${leg.transit_from_prev}` }) : null,
                leg.highlights?.length ? el("div", { className: "muted-small", textContent: leg.highlights.join(" · ") }) : null,
              ),
            );
          }
          cardBody.append(ul);
        }

        // Pros/Cons or Highlights/Tradeoffs
        const pros = opt.pros || opt.highlights || [];
        const cons = opt.cons || opt.tradeoffs || [];
        if (pros.length || cons.length) {
          cardBody.append(
            el("div", { className: "pros-cons" },
              el("div", {},
                el("div", { className: "pros-title", textContent: "Highlights" }),
                el("ul", {}, ...pros.map((p) => el("li", { textContent: p }))),
              ),
              el("div", {},
                el("div", { className: "cons-title", textContent: "Tradeoffs" }),
                el("ul", {}, ...cons.map((c) => el("li", { textContent: c }))),
              ),
            ),
          );
        }

        if (opt.address) {
          cardBody.append(makeCopyAddressButton({ value: opt.address, label: "address", callbacks }));
        }
        if (opt.notes || opt.tips) {
          cardBody.append(el("div", { className: "muted-small", textContent: [opt.notes, opt.tips].filter(Boolean).join(" · ") }));
        }

        // Links row (default to Google Maps place view rather than directions from home)
        const placeAddress = opt.address || [opt.neighborhood, opt.country].filter(Boolean).join(", ");
        const hasOptionPlace = Boolean(
          placeAddress || (typeof opt.lat === "number" && typeof opt.lng === "number"),
        );
        const gurl = hasOptionPlace
          ? googleMapsUrl({ name: titleText, address: placeAddress, lat: opt.lat, lng: opt.lng })
          : "";
        const linksRow = el("div", { className: "meta-row" });
        if (tpl !== "flight_transit_matrix" && tpl !== "route_options" && gurl) {
          linksRow.append(el("a", { className: "tag-chip", href: gurl, target: "_blank", rel: "noopener noreferrer" }, el("span", { textContent: "Google Maps" }), makeUiIcon("arrow-up-right")));
        }
        if (opt.booking_url) {
          linksRow.append(el("a", { className: "tag-chip", href: opt.booking_url, target: "_blank", rel: "noopener noreferrer" }, el("span", { textContent: "Check / Book" }), makeUiIcon("arrow-up-right")));
        }
        for (const lk of opt.links || []) {
          linksRow.append(el("a", { className: "tag-chip", href: lk.url, target: "_blank", rel: "noopener noreferrer" }, el("span", { textContent: lk.label }), makeUiIcon("arrow-up-right")));
        }
        if (linksRow.childElementCount) cardBody.append(linksRow);

        // Votes & Comments grouped cleanly inside the card body
        cardBody.append(
          el("div", { className: "option-collab-section" },
            el("div", { className: "option-vote-row" },
              renderVoteControls({
                approvals: approvers,
                currentUser: user,
                onVote: (v) => callbacks.toggleApproval(artifact.id, opt.id, v),
              }),
              renderVoteSummary(approvers),
            ),
            renderCommentsBlock({
              comments: cmts,
              currentUser: user,
              placeholder: "Comment on this option...",
              onSubmit: (txt) => callbacks.addComment(artifact.id, opt.id, txt),
              onDelete: (cid) => callbacks.deleteComment(artifact.id, cid),
            }),
          ),
        );

        // Flush .tb-card-actions + inline .tb-card-drawer for Ask AI
        const askDrawer = el("div", { className: "tb-card-drawer", hidden: true });
        let askActionBtn = null;
        const closeOptionAsk = () => {
          askDrawer.replaceChildren();
          askDrawer.hidden = true;
          if (askActionBtn) {
            askActionBtn.setAttribute("aria-pressed", "false");
            askActionBtn.classList.remove("is-active");
          }
        };
        const toggleOptionAsk = (btn) => {
          if (btn) askActionBtn = btn;
          if (!askDrawer.hidden) {
            closeOptionAsk();
            return;
          }
          askDrawer.replaceChildren(
            renderQuickAskBox({
              placeholder: "Ask about this option…",
              presets: [
                {
                  label: "Deep-dive details",
                  prompt: `Give a concise practical deep-dive on "${titleText}" from our "${artifact.title}" board (logistics, hidden tradeoffs, best time/neighborhood, and whether it fits our constraints).`,
                },
                {
                  label: "Swap for alternative",
                  prompt: `In "${artifact.title}" (artifacts/${artifact.slug}/data.json), replace "${titleText}" (id: "${opt.id}") with a better-fitting alternative while keeping all other options and their IDs unchanged.`,
                },
              ],
              onCancel: closeOptionAsk,
              onAsk: (q) => callbacks.sendQuickPrompt(
                `Regarding "${titleText}" (option id "${opt.id}" on board "${artifact.title}", artifacts/${artifact.slug}/data.json): ${q}`,
                { artifact },
              ),
            }),
          );
          askDrawer.hidden = false;
          if (askActionBtn) {
            askActionBtn.setAttribute("aria-pressed", "true");
            askActionBtn.classList.add("is-active");
          }
        };

        /** @type {import("toolbox-ui").CardPrimaryAction[]} */
        const primaryActions = [];
        if (tpl === "activity_food_shortlist") {
          primaryActions.push({
            label: "Schedule",
            icon: "plus",
            variant: "primary",
            ariaLabel: `Schedule or book ${titleText}`,
            title: "Schedule or book this stop",
            onClick: () => callbacks.openScheduleDialogFromOption(artifact, opt),
          });
        } else if (isAdmin && ["destination_comparison", "route_options", "flight_transit_matrix", "stay_comparison"].includes(tpl)) {
          primaryActions.push({
            label: isDecided ? "Update" : "Lock",
            icon: "check",
            variant: "primary",
            ariaLabel: isDecided ? `Update decision for ${titleText}` : `Lock ${titleText} as decision`,
            title: isDecided ? "Update saved decision" : "Lock as trip decision",
            onClick: () => callbacks.openDecisionDialog({ stage: artifact.stage, artifact, option: opt }),
          });
        }
        primaryActions.push({
          label: "Ask AI",
          icon: "robot",
          variant: "ai",
          pressed: false,
          title: `Ask AI about ${titleText}`,
          onClick: (_ev, btn) => toggleOptionAsk(btn),
        });

        card.append(
          cardBody,
          createCardActions({
            ariaLabel: `Actions for ${titleText}`,
            moreLabel: `More actions for ${titleText}`,
            primary: primaryActions,
            overflow: [
              {
                label: "Edit",
                icon: "edit",
                onSelect: () => callbacks.openManualOptionDialog(artifact, { option: opt }),
              },
              { divider: true },
              {
                label: "Remove",
                icon: "trash",
                tone: "danger",
                onSelect: () => callbacks.deleteBoardOption(artifact, opt),
              },
            ],
          }),
          askDrawer,
        );
        grid.append(card);
      }
      if (grid.childElementCount) container.append(grid);
    }

    if (handledShortlist.length) {
      const hasPoolOnly = handledShortlist.some(({ item }) => !item.day_date && item.day_index === null);
      const summaryLabel = hasPoolOnly
        ? `Scheduled / In Pool (${handledShortlist.length})`
        : `Scheduled & Booked (${handledShortlist.length})`;
      const dayIndexByDate = new Map((days || []).filter((d) => d.day_date).map((d) => [d.day_date, d.day_index]));
      const list = el("ul", { className: "handled-shortlist-list", role: "list" });

      for (const { opt, item } of handledShortlist) {
        const isScheduled = Boolean(item.day_date || item.day_index !== null);
        const statusText = item.booking_status === "booked"
          ? "Booked"
          : (isScheduled ? "Scheduled" : "In Ideas Pool");
        const statusClass = item.booking_status === "booked"
          ? "ok"
          : (isScheduled ? "" : "warm");
        const whenParts = [];
        if (item.day_date) {
          const dIdx = dayIndexByDate.get(item.day_date);
          whenParts.push(dIdx ? `Day ${dIdx} · ${formatPlainDate(item.day_date)}` : formatPlainDate(item.day_date));
        } else if (item.day_index !== null && item.day_index !== undefined) {
          whenParts.push(`Day ${item.day_index}`);
        } else {
          whenParts.push("Ideas Pool");
        }
        if (item.start_time) {
          whenParts.push(item.end_time ? `${item.start_time}–${item.end_time}` : item.start_time);
        } else if (item.time_slot && item.time_slot !== "anytime") {
          whenParts.push(formatTimeSlotLabel(item.time_slot));
        }

        const itemLabel = item.title || opt.name || opt.title || "Item";
        const canDeleteHandled = isAdmin || item.created_by_email === user?.email;
        /** @type {import("toolbox-ui").ActionMenuItem[]} */
        const handledOverflow = [
          {
            label: isScheduled ? "View in Timeline" : "View in Pool",
            icon: "arrow-right",
            onSelect: () => callbacks.setScheduleSubTab(isScheduled ? "timeline" : "ideas"),
          },
          {
            label: "Edit",
            icon: "edit",
            onSelect: () => callbacks.openScheduleDialog(item),
          },
        ];
        if (canDeleteHandled) {
          handledOverflow.push(
            { divider: true },
            {
              label: "Remove",
              icon: "trash",
              tone: "danger",
              onSelect: () => callbacks.deleteScheduleItem(item),
            },
          );
        }
        list.append(
          el("li", { className: "handled-shortlist-row" },
            el("div", { className: "handled-shortlist-info" },
              el("span", { className: `tag-chip ${statusClass}`, textContent: statusText }),
              el("strong", { textContent: itemLabel }),
              el("span", { className: "muted-small", textContent: whenParts.join(" · ") }),
              item.confirmation_code
                ? makeCopyTagButton({
                    value: item.confirmation_code,
                    display: `Conf: ${item.confirmation_code}`,
                    ariaLabel: `Copy confirmation code ${item.confirmation_code}`,
                    toastLabel: "confirmation code",
                    callbacks,
                  })
                : null,
            ),
            createOverflowButton({
              ariaLabel: `Actions for ${itemLabel}`,
              title: "View, edit, or remove",
              size: "sm",
              items: handledOverflow,
            }),
          ),
        );
      }

      container.append(
        el("details", { className: "handled-shortlist-details" },
          el("summary", { className: "handled-shortlist-summary" },
            el("span", { textContent: summaryLabel }),
          ),
          list,
        ),
      );
    }
  }

  // Board-level discussion & global Ask AI
  const boardComments = commentsByOpt.get("") || [];

  container.append(
    el("section", { className: "option-card" },
      el("div", { className: "option-head" },
        el("div", {},
          el("h3", { textContent: "Board Notes & Discussion" }),
        ),
      ),
      renderCommentsBlock({
        comments: boardComments,
        currentUser: user,
        placeholder: "Add a note or ask AI…",
        onSubmit: (txt) => callbacks.addComment(artifact.id, "", txt),
        onDelete: (cid) => callbacks.deleteComment(artifact.id, cid),
        onAskAI: (q) => callbacks.sendQuickPrompt(
          `Regarding the board "${artifact.title}" (artifacts/${artifact.slug}/data.json): ${q}`,
          { artifact },
        ),
      }),
    ),
  );
}
