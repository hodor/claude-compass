"""Tests for the page side of a review's files: the functions `reviewlib` offers
so any host (a note service, a browser page) writes what the Obsidian add-on
writes in JavaScript, each under the `<notes file>.lock` turn that `compass
review --reply` takes, written whole and returned as read back.

The interface these tests hold the builder to. `request_path` is the `Path` of
`<id>.request.json`; `index` is the 0-based position of the listed document, so
the notes file is `<id>.notes.<index>.json`. Every function returns the body it
wrote as read back from disk: a dict equal to the JSON now in the file.

    save_page_notes(request_path, index, notes, bases, id_map) -> notes body
        `notes` are the page's note dicts. `bases` maps a frame note id to the
        copy of that note the frame last sent; a note with no entry counts every
        field as changed by the page. `id_map` maps a frame note id to the file
        note id the frame was given; it is updated in place when a note is
        renamed, and the caller keeps one per open page. A port of the add-on's
        `claimNoteIds` and `mergeNotes`: the shared cases in
        `fixtures/notes_merge/cases.json` give each result.
    save_draft(request_path, index, note_id, text) -> notes body
        `note_id` is the file's id (the caller applies its id map). A non-empty
        `text` becomes `draft` and `draft_note`; an empty one clears `draft` and
        removes `draft_note`, unless `draft_note` names another note.
    mark_tour_seen(request_path, index, round) -> notes body
        `tour_seen` becomes the larger of its integer value (0 when absent or
        not an integer) and `round`.
    accept_move(request_path, index, note_id, card_id) -> notes body
        The note's anchor `card_id` becomes `card_id` and a `proposal` for that
        card is removed.
    write_send(request_path, index, note_ids, at=None) -> send body
        Creates the next `<id>.send.<n>.json` (`{"id", "n", "index", "file",
        "at"}`) and returns it. `note_ids` are file ids; a send naming a note the
        saved notes file does not hold raises NotesError and writes nothing.

A page's first write creates the notes file `{"id", "index", "file", "notes":
[], "draft": "", "status": null, "tour": []}` with the id of the request and the
file the request lists at `index`. A notes file that is not yet whole JSON is read
again; one that stays torn raises `reviewlib.NotesError` and is left as it was.

Adversarial themes: a page write that waits for no turn or hands the turn back
early, a first write that overwrites a file another writer just made, a torn file
read as absent and replaced, a stale page that turns a deleted note back, an empty
draft that wipes another note's draft, a tour number that goes down, a move that
keeps its proposal, two sends sharing a number, a send that names a note never
saved, a field the writer did not touch dropped from the file, and a message
lost between a page write and a `--reply`.
"""

import copy
import json
import os
import sys
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path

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
from tests.test_review_per_document_verdict import SPEC1  # noqa: E402

CASES_PATH = Path(__file__).resolve().parent / "fixtures" / "notes_merge" / "cases.json"
CASES = json.loads(CASES_PATH.read_text(encoding="utf-8"))
TORN_TEXT = '{"id": "x", "index": 0, "notes": [{"id": "n1", "ki'
HELD_SECONDS = 0.5
JOIN_SECONDS = 15


def page_function(test, name):
    """The `reviewlib` function `name`; the test fails when it does not exist."""
    function = getattr(reviewlib, name, None)
    if function is None:
        test.fail(f"reviewlib.{name} does not exist")
    return function


def run_in_thread(call):
    """Run `call` in a thread; the box holds `result` or `error` once it ends."""
    box = {}

    def work():
        try:
            box["result"] = call()
        except BaseException as error:  # noqa: BLE001 - the test reports what the call raised
            box["error"] = error

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread, box


class PageProject(NotesProject):
    def lock_path(self, rid, index=0):
        notes = self.notes_path(rid, index)
        return notes.with_name(notes.name + ".lock")

    def leftovers(self):
        return [name for name in self.list_names() if name.endswith((".lock", ".tmp"))]

    def put_rich(self, rid):
        """A notes file that carries every field a page writer must leave alone."""
        first = make_note("n1", messages=[make_message("human", "first words", 1), make_message("compass", "asked back", 2)])
        first["proposal"] = {"card_id": "c-idea", "at": "2026-01-03T10:00:00+00:00"}
        body = make_notes_body(rid, 0, SPEC1, [first, make_note("n2")], draft="typed on n1",
                               status={"state": "working", "text": "On it", "step": 1, "of": 2, "after_send": 0},
                               tour=[{"note": "n1", "text": "One change."}])
        body.update(draft_note="n1", tour_seen=1, x_future={"keep": [1, 2]})
        self.notes_path(rid).write_text(json.dumps(body), encoding="utf-8")
        return body

    def calls(self, rid):
        """One zero-argument call per page writer, each making a visible change to `put_rich`'s file."""
        path = self.request_path(rid)
        return {
            "save_page_notes": lambda: page_function(self, "save_page_notes")(
                path, 0, [make_note("n3", messages=[make_message("human", "from the page", 5)])], {}, {}),
            "save_draft": lambda: page_function(self, "save_draft")(path, 0, "n2", "new draft"),
            "mark_tour_seen": lambda: page_function(self, "mark_tour_seen")(path, 0, 5),
            "accept_move": lambda: page_function(self, "accept_move")(path, 0, "n1", "c-idea"),
        }

    def assert_whole_read_back(self, rid, returned, index=0):
        self.assertEqual(returned, self.read_notes(rid, index))
        self.assertEqual(self.leftovers(), [])


class SharedMergeCases(PageProject):
    def test_every_shared_case_gives_the_notes_file_its_after(self):
        """Adversarial where: the Python port of the add-on's merge differs from
        it on one rule (a renamed id, a base, a deleted note, a message's key,
        a zone-less time, a key order) so a page and a host disagree about the
        notes file after the same send."""
        rid = self.start_review([make_note("n1")])
        save = page_function(self, "save_page_notes")
        for case in CASES["merge_cases"]:
            with self.subTest(case["name"]):
                self.write_notes(rid, copy.deepcopy(case["file_before"]))
                id_map = copy.deepcopy(case["id_map"])
                body = save(self.request_path(rid), 0, copy.deepcopy(case["page_notes"]),
                            copy.deepcopy(case["frame_base"]), id_map, loaded=case.get("loaded"))
                self.assertEqual(body["notes"], case["file_after"])
                self.assertEqual(self.read_notes(rid)["notes"], case["file_after"])
                self.assertEqual(id_map, case.get("id_map_after", case["id_map"]))


class NoteStoredUnderAnotherId(PageProject):
    """A page whose note `n1` the file holds as `n2`, and a service that began
    after the page opened, so that it holds no id map of it."""

    THEIRS = make_note("n1", quote="theirs", messages=[make_message("human", "their words", 1)])

    def mine(self, *texts, note_id="n1", quote="mine", **fields):
        messages = [make_message("human", text, 2 + day) for day, text in enumerate(texts)]
        return {**make_note(note_id, quote=quote, messages=messages), "anchor": {"card_id": "c-1", "quote": quote}, **fields}

    def save(self, rid, *notes, id_map=None):
        """What a page's save leaves: `{file id: [text]}`, and the id map."""
        id_map = {} if id_map is None else id_map
        body = reviewlib.save_page_notes(self.request_path(rid), 0, copy.deepcopy(list(notes)), {}, id_map)
        return {n["id"]: [m["text"] for m in n["messages"]] for n in body["notes"]}, id_map

    def test_a_note_is_found_again_by_every_later_service_and_takes_the_words_added_meanwhile(self):
        """Adversarial where: each restart stores the page's note once more, or
        the words added while no service ran go to a copy of the note."""
        first, both = self.mine("one"), self.mine("one", "two")
        gone = {**self.mine("one", "two"), "messages": both["messages"][1:],
                "removed": [{"author": "human", "at": first["messages"][0]["at"]}]}
        drawn = self.mine()
        moved = {**self.mine("said later"), "anchor": {**drawn["anchor"], "spot": {"x": 0.5}}}
        rows = {
            "sent again": ([first, first, first], ["one"]),
            "a message was added": ([first, both, both], ["one", "two"]),
            "its first message was deleted": ([both, gone, gone], ["two"]),
            "its only message was deleted": ([first, {**first, "messages": [], "removed": gone["removed"]}], []),
            "drawn, and given words later": ([drawn, drawn, moved, moved], ["said later"]),
            "deleted": ([{**first, "deleted": True}] * 2, ["one"]),
            "drawn, and deleted later": ([drawn, {**drawn, "deleted": True}, {**drawn, "deleted": True}], []),
        }
        for name, (saves, texts) in rows.items():
            with self.subTest(name):
                rid = self.start_review([self.THEIRS])
                for note in saves:
                    found, id_map = self.save(rid, note)
                self.assertEqual((found, id_map), ({"n1": ["their words"], "n2": texts}, {"n1": "n2"}))

    def test_two_different_notes_are_never_joined(self):
        """Adversarial where: a note is taken for another because both mark one
        spot, and its words land in a thread, or under a deletion, of another page;
        or two notes of one page end under one id."""
        spot = self.mine(note_id="n5")
        rows = {
            "another page's note with words marks the same spot": (
                {**spot, "messages": [make_message("human", "of n5", 9)]}, [self.mine()], {"n5": ["of n5"], "n6": []}),
            "a deleted note marks the same spot": ({**spot, "deleted": True}, [self.mine("new")], {"n5": [], "n6": ["new"]}),
            "an empty note marks another spot of the card": (
                {**spot, "anchor": {**spot["anchor"], "share": {"x": 0.1}}}, [self.mine("new")], {"n5": [], "n6": ["new"]}),
            "another author's message has the same time": (
                {**spot, "messages": [make_message("compass", "of n5", 2)]}, [self.mine("new")],
                {"n5": ["of n5"], "n6": ["new"]}),
            "two notes of the page, one of them stored": (
                self.mine("one", note_id="n5"), [self.mine("one"), self.mine("one", note_id="n5")],
                {"n5": ["one"], "n6": ["one"]}),
            "the words count before the spot": (
                spot, [self.mine("one"), self.mine("two", note_id="n7")], {"n5": ["one"], "n7": ["two"]}),
        }
        for name, (held, notes, wanted) in rows.items():
            with self.subTest(name):
                rid = self.start_review([self.THEIRS, held])
                self.assertEqual(self.save(rid, *notes)[0], {"n1": ["their words"], **wanted})
        with self.subTest("an empty note comes before the one with the same words"):
            rid = self.start_review([self.THEIRS, spot, self.mine("one", note_id="n6")])
            self.assertEqual(self.save(rid, self.mine("one")), (
                {"n1": ["their words"], "n5": [], "n6": ["one"]}, {"n1": "n6"}))
        with self.subTest("the page's empty note is stored under the id of its note with words"):
            rid = self.start_review([self.THEIRS, self.mine(note_id="n2", quote=""), self.mine("w", note_id="n3", quote="")])
            found, id_map = self.save(rid, self.mine(quote=""), self.mine("w", note_id="n2", quote=""))
            self.assertEqual((found, id_map), ({"n1": ["their words"], "n2": [], "n3": ["w"]}, {"n1": "n2", "n2": "n3"}))
        with self.subTest("a new note of the page has the id its first note is stored under"):
            rid = self.start_review([self.THEIRS])
            first, id_map = self.save(rid, self.mine())
            found, id_map = self.save(rid, self.mine(), self.mine(note_id="n2"), id_map=id_map)
            self.assertEqual((found, id_map), ({"n1": ["their words"], "n2": [], "n3": []}, {"n1": "n2", "n2": "n3"}))


class MessageKey(unittest.TestCase):
    def test_merge_messages_keeps_one_message_per_author_and_time_the_first_seen(self):
        """Adversarial where: messages are compared as whole dicts, so the same
        author and time with other text is added twice (and a reply and a page
        write that raced each leave a second line at one moment), or the author
        is left out of the key and two authors at one time collapse to one."""
        at = "2026-03-04T10:00:00.000+00:00"
        file_line = {"author": "human", "at": at, "text": "file words"}
        page_line = {"author": "human", "at": at, "text": "page words"}
        other_author = {"author": "compass", "at": at, "text": "file words"}
        reordered = {"text": "file words", "at": at, "author": "human"}
        rows = {
            "other text, same author and time: the first seen stays": ([[file_line], [page_line]], [file_line]),
            "first seen goes by list order, not by which side holds it": ([[page_line], [file_line]], [page_line]),
            "same time, other author: both stay in arrival order": ([[file_line], [other_author]], [file_line, other_author]),
            "the same fields in another key order are one message": ([[file_line], [reordered]], [file_line]),
            "a message in a third list is judged against the first two": ([[file_line], [other_author], [page_line]],
                                                                          [file_line, other_author]),
        }
        for name, (lists, expected) in rows.items():
            with self.subTest(name):
                self.assertEqual(reviewlib.merge_messages(*lists), expected)


class FirstWrite(PageProject):
    def test_a_first_write_creates_the_notes_file_of_its_document(self):
        """Adversarial where: the first write of a page refuses a missing file as
        `--reply` does, creates it without the id, index or file of the document
        it belongs to (index 1 of three is named after the second file), or
        leaves the draft, status or tour fields out."""
        rid = self.start_trio()
        request = self.request(rid)
        path = self.request_path(rid)
        notes = [make_note("n1", messages=[make_message("human", "first thought", 3)])]
        rows = {
            "notes": (lambda: page_function(self, "save_page_notes")(path, 1, copy.deepcopy(notes), {}, {}), notes, ""),
            "draft": (lambda: page_function(self, "save_draft")(path, 1, "n1", "typed"), [], "typed"),
            "tour seen": (lambda: page_function(self, "mark_tour_seen")(path, 1, 2), [], ""),
        }
        for name, (call, expected_notes, expected_draft) in rows.items():
            with self.subTest(name):
                self.assertFalse(self.notes_path(rid, 1).exists())
                body = call()
                self.assertEqual((body["id"], body["index"], body["file"]), (rid, 1, reviewlib.request_files(request)[1]))
                self.assertEqual((body["notes"], body["draft"], body["status"], body["tour"]),
                                 (expected_notes, expected_draft, None, []))
                self.assert_whole_read_back(rid, body, 1)
                self.assertEqual([i for i, _ in reviewlib.notes_files(path)], [1])
                self.notes_path(rid, 1).unlink()

    def test_two_first_writes_at_once_keep_both_notes_and_rename_the_later_one(self):
        """Adversarial where: both pages see no file, the second creates its own
        and replaces the first's, so one note is lost; or both keep the id n1
        and the second overwrites the first note."""
        rid = self.send(str(self.doc))["id"]
        path = self.request_path(rid)
        save = page_function(self, "save_page_notes")
        gate = threading.Barrier(2)
        maps = [{}, {}]

        def tab(position, words):
            note = make_note("n1", messages=[make_message("human", words, 1 + position)])
            gate.wait()
            return save(path, 0, [note], {}, maps[position])

        started = [run_in_thread(lambda p=p, w=w: tab(p, w)) for p, w in enumerate(["tab A words", "tab B words"])]
        for thread, box in started:
            thread.join(JOIN_SECONDS)
            self.assertNotIn("error", box)
        body = self.read_notes(rid)
        self.assertEqual(sorted(n["id"] for n in body["notes"]), ["n1", "n2"])
        self.assertEqual(sorted(n["messages"][0]["text"] for n in body["notes"]), ["tab A words", "tab B words"])
        self.assertEqual(sorted(map(len, maps)), [0, 1])
        self.assertEqual([m for m in maps if m], [{"n1": "n2"}])
        self.assertEqual(self.leftovers(), [])


class Untouched(PageProject):
    def test_a_page_writer_changes_only_its_own_fields_and_loses_no_message(self):
        """Adversarial where: a writer rebuilds the body from what it was given
        and drops the draft, the status, the tour, `tour_seen`, a field a newer
        writer added, a note the page did not list, or a message of Compass."""
        rid = self.start_review([make_note("n1")])
        rows = {
            "save_page_notes": {"notes"},
            "save_draft": {"draft", "draft_note", "drafts"},
            "mark_tour_seen": {"tour_seen", "tour_seen_page"},
            "accept_move": {"notes"},
        }
        for name, changed in rows.items():
            with self.subTest(name):
                before = self.put_rich(rid)
                returned = self.calls(rid)[name]()
                after = self.read_notes(rid)
                self.assert_whole_read_back(rid, returned)
                for key in set(before) | set(after):
                    if key not in changed:
                        self.assertEqual(after.get(key), before.get(key), key)
                self.assertNotEqual({k: after.get(k) for k in changed}, {k: before.get(k) for k in changed})
                for note in before["notes"]:
                    self.assertEqual(find_note(after, note["id"])["messages"], note["messages"])

    def test_a_stale_page_cannot_turn_a_deleted_note_back_across_two_writes(self):
        """Adversarial where: the page that never saw the delete sends the note
        with `deleted` false later and the note comes back to the human's view."""
        rid = self.start_review([make_note("n1")])
        path = self.request_path(rid)
        save = page_function(self, "save_page_notes")
        original = make_note("n1")
        deleting = {**copy.deepcopy(original), "deleted": True}
        stale = {**copy.deepcopy(original), "resolved": True,
                 "messages": original["messages"] + [make_message("human", "late words", 6)]}
        save(path, 0, [deleting], {"n1": copy.deepcopy(original)}, {})
        body = save(path, 0, [stale], {"n1": copy.deepcopy(original)}, {})
        note = find_note(body, "n1")
        self.assertEqual((note["deleted"], note["resolved"], [m["text"] for m in note["messages"]]),
                         (True, True, ["words of n1", "late words"]))
        self.assertEqual(reviewlib.shown_notes(body), [])


class TakingTurns(PageProject):
    def test_each_page_writer_waits_for_the_turn_and_writes_after_it_ends(self):
        """Adversarial where: a page writer ignores `<file>.lock` and writes
        while a `--reply` is mid-write, or never gives the turn back."""
        rid = self.start_review([make_note("n1")])
        lock = self.lock_path(rid)
        for name in ("save_page_notes", "save_draft", "mark_tour_seen", "accept_move"):
            with self.subTest(name):
                self.put_rich(rid)
                before = self.notes_path(rid).read_bytes()
                lock.write_bytes(b"")
                thread, box = run_in_thread(self.calls(rid)[name])
                time.sleep(HELD_SECONDS)
                self.assertTrue(thread.is_alive(), f"{name} did not wait for the turn: {box}")
                self.assertEqual(self.notes_path(rid).read_bytes(), before)
                lock.unlink()
                thread.join(JOIN_SECONDS)
                self.assertNotIn("error", box)
                self.assertNotEqual(self.notes_path(rid).read_bytes(), before)
                self.assertFalse(lock.exists(), "the turn was not given back")
                self.assertEqual(self.leftovers(), [])

    def test_page_writes_and_replies_waiting_for_one_turn_keep_every_message(self):
        """Adversarial where: a page write and a `--reply` that both waited for
        the same turn each start from the file as it was before the turn and the
        second loses the first's message."""
        rid = self.start_review([make_note("n1")])
        path = self.request_path(rid)
        save = page_function(self, "save_page_notes")
        original = make_note("n1")
        lock = self.lock_path(rid)
        lock.write_bytes(b"")
        threads = []
        for k in range(4):
            mine = copy.deepcopy(original)
            mine["messages"].append(make_message("human", f"page {k}", 10 + k))
            threads.append(run_in_thread(lambda mine=mine: save(path, 0, [mine], {"n1": copy.deepcopy(original)}, {})))
        replies = [self.run_compass("--reply", rid, "n1", f"reply {k}") for k in range(4)]
        time.sleep(HELD_SECONDS)
        lock.unlink()
        for thread, box in threads:
            thread.join(JOIN_SECONDS)
            self.assertNotIn("error", box)
        for proc in replies:
            code = proc.wait(timeout=PROCESS_SECONDS)
            self.assertEqual(code, 0, proc.stderr.read())
        texts = sorted(m["text"] for m in find_note(self.read_notes(rid), "n1")["messages"])
        self.assertEqual(texts, sorted(["words of n1"] + [f"page {k}" for k in range(4)] + [f"reply {k}" for k in range(4)]))
        self.assertEqual(self.leftovers(), [])


class TornFile(PageProject):
    def test_a_torn_file_is_read_again_and_the_page_write_merges_into_the_whole_one(self):
        """Adversarial where: a file another writer has not finished is read as
        absent, so the page creates a new one and the writer's whole file then
        replaces it (or the reverse) and a note is lost."""
        rid = self.start_review([make_note("n1")])
        target = self.notes_path(rid)
        target.write_text(TORN_TEXT, encoding="utf-8")
        whole = make_notes_body(rid, 0, SPEC1, [make_note("n1")], draft="from the other writer")

        def finish():
            time.sleep(0.3)
            staged = target.with_name(target.name + ".other.tmp")
            try:
                staged.write_text(json.dumps(whole), encoding="utf-8")
                os.replace(staged, target)
            except OSError:
                pass

        finisher = threading.Thread(target=finish, daemon=True)
        finisher.start()
        body = page_function(self, "save_page_notes")(
            self.request_path(rid), 0, [make_note("n2", messages=[make_message("human", "page words", 4)])], {}, {})
        finisher.join(JOIN_SECONDS)
        self.assertEqual([n["id"] for n in body["notes"]], ["n1", "n2"])
        self.assertEqual(body["draft"], "from the other writer")
        self.assert_whole_read_back(rid, body)

    def test_a_file_that_stays_torn_is_never_overwritten_by_any_page_write(self):
        """Adversarial where: a partial read (cut mid-note, or empty) is taken
        as an empty notes file and the page's write replaces the human's saved
        notes with a file holding only what the page sent."""
        rid = self.start_review([make_note("n1")])
        target = self.notes_path(rid)
        path = self.request_path(rid)
        rows = {
            "save_page_notes, cut mid-note": (TORN_TEXT, lambda: page_function(self, "save_page_notes")(path, 0, [make_note("n1")], {}, {})),
            "save_page_notes, empty file": ("", lambda: page_function(self, "save_page_notes")(path, 0, [make_note("n1")], {}, {})),
            "save_draft": (TORN_TEXT, lambda: page_function(self, "save_draft")(path, 0, "n1", "typed")),
            "mark_tour_seen": (TORN_TEXT, lambda: page_function(self, "mark_tour_seen")(path, 0, 2)),
            "accept_move": (TORN_TEXT, lambda: page_function(self, "accept_move")(path, 0, "n1", "c-idea")),
            "write_send": (TORN_TEXT, lambda: page_function(self, "write_send")(path, 0, ["n1"])),
        }
        for name, (text, call) in rows.items():
            with self.subTest(name):
                target.write_text(text, encoding="utf-8")
                with self.assertRaises(reviewlib.NotesError):
                    call()
                self.assertEqual(target.read_text(encoding="utf-8"), text)
                self.assertEqual(reviewlib.send_files(path), [])
                self.assertEqual(self.leftovers(), [])


class Draft(PageProject):
    def test_an_empty_draft_clears_only_the_draft_of_its_own_note(self):
        """Adversarial where: a page that closed an empty note box wipes the
        draft the human is typing on another note, `draft_note` stays after the
        draft is cleared, or an empty draft is refused when no note owns it."""
        rid = self.start_review([make_note("n1"), make_note("n2")])
        rows = {
            "another note's empty draft leaves it": ("typed on n2", "n2", "n1", "", ("typed on n2", "n2")),
            "its own note's empty draft clears it": ("typed on n2", "n2", "n2", "", ("", None)),
            "a draft no note owns is cleared": ("old draft", None, "n1", "", ("", None)),
            "a text replaces another note's draft": ("typed on n2", "n2", "n1", "new text", ("new text", "n1")),
            "white space is a draft, not an empty one": ("typed on n2", "n2", "n1", "  ", ("  ", "n1")),
        }
        for name, (draft, owner, note, text, (want_draft, want_owner)) in rows.items():
            with self.subTest(name):
                body = make_notes_body(rid, 0, SPEC1, [make_note("n1"), make_note("n2")], draft=draft)
                if owner is not None:
                    body["draft_note"] = owner
                self.notes_path(rid).write_text(json.dumps(body), encoding="utf-8")
                returned = page_function(self, "save_draft")(self.request_path(rid), 0, note, text)
                after = self.read_notes(rid)
                self.assertEqual((after["draft"], after.get("draft_note")), (want_draft, want_owner))
                self.assertEqual(after["notes"], body["notes"])
                self.assertEqual(self.leftovers(), [])
                if want_draft != draft:
                    self.assertEqual(returned["draft"], want_draft)


class TourSeen(PageProject):
    def test_the_tour_round_seen_never_goes_down(self):
        """Adversarial where: an older tab that saw round 2 writes after one
        that saw round 4 and the tour plays again; the larger number is not kept
        at equal rounds; or a stored value that is not an integer is trusted."""
        rid = self.start_review([make_note("n1")])
        rows = {
            "no number yet": (None, 3, 3),
            "a lower round": (4, 2, 4),
            "the same round": (4, 4, 4),
            "a higher round": (4, 5, 5),
            "a stored text is not a number": ("7", 1, 1),
            "a stored fraction is not a number": (2.5, 1, 1),
        }
        for name, (stored, round_seen, expected) in rows.items():
            with self.subTest(name):
                body = make_notes_body(rid, 0, SPEC1, [make_note("n1")])
                if stored is not None:
                    body["tour_seen"] = stored
                self.notes_path(rid).write_text(json.dumps(body), encoding="utf-8")
                returned = page_function(self, "mark_tour_seen")(self.request_path(rid), 0, round_seen)
                self.assertEqual(self.read_notes(rid)["tour_seen"], expected)
                self.assertEqual(returned["tour_seen"], expected)


class AcceptedMove(PageProject):
    def test_an_accepted_move_sets_the_anchors_card_id_and_drops_the_matching_proposal(self):
        """Adversarial where: the move rewrites the whole anchor (the card title
        or quote goes), keeps the proposal so the page asks again, drops a
        proposal for a different card, or touches another note."""
        rid = self.start_review([make_note("n1")])
        proposal = {"card_id": "c-idea", "at": "2026-01-03T10:00:00+00:00"}
        rows = {
            "a proposal for the accepted card is dropped": (proposal, None),
            "a proposal for another card stays": ({"card_id": "c-sources", "at": "2026-01-04T10:00:00+00:00"},
                                                  {"card_id": "c-sources", "at": "2026-01-04T10:00:00+00:00"}),
            "a note with no proposal is moved": (None, None),
        }
        for name, (held, kept) in rows.items():
            with self.subTest(name):
                first = make_note("n1", card="Findings", quote="400 files in 12 seconds")
                if held is not None:
                    first["proposal"] = dict(held)
                second = make_note("n2")
                second["proposal"] = dict(proposal)
                self.write_notes(rid, [first, second])
                returned = page_function(self, "accept_move")(self.request_path(rid), 0, "n1", "c-idea")
                body = self.read_notes(rid)
                moved = find_note(body, "n1")
                self.assertEqual(moved["anchor"], {"card_id": "c-idea", "card": "Findings", "quote": "400 files in 12 seconds"})
                self.assertEqual(moved.get("proposal"), kept)
                self.assertEqual(moved["messages"], first["messages"])
                self.assertEqual(find_note(body, "n2"), second)
                self.assertEqual(returned, body)


class Send(PageProject):
    def test_sends_at_once_get_distinct_numbers_one_past_the_highest_and_never_replace_one(self):
        """Adversarial where: two tabs that sent together pick the same number
        and one send overwrites the other, or an existing send is replaced."""
        rid = self.start_review([make_note("n1")])
        path = self.request_path(rid)
        self.write_send(rid, 1)
        self.write_send(rid, 2)
        old = {n: self.send_path(rid, n).read_bytes() for n in (1, 2)}
        write = page_function(self, "write_send")
        gate = threading.Barrier(6)

        def tab():
            gate.wait()
            return write(path, 0, ["n1"])

        started = [run_in_thread(tab) for _ in range(6)]
        for thread, box in started:
            thread.join(JOIN_SECONDS)
            self.assertNotIn("error", box)
        numbers = sorted(box["result"]["n"] for _, box in started)
        self.assertEqual(numbers, [3, 4, 5, 6, 7, 8])
        for n in numbers:
            body = json.loads(self.send_path(rid, n).read_text(encoding="utf-8"))
            self.assertEqual((body["id"], body["n"], body["index"], body["file"]), (rid, n, 0, SPEC1))
        self.assertEqual({n: self.send_path(rid, n).read_bytes() for n in (1, 2)}, old)
        self.assertEqual(self.leftovers(), [])

    def test_a_send_naming_a_note_the_saved_file_lacks_is_refused_and_writes_nothing(self):
        """Adversarial where: a send goes out for a note whose save never
        reached the file, so the agent waits on a note it cannot read; one saved
        note among the named hides the unsaved one; or a send with no note
        named is refused."""
        rid = self.start_review([make_note("n1")])
        path = self.request_path(rid)
        write = page_function(self, "write_send")
        for name, named in {"one unsaved note": ["n7"], "a saved and an unsaved note": ["n1", "n7"]}.items():
            with self.subTest(name):
                with self.assertRaises(reviewlib.NotesError):
                    write(path, 0, named)
                self.assertEqual(reviewlib.send_files(path), [])
        with self.subTest("no notes file at all"):
            self.notes_path(rid).unlink()
            with self.assertRaises(reviewlib.NotesError):
                write(path, 0, ["n1"])
            self.assertEqual(reviewlib.send_files(path), [])
        with self.subTest("no note named"):
            self.write_notes(rid, [make_note("n1")])
            self.assertEqual(write(path, 0, [])["n"], 1)

    def test_a_send_file_names_the_review_the_document_and_the_time(self):
        """Adversarial where: the send names the first document when the page
        was the second, drops `at`, keeps a time that is not a time, or carries
        a field the waiter does not read."""
        rid = self.start_trio()
        self.write_notes(rid, [make_note("n1")], index=1, file=SPEC1)
        path = self.request_path(rid)
        write = page_function(self, "write_send")
        sent = "2026-03-04T10:00:00+00:00"
        for name, at in {"a time given": sent, "a time that is not a time": "not a time", "no time": None}.items():
            with self.subTest(name):
                body = write(path, 1, ["n1"], at)
                on_disk = json.loads(self.send_path(rid, body["n"]).read_text(encoding="utf-8"))
                self.assertEqual(body, on_disk)
                self.assertEqual(sorted(body), ["at", "file", "id", "index", "n"])
                self.assertEqual((body["id"], body["index"], body["file"]), (rid, 1, SPEC1))
                if at == sent:
                    self.assertEqual(body["at"], sent)
                else:
                    self.assertIsInstance(datetime.fromisoformat(body["at"]), datetime)
                    self.assertNotEqual(body["at"], at)

    def test_each_send_ends_the_wait_with_its_own_sent_line(self):
        """Adversarial where: a send written here is not whole when the waiter
        looks, is numbered so the waiter skips it, or carries an index the
        waiter reads as another document, so `compass review --wait` hands on
        nothing."""
        rid = self.start_review([make_note("n1")])
        path = self.request_path(rid)
        write = page_function(self, "write_send")
        for n in (1, 2):
            with self.subTest(f"send {n}"):
                write(path, 0, ["n1"], f"2026-03-04T10:0{n}:00+00:00")
                code, out, err = self.wait_for(rid, READY_SECONDS)
                self.assertEqual(code, 0, (out, err))
                self.assertEqual(self.lines_starting(out, "sent "), [f"sent {rid} {n}: {SPEC1}: 1 open notes"])
        code, out, _ = self.wait_for(rid, IDLE_SECONDS)
        self.assertEqual((code, self.lines_starting(out, "sent ")), (1, []))


if __name__ == "__main__":
    unittest.main()
