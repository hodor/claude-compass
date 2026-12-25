"""A page's own ids for its notes, across services and beside other pages.

Two pages of one document number their notes alike, so the service stores a page's
note under another id. `page_ids` in the notes file keeps, for each page load the
service named (`view`), the page's id and the file's id of each such note. These
tests hold a page open while the service that answers it is replaced, and read what
the file and the page's event stream then say.
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.page_in_bar import PAGE_IN_BAR  # noqa: E402
from tests.test_review_notes import make_message, make_note  # noqa: E402
from tests.test_review_serve import PAGE_INDEX, EventStream, ServeProject, http_request  # noqa: E402

THEIRS, MINE = "their words", "my words"


def write_words(text, day, note_id="n1", **fields):
    note = make_note(note_id, quote=text, messages=[make_message("human", text, day)], **fields)
    note["anchor"]["card_id"] = f"c-{text}"
    return note


class OpenPage:
    """What one open page posts and hears, as the script the service serves does
    it: its name goes with every message, a message about notes says which ids the
    page was loaded with, a save which fields of each note the person changed since a
    copy that may be stored, and a note it names in a message goes along. A page of
    an `older` version sends none of them."""

    def __init__(self, test, older=False):
        self.test, self.older, self.rev = test, older, 0
        state = {} if older else test.page_state(test.get_page(test.service)[2])
        self.view = state.get("view")
        self.loaded = [note["id"] for note in state.get("saved", {}).get("notes", [])]
        self.last = []
        self.copies = {note["id"]: [note] for note in state.get("saved", {}).get("notes", [])}

    def changed(self, notes):
        return {note["id"]: [k for k in note if any(held.get(k) != note[k] for held in self.copies[note["id"]])]
                for note in notes if note["id"] in self.copies}

    def post(self, message, names=()):
        if not self.older:
            message = {**message, "view": self.view, "loaded": self.loaded}
            if names:
                message["of"] = [copy.deepcopy(n) for n in self.last if n["id"] in names]
        return self.test.post(self.test.service, message)[0]

    def save(self, *notes, reaches=True):
        self.rev += 1
        self.last = copy.deepcopy(list(notes))
        message = {"type": "notes", "rev": self.rev, "notes": list(notes)}
        if not self.older:
            message["changed"] = self.changed(notes)
        if reaches:
            self.test.assertEqual(self.post(message), 200)
            self.copies.update({note["id"]: [note] for note in self.last})
        for note in self.last:
            if note["id"] in self.copies and not reaches:
                self.copies[note["id"]].append(note)

    def draft(self, note_id, text):
        return self.post({"type": "draft", "note": note_id, "text": text, "rev": 1}, [note_id])

    def move(self, note_id, card):
        return self.post({"type": "move-accepted", "note": note_id, "card_id": card}, [note_id])

    def send(self, *ids):
        return self.post({"type": "send", "n": 1, "at": "2026-01-09T10:00:00+00:00", "notes": list(ids)}, ids)

    def listen(self):
        tail = "/events" if self.older else f"/events?view={self.view}"
        stream = EventStream(self.test.service.port, self.test.path(tail=tail))
        self.test.addCleanup(stream.close)
        return stream

    def hear(self, stream, text):
        """The notes of the first `replies` that hold `text`, by the page's ids."""
        found = stream.wait_for(lambda m: m.get("type") == "replies" and text in json.dumps(m), 10)
        self.test.assertIsNotNone(found, f"{text!r} was not told")
        return {note["id"]: [m["text"] for m in note["messages"]] for note in found[1]["notes"]}


class PageIds(ServeProject):
    def setUp(self):
        super().setUp()
        self.service = self.serve(own=True)

    def restart(self):
        self.service.stop()
        self.service = self.serve(own=True)

    def words(self):
        return {note["id"]: [m["text"] for m in note["messages"]] for note in self.notes_body()["notes"]}

    def cards(self):
        return {note["id"]: note["anchor"]["card_id"] for note in self.notes_body()["notes"]}

    def open_beside(self, older=False, saved=True):
        """A page whose `n1` meets another page's `n1` in the file; its save is
        stored, or with `saved` False did not reach the service."""
        self.write_notes(self.rid, [], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        page = OpenPage(self, older)
        self.write_notes(self.rid, [write_words(THEIRS, 1)], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        page.save(write_words(MINE, 2), reaches=saved)
        return page

    def for_each_version(self, run):
        for older in (False, True):
            with self.subTest("an older page" if older else "a page of this version"):
                run(older)

    def test_an_event_and_a_save_after_a_restart_keep_the_words_of_two_notes_apart(self):
        """Adversarial where: the new service tells the page the other page's
        note under the id of its own, and the page's next save joins them."""
        def run(older):
            page = self.open_beside(older)
            self.restart()
            stream = page.listen()
            reviewlib.reply(self.request_path(self.rid), "n1", "answer to theirs")
            reviewlib.reply(self.request_path(self.rid), "n2", "answer to mine")
            told = page.hear(stream, "answer to mine")
            self.assertEqual(told, {"n1": [MINE, "answer to mine"]})
            mine = write_words(MINE, 2)
            mine["messages"].append(make_message("human", "more", 3))
            page.save(mine)
            self.assertEqual(self.words()["n1"], [THEIRS, "answer to theirs"])
            self.assertEqual(sorted(self.words()["n2"]), sorted([MINE, "answer to mine", "more"]))
            self.assertEqual(set(self.words()), {"n1", "n2"})

        self.for_each_version(run)

    def test_a_draft_after_a_restart_is_kept_on_the_pages_own_note(self):
        def run(older):
            page = self.open_beside(older)
            self.restart()
            self.assertEqual(page.draft("n1", "half typed"), 200)
            self.assertEqual(self.notes_body()["drafts"], {"n2": "half typed"})
            self.assertEqual(self.notes_body()["draft_note"], "n2")

        self.for_each_version(run)

    def test_a_draft_of_one_note_is_not_older_than_that_of_another(self):
        """Adversarial where: the page counts the drafts of all its notes, so one that
        is made again after another note was typed in is refused as an old one."""
        page = self.open_beside()
        def draft(note, text, rev):
            return page.post({"type": "draft", "note": note, "text": text, "rev": rev}, [note])
        page.save(write_words(MINE, 2), write_words("third", 3, note_id="n5"))
        self.assertEqual([draft("n5", "later", 7), draft("n1", "first", 6), draft("n1", "older", 5)], [200, 200, 409])
        self.assertEqual(self.notes_body()["drafts"], {"n5": "later", "n2": "first"})

    def test_an_emptied_draft_clears_no_text_of_another_page(self):
        """Adversarial where: a tab says what it had typed, or its empty draft is made again
        late, and the newer text half typed in the same note in another tab is gone."""
        self.write_notes(self.rid, [write_words(THEIRS, 1)], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        one, two = OpenPage(self), OpenPage(self)
        def empty(page, *texts):
            self.assertEqual(page.post({"type": "draft", "note": "n1", "text": "", "clears": list(texts)}, ["n1"]), 200)
            body = self.notes_body()
            return body["drafts"], body["draft"], body.get("draft_note"), body.get("drafts_by")
        cleared, kept = ({}, "", None, None), ({"n1": "two"}, "two", "n1", {"n1": two.view})
        one.draft("n1", "one")
        self.assertEqual(empty(one), cleared, "its own text, whichever of its texts was stored")
        one.draft("n1", "one")
        two.draft("n1", "two")
        self.restart()
        self.assertEqual(empty(one, "one"), kept)
        self.assertEqual(empty(one, "one", "two"), cleared, "the text it was loaded with")
        two.draft("n1", "two")
        self.assertEqual(one.draft("n1", ""), 200)
        self.assertEqual(self.notes_body()["drafts"], {}, "a page that lists no texts clears any")
        two.draft("n1", "two")
        older = OpenPage(self, older=True)
        older.draft("n1", "older")
        self.assertNotIn("drafts_by", self.notes_body())
        self.assertEqual(empty(two, "two")[0], {"n1": "older"})

    def test_a_move_accepted_after_a_restart_moves_the_pages_own_note(self):
        def run(older):
            page = self.open_beside(older)
            self.restart()
            self.assertEqual(page.move("n1", "c-new"), 200)
            self.assertEqual(self.cards(), {"n1": f"c-{THEIRS}", "n2": "c-new"})

        self.for_each_version(run)

    def test_a_send_after_a_restart_names_the_pages_own_note(self):
        """Adversarial where: the send is taken for another page's note while
        the page's own is not in the file."""
        def run(older):
            page = self.open_beside(older)
            self.restart()
            self.assertEqual(page.send("n1"), 200)

        self.for_each_version(run)
        page = self.open_beside(saved=False)
        self.restart()
        self.assertEqual(page.send("n1"), 409, "the note of this send is in no file")

    def test_a_draft_and_a_move_that_come_before_the_first_save_reach_the_pages_own_note(self):
        """Adversarial where: the save of a note failed as the service went away,
        and what the page sends next lands on another page's note."""
        for restarted in (False, True):
            for kind in ("draft", "move"):
                with self.subTest(kind, restarted=restarted):
                    page = self.open_beside(saved=False)
                    if restarted:
                        self.restart()
                    status = page.draft("n1", "half typed") if kind == "draft" else page.move("n1", "c-new")
                    self.assertEqual(status, 200)
                    self.assertEqual(self.words(), {"n1": [THEIRS], "n2": [MINE]})
                    self.assertEqual(self.cards()["n1"], f"c-{THEIRS}")
                    if kind == "draft":
                        self.assertEqual(self.notes_body()["drafts"], {"n2": "half typed"})
                    else:
                        self.assertEqual(self.cards()["n2"], "c-new")
                    page.save(write_words(MINE, 2))
                    self.assertEqual(self.words(), {"n1": [THEIRS], "n2": [MINE]})

    def test_a_draft_on_a_note_the_page_was_served_goes_to_that_note(self):
        """Adversarial where: a note the page loaded is taken for a new one."""
        self.write_notes(self.rid, [write_words(THEIRS, 1)], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        page = OpenPage(self)
        for restarted in (False, True):
            if restarted:
                self.restart()
            self.assertEqual(page.draft("n1", f"typed {restarted}"), 200)
            self.assertEqual(self.notes_body()["drafts"], {"n1": f"typed {restarted}"})
        self.assertEqual(self.words(), {"n1": [THEIRS]})

    def test_a_mark_with_no_words_keeps_its_id_when_it_moves(self):
        """Adversarial where: only the words or the place of a mark tell which
        note it is, so a mark that was moved before anything was said in it is
        stored once more and its draft stays on the old one."""
        def draw_mark(card, *messages):
            return {**make_note("n1", quote="", messages=list(messages)), "anchor": {"card_id": card, "quote": ""}}

        said = make_message("human", MINE, 2)
        for restarted in (False, True):
            for first in ("save", "draft"):
                with self.subTest(first, restarted=restarted):
                    page = self.open_beside(saved=False)
                    page.save(draw_mark("c-a"), reaches=first == "save")
                    if first == "draft":
                        self.assertEqual(page.draft("n1", "half typed"), 200)
                    if restarted:
                        self.restart()
                    page.save(draw_mark("c-b", said))
                    self.assertEqual(self.words(), {"n1": [THEIRS], "n2": [MINE]})
                    self.assertEqual(self.cards()["n2"], "c-b")

    def test_a_draft_goes_to_a_stored_mark_another_writer_moved(self):
        self.write_notes(self.rid, [], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        page = OpenPage(self)
        page.save(make_note("n1", messages=[]))
        reviewlib.accept_move(self.request_path(self.rid), PAGE_INDEX, "n1", "c-moved")
        self.assertEqual(page.draft("n1", "half typed"), 200)
        self.assertEqual((self.cards(), self.notes_body()["drafts"]), ({"n1": "c-moved"}, {"n1": "half typed"}))

    def test_the_service_remembers_a_bounded_number_of_loads_and_none_of_a_review_that_ended(self):
        pages = [OpenPage(self) for _ in range(reviewserve.VIEWS_HELD + 3)]
        held = self.service.views[(self.rid, PAGE_INDEX)]
        self.assertEqual(list(held), [page.view for page in pages[3:]])
        self.assertEqual(self.service.pages[(self.rid, PAGE_INDEX)].view, "")
        self.service.forget_pages(lambda review_id: review_id == self.rid)
        self.assertEqual((self.service.pages, self.service.views), ({}, {}))
        pages[-1].save(write_words(MINE, 2))
        self.assertEqual(self.service.read_live_state(self.rid)["pages"], 1)

    def test_two_tabs_of_one_document_keep_their_notes_and_their_saves_apart(self):
        """Adversarial where: both tabs share one map or one count of saves, so
        the first tab's note is written over the second's or its save is refused."""
        first, second = OpenPage(self), OpenPage(self)
        one, two = write_words("first tab", 1), write_words("second tab", 2)
        for _ in range(3):
            first.save(one)
        second.save(two)
        for restarted in (False, True):
            if restarted:
                self.restart()
            for page, note, told in ((first, one, "first tab"), (second, two, "second tab")):
                note["messages"].append(make_message("human", f"{told} again", 4 + restarted))
                note["resolved"] = True
                page.save(note)
        stored = {note["id"]: note for note in self.notes_body()["notes"]}
        self.assertEqual({key: {m["text"] for m in note["messages"]} for key, note in stored.items()},
                         {"n1": {"first tab", "first tab again"}, "n2": {"second tab", "second tab again"}})
        self.assertTrue(stored["n1"]["resolved"] and stored["n2"]["resolved"])
        streams = {page: page.listen() for page in (first, second)}
        reviewlib.reply(self.request_path(self.rid), "n2", "an answer")
        self.assertEqual(second.hear(streams[second], "an answer")["n1"][-1], "an answer")
        self.assertEqual(first.hear(streams[first], "an answer")["n1"][0], "first tab")

    def test_an_older_tab_and_a_new_one_keep_their_saves_and_their_notes_apart(self):
        """Adversarial where: the older tab's count of saves is taken for the new
        tab's, whose save is refused and whose send passes on the older tab's note."""
        self.write_notes(self.rid, [], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        older = OpenPage(self, older=True)
        older.rev = 20
        self.restart()
        new = OpenPage(self)
        older.save(write_words(THEIRS, 1))
        new.save(write_words(MINE, 2), reaches=False)
        self.assertEqual(new.send("n1"), 409)
        self.assertEqual(new.draft("n1", "half typed"), 200)
        new.save(write_words(MINE, 2))
        self.assertEqual(new.send("n1"), 200)
        older.save(write_words(THEIRS, 1))
        self.assertEqual(self.words(), {"n1": [THEIRS], "n2": [MINE]})
        self.assertEqual(self.notes_body()["drafts"], {"n2": "half typed"})

    def test_two_older_tabs_do_not_take_each_others_renamed_note(self):
        """Adversarial where: neither tab gives a name, so both read one map, and
        the id of the first tab's renamed note is used for the second tab's."""
        self.write_notes(self.rid, [write_words(THEIRS, 1), write_words(MINE, 2, note_id="n2")],
                         index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        first, second = OpenPage(self, older=True), OpenPage(self, older=True)
        for turn in range(2):
            first.save(write_words(MINE, 2))
            second.save(write_words(THEIRS, 1))
            self.assertEqual(self.words(), {"n1": [THEIRS], "n2": [MINE]}, f"turn {turn}")

    def test_a_send_is_refused_until_every_message_of_its_notes_is_in_the_file(self):
        """Adversarial where: the mark was stored before its words, the save of the
        words failed, and the send is taken with the words in no file."""
        page = self.open_beside(saved=False)
        page.save(make_note("n1", messages=[]))
        page.save(write_words(MINE, 2), reaches=False)
        self.assertEqual(page.send("n1"), 409)
        page.save(write_words(MINE, 2))
        self.assertEqual(page.send("n1"), 200)
        body = self.notes_body()
        note = next(n for n in body["notes"] if n["id"] == "n2")
        note["removed"] = [{"author": m["author"], "at": m["at"]} for m in note["messages"]]
        note["messages"] = []
        reviewlib.notes_path(self.request_path(self.rid), PAGE_INDEX).write_text(json.dumps(body), encoding="utf-8")
        self.assertEqual(page.send("n1"), 200, "a message deleted since is not missing")

    def test_a_send_of_a_mark_with_no_words_that_no_save_stored_is_refused(self):
        page = self.open_beside(saved=False)
        page.save(make_note("n1", messages=[]), reaches=False)
        self.assertEqual(page.send("n1"), 409)

    def test_marks_that_cover_no_text_on_one_card_stay_two_notes(self):
        """Adversarial where: two tabs each draw a mark over a picture of one card,
        and card and quote are all that is compared, so the two become one."""
        first, second = OpenPage(self), OpenPage(self)
        def mark(page, x, *messages):
            note = {**make_note("n1", quote="", messages=list(messages)),
                    "anchor": {"card_id": "c-a", "quote": "", "share": {"x": x, "y": 0.1, "w": 0.2, "h": 0.2}}}
            page.save(note)
        mark(first, 0.1)
        mark(second, 0.6)
        mark(first, 0.1, make_message("human", "first", 1))
        mark(second, 0.6, make_message("human", "second", 2))
        self.assertEqual(self.words(), {"n1": ["first"], "n2": ["second"]})
        self.assertEqual([n["anchor"]["share"]["x"] for n in self.notes_body()["notes"]], [0.1, 0.6])

    def test_a_mark_moved_before_it_has_words_is_one_note_with_its_draft(self):
        """Adversarial where: the mark keeps the id the page gave it, so nothing
        says it was stored, and its new place reads as another note."""
        self.write_notes(self.rid, [], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        page = OpenPage(self)
        page.save(make_note("n1", quote="here", messages=[]))
        page.draft("n1", "half typed")
        for restarted in (False, True):
            if restarted:
                self.restart()
            page.save(make_note("n1", quote=f"there {restarted}", messages=[]))
            self.assertEqual([n["id"] for n in self.notes_body()["notes"]], ["n1"])
        self.assertEqual(page.draft("n1", ""), 200)
        self.assertEqual(self.notes_body().get("drafts"), {})

    def test_a_page_with_a_mark_without_words_is_kept_in_the_file_past_the_newest_ones(self):
        """Adversarial where: every page is kept, or one whose marks were deleted or have
        words, which tell whose they are."""
        self.write_notes(self.rid, [], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        bare, deleted, said = OpenPage(self), OpenPage(self), OpenPage(self)
        bare.save(make_note("n1", quote="a", messages=[]))
        deleted.save(make_note("n1", quote="b", messages=[], deleted=True))
        said.save(write_words(MINE, 2))
        with mock.patch.object(reviewlib, "PAGES_KEPT", 1):
            last = OpenPage(self)
            last.save(write_words(MINE, 2, note_id="n3"), write_words("more", 4, note_id="n9"))
        self.assertEqual(list(self.notes_body()["page_ids"]), [bare.view, last.view])

    def test_a_page_loaded_again_knows_the_notes_by_the_files_ids(self):
        """Adversarial where: the ids of the load before are used for the new
        one, whose `n1` is the other page's note."""
        self.open_beside()
        again = OpenPage(self)
        theirs = write_words(THEIRS, 1)
        theirs["messages"].append(make_message("human", "one more", 3))
        again.save(theirs, write_words(MINE, 2, note_id="n2"))
        self.assertEqual(self.words(), {"n1": [THEIRS, "one more"], "n2": [MINE]})

    def test_a_move_proposed_for_another_pages_note_is_not_told_as_the_pages_own(self):
        page = self.open_beside()
        self.restart()
        stream = page.listen()
        reviewlib.propose_move(self.request_path(self.rid), "n1", "c-other")
        reviewlib.propose_move(self.request_path(self.rid), "n2", "c-own")
        found = stream.wait_for(lambda m: m.get("type") == "move-proposal", 10)
        self.assertEqual(found and found[1], {"type": "move-proposal", "note": "n1", "card_id": "c-own"})

    def test_the_file_names_the_notes_a_page_made_and_a_bounded_number_of_pages(self):
        """Adversarial where: each load of the page adds to the file, or a field
        another program damaged stops every save."""
        page = OpenPage(self)
        page.save(write_words(MINE, 2))
        self.assertEqual(self.notes_body()["page_ids"], {page.view: {"n1": "n1"}})
        again = OpenPage(self)
        again.save(write_words(MINE, 2))
        self.assertEqual(self.notes_body()["page_ids"], {page.view: {"n1": "n1"}}, "it was loaded with n1")
        self.write_notes(self.rid, [], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        other = OpenPage(self)
        page.save(write_words(MINE, 2))
        other.save(write_words(THEIRS, 1))
        self.assertEqual(self.notes_body()["page_ids"], {page.view: {"n1": "n1"}, other.view: {"n1": "n2"}})
        path = reviewlib.notes_path(self.request_path(self.rid), PAGE_INDEX)
        body = self.notes_body()
        body["page_ids"] = {f"page{n:08d}": {"n1": "n9"} for n in range(500)}
        path.write_text(json.dumps(body), encoding="utf-8")
        last = OpenPage(self)
        last.loaded = []
        last.save(write_words("third", 3))
        held = self.notes_body()["page_ids"]
        self.assertEqual((len(held), list(held)[-1], held[last.view]), (reviewlib.PAGES_KEPT, last.view, {"n1": "n3"}))
        for damaged in ("x", [1], {last.view: "x"}, {last.view: {"n1": 5}}):
            body["page_ids"] = damaged
            path.write_text(json.dumps(body), encoding="utf-8")
            last.save(write_words("third", 3))
            self.assertEqual(self.notes_body()["page_ids"][last.view], {"n1": "n3"})

    def test_a_message_with_a_name_or_notes_of_the_wrong_shape_is_taken_as_an_older_pages(self):
        self.write_notes(self.rid, [write_words(THEIRS, 1)], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        for view, of in ((5, "x"), ("no", [1, {"id": 3}]), ("a b c d e f", None), (None, {"id": "n1"}),
                         (["0123456789abcdef"], None), ({}, None)):
            with self.subTest(view=view, of=of):
                status = self.post(self.service, {"type": "draft", "note": "n1", "text": "t", "view": view, "of": of})[0]
                self.assertEqual((status, self.notes_body()["drafts"]), (200, {"n1": "t"}))

    def test_a_named_page_that_does_not_say_what_it_was_loaded_with_keeps_its_notes(self):
        """Adversarial where: no list, or one of the wrong shape, reads as a page
        loaded with nothing, so each mark it was served is stored once more."""
        mark = make_note("n1", messages=[])
        self.write_notes(self.rid, [mark], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        for loaded in ({}, {"loaded": "n1"}, {"loaded": {"n1": True}}):
            with self.subTest(loaded):
                message = {"type": "notes", "notes": [mark], "view": "0123456789abcdef", **loaded}
                self.assertEqual(self.post(self.service, message)[0], 200)
                self.assertEqual([n["id"] for n in self.notes_body()["notes"]], ["n1"])


class ChangedOnThePage(ServeProject):
    """Which fields of a note a save takes from the page."""

    def merge(self, held, note, **message):
        """The note of the file after a page, unknown to the service, saves `note`."""
        self.write_notes(self.rid, [held], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        status, _, told = self.post(self.serve(), {"type": "notes", "notes": [note], "view": "0123456789abcdef",
                                                   "loaded": ["n1"], **message})
        self.assertEqual(status, 200, told)
        return self.notes_body()["notes"][0]

    def test_a_field_the_page_does_not_name_stays_as_the_file_holds_it(self):
        ours = make_note("n1", messages=[make_message("human", "ours", 1)])
        theirs = {**ours, "resolved": True, "anchor": {**ours["anchor"], "card_id": "c-moved"}, "deleted": False}
        for changed, resolved, card in (([], True, "c-moved"), (["resolved"], False, "c-moved"),
                                        (["anchor"], True, ours["anchor"]["card_id"])):
            with self.subTest(changed):
                note = self.merge(theirs, ours, changed={"n1": changed})
                self.assertEqual((note["resolved"], note["anchor"]["card_id"]), (resolved, card))
        for damaged in ({}, {"changed": None}, {"changed": ["n1"]}, {"changed": {"n1": "anchor"}}, {"changed": {}}):
            with self.subTest(damaged):
                self.assertIs(self.merge(theirs, ours, **damaged)["resolved"], False, "a page that names nothing gives every field")

    def test_what_a_page_works_out_for_a_place_moves_no_note_and_is_kept_where_the_place_is_the_same(self):
        """Adversarial where: a window of another size gives the mark another spot, which
        reads as a move of the note back to where this page still shows it."""
        ours = make_note("n1")
        spotted = {**ours, "anchor": {**ours["anchor"], "slide_id": "s1", "spot": {"x": 0.5, "y": 0.5}}}
        moved = {**ours, "anchor": {**ours["anchor"], "card_id": "c-moved"}}
        self.assertEqual(self.merge(ours, spotted, changed={"n1": []})["anchor"], spotted["anchor"])
        self.assertEqual(self.merge(moved, spotted, changed={"n1": []})["anchor"], moved["anchor"])


class HeldFiles(ServeProject):
    """What a person is told while a file of the review cannot be read or written."""

    def setUp(self):
        super().setUp()
        self.service = self.serve(own=True)

    def verdict(self):
        return http_request(self.service.port, "POST", f"/r/{self.rid}/{self.token()}/verdict",
                            body={"document": 0, "verdict": "changes", "note": "rework"})

    def test_a_request_file_that_stays_unreadable_is_named_and_only_a_missing_one_is_no_review(self):
        path = self.request_path(self.rid)
        whole = path.read_bytes()
        path.write_bytes(b"{torn")
        for name, (status, _, told) in (("a decision", self.verdict()), ("a page", self.get_page(self.service))):
            with self.subTest(name):
                self.assertEqual(status, 409, told)
                self.assertIn(f"({path.name})", str(told))
        away = path.replace(path.with_name("away.json"))
        self.assertEqual((self.verdict()[0], self.get_page(self.service)[0]), (404, 404))
        away.replace(path)
        path.write_bytes(whole)
        self.assertEqual(self.verdict()[0], 200)

    def test_a_page_whose_notes_cannot_be_read_says_so_and_loads_again_by_itself(self):
        """Adversarial where: the page is drawn with no notes, and nothing loads it again."""
        path = reviewlib.notes_path(self.request_path(self.rid), PAGE_INDEX)
        path.write_text("{torn", encoding="utf-8")
        status, _, text = self.get_page(self.service)
        self.assertEqual(status, 503)
        self.assertIn("Your notes cannot be read at this moment.", text)
        self.assertIn('http-equiv="refresh"', text)
        self.assertNotIn("compass-notes-state", text)
        self.write_notes(self.rid, [make_note("n1")], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        self.assertEqual([n["id"] for n in self.page_state(self.get_page(self.service)[2])["saved"]["notes"]], ["n1"])

    def test_a_file_that_cannot_be_written_is_told_by_its_name_alone(self):
        for error, told in ((PermissionError(13, "Permission denied", "/home/x/a.save", 5, "/home/x/SPEC-001.md"), "SPEC-001.md"),
                            (FileNotFoundError(2, "No such file", "/home/x/SPEC-001.md"), "No such file: SPEC-001.md"),
                            (OSError("its old text is kept in b.md"), "its old text is kept in b.md")):
            with self.subTest(told):
                self.assertTrue(reviewserve.tell_fault(error).endswith(told), reviewserve.tell_fault(error))
                self.assertNotIn("/", reviewserve.tell_fault(error))
        record = f"/r/{self.rid}/{self.token()}/record"
        held = json.loads(http_request(self.service.port, "GET", record + "?document=0")[2])
        refused = PermissionError(13, "Permission denied", "/home/x/SPEC-001.md")
        with mock.patch.object(reviewserve, "write_whole", side_effect=refused):
            status, _, body = http_request(self.service.port, "POST", record,
                                           body={"document": 0, "text": "new", "base": held["hash"]})
        self.assertEqual((status, json.loads(body)["error"]),
                         (503, "the record could not be written (Permission denied: SPEC-001.md)"))


HARNESS = PAGE_IN_BAR + r"""
const posted = [];
const page = pageInBar({ host: process.env.HOST_SCRIPT, relay: process.env.RELAY_SCRIPT,
  state: { view: process.env.VIEW, page: "b".repeat(64), saved: { notes: [{ id: "n5" }], drafts: { n5: "held" } } },
  fetch: (url, init) => {
    const message = JSON.parse(init.body);
    posted.push(message);
    const status = message.fails ? 503 : 200;
    return Promise.resolve({ status, ok: status === 200, json: () => Promise.resolve({ type: "saved", rev: "rev" in message ? message.rev : null }) });
  } });
(async () => {
  await settle();
  for (const m of JSON.parse(process.env.MESSAGES)) {
    page.layer.post(m);
    if (process.env.TURNS) await settle();
  }
  await settle();
  const events = page.sources.map((s) => s.url);
  page.sources[0].onmessage({ data: JSON.stringify({ type: "page-changed" }) });
  await settle();
  console.log(JSON.stringify({ posted, reloads: page.toBar.filter((m) => m.type === "compass-reload").length, events }));
})();
"""


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's script")
class PageNamesItself(unittest.TestCase):
    def run_page(self, view, messages, turns=False):
        """Posts `messages` at once, or with `turns` each after the answer to the one before."""
        env = dict(os.environ, HOST_SCRIPT=reviewserve.HOST_SCRIPT, RELAY_SCRIPT=web.RELAY_SCRIPT, VIEW=view,
                   MESSAGES=json.dumps(messages), TURNS="1" if turns else "")
        done = subprocess.run([shutil.which("node"), "-e", HARNESS], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_every_message_and_the_event_stream_carry_the_pages_name_and_a_named_note_goes_along(self):
        """Adversarial where: the stream names no page, or a draft goes out with
        a copy of the note older than the page's last save."""
        note = {"id": "n1", "messages": [{"text": "old"}]}
        newer, other = {"id": "n1", "messages": [{"text": "new"}]}, {"id": "n2", "messages": []}
        ran = self.run_page("0123456789abcdef", [
            {"type": "draft", "note": "n9", "text": "a"},
            {"type": "notes", "rev": 1, "notes": [note]}, {"type": "notes", "rev": 2, "notes": [newer, other]},
            {"type": "draft", "note": "n1", "text": "b"}, {"type": "move-accepted", "note": "n2", "card_id": "c"},
            {"type": "send", "n": 1, "notes": ["n1", "n2"]}])
        self.assertEqual({m["view"] for m in ran["posted"]}, {"0123456789abcdef"})
        self.assertEqual({json.dumps(m["loaded"]) for m in ran["posted"]}, {'["n5"]'})
        self.assertEqual([m.get("of") for m in ran["posted"]], [[], None, None, [newer], [other], [newer, other]])
        self.assertEqual(ran["events"], [f"/r/abc/1/{'a' * 64}/events?page={'b' * 64}&view=0123456789abcdef"])

    def test_an_emptied_draft_names_the_texts_it_was_written_for(self):
        def draft(text, note="n5"):
            return {"type": "draft", "note": note, "text": text}
        ran = self.run_page("0123456789abcdef", [draft(""), draft("a"), draft("ab"), draft(""), draft("", "n1")])
        self.assertEqual([m.get("clears") for m in ran["posted"]], [["held"], None, None, ["held", "ab"], []])

    def test_a_save_names_the_fields_the_person_changed_since_any_copy_that_may_be_stored(self):
        """Adversarial where: a place the page works out by itself reads as a move, or a
        field that was changed and put back is left as the save between them stored it."""
        def save(rev, resolved, spot, **more):
            loaded = {"id": "n5", "resolved": False, "messages": [], "anchor": {"card_id": "a", "spot": {"x": spot, "y": 0}}}
            made = {"id": "n1", "resolved": resolved, "messages": [{"text": "x"}], "proposal": {"card_id": "z"}}
            return {"type": "notes", "rev": rev, "notes": [loaded, made], **more}

        ran = self.run_page("0123456789abcdef", [save(1, False, 1), save(2, True, 2, fails=True), save(3, False, 3),
                                                 save(4, False, 4)], turns=True)
        self.assertEqual([m["changed"] for m in ran["posted"]], [
            {"n5": ["anchor"]}, {"n5": [], "n1": ["resolved"]}, {"n5": [], "n1": ["resolved"]}, {"n5": [], "n1": []}])

    def test_a_changed_page_stays_while_the_words_of_its_notes_are_not_saved(self):
        """Adversarial where: a draft saved after a failed save of notes says that
        all is saved, and the reload drops the words."""
        fails, draft = {"type": "notes", "rev": 1, "notes": [], "fails": True}, {"type": "draft", "note": "n1", "text": ""}
        saved = {"type": "notes", "rev": 2, "notes": []}
        for messages, reloads in (([fails, draft], 0), ([fails, draft, saved], 1), ([saved, {**draft, "fails": True}], 0)):
            with self.subTest(messages=messages):
                self.assertEqual(self.run_page("", messages)["reloads"], reloads)

    def test_a_page_with_no_name_of_the_right_shape_opens_the_stream_without_one(self):
        self.assertEqual(self.run_page("a&b", [])["events"], [f"/r/abc/1/{'a' * 64}/events?page={'b' * 64}"])


if __name__ == "__main__":
    unittest.main()
