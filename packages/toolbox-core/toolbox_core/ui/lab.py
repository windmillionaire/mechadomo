"""Live interactive Kitchen-Sink Component Showcase served at ``/_toolbox/lab``."""

from __future__ import annotations

import html
import json
from typing import Any

from toolbox_core.csp import build_csp_header, extract_inline_module_script_sha256s


def build_lab_csp_header(html_doc: str) -> tuple[str, str]:
    """Return a CSP header allowing only ``/_toolbox/lab``'s hashed inline module script."""
    script_hashes = extract_inline_module_script_sha256s(html_doc)
    return build_csp_header(extra_script_hashes=script_hashes)


def build_mock_extract_payload(text: str = "", filename: str = "") -> dict[str, Any]:
    """Return a deterministic, secret-free mock extraction result for the UI Lab."""
    clean_text = " ".join(str(text or "").split()).strip()
    clean_file = str(filename or "").strip()

    if clean_file and not clean_text:
        title = clean_file.rsplit(".", 1)[0].replace("_", " ").replace("-", " ").title()
        return {
            "title": title or "Scanned Receipt",
            "category": "Document",
            "amount": "48.50",
            "notes": f"Extracted from attached file ({clean_file}).",
            "source": "mock_lab_file",
        }

    if clean_text:
        snippet = clean_text[:60]
        return {
            "title": snippet,
            "category": "Quick Entry",
            "amount": "24.00",
            "notes": f"Parsed from pasted text ({len(clean_text)} chars).",
            "source": "mock_lab_text",
        }

    return {
        "title": "Piranesi",
        "category": "Book",
        "amount": "18.99",
        "notes": "Susanna Clarke — demo autofill payload.",
        "source": "mock_lab_default",
    }


def render_lab_html(
    *,
    prefix: str,
    ui_hash: str,
    head_tags: str,
    accents: list[dict[str, str]],
    icon_names: list[str],
) -> str:
    """Render the self-contained interactive Kitchen-Sink UI Lab HTML page."""
    clean_prefix = "/" + prefix.strip("/") if prefix.strip("/") else ""
    ui_base = f"{clean_prefix}/v/{ui_hash}"
    accents_json = json.dumps(accents).replace("</", "<\\/")
    icons_json = json.dumps(icon_names).replace("</", "<\\/")

    accent_options = "\n".join(
        f'<option value="{html.escape(a["key"])}"'
        f'{" selected" if a["key"] == "health" else ""}>'
        f'{html.escape(a.get("hue") or a["key"].title())} · {html.escape(a["name"])}'
        f"</option>"
        for a in accents
    )

    icon_tiles = "\n".join(
        f'<div class="lab-icon-tile" title="{html.escape(name)}">'
        f'<tb-icon name="{html.escape(name)}" size="md"></tb-icon>'
        f"<span>{html.escape(name)}</span>"
        f"</div>"
        for name in icon_names
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content">
  <meta name="color-scheme" content="light dark">
  <meta name="theme-color" content="#f8f7f4" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#131518" media="(prefers-color-scheme: dark)">
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Crect width='16' height='16' rx='4' fill='%2311645c'/%3E%3Cg fill='%23ffffff'%3E%3Crect x='3' y='3' width='4.2' height='4.2' rx='1'/%3E%3Crect x='8.8' y='3' width='4.2' height='4.2' rx='1'/%3E%3Crect x='3' y='8.8' width='4.2' height='4.2' rx='1'/%3E%3Crect x='8.8' y='8.8' width='4.2' height='4.2' rx='1'/%3E%3C/g%3E%3C/svg%3E">
  <title>Mechadomo — UI Component Lab</title>
  {head_tags}
  <style>
    /* Lab-only preview framing (scoped strictly to /_toolbox/lab) */
    .lab-bar {{
      position: sticky;
      top: 0;
      z-index: 35;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 0.6rem;
      padding: 0.55rem 1rem;
      background: color-mix(in oklab, var(--surface) 94%, transparent);
      backdrop-filter: blur(10px);
      border-bottom: 1px solid var(--border);
    }}
    .lab-bar-group {{
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 0.5rem;
    }}
    .lab-hash {{
      font-family: var(--font-mono);
      font-size: 0.74rem;
      padding: 0.16rem 0.45rem;
      border-radius: var(--radius-xs);
      background: var(--surface-2);
      border: 1px solid var(--border);
      color: var(--muted);
    }}
    .lab-accent-pick {{
      display: inline-flex;
      align-items: center;
      gap: 0.45rem;
      padding: 0.18rem 0.5rem;
      border-radius: var(--radius-sm);
      border: 1px solid var(--border);
      background: var(--surface);
    }}
    .lab-accent-pick select {{
      border: 0;
      background: transparent;
      padding: 0.2rem 0.25rem;
      min-block-size: 28px;
      font-weight: 600;
    }}
    .lab-swatch {{
      inline-size: 11px;
      block-size: 11px;
      border-radius: 3px;
      background: var(--accent);
      flex: none;
    }}
    .lab-stage {{
      margin: 0 auto;
      padding: 1.25rem 1.1rem 4rem;
      max-inline-size: 1120px;
      display: flex;
      flex-direction: column;
      gap: 1.25rem;
      background: var(--bg);
      color: var(--text);
    }}
    @media (prefers-reduced-motion: no-preference) {{
      .lab-stage {{
        transition: max-inline-size 180ms var(--ease-standard);
      }}
    }}
    .lab-stage.lab-frame-mobile {{
      max-inline-size: 390px;
      border-inline: 1px solid var(--border);
      min-block-size: calc(100dvh - 58px);
    }}
    .lab-stage.lab-preview-light {{
      color-scheme: light;
      --bg: var(--bg-light);
      --surface: var(--surface-light);
      --surface-2: var(--surface-2-light);
      --border: var(--border-light);
      --text: var(--text-light);
      --muted: var(--muted-light);
      --accent: var(--accent-light);
      --accent-fg: var(--accent-fg-light);
      --ok: var(--ok-light);
      --ok-fg: var(--ok-fg-light);
      --warm: var(--warm-light);
      --warm-fg: var(--warm-fg-light);
      --danger: var(--danger-light);
      --danger-fg: var(--danger-fg-light);
      --tb-series-1: var(--tb-series-1-light);
      --tb-series-2: var(--tb-series-2-light);
      --tb-series-3: var(--tb-series-3-light);
      --tb-series-4: var(--tb-series-4-light);
      --tb-series-5: var(--tb-series-5-light);
      --tb-series-6: var(--tb-series-6-light);
      --tb-viz-done: var(--tb-viz-done-light);
      --tb-viz-track: var(--tb-viz-track-light);
      --shadow-overlay: 0 8px 24px rgb(20 22 26 / 0.12), 0 2px 6px rgb(20 22 26 / 0.06);
    }}
    .lab-stage.lab-preview-dark {{
      color-scheme: dark;
      --bg: var(--bg-dark);
      --surface: var(--surface-dark);
      --surface-2: var(--surface-2-dark);
      --border: var(--border-dark);
      --text: var(--text-dark);
      --muted: var(--muted-dark);
      --accent: var(--accent-dark);
      --accent-fg: var(--accent-fg-dark);
      --ok: var(--ok-dark);
      --ok-fg: var(--ok-fg-dark);
      --warm: var(--warm-dark);
      --warm-fg: var(--warm-fg-dark);
      --danger: var(--danger-dark);
      --danger-fg: var(--danger-fg-dark);
      --tb-series-1: var(--tb-series-1-dark);
      --tb-series-2: var(--tb-series-2-dark);
      --tb-series-3: var(--tb-series-3-dark);
      --tb-series-4: var(--tb-series-4-dark);
      --tb-series-5: var(--tb-series-5-dark);
      --tb-series-6: var(--tb-series-6-dark);
      --tb-viz-done: var(--tb-viz-done-dark);
      --tb-viz-track: var(--tb-viz-track-dark);
      --shadow-overlay: 0 12px 32px rgb(0 0 0 / 0.54), 0 2px 8px rgb(0 0 0 / 0.36);
    }}
    .lab-row {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.5rem;
    }}
    .lab-sec-head {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.5rem;
      flex-wrap: wrap;
      padding-bottom: 0.55rem;
      border-bottom: 1px solid var(--border);
    }}
    .lab-sec-id {{
      font-family: var(--font-mono);
      font-size: 0.75rem;
      font-weight: 700;
      padding: 0.14rem 0.45rem;
      border-radius: var(--radius-xs);
      background: var(--accent);
      color: var(--accent-fg);
    }}
    .lab-swatches {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
      gap: 0.5rem;
    }}
    .lab-sw {{
      padding: 0.55rem 0.7rem;
      border-radius: var(--radius-sm);
      border: 1px solid var(--border);
      font-size: 0.8rem;
      font-weight: 650;
      display: flex;
      flex-direction: column;
      gap: 0.15rem;
    }}
    .lab-icon-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(108px, 1fr));
      gap: 0.4rem;
    }}
    .lab-icon-tile {{
      display: flex;
      align-items: center;
      gap: 0.45rem;
      padding: 0.45rem 0.55rem;
      border-radius: var(--radius-sm);
      border: 1px solid var(--border);
      background: var(--surface-2);
      font-family: var(--font-mono);
      font-size: 0.73rem;
      color: var(--text);
    }}
    .lab-split-shell {{
      display: grid;
      grid-template-columns: var(--lab-advisor-w, 380px) 1px minmax(0, 1fr);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      overflow: hidden;
      min-block-size: 380px;
      background: var(--bg);
    }}
    @media (max-width: 720px) {{
      .lab-split-shell {{
        grid-template-columns: minmax(0, 1fr);
      }}
      .lab-split-shell > .pane-resizer {{
        display: none;
      }}
    }}
    .lab-table-narrow {{
      max-inline-size: 420px;
    }}
  </style>
</head>
<body>
  <header class="lab-bar">
    <div class="lab-bar-group">
      <strong class="brand-name">Mechadomo UI Lab</strong>
      <span class="lab-hash" id="lab-ui-hash">v/{html.escape(ui_hash)}</span>
    </div>
    <div class="lab-bar-group">
      <div class="tb-segmented" role="group" aria-label="Color preview mode" id="lab-scheme-seg">
        <button type="button" data-scheme="auto" aria-pressed="true"><span>OS</span></button>
        <button type="button" data-scheme="light" aria-pressed="false"><span>Light</span></button>
        <button type="button" data-scheme="dark" aria-pressed="false"><span>Dark</span></button>
      </div>
      <label class="lab-accent-pick" title="Switch Editorial Jewel Accent">
        <span class="lab-swatch" aria-hidden="true"></span>
        <select id="lab-accent-select" autocomplete="off" aria-label="Editorial Jewel Accent">
          {accent_options}
        </select>
      </label>
      <div class="tb-segmented" role="group" aria-label="Viewport frame" id="lab-frame-seg">
        <button type="button" data-frame="desktop" aria-pressed="true"><span>Desktop</span></button>
        <button type="button" data-frame="mobile" aria-pressed="false"><span>Mobile</span></button>
      </div>
    </div>
  </header>

  <main id="lab-stage" class="lab-stage">
    <!-- D1-A: Surfaces & Tokens -->
    <section class="card" aria-labelledby="lab-d1">
      <div class="lab-sec-head">
        <div class="lab-row"><span class="lab-sec-id">D1-A</span><h2 id="lab-d1">Pure Flat Hairline Surfaces &amp; oklab Tints</h2></div>
        <span class="badge badge-accent">Zero Specular Rim · Zero Resting Shadow</span>
      </div>
      <div class="card-well">
        <div class="lab-row" style="justify-content: space-between;">
          <strong>Nested Well (--surface-2 on --surface)</strong>
          <span class="muted tiny num">1px solid var(--border)</span>
        </div>
      </div>
      <div class="lab-swatches">
        <div class="lab-sw" style="background: var(--accent-tint); border-color: var(--accent-border); color: var(--accent);">
          <span>Accent Tint</span><span class="tiny">in oklab 11%</span>
        </div>
        <div class="lab-sw" style="background: var(--ok-tint); border-color: var(--ok-border); color: var(--ok);">
          <span>OK Tint</span><span class="tiny">in oklab 12%</span>
        </div>
        <div class="lab-sw" style="background: var(--warm-tint); border-color: var(--warm-border); color: var(--warm);">
          <span>Warm Tint</span><span class="tiny">in oklab 12%</span>
        </div>
        <div class="lab-sw" style="background: var(--danger-tint); border-color: var(--danger-border); color: var(--danger);">
          <span>Danger Tint</span><span class="tiny">in oklab 12%</span>
        </div>
      </div>
    </section>

    <!-- D2: Buttons & Zero-Width-Jump Loading -->
    <section class="card" aria-labelledby="lab-d2">
      <div class="lab-sec-head">
        <div class="lab-row"><span class="lab-sec-id">D2</span><h2 id="lab-d2">Buttons, Classic Robot AI &amp; Zero-Width-Jump Loading</h2></div>
        <span class="muted tiny">Click loading buttons to verify zero horizontal jump</span>
      </div>
      <div class="lab-row">
        <button type="button" class="btn btn-primary"><span>Primary</span></button>
        <button type="button" class="btn btn-secondary"><span>Secondary</span></button>
        <button type="button" class="btn btn-ghost"><span>Ghost</span></button>
        <button type="button" class="btn btn-ai">
          <tb-icon name="robot"></tb-icon><span>AI Action</span>
        </button>
        <button type="button" class="btn btn-danger"><span>Delete</span></button>
        <button type="button" class="btn btn-danger-ghost"><span>Remove</span></button>
        <button type="button" class="btn btn-secondary btn-sm"><span>Small 30px</span></button>
        <button type="button" class="btn btn-primary btn-loadable" id="lab-load-btn" data-loading="false">
          <span class="btn-content"><tb-icon name="robot"></tb-icon><span>Simulate Loading</span></span>
          <progress class="tb-spinner tb-spinner-sm" aria-label="Working"></progress>
        </button>
      </div>
    </section>

    <!-- D3-A: Zero-Sparkles SVG Sprite & 2-Tier Close Buttons -->
    <section class="card" aria-labelledby="lab-d3">
      <div class="lab-sec-head">
        <div class="lab-row"><span class="lab-sec-id">D3-A</span><h2 id="lab-d3">Canonical SVG Sprite (28 Icons · Zero Sparkles) &amp; Close Tiers</h2></div>
        <div class="lab-row">
          <button type="button" class="btn-icon" aria-label="Close panel"><tb-icon name="close"></tb-icon></button>
          <button type="button" class="btn-icon btn-icon-ghost" aria-label="Dismiss"><tb-icon name="close"></tb-icon></button>
          <button type="button" class="btn-icon btn-icon-danger" aria-label="Delete item"><tb-icon name="trash"></tb-icon></button>
          <span class="badge">
            <span>report_2026.pdf</span>
            <button type="button" class="btn-chip-close btn-icon-danger" aria-label="Remove attachment"><tb-icon name="close" size="sm"></tb-icon></button>
          </span>
        </div>
      </div>
      <div class="lab-icon-grid">
        {icon_tiles}
      </div>
    </section>

    <!-- D4: Switches & Gliding Segmented Controls -->
    <section class="card" aria-labelledby="lab-d4">
      <div class="lab-sec-head">
        <div class="lab-row"><span class="lab-sec-id">D4</span><h2 id="lab-d4">Tactile Pill Switch &amp; Anchor-Gliding Segmented Controls</h2></div>
      </div>
      <div class="lab-row" style="justify-content: space-between;">
        <label class="tb-switch-row" style="gap: 1rem;">
          <span class="tb-switch-copy">
            <strong>Evening Check-In Reminder</strong>
            <span class="muted tiny">Notify via Web Push when today's log is empty</span>
          </span>
          <input type="checkbox" role="switch" checked
            autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
        </label>
        <div class="tb-segmented" role="group" aria-label="Demo view mode" id="lab-demo-seg">
          <button type="button" data-ai aria-pressed="true"><tb-icon name="robot"></tb-icon><span>Autofill</span></button>
          <button type="button" aria-pressed="false"><span>Manual</span></button>
          <button type="button" aria-pressed="false"><span>History</span></button>
        </div>
      </div>
    </section>

    <!-- D5-A: Tabs, Chips, Badges & Dead-Center .tb-count -->
    <section class="card" aria-labelledby="lab-d5">
      <div class="lab-sec-head">
        <div class="lab-row"><span class="lab-sec-id">D5-A</span><h2 id="lab-d5">3-Way Grammar: Hairline Tabs, 6px Chips, Quiet Badges &amp; Dead-Center Counts</h2></div>
      </div>
      <div class="tabs-bar-wrap" style="border: 1px solid var(--border); border-radius: var(--radius-sm);">
        <div class="tabs-bar" role="tablist" aria-label="Sample sections" id="lab-tabs">
          <button type="button" class="tab-btn" role="tab" aria-selected="true"><span>Overview</span></button>
          <button type="button" class="tab-btn" role="tab" aria-selected="false"><span>Holdings</span><span class="tb-count tb-count-accent"><span>4</span></span></button>
          <button type="button" class="tab-btn" role="tab" aria-selected="false"><span>Reviews</span><span class="tb-count"><span>12</span></span></button>
          <button type="button" class="tab-btn" role="tab" aria-selected="false"><span>Archive</span><span class="tb-count"><span>99</span></span></button>
        </div>
      </div>
      <div class="tb-chip-bar" role="group" aria-label="Quick refiners" id="lab-chips">
        <button type="button" class="tb-chip" aria-pressed="true"><span>Short</span></button>
        <button type="button" class="tb-chip" aria-pressed="false"><span>Classic</span></button>
        <button type="button" class="tb-chip" aria-pressed="true"><span>Hidden Gem</span></button>
        <button type="button" class="tb-chip" aria-pressed="false"><span>Unreviewed</span></button>
      </div>
      <div class="lab-row">
        <span class="badge">Taxable</span>
        <span class="badge pill-ok">On Target</span>
        <span class="badge pill-warn">Drift +2.4%</span>
        <span class="badge pill-danger">Overdue</span>
        <span class="badge pill-accent">Active</span>
        <span class="badge badge-quiet" data-tone="ok"><i class="badge-dot" aria-hidden="true"></i><span>Balanced</span></span>
        <span class="badge badge-quiet" data-tone="warm"><i class="badge-dot tb-dot-diamond" aria-hidden="true"></i><span>Review Due</span></span>
        <span class="badge badge-quiet" data-tone="danger"><i class="badge-dot tb-dot-square" aria-hidden="true"></i><span>Action Needed</span></span>
        <span class="tb-count"><span>1</span></span>
        <span class="tb-count tb-count-accent"><span>42</span></span>
      </div>
    </section>

    <!-- D6: Frosted 54px Top Bar & 2-Column ⊞ Suite Switcher -->
    <section class="card" aria-labelledby="lab-d6">
      <div class="lab-sec-head">
        <div class="lab-row"><span class="lab-sec-id">D6</span><h2 id="lab-d6">Frosted 54px Top Bar &amp; 2-Column Editorial Jewel Suite Switcher</h2></div>
      </div>
      <header class="topbar" style="border: 1px solid var(--border); border-radius: var(--radius-sm);">
        <div class="topbar-left">
          <button type="button" class="btn-icon advisor-toggle-btn" id="lab-topbar-advisor" aria-expanded="false" aria-label="Toggle AI Advisor">
            <tb-icon name="robot" size="lg"></tb-icon>
          </button>
          <span class="brand-name" id="lab-topbar-brand">Health Tracker</span>
        </div>
        <div class="topbar-right">
          <button type="button" class="btn-icon" aria-label="New entry"><tb-icon name="plus" size="md"></tb-icon></button>
          <tb-suite-menu id="lab-suite-menu"></tb-suite-menu>
        </div>
      </header>
    </section>

    <!-- D7 & D8-A: Dialogs, Autofill Modal & Fingernail-Free Undo Toasts -->
    <section class="card" aria-labelledby="lab-d7">
      <div class="lab-sec-head">
        <div class="lab-row"><span class="lab-sec-id">D7 + D8-A</span><h2 id="lab-d7">Dialogs, Autofill | Manual Modal &amp; Fingernail-Free Toasts</h2></div>
      </div>
      <div class="lab-row">
        <button type="button" class="btn btn-primary" id="lab-open-autofill">
          <tb-icon name="robot"></tb-icon><span>Open Autofill | Manual Modal</span>
        </button>
        <button type="button" class="btn btn-danger-ghost" id="lab-open-confirm"><span>Open Confirm Dialog</span></button>
        <button type="button" class="btn btn-secondary" id="lab-open-shortcuts"><tb-icon name="keyboard"></tb-icon><span>Shortcuts (?)</span></button>
        <button type="button" class="btn btn-ai" id="lab-toast-undo"><span>Trigger 5s Undo Toast</span></button>
        <button type="button" class="btn btn-secondary" id="lab-toast-ok"><span>OK Toast</span></button>
        <button type="button" class="btn btn-secondary" id="lab-toast-warn"><span>Warm Toast</span></button>
        <button type="button" class="btn btn-secondary" id="lab-toast-danger"><span>Danger Toast</span></button>
      </div>
    </section>

    <!-- D9: AI Advisor Split-Pane, Mock SSE Streaming & 5-State Proposal Card -->
    <section class="card" aria-labelledby="lab-d9">
      <div class="lab-sec-head">
        <div class="lab-row"><span class="lab-sec-id">D9</span><h2 id="lab-d9">AI Advisor Split-Pane, Zero-Leak SSE &amp; 5-State Proposals (10s Undo)</h2></div>
        <button type="button" class="btn btn-ai btn-sm" id="lab-run-sse">
          <tb-icon name="robot"></tb-icon><span>Run Mock SSE Stream</span>
        </button>
      </div>
      <div class="lab-split-shell" id="lab-split-shell">
        <aside class="advisor-pane">
          <div class="advisor-head">
            <span class="advisor-head-title"><tb-icon name="robot" size="md"></tb-icon><span>AI Advisor</span></span>
            <span class="badge">Live Demo</span>
          </div>
          <div class="chat-messages" id="lab-chat-messages">
            <div class="chat-msg chat-msg-user">Rebalance my international equity target to 25% and log a note.</div>
            <div class="chat-msg chat-msg-assistant" id="lab-assistant-bubble">
              <div id="lab-live-activity" hidden></div>
              <details class="tb-tool-trace">
                <summary><span>Ran 2 tools · portfolio_snapshot, target_weights</span></summary>
                <div class="tb-tool-body">
                  <code>GET /internal/context -> 14 accounts, drift +3.1%</code>
                </div>
              </details>
              <div class="chat-md" id="lab-stream-md"></div>
              <div id="lab-proposals-slot" style="display:flex;flex-direction:column;gap:0.45rem;"></div>
              <div id="lab-turn-footer"></div>
            </div>
          </div>
          <form class="chat-composer" id="lab-composer-form" autocomplete="off">
            <div class="chat-composer-row">
              <textarea id="lab-chat-input" class="chat-input" rows="1" placeholder="Ask AI Advisor... (Enter sends, Shift+Enter newline)"
                autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"></textarea>
              <button type="submit" class="btn btn-primary btn-sm"><span>Send</span></button>
            </div>
          </form>
        </aside>
        <div class="pane-resizer" id="lab-pane-resizer" role="separator" aria-orientation="vertical" aria-label="Resize demo advisor" tabindex="0"></div>
        <div style="padding: 1rem; display: flex; flex-direction: column; gap: 0.65rem; min-inline-size: 0;">
          <strong>Main Workspace Pane</strong>
          <p class="muted tiny">Drag the 1px hairline resizer (or focus it and press ArrowLeft / ArrowRight, double-click to reset). Click <strong>Run Mock SSE Stream</strong> to watch zero-leak holdback, live elapsed activity, 5-state Proposal Card with 10s Undo, and malformed fallback.</p>
          <div id="lab-static-malformed"></div>
        </div>
      </div>
    </section>

    <!-- D10: Stackable Container-Query Table, Semantic Skeleton, Empty State & Swatch -->
    <section class="card" aria-labelledby="lab-d10">
      <div class="lab-sec-head">
        <div class="lab-row"><span class="lab-sec-id">D10</span><h2 id="lab-d10">Stackable Table, Semantic aria-busy Skeleton &amp; Empty State</h2></div>
        <div class="lab-row">
          <button type="button" class="btn btn-secondary btn-sm" id="lab-toggle-table-width"><span>Toggle Narrow Container</span></button>
          <button type="button" class="btn btn-secondary btn-sm" id="lab-toggle-skeleton"><span>Toggle aria-busy Skeleton</span></button>
        </div>
      </div>
      <div id="lab-table-container">
        <div class="tb-table-wrapper stackable" tabindex="0" role="region" aria-label="Sample holdings">
          <table id="lab-sortable-table">
            <thead>
              <tr>
                <th scope="col" data-sort-key="holding" data-sort-type="text"><button type="button" class="tb-sort-btn"><span>Holding</span></button></th>
                <th scope="col" data-sort-key="category" data-sort-type="text"><button type="button" class="tb-sort-btn"><span>Category</span></button></th>
                <th scope="col" class="num" data-sort-key="balance" data-sort-type="number"><button type="button" class="tb-sort-btn"><span>Balance</span></button></th>
                <th scope="col">Status</th>
                <th scope="col" class="actions-col">Actions</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">
                  <span class="swatch-label"><span class="swatch" aria-hidden="true"></span><span>Total US Stock Market Index (VTI)</span></span>
                </th>
                <td data-label="Category"><span class="badge">US Equity</span></td>
                <td data-label="Balance" class="num" data-sort-value="142800">$142,800</td>
                <td data-label="Status"><span class="badge badge-quiet" data-tone="ok"><i class="badge-dot" aria-hidden="true"></i><span>On Target</span></span></td>
                <td data-label="Actions" class="actions-col">
                  <button type="button" class="btn btn-ghost btn-sm"><span>Edit</span></button>
                  <button type="button" class="btn-icon btn-icon-danger" aria-label="Delete row"><tb-icon name="close"></tb-icon></button>
                </td>
              </tr>
              <tr>
                <th scope="row">
                  <span class="swatch-label"><span class="swatch" style="--swatch-color: var(--warm);" aria-hidden="true"></span><span>International Developed Index (VXUS)</span></span>
                </th>
                <td data-label="Category"><span class="badge">Intl Equity</span></td>
                <td data-label="Balance" class="num" data-sort-value="54200">$54,200</td>
                <td data-label="Status"><span class="badge badge-quiet" data-tone="warm"><i class="badge-dot tb-dot-diamond" aria-hidden="true"></i><span>Drift +2.4%</span></span></td>
                <td data-label="Actions" class="actions-col">
                  <button type="button" class="btn btn-ghost btn-sm"><span>Edit</span></button>
                  <button type="button" class="btn-icon btn-icon-danger" aria-label="Delete row"><tb-icon name="close"></tb-icon></button>
                </td>
              </tr>
              <tr>
                <th scope="row">
                  <span class="swatch-label"><span class="swatch" style="--swatch-color: var(--tb-series-1);" aria-hidden="true"></span><span>Intermediate Treasury Index (VGIT)</span></span>
                </th>
                <td data-label="Category"><span class="badge">Bonds</span></td>
                <td data-label="Balance" class="num" data-sort-value="31500">$31,500</td>
                <td data-label="Status"><span class="badge badge-quiet" data-tone="ok"><i class="badge-dot" aria-hidden="true"></i><span>On Target</span></span></td>
                <td data-label="Actions" class="actions-col">
                  <button type="button" class="btn btn-ghost btn-sm"><span>Edit</span></button>
                  <button type="button" class="btn-icon btn-icon-danger" aria-label="Delete row"><tb-icon name="close"></tb-icon></button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <article class="card tb-skeleton" id="lab-skeleton-card" aria-busy="true">
        <h3>Quarterly Rebalance Plan</h3>
        <p>Three low-friction trades bring International Equity back inside its drift band without short-term realized gains.</p>
        <div class="lab-row">
          <span class="badge pill-ok">Tax-Aware</span>
          <button type="button" class="btn btn-primary btn-sm"><span>Review Trades</span></button>
        </div>
      </article>

      <div class="empty-state">
        <div class="empty-state-icon" aria-hidden="true"><tb-icon name="robot" size="lg"></tb-icon></div>
        <h3>No statements imported yet</h3>
        <p>Drop a brokerage CSV or PDF to map holdings, or let the AI Advisor draft a starter plan.</p>
        <div class="lab-row">
          <button type="button" class="btn btn-primary btn-sm"><span>Import Statement</span></button>
          <button type="button" class="btn btn-ai btn-sm"><tb-icon name="robot"></tb-icon><span>Draft Starter Plan</span></button>
        </div>
      </div>
    </section>

    <!-- CORE-1 / CORE-4: Micro-Viz, Compare Matrix, Copy Chips, Touch Hints & Print Sheet -->
    <section class="card" aria-labelledby="lab-core-primitives">
      <div class="lab-sec-head">
        <div class="lab-row"><span class="lab-sec-id">CORE 1–4</span><h2 id="lab-core-primitives">Micro-Viz, Compare Matrix, Copy Chips, Touch Hints &amp; Print Sheet</h2></div>
        <div class="lab-row">
          <button type="button" class="btn btn-secondary btn-sm" id="lab-toggle-compare-width"><span>Toggle Narrow Matrix</span></button>
          <button type="button" class="btn btn-secondary btn-sm" id="lab-print-sheet-btn"><span>Print Isolated Sheet</span></button>
        </div>
      </div>

      <div class="lab-swatches">
        <div class="lab-sw" style="color: var(--tb-series-1); background: var(--surface);"><span>Series 1</span><span class="tiny muted">--tb-series-1</span></div>
        <div class="lab-sw" style="color: var(--tb-series-2); background: var(--surface);"><span>Series 2</span><span class="tiny muted">--tb-series-2</span></div>
        <div class="lab-sw" style="color: var(--tb-series-3); background: var(--surface);"><span>Series 3</span><span class="tiny muted">--tb-series-3</span></div>
        <div class="lab-sw" style="color: var(--tb-series-4); background: var(--surface);"><span>Series 4</span><span class="tiny muted">--tb-series-4</span></div>
        <div class="lab-sw" style="color: var(--tb-series-5); background: var(--surface);"><span>Series 5</span><span class="tiny muted">--tb-series-5</span></div>
        <div class="lab-sw" style="color: var(--tb-series-6); background: var(--surface);"><span>Series 6</span><span class="tiny muted">--tb-series-6</span></div>
      </div>

      <div class="lab-row">
        <span class="tb-delta-pos">+0.7h sleep</span>
        <span class="tb-delta-neg">-140 bps</span>
        <span class="tb-delta-flat">0.0% flat</span>
        <button type="button" class="tb-copy-chip" data-copy="94-1234567" data-copy-label="EIN 94-1234567">
          <span>EIN 94-1234567</span>
        </button>
        <button type="button" class="tb-copy-chip" data-copy="BUY 12 VXUS @ $61.40" data-copy-label="trade ticket">
          <span>BUY 12 VXUS</span>
        </button>
        <span class="muted tiny">Undo <kbd class="tb-kbd-hint">Z</kbd> · Listen <kbd class="tb-kbd-hint">R</kbd></span>
      </div>

      <div style="display:flex;flex-direction:column;gap:0.35rem;">
        <div class="tb-stacked-bar" role="img" aria-label="Sample allocation breakdown: 42% Series 1, 28% Series 2, 18% Series 3">
          <span class="tb-stacked-seg" data-series="1" style="--seg: 42%;"></span>
          <span class="tb-stacked-seg" data-series="2" style="--seg: 28%;"></span>
          <span class="tb-stacked-seg" data-series="3" style="--seg: 18%;"></span>
        </div>
        <div class="tb-stacked-legend">
          <span class="swatch-label"><span class="swatch" style="--swatch-color: var(--tb-series-1);" aria-hidden="true"></span><span>US Equity 42%</span></span>
          <span class="swatch-label"><span class="swatch" style="--swatch-color: var(--tb-series-2);" aria-hidden="true"></span><span>Intl 28%</span></span>
          <span class="swatch-label"><span class="swatch" style="--swatch-color: var(--tb-series-3);" aria-hidden="true"></span><span>Bonds 18%</span></span>
        </div>
      </div>

      <div id="lab-compare-container">
        <div class="tb-compare-matrix" tabindex="0" role="region" aria-label="Sample option comparison">
          <table>
            <thead>
              <tr>
                <th scope="col">Criterion</th>
                <th scope="col">Option A</th>
                <th scope="col">Option B</th>
                <th scope="col">Option C</th>
              </tr>
            </thead>
            <tbody>
              <tr class="tb-compare-section"><td colspan="4">Core Metrics</td></tr>
              <tr>
                <th scope="row">Expense Ratio</th>
                <td class="num tb-compare-leader">0.03%</td>
                <td class="num">0.08%</td>
                <td class="num">0.15%</td>
              </tr>
              <tr>
                <th scope="row">Delta vs Target</th>
                <td><span class="tb-delta-pos">+1.2%</span></td>
                <td><span class="tb-delta-flat">0.0%</span></td>
                <td><span class="tb-delta-neg">-2.4%</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div id="lab-card-actions-demo" style="display:grid;gap:0.75rem;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));">
        <article class="tb-card">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:0.5rem;">
            <strong>Card Action Footer (.tb-card-actions)</strong>
            <span class="badge">Flush hairline</span>
          </div>
          <p class="muted tiny">Left-aligned primary actions (1–3 max) with a right-pinned overflow menu on desktop and equal-width 44px touch bars on mobile.</p>
          <div id="lab-card-actions-slot"></div>
        </article>
        <article class="tb-card">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:0.5rem;">
            <strong>Compact Row Overflow (createOverflowButton)</strong>
            <div id="lab-row-overflow-slot" style="display:inline-flex;align-items:center;gap:0.35rem;">
              <button type="button" class="btn btn-ai btn-sm"><tb-icon name="robot" size="sm"></tb-icon><span>Ask</span></button>
            </div>
          </div>
          <p class="muted tiny">Dense table rows and card headers keep 0–1 inline action beside a shared <code>⋯</code> menu trigger.</p>
        </article>
      </div>

      <article id="lab-print-demo" class="tb-print-sheet card-well">
        <div class="tb-print-header">
          <strong>Bifold Pocket Print Sheet Demo</strong>
          <span class="muted tiny num">CORE-1 · 2-Column Fold Gutter</span>
        </div>
        <div class="tb-print-cols-2 tb-print-cols-2-fold">
          <div class="tb-print-keep">
            <strong>Left Fold Panel</strong>
            <p class="muted tiny">Stays grouped on paper via <code>.tb-print-keep</code>.</p>
          </div>
          <div class="tb-print-keep">
            <strong>Right Fold Panel</strong>
            <p class="muted tiny">Separated by a crisp dashed fold crease on print and wide preview.</p>
            <p class="tb-print-only tiny">Visible exclusively in print output (.tb-print-only).</p>
          </div>
        </div>
      </article>
    </section>
  </main>

  <tb-toast-host id="lab-toast-host"></tb-toast-host>

  <dialog id="lab-autofill-dialog" class="tb-dialog" closedby="any" aria-labelledby="lab-autofill-title">
    <form id="lab-autofill-form" class="tb-dialog-shell" autocomplete="off">
      <div class="tb-dialog-head">
        <h2 id="lab-autofill-title" class="tb-dialog-title">Add Demo Entry</h2>
        <button type="button" class="btn-icon" aria-label="Close dialog" command="close" commandfor="lab-autofill-dialog">
          <tb-icon name="close"></tb-icon>
        </button>
      </div>
      <div class="tb-dialog-body">
        <div class="tb-segmented" role="group" aria-label="Entry mode">
          <button type="button" data-autofill-mode="autofill" data-ai aria-pressed="true">
            <tb-icon name="robot"></tb-icon><span>Autofill</span>
          </button>
          <button type="button" data-autofill-mode="manual" aria-pressed="false">
            <span>Manual</span>
          </button>
        </div>
        <p class="autofill-status" data-autofill-status="true" role="status" hidden></p>
        <div class="tb-modal-pane" data-pane="autofill">
          <label class="tb-field">
            <span>Paste text, URL, or screenshot</span>
            <textarea class="tb-textarea" rows="3" placeholder="Receipt, confirmation, or link…" data-autofill-text="true"
              autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"></textarea>
          </label>
          <div class="autofill-dropzone">
            <span>Drop an image or PDF</span>
            <button type="button" class="btn btn-secondary btn-sm" data-autofill-pick="true">
              <tb-icon name="upload" size="sm"></tb-icon><span>Choose File</span>
            </button>
            <input type="file" hidden data-autofill-file="true"
              accept="image/png,image/jpeg,image/webp,image/gif,image/heic,image/heif,application/pdf,.png,.jpg,.jpeg,.webp,.gif,.heic,.heif,.pdf">
          </div>
          <div data-autofill-chip-slot="true" hidden></div>
        </div>
        <div class="tb-modal-pane" data-pane="manual" hidden>
          <label class="tb-field">
            <span>Title</span>
            <input type="text" class="tb-input" name="title"
              autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
          </label>
          <label class="tb-field">
            <span>Category</span>
            <input type="text" class="tb-input" name="category"
              autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
          </label>
          <label class="tb-field">
            <span>Amount</span>
            <input type="text" class="tb-input num" name="amount"
              autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
          </label>
          <label class="tb-field">
            <span>Notes</span>
            <textarea class="tb-textarea" name="notes" rows="2"
              autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"></textarea>
          </label>
        </div>
      </div>
      <div class="tb-dialog-foot">
        <button type="button" class="btn btn-ghost" command="close" commandfor="lab-autofill-dialog"><span>Cancel</span></button>
        <button type="button" class="btn btn-primary btn-loadable" data-pane-action="autofill" data-autofill-submit="true">
          <span class="btn-content"><tb-icon name="robot"></tb-icon><span>Extract &amp; Fill</span></span>
          <progress class="tb-spinner tb-spinner-sm" aria-label="Extracting"></progress>
        </button>
        <button type="submit" class="btn btn-primary" data-pane-action="manual" hidden><span>Save Entry</span></button>
      </div>
    </form>
  </dialog>

  <script type="module">
    import {{
      attachAutofillPane,
      confirmDialog,
      createCardActions,
      createOverflowButton,
      initChatComposer,
      initPaneResizer,
      initShortcutsDialog,
      printSection,
      renderLiveActivity,
      renderMarkdown,
      renderProposalCard,
      renderTurnFooter,
      sanitizeStreamingProposals,
      showToast,
      showUndoToast,
      syncPendingProposalPlaceholder,
      wireCopyButtons,
      wireSortableTable,
    }} from "{ui_base}/ui.js";

    const ACCENTS = {accents_json};
    const ICONS = {icons_json};
    void ICONS;

    const stage = document.getElementById("lab-stage");
    const accentSelect = document.getElementById("lab-accent-select");
    const topbarBrand = document.getElementById("lab-topbar-brand");

    function applyAccent(key) {{
      const entry = ACCENTS.find((a) => a.key === key) || ACCENTS[0];
      if (!entry) return;
      const root = document.documentElement;
      root.style.setProperty("--accent-light", entry.light);
      root.style.setProperty("--accent-dark", entry.dark);
      root.style.setProperty("--accent-fg-light", entry.fg_light);
      root.style.setProperty("--accent-fg-dark", entry.fg_dark);
      if (topbarBrand) topbarBrand.textContent = entry.name;
      renderSuiteMenu(entry.key);
    }}

    // Scheme preview switcher (OS / Light / Dark)
    document.getElementById("lab-scheme-seg").addEventListener("click", (e) => {{
      const btn = e.target.closest("button[data-scheme]");
      if (!btn) return;
      for (const b of e.currentTarget.querySelectorAll("button")) {{
        b.setAttribute("aria-pressed", String(b === btn));
      }}
      stage.classList.remove("lab-preview-light", "lab-preview-dark");
      if (btn.dataset.scheme === "light") stage.classList.add("lab-preview-light");
      if (btn.dataset.scheme === "dark") stage.classList.add("lab-preview-dark");
    }});

    // Frame preview switcher (Desktop / Mobile 390px)
    document.getElementById("lab-frame-seg").addEventListener("click", (e) => {{
      const btn = e.target.closest("button[data-frame]");
      if (!btn) return;
      for (const b of e.currentTarget.querySelectorAll("button")) {{
        b.setAttribute("aria-pressed", String(b === btn));
      }}
      stage.classList.toggle("lab-frame-mobile", btn.dataset.frame === "mobile");
    }});

    accentSelect.addEventListener("change", () => applyAccent(accentSelect.value));

    // D2 Zero-width-jump loading button
    const loadBtn = document.getElementById("lab-load-btn");
    loadBtn.addEventListener("click", () => {{
      const next = loadBtn.dataset.loading !== "true";
      loadBtn.dataset.loading = String(next);
      loadBtn.setAttribute("aria-busy", String(next));
      if (next) {{
        window.setTimeout(() => {{
          loadBtn.dataset.loading = "false";
          loadBtn.setAttribute("aria-busy", "false");
        }}, 1600);
      }}
    }});

    // D4 Segmented demo
    document.getElementById("lab-demo-seg").addEventListener("click", (e) => {{
      const btn = e.target.closest("button");
      if (!btn) return;
      for (const b of e.currentTarget.querySelectorAll("button")) {{
        b.setAttribute("aria-pressed", String(b === btn));
      }}
    }});

    // D5 Tabs & Chips
    document.getElementById("lab-tabs").addEventListener("click", (e) => {{
      const tab = e.target.closest('[role="tab"]');
      if (!tab) return;
      for (const t of e.currentTarget.querySelectorAll('[role="tab"]')) {{
        t.setAttribute("aria-selected", String(t === tab));
      }}
    }});
    document.getElementById("lab-chips").addEventListener("click", (e) => {{
      const chip = e.target.closest(".tb-chip");
      if (!chip) return;
      chip.setAttribute("aria-pressed", String(chip.getAttribute("aria-pressed") !== "true"));
    }});

    // D6 Topbar toggle & Suite Switcher
    const topbarAdv = document.getElementById("lab-topbar-advisor");
    topbarAdv.addEventListener("click", () => {{
      const next = topbarAdv.getAttribute("aria-expanded") !== "true";
      topbarAdv.setAttribute("aria-expanded", String(next));
    }});

    const suiteMenu = document.getElementById("lab-suite-menu");
    const shortcuts = initShortcutsDialog({{
      shortcuts: [
        {{ description: "Toggle AI Advisor", keys: ["Ctrl/Cmd", "."] }},
        {{ description: "Open Keyboard Shortcuts", keys: ["?"] }},
        {{ description: "Close Dialog / Drawer", keys: ["Esc"] }},
      ],
    }});

    function renderSuiteMenu(currentKey) {{
      suiteMenu.setSuite(
        {{
          suite_apps: ACCENTS.map((a) => ({{
            key: a.key,
            name: a.name,
            url: `#${{a.key}}`,
            color_light: a.light,
            color_dark: a.dark,
            current: a.key === currentKey,
          }})),
          wake_origin: "https://wake.example.com",
          is_admin: true,
        }},
        {{ email: "alex@example.com", is_admin: true }},
      );
    }}
    suiteMenu.addEventListener("tb-shortcuts", () => shortcuts.open());
    suiteMenu.addEventListener("tb-logout", () => showToast("Sign Out triggered (lab preview).", {{ tone: "warm" }}));

    // D7 Autofill Dialog (<dialog class="tb-dialog"> + attachAutofillPane), Confirm & Shortcuts
    const afDialog = document.getElementById("lab-autofill-dialog");
    const afCtrl = attachAutofillPane(afDialog, {{
      endpoint: "/_toolbox/lab/mock-extract",
      onExtracted: (data, {{ dialog }}) => {{
        const fields = [];
        for (const [k, v] of Object.entries(data || {{}})) {{
          const input = dialog.querySelector(`[name="${{k}}"]`);
          if (input && v != null) {{
            input.value = String(v);
            fields.push(input);
          }}
        }}
        return fields;
      }},
    }});
    document.getElementById("lab-autofill-form").addEventListener("submit", (e) => {{
      e.preventDefault();
      afCtrl.close();
      showToast("Saved demo entry from Manual review.", {{ tone: "ok" }});
    }});
    document.getElementById("lab-open-autofill").addEventListener("click", () => afCtrl.open({{ mode: "autofill" }}));
    document.getElementById("lab-open-confirm").addEventListener("click", async () => {{
      const ok = await confirmDialog({{
        title: "Delete staged statement?",
        message: "This removes the staged holdings import from this session.",
        confirmLabel: "Delete",
        danger: true,
      }});
      showToast(ok ? "Confirmed destructive action." : "Cancelled cleanly.", {{ tone: ok ? "danger" : "accent" }});
    }});
    document.getElementById("lab-open-shortcuts").addEventListener("click", () => shortcuts.open());

    // D8-A Toasts
    document.getElementById("lab-toast-undo").addEventListener("click", () => {{
      showUndoToast('Deleted "Vanguard Roth IRA"', {{
        durationMs: 5000,
        onUndo: () => showToast("Restored item cleanly.", {{ tone: "ok" }}),
      }});
    }});
    document.getElementById("lab-toast-ok").addEventListener("click", () => showToast("Synced 14 holdings cleanly.", {{ tone: "ok" }}));
    document.getElementById("lab-toast-warn").addEventListener("click", () => showToast("Offline — queued locally for sync.", {{ tone: "warm" }}));
    document.getElementById("lab-toast-danger").addEventListener("click", () => showToast("Could not reach API endpoint.", {{ tone: "danger" }}));

    // D9 Resizer, Mock SSE Streaming & 5-State Proposal + 10s Undo
    initPaneResizer({{
      resizer: document.getElementById("lab-pane-resizer"),
      container: document.getElementById("lab-split-shell"),
      cssVar: "--lab-advisor-w",
      minPx: 260,
      minMainPx: 220,
      defaultWidth: 380,
    }});

    initChatComposer({{
      textarea: document.getElementById("lab-chat-input"),
      form: document.getElementById("lab-composer-form"),
      onSubmit: (val) => {{
        const clean = val.trim();
        if (!clean) return;
        document.getElementById("lab-chat-input").value = "";
        showToast(`Sent prompt (${{clean.length}} chars).`, {{ tone: "accent" }});
      }},
    }});

    const mdSlot = document.getElementById("lab-stream-md");
    const propSlot = document.getElementById("lab-proposals-slot");
    const liveSlot = document.getElementById("lab-live-activity");
    const footSlot = document.getElementById("lab-turn-footer");

    document.getElementById("lab-static-malformed").append(
      renderProposalCard({{
        state: "malformed",
        title: "Malformed AI proposal (demo)",
        malformedRaw: '{{"action": "update_target", "weight_pct": }}',
      }}),
    );

    function renderInitialProposalDemo() {{
      renderMarkdown(
        mdSlot,
        "Shifting **5%** from US Large Cap into International Equity brings your portfolio inside the **2% drift band**.",
      );
      propSlot.replaceChildren(
        renderProposalCard(
          {{
            id: "demo-p1",
            action: "update_target",
            title: "Raise International Equity 20% -> 25%",
            summary: "Matches IPS midpoint with zero short-term capital gains.",
          }},
          {{
            undoWindowMs: 10000,
            onApply: async () => new Promise((r) => window.setTimeout(r, 450)),
            onUndo: async () => showToast("Compensating Undo executed cleanly.", {{ tone: "ok" }}),
            onDismiss: async () => showToast("Proposal dismissed.", {{ tone: "accent" }}),
          }},
        ),
      );
      footSlot.replaceChildren(
        renderTurnFooter({{
          text: "Shifting 5% from US Large Cap into International Equity brings your portfolio inside the 2% drift band.",
          model: "gemini-4-neon-medium",
          onRetry: () => runMockSse(),
        }}),
      );
    }}

    let sseRunning = false;
    async function runMockSse() {{
      if (sseRunning) return;
      sseRunning = true;
      mdSlot.replaceChildren();
      propSlot.replaceChildren();
      footSlot.replaceChildren();
      const act = renderLiveActivity(liveSlot, {{ text: "Analyzing drift & drafting proposal...", active: true }});
      const chunks = [
        "Shifting **5%** from US Large Cap ",
        "into International Equity restores your **2% band**.\\n\\n",
        "```lab-",
        "proposal\\n",
        '{{"title": "Raise International Equity 20% -> 25%", ',
        '"action": "update_target", "summary": "Matches IPS midpoint."}}',
        "\\n```",
      ];
      let raw = "";
      for (const ch of chunks) {{
        await new Promise((r) => window.setTimeout(r, 240));
        raw += ch;
        const san = sanitizeStreamingProposals(raw, "lab-proposal", {{ isFinal: false }});
        renderMarkdown(mdSlot, san.text);
        syncPendingProposalPlaceholder(propSlot, san);
      }}
      await new Promise((r) => window.setTimeout(r, 200));
      const finalSan = sanitizeStreamingProposals(raw, "lab-proposal", {{ isFinal: true }});
      syncPendingProposalPlaceholder(propSlot, finalSan);
      act.stop();
      renderLiveActivity(liveSlot, {{ active: false }});
      renderInitialProposalDemo();
      sseRunning = false;
    }}

    document.getElementById("lab-run-sse").addEventListener("click", runMockSse);
    renderInitialProposalDemo();

    // D10 Narrow table, sortable headers & skeleton toggles
    const tableWrap = document.getElementById("lab-table-container");
    document.getElementById("lab-toggle-table-width").addEventListener("click", () => {{
      tableWrap.classList.toggle("lab-table-narrow");
    }});
    wireSortableTable(document.getElementById("lab-sortable-table"));
    const skCard = document.getElementById("lab-skeleton-card");
    document.getElementById("lab-toggle-skeleton").addEventListener("click", () => {{
      const busy = skCard.getAttribute("aria-busy") === "true";
      skCard.setAttribute("aria-busy", String(!busy));
    }});

    // Card Action Footer & Anchored Overflow Menu demo
    const cardActionsSlot = document.getElementById("lab-card-actions-slot");
    if (cardActionsSlot) {{
      cardActionsSlot.replaceWith(
        createCardActions({{
          ariaLabel: "Demo card actions",
          moreLabel: "More demo actions",
          primary: [
            {{ label: "Finish & Rate", variant: "primary", onClick: () => showToast("Primary action triggered.", {{ tone: "ok" }}) }},
            {{ label: "Pin", icon: "pin", onClick: () => showToast("Pinned item.", {{ tone: "accent" }}) }},
          ],
          overflow: [
            {{ label: "Edit", icon: "edit", onSelect: () => showToast("Edit selected.") }},
            {{ label: "Share", icon: "share", onSelect: () => showToast("Share selected.") }},
            {{ divider: true }},
            {{ label: "Delete", icon: "trash", tone: "danger", onSelect: () => showToast("Delete selected.", {{ tone: "danger" }}) }},
          ],
        }}),
      );
    }}
    const rowOverflowSlot = document.getElementById("lab-row-overflow-slot");
    if (rowOverflowSlot) {{
      rowOverflowSlot.append(
        createOverflowButton({{
          ariaLabel: "More row actions",
          items: [
            {{ label: "Edit item", icon: "edit", onSelect: () => showToast("Row edit selected.") }},
            {{ label: "Open external", icon: "external", href: "https://example.com", target: "_blank" }},
            {{ divider: true }},
            {{ label: "Remove", icon: "trash", tone: "danger", onSelect: () => showToast("Row removed.", {{ tone: "danger" }}) }},
          ],
        }}),
      );
    }}

    // CORE-1 / CORE-4 demos
    wireCopyButtons(stage);
    const compareWrap = document.getElementById("lab-compare-container");
    document.getElementById("lab-toggle-compare-width").addEventListener("click", () => {{
      compareWrap.classList.toggle("lab-table-narrow");
    }});
    document.getElementById("lab-print-sheet-btn").addEventListener("click", () => {{
      printSection("#lab-print-demo", {{ title: "Mechadomo UI Lab — Print Demo" }});
    }});

    applyAccent(accentSelect.value || "health");
  </script>
</body>
</html>
"""
