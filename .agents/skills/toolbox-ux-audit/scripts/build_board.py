"""Stage 4: Build a standalone interactive HTML UX Review Board with Markdown spec export."""

from __future__ import annotations

import html
import json
import shutil
from pathlib import Path
from typing import Any

BOARD_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <title>__BOARD_TITLE__</title>
  <style>
    :root {
      color-scheme: light dark;
      --bg: light-dark(#f8f7f4, #131518);
      --surface: light-dark(#ffffff, #1b1e23);
      --surface-2: light-dark(#f0eee9, #232830);
      --border: light-dark(#dedad1, #303640);
      --text: light-dark(#1a1c1e, #eceff4);
      --muted: light-dark(#5c626b, #9aa3b2);
      --accent: light-dark(#11645c, #5cd3c5);
      --accent-fg: light-dark(#ffffff, #07201e);
      --ok: light-dark(#1b6e3c, #5fd08c);
      --warm: light-dark(#9e5210, #f0a95e);
      --danger: light-dark(#a62626, #f08080);
      --shadow-overlay: light-dark(0 12px 32px rgba(20, 22, 26, 0.14), 0 14px 36px rgba(0, 0, 0, 0.48));
      --radius: 10px;
      --radius-sm: 6px;
      --font-sans: ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }

    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: var(--font-sans);
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
      overflow-wrap: break-word;
    }

    .topbar {
      position: sticky;
      top: 0;
      z-index: 30;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 12px 20px;
      background: color-mix(in oklab, var(--surface) 88%, transparent);
      backdrop-filter: blur(12px);
      border-bottom: 1px solid var(--border);
    }
    .topbar-title {
      display: flex;
      align-items: center;
      gap: 10px;
    }
    .topbar-title h1 {
      margin: 0;
      font-size: 1.05rem;
      font-weight: 650;
      letter-spacing: -0.01em;
    }
    .progress-pill {
      font-size: 0.8rem;
      font-variant-numeric: tabular-nums;
      padding: 3px 9px;
      border-radius: var(--radius-sm);
      background: var(--surface-2);
      border: 1px solid var(--border);
      color: var(--muted);
    }
    .topbar-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }

    button {
      font: inherit;
      cursor: pointer;
      border-radius: var(--radius-sm);
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      padding: 7px 12px;
      font-size: 0.875rem;
      font-weight: 550;
      min-block-size: 36px;
      transition: background 120ms ease, border-color 120ms ease, transform 80ms ease;
    }
    button:hover { background: var(--surface-2); }
    button:active { transform: scale(0.98); }
    .btn-primary {
      background: var(--accent);
      color: var(--accent-fg);
      border-color: transparent;
    }
    .btn-primary:hover {
      background: color-mix(in oklab, var(--accent) 88%, var(--text));
    }
    .btn-ghost {
      background: transparent;
      border-color: transparent;
      color: var(--muted);
    }
    .btn-ghost:hover { background: var(--surface-2); color: var(--text); }

    .container {
      max-width: 1380px;
      margin: 0 auto;
      padding: 20px;
      display: flex;
      flex-direction: column;
      gap: 18px;
    }

    .summary-strip {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 12px;
    }
    .summary-card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 14px 16px;
    }
    .summary-card h2 {
      margin: 0 0 6px;
      font-size: 0.95rem;
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .summary-card p {
      margin: 0;
      font-size: 0.875rem;
      color: var(--muted);
    }
    .swatch-dot {
      width: 10px;
      height: 10px;
      border-radius: 3px;
      display: inline-block;
      flex-shrink: 0;
    }

    .shared-callout {
      background: color-mix(in oklab, var(--accent) 7%, var(--surface));
      border: 1px solid color-mix(in oklab, var(--accent) 32%, var(--border));
      border-radius: var(--radius);
      padding: 14px 16px;
    }
    .shared-callout h2 {
      margin: 0 0 6px;
      font-size: 0.95rem;
      color: var(--accent);
    }
    .shared-callout ul {
      margin: 6px 0 0;
      padding-left: 18px;
      font-size: 0.875rem;
    }
    .shared-callout li + li { margin-top: 4px; }

    .filters-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      padding: 12px 14px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
    }
    .filter-group {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
      margin-right: 10px;
    }
    .filter-label {
      font-size: 0.78rem;
      font-weight: 600;
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.04em;
      margin-right: 2px;
    }
    .chip {
      padding: 4px 10px;
      min-block-size: 30px;
      font-size: 0.82rem;
      border-radius: var(--radius-sm);
      background: var(--surface-2);
      border: 1px solid var(--border);
      color: var(--text);
    }
    .chip[aria-pressed="true"] {
      background: color-mix(in oklab, var(--accent) 16%, var(--surface));
      border-color: var(--accent);
      color: var(--accent);
      font-weight: 650;
    }

    .finding-card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      overflow: hidden;
    }
    .finding-card[data-decision="approved"] {
      border-color: color-mix(in oklab, var(--ok) 55%, var(--border));
    }
    .finding-card[data-decision="skipped"] {
      opacity: 0.66;
    }

    .finding-head {
      padding: 14px 18px;
      border-bottom: 1px solid var(--border);
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: flex-start;
      gap: 10px;
    }
    .finding-head-left {
      display: flex;
      flex-direction: column;
      gap: 6px;
      min-width: 0;
      flex: 1 1 420px;
    }
    .badges-row {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
    }
    .badge {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 2px 8px;
      border-radius: var(--radius-sm);
      font-size: 0.76rem;
      font-weight: 600;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
    }
    .badge-p0 {
      background: color-mix(in oklab, var(--danger) 14%, var(--surface));
      border-color: color-mix(in oklab, var(--danger) 40%, var(--border));
      color: var(--danger);
    }
    .badge-p1 {
      background: color-mix(in oklab, var(--warm) 14%, var(--surface));
      border-color: color-mix(in oklab, var(--warm) 40%, var(--border));
      color: var(--warm);
    }
    .badge-p2 {
      background: var(--surface-2);
      color: var(--muted);
    }
    .badge-core {
      background: color-mix(in oklab, var(--accent) 14%, var(--surface));
      border-color: color-mix(in oklab, var(--accent) 38%, var(--border));
      color: var(--accent);
    }
    .badge-ok {
      background: color-mix(in oklab, var(--ok) 14%, var(--surface));
      border-color: color-mix(in oklab, var(--ok) 38%, var(--border));
      color: var(--ok);
    }
    .finding-title {
      margin: 0;
      font-size: 1.05rem;
      font-weight: 650;
      text-wrap: balance;
    }
    .files-row {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      font-family: var(--font-mono);
      font-size: 0.75rem;
      color: var(--muted);
    }

    .compare-grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
      gap: 0;
    }
    @media (max-width: 900px) {
      .compare-grid { grid-template-columns: 1fr; }
    }

    .compare-col {
      padding: 16px 18px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .compare-col + .compare-col {
      border-left: 1px solid var(--border);
    }
    @media (max-width: 900px) {
      .compare-col + .compare-col {
        border-left: none;
        border-top: 1px solid var(--border);
      }
    }

    .col-header {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .col-label {
      font-size: 0.8rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--muted);
    }

    .segmented {
      display: inline-flex;
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: var(--radius-sm);
      padding: 2px;
      gap: 2px;
    }
    .segmented button {
      border: none;
      background: transparent;
      min-block-size: 28px;
      padding: 4px 9px;
      font-size: 0.78rem;
      color: var(--muted);
    }
    .segmented button[aria-pressed="true"] {
      background: var(--surface);
      color: var(--text);
      font-weight: 650;
      box-shadow: 0 1px 2px rgba(0,0,0,0.08);
    }

    .img-stage {
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: var(--radius-sm);
      padding: 12px;
      display: flex;
      justify-content: center;
      align-items: flex-start;
      min-block-size: 320px;
      max-block-size: 560px;
      overflow: auto;
      cursor: zoom-in;
    }
    .img-stage img {
      max-inline-size: 100%;
      block-size: auto;
      border-radius: 6px;
      border: 1px solid var(--border);
      box-shadow: 0 4px 14px rgba(0,0,0,0.08);
    }
    .img-stage img.phone-frame {
      max-inline-size: 270px;
    }

    .desc-text {
      margin: 0;
      font-size: 0.9rem;
    }
    .evidence-box {
      font-family: var(--font-mono);
      font-size: 0.78rem;
      padding: 8px 10px;
      border-radius: var(--radius-sm);
      background: var(--surface-2);
      border: 1px solid var(--border);
      color: var(--muted);
    }
    .pros-cons {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
      font-size: 0.82rem;
    }
    @media (max-width: 560px) {
      .pros-cons { grid-template-columns: 1fr; }
    }
    .pros-cons ul {
      margin: 4px 0 0;
      padding-left: 16px;
    }
    .pros-cons strong {
      font-size: 0.75rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--muted);
    }

    details.code-disclosure {
      border: 1px solid var(--border);
      border-radius: var(--radius-sm);
      background: var(--surface-2);
      padding: 6px 10px;
      font-size: 0.8rem;
    }
    details.code-disclosure summary {
      cursor: pointer;
      font-weight: 600;
      color: var(--muted);
    }
    details.code-disclosure pre {
      margin: 8px 0 0;
      overflow: auto;
      max-block-size: 220px;
      font-family: var(--font-mono);
      font-size: 0.75rem;
      white-space: pre-wrap;
    }

    .decision-bar {
      padding: 14px 18px;
      border-top: 1px solid var(--border);
      background: color-mix(in oklab, var(--surface-2) 55%, var(--surface));
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .decision-choices {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }
    .choice-btn {
      font-size: 0.84rem;
      padding: 6px 12px;
      min-block-size: 36px;
    }
    .choice-btn[aria-pressed="true"] {
      background: color-mix(in oklab, var(--ok) 18%, var(--surface));
      border-color: var(--ok);
      color: var(--ok);
      font-weight: 650;
    }
    .choice-btn.skip-btn[aria-pressed="true"] {
      background: var(--surface-2);
      border-color: var(--muted);
      color: var(--muted);
    }
    .tweak-row {
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .tweak-row label {
      font-size: 0.78rem;
      font-weight: 600;
      color: var(--muted);
    }
    .tweak-row textarea {
      width: 100%;
      font: inherit;
      font-size: 0.9rem;
      padding: 8px 10px;
      border-radius: var(--radius-sm);
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      resize: vertical;
      min-block-size: 42px;
    }

    dialog.lightbox {
      max-width: min(96vw, 1320px);
      max-height: 92dvh;
      width: auto;
      padding: 0;
      border: 1px solid var(--border);
      border-radius: var(--radius);
      background: var(--surface);
      color: var(--text);
      box-shadow: var(--shadow-overlay);
    }
    dialog.lightbox::backdrop {
      background: rgba(0, 0, 0, 0.65);
      backdrop-filter: blur(3px);
    }
    .lightbox-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 10px 14px;
      border-bottom: 1px solid var(--border);
    }
    .lightbox-body {
      padding: 14px;
      overflow: auto;
      max-height: calc(92dvh - 58px);
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
      gap: 16px;
      align-items: start;
    }
    .lightbox-pane {
      display: flex;
      flex-direction: column;
      gap: 6px;
      align-items: center;
    }
    .lightbox-pane img {
      max-inline-size: 100%;
      block-size: auto;
      border-radius: 6px;
      border: 1px solid var(--border);
    }

    dialog.export-dialog {
      width: min(92vw, 860px);
      max-height: 88dvh;
      padding: 0;
      border: 1px solid var(--border);
      border-radius: var(--radius);
      background: var(--surface);
      color: var(--text);
      box-shadow: var(--shadow-overlay);
    }
    dialog.export-dialog::backdrop {
      background: rgba(0, 0, 0, 0.6);
    }
    .export-body {
      padding: 14px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .export-body textarea {
      width: 100%;
      min-block-size: 420px;
      font-family: var(--font-mono);
      font-size: 0.8rem;
      padding: 10px;
      border-radius: var(--radius-sm);
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
    }

    .toast {
      position: fixed;
      right: 18px;
      bottom: 18px;
      z-index: 60;
      padding: 10px 14px;
      border-radius: var(--radius-sm);
      background: var(--surface);
      border: 1px solid var(--ok);
      box-shadow: var(--shadow-overlay);
      font-size: 0.86rem;
      font-weight: 600;
      color: var(--ok);
    }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-title">
      <h1>__BOARD_TITLE__</h1>
      <span id="progress-pill" class="progress-pill">0 / 0 decided</span>
    </div>
    <div class="topbar-actions">
      <button type="button" id="approve-rec-btn">Approve All Recommended</button>
      <button type="button" id="reset-btn" class="btn-ghost">Reset Choices</button>
      <button type="button" id="preview-md-btn">Preview Spec</button>
      <button type="button" id="copy-md-btn" class="btn-primary">Copy Markdown Spec</button>
      <button type="button" id="download-md-btn">Download .md</button>
    </div>
  </header>

  <main class="container">
    <section id="app-summaries" class="summary-strip" aria-label="App summaries"></section>
    <section id="shared-callout" class="shared-callout" hidden></section>
    <section id="filters-bar" class="filters-bar" aria-label="Filter findings"></section>
    <section id="findings-list" style="display:flex;flex-direction:column;gap:18px;" aria-label="UX findings"></section>
  </main>

  <dialog id="lightbox-dialog" class="lightbox" closedby="any" aria-labelledby="lightbox-title">
    <div class="lightbox-head">
      <strong id="lightbox-title">Comparison</strong>
      <button type="button" id="lightbox-close-btn" aria-label="Close lightbox">Close</button>
    </div>
    <div id="lightbox-body" class="lightbox-body"></div>
  </dialog>

  <dialog id="export-dialog" class="export-dialog" closedby="any" aria-labelledby="export-title">
    <div class="lightbox-head">
      <strong id="export-title">Implementation Markdown Spec</strong>
      <div style="display:flex;gap:8px;">
        <button type="button" id="export-copy-btn" class="btn-primary">Copy All</button>
        <button type="button" id="export-close-btn">Close</button>
      </div>
    </div>
    <div class="export-body">
      <textarea id="export-textarea" readonly autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"></textarea>
    </div>
  </dialog>

  <div id="toast" class="toast" role="status" aria-live="polite" hidden></div>

  <script id="audit-data" type="application/json">__AUDIT_DATA_JSON__</script>
  <script>
    const DATA = JSON.parse(document.getElementById("audit-data").textContent);
    const STORAGE_KEY = "__STORAGE_KEY__";

    const loadState = () => {
      try { return JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}"); }
      catch { return {}; }
    };
    const saveState = () => {
      try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch {}
    };

    const state = loadState();
    const activePreviewOpt = {};
    const activeBeforeView = {};
    const filters = { app: "all", severity: "all", scope: "all", status: "all" };

    const toastEl = document.getElementById("toast");
    let toastTimer = null;
    const showToast = (msg) => {
      toastEl.textContent = msg;
      toastEl.hidden = false;
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => { toastEl.hidden = true; }, 2600);
    };

    // Light-dismiss fallback for browsers without closedby="any" (Safari)
    for (const dlg of document.querySelectorAll("dialog")) {
      if (!("closedBy" in HTMLDialogElement.prototype)) {
        dlg.addEventListener("click", (e) => {
          if (e.target !== dlg) return;
          const r = dlg.getBoundingClientRect();
          if (e.clientY < r.top || e.clientY > r.bottom || e.clientX < r.left || e.clientX > r.right) {
            dlg.close();
          }
        });
      }
    }

    const esc = (s) => String(s ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");

    const STRATEGY_LABELS = {
      "mobile-redesign": "Clean Mobile Layout",
      "summary-plus-desktop": "Mobile Summary + Desktop Editor",
      "desktop-only": "Desktop-Only Handoff",
      "polish": "Cross-Viewport Polish",
    };

    function getDecision(fid) {
      return state[fid] || { choice: null, notes: "" };
    }

    function updateProgress() {
      const total = DATA.findings.length;
      let decided = 0, approved = 0;
      for (const f of DATA.findings) {
        const d = getDecision(f.id);
        if (d.choice) {
          decided++;
          if (d.choice !== "skip") approved++;
        }
      }
      document.getElementById("progress-pill").textContent =
        `${decided} / ${total} reviewed · ${approved} approved`;
    }

    function renderSummaries() {
      const el = document.getElementById("app-summaries");
      el.innerHTML = DATA.apps.map(a => `
        <article class="summary-card">
          <h2>
            <span class="swatch-dot" style="background:${esc(a.accent_light)}"></span>
            ${esc(a.app_name)}
            <span class="badge">${a.finding_count} findings</span>
          </h2>
          <p>${esc(a.summary)}</p>
        </article>
      `).join("");

      const shared = DATA.shared_patterns || [];
      const callout = document.getElementById("shared-callout");
      if (shared.length) {
        callout.hidden = false;
        callout.innerHTML = `
          <h2>Cross-App Shared Patterns (toolbox-core Candidates)</h2>
          <p style="margin:0;font-size:0.86rem;color:var(--muted);">Patterns spotted across multiple Mechadomo apps that can be fixed once in <code>packages/toolbox-core</code>:</p>
          <ul>${shared.map(s => `<li><strong>${esc(s.title)}:</strong> ${esc(s.detail)}</li>`).join("")}</ul>
        `;
      }
    }

    function renderFilters() {
      const bar = document.getElementById("filters-bar");
      const apps = [{ key: "all", label: "All Apps" }, ...DATA.apps.map(a => ({ key: a.app, label: a.app_name }))];
      const sevs = ["all", "P0", "P1", "P2"];
      const scopes = [
        { key: "all", label: "All Scopes" },
        { key: "toolbox-core", label: "toolbox-core" },
        { key: "app", label: "App-Specific" },
      ];
      const statuses = [
        { key: "all", label: "All" },
        { key: "unreviewed", label: "Unreviewed" },
        { key: "approved", label: "Approved" },
        { key: "skipped", label: "Skipped" },
      ];

      bar.innerHTML = `
        <div class="filter-group">
          <span class="filter-label">App</span>
          ${apps.map(a => `<button type="button" class="chip" data-filter="app" data-val="${esc(a.key)}" aria-pressed="${filters.app === a.key}">${esc(a.label)}</button>`).join("")}
        </div>
        <div class="filter-group">
          <span class="filter-label">Severity</span>
          ${sevs.map(s => `<button type="button" class="chip" data-filter="severity" data-val="${s}" aria-pressed="${filters.severity === s}">${s === "all" ? "All" : s}</button>`).join("")}
        </div>
        <div class="filter-group">
          <span class="filter-label">Scope</span>
          ${scopes.map(s => `<button type="button" class="chip" data-filter="scope" data-val="${s.key}" aria-pressed="${filters.scope === s.key}">${esc(s.label)}</button>`).join("")}
        </div>
        <div class="filter-group">
          <span class="filter-label">Status</span>
          ${statuses.map(s => `<button type="button" class="chip" data-filter="status" data-val="${s.key}" aria-pressed="${filters.status === s.key}">${esc(s.label)}</button>`).join("")}
        </div>
      `;

      bar.querySelectorAll("button[data-filter]").forEach(btn => {
        btn.addEventListener("click", () => {
          filters[btn.dataset.filter] = btn.dataset.val;
          renderFilters();
          renderFindings();
        });
      });
    }

    function openLightbox(finding, opt) {
      const dlg = document.getElementById("lightbox-dialog");
      document.getElementById("lightbox-title").textContent = `${finding.id} — ${finding.title}`;
      const beforeSrc = activeBeforeView[finding.id] === "desktop" && finding.before_desktop_img
        ? finding.before_desktop_img
        : finding.before_img;
      document.getElementById("lightbox-body").innerHTML = `
        <div class="lightbox-pane">
          <span class="col-label">Current (${esc(finding.viewport)})</span>
          <img src="${esc(beforeSrc)}" alt="Current screenshot for ${esc(finding.title)}">
        </div>
        <div class="lightbox-pane">
          <span class="col-label">Proposed — ${esc(opt.label)}</span>
          <img src="${esc(opt.mockup_img)}" alt="Proposed render for ${esc(opt.label)}">
        </div>
      `;
      dlg.showModal();
    }

    function renderFindings() {
      const list = document.getElementById("findings-list");
      const visible = DATA.findings.filter(f => {
        if (filters.app !== "all" && f.app !== filters.app) return false;
        if (filters.severity !== "all" && f.severity !== filters.severity) return false;
        if (filters.scope !== "all" && f.scope !== filters.scope) return false;
        const d = getDecision(f.id);
        if (filters.status === "unreviewed" && d.choice) return false;
        if (filters.status === "approved" && (!d.choice || d.choice === "skip")) return false;
        if (filters.status === "skipped" && d.choice !== "skip") return false;
        return true;
      });

      if (!visible.length) {
        list.innerHTML = `<div class="summary-card"><p>No findings match the current filters.</p></div>`;
        return;
      }

      list.innerHTML = visible.map(f => {
        const d = getDecision(f.id);
        const selOptKey = activePreviewOpt[f.id] || (d.choice && d.choice !== "skip" && d.choice !== "desktop_only_custom" ? d.choice : (f.recommended_option || f.options[0].key));
        const opt = f.options.find(o => o.key === selOptKey) || f.options[0];
        const beforeMode = activeBeforeView[f.id] || "primary";
        const beforeImg = (beforeMode === "desktop" && f.before_desktop_img) ? f.before_desktop_img : f.before_img;
        const isPhoneBefore = (beforeMode !== "desktop") && (f.viewport !== "desktop");
        const isPhoneAfter = (opt.mockup_viewport || f.viewport) !== "desktop";
        const decAttr = !d.choice ? "unreviewed" : (d.choice === "skip" ? "skipped" : "approved");
        const sevCls = f.severity === "P0" ? "badge-p0" : (f.severity === "P1" ? "badge-p1" : "badge-p2");
        const mt = opt.mockup_telemetry || {};
        const mtOk = (mt.docOverflowX === 0);

        return `
          <article class="finding-card" data-fid="${esc(f.id)}" data-decision="${decAttr}">
            <div class="finding-head">
              <div class="finding-head-left">
                <div class="badges-row">
                  <span class="badge"><span class="swatch-dot" style="background:${esc(f.accent_light)}"></span>${esc(f.app_name)}</span>
                  <span class="badge ${sevCls}">${esc(f.severity)}</span>
                  <span class="badge">${esc(f.viewport)}</span>
                  ${f.scope === "toolbox-core" ? `<span class="badge badge-core">toolbox-core</span>` : ""}
                  <span class="badge" style="font-family:var(--font-mono)">${esc(f.id)}</span>
                </div>
                <h3 class="finding-title">${esc(f.title)}</h3>
                <div class="files-row">${(f.files_affected || []).map(fp => `<span>${esc(fp)}</span>`).join(" · ")}</div>
              </div>
            </div>

            <div class="compare-grid">
              <div class="compare-col">
                <div class="col-header">
                  <span class="col-label">Current Problem</span>
                  ${f.before_desktop_img ? `
                    <div class="segmented" role="group" aria-label="Before screenshot viewport">
                      <button type="button" data-before-toggle="${esc(f.id)}" data-mode="primary" aria-pressed="${beforeMode !== "desktop"}">Mobile</button>
                      <button type="button" data-before-toggle="${esc(f.id)}" data-mode="desktop" aria-pressed="${beforeMode === "desktop"}">Desktop</button>
                    </div>
                  ` : ""}
                </div>
                <div class="img-stage" data-zoom="${esc(f.id)}" title="Click to compare full size">
                  <img class="${isPhoneBefore ? "phone-frame" : ""}" src="${esc(beforeImg)}" alt="Current UI for ${esc(f.title)}" loading="lazy">
                </div>
                <p class="desc-text">${esc(f.problem)}</p>
                ${f.telemetry_evidence ? `<div class="evidence-box">${esc(f.telemetry_evidence)}</div>` : ""}
              </div>

              <div class="compare-col">
                <div class="col-header">
                  <span class="col-label">Proposed Solution</span>
                  <div class="segmented" role="group" aria-label="Solution options">
                    ${f.options.map(o => `
                      <button type="button" data-opt-tab="${esc(f.id)}" data-opt="${esc(o.key)}" aria-pressed="${o.key === opt.key}">
                        Option ${esc(o.key)}${o.key === f.recommended_option ? " ★" : ""}
                      </button>
                    `).join("")}
                  </div>
                </div>
                <div class="img-stage" data-zoom="${esc(f.id)}" title="Click to compare full size">
                  <img class="${isPhoneAfter ? "phone-frame" : ""}" src="${esc(opt.mockup_img)}" alt="Proposed mockup ${esc(opt.label)}" loading="lazy">
                </div>
                <div class="badges-row">
                  <span class="badge badge-core">${esc(STRATEGY_LABELS[opt.strategy] || opt.strategy)}</span>
                  <span class="badge ${mtOk ? "badge-ok" : "badge-p1"}">
                    Mockup check: ${mt.docOverflowX ?? 0}px overflow · ${mt.smallTouchTargetCount ?? 0} small targets
                  </span>
                </div>
                <p class="desc-text"><strong>${esc(opt.label)}:</strong> ${esc(opt.summary)}</p>
                <div class="pros-cons">
                  <div>
                    <strong>Pros</strong>
                    <ul>${(opt.pros || []).map(x => `<li>${esc(x)}</li>`).join("")}</ul>
                  </div>
                  <div>
                    <strong>Tradeoffs</strong>
                    <ul>${(opt.tradeoffs || []).map(x => `<li>${esc(x)}</li>`).join("")}</ul>
                  </div>
                </div>
                <details class="code-disclosure">
                  <summary>Implementation notes &amp; prototype HTML/CSS</summary>
                  <p style="margin:8px 0 4px;">${esc(opt.implementation_notes || "")}</p>
                  <pre>${esc((opt.mockup_css || "").trim() + "\n\n" + (opt.mockup_html || "").trim())}</pre>
                </details>
              </div>
            </div>

            <div class="decision-bar">
              <div class="decision-choices" role="group" aria-label="Decision for ${esc(f.title)}">
                ${f.options.map(o => `
                  <button type="button" class="choice-btn" data-decide="${esc(f.id)}" data-choice="${esc(o.key)}" aria-pressed="${d.choice === o.key}">
                    Choose Option ${esc(o.key)}${o.key === f.recommended_option ? " (Recommended)" : ""}
                  </button>
                `).join("")}
                ${!f.options.some(o => o.strategy === "desktop-only") ? `
                  <button type="button" class="choice-btn" data-decide="${esc(f.id)}" data-choice="desktop_only_custom" aria-pressed="${d.choice === "desktop_only_custom"}">
                    Make Desktop-Only Instead
                  </button>
                ` : ""}
                <button type="button" class="choice-btn skip-btn" data-decide="${esc(f.id)}" data-choice="skip" aria-pressed="${d.choice === "skip"}">
                  Skip
                </button>
              </div>
              <div class="tweak-row">
                <label for="notes-${esc(f.id)}">Your tweaks / instructions for the implementing agent (optional)</label>
                <textarea
                  id="notes-${esc(f.id)}"
                  data-notes="${esc(f.id)}"
                  rows="2"
                  placeholder="e.g. Go with Option A, but keep the date filter collapsed..."
                  autocomplete="off"
                  data-1p-ignore="true"
                  data-lpignore="true"
                  data-bwignore="true"
                  data-form-type="other"
                >${esc(d.notes || "")}</textarea>
              </div>
            </div>
          </article>
        `;
      }).join("");

      // Bind interactions
      list.querySelectorAll("button[data-opt-tab]").forEach(btn => {
        btn.addEventListener("click", () => {
          activePreviewOpt[btn.dataset.optTab] = btn.dataset.opt;
          renderFindings();
        });
      });
      list.querySelectorAll("button[data-before-toggle]").forEach(btn => {
        btn.addEventListener("click", () => {
          activeBeforeView[btn.dataset.beforeToggle] = btn.dataset.mode;
          renderFindings();
        });
      });
      list.querySelectorAll("[data-zoom]").forEach(el => {
        el.addEventListener("click", () => {
          const f = DATA.findings.find(x => x.id === el.dataset.zoom);
          const key = activePreviewOpt[f.id] || f.recommended_option || f.options[0].key;
          const opt = f.options.find(o => o.key === key) || f.options[0];
          openLightbox(f, opt);
        });
      });
      list.querySelectorAll("button[data-decide]").forEach(btn => {
        btn.addEventListener("click", () => {
          const fid = btn.dataset.decide;
          const choice = btn.dataset.choice;
          const cur = getDecision(fid);
          state[fid] = { ...cur, choice: cur.choice === choice ? null : choice };
          if (state[fid].choice && state[fid].choice !== "skip" && state[fid].choice !== "desktop_only_custom") {
            activePreviewOpt[fid] = state[fid].choice;
          }
          saveState();
          updateProgress();
          renderFindings();
        });
      });
      list.querySelectorAll("textarea[data-notes]").forEach(ta => {
        ta.addEventListener("input", () => {
          const fid = ta.dataset.notes;
          const cur = getDecision(fid);
          state[fid] = { ...cur, notes: ta.value };
          saveState();
        });
      });
    }

    function generateMarkdownSpec() {
      const approved = DATA.findings
        .map(f => ({ f, d: getDecision(f.id) }))
        .filter(({ d }) => d.choice && d.choice !== "skip");

      const lines = [];
      lines.push("# Mechadomo UI/UX Improvement Implementation Spec");
      lines.push("");
      lines.push(`Generated from Interactive Review Board · ${approved.length} approved finding(s).`);
      lines.push("Follow `.agents/skills/toolbox-ux/SKILL.md` and `.agents/rules/toolbox-rules.md`. Verify each changed app with `./setup.sh test --app <key> --json` and re-capture mobile (`390x844`) + desktop (`1440x900`) screenshots.");
      lines.push("");

      if (!approved.length) {
        lines.push("_No findings approved yet. Select an option on one or more cards first._");
        return lines.join("\n");
      }

      const coreItems = approved.filter(({ f }) => f.scope === "toolbox-core");
      const appItems = approved.filter(({ f }) => f.scope !== "toolbox-core");

      const formatItem = ({ f, d }) => {
        const out = [];
        const opt = f.options.find(o => o.key === d.choice);
        out.push(`### [${f.id}] ${f.title} (${f.severity} · ${f.viewport})`);
        out.push(`- **App:** ${f.app_name} (\`${f.app}\`)`);
        out.push(`- **Files:** ${(f.files_affected || []).map(x => `\`${x}\``).join(", ")}`);
        out.push(`- **Problem:** ${f.problem}`);
        if (f.telemetry_evidence) {
          out.push(`- **Observed Telemetry:** ${f.telemetry_evidence}`);
        }
        if (d.choice === "desktop_only_custom") {
          out.push(`- **Selected Direction:** **Make Desktop-Only on Mobile** — replace the cramped mobile view with a calm Editorial Jewel summary/handoff notice recommending desktop for full editing.`);
        } else if (opt) {
          out.push(`- **Selected Option:** **Option ${opt.key} — ${opt.label}** (${STRATEGY_LABELS[opt.strategy] || opt.strategy})`);
          out.push(`- **Plan:** ${opt.summary}`);
          if (opt.implementation_notes) {
            out.push(`- **Implementation Notes:** ${opt.implementation_notes}`);
          }
        }
        if (d.notes && d.notes.trim()) {
          out.push(`- **User Tweaks (Must Follow):** ${d.notes.trim()}`);
        }
        out.push(`- **Reference Screenshots:** Before: \`${f.before_screenshot}\`${opt ? ` · Target Mockup: \`${opt.mockup_screenshot}\`` : ""}`);
        out.push("");
        return out.join("\n");
      };

      if (coreItems.length) {
        lines.push("## Wave 1: Shared `packages/toolbox-core` Fixes (Land First)");
        lines.push("");
        for (const item of coreItems) lines.push(formatItem(item));
      }

      const byApp = new Map();
      for (const item of appItems) {
        const k = item.f.app;
        if (!byApp.has(k)) byApp.set(k, []);
        byApp.get(k).push(item);
      }

      if (byApp.size) {
        lines.push("## Wave 2: Per-App Implementation Tracks (Can Run in Parallel)");
        lines.push("");
        for (const [appKey, items] of byApp.entries()) {
          lines.push(`## App: ${items[0].f.app_name} (\`${appKey}\`)`);
          lines.push("");
          for (const item of items) lines.push(formatItem(item));
        }
      }

      return lines.join("\n");
    }

    document.getElementById("approve-rec-btn").addEventListener("click", () => {
      for (const f of DATA.findings) {
        const cur = getDecision(f.id);
        if (!cur.choice) {
          state[f.id] = { ...cur, choice: f.recommended_option || f.options[0].key };
        }
      }
      saveState();
      updateProgress();
      renderFindings();
      showToast("Approved recommended option for all unreviewed items");
    });

    document.getElementById("reset-btn").addEventListener("click", () => {
      for (const k of Object.keys(state)) delete state[k];
      saveState();
      updateProgress();
      renderFindings();
      showToast("Reset all choices");
    });

    const copyText = async (text) => {
      try {
        await navigator.clipboard.writeText(text);
        showToast("Copied Markdown spec to clipboard!");
      } catch {
        const ta = document.getElementById("export-textarea");
        ta.value = text;
        document.getElementById("export-dialog").showModal();
        ta.select();
        document.execCommand("copy");
        showToast("Opened export dialog & copied!");
      }
    };

    document.getElementById("copy-md-btn").addEventListener("click", () => {
      copyText(generateMarkdownSpec());
    });
    document.getElementById("preview-md-btn").addEventListener("click", () => {
      document.getElementById("export-textarea").value = generateMarkdownSpec();
      document.getElementById("export-dialog").showModal();
    });
    document.getElementById("export-copy-btn").addEventListener("click", () => {
      copyText(document.getElementById("export-textarea").value);
    });
    document.getElementById("download-md-btn").addEventListener("click", () => {
      const md = generateMarkdownSpec();
      const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "mechadomo-ux-implementation-spec.md";
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      showToast("Downloaded mechadomo-ux-implementation-spec.md");
    });

    document.getElementById("lightbox-close-btn").addEventListener("click", () => {
      document.getElementById("lightbox-dialog").close();
    });
    document.getElementById("export-close-btn").addEventListener("click", () => {
      document.getElementById("export-dialog").close();
    });

    renderSummaries();
    renderFilters();
    updateProgress();
    renderFindings();
  </script>
</body>
</html>
"""


def build_board(
    scratch_dir: Path,
    rendered_files: list[Path],
    shared_patterns: list[dict[str, Any]],
    *,
    board_subdir: str = "board",
    storage_key: str = "mechadomo-ux-audit-pilot-v1",
    board_title: str = "Mechadomo UX Audit Review Board",
) -> Path:
    board_dir = scratch_dir / board_subdir
    img_dir = board_dir / "images"
    img_dir.mkdir(parents=True, exist_ok=True)

    def copy_img(rel_path: str | None) -> str | None:
        if not rel_path:
            return None
        src = scratch_dir / rel_path
        if not src.exists():
            return None
        flat_name = rel_path.replace("/", "__")
        dst = img_dir / flat_name
        shutil.copy2(src, dst)
        return f"images/{flat_name}"

    apps_summary: list[dict[str, Any]] = []
    all_findings: list[dict[str, Any]] = []

    for rf in rendered_files:
        doc = json.loads(rf.read_text(encoding="utf-8"))
        findings = doc.get("findings", [])
        apps_summary.append({
            "app": doc["app"],
            "app_name": doc["app_name"],
            "accent_light": doc["accent_light"],
            "accent_dark": doc["accent_dark"],
            "summary": doc.get("summary", ""),
            "finding_count": len(findings),
        })
        for f in findings:
            entry = dict(f)
            entry["app"] = doc["app"]
            entry["app_name"] = doc["app_name"]
            entry["accent_light"] = doc["accent_light"]
            entry["accent_dark"] = doc["accent_dark"]
            entry["before_img"] = copy_img(f.get("before_screenshot"))
            entry["before_desktop_img"] = copy_img(f.get("before_desktop_screenshot"))
            opts = []
            for o in f.get("options", []):
                oc = dict(o)
                oc["mockup_img"] = copy_img(o.get("mockup_screenshot"))
                opts.append(oc)
            entry["options"] = opts
            all_findings.append(entry)

    payload = {
        "apps": apps_summary,
        "shared_patterns": shared_patterns,
        "findings": all_findings,
    }
    safe_json = json.dumps(payload, indent=2).replace("</script>", "<\\/script>")
    out_html = board_dir / "review-board.html"
    rendered_html = (
        BOARD_TEMPLATE.replace("__AUDIT_DATA_JSON__", safe_json)
        .replace("__STORAGE_KEY__", storage_key)
        .replace("__BOARD_TITLE__", html.escape(board_title))
    )
    out_html.write_text(rendered_html, encoding="utf-8")
    return out_html


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Build standalone interactive Mechadomo UX Audit Review Board.")
    parser.add_argument("--scratch-dir", type=Path, default=Path.cwd(), help="Audit scratch directory containing proposals_*.rendered.json")
    parser.add_argument("--apps", nargs="*", help="Subset of app keys to include (default: all rendered files)")
    parser.add_argument("--board-subdir", default="board")
    parser.add_argument("--storage-key", default="mechadomo-ux-audit-v1")
    parser.add_argument("--title", default="Mechadomo UX Audit Review Board")
    parser.add_argument("--shared-file", default="shared_patterns.json")
    ns = parser.parse_args()

    scratch = ns.scratch_dir.resolve()
    if ns.apps:
        rendered = [scratch / f"proposals_{k}.rendered.json" for k in ns.apps if (scratch / f"proposals_{k}.rendered.json").exists()]
    else:
        rendered = sorted(scratch.glob("proposals_*.rendered.json"))
    shared_path = scratch / ns.shared_file
    shared = json.loads(shared_path.read_text(encoding="utf-8")) if shared_path.exists() else []
    out = build_board(
        scratch,
        rendered,
        shared,
        board_subdir=ns.board_subdir,
        storage_key=ns.storage_key,
        board_title=ns.title,
    )
    print(f"Built {out} ({len(rendered)} apps)")
