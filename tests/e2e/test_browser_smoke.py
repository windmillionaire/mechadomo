"""Layer 2 real-browser Playwright E2E smoke tests across Radar, Health, Study Studio & Wake Portal."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import pytest

pytestmark = pytest.mark.e2e

_DESKTOP_VIEWPORT = {"width": 1280, "height": 800}
_MOBILE_VIEWPORT = {"width": 390, "height": 844}


def _same_origin_responses(harness: Any) -> list[dict[str, Any]]:
    return [r for r in harness.responses if r["url"].startswith(harness.server.base_url)]


def _assert_importmap_modulepreload_and_gzip(
    harness: Any,
    *,
    expected_csp_tokens: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Verify CSP header, importmap + modulepreload DOM order, 200 ES module loads, and gzip."""
    page = harness.page
    same_origin = _same_origin_responses(harness)
    doc_resps = [
        r
        for r in same_origin
        if urlsplit(r["url"]).path == urlsplit(page.url).path
        and "text/html" in r["headers"].get("content-type", "")
    ]
    assert doc_resps, f"[{harness.server.target}] Missing HTML document response for {page.url}"
    csp_header = doc_resps[-1]["headers"].get("content-security-policy", "")
    assert csp_header, f"[{harness.server.target}] Missing Content-Security-Policy header on {page.url}"
    assert "'sha256-" in csp_header, f"[{harness.server.target}] CSP missing importmap SHA-256 hash: {csp_header}"
    for token in expected_csp_tokens:
        assert token in csp_header, f"[{harness.server.target}] CSP missing expected token {token!r}: {csp_header}"

    head_info = page.evaluate(
        """() => {
          const head = document.head;
          const children = Array.from(head.children);
          const importMapEl = head.querySelector('script[type="importmap"]');
          const preloadEls = Array.from(head.querySelectorAll('link[rel="modulepreload"]'));
          const importMapIdx = importMapEl ? children.indexOf(importMapEl) : -1;
          const firstPreloadIdx = preloadEls.length ? children.indexOf(preloadEls[0]) : -1;
          let parsedMap = null;
          if (importMapEl) {
            parsedMap = JSON.parse(importMapEl.textContent || "{}");
          }
          return {
            hasImportMap: Boolean(importMapEl),
            importMapIdx,
            firstPreloadIdx,
            imports: parsedMap?.imports || {},
            preloadHrefs: preloadEls.map((el) => el.getAttribute("href") || ""),
          };
        }"""
    )
    assert head_info["hasImportMap"], f"[{harness.server.target}] Missing <script type='importmap'>"
    assert "toolbox-ui" in head_info["imports"], f"[{harness.server.target}] importmap missing 'toolbox-ui'"
    assert head_info["imports"]["toolbox-ui"].startswith("/_toolbox/ui/v/"), head_info["imports"]
    assert head_info["preloadHrefs"], f"[{harness.server.target}] Expected non-empty <link rel='modulepreload'> tags"
    assert head_info["importMapIdx"] < head_info["firstPreloadIdx"], (
        f"[{harness.server.target}] <script type='importmap'> must precede <link rel='modulepreload'>"
    )
    for href in head_info["preloadHrefs"]:
        assert href.startswith(("/static/v/", "/_toolbox/ui/v/")), f"Unexpected modulepreload href: {href}"
        assert "sw-runtime.js" not in href and "sw-extra.js" not in href, f"SW leaked into modulepreload: {href}"

    # Verify every loaded ES module and static CSS returned 200 cleanly.
    status_by_path: dict[str, list[int]] = {}
    gzip_paths: list[str] = []
    for r in same_origin:
        path = urlsplit(r["url"]).path
        if path.startswith(("/static/v/", "/_toolbox/ui/v/")):
            status_by_path.setdefault(path, []).append(int(r["status"]))
            if r["headers"].get("content-encoding", "").lower() == "gzip":
                gzip_paths.append(path)

    assert status_by_path, f"[{harness.server.target}] No versioned static JS/CSS responses observed"
    for path, statuses in status_by_path.items():
        assert all(s == 200 for s in statuses), f"[{harness.server.target}] Non-200 status for {path}: {statuses}"

    loaded_preloads = [href for href in head_info["preloadHrefs"] if href in status_by_path]
    assert len(loaded_preloads) == len(head_info["preloadHrefs"]), (
        f"[{harness.server.target}] Not all modulepreload URLs loaded with 200: "
        f"missing={set(head_info['preloadHrefs']) - set(status_by_path)}"
    )

    gzip_js = [p for p in gzip_paths if p.endswith(".js")]
    gzip_css = [p for p in gzip_paths if p.endswith(".css")]
    assert gzip_js, f"[{harness.server.target}] Expected Content-Encoding: gzip on static JS responses"
    assert gzip_css, f"[{harness.server.target}] Expected Content-Encoding: gzip on static CSS responses"
    return head_info


def _assert_sw_registration_and_cache_first_reload(harness: Any) -> None:
    """Verify real Service Worker registration + Cache-First hit on /static/v/<hash>/* on reload."""
    page = harness.page
    sw_info = page.evaluate(
        """async () => {
          const reg = await navigator.serviceWorker.ready;
          const cacheKeys = await caches.keys();
          return {
            scope: reg.scope,
            scriptURL: reg.active?.scriptURL || "",
            state: reg.active?.state || "",
            cacheKeys,
          };
        }"""
    )
    assert sw_info["scriptURL"].endswith("/sw.js"), f"[{harness.server.target}] Unexpected SW URL: {sw_info}"
    assert sw_info["state"] == "activated", f"[{harness.server.target}] SW not activated: {sw_info}"
    assert any("shell" in key for key in sw_info["cacheKeys"]), (
        f"[{harness.server.target}] Expected precached shell cache in Cache Storage: {sw_info['cacheKeys']}"
    )

    # Clear server request log & browser response log, then reload to prove Cache-First hits.
    harness.server.clear_request_log()
    harness.responses.clear()
    page.reload(wait_until="networkidle")

    reload_info = page.evaluate(
        """() => {
          const entries = performance.getEntriesByType("resource")
            .filter((e) => e.name.includes("/static/v/"))
            .map((e) => ({ name: e.name, workerStart: e.workerStart, transferSize: e.transferSize }));
          return {
            controlled: Boolean(navigator.serviceWorker.controller),
            controllerURL: navigator.serviceWorker.controller?.scriptURL || "",
            staticEntries: entries,
          };
        }"""
    )
    assert reload_info["controlled"], f"[{harness.server.target}] Reloaded page is not SW-controlled"
    assert reload_info["controllerURL"].endswith("/sw.js"), reload_info
    assert reload_info["staticEntries"], f"[{harness.server.target}] No /static/v/ resource timings on reload"
    assert any(e["workerStart"] > 0 for e in reload_info["staticEntries"]), (
        f"[{harness.server.target}] Expected Service Worker interception (workerStart > 0): {reload_info['staticEntries']}"
    )

    server_paths_on_reload = harness.server.request_paths()
    assert "/" in server_paths_on_reload, (
        f"[{harness.server.target}] Expected Network-First '/' request to reach uvicorn on reload: {server_paths_on_reload}"
    )
    versioned_hits = [p for p in server_paths_on_reload if p.startswith("/static/v/")]
    assert not versioned_hits, (
        f"[{harness.server.target}] Expected Cache-First hit with ZERO uvicorn requests for /static/v/* on reload, "
        f"but server received: {versioned_hits}"
    )


def _assert_no_horizontal_overflow(page: Any, *, label: str) -> None:
    metrics = page.evaluate(
        """() => ({
          scrollWidth: document.documentElement.scrollWidth,
          innerWidth: window.innerWidth,
        })"""
    )
    assert metrics["scrollWidth"] <= metrics["innerWidth"] + 1, (
        f"[{label}] Horizontal overflow detected: scrollWidth={metrics['scrollWidth']} > innerWidth={metrics['innerWidth']}"
    )


def _assert_sse_response_uncompressed(resp: Any, *, target: str) -> None:
    headers = {str(k).lower(): str(v) for k, v in resp.all_headers().items()}
    assert resp.status == 200, f"[{target}] SSE stream returned HTTP {resp.status}"
    assert headers.get("content-type", "").lower().startswith("text/event-stream"), (
        f"[{target}] Expected text/event-stream content-type, got: {headers.get('content-type')!r}"
    )
    assert "content-encoding" not in headers, (
        f"[{target}] Streaming SSE must NEVER be compressed, got Content-Encoding={headers.get('content-encoding')!r}"
    )


# ── Target 1: Radar (Leaflet/OSM CSP + createAdvisorController + SW) ─────────


@pytest.mark.e2e
def test_radar_boot_csp_sse_sw_and_navigation(open_page: Any, radar_server: Any) -> None:
    with open_page(radar_server, viewport=_DESKTOP_VIEWPORT) as harness:
        page = harness.page
        page.goto(radar_server.base_url, wait_until="networkidle")
        page.locator("#app-shell").wait_for(state="visible")
        assert page.locator("#auth-view").is_hidden()

        _assert_importmap_modulepreload_and_gzip(
            harness,
            expected_csp_tokens=("https://cdn.jsdelivr.net", "https://*.tile.openstreetmap.org"),
        )

        # Authenticated navigation across tabs and Places/Events mode switcher.
        page.locator("#tab-saved").click()
        page.locator("#panel-saved").wait_for(state="visible")
        assert "Cedar Roasters" in page.locator("#panel-saved").inner_text()
        page.locator('#mode-switch .mode-btn[data-mode="event"]').click()
        page.locator("#saved-events-view").wait_for(state="visible")
        page.locator("#tab-discover").click()
        page.locator("#panel-discover").wait_for(state="visible")
        page.locator('#mode-switch .mode-btn[data-mode="place"]').click()
        page.locator("#tab-now").click()

        # Ensure AI Scout drawer (createAdvisorController) is open and stream a split proposal SSE turn.
        if page.locator("#toggle-advisor-btn").get_attribute("aria-expanded") != "true":
            page.locator("#toggle-advisor-btn").click()
        page.locator("#advisor-input").wait_for(state="visible")
        page.locator("#advisor-input").fill("Any jazz concerts coming up?")
        with page.expect_response(
            lambda r: r.url.endswith("/api/advisor/stream") and r.request.method == "POST"
        ) as sse_info:
            page.locator("#advisor-send-btn").click()
        _assert_sse_response_uncompressed(sse_info.value, target="radar")

        # Verify clean streamed prose + proposal card rendered with zero raw proposal JSON leaked.
        page.locator("#advisor-messages .tb-proposal").wait_for(state="visible")
        advisor_text = page.locator("#advisor-messages").inner_text()
        assert "upcoming event worth keeping on your radar" in advisor_text
        assert "Save Weekend Jazz Night" in advisor_text
        assert "```radar-proposal" not in advisor_text
        assert '"action":"save_event"' not in advisor_text

        _assert_sw_registration_and_cache_first_reload(harness)
        page.locator("#app-shell").wait_for(state="visible")
        _assert_no_horizontal_overflow(page, label="radar-desktop-light")
        harness.assert_clean(label="desktop-light")


# ── Target 2: Health Tracker (sw-extra.js + createAdvisorController + Offline Queue) ─


@pytest.mark.e2e
def test_health_boot_csp_sse_sw_and_navigation(open_page: Any, health_server: Any) -> None:
    with open_page(health_server, viewport=_DESKTOP_VIEWPORT) as harness:
        page = harness.page
        page.goto(health_server.base_url, wait_until="networkidle")
        page.locator("#app-shell").wait_for(state="visible")
        assert page.locator("#auth-view").is_hidden()

        _assert_importmap_modulepreload_and_gzip(
            harness,
            expected_csp_tokens=("default-src 'self'",),
        )

        # Authenticated tab navigation across Health Tracker views.
        for tab_id, panel_id in (
            ("#tab-playbook", "#panel-playbook"),
            ("#tab-trends", "#panel-trends"),
            ("#tab-meds", "#panel-meds"),
            ("#tab-settings", "#panel-settings"),
            ("#tab-today", "#panel-today"),
        ):
            page.locator(tab_id).click()
            page.locator(panel_id).wait_for(state="visible")

        # Verify AI Health Advisor (createAdvisorController) SSE stream is uncompressed and renders.
        if page.locator("#toggle-advisor-btn").get_attribute("aria-expanded") != "true":
            page.locator("#toggle-advisor-btn").click()
        page.locator("#advisor-input").wait_for(state="visible")
        page.locator("#advisor-input").fill("How is my sleep trend?")
        with page.expect_response(
            lambda r: r.request.method == "POST"
            and (
                r.url.endswith("/api/advisor/stream")
                or ("/api/advisor/threads/" in r.url and r.url.endswith("/chat"))
            )
        ) as sse_info:
            page.locator("#chat-send-btn").click()
        _assert_sse_response_uncompressed(sse_info.value, target="health")

        page.wait_for_function(
            "() => (document.getElementById('advisor-messages')?.innerText || '').includes('consistent evening wind-down')"
        )

        # Verify Service Worker (including sw-extra.js) registration + Cache-First reload.
        _assert_sw_registration_and_cache_first_reload(harness)
        page.locator("#app-shell").wait_for(state="visible")
        _assert_no_horizontal_overflow(page, label="health-desktop-light")
        harness.assert_clean(label="desktop-light")


@pytest.mark.e2e
def test_health_offline_queue_capture_and_sync(open_page: Any, health_server: Any) -> None:
    """Verify Health Tracker queues Omni-Log entries offline in IndexedDB and syncs cleanly online."""
    with open_page(health_server, viewport=_DESKTOP_VIEWPORT) as harness:
        page = harness.page
        page.goto(health_server.base_url, wait_until="networkidle")
        page.locator("#app-shell").wait_for(state="visible")
        harness.assert_clean(label="pre-offline")

        # Go offline and submit an Omni-Log entry; it should enqueue locally into IndexedDB.
        harness.context.set_offline(True)
        page.locator("#omni-input").fill("30m brisk evening walk")
        page.locator("#omni-submit-btn").click()
        page.locator("#offline-queue-banner").wait_for(state="visible")
        assert not page.locator("#offline-pill").is_hidden()
        assert "1 Queued" in page.locator("#offline-pill").inner_text()

        # Reconnect and flush the offline queue cleanly via /api/omni-log/batch-sync.
        harness.context.set_offline(False)
        with page.expect_response(
            lambda r: r.url.endswith("/api/omni-log/batch-sync") and r.request.method == "POST"
        ) as sync_info:
            page.locator("#sync-queue-btn").click()
        assert sync_info.value.status == 200
        page.locator("#offline-queue-banner").wait_for(state="hidden")
        harness.assert_clean(label="offline-sync")


# ── Target 3: Study Studio (chat.js + KaTeX CSP + Dual-Server Artifact Origin) ─


@pytest.mark.e2e
def test_study_boot_csp_sse_artifact_origin_and_sw(open_page: Any, study_server: Any) -> None:
    with open_page(study_server, viewport=_DESKTOP_VIEWPORT) as harness:
        page = harness.page
        page.goto(study_server.base_url, wait_until="networkidle")
        page.locator("#app-shell").wait_for(state="visible")
        assert page.locator("#auth-view").is_hidden()

        _assert_importmap_modulepreload_and_gzip(
            harness,
            expected_csp_tokens=("https://cdn.jsdelivr.net", study_server.artifact_url),
        )

        # Send a Studio chat turn: auto-creates a topic, streams uncompressed SSE with KaTeX math,
        # and generates a dual-origin HTML study artifact served from study_server.artifact_url.
        page.locator("#prompt-input").fill("Explain integrating x^2 from 0 to 1")
        with page.expect_response(
            lambda r: "/api/topics/" in r.url and r.url.endswith("/turns") and r.request.method == "POST"
        ) as sse_info:
            page.locator("#send-btn").click()
        _assert_sse_response_uncompressed(sse_info.value, target="study")

        page.wait_for_function(
            "() => (document.getElementById('turn-list')?.innerText || '').includes('power rule')"
        )

        # Open the generated artifact preview and verify the dual-origin iframe loads under CSP.
        artifact_btn = page.locator("#sidebar-artifact-list button").first
        artifact_btn.wait_for(state="visible")
        artifact_btn.click()
        iframe = page.locator("#artifact-frame")
        iframe.wait_for(state="visible")
        iframe_src = iframe.get_attribute("src") or ""
        assert iframe_src.startswith(f"{study_server.artifact_url}/p/"), (
            f"[study] Expected dual-origin artifact iframe URL starting with "
            f"{study_server.artifact_url}/p/, got {iframe_src!r}"
        )
        frame_body = page.frame_locator("#artifact-frame").locator("body")
        frame_body.wait_for(state="visible")
        assert "Integral Reference" in frame_body.inner_text()

        _assert_sw_registration_and_cache_first_reload(harness)
        page.locator("#app-shell").wait_for(state="visible")
        _assert_no_horizontal_overflow(page, label="study-desktop-light")
        harness.assert_clean(label="desktop-light")


# ── Target 4: Wake Portal (SHA-256 Importmap CSP + GZip + Modulepreload) ─────


@pytest.mark.e2e
def test_portal_boot_csp_gzip_modulepreload_and_navigation(open_page: Any, portal_server: Any) -> None:
    with open_page(portal_server, viewport=_DESKTOP_VIEWPORT) as harness:
        page = harness.page
        page.goto(portal_server.base_url, wait_until="networkidle")
        page.locator("#chooser-view").wait_for(state="visible")
        assert page.locator("#signin-view").is_hidden()
        assert "Radar" in page.locator("#app-list").inner_text()
        assert "Study Studio" in page.locator("#app-list").inner_text()

        _assert_importmap_modulepreload_and_gzip(
            harness,
            expected_csp_tokens=("default-src 'self'", "frame-ancestors 'none'"),
        )
        _assert_no_horizontal_overflow(page, label="portal-chooser-desktop")

        # Navigate across authenticated Portal pages (/admin and /feedback).
        page.locator("#admin-link").click()
        page.wait_for_url(f"{portal_server.base_url}/admin")
        page.locator("#admin-view").wait_for(state="visible")
        _assert_importmap_modulepreload_and_gzip(harness, expected_csp_tokens=("default-src 'self'",))
        _assert_no_horizontal_overflow(page, label="portal-admin-desktop")

        page.locator("#admin-feedback-link").click()
        page.wait_for_url(f"{portal_server.base_url}/feedback")
        page.locator("#feedback-view").wait_for(state="visible")
        assert "Sample E2E feedback item" in page.locator("#feedback-view").inner_text()
        _assert_importmap_modulepreload_and_gzip(harness, expected_csp_tokens=("default-src 'self'",))
        _assert_no_horizontal_overflow(page, label="portal-feedback-desktop")

        # Verify Service Worker registration, Cache-First reload, and Feedback Web Share Target handoff.
        page.goto(portal_server.base_url, wait_until="networkidle")
        _assert_sw_registration_and_cache_first_reload(harness)

        # Stage a shared screenshot directly in wake-hub-share-v1 and navigate to /feedback?share_id=...
        page.evaluate(
            """async () => {
              const png = new Uint8Array([
                0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a,
                0x00, 0x00, 0x00, 0x0d, 0x49, 0x48, 0x44, 0x52,
                0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
                0x08, 0x06, 0x00, 0x00, 0x00, 0x1f, 0x15, 0xc4,
                0x89, 0x00, 0x00, 0x00, 0x0a, 0x49, 0x44, 0x41,
                0x54, 0x78, 0x9c, 0x63, 0x00, 0x01, 0x00, 0x00,
                0x05, 0x00, 0x01, 0x0d, 0x0a, 0x2d, 0xb4, 0x00,
                0x00, 0x00, 0x00, 0x49, 0x45, 0x4e, 0x44, 0xae,
                0x42, 0x60, 0x82,
              ]);
              const cache = await caches.open("wake-hub-share-v1");
              const shareId = "fbshr_e2e_1";
              await cache.put(
                `/_share-cache/${shareId}/file/0`,
                new Response(png, { headers: { "Content-Type": "image/png" } }),
              );
              await cache.put(
                `/_share-cache/${shareId}/meta`,
                new Response(
                  JSON.stringify({
                    share_id: shareId,
                    shared_at_ms: Date.now(),
                    title: "",
                    text: "Mobile layout bug",
                    url: "https://radar.example.com/",
                    file_count: 1,
                    skipped_too_large: 0,
                    truncated_count: 0,
                    files: [
                      {
                        key: `/_share-cache/${shareId}/file/0`,
                        name: "phone-shot.png",
                        type: "image/png",
                        size: png.byteLength,
                        last_modified: Date.now(),
                      },
                    ],
                  }),
                  { headers: { "Content-Type": "application/json" } },
                ),
              );
            }"""
        )
        page.goto(f"{portal_server.base_url}/feedback?share_id=fbshr_e2e_1", wait_until="networkidle")
        page.locator("#add-issue-dialog[open]").wait_for(state="visible")
        assert page.locator("#issue-app").input_value() == "radar"
        assert "Mobile layout bug" in page.locator("#issue-detail").input_value()
        assert page.locator("#issue-attachments-preview .fb-attachment-card").count() == 1
        assert "share_id" not in page.url
        harness.assert_clean(label="portal-all-pages")


# ── Cross-Target Color Scheme (Light & Dark) + Desktop & Mobile Viewport Matrix ─


@pytest.mark.e2e
@pytest.mark.parametrize("target", ["radar", "health", "study", "portal"])
@pytest.mark.parametrize("color_scheme", ["light", "dark"])
@pytest.mark.parametrize(
    ("viewport_name", "viewport"),
    [
        pytest.param("desktop", _DESKTOP_VIEWPORT, id="desktop"),
        pytest.param("mobile", _MOBILE_VIEWPORT, id="mobile"),
    ],
)
def test_responsive_color_scheme_and_zero_overflow(
    request: pytest.FixtureRequest,
    open_page: Any,
    target: str,
    color_scheme: str,
    viewport_name: str,
    viewport: dict[str, int],
) -> None:
    """Verify every target renders cleanly across light/dark and desktop/mobile (390x844) with zero overflow."""
    server = request.getfixturevalue(f"{target}_server")
    shell_selector = "#chooser-view" if target == "portal" else "#app-shell"

    with open_page(
        server,
        color_scheme=color_scheme,
        viewport=viewport,
    ) as harness:
        page = harness.page
        page.goto(server.base_url, wait_until="networkidle")
        page.locator(shell_selector).wait_for(state="visible")

        media_dark = page.evaluate("() => window.matchMedia('(prefers-color-scheme: dark)').matches")
        assert media_dark is (color_scheme == "dark"), (
            f"[{target}] Expected prefers-color-scheme: dark == {color_scheme == 'dark'}, got {media_dark}"
        )
        _assert_no_horizontal_overflow(page, label=f"{target}-{viewport_name}-{color_scheme}")
        harness.assert_clean(label=f"{viewport_name}-{color_scheme}")
