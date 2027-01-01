"""Tests for unified settings UI, tz.js, push.js, suite.js, advisor model labels, and sw-runtime push."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from toolbox_core.testing import (
    audit_chrome_glyphs,
    audit_ios_antizoom_css,
    audit_js_autofill,
    audit_no_manual_theme_toggles,
    audit_no_native_popups,
)
from toolbox_core.ui import UI_STATIC_DIR, sw_response


def _run_node_module(script: str, label: str) -> None:
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"{label} failed:\nSTDERR:\n{res.stderr}\nSTDOUT:\n{res.stdout}"


def test_sw_response_enable_push_and_new_core_assets(tmp_path: Path) -> None:
    r_off = sw_response("habits")
    body_off = bytes(r_off.body).decode("utf-8")
    for asset in ("/tz.js", "/push.js", "/settings.js"):
        assert asset in body_off, f"Missing {asset} in generated /sw.js"
    assert '"enablePush"' not in body_off
    assert "push-icons/" not in body_off

    r_on = sw_response(
        "habits",
        enable_push=True,
        push_default_title="Habits",
        push_default_url="/#tab=log",
        push_default_badge="/static/badge-96.png",
    )
    body_on = bytes(r_on.body).decode("utf-8")
    m_cfg = re.search(r"self\.__TOOLBOX_SW__ = (\{[\s\S]*?\n\});", body_on)
    assert m_cfg is not None
    cfg = json.loads(m_cfg.group(1))
    assert cfg["enablePush"] is True
    assert cfg["pushDefaultTitle"] == "Habits"
    assert cfg["pushDefaultUrl"] == "/#tab=log"
    assert cfg["pushDefaultBadge"] == "/static/badge-96.png"
    assert cfg["pushDefaultIcon"].endswith("/push-icons/habits-default.png")
    assert cfg["pushDefaultIcon"] in cfg["uiAssets"]
    for rule_key, expected_file in (
        ("morning", "habits-morning.png"),
        ("evening", "habits-evening.png"),
        ("medication", "habits-medication.png"),
        ("habit", "habits-habit.png"),
        ("experiment", "habits-experiment.png"),
    ):
        icon_url = cfg["pushRuleIcons"][rule_key]
        assert icon_url.endswith(f"/push-icons/{expected_file}")
        assert icon_url in cfg["uiAssets"]
        assert (UI_STATIC_DIR / "push-icons" / expected_file).is_file()

    # Verify unknown/custom apps fall back cleanly to default-bell.png
    r_custom = sw_response("custom-local", enable_push=True)
    m_custom = re.search(r"self\.__TOOLBOX_SW__ = (\{[\s\S]*?\n\});", bytes(r_custom.body).decode("utf-8"))
    assert m_custom is not None
    custom_cfg = json.loads(m_custom.group(1))
    assert custom_cfg["pushDefaultIcon"].endswith("/push-icons/default-bell.png")
    assert custom_cfg["pushDefaultIcon"] in custom_cfg["uiAssets"]

    m_shell_off = re.search(r'const SHELL_CACHE = "([^"]+)";', body_off)
    m_shell_on = re.search(r'const SHELL_CACHE = "([^"]+)";', body_on)
    assert m_shell_off is not None and m_shell_on is not None
    assert m_shell_off.group(1) != m_shell_on.group(1)

    sw_file = tmp_path / "focus_sw.js"
    sw_file.write_text(body_on, encoding="utf-8")
    res = subprocess.run(["node", "--check", str(sw_file)], capture_output=True, text=True)
    assert res.returncode == 0, f"Generated push SW failed node --check:\n{res.stderr}"


def test_sw_runtime_push_notificationclick_and_resubscribe() -> None:
    sw_runtime_path = UI_STATIC_DIR / "sw-runtime.js"
    script = f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const src = fs.readFileSync({json.dumps(str(sw_runtime_path))}, "utf8");

function bootSw(config) {{
  const listeners = new Map();
  const notifications = [];
  const postedToClients = [];
  const openWindows = [];
  const fetchCalls = [];
  let clientsList = [];

  const sandbox = {{
    URL,
    Headers,
    Response,
    AbortController,
    setTimeout,
    clearTimeout,
    location: {{ origin: "https://habits.example.test" }},
    caches: {{
      async open() {{ return {{ async add() {{}}, async match() {{}}, async put() {{}} }}; }},
      async match() {{ return undefined; }},
      async keys() {{ return []; }},
      async delete() {{ return true; }},
    }},
    registration: {{
      async showNotification(title, options) {{
        notifications.push({{ title, options }});
      }},
      pushManager: {{
        async subscribe(opts) {{
          return {{
            endpoint: "https://push.example.test/fresh-sub",
            options: opts,
            toJSON() {{
              return {{
                endpoint: "https://push.example.test/fresh-sub",
                keys: {{ p256dh: "pk-123", auth: "au-456" }},
              }};
            }},
          }};
        }},
      }},
    }},
    clients: {{
      async claim() {{}},
      async matchAll() {{ return clientsList; }},
      async openWindow(url) {{ openWindows.push(url); }},
    }},
    skipWaiting: async () => {{}},
    addEventListener(type, fn) {{
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    }},
    fetch: async (url, opts) => {{
      fetchCalls.push({{ url, opts }});
      return new Response(JSON.stringify({{ ok: true }}), {{ status: 200 }});
    }},
  }};
  sandbox.self = sandbox;
  vm.runInNewContext(src, sandbox);
  sandbox.toolboxSw.init(config);
  return {{
    listeners,
    notifications,
    postedToClients,
    openWindows,
    fetchCalls,
    setClients(list) {{ clientsList = list; }},
  }};
}}

// 1. enablePush: false must NOT register push / notificationclick handlers
const disabled = bootSw({{ appKey: "picks", enablePush: false }});
assert.equal(disabled.listeners.has("push"), false);
assert.equal(disabled.listeners.has("notificationclick"), false);

// 2. enablePush: true registers push, notificationclick, and auto-resubscribe pushsubscriptionchange
const enabled = bootSw({{
  appKey: "habits",
  enablePush: true,
  pushDefaultTitle: "Habits",
  pushDefaultUrl: "/#tab=log",
  pushDefaultBadge: "/static/badge-96.png",
  pushDefaultIcon: "/_toolbox/ui/v/abc123/push-icons/habits-default.png",
  pushRuleIcons: {{
    morning: "/_toolbox/ui/v/abc123/push-icons/habits-morning.png",
    evening: "/_toolbox/ui/v/abc123/push-icons/habits-evening.png",
    habit: "/_toolbox/ui/v/abc123/push-icons/habits-habit.png",
    revisit: "/_toolbox/ui/v/abc123/push-icons/decisions-revisit.png",
  }},
}});
assert.equal(enabled.listeners.get("push")?.length, 1);
assert.equal(enabled.listeners.get("notificationclick")?.length, 1);

// 2a. JSON push payload resolves icon by rule_id
let waitP = null;
enabled.listeners.get("push")[0]({{
  data: {{ json: () => ({{ title: "Daily Check-In", body: "Log today", url: "/#tab=today&checkin=1", rule_id: "evening" }}) }},
  waitUntil(p) {{ waitP = p; }},
}});
await waitP;
assert.equal(enabled.notifications.length, 1);
assert.equal(enabled.notifications[0].title, "Daily Check-In");
assert.equal(enabled.notifications[0].options.body, "Log today");
assert.equal(enabled.notifications[0].options.badge, "/static/badge-96.png");
assert.equal(enabled.notifications[0].options.icon, "/_toolbox/ui/v/abc123/push-icons/habits-evening.png");
assert.equal(enabled.notifications[0].options.data.url, "/#tab=today&checkin=1");

// 2a-ii. Explicit unversioned icon upgrades to versioned precached URL (offline-safe while VM sleeps)
waitP = null;
enabled.listeners.get("push")[0]({{
  data: {{ json: () => ({{ title: "Habit", body: "Walk", icon: "/_toolbox/ui/push-icons/habits-habit.png" }}) }},
  waitUntil(p) {{ waitP = p; }},
}});
await waitP;
assert.equal(enabled.notifications[1].options.icon, "/_toolbox/ui/v/abc123/push-icons/habits-habit.png");

// 2a-iii. Decisions revisit via /_toolbox/push/test (rule_id="test", tag="decisions-revisit-42") matches tag token
waitP = null;
enabled.listeners.get("push")[0]({{
  data: {{ json: () => ({{ title: "Revisit", body: "Check in", rule_id: "test", tag: "decisions-revisit-42" }}) }},
  waitUntil(p) {{ waitP = p; }},
}});
await waitP;
assert.equal(enabled.notifications[2].options.icon, "/_toolbox/ui/v/abc123/push-icons/decisions-revisit.png");

// 2b. Plain-text push payload falls back cleanly to defaults + pushDefaultIcon
waitP = null;
enabled.listeners.get("push")[0]({{
  data: {{
    json() {{ throw new Error("not json"); }},
    text: () => "Plain text reminder",
  }},
  waitUntil(p) {{ waitP = p; }},
}});
await waitP;
assert.equal(enabled.notifications[3].title, "Habits");
assert.equal(enabled.notifications[3].options.body, "Plain text reminder");
assert.equal(enabled.notifications[3].options.icon, "/_toolbox/ui/v/abc123/push-icons/habits-default.png");
assert.equal(enabled.notifications[3].options.data.url, "/#tab=log");

// 2c. notificationclick focuses existing window & posts OPEN_DAILY_CHECKIN when checkin=1
let closed = false;
let focused = false;
const messages = [];
enabled.setClients([
  {{
    url: "https://habits.example.test/#tab=home",
    async focus() {{ focused = true; }},
    postMessage(m) {{ messages.push(m); }},
  }},
]);
waitP = null;
enabled.listeners.get("notificationclick")[0]({{
  notification: {{
    close() {{ closed = true; }},
    data: {{ url: "/#tab=today&checkin=1" }},
  }},
  waitUntil(p) {{ waitP = p; }},
}});
await waitP;
assert.equal(closed, true);
assert.equal(focused, true);
assert.equal(messages[0].type, "OPEN_DAILY_CHECKIN");
assert.equal(messages[0].url, "https://habits.example.test/#tab=today&checkin=1");

// 2d. notificationclick posts OPEN_URL for non-checkin URLs
waitP = null;
enabled.listeners.get("notificationclick")[0]({{
  notification: {{
    close() {{}},
    data: {{ url: "/#tab=now" }},
  }},
  waitUntil(p) {{ waitP = p; }},
}});
await waitP;
assert.equal(messages[1].type, "OPEN_URL");
assert.equal(messages[1].url, "https://habits.example.test/#tab=now");

// 2e. notificationclick opens a new window when no existing window matches
enabled.setClients([]);
waitP = null;
enabled.listeners.get("notificationclick")[0]({{
  notification: {{
    close() {{}},
    data: {{ url: "/#tab=log" }},
  }},
  waitUntil(p) {{ waitP = p; }},
}});
await waitP;
assert.deepEqual(enabled.openWindows, ["https://habits.example.test/#tab=log"]);

// 2f. pushsubscriptionchange auto-resubscribes + POSTs /api/push/subscribe + notifies windows
const subMessages = [];
enabled.setClients([{{ postMessage(m) {{ subMessages.push(m); }} }}]);
waitP = null;
enabled.listeners.get("pushsubscriptionchange")[0]({{
  oldSubscription: {{
    endpoint: "https://push.example.test/old-sub",
    options: {{ applicationServerKey: new Uint8Array([1, 2, 3]) }},
  }},
  newSubscription: null,
  waitUntil(p) {{ waitP = p; }},
}});
await waitP;
assert.equal(enabled.fetchCalls.length, 1);
assert.equal(enabled.fetchCalls[0].url, "/api/push/subscribe");
assert.equal(enabled.fetchCalls[0].opts.method, "POST");
const postedBody = JSON.parse(enabled.fetchCalls[0].opts.body);
assert.equal(postedBody.endpoint, "https://push.example.test/fresh-sub");
assert.equal(postedBody.p256dh, "pk-123");
assert.equal(postedBody.auth, "au-456");
assert.equal(subMessages[0].type, "TOOLBOX_PUSH_SUBSCRIPTION_CHANGED");
assert.equal(subMessages[0].newEndpoint, "https://push.example.test/fresh-sub");
"""
    _run_node_module(script, "sw-runtime push test")


def test_tz_js_and_advisor_format_model_label() -> None:
    tz_uri = (UI_STATIC_DIR / "tz.js").as_uri()
    advisor_uri = (UI_STATIC_DIR / "advisor.js").as_uri()
    ui_uri = (UI_STATIC_DIR / "ui.js").as_uri()
    script = f"""
import assert from "node:assert/strict";

const cookies = [];
class MiniEl {{
  constructor(tag) {{
    this.tagName = String(tag).toUpperCase();
    this.className = "";
    this.textContent = "";
    this.dataset = {{}};
    this.children = [];
    this.attributes = new Map();
    this.style = {{ setProperty() {{}}, removeProperty() {{}} }};
  }}
  setAttribute(k, v) {{ this.attributes.set(k, String(v)); }}
  setAttributeNS(_ns, k, v) {{ this.attributes.set(k, String(v)); }}
  getAttribute(k) {{ return this.attributes.get(k) ?? null; }}
  append(...nodes) {{ this.children.push(...nodes); }}
  replaceChildren(...nodes) {{ this.children = [...nodes]; }}
  addEventListener() {{}}
  findAll(pred, acc = []) {{
    if (pred(this)) acc.push(this);
    for (const c of this.children) c?.findAll?.(pred, acc);
    return acc;
  }}
}}

globalThis.window = {{
  location: {{ protocol: "https:", origin: "https://spending.example.test", hostname: "spending.example.test" }},
  addEventListener() {{}},
  removeEventListener() {{}},
  matchMedia: () => ({{ matches: false }}),
  setTimeout,
  clearTimeout,
}};
globalThis.document = {{
  set cookie(val) {{ cookies.push(val); }},
  get cookie() {{ return cookies.at(-1) || ""; }},
  createElement: (tag) => new MiniEl(tag),
  createElementNS: (_ns, tag) => new MiniEl(tag),
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener() {{}},
  removeEventListener() {{}},
}};

const tzMod = await import({json.dumps(tz_uri)});
const {{ formatModelLabel, renderTurnFooter }} = await import({json.dumps(advisor_uri)});
const uiMod = await import({json.dumps(ui_uri)});

// ui.js barrel exports all new modules
assert.equal(uiMod.initToolboxTimezone, tzMod.initToolboxTimezone);
assert.equal(uiMod.formatModelLabel, formatModelLabel);
assert.equal(typeof uiMod.renderPushSettingsSection, "function");
assert.equal(typeof uiMod.initSettingsModal, "function");
assert.equal(typeof uiMod.openSettingsModal, "function");

// tz.js validation & precedence
assert.equal(tzMod.isValidIanaTimezone("America/Los_Angeles"), true);
assert.equal(tzMod.isValidIanaTimezone("UTC"), true);
assert.equal(tzMod.isValidIanaTimezone("../Etc/UTC"), false);
assert.equal(tzMod.isValidIanaTimezone("America/New_York; Domain=evil.test"), false);
assert.equal(tzMod.isValidIanaTimezone("Not/A_Real_Zone"), false);

const detected = tzMod.detectBrowserTimezone();
assert.equal(tzMod.isValidIanaTimezone(detected), true);

assert.equal(
  tzMod.getEffectiveTimezone({{ timezone_mode: "pinned", timezone: "America/Chicago" }}),
  "America/Chicago",
);
assert.equal(
  tzMod.getEffectiveTimezone({{ timezone_mode: "auto", timezone: "America/Chicago" }}),
  detected,
);

const effective = tzMod.initToolboxTimezone({{ timezone_mode: "pinned", timezone: "Europe/London" }});
assert.equal(effective, "Europe/London");
assert.equal(tzMod.getEffectiveTimezone(), "Europe/London");
assert.deepEqual(tzMod.getTimezoneHeaders(), {{ "X-Timezone": "Europe/London" }});
assert.equal(
  cookies.at(-1),
  "toolbox_tz=Europe/London; path=/; max-age=31536000; SameSite=Lax; Secure",
);
assert.equal(cookies.at(-1).includes("Domain="), false);

// advisor.js formatModelLabel never leaks codenames
assert.equal(formatModelLabel("gemini-helium-low"), "Fast");
assert.equal(formatModelLabel("gemini-helium-medium"), "Balanced");
assert.equal(formatModelLabel("gemini-helium-high"), "Balanced");
assert.equal(formatModelLabel("gemini-4-neon-low"), "Deep");
assert.equal(formatModelLabel("gemini-4-neon-medium"), "Deep");
assert.equal(formatModelLabel("gemini-4-neon-high"), "Extra Deep");
assert.equal(formatModelLabel("gemini-4-carbon"), "Extra Deep");
assert.equal(formatModelLabel("Fast"), "Fast");
assert.equal(formatModelLabel("Balanced"), "Balanced");
assert.equal(formatModelLabel("Deep"), "Deep");
assert.equal(formatModelLabel("Extra Deep"), "Extra Deep");
assert.equal(formatModelLabel(""), "");

const footer = renderTurnFooter({{ text: "Done", model: "gemini-4-neon-medium" }});
const pill = footer.findAll((n) => n.className === "chat-model-pill")[0];
assert.ok(pill);
assert.equal(pill.textContent, "Deep");
assert.equal(/neon|helium/i.test(pill.textContent), false);
"""
    _run_node_module(script, "tz.js and advisor.js formatModelLabel test")


def test_suite_js_set_utilities_bugfix_and_builtin_settings_row() -> None:
    suite_uri = (UI_STATIC_DIR / "suite.js").as_uri()
    script = f"""
import assert from "node:assert/strict";

class MiniEl {{
  constructor(tag = "div") {{
    this.tagName = String(tag).toUpperCase();
    this.id = "";
    this.className = "";
    this.textContent = "";
    this.href = "";
    this.type = "";
    this.children = [];
    this.attributes = new Map();
    this.listeners = new Map();
    this.dispatched = [];
    this.style = {{ setProperty() {{}}, removeProperty() {{}} }};
    this.classList = {{
      _set: new Set(),
      add(c) {{ this._set.add(c); }},
      remove(c) {{ this._set.delete(c); }},
      contains(c) {{ return this._set.has(c); }},
    }};
  }}
  setAttribute(k, v) {{ this.attributes.set(k, String(v)); }}
  setAttributeNS(_ns, k, v) {{ this.attributes.set(k, String(v)); }}
  getAttribute(k) {{ return this.attributes.get(k) ?? null; }}
  hasAttribute(k) {{ return this.attributes.has(k); }}
  removeAttribute(k) {{ this.attributes.delete(k); }}
  append(...nodes) {{
    for (const n of nodes) {{
      if (n && typeof n === "object") {{
        if (n.tagName === "#FRAGMENT") {{
          this.append(...n.children);
        }} else {{
          this.children.push(n);
        }}
      }}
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
  removeEventListener(type, fn) {{
    const arr = this.listeners.get(type);
    if (!arr) return;
    const i = arr.indexOf(fn);
    if (i >= 0) arr.splice(i, 1);
  }}
  dispatchEvent(ev) {{
    this.dispatched.push(ev);
    for (const fn of this.listeners.get(ev.type) || []) fn(ev);
    return true;
  }}
  click() {{
    for (const fn of this.listeners.get("click") || []) fn({{ target: this, stopPropagation() {{}} }});
  }}
  querySelector(sel) {{
    if (sel.startsWith("#")) {{
      const id = sel.slice(1);
      return this.findAll((n) => n.id === id)[0] || null;
    }}
    return null;
  }}
  findAll(pred, acc = []) {{
    if (pred(this)) acc.push(this);
    for (const c of this.children) c?.findAll?.(pred, acc);
    return acc;
  }}
  allText() {{
    return [this.textContent, ...this.children.map((c) => c.allText?.() || "")].join(" ").trim();
  }}
}}

globalThis.HTMLElement = MiniEl;
globalThis.CSS = {{ escape: (s) => s, supports: () => false }};
globalThis.CustomEvent = class CustomEvent {{
  constructor(type, init = {{}}) {{
    this.type = type;
    this.bubbles = Boolean(init.bubbles);
    this.detail = init.detail;
  }}
}};
globalThis.window = {{
  location: {{ origin: "https://schedule.example.test", hostname: "schedule.example.test" }},
  innerWidth: 1280,
  addEventListener() {{}},
  removeEventListener() {{}},
  matchMedia: () => ({{ matches: false }}),
}};
globalThis.document = {{
  createElement: (tag) => new MiniEl(tag),
  createElementNS: (_ns, tag) => new MiniEl(tag),
  createDocumentFragment: () => new MiniEl("#fragment"),
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener() {{}},
  removeEventListener() {{}},
}};

const {{ TbSuiteMenuElement }} = await import({json.dumps(suite_uri)});

// 1. setSuite() followed by setUtilities() MUST preserve tiles AND render extra utility + Settings row
const menu = new TbSuiteMenuElement();
menu.connectedCallback();
menu.setSuite(
  {{
    wake_origin: "https://wake.example.test",
    is_admin: true,
    suite_apps: [
      {{ key: "schedule", name: "Schedule", url: "https://schedule.example.test/", current: true }},
      {{ key: "habits", name: "Habits", url: "https://habits.example.test/" }},
    ],
  }},
  {{ email: "alex@example.com", is_admin: true }},
);
menu.setUtilities([{{ id: "suite-export-btn", label: "Export JSON", icon: "download", onClick() {{}} }}]);

const tiles = menu.findAll((n) => n.className === "suite-tile");
assert.equal(tiles.length, 2, "Personal Suite tiles must survive setUtilities() after setSuite()");

// Wake Hub & Manage Allowlists live in Settings modal, not inside <tb-suite-menu>
const externalRows = menu.findAll((n) => n.tagName === "A" && n.className === "suite-row");
assert.equal(externalRows.length, 0, "Wake Hub and Manage Allowlists must not render in suite switcher");
assert.doesNotMatch(menu.allText(), /Wake Hub|Manage Allowlists/);
const emailEl = menu.findAll((n) => n.id === "suite-account-user")[0];
assert.equal(emailEl?.textContent, "alex@example.com");

const utilsSec = menu.findAll((n) => n.className.includes("suite-utils"))[0];
assert.ok(utilsSec, "Expected .suite-utils section");
const utilButtons = utilsSec.findAll((n) => n.tagName === "BUTTON");
assert.equal(utilButtons[0].id, "suite-settings-btn");
assert.match(utilButtons[0].allText(), /Settings/);
assert.equal(utilButtons[0].findAll((n) => n.tagName === "KBD")[0]?.textContent, ",");
assert.equal(utilButtons[1].id, "suite-export-btn");
assert.equal(utilButtons[2].id, "suite-shortcuts-btn");

// Leading icons in .suite-row (Settings, extra utility, Keyboard Shortcuts, Sign Out) render at 16px (md)
const logoutBtn = menu.findAll((n) => n.id === "suite-logout-btn")[0];
assert.ok(logoutBtn, "Expected Sign Out row");
for (const btn of [...utilButtons, logoutBtn]) {{
  const svg = btn.findAll((n) => n.tagName === "SVG")[0];
  assert.ok(svg, `Expected leading SVG icon in ${{btn.id}}`);
  assert.equal(svg.getAttribute("width"), "16");
  assert.equal(svg.getAttribute("height"), "16");
  assert.match(svg.getAttribute("class") || "", /\\bui-icon-md\\b/);
}}

// Clicking Settings row dispatches bubbling tb-settings event
let settingsFired = false;
menu.addEventListener("tb-settings", (ev) => {{
  assert.equal(ev.bubbles, true);
  settingsFired = true;
}});
utilButtons[0].click();
assert.equal(settingsFired, true);

// 2. no-settings attribute omits built-in Settings row
const minimalMenu = new TbSuiteMenuElement();
minimalMenu.setAttribute("no-settings", "");
minimalMenu.connectedCallback();
minimalMenu.setSuite({{ suite_apps: [] }}, {{ email: "alex@example.com" }});
assert.equal(minimalMenu.findAll((n) => n.id === "suite-settings-btn").length, 0);
"""
    _run_node_module(script, "suite.js setUtilities and built-in Settings row test")


def test_settings_modal_and_push_section_end_to_end() -> None:
    settings_uri = (UI_STATIC_DIR / "settings.js").as_uri()
    push_uri = (UI_STATIC_DIR / "push.js").as_uri()
    script = f"""
import assert from "node:assert/strict";

class MockNode {{
  constructor(tag = "div") {{
    this.tagName = String(tag).toUpperCase();
    this.id = "";
    this.name = "";
    this.type = "";
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.readOnly = false;
    this.hidden = false;
    this.tabIndex = 0;
    if (this.tagName === "DIALOG") {{
      this.open = false;
      this.returnValue = "";
    }}
    this.className = "";
    this.textContent = "";
    this.href = "";
    this.placeholder = "";
    this.maxLength = -1;
    this.rows = 0;
    this.htmlFor = "";
    this.inputMode = "";
    this.dataset = {{}};
    this.children = [];
    this.parentNode = null;
    this.isConnected = true;
    this.attributes = new Map();
    this.listeners = new Map();
    this.styleProps = new Map();
    this.style = {{
      minBlockSize: "",
      setProperty: (k, v) => this.styleProps.set(k, String(v)),
      removeProperty: (k) => this.styleProps.delete(k),
    }};
    this.classList = {{
      add: (...cls) => {{
        const parts = new Set(this.className.split(/\\s+/).filter(Boolean));
        for (const c of cls) parts.add(c);
        this.className = Array.from(parts).join(" ");
      }},
      remove: (...cls) => {{
        const parts = new Set(this.className.split(/\\s+/).filter(Boolean));
        for (const c of cls) parts.delete(c);
        this.className = Array.from(parts).join(" ");
      }},
      toggle: (c, force) => {{
        const parts = new Set(this.className.split(/\\s+/).filter(Boolean));
        const next = force === undefined ? !parts.has(c) : Boolean(force);
        if (next) parts.add(c);
        else parts.delete(c);
        this.className = Array.from(parts).join(" ");
      }},
      contains: (c) => this.className.split(/\\s+/).includes(c),
    }};
  }}
  setAttribute(k, v) {{
    this.attributes.set(k, String(v));
    if (k === "id") this.id = String(v);
    if (k === "type") this.type = String(v);
  }}
  setAttributeNS(_ns, k, v) {{ this.attributes.set(k, String(v)); }}
  getAttribute(k) {{ return this.attributes.get(k) ?? null; }}
  hasAttribute(k) {{ return this.attributes.has(k); }}
  removeAttribute(k) {{ this.attributes.delete(k); }}
  append(...nodes) {{
    for (const n of nodes) {{
      if (!n || typeof n !== "object") continue;
      if (n.tagName === "#FRAGMENT") {{
        this.append(...n.children);
      }} else {{
        n.parentNode = this;
        this.children.push(n);
      }}
    }}
  }}
  replaceChildren(...nodes) {{
    for (const c of this.children) c.parentNode = null;
    this.children = [];
    this.append(...nodes);
  }}
  remove() {{
    if (!this.parentNode) return;
    this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
    this.parentNode = null;
    this.isConnected = false;
  }}
  get childElementCount() {{ return this.children.length; }}
  addEventListener(type, fn) {{
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }}
  removeEventListener(type, fn) {{
    const arr = this.listeners.get(type);
    if (!arr) return;
    const i = arr.indexOf(fn);
    if (i >= 0) arr.splice(i, 1);
  }}
  dispatchEvent(ev) {{
    if (!ev.target) ev.target = this;
    for (const fn of this.listeners.get(ev.type) || []) fn(ev);
    if (ev.bubbles && this.parentNode) this.parentNode.dispatchEvent(ev);
    return !ev.defaultPrevented;
  }}
  click() {{
    this.dispatchEvent({{ type: "click", bubbles: true, target: this, preventDefault() {{}} }});
  }}
  focus() {{
    globalThis.document.activeElement = this;
  }}
  scrollIntoView() {{}}
  getBoundingClientRect() {{ return {{ top: 0, left: 0, right: 600, bottom: 500, width: 600, height: 500 }}; }}
  getAnimations() {{ return []; }}
  contains(node) {{
    if (node === this) return true;
    return this.children.some((c) => c.contains?.(node));
  }}
  matches(sel) {{
    if (sel === "dialog:modal") return this.tagName === "DIALOG" && this.open;
    if (sel === "dialog#tb-settings-dialog, dialog" || sel === "dialog") return this.tagName === "DIALOG";
    if (sel === "tb-settings-modal") return this.tagName === "TB-SETTINGS-MODAL";
    if (sel.startsWith("#")) return this.id === sel.slice(1);
    if (sel.startsWith(".")) return this.classList.contains(sel.slice(1));
    return this.tagName.toLowerCase() === sel.toLowerCase();
  }}
  findAll(pred, acc = []) {{
    if (pred(this)) acc.push(this);
    for (const c of this.children) c?.findAll?.(pred, acc);
    return acc;
  }}
  querySelector(sel) {{
    if (sel.includes(",")) {{
      for (const part of sel.split(",")) {{
        const hit = this.querySelector(part.trim());
        if (hit) return hit;
      }}
      return null;
    }}
    if (sel === ".btn-content > span:last-child") {{
      const bc = this.findAll((n) => n.classList.contains("btn-content"))[0];
      if (!bc) return null;
      const spans = bc.children.filter((c) => c.tagName === "SPAN");
      return spans.at(-1) || null;
    }}
    if (sel.startsWith("[")) {{
      const m = sel.match(/^\\[([^=\\]]+)(?:=["']?([^"'\\]]+)["']?)?\\]$/);
      if (m) {{
        const [, attr, val] = m;
        return this.findAll((n) => {{
          if (attr.startsWith("data-")) {{
            const camel = attr.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
            const got = n.dataset[camel] ?? n.getAttribute(attr);
            return val === undefined ? got != null : String(got) === val;
          }}
          const got = n.getAttribute(attr);
          return val === undefined ? got != null : got === val;
        }})[0] || null;
      }}
    }}
    if (sel.startsWith("#")) return this.findAll((n) => n.id === sel.slice(1))[0] || null;
    if (sel.startsWith(".")) return this.findAll((n) => n.classList.contains(sel.slice(1)))[0] || null;
    return this.findAll((n) => n.matches(sel))[0] || null;
  }}
  querySelectorAll(sel) {{
    if (sel.includes(",")) {{
      const out = [];
      for (const part of sel.split(",")) {{
        for (const el of this.querySelectorAll(part.trim())) {{
          if (!out.includes(el)) out.push(el);
        }}
      }}
      return out;
    }}
    return this.findAll((n) => n.matches(sel));
  }}
}}

const docListeners = new Map();
const docBody = new MockNode("body");
const docElement = new MockNode("html");
docElement.append(docBody);
const cookies = [];

const customElRegistry = new Map();
globalThis.HTMLElement = MockNode;
globalThis.Element = MockNode;
class MockDialogElement extends MockNode {{
  constructor() {{
    super("dialog");
    this.open = false;
    this.returnValue = "";
  }}
  showModal() {{ this.open = true; }}
  close(val = "") {{
    this.open = false;
    this.returnValue = val;
    this.dispatchEvent({{ type: "close", target: this }});
  }}
}}
globalThis.HTMLDialogElement = MockDialogElement;
Object.defineProperty(globalThis.HTMLDialogElement.prototype, "closedBy", {{ value: "any" }});
globalThis.customElements = {{
  define(name, cls) {{ customElRegistry.set(name, cls); }},
  get(name) {{ return customElRegistry.get(name); }},
}};
globalThis.CustomEvent = class CustomEvent {{
  constructor(type, init = {{}}) {{
    this.type = type;
    this.bubbles = Boolean(init.bubbles);
    this.cancelable = Boolean(init.cancelable);
    this.detail = init.detail;
    this.defaultPrevented = false;
  }}
  preventDefault() {{ this.defaultPrevented = true; }}
}};

const printed = [];
globalThis.window = {{
  location: {{ protocol: "https:", origin: "https://spending.example.test", hostname: "spending.example.test", hash: "" }},
  innerWidth: 1280,
  innerHeight: 800,
  addEventListener() {{}},
  removeEventListener() {{}},
  matchMedia: () => ({{ matches: false }}),
  setTimeout,
  clearTimeout,
  print: () => printed.push(true),
  crypto: globalThis.crypto,
  atob: globalThis.atob,
}};
globalThis.performance = {{ now: () => Date.now() }};
globalThis.document = {{
  documentElement: docElement,
  body: docBody,
  activeElement: null,
  set cookie(val) {{ cookies.push(val); }},
  get cookie() {{ return cookies.at(-1) || ""; }},
  createElement(tag) {{
    const lower = String(tag).toLowerCase();
    if (lower === "dialog") return new MockDialogElement();
    const cls = customElRegistry.get(lower);
    if (cls) {{
      const inst = new cls();
      inst.tagName = String(tag).toUpperCase();
      return inst;
    }}
    return new MockNode(tag);
  }},
  createElementNS: (_ns, tag) => new MockNode(tag),
  createDocumentFragment: () => new MockNode("#fragment"),
  getElementById: (id) => docBody.findAll((n) => n.id === id)[0] || null,
  querySelector: (sel) => docBody.querySelector(sel),
  querySelectorAll: (sel) => docBody.querySelectorAll(sel),
  addEventListener(type, fn) {{
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  }},
  removeEventListener(type, fn) {{
    const arr = docListeners.get(type);
    if (!arr) return;
    const i = arr.indexOf(fn);
    if (i >= 0) arr.splice(i, 1);
  }},
  dispatchEvent(ev) {{
    for (const fn of docListeners.get(ev.type) || []) fn(ev);
    return !ev.defaultPrevented;
  }},
}};
docBody.parentNode = globalThis.document;

const apiCalls = [];
const mockSettingsPayload = {{
  suite_prefs: {{
    timezone_mode: "auto",
    timezone: "",
    units: "us",
    default_currency: "USD",
    home_city: "Seattle",
    home_area: "Ballard",
    ai_tier: "balanced",
    suite_ai_notes: "Keep answers crisp",
    reminder_morning_time: "08:30",
    reminder_evening_time: "20:30",
    quiet_hours_start: "22:00",
    quiet_hours_end: "07:00",
    finance_defaults: {{
      filing_status: "mfj",
      marginal_tax_rate_pct: 32,
      ltcg_rate_pct: 15,
      stcg_rate_pct: 32,
      synced_from: "tax",
      synced_at: "2026-12-01T00:00:00Z",
    }},
    version: 2,
    updated_at: "2026-12-20T00:00:00Z",
  }},
  show_finance_defaults: true,
  app: {{
    key: "spending",
    name: "Spending Tracker",
    schema: [
      {{ key: "llc_label", label: "Business label", type: "text", placeholder: "LLC", max_length: 40 }},
      {{ key: "opaque_threshold_usd", label: "Flag threshold", type: "number", min: 0, max: 5000 }},
      {{ key: "cadence", label: "Review cadence", type: "select", options: [{{ value: "weekly", label: "Weekly" }}, {{ value: "monthly", label: "Monthly" }}] }},
      {{ key: "auto_triage", label: "Auto triage", type: "switch" }},
      {{ key: "digest_time", label: "Digest time", type: "time" }},
      {{ key: "memo", label: "Internal memo", type: "textarea", placeholder: "Short note" }},
    ],
    values: {{
      llc_label: "Studio LLC",
      opaque_threshold_usd: 250,
      cadence: "weekly",
      auto_triage: true,
      digest_time: "09:00",
      memo: "Check receipts",
    }},
    ai_notes: {{
      supported: true,
      label: "Life & planning notes",
      placeholder: "Context for this advisor",
      value: "Prefer index funds",
      max_length: 4000,
    }},
    deep_links: [
      {{ label: "Rules & Categories", description: "Manage categories and rules", tab: "rules" }},
    ],
    custom_hooks: [{{ filename: "custom_bank_parser.py", status: "ok", error: "" }}],
  }},
  push: {{
    supported: true,
    configured: true,
    vapid_public_key: "BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFgDzkrxZJjSgSnfckjBJuBkr3qBUYIHBQFLXYp5Nksh8U",
    effective_timezone: "America/Los_Angeles",
    subscriptions_count: 1,
    devices: [{{ sub_id: "sub_abc", device_label: "Linux Browser" }}],
    preferences: {{
      enabled: true,
      skip_if_done: true,
      slots: [
        {{ id: "evening", label: "Daily Check-In", description: "Evening prompt", enabled: true, time: "20:45", supports_skip_if_done: true }},
      ],
    }},
    slots: [
      {{ id: "evening", label: "Daily Check-In", description: "Evening prompt", default_enabled: false, default_time: "20:30", supports_skip_if_done: true }},
    ],
  }},
  bridges: {{
    provides: [{{ name: "spending_context", active: true }}],
    consumes: [
      {{ from_app: "portfolio", name: "portfolio_context", configured: true, status: "ok", last_synced_at: "2026-12-20", refresh_url: "/api/portfolio-context?refresh=1", refresh_method: "GET" }},
      {{ from_app: "tax", name: "tax_sync", configured: true, status: "ok", refresh_url: "/api/bridges/sync", refresh_method: "POST", refresh_body: {{ tax_year: 2026, source: "spending" }} }},
    ],
  }},
  usage: {{
    supported: true,
    month: "2026-12",
    me: {{ total_tokens: 50000, cost_usd: 1.25, token_limit: 200000, usd_limit: 5.0 }},
    app: {{
      total_tokens: 120000,
      cost_usd: 3.1,
      token_limit: 500000,
      usd_limit: 15.0,
      by_user: [{{ email: "admin@example.com", total_tokens: 120000, cost_usd: 3.1, calls: 14 }}],
    }},
    csv_url: "/api/usage?format=csv",
  }},
  data_actions: {{
    exports: [{{ label: "Export JSON", url: "/api/export?format=json", format: "json" }}],
    print: true,
    sample: {{ active: false, seed_url: "/api/demo/seed", clear_url: "/api/data/clear", clear_body: {{ scope: "sample" }} }},
    reset: {{ url: "/api/data/clear", body: {{ scope: "all" }}, label: "Reset All Data" }},
  }},
  admin: {{
    wake_origin: "https://wake.example.test",
    wake_admin_url: "https://wake.example.test/admin",
    wake_feedback_url: "https://wake.example.test/feedback",
    custom_prompt: {{ exists: true, content: "Be concise.", editable: true }},
    custom_hooks: [{{ filename: "custom_bank_parser.py", status: "ok", error: "" }}],
    cli_hints: [{{ label: "Test hooks", command: "./setup.sh customize test-hooks spending" }}],
  }},
}};

async function mockApiFetch(url, opts = {{}}) {{
  apiCalls.push({{ url, method: opts.method || "GET", body: opts.body ? JSON.parse(opts.body) : null }});
  if (url === "/api/suite/settings" && (opts.method || "GET") === "GET") {{
    return mockSettingsPayload;
  }}
  if (url === "/api/suite/app-settings" && opts.method === "PATCH") {{
    const body = JSON.parse(opts.body);
    return {{ ok: true, values: body.values, ai_notes: body.ai_notes }};
  }}
  if (url === "/api/suite/settings" && opts.method === "PATCH") {{
    const body = JSON.parse(opts.body);
    return {{ ok: true, suite_prefs: {{ ...mockSettingsPayload.suite_prefs, ...body }} }};
  }}
  if (url === "/api/push/preferences" && opts.method === "PUT") {{
    return {{ ok: true, synced_count: 1 }};
  }}
  if (url === "/api/push/settings") {{
    return mockSettingsPayload.push;
  }}
  if (url.startsWith("/api/usage?month=")) {{
    return {{
      month: "2026-11",
      app: {{
        total_tokens: 9000,
        cost_usd: 0.42,
        token_limit: 500000,
        usd_limit: 15.0,
        by_user: [{{ email: "member@example.com", total_tokens: 9000, cost_usd: 0.42, calls: 3 }}],
      }},
    }};
  }}
  if (url === "/api/suite/admin/custom-prompt" && opts.method === "PUT") {{
    return {{ ok: true, exists: true }};
  }}
  if (url === "/api/portfolio-context?refresh=1" || url === "/api/bridges/sync") {{
    return {{ ok: true }};
  }}
  if (url === "/api/data/clear") {{
    return {{ ok: true }};
  }}
  return {{ ok: true }};
}}

const {{ initSettingsModal, openSettingsModal }} = await import({json.dumps(settings_uri)});
const pushMod = await import({json.dumps(push_uri)});
assert.equal(typeof pushMod.detectDeviceLabel(), "string");

const deepLinksReceived = [];
const savedEvents = [];
globalThis.document.addEventListener("tb-settings-saved", (e) => savedEvents.push(e.detail));

// 1. Auto-creates <tb-settings-modal id="settings-modal"> when missing from HTML
const ctrl = initSettingsModal({{
  apiFetch: mockApiFetch,
  onDeepLink: (d) => deepLinksReceived.push(d),
}});
assert.equal(ctrl.element.id, "settings-modal");
assert.equal(ctrl.dialog.id, "tb-settings-dialog");
assert.equal(ctrl.dialog.getAttribute("closedby"), "any");

// 2. Global tb-settings event opens dialog and loads all 4 tabs
globalThis.document.dispatchEvent(new CustomEvent("tb-settings", {{ bubbles: true }}));
await new Promise((r) => setTimeout(r, 25));
assert.equal(ctrl.dialog.open, true);
assert.equal(ctrl.element.querySelector("#tb-settings-tab-admin").hidden, false);

// 2b. Custom Hooks renders inside This App (#tb-settings-panel-app), NOT inside Admin (#tb-settings-panel-admin)
const appPanel = ctrl.element.querySelector("#tb-settings-panel-app");
const adminPanel = ctrl.element.querySelector("#tb-settings-panel-admin");
assert.ok(appPanel, "Expected #tb-settings-panel-app");
assert.ok(adminPanel, "Expected #tb-settings-panel-admin");
assert.ok(
  appPanel.findAll((n) => n.tagName === "H3" && n.textContent === "Custom Hooks").length === 1,
  "Expected Custom Hooks heading inside #tb-settings-panel-app",
);
assert.equal(appPanel.querySelector(".tb-settings-hook-name")?.textContent, "custom_bank_parser.py");
assert.equal(
  adminPanel.findAll((n) => n.tagName === "H3" && n.textContent === "Custom Hooks").length,
  0,
  "Custom Hooks must NOT render inside #tb-settings-panel-admin",
);
assert.equal(adminPanel.querySelector(".tb-settings-hook-name"), null);

// 3. Every form & text/number/time/month/textarea input has mandatory autofill-suppression attrs
const forms = ctrl.element.findAll((n) => n.tagName === "FORM");
assert.ok(forms.length >= 4, "Expected app, push, suite, and admin forms");
for (const f of forms) {{
  assert.equal(f.getAttribute("autocomplete"), "off", `Form missing autocomplete=off`);
}}
const textInputs = ctrl.element.findAll(
  (n) =>
    (n.tagName === "TEXTAREA") ||
    (n.tagName === "INPUT" && !["checkbox", "radio", "file", "hidden"].includes(n.type)),
);
assert.ok(textInputs.length >= 10, `Expected >=10 inputs/textareas, got ${{textInputs.length}}`);
for (const inp of textInputs) {{
  for (const attr of ["autocomplete", "data-1p-ignore", "data-lpignore", "data-bwignore", "data-form-type"]) {{
    assert.ok(inp.getAttribute(attr), `Input ${{inp.id || inp.name}} missing ${{attr}}`);
  }}
}}

// 4. Save App Settings sends PATCH /api/suite/app-settings
const saveBtn = ctrl.element.querySelector('[data-settings-save="true"]');
saveBtn.click();
await new Promise((r) => setTimeout(r, 20));
const appPatch = apiCalls.find((c) => c.url === "/api/suite/app-settings" && c.method === "PATCH");
assert.ok(appPatch, "Expected PATCH /api/suite/app-settings");
assert.equal(appPatch.body.values.llc_label, "Studio LLC");
assert.equal(appPatch.body.values.opaque_threshold_usd, 250);
assert.equal(appPatch.body.values.auto_triage, true);
assert.equal(appPatch.body.ai_notes, "Prefer index funds");
assert.equal(savedEvents.at(-1)?.scope, "app");

// 5. Push schedule reads preferences.slots array (20:45) and submits PUT /api/push/preferences
const pushForm = ctrl.element.querySelector('[data-tb-push-form="true"]');
const eveningTimeInput = ctrl.element.querySelector("#tb-push-slot-evening-time");
assert.equal(eveningTimeInput?.value, "20:45", "normalizePushSlots must read array-shaped preferences.slots");
pushForm.dispatchEvent({{ type: "submit", preventDefault() {{}} }});
await new Promise((r) => setTimeout(r, 20));
const pushPut = apiCalls.find((c) => c.url === "/api/push/preferences" && c.method === "PUT");
assert.ok(pushPut, "Expected PUT /api/push/preferences");
assert.equal(pushPut.body.slots.evening.enabled, true);
assert.equal(pushPut.body.evening_time, "20:45");
assert.equal(pushPut.body.skip_if_done, true);

// 6. Deep link closes modal and fires callback
const dlBtn = ctrl.element.querySelector(".tb-settings-deeplink");
dlBtn.click();
assert.equal(ctrl.dialog.open, false);
assert.equal(deepLinksReceived.length, 1);
assert.equal(deepLinksReceived[0].tab, "rules");

// 7. Global comma shortcut opens modal (and is blocked when typing in an input)
globalThis.document.dispatchEvent({{
  type: "keydown",
  key: ",",
  ctrlKey: false,
  metaKey: false,
  altKey: false,
  target: {{ tagName: "INPUT" }},
  preventDefault() {{}},
}});
assert.equal(ctrl.dialog.open, false, "Comma inside INPUT must not open settings");

globalThis.document.dispatchEvent({{
  type: "keydown",
  key: ",",
  ctrlKey: false,
  metaKey: false,
  altKey: false,
  target: {{ tagName: "BODY" }},
  preventDefault() {{}},
}});
await new Promise((r) => setTimeout(r, 25));
assert.equal(ctrl.dialog.open, true, "Comma outside inputs must open settings");

// 8. Suite tab: switch TZ to Pin, click Use current browser TZ, verify finance defaults rendered, save
ctrl.setTab("suite");
const finSec = ctrl.element.querySelector('[data-tb-finance-defaults="true"]');
assert.ok(finSec, "Expected Shared Tax Assumptions when show_finance_defaults is true");
const pinBtn = ctrl.element.findAll((n) => n.dataset?.segValue === "pinned")[0];
pinBtn.click();
const tzInput = ctrl.element.querySelector("#tb-suite-timezone");
tzInput.value = "America/Denver";
const pushSettingsCallsBefore = apiCalls.filter((c) => c.url === "/api/push/settings").length;
saveBtn.click();
await new Promise((r) => setTimeout(r, 25));
const suitePatch = apiCalls.find((c) => c.url === "/api/suite/settings" && c.method === "PATCH");
assert.ok(suitePatch, "Expected PATCH /api/suite/settings");
assert.equal(suitePatch.body.timezone_mode, "pinned");
assert.equal(suitePatch.body.timezone, "America/Denver");
assert.equal(suitePatch.body.finance_defaults.filing_status, "mfj");
assert.equal(suitePatch.body.finance_defaults.ltcg_rate_pct, 15);
assert.match(cookies.at(-1), /^toolbox_tz=America\\/Denver;/);
assert.equal(savedEvents.at(-1)?.scope, "suite");
assert.ok(
  apiCalls.filter((c) => c.url === "/api/push/settings").length > pushSettingsCallsBefore,
  "Saving Suite defaults must trigger push section refresh",
);

// 9. Data & AI tab: quota bar, GET + POST bridge refresh (with refresh_body), print, and Reset
ctrl.setTab("data");
const quotaBar = ctrl.element.querySelector(".tb-quota-bar");
assert.ok(quotaBar);
const bridgeBtn = ctrl.element.querySelector('[data-tb-bridge-refresh="portfolio_context"]');
bridgeBtn.click();
await new Promise((r) => setTimeout(r, 25));
assert.ok(apiCalls.some((c) => c.url === "/api/portfolio-context?refresh=1"));

const postBridgeBtn = ctrl.element.querySelector('[data-tb-bridge-refresh="tax_sync"]');
postBridgeBtn.click();
await new Promise((r) => setTimeout(r, 25));
const postBridgeCall = apiCalls.find((c) => c.url === "/api/bridges/sync" && c.method === "POST");
assert.ok(postBridgeCall, "Expected POST /api/bridges/sync with refresh_body");
assert.deepEqual(postBridgeCall.body, {{ tax_year: 2026, source: "spending" }});

const resetBtn = ctrl.element.querySelector('[data-tb-settings-reset="true"]');
resetBtn.click();
const confirmDlg = globalThis.document.getElementById("tb-confirm-dialog");
assert.ok(confirmDlg && confirmDlg.open, "Reset must open shared #tb-confirm-dialog");
confirmDlg.close("confirm");
await new Promise((r) => setTimeout(r, 25));
const resetCall = apiCalls.find((c) => c.url === "/api/data/clear");
assert.ok(resetCall);
assert.deepEqual(resetCall.body, {{ scope: "all" }});

// 10. Admin tab: month selector updates usage + CSV link, and custom prompt saves via PUT
ctrl.setTab("admin");
const monthInput = ctrl.element.querySelector("#tb-admin-usage-month");
monthInput.value = "2026-11";
monthInput.dispatchEvent({{ type: "change" }});
await new Promise((r) => setTimeout(r, 20));
assert.ok(apiCalls.some((c) => c.url === "/api/usage?month=2026-11"));
const csvLink = ctrl.element.querySelector('[data-tb-admin-usage-csv="true"]');
assert.equal(csvLink.href, "/api/usage?format=csv&month=2026-11");

const promptTa = ctrl.element.querySelector("#tb-admin-custom-prompt");
assert.match(promptTa.className, /\\btb-autogrow\\b/);
assert.match(promptTa.className, /\\btb-settings-prompt\\b/);
const suiteNotesTaCheck = ctrl.element.querySelector("#tb-suite-ai-notes");
assert.match(suiteNotesTaCheck.className, /\\btb-autogrow\\b/);
const appNotesTaCheck = ctrl.element.querySelector("#tb-app-ai-notes");
assert.match(appNotesTaCheck.className, /\\btb-autogrow\\b/);
promptTa.value = "Always show monthly totals.";
saveBtn.click();
await new Promise((r) => setTimeout(r, 20));
const promptPut = apiCalls.find((c) => c.url === "/api/suite/admin/custom-prompt" && c.method === "PUT");
assert.ok(promptPut);
assert.equal(promptPut.body.content, "Always show monthly totals.");
assert.equal(savedEvents.at(-1)?.scope, "prompt");

// 11. Legacy/fallback payload (admin.custom_hooks only, app.custom_hooks omitted) & hooks-only empty-state guard
const savedAppPayload = mockSettingsPayload.app;
const savedPushPayload = mockSettingsPayload.push;
mockSettingsPayload.app = {{
  key: "spending",
  name: "Spending Tracker",
  schema: [],
  values: {{}},
  ai_notes: {{ supported: false }},
  deep_links: [],
}};
mockSettingsPayload.push = {{ supported: false }};
await ctrl.refresh();
assert.ok(
  appPanel.findAll((n) => n.tagName === "H3" && n.textContent === "Custom Hooks").length === 1,
  "Custom Hooks should fall back to admin.custom_hooks inside #tb-settings-panel-app",
);
assert.equal(
  appPanel.querySelector(".empty-state"),
  null,
  "This App must not render empty-state when custom hooks are present",
);
assert.equal(
  adminPanel.findAll((n) => n.tagName === "H3" && n.textContent === "Custom Hooks").length,
  0,
  "Legacy admin.custom_hooks must still NOT render inside #tb-settings-panel-admin",
);
mockSettingsPayload.app = savedAppPayload;
mockSettingsPayload.push = savedPushPayload;

// 12. Non-admin hides Admin tab cleanly, omits Custom Hooks, and hides finance defaults when show_finance_defaults is false
mockSettingsPayload.admin = null;
delete mockSettingsPayload.app.custom_hooks;
mockSettingsPayload.show_finance_defaults = false;
await ctrl.refresh();
assert.equal(ctrl.element.querySelector("#tb-settings-tab-admin").hidden, true);
assert.equal(appPanel.findAll((n) => n.tagName === "H3" && n.textContent === "Custom Hooks").length, 0);
assert.equal(ctrl.element.querySelector('[data-tb-finance-defaults="true"]'), null);

// 13. Calling openSettingsModal({{ tab: "suite" }}) reuses existing modal without duplicates
openSettingsModal({{ tab: "suite" }});
assert.equal(docBody.querySelectorAll("tb-settings-modal").length, 1);

ctrl.destroy();

// 14. Declarative <tb-settings-modal id="settings-modal"> already present in HTML is reused
docBody.replaceChildren();
const preExisting = globalThis.document.createElement("tb-settings-modal");
preExisting.id = "settings-modal";
docBody.append(preExisting);
const ctrl2 = initSettingsModal({{ apiFetch: mockApiFetch }});
assert.equal(ctrl2.element, preExisting);
assert.equal(docBody.querySelectorAll("tb-settings-modal").length, 1);
ctrl2.destroy();

// 15. push.js syncPushSubscriptionOnLoad & disablePushOnThisDevice
let unsubCount = 0;
let deletedUrl = "";
Object.defineProperty(globalThis, "navigator", {{
  configurable: true,
  value: {{
    userAgent: "Mozilla/5.0 (Linux; Android 14)",
    serviceWorker: {{
      ready: Promise.resolve({{
        pushManager: {{
          async getSubscription() {{
            return {{
              endpoint: "https://push.example.test/sub-current",
              async unsubscribe() {{ unsubCount += 1; }},
            }};
          }},
          async subscribe() {{
            return {{
              endpoint: "https://push.example.test/sub-fresh",
              toJSON() {{
                return {{
                  endpoint: "https://push.example.test/sub-fresh",
                  keys: {{ p256dh: "k1", auth: "a1" }},
                }};
              }},
            }};
          }},
        }},
      }}),
    }},
  }},
}});
globalThis.window.PushManager = function PushManager() {{}};
globalThis.window.Notification = {{ permission: "default" }};
let expiredToastCalled = 0;
const syncRes = await pushMod.syncPushSubscriptionOnLoad({{
  apiFetch: async () => ({{
    configured: true,
    devices: [],
    pruned_expired: 1,
  }}),
  onExpiredToast: () => {{ expiredToastCalled += 1; }},
}});
assert.equal(syncRes.subscribedOnThisDevice, false);
assert.equal(expiredToastCalled, 1);

await pushMod.disablePushOnThisDevice({{
  apiFetch: async (url, opts) => {{
    if (opts?.method === "DELETE") deletedUrl = url;
    return {{ ok: true }};
  }},
  silent: true,
}});
assert.equal(unsubCount, 1);
assert.match(deletedUrl, /^\\/api\\/push\\/subscribe\\?endpoint=/);
"""
    _run_node_module(script, "settings.js and push.js end-to-end test")


def test_settings_css_and_ui_chassis_hygiene_audits() -> None:
    components_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    manifest = json.loads((UI_STATIC_DIR / "manifest.json").read_text(encoding="utf-8"))

    # Required CSS classes inside @layer toolbox.components
    for cls in (
        "dialog.tb-settings-dialog",
        ".tb-settings-section",
        ".tb-settings-row",
        ".tb-settings-deeplink",
        ".tb-quota-bar",
    ):
        assert cls in components_css, f"Missing {cls} in components.css"

    # Flat hairline card contract on .tb-settings-section
    sec_match = re.search(r"\.tb-settings-section\s*\{([^}]+)\}", components_css)
    assert sec_match is not None
    sec_body = sec_match.group(1)
    assert "border: 1px solid var(--border);" in sec_body
    assert "box-shadow: none;" in sec_body

    # Zero transition: width or transition: all in settings CSS (ignoring comments)
    components_no_comments = re.sub(r"/\*[\s\S]*?\*/", "", components_css)
    assert "transition: width" not in components_no_comments
    assert "transition: all" not in components_no_comments

    # Manifest includes bell icon, tb-settings-modal, and new JS modules
    assert "bell" in manifest["icons"]["allowed"]
    assert "sparkles" not in manifest["icons"]["allowed"]
    assert "tb-settings-modal" in manifest["custom_elements"]
    assert "tb-settings" in manifest["custom_elements"]["tb-suite-menu"]["events"]
    for mod in ("tz.js", "push.js", "settings.js"):
        assert mod in manifest["js_modules"]
    assert "formatModelLabel" in manifest["js_modules"]["advisor.js"]

    # Zero model codenames in settings.js & push.js
    for fname in ("settings.js", "push.js", "tz.js", "suite.js"):
        src = (UI_STATIC_DIR / fname).read_text(encoding="utf-8")
        assert not re.search(r"\b(?:gemini[- ]?4[- ]?)?neon\b|\b(?:gemini[- ]?)?helium\b", src, re.IGNORECASE), (
            f"Leaked model codename in {fname}"
        )

    # Shared UI chassis passes every UX/security/hygiene audit
    assert audit_js_autofill(UI_STATIC_DIR) == []
    assert audit_no_native_popups(UI_STATIC_DIR) == []
    assert audit_no_manual_theme_toggles(UI_STATIC_DIR) == []
    assert audit_chrome_glyphs(UI_STATIC_DIR) == []
    assert audit_ios_antizoom_css(UI_STATIC_DIR) == []


def test_fetch_bootstrap_exposes_top_level_suite_prefs() -> None:
    auth_js = UI_STATIC_DIR / "auth.js"
    script = f"""
import assert from "node:assert/strict";
import {{ fetchBootstrap }} from {json.dumps(auth_js.as_uri())};

const origFetch = globalThis.fetch;
try {{
  globalThis.fetch = async () => new Response(JSON.stringify({{
    authenticated: true,
    user: {{ email: "u@example.com", role: "member" }},
    suite: {{ suite_apps: [] }},
    suite_prefs: {{ timezone_mode: "pinned", timezone: "America/New_York", units: "metric" }},
    app: {{ key: "demo", name: "Demo" }},
    capabilities: {{}},
    ui_version: "abc123",
  }}), {{ status: 200, headers: {{ "Content-Type": "application/json" }} }});

  const ok = await fetchBootstrap();
  assert.equal(ok.authenticated, true);
  assert.deepEqual(ok.suite_prefs, {{ timezone_mode: "pinned", timezone: "America/New_York", units: "metric" }});
  assert.deepEqual(ok.raw?.suite_prefs, ok.suite_prefs);

  globalThis.fetch = async () => new Response(JSON.stringify({{ detail: "Unauthorized" }}), {{ status: 401 }});
  const unauth = await fetchBootstrap();
  assert.equal(unauth.authenticated, false);
  assert.equal(unauth.suite_prefs, null);
}} finally {{
  globalThis.fetch = origFetch;
}}
"""
    _run_node_module(script, "fetchBootstrap suite_prefs test")


def test_init_google_signin_ios_standalone_redirect_and_toggle() -> None:
    auth_js = UI_STATIC_DIR / "auth.js"
    script = f"""
import assert from "node:assert/strict";
import {{ initGoogleSignIn, isIosStandalonePwa }} from {json.dumps(auth_js.as_uri())};

function makeEl(tag = "div") {{
  const listeners = new Map();
  const el = {{
    tagName: tag.toUpperCase(),
    className: "",
    type: "",
    textContent: "",
    dataset: {{}},
    children: [],
    append(...nodes) {{ this.children.push(...nodes); }},
    replaceChildren(...nodes) {{ this.children = [...nodes]; }},
    addEventListener(type, fn) {{
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    }},
    click() {{
      for (const fn of listeners.get("click") || []) fn();
    }},
  }};
  return el;
}}

function setupEnv({{ ua, standalone, protocol }}) {{
  const storage = new Map();
  const initCalls = [];
  const renderCalls = [];
  const mqListeners = [];
  const mq = {{
    matches: false,
    addEventListener(_t, fn) {{ mqListeners.push(fn); }},
    removeEventListener() {{}},
  }};
  const nav = {{ userAgent: ua, platform: "iPhone", maxTouchPoints: 5, standalone }};
  Object.defineProperty(globalThis, "navigator", {{ value: nav, configurable: true }});
  globalThis.document = {{
    createElement: (tag) => makeEl(tag),
  }};
  globalThis.window = {{
    navigator: nav,
    location: {{ protocol, origin: `${{protocol}}//health.example.test` }},
    sessionStorage: {{
      getItem: (k) => (storage.has(k) ? storage.get(k) : null),
      setItem: (k, v) => storage.set(k, String(v)),
    }},
    matchMedia: (q) => (q.includes("standalone") ? {{ matches: standalone }} : mq),
    google: {{
      accounts: {{
        id: {{
          initialize: (cfg) => initCalls.push(cfg),
          renderButton: (target, opts) => renderCalls.push({{ target, opts }}),
        }},
      }},
    }},
  }};
  return {{ initCalls, renderCalls, storage }};
}}

// 1. Regular desktop browser -> popup mode, zero wrapper elements
const desk = setupEnv({{
  ua: "Mozilla/5.0 (X11; Linux x86_64) Chrome/130.0.0.0",
  standalone: false,
  protocol: "https:",
}});
assert.equal(isIosStandalonePwa(), false);
const deskSlot = makeEl("div");
initGoogleSignIn({{ slot: deskSlot, clientId: "cid-1", onCredential: () => {{}} }});
assert.equal(desk.initCalls.length, 1);
assert.equal(desk.initCalls[0].ux_mode, undefined);
assert.equal(typeof desk.initCalls[0].callback, "function");
assert.equal(desk.renderCalls[0].target, deskSlot);

// 2. iOS Safari regular tab -> popup mode (not standalone)
const safariTab = setupEnv({{
  ua: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1",
  standalone: false,
  protocol: "https:",
}});
assert.equal(isIosStandalonePwa(), false);
initGoogleSignIn({{ slot: makeEl("div"), clientId: "cid-2", onCredential: () => {{}} }});
assert.equal(safariTab.initCalls[0].ux_mode, undefined);

// 3. iOS Home Screen standalone PWA over HTTPS -> redirect mode + one-tap toggle to popup
const iosPwa = setupEnv({{
  ua: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148",
  standalone: true,
  protocol: "https:",
}});
assert.equal(isIosStandalonePwa(), true);
const pwaSlot = makeEl("div");
initGoogleSignIn({{ slot: pwaSlot, clientId: "cid-3", onCredential: () => {{}} }});
assert.equal(iosPwa.initCalls.length, 1);
assert.equal(iosPwa.initCalls[0].ux_mode, "redirect");
assert.equal(iosPwa.initCalls[0].login_uri, "https://health.example.test/api/auth/google/redirect");
const stack = pwaSlot.children[0];
assert.equal(stack.className, "tb-gsi-stack");
const toggleBtn = stack.children[1];
assert.equal(toggleBtn.dataset.tbGsiModeToggle, "redirect");

// Clicking toggle switches to popup mode and persists choice in sessionStorage
toggleBtn.click();
assert.equal(iosPwa.initCalls.length, 2);
assert.equal(iosPwa.initCalls[1].ux_mode, undefined);
assert.equal(typeof iosPwa.initCalls[1].callback, "function");
assert.equal(iosPwa.storage.get("tb_gsi_ux_mode"), "popup");
"""
    _run_node_module(script, "initGoogleSignIn iOS standalone redirect test")
