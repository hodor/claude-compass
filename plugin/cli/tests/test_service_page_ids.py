"""The ids that a page's notes have in the notes file, asked of the Python and of
the Rust service: several loads of one page, by name or without one, that number
their notes alike.

Adversarial themes: a note stored twice or joined with another page's, a map that
is read from memory after the file changed, a draft, a move or a send that names
another page's note, a map of the wrong shape, and a send of words that the file
does not hold.
"""

import copy
import json
import random
import re

import pytest

from tests.servicepair import open_side, rust_service  # noqa: F401
from tests.test_review_notes import make_message, make_note
from tests.test_review_page_writes import CASES
from tests.test_service_events import Review, build_project, open_pages
from tests.test_service_pages import read_state
from tests.test_service_writes_held import draw_notes
from tests.test_service_writes_parity import (  # noqa: F401
    FILES, PAGE, compare_both, files_of, leftovers, make_project, message, notes_of, restart, send_and_kill, words)

VIEW, OTHER = "0123456789abcdef", "fedcba9876543210"
NOTES_FILE = f"notes.{PAGE}.json"


@pytest.fixture
def project(tmp_path):
    return make_project(tmp_path / "project")


def say(text, day):
    return make_message("human", text, day)


def put_notes(side, rid, notes, **fields):
    side.put(f".compass/tmp/review/{rid}.{NOTES_FILE}", json.dumps({"notes": notes, **fields}))


def read_words(side, rid, index=PAGE):
    return {note["id"]: [m["text"] for m in note["messages"]] for note in notes_of(side, rid, index)["notes"]}


def test_a_save_of_a_named_page_leaves_the_notes_and_ids_that_each_merge_case_gives(open_side, project):
    """Adversarial where: the ids in the file are not those the page is known by,
    or a change of them is not written."""
    cases = CASES["merge_cases"]
    ids = [project.pair(number) for number in range(len(cases))]
    side = open_side(project.folder)
    for rid, case in zip(ids, cases):
        named = {"view": VIEW, **({"loaded": case["loaded"]} if "loaded" in case else {})}
        if case["frame_base"]:
            first = {"type": "notes", "notes": list(case["frame_base"].values()), **named}
            assert message(side, rid, first).status == 200, case["name"]
        put_notes(side, rid, case["file_before"], page_ids={VIEW: case["id_map"]} if case["id_map"] else {})
        assert message(side, rid, {"type": "notes", "notes": case["page_notes"], **named}).status == 200, case["name"]
        body = notes_of(side, rid)
        assert body["notes"] == case["file_after"], case["name"]
        assert body["page_ids"].get(VIEW, {}) == case.get("id_map_after", case["id_map"]), case["name"]


def test_a_send_is_taken_when_the_file_holds_the_words_of_its_notes(open_side, project):
    cases = CASES["holds_cases"]
    ids = [project.pair(number) for number in range(len(cases))]
    side = open_side(project.folder)
    for rid, case in zip(ids, cases):
        put_notes(side, rid, case["file_notes"])
        names = [note["id"] for note in case["notes"]]
        send = {"type": "send", "notes": names, "of": case["notes"], "loaded": names, "view": VIEW}
        assert message(side, rid, send).status == (200 if case["holds"] else 409), case["name"]
        assert (f"{rid}.send.1.json" in files_of(side, rid)) == case["holds"], case["name"]


def test_a_note_made_on_a_page_is_sent_once_it_is_saved(open_side, project):
    """Adversarial where: the send names the note that another page stored under
    the same id, since that is there and holds the words of no copy."""
    rid = project.pair(0)
    project.put_notes(rid, [make_note("n1")])
    side = open_side(project.folder)
    named = {"view": VIEW, "loaded": []}
    send = {"type": "send", "notes": ["n1"], **named}
    answer = message(side, rid, send)
    assert (answer.status, words(answer)) == (409, "not sent, the notes file does not hold 'n1'")
    mine = make_note("n1", messages=[say("mine", 2)])
    assert message(side, rid, {"type": "notes", "notes": [mine], **named}).status == 200
    assert message(side, rid, {**send, "of": [mine]}).status == 200
    mine["messages"].append(say("more", 3))
    assert message(side, rid, {**send, "of": [mine]}).status == 409
    assert "page_ids" in notes_of(side, rid) and f"{rid}.send.2.json" not in files_of(side, rid)


def test_the_next_service_knows_the_notes_of_an_open_page(open_side, restart, project):  # noqa: F811
    """Adversarial where: the map lives only in the service, so once that ends the
    words of the page go to the other page's note with the same id."""
    rid = project.pair(0)
    side = open_side(project.folder, own_process=True)
    named = {"view": VIEW, "loaded": []}
    put_notes(side, rid, [make_note("n1", messages=[say("theirs", 1)])])
    mine = make_note("n1", messages=[say("mine", 2)])
    first = {"type": "notes", "notes": [mine], "rev": 1, **named}
    assert send_and_kill(side, side.page(rid, PAGE, "/message"), first, lambda: False), "it ended before its answer"
    side = restart(side)
    assert message(side, rid, {"type": "draft", "note": "n1", "text": "typed", "of": [mine], **named}).status == 200
    mine["messages"] = [say("other words", 4)]
    mine["removed"] = [{"author": "human", "at": say("mine", 2)["at"]}]
    assert message(side, rid, {"type": "notes", "notes": [mine], "rev": 2, **named}).status == 200
    body = notes_of(side, rid)
    assert read_words(side, rid) == {"n1": ["theirs"], "n2": ["other words"]}
    assert (body["drafts"], body["page_ids"]) == ({"n2": "typed"}, {VIEW: {"n1": "n2"}})


def test_a_draft_and_a_move_store_the_note_that_no_save_did(open_side, project):
    """Adversarial where: the draft goes to the other page's note, the move
    changes its anchor, or the save that comes late stores the note again."""
    ids = [project.pair(number) for number in range(2)]
    for rid in ids:
        project.put_notes(rid, [make_note("n1", messages=[say("theirs", 1)])])
    side = open_side(project.folder)
    mine = make_note("n1", messages=[say("mine", 2)])
    named = {"view": VIEW, "loaded": [], "of": [mine]}
    posts = [{"type": "draft", "note": "n1", "text": "typed", **named},
             {"type": "move-accepted", "note": "n1", "card_id": "c-new", **named}]
    for rid, post in zip(ids, posts):
        assert message(side, rid, post).status == 200
        late = {"type": "notes", "notes": [mine], "view": VIEW, "loaded": []}
        assert message(side, rid, late).status == 200
        assert read_words(side, rid) == {"n1": ["theirs"], "n2": ["mine"]}
        assert notes_of(side, rid)["page_ids"] == {VIEW: {"n1": "n2"}}
    assert notes_of(side, ids[0])["drafts"] == {"n2": "typed"}
    assert notes_of(side, ids[1])["notes"][0]["anchor"] == make_note("n1")["anchor"]
    # A move that is refused stores nothing.
    before = files_of(side, ids[1])
    answer = message(side, ids[1], {"type": "move-accepted", "note": "n8", "card_id": "c", **named})
    assert (answer.status, files_of(side, ids[1])) == (409, before)


def test_two_loads_of_a_page_keep_their_copies_and_their_revisions_apart(open_side, project):
    """Adversarial where: a save is refused as older than one of another tab, or a
    field that one tab set is taken back by the copy of the other."""
    rid = project.pair(0)
    note = make_note("n1", messages=[say("a", 1)])
    project.put_notes(rid, [note])
    side = open_side(project.folder)

    def save(view, rev, **fields):
        post = {"type": "notes", "notes": [{**note, **fields}], "rev": rev, "view": view, "loaded": ["n1"]}
        return message(side, rid, post).status

    assert [save(VIEW, 5), save(OTHER, 1), save(VIEW, 6, resolved=True), save(OTHER, 2), save(VIEW, 4)] == [
        200, 200, 200, 200, 409]
    assert notes_of(side, rid)["notes"][0]["resolved"] is True


def save_alone(side, rid, held, note, **fields):
    """The notes of the file that holds `held` once a page the service does not
    remember saved `note`."""
    put_notes(side, rid, held)
    assert message(side, rid, {"type": "notes", "notes": [note], **fields}).status == 200
    return notes_of(side, rid)["notes"]


def test_a_save_takes_from_a_page_the_fields_that_the_person_changed_there(open_side, project):
    """Adversarial where: a page that the service forgot takes back what others
    changed, or a place that the page worked out reads as a move."""
    side = open_side(project.folder) if project.pair(0) else None
    rid = project.name(0)
    ours = make_note("n1", messages=[say("ours", 1)])
    theirs = {**ours, "resolved": True, "anchor": {**ours["anchor"], "card_id": "c-moved"}}
    views = iter(f"loadnumber{at:03d}" for at in range(100))

    def save(held, note, **fields):
        return save_alone(side, rid, [held], note, view=next(views), loaded=["n1"], **fields)[0]

    for names, resolved, card in (([], True, "c-moved"), (["resolved", 5], False, "c-moved"),
                                  (["anchor"], True, ours["anchor"]["card_id"])):
        note = save(theirs, ours, changed={"n1": names})
        assert (note["resolved"], note["anchor"]["card_id"]) == (resolved, card), names
    for damaged in ({}, {"changed": None}, {"changed": ["n1"]}, {"changed": {"n1": "anchor"}}, {"changed": {}}):
        assert save(theirs, ours, **damaged)["resolved"] is False, damaged
    assert save_alone(side, rid, [theirs], ours, changed={"n1": []})[0]["resolved"] is False, "a page with no name"
    spotted = {**ours, "anchor": {**ours["anchor"], "slide_id": "s1", "spot": {"x": 0.5, "y": 0.5}}}
    assert save(ours, spotted, changed={"n1": []})["anchor"] == spotted["anchor"]
    assert save(theirs, spotted, changed={"n1": []})["anchor"] == theirs["anchor"]


def test_a_mark_of_another_load_is_not_that_of_a_page_with_no_name(open_side, project):
    """Adversarial where: two empty marks on one card become one, and the words of
    the older page go to the mark of the newer one."""
    ids = [project.pair(number) for number in range(4)]
    side = open_side(project.folder)
    mark = make_note("n1", messages=[])
    other = {**make_note("n1", messages=[say("words", 1)]), "anchor": {**mark["anchor"], "card_id": "c-other"}}
    files = ([mark], [other, {**mark, "id": "n2"}])
    cases = [(held, is_made) for held in files for is_made in (True, False)]
    for rid, (held, is_made) in zip(ids, cases):
        put_notes(side, rid, held, page_ids={VIEW: {"n1": held[-1]["id"]}} if is_made else {})
        assert message(side, rid, {"type": "notes", "notes": [mark]}).status == 200
        assert len(notes_of(side, rid)["notes"]) == len(held) + is_made


def test_the_newest_loads_stay_in_the_file_and_each_one_with_an_empty_mark(open_side, project):
    """Adversarial where: the file grows with each load, or a load whose mark has no
    words is forgotten, so that its next save stores the mark again."""
    rid = project.pair(0)
    side = open_side(project.folder)
    bare, deleted = make_note("n1", messages=[]), make_note("n2", messages=[], deleted=True)
    emptied = {**make_note("n3", messages=[say("gone", 1)]), "removed": [{"author": "human", "at": say("gone", 1)["at"]}]}
    said = make_note("n4", messages=[say("kept", 2)])
    loads = {f"loadnumber{at:03d}": {"n1": f"n{1 + at % 4}"} for at in range(70)}
    put_notes(side, rid, [bare, deleted, emptied, said], page_ids=loads)
    mine = make_note("n1", messages=[say("mine", 3)])
    assert message(side, rid, {"type": "notes", "notes": [mine], "view": VIEW, "loaded": []}).status == 200
    kept = [view for at, view in enumerate(loads) if at >= 7 or at % 4 in (0, 2)]
    assert list(notes_of(side, rid)["page_ids"]) == [*kept, VIEW]


def test_a_draft_is_older_only_than_one_of_the_same_note(open_side, project):
    rid = project.pair(0)
    project.put_notes(rid, [make_note("n1"), make_note("n2")])
    side = open_side(project.folder)

    def draft(note, text, rev):
        post = {"type": "draft", "note": note, "text": text, "view": VIEW, "loaded": ["n1", "n2"]}
        return message(side, rid, post if rev is None else {**post, "rev": rev}).status

    assert [draft("n2", "later", 7), draft("n1", "first", 6), draft("n1", "older", 5), draft("n1", "same", 6),
            draft("n1", "no rev", None), draft("n2", "old", 6)] == [200, 200, 409, 200, 200, 409]
    assert notes_of(side, rid)["drafts"] == {"n2": "later", "n1": "no rev"}


def test_an_emptied_draft_clears_only_the_text_it_was_written_for(open_side, project):
    """Adversarial where: a tab says what it had typed, and the newer words half
    typed in the same note in another tab are gone, or words that were said stay
    as half typed ones."""
    empty = {"type": "draft", "note": "n1", "text": ""}
    two = {"drafts": {"n1": "two", "n2": "by it"}, "draft": "two", "draft_note": "n1", "drafts_by": {"n1": OTHER, "n2": OTHER}}
    gone = {"drafts": {"n2": "by it"}, "draft": "", "drafts_by": {"n2": OTHER}}
    unnamed = {"drafts": {"n1": "two"}, "draft": "two", "draft_note": "n1"}
    odd = {**two, "drafts_by": {"n1": 5, "n2": OTHER, "n7": VIEW}}
    legacy = {"draft": "two", "draft_note": "n1"}
    rows = [  # the file, the message, the file after it
        (two, {"view": VIEW, "clears": ["one"]}, two),
        (two, {"view": VIEW, "clears": []}, two),
        (two, {"view": VIEW, "clears": ["one", 3, "two"]}, gone),
        (two, {"view": OTHER, "clears": []}, gone),
        (two, {"view": VIEW}, gone),
        (two, {"view": VIEW, "clears": "one"}, gone),
        (two, {"clears": ["one"]}, gone),
        (two, {"view": "odd", "clears": ["one"]}, gone),
        (unnamed, {"view": VIEW, "clears": ["one"]}, {**unnamed, "drafts_by": {}}),
        (odd, {"view": VIEW, "clears": ["one"]}, {**two, "drafts_by": {"n2": OTHER}}),
        (legacy, {"view": VIEW, "clears": ["one"]}, {**unnamed, "drafts_by": {}}),
        (two, {"view": VIEW, "text": "three", "clears": ["one"]},
         {**two, "drafts": {"n1": "three", "n2": "by it"}, "draft": "three", "drafts_by": {"n1": VIEW, "n2": OTHER}}),
        (two, {"text": "three"}, {**two, "drafts": {"n1": "three", "n2": "by it"}, "draft": "three", "drafts_by": {"n2": OTHER}}),
    ]
    ids = [project.pair(number) for number in range(len(rows))]
    side = open_side(project.folder)
    for number, (rid, (held, fields, wanted)) in enumerate(zip(ids, rows)):
        put_notes(side, rid, [make_note("n1"), make_note("n2")], **held)
        named = {"loaded": ["n1", "n2"], "rev": 3}
        assert message(side, rid, {**empty, **named, **fields}).status == 200, number
        body = notes_of(side, rid)
        assert {key: body[key] for key in ("drafts", "draft", "draft_note", "drafts_by") if key in body} == wanted, number
        assert message(side, rid, {**empty, **named, **fields, "rev": 2}).status == 409, number


def load_page(side, review):
    """What the page of `review` starts from, as one more load of it is served."""
    return read_state(side.ask("GET", side.page(review.rid, 0)))


def name_load(state):
    return {"view": state["view"], "loaded": [note["id"] for note in state["saved"]["notes"]]}


def hear_notes(stream):
    """`{id: texts}` of the notes in the one `replies` message that comes next."""
    replies = [message for message in stream.read_to("replies") if message["type"] == "replies"]
    assert len(replies) == 1
    return {note["id"]: [m["text"] for m in note["messages"]] for note in replies[0]["notes"]}


def test_each_load_of_a_page_has_a_name_until_the_review_is_over(open_side, tmp_path):
    side = open_side(build_project(tmp_path / "project"))
    review = Review(side)
    states = [load_page(side, review) for _ in range(3)]
    assert all(re.fullmatch("[0-9a-f]{16}", state["view"]) for state in states)
    assert len({state["view"] for state in states}) == 3
    review.close()
    assert "view" not in load_page(side, review)


def test_the_stream_of_a_load_gives_the_ids_that_this_load_knows(open_side, tmp_path):
    """Adversarial where: a page hears its own words again, hears its note under the
    id of the file, or is given the note of another page under an id of its own."""
    side = open_side(build_project(tmp_path / "project"))
    review = Review(side)
    first, second = load_page(side, review), load_page(side, review)
    for state in (first, second):
        assert name_load(state)["loaded"] == ["n1"]

    def save(state, rev, *notes):
        post = {"type": "notes", "notes": list(notes), "rev": rev, **name_load(state)}
        assert message(side, review.rid, post, index=0).status == 200

    mine, theirs = (make_note("n2", messages=[say(text, day)]) for text, day in (("mine", 2), ("theirs", 3)))
    old = first["saved"]["notes"][0]
    text = old["messages"][0]["text"]
    streams = [review.open(f"?page={review.hash()}&view={view}") for view in (first["view"], second["view"], "")]
    with open_pages(*streams) as (one, two, unnamed):
        for stream in streams:
            stream.read_to("answer-state")
        save(first, 1, old, mine)
        assert hear_notes(two) == hear_notes(unnamed) == {"n1": [text], "n2": ["mine"]}
        assert "replies" not in [heard["type"] for heard in one.listen()]
        save(second, 1, second["saved"]["notes"][0], theirs)
        assert read_words(side, review.rid, 0) == {"n1": [text], "n2": ["mine"], "n3": ["theirs"]}
        assert hear_notes(one) == {"n1": [text], "n2": ["mine"], "n3": ["theirs"]}

        def answer(body):
            note = body["notes"][2]
            note["messages"].append(make_message("claude", "an answer", 4))
            note["proposal"] = {"card_id": "c9", "at": "2026-01-01T10:00:00+00:00"}

        review.change(answer)
        for stream, own in ((one, "n3"), (two, "n2"), (unnamed, "n3")):
            heard = stream.read_to("move-proposal")
            assert [m["note"] for m in heard if m["type"] == "move-proposal"] == [own]
            told = [m for m in heard if m["type"] == "replies"][-1]["notes"]
            assert [n["id"] for n in told if n["messages"][-1]["text"] == "an answer"] == [own]
            assert len({note["id"] for note in told}) == len(told)


class Pages:
    """A notes file as other writers left it, and random messages of three loads
    of one page."""

    ODD = [None, 7, "n1", {}, [["n1"]]]

    def __init__(self, seed):
        self.draw = draw = random.Random(f"page ids {seed}")
        self.held = draw_notes(draw, draw.randint(0, 4))
        ids = [note["id"] for note in self.held]
        self.pages = []
        for view in draw.sample([VIEW, OTHER, "a" * 8, None, "short", "with-a-dash", 5], 3):
            loaded = draw.choice([[], ids, draw.sample(ids, len(ids) // 2), None, {"n1": 1}, [*ids, 3]])
            self.pages.append({"view": view, "loaded": loaded, "notes": draw_notes(draw, draw.randint(1, 3))})
        maps = [{"n1": "n2"}, {"n1": "n9", "n2": "n1"}, {"n1": 3, "x": "n1"}, *self.ODD]
        self.ids = draw.choice([None, None, *self.ODD, {VIEW: draw.choice(maps), "": draw.choice(maps)},
                                {f"load{at:04d}": {"n1": "n2"} for at in range(64)}])
        self.typed = draw.choice([{}, {"drafts": {"n1": "typed", "n2": "other", "n9": "old"}, "drafts_by": draw.choice(
            [{"n1": VIEW, "n2": OTHER}, {"n1": OTHER, "n3": VIEW}, *self.ODD])}])

    def write_file(self):
        return json.dumps({"notes": self.held, **self.typed, **({} if self.ids is None else {"page_ids": self.ids})})

    def step(self, day):
        draw = self.draw
        page = draw.choice(self.pages)
        notes = page["notes"]
        for note in notes:
            if draw.random() < 0.4:
                note["messages"].append(say(f"d{day}", day))
            if draw.random() < 0.1 and note["messages"]:
                gone = note["messages"].pop(0)
                note.setdefault("removed", []).append({"author": gone["author"], "at": gone["at"]})
        if draw.random() < 0.2:
            notes.extend(n for n in draw_notes(draw, 1) if n["id"] not in {m["id"] for m in notes})
        kind = draw.choice(["notes", "notes", "draft", "move-accepted", "send"])
        said = {"type": kind, **{key: page[key] for key in ("view", "loaded") if page[key] is not None}}
        if kind == "notes":
            return copy.deepcopy({**said, "notes": notes})
        named = draw.sample([*(note["id"] for note in notes), "n1", "n5"], 2)
        of = [note for note in notes if note["id"] in named]
        said["of"] = draw.choice([of, of, of, [], [*of, 4, {"id": 2}], "n1", of * 2])
        said.update({"draft": {"note": named[0]},
                     "move-accepted": {"note": named[0], "card_id": draw.choice(["a", "z"])},
                     "send": {"notes": named[: draw.randint(1, 2)]}}[kind])
        if kind == "draft":
            said["text"] = draw.choice(["typed", "other", ""])
            said["clears"] = draw.choice([None, "typed", [], ["typed"], ["other", 4], ["typed", "other"]])
        return copy.deepcopy(said)


@pytest.mark.parametrize("block", range(3))
def test_the_messages_of_several_loads_leave_the_same_files_in_both_services(open_side, project, block):
    """Adversarial where: a rule for the id of a note differs in one of its
    clauses, or the map is written when it did not change, in another order, or
    not at all."""
    pages = [Pages(seed) for seed in range(100 * block, 100 * block + 100)]
    ids = []
    for number, held in enumerate(pages):
        ids.append(project.pair(number))
        project.put(f"{ids[-1]}.{NOTES_FILE}", held.write_file())
    posts = [[held.step(day) for day in range(6, 13)] for held in pages]
    side = open_side(project.folder)

    def case(one):
        return {rid: [[message(one, rid, post) for post in sent], files_of(one, rid)] for rid, sent in zip(ids, posts)}

    seen = compare_both(side, case, [FILES])
    asked = [(post["type"], answer.status) for rid, sent in zip(ids, posts) for post, answer in zip(sent, seen[rid][0])]
    assert {(kind, status) for kind, status in asked} >= {
        ("notes", 200), ("draft", 200), ("move-accepted", 200), ("move-accepted", 409), ("send", 200), ("send", 409)}
    assert leftovers(side) == []
