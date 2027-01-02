"""Shared zero-build UI chassis delivery ("The Makita Battery") for Personal Toolbox apps.

Mounts static assets under ``/_toolbox/ui/v/<ui_hash>/...`` (collision-safe with the
Cloudflare Worker's ``/_toolbox/push/*`` endpoints), provides deterministic content-hash
URL helpers, catalog-driven Editorial Jewel head tags, Wake-Portal-aware Service Worker
generation, and the live ``/_toolbox/lab`` Component Kitchen-Sink Showcase.
"""

from __future__ import annotations

import hashlib
import html
import json
import mimetypes
import os
import re
import threading
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from toolbox_core.config import load_catalog_suite_apps
from toolbox_core.ui.lab import build_lab_csp_header, build_mock_extract_payload, render_lab_html

UI_DIR: Path = Path(__file__).resolve().parent
UI_STATIC_DIR: Path = UI_DIR / "static"

_SAFE_CSS_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")

_MIME_TYPES: dict[str, str] = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json; charset=utf-8",
}

_CORE_SW_UI_ASSETS: tuple[str, ...] = (
    "tokens.css",
    "base.css",
    "components.css",
    "advisor.css",
    "icons.svg",
    "ui.js",
    "motion.js",
    "action_menu.js",
    "icons.js",
    "suite.js",
    "tz.js",
    "push.js",
    "share.js",
    "memory.js",
    "settings.js",
    "dialog.js",
    "toast.js",
    "autofill.js",
    "advisor.js",
    "markdown.js",
    "url.js",
    "auth.js",
    "sample_banner.js",
    "offline_queue.js",
    "sw-runtime.js",
)

# Per-app Option A (soft-tinted Editorial Jewel) Android Web Push largeIcon glyphs.
_APP_PUSH_RULE_ICONS: dict[str, dict[str, str]] = {
    "health": {
        "morning": "push-icons/health-morning.png",
        "evening": "push-icons/health-evening.png",
        "medication": "push-icons/health-medication.png",
        "default": "push-icons/health-default.png",
    },
    "habits": {
        "morning": "push-icons/habits-morning.png",
        "evening": "push-icons/habits-evening.png",
        "checkin": "push-icons/habits-evening.png",
        "habit": "push-icons/habits-habit.png",
        "experiment": "push-icons/habits-experiment.png",
        "default": "push-icons/habits-default.png",
    },
    "decisions": {
        "revisit": "push-icons/decisions-revisit.png",
        "default": "push-icons/decisions-default.png",
    },
    "radar": {
        "daily": "push-icons/radar-daily.png",
        "default": "push-icons/radar-default.png",
    },
    "memory": {
        "daily_review": "push-icons/memory-daily.png",
        "default": "push-icons/memory-default.png",
    },
}
_FALLBACK_PUSH_ICON_REL = "push-icons/default-bell.png"


def push_icon_asset_path(
    app_key: str,
    kind: str = "default",
    *,
    prefix: str = "/_toolbox/ui",
) -> str:
    """Return a stable unversioned ``/_toolbox/ui/push-icons/*.png`` path for Worker push payloads.

    ``sw-runtime.js`` automatically upgrades this path to the current versioned ``SHELL_CACHE`` URL
    so push notification glyphs load offline even while the origin VM is asleep.
    """
    clean_prefix = _normalize_prefix(prefix)
    clean_key = re.sub(r"[^a-z0-9-]+", "-", str(app_key or "").strip().lower()).strip("-")
    clean_kind = str(kind or "default").strip().lower() or "default"
    app_map = _APP_PUSH_RULE_ICONS.get(clean_key, {})
    rel = app_map.get(clean_kind) or app_map.get("default") or _FALLBACK_PUSH_ICON_REL
    if not (UI_STATIC_DIR / rel).is_file():
        rel = _FALLBACK_PUSH_ICON_REL
    return f"{clean_prefix}/{rel}"

# Curated WCAG-verified Editorial Jewel foreground inks matching catalog.json apps.
_CURATED_APP_ACCENTS: dict[str, dict[str, str]] = {
    "study": {
        "name": "Study Studio",
        "hue": "Steel Navy",
        "light": "#1e4e79",
        "dark": "#6cb2eb",
        "fg_light": "#ffffff",
        "fg_dark": "#0c1926",
    },
    "travel": {
        "name": "Travel Planner",
        "hue": "Terracotta",
        "light": "#a84624",
        "dark": "#f09471",
        "fg_light": "#ffffff",
        "fg_dark": "#2b1006",
    },
    "portfolio": {
        "name": "Portfolio Planner",
        "hue": "Forest",
        "light": "#1e663b",
        "dark": "#6ed494",
        "fg_light": "#ffffff",
        "fg_dark": "#072413",
    },
    "spending": {
        "name": "Spending Tracker",
        "hue": "Plum",
        "light": "#7d2e5c",
        "dark": "#e38ec0",
        "fg_light": "#ffffff",
        "fg_dark": "#290b1c",
    },
    "health": {
        "name": "Health Tracker",
        "hue": "Pine Teal",
        "light": "#11645c",
        "dark": "#5cd3c5",
        "fg_light": "#ffffff",
        "fg_dark": "#062421",
    },
    "habits": {
        "name": "Habits",
        "hue": "Indigo",
        "light": "#4a3b96",
        "dark": "#a89cf2",
        "fg_light": "#ffffff",
        "fg_dark": "#151033",
    },
    "language": {
        "name": "Language Lab",
        "hue": "Ochre Bronze",
        "light": "#8f510c",
        "dark": "#f0b35c",
        "fg_light": "#ffffff",
        "fg_dark": "#261504",
    },
    "giving": {
        "name": "Giving Planner",
        "hue": "Olive Moss",
        "light": "#4a6318",
        "dark": "#add468",
        "fg_light": "#ffffff",
        "fg_dark": "#142104",
    },
    "decisions": {
        "name": "Decisions",
        "hue": "Cerulean Cyan",
        "light": "#0e6478",
        "dark": "#67d4ec",
        "fg_light": "#ffffff",
        "fg_dark": "#042029",
    },
    "schedule": {
        "name": "Schedule",
        "hue": "Cobalt Sapphire",
        "light": "#1d4ed8",
        "dark": "#8ab4ff",
        "fg_light": "#ffffff",
        "fg_dark": "#0a1938",
    },
    "learn": {
        "name": "Learn",
        "hue": "Deep Orchid",
        "light": "#7c2d8f",
        "dark": "#df9bf0",
        "fg_light": "#ffffff",
        "fg_dark": "#26092e",
    },
    "picks": {
        "name": "Picks",
        "hue": "Warm Umber",
        "light": "#7a4424",
        "dark": "#e8a57d",
        "fg_light": "#ffffff",
        "fg_dark": "#291408",
    },
    "radar": {
        "name": "Radar",
        "hue": "Garnet Crimson",
        "light": "#9b1c31",
        "dark": "#f27c8e",
        "fg_light": "#ffffff",
        "fg_dark": "#22060b",
    },
    "memory": {
        "name": "Memory",
        "hue": "Spruce Emerald",
        "light": "#146350",
        "dark": "#66d4b8",
        "fg_light": "#ffffff",
        "fg_dark": "#06241c",
    },
}

_HASH_LOCK = threading.Lock()
_HASH_CACHE: tuple[tuple[tuple[str, int, int], ...], str] | None = None

_DIR_HASH_LOCK = threading.Lock()
_DIR_HASH_CACHE: dict[Path, tuple[tuple[tuple[str, int, int], ...], str]] = {}

_ETAG_LOCK = threading.Lock()
_ETAG_CACHE: dict[Path, tuple[int, int, str]] = {}

_MODULEPRELOAD_LOCK = threading.Lock()
_MODULEPRELOAD_CACHE: dict[
    tuple[Path, str, str, str, tuple[tuple[str, str], ...]],
    tuple[tuple[str, str], ...],
] = {}
_EXCLUDED_ESM_FILENAMES: frozenset[str] = frozenset({"sw.js", "sw-runtime.js", "sw-extra.js"})

_ESM_COMMENT_STRIP_RE = re.compile(
    r'"(?:\\.|[^"\\\n])*"'
    r"|'(?:\\.|[^'\\\n])*'"
    r"|(?P<template>`(?:\\.|[^`\\])*`)"
    r"|(?P<line>(?<!:)(?<!\\)//[^\n]*)"
    r"|(?P<block>(?<![\\\[])/\*[\s\S]*?\*/)"
)
_STATIC_IMPORT_FROM_RE = re.compile(
    r"""(?:^|[;\n])\s*import\s+(?:(?:\*\s+as\s+[$\w]+|\{[^}]*\}|[$\w]+(?:\s*,\s*(?:\*\s+as\s+[$\w]+|\{[^}]*\}))?)\s+from\s+)(?P<q>["'])(?P<spec>[^"'\n]+)(?P=q)"""
)
_STATIC_IMPORT_SIDE_EFFECT_RE = re.compile(
    r"""(?:^|[;\n])\s*import\s+(?P<q>["'])(?P<spec>[^"'\n]+)(?P=q)"""
)
_STATIC_EXPORT_FROM_RE = re.compile(
    r"""(?:^|[;\n])\s*export\s+(?:\*(?:\s+as\s+[$\w]+)?|\{[^}]*\})\s+from\s+(?P<q>["'])(?P<spec>[^"'\n]+)(?P=q)"""
)


def _normalize_prefix(prefix: str) -> str:
    clean = "/" + prefix.strip("/")
    return "" if clean == "/" else clean


def _relative_luminance(hex_color: str) -> float:
    raw = hex_color.lstrip("#")
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    if len(raw) != 6:
        return 0.0
    try:
        r = int(raw[0:2], 16) / 255.0
        g = int(raw[2:4], 16) / 255.0
        b = int(raw[4:6], 16) / 255.0
    except ValueError:
        return 0.0

    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _pick_contrast_fg(hex_color: str) -> str:
    return "#111318" if _relative_luminance(hex_color) > 0.24 else "#ffffff"


def _safe_hex(color: str, fallback: str) -> str:
    cleaned = str(color or "").strip()
    return cleaned if _SAFE_CSS_COLOR_RE.match(cleaned) else fallback


def _dir_stat_snapshot(root: Path) -> tuple[tuple[str, int, int], ...]:
    if not root.is_dir():
        return ()
    entries: list[tuple[str, int, int]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        rel = path.relative_to(root).as_posix()
        entries.append((rel, st.st_mtime_ns, st.st_size))
    return tuple(entries)


def _hash_dir_snapshot(root: Path, snapshot: tuple[tuple[str, int, int], ...]) -> str:
    hasher = hashlib.sha256()
    for rel, _, _ in snapshot:
        path = root / rel
        hasher.update(rel.encode())
        hasher.update(b"\0")
        try:
            hasher.update(path.read_bytes())
        except OSError:
            continue
        hasher.update(b"\0")
    return hasher.hexdigest()[:12]


def _get_dir_version_hash(root: Path) -> str:
    resolved = root.expanduser().resolve()
    snapshot = _dir_stat_snapshot(resolved)
    with _DIR_HASH_LOCK:
        cached = _DIR_HASH_CACHE.get(resolved)
        if cached is not None and cached[0] == snapshot:
            return cached[1]

    digest = _hash_dir_snapshot(resolved, snapshot)
    with _DIR_HASH_LOCK:
        _DIR_HASH_CACHE[resolved] = (snapshot, digest)
    return digest


def get_ui_version_hash() -> str:
    """Return a deterministic 12-char SHA-256 hash over all files in ``toolbox_core/ui/static/``.

    Cached in memory and automatically refreshed if any file mtime or size changes.
    """
    global _HASH_CACHE
    snapshot = _dir_stat_snapshot(UI_STATIC_DIR)
    with _HASH_LOCK:
        if _HASH_CACHE is not None and _HASH_CACHE[0] == snapshot:
            return _HASH_CACHE[1]

    digest = _hash_dir_snapshot(UI_STATIC_DIR, snapshot)
    with _HASH_LOCK:
        _HASH_CACHE = (snapshot, digest)
    return digest


def ui_asset_url(filename: str, prefix: str = "/_toolbox/ui") -> str:
    """Return ``{prefix}/v/{get_ui_version_hash()}/{filename}``."""
    clean_prefix = _normalize_prefix(prefix)
    clean_name = str(filename or "").lstrip("/")
    return f"{clean_prefix}/v/{get_ui_version_hash()}/{clean_name}"


def get_app_accent(app_key: str | None, *, root_dir: Path | str | None = None) -> dict[str, str] | None:
    """Resolve an app's Editorial Jewel accent triplet from ``catalog.json`` (+ ``catalog.local.json``)."""
    key = str(app_key or "").strip().lower()
    if not key:
        return None

    catalog_apps = load_catalog_suite_apps(root_dir)
    for item in catalog_apps:
        if item.get("key") == key:
            curated = _CURATED_APP_ACCENTS.get(key) or {}
            light = _safe_hex(item.get("accent_light", ""), curated.get("light", "#1e663b"))
            dark = _safe_hex(item.get("accent_dark", ""), curated.get("dark", "#6ed494"))
            fg_light = _safe_hex(curated.get("fg_light", ""), _pick_contrast_fg(light))
            fg_dark = _safe_hex(curated.get("fg_dark", ""), _pick_contrast_fg(dark))
            return {
                "key": key,
                "name": str(item.get("name") or curated.get("name") or key.title()),
                "hue": curated.get("hue", ""),
                "light": light,
                "dark": dark,
                "fg_light": fg_light,
                "fg_dark": fg_dark,
            }

    # Isolated fallback only if catalog.json itself wasn't found on disk.
    if not catalog_apps and key in _CURATED_APP_ACCENTS:
        c = _CURATED_APP_ACCENTS[key]
        return {"key": key, **c}

    return None


def list_ui_accents(*, root_dir: Path | str | None = None) -> list[dict[str, str]]:
    """Return all registered Editorial Jewel accents (catalog.json + catalog.local.json)."""
    catalog_apps = load_catalog_suite_apps(root_dir)
    accents: list[dict[str, str]] = []
    if catalog_apps:
        for item in catalog_apps:
            key = str(item.get("key") or "").strip().lower()
            curated = _CURATED_APP_ACCENTS.get(key) or {}
            light = _safe_hex(item.get("accent_light", ""), curated.get("light", "#1e663b"))
            dark = _safe_hex(item.get("accent_dark", ""), curated.get("dark", "#6ed494"))
            accents.append(
                {
                    "key": key,
                    "name": str(item.get("name") or curated.get("name") or key.title()),
                    "hue": curated.get("hue", ""),
                    "light": light,
                    "dark": dark,
                    "fg_light": _safe_hex(curated.get("fg_light", ""), _pick_contrast_fg(light)),
                    "fg_dark": _safe_hex(curated.get("fg_dark", ""), _pick_contrast_fg(dark)),
                }
            )
        return accents

    return [{"key": k, **v} for k, v in _CURATED_APP_ACCENTS.items()]


def toolbox_ui_head_tags(
    app_key: str | None = None,
    *,
    include_advisor: bool = True,
    include_importmap: bool = False,
    prefix: str = "/_toolbox/ui",
) -> str:
    """Return `<meta>` + `<link rel="stylesheet">` tags + optional catalog accent `<style>` and importmap."""
    clean_prefix = _normalize_prefix(prefix)
    ui_hash = get_ui_version_hash()
    base = f"{clean_prefix}/v/{ui_hash}"

    lines = [
        f'<meta name="toolbox-ui-base" content="{html.escape(base, quote=True)}">',
        f'<link rel="stylesheet" href="{html.escape(base, quote=True)}/tokens.css">',
        f'<link rel="stylesheet" href="{html.escape(base, quote=True)}/base.css">',
        f'<link rel="stylesheet" href="{html.escape(base, quote=True)}/components.css">',
    ]
    if include_advisor:
        lines.append(f'<link rel="stylesheet" href="{html.escape(base, quote=True)}/advisor.css">')

    accent = get_app_accent(app_key)
    if accent is not None:
        lines.append(
            "<style>:root { "
            f"--accent-light: {accent['light']}; "
            f"--accent-dark: {accent['dark']}; "
            f"--accent-fg-light: {accent['fg_light']}; "
            f"--accent-fg-dark: {accent['fg_dark']}; "
            "}</style>"
        )

    if include_importmap:
        import_map = json.dumps(
            {
                "imports": {
                    "toolbox-ui": f"{base}/ui.js",
                    "toolbox-ui/": f"{base}/",
                }
            },
            separators=(",", ":"),
        ).replace("</", "<\\/")
        lines.append(f'<script type="importmap">{import_map}</script>')

    return "\n".join(lines)


def _strip_esm_comments_and_templates(source: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        if match.group("line") is not None:
            return ""
        block = match.group("block")
        if block is not None:
            return "\n" * block.count("\n")
        template = match.group("template")
        if template is not None:
            return '""'
        return match.group(0)

    return _ESM_COMMENT_STRIP_RE.sub(_replace, source)


def _extract_static_esm_specifiers(source: str) -> list[str]:
    """Extract static ES module import/re-export specifiers in source order (ignores dynamic ``import()``)."""
    cleaned = _strip_esm_comments_and_templates(source)
    hits: list[tuple[int, str]] = []
    for pattern in (_STATIC_IMPORT_FROM_RE, _STATIC_IMPORT_SIDE_EFFECT_RE, _STATIC_EXPORT_FROM_RE):
        for match in pattern.finditer(cleaned):
            spec = match.group("spec").strip()
            if spec:
                hits.append((match.start(), spec))
    hits.sort(key=lambda item: item[0])
    out: list[str] = []
    seen: set[str] = set()
    for _, spec in hits:
        if spec not in seen:
            seen.add(spec)
            out.append(spec)
    return out


def _walk_modulepreload_nodes(
    static_root: Path,
    entry_rel: str,
    extra_imports_items: tuple[tuple[str, str], ...],
) -> tuple[tuple[str, str], ...]:
    clean_entry = str(entry_rel or "").strip().lstrip("/")
    status, entry_path = _resolve_static_asset(static_root, clean_entry)
    if status != 200 or entry_path is None or entry_path.name in _EXCLUDED_ESM_FILENAMES:
        return ()

    ui_root = UI_STATIC_DIR.resolve()
    extra_map = dict(extra_imports_items)
    extra_prefixes = [(k, v) for k, v in extra_imports_items if k.endswith("/")]

    visited: set[tuple[str, Path]] = {("app", entry_path)}
    queue: deque[tuple[str, Path]] = deque([("app", entry_path)])
    ordered_nodes: list[tuple[str, str]] = []
    seen_nodes: set[tuple[str, str]] = set()

    while queue:
        kind, current_path = queue.popleft()
        try:
            source = current_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

        for spec in _extract_static_esm_specifiers(source):
            target_kind = ""
            target_path: Path | None = None
            ext_url = ""

            if kind == "app":
                if spec == "toolbox-ui":
                    target_kind = "ui"
                    target_path = (ui_root / "ui.js").resolve()
                elif spec.startswith("toolbox-ui/"):
                    rel_ui = spec.removeprefix("toolbox-ui/").split("?", 1)[0].split("#", 1)[0]
                    st_ui, p_ui = _resolve_static_asset(ui_root, rel_ui)
                    if st_ui == 200 and p_ui is not None:
                        target_kind = "ui"
                        target_path = p_ui
                elif spec.startswith(("./", "../")):
                    clean_spec = spec.split("?", 1)[0].split("#", 1)[0]
                    cand = (current_path.parent / clean_spec).resolve()
                    if cand.is_relative_to(static_root) and cand.is_file():
                        target_kind = "app"
                        target_path = cand
                elif spec in extra_map:
                    ext_url = extra_map[spec]
                else:
                    for pref_k, pref_v in extra_prefixes:
                        if spec.startswith(pref_k):
                            ext_url = pref_v + spec.removeprefix(pref_k)
                            break
            else:
                if spec.startswith(("./", "../")):
                    clean_spec = spec.split("?", 1)[0].split("#", 1)[0]
                    cand = (current_path.parent / clean_spec).resolve()
                    if cand.is_relative_to(ui_root) and cand.is_file():
                        target_kind = "ui"
                        target_path = cand

            if ext_url:
                node = ("ext", ext_url)
                if node not in seen_nodes:
                    seen_nodes.add(node)
                    ordered_nodes.append(node)
                continue

            if target_path is None or target_path.name in _EXCLUDED_ESM_FILENAMES:
                continue

            key = (target_kind, target_path)
            if key in visited:
                continue
            visited.add(key)
            queue.append(key)

            rel_posix = (
                target_path.relative_to(static_root).as_posix()
                if target_kind == "app"
                else target_path.relative_to(ui_root).as_posix()
            )
            node = (target_kind, rel_posix)
            if node not in seen_nodes:
                seen_nodes.add(node)
                ordered_nodes.append(node)

    return tuple(ordered_nodes)


def collect_modulepreload_urls(
    static_dir: Path | str,
    entry_rel: str,
    static_url: Callable[[str], str],
    *,
    ui_prefix: str = "/_toolbox/ui",
    extra_imports: Mapping[str, str] | None = None,
) -> list[str]:
    """Return BFS-ordered resolved modulepreload URLs reachable statically from ``entry_rel``.

    Excludes ``entry_rel`` itself, ``sw-runtime.js``, ``sw-extra.js``, dynamic ``import()``
    expressions, and unreachable entries. Cached by static directory & UI content hashes.
    """
    static_root = Path(static_dir).expanduser().resolve()
    clean_entry = str(entry_rel or "").strip().lstrip("/")
    if not clean_entry or not static_root.is_dir():
        return []

    app_hash = _get_dir_version_hash(static_root)
    ui_hash = get_ui_version_hash()
    clean_ui_prefix = _normalize_prefix(ui_prefix)
    extra_items = tuple(sorted((str(k), str(v)) for k, v in (extra_imports or {}).items()))
    cache_key = (static_root, clean_entry, app_hash, ui_hash, extra_items)

    with _MODULEPRELOAD_LOCK:
        nodes = _MODULEPRELOAD_CACHE.get(cache_key)

    if nodes is None:
        nodes = _walk_modulepreload_nodes(static_root, clean_entry, extra_items)
        with _MODULEPRELOAD_LOCK:
            if len(_MODULEPRELOAD_CACHE) >= 256:
                _MODULEPRELOAD_CACHE.clear()
            _MODULEPRELOAD_CACHE[cache_key] = nodes

    urls: list[str] = []
    seen_urls: set[str] = set()
    for kind, ref in nodes:
        if kind == "app":
            resolved = static_url(ref)
        elif kind == "ui":
            resolved = f"{clean_ui_prefix}/v/{ui_hash}/{ref}"
        else:
            resolved = ref
        if resolved and resolved not in seen_urls:
            seen_urls.add(resolved)
            urls.append(resolved)
    return urls


def toolbox_modulepreload_tags(urls: Sequence[str]) -> str:
    """Return ``<link rel="modulepreload" href="...">`` lines for resolved ESM URLs."""
    return "\n".join(
        f'<link rel="modulepreload" href="{html.escape(str(url), quote=True)}">'
        for url in urls
        if str(url or "").strip()
    )


def rewrite_static_asset_attrs(
    html_doc: str,
    *,
    static_dir: Path | str,
    static_url: Callable[[str], str],
    static_prefix: str = "/static",
) -> str:
    """Rewrite ``href``/``src`` attributes pointing at existing files under ``static_dir`` to versioned URLs."""
    clean_prefix = _normalize_prefix(static_prefix)
    if not clean_prefix or not html_doc:
        return html_doc
    root = Path(static_dir).expanduser().resolve()
    pattern = re.compile(
        rf"""(?P<attr>\b(?:href|src)\s*=\s*)(?P<q>["']){re.escape(clean_prefix)}/(?P<rel>(?!v/)[^"'?#]+)(?P=q)"""
    )

    def _replace(match: re.Match[str]) -> str:
        rel = match.group("rel")
        status, target = _resolve_static_asset(root, rel)
        if status != 200 or target is None:
            return match.group(0)
        return f'{match.group("attr")}{match.group("q")}{static_url(rel)}{match.group("q")}'

    return pattern.sub(_replace, html_doc)


def _resolve_static_asset(root: Path, rel_path: str) -> tuple[int, Path | None]:
    raw = str(rel_path or "")
    if not raw or raw.startswith("/") or "\\" in raw or "\x00" in raw:
        return 400, None

    posix = PurePosixPath(raw)
    if any(part in {"..", "."} for part in posix.parts):
        return 400, None

    static_root = root.resolve()
    candidate = (static_root / raw).resolve()
    if not candidate.is_relative_to(static_root):
        return 400, None
    if not candidate.is_file():
        return 404, None
    return 200, candidate


def _resolve_ui_asset(rel_path: str) -> tuple[int, Path | None]:
    return _resolve_static_asset(UI_STATIC_DIR, rel_path)


def _file_etag_and_bytes(path: Path, *, need_bytes: bool) -> tuple[str, bytes | None]:
    st = path.stat()
    with _ETAG_LOCK:
        cached = _ETAG_CACHE.get(path)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2], (path.read_bytes() if need_bytes else None)
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()[:16]
    etag = f'W/"{digest}"'
    with _ETAG_LOCK:
        _ETAG_CACHE[path] = (st.st_mtime_ns, st.st_size, etag)
    return etag, (data if need_bytes else None)


def _file_etag(path: Path) -> str:
    etag, _ = _file_etag_and_bytes(path, need_bytes=False)
    return etag


def _etag_matches(header_value: str | None, etag: str) -> bool:
    if not header_value:
        return False
    target = etag.strip().removeprefix("W/")
    for token in header_value.split(","):
        cleaned = token.strip()
        if cleaned == "*" or cleaned.removeprefix("W/") == target:
            return True
    return False


def _serve_static_asset(
    root: Path,
    request: Request,
    rel_path: str,
    *,
    immutable: bool,
) -> Response:
    status, target = _resolve_static_asset(root, rel_path)
    if status != 200 or target is None:
        return Response(status_code=status)

    is_head = request.method == "HEAD"
    has_inm = bool(request.headers.get("if-none-match"))
    etag, body_bytes = _file_etag_and_bytes(target, need_bytes=(not is_head and not has_inm))
    cache_control = "public, max-age=31536000, immutable" if immutable else "no-cache"
    media_type = (
        _MIME_TYPES.get(target.suffix.lower())
        or mimetypes.guess_type(target.name)[0]
        or "application/octet-stream"
    )
    headers = {
        "ETag": etag,
        "Cache-Control": cache_control,
        "X-Content-Type-Options": "nosniff",
    }

    if has_inm and _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)

    if is_head:
        return Response(status_code=200, media_type=media_type, headers=headers)

    return Response(content=body_bytes if body_bytes is not None else target.read_bytes(), media_type=media_type, headers=headers)


def _serve_ui_asset(request: Request, rel_path: str, *, immutable: bool) -> Response:
    return _serve_static_asset(UI_STATIC_DIR, request, rel_path, immutable=immutable)


def _load_manifest_payload(prefix: str) -> dict[str, Any]:
    manifest_file = UI_STATIC_DIR / "manifest.json"
    data: dict[str, Any] = {}
    if manifest_file.is_file():
        data = json.loads(manifest_file.read_text(encoding="utf-8"))
    ui_hash = get_ui_version_hash()
    clean_prefix = _normalize_prefix(prefix)
    base = f"{clean_prefix}/v/{ui_hash}"
    assets = {
        rel: f"{base}/{rel}"
        for rel, _, _ in _dir_stat_snapshot(UI_STATIC_DIR)
    }
    data["ui_version"] = ui_hash
    data["prefix"] = clean_prefix
    data["base_url"] = base
    data["assets"] = assets
    return data


def mount_toolbox_ui(
    app: FastAPI,
    *,
    prefix: str = "/_toolbox/ui",
    enable_lab: bool = False,
) -> str:
    """Mount shared static UI chassis routes (and optional ``/_toolbox/lab``) on ``app``.

    Never collides with Cloudflare Worker's ``/_toolbox/push/*`` endpoints.
    Returns ``get_ui_version_hash()``.
    """
    clean_prefix = _normalize_prefix(prefix)
    if clean_prefix.startswith("/_toolbox/push"):
        raise ValueError("UI mount prefix must not collide with /_toolbox/push/*")

    mounted: set[str] = getattr(app.state, "_toolbox_ui_mounted_prefixes", set())
    if clean_prefix not in mounted:
        @app.api_route(
            f"{clean_prefix}/v/{{version}}/{{path:path}}",
            methods=["GET", "HEAD"],
            include_in_schema=False,
        )
        def _toolbox_ui_versioned(version: str, path: str, request: Request) -> Response:
            is_current = version == get_ui_version_hash()
            return _serve_ui_asset(request, path, immutable=is_current)

        @app.api_route(
            f"{clean_prefix}/manifest.json",
            methods=["GET", "HEAD"],
            include_in_schema=False,
        )
        def _toolbox_ui_manifest(request: Request) -> Response:
            payload = _load_manifest_payload(clean_prefix)
            body = json.dumps(payload, indent=2).encode()
            etag = f'W/"{hashlib.sha256(body).hexdigest()[:16]}"'
            headers = {
                "ETag": etag,
                "Cache-Control": "no-cache",
                "X-Content-Type-Options": "nosniff",
            }
            if _etag_matches(request.headers.get("if-none-match"), etag):
                return Response(status_code=304, headers=headers)
            if request.method == "HEAD":
                return Response(status_code=200, media_type="application/json; charset=utf-8", headers=headers)
            return Response(content=body, media_type="application/json; charset=utf-8", headers=headers)

        @app.api_route(
            f"{clean_prefix}/{{path:path}}",
            methods=["GET", "HEAD"],
            include_in_schema=False,
        )
        def _toolbox_ui_unversioned(path: str, request: Request) -> Response:
            return _serve_ui_asset(request, path, immutable=False)

        mounted.add(clean_prefix)
        app.state._toolbox_ui_mounted_prefixes = mounted

    should_enable_lab = bool(enable_lab) or os.environ.get("TOOLBOX_UI_LAB") == "1"
    if should_enable_lab and not getattr(app.state, "_toolbox_ui_lab_mounted", False):
        @app.get("/_toolbox/lab", include_in_schema=False)
        async def _toolbox_ui_lab() -> HTMLResponse:
            ui_hash = get_ui_version_hash()
            manifest = _load_manifest_payload(clean_prefix)
            icon_names = list((manifest.get("icons") or {}).get("allowed") or [])
            html_doc = render_lab_html(
                prefix=clean_prefix,
                ui_hash=ui_hash,
                head_tags=toolbox_ui_head_tags("health", include_advisor=True, prefix=clean_prefix),
                accents=list_ui_accents(),
                icon_names=icon_names,
            )
            csp_name, csp_val = build_lab_csp_header(html_doc)
            return HTMLResponse(
                content=html_doc,
                headers={"Cache-Control": "no-store", csp_name: csp_val},
            )

        @app.post("/_toolbox/lab/mock-extract", include_in_schema=False)
        async def _toolbox_ui_lab_mock_extract(request: Request) -> JSONResponse:
            content_type = (request.headers.get("content-type") or "").lower()
            text = ""
            filename = ""
            if "application/json" in content_type:
                body = await request.json()
                if isinstance(body, dict):
                    text = str(body.get("text") or "")
            elif "multipart/form-data" in content_type:
                form = await request.form()
                text = str(form.get("text") or "")
                upload = form.get("file")
                filename = str(getattr(upload, "filename", "") or "")
            return JSONResponse(build_mock_extract_payload(text=text, filename=filename))

        app.state._toolbox_ui_lab_mounted = True

    return get_ui_version_hash()


def mount_app_static(
    app: FastAPI,
    static_dir: Path | str,
    prefix: str = "/static",
    *,
    mount_unversioned: bool = True,
) -> Callable[[str], str]:
    """Mount content-hashed immutable app static routes (``{prefix}/v/<hash>/*``).

    Eliminates manual ``?v=N`` cache-busting and repetitive static route boilerplate:
    - ``{prefix}/v/{hash}/{path}`` serves current assets with ``public, max-age=31536000, immutable``
      and stale hashes with ``no-cache`` (with ``ETag`` / ``304`` and path-traversal protection).
    - ``{prefix}/{path}`` serves an unversioned ``no-cache`` fallback when ``mount_unversioned=True``.

    Returns a ``static_url(filename)`` callable yielding ``{prefix}/v/<hash>/<filename>``.
    """
    clean_prefix = _normalize_prefix(prefix)
    if not clean_prefix:
        raise ValueError("App static mount prefix must be a non-root path such as '/static'")
    if clean_prefix.startswith("/_toolbox/push"):
        raise ValueError("App static mount prefix must not collide with /_toolbox/push/*")

    root = Path(static_dir).expanduser().resolve()

    mounted: set[str] = getattr(app.state, "_toolbox_app_static_mounted_prefixes", set())
    if clean_prefix not in mounted:
        @app.api_route(
            f"{clean_prefix}/v/{{version}}/{{path:path}}",
            methods=["GET", "HEAD"],
            include_in_schema=False,
        )
        def _toolbox_app_static_versioned(version: str, path: str, request: Request) -> Response:
            is_current = version == _get_dir_version_hash(root)
            return _serve_static_asset(root, request, path, immutable=is_current)

        if mount_unversioned:
            @app.api_route(
                f"{clean_prefix}/{{path:path}}",
                methods=["GET", "HEAD"],
                include_in_schema=False,
            )
            def _toolbox_app_static_unversioned(path: str, request: Request) -> Response:
                return _serve_static_asset(root, request, path, immutable=False)

        mounted.add(clean_prefix)
        app.state._toolbox_app_static_mounted_prefixes = mounted

    def _static_url(filename: str) -> str:
        clean_name = str(filename or "").lstrip("/")
        digest = _get_dir_version_hash(root)
        return f"{clean_prefix}/v/{digest}/{clean_name}" if clean_name else f"{clean_prefix}/v/{digest}"

    return _static_url


def manifest_response(
    manifest_path: Path | str,
    static_url: Callable[[str], str] | None = None,
) -> Response:
    """Serve a PWA ``manifest.json`` with ``no-cache`` and content-hashed ``/static/*`` icon URLs."""
    path = Path(manifest_path)
    if not path.is_file():
        return Response(status_code=404)
    data = json.loads(path.read_text(encoding="utf-8"))
    if static_url is not None and isinstance(data, dict) and isinstance(data.get("icons"), list):
        for icon in data["icons"]:
            if not isinstance(icon, dict):
                continue
            src = str(icon.get("src") or "")
            if src.startswith("/static/") and not src.startswith("/static/v/"):
                icon["src"] = static_url(src.removeprefix("/static/"))
    return Response(
        content=json.dumps(data, indent=2) + "\n",
        media_type="application/manifest+json",
        headers={
            "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _app_static_digest(app_static_dir: Path | str | None) -> str:
    if app_static_dir is None:
        return "0"
    root = Path(app_static_dir).expanduser()
    if not root.is_dir():
        return "0"
    return _get_dir_version_hash(root)


def _resolve_extra_sw_routes_file(
    extra_sw_routes_file: Path | str | None,
    *,
    app_static_dir: Path | str | None,
) -> Path | None:
    if extra_sw_routes_file is None:
        return None
    raw_str = str(extra_sw_routes_file).strip()
    if not raw_str:
        return None
    if "\x00" in raw_str:
        raise ValueError("extra_sw_routes_file must not contain NUL bytes.")

    candidate = Path(raw_str).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()

    if "\\" in raw_str:
        raise ValueError(f"Relative extra_sw_routes_file must use POSIX separators: {raw_str!r}")
    posix = PurePosixPath(raw_str)
    if not posix.parts or any(part in {"..", "."} for part in posix.parts):
        raise ValueError(f"Relative extra_sw_routes_file must not traverse directories: {raw_str!r}")
    if app_static_dir is None:
        raise ValueError("Relative extra_sw_routes_file requires app_static_dir.")

    static_root = Path(app_static_dir).expanduser().resolve()
    resolved = (static_root / raw_str).resolve()
    if resolved == static_root or not resolved.is_relative_to(static_root):
        raise ValueError(f"extra_sw_routes_file escapes static directory: {raw_str!r}")
    return resolved


def _read_extra_sw_routes_file(
    extra_sw_routes_file: Path | str | None,
    *,
    app_static_dir: Path | str | None,
) -> str:
    target = _resolve_extra_sw_routes_file(extra_sw_routes_file, app_static_dir=app_static_dir)
    if target is None:
        return ""
    if not target.is_file():
        raise FileNotFoundError(f"Service worker extra routes file not found: {target}")
    return target.read_text(encoding="utf-8")


def app_static_asset_urls(
    static_dir: Path | str,
    static_url: Callable[[str], str],
    *,
    extensions: tuple[str, ...] = (".js", ".css", ".svg", ".png"),
    exclude_names: tuple[str, ...] = ("sw.js", "sw-extra.js"),
) -> list[str]:
    """Return sorted content-hashed ``static_url(...)`` paths for all matching static assets (recursive)."""
    root = Path(static_dir).expanduser()
    if not root.is_dir():
        return []
    ext_set = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensions}
    excluded = set(exclude_names)
    urls: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
            continue
        if path.name in excluded:
            continue
        if path.suffix.lower() in ext_set:
            urls.append(static_url(rel.as_posix()))
    return urls


def sw_response(
    app_key: str,
    *,
    app_static_dir: Path | str | None = None,
    extra_precache: list[str] | None = None,
    extra_routes_js: str = "",
    extra_sw_routes_file: Path | str | None = None,
    sw_cacheable_api_paths: Sequence[str] | None = None,
    sw_offline_header: str = "",
    sw_extra_keep_caches: Sequence[str] | None = None,
    prefix: str = "/_toolbox/ui",
    static_prefix: str = "/static",
    static_url: Callable[[str], str] | None = None,
    auto_precache_static: bool = False,
    enable_push: bool = False,
    push_default_title: str = "",
    push_default_url: str = "/",
    push_default_badge: str = "/icon.svg",
    push_default_icon: str = "",
    push_rule_icons: Mapping[str, str] | None = None,
) -> Response:
    """Generate a Wake-Portal-aware ``/sw.js`` Response with automatic cache invalidation.

    Computes ``SHELL_CACHE`` from ``get_ui_version_hash()`` + optional ``app_static_dir``
    content-based SHA-256 digest, precaches all core ``/_toolbox/ui/v/<hash>/*`` assets plus
    ``extra_precache`` (and recursively all split app JS/CSS modules when
    ``auto_precache_static=True`` with ``static_url``), serves versioned UI and app static
    assets Cache-First, and delegates 2.8s Network-First Wake-Portal fallbacks and
    ``pushsubscriptionchange`` to ``sw-runtime.js``.
    """
    clean_key = re.sub(r"[^a-z0-9-]+", "-", str(app_key or "toolbox").strip().lower()).strip("-") or "toolbox"
    clean_prefix = _normalize_prefix(prefix)
    clean_static_prefix = _normalize_prefix(static_prefix)
    ui_hash = get_ui_version_hash()
    app_digest = _app_static_digest(app_static_dir)
    extra_list = [str(u) for u in (extra_precache or []) if str(u).strip()]
    if auto_precache_static and app_static_dir is not None and static_url is not None:
        seen = set(extra_list)
        for url in app_static_asset_urls(app_static_dir, static_url):
            if url not in seen:
                extra_list.append(url)
                seen.add(url)
    file_js = _read_extra_sw_routes_file(extra_sw_routes_file, app_static_dir=app_static_dir).strip()
    inline_js = str(extra_routes_js or "").strip()
    extra_js = "\n".join(part for part in (file_js, inline_js) if part)

    cacheable_paths = [str(p).strip() for p in (sw_cacheable_api_paths or ()) if str(p).strip()]
    offline_header = str(sw_offline_header or "").strip()
    extra_keep_caches = [str(c).strip() for c in (sw_extra_keep_caches or ()) if str(c).strip()]

    digest_payload: dict[str, Any] = {
        "app_key": clean_key,
        "ui_hash": ui_hash,
        "app_digest": app_digest,
        "static_prefix": clean_static_prefix,
        "extra_precache": extra_list,
        "extra_routes_js": extra_js,
    }
    if cacheable_paths:
        digest_payload["cacheable_api_paths"] = cacheable_paths
    if offline_header:
        digest_payload["offline_header"] = offline_header
    if extra_keep_caches:
        digest_payload["extra_keep_caches"] = extra_keep_caches
    base = f"{clean_prefix}/v/{ui_hash}"
    resolved_push_title = ""
    resolved_push_url = "/"
    resolved_push_badge = "/icon.svg"
    resolved_push_icon = ""
    resolved_push_rule_icons: dict[str, str] = {}
    push_precache_icons: list[str] = []
    if enable_push:
        accent_meta = get_app_accent(clean_key)
        resolved_push_title = (
            str(push_default_title or "").strip()
            or (str(accent_meta.get("name") or "").strip() if accent_meta else "")
            or clean_key.replace("-", " ").title()
        )
        resolved_push_url = str(push_default_url or "/").strip() or "/"
        resolved_push_badge = str(push_default_badge or "/icon.svg").strip() or "/icon.svg"

        app_icon_map = _APP_PUSH_RULE_ICONS.get(clean_key, {})
        explicit_default_icon = str(push_default_icon or "").strip()
        if explicit_default_icon:
            resolved_push_icon = explicit_default_icon
        else:
            default_rel = app_icon_map.get("default") or _FALLBACK_PUSH_ICON_REL
            if not (UI_STATIC_DIR / default_rel).is_file():
                default_rel = _FALLBACK_PUSH_ICON_REL
            if (UI_STATIC_DIR / default_rel).is_file():
                resolved_push_icon = f"{base}/{default_rel}"

        for rule_name, rel_path in app_icon_map.items():
            if rule_name == "default":
                continue
            if (UI_STATIC_DIR / rel_path).is_file():
                resolved_push_rule_icons[rule_name] = f"{base}/{rel_path}"
        if push_rule_icons:
            for rule_name, icon_url in push_rule_icons.items():
                clean_rule = str(rule_name or "").strip().lower()
                clean_icon = str(icon_url or "").strip()
                if clean_rule and clean_icon:
                    resolved_push_rule_icons[clean_rule] = clean_icon

        for candidate in (resolved_push_icon, *resolved_push_rule_icons.values()):
            if candidate and candidate not in push_precache_icons:
                push_precache_icons.append(candidate)

        digest_payload["enable_push"] = True
        digest_payload["push_default_title"] = resolved_push_title
        digest_payload["push_default_url"] = resolved_push_url
        digest_payload["push_default_badge"] = resolved_push_badge
        if resolved_push_icon:
            digest_payload["push_default_icon"] = resolved_push_icon
        if resolved_push_rule_icons:
            digest_payload["push_rule_icons"] = resolved_push_rule_icons

    digest_input = json.dumps(digest_payload, sort_keys=True).encode()
    shell_digest = hashlib.sha256(digest_input).hexdigest()[:12]
    shell_cache = f"{clean_key}-shell-{shell_digest}"
    data_cache = f"{clean_key}-data-v1"

    ui_assets = [f"{base}/{fname}" for fname in _CORE_SW_UI_ASSETS]
    for icon_asset in push_precache_icons:
        if icon_asset not in ui_assets:
            ui_assets.append(icon_asset)
    runtime_url = f"{base}/sw-runtime.js"

    sw_config: dict[str, Any] = {
        "appKey": clean_key,
        "shellCache": shell_cache,
        "dataCache": data_cache,
        "uiPrefix": clean_prefix,
        "uiHash": ui_hash,
        "staticPrefix": clean_static_prefix,
        "uiAssets": ui_assets,
        "extraPrecache": extra_list,
    }
    if app_digest != "0":
        sw_config["appStaticHash"] = app_digest
    if cacheable_paths:
        sw_config["cacheableApiPaths"] = cacheable_paths
    if offline_header:
        sw_config["offlineHeader"] = offline_header
    if extra_keep_caches:
        sw_config["extraKeepCaches"] = extra_keep_caches
    if enable_push:
        sw_config["enablePush"] = True
        sw_config["pushDefaultTitle"] = resolved_push_title
        sw_config["pushDefaultUrl"] = resolved_push_url
        sw_config["pushDefaultBadge"] = resolved_push_badge
        if resolved_push_icon:
            sw_config["pushDefaultIcon"] = resolved_push_icon
        if resolved_push_rule_icons:
            sw_config["pushRuleIcons"] = resolved_push_rule_icons

    lines = [
        f"/* Generated by toolbox_core.ui.sw_response for {clean_key} (ui={ui_hash}) */",
        f"const SHELL_CACHE = {json.dumps(shell_cache)};",
        f"const DATA_CACHE = {json.dumps(data_cache)};",
        f"self.__TOOLBOX_SW__ = {json.dumps(sw_config, indent=2)};",
        f"importScripts({json.dumps(runtime_url)});",
    ]
    if extra_js:
        lines.append(extra_js)
    lines.append("if (!self.__TOOLBOX_SW_INITIALIZED__) {")
    lines.append("  self.__TOOLBOX_SW_INITIALIZED__ = true;")
    lines.append("  self.toolboxSw.init(self.__TOOLBOX_SW__);")
    lines.append("}")
    body = "\n".join(lines) + "\n"

    return Response(
        content=body,
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Service-Worker-Allowed": "/",
            "X-Content-Type-Options": "nosniff",
        },
    )


def create_lab_app() -> FastAPI:
    """Create a standalone FastAPI app serving ``/_toolbox/ui/*`` and ``/_toolbox/lab``."""
    app = FastAPI(title="Mechadomo UI Lab", docs_url=None, redoc_url=None, openapi_url=None)
    mount_toolbox_ui(app, enable_lab=True)

    @app.get("/", include_in_schema=False)
    async def _root() -> RedirectResponse:
        return RedirectResponse(url="/_toolbox/lab", status_code=302)

    @app.get("/healthz", include_in_schema=False)
    async def _healthz() -> dict[str, Any]:
        return {"ok": True, "lab": True, "ui_version": get_ui_version_hash()}

    @app.get("/favicon.ico", include_in_schema=False)
    async def _favicon() -> Response:
        return Response(status_code=204, headers={"Cache-Control": "public, max-age=86400"})

    return app


__all__ = [
    "UI_DIR",
    "UI_STATIC_DIR",
    "app_static_asset_urls",
    "collect_modulepreload_urls",
    "create_lab_app",
    "get_app_accent",
    "get_ui_version_hash",
    "list_ui_accents",
    "manifest_response",
    "mount_app_static",
    "mount_toolbox_ui",
    "push_icon_asset_path",
    "rewrite_static_asset_attrs",
    "sw_response",
    "toolbox_modulepreload_tags",
    "toolbox_ui_head_tags",
    "ui_asset_url",
]
