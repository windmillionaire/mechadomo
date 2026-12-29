"""Shared route dependencies, form parsing, transfer/rule helpers, and AI quota enforcement."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from email.parser import BytesParser
from email.policy import default as email_default_policy
from typing import Any, TypedDict
from urllib.parse import parse_qs

from fastapi import Request
from starlette.datastructures import UploadFile

from app.agent_runner import SpendingAgentRunner
from app.analytics import find_cross_account_transfer_matches
from app.config import Settings
from app.db import Database
from app.duplicate_reviewer import DuplicateReviewManager
from app.parsers import classify_transaction, scrub_text
from toolbox_core.app_routes import check_usage_budget
from toolbox_core.bridges import BridgeHub
from toolbox_core.proposals import ProposalRegistry

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


@dataclass
class AppDeps:
    settings: Settings
    db: Database
    runner: SpendingAgentRunner
    proposal_registry: ProposalRegistry
    bridge_hub: BridgeHub
    extractor: Any
    duplicate_reviewer: Any
    duplicate_review_manager: DuplicateReviewManager
    get_current_user: Callable[..., dict[str, Any]]


def sse_event(event_type: str, payload: dict[str, Any]) -> str:
    return f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"


def check_spending_usage_budget(
    db: Database,
    settings: Settings,
    user: dict[str, Any],
    *,
    auth_mode: str,
) -> None:
    """Enforce monthly token/USD budgets via ``toolbox_core.app_routes.check_usage_budget``."""
    if auth_mode != "api_key":
        return

    def _get_monthly_usage(email_or_none: str | None) -> dict[str, Any]:
        usage = db.monthly_usage(user["id"] if email_or_none else None)
        return {
            "total_tokens": usage["total_tokens"],
            "cost_usd": usage["total_cost_usd"],
        }

    check_usage_budget(settings, user, _get_monthly_usage)


async def parse_form_or_json_request(
    request: Request,
) -> tuple[dict[str, list[str]], dict[str, list[tuple[str, str, bytes]]]]:
    """Parse multipart/form-data, urlencoded form, or JSON without requiring python-multipart."""
    fields: dict[str, list[str]] = {}
    files: dict[str, list[tuple[str, str, bytes]]] = {}
    content_type = (request.headers.get("content-type") or "").strip()
    ct_lower = content_type.lower()

    if "application/json" in ct_lower:
        try:
            body = await request.json()
        except Exception:
            body = {}
        if isinstance(body, dict):
            for k, v in body.items():
                if v is None:
                    continue
                if isinstance(v, bool):
                    fields.setdefault(str(k), []).append("true" if v else "false")
                elif isinstance(v, list):
                    fields.setdefault(str(k), []).extend(str(item) for item in v)
                else:
                    fields.setdefault(str(k), []).append(str(v))
        return fields, files

    if "multipart/form-data" in ct_lower:
        try:
            form = await request.form()
        except (RuntimeError, AssertionError):
            raw_body = await request.body()
            header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode(
                "latin-1", errors="ignore"
            )
            msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)
            if msg.is_multipart():
                for part in msg.iter_parts():
                    name = str(part.get_param("name", header="content-disposition") or "")
                    if not name:
                        continue
                    fname = part.get_filename()
                    raw_payload = part.get_payload(decode=True)
                    payload_bytes = raw_payload if isinstance(raw_payload, bytes) else b""
                    if fname is not None:
                        mime = str(part.get_content_type() or "")
                        files.setdefault(name, []).append((str(fname), mime, payload_bytes))
                    else:
                        fields.setdefault(name, []).append(payload_bytes.decode("utf-8", errors="replace"))
            return fields, files

        for key, value in form.multi_items():
            if isinstance(value, UploadFile):
                payload_bytes = await value.read()
                files.setdefault(key, []).append(
                    (
                        str(value.filename or ""),
                        str(value.content_type or ""),
                        payload_bytes,
                    )
                )
            else:
                fields.setdefault(key, []).append(str(value))
        return fields, files

    if "application/x-www-form-urlencoded" in ct_lower:
        raw_body = (await request.body()).decode("utf-8", errors="replace")
        for key, vals in parse_qs(raw_body, keep_blank_values=True).items():
            fields.setdefault(key, []).extend(vals)
        return fields, files

    return fields, files


def reconcile_user_transfers(db: Database, user_id: str) -> dict[str, int]:
    """Automatically match cross-account transfers (e.g. Schwab Electronic Withdrawal <-> Chase) 1-to-1."""
    accounts = db.list_accounts(user_id, include_archived=True)
    all_txs = db.list_transactions(user_id, limit=25000)
    pairs = find_cross_account_transfer_matches(all_transactions=all_txs, accounts=accounts)
    pairs_updated = 0
    txs_updated = 0

    for m in pairs:
        out_tx = m["out_tx"]
        in_tx = m["in_tx"]
        out_acc = m["out_account"]
        in_acc = m["in_account"]
        subtype = m["subtype"]
        pair_changed = False

        for tx, note in (
            (out_tx, f"Matched transfer -> {in_acc['name']}"),
            (in_tx, f"Matched transfer <- {out_acc['name']}"),
        ):
            needs_update = (
                tx.get("flow_kind") != "transfer"
                or (tx.get("transfer_subtype") or "") != subtype
                or tx.get("category_id") is not None
            )
            if needs_update:
                patch: dict[str, Any] = {
                    "flow_kind": "transfer",
                    "transfer_subtype": subtype,
                    "category_id": None,
                    "triage_reviewed": True,
                }
                if not (tx.get("memo") or "").strip():
                    patch["memo"] = note
                txs_updated += db.bulk_update_transactions(
                    user_id,
                    [tx["id"]],
                    patch,
                    mark_manual=False,
                    categorized_by="transfer_match",
                )
                pair_changed = True
        if pair_changed:
            pairs_updated += 1

    if txs_updated > 0:
        db.prune_resolved_ai_suggestions(user_id)
    return {
        "total_pairs_found": len(pairs),
        "pairs_newly_matched": pairs_updated,
        "transactions_updated": txs_updated,
    }


def reapply_rules_to_user_transactions(db: Database, user_id: str, *, include_locked: bool = False) -> int:
    accounts_by_id = {a["id"]: a for a in db.list_accounts(user_id, include_archived=True)}
    categories = db.list_categories(user_id)
    cat_by_slug = {c["slug"]: c for c in categories}
    cat_by_id = {c["id"]: c for c in categories}
    rules = db.list_rules(user_id)
    txs = db.list_transactions(user_id, limit=25000)
    updated = 0
    for t in txs:
        if t.get("manual_lock") and not include_locked:
            continue
        acct = accounts_by_id.get(t["account_id"])
        if not acct:
            continue
        res = classify_transaction(
            raw_description=t["raw_description"],
            merchant_name=t["merchant_name"],
            merchant_key=t["merchant_key"],
            amount_usd=float(t["amount_usd"]),
            source_category=t.get("source_category") or "",
            source_type=t.get("source_type") or "",
            check_number=t.get("check_number") or "",
            account=acct,
            rules=rules,
            cat_by_slug=cat_by_slug,
            cat_by_id=cat_by_id,
        )
        if t.get("categorized_by") == "transfer_match" and res["categorized_by"] != "rule":
            continue
        if t.get("categorized_by") == "ai" and res["categorized_by"] == "uncategorized":
            continue
        changed = (
            res["category_id"] != t.get("category_id")
            or res["flow_kind"] != t.get("flow_kind")
            or res["transfer_subtype"] != (t.get("transfer_subtype") or "")
            or res["entity_scope"] != t.get("entity_scope")
            or res["merchant_name"] != t.get("merchant_name")
            or res["is_one_off"] != bool(t.get("is_one_off"))
        )
        if changed:
            db.bulk_update_transactions(
                user_id,
                [t["id"]],
                {
                    "category_id": res["category_id"],
                    "flow_kind": res["flow_kind"],
                    "transfer_subtype": res["transfer_subtype"],
                    "entity_scope": res["entity_scope"],
                    "merchant_name": res["merchant_name"],
                    "is_one_off": res["is_one_off"],
                },
                mark_manual=False,
                categorized_by=res["categorized_by"],
            )
            updated += 1
    return updated


class _MerchantGroupEntry(TypedDict):
    merchant_key: str
    entity_scope: str
    sample_description: str
    current_name: str
    source_type: str
    source_category: str
    account_type: str
    tx_count: int
    total_usd: float
    sample_amounts: list[float]
    is_opaque: bool


def collect_uncategorized_merchant_groups(db: Database, user_id: str) -> list[dict[str, Any]]:
    """Group all uncategorized expense/refund transactions into scrubbed unique merchant entries."""
    txs = db.list_transactions(user_id, only_uncategorized=True, limit=10000)
    groups: dict[tuple[str, str], _MerchantGroupEntry] = {}
    for t in txs:
        mkey = str(t.get("merchant_key") or t.get("merchant_name") or "UNKNOWN")
        scope = str(t.get("entity_scope") or "personal")
        gkey = (mkey, scope)
        entry = groups.get(gkey)
        if entry is None:
            new_entry: _MerchantGroupEntry = {
                "merchant_key": mkey,
                "entity_scope": scope,
                "sample_description": scrub_text(str(t["raw_description"]))[:140],
                "current_name": scrub_text(str(t.get("merchant_name") or ""))[:80],
                "source_type": str(t.get("source_type") or ""),
                "source_category": str(t.get("source_category") or ""),
                "account_type": str(t.get("account_type") or "checking"),
                "tx_count": 0,
                "total_usd": 0.0,
                "sample_amounts": [],
                "is_opaque": bool(t.get("is_opaque")),
            }
            groups[gkey] = new_entry
            entry = new_entry
        entry["tx_count"] += 1
        entry["total_usd"] = round(entry["total_usd"] + abs(float(t["amount_usd"])), 2)
        if len(entry["sample_amounts"]) < 4:
            entry["sample_amounts"].append(round(float(t["amount_usd"]), 2))

    ordered = sorted(
        groups.values(),
        key=lambda g: (g["total_usd"], g["tx_count"]),
        reverse=True,
    )
    return [dict(g) for g in ordered]
