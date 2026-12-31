/* Wake Hub Feedback & Issue Triage Controller */

import {
  announce,
  apiFetch,
  closeDialog,
  copyPromptText,
  createAccentStore,
  createBannerController,
  createPortalSignIn,
  disableAutofill,
  openDialog,
  purgePortalCachesOnSignOut,
  scrollIntoViewSafe,
  setCountPill,
  showToast,
  tbIcon,
  wirePortalDialogs,
  wireToggleAllControl,
} from "./portal_common.js";
import {
  clearPendingShares,
  combineSharedText,
  deletePendingShare,
  inferAppKeyFromShared,
  listPendingShares,
  loadPendingShare,
} from "./share_target.js";

const APP_ACCENT_VARS = /** @type {const} */ (["--app-accent-light", "--app-accent-dark"]);

const MAX_ATTACHMENTS = 4;
const MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024;
const MAX_IMAGE_DIMENSION = 1600;
const PASSTHROUGH_IMAGE_BYTES = 450 * 1024;
const PASSTHROUGH_MIMES = new Set(["image/png", "image/jpeg", "image/webp"]);
const IMAGE_EXT_RE = /\.(png|jpe?g|webp|gif|heic|heif|bmp|avif)$/i;

const SPECIAL_APP_NAMES = {
  suite: "Suite / General",
  "wake-hub": "Wake Hub",
};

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

const TRIGGER_LABELS = {
  manual: "Manual",
  user_request: "User Request",
  agent_observation: "Agent Observation",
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
  pendingDelete: /** @type {{ kind: "item", itemId: string } | { kind: "attachment", itemId: string, attachmentId: string } | null} */ (null),
  pendingAttachments: /** @type {Array<{ localId: string, filename: string, contentType: string, sizeBytes: number, dataBase64: string, previewUrl: string }>} */ ([]),
  submittingIssue: false,
  localAttachmentSeq: 0,
  incomingShareId: "",
  incomingShareError: "",
};

let _drainingShares = false;

const els = {
  announcer: document.getElementById("live-announcer"),
  signinView: document.getElementById("signin-view"),
  signinTitle: document.getElementById("signin-title"),
  signinShareNote: document.getElementById("signin-share-note"),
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
  addIssueBtn: /** @type {HTMLButtonElement | null} */ (document.getElementById("add-issue-btn")),
  filterForm: /** @type {HTMLFormElement | null} */ (document.getElementById("filter-form")),
  filterApp: /** @type {HTMLSelectElement | null} */ (document.getElementById("filter-app")),
  filterCategory: /** @type {HTMLSelectElement | null} */ (document.getElementById("filter-category")),
  filterTrigger: /** @type {HTMLSelectElement | null} */ (document.getElementById("filter-trigger")),
  groupBy: /** @type {HTMLSelectElement | null} */ (document.getElementById("group-by")),
  filterQuery: /** @type {HTMLInputElement | null} */ (document.getElementById("filter-query")),
  listContainer: document.getElementById("feedback-list-container"),
  empty: document.getElementById("feedback-empty"),
  emptyMsg: document.getElementById("feedback-empty-msg"),
  addIssueDialog: /** @type {HTMLDialogElement | null} */ (document.getElementById("add-issue-dialog")),
  addIssueForm: /** @type {HTMLFormElement | null} */ (document.getElementById("add-issue-form")),
  addIssueClose: /** @type {HTMLButtonElement | null} */ (document.getElementById("add-issue-close")),
  addIssueCancel: /** @type {HTMLButtonElement | null} */ (document.getElementById("add-issue-cancel")),
  addIssueSubmit: /** @type {HTMLButtonElement | null} */ (document.getElementById("add-issue-submit")),
  addIssueError: document.getElementById("add-issue-error"),
  issueApp: /** @type {HTMLSelectElement | null} */ (document.getElementById("issue-app")),
  issueCategory: /** @type {HTMLSelectElement | null} */ (document.getElementById("issue-category")),
  issueSeverity: /** @type {HTMLSelectElement | null} */ (document.getElementById("issue-severity")),
  issueDetail: /** @type {HTMLTextAreaElement | null} */ (document.getElementById("issue-detail")),
  issueTitle: /** @type {HTMLInputElement | null} */ (document.getElementById("issue-title")),
  issueDropzone: document.getElementById("issue-dropzone"),
  issueDropzoneLabel: document.getElementById("issue-dropzone-label"),
  issuePickFilesBtn: /** @type {HTMLButtonElement | null} */ (document.getElementById("issue-pick-files-btn")),
  issueFiles: /** @type {HTMLInputElement | null} */ (document.getElementById("issue-files")),
  issueAttachmentsPreview: document.getElementById("issue-attachments-preview"),
  lightboxDialog: /** @type {HTMLDialogElement | null} */ (document.getElementById("lightbox-dialog")),
  lightboxTitle: document.getElementById("lightbox-title"),
  lightboxDownload: /** @type {HTMLAnchorElement | null} */ (document.getElementById("lightbox-download")),
  lightboxImg: /** @type {HTMLImageElement | null} */ (document.getElementById("lightbox-img")),
  deleteDialog: /** @type {HTMLDialogElement | null} */ (document.getElementById("delete-feedback-dialog")),
  deleteTitle: document.getElementById("delete-feedback-title"),
  deleteMessage: document.getElementById("delete-feedback-message"),
  deleteConfirmBtn: /** @type {HTMLButtonElement | null} */ (document.getElementById("delete-feedback-confirm")),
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
  if (name === "signin") {
    void updateSigninShareNote();
  }
}

function captureShareQueryParams() {
  try {
    const url = new URL(window.location.href);
    const shareId = (url.searchParams.get("share_id") || "").trim();
    const shareErr = (url.searchParams.get("share_error") || "").trim();
    if (shareId) state.incomingShareId = shareId;
    if (shareErr) state.incomingShareError = shareErr;
    if (url.searchParams.has("share_id") || url.searchParams.has("share_error")) {
      url.searchParams.delete("share_id");
      url.searchParams.delete("share_error");
      window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
    }
  } catch {
    // ignore URL parse issues
  }
}

async function updateSigninShareNote() {
  const noteEl = els.signinShareNote;
  if (!noteEl) return;
  const pending = await listPendingShares();
  if (!pending.length) {
    noteEl.hidden = true;
    noteEl.textContent = "";
    return;
  }
  const totalImages = pending.reduce((sum, item) => sum + Number(item.file_count || 0), 0);
  if (totalImages > 0) {
    noteEl.textContent =
      totalImages === 1
        ? "1 shared screenshot waiting — sign in to attach it."
        : `${totalImages} shared screenshots waiting — sign in to attach them.`;
  } else {
    noteEl.textContent = "Shared feedback note waiting — sign in to continue.";
  }
  noteEl.hidden = false;
}

function appDisplayName(appKey) {
  return (
    state.appNames[appKey] ||
    accents.map[appKey]?.name ||
    SPECIAL_APP_NAMES[appKey] ||
    appKey.charAt(0).toUpperCase() + appKey.slice(1)
  );
}

function formatShortDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${Math.max(0, Math.round(n))} B`;
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function attachmentUrl(itemId, attachmentId) {
  return `/api/admin/feedback/${encodeURIComponent(itemId)}/attachments/${encodeURIComponent(attachmentId)}`;
}

function isImageFile(file) {
  if (!file) return false;
  const mime = String(file.type || "").toLowerCase();
  if (mime === "image/svg+xml") return false;
  if (mime.startsWith("image/")) return true;
  return IMAGE_EXT_RE.test(String(file.name || ""));
}

function replaceExtension(filename, newExt) {
  const base = String(filename || "screenshot")
    .replace(/\.[^.]+$/, "")
    .trim();
  return `${base || "screenshot"}.${newExt}`;
}

function extForMime(mime) {
  if (mime === "image/jpeg") return "jpg";
  if (mime === "image/webp") return "webp";
  if (mime === "image/gif") return "gif";
  return "png";
}

function blobToBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      const idx = result.indexOf(",");
      resolve(idx >= 0 ? result.slice(idx + 1) : result);
    };
    reader.onerror = () => reject(new Error("Could not read image file."));
    reader.readAsDataURL(blob);
  });
}

function canvasToBlob(canvas, mime, quality) {
  return new Promise((resolve) => {
    canvas.toBlob((blob) => resolve(blob), mime, quality);
  });
}

async function decodeImageSource(file) {
  if (typeof createImageBitmap === "function") {
    try {
      const bitmap = await createImageBitmap(file);
      return {
        source: bitmap,
        width: bitmap.width,
        height: bitmap.height,
        close: () => bitmap.close(),
      };
    } catch {
      // Fall back to HTMLImageElement below
    }
  }
  const objUrl = URL.createObjectURL(file);
  try {
    const img = await new Promise((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error("Could not decode image."));
      el.src = objUrl;
    });
    return {
      source: img,
      width: img.naturalWidth || img.width,
      height: img.naturalHeight || img.height,
      close: () => URL.revokeObjectURL(objUrl),
    };
  } catch (err) {
    URL.revokeObjectURL(objUrl);
    throw err;
  }
}

async function prepareImageFile(file) {
  if (!isImageFile(file)) {
    throw new Error(`"${file?.name || "File"}" is not a supported image (use PNG, JPEG, WebP, or GIF).`);
  }
  const rawMime = String(file.type || "").toLowerCase();
  const rawName = file.name && file.name !== "image.png" ? file.name : `screenshot-${Date.now()}.${extForMime(rawMime || "image/png")}`;

  // Preserve animated/static GIFs directly when within size cap
  if (rawMime === "image/gif") {
    if (file.size > MAX_ATTACHMENT_BYTES) {
      throw new Error(`"${rawName}" exceeds the 5 MB image limit.`);
    }
    const dataBase64 = await blobToBase64(file);
    return {
      filename: replaceExtension(rawName, "gif"),
      contentType: "image/gif",
      sizeBytes: file.size,
      dataBase64,
      previewUrl: URL.createObjectURL(file),
    };
  }

  let finalBlob = /** @type {Blob} */ (file);
  let finalMime = PASSTHROUGH_MIMES.has(rawMime) ? rawMime : "";

  const decoded = await decodeImageSource(file).catch(() => null);
  if (decoded) {
    try {
      const { source, width, height } = decoded;
      const longest = Math.max(width, height);
      const shouldKeepOriginal =
        Boolean(finalMime) &&
        longest <= MAX_IMAGE_DIMENSION &&
        file.size <= PASSTHROUGH_IMAGE_BYTES;

      if (!shouldKeepOriginal && width > 0 && height > 0) {
        const scale = longest > MAX_IMAGE_DIMENSION ? MAX_IMAGE_DIMENSION / longest : 1;
        const targetW = Math.max(1, Math.round(width * scale));
        const targetH = Math.max(1, Math.round(height * scale));
        const canvas = document.createElement("canvas");
        canvas.width = targetW;
        canvas.height = targetH;
        const ctx = canvas.getContext("2d");
        if (ctx) {
          ctx.imageSmoothingEnabled = true;
          ctx.imageSmoothingQuality = "high";
          ctx.drawImage(source, 0, 0, targetW, targetH);

          let encoded = await canvasToBlob(canvas, "image/webp", 0.86);
          if (!encoded || (encoded.type === "image/png" && encoded.size > 700 * 1024)) {
            const jpeg = await canvasToBlob(canvas, "image/jpeg", 0.86);
            if (jpeg && (!encoded || jpeg.size < encoded.size)) {
              encoded = jpeg;
            }
          }
          if (encoded && PASSTHROUGH_MIMES.has(encoded.type)) {
            const canUseOrig =
              Boolean(finalMime) &&
              longest <= MAX_IMAGE_DIMENSION &&
              file.size <= MAX_ATTACHMENT_BYTES;
            if (!canUseOrig || encoded.size < file.size) {
              finalBlob = encoded;
              finalMime = encoded.type;
            }
          }
        }
      }
    } finally {
      decoded.close();
    }
  } else if (!finalMime) {
    throw new Error(`Could not read "${rawName}". Use PNG, JPEG, WebP, or GIF.`);
  }

  if (!finalMime) {
    finalMime = "image/png";
  }
  if (finalBlob.size > MAX_ATTACHMENT_BYTES) {
    throw new Error(`"${rawName}" is still larger than 5 MB after compression.`);
  }

  const dataBase64 = await blobToBase64(finalBlob);
  return {
    filename: replaceExtension(rawName, extForMime(finalMime)),
    contentType: finalMime,
    sizeBytes: finalBlob.size,
    dataBase64,
    previewUrl: URL.createObjectURL(finalBlob),
  };
}

function openLightbox(url, filename, sizeBytes) {
  if (!els.lightboxDialog || !els.lightboxImg) return;
  const label = sizeBytes ? `${filename} (${formatBytes(sizeBytes)})` : filename;
  if (els.lightboxTitle) els.lightboxTitle.textContent = label;
  els.lightboxImg.src = url;
  els.lightboxImg.alt = filename;
  if (els.lightboxDownload) {
    els.lightboxDownload.href = url;
    els.lightboxDownload.download = filename;
  }
  openDialog(els.lightboxDialog);
}

function formatItemAsPrompt(item) {
  const triggerLabel = TRIGGER_LABELS[item.trigger] || item.trigger;
  const lines = [
    `### [${appDisplayName(item.app_key)}] ${item.title}`,
    `- **App:** \`${item.app_key}\` | **Category:** ${CATEGORY_LABELS[item.category] || item.category} | **Severity:** ${item.severity} | **Trigger:** ${triggerLabel}${item.occurrences > 1 ? ` | **Occurrences:** ${item.occurrences}` : ""}`,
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
  const atts = Array.isArray(item.attachments) ? item.attachments : [];
  if (atts.length > 0) {
    const attDesc = atts.map((a) => `${a.filename} (${formatBytes(a.size_bytes)})`).join(", ");
    lines.push(`- **Screenshots:** ${attDesc} — download with \`./setup.sh feedback download ${item.id}\``);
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
        ...(item.attachments || []).map((a) => a.filename),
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

function getAppChoices(includeKey = "") {
  const appKeys = new Set([
    ...Object.keys(state.appNames),
    ...Object.keys(accents.map),
    ...state.items.map((i) => i.app_key),
  ]);
  if (includeKey) appKeys.add(includeKey);
  appKeys.delete("suite");
  appKeys.delete("wake-hub");
  const sortedApps = [...appKeys].sort((a, b) => appDisplayName(a).localeCompare(appDisplayName(b)));
  return [
    ["suite", SPECIAL_APP_NAMES.suite],
    ["wake-hub", SPECIAL_APP_NAMES["wake-hub"]],
    ...sortedApps.map((key) => [key, appDisplayName(key)]),
  ];
}

function populateIssueAppSelect(preferredKey = "") {
  if (!els.issueApp) return;
  const choices = getAppChoices(preferredKey);
  const validKeys = new Set(choices.map(([k]) => k));

  els.issueApp.textContent = "";
  for (const [value, label] of choices) {
    const opt = document.createElement("option");
    opt.value = value;
    opt.textContent = label;
    els.issueApp.append(opt);
  }

  els.issueApp.value = preferredKey && validKeys.has(preferredKey) ? preferredKey : "suite";
}

function showAddIssueError(msg) {
  if (!els.addIssueError) return;
  if (!msg) {
    els.addIssueError.hidden = true;
    els.addIssueError.textContent = "";
    return;
  }
  els.addIssueError.textContent = msg;
  els.addIssueError.hidden = false;
}

function clearPendingAttachments() {
  for (const att of state.pendingAttachments) {
    if (att.previewUrl) URL.revokeObjectURL(att.previewUrl);
  }
  state.pendingAttachments = [];
  if (els.issueFiles) els.issueFiles.value = "";
  renderPendingAttachments();
}

function renderPendingAttachments() {
  const container = els.issueAttachmentsPreview;
  if (!container) return;
  container.textContent = "";
  const count = state.pendingAttachments.length;
  container.hidden = count === 0;

  if (els.issueDropzoneLabel) {
    const remaining = MAX_ATTACHMENTS - count;
    els.issueDropzoneLabel.textContent =
      remaining <= 0
        ? `Maximum ${MAX_ATTACHMENTS} images attached`
        : count === 0
          ? `Drop, paste, or choose up to ${MAX_ATTACHMENTS} images`
          : `${count}/${MAX_ATTACHMENTS} attached — drop, paste, or add ${remaining} more`;
  }
  if (els.issuePickFilesBtn) {
    els.issuePickFilesBtn.disabled = count >= MAX_ATTACHMENTS;
  }

  for (const att of state.pendingAttachments) {
    const card = document.createElement("div");
    card.className = "fb-attachment-card";

    const thumbBtn = document.createElement("button");
    thumbBtn.type = "button";
    thumbBtn.className = "fb-attachment-thumb-btn";
    thumbBtn.setAttribute("aria-label", `Preview ${att.filename}`);
    thumbBtn.addEventListener("click", () => {
      openLightbox(att.previewUrl, att.filename, att.sizeBytes);
    });

    const img = document.createElement("img");
    img.className = "fb-attachment-thumb-img";
    img.src = att.previewUrl;
    img.alt = att.filename;
    thumbBtn.append(img);

    const meta = document.createElement("div");
    meta.className = "fb-attachment-meta";

    const info = document.createElement("div");
    info.className = "fb-attachment-info";
    const nameEl = document.createElement("span");
    nameEl.className = "fb-attachment-name";
    nameEl.textContent = att.filename;
    const sizeEl = document.createElement("span");
    sizeEl.className = "fb-attachment-size num";
    sizeEl.textContent = formatBytes(att.sizeBytes);
    info.append(nameEl, sizeEl);

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "btn-chip-close btn-icon-danger";
    removeBtn.setAttribute("aria-label", `Remove ${att.filename}`);
    removeBtn.append(tbIcon("close", "sm"));
    removeBtn.addEventListener("click", () => {
      URL.revokeObjectURL(att.previewUrl);
      state.pendingAttachments = state.pendingAttachments.filter((a) => a.localId !== att.localId);
      renderPendingAttachments();
      showAddIssueError("");
    });

    meta.append(info, removeBtn);
    card.append(thumbBtn, meta);
    container.append(card);
  }
}

async function addPendingFiles(fileList, { fromPaste = false, silent = false } = {}) {
  const files = [...(fileList || [])].filter(Boolean);
  if (files.length === 0) return 0;

  showAddIssueError("");
  const remaining = MAX_ATTACHMENTS - state.pendingAttachments.length;
  if (remaining <= 0) {
    showAddIssueError(`You can attach up to ${MAX_ATTACHMENTS} screenshots per issue.`);
    return 0;
  }

  const batch = files.slice(0, remaining);
  const errors = [];
  let added = 0;

  for (const file of batch) {
    try {
      const prepared = await prepareImageFile(file);
      state.localAttachmentSeq += 1;
      state.pendingAttachments.push({
        localId: `local_${state.localAttachmentSeq}`,
        ...prepared,
      });
      added += 1;
    } catch (err) {
      errors.push(err instanceof Error ? err.message : "Could not attach image.");
    }
  }

  if (files.length > remaining) {
    errors.push(`Only the first ${remaining} image${remaining === 1 ? "" : "s"} fit (max ${MAX_ATTACHMENTS}).`);
  }

  renderPendingAttachments();
  if (els.issueDetail) {
    els.issueDetail.setAttribute("aria-invalid", "false");
  }
  if (errors.length > 0) {
    showAddIssueError(errors.join(" "));
  } else if (added > 0 && !silent) {
    const msg = fromPaste
      ? "Screenshot pasted."
      : `Attached ${added} screenshot${added === 1 ? "" : "s"}.`;
    announce(msg, els.announcer);
    if (fromPaste) showToast(msg, { tone: "ok", durationMs: 2200 });
  }
  return added;
}

async function openAddIssueDialog(options = {}) {
  if (!els.addIssueDialog || !els.addIssueForm) return;
  const opts = options && !(options instanceof Event) ? options : {};
  const { appKey = "", detail = "", files = [], warning = "" } = opts;

  els.addIssueForm.reset();
  clearPendingAttachments();
  showAddIssueError("");
  if (els.issueDetail) els.issueDetail.setAttribute("aria-invalid", "false");
  populateIssueAppSelect(appKey || state.filters.app || "suite");
  if (els.issueCategory && state.filters.category) {
    els.issueCategory.value = state.filters.category;
  }
  if (els.issueDetail && detail) {
    els.issueDetail.value = detail;
  }
  openDialog(els.addIssueDialog, { initialFocus: els.issueDetail });
  if (files.length > 0) {
    await addPendingFiles(files, { silent: true });
  }
  if (warning) {
    const existingErr =
      els.addIssueError && !els.addIssueError.hidden ? els.addIssueError.textContent : "";
    showAddIssueError(existingErr ? `${existingErr} ${warning}` : warning);
  }
}

async function drainPendingShares() {
  if (_drainingShares || !state.session?.is_super_admin) return;
  _drainingShares = true;
  try {
    if (state.incomingShareError) {
      const code = state.incomingShareError;
      state.incomingShareError = "";
      const errMap = {
        sw_not_ready: "Wake Hub just updated — share the screenshot again.",
        too_large: "Shared image exceeded the 12 MB limit.",
        no_image: "No supported image was found in the shared item.",
        read_failed: "Could not read the shared screenshot — try sharing again.",
      };
      showToast(errMap[code] || "Could not receive the shared item.", { tone: "warm" });
    }

    const pendingMetas = await listPendingShares();
    const targetShareId = state.incomingShareId;
    state.incomingShareId = "";
    if (!pendingMetas.length && !targetShareId) return;

    const orderedIds = [];
    if (targetShareId) orderedIds.push(targetShareId);
    for (const meta of pendingMetas) {
      if (meta.share_id && !orderedIds.includes(meta.share_id)) {
        orderedIds.push(meta.share_id);
      }
    }

    const collectedFiles = [];
    const detailParts = [];
    let inferredApp = "";
    let skippedTooLarge = 0;
    let truncatedCount = 0;

    for (const shareId of orderedIds) {
      const share = await loadPendingShare(shareId);
      await deletePendingShare(shareId);
      if (!share) continue;

      if (Array.isArray(share.files) && share.files.length > 0) {
        collectedFiles.push(...share.files);
      }
      const combined = combineSharedText(share.title, share.text, share.url);
      if (combined && !detailParts.includes(combined)) {
        detailParts.push(combined);
      }
      if (!inferredApp) {
        inferredApp = inferAppKeyFromShared(share.url, share.text, state.session?.all_apps);
      }
      skippedTooLarge += Number(share.skipped_too_large || 0);
      truncatedCount += Number(share.truncated_count || 0);
    }

    const combinedDetail = detailParts.join("\n\n");
    if (!collectedFiles.length && !combinedDetail) {
      if (skippedTooLarge > 0) {
        showToast("Shared image exceeded the 12 MB limit.", { tone: "warm" });
      }
      return;
    }

    const warnings = [];
    if (skippedTooLarge > 0) {
      warnings.push(
        skippedTooLarge === 1
          ? "Skipped 1 image over 12 MB."
          : `Skipped ${skippedTooLarge} images over 12 MB.`,
      );
    }
    if (truncatedCount > 0) {
      warnings.push(`Only the first ${MAX_ATTACHMENTS} images fit per issue.`);
    }
    const warning = warnings.join(" ");

    let addedCount = 0;
    if (els.addIssueDialog?.open) {
      if (inferredApp && els.issueApp && els.issueApp.value === "suite") {
        els.issueApp.value = inferredApp;
      }
      if (combinedDetail && els.issueDetail) {
        const prev = els.issueDetail.value.trim();
        if (!prev) {
          els.issueDetail.value = combinedDetail;
        } else if (!prev.includes(combinedDetail)) {
          els.issueDetail.value = `${prev}\n\n${combinedDetail}`;
        }
      }
      if (collectedFiles.length > 0) {
        addedCount = await addPendingFiles(collectedFiles, { silent: true });
      }
      if (warning) {
        const existingErr =
          els.addIssueError && !els.addIssueError.hidden ? els.addIssueError.textContent : "";
        showAddIssueError(existingErr ? `${existingErr} ${warning}` : warning);
      }
    } else {
      await openAddIssueDialog({
        appKey: inferredApp,
        detail: combinedDetail,
        files: collectedFiles,
        warning,
      });
      addedCount = state.pendingAttachments.length;
    }

    if (addedCount > 0) {
      const msg =
        addedCount === 1
          ? "Shared screenshot attached."
          : `${addedCount} shared screenshots attached.`;
      showToast(msg, { tone: "ok" });
      announce(msg, els.announcer);
    } else if (combinedDetail) {
      showToast("Shared details ready in Add Issue.", { tone: "ok" });
      announce("Shared details ready in Add Issue.", els.announcer);
    }
  } finally {
    _drainingShares = false;
  }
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

function applyItemUpdate(updatedItem, counts) {
  if (updatedItem) {
    const idx = state.items.findIndex((x) => x.id === updatedItem.id);
    if (idx !== -1) state.items[idx] = updatedItem;
  }
  if (counts) {
    state.counts = counts;
  }
  updateCountsUI();
  populateAppFilter();
  renderList();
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
  applyItemUpdate(data.item, data.counts);
  return data.item;
}

async function uploadAttachmentsToItem(item, fileList) {
  const files = [...(fileList || [])].filter(Boolean);
  if (files.length === 0) return;

  const existingCount = (item.attachments || []).length;
  const remaining = MAX_ATTACHMENTS - existingCount;
  if (remaining <= 0) {
    banners.showError(`This issue already has the maximum of ${MAX_ATTACHMENTS} screenshots.`);
    return;
  }

  banners.clear();
  const prepared = [];
  try {
    for (const file of files.slice(0, remaining)) {
      const img = await prepareImageFile(file);
      URL.revokeObjectURL(img.previewUrl);
      prepared.push({ filename: img.filename, data_base64: img.dataBase64 });
    }
  } catch (err) {
    banners.showError(err instanceof Error ? err.message : "Could not process screenshot.");
    return;
  }

  try {
    const resp = await apiFetch(`/api/admin/feedback/${encodeURIComponent(item.id)}/attachments`, {
      method: "POST",
      body: JSON.stringify({ attachments: prepared }),
    });
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      banners.showError(data.detail || "Failed to upload screenshot.");
      return;
    }
    const data = await resp.json();
    applyItemUpdate(data.item, data.counts);
    banners.showBanner(
      prepared.length === 1 ? "Screenshot attached." : `${prepared.length} screenshots attached.`,
      "ok",
    );
  } catch {
    banners.showError("Network error while uploading screenshot.");
  }
}

function promptConfirmDelete({ kind, itemId, attachmentId = "", title, message, confirmLabel }) {
  state.pendingDelete =
    kind === "attachment"
      ? { kind: "attachment", itemId, attachmentId }
      : { kind: "item", itemId };
  if (els.deleteTitle) els.deleteTitle.textContent = title;
  if (els.deleteMessage) els.deleteMessage.textContent = message;
  if (els.deleteConfirmBtn) els.deleteConfirmBtn.textContent = confirmLabel;
  openDialog(els.deleteDialog);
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

  const attachments = Array.isArray(item.attachments) ? item.attachments : [];
  if (attachments.length > 0) {
    trail.append(
      makeBadge(
        attachments.length === 1 ? "1 image" : `${attachments.length} images`,
      ),
    );
  }
  if (item.trigger === "manual") {
    trail.append(makeBadge("Manual", "badge-accent"));
  } else if (item.trigger === "user_request") {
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

  const addFileInput = document.createElement("input");
  addFileInput.type = "file";
  addFileInput.accept = "image/*";
  addFileInput.multiple = true;
  addFileInput.hidden = true;
  disableAutofill(addFileInput);
  addFileInput.addEventListener("change", async () => {
    const picked = addFileInput.files;
    if (picked && picked.length > 0) {
      await uploadAttachmentsToItem(item, picked);
    }
    addFileInput.value = "";
  });
  body.append(addFileInput);

  if (attachments.length > 0) {
    const attSec = document.createElement("div");
    attSec.className = "fb-section";

    const attHead = document.createElement("div");
    attHead.className = "fb-attachments-head";
    const attLbl = document.createElement("div");
    attLbl.className = "fb-section-label";
    attLbl.textContent = attachments.length === 1 ? "Screenshot" : `Screenshots (${attachments.length})`;
    attHead.append(attLbl);

    if (attachments.length < MAX_ATTACHMENTS) {
      const addMoreBtn = document.createElement("button");
      addMoreBtn.type = "button";
      addMoreBtn.className = "btn btn-sm";
      const addMoreLbl = document.createElement("span");
      addMoreLbl.textContent = "Add Image";
      addMoreBtn.append(tbIcon("plus", "sm"), addMoreLbl);
      addMoreBtn.addEventListener("click", () => addFileInput.click());
      attHead.append(addMoreBtn);
    }
    attSec.append(attHead);

    const attGrid = document.createElement("div");
    attGrid.className = "fb-attachment-grid";

    for (const att of attachments) {
      const url = attachmentUrl(item.id, att.id);
      const card = document.createElement("div");
      card.className = "fb-attachment-card";

      const thumbBtn = document.createElement("button");
      thumbBtn.type = "button";
      thumbBtn.className = "fb-attachment-thumb-btn";
      thumbBtn.setAttribute("aria-label", `View ${att.filename} full size`);
      thumbBtn.addEventListener("click", () => {
        openLightbox(url, att.filename, att.size_bytes);
      });

      const img = document.createElement("img");
      img.className = "fb-attachment-thumb-img";
      img.src = url;
      img.alt = att.filename;
      img.loading = "lazy";
      img.decoding = "async";
      thumbBtn.append(img);

      const meta = document.createElement("div");
      meta.className = "fb-attachment-meta";

      const info = document.createElement("div");
      info.className = "fb-attachment-info";
      const nameEl = document.createElement("span");
      nameEl.className = "fb-attachment-name";
      nameEl.textContent = att.filename;
      const sizeEl = document.createElement("span");
      sizeEl.className = "fb-attachment-size num";
      sizeEl.textContent = formatBytes(att.size_bytes);
      info.append(nameEl, sizeEl);

      const actions = document.createElement("div");
      actions.className = "fb-attachment-actions";

      const dlLink = document.createElement("a");
      dlLink.className = "fb-attachment-download";
      dlLink.href = url;
      dlLink.download = att.filename;
      dlLink.setAttribute("aria-label", `Download ${att.filename}`);
      dlLink.append(tbIcon("download", "sm"));

      const rmBtn = document.createElement("button");
      rmBtn.type = "button";
      rmBtn.className = "btn-chip-close btn-icon-danger";
      rmBtn.setAttribute("aria-label", `Remove ${att.filename}`);
      rmBtn.append(tbIcon("close", "sm"));
      rmBtn.addEventListener("click", () => {
        promptConfirmDelete({
          kind: "attachment",
          itemId: item.id,
          attachmentId: att.id,
          title: "Remove screenshot?",
          message: `Permanently delete "${att.filename}" from "${item.title}"?`,
          confirmLabel: "Remove",
        });
      });

      actions.append(dlLink, rmBtn);
      meta.append(info, actions);
      card.append(thumbBtn, meta);
      attGrid.append(card);
    }

    attSec.append(attGrid);
    body.append(attSec);
  }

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

  const sourceText =
    item.trigger === "manual"
      ? "Source: Added in Wake Hub"
      : item.trigger === "user_request"
        ? "Source: User Request (logged by agent)"
        : "Source: Agent Observation";

  const metaBits = [
    `App: ${item.app_key}`,
    sourceText,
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
    makeSelectField(
      "App",
      `fb-app-${item.id}`,
      Object.fromEntries(getAppChoices(item.app_key)),
      item.app_key,
      async (v) => {
        const updated = await patchItem(item.id, { app_key: v });
        if (updated) {
          showToast(`Moved to ${appDisplayName(v)}.`, { tone: "ok", durationMs: 2200 });
        }
      },
    ),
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
  notesArea.placeholder = "Triage notes or commit link…";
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

  if (attachments.length === 0) {
    const attachBtn = document.createElement("button");
    attachBtn.type = "button";
    attachBtn.className = "btn btn-sm";
    const attachLbl = document.createElement("span");
    attachLbl.textContent = "Add Image";
    attachBtn.append(tbIcon("upload", "sm"), attachLbl);
    attachBtn.addEventListener("click", () => addFileInput.click());
    leftActions.append(saveNotesBtn, attachBtn);
  } else {
    leftActions.append(saveNotesBtn);
  }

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

  leftActions.append(copyWrap);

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
    promptConfirmDelete({
      kind: "item",
      itemId: item.id,
      title: "Delete feedback item?",
      message: `Permanently delete "${item.title}" (${appDisplayName(item.app_key)})?`,
      confirmLabel: "Delete",
    });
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
        ? "No feedback logged yet. Add an issue to save a to-do."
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
    await clearPendingShares();
    showView("forbidden");
    return;
  }
  els.userEmail.textContent = `${state.session.user.email} (Super Admin)`;
  showView("feedback");
  await loadFeedback();

  await drainPendingShares();

  const params = new URLSearchParams(window.location.search);
  if (params.get("new") === "1") {
    params.delete("new");
    const nextSearch = params.toString();
    window.history.replaceState({}, "", `${window.location.pathname}${nextSearch ? `?${nextSearch}` : ""}`);
    if (!els.addIssueDialog?.open) {
      await openAddIssueDialog();
    }
  }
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
    `## Mechadomo Feedback (${visible.length} item${visible.length === 1 ? "" : "s"})`,
    "",
    ...visible.map(formatItemAsPrompt),
  ].join("\n\n");
  copyPromptText(els.copyVisibleBtn, text);
});

els.refreshBtn.addEventListener("click", loadFeedback);
els.addIssueBtn?.addEventListener("click", () => {
  void openAddIssueDialog();
});

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && state.session?.is_super_admin) {
    void drainPendingShares();
  }
});

// Add Issue Modal interactions
els.addIssueClose?.addEventListener("click", () => {
  if (!state.submittingIssue) closeDialog(els.addIssueDialog, "cancel");
});
els.addIssueCancel?.addEventListener("click", () => {
  if (!state.submittingIssue) closeDialog(els.addIssueDialog, "cancel");
});

els.addIssueDialog?.addEventListener("cancel", (e) => {
  if (state.submittingIssue) e.preventDefault();
});

els.addIssueDialog?.addEventListener("close", () => {
  clearPendingAttachments();
  showAddIssueError("");
});

els.issuePickFilesBtn?.addEventListener("click", (e) => {
  e.stopPropagation();
  els.issueFiles?.click();
});

els.issueDropzone?.addEventListener("click", (e) => {
  const target = e.target;
  if (target instanceof Element && target.closest("button, input")) return;
  if (state.pendingAttachments.length < MAX_ATTACHMENTS) {
    els.issueFiles?.click();
  }
});

els.issueFiles?.addEventListener("change", async () => {
  if (els.issueFiles?.files?.length) {
    await addPendingFiles(els.issueFiles.files);
    els.issueFiles.value = "";
  }
});

els.issueDetail?.addEventListener("input", () => {
  if (els.issueDetail?.getAttribute("aria-invalid") === "true") {
    els.issueDetail.setAttribute("aria-invalid", "false");
    showAddIssueError("");
  }
});

// Paste screenshot directly anywhere inside the Add Issue dialog
els.addIssueDialog?.addEventListener("paste", async (e) => {
  const items = e.clipboardData?.items;
  if (!items) return;
  const imageFiles = [];
  for (const item of items) {
    if (item.kind === "file") {
      const file = item.getAsFile();
      if (file && isImageFile(file)) {
        imageFiles.push(file);
      }
    }
  }
  if (imageFiles.length > 0) {
    e.preventDefault();
    await addPendingFiles(imageFiles, { fromPaste: true });
  }
});

// Drag-and-drop image files onto the Add Issue dialog
els.addIssueDialog?.addEventListener("dragover", (e) => {
  if (!e.dataTransfer?.types?.includes("Files")) return;
  e.preventDefault();
  els.issueDropzone?.classList.add("is-dragover");
});

els.addIssueDialog?.addEventListener("dragleave", (e) => {
  if (e.target === els.addIssueDialog || e.target === els.issueDropzone) {
    els.issueDropzone?.classList.remove("is-dragover");
  }
});

els.addIssueDialog?.addEventListener("drop", async (e) => {
  if (!e.dataTransfer?.files?.length) return;
  e.preventDefault();
  els.issueDropzone?.classList.remove("is-dragover");
  await addPendingFiles(e.dataTransfer.files);
});

els.addIssueForm?.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (state.submittingIssue) return;

  showAddIssueError("");
  const appKey = String(els.issueApp?.value || "suite").trim().toLowerCase();
  const category = String(els.issueCategory?.value || "ux_friction").trim();
  const severity = String(els.issueSeverity?.value || "low").trim();
  const detail = String(els.issueDetail?.value || "").trim();
  const title = String(els.issueTitle?.value || "").trim();

  if (!detail && !title && state.pendingAttachments.length === 0) {
    showAddIssueError("Enter a note or attach a screenshot first.");
    els.issueDetail?.setAttribute("aria-invalid", "true");
    els.issueDetail?.focus();
    return;
  }

  state.submittingIssue = true;
  if (els.addIssueSubmit) {
    els.addIssueSubmit.disabled = true;
    els.addIssueSubmit.dataset.loading = "true";
    els.addIssueSubmit.setAttribute("aria-busy", "true");
  }

  try {
    const resp = await apiFetch("/api/admin/feedback", {
      method: "POST",
      body: JSON.stringify({
        app_key: appKey,
        category,
        severity,
        title,
        detail,
        attachments: state.pendingAttachments.map((att) => ({
          filename: att.filename,
          data_base64: att.dataBase64,
        })),
      }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      showAddIssueError(data.detail || "Failed to save issue.");
      return;
    }

    const created = data.item;
    if (created) {
      state.items.unshift(created);
      state.openIds.add(created.id);
      // Ensure active filters do not hide the newly saved issue
      if (state.filters.status !== "all" && state.filters.status !== "open" && state.filters.status !== "new") {
        state.filters.status = "open";
      }
      if (state.filters.app && state.filters.app !== created.app_key) {
        state.filters.app = "";
        els.filterApp.value = "";
      }
      if (state.filters.category && state.filters.category !== created.category) {
        state.filters.category = "";
        els.filterCategory.value = "";
      }
      if (state.filters.trigger && state.filters.trigger !== created.trigger) {
        state.filters.trigger = "";
        els.filterTrigger.value = "";
      }
      if (state.filters.query) {
        state.filters.query = "";
        els.filterQuery.value = "";
      }
    }
    if (data.counts) state.counts = data.counts;
    closeDialog(els.addIssueDialog, "saved");
    updateCountsUI();
    populateAppFilter();
    renderList();
    if (created) {
      const rowEl = els.listContainer.querySelector(`details[data-item-id="${CSS.escape(created.id)}"]`);
      scrollIntoViewSafe(rowEl, { block: "nearest" });
    }
    banners.showBanner("Issue saved.", "ok");
  } catch {
    showAddIssueError("Network error while saving issue.");
  } finally {
    state.submittingIssue = false;
    if (els.addIssueSubmit) {
      els.addIssueSubmit.disabled = false;
      els.addIssueSubmit.dataset.loading = "false";
      els.addIssueSubmit.removeAttribute("aria-busy");
    }
  }
});

els.lightboxDialog?.addEventListener("close", () => {
  if (els.lightboxImg) {
    els.lightboxImg.removeAttribute("src");
    els.lightboxImg.alt = "";
  }
});

els.deleteDialog.addEventListener("close", async () => {
  const choice = els.deleteDialog.returnValue;
  els.deleteDialog.returnValue = "";
  const pending = state.pendingDelete;
  state.pendingDelete = null;
  if (choice !== "delete" || !pending) return;

  banners.clear();
  try {
    if (pending.kind === "attachment") {
      const resp = await apiFetch(
        `/api/admin/feedback/${encodeURIComponent(pending.itemId)}/attachments/${encodeURIComponent(pending.attachmentId)}`,
        { method: "DELETE" },
      );
      if (!resp.ok) {
        const data = await resp.json().catch(() => ({}));
        banners.showError(data.detail || "Failed to remove screenshot.");
        return;
      }
      const data = await resp.json();
      applyItemUpdate(data.item, data.counts);
      banners.showBanner("Screenshot removed.", "ok");
      return;
    }

    const resp = await apiFetch(`/api/admin/feedback/${encodeURIComponent(pending.itemId)}`, {
      method: "DELETE",
    });
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      banners.showError(data.detail || "Failed to delete feedback item.");
      return;
    }
    const data = await resp.json();
    state.items = state.items.filter((x) => x.id !== pending.itemId);
    state.openIds.delete(pending.itemId);
    if (data.counts) state.counts = data.counts;
    updateCountsUI();
    populateAppFilter();
    renderList();
    banners.showBanner("Feedback item deleted.", "ok");
  } catch {
    banners.showError("Network error while deleting.");
  }
});

els.signoutBtn.addEventListener("click", async () => {
  await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
  await purgePortalCachesOnSignOut().catch(() => {});
  state.session = null;
  showView("signin");
  signIn.render();
});

async function init() {
  captureShareQueryParams();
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
