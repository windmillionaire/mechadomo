/* Personal Toolbox Shared UI Chassis — Shared IANA Timezone Detection, Cookie & Header Sync */

const SAFE_TZ_RE = /^[A-Za-z0-9_./+-]{1,64}$/;
const TZ_COOKIE_NAME = "toolbox_tz";
const TZ_COOKIE_MAX_AGE = 31536000;

/**
 * @typedef {object} SuiteTimezonePrefs
 * @property {string} [timezone_mode]
 * @property {string} [timezone]
 */

/** @type {SuiteTimezonePrefs | null} */
let _cachedSuitePrefs = null;

/**
 * Validate an IANA timezone string cleanly using Intl.DateTimeFormat when available.
 * Rejects control characters, cookie separators, leading slashes, and path traversal.
 *
 * @param {unknown} raw
 * @returns {boolean}
 */
export function isValidIanaTimezone(raw) {
  if (typeof raw !== "string") return false;
  const clean = raw.trim();
  if (!clean || clean.startsWith("/") || clean.includes("..") || !SAFE_TZ_RE.test(clean)) {
    return false;
  }
  if (typeof Intl !== "undefined" && typeof Intl.DateTimeFormat === "function") {
    try {
      new Intl.DateTimeFormat("en-US", { timeZone: clean });
      return true;
    } catch {
      return false;
    }
  }
  return true;
}

/**
 * Detect the current browser's IANA timezone via Intl, falling back to "UTC".
 *
 * @returns {string}
 */
export function detectBrowserTimezone() {
  try {
    const resolved = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (isValidIanaTimezone(resolved)) {
      return String(resolved).trim();
    }
  } catch {
    // Intl unavailable
  }
  return "UTC";
}

/**
 * Resolve the effective IANA timezone for API requests and local formatting.
 * Uses the user's pinned suite timezone when `timezone_mode === "pinned"` and valid;
 * otherwise falls back to the detected browser timezone.
 *
 * @param {SuiteTimezonePrefs | null} [suitePrefs]
 * @returns {string}
 */
export function getEffectiveTimezone(suitePrefs) {
  const prefs = suitePrefs !== undefined ? suitePrefs : _cachedSuitePrefs;
  if (
    prefs &&
    String(prefs.timezone_mode || "").trim().toLowerCase() === "pinned" &&
    isValidIanaTimezone(prefs.timezone)
  ) {
    return String(prefs.timezone).trim();
  }
  return detectBrowserTimezone();
}

/**
 * Persist the effective IANA timezone into a host-only `toolbox_tz` cookie
 * (`SameSite=Lax; path=/; max-age=31536000`) readable directly by `toolbox_core.tz`.
 *
 * @param {string} [tz]
 * @returns {void}
 */
export function syncTimezoneCookie(tz) {
  if (typeof document === "undefined") return;
  const effective = isValidIanaTimezone(tz) ? String(tz).trim() : getEffectiveTimezone();
  if (!isValidIanaTimezone(effective)) return;
  const isHttps =
    typeof window !== "undefined" &&
    typeof window.location === "object" &&
    window.location?.protocol === "https:";
  const secureAttr = isHttps ? "; Secure" : "";
  document.cookie = `${TZ_COOKIE_NAME}=${effective}; path=/; max-age=${TZ_COOKIE_MAX_AGE}; SameSite=Lax${secureAttr}`;
}

/**
 * Return standard timezone request headers (`{ "X-Timezone": tz }`).
 *
 * @param {SuiteTimezonePrefs | null} [suitePrefs]
 * @returns {Record<string, string>}
 */
export function getTimezoneHeaders(suitePrefs) {
  return { "X-Timezone": getEffectiveTimezone(suitePrefs) };
}

/**
 * Cache suite timezone preferences, sync the host-only `toolbox_tz` cookie,
 * and return the effective IANA timezone string.
 *
 * @param {SuiteTimezonePrefs | null} [suitePrefs]
 * @returns {string}
 */
export function initToolboxTimezone(suitePrefs) {
  if (suitePrefs !== undefined) {
    _cachedSuitePrefs = suitePrefs && typeof suitePrefs === "object" ? { ...suitePrefs } : null;
  }
  const effective = getEffectiveTimezone(suitePrefs);
  syncTimezoneCookie(effective);
  return effective;
}
