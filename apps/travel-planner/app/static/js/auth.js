import {
  fetchBootstrap,
  initGoogleSignIn,
  initShortcutsDialog,
  openDialog,
  purgeOnSignOut,
} from "toolbox-ui";
import { makeUiIcon } from "../travel_utils.js";
import { apiJson, setUnauthorizedHandler } from "./api.js";
import {
  appShell,
  authError,
  authView,
  deleteTripBtn,
  editTripBtn,
  emptyNewTripBtn,
  emptyStateCopy,
  flushPendingToastCommit,
  googleSlot,
  memberQuotaCard,
  memberQuotaDetail,
  memberQuotaFill,
  memberQuotaPct,
  modelSelect,
  newTripBtn,
  suiteMenu,
} from "./dom.js";
import { BOOT, MODEL_STORAGE_KEY, formatCompactTokens, state } from "./state.js";

let shortcutsCtrl = null;
let googleSignInCtrl = null;

const authHandlers = {
  closeEventSource: () => {},
  clearStreamingControllers: () => {},
  loadTrips: async () => {},
};

export function configureAuthHandlers(handlers = {}) {
  Object.assign(authHandlers, handlers);
}

export function initShortcuts() {
  shortcutsCtrl = initShortcutsDialog({
    appShell,
    shortcuts: [
      { keys: ["Ctrl/⌘", "B"], description: "Toggle sidebar" },
      { keys: ["/"], description: "Focus chat composer" },
      { keys: ["1–4"], description: "Switch trip stage" },
      { keys: ["Esc"], description: "Close drawer / popover / split" },
      { keys: ["?"], description: "Toggle this shortcuts guide" },
    ],
  });
  return shortcutsCtrl;
}

export function getShortcutsCtrl() {
  return shortcutsCtrl;
}

export function renderSuiteMenu() {
  if (!suiteMenu) return;
  const user = state.me?.user || null;
  const isAdmin = user?.role === "admin";
  suiteMenu.setUtilities(
    isAdmin
      ? [{ id: "admin-usage-btn", label: "Usage", icon: "info", onClick: openUsageDialog }]
      : [],
  );
  suiteMenu.setSuite(state.suite || state.me?.suite || null, user);
}

export function showAuthView(message = "") {
  state.me = null;
  state.suite = null;
  suiteMenu?.close();
  suiteMenu?.setUtilities([]);
  suiteMenu?.setSuite(null, null);
  shortcutsCtrl?.close();
  authHandlers.closeEventSource();
  authHandlers.clearStreamingControllers();
  appShell.hidden = true;
  authView.hidden = false;
  if (message) {
    authError.textContent = message;
    authError.hidden = false;
  } else {
    authError.hidden = true;
  }
  renderGoogleButton();
}

setUnauthorizedHandler(showAuthView);

export function renderGoogleButton() {
  if (!BOOT.googleClientId) {
    authError.textContent = "Google Sign-In Client ID is not configured on this server.";
    authError.hidden = false;
    return;
  }
  if (!window.google?.accounts?.id) {
    window.setTimeout(renderGoogleButton, 250);
    return;
  }
  if (!googleSignInCtrl) {
    googleSignInCtrl = initGoogleSignIn({
      slot: googleSlot,
      clientId: BOOT.googleClientId,
      width: 280,
      onCredential: async (credential) => {
        try {
          authError.hidden = true;
          await apiJson("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential }),
          });
          await bootstrapApp();
        } catch (err) {
          authError.textContent = err.message || "Sign-in failed.";
          authError.hidden = false;
        }
      },
    });
  } else {
    googleSignInCtrl.render();
  }
}

export async function logout() {
  suiteMenu?.close();
  await flushPendingToastCommit();
  try {
    await apiJson("/api/auth/logout", { method: "POST" });
  } catch {
    // ignore
  }
  // Clear cached private trip plans & offline checklist overrides on sign-out
  try {
    await purgeOnSignOut({
      localStorageKeys: [
        "travel_offline_saved_trips_v1",
        "travel_plan_checklist_state_v1",
        "travel_plan_checklist_queue_v1",
      ],
    });
    const reg = await navigator.serviceWorker?.ready;
    (reg?.active || navigator.serviceWorker?.controller)?.postMessage({ type: "CLEAR_USER_CACHES" });
  } catch {
    // ignore
  }
  state.me = null;
  state.suite = null;
  state.trips = [];
  state.tripDetail = null;
  state.activeTripId = "";
  showAuthView();
}

export function populateModels() {
  const models = state.me?.available_models || [];
  modelSelect.replaceChildren(new Option("Auto (by task)", ""));
  for (const m of models) {
    modelSelect.append(new Option(m.label, m.id));
  }
  const validIds = new Set(["", ...models.map((m) => m.id)]);
  try {
    const saved = localStorage.getItem(MODEL_STORAGE_KEY);
    if (saved !== null && validIds.has(saved)) {
      state.selectedModel = saved;
      modelSelect.value = saved;
    } else if (state.selectedModel !== null && validIds.has(state.selectedModel)) {
      modelSelect.value = state.selectedModel;
    }
  } catch {
    if (state.selectedModel !== null && validIds.has(state.selectedModel)) {
      modelSelect.value = state.selectedModel;
    }
  }
}

export function renderMemberQuota() {
  if (!memberQuotaCard) return;
  const me = state.me;
  if (!me || me.user?.role === "admin") {
    memberQuotaCard.hidden = true;
    return;
  }
  const usage = me.usage || {};
  const lim = me.limits || {};
  const usedTokens = Number(usage.input_tokens || 0) + Number(usage.output_tokens || 0);
  const usedUsd = Number(usage.estimated_cost_usd || 0);
  const usdCap = Number(lim.member_monthly_usd_limit || 0);
  const tokCap = Number(lim.member_monthly_token_limit || me.monthly_limit || 0);

  let pct = 0;
  let detailText = "";
  if (usdCap > 0) {
    pct = Math.min(100, Math.round((usedUsd / usdCap) * 100));
    detailText = `$${usedUsd.toFixed(2)} / $${usdCap.toFixed(2)} this month (${formatCompactTokens(usedTokens)} tok)`;
  } else if (tokCap > 0) {
    pct = Math.min(100, Math.round((usedTokens / tokCap) * 100));
    detailText = `${formatCompactTokens(usedTokens)} / ${formatCompactTokens(tokCap)} tokens this month`;
  } else {
    detailText = `${formatCompactTokens(usedTokens)} tokens · $${usedUsd.toFixed(2)} this month`;
  }

  const tone = pct >= 95 ? "danger" : (pct >= 80 ? "warm" : "");
  memberQuotaPct.textContent = (usdCap > 0 || tokCap > 0) ? `${pct}%` : `${usage.turns || 0} turns`;
  const ratio = (usdCap > 0 || tokCap > 0) ? Math.max(0, Math.min(1, pct / 100)) : 0;
  memberQuotaFill.style.setProperty("--progress", String(ratio));
  memberQuotaFill.className = `quota-bar-fill ${tone}`.trim();
  memberQuotaDetail.textContent = detailText;
  memberQuotaCard.hidden = false;
}

export async function refreshMemberQuota() {
  if (!state.me || state.me.user?.role === "admin") return;
  try {
    const fresh = await apiJson("/api/bootstrap");
    state.me.usage = fresh.usage;
    state.me.limits = fresh.limits;
    state.me.monthly_limit = fresh.monthly_limit;
    renderMemberQuota();
  } catch {
    // ignore background refresh error
  }
}

export async function bootstrapApp() {
  const boot = await fetchBootstrap({ urls: ["/api/bootstrap", "/api/me"] });
  if (!boot.authenticated || !boot.raw) {
    showAuthView();
    return;
  }
  state.me = boot.raw;
  state.suite = boot.suite || boot.raw.suite || null;
  authView.hidden = true;
  appShell.hidden = false;

  const u = state.me.user;
  const isAdmin = u.role === "admin";
  newTripBtn.hidden = !isAdmin;
  emptyNewTripBtn.hidden = !isAdmin;
  editTripBtn.hidden = !isAdmin;
  deleteTripBtn.hidden = !isAdmin;
  if (!isAdmin) {
    emptyStateCopy.textContent = "Trips your admin invites you to will appear in the sidebar. Select one to explore, chat, comment, and approve options together.";
  }

  renderSuiteMenu();
  renderMemberQuota();
  populateModels();
  await authHandlers.loadTrips();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
  }
}

// ── Admin Usage Dialog ──────────────────────────────────────────────────

export async function openUsageDialog() {
  const usageDialog = /** @type {HTMLDialogElement | null} */ (document.getElementById("usage-dialog"));
  const wrap = document.getElementById("usage-table-wrap");
  wrap.textContent = "Loading…";
  openDialog(usageDialog, { initialFocus: '#usage-dialog button[value="close"]' });
  try {
    const data = await apiJson("/api/usage/summary");
    const users = data.users || [];
    const lim = data.limits || {};
    const appUse = data.app_api_usage || {};
    const summaryParts = [];
    if (appUse.estimated_cost_usd !== undefined) {
      summaryParts.push(`App API spend this month: $${Number(appUse.estimated_cost_usd).toFixed(2)}`);
    }
    if (lim.app_monthly_usd_limit > 0) summaryParts.push(`App cap: $${Number(lim.app_monthly_usd_limit).toFixed(2)}/mo`);
    if (lim.member_monthly_usd_limit > 0) summaryParts.push(`Per-member cap: $${Number(lim.member_monthly_usd_limit).toFixed(2)}/mo`);
    if (lim.member_monthly_token_limit > 0) summaryParts.push(`Per-member tokens: ${Number(lim.member_monthly_token_limit).toLocaleString()}/mo`);
    if (lim.app_monthly_token_limit > 0) summaryParts.push(`App tokens: ${Number(lim.app_monthly_token_limit).toLocaleString()}/mo`);

    const note = document.createElement("p");
    note.className = "muted-small";
    const rawWake = String(state.me?.suite?.wake_origin ?? BOOT.wakeOrigin ?? "").trim().replace(/\/+$/, "");
    const wakeOrigin = /^https?:\/\//i.test(rawWake) ? rawWake : "";
    const prefixText = summaryParts.length ? `${summaryParts.join(" · ")} · ` : "No monthly API caps set · ";
    if (wakeOrigin) {
      note.append(document.createTextNode(prefixText));
      const link = document.createElement("a");
      link.className = "inline-icon-link";
      link.href = `${wakeOrigin}/admin`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      const linkLbl = document.createElement("span");
      linkLbl.textContent = "Manage limits at Wake Hub Admin";
      link.append(linkLbl, makeUiIcon("arrow-up-right"));
      note.append(link);
    } else {
      note.textContent = `${prefixText}Configure limits in .env or allowlist JSON.`;
    }

    const tableWrap = document.createElement("div");
    tableWrap.className = "table-wrapper";
    const table = document.createElement("table");
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    for (const heading of ["User", "Role", "Turns", "In", "Out", "Est. API USD"]) {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = heading;
      headRow.append(th);
    }
    thead.append(headRow);
    const tbody = document.createElement("tbody");
    for (const u of users) {
      const tr = document.createElement("tr");
      const cells = [
        { val: u.name || u.email, num: false },
        { val: u.role, num: false },
        { val: u.turns, num: true },
        { val: u.input_tokens.toLocaleString(), num: true },
        { val: u.output_tokens.toLocaleString(), num: true },
        { val: `$${u.estimated_cost_usd.toFixed(2)}`, num: true },
      ];
      for (const cell of cells) {
        const td = document.createElement("td");
        if (cell.num) td.className = "num";
        td.textContent = String(cell.val);
        tr.append(td);
      }
      tbody.append(tr);
    }
    table.append(thead, tbody);
    tableWrap.append(table);
    wrap.replaceChildren(note, tableWrap);
  } catch (err) {
    wrap.textContent = err.message;
  }
}
