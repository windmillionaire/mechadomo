/* Personal Toolbox Shared UI Chassis — Wake-Portal-Aware Offline Service Worker Runtime */
/* Classic Worker script (loaded via importScripts from generated /sw.js). */

/** @param {ServiceWorkerGlobalScope} globalScope */
(function initToolboxSwRuntime(globalScope) {
  "use strict";

  async function fetchWithTimeout(request, timeoutMs) {
    const limit = typeof timeoutMs === "number" && timeoutMs > 0 ? timeoutMs : 2800;
    const controller = new AbortController();
    const timer = setTimeout(function onTimeout() {
      controller.abort();
    }, limit);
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

  async function clearUserCaches(dataCache, appKey) {
    const prefix = appKey ? String(appKey) + "-data-" : "-data-";
    const keys = await caches.keys();
    await Promise.all(
      keys
        .filter(function matchKey(k) {
          return k === dataCache || k.indexOf(prefix) !== -1;
        })
        .map(function delKey(k) {
          return caches.delete(k);
        }),
    );
  }

  function init(config) {
    globalScope.__TOOLBOX_SW_INITIALIZED__ = true;
    const cfg = Object.assign(
      {
        appKey: "toolbox",
        shellCache: "toolbox-shell-v1",
        dataCache: "toolbox-data-v1",
        uiPrefix: "/_toolbox/ui",
        staticPrefix: "/static",
        appStaticHash: "",
        uiAssets: [],
        extraPrecache: [],
        cacheableApiPaths: [],
        extraKeepCaches: [],
        offlineHeader: "X-Toolbox-Offline-Cache",
        offlineMessage: "Server asleep or offline; cached data unavailable.",
        shellTimeoutMs: 2800,
        apiTimeoutMs: 3200,
        autoSkipWaiting: false,
        enablePush: false,
        pushDefaultTitle: "",
        pushDefaultUrl: "/",
        pushDefaultBadge: "/icon.svg",
        pushDefaultIcon: "",
        pushRuleIcons: null,
        pushDefaultTag: "",
        extraFetchHandler: null,
        onPushSubscriptionChange: null,
      },
      config || {},
    );

    const uiPrefix = String(cfg.uiPrefix || "/_toolbox/ui").replace(/\/+$/, "");
    const versionedUiPrefix = uiPrefix + "/v/";
    const staticPrefix = String(cfg.staticPrefix || "/static").replace(/\/+$/, "");
    const versionedStaticPrefix = staticPrefix ? staticPrefix + "/v/" : "";
    const cacheableSet = new Set(cfg.cacheableApiPaths || []);
    const keepSet = new Set([cfg.shellCache, cfg.dataCache].concat(cfg.extraKeepCaches || []));

    globalScope.addEventListener("install", function onInstall(/** @type {ExtendableEvent} */ event) {
      const uiAssets = Array.isArray(cfg.uiAssets) ? cfg.uiAssets : [];
      const extraAssets = Array.isArray(cfg.extraPrecache) ? cfg.extraPrecache : [];
      const allAssets = Array.from(new Set(uiAssets.concat(extraAssets)));
      event.waitUntil(
        caches
          .open(cfg.shellCache)
          .then(function precacheAll(cache) {
            return Promise.allSettled(
              allAssets.map(function addOne(assetUrl) {
                return cache.add(assetUrl);
              }),
            );
          })
          .then(function maybeSkip() {
            if (cfg.autoSkipWaiting === true) {
              return globalScope.skipWaiting();
            }
            return undefined;
          }),
      );
    });

    globalScope.addEventListener("activate", function onActivate(/** @type {ExtendableEvent} */ event) {
      event.waitUntil(
        caches
          .keys()
          .then(function pruneOld(keys) {
            return Promise.all(
              keys
                .filter(function isOld(k) {
                  return !keepSet.has(k);
                })
                .map(function delOld(k) {
                  return caches.delete(k);
                }),
            );
          })
          .then(function claimClients() {
            return globalScope.clients.claim();
          }),
      );
    });

    globalScope.addEventListener("message", function onMessage(/** @type {ExtendableMessageEvent} */ event) {
      const msg = (event && event.data) || {};
      if (msg.type === "CLEAR_USER_CACHES") {
        event.waitUntil(clearUserCaches(cfg.dataCache, cfg.appKey));
      } else if (msg.type === "SKIP_WAITING") {
        event.waitUntil(globalScope.skipWaiting());
      }
    });

    if (cfg.enablePush === true) {
      const ruleIcons =
        cfg.pushRuleIcons && typeof cfg.pushRuleIcons === "object" ? cfg.pushRuleIcons : {};
      const precachedByBasename = {};
      const registerPrecachedIcon = function registerPrecachedIcon(url) {
        const clean = String(url || "").trim();
        if (!clean) return;
        const slashIdx = clean.lastIndexOf("/");
        const baseName = slashIdx >= 0 ? clean.slice(slashIdx + 1) : clean;
        if (baseName) precachedByBasename[baseName] = clean;
      };
      registerPrecachedIcon(cfg.pushDefaultIcon);
      Object.keys(ruleIcons).forEach(function regKey(k) {
        registerPrecachedIcon(ruleIcons[k]);
      });

      const resolvePushIcon = function resolvePushIcon(data) {
        const explicitRaw = String(data.icon || "").trim();
        if (explicitRaw) {
          const lowerExplicit = explicitRaw.toLowerCase();
          if (ruleIcons[lowerExplicit]) {
            return String(ruleIcons[lowerExplicit]);
          }
          const slashIdx = explicitRaw.lastIndexOf("/");
          const baseName = slashIdx >= 0 ? explicitRaw.slice(slashIdx + 1) : explicitRaw;
          if (baseName && precachedByBasename[baseName]) {
            return precachedByBasename[baseName];
          }
          return explicitRaw;
        }
        const ruleId = String(data.rule_id || "").trim().toLowerCase();
        if (ruleId && ruleId !== "test" && ruleIcons[ruleId]) {
          return String(ruleIcons[ruleId]);
        }
        const tag = String(data.tag || "").trim().toLowerCase();
        if (tag) {
          const tokens = tag.split(/[^a-z0-9]+/);
          for (let i = 0; i < tokens.length; i += 1) {
            const tok = tokens[i];
            if (tok && ruleIcons[tok]) {
              return String(ruleIcons[tok]);
            }
          }
        }
        if (ruleId && ruleIcons[ruleId]) {
          return String(ruleIcons[ruleId]);
        }
        return String(cfg.pushDefaultIcon || "").trim();
      };

      globalScope.addEventListener("push", function onPush(/** @type {PushEvent} */ event) {
        const defaultTitle = String(cfg.pushDefaultTitle || cfg.appKey || "Mechadomo");
        const defaultUrl = String(cfg.pushDefaultUrl || "/");
        const defaultBadge = String(cfg.pushDefaultBadge || "/icon.svg");
        const defaultTag = String(
          cfg.pushDefaultTag || (cfg.appKey ? String(cfg.appKey) + "-reminder" : "toolbox-reminder"),
        );

        let data = {
          title: defaultTitle,
          body: "",
          url: defaultUrl,
          tag: defaultTag,
          badge: defaultBadge,
          rule_id: "",
          icon: "",
        };

        if (event && event.data) {
          try {
            const parsed = event.data.json();
            if (parsed && typeof parsed === "object") {
              data = Object.assign({}, data, parsed);
            }
          } catch {
            try {
              const txt = event.data.text();
              if (txt) data.body = txt;
            } catch {
              // keep defaults
            }
          }
        }

        const options = {
          body: String(data.body || ""),
          badge: String(data.badge || defaultBadge),
          tag: String(data.tag || defaultTag),
          renotify: true,
          data: {
            url: String(data.url || defaultUrl),
            rule_id: String(data.rule_id || ""),
          },
        };
        const resolvedIcon = resolvePushIcon(data);
        if (resolvedIcon) {
          options.icon = resolvedIcon;
        }

        event.waitUntil(
          globalScope.registration.showNotification(String(data.title || defaultTitle), options),
        );
      });

      globalScope.addEventListener(
        "notificationclick",
        function onNotificationClick(/** @type {NotificationEvent} */ event) {
          event.notification.close();
          const notifData = event.notification && event.notification.data;
          const rawUrl = (notifData && notifData.url) || String(cfg.pushDefaultUrl || "/");
          const targetUrl = new URL(rawUrl, globalScope.location.origin).href;
          const wantsCheckin = String(rawUrl).indexOf("checkin=1") !== -1;

          event.waitUntil(
            (async function focusOrOpenWindow() {
              const windowClients = await globalScope.clients.matchAll({
                type: "window",
                includeUncontrolled: true,
              });
              for (let i = 0; i < windowClients.length; i += 1) {
                const client = windowClients[i];
                if (
                  client &&
                  typeof client.url === "string" &&
                  client.url.startsWith(globalScope.location.origin)
                ) {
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
              if (globalScope.clients.openWindow) {
                await globalScope.clients.openWindow(targetUrl);
              }
            })(),
          );
        },
      );
    }

    globalScope.addEventListener("pushsubscriptionchange", function onPushSubChange(/** @type {PushSubscriptionChangeEvent} */ event) {
      if (typeof cfg.onPushSubscriptionChange === "function") {
        event.waitUntil(Promise.resolve(cfg.onPushSubscriptionChange(event)));
        return;
      }
      if (cfg.enablePush === true) {
        event.waitUntil(
          (async function autoResubscribeAndNotify() {
            let newEndpoint = "";
            try {
              let sub = event.newSubscription || null;
              if (!sub) {
                const appServerKey =
                  event.oldSubscription &&
                  event.oldSubscription.options &&
                  event.oldSubscription.options.applicationServerKey;
                if (appServerKey && globalScope.registration && globalScope.registration.pushManager) {
                  sub = await globalScope.registration.pushManager.subscribe({
                    userVisibleOnly: true,
                    applicationServerKey: appServerKey,
                  });
                }
              }
              if (sub && typeof sub.toJSON === "function") {
                const json = sub.toJSON();
                if (json && json.endpoint && json.keys && json.keys.p256dh && json.keys.auth) {
                  newEndpoint = String(json.endpoint);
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
                }
              }
            } catch {
              // App will also self-heal on next open
            }
            const clients = await globalScope.clients.matchAll({
              type: "window",
              includeUncontrolled: true,
            });
            clients.forEach(function postToClient(client) {
              client.postMessage({
                type: "TOOLBOX_PUSH_SUBSCRIPTION_CHANGED",
                oldEndpoint: event.oldSubscription ? event.oldSubscription.endpoint : "",
                newEndpoint:
                  newEndpoint || (event.newSubscription ? event.newSubscription.endpoint : ""),
              });
            });
          })(),
        );
        return;
      }
      event.waitUntil(
        globalScope.clients
          .matchAll({ type: "window", includeUncontrolled: true })
          .then(function notifyWindows(clients) {
            clients.forEach(function postToClient(client) {
              client.postMessage({
                type: "TOOLBOX_PUSH_SUBSCRIPTION_CHANGED",
                oldEndpoint: event.oldSubscription ? event.oldSubscription.endpoint : "",
                newEndpoint: event.newSubscription ? event.newSubscription.endpoint : "",
              });
            });
          }),
      );
    });

    globalScope.addEventListener("fetch", function onFetch(/** @type {FetchEvent} */ event) {
      if (typeof cfg.extraFetchHandler === "function") {
        const handled = cfg.extraFetchHandler(event, {
          cfg: cfg,
          fetchWithTimeout: fetchWithTimeout,
          isOriginUnavailable: isOriginUnavailable,
        });
        if (handled === true) return;
      }

      const req = event.request;
      if (req.method !== "GET") return;
      const url = new URL(req.url);
      if (url.origin !== globalScope.location.origin) return;

      const path = url.pathname;
      // Strict bypass for healthz, exports, and Cloudflare Worker Push API (NEVER blocks /_toolbox/ui/)
      if (path === "/healthz" || path === "/api/export" || path.startsWith("/_toolbox/push/")) {
        return;
      }

      // 1. Immutable content-hashed shared UI & app static assets -> Cache-First
      const isVersionedImmutable =
        path.startsWith(versionedUiPrefix) ||
        (versionedStaticPrefix && path.startsWith(versionedStaticPrefix));
      if (isVersionedImmutable) {
        event.respondWith(
          (async function cacheFirstImmutable() {
            const cache = await caches.open(cfg.shellCache);
            const cached = (await cache.match(req)) || (await caches.match(req));
            if (cached) return cached;
            const resp = await fetch(req);
            const cc = (resp && resp.headers && resp.headers.get("Cache-Control")) || "";
            if (
              resp &&
              !isOriginUnavailable(resp) &&
              resp.status === 200 &&
              cc.includes("immutable")
            ) {
              cache.put(req, resp.clone());
            }
            return resp;
          })(),
        );
        return;
      }

      // 2. App shell & unversioned static assets -> 2.8s Network-First with Wake-Portal offline fallback
      if (
        path === "/" ||
        path === "/manifest.json" ||
        (staticPrefix && path.startsWith(staticPrefix + "/")) ||
        path.startsWith(uiPrefix + "/")
      ) {
        event.respondWith(
          (async function networkFirstShell() {
            const cache = await caches.open(cfg.shellCache);
            try {
              const resp = await fetchWithTimeout(req, cfg.shellTimeoutMs);
              if (!isOriginUnavailable(resp) && resp.status === 200) {
                cache.put(path === "/" ? "/" : req, resp.clone());
                return resp;
              }
            } catch {
              // Offline or host sleeping behind Wake Portal
            }
            const cached =
              (await cache.match(req)) ||
              (await cache.match(req, { ignoreSearch: true })) ||
              (path === "/" ? await cache.match("/") : null);
            if (cached) return cached;
            return fetch(req);
          })(),
        );
        return;
      }

      // 3. Cacheable API GET routes -> Network-First with Wake-Portal fallback
      if (cacheableSet.has(path)) {
        event.respondWith(
          (async function networkFirstApi() {
            const cache = await caches.open(cfg.dataCache);
            try {
              const resp = await fetchWithTimeout(req, cfg.apiTimeoutMs);
              if (!isOriginUnavailable(resp) && resp.status === 200) {
                cache.put(req, resp.clone());
                return resp;
              }
              if (resp && (resp.status === 401 || resp.status === 403)) {
                return resp;
              }
            } catch {
              // Offline or host sleeping behind Wake Portal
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
      }
    });
  }

  globalScope.toolboxSw = {
    init: init,
    fetchWithTimeout: fetchWithTimeout,
    isOriginUnavailable: isOriginUnavailable,
    clearUserCaches: clearUserCaches,
  };
})(/** @type {ServiceWorkerGlobalScope} */ (/** @type {unknown} */ (typeof self !== "undefined" ? self : globalThis)));
