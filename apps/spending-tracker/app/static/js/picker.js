import { disableAutofill, rafThrottle, scrollIntoViewSafe, tbIcon } from "toolbox-ui";
import { scopeLabel } from "./dom.js";
import { state } from "./state.js";

// ── Lightweight Searchable Category Picker (type + ↑↓ + Enter) ────────────────

let activePickerSession = null;
let sharedPickerMenu = null;
let pickerOptionSeq = 0;

const SUPPORTS_PICKER_POPOVER =
  typeof HTMLElement !== "undefined" && Object.hasOwn(HTMLElement.prototype, "popover");

function ensurePickerMenu(anchorInput) {
  if (!sharedPickerMenu) {
    sharedPickerMenu = document.createElement("div");
    sharedPickerMenu.id = "cat-picker-menu";
    sharedPickerMenu.className = "cat-picker-menu";
    sharedPickerMenu.setAttribute("role", "listbox");
    if (SUPPORTS_PICKER_POPOVER) {
      sharedPickerMenu.setAttribute("popover", "manual");
    }
    sharedPickerMenu.hidden = true;
    // Prevent blur before option click fires
    sharedPickerMenu.addEventListener("mousedown", (e) => e.preventDefault());
  }
  const host = anchorInput.closest("dialog[open]") || document.body;
  if (sharedPickerMenu.parentNode !== host) {
    if (SUPPORTS_PICKER_POPOVER && sharedPickerMenu.matches?.(":popover-open")) {
      try {
        sharedPickerMenu.hidePopover();
      } catch {
        // ignore
      }
    }
    host.append(sharedPickerMenu);
  }
  return sharedPickerMenu;
}

export function closeActivePicker({ restoreLabel = true } = {}) {
  if (!activePickerSession) return;
  const { input, getSelectedLabel } = activePickerSession;
  input.setAttribute("aria-expanded", "false");
  input.removeAttribute("aria-activedescendant");
  if (restoreLabel) {
    input.value = getSelectedLabel();
  }
  if (sharedPickerMenu) {
    if (SUPPORTS_PICKER_POPOVER && sharedPickerMenu.matches?.(":popover-open")) {
      try {
        sharedPickerMenu.hidePopover();
      } catch {
        // ignore
      }
    }
    sharedPickerMenu.hidden = true;
    sharedPickerMenu.replaceChildren();
  }
  activePickerSession = null;
}

function positionPickerMenu(input, menu) {
  const rect = input.getBoundingClientRect();
  const vv = window.visualViewport;
  const vvLeft = vv ? vv.offsetLeft : 0;
  const vvTop = vv ? vv.offsetTop : 0;
  const vvW = vv ? vv.width : window.innerWidth;
  const vvH = vv ? vv.height : window.innerHeight;
  const vvBottom = vvTop + vvH;
  const pad = 8;

  const spaceBelow = Math.max(0, vvBottom - rect.bottom - pad - 4);
  const spaceAbove = Math.max(0, rect.top - vvTop - pad - 4);
  const naturalH = Math.min(260, menu.scrollHeight || 220);
  const openUp = spaceBelow < Math.min(naturalH, 160) && spaceAbove > spaceBelow;
  const maxH = Math.max(110, Math.min(260, openUp ? spaceAbove : spaceBelow));
  const width = Math.min(Math.max(235, rect.width), Math.max(180, vvW - pad * 2));
  const left = Math.max(vvLeft + pad, Math.min(rect.left, vvLeft + vvW - width - pad));

  menu.style.width = `${Math.round(width)}px`;
  menu.style.maxHeight = `${Math.round(maxH)}px`;
  menu.style.left = `${Math.round(left)}px`;
  menu.style.bottom = "auto";
  if (openUp) {
    const renderedH = Math.min(maxH, menu.scrollHeight || maxH);
    const top = Math.max(vvTop + pad, rect.top - renderedH - 4);
    menu.style.top = `${Math.round(top)}px`;
  } else {
    const top = Math.min(vvBottom - Math.min(maxH, 120) - pad, rect.bottom + 4);
    menu.style.top = `${Math.round(Math.max(vvTop + pad, top))}px`;
  }
}

export function buildCategoryPickerOptions(entityScope, { valueKey = "id", includeBlank = false, includeFlows = false } = {}) {
  const opts = [];
  if (includeBlank) {
    opts.push({
      value: "",
      label: "Uncategorized",
      tag: "",
      color: "var(--muted)",
      keywords: "uncategorized none blank clear",
    });
  }
  const personal = state.categories.filter((c) => c.entity_scope === "personal");
  const llc = state.categories.filter((c) => c.entity_scope === "llc");
  const toOpt = (c) => ({
    value: valueKey === "slug" ? c.slug : c.id,
    label: c.name,
    tag: scopeLabel(c.entity_scope),
    color: c.color || "var(--accent)",
    keywords: `${c.name} ${c.slug} ${c.entity_scope} ${scopeLabel(c.entity_scope)}`.toLowerCase(),
  });
  const flows = includeFlows
    ? [
        { value: "__flow:tax", label: "Tax Payment", tag: "Flow", color: "var(--warm)", keywords: "tax payment irs property state federal flow" },
        { value: "__flow:transfer", label: "Transfer (Excluded)", tag: "Flow", color: "var(--muted)", keywords: "transfer xfer excluded cc payment schwab internal flow" },
        { value: "__flow:income", label: "Income", tag: "Flow", color: "var(--ok)", keywords: "income payroll deposit revenue flow" },
      ]
    : [];

  if (entityScope === "llc") {
    opts.push(...llc.map(toOpt), ...flows, ...personal.map(toOpt));
  } else {
    opts.push(...personal.map(toOpt), ...flows, ...llc.map(toOpt));
  }
  return opts;
}

/**
 * @typedef {HTMLDivElement & { getValue: () => string, setValue: (val: string) => void }} CategoryPickerElement
 */

/** @returns {CategoryPickerElement} */
export function createCategoryPicker({
  options,
  value = "",
  ariaLabel = "Select category",
  extraClass = "",
  onChange = null,
}) {
  const wrap = /** @type {CategoryPickerElement} */ (document.createElement("div"));
  wrap.className = `cat-picker ${extraClass}`.trim();

  const dot = document.createElement("span");
  dot.className = "cat-picker-dot";

  const input = disableAutofill(document.createElement("input"));
  input.type = "text";
  input.className = "cat-picker-input";
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("aria-label", ariaLabel);
  input.spellcheck = false;
  input.placeholder = "Type to search...";

  const caret = document.createElement("span");
  caret.className = "cat-picker-caret";
  caret.setAttribute("aria-hidden", "true");
  caret.append(tbIcon("chevron-down", "sm"));

  let currentValue = value;
  let filtered = options;
  let activeIdx = 0;
  let dirtyQuery = false;

  const findOpt = (val) => options.find((o) => o.value === val) || options[0] || { value: "", label: "", color: "var(--muted)" };
  const syncVisual = () => {
    const opt = findOpt(currentValue);
    input.value = opt.label;
    dot.style.background = opt.color || "var(--muted)";
    wrap.dataset.value = currentValue;
  };
  syncVisual();

  const filterOptions = (query) => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    const tokens = q.split(/\s+/).filter(Boolean);
    const matches = options.filter((o) => tokens.every((tok) => o.keywords.includes(tok) || o.label.toLowerCase().includes(tok)));
    // Prefer label prefix matches over substring matches
    matches.sort((a, b) => {
      const aPre = a.label.toLowerCase().startsWith(q) ? 0 : 1;
      const bPre = b.label.toLowerCase().startsWith(q) ? 0 : 1;
      return aPre - bPre;
    });
    return matches;
  };

  const commitOption = (opt, { trigger = true } = {}) => {
    const prev = currentValue;
    currentValue = opt.value;
    dirtyQuery = false;
    syncVisual();
    closeActivePicker({ restoreLabel: false });
    if (trigger && (currentValue !== prev || onChange)) {
      onChange?.(currentValue, opt, currentValue !== prev);
    }
  };

  const renderMenu = (query = "") => {
    const menu = ensurePickerMenu(input);
    filtered = filterOptions(query);
    if (!filtered.length) {
      activeIdx = -1;
    } else if (!query.trim()) {
      const selIdx = filtered.findIndex((o) => o.value === currentValue);
      activeIdx = selIdx >= 0 ? selIdx : 0;
    } else {
      activeIdx = 0;
    }

    menu.replaceChildren();
    if (!filtered.length) {
      const empty = document.createElement("div");
      empty.className = "cat-picker-empty";
      empty.textContent = `No match for "${query.trim()}"`;
      menu.append(empty);
    } else {
      filtered.forEach((opt, idx) => {
        const row = document.createElement("div");
        const optId = `cat-opt-${++pickerOptionSeq}`;
        row.id = optId;
        row.setAttribute("role", "option");
        row.setAttribute("aria-selected", String(opt.value === currentValue));
        row.className = `cat-picker-option${idx === activeIdx ? " is-active" : ""}${opt.value === currentValue ? " is-selected" : ""}`;

        const left = document.createElement("span");
        left.className = "cat-picker-option-left";
        const sw = document.createElement("span");
        sw.className = "swatch";
        sw.style.background = opt.color || "var(--muted)";
        const lbl = document.createElement("span");
        lbl.className = "cat-picker-option-label";
        lbl.textContent = opt.label;
        left.append(sw, lbl);

        row.append(left);
        if (opt.tag) {
          const tag = document.createElement("span");
          tag.className = "cat-picker-option-tag";
          tag.textContent = opt.tag;
          row.append(tag);
        }
        row.addEventListener("mouseenter", () => setActiveIdx(idx));
        row.addEventListener("click", () => commitOption(opt));
        menu.append(row);
      });
    }

    menu.hidden = false;
    if (SUPPORTS_PICKER_POPOVER && !menu.matches?.(":popover-open")) {
      try {
        menu.showPopover();
      } catch {
        // ignore if detached or unsupported
      }
    }
    input.setAttribute("aria-expanded", "true");
    if (activeIdx >= 0 && menu.children[activeIdx]) {
      input.setAttribute("aria-activedescendant", menu.children[activeIdx].id);
    } else {
      input.removeAttribute("aria-activedescendant");
    }
    positionPickerMenu(input, menu);
    if (activeIdx >= 0 && menu.children[activeIdx]) {
      scrollIntoViewSafe(menu.children[activeIdx], { block: "nearest", behavior: "instant" });
    }
  };

  const setActiveIdx = (nextIdx) => {
    if (!sharedPickerMenu || !filtered.length) return;
    activeIdx = ((nextIdx % filtered.length) + filtered.length) % filtered.length;
    [...sharedPickerMenu.children].forEach((el, idx) => {
      el.classList.toggle("is-active", idx === activeIdx);
    });
    const activeEl = sharedPickerMenu.children[activeIdx];
    if (activeEl) {
      input.setAttribute("aria-activedescendant", activeEl.id);
      scrollIntoViewSafe(activeEl, { block: "nearest", behavior: "instant" });
    }
  };

  const openPicker = (query = "") => {
    if (activePickerSession && activePickerSession.input !== input) {
      closeActivePicker({ restoreLabel: true });
    }
    activePickerSession = {
      input,
      getSelectedLabel: () => findOpt(currentValue).label,
      reposition: () => sharedPickerMenu && !sharedPickerMenu.hidden && positionPickerMenu(input, sharedPickerMenu),
    };
    renderMenu(query);
  };

  input.addEventListener("focus", () => {
    dirtyQuery = false;
    input.select();
    openPicker("");
  });

  input.addEventListener("click", () => {
    if (!activePickerSession || activePickerSession.input !== input) {
      dirtyQuery = false;
      input.select();
      openPicker("");
    }
  });

  input.addEventListener("input", () => {
    dirtyQuery = true;
    openPicker(input.value);
  });

  input.addEventListener("keydown", (e) => {
    const isOpen = activePickerSession && activePickerSession.input === input && sharedPickerMenu && !sharedPickerMenu.hidden;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (!isOpen) openPicker("");
      else setActiveIdx(activeIdx + 1);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (!isOpen) openPicker("");
      else setActiveIdx(activeIdx - 1);
    } else if (e.key === "Enter") {
      if (isOpen && activeIdx >= 0 && filtered[activeIdx]) {
        e.preventDefault();
        e.stopPropagation();
        commitOption(filtered[activeIdx]);
      } else if (!isOpen) {
        e.preventDefault();
        openPicker("");
      }
    } else if (e.key === "Escape") {
      if (isOpen) {
        // Capture Esc so the parent <dialog> does NOT accidentally close!
        e.preventDefault();
        e.stopPropagation();
        dirtyQuery = false;
        closeActivePicker({ restoreLabel: true });
      }
    } else if (e.key === "Tab") {
      if (isOpen && dirtyQuery && activeIdx >= 0 && filtered[activeIdx]) {
        commitOption(filtered[activeIdx]);
      } else if (isOpen) {
        closeActivePicker({ restoreLabel: true });
      }
    }
  });

  input.addEventListener("blur", () => {
    if (activePickerSession && activePickerSession.input === input) {
      dirtyQuery = false;
      closeActivePicker({ restoreLabel: true });
    }
  });

  wrap.append(dot, input, caret);
  wrap.getValue = () => currentValue;
  wrap.setValue = (val) => {
    currentValue = val;
    syncVisual();
  };
  return wrap;
}

const repositionActivePicker = rafThrottle(() => activePickerSession?.reposition());
window.addEventListener("scroll", repositionActivePicker, { capture: true, passive: true });
window.addEventListener("resize", repositionActivePicker, { passive: true });
window.visualViewport?.addEventListener("resize", repositionActivePicker);
window.visualViewport?.addEventListener("scroll", repositionActivePicker);
