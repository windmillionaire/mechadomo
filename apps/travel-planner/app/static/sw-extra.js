(function initTravelSwExtra(sw) {
  "use strict";

  const UPLOAD_CACHE = "travel-plan-uploads-v1";
  sw.__TOOLBOX_SW__.offlineHeader = "X-Travel-Offline-Cache";
  sw.__TOOLBOX_SW__.cacheableApiPaths = ["/api/plan/index"];
  sw.__TOOLBOX_SW__.extraKeepCaches = [UPLOAD_CACHE];

  async function cacheTripPlan(tripId, uploadUrls) {
    const shellCache = await caches.open(sw.__TOOLBOX_SW__.shellCache);
    const dataCache = await caches.open(sw.__TOOLBOX_SW__.dataCache);
    const uploadCache = await caches.open(UPLOAD_CACHE);
    const urls = Array.isArray(uploadUrls) ? uploadUrls : [];

    await Promise.allSettled(
      ["/plan", `/plan/${encodeURIComponent(tripId)}`].map((u) =>
        fetch(u, { credentials: "same-origin" }).then((r) => {
          if (r && r.ok) return shellCache.put(u, r.clone());
        }),
      ),
    );
    await Promise.allSettled(
      ["/api/plan/index", `/api/trips/${encodeURIComponent(tripId)}/plan`].map((u) =>
        fetch(u, { credentials: "same-origin" }).then((r) => {
          if (r && r.ok) return dataCache.put(u, r.clone());
        }),
      ),
    );

    let savedUploads = 0;
    let failedUploads = 0;
    for (const u of urls) {
      try {
        const r = await fetch(u, { credentials: "same-origin" });
        if (r && r.ok) {
          await uploadCache.put(u, r.clone());
          savedUploads += 1;
        } else {
          failedUploads += 1;
        }
      } catch {
        failedUploads += 1;
      }
    }
    return { ok: true, savedUploads, failedUploads };
  }

  sw.addEventListener("message", (event) => {
    const msg = (event && event.data) || {};
    if (msg.type === "CACHE_TRIP_PLAN" && msg.tripId) {
      event.waitUntil(
        cacheTripPlan(msg.tripId, msg.uploadUrls || []).then((result) => {
          if (event.ports && event.ports[0]) {
            event.ports[0].postMessage(result);
          }
        }),
      );
    } else if (msg.type === "CLEAR_USER_CACHES") {
      event.waitUntil(caches.delete(UPLOAD_CACHE));
    }
  });

  sw.__TOOLBOX_SW__.extraFetchHandler = (event, helpers) => {
    const req = event.request;
    if (req.method !== "GET") return false;
    const url = new URL(req.url);
    if (url.origin !== sw.location.origin) return false;
    const path = url.pathname;

    if (path === "/plan" || path.startsWith("/plan/")) {
      event.respondWith(
        (async () => {
          const cache = await caches.open(helpers.cfg.shellCache);
          try {
            const resp = await helpers.fetchWithTimeout(req, 2500);
            if (!helpers.isOriginUnavailable(resp) && resp.status === 200) {
              cache.put(req, resp.clone());
              return resp;
            }
          } catch {
            // Offline or host sleeping behind Wake Portal
          }
          return (await cache.match(req)) || (await cache.match("/plan")) || fetch(req);
        })(),
      );
      return true;
    }

    if (/^\/api\/trips\/[^/]+\/plan$/.test(path)) {
      event.respondWith(
        (async () => {
          const cache = await caches.open(helpers.cfg.dataCache);
          try {
            const resp = await helpers.fetchWithTimeout(req, 3200);
            if (!helpers.isOriginUnavailable(resp) && resp.status === 200) {
              cache.put(req, resp.clone());
              return resp;
            }
            if (resp && (resp.status === 401 || resp.status === 403)) {
              return resp;
            }
          } catch {
            // Offline or sleeping
          }
          const cached = await cache.match(req);
          if (cached) {
            const headers = new Headers(cached.headers);
            headers.set("X-Travel-Offline-Cache", "1");
            return new Response(cached.body, {
              status: cached.status,
              statusText: cached.statusText,
              headers,
            });
          }
          return new Response(
            JSON.stringify({ detail: "Offline and no saved trip plan in cache yet." }),
            {
              status: 503,
              headers: {
                "Content-Type": "application/json",
                "X-Travel-Offline-Cache": "miss",
              },
            },
          );
        })(),
      );
      return true;
    }

    if (/^\/api\/trips\/[^/]+\/uploads\/[^/]+$/.test(path)) {
      event.respondWith(
        (async () => {
          const cache = await caches.open(UPLOAD_CACHE);
          try {
            const resp = await fetch(req);
            if (resp && resp.ok) {
              const existing = await cache.match(req);
              if (existing) cache.put(req, resp.clone());
              return resp;
            }
          } catch {
            // Offline
          }
          const cached = await cache.match(req);
          if (cached) return cached;
          return new Response("Offline: attachment was not saved for offline viewing.", {
            status: 503,
            headers: { "Content-Type": "text/plain" },
          });
        })(),
      );
      return true;
    }

    return false;
  };
})(/** @type {ServiceWorkerGlobalScope & { __TOOLBOX_SW__: any }} */ (/** @type {unknown} */ (self)));
