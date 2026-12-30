(function initLanguageSwExtra(sw) {
  "use strict";

  sw.__TOOLBOX_SW__.cacheableApiPaths = [
    "/api/review/queue",
    "/api/cards",
    "/api/speak/drills",
    "/api/videos",
    "/api/profiles",
  ];
  sw.__TOOLBOX_SW__.extraKeepCaches = ["language-data-audio-v1"];
  sw.__TOOLBOX_SW__.offlineHeader = "X-Language-Offline-Cache";
  sw.__TOOLBOX_SW__.offlineMessage = "Server asleep or offline; review grades will queue locally.";
  sw.__TOOLBOX_SW__.extraFetchHandler = function handleLanguageTtsCache(event) {
    const req = event.request;
    if (req.method !== "GET") return false;
    const url = new URL(req.url);
    if (url.origin !== sw.location.origin || !url.pathname.startsWith("/api/tts/card/")) {
      return false;
    }
    event.respondWith((async () => {
      const cache = await caches.open("language-data-audio-v1");
      const cached = await cache.match(req);
      if (cached) return cached;
      try {
        const resp = await fetch(req);
        if (resp && resp.status === 200) cache.put(req, resp.clone());
        return resp;
      } catch {
        return new Response(JSON.stringify({ error: "Audio unavailable offline." }), {
          status: 503,
          headers: { "Content-Type": "application/json" },
        });
      }
    })());
    return true;
  };
})(/** @type {ServiceWorkerGlobalScope & { __TOOLBOX_SW__: any }} */ (/** @type {unknown} */ (self)));
