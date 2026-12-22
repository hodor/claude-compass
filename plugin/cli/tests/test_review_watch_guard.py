"""Tests for a review tab and a review service that keep listening after a failure.

What they pin.

    live request      a request that fails is sent again, in a hidden tab too,
                      after 1, 2, 4 ... and at most 30 seconds, and at once when
                      the tab comes into view; a held request has no timer.
    watch guard       a watch thread that raises logs one line, waits, restarts
                      the watch and goes on; the pause doubles while the failures
                      follow each other; a folder that is gone is dropped.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dirwatch  # noqa: E402
import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.test_review_lean import Served, wait_for  # noqa: E402

NODE = shutil.which("node")
ADDRESS = "/r/next/" + "a" * 64

HARNESS = r"""
const cfg = JSON.parse(require("fs").readFileSync(0, "utf8"));
const listeners = {};
const timers = new Map();
const replaced = [];
let fetches = 0, serial = 0;
global.window = global;
global.location = { pathname: "/r/abc/tok", replace(a) { replaced.push(a); } };
global.document = {
  hidden: cfg.hidden,
  addEventListener(kind, fn) { listeners[kind] = fn; },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  body: { hasAttribute() { return false; } },
};
global.fetch = () => {
  const answer = cfg.answers[fetches++];
  if (answer === undefined) return new Promise(() => {});
  if (answer === "down") return Promise.reject(new Error("down"));
  return Promise.resolve({ ok: true, json: () => Promise.resolve(answer) });
};
global.setTimeout = (fn, ms) => { timers.set(++serial, { fn, ms }); return serial; };
global.clearTimeout = (id) => { timers.delete(id); };
new Function(cfg.script)();
(async () => {
  const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
  const log = [];
  for (const step of cfg.steps) {
    await flush();
    if (step === "timers") {
      const due = [...timers.values()];
      timers.clear();
      due.forEach((t) => t.fn());
    } else if (step === "show" || step === "hide") {
      document.hidden = step === "hide";
      if (listeners.visibilitychange) listeners.visibilitychange();
    }
    await flush();
    log.push({ fetches, delays: [...timers.values()].map((t) => t.ms), replaced: replaced.slice() });
  }
  console.log(JSON.stringify(log));
})();
"""


@unittest.skipUnless(NODE, "node is needed to run the page scripts")
class LiveRequestAfterAFailure(unittest.TestCase):
    def run_follow(self, answers, steps, hidden=True, script=None):
        config = {"script": script or web.FOLLOW_SCRIPT, "answers": answers, "steps": steps, "hidden": hidden}
        done = subprocess.run([NODE, "-e", HARNESS], input=json.dumps(config), capture_output=True, text=True,
                              encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_hidden_tab_whose_request_failed_once_still_receives_the_next_move(self):
        failed, retried = self.run_follow(["down", {"move": ADDRESS}], ["read", "timers"])
        self.assertEqual((failed["fetches"], failed["delays"]), (1, [1000]))
        self.assertEqual(retried["replaced"], [ADDRESS])

    def test_the_pause_doubles_to_thirty_seconds_and_starts_over_after_an_answer(self):
        log = self.run_follow(["down"] * 7 + [{"move": None}, "down"], ["read"] + ["timers"] * 7)
        self.assertEqual([entry["delays"] for entry in log[:7]],
                         [[1000], [2000], [4000], [8000], [16000], [30000], [30000]])
        # The answered request is asked again at once, and its failure waits the first pause again.
        self.assertEqual(log[7]["delays"], [250])
        after = self.run_follow(["down", "down", {"move": None}, "down"], ["read", "timers", "timers", "timers"])
        self.assertEqual(after[3]["delays"], [1000])

    def test_a_tab_that_comes_into_view_asks_at_once_and_keeps_one_chain(self):
        log = self.run_follow(["down", "down"], ["read", "timers", "show", "timers"])
        self.assertEqual((log[1]["fetches"], log[1]["delays"]), (2, [2000]))
        self.assertEqual((log[2]["fetches"], log[2]["delays"]), (3, []))
        self.assertEqual((log[3]["fetches"], log[3]["delays"]), (3, []))

    def test_a_held_request_has_no_timer_and_a_return_to_the_tab_sends_no_second_one(self):
        log = self.run_follow([], ["read", "hide", "show"])
        self.assertEqual([(entry["fetches"], entry["delays"]) for entry in log], [(1, [])] * 3)


    def test_a_read_only_bar_whose_read_failed_reads_at_once_on_a_return_and_keeps_one_chain(self):
        log = self.run_follow(["down"], ["hide", "show", "read", "hide", "show", "timers"], hidden=False,
                              script="window.addEventListener = function () {};\n" + web.READ_ONLY_BAR_SCRIPT
                              + "\nwindow.compassChanged();")
        self.assertEqual((log[0]["fetches"], log[0]["delays"]), (1, [3000]))
        self.assertEqual((log[1]["fetches"], log[1]["delays"]), (2, []))
        self.assertEqual((log[-1]["fetches"], log[-1]["delays"]), (2, []))


class Watched(Served):
    def shorten_pause(self, seconds=0.05):
        patch = mock.patch.object(dirwatch, "RESTART_SECONDS", seconds)
        patch.start()
        self.addCleanup(patch.stop)

    def watch(self, *folders):
        watch = dirwatch.FolderWatch()
        self.addCleanup(watch.close)
        for folder in folders:
            self.assertTrue(watch.add(folder))
        return watch

    def start_guard(self, watch, step, log):
        thread = threading.Thread(target=dirwatch.keep_watching, args=(watch, step, log), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(watch.close)
        return thread


class Guard(Watched):
    def test_a_step_that_raises_once_logs_one_line_and_keeps_watching(self):
        self.shorten_pause()
        watch = self.watch(self.reviews)
        lines, seen, raised = [], [], []

        def take_step():
            changes = watch.wait(None)
            if changes and not raised:
                raised.append(True)
                raise RuntimeError("first\nsecond")
            seen.extend(changes)

        self.start_guard(watch, take_step, lines.append)
        (self.reviews / "one").write_text("x", encoding="utf-8")
        self.assertTrue(wait_for(lambda: (None, None) in seen))
        (self.reviews / "two").write_text("x", encoding="utf-8")
        self.assertTrue(wait_for(lambda: "two" in {name for _, name in seen}))
        self.assertEqual(len(lines), 1)
        self.assertNotIn("\n", lines[0])
        self.assertIn("RuntimeError: first second", lines[0])

    def test_failures_that_follow_each_other_are_paused_longer_each_time(self):
        watch = self.watch(self.reviews)
        pauses = []

        def record_pause(seconds):
            pauses.append(seconds)
            return len(pauses) > 7

        def take_step():
            raise OSError("broken")

        with mock.patch.object(watch, "pause", record_pause):
            dirwatch.keep_watching(watch, take_step, lambda line: None)
        self.assertEqual(pauses, [1, 2, 4, 8, 16, 30, 30, 30])

    def test_close_ends_the_pause_before_a_restart(self):
        self.shorten_pause(30)
        watch = self.watch(self.reviews)
        lines = []

        def take_step():
            raise OSError("broken")

        thread = self.start_guard(watch, take_step, lines.append)
        self.assertTrue(wait_for(lambda: lines))
        watch.close()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(lines), 1)

    def test_a_restart_drops_a_folder_that_is_gone_and_keeps_the_rest(self):
        other = self.base / "other"
        other.mkdir()
        watch = self.watch(self.reviews, other)
        watch.remove(other)
        gone = self.base / "gone"
        gone.mkdir()
        self.assertTrue(watch.add(gone))
        self.assertTrue(watch.add(other))
        shutil.rmtree(gone)
        watch.restart()
        self.assertEqual(watch.wait(5), [(None, None)])
        self.assertNotIn(dirwatch.folder_key(gone), watch._keys)
        (other / "three").write_text("x", encoding="utf-8")
        found = []
        self.assertTrue(wait_for(lambda: found.extend(watch.wait(0.1)) or
                                 (dirwatch.folder_key(other), "three") in found))

    def test_a_restarted_tree_watch_still_names_what_is_under_it(self):
        root = self.base / "root"
        (root / "deep").mkdir(parents=True)
        watch = dirwatch.FolderWatch()
        self.addCleanup(watch.close)
        self.assertTrue(watch.add(root, tree=True))
        watch.restart()
        self.assertEqual(watch.wait(5), [(None, None)])
        (root / "deep" / "page").write_text("x", encoding="utf-8")
        found = []
        self.assertTrue(wait_for(lambda: found.extend(watch.wait(0.1)) or "page" in {name for _, name in found}))


    @unittest.skipUnless(sys.platform == "win32", "a completion port is the Windows watch")
    def test_a_completion_port_that_fails_raises_instead_of_going_deaf(self):
        watch = self.watch(self.reviews)
        native = watch._watch

        def fail(millis):
            return 0, 0, 0, None

        with mock.patch.object(native, "_completion", fail), \
                mock.patch.object(dirwatch.ctypes, "get_last_error", lambda: 6):
            self.assertRaises(OSError, watch.wait, 1)

    def test_a_restart_on_the_listing_fallback_still_watches_a_folder_added_under_a_tree(self):
        root = self.base / "root"
        (root / "deep").mkdir(parents=True)
        watch = dirwatch.FolderWatch()
        self.addCleanup(watch.close)
        self.assertTrue(watch.add(root, tree=True))
        with mock.patch.object(dirwatch, "_open_watch", dirwatch._ListingWatch), \
                mock.patch.object(dirwatch, "FALLBACK_SECONDS", 0.05):
            watch.restart()
            watch.wait(5)
            self.assertTrue(watch.add(root / "deep"))
            (root / "deep" / "page").write_text("x", encoding="utf-8")
            found = []
            self.assertTrue(wait_for(lambda: found.extend(watch.wait(0.1)) or "page" in {name for _, name in found}))


class ServiceThreads(Watched):
    def read_log(self):
        path = reviewlib.review_dir(self.vault).parent / "review-service.log"
        return path.read_text(encoding="utf-8").split("\n")[:-1] if path.exists() else []

    def test_a_review_folder_watch_that_raises_once_still_tells_of_the_next_review(self):
        self.shorten_pause()
        real = reviewserve.Service.on_files
        raised, seen = [], []
        take = reviewserve.Service.take_changes

        def fail_once(service, hub):
            if not raised:
                raised.append(True)
                raise RuntimeError("watch broke")
            take(service, hub)

        def record_files(service, changes):
            real(service, changes)
            seen.append(changes)

        with mock.patch.object(reviewserve.Service, "take_changes", fail_once), \
                mock.patch.object(reviewserve.Service, "on_files", record_files):
            service = self.serve()
            self.assertTrue(wait_for(lambda: seen))
            self.record_request("later")
            self.assertTrue(wait_for(lambda: "later" in service.index().open))
        lines = self.read_log()
        self.assertEqual(len(lines), 1)
        self.assertIn("RuntimeError: watch broke", lines[0])

    def test_a_code_watch_that_raises_once_still_restarts_on_a_change(self):
        self.shorten_pause()
        code = self.base / "code" / "one.py"
        code.parent.mkdir()
        code.write_text("x = 1\n", encoding="utf-8")
        real = reviewserve.read_code_stamp
        raised, restarts = [], []

        def read_stamp(paths):
            if not raised:
                raised.append(True)
                raise RuntimeError("stamp broke")
            return real(paths)

        service = reviewserve.Service(self.vault)
        with mock.patch.object(reviewserve, "read_code_stamp", read_stamp):
            service.watch_code([code], restart=lambda: restarts.append(True))
            self.addCleanup(service.stop)
            self.assertTrue(wait_for(lambda: raised and self.read_log()))
            time.sleep(0.3)
            code.write_text("x = 22\n", encoding="utf-8")
            self.assertTrue(wait_for(lambda: restarts))

    def test_a_change_the_service_fails_to_take_in_leaves_a_line_in_its_log(self):
        real = reviewserve.Service.on_files
        raised = []

        def fail_once(service, changes):
            if not raised:
                raised.append(True)
                raise RuntimeError("first\nsecond")
            real(service, changes)

        with mock.patch.object(reviewserve.Service, "on_files", fail_once):
            service = self.serve()
            self.record_request("lost")
            self.assertTrue(wait_for(self.read_log))
            self.record_request("later")
            self.assertTrue(wait_for(lambda: "later" in service.index().open))
        lines = self.read_log()
        self.assertEqual(len(lines), 1)
        self.assertIn("RuntimeError: first second", lines[0])


class SwallowedErrors(unittest.TestCase):
    ERROR = RuntimeError("first\nsecond")

    def test_an_event_stream_that_closes_on_an_error_leaves_a_line_in_the_service_log(self):
        held = mock.MagicMock()
        held._send_news.side_effect = self.ERROR
        reviewserve.EventRequest.check(held)
        held.finish.assert_called_once_with()
        held.service.log.assert_called_once_with("a page's event stream failed (RuntimeError: first second)")

    def test_a_request_answered_as_not_handled_leaves_a_line_in_the_service_log(self):
        handler = mock.MagicMock()
        handler.dispatch.side_effect = self.ERROR
        reviewserve.Handler.answer_verb(handler, "GET")
        self.assertEqual(handler.answer.call_args.args[0], 500)
        handler.service.log.assert_called_once_with("a request failed (RuntimeError: first second)")


if __name__ == "__main__":
    unittest.main()
