# UX Audit Proposal Schema & Capture Template

## 1. Capture Script Template (`capture_<key>.py`)

Place per-app capture scripts inside your scratch directory (`$SCRATCH/capture_<key>.py`):

```python
from __future__ import annotations

import os
from pathlib import Path

from harness import CaptureSession, run_app_capture

OUT_DIR = Path(os.environ.get("UX_AUDIT_OUT_DIR") or Path(__file__).resolve().parent)


def switch_tab(s: CaptureSession, tab: str) -> str:
    p = s.page
    if s.vp_name.startswith("mobile"):
        loc = p.locator(f'.tb-mobile-bottom-nav button[data-tab="{tab}"]').first
    else:
        loc = p.locator(f'.desktop-tabs-wrap button[data-tab="{tab}"]').first
    if loc.count() == 0 or not loc.is_visible():
        loc = p.locator(f'button[data-tab="{tab}"]:visible').first
    note = s.click_safe(loc, f"tab:{tab}")
    s.settle(400)
    return note


def app_journey(s: CaptureSession, base_url: str) -> None:
    p = s.page
    s.snap("01_home", "Primary view", full_page=True)
    # Switch tabs, open detail views, trigger dialogs, open Advisor drawer, open Settings via #suite-menu
    ...


def app_dark(s: CaptureSession, base_url: str) -> None:
    s.snap("01_home_dark", "Dark Mode Mobile — Primary view")
    ...


if __name__ == "__main__":
    out = run_app_capture("<app_key>", OUT_DIR, app_journey, dark_fn=app_dark)
    print(f"Wrote {out}")
```

## 2. Proposals Schema (`proposals_<key>.json`)

```json
{
  "app": "<app_key>",
  "app_name": "<Display Name>",
  "accent_light": "#146350",
  "accent_dark": "#66d4b8",
  "summary": "2-sentence overall UX assessment across mobile and desktop.",
  "findings": [
    {
      "id": "<app_key>-01",
      "title": "Short descriptive title",
      "severity": "P0",
      "scope": "app",
      "viewport": "mobile",
      "view_slug": "01_home",
      "before_screenshot": "screenshots/<app_key>/mobile_01_home.png",
      "before_desktop_screenshot": "screenshots/<app_key>/desktop_01_home.png",
      "problem": "Clear 2-3 sentence diagnosis.",
      "telemetry_evidence": "Exact metrics from capture_<app_key>.json.",
      "files_affected": ["apps/<dir>/app/static/styles.css"],
      "recommended_option": "A",
      "options": [
        {
          "key": "A",
          "label": "Short option title",
          "strategy": "mobile-redesign",
          "summary": "2-3 sentences explaining the proposed design.",
          "pros": ["Clear benefit 1", "Clear benefit 2"],
          "tradeoffs": ["Honest tradeoff"],
          "implementation_notes": "Concrete CSS/HTML/JS notes referencing exact files and classes.",
          "mockup_viewport": "mobile",
          "mockup_color_scheme": "light",
          "mockup_full_page": false,
          "mockup_css": "@layer app { ... }",
          "mockup_html": "<div class=\"mockup-screen\">...</div>"
        },
        {
          "key": "B",
          "label": "Alternative option title",
          "strategy": "summary-plus-desktop",
          "summary": "...",
          "pros": ["..."],
          "tradeoffs": ["..."],
          "implementation_notes": "...",
          "mockup_viewport": "mobile",
          "mockup_color_scheme": "light",
          "mockup_full_page": false,
          "mockup_css": "@layer app { ... }",
          "mockup_html": "<div class=\"mockup-screen\">...</div>"
        }
      ]
    }
  ]
}
```

### Field Values
- `severity`: `"P0"` | `"P1"` | `"P2"`
- `scope`: `"app"` | `"toolbox-core"`
- `viewport`: `"mobile"` | `"desktop"` | `"both"`
- `strategy`: `"mobile-redesign"` | `"summary-plus-desktop"` | `"desktop-only"` | `"polish"`
- `mockup_viewport`: `"mobile"` (`390×844`) | `"desktop"` (`1440×900`)
- `mockup_color_scheme`: `"light"` | `"dark"`

## 3. Mockup Verification Checklist

`scripts/render_mockups.py` loads `/_toolbox/ui/{tokens,base,components,advisor}.css`, `/_toolbox/ui/icons.js`, `apps/<dir>/app/static/styles.css`, KaTeX, and the app's Editorial Jewel accent automatically. Every rendered mockup option must report:

- `docOverflowX == 0`
- `protrudingCount == 0`
- `smallTouchTargetCount == 0` (on `mobile` viewport: every interactive control `>= 40px` width & height, aiming for `44px`)
- `clippedCount == 0`
- Autofill suppression attributes (`autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"`) on any non-auth `<input>` or `<textarea>` inside `mockup_html`.
