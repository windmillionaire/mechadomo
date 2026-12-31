"""Reusable UX, autofill-suppression, dark-mode Google Sign-In, and 20-point app contract test helpers."""

from __future__ import annotations

import ast
import html
import inspect
import json
import re
import shutil
import subprocess
import textwrap
from collections.abc import Iterable, Sequence
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from toolbox_core.csp import extract_importmap_sha256

REQUIRED_INPUT_ATTRS: dict[str, str] = {
    "autocomplete": "off",
    "data-1p-ignore": "true",
    "data-lpignore": "true",
    "data-bwignore": "true",
    "data-form-type": "other",
}

SKIP_INPUT_TYPES: frozenset[str] = frozenset(
    {
        "hidden",
        "submit",
        "button",
        "reset",
        "checkbox",
        "radio",
        "file",
        "range",
        "color",
    }
)

_AUTOFILL_HELPER_RE = re.compile(
    r"\b(?:disableAutofill|applyNoAutofill|suppressAutofill|setAutofillOff|applyAutofillGuards)\s*\("
)
_CREATE_INPUT_RE = re.compile(
    r"createElement\s*\(\s*['\"](input|textarea)['\"]\s*\)"
)
_JS_SKIP_TYPE_RE = re.compile(
    r"\.type\s*=\s*['\"](" + "|".join(sorted(SKIP_INPUT_TYPES)) + r")['\"]",
    re.IGNORECASE,
)
_JS_INLINE_TAG_RE = re.compile(r"<(input|textarea)\b([^>]*)>", re.IGNORECASE)
_NATIVE_POPUP_RE = re.compile(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(")
_GET_ELEMENT_BY_ID_RE = re.compile(
    r"document\.getElementById\s*\(\s*['\"]([A-Za-z0-9_:-]+)['\"]\s*\)"
)
_DOLLAR_ID_HELPER_DEF_RE = re.compile(
    r"(?:const|let|var)\s+\$\s*=\s*(?:\(?\s*\w+\s*\)?\s*=>|function\b)[^\n]*getElementById"
    r"|function\s+\$\s*\([^)]*\)\s*\{[^}]*getElementById"
)
_DOLLAR_CALL_RE = re.compile(r"(?<![\w$])\$\(\s*['\"]([A-Za-z0-9_:-]+)['\"]\s*\)")
_JS_LINE_COMMENT_RE = re.compile(r"(?<!:)//[^\n]*")
_JS_BLOCK_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")
_JS_COMMENT_LEXER_RE = re.compile(
    r'"(?:\\.|[^"\\\n])*"'
    r"|'(?:\\.|[^'\\\n])*'"
    r"|(?P<line>(?<!:)//[^\n]*)"
    r"|(?P<block>/\*[\s\S]*?\*/)"
)
_CSS_COMMENT_LEXER_RE = re.compile(
    r'"(?:\\.|[^"\\\n])*"'
    r"|'(?:\\.|[^'\\\n])*'"
    r"|(?P<block>/\*[\s\S]*?\*/)"
)
_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")

_RAW_CLOSE_GLYPHS: frozenset[str] = frozenset({"\u00d7", "\u2715"})
_BANNED_CHROME_SPARKLE_GLYPHS: frozenset[str] = frozenset(
    {
        "\u2728",  # ✨
        "\u2726",  # ✦
        "\u2727",  # ✧
        "\u2605",  # ★
        "\u2606",  # ☆
        "\u2b50",  # ⭐
        "\U0001f916",  # 🤖
    }
)
_BANNED_CHROME_ARROW_GLYPHS: frozenset[str] = frozenset(
    {
        "\u2190",  # ←
        "\u2192",  # →
        "\u2191",  # ↑
        "\u2193",  # ↓
        "\u2197",  # ↗
        "\u2039",  # ‹
        "\u203a",  # ›
        "\u00ab",  # «
        "\u00bb",  # »
    }
)
_JS_UNICODE_ESCAPE_RE = re.compile(
    r"\\u\{([0-9a-fA-F]+)\}|\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})"
)
_HTML_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_JS_INLINE_BUTTON_RE = re.compile(r"<button\b[^>]*>([\s\S]*?)</button>", re.IGNORECASE)
_JS_TEXT_ASSIGN_RE = re.compile(
    r"\.(?:textContent|innerText|innerHTML)\s*=\s*(['\"`])((?:\\.|(?!\1)[^\n])*?)\1"
)
_JS_TEXT_PROP_RE = re.compile(
    r"(?:^|[{,\s])(?:textContent|innerText|innerHTML)\s*:\s*(['\"`])((?:\\.|(?!\1)[^\n])*?)\1"
)
_SPARKLES_ICON_CALL_RE = re.compile(
    r"""\b(?:tbIcon|makeUiIcon)\s*\(\s*['"]sparkles['"]""",
    re.IGNORECASE,
)

# Manual theme toggle patterns (Point 3)
_MANUAL_THEME_RE = re.compile(
    r"data-theme\b"
    r"|dataset\.theme\b"
    r"|theme-toggle\b"
    r"|toggle-theme\b"
    r"|\btoggleTheme\b"
    r"|\bthemeToggle\b"
    r"|localStorage\.(?:get|set|remove)Item\s*\(\s*['\"][^'\"]*theme[^'\"]*['\"]"
    r"|localStorage\s*\[\s*['\"][^'\"]*theme[^'\"]*['\"]\s*\]",
    re.IGNORECASE,
)

# Cache-bust ?v= token detection (Point 8)
_LOCAL_CACHE_BUST_RE = re.compile(
    r"""(?:['"`(]|href=|src=)\s*(?P<url>(?:\.{0,2}/|/)[^'"`\s)>]*?)\?v=(?P<ver>[A-Za-z0-9_.-]+)"""
)

# CSS iOS Safari anti-zoom detection (Point 7)
_FORM_CONTROL_SELECTOR_RE = re.compile(
    r"(?<![.#\w-])(input|select|textarea)\b(?![-\w])",
    re.IGNORECASE,
)
_SKIP_CSS_INPUT_TYPE_RE = re.compile(
    r"""\[type\s*=\s*['"]?(?:checkbox|radio|range|color|submit|button|reset|file|hidden)['"]?\]""",
    re.IGNORECASE,
)
_FONT_INHERIT_RE = re.compile(r"(?<![-\w])font\s*:\s*inherit\b", re.IGNORECASE)
_FONT_SIZE_DECL_RE = re.compile(r"(?<![-\w])font-size\s*:\s*([^;{}]+)", re.IGNORECASE)
_SIMPLE_FONT_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?|\.\d+)\s*(px|rem|em|pt)\s*(?:!important)?\s*$", re.IGNORECASE)

# Shared UI chassis detection (Point 9)
_SHARED_UI_REF_RE = re.compile(
    r"/_toolbox/ui/v/|/_toolbox/ui/|toolbox_ui_head_tags|mount_toolbox_ui|register_shell_routes|toolbox-ui-base"
)
_CSS_LAYER_RE = re.compile(r"@layer\b")

# Light-DOM custom element implicit IDs for DOM parity
_CUSTOM_ELEMENT_IMPLICIT_IDS: dict[str, frozenset[str]] = {
    "tb-suite-menu": frozenset(
        {
            "suite-switcher-btn",
            "suite-switcher-popover",
            "suite-apps-section",
            "suite-switcher-list",
            "suite-account-user",
            "suite-logout-btn",
            "suite-shortcuts-btn",
            "suite-settings-btn",
        }
    ),
    "tb-settings-modal": frozenset({"tb-settings-dialog", "settings-dialog"}),
    "tb-toast-host": frozenset({"toast-host", "toast-region"}),
    "tb-confirm-dialog": frozenset({"confirm-dialog"}),
    "tb-shortcuts-dialog": frozenset({"shortcuts-dialog"}),
}

# Public-repo hygiene patterns (Point 12)
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Google/Gemini API key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("Private key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PRIVATE )?KEY-----")),
    ("GitHub personal access token", re.compile(r"\b(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b")),
    ("Real Sentry DSN", re.compile(r"https://[a-f0-9]{32}@o\d+\.ingest(?:\.[a-z]+)?\.sentry\.io/\d+")),
    (
        "Real Google OAuth client ID",
        re.compile(r"\b\d{10,14}-[a-z0-9]{20,}\.apps\.googleusercontent\.com\b"),
    ),
    (
        "Cloudflare Tunnel UUID",
        re.compile(
            r"""\btunnel(?:_id)?\s*[:=]\s*['"]?(?!00000000-0000-0000-0000-000000000000)"""
            r"""[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b""",
            re.IGNORECASE,
        ),
    ),
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b")
_SAFE_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "example.edu",
        "yourdomain.com",
        "your-domain.com",
        "domain.com",
        "users.noreply.github.com",
    }
)
_SAFE_EMAIL_SUFFIXES: tuple[str, ...] = (
    ".example.com",
    ".example.org",
    ".example.net",
    ".example",
    ".invalid",
    ".test",
    ".localhost",
    ".local",
)
_HARDCODED_SECRET_ENV_RE = re.compile(
    r"^[ \t]*(GEMINI_API_KEY|APP_SECRET_KEY|TIINGO_API_KEY|YOUTUBE_API_KEY|"
    r"PUSH_API_TOKEN|VAPID_PRIVATE_KEY|SYNC_TOKEN|TMDB_API_KEY|GOOGLE_PLACES_API_KEY)[ \t]*=[ \t]*([^\s#]+)",
    re.MULTILINE,
)
_HARDCODED_ORIGIN_ENV_RE = re.compile(
    r"^[ \t]*(?:BASE_DOMAIN|WAKE_ORIGIN|[A-Z0-9_]+_ORIGIN)[ \t]*=[ \t]*(?:https?://)?([A-Za-z0-9.-]+\.[A-Za-z]{2,})(?::\d+)?(?:/[^\s#]*)?",
    re.MULTILINE,
)
_PLACEHOLDER_VALUE_RE = re.compile(
    r"^(?:replace|your|changeme|change-me|dev-|test-|dummy|fake|placeholder|example|xxx|<|\$|secret-for-test)",
    re.IGNORECASE,
)
_HYGIENE_SKIP_DIRS: frozenset[str] = frozenset(
    {".venv", "venv", "data", "__pycache__", ".git", ".pytest_cache", "node_modules", ".mypy_cache", ".ruff_cache"}
)
_HYGIENE_TEXT_EXTS: frozenset[str] = frozenset(
    {".py", ".html", ".css", ".js", ".mjs", ".json", ".toml", ".md", ".txt", ".yml", ".yaml", ".sh", ".example"}
)


class _AutofillAuditParser(HTMLParser):
    def __init__(self, filename: str) -> None:
        super().__init__()
        self.filename = filename
        self.in_auth_form = 0
        self.violations: list[str] = []
        self.ids: set[str] = set()
        self.custom_tags: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if a.get("id"):
            self.ids.add(a["id"])
        if "-" in tag:
            self.custom_tags.add(tag.lower())
        line, _ = self.getpos()
        if tag == "form":
            if a.get("data-auth-form") == "true":
                self.in_auth_form += 1
                return
            if a.get("autocomplete") != "off":
                self.violations.append(
                    f"{self.filename}:{line} <form> missing autocomplete='off'"
                )
        elif tag in {"input", "textarea"} and self.in_auth_form == 0:
            if tag == "input" and a.get("type", "text").lower() in SKIP_INPUT_TYPES:
                return
            missing = [f"{k}={v!r}" for k, v in REQUIRED_INPUT_ATTRS.items() if a.get(k) != v]
            if missing:
                ident = a.get("id") or a.get("name") or tag
                self.violations.append(
                    f"{self.filename}:{line} <{tag} {ident}> missing {', '.join(missing)}"
                )

    def handle_endtag(self, tag: str) -> None:
        if tag == "form" and self.in_auth_form > 0:
            self.in_auth_form -= 1


def _resolve_static_dir(app_dir: Path | str) -> Path:
    root = Path(app_dir).expanduser().resolve()
    if (root / "app" / "static").is_dir():
        return root / "app" / "static"
    if (root / "static").is_dir():
        return root / "static"
    return root


def _resolve_app_root(app_dir: Path | str) -> Path:
    root = Path(app_dir).expanduser().resolve()
    if root.name == "static" and root.parent.name == "app":
        return root.parent.parent
    if root.name == "static":
        return root.parent
    return root


def _shared_ui_static_dir() -> Path | None:
    cand = Path(__file__).resolve().parent / "ui" / "static"
    return cand if cand.is_dir() else None


def _iter_static_files(static_dir: Path, pattern: str) -> list[Path]:
    """Recursively yield static files matching ``pattern``, skipping hidden/cache dirs."""
    if not static_dir.is_dir():
        return []
    out: list[Path] = []
    for path in sorted(static_dir.rglob(pattern)):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(static_dir).parts
        if any(part in _HYGIENE_SKIP_DIRS or part.startswith(".") for part in rel_parts[:-1]):
            continue
        out.append(path)
    return out


def _iter_py_files(py_dir: Path) -> list[Path]:
    """Recursively yield Python source files under ``py_dir``, skipping cache/venv dirs."""
    if not py_dir.is_dir():
        return []
    out: list[Path] = []
    for path in sorted(py_dir.rglob("*.py")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(py_dir).parts
        if any(part in _HYGIENE_SKIP_DIRS or part.startswith(".") for part in rel_parts[:-1]):
            continue
        out.append(path)
    return out


def _rel_label(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return path.name


def _app_references_shared_ui(static_dir: Path) -> bool:
    for ext in ("*.html", "*.js", "*.css"):
        for path in _iter_static_files(static_dir, ext):
            text = path.read_text(encoding="utf-8", errors="replace")
            if _SHARED_UI_REF_RE.search(text):
                return True
    app_root = _resolve_app_root(static_dir)
    app_py_dir = app_root / "app"
    if app_py_dir.is_dir():
        for py_file in _iter_py_files(app_py_dir):
            text = py_file.read_text(encoding="utf-8", errors="replace")
            if _SHARED_UI_REF_RE.search(text):
                return True
    return False


def _strip_js_comments(source: str) -> str:
    return _strip_js_comments_preserving_lines(source)


def _strip_js_comments_preserving_lines(source: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        if match.group("line") is not None:
            return ""
        block = match.group("block")
        if block is not None:
            return "\n" * block.count("\n")
        return match.group(0)

    return _JS_COMMENT_LEXER_RE.sub(_replace, source)


def _strip_css_comments_preserving_lines(source: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        block = match.group("block")
        if block is not None:
            return "\n" * block.count("\n")
        return match.group(0)

    return _CSS_COMMENT_LEXER_RE.sub(_replace, source)


def _strip_html_comments_preserving_lines(source: str) -> str:
    return _HTML_COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), source)


def _decode_js_unicode_escapes(text: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        hex_code = match.group(1) or match.group(2) or match.group(3)
        if not hex_code:
            return match.group(0)
        codepoint = int(hex_code, 16)
        return chr(codepoint) if 0 <= codepoint <= 0x10FFFF else match.group(0)

    return _JS_UNICODE_ESCAPE_RE.sub(_replace, text)


def _normalize_close_label(raw: str, *, decode_js: bool = False, strip_tags: bool = False) -> str:
    text = _HTML_TAG_STRIP_RE.sub("", raw) if strip_tags else raw
    if decode_js:
        text = _decode_js_unicode_escapes(text)
    return html.unescape(text).strip()


def _find_edge_chrome_arrow(label: str) -> str | None:
    """Return a banned UI arrow glyph if standalone or at the leading/trailing chrome edge.

    Ignores inline prose transitions like ``CA → NYC`` where non-empty word text sits on both sides.
    """
    trimmed = label.strip()
    if not trimmed:
        return None
    if trimmed in _BANNED_CHROME_ARROW_GLYPHS:
        return trimmed
    if trimmed[0] in _BANNED_CHROME_ARROW_GLYPHS:
        return trimmed[0]
    if trimmed[-1] in _BANNED_CHROME_ARROW_GLYPHS:
        return trimmed[-1]
    return None


class _CloseButtonGlyphParser(HTMLParser):
    def __init__(self, filename: str) -> None:
        super().__init__(convert_charrefs=True)
        self.filename = filename
        self.violations: list[str] = []
        self._button_stack: list[tuple[int, str, list[str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "button":
            a = {k.lower(): (v or "") for k, v in attrs}
            ident = a.get("id") or a.get("aria-label") or a.get("class") or "button"
            line, _ = self.getpos()
            self._button_stack.append((line, ident, []))

    def handle_data(self, data: str) -> None:
        if self._button_stack:
            self._button_stack[-1][2].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "button" and self._button_stack:
            line, ident, chunks = self._button_stack.pop()
            label = "".join(chunks).strip()
            if label in _RAW_CLOSE_GLYPHS:
                self.violations.append(
                    f"{self.filename}:{line} <button {ident}> uses raw close glyph {label!r}; "
                    "use inline SVG instead"
                )


class _ChromeGlyphParser(HTMLParser):
    """Audit buttons, nav links, and `<tb-icon>` elements for banned sparkle/arrow/emoji chrome glyphs."""

    def __init__(self, filename: str) -> None:
        super().__init__(convert_charrefs=True)
        self.filename = filename
        self.violations: list[str] = []
        self._nav_depth = 0
        self._chrome_stack: list[tuple[str, int, str, list[str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        a = {k.lower(): (v or "") for k, v in attrs}
        line, _ = self.getpos()
        if tag_l == "nav":
            self._nav_depth += 1
        elif tag_l == "tb-icon" and a.get("name", "").strip().lower() == "sparkles":
            self.violations.append(
                f"{self.filename}:{line} <tb-icon name='sparkles'> is forbidden; "
                "use Classic Robot ('robot') for AI or 'pin'/'bookmark' for highlights"
            )
        if tag_l == "button" or (tag_l == "a" and self._nav_depth > 0):
            ident = a.get("id") or a.get("aria-label") or a.get("class") or tag_l
            self._chrome_stack.append((tag_l, line, ident, []))

    def handle_data(self, data: str) -> None:
        if self._chrome_stack:
            self._chrome_stack[-1][3].append(data)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "nav" and self._nav_depth > 0:
            self._nav_depth -= 1
        if self._chrome_stack and self._chrome_stack[-1][0] == tag_l:
            el_tag, line, ident, chunks = self._chrome_stack.pop()
            label = "".join(chunks).strip()
            if not label:
                return
            for ch in label:
                if ch in _BANNED_CHROME_SPARKLE_GLYPHS:
                    self.violations.append(
                        f"{self.filename}:{line} <{el_tag} {ident}> uses banned chrome glyph {ch!r}; "
                        "use <tb-icon> / SVG sprite instead"
                    )
                    break
            arrow = _find_edge_chrome_arrow(label)
            if arrow:
                self.violations.append(
                    f"{self.filename}:{line} <{el_tag} {ident}> uses raw UI arrow glyph {arrow!r}; "
                    "use SVG sprite icon instead"
                )


def audit_static_html_autofill(static_dir: Path) -> tuple[list[str], set[str]]:
    """Audit all ``*.html`` files in ``static_dir`` (recursively) for autofill hygiene and collect DOM IDs."""
    violations: list[str] = []
    html_ids: set[str] = set()
    for html_file in _iter_static_files(static_dir, "*.html"):
        parser = _AutofillAuditParser(_rel_label(html_file, static_dir))
        parser.feed(html_file.read_text(encoding="utf-8"))
        violations.extend(parser.violations)
        html_ids.update(parser.ids)
        for tag in parser.custom_tags:
            html_ids.update(_CUSTOM_ELEMENT_IMPLICIT_IDS.get(tag, ()))
    return violations, html_ids


def audit_js_autofill(
    static_dir: Path,
    *,
    strict_readonly_copy: bool = False,
) -> list[str]:
    """Audit JS-created ``<input>``/``<textarea>`` elements for autofill-suppression attrs."""
    violations: list[str] = []
    js_files = _iter_static_files(static_dir, "*.js")
    combined_js = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in js_files)
    uses_shared_ui = _app_references_shared_ui(static_dir)
    shared_js_text = ""
    if uses_shared_ui:
        ui_dir = _shared_ui_static_dir()
        if ui_dir is not None:
            shared_js_text = "\n".join(
                p.read_text(encoding="utf-8", errors="replace") for p in sorted(ui_dir.rglob("*.js"))
            )
    helper_corpus = combined_js + "\n" + shared_js_text
    helper_sets_all_attrs = all(k in helper_corpus for k in REQUIRED_INPUT_ATTRS) or (
        uses_shared_ui and bool(_SHARED_UI_REF_RE.search(combined_js))
    )

    for js_file in js_files:
        label = _rel_label(js_file, static_dir)
        text = js_file.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()

        # 1. Inspect document.createElement("input" | "textarea")
        for line_no, line in enumerate(lines, 1):
            m = _CREATE_INPUT_RE.search(line)
            if not m:
                continue
            tag = m.group(1).lower()
            window = "\n".join(lines[max(0, line_no - 2) : min(len(lines), line_no + 12)])
            if tag == "input" and _JS_SKIP_TYPE_RE.search(window):
                continue
            if (
                not strict_readonly_copy
                and tag == "textarea"
                and "readonly" in window
                and "execCommand" in window
            ):
                continue
            uses_helper = bool(_AUTOFILL_HELPER_RE.search(window))
            sets_inline = all(attr in window for attr in REQUIRED_INPUT_ATTRS)
            if uses_helper and helper_sets_all_attrs:
                continue
            if sets_inline:
                continue
            violations.append(
                f"{label}:{line_no} dynamically created <{tag}> "
                "missing autofill-suppression attributes"
            )

        # 2. Inspect inline <input ...> / <textarea ...> HTML strings in JS templates
        for match in _JS_INLINE_TAG_RE.finditer(text):
            tag = match.group(1).lower()
            raw_tag = match.group(0)
            parser = _AutofillAuditParser(f"{label} (inline)")
            parser.feed(raw_tag)
            if parser.violations:
                line_no = text.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{label}:{line_no} inline <{tag}> template "
                    "missing autofill-suppression attributes"
                )

    return violations


def audit_dark_mode_google_signin(static_dir: Path) -> list[str]:
    """Audit dark-mode Google Sign-In iframe CSS and ``filled_black``/``outline`` live switch."""
    violations: list[str] = []
    css_parts = [p.read_text(encoding="utf-8", errors="replace") for p in _iter_static_files(static_dir, "*.css")]
    js_parts = [p.read_text(encoding="utf-8", errors="replace") for p in _iter_static_files(static_dir, "*.js")]
    local_js = _strip_js_comments_preserving_lines("\n".join(js_parts))
    custom_gis_render = bool(re.search(r"google\.accounts\.id\.renderButton\s*\(", local_js))

    uses_shared_ui = _app_references_shared_ui(static_dir)
    if uses_shared_ui:
        ui_dir = _shared_ui_static_dir()
        if ui_dir is not None:
            css_parts.extend(
                p.read_text(encoding="utf-8", errors="replace") for p in sorted(ui_dir.rglob("*.css"))
            )
            # Only inherit shared JS dark-mode Google Sign-In checks when the app actually uses
            # initGoogleSignIn (never auto-pass a custom broken renderButton() implementation!).
            uses_shared_gis = bool(re.search(r"\binitGoogleSignIn\b", local_js))
            if uses_shared_gis and not custom_gis_render:
                auth_js = ui_dir / "auth.js"
                if auth_js.is_file():
                    js_parts.append(auth_js.read_text(encoding="utf-8", errors="replace"))

    css_text = "\n".join(css_parts)
    js_text = "\n".join(js_parts)

    if "color-scheme: light" not in css_text:
        violations.append("CSS missing 'color-scheme: light' for Google Sign-In iframe container")
    if "background: transparent" not in css_text:
        violations.append("CSS missing 'background: transparent' for Google Sign-In iframe container")
    if not re.search(r"iframe[^{]*\{", css_text):
        violations.append("CSS missing iframe selector rule for Google Sign-In button")

    if "prefers-color-scheme: dark" not in js_text:
        violations.append("JS missing matchMedia('(prefers-color-scheme: dark)') check for Google Sign-In")
    if "filled_black" not in js_text or "outline" not in js_text:
        violations.append("JS missing 'filled_black' / 'outline' theme switching for Google Sign-In")
    if not re.search(r"addEventListener\(\s*['\"]change['\"]|\.onchange\s*=", js_text):
        violations.append("JS missing live color-scheme change listener for Google Sign-In")

    return violations


def audit_no_native_popups(static_dir: Path) -> list[str]:
    """Audit static JS files (recursively) for forbidden native ``alert(``, ``confirm(``, or ``prompt(`` calls."""
    violations: list[str] = []
    for js_file in _iter_static_files(static_dir, "*.js"):
        label = _rel_label(js_file, static_dir)
        raw = js_file.read_text(encoding="utf-8", errors="replace")
        stripped = _strip_js_comments_preserving_lines(raw)
        for match in _NATIVE_POPUP_RE.finditer(stripped):
            line_no = stripped.count("\n", 0, match.start()) + 1
            violations.append(
                f"{label}:{line_no} uses forbidden native popup {match.group(0)!r}"
            )
    return violations


def audit_no_manual_theme_toggles(static_dir: Path) -> list[str]:
    """Audit HTML, CSS, and JS (recursively) for forbidden manual theme toggles, ``data-theme``, or ``localStorage`` theme keys."""
    violations: list[str] = []
    for html_file in _iter_static_files(static_dir, "*.html"):
        label = _rel_label(html_file, static_dir)
        cleaned = _strip_html_comments_preserving_lines(html_file.read_text(encoding="utf-8", errors="replace"))
        for m in _MANUAL_THEME_RE.finditer(cleaned):
            line_no = cleaned.count("\n", 0, m.start()) + 1
            violations.append(f"{label}:{line_no} forbidden manual theme pattern {m.group(0)!r}")
    for css_file in _iter_static_files(static_dir, "*.css"):
        label = _rel_label(css_file, static_dir)
        cleaned = _strip_css_comments_preserving_lines(css_file.read_text(encoding="utf-8", errors="replace"))
        for m in _MANUAL_THEME_RE.finditer(cleaned):
            line_no = cleaned.count("\n", 0, m.start()) + 1
            violations.append(f"{label}:{line_no} forbidden manual theme pattern {m.group(0)!r}")
    for js_file in _iter_static_files(static_dir, "*.js"):
        label = _rel_label(js_file, static_dir)
        cleaned = _strip_js_comments_preserving_lines(js_file.read_text(encoding="utf-8", errors="replace"))
        for m in _MANUAL_THEME_RE.finditer(cleaned):
            line_no = cleaned.count("\n", 0, m.start()) + 1
            violations.append(f"{label}:{line_no} forbidden manual theme pattern {m.group(0)!r}")
    return violations


def audit_dom_id_parity(
    static_dir: Path,
    *,
    index_ids: set[str] | None = None,
    ignored_ids: Iterable[str] = (),
    check_dollar_helper: bool = True,
) -> list[str]:
    """Assert literal ``getElementById(...)`` (and ``$(...)`` helper) IDs exist in static HTML."""
    index_file = static_dir / "index.html"
    if not index_file.is_file():
        return [f"Missing index.html in {static_dir}"]

    if index_ids is None:
        known_ids: set[str] = set()
        for html_file in _iter_static_files(static_dir, "*.html"):
            parser = _AutofillAuditParser(_rel_label(html_file, static_dir))
            parser.feed(html_file.read_text(encoding="utf-8"))
            known_ids.update(parser.ids)
            for tag in parser.custom_tags:
                known_ids.update(_CUSTOM_ELEMENT_IMPLICIT_IDS.get(tag, ()))
    else:
        known_ids = set(index_ids)

    ignored = set(ignored_ids)
    js_texts: list[str] = [
        _strip_js_comments(js_file.read_text(encoding="utf-8", errors="replace"))
        for js_file in _iter_static_files(static_dir, "*.js")
    ]
    # Detect `$` ID helper across the entire static JS tree so split ES modules importing `$` are audited too.
    has_dollar_helper = check_dollar_helper and any(
        _DOLLAR_ID_HELPER_DEF_RE.search(text) for text in js_texts
    )
    referenced: set[str] = set()
    for text in js_texts:
        referenced.update(_GET_ELEMENT_BY_ID_RE.findall(text))
        if has_dollar_helper:
            referenced.update(_DOLLAR_CALL_RE.findall(text))

    missing = sorted(referenced - known_ids - ignored)
    if missing:
        return [f"DOM IDs referenced in JS but missing from static HTML: {missing}"]
    return []


def audit_close_button_glyphs(static_dir: Path) -> list[str]:
    """Audit static ``*.html`` and ``*.js`` files (recursively) for raw close/dismiss button glyphs.

    Flags ``<button>`` elements and JS ``.textContent`` / ``.innerText`` / ``.innerHTML``
    assignments or DOM-builder object literals whose sole trimmed label is a raw close glyph
    (``×``, ``✕``, ``&times;``, ``&#215;``, ``&#10005;``, ``\\u00d7``, ``\\u2715``).
    Non-close multiplication expressions and prose (e.g. ``2 × 3``, ``1.5×``, ``2×``,
    ``×3``) are ignored.
    """
    static_path = Path(static_dir)
    violations: list[str] = []

    for html_file in _iter_static_files(static_path, "*.html"):
        parser = _CloseButtonGlyphParser(_rel_label(html_file, static_path))
        parser.feed(html_file.read_text(encoding="utf-8"))
        violations.extend(parser.violations)

    for js_file in _iter_static_files(static_path, "*.js"):
        label_file = _rel_label(js_file, static_path)
        raw = js_file.read_text(encoding="utf-8", errors="replace")
        stripped = _strip_js_comments_preserving_lines(raw)

        for match in _JS_INLINE_BUTTON_RE.finditer(stripped):
            label = _normalize_close_label(match.group(1), decode_js=True, strip_tags=True)
            if label in _RAW_CLOSE_GLYPHS:
                line_no = stripped.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{label_file}:{line_no} inline <button> uses raw close glyph {label!r}; "
                    "use inline SVG instead"
                )

        for match in _JS_TEXT_ASSIGN_RE.finditer(stripped):
            label = _normalize_close_label(match.group(2), decode_js=True)
            if label in _RAW_CLOSE_GLYPHS:
                line_no = stripped.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{label_file}:{line_no} assigns raw close glyph {label!r}; "
                    "use inline SVG instead"
                )

        for match in _JS_TEXT_PROP_RE.finditer(stripped):
            label = _normalize_close_label(match.group(2), decode_js=True)
            if label in _RAW_CLOSE_GLYPHS:
                line_no = stripped.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{label_file}:{line_no} defines raw close glyph {label!r}; "
                    "use inline SVG instead"
                )

    return violations


def audit_chrome_glyphs(static_dir: Path) -> list[str]:
    """Audit buttons & nav chrome (recursively) for raw close, arrow, sparkle, star, and robot-emoji glyphs."""
    static_path = Path(static_dir)
    violations = audit_close_button_glyphs(static_path)

    for html_file in _iter_static_files(static_path, "*.html"):
        parser = _ChromeGlyphParser(_rel_label(html_file, static_path))
        parser.feed(html_file.read_text(encoding="utf-8"))
        violations.extend(parser.violations)

    for js_file in _iter_static_files(static_path, "*.js"):
        label_file = _rel_label(js_file, static_path)
        raw = js_file.read_text(encoding="utf-8", errors="replace")
        stripped = _strip_js_comments_preserving_lines(raw)

        for match in _SPARKLES_ICON_CALL_RE.finditer(stripped):
            line_no = stripped.count("\n", 0, match.start()) + 1
            violations.append(
                f"{label_file}:{line_no} uses forbidden 'sparkles' icon; "
                "use Classic Robot ('robot') for AI or 'pin'/'bookmark' instead"
            )

        for match in _JS_INLINE_BUTTON_RE.finditer(stripped):
            label = _normalize_close_label(match.group(1), decode_js=True, strip_tags=True)
            if not label:
                continue
            line_no = stripped.count("\n", 0, match.start()) + 1
            for ch in label:
                if ch in _BANNED_CHROME_SPARKLE_GLYPHS:
                    violations.append(
                        f"{label_file}:{line_no} inline <button> uses banned chrome glyph {ch!r}; "
                        "use SVG sprite icon instead"
                    )
                    break
            arrow = _find_edge_chrome_arrow(label)
            if arrow:
                violations.append(
                    f"{label_file}:{line_no} inline <button> uses raw UI arrow glyph {arrow!r}; "
                    "use SVG sprite icon instead"
                )

        for regex, verb in ((_JS_TEXT_ASSIGN_RE, "assigns"), (_JS_TEXT_PROP_RE, "defines")):
            for match in regex.finditer(stripped):
                label = _normalize_close_label(match.group(2), decode_js=True)
                if not label:
                    continue
                if label in _BANNED_CHROME_SPARKLE_GLYPHS or label in _BANNED_CHROME_ARROW_GLYPHS:
                    line_no = stripped.count("\n", 0, match.start()) + 1
                    violations.append(
                        f"{label_file}:{line_no} {verb} raw chrome glyph {label!r}; "
                        "use SVG sprite icon instead"
                    )

    return violations


def _is_sub_1rem_font_size(value: str) -> bool:
    m = _SIMPLE_FONT_SIZE_RE.match(value)
    if not m:
        return False
    num = float(m.group(1))
    unit = m.group(2).lower()
    if unit == "px":
        return num < 16.0
    if unit in {"rem", "em"}:
        return num < 1.0
    if unit == "pt":
        return num < 12.0
    return False


def _selector_targets_text_control(selector_text: str) -> bool:
    for raw_sel in selector_text.split(","):
        sel = raw_sel.strip()
        if not sel:
            continue
        if not _FORM_CONTROL_SELECTOR_RE.search(sel):
            continue
        # Ignore checkbox/radio/range/etc.-only selectors
        if _SKIP_CSS_INPUT_TYPE_RE.search(sel) and "textarea" not in sel.lower() and "select" not in sel.lower():
            continue
        return True
    return False


def audit_ios_antizoom_css(static_dir: Path) -> list[str]:
    """Flag unconditional ``<1rem`` font sizes or ``font: inherit`` on text inputs outside ``@media (pointer: fine)``."""
    violations: list[str] = []
    for css_file in _iter_static_files(static_dir, "*.css"):
        css_label = _rel_label(css_file, static_dir)
        raw = css_file.read_text(encoding="utf-8", errors="replace")
        cleaned = _strip_css_comments_preserving_lines(raw)

        # Walk top-level & nested brace blocks tracking enclosing @media headers
        block_stack: list[tuple[str, str, int]] = []  # (kind: 'at'|'rule', header, start_line)
        buf: list[str] = []
        buf_start_line = 1
        line_no = 1
        in_quote: str | None = None
        escaped = False

        for ch in cleaned:
            if ch == "\n":
                line_no += 1
            if in_quote:
                buf.append(ch)
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == in_quote:
                    in_quote = None
                continue
            if ch in {"'", '"'}:
                in_quote = ch
                if not buf:
                    buf_start_line = line_no
                buf.append(ch)
                continue

            if ch == "{":
                header = "".join(buf).strip()
                header_line = buf_start_line
                buf.clear()
                buf_start_line = line_no
                kind = "at" if header.startswith("@") else "rule"
                block_stack.append((kind, header, header_line))
                continue

            if ch == "}":
                body = "".join(buf)
                buf.clear()
                buf_start_line = line_no
                if block_stack:
                    kind, header, header_line = block_stack.pop()
                    if kind == "rule" and _selector_targets_text_control(header):
                        in_fine_pointer = any(
                            k == "at"
                            and h.lower().startswith("@media")
                            and re.search(r"pointer\s*:\s*fine", h, re.IGNORECASE)
                            for k, h, _ in block_stack
                        )
                        if not in_fine_pointer:
                            if _FONT_INHERIT_RE.search(body):
                                violations.append(
                                    f"{css_label}:{header_line} rule {header!r} uses 'font: inherit' "
                                    "outside @media (pointer: fine) (breaks iOS Safari 1rem anti-zoom)"
                                )
                            for fm in _FONT_SIZE_DECL_RE.finditer(body):
                                val = fm.group(1).strip()
                                if _is_sub_1rem_font_size(val):
                                    violations.append(
                                        f"{css_label}:{header_line} rule {header!r} sets font-size: {val} "
                                        "(< 1rem) outside @media (pointer: fine) (triggers iOS Safari auto-zoom)"
                                    )
                continue

            if not buf and not ch.isspace():
                buf_start_line = line_no
            buf.append(ch)

    return violations


def audit_cache_bust_versions(static_dir: Path, *, allow_manual_v: bool = True) -> list[str]:
    """Audit ``?v=N`` cache-bust tokens for consistency (or forbid them when ``allow_manual_v=False``)."""
    occurrences: list[tuple[str, int, str]] = []
    for ext, stripper in (
        ("*.html", _strip_html_comments_preserving_lines),
        ("*.js", _strip_js_comments_preserving_lines),
        ("*.css", _strip_css_comments_preserving_lines),
    ):
        for path in _iter_static_files(static_dir, ext):
            cleaned = stripper(path.read_text(encoding="utf-8", errors="replace"))
            for m in _LOCAL_CACHE_BUST_RE.finditer(cleaned):
                url = m.group("url")
                if url.startswith("//"):
                    continue
                line_no = cleaned.count("\n", 0, m.start()) + 1
                occurrences.append((_rel_label(path, static_dir), line_no, m.group("ver")))

    if not occurrences:
        return []

    if not allow_manual_v:
        return [
            f"{fname}:{line} manual cache-bust '?v={ver}' is forbidden when using /_toolbox/ui/v/<hash>/; "
            "remove manual ?v= query strings"
            for fname, line, ver in occurrences
        ]

    distinct = sorted({ver for _, _, ver in occurrences})
    if len(distinct) > 1:
        summary = ", ".join(f"{fname}:{line}=?v={ver}" for fname, line, ver in occurrences[:12])
        return [
            f"Inconsistent ?v= cache-bust versions ({distinct}): {summary}"
        ]
    return []


def audit_shared_ui_chassis(app_dir: Path | str) -> list[str]:
    """Assert adoption of the shared ``/_toolbox/ui/v/`` chassis and CSS ``@layer`` cascade."""
    app_root = _resolve_app_root(app_dir)
    static_dir = _resolve_static_dir(app_dir)
    violations: list[str] = []

    if not _app_references_shared_ui(static_dir):
        violations.append(
            "App does not reference shared '/_toolbox/ui/v/' chassis (mount_toolbox_ui / toolbox_ui_head_tags)"
        )

    css_files = _iter_static_files(static_dir, "*.css")
    non_empty_css = [
        (p, _strip_css_comments_preserving_lines(p.read_text(encoding="utf-8", errors="replace")).strip())
        for p in css_files
    ]
    non_empty_css = [(p, txt) for p, txt in non_empty_css if txt]
    if non_empty_css and not any(_CSS_LAYER_RE.search(txt) for _, txt in non_empty_css):
        violations.append(
            "App CSS missing '@layer' adoption (wrap app-specific rules in '@layer app { ... }')"
        )

    # Check app/**/*.py or app/static/**/*.html for /_toolbox/ui/v/, mount_toolbox_ui, or register_shell_routes
    py_dir = app_root / "app"
    if py_dir.is_dir():
        py_corpus = "\n".join(
            p.read_text(encoding="utf-8", errors="replace") for p in _iter_py_files(py_dir)
        )
        html_corpus = "\n".join(
            p.read_text(encoding="utf-8", errors="replace") for p in _iter_static_files(static_dir, "*.html")
        )
        has_versioned_mount = (
            "mount_toolbox_ui" in py_corpus
            or "register_shell_routes" in py_corpus
            or "/_toolbox/ui/v/" in html_corpus
            or "/_toolbox/ui/v/" in py_corpus
        )
        if not has_versioned_mount:
            violations.append(
                "App backend/HTML does not wire versioned '/_toolbox/ui/v/' assets (call mount_toolbox_ui(app) or register_shell_routes(app, ...))"
            )

    return violations


def audit_pwa_contract(app_dir: Path | str) -> list[str]:
    """Audit PWA ``manifest.json`` and Wake-Portal-aware ``sw.js`` (``530`` + ``opaqueredirect`` handling)."""
    app_root = _resolve_app_root(app_dir)
    static_dir = _resolve_static_dir(app_dir)
    violations: list[str] = []

    py_dir = app_root / "app"
    py_corpus = ""
    if py_dir.is_dir():
        py_corpus = "\n".join(
            p.read_text(encoding="utf-8", errors="replace") for p in _iter_py_files(py_dir)
        )

    # 1. manifest.json check
    manifest_file = static_dir / "manifest.json"
    if manifest_file.is_file():
        try:
            doc = json.loads(manifest_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            violations.append(f"Invalid manifest.json: {exc}")
        else:
            if not isinstance(doc, dict) or not (doc.get("name") or doc.get("short_name")):
                violations.append("manifest.json missing required 'name' or 'short_name'")
            if not isinstance(doc, dict) or not doc.get("start_url"):
                violations.append("manifest.json missing required 'start_url'")
    elif "/manifest.json" not in py_corpus and "register_shell_routes" not in py_corpus:
        violations.append(f"Missing PWA manifest.json in {static_dir}")

    # 2. Service Worker Wake-Portal resilience check
    sw_file = static_dir / "sw.js"
    uses_sw_response = "sw_response" in py_corpus or "register_shell_routes" in py_corpus
    if not sw_file.is_file() and not uses_sw_response:
        violations.append(f"Missing PWA sw.js in {static_dir} (or sw_response() route)")
        return violations

    if sw_file.is_file():
        sw_text = _strip_js_comments_preserving_lines(sw_file.read_text(encoding="utf-8", errors="replace"))
        # Must NEVER broadly bypass /_toolbox/ (only /_toolbox/push/)
        if re.search(r"""startsWith\s*\(\s*['"]/_toolbox/['"]\s*\)""", sw_text):
            violations.append(
                "sw.js broadly bypasses '/_toolbox/'; narrow bypass to '/_toolbox/push/' so '/_toolbox/ui/' caches offline"
            )
        delegates_to_runtime = (
            uses_sw_response
            or "sw-runtime.js" in sw_text
            or "toolboxSw" in sw_text
            or "__TOOLBOX_SW__" in sw_text
        )
        if not delegates_to_runtime:
            if "530" not in sw_text:
                violations.append("sw.js missing Wake-Portal HTTP 530 sleeping-origin handling")
            if "opaqueredirect" not in sw_text:
                violations.append("sw.js missing Wake-Portal 'opaqueredirect' sleeping-origin handling")

    return violations


def audit_feedback_and_proposals(
    app_dir: Path | str,
    *,
    require_feedback: bool = True,
    require_advisor: bool = True,
) -> list[str]:
    """Audit backend Python files for ``toolbox-feedback`` wiring and proposal ``title`` field contract."""
    app_root = _resolve_app_root(app_dir)
    py_dir = app_root / "app"
    if not py_dir.is_dir():
        return [f"Missing Python app/ directory in {app_root}"]

    py_files = _iter_py_files(py_dir)
    py_corpus = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in py_files)
    violations: list[str] = []

    if require_feedback:
        uses_shared_runner = "ToolboxAgentRunner" in py_corpus
        explicitly_disabled = bool(re.search(r"enable_feedback\s*=\s*False", py_corpus))
        has_manual_feedback = any(
            token in py_corpus
            for token in (
                "ingest_turn_feedback",
                "append_feedback_instructions",
                "create_turn_feedback_dir",
                "toolbox-feedback",
                "record_host_feedback",
            )
        )
        if explicitly_disabled:
            violations.append("ToolboxAgentRunner disables toolbox-feedback (enable_feedback=False)")
        elif not (uses_shared_runner or has_manual_feedback):
            violations.append(
                "Backend missing toolbox-feedback wiring (use ToolboxAgentRunner or wire ingest_turn_feedback/append_feedback_instructions)"
            )

    if require_advisor:
        uses_registry = "ProposalRegistry" in py_corpus or "ProposalEnvelope" in py_corpus
        has_proposal_fence = bool(re.search(r"[a-z0-9-]+-proposal", py_corpus))
        if has_proposal_fence and not uses_registry:
            # Verify prompt/proposal schema includes a "title" field so StreamingProposalSanitizer._TITLE_RE works
            proposal_files = [
                p
                for p in py_files
                if re.search(r"[a-z0-9-]+-proposal", p.read_text(encoding="utf-8", errors="replace"))
            ]
            combined_prop = "\n".join(
                p.read_text(encoding="utf-8", errors="replace") for p in proposal_files
            )
            has_title_field = bool(
                re.search(r"""['"]title['"]\s*:""", combined_prop)
                or "normalize_proposal" in py_corpus
            )
            if not has_title_field:
                violations.append(
                    "Proposal schema/prompts missing required 'title' field "
                    "(breaks StreamingProposalSanitizer live title preview; use ProposalRegistry or include '\"title\": ...')"
                )
        elif not uses_registry and not has_proposal_fence:
            # Allow Studio-style apps that use ToolboxAgentRunner or StreamingProposalSanitizer
            if "ToolboxAgentRunner" not in py_corpus and "StreamingProposalSanitizer" not in py_corpus:
                violations.append(
                    "Advisor app missing ToolboxAgentRunner / ProposalRegistry / StreamingProposalSanitizer wiring"
                )

    return violations


def _is_safe_placeholder_email_domain(domain: str) -> bool:
    low = domain.lower().strip(".")
    if low in _SAFE_EMAIL_DOMAINS:
        return True
    return any(low.endswith(sfx) for sfx in _SAFE_EMAIL_SUFFIXES)


def audit_public_repo_hygiene(app_dir: Path | str) -> list[str]:
    """Audit tracked app files for personal emails, secrets, API keys, and GCP/Cloudflare identifiers."""
    app_root = _resolve_app_root(app_dir)
    violations: list[str] = []

    for path in sorted(app_root.rglob("*")):
        if path.is_dir():
            continue
        rel_parts = path.relative_to(app_root).parts
        if any(part in _HYGIENE_SKIP_DIRS for part in rel_parts):
            continue
        if path.name == ".env" or path.name.startswith(".env.") and path.name != ".env.example":
            continue
        if path.suffix.lower() not in _HYGIENE_TEXT_EXTS and path.name != ".env.example":
            continue

        rel = str(path.relative_to(app_root))
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

        for label, pattern in _SECRET_PATTERNS:
            for m in pattern.finditer(text):
                line_no = text.count("\n", 0, m.start()) + 1
                violations.append(f"{rel}:{line_no} possible leaked {label}")

        for m in _EMAIL_RE.finditer(text):
            domain = m.group(1)
            if not _is_safe_placeholder_email_domain(domain):
                line_no = text.count("\n", 0, m.start()) + 1
                violations.append(
                    f"{rel}:{line_no} non-placeholder email domain '@{domain}' in tracked file"
                )

        if path.name == ".env.example" or path.suffix.lower() in {".py", ".json", ".toml", ".sh"}:
            for m in _HARDCODED_SECRET_ENV_RE.finditer(text):
                key_name = m.group(1)
                val = m.group(2).strip("'\"")
                if not val or _PLACEHOLDER_VALUE_RE.match(val):
                    continue
                if len(val) >= 16 and len(set(val)) >= 6:
                    line_no = text.count("\n", 0, m.start()) + 1
                    violations.append(f"{rel}:{line_no} hardcoded secret-like value for {key_name}")
            for m in _HARDCODED_ORIGIN_ENV_RE.finditer(text):
                host = m.group(1).lower()
                if not _is_safe_placeholder_email_domain(host):
                    line_no = text.count("\n", 0, m.start()) + 1
                    violations.append(
                        f"{rel}:{line_no} non-placeholder domain {host!r} in tracked env/config file"
                    )

    return violations


_API_ROUTER_DEF_RE = re.compile(
    r"""(?P<var>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*APIRouter\s*\((?P<args>[^)]*)\)""",
    re.DOTALL,
)
_API_ROUTER_PREFIX_RE = re.compile(r"""\bprefix\s*=\s*['"](?P<prefix>/[^'"]*)['"]""")
_API_INCLUDE_ROUTER_RE = re.compile(
    r"""\.include_router\s*\(\s*(?P<expr>[A-Za-z0-9_.()]+)[^)]*?\bprefix\s*=\s*['"](?P<prefix>/[^'"]*)['"]""",
    re.DOTALL,
)
_API_ROUTE_DEC_RE = re.compile(
    r"""@(?P<var>[A-Za-z_][A-Za-z0-9_]*)\.(?:get|post|put|patch|delete|api_route)\s*\(\s*[fFrR]?['"](?P<path>(?:/[^'"]*)?)['"]""",
    re.DOTALL,
)
_API_EXTRACT_REG_RE = re.compile(
    r"""register_extract_endpoint\s*\([^)]*?['"](?P<path>/api/[^'"]+)['"]""",
    re.DOTALL,
)
_JS_API_LITERAL_RE = re.compile(r"""(['"`])(/api/[A-Za-z0-9_/${}.:?&=%-]+)\1""")
_HTML_API_ENDPOINT_RE = re.compile(r"""\bendpoint\s*=\s*['"](/api/[^'"?]+)['"]""", re.IGNORECASE)
_JS_TRAILING_QS_INTERP_RE = re.compile(r"""(?<!/)\$\{[^}]+\}$""")
_JS_INTERP_RE = re.compile(r"""\$\{[^}]+\}""")

_CHAT_AUTOSCROLL_MAYBE_SCROLL_RE = re.compile(r"""(?:\?\.|\.)maybeScroll\s*\(""")
_RENDER_LIVE_ACTIVITY_STRING_ARG_RE = re.compile(
    r"""\brenderLiveActivity\s*\(\s*(?:[^,();'"]+|\([^()]*\)|'[^']*'|"[^"]*")+\s*,\s*(?:['"`]|(?!\{)[^,\n;)]*(?:\|\||\?\?)\s*['"`])"""
)
_SANITIZE_PROPOSALS_BAD_DESTRUCTURE_RE = re.compile(
    r"""\{(?:[^}]*,)?\s*(?:visibleText|pendingTitle)\b[^}]*\}\s*=\s*sanitizeStreamingProposals\s*\("""
)
_SANITIZE_PROPOSALS_BAD_PROP_RE = re.compile(
    r"""\bsanitizeStreamingProposals\s*\([^)]*\)\s*(?:\?\.|\.)(?:visibleText|pendingTitle)\b"""
)

_ADVISOR_ROUTE_SUFFIXES: tuple[str, ...] = (
    "/threads",
    "/threads/{thread_id}",
    "/threads/{thread_id}/messages",
    "/threads/{thread_id}/chat",
    "/threads/{thread_id}/cancel",
    "/cancel",
    "/stream",
    "/apply-proposal",
    "/proposals/apply",
    "/proposals/batch-apply",
    "/proposals/dismiss",
    "/proposals/undo",
    "/proposals/{proposal_id}/apply",
    "/proposals/{proposal_id}/dismiss",
    "/proposals/{proposal_id}/undo",
)

_CORE_HELPER_ROUTES: dict[str, tuple[str, ...]] = {
    "register_bootstrap_routes": ("/api/bootstrap", "/api/me", "/api/auth/me"),
    "register_auth_routes": (
        "/api/public-config",
        "/api/auth/google",
        "/api/auth/google/redirect",
        "/api/auth/dev",
        "/api/auth/logout",
        "/api/bootstrap",
        "/api/me",
        "/api/auth/me",
    ),
    "register_advisor_routes": tuple(f"/api/advisor{suffix}" for suffix in _ADVISOR_ROUTE_SUFFIXES),
    "register_settings_routes": (
        "/api/suite/settings",
        "/api/suite/app-settings",
        "/api/suite/admin/custom-prompt",
        "/api/usage",
    ),
    "register_push_routes": (
        "/api/push/settings",
        "/api/push/subscribe",
        "/api/push/preferences",
        "/api/push/test",
    ),
}


def _collect_module_str_constants(
    tree: ast.Module,
) -> tuple[dict[str, str], dict[str, tuple[str, ...]]]:
    """Collect simple module-level string and string-sequence constants for static route parsing."""
    const_str: dict[str, str] = {}
    const_seq: dict[str, tuple[str, ...]] = {}

    def _record(target: ast.AST, value: ast.AST | None) -> None:
        if not isinstance(target, ast.Name) or value is None:
            return
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            const_str[target.id] = value.value
        elif isinstance(value, (ast.Tuple, ast.List, ast.Set)):
            items: list[str] = []
            for elt in value.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    items.append(elt.value)
                elif isinstance(elt, ast.Name) and elt.id in const_str:
                    items.append(const_str[elt.id])
            if items:
                const_seq[target.id] = tuple(items)

    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                _record(target, stmt.value)
        elif isinstance(stmt, ast.AnnAssign):
            _record(stmt.target, stmt.value)
    return const_str, const_seq


def _eval_ast_str(node: ast.AST | None, const_str: dict[str, str]) -> str | None:
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in const_str:
        return const_str[node.id]
    return None


def _eval_ast_str_seq(
    node: ast.AST | None,
    const_str: dict[str, str],
    const_seq: dict[str, tuple[str, ...]],
) -> list[str]:
    if node is None:
        return []
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        out: list[str] = []
        for elt in node.elts:
            val = _eval_ast_str(elt, const_str)
            if val is not None:
                out.append(val)
        return out
    if isinstance(node, ast.Name) and node.id in const_seq:
        return list(const_seq[node.id])
    single = _eval_ast_str(node, const_str)
    return [single] if single is not None else []


def _eval_ast_bool(node: ast.AST | None) -> bool | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        return node.value
    return None


def _call_helper_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _extract_core_helper_routes_from_text(text: str) -> set[str]:
    """Parse ``register_{bootstrap,auth,advisor}_routes(...)`` calls and expand aliases/prefixes."""
    routes: set[str] = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        for helper_name, helper_routes in _CORE_HELPER_ROUTES.items():
            if f"{helper_name}(" in text:
                routes.update(helper_routes)
        return routes

    const_str, const_seq = _collect_module_str_constants(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        helper = _call_helper_name(node)
        if helper not in _CORE_HELPER_ROUTES:
            continue
        kw_map = {kw.arg: kw.value for kw in node.keywords if kw.arg is not None}

        if helper == "register_bootstrap_routes":
            routes.update(_CORE_HELPER_ROUTES["register_bootstrap_routes"])
        elif helper == "register_auth_routes":
            include_dev = _eval_ast_bool(kw_map.get("include_dev_login"))
            for route in _CORE_HELPER_ROUTES["register_auth_routes"]:
                if route == "/api/auth/dev" and include_dev is False:
                    continue
                routes.add(route)
            for alias in _eval_ast_str_seq(kw_map.get("public_config_aliases"), const_str, const_seq):
                clean = alias.strip().rstrip("/") or "/"
                if clean.startswith("/api/"):
                    routes.add(clean)
            if include_dev is not False:
                for alias in _eval_ast_str_seq(kw_map.get("dev_login_aliases"), const_str, const_seq):
                    clean = alias.strip().rstrip("/") or "/"
                    if clean.startswith("/api/"):
                        routes.add(clean)
        elif helper == "register_advisor_routes":
            resolved_prefix = _eval_ast_str(kw_map.get("prefix"), const_str)
            primary_prefix = (resolved_prefix or "/api/advisor").strip().rstrip("/")
            legacy_prefixes = _eval_ast_str_seq(kw_map.get("legacy_prefixes"), const_str, const_seq)
            include_chat_aliases = _eval_ast_bool(kw_map.get("include_thread_chat_aliases"))
            suffixes = tuple(
                s
                for s in _ADVISOR_ROUTE_SUFFIXES
                if not (include_chat_aliases is False and s == "/threads/{thread_id}/chat")
            )
            for raw_pref in (primary_prefix, *legacy_prefixes):
                clean_pref = raw_pref.strip().rstrip("/")
                if not clean_pref.startswith("/api"):
                    continue
                for suffix in suffixes:
                    routes.add(f"{clean_pref}{suffix}")
        elif helper == "register_settings_routes":
            routes.update(_CORE_HELPER_ROUTES["register_settings_routes"])
            for alias in _eval_ast_str_seq(kw_map.get("usage_aliases"), const_str, const_seq):
                clean = alias.strip().rstrip("/") or "/"
                if clean.startswith("/api/"):
                    routes.add(clean)
        elif helper == "register_push_routes":
            routes.update(_CORE_HELPER_ROUTES["register_push_routes"])

    return routes


def _compile_route_pattern(route_path: str) -> re.Pattern[str]:
    clean = route_path.split("?", 1)[0].rstrip("/") or "/"
    parts: list[str] = []
    pos = 0
    for m in re.finditer(r"\{([^}]+)\}", clean):
        parts.append(re.escape(clean[pos : m.start()]))
        spec = m.group(1)
        parts.append(".+" if spec.endswith(":path") else "[^/]+")
        pos = m.end()
    parts.append(re.escape(clean[pos:]))
    return re.compile("^" + "".join(parts) + "$")


def _extract_backend_api_routes(py_dir: Path) -> set[str]:
    """Collect ``/api/...`` route patterns declared in ``app/**/*.py`` (including APIRouter prefixes & core helpers)."""
    routes: set[str] = set()
    py_files = _iter_py_files(py_dir)
    include_prefixes: dict[str, set[str]] = {}

    for py_file in py_files:
        text = py_file.read_text(encoding="utf-8", errors="replace")
        for m in _API_INCLUDE_ROUTER_RE.finditer(text):
            expr = m.group("expr").strip()
            prefix = m.group("prefix").rstrip("/")
            short = expr.split(".")[-1].split("(")[0].strip()
            if short:
                include_prefixes.setdefault(short, set()).add(prefix)

    for py_file in py_files:
        text = py_file.read_text(encoding="utf-8", errors="replace")
        router_prefixes: dict[str, str] = {}
        for m in _API_ROUTER_DEF_RE.finditer(text):
            pm = _API_ROUTER_PREFIX_RE.search(m.group("args"))
            if pm:
                router_prefixes[m.group("var")] = pm.group("prefix").rstrip("/")

        file_stem = py_file.stem
        for m in _API_ROUTE_DEC_RE.finditer(text):
            var = m.group("var")
            raw_path = m.group("path")
            pref = router_prefixes.get(var, "")
            candidates: list[str] = []
            if pref:
                combined = f"{pref}{raw_path}" if raw_path.startswith("/") else f"{pref}/{raw_path}"
                candidates.append(combined)
            else:
                candidates.append(raw_path)
            for inc_key in (var, file_stem):
                for inc_pref in include_prefixes.get(inc_key, ()):
                    base_p = candidates[0]
                    if not base_p.startswith(inc_pref):
                        candidates.append(f"{inc_pref}{base_p}")
            for cand in candidates:
                if cand.startswith("/api/"):
                    routes.add(cand)

        for m in _API_EXTRACT_REG_RE.finditer(text):
            routes.add(m.group("path"))

        routes.update(_extract_core_helper_routes_from_text(text))

    return routes


def audit_js_api_routes(
    app_dir: Path | str,
    *,
    ignored_routes: Iterable[str] = (),
) -> list[str]:
    """Cross-check literal ``/api/...`` URLs in static JS/HTML against backend route declarations."""
    app_root = _resolve_app_root(app_dir)
    static_dir = _resolve_static_dir(app_dir)
    py_dir = app_root / "app"
    if not py_dir.is_dir() or not static_dir.is_dir():
        return []

    routes = _extract_backend_api_routes(py_dir)
    compiled = [_compile_route_pattern(r) for r in sorted(routes)]
    ignored = set(ignored_routes)
    ignored_patterns = [_compile_route_pattern(r) for r in sorted(ignored)]

    refs: list[tuple[str, int, str, str]] = []
    for js_file in _iter_static_files(static_dir, "*.js"):
        label = _rel_label(js_file, static_dir)
        cleaned = _strip_js_comments_preserving_lines(
            js_file.read_text(encoding="utf-8", errors="replace")
        )
        for m in _JS_API_LITERAL_RE.finditer(cleaned):
            raw = m.group(2)
            # Skip trailing-slash prefix checks like url.startsWith("/api/auth/")
            if raw.endswith("/"):
                continue
            path = raw.split("?", 1)[0]
            path = _JS_TRAILING_QS_INTERP_RE.sub("", path)
            norm = _JS_INTERP_RE.sub("__PARAM__", path).rstrip("/") or "/"
            if norm == "/api":
                continue
            line_no = cleaned.count("\n", 0, m.start()) + 1
            refs.append((label, line_no, raw, norm))

    for html_file in _iter_static_files(static_dir, "*.html"):
        label = _rel_label(html_file, static_dir)
        cleaned = _strip_html_comments_preserving_lines(
            html_file.read_text(encoding="utf-8", errors="replace")
        )
        for m in _HTML_API_ENDPOINT_RE.finditer(cleaned):
            raw = m.group(1)
            norm = raw.split("?", 1)[0].rstrip("/") or "/"
            line_no = cleaned.count("\n", 0, m.start()) + 1
            refs.append((label, line_no, raw, norm))

    if not refs:
        return []

    violations: list[str] = []
    seen_missing: set[tuple[str, str]] = set()
    for label, line_no, raw, norm in refs:
        if any(p.match(norm) for p in ignored_patterns) or raw in ignored or norm in ignored:
            continue
        if any(p.match(norm) for p in compiled):
            continue
        key = (label, norm)
        if key in seen_missing:
            continue
        seen_missing.add(key)
        violations.append(
            f"{label}:{line_no} references API route {raw!r} (normalized {norm!r}) "
            "not found in backend app/**/*.py route definitions"
        )
    return violations


def audit_toolbox_ui_js_usage(static_dir: Path) -> list[str]:
    """Catch known fatal ``toolbox-ui`` advisor helper API mismatches in app static JS."""
    violations: list[str] = []
    for js_file in _iter_static_files(static_dir, "*.js"):
        label = _rel_label(js_file, static_dir)
        cleaned = _strip_js_comments_preserving_lines(
            js_file.read_text(encoding="utf-8", errors="replace")
        )
        for m in _CHAT_AUTOSCROLL_MAYBE_SCROLL_RE.finditer(cleaned):
            line_no = cleaned.count("\n", 0, m.start()) + 1
            violations.append(
                f"{label}:{line_no} calls nonexistent '.maybeScroll()'; "
                "use initChatAutoScroll().scrollToBottom() instead"
            )
        for m in _RENDER_LIVE_ACTIVITY_STRING_ARG_RE.finditer(cleaned):
            line_no = cleaned.count("\n", 0, m.start()) + 1
            violations.append(
                f"{label}:{line_no} passes a string as the 2nd argument to renderLiveActivity(); "
                "pass an options object { text, startedAt, active: true }"
            )
        for m in _SANITIZE_PROPOSALS_BAD_DESTRUCTURE_RE.finditer(cleaned):
            line_no = cleaned.count("\n", 0, m.start()) + 1
            violations.append(
                f"{label}:{line_no} destructures nonexistent visibleText/pendingTitle from "
                "sanitizeStreamingProposals(); use { text, buildingProposal, pendingCount, titles, malformedBlocks }"
            )
        for m in _SANITIZE_PROPOSALS_BAD_PROP_RE.finditer(cleaned):
            line_no = cleaned.count("\n", 0, m.start()) + 1
            violations.append(
                f"{label}:{line_no} reads nonexistent .visibleText/.pendingTitle from "
                "sanitizeStreamingProposals(); use .text and pass the full sanitized object"
            )
    return violations


def audit_js_syntax(static_dir: Path) -> list[str]:
    """Validate syntax of all ``*.js`` files under ``static_dir`` using ``node --check``."""
    js_files = sorted(static_dir.rglob("*.js"))
    if not js_files:
        return []
    node = shutil.which("node")
    if not node:
        return []
    violations: list[str] = []
    for js_file in js_files:
        proc = subprocess.run(
            [node, "--check", str(js_file)],
            cwd=str(static_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip().splitlines()
            snippet = " | ".join(detail[:3])[:300]
            violations.append(f"{js_file.relative_to(static_dir)} syntax error: {snippet}")
    return violations


def assert_ux_and_autofill_hygiene(
    app_dir: Path | str,
    *,
    ignored_ids: Iterable[str] = (),
    check_dollar_helper: bool = True,
    strict_readonly_copy: bool = False,
    check_close_buttons: bool = True,
) -> None:
    """Assert Toolbox UX, autofill-suppression, dark-mode GIS, no-popup, DOM ID, and close-button contracts."""
    static_dir = _resolve_static_dir(app_dir)
    if not static_dir.is_dir():
        raise AssertionError(f"Static directory not found for app_dir={app_dir!r}: {static_dir}")

    violations: list[str] = []
    html_violations, index_ids = audit_static_html_autofill(static_dir)
    violations.extend(html_violations)
    violations.extend(audit_js_autofill(static_dir, strict_readonly_copy=strict_readonly_copy))
    violations.extend(audit_dark_mode_google_signin(static_dir))
    violations.extend(audit_no_native_popups(static_dir))
    violations.extend(
        audit_dom_id_parity(
            static_dir,
            index_ids=index_ids,
            ignored_ids=ignored_ids,
            check_dollar_helper=check_dollar_helper,
        )
    )
    if check_close_buttons:
        violations.extend(audit_close_button_glyphs(static_dir))

    assert not violations, "UX & autofill hygiene violations:\n- " + "\n- ".join(violations)


_FORBIDDEN_CUSTOM_AUTH_ROUTES: frozenset[str] = frozenset(
    {
        "/api/auth/google",
        "/api/auth/dev",
        "/api/auth/dev-login",
        "/api/auth/logout",
    }
)
_ROUTER_ROUTES_MUTATION_METHODS: frozenset[str] = frozenset(
    {"remove", "pop", "clear", "insert", "append", "extend"}
)
_PRAGMA_JOURNAL_MODE_RE = re.compile(r"\bPRAGMA\s+journal_mode\b", re.IGNORECASE)
_PRAGMA_TABLE_INFO_RE = re.compile(r"\bPRAGMA\s+table_info\s*\(", re.IGNORECASE)
_CREATE_ADVISOR_IMPORT_RE = re.compile(
    r"""\bimport\s*\{[^}]*\bcreateAdvisorController\b[^}]*\}\s*from\s*['"]toolbox-ui(?:/[^'"]*)?['"]""",
    re.DOTALL,
)
_CREATE_ADVISOR_CALL_RE = re.compile(r"""\bcreateAdvisorController\s*\(""")
_CSP_SHA256_RE = re.compile(r"""'sha256-[A-Za-z0-9+/=]+'""")


def _iter_parsed_py_files(py_dir: Path, app_root: Path) -> list[tuple[Path, str, str, ast.Module | None]]:
    out: list[tuple[Path, str, str, ast.Module | None]] = []
    for py_file in _iter_py_files(py_dir):
        rel = _rel_label(py_file, app_root)
        text = py_file.read_text(encoding="utf-8", errors="replace")
        try:
            tree: ast.Module | None = ast.parse(text, filename=rel)
        except SyntaxError:
            tree = None
        out.append((py_file, rel, text, tree))
    return out


def _is_router_routes_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Subscript):
        return _is_router_routes_expr(node.value)
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "routes"
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "router"
    )


def _is_dev_bypass_allowed_with_request(call: ast.Call) -> bool:
    if _call_helper_name(call) != "is_dev_bypass_allowed":
        return False
    if len(call.args) >= 3:
        arg = call.args[2]
        return not (isinstance(arg, ast.Constant) and arg.value is None)
    for kw in call.keywords:
        if kw.arg == "request":
            return not (isinstance(kw.value, ast.Constant) and kw.value.value is None)
    return False


def _collect_scope_dev_bypass_usage(nodes: Sequence[ast.AST]) -> tuple[bool, list[int]]:
    """Inspect one lexical scope (excluding nested defs/classes and validate_https_runtime calls)."""
    has_guarded_call = False
    attr_read_lines: list[int] = []

    def _visit(node: ast.AST) -> None:
        nonlocal has_guarded_call
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        if isinstance(node, ast.Call):
            callee = _call_helper_name(node)
            if callee == "validate_https_runtime":
                return
            if _is_dev_bypass_allowed_with_request(node):
                has_guarded_call = True
            if (
                callee == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value == "dev_bypass_email"
            ):
                attr_read_lines.append(node.lineno)
        elif (
            isinstance(node, ast.Attribute)
            and node.attr == "dev_bypass_email"
            and isinstance(node.ctx, ast.Load)
        ):
            attr_read_lines.append(node.lineno)
        for child in ast.iter_child_nodes(node):
            _visit(child)

    for stmt in nodes:
        _visit(stmt)
    return has_guarded_call, attr_read_lines


def _extract_docstring_node_ids(tree: ast.Module) -> set[int]:
    """Return ``id(expr.value)`` for module, class, and function docstrings so SQL checks skip docs."""
    doc_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                doc_ids.add(id(first.value))
    return doc_ids


def _string_fragment_from_expr(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for val in node.values:
            if isinstance(val, ast.Constant) and isinstance(val.value, str):
                parts.append(val.value)
            else:
                parts.append("{}")
        return "".join(parts)
    return None


def audit_auth_and_csrf_contract(app_dir: Path | str) -> list[str]:
    """Point 15: enforce unified ``install_origin_csrf_middleware`` + ``register_auth_routes`` contract."""
    app_root = _resolve_app_root(app_dir)
    py_dir = app_root / "app"
    if not py_dir.is_dir():
        return [f"Missing Python app/ directory in {app_root}"]

    parsed_files = _iter_parsed_py_files(py_dir, app_root)
    violations: list[str] = []
    has_csrf_middleware = False
    has_register_auth = False

    for py_file, rel, text, tree in parsed_files:
        if tree is None:
            if "install_origin_csrf_middleware(" in text:
                has_csrf_middleware = True
            if "register_auth_routes(" in text:
                has_register_auth = True
            if re.search(r"\brouter\.routes\s*(?:\[:\])?\s*=", text):
                violations.append(
                    f"{rel}: mutates app.router.routes directly; pass aliases/options to register_auth_routes()"
                )
            continue

        const_str, _ = _collect_module_str_constants(tree)
        router_prefixes: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                if _call_helper_name(node.value) == "APIRouter":
                    pref = ""
                    for kw in node.value.keywords:
                        if kw.arg == "prefix":
                            val = _eval_ast_str(kw.value, const_str)
                            if val:
                                pref = val.rstrip("/")
                    if pref:
                        for target in node.targets:
                            if isinstance(target, ast.Name):
                                router_prefixes[target.id] = pref

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                callee = _call_helper_name(node)
                if callee == "install_origin_csrf_middleware":
                    has_csrf_middleware = True
                elif callee == "register_auth_routes":
                    has_register_auth = True
                elif isinstance(node.func, ast.Attribute) and node.func.attr == "delete_cookie":
                    violations.append(
                        f"{rel}:{node.lineno} calls bare delete_cookie(); "
                        "use TokenSigner.clear_session_cookie() via register_auth_routes()"
                    )
                elif (
                    isinstance(node.func, ast.Attribute)
                    and node.func.attr in _ROUTER_ROUTES_MUTATION_METHODS
                    and _is_router_routes_expr(node.func.value)
                ):
                    violations.append(
                        f"{rel}:{node.lineno} mutates app.router.routes via .{node.func.attr}(); "
                        "configure route aliases cleanly instead"
                    )
                elif callee == "is_dev_bypass_allowed" and not _is_dev_bypass_allowed_with_request(node):
                    violations.append(
                        f"{rel}:{node.lineno} calls is_dev_bypass_allowed() without request=... "
                        "(missing loopback/proxy guard)"
                    )

            elif isinstance(node, ast.Assign):
                if any(_is_router_routes_expr(t) for t in node.targets):
                    violations.append(
                        f"{rel}:{node.lineno} mutates app.router.routes directly; "
                        "configure route aliases via register_auth_routes() instead"
                    )
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                if _is_router_routes_expr(node.target):
                    violations.append(
                        f"{rel}:{node.lineno} mutates app.router.routes directly; "
                        "configure route aliases via register_auth_routes() instead"
                    )
            elif isinstance(node, ast.Delete):
                if any(_is_router_routes_expr(t) for t in node.targets):
                    violations.append(
                        f"{rel}:{node.lineno} deletes from app.router.routes directly; "
                        "configure route aliases via register_auth_routes() instead"
                    )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if not (
                        isinstance(dec, ast.Call)
                        and isinstance(dec.func, ast.Attribute)
                        and dec.func.attr in {"get", "post", "put", "patch", "delete", "api_route"}
                    ):
                        continue
                    raw_path: str | None = None
                    if dec.args:
                        raw_path = _eval_ast_str(dec.args[0], const_str)
                    else:
                        for kw in dec.keywords:
                            if kw.arg == "path":
                                raw_path = _eval_ast_str(kw.value, const_str)
                    if raw_path is None:
                        continue
                    router_var = dec.func.value.id if isinstance(dec.func.value, ast.Name) else ""
                    pref = router_prefixes.get(router_var, "")
                    full_path = f"{pref}{raw_path}" if (pref and raw_path.startswith("/")) else (
                        f"{pref}/{raw_path}" if pref else raw_path
                    )
                    norm_path = full_path.rstrip("/") or "/"
                    if norm_path in _FORBIDDEN_CUSTOM_AUTH_ROUTES:
                        violations.append(
                            f"{rel}:{dec.lineno} defines custom auth route {norm_path!r}; "
                            "delegate auth routes to toolbox_core.app_routes.register_auth_routes()"
                        )

        # Unguarded dev_bypass_email reads outside app/config.py
        if py_file.name != "config.py":
            mod_guarded, mod_lines = _collect_scope_dev_bypass_usage(tree.body)
            if mod_lines and not mod_guarded:
                violations.append(
                    f"{rel}:{mod_lines[0]} reads dev_bypass_email without guarding via "
                    "is_dev_bypass_allowed(..., request=...)"
                )
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    fn_guarded, fn_lines = _collect_scope_dev_bypass_usage(node.body)
                    if fn_lines and not fn_guarded:
                        violations.append(
                            f"{rel}:{fn_lines[0]} reads dev_bypass_email in {node.name}() without "
                            "guarding via is_dev_bypass_allowed(..., request=...)"
                        )

    if not has_csrf_middleware:
        violations.append(
            "Backend app/**/*.py missing install_origin_csrf_middleware(...) wiring"
        )
    if not has_register_auth:
        violations.append(
            "Backend app/**/*.py missing register_auth_routes(...) wiring"
        )

    return violations


def _walk_sqlite_ast(
    node: ast.AST,
    *,
    rel: str,
    enclosing_fn: str,
    sqlite_mod_aliases: set[str],
    sqlite_connect_aliases: set[str],
    doc_ids: set[int],
    seen_journal_lines: set[int],
    seen_table_info_lines: set[int],
    violations: list[str],
) -> None:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        enclosing_fn = node.name
    elif isinstance(node, ast.Call):
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "connect"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in sqlite_mod_aliases
        ) or (
            isinstance(node.func, ast.Name)
            and node.func.id in sqlite_connect_aliases
        ):
            violations.append(
                f"{rel}:{node.lineno} uses raw sqlite3.connect(); "
                "use toolbox_core.sqlite.SQLiteDatabase or sqlite_connection() instead"
            )

    if id(node) not in doc_ids:
        fragment = _string_fragment_from_expr(node)
        if fragment:
            lineno = getattr(node, "lineno", 1)
            if _PRAGMA_JOURNAL_MODE_RE.search(fragment) and lineno not in seen_journal_lines:
                seen_journal_lines.add(lineno)
                violations.append(
                    f"{rel}:{lineno} executes 'PRAGMA journal_mode' in app code; "
                    "WAL mode is initialized once by toolbox_core.sqlite.SQLiteDatabase / init_wal_mode()"
                )
            if (
                _PRAGMA_TABLE_INFO_RE.search(fragment)
                and enclosing_fn not in {"ensure_columns", "run_migrations"}
                and lineno not in seen_table_info_lines
            ):
                seen_table_info_lines.add(lineno)
                violations.append(
                    f"{rel}:{lineno} runs ad-hoc 'PRAGMA table_info(' outside "
                    "ensure_columns/run_migrations"
                )
        if isinstance(node, ast.JoinedStr):
            return

    for child in ast.iter_child_nodes(node):
        _walk_sqlite_ast(
            child,
            rel=rel,
            enclosing_fn=enclosing_fn,
            sqlite_mod_aliases=sqlite_mod_aliases,
            sqlite_connect_aliases=sqlite_connect_aliases,
            doc_ids=doc_ids,
            seen_journal_lines=seen_journal_lines,
            seen_table_info_lines=seen_table_info_lines,
            violations=violations,
        )


def audit_sqlite_chassis_contract(app_dir: Path | str) -> list[str]:
    """Point 16: enforce ``SQLiteDatabase`` / ``sqlite_connection`` and ``run_migrations`` hygiene."""
    app_root = _resolve_app_root(app_dir)
    py_dir = app_root / "app"
    if not py_dir.is_dir():
        return [f"Missing Python app/ directory in {app_root}"]

    parsed_files = _iter_parsed_py_files(py_dir, app_root)
    violations: list[str] = []

    for _, rel, text, tree in parsed_files:
        if tree is None:
            if "sqlite3.connect(" in text:
                violations.append(
                    f"{rel}: uses raw sqlite3.connect(); use toolbox_core.sqlite.SQLiteDatabase instead"
                )
            continue

        sqlite_mod_aliases: set[str] = {"sqlite3"}
        sqlite_connect_aliases: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "sqlite3":
                        sqlite_mod_aliases.add(alias.asname or "sqlite3")
            elif isinstance(node, ast.ImportFrom) and node.module == "sqlite3":
                for alias in node.names:
                    if alias.name == "connect":
                        sqlite_connect_aliases.add(alias.asname or "connect")

        _walk_sqlite_ast(
            tree,
            rel=rel,
            enclosing_fn="",
            sqlite_mod_aliases=sqlite_mod_aliases,
            sqlite_connect_aliases=sqlite_connect_aliases,
            doc_ids=_extract_docstring_node_ids(tree),
            seen_journal_lines=set(),
            seen_table_info_lines=set(),
            violations=violations,
        )

    return violations


def audit_advisor_chassis_contract(
    app_dir: Path | str,
    static_dir: Path | None = None,
) -> list[str]:
    """Point 17: require ``register_advisor_routes`` in backend and ``createAdvisorController`` in static JS."""
    app_root = _resolve_app_root(app_dir)
    resolved_static = static_dir if static_dir is not None else _resolve_static_dir(app_dir)
    py_dir = app_root / "app"
    if not py_dir.is_dir():
        return [f"Missing Python app/ directory in {app_root}"]

    violations: list[str] = []
    has_register_advisor = False
    for _, _, text, tree in _iter_parsed_py_files(py_dir, app_root):
        if tree is None:
            if "register_advisor_routes(" in text:
                has_register_advisor = True
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _call_helper_name(node) == "register_advisor_routes":
                has_register_advisor = True
                break
        if has_register_advisor:
            break

    if not has_register_advisor:
        violations.append(
            "Backend app/**/*.py missing register_advisor_routes(...) wiring "
            "(Advisor apps must use toolbox_core.app_routes.register_advisor_routes)"
        )

    js_files = _iter_static_files(resolved_static, "*.js")
    has_import = False
    has_call = False
    for js_file in js_files:
        cleaned = _strip_js_comments_preserving_lines(
            js_file.read_text(encoding="utf-8", errors="replace")
        )
        if _CREATE_ADVISOR_IMPORT_RE.search(cleaned):
            has_import = True
        if _CREATE_ADVISOR_CALL_RE.search(cleaned):
            has_call = True

    if not has_import or not has_call:
        missing_bits = []
        if not has_import:
            missing_bits.append('import from "toolbox-ui"')
        if not has_call:
            missing_bits.append("invocation")
        violations.append(
            f"Static JS missing createAdvisorController() {' and '.join(missing_bits)} "
            "(Advisor apps must delegate drawer streaming/proposals to createAdvisorController)"
        )

    return violations


def _is_unbounded_read_call(call: ast.Call) -> bool:
    if not isinstance(call.func, ast.Attribute):
        return False
    attr = call.func.attr
    if attr == "body":
        return not call.args and not call.keywords
    if attr == "read":
        if not call.args and not call.keywords:
            return True
        if len(call.args) == 1 and not call.keywords:
            arg = call.args[0]
            if isinstance(arg, ast.Constant) and arg.value is None:
                return True
            if isinstance(arg, ast.Constant) and isinstance(arg.value, int) and arg.value <= 0:
                return True
            if (
                isinstance(arg, ast.UnaryOp)
                and isinstance(arg.op, ast.USub)
                and isinstance(arg.operand, ast.Constant)
                and isinstance(arg.operand.value, int)
            ):
                return True
    return False


def audit_multipart_uploads_contract(app_dir: Path | str) -> list[str]:
    """Point 18: forbid raw ``BytesParser`` in ``app/`` and unbounded ``await *.body()``/``read()`` in ``app/routes/``."""
    app_root = _resolve_app_root(app_dir)
    py_dir = app_root / "app"
    if not py_dir.is_dir():
        return [f"Missing Python app/ directory in {app_root}"]

    violations: list[str] = []
    for py_file, rel, text, tree in _iter_parsed_py_files(py_dir, app_root):
        in_routes = "routes" in py_file.relative_to(py_dir).parts
        if tree is None:
            if "BytesParser" in text:
                violations.append(
                    f"{rel}: uses BytesParser directly; delegate to toolbox_core.uploads.parse_multipart_or_json()"
                )
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "email.parser":
                imported = {alias.name for alias in node.names}
                if "BytesParser" in imported or "*" in imported:
                    violations.append(
                        f"{rel}:{node.lineno} imports BytesParser from email.parser; "
                        "use toolbox_core.uploads.parse_multipart_or_json() instead"
                    )
            elif (
                isinstance(node, ast.Attribute)
                and node.attr == "BytesParser"
            ):
                violations.append(
                    f"{rel}:{node.lineno} references email.parser.BytesParser; "
                    "use toolbox_core.uploads.parse_multipart_or_json() instead"
                )
            elif (
                in_routes
                and isinstance(node, ast.Await)
                and isinstance(node.value, ast.Call)
                and _is_unbounded_read_call(node.value)
            ):
                attr = node.value.func.attr if isinstance(node.value.func, ast.Attribute) else "read"
                if attr == "body":
                    violations.append(
                        f"{rel}:{node.lineno} calls unbounded 'await *.body()' in routes; "
                        "use toolbox_core.uploads.read_request_body_capped() or parse_multipart_or_json()"
                    )
                else:
                    violations.append(
                        f"{rel}:{node.lineno} calls unbounded 'await *.read()' without a chunk-size limit; "
                        "use toolbox_core.uploads.read_upload_capped() or parse_multipart_or_json()"
                    )

    return violations


def _parse_csp_directives(csp_header: str) -> dict[str, str]:
    directives: dict[str, str] = {}
    for part in csp_header.split(";"):
        stripped = part.strip()
        if not stripped:
            continue
        tokens = stripped.split(None, 1)
        directives[tokens[0].lower()] = tokens[1] if len(tokens) > 1 else ""
    return directives


def audit_runtime_security_contract(
    app_dir: Path | str,
    *,
    app: Any = None,
    client: Any = None,
) -> list[str]:
    """Point 19: verify disabled OpenAPI/docs, shell/CSRF CSP wiring, and optional live ASGI CSP + 404 checks."""
    app_root = _resolve_app_root(app_dir)
    py_dir = app_root / "app"
    if not py_dir.is_dir():
        return [f"Missing Python app/ directory in {app_root}"]

    violations: list[str] = []
    fastapi_calls = 0
    has_shell_routes = False
    has_csrf_middleware = False

    for _, rel, text, tree in _iter_parsed_py_files(py_dir, app_root):
        if tree is None:
            if "register_shell_routes(" in text:
                has_shell_routes = True
            if "install_origin_csrf_middleware(" in text:
                has_csrf_middleware = True
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            callee = _call_helper_name(node)
            if callee == "register_shell_routes":
                has_shell_routes = True
            elif callee == "install_origin_csrf_middleware":
                has_csrf_middleware = True
            elif callee == "FastAPI":
                fastapi_calls += 1
                kw_map = {kw.arg: kw.value for kw in node.keywords if kw.arg is not None}
                bad_kws: list[str] = []
                for req_kw in ("openapi_url", "docs_url", "redoc_url"):
                    val = kw_map.get(req_kw)
                    if not (isinstance(val, ast.Constant) and val.value is None):
                        bad_kws.append(f"{req_kw}=None")
                if bad_kws:
                    violations.append(
                        f"{rel}:{node.lineno} FastAPI(...) must disable OpenAPI/docs via {', '.join(bad_kws)}"
                    )

    if fastapi_calls == 0:
        violations.append("No FastAPI(...) constructor found in app/**/*.py")
    if not has_shell_routes:
        violations.append(
            "Backend app/**/*.py missing register_shell_routes(...) wiring "
            "(required for Content-Security-Policy with SHA-256 importmap hash)"
        )
    if not has_csrf_middleware:
        violations.append(
            "Backend app/**/*.py missing install_origin_csrf_middleware(...) wiring "
            "(required for fallback CSP and origin/CSRF headers)"
        )

    if app is not None:
        for attr in ("openapi_url", "docs_url", "redoc_url"):
            if getattr(app, attr, None) is not None:
                violations.append(f"Live FastAPI app must set {attr}=None (got {getattr(app, attr)!r})")

    if client is not None or app is not None:
        owned_client: Any = None
        if client is not None:
            live_client = client
        else:
            from fastapi.testclient import TestClient

            owned_client = TestClient(app)
            live_client = owned_client.__enter__()

        try:
            home = live_client.get("/")
            if home.status_code != 200:
                violations.append(f"Live GET / returned HTTP {home.status_code}; expected 200")
            else:
                csp = str(home.headers.get("content-security-policy") or "").strip()
                if not csp:
                    violations.append("Live GET / response missing Content-Security-Policy header")
                else:
                    directives = _parse_csp_directives(csp)
                    script_src = directives.get("script-src", "")
                    if not script_src:
                        violations.append("Live GET / Content-Security-Policy missing script-src directive")
                    else:
                        if "'unsafe-inline'" in script_src:
                            violations.append(
                                "Live GET / Content-Security-Policy must not allow 'unsafe-inline' in script-src"
                            )
                        if "'unsafe-eval'" in script_src:
                            violations.append(
                                "Live GET / Content-Security-Policy must not allow 'unsafe-eval' in script-src"
                            )
                        if not _CSP_SHA256_RE.search(script_src):
                            violations.append(
                                "Live GET / Content-Security-Policy script-src missing 'sha256-...' importmap hash"
                            )
                        else:
                            expected_hash = extract_importmap_sha256(home.text)
                            if expected_hash and expected_hash not in script_src:
                                violations.append(
                                    f"Live GET / Content-Security-Policy script-src missing exact importmap hash {expected_hash}"
                                )

            for doc_path in ("/openapi.json", "/docs", "/redoc"):
                resp = live_client.get(doc_path)
                if resp.status_code != 404:
                    violations.append(
                        f"Live GET {doc_path} returned HTTP {resp.status_code}; expected 404"
                    )
        finally:
            if owned_client is not None:
                owned_client.__exit__(None, None, None)

    return violations


_ALLOWED_CONFIG_ROUTES: frozenset[str] = frozenset({"/api/public-config", "/api/admin/config"})
_INTERNAL_MODEL_CODENAME_RE = re.compile(
    r"\b(?:(?:gemini[- ]?4[- ]?)?neon|(?:gemini[- ]?)?helium)\b",
    re.IGNORECASE,
)
_USER_FACING_HTML_ATTRS: frozenset[str] = frozenset(
    {"placeholder", "title", "aria-label", "alt", "label", "data-label"}
)
_JS_STRING_LITERAL_RE = re.compile(
    r"""(?P<import_from>\b(?:import|export)\b[^\n;]*?\bfrom\s*)?"""
    r"""(?:(?P<dq>"(?:\\.|[^"\\\n])*")|(?P<sq>'(?:\\.|[^'\\\n])*')|(?P<tpl>`(?:\\.|[^`\\])*`))"""
)
_JS_TPL_EXPR_RE = re.compile(r"\$\{[^}]*\}")
_MODEL_TABLE_NAMES: frozenset[str] = frozenset({"ADMIN_MODELS", "MEMBER_MODELS"})


class _HtmlCodenameParser(HTMLParser):
    def __init__(self, filename: str) -> None:
        super().__init__(convert_charrefs=True)
        self.filename = filename
        self.violations: list[str] = []
        self._in_ignored_tag = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        if tag_l in {"script", "style"}:
            self._in_ignored_tag += 1
            return
        line, _ = self.getpos()
        for attr_name, attr_val in attrs:
            if not attr_val:
                continue
            if attr_name.lower() in _USER_FACING_HTML_ATTRS:
                m = _INTERNAL_MODEL_CODENAME_RE.search(attr_val)
                if m:
                    self.violations.append(
                        f"{self.filename}:{line} leaked internal model codename {m.group(0)!r} "
                        f"in <{tag_l} {attr_name}=...>"
                    )

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style"} and self._in_ignored_tag > 0:
            self._in_ignored_tag -= 1

    def handle_data(self, data: str) -> None:
        if self._in_ignored_tag > 0 or not data.strip():
            return
        m = _INTERNAL_MODEL_CODENAME_RE.search(data)
        if m:
            line, _ = self.getpos()
            self.violations.append(
                f"{self.filename}:{line} leaked internal model codename {m.group(0)!r} in HTML text"
            )


def _walk_json_strings(obj: Any, path: str = "") -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if isinstance(obj, str):
        out.append((path or "$", obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(_walk_json_strings(v, f"{path}.{k}" if path else str(k)))
    elif isinstance(obj, list):
        for idx, v in enumerate(obj):
            out.extend(_walk_json_strings(v, f"{path}[{idx}]"))
    return out


def _audit_model_label_table(
    rel: str,
    target_name: str,
    value_node: ast.AST | None,
    violations: list[str],
) -> None:
    if not isinstance(value_node, (ast.Tuple, ast.List)):
        return
    for elt in value_node.elts:
        if isinstance(elt, (ast.Tuple, ast.List)) and len(elt.elts) >= 2:
            label_node = elt.elts[1]
            if isinstance(label_node, ast.Constant) and isinstance(label_node.value, str):
                m = _INTERNAL_MODEL_CODENAME_RE.search(label_node.value)
                if m:
                    violations.append(
                        f"{rel}:{label_node.lineno} {target_name} display label "
                        f"{label_node.value!r} leaks internal model codename {m.group(0)!r}"
                    )
        elif isinstance(elt, ast.Dict):
            for k_node, v_node in zip(elt.keys, elt.values, strict=False):
                if (
                    isinstance(k_node, ast.Constant)
                    and str(k_node.value or "").lower() in {"label", "name", "title", "description"}
                    and isinstance(v_node, ast.Constant)
                    and isinstance(v_node.value, str)
                ):
                    m = _INTERNAL_MODEL_CODENAME_RE.search(v_node.value)
                    if m:
                        violations.append(
                            f"{rel}:{v_node.lineno} {target_name} display label "
                            f"{v_node.value!r} leaks internal model codename {m.group(0)!r}"
                        )


def audit_settings_and_copy_contract(
    app_dir: Path | str,
    *,
    static_dir: Path | None = None,
) -> list[str]:
    """Point 20: enforce unified settings wiring, zero ``*/config`` routes, and zero leaked codenames."""
    app_root = _resolve_app_root(app_dir)
    resolved_static = static_dir if static_dir is not None else _resolve_static_dir(app_dir)
    py_dir = app_root / "app"
    if not py_dir.is_dir():
        return [f"Missing Python app/ directory in {app_root}"]

    violations: list[str] = []
    has_register_settings = False

    # 1 & 2c & 3a: Inspect app/**/*.py
    for _, rel, text, tree in _iter_parsed_py_files(py_dir, app_root):
        if tree is None:
            if "register_settings_routes(" in text:
                has_register_settings = True
            continue

        const_str, const_seq = _collect_module_str_constants(tree)
        router_prefixes: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                if _call_helper_name(node.value) == "APIRouter":
                    pref = ""
                    for kw in node.value.keywords:
                        if kw.arg == "prefix":
                            val = _eval_ast_str(kw.value, const_str)
                            if val:
                                pref = val.rstrip("/")
                    if pref:
                        for target in node.targets:
                            if isinstance(target, ast.Name):
                                router_prefixes[target.id] = pref

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                callee = _call_helper_name(node)
                if callee == "register_settings_routes":
                    has_register_settings = True
                elif callee == "register_auth_routes":
                    for kw in node.keywords:
                        if kw.arg == "public_config_aliases":
                            for alias in _eval_ast_str_seq(kw.value, const_str, const_seq):
                                norm_alias = alias.strip().rstrip("/") or "/"
                                if (
                                    norm_alias == "/config" or norm_alias.endswith("/config")
                                ) and norm_alias not in _ALLOWED_CONFIG_ROUTES:
                                    violations.append(
                                        f"{rel}:{node.lineno} forbidden '*/config' route alias "
                                        f"{norm_alias!r}; use '/api/public-config' or '/api/suite/settings'"
                                    )
                elif isinstance(node.func, ast.Attribute) and node.func.attr == "add_api_route":
                    raw_path = _eval_ast_str(node.args[0], const_str) if node.args else None
                    if raw_path is None:
                        for kw in node.keywords:
                            if kw.arg == "path":
                                raw_path = _eval_ast_str(kw.value, const_str)
                    if raw_path:
                        norm_p = raw_path.strip().rstrip("/") or "/"
                        if (
                            norm_p == "/config" or norm_p.endswith("/config")
                        ) and norm_p not in _ALLOWED_CONFIG_ROUTES:
                            violations.append(
                                f"{rel}:{node.lineno} forbidden '*/config' API route {norm_p!r}; "
                                "use '/api/suite/settings' or '/api/suite/app-settings'"
                            )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if not (
                        isinstance(dec, ast.Call)
                        and isinstance(dec.func, ast.Attribute)
                        and dec.func.attr in {"get", "post", "put", "patch", "delete", "api_route"}
                    ):
                        continue
                    raw_path = _eval_ast_str(dec.args[0], const_str) if dec.args else None
                    if raw_path is None:
                        for kw in dec.keywords:
                            if kw.arg == "path":
                                raw_path = _eval_ast_str(kw.value, const_str)
                    if raw_path is None:
                        continue
                    router_var = dec.func.value.id if isinstance(dec.func.value, ast.Name) else ""
                    pref = router_prefixes.get(router_var, "")
                    full_path = (
                        f"{pref}{raw_path}"
                        if (pref and raw_path.startswith("/"))
                        else (f"{pref}/{raw_path}" if pref else raw_path)
                    )
                    norm_path = full_path.strip().rstrip("/") or "/"
                    if (
                        norm_path == "/config" or norm_path.endswith("/config")
                    ) and norm_path not in _ALLOWED_CONFIG_ROUTES:
                        violations.append(
                            f"{rel}:{dec.lineno} forbidden '*/config' API route {norm_path!r}; "
                            "use '/api/suite/settings' or '/api/suite/app-settings'"
                        )
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in _MODEL_TABLE_NAMES:
                        _audit_model_label_table(rel, target.id, node.value, violations)
            elif isinstance(node, ast.AnnAssign):
                if isinstance(node.target, ast.Name) and node.target.id in _MODEL_TABLE_NAMES:
                    _audit_model_label_table(rel, node.target.id, node.value, violations)

    if not has_register_settings:
        violations.append(
            "Backend app/**/*.py missing register_settings_routes(...) wiring"
        )

    # 2a, 2b & 3b: Inspect static HTML, manifest.json, and JS
    has_settings_ui = False
    if resolved_static.is_dir():
        for html_file in _iter_static_files(resolved_static, "*.html"):
            label = _rel_label(html_file, resolved_static)
            cleaned_html = _strip_html_comments_preserving_lines(
                html_file.read_text(encoding="utf-8", errors="replace")
            )
            if "<tb-settings-modal" in cleaned_html:
                has_settings_ui = True
            parser = _HtmlCodenameParser(label)
            parser.feed(cleaned_html)
            violations.extend(parser.violations)

        manifest_file = resolved_static / "manifest.json"
        if manifest_file.is_file():
            try:
                manifest_doc = json.loads(manifest_file.read_text(encoding="utf-8"))
                for key_path, str_val in _walk_json_strings(manifest_doc):
                    m = _INTERNAL_MODEL_CODENAME_RE.search(str_val)
                    if m:
                        violations.append(
                            f"manifest.json ({key_path}) leaks internal model codename {m.group(0)!r}"
                        )
            except (OSError, ValueError):
                pass

        for js_file in _iter_static_files(resolved_static, "*.js"):
            label = _rel_label(js_file, resolved_static)
            cleaned_js = _strip_js_comments_preserving_lines(
                js_file.read_text(encoding="utf-8", errors="replace")
            )
            if "initSettingsModal(" in cleaned_js:
                has_settings_ui = True
            for sm in _JS_STRING_LITERAL_RE.finditer(cleaned_js):
                if sm.group("import_from"):
                    continue
                raw_lit = sm.group("dq") or sm.group("sq") or sm.group("tpl") or ""
                if len(raw_lit) < 2:
                    continue
                inner = raw_lit[1:-1]
                if sm.group("tpl"):
                    inner = _JS_TPL_EXPR_RE.sub(" ", inner)
                cm = _INTERNAL_MODEL_CODENAME_RE.search(inner)
                if cm:
                    line_no = cleaned_js.count("\n", 0, sm.start()) + 1
                    violations.append(
                        f"{label}:{line_no} JS UI string leaks internal model codename {cm.group(0)!r}"
                    )

    if not has_settings_ui:
        violations.append(
            "Static UI missing unified settings modal wiring "
            "(<tb-settings-modal in static HTML or initSettingsModal( in static JS)"
        )

    return violations


def assert_toolbox_app_contract(
    app_dir: Path | str,
    *,
    app_key: str,
    strict_ui_chassis: bool = False,
    require_advisor: bool = True,
    require_pwa: bool = True,
    require_feedback: bool = True,
    allow_manual_v: bool = True,
    check_js_syntax: bool = True,
    check_api_routes: bool = True,
    strict_auth_csrf: bool = False,
    strict_sqlite_chassis: bool = False,
    strict_advisor_chassis: bool = False,
    strict_multipart_uploads: bool = False,
    strict_runtime_security: bool = False,
    strict_settings_contract: bool = True,
    app: Any = None,
    client: Any = None,
    ignored_ids: Iterable[str] = (),
    ignored_api_routes: Iterable[str] = (),
    check_dollar_helper: bool = True,
    strict_readonly_copy: bool = False,
) -> None:
    """Assert the full 20-point Personal Toolbox application contract."""
    app_root = _resolve_app_root(app_dir)
    static_dir = _resolve_static_dir(app_dir)
    if not static_dir.is_dir():
        raise AssertionError(
            f"[{app_key}] Static directory not found for app_dir={app_dir!r}: {static_dir}"
        )

    violations: list[str] = []

    # 1. Autofill suppression (static HTML + dynamic JS)
    html_violations, index_ids = audit_static_html_autofill(static_dir)
    violations.extend(html_violations)
    violations.extend(audit_js_autofill(static_dir, strict_readonly_copy=strict_readonly_copy))

    # 2. Zero native popups (alert/confirm/prompt)
    violations.extend(audit_no_native_popups(static_dir))

    # 3. Zero manual theme toggles / data-theme / localStorage theme keys
    violations.extend(audit_no_manual_theme_toggles(static_dir))

    # 4. Zero raw close/arrow/sparkle/emoji chrome glyphs
    violations.extend(audit_chrome_glyphs(static_dir))

    # 5. Dark-mode Google Sign-In iframe styling + live switch
    violations.extend(audit_dark_mode_google_signin(static_dir))

    # 6. HTML/JS DOM ID parity
    violations.extend(
        audit_dom_id_parity(
            static_dir,
            index_ids=index_ids,
            ignored_ids=ignored_ids,
            check_dollar_helper=check_dollar_helper,
        )
    )

    # 7. iOS Safari anti-zoom guard (when strict_ui_chassis=True)
    if strict_ui_chassis:
        violations.extend(audit_ios_antizoom_css(static_dir))

    # 8. Cache-bust ?v= consistency (or zero manual ?v= when allow_manual_v=False)
    violations.extend(audit_cache_bust_versions(static_dir, allow_manual_v=allow_manual_v))

    # 9. Shared /_toolbox/ui/v/ chassis + @layer adoption (when strict_ui_chassis=True)
    if strict_ui_chassis:
        violations.extend(audit_shared_ui_chassis(app_root))

    # 10. PWA sw.js Wake-Portal 530/opaqueredirect + manifest.json (when require_pwa=True)
    if require_pwa:
        violations.extend(audit_pwa_contract(app_root))

    # 11. toolbox-feedback wiring + proposal title check (when require_feedback or require_advisor)
    if require_feedback or require_advisor:
        violations.extend(
            audit_feedback_and_proposals(
                app_root,
                require_feedback=require_feedback,
                require_advisor=require_advisor,
            )
        )

    # 12. Public-repo hygiene (zero personal emails/domains/secrets/IDs in tracked files)
    violations.extend(audit_public_repo_hygiene(app_root))

    # 13. Valid JS syntax (node --check) + shared toolbox-ui JS API usage
    if check_js_syntax:
        violations.extend(audit_js_syntax(static_dir))
    violations.extend(audit_toolbox_ui_js_usage(static_dir))

    # 14. Static JS/HTML /api/... references match backend app/**/*.py route declarations
    if check_api_routes:
        violations.extend(audit_js_api_routes(app_root, ignored_routes=ignored_api_routes))

    # 15. Auth & CSRF consolidation (install_origin_csrf_middleware + register_auth_routes, zero hacks)
    if strict_auth_csrf:
        violations.extend(audit_auth_and_csrf_contract(app_root))

    # 16. SQLite chassis & migration hygiene (no raw sqlite3.connect, no PRAGMA journal_mode/table_info)
    if strict_sqlite_chassis:
        violations.extend(audit_sqlite_chassis_contract(app_root))

    # 17. Advisor chassis consolidation (register_advisor_routes + createAdvisorController)
    if strict_advisor_chassis:
        violations.extend(audit_advisor_chassis_contract(app_root, static_dir=static_dir))

    # 18. Streaming byte-capped multipart upload hygiene (no raw BytesParser or unbounded body/read)
    if strict_multipart_uploads:
        violations.extend(audit_multipart_uploads_contract(app_root))

    # 19. Runtime security (disabled OpenAPI/docs, CSP wiring, optional live ASGI CSP + 404 check)
    if strict_runtime_security:
        violations.extend(audit_runtime_security_contract(app_root, app=app, client=client))

    # 20. Unified settings wiring, zero */config routes, and zero leaked internal model codenames
    if strict_settings_contract:
        violations.extend(audit_settings_and_copy_contract(app_root, static_dir=static_dir))

    assert not violations, (
        f"[{app_key}] Personal Toolbox contract violations ({len(violations)}):\n- "
        + "\n- ".join(violations)
    )


_DB_UPDATER_SKIP_PARAMS: frozenset[str] = frozenset(
    {
        "self",
        "cls",
        "user_id",
        "conn",
        "today_date",
        "now",
        "updates",
        "data",
        "payload",
    }
)
_DB_UPDATER_SET_NAMES: frozenset[str] = frozenset(
    {"allowed", "allowed_fields", "updatable_fields", "allowed_columns", "allowed_keys"}
)


def _extract_string_collection_from_ast(node: ast.AST | None) -> frozenset[str] | None:
    if node is None:
        return None
    if isinstance(node, (ast.Set, ast.List, ast.Tuple)):
        items: list[str] = []
        for elt in node.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str) and elt.value.strip():
                items.append(elt.value.strip())
            else:
                return None
        return frozenset(items) if items else None
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"frozenset", "set", "tuple", "list"}
        and len(node.args) == 1
    ):
        return _extract_string_collection_from_ast(node.args[0])
    return None


def _extract_db_updater_fields(db_updater: Any) -> frozenset[str]:
    """Infer updatable field names from a Pydantic model or DB updater function/method."""
    if isinstance(db_updater, type) and hasattr(db_updater, "model_fields"):
        model_fields = getattr(db_updater, "model_fields", None)
        if isinstance(model_fields, dict):
            return frozenset(str(k) for k in model_fields.keys())

    if not callable(db_updater):
        return frozenset()

    # 1. Inspect AST for local `allowed = {...}` / `allowed_fields = {...}` whitelist literals
    try:
        src = textwrap.dedent(inspect.getsource(db_updater))
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in _DB_UPDATER_SET_NAMES:
                        extracted = _extract_string_collection_from_ast(node.value)
                        if extracted:
                            return extracted
            elif isinstance(node, ast.AnnAssign):
                if isinstance(node.target, ast.Name) and node.target.id in _DB_UPDATER_SET_NAMES:
                    extracted = _extract_string_collection_from_ast(node.value)
                    if extracted:
                        return extracted
    except (OSError, TypeError, SyntaxError):
        pass

    # 2. Fallback to explicit keyword / named data parameters on the callable signature
    try:
        sig = inspect.signature(db_updater)
    except (TypeError, ValueError):
        return frozenset()

    params: list[str] = []
    for name, param in sig.parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        if name in _DB_UPDATER_SKIP_PARAMS:
            continue
        if param.kind == inspect.Parameter.KEYWORD_ONLY or param.default is not inspect.Parameter.empty:
            params.append(name)
    return frozenset(params)


def _extract_action_prompt_block(
    prompt_text: str,
    action: str,
    *,
    marker: str | None = None,
) -> str | None:
    """Extract the prompt section documenting ``action`` (preventing cross-action false passes)."""
    text = str(prompt_text or "")
    if not text.strip():
        return None
    if marker:
        idx = text.find(marker)
        if idx < 0:
            return None
        text = text[idx:]

    lines = text.splitlines()
    bullet_re = re.compile(
        rf"^(?P<indent>[ \t]*)(?:[-*+]|\d+\.|#{{1,6}})\s+.*`{re.escape(action)}`",
    )
    next_item_re = re.compile(r"^(?P<indent>[ \t]*)(?:[-*+]|\d+\.|#{1,6})\s+")

    for idx, line in enumerate(lines):
        m = bullet_re.match(line)
        if not m:
            continue
        base_indent = len(m.group("indent").expandtabs(2))
        block = [line]
        for nxt in lines[idx + 1 :]:
            if not nxt.strip():
                break
            nxt_m = next_item_re.match(nxt)
            if nxt_m and len(nxt_m.group("indent").expandtabs(2)) <= base_indent:
                break
            block.append(nxt)
        return "\n".join(block)

    # Fallback: if the caller passed a pre-sliced snippet referencing the action, check it directly.
    if re.search(rf"`{re.escape(action)}`|\b{re.escape(action)}\b", text):
        return text
    return None


def audit_proposal_field_contract(
    registry: Any,
    action: str,
    *,
    db_fields: Iterable[str] | None = None,
    db_updater: Any = None,
    executor_fields: Iterable[str] | None = None,
    prompt_text: str | None = None,
    prompt_section_marker: str | None = None,
    ignored_db_fields: Iterable[str] = (),
    ignored_prompt_fields: Iterable[str] = (),
    extra_proposal_fields: Iterable[str] | None = None,
    require_declared: bool = True,
) -> list[str]:
    """Audit parity between a proposal's declared ``allowed_fields``, DB updater, executor, and prompt docs.

    Prevents silent field-drop drift (e.g., DB updater supports ``title``/``hypothesis``, while
    the proposal executor whitelist or LLM prompt omits them).
    """
    violations: list[str] = []
    clean_action = str(action or "").strip()
    handler = registry.get(clean_action) if hasattr(registry, "get") else None
    if handler is None:
        return [f"Proposal action {clean_action!r} is not registered in ProposalRegistry."]

    eff_fn = getattr(handler, "effective_allowed_fields", None)
    declared: frozenset[str] | None = (
        eff_fn() if callable(eff_fn) else getattr(handler, "allowed_fields", None)
    )
    if declared is None:
        if require_declared:
            violations.append(
                f"Proposal action {clean_action!r} has no declared allowed_fields or schema properties."
            )
        return violations

    # 1. DB updater fields parity
    resolved_db: set[str] | None = None
    if db_fields is not None:
        resolved_db = {str(f).strip() for f in db_fields if str(f).strip()}
    elif db_updater is not None:
        inferred = _extract_db_updater_fields(db_updater)
        if not inferred:
            violations.append(
                f"Could not infer updatable fields from db_updater for {clean_action!r}; "
                "pass db_fields=... explicitly."
            )
        else:
            resolved_db = set(inferred)

    if resolved_db is not None:
        ignored_db = {str(f).strip() for f in ignored_db_fields if str(f).strip()}
        expected_db = resolved_db - ignored_db
        missing_db = sorted(expected_db - declared)
        if missing_db:
            violations.append(
                f"Proposal action {clean_action!r} allowed_fields is missing DB updater field(s): "
                f"{', '.join(missing_db)} (add them to allowed_fields or list in ignored_db_fields)."
            )
        if extra_proposal_fields is not None:
            allowed_extras = {str(f).strip() for f in extra_proposal_fields if str(f).strip()}
            unknown_declared = sorted(declared - resolved_db - allowed_extras)
            if unknown_declared:
                violations.append(
                    f"Proposal action {clean_action!r} allowed_fields includes unrecognized field(s) "
                    f"absent from DB updater/extra_proposal_fields: {', '.join(unknown_declared)}."
                )

    # 2. Executor whitelist parity
    if executor_fields is not None:
        exec_set = {str(f).strip() for f in executor_fields if str(f).strip()}
        dropped = sorted(declared - exec_set)
        if dropped:
            violations.append(
                f"Proposal action {clean_action!r} executor drops declared allowed_fields: "
                f"{', '.join(dropped)}."
            )
        undeclared = sorted(exec_set - declared)
        if undeclared:
            violations.append(
                f"Proposal action {clean_action!r} executor accepts undeclared field(s): "
                f"{', '.join(undeclared)}."
            )

    # 3. Prompt documentation parity (scoped strictly to this action's prompt block)
    if prompt_text is not None:
        block = _extract_action_prompt_block(
            prompt_text,
            clean_action,
            marker=prompt_section_marker,
        )
        if block is None:
            violations.append(
                f"Proposal action {clean_action!r} is not documented in prompt_text."
            )
        else:
            ignored_prompt = {str(f).strip() for f in ignored_prompt_fields if str(f).strip()}
            missing_prompt = sorted(
                f
                for f in (declared - ignored_prompt)
                if not re.search(rf"(?<![A-Za-z0-9_]){re.escape(f)}(?![A-Za-z0-9_])", block)
            )
            if missing_prompt:
                violations.append(
                    f"Proposal action {clean_action!r} prompt documentation is missing allowed field(s): "
                    f"{', '.join(missing_prompt)}."
                )

    return violations


def assert_proposal_field_contract(
    registry: Any,
    action: str,
    *,
    db_fields: Iterable[str] | None = None,
    db_updater: Any = None,
    executor_fields: Iterable[str] | None = None,
    prompt_text: str | None = None,
    prompt_section_marker: str | None = None,
    ignored_db_fields: Iterable[str] = (),
    ignored_prompt_fields: Iterable[str] = (),
    extra_proposal_fields: Iterable[str] | None = None,
    require_declared: bool = True,
) -> None:
    """Assert zero field drift across ProposalRegistry, DB updater, executor, and prompt docs."""
    violations = audit_proposal_field_contract(
        registry,
        action,
        db_fields=db_fields,
        db_updater=db_updater,
        executor_fields=executor_fields,
        prompt_text=prompt_text,
        prompt_section_marker=prompt_section_marker,
        ignored_db_fields=ignored_db_fields,
        ignored_prompt_fields=ignored_prompt_fields,
        extra_proposal_fields=extra_proposal_fields,
        require_declared=require_declared,
    )
    assert not violations, (
        f"Proposal field contract violations for {action!r} ({len(violations)}):\n- "
        + "\n- ".join(violations)
    )
