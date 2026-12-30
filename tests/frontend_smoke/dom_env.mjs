/**
 * Reusable `happy-dom` runtime harness for Personal Toolbox frontend smoke tests.
 *
 * Loads real HTML entrypoints from disk, installs deterministic mock `fetch` +
 * browser API polyfills, isolates each run's ESM graph via `?tb_run=<N>`, and
 * fails immediately on uncaught errors, unhandled rejections, or unmocked fetches.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { Window } from "happy-dom";

const HARNESS_DIR = path.dirname(fileURLToPath(import.meta.url));
export const REPO_ROOT = path.resolve(HARNESS_DIR, "..", "..");

let _runCounter = 0;

const BOOT_PLACEHOLDERS = [
  "__BOOT_CONFIG_JSON__",
  "__STUDIO_BOOT_JSON__",
  "__TRAVEL_BOOT_JSON__",
  "__PLAN_BOOT_JSON__",
];

const MIRRORED_WINDOW_GLOBALS = [
  "window",
  "self",
  "document",
  "navigator",
  "location",
  "history",
  "localStorage",
  "sessionStorage",
  "customElements",
  "HTMLElement",
  "Element",
  "Node",
  "Document",
  "DocumentFragment",
  "Text",
  "Comment",
  "SVGElement",
  "HTMLDialogElement",
  "HTMLInputElement",
  "HTMLTextAreaElement",
  "HTMLSelectElement",
  "HTMLFormElement",
  "HTMLButtonElement",
  "HTMLAnchorElement",
  "HTMLCanvasElement",
  "HTMLIFrameElement",
  "Option",
  "Event",
  "CustomEvent",
  "MouseEvent",
  "KeyboardEvent",
  "PointerEvent",
  "FocusEvent",
  "InputEvent",
  "SubmitEvent",
  "MessageEvent",
  "HashChangeEvent",
  "PopStateEvent",
  "DOMParser",
  "XMLSerializer",
  "NodeFilter",
  "CSS",
  "getComputedStyle",
  "ResizeObserver",
  "IntersectionObserver",
  "MutationObserver",
  "EventSource",
  "Notification",
  "requestAnimationFrame",
  "cancelAnimationFrame",
  "matchMedia",
  "visualViewport",
  "caches",
  "google",
  "L",
  "katex",
  "renderMathInElement",
  "Chart",
  "Sentry",
  "fetch",
];

/**
 * Create a JSON HTTP Response.
 * @param {unknown} payload
 * @param {number} [status=200]
 * @param {Record<string, string>} [extraHeaders={}]
 */
export function jsonResponse(payload, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json", ...extraHeaders },
  });
}

/**
 * Create a chunked `text/event-stream` Response for SSE streaming smoke tests.
 * @param {string[]} chunks
 * @param {number} [status=200]
 */
export function sseResponse(chunks, status = 200) {
  const encoder = new TextEncoder();
  const body = new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
  return new Response(body, {
    status,
    headers: { "Content-Type": "text/event-stream" },
  });
}

/**
 * Create a minimal in-memory CacheStorage stub.
 */
export function createMockCacheStorage() {
  const stores = new Map();

  function keyOf(reqOrUrl) {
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
    const map = stores.get(name);
    return {
      async match(req, opts = {}) {
        const key = keyOf(req);
        if (map.has(key)) return map.get(key).clone();
        if (opts && opts.ignoreSearch) {
          const clean = key.split("?")[0];
          for (const [k, v] of map.entries()) {
            if (k.split("?")[0] === clean) return v.clone();
          }
        }
        return undefined;
      },
      async put(req, resp) {
        map.set(keyOf(req), resp.clone());
      },
      async add(req) {
        map.set(keyOf(req), new Response("cached", { status: 200 }));
      },
      async delete(req) {
        return map.delete(keyOf(req));
      },
      async keys() {
        return Array.from(map.keys()).map((u) => new Request(u));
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

function createLeafletStub() {
  const makeLayer = () => {
    const layer = {
      addTo() { return layer; },
      remove() { return layer; },
      clearLayers() { return layer; },
      addLayer() { return layer; },
      removeLayer() { return layer; },
      eachLayer() { return layer; },
      getLayers() { return []; },
      bindPopup() { return layer; },
      bindTooltip() { return layer; },
      openPopup() { return layer; },
      closePopup() { return layer; },
      setLatLng() { return layer; },
      getLatLng() { return { lat: 0, lng: 0 }; },
      setStyle() { return layer; },
      setIcon() { return layer; },
      on() { return layer; },
      off() { return layer; },
      getBounds() {
        return {
          isValid: () => false,
          extend() { return this; },
          pad() { return this; },
        };
      },
    };
    return layer;
  };

  const makeMap = () => {
    const map = {
      setView() { return map; },
      fitBounds() { return map; },
      flyTo() { return map; },
      panTo() { return map; },
      invalidateSize() { return map; },
      remove() {},
      addLayer() { return map; },
      removeLayer() { return map; },
      hasLayer() { return false; },
      on() { return map; },
      off() { return map; },
      getZoom() { return 12; },
      getCenter() { return { lat: 37.7749, lng: -122.4194 }; },
      getBounds() {
        return {
          isValid: () => true,
          getNorth: () => 37.8,
          getSouth: () => 37.7,
          getEast: () => -122.3,
          getWest: () => -122.5,
        };
      },
    };
    return map;
  };

  return {
    map: makeMap,
    tileLayer: makeLayer,
    layerGroup: makeLayer,
    featureGroup: makeLayer,
    marker: makeLayer,
    circleMarker: makeLayer,
    circle: makeLayer,
    polyline: makeLayer,
    polygon: makeLayer,
    popup: makeLayer,
    divIcon: (opts = {}) => ({ ...opts }),
    icon: (opts = {}) => ({ ...opts }),
    latLng: (lat, lng) => ({ lat, lng }),
    latLngBounds: () => ({
      isValid: () => false,
      extend() { return this; },
      pad() { return this; },
    }),
    control: {
      scale: makeLayer,
      zoom: makeLayer,
      attribution: makeLayer,
    },
  };
}

function cssEscapePolyfill(value) {
  const str = String(value);
  let out = "";
  for (let i = 0; i < str.length; i += 1) {
    const code = str.charCodeAt(i);
    if (code === 0x0000) {
      out += "\uFFFD";
    } else if (
      (code >= 0x0001 && code <= 0x001f) ||
      code === 0x007f ||
      (i === 0 && code >= 0x0030 && code <= 0x0039) ||
      (i === 1 && code >= 0x0030 && code <= 0x0039 && str.charCodeAt(0) === 0x002d)
    ) {
      out += `\\${code.toString(16)} `;
    } else if (
      code >= 0x0080 ||
      code === 0x002d ||
      code === 0x005f ||
      (code >= 0x0030 && code <= 0x0039) ||
      (code >= 0x0041 && code <= 0x005a) ||
      (code >= 0x0061 && code <= 0x007a)
    ) {
      out += str.charAt(i);
    } else {
      out += `\\${str.charAt(i)}`;
    }
  }
  return out;
}

function prepareHtmlSource(htmlPath, bootData = {}) {
  const absPath = path.isAbsolute(htmlPath) ? htmlPath : path.join(REPO_ROOT, htmlPath);
  let html = readFileSync(absPath, "utf8");
  const bootJson = JSON.stringify(bootData).replace(/</g, "\\u003c");
  for (const token of BOOT_PLACEHOLDERS) {
    if (html.includes(token)) {
      html = html.replaceAll(token, bootJson);
    }
  }
  // Strip external CDN script/stylesheet tags and app module script tag so
  // happy-dom parses the exact real DOM without making network requests.
  html = html.replace(/<script\b[^>]*\bsrc\s*=\s*["']https?:\/\/[^"']*["'][^>]*>[\s\S]*?<\/script>/gi, "");
  html = html.replace(/<script\b[^>]*\btype\s*=\s*["']module["'][^>]*>[\s\S]*?<\/script>/gi, "");
  html = html.replace(/<link\b[^>]*\brel\s*=\s*["']stylesheet["'][^>]*>/gi, "");
  return html;
}

/**
 * Create a self-contained `happy-dom` browser test environment for one HTML entrypoint.
 *
 * @param {object} options
 * @param {string} options.htmlPath - Repo-relative or absolute path to HTML file
 * @param {string} [options.url="https://app.example.test/"] - Window URL
 * @param {Record<string, any>} [options.bootData={}] - Inline JSON boot payload
 * @param {boolean} [options.darkMode=false] - Initial prefers-color-scheme: dark state
 * @param {(url: string, init: RequestInit | undefined, parsed: URL) => Promise<Response | null | undefined> | Response | null | undefined} options.fetchHandler
 */
export function createAppDomEnv({
  htmlPath,
  url = "https://app.example.test/",
  bootData = {},
  darkMode = false,
  fetchHandler,
}) {
  assert.equal(typeof fetchHandler, "function", "createAppDomEnv requires fetchHandler");

  const savedGlobals = new Map();
  const originalDescriptors = new Map();
  for (const key of MIRRORED_WINDOW_GLOBALS) {
    if (Object.hasOwn(globalThis, key)) {
      originalDescriptors.set(key, Object.getOwnPropertyDescriptor(globalThis, key));
    } else {
      savedGlobals.set(key, undefined);
    }
  }
  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  const origSetInterval = globalThis.setInterval;
  const origClearInterval = globalThis.clearInterval;

  const win = new Window({
    url,
    width: 1280,
    height: 800,
    settings: {
      disableJavaScriptFileLoading: true,
      disableCSSFileLoading: true,
      disableIframePageLoading: true,
      disableJavaScriptEvaluation: true,
      disableComputedStyleRendering: true,
      navigator: {
        userAgent: "Mozilla/5.0 ToolboxSmoke/1.0",
      },
    },
  });

  const errors = [];
  const fetchCalls = [];
  const gisInitCalls = [];
  const gisRenderCalls = [];
  const swRegistrations = [];
  const ariaAnnouncements = [];
  const eventSources = [];
  const activeTimeouts = new Map();
  const activeIntervals = new Set();
  const pendingRafs = new Map();
  let rafSeq = 0;
  let clipboardText = "";
  let isDark = Boolean(darkMode);
  const darkMediaListeners = new Set();

  // Track timers so tests can flush short boot delays deterministically and cleanup never leaves open handles
  const trackedSetTimeout = (fn, ms = 0, ...args) => {
    const delay = Math.max(0, Number(ms) || 0);
    const entry = { fn, args, delay };
    const id = origSetTimeout(() => {
      activeTimeouts.delete(id);
      if (typeof fn === "function") fn(...args);
    }, Math.min(delay, 60000));
    activeTimeouts.set(id, entry);
    return id;
  };
  const trackedClearTimeout = (id) => {
    activeTimeouts.delete(id);
    origClearTimeout(id);
  };
  const trackedSetInterval = (fn, ms = 1000, ...args) => {
    const id = origSetInterval(() => {
      if (typeof fn === "function") fn(...args);
    }, Math.max(50, Number(ms) || 1000));
    activeIntervals.add(id);
    return id;
  };
  const trackedClearInterval = (id) => {
    activeIntervals.delete(id);
    origClearInterval(id);
  };

  const defineOnWin = (key, value) => {
    Object.defineProperty(win, key, {
      configurable: true,
      writable: true,
      value,
    });
  };

  defineOnWin("setTimeout", trackedSetTimeout);
  defineOnWin("clearTimeout", trackedClearTimeout);
  defineOnWin("setInterval", trackedSetInterval);
  defineOnWin("clearInterval", trackedClearInterval);

  // Deterministic requestAnimationFrame
  const trackedRaf = (cb) => {
    const id = ++rafSeq;
    const timer = origSetTimeout(() => {
      pendingRafs.delete(id);
      activeTimeouts.delete(timer);
      cb(performance.now());
    }, 0);
    activeTimeouts.set(timer, { fn: () => cb(performance.now()), args: [], delay: 0, isRaf: true, rafId: id });
    pendingRafs.set(id, { cb, timer });
    return id;
  };
  const trackedCancelRaf = (id) => {
    const entry = pendingRafs.get(id);
    if (entry) {
      origClearTimeout(entry.timer);
      activeTimeouts.delete(entry.timer);
      pendingRafs.delete(id);
    }
  };
  defineOnWin("requestAnimationFrame", trackedRaf);
  defineOnWin("cancelAnimationFrame", trackedCancelRaf);

  // matchMedia polyfill with live dark-mode switching
  defineOnWin("matchMedia", (query) => {
    const q = String(query || "");
    const isDarkQuery = q.includes("prefers-color-scheme") && q.includes("dark");
    const isFinePointer = q.includes("pointer: fine");
    const listeners = isDarkQuery ? darkMediaListeners : new Set();
    const mql = {
      media: q,
      get matches() {
        if (isDarkQuery) return isDark;
        if (isFinePointer) return true;
        return false;
      },
      onchange: null,
      addEventListener(type, fn) {
        if (type === "change" && typeof fn === "function") listeners.add(fn);
      },
      removeEventListener(type, fn) {
        if (type === "change") listeners.delete(fn);
      },
      addListener(fn) {
        if (typeof fn === "function") listeners.add(fn);
      },
      removeListener(fn) {
        listeners.delete(fn);
      },
      dispatchEvent() {
        return true;
      },
    };
    return mql;
  });

  // Dialog polyfill (showModal / show / close)
  if (win.HTMLDialogElement && win.HTMLDialogElement.prototype) {
    const dlgProto = win.HTMLDialogElement.prototype;
    dlgProto.showModal = function showModal() {
      this.open = true;
      this.setAttribute("open", "");
    };
    dlgProto.show = function show() {
      this.open = true;
      this.setAttribute("open", "");
    };
    dlgProto.close = function close(returnVal) {
      if (returnVal !== undefined) this.returnValue = String(returnVal);
      this.open = false;
      this.removeAttribute("open");
      this.dispatchEvent(new win.Event("close"));
    };
  }

  // Popover polyfill (popover property, showPopover, hidePopover, togglePopover, :popover-open)
  const openPopovers = new WeakSet();
  if (win.HTMLElement && win.HTMLElement.prototype) {
    const elProto = win.HTMLElement.prototype;
    if (!Object.hasOwn(elProto, "popover")) {
      Object.defineProperty(elProto, "popover", {
        configurable: true,
        get() {
          return this.getAttribute("popover");
        },
        set(val) {
          if (val === null || val === undefined) this.removeAttribute("popover");
          else this.setAttribute("popover", String(val));
        },
      });
    }
    elProto.showPopover = function showPopover() {
      if (openPopovers.has(this)) return;
      openPopovers.add(this);
      this.setAttribute("data-popover-open", "true");
      const ev = new win.Event("toggle");
      ev.oldState = "closed";
      ev.newState = "open";
      this.dispatchEvent(ev);
    };
    elProto.hidePopover = function hidePopover() {
      if (!openPopovers.has(this)) return;
      openPopovers.delete(this);
      this.removeAttribute("data-popover-open");
      const ev = new win.Event("toggle");
      ev.oldState = "open";
      ev.newState = "closed";
      this.dispatchEvent(ev);
    };
    elProto.togglePopover = function togglePopover(force) {
      const wantOpen = force === undefined ? !openPopovers.has(this) : Boolean(force);
      if (wantOpen) this.showPopover();
      else this.hidePopover();
      return wantOpen;
    };
    const origMatches = elProto.matches;
    elProto.matches = function matches(selector) {
      if (selector === ":popover-open") {
        return openPopovers.has(this);
      }
      return origMatches.call(this, selector);
    };
    if (typeof elProto.scrollIntoView !== "function") {
      elProto.scrollIntoView = function scrollIntoView() {};
    }
  }

  // CSS.escape / CSS.supports
  const existingCss = win.CSS || {};
  defineOnWin("CSS", {
    ...existingCss,
    escape: typeof existingCss.escape === "function" ? existingCss.escape.bind(existingCss) : cssEscapePolyfill,
    supports: () => false,
  });

  // Observers
  defineOnWin(
    "ResizeObserver",
    class ResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  defineOnWin(
    "IntersectionObserver",
    class IntersectionObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
      takeRecords() { return []; }
    },
  );

  // Visual viewport
  defineOnWin("visualViewport", {
    width: 1280,
    height: 800,
    offsetTop: 0,
    offsetLeft: 0,
    pageTop: 0,
    pageLeft: 0,
    scale: 1,
    addEventListener() {},
    removeEventListener() {},
  });

  // Mock EventSource
  defineOnWin(
    "EventSource",
    class MockEventSource {
      constructor(esUrl) {
        this.url = String(esUrl);
        this.readyState = 1;
        this.onerror = null;
        this.onmessage = null;
        this.onopen = null;
        eventSources.push(this);
      }
      addEventListener() {}
      removeEventListener() {}
      close() {
        this.readyState = 2;
      }
    },
  );

  // Mock Notification
  defineOnWin(
    "Notification",
    class MockNotification {
      static permission = "default";
      static async requestPermission() {
        return "default";
      }
      constructor(title, opts = {}) {
        this.title = title;
        this.options = opts;
      }
      close() {}
    },
  );

  // Option & Image DOM constructors (missing in some happy-dom versions)
  if (typeof win.Option !== "function") {
    defineOnWin("Option", function Option(text = "", value = undefined, defaultSelected = false, selected = false) {
      const opt = win.document.createElement("option");
      opt.textContent = String(text ?? "");
      opt.value = value !== undefined ? String(value) : String(text ?? "");
      if (defaultSelected) opt.defaultSelected = true;
      if (selected) opt.selected = true;
      return opt;
    });
  }
  if (typeof win.Image !== "function") {
    defineOnWin("Image", function Image(width, height) {
      const img = win.document.createElement("img");
      if (width !== undefined) img.width = width;
      if (height !== undefined) img.height = height;
      return img;
    });
  }

  // Mock CacheStorage
  const mockCaches = createMockCacheStorage();
  defineOnWin("caches", mockCaches);

  // Mock navigator.serviceWorker + clipboard + vibrate
  const swListeners = new Map();
  const mockSwReg = {
    scope: "/",
    waiting: null,
    installing: null,
    active: { postMessage() {} },
    pushManager: {
      async getSubscription() { return null; },
      async subscribe() { return null; },
    },
    addEventListener() {},
    removeEventListener() {},
    async update() {},
  };
  const mockServiceWorker = {
    controller: null,
    ready: Promise.resolve(mockSwReg),
    async register(swUrl, opts = {}) {
      swRegistrations.push({ url: String(swUrl), opts });
      return mockSwReg;
    },
    async getRegistration() {
      return mockSwReg;
    },
    async getRegistrations() {
      return [mockSwReg];
    },
    addEventListener(type, fn) {
      if (!swListeners.has(type)) swListeners.set(type, new Set());
      swListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      swListeners.get(type)?.delete(fn);
    },
  };
  Object.defineProperty(win.navigator, "serviceWorker", {
    configurable: true,
    value: mockServiceWorker,
  });
  Object.defineProperty(win.navigator, "clipboard", {
    configurable: true,
    value: {
      async writeText(text) {
        clipboardText = String(text ?? "");
      },
      async readText() {
        return clipboardText;
      },
    },
  });
  Object.defineProperty(win.navigator, "vibrate", {
    configurable: true,
    value: () => false,
  });

  // Google Identity Services stub (records initialize & renderButton theme calls)
  win.google = {
    accounts: {
      id: {
        initialize(cfg) {
          gisInitCalls.push(cfg);
        },
        renderButton(parent, options) {
          gisRenderCalls.push({ parent, options: { ...options } });
          if (parent && typeof parent.append === "function") {
            const stub = win.document.createElement("div");
            stub.className = "gis-stub-button";
            stub.setAttribute("data-gis-theme", String(options?.theme || ""));
            parent.append(stub);
          }
        },
        disableAutoSelect() {},
        prompt() {},
      },
    },
  };

  // Leaflet, KaTeX, Chart, Sentry stubs
  win.L = createLeafletStub();
  win.katex = {
    render(tex, el) {
      if (el) el.textContent = String(tex ?? "");
    },
    renderToString(tex) {
      return String(tex ?? "");
    },
  };
  win.renderMathInElement = () => {};
  win.Chart = class MockChart {
    static defaults = { font: {}, color: "" };
    static register() {}
    constructor(ctx, config) {
      this.ctx = ctx;
      this.config = config;
    }
    update() {}
    resize() {}
    destroy() {}
  };
  win.Sentry = undefined;

  // Deterministic mock fetch that fails immediately on unmocked URLs
  const mockFetch = async (input, init) => {
    const rawUrl = typeof input === "string" ? input : input instanceof URL ? input.href : String(input?.url || "");
    const method = String(init?.method || (typeof input === "object" && input?.method) || "GET").toUpperCase();
    const parsed = new URL(rawUrl, url);
    fetchCalls.push({
      method,
      url: rawUrl,
      pathname: parsed.pathname,
      search: parsed.search,
      body: init?.body,
      headers: init?.headers,
    });
    const resp = await fetchHandler(rawUrl, init, parsed);
    if (!resp) {
      const err = new Error(`Unmocked fetch: ${method} ${parsed.pathname}${parsed.search} (raw: ${rawUrl})`);
      errors.push(err);
      throw err;
    }
    return resp;
  };
  defineOnWin("fetch", mockFetch);

  // Load real HTML from disk into happy-dom document
  const html = prepareHtmlSource(htmlPath, bootData);
  win.document.write(html);
  win.document.close();
  win.document.ariaNotify = (msg, opts) => {
    ariaAnnouncements.push({ msg: String(msg || ""), opts });
  };

  // Capture uncaught window errors & unhandled rejections
  const onWindowError = (ev) => {
    errors.push(ev?.error || new Error(ev?.message || "Window error event"));
  };
  const onWindowRejection = (ev) => {
    errors.push(ev?.reason instanceof Error ? ev.reason : new Error(String(ev?.reason || "Unhandled rejection")));
  };
  const onProcessRejection = (reason) => {
    errors.push(reason instanceof Error ? reason : new Error(String(reason || "Process unhandledRejection")));
  };
  win.addEventListener("error", onWindowError);
  win.addEventListener("unhandledrejection", onWindowRejection);
  process.on("unhandledRejection", onProcessRejection);

  // Mirror happy-dom window globals onto globalThis
  const defineGlobal = (key, value) => {
    Object.defineProperty(globalThis, key, {
      configurable: true,
      writable: true,
      value,
    });
  };
  for (const key of MIRRORED_WINDOW_GLOBALS) {
    if (key === "window" || key === "self") {
      defineGlobal(key, win);
    } else if (key in win && win[key] !== undefined) {
      defineGlobal(key, win[key]);
    }
  }
  // Ensure globalThis.URL.createObjectURL / revokeObjectURL exist
  if (typeof globalThis.URL.createObjectURL !== "function") {
    globalThis.URL.createObjectURL = () => "blob:toolbox-smoke";
  }
  if (typeof globalThis.URL.revokeObjectURL !== "function") {
    globalThis.URL.revokeObjectURL = () => {};
  }
  // Track globalThis timers as well
  defineGlobal("setTimeout", trackedSetTimeout);
  defineGlobal("clearTimeout", trackedClearTimeout);
  defineGlobal("setInterval", trackedSetInterval);
  defineGlobal("clearInterval", trackedClearInterval);

  const runId = ++_runCounter;
  let cleanedUp = false;

  async function importEntry(relPath) {
    const absPath = path.isAbsolute(relPath) ? relPath : path.join(REPO_ROOT, relPath);
    const modUrl = `${pathToFileURL(absPath).href}?tb_run=${runId}`;
    return import(modUrl);
  }

  function flushRaf() {
    const entries = Array.from(pendingRafs.entries());
    pendingRafs.clear();
    for (const [, entry] of entries) {
      origClearTimeout(entry.timer);
      activeTimeouts.delete(entry.timer);
      entry.cb(performance.now());
    }
  }

  function flushTimers(maxDelayMs = 350) {
    const due = [];
    for (const [id, entry] of activeTimeouts.entries()) {
      if (!entry.isRaf && entry.delay <= maxDelayMs) {
        due.push([id, entry]);
      }
    }
    for (const [id, entry] of due) {
      origClearTimeout(id);
      activeTimeouts.delete(id);
      if (typeof entry.fn === "function") {
        entry.fn(...entry.args);
      }
    }
  }

  async function settle(rounds = 6, { flushShortTimers = true } = {}) {
    for (let i = 0; i < rounds; i += 1) {
      await new Promise((resolve) => origSetTimeout(resolve, 0));
      flushRaf();
      if (flushShortTimers) flushTimers(350);
      await Promise.resolve();
    }
  }

  function setDarkMode(nextDark) {
    isDark = Boolean(nextDark);
    const ev = { matches: isDark, media: "(prefers-color-scheme: dark)" };
    for (const fn of Array.from(darkMediaListeners)) {
      fn(ev);
    }
  }

  function assertNoErrors(contextLabel = "") {
    if (errors.length > 0) {
      const detail = errors
        .map((e, idx) => `  [${idx + 1}] ${e?.stack || e?.message || String(e)}`)
        .join("\n");
      const prefix = contextLabel ? `${contextLabel}: ` : "";
      assert.fail(`${prefix}Captured ${errors.length} runtime error(s):\n${detail}`);
    }
  }

  async function cleanup() {
    if (cleanedUp) return;
    cleanedUp = true;

    for (const id of Array.from(activeTimeouts.keys())) origClearTimeout(id);
    activeTimeouts.clear();
    for (const id of Array.from(activeIntervals)) origClearInterval(id);
    activeIntervals.clear();
    pendingRafs.clear();
    for (const es of eventSources) es.close();
    eventSources.length = 0;

    win.removeEventListener("error", onWindowError);
    win.removeEventListener("unhandledrejection", onWindowRejection);
    process.off("unhandledRejection", onProcessRejection);

    // Restore timers before closing happy-dom so internal teardown never stalls
    defineGlobal("setTimeout", origSetTimeout);
    defineGlobal("clearTimeout", origClearTimeout);
    defineGlobal("setInterval", origSetInterval);
    defineGlobal("clearInterval", origClearInterval);
    defineOnWin("setTimeout", origSetTimeout);
    defineOnWin("clearTimeout", origClearTimeout);
    defineOnWin("setInterval", origSetInterval);
    defineOnWin("clearInterval", origClearInterval);

    try {
      await Promise.race([
        win.happyDOM.abort(),
        new Promise((resolve) => origSetTimeout(resolve, 100)),
      ]);
      win.close();
    } catch {
      // Ignore close warnings on synthetic teardown
    }

    for (const key of MIRRORED_WINDOW_GLOBALS) {
      if (originalDescriptors.has(key)) {
        Object.defineProperty(globalThis, key, originalDescriptors.get(key));
      } else {
        delete globalThis[key];
      }
    }
  }

  return {
    runId,
    window: win,
    document: win.document,
    errors,
    fetchCalls,
    gisInitCalls,
    gisRenderCalls,
    swRegistrations,
    ariaAnnouncements,
    caches: mockCaches,
    importEntry,
    flushRaf,
    flushTimers,
    settle,
    setDarkMode,
    assertNoErrors,
    cleanup,
  };
}
