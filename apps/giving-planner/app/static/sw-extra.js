(function initGivingSwExtra(sw) {
  "use strict";

  sw.__TOOLBOX_SW__.cacheableApiPaths = [
    "/api/bootstrap",
    "/api/me",
    "/api/overview",
    "/api/orgs",
    "/api/grants",
    "/api/contributions",
    "/api/causes",
    "/api/slates",
  ];
  sw.__TOOLBOX_SW__.offlineHeader = "X-Giving-Offline-Cache";
  sw.__TOOLBOX_SW__.offlineMessage = "Server asleep or offline; cached giving data unavailable.";
  sw.__TOOLBOX_SW__.extraFetchHandler = function givingExtraFetch(event, helpers) {
    const req = event.request;
    if (req.method !== "GET") return false;
    const url = new URL(req.url);
    if (url.origin !== sw.location.origin) return false;
    const path = url.pathname;
    const cfg = helpers.cfg;

    if (path.startsWith("/orgs/")) {
      event.respondWith(
        (async function handleOrgRoute() {
          const cache = await caches.open(cfg.shellCache);
          try {
            const resp = await helpers.fetchWithTimeout(req, cfg.shellTimeoutMs);
            if (!helpers.isOriginUnavailable(resp) && resp.status === 200) {
              cache.put("/", resp.clone());
              return resp;
            }
          } catch {
            // Offline or sleeping behind Wake Portal
          }
          const cached = (await cache.match("/")) || (await cache.match(req));
          if (cached) return cached;
          return fetch(req);
        })(),
      );
      return true;
    }

    if (path.startsWith("/api/orgs/") && path.split("/").length === 4) {
      event.respondWith(
        (async function handleOrgApi() {
          const cache = await caches.open(cfg.dataCache);
          try {
            const resp = await helpers.fetchWithTimeout(req, cfg.apiTimeoutMs);
            if (!helpers.isOriginUnavailable(resp) && resp.status === 200) {
              cache.put(req, resp.clone());
              return resp;
            }
            if (resp && (resp.status === 401 || resp.status === 403 || resp.status === 404)) {
              return resp;
            }
          } catch {
            // Offline or sleeping behind Wake Portal
          }
          const cached = await cache.match(req);
          if (cached) {
            const headers = new Headers(cached.headers);
            headers.set(cfg.offlineHeader, "1");
            return new Response(cached.body, {
              status: cached.status,
              statusText: cached.statusText,
              headers: headers,
            });
          }
          return new Response(
            JSON.stringify({ detail: cfg.offlineMessage, offline: true }),
            {
              status: 503,
              headers: {
                "Content-Type": "application/json",
                [cfg.offlineHeader]: "miss",
              },
            },
          );
        })(),
      );
      return true;
    }

    return false;
  };
})(/** @type {ServiceWorkerGlobalScope & { __TOOLBOX_SW__: any }} */ (/** @type {unknown} */ (self)));
