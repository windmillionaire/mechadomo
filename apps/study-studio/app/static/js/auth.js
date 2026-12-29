import {
  closeDialog,
  fetchBootstrap,
  flushPendingUndoCommits,
  initGoogleSignIn,
  initShortcutsDialog,
  openDialog,
  purgeOnSignOut,
  tbIcon,
} from "toolbox-ui";
import { api } from "./api.js";
import {
  closePopover,
  els,
  renderLevelOptions,
  renderModelOptions,
  setDrawerOpen,
} from "./dom.js";
import { boot, state } from "./state.js";

let _gsiCtrl = null;
let _gsiPollTimer = null;
let _shortcutsCtrl = null;

const authHandlers = {
  onShowAuthView: () => {},
  onAfterAuth: async () => {},
  onLogoutCleanup: () => {},
};

export function configureAuthHandlers(handlers = {}) {
  Object.assign(authHandlers, handlers);
}

export function initShortcuts() {
  _shortcutsCtrl = initShortcutsDialog({
    dialog: els.shortcutsDialog,
    appShell: els.appShell,
    shortcuts: [
      { keys: ["Ctrl/Cmd", "B"], description: "Toggle topics sidebar" },
      { keys: ["/"], description: "Focus message or topic search" },
      { keys: ["Enter"], description: "Send message" },
      { keys: ["Shift", "Enter"], description: "New line in message" },
      { keys: ["Esc"], description: "Close drawer or exit full screen" },
      { keys: ["?"], description: "Show keyboard shortcuts" },
    ],
  });
  els.suiteMenu?.addEventListener("tb-shortcuts", () => {
    _shortcutsCtrl.open();
  });
  els.suiteMenu?.addEventListener("tb-logout", () => {
    handleLogout();
  });
  return _shortcutsCtrl;
}

export function renderMemberQuota() {
  if (!els.quotaMeter) return;
  if (!state.user || state.user.role === "admin") {
    els.quotaMeter.hidden = true;
    return;
  }
  const usage = state.usage || {};
  const lim = state.limits || {};
  const usdUsed = Number(usage.estimated_cost_usd || 0);
  const tokUsed = Number(usage.input_tokens || 0) + Number(usage.output_tokens || 0);
  const usdLimit = Number(lim.member_monthly_usd_limit || 0);
  const tokLimit = Number(lim.member_monthly_token_limit || state.monthlyLimit || 0);

  let pct = null;
  if (usdLimit > 0) {
    pct = Math.min(100, Math.round((usdUsed / usdLimit) * 100));
    els.quotaMeterLabel.textContent = "Monthly quota";
    els.quotaMeterValue.textContent = `$${usdUsed.toFixed(2)} / $${usdLimit.toFixed(2)}`;
  } else if (tokLimit > 0) {
    pct = Math.min(100, Math.round((tokUsed / tokLimit) * 100));
    const fmtTok = (n) => (n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}M` : n >= 1000 ? `${Math.round(n / 1000)}K` : String(n));
    els.quotaMeterLabel.textContent = "Monthly tokens";
    els.quotaMeterValue.textContent = `${fmtTok(tokUsed)} / ${fmtTok(tokLimit)}`;
  } else {
    els.quotaMeterLabel.textContent = "This month";
    const turns = Number(usage.turns || 0);
    els.quotaMeterValue.textContent = `${turns} turn${turns === 1 ? "" : "s"}`;
  }

  if (pct !== null && els.quotaBarTrack && els.quotaBarFill) {
    els.quotaBarTrack.hidden = false;
    els.quotaBarFill.style.setProperty("--progress", String(Math.max(0, Math.min(1, pct / 100))));
    els.quotaBarFill.classList.toggle("danger", pct >= 95);
    els.quotaBarFill.classList.toggle("warm", pct >= 75 && pct < 95);
  } else if (els.quotaBarTrack) {
    els.quotaBarTrack.hidden = true;
  }
  els.quotaMeter.hidden = false;
}

export async function refreshMemberQuota() {
  if (!state.user || state.user.role === "admin") return;
  try {
    const me = await api("/api/me");
    state.usage = me.usage || state.usage;
    state.limits = me.limits || state.limits;
    state.monthlyLimit = me.monthly_limit || 0;
    renderMemberQuota();
  } catch { /* ignore */ }
}

export function initGoogleButton() {
  if (!boot.googleClientId) {
    els.authError.textContent = "GOOGLE_OAUTH_CLIENT_ID is not configured yet.";
    els.authError.hidden = false;
    return;
  }
  if (_gsiPollTimer !== null) {
    clearTimeout(_gsiPollTimer);
    _gsiPollTimer = null;
  }
  const mount = () => {
    if (!window.google?.accounts?.id) {
      _gsiPollTimer = setTimeout(mount, 200);
      return;
    }
    _gsiPollTimer = null;
    if (_gsiCtrl) {
      _gsiCtrl.render();
      return;
    }
    _gsiCtrl = initGoogleSignIn({
      slot: els.googleSlot,
      clientId: boot.googleClientId,
      onCredential: async (credential) => {
        try {
          els.authError.hidden = true;
          await api("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential }),
          });
          await bootAuthenticated();
        } catch (err) {
          showAuthView(err.message);
        }
      },
    });
  };
  mount();
}

export function showAuthView(errorMsg = "") {
  els.suiteMenu?.close?.();
  if (els.shortcutsDialog?.open) closeDialog(els.shortcutsDialog, "");
  authHandlers.onShowAuthView();
  state.user = null;
  els.suiteMenu?.setUtilities?.([]);
  els.suiteMenu?.setSuite?.(null, null);
  state.searchResults = null;
  if (els.searchResultsPanel) {
    els.searchResultsPanel.replaceChildren();
    els.searchResultsPanel.hidden = true;
  }
  if (els.pinnedTurnsBtn) els.pinnedTurnsBtn.hidden = true;
  closePopover(els.pinnedTurnsPopover);
  closePopover(els.newArtifactPopover);
  els.appShell.hidden = true;
  els.authView.hidden = false;
  if (errorMsg) {
    els.authError.textContent = errorMsg;
    els.authError.hidden = false;
  } else {
    els.authError.hidden = true;
  }
  initGoogleButton();
}

export async function handleLogout() {
  els.suiteMenu?.close?.();
  setDrawerOpen(false);
  flushPendingUndoCommits({ keepalive: true });
  authHandlers.onLogoutCleanup();
  state.activeTestDraft = null;
  state.topicSearchQuery = "";
  state.searchResults = null;
  if (els.topicSearchInput) els.topicSearchInput.value = "";
  try {
    await api("/api/auth/logout", { method: "POST" });
  } catch { /* ignore */ }
  await purgeOnSignOut({ dataCachePrefix: "study-data-" });
  state.user = null;
  window.Sentry?.setUser(null);
  showAuthView();
}

export async function openUsageDialog(selectedMonth = "") {
  setDrawerOpen(false);
  els.usageTableWrap.textContent = "Loading monthly usage…";
  openDialog(els.usageDialog, { initialFocus: '#usage-dialog button[value="close"]' });
  try {
    const query = selectedMonth ? `?month=${encodeURIComponent(selectedMonth)}` : "";
    const data = await api(`/api/usage/summary${query}`);
    const activeMonth = data.month || selectedMonth || "";
    const months = Array.isArray(data.available_months) && data.available_months.length
      ? data.available_months
      : (activeMonth ? [activeMonth] : []);
    if (els.usageMonthSelect) {
      els.usageMonthSelect.replaceChildren();
      for (const m of months) {
        const opt = document.createElement("option");
        opt.value = m;
        opt.textContent = m;
        els.usageMonthSelect.append(opt);
      }
      if (activeMonth) els.usageMonthSelect.value = activeMonth;
    }
    if (els.usageExportCsvBtn) {
      els.usageExportCsvBtn.href = activeMonth
        ? `/api/usage/export?month=${encodeURIComponent(activeMonth)}`
        : "/api/usage/export";
    }
    const scroller = document.createElement("div");
    scroller.className = "tb-table-wrapper stackable";
    scroller.tabIndex = 0;
    scroller.setAttribute("role", "region");
    scroller.setAttribute("aria-labelledby", "usage-dialog-title");

    const table = document.createElement("table");
    const columns = [
      { label: "User", num: false },
      { label: "Role", num: false },
      { label: "Turns", num: true },
      { label: "Input", num: true },
      { label: "Output", num: true },
      { label: "Cached", num: true },
      { label: "Est. Cost", num: true },
    ];
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    for (const col of columns) {
      const th = document.createElement("th");
      th.scope = "col";
      if (col.num) th.className = "num";
      th.textContent = col.label;
      headRow.append(th);
    }
    thead.append(headRow);
    table.append(thead);

    const tbody = document.createElement("tbody");
    const adminUsesAntigravity = (boot.adminAuthMode || "antigravity") !== "api_key";
    for (const u of data.users) {
      const tr = document.createElement("tr");
      const markAdmin = adminUsesAntigravity && u.role === "admin";
      const costStr = `$${Number(u.estimated_cost_usd || 0).toFixed(2)}${markAdmin ? "*" : ""}`;
      const roleText = u.role ? u.role[0].toUpperCase() + u.role.slice(1) : "";
      const vals = [
        u.email,
        roleText,
        String(u.turns || 0),
        (u.input_tokens || 0).toLocaleString(),
        (u.output_tokens || 0).toLocaleString(),
        (u.cache_read_tokens || 0).toLocaleString(),
        costStr,
      ];
      vals.forEach((val, idx) => {
        const td = document.createElement("td");
        td.dataset.label = columns[idx].label;
        if (columns[idx].num) td.className = "num";
        if (idx === 1) {
          const pill = document.createElement("span");
          pill.className = u.role === "admin" ? "badge badge-accent" : "badge";
          pill.textContent = val;
          td.append(pill);
        } else {
          td.textContent = val;
        }
        tr.append(td);
      });
      tbody.append(tr);
    }
    table.append(tbody);
    scroller.append(table);
    const note = document.createElement("p");
    note.className = "usage-footnote";
    note.textContent = adminUsesAntigravity
      ? "* Estimated at paid Gemini API rates (admin turns use your Antigravity subscription)."
      : "Estimated at paid Gemini API rates (all roles use GEMINI_API_KEY).";
    const lim = data.limits || {};
    const appUse = data.app_api_usage || {};
    const limBits = [];
    if (appUse.estimated_cost_usd !== undefined) {
      limBits.push(`Member API spend: $${Number(appUse.estimated_cost_usd).toFixed(2)}`);
    }
    if (lim.app_monthly_usd_limit > 0) limBits.push(`App cap: $${Number(lim.app_monthly_usd_limit).toFixed(2)}/mo`);
    if (lim.member_monthly_usd_limit > 0) limBits.push(`Per-member cap: $${Number(lim.member_monthly_usd_limit).toFixed(2)}/mo`);
    if (lim.member_monthly_token_limit > 0) limBits.push(`Per-member tokens: ${Number(lim.member_monthly_token_limit).toLocaleString()}/mo`);
    if (lim.app_monthly_token_limit > 0) limBits.push(`App tokens: ${Number(lim.app_monthly_token_limit).toLocaleString()}/mo`);
    const limLine = document.createElement("p");
    limLine.className = "usage-footnote";
    limLine.style.margin = "0";
    const prefixText = limBits.length ? `${limBits.join(" · ")} (` : "No monthly API caps set (";
    limLine.append(document.createTextNode(prefixText));
    if (state.wakeOrigin) {
      const adminLink = document.createElement("a");
      adminLink.className = "inline-icon-link";
      adminLink.href = `${state.wakeOrigin}/admin`;
      adminLink.target = "_blank";
      adminLink.rel = "noopener noreferrer";
      const admLbl = document.createElement("span");
      admLbl.textContent = "Manage limits in Wake Hub Admin";
      adminLink.append(admLbl, tbIcon("external", "sm"));
      limLine.append(adminLink);
    } else {
      limLine.append(document.createTextNode("configure limits in .env or allowlist JSON"));
    }
    limLine.append(document.createTextNode(")."));
    els.usageTableWrap.replaceChildren(limLine, scroller, note);
  } catch (err) {
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message || "Failed to load usage.";
    els.usageTableWrap.replaceChildren(errP);
    if (window.Sentry?.captureException) window.Sentry.captureException(err);
  }
}

export function initUsageDialog() {
  els.usageDialogClose?.addEventListener("click", () => closeDialog(els.usageDialog, "close"));
  els.usageMonthSelect?.addEventListener("change", () => {
    openUsageDialog(els.usageMonthSelect.value);
  });
  els.usageDialog?.addEventListener("close", () => {
    els.usageDialog.returnValue = "";
  });
}

export async function bootAuthenticated() {
  const bootRes = await fetchBootstrap({ urls: ["/api/bootstrap", "/api/me"] });
  if (!bootRes.authenticated || !bootRes.raw) {
    throw new Error("Sign in required.");
  }
  const me = bootRes.raw;
  state.user = me.user;
  state.usage = me.usage || null;
  state.limits = me.limits || null;
  state.monthlyLimit = me.monthly_limit || 0;
  state.availableModels = Array.isArray(me.available_models) ? me.available_models : [];
  window.Sentry?.setUser({ id: me.user.id, username: me.user.role });
  state.defaultModel = me.default_model || "";
  state.defaultLevel = me.default_level || "college";
  const suite = me.suite || {
    suite_apps: me.suite_apps || [],
    wake_origin: me.wake_origin ?? boot.wakeOrigin ?? "",
    is_admin: Boolean(me.is_admin || me.user?.role === "admin"),
  };
  const rawWake = String(suite.wake_origin ?? "").trim().replace(/\/+$/, "");
  state.wakeOrigin = /^https?:\/\//i.test(rawWake) ? rawWake : "";
  const isAdmin = me.user.role === "admin";
  // Must call setUtilities() BEFORE setSuite() because setUtilities recreates the internal menu controller
  els.suiteMenu?.setUtilities?.(
    isAdmin
      ? [{ id: "admin-usage-btn", label: "Usage", icon: "info", onClick: () => openUsageDialog("") }]
      : [],
  );
  els.suiteMenu?.setSuite?.(suite, me.user);
  renderModelOptions(me.available_models, state.defaultModel);
  renderLevelOptions(me.available_levels, state.defaultLevel);
  renderMemberQuota();
  els.authView.hidden = true;
  els.appShell.hidden = false;

  await authHandlers.onAfterAuth();
}
