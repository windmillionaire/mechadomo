from __future__ import annotations

import base64
import builtins
import json
import sys
import threading
import types
from io import BytesIO
from typing import Any

import pytest
import requests
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    GEMINI_API_BASE,
    ExtractionError,
    extract_structured_json,
    prepare_media_part,
    register_extract_endpoint,
    resolve_media_mime,
)

SAMPLE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING"},
        "amount": {"type": "NUMBER", "nullable": True},
    },
    "required": ["title"],
}


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: Any = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self.ok = 200 <= status_code < 400
        self._payload = payload
        self.text = text

    def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _gemini_ok_body(obj: Any, *, include_thought: bool = False) -> dict[str, Any]:
    parts: list[dict[str, Any]] = []
    if include_thought:
        parts.append({"thought": True, "text": "thinking through the fields..."})
    parts.append({"text": obj if isinstance(obj, str) else json.dumps(obj)})
    return {
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": parts,
                }
            }
        ],
        "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 20},
    }


def test_resolve_media_mime_normalizes_content_type_and_extensions() -> None:
    assert resolve_media_mime("image/jpg; charset=binary") == "image/jpeg"
    assert resolve_media_mime("IMAGE/PNG") == "image/png"
    assert resolve_media_mime("application/octet-stream", "receipt.HEIC") == "image/heic"
    assert resolve_media_mime("", "statement.pdf") == "application/pdf"
    assert resolve_media_mime("", "photo.webp") == "image/webp"


def test_prepare_media_part_png_and_pdf_and_validation() -> None:
    png_bytes = b"\x89PNG\r\n\x1a\nfake-png-payload"
    part, mime = prepare_media_part(png_bytes, "image/png", "shot.png")
    assert mime == "image/png"
    assert part == {
        "inline_data": {
            "mime_type": "image/png",
            "data": base64.b64encode(png_bytes).decode("ascii"),
        }
    }

    pdf_bytes = b"%PDF-1.4\n%fake-pdf"
    pdf_part, pdf_mime = prepare_media_part(pdf_bytes, "application/octet-stream", "invoice.pdf")
    assert pdf_mime == "application/pdf"
    assert pdf_part["inline_data"]["mime_type"] == "application/pdf"
    assert base64.b64decode(pdf_part["inline_data"]["data"]) == pdf_bytes

    with pytest.raises(ExtractionError) as empty_exc:
        prepare_media_part(b"", "image/png", "empty.png")
    assert empty_exc.value.status_code == 400

    with pytest.raises(ExtractionError) as big_exc:
        prepare_media_part(b"x" * 1025, "image/png", "huge.png", max_bytes=1024)
    assert big_exc.value.status_code == 413

    with pytest.raises(ExtractionError) as bad_type_exc:
        prepare_media_part(b"hello", "text/plain", "note.txt")
    assert bad_type_exc.value.status_code == 400


def test_prepare_media_part_heic_missing_optional_deps_raises_gracefully(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_import = builtins.__import__

    def _blocking_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name in {"pillow_heif", "PIL"} or name.startswith("PIL."):
            raise ImportError(f"simulated missing {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocking_import)
    with pytest.raises(ExtractionError, match="HEIC/HEIF conversion is unavailable") as exc_info:
        prepare_media_part(b"heic-raw", "image/heic", "photo.heic")
    assert exc_info.value.status_code == 400


def test_prepare_media_part_heic_conversion_and_oversized_resize_with_mocked_pillow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: dict[str, Any] = {"heif_registered": False, "thumb_calls": [], "saved_formats": []}

    class _FakeImage:
        def __init__(self, size: tuple[int, int]) -> None:
            self.size = size

        def __enter__(self) -> _FakeImage:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def thumbnail(self, max_size: tuple[int, int], _resample: Any) -> None:
            events["thumb_calls"].append((self.size, max_size))
            self.size = max_size

        def convert(self, mode: str) -> _FakeImage:
            events["converted_mode"] = mode
            return self

        def save(self, buf: BytesIO, *, format: str, **_kwargs: Any) -> None:
            events["saved_formats"].append(format)
            buf.write(f"ENCODED-{format}".encode("ascii"))

    fake_image_mod = types.ModuleType("PIL.Image")
    fake_image_mod.Resampling = types.SimpleNamespace(LANCZOS=1)  # type: ignore[attr-defined]
    fake_image_mod.open = lambda _bio: _FakeImage((4000, 3000))  # type: ignore[attr-defined]

    fake_image_ops = types.ModuleType("PIL.ImageOps")
    fake_image_ops.exif_transpose = lambda img: img  # type: ignore[attr-defined]

    fake_pil = types.ModuleType("PIL")
    fake_pil.Image = fake_image_mod  # type: ignore[attr-defined]
    fake_pil.ImageOps = fake_image_ops  # type: ignore[attr-defined]

    fake_heif = types.ModuleType("pillow_heif")
    fake_heif.register_heif_opener = lambda: events.__setitem__("heif_registered", True)  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "PIL", fake_pil)
    monkeypatch.setitem(sys.modules, "PIL.Image", fake_image_mod)
    monkeypatch.setitem(sys.modules, "PIL.ImageOps", fake_image_ops)
    monkeypatch.setitem(sys.modules, "pillow_heif", fake_heif)

    # HEIC gets converted to JPEG and resized down to max_image_dim.
    heic_part, heic_mime = prepare_media_part(
        b"raw-heic",
        "application/octet-stream",
        "iphone.heic",
        max_image_dim=1024,
    )
    assert events["heif_registered"] is True
    assert heic_mime == "image/jpeg"
    assert base64.b64decode(heic_part["inline_data"]["data"]) == b"ENCODED-JPEG"
    assert events["thumb_calls"][-1] == ((4000, 3000), (1024, 1024))

    # Oversized PNG gets resized down while keeping image/png MIME.
    png_part, png_mime = prepare_media_part(
        b"raw-large-png",
        "image/png",
        "wide.png",
        max_image_dim=1600,
    )
    assert png_mime == "image/png"
    assert base64.b64decode(png_part["inline_data"]["data"]) == b"ENCODED-PNG"
    assert events["thumb_calls"][-1] == ((4000, 3000), (1600, 1600))


def test_extract_structured_json_text_only(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float) -> _FakeResponse:
        captured.update({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return _FakeResponse(200, _gemini_ok_body({"title": "Coffee Shop", "amount": 6.75}, include_thought=True))

    monkeypatch.setattr("toolbox_core.gemini_extract.requests.post", _fake_post)

    result = extract_structured_json(
        api_key="test-key-123",
        system_prompt="Extract receipt fields.",
        response_schema=SAMPLE_SCHEMA,
        text="Coffee Shop $6.75",
    )
    assert result == {"title": "Coffee Shop", "amount": 6.75}
    assert captured["url"] == f"{GEMINI_API_BASE}/{DEFAULT_GEMINI_MODEL}:generateContent"
    assert captured["headers"] == {
        "x-goog-api-key": "test-key-123",
        "Content-Type": "application/json",
    }
    assert captured["timeout"] == 45.0
    body = captured["json"]
    assert body["systemInstruction"] == {"parts": [{"text": "Extract receipt fields."}]}
    assert body["contents"] == [{"role": "user", "parts": [{"text": "Coffee Shop $6.75"}]}]
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["generationConfig"]["responseSchema"] == SAMPLE_SCHEMA
    assert body["generationConfig"]["temperature"] == 0.1


def test_extract_structured_json_image_only_and_text_plus_image_and_pdf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_payloads: list[dict[str, Any]] = []

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float) -> _FakeResponse:
        seen_payloads.append(json)
        return _FakeResponse(200, _gemini_ok_body({"title": "Parsed", "amount": 42.0}))

    monkeypatch.setattr("toolbox_core.gemini_extract.requests.post", _fake_post)

    # Image only
    res_img = extract_structured_json(
        api_key="k",
        system_prompt="Extract.",
        response_schema=SAMPLE_SCHEMA,
        media_bytes=b"\x89PNG\r\n\x1a\nimg",
        mime_type="image/png",
        filename="receipt.png",
    )
    assert res_img == {"title": "Parsed", "amount": 42.0}
    img_parts = seen_payloads[-1]["contents"][0]["parts"]
    assert img_parts[0]["inline_data"]["mime_type"] == "image/png"
    assert isinstance(img_parts[1]["text"], str) and img_parts[1]["text"]

    # Text + image together
    res_both = extract_structured_json(
        api_key="k",
        system_prompt="Extract.",
        response_schema=SAMPLE_SCHEMA,
        text="Tip was cash",
        media_bytes=b"\xff\xd8\xffjpeg",
        mime_type="image/jpeg",
        filename="bill.jpg",
    )
    assert res_both == {"title": "Parsed", "amount": 42.0}
    both_parts = seen_payloads[-1]["contents"][0]["parts"]
    assert both_parts[0]["inline_data"]["mime_type"] == "image/jpeg"
    assert both_parts[1] == {"text": "Tip was cash"}

    # PDF document
    res_pdf = extract_structured_json(
        api_key="k",
        system_prompt="Extract PDF.",
        response_schema=SAMPLE_SCHEMA,
        media_bytes=b"%PDF-1.7\ncontent",
        mime_type="application/pdf",
        filename="confirmation.pdf",
    )
    assert res_pdf == {"title": "Parsed", "amount": 42.0}
    pdf_parts = seen_payloads[-1]["contents"][0]["parts"]
    assert pdf_parts[0]["inline_data"]["mime_type"] == "application/pdf"


def test_extract_structured_json_validation_errors_without_http(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _must_not_call(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("requests.post should not be called on invalid input")

    monkeypatch.setattr("toolbox_core.gemini_extract.requests.post", _must_not_call)

    # Missing API key -> 503
    with pytest.raises(ExtractionError) as missing_key:
        extract_structured_json(
            api_key="   ",
            system_prompt="Extract.",
            response_schema=SAMPLE_SCHEMA,
            text="hello",
        )
    assert missing_key.value.status_code == 503

    # Both text and media empty -> 400
    with pytest.raises(ExtractionError) as empty_both:
        extract_structured_json(
            api_key="k",
            system_prompt="Extract.",
            response_schema=SAMPLE_SCHEMA,
            text="   ",
            media_bytes=None,
        )
    assert empty_both.value.status_code == 400

    # Oversized media -> 413
    with pytest.raises(ExtractionError) as oversized:
        extract_structured_json(
            api_key="k",
            system_prompt="Extract.",
            response_schema=SAMPLE_SCHEMA,
            media_bytes=b"0" * 2048,
            mime_type="image/png",
            max_bytes=1024,
        )
    assert oversized.value.status_code == 413


def test_extract_structured_json_retries_transient_503_and_handles_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"count": 0}

    def _flaky_post(*_args: Any, **_kwargs: Any) -> _FakeResponse:
        calls["count"] += 1
        if calls["count"] == 1:
            return _FakeResponse(503, {"error": {"message": "temporarily unavailable"}})
        return _FakeResponse(200, _gemini_ok_body('```json\n{"title": "Recovered"}\n```'))

    monkeypatch.setattr("toolbox_core.gemini_extract.requests.post", _flaky_post)
    monkeypatch.setattr("toolbox_core.gemini_extract.time.sleep", lambda _s: None)

    recovered = extract_structured_json(
        api_key="k",
        system_prompt="Extract.",
        response_schema=SAMPLE_SCHEMA,
        text="retry me",
    )
    assert recovered == {"title": "Recovered"}
    assert calls["count"] == 2

    # Permanent 400 error is NOT retried
    calls["count"] = 0

    def _bad_req(*_args: Any, **_kwargs: Any) -> _FakeResponse:
        calls["count"] += 1
        return _FakeResponse(400, {"error": {"message": "Invalid schema"}})

    monkeypatch.setattr("toolbox_core.gemini_extract.requests.post", _bad_req)
    with pytest.raises(ExtractionError, match="Invalid schema") as bad_exc:
        extract_structured_json(
            api_key="k",
            system_prompt="Extract.",
            response_schema=SAMPLE_SCHEMA,
            text="bad request",
        )
    assert bad_exc.value.status_code == 400
    assert calls["count"] == 1

    # Network error -> 503
    def _net_fail(*_args: Any, **_kwargs: Any) -> Any:
        raise requests.ConnectionError("dns failed")

    monkeypatch.setattr("toolbox_core.gemini_extract.requests.post", _net_fail)
    with pytest.raises(ExtractionError) as net_exc:
        extract_structured_json(
            api_key="k",
            system_prompt="Extract.",
            response_schema=SAMPLE_SCHEMA,
            text="offline",
            max_retries=0,
        )
    assert net_exc.value.status_code == 503


def test_extract_structured_json_malformed_and_non_object_json_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Malformed JSON string inside candidate text
    monkeypatch.setattr(
        "toolbox_core.gemini_extract.requests.post",
        lambda *_a, **_kw: _FakeResponse(200, _gemini_ok_body("{not valid json")),
    )
    with pytest.raises(ExtractionError, match="Could not parse structured JSON") as bad_json:
        extract_structured_json(
            api_key="k",
            system_prompt="Extract.",
            response_schema=SAMPLE_SCHEMA,
            text="hello",
        )
    assert bad_json.value.status_code == 502

    # Non-object JSON (e.g. JSON array)
    monkeypatch.setattr(
        "toolbox_core.gemini_extract.requests.post",
        lambda *_a, **_kw: _FakeResponse(200, _gemini_ok_body("[1, 2, 3]")),
    )
    with pytest.raises(ExtractionError, match="non-object JSON") as non_obj:
        extract_structured_json(
            api_key="k",
            system_prompt="Extract.",
            response_schema=SAMPLE_SCHEMA,
            text="hello",
        )
    assert non_obj.value.status_code == 502

    # Empty candidates
    monkeypatch.setattr(
        "toolbox_core.gemini_extract.requests.post",
        lambda *_a, **_kw: _FakeResponse(200, {"candidates": []}),
    )
    with pytest.raises(ExtractionError, match="empty extraction response") as empty_resp:
        extract_structured_json(
            api_key="k",
            system_prompt="Extract.",
            response_schema=SAMPLE_SCHEMA,
            text="hello",
        )
    assert empty_resp.value.status_code == 502


def test_register_extract_endpoint_enforces_check_budget_and_records_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = FastAPI()
    gemini_calls = {"count": 0}
    recorded: list[tuple[dict[str, Any], str, dict[str, int], int]] = []
    budget_threads: list[int] = []
    budget_state = {"blocked": True}

    def _fake_post(*_args: Any, **_kwargs: Any) -> _FakeResponse:
        gemini_calls["count"] += 1
        return _FakeResponse(200, _gemini_ok_body({"title": "Receipt", "amount": 19.5}))

    monkeypatch.setattr("toolbox_core.gemini_extract.requests.post", _fake_post)

    def _check_budget(user: dict[str, Any]) -> None:
        budget_threads.append(threading.get_ident())
        if budget_state["blocked"]:
            raise HTTPException(status_code=429, detail="Monthly limit reached.")

    def _record_usage(user: dict[str, Any], model: str, usage: dict[str, int]) -> None:
        recorded.append((user, model, dict(usage), threading.get_ident()))

    register_extract_endpoint(
        app,
        "/api/extract-metered",
        schema=SAMPLE_SCHEMA,
        system_prompt="Extract fields.",
        get_current_user=lambda: {"email": "member@example.com", "role": "member"},
        api_key="test-key",
        model="gemini-helium",
        check_budget=_check_budget,
        record_usage=_record_usage,
    )

    # Also test async check_budget & record_usage hooks
    async_recorded: list[tuple[str, dict[str, int]]] = []

    async def _async_budget(_user: dict[str, Any]) -> None:
        return None

    async def _async_record(_user: dict[str, Any], model: str, usage: dict[str, int]) -> None:
        async_recorded.append((model, dict(usage)))

    register_extract_endpoint(
        app,
        "/api/extract-async-hooks",
        schema=SAMPLE_SCHEMA,
        system_prompt="Extract fields.",
        get_current_user=lambda: {"email": "member@example.com", "role": "member"},
        api_key="test-key",
        model="gemini-4-neon",
        check_budget=_async_budget,
        record_usage=_async_record,
    )

    client = TestClient(app)

    # 1. Over budget -> HTTP 429 BEFORE calling Gemini!
    r_denied = client.post("/api/extract-metered", json={"text": "Coffee $5"})
    assert r_denied.status_code == 429
    assert gemini_calls["count"] == 0
    assert recorded == []

    # 2. Under budget -> calls Gemini with usage capture and invokes record_usage
    budget_state["blocked"] = False
    r_ok = client.post("/api/extract-metered", json={"text": "Dinner $19.50"})
    assert r_ok.status_code == 200
    assert r_ok.json()["fields"] == {"title": "Receipt", "amount": 19.5}
    assert gemini_calls["count"] == 1
    assert len(recorded) == 1
    rec_user, rec_model, rec_usage, _ = recorded[0]
    assert rec_user["email"] == "member@example.com"
    assert rec_model == "gemini-helium"
    assert rec_usage == {
        "input_tokens": 50,
        "output_tokens": 20,
        "cached_tokens": 0,
        "total_tokens": 70,
    }

    # 3. Async hooks + base64 JSON media work seamlessly
    b64_png = base64.b64encode(b"\x89PNG\r\n\x1a\npayload").decode("ascii")
    r_async = client.post(
        "/api/extract-async-hooks",
        json={"media_base64": b64_png, "mime_type": "image/png", "filename": "shot.png"},
    )
    assert r_async.status_code == 200
    assert async_recorded == [("gemini-4-neon", rec_usage)]

    # 4. Invalid base64, control-char URL, and unsupported Content-Type rejected cleanly
    assert client.post("/api/extract-metered", json={"media_base64": "!!!not-base64!!!"}).status_code == 400
    assert (
        client.post("/api/extract-metered", json={"url": "https://example.com/\r\nbad"}).status_code
        == 400
    )
    assert (
        client.post(
            "/api/extract-metered",
            content=b"plain",
            headers={"content-type": "text/plain"},
        ).status_code
        == 415
    )
