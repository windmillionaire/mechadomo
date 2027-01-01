"""Shared isolated artifact preview server and HMAC scope token signer for Mechadomo apps.

Provides one security-audited implementation of:
- Short-lived HMAC-signed ``(user_id, scope_id)`` preview tokens (``ScopedArtifactTokenSigner``)
- Strict path-traversal, dot-file, top-directory allowlist, and symlink containment checks
- Isolated framing Content-Security-Policy (``build_artifact_preview_csp``)
- Safe postMessage print-bridge injection (``inject_print_bridge``) and dark/light image wrapping
  (``render_embedded_image_html``)
- Ready-to-mount FastAPI preview app factory (``create_artifact_preview_app``) supporting both
  direct ``/p/{token}/...`` and app-prefixed ``/<app>/p/{token}/...`` routes on shared
  ``artifacts.<domain>`` origins.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response

from toolbox_core.auth import TokenSigner

DEFAULT_ARTIFACT_TOKEN_MAX_AGE = 12 * 3600
_BODY_CLOSE_RE = re.compile(r"</body\s*>", re.IGNORECASE)


class ScopedArtifactTokenSigner:
    """Short-lived HMAC-signed token scoping artifact preview requests to ``(user_id, scope_id)``."""

    def __init__(
        self,
        secret_key: str,
        *,
        salt: str,
        scope_key: str = "t",
        cookie_name: str = "toolbox_session",
        max_age_seconds: int = DEFAULT_ARTIFACT_TOKEN_MAX_AGE,
    ) -> None:
        self._scope_key = scope_key
        self._max_age = max_age_seconds
        self._signer = TokenSigner(
            secret_key,
            cookie_name=cookie_name,
            salt=salt,
            max_age_seconds=max_age_seconds,
        )

    def sign_artifact_scope(self, user_id: str, scope_id: str) -> str:
        return self._signer.sign({"u": user_id, self._scope_key: scope_id})

    def verify_artifact_scope(self, token: str) -> tuple[str, str] | None:
        data = self._signer.verify(token, max_age=self._max_age)
        if (
            isinstance(data, dict)
            and isinstance(data.get("u"), str)
            and isinstance(data.get(self._scope_key), str)
        ):
            return data["u"], data[self._scope_key]
        return None


def build_artifact_preview_csp(
    app_origin: str,
    *,
    dev_port: int | None = None,
    extra_frame_ancestors: Sequence[str] = (),
) -> str:
    """Build the isolated Content-Security-Policy header for previewed HTML artifacts."""
    ancestors: list[str] = [app_origin]
    if dev_port is not None and not app_origin.lower().startswith("https://"):
        ancestors.extend([f"http://127.0.0.1:{dev_port}", f"http://localhost:{dev_port}"])
    ancestors.extend(extra_frame_ancestors)
    frame_ancestors = " ".join(dict.fromkeys(a for a in ancestors if a))
    return (
        "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob: "
        "https://cdn.jsdelivr.net https://unpkg.com; "
        "form-action 'none'; base-uri 'self'; "
        f"frame-ancestors {frame_ancestors};"
    )


def inject_print_bridge(
    raw_html: str,
    message_type: str,
    *,
    require_parent_source: bool = True,
) -> str:
    """Inject a minimal postMessage -> ``window.print()`` listener into an HTML artifact."""
    if not message_type or message_type in raw_html:
        return raw_html
    type_literal = json.dumps(message_type)
    source_guard = "e.source===window.parent&&" if require_parent_source else ""
    bridge = (
        '<script>(function(){window.addEventListener("message",function(e){'
        f"if({source_guard}e.data&&e.data.type==={type_literal}){{window.print();}}"
        "});})();</script>"
    )
    if _BODY_CLOSE_RE.search(raw_html):
        return _BODY_CLOSE_RE.sub(lambda m: f"{bridge}{m.group(0)}", raw_html, count=1)
    return raw_html + bridge


def render_embedded_image_html(filename: str) -> str:
    """Render a light/dark-aware responsive wrapper page for an embedded image preview."""
    safe_title = html.escape(filename, quote=True)
    safe_src = quote(filename, safe="")
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light dark">'
        f"<title>{safe_title}</title>"
        "<style>"
        ":root{color-scheme:light dark;--bg:#f8f7f4;--surface:#ffffff;--border:#dedad1;}"
        "@media(prefers-color-scheme:dark){:root{--bg:#131518;--surface:#1b1e23;--border:#303640;}}"
        "*{box-sizing:border-box}"
        "html,body{margin:0;height:100%;background:var(--bg);}"
        "body{display:grid;place-items:center;padding:1rem;overflow:auto;}"
        "img{display:block;max-width:100%;max-height:calc(100dvh - 2rem);width:auto;height:auto;"
        "object-fit:contain;border-radius:10px;border:1px solid var(--border);background:var(--surface);}"
        "</style></head><body>"
        f'<img src="{safe_src}" alt="{safe_title}">'
        "</body></html>"
    )


def create_artifact_preview_app(
    *,
    title: str,
    verify_scope: Callable[[str], tuple[str, str] | None],
    resolve_scope_root: Callable[[str, str], Path],
    allowed_top_dirs: AbstractSet[str],
    app_origin: str,
    dev_port: int | None = None,
    extra_frame_ancestors: Sequence[str] = (),
    print_message_type: str = "",
    require_parent_print_source: bool = True,
    print_bridge_top_dirs: AbstractSet[str] = frozenset({"artifacts"}),
    route_prefixes: Sequence[str] = ("/p",),
    scope_label: str = "workspace",
    guard_file: Callable[[Path, Path], None] | None = None,
    custom_response: Callable[[Path, Path, bool], Response | None] | None = None,
) -> FastAPI:
    """Create a hardened FastAPI isolated artifact preview app."""
    app = FastAPI(title=title, docs_url=None, redoc_url=None, openapi_url=None)
    allowed_dirs = frozenset(allowed_top_dirs)
    print_dirs = frozenset(print_bridge_top_dirs)
    allowed_dirs_desc = " and ".join(sorted(allowed_dirs))
    csp = build_artifact_preview_csp(
        app_origin,
        dev_port=dev_port,
        extra_frame_ancestors=extra_frame_ancestors,
    )

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    def _serve_scoped_file(token: str, rel_path: str, embed: bool = False) -> Response:
        scope = verify_scope(token)
        if not scope:
            raise HTTPException(status_code=403, detail="Invalid or expired preview link.")
        user_id, scope_id = scope

        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            raise HTTPException(status_code=400, detail="Invalid path.")
        if rel.parts[0] not in allowed_dirs:
            raise HTTPException(
                status_code=403,
                detail=f"Access restricted to {allowed_dirs_desc}.",
            )
        if any(part.startswith(".") for part in rel.parts):
            raise HTTPException(status_code=403, detail="Hidden files are not served.")

        scope_root = resolve_scope_root(user_id, scope_id).resolve()
        allowed_root = (scope_root / rel.parts[0]).resolve()
        try:
            allowed_root.relative_to(scope_root)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=f"Path escapes {scope_label}.") from exc

        candidate = (scope_root / rel).resolve()
        try:
            candidate.relative_to(scope_root)
            candidate.relative_to(allowed_root)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=f"Path escapes {scope_label}.") from exc

        if candidate.is_dir():
            candidate = (candidate / "index.html").resolve()
            try:
                candidate.relative_to(scope_root)
                candidate.relative_to(allowed_root)
            except ValueError as exc:
                raise HTTPException(status_code=403, detail=f"Path escapes {scope_label}.") from exc

        resolved_rel = candidate.relative_to(scope_root)
        if any(part.startswith(".") for part in resolved_rel.parts):
            raise HTTPException(status_code=403, detail="Hidden files are not served.")

        if guard_file is not None:
            guard_file(candidate, resolved_rel)

        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="Artifact file not found.")

        response: Response | None = None
        if custom_response is not None:
            response = custom_response(candidate, resolved_rel, embed)

        if response is None:
            if (
                print_message_type
                and resolved_rel.parts[0] in print_dirs
                and candidate.suffix.lower() == ".html"
            ):
                raw_html = candidate.read_text(encoding="utf-8", errors="replace")
                response = HTMLResponse(
                    inject_print_bridge(
                        raw_html,
                        print_message_type,
                        require_parent_source=require_parent_print_source,
                    )
                )
            else:
                response = FileResponse(candidate)

        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Content-Security-Policy"] = csp
        return response

    seen_prefixes: set[str] = set()
    for raw_prefix in route_prefixes:
        prefix = "/" + raw_prefix.strip("/")
        if prefix in seen_prefixes:
            continue
        seen_prefixes.add(prefix)
        app.add_api_route(
            f"{prefix}/{{token}}/{{rel_path:path}}",
            _serve_scoped_file,
            methods=["GET"],
        )

    return app


__all__ = [
    "DEFAULT_ARTIFACT_TOKEN_MAX_AGE",
    "ScopedArtifactTokenSigner",
    "build_artifact_preview_csp",
    "create_artifact_preview_app",
    "inject_print_bridge",
    "render_embedded_image_html",
]
