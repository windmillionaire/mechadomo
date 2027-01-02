"""Cross-app Memory bridge client, host-origin proxy routes, and shared AI card proposal."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field

from toolbox_core.bridges import derive_bridge_base_url, request_internal_bridge
from toolbox_core.gemini_extract import DEFAULT_MAX_MEDIA_BYTES
from toolbox_core.proposals import ProposalApplyResult, ProposalError
from toolbox_core.uploads import UploadError, parse_multipart_or_json

logger = logging.getLogger("toolbox_core.memory")

SAVE_MEMORY_CARD_ACTION = "save_memory_card"
MAX_MEMORY_PROPOSAL_CARDS = 15
DEFAULT_MEMORY_TIMEOUT = 8.0


class MemoryClientError(Exception):
    """Raised when communicating with the Memory loopback bridge fails."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


class MemoryCardCreate(BaseModel):
    deck: str = Field(default="General", min_length=1, max_length=80)
    card_type: Literal["basic", "cloze"] = "basic"
    front: str = Field(min_length=1, max_length=1200)
    back: str = Field(default="", max_length=2000)
    hint: str = Field(default="", max_length=300)
    notes: str = Field(default="", max_length=1200)
    tags: list[str] = Field(default_factory=list)
    svg_markup: str = Field(default="", max_length=120_000)
    tts_dialect: str = Field(default="", max_length=24)
    audio_first: bool = False
    audio_text: str = Field(default="", max_length=500)
    daily_new_limit: int | None = Field(default=None, ge=1, le=200)
    source_app: str = Field(default="", max_length=40)
    source_id: str = Field(default="", max_length=120)
    source_ref: dict[str, Any] = Field(default_factory=dict)
    source_label: str = Field(default="", max_length=180)
    source_url: str = Field(default="", max_length=600)
    source_media_id: str = Field(default="", max_length=120)
    media_side: Literal["front", "back"] = "front"
    dedupe_key: str = Field(default="", max_length=160)


class MemoryBulkCreateRequest(BaseModel):
    deck: str = Field(default="", max_length=80)
    daily_new_limit: int | None = Field(default=None, ge=1, le=200)
    tts_dialect: str = Field(default="", max_length=24)
    cards: list[MemoryCardCreate] = Field(default_factory=list, max_length=250)


class MemoryDraftRequest(BaseModel):
    source_text: str = Field(default="", max_length=8000)
    source_heading: str = Field(default="", max_length=240)
    deck_hint: str = Field(default="", max_length=80)


class SaveMemoryCardItem(BaseModel):
    front: str = Field(min_length=1, max_length=1200, description="Question, prompt, or cloze text")
    back: str = Field(default="", max_length=2000, description="Concise answer or explanation")
    hint: str = Field(default="", max_length=300, description="Optional brief memory cue")
    notes: str = Field(default="", max_length=1200, description="Optional extra context")
    card_type: Literal["basic", "cloze"] = Field(default="basic", description="'basic' or 'cloze'")
    tags: list[str] = Field(default_factory=list, description="Optional short tags")
    deck: str = Field(default="", max_length=80, description="Optional per-card deck override")
    tts_dialect: str = Field(default="", max_length=24, description="Optional BCP-47 dialect e.g. es-MX")
    audio_first: bool = Field(default=False, description="True for blind-listening audio-first cards")


class SaveMemoryCardPayload(BaseModel):
    deck: str = Field(default="General", max_length=80, description="Target deck name")
    front: str = Field(default="", max_length=1200, description="Single-card front text")
    back: str = Field(default="", max_length=2000, description="Single-card back text")
    hint: str = Field(default="", max_length=300, description="Single-card optional hint")
    notes: str = Field(default="", max_length=1200, description="Single-card optional notes")
    card_type: Literal["basic", "cloze"] = Field(default="basic")
    tags: list[str] = Field(default_factory=list)
    tts_dialect: str = Field(default="", max_length=24)
    audio_first: bool = False
    source_label: str = Field(default="", max_length=180)
    source_url: str = Field(default="", max_length=600)
    cards: list[SaveMemoryCardItem] = Field(
        default_factory=list,
        max_length=MAX_MEMORY_PROPOSAL_CARDS,
        description="Optional list of 1-15 cards when proposing multiple cards at once",
    )


def normalize_save_memory_cards(
    payload: SaveMemoryCardPayload,
    *,
    deck_override: str = "",
) -> list[dict[str, Any]]:
    """Normalize single-card or multi-card proposal payloads into a uniform card list."""
    base_deck = (deck_override or payload.deck or "General").strip()[:80] or "General"
    out: list[dict[str, Any]] = []
    if payload.cards:
        for item in payload.cards[:MAX_MEMORY_PROPOSAL_CARDS]:
            front = item.front.strip()
            back = item.back.strip()
            if not front:
                continue
            if item.card_type == "basic" and not back:
                continue
            deck_name = (deck_override or item.deck or base_deck).strip()[:80] or "General"
            out.append(
                {
                    "deck": deck_name,
                    "card_type": item.card_type,
                    "front": front,
                    "back": back,
                    "hint": item.hint.strip(),
                    "notes": item.notes.strip(),
                    "tags": [str(t).strip()[:40] for t in item.tags if str(t).strip()][:8],
                    "tts_dialect": (item.tts_dialect or payload.tts_dialect).strip()[:24],
                    "audio_first": bool(item.audio_first or payload.audio_first),
                    "source_label": payload.source_label.strip()[:180],
                    "source_url": payload.source_url.strip()[:600],
                }
            )
    elif payload.front.strip():
        front = payload.front.strip()
        back = payload.back.strip()
        if payload.card_type == "cloze" or back:
            out.append(
                {
                    "deck": base_deck,
                    "card_type": payload.card_type,
                    "front": front,
                    "back": back,
                    "hint": payload.hint.strip(),
                    "notes": payload.notes.strip(),
                    "tags": [str(t).strip()[:40] for t in payload.tags if str(t).strip()][:8],
                    "tts_dialect": payload.tts_dialect.strip()[:24],
                    "audio_first": bool(payload.audio_first),
                    "source_label": payload.source_label.strip()[:180],
                    "source_url": payload.source_url.strip()[:600],
                }
            )
    return out


def build_memory_proposal_instructions(
    fence_tag: str,
    *,
    existing_decks: Sequence[str] = (),
) -> str:
    """Compact shared-action prompt block injected when Memory bridge is active."""
    tag = (fence_tag or "proposal").strip()
    decks_line = ""
    clean_decks = [str(d).strip() for d in existing_decks if str(d).strip()][:20]
    if clean_decks:
        decks_line = f"- Existing Memory decks: {', '.join(clean_decks)}. Reuse a fitting deck when possible.\n"
    return (
        "## Shared Suite Tool: Memory (Spaced Repetition)\n\n"
        f"You can propose saving durable facts, rules, vocabulary, or concepts into the user's **Memory** spaced-repetition app using a fenced ```` ```{tag} ```` JSON block with `\"action\": \"save_memory_card\"`.\n"
        "- Only emit `save_memory_card` when the user asks to remember something or when a genuinely durable takeaway clearly benefits from spaced repetition.\n"
        f"{decks_line}"
        "- Single card fields: `deck`, `card_type` (`\"basic\"` or `\"cloze\"` using `{{c1::answer}}`), `front`, `back`, optional `hint`, `notes`, `tags`.\n"
        "- Multiple cards (up to 15): pass `deck` + `cards: [{front, back, hint?, card_type?, tags?}, ...]`.\n"
        "- Example:\n"
        f"```{tag}\n"
        '{"action":"save_memory_card","title":"Save card to Memory","summary":"Remember key rule","payload":{"deck":"General","card_type":"basic","front":"Question?","back":"Concise answer."}}\n'
        "```"
    )


class MemoryBridgeClient:
    """Loopback HTTP client talking to ``apps/memory`` internal bridge routes."""

    def __init__(
        self,
        *,
        settings: Any = None,
        bridge_url: str = "",
        bridge_token: str = "",
        timeout: float = DEFAULT_MEMORY_TIMEOUT,
    ) -> None:
        self.settings = settings
        self._explicit_url = (bridge_url or "").strip()
        self._explicit_token = (bridge_token or "").strip()
        self.timeout = float(timeout)

    @property
    def raw_bridge_url(self) -> str:
        if self._explicit_url:
            return self._explicit_url
        if self.settings is not None:
            return str(getattr(self.settings, "memory_bridge_url", "") or "").strip()
        return ""

    @property
    def base_url(self) -> str:
        return derive_bridge_base_url(self.raw_bridge_url)

    @property
    def token(self) -> str:
        if self._explicit_token:
            return self._explicit_token
        if self.settings is not None:
            return str(getattr(self.settings, "memory_bridge_token", "") or "").strip()
        return ""

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self.token)

    def resolve_public_origin(self) -> str:
        if self.settings is not None:
            eff = getattr(self.settings, "effective_memory_origin", "")
            if eff:
                return str(eff).strip().rstrip("/")
        return self.base_url

    def _endpoint(self, path: str) -> str:
        clean = "/" + path.lstrip("/")
        return f"{self.base_url}{clean}"

    def _check_response(
        self,
        status: int,
        payload: dict[str, Any] | None,
        *,
        fallback_msg: str,
    ) -> dict[str, Any]:
        if status == 0:
            raise MemoryClientError("Memory service is unreachable.", status_code=503)
        if status >= 400:
            detail = (
                str(payload.get("detail") or payload.get("error") or "").strip()
                if isinstance(payload, dict)
                else ""
            )
            raise MemoryClientError(
                detail or f"{fallback_msg} (HTTP {status}).",
                status_code=status if 400 <= status < 500 else 502,
            )
        return payload if isinstance(payload, dict) else {}

    def list_decks(self, email: str) -> list[dict[str, Any]]:
        if not self.is_configured:
            return []
        status, payload = request_internal_bridge(
            "GET",
            self._endpoint("/internal/memory/decks"),
            self.token,
            params={"email": email.strip().lower()},
            timeout=self.timeout,
        )
        if status != 200 or not isinstance(payload, dict):
            return []
        decks = payload.get("decks")
        return [dict(d) for d in decks if isinstance(d, Mapping)] if isinstance(decks, list) else []

    def list_deck_names(self, email: str) -> list[str]:
        return [str(d.get("name") or "").strip() for d in self.list_decks(email) if d.get("name")]

    def get_summary(self, email: str, *, source_app: str = "") -> dict[str, Any]:
        empty = {"due_count": 0, "total_cards": 0, "by_source_id": {}, "by_deck": {}}
        if not self.is_configured:
            return empty
        params: dict[str, str] = {"email": email.strip().lower()}
        if source_app:
            params["source_app"] = source_app.strip().lower()
        status, payload = request_internal_bridge(
            "GET",
            self._endpoint("/internal/memory/summary"),
            self.token,
            params=params,
            timeout=min(self.timeout, 3.0),
        )
        if status != 200 or not isinstance(payload, dict):
            return empty
        return {
            "due_count": int(payload.get("due_count") or 0),
            "total_cards": int(payload.get("total_cards") or 0),
            "reviewed_today": int(payload.get("reviewed_today") or 0),
            "by_source_id": dict(payload.get("by_source_id") or {}),
            "by_deck": dict(payload.get("by_deck") or {}),
        }

    def list_source_cards(
        self,
        email: str,
        *,
        source_app: str,
        source_id: str = "",
    ) -> list[dict[str, Any]]:
        if not self.is_configured:
            return []
        params: dict[str, str] = {
            "email": email.strip().lower(),
            "source_app": source_app.strip().lower(),
        }
        if source_id:
            params["source_id"] = source_id.strip()
        status, payload = request_internal_bridge(
            "GET",
            self._endpoint("/internal/memory/cards"),
            self.token,
            params=params,
            timeout=min(self.timeout, 4.0),
        )
        if status != 200 or not isinstance(payload, dict):
            return []
        cards = payload.get("cards")
        return [dict(c) for c in cards if isinstance(c, Mapping)] if isinstance(cards, list) else []

    def get_context(self, email: str, *, source_app: str = "") -> dict[str, Any] | None:
        if not self.is_configured:
            return None
        params: dict[str, str] = {"email": email.strip().lower()}
        if source_app:
            params["source_app"] = source_app.strip().lower()
        status, payload = request_internal_bridge(
            "GET",
            self._endpoint("/internal/context"),
            self.token,
            params=params,
            timeout=min(self.timeout, 3.0),
        )
        return payload if status == 200 and isinstance(payload, dict) else None

    def create_card(
        self,
        email: str,
        card_payload: Mapping[str, Any],
        *,
        media_bytes: bytes | None = None,
        media_mime: str = "",
        media_filename: str = "",
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise MemoryClientError("Memory bridge is not configured.", status_code=503)
        body = {**dict(card_payload), "email": email.strip().lower()}
        if media_bytes:
            files = {
                "file": (
                    media_filename or "card-media.png",
                    media_bytes,
                    media_mime or "image/png",
                )
            }
            data = {"payload_json": json.dumps(body, ensure_ascii=False)}
            status, payload = request_internal_bridge(
                "POST",
                self._endpoint("/internal/memory/cards"),
                self.token,
                data=data,
                files=files,
                timeout=max(self.timeout, 12.0),
            )
        else:
            status, payload = request_internal_bridge(
                "POST",
                self._endpoint("/internal/memory/cards"),
                self.token,
                json_body=body,
                timeout=self.timeout,
            )
        res = self._check_response(status, payload, fallback_msg="Could not save card to Memory")
        card = res.get("card")
        return dict(card) if isinstance(card, Mapping) else res

    def create_cards_bulk(
        self,
        email: str,
        cards: Sequence[Mapping[str, Any]],
        *,
        deck: str = "",
        daily_new_limit: int | None = None,
        tts_dialect: str = "",
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise MemoryClientError("Memory bridge is not configured.", status_code=503)
        body: dict[str, Any] = {
            "email": email.strip().lower(),
            "cards": [dict(c) for c in cards],
        }
        if deck:
            body["deck"] = deck
        if daily_new_limit is not None:
            body["daily_new_limit"] = int(daily_new_limit)
        if tts_dialect:
            body["tts_dialect"] = tts_dialect
        status, payload = request_internal_bridge(
            "POST",
            self._endpoint("/internal/memory/cards/bulk"),
            self.token,
            json_body=body,
            timeout=max(self.timeout, 12.0),
        )
        return self._check_response(status, payload, fallback_msg="Could not save cards to Memory")

    def delete_card(self, email: str, card_id: str) -> bool:
        if not self.is_configured:
            raise MemoryClientError("Memory bridge is not configured.", status_code=503)
        clean_id = (card_id or "").strip()
        if not clean_id:
            return False
        status, payload = request_internal_bridge(
            "DELETE",
            self._endpoint(f"/internal/memory/cards/{clean_id}"),
            self.token,
            params={"email": email.strip().lower()},
            timeout=self.timeout,
        )
        if status == 404:
            return False
        res = self._check_response(status, payload, fallback_msg="Could not delete card from Memory")
        return bool(res.get("deleted", res.get("ok", True)))

    def update_deck(
        self,
        email: str,
        deck_name: str,
        *,
        daily_new_limit: int | None = None,
        tts_dialect: str | None = None,
    ) -> dict[str, Any] | None:
        if not self.is_configured:
            return None
        body: dict[str, Any] = {"email": email.strip().lower(), "name": deck_name.strip()}
        if daily_new_limit is not None:
            body["daily_new_limit"] = int(daily_new_limit)
        if tts_dialect is not None:
            body["tts_dialect"] = tts_dialect.strip()
        status, payload = request_internal_bridge(
            "PATCH",
            self._endpoint("/internal/memory/decks"),
            self.token,
            json_body=body,
            timeout=self.timeout,
        )
        if status != 200 or not isinstance(payload, dict):
            return None
        return dict(payload.get("deck") or payload)

    def draft_card(
        self,
        email: str,
        *,
        source_text: str,
        source_heading: str = "",
        deck_hint: str = "",
        source_app: str = "",
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise MemoryClientError("Memory bridge is not configured.", status_code=503)
        status, payload = request_internal_bridge(
            "POST",
            self._endpoint("/internal/memory/draft"),
            self.token,
            json_body={
                "email": email.strip().lower(),
                "source_text": source_text,
                "source_heading": source_heading,
                "deck_hint": deck_hint,
                "source_app": source_app,
            },
            timeout=max(self.timeout, 25.0),
        )
        return self._check_response(status, payload, fallback_msg="Could not draft flashcard")


def apply_save_memory_card(
    payload: SaveMemoryCardPayload,
    *,
    email: str,
    app_key: str,
    client: MemoryBridgeClient,
    deck_override: str = "",
    source_url: str = "",
) -> ProposalApplyResult:
    """Apply handler for the shared ``save_memory_card`` proposal action."""
    cards = normalize_save_memory_cards(payload, deck_override=deck_override)
    if not cards:
        raise ProposalError("Proposal does not contain a valid flashcard.", status_code=400)
    for item in cards:
        item["source_app"] = app_key
        if source_url and not item.get("source_url"):
            item["source_url"] = source_url

    try:
        if len(cards) == 1:
            created = client.create_card(email, cards[0])
            created_list = [created]
        else:
            res = client.create_cards_bulk(email, cards, deck=cards[0]["deck"])
            created_list = [dict(c) for c in (res.get("cards") or []) if isinstance(c, Mapping)]
    except MemoryClientError as exc:
        raise ProposalError(str(exc), status_code=exc.status_code) from exc

    card_ids = [str(c.get("id") or "") for c in created_list if c.get("id")]
    deck_label = str(cards[0].get("deck") or "General")
    if len(card_ids) == 1:
        summary = f'Saved card to Memory deck "{deck_label}".'
    else:
        summary = f'Saved {len(card_ids)} cards to Memory deck "{deck_label}".'
    return ProposalApplyResult(
        summary=summary,
        undo_payload={"memory_card_ids": card_ids, "deck": deck_label},
        data={
            "action": SAVE_MEMORY_CARD_ACTION,
            "deck": deck_label,
            "cards": created_list,
            "memory_origin": client.resolve_public_origin(),
        },
        refresh_hints=["memory"],
    )


def undo_save_memory_card(
    undo_payload: Mapping[str, Any],
    *,
    email: str,
    client: MemoryBridgeClient,
) -> ProposalApplyResult:
    """Compensating 10s Undo handler deleting cards created by ``save_memory_card``."""
    raw_ids = undo_payload.get("memory_card_ids")
    card_ids: list[str] = []
    if isinstance(raw_ids, list):
        card_ids = [str(cid).strip() for cid in raw_ids if str(cid).strip()]
    elif undo_payload.get("memory_card_id"):
        card_ids = [str(undo_payload["memory_card_id"]).strip()]
    if not card_ids:
        raise ProposalError("Undo snapshot is missing memory_card_ids.", status_code=400)

    deleted = 0
    try:
        for cid in card_ids:
            if client.delete_card(email, cid):
                deleted += 1
    except MemoryClientError as exc:
        raise ProposalError(str(exc), status_code=exc.status_code) from exc

    deck_label = str(undo_payload.get("deck") or "Memory")
    if deleted == 0:
        summary = "Card was already removed from Memory."
    elif deleted == 1:
        summary = f'Removed card from "{deck_label}".'
    else:
        summary = f'Removed {deleted} cards from "{deck_label}".'
    return ProposalApplyResult(
        summary=summary,
        data={"deleted": deleted, "memory_card_ids": card_ids},
        refresh_hints=["memory"],
    )


def _invoke_optional(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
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
    bound = {p.name for p in positional[: len(pos_args)]}
    kw_names = {
        p.name
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    call_kwargs = {
        k: v for k, v in kwargs.items() if k not in bound and (k in kw_names or has_var_kw)
    }
    return fn(*pos_args, **call_kwargs)


def register_memory_routes(
    app: FastAPI,
    *,
    settings: Any,
    get_current_user: Callable[..., Any],
    app_key: str,
    client: MemoryBridgeClient | None = None,
    draft_card_fn: Callable[..., Any] | None = None,
    resolve_media_fn: Callable[..., tuple[bytes, str, str] | None] | None = None,
) -> APIRouter:
    """Mount authenticated ``/api/memory/*`` host-origin proxy routes for any Mechadomo app.

    Idempotent: calling ``register_memory_routes`` again (for example, an explicit app call
    with ``resolve_media_fn`` or ``draft_card_fn`` after ``register_advisor_routes`` auto-mounted
    the baseline proxy) updates the live client and callback hooks on ``app.state`` without
    mounting duplicate FastAPI routes.
    """
    clean_app = (app_key or "").strip().lower()
    mem_client = client if client is not None else MemoryBridgeClient(settings=settings)
    app.state.memory_bridge_client = mem_client
    app.state.memory_origin_resolver = mem_client.resolve_public_origin
    app.state._memory_app_key = clean_app
    if draft_card_fn is not None:
        app.state._memory_draft_card_fn = draft_card_fn
    if resolve_media_fn is not None:
        app.state._memory_resolve_media_fn = resolve_media_fn

    existing_router = getattr(app.state, "_memory_router", None)
    if getattr(app.state, "_memory_routes_registered", False) and isinstance(existing_router, APIRouter):
        return existing_router

    app.state._memory_routes_registered = True
    router = APIRouter(prefix="/api/memory", tags=["memory-bridge"])
    app.state._memory_router = router
    user_dep = Depends(get_current_user)

    def _active_client() -> MemoryBridgeClient:
        attached = getattr(app.state, "memory_bridge_client", None)
        if attached is not None and hasattr(attached, "is_configured"):
            return attached
        return mem_client

    def _active_app_key() -> str:
        return str(getattr(app.state, "_memory_app_key", clean_app) or clean_app)

    def _require_configured() -> MemoryBridgeClient:
        active = _active_client()
        if not active.is_configured:
            raise HTTPException(status_code=503, detail="Memory bridge is not configured.")
        return active

    @router.get("/status")
    def memory_status(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        active = _active_client()
        return {
            "configured": active.is_configured,
            "memory_origin": active.resolve_public_origin() if active.is_configured else "",
            "sample_workspace": bool(user.get("is_sample_workspace")),
        }

    @router.get("/decks")
    def memory_decks(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        active = _active_client()
        if not active.is_configured:
            return {"configured": False, "decks": [], "memory_origin": ""}
        return {
            "configured": True,
            "decks": active.list_decks(user["email"]),
            "memory_origin": active.resolve_public_origin(),
        }

    @router.get("/summary")
    def memory_summary(
        source_app: str = Query(default=""),
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        active = _active_client()
        if not active.is_configured:
            return {
                "configured": False,
                "due_count": 0,
                "total_cards": 0,
                "by_source_id": {},
                "by_deck": {},
                "memory_origin": "",
            }
        summary = active.get_summary(user["email"], source_app=source_app or _active_app_key())
        return {
            "configured": True,
            "memory_origin": active.resolve_public_origin(),
            **summary,
        }

    @router.get("/refs")
    def memory_refs(
        source_id: str = Query(default=""),
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        active = _active_client()
        if not active.is_configured:
            return {"configured": False, "cards": [], "memory_origin": ""}
        cards = active.list_source_cards(
            user["email"],
            source_app=_active_app_key(),
            source_id=source_id,
        )
        return {
            "configured": True,
            "cards": cards,
            "memory_origin": active.resolve_public_origin(),
        }

    @router.post("/cards")
    async def memory_create_card(
        request: Request,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        active = _require_configured()
        content_type = (request.headers.get("content-type") or "").lower()
        media_bytes: bytes | None = None
        media_mime = ""
        media_filename = ""

        if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
            try:
                parsed = await parse_multipart_or_json(
                    request,
                    max_file_bytes=DEFAULT_MAX_MEDIA_BYTES,
                    max_files=1,
                )
            except UploadError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            raw_json_str = parsed.first_field("payload_json").strip()
            raw_data: dict[str, Any] = {}
            if raw_json_str:
                try:
                    loaded = json.loads(raw_json_str)
                    if isinstance(loaded, dict):
                        raw_data.update(loaded)
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail="Invalid payload_json.") from exc
            for k, vals in parsed.fields.items():
                if k == "payload_json" or not vals:
                    continue
                v = vals[0]
                if k in {"tags", "source_ref"} and v.strip():
                    try:
                        raw_data[k] = json.loads(v)
                    except ValueError:
                        if k == "tags":
                            raw_data[k] = [t.strip() for t in v.split(",") if t.strip()]
                elif k == "audio_first":
                    raw_data[k] = v.strip().lower() in {"1", "true", "yes", "on"}
                else:
                    raw_data[k] = v
            up = parsed.first_file()
            if up is not None:
                media_bytes = up.data
                media_mime = up.content_type
                media_filename = up.filename
        else:
            try:
                raw_body = await request.json()
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="Invalid JSON request body.") from exc
            if not isinstance(raw_body, dict):
                raise HTTPException(status_code=422, detail="Expected JSON object.")
            raw_data = dict(raw_body)

        try:
            body = MemoryCardCreate.model_validate(raw_data)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        if body.card_type == "basic" and not body.back.strip():
            raise HTTPException(status_code=400, detail="Basic cards require both front and back.")

        active_resolve_media = getattr(app.state, "_memory_resolve_media_fn", None)
        if not media_bytes and body.source_media_id and active_resolve_media is not None:
            resolved = await asyncio.to_thread(
                _invoke_optional,
                active_resolve_media,
                user,
                body.source_media_id,
                source_id=body.source_id,
            )
            if isinstance(resolved, tuple) and len(resolved) >= 2 and resolved[0]:
                media_bytes = resolved[0]
                media_mime = str(resolved[1] or "image/png")
                media_filename = str(resolved[2] if len(resolved) > 2 else "card-media.png")

        card_dict = body.model_dump()
        card_dict["source_app"] = _active_app_key()
        card_dict.pop("source_media_id", None)

        try:
            card = await asyncio.to_thread(
                active.create_card,
                user["email"],
                card_dict,
                media_bytes=media_bytes,
                media_mime=media_mime,
                media_filename=media_filename,
            )
        except MemoryClientError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        return {
            "ok": True,
            "card": card,
            "memory_origin": active.resolve_public_origin(),
        }

    @router.post("/cards/bulk")
    async def memory_create_cards_bulk(
        body: MemoryBulkCreateRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        active = _require_configured()
        if not body.cards:
            raise HTTPException(status_code=400, detail="Provide at least one card.")
        cur_app = _active_app_key()
        items: list[dict[str, Any]] = []
        for c in body.cards:
            d = c.model_dump()
            d["source_app"] = cur_app
            d.pop("source_media_id", None)
            if body.deck and d.get("deck") == "General":
                d["deck"] = body.deck
            items.append(d)
        try:
            res = await asyncio.to_thread(
                active.create_cards_bulk,
                user["email"],
                items,
                deck=body.deck,
                daily_new_limit=body.daily_new_limit,
                tts_dialect=body.tts_dialect,
            )
        except MemoryClientError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return {
            "ok": True,
            "memory_origin": active.resolve_public_origin(),
            **res,
        }

    @router.delete("/cards/{card_id}")
    async def memory_delete_card(
        card_id: str,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        active = _require_configured()
        try:
            deleted = await asyncio.to_thread(active.delete_card, user["email"], card_id)
        except MemoryClientError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return {"ok": True, "deleted": deleted}

    @router.post("/draft")
    async def memory_draft_card(
        body: MemoryDraftRequest,
        request: Request,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        active = _require_configured()
        if not body.source_text.strip() and not body.source_heading.strip():
            raise HTTPException(status_code=400, detail="Provide source text to draft a card.")
        active_draft_fn = getattr(app.state, "_memory_draft_card_fn", None)
        if active_draft_fn is not None:
            res = await asyncio.to_thread(
                _invoke_optional,
                active_draft_fn,
                user,
                body,
                request=request,
            )
            if isinstance(res, Mapping):
                return dict(res)
        try:
            return await asyncio.to_thread(
                active.draft_card,
                user["email"],
                source_text=body.source_text,
                source_heading=body.source_heading,
                deck_hint=body.deck_hint,
                source_app=_active_app_key(),
            )
        except MemoryClientError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    app.include_router(router)
    return router
