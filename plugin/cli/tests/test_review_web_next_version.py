"""Tests for the state line of a review whose human asked for changes: it says
Compass is preparing the next version until a later review of the same
document exists, then links to it.

What they pin (builds on `test_review_web.py` and `test_review_web_state.py`).

    The bar of a closed review with a document whose current verdict is
    `changes` has a top line `data-state="preparing"`: "Compass is preparing the
    next version", followed by `: <text>` while Compass holds `--progress <id>
    working "<text>"` on the review (allowed on a review with no notes file once
    it holds a `changes` verdict). A later request that lists a document asked
    to change turns it to `data-state="ready"`, "Next version is ready", with
    `data-next` and a link naming the route of that review's bar. The successor
    is found by the documents a request lists, never by its title; a request for
    other documents, or only for documents the human approved, changes nothing.
    A closed review with no `changes` verdict stays `closed`. An open review says
    "Ready for you", or "Compass is working: <text>" while Compass reports work.
    The bar page polls its own address while the line is `working` or
    `preparing` and moves to the `data-next` route when the line turns `ready`.
    All of it is read from the files in `tmp/review`, so it holds across a
    restart of the service.

Adversarial themes: a successor found by title, a successor for another file
that redirects, a successor for an approved document only, an approved review
that shows loading, a page that never leaves when the successor appears, a page
that follows an address outside the service, a page that stops polling after a
failed fetch, and a state kept in the service's memory.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_review import ids_ahead  # noqa: E402
from tests.test_review_web import WebProject, serve_module, web_module  # noqa: E402

PREPARING = "Compass is preparing the next version"
READY = "Next version is ready"


def top_line(page):
    found = re.search(r'<body[^>]*>\s*(?:<div class="review-band".*?</div>\s*)?<header class="top">\s*(?:<p class="project"[^>]*>.*?</p>\s*)?<p class="review-state"([^>]*)>(.*?)</p>', page, re.DOTALL)
    return found.group(1), found.group(2)


def attribute(attributes, name):
    found = re.search(rf'{name}="([^"]*)"', attributes)
    return found.group(1) if found else None


class NextVersion(WebProject):
    successors = 0

    def asked_for_changes(self, *docs):
        """A web review of `docs` whose first document holds `changes` and is
        closed with no successor; the others are approved."""
        request = self.start(*docs)
        self.assertEqual(self.verdict(0, "changes", "rework the intro"), 200)
        for position in range(1, len(docs)):
            self.assertEqual(self.verdict(position, "approved"), 200)
        code, out, err = self.review("--close", self.rid)
        self.assertEqual(code, 0, (out, err))
        return request

    def line(self, rid=None):
        status, _, page = self.bar(rid)
        self.assertEqual(status, 200)
        return top_line(page)

    def successor(self, *docs, title=None):
        """A request later than the review and than every successor before it."""
        self.successors += 1
        args = list(map(str, docs)) + (["--title", title] if title else [])
        with ids_ahead(self.successors):
            return self.send(*args)


class Preparing(NextVersion):
    def test_a_closed_review_with_changes_says_it_is_preparing_the_next_version(self):
        """Adversarial where: the closed review says only Closed, or says it is
        ready while no later request exists."""
        self.asked_for_changes(self.doc)
        attributes, text = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "preparing")
        self.assertEqual(text, PREPARING)
        self.assertIsNone(attribute(attributes, "data-next"))

    def test_the_progress_text_of_the_closed_review_is_shown_with_it(self):
        """Adversarial where: --progress is refused on a review with no notes
        file, the text is lost, or markup in the text reaches the page."""
        self.asked_for_changes(self.doc)
        code, out, err = self.review("--progress", self.rid, "working", "Rewriting <b>the</b> intro")
        self.assertEqual(code, 0, (out, err))
        attributes, text = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "preparing")
        self.assertEqual(text, PREPARING + ": Rewriting &lt;b&gt;the&lt;/b&gt; intro")

    def test_progress_done_drops_the_text_and_keeps_the_loading_line(self):
        """Adversarial where: a done status ends the loading line before a
        successor exists."""
        self.asked_for_changes(self.doc)
        self.review("--progress", self.rid, "working", "Rewriting")
        code, _, err = self.review("--progress", self.rid, "done", "Rewritten")
        self.assertEqual(code, 0, err)
        attributes, text = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "preparing")
        self.assertEqual(text, PREPARING)

    def test_progress_on_a_review_with_no_notes_and_no_changes_is_still_refused(self):
        """Adversarial where: the relaxed rule lets --progress write to any
        review, an unanswered one included."""
        request = self.start(self.doc)
        code, _, err = self.review("--progress", request["id"], "working", "x")
        self.assertEqual(code, 1)
        self.assertIn("no notes file", err)
        self.assertFalse(reviewlib.progress_path(reviewlib.find_request(self.vault, request["id"])[0]).exists())

    def test_an_approved_closed_review_never_shows_loading(self):
        """Adversarial where: any closed review shows the loading line, an
        approved review with a progress text shows it, or a successor turns an
        approved review into a redirect."""
        self.start(self.doc)
        self.assertEqual(self.verdict(0, "approved"), 200)
        self.review("--close", self.rid)
        self.review("--progress", self.rid, "working", "stray")
        for stage in ("before", "after a later request"):
            with self.subTest(stage):
                attributes, text = self.line()
                self.assertEqual(attribute(attributes, "data-state"), "closed")
                self.assertIsNone(attribute(attributes, "data-next"))
                self.assertNotIn("preparing", text.lower())
            self.successor(self.doc)

    def test_a_review_whose_verdict_was_revised_to_approved_stops_loading(self):
        """Adversarial where: the first verdict decides the line, so a human
        who changed their mind keeps a spinner."""
        self.start(self.doc)
        self.verdict(0, "changes", "rework")
        self.verdict(0, "approved")
        self.review("--close", self.rid)
        attributes, _ = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "closed")

    def test_an_answer_older_than_the_revision_window_says_closed(self):
        """Adversarial where: a review nobody revises keeps loading for ever."""
        self.asked_for_changes(self.doc)
        path, request = reviewlib.find_request(self.vault, self.rid)
        later = time.time() + reviewlib.REVISE_SECONDS + 5
        self.assertIsNone(reviewlib.next_version(path, request, now=later))
        self.assertEqual(reviewlib.next_version(path, request), {"id": None})


class Successor(NextVersion):
    def test_a_later_request_for_the_same_document_turns_the_line_ready_with_its_address(self):
        """Adversarial where: the old page keeps saying preparing, the link
        names the old review, or the token is not the new review's."""
        self.asked_for_changes(self.doc)
        newer = self.successor(self.doc)
        attributes, text = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "ready")
        route = f"/r/{newer['id']}/{self.token(newer['id'])}"
        self.assertEqual(attribute(attributes, "data-next"), route)
        self.assertIn(READY, text)
        self.assertIn(f'<a href="{route}">', text)
        status, _, page = self.bar(newer["id"])
        self.assertEqual(status, 200)
        self.assertEqual(attribute(top_line(page)[0], "data-state"), "open")

    def test_the_successor_is_found_by_the_document_and_not_by_the_title(self):
        """Adversarial where: a later review with the same title for another
        file redirects, or a later review of the file under another title does
        not."""
        self.asked_for_changes(self.doc)
        self.successor(self.spec2, title="Ship the quokka tier?")
        attributes, _ = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "preparing")
        newer = self.successor(self.doc, title="A different title altogether")
        attributes, _ = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "ready")
        self.assertIn(newer["id"], attribute(attributes, "data-next"))

    def test_a_later_request_for_another_file_does_not_redirect(self):
        """Adversarial where: any later request is taken for the successor."""
        self.asked_for_changes(self.doc)
        self.successor(self.spec2)
        attributes, text = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "preparing")
        self.assertIsNone(attribute(attributes, "data-next"))
        self.assertEqual(text, PREPARING)

    def test_in_a_several_document_review_only_a_changed_document_makes_a_successor(self):
        """Adversarial where: a later review of the approved documents ends the
        wait for the revision of the changed one."""
        self.asked_for_changes(self.doc, self.plan, self.spec2)
        self.successor(self.plan, self.spec2)
        attributes, _ = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "preparing")
        newer = self.successor(self.plan, self.doc)
        attributes, _ = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "ready")
        self.assertIn(newer["id"], attribute(attributes, "data-next"))

    def test_with_several_later_requests_the_newest_is_linked(self):
        """Adversarial where: the oldest later request is linked, so the human
        lands on a review that was itself replaced."""
        self.asked_for_changes(self.doc)
        self.successor(self.doc)
        newest = self.successor(self.doc)
        attributes, _ = self.line()
        self.assertIn(newest["id"], attribute(attributes, "data-next"))

    def test_a_withdrawn_successor_returns_the_line_to_preparing(self):
        """Adversarial where: the link outlives the request it names."""
        self.asked_for_changes(self.doc)
        newer = self.successor(self.doc)
        self.assertTrue(reviewlib.cancel(self.vault, newer["id"]))
        attributes, _ = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "preparing")

    def test_the_state_is_read_from_the_files_after_the_service_restarts(self):
        """Adversarial where: the preparing or ready state lives in the
        service's memory and a restarted service says Closed."""
        self.serve(own=True)
        self.asked_for_changes(self.doc)
        self.review("--progress", self.rid, "working", "Rewriting")
        self.service.stop()
        self.service = None
        self.serve(own=True)
        attributes, text = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "preparing")
        self.assertEqual(text, PREPARING + ": Rewriting")
        newer = self.successor(self.doc)
        self.service.stop()
        self.service = None
        self.serve(own=True)
        attributes, _ = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "ready")
        self.assertIn(newer["id"], attribute(attributes, "data-next"))


class OpenReview(NextVersion):
    def test_an_open_review_says_ready_for_you_and_working_with_the_text_while_compass_reports_work(self):
        """Adversarial where: an idle review says Open, working shows no text,
        or a finished status leaves the working line."""
        self.start(self.doc)
        self.assertEqual(self.line()[1], "Ready for you")
        self.write_notes(self.rid, [])
        self.assertEqual(self.review("--progress", self.rid, "working", "Reading your notes")[0], 0)
        attributes, text = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "working")
        self.assertEqual(text, "Compass is working: Reading your notes")
        self.assertEqual(self.review("--progress", self.rid, "done", "Ready")[0], 0)
        attributes, text = self.line()
        self.assertEqual(attribute(attributes, "data-state"), "open")
        self.assertEqual(text, "Ready for you")

    def test_the_working_and_preparing_lines_carry_a_spinner_rule(self):
        """Adversarial where: the line changes words but nothing on it moves."""
        style = web_module().BAR_STYLE
        for state in ("working", "preparing"):
            self.assertIn(f".review-state[data-state={state}]::before", style)
        self.assertIn("@keyframes review-spin", style)
        self.assertIn(".review-state[data-state=ready]", style)


NODE_HARNESS = r"""
const vm = require("vm");
const scenario = JSON.parse(require("fs").readFileSync(process.argv[3], "utf8"));
const script = require("fs").readFileSync(process.argv[2], "utf8");

function El(attrs) {
  this.attrs = Object.assign({}, attrs);
  this.textContent = "";
  this.value = "";
  this.disabled = false;
  this.hidden = false;
  this.tabIndex = 0;
  this.listeners = {};
  this.children = {};
  this.appended = [];
}
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.hasAttribute = function (k) { return k in this.attrs; };
El.prototype.addEventListener = function (t, f) { this.listeners[t] = f; };
El.prototype.focus = function () {};
El.prototype.appendChild = function (child) { this.appended.push(child); return child; };
El.prototype.querySelector = function (sel) { return this.children[sel] || null; };

const banner = new El({ "data-state": scenario.start });
banner.textContent = scenario.startText || "";
const done = new El({ "data-action": "done" });
done.disabled = Boolean(scenario.doneOff);
const doneNote = new El({});
const panel = new El({ "data-document": "0" });
const state = new El({});
panel.children[".state"] = state;
panel.children[".aside"] = new El({});
panel.children["textarea"] = new El({});
const buttons = [done];
["approve", "changes", "open"].forEach(function (action) {
  const button = new El({ "data-action": action, "data-document": "0" });
  panel.children["[data-action=" + action + "]"] = button;
  buttons.push(button);
});
const tab = new El({ role: "tab", "data-document": "0" });

const document = {
  body: new El(scenario.finished ? { "data-finished": "" } : {}),
  documentElement: { classList: { add() {} } },
  createElement(name) { return new El({ tag: name }); },
  createTextNode(text) { return { text }; },
  querySelectorAll(sel) {
    if (sel === "[role=tab]") return [tab];
    if (sel === "[role=tabpanel]") return [panel];
    if (sel === "[data-action]") return buttons;
    return [];
  },
  getElementById() { return panel; },
  querySelector(sel) {
    return sel === "[data-action=done]" ? done : sel === ".done-note" ? doneNote : sel === ".review-state" ? banner : null;
  },
};

const fetched = [];
const timers = [];
const location = { pathname: "/r/old/token", href: "", reloaded: 0, reload() { this.reloaded += 1; } };
let replies = scenario.replies.slice();
function fetch(url) {
  fetched.push(url);
  const next = replies.length > 1 ? replies.shift() : replies[0];
  if (next === null) return Promise.reject(new Error("offline"));
  return Promise.resolve({ status: 200, text: () => Promise.resolve(next) });
}
vm.runInNewContext(script, {
  document, fetch, navigator: { userAgent: "x" }, location, Promise, JSON, Number, String, Math, RegExp, Array, Object,
  setTimeout(fn, delay) { timers.push({ fn, delay }); },
});
const tick = () => new Promise((r) => setImmediate(r));

(async function () {
  const rounds = [];
  for (let i = 0; i < scenario.rounds; i++) {
    for (let t = 0; t < 4; t++) await tick();
    rounds.push({ fetched: fetched.length, timers: timers.length, state: banner.getAttribute("data-state"),
                  next: banner.getAttribute("data-next"), text: banner.textContent, href: location.href,
                  links: banner.appended.filter((c) => c.attrs && c.attrs.href).map((c) => c.attrs.href) });
    const due = timers.shift();
    if (due) due.fn();
  }
  console.log(JSON.stringify({ rounds, delays: timers.map((t) => t.delay), reloaded: location.reloaded }));
})();
"""


class PageScript(NextVersion):
    """The bar script run under node against bars the page builder wrote."""

    def run_script(self, start, replies, rounds, finished=False, done_off=False, start_text=""):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        script = self.base / "bar.js"
        harness = self.base / "next_harness.js"
        script.write_text(web_module().BAR_SCRIPT, encoding="utf-8")
        harness.write_text(NODE_HARNESS, encoding="utf-8")
        scenario = {"start": start, "startText": start_text, "replies": replies, "rounds": rounds,
                    "finished": finished, "doneOff": done_off}
        given = self.base / "next_scenario.json"
        given.write_text(json.dumps(scenario), encoding="utf-8")
        done = subprocess.run([node, str(harness), str(script), str(given)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def bar(self, **kw):
        return web_module().bar_html("Ship it?", [{"title": "Plan", "page": None, "verdict": "changes"}], **kw)

    def test_a_page_preparing_moves_to_the_successor_when_it_appears(self):
        """Adversarial where: the page never polls, polls once, or does not
        leave when the successor appears after several polls."""
        preparing = self.bar(finished=True, following={"url": None})
        ready = self.bar(finished=True, following={"url": "/r/new/abc123"})
        out = self.run_script("preparing", [preparing, preparing, ready], 4, finished=True, start_text=PREPARING)
        first, second, third = out["rounds"][0], out["rounds"][1], out["rounds"][2]
        self.assertEqual(first["fetched"], 1)
        self.assertEqual(first["href"], "")
        self.assertEqual(second["state"], "preparing")
        self.assertEqual(second["href"], "")
        self.assertEqual(third["state"], "ready")
        self.assertEqual(third["href"], "/r/new/abc123")
        self.assertEqual(third["links"], ["/r/new/abc123"])
        self.assertEqual(out["reloaded"], 0)

    def test_the_polling_goes_on_after_a_failed_fetch(self):
        """Adversarial where: the service restarts, one fetch fails and the page
        stops watching."""
        ready = self.bar(finished=True, following={"url": "/r/new/abc123"})
        out = self.run_script("preparing", [None, None, ready], 4, finished=True, start_text=PREPARING)
        self.assertEqual(out["rounds"][1]["href"], "")
        self.assertEqual(out["rounds"][2]["href"], "/r/new/abc123")

    def test_the_progress_text_follows_the_service_without_a_reload(self):
        """Adversarial where: the text shown when the page loaded stays."""
        first = self.bar(finished=True, following={"url": None})
        later = self.bar(finished=True, following={"url": None}, activity="Writing the intro")
        out = self.run_script("preparing", [first, later], 3, finished=True, start_text=PREPARING)
        self.assertEqual(out["rounds"][1]["text"], PREPARING + ": Writing the intro")

    def test_a_page_that_loads_already_ready_keeps_the_link_and_does_not_move(self):
        """Adversarial where: opening an old address always throws the human
        onto the new review."""
        out = self.run_script("ready", [self.bar(finished=True, following={"url": "/r/new/abc123"})], 2,
                              finished=True, start_text=READY)
        self.assertEqual(out["rounds"][0]["fetched"], 0)
        self.assertEqual(out["rounds"][1]["href"], "")

    def test_a_next_address_outside_the_service_is_not_followed(self):
        """Adversarial where: a link in the polled page sends the browser to
        another site."""
        for hostile in ("https://example.com/r/x/y", "//example.com/r/x/y", "/other/x/y", "/r/x/y/z"):
            with self.subTest(hostile):
                preparing = self.bar(finished=True, following={"url": None})
                ready = self.bar(finished=True, following={"url": hostile})
                out = self.run_script("preparing", [preparing, ready], 3, finished=True, start_text=PREPARING)
                self.assertTrue(all(r["href"] == "" for r in out["rounds"]))

    def test_a_closed_review_without_changes_does_not_poll_and_an_open_idle_review_does(self):
        """Adversarial where: a finished review polls for nothing, or an open review
        never looks at the service, so an answer taken or a send finished elsewhere
        is not shown until the page reloads."""
        closed = self.run_script("closed", [self.bar(finished=True)], 2, finished=True, start_text="Closed")
        self.assertEqual(closed["rounds"][1]["fetched"], 0)
        idle = self.run_script("open", [self.bar()], 3, start_text="Ready for you")
        self.assertGreaterEqual(idle["rounds"][2]["fetched"], 2)

    def test_a_working_page_goes_back_to_ready_for_you_and_goes_on_looking(self):
        """Adversarial where: the spinner stays after Compass finishes, or the page
        stops looking and never learns of the next answer."""
        working = self.bar(working=True, activity="Reading")
        idle = self.bar()
        out = self.run_script("working", [working, idle], 4, done_off=True, start_text="Compass is working: Reading")
        settled = out["rounds"][2]
        self.assertEqual(settled["state"], "open")
        self.assertEqual(settled["text"], "Ready for you")
        self.assertGreater(out["rounds"][3]["fetched"], settled["fetched"])

    def test_a_page_whose_answer_was_taken_turns_to_ready_for_you_when_compass_is_done(self):
        """Adversarial where: the acting line stays after the done status."""
        acting = self.bar(answer="taken")
        idle = self.bar()
        out = self.run_script("acting", [acting, idle], 4, start_text="Compass took your answer and is acting on it.")
        self.assertEqual(out["rounds"][0]["fetched"], 0, "the first look is planned, not made at load")
        self.assertEqual(out["rounds"][1]["state"], "acting")
        self.assertEqual(out["rounds"][3]["state"], "open")
        self.assertEqual(out["rounds"][3]["text"], "Ready for you")

    def test_a_page_finished_while_it_was_polling_reloads(self):
        """Adversarial where: a review closed during a send leaves the page
        saying working."""
        out = self.run_script("working", [self.bar(working=True), self.bar(finished=True)], 3,
                              done_off=True, start_text="Compass is working on your send.")
        self.assertEqual(out["reloaded"], 1)


class Banner(NextVersion):
    def test_the_bar_escapes_the_address_and_the_text_it_is_given(self):
        """Adversarial where: a quote in the address or markup in Compass's own
        words reaches the page as markup."""
        page = web_module().bar_html(
            "Q?", [{"title": "Plan", "page": None, "verdict": "changes"}], finished=True,
            following={"url": '/r/x"onmouseover="y/z'})
        attributes, text = top_line(page)
        self.assertNotIn('onmouseover="y', attributes + text)
        page = web_module().bar_html(
            "Q?", [{"title": "Plan", "page": None, "verdict": "changes"}], finished=True,
            following={"url": None}, activity="<script>x</script>   a\nb")
        self.assertNotIn("<script>x", page.split("<script>")[0])
        self.assertIn("&lt;script&gt;x&lt;/script&gt; a b", page)

    def test_a_closed_page_without_a_following_says_closed_whatever_the_activity(self):
        """Adversarial where: stray progress on a finished review shows a
        spinner."""
        page = web_module().bar_html("Q?", [{"title": "Plan", "page": None, "verdict": "approved"}],
                                     finished=True, activity="still going")
        attributes, text = top_line(page)
        self.assertEqual(attribute(attributes, "data-state"), "closed")
        self.assertNotIn("still going", text)
