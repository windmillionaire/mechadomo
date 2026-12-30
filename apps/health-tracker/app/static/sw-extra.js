(function initHealthSwExtra(sw) {
  "use strict";

  const SHARE_CACHE = "health-tracker-share-v1";
  const MAX_SHARE_FILES = 10;
  const MAX_SHARE_BYTES = 12 * 1024 * 1024;
  const ALLOWED_SHARE_IMG_RE = /\.(png|jpe?g|webp|gif|heic|heif)$/i;

  sw.__TOOLBOX_SW__.cacheableApiPaths = [
    "/api/dashboard",
    "/api/entries",
    "/api/vitals",
    "/api/meds",
    "/api/labs",
    "/api/interventions",
    "/api/protocols",
  ];
  sw.__TOOLBOX_SW__.extraKeepCaches = [SHARE_CACHE];
  sw.__TOOLBOX_SW__.offlineHeader = "X-Health-Offline-Cache";
  sw.__TOOLBOX_SW__.offlineMessage = "Server asleep or offline; quick-log items will queue locally.";

  sw.addEventListener("message", (event) => {
    const msg = (event && event.data) || {};
    if (msg.type === "CLEAR_USER_CACHES") {
      event.waitUntil(caches.delete(SHARE_CACHE));
    }
  });

  // ── Web Push Notification Display & Tap Routing ────────────────────────────

  sw.addEventListener("push", (event) => {
    let data = {
      title: "Health Tracker",
      body: "Tap for today's rundown & energy check-in.",
      url: "/#tab=today&checkin=1",
      tag: "health-reminder",
      icon: "/static/icon-192.png",
      badge: "/static/badge-96.png",
      rule_id: "evening",
    };
    if (event.data) {
      try {
        const parsed = event.data.json();
        if (parsed && typeof parsed === "object") {
          data = { ...data, ...parsed };
        }
      } catch {
        try {
          const txt = event.data.text();
          if (txt) data.body = txt;
        } catch {
          /* use default */
        }
      }
    }
    const options = {
      body: String(data.body || ""),
      icon: String(data.icon || "/static/icon-192.png"),
      badge: String(data.badge || "/static/badge-96.png"),
      tag: String(data.tag || "health-reminder"),
      renotify: true,
      data: {
        url: String(data.url || "/#tab=today&checkin=1"),
        rule_id: String(data.rule_id || ""),
      },
    };
    event.waitUntil(sw.registration.showNotification(String(data.title || "Health Tracker"), options));
  });

  sw.addEventListener("notificationclick", (event) => {
    event.notification.close();
    const rawUrl = (event.notification.data && event.notification.data.url) || "/#tab=today&checkin=1";
    const targetUrl = new URL(rawUrl, sw.location.origin).href;
    const wantsCheckin = rawUrl.includes("checkin=1");

    event.waitUntil((async () => {
      const windowClients = await sw.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const client of windowClients) {
        if (client.url.startsWith(sw.location.origin)) {
          try {
            await client.focus();
            client.postMessage({
              type: wantsCheckin ? "OPEN_DAILY_CHECKIN" : "OPEN_URL",
              url: targetUrl,
            });
            return;
          } catch {
            // Fall through to openWindow
          }
        }
      }
      if (sw.clients.openWindow) {
        await sw.clients.openWindow(targetUrl);
      }
    })());
  });

  sw.__TOOLBOX_SW__.onPushSubscriptionChange = async (event) => {
    try {
      let sub = event.newSubscription || null;
      if (!sub) {
        const appServerKey = event.oldSubscription?.options?.applicationServerKey;
        if (!appServerKey) return;
        sub = await sw.registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: appServerKey,
        });
      }
      const json = sub.toJSON();
      if (!json?.endpoint || !json?.keys?.p256dh || !json?.keys?.auth) return;
      await fetch("/api/push/subscribe", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          endpoint: json.endpoint,
          p256dh: json.keys.p256dh,
          auth: json.keys.auth,
          device_label: "PWA (auto-refreshed)",
        }),
      });
    } catch {
      /* app will also self-heal on next open */
    }
  };

  // ── Android Web Share Target (Image Screenshots -> Omni-Log) ───────────────

  function formatLocalIsoDate(d) {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function formatLocalIsoDatetime(d) {
    return `${formatLocalIsoDate(d)}T${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }

  function inferImageMime(name, rawType) {
    const t = String(rawType || "").toLowerCase().trim();
    if (t.startsWith("image/")) return t;
    const n = String(name || "").toLowerCase();
    if (n.endsWith(".jpg") || n.endsWith(".jpeg")) return "image/jpeg";
    if (n.endsWith(".webp")) return "image/webp";
    if (n.endsWith(".gif")) return "image/gif";
    if (n.endsWith(".heic")) return "image/heic";
    if (n.endsWith(".heif")) return "image/heif";
    return "image/png";
  }

  function isAllowedImageFile(file) {
    if (!file || typeof file !== "object" || typeof file.size !== "number" || file.size <= 0) {
      return false;
    }
    const type = String(file.type || "").toLowerCase();
    const name = String(file.name || "");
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
      return shareRedirect("/#tab=today");
    }
    const sharedAt = new Date();
    const sharedAtMs = sharedAt.getTime();
    const sharedAtIso = sharedAt.toISOString();
    const localDate = formatLocalIsoDate(sharedAt);
    const occurredAt = formatLocalIsoDatetime(sharedAt);
    try {
      const formData = await request.formData();
      let candidates = formData.getAll("images");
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
      if (!accepted.length) {
        const reason = skippedTooLarge > 0 ? "too_large" : "no_image";
        return shareRedirect(`/?share_error=${reason}#tab=today`);
      }
      const shareId = `shr_${sharedAtMs}_${Math.random().toString(36).slice(2, 8)}`;
      const cache = await caches.open(SHARE_CACHE);
      const fileMeta = [];
      for (let i = 0; i < accepted.length; i += 1) {
        const file = accepted[i];
        const mime = inferImageMime(file.name, file.type);
        const ext = mime === "image/jpeg" ? "jpg" : mime === "image/webp" ? "webp" : "png";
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
          last_modified: Number.isFinite(file.lastModified) && file.lastModified > 0 ? file.lastModified : sharedAtMs,
        });
      }
      const payloadMeta = {
        share_id: shareId,
        shared_at_ms: sharedAtMs,
        shared_at_iso: sharedAtIso,
        local_date: localDate,
        occurred_at: occurredAt,
        file_count: fileMeta.length,
        skipped_too_large: skippedTooLarge,
        truncated_count: truncatedCount,
        files: fileMeta,
      };
      await cache.put(
        `/_share-cache/${shareId}/meta`,
        new Response(JSON.stringify(payloadMeta), {
          headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
        }),
      );
      return shareRedirect(`/?share_id=${encodeURIComponent(shareId)}#tab=today`);
    } catch {
      return shareRedirect("/?share_error=read_failed#tab=today");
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
})(/** @type {ServiceWorkerGlobalScope & { __TOOLBOX_SW__: any }} */ (/** @type {unknown} */ (self)));
