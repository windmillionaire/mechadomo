"""Server & client URL sanitization defense-in-depth tests for Picks."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import make_settings
from fastapi.testclient import TestClient

from app.db import PicksDB
from app.main import create_app

APP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_DIR.parents[1]


def test_picks_server_rejects_and_strips_unsafe_urls(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, dev_bypass_email="admin@example.com")
    client = TestClient(create_app(settings=settings))

    for bad_url in ("javascript:alert(1)", "data:text/html,<script>alert(1)</script>"):
        r1 = client.post(
            "/api/library",
            json={"medium": "movie", "title": "Unsafe Cover", "cover_url": bad_url},
        )
        assert r1.status_code == 400
        r2 = client.post(
            "/api/library",
            json={"medium": "movie", "title": "Unsafe Trailer", "trailer_url": bad_url},
        )
        assert r2.status_code == 400

    csv_text = (
        "Name,Director,Release Year,Trailer,Watched\n"
        "Data Trailer Film,Director,2024,data:text/html,<svg onload=alert(1)>,false\n"
    )
    imp = client.post("/api/library/import-csv", json={"medium": "movie", "csv_text": csv_text})
    assert imp.status_code == 200
    items = client.get("/api/library?medium=movie").json()["items"]
    imported = next(i for i in items if i["title"] == "Data Trailer Film")
    assert imported["trailer_url"] == ""

    db = PicksDB(settings.db_path)
    db.update_item_sync_state(
        "admin@example.com",
        imported["id"],
        status="synced",
        external_id="sync_1",
        external_url="data:text/html,evil",
    )
    refetched = db.get_item("admin@example.com", imported["id"])
    assert refetched is not None
    assert refetched["external_url"] == ""


def test_picks_client_url_sanitization_in_node() -> None:
    if not shutil.which("node"):
        if os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}:
            pytest.fail("Node is required for Picks client sanitization tests under TOOLBOX_CI_STRICT=1")
        pytest.skip("Node is required for Picks client sanitization tests")

    explore_uri = (APP_DIR / "app" / "static" / "js" / "views" / "explore.js").as_uri()
    library_uri = (APP_DIR / "app" / "static" / "js" / "views" / "library.js").as_uri()
    state_uri = (APP_DIR / "app" / "static" / "js" / "state.js").as_uri()
    ui_entry_uri = (
        REPO_ROOT / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "ui.js"
    ).as_uri()
    loader_src = (
        "export async function resolve(specifier, context, nextResolve) {"
        f'  if (specifier === "toolbox-ui") return {{ shortCircuit: true, url: {json.dumps(ui_entry_uri)} }};'
        "  return nextResolve(specifier, context);"
        "}"
    )
    loader_url = "data:text/javascript," + loader_src.replace("%", "%25").replace("#", "%23")

    script = f"""
import assert from "node:assert/strict";
import {{ register }} from "node:module";

register({json.dumps(loader_url)});

function makeEl(tag = "div", id = "") {{
  const attrs = new Map();
  const el = {{
    id,
    tagName: tag.toUpperCase(),
    className: "",
    textContent: "",
    src: "",
    href: "",
    alt: "",
    loading: "",
    target: "",
    rel: "",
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
    addEventListener() {{}},
    removeEventListener() {{}},
    findAllByTag(t) {{
      const out = [];
      const target = t.toUpperCase();
      const walk = (n) => {{
        if (!n || typeof n !== "object") return;
        if (n.tagName === target) out.push(n);
        for (const c of n.children || []) walk(c);
      }};
      walk(el);
      return out;
    }},
    findByClass(cls) {{
      const out = [];
      const walk = (n) => {{
        if (!n || typeof n !== "object") return;
        if (String(n.className || "").split(/\\s+/).includes(cls)) out.push(n);
        for (const c of n.children || []) walk(c);
      }};
      walk(el);
      return out;
    }},
  }};
  return el;
}}

const byId = new Map();
for (const id of ["panel-shelf", "shelf-list", "panel-explore", "picks-grid"]) {{
  byId.set(id, makeEl("div", id));
}}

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
  location: {{ origin: "http://127.0.0.1:8200" }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
  requestAnimationFrame: (fn) => {{ fn(); return 1; }},
  cancelAnimationFrame: () => {{}},
  setTimeout: () => 1,
  clearTimeout: () => {{}},
}};
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.CSS = {{ supports: () => false }};

const {{ buildPickCard }} = await import({json.dumps(explore_uri)});
const {{ renderShelfList }} = await import({json.dumps(library_uri)});
const {{ state }} = await import({json.dumps(state_uri)});

// 1. explore.js blocks unsafe cover_url and trailer_url
const badCard = buildPickCard({{
  medium: "movie",
  title: "Injected Film",
  creator: "Someone",
  cover_url: "javascript:alert(1)",
  trailer_url: "data:text/html,<script>alert(2)</script>",
  genres: ["Drama"],
}});
assert.equal(badCard.findAllByTag("img").length, 0, "Unsafe cover_url must fall back to placeholder");
assert.equal(badCard.findByClass("pick-cover-placeholder").length, 1);
const badLinks = badCard.findAllByTag("a");
assert.equal(badLinks.length, 1, "Unsafe trailer_url must not render anchor (only safe Google link)");
assert.ok(badLinks[0].href.startsWith("https://www.google.com/search?q="));

const protoRelCard = buildPickCard({{
  medium: "movie",
  title: "Protocol Relative",
  cover_url: "//evil.example/poster.jpg",
  trailer_url: "vbscript:evil()",
}});
assert.equal(protoRelCard.findAllByTag("img").length, 0);
const protoRelLinks = protoRelCard.findAllByTag("a");
assert.equal(protoRelLinks.length, 1);
assert.ok(protoRelLinks[0].href.startsWith("https://www.google.com/search?q="));

// 2. explore.js preserves valid https cover_url and trailer_url alongside Google search link
const goodCard = buildPickCard({{
  medium: "movie",
  title: "Past Lives",
  creator: "Celine Song",
  cover_url: "https://image.tmdb.org/t/p/w342/poster.jpg",
  trailer_url: "https://www.youtube.com/watch?v=kA244xewjcI",
}});
const imgs = goodCard.findAllByTag("img");
assert.equal(imgs.length, 1);
assert.equal(imgs[0].src, "https://image.tmdb.org/t/p/w342/poster.jpg");
const links = goodCard.findAllByTag("a");
assert.equal(links.length, 2);
assert.equal(links[0].href, "https://www.youtube.com/watch?v=kA244xewjcI");
assert.ok(links[1].href.startsWith("https://www.google.com/search?q="));

// 3. library.js validates external_url before rendering Synced anchor
state.shelfStatus = "consumed";
state.shelfItems = [
  {{
    id: "item_bad_js",
    medium: "movie",
    title: "Evil Synced JS",
    status: "consumed",
    external_sync_status: "synced",
    external_url: "javascript:alert(1)",
  }},
  {{
    id: "item_bad_data",
    medium: "movie",
    title: "Evil Synced Data",
    status: "consumed",
    external_sync_status: "synced",
    external_url: "data:text/html,boom",
  }},
  {{
    id: "item_good",
    medium: "movie",
    title: "Safe Synced",
    status: "consumed",
    external_sync_status: "synced",
    external_url: "https://letterboxd.com/film/past-lives/",
  }},
];
renderShelfList();
const shelfList = byId.get("shelf-list");
const cards = shelfList.children;
assert.equal(cards.length, 3);
assert.equal(cards[0].findAllByTag("a").length, 0, "javascript: external_url must not render anchor");
assert.ok(cards[0].findAllByTag("span").some((s) => s.textContent === "Synced"));
assert.equal(cards[1].findAllByTag("a").length, 0, "data: external_url must not render anchor");
assert.ok(cards[1].findAllByTag("span").some((s) => s.textContent === "Synced"));
const goodLinks = cards[2].findAllByTag("a");
assert.equal(goodLinks.length, 1);
assert.equal(goodLinks[0].href, "https://letterboxd.com/film/past-lives/");
"""

    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Picks client sanitization test failed:\n{res.stderr}\n{res.stdout}"
