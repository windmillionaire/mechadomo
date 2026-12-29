"""Shell, PWA Service Worker, and Pocket Itinerary HTML page routes for Travel Planner."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse

from app.config import Settings
from toolbox_core.app_routes import register_shell_routes
from toolbox_core.ui import toolbox_ui_head_tags

_TRAVEL_SW_EXTRA_ROUTES_JS = r"""
const UPLOAD_CACHE = "travel-plan-uploads-v1";
self.__TOOLBOX_SW__.offlineHeader = "X-Travel-Offline-Cache";
self.__TOOLBOX_SW__.cacheableApiPaths = ["/api/plan/index"];
self.__TOOLBOX_SW__.extraKeepCaches = [UPLOAD_CACHE];

async function cacheTripPlan(tripId, uploadUrls) {
  const shellCache = await caches.open(SHELL_CACHE);
  const dataCache = await caches.open(DATA_CACHE);
  const uploadCache = await caches.open(UPLOAD_CACHE);
  const urls = Array.isArray(uploadUrls) ? uploadUrls : [];

  await Promise.allSettled(
    ["/plan", `/plan/${encodeURIComponent(tripId)}`].map((u) =>
      fetch(u, { credentials: "same-origin" }).then((r) => {
        if (r && r.ok) return shellCache.put(u, r.clone());
      }),
    ),
  );
  await Promise.allSettled(
    ["/api/plan/index", `/api/trips/${encodeURIComponent(tripId)}/plan`].map((u) =>
      fetch(u, { credentials: "same-origin" }).then((r) => {
        if (r && r.ok) return dataCache.put(u, r.clone());
      }),
    ),
  );

  let savedUploads = 0;
  let failedUploads = 0;
  for (const u of urls) {
    try {
      const r = await fetch(u, { credentials: "same-origin" });
      if (r && r.ok) {
        await uploadCache.put(u, r.clone());
        savedUploads += 1;
      } else {
        failedUploads += 1;
      }
    } catch {
      failedUploads += 1;
    }
  }
  return { ok: true, savedUploads, failedUploads };
}

self.addEventListener("message", (event) => {
  const msg = (event && event.data) || {};
  if (msg.type === "CACHE_TRIP_PLAN" && msg.tripId) {
    event.waitUntil(
      cacheTripPlan(msg.tripId, msg.uploadUrls || []).then((result) => {
        if (event.ports && event.ports[0]) {
          event.ports[0].postMessage(result);
        }
      }),
    );
  } else if (msg.type === "CLEAR_USER_CACHES") {
    event.waitUntil(caches.delete(UPLOAD_CACHE));
  }
});

self.__TOOLBOX_SW__.extraFetchHandler = (event, helpers) => {
  const req = event.request;
  if (req.method !== "GET") return false;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return false;
  const path = url.pathname;

  if (path === "/plan" || path.startsWith("/plan/")) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(SHELL_CACHE);
        try {
          const resp = await helpers.fetchWithTimeout(req, 2500);
          if (!helpers.isOriginUnavailable(resp) && resp.status === 200) {
            cache.put(req, resp.clone());
            return resp;
          }
        } catch {
          // Offline or host sleeping behind Wake Portal
        }
        return (await cache.match(req)) || (await cache.match("/plan")) || fetch(req);
      })(),
    );
    return true;
  }

  if (/^\/api\/trips\/[^/]+\/plan$/.test(path)) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(DATA_CACHE);
        try {
          const resp = await helpers.fetchWithTimeout(req, 3200);
          if (!helpers.isOriginUnavailable(resp) && resp.status === 200) {
            cache.put(req, resp.clone());
            return resp;
          }
          if (resp && (resp.status === 401 || resp.status === 403)) {
            return resp;
          }
        } catch {
          // Offline or sleeping
        }
        const cached = await cache.match(req);
        if (cached) {
          const headers = new Headers(cached.headers);
          headers.set("X-Travel-Offline-Cache", "1");
          return new Response(cached.body, {
            status: cached.status,
            statusText: cached.statusText,
            headers,
          });
        }
        return new Response(
          JSON.stringify({ detail: "Offline and no saved trip plan in cache yet." }),
          {
            status: 503,
            headers: {
              "Content-Type": "application/json",
              "X-Travel-Offline-Cache": "miss",
            },
          },
        );
      })(),
    );
    return true;
  }

  if (/^\/api\/trips\/[^/]+\/uploads\/[^/]+$/.test(path)) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(UPLOAD_CACHE);
        try {
          const resp = await fetch(req);
          if (resp && resp.ok) {
            const existing = await cache.match(req);
            if (existing) cache.put(req, resp.clone());
            return resp;
          }
        } catch {
          // Offline
        }
        const cached = await cache.match(req);
        if (cached) return cached;
        return new Response("Offline: attachment was not saved for offline viewing.", {
          status: 503,
          headers: { "Content-Type": "text/plain" },
        });
      })(),
    );
    return true;
  }

  return false;
};
""".strip()


def build_boot_payload(cfg: Settings) -> str:
    return json.dumps({
        "googleClientId": cfg.google_oauth_client_id,
        "travelOrigin": cfg.travel_origin,
        "wakeOrigin": cfg.wake_origin,
        "baseDomain": cfg.base_domain,
        "hasWakeHub": cfg.has_wake_hub,
        "adminAuthMode": cfg.admin_auth_mode,
        "memberDefaultModel": cfg.member_default_model,
        "memberDefaultEffort": cfg.member_default_effort,
        "adminDefaultModel": cfg.admin_default_model,
        "adminDefaultEffort": cfg.admin_default_effort,
        "sentryDsn": cfg.sentry_frontend_dsn,
        "sentryEnvironment": cfg.sentry_environment,
        "sentryRelease": cfg.sentry_release,
    }).replace("</", "<\\/")


def register_travel_shell_routes(
    app: FastAPI,
    *,
    settings: Settings,
    static_dir: Path,
) -> Callable[[str], str]:
    """Mount shared Toolbox UI + Travel shell routes, offline /plan pages, and /favicon.ico."""

    def _transform_index_html(html: str, static_url_fn: Callable[[str], str]) -> str:
        return (
            html.replace("__TRAVEL_BOOT_JSON__", build_boot_payload(settings))
            .replace('href="/static/icon.svg"', f'href="{static_url_fn("icon.svg")}"')
            .replace('src="/static/icon.svg"', f'src="{static_url_fn("icon.svg")}"')
        )

    static_url = register_shell_routes(
        app,
        settings=settings,
        static_dir=static_dir,
        include_advisor=True,
        extra_precache=["/", "/plan", "/manifest.json", "/favicon.ico"],
        extra_sw_routes_js=_TRAVEL_SW_EXTRA_ROUTES_JS,
        auto_precache_static=True,
        html_transform=_transform_index_html,
    )

    @app.get("/plan", response_class=HTMLResponse)
    @app.get("/plan/{trip_id}", response_class=HTMLResponse)
    def offline_plan_page(trip_id: str = "") -> HTMLResponse:
        del trip_id
        plan_file = static_dir / "plan.html"
        if not plan_file.is_file():
            return HTMLResponse("<h1>Offline Travel Plan</h1><p>UI not built yet.</p>")
        head_tags = toolbox_ui_head_tags("travel", include_advisor=False, include_importmap=True)
        boot = json.dumps({
            "wakeOrigin": settings.wake_origin,
            "baseDomain": settings.base_domain,
            "hasWakeHub": settings.has_wake_hub,
            "travelOrigin": settings.travel_origin,
        }).replace("</", "<\\/")
        html = (
            plan_file.read_text(encoding="utf-8")
            .replace("<!-- TOOLBOX_UI_HEAD -->", head_tags)
            .replace("__PLAN_BOOT_JSON__", boot)
            .replace('href="/static/plan.css"', f'href="{static_url("plan.css")}"')
            .replace('src="/static/plan.js"', f'src="{static_url("plan.js")}"')
            .replace('href="/static/icon.svg"', f'href="{static_url("icon.svg")}"')
        )
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(
            static_dir / "icon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    return static_url
