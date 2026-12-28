/* Service Worker for Health Tracker hybrid desktop + mobile PWA.
 * - Resilient to BOTH offline mode AND sleeping host servers (Cloudflare 530 or 302 -> Wake Hub).
 * - Handles Web Push notifications (Android Chrome, Desktop, and iOS 16.4+ Home Screen PWA).
 * - Handles Android Web Share Target (POST /share-target) locally with exact share-time timestamps.
 */
const SHELL_CACHE = "health-tracker-shell-v36";
const DATA_CACHE = "health-tracker-data-v1";
const SHARE_CACHE = "health-tracker-share-v1";
const MAX_SHARE_FILES = 10;
const MAX_SHARE_BYTES = 12 * 1024 * 1024;
const ALLOWED_SHARE_IMG_RE = /\.(png|jpe?g|webp|gif|heic|heif)$/i;

const SHELL_ASSETS = [
  "/",
  "/manifest.json",
  "/static/icon.svg",
  "/static/icon-192.png",
  "/static/icon-512.png",
  "/static/badge-96.png",
  "/static/styles.css?v=28",
  "/static/markdown.js?v=3",
  "/static/offline_queue.js?v=2",
  "/static/charts.js?v=4",
  "/static/app.js?v=26",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(SHELL_ASSETS)).then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  const keep = new Set([SHELL_CACHE, DATA_CACHE, SHARE_CACHE]);
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => !keep.has(k)).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("message", (event) => {
  const msg = event.data || {};
  if (msg.type === "CLEAR_USER_CACHES") {
    event.waitUntil(Promise.all([caches.delete(DATA_CACHE), caches.delete(SHARE_CACHE)]));
  }
});

// ── Web Push Notification Display & Tap Routing ──────────────────────────────

self.addEventListener("push", (event) => {
  // Always display a visible notification (strictly required by iOS Safari & Chrome userVisibleOnly)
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

  event.waitUntil(self.registration.showNotification(String(data.title || "Health Tracker"), options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const rawUrl = (event.notification.data && event.notification.data.url) || "/#tab=today&checkin=1";
  const targetUrl = new URL(rawUrl, self.location.origin).href;
  const wantsCheckin = rawUrl.includes("checkin=1");

  event.waitUntil((async () => {
    const windowClients = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of windowClients) {
      if (client.url.startsWith(self.location.origin)) {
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
    if (self.clients.openWindow) {
      await self.clients.openWindow(targetUrl);
    }
  })());
});

self.addEventListener("pushsubscriptionchange", (event) => {
  event.waitUntil((async () => {
    try {
      let sub = event.newSubscription || null;
      if (!sub) {
        const appServerKey = event.oldSubscription?.options?.applicationServerKey;
        if (!appServerKey) return;
        sub = await self.registration.pushManager.subscribe({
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
  })());
});

// ── Android Web Share Target (Image Screenshots -> Omni-Log) ─────────────────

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
    return shareRedirect("/#tab=today");
  }

  // Stamp the exact device-local moment of sharing (not when the app later wakes/reads/syncs).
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
          headers: {
            "Content-Type": mime,
            "Cache-Control": "no-store",
          },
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
        headers: {
          "Content-Type": "application/json",
          "Cache-Control": "no-store",
        },
      }),
    );

    return shareRedirect(`/?share_id=${encodeURIComponent(shareId)}#tab=today`);
  } catch {
    return shareRedirect("/?share_error=read_failed#tab=today");
  }
}

// ── Wake-Portal-Aware Offline Caching ────────────────────────────────────────

async function fetchWithTimeout(request, timeoutMs = 2800) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(request, { redirect: "manual", signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

function isOriginUnavailable(resp) {
  if (!resp) return true;
  if (resp.type === "opaqueredirect") return true;
  if (resp.status === 530 || resp.status >= 500 || resp.status === 0) return true;
  return false;
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (req.method === "POST" && url.pathname === "/share-target") {
    event.respondWith(handleShareTargetPost(req));
    return;
  }

  if (req.method !== "GET") return;

  const path = url.pathname;
  if (path === "/healthz" || path.startsWith("/_toolbox/")) return;

  // 1. App shell & static assets (network-first with fast timeout, fallback to cached shell)
  if (path === "/" || path === "/manifest.json" || path.startsWith("/static/")) {
    event.respondWith((async () => {
      const cache = await caches.open(SHELL_CACHE);
      const cacheKey = path === "/" ? "/" : req;
      try {
        const resp = await fetchWithTimeout(req, 2800);
        if (!isOriginUnavailable(resp) && resp.status === 200) {
          cache.put(cacheKey, resp.clone());
          return resp;
        }
      } catch {
        // Offline or asleep
      }
      const cached =
        (path === "/" ? await cache.match("/") : null) ||
        (await cache.match(req)) ||
        (await cache.match(req, { ignoreSearch: true }));
      if (cached) return cached;
      return fetch(req);
    })());
    return;
  }

  // 2. Read-only dashboard/entries cache for quick view while host server is asleep
  if (
    path === "/api/dashboard" ||
    path === "/api/entries" ||
    path === "/api/vitals" ||
    path === "/api/meds" ||
    path === "/api/labs" ||
    path === "/api/interventions" ||
    path === "/api/protocols"
  ) {
    event.respondWith((async () => {
      const cache = await caches.open(DATA_CACHE);
      try {
        const resp = await fetchWithTimeout(req, 3200);
        if (!isOriginUnavailable(resp) && resp.status === 200) {
          cache.put(req, resp.clone());
          return resp;
        }
        if (resp && (resp.status === 401 || resp.status === 403)) {
          return resp;
        }
      } catch {
        // Offline or asleep
      }
      const cached = await cache.match(req);
      if (cached) {
        const headers = new Headers(cached.headers);
        headers.set("X-Health-Offline-Cache", "1");
        return new Response(cached.body, {
          status: cached.status,
          statusText: cached.statusText,
          headers,
        });
      }
      return new Response(
        JSON.stringify({ error: "Server asleep or offline; quick-log items will queue locally.", offline: true }),
        { status: 503, headers: { "Content-Type": "application/json", "X-Health-Offline-Cache": "miss" } },
      );
    })());
  }
});
