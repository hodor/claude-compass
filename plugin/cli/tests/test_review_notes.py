"""Tests for the notes that travel through the review files: the
`<id>.notes.<i>.json` file of the document at position `i`, the
`<id>.send.<n>.json` a send writes, the `.taken` marker beside a send handed
on, `compass review --wait <id>` ending on a send while the review stays open,
Compass's side (`--reply`, `--progress`, `--tour`, `--propose-move`), and the
note lines printed with a verdict.

The files the fixtures write have this shape.

    notes file: {"id", "index", "file", "notes": [note...], "draft", "status",
                 "tour"}
    note:       {"id", "kind", "anchor": {"card_id", "card", "quote"},
                 "resolved", "deleted", "messages": [message...]}
    message:    {"author": "human" | "compass", "at", "text"}
    status:     null, or {"state": "working" | "done", "text", "step", "of"}
    tour:       [{"note", "text"}...]
    send file:  {"id", "n", "index", "file", "at"}

A note is open when it is neither resolved nor deleted and its last message
is the human's.

Adversarial themes: a send handed on twice or never, a send that ends the
review, a deleted, resolved or already-answered note counted as open, a torn
notes file consumed as if it were whole, two writers losing each other's
message, a reply that flips resolved, a write that drops the draft or an
unrelated note, a three-sentence tour step let through, a proposal that moves
the anchor itself, a verdict that prints another document's notes, and output
for a review with no notes file that differs from before.

Every wait that expects to end has `READY_SECONDS` to do so and a send is in
place before it starts or arrives within a second; every wait that expects
nothing to hand on uses `IDLE_SECONDS`.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import runtmp  # noqa: E402
from commands import review  # noqa: E402
from tests.test_review_per_document_verdict import PLAN, SPEC1, SPEC2, PerDocument, part  # noqa: E402

COMPASS = Path(__file__).resolve().parents[1] / "compass"
READY_SECONDS = 5
IDLE_SECONDS = 1.5
PROCESS_SECONDS = 90


def make_message(author, text, day):
    return {"author": author, "at": f"2026-01-{day:02d}T10:00:00+00:00", "text": text}


def make_note(note_id, kind="comment", card="Intro", quote="quoted words", messages=None,
              resolved=False, deleted=False):
    return {
        "id": note_id, "kind": kind,
        "anchor": {"card_id": f"c-{note_id}", "card": card, "quote": quote},
        "resolved": resolved, "deleted": deleted,
        "messages": messages if messages is not None else [make_message("human", f"words of {note_id}", 1)],
    }


def make_notes_body(rid, index, file, notes, draft="", status=None, tour=None):
    return {"id": rid, "index": index, "file": file, "notes": notes, "draft": draft,
            "status": status, "tour": tour if tour is not None else []}


def make_send_body(rid, n, index, file):
    return {"id": rid, "n": n, "index": index, "file": file, "at": "2026-01-09T10:00:00+00:00"}


def find_note(body, note_id):
    return next(n for n in body["notes"] if n["id"] == note_id)


@contextlib.contextmanager
def refuse_read(name, at, beside=None):
    """For the block, read number `at` (from 1) of the file `name` is refused the
    way Windows refuses a file another process holds open, and the later ones are
    not. Reads on the thread `beside` are neither refused nor counted. The list it
    gives holds one entry for each read counted."""
    real, reads = Path.read_text, []

    def read_text(path, *args, **kwargs):
        if path.name == name and threading.current_thread() is not beside:
            reads.append(path)
            if len(reads) == at:
                raise PermissionError(13, "Permission denied", str(path))
        return real(path, *args, **kwargs)

    with mock.patch.object(Path, "read_text", read_text):
        yield reads


def each_read_refused(test, name, run, beside=None):
    """Call `run()` once for each read of the file `name` it makes, that read
    refused; it makes at least one."""
    for at in range(1, 200):
        with test.subTest(f"read {at} refused"), refuse_read(name, at, beside) as reads:
            run()
        if len(reads) < at:
            test.assertGreater(at, 1, f"{name} was not read")
            return


class NotesProject(PerDocument):
    def notes_path(self, rid, index=0):
        return reviewlib.review_dir(self.vault) / f"{rid}.notes.{index}.json"

    def send_path(self, rid, n=1):
        return reviewlib.review_dir(self.vault) / f"{rid}.send.{n}.json"

    def send_taken_path(self, rid, n=1):
        return reviewlib.review_dir(self.vault) / f"{rid}.send.{n}.taken"

    def write_notes(self, rid, notes, index=0, file=SPEC1, **extra):
        body = make_notes_body(rid, index, file, notes, **extra)
        self.notes_path(rid, index).write_text(json.dumps(body), encoding="utf-8")
        return body

    def write_send(self, rid, n=1, index=0, file=SPEC1):
        self.send_path(rid, n).write_text(json.dumps(make_send_body(rid, n, index, file)), encoding="utf-8")

    def request(self, rid):
        return json.loads(self.request_path(rid).read_text(encoding="utf-8"))

    def read_notes(self, rid, index=0):
        return json.loads(self.notes_path(rid, index).read_text(encoding="utf-8"))

    def start_review(self, notes, **extra):
        """A one-document review of SPEC1 with a notes file; return its id."""
        rid = self.send(str(self.doc))["id"]
        self.write_notes(rid, notes, **extra)
        return rid

    def start_trio(self):
        return self.send(*map(str, self.trio))["id"]

    def wait_for(self, rid, seconds=READY_SECONDS):
        return self.review("--wait", rid, "--timeout", str(seconds))

    def lines_starting(self, out, prefix):
        return [ln for ln in out.splitlines() if ln.startswith(prefix)]

    def run_compass(self, *args):
        process = subprocess.Popen([sys.executable, str(COMPASS), "review", *args], cwd=self.tmp,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self.addCleanup(runtmp.end_trees, process)
        return process

    def list_names(self):
        return sorted(p.name for p in reviewlib.review_dir(self.vault).iterdir())


class SendEndsTheWait(NotesProject):
    def test_a_send_ends_the_wait_with_the_sent_line_and_one_line_per_open_note(self):
        """Adversarial where: a deleted, a resolved or an already-answered
        note counts as open, the count disagrees with the lines, a quote with a
        line break spills onto a second line, or the last message of an open
        note is left out."""
        notes = [
            make_note("n1", "comment", "Intro", "make this clearer",
                      [make_message("human", "first thought", 1), make_message("compass", "asked back", 2),
                       make_message("human", "still unclear, please rework", 3)]),
            make_note("n2", messages=[make_message("human", "deleted words", 1)], deleted=True),
            make_note("n3", messages=[make_message("human", "resolved words", 1)], resolved=True),
            make_note("n4", messages=[make_message("human", "a question", 1), make_message("compass", "answered", 2)]),
            make_note("n5", "suggestion", "The gate", "second\nline of the quote",
                      [make_message("human", "name the gate here", 4)]),
        ]
        rid = self.start_review(notes)
        self.write_send(rid)
        code, out, _ = self.wait_for(rid)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.lines_starting(out, "sent "), [f"sent {rid} 1: {SPEC1}: 2 open notes"])
        self.assertEqual(self.lines_starting(out, "note "), [
            'note n1 comment card "Intro": "make this clearer"',
            'note n5 suggestion card "The gate": "second line of the quote"',
        ])
        self.assertIn("still unclear, please rework", out)
        self.assertIn("name the gate here", out)
        for left_out in ("n2", "n3", "n4", "deleted words", "resolved words"):
            self.assertNotIn(left_out, out)

    def test_the_send_is_handed_on_once_and_the_next_send_is_handed_on_after_it(self):
        """Adversarial where: a second wait hands on the same send again, the
        marker is never written, or a later send is skipped because an
        earlier one was taken."""
        rid = self.start_review([make_note("n1")])
        self.write_send(rid, 1)
        code, out, _ = self.wait_for(rid)
        self.assertEqual(code, 0, out)
        self.assertTrue(self.send_taken_path(rid, 1).exists())
        code, out, _ = self.wait_for(rid, IDLE_SECONDS)
        self.assertEqual(code, 1, out)
        self.assertEqual(self.lines_starting(out, "sent "), [])
        self.write_send(rid, 2)
        code, out, _ = self.wait_for(rid)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.lines_starting(out, "sent "), [f"sent {rid} 2: {SPEC1}: 1 open notes"])

    def test_a_send_that_arrives_during_the_wait_ends_it_and_the_review_stays_open(self):
        """Adversarial where: the waiter only looks for a verdict and never
        wakes on a send, the send closes or answers the review, or the
        review no longer takes a verdict after a send."""
        rid = self.start_review([make_note("n1")])

        def deliver():
            time.sleep(0.4)
            self.write_send(rid)

        threading.Thread(target=deliver, daemon=True).start()
        code, out, _ = self.wait_for(rid)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.lines_starting(out, "sent "), [f"sent {rid} 1: {SPEC1}: 1 open notes"])
        path = self.request_path(rid)
        self.assertTrue(path.exists())
        self.assertFalse(reviewlib.is_closed(path, self.request(rid)))
        self.assertFalse(reviewlib.closed_path(path).exists())
        _, status, _ = self.review("--status")
        self.assertIn(f"pending {rid} {SPEC1}", status)
        reviewlib.verdict_path(path).write_text(json.dumps(
            {"id": rid, "file": SPEC1, "verdict": "approved", "notes": "", "at": "t"}), encoding="utf-8")
        code, out, _ = self.wait_for(rid)
        self.assertEqual(code, 0, out)
        self.assertIn('"verdict": "approved"', out)

    def test_a_send_hands_on_the_notes_of_its_own_document_only(self):
        """Adversarial where: the waiter reads the first notes file, or every
        notes file, instead of the one at the send's position."""
        rid = self.start_trio()
        self.write_notes(rid, [make_note("a1"), make_note("a2")], index=0, file=PLAN)
        self.write_notes(rid, [make_note("b1"), make_note("b2"), make_note("b3")], index=2, file=SPEC2)
        self.write_send(rid, 1, index=2, file=SPEC2)
        code, out, _ = self.wait_for(rid)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.lines_starting(out, "sent "), [f"sent {rid} 1: {SPEC2}: 3 open notes"])
        self.assertEqual([ln.split()[1] for ln in self.lines_starting(out, "note ")], ["b1", "b2", "b3"])


class TornNotesFile(NotesProject):
    def test_a_notes_file_not_yet_whole_does_not_consume_the_send(self):
        """Adversarial where: a half-written notes file is read as no notes,
        the send is marked handed on with nothing in it, and the whole file
        that follows is never reported."""
        rows = {"cut inside a string": '{"id": "x", "notes": [{"id": "n1", "kind": "comm',
                "empty": ""}
        for name, text in rows.items():
            with self.subTest(name):
                rid = self.start_review([make_note("n1")])
                self.notes_path(rid).write_text(text, encoding="utf-8")
                self.write_send(rid)
                code, out, err = self.wait_for(rid, IDLE_SECONDS)
                self.assertNotIn("Traceback", err)
                self.assertFalse(self.send_taken_path(rid).exists(), out)
                self.write_notes(rid, [make_note("n1"), make_note("n2")])
                code, out, _ = self.wait_for(rid)
                self.assertEqual(code, 0, out)
                self.assertEqual(self.lines_starting(out, "sent "), [f"sent {rid} 1: {SPEC1}: 2 open notes"])


class HeldNotesFile(NotesProject):
    def test_a_command_of_compass_waits_for_a_notes_file_that_is_held_for_a_moment(self):
        """Adversarial where: the held file reads as one with no notes, so a tour
        names a note "which does not exist", a revision is reported done with no
        tour, or a reply finds no note."""
        rid = self.start_review([make_note("n1")])
        path = self.request_path(rid)
        request = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**request, "revision": True}), encoding="utf-8")
        name = self.notes_path(rid).name
        steps = [{"note": "n1", "text": "What changed."}]

        def report_done():
            with self.assertRaisesRegex(reviewlib.NotesError, "no tour is stored"):
                reviewlib.set_progress(path, "done", "Done")

        each_read_refused(self, name, report_done)
        each_read_refused(self, name, lambda: reviewlib.set_tour(path, steps))
        each_read_refused(self, name, lambda: reviewlib.set_progress(path, "done", "Done"))
        each_read_refused(self, name, lambda: reviewlib.reply(path, "n1", "answer"))
        self.assertEqual([s["text"] for s in self.read_notes(rid)["tour"]], ["What changed."])

    def test_a_reply_says_that_a_file_cannot_be_read_and_not_that_the_note_does_not_exist(self):
        rid = self.start_trio()
        self.write_notes(rid, [make_note("n1")], index=1, file=PLAN)
        self.notes_path(rid, 0).write_text("{", encoding="utf-8")
        reviewlib.reply(self.request_path(rid), "n1", "answer")
        self.assertEqual(self.read_notes(rid, 1)["notes"][0]["messages"][-1]["text"], "answer")
        with self.assertRaisesRegex(reviewlib.NotesError, f"{rid}.notes.0.json"):
            reviewlib.reply(self.request_path(rid), "n9", "answer")

    def test_an_answer_handed_on_shows_the_notes_of_a_held_file_and_names_one_that_stays_torn(self):
        """Adversarial where: the answer is marked handed on with its notes left
        out, and nothing says that there were any."""
        rid = self.start_review([make_note("n1")])
        answered = {**self.read_notes(rid), "answers": {"q1": {"choice": "yes", "text": "because"}}}
        self.notes_path(rid).write_text(json.dumps(answered), encoding="utf-8")
        documents = [(SPEC1, self.doc)]

        def show():
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                found = {0: review._read_notes_to_print(self.request_path(rid), 0)}
                review._print_note_lines(found, documents)
                review._print_answers(rid, found, documents)
            return out.getvalue()

        def show_all():
            shown = show()
            self.assertIn("note n1 ", shown)
            self.assertIn('q1 yes "because"', shown)

        each_read_refused(self, self.notes_path(rid).name, show_all)
        self.notes_path(rid).write_text("{", encoding="utf-8")
        self.assertIn(self.notes_path(rid).name, show())


    def test_a_waiter_hands_on_what_is_in_files_that_are_held_for_a_moment(self):
        """Adversarial where: a held answer, send or notes file reads as nothing
        to hand on, and the waiter sleeps until a file changes, which the end of a
        hold does not do."""
        rid = self.start_review([make_note("n1")])
        path, request = self.request_path(rid), self.request(rid)
        documents = [(SPEC1, self.doc)]
        self.write_send(rid)

        def run(hand, *args):
            def hand_on():
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertTrue(hand(request, path, documents, *args))
                for marker in path.parent.glob("*.taken"):
                    os.replace(marker, marker.with_suffix(".aside"))
            return hand_on

        for name in (self.send_path(rid).name, self.notes_path(rid).name):
            each_read_refused(self, name, run(review._hand_send))
        reviewlib.answer_document(path, request, 0, "changes", "rework")
        each_read_refused(self, f"{rid}.verdict.json", run(review._hand_on, self.tmp, self.vault, self.vault))

    def test_closing_waits_for_a_held_answer_and_names_one_that_stays_held(self):
        """Adversarial where: the held answer reads as none, and the command says
        that the human has not answered."""
        rid = self.start_trio()
        for index in range(3):
            reviewlib.answer_document(self.request_path(rid), self.request(rid), index, "approved")
        each_read_refused(self, f"{rid}.verdict.1.json",
                          lambda: self.assertEqual(reviewlib.close(self.vault, rid), []))


class Reply(NotesProject):
    def test_a_reply_is_added_as_compass_after_every_earlier_message(self):
        """Adversarial where: the reply replaces the note's messages, lands
        before an earlier one, carries no author, is looked for only in the
        first document's notes file, or mangles quotes and non-ASCII text on
        the way to the file."""
        text_rows = ["Done: the card now names the gate.", 'naïve “quoted” \\ text: ½ done']
        for text in text_rows:
            with self.subTest(text):
                rid = self.start_trio()
                original = [make_message("human", "one", 1), make_message("compass", "two", 2),
                            make_message("human", "three", 3)]
                self.write_notes(rid, [make_note("n1")], index=0, file=PLAN)
                self.write_notes(rid, [make_note("n7", messages=original)], index=2, file=SPEC2)
                code, out, err = self.review("--reply", rid, "n7", text)
                self.assertEqual(code, 0, (out, err))
                messages = find_note(self.read_notes(rid, 2), "n7")["messages"]
                self.assertEqual(messages[:3], original)
                self.assertEqual(len(messages), 4)
                self.assertEqual(messages[3]["author"].lower(), "compass")
                self.assertEqual(messages[3]["text"], text)
                self.assertGreater(messages[3]["at"], original[2]["at"])
                self.assertEqual(len(find_note(self.read_notes(rid, 0), "n1")["messages"]), 1)

    def test_a_reply_never_sets_resolved_or_deleted(self):
        """Adversarial where: the reply is written from a copy that resets
        the flags, or marks the note resolved because Compass answered it."""
        rows = {"open": (False, False), "resolved": (True, False), "deleted": (False, True),
                "resolved and deleted": (True, True)}
        for name, (resolved, deleted) in rows.items():
            with self.subTest(name):
                rid = self.start_review([make_note("n1", resolved=resolved, deleted=deleted),
                                         make_note("n2", resolved=not resolved, deleted=not deleted)])
                code, out, err = self.review("--reply", rid, "n1", "Done: it is in.")
                self.assertEqual(code, 0, (out, err))
                body = self.read_notes(rid)
                self.assertEqual(find_note(body, "n1")["messages"][-1]["text"], "Done: it is in.")
                self.assertEqual((find_note(body, "n1")["resolved"], find_note(body, "n1")["deleted"]),
                                 (resolved, deleted))
                self.assertEqual((find_note(body, "n2")["resolved"], find_note(body, "n2")["deleted"]),
                                 (not resolved, not deleted))

    def test_two_writers_replying_at_once_both_keep_their_messages_in_time_order(self):
        """Adversarial where: the writers share one temporary file and one
        rename fails, each rewrites the whole file from a stale read and the
        slower one drops the other's message, or messages land out of time
        order."""
        rid = self.start_review([make_note("n1")])
        texts = [f"reply number {i}" for i in range(6)]
        procs = [self.run_compass("--reply", rid, "n1", text) for text in texts]
        results = [(p.wait(timeout=PROCESS_SECONDS), p.stderr.read()) for p in procs]
        self.assertEqual([code for code, _ in results], [0] * 6, results)
        messages = find_note(self.read_notes(rid), "n1")["messages"]
        self.assertEqual(sorted(m["text"] for m in messages), sorted(["words of n1"] + texts))
        self.assertEqual([m["at"] for m in messages], sorted(m["at"] for m in messages))
        self.assertEqual(messages[0]["author"], "human")

    def test_a_reply_to_a_note_or_review_that_does_not_exist_changes_nothing_and_exits_1(self):
        """Adversarial where: an unknown note id creates a note, an unknown
        review id creates files, or the failure is a traceback instead of an
        exit 1."""
        rid = self.start_review([make_note("n1")])
        code, out, err = self.review("--reply", rid, "n1", "a real reply")
        self.assertEqual(code, 0, (out, err))
        before = self.notes_path(rid).read_text(encoding="utf-8")
        names = self.list_names()
        for args in [(rid, "n99", "text"), ("no-such-review", "n1", "text")]:
            with self.subTest(args[0]):
                code, out, err = self.review("--reply", *args)
                self.assertEqual(code, 1, (out, err))
                self.assertEqual(self.notes_path(rid).read_text(encoding="utf-8"), before)
                self.assertEqual(self.list_names(), names)


class Progress(NotesProject):
    def test_working_with_its_step_and_then_done_are_stored(self):
        """Adversarial where: the step and its count are dropped or stored as
        text, `done` leaves the state at working, or the notes are lost when
        the status is written."""
        rid = self.start_review([make_note("n1")])
        code, out, err = self.review("--progress", rid, "working", "Reading the notes", "--step", "2", "--of", "5")
        self.assertEqual(code, 0, (out, err))
        status = self.read_notes(rid)["status"]
        self.assertEqual((status["state"], status["text"], status["step"], status["of"]),
                         ("working", "Reading the notes", 2, 5))
        code, out, err = self.review("--progress", rid, "done", "Ready for your review")
        self.assertEqual(code, 0, (out, err))
        body = self.read_notes(rid)
        self.assertEqual((body["status"]["state"], body["status"]["text"]), ("done", "Ready for your review"))
        self.assertEqual([n["id"] for n in body["notes"]], ["n1"])

    def test_a_state_other_than_working_or_done_is_refused_and_the_status_stays(self):
        """Adversarial where: any word is stored as the state, so the page
        and the guard read a state nobody defined."""
        rid = self.start_review([make_note("n1")])
        code, out, err = self.review("--progress", rid, "working", "kept", "--step", "1", "--of", "3")
        self.assertEqual(code, 0, (out, err))
        before = self.notes_path(rid).read_text(encoding="utf-8")
        code, out, err = self.review("--progress", rid, "finished", "all done")
        self.assertEqual(code, 1, (out, err))
        self.assertEqual(self.notes_path(rid).read_text(encoding="utf-8"), before)


class Tour(NotesProject):
    def write_steps(self, steps):
        path = self.base / "steps.json"
        path.write_text(json.dumps(steps), encoding="utf-8")
        return path

    def test_steps_of_one_or_two_sentences_are_stored_in_order(self):
        """Adversarial where: a two-sentence step (the limit) is refused, the
        order of the steps changes, or the note a step names is dropped."""
        rid = self.start_review([make_note("n1"), make_note("n5")])
        steps = [{"note": "n5", "text": "The card now names the gate. It sits above the fold."},
                 {"note": "n1", "text": "Moved the quote."}]
        code, out, err = self.review("--tour", rid, str(self.write_steps(steps)))
        self.assertEqual(code, 0, (out, err))
        self.assertEqual([(s["note"], s["text"]) for s in self.read_notes(rid)["tour"]],
                         [(s["note"], s["text"]) for s in steps])

    def test_a_step_of_three_sentences_refuses_the_whole_tour_and_the_old_tour_stays(self):
        """Adversarial where: the long step is let through, or only the long
        step is dropped and the good steps beside it are stored."""
        old = [{"note": "n1", "text": "Kept from before."}]
        rid = self.start_review([make_note("n1")])
        code, out, err = self.review("--tour", rid, str(self.write_steps(old)))
        self.assertEqual(code, 0, (out, err))
        steps = [{"note": "n1", "text": "First change."}, {"note": "n1", "text": "Second change."},
                 {"note": "n1", "text": "It changed. It moved. It shrank."}, {"note": "n1", "text": "Last change."}]
        code, out, err = self.review("--tour", rid, str(self.write_steps(steps)))
        self.assertEqual(code, 1, (out, err))
        self.assertEqual([(t["note"], t["text"]) for t in self.read_notes(rid)["tour"]],
                         [(t["note"], t["text"]) for t in old])


class ProposeMove(NotesProject):
    def test_a_proposal_writes_the_question_into_the_note_and_leaves_the_anchor(self):
        """Adversarial where: the anchor is moved when the proposal is made,
        the proposal never reaches the note, or the note loses a message."""
        rid = self.start_review([make_note("n1"), make_note("n2")])
        before = self.read_notes(rid)
        code, out, err = self.review("--propose-move", rid, "n1", "c-target")
        self.assertEqual(code, 0, (out, err))
        after = self.read_notes(rid)
        note = find_note(after, "n1")
        self.assertEqual(note["anchor"], find_note(before, "n1")["anchor"])
        self.assertEqual(note["messages"][:len(find_note(before, "n1")["messages"])], find_note(before, "n1")["messages"])
        self.assertIn("c-target", json.dumps({k: v for k, v in note.items() if k != "anchor"}))
        self.assertEqual(find_note(after, "n2"), find_note(before, "n2"))


class WritesKeepWhatTheyWereNotGiven(NotesProject):
    def test_every_command_keeps_the_other_notes_the_draft_and_leaves_no_stray_file(self):
        """Adversarial where: a write rebuilds the file from a stale or
        partial copy and loses the human's draft, a deleted note, a resolved
        note or the status, or leaves a temporary file beside the review."""
        notes = [make_note("n1"),
                 make_note("n2", messages=[make_message("human", "gone", 1), make_message("human", "gone too", 2)],
                           deleted=True),
                 make_note("n3", messages=[make_message("human", "settled", 1)], resolved=True)]
        rid = self.start_review(notes, draft="half typed words")
        steps = self.base / "steps.json"
        steps.write_text(json.dumps([{"note": "n1", "text": "One change."}]), encoding="utf-8")
        commands = [("--reply", rid, "n1", "Done."), ("--progress", rid, "working", "On it", "--step", "1", "--of", "4"),
                    ("--tour", rid, str(steps)), ("--propose-move", rid, "n1", "c-target"),
                    ("--progress", rid, "done", "Ready")]
        names = self.list_names()
        for args in commands:
            with self.subTest(args[0]):
                code, out, err = self.review(*args)
                self.assertEqual(code, 0, (out, err))
                body = self.read_notes(rid)
                self.assertEqual(body["draft"], "half typed words")
                self.assertEqual(find_note(body, "n2"), notes[1])
                self.assertEqual(find_note(body, "n3"), notes[2])
                self.assertEqual(self.list_names(), names)


class VerdictLines(NotesProject):
    def answer_whole(self, rid):
        body = {"id": rid, "file": SPEC1, "verdict": "approved", "notes": "", "at": "t"}
        path = reviewlib.verdict_path(self.request_path(rid))
        path.write_text(json.dumps(body), encoding="utf-8")
        return json.dumps(json.loads(path.read_text(encoding="utf-8")), indent=2)

    def test_a_verdict_is_followed_by_one_line_per_note_after_every_line_it_printed_before(self):
        """Adversarial where: the note lines come before the document or are
        missing, a note is printed twice or not at all, or the lines of the
        verdict change."""
        rid = self.start_review([make_note("n1", quote="first quote"), make_note("n2", quote="second quote")])
        shown = self.answer_whole(rid)
        code, out, err = self.wait_for(rid)
        self.assertEqual(code, 0, (out, err))
        golden = (shown + "\n" + self.changes_header + f"\n--- {SPEC1} as the human left it ---\n"
                  + self.doc.read_text(encoding="utf-8"))
        self.assertTrue(out.startswith(golden), out)
        tail = out[len(golden):].splitlines()
        self.assertEqual(len(tail), 2, tail)
        self.assertTrue(tail[0].startswith("note n1 ") and "first quote" in tail[0], tail)
        self.assertTrue(tail[1].startswith("note n2 ") and "second quote" in tail[1], tail)

    def test_a_review_with_no_notes_file_prints_exactly_as_before(self):
        """Adversarial where: the note code adds a blank line, a header or a
        stray line to the output of a review kept in a Markdown editor."""
        rid = self.send(str(self.doc))["id"]
        shown = self.answer_whole(rid)
        code, out, err = self.wait_for(rid)
        self.assertEqual(code, 0, (out, err))
        self.assertEqual(out, shown + "\n" + self.changes_header + f"\n--- {SPEC1} as the human left it ---\n"
                         + self.doc.read_text(encoding="utf-8"))

    def test_an_answer_to_one_document_prints_the_notes_of_that_document_only(self):
        """Adversarial where: the lines of every notes file are printed with
        the one answer, so notes on documents still open leak into it."""
        rid = self.start_trio()
        self.write_notes(rid, [make_note("a1")], index=0, file=PLAN)
        self.write_notes(rid, [make_note("b1"), make_note("b2")], index=1, file=SPEC1)
        self.write_notes(rid, [make_note("c1")], index=2, file=SPEC2)
        self.write_partial(rid, [part(SPEC1, 1)])
        code, out, err = self.wait_for(rid)
        self.assertEqual(code, 0, (out, err))
        self.assertEqual([ln.split()[1] for ln in self.lines_starting(out, "note ")], ["b1", "b2"])
