"""Isolated artifact preview server for Learn (shares artifacts.<domain> via /learn/p/{token}/...)."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response

from app.artifact_auth import LearnTokenSigner
from app.config import Settings

ALLOWED_TOP_DIRS = frozenset({"artifacts", "media"})
_BODY_CLOSE_RE = re.compile(r"</body\s*>", re.IGNORECASE)
_PRINT_BRIDGE = (
    '<script>(function(){window.addEventListener("message",function(e){'
    'if(e.source===window.parent&&e.data&&e.data.type==="learn:print"){window.print();}'
    "});})();</script>"
)


def _inject_print_bridge(raw_html: str) -> str:
    if "learn:print" in raw_html:
        return raw_html
    if _BODY_CLOSE_RE.search(raw_html):
        return _BODY_CLOSE_RE.sub(lambda m: f"{_PRINT_BRIDGE}{m.group(0)}", raw_html, count=1)
    return raw_html + _PRINT_BRIDGE


def create_artifact_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Learn Artifact Preview", docs_url=None, redoc_url=None, openapi_url=None)
    signer = LearnTokenSigner(settings.app_secret_key)
    ancestors = [settings.app_origin]
    if not settings.app_origin.lower().startswith("https://"):
        ancestors.extend(["http://127.0.0.1:8190", "http://localhost:8190"])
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

    def _serve_scoped_file(token: str, rel_path: str) -> Response:
        scope = signer.verify_artifact_scope(token)
        if not scope:
            raise HTTPException(status_code=403, detail="Invalid or expired preview link.")
        user_id, lesson_id = scope

        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            raise HTTPException(status_code=400, detail="Invalid path.")
        if rel.parts[0] not in ALLOWED_TOP_DIRS:
            raise HTTPException(status_code=403, detail="Access restricted to artifacts and media.")
        if any(part.startswith(".") for part in rel.parts):
            raise HTTPException(status_code=403, detail="Hidden files are not served.")

        lesson_root = (settings.users_dir / user_id / "lessons" / lesson_id).resolve()
        allowed_root = (lesson_root / rel.parts[0]).resolve()
        try:
            allowed_root.relative_to(lesson_root)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Path escapes lesson workspace.") from exc

        candidate = (lesson_root / rel).resolve()
        try:
            candidate.relative_to(lesson_root)
            candidate.relative_to(allowed_root)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Path escapes lesson workspace.") from exc

        if candidate.is_dir():
            candidate = (candidate / "index.html").resolve()
            try:
                candidate.relative_to(lesson_root)
                candidate.relative_to(allowed_root)
            except ValueError as exc:
                raise HTTPException(status_code=403, detail="Path escapes lesson workspace.") from exc

        resolved_rel = candidate.relative_to(lesson_root)
        if any(part.startswith(".") for part in resolved_rel.parts):
            raise HTTPException(status_code=403, detail="Hidden files are not served.")

        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="Artifact file not found.")

        response: Response
        if resolved_rel.parts[0] == "artifacts" and candidate.suffix.lower() == ".html":
            raw_html = candidate.read_text(encoding="utf-8", errors="replace")
            response = HTMLResponse(_inject_print_bridge(raw_html))
        else:
            response = FileResponse(candidate)

        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Content-Security-Policy"] = csp
        return response

    @app.get("/learn/p/{token}/{rel_path:path}")
    def serve_prefixed_artifact(token: str, rel_path: str) -> Response:
        return _serve_scoped_file(token, rel_path)

    @app.get("/p/{token}/{rel_path:path}")
    def serve_direct_artifact(token: str, rel_path: str) -> Response:
        return _serve_scoped_file(token, rel_path)

    return app
