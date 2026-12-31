"""Canonical Proposal Envelope v1, declarative action registry, extraction, and 10s Undo."""

from __future__ import annotations

import inspect
import json
import re
import secrets
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

PROPOSAL_SCHEMA_VERSION = 1
DEFAULT_UNDO_WINDOW_SECONDS = 10.0
VALID_PROPOSAL_STATUSES = frozenset({"pending", "applied", "dismissed", "undone", "failed"})
LEGACY_ACTION_KEYS = ("proposal_type", "action_type", "kind", "type")

ProposalStatus = Literal["pending", "applied", "dismissed", "undone", "failed"]
_PROPOSAL_STATUS_MAP: dict[str, ProposalStatus] = {
    "pending": "pending",
    "applied": "applied",
    "dismissed": "dismissed",
    "undone": "undone",
    "failed": "failed",
    "reverted": "undone",
}

_ENVELOPE_KNOWN_KEYS = frozenset(
    {
        "id",
        "title",
        "action",
        "summary",
        "payload",
        "undo_payload",
        "status",
        "applied_at",
        "meta",
        *LEGACY_ACTION_KEYS,
    }
)
_FALLBACK_TITLE_PAYLOAD_KEYS = ("title", "name", "label", "merchant", "pattern", "symbol", "topic")


class ProposalError(ValueError):
    """Raised when proposal validation, dispatch, or state transition fails."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = int(status_code)


class ProposalUndoExpiredError(ProposalError):
    """Raised when an applied proposal's compensating Undo window has elapsed."""

    def __init__(self, message: str = "Undo window has expired for this proposal.") -> None:
        super().__init__(message, status_code=409)


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    clean = raw.strip()
    if not clean:
        return None
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(clean)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _humanize_action(action: str) -> str:
    cleaned = re.sub(r"[_\-]+", " ", (action or "").strip())
    return " ".join(part.capitalize() for part in cleaned.split()) or "Proposal"


def _synthesize_title(action: str, summary: str, payload: Mapping[str, Any]) -> str:
    human_action = _humanize_action(action)
    for key in _FALLBACK_TITLE_PAYLOAD_KEYS:
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            candidate = f"{human_action}: {val.strip()}"
            return candidate[:117].rstrip() + "..." if len(candidate) > 120 else candidate

    clean_summary = " ".join((summary or "").split())
    if clean_summary:
        first_sentence = re.split(r"(?<=[.!?])\s+", clean_summary, maxsplit=1)[0].strip()
        base = first_sentence or clean_summary
        if len(base) <= 100:
            return base
        return base[:97].rstrip() + "..."

    return human_action


class ProposalEnvelope(BaseModel):
    """Canonical Proposal Envelope v1 shared across all Personal Toolbox Advisor apps."""

    id: str = Field(default_factory=lambda: f"prop_{secrets.token_hex(8)}")
    title: str = Field(min_length=1, max_length=160)
    action: str = Field(min_length=1, max_length=120)
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    undo_payload: dict[str, Any] | None = None
    status: ProposalStatus = "pending"
    applied_at: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump()

    @classmethod
    def from_raw(cls, raw: Mapping[str, Any] | ProposalEnvelope) -> ProposalEnvelope:
        if isinstance(raw, cls):
            return raw.model_copy(deep=True)
        normalized = normalize_proposal(raw)
        return cls.model_validate(normalized)


def normalize_proposal(raw: Mapping[str, Any] | ProposalEnvelope) -> dict[str, Any]:
    """Normalize a raw or legacy proposal object into Canonical Proposal Envelope v1.

    - Transparently aliases legacy discriminator keys (``proposal_type``, ``action_type``,
      ``kind``, ``type``) to canonical ``action``.
    - Synthesizes a clean fallback ``title`` whenever an LLM omits it (keeping
      ``StreamingProposalSanitizer._TITLE_RE`` and UI cards consistent everywhere).
    - Validates envelope shape cleanly and returns a JSON-serializable ``dict``.
    """
    if isinstance(raw, ProposalEnvelope):
        return raw.model_dump()
    if not isinstance(raw, Mapping):
        raise ProposalError("Proposal must be a JSON object.")

    data = dict(raw)
    action_raw = data.get("action")
    if not (isinstance(action_raw, str) and action_raw.strip()):
        for legacy_key in LEGACY_ACTION_KEYS:
            candidate = data.get(legacy_key)
            if isinstance(candidate, str) and candidate.strip():
                action_raw = candidate
                break

    if not isinstance(action_raw, str) or not action_raw.strip():
        raise ProposalError("Proposal is missing required 'action' field.")
    action = action_raw.strip()

    raw_payload = data.get("payload")
    if raw_payload is None:
        payload: dict[str, Any] = {}
    elif isinstance(raw_payload, Mapping):
        payload = dict(raw_payload)
    else:
        raise ProposalError("Proposal 'payload' must be an object.")

    raw_undo = data.get("undo_payload")
    if raw_undo is None:
        undo_payload: dict[str, Any] | None = None
    elif isinstance(raw_undo, Mapping):
        undo_payload = dict(raw_undo)
    else:
        raise ProposalError("Proposal 'undo_payload' must be an object or null.")

    summary = str(data.get("summary") or "").strip()

    raw_title = data.get("title")
    if isinstance(raw_title, str) and raw_title.strip():
        title = " ".join(raw_title.split())[:160]
    else:
        title = _synthesize_title(action, summary, payload)

    raw_id = data.get("id")
    prop_id = str(raw_id).strip() if isinstance(raw_id, str) and raw_id.strip() else f"prop_{secrets.token_hex(8)}"

    raw_status = str(data.get("status") or "pending").strip().lower()
    status = _PROPOSAL_STATUS_MAP.get(raw_status)
    if status is None:
        raise ProposalError(
            f"Invalid proposal status {raw_status!r} (valid: {', '.join(sorted(VALID_PROPOSAL_STATUSES))})."
        )

    applied_at_raw = data.get("applied_at")
    applied_at = str(applied_at_raw).strip() if isinstance(applied_at_raw, str) and applied_at_raw.strip() else None

    raw_meta = data.get("meta")
    if raw_meta is None:
        meta: dict[str, Any] = {}
    elif isinstance(raw_meta, Mapping):
        meta = dict(raw_meta)
    else:
        raise ProposalError("Proposal 'meta' must be an object.")

    # Preserve extra structured hints (e.g. v, risk, preview) cleanly inside meta.
    for key, val in data.items():
        if key not in _ENVELOPE_KNOWN_KEYS and key not in meta:
            meta[key] = val
    meta.setdefault("v", PROPOSAL_SCHEMA_VERSION)

    try:
        envelope = ProposalEnvelope(
            id=prop_id,
            title=title,
            action=action,
            summary=summary,
            payload=payload,
            undo_payload=undo_payload,
            status=status,
            applied_at=applied_at,
            meta=meta,
        )
    except ValidationError as exc:
        raise ProposalError(f"Invalid proposal envelope: {exc}") from exc

    return envelope.model_dump()


def extract_proposals_from_text(
    text: str,
    fence_tag: str = "toolbox-proposal",
    *,
    extra_fence_tags: Sequence[str] = (),
) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Extract, normalize, and strip fenced proposal blocks from LLM output text.

    Returns ``(clean_text, normalized_proposals, malformed_blocks)``.
    Supports both single JSON objects and JSON arrays inside each proposal fence,
    and strips unclosed trailing proposal fences into ``malformed_blocks`` so raw
    JSON never leaks into user-visible markdown.
    """
    raw_text = text or ""
    tags: list[str] = []
    for raw_tag in (fence_tag, *extra_fence_tags):
        clean_tag = (raw_tag or "").strip().lower()
        if clean_tag and clean_tag not in tags:
            tags.append(clean_tag)

    if not tags:
        return raw_text.strip(), [], []

    tag_pattern = "|".join(re.escape(tag) for tag in tags)
    complete_re = re.compile(
        rf"```(?:{tag_pattern})[ \t]*(?:\r?\n)?([\s\S]*?)```",
        re.IGNORECASE,
    )
    open_re = re.compile(
        rf"```(?:{tag_pattern})(?:[ \t]*(?:\r?\n|\{{|\[|$))[\s\S]*$",
        re.IGNORECASE,
    )

    proposals: list[dict[str, Any]] = []
    malformed: list[str] = []

    def _consume_complete(match: re.Match[str]) -> str:
        body = (match.group(1) or "").strip()
        if not body:
            malformed.append("Empty proposal block.")
            return ""
        try:
            parsed = json.loads(body)
        except ValueError:
            malformed.append(body)
            return ""

        items = parsed if isinstance(parsed, list) else [parsed]
        if not items:
            malformed.append(body)
            return ""

        for item in items:
            if not isinstance(item, Mapping):
                malformed.append(json.dumps(item, ensure_ascii=False))
                continue
            try:
                proposals.append(normalize_proposal(item))
            except ProposalError:
                malformed.append(json.dumps(dict(item), ensure_ascii=False))
        return ""

    cleaned = complete_re.sub(_consume_complete, raw_text)

    open_match = open_re.search(cleaned)
    if open_match:
        malformed.append(open_match.group(0).strip())
        cleaned = cleaned[: open_match.start()]

    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, proposals, malformed


@dataclass
class ProposalApplyResult:
    """Optional rich return type for ``ProposalRegistry`` apply/undo handlers."""

    summary: str = ""
    undo_payload: dict[str, Any] | None = None
    data: dict[str, Any] = field(default_factory=dict)
    refresh_hints: list[str] = field(default_factory=list)


@dataclass
class ProposalHandler:
    """Registered handler metadata for one proposal action verb."""

    action: str
    schema: type[BaseModel] | Mapping[str, Any] | None
    description: str
    apply_fn: Callable[..., Any]
    undo_fn: Callable[..., Any] | None = None
    risk: str = "low"
    example: dict[str, Any] | None = None
    refresh_hints: tuple[str, ...] = ()
    undo_window_seconds: float | None = None
    allowed_fields: frozenset[str] | None = None
    strict_allowed_fields: bool = False

    def effective_allowed_fields(self) -> frozenset[str] | None:
        """Return declared ``allowed_fields``, falling back to schema property names if available."""
        if self.allowed_fields is not None:
            return self.allowed_fields
        if isinstance(self.schema, type) and issubclass(self.schema, BaseModel):
            return frozenset(self.schema.model_fields.keys())
        if isinstance(self.schema, Mapping):
            props = self.schema.get("properties")
            if isinstance(props, Mapping):
                return frozenset(str(k) for k in props.keys())
        return None


def _invoke_handler(fn: Callable[..., Any], first_arg: Any, context: Any) -> Any:
    sig = inspect.signature(fn)
    params = list(sig.parameters.values())
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    if has_varargs or len(positional) >= 2:
        return fn(first_arg, context)
    if len(positional) == 1:
        return fn(first_arg)
    return fn()


def _schema_to_json_schema(schema: type[BaseModel] | Mapping[str, Any] | None) -> dict[str, Any]:
    if schema is None:
        return {"type": "object", "properties": {}}
    if isinstance(schema, type) and issubclass(schema, BaseModel):
        return schema.model_json_schema()
    if isinstance(schema, Mapping):
        return dict(schema)
    return {"type": "object"}


class ProposalRegistry:
    """Declarative registry mapping proposal actions to schemas, apply handlers, and 10s Undo."""

    def __init__(
        self,
        *,
        app_key: str = "",
        fence_tag: str = "toolbox-proposal",
        undo_window_seconds: float = DEFAULT_UNDO_WINDOW_SECONDS,
    ) -> None:
        self.app_key = (app_key or "").strip().lower()
        self.fence_tag = (fence_tag or "toolbox-proposal").strip().lower()
        self.undo_window_seconds = max(0.0, float(undo_window_seconds))
        self._handlers: dict[str, ProposalHandler] = {}

    def register(
        self,
        action: str,
        schema: type[BaseModel] | Mapping[str, Any] | None = None,
        description: str = "",
        apply_fn: Callable[..., Any] | None = None,
        undo_fn: Callable[..., Any] | None = None,
        *,
        risk: str = "low",
        example: dict[str, Any] | None = None,
        refresh_hints: Sequence[str] = (),
        undo_window_seconds: float | None = None,
        allowed_fields: Iterable[str] | None = None,
        strict_allowed_fields: bool = False,
    ) -> Any:
        """Register an action handler directly or as a decorator (when ``apply_fn`` is omitted)."""
        clean_action = (action or "").strip()
        if not clean_action:
            raise ValueError("Proposal action name must be non-empty.")

        norm_allowed = (
            frozenset(str(f).strip() for f in allowed_fields if str(f).strip())
            if allowed_fields is not None
            else None
        )

        def _do_register(fn: Callable[..., Any]) -> Callable[..., Any]:
            self._handlers[clean_action] = ProposalHandler(
                action=clean_action,
                schema=schema,
                description=(description or "").strip(),
                apply_fn=fn,
                undo_fn=undo_fn,
                risk=(risk or "low").strip().lower(),
                example=dict(example) if isinstance(example, Mapping) else None,
                refresh_hints=tuple(str(h).strip() for h in refresh_hints if str(h).strip()),
                undo_window_seconds=(
                    max(0.0, float(undo_window_seconds)) if undo_window_seconds is not None else None
                ),
                allowed_fields=norm_allowed,
                strict_allowed_fields=bool(strict_allowed_fields),
            )
            return fn

        if apply_fn is not None:
            return _do_register(apply_fn)
        return _do_register

    def action(
        self,
        action: str,
        *,
        schema: type[BaseModel] | Mapping[str, Any] | None = None,
        description: str = "",
        undo_fn: Callable[..., Any] | None = None,
        risk: str = "low",
        example: dict[str, Any] | None = None,
        refresh_hints: Sequence[str] = (),
        undo_window_seconds: float | None = None,
        allowed_fields: Iterable[str] | None = None,
        strict_allowed_fields: bool = False,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator alias for :meth:`register`."""
        return self.register(
            action,
            schema=schema,
            description=description,
            apply_fn=None,
            undo_fn=undo_fn,
            risk=risk,
            example=example,
            refresh_hints=refresh_hints,
            undo_window_seconds=undo_window_seconds,
            allowed_fields=allowed_fields,
            strict_allowed_fields=strict_allowed_fields,
        )

    def register_undo(
        self,
        action: str,
        undo_fn: Callable[..., Any] | None = None,
    ) -> Any:
        """Attach a compensating Undo handler to a registered action (direct or decorator)."""
        clean_action = (action or "").strip()
        handler = self._handlers.get(clean_action)
        if handler is None:
            raise ProposalError(f"Cannot register undo for unknown action {clean_action!r}.")

        def _attach(fn: Callable[..., Any]) -> Callable[..., Any]:
            handler.undo_fn = fn
            return fn

        if undo_fn is not None:
            return _attach(undo_fn)
        return _attach

    def has(self, action: str) -> bool:
        return (action or "").strip() in self._handlers

    def get(self, action: str) -> ProposalHandler | None:
        return self._handlers.get((action or "").strip())

    def actions(self) -> list[str]:
        return list(self._handlers.keys())

    def allowed_fields(self, action: str) -> frozenset[str] | None:
        """Return the effective allowed payload fields for ``action``, or ``None`` if undeclared."""
        handler = self.get(action)
        return handler.effective_allowed_fields() if handler is not None else None

    def filter_allowed_fields(
        self,
        action: str,
        payload: Mapping[str, Any],
        *,
        exclude: Iterable[str] = (),
    ) -> dict[str, Any]:
        """Return a dict containing only the declared allowed fields present in ``payload``.

        Allows executors to reuse the handler's declarative ``allowed_fields`` as their single
        source of truth instead of maintaining a separate duplicated whitelist tuple.
        """
        handler = self.get(action)
        if handler is None:
            raise ProposalError(f"Unknown proposal action: {action!r}", status_code=400)
        excluded = {str(k) for k in exclude}
        eff = handler.effective_allowed_fields()
        if eff is None:
            return {k: v for k, v in payload.items() if k not in excluded}
        return {k: v for k, v in payload.items() if k in eff and k not in excluded}

    def list_actions(self) -> list[dict[str, Any]]:
        """Return secret-free metadata describing every registered proposal action."""
        out: list[dict[str, Any]] = []
        for handler in self._handlers.values():
            eff = handler.effective_allowed_fields()
            out.append(
                {
                    "action": handler.action,
                    "description": handler.description,
                    "risk": handler.risk,
                    "undoable": handler.undo_fn is not None,
                    "schema": _schema_to_json_schema(handler.schema),
                    "allowed_fields": sorted(eff) if eff is not None else None,
                }
            )
        return out

    def render_prompt_instructions(self, fence_tag: str | None = None) -> str:
        """Auto-generate canonical LLM prompt instructions from registered handlers."""
        tag = (fence_tag or self.fence_tag or "toolbox-proposal").strip().lower()
        lines: list[str] = [
            f"## Structured Action Proposals (```` ```{tag} ````)",
            "When proposing changes that require user confirmation, emit one fenced JSON block per action:",
            f"```{tag}",
            json.dumps(
                {
                    "title": "Short human-readable action title (required, <= 80 chars)",
                    "action": "<one of the allowed actions below>",
                    "summary": "One concise sentence explaining what will change.",
                    "payload": {"...": "..."},
                },
                indent=2,
            ),
            "```",
            "- Always include a clear top-level `\"title\"` first so live streaming previews display cleanly.",
            "- Only use the exact registered `action` names and payload schemas listed below.",
            "",
            "### Allowed Proposal Actions",
        ]
        if not self._handlers:
            lines.append("- *(No proposal actions registered.)*")
            return "\n".join(lines) + "\n"

        for handler in self._handlers.values():
            badges = [f"risk={handler.risk}"]
            if handler.undo_fn is not None:
                badges.append("undoable")
            badge_str = ", ".join(badges)
            desc = f" — {handler.description}" if handler.description else ""
            lines.append(f"- **`{handler.action}`** ({badge_str}){desc}")
            json_schema = _schema_to_json_schema(handler.schema)
            props = json_schema.get("properties") if isinstance(json_schema.get("properties"), Mapping) else None
            required = set(json_schema.get("required") or []) if isinstance(json_schema.get("required"), list) else set()
            if props:
                for field_name, field_meta in props.items():
                    req_tag = "required" if field_name in required else "optional"
                    ftype = (
                        field_meta.get("type")
                        or (" | ".join(str(x.get("type")) for x in field_meta.get("anyOf", []) if isinstance(x, Mapping)))
                        or "any"
                        if isinstance(field_meta, Mapping)
                        else str(field_meta)
                    )
                    fdesc = (
                        f" — {field_meta['description']}"
                        if isinstance(field_meta, Mapping) and field_meta.get("description")
                        else ""
                    )
                    lines.append(f"  - `{field_name}` ({ftype}, {req_tag}){fdesc}")
            elif json_schema and json_schema != {"type": "object", "properties": {}}:
                lines.append(f"  - Payload schema: `{json.dumps(json_schema, ensure_ascii=False)}`")
            elif handler.allowed_fields:
                fields_md = ", ".join(f"`{f}`" for f in sorted(handler.allowed_fields))
                lines.append(f"  - Allowed fields: {fields_md}")
            if handler.example:
                lines.append(
                    f"  - Example payload: `{json.dumps(handler.example, ensure_ascii=False)}`"
                )

        return "\n".join(lines) + "\n"

    def _validate_payload(self, handler: ProposalHandler, payload: dict[str, Any]) -> Any:
        if handler.strict_allowed_fields:
            eff_allowed = handler.effective_allowed_fields()
            if eff_allowed is not None:
                unknown = sorted(set(payload.keys()) - eff_allowed)
                if unknown:
                    raise ProposalError(
                        f"Unsupported payload field(s) for {handler.action!r}: {', '.join(unknown)}",
                        status_code=422,
                    )
        schema = handler.schema
        if schema is None:
            return dict(payload)
        if isinstance(schema, type) and issubclass(schema, BaseModel):
            try:
                return schema.model_validate(payload)
            except ValidationError as exc:
                raise ProposalError(
                    f"Invalid payload for action {handler.action!r}: {exc}",
                    status_code=422,
                ) from exc
        if isinstance(schema, Mapping):
            required = schema.get("required")
            if isinstance(required, list):
                missing = [k for k in required if k not in payload or payload[k] is None]
                if missing:
                    raise ProposalError(
                        f"Missing required payload field(s) for {handler.action!r}: {', '.join(missing)}",
                        status_code=422,
                    )
            props = schema.get("properties")
            if isinstance(props, Mapping):
                for field_name, spec in props.items():
                    if field_name not in payload or payload[field_name] is None or not isinstance(spec, Mapping):
                        continue
                    val = payload[field_name]
                    expected_type = str(spec.get("type") or "").strip().lower()
                    if expected_type == "string" and not isinstance(val, str):
                        raise ProposalError(
                            f"Payload field {field_name!r} for {handler.action!r} must be a string.",
                            status_code=422,
                        )
                    elif expected_type == "integer" and (isinstance(val, bool) or not isinstance(val, int)):
                        raise ProposalError(
                            f"Payload field {field_name!r} for {handler.action!r} must be an integer.",
                            status_code=422,
                        )
                    elif expected_type == "number" and (isinstance(val, bool) or not isinstance(val, (int, float))):
                        raise ProposalError(
                            f"Payload field {field_name!r} for {handler.action!r} must be a number.",
                            status_code=422,
                        )
                    elif expected_type == "boolean" and not isinstance(val, bool):
                        raise ProposalError(
                            f"Payload field {field_name!r} for {handler.action!r} must be a boolean.",
                            status_code=422,
                        )
                    elif expected_type == "array" and not isinstance(val, list):
                        raise ProposalError(
                            f"Payload field {field_name!r} for {handler.action!r} must be a list.",
                            status_code=422,
                        )
                    elif expected_type == "object" and not isinstance(val, Mapping):
                        raise ProposalError(
                            f"Payload field {field_name!r} for {handler.action!r} must be an object.",
                            status_code=422,
                        )
                    enum_vals = spec.get("enum")
                    if isinstance(enum_vals, list) and val not in enum_vals:
                        raise ProposalError(
                            f"Payload field {field_name!r} for {handler.action!r} must be one of {enum_vals!r}.",
                            status_code=422,
                        )
            return dict(payload)
        return dict(payload)

    def validate_proposal(self, raw: Mapping[str, Any] | ProposalEnvelope) -> tuple[dict[str, Any], Any]:
        """Normalize and validate a proposal against its registered action handler."""
        normalized = normalize_proposal(raw)
        handler = self._handlers.get(normalized["action"])
        if handler is None:
            raise ProposalError(f"Unknown proposal action: {normalized['action']!r}", status_code=400)
        validated_payload = self._validate_payload(handler, normalized["payload"])
        return normalized, validated_payload

    def apply_one(
        self,
        proposal: Mapping[str, Any] | ProposalEnvelope,
        *,
        context: Any = None,
        now: datetime | None = None,
        raise_on_error: bool = False,
    ) -> dict[str, Any]:
        """Validate and apply a single pending proposal, recording Undo metadata when reversible."""
        normalized, validated_payload = self.validate_proposal(proposal)
        if normalized["status"] != "pending":
            raise ProposalError(
                f"Proposal {normalized['id']} cannot be applied from status {normalized['status']!r}.",
                status_code=409,
            )

        handler = self._handlers[normalized["action"]]
        ts = _utc_now(now)
        ts_iso = _iso_utc(ts)
        window = (
            handler.undo_window_seconds
            if handler.undo_window_seconds is not None
            else self.undo_window_seconds
        )

        try:
            raw_res = _invoke_handler(handler.apply_fn, validated_payload, context)
        except Exception as exc:
            normalized["status"] = "failed"
            normalized["meta"]["error"] = str(exc)
            normalized["meta"]["failed_at"] = ts_iso
            if raise_on_error:
                raise ProposalError(f"Failed applying {handler.action}: {exc}", status_code=500) from exc
            return {
                "ok": False,
                "proposal": normalized,
                "error": str(exc),
                "undoable": False,
                "refresh_hints": [],
            }

        summary = normalized["summary"] or f"Applied {normalized['title']}."
        undo_payload = normalized.get("undo_payload")
        extra_data: dict[str, Any] = {}
        refresh_hints = list(handler.refresh_hints)

        if isinstance(raw_res, ProposalApplyResult):
            if raw_res.summary:
                summary = raw_res.summary
            if raw_res.undo_payload is not None:
                undo_payload = dict(raw_res.undo_payload)
            extra_data = dict(raw_res.data)
            if raw_res.refresh_hints:
                refresh_hints = list(dict.fromkeys([*refresh_hints, *raw_res.refresh_hints]))
        elif isinstance(raw_res, Mapping):
            if raw_res.get("summary"):
                summary = str(raw_res["summary"])
            if "undo_payload" in raw_res and raw_res["undo_payload"] is not None:
                if not isinstance(raw_res["undo_payload"], Mapping):
                    raise ProposalError("Handler returned non-dict undo_payload.", status_code=500)
                undo_payload = dict(raw_res["undo_payload"])
            if isinstance(raw_res.get("refresh_hints"), Sequence) and not isinstance(
                raw_res.get("refresh_hints"), (str, bytes)
            ):
                refresh_hints = list(
                    dict.fromkeys([*refresh_hints, *(str(h) for h in raw_res["refresh_hints"])])
                )
            extra_data = {
                k: v for k, v in raw_res.items() if k not in {"summary", "undo_payload", "refresh_hints"}
            }
        elif isinstance(raw_res, str) and raw_res.strip():
            summary = raw_res.strip()

        undoable = bool(handler.undo_fn is not None and undo_payload is not None and window > 0)
        normalized["status"] = "applied"
        normalized["applied_at"] = ts_iso
        normalized["undo_payload"] = undo_payload
        normalized["meta"]["result_summary"] = summary
        normalized["meta"]["undoable"] = undoable
        normalized["meta"]["refresh_hints"] = refresh_hints
        if undoable:
            normalized["meta"]["undo_window_seconds"] = window
            normalized["meta"]["undo_expires_at"] = _iso_utc(ts + timedelta(seconds=window))

        return {
            "ok": True,
            "proposal": normalized,
            "summary": summary,
            "undoable": undoable,
            "undo_window_seconds": window if undoable else 0.0,
            "refresh_hints": refresh_hints,
            "data": extra_data,
        }

    def apply_batch(
        self,
        proposals: Sequence[Mapping[str, Any] | ProposalEnvelope],
        *,
        context: Any = None,
        now: datetime | None = None,
        stop_on_error: bool = False,
    ) -> dict[str, Any]:
        """Apply a batch of pending proposals, collecting applied, failed, and skipped items."""
        applied: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        results: list[dict[str, Any]] = []
        hints: list[str] = []

        for item in proposals:
            try:
                norm = normalize_proposal(item)
            except ProposalError as exc:
                err_entry = {"ok": False, "error": str(exc), "raw": item}
                failed.append(err_entry)
                results.append(err_entry)
                if stop_on_error:
                    break
                continue

            if norm["status"] != "pending":
                skipped.append(norm)
                continue

            try:
                res = self.apply_one(norm, context=context, now=now, raise_on_error=False)
            except ProposalError as exc:
                norm["status"] = "failed"
                norm["meta"]["error"] = str(exc)
                err_entry = {"ok": False, "proposal": norm, "error": str(exc)}
                failed.append(norm)
                results.append(err_entry)
                if stop_on_error:
                    break
                continue

            results.append(res)
            if res.get("ok"):
                applied.append(res["proposal"])
                for h in res.get("refresh_hints") or ():
                    if h not in hints:
                        hints.append(h)
            else:
                failed.append(res["proposal"])
                if stop_on_error:
                    break

        return {
            "ok": len(failed) == 0,
            "applied": applied,
            "failed": failed,
            "skipped": skipped,
            "results": results,
            "count": len(applied),
            "refresh_hints": hints,
        }

    def dismiss_one(
        self,
        proposal: Mapping[str, Any] | ProposalEnvelope,
        *,
        reason: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Dismiss a single pending proposal."""
        normalized = normalize_proposal(proposal)
        if normalized["status"] != "pending":
            raise ProposalError(
                f"Proposal {normalized['id']} cannot be dismissed from status {normalized['status']!r}.",
                status_code=409,
            )
        ts_iso = _iso_utc(_utc_now(now))
        normalized["status"] = "dismissed"
        normalized["meta"]["dismissed_at"] = ts_iso
        if reason.strip():
            normalized["meta"]["dismiss_reason"] = reason.strip()
        return {"ok": True, "proposal": normalized}

    def dismiss_batch(
        self,
        proposals: Sequence[Mapping[str, Any] | ProposalEnvelope],
        *,
        reason: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Dismiss all pending proposals in a batch, leaving already-terminal items untouched."""
        ts = _utc_now(now)
        dismissed: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for item in proposals:
            norm = normalize_proposal(item)
            if norm["status"] != "pending":
                skipped.append(norm)
                continue
            res = self.dismiss_one(norm, reason=reason, now=ts)
            dismissed.append(res["proposal"])
        return {
            "ok": True,
            "dismissed": dismissed,
            "skipped": skipped,
            "count": len(dismissed),
        }

    def undo_applied(
        self,
        proposal: Mapping[str, Any] | ProposalEnvelope,
        *,
        context: Any = None,
        now: datetime | None = None,
        window_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Execute compensating Undo for an applied proposal within its Undo window (default 10s)."""
        normalized = normalize_proposal(proposal)
        if normalized["status"] != "applied":
            raise ProposalError(
                f"Proposal {normalized['id']} cannot be undone from status {normalized['status']!r}.",
                status_code=409,
            )

        handler = self._handlers.get(normalized["action"])
        if handler is None or handler.undo_fn is None:
            raise ProposalError(
                f"Proposal action {normalized['action']!r} does not support undo.",
                status_code=400,
            )

        undo_payload = normalized.get("undo_payload")
        if undo_payload is None:
            raise ProposalError(
                f"Proposal {normalized['id']} has no undo_payload snapshot.",
                status_code=400,
            )

        effective_window = (
            max(0.0, float(window_seconds))
            if window_seconds is not None
            else (
                handler.undo_window_seconds
                if handler.undo_window_seconds is not None
                else self.undo_window_seconds
            )
        )

        ts = _utc_now(now)
        applied_dt = _parse_iso_dt(normalized.get("applied_at"))
        if effective_window > 0:
            if applied_dt is None:
                raise ProposalUndoExpiredError(
                    "Undo window cannot be verified (missing or invalid applied_at timestamp)."
                )
            elapsed = (ts - applied_dt).total_seconds()
            if elapsed > effective_window:
                raise ProposalUndoExpiredError(
                    f"Undo window ({effective_window:.0f}s) has expired ({elapsed:.1f}s elapsed)."
                )

        raw_res = _invoke_handler(handler.undo_fn, dict(undo_payload), context)
        summary = f"Undid {normalized['title']}."
        refresh_hints = list(handler.refresh_hints)
        extra_data: dict[str, Any] = {}

        if isinstance(raw_res, ProposalApplyResult):
            if raw_res.summary:
                summary = raw_res.summary
            extra_data = dict(raw_res.data)
            if raw_res.refresh_hints:
                refresh_hints = list(dict.fromkeys([*refresh_hints, *raw_res.refresh_hints]))
        elif isinstance(raw_res, Mapping):
            if raw_res.get("summary"):
                summary = str(raw_res["summary"])
            if isinstance(raw_res.get("refresh_hints"), Sequence) and not isinstance(
                raw_res.get("refresh_hints"), (str, bytes)
            ):
                refresh_hints = list(
                    dict.fromkeys([*refresh_hints, *(str(h) for h in raw_res["refresh_hints"])])
                )
            extra_data = {k: v for k, v in raw_res.items() if k not in {"summary", "refresh_hints"}}
        elif isinstance(raw_res, str) and raw_res.strip():
            summary = raw_res.strip()

        normalized["status"] = "undone"
        normalized["meta"]["undone_at"] = _iso_utc(ts)
        normalized["meta"]["undo_summary"] = summary
        normalized["meta"]["undoable"] = False

        return {
            "ok": True,
            "proposal": normalized,
            "summary": summary,
            "refresh_hints": refresh_hints,
            "data": extra_data,
        }
