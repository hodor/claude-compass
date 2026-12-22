"""Tests for tour steps that name a card: `reviewlib.set_tour` (behind
`compass review --tour`) takes steps `{"note"?, "card"?, "text"}`, checks each
card against the review's `.html` pages, stores each step in the notes file of
the document that holds it and gives every notes file the same `tour_plan`;
the note service sends the plan with the tour and tells the page its document
position; a page hands the tour to the review bar, which shows the page of the
next step and tells it which step to play.

The review in each test is a web review of two pages in a stand-in vault:
`research/a.html` (cards `c-a1`, `c-a2`, `c-both`) and `research/b.html`
(cards `c-b1`, `c-both`), with one note on page a.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402

PAGE = """<!DOCTYPE html><html><body>
<section class="slide" data-slide-id="slide-{one}"><article data-card-id="{one}"><h2>One</h2></article></section>
<section class="slide" data-slide-id="slide-{two}"><article data-card-id='{two}'><h2>Two</h2></article></section>
{extra}
</body></html>"""


def note(note_id, card_id):
    return {"id": note_id, "kind": "comment", "anchor": {"card_id": card_id, "card": "One", "quote": "words"},
            "resolved": False, "deleted": False,
            "messages": [{"author": "human", "at": "2026-01-01T10:00:00+00:00", "text": "a note"}]}


class TourCards(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = self.tmp / ".compass"
        (self.vault / "research").mkdir(parents=True)
        (self.vault / "research" / "a.html").write_text(
            PAGE.format(one="c-a1", two="c-a2", extra='<article data-card-id="c-both"></article>'), encoding="utf-8")
        (self.vault / "research" / "b.html").write_text(
            PAGE.format(one="c-b1", two="c-b2", extra='<article data-card-id="c-both"></article>'), encoding="utf-8")
        directory = reviewlib.review_dir(self.vault)
        directory.mkdir(parents=True)
        self.request = directory / "r1.request.json"
        self.request.write_text(json.dumps({
            "id": "r1", "surface": "web", "file": "research/a.html",
            "files": [{"file": "research/a.html", "why": None}, {"file": "research/b.html", "why": None}],
            "title": "t", "return": True, "commit": None}), encoding="utf-8")
        self.notes_a = reviewlib.notes_path(self.request, 0)
        self.notes_a.write_text(json.dumps({"id": "r1", "index": 0, "file": "research/a.html",
                                            "notes": [note("n1", "c-a1")], "draft": "", "status": None,
                                            "tour": []}), encoding="utf-8")

    def read(self, index):
        return json.loads(reviewlib.notes_path(self.request, index).read_text(encoding="utf-8"))

    def test_page_cards_reads_each_pages_card_ids(self):
        """Adversarial where: a card id in single quotes, or one outside a
        slide, is missed, or the cards of one page are put on the other."""
        self.assertEqual(reviewlib.page_cards(self.request),
                         {0: {"c-a1", "c-a2", "c-both"}, 1: {"c-b1", "c-b2", "c-both"}})

    def test_steps_on_cards_of_two_pages_are_stored_by_page_with_one_plan(self):
        """Adversarial where: a card-only step is dropped, stored in the note's
        file instead of its own page's, a page with no notes file gets no file,
        steps lose their order inside a page, or the two files hold different
        plans, so a page cannot tell where the tour goes next."""
        steps = [{"note": "n1", "card": "c-a1", "text": "The first card names the owner."},
                 {"card": "c-b1", "text": "Page b opens with the picture."},
                 {"card": "c-a2", "text": "The second card is shorter."},
                 {"note": "n1", "text": "The order stays as it was."}]
        reviewlib.set_tour(self.request, steps)
        a, b = self.read(0), self.read(1)
        self.assertEqual(a["tour"], [steps[0], steps[2], steps[3]])
        self.assertEqual(b["tour"], [steps[1]])
        self.assertEqual(a["tour_plan"], [0, 1, 0, 0])
        self.assertEqual(b["tour_plan"], [0, 1, 0, 0])
        self.assertTrue(a["tour_stored"] and b["tour_stored"])
        self.assertEqual((b["id"], b["index"], b["file"], b["notes"]), ("r1", 1, "research/b.html", []))

    def test_a_second_tour_on_one_page_empties_the_other_pages_steps(self):
        """Adversarial where: a page keeps the steps of a tour that was
        replaced, so the human is walked through changes that no longer hold."""
        reviewlib.set_tour(self.request, [{"card": "c-b1", "text": "One."}, {"card": "c-a1", "text": "Two."}])
        reviewlib.set_tour(self.request, [{"card": "c-a2", "text": "Only a."}])
        self.assertEqual(self.read(0)["tour"], [{"card": "c-a2", "text": "Only a."}])
        self.assertEqual(self.read(1)["tour"], [])
        self.assertEqual(self.read(1)["tour_plan"], [0])

    def test_bad_steps_refuse_the_whole_tour_and_the_stored_one_stays(self):
        """Adversarial where: a step with neither note nor card, an empty or
        non-string card, an unknown card, a card on another page than its
        note, or a card two pages hold with no note is let through, or a
        refused tour changes a file or creates one."""
        good = [{"card": "c-a2", "text": "Kept."}]
        reviewlib.set_tour(self.request, good)
        before = self.notes_a.read_text(encoding="utf-8")
        cases = {
            "neither": [{"text": "Nothing named."}],
            "empty card": [{"card": "", "text": "x."}],
            "card not text": [{"card": 3, "text": "x."}],
            "unknown card": [{"card": "c-ghost", "text": "x."}],
            "card off the note's page": [{"note": "n1", "card": "c-b1", "text": "x."}],
            "card on two pages": [{"card": "c-both", "text": "x."}],
            "unknown note": [{"note": "n9", "card": "c-a1", "text": "x."}],
            "three sentences": [{"card": "c-a1", "text": "One. Two. Three."}],
        }
        for name, steps in cases.items():
            with self.subTest(name):
                with self.assertRaises(reviewlib.NotesError):
                    reviewlib.set_tour(self.request, steps + good)
                self.assertEqual(self.notes_a.read_text(encoding="utf-8"), before)
                self.assertFalse(reviewlib.notes_path(self.request, 1).exists())

    def test_a_card_two_pages_hold_is_taken_with_a_note_that_says_which(self):
        """Adversarial where: the note that places a shared card is ignored and
        the step is refused or stored on the other page."""
        reviewlib.set_tour(self.request, [{"note": "n1", "card": "c-both", "text": "Both pages show it."}])
        self.assertEqual(self.read(0)["tour"], [{"note": "n1", "card": "c-both", "text": "Both pages show it."}])
        self.assertFalse(reviewlib.notes_path(self.request, 1).exists())

    def test_a_carried_tour_keeps_card_steps_and_drops_steps_of_gone_notes(self):
        """Adversarial where: carrying a review's notes into the next version
        drops the steps that name only a card, or keeps a step whose note was
        deleted."""
        reviewlib.set_tour(self.request, [{"card": "c-a2", "text": "Card."}, {"note": "n1", "text": "Note."}])
        body = self.read(0)
        body["notes"][0]["deleted"] = True
        self.notes_a.write_text(json.dumps(body), encoding="utf-8")
        carried = reviewlib.carried_notes(self.vault, [self.vault / "research" / "a.html"], before="r2")
        self.assertEqual(carried[0][2], [{"card": "c-a2", "text": "Card."}])


class ServiceSendsThePlan(unittest.TestCase):
    def test_the_stream_sends_the_plan_with_the_tour_and_again_when_only_the_plan_changes(self):
        """Adversarial where: the plan never reaches the page, or a new plan
        with the same steps is held back as already sent."""
        body = {"notes": [], "tour": [{"card": "c1", "text": "x."}], "tour_plan": [1, 0], "status": None}
        page = reviewserve.Page(None, None)
        stream = reviewserve.Stream(page)
        first = [m for m in stream.next_messages(page, body) if m["type"] == "tour"]
        self.assertEqual(first, [{"type": "tour", "steps": body["tour"], "plan": [1, 0]}])
        self.assertEqual([m for m in stream.next_messages(page, body) if m["type"] == "tour"], [])
        changed = {**body, "tour_plan": [0, 1]}
        self.assertEqual([m["plan"] for m in stream.next_messages(page, changed) if m["type"] == "tour"], [[0, 1]])

    def test_a_malformed_plan_is_sent_as_none(self):
        """Adversarial where: a plan holding a negative or non-whole position
        reaches the page, which would hand the tour to a document that does
        not exist."""
        for plan in ([0, -1], [0, 1.5], "01", None):
            with self.subTest(plan=plan):
                self.assertEqual(reviewserve.tour_plan({"tour_plan": plan}), [])


BAR_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const script = fs.readFileSync(process.argv[2], "utf8");
function El(attrs) { this.attrs = attrs || {}; this.hidden = false; this.disabled = false; this.textContent = "";
  this.listeners = {}; this.children = {}; this.tabIndex = 0; }
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.hasAttribute = function (k) { return k in this.attrs; };
El.prototype.addEventListener = function (n, f) { this.listeners[n] = f; };
El.prototype.querySelector = function (sel) { return this.children[sel] || null; };
El.prototype.focus = function () {};
const posted = [[], []];
const panels = [0, 2].map(function (i) {
  const panel = new El({ "data-document": String(i) });
  panel.children[".state"] = new El({}); panel.children[".aside"] = new El({}); panel.children["textarea"] = new El({});
  return panel;
});
panels[1].hidden = true;
const frames = [0, 1].map(function (k) {
  const frame = new El({ src: "/r/rid/" + (k === 0 ? 0 : 2) + "/tok" });
  frame.contentWindow = { postMessage(m) { posted[k].push(m); } };
  frame.closest = function () { return panels[k]; };
  return frame;
});
const tabs = [0, 2].map(function (i) { return new El({ role: "tab", "data-document": String(i) }); });
const done = new El({ "data-action": "done" });
const listeners = {};
const document = {
  body: new El({}),
  documentElement: { classList: { add() {} } },
  querySelectorAll(sel) {
    if (sel === "[role=tab]") return tabs;
    if (sel === "[role=tabpanel]") return panels;
    if (sel === "[data-action]") return [done];
    if (sel === ".stage iframe") return frames;
    return [];
  },
  getElementById(id) { return id === "panel-2" ? panels[1] : panels[0]; },
  querySelector(sel) {
    if (sel === "[data-action=done]") return done;
    if (sel === ".done-note") return new El({});
    if (sel === ".review-state") return new El({ "data-state": "open" });
    return null;
  },
};
const window = { addEventListener(n, f) { listeners[n] = f; } };
vm.runInNewContext(script, { document, window, navigator: { userAgent: "x" },
  location: { pathname: "/r/a/b" }, fetch() { return new Promise(function () {}); },
  setTimeout() {}, Promise, JSON, Number, String, Math, RegExp, Array, Object });
listeners.message({ source: { postMessage() {} }, data: { type: "compass-tour", document: 2, order: 3 } });
const out = { stranger: [posted[0].length, posted[1].length, panels[1].hidden] };
listeners.message({ source: frames[0].contentWindow, data: { type: "compass-tour", document: 2, order: 3 } });
out.handed = { posted: posted.map(function (p) { return p.slice(); }), hidden: panels.map(function (p) { return p.hidden; }),
  selected: tabs.map(function (t) { return t.getAttribute("aria-selected"); }) };
listeners.message({ source: frames[1].contentWindow, data: { type: "compass-tour", document: 5, order: 1 } });
out.nowhere = posted.map(function (p) { return p.length; });
console.log(JSON.stringify(out));
"""

PAGE_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const script = fs.readFileSync(process.argv[2], "utf8");
const toParent = [];
const fetched = [];
const parentListeners = [];
const delivered = [];
const parent = { postMessage(m) { toParent.push(m); } };
const window = { CompassNotes: null, parent, addEventListener(n, f) { if (n === "message") parentListeners.push(f); } };
let host = null;
window.CompassNotes = { boot(h) { host = h; h.listen(function (m) { delivered.push(m); }); } };
const document = { getElementById() { return { textContent: JSON.stringify({ finished: true }) }; },
  createElement() { return {}; }, body: { appendChild() {} } };
vm.runInNewContext(script, { window, document, CompassNotes: window.CompassNotes, location: { pathname: "/r/a/0/t" },
  fetch(u, o) { fetched.push(o.body); return new Promise(function () {}); }, setTimeout() {}, Promise, JSON, Object });
host.post({ type: "tour-hand", position: 2, order: 4 });
parentListeners.forEach(function (f) { f({ source: { postMessage() {} }, data: { type: "compass-tour-at", order: 9 } }); });
parentListeners.forEach(function (f) { f({ source: parent, data: { type: "compass-tour-at", order: 4 } }); });
console.log(JSON.stringify({ toParent: toParent.filter((m) => m.type !== "compass-ready"), fetched, delivered }));
"""


class TourAcrossPagesInTheBrowser(unittest.TestCase):
    def run_node(self, harness, script):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as base:
            base = Path(base)
            (base / "script.js").write_text(script, encoding="utf-8")
            (base / "harness.js").write_text(harness, encoding="utf-8")
            done = subprocess.run([node, str(base / "harness.js"), str(base / "script.js")],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_the_bar_shows_the_tab_of_the_handed_page_and_tells_that_page_the_step(self):
        """Adversarial where: a window that is not one of the bar's frames
        moves the tour, the bar tells the page that handed the tour instead of
        the one it goes to, the tab of that page stays hidden, or a position
        no frame holds is sent somewhere."""
        out = self.run_node(BAR_HARNESS, web.BAR_SCRIPT)
        self.assertEqual(out["stranger"], [0, 0, True])
        self.assertEqual(out["handed"]["posted"], [[], [{"type": "compass-tour-at", "order": 3}]])
        self.assertEqual(out["handed"]["hidden"], [True, False])
        self.assertEqual(out["handed"]["selected"], ["false", "true"])
        self.assertEqual(out["nowhere"], [0, 1])

    def test_the_page_hands_the_tour_to_the_bar_and_takes_it_back_only_from_the_bar(self):
        """Adversarial where: a hand-over goes to the note service, which
        refuses a message it does not know, instead of to the bar; or a
        window other than the bar hands the page a tour step."""
        out = self.run_node(PAGE_HARNESS, reviewserve.HOST_SCRIPT)
        self.assertEqual(out["toParent"], [{"type": "compass-tour", "document": 2, "order": 4}])
        self.assertEqual(out["fetched"], [])
        self.assertEqual(out["delivered"], [{"type": "tour-at", "order": 4}])


if __name__ == "__main__":
    unittest.main()
