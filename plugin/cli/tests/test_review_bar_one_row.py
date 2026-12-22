"""Tests for the review bar's single top row and the slide controls it hosts.

What they pin.

    `bar_html` puts everything above the document in one element,
    `<header class="top">`, in this order: the review's question
    (`h1.review-title`, only when a record and its page share a tab; none
    inside a panel), the state line (`p.review-state`, a dot while open, its
    words in `title`), the tabs, the slide controls (`div.deck-nav`, hidden
    until a page reports itself) and Finish review.

    The bar script and a deck page talk through `postMessage`:
      - the page, framed, posts `{type: "compass-deck", count, since,
        sinceOpen, first, last, hosted}` on every slide change;
      - the bar answers a page it frames with `{type: "compass-deck-host"}`,
        shows its slide controls with that state, and ignores a message from
        any window that is not one of its frames;
      - a press on Previous, Next or What changed posts
        `{type: "compass-deck-command", command}` to the shown frame;
      - the page, once hosted, carries the class `hosted` (its own bar is
        hidden by `html.hosted .deck-bar`), and follows commands only from its
        parent: Next on the "Since your last review" page opens slide 1.
"""

import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

CLI_DIR = Path(__file__).resolve().parent.parent
TEMPLATE = CLI_DIR / "deck_template.html"


def web_module():
    import sys
    if str(CLI_DIR) not in sys.path:
        sys.path.insert(0, str(CLI_DIR))
    from review_surfaces import web
    return web


def paired_bar(**kw):
    return web_module().bar_html("Ship it?", [
        {"title": "Plan", "page": "/r/x/1/t", "verdict": None, "rel": "plans/a.md"},
        {"title": "Plan page", "page": "/r/x/1/t", "verdict": None, "rel": "plans/a.html"},
    ], **kw)


class OneRow(unittest.TestCase):

    def header(self, text):
        found = re.search(r'<body[^>]*>\s*(?:<div class="review-band".*?</div>\s*)?<header class="top">(.*?)</header>', text, re.DOTALL)
        self.assertIsNotNone(found, "the header is not the first element of the body")
        return found.group(1)

    def test_title_state_tabs_slide_controls_and_finish_share_one_header_in_order(self):
        """Adversarial where: a piece left as its own element above or below
        the header, or the order changed so the question sits among the tabs."""
        head = self.header(paired_bar())
        marks = ['class="review-title"', 'class="review-state"', 'role="tablist"', 'class="deck-nav"',
                 'data-action="done"']
        at = [head.find(m) for m in marks]
        self.assertNotIn(-1, at, dict(zip(marks, at)))
        self.assertEqual(at, sorted(at))

    def test_no_question_line_inside_a_panel(self):
        """Adversarial where: the question is drawn twice, once in the header
        and again as a row over the page."""
        text = paired_bar()
        self.assertEqual(text.count('class="review-title"'), 1)
        for panel in re.findall(r'<section role="tabpanel".*?</section>', text, re.DOTALL):
            self.assertNotIn('class="review-title"', panel)

    def test_open_state_is_a_dot_whose_words_stay_readable(self):
        """Adversarial where: the open state loses its words for screen
        readers and the tooltip, or keeps its wide text box."""
        text = paired_bar()
        line = re.search(r'<p class="review-state"[^>]*>([^<]*)</p>', text)
        self.assertEqual(line.group(1), "Ready for you")
        self.assertIn('title="Ready for you"', line.group(0))
        rule = re.search(r'\.review-state\[data-state=open\] \{([^}]*)\}', web_module().BAR_STYLE)
        self.assertIn("border-radius: 50%", rule.group(1))
        self.assertIn("text-indent: 100%", rule.group(1))

    def test_slide_controls_start_hidden_and_are_named_icons(self):
        """Adversarial where: slide controls show on a bar whose page never
        reported itself, or a control has an icon and no name."""
        head = self.header(paired_bar())
        nav = re.search(r'<div class="deck-nav" hidden>(.*?)</div>', head, re.DOTALL)
        self.assertIsNotNone(nav)
        for command, name in (("previous", "Previous slide"), ("next", "Next slide"),
                              ("since", "What changed since your last review")):
            button = re.search(rf'<button[^>]*data-deck="{command}"[^>]*>(.*?)</button>', nav.group(1))
            self.assertIsNotNone(button, command)
            self.assertIn(f'aria-label="{name}"', button.group(0))
            self.assertIn("<svg", button.group(1), command)

    def test_a_long_question_is_cut_with_an_ellipsis_and_kept_whole_in_its_title(self):
        """Adversarial where: a long question wraps and makes the row tall."""
        question = "Approve " + "the long question " * 20
        text = web_module().bar_html(question, [
            {"title": "Plan", "page": "/p", "verdict": None, "rel": "a.md"},
            {"title": "Plan", "page": "/p", "verdict": None, "rel": "a.html"}])
        self.assertIn(f'title="{" ".join(question.split())}"', text)
        rule = re.search(r'\.top \.review-title \{([^}]*)\}', web_module().BAR_STYLE).group(1)
        for part in ("white-space: nowrap", "text-overflow: ellipsis", "min-width: 0"):
            self.assertIn(part, rule)


BAR_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const script = fs.readFileSync(process.argv[2], "utf8");
function El(attrs) { this.attrs = attrs || {}; this.hidden = false; this.disabled = false; this.textContent = "";
  this.listeners = {}; this.children = {}; }
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.hasAttribute = function (k) { return k in this.attrs; };
El.prototype.addEventListener = function (n, f) { this.listeners[n] = f; };
El.prototype.querySelector = function (sel) { return this.children[sel] || null; };
El.prototype.focus = function () {};

const posted = { frame: [], stranger: [] };
const frameWindow = { postMessage(m) { posted.frame.push(m); } };
const stranger = { postMessage(m) { posted.stranger.push(m); } };
const frame = new El({}); frame.contentWindow = frameWindow;
const panel = new El({ "data-document": "0" });
panel.children[".state"] = new El({}); panel.children[".aside"] = new El({});
panel.children["textarea"] = new El({});
const tab = new El({ role: "tab", "data-document": "0" });
const nav = new El({}); nav.hidden = true;
const count = new El({});
const deckButtons = {};
["previous", "next", "since"].forEach(function (c) {
  deckButtons[c] = new El({ "data-deck": c });
  nav.children["[data-deck=" + c + "]"] = deckButtons[c];
});
nav.children[".deck-count"] = count;
nav.querySelectorAll = function () { return [deckButtons.previous, deckButtons.next, deckButtons.since]; };
const done = new El({ "data-action": "done" });
const listeners = {};
const document = {
  body: new El({}),
  documentElement: { classList: { add() {} } },
  querySelectorAll(sel) {
    if (sel === "[role=tab]") return [tab];
    if (sel === "[role=tabpanel]") return [panel];
    if (sel === "[data-action]") return [done];
    if (sel === ".stage iframe") return [frame];
    return [];
  },
  getElementById() { return panel; },
  querySelector(sel) {
    if (sel === ".deck-nav") return nav;
    if (sel === "[role=tabpanel]:not([hidden]) .stage iframe") return frame;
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

const out = { before: nav.hidden };
listeners.message({ source: stranger, data: { type: "compass-deck", count: "Slide 9 of 9", since: true,
  sinceOpen: false, first: false, last: true, hosted: false } });
out.afterStranger = { hidden: nav.hidden, hostedStranger: posted.stranger.length, hostedFrame: posted.frame.length };
listeners.message({ source: frameWindow, data: { type: "compass-deck", count: "Slide 1 of 5", since: true,
  sinceOpen: true, first: true, last: false, hosted: false } });
out.since = { hidden: nav.hidden, count: count.textContent, prev: deckButtons.previous.disabled,
  next: deckButtons.next.disabled, sinceHidden: deckButtons.since.hidden,
  pressed: deckButtons.since.getAttribute("aria-pressed"), posted: posted.frame.slice() };
listeners.message({ source: frameWindow, data: { type: "compass-deck", count: "Slide 5 of 5", since: false,
  sinceOpen: false, first: false, last: true, hosted: true } });
out.last = { count: count.textContent, prev: deckButtons.previous.disabled, next: deckButtons.next.disabled,
  sinceHidden: deckButtons.since.hidden, posted: posted.frame.length };
deckButtons.next.listeners.click();
deckButtons.since.listeners.click();
out.commands = posted.frame.slice(-2);
console.log(JSON.stringify(out));
"""

DECK_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const script = fs.readFileSync(process.argv[2], "utf8");
const withParent = process.argv[3] === "framed";
function Classes() { this.set = new Set(); }
Classes.prototype.add = function (c) { this.set.add(c); };
Classes.prototype.remove = function (c) { this.set.delete(c); };
Classes.prototype.contains = function (c) { return this.set.has(c); };
Classes.prototype.toggle = function (c, on) { if (on) this.set.add(c); else this.set.delete(c); };
function El(attrs) { this.attrs = attrs || {}; this.classList = new Classes(); this.listeners = {}; this.textContent = ""; }
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.addEventListener = function (n, f) { this.listeners[n] = f; };
El.prototype.focus = function () {};
const root = new El({});
const slides = [0, 1, 2].map(function (n) { return new El({ "data-slide-id": "s" + n }); });
const count = new El({});
const ids = { "deck-count": count, "deck-prev": new El({}), "deck-next": new El({}),
  "since-start": new El({}), "deck-since": new El({}) };
const sincePage = new El({});
const document = {
  documentElement: root,
  querySelectorAll(sel) {
    if (sel === "section.slide") return slides;
    if (sel === "nav.slides a") return [];
    if (sel === "div.since-page") return [sincePage];
    return [];
  },
  getElementById(id) { return ids[id] || null; },
  addEventListener() {},
  dispatchEvent() {},
};
const posted = [];
const parent = { postMessage(m) { posted.push(m); } };
const listeners = {};
const window = { location: { hash: "" }, scrollTo() {}, addEventListener(n, f) { listeners[n] = f; } };
window.parent = withParent ? parent : window;
vm.runInNewContext(script, { document, window, history: { replaceState() {} },
  CustomEvent: function (n, o) { this.type = n; this.detail = o && o.detail; }, JSON, Math, Array, Set, String });
const out = { posted: posted.slice(), hostedBefore: root.classList.contains("hosted") };
if (withParent) {
  listeners.message({ source: {}, data: { type: "compass-deck-host" } });
  out.hostedByStranger = root.classList.contains("hosted");
  listeners.message({ source: parent, data: { type: "compass-deck-host" } });
  out.hosted = root.classList.contains("hosted");
  out.lastReport = posted[posted.length - 1];
  listeners.message({ source: parent, data: { type: "compass-deck-command", command: "next" } });
  out.afterNextFromSince = { sinceOpen: root.classList.contains("since-open"),
    on: slides.map(function (s) { return s.classList.contains("on"); }) };
  listeners.message({ source: parent, data: { type: "compass-deck-command", command: "next" } });
  out.afterNext = slides.map(function (s) { return s.classList.contains("on"); });
  listeners.message({ source: parent, data: { type: "compass-deck-command", command: "previous" } });
  out.afterPrevious = slides.map(function (s) { return s.classList.contains("on"); });
  listeners.message({ source: parent, data: { type: "compass-deck-command", command: "since" } });
  out.afterSince = root.classList.contains("since-open");
  out.final = posted[posted.length - 1];
}
console.log(JSON.stringify(out));
"""


def deck_script():
    text = TEMPLATE.read_text(encoding="utf-8")
    start = text.index("<script>\n(function () {") + len("<script>\n")
    end = text.index("})();", start) + len("})();")
    return text[start:end]


class Messaging(unittest.TestCase):

    def run_node(self, harness, script, *args):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as base:
            base = Path(base)
            (base / "script.js").write_text(script, encoding="utf-8")
            (base / "harness.js").write_text(harness, encoding="utf-8")
            done = subprocess.run([node, str(base / "harness.js"), str(base / "script.js"), *args],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_the_bar_hosts_only_its_own_frame_and_mirrors_the_slide_state(self):
        """Adversarial where: a message from another window takes over the
        controls; the host answer is never sent or sent again once the page
        says it is hosted; Previous stays on during the since page; Next stays
        on at the last slide; a press goes nowhere."""
        out = self.run_node(BAR_HARNESS, web_module().BAR_SCRIPT)
        self.assertTrue(out["before"])
        self.assertEqual(out["afterStranger"], {"hidden": True, "hostedStranger": 0, "hostedFrame": 0})
        since = out["since"]
        self.assertFalse(since["hidden"])
        self.assertEqual(since["count"], "")
        self.assertTrue(since["prev"])
        self.assertFalse(since["next"])
        self.assertFalse(since["sinceHidden"])
        self.assertEqual(since["pressed"], "true")
        self.assertEqual(since["posted"], [{"type": "compass-deck-host"}])
        last = out["last"]
        self.assertEqual(last["count"], "Slide 5 of 5")
        self.assertFalse(last["prev"])
        self.assertTrue(last["next"])
        self.assertTrue(last["sinceHidden"])
        self.assertEqual(last["posted"], 1)
        self.assertEqual(out["commands"], [{"type": "compass-deck-command", "command": "next"},
                                           {"type": "compass-deck-command", "command": "since"}])

    def test_a_framed_page_reports_hides_its_bar_when_hosted_and_follows_its_parent(self):
        """Adversarial where: the page hides its bar before any parent answers,
        obeys a window that is not its parent, or Next on the since page
        skips slide 1."""
        out = self.run_node(DECK_HARNESS, deck_script(), "framed")
        self.assertFalse(out["hostedBefore"])
        self.assertTrue(out["posted"])
        self.assertTrue(all(m["type"] == "compass-deck" for m in out["posted"]))
        self.assertTrue(out["posted"][-1]["sinceOpen"])
        self.assertFalse(out["hostedByStranger"])
        self.assertTrue(out["hosted"])
        self.assertTrue(out["lastReport"]["hosted"])
        self.assertEqual(out["afterNextFromSince"], {"sinceOpen": False, "on": [True, False, False]})
        self.assertEqual(out["afterNext"], [False, True, False])
        self.assertEqual(out["afterPrevious"], [True, False, False])
        self.assertTrue(out["afterSince"])
        self.assertTrue(out["final"]["sinceOpen"])

    def test_a_page_opened_on_its_own_posts_nothing_and_keeps_its_bar(self):
        """Adversarial where: a page outside the review bar hides its own
        navigation or posts to itself."""
        out = self.run_node(DECK_HARNESS, deck_script(), "alone")
        self.assertEqual(out["posted"], [])
        self.assertFalse(out["hostedBefore"])

    def test_the_hosted_page_hides_its_own_bar(self):
        """Adversarial where: the page's own bar stays visible under the
        bar's controls, so the row is drawn twice."""
        self.assertIn("html.hosted .deck-bar { display: none; }", TEMPLATE.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
