"""Tests for how the review bar's band follows the status across page builds
and across the polling script's flips.

What they pin (builds on `test_review_web_working.py`).

    The band is in the markup exactly when the bar's state is `working` or
    `preparing`, with its style rule present once and only then. When the page
    loaded without a band, the polling script adds the band back, first in the
    body, together with one `<style>` holding the band's rule, its keyframes
    and its reduced-motion block; a later working status reuses that style and
    that band. A page that loaded with a band never adds a second one.

Adversarial themes: a state the markup shows differently from the polled
state, a band added twice by a status flipping quickly, a band added without
the style that moves it, a style added again on every resume, and a band that
takes the pointer when it is added by the script.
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
from tests.test_review_web_next_version import NODE_HARNESS  # noqa: E402

DOCS = [{"title": "Plan", "page": None, "verdict": None}]
WORKING = {"activity": "Reading"}
IDLE = {}
CLOSED = {"finished": True}
PREPARING = {"finished": True, "following": {"url": None}}
READY = {"finished": True, "following": {"url": "/r/new/abc123"}}

PRELUDE = r"""
const BODY = new El(scenario.finished ? { "data-finished": "" } : {});
BODY.kids = [];
BODY.insertBefore = function (node) {
  const at = this.kids.indexOf(node);
  if (at >= 0) this.kids.splice(at, 1);
  this.kids.unshift(node);
  return node;
};
Object.defineProperty(BODY, "firstChild", { get() { return this.kids[0] || null; } });
const HEAD = new El({});
El.prototype.remove = function () {
  const at = BODY.kids.indexOf(this);
  if (at >= 0) BODY.kids.splice(at, 1);
};
if (scenario.bandStart) BODY.kids.push(new El({ "class": "review-band", role: "status" }));
const bandsNow = () => BODY.kids.filter((k) => k.attrs["class"] === "review-band");
"""

HARNESS = NODE_HARNESS.replace("const document = {", PRELUDE + "\nconst document = {", 1).replace(
    "body: new El(scenario.finished ? { \"data-finished\": \"\" } : {}),", "body: BODY, head: HEAD,"
).replace(
    'sel === ".review-state" ? banner : null;',
    'sel === ".review-state" ? banner : sel === ".review-band" ? (bandsNow()[0] || null) : null;',
).replace(
    "rounds.push({ fetched: fetched.length,",
    'rounds.push({ bands: bandsNow().length, first: BODY.kids[0] ? BODY.kids[0].attrs["class"] : null,'
    ' sheets: HEAD.appended.map((s) => s.textContent), fetched: fetched.length,',
)


def run(replies, bar_start="open", band_start=False, unsaved=False, finished=False):
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is not installed")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        script = web_module().BAR_SCRIPT
        if unsaved:
            script = script.replace("function anyUnsaved() {", "function anyUnsaved() { return true;", 1)
        (base / "bar.js").write_text(script, encoding="utf-8")
        (base / "harness.js").write_text(HARNESS, encoding="utf-8")
        scenario = {"start": bar_start, "startText": "", "replies": replies, "rounds": len(replies) + 1,
                    "finished": finished, "doneOff": True, "bandStart": band_start}
        (base / "scenario.json").write_text(json.dumps(scenario), encoding="utf-8")
        done = subprocess.run([node, str(base / "harness.js"), str(base / "bar.js"), str(base / "scenario.json")],
                              capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)["rounds"]


def bar(**kw):
    return web_module().bar_html("Approve?", DOCS, **kw)


def markup(page):
    return re.sub(r"<script>.*?</script>", "", page, flags=re.DOTALL)


class BandMarkupFollowsState(unittest.TestCase):
    def test_the_band_and_its_style_are_in_the_page_exactly_when_the_state_works(self):
        """Adversarial where: a preparing page (a closed review waiting on its
        next version) loses the band because only `working` was checked, a
        ready or closed page keeps it, or the band's style is stripped from a
        page that carries the band so it stands still and unstyled."""
        rows = [("working", WORKING, True), ("working with no text", {"activity": ""}, True),
                ("preparing", PREPARING, True), ("ready", READY, False),
                ("closed", CLOSED, False), ("idle", IDLE, False)]
        for name, kwargs, shown in rows:
            with self.subTest(name):
                page = bar(**kwargs)
                self.assertEqual(len(re.findall(r'<div class="review-band"', markup(page))), int(shown))
                self.assertEqual(len(re.findall(r"\.review-band\s*\{", markup(page))), int(shown), "band rule count")
                self.assertEqual(len(re.findall(r"@keyframes\s+review-sweep", markup(page))), int(shown))
                self.assertIn(".review-state[data-state=working]", markup(page))


class BandAddedByThePollingScript(unittest.TestCase):
    def test_a_page_loaded_without_the_band_gets_one_band_and_one_style_that_go_with_working(self):
        """Adversarial where: a page that loaded without a band (so without
        the band's style) gets the band without the style that moves it, gets
        a second band or style on every working report, keeps the band when
        the state turns idle, or the band is not the first element of the
        body."""
        replies = [bar(**WORKING), bar(working=True), bar(**WORKING), bar(**IDLE)]
        rounds = run(replies)
        counts = [r["bands"] for r in rounds[:len(replies)]]
        self.assertEqual(counts, [1, 1, 1, 0], json.dumps(counts))
        for found in rounds[:3]:
            self.assertEqual(found["first"], "review-band")
        sheets = rounds[2]["sheets"]
        self.assertEqual(len(sheets), 1, "the style went in more than once")
        for needle in (".review-band", "@keyframes review-sweep", "pointer-events: none", "prefers-reduced-motion"):
            self.assertIn(needle, sheets[0])

    def test_a_page_that_loaded_with_the_band_adds_no_second_band_or_style(self):
        """Adversarial where: the page built working (band and style in the
        markup) is polled working twice and then idle and adds a duplicate
        band or a duplicate style over the one it has."""
        replies = [bar(**WORKING), bar(**WORKING), bar(**IDLE)]
        rounds = run(replies, bar_start="working", band_start=True)
        counts = [r["bands"] for r in rounds[:len(replies)]]
        self.assertEqual(counts, [1, 1, 0], json.dumps(counts))
        self.assertEqual(rounds[1]["sheets"], [], "a second style joined the page's own")

    def test_a_closed_page_preparing_its_successor_drops_the_band_when_the_successor_is_ready(self):
        """Adversarial where: a page that was closed with changes asked keeps
        its band while it names the next version, because only the banner text
        is refreshed when the successor appears."""
        replies = [bar(**PREPARING), bar(**PREPARING), bar(**READY)]
        rounds = run(replies, bar_start="preparing", band_start=True, finished=True)
        counts = [r["bands"] for r in rounds[:len(replies)]]
        self.assertEqual(counts, [1, 1, 0], json.dumps(counts))

    def test_the_band_goes_when_the_review_closes_under_a_page_holding_unsaved_text(self):
        """Adversarial where: the review is closed while the page holds record
        text that is not saved, so the page stays (it keeps the text) and the
        band goes on moving over a review nothing is working on."""
        replies = [bar(**WORKING), bar(**CLOSED)]
        rounds = run(replies, bar_start="working", band_start=True, unsaved=True)
        self.assertEqual(rounds[0]["bands"], 1)
        self.assertEqual(rounds[1]["bands"], 0, "the band stays on a closed review")


if __name__ == "__main__":
    unittest.main()
