"""Reusable UX, autofill-suppression, dark-mode Google Sign-In, and DOM hygiene test helpers."""

from __future__ import annotations

import html
import re
from collections.abc import Iterable
from html.parser import HTMLParser
from pathlib import Path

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
    r"\b(?:disableAutofill|applyNoAutofill|suppressAutofill)\s*\("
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
    r"|(?P<line>//[^\n]*)"
    r"|(?P<block>/\*[\s\S]*?\*/)"
)
_RAW_CLOSE_GLYPHS: frozenset[str] = frozenset({"\u00d7", "\u2715"})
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


class _AutofillAuditParser(HTMLParser):
    def __init__(self, filename: str) -> None:
        super().__init__()
        self.filename = filename
        self.in_auth_form = 0
        self.violations: list[str] = []
        self.ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if a.get("id"):
            self.ids.add(a["id"])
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


def _strip_js_comments(source: str) -> str:
    without_block = _JS_BLOCK_COMMENT_RE.sub("", source)
    return _JS_LINE_COMMENT_RE.sub("", without_block)


def _strip_js_comments_preserving_lines(source: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        if match.group("line") is not None:
            return ""
        block = match.group("block")
        if block is not None:
            return "\n" * block.count("\n")
        return match.group(0)

    return _JS_COMMENT_LEXER_RE.sub(_replace, source)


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


def audit_static_html_autofill(static_dir: Path) -> tuple[list[str], set[str]]:
    """Audit all ``*.html`` files in ``static_dir`` for autofill hygiene and collect DOM IDs."""
    violations: list[str] = []
    html_ids: set[str] = set()
    for html_file in sorted(static_dir.glob("*.html")):
        parser = _AutofillAuditParser(html_file.name)
        parser.feed(html_file.read_text(encoding="utf-8"))
        violations.extend(parser.violations)
        html_ids.update(parser.ids)
    return violations, html_ids


def audit_js_autofill(
    static_dir: Path,
    *,
    strict_readonly_copy: bool = False,
) -> list[str]:
    """Audit JS-created ``<input>``/``<textarea>`` elements for autofill-suppression attrs."""
    violations: list[str] = []
    js_files = sorted(static_dir.glob("*.js"))
    combined_js = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in js_files)
    helper_sets_all_attrs = all(k in combined_js for k in REQUIRED_INPUT_ATTRS)

    for js_file in js_files:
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
                f"{js_file.name}:{line_no} dynamically created <{tag}> "
                "missing autofill-suppression attributes"
            )

        # 2. Inspect inline <input ...> / <textarea ...> HTML strings in JS templates
        for match in _JS_INLINE_TAG_RE.finditer(text):
            tag = match.group(1).lower()
            raw_tag = match.group(0)
            parser = _AutofillAuditParser(f"{js_file.name} (inline)")
            parser.feed(raw_tag)
            if parser.violations:
                line_no = text.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{js_file.name}:{line_no} inline <{tag}> template "
                    "missing autofill-suppression attributes"
                )

    return violations


def audit_dark_mode_google_signin(static_dir: Path) -> list[str]:
    """Audit dark-mode Google Sign-In iframe CSS and ``filled_black``/``outline`` live switch."""
    violations: list[str] = []
    css_text = "\n".join(
        p.read_text(encoding="utf-8", errors="replace") for p in sorted(static_dir.glob("*.css"))
    )
    js_text = "\n".join(
        p.read_text(encoding="utf-8", errors="replace") for p in sorted(static_dir.glob("*.js"))
    )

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
    """Audit static JS files for forbidden native ``alert(``, ``confirm(``, or ``prompt(`` calls."""
    violations: list[str] = []
    for js_file in sorted(static_dir.glob("*.js")):
        raw = js_file.read_text(encoding="utf-8", errors="replace")
        stripped = _strip_js_comments(raw)
        for match in _NATIVE_POPUP_RE.finditer(stripped):
            line_no = stripped.count("\n", 0, match.start()) + 1
            violations.append(
                f"{js_file.name}:{line_no} uses forbidden native popup {match.group(0)!r}"
            )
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
        for html_file in sorted(static_dir.glob("*.html")):
            parser = _AutofillAuditParser(html_file.name)
            parser.feed(html_file.read_text(encoding="utf-8"))
            known_ids.update(parser.ids)
    else:
        known_ids = set(index_ids)

    ignored = set(ignored_ids)
    referenced: set[str] = set()
    for js_file in sorted(static_dir.glob("*.js")):
        text = _strip_js_comments(js_file.read_text(encoding="utf-8", errors="replace"))
        referenced.update(_GET_ELEMENT_BY_ID_RE.findall(text))
        if check_dollar_helper and _DOLLAR_ID_HELPER_DEF_RE.search(text):
            referenced.update(_DOLLAR_CALL_RE.findall(text))

    missing = sorted(referenced - known_ids - ignored)
    if missing:
        return [f"DOM IDs referenced in JS but missing from static HTML: {missing}"]
    return []


def audit_close_button_glyphs(static_dir: Path) -> list[str]:
    """Audit static ``*.html`` and ``*.js`` files for raw close/dismiss button glyphs.

    Flags ``<button>`` elements and JS ``.textContent`` / ``.innerText`` / ``.innerHTML``
    assignments or DOM-builder object literals whose sole trimmed label is a raw close glyph
    (``×``, ``✕``, ``&times;``, ``&#215;``, ``&#10005;``, ``\\u00d7``, ``\\u2715``).
    Non-close multiplication expressions and prose (e.g. ``2 × 3``, ``1.5×``, ``2×``,
    ``×3``) are ignored.
    """
    static_path = Path(static_dir)
    violations: list[str] = []

    for html_file in sorted(static_path.glob("*.html")):
        parser = _CloseButtonGlyphParser(html_file.name)
        parser.feed(html_file.read_text(encoding="utf-8"))
        violations.extend(parser.violations)

    for js_file in sorted(static_path.glob("*.js")):
        raw = js_file.read_text(encoding="utf-8", errors="replace")
        stripped = _strip_js_comments_preserving_lines(raw)

        for match in _JS_INLINE_BUTTON_RE.finditer(stripped):
            label = _normalize_close_label(match.group(1), decode_js=True, strip_tags=True)
            if label in _RAW_CLOSE_GLYPHS:
                line_no = stripped.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{js_file.name}:{line_no} inline <button> uses raw close glyph {label!r}; "
                    "use inline SVG instead"
                )

        for match in _JS_TEXT_ASSIGN_RE.finditer(stripped):
            label = _normalize_close_label(match.group(2), decode_js=True)
            if label in _RAW_CLOSE_GLYPHS:
                line_no = stripped.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{js_file.name}:{line_no} assigns raw close glyph {label!r}; "
                    "use inline SVG instead"
                )

        for match in _JS_TEXT_PROP_RE.finditer(stripped):
            label = _normalize_close_label(match.group(2), decode_js=True)
            if label in _RAW_CLOSE_GLYPHS:
                line_no = stripped.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{js_file.name}:{line_no} defines raw close glyph {label!r}; "
                    "use inline SVG instead"
                )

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
