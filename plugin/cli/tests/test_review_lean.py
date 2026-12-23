"""Tests for what a waiting review service, waiter and bar cost.

What they pin.

    FolderWatch       a wait names the files changed in any watched folder, ends
                      on its timeout and on close, and takes folders added while
                      another thread waits.
    idle              a service with nothing to do stays asleep in one poll with
                      no timer.
    push              a page's open request is answered by a change of its review
                      or of the waiting list, and by nothing else.
    ports             a project keeps its port across restarts, so a review
                      address still answers, and no other project takes it.
    code watcher      files whose size and time stand still are not read.
    index             reviews are not read while no file changes, and the waiting
                      list reads no closed or answered review.
    waiter            `review --wait` looks again when a file changes, not on a
                      clock.
    bar script        nothing is scheduled or read while the tab is hidden; a
                      return to the tab looks again; the waiting list is patched
                      from what the service says.
    screenshots       a command that used the shared browser ends it when it
                      ends.
"""

import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dirwatch  # noqa: E402
import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
import shotlib  # noqa: E402
from commands import review  # noqa: E402
from compassapi import shot  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.test_review_serve import free_start_port, http_request, stop_service  # noqa: E402

NODE = shutil.which("node")


def wait_for(condition, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.vault = self.base / ".compass"
        self.reviews = reviewlib.review_dir(self.vault)
        self.reviews.mkdir(parents=True)

    def request(self, rid, **extra):
        path = self.reviews / f"{rid}.request.json"
        body = {"id": rid, "surface": "web", "file": "specs/a.md", "title": rid, "revisable": True}
        body.update(extra)
        path.write_text(json.dumps(body), encoding="utf-8")
        return path

    def count_calls(self, module, name):
        calls = []
        real = getattr(module, name)

        def counted(*args, **kwargs):
            calls.append(args)
            return real(*args, **kwargs)

        patch = mock.patch.object(module, name, counted)
        patch.start()
        self.addCleanup(patch.stop)
        return calls


class Watch(Folder):
    def watch(self):
        watch = dirwatch.FolderWatch()
        self.addCleanup(watch.close)
        self.assertTrue(watch.add(self.reviews))
        return watch

    def names(self, watch, wanted, seconds=10.0):
        found = set()
        deadline = time.monotonic() + seconds
        while wanted - found and time.monotonic() < deadline:
            found |= {name for _, name in watch.wait(max(0, deadline - time.monotonic()))}
        return found

    def test_a_folder_that_stands_still_names_nothing_after_the_timeout(self):
        watch = self.watch()
        began = time.monotonic()
        self.assertEqual(watch.wait(0.3), [])
        self.assertGreaterEqual(time.monotonic() - began, 0.25)

    def test_a_new_file_and_a_renamed_one_are_named(self):
        watch = self.watch()
        (self.reviews / "one.tmp").write_text("x", encoding="utf-8")
        os.replace(self.reviews / "one.tmp", self.reviews / "one")
        self.assertIn("one", self.names(watch, {"one"}))

    def test_a_folder_added_while_a_thread_waits_is_watched(self):
        watch = self.watch()
        other = self.base / "other"
        other.mkdir()
        found = []
        thread = threading.Thread(target=lambda: found.extend(watch.wait(10)), daemon=True)
        thread.start()
        time.sleep(0.2)
        self.assertTrue(watch.add(other))
        (other / "two").write_text("x", encoding="utf-8")
        thread.join(10)
        self.assertIn((dirwatch.folder_key(other), "two"), found)

    def test_close_releases_a_waiting_thread(self):
        watch = self.watch()
        ended = []
        thread = threading.Thread(target=lambda: ended.append(watch.wait(None)), daemon=True)
        thread.start()
        time.sleep(0.2)
        watch.close()
        thread.join(5)
        self.assertEqual(ended, [[]])

    def test_the_listing_fallback_names_a_change(self):
        with mock.patch.object(dirwatch, "_open_watch", dirwatch._ListingWatch), \
                mock.patch.object(dirwatch, "FALLBACK_SECONDS", 0.05):
            watch = self.watch()
            self.assertEqual(watch.wait(0.15), [])
            (self.reviews / "one").write_text("x", encoding="utf-8")
            self.assertIn("one", self.names(watch, {"one"}))


    def test_a_folder_removed_and_made_again_is_heard_once_it_is_added_again(self):
        watch = self.watch()
        other = self.base / "other"
        other.mkdir()
        self.assertTrue(watch.add(other))
        other.rmdir()
        self.assertEqual(self.names(watch, {None}), {None})
        other.mkdir()
        self.assertTrue(watch.add(other))
        (other / "three").write_text("x", encoding="utf-8")
        self.assertIn("three", self.names(watch, {"three"}))

    def test_a_folder_under_a_watched_tree_is_named_and_leaves_its_parent_free_to_rename(self):
        root = self.base / "root"
        (root / "specs" / "deep").mkdir(parents=True)
        watch = dirwatch.FolderWatch()
        self.addCleanup(watch.close)
        self.assertTrue(watch.add(root, tree=True))
        self.assertTrue(watch.add(root / "specs" / "deep"))
        (root / "specs" / "deep" / "page").write_text("x", encoding="utf-8")
        self.assertIn("page", self.names(watch, {"page"}))
        os.replace(root / "specs", root / "moved")


class Served(Folder):
    def serve(self, idle_seconds=None):
        first = free_start_port(1)
        patch = mock.patch.dict(os.environ, {"COMPASS_HOME": str(self.base / "home")})
        patch.start()
        self.addCleanup(patch.stop)
        service = reviewserve.Service(self.vault, port=first, idle_seconds=idle_seconds)
        service.start()
        self.addCleanup(stop_service, service)
        time.sleep(0.3)
        return service

    def record_request(self, rid, **extra):
        record = self.vault / "specs" / "a.md"
        record.parent.mkdir(exist_ok=True)
        record.write_text("# A\n", encoding="utf-8")
        return self.request(rid, **extra)

    def live(self, service, rid, query):
        address = f"{service.bar_address(rid)}/live?page=abcdefgh12{query}"
        found = []
        thread = threading.Thread(target=lambda: found.append(http_request(service.port, "GET", address)),
                                  daemon=True)
        thread.start()
        return thread, found


class Idle(Served):
    def test_a_service_with_nothing_to_do_does_not_wake(self):
        for idle_seconds in (None, 3600):
            with self.subTest(idle_seconds=idle_seconds):
                self.record_request("20260101T000000-aaaaaa")
                service = self.serve(idle_seconds)
                self.assertIsNone(service.httpd._next_wait())
                polls = []
                real = service.httpd.poller.poll
                service.httpd.poller.poll = lambda timeout: polls.append(timeout) or real(timeout)
                time.sleep(1.5)
                self.assertEqual(polls, [])
                service.stop()

    def test_a_service_with_no_open_review_and_no_page_stops_after_its_idle_time(self):
        service = self.serve(idle_seconds=0.5)
        self.assertTrue(wait_for(lambda: service.stopped))


class Push(Served):
    RID, OTHER = "20260101T000000-aaaaaa", "20260101T000001-bbbbbb"

    def test_a_new_review_answers_the_open_request_with_the_difference_of_the_waiting_list(self):
        self.record_request(self.RID)
        service = self.serve()
        seen = service.index().version
        thread, found = self.live(service, self.RID, f"&seen={seen}&at={service.bar_mark(self.RID)}")
        time.sleep(0.5)
        self.assertEqual(found, [])
        self.record_request(self.OTHER, title="The second", file="specs/b.md")
        thread.join(10)
        news = json.loads(found[0][2])["waiting"]
        self.assertEqual(news["add"], [[self.OTHER, "The second"]])
        self.assertGreater(news["seen"], seen)

    def test_a_verdict_answers_the_open_request_with_the_new_mark_of_its_review(self):
        path = self.record_request(self.RID)
        service = self.serve()
        mark = service.bar_mark(self.RID)
        thread, found = self.live(service, self.RID, f"&seen={service.index().version}&at={mark}")
        time.sleep(0.5)
        self.assertEqual(found, [])
        reviewlib.closed_path(path).write_bytes(b"")
        thread.join(10)
        self.assertNotEqual(json.loads(found[0][2])["changed"], mark)

    def test_a_review_first_seen_while_serving_a_request_still_reaches_the_open_pages(self):
        self.record_request(self.RID)
        service = self.serve()
        thread, found = self.live(service, self.RID, f"&seen={service.index().version}")
        time.sleep(0.3)
        with mock.patch.object(service, "on_files", lambda changes: None):
            self.record_request(self.OTHER, title="The second", file="specs/b.md")
            time.sleep(0.3)
            status = http_request(service.port, "GET", service.bar_address(self.RID))[0]
        self.assertEqual(status, 200)
        thread.join(10)
        self.assertEqual(json.loads(found[0][2])["waiting"]["add"][0][1], "The second")


class Ports(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        first = free_start_port(6)
        patch = mock.patch.dict(os.environ, {reviewserve.PORT_VARIABLE: str(first),
                                             "COMPASS_HOME": str(self.base / "home")})
        patch.start()
        self.addCleanup(patch.stop)
        self.first = first

    def start(self, name):
        vault = self.base / name / ".compass"
        vault.mkdir(parents=True, exist_ok=True)
        service = reviewserve.Service(vault, idle_seconds=None)
        service.start()
        self.addCleanup(service.stop)
        return service

    def get_bar(self, port, secret, rid):
        return http_request(port, "GET", f"/r/{rid}/{reviewserve.token_for(secret, rid)}")[0]

    def test_a_review_address_still_answers_after_the_service_restarts_beside_another_project(self):
        garden = self.start("garden")
        port, secret = garden.port, garden.secret
        rid = "20260101T000000-aaaaaa"
        record = garden.vault / "specs" / "a.md"
        record.parent.mkdir()
        record.write_text("# A\n", encoding="utf-8")
        request = reviewlib.review_dir(garden.vault) / f"{rid}.request.json"
        request.write_text(json.dumps({"id": rid, "surface": "web", "file": "specs/a.md", "title": "A"}),
                           encoding="utf-8")
        self.assertEqual(self.get_bar(port, secret, rid), 200)
        garden.stop()
        orchard = self.start("orchard")
        self.assertNotEqual(orchard.port, port)
        again = self.start("garden")
        self.assertEqual(again.port, port)
        self.assertEqual(self.get_bar(port, secret, rid), 200)

    def test_a_project_keeps_its_port_when_a_lower_one_is_free(self):
        first = self.start("garden")
        second = self.start("orchard")
        port = second.port
        self.assertGreater(port, first.port)
        first.stop()
        second.stop()
        self.assertEqual(self.start("orchard").port, port)


class CodeWatch(Folder):
    def test_files_that_stand_still_are_not_read(self):
        code = self.base / "code.js"
        code.write_text("one\n", encoding="utf-8")
        service = reviewserve.Service(self.vault, port=free_start_port(1), idle_seconds=None)
        service.start()
        self.addCleanup(stop_service, service)
        baseline = reviewserve.read_code_signature([code])
        reads = self.count_calls(reviewserve, "read_code_signature")
        restarts = []
        service.watch_code([code], interval=0.02, restart=lambda: restarts.append(1), baseline=baseline)
        time.sleep(0.5)
        self.assertLessEqual(len(reads), 1)
        self.assertEqual(restarts, [])
        code.write_text("two two\n", encoding="utf-8")
        self.assertTrue(wait_for(lambda: restarts))


class Reading(Folder):
    def test_an_idle_service_does_not_read_the_reviews_again_while_no_file_changes(self):
        for i in range(5):
            rid = f"20260101T00000{i}-aaaaaa"
            self.request(rid)
            (self.reviews / f"{rid}.closed").write_bytes(b"")
        service = reviewserve.Service(self.vault, idle_seconds=None)
        self.assertFalse(service.is_busy())
        reads = self.count_calls(reviewlib, "read_json")
        waited = self.count_calls(reviewlib, "read_released_json")
        for _ in range(10):
            self.assertFalse(service.is_busy())
        self.assertEqual((reads, waited), ([], []))
        time.sleep(0.05)
        self.request("20260101T000009-bbbbbb")
        self.assertTrue(service.is_busy())
        self.assertEqual((len(reads), len(waited)), (0, 1))

    def test_the_waiting_list_reads_no_closed_or_answered_review(self):
        self.request("20260101T000000-aaaaaa")
        (self.reviews / "20260101T000000-aaaaaa.closed").write_bytes(b"")
        self.request("20260101T000001-bbbbbb")
        (self.reviews / "20260101T000001-bbbbbb.verdict.json").write_text("{}", encoding="utf-8")
        self.request("20260101T000002-cccccc")
        states = self.count_calls(reviewlib, "review_state")
        found = reviewlib.list_waiting_reviews(self.vault)
        self.assertEqual([w["id"] for w in found], ["20260101T000002-cccccc"])
        self.assertEqual(len(states), 1)


class Waiter(Folder):
    def test_the_waiter_looks_again_on_a_change_and_not_on_a_clock(self):
        path = self.request("20260101T000000-aaaaaa")
        request = reviewlib.read_json(path)
        looks = self.count_calls(review.reviewlib, "is_closed")
        with mock.patch.object(review, "_hand_on", lambda *a: False), \
                mock.patch.object(review, "_hand_send", lambda *a: False), \
                mock.patch("sys.stdout"):
            done = []
            thread = threading.Thread(target=lambda: done.append(
                review._wait(request, path, [], 30, self.base, self.vault, self.base, mock.Mock())), daemon=True)
            thread.start()
            time.sleep(1.5)
            self.assertEqual(len(looks), 1)
            path.unlink()
            thread.join(10)
        self.assertEqual(done, [1])


BAR_HARNESS = r"""
const cfg = JSON.parse(require("fs").readFileSync(0, "utf8"));
const listeners = {};
const timers = [];
let fetches = 0;
function element(tag) {
  return {
    tag, children: [], attributes: {}, parentNode: null, hidden: false, own: "",
    appendChild(c) { c.parentNode = this; this.children.push(c); return c; },
    onclick: null,
    insertBefore(c, before) { c.parentNode = this; const at = before ? this.children.indexOf(before) : this.children.length; this.children.splice(at, 0, c); return c; },
    removeChild(c) { this.children.splice(this.children.indexOf(c), 1); return c; },
    get firstChild() { return this.children[0] || null; },
    set textContent(v) { this.own = v; this.children = []; },
    get textContent() { return this.own + this.children.map((c) => c.textContent).join(""); },
    setAttribute(k, v) { this.attributes[k] = v; },
    getAttribute(k) { return this.attributes[k] === undefined ? null : this.attributes[k]; },
    getElementsByTagName(t) { const found = []; for (const c of this.children) { if (c.tag === t) found.push(c); found.push(...c.getElementsByTagName(t)); } return found; },
  };
}
const list = element("nav");
if (cfg.pushed) list.setAttribute("data-at", "0123456789abcdef");
if (cfg.own) list.setAttribute("data-own", "1");
const done = { disabled: true, addEventListener() {}, getAttribute() { return null; } };
global.location = { pathname: "/r/abc/tok", reload() {} };
global.window = global;
global.document = {
  hidden: cfg.hidden,
  addEventListener(kind, fn) { listeners[kind] = fn; },
  querySelector(s) { return s === "[data-action=done]" ? done : s === ".waiting-on-you" ? list : null; },
  querySelectorAll() { return []; },
  getElementById() { return null; },
  body: { hasAttribute() { return false; } },
  createElement: element,
  title: "Review",
};
global.fetch = () => { fetches += 1; return Promise.resolve({ text: () => Promise.resolve(
  (cfg.copies && cfg.copies[Math.min(fetches, cfg.copies.length) - 1]) ||
  '<nav class="waiting-on-you" data-count="1" x><a>one</a></nav><button data-action=done disabled>Done</button>'),
  json: () => Promise.resolve({ items: cfg.more || [], count: cfg.total || 0 }) }); };
global.setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
new Function(cfg.script)();
(async () => {
  const log = [];
  const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
  const run = async (rounds) => { for (let r = 0; r < rounds; r++) { await flush(); timers.splice(0).forEach((t) => t.fn()); } await flush(); };
  const note = async () => { const more = list.getElementsByTagName("button")[0];
    log.push({ fetches, scheduled: timers.length, title: document.title, more: !!more && !more.hidden,
    links: list.getElementsByTagName("a").map((a) => [a.getAttribute("href"), a.textContent]) }); };
  for (const step of cfg.steps) {
    if (step.run) await run(step.run);
    if (step.hide !== undefined) { document.hidden = step.hide; if (listeners.visibilitychange) listeners.visibilitychange(); }
    if (step.changed) window.compassChanged();
    if (step.waiting) window.compassWaiting(step.waiting);
    if (step.press) list.getElementsByTagName("button")[0].onclick();
    await flush();
    await note();
  }
  console.log(JSON.stringify(log));
})();
"""


@unittest.skipUnless(NODE, "node is needed to run the page scripts")
class HiddenBar(unittest.TestCase):
    def run_bar(self, steps, hidden=False, pushed=False, **extra):
        config = {"script": web.BAR_SCRIPT, "steps": steps, "hidden": hidden, "pushed": pushed, **extra}
        done = subprocess.run([NODE, "-e", BAR_HARNESS], input=json.dumps(config), capture_output=True, text=True,
                              encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_hidden_tab_sends_and_schedules_no_look_and_looks_on_its_return(self):
        log = self.run_bar([{"run": 3}, {"hide": True}, {"run": 5}, {"hide": False}, {"run": 1}])
        self.assertEqual(log[2]["fetches"], log[1]["fetches"])
        self.assertEqual(log[2]["scheduled"], 0)
        self.assertGreater(log[4]["fetches"], log[2]["fetches"])

    def test_the_services_word_of_a_change_in_a_hidden_tab_is_read_on_its_return(self):
        quiet, told, back = self.run_bar([{"run": 6}, {"changed": True, "run": 0}, {"hide": False, "run": 0}],
                                         hidden=True)
        self.assertEqual(told["fetches"], quiet["fetches"])
        self.assertEqual(told["scheduled"], 0)
        self.assertEqual(back["scheduled"], 1)

    def test_a_bar_the_service_pushes_to_schedules_no_look_until_it_is_told_of_a_change(self):
        quiet, told, after = self.run_bar([{"run": 6}, {"changed": True}, {"run": 6}], pushed=True)
        self.assertEqual((quiet["fetches"], quiet["scheduled"]), (1, 0))
        self.assertEqual(told["scheduled"], 1)
        self.assertEqual((after["fetches"], after["scheduled"]), (2, 0))

    def test_the_waiting_list_and_the_tab_title_follow_the_difference_with_no_read(self):
        add = {"reset": False, "add": [["b", "Beta"], ["a", "Alpha"]], "remove": []}
        drop = {"reset": False, "add": [], "remove": ["b"]}
        quiet, added, dropped = self.run_bar([{"run": 6}, {"waiting": add}, {"waiting": drop}], hidden=True)
        self.assertEqual(added["links"], [["/r/abc/tok?go=b#first-question", "Beta"], ["/r/abc/tok?go=a#first-question", "Alpha"]])
        self.assertEqual(added["title"], "(2 waiting) Review")
        self.assertEqual(dropped["links"], [["/r/abc/tok?go=a#first-question", "Alpha"]])
        self.assertEqual(dropped["title"], "(1 waiting) Review")
        self.assertEqual(dropped["fetches"], quiet["fetches"])


    def test_the_tab_title_adds_the_shown_review_until_a_new_copy_of_the_bar_says_it_waits_no_more(self):
        one = {"reset": True, "count": 2, "remove": [], "add": [["/r/b/t", "Beta"], ["/r/a/t", "Alpha"]]}
        none = {"reset": True, "count": 0, "remove": [], "add": []}
        mine = '<nav class="waiting-on-you" data-count="0" data-own="1" data-seen="1" data-at="a"></nav>'
        answered = '<nav class="waiting-on-you" data-count="0" data-seen="2" data-at="b"></nav>'
        button = '<button data-action=done disabled>Done</button>'
        _, added, emptied, _, _, after = self.run_bar(
            [{"run": 6}, {"waiting": one}, {"waiting": none}, {"changed": True}, {"run": 1}, {"waiting": one}],
            pushed=True, own=True, copies=[mine + button, answered + button])
        self.assertEqual(added["title"], "(3 waiting) Review")
        self.assertEqual(emptied["title"], "(1 waiting) Review")
        self.assertEqual(after["title"], "(2 waiting) Review")

    def test_the_list_shows_the_newest_twenty_and_the_rest_when_asked(self):
        news = {"reset": True, "count": 22, "remove": [], "add": [[f"{n}", f"R{n}"] for n in range(20)]}
        _, shown, asked = self.run_bar([{"run": 6}, {"waiting": news}, {"press": True}], pushed=True,
                                       more=[["20", "R20"], ["21", "R21"]], total=22)
        self.assertEqual((len(shown["links"]), shown["more"], shown["title"]), (20, True, "(22 waiting) Review"))
        self.assertEqual((len(asked["links"]), asked["more"]), (22, False))

    def test_the_newest_of_the_list_takes_the_order_it_is_sent_in(self):
        first = {"reset": True, "count": 3, "remove": [], "add": [["3", "C"], ["2", "B"], ["1", "A"]]}
        then = {"reset": False, "count": 3, "remove": ["3"], "add": [["2", "B"], ["4", "D"], ["1", "A"]]}
        _, _, shown = self.run_bar([{"run": 6}, {"waiting": first}, {"waiting": then}], pushed=True)
        self.assertEqual([address for address, _ in shown["links"]],
                         ["/r/abc/tok?go=2#first-question", "/r/abc/tok?go=4#first-question", "/r/abc/tok?go=1#first-question"])


class Paging(Served):
    def test_a_bar_stays_the_same_size_however_many_reviews_wait_and_hands_out_the_rest(self):
        rids = [f"20260101T0000{n:02d}-aaaaaa" for n in range(25)]
        self.record_request(rids[0])
        for rid in rids[1:]:
            self.request(rid, file="specs/b.md")
        service = self.serve()
        # A bar drawn while the index is still being read lists what is read so far.
        self.assertTrue(wait_for(lambda: service.index().ready))
        _, _, page = http_request(service.port, "GET", service.bar_address(rids[0]))
        self.assertEqual(page.count(b'<li><a href="/r/'), web.WAITING_SHOWN)
        self.assertIn(b'data-count="24"', page)
        status, _, body = http_request(service.port, "GET", service.bar_address(rids[0]) + "/waiting?after=20")
        more = json.loads(body)
        self.assertEqual((status, len(more["items"]), more["count"]), (200, 4, 24))


class Startup(Served):
    def test_a_service_answers_before_it_has_read_every_request_and_then_holds_them_all(self):
        rids = [f"20260101T000{n:03d}-aaaaaa" for n in range(150)]
        self.record_request(rids[-1])
        for rid in rids[:-1]:
            self.request(rid, file="specs/b.md")
        real = reviewlib.read_json

        def read_slowly(path):
            time.sleep(0.02)
            return real(path)

        with mock.patch.object(reviewlib, "read_json", read_slowly):
            began = time.monotonic()
            service = self.serve()
            self.assertEqual(http_request(service.port, "GET", "/ping")[0] // 100, 2)
            self.assertLess(time.monotonic() - began, 2.0)
            self.assertFalse(service.index().ready)
            thread, found = self.live(service, rids[-1], f"&seen={service.index().version}")
            thread.join(20)
        news = json.loads(found[0][2])["waiting"]
        self.assertEqual((news["reset"], news["count"], len(news["add"])), (True, 149, web.WAITING_SHOWN))


class UnrelatedWrites(Served):
    def churn(self, folders, seconds=1.5):
        until = time.monotonic() + seconds
        turn = 0
        while time.monotonic() < until:
            turn += 1
            for folder in folders:
                (folder / f"log{turn % 7}.txt").write_text(str(turn), encoding="utf-8")
            time.sleep(0.01)

    def test_writes_beside_the_reviews_and_beside_the_code_wake_nothing(self):
        install = self.base / ".claude"
        code = [install / "cli" / "a.py", install / "cli" / "surfaces" / "b.py", install / "layer" / "c.js"]
        for path in code:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x = 1\n", encoding="utf-8")
        elsewhere = [install / "worktrees" / "one", self.vault / "tmp", self.vault / "specs",
                     self.vault / "research"]
        for folder in elsewhere:
            folder.mkdir(parents=True, exist_ok=True)
        service = self.serve()
        restarts = []
        service.watch_code(code, restart=lambda: restarts.append(1),
                           baseline=reviewserve.read_code_signature(code))
        time.sleep(0.5)
        stamps = self.count_calls(reviewserve, "read_code_stamp")
        polls = []
        real = service.httpd.poller.poll
        service.httpd.poller.poll = lambda timeout: polls.append(timeout) or real(timeout)
        began = time.process_time()
        self.churn(elsewhere)
        spent = time.process_time() - began
        self.assertEqual((len(stamps), len(polls), restarts), (0, 0, []))
        began = time.process_time()
        self.churn(elsewhere)
        self.assertLess(min(spent, time.process_time() - began), 0.6)
        code[1].write_text("x = 22\n", encoding="utf-8")
        self.assertTrue(wait_for(lambda: restarts))

    def test_the_folder_of_a_page_is_watched_only_while_the_page_is_open(self):
        folder = self.vault / "specs" / "deep"
        folder.mkdir(parents=True)
        page = folder / "p.html"
        page.write_text("<html><body>x</body></html>", encoding="utf-8")
        rid = "20260101T000000-aaaaaa"
        self.request(rid, file="specs/deep/p.html")
        service = self.serve()
        served = reviewserve.hashlib.sha256(page.read_bytes()).hexdigest()
        stream = socket.create_connection(("127.0.0.1", service.port), timeout=10)
        stream.sendall(f"GET /r/{rid}/0/{reviewserve.token_for(service.secret, rid)}/events?page={served} "
                       f"HTTP/1.0\r\nHost: 127.0.0.1:{service.port}\r\n\r\n".encode("ascii"))
        self.assertIn(b"200", stream.recv(1024))
        watched = dirwatch.folder_key(folder)
        self.assertTrue(wait_for(lambda: watched in service.httpd.hub.watch._keys))
        stream.close()
        self.assertTrue(wait_for(lambda: watched not in service.httpd.hub.watch._keys))
        self.assertTrue(wait_for(lambda: self.renames(self.vault / "specs", self.vault / "moved")))

    @staticmethod
    def renames(old, new):
        try:
            os.replace(old, new)
        except OSError:
            return False
        return True


class ListOrder(Served):
    def wait_for_waiting_change(self, service, seen):
        """The change of the waiting list since `seen`, once the folder watch
        has given notice of it."""
        found = []

        def arrived():
            service.catch_up()
            found[:] = [service.find_waiting_change(seen)]
            return found[0] is not None

        self.assertTrue(wait_for(arrived))
        return found[0]

    def test_a_review_that_leaves_sends_the_newest_twenty_and_a_new_one_only_itself(self):
        rids = [f"20260101T0000{n:02d}-aaaaaa" for n in range(30)]
        for rid in rids[:-1]:
            self.request(rid, file="specs/b.md")
        service = self.serve()
        self.assertTrue(wait_for(lambda: service.index().ready))
        seen = service.index().version
        self.request(rids[-1], file="specs/b.md")
        added, removed, reset, _ = self.wait_for_waiting_change(service, seen)
        self.assertEqual((len(added), removed, reset), (1, [], False))
        seen = service.index().version
        (reviewlib.review_dir(self.vault) / f"{rids[-1]}.closed").write_text("{}", encoding="utf-8")
        added, removed, reset, _ = self.wait_for_waiting_change(service, seen)
        self.assertEqual((len(added), len(removed), reset), (web.WAITING_SHOWN, 1, False))


class ReplacedFolders(Served):
    def test_a_code_folder_swapped_for_another_restarts_the_service(self):
        cli = self.base / ".claude" / "cli"
        code = [cli / "a.py", cli / "surfaces" / "b.py"]
        for path in code:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x = 1\n", encoding="utf-8")
        fresh = cli.parent / "fresh"
        fresh.mkdir()
        (fresh / "b.py").write_text("x = 22\n", encoding="utf-8")
        service = self.serve()
        restarts = []
        service.watch_code(code, restart=lambda: restarts.append(1),
                           baseline=reviewserve.read_code_signature(code))
        time.sleep(0.5)
        os.replace(cli / "surfaces", cli.parent / "old")
        os.replace(fresh, cli / "surfaces")
        self.assertTrue(wait_for(lambda: restarts))

    def test_the_folder_of_an_open_page_is_watched_again_once_it_is_made_again(self):
        folder = self.vault / "specs" / "deep"
        folder.mkdir(parents=True)
        page = folder / "p.html"
        page.write_text("<html><body>x</body></html>", encoding="utf-8")
        rid = "20260101T000000-aaaaaa"
        self.request(rid, file="specs/deep/p.html")
        service = self.serve()
        served = reviewserve.hashlib.sha256(page.read_bytes()).hexdigest()
        stream = socket.create_connection(("127.0.0.1", service.port), timeout=10)
        self.addCleanup(stream.close)
        stream.sendall(f"GET /r/{rid}/0/{reviewserve.token_for(service.secret, rid)}/events?page={served} "
                       f"HTTP/1.0\r\nHost: 127.0.0.1:{service.port}\r\n\r\n".encode("ascii"))
        self.assertIn(b"200", stream.recv(1024))
        watched = dirwatch.folder_key(folder)
        self.assertTrue(wait_for(lambda: watched in service.httpd.hub.watch._keys))
        shutil.rmtree(folder)
        self.assertTrue(wait_for(lambda: watched not in service.httpd.hub.watch._keys))
        time.sleep(1.5)
        stream.settimeout(0.2)
        with contextlib.suppress(socket.timeout):
            while stream.recv(4096):
                pass
        folder.mkdir()
        page.write_text("<html><body>new</body></html>", encoding="utf-8")
        stream.settimeout(10)
        self.assertIn(b"data:", stream.recv(4096))


class Screenshots(unittest.TestCase):
    def test_a_command_that_took_a_shot_stops_the_browser_when_it_ends_once(self):
        registered = []
        with mock.patch.object(shot, "_held", False), \
                mock.patch.object(shot.atexit, "register", lambda f, *a: registered.append(f)), \
                mock.patch.object(shotlib, "take_shot", lambda *a, **k: {"out": "x.png", "started": True}):
            shot.take("about:blank", "x.png")
            shot.take("about:blank", "x.png")
        self.assertEqual(registered, [shot._end_browser])


if __name__ == "__main__":
    unittest.main()
