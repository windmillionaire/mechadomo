"""Concurrency and decompression-bomb safety tests for PIL.Image.MAX_IMAGE_PIXELS."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import threading
import types
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from typing import Any, cast

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

import toolbox_core
from toolbox_core.gemini_extract import ExtractionError, prepare_media_part
from toolbox_core.uploads import (
    MAX_IMAGE_PIXELS,
    ParsedFormRequest,
    ParsedUpload,
    UploadError,
    parse_multipart_or_json,
    process_image_bytes,
    read_request_body_capped,
    read_upload_capped,
)


class _FakeImage:
    def __init__(self, size: tuple[int, int]) -> None:
        self.size = size

    def __enter__(self) -> _FakeImage:
        return self

    def __exit__(self, *_args: Any) -> None:
        return None

    def thumbnail(self, max_size: tuple[int, int], _resample: Any) -> None:
        self.size = max_size

    def convert(self, _mode: str) -> _FakeImage:
        return self

    def save(self, buf: BytesIO, *, format: str, **_kwargs: Any) -> None:
        buf.write(f"ENCODED-{format}".encode("ascii"))


def test_pil_pixel_limit_initialized_once_and_never_mutated_concurrently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_lock = threading.Lock()
    limit_writes: list[Any] = []
    observed_bad: list[Any] = []

    class _TrackingImageModule(types.ModuleType):
        def __init__(self) -> None:
            super().__init__("PIL.Image")
            super().__setattr__("MAX_IMAGE_PIXELS", 89_478_485)
            super().__setattr__("Resampling", types.SimpleNamespace(LANCZOS=1))

        def __setattr__(self, name: str, value: Any) -> None:
            if name == "MAX_IMAGE_PIXELS":
                with write_lock:
                    limit_writes.append(value)
            super().__setattr__(name, value)

    fake_image_mod = _TrackingImageModule()

    def _open(_bio: BytesIO) -> _FakeImage:
        if fake_image_mod.MAX_IMAGE_PIXELS != MAX_IMAGE_PIXELS:
            observed_bad.append(fake_image_mod.MAX_IMAGE_PIXELS)
        return _FakeImage((120, 80))

    fake_image_mod.open = _open  # type: ignore[attr-defined]

    fake_image_ops = types.ModuleType("PIL.ImageOps")

    def _transpose(img: _FakeImage) -> _FakeImage:
        if fake_image_mod.MAX_IMAGE_PIXELS != MAX_IMAGE_PIXELS:
            observed_bad.append(fake_image_mod.MAX_IMAGE_PIXELS)
        return img

    fake_image_ops.exif_transpose = _transpose  # type: ignore[attr-defined]

    fake_pil = types.ModuleType("PIL")
    fake_pil.Image = fake_image_mod  # type: ignore[attr-defined]
    fake_pil.ImageOps = fake_image_ops  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "PIL", fake_pil)
    monkeypatch.setitem(sys.modules, "PIL.Image", fake_image_mod)
    monkeypatch.setitem(sys.modules, "PIL.ImageOps", fake_image_ops)

    # Synchronize all threads at the starting gate so initialization itself is contended.
    barrier = threading.Barrier(6)

    def _worker(idx: int) -> None:
        barrier.wait(timeout=5.0)
        for step in range(30):
            if (idx + step) % 2 == 0:
                out, ext, mime = process_image_bytes(
                    b"fake-png", ".png", max_edge=64, max_pixels=100_000
                )
                assert ext == ".png" and mime == "image/png" and out == b"ENCODED-PNG"
            else:
                part, mime = prepare_media_part(
                    b"fake-png", "image/png", "test.png", max_image_dim=64, max_pixels=100_000
                )
                assert mime == "image/png" and part["inline_data"]["data"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(_worker, i) for i in range(6)]
        for fut in futures:
            fut.result()

    assert observed_bad == []
    assert limit_writes == [MAX_IMAGE_PIXELS]
    assert fake_image_mod.MAX_IMAGE_PIXELS == MAX_IMAGE_PIXELS


@pytest.mark.skipif(importlib.util.find_spec("PIL") is None, reason="Pillow optional in core venv")
def test_pil_pixel_limit_real_pillow_when_installed() -> None:
    image_mod: Any = importlib.import_module("PIL.Image")

    buf = BytesIO()
    image_mod.new("RGB", (120, 80), color=(12, 34, 56)).save(buf, format="PNG")
    raw_png = buf.getvalue()

    out, ext, mime = process_image_bytes(raw_png, ".png", max_edge=64, max_pixels=100_000)
    assert ext == ".png" and mime == "image/png" and out
    expected = image_mod.MAX_IMAGE_PIXELS
    assert isinstance(expected, int) and 0 < expected <= MAX_IMAGE_PIXELS

    with pytest.raises(UploadError, match="pixel limit"):
        process_image_bytes(raw_png, ".png", max_edge=64, max_pixels=100)
    assert image_mod.MAX_IMAGE_PIXELS == expected


def test_lazy_pixel_limit_blocks_bombs_before_pixel_decode(monkeypatch: pytest.MonkeyPatch) -> None:
    transpose_called = False

    class _FakeBombImage:
        def __init__(self, size: tuple[int, int]) -> None:
            self.size = size

        def __enter__(self) -> _FakeBombImage:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

    class _FakeDecompressionBombError(Exception):
        pass

    fake_image_mod = types.ModuleType("PIL.Image")
    fake_image_mod.MAX_IMAGE_PIXELS = 89_478_485  # type: ignore[attr-defined]
    fake_image_mod.DecompressionBombError = _FakeDecompressionBombError  # type: ignore[attr-defined]
    fake_image_mod.open = lambda _bio: _FakeBombImage((6000, 6000))  # type: ignore[attr-defined]

    def _forbid_transpose(_img: Any) -> Any:
        nonlocal transpose_called
        transpose_called = True
        raise AssertionError("exif_transpose must not decode pixels after size check fails")

    fake_image_ops = types.ModuleType("PIL.ImageOps")
    fake_image_ops.exif_transpose = _forbid_transpose  # type: ignore[attr-defined]

    fake_pil = types.ModuleType("PIL")
    fake_pil.Image = fake_image_mod  # type: ignore[attr-defined]
    fake_pil.ImageOps = fake_image_ops  # type: ignore[attr-defined]

    fake_heif = types.ModuleType("pillow_heif")
    fake_heif.register_heif_opener = lambda: None  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "PIL", fake_pil)
    monkeypatch.setitem(sys.modules, "PIL.Image", fake_image_mod)
    monkeypatch.setitem(sys.modules, "PIL.ImageOps", fake_image_ops)
    monkeypatch.setitem(sys.modules, "pillow_heif", fake_heif)

    # 6000x6000 = 36,000,000 > 25,000,000 -> rejected before exif_transpose()
    with pytest.raises(UploadError, match="pixel limit"):
        process_image_bytes(b"fake-png", ".png")
    assert transpose_called is False
    assert fake_image_mod.MAX_IMAGE_PIXELS == MAX_IMAGE_PIXELS

    with pytest.raises(ExtractionError, match="pixel limit") as png_exc:
        prepare_media_part(b"fake-png", "image/png", "bomb.png")
    assert png_exc.value.status_code == 400
    assert transpose_called is False

    with pytest.raises(ExtractionError, match="pixel limit") as heic_exc:
        prepare_media_part(b"fake-heic", "image/heic", "bomb.heic")
    assert heic_exc.value.status_code == 400
    assert transpose_called is False

    # Pillow's own DecompressionBombError on Image.open also maps cleanly to UploadError / ExtractionError.
    def _raise_bomb(_bio: Any) -> Any:
        raise _FakeDecompressionBombError("exceeds limit")

    fake_image_mod.open = _raise_bomb  # type: ignore[attr-defined]
    with pytest.raises(UploadError, match="pixel safety limit"):
        process_image_bytes(b"fake-png", ".png")

    with pytest.raises(ExtractionError, match="pixel safety limit") as bomb_exc:
        prepare_media_part(b"fake-png", "image/png", "bomb.png")
    assert bomb_exc.value.status_code == 400


# ---------------------------------------------------------------------------
# Streaming Capped Request / Upload Readers & Unified parse_multipart_or_json
# ---------------------------------------------------------------------------


def test_upload_helpers_top_level_exports() -> None:
    for sym in (
        "ParsedUpload",
        "ParsedFormRequest",
        "read_request_body_capped",
        "read_upload_capped",
        "parse_multipart_or_json",
    ):
        assert hasattr(toolbox_core, sym)


class _FakeStreamRequest:
    def __init__(
        self,
        chunks: list[bytes],
        *,
        headers: dict[str, str] | None = None,
        form_data: Any = None,
    ) -> None:
        self._chunks = list(chunks)
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.chunks_read = 0
        self._form_data = form_data

    async def stream(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            self.chunks_read += 1
            yield chunk

    async def form(self) -> Any:
        if isinstance(self._form_data, Exception):
            raise self._form_data
        return self._form_data


class _FakeUploadFile:
    def __init__(
        self,
        chunks: list[bytes],
        *,
        filename: str = "file.bin",
        content_type: str = "application/octet-stream",
    ) -> None:
        self._chunks = list(chunks)
        self._idx = 0
        self.filename = filename
        self.content_type = content_type
        self.read_calls = 0
        self.closed = False

    async def read(self, _size: int = -1) -> bytes:
        self.read_calls += 1
        if self._idx >= len(self._chunks):
            return b""
        chunk = self._chunks[self._idx]
        self._idx += 1
        return chunk

    async def close(self) -> None:
        self.closed = True


class _FakeFormData:
    def __init__(self, items: list[tuple[str, Any]]) -> None:
        self._items = items
        self.closed = False

    def multi_items(self) -> list[tuple[str, Any]]:
        return list(self._items)

    async def close(self) -> None:
        self.closed = True


def test_read_request_body_capped_enforces_content_length_and_streaming_ceiling() -> None:
    # 1. Early Content-Length 413 does NOT iterate stream() at all.
    req_cl = _FakeStreamRequest([b"a" * 100], headers={"content-length": "9999"})
    with pytest.raises(HTTPException) as exc_cl:
        asyncio.run(read_request_body_capped(cast(Request, req_cl), max_bytes=128))
    assert exc_cl.value.status_code == 413
    assert req_cl.chunks_read == 0

    # 2. Chunked stream (no Content-Length) aborts mid-stream without reading trailing chunks.
    req_chunked = _FakeStreamRequest([b"a" * 60, b"b" * 60, b"c" * 60, b"d" * 60])
    with pytest.raises(HTTPException) as exc_stream:
        asyncio.run(read_request_body_capped(cast(Request, req_chunked), max_bytes=100))
    assert exc_stream.value.status_code == 413
    assert req_chunked.chunks_read == 2

    # 3. Valid body concatenates all chunks cleanly.
    req_ok = _FakeStreamRequest([b"hel", b"lo ", b"world"])
    assert asyncio.run(read_request_body_capped(cast(Request, req_ok), max_bytes=100)) == b"hello world"


def test_read_upload_capped_streams_chunks_and_always_closes() -> None:
    # Normal read closes upload handle.
    up_ok = _FakeUploadFile([b"abc", b"def"])
    assert asyncio.run(read_upload_capped(up_ok, max_bytes=10)) == b"abcdef"
    assert up_ok.closed is True

    # Oversized upload aborts early with 413 AND closes handle in finally.
    up_big = _FakeUploadFile([b"x" * 50, b"y" * 60, b"z" * 100])
    with pytest.raises(HTTPException) as exc_big:
        asyncio.run(read_upload_capped(up_big, max_bytes=100))
    assert exc_big.value.status_code == 413
    assert up_big.read_calls == 2
    assert up_big.closed is True

    # CancelledError during read still closes handle in finally.
    class _CancellingUpload(_FakeUploadFile):
        async def read(self, _size: int = -1) -> bytes:
            raise asyncio.CancelledError()

    up_cancel = _CancellingUpload([])
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(read_upload_capped(up_cancel, max_bytes=100))
    assert up_cancel.closed is True


def test_parse_multipart_or_json_stdlib_fallback_offloads_to_worker_thread_and_enforces_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import toolbox_core.uploads as uploads_mod

    observed_threads: list[int] = []
    real_parser = uploads_mod._parse_multipart_bytes_stdlib

    def _spy_parser(*args: Any, **kwargs: Any) -> ParsedFormRequest:
        observed_threads.append(threading.get_ident())
        return real_parser(*args, **kwargs)

    monkeypatch.setattr(uploads_mod, "_parse_multipart_bytes_stdlib", _spy_parser)

    app = FastAPI()
    loop_threads: list[int] = []

    @app.post("/upload")
    async def _upload(request: Request) -> dict[str, Any]:
        loop_threads.append(threading.get_ident())
        parsed = await parse_multipart_or_json(
            request,
            max_file_bytes=64,
            max_total_bytes=4096,
            max_files=2,
            lowercase_field_names=True,
        )
        first_match = parsed.first_file("files", "file")
        return {
            "note": parsed.first_field("note", "text"),
            "tags": parsed.fields.get("tags", []),
            "files": [
                {"field": f.field_name, "name": f.filename, "ct": f.content_type, "len": len(f.data)}
                for f in parsed.files
            ],
            "first_name": first_match.filename if first_match is not None else "",
            "files_for_count": len(parsed.files_for("files")),
        }

    @app.post("/upload-no-json")
    async def _upload_no_json(request: Request) -> dict[str, Any]:
        await parse_multipart_or_json(request, allow_json=False)
        return {"ok": True}

    client = TestClient(app)

    # Multipart with 2 files + field (forces stdlib BytesParser when python-multipart is absent)
    r_ok = client.post(
        "/upload",
        data={"Note": "hello", "Tags": "a"},
        files=[
            ("Files", ("one.txt", b"12345", "text/plain")),
            ("Files", ("two.png", b"\x89PNG\r\n", "image/png")),
        ],
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["note"] == "hello"
    assert body["files_for_count"] == 2
    assert body["first_name"] == "one.txt"
    assert observed_threads and loop_threads
    # Stdlib BytesParser ran off the asyncio event-loop thread!
    assert observed_threads[-1] != loop_threads[-1]

    # Single file exceeding max_file_bytes -> 413
    r_big_file = client.post(
        "/upload",
        files={"file": ("big.bin", b"x" * 100, "application/octet-stream")},
    )
    assert r_big_file.status_code == 413

    # Too many files (> max_files=2) -> 400
    r_too_many = client.post(
        "/upload",
        files=[
            ("files", ("1.txt", b"a", "text/plain")),
            ("files", ("2.txt", b"b", "text/plain")),
            ("files", ("3.txt", b"c", "text/plain")),
        ],
    )
    assert r_too_many.status_code == 400

    # JSON parsing (bool, list, dict, lowercase keys)
    r_json = client.post(
        "/upload",
        json={"Note": "from-json", "Tags": ["x", "y"], "Active": True, "Meta": {"k": 1}},
    )
    assert r_json.status_code == 200
    assert r_json.json()["note"] == "from-json"
    assert r_json.json()["tags"] == ["x", "y"]

    # allow_json=False rejects JSON with 415
    assert client.post("/upload-no-json", json={"a": 1}).status_code == 415

    # Invalid JSON / non-object JSON -> 400; unsupported Content-Type -> 415
    assert client.post("/upload", content=b"{bad", headers={"content-type": "application/json"}).status_code == 400
    assert client.post("/upload", json=[1, 2, 3]).status_code == 400
    assert client.post("/upload", content=b"<xml/>", headers={"content-type": "text/xml"}).status_code == 415

    # URL-encoded form fallback
    r_urlenc = client.post(
        "/upload",
        content=b"Note=url+encoded&Tags=one&Tags=two",
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert r_urlenc.status_code == 200
    assert r_urlenc.json()["note"] == "url encoded"
    assert r_urlenc.json()["tags"] == ["one", "two"]


def test_parse_multipart_or_json_python_multipart_path_closes_all_uploads_on_413_and_max_files() -> None:
    # 1. File 2 exceeds aggregate max_total_bytes -> 413 AND all UploadFiles + FormData closed!
    up1 = _FakeUploadFile([b"a" * 60], filename="a.bin")
    up2 = _FakeUploadFile([b"b" * 60, b"c" * 60], filename="b.bin")
    up3 = _FakeUploadFile([b"d" * 10], filename="c.bin")
    form = _FakeFormData([("note", "hi"), ("files", up1), ("files", up2), ("files", up3)])
    req = _FakeStreamRequest([], headers={"content-type": "multipart/form-data; boundary=xyz"}, form_data=form)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            parse_multipart_or_json(
                cast(Request, req),
                max_file_bytes=100,
                max_total_bytes=100,
                max_files=5,
            )
        )
    assert exc_info.value.status_code == 413
    assert up1.closed and up2.closed and up3.closed and form.closed

    # 2. Exceeding max_files returns 400 before reading excess named file AND closes all handles.
    u_a = _FakeUploadFile([b"1"], filename="1.txt")
    u_b = _FakeUploadFile([b"2"], filename="2.txt")
    u_c = _FakeUploadFile([b"3" * 999], filename="3.txt")
    form2 = _FakeFormData([("files", u_a), ("files", u_b), ("files", u_c)])
    req2 = _FakeStreamRequest([], headers={"content-type": "multipart/form-data; boundary=xyz"}, form_data=form2)

    with pytest.raises(HTTPException) as exc_many:
        asyncio.run(
            parse_multipart_or_json(
                cast(Request, req2),
                max_file_bytes=100,
                max_files=2,
            )
        )
    assert exc_many.value.status_code == 400
    assert u_c.read_calls == 0
    assert u_a.closed and u_b.closed and u_c.closed and form2.closed

    # 3. Empty unselected file input (filename="" and data=b"") is skipped cleanly.
    u_empty = _FakeUploadFile([b""], filename="", content_type="application/octet-stream")
    u_real = _FakeUploadFile([b"ok"], filename="ok.txt", content_type="text/plain")
    form3 = _FakeFormData([("file", u_empty), ("file", u_real), ("note", "keep")])
    req3 = _FakeStreamRequest([], headers={"content-type": "multipart/form-data; boundary=xyz"}, form_data=form3)

    parsed = asyncio.run(parse_multipart_or_json(cast(Request, req3)))
    assert len(parsed.files) == 1
    assert isinstance(parsed.files[0], ParsedUpload)
    assert parsed.files[0].filename == "ok.txt"
    assert parsed.first_field("note") == "keep"
    assert u_empty.closed and u_real.closed and form3.closed
