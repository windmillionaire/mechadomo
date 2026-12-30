from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from toolbox_core.testing import assert_toolbox_app_contract

APP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_DIR.parents[1]


def test_radar_full_20_point_toolbox_contract() -> None:
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="radar",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
        strict_auth_csrf=True,
        strict_sqlite_chassis=True,
        strict_advisor_chassis=True,
        strict_multipart_uploads=True,
        strict_runtime_security=True,
        strict_settings_contract=True,
    )


@pytest.mark.skipif(not shutil.which("node"), reason="Node is required to test Radar advisor.js runtime")
def test_radar_advisor_send_message_streams_and_cleans_up_without_crash() -> None:
    advisor_uri = (APP_DIR / "app" / "static" / "js" / "advisor.js").as_uri()
    state_uri = (APP_DIR / "app" / "static" / "js" / "state.js").as_uri()
    ui_entry_uri = (
        REPO_ROOT / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "ui.js"
    ).as_uri()
    loader_src = (
        f'export async function resolve(specifier, context, nextResolve) {{'
        f'  if (specifier === "toolbox-ui") return {{ shortCircuit: true, url: {json.dumps(ui_entry_uri)} }};'
        f'  return nextResolve(specifier, context);'
        f'}}'
    )
    loader_url = "data:text/javascript," + loader_src.replace("%", "%25").replace("#", "%23")

    script = f"""
import assert from "node:assert/strict";
import {{ register }} from "node:module";

register({json.dumps(loader_url)});

function makeEl(tag = "div", id = "") {{
  const attrs = new Map();
  const listeners = new Map();
  const el = {{
    id,
    tagName: tag.toUpperCase(),
    className: "",
    textContent: "",
    value: "",
    hidden: false,
    disabled: false,
    dataset: {{}},
    children: [],
    style: {{ setProperty() {{}}, removeProperty() {{}} }},
    classList: {{
      _set: new Set(),
      add(c) {{ this._set.add(c); }},
      remove(c) {{ this._set.delete(c); }},
      contains(c) {{ return this._set.has(c); }},
      toggle(c, f) {{ if (f === undefined) {{ if (this._set.has(c)) this._set.delete(c); else this._set.add(c); }} else if (f) this._set.add(c); else this._set.delete(c); }},
    }},
    scrollTop: 0,
    scrollHeight: 120,
    clientHeight: 100,
    setAttribute(k, v) {{ attrs.set(k, String(v)); }},
    setAttributeNS(_ns, k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.get(k) ?? null; }},
    removeAttribute(k) {{ attrs.delete(k); }},
    append(...nodes) {{
      for (const n of nodes) {{
        if (n && typeof n === "object") n.parentNode = el;
        el.children.push(n);
      }}
    }},
    replaceChildren(...nodes) {{
      el.children = [];
      el.append(...nodes);
    }},
    remove() {{
      if (el.parentNode) {{
        el.parentNode.children = el.parentNode.children.filter((c) => c !== el);
      }}
    }},
    addEventListener(type, fn) {{
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    }},
    removeEventListener(type, fn) {{
      if (!listeners.has(type)) return;
      listeners.set(type, listeners.get(type).filter((f) => f !== fn));
    }},
    contains(node) {{
      if (node === el) return true;
      return el.children.some((c) => typeof c === "object" && c && c.contains?.(node));
    }},
    querySelector(sel) {{
      const walk = (node) => {{
        for (const child of node.children || []) {{
          if (!child || typeof child !== "object") continue;
          if (sel.startsWith(".") && String(child.className || "").split(/\\s+/).includes(sel.slice(1))) return child;
          const found = walk(child);
          if (found) return found;
        }}
        return null;
      }};
      return walk(el);
    }},
    allText() {{
      return [el.textContent, ...el.children.map((c) => (typeof c === "string" ? c : c?.allText?.() || ""))].join(" ").trim();
    }},
  }};
  return el;
}}

const byId = new Map();
for (const [id, tag] of [
  ["advisor-resizer", "div"],
  ["workspace-layout", "div"],
  ["advisor-pane", "aside"],
  ["advisor-scrim", "div"],
  ["toggle-advisor-btn", "button"],
  ["chat-close-btn", "button"],
  ["app-shell", "div"],
  ["advisor-messages", "div"],
  ["advisor-form", "form"],
  ["advisor-input", "textarea"],
  ["advisor-prompts", "div"],
  ["advisor-thread-bar", "div"],
  ["chat-thread-select", "select"],
  ["chat-delete-thread-btn", "button"],
  ["advisor-send-btn", "button"],
  ["advisor-cancel-btn", "button"],
]) {{
  byId.set(id, makeEl(tag, id));
}}
byId.get("advisor-cancel-btn").hidden = true;

let activeIntervals = new Set();
let nextIntervalId = 1;
globalThis.document = {{
  getElementById: (id) => byId.get(id) ?? null,
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  createTextNode: (t) => String(t),
  querySelector: () => null,
  querySelectorAll: () => [],
  body: makeEl("body"),
  documentElement: makeEl("html"),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};
globalThis.window = {{
  setInterval: () => {{
    const id = nextIntervalId++;
    activeIntervals.add(id);
    return id;
  }},
  clearInterval: (id) => activeIntervals.delete(id),
  setTimeout: () => 1,
  clearTimeout: () => {{}},
  requestAnimationFrame: (fn) => {{ fn(); return 1; }},
  cancelAnimationFrame: () => {{}},
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
  innerWidth: 1280,
}};
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.CSS = {{ supports: () => false }};

function makeSSE(chunks) {{
  const enc = new TextEncoder();
  const body = new ReadableStream({{
    start(controller) {{
      for (const c of chunks) controller.enqueue(enc.encode(c));
      controller.close();
    }},
  }});
  return new Response(body, {{ status: 200, headers: {{ "Content-Type": "text/event-stream" }} }});
}}

let streamMode = "ok";
globalThis.fetch = async (url, opts = {{}}) => {{
  if (url === "/api/advisor/threads" && (!opts.method || opts.method === "GET")) {{
    return Response.json({{ threads: [{{ id: "t-1", title: "AI Scout" }}] }});
  }}
  if (url === "/api/advisor/threads/t-1/messages") {{
    return Response.json({{ messages: [] }});
  }}
  if (url === "/api/advisor/stream") {{
    if (streamMode === "error") {{
      return makeSSE([
        'event: status\\ndata: {{"type":"status","message":"Searching..."}}\\n\\n',
        'event: text_delta\\ndata: {{"type":"text_delta","text":"Draft\\n```radar-proposal\\n{{\\"title\\":\\"Cafe\\""}}\\n\\n',
        'event: error\\ndata: {{"type":"error","message":"Scout timed out"}}\\n\\n',
      ]);
    }}
    return makeSSE([
      'event: status\\ndata: {{"type":"status","message":"Checking Brooklyn spots..."}}\\n\\n',
      'event: text_delta\\ndata: {{"type":"text_delta","text":"Try these spots!\\n```radar-proposal\\n{{\\"title\\":\\"Save Cafe\\""}}\\n\\n',
      'event: done\\ndata: {{"type":"done","clean_text":"Try these spots!","model":"gemini-helium-medium","proposals":[{{"id":"p-1","action":"save_place","title":"Save Cafe","summary":"Great coffee","status":"pending"}}],"steps":[{{"label":"Verify place"}}]}}\\n\\n',
    ]);
  }}
  return Response.json({{ detail: "unexpected " + url }}, {{ status: 404 }});
}};

const {{ initAdvisor, sendAdvisorMessage }} = await import({json.dumps(advisor_uri)});
const {{ state }} = await import({json.dumps(state_uri)});

initAdvisor();
await sendAdvisorMessage("Best coffee near me?");

// 1. Success turn did not throw, rendered prose + proposal, stopped activity interval, and unlocked UI
assert.equal(state.advisorStreaming, false);
assert.equal(byId.get("advisor-send-btn").disabled, false);
assert.equal(byId.get("advisor-cancel-btn").hidden, true);
assert.equal(activeIntervals.size, 0, "renderLiveActivity interval must be cleaned up in finally");
const msgs = byId.get("advisor-messages");
assert.equal(msgs.children.length, 2);
const liveBubble = msgs.children[1];
const liveBody = liveBubble.querySelector(".chat-body");
const proposalSlot = liveBubble.querySelector(".chat-proposals");
assert.equal(liveBubble.querySelector(".chat-live-activity"), null, "inline live activity must be removed after finalize");
assert.ok(liveBody, "assistant bubble must render .chat-body");
assert.ok(proposalSlot, "assistant bubble must render .chat-proposals");
assert.match(liveBody.allText(), /Try these spots!/);
assert.doesNotMatch(liveBody.allText(), /radar-proposal/);
assert.match(proposalSlot.allText(), /Save Cafe/);
assert.equal(proposalSlot.querySelector(".tb-proposal-pending-slot"), null);

// 2. Error turn also clears pending placeholder, stops interval, and unlocks UI
streamMode = "error";
await sendAdvisorMessage("Trigger error");
assert.equal(state.advisorStreaming, false);
assert.equal(byId.get("advisor-send-btn").disabled, false);
assert.equal(byId.get("advisor-cancel-btn").hidden, true);
assert.equal(activeIntervals.size, 0);
const errBubble = msgs.children[3];
const errBody = errBubble.querySelector(".chat-body");
const errProposals = errBubble.querySelector(".chat-proposals");
assert.equal(errBubble.querySelector(".chat-live-activity"), null);
const errPlaceholder = errProposals?.querySelector(".tb-proposal-pending-slot");
assert.ok(!errPlaceholder || errPlaceholder.hidden === true, "Pending placeholder must be hidden on error");
assert.match(errBody.allText(), /Scout timed out/);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Radar advisor.js runtime test failed:\n{res.stderr}\n{res.stdout}"
