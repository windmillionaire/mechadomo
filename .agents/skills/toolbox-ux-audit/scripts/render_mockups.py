"""Stage 3: Render proposed HTML/CSS solution mockups in headless Chromium using real Mechadomo CSS tokens."""

from __future__ import annotations

import functools
import http.server
import json
import mimetypes
import socketserver
import threading
from pathlib import Path
from typing import Any

from harness import CHROMIUM_EXECUTABLE, REPO_ROOT, TELEMETRY_JS, VIEWPORTS, find_free_port
from playwright.sync_api import sync_playwright

TOOLBOX_UI_DIR = REPO_ROOT / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static"


def load_catalog() -> dict[str, Any]:
    data = json.loads((REPO_ROOT / "catalog.json").read_text(encoding="utf-8"))
    apps = dict(data.get("apps", {}))
    local_cat = REPO_ROOT / "catalog.local.json"
    if local_cat.exists():
        local_data = json.loads(local_cat.read_text(encoding="utf-8"))
        apps.update(local_data.get("apps", {}))
    return apps


def build_mockup_document(
    app_meta: dict[str, Any],
    option: dict[str, Any],
) -> str:
    accent = app_meta.get("accent", {})
    accent_light = accent.get("light", "#11645c")
    accent_dark = accent.get("dark", "#5cd3c5")
    mockup_css = option.get("mockup_css", "")
    mockup_html = option.get("mockup_html", "")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <title>Mockup — {option.get("label", "")}</title>
  <link rel="stylesheet" href="/_toolbox/ui/tokens.css">
  <link rel="stylesheet" href="/_toolbox/ui/base.css">
  <link rel="stylesheet" href="/_toolbox/ui/components.css">
  <link rel="stylesheet" href="/_toolbox/ui/advisor.css">
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.19.1/dist/katex.min.css" crossorigin="anonymous">
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.19.1/dist/katex.min.js" crossorigin="anonymous"></script>
  <link rel="stylesheet" href="/static/styles.css">
  <style>
    @layer toolbox.tokens {{
      :root {{
        --accent-light: {accent_light};
        --accent-dark: {accent_dark};
      }}
    }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      min-block-size: 100svh;
    }}
  </style>
  <style>
{mockup_css}
  </style>
</head>
<body>
{mockup_html}
  <script type="module">
    import '/_toolbox/ui/icons.js';
  </script>
</body>
</html>
"""


class MockupAssetHandler(http.server.BaseHTTPRequestHandler):
    """Serves /_toolbox/ui/*, /static/* for target app, and /mockup/<id>.html."""

    def __init__(
        self,
        *args: Any,
        app_static_dir: Path,
        pages: dict[str, str],
        **kwargs: Any,
    ) -> None:
        self.app_static_dir = app_static_dir
        self.pages = pages
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_bytes(self, data: bytes, ctype: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in self.pages:
            self._send_bytes(self.pages[path].encode("utf-8"), "text/html; charset=utf-8")
            return
        if path.startswith("/_toolbox/ui/"):
            rel = path[len("/_toolbox/ui/"):]
            # Strip optional /v/<hash>/ prefix
            if rel.startswith("v/"):
                parts = rel.split("/", 2)
                rel = parts[2] if len(parts) == 3 else rel
            fp = (TOOLBOX_UI_DIR / rel).resolve()
            if fp.is_file() and str(fp).startswith(str(TOOLBOX_UI_DIR.resolve())):
                ctype = mimetypes.guess_type(str(fp))[0] or "application/octet-stream"
                if fp.suffix == ".js":
                    ctype = "application/javascript; charset=utf-8"
                elif fp.suffix == ".css":
                    ctype = "text/css; charset=utf-8"
                elif fp.suffix == ".svg":
                    ctype = "image/svg+xml"
                self._send_bytes(fp.read_bytes(), ctype)
                return
        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            fp = (self.app_static_dir / rel).resolve()
            if fp.is_file() and str(fp).startswith(str(self.app_static_dir.resolve())):
                ctype = mimetypes.guess_type(str(fp))[0] or "application/octet-stream"
                if fp.suffix == ".js":
                    ctype = "application/javascript; charset=utf-8"
                elif fp.suffix == ".css":
                    ctype = "text/css; charset=utf-8"
                elif fp.suffix == ".svg":
                    ctype = "image/svg+xml"
                self._send_bytes(fp.read_bytes(), ctype)
                return
        self._send_bytes(b"Not found", "text/plain", status=404)


def render_app_proposals(proposals_path: Path, out_dir: Path) -> Path:
    data = json.loads(proposals_path.read_text(encoding="utf-8"))
    app_key = data["app"]
    catalog = load_catalog()
    app_meta = catalog[app_key]
    app_static_dir = REPO_ROOT / app_meta["path"] / "app" / "static"

    pages: dict[str, str] = {}
    jobs: list[tuple[dict[str, Any], dict[str, Any], str]] = []
    for finding in data.get("findings", []):
        fid = finding["id"]
        for opt in finding.get("options", []):
            key = opt["key"]
            route = f"/mockup/{fid}_{key}.html"
            pages[route] = build_mockup_document(app_meta, opt)
            jobs.append((finding, opt, route))

    mockups_dir = out_dir / "mockups" / app_key
    mockups_dir.mkdir(parents=True, exist_ok=True)

    port = find_free_port()
    handler = functools.partial(MockupAssetHandler, app_static_dir=app_static_dir, pages=pages)
    httpd = socketserver.TCPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as p:
            launch_kwargs: dict[str, Any] = {
                "headless": True,
                "args": ["--disable-dev-shm-usage"],
            }
            if CHROMIUM_EXECUTABLE:
                launch_kwargs["executable_path"] = CHROMIUM_EXECUTABLE
            browser = p.chromium.launch(**launch_kwargs)
            try:
                for finding, opt, route in jobs:
                    vp_key = opt.get("mockup_viewport") or finding.get("viewport") or "mobile"
                    if vp_key not in VIEWPORTS:
                        vp_key = "mobile"
                    ctx_opts = dict(VIEWPORTS[vp_key])
                    if opt.get("mockup_color_scheme") in ("light", "dark"):
                        ctx_opts["color_scheme"] = opt["mockup_color_scheme"]
                    ctx = browser.new_context(**ctx_opts)
                    page = ctx.new_page()
                    page.goto(f"http://127.0.0.1:{port}{route}", wait_until="networkidle")
                    page.wait_for_timeout(350)
                    img_name = f"{finding['id']}_opt_{opt['key']}.png"
                    img_path = mockups_dir / img_name
                    page.screenshot(
                        path=str(img_path),
                        full_page=bool(opt.get("mockup_full_page", False)),
                    )
                    telemetry = page.evaluate(TELEMETRY_JS)
                    opt["mockup_screenshot"] = str(img_path.relative_to(out_dir))
                    opt["mockup_telemetry"] = {
                        "docOverflowX": telemetry["docOverflowX"],
                        "protrudingCount": telemetry["protrudingCount"],
                        "smallTouchTargetCount": telemetry["smallTouchTargetCount"],
                        "clippedCount": telemetry["clippedCount"],
                        "viewport": telemetry["viewport"],
                    }
                    ctx.close()
            finally:
                browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    rendered_path = proposals_path.with_suffix(".rendered.json")
    rendered_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return rendered_path


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Render Mechadomo UX audit HTML/CSS solution mockups.")
    parser.add_argument("--out-dir", type=Path, default=None, help="Audit scratch directory (default: proposals file parent)")
    parser.add_argument("proposals", nargs="*", type=Path, help="proposals_<app>.json files to render")
    ns = parser.parse_args()

    if ns.proposals:
        targets = list(ns.proposals)
    else:
        base = (ns.out_dir or Path.cwd()).resolve()
        targets = sorted(base.glob("proposals_*.json"))
    for path in targets:
        if path.name.endswith(".rendered.json"):
            continue
        out_dir = (ns.out_dir or path.resolve().parent).resolve()
        out = render_app_proposals(path.resolve(), out_dir)
        print(f"Rendered {out}")
