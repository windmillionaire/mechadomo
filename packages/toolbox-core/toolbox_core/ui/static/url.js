/* Personal Toolbox Shared UI Chassis — Canonical HTTP(S) URL Sanitizer */

/**
 * @typedef {object} SafeHttpUrlOptions
 * @property {readonly string[]} [blockedHosts] - Hostnames (exact or parent domain) to reject.
 * @property {boolean} [allowRelative] - When true, resolve relative URLs against `window.location.origin`.
 */

/**
 * @param {string} text
 * @returns {boolean}
 */
function hasControlChar(text) {
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    if (code <= 0x1f || code === 0x7f) return true;
  }
  return false;
}

/**
 * Validate and normalize an HTTP(S) URL.
 * Accepts only `http:` and `https:` schemes; returns `""` for empty, malformed,
 * control-character, protocol-relative (`//...`), disallowed-scheme (`javascript:`,
 * `data:`, `vbscript:`, `file:`, etc.), or blocked-host inputs.
 *
 * @param {unknown} raw
 * @param {SafeHttpUrlOptions} [options]
 * @returns {string}
 */
export function safeHttpUrl(raw, { blockedHosts = [], allowRelative = false } = {}) {
  const text = String(raw ?? "").trim();
  if (!text) return "";
  if (hasControlChar(text)) return "";
  if (text.startsWith("//")) return "";

  /** @type {URL} */
  let parsed;
  try {
    if (allowRelative) {
      const origin =
        typeof window !== "undefined" &&
        window.location?.origin &&
        window.location.origin !== "null"
          ? window.location.origin
          : "http://localhost";
      parsed = new URL(text, origin);
    } else {
      parsed = new URL(text);
    }
  } catch {
    return "";
  }

  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return "";
  }

  const host = parsed.hostname.toLowerCase().replace(/\.+$/, "");
  if (!host) return "";

  if (Array.isArray(blockedHosts) && blockedHosts.length > 0) {
    for (const rawBlocked of blockedHosts) {
      const blocked = String(rawBlocked ?? "")
        .trim()
        .toLowerCase()
        .replace(/^\.+|\.+$/g, "");
      if (!blocked) continue;
      if (host === blocked || host.endsWith(`.${blocked}`)) {
        return "";
      }
    }
  }

  return parsed.href;
}
