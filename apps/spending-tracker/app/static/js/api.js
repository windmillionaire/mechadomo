import {
  getEffectiveTimezone,
  getTimezoneHeaders,
  syncTimezoneCookie as coreSyncTimezoneCookie,
} from "toolbox-ui";
import { llcLabel, monthDateBounds, showToast } from "./dom.js";
import { parseSmartTxSearch } from "./nl_parser.js";
import { actions, state } from "./state.js";

export function detectClientTimezone() {
  return getEffectiveTimezone(state.suitePrefs);
}

export function syncTimezoneCookie() {
  const tz = getEffectiveTimezone(state.suitePrefs);
  coreSyncTimezoneCookie(tz);
  return tz;
}

export function tzHeaders(extra = {}) {
  return { ...getTimezoneHeaders(state.suitePrefs), ...extra };
}

/** @returns {Promise<any>} */
export async function api(path, options = {}) {
  /** @type {any} */
  const opts = { credentials: "same-origin", redirect: "manual", ...options };
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body === "object") {
    opts.headers = tzHeaders({ "Content-Type": "application/json", ...opts.headers });
    opts.body = JSON.stringify(opts.body);
  } else {
    opts.headers = tzHeaders(opts.headers || {});
  }
  let resp;
  try {
    resp = await fetch(path, opts);
  } catch (networkErr) {
    state.offlineMode = true;
    actions.updateOfflineUi();
    /** @type {any} */
    const err = new Error("Offline or server asleep.");
    err.isOffline = true;
    err.cause = networkErr;
    throw err;
  }

  if (resp.type === "opaqueredirect" || resp.status === 530 || resp.status === 502) {
    state.offlineMode = true;
    actions.updateOfflineUi();
    /** @type {any} */
    const err = new Error("Server is asleep or temporarily unreachable.");
    err.isOffline = true;
    err.status = resp.status;
    throw err;
  }

  if (resp.status === 401) {
    actions.showAuthGate();
    /** @type {any} */
    const err = new Error("Please sign in again.");
    err.status = 401;
    throw err;
  }

  const offlineHdr = resp.headers.get("X-Toolbox-Offline-Cache") || resp.headers.get("X-Spending-Offline-Cache");
  const fromOfflineCache = offlineHdr === "1";
  if (fromOfflineCache) {
    state.offlineMode = true;
    actions.updateOfflineUi();
  } else if (resp.ok && state.offlineMode && path.startsWith("/api/")) {
    state.offlineMode = false;
    actions.updateOfflineUi();
  }

  const text = await resp.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    /** @type {any} */
    const err = new Error(data.detail || `Request failed (${resp.status})`);
    err.status = resp.status;
    if (resp.status === 503 && (data.offline || offlineHdr === "miss")) {
      err.isOffline = true;
      state.offlineMode = true;
      actions.updateOfflineUi();
    }
    throw err;
  }
  return data;
}

export function buildOverviewParams() {
  const params = new URLSearchParams({
    scope: state.scope,
    timeframe: state.timeframe,
  });
  if (state.timeframe === "full_year" || state.timeframe === "ytd") {
    if (state.year) params.set("year", String(state.year));
  }
  if (state.timeframe === "month" && state.month) {
    params.set("month", state.month);
  }
  if (state.timeframe === "custom") {
    if (state.customFrom) params.set("date_from", state.customFrom);
    if (state.customTo) params.set("date_to", state.customTo);
  }
  return params;
}

export function buildTransactionFilterParams({ includePaging = true, append = false } = {}) {
  const smart = parseSmartTxSearch(state.txFilters.search, llcLabel());
  const effectiveScope = smart.scope || state.scope;
  const params = new URLSearchParams({
    scope: effectiveScope,
    sort_by: state.txSort.by,
    sort_dir: state.txSort.dir,
  });
  if (includePaging) {
    params.set("limit", "500");
    params.set("offset", append ? String(state.transactions.length) : "0");
  }
  const localMonth = monthDateBounds(state.txFilters.month);
  if (state.txFilters.date_from || state.txFilters.date_to) {
    if (state.txFilters.date_from) params.set("date_from", state.txFilters.date_from);
    if (state.txFilters.date_to) params.set("date_to", state.txFilters.date_to);
  } else if (localMonth) {
    params.set("date_from", localMonth.date_from);
    params.set("date_to", localMonth.date_to);
  } else if (state.overview?.date_from && state.timeframe !== "all") {
    params.set("date_from", state.overview.date_from);
    params.set("date_to", state.overview.date_to);
  }
  if (smart.text) params.set("search", smart.text);
  if (state.txFilters.account_id) params.set("account_id", state.txFilters.account_id);
  if (state.txFilters.category_id) params.set("category_id", state.txFilters.category_id);
  if (state.txFilters.flow_kind) params.set("flow_kind", state.txFilters.flow_kind);
  if (state.txFilters.only_one_off || smart.only_one_off) params.set("only_one_off", "true");
  if (smart.only_uncategorized) params.set("only_uncategorized", "true");

  const minAmt = state.txFilters.min_amount !== "" && !Number.isNaN(Number(state.txFilters.min_amount))
    ? Number(state.txFilters.min_amount)
    : smart.min_amount;
  const maxAmt = state.txFilters.max_amount !== "" && !Number.isNaN(Number(state.txFilters.max_amount))
    ? Number(state.txFilters.max_amount)
    : smart.max_amount;
  if (minAmt !== null && Number.isFinite(minAmt)) {
    params.set("min_amount", String(minAmt));
  }
  if (maxAmt !== null && Number.isFinite(maxAmt)) {
    params.set("max_amount", String(maxAmt));
  }
  return params;
}

export function resolveActiveTaxYear() {
  if ((state.timeframe === "full_year" || state.timeframe === "ytd") && state.year) {
    return Number(state.year);
  }
  if (state.timeframe === "month" && state.month && /^\d{4}/.test(state.month)) {
    return Number(state.month.slice(0, 4));
  }
  const schedYr = Number(state.overview?.tax_schedule?.tax_year || 0);
  if (Number.isFinite(schedYr) && schedYr >= 1990) return schedYr;
  const endDate = String(state.overview?.date_to || "");
  if (/^\d{4}/.test(endDate)) return Number(endDate.slice(0, 4));
  if (state.year) return Number(state.year);
  return new Date().getFullYear();
}

export async function downloadExport(format = "csv", opts = {}) {
  try {
    let params;
    if (format === "csv") {
      params = buildTransactionFilterParams({ includePaging: false });
      params.set("format", "csv");
    } else if (format === "tax_csv") {
      const explicitYear = Number(opts?.year || 0);
      const activeYear = explicitYear >= 1990 ? explicitYear : resolveActiveTaxYear();
      if (explicitYear >= 1990) {
        params = new URLSearchParams({
          format: "tax_csv",
          timeframe: "full_year",
          year: String(explicitYear),
        });
      } else if (state.timeframe === "full_year" || state.timeframe === "ytd") {
        params = new URLSearchParams({ format: "tax_csv", timeframe: state.timeframe });
        if (activeYear) params.set("year", String(activeYear));
      } else if (state.timeframe === "month" && state.month) {
        params = new URLSearchParams({ format: "tax_csv", timeframe: "month", month: state.month });
      } else if (state.timeframe === "custom" && (state.customFrom || state.customTo)) {
        params = new URLSearchParams({ format: "tax_csv", timeframe: "custom" });
        if (state.customFrom) params.set("date_from", state.customFrom);
        if (state.customTo) params.set("date_to", state.customTo);
      } else {
        params = new URLSearchParams({ format: "tax_csv", timeframe: "full_year" });
        if (activeYear) params.set("year", String(activeYear));
      }
    } else {
      params = new URLSearchParams({ format: "json" });
    }
    const resp = await fetch(`/api/export?${params.toString()}`, {
      credentials: "same-origin",
      headers: tzHeaders(),
    });
    if (resp.status === 401) {
      actions.showAuthGate();
      return;
    }
    if (!resp.ok) throw new Error(`Export failed (${resp.status})`);
    const blob = await resp.blob();
    const disp = resp.headers.get("Content-Disposition") || "";
    const match = disp.match(/filename="([^"]+)"/);
    const filename = match ? match[1] : `spending-export.${format === "json" ? "json" : "csv"}`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.append(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast(`Downloaded ${filename}.`, { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Export failed.", { tone: "danger" });
  }
}
