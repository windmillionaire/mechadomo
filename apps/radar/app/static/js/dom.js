/* Radar — Shared DOM, Formatting, Rating & URL Helpers */

import { safeHttpUrl } from "toolbox-ui";
import {
  ACCEPTED_ATTACHMENT_EXT_RE,
  ACCEPTED_ATTACHMENT_MIME_PREFIXES,
  RATING_TIERS,
} from "./state.js";

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);

export function createRatingBtn(tier, { className = "rating-btn", pressed = null } = {}) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = className;
  btn.dataset.ratingTier = tier.tier;
  if (pressed !== null) btn.setAttribute("aria-pressed", String(Boolean(pressed)));
  const em = document.createElement("span");
  em.className = "rating-emoji";
  em.setAttribute("aria-hidden", "true");
  em.textContent = tier.emoji;
  const lbl = document.createElement("span");
  lbl.textContent = tier.label;
  btn.append(em, lbl);
  return btn;
}

export function renderRatingPicker(container, selectedValue, onSelect) {
  container.replaceChildren();
  for (const tier of RATING_TIERS) {
    const btn = createRatingBtn(tier, { pressed: selectedValue === tier.value });
    btn.addEventListener("click", () => {
      const next = selectedValue === tier.value ? "" : tier.value;
      onSelect(next);
    });
    container.append(btn);
  }
}

export function populateSelect(el, values, placeholder, selectedValue) {
  if (!el) return;
  el.replaceChildren();
  if (placeholder) {
    const def = document.createElement("option");
    def.value = "";
    def.textContent = placeholder;
    el.append(def);
  }
  for (const val of values || []) {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = val;
    el.append(opt);
  }
  el.value = (values || []).includes(selectedValue) ? selectedValue : "";
}

/**
 * Populate a saved-place venue link `<select>` with all known places plus an optional
 * guaranteed linkedPlace option so editing an event linked to a Visited/filtered place
 * can never silently unlink it.
 */
export function populatePlaceLinkSelect(selectEl, places, { selectedId = undefined, linkedPlace = null } = {}) {
  if (!selectEl) return;
  const targetVal = selectedId !== undefined ? String(selectedId || "") : String(selectEl.value || "");
  selectEl.replaceChildren();

  const standalone = document.createElement("option");
  standalone.value = "";
  standalone.textContent = "Standalone venue";
  selectEl.append(standalone);

  const seenIds = new Set();
  const candidates = [];
  for (const p of places || []) {
    if (!p?.id || seenIds.has(p.id)) continue;
    seenIds.add(p.id);
    candidates.push(p);
  }
  if (targetVal && !seenIds.has(targetVal)) {
    const fallbackName = String(linkedPlace?.name || "Linked saved place").trim();
    candidates.unshift({
      id: targetVal,
      name: fallbackName,
      neighborhood: String(linkedPlace?.neighborhood || "").trim(),
      city: String(linkedPlace?.city || "").trim(),
    });
    seenIds.add(targetVal);
  }

  for (const p of candidates) {
    const o = document.createElement("option");
    o.value = p.id;
    const suffix = p.neighborhood ? ` (${p.neighborhood})` : p.city ? ` (${p.city})` : "";
    o.textContent = `${p.name}${suffix}`;
    selectEl.append(o);
  }
  selectEl.value = targetVal && seenIds.has(targetVal) ? targetVal : "";
}

export function formatLocationLabel(item) {
  return [item.neighborhood, item.area, item.city].filter(Boolean).join(", ");
}

export function formatDistanceShort(spot) {
  if (typeof spot.distance_meters === "number") {
    if (spot.distance_meters < 160) {
      const ft = Math.max(10, Math.round((spot.distance_meters * 3.28084) / 5) * 5);
      return `${ft} ft`;
    }
    return `${(spot.distance_meters / 1609.344).toFixed(2)} mi`;
  }
  if (typeof spot.distance_miles === "number") {
    if (spot.distance_miles < 0.15) {
      const ft = Math.max(10, Math.round((spot.distance_miles * 5280) / 5) * 5);
      return `${ft} ft`;
    }
    return `${spot.distance_miles.toFixed(1)} mi`;
  }
  return "";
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

export function formatShortCost(costNote) {
  const raw = String(costNote || "").trim();
  if (!raw) return "";
  if (/^free\b/i.test(raw)) return "Free";
  const priceMatch = raw.match(/\$\d+(?:\s*[-–]\s*\$?\d+)?/);
  if (priceMatch && raw.length > 20) return priceMatch[0];
  return raw.length <= 20 ? raw : `${raw.slice(0, 18)}...`;
}

export function safeExternalEventUrl(url) {
  return safeHttpUrl(url, { blockedHosts: ["vertexaisearch.cloud.google.com"] });
}

export function googleMapsFallbackUrl(item) {
  const safeMaps = safeHttpUrl(item?.google_maps_url);
  if (safeMaps) return safeMaps;
  const q = [item?.name || item?.venue_name, item?.address || formatLocationLabel(item || {})]
    .filter(Boolean)
    .join(" ");
  if (!q) return "";
  return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(q)}`;
}

export function isAcceptedAttachment(file) {
  if (!file) return false;
  const mime = String(file.type || "").toLowerCase();
  if (ACCEPTED_ATTACHMENT_MIME_PREFIXES.some((p) => mime.startsWith(p))) return true;
  return ACCEPTED_ATTACHMENT_EXT_RE.test(String(file.name || ""));
}

const PLACE_CATEGORY_CODES = {
  Restaurant: "R",
  "Cafe & Bakery": "C",
  "Bar & Nightlife": "B",
  "Museum & Art": "M",
  "Park & Outdoors": "P",
  "Shop & Market": "S",
  "Venue & Theater": "V",
  Other: "O",
};

export function getCategoryPinCode(category, kind = "place") {
  if (kind === "event") return "E";
  const key = String(category || "").trim();
  if (PLACE_CATEGORY_CODES[key]) return PLACE_CATEGORY_CODES[key];
  const first = key.replace(/[^A-Za-z]/g, "").slice(0, 1).toUpperCase();
  return first || "O";
}

export function estimateWalkMinutes(distanceMiles) {
  const mi = Number(distanceMiles);
  if (!Number.isFinite(mi) || mi < 0) return null;
  return Math.max(1, Math.round(mi * 20));
}
