"""Tests for what a review page is told of Compass, derived from the review's
files and the turn records of the owning Claude Code session: a turn that runs
reads `working`, one that ended with work unfinished reads `stopped` with
Compass's last words, a review asked for after a `changes` answer reads
`handed_off`, and with no turn record a `working` status that nothing backs for
`reviewlib.STALL_SECONDS` reads `stopped`.

Adversarial themes: a page that reads working for ever after the agent left, a
status called stopped while a turn runs or a waiter waits, a send nobody can
take read as picked up, a hand-off taken from another session's review, a status
file that carries no time of its own, a dead process's mark read as a live one,
a wake that repeats, and a hook that blocks or speaks where it has nothing to do.
"""

import contextlib
import html
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from commands import turn  # noqa: E402
from tests.test_review_notes import NotesProject, make_note  # noqa: E402
from tests.test_review_serve import EventStream, ServeProject, http_request  # noqa: E402
from tests.test_review_web_next_version import ids_ahead  # noqa: E402

SESSION = "11111111-2222-3333-4444-555555555555"
OTHER = "99999999-2222-3333-4444-555555555555"

WORDS = "The planting plan comes as its own review. This record is written again after your answers there."
HOUR = 3600


# Windows gives the id of an ended process to a new one once no handle to it is open.
_ENDED = []


def dead_pid():
    """The id of a process that has ended, which no other process is given while
    the tests run on Windows."""
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    _ENDED.append(process)
    process.wait()
    return process.pid


class Stalls:
    """A review of a record and its page, both answered `changes` in one
    `<id>.verdict.json` a waiting command handed on, and a `working` status in
    the page's notes file that carries no time of its own."""

    def request_file(self, rid=None):
        return self.request_path(rid or self.rid)

    def stuck(self, rid=None, answered=None, word="changes", **status_extra):
        rid = rid or self.rid
        answered = answered or datetime.fromtimestamp(time.time() - 3 * HOUR, timezone.utc).isoformat()
        path = self.request_file(rid)
        request = json.loads(path.read_text(encoding="utf-8"))
        record, page = reviewlib.request_files(request)
        reviewlib.seen_path(path).touch()
        verdict = {
            "id": rid,
            "file": record,
            "verdict": word,
            "notes": "SPEC-001-x.md: The seed list is hard to read\nSPEC-001-x.html: The seed list is hard to read",
            "comments": [],
            "edited": [],
            "files": [{"file": name, "read": True, "verdict": word, "note": "The seed list is hard to read"}
                      for name in (record, page)],
            "at": answered,
        }
        reviewlib.verdict_path(path).write_text(json.dumps(verdict), encoding="utf-8")
        reviewlib.taken_path(path, None).write_bytes(b"")
        note = make_note("n1")
        note["resolved"] = False
        status = {"state": "working", "text": WORDS, "step": None, "of": None, "after_send": 0, "after_answers": 1,
                  **status_extra}
        self.write_notes(rid, [note], index=1, file=page, status=status, draft="")
        return path

    def quiet(self, seconds=2 * HOUR, rid=None):
        """Date every file of the review `seconds` back."""
        then = time.time() - seconds
        for path in reviewlib.review_dir(self.vault).glob(f"{rid or self.rid}.*"):
            os.utime(path, (then, then))

    def send_part(self, rid=None):
        return reviewlib.review_state(self.request_file(rid), only=("send",))["parts"]["send"]

    def shown(self, rid=None, **options):
        return reviewlib.read_shown_status(self.request_file(rid), **options)


class StoppedAfterAVerdict(Stalls, ServeProject):
    def test_the_files_of_a_review_left_working_with_no_word_read_stopped_with_the_last_words(self):
        path = self.stuck()
        self.quiet()
        self.assertEqual(self.send_part(), "stopped")
        shown = self.shown()
        self.assertEqual((shown["state"], shown["text"]), ("stopped", WORDS))
        self.assertFalse(reviewlib.compass_works(path))
        state = reviewlib.review_state(path)
        self.assertIn("finish", state["allowed"])
        self.assertEqual(state["parts"]["answer"], "taken")

    def test_reading_the_state_writes_nothing(self):
        self.stuck()
        self.quiet()
        before = self.review_snapshot()
        self.send_part()
        self.shown()
        self.assertEqual(self.review_snapshot(), before)

    def test_a_status_written_a_moment_ago_reads_working(self):
        self.stuck()
        self.assertEqual(self.shown()["state"], "working")
        self.assertEqual(self.send_part(), "idle")

    def test_ten_minutes_without_progress_is_the_boundary(self):
        start = 1767952800.0
        self.stuck(at="2026-01-09T10:00:00+00:00", answered="2026-01-09T09:20:00+00:00")
        self.quiet(time.time() - start + HOUR)
        self.assertEqual(reviewlib.STALL_SECONDS, 600)
        self.assertEqual(self.shown(now=start + 599)["state"], "working")
        self.assertEqual(self.shown(now=start + 600)["state"], "stopped")

    def test_the_table_and_the_library_hold_the_same_wait(self):
        self.assertEqual(reviewlib.load_machine()["stall_seconds"], reviewlib.STALL_SECONDS)
        self.assertEqual(reviewlib.load_machine()["revise_seconds"], reviewlib.REVISE_SECONDS)

    def test_a_verdict_handed_on_a_moment_ago_gives_an_old_status_ten_more_minutes(self):
        path = self.stuck()
        self.quiet()
        os.utime(reviewlib.taken_path(path, None))
        self.assertEqual(self.shown()["state"], "working")

    def test_a_running_waiting_command_keeps_the_review_working(self):
        path = self.stuck()
        self.quiet()
        reviewlib.waiter_path(path, os.getpid()).write_bytes(b"")
        self.assertEqual(self.shown()["state"], "working")

    def test_the_mark_of_a_dead_waiting_command_counts_for_nothing(self):
        path = self.stuck()
        reviewlib.waiter_path(path, dead_pid()).write_bytes(b"")
        self.quiet()
        self.assertEqual(self.shown()["state"], "stopped")

    def test_the_wait_command_marks_itself_while_it_runs_and_a_killed_one_stops_counting(self):
        path = self.stuck()
        process = self.run_compass("--wait", self.rid, "--timeout", "60")
        deadline = time.monotonic() + 30
        while not reviewlib.has_live_waiter(path) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(reviewlib.has_live_waiter(path), "the waiting command left no mark")
        process.kill()
        process.wait()
        self.assertFalse(reviewlib.has_live_waiter(path))

    def test_a_wait_that_ends_takes_its_mark_away(self):
        path = self.stuck()
        code, out, err = self.review("--wait", self.rid, "--timeout", "0.2")
        self.assertEqual(code, 1, (out, err))
        self.assertEqual(list(path.parent.glob(f"{self.rid}.waiter.*")), [])

    def test_a_newer_review_of_the_document_ends_the_stall(self):
        self.stuck()
        self.quiet()
        with ids_ahead(1):
            self.send(str(self.doc), str(self.page))
        self.assertNotEqual(self.shown()["state"], "stopped")
        self.assertNotEqual(self.send_part(), "stopped")

    def test_new_progress_ends_the_stall_and_carries_its_time(self):
        path = self.stuck()
        self.quiet()
        before = time.time()
        reviewlib.set_progress(path, "working", "Writing the record again")
        status = self.read_notes(self.rid, 1)["status"]
        stamp = datetime.fromisoformat(status["at"]).timestamp()
        self.assertGreaterEqual(stamp, before - 1)
        self.assertEqual(self.shown()["state"], "working")

    def test_a_status_kept_beside_a_review_with_no_notes_stops_too(self):
        path = self.stuck()
        self.notes_path(self.rid, 1).unlink()
        reviewlib.set_progress(path, "working", WORDS)
        self.quiet()
        stored = json.loads(reviewlib.progress_path(path).read_text(encoding="utf-8"))
        stored.pop("at")
        reviewlib.progress_path(path).write_text(json.dumps(stored), encoding="utf-8")
        self.quiet()
        self.assertEqual((self.shown()["state"], self.shown()["text"]), ("stopped", WORDS))


class NoStallWithoutAVerdict(NotesProject):
    def test_a_send_round_with_an_old_working_status_still_reads_working(self):
        rid = self.start_review([make_note("n1")])
        self.write_send(rid)
        self.send_taken_path(rid).write_bytes(b"")
        path = self.request_path(rid)
        reviewlib.set_progress(path, "working", "Answering the note")
        later = time.time() + 5 * HOUR
        self.assertEqual(reviewlib.read_shown_status(path, now=later)["state"], "working")
        self.assertTrue(reviewlib.send_round_open(path))


class StalledSendRound(Stalls, ServeProject):
    def test_a_round_left_open_by_an_agent_that_left_after_the_verdict_frees_the_human_and_keeps_the_round(self):
        path = self.stuck()
        record = reviewlib.request_files(json.loads(path.read_text(encoding="utf-8")))[1]
        self.write_send(self.rid, 1, index=1, file=record)
        self.send_taken_path(self.rid).write_bytes(b"")
        reviewlib.set_progress(path, "working", WORDS)
        later = time.time() + HOUR
        self.assertEqual(reviewlib.review_state(path, now=later, only=("send",))["parts"]["send"], "stopped")
        self.assertTrue(reviewlib.send_round_open(path), "the agent's round stays open to its edits")

    def test_a_send_saved_after_the_last_progress_still_waits_for_compass(self):
        path = self.stuck()
        self.quiet()
        record = reviewlib.request_files(json.loads(path.read_text(encoding="utf-8")))[1]
        self.write_send(self.rid, 1, index=1, file=record)
        self.assertEqual(self.send_part(), "saved_waiting")


class Turns(Stalls):
    """A review owned by `SESSION`, whose turn record the test writes."""

    def turns_dir(self):
        return reviewlib.review_dir(self.vault)

    def record(self, state, ago=0, session=SESSION, pid=None, last="", started_ago=None, ended_ago=None,
               prior_ago=None):
        path = reviewlib.turn_path(self.turns_dir(), session)
        path.parent.mkdir(parents=True, exist_ok=True)
        now = time.time()
        at = now - ago
        ended = now - ended_ago if ended_ago is not None else None if state == "running" else at
        path.write_text(json.dumps({"state": state, "at": at, "ended_at": ended,
                                    "started_at": None if started_ago is None else now - started_ago,
                                    "prior_started_at": None if prior_ago is None else now - prior_ago,
                                    "pid": pid, "last": last}), encoding="utf-8")

    def owned(self, **options):
        path = self.stuck(**options)
        reviewlib.set_owner(path, SESSION)
        return path

    def taken_ago(self, seconds):
        then = time.time() - seconds
        os.utime(reviewlib.taken_path(self.request_file(), None), (then, then))

    def newer_review(self, session=SESSION):
        with ids_ahead(1), mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": session}):
            request = self.send(str(self.spec2))
        return request["id"]

    def page_name(self):
        return reviewlib.request_files(json.loads(self.request_file().read_text(encoding="utf-8")))[1]

    def send_note(self, taken=False, n=1):
        self.write_send(self.rid, n, index=1, file=self.page_name())
        if taken:
            self.send_taken_path(self.rid, n).write_bytes(b"")

    def drop_notes(self):
        self.write_notes(self.rid, [], index=1, file=self.page_name(), draft="",
                         status={"state": "working", "text": "", "step": None, "of": None,
                                 "after_send": 0, "after_answers": 1})


class TurnOfTheSession(Turns, ServeProject):
    def test_sending_a_review_records_the_session_that_asked_for_it(self):
        with ids_ahead(1), mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": SESSION}):
            request = self.send(str(self.spec2))
        path = self.request_file(request["id"])
        self.assertEqual(reviewlib.read_owner(path), SESSION)
        self.assertNotIn("session", request)

    def test_a_running_turn_reads_working_however_old_the_status_is(self):
        path = self.owned()
        self.quiet()
        self.record("running")
        self.assertEqual(self.shown()["state"], "working")
        self.assertEqual(reviewlib.review_state(path, only=("send",))["parts"]["send"], "idle")

    def test_a_running_turn_reads_a_taken_send_as_working_with_no_progress_written(self):
        self.owned()
        self.send_note(taken=True)
        self.record("running")
        self.assertEqual(self.send_part(), "working")

    def test_a_turn_that_ended_after_a_changes_answer_reads_stopped_at_once_with_the_progress_text(self):
        self.owned()
        self.record("ended", last="Waiting for the seeds")
        self.assertEqual(self.send_part(), "stopped")
        shown = self.shown()
        self.assertEqual((shown["state"], shown["last"]), ("stopped", WORDS))

    def test_with_no_progress_text_the_last_words_are_the_turns(self):
        self.owned()
        self.drop_notes()
        self.record("ended", last="The render\nis   running")
        self.assertEqual(self.shown()["last"], "The render is running")

    def test_an_answer_just_handed_on_reads_taken_before_the_first_tool_runs(self):
        self.owned()
        self.record("ended", ago=HOUR)
        self.taken_ago(1)
        self.assertEqual(self.shown()["state"], "taken")

    def test_an_approval_leaves_nothing_to_wait_for_once_the_turn_ends(self):
        self.owned(word="approved")
        self.record("ended")
        self.assertEqual(self.send_part(), "idle")

    def test_a_round_answered_with_no_open_note_is_done_when_the_turn_ends(self):
        self.owned()
        self.drop_notes()
        self.send_note(taken=True)
        self.record("ended")
        self.assertEqual(self.send_part(), "done")

    def test_a_round_with_an_open_note_is_stopped_when_the_turn_ends(self):
        self.owned()
        self.send_note(taken=True)
        self.record("ended")
        self.assertEqual(self.send_part(), "stopped")

    def test_a_finished_round_stays_done_while_a_later_turn_runs(self):
        self.owned()
        self.drop_notes()
        self.send_note(taken=True)
        self.record("ended")
        reviewlib.settle(self.turns_dir(), SESSION)
        self.record("running")
        self.assertEqual(self.send_part(), "done")

    def test_a_round_whose_notes_cannot_be_read_is_not_marked_finished(self):
        """Adversarial where: a torn notes file reads as one with no open note."""
        path = self.owned()
        self.send_note(taken=True)
        self.record("ended")
        notes = reviewlib.notes_path(path, 1)
        whole = notes.read_bytes()
        notes.write_bytes(whole[:-9])
        reviewlib.settle(self.turns_dir(), SESSION)
        notes.write_bytes(whole)
        self.assertFalse(reviewlib.settled_path(path).exists())

    def test_a_round_left_unfinished_reads_stopped_in_a_later_turn_until_compass_writes_progress(self):
        """Adversarial where: any later work of the session reads as work on this review."""
        path = self.owned()
        self.send_note(taken=True)
        self.record("ended")
        reviewlib.settle(self.turns_dir(), SESSION)
        self.record("running", ended_ago=0, started_ago=0)
        self.assertEqual(self.send_part(), "stopped")
        time.sleep(0.05)
        reviewlib.set_progress(path, "working", "Back on the note")
        self.assertEqual(self.send_part(), "working")

    def test_a_send_that_no_turn_and_no_waiter_can_take_reads_unheard(self):
        self.owned()
        self.send_note()
        self.record("ended")
        self.assertEqual(self.send_part(), "saved_unheard")

    def test_a_send_with_a_waiter_reads_saved(self):
        path = self.owned()
        self.send_note()
        self.record("ended")
        reviewlib.waiter_path(path, os.getpid()).write_bytes(b"")
        self.assertEqual(self.send_part(), "saved_waiting")

    def test_a_session_that_ended_reads_as_not_running(self):
        self.owned()
        self.record("closed")
        self.assertEqual(self.shown()["state"], "session_gone")
        self.assertEqual(self.send_part(), "stopped")

    def test_a_session_whose_process_is_gone_reads_as_not_running(self):
        self.owned()
        self.record("running", pid=dead_pid())
        self.assertEqual(self.shown()["state"], "session_gone")

    def test_a_turn_with_no_event_for_a_quarter_hour_reads_as_stopped(self):
        self.owned()
        self.record("running", ago=reviewlib.TURN_QUIET_SECONDS + 1)
        self.taken_ago(HOUR)
        self.assertEqual(self.shown()["state"], "stopped")

    def test_a_wake_with_no_turn_after_two_minutes_reads_unheard(self):
        self.owned()
        self.send_note()
        self.record("woken", ago=1)
        self.assertEqual(self.send_part(), "saved_waiting")
        self.record("woken", ago=reviewlib.WAKE_GRACE_SECONDS + 1)
        self.assertEqual(self.send_part(), "saved_unheard")


class WorkingIsOfTheReview(Turns, ServeProject):
    """`working` needs activity on the review: a `working` status Compass wrote
    in the running turn, or a running turn that began after the newest answer
    and is the first since the answer was handed on."""

    def test_an_old_answer_reads_stopped_while_the_session_runs_on_other_work(self):
        """Adversarial where: an answer of eleven hours ago reads as worked on
        because its session is busy."""
        self.owned(answered=datetime.fromtimestamp(time.time() - 11 * HOUR, timezone.utc).isoformat())
        self.quiet(11 * HOUR)
        self.record("running", ended_ago=2 * HOUR, started_ago=60)
        self.assertEqual(self.shown()["state"], "stopped")
        self.assertEqual(self.send_part(), "stopped")

    def test_the_turn_that_an_answer_woke_reads_working_with_no_progress_written(self):
        """Adversarial where: the turn on the answer reads as idle until its
        first progress write."""
        self.owned()
        self.quiet()
        self.taken_ago(5)
        self.record("running", ended_ago=4 * HOUR, started_ago=10)
        self.assertEqual(self.shown()["state"], "working")

    def test_a_turn_that_began_before_the_answer_reads_taken_until_it_writes_progress(self):
        """Adversarial where: a long turn on other work claims an answer that
        arrived in its middle, or reads stopped while the answer is in its hands."""
        path = self.owned(answered=datetime.fromtimestamp(time.time() - 60, timezone.utc).isoformat())
        self.quiet()
        self.taken_ago(5)
        self.record("running", ended_ago=4 * HOUR, started_ago=HOUR)
        self.assertEqual(self.shown()["state"], "taken")
        reviewlib.set_progress(path, "working", "Rewriting")
        self.assertEqual(self.shown()["state"], "working")

    def turn_field(self, name):
        return reviewlib.read_turn(self.turns_dir(), SESSION)[name]

    def move(self, state, **options):
        time.sleep(0.05)
        reviewlib.write_turn(self.turns_dir(), SESSION, state, **options)

    def test_a_turn_begins_when_the_session_stops_being_idle_and_anew_when_woken(self):
        """Adversarial where: every tool event moves the start of the turn, or a
        wake during a running turn makes that turn a new one."""
        self.move("running")
        first = self.turn_field("started_at")
        self.assertIsNotNone(first)
        self.move("running")
        self.move("woken")
        self.assertEqual(self.turn_field("started_at"), first)
        self.move("running")
        self.move("ended")
        self.move("woken")
        woken = self.turn_field("started_at")
        self.assertGreater(woken, first)
        self.assertEqual(self.turn_field("prior_started_at"), first)
        self.move("running")
        self.assertEqual(self.turn_field("started_at"), woken)

    def test_a_prompt_after_a_turn_that_left_background_work_begins_a_new_turn(self):
        """Adversarial where: the turn that stopped with a server still running
        and every later prompt read as one turn."""
        self.move("running")
        first = self.turn_field("started_at")
        self.move("running", stopped=True)
        self.assertEqual(self.turn_field("started_at"), first)
        self.assertIsNone(self.turn_field("ended_at"))
        self.move("running", prompted=True)
        self.assertGreater(self.turn_field("started_at"), first)
        self.assertGreater(self.turn_field("ended_at"), first)
        self.assertEqual(self.turn_field("prior_started_at"), first)

    def test_a_prompt_typed_into_a_running_turn_leaves_the_turn_as_it_was(self):
        self.move("running")
        first = self.turn_field("started_at")
        self.move("running", prompted=True)
        self.assertEqual(self.turn_field("started_at"), first)
        self.assertIsNone(self.turn_field("ended_at"))

    def test_the_first_turn_begun_after_an_answer_reads_working_though_another_ended_since(self):
        """Adversarial where: the turn that was running when the answer came
        ends, and the one that does the work reads as stopped."""
        self.owned(answered=datetime.fromtimestamp(time.time() - 60, timezone.utc).isoformat())
        self.quiet()
        self.taken_ago(30)
        self.record("running", ended_ago=10, started_ago=5, prior_ago=HOUR)
        self.assertEqual(self.shown()["state"], "working")
        self.record("running", ended_ago=10, started_ago=5, prior_ago=20)
        self.assertEqual(self.shown()["state"], "stopped")


class AnEndedReviewNeverReadsWorking(Turns, ServeProject):
    def close(self):
        reviewlib.closed_path(self.request_file()).write_bytes(b"")

    def assert_not_working(self, path):
        shown = self.shown()
        self.assertNotEqual((shown or {}).get("state"), "working", shown)
        self.assertFalse(reviewlib.compass_works(path))

    def test_a_closed_review_whose_session_runs_does_not_read_working(self):
        path = self.owned()
        self.record("running")
        self.assertEqual(self.shown()["state"], "working")
        self.close()
        self.assert_not_working(path)

    def test_a_closed_review_with_no_turn_record_does_not_read_its_stored_working_status(self):
        """Adversarial where: the status file is passed on as it stands."""
        path = self.owned()
        self.close()
        self.assert_not_working(path)

    def test_a_replaced_review_does_not_read_working(self):
        path = self.owned()
        self.record("running")
        files = reviewlib.request_files(json.loads(path.read_text(encoding="utf-8")))
        with ids_ahead(1), mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": SESSION}):
            self.send(*[str(self.vault / name) for name in files])
        self.assertEqual(reviewlib.review_state(path, only=("lifecycle",))["parts"]["lifecycle"], "replaced")
        self.assert_not_working(path)


class HandedOff(Turns, ServeProject):
    def answer_review(self, rid):
        path = self.request_file(rid)
        reviewlib.verdict_path(path).write_text(json.dumps(
            {"id": rid, "verdict": "approved", "at": datetime.now(timezone.utc).isoformat()}), encoding="utf-8")
        reviewlib.closed_path(path).write_bytes(b"")

    def test_a_review_asked_for_after_the_answer_is_what_this_one_waits_for(self):
        path = self.owned()
        other = self.newer_review()
        self.record("ended")
        shown = self.shown()
        self.assertEqual((shown["state"], shown["waiting_on"]), ("handed_off", other))
        self.assertTrue(shown["title"])
        self.assertEqual(reviewlib.review_state(path, only=("send",))["parts"]["send"], "handed_off")
        self.assertFalse(reviewlib.compass_works(path))

    def test_a_later_partly_answered_review_is_both_listed_and_waited_for(self):
        """Adversarial where: the judged state and the waiting list disagree on
        which review waits on the human."""
        self.owned()
        with ids_ahead(1), mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": SESSION}):
            other = self.send(str(self.spec2), str(self.plan))["id"]
        later = self.request_file(other)
        reviewlib.answer_document(later, json.loads(later.read_text(encoding="utf-8")), 0, "approved")
        self.assertIn(other, [w["id"] for w in reviewlib.list_waiting_reviews(self.vault)])
        self.record("ended")
        self.assertEqual(self.shown()["waiting_on"], other)

    def test_a_send_made_while_waiting_elsewhere_is_not_put_off(self):
        self.owned()
        self.newer_review()
        self.record("ended")
        self.send_note()
        self.assertEqual(self.send_part(), "saved_unheard")

    def test_another_sessions_review_is_not_waited_for(self):
        self.owned()
        self.newer_review(OTHER)
        self.record("ended")
        self.assertEqual(self.shown()["state"], "stopped")

    def test_once_the_other_review_is_answered_this_one_waits_no_more(self):
        self.owned()
        other = self.newer_review()
        self.record("ended")
        self.answer_review(other)
        self.assertEqual(self.shown()["state"], "stopped")


class TurnHook(Turns, ServeProject):
    def hook(self, name, *args, session=SESSION, **event):
        body = json.dumps({"session_id": session, "hook_event_name": name, **event}).encode("utf-8")
        out, err = io.StringIO(), io.StringIO()
        stdin = io.TextIOWrapper(io.BytesIO(body), encoding="utf-8")
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.vault.parent)}), \
                mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = turn.run([*args, "--hook"])
        return code, out.getvalue(), err.getvalue()

    def recorded(self, session=SESSION):
        return reviewlib.read_turn(self.turns_dir(), session)

    def test_tool_events_record_a_running_turn_and_stop_records_the_last_words(self):
        self.owned()
        self.assertEqual(self.hook("PostToolUse"), (0, "", ""))
        self.assertTrue(self.recorded()["running"])
        self.assertEqual(self.hook("Stop", last_assistant_message="All written."), (0, "", ""))
        self.assertEqual((self.recorded()["running"], self.recorded()["last"]), (False, "All written."))

    def test_a_turn_that_leaves_a_subagent_running_is_still_running(self):
        self.owned()
        self.hook("Stop", background_tasks=[{"type": "subagent", "status": "running"}])
        self.assertTrue(self.recorded()["running"])

    def test_a_turn_that_leaves_only_the_review_wait_running_has_ended(self):
        self.owned()
        self.hook("Stop", background_tasks=[
            {"type": "shell", "status": "running", "command": f"python compass review --wait {self.rid}"}])
        self.assertFalse(self.recorded()["running"])

    def test_a_stop_recorded_beside_a_wake_leaves_the_session_woken(self):
        self.owned()
        self.record("woken")
        self.hook("Stop")
        self.assertTrue(self.recorded()["running"])

    def test_the_end_of_the_session_is_recorded(self):
        self.owned()
        self.hook("SessionEnd")
        self.assertTrue(self.recorded()["gone"])

    def test_a_change_of_state_touches_each_open_review_of_the_session(self):
        path = self.owned()
        self.hook("PostToolUse")
        self.assertTrue(path.with_name(f"{self.rid}.turn").exists())

    def test_a_prompt_tells_claude_of_an_answer_nobody_took(self):
        self.owned()
        self.send_note()
        code, out, _ = self.hook("UserPromptSubmit")
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(code, 0)
        self.assertIn(f"compass review --wait {self.rid}", context)

    def test_a_prompt_says_nothing_when_nothing_waits(self):
        self.owned()
        self.assertEqual(self.hook("UserPromptSubmit"), (0, "", ""))

    def test_a_prompt_in_a_new_session_takes_over_the_reviews_of_one_that_is_gone(self):
        path = self.owned()
        self.send_note()
        self.record("closed")
        _, out, _ = self.hook("UserPromptSubmit", session=OTHER)
        self.assertEqual(reviewlib.read_owner(path), OTHER)
        self.assertIn(self.rid, out)

    def test_a_prompt_in_a_new_session_leaves_the_reviews_of_one_that_lives(self):
        path = self.owned()
        self.record("ended")
        self.hook("UserPromptSubmit", session=OTHER)
        self.assertEqual(reviewlib.read_owner(path), SESSION)

    def test_a_hook_with_unreadable_input_stays_silent(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"not json"), encoding="utf-8")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(turn.run(["--hook"]), 0)
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))

    def test_the_background_hook_wakes_for_an_untaken_send_and_leaves_it_untaken(self):
        self.owned()
        self.send_note()
        code, out, err = self.hook("Stop", "--wake")
        self.assertEqual((code, out), (2, ""))
        self.assertIn(f"compass review --wait {self.rid}", err)
        self.assertFalse(self.send_taken_path(self.rid).exists())
        self.assertFalse(reviewlib.has_live_waiter(self.request_file()))

    def test_one_send_wakes_once_and_the_next_one_wakes_again(self):
        self.owned()
        self.send_note()
        self.assertEqual(self.hook("Stop", "--wake")[0], 2)
        timer = threading.Timer(1.0, self.send_note, kwargs={"n": 2})
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        self.assertEqual(self.hook("Stop", "--wake")[0], 2)
        self.assertGreaterEqual(time.monotonic() - started, 0.9)

    def test_the_background_hook_leaves_a_review_another_command_waits_on(self):
        path = self.owned()
        self.send_note()
        waiter = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(waiter.wait)
        self.addCleanup(waiter.kill)
        reviewlib.waiter_path(path, waiter.pid).write_bytes(b"")
        self.assertEqual(self.hook("Stop", "--wake"), (0, "", ""))

    def test_the_background_hook_returns_at_once_for_a_session_with_no_review(self):
        self.owned()
        self.assertEqual(self.hook("Stop", "--wake", session=OTHER), (0, "", ""))

    def test_the_manifest_records_turns_and_wakes_from_the_stop_hook(self):
        manifest = Path(__file__).resolve().parents[2] / "hooks" / "hooks.json"
        hooks = json.loads(manifest.read_text(encoding="utf-8"))["hooks"]

        def entries(event):
            return [h for group in hooks[event] for h in group["hooks"] if " turn " in h["command"]]

        for event in ("UserPromptSubmit", "PreToolUse", "PostToolUse", "SessionEnd"):
            self.assertEqual(len(entries(event)), 1, event)
        self.assertEqual([h.get("asyncRewake", False) for h in entries("Stop")], [False, True])


class WhatThePageIsTold(Turns, ServeProject):
    def bar(self, service):
        status, _, body = http_request(service.port, "GET", f"/r/{self.rid}/{self.token()}")
        self.assertEqual(status, 200)
        line = re.search(r'<p class="review-state"[^>]*data-state="([^"]*)"[^>]*>(.*?)</p>', body.decode("utf-8"), re.S)
        return line.group(1), html.unescape(line.group(2))

    def status_told(self, service, state):
        stream = EventStream(service.port, self.path(tail="/events"))
        self.addCleanup(stream.close)
        found = stream.wait_for(lambda m: m["type"] == "status" and (m["status"] or {}).get("state") == state, 10)
        self.assertIsNotNone(found, f"the page was not told {state}")
        return found[1]["status"]

    def test_the_bar_shows_that_compass_stopped_with_its_last_words(self):
        self.owned()
        self.record("ended")
        state, line = self.bar(self.serve())
        self.assertEqual((state, line), ("stopped", f"Compass stopped. Last words: {WORDS}"))

    def test_the_bar_of_a_session_that_is_gone_says_how_to_wake_it(self):
        self.owned()
        self.record("closed")
        state, line = self.bar(self.serve())
        self.assertEqual(state, "stopped")
        self.assertIn("Open Claude Code here and send any message.", line)

    def test_the_bar_links_the_review_this_one_waits_behind(self):
        self.owned()
        other = self.newer_review()
        self.record("ended")
        service = self.serve()
        state, line = self.bar(service)
        self.assertEqual(state, "handed_off")
        self.assertTrue(line.startswith("Waiting for your answer in "), line)
        self.assertIn(f'href="/r/{self.rid}/{self.token()}?go={other}#first-question"', line)

    def test_the_page_stream_tells_the_stopped_status(self):
        self.owned()
        self.record("ended")
        status = self.status_told(self.serve(), "stopped")
        self.assertEqual((status["text"], status["last"]), (WORDS, WORDS))

    def test_the_page_boots_from_the_judged_status(self):
        self.owned()
        self.record("ended")
        _, _, page = self.get_page(self.serve())
        self.assertEqual(self.page_state(page)["saved"]["status"]["state"], "stopped")

    def test_an_open_stream_is_told_when_the_turn_ends(self):
        self.owned()
        self.record("running")
        service = self.serve()
        stream = EventStream(service.port, self.path(tail="/events"))
        self.addCleanup(stream.close)
        self.assertIsNotNone(stream.wait_for(
            lambda m: m["type"] == "status" and m["status"]["state"] == "working", 10))
        reviewlib.write_turn(self.turns_dir(), SESSION, "ended")
        self.assertIsNotNone(stream.wait_for(
            lambda m: m["type"] == "status" and m["status"]["state"] == "stopped", 10))


EDITOR_READ = r"""
const fs = require('fs');
const m = require(process.argv[1]);
const io = {
  read: async (p) => fs.readFileSync(p, 'utf8'),
  list: async (d) => fs.readdirSync(d).map((n) => d + '/' + n),
  mtime: async (p) => { try { return fs.statSync(p).mtimeMs; } catch (e) { return null; } },
  alive: (pid) => { try { process.kill(pid, 0); return true; } catch (e) { return e.code === 'EPERM'; } },
};
m.readShown(io, process.argv[2], Date.now() / 1000).then((s) => console.log(JSON.stringify(s)));
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TheEditorReadsTheSameFiles(Turns, ServeProject):
    """The status Obsidian reads from the review folder against the library's,
    over one review as its files change."""

    def assert_same(self, step):
        source = Path(__file__).resolve().parents[2] / "obsidian" / "compass-review" / "machine.js"
        done = subprocess.run(["node", "-e", EDITOR_READ, str(source), self.request_file().as_posix()],
                              capture_output=True, text=True, encoding="utf-8", check=True)
        editor = json.loads(done.stdout)
        shown = self.shown()
        library = shown if shown and shown.get("judged") else None
        self.assertEqual(editor, library, step)
        return library and library["state"]

    def test_files_that_are_no_send_or_answer_count_in_neither(self):
        self.owned()
        self.record("ended")
        folder = self.request_file().parent
        (folder / f"{self.rid}.send.7.json").write_text(json.dumps({"n": "7", "index": 0}), encoding="utf-8")
        for name in ("verdict.json", "verdict.2.json", "revision.0.1.json"):
            (folder / f"{self.rid}.{name}").write_text(
                json.dumps({"id": "another", "verdict": "changes"}), encoding="utf-8")
        self.assertIsNone(self.assert_same("malformed files"))

    def test_a_later_page_to_read_takes_nothing_over_in_either(self):
        self.owned()
        self.send_note()
        self.send_taken_path(self.rid).write_bytes(b"")
        self.record("ended", ago=-5)
        other = self.newer_review()
        path = self.request_file().with_name(f"{other}.request.json")
        request = json.loads(path.read_text(encoding="utf-8"))
        listed = json.loads(self.request_file().read_text(encoding="utf-8"))
        request.update(read_only=True, file=listed["file"], files=listed.get("files"))
        path.write_text(json.dumps({k: v for k, v in request.items() if v is not None}), encoding="utf-8")
        self.assertEqual(self.assert_same("a page to read"), "stopped")

    def test_work_of_another_turn_and_an_ended_review_read_the_same_in_both(self):
        path = self.owned()
        self.quiet()
        self.taken_ago(5)
        def take_over():
            other = self.request_file(self.newer_review())
            request = json.loads(other.read_text(encoding="utf-8"))
            listed = json.loads(path.read_text(encoding="utf-8"))
            request.update(file=listed["file"], files=listed.get("files"))
            other.write_text(json.dumps({k: v for k, v in request.items() if v is not None}), encoding="utf-8")

        states = []
        for name, change in (
            ("a turn that began before the answer",
             lambda: self.record("running", ended_ago=4 * HOUR, started_ago=4 * HOUR - 1)),
            ("the turn that took it", lambda: self.record("running", ended_ago=4 * HOUR, started_ago=1)),
            ("a later turn", lambda: self.record("running", ended_ago=0, started_ago=0)),
            ("that turn writes progress", lambda: (time.sleep(0.05), reviewlib.set_progress(path, "working", "Back"))),
            ("the review is closed", lambda: reviewlib.closed_path(path).write_bytes(b"")),
            ("a newer review takes it over", take_over),
        ):
            change()
            states.append(self.assert_same(name))
        self.assertEqual(states, ["working", "working", "stopped", "working", "rest", "rest"])

    def test_every_step_of_a_review_reads_the_same_in_both(self):
        self.owned()
        steps = []
        for name, change in (
            ("no turn record", lambda: None),
            ("a turn runs", lambda: self.record("running")),
            ("the turn ended", lambda: self.record("ended", last="Waiting  for the seeds")),
            ("a send nobody can take", lambda: self.send_note()),
            ("a waiter waits", lambda: reviewlib.waiter_path(self.request_file(), os.getpid()).write_bytes(b"")),
            ("the send is taken", lambda: self.send_taken_path(self.rid).write_bytes(b"")),
            ("the turn that took it ended", lambda: self.record("ended", ago=-5)),
            ("every note is answered", self.drop_notes),
            ("the session is gone", lambda: self.record("closed")),
            ("another review is waited on", self.newer_review),
        ):
            change()
            steps.append(self.assert_same(name))
        self.assertEqual(steps, [None, "working", "stopped", "unheard", None,
                                 "taken", "stopped", "done", None, "handed_off"])


def fact_cases(count=4000):
    """A fixed sample of the facts `reviewlib.judge` reads."""
    pick = random.Random(7).choice
    now = 100000.0
    times = [None, 100.0, now - 700, now - 500, now - 1]
    for _ in range(count):
        status = pick([None, "working", "done"])
        yield {
            "now": now,
            "status": status and {"state": status, "at": pick(times), "after_send": pick([None, 0, 1]),
                                  "after_answers": pick([None, 0, 1])},
            "newest_send": pick([0, 1]), "taken_send": pick([0, 1]),
            "answers": pick([0, 1]), "taken_answers": pick([0, 1]),
            "verdict": pick([None, "changes", "approved"]),
            "answered_at": pick(times), "send_taken_at": pick(times), "answer_taken_at": pick(times),
            "asked_at": pick(times), "ended": pick([False, False, True]),
            "open_notes": pick([True, False]), "followed": pick([False, False, True]),
            "settled": pick([False, False, True]), "handoff": pick([False, False, True]),
            "waiter": pick([True, False]),
            "turn": pick([None, {"running": pick([True, False]), "at": pick(times[1:]),
                                 "started_at": pick(times), "ended_at": pick(times),
                                 "prior_started_at": pick(times),
                                 "gone": pick([False, False, True])}]),
        }


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TheTwoRulesAgree(unittest.TestCase):
    def test_the_editor_and_the_library_judge_the_same_facts_the_same_way(self):
        cases = list(fact_cases())
        source = Path(__file__).resolve().parents[2] / "obsidian" / "compass-review" / "machine.js"
        script = ("const m = require(process.argv[1]); let t = '';"
                  "process.stdin.on('data', (d) => { t += d; });"
                  "process.stdin.on('end', () => console.log(JSON.stringify(JSON.parse(t).map((f) => m.judgeFacts(f)))));")
        done = subprocess.run(["node", "-e", script, str(source)], input=json.dumps(cases), capture_output=True,
                              text=True, encoding="utf-8", check=True)
        for facts, answer in zip(cases, json.loads(done.stdout)):
            self.assertEqual(list(reviewlib.judge(facts)), answer, facts)


if __name__ == "__main__":
    unittest.main()
