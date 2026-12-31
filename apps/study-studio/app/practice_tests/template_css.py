"""Standalone CSS stylesheet embedded in self-contained practice test artifacts."""

from __future__ import annotations

PRACTICE_TEST_CSS = r"""    :root {
      color-scheme: light dark;
      --bg-light: #f8f7f4;
      --bg-dark: #131518;
      --surface-light: #ffffff;
      --surface-dark: #1b1e23;
      --surface-2-light: #f0eee9;
      --surface-2-dark: #232830;
      --border-light: #dedad1;
      --border-dark: #303640;
      --text-light: #1a1c1e;
      --text-dark: #eceff4;
      --muted-light: #5c626b;
      --muted-dark: #9aa3b2;
      --accent-light: #1e4e79;
      --accent-dark: #6cb2eb;
      --accent-fg-light: #ffffff;
      --accent-fg-dark: #0c1926;
      --success-light: #1b6e3c;
      --success-dark: #5fd08c;
      --warning-light: #9e5210;
      --warning-dark: #f0a95e;
      --danger-light: #a62626;
      --danger-dark: #f08080;
      --scrollbar-thumb-light: #747b86;
      --scrollbar-thumb-dark: #7d8796;

      --bg: var(--bg-light);
      --surface: var(--surface-light);
      --surface-2: var(--surface-2-light);
      --border: var(--border-light);
      --text: var(--text-light);
      --muted: var(--muted-light);
      --accent: var(--accent-light);
      --accent-fg: var(--accent-fg-light);
      --success: var(--success-light);
      --warning: var(--warning-light);
      --danger: var(--danger-light);
      --scrollbar-thumb: var(--scrollbar-thumb-light);

      --radius: 12px;
      --radius-sm: 8px;
      --target-size: 24px;
      --font-sans: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
      --font-mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: var(--bg-dark);
        --surface: var(--surface-dark);
        --surface-2: var(--surface-2-dark);
        --border: var(--border-dark);
        --text: var(--text-dark);
        --muted: var(--muted-dark);
        --accent: var(--accent-dark);
        --accent-fg: var(--accent-fg-dark);
        --success: var(--success-dark);
        --warning: var(--warning-dark);
        --danger: var(--danger-dark);
        --scrollbar-thumb: var(--scrollbar-thumb-dark);
      }
    }
    @supports (color: light-dark(white, black)) {
      :root {
        --bg: light-dark(var(--bg-light), var(--bg-dark));
        --surface: light-dark(var(--surface-light), var(--surface-dark));
        --surface-2: light-dark(var(--surface-2-light), var(--surface-2-dark));
        --border: light-dark(var(--border-light), var(--border-dark));
        --text: light-dark(var(--text-light), var(--text-dark));
        --muted: light-dark(var(--muted-light), var(--muted-dark));
        --accent: light-dark(var(--accent-light), var(--accent-dark));
        --accent-fg: light-dark(var(--accent-fg-light), var(--accent-fg-dark));
        --success: light-dark(var(--success-light), var(--success-dark));
        --warning: light-dark(var(--warning-light), var(--warning-dark));
        --danger: light-dark(var(--danger-light), var(--danger-dark));
        --scrollbar-thumb: light-dark(var(--scrollbar-thumb-light), var(--scrollbar-thumb-dark));
      }
    }
    @media (pointer: coarse) {
      :root { --target-size: 44px; }
    }
    html {
      font-size: 100%;
      accent-color: var(--accent);
      scrollbar-color: var(--scrollbar-thumb) transparent;
      scroll-padding-bottom: calc(5.5rem + env(safe-area-inset-bottom, 0px));
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 1.15rem 1.25rem calc(3.5rem + env(safe-area-inset-bottom, 0px));
      background: var(--bg);
      color: var(--text);
      font-family: var(--font-sans);
      font-size: 0.9375rem;
      line-height: 1.55;
      overflow-wrap: break-word;
    }
    img { max-inline-size: 100%; block-size: auto; }
    :where(a, code) { overflow-wrap: anywhere; }
    .visually-hidden:where(:not(:focus-within, :active)) {
      position: absolute !important;
      clip-path: inset(50%) !important;
      overflow: hidden !important;
      width: 1px !important;
      height: 1px !important;
      margin: -1px !important;
      padding: 0 !important;
      border: 0 !important;
      white-space: nowrap !important;
    }
    .container {
      max-width: 780px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 1rem;
    }
    .test-form {
      display: flex;
      flex-direction: column;
      gap: 1rem;
    }
    .test-header {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1.05rem 1.2rem;
      display: flex;
      flex-direction: column;
      gap: 0.75rem;
    }
    .header-top {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 0.75rem 1rem;
      flex-wrap: wrap;
    }
    .title-wrap {
      display: flex;
      flex-direction: column;
      gap: 0.45rem;
      min-inline-size: 0;
      flex: 1 1 220px;
    }
    .test-title {
      margin: 0;
      font-size: 1.25rem;
      line-height: 1.3;
      text-wrap: balance;
    }
    .meta-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.5rem;
      font-size: 0.84rem;
      color: var(--muted);
    }
    .badge {
      display: inline-block;
      max-width: 100%;
      overflow: hidden;
      text-overflow: ellipsis;
      text-align: center;
      padding: 0.2rem 0.5rem;
      border-radius: 6px;
      font-size: 0.75rem;
      font-weight: 600;
      line-height: 1.2;
      min-height: auto;
      white-space: nowrap;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
    }
    .badge.accent {
      color: var(--accent);
      border-color: color-mix(in srgb, var(--accent) 32%, var(--border));
      background: color-mix(in srgb, var(--accent) 12%, var(--surface));
    }
    .badge.correct {
      color: var(--success);
      border-color: color-mix(in srgb, var(--success) 32%, var(--border));
      background: color-mix(in srgb, var(--success) 12%, var(--surface));
    }
    .badge.partial {
      color: var(--warning);
      border-color: color-mix(in srgb, var(--warning) 32%, var(--border));
      background: color-mix(in srgb, var(--warning) 12%, var(--surface));
    }
    .badge.incorrect {
      color: var(--danger);
      border-color: color-mix(in srgb, var(--danger) 32%, var(--border));
      background: color-mix(in srgb, var(--danger) 12%, var(--surface));
    }
    .instructions {
      margin: 0;
      color: var(--muted);
      font-size: 0.92rem;
      text-wrap: pretty;
    }
    .header-actions {
      display: flex;
      gap: 0.5rem;
      flex-wrap: wrap;
      flex-shrink: 0;
    }
    .num {
      font-variant-numeric: tabular-nums;
    }
    .exam-timer {
      display: inline-flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 0.35rem;
      padding: 0.2rem 0.45rem;
      border-radius: 6px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      font-size: 0.75rem;
    }
    .exam-timer.running {
      border-color: color-mix(in srgb, var(--accent) 32%, var(--border));
      background: color-mix(in srgb, var(--accent) 12%, var(--surface));
    }
    .exam-timer.low {
      border-color: color-mix(in srgb, var(--warning) 32%, var(--border));
      background: color-mix(in srgb, var(--warning) 12%, var(--surface));
    }
    .exam-timer.expired {
      border-color: color-mix(in srgb, var(--danger) 32%, var(--border));
      background: color-mix(in srgb, var(--danger) 12%, var(--surface));
    }
    .timer-readout {
      font-weight: 700;
      font-size: 0.82rem;
      line-height: 1.2;
      min-inline-size: 3.2rem;
      text-align: center;
      color: var(--text);
    }
    .exam-timer.expired .timer-readout {
      color: var(--danger);
    }
    .timer-ctrl-btn {
      display: inline-block;
      text-align: center;
      background: var(--surface);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 0.2rem 0.5rem;
      font-size: 0.75rem;
      font-weight: 600;
      line-height: 1.2;
      min-height: auto;
      min-block-size: auto;
      min-inline-size: auto;
      white-space: nowrap;
    }
    .timer-ctrl-btn:hover {
      border-color: var(--accent);
      color: var(--accent);
    }
    .q-nav {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 0.65rem 0.85rem;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.6rem;
      flex-wrap: wrap;
    }
    .q-nav-pills {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 0.35rem;
      min-inline-size: 0;
    }
    .q-nav-btn {
      display: inline-block;
      text-align: center;
      padding: 0.2rem 0.5rem;
      border-radius: 6px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--muted);
      font-size: 0.75rem;
      font-weight: 600;
      line-height: 1.2;
      min-height: auto;
      min-block-size: auto;
      min-inline-size: 2.2rem;
      white-space: nowrap;
    }
    .q-nav-btn:hover {
      border-color: var(--accent);
      color: var(--text);
    }
    .q-nav-btn.is-answered {
      color: var(--accent);
      border-color: color-mix(in srgb, var(--accent) 32%, var(--border));
      background: color-mix(in srgb, var(--accent) 12%, var(--surface));
    }
    .q-nav-btn.is-flagged {
      color: var(--warning);
      border-color: color-mix(in srgb, var(--warning) 32%, var(--border));
      background: color-mix(in srgb, var(--warning) 12%, var(--surface));
    }
    .q-nav-btn.correct {
      color: var(--success);
      border-color: color-mix(in srgb, var(--success) 32%, var(--border));
      background: color-mix(in srgb, var(--success) 12%, var(--surface));
    }
    .q-nav-btn.partial {
      color: var(--warning);
      border-color: color-mix(in srgb, var(--warning) 32%, var(--border));
      background: color-mix(in srgb, var(--warning) 12%, var(--surface));
    }
    .q-nav-btn.incorrect {
      color: var(--danger);
      border-color: color-mix(in srgb, var(--danger) 32%, var(--border));
      background: color-mix(in srgb, var(--danger) 12%, var(--surface));
    }
    .q-nav-btn.is-filtered-out {
      opacity: 0.45;
    }
    .q-nav-meta {
      display: inline-flex;
      align-items: center;
      gap: 0.45rem;
      flex-wrap: wrap;
      font-size: 0.8rem;
      color: var(--muted);
    }
    .filter-toggle-btn {
      display: inline-block;
      text-align: center;
      background: var(--surface-2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 0.2rem 0.5rem;
      font-size: 0.75rem;
      font-weight: 600;
      line-height: 1.2;
      min-height: auto;
      min-block-size: auto;
      white-space: nowrap;
    }
    .filter-toggle-btn:hover {
      border-color: var(--accent);
    }
    .filter-toggle-btn[aria-pressed="true"] {
      color: var(--accent-fg);
      background: var(--accent);
      border-color: var(--accent);
    }
    .q-head-right {
      display: inline-flex;
      align-items: center;
      gap: 0.4rem;
      flex-wrap: wrap;
    }
    .flag-btn {
      display: inline-block;
      text-align: center;
      background: var(--surface-2);
      color: var(--muted);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 0.2rem 0.5rem;
      font-size: 0.75rem;
      font-weight: 600;
      line-height: 1.2;
      min-height: auto;
      min-block-size: auto;
      white-space: nowrap;
    }
    .flag-btn:hover {
      border-color: var(--warning);
      color: var(--warning);
    }
    .flag-btn[aria-pressed="true"] {
      color: var(--warning);
      border-color: color-mix(in srgb, var(--warning) 32%, var(--border));
      background: color-mix(in srgb, var(--warning) 12%, var(--surface));
    }
    @supports (text-box: trim-both cap alphabetic) {
      .badge,
      .timer-ctrl-btn,
      .q-nav-btn,
      .filter-toggle-btn,
      .flag-btn {
        padding-block: 0.28rem;
        text-box: trim-both cap alphabetic;
      }
      .badge > span,
      .timer-readout,
      .timer-ctrl-btn > span,
      .q-nav-btn > span,
      .filter-toggle-btn > span,
      .flag-btn > span {
        text-box: trim-both cap alphabetic;
      }
    }
    @media (pointer: coarse) {
      .q-nav-btn,
      .filter-toggle-btn {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        min-block-size: 44px;
        min-inline-size: 44px;
      }
      .timer-ctrl-btn,
      .flag-btn {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        min-block-size: 36px;
        min-inline-size: 36px;
      }
    }
    .q-card.is-flagged {
      border-left: 4px solid var(--warning);
    }
    .q-card[hidden] {
      display: none !important;
    }
    button {
      font: inherit;
      cursor: pointer;
      border-radius: 8px;
      min-block-size: var(--target-size);
      min-inline-size: var(--target-size);
    }
    :where(button, summary, textarea, input, .table-wrapper):focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .primary-btn {
      background: var(--accent);
      color: var(--accent-fg);
      border: 1px solid transparent;
      padding: 0.48rem 0.95rem;
      font-weight: 600;
      font-size: 0.9rem;
    }
    .primary-btn:disabled {
      opacity: 0.55;
      cursor: not-allowed;
    }
    .ghost-btn {
      background: transparent;
      color: var(--text);
      border: 1px solid var(--border);
      padding: 0.42rem 0.8rem;
      font-size: 0.86rem;
    }
    .ghost-btn:hover { background: var(--surface-2); }
    .ghost-btn:disabled { opacity: 0.5; cursor: not-allowed; }
    .banner {
      background: var(--surface);
      border: 1px solid var(--border);
      border-left: 4px solid var(--accent);
      border-radius: 10px;
      padding: 0.9rem 1.05rem;
      display: flex;
      flex-direction: column;
      gap: 0.6rem;
    }
    .banner.warn { border-left-color: var(--warning); }
    .banner.graded { border-left-color: var(--success); }
    .score-hero {
      display: flex;
      align-items: baseline;
      gap: 0.75rem;
      flex-wrap: wrap;
    }
    .score-pct {
      font-size: 2rem;
      font-weight: 700;
      line-height: 1.1;
    }
    .score-pts {
      color: var(--muted);
      font-size: 0.96rem;
    }
    .pill-group {
      display: flex;
      flex-wrap: wrap;
      gap: 0.4rem;
      align-items: center;
      font-size: 0.82rem;
    }
    .pill-label {
      color: var(--muted);
      font-weight: 600;
      margin-inline-end: 0.2rem;
    }
    .q-card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1.05rem 1.2rem;
      display: flex;
      flex-direction: column;
      gap: 0.8rem;
    }
    .q-card.correct { border-left: 4px solid var(--success); }
    .q-card.partial { border-left: 4px solid var(--warning); }
    .q-card.incorrect { border-left: 4px solid var(--danger); }
    .q-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.4rem 0.6rem;
      flex-wrap: wrap;
    }
    .q-meta {
      display: flex;
      align-items: center;
      gap: 0.4rem;
      flex-wrap: wrap;
      min-inline-size: 0;
    }
    .q-tags-row {
      display: flex;
      align-items: center;
      gap: 0.35rem;
      flex-wrap: wrap;
      margin-top: -0.35rem;
    }
    .q-num {
      margin: 0;
      font-weight: 700;
      font-size: 0.96rem;
    }
    .q-prompt p { margin: 0.45rem 0; text-wrap: pretty; }
    .q-prompt p:first-child { margin-top: 0; }
    .q-prompt p:last-child { margin-bottom: 0; }
    .q-prompt ul, .q-prompt ol { margin: 0.45rem 0; padding-inline-start: 1.4rem; }
    .q-prompt li { margin-block: 0.25rem; text-wrap: pretty; }
    .choices-fieldset {
      border: none;
      margin: 0;
      padding: 0;
    }
    .choices {
      display: flex;
      flex-direction: column;
      gap: 0.45rem;
    }
    .choice-option {
      display: flex;
      align-items: flex-start;
      gap: 0.65rem;
      padding: 0.65rem 0.8rem;
      min-block-size: var(--target-size);
      border: 1px solid var(--border);
      border-radius: 9px;
      background: var(--bg);
      cursor: pointer;
    }
    .choice-option:hover:not(.readonly) {
      border-color: var(--accent);
    }
    .choice-option.selected,
    .choice-option:not(.readonly):has(input:checked) {
      border-color: var(--accent);
      background: color-mix(in srgb, var(--accent) 10%, var(--bg));
    }
    .choice-option.is-key {
      border-color: var(--success);
      background: color-mix(in srgb, var(--success) 10%, var(--bg));
    }
    .choice-option.is-wrong {
      border-color: var(--danger);
      background: color-mix(in srgb, var(--danger) 10%, var(--bg));
    }
    .choice-option input[type="radio"] {
      margin-top: 0.22rem;
      accent-color: var(--accent);
      flex-shrink: 0;
    }
    .choice-id {
      font-weight: 700;
      min-inline-size: 1.35rem;
      color: var(--muted);
    }
    .growable-textarea {
      width: 100%;
    }
    .answer-textarea {
      display: block;
      width: 100%;
      font-family: inherit;
      font-size: max(1rem, 1em);
      line-height: 1.5;
      color: var(--text);
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 9px;
      padding: 0.65rem 0.8rem;
      field-sizing: content;
      height: auto;
      resize: vertical;
      min-block-size: 5lh;
      max-block-size: 24lh;
    }
    .answer-textarea.short {
      min-block-size: 2.8lh;
      max-block-size: 12lh;
    }
    @supports not (field-sizing: content) {
      .growable-textarea {
        display: grid;
      }
      .growable-textarea::after,
      .growable-textarea > .answer-textarea {
        grid-area: 1 / 1 / 2 / 2;
        font-family: inherit;
        font-size: max(1rem, 1em);
        line-height: 1.5;
        padding: 0.65rem 0.8rem;
        border: 1px solid var(--border);
        border-radius: 9px;
        min-block-size: 5lh;
        max-block-size: 24lh;
      }
      .growable-textarea.short::after,
      .growable-textarea.short > .answer-textarea {
        min-block-size: 2.8lh;
        max-block-size: 12lh;
      }
      .growable-textarea::after {
        content: attr(data-replicated-value) " ";
        white-space: pre-wrap;
        word-break: break-word;
        visibility: hidden;
      }
      .growable-textarea > .answer-textarea {
        overflow: auto;
      }
    }
    .photo-row {
      display: flex;
      flex-direction: column;
      gap: 0.5rem;
    }
    .photo-controls {
      display: flex;
      align-items: center;
      gap: 0.5rem;
      flex-wrap: wrap;
    }
    .photo-hint {
      font-size: 0.8rem;
      color: var(--muted);
    }
    .photo-grid {
      display: flex;
      flex-wrap: wrap;
      gap: 0.6rem;
    }
    .photo-thumb {
      position: relative;
      border: 1px solid var(--border);
      border-radius: 8px;
      overflow: hidden;
      background: var(--surface-2);
      width: 116px;
      display: flex;
      flex-direction: column;
    }
    .photo-thumb img {
      width: 116px;
      height: 88px;
      object-fit: cover;
      display: block;
    }
    .photo-zoom-btn {
      display: block;
      padding: 0;
      margin: 0;
      border: 0;
      border-radius: 0;
      background: transparent;
      min-block-size: 0;
      min-inline-size: 0;
      width: 116px;
      height: 88px;
      overflow: hidden;
      cursor: zoom-in;
    }
    .photo-zoom-btn:hover img {
      opacity: 0.9;
    }
    .photo-caption {
      font-size: 0.72rem;
      color: var(--muted);
      padding: 0.2rem 0.35rem;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .photo-rm {
      position: absolute;
      top: 4px;
      right: 4px;
      min-block-size: 24px;
      min-inline-size: 24px;
      width: 24px;
      height: 24px;
      border-radius: 50%;
      border: none;
      background: rgb(0 0 0 / 0.75);
      color: #ffffff;
      font-size: 0.74rem;
      display: grid;
      place-items: center;
      padding: 0;
    }
    .readonly-answer {
      padding: 0.65rem 0.8rem;
      border-radius: 8px;
      background: var(--surface-2);
      border: 1px solid var(--border);
      white-space: pre-wrap;
      font-size: 0.93rem;
    }
    .readonly-answer.empty {
      color: var(--muted);
      font-style: italic;
    }
    .feedback-box {
      padding: 0.7rem 0.85rem;
      border-radius: 9px;
      background: var(--surface-2);
      border: 1px solid var(--border);
      font-size: 0.93rem;
    }
    .feedback-box h3 {
      margin: 0 0 0.35rem;
      font-size: 0.8rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--muted);
    }
    .solution-details {
      border: 1px solid var(--border);
      border-radius: 9px;
      padding: 0.5rem 0.75rem;
      background: var(--bg);
    }
    .solution-details summary {
      cursor: pointer;
      font-weight: 600;
      font-size: 0.88rem;
      color: var(--accent);
      padding-block: 0.15rem;
    }
    .solution-body {
      margin-top: 0.55rem;
      font-size: 0.92rem;
    }
    .q-footer {
      display: flex;
      justify-content: flex-end;
      gap: 0.5rem;
      flex-wrap: wrap;
    }
    .submit-bar {
      position: sticky;
      bottom: max(0.75rem, env(safe-area-inset-bottom, 0px));
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 0.75rem 1rem;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
      flex-wrap: wrap;
      box-shadow: 0 8px 24px rgb(0 0 0 / 0.18);
    }
    .progress-text {
      font-size: 0.88rem;
      color: var(--muted);
    }
    .error-msg {
      color: var(--danger);
      font-size: 0.86rem;
      margin: 0.2rem 0 0;
    }
    .error-msg:empty { display: none; }
    .table-wrapper {
      overflow-x: auto;
      max-inline-size: 100%;
      margin: 0.65rem 0;
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--bg);
    }
    .table-wrapper table {
      width: 100%;
      border-collapse: separate;
      border-spacing: 0;
      font-size: 0.9rem;
    }
    .table-wrapper thead {
      position: sticky;
      inset-block-start: 0;
      z-index: 1;
    }
    .table-wrapper th,
    .table-wrapper td {
      padding: 0.48rem 0.7rem;
      text-align: left;
      border-bottom: 1px solid var(--border);
      border-right: 1px solid var(--border);
    }
    .table-wrapper th:last-child,
    .table-wrapper td:last-child {
      border-right: none;
    }
    .table-wrapper tbody tr:last-child td {
      border-bottom: none;
    }
    .table-wrapper th {
      background: var(--surface-2);
      font-weight: 600;
      white-space: nowrap;
    }
    .math-block {
      margin: 0.65rem 0;
      overflow-x: auto;
      text-align: center;
    }
    pre {
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.65rem;
      overflow-x: auto;
      font-family: var(--font-mono);
      font-size: 0.84rem;
    }
    code {
      font-family: var(--font-mono);
      font-size: 0.88em;
      background: var(--surface-2);
      padding: 0.1rem 0.28rem;
      border-radius: 4px;
    }
    pre code { background: none; padding: 0; }
    dialog[open] {
      width: min(400px, calc(100vw - 2rem));
      border: 1px solid var(--border);
      border-radius: 14px;
      background: var(--surface);
      color: var(--text);
      padding: 1.25rem;
    }
    dialog:modal { overscroll-behavior: contain; }
    dialog::backdrop {
      background: rgb(0 0 0 / 0.5);
      overflow: hidden;
      overscroll-behavior: contain;
    }
    dialog h1 {
      margin: 0 0 0.5rem;
      font-size: 1.1rem;
      text-wrap: balance;
    }
    dialog p {
      margin: 0 0 1rem;
      color: var(--muted);
      font-size: 0.92rem;
    }
    .dialog-actions {
      display: flex;
      justify-content: flex-end;
      gap: 0.5rem;
    }
    #photo-lightbox[open] {
      width: min(92vw, 960px);
      max-width: min(92vw, 960px);
      padding: 0.9rem 1rem 1rem;
    }
    .lightbox-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
      margin-bottom: 0.65rem;
    }
    .lightbox-head h1 {
      margin: 0;
      font-size: 0.96rem;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      min-width: 0;
    }
    .lightbox-body {
      display: flex;
      justify-content: center;
      align-items: center;
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.5rem;
      overflow: auto;
    }
    .lightbox-body img {
      display: block;
      max-width: 100%;
      max-height: 75dvh;
      width: auto;
      height: auto;
      object-fit: contain;
    }
    @media screen {
      .tb-print-only {
        display: none !important;
      }
    }
    .tb-print-sheet {
      display: flex;
      flex-direction: column;
      gap: 1rem;
      min-inline-size: 0;
    }
    .q-stem {
      display: flex;
      flex-direction: column;
      gap: 0.7rem;
      min-inline-size: 0;
    }
    @media print {
      @page {
        margin: 0.55in;
      }
      :root {
        --bg: #ffffff;
        --surface: #ffffff;
        --surface-2: #f5f5f5;
        --border: #cccccc;
        --text: #16181a;
        --muted: #4b525c;
      }
      html,
      body {
        color-scheme: light;
        padding: 0;
        background: #ffffff;
        color: #16181a;
        font-size: 10.5pt;
        line-height: 1.48;
        height: auto;
        overflow: visible;
      }
      .container,
      .tb-print-sheet {
        max-width: none;
        gap: 0.75rem;
      }
      .tb-no-print,
      .header-actions,
      .exam-timer,
      .q-nav,
      .flag-btn,
      .hint-btn,
      .submit-bar,
      .photo-controls,
      .photo-rm,
      .q-footer,
      dialog {
        display: none !important;
      }
      .badge,
      .mc-print-bubble,
      .worksheet-work-area,
      .worksheet-ruled-line,
      .answer-key-answer {
        -webkit-print-color-adjust: exact;
        print-color-adjust: exact;
      }
      .tb-print-header {
        border: 0;
        border-radius: 0;
        border-bottom: 1.5px solid #16181a;
        padding: 0 0 0.55rem;
        break-after: avoid;
        page-break-after: avoid;
      }
      .tb-print-keep,
      .banner {
        break-inside: avoid;
        page-break-inside: avoid;
      }
      .test-header,
      .banner,
      .q-card {
        box-shadow: none;
      }
      .q-card {
        padding: 0.75rem 0.9rem;
        border-radius: 8px;
        gap: 0.55rem;
      }
      .answer-textarea {
        min-block-size: 3.5rem;
        border: 1px solid #999999;
      }
      .photo-thumb {
        width: auto;
        max-width: 240px;
      }
      .photo-zoom-btn,
      .photo-thumb img {
        width: auto;
        height: auto;
        max-height: 220px;
        object-fit: contain;
      }

      /* Blank Paper-Exam Worksheet Mode (default for ready tests, opt-in for graded tests) */
      body[data-print-mode="worksheet"] .status-badge,
      body[data-print-mode="worksheet-key"] .status-badge,
      body[data-test-status="ready"]:not([data-print-mode="graded"]) .status-badge,
      body[data-print-mode="worksheet"] .banner,
      body[data-print-mode="worksheet-key"] .banner,
      body[data-print-mode="worksheet"] .feedback-box,
      body[data-print-mode="worksheet-key"] .feedback-box,
      body[data-print-mode="worksheet"] .solution-details,
      body[data-print-mode="worksheet-key"] .solution-details,
      body[data-print-mode="worksheet"] .readonly-answer,
      body[data-print-mode="worksheet-key"] .readonly-answer,
      body[data-print-mode="worksheet"] .photo-row,
      body[data-print-mode="worksheet-key"] .photo-row,
      body[data-test-status="ready"]:not([data-print-mode="graded"]) .photo-row,
      body[data-print-mode="worksheet"] .photo-grid,
      body[data-print-mode="worksheet-key"] .photo-grid,
      body[data-print-mode="worksheet"] .growable-textarea,
      body[data-print-mode="worksheet-key"] .growable-textarea,
      body[data-test-status="ready"]:not([data-print-mode="graded"]) .growable-textarea,
      body[data-print-mode="worksheet"] .graded-score-badge,
      body[data-print-mode="worksheet-key"] .graded-score-badge,
      body[data-print-mode="worksheet"] .choice-option input[type="radio"],
      body[data-print-mode="worksheet-key"] .choice-option input[type="radio"],
      body[data-test-status="ready"]:not([data-print-mode="graded"]) .choice-option input[type="radio"] {
        display: none !important;
      }

      body[data-print-mode="worksheet"] .q-card[hidden],
      body[data-print-mode="worksheet-key"] .q-card[hidden],
      body[data-test-status="ready"]:not([data-print-mode="graded"]) .q-card[hidden] {
        display: flex !important;
      }

      body[data-print-mode="worksheet"] .q-card,
      body[data-print-mode="worksheet-key"] .q-card,
      body[data-test-status="ready"]:not([data-print-mode="graded"]) .q-card {
        border: 1px solid #c8c8c8 !important;
        border-left: 1px solid #c8c8c8 !important;
        background: #ffffff !important;
      }

      body[data-print-mode="worksheet"] .choice-option,
      body[data-print-mode="worksheet"] .choice-option:not(.readonly):has(input:checked),
      body[data-print-mode="worksheet-key"] .choice-option,
      body[data-print-mode="worksheet-key"] .choice-option:not(.readonly):has(input:checked),
      body[data-test-status="ready"]:not([data-print-mode="graded"]) .choice-option,
      body[data-test-status="ready"]:not([data-print-mode="graded"]) .choice-option:not(.readonly):has(input:checked) {
        border: 1px solid #d4d4d4 !important;
        border-color: #d4d4d4 !important;
        background: #ffffff !important;
        padding: 0.36rem 0.6rem;
        gap: 0.55rem;
      }

      .worksheet-header-fields {
        display: none;
      }

      body[data-print-mode="worksheet"] .worksheet-header-fields,
      body[data-print-mode="worksheet-key"] .worksheet-header-fields,
      body[data-test-status="ready"]:not([data-print-mode="graded"]) .worksheet-header-fields {
        display: grid !important;
        grid-template-columns: 2fr 1.1fr 1.05fr;
        gap: 0.35rem 0.9rem;
        padding-top: 0.35rem;
        font-size: 9.5pt;
        color: #16181a;
      }

      .worksheet-field {
        display: flex;
        align-items: baseline;
        gap: 0.35rem;
        white-space: nowrap;
      }

      .worksheet-field-line {
        flex: 1 1 auto;
        border-bottom: 1px solid #4b525c;
        min-block-size: 0.95em;
      }

      .worksheet-pts-badge,
      .mc-print-bubble,
      .worksheet-work-area {
        display: none;
      }

      body[data-print-mode="worksheet"] .worksheet-pts-badge,
      body[data-print-mode="worksheet-key"] .worksheet-pts-badge,
      body[data-test-status="ready"]:not([data-print-mode="graded"]) .worksheet-pts-badge {
        display: inline-block !important;
      }

      body[data-print-mode="worksheet"] .mc-print-bubble,
      body[data-print-mode="worksheet-key"] .mc-print-bubble,
      body[data-test-status="ready"]:not([data-print-mode="graded"]) .mc-print-bubble {
        display: inline-block !important;
        width: 13px;
        height: 13px;
        margin-top: 0.2rem;
        border: 1.4px solid #333333;
        border-radius: 50%;
        background: #ffffff;
        flex-shrink: 0;
      }

      body[data-print-mode="worksheet"] .worksheet-work-area,
      body[data-print-mode="worksheet-key"] .worksheet-work-area,
      body[data-test-status="ready"]:not([data-print-mode="graded"]) .worksheet-work-area {
        display: flex !important;
        flex-direction: column;
        break-inside: avoid;
        page-break-inside: avoid;
      }

      .worksheet-work-area.short-answer {
        gap: 0.36in;
        padding: 0.24in 0.1rem 0.08in;
      }

      .worksheet-ruled-line {
        border-bottom: 1px solid #9aa0a6;
        block-size: 1px;
        inline-size: 100%;
      }

      .worksheet-work-area.free-response {
        min-block-size: 2.35in;
        border: 1px solid #9aa0a6;
        border-radius: 6px;
        padding: 0.38rem 0.55rem;
        background: #ffffff;
      }

      .worksheet-work-area.free-response.is-large {
        min-block-size: 3.05in;
      }

      .worksheet-work-label {
        font-size: 8pt;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        color: #6b7280;
      }

      /* Detachable Separate Answer Key (page-broken after worksheet) */
      .answer-key-sheet {
        display: none !important;
      }

      body[data-print-mode="worksheet-key"] .answer-key-sheet {
        display: flex !important;
        flex-direction: column;
        gap: 0.65rem;
        break-before: page;
        page-break-before: always;
      }

      .answer-key-header {
        display: flex;
        flex-direction: column;
        gap: 0.25rem;
      }

      .answer-key-title {
        margin: 0;
        font-size: 1.2rem;
        line-height: 1.25;
      }

      .answer-key-sub {
        font-size: 9pt;
        color: #4b525c;
      }

      .answer-key-list {
        display: flex;
        flex-direction: column;
        gap: 0.55rem;
      }

      .answer-key-item {
        border: 1px solid #c8c8c8;
        border-radius: 8px;
        padding: 0.6rem 0.8rem;
        background: #ffffff;
        display: flex;
        flex-direction: column;
        gap: 0.35rem;
      }

      .answer-key-item-head {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 0.45rem;
        flex-wrap: wrap;
        font-size: 9.5pt;
      }

      .answer-key-answer {
        padding: 0.32rem 0.5rem;
        border-radius: 6px;
        border: 1px solid #c8c8c8;
        background: #f5f5f5;
        font-size: 9.5pt;
      }

      .answer-key-solution {
        font-size: 9.5pt;
      }

      .answer-key-solution p {
        margin: 0.25rem 0;
      }

      .answer-key-solution p:first-child {
        margin-top: 0;
      }

      .answer-key-solution p:last-child {
        margin-bottom: 0;
      }
    }"""
