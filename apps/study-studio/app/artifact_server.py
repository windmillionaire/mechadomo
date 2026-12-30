from __future__ import annotations

import html
import re
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response

from app.artifact_auth import ArtifactTokenSigner
from app.config import Settings
from app.practice_tests import (
    is_valid_practice_test_slug,
    render_existing_practice_test_html,
)

ALLOWED_TOP_DIRS = frozenset({"artifacts", "uploads"})
_PRACTICE_TEST_PRIVATE_FILES = frozenset({"test.json", "submission.json", "results.json"})
_EMBEDDABLE_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
_BODY_CLOSE_RE = re.compile(r"</body\s*>", re.IGNORECASE)
_ARTIFACT_PRINT_BRIDGE = (
    '<script>(function(){window.addEventListener("message",function(e){'
    'if(e.data&&e.data.type==="study-studio:print"){window.print();}'
    "});})();</script>"
)


def _render_embedded_image_html(filename: str) -> str:
    safe_title = html.escape(filename, quote=True)
    safe_src = quote(filename, safe="")
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<meta name=\"color-scheme\" content=\"light dark\">"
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
        f"<img src=\"{safe_src}\" alt=\"{safe_title}\">"
        "</body></html>"
    )


def _inject_print_bridge(html: str) -> str:
    if "study-studio:print" in html:
        return html
    if _BODY_CLOSE_RE.search(html):
        return _BODY_CLOSE_RE.sub(lambda m: f"{_ARTIFACT_PRINT_BRIDGE}{m.group(0)}", html, count=1)
    return html + _ARTIFACT_PRINT_BRIDGE


def create_artifact_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Study Studio Artifact Preview", docs_url=None, redoc_url=None, openapi_url=None)
    signer = ArtifactTokenSigner(settings.app_secret_key)
    ancestors = [settings.study_origin]
    if not settings.study_origin.lower().startswith("https://"):
        ancestors.extend(["http://127.0.0.1:8080", "http://localhost:8080"])
    frame_ancestors = " ".join(dict.fromkeys(a for a in ancestors if a))
    csp = (
        "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob: "
        "https://cdn.jsdelivr.net https://unpkg.com; "
        "form-action 'none'; base-uri 'self'; "
        f"frame-ancestors {frame_ancestors};"
    )

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/p/{token}/{rel_path:path}")
    def serve_artifact_file(token: str, rel_path: str, embed: bool = False) -> Response:
        scope = signer.verify_artifact_scope(token)
        if not scope:
            raise HTTPException(status_code=403, detail="Invalid or expired preview link.")
        user_id, topic_id = scope

        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            raise HTTPException(status_code=400, detail="Invalid path.")
        if rel.parts[0] not in ALLOWED_TOP_DIRS:
            raise HTTPException(status_code=403, detail="Access restricted to artifacts and uploads.")
        if any(part.startswith(".") for part in rel.parts):
            raise HTTPException(status_code=403, detail="Hidden files are not served.")

        topic_root = (settings.users_dir / user_id / "topics" / topic_id).resolve()
        allowed_root = (topic_root / rel.parts[0]).resolve()
        try:
            allowed_root.relative_to(topic_root)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Path escapes topic workspace.") from exc

        candidate = (topic_root / rel).resolve()
        try:
            candidate.relative_to(topic_root)
            candidate.relative_to(allowed_root)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Path escapes topic workspace.") from exc

        if candidate.is_dir():
            candidate = (candidate / "index.html").resolve()
            try:
                candidate.relative_to(topic_root)
                candidate.relative_to(allowed_root)
            except ValueError as exc:
                raise HTTPException(status_code=403, detail="Path escapes topic workspace.") from exc

        resolved_rel = candidate.relative_to(topic_root)
        if any(part.startswith(".") for part in resolved_rel.parts):
            raise HTTPException(status_code=403, detail="Hidden files are not served.")

        if (
            len(resolved_rel.parts) >= 3
            and resolved_rel.parts[0] == "artifacts"
            and is_valid_practice_test_slug(resolved_rel.parts[1])
            and resolved_rel.parts[-1].lower() in _PRACTICE_TEST_PRIVATE_FILES
        ):
            raise HTTPException(
                status_code=403,
                detail="Practice test data files are not directly accessible.",
            )

        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="Artifact file not found.")

        response: Response
        if (
            resolved_rel.parts[0] == "artifacts"
            and len(resolved_rel.parts) >= 2
            and candidate.name == "index.html"
            and is_valid_practice_test_slug(resolved_rel.parts[1])
        ):
            live_html = render_existing_practice_test_html(candidate.parent, resolved_rel.parts[1])
            response = HTMLResponse(live_html) if live_html is not None else FileResponse(candidate)
        elif resolved_rel.parts[0] == "artifacts" and candidate.suffix.lower() == ".html":
            raw_html = candidate.read_text(encoding="utf-8", errors="replace")
            response = HTMLResponse(_inject_print_bridge(raw_html))
        elif embed and resolved_rel.parts[0] == "uploads" and candidate.suffix.lower() in _EMBEDDABLE_IMAGE_EXTS:
            response = HTMLResponse(_render_embedded_image_html(candidate.name))
        else:
            response = FileResponse(candidate)

        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Content-Security-Policy"] = csp
        return response

    return app
