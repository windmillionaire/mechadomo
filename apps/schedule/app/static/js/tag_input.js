/* Schedule — Tactile Tag Chip Input Component (Enter/Comma/Paste/Blur/Backspace + Quick-Pick Chips) */

import { ariaNotify, disableAutofill, tbIcon } from "toolbox-ui";

export const DEFAULT_STARTER_TAGS = Object.freeze([
  "School",
  "Work",
  "Project",
  "Errand",
  "Fun",
  "Rest",
]);

/**
 * Pick a stable 1..6 Editorial Jewel series index for a tag name.
 * @param {string} tag
 * @returns {number}
 */
export function getTagSwatchIndex(tag) {
  const key = String(tag || "").trim().toLowerCase();
  const starterIdx = DEFAULT_STARTER_TAGS.findIndex((t) => t.toLowerCase() === key);
  if (starterIdx >= 0) return (starterIdx % 6) + 1;
  let hash = 0;
  for (let i = 0; i < key.length; i += 1) {
    hash = (hash * 31 + key.charCodeAt(i)) | 0;
  }
  return (Math.abs(hash) % 6) + 1;
}

/**
 * Clean a single tag token: strip stray commas, collapse whitespace, trim, and clamp length.
 * @param {unknown} raw
 * @param {number} [maxLen=32]
 * @returns {string}
 */
export function normalizeTag(raw, maxLen = 32) {
  return String(raw ?? "")
    .replace(/,/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, maxLen)
    .trim();
}

/**
 * Split a comma-, semicolon-, or newline-delimited string into cleaned tag tokens.
 * @param {unknown} raw
 * @param {number} [maxLen=32]
 * @returns {string[]}
 */
export function parseTagTokens(raw, maxLen = 32) {
  return String(raw ?? "")
    .split(/[,;\n]+/)
    .map((part) => normalizeTag(part, maxLen))
    .filter(Boolean);
}

/**
 * Collect deduplicated tag suggestions from the user's profile palette, loaded tasks,
 * and optional starter defaults.
 * @param {{ profile?: { tags?: string[] } | null }} appState
 * @param {Map<string, { tag?: string }> | Iterable<{ tag?: string }>} loadedTasks
 * @param {{ includeDefaults?: boolean }} [opts]
 * @returns {string[]}
 */
export function collectKnownTags(appState, loadedTasks, { includeDefaults = true } = {}) {
  /** @type {Set<string>} */
  const seen = new Set();
  /** @type {string[]} */
  const out = [];
  const push = (raw) => {
    const clean = normalizeTag(raw);
    if (!clean) return;
    const key = clean.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    out.push(clean);
  };

  const profileTags = appState?.profile?.tags;
  if (Array.isArray(profileTags)) {
    for (const tag of profileTags) push(tag);
  }
  const taskIterable = loadedTasks instanceof Map ? loadedTasks.values() : loadedTasks || [];
  for (const task of taskIterable) {
    if (task?.tag) push(task.tag);
  }
  if (includeDefaults || out.length === 0) {
    for (const starter of DEFAULT_STARTER_TAGS) push(starter);
  }
  return out;
}

/**
 * @typedef {object} TagChipInputOptions
 * @property {number} [maxTags=16]
 * @property {number} [maxTagLength=32]
 * @property {string} [emptyPlaceholder="Add a tag..."]
 * @property {string} [replacePlaceholder="Replace tag..."]
 * @property {((tags: string[]) => void) | null} [onChange]
 * @property {((maxTags: number) => void) | null} [onLimitReached]
 */

/**
 * @typedef {object} TagChipInputController
 * @property {HTMLElement} root
 * @property {HTMLElement} control
 * @property {HTMLInputElement} input
 * @property {() => string[]} getTags
 * @property {(nextTags: Iterable<string>, opts?: { clearInput?: boolean }) => void} setTags
 * @property {(rawInput: string | Iterable<string>, opts?: { announce?: boolean }) => boolean} addTags
 * @property {(tagName: string) => boolean} removeTag
 * @property {(index: number, opts?: { restoreFocus?: boolean }) => boolean} removeTagAt
 * @property {() => boolean} commitPending
 * @property {(items: Iterable<string>) => void} setSuggestions
 * @property {() => void} clearInput
 * @property {() => void} render
 */

/**
 * Attach a tactile tag chip input controller to a `.tag-chip-widget` container.
 * @param {HTMLElement | null} widgetEl
 * @param {TagChipInputOptions} [opts]
 * @returns {TagChipInputController | null}
 */
export function createTagChipInput(widgetEl, opts = {}) {
  if (!widgetEl) return null;

  const controlEl = /** @type {HTMLElement | null} */ (widgetEl.querySelector("[data-tag-control]"));
  const listEl = /** @type {HTMLElement | null} */ (widgetEl.querySelector("[data-tag-list]"));
  const inputEl = /** @type {HTMLInputElement | null} */ (widgetEl.querySelector(".tag-chip-text-input"));
  const addBtnEl = /** @type {HTMLButtonElement | null} */ (widgetEl.querySelector("[data-tag-add]"));
  const suggestionsWrapEl = /** @type {HTMLElement | null} */ (widgetEl.querySelector("[data-tag-suggestions]"));
  const suggestionsListEl = /** @type {HTMLElement | null} */ (widgetEl.querySelector("[data-tag-suggestions-list]"));

  if (!controlEl || !listEl || !inputEl) return null;

  disableAutofill(inputEl);

  const maxTags = Math.max(1, Number(opts.maxTags) || 16);
  const maxTagLength = Math.max(1, Number(opts.maxTagLength) || 32);
  const emptyPlaceholder = opts.emptyPlaceholder || "Add a tag...";
  const replacePlaceholder = opts.replacePlaceholder || "Replace tag...";
  const onChange = typeof opts.onChange === "function" ? opts.onChange : null;
  const onLimitReached = typeof opts.onLimitReached === "function" ? opts.onLimitReached : null;

  /** @type {string[]} */
  let tags = [];
  /** @type {string[]} */
  let suggestions = [];
  let committedOnBlurAt = 0;

  const isFinePointer = () =>
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(pointer: fine)").matches;

  function render() {
    listEl.replaceChildren();
    listEl.hidden = tags.length === 0;

    tags.forEach((tag, idx) => {
      const pill = document.createElement("span");
      pill.className = "tb-chip tag-chip-pill";
      pill.setAttribute("role", "listitem");
      pill.dataset.tagValue = tag;
      pill.dataset.tagSwatch = String(getTagSwatchIndex(tag));

      const label = document.createElement("span");
      label.textContent = tag;

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "btn-chip-close btn-icon-danger";
      removeBtn.setAttribute("aria-label", `Remove tag ${tag}`);
      removeBtn.append(tbIcon("close", "sm"));
      removeBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        const restoreFocus = e.detail === 0 || isFinePointer();
        removeTagAt(idx, { restoreFocus });
      });

      pill.append(label, removeBtn);
      listEl.append(pill);
    });

    inputEl.placeholder = maxTags === 1 && tags.length >= 1 ? replacePlaceholder : emptyPlaceholder;

    if (suggestionsWrapEl && suggestionsListEl) {
      const selectedKeys = new Set(tags.map((t) => t.toLowerCase()));
      const remaining = suggestions.filter((s) => !selectedKeys.has(s.toLowerCase()));
      suggestionsListEl.replaceChildren();
      suggestionsWrapEl.hidden = remaining.length === 0;
      for (const suggestion of remaining) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "tb-chip tag-suggest-chip";
        btn.setAttribute("aria-label", `Add tag ${suggestion}`);
        btn.dataset.tagSuggest = suggestion;
        const lbl = document.createElement("span");
        lbl.textContent = suggestion;
        btn.append(tbIcon("plus", "sm"), lbl);
        btn.addEventListener("click", () => {
          addTags([suggestion], { announce: true });
        });
        suggestionsListEl.append(btn);
      }
    }
  }

  /**
   * @param {string | Iterable<string>} rawInput
   * @param {{ announce?: boolean }} [addOpts]
   * @returns {boolean}
   */
  function addTags(rawInput, { announce = false } = {}) {
    const incoming =
      typeof rawInput === "string"
        ? parseTagTokens(rawInput, maxTagLength)
        : Array.from(rawInput || []).flatMap((item) => parseTagTokens(item, maxTagLength));
    if (!incoming.length) return false;

    /** @type {string[]} */
    const added = [];
    let limitHit = false;

    for (const token of incoming) {
      const key = token.toLowerCase();
      if (tags.some((existing) => existing.toLowerCase() === key)) {
        continue;
      }
      if (maxTags === 1) {
        tags = [token];
        added.push(token);
        continue;
      }
      if (tags.length >= maxTags) {
        limitHit = true;
        break;
      }
      tags.push(token);
      added.push(token);
    }

    if (limitHit && onLimitReached) {
      onLimitReached(maxTags);
    }
    if (!added.length) return false;

    render();
    onChange?.([...tags]);
    if (announce) {
      ariaNotify(added.length === 1 ? `Added tag ${added[0]}` : `Added ${added.length} tags`);
    }
    return true;
  }

  /**
   * @param {number} index
   * @param {{ restoreFocus?: boolean }} [rmOpts]
   * @returns {boolean}
   */
  function removeTagAt(index, { restoreFocus = false } = {}) {
    if (index < 0 || index >= tags.length) return false;
    const [removed] = tags.splice(index, 1);
    render();
    onChange?.([...tags]);
    ariaNotify(`Removed tag ${removed}`);
    if (restoreFocus) {
      const closeButtons = /** @type {NodeListOf<HTMLButtonElement>} */ (
        listEl.querySelectorAll(".btn-chip-close")
      );
      const nextTarget = closeButtons[index] || closeButtons[index - 1] || inputEl;
      nextTarget?.focus();
    }
    return true;
  }

  /**
   * @param {string} tagName
   * @returns {boolean}
   */
  function removeTag(tagName) {
    const key = normalizeTag(tagName, maxTagLength).toLowerCase();
    const idx = tags.findIndex((t) => t.toLowerCase() === key);
    return idx >= 0 ? removeTagAt(idx) : false;
  }

  /** @returns {boolean} */
  function commitPending() {
    const raw = inputEl.value;
    if (!raw.trim()) {
      inputEl.value = "";
      return false;
    }
    const tokens = parseTagTokens(raw, maxTagLength);
    inputEl.value = "";
    if (!tokens.length) return false;
    return addTags(tokens, { announce: true });
  }

  /**
   * @param {Iterable<string>} nextTags
   * @param {{ clearInput?: boolean }} [setOpts]
   */
  function setTags(nextTags, { clearInput = true } = {}) {
    /** @type {Set<string>} */
    const seen = new Set();
    /** @type {string[]} */
    const cleaned = [];
    for (const raw of nextTags || []) {
      for (const token of parseTagTokens(raw, maxTagLength)) {
        const key = token.toLowerCase();
        if (seen.has(key)) continue;
        seen.add(key);
        cleaned.push(token);
        if (cleaned.length >= maxTags) break;
      }
      if (cleaned.length >= maxTags) break;
    }
    tags = cleaned;
    if (clearInput) inputEl.value = "";
    render();
  }

  /** @param {Iterable<string>} items */
  function setSuggestions(items) {
    /** @type {Set<string>} */
    const seen = new Set();
    /** @type {string[]} */
    const cleaned = [];
    for (const raw of items || []) {
      const token = normalizeTag(raw, maxTagLength);
      if (!token) continue;
      const key = token.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      cleaned.push(token);
    }
    suggestions = cleaned;
    render();
  }

  inputEl.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === ",") {
      e.preventDefault();
      commitPending();
      return;
    }
    if (e.key === "Enter") {
      if (inputEl.value.trim()) {
        e.preventDefault();
        commitPending();
      }
      return;
    }
    if (e.key === "Backspace" && inputEl.value === "" && tags.length > 0) {
      e.preventDefault();
      removeTagAt(tags.length - 1);
    }
  });

  // Mobile soft keyboards often insert commas directly without firing a ',' keydown.
  inputEl.addEventListener("input", () => {
    if (!inputEl.value.includes(",")) return;
    const parts = inputEl.value.split(",");
    const tail = parts.pop() ?? "";
    const completed = parts.map((p) => normalizeTag(p, maxTagLength)).filter(Boolean);
    inputEl.value = tail.replace(/^\s+/, "");
    if (completed.length) {
      addTags(completed, { announce: true });
    }
  });

  inputEl.addEventListener("paste", (e) => {
    const pasted = e.clipboardData?.getData("text") || "";
    if (!/[,;\n]/.test(pasted)) return;
    e.preventDefault();
    const combined = [inputEl.value, pasted].filter(Boolean).join(",");
    inputEl.value = "";
    addTags(parseTagTokens(combined, maxTagLength), { announce: true });
  });

  inputEl.addEventListener("blur", () => {
    if (inputEl.value.trim()) {
      commitPending();
      committedOnBlurAt = Date.now();
    } else if (inputEl.value) {
      inputEl.value = "";
    }
  });

  if (addBtnEl) {
    addBtnEl.addEventListener("click", () => {
      if (inputEl.value.trim()) {
        commitPending();
        if (isFinePointer()) inputEl.focus();
      } else if (Date.now() - committedOnBlurAt > 250) {
        inputEl.focus();
      }
    });
  }

  controlEl.addEventListener("click", (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target?.closest("button, input")) {
      inputEl.focus();
    }
  });

  render();

  return {
    root: widgetEl,
    control: controlEl,
    input: inputEl,
    getTags: () => [...tags],
    setTags,
    addTags,
    removeTag,
    removeTagAt,
    commitPending,
    setSuggestions,
    clearInput: () => {
      inputEl.value = "";
    },
    render,
  };
}
