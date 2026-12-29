/* Client-side Quick Paste parser for HTML tables, TSV/CSV, natural-language rows, and clipboard images. */

const CASH_TICKER_SET = new Set([
  "CASH",
  "SPAXX",
  "FDRXX",
  "FZFXX",
  "VMFXX",
  "VMMXX",
  "SWVXX",
  "SNAXX",
  "TTTXX",
  "CORE",
  "USD",
  "MMF",
]);

export function isImageFile(file) {
  if (!file) return false;
  if ((file.type || "").startsWith("image/")) return true;
  return /\.(png|jpe?g|webp|gif|heic|heif)$/i.test(file.name || "");
}

export function extractClipboardImage(clipboardData) {
  if (!clipboardData) return null;
  for (const item of Array.from(clipboardData.items || [])) {
    if (item.kind === "file" && (item.type || "").startsWith("image/")) {
      const f = item.getAsFile();
      if (f) return f;
    }
  }
  for (const f of Array.from(clipboardData.files || [])) {
    if (isImageFile(f)) return f;
  }
  return null;
}

export function parseDollarNum(raw) {
  if (raw == null) return null;
  const s = String(raw).trim();
  if (!s || /^[-—]+$/.test(s)) return null;
  const neg = /^\(.*\)$/.test(s) || s.startsWith("-");
  const cleaned = s.replace(/[^0-9.]/g, "");
  if (!cleaned) return null;
  const n = parseFloat(cleaned);
  if (!Number.isFinite(n)) return null;
  return neg ? -n : n;
}

export function splitDelimitedLine(line, sep) {
  if (sep === "\t") return line.split("\t").map((c) => c.trim());
  const out = [];
  let cur = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (ch === '"') {
      inQuotes = !inQuotes;
    } else if (ch === sep && !inQuotes) {
      out.push(cur.trim());
      cur = "";
    } else {
      cur += ch;
    }
  }
  out.push(cur.trim());
  return out;
}

export function finalizeParsedHolding(rec) {
  const rawTicker = String(rec.ticker || "").trim();
  const rawName = String(rec.name || "").trim();
  const rawCombined = `${rawTicker} ${rawName}`.trim();
  if (/^(account\s+|portfolio\s+|grand\s+)?(total|subtotal)s?\b|pending\s+activity/i.test(rawCombined)) {
    return null;
  }

  const ticker = rawTicker
    .toUpperCase()
    .replace(/[^A-Z0-9.\-]/g, "")
    .slice(0, 16);
  let name = rawName.slice(0, 160);
  const shares = rec.shares != null && Number.isFinite(Number(rec.shares)) ? Number(rec.shares) : null;
  let price = rec.price_usd != null && Number.isFinite(Number(rec.price_usd)) ? Number(rec.price_usd) : null;
  let value = rec.market_value_usd != null && Number.isFinite(Number(rec.market_value_usd)) ? Number(rec.market_value_usd) : null;
  const basis = rec.cost_basis_usd != null && Number.isFinite(Number(rec.cost_basis_usd)) ? Number(rec.cost_basis_usd) : null;

  if (value === null && shares !== null && price !== null) {
    value = Math.round(shares * price * 100) / 100;
  }
  if (value === null && basis !== null) {
    value = Math.round(basis * 100) / 100;
  }
  if (price === null && value !== null && shares !== null && shares > 0) {
    price = Math.round((value / shares) * 10000) / 10000;
  }
  if (value === null || !Number.isFinite(value)) return null;
  if (!ticker && !name) return null;

  const lower = `${ticker} ${name}`.toLowerCase();
  const isCash =
    Boolean(rec.is_cash) ||
    CASH_TICKER_SET.has(ticker) ||
    /\b(cash|money market|settlement fund|sweep)\b/i.test(lower);
  if (!name) name = isCash ? ticker || "Cash / Money Market" : ticker;

  return {
    ticker,
    name,
    shares,
    price_usd: price,
    market_value_usd: Math.round(value * 100) / 100,
    cost_basis_usd: basis !== null ? Math.round(basis * 100) / 100 : null,
    is_cash: isCash,
    has_short_term_lots: Boolean(rec.has_short_term_lots),
  };
}

export function parseTableMatrix(matrix) {
  const cleanRows = matrix
    .map((r) => r.map((c) => String(c || "").replace(/\s+/g, " ").trim()))
    .filter((r) => r.some((c) => c.length > 0));
  if (!cleanRows.length) return [];

  const headerIdx = cleanRows.findIndex((row) =>
    row.some((c) => /^(symbol|ticker|security|description|quantity|shares|current value|market value|cost basis)$/i.test(c)),
  );
  let colMap = null;
  let dataRows = cleanRows;
  if (headerIdx !== -1 && cleanRows.length > headerIdx + 1) {
    const hdr = cleanRows[headerIdx].map((h) => h.toLowerCase());
    colMap = {
      ticker: hdr.findIndex((h) => /symbol|ticker/.test(h)),
      name: hdr.findIndex((h) => /desc|name|security|holding/.test(h)),
      shares: hdr.findIndex((h) => /qty|quant|share/.test(h)),
      price: hdr.findIndex((h) => /price|last/.test(h) && !/cost|avg/.test(h)),
      value: hdr.findIndex((h) => /value|balance|amount|market/.test(h) && !/cost|gain/.test(h)),
      basis: hdr.findIndex((h) => /cost|basis/.test(h) && !/per|avg|share/.test(h)),
    };
    dataRows = cleanRows.slice(headerIdx + 1);
  }

  const parsed = [];
  for (const row of dataRows) {
    if (colMap) {
      const tickerRaw = colMap.ticker >= 0 ? row[colMap.ticker] : "";
      const nameRaw = colMap.name >= 0 ? row[colMap.name] : "";
      const shares = colMap.shares >= 0 ? parseDollarNum(row[colMap.shares]) : null;
      const price = colMap.price >= 0 ? parseDollarNum(row[colMap.price]) : null;
      const value = colMap.value >= 0 ? parseDollarNum(row[colMap.value]) : null;
      const basis = colMap.basis >= 0 ? parseDollarNum(row[colMap.basis]) : null;
      const item = finalizeParsedHolding({
        ticker: tickerRaw,
        name: nameRaw,
        shares,
        price_usd: price,
        market_value_usd: value,
        cost_basis_usd: basis,
      });
      if (item) parsed.push(item);
      continue;
    }

    // Positional fallback for headerless TSV/CSV tables
    if (row.length >= 2) {
      const first = row[0];
      const maybeTicker = /^[A-Za-z][A-Za-z0-9.\-]{0,11}$/.test(first) ? first : "";
      const nums = [];
      let textName = "";
      for (let i = maybeTicker ? 1 : 0; i < row.length; i += 1) {
        const cell = row[i];
        if (!cell) continue;
        const n = parseDollarNum(cell);
        if (n !== null && /^[\s$+\-().,0-9%]+$/.test(cell)) {
          if (!cell.includes("%")) nums.push({ val: n, hasDollar: cell.includes("$") });
        } else if (!textName) {
          textName = cell;
        }
      }
      let shares = null;
      let price = null;
      let value = null;
      let basis = null;
      if (nums.length === 1) {
        value = nums[0].val;
      } else if (nums.length === 2) {
        if (!nums[0].hasDollar && nums[1].hasDollar) {
          shares = nums[0].val;
          value = nums[1].val;
        } else {
          shares = nums[0].val;
          value = nums[1].val;
        }
      } else if (nums.length === 3) {
        shares = nums[0].val;
        if (Math.abs(nums[0].val * nums[1].val - nums[2].val) <= Math.max(2, nums[2].val * 0.03)) {
          price = nums[1].val;
          value = nums[2].val;
        } else {
          value = nums[1].val;
          basis = nums[2].val;
        }
      } else if (nums.length >= 4) {
        shares = nums[0].val;
        price = nums[1].val;
        value = nums[2].val;
        basis = nums[3].val;
      }
      const item = finalizeParsedHolding({
        ticker: maybeTicker,
        name: textName || (!maybeTicker ? first : ""),
        shares,
        price_usd: price,
        market_value_usd: value,
        cost_basis_usd: basis,
      });
      if (item) parsed.push(item);
    }
  }
  return parsed;
}

export function parseNaturalHoldingLine(rawLine) {
  const line = String(rawLine || "").trim();
  if (!line) return null;

  let working = line;
  const isCash = /\b(cash|money market|settlement)\b/i.test(working);
  let costBasis = null;
  let price = null;
  let shares = null;

  // Extract explicit cost/basis: "cost $15,000" or "basis 15000"
  const basisMatch = working.match(/\b(?:cost(?:\s+basis)?|basis)\s*[:=]?\s*\$?([\d,]+(?:\.\d+)?)/i);
  if (basisMatch) {
    costBasis = parseDollarNum(basisMatch[1]);
    working = working.replace(basisMatch[0], " ");
  }

  // Extract explicit "@ $285.00" or "at $285"
  const priceMatch = working.match(/(?:@|\bat\b)\s*\$?([\d,]+(?:\.\d+)?)/i);
  if (priceMatch) {
    price = parseDollarNum(priceMatch[1]);
    working = working.replace(priceMatch[0], " ");
  }

  // Extract explicit "50 shares" / "50 sh" / "50 qty"
  const sharesMatch = working.match(/\b([\d,]+(?:\.\d+)?)\s*(?:shares?|shs?|qty)\b/i);
  if (sharesMatch) {
    shares = parseDollarNum(sharesMatch[1]);
    working = working.replace(sharesMatch[0], " ");
  }

  // Extract ticker in parentheses like "Vanguard Total Bond (BND)" or leading ticker token
  let ticker = "";
  let name = "";
  const parenTicker = working.match(/\(([A-Za-z][A-Za-z0-9.\-]{0,11})\)/);
  if (parenTicker) {
    ticker = parenTicker[1].toUpperCase();
    working = working.replace(parenTicker[0], " ");
  }

  const tokens = working.trim().split(/\s+/).filter(Boolean);
  const dollarVals = [];
  const bareNums = [];
  const words = [];

  for (const tok of tokens) {
    if (!ticker && /^[A-Za-z][A-Za-z0-9.\-]{0,10}$/.test(tok) && !/^(cash|shares?|cost|basis|value|val)$/i.test(tok)) {
      ticker = tok.toUpperCase();
      continue;
    }
    if (/^\$[\d,]+(?:\.\d+)?$/.test(tok)) {
      const n = parseDollarNum(tok);
      if (n !== null) dollarVals.push(n);
      continue;
    }
    if (/^[\d,]+(?:\.\d+)?$/.test(tok)) {
      const n = parseDollarNum(tok);
      if (n !== null) bareNums.push(n);
      continue;
    }
    if (!/^(cash|value|val|usd)$/i.test(tok)) {
      words.push(tok);
    }
  }

  if (words.length) name = words.join(" ");

  let marketValue = null;
  if (dollarVals.length >= 1) {
    marketValue = dollarVals[0];
    if (dollarVals.length >= 2 && costBasis === null) {
      costBasis = dollarVals[1];
    }
  }
  if (shares === null && bareNums.length >= 1) {
    if (marketValue !== null || price !== null || costBasis !== null) {
      shares = bareNums[0];
      if (bareNums.length >= 2 && price === null && marketValue === null) {
        marketValue = bareNums[1];
      }
    } else if (bareNums.length >= 2) {
      shares = bareNums[0];
      marketValue = bareNums[1];
    } else {
      marketValue = bareNums[0];
    }
  }

  return finalizeParsedHolding({
    ticker,
    name,
    shares,
    price_usd: price,
    market_value_usd: marketValue,
    cost_basis_usd: costBasis,
    is_cash: isCash,
  });
}

export function parseQuickPasteRows(text, html = "") {
  if (html && /<table\b/i.test(html)) {
    try {
      const doc = new DOMParser().parseFromString(html, "text/html");
      const table = doc.querySelector("table");
      if (table) {
        const matrix = Array.from(table.querySelectorAll("tr")).map((tr) =>
          Array.from(tr.querySelectorAll("th, td")).map((cell) => cell.textContent || ""),
        );
        const fromHtml = parseTableMatrix(matrix);
        if (fromHtml.length > 0) return fromHtml;
      }
    } catch {
      /* fall through to plain text */
    }
  }

  const lines = String(text || "")
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
  if (!lines.length) return [];

  if (lines.some((l) => l.includes("\t"))) {
    const matrix = lines.map((l) => splitDelimitedLine(l, "\t"));
    const fromTsv = parseTableMatrix(matrix);
    if (fromTsv.length > 0) return fromTsv;
  }

  const csvLikely = lines.every((l) => {
    const cols = splitDelimitedLine(l, ",");
    return cols.length >= 3;
  });
  if (csvLikely) {
    const matrix = lines.map((l) => splitDelimitedLine(l, ","));
    const fromCsv = parseTableMatrix(matrix);
    if (fromCsv.length > 0) return fromCsv;
  }

  const out = [];
  for (const line of lines) {
    if (line.includes("\t") || splitDelimitedLine(line, ",").length >= 3) {
      const sep = line.includes("\t") ? "\t" : ",";
      const sub = parseTableMatrix([splitDelimitedLine(line, sep)]);
      if (sub.length) {
        out.push(...sub);
        continue;
      }
    }
    const parsed = parseNaturalHoldingLine(line);
    if (parsed) out.push(parsed);
  }
  return out;
}
