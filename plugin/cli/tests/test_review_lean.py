"""Tests for what a waiting review service, waiter and bar cost.

What they pin.

    DirWatch and follow       a wait ends on a change of the folder, on a change
                              made since the last wait, on close, and on its
                              timeout; one watch serves every follower of a
                              folder and ends with the last.
    intervals                 no recurring wait of the service or the waiter is
                              shorter than one second.
    ports                     a project keeps its port across restarts, so a review
                              address still answers, and no other project takes it.
    code watcher              files whose size and time stand still are not read.
    idle and streams          reviews are not read while no file changes.
    waiting list              a closed or answered review is not read.
    waiter                    `review --wait` looks again when a file changes, not
                              on a clock.
    bar script                no look at the bar is scheduled or sent while the
                              tab is hidden; a return to the tab looks again; the
                              service's word that the waiting list changed looks
                              once; no timer repeats the waiting list.
    screenshots               a command that used the shared browser ends it when
                              it ends.
"""

import json
import os
import shutil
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
from tests.test_review_serve import free_start_port, http_request  # noqa: E402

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
        watch = dirwatch.DirWatch(self.reviews)
        self.addCleanup(watch.close)
        return watch

    def test_a_folder_that_stands_still_answers_false_after_the_timeout(self):
        watch = self.watch()
        began = time.monotonic()
        self.assertFalse(watch.wait(0.3))
        self.assertGreaterEqual(time.monotonic() - began, 0.25)

    def test_a_new_file_ends_the_wait(self):
        watch = self.watch()
        threading.Timer(0.2, lambda: (self.reviews / "one").write_text("x", encoding="utf-8")).start()
        self.assertTrue(watch.wait(10))

    def test_a_file_written_in_place_ends_the_wait(self):
        target = self.reviews / "one"
        target.write_text("x", encoding="utf-8")
        watch = self.watch()
        threading.Timer(0.2, lambda: target.write_text("longer", encoding="utf-8")).start()
        self.assertTrue(watch.wait(10))

    def test_a_change_made_between_two_waits_answers_the_next(self):
        watch = self.watch()
        (self.reviews / "one").write_text("x", encoding="utf-8")
        time.sleep(0.2)
        self.assertTrue(watch.wait(5))

    def test_close_releases_a_waiting_thread(self):
        watch = self.watch()
        ended = []
        thread = threading.Thread(target=lambda: ended.append(watch.wait(None)), daemon=True)
        thread.start()
        time.sleep(0.2)
        watch.close()
        thread.join(5)
        self.assertEqual(ended, [False])

    def test_the_listing_fallback_sees_a_change(self):
        with mock.patch.object(dirwatch, "_open_watch", dirwatch._ListingWatch), \
                mock.patch.object(dirwatch, "FALLBACK_SECONDS", 0.05):
            watch = self.watch()
            self.assertFalse(watch.wait(0.15))
            (self.reviews / "one").write_text("x", encoding="utf-8")
            self.assertTrue(watch.wait(5))

    def test_followers_of_one_folder_share_a_feed_that_ends_with_the_last(self):
        with dirwatch.follow(self.reviews) as first:
            with dirwatch.follow(str(self.reviews)) as second:
                self.assertIs(first, second)
                seen = first.count
                (self.reviews / "one").write_text("x", encoding="utf-8")
                self.assertNotEqual(first.wait(seen, 10), seen)
            self.assertFalse(first._ended)
        self.assertTrue(first._ended)

    def test_wake_releases_the_followers_with_no_file_change(self):
        with dirwatch.follow(self.reviews) as feed:
            seen = feed.count
            threading.Timer(0.2, lambda: dirwatch.wake(self.reviews)).start()
            self.assertNotEqual(feed.wait(seen, 10), seen)


class Intervals(unittest.TestCase):
    def test_no_recurring_wait_is_shorter_than_a_second(self):
        for module, names in ((reviewserve, ("POLL_SECONDS", "LIVE_TICK_SECONDS", "CODE_TICK_SECONDS",
                                             "IDLE_TICK_SECONDS", "SERVE_TICK_SECONDS")),
                              (review, ("POLL_SECONDS",)), (dirwatch, ("FALLBACK_SECONDS",))):
            for name in names:
                with self.subTest(module=module.__name__, name=name):
                    self.assertGreaterEqual(getattr(module, name), 1.0)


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
        self.addCleanup(service.stop)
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
        reads = self.count_calls(reviewlib, "has_ended")
        for _ in range(10):
            self.assertFalse(service.is_busy())
        self.assertEqual(reads, [])
        self.request("20260101T000009-bbbbbb")
        self.assertTrue(service.is_busy())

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
const list = { innerHTML: "", hidden: false, setAttribute() {} };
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
};
global.fetch = () => { fetches += 1; return Promise.resolve({ text: () => Promise.resolve(
  '<nav class="waiting-on-you" data-count="1" x><a>one</a></nav><button data-action=done disabled>Done</button>') }); };
global.setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
new Function(cfg.script)();
(async () => {
  const log = [];
  const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
  const run = async (rounds) => { for (let r = 0; r < rounds; r++) { await flush(); timers.splice(0).forEach((t) => t.fn()); } await flush(); };
  const note = async () => { log.push({ fetches, scheduled: timers.length, list: list.innerHTML }); };
  for (const step of cfg.steps) {
    if (step.run) await run(step.run);
    if (step.hide !== undefined) { document.hidden = step.hide; if (listeners.visibilitychange) listeners.visibilitychange(); }
    if (step.changed) window.compassChanged();
    await flush();
    await note();
  }
  console.log(JSON.stringify(log));
})();
"""


@unittest.skipUnless(NODE, "node is needed to run the page scripts")
class HiddenBar(unittest.TestCase):
    def run_bar(self, steps, hidden=False):
        config = {"script": web.BAR_SCRIPT, "steps": steps, "hidden": hidden}
        done = subprocess.run([NODE, "-e", BAR_HARNESS], input=json.dumps(config), capture_output=True, text=True,
                              encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_hidden_tab_sends_and_schedules_no_look_and_looks_on_its_return(self):
        first, hidden, back = self.run_bar([{"run": 3}, {"hide": True, "run": 0}, {"hide": False}])
        later = self.run_bar([{"run": 3}, {"hide": True}, {"run": 5}, {"hide": False}, {"run": 1}])
        self.assertEqual(later[2]["fetches"], later[1]["fetches"])
        self.assertEqual(later[2]["scheduled"], 0)
        self.assertGreater(later[4]["fetches"], later[2]["fetches"])

    def test_the_waiting_list_is_looked_at_once_after_load_and_not_on_a_repeat(self):
        log = self.run_bar([{"run": 1}, {"run": 8}], hidden=True)
        self.assertEqual(log[1]["scheduled"], 0)
        self.assertLessEqual(log[1]["fetches"], 2)

    def test_the_services_word_of_a_change_looks_once_even_in_a_hidden_tab(self):
        quiet, told = self.run_bar([{"run": 6}, {"changed": True}], hidden=True)
        self.assertEqual(told["fetches"], quiet["fetches"] + 1)
        self.assertIn("one", told["list"])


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
