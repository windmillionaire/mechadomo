"""Concurrency and decompression-bomb safety tests for PIL.Image.MAX_IMAGE_PIXELS."""

from __future__ import annotations

import importlib.util
import sys
import threading
import types
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from typing import Any

import pytest

from toolbox_core.gemini_extract import ExtractionError, prepare_media_part
from toolbox_core.uploads import MAX_IMAGE_PIXELS, UploadError, process_image_bytes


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
