/* Mechadomo Shared UI Chassis — Public Item Sharing Modal & Settings Section
 *
 * Mirrors push.js so any Mechadomo app that calls `register_share_routes()` gets:
 *  - `openShareModal(...)` — one-call public share dialog for any shareable item
 *  - `renderShareSettingsSection(...)` — auto-rendered inside Settings -> This App
 */

import { disableAutofill } from "./autofill.js";
import { closeDialog, confirmDialog, openDialog } from "./dialog.js";
import { tbIcon } from "./icons.js";
import { showToast } from "./toast.js";
import { safeHttpUrl } from "./url.js";

/**
 * @typedef {object} PublicShareRecord
 * @property {string} slug
 * @property {string} [title_slug]
 * @property {string} item_type
 * @property {string} item_id
 * @property {string} title
 * @property {string} public_url
 * @property {boolean} [include_rating]
 * @property {string} [personal_note]
 * @property {boolean} [include_byline]
 * @property {string} [shared_by]
 * @property {string} [expires_at]
 * @property {boolean} [is_expired]
 * @property {string} [created_at]
 * @property {string} [updated_at]
 */

/**
 * @typedef {object} ShareSettingsPayload
 * @property {boolean} [supported]
 * @property {boolean} [configured]
 * @property {boolean} [sample_disabled]
 * @property {string} [public_origin]
 * @property {string} [share_name]
 * @property {string[]} [item_types]
 * @property {number} [shares_count]
 * @property {PublicShareRecord[]} [shares]
 */

/**
 * @typedef {(url: string, init?: RequestInit) => Promise<any>} ShareApiFetch
 */

let _lastCopyAnnouncement = "";
/** @type {WeakMap<HTMLButtonElement, number>} */
const _copyTimers = new WeakMap();

/**
 * Default JSON fetch helper with credentials and clean error extraction.
 * @param {string} url
 * @param {RequestInit} [init]
 * @returns {Promise<any>}
 */
async function defaultShareFetch(url, init = {}) {
  const headers = new Headers(init.headers || {});
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(url, { credentials: "same-origin", ...init, headers });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || data.error || `Request failed (${resp.status}).`);
  }
  return data;
}

/**
 * Call either a custom `apiFetch` (Response or parsed JSON) or `defaultShareFetch`.
 * @param {ShareApiFetch | null | undefined} apiFetch
 * @param {string} url
 * @param {RequestInit} [init]
 * @returns {Promise<any>}
 */
async function requestShareJson(apiFetch, url, init = {}) {
  if (typeof apiFetch !== "function") {
    return defaultShareFetch(url, init);
  }
  const res = await apiFetch(url, init);
  if (res && typeof res.json === "function" && "ok" in res) {
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || data.error || `Request failed (${res.status}).`);
    }
    return data;
  }
  return res;
}

/**
 * Build a zero-width-jump loadable button matching Mechadomo D2 rules.
 * @param {{ label: string, className: string, type?: "button" | "submit", icon?: string }} opts
 * @returns {HTMLButtonElement}
 */
function makeLoadableBtn({ label, className, type = "button", icon = "" }) {
  const btn = document.createElement("button");
  btn.type = type;
  btn.className = `${className} btn-loadable`;
  btn.dataset.loading = "false";
  const content = document.createElement("span");
  content.className = "btn-content";
  if (icon) content.append(tbIcon(icon, "sm"));
  const textSpan = document.createElement("span");
  textSpan.textContent = label;
  content.append(textSpan);
  const spinner = document.createElement("progress");
  spinner.className = "tb-spinner tb-spinner-sm";
  spinner.setAttribute("aria-label", label);
  btn.append(content, spinner);
  return btn;
}

/**
 * @param {HTMLButtonElement | null} btn
 * @param {boolean} loading
 */
function setLoadable(btn, loading) {
  if (!btn) return;
  btn.dataset.loading = loading ? "true" : "false";
  btn.disabled = loading;
}

/**
 * Copy text using Async Clipboard API and report via an accessible role="status" bubble
 * (icon swap + VoiceOver repeat-announcement deduplication; never disables the button).
 * @param {HTMLButtonElement} button
 * @param {HTMLElement | null} statusEl
 * @param {string} text
 * @returns {Promise<boolean>}
 */
async function copyWithFeedback(button, statusEl, text) {
  const clean = String(text || "").trim();
  if (!clean) return false;
  let ok = false;
  try {
    await navigator.clipboard.writeText(clean);
    ok = true;
  } catch {
    ok = false;
  }

  const prevTimer = _copyTimers.get(button);
  if (prevTimer) window.clearTimeout(prevTimer);
  button.removeAttribute("data-copied");
  button.removeAttribute("data-failed");

  const iconSlot = button.querySelector(".tb-copy-icon-slot");
  const labelSlot = button.querySelector(".tb-copy-label-slot");
  const origLabel = button.dataset.origLabel || "Copy Link";

  let message = ok ? "Copied" : "Copy failed";
  if (message === _lastCopyAnnouncement) message += "\u00A0";
  _lastCopyAnnouncement = message;

  button.setAttribute(ok ? "data-copied" : "data-failed", "");
  if (iconSlot) iconSlot.replaceChildren(tbIcon(ok ? "check" : "alert", "sm"));
  if (labelSlot) labelSlot.textContent = ok ? "Copied" : "Copy failed";
  if (statusEl) {
    statusEl.textContent = "";
    window.requestAnimationFrame(() => {
      statusEl.textContent = message;
    });
  }

  const timer = window.setTimeout(() => {
    button.removeAttribute("data-copied");
    button.removeAttribute("data-failed");
    if (iconSlot) iconSlot.replaceChildren(tbIcon("copy", "sm"));
    if (labelSlot) labelSlot.textContent = origLabel;
    if (statusEl) statusEl.textContent = "";
  }, 2000);
  _copyTimers.set(button, timer);
  return ok;
}

/**
 * Format an ISO expiry timestamp as a short readable label.
 * @param {string | undefined} iso
 * @returns {string}
 */
function formatExpiryLabel(iso) {
  const raw = String(iso || "").trim();
  if (!raw) return "No expiry";
  const dt = new Date(raw);
  if (Number.isNaN(dt.getTime())) return "Expires soon";
  return `Expires ${dt.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}`;
}

/**
 * Compute remaining days choice ("", "7", "30") from an existing share's expires_at.
 * @param {string | undefined} iso
 * @returns {string}
 */
function inferExpirySelection(iso) {
  const raw = String(iso || "").trim();
  if (!raw) return "";
  const dt = new Date(raw);
  if (Number.isNaN(dt.getTime())) return "";
  const daysLeft = Math.round((dt.getTime() - Date.now()) / 86_400_000);
  if (daysLeft <= 10) return "7";
  return "30";
}

/**
 * Open the Suite tab of the unified Settings modal so the user can edit their share name.
 */
function openSuiteSettingsForShareName() {
  const settingsEl = /** @type {any} */ (document.querySelector("tb-settings-modal"));
  if (settingsEl && typeof settingsEl.open === "function") {
    settingsEl.open({ tab: "suite" });
    return;
  }
  document.dispatchEvent(new CustomEvent("tb-settings", { bubbles: true, detail: { tab: "suite" } }));
}

/** @type {HTMLDialogElement | null} */
let _sharedDialogEl = null;

/**
 * Open the reusable Public Item Share modal for a single shareable item.
 *
 * @param {{
 *   itemType: string,
 *   itemId: string,
 *   itemTitle?: string,
 *   itemSubtitle?: string,
 *   apiFetch?: ShareApiFetch | null,
 *   onChanged?: ((share: PublicShareRecord | null) => void) | null,
 * }} opts
 * @returns {Promise<void>}
 */
export async function openShareModal({
  itemType,
  itemId,
  itemTitle = "",
  itemSubtitle = "",
  apiFetch = null,
  onChanged = null,
}) {
  if (!_sharedDialogEl || !_sharedDialogEl.isConnected) {
    _sharedDialogEl = document.createElement("dialog");
    _sharedDialogEl.id = "tb-share-dialog";
    _sharedDialogEl.className = "tb-dialog tb-share-dialog";
    _sharedDialogEl.setAttribute("closedby", "any");
    _sharedDialogEl.setAttribute("aria-labelledby", "tb-share-dialog-title");
    document.body.append(_sharedDialogEl);
  }
  const dlg = _sharedDialogEl;

  const shell = document.createElement("form");
  shell.className = "modal-shell";
  disableAutofill(shell);

  const head = document.createElement("div");
  head.className = "modal-head";
  const heading = document.createElement("h2");
  heading.id = "tb-share-dialog-title";
  heading.className = "modal-title";
  heading.textContent = "Share Link";
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn-icon";
  closeBtn.setAttribute("aria-label", "Close dialog");
  closeBtn.append(tbIcon("close"));
  closeBtn.addEventListener("click", () => closeDialog(dlg));
  head.append(heading, closeBtn);

  const body = document.createElement("div");
  body.className = "modal-body tb-share-body";

  const loadingBox = document.createElement("div");
  loadingBox.className = "tb-skeleton tb-share-loading";
  loadingBox.setAttribute("aria-busy", "true");
  const skTitle = document.createElement("p");
  skTitle.textContent = itemTitle || "Loading item details";
  const skSub = document.createElement("p");
  skSub.textContent = "Checking share link status";
  loadingBox.append(skTitle, skSub);
  body.append(loadingBox);

  const foot = document.createElement("div");
  foot.className = "modal-foot tb-share-foot";
  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn btn-ghost";
  const cancelSpan = document.createElement("span");
  cancelSpan.textContent = "Close";
  cancelBtn.append(cancelSpan);
  cancelBtn.addEventListener("click", () => closeDialog(dlg));
  foot.append(cancelBtn);

  shell.append(head, body, foot);
  dlg.replaceChildren(shell);
  openDialog(dlg);

  /** @type {any} */
  let stateData;
  try {
    stateData = await requestShareJson(
      apiFetch,
      `/api/shares/item/${encodeURIComponent(itemType)}/${encodeURIComponent(itemId)}`,
      { method: "GET" },
    );
  } catch (err) {
    const msg = err instanceof Error ? err.message : "Could not load share details.";
    const errBox = document.createElement("div");
    errBox.className = "empty-state";
    const p = document.createElement("p");
    p.textContent = msg;
    errBox.append(p);
    body.replaceChildren(errBox);
    return;
  }

  const preview = stateData?.preview || {};
  const configured = Boolean(stateData?.configured);
  const sampleDisabled = Boolean(stateData?.sample_disabled);
  const shareName = String(stateData?.share_name || "").trim();
  /** @type {PublicShareRecord | null} */
  let activeShare = stateData?.share || null;

  const effTitle = String(preview.title || itemTitle || "Untitled");
  const effSubtitle = String(preview.subtitle || itemSubtitle || "");
  const effBadge = String(preview.badge || "");
  const effRating = String(preview.rating || "");
  const effNotes = String(preview.notes || "").trim();

  // Compact live preview card
  const previewCard = document.createElement("div");
  previewCard.className = "tb-share-preview";

  const previewTop = document.createElement("div");
  previewTop.className = "tb-share-preview-top";
  if (effBadge) {
    const b = document.createElement("span");
    b.className = "badge";
    b.textContent = effBadge;
    previewTop.append(b);
  }
  const previewRatingBadge = document.createElement("span");
  previewRatingBadge.className = "badge pill-ok";
  previewRatingBadge.textContent = effRating;
  previewRatingBadge.hidden = true;
  previewTop.append(previewRatingBadge);
  previewTop.hidden = !effBadge;

  const previewTitle = document.createElement("div");
  previewTitle.className = "tb-share-preview-title";
  previewTitle.textContent = effTitle;

  const previewSub = document.createElement("div");
  previewSub.className = "muted tiny";
  previewSub.textContent = effSubtitle;
  previewSub.hidden = !effSubtitle;

  const previewNoteEl = document.createElement("p");
  previewNoteEl.className = "tb-share-preview-note tiny";
  previewNoteEl.hidden = true;

  const previewAttrEl = document.createElement("div");
  previewAttrEl.className = "muted tiny";

  previewCard.append(previewTop, previewTitle, previewSub, previewNoteEl, previewAttrEl);

  // Active link bar (visible once published)
  const linkSection = document.createElement("div");
  linkSection.className = "tb-share-link-box";
  linkSection.hidden = !activeShare;

  const linkRow = document.createElement("div");
  linkRow.className = "tb-share-link-row";

  const linkInput = document.createElement("input");
  disableAutofill(linkInput);
  linkInput.type = "text";
  linkInput.readOnly = true;
  linkInput.className = "tb-input tb-share-url-input";
  linkInput.setAttribute("aria-label", "Public share URL");
  linkInput.value = activeShare?.public_url || "";
  linkInput.addEventListener("focus", () => linkInput.select());

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "btn btn-secondary btn-sm";
  copyBtn.dataset.origLabel = "Copy Link";
  const copyIconSlot = document.createElement("span");
  copyIconSlot.className = "tb-copy-icon-slot";
  copyIconSlot.append(tbIcon("copy", "sm"));
  const copyLabelSlot = document.createElement("span");
  copyLabelSlot.className = "tb-copy-label-slot";
  copyLabelSlot.textContent = "Copy Link";
  copyBtn.append(copyIconSlot, copyLabelSlot);

  const copyStatus = document.createElement("span");
  copyStatus.className = "visually-hidden";
  copyStatus.setAttribute("role", "status");

  copyBtn.addEventListener("click", () => {
    void copyWithFeedback(copyBtn, copyStatus, linkInput.value);
  });

  linkRow.append(linkInput, copyBtn, copyStatus);

  const linkActions = document.createElement("div");
  linkActions.className = "tb-share-link-actions";

  const openLink = document.createElement("a");
  openLink.className = "btn btn-ghost btn-sm";
  openLink.target = "_blank";
  openLink.rel = "noopener noreferrer";
  const openSpan = document.createElement("span");
  openSpan.textContent = "Open Page";
  openLink.append(openSpan, tbIcon("external", "sm"));

  const nativeShareBtn = document.createElement("button");
  nativeShareBtn.type = "button";
  nativeShareBtn.className = "btn btn-ghost btn-sm";
  const nsSpan = document.createElement("span");
  nsSpan.textContent = "Share";
  nativeShareBtn.append(tbIcon("share", "sm"), nsSpan);
  nativeShareBtn.hidden = typeof navigator === "undefined" || typeof navigator.share !== "function";
  nativeShareBtn.addEventListener("click", async () => {
    const url = linkInput.value.trim();
    if (!url || typeof navigator.share !== "function") return;
    try {
      await navigator.share({ title: effTitle, url });
    } catch {
      // User cancelled native share sheet
    }
  });

  const expiryMeta = document.createElement("span");
  expiryMeta.className = "muted tiny tb-share-expiry-meta";

  linkActions.append(openLink, nativeShareBtn, expiryMeta);
  linkSection.append(linkRow, linkActions);

  // Unconfigured banner
  const uncfgBanner = document.createElement("div");
  uncfgBanner.className = "banner";
  uncfgBanner.hidden = configured;
  const uncfgText = document.createElement("span");
  uncfgText.textContent = sampleDisabled
    ? "Public share links are disabled in Sample Workspace."
    : "Run ./setup.sh share-setup to enable public share links.";
  uncfgBanner.append(uncfgText);

  // Form options
  const noteField = document.createElement("div");
  noteField.className = "tb-field";
  const noteHead = document.createElement("div");
  noteHead.className = "tb-share-field-head";
  const noteLbl = document.createElement("label");
  noteLbl.htmlFor = "tb-share-note-input";
  noteLbl.textContent = "Note (optional)";
  noteHead.append(noteLbl);

  const noteInput = document.createElement("textarea");
  disableAutofill(noteInput);
  noteInput.id = "tb-share-note-input";
  noteInput.className = "tb-textarea";
  noteInput.rows = 2;
  noteInput.maxLength = 600;
  noteInput.placeholder = "Why you recommend this";
  noteInput.value = activeShare ? String(activeShare.personal_note || "") : "";

  if (effNotes) {
    const copyNotesBtn = document.createElement("button");
    copyNotesBtn.type = "button";
    copyNotesBtn.className = "btn btn-ghost btn-sm";
    const cnSpan = document.createElement("span");
    cnSpan.textContent = "Use my notes";
    copyNotesBtn.append(cnSpan);
    copyNotesBtn.addEventListener("click", () => {
      noteInput.value = effNotes.slice(0, 600);
      syncPreview();
    });
    noteHead.append(copyNotesBtn);
  }
  noteField.append(noteHead, noteInput);

  // Rating switch (only when item has a rating)
  /** @type {HTMLInputElement | null} */
  let ratingSwitch = null;
  const ratingRow = document.createElement("label");
  ratingRow.className = "tb-switch-row";
  ratingRow.hidden = !effRating;
  if (effRating) {
    const copy = document.createElement("span");
    copy.className = "tb-switch-copy";
    const lbl = document.createElement("span");
    lbl.textContent = `Include rating (${effRating})`;
    copy.append(lbl);
    ratingSwitch = document.createElement("input");
    ratingSwitch.type = "checkbox";
    ratingSwitch.setAttribute("role", "switch");
    ratingSwitch.className = "tb-switch";
    ratingSwitch.checked = activeShare
      ? Boolean(activeShare.include_rating)
      : effRating === "Great" || effRating === "Good";
    ratingRow.append(copy, ratingSwitch);
  }

  // Attribution switch (reads suite-wide Settings -> Suite share_name)
  /** @type {HTMLInputElement | null} */
  let bylineSwitch = null;
  const attrWrap = document.createElement("div");
  attrWrap.className = "tb-share-attr-block";

  if (shareName) {
    const bylineRow = document.createElement("label");
    bylineRow.className = "tb-switch-row";
    const copy = document.createElement("span");
    copy.className = "tb-switch-copy";
    const lbl = document.createElement("span");
    lbl.textContent = `Show "Shared by ${shareName}"`;
    copy.append(lbl);
    bylineSwitch = document.createElement("input");
    bylineSwitch.type = "checkbox";
    bylineSwitch.setAttribute("role", "switch");
    bylineSwitch.className = "tb-switch";
    bylineSwitch.checked = activeShare ? Boolean(activeShare.include_byline) : true;
    bylineRow.append(copy, bylineSwitch);
    attrWrap.append(bylineRow);
  } else {
    const anonRow = document.createElement("div");
    anonRow.className = "tb-share-attr-anon";
    const txt = document.createElement("span");
    txt.className = "muted tiny";
    txt.textContent = "Shared anonymously";
    const editNameBtn = document.createElement("button");
    editNameBtn.type = "button";
    editNameBtn.className = "btn btn-ghost btn-sm";
    const enSpan = document.createElement("span");
    enSpan.textContent = "Set name in Settings";
    editNameBtn.append(enSpan);
    editNameBtn.addEventListener("click", () => {
      closeDialog(dlg);
      openSuiteSettingsForShareName();
    });
    anonRow.append(txt, editNameBtn);
    attrWrap.append(anonRow);
  }

  // Expiry select
  const expiryField = document.createElement("div");
  expiryField.className = "tb-field";
  const expiryLbl = document.createElement("label");
  expiryLbl.htmlFor = "tb-share-expiry-select";
  expiryLbl.textContent = "Link expiration";
  const expirySelect = document.createElement("select");
  expirySelect.id = "tb-share-expiry-select";
  expirySelect.className = "tb-select";
  for (const [val, label] of [
    ["", "Never"],
    ["30", "30 days"],
    ["7", "7 days"],
  ]) {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = label;
    expirySelect.append(opt);
  }
  expirySelect.value = activeShare ? inferExpirySelection(activeShare.expires_at) : "";
  expiryField.append(expiryLbl, expirySelect);

  body.replaceChildren(
    previewCard,
    uncfgBanner,
    linkSection,
    noteField,
    ratingRow,
    attrWrap,
    expiryField,
  );

  // Footer action buttons
  const revokeBtn = makeLoadableBtn({
    label: "Revoke Link",
    className: "btn btn-danger-ghost btn-sm",
    icon: "trash",
  });
  revokeBtn.hidden = !activeShare;

  const publishBtn = makeLoadableBtn({
    label: activeShare ? "Update Link" : "Create Link",
    className: "btn btn-primary",
    type: "submit",
    icon: "share",
  });
  publishBtn.disabled = !configured;

  const footRight = document.createElement("div");
  footRight.className = "tb-settings-foot-actions";
  footRight.append(cancelBtn, publishBtn);
  foot.replaceChildren(revokeBtn, footRight);

  function syncPreview() {
    const showRating = Boolean(effRating && ratingSwitch?.checked);
    previewRatingBadge.hidden = !showRating;
    previewTop.hidden = !effBadge && !showRating;
    const noteText = noteInput.value.trim();
    previewNoteEl.textContent = noteText;
    previewNoteEl.hidden = !noteText;
    const showByline = Boolean(shareName && bylineSwitch?.checked);
    previewAttrEl.textContent = showByline
      ? `Shared by ${shareName} · Shared with Mechadomo`
      : "Shared with Mechadomo";
  }

  function syncActiveShareUi() {
    const hasShare = Boolean(activeShare);
    linkSection.hidden = !hasShare;
    revokeBtn.hidden = !hasShare;
    const btnText = publishBtn.querySelector(".btn-content > span");
    if (btnText) btnText.textContent = hasShare ? "Update Link" : "Create Link";
    if (activeShare) {
      const safeUrl = safeHttpUrl(activeShare.public_url) || activeShare.public_url || "";
      linkInput.value = safeUrl;
      openLink.href = safeUrl || "#";
      expiryMeta.textContent = formatExpiryLabel(activeShare.expires_at);
    } else {
      linkInput.value = "";
      openLink.removeAttribute("href");
      expiryMeta.textContent = "";
    }
    syncPreview();
  }

  noteInput.addEventListener("input", syncPreview);
  ratingSwitch?.addEventListener("change", syncPreview);
  bylineSwitch?.addEventListener("change", syncPreview);
  syncActiveShareUi();

  shell.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!configured) return;
    setLoadable(publishBtn, true);
    try {
      const rawDays = expirySelect.value.trim();
      const bodyPayload = {
        item_type: itemType,
        item_id: itemId,
        include_rating: Boolean(ratingSwitch?.checked),
        personal_note: noteInput.value.trim(),
        include_byline: Boolean(shareName && bylineSwitch?.checked),
        expires_in_days: rawDays ? Number.parseInt(rawDays, 10) : null,
      };
      const isUpdate = Boolean(activeShare);
      const res = await requestShareJson(apiFetch, "/api/shares", {
        method: "POST",
        body: JSON.stringify(bodyPayload),
      });
      activeShare = res.share || null;
      syncActiveShareUi();
      onChanged?.(activeShare);
      if (!isUpdate && activeShare?.public_url) {
        const copied = await copyWithFeedback(copyBtn, copyStatus, activeShare.public_url);
        showToast(copied ? "Link created and copied" : "Share link created", { tone: "ok" });
      } else {
        showToast("Share link updated", { tone: "ok" });
      }
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Could not publish share link.", {
        tone: "danger",
      });
    } finally {
      setLoadable(publishBtn, false);
    }
  });

  revokeBtn.addEventListener("click", async () => {
    if (!activeShare) return;
    const ok = await confirmDialog({
      title: "Revoke shared link",
      message: `Remove the public page for "${effTitle}"? Anyone with the link will see a 404 page.`,
      confirmLabel: "Revoke",
      danger: true,
    });
    if (!ok) return;
    setLoadable(revokeBtn, true);
    try {
      await requestShareJson(apiFetch, `/api/shares/${encodeURIComponent(activeShare.slug)}`, {
        method: "DELETE",
      });
      activeShare = null;
      syncActiveShareUi();
      onChanged?.(null);
      showToast("Share link revoked", { tone: "accent" });
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Could not revoke link.", { tone: "danger" });
    } finally {
      setLoadable(revokeBtn, false);
    }
  });
}

/**
 * Render the "Public Sharing" management section inside Settings -> This App.
 * Mirrors `renderPushSettingsSection()` in `push.js`.
 *
 * @param {HTMLElement} container
 * @param {{
 *   shareData?: ShareSettingsPayload | null,
 *   apiFetch?: ShareApiFetch | null,
 *   onUpdated?: ((next: ShareSettingsPayload) => void) | null,
 * }} [opts]
 * @returns {{ refresh: () => Promise<void>, destroy: () => void }}
 */
export function renderShareSettingsSection(container, opts = {}) {
  const apiFetch = opts.apiFetch || null;
  const onUpdated = typeof opts.onUpdated === "function" ? opts.onUpdated : null;
  let destroyed = false;
  /** @type {ShareSettingsPayload | null} */
  let currentCfg = opts.shareData || null;

  const section = document.createElement("section");
  section.className = "tb-settings-section";
  section.dataset.tbShareSection = "true";

  const head = document.createElement("div");
  head.className = "tb-settings-section-head";
  const titleWrap = document.createElement("div");
  titleWrap.className = "tb-settings-title-wrap";
  const h3 = document.createElement("h3");
  h3.className = "tb-settings-heading";
  h3.textContent = "Public Sharing";
  titleWrap.append(tbIcon("share", "md"), h3);

  const countPill = document.createElement("span");
  countPill.className = "pill";
  countPill.dataset.tbShareStatusPill = "true";
  head.append(titleWrap, countPill);

  const uncfgHint = document.createElement("p");
  uncfgHint.className = "tb-settings-help muted tiny";
  uncfgHint.dataset.tbShareUnconfiguredHint = "true";
  uncfgHint.textContent = "Run ./setup.sh share-setup on your host to configure public sharing.";

  const listEl = document.createElement("div");
  listEl.className = "tb-share-list";
  listEl.dataset.tbShareList = "true";

  section.append(head, uncfgHint, listEl);
  container.replaceChildren(section);

  function renderState() {
    if (destroyed) return;
    const cfg = currentCfg;
    const configured = Boolean(cfg?.configured);
    const sampleDisabled = Boolean(cfg?.sample_disabled);
    const shares = Array.isArray(cfg?.shares) ? cfg.shares : [];

    uncfgHint.textContent = sampleDisabled
      ? "Public share links are disabled in Sample Workspace."
      : "Run ./setup.sh share-setup on your host to configure public sharing.";
    uncfgHint.hidden = configured || !cfg;
    if (sampleDisabled) {
      countPill.textContent = "Sample Mode";
    } else if (!configured) {
      countPill.textContent = "Not configured";
    } else if (shares.length === 0) {
      countPill.textContent = "No links";
    } else {
      countPill.textContent = `${shares.length} active`;
    }

    listEl.replaceChildren();
    if (!configured) {
      listEl.hidden = true;
      return;
    }
    listEl.hidden = false;
    if (!shares.length) {
      const empty = document.createElement("p");
      empty.className = "muted tiny";
      empty.textContent = "No active shared links for this app.";
      listEl.append(empty);
      return;
    }

    for (const share of shares) {
      const row = document.createElement("div");
      row.className = "tb-share-row";
      row.dataset.shareSlug = share.slug;

      const main = document.createElement("div");
      main.className = "tb-share-row-main";
      const titleEl = document.createElement("div");
      titleEl.className = "tb-share-row-title";
      titleEl.textContent = share.title || share.slug;
      const metaEl = document.createElement("div");
      metaEl.className = "muted tiny";
      const parts = [
        share.item_type,
        share.include_byline && share.shared_by ? `Shared by ${share.shared_by}` : "Anonymous",
        formatExpiryLabel(share.expires_at),
      ].filter(Boolean);
      metaEl.textContent = parts.join(" · ");
      main.append(titleEl, metaEl);

      const actions = document.createElement("div");
      actions.className = "tb-share-row-actions";

      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "btn-icon";
      copyBtn.dataset.origLabel = "Copy";
      copyBtn.setAttribute("aria-label", `Copy link for ${share.title || share.slug}`);
      const iconSlot = document.createElement("span");
      iconSlot.className = "tb-copy-icon-slot";
      iconSlot.append(tbIcon("copy", "sm"));
      copyBtn.append(iconSlot);
      const live = document.createElement("span");
      live.className = "visually-hidden";
      live.setAttribute("role", "status");
      copyBtn.addEventListener("click", () => {
        void copyWithFeedback(copyBtn, live, share.public_url);
      });

      const safeUrl = safeHttpUrl(share.public_url);
      if (safeUrl) {
        const openA = document.createElement("a");
        openA.className = "btn-icon";
        openA.href = safeUrl;
        openA.target = "_blank";
        openA.rel = "noopener noreferrer";
        openA.setAttribute("aria-label", `Open shared page for ${share.title || share.slug}`);
        openA.append(tbIcon("external", "sm"));
        actions.append(openA);
      }

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-danger";
      delBtn.setAttribute("aria-label", `Revoke link for ${share.title || share.slug}`);
      delBtn.append(tbIcon("trash", "sm"));
      delBtn.addEventListener("click", async () => {
        const ok = await confirmDialog({
          title: "Revoke shared link",
          message: `Remove the public page for "${share.title || share.slug}"?`,
          confirmLabel: "Revoke",
          danger: true,
        });
        if (!ok) return;
        delBtn.disabled = true;
        try {
          await requestShareJson(apiFetch, `/api/shares/${encodeURIComponent(share.slug)}`, {
            method: "DELETE",
          });
          if (currentCfg && Array.isArray(currentCfg.shares)) {
            currentCfg = {
              ...currentCfg,
              shares: currentCfg.shares.filter((s) => s.slug !== share.slug),
            };
            currentCfg.shares_count = currentCfg.shares.length;
          }
          renderState();
          if (currentCfg) onUpdated?.(currentCfg);
          showToast("Share link revoked", { tone: "accent" });
        } catch (err) {
          delBtn.disabled = false;
          showToast(err instanceof Error ? err.message : "Could not revoke link.", {
            tone: "danger",
          });
        }
      });

      actions.prepend(copyBtn, live);
      actions.append(delBtn);
      row.append(main, actions);
      listEl.append(row);
    }
  }

  async function refresh() {
    if (destroyed) return;
    try {
      const fresh = await requestShareJson(apiFetch, "/api/shares/settings", { method: "GET" });
      if (destroyed) return;
      if (fresh && typeof fresh === "object") {
        currentCfg = fresh;
        renderState();
        onUpdated?.(fresh);
      }
    } catch {
      // Keep last known state
    }
  }

  renderState();
  return {
    refresh,
    destroy() {
      destroyed = true;
    },
  };
}
