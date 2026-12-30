"""Tests for Schedule primary tab renames, centered tabs-bar alignment, tactile tag chip UI, and no-.ics check."""

from __future__ import annotations

import json
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from conftest import authed_client

APP_DIR = Path(__file__).resolve().parents[1]
STATIC_DIR = APP_DIR / "app" / "static"


class _TabAndTagParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_tabs_bar = False
        self._tabs_nav_depth = 0
        self._active_tab_key: str | None = None
        self._active_tab_span_depth = 0
        self._capture_first_span = False
        self.tabs: list[tuple[str, str]] = []
        self.sections: dict[str, dict[str, str]] = {}
        self.inputs: dict[str, dict[str, str]] = {}
        self.labels: dict[str, str] = {}
        self._current_label_for: str | None = None
        self._label_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        classes = set(a.get("class", "").split())

        if tag == "nav" and "tabs-bar" in classes:
            self.in_tabs_bar = True
            self._tabs_nav_depth = 1
        elif tag == "nav" and self.in_tabs_bar:
            self._tabs_nav_depth += 1

        if self.in_tabs_bar and tag == "button" and a.get("role") == "tab":
            self._active_tab_key = a.get("data-tab", "")
            self._capture_first_span = True
            self._active_tab_span_depth = 0
        elif self._active_tab_key is not None and tag == "span":
            self._active_tab_span_depth += 1

        if tag == "section" and a.get("id"):
            self.sections[a["id"]] = a
        if tag == "input" and a.get("id"):
            self.inputs[a["id"]] = a
        if tag == "label" and a.get("for"):
            self._current_label_for = a["for"]
            self._label_chunks = []

    def handle_data(self, data: str) -> None:
        if self._active_tab_key is not None and self._capture_first_span and self._active_tab_span_depth == 1:
            txt = data.strip()
            if txt:
                self.tabs.append((self._active_tab_key, txt))
                self._capture_first_span = False
        if self._current_label_for is not None:
            self._label_chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._active_tab_key is not None and tag == "span" and self._active_tab_span_depth > 0:
            self._active_tab_span_depth -= 1
        if self._active_tab_key is not None and tag == "button":
            self._active_tab_key = None
            self._capture_first_span = False
        if self.in_tabs_bar and tag == "nav":
            self._tabs_nav_depth -= 1
            if self._tabs_nav_depth <= 0:
                self.in_tabs_bar = False
        if tag == "label" and self._current_label_for is not None:
            self.labels[self._current_label_for] = "".join(self._label_chunks).strip()
            self._current_label_for = None
            self._label_chunks = []


def test_primary_tabs_renamed_to_today_upcoming_plan_routine(tmp_path: Path) -> None:
    client = authed_client(tmp_path)
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    parser = _TabAndTagParser()
    parser.feed(html)

    assert parser.tabs == [
        ("today", "Today"),
        ("upcoming", "Upcoming"),
        ("plan", "Plan"),
        ("routine", "Routine"),
    ]
    for panel_id in ("tab-today", "tab-upcoming", "tab-plan", "tab-routine"):
        assert panel_id in parser.sections, f"Missing panel #{panel_id}"
    assert "tab-days" not in parser.sections
    assert 'data-tab="days"' not in html

    events_js = (STATIC_DIR / "js" / "events.js").read_text(encoding="utf-8")
    assert "Switch tabs (Today, Upcoming, Plan, Routine)" in events_js
    assert 'if (raw === "days") return "upcoming";' in events_js

    readme = (APP_DIR / "README.md").read_text(encoding="utf-8")
    assert "Desktop `Upcoming` Board" in readme
    assert "Desktop `Days` Board" not in readme


def test_tag_chip_markup_and_autofill_hygiene(tmp_path: Path) -> None:
    client = authed_client(tmp_path)
    html = client.get("/").text

    assert "comma-separated" not in html.lower()
    assert 'id="prof-tags"' not in html
    assert '<select id="td-tag">' not in html

    parser = _TabAndTagParser()
    parser.feed(html)

    for input_id in ("prof-tags-input", "td-tag-input"):
        assert input_id in parser.inputs, f"Missing #{input_id}"
        attrs = parser.inputs[input_id]
        assert attrs.get("autocomplete") == "off"
        assert attrs.get("data-1p-ignore") == "true"
        assert attrs.get("data-lpignore") == "true"
        assert attrs.get("data-bwignore") == "true"
        assert attrs.get("data-form-type") == "other"
        assert attrs.get("enterkeyhint") == "done"
        assert len(attrs.get("placeholder", "")) <= 30
        assert input_id in parser.labels

    assert 'id="prof-tags-widget"' in html
    assert 'id="td-tag-widget"' in html
    assert html.count('data-tag-add="true"') == 2
    assert html.count('data-tag-suggestions="true"') == 2


def test_tabs_bar_alignment_css_and_no_ics_support(tmp_path: Path) -> None:
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    assert "--panel-max-w: 780px;" in css
    assert "--panel-pad-x: 1rem;" in css
    assert re.search(
        r"\.tabs-bar\s*\{[^}]*max-inline-size:\s*calc\(var\(--panel-max-w\)\s*\+\s*\(var\(--panel-pad-x\)\s*\*\s*2\)\);",
        css,
        re.DOTALL,
    )
    assert re.search(r"\.tabs-bar\s*\{[^}]*margin-inline:\s*auto;", css, re.DOTALL)
    assert re.search(r"@media\s*\(max-width:\s*960px\)\s*\{[^}]*--panel-pad-x:\s*0\.75rem;", css, re.DOTALL)
    assert ".tabs-bar-wrap" not in css

    # Verify iOS anti-zoom compliance on tag chip input
    assert re.search(r"\.tag-chip-text-input\s*\{[^}]*font-size:\s*1rem;", css, re.DOTALL)
    assert re.search(
        r"@media\s*\(pointer:\s*fine\)\s*\{[\s\S]*?\.tag-chip-text-input\s*\{[^}]*font-size:\s*0\.9375rem;",
        css,
    )

    # Confirm zero .ics export/feed support
    client = authed_client(tmp_path)
    bad_export = client.get("/api/export?format=ics")
    assert bad_export.status_code == 400
    assert client.get("/api/calendar.ics").status_code == 404


def test_profile_tags_array_and_custom_task_tag_roundtrip(tmp_path: Path) -> None:
    client = authed_client(tmp_path)
    today = client.get("/api/board").json()["today"]

    upd = client.patch("/api/profile", json={"tags": ["School", "Math", "Guitar", "school"]})
    assert upd.status_code == 200
    assert upd.json()["profile"]["tags"] == ["School", "Math", "Guitar"]

    created = client.post(
        "/api/tasks",
        json={
            "title": "Read bio notes",
            "tier": "must",
            "est_minutes": 30,
            "scheduled_date": today,
            "tag": "Biology",
        },
    )
    assert created.status_code == 200
    task = created.json()["task"]
    assert task["tag"] == "Biology"

    cleared = client.patch(f"/api/tasks/{task['id']}", json={"tag": ""})
    assert cleared.status_code == 200
    assert cleared.json()["task"]["tag"] == ""


def test_tag_chip_input_js_interactions_via_node() -> None:
    tag_input_path = STATIC_DIR / "js" / "tag_input.js"
    script = f"""
import assert from "node:assert/strict";
import {{ registerHooks }} from "node:module";
import {{ pathToFileURL }} from "node:url";

const announcements = [];
registerHooks({{
  resolve(specifier, context, nextResolve) {{
    if (specifier === "toolbox-ui") {{
      return {{ shortCircuit: true, url: "data:text/javascript," + encodeURIComponent(`
        export function ariaNotify(msg) {{ globalThis.__TEST_ARIA__.push(msg); }}
        export function disableAutofill(el) {{
          el.setAttribute("autocomplete", "off");
          el.setAttribute("data-1p-ignore", "true");
          el.setAttribute("data-lpignore", "true");
          el.setAttribute("data-bwignore", "true");
          el.setAttribute("data-form-type", "other");
          return el;
        }}
        export function tbIcon(name, size) {{
          const svg = document.createElement("svg");
          svg.setAttribute("data-icon", name);
          svg.setAttribute("data-size", String(size || ""));
          const use = document.createElement("use");
          use.setAttribute("href", "/_toolbox/ui/icons.svg#tb-icon-" + name);
          svg.append(use);
          return svg;
        }}
      `) }};
    }}
    return nextResolve(specifier, context);
  }},
}});

globalThis.__TEST_ARIA__ = announcements;

class MiniElement {{
  constructor(tag) {{
    this.tagName = tag.toUpperCase();
    this.attrs = new Map();
    this.dataset = {{}};
    this.children = [];
    this.listeners = new Map();
    this.className = "";
    this.hidden = false;
    this.value = "";
    this.placeholder = "";
    this.type = "";
    this.textContent = "";
    this.parentNode = null;
    this.focusCount = 0;
  }}
  setAttribute(k, v) {{
    this.attrs.set(k, String(v));
    if (k.startsWith("data-")) {{
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      this.dataset[camel] = String(v);
    }}
  }}
  getAttribute(k) {{
    return this.attrs.has(k) ? this.attrs.get(k) : null;
  }}
  append(...nodes) {{
    for (const n of nodes) {{
      n.parentNode = this;
      this.children.push(n);
    }}
  }}
  replaceChildren(...nodes) {{
    this.children = [];
    this.append(...nodes);
  }}
  addEventListener(type, fn) {{
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }}
  dispatch(type, extra = {{}}) {{
    let defaultPrevented = false;
    let stopped = false;
    const ev = {{
      type,
      target: this,
      detail: 1,
      isComposing: false,
      keyCode: 0,
      preventDefault() {{ defaultPrevented = true; }},
      stopPropagation() {{ stopped = true; }},
      get defaultPrevented() {{ return defaultPrevented; }},
      get propagationStopped() {{ return stopped; }},
      ...extra,
    }};
    for (const fn of this.listeners.get(type) || []) fn(ev);
    return ev;
  }}
  focus() {{
    this.focusCount += 1;
  }}
  matches(sel) {{
    if (sel.startsWith(".")) {{
      return this.className.split(/\\s+/).includes(sel.slice(1));
    }}
    const attrMatch = sel.match(/^\\[([^=\\]]+)(?:="([^"]*)")?\\]$/);
    if (attrMatch) {{
      const [, attr, val] = attrMatch;
      if (!this.attrs.has(attr)) return false;
      return val === undefined ? true : this.attrs.get(attr) === val;
    }}
    return this.tagName.toLowerCase() === sel.toLowerCase();
  }}
  closest(selList) {{
    const parts = selList.split(",").map((s) => s.trim());
    let cur = this;
    while (cur) {{
      if (parts.some((p) => cur.matches(p))) return cur;
      cur = cur.parentNode;
    }}
    return null;
  }}
  querySelectorAll(sel) {{
    const out = [];
    const walk = (node) => {{
      for (const ch of node.children) {{
        if (ch.matches(sel)) out.push(ch);
        walk(ch);
      }}
    }};
    walk(this);
    return out;
  }}
  querySelector(sel) {{
    return this.querySelectorAll(sel)[0] || null;
  }}
}}

globalThis.document = {{
  createElement: (tag) => new MiniElement(tag),
}};
let finePointer = false;
globalThis.window = {{
  matchMedia: (q) => ({{ matches: q.includes("pointer: fine") ? finePointer : false }}),
}};

function makeWidget() {{
  const root = new MiniElement("div");
  root.className = "tag-chip-widget";
  const control = new MiniElement("div");
  control.setAttribute("data-tag-control", "true");
  const list = new MiniElement("div");
  list.setAttribute("data-tag-list", "true");
  const entry = new MiniElement("div");
  const input = new MiniElement("input");
  input.className = "tag-chip-text-input";
  const addBtn = new MiniElement("button");
  addBtn.type = "button";
  addBtn.setAttribute("data-tag-add", "true");
  entry.append(input, addBtn);
  control.append(list, entry);
  const suggWrap = new MiniElement("div");
  suggWrap.setAttribute("data-tag-suggestions", "true");
  const suggList = new MiniElement("div");
  suggList.setAttribute("data-tag-suggestions-list", "true");
  suggWrap.append(suggList);
  root.append(control, suggWrap);
  return {{ root, control, list, input, addBtn, suggWrap, suggList }};
}}

const mod = await import(pathToFileURL({json.dumps(str(tag_input_path))}).href);
const {{ createTagChipInput, collectKnownTags, normalizeTag, parseTagTokens }} = mod;

// Pure normalization helpers
assert.equal(normalizeTag("  School ,  Club "), "School Club");
assert.deepEqual(parseTagTokens("School, Work; Fun\\n  , Rest "), ["School", "Work", "Fun", "Rest"]);

// 1. Multi-tag Routine palette widget
const dom = makeWidget();
let limitCalled = 0;
const ctrl = createTagChipInput(dom.root, {{
  maxTags: 16,
  onLimitReached: (n) => {{ limitCalled = n; }},
}});
ctrl.setTags(["School", "Work"]);
assert.deepEqual(ctrl.getTags(), ["School", "Work"]);
assert.equal(dom.input.getAttribute("autocomplete"), "off");
assert.equal(dom.input.getAttribute("data-1p-ignore"), "true");

// Selected chips render .tb-chip + .btn-chip-close + #tb-icon-close (zero raw ×)
const pills = dom.list.querySelectorAll(".tb-chip");
assert.equal(pills.length, 2);
const firstClose = pills[0].querySelector(".btn-chip-close");
assert.equal(firstClose.type, "button");
assert.equal(firstClose.getAttribute("aria-label"), "Remove tag School");
assert.equal(firstClose.querySelector("use").getAttribute("href"), "/_toolbox/ui/icons.svg#tb-icon-close");
assert.equal(firstClose.textContent, "");

// Quick-pick suggestions pull from profile + tasks and exclude already-added tags case-insensitively
const known = collectKnownTags(
  {{ profile: {{ tags: ["School", "Work"] }} }},
  new Map([["t1", {{ tag: "Biology" }}], ["t2", {{ tag: "school" }}]]),
  {{ includeDefaults: true }},
);
ctrl.setSuggestions(known);
const suggBtns = dom.suggList.querySelectorAll(".tag-suggest-chip");
const suggNames = suggBtns.map((b) => b.dataset.tagSuggest);
assert.ok(suggNames.includes("Biology"));
assert.ok(suggNames.includes("Fun"));
assert.ok(!suggNames.includes("School"));
assert.ok(!suggNames.includes("Work"));

// Clicking suggestion chip adds tag in 1 click without focusing input on touch device
const bioBtn = suggBtns.find((b) => b.dataset.tagSuggest === "Biology");
bioBtn.dispatch("click");
assert.deepEqual(ctrl.getTags(), ["School", "Work", "Biology"]);
assert.equal(dom.input.focusCount, 0);

// Enter commits typed tag, trims, strips stray commas, deduplicates case-insensitively
dom.input.value = "  Math , ";
const enterEv = dom.input.dispatch("keydown", {{ key: "Enter" }});
assert.equal(enterEv.defaultPrevented, true);
assert.deepEqual(ctrl.getTags(), ["School", "Work", "Biology", "Math"]);
assert.equal(dom.input.value, "");

// IME composing Enter is ignored
dom.input.value = "日本語";
const imeEv = dom.input.dispatch("keydown", {{ key: "Enter", isComposing: true }});
assert.equal(imeEv.defaultPrevented, false);
assert.equal(dom.input.value, "日本語");
dom.input.value = "";

// Case-insensitive duplicate is ignored
dom.input.value = "MATH";
dom.input.dispatch("keydown", {{ key: "Enter" }});
assert.deepEqual(ctrl.getTags(), ["School", "Work", "Biology", "Math"]);

// Comma keydown commits tag
dom.input.value = "Guitar";
const commaEv = dom.input.dispatch("keydown", {{ key: "," }});
assert.equal(commaEv.defaultPrevented, true);
assert.deepEqual(ctrl.getTags(), ["School", "Work", "Biology", "Math", "Guitar"]);

// Mobile soft-keyboard comma in input event splits immediately
dom.input.value = "Errand, Fun";
dom.input.dispatch("input");
assert.deepEqual(ctrl.getTags(), ["School", "Work", "Biology", "Math", "Guitar", "Errand"]);
assert.equal(dom.input.value, "Fun");

// Blur commits pending text
dom.input.dispatch("blur");
assert.deepEqual(ctrl.getTags(), ["School", "Work", "Biology", "Math", "Guitar", "Errand", "Fun"]);
assert.equal(dom.input.value, "");

// Paste splits comma/semicolon/newline values cleanly
const pasteEv = dom.input.dispatch("paste", {{
  clipboardData: {{ getData: () => "Chess, Art; Music\\nwork" }},
}});
assert.equal(pasteEv.defaultPrevented, true);
assert.deepEqual(ctrl.getTags(), ["School", "Work", "Biology", "Math", "Guitar", "Errand", "Fun", "Chess", "Art", "Music"]);

// Add button commits pending text
dom.input.value = "Swim";
dom.addBtn.dispatch("click");
assert.ok(ctrl.getTags().includes("Swim"));
assert.equal(dom.input.value, "");

// Backspace on empty input removes last chip
const bsEv = dom.input.dispatch("keydown", {{ key: "Backspace" }});
assert.equal(bsEv.defaultPrevented, true);
assert.ok(!ctrl.getTags().includes("Swim"));

// Clicking chip close removes that chip without mobile keyboard slam
const workClose = dom.list.querySelectorAll(".btn-chip-close")[1];
workClose.dispatch("click", {{ detail: 1 }});
assert.ok(!ctrl.getTags().includes("Work"));
assert.equal(dom.input.focusCount, 0);

// Max tags cap (16)
ctrl.addTags(["A1","A2","A3","A4","A5","A6","A7","A8","A9","A10"]);
assert.equal(ctrl.getTags().length, 16);
assert.equal(limitCalled, 16);

// 2. Single-tag Task modal widget (maxTags: 1)
const taskDom = makeWidget();
const taskCtrl = createTagChipInput(taskDom.root, {{ maxTags: 1 }});
taskCtrl.setSuggestions(["School", "Work", "Fun"]);
taskCtrl.setTags(["School"]);
assert.deepEqual(taskCtrl.getTags(), ["School"]);
const workSuggest = taskDom.suggList.querySelectorAll(".tag-suggest-chip").find((b) => b.dataset.tagSuggest === "Work");
workSuggest.dispatch("click");
assert.deepEqual(taskCtrl.getTags(), ["Work"]);
taskDom.list.querySelector(".btn-chip-close").dispatch("click");
assert.deepEqual(taskCtrl.getTags(), []);
"""
    res = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Node tag_input test failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
