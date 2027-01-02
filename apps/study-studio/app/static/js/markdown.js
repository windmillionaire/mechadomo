import { renderMarkdown, showToast } from "toolbox-ui";
import { els } from "./dom.js";
import { cleanPreviewText, state } from "./state.js";

function renderKatexElement(tex, display) {
  const el = document.createElement(display ? "div" : "span");
  el.className = display ? "math-block" : "math-inline";
  if (window.katex && typeof window.katex.render === "function") {
    try {
      window.katex.render(tex, el, {
        displayMode: Boolean(display),
        throwOnError: false,
        strict: "ignore",
      });
    } catch {
      el.textContent = display ? `$$${tex}$$` : `$${tex}$`;
    }
  } else {
    el.textContent = display ? `$$${tex}$$` : `$${tex}$`;
  }
  return el;
}

/**
 * Safely render inline/display KaTeX math inside a plain-text user chat bubble.
 * Non-math text (including any raw HTML) is inserted strictly as Text nodes.
 * @param {HTMLElement | null | undefined} container
 * @param {string} source
 */
export function renderUserPromptMath(container, source) {
  if (!container) return;
  container.replaceChildren();
  const raw = String(source || "").replace(/\r\n/g, "\n");
  if (!raw) return;

  const tokens = [];
  const pushToken = (item) => {
    const idx = tokens.length;
    tokens.push(item);
    return `\uE000TBUTOK${idx}\uE001`;
  };

  const fenceSplit = raw.split(/(```[\s\S]*?```|```[\s\S]*$)/g);
  const tokenized = fenceSplit
    .map((segment, segIdx) => {
      if (segIdx % 2 === 1) return segment;
      const codeSplit = segment.split(/(`[^`\n]+`)/g);
      return codeSplit
        .map((chunk, cIdx) => {
          if (cIdx % 2 === 1) return chunk;
          let s = chunk;
          s = s.replace(/\\\$/g, () => pushToken({ type: "dollar" }));
          s = s.replace(/\$\$([\s\S]+?)\$\$/g, (_, tex) => pushToken({ type: "math", tex: tex.trim(), display: true }));
          s = s.replace(/\\\[([\s\S]+?)\\\]/g, (_, tex) => pushToken({ type: "math", tex: tex.trim(), display: true }));
          s = s.replace(/\\\(([^)\n]+?)\\\)/g, (_, tex) => pushToken({ type: "math", tex: tex.trim(), display: false }));
          s = s.replace(/(?<!\$)\$(?!\s|\$)([^$\n]+?)(?<!\s|\$)\$(?!\$)/g, (_, tex) =>
            pushToken({ type: "math", tex: tex.trim(), display: false }),
          );
          return s;
        })
        .join("");
    })
    .join("");

  if (tokens.length === 0) {
    container.textContent = raw;
    return;
  }

  const frag = document.createDocumentFragment();
  const tokenRe = /\uE000TBUTOK(\d+)\uE001/g;
  let last = 0;
  let m;
  while ((m = tokenRe.exec(tokenized)) !== null) {
    if (m.index > last) {
      frag.append(document.createTextNode(tokenized.slice(last, m.index)));
    }
    const tok = tokens[Number(m[1])];
    if (!tok) {
      frag.append(document.createTextNode(m[0]));
    } else if (tok.type === "dollar") {
      frag.append(document.createTextNode("$"));
    } else if (tok.type === "math") {
      frag.append(renderKatexElement(tok.tex, tok.display));
    }
    last = tokenRe.lastIndex;
  }
  if (last < tokenized.length) {
    frag.append(document.createTextNode(tokenized.slice(last)));
  }
  container.append(frag);
}

/**
 * Keep ordered and unordered lists contiguous around display-math blocks and
 * preserve explicit `<ol start="N">` numbering when an ordered list resumes after a block.
 * @param {string} tokenized
 * @param {Array<Record<string, any>>} tokens
 * @param {(item: Record<string, any>) => string} pushToken
 * @returns {string}
 */
export function preserveMarkdownListsAroundMath(tokenized, tokens, pushToken) {
  const isDisplayMathLine = (line) => {
    const trimmed = String(line || "").trim();
    if (!trimmed) return false;
    const parts = trimmed.split(/\s+/);
    return parts.every((part) => {
      const m = /^\uE000TBTOK(\d+)\uE001$/.exec(part);
      if (!m) return false;
      const tok = tokens[Number(m[1])];
      return Boolean(tok && tok.type === "math" && tok.display);
    });
  };

  const lines = String(tokenized || "").split("\n");
  /** @type {string[]} */
  const merged = [];
  let inFence = false;
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    if (line.trimStart().startsWith("```")) {
      inFence = !inFence;
      merged.push(line);
      i += 1;
      continue;
    }
    if (inFence) {
      merged.push(line);
      i += 1;
      continue;
    }

    const ordMatch = /^(\s*)(\d+)\.\s+(.*)$/.exec(line);
    const ulMatch = !ordMatch ? /^(\s*)[-*]\s+(.*)$/.exec(line) : null;
    if (!ordMatch && !ulMatch) {
      merged.push(line);
      i += 1;
      continue;
    }

    const isOrdered = Boolean(ordMatch);
    let combined = line;
    let j = i + 1;

    // 1. Fold immediately following indented display-math continuation lines into this list item
    while (j < lines.length && /^\s+/.test(lines[j]) && isDisplayMathLine(lines[j])) {
      combined += ` ${lines[j].trim()}`;
      j += 1;
    }

    // 2. Fold loose display-math lines separated by blank lines when followed by another list item of the same kind
    while (j < lines.length) {
      let k = j;
      while (k < lines.length && lines[k].trim() === "") k += 1;
      const mathStart = k;
      /** @type {string[]} */
      const mathChunks = [];
      while (k < lines.length && isDisplayMathLine(lines[k])) {
        mathChunks.push(lines[k].trim());
        k += 1;
        while (k < lines.length && lines[k].trim() === "") k += 1;
      }
      if (mathChunks.length === 0 || k >= lines.length) break;
      const nextSameList = isOrdered
        ? /^\s*\d+\.\s+/.test(lines[k])
        : /^\s*[-*]\s+/.test(lines[k]);
      const wasIndentedMath = mathStart < lines.length && /^\s+/.test(lines[mathStart]);
      if (nextSameList || wasIndentedMath) {
        combined += ` ${mathChunks.join(" ")}`;
        j = k;
      } else {
        break;
      }
    }

    merged.push(combined);
    i = j;
  }

  // Stamp explicit `<ol start="N">` markers on any ordered list that begins at N > 1
  const out = [];
  let inFence2 = false;
  let inOrderedList = false;
  for (const line of merged) {
    if (line.trimStart().startsWith("```")) {
      inFence2 = !inFence2;
      inOrderedList = false;
      out.push(line);
      continue;
    }
    if (inFence2) {
      out.push(line);
      continue;
    }
    const ord = /^(\s*)(\d+)\.\s+(.*)$/.exec(line);
    if (ord) {
      const num = Number(ord[2]);
      if (!inOrderedList && Number.isFinite(num) && num > 1) {
        const startTok = pushToken({ type: "olstart", start: num });
        out.push(`${ord[1]}${ord[2]}. ${startTok}${ord[3]}`);
      } else {
        out.push(line);
      }
      inOrderedList = true;
    } else {
      inOrderedList = false;
      out.push(line);
    }
  }

  return out.join("\n");
}

export function renderStudyMarkdown(container, source) {
  if (!container) return;
  const tokens = [];
  const pushToken = (item) => {
    const idx = tokens.length;
    tokens.push(item);
    return `\uE000TBTOK${idx}\uE001`;
  };

  const raw = String(source || "").replace(/\r\n/g, "\n");
  // Split around fenced code blocks so code content is never touched by math/link tokenizers
  const fenceSplit = raw.split(/(```[\s\S]*?```|```[\s\S]*$)/g);
  const tokenizedRaw = fenceSplit
    .map((segment, segIdx) => {
      if (segIdx % 2 === 1) return segment;
      // Preserve inline code spans first
      const codeSplit = segment.split(/(`[^`\n]+`)/g);
      return codeSplit
        .map((chunk, cIdx) => {
          if (cIdx % 2 === 1) return chunk;
          let s = chunk;
          // Workspace file links: [label](file:///workspace/(uploads|artifacts)/...)
          s = s.replace(
            /\[([^\]\n]+)\]\(file:\/\/\/workspace\/((?:uploads|artifacts)\/[^)\s]+)\)/g,
            (_, label, relPath) => pushToken({ type: "wslink", label: label.trim(), relPath: relPath.trim() }),
          );
          // Escaped dollar signs
          s = s.replace(/\\\$/g, () => pushToken({ type: "dollar" }));
          // Display math: $$...$$ and \[...\]
          s = s.replace(/\$\$([\s\S]+?)\$\$/g, (_, tex) => pushToken({ type: "math", tex: tex.trim(), display: true }));
          s = s.replace(/\\\[([\s\S]+?)\\\]/g, (_, tex) => pushToken({ type: "math", tex: tex.trim(), display: true }));
          // Inline math: \(...\) and $...$
          s = s.replace(/\\\(([^)\n]+?)\\\)/g, (_, tex) => pushToken({ type: "math", tex: tex.trim(), display: false }));
          s = s.replace(/(?<!\$)\$(?!\s|\$)([^$\n]+?)(?<!\s|\$)\$(?!\$)/g, (_, tex) =>
            pushToken({ type: "math", tex: tex.trim(), display: false }),
          );
          return s;
        })
        .join("");
    })
    .join("");
  const tokenized = preserveMarkdownListsAroundMath(tokenizedRaw, tokens, pushToken);

  const renderMath = (root) => {
    if (tokens.length > 0) {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      const textNodes = [];
      let node;
      while ((node = walker.nextNode())) {
        if (node.nodeValue && node.nodeValue.includes("\uE000TBTOK")) {
          if (!node.parentElement?.closest("pre, code")) {
            textNodes.push(node);
          }
        }
      }

      const tokenRe = /\uE000TBTOK(\d+)\uE001/g;
      for (const tn of textNodes) {
        const val = tn.nodeValue || "";
        tokenRe.lastIndex = 0;
        const frag = document.createDocumentFragment();
        let last = 0;
        let m;
        while ((m = tokenRe.exec(val)) !== null) {
          if (m.index > last) {
            frag.append(document.createTextNode(val.slice(last, m.index)));
          }
          const tok = tokens[Number(m[1])];
          if (!tok) {
            frag.append(document.createTextNode(m[0]));
          } else if (tok.type === "olstart") {
            const li = tn.parentElement?.closest("li");
            const ol = li?.parentElement;
            if (ol && ol.tagName === "OL" && ol.firstElementChild === li) {
              ol.setAttribute("start", String(tok.start));
              /** @type {HTMLOListElement} */ (ol).start = tok.start;
            }
          } else if (tok.type === "dollar") {
            frag.append(document.createTextNode("$"));
          } else if (tok.type === "wslink") {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "inline-workspace-link";
            btn.dataset.workspacePath = tok.relPath;
            btn.textContent = tok.label || tok.relPath;
            frag.append(btn);
          } else if (tok.type === "math") {
            frag.append(renderKatexElement(tok.tex, tok.display));
          }
          last = tokenRe.lastIndex;
        }
        if (last < val.length) {
          frag.append(document.createTextNode(val.slice(last)));
        }
        tn.replaceWith(frag);
      }

      // Unwrap <p> elements whose only meaningful child is a block-level .math-block
      for (const p of Array.from(root.querySelectorAll("p"))) {
        const meaningful = Array.from(p.childNodes).filter(
          (n) => n.nodeType !== Node.TEXT_NODE || (n.nodeValue || "").trim() !== "",
        );
        if (meaningful.length === 1 && meaningful[0].nodeType === Node.ELEMENT_NODE && meaningful[0].classList?.contains("math-block")) {
          p.replaceWith(meaningful[0]);
        }
      }
    }

    // Add responsive mobile card-stacking labels on 3+ column markdown tables
    for (const wrap of root.querySelectorAll(".table-wrapper")) {
      wrap.classList.add("tb-table-wrapper");
      if (!wrap.hasAttribute("tabindex")) wrap.setAttribute("tabindex", "0");
      if (!wrap.hasAttribute("role")) wrap.setAttribute("role", "region");
      if (!wrap.hasAttribute("aria-label")) wrap.setAttribute("aria-label", "Reference table");
      const headers = Array.from(wrap.querySelectorAll("thead th")).map((th) => (th.textContent || "").trim());
      if (headers.length >= 3) {
        wrap.classList.add("stackable");
        for (const tr of wrap.querySelectorAll("tbody tr")) {
          Array.from(tr.querySelectorAll("td")).forEach((td, idx) => {
            if (headers[idx]) td.dataset.label = headers[idx];
          });
        }
      }
    }
  };

  renderMarkdown(container, tokenized, { renderMath });
}

export const DEFENSIVE_PROPOSAL_TAGS = ["study-proposal", "practice-test-json", "test-json", "results-json"];

export function sanitizeDefensiveStream(rawText, { isFinal = false } = {}) {
  let cleaned = String(rawText || "");
  const titles = [];
  const malformedBlocks = [];
  let pendingProposals = 0;
  let buildingProposal = false;

  const peekTitle = (block) => {
    const m = block.match(/"title"\s*:\s*"((?:[^"\\]|\\.){1,120})"/);
    if (!m) return "";
    try {
      return String(JSON.parse(`"${m[1]}"`)).trim();
    } catch {
      return m[1].trim();
    }
  };

  for (const tag of DEFENSIVE_PROPOSAL_TAGS) {
    const escaped = tag.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const completeRe = new RegExp("```" + escaped + "(?:[ \\t]*(?:\\r?\\n|\\{))[\\s\\S]*?```", "gi");
    cleaned = cleaned.replace(completeRe, (match) => {
      if (isFinal) {
        malformedBlocks.push(match);
      } else {
        pendingProposals += 1;
        const t = peekTitle(match);
        if (t) titles.push(t);
      }
      return "";
    });
  }

  let earliestOpenIdx = -1;
  for (const tag of DEFENSIVE_PROPOSAL_TAGS) {
    const escaped = tag.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const openRe = new RegExp("```" + escaped + "(?:[ \\t]*(?:\\r?\\n|\\{|$))", "i");
    const idx = cleaned.search(openRe);
    if (idx !== -1 && (earliestOpenIdx === -1 || idx < earliestOpenIdx)) {
      earliestOpenIdx = idx;
    }
  }

  if (earliestOpenIdx !== -1) {
    const tail = cleaned.slice(earliestOpenIdx);
    cleaned = cleaned.slice(0, earliestOpenIdx);
    if (isFinal) {
      malformedBlocks.push(tail);
    } else {
      const t = peekTitle(tail);
      if (t) titles.push(t);
      buildingProposal = true;
      pendingProposals += 1;
    }
  } else if (!isFinal) {
    const lower = cleaned.toLowerCase();
    let bestK = 0;
    let showBuilding = false;
    for (const tag of DEFENSIVE_PROPOSAL_TAGS) {
      const marker = "```" + tag;
      const maxLen = Math.min(marker.length, cleaned.length);
      for (let k = maxLen; k >= 1; k -= 1) {
        const suffix = lower.slice(-k);
        if (!marker.startsWith(suffix)) continue;
        if (k > bestK) {
          bestK = k;
          showBuilding = k >= Math.min(6, marker.length);
        }
        break;
      }
    }
    if (bestK > 0) {
      cleaned = cleaned.slice(0, cleaned.length - bestK);
      if (showBuilding) buildingProposal = true;
    }
  }

  return {
    text: cleaned.trimEnd(),
    pendingProposals,
    buildingProposal,
    titles,
    malformedBlocks,
  };
}

export function renderProseSafe(container, rawText, { isFinal = false } = {}) {
  const res = sanitizeDefensiveStream(rawText, { isFinal });
  renderStudyMarkdown(container, res.text);

  if (!isFinal && (res.buildingProposal || res.pendingProposals > 0)) {
    const card = document.createElement("div");
    card.className = "proposal-card proposal-pending";
    const head = document.createElement("div");
    head.className = "proposal-pending-head";
    const spinner = document.createElement("progress");
    spinner.className = "tb-spinner tb-spinner-sm";
    spinner.setAttribute("aria-label", "Preparing");
    const strong = document.createElement("strong");
    strong.textContent = res.titles[0] ? `Preparing ${res.titles[0]}…` : "Preparing study artifact…";
    head.append(spinner, strong);
    card.append(head);
    container.append(card);
  }

  if (isFinal && res.malformedBlocks.length > 0) {
    for (const rawBlock of res.malformedBlocks) {
      const det = document.createElement("details");
      det.className = "proposal-malformed";
      const sum = document.createElement("summary");
      sum.textContent = "Raw structured block (collapsed)";
      const pre = document.createElement("pre");
      pre.textContent = rawBlock;
      det.append(sum, pre);
      container.append(det);
    }
  }
}

export function firstCleanLine(mdText, maxLen = 110) {
  const clean = sanitizeDefensiveStream(mdText || "", { isFinal: true }).text;
  const line = clean
    .split("\n")
    .map((l) => cleanPreviewText(l.replace(/^#+\s*/, "").replace(/[*_`>]+/g, "")))
    .find((l) => l.length > 0) || "";
  return line.length > maxLen ? `${line.slice(0, maxLen - 1)}…` : line;
}

/* St3: Highlight-to-Ask Floating Popover with LaTeX extraction */

export function extractSelectionWithLatex(selection) {
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) return "";
  const range = selection.getRangeAt(0);
  const startNode = range.startContainer;
  const endNode = range.endContainer;
  const startEl = startNode.nodeType === Node.ELEMENT_NODE ? startNode : startNode.parentElement;
  const endEl = endNode.nodeType === Node.ELEMENT_NODE ? endNode : endNode.parentElement;
  if (!startEl || !endEl) return "";

  // Case 1: entire selection lies inside a single rendered KaTeX math element
  const startMath = startEl.closest(".math-block, .math-inline, .katex-display, .katex");
  const endMath = endEl.closest(".math-block, .math-inline, .katex-display, .katex");
  if (startMath && startMath === endMath) {
    const ann = startMath.querySelector('annotation[encoding="application/x-tex"]');
    if (ann?.textContent) {
      const tex = ann.textContent.trim();
      const isDisplay = startMath.classList.contains("math-block")
        || startMath.classList.contains("katex-display")
        || Boolean(startMath.closest(".math-block, .katex-display"));
      return isDisplay ? `$$${tex}$$` : `$${tex}$`;
    }
  }

  // Case 2: general selection spanning prose and possibly multiple KaTeX nodes
  const frag = range.cloneContents();
  const wrapper = document.createElement("div");
  wrapper.append(frag);

  for (const chrome of wrapper.querySelectorAll(".copy-code-btn, button")) {
    chrome.remove();
  }

  for (const mathEl of wrapper.querySelectorAll(".math-block, .math-inline, .katex-display, .katex")) {
    if (!wrapper.contains(mathEl)) continue;
    const ann = mathEl.querySelector('annotation[encoding="application/x-tex"]');
    if (!ann?.textContent) continue;
    const tex = ann.textContent.trim();
    const isDisplay = mathEl.classList.contains("math-block")
      || mathEl.classList.contains("katex-display")
      || Boolean(mathEl.closest(".math-block, .katex-display"));
    mathEl.replaceWith(document.createTextNode(isDisplay ? `$$${tex}$$` : `$${tex}$`));
  }

  // Clean up any partial math fragment that kept .katex-mathml or .katex-html
  for (const mathml of wrapper.querySelectorAll(".katex-mathml")) {
    if (!wrapper.contains(mathml)) continue;
    const ann = mathml.querySelector('annotation[encoding="application/x-tex"]');
    if (ann?.textContent) {
      mathml.replaceWith(document.createTextNode(`$${ann.textContent.trim()}$`));
    } else {
      mathml.remove();
    }
  }
  for (const htmlFallback of wrapper.querySelectorAll(".katex-html")) {
    if (wrapper.contains(htmlFallback)) htmlFallback.remove();
  }

  const text = (wrapper.textContent || "")
    .replace(/\r\n/g, "\n")
    .replace(/[ \t]+/g, " ")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
  return text.slice(0, 1200);
}

function selectionInsideAssistantProse(selection) {
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) return false;
  const range = selection.getRangeAt(0);
  const nodeToEl = (n) => (n?.nodeType === Node.ELEMENT_NODE ? n : n?.parentElement);
  const startEl = nodeToEl(range.startContainer);
  const endEl = nodeToEl(range.endContainer);
  if (!startEl || !endEl) return false;
  const startProse = startEl.closest("#turn-list .assistant-card .prose");
  const endProse = endEl.closest("#turn-list .assistant-card .prose");
  if (!startProse || !endProse || startProse !== endProse) return false;
  if (startEl.closest(".copy-code-btn, button") && endEl.closest(".copy-code-btn, button")) {
    return false;
  }
  return true;
}

let selectionCheckTimer = null;

export function hideSelectionPopover() {
  if (selectionCheckTimer !== null) {
    clearTimeout(selectionCheckTimer);
    selectionCheckTimer = null;
  }
  state.selectionSnippet = "";
  if (els.selectionAskPopover) {
    els.selectionAskPopover.hidden = true;
  }
}

function positionSelectionPopover(range) {
  const pop = els.selectionAskPopover;
  if (!pop || !range) return;
  let rect = range.getBoundingClientRect();
  if ((!rect || (rect.width === 0 && rect.height === 0)) && range.getClientRects().length > 0) {
    rect = range.getClientRects()[0];
  }
  if (!rect || (rect.width === 0 && rect.height === 0)) {
    hideSelectionPopover();
    return;
  }

  const busy = Boolean(state.streaming || state.bgRunning);
  for (const b of pop.querySelectorAll("[data-sel-action]")) {
    b.disabled = busy && b.dataset.selAction !== "quote";
  }

  pop.hidden = false;
  const vv = window.visualViewport;
  const vw = vv ? vv.width : window.innerWidth;
  const vh = vv ? vv.height : window.innerHeight;
  const vLeft = vv ? vv.offsetLeft : 0;
  const vTop = vv ? vv.offsetTop : 0;
  const popW = pop.offsetWidth || 280;
  const popH = pop.offsetHeight || 40;
  const anchorCenterX = rect.left + rect.width / 2;
  const left = Math.max(vLeft + 8, Math.min(vLeft + vw - popW - 8, anchorCenterX - popW / 2));
  let top = rect.top - popH - 10;
  if (top < vTop + 8) {
    top = Math.min(vTop + vh - popH - 8, rect.bottom + 10);
  }
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(Math.max(vTop + 8, Math.min(vTop + vh - popH - 8, top)))}px`;
}

function syncSelectionPopover() {
  if (els.appShell.hidden || !state.activeTopicId || document.querySelector("dialog[open]")) {
    hideSelectionPopover();
    return;
  }
  const sel = window.getSelection();
  if (!selectionInsideAssistantProse(sel)) {
    hideSelectionPopover();
    return;
  }
  const snippet = extractSelectionWithLatex(sel);
  if (!snippet || snippet.length < 2) {
    hideSelectionPopover();
    return;
  }
  state.selectionSnippet = snippet;
  positionSelectionPopover(sel.getRangeAt(0));
}

function scheduleSelectionCheck(delay = 60) {
  if (selectionCheckTimer !== null) clearTimeout(selectionCheckTimer);
  selectionCheckTimer = setTimeout(() => {
    selectionCheckTimer = null;
    syncSelectionPopover();
  }, delay);
}

export function initSelectionPopover({ sendPrompt, resizeComposer }) {
  if (!els.selectionAskPopover) return;

  els.selectionAskPopover.addEventListener("pointerdown", (e) => {
    e.preventDefault();
  });
  els.selectionAskPopover.addEventListener("mousedown", (e) => {
    e.preventDefault();
  });

  // Roving tabindex fallback for toolbar when native focusgroup is unsupported
  if (!("focusGroup" in HTMLElement.prototype)) {
    const items = Array.from(els.selectionAskPopover.querySelectorAll("button"));
    items.forEach((b, i) => { b.tabIndex = i === 0 ? 0 : -1; });
    els.selectionAskPopover.addEventListener("focusin", ({ target }) => {
      if (items.includes(target)) {
        items.forEach((b) => { b.tabIndex = b === target ? 0 : -1; });
      }
    });
    els.selectionAskPopover.addEventListener("keydown", (e) => {
      const idx = items.indexOf(document.activeElement);
      if (idx < 0) return;
      const rtl = getComputedStyle(els.selectionAskPopover).direction === "rtl";
      let nextIdx = -1;
      if (e.key === "ArrowRight") nextIdx = (idx + (rtl ? -1 : 1) + items.length) % items.length;
      else if (e.key === "ArrowLeft") nextIdx = (idx + (rtl ? 1 : -1) + items.length) % items.length;
      else if (e.key === "Home") nextIdx = 0;
      else if (e.key === "End") nextIdx = items.length - 1;
      if (nextIdx >= 0) {
        e.preventDefault();
        items[nextIdx].focus();
      }
    });
  }

  for (const btn of els.selectionAskPopover.querySelectorAll("[data-sel-action]")) {
    btn.addEventListener("click", async () => {
      const snippet = (state.selectionSnippet || "").trim();
      const action = btn.dataset.selAction;
      hideSelectionPopover();
      try { window.getSelection()?.removeAllRanges(); } catch { /* ignore */ }
      if (!snippet) return;

      const quoted = snippet.split("\n").map((line) => `> ${line}`).join("\n");
      if (action === "quote") {
        const cur = els.promptInput.value;
        const sep = cur && !cur.endsWith("\n") ? "\n\n" : "";
        els.promptInput.value = `${cur}${sep}${quoted}\n\n`;
        resizeComposer?.();
        els.promptInput.focus();
        const end = els.promptInput.value.length;
        els.promptInput.selectionStart = els.promptInput.selectionEnd = end;
        return;
      }

      if (state.streaming || state.bgRunning) {
        showToast("Wait for the current response to finish first.");
        return;
      }
      const prompts = {
        simpler: `Explain this part more simply with an intuitive analogy:\n\n${quoted}`,
        example: `Give me a concrete worked example illustrating this:\n\n${quoted}`,
        quiz: `Ask me one short check-for-understanding question about this (wait for my answer before explaining):\n\n${quoted}`,
      };
      const prompt = prompts[action];
      if (prompt) {
        await sendPrompt(prompt);
      }
    });
  }

  els.turnList.addEventListener("mouseup", () => scheduleSelectionCheck(20));
  els.turnList.addEventListener("touchend", () => scheduleSelectionCheck(120), { passive: true });
  els.turnList.addEventListener("keyup", () => scheduleSelectionCheck(40));
  document.addEventListener("selectionchange", () => scheduleSelectionCheck(120));
  els.chatScroll.addEventListener("scroll", hideSelectionPopover, { passive: true });
  window.addEventListener("resize", hideSelectionPopover, { passive: true });
  window.addEventListener("blur", hideSelectionPopover);
  document.addEventListener("pointerdown", (e) => {
    if (!els.selectionAskPopover.hidden && !els.selectionAskPopover.contains(e.target)) {
      hideSelectionPopover();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (els.appShell.hidden || document.querySelector("dialog[open]")) return;
    if (e.key === "Escape" && !els.selectionAskPopover.hidden) {
      hideSelectionPopover();
    }
  });
}
