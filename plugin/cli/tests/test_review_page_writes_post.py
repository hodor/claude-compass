"""Post-build tests for the page-side writers of `reviewlib`: the defects only
the finished code reveals (the exclusivity of a send file, the zone label `Z`,
what the message key does to existing callers, page values of the wrong shape,
text outside ASCII, a file another handle holds open on Windows).

Adversarial themes: a send file replaced by a rename after another writer took
its number, a malformed page value that escapes as some exception other than
`NotesError` or leaves a stray file, a message dropped by the new key, a lock
that is not given back, and a write that fails half way and leaves the notes
file or a temporary behind.
"""

import builtins
import contextlib
import copy
import io
import json
import os
import re
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_review_notes import find_note, make_message, make_note  # noqa: E402
from tests.test_review_page_writes import (  # noqa: E402
    HELD_SECONDS,
    JOIN_SECONDS,
    PageProject,
    page_function,
    run_in_thread,
)

SEND_NAME = re.compile(r"\.send\.\d+\.json$")
SENTINEL = b'{"sentinel": "another writer made this send first"}'


@contextlib.contextmanager
def another_writer_takes_the_send_first():
    """For the first call that creates or replaces a `<id>.send.<n>.json`, the
    file is made by 'another writer' just before the call goes through. The
    box's `struck` holds the path it made."""
    box = {"struck": None}
    real_open, real_io_open = builtins.open, io.open
    real = {name: getattr(os, name) for name in ("replace", "rename", "link", "open")}

    def strike(target):
        if box["struck"] is None and SEND_NAME.search(str(target)) and not os.path.exists(target):
            with real_open(target, "xb") as made:
                made.write(SENTINEL)
            box["struck"] = str(target)

    def wrap_second(name):
        def call(src, dst, *args, **kwargs):
            strike(dst)
            return real[name](src, dst, *args, **kwargs)
        return call

    def wrap_open_flags(path, *args, **kwargs):
        strike(path)
        return real["open"](path, *args, **kwargs)

    def wrap_open_mode(real_function):
        def call(file, *args, **kwargs):
            if isinstance(file, (str, bytes, os.PathLike)):
                strike(file)
            return real_function(file, *args, **kwargs)
        return call

    patched = [(os, "replace", wrap_second("replace")), (os, "rename", wrap_second("rename")),
               (os, "link", wrap_second("link")), (os, "open", wrap_open_flags),
               (builtins, "open", wrap_open_mode(real_open)), (io, "open", wrap_open_mode(real_io_open))]
    originals = [(owner, name, getattr(owner, name)) for owner, name, _ in patched]
    for owner, name, replacement in patched:
        setattr(owner, name, replacement)
    try:
        yield box
    finally:
        for owner, name, original in originals:
            setattr(owner, name, original)


class SendFileIsExclusive(PageProject):
    def test_a_send_number_another_writer_took_between_choice_and_write_is_never_overwritten(self):
        """Adversarial where: `write_send` picks the next number under
        `<id>.send.lock`, but the Obsidian add-on's send takes no such lock; a
        file made at that number after the choice is replaced by the rename that
        writes the send whole, so the add-on's send is lost and its waiter hands
        on the page's send in its place."""
        rid = self.start_review([make_note("n1")])
        path = self.request_path(rid)
        with another_writer_takes_the_send_first() as race:
            body = page_function(self, "write_send")(path, 0, ["n1"])
        self.assertIsNotNone(race["struck"], "the other writer never got in: no send file was created by the call")
        struck = Path(race["struck"])
        self.assertEqual(struck.read_bytes(), SENTINEL, "the send another writer made was overwritten")
        self.assertNotEqual(self.send_path(rid, body["n"]), struck)
        self.assertEqual(json.loads(self.send_path(rid, body["n"]).read_text(encoding="utf-8")), body)
        self.assertEqual(self.leftovers(), [])


class SendTurn(PageProject):
    def send_lock(self, rid):
        return reviewlib.review_dir(self.vault) / f"{rid}.send.lock"

    def test_a_send_waits_for_the_send_turn_and_takes_over_a_dead_writers_turn(self):
        """Adversarial where: `write_send` ignores `<id>.send.lock` and numbers
        a send while another writer is mid-number, never gives the lock back, or
        waits out a lock a dead writer left behind (older than the lock age)
        instead of taking it over."""
        rid = self.start_review([make_note("n1")])
        path = self.request_path(rid)
        lock = self.send_lock(rid)
        with self.subTest("a fresh lock holds the send back"):
            lock.write_bytes(b"")
            thread, box = run_in_thread(lambda: page_function(self, "write_send")(path, 0, ["n1"]))
            time.sleep(HELD_SECONDS)
            self.assertTrue(thread.is_alive(), f"the send did not wait for the send turn: {box}")
            self.assertEqual(reviewlib.send_files(path), [])
            lock.unlink()
            thread.join(JOIN_SECONDS)
            self.assertEqual(box["result"]["n"], 1, box)
            self.assertFalse(lock.exists())
            self.assertEqual(self.leftovers(), [])
        with self.subTest("a lock older than the lock age is taken over"):
            lock.write_bytes(b"")
            old = time.time() - reviewlib.LOCK_SECONDS - 5
            os.utime(lock, (old, old))
            started = time.monotonic()
            body = page_function(self, "write_send")(path, 0, ["n1"])
            self.assertEqual(body["n"], 2)
            self.assertLess(time.monotonic() - started, reviewlib.LOCK_SECONDS / 2)
            self.assertEqual(self.leftovers(), [])

    def test_a_send_time_is_kept_when_it_is_an_iso_time_in_any_zone_label_and_replaced_otherwise(self):
        """Adversarial where: the time check added to the send reads `Z` or a
        zone-less time as not a time and replaces the page's time with now, or a
        time that is no text at all (a number, an empty string) is kept."""
        rid = self.start_review([make_note("n1")])
        path = self.request_path(rid)
        kept = ["2026-03-04T10:00:00Z", "2026-03-04T10:00:00.250Z", "2026-03-04T10:00:00",
                "2026-03-04T10:00:00+05:30"]
        replaced = [12345, "", "tomorrow"]
        for at in kept:
            with self.subTest(f"kept {at!r}"):
                self.assertEqual(page_function(self, "write_send")(path, 0, ["n1"], at)["at"], at)
        for at in replaced:
            with self.subTest(f"replaced {at!r}"):
                body = page_function(self, "write_send")(path, 0, ["n1"], at)
                self.assertNotEqual(body["at"], at)
                self.assertIsNotNone(reviewlib._moment(body["at"]))


class ZoneLabel(PageProject):
    def test_messages_with_a_z_label_are_ordered_by_the_moment_they_name(self):
        """Adversarial where: a time ending `Z` is read as no time, so its
        message is sorted ahead of every message that has a readable time (the
        page shows a reply before the note it answers), or an offset time is
        ordered by its text instead of the moment it names."""
        z_late = {"author": "human", "at": "2026-03-04T10:00:01.500Z", "text": "late"}
        z_mid = {"author": "compass", "at": "2026-03-04T10:00:00Z", "text": "mid"}
        offset_early = {"author": "human", "at": "2026-03-04T11:00:00+02:00", "text": "early"}
        plus_zero = {"author": "human", "at": "2026-03-04T09:30:00+00:00", "text": "between"}
        unreadable = {"author": "human", "at": "yesterday", "text": "no time"}
        for lists in ([[z_late, unreadable], [plus_zero, z_mid, offset_early]],
                      [[offset_early], [z_mid], [unreadable, plus_zero, z_late]]):
            merged = reviewlib.merge_messages(*lists)
            self.assertEqual([m["text"] for m in merged], ["no time", "early", "between", "mid", "late"])

    def test_a_reply_lands_after_a_z_labelled_message_in_the_far_future(self):
        """Adversarial where: the stamp of a reply ignores a message whose time
        ends `Z`, so Compass's answer is dated before the question it answers
        and sorts above it."""
        future = {"author": "human", "at": "2099-01-01T00:00:00Z", "text": "from the future"}
        rid = self.start_review([make_note("n1", messages=[future])])
        reviewlib.reply(self.request_path(rid), "n1", "answering")
        messages = find_note(self.read_notes(rid), "n1")["messages"]
        self.assertEqual([m["text"] for m in messages], ["from the future", "answering"])
        self.assertGreater(reviewlib._moment(messages[1]["at"]), reviewlib._moment(future["at"]))


class MessageKeyCallers(PageProject):
    def test_a_reply_and_a_proposal_keep_every_message_the_file_holds_even_with_a_shared_key(self):
        """Adversarial where: the key that merges page messages is also applied
        to the file's own list, so a file holding two messages of one author and
        time (one written by the add-on, one by a page) loses the second when
        Compass replies or proposes a move; or a message with no author or time
        is swallowed."""
        at = "2026-03-04T10:00:00.000+00:00"
        held = [{"author": "human", "at": at, "text": "first at this moment"},
                {"author": "human", "at": at, "text": "second at this moment"},
                {"text": "no author, no time, one"}, {"text": "no author, no time, two"}]
        rid = self.start_review([make_note("n1", messages=copy.deepcopy(held)),
                                 make_note("n2", messages=[make_message("human", "ask", 1)])])
        path = self.request_path(rid)
        for name, call in {"reply": lambda: reviewlib.reply(path, "n1", "an answer"),
                           "propose_move": lambda: reviewlib.propose_move(path, "n1", "c-idea")}.items():
            with self.subTest(name):
                call()
                texts = [m["text"] for m in find_note(self.read_notes(rid), "n1")["messages"]]
                for message in held:
                    self.assertIn(message["text"], texts)

    def test_two_messages_with_no_author_and_no_time_from_a_page_are_both_kept(self):
        """Adversarial where: the key of a message with neither field is one
        shared value, so the second of two different later messages is dropped
        as a copy of the first and a message the page sent is lost."""
        first = {"text": "one"}
        second = {"text": "two"}
        merged = reviewlib.merge_messages([], [first, second])
        self.assertEqual([m["text"] for m in merged], ["one", "two"])


class BadPageValues(PageProject):
    def untouched(self, rid, call):
        """`call` is refused with `NotesError` and leaves the directory as it was."""
        names = self.list_names()
        notes = self.notes_path(rid)
        before = notes.read_bytes() if notes.exists() else None
        with self.assertRaises(reviewlib.NotesError):
            call()
        self.assertEqual(self.list_names(), names)
        self.assertEqual(notes.read_bytes() if notes.exists() else None, before)

    def test_a_value_of_the_wrong_type_is_refused_with_notes_error_and_changes_nothing(self):
        """Adversarial where: a page value that is JSON but of the wrong type
        (a text where a list or a whole number goes, a bool for a count, a
        null map) escapes as TypeError or AttributeError, is taken as another
        value (True read as 1), or half-writes before it fails."""
        rid = self.start_review([make_note("n1")])
        path = self.request_path(rid)
        self.put_rich(rid)
        save = page_function(self, "save_page_notes")
        draft = page_function(self, "save_draft")
        tour = page_function(self, "mark_tour_seen")
        move = page_function(self, "accept_move")
        send = page_function(self, "write_send")
        note = make_note("n3")
        rows = {
            "notes is a dict": lambda: save(path, 0, {"id": "n3"}, {}, {}),
            "notes is null": lambda: save(path, 0, None, {}, {}),
            "bases is null": lambda: save(path, 0, [note], None, {}),
            "bases is a list": lambda: save(path, 0, [note], [], {}),
            "id_map is null": lambda: save(path, 0, [note], {}, None),
            "id_map is a list": lambda: save(path, 0, [note], {}, []),
            "draft note id is a number": lambda: draft(path, 0, 5, "text"),
            "draft text is null": lambda: draft(path, 0, "n1", None),
            "tour round 0": lambda: tour(path, 0, 0),
            "tour round negative": lambda: tour(path, 0, -3),
            "tour round true": lambda: tour(path, 0, True),
            "tour round is a text": lambda: tour(path, 0, "2"),
            "tour round is a fraction": lambda: tour(path, 0, 2.0),
            "tour round is null": lambda: tour(path, 0, None),
            "move card is empty": lambda: move(path, 0, "n1", ""),
            "move card is null": lambda: move(path, 0, "n1", None),
            "move card is a number": lambda: move(path, 0, "n1", 7),
            "move of a note that is not there": lambda: move(path, 0, "n99", "c-idea"),
            "send names one id as a text": lambda: send(path, 0, "n1"),
            "send names null": lambda: send(path, 0, None),
            "send names a number": lambda: send(path, 0, ["n1", 7]),
        }
        for name, call in rows.items():
            with self.subTest(name):
                self.untouched(rid, call)

    def test_a_document_position_that_is_not_a_listed_whole_number_is_refused_and_creates_no_file(self):
        """Adversarial where: `index` arrives from a page address as a text, a
        float or a bool: True passes the range check as 1 and creates
        `<id>.notes.True.json`, a text raises TypeError, a float indexes the
        list and raises TypeError."""
        rid = self.start_trio()
        path = self.request_path(rid)
        positions = {"a text": "0", "a float": 1.0, "true": True, "null": None, "negative": -1, "past the end": 3}
        calls = {
            "save_page_notes": lambda i: page_function(self, "save_page_notes")(path, i, [make_note("n1")], {}, {}),
            "save_draft": lambda i: page_function(self, "save_draft")(path, i, "n1", "text"),
            "mark_tour_seen": lambda i: page_function(self, "mark_tour_seen")(path, i, 1),
            "accept_move": lambda i: page_function(self, "accept_move")(path, i, "n1", "c-idea"),
            "write_send": lambda i: page_function(self, "write_send")(path, i, []),
        }
        for function, call in calls.items():
            for label, position in positions.items():
                with self.subTest(f"{function}, index {label}"):
                    names = self.list_names()
                    with self.assertRaises(reviewlib.NotesError):
                        call(position)
                    self.assertEqual(self.list_names(), names)

    def test_a_note_of_an_odd_shape_never_costs_the_file_a_note_or_a_message_or_raises_another_error(self):
        """Adversarial where: a page note whose messages are not a list or hold
        non-objects, an anchor that is a text, a duplicate id, or a file that
        holds a stray non-note entry or a note with `messages` null makes the
        merge raise AttributeError or TypeError, or drops a note or message the
        file held."""
        held_n1 = make_note("n1", messages=[make_message("human", "kept words", 1)])
        held_null = make_note("n4")
        held_null["messages"] = None
        held = [held_n1, "stray entry", {"no": "id"}, held_null]
        rows = {
            "messages is a text": make_note("n1", messages=None) | {"messages": "oops"},
            "messages hold non-objects": make_note("n1", messages=["junk", 5, None, ["x"]]),
            "anchor is a text": make_note("n1") | {"anchor": "somewhere"},
            "same id twice with other words": [make_note("n1", messages=[make_message("human", "a", 3)]),
                                               make_note("n1", messages=[make_message("human", "b", 4)])],
            "the note the file holds with null messages": make_note("n4", messages=[make_message("human", "late", 5)]),
            "a number for an id and a text for a note": [make_note("n1") | {"id": 5}, "not a note", 7],
        }
        rid = self.start_review([])
        path = self.request_path(rid)
        for name, sent in rows.items():
            with self.subTest(name):
                body = {**self.read_notes(rid), "notes": copy.deepcopy(held)}
                self.notes_path(rid).write_text(json.dumps(body), encoding="utf-8")
                sent_notes = sent if isinstance(sent, list) else [sent]
                try:
                    page_function(self, "save_page_notes")(path, 0, copy.deepcopy(sent_notes), {}, {})
                except reviewlib.NotesError:
                    pass
                after = self.read_notes(rid)["notes"]
                for note in held:
                    if isinstance(note, dict) and isinstance(note.get("id"), str):
                        found = [n for n in after if isinstance(n, dict) and n.get("id") == note["id"]]
                        self.assertEqual(len(found), 1, f"{note['id']} is not in the file once")
                        for message in note["messages"] or []:
                            self.assertIn(message, found[0]["messages"])
                self.assertIn("stray entry", after)
                self.assertEqual(self.leftovers(), [])


class OutsideAscii(PageProject):
    TEXTS = {
        "emoji outside the basic plane": "ship it \U0001F680\U0001F1E7\U0001F1F7",
        "CJK": "\u6ce8\u91ca\u3092\u8aad\u3080",
        "combining marks": "cafe\u0301 vs caf\u00e9",
        "right to left": "\u05e9\u05dc\u05d5\u05dd \u0645\u0631\u062d\u0628\u0627",
        "line separators": "one\u2028two\u2029three",
        "a null character": "before\x00after",
        "windows line break": "a\r\nb\nc",
    }

    def test_text_outside_ascii_is_stored_and_read_back_as_written_in_every_writer(self):
        """Adversarial where: a writer that cannot write text outside ASCII (a
        narrow default encoding on Windows), escapes it so the file no longer
        holds the characters, or turns a line break the page wrote into another
        one when it writes whole."""
        rid = self.start_review([make_note("n1")])
        path = self.request_path(rid)
        for k, (name, text) in enumerate(self.TEXTS.items()):
            with self.subTest(name):
                note_id = f"n{30 + k}"
                note = make_note(note_id, messages=[make_message("human", text, 7 + k)])
                note["anchor"]["quote"] = text
                returned = page_function(self, "save_page_notes")(path, 0, [note], {}, {})
                self.assertEqual(find_note(returned, note_id)["messages"][0]["text"], text)
                self.assertEqual(find_note(returned, note_id)["anchor"]["quote"], text)
                drafted = page_function(self, "save_draft")(path, 0, "n1", text)
                self.assertEqual(drafted["draft"], text)
                on_disk = self.read_notes(rid)
                self.assertEqual((on_disk["draft"], find_note(on_disk, note_id)["messages"][0]["text"]), (text, text))
                if all(ch >= " " for ch in text):
                    self.assertIn(text.encode("utf-8"), self.notes_path(rid).read_bytes())
                self.assertEqual(self.leftovers(), [])

    def test_a_lone_surrogate_in_a_page_value_is_stored_or_refused_with_notes_error_and_the_file_survives(self):
        """Adversarial where: a page sends JSON text holding a lone surrogate
        (valid JSON, not valid UTF-8); writing it raises UnicodeEncodeError,
        which is no `NotesError`, from inside the turn."""
        rid = self.start_review([make_note("n1")])
        path = self.request_path(rid)
        before = self.notes_path(rid).read_bytes()
        calls = {
            "save_page_notes": lambda: page_function(self, "save_page_notes")(
                path, 0, [make_note("n3", messages=[make_message("human", "a \ud83d b", 7)])], {}, {}),
            "save_draft": lambda: page_function(self, "save_draft")(path, 0, "n1", "a \ud83d b"),
        }
        for name, call in calls.items():
            with self.subTest(name):
                try:
                    call()
                except reviewlib.NotesError:
                    self.assertEqual(self.notes_path(rid).read_bytes(), before)
                self.assertIsNotNone(reviewlib.read_notes(self.notes_path(rid)))
                self.assertEqual(self.leftovers(), [])
                self.notes_path(rid).write_bytes(before)


@unittest.skipUnless(sys.platform == "win32", "a file another handle holds open blocks the rename on Windows only")
class OpenByAnotherHandle(PageProject):
    def hold_open(self, target, seconds):
        """Open `target` for reading, as a waiter that reads the notes file does,
        and keep it open for `seconds`."""
        opened = threading.Event()

        def hold():
            with open(target, "rb") as handle:
                handle.read(1)
                opened.set()
                time.sleep(seconds)

        thread = threading.Thread(target=hold, daemon=True)
        thread.start()
        self.assertTrue(opened.wait(JOIN_SECONDS))
        return thread

    def test_a_write_whole_waits_out_a_short_hold_and_a_long_hold_leaves_the_file_and_the_turn_clean(self):
        """Adversarial where: the rename over a notes file another handle has
        open fails at once with PermissionError (the page's write is lost), or a
        hold that outlasts the retries leaves the old file half replaced, the
        `.tmp` file or the lock behind and every later writer waiting on it."""
        rid = self.start_review([make_note("n1")])
        target = self.notes_path(rid)
        with self.subTest("a hold shorter than the retries"):
            holder = self.hold_open(target, 0.3)
            body = page_function(self, "mark_tour_seen")(self.request_path(rid), 0, 4)
            holder.join(JOIN_SECONDS)
            self.assertEqual(body["tour_seen"], 4)
            self.assertEqual(self.read_notes(rid)["tour_seen"], 4)
            self.assertEqual(self.leftovers(), [])
        with self.subTest("a hold longer than the retries"):
            before = target.read_bytes()
            holder = self.hold_open(target, 3.0)
            failure = None
            try:
                page_function(self, "mark_tour_seen")(self.request_path(rid), 0, 9)
            except Exception as error:  # noqa: BLE001 - the kind of error is what the test reports
                failure = error
            holder.join(JOIN_SECONDS)
            self.assertIsNotNone(failure, "the write claimed success while another handle held the file")
            self.assertIsInstance(failure, (reviewlib.NotesError, OSError), f"{type(failure).__name__}: {failure}")
            self.assertEqual(target.read_bytes(), before)
            self.assertEqual(self.leftovers(), [])


if __name__ == "__main__":
    unittest.main()
