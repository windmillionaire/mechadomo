/* Learn — Cross-User Share Dialog & Domains Customization Dialog */

import { openDialog, showToast } from "toolbox-ui";
import { apiJson } from "../api.js";
import { els, setTileLabel } from "../dom.js";
import { appHooks, state } from "../state.js";

// ── Share Dialog ────────────────────────────────────────────────────────────

export async function copyShareUrlText(url) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(url);
      return true;
    } catch {
      // fall through
    }
  }
  try {
    els.shareLinkInput.focus();
    els.shareLinkInput.select();
    return document.execCommand("copy");
  } catch {
    return false;
  }
}

export function updateShareSubmitLabel() {
  const count = state.shareSelectedEmails.size;
  if (count === 0) {
    setTileLabel(els.shareSubmitBtn, "Copy Link");
  } else if (count === 1) {
    const onlyEmail = Array.from(state.shareSelectedEmails)[0];
    const match = (state.shareRecipients || []).find((r) => r.email === onlyEmail);
    setTileLabel(els.shareSubmitBtn, match ? `Send to ${match.name}` : "Send");
  } else {
    setTileLabel(els.shareSubmitBtn, `Send (${count})`);
  }
}

export function renderShareRecipientChips() {
  const list = state.shareRecipients || [];
  els.shareRecipientsList.replaceChildren();
  els.shareRecipientsEmpty.hidden = list.length > 0;
  for (const r of list) {
    const btn = document.createElement("button");
    btn.type = "button";
    const selected = state.shareSelectedEmails.has(r.email);
    btn.className = "tb-chip";
    btn.setAttribute("aria-pressed", String(selected));
    btn.title = r.email;
    const span = document.createElement("span");
    span.textContent = r.name || r.email;
    btn.append(span);
    btn.addEventListener("click", () => {
      if (state.shareSelectedEmails.has(r.email)) {
        state.shareSelectedEmails.delete(r.email);
      } else {
        state.shareSelectedEmails.add(r.email);
      }
      renderShareRecipientChips();
      updateShareSubmitLabel();
    });
    els.shareRecipientsList.append(btn);
  }
}

export async function openShareDialog({
  lesson = null,
  artifact = null,
  section = null,
  includeTrail = null,
  trailCount = 0,
} = {}) {
  const lsn = lesson || state.activeLesson;
  if (!lsn) return;
  state.shareContext = { lesson: lsn, artifact, section };
  state.shareSelectedEmails = new Set();

  els.shareDialogTitle.textContent = artifact
    ? "Share Visual"
    : section
      ? "Share Section"
      : "Share Topic";
  els.shareTargetSummary.textContent = artifact
    ? `${artifact.title} · inside ${lsn.title}`
    : section
      ? `${section.heading} · in ${lsn.title}`
      : lsn.title;
  els.shareNoteInput.value = "";
  els.shareLinkBox.hidden = true;
  els.shareLinkInput.value = "";

  const crumbs = Array.isArray(lsn.breadcrumbs) ? lsn.breadcrumbs : [];
  const ancestorCount =
    crumbs.length > 0
      ? crumbs.length
      : Math.max(0, Number(trailCount || 0) > 1 ? Number(trailCount) - 1 : Number(lsn.depth_level || 0));
  if (ancestorCount > 0) {
    els.shareIncludeTrailWrap.hidden = false;
    els.shareIncludeTrail.checked = includeTrail !== null ? Boolean(includeTrail) : true;
    els.shareTrailLabel.textContent = `Include earlier trail (${ancestorCount} ${ancestorCount === 1 ? "topic" : "topics"})`;
  } else {
    els.shareIncludeTrailWrap.hidden = true;
    els.shareIncludeTrail.checked = false;
  }

  updateShareSubmitLabel();
  openDialog(els.shareDialog);

  try {
    const data = await apiJson("/api/share/recipients");
    state.shareRecipients = data.recipients || [];
  } catch {
    state.shareRecipients = state.shareRecipients || [];
  }
  renderShareRecipientChips();
  updateShareSubmitLabel();
}

// ── Domains Customize Dialog ────────────────────────────────────────────────

export function openDomainsDialog() {
  renderDomainsManageList();
  openDialog(els.domainsDialog);
}

export function renderDomainsManageList() {
  els.domainsManageList.replaceChildren();
  for (const dom of state.domainsAll) {
    const row = document.createElement("div");
    row.className = "domain-manage-row";
    const label = document.createElement("span");
    label.textContent = dom.name;

    const actions = document.createElement("div");
    actions.className = "domain-manage-actions";

    const pinBtn = document.createElement("button");
    pinBtn.type = "button";
    pinBtn.className = `btn btn-sm ${dom.pinned ? "btn-primary" : "btn-ghost"}`;
    pinBtn.textContent = dom.pinned ? "Pinned" : "Pin";
    pinBtn.addEventListener("click", async () => {
      const pinned = new Set(state.preferences.pinned_domains || []);
      if (pinned.has(dom.key)) pinned.delete(dom.key);
      else pinned.add(dom.key);
      await saveDomainPrefs({ pinned_domains: Array.from(pinned) });
    });

    const hideBtn = document.createElement("button");
    hideBtn.type = "button";
    hideBtn.className = `btn btn-sm ${dom.hidden ? "btn-secondary" : "btn-ghost"}`;
    hideBtn.textContent = dom.hidden ? "Hidden" : "Hide";
    hideBtn.addEventListener("click", async () => {
      const hidden = new Set(state.preferences.hidden_domains || []);
      if (hidden.has(dom.key)) hidden.delete(dom.key);
      else hidden.add(dom.key);
      await saveDomainPrefs({ hidden_domains: Array.from(hidden) });
    });

    actions.append(pinBtn, hideBtn);
    row.append(label, actions);
    els.domainsManageList.append(row);
  }
}

export async function saveDomainPrefs(patch) {
  try {
    const res = await apiJson("/api/preferences", { method: "PATCH", body: patch });
    state.preferences = res.preferences;
    await appHooks.loadDomains();
    renderDomainsManageList();
  } catch (err) {
    showToast(err.message);
  }
}

export function wireShareDomainsEvents() {
  els.topbarShareBtn.addEventListener("click", () => {
    if (state.activeLesson) openShareDialog({ lesson: state.activeLesson });
  });
  els.shareCopyBtn.addEventListener("click", async () => {
    const url = els.shareLinkInput.value.trim();
    if (!url) return;
    const ok = await copyShareUrlText(url);
    showToast(ok ? "Share link copied." : "Select the link to copy.", { durationMs: 2200 });
  });
  els.shareForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const ctx = state.shareContext;
    if (!ctx?.lesson) return;
    const recipients = Array.from(state.shareSelectedEmails);
    const note = els.shareNoteInput.value.trim();
    const includeTrail = !els.shareIncludeTrailWrap.hidden && els.shareIncludeTrail.checked;

    els.shareSubmitBtn.disabled = true;
    setTileLabel(els.shareSubmitBtn, recipients.length ? "Sending..." : "Creating link...");
    try {
      const res = await apiJson(`/api/lessons/${encodeURIComponent(ctx.lesson.id)}/share`, {
        method: "POST",
        body: {
          recipient_emails: recipients,
          note,
          include_trail: includeTrail,
          target_artifact_slug: ctx.artifact?.slug || "",
          target_section_id: ctx.section?.id || "",
        },
      });
      const share = res.share;
      const shareUrl = `${window.location.origin}/#share=${encodeURIComponent(share.id)}`;
      els.shareLinkInput.value = shareUrl;
      els.shareLinkBox.hidden = false;

      const copied = await copyShareUrlText(shareUrl);
      if (recipients.length > 0) {
        const names = recipients.map((em) => {
          const hit = (state.shareRecipients || []).find((r) => r.email === em);
          return hit ? hit.name : em;
        });
        const who = names.length <= 2 ? names.join(" & ") : `${names.length} family members`;
        showToast(copied ? `Shared with ${who} — link also copied.` : `Shared with ${who}.`, {
          tone: "ok",
          durationMs: 3000,
        });
      } else {
        showToast(copied ? "Share link copied." : "Share link ready.", { tone: "ok", durationMs: 2500 });
      }
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    } finally {
      els.shareSubmitBtn.disabled = false;
      updateShareSubmitLabel();
    }
  });

  els.addDomainForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const name = els.newDomainName.value.trim();
    if (!name) return;
    const key = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
    if (!key) return;
    const existing = Array.isArray(state.preferences.custom_domains)
      ? state.preferences.custom_domains.slice()
      : [];
    if (!existing.some((d) => d.key === key)) {
      existing.push({ key, name, blurb: "Custom domain" });
    }
    const pinned = Array.from(new Set([...(state.preferences.pinned_domains || []), key]));
    els.newDomainName.value = "";
    await saveDomainPrefs({ custom_domains: existing, pinned_domains: pinned });
  });
}
