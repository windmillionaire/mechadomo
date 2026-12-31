"""Overview analytics, user settings, sample data, export, and cause bucket routes."""

from __future__ import annotations

import csv
import io
import shutil
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from app.portfolio_bridge import fetch_portfolio_context
from app.routes.deps import (
    build_user_overview,
    get_current_user,
    get_db,
    get_settings,
    request_tz,
    resolve_effective_user_settings,
)
from app.routes.schemas import (
    CauseCreateRequest,
    CauseUpdateRequest,
    ClearSampleRequest,
    SettingsUpdateRequest,
)
from toolbox_core.csv_safe import sanitize_csv_row
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.tz import today_in_tz

_OPTIONAL_CLEAR_BODY = Body(default=None)

router = APIRouter()


@router.get("/api/overview")
def api_overview(
    request: Request,
    timeframe: str = Query(default="12m"),
    year: int | None = Query(default=None),
    channel: str = Query(default="all"),
    custom_from: str = Query(default=""),
    custom_to: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    prefs_db = getattr(request.app.state, "suite_prefs_db", None)
    ref_today = today_in_tz(request_tz(request, user))
    ov, _ = build_user_overview(
        cfg,
        db,
        user,
        timeframe=timeframe,
        year=year,
        channel=channel,
        custom_from=custom_from,
        custom_to=custom_to,
        reference_date=ref_today,
        suite_prefs_db=prefs_db,
    )
    ov["causes"] = db.list_causes(user["id"])
    ov["checkpoints"] = db.list_daf_checkpoints(user["id"])[:10]
    ov["slates"] = db.list_slates(user["id"])
    ov["can_seed_sample"] = not db.has_user_data(user["id"])
    ov["import_batches"] = db.list_import_batches(user["id"], limit=15)
    return ov


@router.get("/api/portfolio-context")
def api_portfolio_context(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    ctx = fetch_portfolio_context(cfg, user["email"])
    return {"portfolio": ctx, "ok": bool(ctx.get("ok") and ctx.get("found"))}


@router.patch("/api/settings")
def api_update_settings(
    request: Request,
    body: SettingsUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    prefs_db = getattr(request.app.state, "suite_prefs_db", None)
    updates = body.model_dump(exclude_none=True)
    sync_flag = updates.pop("sync_suite_tax_rates", None)
    email = str(user.get("email") or "").strip().lower()

    if isinstance(prefs_db, SuitePrefsDB) and email:
        fin = prefs_db.get_prefs(email).get("finance_defaults") or {}
        if sync_flag is not None:
            enabled = bool(sync_flag)
            prefs_db.update_app_override(email, "giving", values={"sync_suite_tax_rates": enabled})
            if enabled:
                if "marginal_fed_state_rate_pct" not in updates and fin.get("marginal_tax_rate_pct") is not None:
                    updates["marginal_fed_state_rate_pct"] = float(fin["marginal_tax_rate_pct"])
                if "ltcg_rate_pct" not in updates and fin.get("ltcg_rate_pct") is not None:
                    updates["ltcg_rate_pct"] = float(fin["ltcg_rate_pct"])
        elif "marginal_fed_state_rate_pct" in updates or "ltcg_rate_pct" in updates:
            # Manual tax-rate override disables automatic Suite rate sync when diverging
            suite_marg = fin.get("marginal_tax_rate_pct")
            suite_ltcg = fin.get("ltcg_rate_pct")
            diverged = False
            if (
                "marginal_fed_state_rate_pct" in updates
                and suite_marg is not None
                and abs(float(updates["marginal_fed_state_rate_pct"]) - float(suite_marg)) > 0.01
            ):
                diverged = True
            if (
                "ltcg_rate_pct" in updates
                and suite_ltcg is not None
                and abs(float(updates["ltcg_rate_pct"]) - float(suite_ltcg)) > 0.01
            ):
                diverged = True
            if diverged:
                prefs_db.update_app_override(email, "giving", values={"sync_suite_tax_rates": False})

    raw = db.update_user_settings(user["id"], updates)
    effective, _ = resolve_effective_user_settings(raw, suite_prefs_db=prefs_db, user_email=email)
    return effective


@router.post("/api/sample/seed")
def api_seed_sample(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    try:
        return get_db(request).seed_sample_data(user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/api/sample/clear")
def api_clear_sample(
    request: Request,
    force: bool = Query(default=False),
    body: ClearSampleRequest | None = _OPTIONAL_CLEAR_BODY,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    eff_force = bool(force or (body is not None and body.force))

    if not eff_force:
        try:
            db.clear_sample_data(user["id"])
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"cleared": True}

    db.clear_all_user_data(user["id"])
    docs_dir = cfg.user_org_docs_dir(user["id"])
    if docs_dir.is_dir():
        for entry in docs_dir.iterdir():
            try:
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
            except OSError:
                pass
    return {"cleared": True}


@router.get("/api/export")
def api_export(
    request: Request,
    format: str = Query(default="json"),
    year: int | None = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    db = get_db(request)
    fmt = format.strip().lower()
    base_headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if fmt == "tax_csv":
        date_from = f"{year}-01-01" if year is not None else ""
        date_to = f"{year}-12-31" if year is not None else ""
        st = db.get_user_settings(user["id"])
        sponsor = str(st.get("daf_provider") or "Donor-Advised Fund").strip()
        contribs = [
            c
            for c in db.list_contributions(user["id"], date_from=date_from, date_to=date_to)
            if "cancel" not in str(c.get("status") or "").lower()
        ]
        direct_grants = [
            g
            for g in db.list_grants(user["id"], date_from=date_from, date_to=date_to, channel="direct")
            if g.get("status") != "cancelled"
        ]
        contribs.sort(key=lambda c: (str(c.get("contrib_date") or ""), str(c.get("id") or "")))
        direct_grants.sort(key=lambda g: (str(g.get("grant_date") or ""), str(g.get("id") or "")))

        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(
            [
                "tax_year",
                "section",
                "date",
                "date_estimated",
                "recipient_or_sponsor",
                "ein",
                "security_or_designation",
                "asset_kind",
                "shares",
                "cost_basis_usd",
                "fmv_or_amount_usd",
                "avoided_gain_usd",
                "valuation_method",
                "cwa_required_250_plus",
                "cwa_confirmed",
                "deductible",
                "memo",
            ]
        )
        for c in contribs:
            ak = str(c.get("asset_kind") or "stock")
            is_noncash = ak in {"stock", "etf_fund"}
            sec = "form_8283_daf_noncash" if is_noncash else "daf_cash_contribution"
            val_method = "Mean market price on transfer date" if is_noncash else "Cash transfer"
            sym = str(c.get("symbol") or "").strip()
            desc = str(c.get("asset_description") or "").strip()
            sec_label = " - ".join(p for p in (sym, desc) if p) or ak
            basis = c.get("cost_basis_usd")
            gain = c.get("avoided_gain_usd")
            w.writerow(
                sanitize_csv_row(
                    [
                        str(c.get("contrib_date") or "")[:4],
                        sec,
                        c.get("contrib_date") or "",
                        "yes" if c.get("date_estimated") else "no",
                        sponsor,
                        "",
                        sec_label,
                        ak,
                        f"{float(c['shares']):g}" if c.get("shares") is not None else "",
                        f"{float(basis):.2f}" if basis is not None else "",
                        f"{float(c['fmv_usd']):.2f}",
                        f"{float(gain):.2f}" if gain is not None else "",
                        val_method,
                        "yes" if float(c.get("fmv_usd") or 0.0) >= 250.0 else "no",
                        "sponsor_receipt",
                        "yes",
                        c.get("memo") or "",
                    ]
                )
            )
        for g in direct_grants:
            amt = float(g.get("amount_usd") or 0.0)
            req_cwa = amt >= 250.0
            cwa_status = ("yes" if g.get("cwa_received") else "no") if req_cwa else "n/a"
            w.writerow(
                sanitize_csv_row(
                    [
                        str(g.get("grant_date") or "")[:4],
                        "schedule_a_direct_gift",
                        g.get("grant_date") or "",
                        "no",
                        g.get("org_name") or "",
                        g.get("org_ein_formatted") or "",
                        g.get("designation") or "",
                        "direct_gift",
                        "",
                        "",
                        f"{amt:.2f}",
                        "",
                        "Cash / direct transfer",
                        "yes" if req_cwa else "no",
                        cwa_status,
                        "yes",
                        g.get("memo") or "",
                    ]
                )
            )
        fname = f"giving-tax-summary-{year}.csv" if year is not None else "giving-tax-summary.csv"
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                **base_headers,
                "Content-Disposition": f'attachment; filename="{fname}"',
            },
        )
    if fmt == "csv":
        grants = db.list_grants(user["id"])
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(
            ["grant_date", "org_name", "ein", "cause", "amount_usd", "channel", "status", "designation", "memo"]
        )
        for g in grants:
            w.writerow(
                sanitize_csv_row(
                    [
                        g["grant_date"],
                        g["org_name"],
                        g.get("org_ein_formatted", ""),
                        g.get("cause_name") or "",
                        f"{float(g['amount_usd']):.2f}",
                        g["channel"],
                        g["status"],
                        g.get("designation", ""),
                        g.get("memo", ""),
                    ]
                )
            )
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                **base_headers,
                "Content-Disposition": 'attachment; filename="giving-grants-export.csv"',
            },
        )
    payload = db.export_all_user_data(user["id"])
    return JSONResponse(
        content=payload,
        headers={
            **base_headers,
            "Content-Disposition": 'attachment; filename="giving-planner-export.json"',
        },
    )


# ── Causes ───────────────────────────────────────────────────────────────────


@router.get("/api/causes")
def api_list_causes(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    return get_db(request).list_causes(user["id"])


@router.post("/api/causes", status_code=201)
def api_create_cause(
    request: Request,
    body: CauseCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return get_db(request).create_cause(user["id"], **body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/api/causes/{cause_id}")
def api_update_cause(
    request: Request,
    cause_id: str,
    body: CauseUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    updated = get_db(request).update_cause(user["id"], cause_id, body.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Cause bucket not found.")
    return updated


@router.delete("/api/causes/{cause_id}")
def api_delete_cause(
    request: Request,
    cause_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    if not get_db(request).delete_cause(user["id"], cause_id):
        raise HTTPException(status_code=404, detail="Cause bucket not found.")
    return {"deleted": True}
