function safeUrl(raw) {
  try {
    const parsed = new URL(raw, window.location.origin);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

function appendInline(parent, text, depth = 0) {
  if (!text) return;
  if (depth > 4) {
    parent.append(document.createTextNode(text));
    return;
  }
  const pattern = /(`([^`\n]+)`|\[([^\]\n]+)\]\(([^)\n]+)\)|\*\*([^*\n]+?(?:\*[^*\n]+?)*)\*\*|\*([^*\n]+?)\*|(https?:\/\/[^\s<>()]+(?:\([^\s<>()]*\)[^\s<>()]*)*))/g;
  let last = 0;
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
      let rawUrl = match[7];
      let trailing = "";
      while (/[.,;:!?]$/.test(rawUrl)) {
        trailing = rawUrl.slice(-1) + trailing;
        rawUrl = rawUrl.slice(0, -1);
      }
      const href = safeUrl(rawUrl);
      if (href) {
        const a = document.createElement("a");
        a.href = href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = rawUrl;
        parent.append(a);
        if (trailing) parent.append(document.createTextNode(trailing));
      } else {
        parent.append(document.createTextNode(match[7]));
      }
    }
    last = pattern.lastIndex;
  }
  if (last < text.length) {
    parent.append(document.createTextNode(text.slice(last)));
  }
}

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

function copyCodeText(text) {
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text).catch(() => fallbackCopy(text));
  }
  return Promise.resolve(fallbackCopy(text));
}

function fallbackCopy(text) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.append(ta);
  ta.select();
  try {
    document.execCommand("copy");
  } catch {
    // ignore
  }
  ta.remove();
}

export function renderMarkdown(container, source) {
  container.replaceChildren();
  const lines = String(source || "").replace(/\r\n/g, "\n").split("\n");
  let i = 0;

  while (i < lines.length) {
    const startI = i;
    const line = lines[i];
    const trimmed = line.trim();

    if (line.trimStart().startsWith("```")) {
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
      copyBtn.textContent = "Copy";
      copyBtn.setAttribute("aria-label", "Copy code block");
      copyBtn.addEventListener("click", async () => {
        await copyCodeText(codeText);
        copyBtn.textContent = "Copied ✓";
        window.setTimeout(() => {
          copyBtn.textContent = "Copy";
        }, 1600);
      });
      const pre = document.createElement("pre");
      const code = document.createElement("code");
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
        const li = document.createElement("li");
        appendInline(li, m[1]);
        list.append(li);
        i += 1;
      }
      container.append(list);
      if (i <= startI) i = startI + 1;
      continue;
    }

    if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]+$/.test(lines[i + 1])) {
      const parseRow = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const headers = parseRow(line);
      i += 2;
      const wrap = document.createElement("div");
      wrap.className = "table-wrapper";
      wrap.tabIndex = 0;
      wrap.setAttribute("role", "region");
      wrap.setAttribute("aria-label", "Advisor data table");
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
      if (lines[i].includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]+$/.test(lines[i + 1])) {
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
}

const _ABBREV_END_RE = /\b(?:U\.S|U\.K|Dr|Mr|Mrs|Ms|St|vs|etc|e\.g|i\.e|Inc|Corp|Ltd|No|FY)$/i;

function _splitTrailingSentence(text) {
  const re = /\.\s+(?=[A-Z*])/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    const before = text.slice(0, m.index);
    if (_ABBREV_END_RE.test(before)) continue;
    return [text.slice(0, m.index + 1).trim(), text.slice(m.index + m[0].length).trim()];
  }
  return [text.trim(), ""];
}

function _expandInlineNumberedList(para) {
  const firstMatch = /(?:^|[\s:—–-])\(1\)\s+/.exec(para);
  if (!firstMatch) return para;
  const marker1Idx = firstMatch.index + firstMatch[0].indexOf("(1)");
  const secondCheck = /(?:^|[\s;,—–-])\(2\)\s+/.exec(para.slice(marker1Idx + 3));
  if (!secondCheck) return para;

  const lead = para.slice(0, marker1Idx).trim();
  const body = para.slice(marker1Idx);

  const items = [];
  let cursor = 0;
  let expected = 1;
  let usedSemicolons = false;

  while (expected <= 12) {
    const curRe = new RegExp(`^\\(${expected}\\)\\s+`);
    const curM = curRe.exec(body.slice(cursor));
    if (!curM) break;
    const itemStart = cursor + curM[0].length;
    const nextRe = new RegExp(`(?:^|[\\s;,—–-])\\(${expected + 1}\\)\\s+`);
    const nextM = nextRe.exec(body.slice(itemStart));
    if (!nextM) {
      items.push(body.slice(itemStart).trim());
      break;
    }
    const rawSlice = body.slice(itemStart, itemStart + nextM.index + nextM[0].indexOf(`(${expected + 1})`));
    if (/;\s*(?:and|or)?\s*$/i.test(rawSlice)) usedSemicolons = true;
    const cleaned = rawSlice
      .replace(/[;,]\s*(?:and|or)\s*$/i, "")
      .replace(/[;,]\s*$/, "")
      .trim();
    items.push(cleaned);
    cursor = itemStart + nextM.index + nextM[0].indexOf(`(${expected + 1})`);
    expected += 1;
  }

  if (items.length < 2) return para;

  let trailing = "";
  if (usedSemicolons) {
    const [lastItem, after] = _splitTrailingSentence(items[items.length - 1]);
    items[items.length - 1] = lastItem;
    trailing = after;
  }

  const out = [];
  if (lead) out.push(lead);
  out.push(items.map((it, idx) => `${idx + 1}. ${it}`).join("\n"));
  if (trailing) out.push(trailing);
  return out.join("\n\n");
}

/**
 * Promote dense single-paragraph AI audit rationales (e.g. inline **Section:** transitions
 * and inline `(1) ...; (2) ...; and (3) ...` lists) into cleanly structured Markdown while
 * leaving already-structured Markdown (headings, lists, tables, code blocks) untouched.
 */
export function formatAuditMarkdown(source) {
  const normalized = String(source || "").replace(/\r\n/g, "\n").trim();
  if (!normalized) return "";

  const lines = normalized.split("\n");
  const blocks = [];
  let buf = [];
  let inCode = false;

  const flushBuf = () => {
    if (!buf.length) return;
    blocks.push({ isCode: inCode, text: buf.join("\n") });
    buf = [];
  };

  for (const line of lines) {
    if (line.trimStart().startsWith("```")) {
      if (inCode) {
        buf.push(line);
        flushBuf();
        inCode = false;
      } else {
        flushBuf();
        inCode = true;
        buf.push(line);
      }
      continue;
    }
    if (inCode) {
      buf.push(line);
      continue;
    }
    if (!line.trim()) {
      flushBuf();
      continue;
    }
    buf.push(line);
  }
  flushBuf();

  const formatted = [];
  for (const b of blocks) {
    if (b.isCode) {
      formatted.push(b.text);
      continue;
    }
    const firstLine = b.text.trimStart();
    if (
      /^#{1,6}\s+/.test(firstLine) ||
      /^>/.test(firstLine) ||
      /^\s*([-*]|\d+\.)\s+/.test(firstLine) ||
      firstLine.includes("|")
    ) {
      formatted.push(b.text);
      continue;
    }
    // Promote single-newline or inline sentence-boundary bold section labels into distinct paragraphs
    const withBreaks = b.text
      .replace(/\n(?=\*\*[^*\n]{2,72}(?::\*\*|\*\*:))/g, "\n\n")
      .replace(/([.!?)\]"'])\s+(?=\*\*[^*\n]{2,72}(?::\*\*|\*\*:))/g, "$1\n\n");

    const subParas = withBreaks.split(/\n{2,}/);
    for (const sp of subParas) {
      formatted.push(_expandInlineNumberedList(sp.trim()));
    }
  }
  return formatted.filter(Boolean).join("\n\n");
}
