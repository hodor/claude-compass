"""Tests for the one reading of a review's state: `reviewlib.review_state`
returns the state of each part the review's files hold (lifecycle, send, verdict
per document, next version), the actions those states allow with the reason for
each refusal, and `unknown` for the parts only a running service or page holds.
`compass_works`, `send_round_open` and `is_closed` are calls into it, the review
service tests a review as ended with it, and `compass review --status <id>`
prints it (`--json` as an object), asking the running service for the live parts.

Adversarial themes: a fixture file set that reads as a neighbouring state (an
untaken send read as taken, a done of an earlier round read as the answer to a
later send, a review answered a day ago read as open, a replaced review read as
finished), an old helper that drifts from the state reading, a refusal given
for the wrong state or with no reason, a state the table lacks, a service that
keeps a time-closed review open or answers a state request without the secret,
`--status` with no id changing its list, and `--status <id>` naming a review
that does not exist.

Every state the table reads from files has one test named
`test_reads_<part>_<state>`; a state no set of review files can show is in
`NOT_READABLE_FROM_FILES`.
"""

import json
import os
import sys
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_review_notes import NotesProject, make_note  # noqa: E402
from tests.test_review_per_document_verdict import PLAN, SPEC1, SPEC2, answer_body, part  # noqa: E402
from tests.test_review_revisable import one_answer  # noqa: E402
from tests.test_review_serve import ServeProject, free_start_port, http_request, post_call  # noqa: E402

DAY = 24 * 3600

# File-read states of the table that no set of review files shows.
NOT_READABLE_FROM_FILES = set()

LIVE_PARTS = ["agent", "connection", "page", "tab"]
EVERY_ACTION = ["send", "note", "approve", "changes", "finish"]


def file_read_states(machine):
    return {f"{s['part']}.{s['id']}" for s in machine["states"] if s["read"] == "files"}


class StateFiles:
    """The review files each state needs, written beside a review of a project
    that has the notes helpers."""

    def start(self, *paths):
        return self.send(*map(str, paths or [self.doc]))["id"]

    def path_of(self, rid):
        return self.request_path(rid)

    def state(self, rid, **options):
        return reviewlib.review_state(self.path_of(rid), **options)

    def part(self, rid, name):
        return self.state(rid)["parts"][name]

    def verdicts(self, rid):
        return [d["state"] for d in self.state(rid)["parts"]["verdict"]]

    def see(self, rid):
        reviewlib.seen_path(self.path_of(rid)).touch()

    def answer_whole(self, rid, word="approved", hours_ago=0):
        path = reviewlib.verdict_path(self.path_of(rid))
        path.write_text(json.dumps(one_answer(rid, verdict=word)), encoding="utf-8")
        if hours_ago:
            then = time.time() - hours_ago * 3600
            os.utime(path, (then, then))
        return path

    def take_answers(self, rid):
        """Mark every answer of review `rid` as handed on."""
        for path in reviewlib._answer_files(self.path_of(rid), json.loads(self.path_of(rid).read_text("utf-8"))):
            reviewlib.marker_of(path).write_bytes(b"")

    def revise(self, rid, word, number=1, index=0):
        path = reviewlib.revision_path(self.path_of(rid), index, number)
        path.write_text(json.dumps(answer_body(rid, [part(SPEC1, index, word)], revision=number)), encoding="utf-8")

    def notes_with_status(self, rid, status):
        self.write_notes(rid, [make_note("n1")], status=status)

    def status(self, state, after_send=1):
        return {"state": state, "text": "x", "step": None, "of": None, "after_send": after_send}

    def save_send(self, rid, n=1):
        if not self.notes_path(rid).exists():
            self.write_notes(rid, [make_note("n1")])
        self.write_send(rid, n)

    def take_send(self, rid, n=1):
        reviewlib.marker_of(self.send_path(rid, n)).write_bytes(b"")

    def end(self, rid):
        reviewlib.closed_path(self.path_of(rid)).write_bytes(b"")

    def later_review(self, rid):
        """A request listing the documents of review `rid` whose time stamp is
        later than any real one, so it counts as a newer review at once."""
        later = "29991231T235959-ffffff"
        body = {**json.loads(self.path_of(rid).read_text("utf-8")), "id": later}
        self.path_of(rid).with_name(later + ".request.json").write_text(json.dumps(body), encoding="utf-8")


class StateProject(StateFiles, NotesProject):
    """A project with a review of SPEC1 and the files each state needs."""


class ServedStateProject(StateFiles, ServeProject):
    """The same files beside the review a note service answers for."""


class FileStates(StateProject):
    # answer

    def test_reads_answer_idle(self):
        rid = self.start()
        self.see(rid)
        self.assertEqual(self.part(rid, "answer"), "idle")

    def test_reads_answer_saved_waiting(self):
        rid = self.start()
        self.see(rid)
        self.answer_whole(rid)
        self.assertEqual(self.part(rid, "answer"), "saved_waiting")

    def test_reads_answer_taken(self):
        rid = self.start()
        self.see(rid)
        reviewlib.marker_of(self.answer_whole(rid)).write_bytes(b"")
        self.assertEqual(self.part(rid, "answer"), "taken")

    # lifecycle

    def test_reads_lifecycle_requested(self):
        rid = self.start()
        self.assertEqual(self.part(rid, "lifecycle"), "requested")

    def test_reads_lifecycle_open(self):
        rid = self.start()
        self.see(rid)
        self.assertEqual(self.part(rid, "lifecycle"), "open")

    def test_reads_lifecycle_part_answered(self):
        rid = self.start(*self.trio)
        self.see(rid)
        self.write_partial(rid, [part(SPEC1, 1, "changes", note="x")])
        self.assertEqual(self.part(rid, "lifecycle"), "part_answered")

    def test_reads_lifecycle_all_answered(self):
        rid = self.start()
        self.see(rid)
        self.answer_whole(rid)
        self.assertEqual(self.part(rid, "lifecycle"), "all_answered")

    def test_reads_lifecycle_closed(self):
        rid = self.start()
        self.end(rid)
        self.assertEqual(self.part(rid, "lifecycle"), "closed")

    def test_reads_lifecycle_withdrawn(self):
        rid = self.start()
        self.assertTrue(reviewlib.cancel(self.vault, rid))
        self.assertEqual(self.part(rid, "lifecycle"), "withdrawn")

    def test_reads_lifecycle_replaced(self):
        rid = self.start()
        self.answer_whole(rid)
        self.later_review(rid)
        self.assertEqual(self.part(rid, "lifecycle"), "replaced")

    def test_a_review_answered_25_hours_ago_reads_closed_and_one_answered_23_hours_ago_does_not(self):
        """Adversarial where: the day is counted from the request, from the first
        answer or not at all, or the boundary is off by hours."""
        old = self.start()
        self.answer_whole(old, hours_ago=25)
        self.take_answers(old)
        self.assertEqual(self.part(old, "lifecycle"), "closed")
        self.assertTrue(reviewlib.is_closed(self.path_of(old), json.loads(self.path_of(old).read_text("utf-8"))))
        recent = self.start(self.spec2)
        self.answer_whole(recent, hours_ago=23)
        self.assertEqual(self.part(recent, "lifecycle"), "all_answered")

    def test_an_answer_reported_done_stays_done_while_compass_works_on_a_later_send(self):
        """Adversarial where: the `working` status of the send replaces the
        `done` one, and the handled answer reads as waiting on Compass again."""
        rid = self.start()
        path = self.path_of(rid)
        self.answer_whole(rid)
        self.take_answers(rid)
        self.save_send(rid, 1)
        self.take_send(rid, 1)
        reviewlib.set_progress(path, "done", "Applied")
        self.save_send(rid, 2)
        self.take_send(rid, 2)
        for state in ("working", "working"):
            reviewlib.set_progress(path, state, "On your notes")
            self.assertEqual(self.part(rid, "answer"), "idle")
        self.revise(rid, "changes")
        self.assertEqual(self.part(rid, "answer"), "saved_waiting")
        self.take_answers(rid)
        reviewlib.set_progress(path, "working", "On your answer")
        self.assertEqual(self.part(rid, "answer"), "taken")

    def test_a_request_that_is_not_revisable_reads_closed_once_answered(self):
        """Adversarial where: an old request written before the flag existed
        stays open after its answer."""
        rid = self.start()
        self.unflag(rid)
        self.answer_whole(rid)
        self.assertEqual(self.part(rid, "lifecycle"), "closed")

    def test_a_closed_marker_beside_a_later_review_of_the_document_reads_replaced(self):
        """Adversarial where: a review the human finished and the agent then
        revised reads finished, so a page shows "finished" for a review that a
        newer one took over."""
        rid = self.start()
        self.answer_whole(rid)
        self.end(rid)
        self.later_review(rid)
        self.assertEqual(self.part(rid, "lifecycle"), "replaced")

    def test_a_newer_review_leaves_a_part_answered_older_review_part_answered(self):
        """Adversarial where: sending a revised document replaces a review that
        still has documents unanswered."""
        old = self.start(*self.trio)
        self.see(old)
        self.write_partial(old, [part(SPEC1, 1, "changes", note="x")])
        self.git("commit", "--allow-empty", "-q", "-m", "revised")
        self.start()
        self.assertEqual(self.part(old, "lifecycle"), "part_answered")

    def test_a_request_file_that_cannot_be_read_does_not_read_as_withdrawn(self):
        """Adversarial where: a request caught half written reads as a gone
        review, so a page is moved off a review the human is still on."""
        rid = self.start()
        self.path_of(rid).write_text("{", encoding="utf-8")
        state = self.state(rid)
        self.assertEqual(state["parts"]["lifecycle"], "requested")
        self.assertEqual(state["parts"]["verdict"], [])
        self.assertFalse(reviewlib.has_ended(self.path_of(rid)))

    def test_a_review_with_no_request_file_is_withdrawn_and_reads_without_failing(self):
        """Adversarial where: the reading raises for a request that is gone, or
        reads a document list from nothing."""
        rid = self.start()
        self.path_of(rid).unlink()
        state = self.state(rid)
        self.assertEqual(state["parts"]["lifecycle"], "withdrawn")
        self.assertEqual(state["parts"]["verdict"], [])
        self.assertEqual(state["id"], rid)

    # send

    def test_reads_send_idle(self):
        rid = self.start()
        self.see(rid)
        self.assertEqual(self.part(rid, "send"), "idle")

    def test_reads_send_saved_waiting(self):
        rid = self.start()
        self.save_send(rid)
        self.assertEqual(self.part(rid, "send"), "saved_waiting")

    def test_reads_send_taken(self):
        rid = self.start()
        self.save_send(rid)
        self.take_send(rid)
        self.assertEqual(self.part(rid, "send"), "taken")

    def test_reads_send_working(self):
        rid = self.start()
        self.save_send(rid)
        self.take_send(rid)
        self.notes_with_status(rid, self.status("working"))
        self.assertEqual(self.part(rid, "send"), "working")

    def test_reads_send_done(self):
        rid = self.start()
        self.save_send(rid)
        self.take_send(rid)
        self.notes_with_status(rid, self.status("done"))
        self.assertEqual(self.part(rid, "send"), "done")

    def turn_ended(self, rid, ago=3600):
        """A session owns the review and its turn ended `ago` seconds ago."""
        reviewlib.set_owner(self.path_of(rid), "s-1")
        path = reviewlib.turn_path(reviewlib.review_dir(self.vault), "s-1")
        path.parent.mkdir(parents=True, exist_ok=True)
        then = time.time() - ago
        path.write_text(json.dumps({"state": "ended", "at": then, "ended_at": then}), encoding="utf-8")

    def test_reads_send_saved_unheard(self):
        rid = self.start()
        self.turn_ended(rid)
        self.save_send(rid)
        self.assertEqual(self.part(rid, "send"), "saved_unheard")

    def test_reads_send_stopped(self):
        rid = self.start()
        self.save_send(rid)
        self.take_send(rid)
        self.turn_ended(rid, ago=-1)
        self.assertEqual(self.part(rid, "send"), "stopped")

    def test_reads_send_handed_off(self):
        rid = self.start()
        reviewlib.set_owner(self.path_of(rid), "s-1")
        self.save_send(rid)
        self.take_send(rid)
        reviewlib.answer_document(self.path_of(rid), json.loads(self.path_of(rid).read_text("utf-8")), 0,
                                  "changes", "rework it")
        reviewlib.taken_path(self.path_of(rid), None).write_bytes(b"")
        later = "29991231T235959-ffffff"
        other = {"id": later, "surface": "obsidian", "file": "specs/SPEC-900-other.md", "title": None,
                 "return": True, "commit": self.commit, "revisable": True}
        self.path_of(later).write_text(json.dumps(other), encoding="utf-8")
        # A file time can trail the clock by a tick, which would read as asked before the answer.
        os.utime(self.path_of(later), (time.time() + 1,) * 2)
        reviewlib.set_owner(self.path_of(later), "s-1")
        self.assertEqual(self.part(rid, "send"), "handed_off")

    def test_reads_send_stranded(self):
        rid = self.start()
        self.save_send(rid)
        self.take_send(rid)
        self.end(rid)
        self.assertEqual(self.part(rid, "send"), "stranded")

    def test_an_unanswered_send_of_a_withdrawn_review_is_stranded(self):
        """Adversarial where: a send left in a withdrawn review reads idle or
        done because no request file is left to read."""
        rid = self.start()
        self.save_send(rid)
        self.path_of(rid).unlink()
        self.assertEqual(self.part(rid, "send"), "stranded")

    def test_an_answered_send_of_a_closed_review_is_done_and_not_stranded(self):
        """Adversarial where: every send of a finished review reads stranded."""
        rid = self.start()
        self.save_send(rid)
        self.take_send(rid)
        self.notes_with_status(rid, self.status("done"))
        self.end(rid)
        self.assertEqual(self.part(rid, "send"), "done")

    def test_a_done_of_an_earlier_round_does_not_answer_a_new_untaken_send(self):
        """Adversarial where: the status `done` with `after_send` 1 is read as
        the answer to send 2, so the page shows done over a send nobody read."""
        rid = self.start()
        self.save_send(rid, 1)
        self.take_send(rid, 1)
        self.notes_with_status(rid, self.status("done", after_send=1))
        self.assertEqual(self.part(rid, "send"), "done")
        self.write_send(rid, 2)
        self.assertEqual(self.part(rid, "send"), "saved_waiting")
        self.take_send(rid, 2)
        self.assertEqual(self.part(rid, "send"), "taken")

    def test_a_working_status_of_an_earlier_round_does_not_make_a_new_taken_send_working(self):
        """Adversarial where: the status of round 1 is read as Compass working
        on send 2."""
        rid = self.start()
        self.save_send(rid, 1)
        self.take_send(rid, 1)
        self.notes_with_status(rid, self.status("working", after_send=1))
        self.assertEqual(self.part(rid, "send"), "working")
        self.write_send(rid, 2)
        self.take_send(rid, 2)
        self.assertEqual(self.part(rid, "send"), "taken")

    def test_a_second_send_saved_while_the_first_is_taken_reads_taken(self):
        """Adversarial where: the newest send decides and an open round reads
        as only saved, so a subagent is shut out of the documents mid-round."""
        rid = self.start()
        self.save_send(rid, 1)
        self.take_send(rid, 1)
        self.write_send(rid, 2)
        self.assertEqual(self.part(rid, "send"), "taken")

    # verdict

    def test_reads_verdict_unanswered(self):
        rid = self.start()
        self.assertEqual(self.verdicts(rid), ["unanswered"])

    def test_reads_verdict_approved(self):
        rid = self.start()
        self.answer_whole(rid, "approved")
        self.assertEqual(self.verdicts(rid), ["approved"])

    def test_reads_verdict_changes(self):
        rid = self.start()
        self.answer_whole(rid, "changes")
        self.assertEqual(self.verdicts(rid), ["changes"])

    def test_a_revision_changes_the_verdict_it_follows(self):
        """Adversarial where: the first answer is read after a revision."""
        rid = self.start()
        self.answer_whole(rid, "approved")
        self.revise(rid, "changes")
        self.assertEqual(self.verdicts(rid), ["changes"])

    def test_each_document_of_a_review_has_its_own_verdict(self):
        """Adversarial where: one document's answer is read for every document,
        or the order differs from the request's."""
        rid = self.start(*self.trio)
        self.write_partial(rid, [part(SPEC1, 1, "changes", note="x")])
        state = self.state(rid)["parts"]["verdict"]
        self.assertEqual([(d["file"], d["state"]) for d in state],
                         [(PLAN, "unanswered"), (SPEC1, "changes"), (SPEC2, "unanswered")])

    # next version

    def test_reads_next_no_next(self):
        rid = self.start()
        self.answer_whole(rid, "approved")
        self.assertEqual(self.part(rid, "next"), "no_next")

    def test_reads_next_preparing(self):
        rid = self.start()
        self.answer_whole(rid, "changes")
        self.assertEqual(self.part(rid, "next"), "preparing")

    def test_reads_next_next_ready(self):
        rid = self.start()
        self.answer_whole(rid, "changes")
        self.later_review(rid)
        self.assertEqual(self.part(rid, "next"), "next_ready")

    def test_a_changes_answer_given_25_hours_ago_with_no_next_review_reads_no_next(self):
        """Adversarial where: the agent is shown as still preparing a version
        a day after the answer."""
        rid = self.start()
        self.answer_whole(rid, "changes", hours_ago=25)
        self.take_answers(rid)
        self.assertEqual(self.part(rid, "next"), "no_next")

    # the table

    def test_every_state_the_table_reads_from_files_has_a_test_or_is_listed_as_not_readable(self):
        """Adversarial where: a state is added to the table with no fixture that
        reads it."""
        machine = reviewlib.load_machine()
        wanted = file_read_states(machine) - NOT_READABLE_FROM_FILES
        missing = [key for key in sorted(wanted) if not hasattr(self, "test_reads_" + key.replace(".", "_"))]
        self.assertEqual(missing, [])
        self.assertLessEqual(NOT_READABLE_FROM_FILES, file_read_states(machine))

    def test_every_state_read_is_one_the_table_lists_for_that_part(self):
        """Adversarial where: the reading names a state the table does not hold."""
        machine = reviewlib.load_machine()
        rid = self.start()
        self.save_send(rid)
        state = self.state(rid)
        for name in ("lifecycle", "send", "answer", "next"):
            self.assertIn(state["parts"][name], machine["parts"][name]["states"])
        for entry in state["parts"]["verdict"]:
            self.assertIn(entry["state"], machine["parts"]["verdict"]["states"])
        self.assertEqual(sorted(state["live"]), LIVE_PARTS)
        self.assertEqual(set(state["live"].values()), {"unknown"})


class Allowed(StateProject):
    def test_an_open_review_with_nothing_sent_allows_every_action_the_files_decide(self):
        rid = self.start()
        self.see(rid)
        state = self.state(rid)
        self.assertEqual(state["allowed"], EVERY_ACTION)
        self.assertEqual(state["refused"], {})
        self.assertEqual(state["undecided"], ["use_tab"])

    def test_a_send_being_worked_on_refuses_send_and_verdicts_and_finish_but_allows_a_note_with_the_reason(self):
        """Adversarial where: a verdict stays allowed while Compass works, so a
        document is approved that the notes about to be answered would change,
        or a refusal carries no reason."""
        rid = self.start()
        self.save_send(rid)
        self.take_send(rid)
        state = self.state(rid)
        self.assertEqual(state["allowed"], ["note"])
        for action in ("send", "approve", "changes", "finish"):
            self.assertEqual(state["refused"][action], "Compass is working on your send.", action)

    def test_a_finished_review_refuses_every_action_with_one_reason(self):
        rid = self.start()
        self.end(rid)
        state = self.state(rid)
        self.assertEqual(state["allowed"], [])
        self.assertEqual(set(state["refused"]), set(EVERY_ACTION))
        self.assertEqual(set(state["refused"].values()), {"This review is finished."})

    def test_a_withdrawn_review_refuses_with_its_own_reason(self):
        rid = self.start()
        self.path_of(rid).unlink()
        self.assertEqual(self.state(rid)["refused"]["note"], "This review was withdrawn.")

    def test_an_approved_document_refuses_approve_and_allows_needs_changes(self):
        """Adversarial where: the verdict part is read from the wrong document,
        or an answer is allowed that the document already holds."""
        rid = self.start()
        self.answer_whole(rid, "approved")
        state = self.state(rid)
        self.assertEqual(state["refused"]["approve"], "Already approved.")
        self.assertIn("changes", state["allowed"])

    def test_a_review_of_several_documents_allows_a_verdict_while_one_document_can_take_it(self):
        """Adversarial where: one answered document refuses the verdict for the
        whole review."""
        rid = self.start(*self.trio)
        self.write_partial(rid, [part(PLAN, 0, "approved"), part(SPEC1, 1, "approved")])
        self.assertIn("approve", self.state(rid)["allowed"])
        self.write_partial(rid, [part(SPEC2, 2, "approved")])
        self.assertIn("Already approved.", self.state(rid)["refused"].values())
        self.assertNotIn("approve", self.state(rid)["allowed"])

    def test_the_actions_of_the_send_part_follow_the_table_through_a_round(self):
        """Adversarial where: the allowed list is built apart from the table, so
        a state the table changes keeps its old actions."""
        machine = reviewlib.load_machine()
        rid = self.start()
        self.see(rid)

        def check(name):
            allows = next(s for s in machine["states"] if s["part"] == "send" and s["id"] == name)["allows"]
            state = self.state(rid)
            self.assertEqual(state["parts"]["send"], name)
            for action in ("send", "finish"):
                self.assertEqual(action in state["allowed"], action in allows, f"{action} in {name}")

        check("idle")
        self.save_send(rid)
        check("saved_waiting")
        self.take_send(rid)
        check("taken")
        self.notes_with_status(rid, self.status("working"))
        check("working")
        self.notes_with_status(rid, self.status("done"))
        check("done")


class OldHelpersAgree(StateProject):
    """The state reading against reference copies of the send and close tests
    (`compass_works`, `send_round_open`, `is_closed`), on one review as its
    files change."""

    def old_works(self, path):
        newest = max((n for n, _, _ in reviewlib.send_files(path)), default=0)
        if newest == 0:
            return False
        for _, notes in reviewlib.notes_files(path):
            body = reviewlib.read_notes(notes)
            status = body.get("status") if body else None
            seen = status.get("after_send") if isinstance(status, dict) else None
            if (isinstance(status, dict) and status.get("state") == "done"
                    and isinstance(seen, int) and not isinstance(seen, bool) and seen >= newest):
                return False
        return True

    def old_round_open(self, path):
        newest = max((n for n, p, _ in reviewlib.send_files(path) if reviewlib.marker_of(p).exists()), default=0)
        if newest == 0:
            return False
        return not any(self.old_done_after(path, notes, reviewlib.read_notes(notes), newest)
                       for _, notes in reviewlib.notes_files(path))

    def old_done_after(self, path, notes, body, newest):
        status = body.get("status") if body else None
        if not isinstance(status, dict) or status.get("state") != "done":
            return False
        seen = status.get("after_send")
        if isinstance(seen, int) and not isinstance(seen, bool):
            return seen >= newest
        try:
            marker = next(reviewlib.marker_of(p) for n, p, _ in reviewlib.send_files(path) if n == newest)
            return notes.stat().st_mtime_ns >= marker.stat().st_mtime_ns
        except (OSError, StopIteration):
            return True

    def old_closed(self, path, request, now=None):
        if not path.exists() or reviewlib.closed_path(path).exists():
            return True
        answered = reviewlib.is_answered(path, request)
        if not reviewlib.is_revisable(request) or not answered:
            return answered
        if reviewlib._later_listing(path, request):
            return True
        newest = reviewlib.last_answered_at(path, request)
        return newest is not None and (time.time() if now is None else now) - newest >= reviewlib.REVISE_SECONDS

    def agree(self, rid, label):
        path = self.path_of(rid)
        request = json.loads(path.read_text("utf-8")) if path.exists() else None
        self.assertEqual(reviewlib.compass_works(path), self.old_works(path), f"compass_works at {label}")
        self.assertEqual(reviewlib.send_round_open(path), self.old_round_open(path), f"send_round_open at {label}")
        if request is not None:
            self.assertEqual(reviewlib.is_closed(path, request), self.old_closed(path, request), f"is_closed at {label}")
        state = self.state(rid)["parts"]
        self.assertEqual(reviewlib.compass_works(path),
                         state["send"] in {"saved_waiting", "taken", "working", "stranded"}, label)
        self.assertEqual(reviewlib.send_round_open(path), state["send"] in {"taken", "working"}, label)
        self.assertEqual(reviewlib.is_closed(path, request or {}), state["lifecycle"] in {"closed", "withdrawn", "replaced"},
                         label)

    def test_the_helpers_agree_through_a_review_from_its_request_to_its_end(self):
        """Adversarial where: one of the three helpers reads a file set the
        others read differently, at any step of a round."""
        rid = self.start()
        self.agree(rid, "requested")
        self.see(rid)
        self.agree(rid, "seen")
        self.save_send(rid, 1)
        self.agree(rid, "send 1 saved")
        self.take_send(rid, 1)
        self.agree(rid, "send 1 taken")
        self.notes_with_status(rid, self.status("working", 1))
        self.agree(rid, "working")
        self.notes_with_status(rid, self.status("done", 1))
        self.agree(rid, "done")
        self.write_send(rid, 2)
        self.agree(rid, "send 2 saved over a done of round 1")
        self.take_send(rid, 2)
        self.agree(rid, "send 2 taken")
        self.notes_with_status(rid, self.status("done", 2))
        self.agree(rid, "round 2 done")
        self.write_send(rid, 3)
        self.agree(rid, "send 3 saved")
        self.answer_whole(rid, "changes")
        self.agree(rid, "answered with a send outstanding")
        self.end(rid)
        self.agree(rid, "closed with a send outstanding")
        self.path_of(rid).unlink()
        self.agree(rid, "withdrawn")

    def test_the_helpers_agree_for_a_review_answered_a_day_ago_and_for_one_a_newer_review_replaced(self):
        old = self.start(self.spec2)
        self.answer_whole(old, hours_ago=25)
        self.take_answers(old)
        self.agree(old, "answered 25 hours ago")
        first = self.start()
        self.answer_whole(first)
        self.agree(first, "answered")
        self.later_review(first)
        self.agree(first, "replaced")

    def test_a_status_that_lacks_after_send_answers_a_taken_send_and_not_an_untaken_one(self):
        """Adversarial where: a status written before `after_send` existed ends
        a round for one helper and not the other, or answers a send nobody took."""
        rid = self.start()
        self.save_send(rid, 1)
        self.take_send(rid, 1)
        self.write_notes(rid, [make_note("n1")], status={"state": "done", "text": "x", "step": None, "of": None})
        path = self.path_of(rid)
        self.assertFalse(reviewlib.compass_works(path))
        self.assertFalse(reviewlib.send_round_open(path))
        self.assertEqual(self.part(rid, "send"), "done")
        self.write_send(rid, 2)
        self.assertTrue(reviewlib.compass_works(path))
        self.agree(rid, "legacy done before an untaken send")

    def test_a_round_left_open_in_a_review_that_ended_is_no_round(self):
        """Adversarial where: a finished review keeps its documents open to a
        subagent for good, because the send it never answered counts as a round."""
        rid = self.start()
        self.save_send(rid)
        self.take_send(rid)
        path = self.path_of(rid)
        self.assertTrue(reviewlib.send_round_open(path))
        self.end(rid)
        self.assertFalse(reviewlib.send_round_open(path))
        self.assertTrue(reviewlib.compass_works(path))

    def test_each_helper_answers_from_the_state_reading(self):
        """Adversarial where: a helper keeps its own copy of the reading, so its
        answer stays with the files when `review_state` reads otherwise."""
        rid = self.start()
        path = self.path_of(rid)
        request = json.loads(path.read_text("utf-8"))
        readings = [("idle", "open", (False, False, False)),
                    ("taken", "closed", (True, True, True)),
                    ("saved_waiting", "replaced", (True, False, True))]
        for send, lifecycle, expected in readings:
            with self.subTest(send=send, lifecycle=lifecycle):
                reading = {"parts": {"send": send, "lifecycle": lifecycle}}
                with mock.patch.object(reviewlib, "review_state", return_value=reading):
                    got = (reviewlib.compass_works(path), reviewlib.send_round_open(path),
                           reviewlib.is_closed(path, request))
                self.assertEqual(got, expected)


class OnlyParts(StateProject):
    def test_a_reading_of_one_part_holds_that_part_alone(self):
        """Adversarial where: the loop that polls a review reads every file of
        every part, or a part asked for is missing."""
        rid = self.start()
        state = self.state(rid, only=("lifecycle",))
        self.assertEqual(list(state["parts"]), ["lifecycle"])
        self.assertNotIn("allowed", state)

    def test_a_reading_with_a_given_time_ends_a_review_at_the_boundary_second(self):
        """Adversarial where: the boundary second is counted as still open."""
        rid = self.start()
        path = self.answer_whole(rid)
        self.take_answers(rid)
        request = json.loads(self.path_of(rid).read_text("utf-8"))
        then = path.stat().st_mtime
        self.assertFalse(reviewlib.is_closed(self.path_of(rid), request, now=then + reviewlib.REVISE_SECONDS - 1))
        self.assertTrue(reviewlib.is_closed(self.path_of(rid), request, now=then + reviewlib.REVISE_SECONDS))
        self.assertEqual(self.state(rid, now=then + reviewlib.REVISE_SECONDS)["parts"]["lifecycle"], "closed")


class ServiceEnds(ServedStateProject):
    def test_a_review_answered_25_hours_ago_is_finished_in_the_service_and_refuses_a_write(self):
        """Adversarial where: the service tests only the closed marker, so a
        review the command line calls closed still takes notes and its bar says
        the review is open."""
        service = self.serve()
        path = reviewlib.verdict_path(self.request_path(self.rid))
        path.write_text(json.dumps(one_answer(self.rid)), encoding="utf-8")
        then = time.time() - 25 * 3600
        os.utime(path, (then, then))
        reviewlib.marker_of(path).write_bytes(b"")
        self.assertFalse(reviewlib.closed_path(self.request_path(self.rid)).exists())
        self.assertFalse(service.review_is_open(self.request_path(self.rid)))
        status, _, text = self.get_page(service)
        self.assertEqual(status, 200)
        self.assertIs(self.page_state(text).get("finished"), True)
        status, _, bar = http_request(service.port, "GET", f"/r/{self.rid}/{self.token()}")
        self.assertEqual(status, 200)
        self.assertIn("Review finished", bar.decode("utf-8", "replace"))
        status, _, _ = self.post(service, {"type": "send"})
        self.assertEqual(status, 410)

    def test_a_review_answered_23_hours_ago_is_still_open_in_the_service(self):
        """Adversarial where: the service closes a review early."""
        service = self.serve()
        path = reviewlib.verdict_path(self.request_path(self.rid))
        path.write_text(json.dumps(one_answer(self.rid)), encoding="utf-8")
        then = time.time() - 23 * 3600
        os.utime(path, (then, then))
        self.assertTrue(service.review_is_open(self.request_path(self.rid)))

    def test_a_review_with_a_newer_review_of_its_document_is_finished_in_the_service(self):
        service = self.serve()
        reviewlib.verdict_path(self.request_path(self.rid)).write_text(
            json.dumps(one_answer(self.rid)), encoding="utf-8")
        self.later_review(self.rid)
        self.assertFalse(service.review_is_open(self.request_path(self.rid)))
        self.assertTrue(service.leaves_for(self.rid, set()))

    def test_an_open_review_stays_open_and_a_missing_one_is_not(self):
        service = self.serve()
        self.assertTrue(service.review_is_open(self.request_path(self.rid)))
        self.assertFalse(service.review_is_open(self.request_path("19990101T000000-aaaaaa")))


class LiveState(ServedStateProject):
    def ask(self, service, body, **options):
        return post_call(service.port, self.secret(), "state", body, **options)

    def test_the_service_answers_a_state_request_with_the_live_parts_it_holds(self):
        """Adversarial where: the answer claims a part the service cannot know,
        or counts a page of another review."""
        service = self.serve()
        status, _, raw = self.ask(service, {"review": self.rid})
        self.assertEqual(status, 200)
        none = json.loads(raw)
        self.assertEqual(none["review"], self.rid)
        self.assertEqual((none["tabs"], none["pages"]), (0, 0))
        self.assertEqual(none["live"], {"agent": "unknown", "connection": "unknown", "page": "unknown", "tab": "unknown"})
        self.get_page(service)
        service.beat("abcdefgh1234", self.rid)
        service.beat("zzzzzzzz9999", "20260101T000000-ffffff")
        _, _, raw = self.ask(service, {"review": self.rid})
        held = json.loads(raw)
        self.assertEqual((held["tabs"], held["pages"]), (1, 1))
        self.assertEqual(held["live"]["connection"], "connected")
        self.assertEqual(held["live"]["tab"], "owner")
        self.assertEqual(held["live"]["agent"], "unknown")

    def test_a_state_request_without_the_secret_or_for_no_review_is_refused(self):
        """Adversarial where: any page of the machine can read a review's live
        parts, or an unknown id is answered as an empty review."""
        service = self.serve()
        for body in ({"review": self.rid}, {"secret": self.secret(), "review": self.rid}, b"not json"):
            with self.subTest(body):
                self.assertEqual(http_request(service.port, "POST", "/state", body=body)[0], 403)
        self.assertEqual(post_call(service.port, "x" * 43, "state", {"review": self.rid})[0], 403)
        self.assertEqual(self.ask(service, b"not json")[0], 400)
        self.assertEqual(self.ask(service, {"review": "no-such-review"})[0], 404)
        self.assertEqual(self.ask(service, {"review": 5})[0], 400)
        self.assertEqual(http_request(service.port, "GET", "/state")[0], 404)

    def test_a_state_request_from_another_origin_is_refused(self):
        service = self.serve()
        status, _, _ = self.ask(service, {"review": self.rid}, origin="http://evil.example")
        self.assertEqual(status, 403)


class StatusCommand(ServedStateProject):
    def lines(self, out):
        return out.splitlines()

    def test_status_with_no_id_prints_the_pending_list_as_before(self):
        """Adversarial where: the pending list gains a line or loses its form."""
        code, out, _ = self.review("--status")
        self.assertEqual(code, 0)
        self.assertEqual(self.lines(out), [f"pending {self.rid} {SPEC1} (+1 more)"])

    def test_status_of_an_id_prints_one_line_per_part_and_the_allowed_actions_and_no_service_for_the_live_parts(self):
        """Adversarial where: a live part is printed with a state the command
        cannot know, or the line of a part is missing."""
        code, out, err = self.review("--status", self.rid)
        self.assertEqual((code, err), (0, ""))
        lines = self.lines(out)
        for prefix in ("lifecycle: requested", "send: idle", f"verdict {SPEC1}: unanswered",
                       f"verdict {self.page.relative_to(self.vault).as_posix()}: unanswered", "next: no_next"):
            self.assertTrue(any(line.startswith(prefix) for line in lines), (prefix, out))
        for name in LIVE_PARTS:
            self.assertIn(f"{name}: unknown: no service", lines)
        self.assertIn("allowed: send, note, approve, changes, finish", lines)

    def test_status_of_an_id_prints_the_reason_for_each_refusal(self):
        self.save_send(self.rid)
        self.take_send(self.rid)
        code, out, _ = self.review("--status", self.rid)
        self.assertEqual(code, 0)
        self.assertIn("send: taken", out)
        self.assertIn("allowed: note", self.lines(out))
        self.assertIn("refused finish: Compass is working on your send.", self.lines(out))

    def test_status_of_an_id_with_a_running_service_prints_the_live_parts_it_holds(self):
        """Adversarial where: the command prints `no service` while one runs, or
        the tab count is another review's."""
        service = self.serve()
        service.beat("abcdefgh1234", self.rid)
        self.get_page(service)
        code, out, _ = self.review("--status", self.rid)
        self.assertEqual(code, 0, out)
        lines = self.lines(out)
        self.assertIn("connection: connected", lines)
        self.assertIn("tab: owner (1 tab open)", lines)
        self.assertIn("agent: unknown: not recorded", lines)
        self.assertIn("page: unknown: its own state is held by the page (1 page open)", lines)
        self.assertNotIn("no service", out)

    def test_status_of_an_id_with_a_service_that_does_not_answer_prints_unknown_for_every_live_part(self):
        """Adversarial where: a stale serve.json makes the command fail or hang."""
        self.serve_json.parent.mkdir(parents=True, exist_ok=True)
        self.serve_json.write_text(json.dumps({"port": free_start_port(1), "pid": 1, "secret": "s" * 40}),
                                   encoding="utf-8")
        code, out, _ = self.review("--status", self.rid)
        self.assertEqual(code, 0)
        for name in LIVE_PARTS:
            self.assertIn(f"{name}: unknown: no service", self.lines(out))

    def test_status_with_json_prints_the_object_with_the_live_parts_unknown_without_a_service(self):
        code, out, _ = self.review("--status", self.rid, "--json")
        self.assertEqual(code, 0)
        body = json.loads(out)
        self.assertEqual(body["id"], self.rid)
        self.assertEqual(body["parts"]["lifecycle"], "requested")
        self.assertEqual(body["parts"]["send"], "idle")
        self.assertEqual(body["live"], {name: "unknown" for name in LIVE_PARTS})
        self.assertEqual(body["service"], {"running": False})
        self.assertEqual(body["allowed"], EVERY_ACTION)

    def test_status_with_json_and_a_service_carries_the_counts_the_service_gave(self):
        service = self.serve()
        service.beat("abcdefgh1234", self.rid)
        code, out, _ = self.review("--status", self.rid, "--json")
        body = json.loads(out)
        self.assertEqual(body["service"], {"running": True, "tabs": 1, "pages": 0})
        self.assertEqual(body["live"]["connection"], "connected")
        self.assertEqual(body["live"]["agent"], "unknown")

    def test_status_of_a_review_that_does_not_exist_is_a_plain_failure(self):
        """Adversarial where: an unknown id prints an empty state."""
        code, out, err = self.review("--status", "19990101T000000-aaaaaa")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no review with id '19990101T000000-aaaaaa'", err)

    def test_status_of_the_id_of_a_review_that_ended_still_prints_it(self):
        """Adversarial where: a finished review, which `--status` with no id
        leaves out, cannot be asked about."""
        self.end(self.rid)
        code, out, _ = self.review("--status", self.rid)
        self.assertEqual(code, 0)
        self.assertIn("lifecycle: closed", out)
        self.assertIn("allowed: none", self.lines(out))

    def test_json_goes_with_status_only(self):
        for args in (["--json"], ["--close", "x", "--json"], ["--status", "--json"]):
            with self.subTest(args):
                code, out, err = self.review(*args)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("usage: compass review", err)

    def test_status_takes_one_id_and_stays_a_separate_run(self):
        for args in (["--status", "a", "b"], ["--status", self.rid, "--cancel", self.rid],
                     ["--status", self.rid, "--wait", self.rid]):
            with self.subTest(args):
                code, out, err = self.review(*args)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("compass review:", err)
