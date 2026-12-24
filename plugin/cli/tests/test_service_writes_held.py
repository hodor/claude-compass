"""What the page and the bar send while another program holds a file of the
review, or has written half of it, asked of the Python and of the Rust service.

Adversarial themes: a file that cannot be read taken for one that is not there, a
refusal that blames the questions, a wait that holds up another request, a held
record that loses its text or leaves a copy beside it, and a page's note stored
twice by a service that starts anew.
"""

import contextlib
import datetime
import hashlib
import json
import random
import re
import sys
import threading
import time

import pytest

import reviewlib
from tests.servicepair import open_side, rust_service  # noqa: F401
from tests.test_review_machine_faults import block  # noqa: F401  (fixture)
from tests.test_review_notes import make_message, make_note
from tests.test_review_page_writes import TORN_TEXT
from tests import test_review_web_edit_links
from tests.test_service_events import connect, hang_up
from tests.test_service_pages import read_state
from tests.test_service_writes_parity import (
    FILES, PAGE, QUESTIONS, compare_both, files_of, leftovers, make_project, message, notes_of, record_of, words)

WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="an open file refuses another program on Windows only")
ANSWERS = {"q1": {"choice": "yes", "text": ""}, "q&2": {"choice": None, "text": "because"},
           "c.g1": {"choice": "keep", "text": ""}}
APPROVE = {"document": 0, "verdict": "approved"}
DECISIONS = {"verdict": APPROVE, "done": {}}


@pytest.fixture
def project(tmp_path):
    return make_project(tmp_path / "project")


def open_answered(open_side, project, count=1):
    """`(side, ids)`: `count` reviews whose questions are all answered."""
    ids = []
    for number in range(count):
        ids.append(project.pair(number, QUESTIONS))
        project.put_notes(ids[-1], [make_note("n1", resolved=True)], answers=ANSWERS)
    return open_side(project.folder), ids


@contextlib.contextmanager
def hold_by_another(path, share, seconds):
    """`test_review_web_edit_links.held_by_another`, tried again while a reader has
    the file open."""
    held, deadline = None, time.monotonic() + 5
    while held is None:
        held = test_review_web_edit_links.held_by_another(path, share, seconds)
        try:
            held.__enter__()
        except AssertionError:
            if time.monotonic() > deadline:
                raise
            held = None
            time.sleep(0.02)
    try:
        yield
    finally:
        held.__exit__(None, None, None)


def find_notes_file(side, rid):
    return reviewlib.review_dir(side.vault) / f"{rid}.notes.{PAGE}.json"


def run_in_thread(ask):
    """`(thread, answers)` of `ask()`, already asked."""
    answers = []
    thread = threading.Thread(target=lambda: answers.append(ask()))
    thread.start()
    return thread, answers


def word_unread(why):
    return f"A file of this review cannot be read now. Try again. ({why})"


@pytest.mark.parametrize("kind", DECISIONS)
def test_a_decision_over_a_notes_file_that_stays_torn_says_so_and_writes_nothing(open_side, project, kind):
    """Adversarial where: a torn notes file reads as one with no answers, so the
    refusal says that questions are open."""
    side, (rid,) = open_answered(open_side, project)
    find_notes_file(side, rid).write_text(TORN_TEXT, encoding="utf-8")
    before = files_of(side, rid)
    answer = side.ask("POST", side.bar(rid, f"/{kind}"), DECISIONS[kind])
    assert (answer.status, words(answer)) == (409, word_unread(f"{rid}.notes.{PAGE}.json is absent or not yet whole"))
    assert files_of(side, rid) == before


@pytest.mark.parametrize("kind", DECISIONS)
def test_a_decision_waits_for_a_notes_file_that_becomes_whole(open_side, project, kind):
    """Adversarial where: the file is read once, or the first reading is kept."""
    side, (rid,) = open_answered(open_side, project)
    path = find_notes_file(side, rid)
    whole = path.read_bytes()
    path.write_text(TORN_TEXT, encoding="utf-8")
    thread, answers = run_in_thread(lambda: side.ask("POST", side.bar(rid, f"/{kind}"), DECISIONS[kind]))
    time.sleep(0.3)
    path.write_bytes(whole)
    thread.join()
    assert answers[0].status == 200, words(answers[0])


@WINDOWS_ONLY
def test_a_decision_over_a_held_answer_names_the_file(open_side, project):
    """Adversarial where: a held verdict reads as no verdict, so a second first
    answer is written, or a held file is given up at the first look."""
    side, ids = open_answered(open_side, project, 2)
    for rid in ids:
        first = {"document": 0, "verdict": "changes", "note": "shorter"}
        assert side.ask("POST", side.bar(rid, "/verdict"), first).status == 200
    held = [reviewlib.review_dir(side.vault) / f"{rid}.verdict.json" for rid in ids]
    before = files_of(side, ids[0])
    with hold_by_another(held[0], 0, 4):
        answer = side.ask("POST", side.bar(ids[0], "/done"), {})
    assert (answer.status, words(answer)) == (409, word_unread(f"{held[0].name} is held open by another process"))
    assert files_of(side, ids[0]) == before
    with hold_by_another(held[1], 0, 0.3):
        assert side.ask("POST", side.bar(ids[1], "/done"), {}).status == 200


def ask_for_review(side, rid):
    """What each kind of request for the review `rid` is answered: a post of the
    page and of the bar, then what is read of it."""
    typed = {"type": "draft", "note": "n1", "text": "typed", "rev": 1}
    posts = [message(side, rid, typed), side.ask("POST", side.bar(rid, "/done"), {})]
    return posts, [side.ask("GET", path) for path in (
        side.page(rid, PAGE), side.bar(rid), side.bar(rid, "/record") + "?document=0")]


@WINDOWS_ONLY
def test_a_review_whose_request_cannot_be_read_is_no_unknown_review(open_side, project):
    """Adversarial where: a held or torn request file reads as one that is not
    there, so the page is told that its review is unknown and drops what it had to
    say."""
    side, ids = open_answered(open_side, project, 3)
    paths = [reviewlib.review_dir(side.vault) / f"{rid}.request.json" for rid in ids]
    with hold_by_another(paths[0], 0, 0.3):
        short = message(side, ids[0], {"type": "draft", "note": "n1", "text": "typed", "rev": 1})
    assert short.status == 200, words(short)
    with hold_by_another(paths[1], 0, 6):
        posts, _ = ask_for_review(side, ids[1])
    assert [(answer.status, words(answer)) for answer in posts] == [
        (409, word_unread(f"{paths[1].name} is held open by another process"))] * 2
    assert "drafts" not in notes_of(side, ids[1])
    paths[2].write_bytes(b"{torn")
    for answer in sum(ask_for_review(side, ids[2]), []):
        assert (answer.status, words(answer)) == (409, word_unread(paths[2].name))
    assert side.ask("GET", side.page(ids[2], PAGE, "/events")).status == 409
    for answer in sum(ask_for_review(side, project.name(7)), []):
        assert (answer.status, words(answer)) == (404, "no such review")


@WINDOWS_ONLY
def test_a_page_whose_notes_cannot_be_read_says_so_and_loads_again(open_side, project):
    """Adversarial where: the page is drawn empty over a file that holds words, and
    the human believes that they are lost."""
    side, ids = open_answered(open_side, project, 2)
    held, torn = (find_notes_file(side, rid) for rid in ids)
    whole = torn.read_bytes()
    torn.write_text(TORN_TEXT, encoding="utf-8")
    with hold_by_another(held, 0, 2):
        answers = [side.ask("GET", side.page(rid, PAGE)) for rid in ids]
    for answer in answers:
        text = answer.body.decode("utf-8")
        assert answer.status == 503 and read_state(answer) is None
        assert "Your notes cannot be read at this moment." in text
        assert re.search('http-equiv="refresh" content="1"', text)
    torn.write_bytes(whole)
    for rid in ids:
        shown = [note["id"] for note in read_state(side.ask("GET", side.page(rid, PAGE)))["saved"]["notes"]]
        assert shown and shown == [note["id"] for note in notes_of(side, rid)["notes"]]


@WINDOWS_ONLY
def test_a_save_refused_after_a_wait_is_not_told_as_stored(open_side, project):
    """Adversarial where: a wait for one file has the save run a second time, with
    the notes already taken out of the message, and nothing is stored as saved."""
    side, (rid,) = open_answered(open_side, project, 1)
    first = {"document": 0, "verdict": "changes", "note": "shorter"}
    assert side.ask("POST", side.bar(rid, "/verdict"), first).status == 200
    folder = reviewlib.review_dir(side.vault)
    verdict = folder / f"{rid}.verdict.json"
    # Half an emoji is no text that a file can hold.
    post = {"type": "notes", "rev": 1, "notes": [make_note("n9", messages=[make_message("human", "\ud83c", 2)])]}
    turn = folder / f"{rid}.answer.lock"
    turn.write_text("", encoding="utf-8")
    thread, answers = run_in_thread(lambda: message(side, rid, post))
    # The review was seen as open by then, and the save waits for its turn.
    time.sleep(0.5)
    verdict.write_text(verdict.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with hold_by_another(verdict, 0, 0.4):
        turn.replace(folder / "turn-given-back")
        thread.join(30)
    assert answers[0].status in (400, 409), words(answers[0])
    assert [note["id"] for note in notes_of(side, rid)["notes"]] == ["n1"]
    post["notes"] = [make_note("n9")]
    assert message(side, rid, post).status == 200
    assert [note["id"] for note in notes_of(side, rid)["notes"]] == ["n1", "n9"]


def test_a_decision_that_waits_holds_up_no_other_request(open_side, project):
    """Adversarial where: the wait is made on the lane or the lock that the other
    reviews and the pages use."""
    side, (rid, other) = open_answered(open_side, project, 2)
    find_notes_file(side, rid).write_text(TORN_TEXT, encoding="utf-8")
    thread, answers = run_in_thread(lambda: side.ask("POST", side.bar(rid, "/done"), {}))
    time.sleep(0.2)
    begun = time.monotonic()
    record = side.ask("GET", side.bar(other, "/record") + "?document=0")
    note = message(side, other, {"type": "draft", "note": "n1", "text": "typed", "rev": 1})
    took = time.monotonic() - begun
    assert (record.status, note.status, answers) == (200, 200, []), f"they were answered after {took:.2f} s"
    thread.join()
    assert answers[0].status == 409


@WINDOWS_ONLY
@pytest.mark.parametrize("open_side", ["rust"], indirect=True)
def test_a_stream_whose_notes_file_hangs_holds_up_no_save_of_another_review(open_side, project, block):  # noqa: F811
    """Adversarial where: the service reads the notes of an open page with a lock
    held that the save of another review of the project takes. The Python service
    reads them on the one thread that takes its requests, so all of them wait."""
    side, (rid, other) = open_answered(open_side, project, 2)
    streams = [connect(side.port, side.page(one, PAGE, "/events")) for one in (rid, other)]
    try:
        for stream in streams:
            assert stream.recv(12).endswith(b" 200")
        notes = notes_of(side, rid)
        blocked = block(find_notes_file(side, rid), json.dumps({**notes, "notes": [make_note("n2")]}).encode("utf-8"))
        pending, deadline = 0x103, time.monotonic() + 10
        while blocked.overlapped.internal == pending:
            assert time.monotonic() < deadline, "the service did not read the notes again"
            time.sleep(0.01)
        begun = time.monotonic()
        answer = message(side, other, {"type": "notes", "rev": 1, "notes": [make_note("n9")]})
        took = time.monotonic() - begun
        assert answer.status == 200 and took < 1, f"{answer.status} after {took:.2f} s"
        assert "n9" in [note["id"] for note in notes_of(side, other)["notes"]]
        assert blocked.handle is not None
        blocked.release()
        save = {"type": "notes", "rev": 1, "notes": [make_note("n2", resolved=True)]}
        assert message(side, rid, save).status == 200
    finally:
        for stream in streams:
            hang_up(stream)


def test_a_decision_sees_what_was_written_while_it_waited(open_side, project):
    """Adversarial where: the folder is listed before the wait, so an approval is
    written for a document that a newer review took over during it."""
    side, (rid,) = open_answered(open_side, project)
    path = find_notes_file(side, rid)
    whole = path.read_bytes()
    path.write_text(TORN_TEXT, encoding="utf-8")
    thread, answers = run_in_thread(lambda: side.ask("POST", side.bar(rid, "/verdict"), APPROVE))
    time.sleep(0.2)
    path.with_name(f"{rid}.moved.0").write_text("", encoding="utf-8")
    path.write_bytes(whole)
    thread.join()
    assert (answers[0].status, words(answers[0])) == (409, "a newer review holds this document")
    assert not path.with_name(f"{rid}.verdict.0.json").exists()


@WINDOWS_ONLY
@pytest.mark.parametrize("seconds", [0.3, 4], ids=["for a moment", "for long"])
def test_a_record_is_not_saved_over_a_newer_review_that_is_held(open_side, project, seconds):
    """Adversarial where: the request of the newer review was skipped when the
    review was looked up, and is not asked for again before the save; or the save
    waits for it and does not look then whether the review is over."""
    side, (rid,) = open_answered(open_side, project)
    for position in range(2):
        side.ask("POST", side.bar(rid, "/verdict"), {**APPROVE, "document": position})
    request = json.loads((reviewlib.review_dir(side.vault) / f"{rid}.request.json").read_bytes())
    later = project.name(1)
    newer = reviewlib.review_dir(side.vault) / f"{later}.request.json"
    newer.write_text(json.dumps({**request, "id": later}), encoding="utf-8")
    body = {"document": 0, "text": "# Mine\n", "base": hashlib.sha256(b"# Record\n").hexdigest()}
    with hold_by_another(newer, 0, seconds):
        answer = side.ask("POST", side.bar(rid, "/record"), body)
    if side.name == "python" and answer.status == 200:
        pytest.xfail("the Python service does not look again whether the review is over once it waited for the file")
    said = (409, word_unread(f"{newer.name} is held open by another process"))
    assert (answer.status, words(answer)) == ((410, "the review is closed") if seconds < 1 else said)
    assert record_of(side, 0).read_bytes() == b"# Record\n"
    assert side.ask("POST", side.bar(rid, "/record"), body).status == 410


@WINDOWS_ONLY
@pytest.mark.parametrize("linked", [False, True], ids=["one name", "two names"])
@pytest.mark.parametrize("share", [0, 1], ids=["not at all", "for reading"])
def test_a_held_record_is_saved_once_it_is_free_or_left_as_it_was(open_side, project, linked, share):
    """Adversarial where: the save gives up at the first refusal, or a record that
    stays held is cut, or a copy of either text stays beside it."""
    side, ids = open_answered(open_side, project, 2)
    base = hashlib.sha256(b"# Record\n").hexdigest()
    for number in range(2):
        if linked:
            (side.vault / f"other{number}.md").hardlink_to(record_of(side, number))
    body = {"document": 0, "text": "# Mine\n", "base": base}
    with hold_by_another(record_of(side, 0), share, 0.3):
        answer = side.ask("POST", side.bar(ids[0], "/record"), body)
    assert (answer.status, record_of(side, 0).read_bytes()) == (200, b"# Mine\n"), words(answer)
    with hold_by_another(record_of(side, 1), share, 4):
        answer = side.ask("POST", side.bar(ids[1], "/record"), body)
    assert (answer.status, record_of(side, 1).read_bytes()) == (503, b"# Record\n"), words(answer)
    assert leftovers(side) == []


@WINDOWS_ONLY
def test_a_record_save_that_waited_sees_the_send_made_meanwhile(open_side, project):
    """Adversarial where: the folder is listed before the wait for the record, so
    the text is saved while Compass works on a send."""
    side, (rid,) = open_answered(open_side, project)
    body = {"document": 0, "text": "# Mine\n", "base": hashlib.sha256(b"# Record\n").hexdigest()}
    with hold_by_another(record_of(side, 0), 0, 0.6):
        thread, answers = run_in_thread(lambda: side.ask("POST", side.bar(rid, "/record"), body))
        time.sleep(0.2)
        send = {"id": rid, "n": 1, "index": PAGE, "file": "specs/d0.html", "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
        side.put(f".compass/tmp/review/{rid}.send.1.json", json.dumps(send), time.time_ns())
    thread.join()
    if side.name == "python" and answers[0].status == 200:
        pytest.xfail("the Python service does not look again for a send once it waited for the record")
    assert (answers[0].status, words(answers[0])) == (409, "Compass is working on your send")
    assert record_of(side, 0).read_bytes() == b"# Record\n"
    assert leftovers(side) == []


def test_a_page_that_outlives_its_service_finds_its_renamed_note_again(open_side, project):
    """Adversarial where: the note that the first service stored under a new id
    is stored once more, or its new words go to the note that has its id."""
    rid = project.pair(0)
    project.put_notes(rid, [make_note("n1", messages=[make_message("human", "of another page", 1)])])
    mine = make_note("n1", messages=[make_message("human", "mine", 5)])
    side = open_side(project.folder)
    assert message(side, rid, {"type": "notes", "rev": 1, "notes": [mine]}).status == 200
    held = json.dumps(notes_of(side, rid))
    # Another folder is another project, whose service knows no page of it.
    later = make_project(project.folder.with_name("later"))
    assert later.pair(0) == rid
    later.put(f"{rid}.notes.{PAGE}.json", held)
    side = open_side(later.folder)
    mine["messages"].append(make_message("human", "more", 6))
    assert message(side, rid, {"type": "notes", "rev": 2, "notes": [mine]}).status == 200
    assert {note["id"]: [m["text"] for m in note["messages"]] for note in notes_of(side, rid)["notes"]} == {
        "n1": ["of another page"], "n2": ["mine", "more"]}


def draw_notes(draw, count):
    """Notes with few ids, first messages and places, so that many are alike."""
    notes = []
    for id in draw.sample(["n1", "n2", "n3", "n7", "x"], count):
        messages = [make_message("human", f"w{at}", at) for at in draw.sample(range(1, 5), draw.choice([0, 0, 1, 1, 2]))]
        anchor = {"card_id": draw.choice(["a", "b", None]), "quote": draw.choice(["q", "r"]), "spot": draw.random()}
        if draw.random() < 0.3:
            anchor["part"] = draw.choice([1, 1.0, True, "1"])
        if draw.random() < 0.3:
            anchor.pop(draw.choice(["card_id", "quote"]))
        note = {**make_note(id, messages=messages), "anchor": draw.choice([anchor] * 9 + [None])}
        if draw.random() < 0.25:
            note["deleted"] = True
        if messages and draw.random() < 0.3:
            gone = draw.choice(messages)
            note["removed"] = [{"author": gone["author"], "at": gone["at"]}]
        notes.append(note)
    return notes


def test_a_note_of_a_page_goes_to_the_same_note_of_the_file_in_both_services(open_side, project):
    """Adversarial where: the two services find different notes to be one, so a
    note is there twice or takes the words of another after a move between
    them."""
    draw = random.Random(802)
    ids, posts = [], []
    for number in range(150):
        ids.append(project.pair(number))
        held = draw_notes(draw, draw.randint(1, 4))
        project.put_notes(ids[-1], held)
        first = draw_notes(draw, draw.randint(1, 4))
        posts.append([first, [*first, *(n for n in draw_notes(draw, 2) if n["id"] not in {m["id"] for m in first})]])
    side = open_side(project.folder)

    def case(one):
        seen = {}
        for rid, sent in zip(ids, posts):
            answers = [message(one, rid, {"type": "notes", "rev": rev, "notes": notes})
                       for rev, notes in enumerate(sent, 1)]
            seen[rid] = [answers, files_of(one, rid)]
        return seen

    seen = compare_both(side, case, [FILES])
    assert {answer.status for answers, _ in seen.values() for answer in answers} == {200}
    assert sum(len(notes_of(side, rid)["notes"]) > len(sent[1]) for rid, sent in zip(ids, posts)) > 20
