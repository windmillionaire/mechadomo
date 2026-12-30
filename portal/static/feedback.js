/* Wake Hub Agent Feedback Triage Controller */

import {
  apiFetch,
  copyPromptText,
  createAccentStore,
  createBannerController,
  createPortalSignIn,
  disableAutofill,
  openDialog,
  setCountPill,
  tbIcon,
  wirePortalDialogs,
  wireToggleAllControl,
} from "./portal_common.js";

const APP_ACCENT_VARS = /** @type {const} */ (["--app-accent-light", "--app-accent-dark"]);

const CATEGORY_LABELS = {
  missing_tool: "Missing Tool",
  ux_friction: "UX Friction",
  bug_or_parser: "Bug / Parser",
  feature_idea: "Feature Idea",
  prompt_or_context: "Prompt / Context",
};

const STATUS_LABELS = {
  new: "New",
  triaged: "Triaged",
  planned: "Planned",
  done: "Done",
  wontfix: "Won't Fix",
};

const SEVERITY_LABELS = {
  high: "High",
  medium: "Medium",
  low: "Low",
};

const OPEN_STATUSES = new Set(["new", "triaged", "planned"]);

const accents = createAccentStore();
const state = {
  publicConfig: { hub_title: "Wake Hub", google_oauth_client_id: "" },
  session: null,
  items: [],
  counts: {},
  appNames: {},
  filters: {
    status: "open",
    app: "",
    category: "",
    trigger: "",
    groupBy: "none",
    query: "",
  },
  openIds: new Set(),
  pendingDeleteId: null,
};

const els = {
  announcer: document.getElementById("live-announcer"),
  signinView: document.getElementById("signin-view"),
  signinTitle: document.getElementById("signin-title"),
  gsiSlot: document.getElementById("gsi-slot"),
  signinError: document.getElementById("signin-error"),
  forbiddenView: document.getElementById("forbidden-view"),
  feedbackView: document.getElementById("feedback-view"),
  feedbackHeading: document.getElementById("feedback-heading"),
  userEmail: document.getElementById("feedback-user-email"),
  signoutBtn: document.getElementById("signout-btn"),
  banner: document.getElementById("feedback-banner"),
  error: document.getElementById("feedback-error"),
  statusPills: document.getElementById("status-pills"),
  cntOpen: document.getElementById("cnt-open"),
  cntNew: document.getElementById("cnt-new"),
  cntPlanned: document.getElementById("cnt-planned"),
  cntDone: document.getElementById("cnt-done"),
  cntAll: document.getElementById("cnt-all"),
  copyVisibleBtn: /** @type {HTMLButtonElement | null} */ (document.getElementById("copy-visible-btn")),
  toggleAllBtn: /** @type {HTMLButtonElement | null} */ (document.getElementById("toggle-all-btn")),
  refreshBtn: /** @type {HTMLButtonElement | null} */ (document.getElementById("refresh-btn")),
  filterForm: /** @type {HTMLFormElement | null} */ (document.getElementById("filter-form")),
  filterApp: /** @type {HTMLSelectElement | null} */ (document.getElementById("filter-app")),
  filterCategory: /** @type {HTMLSelectElement | null} */ (document.getElementById("filter-category")),
  filterTrigger: /** @type {HTMLSelectElement | null} */ (document.getElementById("filter-trigger")),
  groupBy: /** @type {HTMLSelectElement | null} */ (document.getElementById("group-by")),
  filterQuery: /** @type {HTMLInputElement | null} */ (document.getElementById("filter-query")),
  listContainer: document.getElementById("feedback-list-container"),
  empty: document.getElementById("feedback-empty"),
  emptyMsg: document.getElementById("feedback-empty-msg"),
  deleteDialog: /** @type {HTMLDialogElement | null} */ (document.getElementById("delete-feedback-dialog")),
  deleteMessage: document.getElementById("delete-feedback-message"),
};

wirePortalDialogs();

const banners = createBannerController({
  bannerEl: els.banner,
  errorEl: els.error,
  announcerEl: els.announcer,
});

const toggleAll = wireToggleAllControl({
  button: els.toggleAllBtn,
  container: els.listContainer,
  rowSelector: "details.disclosure-row",
  onRowToggled: (details, expand) => {
    const id = details.dataset.itemId;
    if (!id) return;
    if (expand) state.openIds.add(id);
    else state.openIds.delete(id);
  },
});

function showView(name) {
  els.signinView.hidden = name !== "signin";
  els.forbiddenView.hidden = name !== "forbidden";
  els.feedbackView.hidden = name !== "feedback";
}

function appDisplayName(appKey) {
  return (
    state.appNames[appKey] ||
    accents.map[appKey]?.name ||
    appKey.charAt(0).toUpperCase() + appKey.slice(1)
  );
}

function formatShortDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function formatItemAsPrompt(item) {
  const lines = [
    `### [${appDisplayName(item.app_key)}] ${item.title}`,
    `- **App:** \`${item.app_key}\` | **Category:** ${CATEGORY_LABELS[item.category] || item.category} | **Severity:** ${item.severity} | **Trigger:** ${item.trigger === "user_request" ? "User request" : "Agent observation"}${item.occurrences > 1 ? ` | **Occurrences:** ${item.occurrences}` : ""}`,
    `- **Detail:** ${item.detail}`,
  ];
  if (item.user_context) {
    lines.push(`- **What the user was doing:** ${item.user_context}`);
  }
  if (item.suggested_fix) {
    lines.push(`- **Suggested fix / tool:** ${item.suggested_fix}`);
  }
  if (item.admin_notes) {
    lines.push(`- **Notes:** ${item.admin_notes}`);
  }
  if (item.meta?.release || item.meta?.active_tab) {
    const bits = [item.meta.release, item.meta.active_tab ? `tab=${item.meta.active_tab}` : ""].filter(Boolean);
    if (bits.length) lines.push(`- **Context:** ${bits.join(" · ")}`);
  }
  return lines.join("\n");
}

function getFilteredItems() {
  const { status, app, category, trigger, query } = state.filters;
  const q = query.trim().toLowerCase();
  return state.items.filter((item) => {
    if (status === "open" && !OPEN_STATUSES.has(item.status)) return false;
    if (status !== "all" && status !== "open" && item.status !== status) return false;
    if (app && item.app_key !== app) return false;
    if (category && item.category !== category) return false;
    if (trigger && item.trigger !== trigger) return false;
    if (q) {
      const hay = [
        item.title,
        item.detail,
        item.user_context,
        item.suggested_fix,
        item.admin_notes,
        item.app_key,
        appDisplayName(item.app_key),
      ]
        .join(" ")
        .toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function updateCountsUI() {
  const c = state.counts || {};
  const byStatus = c.by_status || {};
  setCountPill(els.cntOpen, c.open || 0);
  setCountPill(els.cntNew, c.new || 0);
  setCountPill(els.cntPlanned, byStatus.planned || 0);
  setCountPill(els.cntDone, byStatus.done || 0);
  setCountPill(els.cntAll, c.total || 0);

  for (const btn of els.statusPills.querySelectorAll("button[data-status]")) {
    if (btn instanceof HTMLButtonElement) {
      btn.setAttribute("aria-pressed", String(btn.dataset.status === state.filters.status));
    }
  }
}

function populateAppFilter() {
  const prev = state.filters.app;
  const keys = new Set([...Object.keys(state.appNames), ...state.items.map((i) => i.app_key)]);
  const sorted = [...keys].sort((a, b) => appDisplayName(a).localeCompare(appDisplayName(b)));
  els.filterApp.textContent = "";
  const allOpt = document.createElement("option");
  allOpt.value = "";
  allOpt.textContent = "All apps";
  els.filterApp.append(allOpt);

  const openByApp = state.counts?.open_by_app || {};
  for (const key of sorted) {
    const opt = document.createElement("option");
    opt.value = key;
    const openN = openByApp[key] || 0;
    opt.textContent = openN > 0 ? `${appDisplayName(key)} (${openN})` : appDisplayName(key);
    els.filterApp.append(opt);
  }
  els.filterApp.value = keys.has(prev) ? prev : "";
  state.filters.app = els.filterApp.value;
}

function makeBadge(text, modifier = "") {
  const el = document.createElement("span");
  el.className = modifier ? `badge ${modifier}` : "badge";
  el.textContent = text;
  return el;
}

function statusBadgeModifier(status) {
  if (status === "new") return "badge-accent";
  if (status === "planned") return "badge-warm";
  if (status === "done") return "badge-ok";
  return "";
}

function severityBadgeModifier(sev) {
  if (sev === "high") return "badge-danger";
  if (sev === "medium") return "badge-warm";
  return "";
}

async function patchItem(itemId, patch) {
  banners.clear();
  const resp = await apiFetch(`/api/admin/feedback/${encodeURIComponent(itemId)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
  if (!resp.ok) {
    const data = await resp.json().catch(() => ({}));
    banners.showError(data.detail || "Failed to update feedback item.");
    return null;
  }
  const data = await resp.json();
  const idx = state.items.findIndex((x) => x.id === itemId);
  if (idx !== -1 && data.item) {
    state.items[idx] = data.item;
  }
  if (data.counts) {
    state.counts = data.counts;
  }
  updateCountsUI();
  populateAppFilter();
  renderList();
  return data.item;
}

function buildFeedbackRow(item, { hideAppTag = false } = {}) {
  const details = document.createElement("details");
  details.className = "disclosure-row";
  details.dataset.itemId = item.id;
  details.dataset.appKey = item.app_key;
  accents.apply(details, item.app_key, APP_ACCENT_VARS);
  if (state.openIds.has(item.id)) {
    details.open = true;
  }
  details.addEventListener("toggle", () => {
    if (details.open) state.openIds.add(item.id);
    else state.openIds.delete(item.id);
    toggleAll.sync();
  });

  const summary = document.createElement("summary");
  summary.className = "disclosure-summary";

  const lead = document.createElement("span");
  lead.className = "disclosure-lead";

  if (!hideAppTag) {
    const appTag = document.createElement("span");
    appTag.className = "fb-app-tag";
    const swatch = document.createElement("span");
    swatch.className = "app-accent-dot";
    swatch.setAttribute("aria-hidden", "true");
    appTag.append(swatch);
    const appLabel = document.createElement("span");
    appLabel.textContent = appDisplayName(item.app_key);
    appTag.append(appLabel);
    lead.append(appTag);
  }

  const titleSpan = document.createElement("span");
  titleSpan.className = "disclosure-title";
  titleSpan.textContent = item.title;
  lead.append(titleSpan);

  if (item.occurrences > 1) {
    const occ = document.createElement("span");
    occ.className = "tb-count";
    setCountPill(occ, `×${item.occurrences}`);
    occ.title = `Reported ${item.occurrences} times`;
    lead.append(occ);
  }

  const trail = document.createElement("span");
  trail.className = "disclosure-trail";

  if (item.trigger === "user_request") {
    trail.append(makeBadge("User Request", "badge-accent"));
  }
  trail.append(makeBadge(CATEGORY_LABELS[item.category] || item.category));
  trail.append(makeBadge(SEVERITY_LABELS[item.severity] || item.severity, severityBadgeModifier(item.severity)));
  trail.append(makeBadge(STATUS_LABELS[item.status] || item.status, statusBadgeModifier(item.status)));

  const dateSpan = document.createElement("span");
  dateSpan.className = "disclosure-meta num";
  dateSpan.textContent = formatShortDate(item.last_seen_at || item.created_at);
  trail.append(dateSpan);

  summary.append(lead, trail);
  details.append(summary);

  const body = document.createElement("div");
  body.className = "disclosure-body";

  const detailSec = document.createElement("div");
  detailSec.className = "fb-section";
  const detailLbl = document.createElement("div");
  detailLbl.className = "fb-section-label";
  detailLbl.textContent = "Detail";
  const detailText = document.createElement("p");
  detailText.className = "fb-prose";
  detailText.textContent = item.detail;
  detailSec.append(detailLbl, detailText);
  body.append(detailSec);

  if (item.user_context) {
    const ctxSec = document.createElement("div");
    ctxSec.className = "fb-section";
    const ctxLbl = document.createElement("div");
    ctxLbl.className = "fb-section-label";
    ctxLbl.textContent =
      item.trigger === "user_request" ? "What the user asked for / was doing" : "User context";
    const ctxBox = document.createElement("div");
    ctxBox.className = "fb-callout fb-callout-user";
    ctxBox.textContent = item.user_context;
    ctxSec.append(ctxLbl, ctxBox);
    body.append(ctxSec);
  }

  if (item.suggested_fix) {
    const sugSec = document.createElement("div");
    sugSec.className = "fb-section";
    const sugLbl = document.createElement("div");
    sugLbl.className = "fb-section-label";
    sugLbl.textContent = "Suggested fix or tool";
    const sugBox = document.createElement("div");
    sugBox.className = "fb-callout";
    sugBox.textContent = item.suggested_fix;
    sugSec.append(sugLbl, sugBox);
    body.append(sugSec);
  }

  const metaBits = [
    `App: ${item.app_key}`,
    item.trigger === "user_request" ? "Source: User Request (logged by agent)" : "Source: Agent Observation",
    item.meta?.model ? `Model: ${item.meta.model}` : "",
    item.meta?.release ? `Release: ${item.meta.release}` : "",
    item.meta?.user_role ? `Role: ${item.meta.user_role}` : "",
    item.meta?.active_tab ? `Tab: ${item.meta.active_tab}` : "",
    `First seen: ${item.created_at.replace("T", " ").replace("Z", " UTC")}`,
    item.occurrences > 1
      ? `Last seen: ${item.last_seen_at.replace("T", " ").replace("Z", " UTC")} (${item.occurrences}×)`
      : "",
  ].filter(Boolean);
  const metaLine = document.createElement("div");
  metaLine.className = "fb-meta-line";
  metaLine.textContent = metaBits.join(" · ");
  body.append(metaLine);

  const triageGrid = document.createElement("div");
  triageGrid.className = "fb-triage-grid";

  const makeSelectField = (labelText, fieldId, choices, value, onChange) => {
    const f = document.createElement("div");
    f.className = "field";
    const lbl = document.createElement("label");
    lbl.htmlFor = fieldId;
    lbl.textContent = labelText;
    const sel = document.createElement("select");
    sel.id = fieldId;
    for (const [val, txt] of Object.entries(choices)) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = txt;
      sel.append(opt);
    }
    sel.value = value;
    sel.addEventListener("change", () => onChange(sel.value));
    f.append(lbl, sel);
    return f;
  };

  triageGrid.append(
    makeSelectField("Status", `fb-status-${item.id}`, STATUS_LABELS, item.status, (v) => {
      patchItem(item.id, { status: v });
    }),
    makeSelectField("Severity", `fb-sev-${item.id}`, SEVERITY_LABELS, item.severity, (v) => {
      patchItem(item.id, { severity: v });
    }),
    makeSelectField("Category", `fb-cat-${item.id}`, CATEGORY_LABELS, item.category, (v) => {
      patchItem(item.id, { category: v });
    }),
  );
  body.append(triageGrid);

  const notesField = document.createElement("div");
  notesField.className = "field";
  const notesId = `fb-notes-${item.id}`;
  const notesLbl = document.createElement("label");
  notesLbl.htmlFor = notesId;
  notesLbl.textContent = "Notes";
  const notesArea = document.createElement("textarea");
  notesArea.id = notesId;
  notesArea.rows = 2;
  notesArea.maxLength = 2000;
  notesArea.placeholder = "Add triage notes, link to a commit, or jot ideas…";
  notesArea.value = item.admin_notes || "";
  disableAutofill(notesArea);
  notesField.append(notesLbl, notesArea);
  body.append(notesField);

  const actionsBar = document.createElement("div");
  actionsBar.className = "fb-actions-bar";

  const leftActions = document.createElement("div");
  leftActions.className = "fb-actions-group";

  const saveNotesBtn = document.createElement("button");
  saveNotesBtn.type = "button";
  saveNotesBtn.className = "btn btn-sm";
  saveNotesBtn.textContent = "Save Notes";
  saveNotesBtn.addEventListener("click", async () => {
    saveNotesBtn.disabled = true;
    try {
      const saved = await patchItem(item.id, { admin_notes: notesArea.value });
      if (saved) banners.showBanner("Notes saved.", "ok");
    } finally {
      saveNotesBtn.disabled = false;
    }
  });

  const copyWrap = document.createElement("span");
  copyWrap.className = "copy-wrap";
  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "btn btn-sm";
  const copyLabel = document.createElement("span");
  copyLabel.textContent = "Copy as Prompt";
  copyBtn.append(tbIcon("copy", "sm"), copyLabel);
  copyBtn.addEventListener("click", () => {
    copyPromptText(copyBtn, formatItemAsPrompt({ ...item, admin_notes: notesArea.value }));
  });
  const copyTip = document.createElement("span");
  copyTip.className = "copy-tip";
  copyTip.setAttribute("role", "status");
  copyWrap.append(copyBtn, copyTip);

  leftActions.append(saveNotesBtn, copyWrap);

  const rightActions = document.createElement("div");
  rightActions.className = "fb-actions-group";

  const quickStatusBtn = document.createElement("button");
  quickStatusBtn.type = "button";
  quickStatusBtn.className = item.status === "done" ? "btn btn-sm" : "btn btn-primary btn-sm";
  quickStatusBtn.textContent = item.status === "done" ? "Reopen" : "Mark Done";
  quickStatusBtn.addEventListener("click", () => {
    patchItem(item.id, { status: item.status === "done" ? "new" : "done" });
  });

  const delBtn = document.createElement("button");
  delBtn.type = "button";
  delBtn.className = "btn btn-danger-ghost btn-sm";
  delBtn.textContent = "Delete";
  delBtn.setAttribute("aria-label", `Delete feedback "${item.title}"`);
  delBtn.addEventListener("click", () => {
    state.pendingDeleteId = item.id;
    els.deleteMessage.textContent = `Permanently delete "${item.title}" (${appDisplayName(item.app_key)})?`;
    openDialog(els.deleteDialog);
  });

  rightActions.append(quickStatusBtn, delBtn);
  actionsBar.append(leftActions, rightActions);
  body.append(actionsBar);

  details.append(body);
  return details;
}

function renderList() {
  const visible = getFilteredItems();
  els.listContainer.textContent = "";
  els.copyVisibleBtn.hidden = visible.length === 0;
  els.empty.hidden = visible.length > 0;
  if (visible.length === 0) {
    els.emptyMsg.textContent =
      state.items.length === 0
        ? "No agent feedback has been logged yet. When an app advisor spots a missing tool, snag, or user wish, it will appear here."
        : "No feedback items match the current filter.";
    toggleAll.sync();
    return;
  }

  const mode = state.filters.groupBy;
  if (mode === "none") {
    const section = document.createElement("section");
    section.className = "disclosure-list";
    section.setAttribute("aria-label", "Feedback items");
    for (const item of visible) {
      section.append(buildFeedbackRow(item));
    }
    els.listContainer.append(section);
  } else {
    const groups = new Map();
    for (const item of visible) {
      const gKey = mode === "app" ? item.app_key : item.category;
      if (!groups.has(gKey)) groups.set(gKey, []);
      groups.get(gKey).push(item);
    }

    const sortedKeys = [...groups.keys()].sort((a, b) => {
      const la = mode === "app" ? appDisplayName(a) : CATEGORY_LABELS[a] || a;
      const lb = mode === "app" ? appDisplayName(b) : CATEGORY_LABELS[b] || b;
      return la.localeCompare(lb);
    });

    for (const gKey of sortedKeys) {
      const gItems = groups.get(gKey);
      const wrapper = document.createElement("section");
      wrapper.className = "fb-group";
      if (mode === "app") {
        wrapper.dataset.appKey = gKey;
        accents.apply(wrapper, gKey, APP_ACCENT_VARS);
      }

      const heading = document.createElement("h2");
      heading.className = "fb-group-header";
      if (mode === "app") {
        const swatch = document.createElement("span");
        swatch.className = "app-accent-dot";
        swatch.setAttribute("aria-hidden", "true");
        heading.append(swatch);
      }
      const labelSpan = document.createElement("span");
      labelSpan.textContent =
        mode === "app" ? appDisplayName(gKey) : CATEGORY_LABELS[gKey] || gKey;
      const countSpan = document.createElement("span");
      countSpan.className = "tb-count";
      setCountPill(countSpan, gItems.length);
      heading.append(labelSpan, countSpan);

      const list = document.createElement("div");
      list.className = "disclosure-list";
      for (const item of gItems) {
        list.append(buildFeedbackRow(item, { hideAppTag: mode === "app" }));
      }

      wrapper.append(heading, list);
      els.listContainer.append(wrapper);
    }
  }

  toggleAll.sync();
}

const signIn = createPortalSignIn({
  signinView: els.signinView,
  gsiSlot: els.gsiSlot,
  signinError: els.signinError,
  getClientId: () => state.publicConfig.google_oauth_client_id,
  onSignedIn: async (session) => {
    state.session = session;
    accents.merge(session);
    await enterFeedbackIfAllowed();
  },
});

async function loadFeedback() {
  banners.clear();
  const resp = await apiFetch("/api/admin/feedback", { cache: "no-store" });
  if (resp.status === 401) {
    showView("signin");
    signIn.render();
    return;
  }
  if (resp.status === 403) {
    showView("forbidden");
    return;
  }
  if (!resp.ok) {
    const data = await resp.json().catch(() => ({}));
    banners.showError(data.detail || "Unable to load feedback.");
    return;
  }
  const data = await resp.json();
  accents.merge(data);
  state.items = data.items || [];
  state.counts = data.counts || {};
  state.appNames = data.app_names || {};
  updateCountsUI();
  populateAppFilter();
  renderList();
}

async function enterFeedbackIfAllowed() {
  if (!state.session?.is_super_admin) {
    showView("forbidden");
    return;
  }
  els.userEmail.textContent = `${state.session.user.email} (Super Admin)`;
  showView("feedback");
  await loadFeedback();
}

els.statusPills.addEventListener("click", (e) => {
  const target = e.target;
  const btn = target instanceof Element ? target.closest("button[data-status]") : null;
  if (!(btn instanceof HTMLButtonElement)) return;
  state.filters.status = btn.dataset.status || "open";
  updateCountsUI();
  renderList();
});

els.filterApp.addEventListener("change", () => {
  state.filters.app = els.filterApp.value;
  renderList();
});
els.filterCategory.addEventListener("change", () => {
  state.filters.category = els.filterCategory.value;
  renderList();
});
els.filterTrigger.addEventListener("change", () => {
  state.filters.trigger = els.filterTrigger.value;
  renderList();
});
els.groupBy.addEventListener("change", () => {
  state.filters.groupBy = els.groupBy.value;
  renderList();
});
els.filterQuery.addEventListener("input", () => {
  state.filters.query = els.filterQuery.value;
  renderList();
});
els.filterForm.addEventListener("submit", (e) => e.preventDefault());

els.copyVisibleBtn.addEventListener("click", () => {
  const visible = getFilteredItems();
  if (visible.length === 0) return;
  const text = [
    `## Personal Toolbox Feedback (${visible.length} item${visible.length === 1 ? "" : "s"})`,
    "",
    ...visible.map(formatItemAsPrompt),
  ].join("\n\n");
  copyPromptText(els.copyVisibleBtn, text);
});

els.refreshBtn.addEventListener("click", loadFeedback);

els.deleteDialog.addEventListener("close", async () => {
  const choice = els.deleteDialog.returnValue;
  els.deleteDialog.returnValue = "";
  const targetId = state.pendingDeleteId;
  state.pendingDeleteId = null;
  if (choice !== "delete" || !targetId) return;

  banners.clear();
  try {
    const resp = await apiFetch(`/api/admin/feedback/${encodeURIComponent(targetId)}`, {
      method: "DELETE",
    });
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      banners.showError(data.detail || "Failed to delete feedback item.");
      return;
    }
    const data = await resp.json();
    state.items = state.items.filter((x) => x.id !== targetId);
    state.openIds.delete(targetId);
    if (data.counts) state.counts = data.counts;
    updateCountsUI();
    populateAppFilter();
    renderList();
    banners.showBanner("Feedback item deleted.", "ok");
  } catch {
    banners.showError("Network error while deleting feedback item.");
  }
});

els.signoutBtn.addEventListener("click", async () => {
  await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
  state.session = null;
  showView("signin");
  signIn.render();
});

async function init() {
  try {
    const cfgResp = await fetch("/api/public-config", { cache: "no-store" });
    if (cfgResp.ok) {
      state.publicConfig = await cfgResp.json();
      accents.merge(state.publicConfig);
      document.title = `Feedback | ${state.publicConfig.hub_title}`;
      els.signinTitle.textContent = `${state.publicConfig.hub_title} Feedback`;
      els.feedbackHeading.textContent = `${state.publicConfig.hub_title} Feedback`;
    }
  } catch {
    // Keep default title
  }

  try {
    const meResp = await apiFetch("/api/me", { cache: "no-store" });
    if (meResp.ok) {
      state.session = await meResp.json();
      accents.merge(state.session);
      await enterFeedbackIfAllowed();
      return;
    }
  } catch {
    // Fall through to sign-in
  }

  showView("signin");
  signIn.render();
}

init();
