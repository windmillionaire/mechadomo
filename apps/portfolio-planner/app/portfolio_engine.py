from __future__ import annotations

import math
from datetime import UTC, date, datetime
from typing import Any

from app.db import Database
from app.market_data import FALLBACK_ETF_PROFILES
from app.privacy import is_cusip_symbol, parse_bond_metadata, suggest_classification

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]


def _sample_std(vals: list[float]) -> float:
    n = len(vals)
    if n < 2:
        return 0.0
    if np is not None:
        return float(np.std(np.array(vals, dtype=float), ddof=1))
    mean = sum(vals) / n
    return math.sqrt(sum((x - mean) ** 2 for x in vals) / (n - 1))


def _pearson_corr(xs: list[float], ys: list[float]) -> float:
    if np is not None:
        return float(np.corrcoef(np.array(xs, dtype=float), np.array(ys, dtype=float))[0, 1])
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    denom = math.sqrt(vx * vy)
    return (cov / denom) if denom > 0 else float("nan")


def _days_since(iso_date: str, today: date | None = None) -> int | None:
    if not iso_date:
        return None
    try:
        d = date.fromisoformat(iso_date[:10])
        return max(0, ((today or date.today()) - d).days)
    except ValueError:
        return None


def _leaf_buckets(target_buckets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parent_ids = {b["parent_id"] for b in target_buckets if b.get("parent_id")}
    return [b for b in target_buckets if b["id"] not in parent_ids] or list(target_buckets)


def _flyer_bucket(target_buckets: list[dict[str, Any]]) -> dict[str, Any] | None:
    leaves = _leaf_buckets(target_buckets)
    for b in leaves:
        if b.get("is_flyer_sleeve"):
            return b
    for b in leaves:
        if any(k in b["slug"].lower() or k in b["name"].lower() for k in ("flyer", "speculative", "individual", "satellite")):
            return b
    return None


def _resolve_splits(
    holding: dict[str, Any],
    classifications: dict[str, dict[str, Any]],
    target_buckets: list[dict[str, Any]],
    market_info: dict[str, Any] | None,
) -> tuple[str, list[dict[str, Any]], str]:
    """Return (asset_kind, normalized_splits, classification_source)."""
    leaves = _leaf_buckets(target_buckets)
    valid_ids = {b["id"] for b in (leaves or target_buckets)}
    sym_key = holding["symbol_key"]
    saved = classifications.get(sym_key)
    if saved and saved.get("splits"):
        splits = [s for s in saved["splits"] if s.get("bucket_id") in valid_ids and float(s.get("weight_pct") or 0) > 0]
        if splits:
            tot = sum(float(s["weight_pct"]) for s in splits)
            norm = [{"bucket_id": s["bucket_id"], "weight_pct": round(float(s["weight_pct"]) / tot * 100.0, 2)} for s in splits]
            return str(saved.get("asset_kind") or "etf"), norm, str(saved.get("source") or "user")

    suggested = suggest_classification(
        holding.get("ticker", ""),
        holding.get("name", ""),
        bool(holding.get("is_cash")),
        target_buckets,
        market_info=market_info,
    )
    splits = [s for s in suggested["splits"] if s.get("bucket_id") in valid_ids and float(s.get("weight_pct") or 0) > 0]
    if not splits and target_buckets:
        leaves = _leaf_buckets(target_buckets)
        splits = [{"bucket_id": leaves[0]["id"], "weight_pct": 100.0}]
    tot = sum(float(s["weight_pct"]) for s in splits) or 100.0
    norm = [{"bucket_id": s["bucket_id"], "weight_pct": round(float(s["weight_pct"]) / tot * 100.0, 2)} for s in splits]
    return suggested["asset_kind"], norm, "auto"


def _effective_sector_weights(
    ticker: str,
    asset_kind: str,
    saved_cls: dict[str, Any] | None,
    market_info: dict[str, Any] | None,
) -> dict[str, float]:
    sym = (ticker or "").strip().upper()
    if asset_kind in {"cash", "bond"}:
        return {}
    if market_info and market_info.get("sector_weights"):
        return dict(market_info["sector_weights"])
    if sym in FALLBACK_ETF_PROFILES:
        return dict(FALLBACK_ETF_PROFILES[sym]["sector_weights"])
    sector = (saved_cls or {}).get("sector") or (market_info or {}).get("sector") or ""
    if sector:
        return {str(sector): 100.0}
    return {}


def compute_portfolio_overview(
    *,
    latest_account_snaps: list[dict[str, Any]],
    all_snapshots: list[dict[str, Any]],
    target_buckets: list[dict[str, Any]],
    classifications: dict[str, dict[str, Any]],
    policy: dict[str, Any],
    market_cache: dict[str, dict[str, Any]],
    pricing_mode: str = "statement",
    today: date | None = None,
) -> dict[str, Any]:
    """Deterministically compute complete portfolio rollups, drift bands, guardrails, and timeline."""
    use_live = pricing_mode == "live"
    legacy_mode = str(policy.get("legacy_handling_mode") or "carve_out")
    if legacy_mode not in {"carve_out", "include_no_sell"}:
        legacy_mode = "carve_out"
    bucket_by_id = {b["id"]: b for b in target_buckets}
    leaves = _leaf_buckets(target_buckets)
    leaf_ids = {b["id"] for b in leaves}

    enriched_accounts: list[dict[str, Any]] = []
    enriched_holdings: list[dict[str, Any]] = []
    tax_bucket_totals: dict[str, float] = {"taxable": 0.0, "tax_deferred": 0.0, "tax_free": 0.0}
    leaf_actual_usd: dict[str, float] = {b["id"]: 0.0 for b in leaves}
    leaf_tax_breakdown: dict[str, dict[str, float]] = {
        b["id"]: {"taxable": 0.0, "tax_deferred": 0.0, "tax_free": 0.0} for b in leaves
    }
    core_sector_usd: dict[str, float] = {}
    total_sector_usd: dict[str, float] = {}
    core_single_stock_totals: dict[str, dict[str, Any]] = {}
    legacy_totals_by_sym: dict[str, dict[str, Any]] = {}

    total_value_usd = 0.0
    core_value_usd = 0.0
    legacy_value_usd = 0.0
    statement_total_usd = 0.0
    total_cost_basis_usd = 0.0
    cost_basis_covered_usd = 0.0
    live_priced_count = 0
    total_quoted_eligible = 0
    latest_quote_ts = ""

    cadence_days = {"quarterly": 95, "semi_annual": 185, "annual": 370}.get(
        str(policy.get("review_cadence") or "quarterly"), 95
    )

    for entry in latest_account_snaps:
        acc = entry["account"]
        snap = entry["snapshot"]
        raw_holdings = entry["holdings"]
        tax_bucket = acc.get("tax_bucket") or "taxable"

        acc_value = 0.0
        acc_stmt_value = 0.0
        acc_holdings_out: list[dict[str, Any]] = []

        for h in raw_holdings:
            sym = (h.get("ticker") or "").strip().upper()
            m_info = market_cache.get(sym) if sym else None
            stmt_val = float(h.get("market_value_usd") or 0.0)
            shares = h.get("shares")
            stmt_price = h.get("price_usd")

            eff_val = stmt_val
            eff_price = stmt_price
            price_source = "statement"

            if not h.get("is_cash") and sym and not is_cusip_symbol(sym) and shares is not None and float(shares) > 0:
                total_quoted_eligible += 1
                if use_live and m_info and m_info.get("quote_price"):
                    eff_price = float(m_info["quote_price"])
                    eff_val = round(float(shares) * eff_price, 2)
                    price_source = "live"
                    live_priced_count += 1
                    q_ts = str(m_info.get("quote_as_of") or m_info.get("updated_at") or "")
                    if q_ts > latest_quote_ts:
                        latest_quote_ts = q_ts
                elif use_live:
                    price_source = "statement_fallback"
            elif m_info and m_info.get("quote_price") and eff_price is None:
                eff_price = float(m_info["quote_price"])

            asset_kind, splits, cls_source = _resolve_splits(h, classifications, target_buckets, m_info)
            saved_cls = classifications.get(h["symbol_key"])

            cost_basis = h.get("cost_basis_usd")
            unrealized_gain_usd: float | None = None
            unrealized_gain_pct: float | None = None
            if cost_basis is not None:
                unrealized_gain_usd = round(eff_val - float(cost_basis), 2)
                if float(cost_basis) > 0:
                    unrealized_gain_pct = round(unrealized_gain_usd / float(cost_basis) * 100.0, 2)
                total_cost_basis_usd += float(cost_basis)
                cost_basis_covered_usd += eff_val

            is_legacy = str(h.get("rebalance_policy") or "normal") == "attrition_only"
            daf_priority = bool(h.get("daf_priority"))
            acc_value += eff_val
            acc_stmt_value += stmt_val
            total_value_usd += eff_val
            if is_legacy:
                legacy_value_usd += eff_val
            else:
                core_value_usd += eff_val
            statement_total_usd += stmt_val
            tax_bucket_totals[tax_bucket] = tax_bucket_totals.get(tax_bucket, 0.0) + eff_val

            include_in_alloc = (not is_legacy) or (legacy_mode == "include_no_sell")

            # Distribute value across leaf buckets via look-through weights
            split_details = []
            for sp in splits:
                bid = sp["bucket_id"]
                wt = float(sp["weight_pct"])
                portion = eff_val * (wt / 100.0)
                if include_in_alloc:
                    if bid in leaf_actual_usd:
                        leaf_actual_usd[bid] += portion
                        leaf_tax_breakdown[bid][tax_bucket] = leaf_tax_breakdown[bid].get(tax_bucket, 0.0) + portion
                    else:
                        children = [b for b in leaves if b.get("parent_id") == bid]
                        c_sum = sum(float(c["target_pct"]) for c in children) or len(children) or 1.0
                        for c in children:
                            cw = (float(c["target_pct"]) / c_sum) if sum(float(x["target_pct"]) for x in children) > 0 else (1.0 / len(children))
                            leaf_actual_usd[c["id"]] += portion * cw
                            leaf_tax_breakdown[c["id"]][tax_bucket] = leaf_tax_breakdown[c["id"]].get(tax_bucket, 0.0) + portion * cw
                b_obj = bucket_by_id.get(bid)
                split_details.append(
                    {
                        "bucket_id": bid,
                        "bucket_name": b_obj["name"] if b_obj else "Unknown",
                        "weight_pct": wt,
                        "value_usd": round(portion, 2),
                    }
                )

            # Sector aggregation (always track Total including legacy, plus Core ex-legacy)
            s_weights = _effective_sector_weights(sym, asset_kind, saved_cls, m_info)
            for sec_name, sec_pct in s_weights.items():
                amt_sec = eff_val * (float(sec_pct) / 100.0)
                total_sector_usd[sec_name] = total_sector_usd.get(sec_name, 0.0) + amt_sec
                if not is_legacy:
                    core_sector_usd[sec_name] = core_sector_usd.get(sec_name, 0.0) + amt_sec

            if is_legacy:
                l_key = sym or h["symbol_key"]
                l_rec = legacy_totals_by_sym.setdefault(
                    l_key,
                    {
                        "ticker": sym or h.get("name") or "Legacy",
                        "name": h.get("name") or sym or "Legacy Holding",
                        "value_usd": 0.0,
                        "cost_basis_usd": 0.0,
                        "has_cost_basis": False,
                        "unrealized_gain_usd": 0.0,
                        "daf_priority": False,
                        "accounts": [],
                    },
                )
                l_rec["value_usd"] += eff_val
                if cost_basis is not None:
                    l_rec["has_cost_basis"] = True
                    l_rec["cost_basis_usd"] += float(cost_basis)
                    l_rec["unrealized_gain_usd"] += float(unrealized_gain_usd or 0.0)
                if daf_priority:
                    l_rec["daf_priority"] = True
                if acc["name"] not in l_rec["accounts"]:
                    l_rec["accounts"].append(acc["name"])
            elif asset_kind == "stock" and sym:
                # Track non-legacy single-stock concentration across Core accounts
                rec = core_single_stock_totals.setdefault(
                    sym,
                    {"ticker": sym, "name": h.get("name") or sym, "value_usd": 0.0, "accounts": []},
                )
                rec["value_usd"] += eff_val
                if acc["name"] not in rec["accounts"]:
                    rec["accounts"].append(acc["name"])

            is_cusip = is_cusip_symbol(sym)
            lower_h_name = (h.get("name") or "").lower()
            is_bond_like = (
                asset_kind == "bond"
                or is_cusip
                or any(
                    k in lower_h_name
                    for k in ("treasury bill", "t-bill", "t-note", "t-bond", "treasu", "cd ", "cert of dep")
                )
            )
            bond_meta = (
                parse_bond_metadata(h.get("name") or "")
                if is_bond_like
                else {"maturity_date": None, "maturity_years": None, "coupon_pct": None}
            )

            h_out = {
                **h,
                "account_name": acc["name"],
                "institution": acc["institution"],
                "tax_bucket": tax_bucket,
                "account_type": acc["account_type"],
                "effective_value_usd": round(eff_val, 2),
                "statement_value_usd": round(stmt_val, 2),
                "live_delta_usd": round(eff_val - stmt_val, 2),
                "effective_price_usd": eff_price,
                "price_source": price_source,
                "unrealized_gain_usd": unrealized_gain_usd,
                "unrealized_gain_pct": unrealized_gain_pct,
                "tax_lot_assumption": (
                    "tax_advantaged"
                    if tax_bucket != "taxable"
                    else ("short_term_override" if h.get("has_short_term_lots") else "long_term_default")
                ),
                "asset_kind": asset_kind,
                "classification_source": cls_source,
                "splits": split_details,
                "is_cusip": is_cusip,
                "maturity_date": bond_meta["maturity_date"],
                "maturity_years": bond_meta["maturity_years"],
                "coupon_pct": bond_meta["coupon_pct"],
                "sector": (saved_cls or {}).get("sector") or (m_info or {}).get("sector") or "",
                "expense_ratio_pct": (saved_cls or {}).get("expense_ratio_pct")
                if (saved_cls or {}).get("expense_ratio_pct") is not None
                else (m_info or {}).get("expense_ratio_pct"),
            }
            acc_holdings_out.append(h_out)
            enriched_holdings.append(h_out)

        days_old = _days_since(snap["as_of_date"], today=today) if snap else None
        is_stale = days_old is not None and days_old > cadence_days
        enriched_accounts.append(
            {
                **acc,
                "latest_snapshot": snap,
                "as_of_date": snap["as_of_date"] if snap else "",
                "days_old": days_old,
                "is_stale": is_stale,
                "total_value_usd": round(acc_value, 2),
                "statement_total_usd": round(acc_stmt_value, 2),
                "holdings_count": len(acc_holdings_out),
                "holdings": acc_holdings_out,
            }
        )

    total_value_usd = round(total_value_usd, 2)
    core_value_usd = round(core_value_usd, 2)
    legacy_value_usd = round(legacy_value_usd, 2)
    legacy_pct_of_total = round((legacy_value_usd / total_value_usd * 100.0), 2) if total_value_usd > 0 else 0.0
    allocation_base_usd = core_value_usd if legacy_mode == "carve_out" else total_value_usd
    statement_total_usd = round(statement_total_usd, 2)

    # Flag staggered statement dates (if one account is >45 days older than the newest account)
    dated_accounts = [a for a in enriched_accounts if a["days_old"] is not None]
    min_days_old = min((a["days_old"] for a in dated_accounts), default=None)
    for a in enriched_accounts:
        if min_days_old is not None and a["days_old"] is not None and (a["days_old"] - min_days_old) > 45:
            a["is_stale"] = True

    # Build Allocation Breakdown (leaves + parent rollups) against allocation_base_usd (Core under carve_out)
    abs_band = float(policy.get("drift_abs_threshold_pct") or 3.0)
    rel_band = float(policy.get("drift_rel_threshold_pct") or 25.0)

    def _eval_bucket(b: dict[str, Any], actual_usd: float, target_pct: float, is_leaf: bool) -> dict[str, Any]:
        actual_pct = (actual_usd / allocation_base_usd * 100.0) if allocation_base_usd > 0 else 0.0
        target_usd = allocation_base_usd * (target_pct / 100.0)
        drift_pct = actual_pct - target_pct
        drift_usd = actual_usd - target_usd
        rel_drift_pct = (abs(drift_pct) / target_pct * 100.0) if target_pct > 0 else (100.0 if actual_pct > 0 else 0.0)
        breached = allocation_base_usd > 0 and (
            abs(drift_pct) >= abs_band or (target_pct > 0 and rel_drift_pct >= rel_band)
        )
        status = "on_target"
        if breached:
            status = "overweight" if drift_pct > 0 else "underweight"
        return {
            "id": b["id"],
            "parent_id": b.get("parent_id"),
            "slug": b["slug"],
            "name": b["name"],
            "color": b.get("color") or "#1c6b5e",
            "is_leaf": is_leaf,
            "is_flyer_sleeve": bool(b.get("is_flyer_sleeve")),
            "preferred_tax_bucket": b.get("preferred_tax_bucket") or "any",
            "proxy_tickers": b.get("proxy_tickers") or [],
            "target_pct": round(target_pct, 2),
            "target_usd": round(target_usd, 2),
            "actual_usd": round(actual_usd, 2),
            "actual_pct": round(actual_pct, 2),
            "drift_pct": round(drift_pct, 2),
            "drift_usd": round(drift_usd, 2),
            "relative_drift_pct": round(rel_drift_pct, 1),
            "breached": breached,
            "status": status,
            "tax_breakdown": {
                k: round(v, 2) for k, v in leaf_tax_breakdown.get(b["id"], {}).items()
            }
            if is_leaf
            else {},
        }

    allocation_rows: list[dict[str, Any]] = []
    children_by_parent: dict[str, list[dict[str, Any]]] = {}
    for b in target_buckets:
        if b.get("parent_id"):
            children_by_parent.setdefault(b["parent_id"], []).append(b)

    for b in target_buckets:
        if b["id"] in leaf_ids:
            allocation_rows.append(_eval_bucket(b, leaf_actual_usd.get(b["id"], 0.0), float(b["target_pct"]), True))
        else:
            kids = children_by_parent.get(b["id"], [])
            sum_actual = sum(leaf_actual_usd.get(k["id"], 0.0) for k in kids)
            sum_target = sum(float(k["target_pct"]) for k in kids) if kids else float(b["target_pct"])
            allocation_rows.append(_eval_bucket(b, sum_actual, sum_target, False))

    leaf_allocations = [r for r in allocation_rows if r["is_leaf"]]
    target_sum_pct = round(sum(r["target_pct"] for r in leaf_allocations), 2)

    # Tax Bucket Summary
    tax_buckets_summary = [
        {
            "key": key,
            "label": {"taxable": "Taxable", "tax_deferred": "Tax-Deferred (IRA / 401k)", "tax_free": "Tax-Free (Roth / HSA)"}[key],
            "value_usd": round(tax_bucket_totals.get(key, 0.0), 2),
            "pct": round((tax_bucket_totals.get(key, 0.0) / total_value_usd * 100.0), 2) if total_value_usd > 0 else 0.0,
        }
        for key in ("taxable", "tax_deferred", "tax_free")
    ]

    # Sector Exposure: Core (ex-Legacy when carved out) AND True Total Net Worth (incl. Legacy)
    sector_map_for_core = core_sector_usd if legacy_mode == "carve_out" else total_sector_usd
    sector_denom_for_core = allocation_base_usd if allocation_base_usd > 0 else total_value_usd
    sector_exposure: list[dict[str, Any]] = [
        {
            "sector": sec,
            "value_usd": round(val, 2),
            "pct": round((val / sector_denom_for_core * 100.0), 2) if sector_denom_for_core > 0 else 0.0,
        }
        for sec, val in sorted(sector_map_for_core.items(), key=lambda kv: kv[1], reverse=True)
        if val > 0
    ]
    total_sector_exposure: list[dict[str, Any]] = [
        {
            "sector": sec,
            "value_usd": round(val, 2),
            "pct": round((val / total_value_usd * 100.0), 2) if total_value_usd > 0 else 0.0,
        }
        for sec, val in sorted(total_sector_usd.items(), key=lambda kv: kv[1], reverse=True)
        if val > 0
    ]

    # Single Stocks (Core / non-legacy — measured against allocation_base_usd so Legacy doesn't trigger false breaches)
    single_stocks = sorted(
        [
            {
                **rec,
                "value_usd": round(rec["value_usd"], 2),
                "pct": round((rec["value_usd"] / allocation_base_usd * 100.0), 2) if allocation_base_usd > 0 else 0.0,
            }
            for rec in core_single_stock_totals.values()
        ],
        key=lambda x: x["value_usd"],
        reverse=True,
    )

    legacy_rows: list[dict[str, Any]] = [
        {
            "ticker": rec["ticker"],
            "name": rec["name"],
            "value_usd": round(rec["value_usd"], 2),
            "pct_of_total": round((rec["value_usd"] / total_value_usd * 100.0), 2) if total_value_usd > 0 else 0.0,
            "cost_basis_usd": round(rec["cost_basis_usd"], 2) if rec["has_cost_basis"] else None,
            "unrealized_gain_usd": round(rec["unrealized_gain_usd"], 2) if rec["has_cost_basis"] else None,
            "daf_priority": rec["daf_priority"],
            "accounts": rec["accounts"],
        }
        for rec in legacy_totals_by_sym.values()
    ]
    legacy_holdings_summary = sorted(
        legacy_rows,
        key=lambda x: float(x["value_usd"]),
        reverse=True,
    )

    # Policy Guardrails (evaluated on Manageable Core when carved out)
    flyer_rows = [r for r in leaf_allocations if r["is_flyer_sleeve"]]
    flyer_actual_pct = round(sum(r["actual_pct"] for r in flyer_rows), 2)
    flyer_actual_usd = round(sum(r["actual_usd"] for r in flyer_rows), 2)
    max_flyer_pct = float(policy.get("max_flyer_sleeve_pct") or 5.0)
    max_single_pct = float(policy.get("max_single_stock_pct") or 2.5)
    max_sector_pct = float(policy.get("max_sector_pct") or 30.0)

    top_single = single_stocks[0] if single_stocks else None
    top_sector = sector_exposure[0] if sector_exposure else None
    basis_tag = " (Core)" if (legacy_value_usd > 0 and legacy_mode == "carve_out") else ""

    guardrails = [
        {
            "key": "flyer_sleeve",
            "label": f"Flyers / Individual Stocks Sleeve{basis_tag}",
            "current_pct": flyer_actual_pct,
            "limit_pct": max_flyer_pct,
            "status": "breach" if flyer_actual_pct > max_flyer_pct else ("warn" if flyer_actual_pct >= max_flyer_pct * 0.85 else "pass"),
            "detail": f"{flyer_actual_pct:.2f}% (${flyer_actual_usd:,.0f}) vs {max_flyer_pct:.1f}% cap",
        },
        {
            "key": "single_stock",
            "label": f"Largest Single Stock{basis_tag}",
            "current_pct": top_single["pct"] if top_single else 0.0,
            "limit_pct": max_single_pct,
            "status": (
                "breach"
                if (top_single and top_single["pct"] > max_single_pct)
                else ("warn" if (top_single and top_single["pct"] >= max_single_pct * 0.85) else "pass")
            ),
            "detail": (
                f"{top_single['ticker']} at {top_single['pct']:.2f}% (${top_single['value_usd']:,.0f}) vs {max_single_pct:.1f}% cap"
                if top_single
                else f"No direct Core single stocks held (cap {max_single_pct:.1f}%)"
            ),
        },
        {
            "key": "sector_cap",
            "label": f"Top Sector Exposure{basis_tag}",
            "current_pct": top_sector["pct"] if top_sector else 0.0,
            "limit_pct": max_sector_pct,
            "status": (
                "breach"
                if (top_sector and top_sector["pct"] > max_sector_pct)
                else ("warn" if (top_sector and top_sector["pct"] >= max_sector_pct * 0.9) else "pass")
            ),
            "detail": (
                f"{top_sector['sector']} at {top_sector['pct']:.1f}% vs {max_sector_pct:.1f}% cap"
                if top_sector
                else f"No sector exposure mapped (cap {max_sector_pct:.1f}%)"
            ),
        },
    ]
    if legacy_value_usd > 0:
        top_total_sec = total_sector_exposure[0] if total_sector_exposure else None
        sec_note = f" · Total top sector incl. legacy: {top_total_sec['sector']} {top_total_sec['pct']:.1f}%" if top_total_sec else ""
        guardrails.append(
            {
                "key": "legacy_attrition",
                "label": "Legacy / Attrition-Only Sleeve",
                "current_pct": legacy_pct_of_total,
                "limit_pct": 100.0,
                "status": "pass",
                "detail": f"${legacy_value_usd:,.0f} ({legacy_pct_of_total:.1f}% of Total Net Worth; exempt from auto-rebalance){sec_note}",
            }
        )

    # Plain-English Drift & Asset Location Callouts
    callouts: list[dict[str, str]] = []
    breached_over = sorted([r for r in leaf_allocations if r["status"] == "overweight"], key=lambda r: r["drift_pct"], reverse=True)
    breached_under = sorted([r for r in leaf_allocations if r["status"] == "underweight"], key=lambda r: r["drift_pct"])
    if breached_over or breached_under:
        parts = []
        if breached_over:
            o = breached_over[0]
            parts.append(f"{o['name']} is +{o['drift_pct']:.1f}% (+${o['drift_usd']:,.0f}) overweight")
        if breached_under:
            u = breached_under[0]
            parts.append(f"{u['name']} is {u['drift_pct']:.1f}% (-${abs(u['drift_usd']):,.0f}) underweight")
        callouts.append(
            {
                "severity": "warn",
                "title": "Rebalance Recommended",
                "body": f"{'; '.join(parts)} — outside your ±{abs_band:.1f}% / {rel_band:.0f}% relative drift band.",
            }
        )
    elif total_value_usd > 0:
        callouts.append(
            {
                "severity": "ok",
                "title": "Within Drift Bands",
                "body": f"All target buckets are within your ±{abs_band:.1f}% absolute / {rel_band:.0f}% relative tolerance bands.",
            }
        )

    # Asset location hint (e.g. Bonds sitting in Taxable when Tax-Deferred exists)
    bond_rows = [r for r in leaf_allocations if "bond" in r["slug"].lower() or "fixed" in r["name"].lower()]
    if bond_rows and tax_bucket_totals["tax_deferred"] > 0:
        taxable_bonds = sum(r["tax_breakdown"].get("taxable", 0.0) for r in bond_rows)
        if taxable_bonds > 2000 and total_value_usd > 0 and taxable_bonds / total_value_usd > 0.03:
            callouts.append(
                {
                    "severity": "info",
                    "title": "Asset Location Tip",
                    "body": f"You hold ${taxable_bonds:,.0f} of bonds in Taxable accounts; shifting bond weight into Tax-Deferred accounts during rebalances reduces annual ordinary-income tax drag.",
                }
            )

    stale_accounts = [a["name"] for a in enriched_accounts if a["is_stale"]]
    if stale_accounts:
        callouts.append(
            {
                "severity": "info",
                "title": "Stale Account Snapshots",
                "body": f"Consider dropping in fresh statements for: {', '.join(stale_accounts)}.",
            }
        )

    if abs(target_sum_pct - 100.0) > 0.05:
        callouts.append(
            {
                "severity": "warn",
                "title": "Target Weights Do Not Sum to 100%",
                "body": f"Your leaf target buckets currently sum to {target_sum_pct:.2f}%. Adjust them in Targets & Policy so rebalancing math is exact.",
            }
        )

    # Historical Net-Worth & Legacy Attrition Timeline across snapshots
    timeline = _build_snapshot_timeline(all_snapshots)
    attrition_delta_pct: float | None = None
    dated_legacy_pts = [pt for pt in timeline if pt.get("legacy_value_usd", 0.0) > 0]
    if len(dated_legacy_pts) >= 2:
        attrition_delta_pct = round(dated_legacy_pts[-1]["legacy_pct"] - dated_legacy_pts[0]["legacy_pct"], 2)

    return {
        "pricing_mode": "live" if use_live else "statement",
        "legacy_handling_mode": legacy_mode,
        "total_value_usd": total_value_usd,
        "core_value_usd": core_value_usd,
        "legacy_value_usd": legacy_value_usd,
        "legacy_pct_of_total": legacy_pct_of_total,
        "allocation_base_usd": round(allocation_base_usd, 2),
        "statement_total_usd": statement_total_usd,
        "live_delta_usd": round(total_value_usd - statement_total_usd, 2),
        "live_priced_count": live_priced_count,
        "total_quoted_eligible": total_quoted_eligible,
        "latest_quote_as_of": latest_quote_ts,
        "total_cost_basis_usd": round(total_cost_basis_usd, 2) if cost_basis_covered_usd > 0 else None,
        "total_unrealized_gain_usd": round(cost_basis_covered_usd - total_cost_basis_usd, 2)
        if cost_basis_covered_usd > 0
        else None,
        "target_sum_pct": target_sum_pct,
        "accounts": enriched_accounts,
        "holdings": enriched_holdings,
        "allocations": allocation_rows,
        "leaf_allocations": leaf_allocations,
        "tax_buckets": tax_buckets_summary,
        "sector_exposure": sector_exposure[:12],
        "total_sector_exposure": total_sector_exposure[:12],
        "single_stocks": single_stocks,
        "legacy_summary": {
            "total_value_usd": legacy_value_usd,
            "pct_of_total": legacy_pct_of_total,
            "attrition_delta_pct": attrition_delta_pct,
            "holdings": legacy_holdings_summary,
        },
        "guardrails": guardrails,
        "callouts": callouts,
        "timeline": timeline,
        "drift_count": sum(1 for r in leaf_allocations if r["breached"]),
    }


def _build_snapshot_timeline(all_snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Carry forward each account's latest total and legacy values across distinct snapshot dates."""
    if not all_snapshots:
        return []
    ordered = sorted(all_snapshots, key=lambda s: (s["as_of_date"], s["created_at"]))
    distinct_dates = sorted({s["as_of_date"] for s in ordered})
    latest_by_acct: dict[str, tuple[float, float]] = {}
    idx = 0
    points: list[dict[str, Any]] = []
    for dt in distinct_dates:
        while idx < len(ordered) and ordered[idx]["as_of_date"] <= dt:
            s = ordered[idx]
            latest_by_acct[s["account_id"]] = (
                float(s["computed_total_usd"] or 0.0),
                float(s.get("legacy_total_usd") or 0.0),
            )
            idx += 1
        tot = round(sum(v[0] for v in latest_by_acct.values()), 2)
        leg = round(sum(v[1] for v in latest_by_acct.values()), 2)
        points.append(
            {
                "date": dt,
                "total_value_usd": tot,
                "core_value_usd": round(max(0.0, tot - leg), 2),
                "legacy_value_usd": leg,
                "legacy_pct": round((leg / tot * 100.0), 2) if tot > 0 else 0.0,
                "accounts_included": len(latest_by_acct),
            }
        )
    return points


# ── Interim Snapshot Application ──────────────────────────────────────────────


def apply_completed_plan_as_interim_snapshots(
    db: Database, user_id: str, plan_id: str, *, today: date | None = None
) -> list[dict[str, Any]]:
    """Create interim_rebalance snapshots for accounts that have completed checklist actions."""
    with db.transaction():
        return _apply_interim(db, user_id, plan_id, today=today)


def _apply_interim(db: Database, user_id: str, plan_id: str, *, today: date | None) -> list[dict[str, Any]]:
    plan = db.get_rebalance_plan(user_id, plan_id)
    if not plan:
        raise ValueError("Rebalance plan not found")
    completed = [a for a in plan["actions"] if a["is_completed"] and a.get("account_id")]
    if not completed:
        raise ValueError("Check off at least one account-linked trade before applying as an interim snapshot.")

    latest_by_acct = {
        entry["account"]["id"]: entry for entry in db.get_latest_snapshots_per_account(user_id)
    }
    by_acct: dict[str, list[dict[str, Any]]] = {}
    for act in completed:
        if act.get("interim_snapshot_id"):
            continue
        by_acct.setdefault(act["account_id"], []).append(act)

    today_str = (today or date.today()).isoformat()
    created_snaps: list[dict[str, Any]] = []

    for acc_id, acts in by_acct.items():
        entry = latest_by_acct.get(acc_id)
        if not entry:
            raise ValueError("A completed trade is linked to an unavailable or archived account.")
        holdings_copy: list[dict[str, Any]] = [
            {
                "ticker": str(h["ticker"] or ""),
                "name": h["name"],
                "shares": h["shares"],
                "price_usd": h["price_usd"],
                "market_value_usd": float(h["market_value_usd"]),
                "cost_basis_usd": h["cost_basis_usd"],
                "has_short_term_lots": h["has_short_term_lots"],
                "is_cash": h["is_cash"],
                "rebalance_policy": h.get("rebalance_policy", "normal"),
                "daf_priority": h.get("daf_priority", False),
                "notes": h["notes"],
            }
            for h in entry["holdings"]
        ]

        for act in acts:
            amt = float(act["executed_amount_usd"] if act.get("executed_amount_usd") is not None else act["amount_usd"])
            sym = (act.get("ticker") or "").strip().upper()
            px = act.get("est_price_usd")
            if not math.isfinite(amt) or amt <= 0 or not sym:
                raise ValueError("A completed trade requires a ticker and positive executed amount.")
            if act["action"] in {"donate_daf", "sell"}:
                # A statement can include multiple lots of the same ticker. Never credit
                # proceeds for a missing holding or for more than the recorded position.
                remaining = amt
                for lot in holdings_copy:
                    if lot["ticker"].upper() != sym or lot["is_cash"] or lot["market_value_usd"] <= 0:
                        continue
                    old_val = lot["market_value_usd"]
                    removed = min(old_val, remaining)
                    remaining = round(remaining - removed, 2)
                    lot["market_value_usd"] = round(old_val - removed, 2)
                    ratio = lot["market_value_usd"] / old_val
                    if lot["shares"] is not None:
                        lot["shares"] = round(float(lot["shares"]) * ratio, 6)
                    if lot["cost_basis_usd"] is not None:
                        lot["cost_basis_usd"] = round(float(lot["cost_basis_usd"]) * ratio, 2)
                    if not remaining:
                        break
                if remaining:
                    raise ValueError(f"Insufficient {sym} in {entry['account']['name']} for this trade.")
                # DAF gifts and sales for external withdrawal leave the account.
                if act["action"] == "sell" and act.get("target_ticker") != "CASH":
                    cash_h = next((h for h in holdings_copy if h["is_cash"]), None)
                    if cash_h:
                        cash_h["market_value_usd"] = round(cash_h["market_value_usd"] + amt, 2)
                    else:
                        holdings_copy.append(
                            {
                                "ticker": "CASH",
                                "name": "Account Cash",
                                "shares": None,
                                "price_usd": 1.0,
                                "market_value_usd": round(amt, 2),
                                "cost_basis_usd": round(amt, 2),
                                "has_short_term_lots": False,
                                "is_cash": True,
                                "rebalance_policy": "normal",
                                "daf_priority": False,
                                "notes": "Rebalance cash proceeds",
                            }
                        )
            elif act["action"] == "buy":
                cash_h = next((h for h in holdings_copy if h["is_cash"] and h["market_value_usd"] > 0), None)
                rationale_l = (act.get("rationale") or "").lower()
                if cash_h and "new cash" not in rationale_l and "cash-swap" not in rationale_l:
                    cash_h["market_value_usd"] = max(0.0, round(cash_h["market_value_usd"] - amt, 2))
                match = next((h for h in holdings_copy if h["ticker"].upper() == sym and not h["is_cash"]), None)
                add_shares = (amt / float(px)) if (px and float(px) > 0) else None
                if add_shares is None and act.get("est_shares") and amt == act["amount_usd"]:
                    add_shares = float(act["est_shares"])
                if match:
                    match["market_value_usd"] = round(match["market_value_usd"] + amt, 2)
                    if match["shares"] is not None and add_shares is not None:
                        match["shares"] = round(float(match["shares"]) + add_shares, 6)
                    else:
                        # Live valuation must fall back to the full statement value.
                        match["shares"] = None
                    if match["cost_basis_usd"] is not None:
                        match["cost_basis_usd"] = round(float(match["cost_basis_usd"]) + amt, 2)
                    if entry["account"]["tax_bucket"] == "taxable":
                        match["has_short_term_lots"] = True
                else:
                    holdings_copy.append(
                        {
                            "ticker": sym,
                            "name": sym,
                            "shares": round(add_shares, 6) if add_shares is not None else None,
                            "price_usd": float(px) if px else None,
                            "market_value_usd": round(amt, 2),
                            "cost_basis_usd": round(amt, 2),
                            "has_short_term_lots": entry["account"]["tax_bucket"] == "taxable",
                            "is_cash": False,
                            "notes": f"Added via rebalance plan {plan['title']}",
                        }
                    )

            else:
                raise ValueError("Unsupported trade action.")

        cleaned_holdings = [h for h in holdings_copy if h["market_value_usd"] != 0]
        snap = db.create_snapshot(
            user_id,
            account_id=acc_id,
            as_of_date=today_str,
            holdings=cleaned_holdings,
            source_type="interim_rebalance",
            source_filename=f"Rebalance: {plan['title']}",
            notes=f"Interim snapshot generated from {len(acts)} completed rebalance action(s).",
        )
        db.mark_actions_applied(user_id, plan_id, [a["id"] for a in acts], snap["id"])
        created_snaps.append(snap)

    return created_snaps


# ── What-If / Flyer Sizing Analyzer ───────────────────────────────────────────


def _compute_portfolio_risk_metrics(
    *,
    holdings: list[dict[str, Any]],
    candidate_ticker: str,
    trade_usd: float,
    trim_holding_id: str,
    post_total_usd: float,
    market_cache: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Compute historical volatility, correlation, beta, and risk delta using aligned weekly returns."""
    cand_sym = candidate_ticker.strip().upper()
    cand_info = market_cache.get(cand_sym) or {}
    cand_returns = {r["d"]: float(r["r"]) for r in (cand_info.get("returns") or [])}

    # Aggregate portfolio weights by symbol for holdings with return series
    before_by_sym: dict[str, float] = {}
    after_by_sym: dict[str, float] = {}
    total_before = sum(float(h["effective_value_usd"]) for h in holdings)

    for h in holdings:
        sym = (h.get("ticker") or "").strip().upper()
        val = float(h["effective_value_usd"])
        if not sym:
            continue
        before_by_sym[sym] = before_by_sym.get(sym, 0.0) + val
        adj_val = max(0.0, val - trade_usd) if h["id"] == trim_holding_id else val
        after_by_sym[sym] = after_by_sym.get(sym, 0.0) + adj_val

    after_by_sym[cand_sym] = after_by_sym.get(cand_sym, 0.0) + trade_usd

    # Find symbols that have cached return series
    series_map: dict[str, dict[str, float]] = {}
    for sym in set(before_by_sym) | set(after_by_sym) | {cand_sym}:
        rec = market_cache.get(sym)
        if rec and rec.get("returns"):
            series_map[sym] = {r["d"]: float(r["r"]) for r in rec["returns"]}

    covered_before_usd = sum(v for s, v in before_by_sym.items() if s in series_map)
    coverage_pct = round((covered_before_usd / total_before * 100.0), 1) if total_before > 0 else 0.0

    # Align on dates shared by candidate and at least half of covered holdings
    cand_vol = cand_info.get("annual_vol_pct")
    cand_dd = cand_info.get("max_drawdown_pct")
    cand_beta = cand_info.get("beta")

    if not cand_returns or not series_map or total_before <= 0 or post_total_usd <= 0:
        return {
            "available": False,
            "coverage_pct": coverage_pct,
            "candidate_annual_vol_pct": cand_vol,
            "candidate_max_drawdown_pct": cand_dd,
            "candidate_beta": cand_beta,
            "portfolio_vol_before_pct": None,
            "portfolio_vol_after_pct": None,
            "portfolio_vol_delta_pct": None,
            "correlation_to_portfolio": None,
            "note": "Click Refresh Prices / Analytics to fetch 3-year historical return series for volatility & correlation modeling.",
        }

    # Build aligned date index across candidate + top covered portfolio symbols
    active_syms = [s for s in before_by_sym if s in series_map and before_by_sym[s] > 0]
    common_dates = set(cand_returns.keys())
    for s in active_syms:
        if len(common_dates & set(series_map[s].keys())) >= 24:
            common_dates &= set(series_map[s].keys())
    ordered_dates = sorted(common_dates)

    if len(ordered_dates) < 20:
        return {
            "available": False,
            "coverage_pct": coverage_pct,
            "candidate_annual_vol_pct": cand_vol,
            "candidate_max_drawdown_pct": cand_dd,
            "candidate_beta": cand_beta,
            "portfolio_vol_before_pct": None,
            "portfolio_vol_after_pct": None,
            "portfolio_vol_delta_pct": None,
            "correlation_to_portfolio": None,
            "note": "Not enough overlapping return history yet to compute portfolio correlation.",
        }

    # Uncovered / cash portion modeled as 0-vol cash so weights sum cleanly to total portfolio
    n_dates = len(ordered_dates)
    port_before = [0.0] * n_dates
    port_after = [0.0] * n_dates
    cand_vec = [float(cand_returns[d]) for d in ordered_dates]

    for s, val in before_by_sym.items():
        if s in series_map and all(d in series_map[s] for d in ordered_dates):
            w = val / total_before
            s_map = series_map[s]
            for idx, d in enumerate(ordered_dates):
                port_before[idx] += w * float(s_map[d])

    for s, val in after_by_sym.items():
        if s in series_map and all(d in series_map[s] for d in ordered_dates):
            w = val / post_total_usd
            s_map = series_map[s]
            for idx, d in enumerate(ordered_dates):
                port_after[idx] += w * float(s_map[d])

    std_before = _sample_std(port_before)
    std_after = _sample_std(port_after)
    std_cand = _sample_std(cand_vec)
    vol_before = std_before * math.sqrt(52.0) * 100.0
    vol_after = std_after * math.sqrt(52.0) * 100.0
    cand_vol_calc = std_cand * math.sqrt(52.0) * 100.0

    corr: float | None = None
    if std_before > 1e-9 and std_cand > 1e-9:
        c = _pearson_corr(port_before, cand_vec)
        if math.isfinite(c):
            corr = round(c, 3)

    return {
        "available": True,
        "weeks_analyzed": len(ordered_dates),
        "coverage_pct": coverage_pct,
        "candidate_annual_vol_pct": round(cand_vol if cand_vol is not None else cand_vol_calc, 2),
        "candidate_max_drawdown_pct": cand_dd,
        "candidate_beta": cand_beta,
        "portfolio_vol_before_pct": round(vol_before, 2),
        "portfolio_vol_after_pct": round(vol_after, 2),
        "portfolio_vol_delta_pct": round(vol_after - vol_before, 2),
        "correlation_to_portfolio": corr,
        "note": f"Based on {len(ordered_dates)} aligned weekly returns covering {coverage_pct:.0f}% of existing holdings.",
    }


def analyze_whatif_scenario(
    *,
    overview: dict[str, Any],
    target_buckets: list[dict[str, Any]],
    policy: dict[str, Any],
    market_cache: dict[str, dict[str, Any]],
    ticker: str,
    funding_source: str = "new_cash",
    target_account_id: str = "",
    trim_holding_id: str = "",
    sizing_mode: str = "pct_portfolio",
    sizing_value: float = 1.5,
) -> dict[str, Any]:
    """Quantify allocation drift, policy caps, indirect ETF/sector overlap, risk, and stress tests for a flyer."""
    cand_sym = (ticker or "").strip().upper()
    if not cand_sym:
        raise ValueError("Ticker is required for What-If analysis.")

    whatif_basis = str(policy.get("whatif_basis") or "core")
    if whatif_basis not in {"core", "total"}:
        whatif_basis = "core"
    total_net_worth = float(overview["total_value_usd"] or 0.0)
    raw_core = overview.get("core_value_usd")
    core_value = float(raw_core) if raw_core is not None else total_net_worth
    legacy_value = float(overview.get("legacy_value_usd") or 0.0)
    use_core_basis = (whatif_basis == "core") and (core_value > 0)
    current_total = core_value if use_core_basis else total_net_worth
    holdings = overview["holdings"]
    basis_holdings = [h for h in holdings if h.get("rebalance_policy") != "attrition_only"] if use_core_basis else holdings
    accounts = overview["accounts"]
    leaf_allocs = overview["leaf_allocations"]
    flyer_b = _flyer_bucket(target_buckets) or (leaf_allocs[-1] if leaf_allocs else None)
    flyer_bid = flyer_b["id"] if flyer_b else ""

    cand_info = market_cache.get(cand_sym) or {}
    cand_price = cand_info.get("quote_price")
    cand_name = cand_info.get("name") or cand_sym
    cand_sector = cand_info.get("sector") or (
        "Technology" if cand_sym in {"NVDA", "AMD", "AVGO", "INTC", "TSM"} else ""
    )
    cand_industry = cand_info.get("industry") or (
        "Semiconductors" if cand_sym in {"NVDA", "AMD", "AVGO", "INTC", "TSM"} else ""
    )

    max_flyer_pct = float(policy.get("max_flyer_sleeve_pct") or 5.0)
    max_single_pct = float(policy.get("max_single_stock_pct") or 2.5)
    max_sector_pct = float(policy.get("max_sector_pct") or 30.0)

    # Resolve trade dollar size from sizing_mode
    val = max(0.0, float(sizing_value or 0.0))
    if sizing_mode == "usd":
        trade_usd = round(val, 2)
    elif sizing_mode == "pct_flyer_sleeve":
        flyer_cap_usd = current_total * (max_flyer_pct / 100.0)
        trade_usd = round(flyer_cap_usd * (val / 100.0), 2)
    else:  # pct_portfolio
        if funding_source == "new_cash" and val < 95.0:
            # Exact algebra so trade_usd / (current_total + trade_usd) == val/100
            trade_usd = round(current_total * (val / 100.0) / max(0.01, 1.0 - val / 100.0), 2) if current_total > 0 else 0.0
        else:
            trade_usd = round(current_total * (val / 100.0), 2)

    # Funding source details & taxable trim estimate
    trim_holding = next((h for h in holdings if h["id"] == trim_holding_id), None) if funding_source == "trim_holding" else None
    target_account = next((a for a in accounts if a["id"] == target_account_id), None)
    if target_account is None and trim_holding is not None:
        target_account = next((a for a in accounts if a["id"] == trim_holding["account_id"]), None)
    if target_account is None and accounts:
        # Prefer Roth/Tax-Free for asymmetric upside flyers if available, else Taxable
        target_account = next((a for a in accounts if a["tax_bucket"] == "tax_free"), accounts[0])

    funding_note = ""
    est_funding_tax_usd = 0.0
    if funding_source == "new_cash":
        post_total = round(current_total + trade_usd, 2)
        funding_note = f"Funded with ${trade_usd:,.0f} new cash into {target_account['name'] if target_account else 'selected account'} ($0 tax impact)."
    elif funding_source == "account_cash":
        post_total = current_total
        acct_cash = sum(h["effective_value_usd"] for h in holdings if h.get("is_cash") and (not target_account or h["account_id"] == target_account["id"]))
        funding_note = (
            f"Funded from existing cash (${acct_cash:,.0f} available in {target_account['name'] if target_account else 'portfolio'})."
        )
        if trade_usd > acct_cash:
            funding_note += f" Note: exceeds available account cash by ${trade_usd - acct_cash:,.0f}."
    elif funding_source == "trim_holding" and trim_holding:
        post_total = current_total
        trade_usd = min(trade_usd, float(trim_holding["effective_value_usd"]))
        if trim_holding["tax_bucket"] == "taxable" and trim_holding.get("unrealized_gain_usd") is not None and trim_holding["effective_value_usd"] > 0:
            prop_gain = float(trim_holding["unrealized_gain_usd"]) * (trade_amt_ratio := trade_usd / float(trim_holding["effective_value_usd"]))
            _ = trade_amt_ratio
            rate = float(policy.get("default_stcg_rate_pct" if trim_holding.get("has_short_term_lots") else "default_ltcg_rate_pct") or 15.0) / 100.0
            if prop_gain > 0:
                est_funding_tax_usd = round(prop_gain * rate, 2)
                funding_note = (
                    f"Trimming ${trade_usd:,.0f} of {trim_holding['ticker'] or trim_holding['name']} in Taxable {trim_holding['account_name']} "
                    f"(est. +${prop_gain:,.0f} gain, ~${est_funding_tax_usd:,.0f} tax)."
                )
            else:
                funding_note = f"Trimming ${trade_usd:,.0f} of {trim_holding['ticker'] or trim_holding['name']} at an unrealized loss (~-${abs(prop_gain):,.0f}; $0 tax)."
        else:
            funding_note = f"Trimming ${trade_usd:,.0f} of {trim_holding['ticker'] or trim_holding['name']} inside {trim_holding['account_name']} ($0 tax)."
    else:
        post_total = current_total
        funding_note = "Select a holding to trim or switch funding to New Cash."

    trade_pct_portfolio = round((trade_usd / post_total * 100.0), 2) if post_total > 0 else 0.0
    post_net_worth = round(total_net_worth + trade_usd, 2) if funding_source == "new_cash" else total_net_worth
    trade_pct_total_net_worth = round((trade_usd / post_net_worth * 100.0), 2) if post_net_worth > 0 else 0.0
    est_shares = round(trade_usd / float(cand_price), 4) if cand_price and float(cand_price) > 0 else None

    # Before vs. After Allocation Impact
    after_bucket_usd = {b["id"]: float(b["actual_usd"]) for b in leaf_allocs}
    if flyer_bid in after_bucket_usd:
        after_bucket_usd[flyer_bid] += trade_usd
    if funding_source == "account_cash":
        cash_b = next((b for b in leaf_allocs if b["slug"] == "cash" or "cash" in b["name"].lower()), None)
        if cash_b:
            after_bucket_usd[cash_b["id"]] = max(0.0, after_bucket_usd[cash_b["id"]] - trade_usd)
    elif funding_source == "trim_holding" and trim_holding:
        for sp in trim_holding.get("splits") or []:
            bid = sp["bucket_id"]
            if bid in after_bucket_usd:
                after_bucket_usd[bid] = max(0.0, after_bucket_usd[bid] - trade_usd * float(sp["weight_pct"]) / 100.0)

    allocation_impact = []
    for b in leaf_allocs:
        after_usd = round(after_bucket_usd[b["id"]], 2)
        after_pct = round((after_usd / post_total * 100.0), 2) if post_total > 0 else 0.0
        allocation_impact.append(
            {
                "id": b["id"],
                "name": b["name"],
                "color": b["color"],
                "is_flyer_sleeve": b["is_flyer_sleeve"],
                "target_pct": b["target_pct"],
                "before_pct": b["actual_pct"],
                "after_pct": after_pct,
                "delta_pct": round(after_pct - b["actual_pct"], 2),
                "after_drift_pct": round(after_pct - b["target_pct"], 2),
            }
        )

    # Direct + Indirect ETF Overlap for this exact ticker & its sector!
    direct_existing_usd = round(
        sum(float(h["effective_value_usd"]) for h in holdings if (h.get("ticker") or "").upper() == cand_sym), 2
    )
    indirect_sources: list[dict[str, Any]] = []
    indirect_total_usd = 0.0
    for h in holdings:
        h_sym = (h.get("ticker") or "").upper()
        if not h_sym or h_sym == cand_sym:
            continue
        m = market_cache.get(h_sym) or {}
        top_h = m.get("top_holdings") or FALLBACK_ETF_PROFILES.get(h_sym, {}).get("top_holdings") or []
        match = next((item for item in top_h if str(item.get("symbol") or "").upper() == cand_sym), None)
        if match:
            wt_pct = float(match["weight_pct"])
            eff_usd = round(float(h["effective_value_usd"]) * wt_pct / 100.0, 2)
            if eff_usd > 0:
                indirect_total_usd += eff_usd
                indirect_sources.append(
                    {
                        "fund_ticker": h_sym,
                        "account_name": h["account_name"],
                        "fund_weight_pct": wt_pct,
                        "indirect_usd": eff_usd,
                    }
                )
    indirect_total_usd = round(indirect_total_usd, 2)
    total_effective_ticker_usd = round(direct_existing_usd + indirect_total_usd + trade_usd, 2)
    total_effective_ticker_pct = round((total_effective_ticker_usd / post_total * 100.0), 2) if post_total > 0 else 0.0
    direct_after_usd = round(direct_existing_usd + trade_usd, 2)
    direct_after_pct = round((direct_after_usd / post_total * 100.0), 2) if post_total > 0 else 0.0

    # Sector exposure before vs after
    sector_before_entry = next((s for s in overview["sector_exposure"] if s["sector"].lower() == cand_sector.lower()), None) if cand_sector else None
    sector_before_usd = float(sector_before_entry["value_usd"]) if sector_before_entry else 0.0
    sector_before_pct = float(sector_before_entry["pct"]) if sector_before_entry else 0.0
    sector_after_usd = round(sector_before_usd + trade_usd, 2)
    sector_after_pct = round((sector_after_usd / post_total * 100.0), 2) if post_total > 0 else 0.0

    # Flyer sleeve before vs after
    flyer_after_row = next((r for r in allocation_impact if r["id"] == flyer_bid), None)
    flyer_after_pct = flyer_after_row["after_pct"] if flyer_after_row else trade_pct_portfolio
    flyer_before_pct = flyer_after_row["before_pct"] if flyer_after_row else 0.0
    flyer_room_usd = max(0.0, round(post_total * (max_flyer_pct / 100.0) - (after_bucket_usd.get(flyer_bid, 0.0) - trade_usd), 2))
    single_room_usd = max(0.0, round(post_total * (max_single_pct / 100.0) - direct_existing_usd, 2))
    recommended_max_usd = round(min(flyer_room_usd, single_room_usd), 2)

    guardrail_checks = [
        {
            "key": "single_stock_cap",
            "label": f"{cand_sym} Single-Stock Cap (Direct)",
            "before_pct": round((direct_existing_usd / current_total * 100.0), 2) if current_total > 0 else 0.0,
            "after_pct": direct_after_pct,
            "limit_pct": max_single_pct,
            "status": "breach" if direct_after_pct > max_single_pct else ("warn" if direct_after_pct >= max_single_pct * 0.85 else "pass"),
            "detail": f"Direct {direct_after_pct:.2f}% (effective w/ ETFs: {total_effective_ticker_pct:.2f}%) vs {max_single_pct:.1f}% cap.",
        },
        {
            "key": "flyer_sleeve_cap",
            "label": "Total Flyers Sleeve Cap",
            "before_pct": flyer_before_pct,
            "after_pct": flyer_after_pct,
            "limit_pct": max_flyer_pct,
            "status": "breach" if flyer_after_pct > max_flyer_pct else ("warn" if flyer_after_pct >= max_flyer_pct * 0.85 else "pass"),
            "detail": f"Flyers sleeve moves {flyer_before_pct:.2f}% → {flyer_after_pct:.2f}% (cap {max_flyer_pct:.1f}%).",
        },
    ]
    if cand_sector:
        guardrail_checks.append(
            {
                "key": "sector_cap",
                "label": f"{cand_sector} Sector Exposure",
                "before_pct": sector_before_pct,
                "after_pct": sector_after_pct,
                "limit_pct": max_sector_pct,
                "status": "breach" if sector_after_pct > max_sector_pct else ("warn" if sector_after_pct >= max_sector_pct * 0.9 else "pass"),
                "detail": f"{cand_sector} moves {sector_before_pct:.1f}% → {sector_after_pct:.1f}% (cap {max_sector_pct:.1f}%).",
            }
        )

    # Risk & Correlation Math (computed against Manageable Core when whatif_basis == "core")
    risk_metrics = _compute_portfolio_risk_metrics(
        holdings=basis_holdings,
        candidate_ticker=cand_sym,
        trade_usd=trade_usd,
        trim_holding_id=trim_holding["id"] if trim_holding else "",
        post_total_usd=post_total,
        market_cache=market_cache,
    )

    # Concrete Dollar & Portfolio-Pct Stress Tests (include historical worst drawdown if known!)
    shock_specs = [
        ("Severe Crash (-60%)", -60.0),
        ("Sharp Drawdown (-50%)", -50.0),
        ("Pullback (-30%)", -30.0),
        ("Strong Rally (+50%)", 50.0),
        ("Doubles (+100%)", 100.0),
    ]
    hist_dd = risk_metrics.get("candidate_max_drawdown_pct")
    if hist_dd is not None and hist_dd < -10.0:
        shock_specs.insert(0, (f"3-Yr Historical Max Drawdown ({hist_dd:.0f}%)", float(hist_dd)))

    stress_tests = []
    for label, move_pct in shock_specs:
        # Include direct position + indirect overlap for total impact, and highlight flyer-only impact
        flyer_delta_usd = round(trade_usd * (move_pct / 100.0), 2)
        total_delta_usd = round(total_effective_ticker_usd * (move_pct / 100.0), 2)
        stress_tests.append(
            {
                "label": label,
                "move_pct": round(move_pct, 1),
                "flyer_delta_usd": flyer_delta_usd,
                "flyer_portfolio_pct": round((flyer_delta_usd / post_total * 100.0), 2) if post_total > 0 else 0.0,
                "total_exposure_delta_usd": total_delta_usd,
                "total_exposure_portfolio_pct": round((total_delta_usd / post_total * 100.0), 2) if post_total > 0 else 0.0,
            }
        )

    # Sizing Ladder Comparison (Starter 0.5%, Moderate 1.0%, Policy Max, Aggressive 4.0%)
    ladder_pcts = sorted({0.5, 1.0, round(max_single_pct, 2), min(5.0, round(max_single_pct * 1.5, 2))})
    sizing_ladder = []
    for lp in ladder_pcts:
        l_usd = round(current_total * (lp / 100.0), 2)
        l_total = current_total + l_usd if funding_source == "new_cash" else current_total
        l_port_pct = round((l_usd / l_total * 100.0), 2) if l_total > 0 else lp
        l_50_loss = round(l_usd * -0.5, 2)
        l_100_gain = round(l_usd * 1.0, 2)
        status = "pass"
        if (direct_existing_usd + l_usd) / max(1.0, l_total) * 100.0 > max_single_pct or l_usd > flyer_room_usd:
            status = "breach"
        sizing_ladder.append(
            {
                "pct_of_portfolio": l_port_pct,
                "amount_usd": l_usd,
                "est_shares": round(l_usd / float(cand_price), 2) if cand_price and float(cand_price) > 0 else None,
                "down_50_usd": l_50_loss,
                "up_100_usd": l_100_gain,
                "policy_status": status,
            }
        )

    # Account placement tip
    account_tip = (
        "Tax-Free (Roth IRA / HSA) shields big asymmetric upside from capital gains tax, though you cannot harvest losses if the flyer drops. "
        "Taxable lets you deduct capital losses against gains if it goes south, but taxes big winners."
    )

    return {
        "ticker": cand_sym,
        "name": cand_name,
        "sector": cand_sector,
        "industry": cand_industry,
        "quote_price": cand_price,
        "whatif_basis": "core" if use_core_basis else "total",
        "has_legacy_carveout": legacy_value > 0 and use_core_basis,
        "trade_usd": round(trade_usd, 2),
        "trade_pct_portfolio": trade_pct_portfolio,
        "trade_pct_total_net_worth": trade_pct_total_net_worth,
        "est_shares": est_shares,
        "post_total_usd": post_total,
        "post_net_worth_usd": post_net_worth,
        "funding_source": funding_source,
        "target_account": {
            "id": target_account["id"],
            "name": target_account["name"],
            "institution": target_account["institution"],
            "tax_bucket": target_account["tax_bucket"],
        }
        if target_account
        else None,
        "funding_note": funding_note,
        "est_funding_tax_usd": est_funding_tax_usd,
        "recommended_max_usd": recommended_max_usd,
        "recommended_max_pct": round((recommended_max_usd / max(1.0, post_total) * 100.0), 2),
        "overlap": {
            "direct_existing_usd": direct_existing_usd,
            "indirect_etf_usd": indirect_total_usd,
            "indirect_sources": indirect_sources,
            "total_effective_usd": total_effective_ticker_usd,
            "total_effective_pct": total_effective_ticker_pct,
            "sector_before_pct": sector_before_pct,
            "sector_after_pct": sector_after_pct,
        },
        "guardrails": guardrail_checks,
        "allocation_impact": allocation_impact,
        "risk_metrics": risk_metrics,
        "stress_tests": stress_tests,
        "sizing_ladder": sizing_ladder,
        "account_placement_tip": account_tip,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
