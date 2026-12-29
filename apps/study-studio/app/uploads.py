from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.practice_tests import PRACTICE_TEST_KIND, summarize_test_weakness
from toolbox_core.uploads import (
    CONVERT_TO_JPEG,
    DEFAULT_ALLOWED_EXTENSIONS,
    MAX_IMAGE_EDGE,
    MAX_UPLOAD_BYTES,
    RESIZEABLE_IMAGES,
    SAFE_CHAR_RE,
    UploadError,
    process_image_bytes,
    save_upload_file,
)
from toolbox_core.uploads import sanitize_filename as _core_sanitize_filename

ALLOWED_EXTENSIONS = DEFAULT_ALLOWED_EXTENSIONS


def sanitize_filename(original: str) -> tuple[str, str]:
    return _core_sanitize_filename(original, allowed_extensions=ALLOWED_EXTENSIONS)


def _process_image(raw: bytes, ext: str) -> tuple[bytes, str, str]:
    return process_image_bytes(raw, ext, max_edge=MAX_IMAGE_EDGE)


def save_upload(topic_dir: Path, original_name: str, raw: bytes) -> tuple[str, str, int]:
    return save_upload_file(
        topic_dir,
        original_name,
        raw,
        subdir="uploads",
        allowed_extensions=ALLOWED_EXTENSIONS,
        max_bytes=MAX_UPLOAD_BYTES,
        max_edge=MAX_IMAGE_EDGE,
    )


__all__ = [
    "ALLOWED_EXTENSIONS",
    "CONVERT_TO_JPEG",
    "MAX_IMAGE_EDGE",
    "MAX_UPLOAD_BYTES",
    "RESIZEABLE_IMAGES",
    "SAFE_CHAR_RE",
    "UploadError",
    "_hydrate_practice_test_meta",
    "_process_image",
    "discover_artifacts",
    "sanitize_filename",
    "save_upload",
]


def _hydrate_practice_test_meta(test_dir: Path, raw_meta: dict[str, Any]) -> dict[str, Any]:
    tm = dict(raw_meta)
    has_weakness = isinstance(tm.get("focus_areas"), list) and isinstance(tm.get("missed_tags"), dict)
    if has_weakness:
        return tm

    res_file = test_dir / "results.json"
    test_file = test_dir / "test.json"
    if not res_file.is_file():
        tm.setdefault("focus_areas", [])
        tm.setdefault("missed_tags", {})
        tm.setdefault("missed_count", None)
        return tm

    try:
        results = json.loads(res_file.read_text(encoding="utf-8"))
        test_data = json.loads(test_file.read_text(encoding="utf-8")) if test_file.is_file() else {}
    except (OSError, json.JSONDecodeError):
        tm.setdefault("focus_areas", [])
        tm.setdefault("missed_tags", {})
        tm.setdefault("missed_count", None)
        return tm

    if not isinstance(results, dict):
        tm.setdefault("focus_areas", [])
        tm.setdefault("missed_tags", {})
        tm.setdefault("missed_count", None)
        return tm

    focus_areas, missed_tags, missed_count = summarize_test_weakness(
        test_data if isinstance(test_data, dict) else {},
        results,
    )
    tm["focus_areas"] = focus_areas
    tm["missed_tags"] = missed_tags
    tm["missed_count"] = missed_count
    if not tm.get("graded_at") and results.get("graded_at"):
        tm["graded_at"] = results["graded_at"]
    if tm.get("percent") is None and results.get("percent") is not None:
        tm["percent"] = results["percent"]
    if tm.get("earned_points") is None and results.get("earned_points") is not None:
        tm["earned_points"] = results["earned_points"]
    if tm.get("total_points") is None and results.get("total_points") is not None:
        tm["total_points"] = results["total_points"]
    return tm


def discover_artifacts(topic_dir: Path) -> list[dict[str, Any]]:
    artifacts_dir = topic_dir / "artifacts"
    if not artifacts_dir.is_dir():
        return []

    items: list[dict[str, Any]] = []
    for child in sorted(artifacts_dir.iterdir()):
        if child.name.startswith("."):
            continue
        if child.is_dir() and (child / "index.html").is_file():
            index_file = child / "index.html"
            meta: dict[str, Any] = {}
            meta_file = child / "meta.json"
            if meta_file.is_file():
                try:
                    loaded = json.loads(meta_file.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        meta = loaded
                except (OSError, json.JSONDecodeError):
                    meta = {}
            item: dict[str, Any] = {
                "slug": child.name,
                "path": f"artifacts/{child.name}/index.html",
                "title": str(meta.get("title") or child.name.replace("-", " ").title()),
                "summary": str(meta.get("summary") or ""),
                "kind": str(meta.get("kind") or "artifact"),
                "updated_at": index_file.stat().st_mtime,
            }
            if isinstance(meta.get("test_meta"), dict):
                item["test_meta"] = (
                    _hydrate_practice_test_meta(child, meta["test_meta"])
                    if item["kind"] == PRACTICE_TEST_KIND
                    else meta["test_meta"]
                )
            items.append(item)
        elif child.is_file() and child.suffix.lower() == ".html":
            items.append({
                "slug": child.stem,
                "path": f"artifacts/{child.name}",
                "title": child.stem.replace("-", " ").title(),
                "summary": "",
                "kind": "artifact",
                "updated_at": child.stat().st_mtime,
            })

    items.sort(key=lambda item: item["updated_at"], reverse=True)
    return items
