/* Giving Planner — Organization Profile, ProPublica 990 Picker & Effectiveness Audit Modal */

import { attachAutofillPane, closeDialog, flashAutofilled, getEffectiveTimezone, swapPanel, tbIcon } from "toolbox-ui";
import { apiFetch } from "../api.js";
import { $, applyNoAutofill, confirmAction, openModal, resetAutofillCtrl, showToast } from "../dom.js";
import { switchTab } from "../routing.js";
import { EXTERNAL_RATING_LABELS, appHooks, state } from "../state.js";
import { enrichSingleOrg } from "../views/org_shared.js";

let orgAutofillCtrl = null;

const AUDIT_SCORE_FIELDS = [
  { id: "audit-evidence", label: "Evidence & Outcomes" },
  { id: "audit-cost-eff", label: "Cost-Effectiveness" },
  { id: "audit-room", label: "Room for Funding" },
  { id: "audit-transparency", label: "Transparency & 990" },
  { id: "audit-alignment", label: "Values Alignment" },
];

function _syncAuditScoreSteppers() {
  let sum = 0;
  let count = 0;
  for (const { id } of AUDIT_SCORE_FIELDS) {
    const input = $(id);
    const raw = input ? String(input.value ?? "").trim() : "";
    const parsed = raw !== "" ? Number(raw) : null;
    const valid = parsed !== null && !Number.isNaN(parsed) && parsed >= 1 && parsed <= 5 ? Math.round(parsed) : null;
    if (valid !== null) {
      sum += valid;
      count += 1;
    }
    const readout = document.querySelector(`[data-score-readout="${id}"]`);
    if (readout) {
      readout.textContent = valid !== null ? `${valid} / 5` : "— / 5";
    }
    const host = document.querySelector(`[data-stepper-for="${id}"]`);
    if (host) {
      host.querySelectorAll("button[data-score-val]").forEach((btn) => {
        const bVal = Number(btn.getAttribute("data-score-val"));
        const checked = valid === bVal;
        btn.setAttribute("aria-checked", checked ? "true" : "false");
        btn.classList.toggle("is-selected", checked);
      });
    }
  }
  const avgEl = $("audit-live-avg");
  if (avgEl) {
    if (count > 0) {
      avgEl.hidden = false;
      avgEl.textContent = `Avg ${(sum / count).toFixed(1)} / 5`;
      avgEl.className = "tb-badge tb-badge-accent num";
    } else {
      avgEl.hidden = true;
      avgEl.textContent = "";
    }
  }
}

function _initAuditScoreSteppers() {
  for (const { id, label } of AUDIT_SCORE_FIELDS) {
    const input = $(id);
    const host = document.querySelector(`[data-stepper-for="${id}"]`);
    if (!input || !host) continue;
    host.replaceChildren();
    const group = document.createElement("div");
    group.className = "audit-stepper-pills";
    group.setAttribute("role", "radiogroup");
    group.setAttribute("aria-label", `${label} score (1 to 5)`);
    for (let n = 1; n <= 5; n += 1) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "audit-stepper-pill num";
      btn.setAttribute("role", "radio");
      btn.setAttribute("aria-checked", "false");
      btn.setAttribute("data-score-val", String(n));
      btn.textContent = String(n);
      btn.addEventListener("click", () => {
        const cur = String(input.value ?? "").trim();
        input.value = cur === String(n) ? "" : String(n);
        _syncAuditScoreSteppers();
      });
      group.append(btn);
    }
    group.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault();
      const cur = Number(input.value) || 0;
      const next =
        e.key === "ArrowRight" ? Math.min(5, cur ? cur + 1 : 1) : Math.max(1, cur ? cur - 1 : 5);
      input.value = String(next);
      _syncAuditScoreSteppers();
      const targetBtn = /** @type {HTMLElement | null} */ (group.querySelector(`[data-score-val="${next}"]`));
      targetBtn?.focus();
    });
    host.append(group);
    input.addEventListener("input", _syncAuditScoreSteppers);
    input.addEventListener("change", _syncAuditScoreSteppers);
  }
  _syncAuditScoreSteppers();
}

function _todayLocalIso() {
  try {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: getEffectiveTimezone(state.suitePrefs),
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

function appendAuditRatingRow(host, rawKey = "", rawValue = "") {
  const row = document.createElement("div");
  row.className = "audit-rating-row";

  const knownKeys = Object.keys(EXTERNAL_RATING_LABELS);
  const normKey = String(rawKey || "").trim().toLowerCase().replace(/\s+/g, "_");
  const isKnown = Boolean(normKey && knownKeys.includes(normKey));
  const isCustom = Boolean(rawKey && !isKnown);

  const keySel = document.createElement("select");
  keySel.className = "audit-rating-key-sel select-sm";
  keySel.setAttribute("aria-label", "External evaluator");
  for (const [k, label] of Object.entries(EXTERNAL_RATING_LABELS)) {
    keySel.append(new Option(label, k));
  }
  keySel.append(new Option("Custom evaluator…", "__custom__"));
  keySel.value = isKnown ? normKey : isCustom ? "__custom__" : "givewell";

  const customIn = applyNoAutofill(document.createElement("input"));
  customIn.type = "text";
  customIn.className = "audit-rating-custom-key";
  customIn.placeholder = "Evaluator name";
  customIn.setAttribute("aria-label", "Custom evaluator name");
  customIn.value = isCustom ? String(rawKey) : "";
  customIn.hidden = !isCustom;

  keySel.addEventListener("change", () => {
    customIn.hidden = keySel.value !== "__custom__";
  });

  const valIn = applyNoAutofill(document.createElement("input"));
  valIn.type = "text";
  valIn.className = "audit-rating-val";
  valIn.placeholder = "e.g. Top Charity, 96/100";
  valIn.setAttribute("aria-label", "External evaluator rating");
  valIn.value = rawValue !== null && rawValue !== undefined ? String(rawValue) : "";

  const rmBtn = document.createElement("button");
  rmBtn.type = "button";
  rmBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
  rmBtn.setAttribute("aria-label", "Remove external rating");
  rmBtn.append(tbIcon("close"));
  rmBtn.addEventListener("click", () => row.remove());

  row.append(keySel, customIn, valIn, rmBtn);
  host.append(row);
}

function collectAuditExternalRatings() {
  const host = $("audit-external-ratings-host");
  /** @type {Record<string, string>} */
  const out = {};
  if (!host) return out;
  host.querySelectorAll(".audit-rating-row").forEach((row) => {
    const sel = /** @type {HTMLSelectElement | null} */ (row.querySelector(".audit-rating-key-sel"));
    const customIn = /** @type {HTMLInputElement | null} */ (row.querySelector(".audit-rating-custom-key"));
    const valIn = /** @type {HTMLInputElement | null} */ (row.querySelector(".audit-rating-val"));
    const val = (valIn?.value || "").trim();
    if (!val) return;
    let key = sel?.value || "";
    if (key === "__custom__") {
      key = (customIn?.value || "")
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "_")
        .replace(/^_+|_+$/g, "");
    }
    if (key) out[key] = val;
  });
  return out;
}

export function setOrgModalEditChromeVisible(isEdit) {
  $("org-modal-tabs").hidden = !isEdit;
  $("org-modal-delete-btn").hidden = !isEdit;
  $("org-ed-enrich-btn").hidden = !isEdit;
  if (!isEdit) {
    const saveAuditBtn = $("org-modal-save-audit-btn");
    if (saveAuditBtn) saveAuditBtn.hidden = true;
  }
  $("org-profile-submit-btn").textContent = isEdit ? "Save Profile" : "Create Organization";
  $("org-modal-done-btn").textContent = isEdit ? "Close" : "Cancel";
}

export function switchOrgModalTab(tabKey) {
  const nextTab = tabKey === "scorecard" ? "scorecard" : "profile";
  state.orgModalTab = nextTab;
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#org-modal-tabs .modal-tab-btn")).forEach((btn) => {
    const active = btn.dataset.modalTab === nextTab;
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  const saveAuditBtn = $("org-modal-save-audit-btn");
  if (saveAuditBtn) {
    saveAuditBtn.hidden = nextTab !== "scorecard" || !state.activeOrgId;
  }
  swapPanel($("org-modal"), () => {
    ["profile", "scorecard"].forEach((k) => {
      $(`org-modal-pane-${k}`).hidden = k !== nextTab;
    });
  });
}

export function openAddOrgModal() {
  state.activeOrgId = "";
  state.pendingOrgNotes = "";
  setOrgModalEditChromeVisible(false);
  $("org-modal-title").textContent = "Add Organization";
  $("org-modal-sub").textContent = "";
  $("org-modal-sub").hidden = true;
  $("org-ed-name").value = "";
  $("org-ed-ein").value = "";
  $("org-ed-cause").value = "";
  $("org-ed-status").value = "candidate";
  $("org-ed-website").value = "";
  $("propublica-picker").hidden = true;
  $("propublica-picker").replaceChildren();
  switchOrgModalTab("profile");
  resetAutofillCtrl(orgAutofillCtrl, { mode: "autofill" });
  openModal($("org-modal"), { initialFocus: $("org-autofill-text") });
}

export async function openOrgModal(orgId, { tab = "profile" } = {}) {
  state.activeOrgId = orgId;
  state.pendingOrgNotes = "";
  setOrgModalEditChromeVisible(true);
  const org = await apiFetch(`/api/orgs/${orgId}`);
  populateOrgModal(org);
  resetAutofillCtrl(orgAutofillCtrl, { mode: "manual" });
  switchOrgModalTab(tab === "scorecard" ? "scorecard" : "profile");
  openModal($("org-modal"));
}

export function populateOrgModal(org) {
  $("org-modal-title").textContent = org.name;
  const loc = [org.city, org.state].filter(Boolean).join(", ");
  $("org-modal-sub").hidden = false;
  $("org-modal-sub").textContent = [
    org.ein_formatted ? `EIN ${org.ein_formatted}` : "No EIN linked yet",
    loc,
    org.ntee_code ? `NTEE ${org.ntee_code}` : "",
    `${(org.grants || []).length} grant(s) logged`,
  ]
    .filter(Boolean)
    .join(" · ");

  $("org-ed-name").value = org.name || "";
  $("org-ed-ein").value = org.ein_formatted || org.ein || "";
  $("org-ed-cause").value = org.cause_bucket_id || "";
  $("org-ed-status").value = org.status || "active";
  $("org-ed-website").value = org.website || "";
  $("propublica-picker").hidden = true;

  // Pre-fill latest audit values if present
  const la = org.latest_audit || {};
  $("audit-reviewed-at").value = la.reviewed_at || _todayLocalIso();
  $("audit-verdict").value = org.verdict && org.verdict !== "unreviewed" ? org.verdict : "keep";
  $("audit-evidence").value = la.score_evidence ?? "";
  $("audit-cost-eff").value = la.score_cost_effectiveness ?? "";
  $("audit-room").value = la.score_room_for_funding ?? "";
  $("audit-transparency").value = la.score_transparency ?? "";
  $("audit-alignment").value = la.score_alignment ?? "";
  $("audit-rationale").value = la.rationale_md || org.summary_notes || "";
  _syncAuditScoreSteppers();

  const ratingsHost = $("audit-external-ratings-host");
  if (ratingsHost) {
    ratingsHost.replaceChildren();
    const entries = Object.entries(la.external_ratings || {}).filter(
      ([, v]) => v !== null && v !== undefined && String(v).trim() !== "",
    );
    for (const [k, v] of entries) {
      appendAuditRatingRow(ratingsHost, k, v);
    }
  }
}

export function renderProPublicaPicker(candidates, orgId) {
  const box = $("propublica-picker");
  box.replaceChildren();
  box.hidden = false;
  const head = document.createElement("div");
  head.className = "strong";
  head.textContent = "Select Matching 501(c)(3) Entity:";
  box.append(head);
  for (const c of candidates) {
    const row = document.createElement("div");
    row.className = "holding-row";
    const info = document.createElement("div");
    const nameDiv = document.createElement("div");
    nameDiv.className = "strong";
    nameDiv.textContent = c.name || "";
    const metaDiv = document.createElement("div");
    metaDiv.className = "meta-inline num";
    const loc = [c.city, c.state].filter(Boolean).join(", ");
    metaDiv.textContent = `EIN ${c.ein_formatted || ""} · ${loc}${c.ntee_code ? ` · NTEE ${c.ntee_code}` : ""}`;
    info.append(nameDiv, metaDiv);
    const pickBtn = document.createElement("button");
    pickBtn.type = "button";
    pickBtn.className = "btn btn-primary btn-sm";
    pickBtn.textContent = orgId ? "Link & Fetch 990" : "Use EIN";
    pickBtn.addEventListener("click", () => {
      if (orgId) {
        enrichSingleOrg(orgId, pickBtn, c.ein);
      } else {
        if (!$("org-ed-name").value.trim() && c.name) $("org-ed-name").value = c.name;
        $("org-ed-ein").value = c.ein_formatted || c.ein || "";
        flashAutofilled($("org-ed-ein"));
        box.hidden = true;
      }
    });
    row.append(info, pickBtn);
    box.append(row);
  }
}

export function wireOrgModalEvents() {
  _initAuditScoreSteppers();
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#org-modal-tabs .modal-tab-btn")).forEach((btn) => {
    btn.addEventListener("click", () => switchOrgModalTab(btn.dataset.modalTab));
  });
  $("org-modal-close-btn").addEventListener("click", () => closeDialog($("org-modal")));
  $("org-modal-done-btn").addEventListener("click", () => closeDialog($("org-modal")));
  $("org-profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      name: $("org-ed-name").value.trim(),
      ein: $("org-ed-ein").value.trim(),
      cause_bucket_id: $("org-ed-cause").value || null,
      status: $("org-ed-status").value,
      website: $("org-ed-website").value.trim(),
    };
    if (!payload.name) {
      showToast({ message: "Organization name is required.", tone: "danger" });
      $("org-ed-name").focus();
      return;
    }
    try {
      if (!state.activeOrgId) {
        if (state.pendingOrgNotes) {
          payload.summary_notes = state.pendingOrgNotes;
        }
        const created = await apiFetch("/api/orgs", {
          method: "POST",
          body: payload,
        });
        state.pendingOrgNotes = "";
        closeDialog($("org-modal"));
        if (created.created === false) {
          showToast({ message: `Updated existing organization "${created.name}".` });
        }
        await appHooks.refreshAll();
        return;
      }
      await apiFetch(`/api/orgs/${state.activeOrgId}`, {
        method: "PATCH",
        body: payload,
      });
      closeDialog($("org-modal"));
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });
  $("org-ed-enrich-btn").addEventListener("click", () => {
    if (!state.activeOrgId) return;
    enrichSingleOrg(state.activeOrgId, $("org-ed-enrich-btn"), $("org-ed-ein").value.trim());
  });
  $("org-propublica-search-btn").addEventListener("click", async () => {
    const q = $("org-ed-name").value.trim();
    if (q.length < 2) {
      showToast({ message: "Enter at least 2 characters of an organization name first.", tone: "danger" });
      $("org-ed-name").focus();
      return;
    }
    try {
      const res = await apiFetch(`/api/propublica/search?q=${encodeURIComponent(q)}`);
      if (!res.results?.length) {
        showToast({ message: `No ProPublica matches for "${q}".`, tone: "danger" });
        return;
      }
      renderProPublicaPicker(res.results, state.activeOrgId);
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });

  orgAutofillCtrl = attachAutofillPane($("org-modal"), {
    endpoint: "/api/orgs/extract",
    mode: "manual",
    buildRequest: ({ text, file, signal }) => {
      const fd = new FormData();
      if (file) fd.append("file", file, file.name || "charity.png");
      if (text) fd.append("text", text);
      return { method: "POST", credentials: "same-origin", body: fd, signal };
    },
    onExtracted: (ext, { setStatus }) => {
      const flashed = [];
      if (ext.name) {
        $("org-ed-name").value = ext.name;
        flashed.push($("org-ed-name"));
      }
      if (ext.ein_formatted || ext.ein) {
        $("org-ed-ein").value = ext.ein_formatted || ext.ein;
        flashed.push($("org-ed-ein"));
      }
      if (ext.website) {
        $("org-ed-website").value = ext.website;
        flashed.push($("org-ed-website"));
      }
      let causeId = ext.suggested_cause_id || "";
      if (!causeId && ext.suggested_cause) {
        const needle = String(ext.suggested_cause).trim().toLowerCase();
        const hit = (state.overview?.causes || []).find(
          (c) => String(c.slug || "").toLowerCase() === needle || String(c.name || "").toLowerCase() === needle,
        );
        if (hit) causeId = hit.id;
      }
      if (causeId) {
        $("org-ed-cause").value = causeId;
        flashed.push($("org-ed-cause"));
      }
      state.pendingOrgNotes = ext.notes || "";
      if (ext.propublica && !ext.propublica.matched && ext.propublica.candidates?.length) {
        renderProPublicaPicker(ext.propublica.candidates, state.activeOrgId);
      } else {
        $("propublica-picker").hidden = true;
      }
      const bits = [
        ext.name,
        ext.ein_formatted ? `EIN ${ext.ein_formatted}` : "",
        ext.propublica?.matched ? "990 verified" : "",
      ].filter(Boolean);
      setStatus(bits.length ? `Autofilled — review & save (${bits.join(" · ")})` : "Autofilled — review & save.", {
        tone: "ok",
      });
      return flashed;
    },
  });

  $("org-autofill-text")?.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      orgAutofillCtrl?.runExtract();
    }
  });

  $("audit-add-rating-btn").addEventListener("click", () => {
    appendAuditRatingRow($("audit-external-ratings-host"));
  });

  $("org-audit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const numOrNull = (id) => {
      const v = $(id).value;
      return v === "" ? null : Number(v);
    };
    const extRatings = collectAuditExternalRatings();
    try {
      await apiFetch(`/api/orgs/${state.activeOrgId}/audits`, {
        method: "POST",
        body: {
          verdict: $("audit-verdict").value,
          reviewed_at: $("audit-reviewed-at").value || "",
          score_evidence: numOrNull("audit-evidence"),
          score_cost_effectiveness: numOrNull("audit-cost-eff"),
          score_room_for_funding: numOrNull("audit-room"),
          score_transparency: numOrNull("audit-transparency"),
          score_alignment: numOrNull("audit-alignment"),
          external_ratings: extRatings,
          rationale_md: $("audit-rationale").value.trim(),
        },
      });
      closeDialog($("org-modal"));
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });

  $("org-modal-delete-btn").addEventListener("click", async () => {
    const org = (state.overview?.organizations || []).find((o) => o.id === state.activeOrgId);
    const ok = await confirmAction({
      title: "Delete Organization",
      message: `Delete "${org?.name || "this organization"}" and its associated grants and audits?`,
      confirmLabel: "Delete",
    });
    if (!ok) return;
    const deletedId = state.activeOrgId;
    try {
      await apiFetch(`/api/orgs/${deletedId}`, { method: "DELETE" });
      closeDialog($("org-modal"));
      if (state.selectedOrgId === deletedId) {
        switchTab("orgs", { pushHistory: true });
      }
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });
}
