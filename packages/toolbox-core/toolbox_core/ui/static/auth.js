/* Personal Toolbox Shared UI Chassis — Live-Reactive Dark-Mode Google Sign-In & Bootstrap Auth */

/**
 * Initialize Google Identity Services renderButton with live dark-mode theme switching
 * ("filled_black" in dark mode, "outline" in light mode) on prefers-color-scheme changes.
 */
export function initGoogleSignIn({
  slot,
  clientId,
  onCredential,
  width = 280,
  size = "large",
  shape = "rectangular",
  text = "signin_with",
} = {}) {
  const slotEl = typeof slot === "string" ? document.getElementById(slot) : slot;
  if (!slotEl || !clientId) {
    return { render() {}, destroy() {} };
  }

  const mediaQuery =
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-color-scheme: dark)")
      : null;

  let initialized = false;

  function render() {
    if (!slotEl || !window.google?.accounts?.id) return false;
    if (!initialized) {
      window.google.accounts.id.initialize({
        client_id: clientId,
        callback: (response) => {
          if (response?.credential && typeof onCredential === "function") {
            onCredential(response.credential, response);
          }
        },
      });
      initialized = true;
    }
    const isDark = Boolean(mediaQuery?.matches);
    const theme = isDark ? "filled_black" : "outline";
    slotEl.replaceChildren();
    window.google.accounts.id.renderButton(slotEl, {
      theme,
      size,
      shape,
      text,
      width,
    });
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
 */
export async function fetchBootstrap({
  urls = ["/api/bootstrap", "/api/me", "/api/auth/me"],
  credentials = "same-origin",
  headers = {},
} = {}) {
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
        return {
          authenticated: false,
          status: resp.status,
          user: null,
          suite: null,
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

      const data = await resp.json().catch(() => null);
      if (!data || typeof data !== "object") continue;

      if (data.authenticated === false) {
        return {
          authenticated: false,
          status: resp.status,
          user: null,
          suite: null,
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

      return {
        authenticated: Boolean(user || data.authenticated),
        status: resp.status,
        user,
        suite: data.suite || null,
        app: data.app || null,
        capabilities: data.capabilities || {},
        ui_version: data.ui_version || null,
        raw: data,
      };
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
    app: null,
    capabilities: {},
    ui_version: null,
    raw: null,
  };
}
