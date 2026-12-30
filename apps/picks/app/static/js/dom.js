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
