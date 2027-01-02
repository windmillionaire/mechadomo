(function initMemorySwExtra(sw) {
  "use strict";

  // Mobile PWA Web Share Target (text / URL / photo -> Add Card dialog)
  const SHARE_CACHE = "memory-share-v1";
  const MAX_SHARE_BYTES = 12 * 1024 * 1024;
  const ALLOWED_IMG_RE = /\.(png|jpe?g|webp|gif|heic|heif|bmp|avif)$/i;

  sw.__TOOLBOX_SW__.extraKeepCaches = [SHARE_CACHE];

  sw.addEventListener("message", (event) => {
    const msg = (event && event.data) || {};
    if (msg.type === "CLEAR_USER_CACHES") {
      event.waitUntil(caches.delete(SHARE_CACHE));
    }
  });

  function isCrossSiteShareAttempt(request) {
    if (request.mode !== "navigate") return true;
    const secFetchSite = String(request.headers.get("sec-fetch-site") || "").toLowerCase();
    if (secFetchSite === "cross-site") return true;
    const ref = String(request.referrer || "").trim();
    if (ref) {
      try {
        if (new URL(ref).origin !== sw.location.origin) return true;
      } catch {
        return true;
      }
    }
    return false;
  }

  function inferMime(name, rawType) {
    const t = String(rawType || "").toLowerCase().trim();
    if (t.startsWith("image/") && t !== "image/svg+xml") return t;
    const n = String(name || "").toLowerCase();
    if (n.endsWith(".jpg") || n.endsWith(".jpeg")) return "image/jpeg";
    if (n.endsWith(".webp")) return "image/webp";
    if (n.endsWith(".gif")) return "image/gif";
    return "image/png";
  }

  function isAllowedImage(file) {
    if (!file || typeof file !== "object" || typeof file.size !== "number" || file.size <= 0) {
      return false;
    }
    const t = String(file.type || "").toLowerCase().trim();
    const n = String(file.name || "").toLowerCase().trim();
    if (t === "image/svg+xml" || n.endsWith(".svg")) return false;
    return t.startsWith("image/") || ALLOWED_IMG_RE.test(n);
  }

  function shareRedirect(path) {
    return Response.redirect(new URL(path, sw.location.origin).href, 303);
  }

  async function handleShareTargetPost(request) {
    if (isCrossSiteShareAttempt(request)) {
      return shareRedirect("/");
    }
    try {
      const formData = await request.formData();
      const title = String(formData.get("title") || "").trim();
      const text = String(formData.get("text") || "").trim();
      const sharedUrl = String(formData.get("url") || "").trim();
      let imageFile = null;
      for (const val of formData.values()) {
        if (isAllowedImage(val) && val.size <= MAX_SHARE_BYTES) {
          imageFile = val;
          break;
        }
      }
      if (!imageFile && !title && !text && !sharedUrl) {
        return shareRedirect("/?share_error=empty");
      }
      const shareId = `mshr_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
      const cache = await caches.open(SHARE_CACHE);
      let fileMeta = null;
      if (imageFile) {
        const mime = inferMime(imageFile.name, imageFile.type);
        const fileKey = `/_share-cache/${shareId}/file`;
        await cache.put(
          fileKey,
          new Response(imageFile, {
            headers: { "Content-Type": mime, "Cache-Control": "no-store" },
          }),
        );
        fileMeta = {
          key: fileKey,
          name: String(imageFile.name || "shared-image.png"),
          type: mime,
        };
      }
      await cache.put(
        `/_share-cache/${shareId}/meta`,
        new Response(
          JSON.stringify({ share_id: shareId, title, text, url: sharedUrl, file: fileMeta }),
          { headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } },
        ),
      );
      return shareRedirect(`/?share_id=${encodeURIComponent(shareId)}`);
    } catch {
      return shareRedirect("/?share_error=read_failed");
    }
  }

  sw.__TOOLBOX_SW__.extraFetchHandler = (event) => {
    const req = event.request;
    const url = new URL(req.url);
    if (url.origin !== sw.location.origin) return false;
    if (req.method === "POST" && url.pathname === "/share-target") {
      event.respondWith(handleShareTargetPost(req));
      return true;
    }
    return false;
  };
})(self);
