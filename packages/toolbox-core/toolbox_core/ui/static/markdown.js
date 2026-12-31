/* Personal Toolbox Shared UI Chassis — Canonical XSS-Safe Markdown Renderer */

import { disableAutofill } from "./autofill.js";
import { tbIcon } from "./icons.js";
import { safeHttpUrl } from "./url.js";

/**
 * @typedef {object} RenderMarkdownOptions
 * @property {((container: HTMLElement) => void) | null} [renderMath]
 */

/**
 * @param {string} raw
 * @returns {string}
 */
function safeUrl(raw) {
  return safeHttpUrl(raw, { allowRelative: true });
}

/**
 * @param {string} text
 * @returns {boolean}
 */
function fallbackCopy(text) {
  const prevFocus =
    typeof document !== "undefined" &&
    typeof HTMLElement !== "undefined" &&
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
  const ta = document.createElement("textarea");
  disableAutofill(ta);
  ta.value = String(text || "");
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.append(ta);
  ta.select();
  let ok = false;
  try {
    ok = Boolean(document.execCommand("copy"));
  } catch {
    ok = false;
  } finally {
    ta.remove();
    if (prevFocus && prevFocus.isConnected && typeof prevFocus.focus === "function") {
      prevFocus.focus({ preventScroll: true });
    }
  }
  return ok;
}

/**
 * Copy plain text to the system clipboard with a textarea fallback.
 * @param {string} text
 * @returns {Promise<boolean>}
 */
export function copyText(text) {
  const value = String(text || "");
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(value).then(
      () => true,
      () => fallbackCopy(value),
    );
  }
  return Promise.resolve(fallbackCopy(value));
}

/**
 * @param {HTMLElement} parent
 * @param {string} text
 * @param {number} [depth=0]
 * @returns {void}
 */
function appendInline(parent, text, depth = 0) {
  if (!text) return;
  if (depth > 4) {
    parent.append(document.createTextNode(text));
    return;
  }

  const pattern =
    /(`([^`\n]+)`|\[([^\]\n]+)\]\(([^)\n]+)\)|\*\*([^*\n]+?(?:\*[^*\n]+?)*)\*\*|\*([^*\n]+?)\*|~~([^~\n]+?)~~)/g;
  let last = 0;
  /** @type {RegExpExecArray | null} */
  let match;
  while ((match = pattern.exec(text)) !== null) {
    if (match[0].length === 0) {
      pattern.lastIndex += 1;
      continue;
    }
    if (match.index > last) {
      parent.append(document.createTextNode(text.slice(last, match.index)));
    }
    if (match[2] !== undefined) {
      const code = document.createElement("code");
      code.textContent = match[2];
      parent.append(code);
    } else if (match[3] !== undefined && match[4] !== undefined) {
      const href = safeUrl(match[4]);
      if (href) {
        const a = document.createElement("a");
        a.href = href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = match[3];
        parent.append(a);
      } else {
        parent.append(document.createTextNode(match[3]));
      }
    } else if (match[5] !== undefined) {
      const strong = document.createElement("strong");
      appendInline(strong, match[5], depth + 1);
      parent.append(strong);
    } else if (match[6] !== undefined) {
      const em = document.createElement("em");
      appendInline(em, match[6], depth + 1);
      parent.append(em);
    } else if (match[7] !== undefined) {
      const del = document.createElement("del");
      appendInline(del, match[7], depth + 1);
      parent.append(del);
    }
    last = pattern.lastIndex;
  }

  if (last < text.length) {
    parent.append(document.createTextNode(text.slice(last)));
  }
}

/**
 * @param {string} line
 * @returns {boolean}
 */
function isTableSeparator(line) {
  return /^\s*\|?[\s:-]+\|[\s|:-]+$/.test(line);
}

/**
 * @param {string} line
 * @returns {boolean}
 */
function isBlockStarter(line) {
  const trimmed = line.trim();
  if (!trimmed) return true;
  if (line.trimStart().startsWith("```")) return true;
  if (/^([-*_])\1{2,}$/.test(trimmed.replace(/\s+/g, ""))) return true;
  if (/^#{1,6}\s+/.test(line)) return true;
  if (line.startsWith(">")) return true;
  if (/^\s*([-*]|\d+\.)\s+/.test(line)) return true;
  return false;
}

/**
 * Render inline markdown safely into a target container (zero innerHTML / zero XSS).
 * @param {HTMLElement | null | undefined} container
 * @param {string} text
 * @returns {void}
 */
export function renderInlineMarkdown(container, text) {
  if (!container) return;
  container.replaceChildren();
  appendInline(container, String(text || ""), 0);
}

/**
 * Render block + inline markdown safely into `container` using pure DOM nodes.
 * Supports headings, paragraphs, lists, blockquotes, horizontal rules, GFM tables,
 * fenced code blocks with SVG Copy buttons, and optional KaTeX / math post-hook.
 *
 * @param {HTMLElement | null | undefined} container
 * @param {string} source
 * @param {RenderMarkdownOptions} [options]
 * @returns {void}
 */
export function renderMarkdown(container, source, { renderMath = null } = {}) {
  if (!container) return;
  container.replaceChildren();
  const lines = String(source || "").replace(/\r\n/g, "\n").split("\n");
  let i = 0;

  while (i < lines.length) {
    const startI = i;
    const line = lines[i];
    const trimmed = line.trim();

    if (line.trimStart().startsWith("```")) {
      const lang = line.trimStart().slice(3).trim();
      /** @type {string[]} */
      const codeLines = [];
      i += 1;
      while (i < lines.length && !lines[i].trimStart().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;

      const codeText = codeLines.join("\n");
      const wrap = document.createElement("div");
      wrap.className = "code-block-wrap";

      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "copy-code-btn";
      copyBtn.setAttribute("aria-label", "Copy code block");
      /** @param {boolean} copied */
      const setVisual = (copied) => {
        const span = document.createElement("span");
        span.textContent = copied ? "Copied" : "Copy";
        copyBtn.replaceChildren(tbIcon(copied ? "check" : "copy", "sm"), span);
      };
      setVisual(false);
      copyBtn.addEventListener("click", async () => {
        await copyText(codeText);
        setVisual(true);
        window.setTimeout(() => setVisual(false), 1600);
      });

      const pre = document.createElement("pre");
      const code = document.createElement("code");
      if (lang) code.dataset.lang = lang;
      code.textContent = codeText;
      pre.append(code);
      wrap.append(copyBtn, pre);
      container.append(wrap);
      continue;
    }

    if (!trimmed) {
      i += 1;
      continue;
    }

    if (/^([-*_])\1{2,}$/.test(trimmed.replace(/\s+/g, ""))) {
      container.append(document.createElement("hr"));
      i += 1;
      continue;
    }

    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      const level = Math.min(heading[1].length + 1, 5);
      const h = document.createElement(`h${level}`);
      appendInline(h, heading[2]);
      container.append(h);
      i += 1;
      continue;
    }

    if (line.startsWith(">")) {
      const bq = document.createElement("blockquote");
      /** @type {string[]} */
      const quoteLines = [];
      while (i < lines.length && lines[i].startsWith(">")) {
        quoteLines.push(lines[i].replace(/^>\s?/, ""));
        i += 1;
      }
      appendInline(bq, quoteLines.join(" "));
      container.append(bq);
      continue;
    }

    if (/^\s*[-*]\s+/.test(line) || /^\s*\d+\.\s+/.test(line)) {
      const ordered = /^\s*\d+\.\s+/.test(line);
      const list = document.createElement(ordered ? "ol" : "ul");
      const itemRe = ordered ? /^\s*\d+\.\s+(.*)$/ : /^\s*[-*]\s+(.*)$/;
      while (i < lines.length && itemRe.test(lines[i])) {
        const m = lines[i].match(itemRe);
        if (m) {
          const li = document.createElement("li");
          appendInline(li, m[1]);
          list.append(li);
        }
        i += 1;
      }
      container.append(list);
      if (i <= startI) i = startI + 1;
      continue;
    }

    if (line.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      /** @param {string} row */
      const parseRow = (row) =>
        row
          .trim()
          .replace(/^\||\|$/g, "")
          .split("|")
          .map((cell) => cell.trim());
      const headers = parseRow(line);
      i += 2;

      const wrap = document.createElement("div");
      wrap.className = "table-wrapper";
      wrap.tabIndex = 0;
      wrap.setAttribute("role", "region");
      wrap.setAttribute("aria-label", "Data table");

      const table = document.createElement("table");
      const thead = document.createElement("thead");
      const trH = document.createElement("tr");
      for (const hText of headers) {
        const th = document.createElement("th");
        th.scope = "col";
        appendInline(th, hText);
        trH.append(th);
      }
      thead.append(trH);
      table.append(thead);

      const tbody = document.createElement("tbody");
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        const tr = document.createElement("tr");
        for (const cell of parseRow(lines[i])) {
          const td = document.createElement("td");
          appendInline(td, cell);
          tr.append(td);
        }
        tbody.append(tr);
        i += 1;
      }
      table.append(tbody);
      wrap.append(table);
      container.append(wrap);
      continue;
    }

    const paraLines = [line];
    i += 1;
    while (i < lines.length && !isBlockStarter(lines[i])) {
      if (lines[i].includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
        break;
      }
      paraLines.push(lines[i]);
      i += 1;
    }
    const p = document.createElement("p");
    appendInline(p, paraLines.join(" "));
    container.append(p);

    if (i <= startI) i = startI + 1;
  }

  if (typeof renderMath === "function") {
    try {
      renderMath(container);
    } catch {
      // ignore math rendering errors
    }
  }
}
