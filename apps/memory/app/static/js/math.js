/* Memory — KaTeX Math Rendering Post-Hook on Shared Toolbox Markdown */

import {
  renderInlineMarkdown as renderSharedInlineMarkdown,
  renderMarkdown as renderSharedMarkdown,
} from "toolbox-ui";

const MATH_TOKEN_RE =
  /(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\((?:\\.|[^\\)\n])+?\\\)|\$(?!\s)(?:\\.|[^$\\\n])+?(?<!\s)\$)/g;

/**
 * Render a single TeX expression into a DOM node using KaTeX when loaded.
 * @param {string} tex
 * @param {boolean} [displayMode=false]
 * @returns {HTMLElement}
 */
export function renderMathNode(tex, displayMode = false) {
  const clean = String(tex || "").trim();
  const host = document.createElement(displayMode ? "div" : "span");
  host.className = displayMode ? "math-block" : "math-inline";
  const katexObj =
    typeof window !== "undefined" ? /** @type {any} */ (window).katex : null;
  if (katexObj && typeof katexObj.render === "function") {
    try {
      katexObj.render(clean, host, {
        displayMode,
        throwOnError: false,
        strict: false,
        trust: false,
      });
      return host;
    } catch {
      // fall through to readable code fallback
    }
  }
  const code = document.createElement("code");
  code.textContent = clean;
  host.append(code);
  return host;
}

/**
 * Walk text nodes inside a rendered container and upgrade LaTeX math tokens to KaTeX.
 * @param {HTMLElement | null} container
 */
export function renderMathInContainer(container) {
  if (!container) return;
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
  /** @type {Text[]} */
  const textNodes = [];
  let node;
  while ((node = walker.nextNode())) {
    const val = node.nodeValue || "";
    if (!val.includes("$") && !val.includes("\\(") && !val.includes("\\[")) continue;
    const parent = node.parentElement;
    if (!parent || parent.closest("code, pre, script, style, .katex, .math-block, .math-inline")) {
      continue;
    }
    textNodes.push(/** @type {Text} */ (node));
  }
  for (const textNode of textNodes) {
    const src = textNode.nodeValue || "";
    MATH_TOKEN_RE.lastIndex = 0;
    let last = 0;
    let match;
    const frag = document.createDocumentFragment();
    let changed = false;
    while ((match = MATH_TOKEN_RE.exec(src)) !== null) {
      const token = match[0];
      if (match.index > last) {
        frag.append(document.createTextNode(src.slice(last, match.index)));
      }
      let displayMode = false;
      let inner = "";
      if (token.startsWith("$$") && token.endsWith("$$")) {
        displayMode = true;
        inner = token.slice(2, -2);
      } else if (token.startsWith("\\[") && token.endsWith("\\]")) {
        displayMode = true;
        inner = token.slice(2, -2);
      } else if (token.startsWith("\\(") && token.endsWith("\\)")) {
        displayMode = false;
        inner = token.slice(2, -2);
      } else if (token.startsWith("$") && token.endsWith("$")) {
        displayMode = false;
        inner = token.slice(1, -1);
      }
      if (inner.trim()) {
        frag.append(renderMathNode(inner, displayMode));
        changed = true;
      } else {
        frag.append(document.createTextNode(token));
      }
      last = MATH_TOKEN_RE.lastIndex;
    }
    if (!changed) continue;
    if (last < src.length) {
      frag.append(document.createTextNode(src.slice(last)));
    }
    textNode.parentNode?.replaceChild(frag, textNode);
  }
}

/**
 * Render block Markdown with KaTeX math support.
 * @param {HTMLElement} container
 * @param {string} source
 */
export function renderMemoryMarkdown(container, source) {
  renderSharedMarkdown(container, source, { renderMath: renderMathInContainer });
}

/**
 * Render inline Markdown with KaTeX math support.
 * @param {HTMLElement} container
 * @param {string} text
 */
export function renderMemoryInlineMarkdown(container, text) {
  renderSharedInlineMarkdown(container, text);
  renderMathInContainer(container);
}
