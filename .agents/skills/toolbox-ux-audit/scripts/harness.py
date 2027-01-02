"""Reusable Playwright UX audit capture harness for Mechadomo apps."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright


def _discover_repo_root() -> Path:
    env_root = os.environ.get("TOOLBOX_REPO_ROOT", "").strip()
    if env_root:
        return Path(env_root).resolve()
    here = Path(__file__).resolve()
    for candidate in (here.parent, *here.parents):
        if (candidate / "catalog.json").is_file():
            return candidate
    return Path.cwd().resolve()


def _discover_chromium_executable() -> str | None:
    env_bin = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin
    cache_root = Path.home() / ".cache" / "ms-playwright"
    if cache_root.is_dir():
        candidates = sorted(cache_root.glob("chromium-*/chrome-linux*/chrome"), reverse=True)
        for path in candidates:
            if path.is_file():
                return str(path)
    return None


REPO_ROOT = _discover_repo_root()
CHROMIUM_EXECUTABLE: str | None = _discover_chromium_executable()

VIEWPORTS: dict[str, dict[str, Any]] = {
    "mobile": {
        "viewport": {"width": 390, "height": 844},
        "device_scale_factor": 2,
        "is_mobile": True,
        "has_touch": True,
        "color_scheme": "light",
    },
    "desktop": {
        "viewport": {"width": 1440, "height": 900},
        "device_scale_factor": 2,
        "is_mobile": False,
        "has_touch": False,
        "color_scheme": "light",
    },
}

TELEMETRY_JS = r"""
() => {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const isMobile = vw <= 500;
  const docEl = document.documentElement;
  const docOverflowX = Math.max(0, Math.round(docEl.scrollWidth - vw));

  const isVisible = (el) => {
    if (!el || el.nodeType !== 1) return false;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) === 0) return false;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0.5 || rect.height <= 0.5) return false;
    return true;
  };

  const describe = (el) => {
    let s = el.tagName.toLowerCase();
    if (el.id) s += '#' + el.id;
    const cls = (typeof el.className === 'string' ? el.className : '')
      .trim().split(/\s+/).filter(Boolean).slice(0, 3);
    if (cls.length) s += '.' + cls.join('.');
    const txt = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || '')
      .replace(/\s+/g, ' ').trim().slice(0, 42);
    return txt ? `${s} "${txt}"` : s;
  };

  const hasScrollableXAncestor = (el) => {
    let p = el.parentElement;
    while (p && p !== document.body && p !== docEl) {
      const st = getComputedStyle(p);
      if (['auto', 'scroll'].includes(st.overflowX) && p.scrollWidth > p.clientWidth + 2) {
        return true;
      }
      p = p.parentElement;
    }
    return false;
  };

  // 1. Elements protruding past viewport right edge
  const protruding = [];
  const clipped = [];
  const allEls = document.querySelectorAll('body *');
  for (const el of allEls) {
    if (!isVisible(el)) continue;
    const rect = el.getBoundingClientRect();
    if (rect.right > vw + 2 && !hasScrollableXAncestor(el)) {
      const st = getComputedStyle(el);
      if (!['auto', 'scroll'].includes(st.overflowX)) {
        protruding.push({
          el: describe(el),
          right: Math.round(rect.right),
          overflowPx: Math.round(rect.right - vw),
          width: Math.round(rect.width),
        });
      }
    }
    // Check clipped text inside buttons, tabs, headings, chips
    if (el.matches('button, [role="tab"], h1, h2, h3, .tb-chip, .brand-name, label, .tab-btn')) {
      const st = getComputedStyle(el);
      if ((st.overflowX === 'hidden' || st.textOverflow === 'ellipsis') && el.scrollWidth > el.clientWidth + 3) {
        clipped.push({
          el: describe(el),
          scrollW: Math.round(el.scrollWidth),
          clientW: Math.round(el.clientWidth),
        });
      }
    }
  }

  // 2. Small touch targets on mobile
  const smallTouchTargets = [];
  if (isMobile) {
    const interactives = document.querySelectorAll(
      'button, a[href], input:not([type="hidden"]), select, textarea, [role="button"], [role="tab"], [role="switch"]'
    );
    for (const el of interactives) {
      if (!isVisible(el)) continue;
      const rect = el.getBoundingClientRect();
      // Ignore completely offscreen elements horizontally
      if (rect.right < 0 || rect.left > vw) continue;
      if (rect.width < 40 || rect.height < 40) {
        smallTouchTargets.push({
          el: describe(el),
          w: Math.round(rect.width),
          h: Math.round(rect.height),
        });
      }
    }
  }

  // 3. Inputs with font-size < 16px on mobile (iOS auto-zoom trigger)
  const smallFontInputs = [];
  if (isMobile) {
    for (const el of document.querySelectorAll('input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]):not([type="file"]), select, textarea')) {
      if (!isVisible(el)) continue;
      const fs = parseFloat(getComputedStyle(el).fontSize);
      if (fs < 15.5) {
        smallFontInputs.push({ el: describe(el), fontSize: Number(fs.toFixed(1)) });
      }
    }
  }

  // 4. Topbar metrics
  let topbar = null;
  const tb = document.querySelector('header.topbar');
  if (tb && isVisible(tb)) {
    const r = tb.getBoundingClientRect();
    const children = [...tb.children].filter(isVisible).map(c => {
      const cr = c.getBoundingClientRect();
      return { el: describe(c), left: Math.round(cr.left), right: Math.round(cr.right), w: Math.round(cr.width), h: Math.round(cr.height) };
    });
    // Detect overlapping topbar children
    const overlaps = [];
    for (let i = 0; i < children.length; i++) {
      for (let j = i + 1; j < children.length; j++) {
        const a = children[i], b = children[j];
        if (a.right > b.left + 1 && b.right > a.left + 1) {
          overlaps.push([a.el, b.el]);
        }
      }
    }
    topbar = {
      height: Math.round(r.height),
      scrollWidth: Math.round(tb.scrollWidth),
      clientWidth: Math.round(tb.clientWidth),
      children,
      overlaps,
    };
  }

  // 5. Open dialog metrics
  let openDialog = null;
  const dlg = document.querySelector('dialog[open]');
  if (dlg) {
    const dr = dlg.getBoundingClientRect();
    openDialog = {
      id: dlg.id,
      w: Math.round(dr.width),
      h: Math.round(dr.height),
      top: Math.round(dr.top),
      bottom: Math.round(dr.bottom),
      overflowsViewportH: dr.bottom > vh + 2 || dr.top < -2,
      overflowsViewportW: dr.right > vw + 2 || dr.left < -2,
    };
  }

  // 6. Scrollable containers (horizontal) count & details
  const hScrollContainers = [];
  for (const el of document.querySelectorAll('.h-scroll-fade, .tb-table-wrapper, .tb-chip-bar, table, [class*="ledger"], [class*="flowsheet"], [class*="barcode"], [class*="chart"]')) {
    if (!isVisible(el)) continue;
    if (el.scrollWidth > el.clientWidth + 6) {
      hScrollContainers.push({
        el: describe(el),
        scrollW: Math.round(el.scrollWidth),
        clientW: Math.round(el.clientWidth),
        overflowX: getComputedStyle(el).overflowX,
      });
    }
  }

  return {
    viewport: { w: vw, h: vh },
    scroll: { w: docEl.scrollWidth, h: docEl.scrollHeight },
    docOverflowX,
    protrudingCount: protruding.length,
    protrudingSample: protruding.slice(0, 12),
    clippedCount: clipped.length,
    clippedSample: clipped.slice(0, 12),
    smallTouchTargetCount: smallTouchTargets.length,
    smallTouchTargetsSample: smallTouchTargets.slice(0, 15),
    smallFontInputs,
    topbar,
    openDialog,
    hScrollContainers: hScrollContainers.slice(0, 12),
  };
}
"""


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class EphemeralAppServer:
    """Context manager launching `./setup.sh dev <app> --ephemeral` on a free port."""

    def __init__(self, app_key: str, email: str = "dev@example.com") -> None:
        self.app_key = app_key
        self.email = email
        self.port = find_free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.proc: subprocess.Popen[str] | None = None

    def __enter__(self) -> EphemeralAppServer:
        cmd = [
            str(REPO_ROOT / "setup.sh"),
            "dev",
            self.app_key,
            "--ephemeral",
            "--port",
            str(self.port),
            "--email",
            self.email,
        ]
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        deadline = time.monotonic() + 30.0
        last_err = ""
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                out = self.proc.stdout.read() if self.proc.stdout else ""
                raise RuntimeError(f"{self.app_key} dev server exited early:\n{out}")
            try:
                with urllib.request.urlopen(f"{self.url}/", timeout=1.5) as resp:
                    if resp.status < 500:
                        return self
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_err = str(exc)
            time.sleep(0.3)
        self.__exit__(None, None, None)
        raise TimeoutError(f"Timed out waiting for {self.app_key} on {self.url}: {last_err}")

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self.proc is not None and self.proc.poll() is None:
            try:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
                except Exception:
                    pass
        self.proc = None


class CaptureSession:
    """Wraps a Playwright Page to record screenshots + telemetry + errors."""

    def __init__(self, page: Page, app_key: str, vp_name: str, out_dir: Path) -> None:
        self.page = page
        self.app_key = app_key
        self.vp_name = vp_name
        self.out_dir = out_dir
        self.screenshots_dir = out_dir / "screenshots" / app_key
        self.screenshots_dir.mkdir(parents=True, exist_ok=True)
        self.records: list[dict[str, Any]] = []
        self._console_errors: list[str] = []
        self._failed_requests: list[str] = []

        page.on("console", self._on_console)
        page.on("pageerror", lambda err: self._console_errors.append(f"pageerror: {err}"))
        page.on("requestfailed", self._on_request_failed)
        page.on("response", self._on_response)

    def _on_console(self, msg: Any) -> None:
        if msg.type == "error":
            text = msg.text
            if "accounts.google.com" in text:
                return
            self._console_errors.append(text[:200])

    def _on_request_failed(self, req: Any) -> None:
        if "accounts.google.com" in req.url:
            return
        self._failed_requests.append(f"{req.method} {req.url} -> {req.failure}")

    def _on_response(self, resp: Any) -> None:
        if resp.status >= 400 and "accounts.google.com" not in resp.url:
            # Expected 401 on initial /api/me before dev-login is fine if transient
            if resp.status == 401 and resp.url.endswith("/api/me"):
                return
            self._failed_requests.append(f"{resp.status} {resp.url}")

    def settle(self, ms: int = 350) -> None:
        try:
            self.page.wait_for_load_state("networkidle", timeout=3500)
        except Exception:
            pass
        self.page.wait_for_timeout(ms)

    def click_safe(self, locator: Any, label: str = "", timeout: int = 3500) -> str:
        """Click locator, falling back to JS click if intercepted and returning an intercept note."""
        if locator.count() == 0:
            return f"Selector not found: {label}"
        try:
            if not locator.is_visible():
                return f"Element hidden: {label}"
            locator.click(timeout=timeout)
            return ""
        except Exception as exc:
            first_line = str(exc).splitlines()[0][:180]
            try:
                locator.evaluate("el => el.click()")
            except Exception:
                pass
            return f"Click intercepted on {label}: {first_line}"

    def snap(
        self,
        slug: str,
        label: str,
        *,
        full_page: bool = False,
        notes: str = "",
    ) -> dict[str, Any]:
        self.settle(350)
        base = f"{self.vp_name}_{slug}"
        vp_path = self.screenshots_dir / f"{base}.png"
        self.page.screenshot(path=str(vp_path), full_page=False)

        full_path_rel: str | None = None
        if full_page:
            full_path = self.screenshots_dir / f"{base}_full.png"
            self.page.screenshot(path=str(full_path), full_page=True)
            full_path_rel = str(full_path.relative_to(self.out_dir))

        telemetry = self.page.evaluate(TELEMETRY_JS)
        rec = {
            "app": self.app_key,
            "viewport_name": self.vp_name,
            "slug": slug,
            "label": label,
            "notes": notes,
            "screenshot": str(vp_path.relative_to(self.out_dir)),
            "screenshot_full": full_path_rel,
            "telemetry": telemetry,
            "console_errors": list(self._console_errors),
            "failed_requests": list(self._failed_requests),
        }
        self._console_errors.clear()
        self._failed_requests.clear()
        self.records.append(rec)
        return rec


def login_and_seed_sample(page: Page, base_url: str, scenario: str = "rich") -> dict[str, Any]:
    """Navigate to app, sign in with dev bypass, and enter sample workspace."""
    page.goto(base_url, wait_until="domcontentloaded")
    page.wait_for_timeout(600)

    # Trigger dev bypass login if auth gate is visible
    dev_btn = page.locator("#dev-login-btn")
    if dev_btn.count() > 0 and dev_btn.is_visible():
        dev_btn.click()
        page.wait_for_selector(".app-shell:not([hidden]), #app-shell:not([hidden])", timeout=15000)
    else:
        # Ensure app shell is visible (may already auto-login via dev bypass)
        page.wait_for_selector(".app-shell:not([hidden]), #app-shell:not([hidden])", timeout=15000)

    page.wait_for_timeout(500)

    # Enter sample workspace via standard toolbox-core endpoint
    res = page.evaluate(
        """async (scenario) => {
            const r = await fetch('/api/sample-workspace/enter', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ scenario })
            });
            let data = null;
            try { data = await r.json(); } catch {}
            return { ok: r.ok, status: r.status, data };
        }""",
        scenario,
    )
    if not res.get("ok"):
        raise RuntimeError(f"Failed to enter sample workspace ({scenario}): {res}")

    # Reload so UI bootstraps cleanly into sample workspace
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector(".app-shell:not([hidden]), #app-shell:not([hidden])", timeout=15000)
    try:
        page.wait_for_load_state("networkidle", timeout=6000)
    except Exception:
        pass
    page.wait_for_timeout(700)
    return res


def run_app_capture(
    app_key: str,
    out_dir: Path,
    journey_fn: Callable[[CaptureSession, str], None],
    dark_fn: Callable[[CaptureSession, str], None] | None = None,
) -> Path:
    """Boot ephemeral app, run mobile + desktop (+ optional mobile dark) captures, write JSON."""
    env_out = os.environ.get("UX_AUDIT_OUT_DIR", "").strip()
    if env_out:
        out_dir = Path(env_out)
    out_dir.mkdir(parents=True, exist_ok=True)
    all_records: list[dict[str, Any]] = []

    with EphemeralAppServer(app_key) as srv:
        with sync_playwright() as p:
            launch_kwargs: dict[str, Any] = {
                "headless": True,
                "args": ["--disable-dev-shm-usage"],
            }
            if CHROMIUM_EXECUTABLE:
                launch_kwargs["executable_path"] = CHROMIUM_EXECUTABLE
            browser: Browser = p.chromium.launch(**launch_kwargs)
            try:
                for vp_name in ("mobile", "desktop"):
                    ctx: BrowserContext = browser.new_context(**VIEWPORTS[vp_name])
                    # Block Google Sign-In external script so offline/headless stays fast & clean
                    ctx.route("https://accounts.google.com/**", lambda route: route.abort())
                    ctx.route("https://browser.sentry-cdn.com/**", lambda route: route.abort())
                    page = ctx.new_page()
                    login_and_seed_sample(page, srv.url, scenario="rich")
                    session = CaptureSession(page, app_key, vp_name, out_dir)
                    journey_fn(session, srv.url)
                    all_records.extend(session.records)
                    ctx.close()

                if dark_fn is not None:
                    dark_opts = dict(VIEWPORTS["mobile"], color_scheme="dark")
                    ctx = browser.new_context(**dark_opts)
                    ctx.route("https://accounts.google.com/**", lambda route: route.abort())
                    ctx.route("https://browser.sentry-cdn.com/**", lambda route: route.abort())
                    page = ctx.new_page()
                    login_and_seed_sample(page, srv.url, scenario="rich")
                    session = CaptureSession(page, app_key, "mobile_dark", out_dir)
                    dark_fn(session, srv.url)
                    all_records.extend(session.records)
                    ctx.close()
            finally:
                browser.close()

    manifest_path = out_dir / f"capture_{app_key}.json"
    manifest_path.write_text(
        json.dumps(
            {
                "app": app_key,
                "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "records": all_records,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return manifest_path
