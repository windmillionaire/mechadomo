/* Picks — Shared DOM Lookup, Formatting & Micro-Control Helpers */

import { getEffectiveTimezone, tbIcon } from "toolbox-ui";
import {
  ACCEPTED_ATTACHMENT_EXT_RE,
  ACCEPTED_ATTACHMENT_MIME_PREFIXES,
  RATING_TIERS,
  state,
} from "./state.js";

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);

export function resetMainScroll() {
  const scroller =
    $("workspace-main") || /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
  if (scroller) scroller.scrollTop = 0;
}

export function setCountBadge(el, count) {
  if (!el) return;
  const span = el.querySelector("span");
  if (span) span.textContent = String(count);
  else el.textContent = String(count);
}

export function setBtnLoading(btn, loading) {
  if (!btn) return;
  btn.dataset.loading = String(Boolean(loading));
  btn.setAttribute("aria-busy", String(Boolean(loading)));
  if (loading) btn.setAttribute("aria-disabled", "true");
  else btn.removeAttribute("aria-disabled");
}

export function setLabelWithRobotIcon(btn, label) {
  const span = document.createElement("span");
  span.textContent = label;
  btn.replaceChildren(tbIcon("robot"), span);
}

const _MONOGRAM_STOP_WORDS = new Set([
  "the",
  "a",
  "an",
  "of",
  "in",
  "on",
  "at",
  "to",
  "for",
  "and",
  "or",
]);

/**
 * Compute a clean 2-letter editorial monogram from significant title words
 * so cover fallbacks never clip mid-word at narrow tile widths.
 */
export function computeCoverMonogram(title, fallback = "BK") {
  const clean = String(title || "")
    .replace(/[^\p{L}\p{N}\s'-]/gu, " ")
    .trim();
  if (!clean) return fallback;
  const words = clean.split(/\s+/).filter(Boolean);
  const significant = words.filter((w) => !_MONOGRAM_STOP_WORDS.has(w.toLowerCase()));
  const pool = significant.length ? significant : words;
  if (pool.length >= 2) {
    return `${pool[0][0]}${pool[1][0]}`.toUpperCase();
  }
  return pool[0].slice(0, 2).toUpperCase();
}

export function buildCoverMonogramTile(item, { className = "stack-cover-placeholder" } = {}) {
  const box = document.createElement("div");
  box.className = `${className} cover-monogram`;
  box.setAttribute("aria-hidden", "true");
  const letters = document.createElement("span");
  letters.className = "cover-monogram-letters";
  letters.textContent = computeCoverMonogram(item?.title, item?.medium === "movie" ? "FM" : "BK");
  box.append(letters);
  if (item?.release_year) {
    const year = document.createElement("span");
    year.className = "cover-monogram-year num";
    year.textContent = String(item.release_year);
    box.append(year);
  }
  return box;
}

export function googleSearchUrl(item) {
  const title = String(item?.title || "").trim();
  if (!title) return "";
  const isBook = item?.medium === "book";
  const parts = [title];
  if (isBook) {
    if (item?.creator) parts.push(String(item.creator).trim());
    parts.push("book");
  } else {
    if (item?.release_year) parts.push(String(item.release_year));
    else if (item?.creator) parts.push(String(item.creator).trim());
    parts.push("movie");
  }
  return `https://www.google.com/search?q=${encodeURIComponent(parts.filter(Boolean).join(" "))}`;
}

export function isSyntheticTrailerSearchUrl(url) {
  const clean = String(url || "").trim().toLowerCase();
  return clean.includes("youtube.com/results") && clean.includes("search_query=");
}

export function youtubeTrailerSearchUrl(item) {
  const title = String(item?.title || "").trim();
  if (!title || item?.medium !== "movie") return "";
  const parts = [title, item?.release_year ? String(item.release_year) : "", "official trailer"];
  return `https://www.youtube.com/results?search_query=${encodeURIComponent(parts.filter(Boolean).join(" "))}`;
}

export function formatShortTime(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString(undefined, {
      timeZone: getEffectiveTimezone(state.suitePrefs),
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

export function isAcceptedAttachment(file) {
  if (!file) return false;
  const mime = String(file.type || "").toLowerCase();
  if (ACCEPTED_ATTACHMENT_MIME_PREFIXES.some((p) => mime.startsWith(p))) return true;
  return ACCEPTED_ATTACHMENT_EXT_RE.test(String(file.name || ""));
}

const _HOURS_MINS_RE = /(\d+)\s*(?:h|hr|hrs|hour|hours)\s*(?:(\d+)\s*(?:m|min|mins|minute|minutes))?/i;
const _MINS_ONLY_RE = /(\d+)\s*(?:m|min|mins|minute|minutes)\b/i;
const _PAGES_RE = /(\d[\d,]*)\s*(?:pp\.?|pages?|p\.?)\b/i;
const _PLAIN_INT_RE = /^\s*~?\s*(\d[\d,]*)\s*$/;
const _UNDER_PLAIN_INT_RE = /\b(?:under|below|max|<=?)\s*(\d[\d,]*)\b/i;

/**
 * Parse `runtime_or_pages` into an integer (pages for books, minutes for movies).
 * Returns null if missing or unparseable.
 */
export function parseLengthValue(raw, medium = "book") {
  const text = String(raw || "").trim();
  if (!text) return null;
  if (medium === "movie") {
    const hm = _HOURS_MINS_RE.exec(text);
    if (hm) {
      const total = Number(hm[1]) * 60 + Number(hm[2] || 0);
      return total > 0 ? total : null;
    }
    const mo = _MINS_ONLY_RE.exec(text);
    if (mo) {
      const mins = Number(mo[1]);
      return mins > 0 ? mins : null;
    }
    const plain = _PLAIN_INT_RE.exec(text);
    if (plain) {
      const val = Number(plain[1].replace(/,/g, ""));
      return val > 0 ? val : null;
    }
    return null;
  }
  const pg = _PAGES_RE.exec(text);
  if (pg) {
    const pages = Number(pg[1].replace(/,/g, ""));
    return pages > 0 ? pages : null;
  }
  const plain = _PLAIN_INT_RE.exec(text);
  if (plain) {
    const val = Number(plain[1].replace(/,/g, ""));
    return val > 0 ? val : null;
  }
  return null;
}

/**
 * Parse an Explore length refiner (e.g. 'Under 2h', 'Under 250 pp.', 'Short & tight') into a numeric cap.
 */
export function parseLengthRefinerLimit(raw, medium = "book") {
  const text = String(raw || "")
    .replace(/\s+/g, " ")
    .trim();
  if (!text) return null;
  const direct = parseLengthValue(text, medium);
  if (direct !== null) return direct;
  const underMatch = _UNDER_PLAIN_INT_RE.exec(text);
  if (underMatch) {
    const val = Number(underMatch[1].replace(/,/g, ""));
    if (val > 0) return val;
  }
  const low = text.toLowerCase();
  if (low.includes("short") || low.includes("tight") || low.includes("quick") || low.includes("brief")) {
    return medium === "movie" ? 120 : 250;
  }
  return null;
}

export function renderRatingButtons(container, selectedRating, onSelect) {
  container.replaceChildren();
  for (const r of RATING_TIERS) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "shelf-rating-chip";
    btn.dataset.ratingTier = r.tier;
    btn.setAttribute("aria-pressed", String(selectedRating === r.value));
    const em = document.createElement("span");
    em.className = "rating-emoji";
    em.setAttribute("aria-hidden", "true");
    em.textContent = r.emoji;
    const lbl = document.createElement("span");
    lbl.textContent = r.value;
    btn.append(em, lbl);
    btn.addEventListener("click", () => onSelect(selectedRating === r.value ? "" : r.value));
    container.append(btn);
  }
}
