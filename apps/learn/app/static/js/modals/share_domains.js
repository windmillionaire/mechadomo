/* Learn — Cross-User Share Dialog & Domains Customization Dialog */

import { openDialog, showToast } from "toolbox-ui";
import { apiJson } from "../api.js";
import { els, makeUiIcon, openConfirmDialog, setTileLabel } from "../dom.js";
import { appHooks, state } from "../state.js";

// ── Share Dialog ────────────────────────────────────────────────────────────

const SAMPLE_SHARE_DISABLED_HINT = "Disabled in Sample Workspace";

export function isSampleWorkspaceActive() {
  return Boolean(state.sampleWorkspace?.active || state.user?.is_sample_workspace);
}

function formatShortDate(isoStr) {
  if (!isoStr) return "";
  const ts = Date.parse(isoStr);
  if (Number.isNaN(ts)) return "";
  try {
    return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" }).format(new Date(ts));
  } catch {
    return isoStr.slice(0, 10);
  }
}

function formatFullDateTime(isoStr) {
  if (!isoStr) return "";
  const ts = Date.parse(isoStr);
  if (Number.isNaN(ts)) return "";
  try {
    return new Intl.DateTimeFormat(undefined, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    }).format(new Date(ts));
  } catch {
    return isoStr;
  }
}

function describeShareScope(sh) {
  if (sh.target_artifact_slug) {
    return sh.target_artifact_title ? `Visual: ${sh.target_artifact_title}` : "Interactive visual";
  }
  if (sh.target_section_id) {
    return sh.target_section_heading ? `Section: ${sh.target_section_heading}` : "Targeted section";
  }
  if (sh.include_trail && Number(sh.trail_count || 1) > 1) {
    return `${sh.trail_count}-topic trail`;
  }
  return "Lesson";
}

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
    els.shareLinkInput.value = url;
    els.shareLinkBox.hidden = false;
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
  const sampleDisabled = isSampleWorkspaceActive();
  const list = sampleDisabled ? [] : state.shareRecipients || [];
  els.shareRecipientsList.replaceChildren();
  const hasRecipients = list.length > 0;
  if (els.shareRecipientsWrap) {
    els.shareRecipientsWrap.hidden = !hasRecipients;
  }
  if (els.shareRecipientsEmpty) {
    els.shareRecipientsEmpty.hidden = sampleDisabled || hasRecipients;
  }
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

export function renderSentSharesDrawer() {
  if (!els.shareSentDisclosure || !els.shareSentList || !els.shareSentCount) return;
  const shares = Array.isArray(state.shareSentList) ? state.shareSentList : [];
  const countSpan = els.shareSentCount.querySelector("span");
  if (countSpan) countSpan.textContent = String(shares.length);
  else els.shareSentCount.textContent = String(shares.length);

  els.shareSentList.replaceChildren();
  if (!shares.length) {
    els.shareSentDisclosure.hidden = true;
    els.shareSentDisclosure.open = false;
    return;
  }
  els.shareSentDisclosure.hidden = false;

  const lessonId = state.shareContext?.lesson?.id || "";

  for (const sh of shares) {
    const item = document.createElement("div");
    item.className = "share-sent-item";
    item.dataset.shareId = sh.id;

    const head = document.createElement("div");
    head.className = "share-sent-head";

    const scopeMeta = document.createElement("div");
    scopeMeta.className = "share-sent-meta";
    const scopeLabel = describeShareScope(sh);
    const scopeBadge = document.createElement("span");
    scopeBadge.className = "badge";
    scopeBadge.textContent = scopeLabel;
    scopeMeta.append(scopeBadge);

    const createdLabel = formatShortDate(sh.created_at);
    if (createdLabel) {
      const dateEl = document.createElement("span");
      dateEl.className = "muted tiny num";
      dateEl.textContent = createdLabel;
      dateEl.title = formatFullDateTime(sh.created_at);
      scopeMeta.append(dateEl);
    }

    const actions = document.createElement("div");
    actions.className = "share-sent-actions";

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "btn btn-ghost btn-sm";
    copyBtn.setAttribute("aria-label", `Copy link for ${scopeLabel}`);
    const copySpan = document.createElement("span");
    copySpan.textContent = "Copy";
    copyBtn.append(makeUiIcon("copy"), copySpan);
    copyBtn.addEventListener("click", async () => {
      const url = `${window.location.origin}/#share=${encodeURIComponent(sh.id)}`;
      const ok = await copyShareUrlText(url);
      showToast(ok ? "Share link copied." : "Could not copy share link.", {
        tone: ok ? "ok" : "danger",
        durationMs: 2200,
      });
    });

    const revokeBtn = document.createElement("button");
    revokeBtn.type = "button";
    revokeBtn.className = "btn btn-danger-ghost btn-sm";
    revokeBtn.setAttribute("aria-label", `Revoke ${scopeLabel} share`);
    const revokeSpan = document.createElement("span");
    revokeSpan.textContent = "Revoke";
    revokeBtn.append(revokeSpan);
    revokeBtn.addEventListener("click", async () => {
      const ok = await openConfirmDialog({
        title: "Revoke share?",
        message: "Recipients will no longer be able to open this link. Copies already opened stay in their Atlas.",
        confirmLabel: "Revoke",
      });
      if (!ok) return;
      revokeBtn.disabled = true;
      revokeSpan.textContent = "Revoking...";
      try {
        const targetLessonId = sh.lesson_id || lessonId;
        await apiJson(
          `/api/lessons/${encodeURIComponent(targetLessonId)}/shares/${encodeURIComponent(sh.id)}`,
          { method: "DELETE" },
        );
        state.shareSentList = (state.shareSentList || []).filter((entry) => entry.id !== sh.id);
        if (els.shareLinkInput.value.includes(`#share=${encodeURIComponent(sh.id)}`) || els.shareLinkInput.value.includes(`#share=${sh.id}`)) {
          els.shareLinkInput.value = "";
          els.shareLinkBox.hidden = true;
        }
        renderSentSharesDrawer();
      } catch (err) {
        revokeBtn.disabled = false;
        revokeSpan.textContent = "Revoke";
        showToast(err.message, { tone: "danger" });
      }
    });

    actions.append(copyBtn, revokeBtn);
    head.append(scopeMeta, actions);
    item.append(head);

    if (sh.note) {
      const noteEl = document.createElement("p");
      noteEl.className = "share-sent-note tiny";
      noteEl.textContent = `“${sh.note}”`;
      item.append(noteEl);
    }

    const recipList = document.createElement("div");
    recipList.className = "share-sent-recipients";
    const targeted = Array.isArray(sh.recipient_statuses) ? sh.recipient_statuses : [];
    const openAccepts = Array.isArray(sh.open_link_accepts) ? sh.open_link_accepts : [];

    if (targeted.length > 0) {
      for (const r of targeted) {
        const row = document.createElement("div");
        row.className = "share-sent-recip-row";
        const who = document.createElement("span");
        who.className = "share-sent-recip-name";
        who.textContent = r.name || r.email;
        who.title = r.email || "";

        const pill = document.createElement("span");
        if (r.opened_at) {
          pill.className = "pill pill-ok";
          const shortOpened = formatShortDate(r.opened_at);
          pill.textContent = shortOpened ? `Opened ${shortOpened}` : "Opened";
          pill.title = `Opened ${formatFullDateTime(r.opened_at)}`;
        } else if (r.dismissed_at) {
          pill.className = "badge";
          pill.textContent = "Dismissed";
          pill.title = `Dismissed ${formatFullDateTime(r.dismissed_at)}`;
        } else {
          pill.className = "badge";
          pill.textContent = "Not opened";
        }
        row.append(who, pill);
        recipList.append(row);
      }
    } else if (openAccepts.length > 0) {
      for (const acc of openAccepts) {
        const row = document.createElement("div");
        row.className = "share-sent-recip-row";
        const who = document.createElement("span");
        who.className = "share-sent-recip-name";
        who.textContent = acc.name || acc.email;
        who.title = acc.email || "";
        const pill = document.createElement("span");
        pill.className = "pill pill-ok";
        const shortOpened = formatShortDate(acc.opened_at);
        pill.textContent = shortOpened ? `Opened ${shortOpened}` : "Opened";
        pill.title = `Opened ${formatFullDateTime(acc.opened_at)}`;
        row.append(who, pill);
        recipList.append(row);
      }
    } else {
      const row = document.createElement("div");
      row.className = "share-sent-recip-row";
      const who = document.createElement("span");
      who.className = "share-sent-recip-name muted";
      who.textContent = "Anyone signed in";
      const pill = document.createElement("span");
      pill.className = "badge";
      pill.textContent = "Not opened";
      row.append(who, pill);
      recipList.append(row);
    }

    item.append(recipList);
    els.shareSentList.append(item);
  }
}

export async function loadLessonSentShares(lessonId) {
  if (!lessonId) return;
  state.shareSentLoading = true;
  try {
    const data = await apiJson(`/api/lessons/${encodeURIComponent(lessonId)}/shares`);
    if (state.shareContext?.lesson?.id !== lessonId) return;
    state.shareSentList = Array.isArray(data.shares) ? data.shares : [];
  } catch {
    if (state.shareContext?.lesson?.id !== lessonId) return;
    state.shareSentList = [];
  } finally {
    state.shareSentLoading = false;
    renderSentSharesDrawer();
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
  state.shareSentList = [];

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
  if (els.shareRecipientsWrap) {
    els.shareRecipientsWrap.hidden = true;
  }
  if (els.shareRecipientsEmpty) {
    els.shareRecipientsEmpty.hidden = true;
  }
  els.shareRecipientsList.replaceChildren();
  if (els.shareSentDisclosure) {
    els.shareSentDisclosure.hidden = true;
    els.shareSentDisclosure.open = false;
  }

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

  const sampleDisabled = isSampleWorkspaceActive();
  if (els.shareSampleNote) {
    els.shareSampleNote.hidden = !sampleDisabled;
  }
  els.shareNoteInput.disabled = sampleDisabled;
  els.shareIncludeTrail.disabled = sampleDisabled;
  els.shareSubmitBtn.disabled = sampleDisabled;
  if (sampleDisabled) {
    els.shareSubmitBtn.title = SAMPLE_SHARE_DISABLED_HINT;
    els.shareSubmitBtn.setAttribute("aria-disabled", "true");
    if (els.shareSampleNote) {
      els.shareSubmitBtn.setAttribute("aria-describedby", "share-sample-note");
    }
  } else {
    els.shareSubmitBtn.title = "";
    els.shareSubmitBtn.removeAttribute("aria-disabled");
    els.shareSubmitBtn.removeAttribute("aria-describedby");
  }

  updateShareSubmitLabel();
  openDialog(els.shareDialog);

  if (sampleDisabled) {
    state.shareRecipients = [];
    return;
  }

  const [recipRes] = await Promise.allSettled([
    apiJson("/api/share/recipients"),
    loadLessonSentShares(lsn.id),
  ]);
  if (recipRes.status === "fulfilled") {
    state.shareRecipients = recipRes.value.recipients || [];
  } else {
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
    showToast(err.message, { tone: "danger" });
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
    showToast(ok ? "Share link copied." : "Select the link to copy.", {
      tone: ok ? "ok" : "warm",
      durationMs: 2200,
    });
  });
  els.shareForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (isSampleWorkspaceActive()) return;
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
      } else if (copied) {
        showToast("Share link copied.", { tone: "ok", durationMs: 2500 });
      }
      await loadLessonSentShares(ctx.lesson.id);
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    } finally {
      els.shareSubmitBtn.disabled = isSampleWorkspaceActive();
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
