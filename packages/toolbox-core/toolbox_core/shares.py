"""Shared multi-app Public Item Sharing client, SQLite persistence mixin, and FastAPI routes.

Mirrors ``toolbox_core.push`` so any Mechadomo app (bundled or scaffolded in ``apps-local/``)
can opt into edge-hosted public item cards on ``https://public.<domain>/s/<slug>`` with
minimal app-specific glue:

1. Mix ``ShareStoreMixin`` into the app's SQLite database class.
2. Provide a ``card_builders`` map (``item_type -> callable``) returning a typed ``ShareCard``.
3. Call ``register_share_routes(app, ...)`` — mounts ``/api/shares/*`` and auto-wires
   into ``register_settings_routes()`` so **Settings -> This App -> Public Sharing** appears
   automatically.
"""

from __future__ import annotations

import inspect
import logging
import re
import secrets
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import requests
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from toolbox_core.config import find_monorepo_root
from toolbox_core.preferences import (
    SuitePrefsDB,
    normalize_share_name,
    resolve_settings_suite_prefs_db,
)
from toolbox_core.ui import get_app_accent
from toolbox_core.url_safe import sanitize_http_url

logger = logging.getLogger("toolbox_core.shares")

SHARE_SCHEMA_VERSION = 1
SHARE_TIMEOUT_SECONDS = 10.0
DEFAULT_SUITE_NAME = "Mechadomo"
DEFAULT_REPO_URL = "https://github.com/windmillionaire/mechadomo"

MAX_TITLE_LEN = 180
MAX_SUBTITLE_LEN = 200
MAX_BADGE_LEN = 48
MAX_DESCRIPTION_LEN = 1200
MAX_PERSONAL_NOTE_LEN = 600
MAX_META_PILLS = 8
MAX_META_PILL_LEN = 48
MAX_FACTS = 8
MAX_FACT_LABEL_LEN = 40
MAX_FACT_VALUE_LEN = 180
MAX_ACTIONS = 4
MAX_ACTION_LABEL_LEN = 48
MAX_EXPIRY_DAYS = 365

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
_ITEM_TYPE_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_SLUG_RE = re.compile(r"^[a-z0-9]{8,24}$")
_SLUG_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_NON_KEBAB_RE = re.compile(r"[^a-z0-9]+")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _utc_now_iso() -> str:
    return _utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_utc(raw: str) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _is_expired(expires_at: str) -> bool:
    dt = _parse_iso_utc(expires_at)
    if dt is None:
        return False
    return dt <= _utc_now()


def _invoke_cb(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    sig = inspect.signature(fn)
    params = list(sig.parameters.values())
    has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    pos_args = args if has_var_pos else args[: len(positional)]
    bound_pos_names = {p.name for p in positional[: len(pos_args)]}
    kw_names = {
        p.name
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    call_kwargs: dict[str, Any] = {}
    for key, value in kwargs.items():
        if key in bound_pos_names:
            continue
        if key in kw_names:
            call_kwargs[key] = value
        elif has_var_kw and not any(arg is value for arg in pos_args):
            call_kwargs[key] = value
    return fn(*pos_args, **call_kwargs)


def generate_share_slug(length: int = 12) -> str:
    """Generate a URL-safe lowercase alphanumeric slug (~62 bits of entropy at length 12)."""
    n = max(8, min(int(length), 24))
    return "".join(secrets.choice(_SLUG_ALPHABET) for _ in range(n))


def slugify_title(title: str, *, max_len: int = 44) -> str:
    """Build a short ASCII kebab suffix for readable share URLs (e.g. ``the-secret-history``)."""
    raw = str(title or "").strip().lower()
    if not raw:
        return ""
    ascii_only = raw.encode("ascii", "ignore").decode("ascii")
    kebab = _NON_KEBAB_RE.sub("-", ascii_only).strip("-")
    if len(kebab) <= max_len:
        return kebab
    clipped = kebab[:max_len].rstrip("-")
    if "-" in clipped:
        clipped = clipped.rsplit("-", 1)[0] or clipped
    return clipped


def build_public_share_url(public_origin: str, slug: str, title_slug: str = "") -> str:
    """Compose ``https://public.<domain>/s/<slug>[-<title_slug>]``."""
    base = str(public_origin or "").strip().rstrip("/")
    clean_slug = str(slug or "").strip().lower()
    suffix = f"-{title_slug.strip('-')}" if title_slug.strip("-") else ""
    return f"{base}/s/{clean_slug}{suffix}"


def _sanitize_https_url(raw: Any, *, max_len: int = 800) -> str:
    cleaned = sanitize_http_url(raw, max_len=max_len)
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return ""
    return cleaned


def _sanitize_hex(raw: Any, fallback: str) -> str:
    val = str(raw or "").strip()
    return val if _HEX_COLOR_RE.match(val) else fallback


def load_suite_share_branding(root_dir: Path | str | None = None) -> tuple[str, str]:
    """Read ``(suite_name, repo_url)`` from ``catalog.json`` with safe Mechadomo defaults."""
    import json

    root = (
        Path(root_dir).expanduser().resolve()
        if root_dir is not None
        else (find_monorepo_root(Path.cwd()) or find_monorepo_root(Path(__file__)))
    )
    if root is None:
        return DEFAULT_SUITE_NAME, DEFAULT_REPO_URL
    cat_path = root / "catalog.json"
    if not cat_path.is_file():
        return DEFAULT_SUITE_NAME, DEFAULT_REPO_URL
    try:
        parsed = json.loads(cat_path.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict):
            return DEFAULT_SUITE_NAME, DEFAULT_REPO_URL
        suite_name = " ".join(str(parsed.get("suite_name") or "").split())[:48] or DEFAULT_SUITE_NAME
        repo_url = _sanitize_https_url(parsed.get("repo_url")) or DEFAULT_REPO_URL
        return suite_name, repo_url
    except (OSError, ValueError, TypeError):
        return DEFAULT_SUITE_NAME, DEFAULT_REPO_URL


class ShareClientError(Exception):
    """Raised when publishing or deleting a public share on the Cloudflare Worker fails."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class ShareFact:
    """Single key/value metadata row displayed on a public share card."""

    label: str
    value: str


@dataclass(frozen=True)
class ShareAction:
    """Outbound link button rendered on a public share card (strictly ``https://``)."""

    label: str
    url: str
    primary: bool = False


@dataclass(frozen=True)
class ShareOptions:
    """Per-share privacy and attribution options chosen in the Share modal."""

    include_rating: bool = False
    personal_note: str = ""
    include_byline: bool = False
    shared_by: str = ""
    expires_in_days: int | None = None


@dataclass(frozen=True)
class SharePreview:
    """Private modal preview defaults returned by ``GET /api/shares/item/{type}/{id}``."""

    item_type: str
    item_id: str
    title: str
    subtitle: str = ""
    badge: str = ""
    rating: str = ""
    notes: str = ""


@dataclass(frozen=True)
class ShareCard:
    """App-agnostic public share card payload (schema v1)."""

    kind: str
    badge: str
    title: str
    subtitle: str = ""
    image_url: str = ""
    image_alt: str = ""
    meta_pills: tuple[str, ...] = ()
    facts: tuple[ShareFact, ...] = ()
    description: str = ""
    personal_note: str = ""
    shared_by: str = ""
    actions: tuple[ShareAction, ...] = ()
    title_slug: str = ""
    rating: str = ""


def serialize_share_card(
    card: ShareCard,
    *,
    slug: str,
    app_key: str,
    app_name: str,
    suite_name: str = DEFAULT_SUITE_NAME,
    repo_url: str = DEFAULT_REPO_URL,
    accent: Mapping[str, str] | None = None,
    created_at: str = "",
    updated_at: str = "",
    expires_at: str = "",
) -> dict[str, Any]:
    """Serialize and sanitize a ``ShareCard`` into the strict Worker KV ``ShareCardV1`` envelope."""
    clean_slug = str(slug or "").strip().lower()
    if not _SLUG_RE.match(clean_slug):
        raise ValueError(f"Invalid share slug: {slug!r}")

    clean_title = " ".join(str(card.title or "").split())[:MAX_TITLE_LEN]
    if not clean_title:
        raise ValueError("Share card requires a non-empty title.")

    clean_kind = str(card.kind or "item").strip().lower()
    if clean_kind not in {"book", "movie", "place", "event", "item"}:
        clean_kind = "item"

    clean_badge = " ".join(str(card.badge or app_name or "Shared").split())[:MAX_BADGE_LEN]
    clean_subtitle = " ".join(str(card.subtitle or "").split())[:MAX_SUBTITLE_LEN]
    clean_title_slug = slugify_title(card.title_slug or clean_title)

    accent_src = accent or get_app_accent(app_key) or {}
    clean_accent = {
        "light": _sanitize_hex(accent_src.get("light"), "#1e663b"),
        "dark": _sanitize_hex(accent_src.get("dark"), "#6ed494"),
        "fg_light": _sanitize_hex(accent_src.get("fg_light"), "#ffffff"),
        "fg_dark": _sanitize_hex(accent_src.get("fg_dark"), "#072413"),
    }

    clean_pills: list[str] = []
    seen_pills: set[str] = set()
    for raw_pill in card.meta_pills:
        p = " ".join(str(raw_pill or "").split())[:MAX_META_PILL_LEN]
        if p and p.casefold() not in seen_pills:
            seen_pills.add(p.casefold())
            clean_pills.append(p)
            if len(clean_pills) >= MAX_META_PILLS:
                break

    clean_facts: list[dict[str, str]] = []
    for fact in card.facts:
        lbl = " ".join(str(fact.label or "").split())[:MAX_FACT_LABEL_LEN]
        val = " ".join(str(fact.value or "").split())[:MAX_FACT_VALUE_LEN]
        if lbl and val:
            clean_facts.append({"label": lbl, "value": val})
            if len(clean_facts) >= MAX_FACTS:
                break

    clean_actions: list[dict[str, Any]] = []
    for action in card.actions:
        lbl = " ".join(str(action.label or "").split())[:MAX_ACTION_LABEL_LEN]
        safe_url = _sanitize_https_url(action.url)
        if lbl and safe_url:
            entry: dict[str, Any] = {"label": lbl, "url": safe_url}
            if action.primary:
                entry["primary"] = True
            clean_actions.append(entry)
            if len(clean_actions) >= MAX_ACTIONS:
                break

    clean_desc = str(card.description or "").strip()[:MAX_DESCRIPTION_LEN]
    clean_note = str(card.personal_note or "").strip()[:MAX_PERSONAL_NOTE_LEN]
    clean_by = normalize_share_name(card.shared_by, strict=False)
    clean_img = _sanitize_https_url(card.image_url)
    clean_img_alt = " ".join(str(card.image_alt or clean_title).split())[:140] if clean_img else ""
    clean_rating = " ".join(str(card.rating or "").split())[:24]

    now = _utc_now_iso()
    payload: dict[str, Any] = {
        "schema_version": SHARE_SCHEMA_VERSION,
        "slug": clean_slug,
        "app_key": str(app_key or "").strip().lower()[:32],
        "app_name": " ".join(str(app_name or app_key or "App").split())[:48],
        "suite_name": " ".join(str(suite_name or DEFAULT_SUITE_NAME).split())[:48],
        "repo_url": _sanitize_https_url(repo_url) or DEFAULT_REPO_URL,
        "accent": clean_accent,
        "kind": clean_kind,
        "badge": clean_badge,
        "title": clean_title,
        "created_at": created_at or now,
        "updated_at": updated_at or now,
    }
    if clean_title_slug:
        payload["title_slug"] = clean_title_slug
    if clean_subtitle:
        payload["subtitle"] = clean_subtitle
    if clean_rating:
        payload["rating"] = clean_rating
    if clean_img:
        payload["image_url"] = clean_img
        payload["image_alt"] = clean_img_alt
    if clean_pills:
        payload["meta_pills"] = clean_pills
    if clean_facts:
        payload["facts"] = clean_facts
    if clean_desc:
        payload["description"] = clean_desc
    if clean_note:
        payload["personal_note"] = clean_note
    if clean_by:
        payload["shared_by"] = clean_by
    if clean_actions:
        payload["actions"] = clean_actions
    if expires_at:
        payload["expires_at"] = expires_at
    return payload


def _extract_error(resp: requests.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            val = data.get("error") or data.get("detail") or data.get("message")
            if val:
                return str(val)[:240]
    except ValueError:
        pass
    return (resp.text or "").strip()[:240]


class WorkerShareClient:
    """HTTP client publishing/deleting sanitized ``ShareCardV1`` snapshots on the Cloudflare Worker."""

    def __init__(
        self,
        settings: Any,
        *,
        app_key: str,
        timeout: float = SHARE_TIMEOUT_SECONDS,
    ) -> None:
        self.settings = settings
        self.app_key = str(app_key or "").strip().lower()
        self.timeout = float(timeout)

    @property
    def base_url(self) -> str:
        eff = str(getattr(self.settings, "effective_share_worker_url", "") or "").strip().rstrip("/")
        if eff:
            return eff
        raw = str(getattr(self.settings, "share_worker_url", "") or "").strip().rstrip("/")
        return raw

    @property
    def public_origin(self) -> str:
        eff = str(getattr(self.settings, "effective_share_public_origin", "") or "").strip().rstrip("/")
        if eff:
            return eff
        raw = str(getattr(self.settings, "share_public_origin", "") or "").strip().rstrip("/")
        return raw or self.base_url

    @property
    def token(self) -> str:
        return str(getattr(self.settings, "share_api_token", "") or "").strip()

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.public_origin and self.token)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "mechadomo-shares/1.0",
        }

    def _require_configured(self) -> None:
        if not self.configured:
            raise ShareClientError(
                "Public sharing is not configured on this app. Run ./setup.sh share-setup.",
                status_code=503,
            )

    def publish_share(self, slug: str, card_payload: Mapping[str, Any]) -> dict[str, Any]:
        """PUT a sanitized ``ShareCardV1`` payload to ``/_toolbox/shares/<slug>``."""
        self._require_configured()
        url = f"{self.base_url}/_toolbox/shares/{slug}"
        try:
            resp = requests.put(
                url,
                headers=self._headers(),
                json=dict(card_payload),
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            logger.warning("Share publish failed for %s/%s: %s", self.app_key, slug, exc)
            raise ShareClientError(
                "Could not reach public share service.",
                status_code=502,
            ) from exc

        if not resp.ok:
            detail = _extract_error(resp)
            raise ShareClientError(
                detail or f"Share publish failed (HTTP {resp.status_code}).",
                status_code=resp.status_code if resp.status_code in {400, 401, 403, 413, 503} else 502,
            )
        try:
            data = resp.json()
            return data if isinstance(data, dict) else {"ok": True, "slug": slug}
        except ValueError:
            return {"ok": True, "slug": slug}

    def delete_share(self, slug: str) -> bool:
        """DELETE ``/_toolbox/shares/<slug>`` from Worker KV (treats remote 404 as already deleted)."""
        if not self.configured or not slug:
            return False
        url = f"{self.base_url}/_toolbox/shares/{slug}"
        try:
            resp = requests.delete(
                url,
                headers=self._headers(),
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            logger.warning("Share revoke failed for %s/%s: %s", self.app_key, slug, exc)
            raise ShareClientError(
                "Could not reach public share service to revoke link.",
                status_code=502,
            ) from exc
        if resp.status_code == 404 or resp.ok:
            return True
        detail = _extract_error(resp)
        raise ShareClientError(
            detail or f"Share revoke failed (HTTP {resp.status_code}).",
            status_code=resp.status_code if resp.status_code in {400, 401, 403, 503} else 502,
        )


def build_share_schema_sql(owner_col: str = "user_email") -> str:
    """Return idempotent SQLite DDL for the ``public_shares`` table."""
    col = (owner_col or "user_email").strip()
    if not _IDENT_RE.match(col):
        raise ValueError(f"Invalid share owner column: {owner_col!r}")
    return f"""
CREATE TABLE IF NOT EXISTS public_shares (
    slug TEXT PRIMARY KEY,
    title_slug TEXT NOT NULL DEFAULT '',
    {col} TEXT NOT NULL,
    item_type TEXT NOT NULL,
    item_id TEXT NOT NULL,
    title TEXT NOT NULL,
    public_url TEXT NOT NULL,
    include_rating INTEGER NOT NULL DEFAULT 0,
    personal_note TEXT NOT NULL DEFAULT '',
    include_byline INTEGER NOT NULL DEFAULT 0,
    shared_by TEXT NOT NULL DEFAULT '',
    expires_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_public_shares_owner_item
    ON public_shares({col}, item_type, item_id);

CREATE INDEX IF NOT EXISTS idx_public_shares_owner_updated
    ON public_shares({col}, updated_at DESC);
""".strip()


class ShareStoreMixin:
    """Reusable SQLite mixin for ``public_shares`` tracking inside any Mechadomo app DB."""

    share_owner_col: str = "user_email"

    if TYPE_CHECKING:

        def _connect(self) -> AbstractContextManager[Any]: ...

        def connect(self) -> AbstractContextManager[Any]: ...

        def transaction(self) -> AbstractContextManager[Any]: ...

    def _share_col(self) -> str:
        col = (getattr(self, "share_owner_col", "user_email") or "user_email").strip()
        if not _IDENT_RE.match(col):
            raise ValueError(f"Invalid share_owner_col: {col!r}")
        return col

    def _norm_share_owner(self, owner: str) -> str:
        clean = str(owner or "").strip()
        if self._share_col() == "user_email":
            clean = clean.lower()
        if not clean:
            raise ValueError("Share store owner key is required.")
        return clean

    def _share_conn(self) -> AbstractContextManager[Any]:
        connect_fn = getattr(self, "_connect", None)
        if callable(connect_fn):
            return connect_fn()
        return self.connect()

    def _share_tx(self) -> AbstractContextManager[Any]:
        tx_fn = getattr(self, "transaction", None)
        if callable(tx_fn):
            return tx_fn()
        return self._share_conn()

    def ensure_share_schema(self) -> None:
        """Idempotently ensure ``public_shares`` exists on the app's SQLite DB."""
        ddl = build_share_schema_sql(self._share_col())
        with self._share_tx() as conn:
            conn.executescript(ddl)

    def _row_to_share(self, row: Any) -> dict[str, Any]:
        col = self._share_col()
        expires_at = str(row["expires_at"] or "")
        return {
            "slug": str(row["slug"]),
            "title_slug": str(row["title_slug"] or ""),
            col: str(row[col]),
            "item_type": str(row["item_type"]),
            "item_id": str(row["item_id"]),
            "title": str(row["title"]),
            "public_url": str(row["public_url"]),
            "include_rating": bool(row["include_rating"]),
            "personal_note": str(row["personal_note"] or ""),
            "include_byline": bool(row["include_byline"]),
            "shared_by": str(row["shared_by"] or ""),
            "expires_at": expires_at,
            "is_expired": _is_expired(expires_at),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def list_public_shares(self, owner: str, *, include_expired: bool = False) -> list[dict[str, Any]]:
        col = self._share_col()
        norm = self._norm_share_owner(owner)
        with self._share_conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM public_shares WHERE {col} = ? ORDER BY updated_at DESC",
                (norm,),
            ).fetchall()
        items = [self._row_to_share(r) for r in rows]
        if include_expired:
            return items
        expired_slugs = [it["slug"] for it in items if it["is_expired"]]
        if expired_slugs:
            with self._share_tx() as conn:
                conn.executemany(
                    f"DELETE FROM public_shares WHERE {col} = ? AND slug = ?",
                    [(norm, s) for s in expired_slugs],
                )
        return [it for it in items if not it["is_expired"]]

    def get_public_share_by_item(
        self,
        owner: str,
        item_type: str,
        item_id: str,
    ) -> dict[str, Any] | None:
        col = self._share_col()
        norm = self._norm_share_owner(owner)
        with self._share_conn() as conn:
            row = conn.execute(
                f"SELECT * FROM public_shares WHERE {col} = ? AND item_type = ? AND item_id = ?",
                (norm, str(item_type).strip().lower(), str(item_id).strip()),
            ).fetchone()
        if row is None:
            return None
        rec = self._row_to_share(row)
        if rec["is_expired"]:
            self.delete_public_share(norm, slug=rec["slug"])
            return None
        return rec

    def get_public_share_by_slug(self, owner: str, slug: str) -> dict[str, Any] | None:
        col = self._share_col()
        norm = self._norm_share_owner(owner)
        with self._share_conn() as conn:
            row = conn.execute(
                f"SELECT * FROM public_shares WHERE {col} = ? AND slug = ?",
                (norm, str(slug).strip().lower()),
            ).fetchone()
        return self._row_to_share(row) if row is not None else None

    def upsert_public_share(
        self,
        owner: str,
        *,
        slug: str,
        title_slug: str,
        item_type: str,
        item_id: str,
        title: str,
        public_url: str,
        include_rating: bool,
        personal_note: str,
        include_byline: bool,
        shared_by: str,
        expires_at: str,
        created_at: str = "",
        updated_at: str = "",
    ) -> dict[str, Any]:
        col = self._share_col()
        norm = self._norm_share_owner(owner)
        now = _utc_now_iso()
        c_at = created_at or now
        u_at = updated_at or now
        norm_type = str(item_type).strip().lower()
        norm_id = str(item_id).strip()
        norm_slug = str(slug).strip().lower()

        with self._share_tx() as conn:
            conn.execute(
                f"""
                INSERT INTO public_shares (
                    slug, title_slug, {col}, item_type, item_id, title, public_url,
                    include_rating, personal_note, include_byline, shared_by,
                    expires_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT({col}, item_type, item_id) DO UPDATE SET
                    slug = excluded.slug,
                    title_slug = excluded.title_slug,
                    title = excluded.title,
                    public_url = excluded.public_url,
                    include_rating = excluded.include_rating,
                    personal_note = excluded.personal_note,
                    include_byline = excluded.include_byline,
                    shared_by = excluded.shared_by,
                    expires_at = excluded.expires_at,
                    updated_at = excluded.updated_at
                """,
                (
                    norm_slug,
                    title_slug,
                    norm,
                    norm_type,
                    norm_id,
                    title[:MAX_TITLE_LEN],
                    public_url,
                    1 if include_rating else 0,
                    personal_note[:MAX_PERSONAL_NOTE_LEN],
                    1 if include_byline else 0,
                    shared_by[:40],
                    expires_at,
                    c_at,
                    u_at,
                ),
            )
            row = conn.execute(
                f"SELECT * FROM public_shares WHERE {col} = ? AND item_type = ? AND item_id = ?",
                (norm, norm_type, norm_id),
            ).fetchone()
        return self._row_to_share(row)

    def delete_public_share(
        self,
        owner: str,
        *,
        slug: str = "",
        item_type: str = "",
        item_id: str = "",
    ) -> list[str]:
        col = self._share_col()
        norm = self._norm_share_owner(owner)
        with self._share_tx() as conn:
            if slug.strip():
                rows = conn.execute(
                    f"SELECT slug FROM public_shares WHERE {col} = ? AND slug = ?",
                    (norm, slug.strip().lower()),
                ).fetchall()
                conn.execute(
                    f"DELETE FROM public_shares WHERE {col} = ? AND slug = ?",
                    (norm, slug.strip().lower()),
                )
            elif item_type.strip() and item_id.strip():
                rows = conn.execute(
                    f"SELECT slug FROM public_shares WHERE {col} = ? AND item_type = ? AND item_id = ?",
                    (norm, item_type.strip().lower(), item_id.strip()),
                ).fetchall()
                conn.execute(
                    f"DELETE FROM public_shares WHERE {col} = ? AND item_type = ? AND item_id = ?",
                    (norm, item_type.strip().lower(), item_id.strip()),
                )
            else:
                return []
        return [str(r["slug"]) for r in rows]


class _PublishShareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_type: str
    item_id: str
    include_rating: bool = False
    personal_note: str = ""
    include_byline: bool = False
    expires_in_days: int | None = None


def revoke_item_share_best_effort(
    store_or_app: Any,
    share_client: Any,
    owner: str,
    item_type: str,
    item_id: str,
) -> bool:
    """Revoke any active public share when an app deletes the underlying item (never raises)."""
    try:
        fn = getattr(getattr(store_or_app, "state", None), "_share_revoke_item", None)
        if callable(fn):
            return bool(fn(owner, item_type, item_id))
        if not hasattr(store_or_app, "get_public_share_by_item"):
            return False
        existing = store_or_app.get_public_share_by_item(owner, item_type, item_id)
        if not existing:
            return False
        slug = str(existing["slug"])
        if share_client is not None and getattr(share_client, "configured", False):
            try:
                share_client.delete_share(slug)
            except ShareClientError as exc:
                logger.warning("Best-effort share revoke failed for %s: %s", slug, exc)
        store_or_app.delete_public_share(owner, slug=slug)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("Best-effort share revoke skipped for %s/%s: %s", item_type, item_id, exc)
        return False


def register_share_routes(
    app: FastAPI,
    *,
    settings: Any,
    get_current_user: Callable[..., Any],
    share_client: Any,
    store: Any,
    card_builders: Mapping[str, Callable[..., ShareCard | None]],
    preview_builders: Mapping[str, Callable[..., SharePreview | None]] | None = None,
    suite_prefs_db: SuitePrefsDB | None = None,
    user_key_fn: Callable[[Mapping[str, Any]], str] | None = None,
    root_dir: Path | str | None = None,
    prefix: str = "/api/shares",
) -> Callable[[Mapping[str, Any], Request], dict[str, Any]]:
    """Register reusable ``/api/shares/*`` routes and hook into ``register_settings_routes()``.

    Returns ``build_share_status(user, request)`` and binds ``app.state._share_status_builder``
    (matching ``register_push_routes()``).
    """
    if hasattr(store, "ensure_share_schema") and callable(store.ensure_share_schema):
        store.ensure_share_schema()

    if suite_prefs_db is not None:
        prefs_db: SuitePrefsDB | None = suite_prefs_db
    elif isinstance(getattr(app.state, "suite_prefs_db", None), SuitePrefsDB):
        prefs_db = app.state.suite_prefs_db
    else:
        prefs_db = SuitePrefsDB(resolve_settings_suite_prefs_db(settings))

    norm_builders: dict[str, Callable[..., ShareCard | None]] = {}
    for raw_type, builder in card_builders.items():
        clean_type = str(raw_type or "").strip().lower()
        if not _ITEM_TYPE_RE.match(clean_type):
            raise ValueError(f"Invalid share item_type: {raw_type!r}")
        norm_builders[clean_type] = builder

    norm_previews: dict[str, Callable[..., SharePreview | None]] = {}
    if preview_builders:
        for raw_type, pbuilder in preview_builders.items():
            clean_type = str(raw_type or "").strip().lower()
            if _ITEM_TYPE_RE.match(clean_type):
                norm_previews[clean_type] = pbuilder

    app_key = str(getattr(settings, "app_key", "") or "").strip().lower()
    app_name = str(getattr(settings, "app_name", "") or app_key.title())
    suite_name, repo_url = load_suite_share_branding(root_dir)
    app_accent = get_app_accent(app_key, root_dir=root_dir)

    user_dep = Depends(get_current_user)
    router = APIRouter(prefix=prefix, tags=["shares"])

    def _owner_key(user: Mapping[str, Any]) -> str:
        if user_key_fn is not None:
            return str(user_key_fn(user)).strip()
        return str(user["email"]).strip().lower()

    def _read_share_name(user: Mapping[str, Any]) -> str:
        email = str(user.get("email") or "").strip().lower()
        if not email or prefs_db is None:
            return ""
        try:
            prefs = prefs_db.get_prefs(email)
            return normalize_share_name(prefs.get("share_name"), strict=False)
        except Exception:  # noqa: BLE001
            return ""

    def _reject_if_sample(user: Mapping[str, Any]) -> None:
        from toolbox_core.sample_workspace import is_sample_user

        if is_sample_user(user):
            raise HTTPException(
                status_code=403,
                detail="Public share links are disabled in Sample Workspace.",
            )

    def build_share_status(user: Mapping[str, Any], _request: Request | None = None) -> dict[str, Any]:
        from toolbox_core.sample_workspace import is_sample_user

        if is_sample_user(user):
            return {
                "supported": True,
                "configured": False,
                "sample_disabled": True,
                "public_origin": "",
                "share_name": "",
                "item_types": sorted(norm_builders.keys()),
                "shares_count": 0,
                "shares": [],
            }
        owner = _owner_key(user)
        shares = store.list_public_shares(owner)
        configured = bool(getattr(share_client, "configured", False))
        public_origin = str(getattr(share_client, "public_origin", "") or "")
        return {
            "supported": True,
            "configured": configured,
            "public_origin": public_origin if configured else "",
            "share_name": _read_share_name(user),
            "item_types": sorted(norm_builders.keys()),
            "shares_count": len(shares),
            "shares": shares,
        }

    def revoke_item_for_owner(owner: str, item_type: str, item_id: str) -> bool:
        existing = store.get_public_share_by_item(owner, item_type, item_id)
        if not existing:
            return False
        slug = str(existing["slug"])
        if getattr(share_client, "configured", False):
            try:
                share_client.delete_share(slug)
            except ShareClientError as exc:
                logger.warning("Share revoke failed during item delete (%s): %s", slug, exc)
        store.delete_public_share(owner, slug=slug)
        return True

    @router.get("/settings")
    def get_share_settings(request: Request, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        return build_share_status(user, request)

    @router.get("/item/{item_type}/{item_id}")
    def get_item_share(
        item_type: str,
        item_id: str,
        request: Request,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        norm_type = item_type.strip().lower()
        clean_id = item_id.strip()
        if norm_type not in norm_builders:
            raise HTTPException(status_code=400, detail=f"Unsupported share type: {item_type!r}.")

        owner = _owner_key(user)
        preview: SharePreview | None = None
        if norm_type in norm_previews:
            preview = _invoke_cb(
                norm_previews[norm_type],
                user,
                clean_id,
                user=user,
                item_id=clean_id,
                item_type=norm_type,
                request=request,
            )
            if preview is None:
                raise HTTPException(status_code=404, detail="Item not found.")
        else:
            # Probe via card builder with default options to confirm item existence & ownership.
            probe = _invoke_cb(
                norm_builders[norm_type],
                user,
                clean_id,
                ShareOptions(),
                user=user,
                item_id=clean_id,
                item_type=norm_type,
                options=ShareOptions(),
                request=request,
            )
            if probe is None:
                raise HTTPException(status_code=404, detail="Item not found.")
            preview = SharePreview(
                item_type=norm_type,
                item_id=clean_id,
                title=probe.title,
                subtitle=probe.subtitle,
                badge=probe.badge,
                rating=probe.rating,
            )

        from toolbox_core.sample_workspace import is_sample_user

        sample_disabled = is_sample_user(user)
        existing = None if sample_disabled else store.get_public_share_by_item(owner, norm_type, clean_id)
        configured = False if sample_disabled else bool(getattr(share_client, "configured", False))
        return {
            "configured": configured,
            "sample_disabled": sample_disabled,
            "public_origin": str(getattr(share_client, "public_origin", "") or "")
            if configured
            else "",
            "share_name": "" if sample_disabled else _read_share_name(user),
            "preview": {
                "item_type": preview.item_type,
                "item_id": preview.item_id,
                "title": preview.title,
                "subtitle": preview.subtitle,
                "badge": preview.badge,
                "rating": preview.rating,
                "notes": preview.notes,
            },
            "share": existing,
        }

    @router.post("")
    def publish_item_share(
        req: _PublishShareRequest,
        request: Request,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        _reject_if_sample(user)
        norm_type = req.item_type.strip().lower()
        clean_id = req.item_id.strip()
        if norm_type not in norm_builders:
            raise HTTPException(status_code=400, detail=f"Unsupported share type: {req.item_type!r}.")
        if not clean_id:
            raise HTTPException(status_code=400, detail="item_id is required.")

        clean_note = str(req.personal_note or "").strip()
        if len(clean_note) > MAX_PERSONAL_NOTE_LEN:
            raise HTTPException(
                status_code=400,
                detail=f"Note must be at most {MAX_PERSONAL_NOTE_LEN} characters.",
            )

        expires_days = req.expires_in_days
        expires_at = ""
        if expires_days is not None:
            if not isinstance(expires_days, int) or expires_days < 1 or expires_days > MAX_EXPIRY_DAYS:
                raise HTTPException(
                    status_code=400,
                    detail=f"expires_in_days must be between 1 and {MAX_EXPIRY_DAYS}.",
                )
            expires_at = (_utc_now() + timedelta(days=expires_days)).strftime("%Y-%m-%dT%H:%M:%SZ")

        share_name = _read_share_name(user)
        effective_byline = share_name if (req.include_byline and share_name) else ""

        options = ShareOptions(
            include_rating=bool(req.include_rating),
            personal_note=clean_note,
            include_byline=bool(effective_byline),
            shared_by=effective_byline,
            expires_in_days=expires_days,
        )

        owner = _owner_key(user)
        existing = store.get_public_share_by_item(owner, norm_type, clean_id)
        slug = str(existing["slug"]) if existing else generate_share_slug()
        created_at = str(existing["created_at"]) if existing else _utc_now_iso()
        updated_at = _utc_now_iso()

        card = _invoke_cb(
            norm_builders[norm_type],
            user,
            clean_id,
            options,
            user=user,
            item_id=clean_id,
            item_type=norm_type,
            options=options,
            slug=slug,
            request=request,
        )
        if card is None:
            raise HTTPException(status_code=404, detail="Item not found.")

        payload = serialize_share_card(
            card,
            slug=slug,
            app_key=app_key,
            app_name=app_name,
            suite_name=suite_name,
            repo_url=repo_url,
            accent=app_accent,
            created_at=created_at,
            updated_at=updated_at,
            expires_at=expires_at,
        )

        try:
            remote = share_client.publish_share(slug, payload)
        except ShareClientError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        public_origin = str(getattr(share_client, "public_origin", "") or "").rstrip("/")
        title_slug = str(payload.get("title_slug") or "")
        remote_url = str(remote.get("public_url") or "").strip() if isinstance(remote, Mapping) else ""
        public_url = (
            remote_url
            if _sanitize_https_url(remote_url)
            else build_public_share_url(public_origin, slug, title_slug)
        )

        record = store.upsert_public_share(
            owner,
            slug=slug,
            title_slug=title_slug,
            item_type=norm_type,
            item_id=clean_id,
            title=str(payload["title"]),
            public_url=public_url,
            include_rating=bool(options.include_rating and bool(payload.get("rating"))),
            personal_note=clean_note,
            include_byline=bool(effective_byline),
            shared_by=effective_byline,
            expires_at=expires_at,
            created_at=created_at,
            updated_at=updated_at,
        )
        return {
            "ok": True,
            "share": record,
            "public_url": public_url,
        }

    @router.delete("/{slug}")
    def revoke_share(slug: str, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        _reject_if_sample(user)
        clean_slug = slug.strip().lower()
        if not _SLUG_RE.match(clean_slug):
            raise HTTPException(status_code=400, detail="Invalid share link ID.")
        owner = _owner_key(user)
        existing = store.get_public_share_by_slug(owner, clean_slug)
        if existing is None:
            raise HTTPException(status_code=404, detail="Shared link not found.")
        try:
            share_client.delete_share(clean_slug)
        except ShareClientError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        store.delete_public_share(owner, slug=clean_slug)
        return {"ok": True, "slug": clean_slug}

    app.include_router(router)
    app.state._share_status_builder = build_share_status
    app.state._share_revoke_item = revoke_item_for_owner
    return build_share_status


__all__ = [
    "DEFAULT_REPO_URL",
    "DEFAULT_SUITE_NAME",
    "MAX_ACTIONS",
    "MAX_DESCRIPTION_LEN",
    "MAX_EXPIRY_DAYS",
    "MAX_FACTS",
    "MAX_META_PILLS",
    "MAX_PERSONAL_NOTE_LEN",
    "SHARE_SCHEMA_VERSION",
    "SHARE_TIMEOUT_SECONDS",
    "ShareAction",
    "ShareCard",
    "ShareClientError",
    "ShareFact",
    "ShareOptions",
    "SharePreview",
    "ShareStoreMixin",
    "WorkerShareClient",
    "build_public_share_url",
    "build_share_schema_sql",
    "generate_share_slug",
    "load_suite_share_branding",
    "register_share_routes",
    "revoke_item_share_best_effort",
    "serialize_share_card",
    "slugify_title",
]
