import {
  closeDialog,
  confirmDialog,
  preserveViewportState,
  scrollIntoViewSafe,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { api } from "./api.js";
import {
  closePopover,
  els,
  previewUrl,
  setArtifactExpanded,
  setArtifactPaneCollapsed,
  setCountBadge,
  setDrawerOpen,
  setMobileView,
} from "./dom.js";
import {
  clearSavedTestDraft,
  compactPracticeTestLabel,
  ERROR_LOG_PATH,
  getActivePracticeTestSlug,
  isImageFilename,
  state,
  STUDY_SHEET_PATH,
  syncUrlHash,
} from "./state.js";
import { loadTopicMistakes } from "./mistakes.js";
import { getOpenMistakeRules, getPinnedTurns, renderStudySheetView } from "./study_sheet.js";

/** @type {Record<string, (...args: any[]) => any>} */
const artifactsHandlers = {
  onOpenPracticeTestDialog: () => {},
};

export function configureArtifactsHandlers(handlers = {}) {
  Object.assign(artifactsHandlers, handlers);
}

export function resolveExpectedArtifactOrigin() {
  const raw = String(state.artifactOrigin || "").trim();
  if (!raw) return "";
  try {
    const parsed = new URL(raw, window.location.origin);
    return parsed.origin !== "null" ? parsed.origin : "";
  } catch {
    return "";
  }
}

export function isArtifactFrameOpaque() {
  const sandbox = els.artifactFrame?.getAttribute("sandbox");
  if (sandbox === null || sandbox === undefined) return false;
  return !sandbox.toLowerCase().split(/\s+/).includes("allow-same-origin");
}

export function isTrustedArtifactMessage(event) {
  if (!els.artifactFrame?.contentWindow || event.source !== els.artifactFrame.contentWindow) {
    return false;
  }
  // Sandboxed artifact iframe without allow-same-origin has an opaque ("null") origin.
  // Accept "null" strictly when the sender is our sandboxed artifactFrame.contentWindow.
  if (event.origin === "null") {
    return isArtifactFrameOpaque();
  }
  const expectedOrigin = resolveExpectedArtifactOrigin();
  if (!expectedOrigin) return false;
  try {
    if ("Origin" in globalThis) {
      let senderOrigin;
      try {
        senderOrigin = Origin.from(event);
      } catch {
        senderOrigin = Origin.from(event.origin);
      }
      return senderOrigin.isSameOrigin(Origin.from(expectedOrigin));
    }
    const senderUrl = new URL(event.origin);
    return senderUrl.origin !== "null" && senderUrl.origin === expectedOrigin;
  } catch {
    return false;
  }
}

export function postToArtifactFrame(payload) {
  const win = els.artifactFrame?.contentWindow;
  if (!win) return;
  // Sandboxed iframes without allow-same-origin run in an opaque ("null") origin where
  // browsers require targetOrigin="*" for delivery; non-opaque iframes pin the exact artifact origin.
  const targetOrigin = isArtifactFrameOpaque() ? "*" : resolveExpectedArtifactOrigin();
  if (!targetOrigin) return;
  win.postMessage(payload, targetOrigin);
}

export async function confirmLeavePracticeTestIfNeeded(targetPath = "", { isReload = false } = {}) {
  const dirty = state.activeTestDraft;
  if (!dirty || !dirty.hasUnsavedDraft) return true;
  if (!isReload && targetPath && targetPath === state.activePreviewPath) return true;

  const photoCount = Number(dirty.pendingPhotoCount || 0);
  const body = photoCount > 0
    ? `Your typed answers are saved as a draft, but ${photoCount} attached photo(s) on this unsubmitted practice test will be lost if you leave now.`
    : "You have unsubmitted answers on this practice test (saved as a draft so you can return later). Switch away?";
  return confirmDialog({
    title: photoCount > 0 ? "Leave test with attached photos?" : "Leave unsubmitted practice test?",
    message: body,
    confirmLabel: isReload ? "Reload anyway" : "Switch anyway",
    cancelLabel: "Stay on test",
    danger: photoCount > 0,
  });
}

let _artifactFrameLoadTimer = null;

export function loadArtifactFrameUrl(url) {
  const frame = els.artifactFrame;
  if (!frame || !url) return;
  if (_artifactFrameLoadTimer !== null) {
    clearTimeout(_artifactFrameLoadTimer);
    _artifactFrameLoadTimer = null;
  }
  const finishLoad = () => {
    frame.classList.remove("is-loading");
    if (_artifactFrameLoadTimer !== null) {
      clearTimeout(_artifactFrameLoadTimer);
      _artifactFrameLoadTimer = null;
    }
    if (state.pendingJumpQid) {
      const targetQid = state.pendingJumpQid;
      setTimeout(() => {
        if (state.pendingJumpQid === targetQid) {
          postToArtifactFrame({ type: "study-studio:jump-question", qid: targetQid });
          state.pendingJumpQid = "";
        }
      }, 120);
    }
  };
  frame.classList.add("is-loading");
  frame.addEventListener("load", finishLoad, { once: true });
  frame.addEventListener("error", finishLoad, { once: true });
  _artifactFrameLoadTimer = setTimeout(finishLoad, 2500);
  frame.src = url;
}

export function syncUploadPreviewActions() {
  const isUpload = Boolean(state.activePreviewPath && state.activePreviewPath.startsWith("uploads/"));
  if (els.artifactAttachBtn) {
    els.artifactAttachBtn.hidden = !isUpload;
    if (isUpload) {
      const fname = state.activePreviewPath.slice("uploads/".length);
      const attached = state.pendingAttachments.includes(fname);
      const label = document.createElement("span");
      label.textContent = attached ? "Attached" : "Attach to Chat";
      if (attached) {
        els.artifactAttachBtn.replaceChildren(tbIcon("check", "sm"), label);
      } else {
        els.artifactAttachBtn.replaceChildren(label);
      }
      els.artifactAttachBtn.setAttribute("aria-pressed", attached ? "true" : "false");
    }
  }
  if (els.artifactDownloadBtn) {
    els.artifactDownloadBtn.hidden = !isUpload;
    if (isUpload) {
      const fname = state.activePreviewPath.slice("uploads/".length);
      const rec = state.uploads.find((u) => u.filename === fname);
      const dlHref = rec && state.activeTopicId
        ? `/api/topics/${encodeURIComponent(state.activeTopicId)}/uploads/${encodeURIComponent(rec.id)}/download`
        : previewUrl(state.activePreviewPath);
      els.artifactDownloadBtn.href = dlHref || "#";
      els.artifactDownloadBtn.setAttribute("download", rec?.original_name || fname);
    }
  }
  syncArtifactMobileHeader();
}

function getActiveToolDisplayTitle() {
  const p = state.activePreviewPath || "";
  if (!p) return "Study Tools";
  if (p === ERROR_LOG_PATH) return "Error Log";
  if (p === STUDY_SHEET_PATH) return "Study Sheet";
  if (p.startsWith("uploads/")) return p.slice("uploads/".length);
  const art = state.artifacts.find((a) => a.path === p);
  return art?.title || "Study Tool";
}

export function syncArtifactMobileHeader() {
  const p = state.activePreviewPath || "";
  const pinnedCount = getPinnedTurns().length;
  const openRulesCount = getOpenMistakeRules().length;
  const totalMistakes = Number(state.mistakesSummary?.total || 0);
  const toolCount = state.artifacts.length
    + (totalMistakes > 0 || p === ERROR_LOG_PATH ? 1 : 0)
    + (pinnedCount > 0 || openRulesCount > 0 || p === STUDY_SHEET_PATH ? 1 : 0)
    + (p.startsWith("uploads/") ? 1 : 0);

  if (els.artifactSwitcherLabel) {
    els.artifactSwitcherLabel.textContent = getActiveToolDisplayTitle();
  }
  if (els.artifactSwitcherBtn) {
    els.artifactSwitcherBtn.disabled = toolCount === 0;
  }

  const isUpload = p.startsWith("uploads/");
  const isErrorLog = p === ERROR_LOG_PATH;
  const isStudySheet = p === STUDY_SHEET_PATH;
  const testSlug = getActivePracticeTestSlug();
  const activeTestArt = testSlug ? state.artifacts.find((a) => a.slug === testSlug) : null;
  const isGradedTest = activeTestArt?.test_meta?.status === "graded";
  const isGenericHtmlArtifact = p.startsWith("artifacts/") && p.toLowerCase().endsWith(".html") && !testSlug;

  if (els.artifactMoreAttach) {
    els.artifactMoreAttach.hidden = !isUpload;
    if (isUpload) {
      const fname = p.slice("uploads/".length);
      const attached = state.pendingAttachments.includes(fname);
      const sp = els.artifactMoreAttach.querySelector("span");
      if (sp) sp.textContent = attached ? "Attached to Chat" : "Attach to Chat";
    }
  }
  if (els.artifactMoreDownload) {
    els.artifactMoreDownload.hidden = !isUpload;
    if (isUpload && els.artifactDownloadBtn) {
      els.artifactMoreDownload.href = els.artifactDownloadBtn.href || "#";
      const dlAttr = els.artifactDownloadBtn.getAttribute("download");
      if (dlAttr) els.artifactMoreDownload.setAttribute("download", dlAttr);
    }
  }
  if (els.artifactMorePrint) {
    els.artifactMorePrint.hidden = !(isStudySheet || isErrorLog || isGenericHtmlArtifact);
  }
  if (els.artifactMorePrintWorksheet) {
    els.artifactMorePrintWorksheet.hidden = !testSlug;
  }
  if (els.artifactMorePrintKey) {
    els.artifactMorePrintKey.hidden = !testSlug;
  }
  if (els.artifactMorePrintGraded) {
    els.artifactMorePrintGraded.hidden = !(testSlug && isGradedTest);
  }
  if (els.artifactMoreExportPinned) {
    els.artifactMoreExportPinned.hidden = !(isStudySheet && (pinnedCount > 0 || openRulesCount > 0));
  }
  if (els.artifactMoreReload) {
    els.artifactMoreReload.hidden = !p || isStudySheet;
  }

  const hasAnyAction = Boolean(
    isUpload || isErrorLog || isStudySheet || testSlug || isGenericHtmlArtifact || (p && !isStudySheet),
  );
  if (els.artifactMoreBtn) {
    els.artifactMoreBtn.hidden = !hasAnyAction;
    if (!hasAnyAction) closePopover(els.artifactMorePopover);
  }
}

export function renderArtifactPickerDialog() {
  const body = els.artifactPickerBody;
  if (!body) return;
  body.replaceChildren();

  const practiceTests = state.artifacts.filter((a) => a.kind === "practice-test");
  const otherArtifacts = state.artifacts.filter((a) => a.kind !== "practice-test");
  const pinnedCount = getPinnedTurns().length;
  const openRulesCount = getOpenMistakeRules().length;
  const totalMistakes = Number(state.mistakesSummary?.total || 0);
  const openMistakes = Number(state.mistakesSummary?.open_count || 0);
  const showErrorLog = totalMistakes > 0 || state.activePreviewPath === ERROR_LOG_PATH;
  const showStudySheet = pinnedCount > 0 || openRulesCount > 0 || state.activePreviewPath === STUDY_SHEET_PATH;
  const hasActiveUpload = Boolean(state.activePreviewPath && state.activePreviewPath.startsWith("uploads/"));
  const totalCount = state.artifacts.length
    + (showErrorLog ? 1 : 0)
    + (showStudySheet ? 1 : 0)
    + (hasActiveUpload ? 1 : 0);

  if (els.artifactPickerTitle) {
    els.artifactPickerTitle.textContent = totalCount > 0
      ? `Switch Study Tool (${totalCount})`
      : "Switch Study Tool";
  }

  const makeGroup = (heading) => {
    const sec = document.createElement("section");
    sec.className = "artifact-picker-group";
    const lbl = document.createElement("h3");
    lbl.className = "artifact-picker-group-label";
    lbl.textContent = heading;
    const list = document.createElement("div");
    list.className = "artifact-picker-list";
    sec.append(lbl, list);
    return { sec, list };
  };

  const makeRow = ({ title, subtitle = "", badgeText = "", badgeCls = "", active = false, onSelect }) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "artifact-picker-row" + (active ? " active" : "");
    btn.setAttribute("aria-current", active ? "true" : "false");
    const copy = document.createElement("span");
    copy.className = "artifact-picker-row-copy";
    const strong = document.createElement("strong");
    strong.textContent = title;
    copy.append(strong);
    if (subtitle) {
      const sub = document.createElement("span");
      sub.className = "artifact-picker-row-sub";
      sub.textContent = subtitle;
      copy.append(sub);
    }
    btn.append(copy);

    const trailing = document.createElement("span");
    trailing.className = "artifact-picker-row-trailing";
    if (badgeText) {
      const pill = document.createElement("span");
      pill.className = badgeCls || "tb-badge";
      pill.textContent = badgeText;
      trailing.append(pill);
    }
    if (active) {
      trailing.append(tbIcon("check", "sm"));
    }
    if (trailing.childNodes.length > 0) {
      btn.append(trailing);
    }
    btn.addEventListener("click", async () => {
      closeDialog(els.artifactPickerDialog);
      await onSelect();
    });
    return btn;
  };

  if (showErrorLog || showStudySheet) {
    const { sec, list } = makeGroup("Review Tools");
    if (showErrorLog) {
      list.append(makeRow({
        title: "Error Log",
        subtitle: "Mistakes across graded tests",
        badgeText: openMistakes > 0 ? `${openMistakes} open` : "All cleared",
        badgeCls: openMistakes > 0 ? "tb-badge tb-badge-warm num" : "tb-badge tb-badge-ok",
        active: state.activePreviewPath === ERROR_LOG_PATH,
        onSelect: () => openPreview(ERROR_LOG_PATH, "Error Log"),
      }));
    }
    if (showStudySheet) {
      const sheetBadge = pinnedCount > 0
        ? `${pinnedCount} pinned`
        : `${openRulesCount} rule${openRulesCount === 1 ? "" : "s"}`;
      list.append(makeRow({
        title: "Cornell Study Sheet",
        subtitle: openRulesCount > 0 ? "Pinned notes, recall & Error Log rules" : "Cue-and-cover active recall",
        badgeText: sheetBadge,
        badgeCls: "tb-badge tb-badge-warm num",
        active: state.activePreviewPath === STUDY_SHEET_PATH,
        onSelect: () => openPreview(STUDY_SHEET_PATH, "Study Sheet"),
      }));
    }
    body.append(sec);
  }

  if (practiceTests.length > 0) {
    const { sec, list } = makeGroup("Practice Tests");
    for (const art of practiceTests) {
      const tm = art.test_meta || {};
      const parts = [];
      if (tm.question_count) parts.push(`${tm.question_count} questions`);
      if (tm.status === "graded" && tm.missed_count !== null && tm.missed_count !== undefined) {
        parts.push(`${tm.missed_count} missed`);
      } else if (tm.estimated_minutes) {
        parts.push(`~${tm.estimated_minutes} min`);
      }
      let badgeText = "Ready";
      let badgeCls = "test-status-pill ready";
      if (tm.status === "graded" && tm.percent !== null && tm.percent !== undefined) {
        badgeText = `${tm.percent}%`;
        badgeCls = `test-status-pill ${tm.percent >= 80 ? "correct" : tm.percent >= 60 ? "partial" : "incorrect"}`;
      } else if (tm.status === "grading") {
        badgeText = "Grading…";
      } else if (tm.status === "grading_failed") {
        badgeText = "Retry";
        badgeCls = "test-status-pill partial";
      }
      list.append(makeRow({
        title: art.title || compactPracticeTestLabel(art, { forTab: false }),
        subtitle: parts.join(" · "),
        badgeText,
        badgeCls,
        active: state.activePreviewPath === art.path,
        onSelect: () => openPreview(art.path, art.title, art.updated_at),
      }));
    }
    body.append(sec);
  }

  if (otherArtifacts.length > 0) {
    const { sec, list } = makeGroup("Study Tools");
    for (const art of otherArtifacts) {
      list.append(makeRow({
        title: art.title,
        subtitle: art.summary || art.kind || "",
        active: state.activePreviewPath === art.path,
        onSelect: () => openPreview(art.path, art.title, art.updated_at),
      }));
    }
    body.append(sec);
  }

  if (hasActiveUpload) {
    const fname = state.activePreviewPath.slice("uploads/".length);
    const { sec, list } = makeGroup("Uploaded File");
    list.append(makeRow({
      title: fname,
      subtitle: "Current file preview",
      active: true,
      onSelect: () => openPreview(state.activePreviewPath, fname),
    }));
    body.append(sec);
  }

  if (body.childNodes.length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No study tools created for this topic yet.";
    body.append(empty);
  }
}

export function isNativeToolPath(relPath) {
  return relPath === ERROR_LOG_PATH || relPath === STUDY_SHEET_PATH;
}

function syncActivePreviewTabClasses(relPath) {
  let activeTabEl = null;
  for (const tab of els.artifactTabs.querySelectorAll(".artifact-tab")) {
    const isMatch = tab.dataset.artifactPath === relPath;
    tab.classList.toggle("active", isMatch);
    if (isMatch) activeTabEl = tab;
  }
  if (activeTabEl) {
    scrollIntoViewSafe(activeTabEl, { block: "nearest", inline: "nearest", behavior: "instant" });
  }
  for (const item of els.sidebarArtifactList.querySelectorAll(".artifact-sidebar-item")) {
    item.classList.toggle("active", item.dataset.artifactPath === relPath);
  }
  for (const item of els.sidebarTestList.querySelectorAll(".artifact-sidebar-item")) {
    item.classList.toggle("active", item.dataset.artifactPath === relPath);
  }
  for (const trigger of els.sidebarReviewList?.querySelectorAll(".review-trigger") || []) {
    trigger.classList.toggle("active", trigger.dataset.reviewPath === relPath);
  }
}

/**
 * @param {string} relPath
 * @param {string} [label=""]
 * @param {string | number} [cacheBust=""]
 * @param {{ force?: boolean, skipHash?: boolean }} [opts]
 * @returns {Promise<boolean>}
 */
export async function openPreview(relPath, label = "", cacheBust = "", { force = false, skipHash = false } = {}) {
  if (!force) {
    const ok = await confirmLeavePracticeTestIfNeeded(relPath);
    if (!ok) return false;
  }
  closePopover(els.practicePrintPopover);
  closePopover(els.artifactMorePopover);
  state.activePreviewPath = relPath;
  state.activeTestDraft = null;

  if (relPath === ERROR_LOG_PATH) {
    state.pendingJumpQid = "";
    state.artifactContext = "Viewing Topic Error Log";
    setArtifactPaneCollapsed(false);
    els.artifactEmpty.hidden = true;
    els.artifactFrame.hidden = true;
    if (els.studySheetView) els.studySheetView.hidden = true;
    if (els.errorLogView) els.errorLogView.hidden = false;
    if (els.artifactPrintBtn) els.artifactPrintBtn.hidden = false;
    els.artifactExpandBtn.hidden = false;
    els.artifactReloadBtn.hidden = false;
    syncUploadPreviewActions();
    renderArtifacts();
    syncActivePreviewTabClasses(relPath);
    if (!skipHash) syncUrlHash({ replace: true });
    void loadTopicMistakes(state.activeTopicId, { force: Boolean(cacheBust) });
    return true;
  }

  if (relPath === STUDY_SHEET_PATH) {
    state.pendingJumpQid = "";
    state.artifactContext = "Viewing Cornell Study Sheet";
    setArtifactPaneCollapsed(false);
    els.artifactEmpty.hidden = true;
    els.artifactFrame.hidden = true;
    if (els.errorLogView) els.errorLogView.hidden = true;
    if (els.studySheetView) els.studySheetView.hidden = false;
    if (els.artifactPrintBtn) els.artifactPrintBtn.hidden = false;
    els.artifactExpandBtn.hidden = false;
    els.artifactReloadBtn.hidden = true;
    syncUploadPreviewActions();
    renderArtifacts();
    renderStudySheetView();
    syncActivePreviewTabClasses(relPath);
    if (!skipHash) syncUrlHash({ replace: true });
    if (Number(state.mistakesSummary?.open_count || 0) > 0 && state.mistakes.length === 0) {
      void loadTopicMistakes(state.activeTopicId);
    }
    return true;
  }

  state.artifactContext = relPath.startsWith("uploads/") ? `Viewing uploaded file: ${relPath}` : "";
  const isEmbedImage = relPath.startsWith("uploads/") && isImageFilename(relPath);
  const url = previewUrl(relPath, cacheBust, { embed: isEmbedImage });
  if (!url) return false;
  setArtifactPaneCollapsed(false);
  els.artifactEmpty.hidden = true;
  if (els.errorLogView) els.errorLogView.hidden = true;
  if (els.studySheetView) els.studySheetView.hidden = true;
  els.artifactFrame.hidden = false;
  loadArtifactFrameUrl(url);
  if (els.artifactPrintBtn) {
    const isHtmlArtifact = relPath.startsWith("artifacts/") && relPath.toLowerCase().endsWith(".html");
    els.artifactPrintBtn.hidden = !isHtmlArtifact;
  }
  syncUploadPreviewActions();
  els.artifactExpandBtn.hidden = false;
  els.artifactReloadBtn.hidden = false;
  // Sync upload tab presence whenever switching to or away from an upload preview
  const existingUploadTab = els.artifactTabs.querySelector(".artifact-upload-tab");
  if (relPath.startsWith("uploads/")) {
    const fname = relPath.slice("uploads/".length);
    if (!existingUploadTab || existingUploadTab.dataset.artifactPath !== relPath) {
      existingUploadTab?.remove();
      els.artifactTabs.querySelector(".artifact-tabs-empty-label")?.remove();
      const upTab = document.createElement("button");
      upTab.type = "button";
      upTab.className = "artifact-tab active artifact-upload-tab";
      upTab.dataset.artifactPath = relPath;
      const upName = document.createElement("span");
      upName.textContent = fname;
      upTab.append(tbIcon("upload", "sm"), upName);
      upTab.title = `Uploaded file: ${fname}`;
      upTab.addEventListener("click", () => { openPreview(relPath, fname); });
      els.artifactTabs.prepend(upTab);
    }
  } else if (existingUploadTab) {
    existingUploadTab.remove();
  }
  syncActivePreviewTabClasses(relPath);
  if (!skipHash) syncUrlHash({ replace: true });
  return true;
}

export async function deleteArtifactOrTest(art) {
  if (!state.activeTopicId || !art || !art.slug) return;
  const isTest = art.kind === "practice-test";
  const ok = await confirmDialog({
    title: isTest ? "Delete practice test?" : "Delete study artifact?",
    message: `Permanently delete "${art.title || art.slug}" from this topic? This cannot be undone.`,
    confirmLabel: "Delete",
    cancelLabel: "Cancel",
    danger: true,
  });
  if (!ok) return;
  const endpoint = `/api/topics/${state.activeTopicId}/artifacts/${encodeURIComponent(art.slug)}`;
  try {
    const res = await api(endpoint, { method: "DELETE" });
    if (isTest) {
      clearSavedTestDraft(state.activeTopicId, art.slug);
    }
    state.artifacts = res.artifacts || state.artifacts.filter((a) => a.path !== art.path);
    if (res.mistakes_summary) {
      state.mistakesSummary = res.mistakes_summary;
    }
    if (state.activePreviewPath === art.path) {
      state.activePreviewPath = "";
      state.artifactContext = "";
      state.activeTestDraft = null;
      syncUrlHash({ replace: true });
    }
    renderArtifacts();
    if (state.activePreviewPath === ERROR_LOG_PATH) {
      void loadTopicMistakes(state.activeTopicId, { force: true });
    }
    showToast(`Deleted "${art.title || art.slug}"`, { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Failed to delete item.", { tone: "danger" });
  }
}

export function renderTestMasteryStrip(practiceTests) {
  const container = els.sidebarTestMastery;
  if (!container) return;
  container.replaceChildren();

  const graded = (practiceTests || [])
    .filter((a) => a.test_meta?.status === "graded" && a.test_meta?.percent !== null && a.test_meta?.percent !== undefined)
    .sort((a, b) => {
      const na = Number(a.test_meta?.test_number || 0);
      const nb = Number(b.test_meta?.test_number || 0);
      if (na !== nb) return na - nb;
      return Number(a.updated_at || 0) - Number(b.updated_at || 0);
    });

  if (graded.length === 0) {
    container.hidden = true;
    return;
  }

  const scores = graded.map((a) => Math.max(0, Math.min(100, Number(a.test_meta.percent || 0))));
  const avg = Math.round(scores.reduce((acc, v) => acc + v, 0) / scores.length);
  const latest = scores[scores.length - 1];
  const prev = scores.length >= 2 ? scores[scores.length - 2] : null;
  const delta = prev !== null ? latest - prev : null;

  const topRow = document.createElement("div");
  topRow.className = "mastery-top-row";
  const avgSpan = document.createElement("span");
  avgSpan.className = "mastery-avg num";
  avgSpan.textContent = scores.length === 1 ? `Score ${latest}%` : `Avg ${avg}% · ${scores.length} graded`;
  topRow.append(avgSpan);

  if (delta !== null) {
    const deltaSpan = document.createElement("span");
    deltaSpan.className = `mastery-delta num ${delta > 0 ? "up" : delta < 0 ? "down" : "flat"}`;
    deltaSpan.textContent = delta > 0 ? `+${delta}%` : `${delta}%`;
    deltaSpan.title = `Change vs previous test (${scores.map((s) => `${s}%`).join(" → ")})`;
    topRow.append(deltaSpan);
  }
  container.append(topRow);

  const svgNS = "http://www.w3.org/2000/svg";
  const W = 180;
  const H = 40;
  const padX = 10;
  const padY = 6;
  const plotW = W - padX * 2;
  const plotH = H - padY * 2;
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("class", "mastery-sparkline");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `Practice test score trend: ${scores.map((s) => `${s}%`).join(", ")}`);

  const refY = padY + (1 - 0.8) * plotH;
  const refLine = document.createElementNS(svgNS, "line");
  refLine.setAttribute("x1", String(padX));
  refLine.setAttribute("x2", String(W - padX));
  refLine.setAttribute("y1", refY.toFixed(1));
  refLine.setAttribute("y2", refY.toFixed(1));
  refLine.setAttribute("stroke", "var(--border)");
  refLine.setAttribute("stroke-dasharray", "3 3");
  refLine.setAttribute("stroke-width", "1");
  svg.append(refLine);

  const pts = graded.map((art, i) => {
    const x = graded.length === 1
      ? W / 2
      : padX + (i / (graded.length - 1)) * plotW;
    const y = padY + (1 - scores[i] / 100) * plotH;
    return { x, y, score: scores[i], art };
  });

  if (pts.length >= 2) {
    const areaPoints = [
      `${pts[0].x.toFixed(1)},${(H - padY).toFixed(1)}`,
      ...pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`),
      `${pts[pts.length - 1].x.toFixed(1)},${(H - padY).toFixed(1)}`,
    ].join(" ");
    const area = document.createElementNS(svgNS, "polygon");
    area.setAttribute("points", areaPoints);
    area.setAttribute("fill", "var(--accent)");
    area.setAttribute("fill-opacity", "0.13");
    svg.append(area);

    const line = document.createElementNS(svgNS, "polyline");
    line.setAttribute("points", pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" "));
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", "var(--accent)");
    line.setAttribute("stroke-width", "2");
    line.setAttribute("stroke-linecap", "round");
    line.setAttribute("stroke-linejoin", "round");
    svg.append(line);
  }

  const isTouchOrMobile = Boolean(
    window.matchMedia?.("(pointer: coarse)")?.matches || window.innerWidth <= 960,
  );
  for (const pt of pts) {
    const color = pt.score >= 80 ? "var(--ok)" : pt.score >= 60 ? "var(--warm)" : "var(--danger)";
    const circle = document.createElementNS(svgNS, "circle");
    circle.setAttribute("cx", pt.x.toFixed(1));
    circle.setAttribute("cy", pt.y.toFixed(1));
    circle.setAttribute("r", pts.length === 1 ? "4.5" : "3.6");
    circle.setAttribute("fill", color);
    circle.setAttribute("stroke", "var(--surface)");
    circle.setAttribute("stroke-width", "1.4");
    circle.setAttribute("class", "mastery-spark-dot");
    const titleEl = document.createElementNS(svgNS, "title");
    titleEl.textContent = `${pt.art.title}: ${pt.score}%`;
    circle.append(titleEl);
    if (!isTouchOrMobile) {
      circle.setAttribute("tabindex", "0");
      circle.setAttribute("role", "button");
      circle.setAttribute("aria-label", `Open ${pt.art.title} (${pt.score}%)`);
      const openThis = async () => {
        const opened = await openPreview(pt.art.path, pt.art.title, pt.art.updated_at);
        if (opened) {
          setDrawerOpen(false);
          setMobileView("artifact");
        }
      };
      circle.addEventListener("click", openThis);
      circle.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          openThis();
        }
      });
    }
    svg.append(circle);
  }
  container.append(svg);

  const weakCounts = new Map();
  const weakLabels = new Map();
  if (state.mistakesSummary && state.mistakesSummary.open_tag_counts && typeof state.mistakesSummary.open_tag_counts === "object") {
    for (const [rawTag, rawCount] of Object.entries(state.mistakesSummary.open_tag_counts)) {
      const label = String(rawTag || "").trim();
      const count = Math.max(0, Number(rawCount || 0));
      if (!label || count <= 0) continue;
      const key = label.toLowerCase();
      if (!weakLabels.has(key)) weakLabels.set(key, label);
      weakCounts.set(key, (weakCounts.get(key) || 0) + count);
    }
  } else if (!state.mistakesSummary) {
    for (const art of graded) {
      const tm = art.test_meta || {};
      const mTags = tm.missed_tags && typeof tm.missed_tags === "object" ? tm.missed_tags : {};
      const seenInTest = new Set();
      for (const [rawTag, rawCount] of Object.entries(mTags)) {
        const label = String(rawTag || "").trim();
        if (!label) continue;
        const key = label.toLowerCase();
        if (!weakLabels.has(key)) weakLabels.set(key, label);
        weakCounts.set(key, (weakCounts.get(key) || 0) + Math.max(1, Number(rawCount || 1)));
        seenInTest.add(key);
      }
      for (const rawFocus of Array.isArray(tm.focus_areas) ? tm.focus_areas : []) {
        const label = String(rawFocus || "").trim();
        if (!label) continue;
        const key = label.toLowerCase();
        if (seenInTest.has(key)) continue;
        if (!weakLabels.has(key)) weakLabels.set(key, label);
        weakCounts.set(key, (weakCounts.get(key) || 0) + 1);
      }
    }
  }

  const topWeak = [...weakCounts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, 5);

  if (topWeak.length > 0) {
    const weakWrap = document.createElement("div");
    weakWrap.className = "mastery-weak-wrap";
    const weakLbl = document.createElement("span");
    weakLbl.className = "mastery-weak-label";
    weakLbl.textContent = "New test · weak areas";
    const chips = document.createElement("div");
    chips.className = "mastery-weak-chips";
    for (const [key, count] of topWeak) {
      const label = weakLabels.get(key) || key;
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "weak-concept-chip";
      chip.title = `Generate a new AI practice test targeting "${label}"`;
      const txt = document.createElement("span");
      txt.className = "weak-chip-text";
      txt.textContent = label;
      chip.append(txt);
      if (count > 1) {
        const cnt = document.createElement("span");
        cnt.className = "weak-chip-count num";
        cnt.textContent = `${count}x`;
        chip.append(cnt);
      }
      chip.addEventListener("click", () => {
        setDrawerOpen(false);
        artifactsHandlers.onOpenPracticeTestDialog(`Target missed concept: ${label}`);
      });
      chips.append(chip);
    }
    weakWrap.append(weakLbl, chips);
    container.append(weakWrap);
  }

  container.hidden = false;
}

function renderSidebarReviewSection(practiceTests) {
  const section = els.sidebarReviewSection;
  const list = els.sidebarReviewList;
  if (!section || !list) return;
  list.replaceChildren();

  const graded = (practiceTests || []).filter(
    (a) => a.test_meta?.status === "graded",
  );
  const fallbackMissed = graded.reduce(
    (sum, a) => sum + Math.max(0, Number(a.test_meta?.missed_count || 0)),
    0,
  );
  const openMistakes = state.mistakesSummary
    ? Number(state.mistakesSummary.open_count || 0)
    : fallbackMissed;
  const totalMistakes = state.mistakesSummary
    ? Number(state.mistakesSummary.total || 0)
    : fallbackMissed;
  const pinnedCount = getPinnedTurns().length;
  const openRulesCount = getOpenMistakeRules().length;

  const showErrorLog = graded.length > 0 || totalMistakes > 0 || state.activePreviewPath === ERROR_LOG_PATH;
  const showStudySheet = pinnedCount > 0 || openRulesCount > 0 || graded.length > 0 || state.activePreviewPath === STUDY_SHEET_PATH;

  if (!state.activeTopicId || (!showErrorLog && !showStudySheet)) {
    section.hidden = true;
    return;
  }

  if (showErrorLog) {
    const errorLogBtn = document.createElement("button");
    errorLogBtn.type = "button";
    errorLogBtn.className = "error-log-trigger review-trigger"
      + (state.activePreviewPath === ERROR_LOG_PATH ? " active" : "");
    errorLogBtn.dataset.reviewPath = ERROR_LOG_PATH;
    const errLbl = document.createElement("span");
    errLbl.textContent = "Error Log";
    const errBadge = document.createElement("span");
    if (openMistakes > 0) {
      errBadge.className = "tb-badge tb-badge-warm num";
      errBadge.textContent = `${openMistakes} open`;
    } else if (totalMistakes > 0) {
      errBadge.className = "tb-badge tb-badge-ok";
      errBadge.textContent = "All cleared";
    } else {
      errBadge.className = "tb-badge num";
      errBadge.textContent = "0 open";
    }
    errorLogBtn.append(errLbl, errBadge);
    errorLogBtn.addEventListener("click", async () => {
      const opened = await openPreview(ERROR_LOG_PATH, "Error Log", Date.now());
      if (opened) {
        setDrawerOpen(false);
        setMobileView("artifact");
      }
    });
    list.append(errorLogBtn);
  }

  if (showStudySheet) {
    const sheetBtn = document.createElement("button");
    sheetBtn.type = "button";
    sheetBtn.className = "study-sheet-trigger review-trigger"
      + (state.activePreviewPath === STUDY_SHEET_PATH ? " active" : "");
    sheetBtn.dataset.reviewPath = STUDY_SHEET_PATH;
    const sheetLbl = document.createElement("span");
    sheetLbl.textContent = "Study Sheet";
    const sheetBadge = document.createElement("span");
    if (pinnedCount > 0) {
      sheetBadge.className = "tb-badge tb-badge-warm num";
      sheetBadge.textContent = `${pinnedCount} pinned`;
    } else if (openRulesCount > 0) {
      sheetBadge.className = "tb-badge tb-badge-warm num";
      sheetBadge.textContent = `${openRulesCount} rule${openRulesCount === 1 ? "" : "s"}`;
    } else {
      sheetBadge.className = "tb-badge num";
      sheetBadge.textContent = "0 pinned";
    }
    sheetBtn.append(sheetLbl, sheetBadge);
    sheetBtn.addEventListener("click", async () => {
      const opened = await openPreview(STUDY_SHEET_PATH, "Study Sheet");
      if (opened) {
        setDrawerOpen(false);
        setMobileView("artifact");
      }
    });
    list.append(sheetBtn);
  }

  section.hidden = false;
}

export function renderArtifacts() {
  preserveViewportState(els.sidebar, () => {
    els.artifactTabs.replaceChildren();
    els.sidebarActiveTopicGroup.hidden = !state.activeTopicId;
    if (els.artifactCreateChips) {
      els.artifactCreateChips.hidden = !state.activeTopicId;
    }
    els.sidebarTestList.replaceChildren();
    els.sidebarArtifactList.replaceChildren();
    const practiceTests = state.artifacts.filter((a) => a.kind === "practice-test");
    const otherArtifacts = state.artifacts.filter((a) => a.kind !== "practice-test");
    const pinnedCount = getPinnedTurns().length;
    const openRulesCount = getOpenMistakeRules().length;
    const totalMistakes = Number(state.mistakesSummary?.total || 0);
    const openMistakes = Number(state.mistakesSummary?.open_count || 0);
    const showErrorLogTab = totalMistakes > 0 || state.activePreviewPath === ERROR_LOG_PATH;
    const showStudySheetTab = pinnedCount > 0 || openRulesCount > 0 || state.activePreviewPath === STUDY_SHEET_PATH;
    const nativeCount = (showErrorLogTab ? 1 : 0) + (showStudySheetTab ? 1 : 0);
    setCountBadge(els.mobileArtifactCount, state.artifacts.length + nativeCount);
    renderSidebarReviewSection(practiceTests);
    renderTestMasteryStrip(practiceTests);

    if (practiceTests.length === 0) {
      const emptyLi = document.createElement("li");
      emptyLi.className = "sidebar-empty-hint";
      emptyLi.textContent = "None yet";
      els.sidebarTestList.append(emptyLi);
    }

    for (const art of practiceTests) {
      const li = document.createElement("li");
      li.className = "artifact-sidebar-row";
      const sideBtn = document.createElement("button");
      sideBtn.type = "button";
      sideBtn.className = "artifact-sidebar-item test-sidebar-item" + (state.activePreviewPath === art.path ? " active" : "");
      sideBtn.dataset.artifactPath = art.path;
      sideBtn.title = art.summary || art.title;

      const row = document.createElement("span");
      row.className = "test-sidebar-row";
      const titleCol = document.createElement("span");
      titleCol.className = "test-sidebar-title-col";
      const titleSpan = document.createElement("span");
      titleSpan.className = "test-sidebar-title";
      titleSpan.textContent = compactPracticeTestLabel(art, { forTab: false });
      titleCol.append(titleSpan);

      const tm = art.test_meta || {};
      if (tm.status === "graded" && tm.missed_count !== null && tm.missed_count !== undefined) {
        const subSpan = document.createElement("span");
        subSpan.className = "test-sidebar-sub num";
        const qCount = Number(tm.question_count || 0);
        subSpan.textContent = qCount > 0
          ? `${tm.missed_count} missed · ${qCount} Qs`
          : `${tm.missed_count} missed`;
        titleCol.append(subSpan);
      }
      row.append(titleCol);

      const pill = document.createElement("span");
      pill.className = "test-status-pill";
      if (tm.status === "graded" && tm.percent !== null && tm.percent !== undefined) {
        pill.textContent = `${tm.percent}%`;
        pill.classList.add(tm.percent >= 80 ? "correct" : tm.percent >= 60 ? "partial" : "incorrect");
      } else if (tm.status === "grading") {
        pill.textContent = "Grading…";
        pill.classList.add("ready");
      } else if (tm.status === "grading_failed") {
        pill.textContent = "Retry";
        pill.classList.add("partial");
      } else {
        pill.textContent = "Ready";
        pill.classList.add("ready");
      }
      row.append(pill);
      sideBtn.append(row);

      sideBtn.addEventListener("click", async () => {
        const opened = await openPreview(art.path, art.title, art.updated_at);
        if (opened) {
          setDrawerOpen(false);
          setMobileView("artifact");
        }
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger artifact-del-btn";
      delBtn.title = "Delete practice test";
      delBtn.setAttribute("aria-label", `Delete ${art.title}`);
      delBtn.append(tbIcon("close"));
      delBtn.addEventListener("click", () => deleteArtifactOrTest(art));

      li.append(sideBtn, delBtn);
      els.sidebarTestList.append(li);
    }

    if (otherArtifacts.length === 0) {
      const emptyLi = document.createElement("li");
      emptyLi.className = "sidebar-empty-hint";
      emptyLi.textContent = "None yet";
      els.sidebarArtifactList.append(emptyLi);
    }

    if (showErrorLogTab) {
      const errTab = document.createElement("button");
      errTab.type = "button";
      errTab.className = "artifact-tab" + (state.activePreviewPath === ERROR_LOG_PATH ? " active" : "");
      errTab.dataset.artifactPath = ERROR_LOG_PATH;
      const errTabText = document.createElement("span");
      errTabText.textContent = "Error Log";
      const errTabCount = document.createElement("span");
      errTabCount.className = openMistakes > 0
        ? "tb-badge tb-badge-warm num artifact-tab-badge"
        : "tb-badge tb-badge-ok num artifact-tab-badge";
      errTabCount.textContent = String(openMistakes);
      errTab.append(errTabText, errTabCount);
      errTab.title = `Topic Error Log (${openMistakes} open)`;
      errTab.addEventListener("click", () => { openPreview(ERROR_LOG_PATH, "Error Log"); });
      els.artifactTabs.append(errTab);
    }

    if (showStudySheetTab) {
      const sheetTab = document.createElement("button");
      sheetTab.type = "button";
      sheetTab.className = "artifact-tab" + (state.activePreviewPath === STUDY_SHEET_PATH ? " active" : "");
      sheetTab.dataset.artifactPath = STUDY_SHEET_PATH;
      const sheetText = document.createElement("span");
      sheetText.textContent = "Study Sheet";
      const sheetCount = document.createElement("span");
      sheetCount.className = "tb-badge tb-badge-warm num artifact-tab-badge";
      sheetCount.textContent = String(pinnedCount + openRulesCount);
      sheetTab.append(tbIcon("pin", "sm"), sheetText, sheetCount);
      sheetTab.title = `Cornell Study Sheet (${pinnedCount} pinned, ${openRulesCount} open rule${openRulesCount === 1 ? "" : "s"})`;
      sheetTab.addEventListener("click", () => { openPreview(STUDY_SHEET_PATH, "Study Sheet"); });
      els.artifactTabs.append(sheetTab);
    }

    if (state.activePreviewPath && state.activePreviewPath.startsWith("uploads/")) {
      const fname = state.activePreviewPath.slice("uploads/".length);
      const upTab = document.createElement("button");
      upTab.type = "button";
      upTab.className = "artifact-tab active artifact-upload-tab";
      upTab.dataset.artifactPath = state.activePreviewPath;
      const upName = document.createElement("span");
      upName.textContent = fname;
      upTab.append(tbIcon("upload", "sm"), upName);
      upTab.title = `Uploaded file: ${fname}`;
      upTab.addEventListener("click", () => { openPreview(state.activePreviewPath, fname); });
      els.artifactTabs.append(upTab);
    }

    for (const art of state.artifacts) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "artifact-tab" + (state.activePreviewPath === art.path ? " active" : "");
      btn.dataset.artifactPath = art.path;
      btn.textContent = art.kind === "practice-test"
        ? compactPracticeTestLabel(art, { forTab: true })
        : art.title;
      btn.title = art.summary ? `${art.title} — ${art.summary}` : art.title;
      btn.addEventListener("click", () => { openPreview(art.path, art.title, art.updated_at); });
      els.artifactTabs.append(btn);
    }

    if (els.artifactTabs.childNodes.length === 0) {
      const emptyLbl = document.createElement("span");
      emptyLbl.className = "artifact-tabs-empty-label";
      emptyLbl.textContent = "Study Tools";
      els.artifactTabs.append(emptyLbl);
    } else {
      const activeTab = els.artifactTabs.querySelector(".artifact-tab.active");
      if (activeTab) {
        scrollIntoViewSafe(activeTab, { block: "nearest", inline: "nearest", behavior: "instant" });
      }
    }

    for (const art of otherArtifacts) {
      const li = document.createElement("li");
      li.className = "artifact-sidebar-row";
      const sideBtn = document.createElement("button");
      sideBtn.type = "button";
      sideBtn.className = "artifact-sidebar-item" + (state.activePreviewPath === art.path ? " active" : "");
      sideBtn.dataset.artifactPath = art.path;
      sideBtn.textContent = art.title;
      sideBtn.title = art.summary || art.title;
      if (art.kind) {
        const kindSpan = document.createElement("span");
        kindSpan.className = "artifact-sidebar-kind";
        kindSpan.textContent = art.kind;
        sideBtn.append(kindSpan);
      }
      sideBtn.addEventListener("click", async () => {
        const opened = await openPreview(art.path, art.title, art.updated_at);
        if (opened) {
          setDrawerOpen(false);
          setMobileView("artifact");
        }
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger artifact-del-btn";
      delBtn.title = "Delete artifact";
      delBtn.setAttribute("aria-label", `Delete ${art.title}`);
      delBtn.append(tbIcon("close"));
      delBtn.addEventListener("click", () => deleteArtifactOrTest(art));

      li.append(sideBtn, delBtn);
      els.sidebarArtifactList.append(li);
    }
  });

  if (state.artifacts.length > 0 && !state.activePreviewPath) {
    openPreview(state.artifacts[0].path, state.artifacts[0].title, state.artifacts[0].updated_at, { force: true });
  } else if (!state.activePreviewPath) {
    els.artifactFrame.hidden = true;
    if (els.errorLogView) els.errorLogView.hidden = true;
    if (els.studySheetView) els.studySheetView.hidden = true;
    els.artifactEmpty.hidden = false;
    if (els.artifactPrintBtn) els.artifactPrintBtn.hidden = true;
    els.artifactExpandBtn.hidden = true;
    els.artifactReloadBtn.hidden = true;
    syncUploadPreviewActions();
    setArtifactExpanded(false);
    setArtifactPaneCollapsed(true);
  } else if (state.activePreviewPath === STUDY_SHEET_PATH) {
    renderStudySheetView();
  } else if (state.activePreviewPath === ERROR_LOG_PATH && state.mistakesNeedsRefresh) {
    state.mistakesNeedsRefresh = false;
    void loadTopicMistakes(state.activeTopicId, { force: true });
  }
  syncArtifactMobileHeader();
  if (els.artifactPickerDialog?.open) {
    renderArtifactPickerDialog();
  }
}
