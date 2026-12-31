(function initWakeHubSwExtra(sw) {
  "use strict";

  // ── Mobile Web Share Target (Screenshots & Notes -> /feedback Add Issue) ──
  const SHARE_CACHE = "wake-hub-share-v1";
  const MAX_SHARE_FILES = 4;
  const MAX_SHARE_BYTES = 12 * 1024 * 1024;
  const ALLOWED_SHARE_IMG_RE = /\.(png|jpe?g|webp|gif|heic|heif|bmp|avif)$/i;

  sw.__TOOLBOX_SW__.extraKeepCaches = [SHARE_CACHE];
  sw.__TOOLBOX_SW__.shellTimeoutMs = 5000;

  sw.addEventListener("message", (event) => {
    const msg = (event && event.data) || {};
    if (msg.type === "CLEAR_USER_CACHES") {
      event.waitUntil(caches.delete(SHARE_CACHE));
    }
  });

  function inferImageMime(name, rawType) {
    const t = String(rawType || "").toLowerCase().trim();
    if (t.startsWith("image/") && t !== "image/svg+xml") return t;
    const n = String(name || "").toLowerCase();
    if (n.endsWith(".jpg") || n.endsWith(".jpeg")) return "image/jpeg";
    if (n.endsWith(".webp")) return "image/webp";
    if (n.endsWith(".gif")) return "image/gif";
    if (n.endsWith(".heic")) return "image/heic";
    if (n.endsWith(".heif")) return "image/heif";
    if (n.endsWith(".bmp")) return "image/bmp";
    if (n.endsWith(".avif")) return "image/avif";
    return "image/png";
  }

  function isAllowedImageFile(file) {
    if (!file || typeof file !== "object" || typeof file.size !== "number" || file.size <= 0) {
      return false;
    }
    const type = String(file.type || "").toLowerCase().trim();
    const name = String(file.name || "").toLowerCase().trim();
    if (type === "image/svg+xml" || name.endsWith(".svg")) {
      return false;
    }
    return type.startsWith("image/") || ALLOWED_SHARE_IMG_RE.test(name);
  }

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

  function shareRedirect(path) {
    return Response.redirect(new URL(path, sw.location.origin).href, 303);
  }

  async function handleShareTargetPost(request) {
    if (isCrossSiteShareAttempt(request)) {
      return shareRedirect("/feedback");
    }
    const sharedAtMs = Date.now();
    try {
      const formData = await request.formData();
      const title = String(formData.get("title") || "").trim();
      const text = String(formData.get("text") || "").trim();
      const sharedUrl = String(formData.get("url") || "").trim();

      let candidates = formData.getAll("screenshots");
      if (!candidates.length) {
        candidates = [];
        for (const val of formData.values()) {
          if (val && typeof val === "object" && typeof val.arrayBuffer === "function") {
            candidates.push(val);
          }
        }
      }

      const accepted = [];
      let skippedTooLarge = 0;
      let truncatedCount = 0;
      for (const item of candidates) {
        if (!isAllowedImageFile(item)) continue;
        if (item.size > MAX_SHARE_BYTES) {
          skippedTooLarge += 1;
          continue;
        }
        if (accepted.length >= MAX_SHARE_FILES) {
          truncatedCount += 1;
          continue;
        }
        accepted.push(item);
      }

      if (!accepted.length && !title && !text && !sharedUrl) {
        const reason = skippedTooLarge > 0 ? "too_large" : "no_image";
        return shareRedirect(`/feedback?share_error=${reason}`);
      }

      const shareId = `fbshr_${sharedAtMs}_${Math.random().toString(36).slice(2, 8)}`;
      const cache = await caches.open(SHARE_CACHE);
      const fileMeta = [];
      for (let i = 0; i < accepted.length; i += 1) {
        const file = accepted[i];
        const mime = inferImageMime(file.name, file.type);
        const ext =
          mime === "image/jpeg"
            ? "jpg"
            : mime === "image/webp"
              ? "webp"
              : mime === "image/gif"
                ? "gif"
                : "png";
        const safeName = String(file.name || "").trim() || `shared_screenshot_${i + 1}.${ext}`;
        const fileKey = `/_share-cache/${shareId}/file/${i}`;
        await cache.put(
          fileKey,
          new Response(file, {
            headers: { "Content-Type": mime, "Cache-Control": "no-store" },
          }),
        );
        fileMeta.push({
          key: fileKey,
          name: safeName,
          type: mime,
          size: file.size,
          last_modified:
            Number.isFinite(file.lastModified) && file.lastModified > 0
              ? file.lastModified
              : sharedAtMs,
        });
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
            file_count: fileMeta.length,
            skipped_too_large: skippedTooLarge,
            truncated_count: truncatedCount,
            files: fileMeta,
          }),
          { headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } },
        ),
      );

      return shareRedirect(`/feedback?share_id=${encodeURIComponent(shareId)}`);
    } catch {
      return shareRedirect("/feedback?share_error=read_failed");
    }
  }

  sw.__TOOLBOX_SW__.extraFetchHandler = (event, helpers) => {
    const req = event.request;
    const url = new URL(req.url);
    if (url.origin !== sw.location.origin) return false;
    if (req.method === "POST" && url.pathname === "/share-target") {
      event.respondWith(handleShareTargetPost(req));
      return true;
    }
    if (req.method === "GET" && (url.pathname === "/feedback" || url.pathname === "/admin")) {
      event.respondWith(
        (async () => {
          const cache = await caches.open(helpers.cfg.shellCache);
          try {
            const resp = await helpers.fetchWithTimeout(req, helpers.cfg.shellTimeoutMs);
            if (!helpers.isOriginUnavailable(resp) && resp.status === 200) {
              cache.put(url.pathname, resp.clone());
              return resp;
            }
          } catch {
            // Offline or transient timeout — fall back to cached shell page
          }
          const cached =
            (await cache.match(url.pathname)) || (await cache.match(req, { ignoreSearch: true }));
          if (cached) return cached;
          return fetch(req);
        })(),
      );
      return true;
    }
    return false;
  };
})(/** @type {ServiceWorkerGlobalScope & { __TOOLBOX_SW__: any }} */ (/** @type {unknown} */ (self)));
