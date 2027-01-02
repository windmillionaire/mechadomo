/* Personal Toolbox Shared UI Chassis — Canonical SVG Sprite Icons & <tb-icon> (D3-A Locked) */

const SVG_NS = "http://www.w3.org/2000/svg";

export const ICON_NAMES = Object.freeze([
  "robot",
  "close",
  "grid",
  "sidebar",
  "plus",
  "check",
  "copy",
  "retry",
  "trash",
  "edit",
  "upload",
  "download",
  "pin",
  "bookmark",
  "chevron-down",
  "chevron-right",
  "arrow-left",
  "arrow-right",
  "arrow-up",
  "arrow-down",
  "history",
  "external",
  "info",
  "alert",
  "keyboard",
  "logout",
  "more",
  "search",
  "filter",
  "undo",
  "settings",
  "bell",
  "share",
  "flask",
  "memory",
  "pause",
  "play",
  "archive",
  "ban",
]);

/**
 * @typedef {typeof ICON_NAMES[number]} IconName
 */

/**
 * @typedef {"sm" | "md" | "lg" | "xl" | number | string} IconSize
 */

/**
 * @typedef {object} TbIconOptions
 * @property {IconSize} [size]
 * @property {string} [className]
 * @property {string} [label]
 * @property {boolean} [decorative]
 */

/** @type {Set<string>} */
const ICON_NAME_SET = new Set(/** @type {readonly string[]} */ (ICON_NAMES));

/** @type {Record<string, { px: number, cls: string }>} */
const SIZE_MAP = {
  sm: { px: 12, cls: "ui-icon-sm" },
  md: { px: 16, cls: "ui-icon-md" },
  lg: { px: 18, cls: "ui-icon-lg" },
  xl: { px: 20, cls: "ui-icon-lg" },
};

/**
 * Resolve the base URL hosting icons.svg (reads <meta name="toolbox-ui-base"> first,
 * falling back to the directory of import.meta.url).
 * @returns {string}
 */
export function getUiBase() {
  if (typeof document !== "undefined") {
    const meta = document.querySelector('meta[name="toolbox-ui-base"]');
    const content = meta?.getAttribute("content")?.trim();
    if (content) return content.replace(/\/+$/, "");
  }
  try {
    return new URL(".", import.meta.url).href.replace(/\/+$/, "");
  } catch {
    return "/_toolbox/ui";
  }
}

/**
 * @param {IconSize | undefined} size
 * @param {string} [extraClass=""]
 * @param {string} [iconName=""]
 * @returns {{ px: number, cls: string }}
 */
function resolveSize(size, extraClass = "", iconName = "") {
  if (typeof size === "number" && Number.isFinite(size) && size > 0) {
    const cls = size <= 12 ? "ui-icon-sm" : size >= 18 ? "ui-icon-lg" : size >= 16 ? "ui-icon-md" : "";
    return { px: size, cls };
  }
  const key = String(size || "").trim().toLowerCase();
  if (key in SIZE_MAP) return SIZE_MAP[key];
  const numeric = Number(key);
  if (Number.isFinite(numeric) && numeric > 0) {
    const cls = numeric <= 12 ? "ui-icon-sm" : numeric >= 18 ? "ui-icon-lg" : numeric >= 16 ? "ui-icon-md" : "";
    return { px: numeric, cls };
  }
  if (extraClass.includes("ui-icon-sm")) return SIZE_MAP.sm;
  if (extraClass.includes("ui-icon-lg")) return SIZE_MAP.lg;
  if (extraClass.includes("ui-icon-md")) return SIZE_MAP.md;
  if (iconName === "robot") return SIZE_MAP.md;
  return { px: 14, cls: "" };
}

/**
 * Create a crisp same-origin SVG <use> icon node referencing icons.svg#tb-icon-<name>.
 * Zero sparkles icon — Classic Robot is the sole suite AI signifier.
 *
 * @param {IconName | string} name
 * @param {TbIconOptions | IconSize} [opts]
 * @returns {SVGSVGElement}
 */
export function tbIcon(name, opts = {}) {
  /** @type {TbIconOptions} */
  const normalized =
    typeof opts === "string" || typeof opts === "number" ? { size: opts } : opts || {};
  const safeName = ICON_NAME_SET.has(String(name)) ? String(name) : "info";
  const extraClass = String(normalized.className || "").trim();
  const { px, cls } = resolveSize(normalized.size, extraClass, safeName);

  const svg = /** @type {SVGSVGElement} */ (document.createElementNS(SVG_NS, "svg"));
  const classes = ["ui-icon"];
  if (cls && !extraClass.includes(cls)) classes.push(cls);
  if (safeName === "robot" && !extraClass.includes("robot-icon")) classes.push("robot-icon");
  if (extraClass) classes.push(extraClass);
  svg.setAttribute("class", classes.join(" "));
  svg.setAttribute("width", String(px));
  svg.setAttribute("height", String(px));
  svg.setAttribute("focusable", "false");

  const label = String(normalized.label || "").trim();
  if (label && normalized.decorative === false) {
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", label);
  } else {
    svg.setAttribute("aria-hidden", "true");
  }

  const use = document.createElementNS(SVG_NS, "use");
  const href = `${getUiBase()}/icons.svg#tb-icon-${safeName}`;
  use.setAttribute("href", href);
  svg.append(use);
  return svg;
}

/**
 * Backwards-compatible drop-in replacement for legacy per-app makeUiIcon(kind, extraClass).
 * @param {IconName | string} name
 * @param {string} [extraClass=""]
 * @returns {SVGSVGElement}
 */
export function makeUiIcon(name, extraClass = "") {
  return tbIcon(name, { className: extraClass });
}

const BaseElement = /** @type {typeof HTMLElement} */ (
  typeof HTMLElement !== "undefined" ? HTMLElement : class {}
);

/** Light-DOM Custom Element: <tb-icon name="close" size="sm"></tb-icon> */
export class TbIconElement extends BaseElement {
  static get observedAttributes() {
    return ["name", "size", "label"];
  }

  connectedCallback() {
    this._render();
  }

  attributeChangedCallback() {
    if (this.isConnected) this._render();
  }

  /** @returns {void} */
  _render() {
    const name = this.getAttribute("name") || "info";
    const size = this.getAttribute("size") || "";
    const label = this.getAttribute("label") || "";
    const { px } = resolveSize(size, "", name);
    this.style.setProperty("--icon-size", `${px}px`);
    const svg = tbIcon(name, {
      size: px,
      label,
      decorative: !label,
    });
    this.replaceChildren(svg);
  }
}

/** @returns {void} */
export function registerIconElement() {
  if (typeof customElements !== "undefined" && !customElements.get("tb-icon")) {
    customElements.define("tb-icon", TbIconElement);
  }
}

registerIconElement();
