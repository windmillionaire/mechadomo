/* Health Tracker — API Client, Undoable Deletes, Data Loading, Export & Hash State */

import { ariaNotify, createQueryEpoch, flushPendingUndoCommits, showToast, showUndoToast } from "toolbox-ui";
import { $, beginAppBusy, endAppBusy, localIsoDate, setOmniStatus, setText, tzHeaders } from "./dom.js";
import { appHooks, pendingDeletes, state } from "./state.js";

const doctorSummaryEpoch = createQueryEpoch();
const medResponseEpoch = createQueryEpoch();

export async function apiJson(url, opts = {}) {
  const resp = await fetch(url, {
    credentials: "same-origin",
    ...opts,
    headers: tzHeaders({ "Content-Type": "application/json", ...opts.headers }),
  });
  if (resp.status === 401) {
    appHooks.showAuthGate();
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    appHooks.initGoogleSignIn();
    throw new Error("Please sign in.");
  }
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(body.detail || body.error || `Request failed (${resp.status})`);
  }
  return await resp.json();
}

// ── 5-Second Undo Toast (D8-A) & Delayed Delete Safety ───────────────────────

export function scheduleUndoableDelete({ key, label, deleteUrl, removeLocal, restoreLocal, onCommitted }) {
  removeLocal();
  pendingDeletes.set(key, { deleteUrl, restoreLocal });
  showUndoToast(`Deleted ${label}`, {
    durationMs: 5000,
    tone: "warm",
    onUndo: () => {
      if (!pendingDeletes.has(key)) return;
      pendingDeletes.delete(key);
      restoreLocal();
      ariaNotify(`Restored ${label}`);
    },
    onCommit: async ({ keepalive = false } = {}) => {
      if (!pendingDeletes.has(key)) return;
      pendingDeletes.delete(key);
      if (keepalive) {
        try {
          fetch(deleteUrl, { method: "DELETE", credentials: "same-origin", keepalive: true }).catch(() => {});
        } catch {
          /* ignore */
        }
        return;
      }
      try {
        await apiJson(deleteUrl, { method: "DELETE" });
        if (typeof onCommitted === "function") await onCommitted();
      } catch (err) {
        restoreLocal();
        showToast(`Could not delete ${label}: ${err.message}`, { tone: "danger" });
      }
    },
  });
}

export async function flushPendingDeletesNow() {
  const entries = [...pendingDeletes.entries()];
  pendingDeletes.clear();
  flushPendingUndoCommits({ keepalive: false });
  for (const [, info] of entries) {
    try {
      await apiJson(info.deleteUrl, { method: "DELETE" });
    } catch {
      /* ignore */
    }
  }
}

// ── Data Loading ─────────────────────────────────────────────────────────────

export function buildTimelineQueryParams(includeSearch = true) {
  const p = new URLSearchParams();
  p.set("limit", String(state.timelineLimit));
  if (state.timelineStart) p.set("start_date", state.timelineStart);
  if (state.timelineEnd) p.set("end_date", state.timelineEnd);
  if (includeSearch && state.timelineSearch.trim()) p.set("search", state.timelineSearch.trim());
  return p.toString();
}

export async function loadTimelineOnly() {
  try {
    const [entRes, vitRes] = await Promise.all([
      apiJson(`/api/entries?${buildTimelineQueryParams(true)}`),
      apiJson(`/api/vitals?${buildTimelineQueryParams(false)}`),
    ]);
    state.entries = (entRes.entries || []).filter((e) => !pendingDeletes.has(`entry:${e.id}`));
    state.vitals = (vitRes.vitals || []).filter((v) => !pendingDeletes.has(`vital:${v.id}`));
    appHooks.renderTimeline();
  } catch (err) {
    showToast(`Could not load timeline: ${err.message}`, { tone: "danger" });
  }
}

export async function loadAllData() {
  const busyTok = beginAppBusy("Refreshing health data", { delayMs: 180 });
  try {
    const [dash, entRes, vitRes, medRes, labRes, revRes] = await Promise.all([
      apiJson(`/api/dashboard?days=${state.days}`),
      apiJson(`/api/entries?${buildTimelineQueryParams(true)}`),
      apiJson(`/api/vitals?${buildTimelineQueryParams(false)}`),
      apiJson("/api/meds"),
      apiJson("/api/labs"),
      apiJson("/api/weekly-reviews"),
    ]);
    if (dash?.interventions) {
      dash.interventions = dash.interventions.filter((i) => !pendingDeletes.has(`intervention:${i.id}`));
    }
    if (dash?.protocols) {
      dash.protocols = dash.protocols.filter((p) => !pendingDeletes.has(`protocol:${p.id}`));
    }
    state.dashboard = dash;
    state.protocols = dash?.protocols || [];
    state.entries = (entRes.entries || []).filter((e) => !pendingDeletes.has(`entry:${e.id}`));
    state.vitals = (vitRes.vitals || []).filter((v) => !pendingDeletes.has(`vital:${v.id}`));
    state.meds = (medRes.meds || []).filter((m) => !pendingDeletes.has(`med:${m.id}`));
    state.medEvents = medRes.recent_events || [];
    state.labs = (labRes.labs || []).filter((lb) => !pendingDeletes.has(`lab:${lb.id}`));
    state.reviews = revRes.reviews || [];
    state.medResponseByMed.clear();
    await appHooks.renderAll();
    if (state.expandedResponseMedId && state.meds.some((m) => m.id === state.expandedResponseMedId)) {
      loadMedResponse(state.expandedResponseMedId, { force: true }).catch(() => {});
    }
  } catch (err) {
    setOmniStatus(err.message, { tone: "danger" });
    showToast(`Failed to refresh health data: ${err.message}`, { tone: "danger" });
  } finally {
    endAppBusy(busyTok);
  }
}

export async function loadDoctorSummary() {
  const days = Number(state.doctorDays) || 90;
  const labsMode = state.doctorLabsMode || "none";
  const token = doctorSummaryEpoch.next();
  try {
    const doc = await apiJson(
      `/api/doctor-summary?days=${encodeURIComponent(String(days))}&labs_mode=${encodeURIComponent(labsMode)}`,
    );
    if (!token.isCurrent()) return;
    state.doctorSummary = doc;
    appHooks.renderDoctorSummary?.(doc);
  } catch (err) {
    if (!token.isCurrent()) return;
    setText("doctor-summary-body", `Could not load summary: ${err.message}`);
  }
}

export async function loadMedResponse(medId, { preferredStepDate = "", force = false } = {}) {
  const cleanId = String(medId || "").trim();
  if (!cleanId) return null;
  const prev = state.medResponseByMed.get(cleanId);
  if (!force && prev?.data && !prev.error) {
    if (preferredStepDate && prev.data.titration_steps?.some((s) => s.effective_on === preferredStepDate)) {
      prev.stepDate = preferredStepDate;
    }
    appHooks.renderMedsView?.();
    return prev.data;
  }
  const entry = {
    loading: true,
    error: "",
    data: prev?.data || null,
    stepDate: preferredStepDate || prev?.stepDate || "",
    spanDays: prev?.spanDays || 14,
    activeBucket: prev?.activeBucket ?? 0,
  };
  state.medResponseByMed.set(cleanId, entry);
  appHooks.renderMedsView?.();
  const token = medResponseEpoch.next();
  try {
    const data = await apiJson(`/api/meds/${encodeURIComponent(cleanId)}/response`);
    if (!token.isCurrent()) return null;
    const steps = data?.titration_steps || [];
    const matchedStep =
      preferredStepDate && steps.some((s) => s.effective_on === preferredStepDate)
        ? preferredStepDate
        : entry.stepDate && steps.some((s) => s.effective_on === entry.stepDate)
          ? entry.stepDate
          : data?.default_step_date || steps[0]?.effective_on || "";
    const timingBuckets = data?.post_dose_timing?.buckets || [];
    const firstNonEmptyBucket = Math.max(
      0,
      timingBuckets.findIndex((b) => Number(b?.n || 0) > 0),
    );
    state.medResponseByMed.set(cleanId, {
      loading: false,
      error: "",
      data,
      stepDate: matchedStep,
      spanDays: entry.spanDays === 7 ? 7 : 14,
      activeBucket: firstNonEmptyBucket,
    });
    appHooks.renderMedsView?.();
    return data;
  } catch (err) {
    if (!token.isCurrent()) return null;
    state.medResponseByMed.set(cleanId, {
      ...entry,
      loading: false,
      error: err.message || "Could not load dose-response analysis.",
    });
    appHooks.renderMedsView?.();
    return null;
  }
}

export async function downloadExport(format) {
  try {
    const resp = await fetch(`/api/export?format=${encodeURIComponent(format)}`, {
      credentials: "same-origin",
      headers: tzHeaders(),
    });
    if (resp.status === 401) {
      appHooks.showAuthGate();
      $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
      appHooks.initGoogleSignIn();
      return;
    }
    if (!resp.ok) {
      const body = await resp.json().catch(() => ({}));
      throw new Error(body.detail || `Export failed (${resp.status})`);
    }
    const blob = await resp.blob();
    const disp = resp.headers.get("Content-Disposition") || "";
    const match = disp.match(/filename="([^"]+)"/);
    const filename = match ? match[1] : `health-export-${localIsoDate()}.${format}`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.append(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast(`Downloaded ${filename}`, { tone: "ok" });
  } catch (err) {
    showToast(`Export failed: ${err.message}`, { tone: "danger" });
  }
}

// ── URL Hash State (D7) ──────────────────────────────────────────────────────

export function readHashState() {
  const raw = window.location.hash.replace(/^#/, "");
  const out = {};
  if (!raw) return out;
  for (const [k, v] of new URLSearchParams(raw).entries()) {
    if (v !== "") out[k] = v;
  }
  return out;
}

export function writeHashState(nextState, { replace = true } = {}) {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(nextState || {})) {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      params.set(k, String(v).trim());
    }
  }
  const encoded = params.toString();
  const target = encoded ? `#${encoded}` : window.location.pathname + window.location.search;
  if (window.location.hash === (encoded ? `#${encoded}` : "")) return;
  if (replace) {
    history.replaceState(null, "", target);
  } else {
    history.pushState(null, "", target);
  }
}
