"""Post-build tests for Done: what the implementation reveals beyond the
contract in `test_review_done.py` (the closed page served read-only, `finish`
against other writers of the review's files, `compass_works` on malformed
status fields, the bar's and the host's scripts run in Node).

Adversarial themes: a closed page that still creates a page session or marks
the review seen, a Done that races a verdict, a send, `--close` or a newer
review into a review in two states, a revision for a document a newer review
holds, a send accepted into a review that was just closed, a status field of
the wrong type taken as Compass being done, an answer file shaped other than
what an answer through the bar writes, and a bar script that polls a closed
review for ever.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_review_done import DoneProject  # noqa: E402
from tests.test_review_notes import make_note  # noqa: E402
from tests.test_review_serve import EventStream, http_request, token_for  # noqa: E402
from tests.test_review_web import web_module, serve_module  # noqa: E402

NODE = shutil.which("node")


def run_node(source, config):
    """The JSON a Node program prints for `config` given on its standard input."""
    done = subprocess.run([NODE, "-e", source], input=json.dumps(config), capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


BAR_HARNESS = r"""
const cfg = JSON.parse(require("fs").readFileSync(0, "utf8"));
function el(attrs) {
  return { disabled: false, textContent: "", attrs, getAttribute(n) { return n in this.attrs ? this.attrs[n] : null; },
    hasAttribute(n) { return n in this.attrs; }, addEventListener() {} };
}
const done = el({ "data-action": "done" });
done.disabled = cfg.doneDisabled;
const note = el({});
let fetches = 0;
const timers = [];
global.location = { pathname: "/r/abc/tok", reload() {} };
global.document = {
  querySelector(s) { return s === "[data-action=done]" ? done : s === ".done-note" ? note : null; },
  querySelectorAll(s) { return s === "[data-action]" ? [done] : []; },
  getElementById() { return null; },
  body: { hasAttribute(n) { return cfg.finished && n === "data-finished"; } },
};
global.fetch = () => {
  const text = cfg.responses[Math.min(fetches, cfg.responses.length - 1)];
  fetches += 1;
  return Promise.resolve({ text: () => Promise.resolve(text) });
};
global.setTimeout = (f, ms) => { timers.push(f); return timers.length; };
new Function(cfg.script)();
(async () => {
  const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
  for (let round = 0; round < 8; round++) {
    await flush();
    const due = timers.splice(0);
    if (due.length === 0) break;
    due.forEach((f) => f());
  }
  await flush();
  console.log(JSON.stringify({ fetches, pending: timers.length, doneDisabled: done.disabled }));
})();
"""

HOST_HARNESS = r"""
const cfg = JSON.parse(require("fs").readFileSync(0, "utf8"));
const delivered = [];
const sources = [];
class EventSource {
  constructor(url) { this.url = url; this.closed = false; sources.push(this); }
  close() { this.closed = true; }
}
global.EventSource = EventSource;
global.location = { pathname: "/r/abc/1/tok" };
global.fetch = () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) });
global.document = {
  getElementById(id) { return id === "compass-notes-state" ? { textContent: JSON.stringify(cfg.state) } : null; },
  createElement() { return { setAttribute() {}, style: {}, remove() {} }; },
  body: { appendChild() {} },
};
global.window = { CompassNotes: { boot(host) { host.listen((m) => delivered.push(m)); } } };
new Function("window", "CompassNotes", "document", "location", "EventSource", "fetch", cfg.script)(
  global.window, global.window.CompassNotes, global.document, global.location, EventSource, global.fetch);
for (const frame of cfg.frames) sources[0] && sources[0].onmessage({ data: JSON.stringify(frame) });
console.log(JSON.stringify({ sources: sources.length, closed: sources.length ? sources[0].closed : null, delivered }));
"""


class ClosedPage(DoneProject):
    def test_a_closed_review_is_served_read_only_and_leaks_nothing_and_unknown_stays_404(self):
        """Adversarial where: the closed page or bar still creates a page session
        or marks the review seen (a closed review looks live to the next
        `--wait`), a page of a closed review carries the token or a local path
        into the browser, a closed review's stream or message route opens
        again, or the withdrawn and unknown reviews are shown as finished
        pages."""
        self.start(self.doc, self.page)
        rid = self.rid
        token = self.token()
        self.assertEqual(self.done()[0], 200)
        seen = reviewlib.seen_path(self.request_file())
        seen.unlink(missing_ok=True)
        pages_before = sorted(self.service.pages)
        status, _, body = http_request(self.service.port, "GET", f"/r/{rid}/1/{token}")
        text = body.decode("utf-8", "replace")
        self.assertEqual(status, 200)
        self.assertIn('"finished": true', text)
        status, _, bar = self.bar()
        self.assertEqual(status, 200)
        self.assertFalse(seen.exists(), "a closed review was marked seen")
        self.assertEqual(sorted(self.service.pages), pages_before, "a page session was created")
        self.assertNotIn(token, text)
        for what in (str(self.tmp), str(self.vault), self.tmp.as_posix(), self.vault.as_posix()):
            self.assertNotIn(what, text, what)
            self.assertNotIn(what, bar, what)
        for tail in ("/events", "/message"):
            status, _, _ = http_request(self.service.port, "GET" if tail == "/events" else "POST",
                                        f"/r/{rid}/1/{token}{tail}", body=None if tail == "/events" else {"type": "send", "notes": []})
            self.assertEqual(status, 410, tail)
        with self.subTest("withdrawn"):
            self.start(self.spec2)
            gone = f"/r/{self.rid}/0/{self.token()}"
            self.request_file().unlink()
            self.assertEqual(http_request(self.service.port, "GET", gone)[0], 404)
        with self.subTest("unknown"):
            self.assertEqual(http_request(self.service.port, "GET", f"/r/nope/1/{token_for(self.secret(), 'nope')}")[0], 404)

    def test_the_stream_open_on_a_review_ends_after_the_finished_frame(self):
        """Adversarial where: the stream sends `finished` and then stays open
        (a connection per closed review until the page is closed), or the
        page's host script keeps an EventSource open and reconnects to a review
        that answers 410."""
        self.start(self.doc, self.page)
        page = f"/r/{self.rid}/1/{self.token()}"
        stream = EventStream(self.service.port, page + "/events")
        self.addCleanup(stream.close)
        self.assertEqual(self.done()[0], 200)
        self.assertIsNotNone(stream.wait_for(lambda m: m.get("type") == "finished", 3.0))
        self.assertIsNone(stream.frames.get(timeout=5), "the stream stayed open after the finished frame")


@unittest.skipUnless(NODE, "node is needed to run the page scripts")
class PageScripts(unittest.TestCase):
    def bar(self, finished=False, working=False):
        doc = [{"title": "Plan", "page": None, "verdict": None}]
        return web_module().bar_html("Ship it?", doc, finished=finished, working=working)

    def poll(self, responses, done_disabled=True, finished=False):
        return run_node(BAR_HARNESS, {"script": web_module().BAR_SCRIPT, "responses": responses,
                                      "doneDisabled": done_disabled, "finished": finished})

    def test_the_bar_polls_until_the_review_closes_and_never_polls_a_closed_bar(self):
        """Adversarial where: the 3 s poll of a bar left open during a round
        runs for ever once the review is closed from another tab or by the
        agent (a closed bar's Done stays off, so the poll never sees it turn on),
        a finished bar polls at all, or the poll stops when Done turns on, so an
        answer taken or a round finished elsewhere never shows."""
        working, enabled, closed = self.bar(working=True), self.bar(), self.bar(finished=True)
        finished = self.poll([working, enabled])
        self.assertGreater(finished["fetches"], 2, finished)
        self.assertEqual((finished["pending"], finished["doneDisabled"]), (1, False), finished)
        rows = {
            "the review closes while the bar waits": (self.poll([working, closed]), 2, True),
            "the bar was served closed": (self.poll([closed], finished=True), 0, True),
        }
        for name, (got, fetches, disabled) in rows.items():
            with self.subTest(name):
                self.assertEqual(got["fetches"], fetches, got)
                self.assertEqual(got["pending"], 0, got)
                self.assertEqual(got["doneDisabled"], disabled, got)

    def test_the_host_script_opens_no_stream_for_a_finished_page_and_closes_it_on_the_finished_frame(self):
        """Adversarial where: a page served finished still opens an EventSource
        (a 410 and a reconnect loop per page), the finished frame is not passed
        to the layer, or the source stays open and reconnects after it."""
        script = serve_module().HOST_SCRIPT
        open_state = {"saved": {}, "sends": 0, "seen_round": 0}
        rows = {
            "finished state": ({**open_state, "finished": True}, [], 0, None, []),
            "open state, a note frame then finished": (
                open_state, [{"type": "replies", "notes": []}, {"type": "finished"}], 1, True,
                [{"type": "replies", "notes": []}, {"type": "finished"}]),
            "open state, a finished flag that is not true": (
                {**open_state, "finished": "true"}, [], 1, False, []),
        }
        for name, (state, frames, sources, closed, delivered) in rows.items():
            with self.subTest(name):
                got = run_node(HOST_HARNESS, {"script": script, "state": state, "frames": frames})
                self.assertEqual((got["sources"], got["closed"], got["delivered"]), (sources, closed, delivered), got)


class Finishing(DoneProject):
    def test_done_races_a_verdict_a_close_and_a_newer_review_without_leaving_a_half_finished_review(self):
        """Adversarial where: a Needs-changes answer racing Done lands after the
        approvals (a closed review whose current verdict is changes), `--close`
        racing Done leaves Done answering 200 while the verdict stays changes,
        or either race raises instead of answering 200 or 410."""
        for round_number in range(5):
            with self.subTest(f"verdicts racing Done, round {round_number}"):
                request = self.start(self.plan, self.spec2)
                rid = self.rid
                gate = threading.Barrier(5)
                statuses = {}

                def post(name, call):
                    gate.wait()
                    statuses[name] = call()

                calls = {"done": lambda: self.done(rid=rid)[0]}
                for n in range(4):
                    calls[f"verdict{n}"] = (lambda n=n: self.verdict(n % 2, "changes", f"late {n}", rid=rid))
                threads = [threading.Thread(target=post, args=item) for item in calls.items()]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(30)
                self.assertEqual(statuses["done"], 200, statuses)
                for name, status in statuses.items():
                    self.assertIn(status, (200, 409, 410), (name, statuses))
                self.assertTrue(reviewlib.closed_path(self.request_file(rid)).exists())
                self.assertEqual(reviewlib.current_verdicts(self.request_file(rid), request), {0: "approved", 1: "approved"})
        with self.subTest("`--close` racing Done on a review whose second document asked for changes"):
            request = self.start(self.plan, self.spec2)
            rid = self.rid
            self.assertEqual(self.verdict(0, "approved", rid=rid), 200)
            self.assertEqual(self.verdict(1, "changes", "rework", rid=rid), 200)
            gate = threading.Barrier(2)
            outcome = {}

            def press_done():
                gate.wait()
                outcome["done"] = self.done(rid=rid)[0]

            def run_close():
                gate.wait()
                outcome["close"] = self.review("--close", rid)[0]

            threads = [threading.Thread(target=press_done), threading.Thread(target=run_close)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
            self.assertIn(outcome["done"], (200, 410), outcome)
            self.assertTrue(reviewlib.closed_path(self.request_file(rid)).exists())
            current = reviewlib.current_verdicts(self.request_file(rid), request)
            self.assertEqual(current[1], "approved" if outcome["done"] == 200 else "changes", outcome)

    def test_done_and_a_send_never_both_succeed_so_a_closed_review_holds_no_send_nobody_answers(self):
        """Adversarial where: the send route checked the review open before
        Done closed it, so a send is written after the marker, no waiter ever
        answers it, and Done answered 200 for a round Compass never saw."""
        both = []
        for round_number in range(12):
            self.start(self.doc, self.page)
            rid = self.rid
            page = f"/r/{rid}/1/{self.token()}/message"
            gate = threading.Barrier(2)
            outcome = {}

            def press_done():
                gate.wait()
                outcome["done"] = self.done(rid=rid)[0]

            def press_send():
                gate.wait()
                outcome["send"] = http_request(self.service.port, "POST", page,
                                               body={"type": "send", "notes": [], "at": "2026-01-02T10:00:00+00:00"})[0]

            threads = [threading.Thread(target=press_done), threading.Thread(target=press_send)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
            self.assertIn(outcome["done"], (200, 409, 410), outcome)
            if outcome["done"] == 200 and outcome["send"] == 200:
                both.append(round_number)
        self.assertEqual(both, [], "a send was accepted into a review Done closed")

    def test_done_leaves_a_document_a_newer_review_lists_as_it_is_and_a_pair_answered_changes_is_revised_once(self):
        """Adversarial where: Done writes a revision for a document answered in
        this review that a newer review now lists (`answer_document` refuses it
        as settled, Done does not, so two reviews hold two verdicts for one
        document), a document a newer review took over gets an answer, or eight
        clicks on a record and page pair answered changes write the revisions
        more than once."""
        with self.subTest("a newer review took the unanswered first document"):
            self.start(self.plan, self.spec2)
            old = self.rid
            self.start(self.plan)
            status, answer = self.done(rid=old)
            self.assertEqual((status, answer["documents"]), (200, [1]), answer)
            self.assertEqual(self.review_files(old), [f"{old}.verdict.1.json"])
        with self.subTest("a newer review lists a document this review's person answered changes"):
            request = self.start(self.plan, self.spec2)
            old = self.rid
            self.assertEqual(self.verdict(0, "changes", "rework", rid=old), 200)
            time.sleep(1.1)  # a request id's stamp has a one second resolution
            self.start(self.plan)
            self.assertEqual(self.verdict(0, "approved", rid=old), 409)
            status, answer = self.done(rid=old)
            self.assertEqual(status, 200, answer)
            self.assertEqual([n for n in self.review_files(old) if ".revision.0." in n], [],
                             "Done approved a document a newer review lists")
            self.assertEqual(reviewlib.current_verdicts(self.request_file(old), request)[0], "changes")
        with self.subTest("eight clicks on a pair answered changes"):
            request = self.start(self.doc, self.page)
            rid = self.rid
            self.assertEqual(self.verdict(0, "changes", "rework", rid=rid), 200)
            gate = threading.Barrier(8)
            statuses = []

            def click():
                gate.wait()
                statuses.append(self.done(rid=rid)[0])

            threads = [threading.Thread(target=click) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
            self.assertEqual(sorted(statuses), [200] + [410] * 7)
            self.assertEqual(self.review_files(rid), [f"{rid}.revision.0.1.json", f"{rid}.revision.1.1.json",
                                                      f"{rid}.verdict.json"])
            self.assertEqual(reviewlib.current_verdicts(self.request_file(rid), request), {0: "approved", 1: "approved"})

    def test_the_answers_done_writes_have_the_shape_an_answer_through_the_bar_writes(self):
        """Adversarial where: Done writes a verdict or revision whose keys, note
        layout or file entries differ from the one `answer_document` writes for
        the same click, so `compass review --wait` prints other lines for Done
        than for the Approve click."""
        def stripped(name, rid):
            body = self.read(name, rid)
            return {k: v for k, v in body.items() if k not in ("id", "at")}

        with self.subTest("one document, nothing answered"):
            self.start(self.plan)
            a = self.rid
            self.assertEqual(self.done(rid=a)[0], 200)
            self.start(self.plan)
            b = self.rid
            self.assertEqual(self.verdict(0, "approved", rid=b), 200)
            self.assertEqual(stripped("verdict.json", a), stripped("verdict.json", b))
        with self.subTest("the second of two documents, the first already approved"):
            self.start(self.plan, self.spec2)
            a = self.rid
            self.assertEqual(self.verdict(0, "approved", rid=a), 200)
            self.assertEqual(self.done(rid=a)[0], 200)
            self.start(self.plan, self.spec2)
            b = self.rid
            self.assertEqual(self.verdict(0, "approved", rid=b), 200)
            self.assertEqual(self.verdict(1, "approved", rid=b), 200)
            self.assertEqual(stripped("verdict.1.json", a), stripped("verdict.1.json", b))
        with self.subTest("a revision from changes to approved"):
            for number, finish in enumerate((lambda rid: self.done(rid=rid)[0],
                                             lambda rid: self.verdict(1, "approved", rid=rid))):
                self.start(self.plan, self.spec2)
                rid = self.rid
                self.assertEqual(self.verdict(0, "approved", rid=rid), 200)
                self.assertEqual(self.verdict(1, "changes", "rework", rid=rid), 200)
                self.assertIn(finish(rid), (200,))
                if number == 0:
                    first = stripped("revision.1.1.json", rid)
                else:
                    self.assertEqual(first, stripped("revision.1.1.json", rid))


class CompassWorks(DoneProject):
    def works(self, newest, notes):
        """`reviewlib.compass_works` for sends 1..`newest` and the notes files
        `[(index, status)]`; each status is written as given."""
        directory = reviewlib.review_dir(self.vault)
        for path in list(directory.glob(f"{self.rid}.notes.*")) + list(directory.glob(f"{self.rid}.send.*")):
            path.unlink()
        for n in range(1, newest + 1):
            self.write_send(self.rid, n, index=1, file=self.rel(self.page))
        for index, status in notes:
            self.write_notes(self.rid, [make_note("n1")], index=index, file=self.rel(self.page), status=status)
        return reviewlib.compass_works(self.request_file())

    def test_compass_works_reads_the_done_status_by_type_state_and_send_number_across_notes_files(self):
        """Adversarial where: a status field of the wrong type is taken as
        Compass being done (a bool `after_send` counts as 1, a numeric string as
        a number), the comparison is off by one at the newest send, a done status
        written for an older send frees Done, a `working` state with the right
        number frees it, or the notes files of a record and its page are read as
        if only one of them counted."""
        def done(after):
            return {"state": "done", "text": "Ready", "step": None, "of": None, "after_send": after}

        working = {**done(1), "state": "working"}
        rows = [
            ("no send at all", 0, [(1, working)], False),
            ("a send and no notes file", 1, [], True),
            ("a send, a notes file with no status", 1, [(1, None)], True),
            ("done for the newest send", 1, [(1, done(1))], False),
            ("done for a later number than the newest send", 1, [(1, done(2))], False),
            ("done for the send before the newest", 2, [(1, done(1))], True),
            ("done for no send", 1, [(1, done(0))], True),
            ("a bool after_send", 1, [(1, done(True))], True),
            ("a numeric string after_send", 1, [(1, done("1"))], True),
            ("a missing after_send", 1, [(1, {k: v for k, v in done(1).items() if k != "after_send"})], True),
            ("a working state with the right number", 1, [(1, working)], True),
            ("a status that is a word", 1, [(1, "done")], True),
            ("the page done, the record without status", 1, [(1, done(1)), (0, None)], False),
            ("the record done for an older send, the page done for the newest", 2, [(0, done(1)), (1, done(2))], False),
            ("the record done for the newest, the page working", 1, [(0, done(1)), (1, working)], False),
            ("both files done for the send before the newest", 2, [(0, done(1)), (1, done(1))], True),
        ]
        self.start(self.doc, self.page)
        for name, newest, notes, expected in rows:
            with self.subTest(name):
                self.assertEqual(self.works(newest, notes), expected)
        with self.subTest("a notes file that is not whole JSON"):
            self.works(1, [])
            reviewlib.notes_path(self.request_file(), 1).write_text('{"notes": [', encoding="utf-8")
            self.assertTrue(reviewlib.compass_works(self.request_file()))


if __name__ == "__main__":
    unittest.main()
