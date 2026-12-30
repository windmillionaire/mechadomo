"""Localhost one-shot browser secret vault for AI-assisted Mechadomo installs.

Binds strictly to ``127.0.0.1`` on an ephemeral or caller-requested port with a
256-bit single-use URL token, per-session CSRF token, strict loopback Host/Origin
validation (including safe SSH remapped port forwarding), ``no-store`` headers,
and immediate shutdown after one validated submission. Submitted credentials live
strictly in RAM during validation and are fanned out directly to selected apps'
``.env`` files (chmod 600) without ever being printed to stdout/stderr or written
to chat-visible files.
"""

from __future__ import annotations

import argparse
import hmac
import html
import json
import os
import platform
import re
import secrets
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests

from suite.catalog import (
    Catalog,
    catalog_optional_secret_apps,
    discover_configured_apps,
    load_catalog,
)
from suite.envfile import parse_env_file, upsert_env_file

MAX_FORM_BODY_BYTES = 64 * 1024
DEFAULT_VAULT_TIMEOUT_SECONDS = 15 * 60
MAX_DETACHED_VAULT_TTL_SECONDS = 15 * 60
GOOGLE_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9._-]+\.apps\.googleusercontent\.com$")
SENTRY_DSN_RE = re.compile(r"^https://[^@\s]+@[^/\s]+/\d+$")
_LOOPBACK_HOST_RE = re.compile(r"^(127\.0\.0\.1|localhost):([1-9]\d{0,4})$")
_NO_AUTOFILL_ATTRS = (
    'autocomplete="off" data-1p-ignore="true" data-lpignore="true" '
    'data-bwignore="true" data-form-type="other"'
)


class VaultError(RuntimeError):
    """Secret-free error raised when the localhost secret vault fails or expires."""


@dataclass(frozen=True)
class VaultLink:
    label: str
    url: str


@dataclass(frozen=True)
class VaultCopyItem:
    label: str
    value: str


@dataclass(frozen=True)
class VaultField:
    name: str
    label: str
    secret: bool = True
    required: bool = True
    placeholder: str = ""
    help_text: str = ""
    multiline: bool = False
    accept_file: str = ""
    file_label: str = ""


@dataclass(frozen=True)
class VaultSection:
    section_id: str
    title: str
    description: str
    fields: tuple[VaultField, ...]
    links: tuple[VaultLink, ...] = ()
    copy_items: tuple[VaultCopyItem, ...] = ()
    steps: tuple[str, ...] = ()


@dataclass(frozen=True)
class VaultSubmitResult:
    ok: bool
    summary: tuple[str, ...] = ()
    error: str = ""
    field_errors: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _OptionalSecretTemplate:
    section_id: str
    field_name: str
    title_base: str
    default_app_label: str
    description: str
    field_label: str
    placeholder: str = "Optional"
    help_text: str = ""
    links: tuple[VaultLink, ...] = ()


OPTIONAL_SECRET_SPECS: Mapping[str, _OptionalSecretTemplate] = {
    "TIINGO_API_KEY": _OptionalSecretTemplate(
        section_id="tiingo",
        field_name="tiingo_api_key",
        title_base="Tiingo Market Data Token",
        default_app_label="Portfolio Planner",
        description=(
            "Used as the primary quote & 3-year return source in Portfolio Planner. "
            "Leave blank to use the built-in free yfinance fallback."
        ),
        field_label="Tiingo API Token",
        placeholder="Optional",
        help_text="Leave blank to skip Tiingo and use yfinance.",
        links=(VaultLink("Open Tiingo API Token", "https://www.tiingo.com/account/api/token"),),
    ),
    "YOUTUBE_API_KEY": _OptionalSecretTemplate(
        section_id="youtube",
        field_name="youtube_api_key",
        title_base="YouTube Data API v3 Key",
        default_app_label="Language Lab",
        description=(
            "Powers curated YouTube discovery and trailer lookups in enabled YouTube-capable apps "
            "(read-only public search, 10,000 free units/day, no OAuth review needed). "
            "Leave blank to paste YouTube URLs manually."
        ),
        field_label="YouTube Data API v3 Key",
        placeholder="AIza... (optional)",
        help_text="Leave blank to skip automatic YouTube search and paste URLs manually.",
        links=(
            VaultLink(
                "Open Google Cloud API Credentials",
                "https://console.cloud.google.com/apis/credentials",
            ),
        ),
    ),
    "TMDB_API_KEY": _OptionalSecretTemplate(
        section_id="tmdb",
        field_name="tmdb_api_key",
        title_base="TMDB API Key",
        default_app_label="Picks",
        description=(
            "Powers verified movie/TV metadata, posters, and streaming availability in Picks. "
            "Leave blank to rely on built-in fallbacks."
        ),
        field_label="TMDB API Key",
        placeholder="Optional",
        help_text="Leave blank to skip TMDB lookups.",
        links=(
            VaultLink(
                "Open TMDB API Settings",
                "https://www.themoviedb.org/settings/api",
            ),
        ),
    ),
    "GOOGLE_PLACES_API_KEY": _OptionalSecretTemplate(
        section_id="google_places",
        field_name="google_places_api_key",
        title_base="Google Places API (New) Key",
        default_app_label="Radar",
        description=(
            "Powers live place autocomplete, open/closed verification, canonical neighborhood & "
            "address lookup, and Google Maps links in Radar using cost-capped Essentials/Pro field masks. "
            "Leave blank to rely on built-in OpenStreetMap/Nominatim & Gemini fallbacks."
        ),
        field_label="Google Places API Key",
        placeholder="AIza... (optional)",
        help_text="Enable Places API (New) in Google Cloud Console; leave blank to skip.",
        links=(
            VaultLink(
                "Open Google Cloud API Credentials",
                "https://console.cloud.google.com/apis/credentials",
            ),
            VaultLink(
                "Enable Places API (New)",
                "https://console.cloud.google.com/apis/library/places-backend.googleapis.com",
            ),
        ),
    ),
    "PUSH_API_TOKEN": _OptionalSecretTemplate(
        section_id="push",
        field_name="push_api_token",
        title_base="Web Push API Token",
        default_app_label="Health Tracker",
        description=(
            "Shared bearer token for optional Web Push reminders routed through your Cloudflare Worker. "
            "Leave blank to skip Web Push (or generate keys locally via `./setup.sh push-setup`)."
        ),
        field_label="Push API Token",
        placeholder="Optional",
        help_text="Leave blank unless configuring optional Web Push notifications.",
    ),
    "SHARE_API_TOKEN": _OptionalSecretTemplate(
        section_id="share",
        field_name="share_api_token",
        title_base="Public Share API Token",
        default_app_label="Picks & Radar",
        description=(
            "Shared bearer token for optional edge public share cards hosted on `public.<domain>` via "
            "your Cloudflare Worker. Leave blank to skip (or generate locally via `./setup.sh share-setup`)."
        ),
        field_label="Share API Token",
        placeholder="Optional",
        help_text="Leave blank unless configuring optional public share links.",
    ),
}


def is_headless_environment(
    env: Mapping[str, str] | None = None,
    *,
    system: str | None = None,
) -> bool:
    """Return True when running over SSH or on headless Linux without a GUI display."""
    environ = os.environ if env is None else env
    if (
        (environ.get("SSH_CONNECTION") or "").strip()
        or (environ.get("SSH_TTY") or "").strip()
        or (environ.get("SSH_CLIENT") or "").strip()
    ):
        return True
    plat = (platform.system() if system is None else system).strip().lower()
    return plat == "linux" and not (
        (environ.get("DISPLAY") or "").strip() or (environ.get("WAYLAND_DISPLAY") or "").strip()
    )


def is_valid_vault_host(host_header: str, bound_port: int) -> bool:
    """Accept exact bound loopback host or SSH-remapped loopback host (127.0.0.1:<p> / localhost:<p>)."""
    host = (host_header or "").strip().lower()
    if not host:
        return False
    if host in {f"127.0.0.1:{bound_port}", f"localhost:{bound_port}"}:
        return True
    match = _LOOPBACK_HOST_RE.match(host)
    if not match:
        return False
    port = int(match.group(2))
    return 1 <= port <= 65535


def is_valid_vault_origin(origin_header: str, host_header: str, bound_port: int) -> bool:
    """Validate POST Origin strictly against loopback Host.

    - Exact bound loopback hosts accept either an absent Origin (direct non-browser HTTP clients)
      or an Origin strictly matching ``http://<Host>``.
    - Remapped loopback hosts (e.g. ``ssh -L 9000:127.0.0.1:<bound_port>``) are accepted on POST
      ONLY when ``Origin`` is present and strictly equals ``http://<Host>``.
    """
    if not is_valid_vault_host(host_header, bound_port):
        return False
    host = (host_header or "").strip().lower()
    origin = (origin_header or "").strip().lower()
    exact_bound = host in {f"127.0.0.1:{bound_port}", f"localhost:{bound_port}"}
    if not origin:
        return exact_bound
    return origin == f"http://{host}"


def optional_secret_field_name(env_key: str) -> str:
    norm = env_key.strip().upper()
    tmpl = OPTIONAL_SECRET_SPECS.get(norm)
    if tmpl is not None:
        return tmpl.field_name
    return re.sub(r"[^a-z0-9_]+", "_", norm.lower()).strip("_") or "optional_secret"


def build_optional_secret_section(
    env_key: str,
    *,
    app_names: Sequence[str] = (),
) -> VaultSection:
    """Build a VaultSection for an optional secret env key driven by catalog metadata."""
    norm = env_key.strip().upper()
    tmpl = OPTIONAL_SECRET_SPECS.get(norm)
    apps_label = ", ".join(dict.fromkeys(name.strip() for name in app_names if name.strip()))
    if tmpl is not None:
        owner = apps_label or tmpl.default_app_label
        return VaultSection(
            section_id=tmpl.section_id,
            title=f"{tmpl.title_base} (Optional — {owner})",
            description=tmpl.description,
            links=tmpl.links,
            fields=(
                VaultField(
                    name=tmpl.field_name,
                    label=tmpl.field_label,
                    secret=True,
                    required=False,
                    placeholder=tmpl.placeholder,
                    help_text=tmpl.help_text,
                ),
            ),
        )

    owner_suffix = f" — {apps_label}" if apps_label else ""
    owner_desc = apps_label or "selected app(s)"
    field_name = optional_secret_field_name(norm)
    return VaultSection(
        section_id=f"opt_{field_name}",
        title=f"{norm} (Optional{owner_suffix})",
        description=f"Optional credential ({norm}) used by {owner_desc}. Leave blank to skip.",
        fields=(
            VaultField(
                name=field_name,
                label=norm,
                secret=True,
                required=False,
                placeholder="Optional",
                help_text=f"Leave blank to skip setting {norm}.",
            ),
        ),
    )


def extract_google_client_id(raw: str) -> str:
    """Extract a Google OAuth Web Client ID from a raw ID or downloaded OAuth JSON."""
    text = (raw or "").strip()
    if not text:
        return ""
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError("Uploaded or pasted OAuth JSON is not valid JSON.") from exc
        if not isinstance(data, dict):
            raise ValueError("OAuth JSON must be a JSON object.")
        container = data.get("web") if isinstance(data.get("web"), dict) else data
        client_id = str(container.get("client_id") or "").strip()
        if not client_id:
            raise ValueError("Could not find a Web `client_id` in the OAuth JSON.")
        text = client_id
    if not GOOGLE_CLIENT_ID_RE.match(text):
        raise ValueError(
            "Expected a Google OAuth Web Client ID ending in `.apps.googleusercontent.com`."
        )
    return text


def probe_gemini_api_key(api_key: str, *, timeout: float = 8.0) -> tuple[bool, str]:
    """Validate a Gemini API key against the read-only models list endpoint."""
    key = (api_key or "").strip()
    if len(key) < 20:
        return False, "API key looks too short. Copy the full key from Google AI Studio."
    try:
        resp = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            params={"pageSize": 1},
            headers={"x-goog-api-key": key},
            timeout=timeout,
        )
    except requests.RequestException:
        return True, "Saved (skipped live Gemini API check because the network was unreachable)."
    if resp.status_code == 200:
        return True, "Gemini API key verified live against Google AI Studio."
    if resp.status_code in {400, 401, 403}:
        return (
            False,
            (
                f"Google AI Studio rejected that API key (HTTP {resp.status_code}). "
                "Check for typos or disabled Generative Language API access."
            ),
        )
    return True, f"Saved (Gemini API returned HTTP {resp.status_code}; verify after startup)."


def build_suite_vault_sections(
    *,
    authorized_origins: Sequence[tuple[str, str]],
    need_gemini_key: bool,
    need_google_client_id: bool,
    need_tiingo_key: bool = False,
    need_youtube_key: bool = False,
    need_tmdb_key: bool = False,
    need_google_places_key: bool = False,
    need_sentry_backend: bool = False,
    need_sentry_frontend: bool = False,
    optional_secret_keys: Sequence[str] = (),
    catalog: Catalog | None = None,
    app_keys: Sequence[str] | None = None,
) -> list[VaultSection]:
    """Build only the credential sections requested across selected Toolbox apps."""
    sections: list[VaultSection] = []

    if need_gemini_key:
        sections.append(
            VaultSection(
                section_id="gemini",
                title="Gemini API Key (Shared Across Enabled Apps)",
                description=(
                    "Powers AI turns, receipt/lab extraction, and member sessions across every "
                    "enabled Toolbox app. Ideal for monthly Google AI Studio / Ultra credits."
                ),
                links=(
                    VaultLink("Open Google AI Studio API Keys", "https://aistudio.google.com/apikey"),
                ),
                steps=(
                    "Click Create API key in Google AI Studio (or copy an existing key).",
                    "Paste it once below — we verify it live and write it to each selected app's .env (chmod 600).",
                ),
                fields=(
                    VaultField(
                        name="gemini_api_key",
                        label="Gemini API Key",
                        secret=True,
                        required=True,
                        placeholder="AIza...",
                    ),
                ),
            )
        )

    if need_google_client_id:
        copy_items = tuple(VaultCopyItem(label, origin) for label, origin in authorized_origins)
        sections.append(
            VaultSection(
                section_id="google_oauth",
                title="Google Sign-In (Shared OAuth Web Client ID)",
                description=(
                    "One Web OAuth Client ID signs users into every enabled Toolbox app. "
                    "Only basic sign-in scopes (email & profile) are used — no app review required."
                ),
                links=(
                    VaultLink(
                        "Open Google Auth Platform Clients",
                        "https://console.cloud.google.com/auth/clients",
                    ),
                    VaultLink(
                        "Open Google Auth Platform Audience",
                        "https://console.cloud.google.com/auth/audience",
                    ),
                ),
                copy_items=copy_items,
                steps=(
                    "Under Audience, choose External.",
                    "Under Clients, click Create Client → Web application.",
                    "Add every origin shown above under Authorized JavaScript origins (no redirect URI is required).",
                    "Paste the Client ID below, or load your downloaded OAuth client JSON file.",
                ),
                fields=(
                    VaultField(
                        name="google_oauth_client_id",
                        label="Google OAuth Web Client ID (or OAuth JSON)",
                        secret=False,
                        required=True,
                        placeholder="1234567890-abcdef.apps.googleusercontent.com",
                        help_text=(
                            "Local mode: open http://127.0.0.1:<port> (matching your Authorized "
                            "JavaScript origins) rather than localhost if you see origin_mismatch."
                        ),
                        accept_file=".json,application/json",
                        file_label="Load from downloaded OAuth JSON",
                    ),
                ),
            )
        )

    requested_optional: list[str] = []
    if need_tiingo_key:
        requested_optional.append("TIINGO_API_KEY")
    if need_youtube_key:
        requested_optional.append("YOUTUBE_API_KEY")
    if need_tmdb_key:
        requested_optional.append("TMDB_API_KEY")
    if need_google_places_key:
        requested_optional.append("GOOGLE_PLACES_API_KEY")
    for raw_key in optional_secret_keys:
        norm = str(raw_key).strip().upper()
        if norm and norm not in requested_optional:
            requested_optional.append(norm)

    secret_to_app_names: dict[str, list[str]] = {}
    if catalog is not None:
        secret_to_keys = catalog_optional_secret_apps(catalog, app_keys)
        for sec_key, owners in secret_to_keys.items():
            secret_to_app_names[sec_key.upper()] = [catalog.get(k).name for k in owners]

    for env_key in requested_optional:
        sections.append(
            build_optional_secret_section(
                env_key,
                app_names=secret_to_app_names.get(env_key, ()),
            )
        )

    if need_sentry_backend or need_sentry_frontend:
        sentry_fields: list[VaultField] = []
        if need_sentry_backend:
            sentry_fields.append(
                VaultField(
                    name="sentry_backend_dsn",
                    label="Sentry Backend DSN",
                    secret=True,
                    required=False,
                    placeholder="https://key@o12345.ingest.us.sentry.io/123456",
                    help_text="Optional. Leave blank to skip backend Sentry reporting.",
                )
            )
        if need_sentry_frontend:
            sentry_fields.append(
                VaultField(
                    name="sentry_frontend_dsn",
                    label="Sentry Frontend DSN",
                    secret=True,
                    required=False,
                    placeholder="https://key@o12345.ingest.us.sentry.io/789012",
                    help_text="Optional. Leave blank to skip browser Sentry reporting.",
                )
            )
        sections.append(
            VaultSection(
                section_id="sentry",
                title="Sentry Observability (Optional)",
                description="Capture backend exceptions and frontend browser errors in your own Sentry project.",
                links=(VaultLink("Open Sentry Projects", "https://sentry.io/settings/"),),
                fields=tuple(sentry_fields),
            )
        )

    return sections


def _security_headers(script_nonce: str = "") -> tuple[tuple[str, str], ...]:
    script_directive = f"script-src 'nonce-{script_nonce}'; " if script_nonce else ""
    csp = (
        f"default-src 'none'; style-src 'unsafe-inline'; {script_directive}"
        "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    )
    return (
        ("Cache-Control", "no-store, max-age=0"),
        ("Pragma", "no-cache"),
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        ("Referrer-Policy", "same-origin"),
        ("Content-Security-Policy", csp),
    )


def _render_vault_page(
    *,
    title: str,
    subtitle: str,
    sections: Sequence[VaultSection],
    action_path: str,
    csrf_token: str,
    script_nonce: str,
    error: str = "",
    field_errors: Mapping[str, str] | None = None,
    preserved_non_secret: Mapping[str, str] | None = None,
) -> str:
    field_errors = field_errors or {}
    preserved_non_secret = preserved_non_secret or {}
    error_banner = (
        f'<div class="alert error" role="alert">{html.escape(error)}</div>' if error else ""
    )

    section_blocks: list[str] = []
    copy_index = 0
    for section in sections:
        links_html = ""
        if section.links:
            rendered = " ".join(
                f'<a class="link-pill" href="{html.escape(link.url, quote=True)}" '
                f'target="_blank" rel="noopener noreferrer">{html.escape(link.label)} ↗</a>'
                for link in section.links
            )
            links_html = f'<div class="links">{rendered}</div>'

        copy_html = ""
        if section.copy_items:
            rows: list[str] = []
            for item in section.copy_items:
                copy_index += 1
                code_id = f"copy-val-{copy_index}"
                rows.append(
                    '<div class="copy-item">'
                    f'<div class="copy-label">{html.escape(item.label)}</div>'
                    '<div class="copy-row">'
                    f'<code id="{code_id}">{html.escape(item.value)}</code>'
                    f'<button type="button" class="copy-btn" data-copy-target="{code_id}">Copy</button>'
                    "</div></div>"
                )
            copy_html = f'<div class="copy-box">{"".join(rows)}</div>'

        steps_html = ""
        if section.steps:
            items = "".join(f"<li>{html.escape(step)}</li>" for step in section.steps)
            steps_html = f'<ol class="steps">{items}</ol>'

        fields_html: list[str] = []
        for f in section.fields:
            field_id = f"field-{html.escape(f.name, quote=True)}"
            err_msg = field_errors.get(f.name, "")
            err_html = (
                f'<div class="field-error" role="alert">{html.escape(err_msg)}</div>'
                if err_msg
                else ""
            )
            help_html = (
                f'<div class="help">{html.escape(f.help_text)}</div>' if f.help_text else ""
            )
            req_attr = " required" if f.required else ""
            req_badge = "" if f.required else ' <span class="opt">(optional)</span>'
            placeholder_attr = (
                f' placeholder="{html.escape(f.placeholder, quote=True)}"' if f.placeholder else ""
            )
            value_attr = ""
            if not f.secret and f.name in preserved_non_secret:
                value_attr = f' value="{html.escape(preserved_non_secret[f.name], quote=True)}"'

            if f.multiline:
                val = "" if f.secret else html.escape(preserved_non_secret.get(f.name, ""))
                control = (
                    f'<textarea id="{field_id}" name="{html.escape(f.name, quote=True)}" '
                    f'rows="4" {_NO_AUTOFILL_ATTRS}{req_attr}{placeholder_attr}>{val}</textarea>'
                )
            else:
                input_type = "password" if f.secret else "text"
                control = (
                    f'<input id="{field_id}" name="{html.escape(f.name, quote=True)}" '
                    f'type="{input_type}" {_NO_AUTOFILL_ATTRS} spellcheck="false"'
                    f"{req_attr}{placeholder_attr}{value_attr}>"
                )

            file_btn = ""
            if f.accept_file:
                file_input_id = f"{field_id}-file"
                file_btn = (
                    '<div class="file-pick">'
                    f'<label class="file-label" for="{file_input_id}">'
                    f"{html.escape(f.file_label or 'Load from file')}</label>"
                    f'<input id="{file_input_id}" type="file" accept="{html.escape(f.accept_file, quote=True)}" '
                    f'{_NO_AUTOFILL_ATTRS} data-fill-target="{field_id}" hidden>'
                    "</div>"
                )

            fields_html.append(
                f'<div class="field">'
                f'<label for="{field_id}">{html.escape(f.label)}{req_badge}</label>'
                f"{control}{file_btn}{help_html}{err_html}</div>"
            )

        section_blocks.append(
            f'<section class="card">'
            f"<h2>{html.escape(section.title)}</h2>"
            f'<p class="desc">{html.escape(section.description)}</p>'
            f"{links_html}{copy_html}{steps_html}"
            f'{"".join(fields_html)}'
            f"</section>"
        )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <meta name="theme-color" content="#f8f7f4" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#131518" media="(prefers-color-scheme: dark)">
  <title>{html.escape(title)}</title>
  <style>
    :root {{
      color-scheme: light dark;
      --bg: #f8f7f4; --surface: #ffffff; --surface-2: #f0eee9; --border: #dedad1;
      --text: #1a1c1e; --muted: #5c626b; --accent: #1e4e79; --accent-fg: #ffffff;
      --danger: #a62626;
      font-family: system-ui, -apple-system, sans-serif;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #131518; --surface: #1b1e23; --surface-2: #232830; --border: #303640;
        --text: #eceff4; --muted: #9aa3b2; --accent: #6cb2eb; --accent-fg: #0c1926;
        --danger: #f08080;
      }}
    }}
    body {{ margin: 0; padding: 2rem 1rem; background: var(--bg); color: var(--text); font-size: 0.9375rem; line-height: 1.5; }}
    main {{ max-width: 700px; margin: 0 auto; }}
    header {{ margin-bottom: 1.5rem; }}
    h1 {{ margin: 0 0 0.4rem; font-size: 1.55rem; }}
    h2 {{ margin: 0 0 0.4rem; font-size: 1.1rem; }}
    .subtitle, .desc {{ color: var(--muted); margin: 0 0 0.9rem; }}
    .trust {{ font-size: 0.9rem; padding: 0.75rem 1rem; border-radius: 10px;
      border: 1px solid var(--border); background: var(--surface-2); margin-bottom: 1.25rem; }}
    .card {{ border: 1px solid var(--border); background: var(--surface); border-radius: 12px; padding: 1.25rem; margin-bottom: 1rem; }}
    .links {{ display: flex; flex-wrap: wrap; gap: 0.5rem; margin-bottom: 0.9rem; }}
    .link-pill {{ display: inline-block; padding: 0.3rem 0.65rem; border-radius: 6px;
      border: 1px solid var(--border); background: var(--surface-2); text-decoration: none; color: inherit; font-size: 0.85rem; }}
    .copy-box {{ margin-bottom: 0.9rem; display: flex; flex-direction: column; gap: 0.45rem; }}
    .copy-label {{ font-size: 0.82rem; color: var(--muted); margin-bottom: 0.15rem; }}
    .copy-row {{ display: flex; gap: 0.5rem; align-items: center; }}
    .copy-row code {{ flex: 1; padding: 0.4rem 0.65rem; border-radius: 8px;
      border: 1px solid var(--border); background: var(--surface-2); font-size: 0.88rem; overflow-x: auto; }}
    .copy-btn, .file-label {{ padding: 0.4rem 0.75rem; border-radius: 8px; border: 1px solid var(--border);
      background: var(--surface-2); color: inherit; cursor: pointer; font-size: 0.85rem; }}
    .steps {{ margin: 0 0 1rem; padding-left: 1.25rem; font-size: 0.92rem; }}
    .field {{ margin-bottom: 0.9rem; }}
    .field:last-child {{ margin-bottom: 0; }}
    .field label {{ display: block; font-weight: 600; margin-bottom: 0.35rem; }}
    .opt {{ font-weight: 400; color: var(--muted); }}
    input[type="text"], input[type="password"], textarea {{
      width: 100%; box-sizing: border-box; padding: 0.6rem 0.75rem; border-radius: 8px;
      border: 1px solid var(--border); background: var(--surface-2); color: var(--text);
      font-family: inherit; line-height: inherit; font-size: max(1rem, 1em); }}
    @media (pointer: fine) {{
      input[type="text"], input[type="password"], textarea {{ font-size: 0.9375rem; }}
    }}
    .file-pick {{ margin-top: 0.5rem; }}
    .help {{ font-size: 0.84rem; color: var(--muted); margin-top: 0.3rem; }}
    .field-error {{ color: var(--danger); font-size: 0.88rem; margin-top: 0.35rem; font-weight: 500; }}
    .alert.error {{ padding: 0.85rem 1rem; border-radius: 10px; border: 1px solid var(--danger);
      color: var(--danger); margin-bottom: 1rem; font-weight: 500; }}
    .submit-btn {{ width: 100%; padding: 0.85rem 1.2rem; border-radius: 10px; border: none;
      background: var(--accent); color: var(--accent-fg); font-family: inherit; font-size: 1rem; font-weight: 600; cursor: pointer; }}
    .submit-btn:disabled {{ opacity: 0.65; cursor: progress; }}
  </style>
</head>
<body>
  <main>
    <header>
      <h1>{html.escape(title)}</h1>
      <p class="subtitle">{html.escape(subtitle)}</p>
    </header>
    <div class="trust">
      <strong>Local one-shot vault:</strong> Runs strictly on <code>127.0.0.1</code>,
      writes credentials directly to each selected app's <code>.env</code> (<code>chmod 600</code>),
      keeps secrets out of AI chat and terminal logs, and shuts down immediately after saving.
    </div>
    {error_banner}
    <form method="post" action="{html.escape(action_path, quote=True)}" id="vault-form" autocomplete="off">
      <input type="hidden" name="_csrf" value="{html.escape(csrf_token, quote=True)}">
      {"".join(section_blocks)}
      <button type="submit" class="submit-btn" id="submit-btn">Validate &amp; Save to .env</button>
    </form>
  </main>
  <script nonce="{html.escape(script_nonce, quote=True)}">
    document.querySelectorAll("[data-copy-target]").forEach((btn) => {{
      btn.addEventListener("click", async () => {{
        const target = document.getElementById(btn.getAttribute("data-copy-target"));
        if (!target) return;
        try {{
          await navigator.clipboard.writeText(target.textContent || "");
          const orig = btn.textContent;
          btn.textContent = "Copied";
          setTimeout(() => {{ btn.textContent = orig; }}, 1400);
        }} catch {{}}
      }});
    }});
    document.querySelectorAll("[data-fill-target]").forEach((input) => {{
      input.addEventListener("change", async () => {{
        const file = input.files && input.files[0];
        const target = document.getElementById(input.getAttribute("data-fill-target"));
        if (!file || !target) return;
        target.value = await file.text();
      }});
    }});
    const form = document.getElementById("vault-form");
    const btn = document.getElementById("submit-btn");
    if (form && btn) {{
      form.addEventListener("submit", () => {{
        btn.disabled = true;
        btn.textContent = "Validating & saving…";
      }});
    }}
  </script>
</body>
</html>"""


def _render_success_page(*, title: str, summary: Sequence[str]) -> str:
    items = "".join(f"<li>{html.escape(line)}</li>" for line in summary)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>{html.escape(title)} — Saved</title>
  <style>
    :root {{ color-scheme: light dark; font-family: system-ui, -apple-system, sans-serif; }}
    body {{ margin: 0; padding: 3rem 1rem; background: Canvas; color: CanvasText; }}
    main {{ max-width: 560px; margin: 0 auto; border: 1px solid #8884; border-radius: 14px; padding: 1.75rem; }}
    h1 {{ margin: 0 0 0.5rem; font-size: 1.45rem; }}
    p, li {{ line-height: 1.5; }}
  </style>
</head>
<body>
  <main>
    <h1>Credentials saved</h1>
    <p>This one-shot local vault has shut down. You can close this tab and return to your assistant.</p>
    <ul>{items}</ul>
  </main>
</body>
</html>"""


class _VaultHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def run_secret_vault(
    *,
    title: str,
    subtitle: str,
    sections: Sequence[VaultSection],
    on_submit: Callable[[Mapping[str, str]], VaultSubmitResult],
    timeout_seconds: float = DEFAULT_VAULT_TIMEOUT_SECONDS,
    open_browser: bool = True,
    on_ready: Callable[[str], None] | None = None,
    port: int = 0,
    cancel_event: threading.Event | None = None,
) -> VaultSubmitResult:
    """Serve the one-shot localhost vault until one valid submission or timeout."""
    if not sections:
        return VaultSubmitResult(ok=True, summary=("No credentials needed.",))
    if not isinstance(port, int) or not (0 <= port <= 65535):
        raise VaultError(f"Invalid secret vault port: {port!r} (expected 0 or 1-65535).")

    url_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    vault_path = f"/vault/{url_token}"
    done_event = threading.Event()
    submit_lock = threading.Lock()
    state: dict[str, Any] = {"result": None}
    secret_field_names = {f.name for sec in sections for f in sec.fields if f.secret}

    class _VaultHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _send_html(self, status: int, body: str, *, script_nonce: str = "") -> None:
            encoded = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            for name, value in _security_headers(script_nonce):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(encoded)

        def _bound_port(self) -> int:
            addr = self.server.server_address
            if isinstance(addr, tuple) and len(addr) >= 2 and isinstance(addr[1], int):
                return addr[1]
            return int(getattr(self.server, "server_port", port))

        def _valid_host(self) -> bool:
            return is_valid_vault_host(
                self.headers.get("Host") or "",
                self._bound_port(),
            )

        def _valid_origin(self) -> bool:
            return is_valid_vault_origin(
                self.headers.get("Origin") or "",
                self.headers.get("Host") or "",
                self._bound_port(),
            )

        def do_GET(self) -> None:
            if not self._valid_host():
                self._send_html(HTTPStatus.FORBIDDEN, "<h1>Forbidden Host</h1>")
                return
            if not hmac.compare_digest(self.path, vault_path):
                self._send_html(HTTPStatus.NOT_FOUND, "<h1>Not Found</h1>")
                return
            nonce = secrets.token_urlsafe(16)
            page = _render_vault_page(
                title=title,
                subtitle=subtitle,
                sections=sections,
                action_path=vault_path,
                csrf_token=csrf_token,
                script_nonce=nonce,
            )
            self._send_html(HTTPStatus.OK, page, script_nonce=nonce)

        def do_POST(self) -> None:
            if not self._valid_host() or not self._valid_origin():
                self._send_html(HTTPStatus.FORBIDDEN, "<h1>Forbidden Request Origin</h1>")
                return
            if not hmac.compare_digest(self.path, vault_path):
                self._send_html(HTTPStatus.NOT_FOUND, "<h1>Not Found</h1>")
                return
            if done_event.is_set():
                self._send_html(HTTPStatus.GONE, "<h1>Vault Already Completed</h1>")
                return

            raw_len = self.headers.get("Content-Length") or "0"
            try:
                content_len = int(raw_len)
            except ValueError:
                self._send_html(HTTPStatus.BAD_REQUEST, "<h1>Invalid Content-Length</h1>")
                return
            if content_len <= 0 or content_len > MAX_FORM_BODY_BYTES:
                self._send_html(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "<h1>Form Too Large</h1>")
                return

            raw_body = self.rfile.read(content_len).decode("utf-8", errors="replace")
            parsed = parse_qs(raw_body, keep_blank_values=True)
            submitted_csrf = (parsed.get("_csrf") or [""])[0]
            if not hmac.compare_digest(submitted_csrf, csrf_token):
                self._send_html(HTTPStatus.FORBIDDEN, "<h1>Invalid CSRF Token</h1>")
                return

            values = {
                key: vals[0].strip()
                for key, vals in parsed.items()
                if key != "_csrf" and vals
            }
            with submit_lock:
                if done_event.is_set():
                    self._send_html(HTTPStatus.GONE, "<h1>Vault Already Completed</h1>")
                    return
                result = on_submit(values)
                if result.ok:
                    state["result"] = result
                    done_event.set()
            if result.ok:
                self._send_html(
                    HTTPStatus.OK,
                    _render_success_page(title=title, summary=result.summary),
                )
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            preserved = {k: v for k, v in values.items() if k not in secret_field_names}
            nonce = secrets.token_urlsafe(16)
            page = _render_vault_page(
                title=title,
                subtitle=subtitle,
                sections=sections,
                action_path=vault_path,
                csrf_token=csrf_token,
                script_nonce=nonce,
                error=result.error or "Please fix the highlighted fields.",
                field_errors=result.field_errors,
                preserved_non_secret=preserved,
            )
            self._send_html(HTTPStatus.BAD_REQUEST, page, script_nonce=nonce)

    try:
        server = _VaultHTTPServer(("127.0.0.1", port), _VaultHandler)
    except OSError as exc:
        raise VaultError(f"Could not bind localhost secret vault on 127.0.0.1:{port}: {exc}") from exc

    bound_port = server.server_address[1]
    url = f"http://127.0.0.1:{bound_port}{vault_path}"

    serve_thread = threading.Thread(target=server.serve_forever, daemon=True)
    serve_thread.start()
    try:
        if on_ready is not None:
            on_ready(url)
        if open_browser and not is_headless_environment():
            with suppress(Exception):
                webbrowser.open(url)
        deadline = time.monotonic() + float(timeout_seconds)
        while not done_event.is_set():
            if cancel_event is not None and cancel_event.is_set():
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            done_event.wait(timeout=min(remaining, 0.25))
        if not done_event.is_set() or state["result"] is None:
            raise VaultError(
                "Timed out waiting for credentials in the localhost browser vault. "
                "Rerun ./setup.sh --agent to open a fresh vault link."
            )
        return state["result"]
    finally:
        with suppress(Exception):
            server.shutdown()
        with suppress(Exception):
            server.server_close()
        serve_thread.join(timeout=2.0)


def vault_status_path(root_dir: Path) -> Path:
    """Return the path to the secret-free detached vault status file."""
    return root_dir.resolve() / ".setup" / "vault-status.json"


def _atomic_write_status(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with suppress(OSError):
        os.chmod(path.parent, 0o700)
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".vault-status.", suffix=".tmp", dir=str(path.parent))
    try:
        os.write(fd, encoded)
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    os.replace(tmp_name, path)


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    # On Linux, treat zombie processes as exited even before parent reap.
    stat_file = Path(f"/proc/{pid}/stat")
    if stat_file.is_file():
        with suppress(OSError):
            raw = stat_file.read_text(encoding="utf-8", errors="replace")
            rparen = raw.rfind(")")
            if rparen != -1:
                after = raw[rparen + 2 :].split()
                if after and after[0] == "Z":
                    return False
    return True


def _is_our_vault_process(pid: int) -> bool:
    if not _pid_is_alive(pid):
        return False
    cmdline = Path(f"/proc/{pid}/cmdline")
    if cmdline.is_file():
        with suppress(OSError):
            text = cmdline.read_bytes().decode("utf-8", errors="replace")
            return "suite.secret_vault" in text and "--detached-worker" in text
    try:
        proc = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode == 0:
            text = proc.stdout or ""
            return "suite.secret_vault" in text and "--detached-worker" in text
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _parse_utc_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return datetime.fromisoformat(raw.strip())
    except ValueError:
        return None


def apply_vault_submission(
    root_dir: Path,
    *,
    catalog: Catalog,
    app_keys: Sequence[str],
    values: Mapping[str, str],
    need_gemini_key: bool,
    need_google_client_id: bool,
    optional_secret_keys: Sequence[str] = (),
    need_sentry_backend: bool = False,
    need_sentry_frontend: bool = False,
    key_prober: Callable[[str], tuple[bool, str]] = probe_gemini_api_key,
) -> VaultSubmitResult:
    """Validate submitted credentials in RAM and write them directly to selected apps' .env files."""
    root = root_dir.resolve()
    specs = [catalog.get(k) for k in app_keys]
    shared_updates: dict[str, str] = {}
    per_app_optional: dict[str, dict[str, str]] = {spec.key: {} for spec in specs}
    summary: list[str] = []
    field_errors: dict[str, str] = {}

    if need_gemini_key:
        raw_key = values.get("gemini_api_key", "").strip()
        if not raw_key:
            field_errors["gemini_api_key"] = "Gemini API key is required."
        else:
            ok_key, msg = key_prober(raw_key)
            if not ok_key:
                field_errors["gemini_api_key"] = msg
            else:
                shared_updates["GEMINI_API_KEY"] = raw_key
                summary.append(msg)

    if need_google_client_id:
        raw_cid = values.get("google_oauth_client_id", "").strip()
        if not raw_cid:
            field_errors["google_oauth_client_id"] = "Google OAuth Web Client ID is required."
        else:
            try:
                shared_updates["GOOGLE_OAUTH_CLIENT_ID"] = extract_google_client_id(raw_cid)
                summary.append(f"Google OAuth Web Client ID saved across {len(specs)} app(s).")
            except ValueError as exc:
                field_errors["google_oauth_client_id"] = str(exc)

    secret_owners = catalog_optional_secret_apps(catalog, [s.key for s in specs])
    for raw_env_key in optional_secret_keys:
        env_key = str(raw_env_key).strip().upper()
        if not env_key:
            continue
        fname = optional_secret_field_name(env_key)
        submitted_val = values.get(fname, "").strip()
        if not submitted_val:
            continue
        target_keys = secret_owners.get(env_key) or [s.key for s in specs]
        for tk in target_keys:
            if tk in per_app_optional:
                per_app_optional[tk][env_key] = submitted_val
        owner_names = ", ".join(catalog.get(tk).name for tk in target_keys if tk in per_app_optional)
        summary.append(f"{env_key} saved to {owner_names}.")

    if need_sentry_backend:
        dsn = values.get("sentry_backend_dsn", "").strip()
        if dsn and not SENTRY_DSN_RE.match(dsn):
            field_errors["sentry_backend_dsn"] = "Expected a valid https://...@.../project_id Sentry DSN."
        elif dsn:
            shared_updates["SENTRY_BACKEND_DSN"] = dsn
            summary.append("Sentry backend DSN saved.")

    if need_sentry_frontend:
        dsn = values.get("sentry_frontend_dsn", "").strip()
        if dsn and not SENTRY_DSN_RE.match(dsn):
            field_errors["sentry_frontend_dsn"] = "Expected a valid https://...@.../project_id Sentry DSN."
        elif dsn:
            shared_updates["SENTRY_FRONTEND_DSN"] = dsn
            summary.append("Sentry frontend DSN saved.")

    if field_errors:
        return VaultSubmitResult(
            ok=False,
            error="Please fix the highlighted fields below.",
            field_errors=field_errors,
        )

    gen_count = 0
    for spec in specs:
        updates = dict(shared_updates)
        updates.update(per_app_optional.get(spec.key, {}))
        generated, _ = upsert_env_file(spec.env_path(root), updates, ensure_app_secret=True)
        if generated:
            gen_count += 1
    if gen_count:
        summary.append(f"Generated distinct 64-hex APP_SECRET_KEY for {gen_count} app(s) (chmod 600).")

    return VaultSubmitResult(ok=True, summary=tuple(summary))


def _resolve_requested_optional_secrets(
    catalog: Catalog,
    app_keys: Sequence[str],
    *,
    include_tiingo: bool,
    include_youtube: bool,
    include_tmdb: bool = False,
    include_google_places: bool = False,
    optional_secret_keys: Sequence[str],
) -> list[str]:
    supported = catalog_optional_secret_apps(catalog, app_keys)
    requested: list[str] = []
    if include_tiingo and ("TIINGO_API_KEY" in supported or "portfolio" in app_keys):
        requested.append("TIINGO_API_KEY")
    if include_youtube and ("YOUTUBE_API_KEY" in supported or "language" in app_keys):
        requested.append("YOUTUBE_API_KEY")
    if include_tmdb and ("TMDB_API_KEY" in supported or "picks" in app_keys):
        requested.append("TMDB_API_KEY")
    if include_google_places and ("GOOGLE_PLACES_API_KEY" in supported or "radar" in app_keys):
        requested.append("GOOGLE_PLACES_API_KEY")
    for raw_key in optional_secret_keys:
        norm = str(raw_key).strip().upper()
        if norm and norm not in requested:
            requested.append(norm)
    return requested


def start_detached_vault(
    root_dir: Path,
    *,
    apps: Sequence[str] | None = None,
    port: int = 0,
    timeout_seconds: float = DEFAULT_VAULT_TIMEOUT_SECONDS,
    open_browser: bool = True,
    need_gemini_key: bool = True,
    need_google_client_id: bool = True,
    include_tiingo: bool = False,
    include_youtube: bool = False,
    include_tmdb: bool = False,
    include_google_places: bool = False,
    include_sentry: bool = False,
    optional_secret_keys: Sequence[str] = (),
    authorized_origins: Sequence[tuple[str, str]] | None = None,
    title: str = "Mechadomo Credentials",
    subtitle: str = "",
    skip_live_gemini_probe: bool = False,
) -> dict[str, Any]:
    """Spawn a short-lived detached localhost vault process with a hard 15-min TTL.

    Returns ``{status, url, port, pid, expires_at, status_file, apps, headless}`` immediately.
    The secret URL path token is NEVER written to ``status_file`` or command-line arguments.
    """
    root = root_dir.resolve()
    if not isinstance(port, int) or not (0 <= port <= 65535):
        raise VaultError(f"Invalid secret vault port: {port!r} (expected 0 or 1-65535).")
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive.")
    effective_timeout = min(float(timeout_seconds), float(MAX_DETACHED_VAULT_TTL_SECONDS))

    catalog = load_catalog(root)
    target_keys = list(apps) if apps else discover_configured_apps(root, catalog)
    if not target_keys:
        raise VaultError("No configured or selected apps found for secret vault.")
    specs = [catalog.get(k) for k in target_keys]
    target_keys = [s.key for s in specs]

    requested_optional = _resolve_requested_optional_secrets(
        catalog,
        target_keys,
        include_tiingo=include_tiingo,
        include_youtube=include_youtube,
        include_tmdb=include_tmdb,
        include_google_places=include_google_places,
        optional_secret_keys=optional_secret_keys,
    )

    if authorized_origins is None:
        origins: list[list[str]] = []
        for spec in specs:
            em = parse_env_file(spec.env_path(root))
            origins.append([spec.name, em.get(spec.origin_env, spec.local_origin())])
    else:
        origins = [[str(lbl), str(orig)] for lbl, orig in authorized_origins]

    sections = build_suite_vault_sections(
        authorized_origins=[(lbl, orig) for lbl, orig in origins],
        need_gemini_key=need_gemini_key,
        need_google_client_id=need_google_client_id,
        optional_secret_keys=requested_optional,
        need_sentry_backend=include_sentry,
        need_sentry_frontend=include_sentry,
        catalog=catalog,
        app_keys=target_keys,
    )
    if not sections:
        raise VaultError("No credential sections selected for secret vault.")

    status_file = vault_status_path(root)
    # Cleanly stop any previous detached vault worker still alive for this repo.
    prev = get_vault_status(root)
    if prev.get("status") == "running" and isinstance(prev.get("pid"), int):
        old_pid = int(prev["pid"])
        if _is_our_vault_process(old_pid):
            with suppress(OSError):
                os.kill(old_pid, signal.SIGTERM)
            stop_deadline = time.monotonic() + 2.0
            while time.monotonic() < stop_deadline and _pid_is_alive(old_pid):
                time.sleep(0.05)

    eff_subtitle = subtitle or (
        f"Enter credentials once to configure {len(target_keys)} selected app(s) "
        "(written directly to chmod 600 .env files)."
    )
    worker_config = {
        "root_dir": str(root),
        "apps": target_keys,
        "port": port,
        "timeout_seconds": effective_timeout,
        "open_browser": bool(open_browser),
        "need_gemini_key": bool(need_gemini_key),
        "need_google_client_id": bool(need_google_client_id),
        "optional_secret_keys": requested_optional,
        "need_sentry_backend": bool(include_sentry),
        "need_sentry_frontend": bool(include_sentry),
        "authorized_origins": origins,
        "title": title,
        "subtitle": eff_subtitle,
        "status_file": str(status_file),
        "skip_live_gemini_probe": bool(skip_live_gemini_probe),
    }

    env = dict(os.environ)
    suite_pkg_parent = str(Path(__file__).resolve().parents[1])
    existing_pp = env.get("PYTHONPATH", "")
    pp_parts = [p for p in existing_pp.split(os.pathsep) if p]
    if suite_pkg_parent not in pp_parts:
        pp_parts.insert(0, suite_pkg_parent)
    env["PYTHONPATH"] = os.pathsep.join(pp_parts)

    cmd = [sys.executable, "-m", "suite.secret_vault", "--detached-worker"]
    if hasattr(os, "fork"):
        cmd.append("--daemonize")

    proc = subprocess.Popen(
        cmd,
        cwd=str(root),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

    try:
        proc.stdin.write((json.dumps(worker_config) + "\n").encode("utf-8"))
        proc.stdin.flush()
        proc.stdin.close()

        ready, _, _ = select.select([proc.stdout], [], [], 15.0)
        if not ready:
            with suppress(OSError):
                proc.terminate()
            raise VaultError("Timed out starting detached localhost secret vault worker.")
        raw_line = proc.stdout.readline().decode("utf-8", errors="replace").strip()
        if not raw_line:
            err_txt = proc.stderr.read().decode("utf-8", errors="replace").strip()
            raise VaultError(f"Detached secret vault failed to start: {err_txt[:300] or 'no output'}")
        try:
            handshake = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            raise VaultError(f"Invalid detached vault handshake response: {raw_line[:200]}") from exc
        if not isinstance(handshake, dict) or not handshake.get("ok"):
            err_msg = str((handshake or {}).get("error") or "Detached secret vault failed to start.")
            raise VaultError(err_msg)
    finally:
        with suppress(OSError):
            proc.stdout.close()
        with suppress(OSError):
            proc.stderr.close()
        if hasattr(os, "fork"):
            with suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5.0)

    return {
        "status": "running",
        "url": str(handshake["url"]),
        "port": int(handshake["port"]),
        "pid": int(handshake["pid"]),
        "expires_at": str(handshake["expires_at"]),
        "status_file": str(status_file),
        "apps": target_keys,
        "headless": is_headless_environment(),
    }


def get_vault_status(root_dir: Path) -> dict[str, Any]:
    """Return secret-free detached vault lifecycle status: running | completed | expired | idle."""
    status_file = vault_status_path(root_dir)
    if not status_file.is_file():
        return {
            "status": "idle",
            "result": None,
            "status_file": str(status_file),
        }

    try:
        doc = json.loads(status_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "status": "idle",
            "result": None,
            "status_file": str(status_file),
        }
    if not isinstance(doc, dict):
        return {
            "status": "idle",
            "result": None,
            "status_file": str(status_file),
        }

    raw_status = str(doc.get("status") or "idle").strip().lower()
    pid = doc.get("pid")
    port = doc.get("port")
    started_at = doc.get("started_at")
    expires_at = doc.get("expires_at")
    completed_at = doc.get("completed_at")
    apps = list(doc.get("apps") or [])
    result = doc.get("result")

    # Sanitize result defensively so only boolean ok + string summary are returned.
    safe_result: dict[str, Any] | None = None
    if isinstance(result, dict):
        safe_result = {
            "ok": bool(result.get("ok")),
            "summary": [str(line) for line in (result.get("summary") or [])],
        }

    if raw_status == "completed":
        out: dict[str, Any] = {
            "status": "completed",
            "pid": pid,
            "port": port,
            "started_at": started_at,
            "expires_at": expires_at,
            "completed_at": completed_at,
            "apps": apps,
            "result": safe_result,
            "status_file": str(status_file),
        }
        return out

    if raw_status == "expired":
        return {
            "status": "expired",
            "pid": pid,
            "port": port,
            "started_at": started_at,
            "expires_at": expires_at,
            "apps": apps,
            "result": None,
            "status_file": str(status_file),
        }

    if raw_status == "running":
        exp_dt = _parse_utc_iso(expires_at)
        expired_by_time = exp_dt is not None and datetime.now(UTC) >= exp_dt
        alive = isinstance(pid, int) and _pid_is_alive(pid)
        effective_status = "running" if (alive and not expired_by_time) else "expired"
        return {
            "status": effective_status,
            "pid": pid,
            "port": port,
            "started_at": started_at,
            "expires_at": expires_at,
            "apps": apps,
            "result": None,
            "status_file": str(status_file),
        }

    return {
        "status": "idle",
        "result": None,
        "status_file": str(status_file),
    }


def _redirect_stdio_to_devnull() -> None:
    devnull_fd = os.open(os.devnull, os.O_RDWR)
    try:
        for fd in (0, 1, 2):
            with suppress(OSError):
                os.dup2(devnull_fd, fd)
    finally:
        if devnull_fd > 2:
            with suppress(OSError):
                os.close(devnull_fd)


def _run_detached_worker(*, daemonize: bool = False) -> int:
    raw_cfg = sys.stdin.read()
    with suppress(OSError):
        sys.stdin.close()
    if not raw_cfg.strip():
        sys.stdout.write(json.dumps({"ok": False, "error": "Missing detached vault configuration."}) + "\n")
        sys.stdout.flush()
        return 1

    try:
        cfg = json.loads(raw_cfg)
    except json.JSONDecodeError as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": f"Invalid worker config: {exc}"}) + "\n")
        sys.stdout.flush()
        return 1

    if daemonize and hasattr(os, "fork"):
        pid = os.fork()
        if pid > 0:
            os._exit(0)

    root = Path(cfg["root_dir"]).resolve()
    status_file = Path(cfg["status_file"]).resolve()
    app_keys = [str(k) for k in cfg.get("apps") or []]
    port = int(cfg.get("port") or 0)
    timeout_seconds = min(
        float(cfg.get("timeout_seconds") or DEFAULT_VAULT_TIMEOUT_SECONDS),
        float(MAX_DETACHED_VAULT_TTL_SECONDS),
    )
    open_browser = bool(cfg.get("open_browser", True))
    need_gemini_key = bool(cfg.get("need_gemini_key", True))
    need_google_client_id = bool(cfg.get("need_google_client_id", True))
    optional_secret_keys = [str(k) for k in cfg.get("optional_secret_keys") or []]
    need_sentry_backend = bool(cfg.get("need_sentry_backend", False))
    need_sentry_frontend = bool(cfg.get("need_sentry_frontend", False))
    authorized_origins = [(str(a), str(b)) for a, b in (cfg.get("authorized_origins") or [])]
    title = str(cfg.get("title") or "Mechadomo Credentials")
    subtitle = str(cfg.get("subtitle") or "")
    skip_live_gemini_probe = bool(cfg.get("skip_live_gemini_probe", False))

    catalog = load_catalog(root)
    sections = build_suite_vault_sections(
        authorized_origins=authorized_origins,
        need_gemini_key=need_gemini_key,
        need_google_client_id=need_google_client_id,
        optional_secret_keys=optional_secret_keys,
        need_sentry_backend=need_sentry_backend,
        need_sentry_frontend=need_sentry_frontend,
        catalog=catalog,
        app_keys=app_keys,
    )

    def _offline_key_prober(api_key: str) -> tuple[bool, str]:
        if len((api_key or "").strip()) < 20:
            return False, "API key looks too short. Copy the full key from Google AI Studio."
        return True, "Gemini API key saved (live probe skipped)."

    key_prober = _offline_key_prober if skip_live_gemini_probe else probe_gemini_api_key

    def _on_submit(values: Mapping[str, str]) -> VaultSubmitResult:
        return apply_vault_submission(
            root,
            catalog=catalog,
            app_keys=app_keys,
            values=values,
            need_gemini_key=need_gemini_key,
            need_google_client_id=need_google_client_id,
            optional_secret_keys=optional_secret_keys,
            need_sentry_backend=need_sentry_backend,
            need_sentry_frontend=need_sentry_frontend,
            key_prober=key_prober,
        )

    started_dt = datetime.now(UTC)
    expires_dt = started_dt + timedelta(seconds=timeout_seconds)
    started_iso = _utc_iso(started_dt)
    expires_iso = _utc_iso(expires_dt)
    worker_pid = os.getpid()
    handshake_sent = False
    bound_port_box: dict[str, int] = {"port": port}
    cancel_event = threading.Event()

    def _handle_term(signum: int, frame: object) -> None:
        cancel_event.set()

    with suppress(OSError, ValueError):
        signal.signal(signal.SIGTERM, _handle_term)
        signal.signal(signal.SIGINT, _handle_term)

    def _on_ready(url: str) -> None:
        nonlocal handshake_sent
        parsed_port = urlparse(url).port or port
        bound_port_box["port"] = int(parsed_port)
        # Write strictly secret-free metadata (NEVER the URL or path token) to status_file.
        _atomic_write_status(
            status_file,
            {
                "status": "running",
                "pid": worker_pid,
                "port": bound_port_box["port"],
                "started_at": started_iso,
                "expires_at": expires_iso,
                "apps": app_keys,
                "result": None,
            },
        )
        handshake = {
            "ok": True,
            "url": url,
            "port": bound_port_box["port"],
            "pid": worker_pid,
            "expires_at": expires_iso,
            "status_file": str(status_file),
        }
        sys.stdout.write(json.dumps(handshake) + "\n")
        sys.stdout.flush()
        handshake_sent = True
        _redirect_stdio_to_devnull()

    try:
        result = run_secret_vault(
            title=title,
            subtitle=subtitle,
            sections=sections,
            on_submit=_on_submit,
            timeout_seconds=timeout_seconds,
            open_browser=open_browser,
            on_ready=_on_ready,
            port=port,
            cancel_event=cancel_event,
        )
        _atomic_write_status(
            status_file,
            {
                "status": "completed",
                "pid": worker_pid,
                "port": bound_port_box["port"],
                "started_at": started_iso,
                "expires_at": expires_iso,
                "completed_at": _utc_iso(datetime.now(UTC)),
                "apps": app_keys,
                "result": {
                    "ok": bool(result.ok),
                    "summary": list(result.summary),
                },
            },
        )
        return 0
    except VaultError as exc:
        if not handshake_sent:
            sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
            sys.stdout.flush()
        else:
            _atomic_write_status(
                status_file,
                {
                    "status": "expired",
                    "pid": worker_pid,
                    "port": bound_port_box["port"],
                    "started_at": started_iso,
                    "expires_at": expires_iso,
                    "apps": app_keys,
                    "result": None,
                },
            )
        return 1
    except Exception as exc:  # noqa: BLE001
        if not handshake_sent:
            sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
            sys.stdout.flush()
        else:
            _atomic_write_status(
                status_file,
                {
                    "status": "expired",
                    "pid": worker_pid,
                    "port": bound_port_box["port"],
                    "started_at": started_iso,
                    "expires_at": expires_iso,
                    "apps": app_keys,
                    "result": None,
                },
            )
        return 1


def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m suite.secret_vault")
    parser.add_argument("--detached-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--daemonize", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.detached_worker:
        return _run_detached_worker(daemonize=args.daemonize)
    parser.error("suite.secret_vault is invoked via ./setup.sh secrets or start_detached_vault().")
    return 2


if __name__ == "__main__":
    raise SystemExit(_main())
