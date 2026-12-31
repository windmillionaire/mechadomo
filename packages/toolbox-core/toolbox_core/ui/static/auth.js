/* Personal Toolbox Shared UI Chassis — Live-Reactive Dark-Mode Google Sign-In & Bootstrap Auth */

import { syncSampleBanner } from "./sample_banner.js";

/**
 * @typedef {object} GoogleCredentialResponse
 * @property {string} [credential]
 */

/**
 * @typedef {object} GoogleAccountsId
 * @property {(config: {
 *   client_id: string,
 *   callback?: (response: GoogleCredentialResponse) => void,
 *   ux_mode?: "popup" | "redirect",
 *   login_uri?: string,
 * }) => void} initialize
 * @property {(parent: HTMLElement, options: { theme: string, size: string, shape: string, text: string, width: number }) => void} renderButton
 * @property {() => void} [disableAutoSelect]
 */

/**
 * @typedef {object} GoogleIdentityGlobal
 * @property {{ id?: GoogleAccountsId }} [accounts]
 */

/**
 * @typedef {object} InitGoogleSignInOptions
 * @property {string | HTMLElement | null} [slot]
 * @property {string} [clientId]
 * @property {((credential: string, response: GoogleCredentialResponse) => void) | null} [onCredential]
 * @property {number} [width]
 * @property {string} [size]
 * @property {string} [shape]
 * @property {string} [text]
 * @property {"auto" | "popup" | "redirect"} [uxMode]
 * @property {string} [loginUri]
 */

const _GSI_MODE_STORAGE_KEY = "tb_gsi_ux_mode";

/**
 * True when running inside an iOS / iPadOS Home Screen standalone PWA container,
 * where Google Identity Services popups often fail to return credentials.
 *
 * @returns {boolean}
 */
export function isIosStandalonePwa() {
  if (typeof window === "undefined" || typeof navigator === "undefined") return false;
  const ua = navigator.userAgent || "";
  const isIos =
    /iPad|iPhone|iPod/i.test(ua) ||
    (navigator.platform === "MacIntel" && Number(navigator.maxTouchPoints || 0) > 1);
  if (!isIos) return false;
  const nav = /** @type {Navigator & { standalone?: boolean }} */ (window.navigator);
  return Boolean(nav?.standalone || window.matchMedia?.("(display-mode: standalone)")?.matches);
}

/**
 * @returns {"popup" | "redirect" | ""}
 */
function readStoredGsiMode() {
  try {
    const val = window.sessionStorage?.getItem(_GSI_MODE_STORAGE_KEY);
    return val === "popup" || val === "redirect" ? val : "";
  } catch {
    return "";
  }
}

/**
 * @param {"popup" | "redirect"} mode
 */
function writeStoredGsiMode(mode) {
  try {
    window.sessionStorage?.setItem(_GSI_MODE_STORAGE_KEY, mode);
  } catch {
    // ignore storage restrictions
  }
}

/**
 * @typedef {object} GoogleSignInController
 * @property {() => boolean | void} render
 * @property {() => void} destroy
 */

/**
 * @typedef {object} FetchBootstrapOptions
 * @property {readonly string[]} [urls]
 * @property {RequestCredentials} [credentials]
 * @property {Record<string, string>} [headers]
 */

/**
 * @typedef {object} BootstrapResult
 * @property {boolean} authenticated
 * @property {number} status
 * @property {Record<string, any> | null} user
 * @property {Record<string, any> | null} suite
 * @property {Record<string, any> | null} suite_prefs
 * @property {Record<string, any> | null} app
 * @property {Record<string, any> | null} [sample_workspace]
 * @property {Record<string, any>} capabilities
 * @property {string | null} ui_version
 * @property {Record<string, any> | null} raw
 * @property {unknown} [error]
 */

/**
 * Initialize Google Identity Services renderButton with live dark-mode theme switching
 * ("filled_black" in dark mode, "outline" in light mode) on prefers-color-scheme changes,
 * plus automatic redirect-mode sign-in for iOS standalone Home Screen PWAs over HTTPS.
 *
 * @param {InitGoogleSignInOptions} [options]
 * @returns {GoogleSignInController}
 */
export function initGoogleSignIn({
  slot = null,
  clientId = "",
  onCredential = null,
  width = 280,
  size = "large",
  shape = "rectangular",
  text = "signin_with",
  uxMode = "auto",
  loginUri = "/api/auth/google/redirect",
} = {}) {
  const slotEl = typeof slot === "string" ? document.getElementById(slot) : slot;
  if (!slotEl || !clientId) {
    return { render() {}, destroy() {} };
  }

  const mediaQuery =
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-color-scheme: dark)")
      : null;

  const isHttps = typeof window !== "undefined" && window.location?.protocol === "https:";
  const supportsRedirect = Boolean(loginUri) && (uxMode === "redirect" || (isIosStandalonePwa() && isHttps));
  /** @type {"popup" | "redirect"} */
  let activeMode =
    uxMode === "redirect"
      ? "redirect"
      : uxMode === "popup"
        ? "popup"
        : supportsRedirect
          ? readStoredGsiMode() || "redirect"
          : "popup";

  /** @type {"popup" | "redirect" | ""} */
  let initializedMode = "";

  /** @returns {boolean} */
  function render() {
    const win = /** @type {Window & { google?: GoogleIdentityGlobal }} */ (window);
    if (!slotEl || !win.google?.accounts?.id) return false;

    if (initializedMode !== activeMode) {
      if (activeMode === "redirect" && loginUri) {
        const resolvedLoginUri = new URL(loginUri, window.location.origin).href;
        win.google.accounts.id.initialize({
          client_id: clientId,
          ux_mode: "redirect",
          login_uri: resolvedLoginUri,
        });
      } else {
        win.google.accounts.id.initialize({
          client_id: clientId,
          callback: (response) => {
            if (response?.credential && typeof onCredential === "function") {
              onCredential(response.credential, response);
            }
          },
        });
      }
      initializedMode = activeMode;
    }

    const isDark = Boolean(mediaQuery?.matches);
    const theme = isDark ? "filled_black" : "outline";

    if (uxMode === "auto" && supportsRedirect && typeof document !== "undefined") {
      const stack = document.createElement("div");
      stack.className = "tb-gsi-stack";
      const btnWrap = document.createElement("div");
      btnWrap.className = "tb-gsi-btn-wrap";
      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = "btn btn-ghost btn-sm tb-gsi-mode-toggle";
      toggleBtn.dataset.tbGsiModeToggle = activeMode;
      const toggleLabel = document.createElement("span");
      toggleLabel.textContent =
        activeMode === "redirect" ? "Try popup sign-in instead" : "Try redirect sign-in instead";
      toggleBtn.append(toggleLabel);
      toggleBtn.addEventListener("click", () => {
        activeMode = activeMode === "redirect" ? "popup" : "redirect";
        writeStoredGsiMode(activeMode);
        render();
      });
      stack.append(btnWrap, toggleBtn);
      slotEl.replaceChildren(stack);
      win.google.accounts.id.renderButton(btnWrap, {
        theme,
        size,
        shape,
        text,
        width,
      });
    } else {
      slotEl.replaceChildren();
      win.google.accounts.id.renderButton(slotEl, {
        theme,
        size,
        shape,
        text,
        width,
      });
    }
    return true;
  }

  const onSchemeChange = () => {
    render();
  };

  if (mediaQuery) {
    mediaQuery.addEventListener("change", onSchemeChange);
  }

  render();

  return {
    render,
    destroy() {
      if (mediaQuery) {
        mediaQuery.removeEventListener("change", onSchemeChange);
      }
    },
  };
}

/**
 * Fetch authenticated bootstrap payload from canonical /api/bootstrap with graceful
 * fallback to legacy /api/me and /api/auth/me endpoints.
 *
 * @param {FetchBootstrapOptions} [options]
 * @returns {Promise<BootstrapResult>}
 */
export async function fetchBootstrap({
  urls = ["/api/bootstrap", "/api/me", "/api/auth/me"],
  credentials = "same-origin",
  headers = {},
} = {}) {
  /** @type {unknown} */
  let lastError = null;
  for (const url of urls) {
    try {
      const resp = await fetch(url, {
        method: "GET",
        credentials,
        cache: "no-store",
        headers: { Accept: "application/json", ...headers },
      });

      if (resp.status === 401 || resp.status === 403) {
        syncSampleBanner(null);
        return {
          authenticated: false,
          status: resp.status,
          user: null,
          suite: null,
          suite_prefs: null,
          app: null,
          capabilities: {},
          ui_version: null,
          raw: null,
        };
      }
      if (resp.status === 404 || resp.status === 405) {
        continue;
      }
      if (!resp.ok) {
        lastError = new Error(`Bootstrap request failed (${resp.status})`);
        continue;
      }

      /** @type {Record<string, any> | null} */
      const data = await resp.json().catch(() => null);
      if (!data || typeof data !== "object") continue;

      if (data.authenticated === false) {
        return {
          authenticated: false,
          status: resp.status,
          user: null,
          suite: null,
          suite_prefs: null,
          app: data.app || null,
          capabilities: data.capabilities || {},
          ui_version: data.ui_version || null,
          raw: data,
        };
      }

      const user =
        data.user && typeof data.user === "object"
          ? data.user
          : data.email
            ? { email: data.email, role: data.role || "", is_admin: Boolean(data.is_admin) }
            : null;
      const suitePrefs =
        data.suite_prefs && typeof data.suite_prefs === "object" ? data.suite_prefs : null;

      const sampleWorkspace =
        data.sample_workspace && typeof data.sample_workspace === "object"
          ? data.sample_workspace
          : null;

      const result = {
        authenticated: Boolean(user || data.authenticated),
        status: resp.status,
        user,
        suite: data.suite || null,
        suite_prefs: suitePrefs,
        app: data.app || null,
        sample_workspace: sampleWorkspace,
        capabilities: data.capabilities || {},
        ui_version: data.ui_version || null,
        raw: data,
      };
      syncSampleBanner(result);
      return result;
    } catch (err) {
      lastError = err;
    }
  }

  return {
    authenticated: false,
    status: 0,
    error: lastError,
    user: null,
    suite: null,
    suite_prefs: null,
    app: null,
    capabilities: {},
    ui_version: null,
    raw: null,
  };
}
