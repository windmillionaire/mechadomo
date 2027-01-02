"""Static HTML/CSS/JS editorial UI and frontend contract tests."""

from __future__ import annotations

from pathlib import Path

from conftest import FakeRunner, make_settings, read_all_static_js
from fastapi.testclient import TestClient

from app.main import create_health_app


def test_stage3_static_cache_multifile_and_interactive_charts(tmp_path: Path) -> None:
    from toolbox_core.ui import UI_STATIC_DIR

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    app_js = read_all_static_js(static_dir)
    charts_js = (static_dir / "charts.js").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    shared_components_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")

    # Zero manual ?v= strings; content-hashed /static/v/ and /_toolbox/ui/v/ via dynamic index + /sw.js
    assert "<!-- TOOLBOX_UI_HEAD -->" in html
    assert "?v=" not in html
    assert "?v=" not in app_js
    assert not (static_dir / "sw.js").exists()
    assert not (static_dir / "markdown.js").exists()
    assert 'from "../../charts.js"' in app_js
    assert 'from "./offline_queue.js"' in app_js

    client = TestClient(create_health_app(make_settings(tmp_path), runner=FakeRunner()))
    rendered_html = client.get("/").text
    assert "/_toolbox/ui/v/" in rendered_html
    assert "/static/v/" in rendered_html
    sw_js = client.get("/sw.js").text
    assert "sw-runtime.js" in sw_js
    for asset in (
        "styles.css",
        "offline_queue.js",
        "charts.js",
        "app.js",
        "js/state.js",
        "js/dom.js",
        "js/format.js",
        "js/api.js",
        "js/omni.js",
        "js/push.js",
        "js/advisor.js",
        "js/events.js",
        "js/modals/editors.js",
        "js/modals/forms.js",
        "js/views/today.js",
        "js/views/today_meds.js",
        "js/views/timeline.js",
        "js/views/trends.js",
        "js/views/meds_labs.js",
        '"/static/icon-192.png"',
        '"/static/badge-96.png"',
    ):
        assert asset in sw_js

    # Dedicated Profile tab (id="tab-settings" preserved for bookmarks/e2e) + unified <tb-settings-modal>
    # Habits tab has moved to the companion Habits app (Health exports daily metrics over /internal/context)
    assert 'id="tab-playbook"' not in html
    assert 'id="panel-playbook"' not in html
    assert 'id="tab-settings"' in html
    assert 'id="panel-settings"' in html
    assert '<tb-settings-modal id="settings-modal"></tb-settings-modal>' in html
    settings_html = html[html.index('id="panel-settings"') :]
    assert 'id="profile-form"' in settings_html
    assert 'id="push-card"' not in settings_html
    assert "#panel-settings" in css
    assert '"settings"' in app_js
    # Chromium text-box-trim anonymous-flex-item guard for text-only buttons in shared chassis
    assert ".btn:not(.btn-icon)" in shared_components_css
    assert "align-content: center;" in shared_components_css

    # Canonical single-row topbar (left robot AI toggle + right <tb-suite-menu>), timeframe in Trends tab
    assert 'id="shortcuts-dialog"' in html
    assert 'id="suite-advisor-btn"' not in html
    topbar_html = html[html.index('<header class="topbar') : html.index("</header>")]
    assert "brand-mark" not in topbar_html
    assert 'id="toggle-advisor-btn"' in topbar_html
    assert "<tb-suite-menu" in topbar_html
    assert 'id="user-pill"' not in topbar_html
    assert 'id="logout-btn"' not in topbar_html
    assert 'id="days-select"' not in topbar_html
    trends_html = html[html.index('id="panel-trends"') : html.index('id="panel-meds"')]
    assert 'id="days-select"' in trends_html

    # Multi-file Omni-Log, canonical [ Autofill | Manual ] modal toggles (Meds, Labs), manual-only Linked Trial edit modal (HEALTH-4)
    assert 'id="omni-file-input" accept="image/*,.pdf" multiple' in html
    for toggle_id in ('id="mf-mode-toggle"', 'id="lf-mode-toggle"'):
        assert toggle_id in html
    for removed_id in ('id="if-mode-toggle"', 'id="if-autofill-pane"', 'id="if-autofill-run-btn"', 'id="if-auto"'):
        assert removed_id not in html
    assert 'id="pf-mode-toggle"' not in html
    assert 'id="protocol-modal"' not in html
    assert 'id="med-quickfill-box"' not in html
    assert 'id="if-quickfill-box"' not in html
    assert 'value="glucose_mg_dl"' not in html
    for metric_val in ('value="awakenings"', 'value="hrv_ms"', 'value="resting_hr"', 'value="symptom_count"'):
        assert metric_val in html
    assert 'id="trends-marker-legend"' in html

    # Interactive touch/keyboard chart tooltips (no <title>-only hover, pixel-clamped bounds)
    assert "chart-tooltip" in charts_js
    assert "chart-hit-col" in charts_js
    assert 'svgEl("title"' not in charts_js
    assert "stage.clientWidth" in charts_js and "tooltip.offsetWidth" in charts_js
    assert "translateX(-50%)" not in css[css.index(".chart-tooltip") : css.index(".chart-tooltip") + 450]
    assert ".tb-autofilled" in shared_components_css
    assert "htmlTableToMarkdown" in app_js


def test_main_pane_tabs_bar_flex_shrink_guard() -> None:
    import re

    from toolbox_core.ui import UI_STATIC_DIR

    styles_css = (Path(__file__).resolve().parents[1] / "app" / "static" / "styles.css").read_text(encoding="utf-8")
    comp_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    advisor_css = (UI_STATIC_DIR / "advisor.css").read_text(encoding="utf-8")

    # D5-A: single sticky .tabs-bar-wrap (no double-sticky .tabs-bar) + flex-shrink guard in shared chassis
    wrap_match = re.search(r"(?m)^\s*\.tabs-bar-wrap,\s*\.tb-tabs-wrap\s*\{([^}]*)\}", comp_css)
    assert wrap_match, ".tabs-bar-wrap rule missing in shared components.css"
    for decl in ("position: sticky;", "top: 0;", "flex-shrink: 0;"):
        assert decl in wrap_match.group(1), f"Missing {decl!r} in .tabs-bar-wrap"

    tabs_match = re.search(r"(?m)^\s*\.tabs-bar,\s*\.tb-tabs\s*\{([^}]*)\}", comp_css)
    assert tabs_match, ".tabs-bar rule missing in shared components.css"
    tabs_block = tabs_match.group(1)
    assert "position: sticky;" not in tabs_block
    for decl in ("flex-shrink: 0;", "overflow-x: auto;", "scroll-snap-type: inline proximity;"):
        assert decl in tabs_block, f"Missing {decl!r} in .tabs-bar"

    tab_btn_match = re.search(r'(?m)\.tabs-bar \[role="tab"\][^{]*\{([^}]*)\}', comp_css)
    assert tab_btn_match, '.tabs-bar [role="tab"] rule missing in shared components.css'
    assert "flex: none;" in tab_btn_match.group(1)

    main_children_match = re.search(r"(?m)^\s*\.workspace-main > \*,\s*\.main-pane > \*\s*\{([^}]*)\}", advisor_css)
    assert main_children_match, ".workspace-main > *, .main-pane > * rule missing in shared advisor.css"
    assert "flex-shrink: 0;" in main_children_match.group(1)

    banner_match = re.search(r"(?m)^\s*\.alert-banner,\s*\.sample-banner\s*\{([^}]*)\}", styles_css)
    assert banner_match, ".alert-banner, .sample-banner rule missing in styles.css"
    assert "flex-shrink: 0;" in banner_match.group(1)


def test_timeline_editorial_badges_muted_tags_and_sleep_pluralization() -> None:
    import re
    import subprocess

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    app_js = read_all_static_js(static_dir)
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")

    # Unified editorial badge helpers & muted dot-separated tags in renderTimeline
    assert "const TIMELINE_TYPE_LABELS = Object.freeze({" in app_js
    assert 'createTimelineTypeBadge(e.entry_type, "entry")' in app_js
    assert 'createTimelineTypeBadge(v.vital_type, "vital")' in app_js
    assert "formatTimelineTags(e.tags, e.entry_type)" in app_js

    timeline_js = (static_dir / "js" / "views" / "timeline.js").read_text(encoding="utf-8")
    rt_body = timeline_js[timeline_js.index("export function renderTimeline()") :]
    assert "vital_type.toUpperCase()" not in rt_body
    assert "pill-ok" not in rt_body
    assert "tag-chip" not in rt_body
    assert 'tagsEl.className = "timeline-tags"' in rt_body
    assert 'cleanTags.join(" · ")' in rt_body

    # CSS contract for uniform compact editorial badges & muted tags
    badge_match = re.search(r"(?m)^\s*\.tl-type-badge\s*\{([^}]*)\}", styles_css)
    assert badge_match, ".tl-type-badge rule missing in styles.css"
    badge_block = badge_match.group(1)
    for decl in (
        "border-radius: 6px;",
        "background: var(--surface-2);",
        "border: 1px solid var(--border);",
        "min-height: auto;",
    ):
        assert decl in badge_block, f"Missing {decl!r} in .tl-type-badge"
    assert ".tl-type-dot {" in styles_css
    assert ".timeline-tags {" in styles_css

    # Execute actual JS helpers in Node to verify Title Case mapping, tag dedupe, and singular/plural wakeups
    format_uri = (static_dir / "js" / "format.js").resolve().as_uri()
    node_check = f"""
import assert from "node:assert/strict";
import {{
  formatTimelineTypeLabel,
  formatTimelineTags,
  formatSleepSummary,
}} from {format_uri!r};
assert.equal(formatTimelineTypeLabel("bp"), "BP");
assert.equal(formatTimelineTypeLabel("sleep"), "Sleep");
assert.equal(formatTimelineTypeLabel("weight"), "Weight");
assert.equal(formatTimelineTypeLabel("meal"), "Meal");
assert.equal(formatTimelineTypeLabel("activity"), "Activity");
assert.equal(formatTimelineTypeLabel("caffeine"), "Caffeine");
assert.equal(formatTimelineTypeLabel("alcohol"), "Alcohol");
assert.equal(formatTimelineTypeLabel("symptom"), "Symptom");
assert.equal(formatTimelineTypeLabel("water"), "Water");
assert.equal(formatTimelineTypeLabel("note"), "Note");
assert.equal(formatTimelineTypeLabel("stretching"), "Stretching");
assert.deepEqual(formatTimelineTags(["walking", "cardio"], "activity"), ["walking", "cardio"]);
assert.deepEqual(formatTimelineTags(["coffee", "caffeine"], "caffeine"), ["coffee"]);
assert.deepEqual(formatTimelineTags(["high_sodium", "High Sodium", "meal"], "meal"), ["high sodium"]);
assert.equal(formatSleepSummary({{ sleep_hours: 6, awakenings: 1 }}), "6 hrs · 1 wakeup");
assert.equal(formatSleepSummary({{ sleep_hours: 7.5, awakenings: 2 }}), "7.5 hrs · 2 wakeups");
assert.equal(formatSleepSummary({{ sleep_hours: 1, awakenings: 0 }}), "1 hr");
"""
    res = subprocess.run(["node", "--input-type=module", "-e", node_check], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Node helper check failed: {res.stderr}"


def test_h1_to_h7_static_contract_and_ui_wiring() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    app_js = read_all_static_js(static_dir)
    charts_js = (static_dir / "charts.js").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")

    for dom_id in (
        'id="frequent-chips-wrap"',
        'id="frequent-chips"',
        'id="daily-guardrails"',
        'id="bp-chart-mode"',
        'id="sleep-chart-mode"',
        'id="labs-latest-toggle"',
    ):
        assert dom_id in html, f"Missing {dom_id} in index.html"
    assert 'id="chart-checkin"' not in html

    # Charts module exports renderMiniSparkline and guards touch focus
    assert "export function renderMiniSparkline(" in charts_js
    assert 'if (lastPointerType === "touch") return;' in charts_js
    assert "renderMiniSparkline" in app_js

    # Zero native popup regressions & zero font: inherit on inputs (iOS anti-zoom via shared base.css)
    from toolbox_core.testing import audit_ios_antizoom_css
    from toolbox_core.ui import UI_STATIC_DIR

    for bad in ("window.confirm(", "window.prompt(", "window.alert("):
        assert bad not in app_js
    assert audit_ios_antizoom_css(static_dir) == []
    base_css = (UI_STATIC_DIR / "base.css").read_text(encoding="utf-8")
    input_rule = base_css[base_css.index("/* Universal iOS Safari Anti-Zoom Guard") : base_css.index("@media (pointer: fine)")]
    assert "font: inherit;" not in input_rule
    assert "font-family: inherit;" in input_rule

    # Modern Web Guidance <progress> separate vendor pseudo-elements (never grouped)
    assert ".busy-progress-bar::-webkit-progress-value" in css
    assert ".busy-progress-bar::-moz-progress-bar" in css
    assert "::-webkit-progress-value,\n.busy-progress-bar::-moz-progress-bar" not in css
    # Guardrail bars use shared compositor-only scaleX .tb-progress-fill
    assert ".guardrail-progress-fill" in css
    assert "tb-progress-fill" in app_js


def test_meds_and_checkin_editorial_polish() -> None:
    import re
    import subprocess

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")

    # Medications card in index.html (subjective Energy/Mood/Stress removed — lives in Habits app)
    assert 'id="meds-checkin-card"' in html
    assert "<h3>Medications</h3>" in html
    for field in ("energy", "mood", "stress"):
        assert f'data-checkin-field="{field}"' not in html
    assert "<h3>Daily Energy (1–5)</h3>" not in html

    # renderMedStacks uses compact .tl-type-badge schedule badges, single-line 1-med rows,
    # rectangular toggle chips, and zero giant oval status pills or redundant "Every Friday" copy
    today_meds_js = (static_dir / "js" / "views" / "today_meds.js").read_text(encoding="utf-8")
    ms_body = today_meds_js[today_meds_js.index("export function renderMedStacks(") :]
    assert "createMedScheduleBadge(" in ms_body
    assert "med-stack-single" in ms_body
    assert "med-prn-row" in ms_body
    assert "pill pill-ok" not in ms_body
    assert "pill pill-warn" not in ms_body
    assert "Every " not in ms_body
    assert "Done this week" not in ms_body

    # CSS contract: rectangular 6px chips, 6px check-in buttons, 44px coarse targets, dot status colors
    chip_match = re.search(r"(?m)^\s*\.med-chip\s*\{([^}]*)\}", css)
    assert chip_match, ".med-chip rule missing in styles.css"
    chip_block = chip_match.group(1)
    assert "border-radius: 6px;" in chip_block
    assert "border-radius: 999px;" not in chip_block
    assert "padding: 0.25rem 0.6rem;" in chip_block
    assert "font-size: 0.82rem;" in chip_block
    # Retired subjective rating-pills CSS removed (HEALTH-3)
    assert ".rating-pills" not in css

    assert '.tl-type-badge[data-med-status="taken"] .tl-type-dot' in css
    assert '.tl-type-badge[data-med-status="due"] .tl-type-dot' in css
    assert re.search(r"\.med-chip,\s*\.med-action-btn\s*\{\s*min-block-size:\s*44px;\s*\}", css)

    # Execute actual JS helpers in Node to verify clean non-redundant labels & status text
    format_uri = (static_dir / "js" / "format.js").resolve().as_uri()
    node_check = f"""
import assert from "node:assert/strict";
import {{
  formatMedScheduleLabel,
  getMedScheduleStatus,
  formatMedSingleStatus,
  formatMedStackProgress,
}} from {format_uri!r};
assert.equal(formatMedScheduleLabel("morning"), "Morning");
assert.equal(formatMedScheduleLabel("evening"), "Evening");
assert.equal(formatMedScheduleLabel("bedtime"), "Bedtime");
assert.equal(formatMedScheduleLabel("with_meals"), "With Meals");
assert.equal(formatMedScheduleLabel("weekly", "friday"), "Weekly · Fri");
assert.equal(formatMedScheduleLabel("weekly", "Monday"), "Weekly · Mon");
assert.equal(formatMedScheduleLabel("prn"), "As Needed");

assert.equal(getMedScheduleStatus({{ total_count: 1, taken_count: 1, due_today: true }}), "taken");
assert.equal(getMedScheduleStatus({{ total_count: 1, taken_count: 0, due_today: true }}), "due");
assert.equal(getMedScheduleStatus({{ total_count: 1, taken_count: 0, due_today: false, overdue: true }}), "due");
assert.equal(getMedScheduleStatus({{ total_count: 1, taken_count: 0, due_today: false, overdue: false }}), "upcoming");

assert.equal(formatMedSingleStatus({{ slot: "morning", total_count: 1, taken_count: 1, due_today: true }}).text, "Taken");
assert.equal(formatMedSingleStatus({{ slot: "weekly", total_count: 1, taken_count: 0, due_today: false, overdue: false }}).text, "");
assert.equal(formatMedSingleStatus({{ slot: "weekly", total_count: 1, taken_count: 0, due_today: true, overdue: false }}).text, "Due today");
assert.equal(formatMedSingleStatus({{ slot: "weekly", total_count: 1, taken_count: 0, due_today: false, overdue: true }}).text, "Overdue");

assert.deepEqual(formatMedStackProgress({{ slot: "morning", total_count: 2, taken_count: 1, due_today: true }}), {{ text: "1 of 2 taken", tone: "muted" }});
assert.deepEqual(formatMedStackProgress({{ slot: "morning", total_count: 2, taken_count: 2, due_today: true }}), {{ text: "2 of 2 taken", tone: "ok" }});
assert.deepEqual(formatMedStackProgress({{ slot: "weekly", total_count: 2, taken_count: 0, due_today: true }}), {{ text: "0 of 2 taken · Due today", tone: "warm" }});
"""
    res = subprocess.run(["node", "--input-type=module", "-e", node_check], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Node med helper check failed: {res.stderr}"


def test_editorial_badge_pill_system_and_lab_actions_nowrap() -> None:
    import re
    import subprocess

    from toolbox_core.ui import UI_STATIC_DIR

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    app_js = read_all_static_js(static_dir)
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    comp_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    tokens_css = (UI_STATIC_DIR / "tokens.css").read_text(encoding="utf-8")

    # 1. Type A / B compact 6px editorial badges (via shared toolbox-ui chassis)
    assert "padding-block: 0.42rem;" not in css
    pill_match = re.search(r"(?m)\.badge,\s*\.tb-badge,\s*\.pill\s*\{([^}]*)\}", comp_css)
    assert pill_match, ".pill rule missing in shared components.css"
    pill_block = pill_match.group(1)
    for decl in (
        "border-radius: var(--radius-xs);",
        "font-size: 0.75rem;",
        "font-weight: 600;",
        "line-height: 1.2;",
        "padding: 0.2rem 0.5rem;",
        "white-space: nowrap;",
    ):
        assert decl in pill_block, f"Missing {decl!r} in shared .pill"
    assert "border-radius: 999px;" not in pill_block
    assert "--radius-xs: 6px;" in tokens_css
    assert "color-mix(in oklab, var(--ok) 12%, var(--surface))" in tokens_css
    assert "color-mix(in oklab, var(--warm) 12%, var(--surface))" in tokens_css
    assert "color-mix(in oklab, var(--danger) 12%, var(--surface))" in tokens_css

    for cls in (".pill-ok", ".pill-warn", ".pill-danger", ".pill-accent"):
        assert cls in comp_css, f"{cls} missing in shared components.css"

    # Interactive chips use crisp 6px radius (not 999px)
    for sel in (".step-chip", ".frequent-chip"):
        m = re.search(rf"(?m)^\s*{re.escape(sel)}\s*\{{([^}}]*)\}}", css)
        assert m, f"{sel} missing in styles.css"
        assert "border-radius: 6px;" in m.group(1), f"{sel} must use border-radius: 6px"
        assert "border-radius: 999px;" not in m.group(1), f"{sel} must not use 999px"

    # Type C optically dead-center numeric counter in shared components.css
    count_match = re.search(r"(?m)\.tb-count,\s*\.tab-badge\s*\{([^}]*)\}", comp_css)
    assert count_match, ".tb-count / .tab-badge rule missing in shared components.css"
    for decl in ("display: inline-grid;", "place-items: center;", "border-radius: 999px;"):
        assert decl in count_match.group(1)

    # Optical trim rules inside @supports (text-box: trim-both cap alphabetic)
    assert "padding-block: 0.28rem;" in comp_css
    assert ".pill:has(*) > span:not(.truncate)" in comp_css
    assert ".tl-type-label" in css

    # 2. Labs table action cell never wraps vertically on wide table view
    assert 'tdAct.className = "lab-actions";' in app_js
    assert 'className: "lab-actions-group"' in app_js
    act_group = re.search(r"(?m)^\s*\.lab-actions-group\s*\{([^}]*)\}", css)
    assert act_group, ".lab-actions-group missing in styles.css"
    for decl in (
        "display: flex;",
        "align-items: center;",
        "justify-content: flex-end;",
        "gap: 0.35rem;",
        "flex-wrap: nowrap;",
        "white-space: nowrap;",
    ):
        assert decl in act_group.group(1), f"Missing {decl!r} in .lab-actions-group"

    # 3. Lab flag Title Case formatting & tone mapping via Node
    format_uri = (static_dir / "js" / "format.js").resolve().as_uri()
    node_check = f"""
import assert from "node:assert/strict";
import {{
  formatLabFlagLabel,
  getLabFlagToneClass,
  formatStatusLabel,
}} from {format_uri!r};
assert.equal(formatLabFlagLabel("normal"), "Normal");
assert.equal(formatLabFlagLabel(""), "Normal");
assert.equal(formatLabFlagLabel("high"), "High");
assert.equal(formatLabFlagLabel("low"), "Low");
assert.equal(formatLabFlagLabel("critical"), "Critical");
assert.equal(formatLabFlagLabel("borderline"), "Borderline");
assert.equal(formatLabFlagLabel("abnormal"), "Abnormal");
assert.equal(getLabFlagToneClass("normal"), "pill-ok");
assert.equal(getLabFlagToneClass("high"), "pill-warn");
assert.equal(getLabFlagToneClass("low"), "pill-warn");
assert.equal(getLabFlagToneClass("borderline"), "pill-warn");
assert.equal(getLabFlagToneClass("abnormal"), "pill-danger");
assert.equal(getLabFlagToneClass("critical"), "pill-danger");
assert.equal(formatStatusLabel("paused"), "Paused");
assert.equal(formatStatusLabel("archived"), "Archived");
assert.equal(formatStatusLabel("playbook"), "Proven");
"""
    res = subprocess.run(["node", "--input-type=module", "-e", node_check], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Node badge helper check failed: {res.stderr}"


def test_omni_log_clean_chips_and_busy_feedback_contract() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = read_all_static_js(static_dir)

    # Visible 'Gentle Nudges' and 'Quick Repeat' headings removed while retaining accessible group labels
    assert "Gentle Nudges" not in html
    assert "Quick Repeat" not in html
    assert "frequent-chips-label" not in html
    assert ".frequent-chips-label" not in css
    assert 'id="omni-nudges" class="omni-nudges h-scroll-fade" role="group" aria-label="Gentle daily reminders"' in html
    assert 'id="frequent-chips" class="frequent-chips h-scroll-fade" role="group" aria-label="Frequent quick-repeat entries"' in html

    # Busy feedback markup: topbar activity bar + calm submit button spinner (no card-top progress bar or AI busy pill)
    for dom_id in (
        'id="app-busy-bar"',
        'id="omni-card"',
        'id="omni-feedback-slot"',
        'id="omni-submit-btn"',
        'id="omni-submit-label"',
    ):
        assert dom_id in html, f"Missing {dom_id} in index.html"
    for removed_id in ('id="omni-progress"', 'id="omni-busy-pill"', 'id="omni-busy-text"', 'id="omni-busy-elapsed"'):
        assert removed_id not in html, f"{removed_id} should be removed from index.html"
    assert ".omni-busy-pill" not in css
    assert ".omni-progress" not in css

    # Zero raw unicode checkmarks or warning symbols in Health JS (use canonical SVG sprite icons instead)
    assert "✓" not in app_js
    assert "⚠" not in app_js
    for rel_js in (
        "js/views/timeline.js",
        "js/views/today_meds.js",
    ):
        src = (static_dir / rel_js).read_text(encoding="utf-8")
        assert 'tbIcon("check"' in src or 'icon: "check"' in src, f"Expected canonical check sprite icon in {rel_js}"

    # Modern Web Guidance <progress> spinner + slim bar CSS contracts
    assert "progress.loading-spinner:indeterminate" in css
    assert "@supports (background-clip: border-area)" in css
    assert "@supports not (background-clip: border-area)" in css
    assert ".busy-progress-bar::-webkit-progress-value" in css
    assert ".busy-progress-bar::-moz-progress-bar" in css
    assert ".busy-progress-bar:dir(rtl)" in css
    assert "--_used-spinner-duration: 6s;" in css
    assert "--progress-bar-indeterminate-animation-duration: 10s;" in css
    assert "forced-color-adjust: none;" in css

    # JS wiring: re-entry guard, Omni-Log busy lifecycle, global busy bar, button & chip busy helpers
    for sym in (
        "function setOmniBusy(",
        "function updateOmniBusy(",
        "function setOmniStatus(",
        "function beginAppBusy(",
        "function endAppBusy(",
        "function setButtonBusy(",
        "function setChipBusy(",
        "if (_omniBusy) return;",
    ):
        assert sym in app_js, f"Missing {sym} in app.js"

    # Offline queue sync feedback uses a calm auto-dismissing toast rather than persistent Omni-Log text
    assert 'showToast(`Synced ${synced} queued log${synced > 1 ? "s" : ""}`, { tone: "ok", durationMs: 4000 })' in app_js
    assert 'Synced ${synced} queued log${synced > 1 ? "s" : ""}!' not in app_js

    # 5 concise tabs (Today, Trends, Meds, Labs, Profile) with promoted Doctor Visit Summary inside Labs
    for tab_label in ("<span>Today</span>", "<span>Trends</span>", "<span>Meds</span>", "<span>Labs</span>", "<span>Profile</span>"):
        assert tab_label in html, f"Missing concise tab label {tab_label}"
    assert "<span>Medical</span>" not in html
    assert 'id="tab-playbook"' not in html
    assert 'id="panel-playbook"' not in html
    assert 'id="tab-doctor"' not in html
    assert 'id="panel-doctor"' not in html
    assert 'id="tab-labs"' in html
    assert 'id="panel-labs"' in html
    assert 'id="badge-meds-count"' in html
    assert 'id="doctor-summary-disclosure"' not in html
    meds_html = html[html.index('id="panel-meds"') : html.index('id="panel-labs"')]
    labs_html = html[html.index('id="panel-labs"') : html.index('id="panel-settings"')]
    assert 'id="meds-summary-kpis"' in meds_html
    for dom_id in (
        'id="doctor-summary-card"',
        'id="doctor-view-mode"',
        'id="doctor-days-select"',
        'id="doctor-labs-select"',
        'id="doctor-summary-body"',
    ):
        assert dom_id in labs_html, f"Missing {dom_id} inside Labs tab"
    assert "function renderDoctorSummary(" in app_js

    # Zero-LLM Catch-Up Check-In dialog, Custom Trackers & Substances UI hooks
    for dom_id in (
        'id="daily-checkin-dialog"',
        'id="daily-checkin-done-btn"',
        'id="daily-checkin-review-btn"',
        'id="daily-checkin-omni-form"',
        'id="tracker-dialog"',
        'id="trackers-card"',
        'data-filter="substances"',
    ):
        assert dom_id in html, f"Missing {dom_id} in index.html"
    assert 'id="checkin-bar"' not in html
    assert 'id="checkin-energy-pills"' not in html
    assert ".chat-proposals" in css
    assert ".tb-proposal-yesno" in css
    assert ':root[data-kb-open="true"] .advisor-prompts' in css
    assert "decorateHealthProposalCard" in app_js
    assert "syncCheckinBar" in app_js


def test_health1_to_health3_ui_and_js_contracts() -> None:
    """Verify HEALTH-1/2/3 DOM hooks, CORE-1 printSection, CORE-4 viz tokens, and Node helper logic."""
    import subprocess

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = read_all_static_js(static_dir)

    for dom_id in (
        'id="trends-flowsheet-card"',
        'id="flowsheet-band-rows"',
        'id="trends-scrub-strip"',
        'id="meds-summary-kpis"',
        'id="meds-kind-filters"',
        'id="if-start-date"',
        'id="if-baseline-days"',
        'id="if-regimen-id"',
        'id="if-target-biomarker"',
        'id="mf-intended"',
        'id="mf-change-note"',
        'id="mf-dose-effective-wrap"',
        'id="doctor-summary-card"',
        'id="doctor-view-mode"',
    ):
        assert dom_id in html, f"Missing {dom_id} in index.html"
    # Redundant no-op layer filter bar removed from Trends flowsheet (HEALTH-2)
    assert 'id="flowsheet-layer-filters"' not in html

    # HEALTH-1/2/3 JS & CSS contracts: 30-day MAR barcode, trial lifecycle, Welch signal, Dose-Response workbench, Powsner-Tufte SVG
    charts_js = (static_dir / "charts.js").read_text(encoding="utf-8")
    meds_labs_js = (static_dir / "js" / "views" / "meds_labs.js").read_text(encoding="utf-8")
    trends_js = (static_dir / "js" / "views" / "trends.js").read_text(encoding="utf-8")
    assert "export function renderPostDoseObjectiveChart(" in charts_js
    assert "export function renderDoctorFlowsheetSvg(" in charts_js
    assert "buildMarBarcode(" in meds_labs_js
    assert "buildTrialLifecycleSection(" in meds_labs_js
    assert "buildDoseResponseWorkbench(" in meds_labs_js
    assert "openMedDoseResponse(" in meds_labs_js
    assert "signal_confidence" in meds_labs_js and "welch_t" in meds_labs_js
    assert "tb-compare-matrix" in meds_labs_js
    assert "tb-print-cols-2" in meds_labs_js
    assert "doctor-q-box" in meds_labs_js
    assert "openMedDoseResponse" in trends_js
    assert ".mar-strip" in css
    assert ".dose-response-workbench" in css
    assert ".doctor-flowsheet-wrap" in css
    assert "#panel-labs" in css

    # CORE-1 printSection + tb-print-sheet wiring for Doctor Brief
    assert 'id="doctor-summary-body" class="doctor-sheet tb-print-sheet"' in html
    events_js = (static_dir / "js" / "events.js").read_text(encoding="utf-8")
    assert "printSection(" in events_js
    assert '"#doctor-summary-body"' in events_js

    # CORE-4 viz tokens & semantic delta classes
    assert "var(--tb-viz-track)" in css
    assert "var(--tb-series-4)" in css
    assert "tb-delta-pos" in app_js and "tb-delta-neg" in app_js

    # Proposal diff table for update_intervention
    advisor_js = (static_dir / "js" / "advisor.js").read_text(encoding="utf-8")
    assert "proposal-diff-table" in advisor_js
    assert "proposal-diff-old" in advisor_js
    assert "proposal-diff-new" in advisor_js

    # Node check for new recovery lag defaults in format.js (formatHabitTimingLine removed in HEALTH-3)
    format_uri = (static_dir / "js" / "format.js").resolve().as_uri()
    node_check = f"""
import assert from "node:assert/strict";
import * as fmt from {format_uri!r};
assert.equal(fmt.inferOutcomeLagDaysClient({{ target_metric: "awakenings", title: "Bedtime magnesium" }}), 1);
assert.equal(fmt.inferOutcomeLagDaysClient({{ target_metric: "hrv_ms", rule_text: "Evening dose" }}), 1);
assert.equal(fmt.inferOutcomeLagDaysClient({{ target_metric: "sleep_hours", title: "Morning vitamin" }}), 0);
assert.equal("formatHabitTimingLine" in fmt, false);
assert.equal("extractDefaultTitleFromMarkdown" in fmt, false);
assert.equal("getBubbleSelectedText" in fmt, false);
assert.equal("formatCheckinSummary" in fmt, false);
assert.equal("parseInterventionQuickFill" in fmt, false);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", node_check], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Node HEALTH-1..3 helper check failed: {res.stderr}"


def test_polish_health_1_to_3_ui_and_node_contracts() -> None:
    """Verify POLISH-HEALTH-1..3 DOM/JS/CSS contracts and Node formatter helpers."""
    import subprocess

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    timeline_js = (static_dir / "js" / "views" / "timeline.js").read_text(encoding="utf-8")
    editors_js = (static_dir / "js" / "modals" / "editors.js").read_text(encoding="utf-8")
    forms_js = (static_dir / "js" / "modals" / "forms.js").read_text(encoding="utf-8")
    advisor_js = (static_dir / "js" / "advisor.js").read_text(encoding="utf-8")
    state_js = (static_dir / "js" / "state.js").read_text(encoding="utf-8")
    format_js = (static_dir / "js" / "format.js").read_text(encoding="utf-8")
    meds_labs_js = (static_dir / "js" / "views" / "meds_labs.js").read_text(encoding="utf-8")

    # POLISH-HEALTH-1: Sleep bedtime/wake_time in timeline and #edit-vital-dialog (subjective checkin vitals removed)
    for dom_id in (
        'id="vf-bedtime"',
        'id="vf-wake-time"',
    ):
        assert dom_id in html, f"Missing {dom_id} in index.html"
    for removed_id in ('id="vf-checkin-fields"', 'id="vf-energy"', 'id="vf-mood"', 'id="vf-stress"'):
        assert removed_id not in html, f"{removed_id} should be removed from index.html"
    assert 'if (v.vital_type === "checkin") continue;' in timeline_js
    assert '$("vf-bedtime").value' in editors_js
    assert '$("vf-wake-time").value' in editors_js
    assert "body.bedtime" in forms_js and "body.wake_time" in forms_js

    # POLISH-HEALTH-2: fiber_g in #entry-form & zero phantom glucose_mg_dl in static UI
    assert 'id="ef-fiber"' in html
    assert '$("ef-fiber").value' in editors_js
    assert 'syncNumMetric("ef-fiber", "fiber_g")' in forms_js
    for fname, text in (
        ("index.html", html),
        ("state.js", state_js),
        ("format.js", format_js),
        ("meds_labs.js", meds_labs_js),
    ):
        assert "glucose_mg_dl" not in text, f"Phantom glucose_mg_dl should be removed from {fname}"

    # POLISH-HEALTH-3: update_med_regimen diff preview in advisor.js + 360px responsive stack
    assert 'pr.action === "update_med_regimen"' in advisor_js
    assert "renderProposalDiffTable(" in advisor_js
    assert "Effective date" in advisor_js
    assert "Intended effect" in advisor_js
    assert "Change note" in advisor_js
    assert ".proposal-diff-table > div" in css

    # Node verification of formatClockTime, toTimeInputValue, and formatSleepSummary (bedtime/wake_time)
    format_uri = (static_dir / "js" / "format.js").resolve().as_uri()
    node_check = f"""
import assert from "node:assert/strict";
import {{
  formatClockTime,
  toTimeInputValue,
  formatSleepSummary,
}} from {format_uri!r};

assert.equal(toTimeInputValue("22:45"), "22:45");
assert.equal(toTimeInputValue("6:30"), "06:30");
assert.equal(toTimeInputValue("10:45 PM"), "22:45");
assert.equal(toTimeInputValue("12:15 AM"), "00:15");
assert.equal(toTimeInputValue("12:30 PM"), "12:30");
assert.equal(toTimeInputValue(""), "");

assert.equal(formatClockTime("22:45"), "10:45 PM");
assert.equal(formatClockTime("06:30"), "6:30 AM");
assert.equal(formatClockTime("00:05"), "12:05 AM");
assert.equal(formatClockTime("12:00"), "12:00 PM");

assert.equal(
  formatSleepSummary({{ sleep_hours: 7.5, bedtime: "22:45", wake_time: "06:30", sleep_quality: 4, awakenings: 1 }}),
  "7.5 hrs · 10:45 PM–6:30 AM · quality 4/5 · 1 wakeup",
);
assert.equal(
  formatSleepSummary({{ sleep_hours: 7, bedtime: "23:00" }}),
  "7 hrs · bed 11:00 PM",
);
assert.equal(
  formatSleepSummary({{ wake_time: "06:15" }}),
  "woke 6:15 AM",
);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", node_check], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Node POLISH-HEALTH-1..3 helper check failed: {res.stderr}"


def test_wave2_health1_to_health6_ui_css_and_js_contracts() -> None:
    """Wave 2 consolidation contracts (HEALTH-1..6 + HABITS-6 + fb_2db20ec62cf9237e)."""
    import re

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    sw_extra = (static_dir / "sw-extra.js").read_text(encoding="utf-8")
    manifest = (static_dir / "manifest.json").read_text(encoding="utf-8")
    charts_js = (static_dir / "charts.js").read_text(encoding="utf-8")
    trends_js = (static_dir / "js" / "views" / "trends.js").read_text(encoding="utf-8")
    today_js = (static_dir / "js" / "views" / "today.js").read_text(encoding="utf-8")
    timeline_js = (static_dir / "js" / "views" / "timeline.js").read_text(encoding="utf-8")
    advisor_js = (static_dir / "js" / "advisor.js").read_text(encoding="utf-8")
    state_js = (static_dir / "js" / "state.js").read_text(encoding="utf-8")
    api_js = (static_dir / "js" / "api.js").read_text(encoding="utf-8")

    # HEALTH-1 + HABITS-6: clinical domain copy & subtle additive 'Test in Habits' link on Trends correlations
    assert "habit experiments" not in html.lower()
    assert "Logs &amp; habits" not in html
    assert "14-day experiment" not in html
    assert "habit tracker" not in manifest.lower()
    assert "Test in Habits" in trends_js
    assert 'a.key === "habits"' in trends_js
    # Historical applied/dismissed proposal fallback preserved in advisor.js
    assert 'pr.action === "save_protocol"' in advisor_js
    assert 'pr.action === "save_experiment_idea"' in advisor_js

    # HEALTH-2 (fb_2db20ec62cf9237e): Today suggestions horizontal strip stability & no negative vertical ::after overflow
    assert ".nudge-chip-action::after" not in css
    assert re.search(r"\.nudge-chip-dismiss::after\s*\{\s*content:\s*none;\s*\}", css)
    assert re.search(r"@media\s*\(min-width:\s*961px\)\s*\{\s*\.omni-nudges\.h-scroll-fade,\s*\.frequent-chips\.h-scroll-fade\s*\{[^}]*mask:\s*none;", css)
    mq960 = css[css.index("@media (max-width: 960px)") : css.index("@media (max-width: 640px)")]
    assert "overflow-y: hidden;" in mq960
    assert "touch-action: pan-x;" in mq960
    assert ".omni-nudges" in mq960 and ".frequent-chips" in mq960
    assert r'replace(/\s+due(?:\s+\([^)]*\))?$/i, "")' in today_js

    # HEALTH-3: orphaned routes/helpers/CSS/Doctor Brief duplicate exports removed
    assert '"/api/interventions"' not in sw_extra
    assert '"/api/protocols"' not in sw_extra
    assert "CORRELATION_EXPERIMENT_PRESETS" not in state_js
    assert "openPrefilledInterventionDialog" not in trends_js
    assert "downloadExport" not in api_js
    for dead_id in ('id="doctor-export-json-btn"', 'id="doctor-export-csv-btn"', 'data-doctor-export="json"', 'data-doctor-export="csv"'):
        assert dead_id not in html
    for dead_css in (".regression-card", ".habit-row-head", ".exp-card", ".dots-7d", ".idea-card", ".rating-pills", ".kind-habit", ".kind-exp"):
        assert dead_css not in css
    assert ".weekly-review-item" in css
    assert 'box.className = "weekly-review-item"' in trends_js

    # HEALTH-4: #intervention-dialog is a manual-only Edit Linked Trial modal
    dlg_html = html[html.index('id="intervention-dialog"') : html.index('id="med-dialog"')]
    assert "Edit Linked Trial" in dlg_html
    assert 'value="idea"' not in dlg_html
    assert "auto_detect_rule" not in dlg_html

    # HEALTH-5: retired stress prompt removed from symptom advisor prompt
    assert ", and stress" not in timeline_js

    # HEALTH-6: Trends legend and chart marker labels reflect linked trials only
    legend_html = html[html.index('id="trends-marker-legend"') : html.index('id="generate-weekly-review-btn"')]
    assert "Linked Trial Started" in legend_html
    assert "Linked Trial Proven" in legend_html
    assert "Experiment Started" not in legend_html
    assert "Proven Habit Graduated" not in legend_html
    assert '"Linked trial proven"' in charts_js
    assert '"Linked trial"' in charts_js
    assert "kind-habit" not in trends_js and "kind-exp" not in trends_js


def test_health_polish_chips_dose_step_delete_sortable_labs_and_cleanup() -> None:
    """Verify fb_e0ccccf74bb7f333 (no xN counts), dose-step delete UI, sortable Labs table, orphaned UI cleanup & icons."""
    import json
    import re
    import subprocess

    from app.prompts import build_today_checkin_context
    from toolbox_core.ui import UI_STATIC_DIR

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = read_all_static_js(static_dir)
    today_js = (static_dir / "js" / "views" / "today.js").read_text(encoding="utf-8")
    meds_labs_js = (static_dir / "js" / "views" / "meds_labs.js").read_text(encoding="utf-8")
    advisor_js = (static_dir / "js" / "advisor.js").read_text(encoding="utf-8")
    state_js = (static_dir / "js" / "state.js").read_text(encoding="utf-8")
    editors_js = (static_dir / "js" / "modals" / "editors.js").read_text(encoding="utf-8")
    forms_js = (static_dir / "js" / "modals" / "forms.js").read_text(encoding="utf-8")

    # 1. Feedback fb_e0ccccf74bb7f333: Quick-Repeat chips omit visible ×N frequency counts
    freq_fn = today_js[today_js.index("export function renderFrequentChips(") : today_js.index("export function renderKpis(")]
    assert "frequent-chip-title" in freq_fn
    assert "frequent-chip-meta" in freq_fn
    assert "frequent-chip-count" not in freq_fn
    assert "×${item.count}" not in freq_fn
    assert "logged ${item.count}" not in freq_fn
    assert ".frequent-chip-count" not in css

    # 2. Inline delete control for mistyped med_dose_history titration steps (zero native confirm)
    assert "/dose-history/" in meds_labs_js
    assert "const canRemoveSteps = steps.length > 1;" in meds_labs_js
    assert "dose-step-remove" in meds_labs_js
    assert "btn-chip-close" in meds_labs_js
    assert "confirmAction({" in meds_labs_js
    assert ".dose-step-remove" in css
    assert ".dose-step.has-remove" in css

    # 3. CORE-2 sortable Lab Results headers (.tb-sort-btn, wireSortableTable, sortRows, attached history rows)
    assert "wireSortableTable(" in meds_labs_js
    assert "sortRows(" in meds_labs_js
    assert 'commandfor", "labs-table"' in meds_labs_js
    assert 'command", "--sort"' in meds_labs_js
    assert "tb-sort-btn" in meds_labs_js
    assert "aria-sort" in meds_labs_js
    assert "labs-table-caption" in meds_labs_js
    assert "labs-mobile-sort" in meds_labs_js
    assert "lab-history-row" in meds_labs_js
    assert "moveBefore" in meds_labs_js
    for sort_key in ('sortKey: "biomarker"', 'sortKey: "date"', 'sortKey: "delta"', 'sortKey: "flag"'):
        assert sort_key in meds_labs_js, f"Missing {sort_key} in renderLabsTable"
    assert ".labs-mobile-sort" in css

    # 4. Retired orphaned Protocols/Ideas UI & legacy subjective Energy= leftovers
    for removed_html in ('id="protocol-modal"', 'id="protocol-form"', 'id="pf-mode-toggle"', 'id="pf-submit-btn"'):
        assert removed_html not in html, f"{removed_html} should be retired from index.html"
    for removed_sym in (
        "openNewProtocolDialog",
        "openEditProtocolDialog",
        "openNewIdeaDialog",
        "applyProtocolFields",
        "playbookArchiveOpenId",
    ):
        assert removed_sym not in app_js, f"{removed_sym} should be retired from static JS"
    assert "saveProtoBtn" not in advisor_js
    assert "saveIdeaBtn" not in advisor_js
    assert "protocol-modal" not in forms_js
    assert "protocol-form" not in forms_js
    assert "protocol-modal" not in editors_js
    assert "protocols: []" not in state_js
    assert '"stress"' not in state_js
    assert ".protocol-card" not in css
    assert ".protocol-disclosure" not in css

    # Stale Energy= text removed from build_today_checkin_context()
    checkin_ctx = build_today_checkin_context(
        {
            "today": "2026-03-25",
            "today_summary": {
                "meal_count": 2,
                "kcal_est": 1350,
                "protein_g": 95,
                "fiber_g": 24,
                "sodium_mg": 1400,
                "active_min": 35,
                "caffeine_mg": 120,
                "std_drinks": 0,
                "energy": None,
                "entries_logged": [],
                "due_med_stacks": [],
                "checkin_habits": [],
            },
            "routine_baseline": {"window_days": 14, "logged_days": 10},
        }
    )
    assert "Energy=" not in checkin_ctx
    assert "Alcohol=0 std drinks" in checkin_ctx

    # 5. Every <tb-icon>, tbIcon(), and makeUiIcon() icon name across static assets is valid in manifest.json
    manifest = json.loads((UI_STATIC_DIR / "manifest.json").read_text(encoding="utf-8"))
    allowed_icons = set(manifest["icons"]["allowed"])
    forbidden_icons = set(manifest["icons"]["forbidden"])
    for path in sorted(static_dir.rglob("*")):
        if path.suffix not in {".html", ".js"}:
            continue
        text = path.read_text(encoding="utf-8")
        names: list[str] = []
        names.extend(re.findall(r'<tb-icon\b[^>]*\bname=["\']([^"\']+)["\']', text))
        for m in re.finditer(r"(?:tbIcon|makeUiIcon)\(([^)]+)\)", text):
            names.extend(re.findall(r'["\']([a-z0-9-]+)["\']', m.group(1).split(",")[0]))
        names.extend(re.findall(r'setAttribute\(\s*["\']name["\']\s*,\s*["\']([^"\']+)["\']', text))
        for icon_name in names:
            assert icon_name in allowed_icons and icon_name not in forbidden_icons, (
                f"Invalid icon {icon_name!r} in {path.relative_to(static_dir)}"
            )

    # 6. Node verification of Lab sorting helpers (flag severity, delta magnitude, null-last, & attached history rows)
    format_uri = (static_dir / "js" / "format.js").resolve().as_uri()
    ui_uri = (UI_STATIC_DIR / "ui.js").resolve().as_uri()
    node_check = f"""
import assert from "node:assert/strict";
import {{
  getLabFlagSeverity,
  computeLabDeltaNumeric,
  computeLabDeltaMagnitude,
}} from {format_uri!r};
import {{ sortRows }} from {ui_uri!r};

assert.ok(getLabFlagSeverity("critical") > getLabFlagSeverity("abnormal"));
assert.ok(getLabFlagSeverity("abnormal") > getLabFlagSeverity("high"));
assert.equal(getLabFlagSeverity("high"), getLabFlagSeverity("low"));
assert.ok(getLabFlagSeverity("low") > getLabFlagSeverity("borderline"));
assert.ok(getLabFlagSeverity("borderline") > getLabFlagSeverity("normal"));
assert.equal(getLabFlagSeverity(""), 0);

assert.equal(computeLabDeltaNumeric({{ value_num: 128 }}, {{ value_num: 145 }}), -17);
assert.equal(computeLabDeltaMagnitude({{ value_num: 128 }}, {{ value_num: 145 }}), 17);
assert.equal(computeLabDeltaMagnitude({{ value_num: 48 }}, {{ value_num: 30 }}), 18);
assert.equal(computeLabDeltaMagnitude({{ value_num: 95 }}, null), null);
assert.equal(computeLabDeltaMagnitude({{ value_num: null }}, {{ value_num: 90 }}), null);

const rows = [
  {{ bio: "Sodium", date: "2026-03-10", flag: getLabFlagSeverity("normal"), delta: null }},
  {{ bio: "LDL Cholesterol", date: "2026-03-22", flag: getLabFlagSeverity("abnormal"), delta: 17 }},
  {{ bio: "Vitamin D", date: "2026-03-15", flag: getLabFlagSeverity("low"), delta: 18 }},
  {{ bio: "Potassium", date: "2026-03-01", flag: getLabFlagSeverity("critical"), delta: 0.4 }},
];

// Flag descending: critical -> abnormal -> low -> normal
assert.deepEqual(
  sortRows(rows, {{ type: "number", direction: "descending", getValue: (r) => r.flag }}).map((r) => r.bio),
  ["Potassium", "LDL Cholesterol", "Vitamin D", "Sodium"],
);
// Delta descending: largest magnitude first, missing delta ALWAYS at bottom
assert.deepEqual(
  sortRows(rows, {{ type: "number", direction: "descending", getValue: (r) => r.delta }}).map((r) => r.bio),
  ["Vitamin D", "LDL Cholesterol", "Potassium", "Sodium"],
);
// Delta ascending: smallest magnitude first, missing delta STILL at bottom
assert.deepEqual(
  sortRows(rows, {{ type: "number", direction: "ascending", getValue: (r) => r.delta }}).map((r) => r.bio),
  ["Potassium", "LDL Cholesterol", "Vitamin D", "Sodium"],
);
// Latest Date descending
assert.deepEqual(
  sortRows(rows, {{ type: "date", direction: "descending", getValue: (r) => r.date }}).map((r) => r.bio),
  ["LDL Cholesterol", "Vitamin D", "Sodium", "Potassium"],
);
// Biomarker ascending
assert.deepEqual(
  sortRows(rows, {{ type: "text", direction: "ascending", getValue: (r) => r.bio }}).map((r) => r.bio),
  ["LDL Cholesterol", "Potassium", "Sodium", "Vitamin D"],
);

// Verify parent + expanded lab-history-row stay glued together when reordered in place
const domChildren = [
  {{ kind: "parent", bio: "Sodium", flag: 0 }},
  {{ kind: "parent", bio: "LDL Cholesterol", flag: 3 }},
  {{ kind: "history", parentBio: "LDL Cholesterol" }},
  {{ kind: "parent", bio: "Potassium", flag: 4 }},
];
const parents = domChildren.filter((n) => n.kind === "parent");
const detailByParent = new Map();
for (let i = 0; i < domChildren.length; i += 1) {{
  const n = domChildren[i];
  if (n.kind === "parent") {{
    const next = domChildren[i + 1];
    detailByParent.set(n, next && next.kind === "history" ? next : null);
  }}
}}
const sortedParents = sortRows(parents, {{ type: "number", direction: "descending", getValue: (r) => r.flag }});
const reordered = [];
for (const p of sortedParents) {{
  reordered.push(p);
  const d = detailByParent.get(p);
  if (d) reordered.push(d);
}}
assert.deepEqual(
  reordered.map((n) => (n.kind === "parent" ? n.bio : `history:${{n.parentBio}}`)),
  ["Potassium", "LDL Cholesterol", "history:LDL Cholesterol", "Sodium"],
);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", node_check], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Node health-polish lab sort check failed: {res.stderr}"


def test_wave3_card_actions_and_shared_overflow_menu_contract() -> None:
    """Verify Wave 3 .tb-card-actions + createOverflowButton migration and dead custom overflow removal."""
    import json
    import re

    from toolbox_core.ui import UI_STATIC_DIR

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = read_all_static_js(static_dir)
    meds_labs_js = (static_dir / "js" / "views" / "meds_labs.js").read_text(encoding="utf-8")
    timeline_js = (static_dir / "js" / "views" / "timeline.js").read_text(encoding="utf-8")
    today_meds_js = (static_dir / "js" / "views" / "today_meds.js").read_text(encoding="utf-8")
    events_js = (static_dir / "js" / "events.js").read_text(encoding="utf-8")

    # 1. Dead custom <details class="med-overflow-menu"> & legacy med action bar CSS/JS removed
    for dead in (
        "med-overflow-menu",
        "med-overflow-trigger",
        "med-overflow-popover",
        "med-overflow-item",
        "med-secondary-inline",
        "med-card-actions",
        "med-primary-btn",
        "lab-del-btn",
    ):
        assert dead not in app_js, f"Dead token {dead!r} still in JS"
        assert dead not in css, f"Dead token {dead!r} still in styles.css"
        assert dead not in html, f"Dead token {dead!r} still in index.html"
    assert "med-overflow-menu" not in events_js

    # 2. Med / Supplement cards use createCardActions() + .tb-card-drawer directly after .tb-card-actions
    assert "createCardActions(" in meds_labs_js
    assert 'drawer.className = "tb-card-drawer"' in meds_labs_js
    assert '"Dose Response"' in meds_labs_js
    assert '"Change Dose"' in meds_labs_js
    assert '"Log Dose"' not in meds_labs_js
    assert '"Track as Trial"' in meds_labs_js
    assert 'icon: "flask"' in meds_labs_js
    assert 'icon: m.active ? "pause" : "play"' in meds_labs_js
    assert 'tone: "danger"' in meds_labs_js

    # Single-source card padding & radius + flex column gap: 0 on .ledger-item
    ledger_match = re.search(r"(?m)^\s*\.ledger-item\s*\{([^}]*)\}", css)
    assert ledger_match, ".ledger-item rule missing in styles.css"
    ledger_block = ledger_match.group(1)
    for decl in (
        "--tb-card-pad-t:",
        "--tb-card-pad-x:",
        "--tb-card-pad-b:",
        "--tb-card-radius:",
        "padding: var(--tb-card-pad-t) var(--tb-card-pad-x) var(--tb-card-pad-b);",
        "border-radius: var(--tb-card-radius);",
        "corner-shape: squircle;",
        "display: flex;",
        "flex-direction: column;",
        "gap: 0;",
    ):
        assert decl in ledger_block, f"Missing {decl!r} in .ledger-item"
    assert ".med-card-body {" in css
    assert ".tb-card-drawer .inline-drawer-form {" in css
    assert ".tb-card-drawer > .dose-response-workbench:first-child {" in css

    # 3. Nested trial sub-bar keeps Graduate + Extend inline and moves Edit/Archive/Delete into createOverflowButton
    trial_fn = meds_labs_js[
        meds_labs_js.index("function buildTrialLifecycleSection(") : meds_labs_js.index("function formatRespMetricVal(")
    ]
    assert '"Graduate"' in trial_fn
    assert "Extend +${extDays}d" in trial_fn
    assert "createOverflowButton(" in trial_fn
    assert 'icon: "archive"' in trial_fn

    # 4. Labs rows use canonical createCardActions() with overflow ONLY when PDF is attached (4 actions)
    lab_fn = meds_labs_js[
        meds_labs_js.index("const makeLabActionWrap =") : meds_labs_js.index("// Group by biomarker")
    ]
    assert "createCardActions(" in lab_fn
    assert 'icon: "robot"' in lab_fn
    assert 'label: "Analyze"' in lab_fn
    assert 'label: "PDF"' in lab_fn
    assert 'icon: "external"' in lab_fn
    assert 'label: "Edit"' in lab_fn
    assert 'label: "Delete"' in lab_fn
    assert 'className: "lab-actions-group"' in lab_fn
    lab_tr_match = re.search(r"(?m)^\s*\.labs-table tbody tr\[data-lab-parent\]\s*\{([^}]*)\}", css)
    assert lab_tr_match, ".labs-table tbody tr[data-lab-parent] mobile card rule missing"
    for decl in (
        "--tb-card-pad-t:",
        "--tb-card-pad-x:",
        "--tb-card-pad-b:",
        "--tb-card-radius:",
        "corner-shape: squircle;",
    ):
        assert decl in lab_tr_match.group(1), f"Missing {decl!r} in narrow lab card"
    assert ".labs-table tbody tr[data-lab-parent] td.lab-actions > .tb-card-actions {" in css

    # 5. Timeline cards use vertical 3-line body + canonical flush createCardActions() (overflow only for needs_review)
    assert "createCardActions(" in timeline_js
    assert "createOverflowButton(" not in timeline_js
    assert '"timeline-card-body"' in timeline_js
    assert '"timeline-head-main"' in timeline_js
    assert 'label: "Approve"' in timeline_js
    assert 'label: "Again"' in timeline_js
    assert 'icon: "retry"' in timeline_js
    assert 'variant: "danger"' in timeline_js
    assert timeline_js.count("createCardActions(") == 4
    tl_row_match = re.search(r"(?m)^\s*\.timeline-row\s*\{([^}]*)\}", css)
    assert tl_row_match, ".timeline-row rule missing in styles.css"
    for decl in (
        "--tb-card-pad-t:",
        "--tb-card-pad-x:",
        "--tb-card-pad-b:",
        "--tb-card-radius:",
        "padding: var(--tb-card-pad-t) var(--tb-card-pad-x) var(--tb-card-pad-b);",
        "border-radius: var(--tb-card-radius);",
        "corner-shape: squircle;",
        "display: flex;",
        "flex-direction: column;",
        "gap: 0;",
    ):
        assert decl in tl_row_match.group(1), f"Missing {decl!r} in .timeline-row"
    tl_sub_match = re.search(r"(?m)^\s*\.timeline-sub\s*\{([^}]*)\}", css)
    assert tl_sub_match, ".timeline-sub rule missing in styles.css"
    assert "flex-direction: column;" in tl_sub_match.group(1)
    assert "justify-content: space-between;" not in tl_sub_match.group(1)
    assert ".timeline-actions" not in css
    assert ".timeline-card-body {" in css

    # 6. Today Med Stacks remain untouched 1-tap check-in controls
    for shared_menu in ("createCardActions", "createOverflowButton", "openActionMenu"):
        assert shared_menu not in today_meds_js

    # 7. Every icon name referenced via `icon:` in meds_labs.js & timeline.js is valid in manifest.json
    manifest = json.loads((UI_STATIC_DIR / "manifest.json").read_text(encoding="utf-8"))
    allowed_icons = set(manifest["icons"]["allowed"])
    for fname, src in (("meds_labs.js", meds_labs_js), ("timeline.js", timeline_js)):
        for m in re.finditer(r'\bicon:\s*([^,\n}]+)', src):
            for icon_name in re.findall(r'["\']([a-z0-9-]+)["\']', m.group(1)):
                assert icon_name in allowed_icons, f"Invalid action menu icon {icon_name!r} in {fname}"


def test_playtest_fixes_x6_x8_and_4_19_to_4_26() -> None:
    """Regression contracts for X6 Advisor, X8 toast audit, and playtest findings 4.19–4.26."""
    import re

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    advisor_js = (static_dir / "js" / "advisor.js").read_text(encoding="utf-8")
    api_js = (static_dir / "js" / "api.js").read_text(encoding="utf-8")
    charts_js = (static_dir / "charts.js").read_text(encoding="utf-8")
    trends_js = (static_dir / "js" / "views" / "trends.js").read_text(encoding="utf-8")
    meds_labs_js = (static_dir / "js" / "views" / "meds_labs.js").read_text(encoding="utf-8")
    today_meds_js = (static_dir / "js" / "views" / "today_meds.js").read_text(encoding="utf-8")
    trackers_js = (static_dir / "js" / "views" / "trackers.js").read_text(encoding="utf-8")

    # X6: Advisor boots closed, consistent starter prompts, ensureLoaded on open, no horizontal-scroll override
    assert 'id="workspace-layout" class="workspace-layout advisor-collapsed"' in html
    assert 'aria-expanded="false"' in html[html.index('id="toggle-advisor-btn"') : html.index('id="toggle-advisor-btn"') + 200]
    assert '<div id="advisor-prompts" class="advisor-prompts"></div>' in html
    assert "export const HEALTH_STARTER_PROMPTS = Object.freeze([" in advisor_js
    assert "starterPromptsEl: $(\"advisor-prompts\")" in advisor_js
    assert "starterPrompts: HEALTH_STARTER_PROMPTS" in advisor_js
    assert "defaultOpen: false" in advisor_js
    assert "ensureThreadsLoaded()" in advisor_js
    assert "const threadsPromise = loadThreads();" in app_js
    assert ".advisor-prompts .tb-chip" not in css
    assert ".advisor-prompts::-webkit-scrollbar" not in css
    # Undoable delete registers pendingDeletes before calling removeLocal
    sched_fn = api_js[api_js.index("export function scheduleUndoableDelete(") : api_js.index("export async function flushPendingDeletesNow(")]
    assert sched_fn.index("pendingDeletes.set(") < sched_fn.index("removeLocal();")

    # 4.19: Meds tab badge immediately re-synced inside renderMedsLabsProfile
    assert "export function syncMedsTabBadge(" in meds_labs_js
    assert "syncMedsTabBadge(activeMedsAll.length);" in meds_labs_js

    # 4.22: Labs row always keeps Edit and Delete inside overflow menu next to Analyze
    lab_fn = meds_labs_js[
        meds_labs_js.index("const makeLabActionWrap =") : meds_labs_js.index("// Group by biomarker")
    ]
    assert "overflowItems.push(" in lab_fn
    assert 'variant: "danger"' not in lab_fn
    assert 'tone: "danger"' in lab_fn

    # 4.23: Sleep Recovery axis titles + bar/line separation, collision-free Goal pill, 1-5 scale integer ticks & tracker legend
    assert 'leftAxisLabel: "RHR (bpm) · HRV (ms)"' in trends_js
    assert 'rightAxisLabel: "Quality (/5)"' in trends_js
    assert 'style: "bar"' in trends_js
    assert "yMin: trk.input_type === \"scale\" ? Number(trk.scale_min || 1) : null" in trends_js
    assert "yMax: trk.input_type === \"scale\" ? Number(trk.scale_max || 5) : null" in trends_js
    assert "${trk.label} (${unitStr})" in trends_js
    assert "chart-goal-pill" in charts_js
    assert "isLeftIntScale" in charts_js

    # 4.24: Mobile 390px KPI odd-last-card span, wrapped filter pills, Doctor Brief nowrap dose cells
    assert ".kpi-grid > .kpi-card:last-child:nth-child(odd)" in css
    assert "grid-column: 1 / -1;" in css
    assert re.search(r"#meds-kind-filters\s*\{[^}]*flex-wrap:\s*wrap;", css)
    assert re.search(r"\.labs-mobile-sort\s*\{[^}]*flex-wrap:\s*wrap;", css)
    assert ".doctor-dose-cell" in css and "white-space: nowrap;" in css
    assert "doctor-dose-cell" in meds_labs_js

    # 4.26: Concise Outcome Timing option & .select-sm preserves padding-inline-end
    assert '<option value="1">Next morning (+1d lag)</option>' in html
    assert "padding: 0.32rem 0.55rem;" not in css
    assert "padding-inline: 0.6rem;" not in css

    # X8: Redundant in-app narration toasts removed (only error/undo/non-obvious kept)
    assert 'tone: "ok"' not in today_meds_js
    assert 'tone: "info"' not in today_meds_js
    assert 'tone: "ok"' not in trackers_js
    assert 'tone: "info"' not in trackers_js
    assert 'tone: "ok"' not in meds_labs_js
    assert 'tone: "info"' not in meds_labs_js

    # R2 Findings #6, #7, #8, #9: Mobile Doctor Brief Options popover left-align, Trends segmented subview sync,
    # 2-col custom-tracker-charts with 260px max SVG height, Lab Panel label, grouped Sleep recovery legend,
    # and universal .h-scroll-fade mask + sync on frequent chips
    events_js = (static_dir / "js" / "events.js").read_text(encoding="utf-8")
    today_js = (static_dir / "js" / "views" / "today.js").read_text(encoding="utf-8")
    assert re.search(
        r"@media\s*\(max-width:\s*640px\)\s*\{\s*\.doctor-export-popover\s*\{[^}]*left:\s*0;[^}]*right:\s*auto;[^}]*max-inline-size:\s*calc\(100dvw - 2rem\);",
        css,
        re.S,
    )
    assert "export function syncTrendsSubviewUi(" in events_js
    assert ".trends-mobile-subview > button[aria-pressed=\"true\"]" in css
    assert re.search(
        r"\.custom-tracker-charts\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\);",
        css,
        re.S,
    )
    assert re.search(r"\.custom-tracker-charts\s+\.chart-svg\s*\{[^}]*max-block-size:\s*260px;", css, re.S)
    assert '<label id="lf-panel-label" for="lf-panel">Panel</label>' in html
    assert 'id="lf-panel"' in html
    assert "chart-legend-group" in trends_js and "· Right:" not in trends_js
    assert ".chart-legend-group" in css and "white-space: nowrap;" in css
    assert "syncScrollFadeElement(container);" in today_js

