/* Health Tracker — Omni-Log Attachments, Submission & Web Share Target Drain */

import { makeUiIcon, showToast } from "toolbox-ui";
import {
  checkServerAwake,
  compressImageToDataUrl,
  deletePendingShare,
  enqueuePendingLog,
  listPendingShares,
  loadPendingShare,
} from "../offline_queue.js";
import { loadAllData } from "./api.js";
import {
  $,
  confirmRawImageUpload,
  isOmniBusy,
  localIsoDate,
  localIsoDatetime,
  setOmniBusy,
  setOmniStatus,
  tzHeaders,
  updateOmniBusy,
} from "./dom.js";
import { formatFileSize } from "./format.js";
import { appHooks, state } from "./state.js";

export function renderAttachedFileChips() {
  const wrap = $("omni-preview-wrap");
  const chips = $("omni-file-chips");
  const clearBtn = $("omni-clear-file-btn");
  if (!wrap || !chips) return;
  chips.replaceChildren();
  const list = state.attachedFiles;
  if (!list.length) {
    wrap.hidden = true;
    $("omni-file-input").value = "";
    $("omni-keep-lab").checked = false;
    return;
  }
  wrap.hidden = false;
  if (clearBtn) {
    clearBtn.textContent = list.length > 1 ? `Clear all (${list.length})` : "Remove";
  }
  for (const item of list) {
    const chip = document.createElement("div");
    chip.className = "omni-file-chip";
    chip.dataset.fileId = item.id;

    if (!item.isPdf && item.dataUrl) {
      const thumb = document.createElement("img");
      thumb.className = "omni-file-thumb";
      thumb.src = item.dataUrl;
      thumb.alt = "";
      chip.append(thumb);
    } else {
      const badge = document.createElement("span");
      badge.className = "omni-file-badge";
      badge.textContent = item.isPdf ? "PDF" : "IMG";
      chip.append(badge);
    }

    const info = document.createElement("div");
    info.className = "omni-file-chip-info";
    const nameEl = document.createElement("span");
    nameEl.className = "omni-file-chip-name";
    nameEl.textContent = item.file.name || "Pasted screenshot";
    nameEl.title = item.file.name || "Pasted screenshot";
    const sizeEl = document.createElement("span");
    sizeEl.className = "omni-file-chip-size num";
    sizeEl.textContent = formatFileSize(item.file.size);
    info.append(nameEl, sizeEl);

    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "btn-chip-close btn-icon-danger";
    rm.append(makeUiIcon("close", "ui-icon-sm"));
    rm.setAttribute("aria-label", `Remove ${item.file.name || "attachment"}`);
    rm.addEventListener("click", () => removeAttachedFile(item.id));

    chip.append(info, rm);
    chips.append(chip);
  }
}

export function addAttachedFiles(fileList) {
  const incoming = Array.from(fileList || []).filter(Boolean);
  if (!incoming.length) return 0;
  let added = 0;
  let skippedLimit = 0;
  for (const file of incoming) {
    const isPdf = file.type === "application/pdf" || (file.name || "").toLowerCase().endsWith(".pdf");
    const isImg = (file.type || "").startsWith("image/") || /\.(png|jpe?g|webp|gif|heic|heif)$/i.test(file.name || "");
    if (!isPdf && !isImg) continue;
    const dup = state.attachedFiles.some(
      (x) =>
        x.file.name === file.name &&
        x.file.size === file.size &&
        x.file.lastModified === file.lastModified &&
        Boolean(file.name),
    );
    if (dup) continue;
    if (state.attachedFiles.length >= 10) {
      skippedLimit += 1;
      continue;
    }
    const entry = {
      id: `att_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
      file,
      dataUrl: "",
      isPdf,
    };
    state.attachedFiles.push(entry);
    added += 1;
    if (isPdf) {
      $("omni-keep-lab").checked = true;
    } else {
      compressImageToDataUrl(file)
        .then((dataUrl) => {
          entry.dataUrl = dataUrl;
          renderAttachedFileChips();
        })
        .catch(() => {});
    }
  }
  if (skippedLimit > 0) {
    showToast("Maximum 10 attachments queued at once.", { tone: "warm" });
  }
  renderAttachedFileChips();
  return added;
}

export function removeAttachedFile(id) {
  state.attachedFiles = state.attachedFiles.filter((x) => x.id !== id);
  if (!state.attachedFiles.some((x) => x.isPdf)) {
    $("omni-keep-lab").checked = false;
  }
  if (!state.attachedFiles.length) {
    state.pendingShareTimestamp = null;
  }
  renderAttachedFileChips();
}

export function clearAttachedFiles() {
  state.attachedFiles = [];
  state.pendingShareTimestamp = null;
  renderAttachedFileChips();
}

export function isInstalledPwaMode() {
  try {
    if (window.matchMedia?.("(display-mode: standalone)")?.matches) return true;
    if (window.matchMedia?.("(display-mode: minimal-ui)")?.matches) return true;
    if (window.matchMedia?.("(display-mode: window-controls-overlay)")?.matches) return true;
  } catch {
    /* ignore */
  }
  return Boolean(/** @type {Navigator & { standalone?: boolean }} */ (window.navigator)?.standalone);
}

export function consumeShareQueryParams() {
  try {
    const url = new URL(window.location.href);
    const err = url.searchParams.get("share_error") || "";
    if (err) state.incomingShareError = err;
    if (url.searchParams.has("share_id") || url.searchParams.has("share_error")) {
      url.searchParams.delete("share_id");
      url.searchParams.delete("share_error");
      history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
    }
  } catch {
    /* ignore */
  }
}

export function formatSharedTimeLabel(occurredAt, sharedAtMs = 0) {
  const raw = String(occurredAt || "").trim();
  const m = raw.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
  let dt = null;
  if (m) {
    dt = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]));
  } else if (sharedAtMs > 0) {
    dt = new Date(sharedAtMs);
  }
  if (!dt || Number.isNaN(dt.getTime())) return "";
  const timeStr = dt.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const datePart = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
  if (datePart === localIsoDate()) return timeStr;
  const dayStr = dt.toLocaleDateString([], { month: "short", day: "numeric" });
  return `${dayStr}, ${timeStr}`;
}

export async function updateAuthShareNote() {
  const el = $("auth-share-note");
  if (!el) return;
  const pending = await listPendingShares();
  if (!pending.length) {
    el.hidden = true;
    el.textContent = "";
    return;
  }
  const totalFiles = pending.reduce((acc, s) => acc + Math.max(1, Number(s.file_count || s.files?.length || 1)), 0);
  const firstTime = formatSharedTimeLabel(pending[0].occurred_at, pending[0].shared_at_ms);
  const timeSuffix = firstTime ? ` (shared ${firstTime})` : "";
  el.textContent = `${totalFiles} shared screenshot${totalFiles === 1 ? "" : "s"} waiting${timeSuffix} — sign in to finish logging.`;
  el.hidden = false;
}

export async function enqueueItemsOffline({
  clientIds,
  owner,
  text,
  queued,
  localDate,
  occurredAt,
  keepLab,
  allowRawImage = false,
}) {
  if (!queued.length) {
    await enqueuePendingLog(
      {
        client_id: clientIds[0],
        text,
        local_date: localDate,
        occurred_at: occurredAt,
        image_data_url: "",
        image_name: "",
        keep_lab_file: keepLab,
        allow_raw_image: false,
      },
      owner,
    );
    return;
  }
  for (let i = 0; i < queued.length; i += 1) {
    const item = queued[i];
    const dataUrl = item.dataUrl || (await compressImageToDataUrl(item.file));
    await enqueuePendingLog(
      {
        client_id: clientIds[i],
        text: i === 0 ? text : "",
        local_date: localDate,
        occurred_at: occurredAt,
        image_data_url: dataUrl,
        image_name: item.file.name || `screenshot_${i + 1}.jpg`,
        keep_lab_file: keepLab,
        allow_raw_image: Boolean(allowRawImage),
      },
      owner,
    );
  }
}

export async function submitOmniPayload({
  text = "",
  queued = [],
  localDate = localIsoDate(),
  occurredAt = localIsoDatetime(),
  keepLab = false,
  allowRawImage = false,
  fromShare = false,
  sharedAtMs = 0,
  forceOffline = false,
} = {}) {
  const hasPdf = queued.some((q) => q.isPdf);
  const isDelayedShare = fromShare && sharedAtMs > 0 && Date.now() - sharedAtMs > 2 * 60 * 1000;
  const shareTimeLabel = fromShare ? formatSharedTimeLabel(occurredAt, sharedAtMs) : "";
  const shareNote = isDelayedShare && shareTimeLabel ? ` · shared ${shareTimeLabel}` : "";
  const verbPrefix = fromShare ? "Auto-logging shared screenshot" : "Extracting from screenshot";

  const initialBusy =
    queued.length > 1
      ? {
          phaseText: `${fromShare ? "Auto-logging" : "Processing"} ${queued.length} ${fromShare ? "shared screenshots" : "attachments"}…`,
          buttonLabel: `Uploading 1/${queued.length}…`,
          progressLabel: `Uploading ${queued.length} attachments`,
          slowPhaseText: "",
        }
      : hasPdf
        ? {
            phaseText: "Extracting lab results from PDF…",
            buttonLabel: "Extracting…",
            progressLabel: "Extracting lab results from PDF",
            slowPhaseText: "Reading lab PDF with AI…",
          }
        : queued.length
          ? {
              phaseText: `${verbPrefix}…`,
              buttonLabel: "Extracting…",
              progressLabel: "Extracting metrics from screenshot",
              slowPhaseText: "Analyzing screenshot with AI…",
            }
          : {
              phaseText: "Parsing & saving…",
              buttonLabel: "Logging…",
              progressLabel: "Logging health entry",
              slowPhaseText: "Analyzing entry with AI…",
            };

  let finalStatus = null;
  setOmniBusy(true, initialBusy);

  let rawImageConsent = Boolean(allowRawImage);

  const owner = state.user?.id || "";
  const clientIds = Array.from(
    { length: queued.length || 1 },
    () => globalThis.crypto?.randomUUID?.() || `q_${Date.now()}_${Math.random().toString(36).slice(2)}`,
  );
  const submitOne = async (partText, fileObj, index = 0, forceRawConsent = rawImageConsent) => {
    const fd = new FormData();
    fd.append("client_id", clientIds[index]);
    fd.append("text", partText);
    fd.append("local_date", localDate);
    fd.append("occurred_at", occurredAt);
    fd.append("keep_lab_file", keepLab ? "true" : "false");
    fd.append("allow_raw_image", forceRawConsent ? "true" : "false");
    if (fileObj) {
      fd.append("file", fileObj, fileObj.name || "screenshot.png");
    }
    let resp;
    try {
      resp = await fetch("/api/omni-log", {
        method: "POST",
        body: fd,
        credentials: "same-origin",
        headers: tzHeaders(owner ? { "X-Toolbox-Queue-Owner": owner } : {}),
      });
    } catch (netErr) {
      const offlineErr = /** @type {Error & { isOfflineError?: boolean }} */ (
        new Error(netErr?.message || "Network unreachable", { cause: netErr })
      );
      offlineErr.isOfflineError = true;
      throw offlineErr;
    }
    if (resp.status === 401) {
      appHooks.showAuthGate();
      $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
      appHooks.initGoogleSignIn();
      const authErr = /** @type {Error & { isAuthError?: boolean }} */ (new Error("Please sign in."));
      authErr.isAuthError = true;
      throw authErr;
    }
    if (resp.status === 530 || resp.status === 503) {
      const offlineErr = /** @type {Error & { isOfflineError?: boolean }} */ (
        new Error("Server asleep or unreachable.")
      );
      offlineErr.isOfflineError = true;
      throw offlineErr;
    }
    if (!resp.ok) {
      const errBody = await resp.json().catch(() => ({}));
      const detail = errBody.detail || `Failed (${resp.status})`;
      if (resp.status === 400 && !forceRawConsent && String(detail).includes("allow_raw_image")) {
        const approved = await confirmRawImageUpload(
          fileObj?.name?.toLowerCase().endsWith(".pdf") ? "scanned lab PDF" : "medical screenshot",
        );
        if (approved) {
          rawImageConsent = true;
          return submitOne(partText, fileObj, index, true);
        }
        throw new Error("Cancelled — raw image/PDF was not sent to Gemini.");
      }
      throw new Error(detail);
    }
    return await resp.json();
  };

  try {
    // Check if offline or host server asleep — queue locally in IndexedDB with original timestamp!
    const awake = !forceOffline && navigator.onLine && (await checkServerAwake(2200));
    if (!awake) {
      if (hasPdf) {
        finalStatus = {
          text: "Server is asleep/offline — wake the server before uploading lab PDFs.",
          tone: "warm",
        };
        return { ok: false, queuedOffline: false };
      }
      await enqueueItemsOffline({
        owner,
        clientIds,
        text,
        queued,
        localDate,
        occurredAt,
        keepLab,
        allowRawImage: rawImageConsent,
      });
      if (!fromShare) {
        $("omni-input").value = "";
        clearAttachedFiles();
      }
      const countLabel = fromShare
        ? queued.length > 1
          ? `${queued.length} shared screenshots`
          : "shared screenshot"
        : queued.length > 1
          ? `${queued.length} attachments`
          : "entry";
      const offlineTimeNote = fromShare && shareTimeLabel ? ` (shared ${shareTimeLabel})` : "";
      finalStatus = {
        text: `Server asleep/offline — saved ${countLabel}${offlineTimeNote} to local queue! Will sync once awake.`,
        tone: "warm",
      };
      if (fromShare) {
        showToast(`Queued ${countLabel}${offlineTimeNote} — will sync when server wakes.`, { tone: "warm" });
      }
      await appHooks.refreshOfflineQueueBanner();
      return { ok: true, queuedOffline: true };
    }

    if (queued.length <= 1) {
      try {
        const res = await submitOne(text, queued[0]?.file || null);
        if (!fromShare) {
          $("omni-input").value = "";
          clearAttachedFiles();
        }
        const c = res.created || {};
        const total =
          (c.entries?.length || 0) + (c.vitals?.length || 0) + (c.med_events?.length || 0) + (c.labs?.length || 0);
        const purgeNote = res.screenshot_purged ? " · file purged" : "";
        if (total === 0) {
          finalStatus = {
            text: res.summary || "No structured items could be saved from that upload.",
            tone: "warm",
          };
          if (fromShare) showToast(res.summary || "No structured items found in shared screenshot.", { tone: "warm" });
        } else if (res.ai_fallback_reason) {
          const reason = String(res.ai_fallback_reason).trim().slice(0, 140);
          finalStatus = {
            text: `Saved ${total} raw item${total === 1 ? "" : "s"} without AI parsing (${reason}).`,
            tone: "warm",
          };
          showToast(`Saved without AI parsing: ${reason}`, { tone: "warm", durationMs: 6000 });
        } else if (res.summary) {
          finalStatus = {
            text: `${res.summary} (${total} saved${purgeNote}${shareNote})`,
            tone: "ok",
          };
          if (fromShare) showToast(`Logged shared screenshot: ${res.summary}${shareNote}`, { tone: "ok" });
        } else {
          finalStatus = {
            text: `Logged ${total} item${total === 1 ? "" : "s"}${purgeNote}${shareNote}.`,
            tone: "ok",
          };
          if (fromShare) {
            showToast(`Logged ${total} item${total === 1 ? "" : "s"} from shared screenshot${shareNote}.`, {
              tone: "ok",
            });
          }
        }
        updateOmniBusy({
          phaseText: "Updating dashboard…",
          buttonLabel: "Refreshing…",
          slowPhaseText: "",
        });
        await loadAllData();
        return { ok: true, queuedOffline: false };
      } catch (err) {
        if (err?.isAuthError) {
          finalStatus = { text: "Please sign in to upload attachments.", tone: "warm" };
          return { ok: false, authRequired: true };
        }
        if (err?.isOfflineError && !hasPdf) {
          await enqueueItemsOffline({
            owner,
            clientIds,
            text,
            queued,
            localDate,
            occurredAt,
            keepLab,
            allowRawImage: rawImageConsent,
          });
          if (!fromShare) {
            $("omni-input").value = "";
            clearAttachedFiles();
          }
          const offlineTimeNote = fromShare && shareTimeLabel ? ` (shared ${shareTimeLabel})` : "";
          finalStatus = {
            text: `Server asleep/offline — saved to local queue${offlineTimeNote}! Will sync once awake.`,
            tone: "warm",
          };
          if (fromShare) showToast(`Queued shared screenshot${offlineTimeNote} for sync.`, { tone: "warm" });
          await appHooks.refreshOfflineQueueBanner();
          return { ok: true, queuedOffline: true };
        }
        finalStatus = { text: `Error: ${err.message}`, tone: "danger" };
        return { ok: false, failedFiles: queued.map((q) => q.file), error: err.message };
      }
    }

    // Multi-file sequential batch with live determinate progress & partial-failure preservation
    let totalSaved = 0;
    let purgedCount = 0;
    let abortedAuth = false;
    let queuedOfflineCount = 0;
    const failedIds = new Set();
    const failedFiles = [];
    const errors = [];
    for (let i = 0; i < queued.length; i += 1) {
      const item = queued[i];
      updateOmniBusy({
        phaseText: `${fromShare ? "Auto-logging shared screenshot" : "Processing attachment"} ${i + 1} of ${queued.length} (${item.file.name || "image"})…`,
        buttonLabel: `Uploading ${i + 1}/${queued.length}…`,
        progressLabel: `Processing attachment ${i + 1} of ${queued.length}`,
        progressValue: i + 0.15,
        progressMax: queued.length,
        slowPhaseText: "",
      });
      try {
        const res = await submitOne(i === 0 ? text : "", item.file, i);
        const c = res.created || {};
        totalSaved +=
          (c.entries?.length || 0) + (c.vitals?.length || 0) + (c.med_events?.length || 0) + (c.labs?.length || 0);
        if (res.screenshot_purged) purgedCount += 1;
        updateOmniBusy({ progressValue: i + 1, progressMax: queued.length });
      } catch (err) {
        if (err?.isAuthError) {
          abortedAuth = true;
          for (let j = i; j < queued.length; j += 1) {
            failedIds.add(queued[j].id);
            failedFiles.push(queued[j].file);
          }
          errors.push(err.message);
          break;
        }
        if (err?.isOfflineError && !item.isPdf) {
          const rest = queued.slice(i);
          await enqueueItemsOffline({
            owner,
            clientIds: clientIds.slice(i),
            text: i === 0 ? text : "",
            queued: rest,
            localDate,
            occurredAt,
            keepLab,
            allowRawImage: rawImageConsent,
          });
          queuedOfflineCount += rest.length;
          await appHooks.refreshOfflineQueueBanner();
          break;
        }
        failedIds.add(item.id);
        failedFiles.push(item.file);
        errors.push(`${item.file.name || `file ${i + 1}`}: ${err.message}`);
      }
    }

    if (abortedAuth) {
      if (!fromShare) {
        state.attachedFiles = state.attachedFiles.filter((x) => failedIds.has(x.id));
        renderAttachedFileChips();
      }
      finalStatus = { text: "Please sign in to upload attachments.", tone: "warm" };
      return { ok: false, authRequired: true, failedFiles };
    }

    if (!failedIds.size) {
      if (!fromShare) {
        $("omni-input").value = "";
        clearAttachedFiles();
      }
      const purgeNote = purgedCount ? ` · ${purgedCount} file${purgedCount === 1 ? "" : "s"} purged` : "";
      if (queuedOfflineCount > 0) {
        finalStatus = {
          text: `Saved ${totalSaved} item${totalSaved === 1 ? "" : "s"}; queued ${queuedOfflineCount} remaining file${queuedOfflineCount === 1 ? "" : "s"} offline${shareNote}.`,
          tone: "warm",
        };
      } else {
        finalStatus = {
          text: `Processed ${queued.length} files — ${totalSaved} item${totalSaved === 1 ? "" : "s"} saved${purgeNote}${shareNote}.`,
          tone: "ok",
        };
        showToast(
          `Logged ${totalSaved} item${totalSaved === 1 ? "" : "s"} from ${queued.length} ${fromShare ? "shared screenshots" : "files"}${shareNote}`,
          { tone: "ok" },
        );
      }
      updateOmniBusy({
        phaseText: "Updating dashboard…",
        buttonLabel: "Refreshing…",
        progressValue: queued.length,
        progressMax: queued.length,
        slowPhaseText: "",
      });
      await loadAllData();
      return { ok: true, queuedOffline: queuedOfflineCount > 0 };
    }

    if (!fromShare) {
      state.attachedFiles = state.attachedFiles.filter((x) => failedIds.has(x.id));
      renderAttachedFileChips();
      if (!failedIds.has(queued[0].id)) $("omni-input").value = "";
    }
    finalStatus = {
      text: `Saved ${totalSaved} item${totalSaved === 1 ? "" : "s"}, ${failedIds.size} failed: ${errors[0]}`,
      tone: "danger",
    };
    showToast(`${failedIds.size} attachment${failedIds.size === 1 ? "" : "s"} failed — kept queued for retry.`, {
      tone: "danger",
    });
    updateOmniBusy({
      phaseText: "Updating dashboard…",
      buttonLabel: "Refreshing…",
      slowPhaseText: "",
    });
    await loadAllData();
    return { ok: false, failedFiles, error: errors[0] };
  } catch (err) {
    finalStatus = { text: `Error: ${err.message}`, tone: "danger" };
    return { ok: false, failedFiles: queued.map((q) => q.file), error: err.message };
  } finally {
    setOmniBusy(false);
    if (finalStatus) {
      setOmniStatus(finalStatus.text, { tone: finalStatus.tone });
    }
  }
}

export async function handleOmniSubmit(e) {
  e.preventDefault();
  const _omniBusy = isOmniBusy();
  if (_omniBusy) return;
  const text = $("omni-input").value.trim();
  const queued = [...state.attachedFiles];
  if (!text && !queued.length) {
    setOmniStatus("Type an entry or paste/attach screenshot(s) or lab PDF(s) first.", { tone: "warm" });
    return;
  }
  let allowRawImage = false;
  if (queued.some((q) => !q.isPdf)) {
    const ok = await confirmRawImageUpload(
      queued.length > 1 ? "set of medical screenshots" : "medical screenshot",
    );
    if (!ok) {
      setOmniStatus("Upload cancelled — raw image was not sent to Gemini.", { tone: "warm" });
      return;
    }
    allowRawImage = true;
  }
  const ts = state.pendingShareTimestamp;
  await submitOmniPayload({
    text,
    queued,
    localDate: ts?.localDate || localIsoDate(),
    occurredAt: ts?.occurredAt || localIsoDatetime(),
    keepLab: $("omni-keep-lab").checked,
    allowRawImage,
    fromShare: false,
    sharedAtMs: ts?.sharedAtMs || 0,
  });
}

let _drainingShares = false;

export async function drainPendingShares({ mode = "online" } = {}) {
  if (_drainingShares) return;
  _drainingShares = true;
  try {
    if (state.incomingShareError) {
      const code = state.incomingShareError;
      state.incomingShareError = "";
      const errMap = {
        no_image: "Shared item didn't include a supported image screenshot.",
        too_large: "Shared image exceeded the 12 MB upload limit.",
        sw_not_ready: "Health Tracker updated — please share the screenshot again.",
        read_failed: "Could not read the shared image — please try sharing it again.",
      };
      const msg = errMap[code] || "Could not receive the shared screenshot.";
      appHooks.switchTab("today", { syncHash: true, replaceHash: true });
      setOmniStatus(msg, { tone: "warm" });
      showToast(msg, { tone: "warm" });
    }

    const pendingMetas = await listPendingShares();
    if (!pendingMetas.length) return;

    appHooks.switchTab("today", { syncHash: true, replaceHash: true });
    const allowAutoSubmit = mode === "offline" || isInstalledPwaMode();

    for (const meta of pendingMetas) {
      const share = await loadPendingShare(meta.share_id);
      if (!share || !share.files?.length) {
        await deletePendingShare(meta.share_id);
        continue;
      }

      const localDate = share.local_date || localIsoDate();
      const occurredAt = share.occurred_at || localIsoDatetime();
      const sharedAtMs = Number(share.shared_at_ms) || 0;

      if (!allowAutoSubmit) {
        // Non-standalone browser tab: stage in Omni-Log composer instead of auto-submitting (CSRF guard)
        addAttachedFiles(share.files);
        state.pendingShareTimestamp = { localDate, occurredAt, sharedAtMs };
        await deletePendingShare(meta.share_id);
        const timeLabel = formatSharedTimeLabel(occurredAt, sharedAtMs);
        const timeNote = timeLabel ? ` (shared ${timeLabel})` : "";
        setOmniStatus(`Shared screenshot attached${timeNote} — tap Log Entry to submit.`);
        showToast(`Shared screenshot ready in Omni-Log${timeNote}.`, { tone: "ok" });
        continue;
      }

      const queued = share.files.map((file, idx) => ({
        id: `shr_att_${Date.now()}_${idx}_${Math.random().toString(36).slice(2, 6)}`,
        file,
        dataUrl: "",
        isPdf: false,
      }));

      // Show live thumbnail preview in Omni-Log while online auto-submit is in progress
      const previewIds = new Set();
      if (mode === "online" && !state.attachedFiles.length) {
        for (const item of queued) {
          previewIds.add(item.id);
          state.attachedFiles.push(item);
          compressImageToDataUrl(item.file)
            .then((dataUrl) => {
              item.dataUrl = dataUrl;
              renderAttachedFileChips();
            })
            .catch(() => {});
        }
        renderAttachedFileChips();
      }

      let shareRawConsent = false;
      if (mode === "online") {
        shareRawConsent = await confirmRawImageUpload(
          share.files.length > 1 ? "set of shared screenshots" : "shared screenshot",
        );
        if (!shareRawConsent) {
          addAttachedFiles(share.files);
          state.pendingShareTimestamp = { localDate, occurredAt, sharedAtMs };
          await deletePendingShare(meta.share_id);
          setOmniStatus("Shared screenshot staged in Omni-Log — tap Log Entry when ready to send.", { tone: "warm" });
          continue;
        }
      }

      const res = await submitOmniPayload({
        text: "",
        queued,
        localDate,
        occurredAt,
        keepLab: false,
        allowRawImage: shareRawConsent,
        fromShare: true,
        sharedAtMs,
        forceOffline: mode === "offline",
      });

      if (previewIds.size) {
        state.attachedFiles = state.attachedFiles.filter((x) => !previewIds.has(x.id));
        renderAttachedFileChips();
      }

      if (res?.authRequired) {
        // Leave in SHARE_CACHE so signing in automatically completes submission with original share time
        await updateAuthShareNote();
        break;
      }

      await deletePendingShare(meta.share_id);

      if (!res?.ok && res?.failedFiles?.length) {
        // Keep failed screenshot attached in Omni-Log with original share timestamp for 1-tap retry
        addAttachedFiles(res.failedFiles);
        state.pendingShareTimestamp = { localDate, occurredAt, sharedAtMs };
      }
    }
  } finally {
    _drainingShares = false;
  }
}
