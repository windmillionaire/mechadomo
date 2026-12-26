from __future__ import annotations

import os
import types
from pathlib import Path
from typing import Any

import pytest
import requests
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from toolbox_core.bridges import (
    INTERNAL_TOKEN_HEADER,
    fetch_internal_bridge,
    verify_internal_bridge_request,
)
from toolbox_core.config import find_monorepo_root
from toolbox_core.overrides import (
    clear_override_caches,
    get_override_errors,
    load_custom_json,
    load_custom_prompt,
    merge_managed_markdown,
)
from toolbox_core.testing import assert_ux_and_autofill_hygiene


def test_verify_internal_bridge_request_security() -> None:
    app = FastAPI()
    state = {"token": "bridge-secret-token-xyz"}

    @app.get("/internal/context")
    def internal_ctx(request: Request) -> dict[str, bool]:
        verify_internal_bridge_request(request, state["token"])
        return {"ok": True}

    client = TestClient(app)

    # Valid token on loopback TestClient succeeds.
    assert (
        client.get("/internal/context", headers={INTERNAL_TOKEN_HEADER: state["token"]}).status_code
        == 200
    )

    # Bearer fallback also works on loopback without proxy headers.
    assert (
        client.get("/internal/context", headers={"Authorization": f"Bearer {state['token']}"}).status_code
        == 200
    )

    # Missing or wrong token rejected with 403.
    assert client.get("/internal/context").status_code == 403
    assert client.get("/internal/context", headers={INTERNAL_TOKEN_HEADER: "wrong"}).status_code == 403

    # Any Cloudflare / proxy header rejected even with valid token!
    for hdr in ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "x-real-ip"):
        r = client.get(
            "/internal/context",
            headers={INTERNAL_TOKEN_HEADER: state["token"], hdr: "1.2.3.4"},
        )
        assert r.status_code == 403, f"Expected 403 when {hdr} is present"

    # Unconfigured bridge token returns 503.
    state["token"] = ""
    assert (
        client.get("/internal/context", headers={INTERNAL_TOKEN_HEADER: "any"}).status_code == 503
    )

    # Non-loopback client host rejected directly with 403.
    fake_remote_req = types.SimpleNamespace(
        client=types.SimpleNamespace(host="203.0.113.42"),
        headers={INTERNAL_TOKEN_HEADER: "tok"},
    )
    with pytest.raises(HTTPException) as exc_info:
        verify_internal_bridge_request(fake_remote_req, "tok")  # type: ignore[arg-type]
    assert exc_info.value.status_code == 403

    # IPv6 loopback allowed.
    fake_ipv6_req = types.SimpleNamespace(
        client=types.SimpleNamespace(host="::1"),
        headers={INTERNAL_TOKEN_HEADER: "tok"},
    )
    verify_internal_bridge_request(fake_ipv6_req, "tok")  # type: ignore[arg-type]


def test_fetch_internal_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    assert fetch_internal_bridge("", "tok") is None
    assert fetch_internal_bridge("http://127.0.0.1:8100/internal/context", "") is None

    seen: dict[str, Any] = {}

    class _FakeResp:
        def __init__(self, status_code: int, payload: Any) -> None:
            self.status_code = status_code
            self._payload = payload

        def json(self) -> Any:
            if isinstance(self._payload, Exception):
                raise self._payload
            return self._payload

    def _fake_get(url: str, *, params: Any, headers: dict[str, str], timeout: float) -> _FakeResp:
        seen.update({"url": url, "params": params, "headers": headers, "timeout": timeout})
        return _FakeResp(200, {"found": True, "total": 123})

    monkeypatch.setattr("toolbox_core.bridges.requests.get", _fake_get)
    res = fetch_internal_bridge(
        "http://127.0.0.1:8100/internal/context",
        "secret-tok",
        params={"email": "alice@example.com"},
        timeout=2.5,
    )
    assert res == {"found": True, "total": 123}
    assert seen["headers"] == {INTERNAL_TOKEN_HEADER: "secret-tok"}
    assert seen["timeout"] == 2.5

    # Non-200 degrades to None.
    monkeypatch.setattr(
        "toolbox_core.bridges.requests.get",
        lambda *a, **kw: _FakeResp(503, {"error": "down"}),
    )
    assert fetch_internal_bridge("http://127.0.0.1:8100/internal/context", "secret-tok") is None

    # Non-dict JSON degrades to None.
    monkeypatch.setattr(
        "toolbox_core.bridges.requests.get",
        lambda *a, **kw: _FakeResp(200, [1, 2, 3]),
    )
    assert fetch_internal_bridge("http://127.0.0.1:8100/internal/context", "secret-tok") is None

    # Network error degrades to None.
    def _net_err(*_a: Any, **_kw: Any) -> Any:
        raise requests.ConnectionError("refused")

    monkeypatch.setattr("toolbox_core.bridges.requests.get", _net_err)
    assert fetch_internal_bridge("http://127.0.0.1:8100/internal/context", "secret-tok") is None


def test_overrides_prompt_json_errors_and_markdown_merge(tmp_path: Path) -> None:
    clear_override_caches()
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    # Missing prompt returns "".
    assert load_custom_prompt(data_dir) == ""

    prompt_file = data_dir / "custom_prompt.md"
    prompt_file.write_text("  Always show totals in USD.  \n", encoding="utf-8")
    assert load_custom_prompt(data_dir) == "Always show totals in USD."

    # Updates on mtime change.
    prompt_file.write_text("Prefer bullet points.", encoding="utf-8")
    st = prompt_file.stat()
    os.utime(prompt_file, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))
    assert load_custom_prompt(data_dir) == "Prefer bullet points."

    # Invalid JSON records error in inspectable registry.
    rules_file = data_dir / "custom_tax_rules.json"
    rules_file.write_text("{not valid json", encoding="utf-8")
    assert load_custom_json(data_dir, "custom_tax_rules.json") is None
    errs = get_override_errors(data_dir)
    assert "custom_tax_rules.json" in errs

    # Type/validator failure records error.
    rules_file.write_text('{"rate": -5}', encoding="utf-8")
    st2 = rules_file.stat()
    os.utime(rules_file, ns=(st2.st_atime_ns, st2.st_mtime_ns + 4_000_000))

    def _validate(doc: dict[str, Any]) -> None:
        if doc.get("rate", 0) < 0:
            raise ValueError("rate must be non-negative")

    assert (
        load_custom_json(data_dir, "custom_tax_rules.json", expected_type=dict, validator=_validate)
        is None
    )
    assert "rate must be non-negative" in get_override_errors(data_dir)["custom_tax_rules.json"]

    # Fixing file clears error and returns parsed dict.
    rules_file.write_text('{"rate": 0.24}', encoding="utf-8")
    st3 = rules_file.stat()
    os.utime(rules_file, ns=(st3.st_atime_ns, st3.st_mtime_ns + 6_000_000))
    assert load_custom_json(
        data_dir, "custom_tax_rules.json", expected_type=dict, validator=_validate
    ) == {"rate": 0.24}
    assert get_override_errors(data_dir) == {}

    # Managed markdown merge preserves user notes below marker and is idempotent.
    initial = merge_managed_markdown("", "# Managed Header v1\n\nRule 1.")
    assert "<!-- toolbox:user-notes -->" in initial
    assert merge_managed_markdown(initial, "# Managed Header v1\n\nRule 1.") == initial

    with_notes = initial + "- Keep my custom rule!\n- Also check Q4.\n"
    regenerated = merge_managed_markdown(with_notes, "# Managed Header v2\n\nRule 2.")
    assert regenerated.startswith("# Managed Header v2\n\nRule 2.")
    assert "- Keep my custom rule!\n- Also check Q4.\n" in regenerated
    assert regenerated.count("<!-- toolbox:user-notes -->") == 1
    assert merge_managed_markdown(regenerated, "# Managed Header v2\n\nRule 2.") == regenerated


def _write_compliant_static_app(root: Path) -> Path:
    static = root / "app" / "static"
    static.mkdir(parents=True)
    (static / "index.html").write_text(
        """<!doctype html>
<html>
<body>
  <div id="google-signin-slot"></div>
  <form id="auth-form" data-auth-form="true">
    <input id="auth-email" type="email">
  </form>
  <form id="item-form" autocomplete="off">
    <input id="item-name" type="text" autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
    <input id="item-flag" type="checkbox">
    <textarea id="item-notes" autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"></textarea>
  </form>
</body>
</html>
""",
        encoding="utf-8",
    )
    (static / "styles.css").write_text(
        """#google-signin-slot iframe {
  color-scheme: light;
  background: transparent;
}
""",
        encoding="utf-8",
    )
    (static / "app.js").write_text(
        """const darkSchemeMedia = window.matchMedia("(prefers-color-scheme: dark)");
function disableAutofill(el) {
  el.setAttribute("autocomplete", "off");
  el.setAttribute("data-1p-ignore", "true");
  el.setAttribute("data-lpignore", "true");
  el.setAttribute("data-bwignore", "true");
  el.setAttribute("data-form-type", "other");
  return el;
}
function renderSignIn() {
  const theme = darkSchemeMedia.matches ? "filled_black" : "outline";
  return [document.getElementById("google-signin-slot"), theme];
}
darkSchemeMedia.addEventListener("change", renderSignIn);
function addDynamicRow() {
  const inp = disableAutofill(document.createElement("input"));
  inp.type = "text";
  const form = document.getElementById("item-form");
  form.append(inp);
}
// Never call alert("blocked") in real code!
""",
        encoding="utf-8",
    )
    return root


def test_assert_ux_and_autofill_hygiene_passes_and_catches_violations(tmp_path: Path) -> None:
    app_root = _write_compliant_static_app(tmp_path / "good-app")
    assert_ux_and_autofill_hygiene(app_root)

    # Missing autocomplete="off" on non-auth <form>.
    bad_form = _write_compliant_static_app(tmp_path / "bad-form")
    idx = bad_form / "app" / "static" / "index.html"
    idx.write_text(idx.read_text(encoding="utf-8").replace('autocomplete="off"', "", 1), encoding="utf-8")
    with pytest.raises(AssertionError, match="missing autocomplete='off'"):
        assert_ux_and_autofill_hygiene(bad_form)

    # Missing autofill attrs on JS-created <input>.
    bad_js_inp = _write_compliant_static_app(tmp_path / "bad-js-inp")
    app_js = bad_js_inp / "app" / "static" / "app.js"
    app_js.write_text(
        app_js.read_text(encoding="utf-8").replace(
            'disableAutofill(document.createElement("input"))',
            'document.createElement("input")',
        ),
        encoding="utf-8",
    )
    with pytest.raises(AssertionError, match="dynamically created <input>"):
        assert_ux_and_autofill_hygiene(bad_js_inp)

    # Missing dark-mode Google Sign-In CSS.
    bad_gis = _write_compliant_static_app(tmp_path / "bad-gis")
    (bad_gis / "app" / "static" / "styles.css").write_text("body { margin: 0; }\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="color-scheme: light"):
        assert_ux_and_autofill_hygiene(bad_gis)

    # Native alert() call caught.
    bad_popup = _write_compliant_static_app(tmp_path / "bad-popup")
    js_p = bad_popup / "app" / "static" / "app.js"
    js_p.write_text(js_p.read_text(encoding="utf-8") + '\nalert("oops");\n', encoding="utf-8")
    with pytest.raises(AssertionError, match="native popup"):
        assert_ux_and_autofill_hygiene(bad_popup)

    # Missing DOM ID caught, and ignored_ids escape hatch works.
    bad_id = _write_compliant_static_app(tmp_path / "bad-id")
    js_id = bad_id / "app" / "static" / "app.js"
    js_id.write_text(
        js_id.read_text(encoding="utf-8") + '\ndocument.getElementById("dynamic-ghost");\n',
        encoding="utf-8",
    )
    with pytest.raises(AssertionError, match="dynamic-ghost"):
        assert_ux_and_autofill_hygiene(bad_id)
    assert_ux_and_autofill_hygiene(bad_id, ignored_ids={"dynamic-ghost"})


def test_assert_ux_and_autofill_hygiene_on_real_monorepo_apps() -> None:
    root = find_monorepo_root(Path(__file__))
    assert root is not None
    assert_ux_and_autofill_hygiene(root / "apps" / "spending-tracker")
    assert_ux_and_autofill_hygiene(
        root / "apps" / "language-lab",
        ignored_ids={"reveal-card-btn", "yt-player-inner"},
    )
    assert_ux_and_autofill_hygiene(root / "apps" / "travel-planner")
