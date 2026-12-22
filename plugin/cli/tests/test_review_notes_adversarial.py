"""Adversarial tests for the notes that travel through the review files,
aimed at how the commands behave under races, failures and hostile input.

Themes: writers racing and dying (a crashed writer's lock and temporary file,
twenty mixed writers), a command that fails half way and leaves part of its
change behind, the time format of a message deciding which message is last
(offsets, a `Z` suffix, a message dated ahead of the clock), the encodings a
Windows author's files arrive in (a byte-order mark on a notes file or on a
tour file), a printed `note` line that must stay one line whatever the quote
holds, ids that try to leave the review folder, fields a newer page writes
that this command does not know, and a review with no notes file that must
fail cleanly in every notes command.
"""

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_review_notes import (  # noqa: E402
    IDLE_SECONDS,
    PROCESS_SECONDS,
    READY_SECONDS,
    NotesProject,
    find_note,
    make_message,
    make_note,
    make_notes_body,
)
from tests.test_review_per_document_verdict import PLAN, SPEC1, SPEC2, answer_body, part  # noqa: E402

LEFTOVER_SUFFIXES = (".lock", ".tmp")


def age(path, seconds):
    """Set the modification time of `path` to `seconds` ago."""
    then = time.time() - seconds
    os.utime(path, (then, then))


class TreeProject(NotesProject):
    def tree(self):
        """Every path under the project folder except git's own."""
        found = []
        for root, dirs, files in os.walk(self.base):
            dirs[:] = [d for d in dirs if d != ".git"]
            found.extend(os.path.join(root, name) for name in dirs + files)
        return sorted(found)

    def leftovers(self):
        return [name for name in self.list_names() if name.endswith(LEFTOVER_SUFFIXES)]

    def steps_file(self, steps, encoding="utf-8"):
        path = self.base / "steps.json"
        path.write_text(json.dumps(steps), encoding=encoding)
        return path


class WritersRaceAndDie(TreeProject):
    def test_twenty_mixed_writers_lose_no_message_no_note_and_no_draft(self):
        """Adversarial where: replies, progress writes and move proposals
        take turns on one file and one of them rewrites it from a stale read,
        so a message, the draft or a proposal vanishes, two messages share one
        time, or a lock or temporary file is left beside the review."""
        rid = self.start_review([make_note("n1"), make_note("n2")], draft="half typed draft")
        jobs = [("--reply", rid, "n1", f"reply {i}") for i in range(8)]
        jobs += [("--progress", rid, "working" if i % 2 == 0 else "done", f"progress {i}",
                  "--step", str(i + 1), "--of", "9") for i in range(6)]
        jobs += [("--propose-move", rid, "n2", f"c-target-{i}") for i in range(6)]
        procs = [self.run_compass(*job) for job in jobs]
        results = [(p.wait(timeout=PROCESS_SECONDS), p.stderr.read()) for p in procs]
        self.assertEqual([code for code, _ in results], [0] * len(jobs), results)
        body = self.read_notes(rid)
        first = find_note(body, "n1")["messages"]
        self.assertEqual(sorted(m["text"] for m in first), sorted(["words of n1"] + [f"reply {i}" for i in range(8)]))
        second = find_note(body, "n2")["messages"]
        proposals = [m["text"] for m in second if "c-target-" in m["text"]]
        self.assertEqual(len(proposals), 6, second)
        self.assertEqual(len({t for t in proposals}), 6, "each proposal names its own card")
        for messages in (first, second):
            stamps = [m["at"] for m in messages]
            self.assertEqual(stamps, sorted(stamps))
            self.assertEqual(len(stamps), len(set(stamps)), "two messages share one time")
        self.assertEqual(body["draft"], "half typed draft")
        self.assertTrue(body["status"]["text"].startswith("progress "), body["status"])
        self.assertEqual(self.leftovers(), [])

    def test_a_dead_writers_lock_and_orphaned_temporary_file_cost_nothing(self):
        """Adversarial where: a writer killed after its temporary file and
        before the rename leaves a lock that blocks every later command for
        good, the orphan is read as the notes file (its ghost note appears),
        the real file loses data on the takeover, or the lock is left behind
        after the command finished."""
        rows = {"lock far past the takeover age": 3600, "lock just under the takeover age": reviewlib.LOCK_SECONDS - 1}
        for name, seconds in rows.items():
            with self.subTest(name):
                rid = self.start_review([make_note("n1"), make_note("n2")], draft="kept draft")
                notes = self.notes_path(rid)
                lock = notes.with_name(notes.name + ".lock")
                lock.write_bytes(b"")
                age(lock, seconds)
                ghost = make_notes_body(rid, 0, SPEC1, [make_note("ghost")])
                orphan = notes.with_name(f"{notes.name}.4242.dead.tmp")
                orphan.write_text(json.dumps(ghost), encoding="utf-8")
                started = time.monotonic()
                proc = self.run_compass("--reply", rid, "n1", "after the crash")
                code, err = proc.wait(timeout=PROCESS_SECONDS), proc.stderr.read()
                self.assertEqual(code, 0, err)
                self.assertLess(time.monotonic() - started, 15)
                body = self.read_notes(rid)
                self.assertEqual([m["text"] for m in find_note(body, "n1")["messages"]],
                                 ["words of n1", "after the crash"])
                self.assertEqual(body["draft"], "kept draft")
                self.assertNotIn("ghost", [n["id"] for n in body["notes"]])
                self.assertFalse(lock.exists(), "the lock of the finished command is left behind")
                self.write_send(rid)
                code, out, err = self.wait_for(rid)
                self.assertEqual(code, 0, (out, err))
                self.assertEqual(self.lines_starting(out, "sent "), [f"sent {rid} 1: {SPEC1}: 1 open notes"])
                self.assertEqual([ln.split()[1] for ln in self.lines_starting(out, "note ")], ["n2"])

    def test_a_reader_is_not_held_up_by_a_lock_and_is_not_confused_by_it(self):
        """Adversarial where: the waiter takes the writers' lock and sits out
        its 30 seconds, or the lock file beside the notes file is read as a
        second notes file of the review."""
        rid = self.start_review([make_note("n1"), make_note("n2")])
        notes = self.notes_path(rid)
        lock = notes.with_name(notes.name + ".lock")
        lock.write_bytes(b"")
        self.write_send(rid)
        started = time.monotonic()
        code, out, err = self.wait_for(rid)
        self.assertEqual(code, 0, (out, err))
        self.assertLess(time.monotonic() - started, READY_SECONDS)
        self.assertEqual(self.lines_starting(out, "sent "), [f"sent {rid} 1: {SPEC1}: 2 open notes"])
        self.assertEqual([path.name for _, path in reviewlib.notes_files(self.request_path(rid))],
                         [notes.name])


class AFailedCommandChangesNothing(TreeProject):
    def test_a_progress_or_tour_that_fails_on_a_later_notes_file_leaves_the_earlier_one_unchanged(self):
        """Adversarial where: the status or the tour is written into the first
        notes file and the command then fails on the second (not whole), so it
        exits 1 saying nothing changed while the first file now says
        `working` and carries a tour."""
        rid = self.start_trio()
        self.write_notes(rid, [make_note("a1")], index=0, file=PLAN)
        self.notes_path(rid, 1).write_text('{"id": "x", "index": 1, "notes": [{"id": "b1", "ki', encoding="utf-8")
        first = self.notes_path(rid, 0)
        steps = self.steps_file([{"note": "a1", "text": "One change."}])
        for name, args in {"progress": ("--progress", rid, "working", "On it", "--step", "1", "--of", "2"),
                           "tour": ("--tour", rid, str(steps))}.items():
            with self.subTest(name):
                before = first.read_bytes()
                code, out, err = self.review(*args)
                if code != 0:
                    self.assertEqual(first.read_bytes(), before, f"exit {code} but {first.name} changed")

    def test_a_notes_command_on_a_review_without_a_notes_file_exits_1_cleanly_and_writes_nothing(self):
        """Adversarial where: progress or a tour on a review no page has noted
        yet creates a file, raises a traceback instead of one line on stderr,
        or exits 0 having stored nothing."""
        rid = self.send(str(self.doc))["id"]
        steps = self.steps_file([{"note": "n1", "text": "One change."}])
        before = self.tree()
        rows = {"progress": ("--progress", rid, "working", "On it"),
                "tour": ("--tour", rid, str(steps)),
                "reply": ("--reply", rid, "n1", "text"),
                "propose-move": ("--propose-move", rid, "n1", "c-target")}
        for name, args in rows.items():
            with self.subTest(name):
                code, out, err = self.review(*args)
                self.assertEqual(code, 1, (out, err))
                self.assertEqual(out, "")
                self.assertEqual(len(err.strip().splitlines()), 1, err)
                self.assertNotIn("Traceback", err)
                self.assertEqual(self.tree(), before)


class TimeDecidesTheLastMessage(TreeProject):
    def test_a_reply_is_the_last_message_whatever_form_the_earlier_times_are_in(self):
        """Adversarial where: the messages are put in time order by comparing
        the time text, so a message written with a `Z` suffix, with no
        fraction, with another UTC offset, or dated ahead of the clock sorts
        after the reply that came later, and the note shows as still waiting
        on Compass."""
        now = datetime.now(timezone.utc)
        earlier = (now - timedelta(hours=3)).astimezone(timezone(timedelta(hours=14)))
        rows = {"dated ahead, Z with milliseconds": "2999-01-01T00:00:00.000Z",
                "dated ahead, Z with no fraction": "2999-01-01T00:00:00Z",
                "three hours ago at UTC+14": earlier.isoformat(timespec="seconds")}
        for name, at in rows.items():
            with self.subTest(name):
                rid = self.start_review([make_note("n1", messages=[{"author": "human", "at": at, "text": "asks"}])])
                code, out, err = self.review("--reply", rid, "n1", "Done: answered.")
                self.assertEqual(code, 0, (out, err))
                messages = find_note(self.read_notes(rid), "n1")["messages"]
                self.assertEqual([m["text"] for m in messages], ["asks", "Done: answered."], messages)
                self.assertFalse(reviewlib.is_open_note(find_note(self.read_notes(rid), "n1")))


class WhatTheCommandsKeep(TreeProject):
    def test_every_command_keeps_fields_it_does_not_know_and_a_message_it_did_not_write(self):
        """Adversarial where: a command rebuilds the file or a message from
        the fields it knows, so a field a newer page wrote (top level, on a
        note, on a message) is dropped, or two messages of one note that share
        author and time collapse into one when a reply is added."""
        twin = [{"author": "human", "at": "2026-01-01T10:00:00+00:00", "text": "first twin", "edited": True},
                {"author": "human", "at": "2026-01-01T10:00:00+00:00", "text": "second twin"}]
        note = make_note("n1", messages=twin)
        note["color"] = "amber"
        rid = self.start_review([note], draft="draft")
        body = self.read_notes(rid)
        body["future"] = {"layout": [1, 2, 3]}
        self.notes_path(rid).write_text(json.dumps(body), encoding="utf-8")
        steps = self.steps_file([{"note": "n1", "text": "One change."}])
        commands = [("--reply", rid, "n1", "Done."), ("--progress", rid, "working", "On it"),
                    ("--tour", rid, str(steps)), ("--propose-move", rid, "n1", "c-target"),
                    ("--progress", rid, "done", "Ready")]
        for args in commands:
            code, out, err = self.review(*args)
            self.assertEqual(code, 0, (args, out, err))
        after = self.read_notes(rid)
        kept = find_note(after, "n1")
        self.assertEqual(after["future"], {"layout": [1, 2, 3]})
        self.assertEqual(kept["color"], "amber")
        self.assertEqual(sorted(m["text"] for m in kept["messages"] if m["at"] == twin[0]["at"]),
                         ["first twin", "second twin"])
        self.assertTrue(any(m.get("edited") is True for m in kept["messages"]))

    def test_a_reply_round_trips_text_of_every_shape(self):
        """Adversarial where: quotes, backslashes, line breaks, tabs, non-ASCII
        text, a leading `--`, or 100 KB of text is changed, cut or refused on
        its way into the file."""
        rows = {"quotes and backslashes": 'say "hi" \\ and \\n not a newline',
                "line breaks and tabs": "line one\r\nline two\n\ttabbed\n",
                "non-ASCII and astral": "日本語 😀 naïve é",
                "leading dashes": "--step 3 --of 9",
                "100 KB": "x" * 100_000 + "é",
                "a lone dash": "-"}
        rid = self.start_review([make_note("n1")])
        for name, text in rows.items():
            with self.subTest(name):
                code, out, err = self.review("--reply", rid, "n1", text)
                self.assertEqual(code, 0, (out, err[:200]))
                self.assertEqual(find_note(self.read_notes(rid), "n1")["messages"][-1]["text"], text)

    def test_a_tour_file_with_a_byte_order_mark_or_crlf_is_read(self):
        """Adversarial where: a steps file written by Windows PowerShell or
        Notepad (UTF-8 with a byte-order mark, CRLF line ends) is refused as
        not JSON, so the agent's tour never reaches the page."""
        steps = [{"note": "n1", "text": "One change."}]
        for name, raw in {"UTF-8 with a mark": b"\xef\xbb\xbf" + json.dumps(steps, indent=2).encode("utf-8"),
                          "CRLF": json.dumps(steps, indent=2).replace("\n", "\r\n").encode("utf-8")}.items():
            with self.subTest(name):
                rid = self.start_review([make_note("n1")])
                path = self.base / "steps.json"
                path.write_bytes(raw)
                code, out, err = self.review("--tour", rid, str(path))
                self.assertEqual(code, 0, (out, err))
                self.assertEqual(self.read_notes(rid)["tour"], steps)

    def test_a_notes_file_with_a_byte_order_mark_or_crlf_is_read(self):
        """Adversarial where: a notes file a Windows tool saved with a
        byte-order mark or CRLF line ends reads as not yet whole, so a send of
        it is never handed on and a reply says the file is absent."""
        for name, mark, newline in [("byte-order mark", b"\xef\xbb\xbf", "\n"), ("CRLF", b"", "\r\n")]:
            with self.subTest(name):
                rid = self.start_review([make_note("n1")])
                text = json.dumps(self.read_notes(rid), indent=2).replace("\n", newline)
                self.notes_path(rid).write_bytes(mark + text.encode("utf-8"))
                self.write_send(rid)
                code, out, err = self.wait_for(rid, IDLE_SECONDS)
                self.assertEqual(code, 0, (out, err))
                self.assertEqual(self.lines_starting(out, "sent "), [f"sent {rid} 1: {SPEC1}: 1 open notes"])
                code, out, err = self.review("--reply", rid, "n1", "ok")
                self.assertEqual(code, 0, (out, err))


class ArgumentsAndIds(TreeProject):
    def test_a_progress_that_is_not_a_whole_step_of_a_count_is_refused_and_the_status_stays(self):
        """Adversarial where: a step without its count, a count of zero, a
        negative step or a word is stored, or a refused progress still
        overwrites the earlier status, or the boundary where the step equals
        the count is refused."""
        rid = self.start_review([make_note("n1")])
        code, out, err = self.review("--progress", rid, "working", "kept", "--step", "1", "--of", "3")
        self.assertEqual(code, 0, (out, err))
        before = self.notes_path(rid).read_bytes()
        refused = {"step alone": ("--step", "2"), "count alone": ("--of", "5"),
                   "step zero": ("--step", "0", "--of", "5"), "count zero": ("--step", "1", "--of", "0"),
                   "negative step": ("--step", "-1", "--of", "5"), "a word": ("--step", "x", "--of", "5")}
        for name, extra in refused.items():
            with self.subTest(name):
                code, out, err = self.review("--progress", rid, "working", "new text", *extra)
                self.assertNotEqual(code, 0, (out, err))
                self.assertEqual(self.notes_path(rid).read_bytes(), before)
        for step, count in [(5, 5), (1, 1)]:
            with self.subTest(f"{step} of {count}"):
                code, out, err = self.review("--progress", rid, "working", "edge",
                                             "--step", str(step), "--of", str(count))
                self.assertEqual(code, 0, (out, err))
                self.assertEqual((self.read_notes(rid)["status"]["step"], self.read_notes(rid)["status"]["of"]),
                                 (step, count))

    def test_ids_that_reach_for_other_places_find_nothing_and_write_nothing(self):
        """Adversarial where: a review id or a note id with path characters is
        joined into a path, so a command reads or creates a file outside the
        review's own folder, or a wildcard in an id matches a real review."""
        rid = self.start_review([make_note("n1")])
        before = self.tree()
        bad_reviews = ["../x", "..\\x", f"../{rid}", "*", f"{rid}*", "", "."]
        for bad in bad_reviews:
            with self.subTest(f"review {bad!r}"):
                for args in [("--reply", bad, "n1", "t"), ("--progress", bad, "working", "t"),
                             ("--propose-move", bad, "n1", "c"), ("--wait", bad, "--timeout", "1")]:
                    code, out, err = self.review(*args)
                    self.assertEqual(code, 1, (args, out, err))
                    self.assertNotIn("Traceback", err)
        for bad in ["../../evil", "..\\evil", "n1/../n1", "n*", ""]:
            with self.subTest(f"note {bad!r}"):
                code, out, err = self.review("--reply", rid, bad, "t")
                self.assertEqual(code, 1, (out, err))
        self.assertEqual(self.tree(), before)
        self.assertEqual(len(find_note(self.read_notes(rid), "n1")["messages"]), 1)

    def test_text_that_looks_like_an_option_is_taken_as_text(self):
        """Adversarial where: the argument parser reads the reply text or the
        progress text as an option because it starts with `--`, so the command
        fails or takes the next word as its value."""
        rid = self.start_review([make_note("n1")])
        for text in ["--wait", "--timeout", "--step"]:
            with self.subTest(text):
                code, out, err = self.review("--reply", rid, "n1", text)
                self.assertEqual(code, 0, (out, err))
                self.assertEqual(find_note(self.read_notes(rid), "n1")["messages"][-1]["text"], text)
                code, out, err = self.review("--progress", rid, "working", text)
                self.assertEqual(code, 0, (out, err))
                self.assertEqual(self.read_notes(rid)["status"]["text"], text)


class PrintedNoteLines(TreeProject):
    def test_a_note_line_stays_one_line_whatever_whitespace_the_quote_holds(self):
        """Adversarial where: a quote or a message holding a Unicode line
        separator, a vertical tab, a carriage return or a next-line character
        is printed raw, so a reader splitting the output into lines gets more
        lines than notes, or non-ASCII text raises on a console that cannot
        encode it."""
        quote = "a\u2028b\x0bc\rd\x85e\x1cf 日本語 😀"
        notes = [make_note("n1", quote=quote, messages=[make_message("human", f"say\u2029this\r\nnow {quote}", 1)]),
                 make_note("n2", quote="plain")]
        rid = self.start_review(notes)
        self.write_send(rid)
        proc = self.run_compass("--wait", rid, "--timeout", str(READY_SECONDS))
        out, err = proc.communicate(timeout=PROCESS_SECONDS)
        self.assertEqual(proc.returncode, 0, err)
        self.assertNotIn("Traceback", err)
        lines = out.splitlines()
        self.assertEqual(len(lines), 1 + 2 * 2, lines)
        self.assertEqual([ln.split()[1] for ln in lines if ln.startswith("note ")], ["n1", "n2"])

    def test_a_verdict_prints_the_plans_note_line_for_each_note_that_is_not_deleted(self):
        """Adversarial where: the note lines after a verdict use another shape
        than the one `--wait` prints, a deleted note is printed, a note of a
        stale notes file beyond the listed documents is printed, or a resolved
        note carries something before the shape the other lines have."""
        rid = self.start_trio()
        self.write_notes(rid, [make_note("a1", "suggestion", "Gate card", "the \"gate\" words"),
                               make_note("a2", deleted=True),
                               make_note("a3", resolved=True, card="Done card", quote="settled")],
                         index=0, file=PLAN)
        self.write_notes(rid, [make_note("stale")], index=5, file="specs/GONE.md")
        body = answer_body(rid, [part(PLAN, 0), part(SPEC1, 1), part(SPEC2, 2)])
        reviewlib.verdict_path(self.request_path(rid)).write_text(json.dumps(body), encoding="utf-8")
        code, out, err = self.wait_for(rid)
        self.assertEqual(code, 0, (out, err))
        lines = self.lines_starting(out, "note ")
        self.assertEqual(len(lines), 2, lines)
        self.assertEqual(lines[0], 'note a1 suggestion card "Gate card": "the "gate" words"')
        self.assertTrue(lines[1].startswith('note a3 comment card "Done card": "settled"'), lines[1])
        self.assertNotIn("stale", out)
        self.assertNotIn("note a2", out)


class AnswerAndSendTogether(TreeProject):
    def test_an_answer_and_a_send_waiting_together_are_each_handed_on_once_over_two_waits(self):
        """Adversarial where: the send hides behind the answer for good (the
        waiter ends on the answer and the send is marked or never looked at
        again), the answer is printed twice, or the send's note lines carry
        the notes of the answered document."""
        rid = self.start_trio()
        self.write_notes(rid, [make_note("a1")], index=0, file=PLAN)
        self.write_notes(rid, [make_note("c1"), make_note("c2")], index=2, file=SPEC2)
        self.write_partial(rid, [part(PLAN, 0)])
        self.write_send(rid, 1, index=2, file=SPEC2)
        code, first, err = self.wait_for(rid)
        self.assertEqual(code, 0, (first, err))
        self.assertEqual(self.lines_starting(first, "sent "), [])
        self.assertEqual([ln.split()[1] for ln in self.lines_starting(first, "note ")], ["a1"])
        code, second, err = self.wait_for(rid)
        self.assertEqual(code, 0, (second, err))
        self.assertEqual(self.lines_starting(second, "sent "), [f"sent {rid} 1: {SPEC2}: 2 open notes"])
        self.assertEqual([ln.split()[1] for ln in self.lines_starting(second, "note ")], ["c1", "c2"])
        self.assertNotIn("note a1", second)
        self.assertNotIn("words of a1", second)
        code, third, err = self.wait_for(rid, IDLE_SECONDS)
        self.assertEqual(code, 1, (third, err))
        self.assertEqual(self.lines_starting(third, "sent "), [])


class TourAcrossDocuments(TreeProject):
    def test_a_tour_alternating_between_two_documents_keeps_each_documents_steps_in_order(self):
        """Adversarial where: steps that alternate between two documents (one
        note named twice) are dropped, deduplicated or reordered inside their
        own document's file, or a second tour that names notes of one document
        only leaves the first tour's steps in the other document's file."""
        rid = self.start_trio()
        self.write_notes(rid, [make_note("a1"), make_note("a2")], index=0, file=PLAN)
        self.write_notes(rid, [make_note("b1")], index=1, file=SPEC1)
        steps = [{"note": "a1", "text": "First a."}, {"note": "b1", "text": "First b."},
                 {"note": "a2", "text": "Second a."}, {"note": "b1", "text": "Second b."},
                 {"note": "a1", "text": "Third a."}]
        code, out, err = self.review("--tour", rid, str(self.steps_file(steps)))
        self.assertEqual(code, 0, (out, err))
        self.assertEqual([s["text"] for s in self.read_notes(rid, 0)["tour"]], ["First a.", "Second a.", "Third a."])
        self.assertEqual([s["text"] for s in self.read_notes(rid, 1)["tour"]], ["First b.", "Second b."])
        code, out, err = self.review("--tour", rid, str(self.steps_file([{"note": "a2", "text": "Only a."}])))
        self.assertEqual(code, 0, (out, err))
        self.assertEqual([s["text"] for s in self.read_notes(rid, 0)["tour"]], ["Only a."])
        self.assertEqual(self.read_notes(rid, 1)["tour"], [])
