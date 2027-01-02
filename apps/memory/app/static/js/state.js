/* Shared mutable client state and cross-view action hooks for Memory. */

export const state = {
  user: null,
  bootstrap: null,
  capabilities: /** @type {Record<string, any>} */ ({}),
  geminiConfigured: true,
  dialects: /** @type {Record<string, string>} */ ({}),
  activeTab: "review",
  reviewDeckFilter: "",
  reviewSourceFilter: "",
  reviewQueue: /** @type {any[]} */ ([]),
  reviewIndex: 0,
  reviewRevealed: false,
  listenPeeked: false,
  hintRevealed: false,
  cardShownAt: 0,
  grading: false,
  dueTotal: 0,
  queueDueCount: 0,
  totalCards: 0,
  reviewedToday: 0,
  streakDays: 0,
  lastReviewUndo: /** @type {any | null} */ (null),
  decks: /** @type {any[]} */ ([]),
  allCards: /** @type {any[]} */ ([]),
  insights: /** @type {any | null} */ (null),
  forecastDayIdx: 0,
  cardsDeckFilter: "",
  cardsSearch: "",
  cardsLeechOnly: false,
  pendingSyncCount: 0,
  offlineMode: false,
  activeAudio: /** @type {HTMLAudioElement | null} */ (null),
  activeAudioUrl: "",
};

/** @type {Record<string, (...args: any[]) => any>} */
export const actions = {};

/**
 * Convenience ID getter.
 * @param {string} id
 * @returns {any}
 */
export function $(id) {
  return document.getElementById(id);
}

/**
 * Update a `.tb-count` badge element (`<span><span>N</span></span>`).
 * @param {HTMLElement | null} el
 * @param {number} count
 */
export function setCountBadge(el, count) {
  if (!el) return;
  const n = Math.max(0, Number(count) || 0);
  const inner = el.querySelector("span") || el;
  inner.textContent = String(n);
  el.hidden = n === 0;
}

/**
 * Safely parse and render sanitized inline SVG markup into a container.
 * @param {HTMLElement} container
 * @param {string} svgMarkup
 * @returns {boolean}
 */
export function renderSafeSvg(container, svgMarkup) {
  const raw = String(svgMarkup || "").trim();
  if (!raw || !raw.toLowerCase().includes("<svg")) return false;
  try {
    const doc = new DOMParser().parseFromString(raw, "image/svg+xml");
    const svg = doc.querySelector("svg");
    if (!svg || doc.querySelector("parsererror")) return false;
    svg.querySelectorAll("script, foreignObject").forEach((n) => n.remove());
    for (const el of [svg, ...svg.querySelectorAll("*")]) {
      for (const attr of Array.from(el.attributes)) {
        const name = attr.name.toLowerCase();
        if (name.startsWith("on") || attr.value.trim().toLowerCase().startsWith("javascript:")) {
          el.removeAttribute(attr.name);
        }
      }
    }
    container.append(document.importNode(svg, true));
    return true;
  } catch {
    return false;
  }
}
