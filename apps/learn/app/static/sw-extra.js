(function initLearnSwExtra(sw) {
  "use strict";

  const MEDIA_CACHE = "learn-media-v1";
  sw.__TOOLBOX_SW__.cacheableApiPaths = [
    "/api/domains",
    "/api/review/queue",
    "/api/review/insights",
    "/api/cards",
    "/api/atlas",
    "/api/shelf",
    "/api/lessons",
  ];
  sw.__TOOLBOX_SW__.extraKeepCaches = [MEDIA_CACHE];
  sw.__TOOLBOX_SW__.offlineHeader = "X-Learn-Offline-Cache";
  sw.__TOOLBOX_SW__.offlineMessage = "Learn server is currently asleep or offline.";
  sw.__TOOLBOX_SW__.extraFetchHandler = (event, ctx) => {
    const url = new URL(event.request.url);
    if (/^\/api\/lessons\/[^/]+\/media\/[^/]+$/.test(url.pathname)) {
      event.respondWith(
        caches.open(MEDIA_CACHE).then(async (cache) => {
          const hit = await cache.match(event.request);
          if (hit) return hit;
          const resp = await fetch(event.request);
          if (resp.ok) cache.put(event.request, resp.clone());
          return resp;
        }),
      );
      return true;
    }
    if (/^\/api\/lessons\/[^/]+$/.test(url.pathname)) {
      event.respondWith(
        (async () => {
          const cache = await caches.open(ctx.cfg.dataCache);
          try {
            const resp = await ctx.fetchWithTimeout(event.request);
            if (resp.ok) {
              cache.put(event.request, resp.clone());
              return resp;
            }
            if (!ctx.isOriginUnavailable(resp)) return resp;
          } catch {
            // fall through to offline cache
          }
          const cached = await cache.match(event.request);
          if (cached) {
            const headers = new Headers(cached.headers);
            headers.set("X-Learn-Offline-Cache", "1");
            return new Response(cached.body, {
              status: cached.status,
              statusText: cached.statusText,
              headers,
            });
          }
          return new Response(
            JSON.stringify({ detail: "Learn server is currently asleep or offline." }),
            { status: 503, headers: { "Content-Type": "application/json" } },
          );
        })(),
      );
      return true;
    }
    return false;
  };
  sw.addEventListener("message", (event) => {
    if (event.data && event.data.type === "CLEAR_USER_CACHES") {
      event.waitUntil(caches.delete(MEDIA_CACHE));
    }
  });
})(/** @type {ServiceWorkerGlobalScope & { __TOOLBOX_SW__: any }} */ (/** @type {unknown} */ (self)));
