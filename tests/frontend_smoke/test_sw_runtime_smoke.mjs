/**
 * Layer 1 Service Worker runtime smoke suite.
 *
 * Executes the real `packages/toolbox-core/toolbox_core/ui/static/sw-runtime.js`
 * and all 6 extracted `apps/<app>/app/static/sw-extra.js` scripts inside a
 * deterministic ServiceWorkerGlobalScope VM context.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const TEST_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(TEST_DIR, "..", "..");
const SW_RUNTIME_PATH = path.join(
  REPO_ROOT,
  "packages",
  "toolbox-core",
  "toolbox_core",
  "ui",
  "static",
  "sw-runtime.js",
);

const SW_RUNTIME_SOURCE = readFileSync(SW_RUNTIME_PATH, "utf8");

function makeSwCaches() {
  const stores = new Map();

  function normalizeKey(reqOrUrl) {
    if (typeof reqOrUrl === "string") {
      return new URL(reqOrUrl, "https://app.example.test").href;
    }
    if (reqOrUrl && typeof reqOrUrl === "object" && "url" in reqOrUrl) {
      return new URL(String(reqOrUrl.url), "https://app.example.test").href;
    }
    return String(reqOrUrl);
  }

  function makeCache(name) {
    if (!stores.has(name)) stores.set(name, new Map());
    const entries = stores.get(name);
    return {
      async match(req, opts = {}) {
        const key = normalizeKey(req);
        if (entries.has(key)) return entries.get(key).clone();
        if (opts && opts.ignoreSearch) {
          const bare = key.split("?")[0];
          for (const [k, resp] of entries.entries()) {
            if (k.split("?")[0] === bare) return resp.clone();
          }
        }
        return undefined;
      },
      async put(req, resp) {
        entries.set(normalizeKey(req), resp.clone());
      },
      async add(req) {
        entries.set(normalizeKey(req), new Response(`precached:${normalizeKey(req)}`, { status: 200 }));
      },
      async delete(req) {
        return entries.delete(normalizeKey(req));
      },
      async keys() {
        return Array.from(entries.keys()).map((u) => new Request(u));
      },
    };
  }

  return {
    _stores: stores,
    async open(name) {
      return makeCache(name);
    },
    async keys() {
      return Array.from(stores.keys());
    },
    async has(name) {
      return stores.has(name);
    },
    async delete(name) {
      return stores.delete(name);
    },
    async match(req, opts = {}) {
      for (const name of stores.keys()) {
        const hit = await makeCache(name).match(req, opts);
        if (hit) return hit;
      }
      return undefined;
    },
  };
}

function createSwHarness({ appKey = "toolbox", swConfig = {}, extraSwPath = null, fetchImpl }) {
  const caches = makeSwCaches();
  const listeners = new Map();
  const notifications = [];
  const postedClientMessages = [];
  const openedWindows = [];
  let skipWaitingCalls = 0;
  let claimCalls = 0;
  const networkCalls = [];

  const mockFetch = async (input, init) => {
    const urlStr = typeof input === "string" ? input : String(input?.url || "");
    const method = String(init?.method || (typeof input === "object" && input?.method) || "GET").toUpperCase();
    networkCalls.push({ method, url: urlStr });
    if (typeof fetchImpl === "function") {
      return fetchImpl(input, init);
    }
    return new Response("ok", { status: 200 });
  };

  const baseConfig = {
    appKey,
    shellCache: `${appKey}-shell-abc123`,
    dataCache: `${appKey}-data-v1`,
    uiPrefix: "/_toolbox/ui",
    staticPrefix: "/static",
    appStaticHash: "deadbeef",
    uiAssets: ["/_toolbox/ui/v/ui123/ui.js", "/_toolbox/ui/v/ui123/url.js"],
    extraPrecache: ["/", "/manifest.json", "/static/v/deadbeef/app.js", "/static/icon.svg"],
    cacheableApiPaths: ["/api/bootstrap"],
    extraKeepCaches: [],
    shellTimeoutMs: 500,
    apiTimeoutMs: 500,
    ...swConfig,
  };

  const windowClients = [
    {
      url: "https://app.example.test/",
      async focus() {},
      postMessage(msg) {
        postedClientMessages.push(msg);
      },
    },
  ];

  const swScope = {
    SHELL_CACHE: baseConfig.shellCache,
    DATA_CACHE: baseConfig.dataCache,
    __TOOLBOX_SW__: baseConfig,
    location: new URL("https://app.example.test/sw.js"),
    caches,
    fetch: mockFetch,
    Request,
    Response,
    Headers,
    URL,
    URLSearchParams,
    FormData,
    Blob,
    File,
    AbortController,
    AbortSignal,
    setTimeout,
    clearTimeout,
    console,
    clients: {
      async claim() {
        claimCalls += 1;
      },
      async matchAll() {
        return windowClients;
      },
      async openWindow(targetUrl) {
        openedWindows.push(targetUrl);
        return null;
      },
    },
    registration: {
      async showNotification(title, options) {
        notifications.push({ title, options });
      },
      pushManager: {
        async subscribe() {
          return {
            toJSON() {
              return {
                endpoint: "https://push.example.test/sub/new",
                keys: { p256dh: "key-p256dh", auth: "key-auth" },
              };
            },
          };
        },
      },
    },
    async skipWaiting() {
      skipWaitingCalls += 1;
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
  };
  swScope.self = swScope;
  swScope.globalThis = swScope;

  const ctx = vm.createContext(swScope);
  vm.runInContext(SW_RUNTIME_SOURCE, ctx, { filename: SW_RUNTIME_PATH });

  if (extraSwPath) {
    const absExtra = path.isAbsolute(extraSwPath) ? extraSwPath : path.join(REPO_ROOT, extraSwPath);
    const extraSrc = readFileSync(absExtra, "utf8");
    vm.runInContext(extraSrc, ctx, { filename: absExtra });
  }

  assert.equal(typeof swScope.toolboxSw?.init, "function", "sw-runtime.js must expose toolboxSw.init");
  swScope.toolboxSw.init(swScope.__TOOLBOX_SW__);

  async function dispatchExtendable(type, extraProps = {}) {
    const waits = [];
    const ev = {
      ...extraProps,
      waitUntil(promise) {
        waits.push(Promise.resolve(promise));
      },
    };
    for (const fn of listeners.get(type) || []) {
      fn(ev);
    }
    await Promise.all(waits);
  }

  async function dispatchFetch(requestOrUrl, init = undefined) {
    const req =
      typeof requestOrUrl === "string"
        ? new Request(new URL(requestOrUrl, "https://app.example.test").href, init)
        : requestOrUrl;
    let responded = false;
    let responsePromise = null;
    const ev = {
      request: req,
      respondWith(promiseOrResp) {
        responded = true;
        responsePromise = Promise.resolve(promiseOrResp);
      },
    };
    for (const fn of listeners.get("fetch") || []) {
      fn(ev);
    }
    return {
      handled: responded,
      response: responsePromise ? await responsePromise : null,
    };
  }

  return {
    swScope,
    caches,
    networkCalls,
    notifications,
    postedClientMessages,
    openedWindows,
    get skipWaitingCalls() {
      return skipWaitingCalls;
    },
    get claimCalls() {
      return claimCalls;
    },
    dispatchInstall: () => dispatchExtendable("install"),
    dispatchActivate: () => dispatchExtendable("activate"),
    dispatchMessage: (data, ports = []) => dispatchExtendable("message", { data, ports }),
    dispatchPush: (payload) =>
      dispatchExtendable("push", {
        data: {
          json: () => payload,
          text: () => JSON.stringify(payload),
        },
      }),
    dispatchNotificationClick: (notification) =>
      dispatchExtendable("notificationclick", {
        notification: {
          close() {},
          ...notification,
        },
      }),
    dispatchFetch,
  };
}

test("sw-runtime.js enforces Cache-First, Network-First Wake fallback, strict bypasses, and safe lifecycle", async () => {
  let networkMode = "ok";
  const sw = createSwHarness({
    appKey: "toolbox",
    fetchImpl: async (req) => {
      const url = new URL(typeof req === "string" ? req : req.url);
      if (networkMode === "530") {
        return new Response("Host asleep", { status: 530 });
      }
      if (networkMode === "opaqueredirect") {
        return {
          type: "opaqueredirect",
          status: 0,
          ok: false,
          headers: new Headers(),
          clone() { return this; },
        };
      }
      if (networkMode === "offline") {
        throw new TypeError("Failed to fetch");
      }
      if (url.pathname.startsWith("/static/v/deadbeef/") || url.pathname.startsWith("/_toolbox/ui/v/ui123/")) {
        return new Response(`immutable:${url.pathname}`, {
          status: 200,
          headers: { "Cache-Control": "public, max-age=31536000, immutable" },
        });
      }
      if (url.pathname.startsWith("/static/v/stalehash/")) {
        return new Response("stale-asset", {
          status: 200,
          headers: { "Cache-Control": "no-cache" },
        });
      }
      if (url.pathname === "/api/bootstrap") {
        return new Response(JSON.stringify({ ok: true, source: "network" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(`fresh:${url.pathname}`, { status: 200 });
    },
  });

  // 1. Install precaches assets and does NOT unconditionally force skipWaiting()
  await sw.dispatchInstall();
  assert.equal(sw.skipWaitingCalls, 0, "install must NOT force skipWaiting() by default");

  // Seed an obsolete shell cache & verify activate prunes only obsolete caches
  await sw.caches.open("toolbox-shell-old000");
  await sw.caches.open("toolbox-data-v1");
  await sw.dispatchActivate();
  assert.equal(sw.claimCalls, 1);
  assert.equal(await sw.caches.has("toolbox-shell-old000"), false, "activate must prune obsolete shell cache");
  assert.equal(await sw.caches.has("toolbox-shell-abc123"), true, "activate must keep active shell cache");
  assert.equal(await sw.caches.has("toolbox-data-v1"), true, "activate must keep active data cache");

  // 2. SKIP_WAITING message triggers activation explicitly
  await sw.dispatchMessage({ type: "SKIP_WAITING" });
  assert.equal(sw.skipWaitingCalls, 1, "SKIP_WAITING message must call skipWaiting()");

  // 3. Versioned immutable /static/v/<hash>/* and /_toolbox/ui/v/<hash>/* serve Cache-First
  sw.networkCalls.length = 0;
  const staticMiss = await sw.dispatchFetch("/static/v/deadbeef/js/view.js");
  assert.equal(staticMiss.handled, true);
  assert.equal(await staticMiss.response.text(), "immutable:/static/v/deadbeef/js/view.js");
  assert.equal(sw.networkCalls.length, 1);

  const staticHit = await sw.dispatchFetch("/static/v/deadbeef/js/view.js");
  assert.equal(staticHit.handled, true);
  assert.equal(await staticHit.response.text(), "immutable:/static/v/deadbeef/js/view.js");
  assert.equal(sw.networkCalls.length, 1, "second /static/v/<hash>/* fetch must hit Cache-First with 0 network calls");

  const uiMiss = await sw.dispatchFetch("/_toolbox/ui/v/ui123/advisor.js");
  assert.equal(uiMiss.handled, true);
  assert.equal(await uiMiss.response.text(), "immutable:/_toolbox/ui/v/ui123/advisor.js");
  assert.equal(sw.networkCalls.length, 2);

  const uiHit = await sw.dispatchFetch("/_toolbox/ui/v/ui123/advisor.js");
  assert.equal(uiHit.handled, true);
  assert.equal(await uiHit.response.text(), "immutable:/_toolbox/ui/v/ui123/advisor.js");
  assert.equal(sw.networkCalls.length, 2, "second /_toolbox/ui/v/<hash>/* fetch must hit Cache-First with 0 network calls");

  // Stale hash with Cache-Control: no-cache must NOT poison SHELL_CACHE
  const staleResp = await sw.dispatchFetch("/static/v/stalehash/app.js");
  assert.equal(await staleResp.response.text(), "stale-asset");
  const shellCache = await sw.caches.open("toolbox-shell-abc123");
  assert.equal(
    await shellCache.match("https://app.example.test/static/v/stalehash/app.js"),
    undefined,
    "non-immutable stale hash response must not be stored in SHELL_CACHE",
  );

  // 4. Unversioned /static/* and / use Network-First with Wake-Portal 530 & opaqueredirect fallback
  const rootFresh = await sw.dispatchFetch("/");
  assert.equal(rootFresh.handled, true);
  assert.equal(await rootFresh.response.text(), "fresh:/");

  const iconFresh = await sw.dispatchFetch("/static/icon.svg");
  assert.equal(iconFresh.handled, true);
  assert.equal(await iconFresh.response.text(), "fresh:/static/icon.svg");

  networkMode = "530";
  const root530 = await sw.dispatchFetch("/");
  assert.equal(root530.handled, true);
  assert.equal(root530.response.status, 200);
  assert.equal(await root530.response.text(), "fresh:/", "/ must fall back to cache on Wake-Portal 530");

  networkMode = "opaqueredirect";
  const iconOpaque = await sw.dispatchFetch("/static/icon.svg");
  assert.equal(iconOpaque.handled, true);
  assert.equal(iconOpaque.response.status, 200);
  assert.equal(await iconOpaque.response.text(), "fresh:/static/icon.svg", "/static/* must fall back to cache on opaqueredirect");

  // 5. /_toolbox/push/* and /healthz strictly bypass Service Worker
  networkMode = "ok";
  for (const bypassPath of ["/_toolbox/push/subscribe", "/_toolbox/push/status", "/healthz", "/api/export"]) {
    const res = await sw.dispatchFetch(bypassPath);
    assert.equal(res.handled, false, `${bypassPath} must strictly bypass SW`);
  }

  // 6. Cacheable API fallback & CLEAR_USER_CACHES purge
  const apiWarm = await sw.dispatchFetch("/api/bootstrap");
  assert.equal(apiWarm.response.status, 200);
  networkMode = "530";
  const apiFallback = await sw.dispatchFetch("/api/bootstrap");
  assert.equal(apiFallback.response.status, 200);
  assert.equal(apiFallback.response.headers.get("X-Toolbox-Offline-Cache"), "1");

  await sw.caches.open("toolbox-data-extra");
  await sw.dispatchMessage({ type: "CLEAR_USER_CACHES" });
  assert.equal(await sw.caches.has("toolbox-data-v1"), false, "CLEAR_USER_CACHES must purge dataCache");
  assert.equal(await sw.caches.has("toolbox-data-extra"), false, "CLEAR_USER_CACHES must purge <appKey>-data-* caches");
  assert.equal(await sw.caches.has("toolbox-shell-abc123"), true, "CLEAR_USER_CACHES must retain shellCache");
});

const EXTRA_SW_APPS = [
  {
    appKey: "health",
    extraSwPath: "apps/health-tracker/app/static/sw-extra.js",
    extraKeepCache: "health-tracker-share-v1",
    swConfig: {
      enablePush: true,
      pushDefaultTitle: "Health Tracker",
      pushDefaultUrl: "/#tab=today&checkin=1",
      pushDefaultBadge: "/static/badge-96.png",
    },
  },
  {
    appKey: "travel",
    extraSwPath: "apps/travel-planner/app/static/sw-extra.js",
    extraKeepCache: "travel-plan-uploads-v1",
  },
  {
    appKey: "radar",
    extraSwPath: "apps/radar/app/static/sw-extra.js",
    extraKeepCache: "radar-pending-shares-v1",
    swConfig: {
      enablePush: true,
      pushDefaultTitle: "Radar",
      pushDefaultUrl: "/#tab=now",
      pushDefaultBadge: "/icon.svg",
    },
  },
  {
    appKey: "giving",
    extraSwPath: "apps/giving-planner/app/static/sw-extra.js",
    extraKeepCache: null,
  },
  {
    appKey: "learn",
    extraSwPath: "apps/learn/app/static/sw-extra.js",
    extraKeepCache: "learn-media-v1",
  },
  {
    appKey: "language",
    extraSwPath: "apps/language-lab/app/static/sw-extra.js",
  },
  {
    appKey: "memory",
    extraSwPath: "apps/memory/app/static/sw-extra.js",
    extraKeepCache: "memory-share-v1",
  },
];

for (const spec of EXTRA_SW_APPS) {
  test(`sw-runtime.js + ${spec.extraSwPath} preserves core invariants & CLEAR_USER_CACHES`, async () => {
    let force530 = false;
    const sw = createSwHarness({
      appKey: spec.appKey,
      swConfig: spec.swConfig || {},
      extraSwPath: spec.extraSwPath,
      fetchImpl: async (req) => {
        const url = new URL(typeof req === "string" ? req : req.url);
        if (force530) return new Response("asleep", { status: 530 });
        if (url.pathname.startsWith("/static/v/")) {
          return new Response(`immutable:${url.pathname}`, {
            status: 200,
            headers: { "Cache-Control": "public, max-age=31536000, immutable" },
          });
        }
        return new Response(JSON.stringify({ ok: true, path: url.pathname }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      },
    });

    await sw.dispatchInstall();
    assert.equal(sw.skipWaitingCalls, 0, `${spec.appKey}: install must not force skipWaiting()`);

    if (spec.extraKeepCache) {
      await sw.caches.open(spec.extraKeepCache);
    }
    await sw.caches.open(`${spec.appKey}-obsolete-cache`);
    await sw.dispatchActivate();
    assert.equal(await sw.caches.has(`${spec.appKey}-obsolete-cache`), false);
    if (spec.extraKeepCache) {
      assert.equal(
        await sw.caches.has(spec.extraKeepCache),
        true,
        `${spec.appKey}: activate must keep ${spec.extraKeepCache}`,
      );
    }

    // Core bypasses remain intact even with extraFetchHandler installed
    assert.equal((await sw.dispatchFetch("/_toolbox/push/subscribe")).handled, false);
    assert.equal((await sw.dispatchFetch("/healthz")).handled, false);

    // Core /static/v/<hash>/* remains Cache-First
    sw.networkCalls.length = 0;
    await sw.dispatchFetch("/static/v/deadbeef/js/state.js");
    await sw.dispatchFetch("/static/v/deadbeef/js/state.js");
    assert.equal(sw.networkCalls.length, 1, `${spec.appKey}: /static/v/* must stay Cache-First`);

    // App-specific custom SW route checks
    if (spec.appKey === "health") {
      await sw.dispatchPush({ title: "Evening Check-in", body: "Log energy", url: "/#tab=today&checkin=1" });
      assert.equal(sw.notifications.length, 1);
      assert.equal(sw.notifications[0].title, "Evening Check-in");
      assert.equal(sw.notifications[0].options.badge, "/static/badge-96.png");
      assert.equal(sw.notifications[0].options.icon, undefined);
      await sw.dispatchNotificationClick({ data: { url: "/#tab=today&checkin=1" } });
      assert.equal(sw.postedClientMessages.at(-1)?.type, "OPEN_DAILY_CHECKIN");

      // Cross-site share target must be rejected with clean redirect (no cache write)
      const crossSiteReq = {
        method: "POST",
        url: "https://app.example.test/share-target",
        mode: "navigate",
        referrer: "https://evil.example/",
        headers: new Headers({ "sec-fetch-site": "cross-site" }),
      };
      const crossRes = await sw.dispatchFetch(crossSiteReq);
      assert.equal(crossRes.handled, true);
      assert.equal(crossRes.response.status, 303);
      assert.equal(crossRes.response.headers.get("location"), "https://app.example.test/#tab=today");
    } else if (spec.appKey === "radar") {
      await sw.dispatchPush({ title: "Radar Deadlines", body: "Tickets close tonight", url: "/#tab=now" });
      assert.equal(sw.notifications.length, 1);
      assert.equal(sw.notifications[0].title, "Radar Deadlines");
      await sw.dispatchNotificationClick({ data: { url: "/#tab=now" } });
      assert.equal(sw.postedClientMessages.at(-1)?.type, "OPEN_URL");

      const form = new FormData();
      form.set("title", "Tartine Bakery");
      form.set("url", "https://tartinebakery.com");
      const shareReq = {
        method: "POST",
        url: "https://app.example.test/share-target",
        mode: "navigate",
        referrer: "",
        headers: new Headers({ "sec-fetch-site": "none" }),
        formData: async () => form,
      };
      const shareRes = await sw.dispatchFetch(shareReq);
      assert.equal(shareRes.handled, true);
      assert.equal(shareRes.response.status, 303);
      assert.match(shareRes.response.headers.get("location") || "", /\/\?share_id=rshr_/);
    } else if (spec.appKey === "travel") {
      const warmPlan = await sw.dispatchFetch("/api/trips/trip-1/plan");
      assert.equal(warmPlan.handled, true);
      assert.equal(warmPlan.response.status, 200);
      force530 = true;
      const offlinePlan = await sw.dispatchFetch("/api/trips/trip-1/plan");
      assert.equal(offlinePlan.handled, true);
      assert.equal(offlinePlan.response.headers.get("X-Travel-Offline-Cache"), "1");
      force530 = false;
    } else if (spec.appKey === "giving") {
      await sw.dispatchFetch("/");
      await sw.dispatchFetch("/api/orgs/org-1");
      force530 = true;
      const orgPage = await sw.dispatchFetch("/orgs/org-1");
      assert.equal(orgPage.handled, true);
      assert.equal(orgPage.response.status, 200);
      const orgApi = await sw.dispatchFetch("/api/orgs/org-1");
      assert.equal(orgApi.handled, true);
      assert.equal(orgApi.response.headers.get("X-Giving-Offline-Cache"), "1");
      force530 = false;
    } else if (spec.appKey === "learn") {
      sw.networkCalls.length = 0;
      await sw.dispatchFetch("/api/lessons/les-1/media/diagram.png");
      await sw.dispatchFetch("/api/lessons/les-1/media/diagram.png");
      assert.equal(sw.networkCalls.length, 1, "learn lesson media must serve Cache-First");
      await sw.dispatchFetch("/api/lessons/les-1");
      force530 = true;
      const offlineLesson = await sw.dispatchFetch("/api/lessons/les-1");
      assert.equal(offlineLesson.response.headers.get("X-Learn-Offline-Cache"), "1");
      force530 = false;
    } else if (spec.appKey === "language") {
      await sw.dispatchFetch("/api/speak/drills");
      force530 = true;
      const offlineDrills = await sw.dispatchFetch("/api/speak/drills");
      assert.equal(offlineDrills.handled, true);
      assert.equal(offlineDrills.response.headers.get("X-Language-Offline-Cache"), "1");
      force530 = false;
    } else if (spec.appKey === "memory") {
      const form = new FormData();
      form.set("title", "Spaced Repetition");
      form.set("text", "FSRS optimizes review intervals.");
      const shareReq = {
        method: "POST",
        url: "https://app.example.test/share-target",
        mode: "navigate",
        referrer: "",
        headers: new Headers({ "sec-fetch-site": "none" }),
        formData: async () => form,
      };
      const shareRes = await sw.dispatchFetch(shareReq);
      assert.equal(shareRes.handled, true);
      assert.equal(shareRes.response.status, 303);
      assert.match(shareRes.response.headers.get("location") || "", /\/\?share_id=mshr_/);
    }

    // CLEAR_USER_CACHES must purge dataCache AND any app-specific user cache
    await sw.caches.open(`${spec.appKey}-data-v1`);
    await sw.dispatchMessage({ type: "CLEAR_USER_CACHES" });
    assert.equal(await sw.caches.has(`${spec.appKey}-data-v1`), false);
    if (spec.extraKeepCache) {
      assert.equal(
        await sw.caches.has(spec.extraKeepCache),
        false,
        `${spec.appKey}: CLEAR_USER_CACHES must purge ${spec.extraKeepCache}`,
      );
    }

    // SKIP_WAITING triggers skipWaiting()
    await sw.dispatchMessage({ type: "SKIP_WAITING" });
    assert.equal(sw.skipWaitingCalls, 1);
  });
}
