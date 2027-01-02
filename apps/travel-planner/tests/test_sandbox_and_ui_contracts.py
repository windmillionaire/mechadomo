"""Sandbox runner, AGENTS.md user notes, dialog progressive disclosure, and UI static contract tests."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.db import Database
from app.main import create_travel_app


def test_decision_dialog_progressive_disclosure_css_and_cache_busters() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")
    js_corpus = "\n".join(
        p.read_text(encoding="utf-8") for p in sorted(static_dir.rglob("*.js"))
    )

    # 1. Decision dialog DOM structure, Autofill/Manual toggle & progressive disclosure elements
    dec_dialog_match = re.search(
        r'<dialog id="decision-dialog"[^>]*>(.*?)</dialog>',
        index_html,
        flags=re.DOTALL,
    )
    assert dec_dialog_match, "#decision-dialog missing from index.html"
    dec_dialog_html = dec_dialog_match.group(1)

    for required_id in (
        'id="dec-mode-toggle"',
        'id="dec-mode-autofill-btn"',
        'id="dec-mode-manual-btn"',
        'id="dec-autofill-pane"',
        'id="dec-manual-pane"',
        'id="dec-autofilled-banner"',
        'id="dec-prefill-bar"',
        'id="dec-prefill-dot"',
        'id="dec-prefill-status"',
        'id="dec-prefill-btn"',
        'id="dec-extract-zone"',
        'id="dec-snippet-input"',
        'id="dec-extract-preview-chip"',
        'id="dec-extract-clear-file"',
        'id="dec-title-input"',
        'id="dec-summary-input"',
        'id="dec-apply-legs-box"',
        'id="dec-apply-legs-check"',
        'id="dec-start-date-wrap"',
        'id="dec-start-date-input"',
        'id="dec-meta-row"',
        'id="dec-booking-details"',
    ):
        assert required_id in dec_dialog_html, f"{required_id} missing from #decision-dialog"

    details_match = re.search(
        r'<details id="dec-booking-details"[^>]*class="decision-booking-details"[^>]*>(.*?)</details>',
        dec_dialog_html,
        flags=re.DOTALL,
    )
    assert details_match, '<details id="dec-booking-details" class="decision-booking-details"> missing'
    details_html = details_match.group(1)
    assert "<summary>Booking &amp; confirmation details (optional)</summary>" in details_html
    assert 'id="dec-extract-zone"' not in details_html, "#dec-extract-zone should live in Autofill pane, not buried in <details>"
    for nested_id in (
        'id="dec-conf-input"',
        'id="dec-cost-input"',
        'id="dec-currency-select"',
        'id="dec-url-input"',
        'id="dec-attach-select"',
    ):
        assert nested_id in details_html, f"{nested_id} must live inside #dec-booking-details"

    # Also verify Option & Schedule modals expose unified Autofill/Manual toggle & snippet textareas
    for modal_prefix in ("opt", "sched"):
        for req_id in (
            f'id="{modal_prefix}-mode-toggle"',
            f'id="{modal_prefix}-autofill-pane"',
            f'id="{modal_prefix}-manual-pane"',
            f'id="{modal_prefix}-snippet-input"',
            f'id="{modal_prefix}-extract-preview-chip"',
            f'id="{modal_prefix}-extract-clear-file"',
            f'id="{modal_prefix}-autofilled-banner"',
        ):
            assert req_id in index_html, f"{req_id} missing from index.html"

    # Non-auth autofill suppression & app-styled inline validation on #decision-form
    assert '<form id="decision-form" class="tb-dialog-shell" method="dialog" autocomplete="off" novalidate>' in dec_dialog_html
    for inp_id in (
        "dec-title-input",
        "dec-summary-input",
        "dec-start-date-input",
        "dec-conf-input",
        "dec-cost-input",
        "dec-url-input",
    ):
        tag_m = re.search(rf'<input[^>]*id="{inp_id}"[^>]*>', dec_dialog_html)
        assert tag_m, f"input #{inp_id} not found"
        tag = tag_m.group(0)
        for attr in (
            'autocomplete="off"',
            'data-1p-ignore="true"',
            'data-lpignore="true"',
            'data-bwignore="true"',
            'data-form-type="other"',
        ):
            assert attr in tag, f"input #{inp_id} missing {attr}"

    # 2. CSS overflow prevention & .decision-booking-details styling
    assert re.search(
        r"\.field-row\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)\s+minmax\(0,\s*1fr\);",
        styles_css,
        flags=re.DOTALL,
    ), ".field-row must use minmax(0, 1fr) minmax(0, 1fr)"
    assert re.search(
        r"\.field-row\.three\s*\{[^}]*grid-template-columns:\s*repeat\(3,\s*minmax\(0,\s*1fr\)\);",
        styles_css,
        flags=re.DOTALL,
    ), ".field-row.three must use repeat(3, minmax(0, 1fr))"
    assert re.search(
        r"\.field\s*\{[^}]*min-width:\s*0;",
        styles_css,
        flags=re.DOTALL,
    ), ".field must set min-width: 0"
    assert re.search(
        r"\.cost-currency-row\s*\{[^}]*min-width:\s*0;",
        styles_css,
        flags=re.DOTALL,
    ), ".cost-currency-row must set min-width: 0"
    assert re.search(
        r"\.field input,\s*\.field select,\s*\.field textarea\s*\{[^}]*min-width:\s*0;[^}]*max-width:\s*100%;",
        styles_css,
        flags=re.DOTALL,
    ), ".field inputs/selects/textareas must set min-width: 0 and max-width: 100%"
    assert 'id="decision-dialog" class="tb-dialog" closedby="any"' in index_html
    assert 'class="tb-segmented modal-mode-toggle"' in dec_dialog_html
    assert ".decision-booking-details {" in styles_css

    # 3. JS progressive disclosure & extractor guards in openDecisionDialog / decisionDialog
    assert 'resolvedStage === "destinations"' in js_corpus
    assert "decModeToggle.hidden = isDestinationStage" in js_corpus
    assert "decExtractZone.hidden = isDestinationStage" in js_corpus
    assert "decMetaRow.hidden = isDestinationStage" in js_corpus
    assert "decBookingDetails.hidden = isDestinationStage" in js_corpus
    assert "decBookingDetails.open = Boolean(decision) || !option" in js_corpus
    assert 'decStatusSelect.value === "booked"' in js_corpus
    assert "decStartDateWrap.hidden = !decApplyLegsCheck.checked" in js_corpus
    assert 'zone.closest("[hidden]")' in js_corpus
    assert "(!decision && !option && !isDestinationStage)" in js_corpus
    assert "if (isDestinationStage) {" in js_corpus

    # 3b. Wave 3 consolidation contracts (TRAVEL-1..5 + studio-parity cleanups)
    boards_js = (static_dir / "boards.js").read_text(encoding="utf-8")
    board_actions_js = (static_dir / "js" / "board_actions.js").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    workspace_js = (static_dir / "js" / "workspace.js").read_text(encoding="utf-8")

    # TRAVEL-1: Hide Apply Votes on prep_checklist
    assert 'tpl !== "prep_checklist"' in boards_js
    # TRAVEL-2: Apply All Days passes replaceUnbooked=true and confirms before replacing unbooked items
    assert 'callbacks.applyProposal(artifact.id, "", true)' in boards_js
    assert "Replace unbooked schedule items?" in board_actions_js
    # TRAVEL-4: Map uses filtered visibleOptions
    assert "buildMapPointsForArtifact(artifact, visibleOptions)" in boards_js
    # TRAVEL-5: Print / Pocket Itinerary deep link navigates to /plan/{tripId}
    assert 'detail.action === "open-pocket-plan"' in app_js
    # Studio parity: #model-select, localStorage model override, appleMapsDirectionsUrl, and #sidebar-trip-cost removed
    assert 'id="model-select"' not in index_html
    assert 'id="sidebar-trip-cost"' not in index_html
    assert "MODEL_STORAGE_KEY" not in js_corpus
    assert "appleMapsDirectionsUrl" not in js_corpus
    assert 'state.activeStage === "schedule"' in workspace_js

    # 4. Zero manual ?v= cache-busters across all static HTML/JS/CSS files (recursive) and legacy duplicates deleted
    for static_file in sorted(static_dir.rglob("*")):
        if not static_file.is_file() or static_file.suffix not in {".html", ".js", ".css"}:
            continue
        text = static_file.read_text(encoding="utf-8")
        stale = re.findall(r"\?v=\d+\b", text)
        assert not stale, f"Manual cache-buster(s) {stale} in {static_file.relative_to(static_dir)}"
    assert not (static_dir / "sw.js").exists(), "Legacy static sw.js should be removed"
    assert not (static_dir / "markdown.js").exists(), "Legacy static markdown.js should be removed"

    # 5. Playtest polish contracts (9.52, 9.53, 9.54, X8)
    # Single <main> landmark in index.html
    assert len(re.findall(r"<main\b", index_html)) == 1, "index.html must have strictly one <main> landmark"
    # Pocket Plan link hidden by default until an active trip is selected
    assert re.search(r'<a id="offline-plan-link"[^>]*\bhidden\b', index_html), "#offline-plan-link must start hidden"
    assert "offlinePlanLink.hidden = true" in workspace_js
    assert "offlinePlanLink.hidden = false" in workspace_js
    # No duplicate Pocket /plan button in Stage 4 header
    schedule_js = (static_dir / "schedule.js").read_text(encoding="utf-8")
    assert "pocket-plan-cta" not in schedule_js
    # Only one Generate Board button rendered in boards.js (in stage header, not duplicated in empty card)
    assert boards_js.count("Generate Board") == 1
    # Inline validation (novalidate) on all modal dialog forms with required/constrained fields
    for form_id in ("trip-form", "option-form", "decision-form", "leg-form", "schedule-form"):
        assert re.search(rf'<form id="{form_id}"[^>]*\bnovalidate\b', index_html), f"#{form_id} must set novalidate"
    assert ".field-error {" in styles_css
    # Stage 4 sub-tabs hide horizontal scrollbar and allow wider board selector pills
    assert re.search(r"\.board-tabs\s*\{[^}]*scrollbar-width:\s*none;", styles_css, flags=re.DOTALL)
    assert ".board-tabs::-webkit-scrollbar" in styles_css
    assert "max-inline-size: 210px" not in styles_css
    # Solid opaque suite popover
    assert ".suite-popover {" in styles_css
    # Compact mobile cost chip stays hidden on desktop even under @supports (text-box)
    assert ".tag-chip.sched-mobile-cost-chip {" in styles_css
    # Quota pluralization handles 1 turn vs N turns
    auth_js = (static_dir / "js" / "auth.js").read_text(encoding="utf-8")
    assert 'turnCount === 1 ? "turn" : "turns"' in auth_js
    # Universal 2-pane advisor drawer & resizer wired via toolbox-ui
    layout_js = (static_dir / "js" / "layout.js").read_text(encoding="utf-8")
    assert "initAdvisorDrawer" in layout_js
    assert "initPaneResizer" in layout_js
    assert "syncChatToggleButton" in layout_js


def test_master_detail_hub_universal_advisor_shell_and_r2_polish(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")
    boards_js = (static_dir / "boards.js").read_text(encoding="utf-8")
    schedule_js = (static_dir / "schedule.js").read_text(encoding="utf-8")
    extractor_js = (static_dir / "js" / "extractor.js").read_text(encoding="utf-8")
    layout_js = (static_dir / "js" / "layout.js").read_text(encoding="utf-8")
    workspace_js = (static_dir / "js" / "workspace.js").read_text(encoding="utf-8")

    # 1. Retired 3-column desktop sidebar & double-stacked mobile tab bars are completely gone
    for retired in (
        "sidebar-toggle-btn",
        'id="sidebar"',
        'id="studio-split"',
        'id="stage-bar"',
        'id="mobile-stage-bar"',
        'class="mobile-tabs',
        'id="board-expand-btn"',
    ):
        assert retired not in index_html, f"Retired 3-column element {retired!r} must be removed from index.html"
    assert ".sidebar-toggle-btn" not in styles_css
    assert ".mobile-tabs" not in styles_css
    assert ".mobile-stage-bar" not in styles_css
    assert ".studio-split" not in styles_css

    # 2. Universal top-left [🤖] toggle & canonical 2-pane .workspace-layout shell
    assert 'id="toggle-advisor-btn"' in index_html
    assert 'class="btn-icon advisor-toggle-btn"' in index_html
    assert '<tb-icon name="robot" size="lg"></tb-icon>' in index_html
    assert 'id="workspace-layout" class="workspace-layout advisor-collapsed is-hub-view"' in index_html
    assert 'id="advisor-pane" class="advisor-pane chat-pane no-print"' in index_html
    assert 'id="advisor-resizer"' in index_html
    assert 'id="advisor-scrim"' in index_html
    assert 'id="chat-close-btn"' in index_html
    assert len(re.findall(r"<main\b", index_html)) == 1
    assert "initAdvisorDrawer" in layout_js
    assert "initPaneResizer" in layout_js

    # 3. View A: Master Trips Hub with All/Upcoming/Past filters, autofill-suppressed search & card grid
    for req_id in (
        'id="trips-hub-view"',
        'id="hub-filter-bar"',
        'data-hub-filter="all"',
        'data-hub-filter="upcoming"',
        'data-hub-filter="past"',
        'id="hub-search-input"',
        'id="new-trip-btn"',
        'id="trips-hub-empty"',
        'id="trips-hub-grid"',
    ):
        assert req_id in index_html, f"{req_id} missing from Trips Hub"
    search_tag = re.search(r'<input[^>]*id="hub-search-input"[^>]*>', index_html)
    assert search_tag, "#hub-search-input not found"
    for attr in (
        'autocomplete="off"',
        'data-1p-ignore="true"',
        'data-lpignore="true"',
        'data-bwignore="true"',
        'data-form-type="other"',
    ):
        assert attr in search_tag.group(0), f"#hub-search-input missing {attr}"
    assert "showTripsHub" in workspace_js
    assert "renderTripsHub" in workspace_js

    # 4. View B: Active Trip Workspace with slim context bar, 5 clean hairline tabs (no 1/2/3/4 numbers) & Details panel
    assert 'id="trip-workspace-view"' in index_html
    assert 'id="back-to-trips-btn"' in index_html
    assert 'id="trip-tabs-bar" class="tabs-bar trip-tabs-bar" role="tablist"' in index_html
    tabs_block = re.search(r'<div id="trip-tabs-bar"[^>]*>(.*?)</div>', index_html, flags=re.DOTALL)
    assert tabs_block, "#trip-tabs-bar not found"
    desktop_tab_labels = re.findall(r'data-trip-tab="([^"]+)"[^>]*>\s*<span>([^<]+)</span>', tabs_block.group(1))
    assert desktop_tab_labels == [
        ("destinations", "Destinations"),
        ("flights", "Flights"),
        ("accommodations", "Stays"),
        ("schedule", "Schedule"),
        ("details", "Details"),
    ]
    assert 'id="trip-details-panel"' in index_html
    assert 'id="sidebar-artifact-list"' in index_html
    assert 'id="upload-list"' in index_html
    assert 'id="member-quota-card"' in index_html

    # 5. Canonical compact single-row text-only mobile bottom nav (<= 960px, no decorative icons, no 1./2./3./4.)
    bnav_block = re.search(
        r'<nav id="mobile-bottom-nav" class="tb-mobile-bottom-nav[^"]*"[^>]*>(.*?)</nav>',
        index_html,
        flags=re.DOTALL,
    )
    assert bnav_block, "#mobile-bottom-nav with .tb-mobile-bottom-nav missing"
    assert "<tb-icon" not in bnav_block.group(1), "Mobile bottom nav must stay text-only with zero decorative icons"
    mobile_tab_labels = re.findall(
        r'data-trip-tab="([^"]+)"[^>]*>.*?<span class="tb-bnav-label">\s*<span>([^<]+)</span>',
        bnav_block.group(1),
        flags=re.DOTALL,
    )
    assert mobile_tab_labels == [
        ("destinations", "Dest"),
        ("flights", "Flights"),
        ("accommodations", "Stays"),
        ("schedule", "Plan"),
        ("details", "Details"),
    ]
    assert "calc(var(--bottom-nav-height, 48px) + env(safe-area-inset-bottom, 0px) + 1rem)" in styles_css

    # 6. R2-X2: Inactive [data-ai] Autofill button cleanly drops border/tint when Manual is selected
    assert '.tb-segmented.modal-mode-toggle > button[data-ai]:not([aria-pressed="true"])' in styles_css
    assert 'autofillModeBtn.setAttribute("aria-pressed", String(isAutofill))' in extractor_js
    assert 'manualModeBtn.setAttribute("aria-pressed", String(!isAutofill))' in extractor_js

    # 7. Stage 3 & Stage 4 board selector pills expose horizontal scroll fade mask
    assert "board-tabs h-scroll-fade" in boards_js
    assert "board-tabs h-scroll-fade" in schedule_js
    assert "wireHorizontalScrollFade" in boards_js
    assert "wireHorizontalScrollFade" in schedule_js
    assert '.h-scroll-fade[data-tb-fade-e="true"]' in styles_css

    # 8. Backend /api/trips exposes schedule_count for Hub stage completion pills
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Admin", "admin")
    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Hub Test Trip"},
    ).json()["trip"]
    assert trip["schedule_count"] == 0
    admin.post(
        f"/api/trips/{trip['id']}/schedule/items",
        headers=csrf_headers,
        json={"title": "Morning Walk", "day_date": "2027-05-01", "booking_status": "idea"},
    )
    listed = admin.get("/api/trips").json()["trips"]
    assert listed[0]["schedule_count"] == 1


def test_badge_optical_centering_and_google_maps_default_links() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")
    plan_css = (static_dir / "plan.css").read_text(encoding="utf-8")
    boards_js = (static_dir / "boards.js").read_text(encoding="utf-8")
    schedule_js = (static_dir / "schedule.js").read_text(encoding="utf-8")
    map_view_js = (static_dir / "map_view.js").read_text(encoding="utf-8")
    plan_js = (static_dir / "plan.js").read_text(encoding="utf-8")
    travel_utils_js = (static_dir / "travel_utils.js").read_text(encoding="utf-8")

    # 1. Text-only Editorial Badges render as inline-block under @supports (text-box) so cap/alphabetic trim applies
    assert ".tag-chip:not(:has(*))" in styles_css
    assert ".meta-row .tag-chip" in styles_css
    assert ".chip:not(:has(*))" in plan_css
    assert ".meta-chips .chip" in plan_css
    assert "padding-block: 0.3125rem;" in styles_css
    assert "padding-block: 0.3125rem;" in plan_css

    # 2. Planning boards, schedule cards, and map popups default to Google Maps place view (no Directions from home / Apple Maps)
    assert '"Google Maps"' in boards_js
    assert '"Directions"' not in boards_js
    assert '"Apple Maps"' not in boards_js
    assert '"Google Maps"' in schedule_js
    assert '"Directions"' not in schedule_js
    assert '"Apple Maps"' not in schedule_js
    assert '"Google Maps"' in map_view_js
    assert '"Directions"' not in map_view_js
    assert '"Apple Maps"' not in map_view_js

    # 3. Pocket /plan defaults to Google Maps place view and restricts Directions to active today items
    assert '"Google Maps"' in plan_js
    assert '"Apple Maps"' not in plan_js
    assert "includeDirections: isToday" in plan_js
    assert "if (cleanAddr)" in travel_utils_js


def test_agents_md_preserves_user_notes_and_loads_custom_prompt(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    from app.prompts import ensure_trip_workspace
    from toolbox_core.overrides import DEFAULT_USER_NOTES_MARKER, clear_override_caches

    clear_override_caches()
    cfg = make_settings()
    (cfg.data_dir / "custom_prompt.md").write_text(
        "Prefer nonstop flights and walkable boutique hotels.",
        encoding="utf-8",
    )
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Kyoto Spring", "home_origin": "SFO"},
    ).json()["trip"]
    tid = trip["id"]

    agents_file = cfg.trips_dir / tid / "AGENTS.md"
    initial = agents_file.read_text(encoding="utf-8")
    assert "Prefer nonstop flights and walkable boutique hotels." in initial
    assert DEFAULT_USER_NOTES_MARKER in initial

    # Append custom notes below marker and regenerate workspace (e.g. patching trip title)
    agents_file.write_text(initial + "Custom trip note: avoid red-eye flights with kids.\n", encoding="utf-8")
    assert (
        admin.patch(
            f"/api/trips/{tid}",
            headers=csrf_headers,
            json={"title": "Kyoto & Osaka Spring"},
        ).status_code
        == 200
    )

    db = Database(cfg.db_path)
    ensure_trip_workspace(cfg.trips_dir, db, tid, data_dir=cfg.data_dir)
    regenerated = agents_file.read_text(encoding="utf-8")
    assert "Kyoto & Osaka Spring" in regenerated
    assert "Custom trip note: avoid red-eye flights with kids." in regenerated
    assert "Prefer nonstop flights and walkable boutique hotels." in regenerated

    # First speaker turn also injects custom_prompt and forwards stage_context as active_tab
    resp = admin.post(
        f"/api/trips/{tid}/turns",
        headers=csrf_headers,
        json={"prompt": "Suggest flight options", "stage_context": "flights"},
    )
    assert resp.status_code == 200
    assert "Prefer nonstop flights and walkable boutique hotels." in fake_runner.calls[-1]["prompt"]
    assert fake_runner.calls[-1]["active_tab"] == "flights"


def test_docker_sandbox_runner_isolates_admin_oauth_and_uses_core_args(
    tmp_path: Path, make_settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.agent_runner import DockerAgyRunner

    cfg = make_settings()
    assert cfg.admin_gemini_dir is not None
    (cfg.admin_gemini_dir / "antigravity-cli").mkdir(parents=True, exist_ok=True)
    (cfg.admin_gemini_dir / "antigravity-cli" / "antigravity-oauth-token-unified").write_text(
        "tok", encoding="utf-8"
    )
    (cfg.admin_gemini_dir / "antigravity-cli" / "conversation_summaries.db").write_text(
        "sqlite-lock-risk", encoding="utf-8"
    )

    monkeypatch.setenv("TOOLBOX_SANDBOX_CPUS", "2.0")
    runner = DockerAgyRunner(cfg)
    trip_dir = tmp_path / "trip-ws"
    trip_dir.mkdir()
    cmd, env_file = runner._build_docker_cmd(
        container_name="app-run-travel-t1",
        user_id="u1",
        user_role="admin",
        trip_id="trp1",
        trip_dir=trip_dir,
        prompt="hello",
    )
    assert env_file is None
    assert "wake-hub.keep-awake=true" in cmd
    assert "--cpus=2.0" in cmd
    isolated = cfg.users_dir / "u1" / "gemini-state" / "admin-oauth" / "trp1"
    assert f"{isolated}:/home/student/.gemini" in cmd
    assert (isolated / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
    assert not (isolated / "antigravity-cli" / "conversation_summaries.db").exists()
