(function initLanguageSwExtra(sw) {
  "use strict";

  sw.__TOOLBOX_SW__.cacheableApiPaths = [
    "/api/speak/drills",
    "/api/videos",
    "/api/profiles",
  ];
  sw.__TOOLBOX_SW__.offlineHeader = "X-Language-Offline-Cache";
  sw.__TOOLBOX_SW__.offlineMessage = "Server asleep or offline; showing cached Language Lab data.";
})(/** @type {ServiceWorkerGlobalScope & { __TOOLBOX_SW__: any }} */ (/** @type {unknown} */ (self)));
