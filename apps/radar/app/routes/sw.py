"""Service Worker Web Share Target handler, share-target fallbacks, and loopback internal bridge."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from toolbox_core.bridges import build_context_envelope, verify_internal_bridge_request

from app.config import Settings
from app.db import RadarDB
from app.routes.deps import get_db, get_settings

RADAR_SW_EXTRA_JS = r"""
// ── Android Web Share Target (Image/PDF + Text/URL -> Add to Radar Modal) ───
const SHARE_CACHE = "radar-pending-shares-v1";
const MAX_SHARE_BYTES = 12 * 1024 * 1024;
const ALLOWED_SHARE_EXT_RE = /\.(png|jpe?g|webp|gif|heic|heif|pdf)$/i;

self.__TOOLBOX_SW__.extraKeepCaches = [SHARE_CACHE];

self.addEventListener("message", (event) => {
  const msg = (event && event.data) || {};
  if (msg.type === "CLEAR_USER_CACHES") {
    event.waitUntil(caches.delete(SHARE_CACHE));
  }
});

function inferShareMime(name, rawType) {
  const t = String(rawType || "").toLowerCase().trim();
  if (t.startsWith("image/") || t === "application/pdf") return t;
  const n = String(name || "").toLowerCase();
  if (n.endsWith(".pdf")) return "application/pdf";
  if (n.endsWith(".jpg") || n.endsWith(".jpeg")) return "image/jpeg";
  if (n.endsWith(".webp")) return "image/webp";
  if (n.endsWith(".gif")) return "image/gif";
  if (n.endsWith(".heic")) return "image/heic";
  if (n.endsWith(".heif")) return "image/heif";
  return "image/png";
}

function isAllowedShareFile(file) {
  if (!file || typeof file !== "object" || typeof file.size !== "number" || file.size <= 0) {
    return false;
  }
  const type = String(file.type || "").toLowerCase();
  const name = String(file.name || "");
  return type.startsWith("image/") || type === "application/pdf" || ALLOWED_SHARE_EXT_RE.test(name);
}

function isCrossSiteShareAttempt(request) {
  if (request.mode !== "navigate") return true;
  const secFetchSite = String(request.headers.get("sec-fetch-site") || "").toLowerCase();
  if (secFetchSite === "cross-site") return true;
  const ref = String(request.referrer || "").trim();
  if (ref) {
    try {
      if (new URL(ref).origin !== self.location.origin) return true;
    } catch {
      return true;
    }
  }
  return false;
}

function shareRedirect(path) {
  return Response.redirect(new URL(path, self.location.origin).href, 303);
}

async function handleShareTargetPost(request) {
  if (isCrossSiteShareAttempt(request)) {
    return shareRedirect("/");
  }
  const sharedAtMs = Date.now();
  try {
    const formData = await request.formData();
    const title = String(formData.get("title") || "").trim();
    const text = String(formData.get("text") || "").trim();
    const sharedUrl = String(formData.get("url") || "").trim();

    let candidates = formData.getAll("media");
    if (!candidates.length) {
      candidates = [];
      for (const val of formData.values()) {
        if (val && typeof val === "object" && typeof val.arrayBuffer === "function") {
          candidates.push(val);
        }
      }
    }

    let chosenFile = null;
    let skippedTooLarge = false;
    for (const item of candidates) {
      if (!isAllowedShareFile(item)) continue;
      if (item.size > MAX_SHARE_BYTES) {
        skippedTooLarge = true;
        continue;
      }
      chosenFile = item;
      break;
    }

    if (!title && !text && !sharedUrl && !chosenFile) {
      const reason = skippedTooLarge ? "too_large" : "empty";
      return shareRedirect(`/?share_error=${reason}`);
    }

    const shareId = `rshr_${sharedAtMs}_${Math.random().toString(36).slice(2, 8)}`;
    const cache = await caches.open(SHARE_CACHE);
    let fileMeta = null;
    if (chosenFile) {
      const mime = inferShareMime(chosenFile.name, chosenFile.type);
      const ext = mime === "application/pdf" ? "pdf" : mime === "image/jpeg" ? "jpg" : mime === "image/webp" ? "webp" : "png";
      const safeName = String(chosenFile.name || "").trim() || `shared_media.${ext}`;
      const fileKey = `/_share-cache/${shareId}/file`;
      await cache.put(
        fileKey,
        new Response(chosenFile, {
          headers: { "Content-Type": mime, "Cache-Control": "no-store" },
        }),
      );
      fileMeta = {
        key: fileKey,
        name: safeName,
        type: mime,
        size: chosenFile.size,
      };
    }

    await cache.put(
      `/_share-cache/${shareId}/meta`,
      new Response(
        JSON.stringify({
          share_id: shareId,
          shared_at_ms: sharedAtMs,
          title,
          text,
          url: sharedUrl,
          file: fileMeta,
          skipped_too_large: skippedTooLarge,
        }),
        { headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } },
      ),
    );
    return shareRedirect(`/?share_id=${encodeURIComponent(shareId)}`);
  } catch {
    return shareRedirect("/?share_error=read_failed");
  }
}

self.__TOOLBOX_SW__.extraFetchHandler = (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return false;
  if (req.method === "POST" && url.pathname === "/share-target") {
    event.respondWith(handleShareTargetPost(req));
    return true;
  }
  return false;
};
"""

router = APIRouter()


@router.post("/share-target")
def share_target_post_fallback() -> Response:
    return Response(status_code=303, headers={"Location": "/?share_error=sw_not_ready"})


@router.get("/share-target")
def share_target_get_fallback() -> Response:
    return Response(status_code=303, headers={"Location": "/"})


@router.get("/internal/context")
def internal_context(
    request: Request,
    email: str = Query(..., min_length=3),
    today: str = Query(default=""),
    cfg: Settings = Depends(get_settings),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    verify_internal_bridge_request(request, cfg.internal_context_token)
    clean_email = email.strip().lower()
    if cfg.role_for_email(clean_email) is None:
        return build_context_envelope(cfg.app_key, found=False)
    ctx = db.build_bridge_context(clean_email, today_iso=today)
    return build_context_envelope(
        cfg.app_key,
        found=ctx["found"],
        data=ctx["data"],
        highlights=ctx["highlights"],
        scope=ctx["scope"],
    )
