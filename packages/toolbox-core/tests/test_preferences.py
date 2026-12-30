"""Unit tests for ``toolbox_core.preferences`` (SuitePrefsDB), TZ priority, AI tiers, and prompt layering."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import types
from pathlib import Path

import pytest

from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.config import (
    AllowlistPolicyCache,
    BaseToolboxSettings,
    format_model_tier_label,
    load_base_settings,
    should_show_finance_defaults,
)
from toolbox_core.preferences import (
    MAX_APP_AI_NOTES_LEN,
    MAX_HOME_CITY_LEN,
    MAX_SUITE_AI_NOTES_LEN,
    SuitePrefsDB,
    effective_suite_tz,
    resolve_suite_prefs_db_path,
)
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.tz import TZ_COOKIE, TZ_HEADER, resolve_request_tz


def test_suite_prefs_defaults_crud_and_version_increment(tmp_path: Path) -> None:
    db_path = tmp_path / "cfg" / "suite_prefs.db"
    db = SuitePrefsDB(db_path)

    assert db_path.is_file()
    assert stat.S_IMODE(db_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(db_path.stat().st_mode) == 0o600
    with db._connect() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2

    # Absent row returns defaults
    prefs = db.get_prefs("Alice@Example.com")
    assert prefs["timezone_mode"] == "auto"
    assert prefs["timezone"] == ""
    assert prefs["units"] == "us"
    assert prefs["default_currency"] == "USD"
    assert prefs["ai_tier"] == "auto"
    assert prefs["reminder_morning_time"] == "08:30"
    assert prefs["reminder_evening_time"] == "20:30"
    assert prefs["quiet_hours_start"] == ""
    assert prefs["quiet_hours_end"] == ""
    assert prefs["finance_defaults"] == {
        "filing_status": "",
        "marginal_tax_rate_pct": None,
        "ltcg_rate_pct": None,
        "stcg_rate_pct": None,
        "synced_from": "",
        "synced_at": "",
    }
    assert prefs["version"] == 1

    # Patch scalar + finance_defaults fields (case-insensitive email identity)
    updated = db.update_prefs(
        "  ALICE@EXAMPLE.COM ",
        {
            "timezone_mode": "pinned",
            "timezone": "America/New_York",
            "units": "metric",
            "default_currency": "eur",
            "home_city": "Boston",
            "home_area": "Back Bay",
            "ai_tier": "deep",
            "suite_ai_notes": "Prefer concise tables.",
            "reminder_morning_time": "07:45",
            "reminder_evening_time": "21:15",
            "quiet_hours_start": "22:30",
            "quiet_hours_end": "06:30",
            "finance_defaults": {
                "filing_status": "mfj",
                "marginal_tax_rate_pct": 24,
                "ltcg_rate_pct": 15.0,
                "stcg_rate_pct": 24.0,
                "synced_from": "portfolio",
                "synced_at": "2026-12-30T00:00:00Z",
            },
        },
    )
    assert updated["version"] == 2
    assert updated["timezone_mode"] == "pinned"
    assert updated["timezone"] == "America/New_York"
    assert updated["units"] == "metric"
    assert updated["default_currency"] == "EUR"
    assert updated["home_city"] == "Boston"
    assert updated["home_area"] == "Back Bay"
    assert updated["ai_tier"] == "deep"
    assert updated["suite_ai_notes"] == "Prefer concise tables."
    assert updated["quiet_hours_start"] == "22:30"
    assert updated["quiet_hours_end"] == "06:30"
    assert updated["finance_defaults"]["filing_status"] == "mfj"
    assert updated["finance_defaults"]["marginal_tax_rate_pct"] == 24.0
    assert effective_suite_tz(updated) == "America/New_York"

    # Bootstrap subset is compact and omits notes/reminders/quiet_hours
    boot = db.get_bootstrap_prefs("alice@example.com")
    assert set(boot.keys()) == {
        "timezone_mode",
        "timezone",
        "units",
        "default_currency",
        "home_city",
        "home_area",
        "share_name",
        "ai_tier",
        "finance_defaults",
    }
    assert boot["timezone"] == "America/New_York"

    # Partial patch merges finance_defaults & switching timezone_mode to auto clears timezone
    updated2 = db.update_prefs(
        "alice@example.com",
        {
            "timezone_mode": "auto",
            "finance_defaults": {"ltcg_rate_pct": 20.0},
        },
    )
    assert updated2["version"] == 3
    assert updated2["timezone_mode"] == "auto"
    assert updated2["timezone"] == ""
    assert effective_suite_tz(updated2) is None
    assert updated2["finance_defaults"]["filing_status"] == "mfj"
    assert updated2["finance_defaults"]["marginal_tax_rate_pct"] == 24.0
    assert updated2["finance_defaults"]["ltcg_rate_pct"] == 20.0


def test_suite_prefs_validation_errors(tmp_path: Path) -> None:
    db = SuitePrefsDB(tmp_path / "suite_prefs.db")
    email = "user@example.com"

    with pytest.raises(ValueError, match="timezone_mode"):
        db.update_prefs(email, {"timezone_mode": "manual"})

    with pytest.raises(ValueError, match="IANA timezone"):
        db.update_prefs(email, {"timezone_mode": "pinned", "timezone": "Mars/Olympus"})

    with pytest.raises(ValueError, match="IANA timezone"):
        db.update_prefs(email, {"timezone_mode": "pinned"})

    with pytest.raises(ValueError, match="units"):
        db.update_prefs(email, {"units": "imperial"})

    with pytest.raises(ValueError, match="default_currency"):
        db.update_prefs(email, {"default_currency": "US"})

    with pytest.raises(ValueError, match="home_city"):
        db.update_prefs(email, {"home_city": "x" * (MAX_HOME_CITY_LEN + 1)})

    with pytest.raises(ValueError, match="ai_tier"):
        db.update_prefs(email, {"ai_tier": "ultra"})

    with pytest.raises(ValueError, match="suite_ai_notes"):
        db.update_prefs(email, {"suite_ai_notes": "a" * (MAX_SUITE_AI_NOTES_LEN + 1)})

    with pytest.raises(ValueError, match="reminder_morning_time"):
        db.update_prefs(email, {"reminder_morning_time": "25:00"})

    with pytest.raises(ValueError, match="quiet_hours_start"):
        db.update_prefs(email, {"quiet_hours_start": "9:30"})

    with pytest.raises(ValueError, match="filing_status"):
        db.update_prefs(email, {"finance_defaults": {"filing_status": "invalid"}})

    with pytest.raises(ValueError, match="marginal_tax_rate_pct"):
        db.update_prefs(email, {"finance_defaults": {"marginal_tax_rate_pct": 65}})

    with pytest.raises(ValueError, match="ltcg_rate_pct"):
        db.update_prefs(email, {"finance_defaults": {"ltcg_rate_pct": 50}})

    with pytest.raises(ValueError, match="stcg_rate_pct"):
        db.update_prefs(email, {"finance_defaults": {"stcg_rate_pct": -1}})

    with pytest.raises(ValueError, match="marginal_tax_rate_pct"):
        db.update_prefs(email, {"finance_defaults": {"marginal_tax_rate_pct": True}})


def test_suite_app_overrides_crud(tmp_path: Path) -> None:
    db = SuitePrefsDB(tmp_path / "suite_prefs.db")

    assert db.get_app_override("alice@example.com", "picks") == {"values": {}, "ai_notes": ""}

    res1 = db.update_app_override(
        "Alice@Example.com",
        "picks",
        values={"spoiler_free": True, "default_tab": "books"},
        ai_notes="Avoid horror films.",
    )
    assert res1 == {
        "values": {"spoiler_free": True, "default_tab": "books"},
        "ai_notes": "Avoid horror films.",
    }

    # Partial merge preserves untouched keys
    res2 = db.update_app_override("alice@example.com", "picks", values={"default_tab": "movies"})
    assert res2["values"] == {"spoiler_free": True, "default_tab": "movies"}
    assert res2["ai_notes"] == "Avoid horror films."

    # Isolated per user and per app
    assert db.get_app_override("bob@example.com", "picks") == {"values": {}, "ai_notes": ""}
    assert db.get_app_override("alice@example.com", "radar") == {"values": {}, "ai_notes": ""}

    with pytest.raises(ValueError, match="ai_notes"):
        db.update_app_override(
            "alice@example.com",
            "picks",
            ai_notes="x" * (MAX_APP_AI_NOTES_LEN + 1),
        )


def test_suite_prefs_pytest_isolation_never_touches_home_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TOOLBOX_SUITE_PREFS_DB", raising=False)
    live_default = (Path.home() / ".config" / "toolbox" / "suite_prefs.db").resolve()

    # Inside pytest (PYTEST_CURRENT_TEST is set), defaults to <data_dir>/_pytest_suite_prefs.db
    assert os.environ.get("PYTEST_CURRENT_TEST")
    isolated = resolve_suite_prefs_db_path(tmp_path / "appdata")
    assert isolated == tmp_path / "appdata" / "_pytest_suite_prefs.db"
    assert isolated.resolve() != live_default

    # load_base_settings inherits isolated path inside data_dir
    cfg = load_base_settings("demo", "Demo", "Tag", "DEMO", 8220, app_dir=tmp_path)
    assert cfg.suite_prefs_db == tmp_path / "data" / "_pytest_suite_prefs.db"

    # BaseToolboxSettings direct construction also isolates suite_prefs_db
    direct_cfg = BaseToolboxSettings(
        app_key="demo",
        app_name="Demo",
        tagline="Tag",
        origin="http://127.0.0.1:8220",
        port=8220,
        app_secret_key="test-secret-key-for-unit-tests-only",
        google_oauth_client_id="",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset(),
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email="",
        data_dir=tmp_path / "direct_data",
        db_path=tmp_path / "direct_data" / "demo.db",
        activity_file=tmp_path / "direct_data" / "last-active",
    )
    assert direct_cfg.suite_prefs_db == tmp_path / "direct_data" / "_pytest_suite_prefs.db"

    # TOOLBOX_SUITE_PREFS_DB always takes highest precedence
    custom_db = tmp_path / "override" / "custom_prefs.db"
    monkeypatch.setenv("TOOLBOX_SUITE_PREFS_DB", str(custom_db))
    assert resolve_suite_prefs_db_path(tmp_path) == custom_db

    # During pytest collection (PYTEST_CURRENT_TEST unset, pytest in sys.modules),
    # still isolate into system tempdir rather than touching live ~/.config or data_dir.
    monkeypatch.delenv("TOOLBOX_SUITE_PREFS_DB", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    collection_path = resolve_suite_prefs_db_path(tmp_path)
    assert collection_path.parent == Path(tempfile.gettempdir())
    assert collection_path.resolve() != live_default
    assert collection_path.parent != tmp_path

    # Outside pytest with env unset, falls back to ~/.config/toolbox/suite_prefs.db
    monkeypatch.delitem(sys.modules, "pytest", raising=False)
    assert resolve_suite_prefs_db_path(tmp_path) == Path.home() / ".config" / "toolbox" / "suite_prefs.db"


def test_resolve_request_tz_suite_tz_priority() -> None:
    req = types.SimpleNamespace(
        headers={TZ_HEADER: "America/Chicago"},
        cookies={TZ_COOKIE: "Europe/London"},
    )
    # explicit > pinned > suite_tz > header > cookie > fallback > default
    assert (
        resolve_request_tz(req, explicit_tz="Asia/Tokyo", pinned_tz="UTC", suite_tz="America/Denver")
        == "Asia/Tokyo"
    )
    assert (
        resolve_request_tz(req, pinned_tz="America/New_York", suite_tz="America/Denver")
        == "America/New_York"
    )
    assert resolve_request_tz(req, suite_tz="America/Denver") == "America/Denver"
    # Empty/invalid suite_tz falls through to X-Timezone header
    assert resolve_request_tz(req, suite_tz="") == "America/Chicago"
    assert resolve_request_tz(req, suite_tz="Invalid/Zone") == "America/Chicago"


def test_resolve_auto_model_tiers_and_format_tier_label() -> None:
    cache = AllowlistPolicyCache(
        None,
        fallback_model_defaults={
            "admin_chat": "gemini-4-neon-medium",
            "admin_heavy": "gemini-4-neon-high",
            "member_chat": "gemini-helium-high",
            "member_heavy": "gemini-4-neon-high",
        },
        admin_auth_mode="antigravity",
    )
    assert cache.resolve_auto_model("admin", tier="fast") == "gemini-helium-low"
    assert cache.resolve_auto_model("member", tier="fast") == "gemini-helium-low"
    assert cache.resolve_auto_model("admin", tier="balanced") == "gemini-4-neon-medium"
    assert cache.resolve_auto_model("member", tier="balanced") == "gemini-helium-high"
    assert cache.resolve_auto_model("admin", tier="deep") == "gemini-4-neon-high"
    assert cache.resolve_auto_model("member", tier="deep") == "gemini-4-neon-high"
    assert cache.resolve_auto_model("admin", heavy=False, tier="auto") == "gemini-4-neon-medium"
    assert cache.resolve_auto_model("admin", heavy=True, tier="auto") == "gemini-4-neon-high"
    assert cache.resolve_auto_model("admin", requested="custom-model", tier="fast") == "custom-model"

    # Zero codename leaks in format_model_tier_label
    samples = [
        ("gemini-helium-low", "Fast"),
        ("gemini-helium", "Fast"),
        ("gemini-4-neon-medium", "Balanced"),
        ("gemini-helium-high", "Balanced"),
        ("gemini-4-neon-high", "Deep"),
        ("gemini-4-neon-xhigh", "Extra Deep"),
        ("gemini-4-carbon-high", "Extra Deep"),
        ("fast", "Fast"),
        ("balanced", "Balanced"),
        ("deep", "Deep"),
        ("auto", "Balanced"),
        ("secret-neon-codename-test", "Deep"),
    ]
    for raw, expected in samples:
        label = format_model_tier_label(raw)
        assert label == expected
        assert "neon" not in label.lower()
        assert "helium" not in label.lower()
        assert "carbon" not in label.lower()


def test_should_show_finance_defaults_logic(tmp_path: Path) -> None:
    catalog = {
        "schema_version": 1,
        "apps": {
            "spending": {"name": "Spending", "category": "finance"},
            "portfolio": {"name": "Portfolio", "category": "finance"},
            "health": {"name": "Health", "category": "wellbeing"},
        },
    }
    (tmp_path / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    (tmp_path / "catalog.local.json").write_text(
        json.dumps({"apps": {"tax": {"name": "Tax", "category": "finance"}}}),
        encoding="utf-8",
    )

    # Finance app always shows finance defaults even with 0/1 suite apps
    assert should_show_finance_defaults("spending", [], root_dir=tmp_path) is True
    assert should_show_finance_defaults("tax", [], root_dir=tmp_path) is True

    # Non-finance app with < 2 finance apps -> False
    assert (
        should_show_finance_defaults(
            "health",
            [{"key": "health"}, {"key": "spending"}],
            root_dir=tmp_path,
        )
        is False
    )

    # Non-finance app with >= 2 finance apps (including catalog.local.json app) -> True
    assert (
        should_show_finance_defaults(
            "health",
            [{"key": "health"}, {"key": "spending"}, {"key": "tax"}],
            root_dir=tmp_path,
        )
        is True
    )


def test_build_effective_prompt_layers_app_custom_and_user_suite_notes(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "custom_prompt.md").write_text("Host app rule: use CAD.", encoding="utf-8")

    reg = ProposalRegistry(app_key="demo", fence_tag="demo-proposal")
    reg.register("add_item", lambda p, c: {"summary": "added"}, description="Add an item")

    class _FakeFeedback:
        @staticmethod
        def append_feedback_instructions(prompt: str, **_: object) -> str:
            return f"{prompt}\n\n## Feedback Hook"

    runner = ToolboxAgentRunner(
        app_key="demo",
        proposal_registry=reg,
        data_dir=data_dir,
        inject_proposal_instructions=True,
        inject_custom_prompt=True,
    )
    out = runner.build_effective_prompt(
        "Hello advisor",
        fb_mod=_FakeFeedback(),
        user_suite_notes="Always summarize in 3 bullets.",
    )
    idx_schema = out.index("demo-proposal")
    idx_app_custom = out.index("## App Custom Instructions")
    idx_suite_notes = out.index("## Personal Suite Instructions")
    idx_feedback = out.index("## Feedback Hook")
    assert idx_schema < idx_app_custom < idx_suite_notes < idx_feedback
    assert "Host app rule: use CAD." in out
    assert "Always summarize in 3 bullets." in out
