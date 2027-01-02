/* Learn — Lightbox, Illustration Generator & Isolated Interactive Artifact Modals */

import {
  closeActionMenu,
  closeDialog,
  openActionMenu,
  openDialog,
  scrollIntoViewSafe,
  showToast,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { els, openConfirmDialog, setTileLabel } from "../dom.js";
import { getContextLesson, scheduleScrollJumpSync } from "../nav.js";
import { appHooks, ILLUSTRATION_STYLE_NOUNS, state } from "../state.js";

// ── Lightbox ────────────────────────────────────────────────────────────────

export function openLightbox(media, lesson = null) {
  state.activeLightboxMedia = media || null;
  state.activeLightboxLesson = lesson || state.activeLesson || null;
  els.lightboxTitle.textContent = media.title || "Reference visual";
  els.lightboxImg.src = media.url;
  els.lightboxImg.alt = media.caption || media.title || "";
  els.lightboxCaption.textContent = media.caption || "";
  els.lightboxAttribution.textContent = media.attribution || "";
  els.lightboxFoot.hidden = !(state.activeLightboxLesson && media?.id);
  openDialog(els.lightboxDialog);
}

// ── Illustration Generator Dialog ───────────────────────────────────────────

function defaultIllustrationPlaceholder(_lesson, _sectionId, style) {
  const styleNoun = ILLUSTRATION_STYLE_NOUNS[style] || "visual diagram";
  return `Optional details for this ${styleNoun}...`;
}

export function setIllustrationStyle(style) {
  if (!state.illustrationContext) return;
  const clean = Object.hasOwn(ILLUSTRATION_STYLE_NOUNS, style) ? style : "diagram";
  state.illustrationContext.style = clean;
  els.illustrationStyleChips.querySelectorAll("[data-style]").forEach((btn) => {
    const active = btn.dataset.style === clean;
    btn.setAttribute("aria-pressed", String(active));
  });
  syncIllustrationModalUi();
}

export function syncIllustrationModalUi() {
  const ctx = state.illustrationContext;
  if (!ctx?.lesson) return;
  const lsn = ctx.lesson;
  const mediaList = lsn.media || [];
  els.illustrationPromptInput.placeholder = defaultIllustrationPlaceholder(
    lsn,
    els.illustrationSectionSelect.value || "",
    ctx.style || "diagram",
  );
  const replacing = !els.illustrationReplaceWrap.hidden && els.illustrationReplaceCheck.checked;
  els.illustrationReplaceSelect.hidden = !(replacing && mediaList.length > 1);
  els.illustrationDialogTitle.textContent = replacing ? "Replace Illustration" : "Create Illustration";
  if (!els.illustrationSubmitBtn.disabled) {
    setTileLabel(els.illustrationSubmitBtn, replacing ? "Replace" : "Generate");
  }
}

export function openIllustrationDialog({ lesson = null, replaceMedia = null } = {}) {
  const lsn = lesson || state.activeLesson;
  if (!lsn) return;
  state.illustrationContext = {
    lesson: lsn,
    style: "diagram",
  };

  // Focus dropdown: Whole lesson or specific section
  els.illustrationSectionSelect.replaceChildren();
  const wholeOpt = document.createElement("option");
  wholeOpt.value = "";
  wholeOpt.textContent = `Whole lesson — ${lsn.title}`;
  els.illustrationSectionSelect.append(wholeOpt);
  for (const sec of lsn.sections || []) {
    const opt = document.createElement("option");
    opt.value = sec.id;
    opt.textContent = sec.heading;
    els.illustrationSectionSelect.append(opt);
  }
  els.illustrationSectionSelect.value =
    replaceMedia?.section_id && (lsn.sections || []).some((s) => s.id === replaceMedia.section_id)
      ? replaceMedia.section_id
      : "";

  els.illustrationPromptInput.value = "";

  // Replace existing option (only when the lesson already has illustrations)
  const mediaList = lsn.media || [];
  els.illustrationReplaceSelect.replaceChildren();
  if (mediaList.length > 0) {
    els.illustrationReplaceWrap.hidden = false;
    for (const m of mediaList) {
      const opt = document.createElement("option");
      opt.value = m.id;
      const rawLbl = (m.caption || m.title || "Illustration").trim();
      opt.textContent = rawLbl.length > 64 ? `${rawLbl.slice(0, 61)}...` : rawLbl;
      els.illustrationReplaceSelect.append(opt);
    }
    const defaultTarget =
      replaceMedia ||
      [...mediaList].reverse().find((m) => m.source === "gemini_image") ||
      mediaList[mediaList.length - 1];
    els.illustrationReplaceSelect.value = defaultTarget.id;
    els.illustrationReplaceCheck.checked = Boolean(replaceMedia);
    if (replaceMedia) {
      const targetText = (replaceMedia.caption || replaceMedia.title || "this illustration").trim();
      const shortLbl = targetText.length > 42 ? `${targetText.slice(0, 39)}...` : targetText;
      els.illustrationReplaceLabel.textContent = `Replace “${shortLbl}”`;
    } else {
      els.illustrationReplaceLabel.textContent =
        mediaList.length === 1 ? "Replace existing illustration" : "Replace an existing illustration";
    }
  } else {
    els.illustrationReplaceWrap.hidden = true;
    els.illustrationReplaceCheck.checked = false;
  }

  els.illustrationSubmitBtn.disabled = false;
  setIllustrationStyle("diagram");
  openDialog(els.illustrationDialog, { initialFocus: els.illustrationPromptInput });
}

// ── Interactive HTML Artifacts (Shared artifacts.<domain>/learn) ────────────

export function artifactUrlFor(lsn, relPath) {
  const origin = (lsn.artifact_origin || state.artifactOrigin || "").replace(/\/$/, "");
  const token = lsn.artifact_token || "";
  if (!origin || !token || !relPath) return "";
  return `${origin}/learn/p/${encodeURIComponent(token)}/${relPath}`;
}

export function openArtifactDialog(lsn, art) {
  state.activeArtifact = art;
  state.activeArtifactLesson = lsn;
  const url = artifactUrlFor(lsn, art.path);
  if (!url) {
    showToast("Artifact preview origin is unavailable.");
    return;
  }
  els.artifactDialogTitle.textContent = art.title || "Interactive visual";
  els.artifactDialogTitle.title = art.summary || art.title || "";
  if (els.artifactDialogSub) {
    const lessonTitle = String(lsn?.title || "").trim();
    els.artifactDialogSub.textContent = lessonTitle ? `Interactive visual · ${lessonTitle}` : "";
    els.artifactDialogSub.hidden = !lessonTitle;
  }
  els.artifactOpenTab.href = url;
  els.artifactFrame.src = url;
  els.artifactAskInput.value = "";
  state.artifactContext = art.title ? `Viewing interactive visual: ${art.title}` : "";
  openDialog(els.artifactDialog);
}

export function triggerArtifactPrint(frameEl = els.artifactFrame) {
  const win = frameEl?.contentWindow;
  if (!win || typeof win.postMessage !== "function") return false;
  const sandbox = frameEl.getAttribute?.("sandbox");
  const isOpaqueSandboxed =
    sandbox !== null &&
    sandbox !== undefined &&
    !String(sandbox).toLowerCase().split(/\s+/).includes("allow-same-origin");
  let targetOrigin = "*";
  if (!isOpaqueSandboxed) {
    const rawExpected = String(
      state.activeArtifactLesson?.artifact_origin || state.artifactOrigin || "",
    ).trim();
    if (!rawExpected) return false;
    try {
      targetOrigin = new URL(rawExpected, window.location.origin).origin;
    } catch {
      return false;
    }
  }
  win.postMessage({ type: "learn:print" }, targetOrigin);
  return true;
}

function isTrustedArtifactMessage(ev) {
  const frame = els.artifactFrame;
  if (!frame?.contentWindow || ev.source !== frame.contentWindow) return false;
  const sandbox = frame.getAttribute("sandbox");
  const isOpaqueSandboxed =
    sandbox !== null &&
    sandbox !== undefined &&
    !sandbox.toLowerCase().split(/\s+/).includes("allow-same-origin");
  if (ev.origin === "null") {
    return isOpaqueSandboxed;
  }
  const rawExpected = String(
    state.activeArtifactLesson?.artifact_origin || state.artifactOrigin || "",
  ).trim();
  if (!rawExpected) return false;
  try {
    const expectedOrigin = new URL(rawExpected, window.location.origin).origin;
    if (!expectedOrigin || expectedOrigin === "null") return false;
    if ("Origin" in globalThis) {
      let senderOrigin;
      try {
        senderOrigin = Origin.from(ev);
      } catch {
        senderOrigin = Origin.from(ev.origin);
      }
      return senderOrigin.isSameOrigin(Origin.from(expectedOrigin));
    }
    const senderUrl = new URL(ev.origin);
    return senderUrl.origin !== "null" && senderUrl.origin === expectedOrigin;
  } catch {
    return false;
  }
}

export function wireMediaArtifactEvents() {
  els.lightboxReplaceBtn.addEventListener("click", () => {
    const media = state.activeLightboxMedia;
    const lsn = state.activeLightboxLesson || state.activeLesson;
    if (!media || !lsn) return;
    closeDialog(els.lightboxDialog, "replace");
    openIllustrationDialog({ lesson: lsn, replaceMedia: media });
  });
  els.lightboxDeleteBtn.addEventListener("click", async () => {
    const media = state.activeLightboxMedia;
    const lsn = state.activeLightboxLesson || state.activeLesson;
    if (!media || !lsn) return;
    const ok = await openConfirmDialog({
      title: "Delete illustration?",
      message: "Remove this illustration from the lesson?",
      confirmLabel: "Delete",
    });
    if (!ok) return;
    els.lightboxDeleteBtn.disabled = true;
    try {
      const res = await apiJson(
        `/api/lessons/${encodeURIComponent(lsn.id)}/media/${encodeURIComponent(media.id)}`,
        { method: "DELETE" },
      );
      lsn.media = Array.isArray(res.all_media)
        ? res.all_media
        : (lsn.media || []).filter((item) => item.id !== media.id);
      appHooks.renderLessonMediaStrip(lsn);
      scheduleScrollJumpSync();
      closeDialog(els.lightboxDialog, "delete");
      showToast("Removed illustration.", { durationMs: 2200 });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    } finally {
      els.lightboxDeleteBtn.disabled = false;
    }
  });

  els.illustrationStyleChips.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-style]");
    if (!btn) return;
    setIllustrationStyle(btn.dataset.style);
  });
  els.illustrationSectionSelect.addEventListener("change", syncIllustrationModalUi);
  els.illustrationReplaceCheck.addEventListener("change", syncIllustrationModalUi);
  els.illustrationForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const ctx = state.illustrationContext;
    if (!ctx?.lesson) return;
    const lsn = ctx.lesson;
    const replacing = !els.illustrationReplaceWrap.hidden && els.illustrationReplaceCheck.checked;
    const replaceMediaId = replacing ? els.illustrationReplaceSelect.value || "" : "";

    els.illustrationSubmitBtn.disabled = true;
    setTileLabel(els.illustrationSubmitBtn, replacing ? "Replacing..." : "Generating...");
    try {
      const res = await apiJson(`/api/lessons/${encodeURIComponent(lsn.id)}/media/generate`, {
        method: "POST",
        body: {
          style: ctx.style || "diagram",
          section_id: els.illustrationSectionSelect.value || "",
          prompt_hint: els.illustrationPromptInput.value.trim(),
          replace_media_id: replaceMediaId,
        },
      });
      lsn.media = Array.isArray(res.all_media)
        ? res.all_media
        : [...(lsn.media || []), res.media];
      appHooks.renderLessonMediaStrip(lsn);
      scheduleScrollJumpSync();
      closeDialog(els.illustrationDialog, "ok");
      const anchoredSid = res.media?.section_id || "";
      const anchoredHost = anchoredSid
        ? els.lessonSections.querySelector(`.section-media-host[data-section-id="${CSS.escape(anchoredSid)}"]`)
        : null;
      if (anchoredHost && !anchoredHost.hidden) {
        scrollIntoViewSafe(anchoredHost, { block: "nearest" });
      } else if (!els.lessonMediaStrip.hidden) {
        scrollIntoViewSafe(els.lessonMediaStrip, { block: "nearest" });
      }
      showToast(replaceMediaId ? "Replaced illustration." : "Generated illustration.", {
        tone: "ok",
        durationMs: 2500,
      });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    } finally {
      els.illustrationSubmitBtn.disabled = false;
      syncIllustrationModalUi();
    }
  });

  els.artifactDialog.addEventListener("close", () => {
    closeActionMenu({ restoreFocus: false });
    els.artifactFrame.src = "about:blank";
    appHooks.syncAdvisorContext();
  });

  const handleArtifactPrint = () => {
    if (!triggerArtifactPrint()) {
      showToast("Visual is not ready to print yet.", { durationMs: 2200 });
    }
  };

  const handleArtifactShare = () => {
    const lsn = state.activeArtifactLesson || state.activeLesson;
    if (lsn && state.activeArtifact) {
      appHooks.openShareDialog({ lesson: lsn, artifact: state.activeArtifact });
    }
  };

  const handleArtifactDelete = async () => {
    const lsn = state.activeArtifactLesson || state.activeLesson;
    const art = state.activeArtifact;
    if (!lsn || !art) return;
    closeDialog(els.artifactDialog, "cancel");
    const ok = await openConfirmDialog({
      title: "Delete interactive visual?",
      message: `Remove “${art.title}” from this lesson?`,
      confirmLabel: "Delete",
    });
    if (!ok) return;
    try {
      const res = await apiJson(
        `/api/lessons/${encodeURIComponent(lsn.id)}/artifacts/${encodeURIComponent(art.slug)}`,
        { method: "DELETE" },
      );
      lsn.artifacts = res.artifacts || [];
      if (state.activeLesson?.id === lsn.id) {
        state.activeLesson.artifacts = lsn.artifacts;
        appHooks.renderLessonArtifacts(state.activeLesson);
      }
      const atlasMatch = (state.atlas?.lessons || []).find((item) => item.id === lsn.id);
      if (atlasMatch) {
        atlasMatch.artifacts = lsn.artifacts;
        atlasMatch.artifact_count = lsn.artifacts.length;
        if (state.activeTab === "atlas") {
          appHooks.renderAtlasTopicsList();
        }
      }
      showToast("Interactive visual deleted.", { durationMs: 2400 });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  };

  /** @returns {import("toolbox-ui").ActionMenuItem[]} */
  const buildArtifactMenuItems = () => [
    {
      label: "Share",
      icon: "share",
      onSelect: () => handleArtifactShare(),
    },
    {
      label: "Print",
      onSelect: () => handleArtifactPrint(),
    },
    { divider: true },
    {
      label: "Delete",
      icon: "trash",
      tone: "danger",
      onSelect: () => handleArtifactDelete(),
    },
  ];

  if (els.artifactMoreBtn) {
    els.artifactMoreBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      openActionMenu(els.artifactMoreBtn, buildArtifactMenuItems(), {
        ariaLabel: "Visual actions",
        keyboard: ev.detail === 0,
        align: "end",
      });
    });
    els.artifactMoreBtn.addEventListener("keydown", (ev) => {
      if (ev.key !== "ArrowDown") return;
      ev.preventDefault();
      ev.stopPropagation();
      openActionMenu(els.artifactMoreBtn, buildArtifactMenuItems(), {
        ariaLabel: "Visual actions",
        keyboard: true,
        align: "end",
      });
    });
  }

  if (els.artifactPrintBtn) {
    els.artifactPrintBtn.addEventListener("click", handleArtifactPrint);
  }
  els.artifactShareBtn.addEventListener("click", handleArtifactShare);
  els.artifactAskForm.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const q = els.artifactAskInput.value.trim();
    if (!q) {
      els.artifactAskInput.focus();
      return;
    }
    const artLesson = state.activeArtifactLesson || getContextLesson();
    els.artifactAskInput.value = "";
    els.artifactFrame.src = "about:blank";
    if (els.artifactDialog.open) closeDialog(els.artifactDialog, "cancel");
    appHooks.sendAdvisorMessage(q, { lesson: artLesson });
  });
  els.artifactDeleteBtn.addEventListener("click", handleArtifactDelete);

  // postMessage bridge from isolated interactive HTML artifacts
  window.addEventListener("message", (ev) => {
    if (!isTrustedArtifactMessage(ev)) return;
    const data = ev.data;
    if (!data || typeof data !== "object") return;
    if (data.type === "learn:context" && typeof data.summary === "string") {
      state.artifactContext = data.summary.slice(0, 400);
    } else if (data.type === "learn:prompt" && typeof data.prompt === "string") {
      const artLesson = state.activeArtifactLesson || getContextLesson();
      if (els.artifactDialog.open) closeDialog(els.artifactDialog, "cancel");
      appHooks.sendAdvisorMessage(data.prompt, { lesson: artLesson });
    }
  });
}
