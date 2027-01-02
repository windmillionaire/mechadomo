"""Tests for Habits bridge support of dynamic Health custom trackers and substances."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_focus_app
from tests.conftest import FakeCoachRunner, login_as, make_settings


def test_habits_syncs_health_custom_trackers_and_substances_for_experiments(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Dynamic tracker_* and substance_* fields from Health sync into Habits catalogs and power experiments."""
    cfg = replace(
        make_settings(tmp_path),
        health_bridge_url="http://127.0.0.1:8120/internal/context",
        health_bridge_token="health-tok-trackers",
    )
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    today = date(2026, 12, 31)
    health_rows: list[dict[str, Any]] = []
    for i in range(14):
        ds = (today - timedelta(days=14 - i)).isoformat()
        with_exposure = i % 2 == 0
        health_rows.append(
            {
                "date": ds,
                "has_any_log": True,
                "sleep_hours": 7.7 if with_exposure else 6.4,
                "tracker_energy": 4.5 if with_exposure else 2.5,
                "tracker_water_oz": 80.0 if with_exposure else 40.0,
                "had_substance": not with_exposure,
                "substance_cannabis_taken": 0.0 if with_exposure else 1.0,
                "substance_cannabis_time_min": None if with_exposure else 1290.0,
            }
        )

    available_fields = [
        {
            "key": "sleep_hours",
            "label": "Sleep Duration",
            "category": "sleep",
            "value_type": "number",
            "unit": "hrs",
            "good_dir": "higher",
            "default_lag_days": 1,
            "step": 0.25,
            "min_val": 0.0,
            "max_val": 16.0,
            "usable_as": ["variable", "outcome"],
            "sample_days": 14,
        },
        {
            "key": "tracker_energy",
            "label": "Energy",
            "category": "trackers",
            "value_type": "number",
            "unit": "/5",
            "good_dir": "higher",
            "direction": "higher",
            "default_lag_days": 0,
            "step": 1.0,
            "min_val": 1.0,
            "max_val": 5.0,
            "usable_as": ["variable", "outcome"],
            "sample_days": 14,
        },
        {
            "key": "tracker_water_oz",
            "label": "Water",
            "category": "trackers",
            "value_type": "number",
            "unit": "oz",
            "good_dir": "higher",
            "direction": "higher",
            "default_lag_days": 0,
            "step": 8.0,
            "min_val": 0.0,
            "max_val": 200.0,
            "usable_as": ["variable", "outcome"],
            "sample_days": 14,
        },
        {
            "key": "had_substance",
            "label": "Any Substance Logged",
            "category": "substances",
            "value_type": "boolean",
            "unit": "",
            "good_dir": "neutral",
            "default_lag_days": 0,
            "step": 1.0,
            "min_val": 0.0,
            "max_val": 1.0,
            "usable_as": ["variable"],
            "sample_days": 7,
        },
        {
            "key": "substance_cannabis_taken",
            "label": "Cannabis used",
            "category": "substances",
            "value_type": "boolean",
            "unit": "",
            "good_dir": "neutral",
            "default_lag_days": 0,
            "step": 1.0,
            "min_val": 0.0,
            "max_val": 1.0,
            "usable_as": ["variable"],
            "sample_days": 7,
        },
        {
            "key": "substance_cannabis_time_min",
            "label": "Cannabis time",
            "category": "substances",
            "value_type": "time_min",
            "unit": "time",
            "good_dir": "neutral",
            "default_lag_days": 0,
            "step": 15.0,
            "min_val": 0.0,
            "max_val": 1435.0,
            "usable_as": ["variable"],
            "sample_days": 7,
        },
    ]
    available_metrics = [
        {"key": "sleep_hours", "label": "Sleep Duration", "unit": "hrs", "good_dir": "higher", "default_lag_days": 1, "sample_days": 14},
        {"key": "tracker_energy", "label": "Energy", "unit": "/5", "good_dir": "higher", "default_lag_days": 0, "sample_days": 14},
        {"key": "tracker_water_oz", "label": "Water", "unit": "oz", "good_dir": "higher", "default_lag_days": 0, "sample_days": 14},
    ]

    monkeypatch.setattr(
        app.state.bridge_hub,
        "fetch_one",
        lambda *_a, **_kw: {
            "app_key": "health",
            "configured": True,
            "connected": True,
            "found": True,
            "data": {
                "daily_metrics": health_rows,
                "available_metrics": available_metrics,
                "available_fields": available_fields,
            },
        },
    )

    sync_resp = client.post("/api/health-sync")
    assert sync_resp.status_code == 200, sync_resp.text

    dash = client.get(f"/api/dashboard?today={today.isoformat()}&window_days=21").json()
    field_map = {f["key"]: f for f in dash["health_fields_catalog"]}
    assert "tracker_energy" in field_map
    assert field_map["tracker_energy"]["category"] == "trackers"
    assert "outcome" in field_map["tracker_energy"]["usable_as"]
    assert "substance_cannabis_taken" in field_map
    assert field_map["substance_cannabis_taken"]["category"] == "substances"
    assert "had_substance" in field_map
    metric_keys = {m["key"] for m in dash["health_metrics_catalog"]}
    assert {"tracker_energy", "tracker_water_oz"} <= metric_keys

    # 1. Experiment using substance_cannabis_taken (Variable) -> tracker_energy (Outcome)
    exp1 = client.post(
        "/api/experiments",
        json={
            "title": "No Cannabis on Weeknights",
            "rule_text": "Skip cannabis on weeknights",
            "status": "testing",
            "cadence": "daily",
            "start_date": (today - timedelta(days=14)).isoformat(),
            "target_days": 14,
            "variable_config": {
                "label": "No Cannabis",
                "source": "health",
                "type": "health_rule",
                "health_field": "substance_cannabis_taken",
                "rule_op": "bool_false",
            },
            "target_metric": "tracker_energy",
            "metric": {
                "key": "tracker_energy",
                "label": "Energy",
                "source": "health",
                "type": "number",
                "health_field": "tracker_energy",
                "unit": "/5",
                "direction": "higher",
                "lag_days": 0,
            },
        },
    )
    assert exp1.status_code == 200, exp1.text

    # 2. Experiment using tracker_water_oz (Variable) -> sleep_hours (Outcome)
    exp2 = client.post(
        "/api/experiments",
        json={
            "title": "64oz+ Hydration",
            "rule_text": "Drink at least 64oz water",
            "status": "testing",
            "cadence": "daily",
            "start_date": (today - timedelta(days=14)).isoformat(),
            "target_days": 14,
            "variable_config": {
                "label": "Hydration 64oz+",
                "source": "health",
                "type": "health_rule",
                "health_field": "tracker_water_oz",
                "rule_op": "gte",
                "rule_value": 64.0,
                "unit": "oz",
            },
            "target_metric": "sleep_hours",
            "metric": {
                "key": "sleep_hours",
                "label": "Sleep Duration",
                "source": "health",
                "type": "number",
                "health_field": "sleep_hours",
                "unit": "hrs",
                "direction": "higher",
                "lag_days": 0,
            },
        },
    )
    assert exp2.status_code == 200, exp2.text

    dash_after = client.get(f"/api/dashboard?today={today.isoformat()}&window_days=21").json()
    exps_by_title = {e["title"]: e for e in dash_after["analytics"]["experiments"]}
    e1 = exps_by_title["No Cannabis on Weeknights"]
    assert e1["impact"]["status"] == "positive"
    assert e1["impact"]["on_days"] == 7
    assert e1["impact"]["off_days"] == 7
    assert e1["impact"]["delta"] == 2.0  # 4.5 - 2.5

    e2 = exps_by_title["64oz+ Hydration"]
    assert e2["impact"]["status"] == "positive"
    assert e2["impact"]["on_days"] == 7
    assert e2["impact"]["off_days"] == 7
    assert round(float(e2["impact"]["delta"]), 2) == 1.3  # 7.7 - 6.4

    # 3. Verify picker categories in Habits UI JS
    dialogs_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "modals" / "dialogs.js").read_text(
        encoding="utf-8"
    )
    assert 'trackers: "Custom Trackers"' in dialogs_js
    assert 'substances: "Substances"' in dialogs_js
