"""Tests for packages/toolbox-core/toolbox_core/ui ("The Makita Battery")."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from toolbox_core.testing import (
    audit_close_button_glyphs,
    audit_dark_mode_google_signin,
    audit_js_autofill,
    audit_no_native_popups,
)
from toolbox_core.ui import (
    UI_STATIC_DIR,
    create_lab_app,
    get_app_accent,
    get_ui_version_hash,
    manifest_response,
    mount_app_static,
    mount_toolbox_ui,
    sw_response,
    toolbox_ui_head_tags,
    ui_asset_url,
)

EXPECTED_STATIC_FILES = {
    "tokens.css",
    "base.css",
    "components.css",
    "advisor.css",
    "icons.svg",
    "icons.js",
    "motion.js",
    "suite.js",
    "tz.js",
    "push.js",
    "share.js",
    "memory.js",
    "settings.js",
    "dialog.js",
    "toast.js",
    "autofill.js",
    "advisor.js",
    "markdown.js",
    "url.js",
    "auth.js",
    "sample_banner.js",
    "offline_queue.js",
    "sw-runtime.js",
    "ui.js",
    "manifest.json",
}

EXPECTED_ICONS = {
    "robot",
    "close",
    "grid",
    "sidebar",
    "plus",
    "check",
    "copy",
    "retry",
    "trash",
    "edit",
    "upload",
    "download",
    "pin",
    "bookmark",
    "chevron-down",
    "chevron-right",
    "arrow-left",
    "arrow-right",
    "arrow-up",
    "arrow-down",
    "history",
    "external",
    "info",
    "alert",
    "keyboard",
    "logout",
    "more",
    "search",
    "filter",
    "undo",
    "settings",
    "bell",
    "share",
    "flask",
    "memory",
    "pause",
    "play",
    "archive",
    "ban",
}


def test_static_files_exist_and_version_hash_is_deterministic() -> None:
    actual = {p.name for p in UI_STATIC_DIR.iterdir() if p.is_file()}
    missing = EXPECTED_STATIC_FILES - actual
    assert not missing, f"Missing static chassis files: {sorted(missing)}"

    h1 = get_ui_version_hash()
    h2 = get_ui_version_hash()
    assert h1 == h2
    assert re.fullmatch(r"[0-9a-f]{12}", h1), f"Expected 12-char hex hash, got {h1!r}"
    assert ui_asset_url("tokens.css") == f"/_toolbox/ui/v/{h1}/tokens.css"
    assert ui_asset_url("/ui.js", prefix="/custom/ui/") == f"/custom/ui/v/{h1}/ui.js"


def test_version_hash_refreshes_when_static_file_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import toolbox_core.ui as ui_mod

    static_copy = tmp_path / "static"
    static_copy.mkdir()
    sample = static_copy / "tokens.css"
    sample.write_text("/* v1 */\n", encoding="utf-8")

    monkeypatch.setattr(ui_mod, "UI_STATIC_DIR", static_copy)
    monkeypatch.setattr(ui_mod, "_HASH_CACHE", None)

    h1 = ui_mod.get_ui_version_hash()
    sample.write_text("/* v2 changed content */\n", encoding="utf-8")
    os.utime(sample, ns=(sample.stat().st_atime_ns, sample.stat().st_mtime_ns + 10_000))
    h2 = ui_mod.get_ui_version_hash()
    assert h1 != h2


def test_toolbox_ui_head_tags_and_catalog_accents() -> None:
    ui_hash = get_ui_version_hash()
    tags = toolbox_ui_head_tags("picks", include_advisor=True)
    assert f'<meta name="toolbox-ui-base" content="/_toolbox/ui/v/{ui_hash}">' in tags
    assert f'href="/_toolbox/ui/v/{ui_hash}/tokens.css"' in tags
    assert f'href="/_toolbox/ui/v/{ui_hash}/base.css"' in tags
    assert f'href="/_toolbox/ui/v/{ui_hash}/components.css"' in tags
    assert f'href="/_toolbox/ui/v/{ui_hash}/advisor.css"' in tags
    assert "--accent-light: #7a4424;" in tags
    assert "--accent-dark: #e8a57d;" in tags
    assert "--accent-fg-light: #ffffff;" in tags
    assert "--accent-fg-dark: #291408;" in tags

    minimal_tags = toolbox_ui_head_tags(None, include_advisor=False)
    assert "advisor.css" not in minimal_tags
    assert "<style>" not in minimal_tags

    unknown_tags = toolbox_ui_head_tags("does-not-exist-app", include_advisor=False)
    assert "<style>" not in unknown_tags
    assert 'type="importmap"' not in tags
    assert 'type="importmap"' not in minimal_tags


def test_toolbox_ui_head_tags_optional_importmap() -> None:
    ui_hash = get_ui_version_hash()
    tags = toolbox_ui_head_tags("picks", include_advisor=True, include_importmap=True)
    expected = (
        '<script type="importmap">'
        f'{{"imports":{{"toolbox-ui":"/_toolbox/ui/v/{ui_hash}/ui.js",'
        f'"toolbox-ui/":"/_toolbox/ui/v/{ui_hash}/"}}}}'
        "</script>"
    )
    assert expected in tags

    custom_tags = toolbox_ui_head_tags(None, include_advisor=False, include_importmap=True, prefix="/custom/ui/")
    m = re.search(r'<script type="importmap">([^<]+)</script>', custom_tags)
    assert m is not None
    parsed = json.loads(m.group(1))
    assert parsed == {
        "imports": {
            "toolbox-ui": f"/custom/ui/v/{ui_hash}/ui.js",
            "toolbox-ui/": f"/custom/ui/v/{ui_hash}/",
        }
    }


def test_mount_app_static_versioned_immutable_etag_traversal_and_rotation(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    (static_dir / "icons").mkdir(parents=True)
    app_js = static_dir / "app.js"
    styles_css = static_dir / "styles.css"
    icon_svg = static_dir / "icons" / "logo.svg"
    app_js.write_text("console.log('v1');\n", encoding="utf-8")
    styles_css.write_text("body { color: inherit; }\n", encoding="utf-8")
    icon_svg.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>\n", encoding="utf-8")
    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("top-secret", encoding="utf-8")

    app = FastAPI()
    static_url = mount_app_static(app, static_dir)
    # Idempotent re-mount on the same app + prefix does not fail or duplicate routes
    static_url_again = mount_app_static(app, static_dir)

    url_js_1 = static_url("app.js")
    assert url_js_1 == static_url_again("/app.js")
    m = re.fullmatch(r"/static/v/([0-9a-f]{12})/app\.js", url_js_1)
    assert m is not None
    h1 = m.group(1)
    assert static_url("icons/logo.svg") == f"/static/v/{h1}/icons/logo.svg"

    client = TestClient(app)

    # Current versioned asset -> immutable caching + ETag + 304 + HEAD
    r_js = client.get(url_js_1)
    assert r_js.status_code == 200
    assert r_js.headers["content-type"].startswith("application/javascript")
    assert r_js.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert r_js.headers["x-content-type-options"] == "nosniff"
    etag = r_js.headers["etag"]
    assert etag.startswith('W/"')

    r_304 = client.get(url_js_1, headers={"If-None-Match": etag})
    assert r_304.status_code == 304

    r_head = client.head(url_js_1)
    assert r_head.status_code == 200
    assert r_head.content == b""
    assert r_head.headers["cache-control"] == "public, max-age=31536000, immutable"

    # Nested SVG asset
    r_svg = client.get(static_url("icons/logo.svg"))
    assert r_svg.status_code == 200
    assert r_svg.headers["content-type"].startswith("image/svg+xml")

    # Stale hash & unversioned fallback -> 200 OK with no-cache
    r_stale = client.get("/static/v/000000000000/styles.css")
    assert r_stale.status_code == 200
    assert r_stale.headers["cache-control"] == "no-cache"

    r_unversioned = client.get("/static/styles.css")
    assert r_unversioned.status_code == 200
    assert r_unversioned.headers["cache-control"] == "no-cache"

    # Traversal and missing file rejection
    assert client.get(f"/static/v/{h1}/..%2Fsecret.txt").status_code in {400, 404}
    assert client.get("/static/..%2Fsecret.txt").status_code in {400, 404}
    assert client.get(f"/static/v/{h1}/missing.js").status_code == 404

    # Content change automatically rotates static_url hash and degrades old hash to no-cache
    app_js.write_text("console.log('v2 updated');\n", encoding="utf-8")
    os.utime(app_js, ns=(app_js.stat().st_atime_ns, app_js.stat().st_mtime_ns + 10_000))
    url_js_2 = static_url("app.js")
    assert url_js_2 != url_js_1
    assert client.get(url_js_2).headers["cache-control"] == "public, max-age=31536000, immutable"
    assert client.get(url_js_1).headers["cache-control"] == "no-cache"


def test_mount_app_static_prefix_guards_and_unversioned_opt_out(tmp_path: Path) -> None:
    static_dir = tmp_path / "assets"
    static_dir.mkdir()
    (static_dir / "main.css").write_text("html {}\n", encoding="utf-8")

    app = FastAPI()
    with pytest.raises(ValueError, match="non-root"):
        mount_app_static(app, static_dir, prefix="/")
    with pytest.raises(ValueError, match="push"):
        mount_app_static(app, static_dir, prefix="/_toolbox/push")

    asset_url = mount_app_static(app, static_dir, prefix="/assets", mount_unversioned=False)
    client = TestClient(app)
    assert client.get(asset_url("main.css")).status_code == 200
    assert client.get("/assets/main.css").status_code == 404


def test_catalog_local_overlay_accent_supported(tmp_path: Path) -> None:
    (tmp_path / "catalog.json").write_text(
        json.dumps(
            {
                "apps": {
                    "base": {
                        "name": "Base App",
                        "accent": {"light": "#1e663b", "dark": "#6ed494"},
                        "ports": {"main": 8100},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "catalog.local.json").write_text(
        json.dumps(
            {
                "apps": {
                    "custom-tool": {
                        "name": "Custom Tool",
                        "accent": {"light": "#2b4d6f", "dark": "#8ac0f4"},
                        "ports": {"main": 8250},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    accent = get_app_accent("custom-tool", root_dir=tmp_path)
    assert accent is not None
    assert accent["light"] == "#2b4d6f"
    assert accent["dark"] == "#8ac0f4"
    assert accent["fg_light"] == "#ffffff"
    assert accent["fg_dark"] == "#111318"


def test_mount_toolbox_ui_headers_etag_traversal_and_push_safety() -> None:
    app = FastAPI()

    @app.get("/_toolbox/push/status")
    def push_status() -> dict[str, bool]:
        return {"push": True}

    ui_hash = mount_toolbox_ui(app)
    assert ui_hash == get_ui_version_hash()

    client = TestClient(app)

    # Current versioned asset -> immutable caching + MIME type + ETag + 304
    r_css = client.get(f"/_toolbox/ui/v/{ui_hash}/tokens.css")
    assert r_css.status_code == 200
    assert r_css.headers["content-type"].startswith("text/css")
    assert r_css.headers["cache-control"] == "public, max-age=31536000, immutable"
    etag = r_css.headers["etag"]
    assert etag.startswith('W/"')

    r_304 = client.get(f"/_toolbox/ui/v/{ui_hash}/tokens.css", headers={"If-None-Match": etag})
    assert r_304.status_code == 304

    # JS & SVG MIME types
    r_js = client.get(f"/_toolbox/ui/v/{ui_hash}/ui.js")
    assert r_js.status_code == 200
    assert r_js.headers["content-type"].startswith("application/javascript")

    r_svg = client.get(f"/_toolbox/ui/v/{ui_hash}/icons.svg")
    assert r_svg.status_code == 200
    assert r_svg.headers["content-type"].startswith("image/svg+xml")

    # Stale version hash -> still 200 OK with no-cache so live reloads don't break open tabs
    r_stale = client.get("/_toolbox/ui/v/000000000000/ui.js")
    assert r_stale.status_code == 200
    assert r_stale.headers["cache-control"] == "no-cache"

    # Unversioned convenience fallback -> no-cache
    r_fallback = client.get("/_toolbox/ui/components.css")
    assert r_fallback.status_code == 200
    assert r_fallback.headers["cache-control"] == "no-cache"

    # Manifest JSON enriched with live hash & asset map
    r_manifest = client.get("/_toolbox/ui/manifest.json")
    assert r_manifest.status_code == 200
    assert r_manifest.headers["content-type"].startswith("application/json")
    assert r_manifest.headers["cache-control"] == "no-cache"
    manifest = r_manifest.json()
    assert manifest["ui_version"] == ui_hash
    assert manifest["assets"]["tokens.css"] == f"/_toolbox/ui/v/{ui_hash}/tokens.css"
    assert "sparkles" not in manifest["icons"]["allowed"]
    assert "sparkles" in manifest["icons"]["forbidden"]

    # Path traversal rejection (encoded and direct)
    assert client.get(f"/_toolbox/ui/v/{ui_hash}/..%2F__init__.py").status_code in {400, 404}
    assert client.get("/_toolbox/ui/..%2F__init__.py").status_code in {400, 404}
    assert client.get(f"/_toolbox/ui/v/{ui_hash}/nonexistent.css").status_code == 404

    # Never collides with Cloudflare Worker /_toolbox/push/*
    r_push = client.get("/_toolbox/push/status")
    assert r_push.status_code == 200
    assert r_push.json() == {"push": True}

    # Lab disabled by default when enable_lab=False and env unset
    assert client.get("/_toolbox/lab").status_code == 404


def test_mount_toolbox_ui_rejects_push_prefix_collision() -> None:
    app = FastAPI()
    with pytest.raises(ValueError, match="push"):
        mount_toolbox_ui(app, prefix="/_toolbox/push")


def test_mount_toolbox_ui_enables_lab_via_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOOLBOX_UI_LAB", "1")
    app = FastAPI()
    mount_toolbox_ui(app, enable_lab=False)
    client = TestClient(app)
    r = client.get("/_toolbox/lab")
    assert r.status_code == 200
    assert "Mechadomo UI Lab" in r.text


def test_create_lab_app_serves_showcase_and_mock_extract(tmp_path: Path) -> None:
    from toolbox_core.testing import audit_static_html_autofill

    app = create_lab_app()
    client = TestClient(app)

    r_root = client.get("/", follow_redirects=False)
    assert r_root.status_code == 302
    assert r_root.headers["location"] == "/_toolbox/lab"

    r_health = client.get("/healthz")
    assert r_health.status_code == 200
    assert r_health.json()["ok"] is True

    r_fav = client.get("/favicon.ico")
    assert r_fav.status_code in {200, 204}

    r_lab = client.get("/_toolbox/lab")
    assert r_lab.status_code == 200
    html_text = r_lab.text
    assert '<link rel="icon" type="image/svg+xml"' in html_text
    assert "tokens.css" in html_text
    assert "components.css" in html_text
    assert "advisor.css" in html_text
    assert "lab-autofill-dialog" in html_text
    assert "attachAutofillPane" in html_text
    assert "tb-autofill-modal" not in html_text
    assert "tb-suite-menu" in html_text
    assert "tb-toast-host" in html_text
    assert "Run Mock SSE Stream" in html_text
    assert "data-theme" not in html_text

    # Audit generated lab HTML for autofill hygiene, close glyphs, and inline ES module syntax
    lab_dir = tmp_path / "lab_static"
    lab_dir.mkdir()
    (lab_dir / "index.html").write_text(html_text, encoding="utf-8")
    html_violations, _ = audit_static_html_autofill(lab_dir)
    assert html_violations == []
    assert audit_close_button_glyphs(lab_dir) == []

    m_script = re.search(r'<script type="module">([\s\S]*?)</script>', html_text)
    assert m_script is not None
    inline_mjs = lab_dir / "lab_inline.mjs"
    inline_mjs.write_text(m_script.group(1), encoding="utf-8")
    res = subprocess.run(["node", "--check", str(inline_mjs)], capture_output=True, text=True)
    assert res.returncode == 0, f"Lab inline module failed node --check: {res.stderr}"

    r_ex = client.post("/_toolbox/lab/mock-extract", json={"text": "Coffee beans 18.50"})
    assert r_ex.status_code == 200
    payload = r_ex.json()
    assert payload["title"] == "Coffee beans 18.50"


def test_sw_response_caching_invalidation_and_wake_portal_runtime(tmp_path: Path) -> None:
    app_static = tmp_path / "static"
    app_static.mkdir()
    app_js = app_static / "app.js"
    app_js.write_text("console.log('v1');\n", encoding="utf-8")

    ui_hash = get_ui_version_hash()
    r1 = sw_response(
        "picks",
        app_static_dir=app_static,
        extra_precache=["/", "/manifest.json", "/static/app.js"],
        extra_routes_js="self.__TOOLBOX_SW__.cacheableApiPaths = ['/api/bootstrap'];",
    )
    assert r1.media_type == "application/javascript"
    assert r1.headers["cache-control"] == "no-cache, no-store, must-revalidate"
    body1 = r1.body.decode("utf-8")
    assert f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js" in body1
    assert f"/_toolbox/ui/v/{ui_hash}/tokens.css" in body1
    assert '"/manifest.json"' in body1
    assert "cacheableApiPaths" in body1

    m1 = re.search(r'const SHELL_CACHE = "([^"]+)";', body1)
    assert m1 is not None

    # Mutating an app static file deterministically rotates SHELL_CACHE
    app_js.write_text("console.log('v2 updated');\n", encoding="utf-8")
    os.utime(app_js, ns=(app_js.stat().st_atime_ns, app_js.stat().st_mtime_ns + 10_000))
    r2 = sw_response(
        "picks",
        app_static_dir=app_static,
        extra_precache=["/", "/manifest.json", "/static/app.js"],
        extra_routes_js="self.__TOOLBOX_SW__.cacheableApiPaths = ['/api/bootstrap'];",
    )
    body2 = r2.body.decode("utf-8")
    m2 = re.search(r'const SHELL_CACHE = "([^"]+)";', body2)
    assert m2 is not None
    assert m1.group(1) != m2.group(1)

    # Generated SW must pass node --check syntax check
    sw_file = tmp_path / "generated_sw.js"
    sw_file.write_text(body2, encoding="utf-8")
    res = subprocess.run(["node", "--check", str(sw_file)], capture_output=True, text=True)
    assert res.returncode == 0, f"Generated sw.js failed node --check: {res.stderr}"

    # Verify sw-runtime.js handles Wake Portal 530/opaqueredirect, push bypass, and pushsubscriptionchange
    runtime_src = (UI_STATIC_DIR / "sw-runtime.js").read_text(encoding="utf-8")
    assert "opaqueredirect" in runtime_src
    assert "530" in runtime_src
    assert "/_toolbox/push/" in runtime_src
    assert "pushsubscriptionchange" in runtime_src
    assert "2800" in runtime_src


def test_sw_response_byte_stable_digest_and_static_prefix_wiring(tmp_path: Path) -> None:
    app_static = tmp_path / "static"
    app_static.mkdir()
    app_js = app_static / "app.js"
    app_js.write_text("export const v = 1;\n", encoding="utf-8")

    r1 = sw_response("picks", app_static_dir=app_static, static_prefix="/assets/")
    body1 = r1.body.decode("utf-8")
    m_cache1 = re.search(r'const SHELL_CACHE = "([^"]+)";', body1)
    m_cfg1 = re.search(r"self\.__TOOLBOX_SW__ = (\{[\s\S]*?\n\});", body1)
    assert m_cache1 is not None and m_cfg1 is not None
    cfg1 = json.loads(m_cfg1.group(1))
    assert cfg1["staticPrefix"] == "/assets"
    assert re.fullmatch(r"[0-9a-f]{12}", cfg1["appStaticHash"])

    # Touching mtime with identical file bytes MUST NOT rotate SHELL_CACHE or appStaticHash
    st = app_js.stat()
    os.utime(app_js, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    r2 = sw_response("picks", app_static_dir=app_static, static_prefix="/assets")
    body2 = r2.body.decode("utf-8")
    m_cache2 = re.search(r'const SHELL_CACHE = "([^"]+)";', body2)
    m_cfg2 = re.search(r"self\.__TOOLBOX_SW__ = (\{[\s\S]*?\n\});", body2)
    assert m_cache2 is not None and m_cfg2 is not None
    cfg2 = json.loads(m_cfg2.group(1))
    assert m_cache2.group(1) == m_cache1.group(1)
    assert cfg2["appStaticHash"] == cfg1["appStaticHash"]

    # 1-byte content change DOES rotate SHELL_CACHE and appStaticHash
    app_js.write_text("export const v = 2;\n", encoding="utf-8")
    os.utime(app_js, ns=(app_js.stat().st_atime_ns, app_js.stat().st_mtime_ns + 10_000))
    r3 = sw_response("picks", app_static_dir=app_static, static_prefix="/assets")
    body3 = r3.body.decode("utf-8")
    m_cache3 = re.search(r'const SHELL_CACHE = "([^"]+)";', body3)
    m_cfg3 = re.search(r"self\.__TOOLBOX_SW__ = (\{[\s\S]*?\n\});", body3)
    assert m_cache3 is not None and m_cfg3 is not None
    cfg3 = json.loads(m_cfg3.group(1))
    assert m_cache3.group(1) != m_cache1.group(1)
    assert cfg3["appStaticHash"] != cfg1["appStaticHash"]


def test_sw_runtime_cache_first_versioned_static_and_network_first_unversioned() -> None:
    sw_runtime_path = UI_STATIC_DIR / "sw-runtime.js"
    script = f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const src = fs.readFileSync({json.dumps(str(sw_runtime_path))}, "utf8");
const store = new Map();
function openCache(name) {{
  if (!store.has(name)) store.set(name, new Map());
  const bucket = store.get(name);
  return {{
    async match(req) {{
      const key = typeof req === "string" ? req : req.url;
      return bucket.get(key) || undefined;
    }},
    async put(req, resp) {{
      const key = typeof req === "string" ? req : req.url;
      bucket.set(key, resp);
    }},
  }};
}}

const fetchCalls = [];
let nextFetchImpl = null;
const listeners = new Map();

const sandbox = {{
  URL,
  Headers,
  Response,
  AbortController,
  setTimeout,
  clearTimeout,
  location: {{ origin: "https://app.example.test" }},
  caches: {{
    async open(name) {{ return openCache(name); }},
    async match(req) {{
      const key = typeof req === "string" ? req : req.url;
      for (const bucket of store.values()) {{
        if (bucket.has(key)) return bucket.get(key);
      }}
      return undefined;
    }},
    async keys() {{ return Array.from(store.keys()); }},
    async delete(k) {{ return store.delete(k); }},
  }},
  clients: {{ async claim() {{}}, async matchAll() {{ return []; }} }},
  skipWaiting: async () => {{}},
  addEventListener(type, fn) {{ listeners.set(type, fn); }},
  fetch: async (req, opts) => {{
    const url = typeof req === "string" ? req : req.url;
    fetchCalls.push(url);
    return nextFetchImpl(url, opts);
  }},
}};
sandbox.self = sandbox;
vm.runInNewContext(src, sandbox);

sandbox.toolboxSw.init({{
  appKey: "demo",
  shellCache: "demo-shell-v2",
  dataCache: "demo-data-v1",
  uiPrefix: "/_toolbox/ui",
  staticPrefix: "/static",
  appStaticHash: "abcdef123456",
  shellTimeoutMs: 200,
}});

async function dispatchFetch(path) {{
  let promise = null;
  const event = {{
    request: {{ method: "GET", url: "https://app.example.test" + path }},
    respondWith(p) {{ promise = p; }},
  }};
  listeners.get("fetch")(event);
  return promise ? await promise : null;
}}

// 1. Versioned /static/v/<hash>/* -> Cache-First when Cache-Control includes immutable
nextFetchImpl = async () => new Response("console.log(1)", {{
  status: 200,
  headers: {{ "Cache-Control": "public, max-age=31536000, immutable" }},
}});
const r1 = await dispatchFetch("/static/v/abcdef123456/app.js");
assert.equal(r1.status, 200);
assert.equal(fetchCalls.length, 1);

// Second request hits cache with ZERO network fetches
const r2 = await dispatchFetch("/static/v/abcdef123456/app.js");
assert.equal(await r2.text(), "console.log(1)");
assert.equal(fetchCalls.length, 1);

// 2. Versioned /_toolbox/ui/v/<hash>/* -> Cache-First too
const rUi1 = await dispatchFetch("/_toolbox/ui/v/111122223333/ui.js");
assert.equal(rUi1.status, 200);
assert.equal(fetchCalls.length, 2);
const rUi2 = await dispatchFetch("/_toolbox/ui/v/111122223333/ui.js");
assert.equal(rUi2.status, 200);
assert.equal(fetchCalls.length, 2);

// 3. Stale /static/v/<old>/* returning 200 no-cache is NOT cached in SHELL_CACHE
nextFetchImpl = async () => new Response("old-fallback", {{
  status: 200,
  headers: {{ "Cache-Control": "no-cache" }},
}});
const rStale = await dispatchFetch("/static/v/000000000000/app.js");
assert.equal(await rStale.text(), "old-fallback");
assert.equal(store.get("demo-shell-v2").has("https://app.example.test/static/v/000000000000/app.js"), false);

// 4. Wake-Portal 530 on cache miss is NOT cached
nextFetchImpl = async () => new Response("asleep", {{
  status: 530,
  headers: {{ "Cache-Control": "public, max-age=31536000, immutable" }},
}});
const r530 = await dispatchFetch("/static/v/abcdef123456/missing.js");
assert.equal(r530.status, 530);
assert.equal(store.get("demo-shell-v2").has("https://app.example.test/static/v/abcdef123456/missing.js"), false);

// 5. Unversioned /static/icon.svg stays Network-First with Wake-Portal 530 fallback
nextFetchImpl = async () => new Response("svg-v1", {{ status: 200 }});
const icon1 = await dispatchFetch("/static/icon.svg");
assert.equal(await icon1.text(), "svg-v1");
const callsBeforeIcon2 = fetchCalls.length;
nextFetchImpl = async () => new Response("svg-v2", {{ status: 200 }});
const icon2 = await dispatchFetch("/static/icon.svg");
assert.equal(await icon2.text(), "svg-v2");
assert.equal(fetchCalls.length, callsBeforeIcon2 + 1);

// On Wake-Portal 530, unversioned /static/icon.svg falls back to cached svg-v2
nextFetchImpl = async () => new Response("wake", {{ status: 530 }});
const iconOffline = await dispatchFetch("/static/icon.svg");
assert.equal(await iconOffline.text(), "svg-v2");
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"sw-runtime.js test failed:\n{res.stderr}\n{res.stdout}"


def test_sw_runtime_safe_update_lifecycle_and_action_toast() -> None:
    sw_runtime_path = UI_STATIC_DIR / "sw-runtime.js"
    toast_path = UI_STATIC_DIR / "toast.js"
    offline_path = UI_STATIC_DIR / "offline_queue.js"
    script = f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

// 1. Verify sw-runtime.js does NOT call skipWaiting() unconditionally on install,
//    does call skipWaiting() on SKIP_WAITING message, and falls back to caches.match(req).
const swSrc = fs.readFileSync({json.dumps(str(sw_runtime_path))}, "utf8");
const store = new Map();
function openCache(name) {{
  if (!store.has(name)) store.set(name, new Map());
  const bucket = store.get(name);
  return {{
    async add(u) {{ bucket.set(u, new Response("cached:" + u, {{ status: 200 }})); }},
    async match(req) {{
      const key = typeof req === "string" ? req : req.url;
      return bucket.get(key) || undefined;
    }},
    async put(req, resp) {{
      const key = typeof req === "string" ? req : req.url;
      bucket.set(key, resp);
    }},
  }};
}}

let skipWaitingCalls = 0;
const listeners = new Map();
const sandbox = {{
  URL,
  Headers,
  Response,
  AbortController,
  setTimeout,
  clearTimeout,
  location: {{ origin: "https://app.example.test" }},
  caches: {{
    async open(name) {{ return openCache(name); }},
    async match(req) {{
      const key = typeof req === "string" ? req : req.url;
      for (const bucket of store.values()) {{
        if (bucket.has(key)) return bucket.get(key);
      }}
      return undefined;
    }},
    async keys() {{ return Array.from(store.keys()); }},
    async delete(k) {{ return store.delete(k); }},
  }},
  clients: {{ async claim() {{}}, async matchAll() {{ return []; }} }},
  skipWaiting: async () => {{ skipWaitingCalls += 1; }},
  addEventListener(type, fn) {{ listeners.set(type, fn); }},
  fetch: async () => new Response("net", {{ status: 200 }}),
}};
sandbox.self = sandbox;
vm.runInNewContext(swSrc, sandbox);
sandbox.toolboxSw.init({{
  appKey: "demo",
  shellCache: "demo-shell-v2",
  dataCache: "demo-data-v1",
  uiAssets: ["/_toolbox/ui/v/new/ui.js"],
  extraPrecache: ["/static/v/new/app.js"],
}});

// Trigger install -> must NOT force skipWaiting()
let waitPromise = null;
listeners.get("install")({{ waitUntil(p) {{ waitPromise = p; }} }});
await waitPromise;
assert.equal(skipWaitingCalls, 0);

// Trigger SKIP_WAITING message -> MUST call skipWaiting()
waitPromise = null;
listeners.get("message")({{ data: {{ type: "SKIP_WAITING" }}, waitUntil(p) {{ waitPromise = p; }} }});
await waitPromise;
assert.equal(skipWaitingCalls, 1);

// Fallback caches.match(req) serves an older tab's asset retained in another cache
openCache("demo-shell-v1").put(
  "https://app.example.test/static/v/oldhash/chunk.js",
  new Response("old-chunk", {{ status: 200 }}),
);
let fetchPromise = null;
listeners.get("fetch")({{
  request: {{ method: "GET", url: "https://app.example.test/static/v/oldhash/chunk.js" }},
  respondWith(p) {{ fetchPromise = p; }},
}});
const oldResp = await fetchPromise;
assert.equal(await oldResp.text(), "old-chunk");

// 2. Verify showToast action button + watchToolboxServiceWorkerUpdates update prompt & guarded reload
const elements = [];
class FakeEl {{
  constructor(tag) {{
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.dataset = {{}};
    this.attrs = new Map();
    this.children = [];
    this.listeners = new Map();
    this.textContent = "";
    this.parentNode = null;
    this.isConnected = true;
    this.style = {{ setProperty() {{}} }};
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  removeEventListener(t, fn) {{
    const arr = this.listeners.get(t);
    if (!arr) return;
    const i = arr.indexOf(fn);
    if (i >= 0) arr.splice(i, 1);
  }}
  append(...nodes) {{
    for (const n of nodes) {{
      if (n && typeof n === "object") {{
        n.parentNode = this;
        this.children.push(n);
      }}
    }}
  }}
  remove() {{
    if (!this.parentNode) return;
    const idx = this.parentNode.children.indexOf(this);
    if (idx >= 0) this.parentNode.children.splice(idx, 1);
    this.parentNode = null;
    this.isConnected = false;
  }}
  get childElementCount() {{ return this.children.length; }}
  addEventListener(t, fn) {{
    if (!this.listeners.has(t)) this.listeners.set(t, []);
    this.listeners.get(t).push(fn);
  }}
  click() {{
    for (const fn of this.listeners.get("click") || []) fn({{ target: this }});
  }}
  contains(node) {{
    if (node === this) return true;
    return this.children.some((c) => typeof c.contains === "function" && c.contains(node));
  }}
  querySelector(sel) {{
    for (const c of this.children) {{
      if (sel.startsWith(".") && c.className.split(" ").includes(sel.slice(1))) return c;
      if (c.tagName.toLowerCase() === sel.toLowerCase()) return c;
      const hit = typeof c.querySelector === "function" ? c.querySelector(sel) : null;
      if (hit) return hit;
    }}
    return null;
  }}
  matches() {{ return false; }}
  get classList() {{
    return {{
      add: () => {{}},
      remove: () => {{}},
    }};
  }}
}}

const body = new FakeEl("body");
const announcements = [];
globalThis.HTMLElement = FakeEl;
globalThis.Element = FakeEl;
globalThis.document = {{
  body,
  activeElement: null,
  ariaNotify(msg) {{ announcements.push(msg); }},
  addEventListener() {{}},
  createElement(tag) {{ const el = new FakeEl(tag); elements.push(el); return el; }},
  createElementNS(_ns, tag) {{ return new FakeEl(tag); }},
  getElementById(id) {{ return elements.find((e) => e.id === id) || null; }},
  querySelector() {{ return null; }},
}};
globalThis.window = {{
  setTimeout,
  clearTimeout,
  addEventListener() {{}},
  matchMedia: () => ({{ matches: false }}),
  location: {{ reload() {{}} }},
}};
globalThis.performance = {{ now: () => Date.now() }};

const {{ showToast }} = await import({json.dumps(toast_path.as_uri())});
const {{ watchToolboxServiceWorkerUpdates }} = await import({json.dumps(offline_path.as_uri())});

// Direct showToast with actionLabel + persistent
let actionClicked = 0;
const handle = showToast("App updated", {{
  actionLabel: "Reload",
  onAction: () => {{ actionClicked += 1; }},
  persistent: true,
}});
assert.equal(handle.el.dataset.persistent, "true");
assert.equal(handle.el.querySelector(".tb-toast-timer"), null);
const actionBtn = handle.el.querySelector(".tb-toast-action");
assert.ok(actionBtn, "Expected .tb-toast-action button");
assert.equal(announcements.at(-1), "App updated. Actions available.");
actionBtn.click();
assert.equal(actionClicked, 1);

// watchToolboxServiceWorkerUpdates lifecycle: waiting worker -> toast -> SKIP_WAITING -> guarded reload
const swListeners = new Map();
const postedMessages = [];
const waitingWorker = {{
  state: "installed",
  postMessage(msg) {{ postedMessages.push(msg); }},
  addEventListener() {{}},
}};
const mockReg = {{
  waiting: waitingWorker,
  installing: null,
  addEventListener() {{}},
}};
Object.defineProperty(globalThis, "navigator", {{
  configurable: true,
  value: {{
    serviceWorker: {{
      controller: {{ state: "activated" }},
      async getRegistration() {{ return mockReg; }},
      ready: Promise.resolve(mockReg),
      addEventListener(type, fn) {{
        if (!swListeners.has(type)) swListeners.set(type, []);
        swListeners.get(type).push(fn);
      }},
    }},
  }},
}});

let reloadCount = 0;
watchToolboxServiceWorkerUpdates({{
  reload: () => {{ reloadCount += 1; }},
}});
await new Promise((r) => setTimeout(r, 0));

// Spontaneous controllerchange before clicking Reload MUST NOT reload this tab
for (const fn of swListeners.get("controllerchange") || []) fn();
assert.equal(reloadCount, 0);

// Find the rendered Reload button and click it
const updateToastBtn = elements.findLast((e) => e.className === "tb-toast-action");
assert.ok(updateToastBtn, "Expected update toast Reload button");
updateToastBtn.click();
assert.deepEqual(postedMessages, [{{ type: "SKIP_WAITING" }}]);

// Now controllerchange fires -> reloads ONCE (second controllerchange is ignored)
for (const fn of swListeners.get("controllerchange") || []) fn();
for (const fn of swListeners.get("controllerchange") || []) fn();
assert.equal(reloadCount, 1);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"SW lifecycle / action toast test failed:\n{res.stderr}\n{res.stdout}"


def test_collect_modulepreload_urls_bfs_cycles_exclusions_and_cache(tmp_path: Path) -> None:
    from toolbox_core.ui import collect_modulepreload_urls, toolbox_modulepreload_tags

    static = tmp_path / "static"
    (static / "js").mkdir(parents=True)
    (static / "app.js").write_text(
        '// import "./js/commented.js";\n'
        '/* import "./js/block_commented.js"; */\n'
        'const doc = `\nimport "./js/in_template.js";\n`;\n'
        'import { showToast } from "toolbox-ui";\n'
        'import "./js/side.js";\n'
        'import { a } from "./js/a.js";\n'
        'import("./js/lazy.js");\n'
        'void showToast; void a; void doc;\n',
        encoding="utf-8",
    )
    (static / "js" / "side.js").write_text('export { leaf } from "./leaf.js";\n', encoding="utf-8")
    (static / "js" / "a.js").write_text(
        'import { b } from "./b.js";\nexport const a = b;\n',
        encoding="utf-8",
    )
    (static / "js" / "b.js").write_text(
        'import { a } from "./a.js";\nexport const b = 1; void a;\n',
        encoding="utf-8",
    )
    (static / "js" / "leaf.js").write_text("export const leaf = true;\n", encoding="utf-8")
    (static / "js" / "lazy.js").write_text("export const lazy = true;\n", encoding="utf-8")
    (static / "js" / "commented.js").write_text("export const c = 1;\n", encoding="utf-8")
    (static / "js" / "block_commented.js").write_text("export const c = 2;\n", encoding="utf-8")
    (static / "js" / "in_template.js").write_text("export const c = 3;\n", encoding="utf-8")
    (static / "plan.js").write_text("export const planOnly = true;\n", encoding="utf-8")
    (static / "sw-extra.js").write_text("// sw extra\n", encoding="utf-8")

    urls = collect_modulepreload_urls(static, "app.js", lambda rel: f"/static/v/h1/{rel}")
    ui_hash = get_ui_version_hash()

    # BFS order: direct deps of app.js come before transitive deps (leaf.js, b.js)
    assert f"/_toolbox/ui/v/{ui_hash}/ui.js" in urls
    assert "/static/v/h1/js/side.js" in urls
    assert "/static/v/h1/js/a.js" in urls
    assert "/static/v/h1/js/leaf.js" in urls
    assert "/static/v/h1/js/b.js" in urls
    assert urls.index("/static/v/h1/js/side.js") < urls.index("/static/v/h1/js/leaf.js")
    assert urls.index("/static/v/h1/js/a.js") < urls.index("/static/v/h1/js/b.js")

    # Exclusions: entry itself, dynamic import, comments/templates, unreachable plan.js, sw files
    for forbidden in (
        "app.js",
        "lazy.js",
        "commented.js",
        "block_commented.js",
        "in_template.js",
        "plan.js",
        "sw-runtime.js",
        "sw-extra.js",
    ):
        assert not any(u.endswith("/" + forbidden) for u in urls), f"Unexpected preload {forbidden}: {urls}"

    tags = toolbox_modulepreload_tags(urls)
    assert f'<link rel="modulepreload" href="/_toolbox/ui/v/{ui_hash}/ui.js">' in tags
    assert '<link rel="modulepreload" href="/static/v/h1/js/side.js">' in tags

    # Cache invalidates when static content changes
    (static / "js" / "leaf.js").write_text('import { lazy } from "./lazy.js"; export const leaf = lazy;\n', encoding="utf-8")
    os.utime(static / "js" / "leaf.js", ns=(time.time_ns(), time.time_ns() + 5_000_000))
    urls2 = collect_modulepreload_urls(static, "app.js", lambda rel: f"/static/v/h2/{rel}")
    assert "/static/v/h2/js/lazy.js" in urls2


def test_lab_route_emits_hashed_inline_module_csp() -> None:
    from toolbox_core.csp import extract_inline_module_script_sha256s

    app = create_lab_app()
    client = TestClient(app)
    resp = client.get("/_toolbox/lab")
    assert resp.status_code == 200
    csp = resp.headers.get("Content-Security-Policy") or ""
    hashes = extract_inline_module_script_sha256s(resp.text)
    assert len(hashes) == 1
    assert hashes[0] in csp
    script_directive = next(d for d in csp.split("; ") if d.startswith("script-src "))
    assert "'unsafe-inline'" not in script_directive
    assert client.get("/openapi.json").status_code == 404


def test_locked_design_contracts_in_css_and_icons_svg() -> None:
    # D1-A: flat hairline cards, oklab, zero specular rim, zero resting card shadow
    tokens_css = (UI_STATIC_DIR / "tokens.css").read_text(encoding="utf-8")
    components_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    advisor_css = (UI_STATIC_DIR / "advisor.css").read_text(encoding="utf-8")
    base_css = (UI_STATIC_DIR / "base.css").read_text(encoding="utf-8")

    assert "@layer toolbox.tokens, toolbox.base, toolbox.components, toolbox.utilities, app;" in tokens_css
    assert "color-mix(in oklab," in tokens_css
    assert "--rim-top" not in tokens_css
    assert "data-theme" not in tokens_css
    assert "--shadow-overlay:" in tokens_css
    assert "linear(" in tokens_css

    # D1-A card shadow none & D8-A toast zero left stripe
    assert "box-shadow: none;" in components_css
    toast_block_match = re.search(r"\.tb-toast\s*\{([^}]+)\}", components_css)
    assert toast_block_match is not None
    toast_block = toast_block_match.group(1)
    assert "border-inline-start" not in toast_block
    assert "border-left" not in toast_block
    assert "border: 1px solid var(--border);" in toast_block
    assert "var(--shadow-overlay)" in toast_block
    assert "animation-play-state: paused;" in components_css

    # D5-A optically dead-center .tb-count
    assert "display: inline-grid;" in components_css
    assert "place-items: center;" in components_css
    assert "block-size: 1.25rem;" in components_css
    assert "text-box: trim-both cap alphabetic;" in components_css

    # D6 explicit suite anchor positioning so programmatic .open() anchors cleanly
    assert "anchor-name: --tb-suite;" in components_css
    assert "anchor-scope: --tb-suite;" in components_css
    assert "position-anchor: --tb-suite;" in components_css
    suite_js = (UI_STATIC_DIR / "suite.js").read_text(encoding="utf-8")
    assert "showPopover({ source })" in suite_js

    # D9 advisor collapsed single-track guard & touch-action: none on resizer
    assert ".workspace-layout.advisor-collapsed" in advisor_css
    assert "touch-action: none;" in advisor_css
    assert ".chat-live-activity:has(~ :not([hidden]):not(:empty))" in advisor_css
    assert "> :empty" in advisor_css

    # D10 iOS anti-zoom guard & universal form control padding in base.css
    assert "@media (pointer: fine)" in base_css
    assert "font-size: max(1rem, 1em);" in base_css
    assert "padding: 0.5rem 0.72rem;" in base_css
    assert "min-block-size: max(36px, var(--target-size));" in base_css
    assert ":where(textarea)" in base_css
    assert "padding: 0.6rem 0.75rem;" in base_css
    assert ':not([type="hidden"])' in base_css
    assert ".select-sm" in base_css
    assert ':where(input[type="color"])' in base_css
    assert "::-webkit-color-swatch-wrapper" in base_css
    assert "::-webkit-color-swatch" in base_css
    assert "::-moz-color-swatch" in base_css
    assert "calc(var(--radius-sm) - 3px)" in base_css

    # Customizable <select> progressive enhancement in base.css (including <optgroup> headers)
    assert "@supports (appearance: base-select)" in base_css
    assert "select::picker(select)" in base_css
    assert "select::picker-icon" in base_css
    assert "select optgroup" in base_css
    assert "select optgroup > legend" in base_css
    assert "select optgroup + optgroup" in base_css
    assert "text-transform: none;" in base_css
    assert "select option::checkmark" in base_css
    assert "transition-behavior: allow-discrete;" in base_css
    assert "min-inline-size: anchor-size(width);" in base_css

    # Advisor proposal stacks must space cards & batch bars cleanly across all suite apps
    advisor_css = (UI_STATIC_DIR / "advisor.css").read_text(encoding="utf-8")
    prop_stack = re.search(r"\.chat-proposals\s*\{([^}]+)\}", advisor_css)
    assert prop_stack is not None
    assert "flex-direction: column;" in prop_stack.group(1)
    assert "gap:" in prop_stack.group(1)

    # Mobile tap-highlight suppression and horizontally scrollable, non-shrinking .tb-segmented controls
    assert "-webkit-tap-highlight-color: transparent;" in base_css
    assert "-webkit-tap-highlight-color: transparent;" in components_css
    seg_match = re.search(r"\.tb-segmented\s*\{([^}]+)\}", components_css)
    assert seg_match is not None
    seg_body = seg_match.group(1)
    assert "flex-shrink: 0;" in seg_body
    assert "overflow-x: auto;" in seg_body
    assert "max-inline-size: 100%;" in seg_body

    # D2 <progress class="tb-spinner"> must clear each vendor pseudo-element in its OWN
    # standalone rule (grouping ::-webkit-* with ::-moz-* invalidates the entire rule in Chromium/Firefox)
    components_no_comments = re.sub(r"/\*[\s\S]*?\*/", "", components_css)
    for pseudo in ("::-webkit-progress-bar", "::-webkit-progress-value", "::-moz-progress-bar"):
        rule_match = re.search(
            rf"([^{{}}]*progress\.tb-spinner[^{{}}]*{re.escape(pseudo)}[^{{}}]*)\{{([^}}]+)\}}",
            components_no_comments,
        )
        assert rule_match is not None, f"Missing standalone progress.tb-spinner{pseudo} rule in components.css"
        selector_text = rule_match.group(1)
        body_text = rule_match.group(2)
        assert "," not in selector_text, (
            f"Vendor pseudo-element {pseudo} must not be grouped in a comma-separated selector list: {selector_text!r}"
        )
        assert "background: transparent;" in body_text, (
            f"progress.tb-spinner{pseudo} must explicitly set background: transparent;"
        )

    spin_kf_match = re.search(r"@keyframes\s+tb-spin\s*\{([\s\S]*?)\n  \}", components_css)
    assert spin_kf_match is not None, "Missing @keyframes tb-spin in components.css"
    assert "transform: rotate(360deg);" in spin_kf_match.group(1)

    loading_disabled_match = re.search(
        r'\.btn\[data-loading="true"\]:is\(:disabled,\s*\[aria-disabled="true"\]\)\s*\{([^}]+)\}',
        components_css,
    )
    assert loading_disabled_match is not None, "Missing opacity override for disabled/aria-disabled loading buttons"
    assert "opacity: 0.88;" in loading_disabled_match.group(1)
    assert "cursor: progress;" in loading_disabled_match.group(1)

    # D3-A SVG sprite: exact icon set, ZERO sparkles/star, clean 24x24 hex nut settings icon
    svg_text = (UI_STATIC_DIR / "icons.svg").read_text(encoding="utf-8")
    assert "sparkle" not in svg_text.lower()
    root = ET.fromstring(svg_text)
    ns = {"svg": "http://www.w3.org/2000/svg"}
    symbols = root.findall(".//svg:symbol", ns)
    ids = {sym.attrib["id"] for sym in symbols}
    expected_ids = {f"tb-icon-{name}" for name in EXPECTED_ICONS}
    assert ids == expected_ids
    settings_sym = next(sym for sym in symbols if sym.attrib["id"] == "tb-icon-settings")
    assert settings_sym.attrib.get("viewBox") == "0 0 24 24"
    assert settings_sym.attrib.get("stroke") == "currentColor"
    settings_xml = ET.tostring(settings_sym, encoding="unicode")
    assert "var(--surface" not in settings_xml

    # Optical button-icon sizing keeps icons proportionate to button copy across .btn and .btn-sm
    assert ".btn:not(.btn-icon) tb-icon," in components_css
    assert ".btn:not(.btn-icon) tb-icon[name=\"robot\"]," in components_css

    # Bounded field-sizing: content auto-grow utility (.tb-autogrow) & shared Advisor composer (.chat-input)
    assert "textarea.tb-autogrow," in components_css
    assert "field-sizing: content;" in components_css
    assert "@supports (field-sizing: content)" in components_css
    assert "min-block-size: var(--tb-autogrow-min," in components_css
    assert "max-block-size: var(--tb-autogrow-max," in components_css
    assert "align-self: start;" in components_css
    assert "field-sizing: content;" in advisor_css
    assert "max-block-size: 10lh;" in advisor_css
    advisor_js = (UI_STATIC_DIR / "advisor.js").read_text(encoding="utf-8")
    assert 'CSS.supports("field-sizing", "content")' in advisor_js


def test_all_static_js_files_pass_node_check_and_toolbox_hygiene() -> None:
    js_files = sorted(UI_STATIC_DIR.glob("*.js"))
    assert len(js_files) >= 11

    for js_file in js_files:
        res = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True)
        assert res.returncode == 0, f"{js_file.name} failed node --check:\n{res.stderr}"

    # Verify our shared chassis itself passes every Toolbox UX hygiene audit!
    assert audit_js_autofill(UI_STATIC_DIR) == []
    assert audit_dark_mode_google_signin(UI_STATIC_DIR) == []
    assert audit_no_native_popups(UI_STATIC_DIR) == []
    assert audit_close_button_glyphs(UI_STATIC_DIR) == []


def test_dialog_return_value_survives_microtask_checkpoint_between_close_listeners() -> None:
    dialog_uri = (UI_STATIC_DIR / "dialog.js").as_uri()
    script = f"""
import assert from "node:assert/strict";

globalThis.window = {{
  matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
  addEventListener() {{}},
  removeEventListener() {{}},
  innerHeight: 900,
}};
globalThis.document = {{
  documentElement: {{
    style: {{ setProperty() {{}}, removeProperty() {{}} }},
    setAttribute() {{}},
    removeAttribute() {{}},
  }},
  addEventListener() {{}},
  querySelectorAll: () => [],
  getElementById: () => null,
}};
globalThis.HTMLDialogElement = class HTMLDialogElement {{}};
globalThis.HTMLButtonElement = class HTMLButtonElement {{}};
globalThis.CSS = {{ supports: () => true }};

const {{ attachBackdropDismiss }} = await import({json.dumps(dialog_uri)});

const listeners = new Map();
const dialog = {{
  open: false,
  returnValue: "",
  removeAttribute() {{}},
  hasAttribute: () => true,
  setAttribute() {{}},
  addEventListener(type, fn) {{
    (listeners.get(type) || listeners.set(type, []).get(type)).push(fn);
  }},
  close(val = "") {{
    this.open = false;
    this.returnValue = val;
  }},
}};

// Register attachBackdropDismiss FIRST (as wirePortalDialogs() / openDialog() does)
attachBackdropDismiss(dialog);

// Register caller's close handler SECOND (as feedback.js / admin.js / 2nd confirmDialog() does)
let observedReturnValue = null;
dialog.addEventListener("close", () => {{
  observedReturnValue = dialog.returnValue;
}});

// Simulate browser native close dispatch: HTML spec runs a microtask checkpoint after EACH listener
dialog.open = true;
dialog.close("delete");
for (const fn of listeners.get("close") || []) {{
  fn();
  await Promise.resolve();
}}

assert.equal(observedReturnValue, "delete");

// After macrotask drains, stale returnValue is cleared when dialog stays closed
await new Promise((r) => setTimeout(r, 10));
assert.equal(dialog.returnValue, "");
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"dialog returnValue regression test failed:\n{res.stderr}\n{res.stdout}"


def test_render_proposal_card_historical_undo_expiry_guard() -> None:
    advisor_uri = (UI_STATIC_DIR / "advisor.js").as_uri()
    script = f"""
import assert from "node:assert/strict";

class MockElement {{
  constructor(tag) {{
    this.tagName = String(tag).toUpperCase();
    this.className = "";
    this.dataset = {{}};
    this.attributes = new Map();
    this.children = [];
    this.textContent = "";
    this.styleProps = new Map();
    this.style = {{
      setProperty: (k, v) => this.styleProps.set(k, String(v)),
      removeProperty: (k) => this.styleProps.delete(k),
    }};
    this.parent = null;
    this.listeners = new Map();
  }}
  setAttribute(k, v) {{ this.attributes.set(k, String(v)); }}
  setAttributeNS(_ns, k, v) {{ this.attributes.set(k, String(v)); }}
  getAttribute(k) {{ return this.attributes.get(k) ?? null; }}
  append(...nodes) {{
    for (const n of nodes) {{
      if (n && typeof n === "object") {{
        n.parent = this;
        this.children.push(n);
      }}
    }}
  }}
  replaceChildren(...nodes) {{
    this.children = [];
    this.append(...nodes);
  }}
  remove() {{
    if (this.parent) {{
      this.parent.children = this.parent.children.filter((c) => c !== this);
      this.parent = null;
    }}
  }}
  addEventListener(type, fn) {{
    const list = this.listeners.get(type) || [];
    list.push(fn);
    this.listeners.set(type, list);
  }}
  contains(node) {{
    if (node === this) return true;
    return this.children.some((c) => c.contains?.(node));
  }}
  findAll(pred, acc = []) {{
    if (pred(this)) acc.push(this);
    for (const c of this.children) c.findAll?.(pred, acc);
    return acc;
  }}
  allText() {{
    return [this.textContent, ...this.children.map((c) => c.allText?.() || "")].join(" ").trim();
  }}
}}

const scheduled = [];
globalThis.document = {{
  createElement: (tag) => new MockElement(tag),
  createElementNS: (_ns, tag) => new MockElement(tag),
  querySelector: () => null,
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};
globalThis.window = {{
  setTimeout: (fn, ms) => {{
    scheduled.push(ms);
    return scheduled.length;
  }},
  clearTimeout: () => {{}},
}};

const {{ renderProposalCard }} = await import({json.dumps(advisor_uri)});
const noopUndo = async () => {{}};

function hasUndoButton(card) {{
  return card.findAll((el) => el.tagName === "BUTTON" && el.allText().includes("Undo")).length > 0;
}}
function hasUndoBar(card) {{
  return card.findAll((el) => el.className.includes("tb-proposal-undo-timer")).length > 0;
}}

// 1. Historical applied proposal with expired ISO timestamp -> [Applied] only, zero Undo/timer
const expiredIso = renderProposalCard(
  {{ id: "p-iso-old", action: "save_want", title: "Dune", status: "applied", meta: {{ undo_expires_at: "2020-01-01T00:00:10.000000Z" }} }},
  {{ onUndo: noopUndo, undoWindowMs: 10000 }},
);
assert.equal(expiredIso.dataset.state, "applied");
assert.match(expiredIso.allText(), /Applied/);
assert.equal(hasUndoButton(expiredIso), false);
assert.equal(hasUndoBar(expiredIso), false);
assert.equal(scheduled.length, 0);

// 2. Historical applied proposal with expired epoch seconds & epoch ms -> omits Undo
const expiredEpochSec = renderProposalCard(
  {{ id: "p-sec-old", action: "save_want", title: "Solaris", status: "applied", meta: {{ undo_expires_at: 1700000000 }} }},
  {{ onUndo: noopUndo }},
);
assert.equal(hasUndoButton(expiredEpochSec), false);
assert.equal(hasUndoBar(expiredEpochSec), false);

const expiredEpochMs = renderProposalCard(
  {{ id: "p-ms-old", action: "save_want", title: "Arrival", status: "applied", meta: {{ undo_expires_at: 1700000000000 }} }},
  {{ onUndo: noopUndo }},
);
assert.equal(hasUndoButton(expiredEpochMs), false);
assert.equal(hasUndoBar(expiredEpochMs), false);
assert.equal(scheduled.length, 0);

// 3. Applied proposal with meta.undoable === false -> omits Undo even without undo_expires_at
const nonUndoable = renderProposalCard(
  {{ id: "p-no-undo", action: "start_trail", title: "Explore Sci-Fi", status: "applied", meta: {{ undoable: false }} }},
  {{ onUndo: noopUndo }},
);
assert.equal(hasUndoButton(nonUndoable), false);
assert.equal(scheduled.length, 0);

// 4. Recently-applied proposal with future ISO timestamp (~4s remaining) -> shows Undo with remaining ms
const futureIso = renderProposalCard(
  {{ id: "p-iso-live", action: "save_want", title: "Hyperion", status: "applied", meta: {{ undo_expires_at: new Date(Date.now() + 4000).toISOString() }} }},
  {{ onUndo: noopUndo, undoWindowMs: 10000 }},
);
assert.equal(hasUndoButton(futureIso), true);
assert.equal(hasUndoBar(futureIso), true);
const cssMs = Number.parseInt(futureIso.styleProps.get("--undo-ms") || "0", 10);
assert.ok(cssMs > 1000 && cssMs <= 4500, `Expected remaining --undo-ms near 4000, got ${{cssMs}}`);
assert.equal(scheduled.length, 1);
assert.ok(scheduled[0] > 1000 && scheduled[0] <= 4500);

// 5. Future epoch seconds (~3s remaining) and epoch ms (~5s remaining)
const futureSec = renderProposalCard(
  {{ id: "p-sec-live", action: "save_want", title: "Neuromancer", status: "applied", meta: {{ undo_expires_at: Math.floor(Date.now() / 1000) + 3 }} }},
  {{ onUndo: noopUndo }},
);
assert.equal(hasUndoButton(futureSec), true);
const secCssMs = Number.parseInt(futureSec.styleProps.get("--undo-ms") || "0", 10);
assert.ok(secCssMs > 500 && secCssMs <= 3500, `Expected epoch sec remaining near 3000, got ${{secCssMs}}`);

const futureMs = renderProposalCard(
  {{ id: "p-ms-live", action: "save_want", title: "Snow Crash", status: "applied", meta: {{ undo_expires_at: Date.now() + 5000 }} }},
  {{ onUndo: noopUndo }},
);
assert.equal(hasUndoButton(futureMs), true);
const msCssMs = Number.parseInt(futureMs.styleProps.get("--undo-ms") || "0", 10);
assert.ok(msCssMs > 2000 && msCssMs <= 5500, `Expected epoch ms remaining near 5000, got ${{msCssMs}}`);

// 6. Applied proposal without meta.undo_expires_at retains base undoWindowMs
const noMeta = renderProposalCard(
  {{ id: "p-plain", action: "save_want", title: "Foundation", status: "applied" }},
  {{ onUndo: noopUndo, undoWindowMs: 10000 }},
);
assert.equal(hasUndoButton(noMeta), true);
assert.equal(noMeta.styleProps.get("--undo-ms"), "10000ms");

// 7. setProposalState("applied") respects updated proposal.meta.undo_expires_at
const batchProp = {{ id: "p-batch", action: "save_want", title: "Contact", status: "pending", meta: {{}} }};
const batchCard = renderProposalCard(batchProp, {{ onUndo: noopUndo, undoWindowMs: 10000 }});
assert.equal(batchCard.dataset.state, "ready");
batchProp.meta.undo_expires_at = "2020-01-01T00:00:00Z";
batchCard.setProposalState("applied");
assert.equal(batchCard.dataset.state, "applied");
assert.equal(hasUndoButton(batchCard), false);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"advisor.js renderProposalCard expiry test failed:\n{res.stderr}\n{res.stdout}"


def test_manifest_response_hashes_static_icons_and_rotates_on_change(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    icon_file = static_dir / "icon.svg"
    icon_file.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"></svg>\n', encoding="utf-8")
    manifest_file = static_dir / "manifest.json"
    manifest_file.write_text(
        json.dumps(
            {
                "name": "Demo App",
                "start_url": "/",
                "icons": [
                    {"src": "/static/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"},
                    {"src": "https://cdn.example.com/icon.png", "sizes": "192x192", "type": "image/png"},
                ],
            }
        ),
        encoding="utf-8",
    )

    app = FastAPI()
    static_url = mount_app_static(app, static_dir)

    @app.get("/manifest.json")
    def _manifest():
        return manifest_response(manifest_file, static_url)

    client = TestClient(app)
    r1 = client.get("/manifest.json")
    assert r1.status_code == 200
    assert "application/manifest+json" in r1.headers["content-type"]
    assert r1.headers["cache-control"] == "no-cache"
    assert r1.headers["x-content-type-options"] == "nosniff"
    doc1 = r1.json()
    src1 = doc1["icons"][0]["src"]
    assert src1.startswith("/static/v/") and src1.endswith("/icon.svg")
    assert doc1["icons"][1]["src"] == "https://cdn.example.com/icon.png"
    assert client.get(src1).status_code == 200

    # Updating icon.svg rotates the content-hashed manifest icon src automatically
    icon_file.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><circle cx="32" cy="32" r="16"/></svg>\n',
        encoding="utf-8",
    )
    os.utime(icon_file, ns=(icon_file.stat().st_atime_ns, icon_file.stat().st_mtime_ns + 10_000))
    r2 = client.get("/manifest.json")
    src2 = r2.json()["icons"][0]["src"]
    assert src2 != src1
    assert client.get(src2).status_code == 200


def test_motion_and_mobile_viewport_css_contracts() -> None:
    tokens_css = (UI_STATIC_DIR / "tokens.css").read_text(encoding="utf-8")
    base_css = (UI_STATIC_DIR / "base.css").read_text(encoding="utf-8")
    components_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    advisor_css = (UI_STATIC_DIR / "advisor.css").read_text(encoding="utf-8")

    # Motion & visualViewport tokens
    for tok in ("--dur-exit:", "--dur-reduced:", "--ease-standard:", "--ease-exit:", "--tb-vv-height:", "--tb-vv-bottom-inset:", "--tb-vv-offset-top:", "--tb-dialog-max-h:"):
        assert tok in tokens_css, f"Missing {tok} in tokens.css"

    # Base touch-action, scroll-padding & scroll-margin
    assert "touch-action: manipulation;" in base_css
    assert "scroll-padding-block-start:" in base_css
    assert "scroll-padding-block-end:" in base_css
    assert "scroll-margin-block:" in base_css

    # Zero full-page repaint skeleton shimmer; zero backdrop-filter animation on dialog::backdrop
    assert "background-attachment: fixed" not in components_css
    backdrop_match = re.search(r"dialog\.tb-dialog::backdrop,\s*dialog\.modal::backdrop\s*\{([^}]+)\}", components_css)
    assert backdrop_match is not None
    assert "transition-property: opacity, display, overlay;" in backdrop_match.group(1)

    # Suite popover keeps flex-direction: column and opaque instant-close on base rule (prevents
    # ghostly fade-in bleed-through and lingering behind modals or snapping to (0,0) on tab switch)
    suite_base_match = re.search(r"\.suite-popover\s*\{([^}]+)\}", components_css)
    assert suite_base_match is not None
    assert "flex-direction: column;" in suite_base_match.group(1)
    assert "pointer-events: none;" in suite_base_match.group(1)
    assert "opacity: 1;" in suite_base_match.group(1)
    assert "@supports not selector(:popover-open)" in components_css
    assert re.search(
        r"\.suite-popover:popover-open\s*\{\s*display:\s*flex;\s*\}",
        components_css,
    )
    fallback_pos_match = re.search(
        r"@supports not \(position-area: block-end\)\s*\{([\s\S]*?)\n  \}",
        components_css,
    )
    assert fallback_pos_match is not None
    assert ":popover-open" not in fallback_pos_match.group(1)

    # Constant-width chip dot, dialog size variants, disclosure, panel swap, progress & mobile bottom nav
    assert ".tb-chip::before" in components_css
    assert "dialog.tb-dialog-xl" in components_css
    assert "dialog.tb-dialog-full" in components_css
    assert "details.tb-disclosure::details-content" in components_css
    assert ".tb-panel-swap[data-tb-reveal]" in components_css
    assert ".tb-progress-fill" in components_css
    assert "transform: scaleX(var(--progress, 0));" in components_css
    assert ".tb-mobile-bottom-nav" in components_css
    assert ".tb-toast[data-closing]" in components_css
    assert "--tb-vv-bottom-inset" in components_css

    # Mobile advisor drawer uses composited translate/opacity & visual-viewport height
    assert "block-size: var(--tb-vv-height, 100dvh);" in advisor_css
    assert "inset-block-start: var(--tb-vv-offset-top, 0px);" in advisor_css
    assert "translate: -100% 0;" in advisor_css
    assert "overscroll-behavior: contain;" in advisor_css

    # Lab includes interactive-widget=resizes-content and SW precaches motion.js + url.js
    lab_client = TestClient(create_lab_app())
    assert "interactive-widget=resizes-content" in lab_client.get("/_toolbox/lab").text
    sw_body = sw_response("demo").body.decode("utf-8")
    assert "/motion.js" in sw_body
    assert "/url.js" in sw_body


def test_motion_js_primitives_runtime_behavior() -> None:
    motion_uri = (UI_STATIC_DIR / "motion.js").as_uri()
    script = f"""
import assert from "node:assert/strict";

const listeners = new Map();
const rootStyle = new Map();
const rootAttrs = new Map();

function makeListenerTarget() {{
  const map = new Map();
  return {{
    addEventListener(type, fn) {{
      if (!map.has(type)) map.set(type, new Set());
      map.get(type).add(fn);
    }},
    removeEventListener(type, fn) {{
      map.get(type)?.delete(fn);
    }},
    emit(type, evt = {{}}) {{
      for (const fn of map.get(type) || []) fn(evt);
    }},
  }};
}}

const vvTarget = makeListenerTarget();
const winTarget = makeListenerTarget();
const docTarget = makeListenerTarget();

let mockReducedMotion = false;
let mockFinePointer = false;
let mockActiveElement = null;

const visualViewport = {{
  height: 844,
  offsetTop: 0,
  scale: 1,
  addEventListener: vvTarget.addEventListener,
  removeEventListener: vvTarget.removeEventListener,
  emit: vvTarget.emit,
}};

globalThis.window = {{
  innerWidth: 390,
  innerHeight: 844,
  scrollX: 0,
  scrollY: 0,
  visualViewport,
  location: {{ hostname: "example.test" }},
  addEventListener: winTarget.addEventListener,
  removeEventListener: winTarget.removeEventListener,
  matchMedia: (q) => ({{
    get matches() {{
      if (q.includes("prefers-reduced-motion")) return mockReducedMotion;
      if (q.includes("pointer: fine")) return mockFinePointer;
      return false;
    }},
  }}),
  requestAnimationFrame: (cb) => setTimeout(() => cb(Date.now()), 0),
  cancelAnimationFrame: (id) => clearTimeout(id),
  setTimeout,
  clearTimeout,
}};

globalThis.document = {{
  documentElement: {{
    clientWidth: 390,
    clientHeight: 844,
    style: {{
      setProperty: (k, v) => rootStyle.set(k, String(v)),
      removeProperty: (k) => rootStyle.delete(k),
    }},
    setAttribute: (k, v) => rootAttrs.set(k, String(v)),
    removeAttribute: (k) => rootAttrs.delete(k),
    getAttribute: (k) => rootAttrs.get(k) ?? null,
  }},
  body: {{}},
  get activeElement() {{ return mockActiveElement; }},
  querySelectorAll: () => [],
  addEventListener: docTarget.addEventListener,
  removeEventListener: docTarget.removeEventListener,
}};

const {{
  animateExit,
  commitTransition,
  createQueryEpoch,
  focusIfFinePointer,
  initViewportSync,
  preserveViewportState,
  rafThrottle,
  scrollIntoViewSafe,
}} = await import({json.dumps(motion_uri)});

// 1. commitTransition: microtask batching, re-entrancy, and error isolation
const order = [];
const p1 = commitTransition(() => {{
  order.push("a");
  commitTransition(() => order.push("a-nested"));
}});
const p2 = commitTransition(() => {{
  order.push("b-throws");
  throw new Error("boom");
}});
const p3 = commitTransition(() => order.push("c"));
assert.deepEqual(await Promise.all([p1, p2, p3]), [true, false, true]);
assert.deepEqual(order, ["a", "a-nested", "b-throws", "c"]);

// 2. createQueryEpoch: monotonic epoch + AbortController
const qe = createQueryEpoch();
const q1 = qe.next();
assert.equal(q1.isCurrent(), true);
const q2 = qe.next();
assert.equal(q1.isCurrent(), false);
assert.equal(q1.signal.aborted, true);
assert.equal(q2.isCurrent(), true);
assert.equal(qe.isCurrent(q2.epoch), true);
qe.abort();
assert.equal(q2.isCurrent(), false);

// 3. focusIfFinePointer: skips on coarse touch, focuses with preventScroll on desktop
let focusedOpts = null;
const fakeInput = {{
  tagName: "INPUT",
  type: "text",
  focus: (opts) => {{ focusedOpts = opts; }},
}};
mockFinePointer = false;
assert.equal(focusIfFinePointer(fakeInput), false);
assert.equal(focusedOpts, null);
mockFinePointer = true;
assert.equal(focusIfFinePointer(fakeInput), true);
assert.deepEqual(focusedOpts, {{ preventScroll: true }});

// 4. scrollIntoViewSafe: downgrades smooth -> instant under reduced motion
let scrollArgs = null;
const fakeTarget = {{ scrollIntoView: (opts) => {{ scrollArgs = opts; }} }};
mockReducedMotion = false;
scrollIntoViewSafe(fakeTarget, {{ block: "center" }});
assert.equal(scrollArgs.behavior, "smooth");
mockReducedMotion = true;
scrollIntoViewSafe(fakeTarget, {{ block: "center" }});
assert.equal(scrollArgs.behavior, "instant");

// 5. animateExit: immediate when no animations; aborts if re-opened mid-exit
const exitAttrs = new Map();
let exitDone = 0;
const instantEl = {{
  setAttribute: (k, v) => exitAttrs.set(k, v),
  removeAttribute: (k) => exitAttrs.delete(k),
  hasAttribute: (k) => exitAttrs.has(k),
  getAnimations: () => [],
}};
await animateExit(instantEl, () => {{ exitDone += 1; }});
assert.equal(exitDone, 1);
assert.equal(exitAttrs.has("data-closing"), false);

let finishAnim;
const animPromise = new Promise((r) => {{ finishAnim = r; }});
let reopenedDone = 0;
const reopeningEl = {{
  setAttribute: (k, v) => exitAttrs.set(k, v),
  removeAttribute: (k) => exitAttrs.delete(k),
  hasAttribute: (k) => exitAttrs.has(k),
  getAnimations: () => [{{ finished: animPromise }}],
}};
const exitP = animateExit(reopeningEl, () => {{ reopenedDone += 1; }}, {{ timeoutMs: 500 }});
// Simulate re-open removing data-closing before animation finishes
reopeningEl.removeAttribute("data-closing");
finishAnim();
assert.equal(await exitP, false);
assert.equal(reopenedDone, 0);

// 6. initViewportSync: desktop resize safety + iOS pan-bounce immunity + pinch-zoom guard + Android resizes-content
mockFinePointer = true;
const vp = initViewportSync();
assert.equal(vp.getState().kbOpen, false);
assert.equal(rootStyle.get("--tb-vv-height"), "844px");
assert.equal(rootStyle.get("--tb-vv-bottom-inset"), "0px");

// Desktop window resized shorter while unfocused, then input focused -> MUST NOT latch kbOpen!
window.innerHeight = 620;
visualViewport.height = 620;
vp.sync();
mockActiveElement = fakeInput;
vp.sync();
assert.equal(vp.getState().kbOpen, false);
assert.equal(rootAttrs.has("data-kb-open"), false);

// Desktop window resized shorter while input already focused -> still MUST NOT latch kbOpen!
window.innerHeight = 460;
visualViewport.height = 460;
vp.sync();
assert.equal(vp.getState().kbOpen, false);

// Reset to coarse touch mobile viewport
mockActiveElement = null;
mockFinePointer = false;
window.innerHeight = 844;
visualViewport.height = 844;
visualViewport.offsetTop = 0;
vp.sync();

// iOS Safari opens keyboard (layoutH stays 844, vv.height shrinks to 500)
mockActiveElement = fakeInput;
visualViewport.height = 500;
visualViewport.offsetTop = 0;
vp.sync();
assert.equal(vp.getState().kbOpen, true);
assert.equal(rootAttrs.get("data-kb-open"), "true");
assert.equal(rootStyle.get("--tb-vv-bottom-inset"), "344px");

// iOS Safari pans visual viewport (vv.offsetTop = 320) -> kbOpen MUST stay true (no pan-bounce!)
visualViewport.offsetTop = 320;
vp.sync();
assert.equal(vp.getState().kbOpen, true);
assert.equal(rootAttrs.get("data-kb-open"), "true");
assert.equal(rootStyle.get("--tb-vv-offset-top"), "320px");

// Pinch-zoom (vv.scale = 1.5) -> ignored completely
visualViewport.scale = 1.5;
visualViewport.height = 300;
vp.sync();
assert.equal(rootStyle.get("--tb-vv-height"), "500px");

// Keyboard closes on iOS -> returns to closed state
visualViewport.scale = 1;
visualViewport.height = 844;
visualViewport.offsetTop = 0;
mockActiveElement = null;
vp.sync();
assert.equal(vp.getState().kbOpen, false);
assert.equal(rootAttrs.has("data-kb-open"), false);

// Android Chrome with interactive-widget=resizes-content (layoutH AND vv.height both shrink to 520)
mockActiveElement = fakeInput;
window.innerHeight = 520;
visualViewport.height = 520;
vp.sync();
assert.equal(vp.getState().kbOpen, true);
assert.equal(rootStyle.get("--tb-vv-bottom-inset"), "0px");
vp.destroy();

// 7. preserveViewportState: restores scroll offsets and focus across DOM rebuild
const scroller = {{
  scrollTop: 240,
  scrollLeft: 12,
  scrollHeight: 1200,
  clientHeight: 400,
  scrollWidth: 600,
  clientWidth: 400,
  contains: () => true,
  querySelector: () => replacementBtn,
}};
let restoredFocus = false;
const replacementBtn = {{ focus: (opts) => {{ restoredFocus = opts?.preventScroll === true; }} }};
mockActiveElement = {{ id: "row-btn-4", isConnected: true }};
preserveViewportState(scroller, () => {{
  mockActiveElement.isConnected = false;
  scroller.scrollTop = 0;
  scroller.scrollLeft = 0;
}});
assert.equal(scroller.scrollTop, 240);
assert.equal(scroller.scrollLeft, 12);
assert.equal(restoredFocus, true);

// 8. rafThrottle: coalesces multiple calls into one
let calls = [];
const throttled = rafThrottle((x) => calls.push(x));
throttled(1);
throttled(2);
throttled(3);
throttled.flush();
assert.deepEqual(calls, [3]);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"motion.js runtime test failed:\n{res.stderr}\n{res.stdout}"


def test_url_js_safe_http_url_and_deduplicated_consumers() -> None:
    url_uri = (UI_STATIC_DIR / "url.js").as_uri()
    ui_uri = (UI_STATIC_DIR / "ui.js").as_uri()
    markdown_uri = (UI_STATIC_DIR / "markdown.js").as_uri()
    suite_uri = (UI_STATIC_DIR / "suite.js").as_uri()
    script = f"""
import assert from "node:assert/strict";

class MiniEl {{
  constructor(tag) {{
    this.tagName = String(tag).toUpperCase();
    this.className = "";
    this.textContent = "";
    this.href = "";
    this.target = "";
    this.rel = "";
    this.children = [];
    this.dataset = {{}};
    this.attributes = new Map();
    this.style = {{ setProperty() {{}}, removeProperty() {{}} }};
    this.classList = {{ add() {{}}, remove() {{}}, contains: () => false }};
  }}
  setAttribute(k, v) {{ this.attributes.set(k, String(v)); }}
  setAttributeNS(_ns, k, v) {{ this.attributes.set(k, String(v)); }}
  getAttribute(k) {{ return this.attributes.get(k) ?? null; }}
  removeAttribute(k) {{ this.attributes.delete(k); }}
  append(...nodes) {{ this.children.push(...nodes); }}
  replaceChildren(...nodes) {{ this.children = [...nodes]; }}
  addEventListener() {{}}
  removeEventListener() {{}}
  findAll(pred, acc = []) {{
    if (pred(this)) acc.push(this);
    for (const c of this.children) c?.findAll?.(pred, acc);
    return acc;
  }}
}}

globalThis.window = {{
  location: {{ origin: "https://toolbox.example.test", hostname: "toolbox.example.test" }},
  innerWidth: 1280,
  addEventListener() {{}},
  removeEventListener() {{}},
  matchMedia: () => ({{ matches: false }}),
}};
globalThis.document = {{
  createElement: (tag) => new MiniEl(tag),
  createElementNS: (_ns, tag) => new MiniEl(tag),
  createTextNode: (text) => ({{ nodeType: 3, textContent: String(text) }}),
  createDocumentFragment: () => new MiniEl("#fragment"),
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener() {{}},
  removeEventListener() {{}},
}};

const {{ safeHttpUrl }} = await import({json.dumps(url_uri)});
const uiMod = await import({json.dumps(ui_uri)});
assert.equal(uiMod.safeHttpUrl, safeHttpUrl, "ui.js must re-export safeHttpUrl from url.js");

// Valid HTTP(S) URLs
assert.equal(safeHttpUrl("https://example.com/path?a=1#h"), "https://example.com/path?a=1#h");
assert.equal(safeHttpUrl("http://127.0.0.1:8080/healthz"), "http://127.0.0.1:8080/healthz");

// Disallowed schemes, control chars, protocol-relative, empty & malformed
for (const bad of [
  "",
  "   ",
  null,
  undefined,
  "javascript:alert(1)",
  "JAVASCRIPT:alert(1)",
  "java\\tscript:alert(1)",
  "data:text/html,<script>alert(1)</script>",
  "vbscript:msgbox(1)",
  "file:///etc/passwd",
  "blob:https://example.com/uuid",
  "//evil.example.test/steal",
  "https://example.com/bad\\nline",
  "not a url",
  "/relative/path",
]) {{
  assert.equal(safeHttpUrl(bad), "", `Expected empty string for ${{JSON.stringify(bad)}}`);
}}

// allowRelative: true resolves relative paths cleanly while rejecting unsafe schemes and protocol-relative URLs
assert.equal(
  safeHttpUrl("/orgs/42?tab=grants", {{ allowRelative: true }}),
  "https://toolbox.example.test/orgs/42?tab=grants",
);
assert.equal(safeHttpUrl("javascript:alert(1)", {{ allowRelative: true }}), "");
assert.equal(safeHttpUrl("data:text/plain,hi", {{ allowRelative: true }}), "");
assert.equal(safeHttpUrl("//evil.example.test/path", {{ allowRelative: true }}), "");

// blockedHosts rejects exact host and subdomains without substring false positives
const opts = {{ blockedHosts: ["vertexaisearch.cloud.google.com", "blocked.test"] }};
assert.equal(safeHttpUrl("https://vertexaisearch.cloud.google.com/grounding", opts), "");
assert.equal(safeHttpUrl("https://sub.blocked.test/page", opts), "");
assert.equal(safeHttpUrl("https://BLOCKED.TEST./page", opts), "");
assert.equal(safeHttpUrl("https://notblocked.test/page", opts), "https://notblocked.test/page");

// markdown.js delegates link sanitization to safeHttpUrl
const {{ renderMarkdown }} = await import({json.dumps(markdown_uri)});
const mdHost = new MiniEl("div");
renderMarkdown(mdHost, "[Good](https://example.com/ok) [Rel](/docs) [Bad](javascript:alert(1)) [Data](data:text/html,x)");
const links = mdHost.findAll((n) => n.tagName === "A");
assert.equal(links.length, 2);
assert.equal(links[0].href, "https://example.com/ok");
assert.equal(links[1].href, "https://toolbox.example.test/docs");

// suite.js delegates href sanitization to safeHttpUrl and omits Wake Hub / Manage Allowlists links
const {{ initSuiteSwitcher }} = await import({json.dumps(suite_uri)});
const btn = new MiniEl("button");
const pop = new MiniEl("nav");
const suiteCtrl = initSuiteSwitcher({{ button: btn, popover: pop }});
suiteCtrl.render({{
  wake_origin: "https://wake.example.test",
  is_admin: true,
  suite_apps: [
    {{ key: "ok", name: "Good App", url: "https://good.example.test/" }},
    {{ key: "bad", name: "Bad App", url: "javascript:alert(2)" }},
  ],
}});
const suiteLinks = pop.findAll((n) => n.tagName === "A");
assert.equal(suiteLinks.length, 2, "Suite switcher must render only suite app tiles (no Wake Hub/Allowlists links)");
assert.equal(suiteLinks[0].href, "https://good.example.test/");
assert.equal(suiteLinks[1].href, "#");
suiteCtrl.destroy();
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"url.js / consumer sanitization test failed:\n{res.stderr}\n{res.stdout}"


def test_sw_response_declarative_config_extra_file_and_exclusion(tmp_path: Path) -> None:
    from toolbox_core.ui import app_static_asset_urls

    app_static = tmp_path / "static"
    (app_static / "js").mkdir(parents=True)
    (app_static / "app.js").write_text("export const x = 1;\n", encoding="utf-8")
    (app_static / "js" / "mod.js").write_text("export const y = 2;\n", encoding="utf-8")
    (app_static / "icon.svg").write_text("<svg></svg>\n", encoding="utf-8")
    (app_static / "icon-192.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    sw_extra = app_static / "sw-extra.js"
    sw_extra.write_text(
        'const CUSTOM_CACHE = "demo-custom-v1";\n'
        'self.__TOOLBOX_SW__.extraFetchHandler = () => false;\n',
        encoding="utf-8",
    )
    outside = tmp_path / "outside.js"
    outside.write_text('self.__TOOLBOX_SW__.offlineMessage = "external";\n', encoding="utf-8")

    # 1. app_static_asset_urls includes .js/.css/.svg/.png and excludes sw.js and sw-extra.js by default
    urls = app_static_asset_urls(app_static, lambda rel: f"/static/v/abc/{rel}")
    assert "/static/v/abc/app.js" in urls
    assert "/static/v/abc/js/mod.js" in urls
    assert "/static/v/abc/icon.svg" in urls
    assert "/static/v/abc/icon-192.png" in urls
    assert not any(u.endswith("/sw-extra.js") for u in urls)

    # 2. Declarative sw_* config emits directly into self.__TOOLBOX_SW__ JSON and rotates SHELL_CACHE
    r_decl = sw_response(
        "demo",
        app_static_dir=app_static,
        sw_cacheable_api_paths=["/api/items", "/api/profile"],
        sw_offline_header="X-Demo-Offline",
        sw_extra_keep_caches=["demo-media-v1"],
        static_url=lambda rel: f"/static/v/abc/{rel}",
        auto_precache_static=True,
    )
    body_decl = bytes(r_decl.body).decode("utf-8")
    m_cfg = re.search(r"self\.__TOOLBOX_SW__ = (\{[\s\S]*?\n\});", body_decl)
    assert m_cfg is not None
    cfg_decl = json.loads(m_cfg.group(1))
    assert cfg_decl["cacheableApiPaths"] == ["/api/items", "/api/profile"]
    assert cfg_decl["offlineHeader"] == "X-Demo-Offline"
    assert cfg_decl["extraKeepCaches"] == ["demo-media-v1"]
    assert not any(u.endswith("/sw-extra.js") for u in cfg_decl["extraPrecache"])

    r_decl_changed = sw_response(
        "demo",
        app_static_dir=app_static,
        sw_cacheable_api_paths=["/api/items"],
        sw_offline_header="X-Demo-Offline",
        sw_extra_keep_caches=["demo-media-v1"],
        static_url=lambda rel: f"/static/v/abc/{rel}",
        auto_precache_static=True,
    )
    m_shell_1 = re.search(r'const SHELL_CACHE = "([^"]+)";', body_decl)
    m_shell_2 = re.search(r'const SHELL_CACHE = "([^"]+)";', bytes(r_decl_changed.body).decode("utf-8"))
    assert m_shell_1 is not None and m_shell_2 is not None
    assert m_shell_1.group(1) != m_shell_2.group(1)

    # 3. extra_sw_routes_file resolves relative to app_static_dir and stays compatible with extra_routes_js
    r_file = sw_response(
        "demo",
        app_static_dir=app_static,
        extra_sw_routes_file="sw-extra.js",
        extra_routes_js='self.__TOOLBOX_SW__.offlineMessage = "inline-fallback";',
    )
    body_file = bytes(r_file.body).decode("utf-8")
    assert 'const CUSTOM_CACHE = "demo-custom-v1";' in body_file
    assert 'self.__TOOLBOX_SW__.offlineMessage = "inline-fallback";' in body_file
    gen_sw = tmp_path / "gen_sw.js"
    gen_sw.write_text(body_file, encoding="utf-8")
    assert subprocess.run(["node", "--check", str(gen_sw)], capture_output=True, text=True).returncode == 0

    # 4. Absolute Path is accepted for extra_sw_routes_file
    r_abs = sw_response("demo", extra_sw_routes_file=outside)
    assert 'self.__TOOLBOX_SW__.offlineMessage = "external";' in bytes(r_abs.body).decode("utf-8")

    # 5. Path-traversal, symlink escape, missing static_dir, and missing file are rejected
    for bad in ("../outside.js", "js/../../outside.js", "sub\\sw-extra.js", "sw-extra.js\x00"):
        with pytest.raises(ValueError):
            sw_response("demo", app_static_dir=app_static, extra_sw_routes_file=bad)

    link_escape = app_static / "escape-link.js"
    link_escape.symlink_to(outside)
    with pytest.raises(ValueError, match="escapes"):
        sw_response("demo", app_static_dir=app_static, extra_sw_routes_file="escape-link.js")

    with pytest.raises(ValueError, match="app_static_dir"):
        sw_response("demo", extra_sw_routes_file="sw-extra.js")

    with pytest.raises(FileNotFoundError):
        sw_response("demo", app_static_dir=app_static, extra_sw_routes_file="does-not-exist.js")


def test_phase0_core_css_tokens_wcag_and_manifest_contracts() -> None:
    tokens_css = (UI_STATIC_DIR / "tokens.css").read_text(encoding="utf-8")
    base_css = (UI_STATIC_DIR / "base.css").read_text(encoding="utf-8")
    components_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    manifest = json.loads((UI_STATIC_DIR / "manifest.json").read_text(encoding="utf-8"))

    # CORE-1: print-sheet utility kit & section isolator in base.css
    for needle in (
        "@page",
        "print-color-adjust: exact;",
        ".tb-print-sheet",
        ".tb-print-only",
        ".tb-no-print",
        ".tb-print-keep",
        "break-inside: avoid;",
        ".tb-print-header",
        ".tb-print-cols-2",
        ".tb-print-cols-2-fold",
        'body[data-tb-printing-section="true"]',
        'data-tb-print-target="true"',
        'data-tb-print-ancestor="true"',
    ):
        assert needle in base_css, f"Missing CORE-1 print rule {needle!r} in base.css"

    # CORE-2: accessible sortable table headers in components.css
    for needle in (
        "thead th:has(> .tb-sort-btn)",
        ".tb-sort-btn",
        'th[aria-sort="ascending"] > .tb-sort-btn',
        'th[aria-sort="descending"] > .tb-sort-btn',
        ".tb-sort-icon",
        "min-block-size: max(32px, var(--target-size));",
        "thead th.num > .tb-sort-btn",
    ):
        assert needle in components_css, f"Missing CORE-2 sortable rule {needle!r} in components.css"

    # CORE-4: categorical series tokens (WCAG AA >= 4.5:1 on light & dark surfaces) + micro-viz/compare/copy/kbd
    def _lum(hex_color: str) -> float:
        h = hex_color.lstrip("#")
        r, g, b = (int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

        def _lin(c: float) -> float:
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

        return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)

    def _contrast(a: str, b: str) -> float:
        la, lb = sorted((_lum(a), _lum(b)), reverse=True)
        return (la + 0.05) / (lb + 0.05)

    for tok in (
        "--tb-series-1",
        "--tb-series-2",
        "--tb-series-3",
        "--tb-series-4",
        "--tb-series-5",
        "--tb-series-6",
        "--tb-viz-done",
    ):
        m_l = re.search(rf"{re.escape(tok)}-light:\s*(#[0-9a-fA-F]{{6}});", tokens_css)
        m_d = re.search(rf"{re.escape(tok)}-dark:\s*(#[0-9a-fA-F]{{6}});", tokens_css)
        assert m_l is not None and m_d is not None, f"Missing light/dark hex for {tok}"
        assert _contrast(m_l.group(1), "#ffffff") >= 4.5, f"{tok} light fails WCAG AA on --surface"
        assert _contrast(m_l.group(1), "#f8f7f4") >= 4.5, f"{tok} light fails WCAG AA on --bg"
        assert _contrast(m_d.group(1), "#1b1e23") >= 4.5, f"{tok} dark fails WCAG AA on --surface"
        assert _contrast(m_d.group(1), "#232830") >= 4.5, f"{tok} dark fails WCAG AA on --surface-2"
        assert f"{tok}: light-dark(" in tokens_css
    assert "--tb-viz-track:" in tokens_css

    for needle in (
        ".tb-delta-pos",
        ".tb-delta-neg",
        ".tb-delta-flat",
        ".tb-stacked-bar",
        ".tb-stacked-seg",
        ".tb-compare-matrix",
        "container-name: tb-compare;",
        "@container tb-compare (max-width: 560px)",
        ".tb-copy-chip",
        "min-block-size: 44px;",
        ".tb-kbd-hint",
        "@media (pointer: coarse), (max-width: 640px)",
    ):
        assert needle in components_css, f"Missing CORE-4 rule {needle!r} in components.css"

    # Manifest reflects all Phase 0 tokens, atom classes, and ui.js exports
    assert "--tb-series-1" in manifest["tokens"]["viz"]
    assert "--tb-series-6" in manifest["tokens"]["viz"]
    assert "--tb-viz-done" in manifest["tokens"]["viz"]
    assert "--tb-viz-track" in manifest["tokens"]["viz"]
    assert ".tb-print-sheet" in manifest["atom_classes"]["print"]
    assert ".tb-print-cols-2-fold" in manifest["atom_classes"]["print"]
    assert ".tb-sort-btn" in manifest["atom_classes"]["tables_and_states"]
    assert ".tb-compare-matrix" in manifest["atom_classes"]["micro_viz_and_utilities"]
    assert ".tb-copy-chip" in manifest["atom_classes"]["micro_viz_and_utilities"]
    assert ".tb-kbd-hint" in manifest["atom_classes"]["micro_viz_and_utilities"]
    for fn_name in ("printSection", "wireSortableTable", "sortRows", "wireCopyButtons"):
        assert fn_name in manifest["js_modules"]["ui.js"]


def test_phase0_ui_js_print_sort_and_copy_runtime_behavior() -> None:
    ui_uri = (UI_STATIC_DIR / "ui.js").as_uri()
    script = f"""
import assert from "node:assert/strict";

class MiniNode {{
  constructor(tag) {{
    this.tagName = String(tag).toUpperCase();
    this.id = "";
    this.className = "";
    this.dataset = {{}};
    this.attributes = new Map();
    this.children = [];
    this.parentElement = null;
    this.parentNode = null;
    this.listeners = new Map();
    this.style = {{ setProperty() {{}}, removeProperty() {{}} }};
    this._text = "";
    this.isConnected = true;
    this.disabled = false;
  }}
  get textContent() {{
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map((c) => c.textContent || "").join("");
  }}
  set textContent(v) {{
    this._text = String(v);
    this.children = [];
  }}
  get classList() {{
    const self = this;
    return {{
      contains(cls) {{ return self.className.split(/\\s+/).includes(cls); }},
      add(cls) {{ if (!this.contains(cls)) self.className = (self.className + " " + cls).trim(); }},
      remove(cls) {{ self.className = self.className.split(/\\s+/).filter((c) => c && c !== cls).join(" "); }},
    }};
  }}
  get nextElementSibling() {{
    if (!this.parentElement) return null;
    const idx = this.parentElement.children.indexOf(this);
    return idx >= 0 ? this.parentElement.children[idx + 1] || null : null;
  }}
  setAttribute(k, v) {{
    const s = String(v);
    this.attributes.set(k, s);
    if (k === "id") this.id = s;
    if (k === "class") this.className = s;
    if (k.startsWith("data-")) {{
      const prop = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      this.dataset[prop] = s;
    }}
  }}
  getAttribute(k) {{
    if (k === "class") return this.className;
    if (k === "id") return this.id || null;
    return this.attributes.has(k) ? this.attributes.get(k) : null;
  }}
  hasAttribute(k) {{ return this.attributes.has(k); }}
  removeAttribute(k) {{
    this.attributes.delete(k);
    if (k.startsWith("data-")) {{
      const prop = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      delete this.dataset[prop];
    }}
  }}
  append(...nodes) {{
    for (const n of nodes) {{
      if (!n || typeof n !== "object") continue;
      if (n.parentElement) n.remove();
      n.parentElement = this;
      n.parentNode = this;
      this.children.push(n);
    }}
  }}
  prepend(...nodes) {{
    for (const n of [...nodes].reverse()) {{
      if (!n || typeof n !== "object") continue;
      if (n.parentElement) n.remove();
      n.parentElement = this;
      n.parentNode = this;
      this.children.unshift(n);
    }}
  }}
  replaceChild(next, prev) {{
    const idx = this.children.indexOf(prev);
    if (idx < 0) return;
    prev.parentElement = null;
    prev.parentNode = null;
    next.parentElement = this;
    next.parentNode = this;
    this.children[idx] = next;
  }}
  moveBefore(node, before) {{
    const cur = this.children.indexOf(node);
    if (cur >= 0) this.children.splice(cur, 1);
    node.parentElement = this;
    node.parentNode = this;
    if (before === null) {{
      this.children.push(node);
    }} else {{
      const idx = this.children.indexOf(before);
      this.children.splice(idx >= 0 ? idx : this.children.length, 0, node);
    }}
  }}
  remove() {{
    if (!this.parentElement) return;
    const idx = this.parentElement.children.indexOf(this);
    if (idx >= 0) this.parentElement.children.splice(idx, 1);
    this.parentElement = null;
    this.parentNode = null;
  }}
  contains(node) {{
    if (node === this) return true;
    return this.children.some((c) => c.contains?.(node));
  }}
  matches(sel) {{
    return sel.split(",").map((s) => s.trim()).some((part) => {{
      if (part.startsWith("#")) return this.id === part.slice(1);
      if (part.includes(" > ")) {{
        const [pSel, cSel] = part.split(" > ").map((x) => x.trim());
        return Boolean(this.parentElement?.matches(pSel)) && this.matches(cSel);
      }}
      const attrMatch = part.match(/^([a-z0-9_-]*)?(\\.[a-z0-9_-]+)?(?:\\[([^\\]=]+)(?:=['"]?([^'"\\]]+)['"]?)?\\])?$/i);
      if (!attrMatch) return false;
      const [, tag, cls, attrK, attrV] = attrMatch;
      if (tag && this.tagName !== tag.toUpperCase()) return false;
      if (cls && !this.classList.contains(cls.slice(1))) return false;
      if (attrK) {{
        if (!this.hasAttribute(attrK)) return false;
        if (attrV !== undefined && this.getAttribute(attrK) !== attrV) return false;
      }}
      return true;
    }});
  }}
  closest(sel) {{
    let cur = this;
    while (cur) {{
      if (cur.matches(sel)) return cur;
      cur = cur.parentElement;
    }}
    return null;
  }}
  querySelectorAll(sel) {{
    const out = [];
    const walk = (node) => {{
      for (const c of node.children) {{
        if (c.matches?.(sel)) out.push(c);
        walk(c);
      }}
    }};
    walk(this);
    return out;
  }}
  querySelector(sel) {{ return this.querySelectorAll(sel)[0] || null; }}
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
  dispatch(type, ev = {{}}) {{
    const event = {{ defaultPrevented: false, target: this, ...ev }};
    let cur = this;
    while (cur) {{
      for (const fn of [...(cur.listeners.get(type) || [])]) fn(event);
      cur = cur.parentElement;
    }}
  }}
}}

const winListeners = new Map();
const docListeners = new Map();
const body = new MiniNode("body");
const docEl = new MiniNode("html");
docEl.append(body);
let printCalls = 0;
let throwOnPrint = false;
const ariaAnnouncements = [];
let copiedValues = [];
let failCopy = false;

globalThis.Element = MiniNode;
globalThis.HTMLElement = MiniNode;
globalThis.HTMLButtonElement = class extends MiniNode {{}};
globalThis.window = {{
  innerWidth: 1280,
  location: {{ origin: "https://toolbox.example.test", hostname: "toolbox.example.test" }},
  addEventListener(t, fn) {{
    if (!winListeners.has(t)) winListeners.set(t, []);
    winListeners.get(t).push(fn);
  }},
  removeEventListener(t, fn) {{
    const arr = winListeners.get(t);
    if (!arr) return;
    const i = arr.indexOf(fn);
    if (i >= 0) arr.splice(i, 1);
  }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  print() {{
    printCalls += 1;
    if (throwOnPrint) throw new Error("print blocked");
  }},
  setTimeout,
  clearTimeout,
}};
globalThis.document = {{
  title: "Original Title",
  documentElement: docEl,
  body,
  activeElement: null,
  ariaNotify(msg) {{ ariaAnnouncements.push(msg); }},
  createElement: (tag) => new MiniNode(tag),
  createElementNS: (_ns, tag) => new MiniNode(tag),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
  addEventListener(t, fn) {{
    if (!docListeners.has(t)) docListeners.set(t, []);
    docListeners.get(t).push(fn);
  }},
  removeEventListener(t, fn) {{
    const arr = docListeners.get(t);
    if (!arr) return;
    const i = arr.indexOf(fn);
    if (i >= 0) arr.splice(i, 1);
  }},
}};
Object.defineProperty(globalThis, "navigator", {{
  configurable: true,
  value: {{
    clipboard: {{
      async writeText(val) {{
        if (failCopy) throw new Error("denied");
        copiedValues.push(val);
      }},
    }},
  }},
}});

const {{ printSection, sortRows, wireSortableTable, wireCopyButtons }} = await import({json.dumps(ui_uri)});

// --- CORE-1: printSection() ---
assert.equal(printSection("#nonexistent"), false);
assert.equal(body.hasAttribute("data-tb-printing-section"), false);

const shell = new MiniNode("div");
const sheet = new MiniNode("section");
sheet.setAttribute("id", "pocket-sheet");
shell.append(sheet);
body.append(shell);

assert.equal(printSection("#pocket-sheet", {{ title: "Kyoto Bifold", fallbackMs: 5000 }}), true);
assert.equal(printCalls, 1);
assert.equal(body.getAttribute("data-tb-printing-section"), "true");
assert.equal(sheet.getAttribute("data-tb-print-target"), "true");
assert.equal(shell.getAttribute("data-tb-print-ancestor"), "true");
assert.equal(document.title, "Kyoto Bifold");

// Trigger afterprint -> restores DOM & title cleanly
for (const fn of [...(winListeners.get("afterprint") || [])]) fn();
assert.equal(body.hasAttribute("data-tb-printing-section"), false);
assert.equal(sheet.hasAttribute("data-tb-print-target"), false);
assert.equal(shell.hasAttribute("data-tb-print-ancestor"), false);
assert.equal(document.title, "Original Title");

// Fallback timer cleans up even if afterprint never fires
assert.equal(printSection(sheet, {{ fallbackMs: 20 }}), true);
assert.equal(body.getAttribute("data-tb-printing-section"), "true");
await new Promise((r) => setTimeout(r, 45));
assert.equal(body.hasAttribute("data-tb-printing-section"), false);

// Exception during window.print() restores state immediately
throwOnPrint = true;
assert.equal(printSection(sheet), false);
assert.equal(body.hasAttribute("data-tb-printing-section"), false);
throwOnPrint = false;

// --- CORE-2: sortRows() & wireSortableTable() ---
const objs = [
  {{ name: "Item 10", val: "$120", dt: "2026-03-01" }},
  {{ name: "Item 2", val: null, dt: "2026-01-15" }},
  {{ name: "item 1", val: "$45.50", dt: "2026-02-10" }},
];
const byName = sortRows(objs, {{ key: "name", type: "text", direction: "ascending" }});
assert.deepEqual(byName.map((x) => x.name), ["item 1", "Item 2", "Item 10"]);
assert.equal(objs[0].name, "Item 10", "sortRows must not mutate caller array");

// Missing numeric values always stay at the bottom in both asc & desc
const byValAsc = sortRows(objs, {{ key: "val", type: "number", direction: "ascending" }});
assert.deepEqual(byValAsc.map((x) => x.val), ["$45.50", "$120", null]);
const byValDesc = sortRows(objs, {{ key: "val", type: "number", direction: "descending" }});
assert.deepEqual(byValDesc.map((x) => x.val), ["$120", "$45.50", null]);

const byDate = sortRows(objs, {{ key: "dt", type: "date", direction: "ascending" }});
assert.deepEqual(byDate.map((x) => x.dt), ["2026-01-15", "2026-02-10", "2026-03-01"]);

// DOM table wiring with moveBefore + aria-sort + tbIcon injection
const table = new MiniNode("table");
const thead = new MiniNode("thead");
const headTr = new MiniNode("tr");
const thName = new MiniNode("th");
thName.setAttribute("data-sort-key", "name");
thName.cellIndex = 0;
const btnName = new MiniNode("button");
btnName.className = "tb-sort-btn";
btnName.textContent = "Name";
thName.append(btnName);

const thAmt = new MiniNode("th");
thAmt.className = "num";
thAmt.setAttribute("data-sort-key", "amount");
thAmt.cellIndex = 1;
const btnAmt = new MiniNode("button");
btnAmt.className = "tb-sort-btn";
btnAmt.textContent = "Amount";
thAmt.append(btnAmt);

headTr.append(thName, thAmt);
thead.append(headTr);

const tbody = new MiniNode("tbody");
function makeRow(label, amt) {{
  const tr = new MiniNode("tr");
  const c0 = new MiniNode("td");
  c0.textContent = label;
  const c1 = new MiniNode("td");
  c1.setAttribute("data-sort-value", String(amt));
  c1.textContent = "$" + amt;
  tr.append(c0, c1);
  tr.cells = [c0, c1];
  return tr;
}}
const rB = makeRow("Beta", 500);
const rA = makeRow("Alpha", 1200);
const rC = makeRow("Gamma", 75);
tbody.append(rB, rA, rC);
Object.defineProperty(tbody, "rows", {{ get: () => tbody.children }});
table.tHead = thead;
table.tBodies = [tbody];
table.append(thead, tbody);
body.append(table);

let moveBeforeCalls = 0;
const origMoveBefore = tbody.moveBefore.bind(tbody);
tbody.moveBefore = (n, b) => {{ moveBeforeCalls += 1; origMoveBefore(n, b); }};

const sortCtrl = wireSortableTable(table);
assert.equal(thName.getAttribute("aria-sort"), "none");
assert.equal(thAmt.getAttribute("aria-sort"), "none");
assert.equal(btnName.getAttribute("aria-description"), "Sortable");
assert.ok(btnName.querySelector(".tb-sort-icon"), "Must inject tbIcon chevron-down");

// Click Name -> ascending
btnName.dispatch("click");
assert.equal(thName.getAttribute("aria-sort"), "ascending");
assert.equal(thAmt.getAttribute("aria-sort"), "none");
assert.deepEqual(tbody.children, [rA, rB, rC]);
assert.ok(moveBeforeCalls >= 3);
assert.match(ariaAnnouncements.at(-1), /Sorted by Name, ascending/);

// Click Name again -> descending
btnName.dispatch("click");
assert.equal(thName.getAttribute("aria-sort"), "descending");
assert.deepEqual(tbody.children, [rC, rB, rA]);

// Programmatic sortBy numeric column -> switches aria-sort and sorts numerically
assert.equal(sortCtrl.sortBy("amount", "ascending"), true);
assert.equal(thName.getAttribute("aria-sort"), "none");
assert.equal(thAmt.getAttribute("aria-sort"), "ascending");
assert.deepEqual(tbody.children, [rC, rB, rA]);
assert.deepEqual(sortCtrl.getState(), {{ key: "amount", colIndex: 1, direction: "ascending" }});
sortCtrl.destroy();

// --- CORE-4: wireCopyButtons() ---
const copyWrap = new MiniNode("div");
const copyBtn = new MiniNode("button");
copyBtn.className = "tb-copy-chip";
copyBtn.setAttribute("data-copy", "94-1234567");
copyBtn.setAttribute("data-copy-label", "EIN");
const lblSpan = new MiniNode("span");
lblSpan.textContent = "94-1234567";
copyBtn.append(lblSpan);
const statusSpan = new MiniNode("span");
statusSpan.className = "tb-copy-status";
statusSpan.setAttribute("role", "status");
copyWrap.append(copyBtn, statusSpan);

const targetEl = new MiniNode("code");
targetEl.setAttribute("id", "ein-code");
targetEl.textContent = "88-7654321";
const targetCopyBtn = new MiniNode("button");
targetCopyBtn.className = "tb-copy-chip";
targetCopyBtn.setAttribute("data-copy-target", "#ein-code");
copyWrap.append(targetEl, targetCopyBtn);
body.append(copyWrap);

const copyEvents = [];
const copyCtrl = wireCopyButtons(copyWrap, {{
  resetMs: 220,
  onCopied: (text) => copyEvents.push(text),
}});
assert.ok(copyBtn.querySelector("svg.ui-icon"), "wireCopyButtons must prepend copy SVG icon");

copyBtn.dispatch("click");
await new Promise((r) => setTimeout(r, 15));
assert.deepEqual(copiedValues, ["94-1234567"]);
assert.deepEqual(copyEvents, ["94-1234567"]);
assert.equal(copyBtn.getAttribute("data-copied"), "true");
assert.equal(copyBtn.disabled, false, "Copy button must never be disabled during feedback");
assert.equal(statusSpan.textContent, "Copied EIN");
const iconUse = copyBtn.querySelector("use");
assert.ok(iconUse && iconUse.getAttribute("href").includes("#tb-icon-check"));

// Repeat click appends NBSP for VoiceOver re-announcement
copyBtn.dispatch("click");
await new Promise((r) => setTimeout(r, 15));
assert.equal(statusSpan.textContent, "Copied EIN\\u00a0");

// Wait for reset timer
await new Promise((r) => setTimeout(r, 250));
assert.equal(copyBtn.hasAttribute("data-copied"), false);
assert.equal(statusSpan.textContent, "");
assert.ok(copyBtn.querySelector("use").getAttribute("href").includes("#tb-icon-copy"));

// data-copy-target resolves element text
targetCopyBtn.dispatch("click");
await new Promise((r) => setTimeout(r, 15));
assert.equal(copiedValues.at(-1), "88-7654321");

// Copy failure sets data-copy-failed and announces failure
failCopy = true;
copyBtn.dispatch("click");
await new Promise((r) => setTimeout(r, 15));
assert.equal(copyBtn.getAttribute("data-copy-failed"), "true");
assert.equal(statusSpan.textContent, "Copy failed");
copyCtrl.destroy();
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Phase 0 ui.js runtime test failed:\n{res.stderr}\n{res.stdout}"


def test_tab_bar_scroll_fades_and_inset_focus_ring() -> None:
    comp_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    ui_js = (UI_STATIC_DIR / "ui.js").read_text(encoding="utf-8")

    # Avoid Chromium scroll-timeline freeze on resize; drive edge fades via data attributes
    assert "animation-timeline: scroll(self inline)" not in comp_css
    assert '[data-tb-fade-s="true"]' in comp_css
    assert '[data-tb-fade-e="true"]' in comp_css
    assert "initTabBarScrollFades" in ui_js
    # Keep tab :focus-visible outline inset so overflow-x: auto never slices it into vertical bars
    assert '.tabs-bar [role="tab"]:focus-visible' in comp_css
    assert "outline-offset: -2px;" in comp_css


def test_sample_banner_single_select_contract() -> None:
    comp_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    for needle in (
        ".tb-sample-banner {",
        "flex-wrap: nowrap;",
        ".tb-sample-banner-label {",
        ".tb-sample-select {",
        ".tb-sample-select-trigger {",
        ".tb-sample-select-value {",
        ".tb-sample-select option[hidden] + optgroup {",
        '.tb-sample-select option[data-current="true"] {',
        '.tb-sample-select option[value="action:exit"] {',
    ):
        assert needle in comp_css, f"Missing sample banner CSS rule {needle!r} in components.css"

    banner_url = (UI_STATIC_DIR / "sample_banner.js").resolve().as_uri()
    script = f"""
import assert from "node:assert/strict";

class MiniNode {{
  constructor(tag) {{
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.attributes = new Map();
    this.dataset = {{}};
    this.listeners = new Map();
    this.classList = {{
      _set: new Set(),
      add: (...names) => names.forEach((n) => this.classList._set.add(n)),
      contains: (n) => this.classList._set.has(n),
    }};
    this.style = {{ setProperty: () => {{}} }};
    this.hidden = false;
    this.disabled = false;
    this.selected = false;
    this.title = "";
    this.name = "";
    this.label = "";
    this._value = "";
    this._text = "";
  }}
  get className() {{ return [...this.classList._set].join(" "); }}
  set className(v) {{
    this.classList._set = new Set(String(v || "").split(/\\s+/).filter(Boolean));
  }}
  get textContent() {{ return this._text; }}
  set textContent(v) {{ this._text = String(v ?? ""); }}
  get value() {{ return this._value; }}
  set value(v) {{ this._value = String(v ?? ""); }}
  setAttribute(k, v) {{ this.attributes.set(k, String(v)); }}
  getAttribute(k) {{ return this.attributes.has(k) ? this.attributes.get(k) : null; }}
  removeAttribute(k) {{ this.attributes.delete(k); }}
  append(...nodes) {{
    for (const n of nodes) {{
      if (!n) continue;
      if (n.parentNode) n.remove();
      n.parentNode = this;
      this.children.push(n);
    }}
  }}
  prepend(...nodes) {{
    for (const n of nodes.reverse()) {{
      if (!n) continue;
      if (n.parentNode) n.remove();
      n.parentNode = this;
      this.children.unshift(n);
    }}
  }}
  remove() {{
    if (!this.parentNode) return;
    const idx = this.parentNode.children.indexOf(this);
    if (idx >= 0) this.parentNode.children.splice(idx, 1);
    this.parentNode = null;
  }}
  replaceChildren(...nodes) {{
    for (const c of [...this.children]) c.parentNode = null;
    this.children = [];
    this.append(...nodes);
  }}
  addEventListener(type, fn) {{
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }}
  dispatch(type) {{
    for (const fn of this.listeners.get(type) || []) fn({{ target: this }});
  }}
  getBoundingClientRect() {{ return {{ height: 32 }}; }}
  walk(pred, out = []) {{
    if (pred(this)) out.push(this);
    for (const c of this.children) c.walk(pred, out);
    return out;
  }}
}}

let mockBaseSelect = true;
const calls = [];
let reloaded = 0;
let redirected = "";

globalThis.HTMLElement = MiniNode;
globalThis.CSS = {{
  supports: (prop, val) => mockBaseSelect && prop === "appearance" && val === "base-select",
}};
globalThis.document = {{
  documentElement: new MiniNode("html"),
  body: new MiniNode("body"),
  head: new MiniNode("head"),
  createElement: (tag) => new MiniNode(tag),
  createElementNS: (_ns, tag) => new MiniNode(tag),
  querySelector: () => null,
  querySelectorAll: () => [],
  getElementById: () => null,
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};
globalThis.window = {{
  location: {{
    reload: () => {{ reloaded += 1; }},
    assign: (url) => {{ redirected = String(url); }},
  }},
}};
globalThis.fetch = async (url, init) => {{
  calls.push({{ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : null }});
  if (String(url).endsWith("/exit")) {{
    return {{ ok: true, status: 200, json: async () => ({{ redirect: "/home" }}) }};
  }}
  return {{ ok: true, status: 200, json: async () => ({{ ok: true }}) }};
}};

const {{ TbSampleBannerElement }} = await import({json.dumps(banner_url)});

const state = {{
  active: true,
  role: "member",
  scenario: "student",
  sample_email: "sample@example.invalid",
  scenarios: [
    {{ key: "rich", label: "Variable lab (28d)" }},
    {{ key: "student", label: "Student focus (14d)" }},
    {{ key: "empty", label: "Empty state" }},
  ],
}};

// 1. base-select mode: custom <button><selectedcontent> trigger preserved across updates
const el = new TbSampleBannerElement();
el.setSampleState(state);
assert.equal(el.hidden, false);
const selects = el.walk((n) => n.tagName === "SELECT");
assert.equal(selects.length, 1, "Must render a single <select>");
const sel = selects[0];
assert.equal(sel.value, "__current__");
assert.equal(sel.walk((n) => n.tagName === "SELECTEDCONTENT").length, 1);
const summary = sel.walk((n) => n.tagName === "OPTION" && n.value === "__current__")[0];
assert.equal(summary.hidden, true);
assert.equal(summary.disabled, true);
assert.equal(summary.textContent, "Member · Student focus (14d)");
const optgroups = sel.walk((n) => n.tagName === "OPTGROUP");
assert.deepEqual(optgroups.map((g) => g.label), ["Scenario", "Role", "Workspace"]);
const currentOpts = sel.walk((n) => n.tagName === "OPTION" && n.dataset.current === "true");
assert.deepEqual(currentOpts.map((o) => o.value), ["scenario:student", "role:member"]);
assert.equal(currentOpts[0].textContent, "Student focus (14d)");

// Selecting already-active scenario is a no-op and snaps back to __current__
sel.value = "scenario:student";
await el._handleSelectChange();
assert.equal(calls.length, 0);
assert.equal(sel.value, "__current__");

// Selecting new scenario switches & reloads
sel.value = "scenario:rich";
await el._handleSelectChange();
assert.equal(calls.length, 1);
assert.equal(calls[0].url, "/api/sample-workspace/switch");
assert.deepEqual(calls[0].body, {{ scenario: "rich" }});
assert.equal(reloaded, 1);

// Re-render with updated state keeps single trigger button intact
el._setControlsBusy(false);
el.setSampleState({{ ...state, role: "admin", scenario: "rich" }});
assert.equal(sel.walk((n) => n.tagName === "BUTTON").length, 1);
assert.equal(
  sel.walk((n) => n.tagName === "OPTION" && n.value === "__current__")[0].textContent,
  "Admin · Variable lab (28d)",
);

// Exit action posts /exit and redirects
sel.value = "action:exit";
await el._handleSelectChange();
assert.equal(calls.at(-1).url, "/api/sample-workspace/exit");
assert.equal(redirected, "/home");

// 2. Native fallback mode (no base-select): no <button> inside <select>, checkmark text prefix
mockBaseSelect = false;
const fb = new TbSampleBannerElement();
fb.setSampleState(state);
const fbSel = fb.walk((n) => n.tagName === "SELECT")[0];
assert.equal(fbSel.walk((n) => n.tagName === "BUTTON").length, 0);
const fbCurrent = fbSel.walk((n) => n.tagName === "OPTION" && n.dataset.current === "true");
assert.deepEqual(fbCurrent.map((o) => o.textContent), ["✓ Student focus (14d)", "✓ Member"]);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"sample_banner.js runtime test failed:\n{res.stderr}\n{res.stdout}"


def test_card_actions_and_action_menu_contract_and_runtime() -> None:
    components_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    base_css = (UI_STATIC_DIR / "base.css").read_text(encoding="utf-8")
    manifest = json.loads((UI_STATIC_DIR / "manifest.json").read_text(encoding="utf-8"))

    for selector in (
        ".tb-card-actions",
        ".tb-card-drawer",
        ".tb-card-act",
        ".tb-card-act-more",
        ".tb-action-menu",
        ".tb-action-menu-list",
        ".tb-action-menu-item",
    ):
        assert selector in components_css
    assert "@supports (position-area: block-end)" in components_css
    assert "@supports not (position-area: block-end)" in components_css
    assert ".tb-action-menu," in base_css
    assert "action_menu.js" in manifest["js_modules"]
    from toolbox_core.ui import _CORE_SW_UI_ASSETS

    assert "action_menu.js" in _CORE_SW_UI_ASSETS

    action_menu_uri = (UI_STATIC_DIR / "action_menu.js").as_uri()
    script = f"""
import assert from "node:assert/strict";

class MockEl {{
  constructor(tag) {{
    this.tagName = String(tag).toUpperCase();
    this.id = "";
    this.className = "";
    this.dataset = {{}};
    this.attrs = new Map();
    this.children = [];
    this.parent = null;
    this.textContent = "";
    this.hidden = false;
    this.disabled = false;
    this.href = "";
    this.isConnected = false;
    this.classes = new Set();
    this.classList = {{
      add: (...c) => {{ for (const x of c) this.classes.add(x); this.className = [...this.classes].join(" "); }},
      remove: (...c) => {{ for (const x of c) this.classes.delete(x); this.className = [...this.classes].join(" "); }},
      contains: (c) => this.classes.has(c),
    }};
    this.styleProps = new Map();
    this.style = {{
      anchorName: "",
      positionAnchor: "",
      setProperty: (k, v) => this.styleProps.set(k, String(v)),
      removeProperty: (k) => this.styleProps.delete(k),
    }};
    this.listeners = new Map();
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  setAttributeNS(_ns, k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  append(...nodes) {{
    for (const n of nodes) {{
      if (n && typeof n === "object") {{
        n.parent = this;
        n.isConnected = this.isConnected || this.tagName === "BODY";
        this.children.push(n);
      }}
    }}
  }}
  replaceChildren(...nodes) {{
    this.children = [];
    this.append(...nodes);
  }}
  addEventListener(t, fn) {{
    const arr = this.listeners.get(t) || [];
    arr.push(fn);
    this.listeners.set(t, arr);
  }}
  dispatch(t, ev = {{}}) {{
    ev.stopPropagation ||= () => {{}};
    ev.preventDefault ||= () => {{}};
    ev.stopImmediatePropagation ||= () => {{}};
    for (const fn of this.listeners.get(t) || []) fn(ev);
  }}
  contains(n) {{
    if (n === this) return true;
    return this.children.some((c) => c.contains?.(n));
  }}
  focus() {{ globalThis.document.activeElement = this; }}
  getBoundingClientRect() {{ return {{ left: 260, right: 304, top: 100, bottom: 144, width: 44, height: 44 }}; }}
  querySelectorAll(sel) {{
    const out = [];
    const wantTags = sel.includes("a[href]") ? new Set(["BUTTON", "A"]) : new Set(["BUTTON"]);
    const walk = (node) => {{
      for (const c of node.children) {{
        if (wantTags.has(c.tagName)) out.push(c);
        walk(c);
      }}
    }};
    walk(this);
    return out;
  }}
}}

const body = new MockEl("body");
body.isConnected = true;
globalThis.HTMLElement = MockEl;
globalThis.Element = MockEl;
globalThis.Node = MockEl;
globalThis.CSS = {{ supports: () => false }};
globalThis.window = {{
  innerWidth: 390,
  innerHeight: 844,
  matchMedia: () => ({{ matches: false }}),
  addEventListener() {{}},
  setTimeout,
  clearTimeout,
}};
globalThis.document = {{
  body,
  activeElement: null,
  querySelector: () => null,
  createElement: (tag) => new MockEl(tag),
  createElementNS: (_ns, tag) => new MockEl(tag),
  addEventListener() {{}},
}};

const {{ createCardActions, createOverflowButton, openActionMenu, closeActionMenu }} = await import({json.dumps(action_menu_uri)});

let editClicks = 0;
let deleteClicks = 0;
const bar = createCardActions({{
  ariaLabel: "Card actions",
  moreLabel: "More card actions",
  primary: [
    {{ label: "Edit", icon: "edit", variant: "primary", onClick: () => {{ editClicks += 1; }} }},
    {{ label: "", icon: "trash", variant: "danger", ariaLabel: "Delete card", onClick: () => {{ deleteClicks += 1; }} }},
  ],
  overflow: [
    {{ divider: true }},
    {{ label: "Hidden", hidden: true }},
    {{ label: "Open Docs", href: "https://example.com/docs", target: "_blank" }},
    {{ label: "Unsafe JS", href: "javascript:alert(1)" }},
    {{ divider: true }},
    {{ divider: true }},
    {{ label: "Delete", icon: "trash", tone: "danger", onSelect: () => {{ deleteClicks += 1; }} }},
    {{ divider: true }},
  ],
}});
assert.equal(bar.children.length, 3);
bar.children[0].dispatch("click");
assert.equal(editClicks, 1);
assert.equal(bar.children[1].classList.contains("is-icon-only"), true);
assert.equal(bar.children[1].getAttribute("aria-label"), "Delete card");
assert.equal(bar.children[1].children.length, 1);

// Click overflow trigger -> opens singleton popover with collapsed dividers and safe href only
const moreBtn = bar.children[2];
moreBtn.dispatch("click", {{ detail: 1 }});
assert.equal(moreBtn.getAttribute("aria-expanded"), "true");
assert.equal(body.children.length, 1);
const pop = body.children[0];
assert.equal(pop.id, "tb-action-menu");
assert.equal(pop.getAttribute("popover"), "auto");
const list = pop.children[0];
assert.equal(list.getAttribute("focusgroup"), "menu nomemory");
assert.equal(list.getAttribute("role"), "menu");
// Items: Open Docs (a), Unsafe JS (button fallback), hr, Delete (button)
assert.equal(list.children.length, 4);
assert.equal(list.children[0].tagName, "A");
assert.equal(list.children[0].href, "https://example.com/docs");
assert.equal(list.children[1].tagName, "BUTTON");
assert.equal(list.children[2].tagName, "HR");
assert.equal(list.children[3].tagName, "BUTTON");
assert.equal(list.children[3].getAttribute("role"), "menuitem");

// Selecting Delete triggers callback and closes menu
list.children[3].dispatch("click");
assert.equal(deleteClicks, 1);
assert.equal(moreBtn.getAttribute("aria-expanded"), "false");

// Compact row overflow trigger
let rowCalled = 0;
const rowBtn = createOverflowButton({{
  ariaLabel: "Row actions",
  items: [{{ label: "Archive", onSelect: () => {{ rowCalled += 1; }} }}],
}});
assert.equal(rowBtn.getAttribute("aria-haspopup"), "menu");
openActionMenu(rowBtn, [{{ label: "Archive", onSelect: () => {{ rowCalled += 1; }} }}], {{ keyboard: true }});
assert.equal(rowBtn.getAttribute("aria-expanded"), "true");
closeActionMenu({{ restoreFocus: true }});
assert.equal(rowBtn.getAttribute("aria-expanded"), "false");
assert.equal(globalThis.document.activeElement, rowBtn);
assert.equal(rowCalled, 0);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"action_menu.js runtime test failed:\n{res.stderr}\n{res.stdout}"


def test_pyproject_packages_toolbox_core_ui() -> None:
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    assert "toolbox_core.ui" in text
    assert "package-data" in text
    # Verify Python 3.12+ import works cleanly
    assert sys.version_info >= (3, 12)


def test_suite_ux_fixes_x1_to_x11_contracts_and_runtime() -> None:
    """Verify shared X1-X11 fixes across CSS & JS (settings tabs, toast cap/dedupe, advisor default-closed)."""
    components_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    advisor_css = (UI_STATIC_DIR / "advisor.css").read_text(encoding="utf-8")
    base_css = (UI_STATIC_DIR / "base.css").read_text(encoding="utf-8")
    settings_js = (UI_STATIC_DIR / "settings.js").read_text(encoding="utf-8")
    push_js = (UI_STATIC_DIR / "push.js").read_text(encoding="utf-8")

    # X1: Settings tabs use .tb-settings-tab (not .tab-btn) and stop click propagation
    assert 'tabBtn.className = "tb-settings-tab";' in settings_js
    assert "ev.stopPropagation();" in settings_js

    # X3: Sample dropdown picker fits all 7+ items without clipping Exit sample workspace
    assert "max-block-size: min(30rem" in components_css

    # X4: Direct active styles without drifting anchor pseudo-elements on segmented/tabs
    assert ".tb-segmented::before" not in components_css
    assert ".tabs-bar::after" not in components_css

    # X5 / R2-X4: Compact single-row text-only mobile bottom nav (no decorative non-robot icons)
    assert ".tb-mobile-bottom-nav > :is(button, a)::before" in components_css
    assert ".tb-mobile-bottom-nav .tb-bnav-label" in components_css
    assert '.tb-mobile-bottom-nav > :is(button, a) tb-icon:not([name="robot"])' in components_css

    # X6: 6px live resizer track + stacked starter cards
    assert "grid-template-columns: var(--advisor-width) 6px minmax(0, 1fr);" in advisor_css
    assert ".tb-starter-card" in advisor_css

    # X8 / R2-X1: Topbar-band toast host (desktop right / mobile full-width) + dialog exit pointer-events guard
    assert "calc(var(--tb-sample-banner-h, 0px) + env(safe-area-inset-top, 0px) + 0.35rem)" in components_css
    assert "dialog.tb-dialog[data-closing]" in components_css

    # X10: <select> keeps inline-flex picker-icon visible and wraps long labels cleanly
    assert "white-space: normal;" in base_css
    assert "overflow-wrap: break-word;" in base_css

    # Push sample hint dedupe
    assert "uncfgHint.hidden = sampleDisabled || serverConfigured || !cfg;" in push_js

    # Runtime check: toast deduplication & max-2 cap + initAdvisorDrawer default-closed + localStorage
    toast_uri = (UI_STATIC_DIR / "toast.js").as_uri()
    advisor_uri = (UI_STATIC_DIR / "advisor.js").as_uri()
    script = f"""
import assert from "node:assert/strict";

class FakeClassList {{
  constructor() {{ this.set = new Set(); }}
  add(...xs) {{ xs.forEach((x) => this.set.add(x)); }}
  remove(...xs) {{ xs.forEach((x) => this.set.delete(x)); }}
  toggle(x, f) {{
    const next = f === undefined ? !this.set.has(x) : Boolean(f);
    if (next) this.set.add(x); else this.set.delete(x);
    return next;
  }}
  contains(x) {{ return this.set.has(x); }}
}}
class FakeEl {{
  constructor(tag) {{
    this.tagName = tag.toUpperCase();
    this.id = "";
    this.className = "";
    this.classList = new FakeClassList();
    this.dataset = {{}};
    this.attrs = new Map();
    this.children = [];
    this.style = {{ setProperty() {{}}, removeProperty() {{}} }};
    this.textContent = "";
    this.hidden = false;
    this.parentNode = null;
    this.isConnected = true;
  }}
  get childElementCount() {{ return this.children.length; }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  hasAttribute(k) {{ return this.attrs.has(k); }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  append(...nodes) {{
    for (const n of nodes) {{
      if (n && typeof n === "object") {{ n.parentNode = this; this.children.push(n); }}
    }}
  }}
  remove() {{
    if (this.parentNode) {{
      this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
      this.parentNode = null;
    }}
  }}
  contains() {{ return false; }}
  querySelector() {{ return null; }}
  addEventListener() {{}}
  removeEventListener() {{}}
}}
const body = new FakeEl("body");
const store = new Map();
globalThis.localStorage = {{
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
}};
globalThis.document = {{
  body,
  activeElement: null,
  createElement: (tag) => new FakeEl(tag),
  createElementNS: (_ns, tag) => new FakeEl(tag),
  getElementById: () => null,
  querySelector: () => null,
  addEventListener() {{}},
  removeEventListener() {{}},
}};
globalThis.window = {{
  innerWidth: 1440,
  addEventListener() {{}},
  removeEventListener() {{}},
  setTimeout: () => 1,
  clearTimeout() {{}},
  matchMedia: () => ({{ matches: false }}),
}};
globalThis.performance = {{ now: () => Date.now() }};

const {{ showToast }} = await import({json.dumps(toast_uri)});
const {{ initAdvisorDrawer }} = await import({json.dumps(advisor_uri)});

const host = new FakeEl("div");
showToast("Same message", {{ host, dedupeKey: "k1" }});
showToast("Same message", {{ host, dedupeKey: "k1" }});
assert.equal(host.children.length, 1, "Duplicate toast should be deduplicated");
showToast("Second message", {{ host }});
showToast("Third message", {{ host }});
assert.equal(host.children.length, 2, "Visible toast stack should cap at 2");

// initAdvisorDrawer boots closed on desktop by default, respects localStorage="1"
const layout1 = new FakeEl("div");
const pane1 = new FakeEl("aside");
const ctrl1 = initAdvisorDrawer({{ layout: layout1, pane: pane1, storageKeyOpen: "demo.adv" }});
assert.equal(ctrl1.isOpen(), false, "Advisor should boot closed by default");
assert.equal(layout1.classList.contains("advisor-collapsed"), true);
ctrl1.setOpen(true);
assert.equal(store.get("demo.adv"), "1");
ctrl1.destroy();

const layout2 = new FakeEl("div");
const pane2 = new FakeEl("aside");
const ctrl2 = initAdvisorDrawer({{ layout: layout2, pane: pane2, storageKeyOpen: "demo.adv" }});
assert.equal(ctrl2.isOpen(), true, "Advisor should restore localStorage open preference");
ctrl2.destroy();
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"X1-X11 core runtime test failed:\n{res.stderr}\n{res.stdout}"
