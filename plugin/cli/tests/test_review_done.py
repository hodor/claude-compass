"""Tests for Finish review: a button on the review bar that approves the review and closes
it, so `compass review` ends with `closed` and the page shows the review is
finished and asks for no more sends.

The interface these tests hold the builder to (builds on `reviewlib`, the note
service of `test_review_serve.py` and the review bar of `test_review_web.py`).

    reviewlib.finish(request_path)
        Approves every listed document whose current verdict is not `approved`,
        then writes `<id>.closed`. A document with no answer gets the answer
        `answer_document` writes (`<id>.verdict.json` when it covers the whole
        review and nothing was answered before, else `<id>.verdict.<n>.json`); a
        document whose current verdict is `changes` gets the next
        `<id>.revision.<i>.<k>.json` approving it; a record and the page beside
        it are approved together; a document already approved gets no file. The
        decision, the writes and `<id>.closed` are one step under the review's
        answer lock. Returns the sorted positions it wrote an answer or revision
        for. Raises `reviewlib.AnswerRefused` and writes nothing when
          - the review is closed (`reviewlib.is_closed`: the closed marker, or a
            revisable review whose newest answer is `REVISE_SECONDS` old, or a
            newer review that lists a document of it): reason `closed`;
          - Compass works: a send exists (`<id>.send.<n>.json`) and no notes file
            of the review carries `status.state` `done` with an `after_send` of
            at least the newest send's number. A send a waiter has not handed on
            yet counts as work to do: reason `working`.

    POST /r/<id>/<token>/done        body `{}` (a JSON object with no key; any
        key, or a body that is not a JSON object, answers 400). Runs
        `reviewlib.finish` and answers 200 `{"type": "finished", "documents":
        [positions written]}`. It answers 409 while Compass works and 410 when
        the review is closed (a second Done included), writing nothing; a wrong
        token, Host or Origin answers 403 as the other bar routes do.

    GET  /r/<id>/<token>             the review bar. An open review's bar holds
        exactly one control `data-action="done"` whose accessible name is "Finish review"; it is
        `disabled` while Compass works (the same test as `finish`). A closed
        review's bar answers 200 (a closed review was 410 before), says "Review
        finished", and every `data-action="done"`, `approve` and `changes`
        control it holds is `disabled`. An unknown or withdrawn review's bar
        stays 404.

    GET  /r/<id>/<i>/<token>/events  a stream that is open when Done is pressed
        sends the frame `{"type": "finished"}` within a second.

    Every write to a closed review is refused with a 4xx and writes nothing: a
    `notes` message, a `send` message and an `answer` message
    (`{"type": "answer", "id", "choice", "text"}`) to the page's `/message`
    route, a verdict, and a second Done.

    plugin/skills/web-review/SKILL.md says that on `closed <id>` after Done the
    agent stops waiting on the review and runs no `--close`.

Adversarial themes: a Done that approves the clicked document only, leaves the
page half of a record and page pair as it was, or writes `.closed` before the
answers; a Done that closes while Compass still works on a send; a second or
racing Done that writes a second answer, a revision or a second marker; a Done
for another review's token, a foreign origin or a body carrying a verdict; a
Done on a review past its revision window; a finished review that still takes a
note, an answer or a send; a reload that answers 410 where the person expects to
see the review finished, or that shows an unknown review as finished; a Done
control that stays on during a round or after the close; a skill that tells the
agent to close a review the page already closed.
"""

import json
import os
import re
import sys
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests import test_review_web as web_tests  # noqa: E402
from tests.test_review_notes import make_note  # noqa: E402
from tests.test_review_serve import EventStream, http_request, token_for  # noqa: E402

SKILL = Path(__file__).resolve().parents[2] / "skills" / "web-review" / "SKILL.md"
NEGATION = re.compile(r"\b(no|not|never|without|don't|do not)\b", re.IGNORECASE)
STREAM_SECONDS = 3.0


def controls(text, action):
    """The opening tags of the bar's controls that carry `data-action=<action>`."""
    return re.findall(rf'<[^>]*data-action="{action}"[^>]*>', text)


def is_off(tag):
    return re.search(r"\bdisabled\b", tag) is not None


class DoneProject(web_tests.WebProject):
    """A committed project reviewed in the browser; Done is posted to the bar."""

    def done(self, body=None, **kw):
        return self.route("done", {} if body is None else body, **kw)

    def start(self, *docs, **kw):
        """A web review of `docs` whose pages have every question answered, so the
        tests of Finish review meet no open question."""
        request = super().start(*docs, **kw)
        self.answer_questions(request)
        return request

    def answer_questions(self, request):
        located = reviewlib.locate(self.vault, request)
        for index, (rel, page) in enumerate(located[1]):
            if rel.lower().endswith(".html"):
                for answer_id, about in reviewlib.page_answers(page.read_text(encoding="utf-8")):
                    reviewlib.save_answer(self.request_file(), index, answer_id, "yes", "", about)

    def request_file(self, rid=None):
        return reviewlib.review_dir(self.vault) / f"{rid or self.rid}.request.json"

    def closed(self, rid=None):
        return reviewlib.closed_path(self.request_file(rid)).exists()

    def current(self, request):
        return reviewlib.current_verdicts(self.request_file(), request)

    def begin_send_round(self, page_index, after_send=None):
        """A notes file and a send of the document at `page_index`, handed on
        by a waiter when `taken`; with `after_send` the notes file carries a
        done status written for that send."""
        rel = self.rel(self.page)
        status = None if after_send is None else {"state": "done", "text": "Ready", "step": None, "of": None,
                                                  "after_send": after_send}
        self.write_notes(self.rid, [make_note("n1")], index=page_index, file=rel, status=status)
        self.write_send(self.rid, 1, index=page_index, file=rel)
        self.answer_questions(reviewlib.read_json(self.request_file()))


class Finishing(DoneProject):
    def test_done_on_a_one_document_review_approves_and_closes_and_the_waits_end_on_it(self):
        """Adversarial where: Done closes the review with no answer (the waiter
        never sees approved), writes the answer to a partial file a one-document
        review does not read, writes the closed marker before the answer, or the
        wait after the answer does not end on `closed <id>`."""
        request = self.start(self.plan)
        status, answer = self.done()
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["type"], "finished")
        self.assertEqual(answer["documents"], [0])
        self.assertEqual(self.review_files(), [f"{self.rid}.verdict.json"])
        body = self.read("verdict.json")
        self.assertEqual((body["id"], body["verdict"]), (self.rid, "approved"))
        self.assertTrue(reviewlib.valid_verdict(body, request))
        self.assertTrue(self.closed())
        code, out, err = self.wait_for(self.rid)
        self.assertEqual(code, 0, (out, err))
        self.assertIn('"verdict": "approved"', out)
        self.assertNotIn(f"closed {self.rid}", out)
        code, out, err = self.wait_for(self.rid)
        self.assertEqual(code, 0, (out, err))
        self.assertEqual([line for line in out.splitlines() if line.startswith("closed ")], [f"closed {self.rid}"])

    def test_done_approves_what_is_open_revises_what_asked_for_changes_and_leaves_what_is_approved(self):
        """Adversarial where: Done approves only the document the person was on,
        writes a second answer instead of a revision for the document that asked
        for changes, rewrites a document already approved, or approves the page
        half of a record and page pair without the record half."""
        with self.subTest("two documents, one answered Needs changes"):
            request = self.start(self.plan, self.spec2)
            self.assertEqual(self.verdict(1, "changes", "rework"), 200)
            self.assertEqual(self.wait_for(self.rid)[0], 0)
            status, answer = self.done()
            self.assertEqual(status, 200, answer)
            self.assertEqual(answer["documents"], [0, 1])
            self.assertEqual(self.review_files(), [f"{self.rid}.revision.1.1.json", f"{self.rid}.verdict.0.json",
                                                   f"{self.rid}.verdict.1.json"])
            first = self.read("verdict.0.json")
            self.assertEqual([(e["index"], e["verdict"]) for e in first["files"]], [(0, "approved")])
            revision = self.read("revision.1.1.json")
            self.assertEqual((revision["revision"], revision["files"][0]["index"], revision["verdict"]), (1, 1, "approved"))
            self.assertEqual(self.read("verdict.1.json")["verdict"], "changes")
            self.assertEqual(self.current(request), {0: "approved", 1: "approved"})
            self.assertTrue(self.closed())
            code, out, _ = self.wait_for(self.rid)
            self.assertIn(f"file {self.rel(self.plan)} approved", out)
            self.assertIn(f"revised {self.rel(self.spec2)}: changes -> approved", out)
            code, out, _ = self.wait_for(self.rid)
            self.assertIn(f"closed {self.rid}", out)
        with self.subTest("a record and its page answered Needs changes, a plan not answered"):
            request = self.start(self.plan, self.doc, self.page)
            self.assertEqual(self.verdict(2, "changes", "rework both"), 200)
            status, answer = self.done()
            self.assertEqual(status, 200, answer)
            self.assertEqual(answer["documents"], [0, 1, 2])
            self.assertEqual(self.current(request), {0: "approved", 1: "approved", 2: "approved"})
            self.assertEqual(sorted(n for n in self.review_files() if ".revision." in n),
                             [f"{self.rid}.revision.1.1.json", f"{self.rid}.revision.2.1.json"])
            self.assertTrue(self.closed())
        with self.subTest("every document already approved gets no new file"):
            request = self.start(self.plan, self.spec2)
            self.assertEqual(self.verdict(0, "approved"), 200)
            self.assertEqual(self.verdict(1, "approved"), 200)
            before = self.review_files()
            status, answer = self.done()
            self.assertEqual(status, 200, answer)
            self.assertEqual(answer["documents"], [])
            self.assertEqual(self.review_files(), before)
            self.assertEqual(self.current(request), {0: "approved", 1: "approved"})
            self.assertTrue(self.closed())

    def test_finish_in_reviewlib_writes_the_answers_then_the_marker_and_refuses_a_closed_review(self):
        """Adversarial where: `finish` is reachable only through the route (the
        library has no function a command or the add-on can call), returns
        nothing the caller can use, or a second call on the closed review writes
        again instead of raising `closed`."""
        request = self.start(self.plan, self.spec2)
        path = self.request_file()
        self.assertEqual(reviewlib.finish(path), [0, 1])
        self.assertEqual(self.review_files(), [f"{self.rid}.verdict.json"])
        self.assertEqual(self.current(request), {0: "approved", 1: "approved"})
        self.assertTrue(self.closed())
        before = self.snapshot()
        with self.assertRaises(reviewlib.AnswerRefused) as caught:
            reviewlib.finish(path)
        self.assertEqual(caught.exception.reason, "closed")
        self.assertEqual(self.snapshot(), before)


class Working(DoneProject):
    def test_done_is_refused_while_compass_works_on_a_send_and_taken_again_once_it_reports_done(self):
        """Adversarial where: Done closes the review under a send Compass is
        still answering (the answer lands in a closed review), counts only a send
        a waiter already handed on, takes a done status written for an earlier
        send as the answer to this one, or stays refused after Compass reports
        done for the newest send."""
        self.start(self.doc, self.page)
        page_index = 1
        marker = self.send_taken_path(self.rid, 1)
        rows = [
            ("a send nobody has handed on yet", None, False),
            ("a send handed on, no status", None, True),
            ("a send handed on, a done status written for no send", 0, True),
            ("a send not handed on, a done status written for no send", 0, False),
        ]
        for name, after_send, taken in rows:
            with self.subTest(name):
                self.begin_send_round(page_index, after_send)
                if taken:
                    marker.write_bytes(b"")
                else:
                    marker.unlink(missing_ok=True)
                bar = self.bar()[2]
                self.assertEqual(len(controls(bar, "done")), 1)
                self.assertTrue(is_off(controls(bar, "done")[0]), controls(bar, "done"))
                before = self.snapshot()
                status, answer = self.done()
                self.assertEqual(status, 409, answer)
                self.assertEqual(self.snapshot(), before)
                self.assertFalse(self.closed())
                with self.assertRaises(reviewlib.AnswerRefused) as caught:
                    reviewlib.finish(self.request_file())
                self.assertEqual(caught.exception.reason, "working")
                self.assertEqual(self.snapshot(), before)
        with self.subTest("Compass reports done for the newest send"):
            self.begin_send_round(page_index, after_send=1)
            marker.write_bytes(b"")
            bar = self.bar()[2]
            self.assertFalse(is_off(controls(bar, "done")[0]), controls(bar, "done"))
            status, answer = self.done()
            self.assertEqual(status, 200, answer)
            self.assertTrue(self.closed())


class Refusing(DoneProject):
    def test_after_done_a_note_an_answer_a_send_a_verdict_and_a_second_done_are_refused_and_write_nothing(self):
        """Adversarial where: the closed review keeps taking what the page posts
        (a note, an answer or a send lands in files nobody reads, or a send
        makes a waiter print a round of a finished review), a changed verdict
        becomes a revision, or a second Done writes again."""
        self.start(self.doc, self.page)
        self.assertEqual(self.done()[0], 200)
        before = self.snapshot()
        page = f"/r/{self.rid}/1/{self.token()}/message"
        messages = {
            "a notes message": {"type": "notes", "rev": 1, "notes": [make_note("n9")]},
            "an answer message": {"type": "answer", "id": "q1", "choice": "yes", "text": "late words"},
            "a send message": {"type": "send", "n": 1, "at": "2026-01-02T10:00:00+00:00", "notes": []},
        }
        for name, message in messages.items():
            with self.subTest(name):
                status, _, _ = http_request(self.service.port, "POST", page, body=message)
                self.assertTrue(400 <= status < 500, status)
        with self.subTest("a changed verdict"):
            self.assertEqual(self.verdict(0, "changes", "late"), 410)
        with self.subTest("a second Done"):
            status, answer = self.done()
            self.assertEqual(status, 410, answer)
        self.assertEqual(self.snapshot(), before)

    def test_done_past_the_revision_window_is_refused_and_writes_nothing(self):
        """Adversarial where: the route checks only for the closed marker, so a
        review whose newest answer is over a day old (closed by
        `reviewlib.is_closed` with no marker) takes a revision to approved and a
        marker the review never had."""
        request = self.start(self.plan)
        self.assertEqual(self.verdict(0, "changes", "rework"), 200)
        path = reviewlib.review_dir(self.vault) / f"{self.rid}.verdict.json"
        body = json.loads(path.read_text(encoding="utf-8"))
        body["at"] = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        path.write_text(json.dumps(body), encoding="utf-8")
        self.assertTrue(reviewlib.is_closed(self.request_file(), request))
        self.assertFalse(self.closed())
        before = self.snapshot()
        status, answer = self.done()
        self.assertEqual(status, 410, answer)
        self.assertEqual(self.snapshot(), before)
        with self.assertRaises(reviewlib.AnswerRefused) as caught:
            reviewlib.finish(self.request_file())
        self.assertEqual(caught.exception.reason, "closed")
        self.assertEqual(self.review_files(), [f"{self.rid}.verdict.json"])

    def test_done_refuses_a_foreign_token_host_origin_and_a_body_that_is_not_empty(self):
        """Adversarial where: the Done route forgets the token check, takes the
        token of another review, answers a foreign Host or Origin or a POST with
        no Origin (any page on the machine can close a review), or reads a
        `verdict` or a `document` from the body and so approves what the person
        did not choose."""
        self.start(self.plan, self.spec2)
        before = self.snapshot()
        other = token_for(self.secret(), self.rid + "-other")
        cases = {
            "wrong token": ({}, {"token": "0" * 64}, 403),
            "another review's token": ({}, {"token": other}, 403),
            "foreign origin": ({"origin": "http://evil.example"}, {}, 403),
            "no origin": ({"origin": None}, {}, 403),
            "foreign host": ({"host": "evil.example"}, {}, 403),
        }
        for name, (headers, options, wanted) in cases.items():
            with self.subTest(name):
                token = options.get("token", self.token())
                path = f"/r/{self.rid}/{token}/done"
                status, _, _ = http_request(self.service.port, "POST", path, body={}, **headers)
                self.assertEqual(status, wanted)
        for name, body in {"a verdict": {"verdict": "approved"}, "a document": {"document": 0},
                           "a list": [], "not JSON": b"approve it"}.items():
            with self.subTest(name):
                status, _ = self.done(body)
                self.assertEqual(status, 400)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.closed())

    def test_two_dones_at_once_write_one_set_of_answers(self):
        """Adversarial where: a double click races two writers past the closed
        check, so a document gets an answer and then a revision, or the marker
        is written twice."""
        request = self.start(self.plan)
        gate = threading.Barrier(8)
        statuses = []

        def click():
            gate.wait()
            statuses.append(self.done()[0])

        threads = [threading.Thread(target=click) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(sorted(statuses), [200] + [410] * 7)
        self.assertEqual(self.review_files(), [f"{self.rid}.verdict.json"])
        self.assertEqual(self.current(request), {0: "approved"})


class Reload(DoneProject):
    def test_a_reload_of_a_closed_review_shows_it_finished_and_an_open_one_does_not(self):
        """Adversarial where: the bar of a closed review answers 410 so the
        person sees an error instead of the finished review, a finished bar
        still offers Finish review, Approve or Needs changes, an open bar already says it
        is finished or has no Finish review, a review closed by the agent's `--close`
        shows as open, or an unknown or withdrawn review is shown as finished."""
        self.start(self.plan, self.spec2)
        status, _, text = self.bar()
        self.assertEqual(status, 200)
        self.assertNotIn('class="finished"', text)
        done = re.findall(r'<button[^>]*data-action="done"[^>]*aria-label="([^"]*)"', text)
        self.assertEqual(done, ["Finish review"])
        self.assertFalse(any(is_off(tag) for tag in controls(text, "done")))
        self.assertEqual(self.done()[0], 200)
        status, _, text = self.bar()
        self.assertEqual(status, 200)
        self.assertIn('<p class="finished" role="status">Review finished: closed, read-only</p>', text)
        for action in ("done", "approve", "changes"):
            for tag in controls(text, action):
                self.assertTrue(is_off(tag), (action, tag))
        self.assertEqual(len(controls(text, "done")), 1)
        with self.subTest("closed by the agent's --close"):
            self.start(self.plan)
            self.assertEqual(self.verdict(0, "approved"), 200)
            code, out, _ = self.review("--close", self.rid)
            self.assertEqual(code, 0, out)
            status, _, text = self.bar()
            self.assertEqual(status, 200)
            self.assertIn('class="finished"', text)
            self.assertTrue(all(is_off(tag) for tag in controls(text, "done")))
        with self.subTest("an unknown review"):
            status, _, text = self.bar(rid="nope", token=token_for(self.secret(), "nope"))
            self.assertEqual(status, 404)
            self.assertNotIn("Review finished", text)
        with self.subTest("a withdrawn review"):
            self.start(self.spec2)
            self.request_file().unlink()
            status, _, text = self.bar()
            self.assertEqual(status, 404)
            self.assertNotIn("Review finished", text)

    def test_done_tells_a_page_whose_stream_is_open_that_the_review_is_finished(self):
        """Adversarial where: the stream just ends when the review closes, so a
        page that stays open keeps offering Send and takes a note into a closed
        review until the person reloads it."""
        self.start(self.doc, self.page)
        page = f"/r/{self.rid}/1/{self.token()}"
        self.assertEqual(http_request(self.service.port, "GET", page)[0], 200)
        stream = EventStream(self.service.port, page + "/events")
        self.addCleanup(stream.close)
        self.assertEqual(stream.status, 200)
        time.sleep(0.6)
        self.assertIsNone(stream.wait_for(lambda m: m.get("type") == "finished", 0.5), "finished before Done")
        self.assertEqual(self.done()[0], 200)
        got = stream.wait_for(lambda m: m.get("type") == "finished", STREAM_SECONDS)
        self.assertIsNotNone(got, "the open stream was not told the review is finished")


class Skill(unittest.TestCase):
    def test_the_skill_says_that_closed_after_done_ends_the_waiting_and_runs_no_close(self):
        """Adversarial where: the skill is silent on `closed <id>` after Finish review, so
        the agent keeps waiting on a finished review or runs `--close` on a
        review the page already closed; or it still tells the agent to run
        `--close` with no condition."""
        lines = SKILL.read_text(encoding="utf-8").splitlines()
        named = [line for line in lines if "closed <id>" in line]
        rule = [line for line in named if "Finish review" in line and "--close" in line and NEGATION.search(line)]
        stops = [line for line in rule if re.search(r"(?i)\bstop", line)]
        unconditional = [line for line in lines if "--close" in line and not NEGATION.search(line)]
        held = {"a line names `closed <id>`": len(named), "a line pairs Finish review with no --close": len(rule),
                "that line says the agent stops waiting": len(stops)}
        for what, count in held.items():
            with self.subTest(what):
                self.assertGreaterEqual(count, 1, what)
        self.assertEqual(unconditional, [])
