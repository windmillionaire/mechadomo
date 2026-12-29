"""HTML template assembly for isolated practice test artifacts."""

from __future__ import annotations

from app.practice_tests.template_css import PRACTICE_TEST_CSS
from app.practice_tests.template_script_core import PRACTICE_TEST_SCRIPT_CORE
from app.practice_tests.template_script_render import PRACTICE_TEST_SCRIPT_RENDER

_HTML_HEAD = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <meta name="theme-color" content="#f8f7f4" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#131518" media="(prefers-color-scheme: dark)">
  <title>__TITLE__</title>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.19.1/dist/katex.min.css" integrity="sha384-WwGtaC6ywCHxA5cstpj/3+xIZvTez8dq2IcBQaXRkenHZ7FVVq1ZROtURwfbtTlG" crossorigin="anonymous">
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.19.1/dist/katex.min.js" integrity="sha384-a1WQdjRj162i159OYq041X6I4K8NenkrI09LlPmiHg0YOb7CR+wJOraXwK9abpnE" crossorigin="anonymous"></script>
  <style>
"""

_HTML_MID = r"""
  </style>
</head>
<body>
  <script id="practice-test-state" type="application/json">__STATE_JSON__</script>
  <main id="root" class="container"></main>
  <dialog id="confirm-submit-dialog" closedby="any" aria-labelledby="confirm-submit-title">
    <h1 id="confirm-submit-title">Submit incomplete test?</h1>
    <p id="confirm-submit-msg"></p>
    <form method="dialog" autocomplete="off" class="dialog-actions">
      <button id="confirm-submit-cancel" type="submit" value="cancel" class="ghost-btn">Keep working</button>
      <button type="submit" value="submit" class="primary-btn">Submit anyway</button>
    </form>
  </dialog>
  <dialog id="photo-lightbox" closedby="any" aria-labelledby="photo-lightbox-title">
    <div class="lightbox-head">
      <h1 id="photo-lightbox-title">Photo preview</h1>
      <form method="dialog" autocomplete="off">
        <button id="photo-lightbox-close" type="submit" value="close" class="ghost-btn">Close</button>
      </form>
    </div>
    <div class="lightbox-body">
      <img id="photo-lightbox-img" alt="">
    </div>
  </dialog>
  <script>
"""

_HTML_TAIL = r"""
  </script>
</body>
</html>
"""

PRACTICE_TEST_HTML_TEMPLATE = (
    _HTML_HEAD
    + PRACTICE_TEST_CSS
    + _HTML_MID
    + PRACTICE_TEST_SCRIPT_CORE
    + "\n\n"
    + PRACTICE_TEST_SCRIPT_RENDER
    + _HTML_TAIL
)
