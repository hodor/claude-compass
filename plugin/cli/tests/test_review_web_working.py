"""Tests for the band the review bar shows while Compass works.

What they pin (builds on `test_review_web_state.py` and
`test_review_web_next_version.py`).

    While the review's status is `working` (a send under way, or Compass's
    `--progress <id> working "<text>"`), the bar page opens with
    `<div class="review-band" role="status">` holding the words "Compass is
    working", the first element of `<body>` and ahead of `<header class="top">`.
    An idle review, a closed review and a review whose status is `done` carry
    no band. The band moves by a style rule of the bar (`animation` naming a
    defined `@keyframes`), does not take the pointer, and under
    `prefers-reduced-motion: reduce` stands still and stays shown with its
    words. The polling script removes the band when the polled bar no longer
    says working.

Adversarial themes: a band that stays after done, a band on an idle or closed
review, a band without the words, a band that takes the pointer, a band that
disappears under reduced motion, and a page that never drops the band while it
polls.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web import web_module  # noqa: E402
from tests.test_review_web_next_version import NODE_HARNESS, NextVersion  # noqa: E402

DOCS = [{"title": "Plan", "page": None, "verdict": None}]
BAND = re.compile(r'<div class="review-band"([^>]*)>(.*?)</div>', re.DOTALL)


def band_of(page):
    return BAND.search(re.sub(r"<script>.*?</script>", "", page, flags=re.DOTALL))


def block(css, head):
    """The text between the braces of the first block opened by `head`."""
    found = re.search(head, css)
    if not found:
        return None
    start = css.index("{", found.start())
    depth = 0
    for position in range(start, len(css)):
        if css[position] == "{":
            depth += 1
        elif css[position] == "}":
            depth -= 1
            if depth == 0:
                return css[start + 1:position]
    return None


class BandInTheBar(unittest.TestCase):
    def test_the_band_is_first_in_the_body_with_its_words_exactly_while_working(self):
        """Adversarial where: a working review shows no band, the band has no
        role or words, it sits below the header where it is not the top edge,
        or only one of the ways a review works (a send, a progress report with
        text, a progress report with none) draws it."""
        rows = [
            ("a send under way", {"working": True}),
            ("progress with text", {"activity": "Revising the plan"}),
            ("progress with no text", {"activity": ""}),
        ]
        for name, kwargs in rows:
            with self.subTest(name):
                page = web_module().bar_html("Approve?", DOCS, **kwargs)
                found = band_of(page)
                self.assertIsNotNone(found, "no review-band element")
                self.assertIn('role="status"', found.group(1))
                self.assertIn("Compass is working", found.group(2))
                self.assertEqual(len(BAND.findall(page)), 1, "more than one band")
                body = re.search(r"<body[^>]*>\s*(<[a-z]+[^>]*>)", page)
                self.assertIn("review-band", body.group(1), "the band is not the first element of the body")
                self.assertLess(page.index("review-band"), page.index('<header class="top">'))

    def test_no_band_on_an_idle_a_closed_or_a_done_review(self):
        """Adversarial where: the band is always in the markup and only
        hidden, so a screen reader still reads it; or a closed review whose
        last status was working keeps it."""
        rows = [
            ("idle", {}),
            ("closed", {"finished": True}),
            ("closed, no changes asked", {"finished": True, "activity": "Revising"}),
            ("working off, no activity", {"working": False, "activity": None}),
        ]
        for name, kwargs in rows:
            with self.subTest(name):
                page = web_module().bar_html("Approve?", DOCS, **kwargs)
                markup = re.sub(r"<script>.*?</script>", "", page, flags=re.DOTALL)
                self.assertNotIn("review-band", markup)

    def test_the_band_style_moves_it_and_stands_still_under_reduced_motion(self):
        """Adversarial where: the band has no animation or names a keyframe
        that does not exist, reduced motion leaves it moving, reduced motion
        removes it so the human cannot tell Compass works, or it takes the
        pointer from the tabs and buttons beneath it."""
        css = web_module().BAR_STYLE
        media = block(css, r"@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)")
        self.assertIsNotNone(media, "no prefers-reduced-motion block")
        outside = css.replace(media, "")
        rule = block(outside, r"\.review-band\s*\{")
        self.assertIsNotNone(rule, "no .review-band rule")
        named = re.search(r"animation\s*:\s*([A-Za-z_][\w-]*)", rule)
        self.assertIsNotNone(named, rule)
        self.assertRegex(css, r"@keyframes\s+" + re.escape(named.group(1)) + r"\b")
        self.assertRegex(rule, r"pointer-events\s*:\s*none")
        self.assertRegex(rule, r"position\s*:\s*(fixed|sticky|absolute)")
        still = block(media, r"\.review-band[^{]*\{")
        self.assertIsNotNone(still, "reduced motion does not mention .review-band")
        self.assertRegex(still, r"animation(-name)?\s*:\s*none")
        self.assertNotRegex(still, r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0\s*[;}]")


class BandFollowsTheReview(NextVersion):
    def test_the_band_follows_progress_working_and_done_on_an_open_review(self):
        """Adversarial where: the band shows from the page build and ignores
        the review's own status, or stays after `--progress ... done`."""
        self.start(self.doc)
        status, _, idle = self.bar()
        self.assertEqual(status, 200)
        self.assertIsNone(band_of(idle))
        self.write_notes(self.rid, [])
        self.assertEqual(self.review("--progress", self.rid, "working", "Revising the plan")[0], 0)
        _, _, working = self.bar()
        found = band_of(working)
        self.assertIsNotNone(found)
        self.assertIn("Compass is working", found.group(2))
        self.assertEqual(self.review("--progress", self.rid, "done", "Plan revised")[0], 0)
        _, _, settled = self.bar()
        self.assertIsNone(band_of(settled))


BAND_HARNESS_HEAD = NODE_HARNESS.replace(
    "const done = new El({ \"data-action\": \"done\" });",
    'const bandEl = new El({ role: "status" });\nbandEl.textContent = "Compass is working";\n'
    'bandEl.removed = 0;\nbandEl.remove = function () { this.removed += 1; };\n'
    'const done = new El({ "data-action": "done" });',
).replace(
    'sel === ".review-state" ? banner : null;',
    'sel === ".review-state" ? banner : sel === ".review-band" ? bandEl : null;',
).replace(
    "reloaded: location.reloaded }",
    "reloaded: location.reloaded, band: { removed: bandEl.removed, hidden: bandEl.hidden || bandEl.hasAttribute(\"hidden\") } }",
)


class BandWhilePolling(unittest.TestCase):
    def run_band(self, replies, rounds):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        self.assertIn("bandEl", BAND_HARNESS_HEAD)
        scenario = {"start": "working", "startText": "Compass is working: Reading", "replies": replies,
                    "rounds": rounds, "finished": False, "doneOff": True}
        with tempfile.TemporaryDirectory() as raw:
            script = Path(raw) / "bar.js"
            harness = Path(raw) / "band_harness.js"
            given = Path(raw) / "band_scenario.json"
            script.write_text(web_module().BAR_SCRIPT, encoding="utf-8")
            harness.write_text(BAND_HARNESS_HEAD, encoding="utf-8")
            given.write_text(json.dumps(scenario), encoding="utf-8")
            done = subprocess.run([node, str(harness), str(script), str(given)],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_the_polling_script_drops_the_band_when_the_bar_stops_saying_working(self):
        """Adversarial where: the page loaded working keeps its band after
        Compass finishes, because only the banner text is refreshed; or the
        band goes while the bar still says working."""
        working = web_module().bar_html("Approve?", DOCS, activity="Reading")
        idle = web_module().bar_html("Approve?", DOCS)
        still = self.run_band([working, working], 3)
        self.assertEqual(still["band"]["removed"], 0, "the band went while Compass still worked")
        self.assertFalse(still["band"]["hidden"])
        out = self.run_band([working, idle], 4)
        self.assertTrue(out["band"]["removed"] >= 1 or out["band"]["hidden"], out["band"])
