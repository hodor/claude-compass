"""Tests for one browser tab following the human from review to review.

What they pin.

    Live page    A review bar keeps `GET /r/<id>/<token>/live?page=<page id>`
                 open. The service counts the page as live while that request is
                 open and for `LIVE_SECONDS` after it ends.
    Arrival      When a review opens, `web.deliver` posts `/arrive`. A live page
                 whose review is closed, or lists a document the new review
                 lists, is given the new bar's address in its next `live`
                 answer, once. When a page took it, or already shows the review,
                 `deliver` opens no tab; otherwise it opens one.
    Page         The bar script moves its page to the address with
                 `location.replace`, unless "Edit here" text is unsaved: then it
                 stays and shows "A new review is waiting" with a link.

Adversarial themes: a tab opened although a live page took the review, a tab
that is not opened for a page that is gone, a page left on another document's
open review that is moved away from it, a page that moves over the human's
unsaved text, a move delivered twice, and a page that moves in a loop.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_review_web import WebProject, serve_module, web_module  # noqa: E402
from tests.test_review_web_edit_page import HARNESS, RECORD  # noqa: E402
from tests.test_review_serve import NAVIGATION, http_request, post_call  # noqa: E402

PAGE_A = "pageaaaaaa1"
PAGE_B = "pagebbbbbb2"


class FakePage:
    """A review bar in a browser: it keeps the `live` request open for the
    review `rid` and records every answer. After a move the page goes to the new
    address (`after_move` is "go": it loads the new review and polls that one
    under a new page id), stays (`"stay"`: it polls its own review again, as a
    page does that holds unsaved text) or vanishes (`"vanish"`); `polls` ends it
    after that many answers, `polls_after_move` after that many that follow the
    first move."""

    def __init__(self, project, rid, page_id, after_move="go", polls=None, polls_after_move=None):
        self.project = project
        self.rid = rid
        self.page_id = page_id
        self.after_move = after_move
        self.polls = polls
        self.polls_after_move = polls_after_move
        self.answers = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        project.addCleanup(self.end)

    def run(self):
        while not self.stop.is_set() and not self.has_enough():
            path = f"/r/{self.rid}/{self.project.token(self.rid)}/live?page={self.page_id}"
            try:
                status, _, body = http_request(self.project.service.port, "GET", path)
            except OSError:
                return
            if status != 200:
                return
            move = json.loads(body)["move"]
            if move is not None:
                # The move names the `go` route of the page's review; the bar it leads to is kept.
                status, headers, _ = http_request(self.project.service.port, "GET", move, headers=NAVIGATION)
                move = headers["location"] if status == 303 else f"{status} {move}"
            self.answers.append(move)
            if move is not None and self.after_move == "vanish":
                return
            if move is not None and self.after_move == "go":
                self.rid = move.split("/")[2]
                self.page_id += "x"

    def has_enough(self):
        if self.polls is not None and len(self.answers) >= self.polls:
            return True
        moved = [at for at, answer in enumerate(self.answers) if answer is not None]
        return self.polls_after_move is not None and bool(moved) and len(self.answers) > moved[0] + self.polls_after_move

    def collect_moves(self):
        return [answer for answer in self.answers if answer is not None]

    def end(self):
        self.stop.set()
        self.thread.join(5)


class Following(WebProject):
    def setUp(self):
        super().setUp()
        for name, value in (("HOLD_SECONDS", 0.6), ("LIVE_SECONDS", 1.0)):
            patcher = mock.patch.object(serve_module(), name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def open_live_page(self, rid, page_id, **options):
        """A fake page on review `rid`, once the service has seen it."""
        page = FakePage(self, rid, page_id, **options)
        self.wait_until(lambda: page_id in self.service.viewers)
        return page

    def wait_until(self, check, seconds=10):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if check():
                return
            time.sleep(0.02)
        self.fail("the condition did not come true")

    def close_review(self, rid):
        self.answer_questions(reviewlib.read_json(reviewlib.review_dir(self.vault) / f"{rid}.request.json"))
        status, answer = self.route("done", {}, rid=rid)
        self.assertEqual(status, 200, answer)

    def address_of(self, rid):
        return f"/r/{rid}/{self.token(rid)}"

    def test_a_review_for_the_same_document_goes_to_the_live_page_and_opens_no_tab(self):
        """Adversarial where: deliver opens a tab although a live page of the
        project shows the same document, so each review costs a new tab."""
        first = self.start(self.doc, self.page)["id"]
        self.assertEqual(len(self.browser), 1)
        page = self.open_live_page(first, PAGE_A)
        second = self.send(str(self.doc), str(self.page))["id"]
        self.wait_until(lambda: page.collect_moves())
        self.assertEqual(page.collect_moves(), [self.address_of(second)])
        self.assertEqual(len(self.browser), 1, self.browser)

    def test_the_poll_answer_carries_the_address_once_and_then_nothing(self):
        """Adversarial where: the address is delivered to the same page on every
        poll, so a page that stays on its review is told again and again."""
        first = self.start(self.doc, self.page)["id"]
        page = self.open_live_page(first, PAGE_A, after_move="stay", polls_after_move=2)
        self.close_review(first)
        second = self.send(str(self.doc), str(self.page))["id"]
        page.thread.join(20)
        self.assertFalse(page.thread.is_alive(), "the page did not get its two answers after the move")
        self.assertEqual(page.collect_moves(), [self.address_of(second)])

    def test_a_page_with_no_poll_for_longer_than_the_live_window_counts_as_gone(self):
        """Adversarial where: a page that was closed minutes ago is counted as
        live, so the review reaches no browser."""
        first = self.start(self.doc, self.page)["id"]
        page = self.open_live_page(first, PAGE_A, polls=1)
        page.thread.join(10)
        time.sleep(serve_module().LIVE_SECONDS + 0.4)
        self.send(str(self.doc), str(self.page))
        self.assertEqual(len(self.browser), 2, self.browser)
        self.assertEqual(page.collect_moves(), [])

    def test_a_page_that_never_takes_the_address_does_not_stop_the_tab_opening(self):
        """Adversarial where: the page was live when told but is gone before it
        polls again, and deliver counts it as moved."""
        first = self.start(self.doc, self.page)["id"]
        self.open_live_page(first, PAGE_A, polls=1).thread.join(10)
        with mock.patch.object(serve_module(), "MOVE_WAIT_SECONDS", 0.2):
            self.service.viewers[PAGE_A]["beat"] = time.monotonic() + 30
            self.send(str(self.doc), str(self.page))
        self.assertEqual(len(self.browser), 2, self.browser)

    def test_a_page_on_another_documents_open_review_is_left_where_it_is(self):
        """Adversarial where: every live page is moved to every new review, so a
        review the human is still reading is taken away."""
        first = self.start(self.doc, self.page)["id"]
        page = self.open_live_page(first, PAGE_A, after_move="stay", polls=2)
        self.send(str(self.spec2))
        page.thread.join(10)
        self.assertEqual(page.collect_moves(), [])
        self.assertEqual(len(self.browser), 2, self.browser)

    def test_a_page_left_on_a_closed_review_moves_to_the_next_review_of_any_document(self):
        """Adversarial where: a page on a finished review stays there, so the
        next review needs a new tab."""
        first = self.start(self.doc, self.page)["id"]
        page = self.open_live_page(first, PAGE_A)
        self.close_review(first)
        second = self.send(str(self.spec2))["id"]
        self.wait_until(lambda: page.collect_moves())
        self.assertEqual(page.collect_moves(), [self.address_of(second)])
        self.assertEqual(len(self.browser), 1, self.browser)

    def test_two_live_pages_are_each_told_once_and_the_review_is_not_opened_again(self):
        """Adversarial where: a second page is not told, a page is told twice, or
        pages that moved are told to move again so they loop."""
        first = self.start(self.doc, self.page)["id"]
        left = self.open_live_page(first, PAGE_A)
        right = self.open_live_page(first, PAGE_B)
        self.close_review(first)
        second = self.send(str(self.doc), str(self.page))["id"]
        self.assertEqual((left.collect_moves(), right.collect_moves()), ([self.address_of(second)], [self.address_of(second)]))
        self.assertEqual(len(self.browser), 1, self.browser)
        third = self.send(str(self.doc), str(self.page))["id"]
        self.assertEqual((left.collect_moves(), right.collect_moves()),
                         ([self.address_of(second), self.address_of(third)],) * 2)
        self.assertEqual(len(self.browser), 1, self.browser)
        time.sleep(serve_module().HOLD_SECONDS * 2)
        self.assertEqual(len(left.collect_moves()) + len(right.collect_moves()), 4)

    def test_a_page_that_takes_the_address_and_vanishes_does_not_stop_the_tab_opening(self):
        """Adversarial where: a page that was closed in the moment it was told
        counts as moved, so the review reaches no browser."""
        first = self.start(self.doc, self.page)["id"]
        self.close_review(first)
        page = self.open_live_page(first, PAGE_A, after_move="vanish")
        with mock.patch.object(serve_module(), "MOVE_WAIT_SECONDS", 0.5):
            self.send(str(self.doc), str(self.page))
        self.assertEqual(len(page.collect_moves()), 1)
        self.assertEqual(len(self.browser), 2, self.browser)

    def test_a_page_whose_review_was_withdrawn_is_still_live_and_gets_the_move(self):
        """Adversarial where: the live request of a page whose review file is gone
        is answered 404, so the page never beats, the new review finds no page and
        opens a second tab while the old one is stranded."""
        first = self.start(self.doc, self.page)["id"]
        page = self.open_live_page(first, PAGE_A)
        self.assertTrue(reviewlib.cancel(self.vault, first))
        self.wait_until(lambda: len(page.answers) >= 1)
        self.assertFalse(page.thread.is_alive() and page.answers[-1] is not None)
        second = self.send(str(self.doc), str(self.page))["id"]
        self.wait_until(lambda: page.collect_moves())
        self.assertEqual(page.collect_moves(), [self.address_of(second)])
        self.assertEqual(len(self.browser), 1, self.browser)

    def test_a_review_sent_while_a_page_is_between_two_reviews_is_queued_for_it(self):
        """Adversarial where: the service forgets a page the moment it hands out
        a move, so a review sent before the page loads its new review sees no page
        and opens a second tab; or the newer address is lost and the page ends on
        the older review."""
        first = self.start(self.doc, self.page)["id"]
        self.close_review(first)
        slow = mock.patch.object(serve_module(), "LIVE_SECONDS", 8)
        slow.start()
        self.addCleanup(slow.stop)
        page = self.open_live_page(first, PAGE_A, after_move="vanish")
        with mock.patch.object(web_module(), "deliver", lambda context, request_path: None):
            second = self.send(str(self.doc), str(self.page))["id"]
            results = {}
            offer = threading.Thread(target=lambda: results.update(second=self.service.arrive(second)))
            offer.start()
            self.wait_until(lambda: page.collect_moves())
            third = self.send(str(self.doc), str(self.page))["id"]
        landed = []

        def land():
            self.wait_until(lambda: self.service.viewers[PAGE_A]["move"] is not None)
            landed.append(self.service.beat("pagenewxx01", second))
            landed.append(self.service.beat("pagenewxx02", third))

        lander = threading.Thread(target=land)
        lander.start()
        results["third"] = self.service.arrive(third)
        offer.join(20)
        lander.join(20)
        self.assertEqual(landed, [self.address_of(third), None])
        self.assertEqual(results, {"second": (1, 0), "third": (1, 0)})
        self.assertEqual(len(self.browser), 1, self.browser)

    def test_a_page_that_stays_on_its_review_counts_as_having_the_address(self):
        """Adversarial where: a page that holds unsaved text and shows a link
        counts as lost, so a second tab opens beside the link."""
        first = self.start(self.doc, self.page)["id"]
        self.close_review(first)
        page = self.open_live_page(first, PAGE_A, after_move="stay")
        self.send(str(self.doc), str(self.page))
        self.assertEqual(len(page.collect_moves()), 1)
        self.assertEqual(len(self.browser), 1, self.browser)

    def test_a_request_file_that_cannot_be_read_yet_does_not_move_the_page_off_an_open_review(self):
        """Adversarial where: a request caught half written reads as a gone
        review, and its page is moved off a review the human is still on."""
        first = self.start(self.doc, self.page)["id"]
        page = self.open_live_page(first, PAGE_A, after_move="stay", polls=2)
        path = reviewlib.review_dir(self.vault) / f"{first}.request.json"
        whole = path.read_text(encoding="utf-8")
        path.write_text(whole[:10], encoding="utf-8")
        try:
            self.assertFalse(self.service.leaves_for(first, {"specs/other.md"}))
        finally:
            path.write_text(whole, encoding="utf-8")
        page.thread.join(10)

    def test_an_open_live_request_keeps_the_service_busy_until_the_page_goes(self):
        """Adversarial where: a service with only a tab on a finished review
        counts as idle and stops, so the next review finds no live page."""
        first = self.start(self.doc, self.page)["id"]
        self.close_review(first)
        page = self.open_live_page(first, PAGE_A)
        self.assertTrue(self.service.is_busy())
        page.end()
        self.wait_until(lambda: not self.service.is_busy())

    def test_a_review_a_page_already_shows_is_not_opened_again(self):
        """Adversarial where: delivering the review a page shows opens a second
        tab on it."""
        first = self.start(self.doc, self.page)["id"]
        page = self.open_live_page(first, PAGE_A, after_move="stay", polls=2)
        self.assertEqual(serve_module().arrive(self.read_service_info(), first), 1)
        page.thread.join(10)
        self.assertEqual(page.collect_moves(), [])

    def test_the_live_route_needs_the_review_token_and_a_page_id(self):
        """Adversarial where: any caller can register as a page, or a page id
        that is not letters and digits is kept."""
        first = self.start(self.doc, self.page)["id"]
        port = self.service.port
        for label, path, want in (
            ("wrong token", f"/r/{first}/{'0' * 64}/live?page={PAGE_A}", 403),
            ("no page", f"/r/{first}/{self.token(first)}/live", 400),
            ("odd page", f"/r/{first}/{self.token(first)}/live?page=a/b..c", 400),
            ("short page", f"/r/{first}/{self.token(first)}/live?page=abc", 400),
        ):
            with self.subTest(label):
                self.assertEqual(http_request(port, "GET", path)[0], want)
        self.assertEqual(self.service.viewers, {})

    def test_arrive_needs_the_secret(self):
        """Adversarial where: a page of the browser can announce a review."""
        first = self.start(self.doc, self.page)["id"]
        port = self.service.port
        status, _, _ = post_call(port, "w" * 43, "arrive", {"review": first})
        self.assertEqual(status, 403)
        status, _, _ = post_call(port, self.secret(), "arrive", {"review": 5})
        self.assertEqual(status, 400)
        status, _, _ = post_call(port, self.secret(), "arrive", {"review": "no-such"})
        self.assertEqual(status, 404)

    def read_service_info(self):
        return {"port": self.service.port, "secret": self.secret()}


FOLLOW_HARNESS = r"""
const vm = require("vm");
const script = require("fs").readFileSync(process.argv[2], "utf8");
const scenario = JSON.parse(process.argv[3]);

function El() { this.attrs = {}; this.children = []; this.textContent = ""; }
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.appendChild = function (c) { this.children.push(c); };
El.prototype.getElementsByTagName = function (t) { return this.children.filter((c) => c.tag === t); };
const created = [];
const document = {
  body: { insertBefore(el) { created.push(el); }, firstChild: null },
  createElement(tag) { const e = new El(); e.tag = tag; return e; },
  createTextNode(text) { const e = new El(); e.tag = "#text"; e.textContent = text; return e; },
};
const urls = [];
const slots = Object.assign({}, scenario.storage);
const sessionStorage = {
  getItem: (k) => (k in slots ? slots[k] : null),
  setItem: (k, v) => { slots[k] = String(v); },
  removeItem: (k) => { delete slots[k]; },
};
const left = [];
const timers = [];
const replaced = [];
let unsaved = scenario.unsaved;
const answers = scenario.answers.slice();
function fetch(url) {
  urls.push(url);
  const next = answers.shift();
  if (next === undefined) return new Promise(() => {});
  return Promise.resolve({ ok: next.ok !== false, json: () => Promise.resolve(next.body) });
}
let clock = 0;
const Clock = { now: () => (clock += scenario.step || 0) };
const window = { compassUnsaved: () => unsaved,
  addEventListener(kind, fn) { if (kind === "pagehide") left.push(fn); } };
vm.runInNewContext(script, {
  window, document, fetch, sessionStorage, Promise, JSON, Math, RegExp, Array, Object, String, Date: Clock,
  location: { pathname: scenario.path || "/r/abc/" + "0".repeat(64) + "/", replace(a) { replaced.push(a); } },
  setTimeout(fn, ms) { timers.push({ fn, ms }); },
});
const tick = () => new Promise((r) => setImmediate(r));
(async function () {
  const log = [];
  for (let step = 0; step < scenario.rounds; step++) {
    for (let i = 0; i < 8; i++) await tick();
    log.push({ urls: urls.length, delays: timers.map((t) => t.ms), replaced: replaced.slice(),
      notices: created.length,
      link: created.length ? created[0].getElementsByTagName("a")[0].attrs : null,
      words: created.length ? created[0].children[0].textContent : null });
    if (scenario.unsavedAfter === step) unsaved = false;
    const due = timers.shift();
    if (due) due.fn();
  }
  if (scenario.leave) left.forEach((fn) => fn());
  console.log(JSON.stringify({ log, urls, storage: slots }));
})();
"""

ADDRESS = "/r/next/" + "a" * 64


class PageScript(WebProject):
    def run_follow(self, scenario):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        script = self.base / "follow.js"
        harness = self.base / "follow-harness.js"
        script.write_text(web_module().FOLLOW_SCRIPT, encoding="utf-8")
        harness.write_text(FOLLOW_HARNESS, encoding="utf-8")
        done = subprocess.run([node, str(harness), str(script), json.dumps(scenario)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_the_bar_carries_the_script_once_in_its_own_script_tag(self):
        """Adversarial where: the bar has no follow script, carries it twice, or
        in a second script tag."""
        page = web_module().bar_html("Ship it?", [{"title": "A", "page": None, "verdict": None, "rel": "a.md"}])
        self.assertEqual(page.count(web_module().FOLLOW_SCRIPT), 1)
        self.assertEqual(page.count("<script"), 1)

    def test_a_move_with_nothing_unsaved_replaces_the_page_and_names_the_page_in_the_request(self):
        """Adversarial where: the page opens the address as a new entry, never
        moves, or sends a page id that is not the one the service accepts."""
        got = self.run_follow({"unsaved": False, "rounds": 1, "answers": [{"body": {"move": ADDRESS}}]})
        self.assertEqual(got["log"][0]["replaced"], [ADDRESS])
        self.assertRegex(got["urls"][0], r"^/r/abc/0{64}/live\?page=[a-z0-9]{20}$")

    def test_a_move_over_unsaved_text_stays_shows_a_link_and_does_not_move_later(self):
        """Adversarial where: the page moves over the human's unsaved text, shows
        no way to the new review, or moves once the poll comes round again."""
        got = self.run_follow({"unsaved": True, "rounds": 3, "answers": [{"body": {"move": ADDRESS}}, {"body": {"move": None}}]})
        first = got["log"][0]
        self.assertEqual(first["replaced"], [])
        self.assertEqual(first["notices"], 1)
        self.assertEqual(first["words"], web_module().WAITING_WORDS)
        self.assertEqual(first["link"]["href"], ADDRESS)
        self.assertEqual(got["log"][-1]["replaced"], [])
        self.assertEqual(got["log"][-1]["notices"], 1)

    def test_the_poll_goes_on_after_every_answer_and_waits_after_a_failure(self):
        """Adversarial where: the poll stops after one answer, hammers the
        service after a failure, or never asks again after an error."""
        got = self.run_follow({"unsaved": False, "rounds": 3, "answers": [{"body": {"move": None}}, {"ok": False, "body": {}}]})
        self.assertEqual(got["log"][0]["delays"], [250])
        self.assertEqual(got["log"][1]["urls"], 2)
        self.assertEqual(got["log"][1]["delays"], [1000])
        self.assertEqual(got["log"][2]["urls"], 3)

    def test_a_held_request_that_ends_is_asked_again_at_once_so_a_hidden_tab_keeps_polling(self):
        """Adversarial where: the next request waits on a timer, which a hidden
        tab runs about once a minute, so the page drops out of the live set."""
        got = self.run_follow({"unsaved": False, "step": 20000, "rounds": 2, "answers": [{"body": {"move": None}}]})
        self.assertEqual(got["log"][0]["urls"], 2)
        self.assertEqual(got["log"][0]["delays"], [])

    def test_a_move_through_the_go_route_is_followed(self):
        """Adversarial where: the script takes only a bar's own address, so no
        page follows a move."""
        address = f"/r/abc/{'0' * 64}?go=20260101T000000-aaaaaa"
        got = self.run_follow({"unsaved": False, "rounds": 1, "answers": [{"body": {"move": address}}]})
        self.assertEqual(got["log"][0]["replaced"], [address])

    def test_an_address_that_is_not_a_review_bar_is_not_followed(self):
        """Adversarial where: the page moves to whatever address the answer
        names."""
        for address in ("https://example.test/", "//example.test/x", "/ping", "javascript:1"):
            with self.subTest(address):
                got = self.run_follow({"unsaved": False, "rounds": 1, "answers": [{"body": {"move": address}}]})
                self.assertEqual(got["log"][0]["replaced"], [])

    def test_a_bar_that_reloads_while_a_move_is_offered_still_arrives_at_the_new_review(self):
        """Adversarial where: the loaded page asks under a new id, so the move
        queued for the tab is never handed to it and a second tab opens."""
        first = self.start(self.doc, self.page)["id"]
        path = f"/r/{first}/{self.token(first)}"
        before = self.run_follow({"unsaved": False, "rounds": 1, "answers": [], "path": path, "leave": True})
        held = before["urls"][0]
        page_id = held.split("page=")[1]
        for name, value in (("HOLD_SECONDS", 0.2), ("LIVE_SECONDS", 20.0)):
            patcher = mock.patch.object(serve_module(), name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.assertEqual(http_request(self.service.port, "GET", held)[0], 200)
        answers = []

        def reload_page():
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not self.is_move_queued(page_id):
                time.sleep(0.02)
            after = self.run_follow({"unsaved": False, "rounds": 1, "answers": [], "path": path,
                                     "storage": before["storage"]})
            move = json.loads(http_request(self.service.port, "GET", after["urls"][0])[2])["move"]
            answers.append(move)
            if move is not None:
                landed = http_request(self.service.port, "GET", move, headers=NAVIGATION)[1]["location"]
                answers.append(landed)
                http_request(self.service.port, "GET", f"{landed}/live?page={PAGE_B}")

        reload = threading.Thread(target=reload_page, daemon=True)
        reload.start()
        second = self.send(str(self.doc), str(self.page))["id"]
        reload.join(60)
        self.assertEqual(answers, [f"{path}?go={second}", f"/r/{second}/{self.token(second)}"])
        self.assertEqual(len(self.browser), 1, self.browser)

    def is_move_queued(self, page_id):
        viewer = self.service.viewers.get(page_id)
        return viewer is not None and viewer["move"] is not None

    def test_the_bar_script_reports_unsaved_edit_text_to_the_follow_script(self):
        """Adversarial where: the follow script cannot see Edit here text, so a
        move replaces the page over it."""
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        harness_text = HARNESS.replace(
            "vm.runInNewContext(script, {\n  document,",
            "const window = {};\nvm.runInNewContext(script, {\n  window, document,",
        ).replace(
            "return { text: box.value,",
            "return { unsaved: window.compassUnsaved(), text: box.value,",
        )
        self.assertIn("const window = {};", harness_text)
        script = self.base / "bar.js"
        harness = self.base / "harness.js"
        script.write_text(web_module().BAR_SCRIPT, encoding="utf-8")
        harness.write_text(harness_text, encoding="utf-8")
        steps = [
            {"click": "edit", "reply": RECORD},
            {"click": "close-record", "type": "typed, never saved"},
            {"click": "reload-record", "reply": RECORD},
        ]
        done = subprocess.run([node, str(harness), str(script), json.dumps({"steps": steps})],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        log = json.loads(done.stdout)
        self.assertEqual([entry["look"]["unsaved"] for entry in log], [False, True, False])
