import { localIsoDate } from "./dom.js";

export function parseSmartTxSearch(rawSearch, llcLbl = "LLC") {
  const result = {
    text: "",
    min_amount: null,
    max_amount: null,
    scope: "",
    only_one_off: false,
    only_uncategorized: false,
    tokens: [],
  };
  const raw = String(rawSearch || "").trim();
  if (!raw) return result;

  const customLlcTok = String(llcLbl || "LLC").trim().toLowerCase();
  const singleWordLlc = customLlcTok && !/\s/.test(customLlcTok) ? customLlcTok : "";
  const remaining = [];
  const parts = raw.match(/"[^"]*"|\S+/g) || [];

  for (const part of parts) {
    if (part.startsWith('"') && part.endsWith('"') && part.length >= 2) {
      remaining.push(part.slice(1, -1));
      continue;
    }
    const low = part.toLowerCase();

    const gtMatch = part.match(/^>=?\$?(\d[\d,]*(?:\.\d+)?)$/);
    if (gtMatch) {
      const val = Number(gtMatch[1].replace(/,/g, ""));
      if (Number.isFinite(val)) {
        result.min_amount = val;
        result.tokens.push(`≥$${val}`);
        continue;
      }
    }
    const ltMatch = part.match(/^<=?\$?(\d[\d,]*(?:\.\d+)?)$/);
    if (ltMatch) {
      const val = Number(ltMatch[1].replace(/,/g, ""));
      if (Number.isFinite(val)) {
        result.max_amount = val;
        result.tokens.push(`≤$${val}`);
        continue;
      }
    }
    if (low === "llc" || (singleWordLlc && low === singleWordLlc)) {
      result.scope = "llc";
      result.tokens.push(llcLbl || "LLC");
      continue;
    }
    if (low === "personal") {
      result.scope = "personal";
      result.tokens.push("Personal");
      continue;
    }
    if (low === "one-off" || low === "oneoff") {
      result.only_one_off = true;
      result.tokens.push("one-off");
      continue;
    }
    if (low === "uncategorized") {
      result.only_uncategorized = true;
      result.tokens.push("uncategorized");
      continue;
    }
    remaining.push(part);
  }

  result.text = remaining.join(" ").trim();
  return result;
}

const NL_MONTH_MAP = {
  jan: 1, january: 1,
  feb: 2, february: 2,
  mar: 3, march: 3,
  apr: 4, april: 4,
  may: 5,
  jun: 6, june: 6,
  jul: 7, july: 7,
  aug: 8, august: 8,
  sep: 9, sept: 9, september: 9,
  oct: 10, october: 10,
  nov: 11, november: 11,
  dec: 12, december: 12,
};

const NL_CATEGORY_HINTS = [
  ["groceries", /\b(grocer(?:y|ies)|supermarket|trader\s*joe|whole\s*foods|costco|market)\b/i],
  ["dining", /\b(dining|dinner|lunch|breakfast|coffee|cafe|bakery|restaurant|bar|pizza|sushi|takeout)\b/i],
  ["home", /\b(home|plumber|plumbing|electrician|handyman|yard|garden|lawn|hardware|repair|maintenance|furniture|contractor)\b/i],
  ["travel", /\b(travel|flight|airline|hotel|airbnb|uber|lyft|taxi|train|transit|parking|toll)\b/i],
  ["health", /\b(health|doctor|dentist|dental|pharmacy|medical|rx|clinic|therapy|gym)\b/i],
  ["utilities", /\b(utilit(?:y|ies)|electric|water|gas\s*bill|internet|wifi|phone\s*bill|telecom)\b/i],
  ["shopping", /\b(shopping|clothes|clothing|amazon|target|shoes|gift|gifts)\b/i],
  ["llc_software", /\b(software|saas|hosting|cloud|domain|api|subscription)\b/i],
];

export function matchCategoryByText(rawText, categories, preferredScope = "") {
  const clean = String(rawText || "").trim().toLowerCase();
  if (!clean || !categories?.length) return null;

  const sorted = [...categories].sort((a, b) => {
    const aPref = preferredScope && a.entity_scope === preferredScope ? 0 : 1;
    const bPref = preferredScope && b.entity_scope === preferredScope ? 0 : 1;
    return aPref - bPref;
  });

  // 1. Exact name or slug match
  for (const c of sorted) {
    const nm = String(c.name || "").trim().toLowerCase();
    const sl = String(c.slug || "").trim().toLowerCase();
    const slPlain = sl.replace(/^llc_/, "").replace(/_/g, " ");
    if (clean === nm || clean === sl || clean === slPlain) return c;
  }

  // 2. Prefix / leading word match on category name (e.g. "Home" -> "Home & Maintenance")
  for (const c of sorted) {
    const nm = String(c.name || "").trim().toLowerCase();
    const words = nm.split(/[\s&/,+-]+/).filter((w) => w.length >= 3);
    if (words.some((w) => w === clean || (clean.length >= 4 && w.startsWith(clean)))) {
      return c;
    }
  }
  return null;
}

export function parseNaturalLanguageTx(rawInput, categories = [], llcLbl = "LLC") {
  let working = String(rawInput || "").trim();
  if (!working) return null;

  const parsed = {
    tx_date: "",
    merchant_name: "",
    amount_usd: null,
    flow_kind: "expense",
    entity_scope: "",
    category_id: "",
    category_name: "",
    is_one_off: false,
    memo: "",
  };

  // 1. Extract explicit memo/note suffix or parenthetical note
  const memoNotes = [];
  working = working.replace(/\(([^)]{2,120})\)/g, (_, inner) => {
    memoNotes.push(inner.trim());
    return " ";
  });
  working = working.replace(/\b(?:memo|note)\s*:\s*([^,;]+)$/i, (_, inner) => {
    memoNotes.push(inner.trim());
    return " ";
  });

  // 2. Amount ($48.50 or leading/standalone number with optional $)
  let amtMatched = false;
  working = working.replace(/\$\s*(\d[\d,]*(?:\.\d{1,2})?)/, (_, num) => {
    const val = Number(num.replace(/,/g, ""));
    if (Number.isFinite(val) && val > 0) {
      parsed.amount_usd = Math.round(val * 100) / 100;
      amtMatched = true;
    }
    return " ";
  });
  if (!amtMatched) {
    working = working.replace(/(?:^|[\s,])(\d+(?:,\d{3})*(?:\.\d{1,2}))(?=$|[\s,])/, (_, num) => {
      const val = Number(num.replace(/,/g, ""));
      if (Number.isFinite(val) && val > 0) {
        parsed.amount_usd = Math.round(val * 100) / 100;
        amtMatched = true;
      }
      return " ";
    });
  }
  if (!amtMatched) {
    working = working.replace(/^(\d+(?:,\d{3})*)(?=\s+\S)/, (_, num) => {
      const val = Number(num.replace(/,/g, ""));
      if (Number.isFinite(val) && val > 0) {
        parsed.amount_usd = Math.round(val * 100) / 100;
        amtMatched = true;
      }
      return " ";
    });
  }

  // 3. Date (ISO YYYY-MM-DD, MM/DD/YYYY, MM/DD, today, yesterday, or Month Day)
  const isoMatch = working.match(/\b(\d{4}-\d{2}-\d{2})\b/);
  if (isoMatch) {
    parsed.tx_date = isoMatch[1];
    working = working.replace(isoMatch[0], " ");
  } else if (/\byesterday\b/i.test(working)) {
    parsed.tx_date = localIsoDate(-1);
    working = working.replace(/\byesterday\b/i, " ");
  } else if (/\btoday\b/i.test(working)) {
    parsed.tx_date = localIsoDate(0);
    working = working.replace(/\btoday\b/i, " ");
  } else {
    const slashMatch = working.match(/\b(\d{1,2})\/(\d{1,2})(?:\/(\d{2,4}))?\b/);
    if (slashMatch) {
      const mo = Number(slashMatch[1]);
      const dy = Number(slashMatch[2]);
      let yr = slashMatch[3] ? Number(slashMatch[3]) : new Date().getFullYear();
      if (yr < 100) yr += 2000;
      if (mo >= 1 && mo <= 12 && dy >= 1 && dy <= 31) {
        parsed.tx_date = `${yr}-${String(mo).padStart(2, "0")}-${String(dy).padStart(2, "0")}`;
        working = working.replace(slashMatch[0], " ");
      }
    } else {
      const monMatch = working.match(
        /\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})(?:,?\s*(\d{4}))?\b/i,
      );
      if (monMatch) {
        const mo = NL_MONTH_MAP[monMatch[1].toLowerCase()];
        const dy = Number(monMatch[2]);
        const yr = monMatch[3] ? Number(monMatch[3]) : new Date().getFullYear();
        if (mo && dy >= 1 && dy <= 31) {
          parsed.tx_date = `${yr}-${String(mo).padStart(2, "0")}-${String(dy).padStart(2, "0")}`;
          working = working.replace(monMatch[0], " ");
        }
      }
    }
  }

  // 4. One-off flag
  if (/\b(?:one[- ]?off|extraordinary)\b/i.test(working)) {
    parsed.is_one_off = true;
    working = working.replace(/\b(?:one[- ]?off|extraordinary)\b/gi, " ");
  }

  // 5. Scope (llc / custom llcLabel / business / personal)
  const escapedLlc = String(llcLbl || "LLC").trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const llcRe = new RegExp(`\\b(?:llc|business${escapedLlc && escapedLlc.toLowerCase() !== "llc" ? `|${escapedLlc}` : ""})\\b`, "i");
  if (llcRe.test(working)) {
    parsed.entity_scope = "llc";
    working = working.replace(llcRe, " ");
  } else if (/\bpersonal\b/i.test(working)) {
    parsed.entity_scope = "personal";
    working = working.replace(/\bpersonal\b/i, " ");
  }

  // 6. Flow kind
  if (/\b(?:refund|reimbursement)\b/i.test(working)) {
    parsed.flow_kind = "refund";
    working = working.replace(/\b(?:refund|reimbursement)\b/i, " ");
  } else if (/\b(?:income|paycheck|payout|dividend)\b/i.test(working)) {
    parsed.flow_kind = "income";
    working = working.replace(/\b(?:income|paycheck|payout)\b/i, " ");
  } else if (/\b(?:estimated\s+tax|tax\s+payment|taxes|irs)\b/i.test(working)) {
    parsed.flow_kind = "tax";
    working = working.replace(/\b(?:tax\s+payment)\b/i, " ");
  } else if (/\btransfer\b/i.test(working)) {
    parsed.flow_kind = "transfer";
    working = working.replace(/\btransfer\b/i, " ");
  }

  // 7. Split comma clauses so trailing clauses like ", Home, one-off" match categories cleanly
  const rawClauses = working.split(",").map((s) => s.trim()).filter(Boolean);
  const keptClauses = [];
  let matchedCat = null;

  for (let i = 0; i < rawClauses.length; i += 1) {
    const clause = rawClauses[i];
    if (!matchedCat && parsed.flow_kind !== "tax" && parsed.flow_kind !== "transfer" && parsed.flow_kind !== "income") {
      const cat = matchCategoryByText(clause, categories, parsed.entity_scope);
      if (cat && (rawClauses.length > 1 || i > 0)) {
        matchedCat = cat;
        continue;
      }
    }
    keptClauses.push(clause);
  }

  let bodyText = keptClauses.join(" ").replace(/\s+/g, " ").trim();

  // If no comma clause matched a category, check individual trailing/keyword words
  if (!matchedCat && parsed.flow_kind !== "tax" && parsed.flow_kind !== "transfer" && parsed.flow_kind !== "income") {
    const words = bodyText.split(/\s+/).filter(Boolean);
    if (words.length >= 2) {
      const lastWord = words[words.length - 1];
      const cat = matchCategoryByText(lastWord, categories, parsed.entity_scope);
      if (cat) {
        matchedCat = cat;
        words.pop();
        bodyText = words.join(" ").trim();
      }
    }
    if (!matchedCat) {
      for (const [slugHint, reHint] of NL_CATEGORY_HINTS) {
        if (/** @type {RegExp} */ (reHint).test(bodyText)) {
          const cat = categories.find((c) => {
            if (parsed.entity_scope && c.entity_scope !== parsed.entity_scope) return false;
            return c.slug === slugHint || c.slug === `llc_${slugHint}` || c.slug.includes(slugHint);
          }) || categories.find((c) => c.slug === slugHint || c.slug.includes(slugHint));
          if (cat) {
            matchedCat = cat;
            break;
          }
        }
      }
    }
  }

  if (matchedCat) {
    parsed.category_id = matchedCat.id;
    parsed.category_name = matchedCat.name;
    if (!parsed.entity_scope && matchedCat.entity_scope) {
      parsed.entity_scope = matchedCat.entity_scope;
    }
  }

  // 8. Extract payment rail word like leading/standalone "cash" into memo when other merchant words exist
  const cashMatch = bodyText.match(/\b(cash|venmo|zelle|check)\b/i);
  if (cashMatch) {
    const withoutRail = bodyText.replace(cashMatch[0], " ").replace(/\s+/g, " ").trim();
    if (withoutRail.length >= 2) {
      memoNotes.unshift(cashMatch[1].charAt(0).toUpperCase() + cashMatch[1].slice(1).toLowerCase());
      bodyText = withoutRail;
    }
  }

  // Clean stray prepositions/punctuation at edges
  bodyText = bodyText
    .replace(/^[,;\-\s]+|[,;\-\s]+$/g, "")
    .replace(/^(?:for|at|on|to|from)\s+/i, "")
    .replace(/\s+(?:for|at|on|to|from)$/i, "")
    .replace(/\s+/g, " ")
    .trim();

  if (bodyText && bodyText === bodyText.toLowerCase()) {
    bodyText = bodyText.charAt(0).toUpperCase() + bodyText.slice(1);
  }
  parsed.merchant_name = bodyText;
  parsed.memo = memoNotes.filter(Boolean).join(" · ");
  return parsed;
}
