"""Tests for the review state line at the top of the review bar.

What they pin (builds on `test_review_web.py` and
`test_review_web_feedback.py`).

    The bar's first element in `<body>` is its one-row `<header class="top">`,
    whose first element is `<p class="review-state" role="status">` with
    `data-state` (shown as a dot while open, its words in `title`):
      - `open`: "Ready for you"
      - `working`: "Compass is working on your send."
      - `closed`: "Review finished: closed, read-only"
    A 410 answer to Approve or Needs changes turns the line to `closed` with
    the closed words, without a reload.
    Each state has its own colour rule in the bar style.

Adversarial themes: a closed review whose top still says open, a state line
placed below the tabs where it is missed, a 410 that leaves the top saying
open.
"""

import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web import WebProject, web_module  # noqa: E402
from tests.test_review_web_feedback import HARNESS  # noqa: E402

OPEN = "Ready for you"
WORKING = "Compass is working on your send."
CLOSED = "Review finished: closed, read-only"

DOCS = [{"title": "Plan", "page": None, "verdict": None}]


def state_line(page):
    found = re.search(r'<body[^>]*>\s*(?:<div class="review-band".*?</div>\s*)?<header class="top">\s*(<p class="review-state"[^>]*>(.*?)</p>)', page, re.DOTALL)
    return found


class ReviewState(WebProject):
    def test_an_open_review_says_open_first_in_the_body(self):
        found = state_line(web_module().bar_html("Approve?", DOCS))
        self.assertIsNotNone(found, "the state line is not the first element of the body")
        self.assertIn('data-state="open"', found.group(1))
        self.assertIn('role="status"', found.group(1))
        self.assertEqual(found.group(2), OPEN)

    def test_a_review_compass_is_answering_says_it_is_working(self):
        found = state_line(web_module().bar_html("Approve?", DOCS, working=True))
        self.assertIn('data-state="working"', found.group(1))
        self.assertEqual(found.group(2), WORKING)

    def test_a_closed_review_says_closed_at_the_top_and_never_open(self):
        page = web_module().bar_html("Approve?", DOCS, finished=True)
        found = state_line(page)
        self.assertIn('data-state="closed"', found.group(1))
        self.assertEqual(found.group(2), CLOSED)
        markup = re.sub(r"<script>.*?</script>", "", page, flags=re.DOTALL)
        self.assertNotIn(OPEN, markup)

    def test_every_state_has_its_own_style(self):
        style = web_module().BAR_STYLE
        for state in ("open", "working", "closed"):
            self.assertIn(f".review-state[data-state={state}]", style)

    def test_a_410_turns_the_top_line_to_closed_without_a_reload(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        harness = HARNESS.replace(
            'querySelector(sel) { return sel === "[data-action=done]" ? done',
            'querySelector(sel) { return sel === ".review-state" ? banner : sel === "[data-action=done]" ? done',
        ).replace(
            "const doneNote = new El({});",
            'const doneNote = new El({});\nconst banner = new El({ "data-state": "open" });\n'
            'banner.textContent = "' + OPEN + '";',
        ).replace(
            "console.log(JSON.stringify(log));",
            'log.push({ banner: { state: banner.getAttribute("data-state"), text: banner.textContent } });\n'
            "  console.log(JSON.stringify(log));",
        )
        self.assertIn("const banner", harness)
        script = self.base / "bar.js"
        path = self.base / "harness.js"
        script.write_text(web_module().BAR_SCRIPT, encoding="utf-8")
        path.write_text(harness, encoding="utf-8")
        scenario = {"panels": [{"id": 0}], "steps": [
            {"panel": 0, "click": "approve", "note": "", "reply": {"status": 410, "body": {"error": "closed"}}}]}
        done = subprocess.run([node, str(path), str(script), json.dumps(scenario)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        banner = json.loads(done.stdout)[-1]["banner"]
        self.assertEqual(banner, {"state": "closed", "text": CLOSED})
