"""Comprehensive unit tests for toolbox_core.advisor_store (table + inline_json modes)."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

import toolbox_core
from toolbox_core.advisor_store import (
    AdvisorStoreConfig,
    AdvisorStoreMixin,
    build_advisor_schema_sql,
    estimate_gemini_cost_usd,
)
from toolbox_core.config import BaseToolboxSettings, check_usage_budget
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.sqlite import Migration, SQLiteDatabase, run_migrations


class _TableAdvisorDB(AdvisorStoreMixin, SQLiteDatabase):
    ADVISOR_STORE_CONFIG = AdvisorStoreConfig(
        owner_col="user_id",
        threads_table="chat_threads",
        messages_table="chat_messages",
        proposals_mode="table",
        proposals_table="chat_proposals",
        usage_table="usage_events",
        conversation_id_col="agy_conversation_id",
        steps_col="steps_json",
        model_col="model",
        proposal_action_col="proposal_type",
        proposal_extra_cols=("decision_id",),
        thread_extra_cols=("decision_id",),
        default_thread_title="Portfolio Advisor",
        usage_usd_col="est_usd",
        include_message_count=True,
    )

    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        run_migrations(
            self,
            [Migration(1, "advisor_init", lambda _c: None)],
            baseline_sql=build_advisor_schema_sql(self.ADVISOR_STORE_CONFIG),
        )


class _InlineAdvisorDB(AdvisorStoreMixin, SQLiteDatabase):
    ADVISOR_STORE_CONFIG = AdvisorStoreConfig(
        owner_col="user_email",
        threads_table="advisor_threads",
        messages_table="advisor_messages",
        proposals_mode="inline_json",
        proposals_table=None,
        proposals_col="proposals_json",
        usage_table="usage_ledger",
        conversation_id_col="conversation_id",
        steps_col="tool_steps_json",
        model_col="model_used",
        message_has_owner_col=False,
        message_usage_col="usage_json",
        default_thread_title="AI Scout",
        thread_extra_cols=("medium",),
        usage_usd_col="cost_usd",
        usage_has_workflow_col=False,
        usage_has_total_tokens_col=False,
        usage_has_month_key_col=True,
        usage_filter_api_key_only=True,
    )

    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        run_migrations(
            self,
            [Migration(1, "advisor_init", lambda _c: None)],
            baseline_sql=build_advisor_schema_sql(self.ADVISOR_STORE_CONFIG),
        )


def test_advisor_store_top_level_exports() -> None:
    for sym in (
        "AdvisorStoreConfig",
        "AdvisorStoreMixin",
        "build_advisor_schema_sql",
        "estimate_gemini_cost_usd",
    ):
        assert hasattr(toolbox_core, sym)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"threads_table": "advisor_threads; DROP TABLE users"},
        {"owner_col": "User_Id"},
        {"messages_table": "bad-name"},
        {"proposals_table": "123_starts_digit"},
        {"steps_col": ""},
        {"usage_usd_col": "cost usd"},
        {"thread_extra_cols": ("ok_col", "BadCol")},
        {"thread_extra_cols": ("dup", "dup")},
        {"proposals_mode": "invalid"},  # type: ignore[dict-item]
    ],
)
def test_advisor_store_config_rejects_invalid_sql_identifiers(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        AdvisorStoreConfig(**kwargs)


def test_build_advisor_schema_sql_has_no_wal_pragma() -> None:
    sql_table = build_advisor_schema_sql()
    assert "PRAGMA journal_mode" not in sql_table
    assert "CREATE TABLE IF NOT EXISTS advisor_threads" in sql_table
    assert "CREATE TABLE IF NOT EXISTS advisor_proposals" in sql_table

    sql_inline = build_advisor_schema_sql(AdvisorStoreConfig(proposals_mode="inline_json", proposals_table=None))
    assert "PRAGMA journal_mode" not in sql_inline
    assert "advisor_proposals" not in sql_inline
    assert "proposals_json" in sql_inline


def test_estimate_gemini_cost_usd() -> None:
    # gemini-4-carbon: $4.00 in, $20.00 out, $0.20 cached per 1M
    assert estimate_gemini_cost_usd("gemini-4-carbon-high", 1_000_000, 500_000, 200_000) == round(
        0.8 * 4.00 + 0.2 * 0.20 + 0.5 * 20.00, 6
    )
    # gemini-helium: $0.30 in, $1.50 out, $0.03 cached per 1M
    assert estimate_gemini_cost_usd("gemini-helium", 1_000_000, 1_000_000, 0) == 1.8
    # Longer prefix wins: gemini-3.8-flash-lite-tts ($0.25/$5.00) vs gemini-3.8-flash ($1.50/$7.50)
    assert estimate_gemini_cost_usd("gemini-3.8-flash-lite-tts", 1_000_000, 1_000_000) == 5.25
    assert estimate_gemini_cost_usd("gemini-3.8-flash", 1_000_000, 1_000_000) == 9.0
    # Negative values clamp cleanly to 0
    assert estimate_gemini_cost_usd("unknown-model", -10, 0, 0) == 0.0


def test_table_mode_full_lifecycle_and_owner_isolation(tmp_path: Path) -> None:
    db = _TableAdvisorDB(tmp_path / "table_advisor.db")
    assert db.owner_column == "user_id"

    # get_thread NEVER creates phantom rows on missing thread_id!
    assert db.get_thread("u1", "missing-id") is None
    assert db.list_threads("u1") == []

    # Create thread with extra column + default title
    t1 = db.create_thread("u1", extra={"decision_id": "dec-1"})
    assert t1["title"] == "Portfolio Advisor"
    assert t1["decision_id"] == "dec-1"
    assert t1["conversation_id"] == ""
    assert t1["agy_conversation_id"] == ""
    assert t1["message_count"] == 0

    # Cross-owner isolation on get/update/delete/get_or_create
    assert db.get_thread("u2", t1["id"]) is None
    assert db.update_thread("u2", t1["id"], title="Hijacked") is None
    assert db.delete_thread("u2", t1["id"]) is False
    u2_thread = db.get_or_create_thread("u2", t1["id"])
    assert u2_thread["id"] != t1["id"]
    assert db.get_thread("u1", t1["id"]) is not None

    # get_or_create_thread returns existing thread when owned
    assert db.get_or_create_thread("u1", t1["id"])["id"] == t1["id"]

    # First user message auto-titles a default-titled thread from its first line (<= 64 chars)
    m_user = db.append_message("u1", t1["id"], role="user", content="Rebalance my Roth IRA\nMore details here")
    assert m_user["role"] == "user"
    reloaded_t1 = db.get_thread("u1", t1["id"])
    assert reloaded_t1 is not None
    assert reloaded_t1["title"] == "Rebalance my Roth IRA"
    assert reloaded_t1["message_count"] == 1

    # Explicit custom-titled thread is NOT overwritten by auto-title
    t_custom = db.create_thread("u1", title="Custom Title", extra={"decision_id": "dec-2"})
    db.append_message("u1", t_custom["id"], role="user", content="First prompt should not clobber title")
    reloaded_custom = db.get_thread("u1", t_custom["id"])
    assert reloaded_custom is not None
    assert reloaded_custom["title"] == "Custom Title"

    # Filtering threads by extra column
    assert [t["id"] for t in db.list_threads("u1", filters={"decision_id": "dec-1"})] == [t1["id"]]
    with pytest.raises(ValueError, match="Unknown thread filter"):
        db.list_threads("u1", filters={"bogus": "1"})

    # Append assistant message with tool_trace + proposals -> persisted in normalized table
    m_asst = db.append_message(
        "u1",
        t1["id"],
        role="assistant",
        content="Here is a rebalancing proposal.",
        tool_trace=[{"tool": "read_portfolio", "status": "ok"}],
        model="gemini-4-neon",
        proposals=[
            {
                "id": "prop-buy-vti",
                "action": "buy_etf",
                "title": "Buy VTI",
                "summary": "Allocate $5,000 to VTI",
                "payload": {"symbol": "VTI", "amount": 5000, "decision_id": "dec-1"},
            }
        ],
    )
    assert m_asst["steps"] == [{"tool": "read_portfolio", "status": "ok"}]
    assert m_asst["tool_trace"] == [{"tool": "read_portfolio", "status": "ok"}]
    assert len(m_asst["proposals"]) == 1
    assert m_asst["proposals"][0]["id"] == "prop-buy-vti"
    assert m_asst["proposals"][0]["action"] == "buy_etf"
    assert m_asst["proposals"][0]["proposal_type"] == "buy_etf"
    assert m_asst["proposals"][0]["decision_id"] == "dec-1"

    # list_messages hydrates proposals and steps cleanly
    msgs = db.list_messages("u1", t1["id"])
    assert len(msgs) == 2
    assert msgs[1]["proposals"][0]["id"] == "prop-buy-vti"
    assert len(db.list_proposals("u1", t1["id"])) == 1

    # find_advisor_proposal + ProposalRegistry apply & undo + replace_advisor_proposal
    found = db.find_advisor_proposal("u1", "prop-buy-vti")
    assert found is not None
    msg_id, prop = found
    assert msg_id == m_asst["id"]
    assert db.find_advisor_proposal("u2", "prop-buy-vti") is None

    reg = ProposalRegistry(app_key="portfolio")
    trades: list[str] = []

    @reg.action("buy_etf", description="Buy ETF")
    def _apply(payload: dict[str, Any]) -> dict[str, Any]:
        trades.append(payload["symbol"])
        return {"summary": "Bought VTI", "undo_payload": {"symbol": payload["symbol"]}}

    @reg.register_undo("buy_etf")
    def _undo(undo_payload: dict[str, Any]) -> dict[str, Any]:
        trades.remove(undo_payload["symbol"])
        return {"summary": "Cancelled buy"}

    applied = reg.apply_one(prop)
    assert applied["ok"] is True
    assert db.replace_advisor_proposal("u2", "prop-buy-vti", applied["proposal"]) is False
    assert db.replace_advisor_proposal(
        "u1",
        "prop-buy-vti",
        applied["proposal"],
        applied_result={"order_id": "ord-9"},
    ) is True

    after_apply = db.find_advisor_proposal("u1", "prop-buy-vti")
    assert after_apply is not None
    assert after_apply[1]["status"] == "applied"
    assert after_apply[1]["undo_payload"] == {"symbol": "VTI"}
    assert after_apply[1]["applied_result"] == {"order_id": "ord-9"}

    undone = reg.undo_applied(after_apply[1])
    assert db.replace_advisor_proposal("u1", "prop-buy-vti", undone["proposal"]) is True
    after_undo = db.find_advisor_proposal("u1", "prop-buy-vti")
    assert after_undo is not None and after_undo[1]["status"] == "undone"
    assert trades == []

    # Update conversation_id reflects in both canonical and custom column
    assert db.update_thread_conversation_id("u1", t1["id"], "conv-xyz") is True
    updated_t = db.get_thread("u1", t1["id"])
    assert updated_t is not None
    assert updated_t["conversation_id"] == "conv-xyz"
    assert updated_t["agy_conversation_id"] == "conv-xyz"

    # Deleting thread cascades messages and proposals
    assert db.delete_thread("u1", t1["id"]) is True
    assert db.get_thread("u1", t1["id"]) is None
    assert db.list_messages("u1", t1["id"]) == []
    assert db.find_advisor_proposal("u1", "prop-buy-vti") is None


def test_inline_json_mode_lifecycle_no_msg_owner_and_concurrent_replace(tmp_path: Path) -> None:
    db = _InlineAdvisorDB(tmp_path / "inline_advisor.db")
    assert db.owner_column == "user_email"

    # Case-insensitive email normalization
    t1 = db.create_thread("Alice@Example.com", extra={"medium": "book"})
    assert db.get_thread("alice@example.com", t1["id"]) is not None
    assert db.get_thread("bob@example.com", t1["id"]) is None

    # Appending to unknown or other user's thread raises LookupError
    with pytest.raises(LookupError):
        db.append_message("bob@example.com", t1["id"], role="user", content="nope")

    m_asst = db.append_message(
        "ALICE@example.com",
        t1["id"],
        role="assistant",
        content="Two book suggestions",
        model="gemini-helium",
        usage={"input_tokens": 100, "output_tokens": 50},
        proposals=[
            {"id": "p1", "action": "save_want", "title": "Book 1", "payload": {"title": "Dune"}},
            {"id": "p2", "action": "save_want", "title": "Book 2", "payload": {"title": "Foundation"}},
        ],
    )
    assert m_asst["model"] == "gemini-helium"
    assert m_asst["usage"] == {"input_tokens": 100, "output_tokens": 50}
    assert len(db.list_messages("alice@example.com", t1["id"])) == 1
    assert db.list_messages("bob@example.com", t1["id"]) == []

    # Concurrent replace_advisor_proposal updates on two sibling proposals in the SAME JSON array
    # must NOT overwrite each other because replace_advisor_proposal runs inside BEGIN IMMEDIATE.
    barrier = threading.Barrier(2)

    def _update(pid: str) -> bool:
        found = db.find_advisor_proposal("alice@example.com", pid)
        assert found is not None
        updated = {**found[1], "status": "applied", "applied_at": "2026-12-30T00:00:00Z"}
        barrier.wait(timeout=5.0)
        return db.replace_advisor_proposal("alice@example.com", pid, updated, applied_result={"ok": pid})

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_update, "p1")
        f2 = pool.submit(_update, "p2")
        assert f1.result() is True
        assert f2.result() is True

    props = {p["id"]: p for p in db.list_proposals("alice@example.com", t1["id"])}
    assert props["p1"]["status"] == "applied"
    assert props["p2"]["status"] == "applied"
    assert props["p1"]["meta"]["applied_result"] == {"ok": "p1"}
    assert props["p2"]["meta"]["applied_result"] == {"ok": "p2"}


def test_usage_metering_and_budget_integration(tmp_path: Path) -> None:
    db = _InlineAdvisorDB(tmp_path / "usage.db")

    # api_key usage counted; subscription usage excluded when usage_filter_api_key_only=True
    db.record_usage(
        "member@example.com",
        model="gemini-helium",
        usage={"input_tokens": 600, "output_tokens": 400, "cached_tokens": 100},
        auth_mode="api_key",
        created_at="2026-12-10T12:00:00Z",
    )
    db.record_usage(
        "member@example.com",
        model="gemini-4-neon",
        input_tokens=50_000,
        output_tokens=10_000,
        auth_mode="subscription",
        created_at="2026-12-11T12:00:00Z",
    )
    db.record_usage(
        "admin@example.com",
        model="gemini-helium",
        input_tokens=1_000,
        output_tokens=500,
        auth_mode="api_key",
        created_at="2026-12-12T12:00:00Z",
    )
    # Different month excluded
    db.record_usage(
        "member@example.com",
        model="gemini-helium",
        input_tokens=9_999,
        output_tokens=9_999,
        auth_mode="api_key",
        created_at="2026-11-15T12:00:00Z",
    )

    mem = db.get_monthly_usage("member@example.com", month_key="2026-12")
    assert mem["month"] == "2026-12"
    assert mem["total_tokens"] == 1_000
    assert mem["events"] == 1
    assert mem["cost_usd"] == mem["total_usd"] == mem["estimated_usd"] == mem["total_cost_usd"]
    assert mem["cost_usd"] > 0

    app_total = db.get_monthly_usage(None, month_key="2026-12")
    assert app_total["total_tokens"] == 2_500
    assert app_total["events"] == 2

    # Direct integration with check_usage_budget
    cfg = BaseToolboxSettings(
        app_key="demo",
        app_name="Demo",
        tagline="",
        origin="http://127.0.0.1:8250",
        port=8250,
        app_secret_key="s" * 40,
        google_oauth_client_id="",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email="",
        data_dir=tmp_path / "data",
        db_path=tmp_path / "usage.db",
        activity_file=tmp_path / "data" / ".last-active",
        member_monthly_token_limit=500,
    )
    with pytest.raises(HTTPException) as exc_info:
        check_usage_budget(
            cfg,
            {"email": "member@example.com", "role": "member"},
            lambda who: db.get_monthly_usage(who, month_key="2026-12"),
        )
    assert exc_info.value.status_code == 429
