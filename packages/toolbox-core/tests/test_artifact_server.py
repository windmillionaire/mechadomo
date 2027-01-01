"""Unit tests for toolbox_core.artifact_server shared isolated preview runtime."""

from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from toolbox_core.artifact_server import (
    ScopedArtifactTokenSigner,
    build_artifact_preview_csp,
    create_artifact_preview_app,
    inject_print_bridge,
    render_embedded_image_html,
)


def test_scoped_artifact_token_signer_roundtrip_and_isolation() -> None:
    signer_a = ScopedArtifactTokenSigner("test-secret-key-0123456789", salt="app-a-v1", scope_key="t")
    signer_b = ScopedArtifactTokenSigner("test-secret-key-0123456789", salt="app-b-v1", scope_key="l")

    tok = signer_a.sign_artifact_scope("u1", "topic_1")
    assert signer_a.verify_artifact_scope(tok) == ("u1", "topic_1")
    assert signer_b.verify_artifact_scope(tok) is None
    assert signer_a.verify_artifact_scope("invalid-token") is None


def test_inject_print_bridge_and_image_wrapper() -> None:
    out = inject_print_bridge("<html><body><h1>Hello</h1></body></html>", "demo:print")
    assert '"demo:print"' in out
    assert "e.source===window.parent" in out
    # Idempotent
    assert inject_print_bridge(out, "demo:print") == out

    no_parent_guard = inject_print_bridge(
        "<p>Hi</p>", "demo:print", require_parent_source=False
    )
    assert "e.source===window.parent" not in no_parent_guard
    assert '"demo:print"' in no_parent_guard

    img_html = render_embedded_image_html('photo "1".png')
    assert "photo &quot;1&quot;.png" in img_html
    assert 'src="photo%20%221%22.png"' in img_html


def test_create_artifact_preview_app_security_and_hooks(tmp_path: Path) -> None:
    signer = ScopedArtifactTokenSigner("secret-key-9876543210", salt="demo-artifact-v1", scope_key="s")
    scope_dir = tmp_path / "u1" / "items" / "item1"
    (scope_dir / "artifacts" / "demo").mkdir(parents=True)
    (scope_dir / "artifacts" / "demo" / "index.html").write_text(
        "<html><body><main>Demo</main></body></html>",
        encoding="utf-8",
    )
    (scope_dir / "artifacts" / "demo" / "secret.json").write_text('{"a":1}', encoding="utf-8")
    (scope_dir / "artifacts" / ".hidden.txt").write_text("hidden", encoding="utf-8")
    (scope_dir / "uploads").mkdir(parents=True)
    (scope_dir / "uploads" / "img.png").write_bytes(b"\x89PNG\r\n")
    outside = tmp_path / "outside.txt"
    outside.write_text("escape", encoding="utf-8")
    (scope_dir / "artifacts" / "link.txt").symlink_to(outside)

    def _guard(_candidate: Path, rel: Path) -> None:
        if rel.name == "secret.json":
            raise HTTPException(status_code=403, detail="Private file blocked.")

    def _custom(candidate: Path, rel: Path, embed: bool):
        if embed and rel.parts[0] == "uploads" and candidate.suffix == ".png":
            return HTMLResponse(render_embedded_image_html(candidate.name))
        return None

    app = create_artifact_preview_app(
        title="Demo Preview",
        verify_scope=signer.verify_artifact_scope,
        resolve_scope_root=lambda u, s: tmp_path / u / "items" / s,
        allowed_top_dirs={"artifacts", "uploads"},
        app_origin="http://localhost:8190",
        dev_port=8190,
        print_message_type="demo:print",
        route_prefixes=("/demo/p", "/p"),
        scope_label="demo workspace",
        guard_file=_guard,
        custom_response=_custom,
    )
    client = TestClient(app)
    tok = signer.sign_artifact_scope("u1", "item1")

    assert client.get("/healthz").json() == {"ok": True}

    # Prefixed + direct routes + directory index.html + print bridge + headers
    res = client.get(f"/demo/p/{tok}/artifacts/demo")
    assert res.status_code == 200
    assert '"demo:print"' in res.text
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["Referrer-Policy"] == "no-referrer"
    assert res.headers["Cache-Control"] == "private, no-store"
    assert "http://127.0.0.1:8190" in res.headers["Content-Security-Policy"]

    res_direct = client.get(f"/p/{tok}/artifacts/demo/index.html")
    assert res_direct.status_code == 200

    # Embedded image wrapper
    res_img = client.get(f"/p/{tok}/uploads/img.png?embed=true")
    assert res_img.status_code == 200
    assert '<img src="img.png"' in res_img.text

    # Security guards: bad token, disallowed top dir, hidden file, symlink escape, guard hook, missing file
    assert client.get("/p/bad/artifacts/demo/index.html").status_code == 403
    assert client.get(f"/p/{tok}/other/file.txt").status_code == 403
    assert client.get(f"/p/{tok}/artifacts/.hidden.txt").status_code == 403
    assert client.get(f"/p/{tok}/artifacts/link.txt").status_code == 403
    assert client.get(f"/p/{tok}/artifacts/demo/secret.json").status_code == 403
    assert client.get(f"/p/{tok}/artifacts/missing.html").status_code == 404

    csp_https = build_artifact_preview_csp("https://demo.example.com", dev_port=8190)
    assert "127.0.0.1" not in csp_https
    assert "frame-ancestors https://demo.example.com;" in csp_https
