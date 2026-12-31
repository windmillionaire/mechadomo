"""Server & client SVG/URL sanitization regression tests for Learn."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from app.learn_ai import sanitize_svg

APP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_DIR.parents[1]


def test_learn_backend_sanitize_svg_strips_attack_vectors() -> None:
    vectors = (
        '<svg viewBox="0 0 100 100" onload="alert(1)"><rect x="0" y="0" width="10" height="10"/></svg>',
        '<svg viewBox="0 0 100 100"><animate onbegin="alert(1)" attributeName="x"/></svg>',
        '<svg viewBox="0 0 100 100"><use href="data:image/svg+xml,<svg onload=alert(1)/>"/></svg>',
        '<svg viewBox="0 0 100 100"><a href="javascript:alert(1)">x</a></svg>',
    )
    for raw in vectors:
        cleaned = sanitize_svg(raw)
        low = cleaned.lower()
        assert "onload" not in low
        assert "onbegin" not in low
        assert "<animate" not in low
        assert "javascript:" not in low
        assert "data:image/svg+xml" not in low
        assert "<a " not in low


def test_learn_render_safe_svg_strict_allowlist_in_node() -> None:
    if not shutil.which("node"):
        if os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}:
            pytest.fail("Node is required for Learn renderSafeSvg runtime tests under TOOLBOX_CI_STRICT=1")
        pytest.skip("Node is required for Learn renderSafeSvg runtime tests")

    dom_uri = (APP_DIR / "app" / "static" / "js" / "dom.js").as_uri()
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

const SVG_NS = "http://www.w3.org/2000/svg";
const XLINK_NS = "http://www.w3.org/1999/xlink";

function decodeXmlEntities(str) {{
  return str.replace(/&(#x[0-9a-fA-F]+|#[0-9]+|lt|gt|amp|quot|apos);/g, (_m, ent) => {{
    if (ent === "lt") return "<";
    if (ent === "gt") return ">";
    if (ent === "amp") return "&";
    if (ent === "quot") return '"';
    if (ent === "apos") return "'";
    if (ent.startsWith("#x") || ent.startsWith("#X")) {{
      return String.fromCodePoint(parseInt(ent.slice(2), 16));
    }}
    return String.fromCodePoint(parseInt(ent.slice(1), 10));
  }});
}}

function makeXmlNode(tagName, namespaceURI = null) {{
  const attrs = [];
  const childNodes = [];
  const colonIdx = tagName.indexOf(":");
  const localName = colonIdx >= 0 ? tagName.slice(colonIdx + 1) : tagName;
  const node = {{
    nodeType: 1,
    nodeName: tagName,
    tagName,
    localName,
    namespaceURI,
    attributes: attrs,
    childNodes,
    get children() {{
      return childNodes.filter((c) => c.nodeType === 1);
    }},
    setAttribute(name, value) {{
      const existing = attrs.find((a) => a.name === name);
      if (existing) {{
        existing.value = String(value);
      }} else {{
        const cIdx = name.indexOf(":");
        attrs.push({{
          name,
          localName: cIdx >= 0 ? name.slice(cIdx + 1) : name,
          namespaceURI: name.startsWith("xlink:") ? XLINK_NS : null,
          value: String(value),
        }});
      }}
    }},
    getAttribute(name) {{
      const found = attrs.find((a) => a.name === name);
      return found ? found.value : null;
    }},
    append(...nodes) {{
      for (const n of nodes) {{
        if (typeof n === "string") {{
          childNodes.push({{ nodeType: 3, nodeValue: n }});
        }} else if (n) {{
          childNodes.push(n);
        }}
      }}
    }},
    replaceChildren(...nodes) {{
      childNodes.length = 0;
      node.append(...nodes);
    }},
  }};
  return node;
}}

// Minimal XML parser modeling browser DOMParser("image/svg+xml")
class MiniXmlDOMParser {{
  parseFromString(src, _mime) {{
    const cleaned = String(src || "").replace(/<\\?[\\s\\S]*?\\?>/g, "").replace(/<!--[\\s\\S]*?-->/g, "");
    const stack = [];
    let root = null;
    let error = false;
    const tokenRe = /<\\/?[A-Za-z_][A-Za-z0-9_.:-]*(?:\\s+(?:[^>"']|"[^"]*"|'[^']*')*)?\\s*\\/?>|[^<]+/g;
    let match;
    let lastIndex = 0;

    while ((match = tokenRe.exec(cleaned)) !== null) {{
      if (match.index !== lastIndex) {{
        error = true;
        break;
      }}
      lastIndex = tokenRe.lastIndex;
      const tok = match[0];
      if (!tok.startsWith("<")) {{
        if (stack.length > 0) {{
          stack[stack.length - 1].el.childNodes.push({{
            nodeType: 3,
            nodeValue: decodeXmlEntities(tok),
          }});
        }} else if (tok.trim()) {{
          error = true;
          break;
        }}
        continue;
      }}
      if (tok.startsWith("</")) {{
        const closeName = tok.slice(2, -1).trim();
        if (!stack.length || stack[stack.length - 1].el.nodeName !== closeName) {{
          error = true;
          break;
        }}
        stack.pop();
        continue;
      }}
      const selfClosing = tok.endsWith("/>");
      const inner = tok.slice(1, selfClosing ? -2 : -1).trim();
      const nameMatch = inner.match(/^([A-Za-z_][A-Za-z0-9_.:-]*)/);
      if (!nameMatch) {{
        error = true;
        break;
      }}
      const tagName = nameMatch[1];
      const attrStr = inner.slice(tagName.length);
      const rawAttrs = [];
      const attrRe = /([A-Za-z_][A-Za-z0-9_.:-]*)\\s*=\\s*(?:"([^"]*)"|'([^']*)')/g;
      let am;
      while ((am = attrRe.exec(attrStr)) !== null) {{
        rawAttrs.push([am[1], decodeXmlEntities(am[2] ?? am[3] ?? "")]);
      }}

      const parentNs = stack.length ? {{ ...stack[stack.length - 1].nsMap }} : {{ "": null }};
      for (const [k, v] of rawAttrs) {{
        if (k === "xmlns") parentNs[""] = v;
        else if (k.startsWith("xmlns:")) parentNs[k.slice(6)] = v;
      }}
      const colonIdx = tagName.indexOf(":");
      const prefix = colonIdx >= 0 ? tagName.slice(0, colonIdx) : "";
      const ns = parentNs[prefix] ?? null;
      const el = makeXmlNode(tagName, ns);
      for (const [k, v] of rawAttrs) {{
        const cIdx = k.indexOf(":");
        const aPrefix = cIdx >= 0 ? k.slice(0, cIdx) : "";
        const aLocal = cIdx >= 0 ? k.slice(cIdx + 1) : k;
        const aNs = aPrefix && aPrefix !== "xmlns" ? (parentNs[aPrefix] ?? null) : null;
        el.attributes.push({{ name: k, localName: aLocal, namespaceURI: aNs, value: v }});
      }}
      if (stack.length > 0) {{
        stack[stack.length - 1].el.childNodes.push(el);
      }} else if (!root) {{
        root = el;
      }} else {{
        error = true;
        break;
      }}
      if (!selfClosing) {{
        stack.push({{ el, nsMap: parentNs }});
      }}
    }}

    if (error || stack.length !== 0 || !root || lastIndex !== cleaned.length) {{
      const errEl = makeXmlNode("parsererror", null);
      return {{
        documentElement: errEl,
        querySelector: (s) => (s === "parsererror" ? errEl : null),
        getElementsByTagName: (s) => (s === "parsererror" ? [errEl] : []),
      }};
    }}
    return {{
      documentElement: root,
      querySelector: () => null,
      getElementsByTagName: () => [],
    }};
  }}
}}

let createdSvgElements = 0;
globalThis.DOMParser = MiniXmlDOMParser;
globalThis.document = {{
  getElementById: () => null,
  createElement: (tag) => makeXmlNode(tag, null),
  createElementNS: (ns, tag) => {{
    assert.equal(ns, SVG_NS, "renderSafeSvg must build elements strictly in SVG namespace");
    createdSvgElements += 1;
    return makeXmlNode(tag, ns);
  }},
  createTextNode: (t) => ({{ nodeType: 3, nodeValue: String(t) }}),
  importNode: () => {{
    throw new Error("renderSafeSvg must NOT call document.importNode on untrusted parsed DOM!");
  }},
  querySelector: () => null,
  querySelectorAll: () => [],
  body: makeXmlNode("body", null),
  documentElement: makeXmlNode("html", null),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};
globalThis.window = {{
  location: {{ origin: "http://127.0.0.1:8190" }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};
globalThis.CSS = {{ supports: () => false }};

const {{ renderSafeSvg, safeExternalUrl, safeThumbnailUrl }} = await import({json.dumps(dom_uri)});

function walkElements(node, out = []) {{
  if (!node || node.nodeType !== 1) return out;
  out.push(node);
  for (const c of node.childNodes || []) walkElements(c, out);
  return out;
}}

function collectText(node) {{
  if (!node) return "";
  if (node.nodeType === 3) return node.nodeValue || "";
  return (node.childNodes || []).map(collectText).join("");
}}

// 1. Root <svg onload> & descendant onclick stripped
{{
  const host = makeXmlNode("div");
  const ok = renderSafeSvg(
    host,
    '<svg viewBox="0 0 100 100" onload="alert(1)"><rect x="0" y="0" width="50" height="50" onclick="alert(2)"/></svg>',
  );
  assert.equal(ok, true);
  assert.equal(host.children.length, 1);
  const root = host.children[0];
  assert.equal(root.tagName, "svg");
  assert.equal(root.namespaceURI, SVG_NS);
  assert.equal(root.getAttribute("viewBox"), "0 0 100 100");
  assert.equal(root.getAttribute("onload"), null);
  const rect = root.children[0];
  assert.equal(rect.tagName, "rect");
  assert.equal(rect.getAttribute("onclick"), null);
  assert.ok(createdSvgElements >= 2);
}}

// 2. <animate onbegin>, <set>, <style>, <script>, <foreignObject>, <image> stripped
{{
  const host = makeXmlNode("div");
  const ok = renderSafeSvg(
    host,
    '<svg viewBox="0 0 100 100">' +
      '<animate onbegin="alert(1)" attributeName="x"/>' +
      '<set attributeName="onmouseover" to="alert(1)"/>' +
      '<style>rect{{fill:url(https://evil.example/x)}}</style>' +
      '<script>alert(1)</script>' +
      '<foreignObject><div xmlns="http://www.w3.org/1999/xhtml">bad</div></foreignObject>' +
      '<image href="javascript:alert(1)"/>' +
      '<rect x="1" y="2" width="10" height="20"/>' +
    '</svg>',
  );
  assert.equal(ok, true);
  const tags = walkElements(host.children[0]).map((e) => e.tagName);
  assert.deepEqual(tags, ["svg", "rect"]);
}}

// 3. <use href="data:..."> and external xlink:href rejected; local #id fragment preserved
{{
  const host = makeXmlNode("div");
  const ok = renderSafeSvg(
    host,
    '<svg viewBox="0 0 100 100" xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">' +
      '<defs><circle id="dot_1" cx="5" cy="5" r="4"/></defs>' +
      '<use href="data:image/svg+xml,&lt;svg onload=alert(1)/&gt;"/>' +
      '<use xlink:href="https://evil.example/sprite.svg#x"/>' +
      '<use href="javascript:alert(1)"/>' +
      '<use href="#dot_1"/>' +
      '<use xlink:href="#dot_1"/>' +
    '</svg>',
  );
  assert.equal(ok, true);
  const uses = walkElements(host.children[0]).filter((e) => e.tagName === "use");
  assert.equal(uses.length, 5);
  assert.equal(uses[0].getAttribute("href"), null);
  assert.equal(uses[1].getAttribute("href"), null);
  assert.equal(uses[1].getAttribute("xlink:href"), null);
  assert.equal(uses[2].getAttribute("href"), null);
  assert.equal(uses[3].getAttribute("href"), "#dot_1");
  assert.equal(uses[4].getAttribute("href"), "#dot_1");
}}

// 4. <a href="javascript:alert(1)">x</a> completely removed (including text)
{{
  const host = makeXmlNode("div");
  const ok = renderSafeSvg(
    host,
    '<svg viewBox="0 0 100 100"><a href="javascript:alert(1)">click</a><text x="5" y="10">Safe</text></svg>',
  );
  assert.equal(ok, true);
  const tags = walkElements(host.children[0]).map((e) => e.tagName);
  assert.deepEqual(tags, ["svg", "text"]);
  assert.equal(collectText(host.children[0]), "Safe");
}}

// 5. style attributes and non-local url(...) values rejected; local url(#id) preserved
{{
  const host = makeXmlNode("div");
  const ok = renderSafeSvg(
    host,
    '<svg viewBox="0 0 100 100">' +
      '<rect style="fill:url(https://evil.example);width:expression(alert(1));color:javascript:alert(1)" ' +
        'fill="url(https://evil.example/g)" stroke="url(//evil.example/s)" clip-path="url(#clip_a)" marker-end="url(#arr)"/>' +
      '<path d="M0 0 L10 10" fill="url(#ok) url(https://evil.example/x)" stroke="url(#ok) url("/>' +
    '</svg>',
  );
  assert.equal(ok, true);
  const rect = host.children[0].children[0];
  assert.equal(rect.getAttribute("style"), null);
  assert.equal(rect.getAttribute("fill"), null);
  assert.equal(rect.getAttribute("stroke"), null);
  assert.equal(rect.getAttribute("clip-path"), "url(#clip_a)");
  assert.equal(rect.getAttribute("marker-end"), "url(#arr)");
  const path = host.children[0].children[1];
  assert.equal(path.getAttribute("fill"), null);
  assert.equal(path.getAttribute("stroke"), null);
}}

// 6. Non-SVG namespace injection dropped; DOCTYPE/ENTITY rejected
{{
  const host = makeXmlNode("div");
  const ok = renderSafeSvg(
    host,
    '<svg xmlns="http://www.w3.org/2000/svg"><g xmlns="http://www.w3.org/1999/xhtml" onclick="alert(1)">bad</g></svg>',
  );
  assert.equal(ok, true);
  assert.deepEqual(walkElements(host.children[0]).map((e) => e.tagName), ["svg"]);

  assert.equal(renderSafeSvg(host, '<!DOCTYPE svg [<!ENTITY x "boom">]><svg><text>&x;</text></svg>'), false);
  assert.equal(host.children.length, 0);
}}

// 7. Max depth (<= 24) and max nodes (<= 1500) limits enforced
{{
  const host = makeXmlNode("div");
  const nested24 = "<svg>" + "<g>".repeat(24) + "</g>".repeat(24) + "</svg>";
  assert.equal(renderSafeSvg(host, nested24), true);

  const nested25 = "<svg>" + "<g>".repeat(25) + "</g>".repeat(25) + "</svg>";
  assert.equal(renderSafeSvg(host, nested25), false);
  assert.equal(host.children.length, 0);

  const rects1499 = "<svg>" + '<rect x="0" y="0" width="1" height="1"/>'.repeat(1499) + "</svg>";
  assert.equal(renderSafeSvg(host, rects1499), true);
  assert.equal(walkElements(host.children[0]).length, 1500);

  const rects1500 = "<svg>" + '<rect x="0" y="0" width="1" height="1"/>'.repeat(1500) + "</svg>";
  assert.equal(renderSafeSvg(host, rects1500), false);
  assert.equal(host.children.length, 0);
}}

// 8. Valid rich Learn diagram SVG renders faithfully with canonical camelCase tags & attrs
{{
  const host = makeXmlNode("div");
  const diagram =
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 300" role="img" aria-label="Supply and Demand">' +
      '<title>Supply and Demand</title>' +
      '<desc>Equilibrium price diagram</desc>' +
      '<defs>' +
        '<linearGradient id="bgGrad" gradientUnits="userSpaceOnUse">' +
          '<stop offset="0%" stop-color="var(--accent)" stop-opacity="0.2"/>' +
          '<stop offset="100%" stop-color="var(--surface-2)" stop-opacity="0"/>' +
        '</linearGradient>' +
        '<clipPath id="plotClip"><rect x="40" y="20" width="560" height="240"/></clipPath>' +
        '<marker id="arrow" markerWidth="8" markerHeight="8" refX="4" refY="4" orient="auto">' +
          '<polygon points="0,0 8,4 0,8" fill="currentColor"/>' +
        '</marker>' +
      '</defs>' +
      '<g clip-path="url(#plotClip)">' +
        '<rect x="40" y="20" width="560" height="240" fill="url(#bgGrad)"/>' +
        '<line x1="60" y1="240" x2="560" y2="60" stroke="var(--accent)" stroke-width="2" marker-end="url(#arrow)"/>' +
        '<circle cx="310" cy="150" r="6" fill="var(--accent)"/>' +
        '<text x="320" y="145" font-size="13"><tspan font-weight="600">Equilibrium</tspan></text>' +
      '</g>' +
    '</svg>';
  assert.equal(renderSafeSvg(host, diagram), true);
  const els = walkElements(host.children[0]);
  const tagNames = els.map((e) => e.tagName);
  assert.ok(tagNames.includes("linearGradient"));
  assert.ok(tagNames.includes("clipPath"));
  assert.ok(tagNames.includes("marker"));
  assert.ok(tagNames.includes("tspan"));
  const marker = els.find((e) => e.tagName === "marker");
  assert.equal(marker.getAttribute("markerWidth"), "8");
  assert.equal(marker.getAttribute("refX"), "4");
  const textEl = els.find((e) => e.tagName === "text");
  assert.equal(collectText(textEl), "Equilibrium");
}}

// 9. safeExternalUrl rejects unsafe / protocol-relative / relative URLs
assert.equal(safeExternalUrl("javascript:alert(1)"), "");
assert.equal(safeExternalUrl("data:text/html,hi"), "");
assert.equal(safeExternalUrl("//evil.example/foo"), "");
assert.equal(safeExternalUrl("/relative/path"), "");
assert.equal(safeExternalUrl("https://en.wikipedia.org/wiki/SVG"), "https://en.wikipedia.org/wiki/SVG");

// 10. safeThumbnailUrl accepts http(s) and same-origin "/" paths, rejecting unsafe schemes & protocol-relative
assert.equal(safeThumbnailUrl("https://covers.openlibrary.org/b/id/1-M.jpg"), "https://covers.openlibrary.org/b/id/1-M.jpg");
assert.equal(safeThumbnailUrl("http://example.com/thumb.png"), "http://example.com/thumb.png");
assert.equal(safeThumbnailUrl("/api/lessons/lsn_1/media/med_1"), "/api/lessons/lsn_1/media/med_1");
assert.equal(safeThumbnailUrl("//evil.example/cover.png"), "");
assert.equal(safeThumbnailUrl("/\\\\evil.example/cover.png"), "");
assert.equal(safeThumbnailUrl("javascript:alert(1)"), "");
assert.equal(safeThumbnailUrl("data:image/png;base64,abc"), "");
assert.equal(safeThumbnailUrl("relative/without-slash.png"), "");
assert.equal(safeThumbnailUrl("/bad\\npath.png"), "");
"""

    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Learn renderSafeSvg runtime test failed:\n{res.stderr}\n{res.stdout}"
