/* Radar — Android PWA Web Share Target Handling (Text/URL + Image/PDF) */

import { showToast } from "toolbox-ui";
import { SHARE_CACHE_NAME, appHooks, state } from "./state.js";

let _drainingShares = false;

export function combineSharedText(title, text, url) {
  const parts = [];
  for (const raw of [title, text, url]) {
    const clean = String(raw || "").trim();
    if (!clean) continue;
    if (parts.some((existing) => existing === clean || existing.includes(clean))) continue;
    parts.push(clean);
  }
  return parts.join("\n");
}

export function captureShareQueryParams() {
  try {
    const url = new URL(window.location.href);
    const shareId = (url.searchParams.get("share_id") || "").trim();
    const shareErr = (url.searchParams.get("share_error") || "").trim();
    const legacyCombined = combineSharedText(
      url.searchParams.get("share_title"),
      url.searchParams.get("share_text"),
      url.searchParams.get("share_url"),
    );
    if (shareId) state.incomingShareId = shareId;
    if (shareErr) state.incomingShareError = shareErr;
    if (legacyCombined) state.incomingLegacyShareText = legacyCombined;

    const toStrip = ["share_id", "share_error", "share_title", "share_text", "share_url"];
    let touched = false;
    for (const k of toStrip) {
      if (url.searchParams.has(k)) {
        url.searchParams.delete(k);
        touched = true;
      }
    }
    if (touched) {
      history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
    }
  } catch {
    // ignore URL parse issues
  }
}

export async function readAndDeleteCachedShare(shareId = "") {
  if (typeof caches === "undefined") return null;
  try {
    const cache = await caches.open(SHARE_CACHE_NAME);
    const keys = await cache.keys();
    const metaReqs = keys.filter((req) => {
      try {
        const p = new URL(req.url).pathname;
        return p.startsWith("/_share-cache/") && p.endsWith("/meta");
      } catch {
        return false;
      }
    });
    if (!metaReqs.length) return null;

    let targetReq = null;
    if (shareId) {
      const wantPath = `/_share-cache/${shareId}/meta`;
      targetReq = metaReqs.find((r) => new URL(r.url).pathname === wantPath) || null;
    }
    if (!targetReq) {
      targetReq = metaReqs[metaReqs.length - 1];
    }

    const metaResp = await cache.match(targetReq);
    if (!metaResp) return null;
    const meta = await metaResp.json().catch(() => null);
    await cache.delete(targetReq).catch(() => undefined);
    if (!meta) return null;

    let file = null;
    if (meta.file?.key) {
      const fileResp = await cache.match(meta.file.key);
      if (fileResp) {
        const blob = await fileResp.blob();
        const mime = meta.file.type || blob.type || "image/png";
        const fname = meta.file.name || "shared_image.png";
        file = new File([blob], fname, { type: mime });
      }
      await cache.delete(meta.file.key).catch(() => undefined);
    }
    return { meta, file };
  } catch {
    return null;
  }
}

export async function drainPendingShares() {
  if (_drainingShares || !state.user) return;
  _drainingShares = true;
  try {
    if (state.incomingShareError) {
      const code = state.incomingShareError;
      state.incomingShareError = "";
      const errMap = {
        too_large: "Shared file exceeded the 12 MB upload limit.",
        empty: "Shared item didn't include text, a link, or a supported image/PDF.",
        sw_not_ready: "Radar just updated — please share it again.",
        read_failed: "Could not read the shared item — please try sharing it again.",
      };
      showToast(errMap[code] || "Could not receive the shared item.", { tone: "warm" });
    }

    const shareId = state.incomingShareId;
    state.incomingShareId = "";
    const cached = await readAndDeleteCachedShare(shareId);
    if (cached) {
      const { meta, file } = cached;
      const prefillText = combineSharedText(meta.title, meta.text, meta.url);
      const statusNote = meta.skipped_too_large
        ? "Shared image exceeded 12 MB and was skipped — text was still loaded."
        : "";
      appHooks.openAddDialog({
        source: "autofill",
        prefillText,
        prefillFile: file,
        kindHint: "auto",
        statusNote,
      });
      return;
    }

    if (state.incomingLegacyShareText) {
      const text = state.incomingLegacyShareText;
      state.incomingLegacyShareText = "";
      appHooks.openAddDialog({
        source: "autofill",
        prefillText: text,
        kindHint: "auto",
      });
    }
  } finally {
    _drainingShares = false;
  }
}

export function wireShareTargetEvents() {
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && state.user) {
      drainPendingShares();
    }
  });
}
