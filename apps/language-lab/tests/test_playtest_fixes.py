"""Regression tests for Language Lab playtest fixes (X6, X8, 13.71-13.74)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parents[1] / "app" / "static"


def test_language_lab_playtest_contracts_x6_13_71_to_13_74_and_x8() -> None:
    """Verify HTML/CSS/JS contracts for AI Tutor, resizer, segmented controls, modals, select, Memory hint, and toast audit."""
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    styles_css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    advisor_js = (STATIC_DIR / "js" / "advisor.js").read_text(encoding="utf-8")
    auth_js = (STATIC_DIR / "js" / "auth.js").read_text(encoding="utf-8")
    dialogs_js = (STATIC_DIR / "js" / "modals" / "dialogs.js").read_text(encoding="utf-8")
    profile_js = (STATIC_DIR / "js" / "views" / "profile.js").read_text(encoding="utf-8")
    speak_js = (STATIC_DIR / "js" / "views" / "speak.js").read_text(encoding="utf-8")
    watch_js = (STATIC_DIR / "js" / "views" / "watch.js").read_text(encoding="utf-8")

    # X6 / 13.71 / 13.73: Boot-closed AI Tutor, robot icon + "+ New", stacked starter cards, live 6px resizer
    assert 'id="workspace-layout" class="workspace-layout advisor-collapsed"' in index_html
    assert 'id="toggle-advisor-btn"' in index_html
    assert 'aria-expanded="false"' in index_html
    assert '<tb-icon name="robot" size="md"></tb-icon>' in index_html
    assert (
        'id="chat-reset-btn" class="btn btn-ghost btn-sm" title="Start a fresh tutor thread"><span>+ New</span></button>'
        in index_html
    )
    assert '<div id="advisor-prompts" class="advisor-prompts"></div>' in index_html
    assert "advisor-prompts tb-chip-bar" not in index_html
    assert ".advisor-prompts {" not in styles_css
    assert "defaultOpen: false" in advisor_js
    assert 'storageKeyOpen: "language.advisorOpen"' in advisor_js
    assert 'starterPromptsEl: $("advisor-prompts")' in advisor_js
    assert "starterPrompts: TUTOR_STARTER_PROMPTS" in advisor_js
    assert "hideThreadBarWhenSingle: false" in advisor_js
    assert 'quickPromptSelector: "[data-quick-prompt]"' not in advisor_js

    # 13.71: [role="separator"] resizer uses canonical .pane-resizer and is not hidden/collapsed by app CSS
    resizer_block = re.search(r'<div[^>]*id="advisor-resizer"[^>]*>', index_html)
    assert resizer_block is not None
    resizer_tag = resizer_block.group(0)
    assert 'class="pane-resizer no-print"' in resizer_tag
    assert 'role="separator"' in resizer_tag
    assert 'aria-orientation="vertical"' in resizer_tag
    assert ".pane-resizer" not in styles_css
    assert "#advisor-resizer" not in styles_css
    assert 'resizer: $("advisor-resizer")' in advisor_js
    assert 'container: $("workspace-layout")' in advisor_js

    # 13.72: No broken anchor-positioned segmented overrides in app CSS
    assert "anchor-name" not in styles_css
    assert "position-anchor" not in styles_css
    assert ".tb-segmented::before" not in styles_css

    # 13.74 (a): New Speaking Drill modal footer has strictly 2 direct children (matches Edit Language Profile on mobile)
    drill_foot_match = re.search(
        r'<dialog id="drill-dialog"[\s\S]*?<div class="tb-dialog-foot">([\s\S]*?)</div>\s*</form>',
        index_html,
    )
    assert drill_foot_match is not None
    drill_foot_inner = drill_foot_match.group(1)
    assert '<span class="drill-dialog-primary-slot">' in drill_foot_inner
    assert 'id="drill-extract-btn"' in drill_foot_inner
    assert 'id="drill-save-btn"' in drill_foot_inner
    assert ".drill-dialog-primary-slot {" in styles_css

    # 13.74 (c): CEFR Level select preserves toolbox-core padding-inline-end under base-select
    assert "@supports (appearance: base-select)" in styles_css
    assert "select.tb-select:not(:has(> button))" in styles_css
    assert "padding-inline-end: 2rem;" in styles_css

    # 13.74 (d): Memory not connected includes calm FSRS bridge guidance
    assert "Memory not connected" in profile_js
    assert "Settings → Data & AI" in profile_js

    # 13.74 (b) & X8: Undo toasts use calm accent tone; redundant ok/narration toasts removed
    all_js = "\n".join([advisor_js, auth_js, dialogs_js, profile_js, speak_js, watch_js])
    assert not re.search(r'showToast\([\s\S]{0,200}?tone:\s*["\']ok["\']', all_js), (
        "Redundant tone:'ok' showToast still present in Language Lab JS"
    )
    removed_toasts = [
        "Switched to Fast",
        "Switched to Detailed 2-Pass",
        "Created new speaking drill.",
        "Saved profile.",
        "Profile calibrated to",
        "Switched active profile to",
        "Deleted profile",
        "Ready to practice phrase",
        "Added YouTube video",
        "Study breakdown ready",
        "curated video(s) to Watch",
    ]
    for noisy in removed_toasts:
        assert noisy not in all_js, f"Redundant toast still present: {noisy}"

    # Error toasts and calm undo toasts remain intact
    assert 'tone: "danger"' in auth_js
    assert 'tone: "danger"' in dialogs_js
    assert 'tone: "danger"' in profile_js
    assert 'tone: "danger"' in speak_js
    assert 'tone: "danger"' in watch_js
    assert "showUndoToast(" in watch_js
    assert "showUndoToast(" in speak_js


def test_runtime_memory_hint_and_calm_undo_toast_tones() -> None:
    """Verify Watch/Drill undo toast tones are 'accent' and disconnected Memory hint renders in Profile table."""
    profile_url = (STATIC_DIR / "js" / "views" / "profile.js").as_uri()
    watch_url = (STATIC_DIR / "js" / "views" / "watch.js").as_uri()
    speak_url = (STATIC_DIR / "js" / "views" / "speak.js").as_uri()
    state_url = (STATIC_DIR / "js" / "state.js").as_uri()

    script = f"""
import module from "node:module";

globalThis.__undoCalls = [];

const mockToolboxUi = `
export function confirmDialog() {{ return Promise.resolve(true); }}
export function createCardActions() {{ return globalThis.document.createElement("div"); }}
export function createQueryEpoch() {{ return {{ next() {{ return {{ isCurrent: () => true, signal: undefined }}; }} }}; }}
export function flushPendingUndoCommits() {{}}
export function openRememberDialog() {{}}
export function preserveViewportState(_s, fn) {{ fn?.(); }}
export function scrollIntoViewSafe() {{}}
export function showToast() {{}}
export function showUndoToast(msg, opts) {{ globalThis.__undoCalls.push({{ msg, opts }}); }}
export function swapPanel(_r, fn) {{ fn?.(); }}
export function tbIcon() {{ return globalThis.document.createElement("span"); }}
export function formatModelLabel(m) {{ return String(m || ""); }}
export function getTimezoneHeaders() {{ return {{}}; }}
export function getEffectiveTimezone() {{ return "UTC"; }}
export function syncTimezoneCookie() {{}}
`;

module.registerHooks({{
  resolve(specifier, context, nextResolve) {{
    if (specifier === "toolbox-ui") {{
      return {{ url: "data:text/javascript," + encodeURIComponent(mockToolboxUi), shortCircuit: true }};
    }}
    return nextResolve(specifier, context);
  }},
}});

const elements = new Map();
function makeEl(tag = "div", id = "") {{
  const el = {{
    tagName: tag.toUpperCase(),
    id,
    hidden: false,
    disabled: false,
    className: "",
    textContent: "",
    value: "",
    dataset: {{}},
    style: {{}},
    children: [],
    classList: {{ add() {{}}, remove() {{}}, toggle() {{}}, contains() {{ return false; }} }},
    get childElementCount() {{ return this.children.length; }},
    setAttribute() {{}},
    getAttribute() {{ return ""; }},
    addEventListener() {{}},
    append(...nodes) {{ this.children.push(...nodes); }},
    replaceChildren(...nodes) {{ this.children = [...nodes]; }},
    querySelector: () => null,
    querySelectorAll: () => [],
  }};
  if (id) elements.set(id, el);
  return el;
}}

globalThis.window = {{ clearInterval() {{}}, location: {{ origin: "https://language.example.com" }} }};
globalThis.document = {{
  getElementById(id) {{
    if (!elements.has(id)) makeEl("div", id);
    return elements.get(id);
  }},
  createElement: (tag) => makeEl(tag),
  querySelector: () => null,
  querySelectorAll: () => [],
}};

const {{ state }} = await import({state_url!r});
const {{ renderProfilesTab }} = await import({profile_url!r});
const {{ scheduleDeleteVideo }} = await import({watch_url!r});
const {{ scheduleDeleteDrill }} = await import({speak_url!r});

function allText(node) {{
  return [node.textContent || "", ...(node.children || []).map(allText)].join(" ");
}}

// 1. Disconnected Memory renders calm bridge guidance in Profile table
state.memoryEnabled = false;
state.memoryOrigin = "";
state.profile = {{
  id: "prof_1",
  name: "Spanish — Travel",
  target_lang: "es",
  spoken_dialect: "es-MX",
  listening_dialect: "es-ES",
  cefr_level: "B1",
  daily_new_limit: 12,
  interests: [],
  placement: {{}},
}};
state.profiles = [state.profile];
renderProfilesTab();
const profText = allText(document.getElementById("profiles-table-body"));
if (!profText.includes("Memory not connected") || !profText.includes("Settings → Data & AI")) {{
  throw new Error("Missing Memory bridge guidance hint, got: " + profText);
}}

// 2. Watch clip removal & Drill removal use calm 'accent' undo tone
const vid = {{ id: "vid_1", youtube_id: "dQw4w9WgXcQ", title: "Madrid Café" }};
state.videos = [vid];
scheduleDeleteVideo(vid);

const drill = {{ id: "drl_1", title: "Morning Café Order", prompt: "Order coffee." }};
state.drills = [drill];
state.activeDrill = drill;
scheduleDeleteDrill(drill);

if (globalThis.__undoCalls.length !== 2) {{
  throw new Error("Expected 2 undo toast calls, got " + globalThis.__undoCalls.length);
}}
for (const call of globalThis.__undoCalls) {{
  if (call.opts?.tone !== "accent") {{
    throw new Error("Expected calm accent tone on undo toast, got: " + JSON.stringify(call));
  }}
}}

console.log("PLAYTEST_FIXES_OK");
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Playtest fixes Node test failed:\n{proc.stderr}\n{proc.stdout}"
    assert "PLAYTEST_FIXES_OK" in proc.stdout
