"""What a page and the bar send, saved by the review service: the messages of a
page, a verdict, a Finish, a Close and an edit of the record.

Each case runs on the Python service and on the Rust one, as `servicepair.py`
says. The Python service gives the statuses, the words, the bytes of an answer
and the files; the Rust one must give the same. Two things of a review file are
left out of the comparison: the time a service stamps, which must have the form
`2026-01-31T09:00:00.123456+00:00`, and the line ends between the members, which
Python writes as its system does.

Beyond equal files, the contract is:

- The turn of a file is the empty file `<name>.lock` beside it. The turns of a
  post are taken in the order `<id>.answer`, `<id>.notes.<i>.json`, `<id>.send`,
  and `reviewlib` and the service wait for each other's. One older than 30 s is a
  dead writer's and is taken over. A post that waited 30 s gets 503, and what it
  sent is not written.
- A record whose file has several names is written in place, after a copy of its
  old bytes named `.<record>.<anything>.compass-backup` is whole beside it.
- A post that is refused changes no file and leaves no lock and no draft.

The contract of the test build (the `fault-injection` feature), for a full disk.
While a file `fault-full` is in a folder, it holds a whole number: how many files
a post still writes whole in that folder. Each file written there, a draft, a
backup or a record written in place, takes one off that number; at 0 it gets the
first half of its bytes and the write then fails as on a full disk. A file that
is made empty, a lock or a marker, is not counted.

Adversarial themes: a note that a retry doubles, a rename that a draft or a move
does not follow, a key order or a number changed by a rewrite, a torn file read as
an empty one, a lock that is not taken or not given back, two writers that both
win, a process that ends in the middle of a save, and a refusal that writes.
"""

import contextlib
import copy
import datetime
import errno
import json
import hashlib
import http.client
import os
import pathlib
import random
import re
import signal
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewpost  # noqa: E402
import reviewserve  # noqa: E402
from tests.servicepair import Accepted, Answer, compare, open_python, open_side, rust_service  # noqa: E402, F401
from tests.servicevaults import Reviews  # noqa: E402
from tests.test_review_machine_faults import fault_build, start_faulty  # noqa: E402, F401  (fixtures)
from tests.test_review_notes import make_message, make_note, make_notes_body  # noqa: E402
from tests.test_review_page_writes import CASES, TORN_TEXT  # noqa: E402
from tests.test_review_serve_projects import World, wait_until  # noqa: E402

WINDOWS = sys.platform == "win32"
MB = 1024 * 1024
PAGE = 1
NOW = datetime.datetime.now()
BASE = NOW - datetime.timedelta(hours=2)
FIXED = "2026-01-20T10:00:00+00:00"
QUESTIONS = ('<fieldset data-answer-id="q1" data-about="Ship &lt;it&gt;?"><input type="radio" value="yes">'
             '<input type="radio" value="no"><input type="radio" value="two words"></fieldset>'
             '<fieldset data-answer-id="q&amp;2" data-about="Why"></fieldset>'
             '<fieldset data-answer-id="c.g1"><input type="radio" value="keep"></fieldset>')
CLIENTS = 20


# -- a project of many reviews ------------------------------------------------

class Project(Reviews):
    """Reviews sent within the last two hours, each with documents of its own:
    a record and its page, the page at position `PAGE`."""

    @staticmethod
    def name(number):
        return f"{BASE + datetime.timedelta(seconds=number):%Y%m%dT%H%M%S}-abc{number:03d}"

    def pair(self, number, text="<p>none</p>", record="# Record\n", **fields):
        """The review `number` of `d<number>.md` and `d<number>.html`."""
        names = [self.page(f"d{number}.md", text=record), self.page(f"d{number}.html", text=text)]
        return self.request(number, names, **{"revisable": True, **fields})

    def put_notes(self, rid, notes, index=PAGE, **fields):
        body = make_notes_body(rid, index, f"specs/{rid}.html", notes)
        body.update(fields)
        return self.put(f"{rid}.notes.{index}.json", body)


def make_project(folder):
    held = Project(folder)
    held.folder = folder
    return held


@pytest.fixture
def project(tmp_path):
    return make_project(tmp_path / "project")


def record_of(side, number):
    return side.vault / "specs" / f"d{number}.md"


def request_file(side, rid):
    return reviewlib.review_dir(side.vault) / f"{rid}.request.json"


def notes_of(side, rid, index=PAGE):
    return reviewlib.read_notes(reviewlib.notes_path(request_file(side, rid), index))


def read_folder(side, folder="specs"):
    """`{name: text}` of a folder of documents, a character for each byte."""
    return {path.name: path.read_bytes().decode("latin-1") for path in (side.vault / folder).iterdir()
            if path.is_file()}


def files_of(side, rid):
    return {name: data for name, data in side.review_files().items() if name.startswith(rid)}


def leftovers(side):
    names = [*side.review_files(), *read_folder(side)]
    return [name for name in names if name.endswith((".lock", ".tmp", ".compass-save", ".compass-backup"))]


def message(side, rid, body, index=PAGE, **options):
    return side.ask("POST", side.page(rid, index, "/message"), body, **options)


def post(side, rid, tail, body):
    """The answer to a post of the bar. A record save is sent again for a second
    while the system refuses the move: a scanner that has the new file open keeps
    Windows from moving it, and such a save has written nothing."""
    deadline = time.monotonic() + 1
    while True:
        answer = side.ask("POST", side.bar(rid, f"/{tail}"), body)
        if not (tail == "record" and answer.status == 503 and re.search(r"(?:WinError|os error) (?:5|32)\b", words(answer))
                and time.monotonic() < deadline):
            return answer
        time.sleep(0.05)


def words(answer):
    """What a refusal says, `""` for an answer that is no refusal."""
    try:
        said = json.loads(answer.body)
    except ValueError:
        return ""
    return said.get("error", "") if isinstance(said, dict) else ""


# -- what a comparison leaves out ---------------------------------------------

STAMPS = re.compile(rb"(?:%s)T\d\d:\d\d:\d\d\.\d{6}\+00:00" % b"|".join(
    f"{datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=days):%Y-%m-%d}".encode()
    for days in (-1, 0, 1)))


def settle(value):
    return STAMPS.sub(b"<now>", value).replace(b"\r\n", b"\n") if isinstance(value, bytes) else value


def cut_system_words(value):
    """The words of a refusal without what the system said, which stands in the
    last brackets, and without the random part of a backup's name."""
    if not isinstance(value, Answer) or value.status != 503:
        return value
    said = re.sub(r"(\.md)\.\S+(\.compass-backup)", r"\1\2", words(value)).split(" (")[0]
    headers = {name: held for name, held in value.headers.items() if name != "content-length"}
    return value._replace(body=said.encode("utf-8"), headers=headers)


FILES = Accepted("each service stamps the time it writes at, and Python ends a line as its system does", settle)
SYSTEM = Accepted("the system's own words for a fault differ from one language to the other", cut_system_words)


# -- running things at once ---------------------------------------------------

def start(call):
    """Runs `call` on a thread; an object whose `result` is what it returned,
    None while it runs, and whose `join` raises what it raised."""
    held = SimpleNamespace(result=None, error=None)

    def work():
        try:
            held.result = call()
        except BaseException as error:  # noqa: BLE001 - `join` raises it in the test
            held.error = error

    thread = threading.Thread(target=work, daemon=True)

    def join(seconds=25):
        thread.join(seconds)
        assert not thread.is_alive(), "a call did not end"
        if held.error is not None:
            raise held.error
        return held.result

    held.join = join
    thread.start()
    return held


def together(calls, seconds=25):
    """What each call returned within `seconds`, all started at one moment."""
    gate = threading.Barrier(len(calls))

    def begin(call):
        gate.wait()
        return call()

    return [one.join(seconds) for one in [start(lambda call=call: begin(call)) for call in calls]]


def compare_both(side, case, accepted=()):
    """`compare`, with the two services asked at one time."""
    running = {id(one): start(lambda one=one: case(one)) for one in (side, side.twin) if one}
    return compare(side, lambda one: running[id(one)].join(120), accepted)


# -- a sequence of messages ---------------------------------------------------

class Drawing:
    """The steps of one random sequence: what a page of its own mind sends, and
    what Compass writes in the notes file between two posts. The steps name no
    value that a service gives, so both services get the same ones."""

    def __init__(self, seed):
        self.rng = random.Random(f"writes {seed}")
        self.minute = 0
        self.rev = 0
        self.notes = []
        self.sent = []

    def moment(self):
        self.minute += 1
        return f"2026-01-20T{10 + self.minute // 60:02d}:{self.minute % 60:02d}:00" + self.rng.choice(
            ["+00:00", "Z", ".250Z", "", "+02:00"])

    def text(self):
        return self.rng.choice(["words", "two\nlines", "", "caf\u00e9 \U0001f33f", "\u2028 </script>", "a\0b\\\""])

    def say(self, author="human"):
        return {"author": author, "at": self.moment(), "text": self.text()}

    def file(self):
        """The text of the notes file at the start, None for none."""
        rng = self.rng
        if rng.random() < 0.3:
            return None
        notes = [make_note(f"n{k}", card=f"c{k % 2}", messages=[self.say() for _ in range(rng.randint(0, 2))])
                 for k in rng.sample(range(1, 6), rng.randint(0, 3))]
        if rng.random() < 0.3:
            notes.insert(0, rng.choice(["a stray text", {"no": "id"}, {**make_note("n4"), "messages": None}, 5]))
        body = make_notes_body("another id", 7, "another file", notes, tour=[{"note": "n1", "text": "One."}])
        extras = {"x_later": {"b": 1, "a": [1.0, 1e22, 123456789012345678901, -0.0]}, "tour_seen": rng.choice([1, 4, "7"]),
                  "tour_seen_page": "a" * 64, "draft": "older words", "draft_note": rng.choice(["n1", "n9", 5]),
                  "drafts": rng.choice([{"n1": "one", "n2": ""}, {"n2": 5}, ["n1"]]),
                  "answers": rng.choice([{"q1": {"choice": "no", "text": ""}}, []]),
                  "widgets": {"slider:s": {"record": {"type": "slider", "id": "s", "value": 1}, "at": FIXED}},
                  "status": {"state": "working", "text": "On it"}}
        for name in rng.sample(sorted(extras), rng.randint(0, 5)):
            body[name] = extras[name]
        return json.dumps(body, ensure_ascii=rng.random() < 0.5)

    def next_rev(self):
        self.rev += 1
        return self.rng.choice([self.rev] * 8 + [max(0, self.rev - 2), None])

    def change_page(self):
        """One thing the human does to the page's own notes."""
        rng = self.rng
        if not self.notes or rng.random() < 0.35:
            self.notes.append(make_note(f"n{len(self.notes) + 1}", card=rng.choice(["c0", "c1"]),
                                        messages=[self.say() for _ in range(rng.choice([0, 1, 1, 1]))]))
            return
        note = rng.choice(self.notes)
        kind = rng.randrange(6)
        if kind < 2:
            note["messages"].append(self.say(rng.choice(["human", "human", "compass"])))
        elif kind == 2:
            note["resolved"] = not note["resolved"]
        elif kind == 3:
            note.update(confidence=rng.choice([0.5, 3, None]), confidence_at=self.moment())
        elif kind == 4 and note["messages"]:
            gone = note["messages"].pop(rng.randrange(len(note["messages"])))
            note.setdefault("removed", []).append({"author": gone["author"], "at": gone["at"]})
        else:
            note["deleted"] = True

    def post(self):
        rng = self.rng
        kind = rng.choice(["notes"] * 5 + ["draft"] * 2 + ["answer", "answer", "widget", "send", "tour",
                                                           "move-accepted", "again"])
        ids = [note["id"] for note in self.notes] + ["n1", "n9"]
        if kind == "again" and self.sent:
            return copy.deepcopy(rng.choice(self.sent[-3:]))
        if kind == "draft":
            return {"type": kind, "note": rng.choice(ids), "text": rng.choice(["", "typed", "  "]), "rev": self.next_rev()}
        if kind == "answer":
            return {"type": kind, "id": rng.choice(["q1", "q1", "q&2", "c.g1", "nope"]), "text": self.text(),
                    "choice": rng.choice(["yes", "no", "other", None, "", "never", "two words"]), "rev": self.next_rev()}
        if kind == "widget":
            record = {"type": rng.choice(["slider", "sort"]), "id": rng.choice(["s", "q1", "c.g1"]), "value": rng.random()}
            record.update(rng.choice([{}, {"picked": "yes", "text": "so"}, {"choice": "-", "text": ""}, {"picked": 5}]))
            return {"type": kind, "record": record, "rev": self.next_rev()}
        if kind == "send":
            return {"type": kind, "notes": rng.sample(ids[:2], rng.randint(0, 1)), "at": rng.choice([None, FIXED, "soon"])}
        if kind == "tour":
            return {"type": kind, "seen": True, "round": rng.randint(1, 6), "page": rng.choice(["b" * 64, "short", None])}
        if kind == "move-accepted":
            return {"type": kind, "note": rng.choice(ids), "card_id": rng.choice(["c-idea", "c-other"])}
        for _ in range(rng.randint(1, 3)):
            self.change_page()
        named = self.notes if rng.random() < 0.8 else rng.sample(self.notes, 1)
        return {"type": "notes", "notes": copy.deepcopy(named), "rev": self.next_rev()}

    def steps(self):
        found = []
        for _ in range(self.rng.randint(5, 11)):
            if self.rng.random() < 0.25:
                found.append((self.rng.choice(sorted(COMPASS)), self.rng.randrange(8)))
                continue
            sent = self.post()
            self.sent.append(sent)
            found.append(("post", sent))
        return found


def rewrite(path, change):
    """Changes the notes file as another writer does; nothing when it has no
    note."""
    body = reviewlib.read_notes(path)
    notes = [note for note in body["notes"] if isinstance(note, dict) and "id" in note] if body else []
    if notes:
        change(notes, body)
        reviewlib._write_whole(path, body)


def propose(request, path, pick):
    def change(notes, body):
        notes[pick % len(notes)]["proposal"] = {"card_id": "c-idea", "at": FIXED}
    rewrite(path, change)


def answer_note(request, path, pick):
    def change(notes, body):
        note = notes[pick % len(notes)]
        note["messages"] = [*(note.get("messages") or []), make_message("compass", f"reply {pick}", 1 + pick)]
    rewrite(path, change)


def resolve_note(request, path, pick):
    def change(notes, body):
        notes[pick % len(notes)].update(resolved=True, kind="question")
    rewrite(path, change)


def report_done(request, path, pick):
    with contextlib.suppress(reviewlib.NotesError):
        reviewlib.set_progress(request, "done", "All written")


COMPASS = {"propose": propose, "answer": answer_note, "resolve": resolve_note, "done": report_done}


def play(side, rid, steps):
    """The answers to the posts of `steps`."""
    request = request_file(side, rid)
    answers = []
    for kind, value in steps:
        if kind == "post":
            answers.append(message(side, rid, value))
        else:
            COMPASS[kind](request, reviewlib.notes_path(request, PAGE), value)
    return answers


def said(note, text, day):
    return {**note, "messages": [*note["messages"], make_message("human", text, day)]}


MINE = make_note("n1", card="Mine", quote="mine", messages=[make_message("human", "mine", 3)])
THEIRS = make_note("n1", card="Theirs", quote="theirs", messages=[make_message("human", "theirs", 2)])


def notes_post(*notes, rev=None):
    return ("post", {"type": "notes", "notes": list(notes), "rev": rev})


# name: (the notes the file holds or None, the steps, `{note id: [text]}` at the end, the statuses)
NAMED = {
    "the same save twice": (None, [notes_post(MINE, rev=1), notes_post(MINE, rev=1)], {"n1": ["mine"]}, [200, 200]),
    "a renamed note keeps its later words, draft and move": (
        [THEIRS], [notes_post(MINE, rev=1), notes_post(said(MINE, "more", 4), rev=2),
                   ("post", {"type": "draft", "note": "n1", "text": "typed", "rev": 1}),
                   ("post", {"type": "send", "notes": ["n1"], "at": FIXED}),
                   ("post", {"type": "move-accepted", "note": "n1", "card_id": "c-idea"})],
        {"n1": ["theirs"], "n2": ["mine", "more"]}, [200] * 5),
    "an older save after a newer one": (
        None, [notes_post(said(MINE, "more", 4), rev=5), notes_post(MINE, rev=4)], {"n1": ["mine", "more"]}, [200, 409]),
    "an older draft after a newer one": (
        [MINE], [("post", {"type": "draft", "note": "n1", "text": "new", "rev": 5}),
                 ("post", {"type": "draft", "note": "n1", "text": "old", "rev": 4})], {"n1": ["mine"]}, [200, 409]),
    "a save that names no note": ([MINE], [notes_post(rev=1)], {"n1": ["mine"]}, [200]),
    "what Compass resolved stays when the page saves its older copy": (
        None, [notes_post(MINE, rev=1), ("resolve", 0), ("answer", 4), notes_post(said(MINE, "more", 6), rev=2)],
        {"n1": ["mine", "reply 4", "more"]}, [200, 200]),
}


def open_reviews(open_side, project, files, page=QUESTIONS):
    """`(side, review ids)`: one review for each notes text of `files`."""
    ids = []
    for number, text in enumerate(files):
        ids.append(project.pair(number, page))
        if text is not None:
            project.put(f"{ids[-1]}.notes.{PAGE}.json", text)
    return open_side(project.folder), ids


@pytest.mark.parametrize("block", range(4))
def test_a_sequence_of_messages_leaves_the_same_file_in_both_services(request, open_side, project, block):
    """Adversarial where: a page's last copy of a note is not kept, so a field
    another writer changed is taken back; a renamed note is not followed by its
    draft or its move; a member moves, or a number or a character
    changes, when the file is written again; an older rev wins; or a message sent
    again adds its words twice."""
    # The Python service is the measure of the Rust one, and a part of the seeds shows that it takes them.
    count = 50 if request.node.callspec.params["open_side"] == "rust" else 25
    draws = [Drawing(seed) for seed in range(50 * block, 50 * block + count)]
    files = [draw.file() for draw in draws]
    sequences = [draw.steps() for draw in draws]
    side, ids = open_reviews(open_side, project, files)
    seen = compare_both(side, lambda one: {rid: [play(one, rid, steps), files_of(one, rid)]
                                      for rid, steps in zip(ids, sequences)}, [FILES])
    taken = {value["type"] for rid, steps in zip(ids, sequences)
             for value, answer in zip([v for kind, v in steps if kind == "post"], seen[rid][0]) if answer.status == 200}
    assert taken == {"notes", "draft", "answer", "widget", "send", "tour", "move-accepted"}
    assert leftovers(side) == []


def test_a_named_sequence_ends_with_the_words_it_should(open_side, project):
    """Adversarial where: both services lose or double the same words, which a
    comparison cannot see."""
    rows = list(NAMED.items())
    side, ids = open_reviews(open_side, project, [
        None if notes is None else json.dumps({"notes": notes}) for _, (notes, *_) in rows])
    seen = compare_both(side, lambda one: {rid: [play(one, rid, steps), files_of(one, rid)]
                                      for rid, (_, (_, steps, *_)) in zip(ids, rows)}, [FILES])
    for rid, (name, (_, _, wanted, statuses)) in zip(ids, rows):
        body = notes_of(side, rid)
        texts = {note["id"]: [m["text"] for m in note["messages"]] for note in body["notes"]}
        assert (texts, [answer.status for answer in seen[rid][0]]) == (wanted, statuses), name
    renamed = notes_of(side, ids[1])
    assert (renamed["drafts"], renamed["notes"][1]["anchor"]["card_id"]) == ({"n2": "typed"}, "c-idea")


def test_the_shared_merge_cases_hold_for_a_page_that_posts(open_side, project):
    """Adversarial where: the merge of the service differs on one rule from the
    one that the page and the Obsidian add-on hold: a base, a deleted message, a
    time with no zone, or the number of a renamed note."""
    cases = CASES["merge_cases"]
    side, ids = open_reviews(open_side, project, [None] * len(cases))

    def case(one):
        seen = {}
        for rid, held in zip(ids, cases):
            # The page's last copies are those of the post before, and a rename is one the service made.
            other = [{**note, "messages": [make_message("human", "of another", 9)]} for note in held["frame_base"].values()]
            path = f".compass/tmp/review/{rid}.notes.{PAGE}.json"
            one.put(path, json.dumps({"notes": other if held["id_map"] else []}))
            if held["frame_base"]:
                assert message(one, rid, notes_post(*held["frame_base"].values())[1]).status == 200, held["name"]
            one.put(path, json.dumps({"notes": held["file_before"]}))
            named = {"view": "0123456789abcdef", "loaded": held["loaded"]} if "loaded" in held else {}
            answer = message(one, rid, {**notes_post(*held["page_notes"])[1], **named})
            seen[held["name"]] = [answer.status, notes_of(one, rid)["notes"]]
        return seen

    seen = compare_both(side, case)
    assert seen == {held["name"]: [200, held["file_after"]] for held in cases}


# -- what a message may hold --------------------------------------------------

def widget(**record):
    return {"type": "widget", "record": {"type": "sort", "id": "w", **record}}


# name: (status, message); every refused one leaves the files as they are.
MESSAGES = {
    "no object": (400, ["notes"]),
    "no type": (400, {"notes": []}),
    "a type nobody knows": (400, {"type": "note", "notes": []}),
    "a rev of true": (400, {"type": "notes", "notes": [], "rev": True}),
    "a rev with a fraction": (400, {"type": "draft", "note": "n1", "text": "", "rev": 1.0}),
    "a rev below 0": (400, {"type": "answer", "id": "q1", "text": "", "rev": -1}),
    "a rev of 0": (200, {"type": "notes", "notes": [], "rev": 0}),
    "notes that are no list": (400, {"type": "notes", "notes": {"id": "n1"}}),
    "notes with things that are no note": (200, {"type": "notes", "notes": ["x", 5, {"id": 5}, {"id": ""}]}),
    "messages that are no list": (200, {"type": "notes", "notes": [{**make_note("n1"), "messages": "oops"}]}),
    "messages that are no objects": (200, {"type": "notes", "notes": [{**make_note("n1"), "messages": ["x", None, 5]}]}),
    "two different messages with no author": (200, {"type": "notes", "notes": [
        {**make_note("n1"), "messages": [{"text": "one"}, {"text": "two"}, {"text": "one"}]}]}),
    "a half character in a note": (409, {"type": "notes", "notes": [make_note("n\ud83d")]}),
    "a draft of a number": (400, {"type": "draft", "note": 5, "text": "x"}),
    "a draft with no text": (400, {"type": "draft", "note": "n1"}),
    "a half character in a draft": (409, {"type": "draft", "note": "n1", "text": "a \ud83d b"}),
    "an answer with a blank id": (400, {"type": "answer", "id": " ", "text": ""}),
    "an answer the page does not ask": (400, {"type": "answer", "id": "q9", "choice": "yes", "text": ""}),
    "an answer with no text": (400, {"type": "answer", "id": "q1", "choice": "yes"}),
    "a choice that is a number": (400, {"type": "answer", "id": "q1", "choice": 1, "text": ""}),
    "a choice the page does not offer": (400, {"type": "answer", "id": "q1", "choice": "maybe", "text": ""}),
    "a choice with a blank beside it": (400, {"type": "answer", "id": "q1", "choice": " yes", "text": ""}),
    "a choice of two words that is offered": (409, {"type": "answer", "id": "q1", "choice": "two words", "text": ""}),
    "a choice that another question offers": (200, {"type": "answer", "id": "q1", "choice": "keep", "text": ""}),
    "an answer by the id as it reads": (200, {"type": "answer", "id": "q&2", "choice": "other", "text": "so"}),
    "a widget with no record": (400, {"type": "widget"}),
    "a widget with a blank id": (400, widget(id=" ")),
    "a widget whose type is a number": (400, widget(type=5)),
    "a widget with quotes and commas in its id": (200, widget(id='a","b\u00e9')),
    "a widget whose pick is an answer": (200, widget(id="q1", picked="no", text="so")),
    "a widget whose pick is no choice": (400, widget(id="q1", picked="maybe", text="so")),
    "a widget with a pick and no text": (200, widget(id="q1", picked="yes")),
    "a send of a note nobody saved": (409, {"type": "send", "notes": ["n1", "n9"]}),
    "a send that names no list": (400, {"type": "send", "notes": "n1"}),
    "a send that names a number": (400, {"type": "send", "notes": ["n1", 5]}),
    "a send with a time of a number": (400, {"type": "send", "notes": [], "at": 5}),
    "a send of nothing": (200, {"type": "send", "notes": []}),
    "a send at a time with a Z": (200, {"type": "send", "notes": ["n1"], "at": "2026-01-20T10:00:00.5Z"}),
    "a send at a date alone": (200, {"type": "send", "notes": ["n1"], "at": "2026-01-20"}),
    "a send at no month": (200, {"type": "send", "notes": ["n1"], "at": "2026-13-20T10:00:00Z"}),
    "a send at an empty time": (200, {"type": "send", "notes": ["n1"], "at": ""}),
    "a tour not seen": (400, {"type": "tour", "seen": 1, "round": 1}),
    "a tour round of 0": (400, {"type": "tour", "seen": True, "round": 0}),
    "a tour round of true": (400, {"type": "tour", "seen": True, "round": True}),
    "a tour round of 1": (200, {"type": "tour", "seen": True, "round": 1}),
    "a move of a note that is not there": (409, {"type": "move-accepted", "note": "n9", "card_id": "c"}),
    "a move to no card": (400, {"type": "move-accepted", "note": "n1", "card_id": ""}),
}


def test_a_message_of_each_shape_is_saved_whole_or_refused_with_no_file_changed(open_side, project):
    """Adversarial where: a value of the wrong type is taken for another one, or
    ends in a 500; a refused message is stored in part; one odd entry among the
    notes costs the others; or the bar is given other words."""
    side, ids = open_reviews(open_side, project, [json.dumps({"notes": [make_note("n1")]})] * len(MESSAGES))
    before = {rid: files_of(side, rid) for rid in ids}
    seen = compare_both(side, lambda one: {name: [message(one, rid, body), files_of(one, rid)]
                                      for rid, (name, (_, body)) in zip(ids, MESSAGES.items())}, [FILES])
    assert {name: held[0].status for name, held in seen.items()} == {n: status for n, (status, _) in MESSAGES.items()}
    wrote = [name for rid, (name, (answer, after)) in zip(ids, seen.items())
             if answer.status != 200 and after != before[rid]]
    assert wrote == []


NOTE_BYTES = json.dumps({"type": "notes", "notes": [make_note("n1")]}).encode()
# name: the bytes of a body, each of which holds what its route takes but for one fault
BODIES = {
    "nothing": lambda good: b"",
    "a text that ends early": lambda good: good[:-1],
    "a second value": lambda good: good + b"{}",
    "a byte order mark": lambda good: b"\xef\xbb\xbf" + good,
    "a byte that is not UTF-8": lambda good: good[:-1] + b', "x": "\xff"}',
    "NaN": lambda good: good[:-1] + b', "x": NaN}',
    "Infinity deep inside": lambda good: good[:-1] + b', "x": [{"y": [-Infinity]}]}',
    "a control character in a text": lambda good: good[:-1] + b', "x": "a\nb"}',
    "a comma at the end": lambda good: good[:-1] + b",}",
    "a hundred thousand lists": lambda good: b"[" * 100_000 + b"]" * 100_000,
}


def test_a_body_that_is_no_json_is_refused_by_every_route(open_side, project):
    """Adversarial where: a reader takes what is not JSON and stores it, `NaN`
    reaches a file that no other program can then read, or a body of many open
    lists ends the process and every project with it."""
    rid = project.pair(0, QUESTIONS)
    reading = project.pair(1, read_only=True)
    base = hashlib.sha256(b"# Record\n").hexdigest()
    routes = {
        "message": (rid, NOTE_BYTES), "done": (rid, b'{ }'), "close": (reading, b'{ }'),
        "verdict": (rid, b'{"document": 0, "verdict": "approved"}'),
        "record": (rid, json.dumps({"document": 0, "text": "new", "base": base}).encode()),
    }
    side = open_side(project.folder)
    before = side.review_files(), read_folder(side)

    def case(one):
        seen = {}
        for route, (review, good) in routes.items():
            path = one.page(review, PAGE, "/message") if route == "message" else one.bar(review, f"/{route}")
            for name, build in BODIES.items():
                seen[f"{route}: {name}"] = one.ask("POST", path, build(good))
        return seen

    seen = compare_both(side, case)
    assert {name: answer.status for name, answer in seen.items()} == dict.fromkeys(seen, 400)
    assert (side.review_files(), read_folder(side)) == before


def test_a_body_is_taken_up_to_the_limit_of_its_route(open_side, project):
    """Adversarial where: a page's 4 MB of notes meet the 1 MB of the bar's
    posts, a limit is off by one, or a post that gives no length is waited for."""
    numbers = {"message": 0, "record": 1, "verdict": 2, "done": 3}
    ids = {route: project.pair(number) for route, number in numbers.items()}
    base = hashlib.sha256(b"# Record\n").hexdigest()
    bodies = {
        "message": (4 * MB, lambda text: {"type": "notes", "notes": [make_note("n1", quote=text)]}),
        "record": (4 * MB, lambda text: {"document": 0, "text": f"# {text}", "base": base}),
        "verdict": (MB, lambda text: {"document": 0, "verdict": "changes", "note": f"x{text}"}),
        "done": (MB, None),
    }
    side = open_side(project.folder)
    before = side.review_files(), read_folder(side)

    def path(one, route):
        return one.page(ids[route], PAGE, "/message") if route == "message" else one.bar(ids[route], f"/{route}")

    def fill(route, size):
        make = bodies[route][1]
        if make is None:
            return b"{" + b" " * (size - 2) + b"}"
        return json.dumps(make("a" * (size - len(json.dumps(make("")))))).encode()

    refused = {}
    for route, (limit, _) in bodies.items():
        over = fill(route, limit + 1)
        assert len(over) == limit + 1
        refused[route] = [side.ask("POST", path(side, route), over),
                          side.ask("POST", path(side, route), headers={"Content-Length": None})]
    assert {route: [answer.status for answer in held] for route, held in refused.items()} == dict.fromkeys(
        bodies, [413, 411])
    assert all(words(answer).strip() for held in refused.values() for answer in held), "a refusal says nothing"
    assert (side.review_files(), read_folder(side)) == before

    seen = compare_both(side, lambda one: [
        {route: one.ask("POST", path(one, route), fill(route, limit)) for route, (limit, _) in bodies.items()},
        one.review_files(), read_folder(one)], [FILES])
    assert {route: answer.status for route, answer in seen[0].items()} == dict.fromkeys(bodies, 200)


# -- the review a post is for -------------------------------------------------

def add_state(project, state, number):
    """The review `number` in `state`; its id."""
    fields = {"read_only": True} if state.startswith("to read") else {}
    if state == "answered for good":
        fields["revisable"] = False
    rid = project.pair(number, QUESTIONS if "question" in state else "<p>none</p>", **fields)
    if state in ("closed", "to read, closed"):
        project.put(f"{rid}.closed")
    elif state in ("approved", "answered for good"):
        project.put(f"{rid}.verdict.json", {"id": rid, "verdict": "approved", "files": [], "at": f"{NOW.astimezone().isoformat()}"})
    elif state == "approved two days ago":
        project.put(f"{rid}.verdict.json", {"id": rid, "verdict": "approved", "files": [],
                                            "at": f"{(NOW - datetime.timedelta(days=2)).astimezone().isoformat()}"})
        project.put(f"{rid}.verdict.taken")
    elif state in ("sent", "sent and taken", "sent and done"):
        project.put(f"{rid}.send.1.json", {"id": rid, "n": 1, "index": PAGE, "file": f"specs/d{number}.html", "at": FIXED})
        if state != "sent":
            project.put(f"{rid}.send.1.taken")
        if state == "sent and done":
            project.put_notes(rid, [], status={"state": "done", "text": "", "after_send": 1})
    elif state == "a question answered":
        answers = {key: {"choice": "yes", "text": ""} for key in ("q1", "q&2", "c.g1")}
        project.put_notes(rid, [], answers=answers)
    elif state == "the record moved":
        project.put(f"{rid}.moved.0")
    elif state == "sent again later":
        project.request(number + 1000, [f"specs/d{number}.md", f"specs/d{number}.html"], revisable=True)
    elif state == "gone":
        project.put(f"{rid}.request.json", "{}")
    return rid


ROUTES = ("message", "send", "approve", "ask for changes", "done", "close", "load", "save")
# The status each route gives for a review in each state, in the order of `ROUTES`.
STATES = {
    "open": (200, 200, 200, 200, 200, 409, 200, 200),
    "a question open": (200, 200, 409, 200, 409, 409, 200, 200),
    "a question answered": (200, 200, 200, 200, 200, 409, 200, 200),
    "approved": (200, 200, 409, 200, 200, 409, 200, 200),
    "answered for good": (410, 410, 410, 410, 410, 410, 200, 410),
    "approved two days ago": (410, 410, 410, 410, 410, 410, 200, 410),
    "closed": (410, 410, 410, 410, 410, 410, 200, 410),
    "sent": (200, 200, 200, 200, 409, 409, 200, 409),
    "sent and taken": (200, 200, 200, 200, 409, 409, 200, 409),
    "sent and done": (200, 200, 200, 200, 200, 409, 200, 200),
    "the record moved": (200, 200, 409, 409, 200, 409, 200, 200),
    "sent again later": (200, 200, 200, 200, 200, 409, 200, 200),
    "to read": (409, 409, 409, 409, 409, 200, 200, 409),
    "to read, closed": (410, 410, 410, 410, 410, 410, 200, 410),
    "gone": (404, 404, 404, 404, 404, 404, 404, 404),
}


def ask_route(side, route, rid):
    if route == "message":
        return message(side, rid, {"type": "notes", "notes": [make_note("n1")], "rev": 1})
    if route == "send":
        return message(side, rid, {"type": "send", "notes": [], "at": FIXED})
    if route == "load":
        return side.ask("GET", side.bar(rid, "/record?document=0"))
    if route == "save":
        return post(side, rid, "record", {"document": 0, "text": "new\n", "base": hashlib.sha256(b"# Record\n").hexdigest()})
    if route in ("done", "close"):
        return post(side, rid, route, {})
    word = "approved" if route == "approve" else "changes"
    return post(side, rid, "verdict", {"document": 0, "verdict": word, "note": "why"})


def test_each_route_takes_or_refuses_a_review_by_its_state(open_side, tmp_path):
    """Adversarial where: a write lands in a review that is over, a Finish or an
    approval passes an open question, a record changes while Compass reads it, a
    page to read takes an answer, or a refusal writes a file all the same."""
    statuses, wrote = {}, []
    for state in STATES:
        project = make_project(tmp_path / re.sub(r"\W", "-", state))
        ids = [add_state(project, state, number) for number in range(len(ROUTES))]
        side = open_side(project.folder)
        before = [[files_of(side, rid), record_of(side, number).read_bytes()] for number, rid in enumerate(ids)]
        seen = compare_both(side, lambda one: [
            [ask_route(one, route, rid), files_of(one, rid), record_of(one, number).read_bytes().decode("ascii")]
            for number, (route, rid) in enumerate(zip(ROUTES, ids))], [FILES])
        statuses[state] = tuple(answer.status for answer, *_ in seen)
        wrote += [(state, route) for route, (answer, files, record), old in zip(ROUTES, seen, before)
                  if answer.status != 200 and [files, record.encode("ascii")] != old]
        assert leftovers(side) == [], state
    assert statuses == STATES
    assert wrote == []


def test_a_message_goes_to_the_page_its_address_names(open_side, project):
    """Adversarial where: a position is read as a text and names a file of its
    own, a post to a record or past the last document makes a notes file, or the
    second page's note lands with the first page."""
    names = [project.page(name, text="<p>x</p>") for name in ("a.html", "b.md", "C.HTML")]
    rid = project.request(1, names, revisable=True)
    other = project.pair(2)
    project.put(f"{project.name(3)}.request.json", {"id": other, "files": [{"file": names[0]}], "surface": "web"})
    rows = {"0": 200, "2": 200, "02": 200, "1": 404, "3": 404, "0000002": 400, "x": 400, "-1": 400, "\u0662": 400}
    side = open_side(project.folder)

    def case(one):
        seen = {f"position {index}": one.ask("POST", one.page(rid, quote(index), "/message"), NOTE_BYTES)
                for index in rows}
        seen["the id of another review inside"] = message(one, project.name(3), {"type": "notes", "notes": []}, 0)
        seen["nobody"] = message(one, "nobody", {"type": "notes", "notes": []})
        return [seen, one.review_files()]

    seen, files = compare_both(side, case, [FILES])
    statuses = {name: answer.status for name, answer in seen.items()}
    assert statuses == {**{f"position {index}": status for index, status in rows.items()},
                        "the id of another review inside": 404, "nobody": 404}
    assert sorted(name for name in files if ".notes." in name) == [f"{rid}.notes.0.json", f"{rid}.notes.2.json"]


# -- a verdict and a Finish ---------------------------------------------------

def verdict(document, word, note=""):
    return ("verdict", {"document": document, "verdict": word, "note": note})


DONE = ("done", {})
# name: (documents, files beside the request, posts, the statuses)
ANSWERS = {
    "one document": (["a.md"], {}, [verdict(0, "approved")], [200]),
    "one document, changed twice": (
        ["a.md"], {}, [verdict(0, "changes", "  why \n"), verdict(0, "approved"), verdict(0, "changes", "no")], [200] * 3),
    "a record and its page": (["a.md", "a.html"], {}, [verdict(1, "changes", "caf\u00e9 \U0001f33f")], [200]),
    "the documents of three, one at a time": (
        ["a.md", "b.md", "c.html"], {}, [verdict(1, "approved", " fine "), verdict(0, "changes", "x"), verdict(2, "approved")],
        [200] * 3),
    "a Finish answers what is open and revises what asked for changes": (
        ["a.md", "b.md", "b.html", "c.md"], {}, [verdict(1, "changes", "x"), verdict(3, "approved"), DONE, DONE], [200, 200, 200, 410]),
    "a Finish of one document": (["a.md"], {}, [DONE], [200]),
    "a Finish of one document that asked for changes": (["a.md"], {}, [verdict(0, "changes", "x"), DONE], [200, 200]),
    "the same word twice": (["a.md", "a.html"], {}, [verdict(0, "approved"), verdict(1, "approved")], [200, 409]),
    "names that differ in the case of their ends": (["a.MD", "a.HTML", "b.x.md"], {}, [verdict(0, "approved")], [200]),
    "an answer file that is not whole is left as it is": (
        ["a.md", "b.md"], {"verdict.0.json": "{", "verdict.json": ""}, [verdict(0, "approved"), DONE], [409, 410]),
    "a revision takes the number after the highest there is": (
        ["a.md"], {"revision.0.7.json": "{", "revision.1.9.json": "{"},
        [verdict(0, "changes", "x"), verdict(0, "approved")], [200, 200]),
    "a word that is no verdict": (["a.md"], {}, [verdict(0, "approve"), verdict(0, None), verdict(0, ["approved"])], [400] * 3),
    "changes with no note": (
        ["a.md"], {}, [verdict(0, "changes"), verdict(0, "changes", None), verdict(0, "changes", " \u00a0\u3000\x1f")], [400] * 3),
    "a note that is no text": (["a.md"], {}, [verdict(0, "approved", 5)], [400]),
    "a half character in a note": (["a.md"], {}, [verdict(0, "approved", "\ud83d")], [400]),
    "no document": (["a.md"], {}, [verdict(True, "approved"), verdict("0", "approved"), verdict(0.0, "approved"),
                                   verdict(1, "approved"), verdict(-1, "approved")], [400, 400, 400, 404, 404]),
    "a member nobody knows": (["a.md"], {}, [("verdict", {"document": 0, "verdict": "approved", "path": "a.md"}),
                                             ("done", {"document": 0}), ("done", [])], [400] * 3),
}


def test_a_verdict_and_a_finish_write_one_answer_for_each_document(open_side, project):
    """Adversarial where: an answer file is replaced, a revision takes a number
    that is in use, a record is answered without its page, a note loses its ends
    or keeps them, a Finish answers what was approved a second time, or the word
    the human gave last is not the one that counts."""
    ids = []
    for number, (documents, files, _, _) in enumerate(ANSWERS.values()):
        names = [project.page(f"{number}{name}", text="x") for name in documents]
        ids.append(project.request(number, names, revisable=True))
        for suffix, text in files.items():
            project.put(f"{ids[-1]}.{suffix}", text)
    side = open_side(project.folder)

    def case(one):
        return {name: [[post(one, rid, tail, body) for tail, body in posts], files_of(one, rid)]
                for rid, (name, (_, _, posts, _)) in zip(ids, ANSWERS.items())}

    seen = compare_both(side, case, [FILES])
    assert {name: [answer.status for answer in held[0]] for name, held in seen.items()} == {
        name: statuses for name, (*_, statuses) in ANSWERS.items()}
    path = request_file(side, ids[1])
    assert reviewlib.current_verdicts(path, reviewlib.read_json(path)) == {0: "changes"}
    assert leftovers(side) == []


# -- the record ---------------------------------------------------------------

CRLF = "---\r\ntitle: caf\u00e9\r\n---\r\n\r\none\r\n".encode("utf-8")
LOADS = {
    "a record": ("/record?document=0", CRLF, 200),
    "the record of a page": ("/record?document=1", CRLF, 200),
    "a byte order mark": ("/record?document=0", b"\xef\xbb\xbfx\0\n", 200),
    "a position with zeros": ("/record?document=000001", CRLF, 200),
    "a position in escapes": ("/record?document=%30", CRLF, 200),
    "not UTF-8": ("/record?document=0", b"caf\xe9\n", 422),
    "half a character, as UTF-8 may not hold it": ("/record?document=0", b"\xed\xa0\xbd\n", 422),
    "no record beside the page": ("/record?document=1", None, 404),
    "past the last": ("/record?document=2", CRLF, 404),
    "seven digits": ("/record?document=0000000", CRLF, 400),
    "no position": ("/record", CRLF, 400),
    "an empty position": ("/record?document=", CRLF, 400),
    "two positions": ("/record?document=0&document=0", CRLF, 400),
    "a path beside it": ("/record?document=0&path=x", CRLF, 400),
}


def test_a_record_is_loaded_as_its_bytes_are(open_side, project):
    """Adversarial where: a line end is changed on the way to the page, so the
    hash is not the one of the text shown; bytes that are no text are shown
    repaired, and a save then writes the repair; or a query names a file."""
    ids = []
    for number, (_, data, _) in enumerate(LOADS.values()):
        ids.append(project.pair(number))
        record = project.vault / "specs" / f"d{number}.md"
        record.unlink() if data is None else record.write_bytes(data)
    side = open_side(project.folder)
    before = side.review_files()
    seen = compare_both(side, lambda one: {name: one.ask("GET", one.bar(rid, tail))
                                      for rid, (name, (tail, _, _)) in zip(ids, LOADS.items())})
    assert {name: answer.status for name, answer in seen.items()} == {n: status for n, (*_, status) in LOADS.items()}
    assert json.loads(seen["a record"].body) == {"type": "record", "document": 0, "text": CRLF.decode("utf-8"),
                                                 "hash": hashlib.sha256(CRLF).hexdigest()}
    assert side.review_files() == before


OLD = b"# Old\n\nthe older words of a longer record\n"
OLD_HASH = hashlib.sha256(OLD).hexdigest()
NEW = "# New\r\ncaf\u00e9 \U0001f33f\n"
SAVES = {
    # name: (members beside the good ones, status)
    "a save": ({}, 200),
    "a save through the page": ({"document": 1}, 200),
    "a stale base": ({"base": hashlib.sha256(b"older").hexdigest()}, 409),
    "a base in capitals": ({"base": OLD_HASH.upper()}, 409),
    "an empty base": ({"base": ""}, 409),
    "a base outside ASCII": ({"base": "\u00e9"}, 400),
    "a base of a number": ({"base": 5}, 400),
    "an empty text": ({"text": ""}, 400),
    "a text of blanks": ({"text": " \u3000\x1c\r\n"}, 400),
    "a text of null": ({"text": None}, 400),
    "half a character": ({"text": "a \ud83d"}, 400),
    "a document of true": ({"document": True}, 400),
    "a document past the last": ({"document": 2}, 404),
    "a path beside it": ({"path": "x.md"}, 400),
}


def test_a_record_save_replaces_the_record_or_changes_nothing(open_side, project):
    """Adversarial where: an edit made elsewhere is written over, a text is
    stored with other line ends, a record is emptied, a second name of the file
    keeps the old text, or a stray file stays beside the record."""
    ids = [project.pair(number, record=OLD.decode("ascii")) for number in range(len(SAVES) + 2)]
    side = open_side(project.folder)

    def case(one):
        seen = {}
        good = {"document": 0, "text": NEW, "base": OLD_HASH}
        for rid, (name, (change, _)) in zip(ids, SAVES.items()):
            seen[name] = post(one, rid, "record", {**good, **change})
        twin = record_of(one, len(SAVES)).with_name("twin.md")
        os.link(record_of(one, len(SAVES)), twin)
        seen["two names"] = post(one, ids[-2], "record", good)
        record_of(one, len(SAVES) + 1).unlink()
        seen["no record"] = post(one, ids[-1], "record", good)
        return [seen, read_folder(one), one.review_files()]

    seen, documents, _ = compare_both(side, case, [FILES])
    wanted = {**{name: status for name, (_, status) in SAVES.items()}, "two names": 200, "no record": 404}
    assert {name: answer.status for name, answer in seen.items()} == wanted
    new = NEW.encode("utf-8")
    assert json.loads(seen["a save"].body)["hash"] == hashlib.sha256(new).hexdigest()
    held = {name: documents[f"d{number}.md"].encode("latin-1") for number, name in enumerate(SAVES)}
    assert held == {name: new if status == 200 else OLD for name, (_, status) in SAVES.items()}
    assert documents["twin.md"].encode("latin-1") == new
    assert leftovers(side) == []


# -- turns --------------------------------------------------------------------

EVERY_KIND = {
    "notes": {"type": "notes", "notes": [make_note("n3"), make_note("n1", resolved=True)], "rev": 1},
    "draft": {"type": "draft", "note": "n1", "text": "typed"},
    "answer": {"type": "answer", "id": "q1", "choice": "yes", "text": ""},
    "widget": widget(),
    "tour": {"type": "tour", "seen": True, "round": 2},
    "move-accepted": {"type": "move-accepted", "note": "n1", "card_id": "c-idea"},
    "send": {"type": "send", "notes": ["n1"], "at": FIXED},
}
NOTES_LOCK = f"notes.{PAGE}.json"
# (what is sent, the lock another process holds, the locks the service holds meanwhile)
TURNS = [
    *((kind, "answer", []) for kind in (*EVERY_KIND, "verdict", "done", "record")),
    *((kind, NOTES_LOCK, ["answer"]) for kind in EVERY_KIND),
    ("send", "send", ["answer", NOTES_LOCK]),
]


def act(side, rid, kind):
    if kind in EVERY_KIND:
        return message(side, rid, EVERY_KIND[kind])
    return ask_route(side, {"verdict": "approve", "done": "done", "record": "save"}[kind], rid)


def open_kinds(open_side, project, count, question=False):
    """`(side, review ids)` of reviews that each take every kind of post."""
    ids = []
    for number in range(count):
        ids.append(project.pair(number, QUESTIONS))
        project.put_notes(ids[-1], [make_note("n1")],
                          answers={key: {"choice": "yes", "text": ""} for key in ("q1", "q&2", "c.g1")})
    return open_side(project.folder), ids


def lock_of(side, rid, name):
    return reviewlib.review_dir(side.vault) / f"{rid}.{name}.lock"


def test_a_post_and_the_command_line_wait_for_each_others_turn(open_side, project):
    """Adversarial where: a post writes while `compass review --reply` holds the
    file, or while a Finish of another process decides; the turns are taken in
    another order, so two writers wait for each other for ever; a turn has
    another name than Python's; or one is not given back."""
    side, ids = open_kinds(open_side, project, len(TURNS))
    rows = list(zip(ids, TURNS))
    for some in (rows[at:at + 6] for at in range(0, len(rows), 6)):
        before = {rid: (files_of(side, rid), record_of(side, ids.index(rid)).read_bytes()) for rid, _ in some}
        for rid, (_, held, _) in some:
            lock_of(side, rid, held).write_bytes(b"")
        posts = {rid: start(lambda rid=rid, kind=kind: act(side, rid, kind)) for rid, (kind, _, _) in some}
        for rid, (kind, held, wanted) in some:
            assert wait_until(lambda: all(lock_of(side, rid, name).exists() for name in wanted), 5), (kind, held, wanted)
        waiting = {}
        for rid, (_, _, wanted) in some:
            if "answer" in wanted:
                def take(rid=rid):
                    with reviewlib.while_open(request_file(side, rid)):
                        return time.monotonic()
                waiting[rid] = start(take)
        time.sleep(0.5)
        for rid, (kind, held, _) in some:
            assert posts[rid].result is None and posts[rid].error is None, (kind, held, "did not wait", posts[rid].result)
            files = {name: data for name, data in files_of(side, rid).items() if not name.endswith(".lock")}
            assert (files, record_of(side, ids.index(rid)).read_bytes()) == before[rid], (kind, held)
        assert not [rid for rid, one in waiting.items() if one.result], "reviewlib did not wait for the service"
        for rid, (_, held, _) in some:
            lock_of(side, rid, held).unlink()
        assert {kind: posts[rid].join().status for rid, (kind, _, _) in some} == {kind: 200 for _, (kind, _, _) in some}
        assert all(one.join() for one in waiting.values())
    assert leftovers(side) == []


def test_a_dead_writers_turn_is_taken_over_once_it_is_30_s_old(open_side, project):
    """Adversarial where: a lock that a killed process left holds up every later
    post, or a living writer's turn is taken from it before its time."""
    side, ids = open_kinds(open_side, project, 6)
    rows = [(name, age) for name in ("answer", NOTES_LOCK, "send") for age in (31, 27)]
    moment = time.time()
    for rid, (name, age) in zip(ids, rows):
        lock_of(side, rid, name).write_bytes(b"")
        os.utime(lock_of(side, rid, name), (moment - age, moment - age))

    def send(rid):
        answer = message(side, rid, EVERY_KIND["send"])
        return answer.status, time.time() - moment

    found = dict(zip(rows, together([lambda rid=rid: send(rid) for rid in ids])))
    late = {row: seconds for row, (_, seconds) in found.items() if not (seconds < 2 if row[1] == 31 else 2.5 < seconds < 9)}
    assert ({status for status, _ in found.values()}, late) == ({200}, {})
    assert leftovers(side) == []


def send_patiently(side, path, body, seconds):
    """`(status, words)` of a post whose answer may take `seconds`."""
    connection = http.client.HTTPConnection("127.0.0.1", side.port, timeout=seconds)
    try:
        connection.request("POST", path, json.dumps(body), {"Origin": f"http://127.0.0.1:{side.port}",
                                                            "Content-Type": "application/json"})
        reply = connection.getresponse()
        return reply.status, json.loads(reply.read())["error"]
    finally:
        connection.close()


def test_a_turn_that_never_comes_ends_in_a_503_that_names_the_file(open_side, project):
    """Adversarial where: a post waits for ever and the page never learns that
    its note is not saved, or it gives up its wait and writes without the turn.
    The held locks carry a later time, so that they do not grow old. The Python
    service waits 1 s here, the Rust one its 30 s."""
    side, ids = open_kinds(open_side, project, 5)
    rows = [("send", "answer"), ("send", NOTES_LOCK), ("send", "send"), ("verdict", "answer"), ("record", "answer")]
    before = side.review_files(), read_folder(side)
    later = time.time() + 600
    for rid, (_, name) in zip(ids, rows):
        lock_of(side, rid, name).write_bytes(b"")
        os.utime(lock_of(side, rid, name), (later, later))
    bodies = {"verdict": {"document": 0, "verdict": "approved"},
              "record": {"document": 0, "text": "new", "base": hashlib.sha256(b"# Record\n").hexdigest()}}

    def send(rid, kind):
        path = side.page(rid, PAGE, "/message") if kind == "send" else side.bar(rid, f"/{kind}")
        return send_patiently(side, path, bodies.get(kind, EVERY_KIND["send"]), 40)

    shorter = mock.patch.object(reviewlib, "LOCK_SECONDS", 1) if side.name == "python" else contextlib.nullcontext()
    began = time.monotonic()
    with shorter:
        found = together([lambda rid=rid, kind=kind: send(rid, kind) for rid, (kind, _) in zip(ids, rows)], 45)
    assert found == [(503, f"{rid}.{name} is being written by another process") for rid, (_, name) in zip(ids, rows)]
    assert time.monotonic() - began > (28 if side.name == "rust" else 0.9)
    for rid, (_, name) in zip(ids, rows):
        lock_of(side, rid, name).unlink()  # the other writer still held it
    assert (side.review_files(), read_folder(side)) == before


# -- many writers at once -----------------------------------------------------

REPLY = """
import pathlib, sys, time
sys.path.insert(0, sys.argv[1])
import reviewlib
go = pathlib.Path(sys.argv[3])
print("ready", flush=True)
while not go.exists():
    time.sleep(0.005)
reviewlib.reply(pathlib.Path(sys.argv[2]), "n1", sys.argv[4])
"""


def test_posts_and_replies_of_other_processes_on_one_file_lose_no_message(open_side, project, tmp_path):
    """Adversarial where: the service's turn is known to its own threads alone, so
    a reply of the command line and a post both start from the same file and the
    later one drops the other's words."""
    side, (rid,) = open_reviews(open_side, project, [json.dumps({"notes": [make_note("n1")]})])
    go = tmp_path / "go"
    replies = [subprocess.Popen([sys.executable, "-c", REPLY, os.path.dirname(reviewlib.__file__),
                                 str(request_file(side, rid)), str(go), f"reply {number}"], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
               for number in range(CLIENTS)]
    try:
        for one in replies:
            assert one.stdout.readline().strip() == b"ready"
        note = make_note("n1")

        def send(number):
            go.touch()
            return message(side, rid, notes_post(said(note, f"page {number}", 2 + number))[1]).status

        statuses = together([lambda number=number: send(number) for number in range(CLIENTS)])
        faults = [one.communicate(timeout=40)[1] for one in replies]
    finally:
        for one in replies:
            one.kill()
    assert (statuses, [one.returncode for one in replies]) == ([200] * CLIENTS, [0] * CLIENTS), faults
    texts = [m["text"] for m in notes_of(side, rid)["notes"][0]["messages"]]
    assert sorted(texts) == sorted(["words of n1", *(f"{who} {n}" for who in ("page", "reply") for n in range(CLIENTS))])
    assert leftovers(side) == []


def race_notes(side, rid):
    """Pages that number their first notes alike."""
    statuses = together([lambda n=n: message(side, rid, notes_post(
        make_note("n1", quote=f"q{n}", messages=[make_message("human", f"page {n}", 2 + n)]))[1]).status for n in range(8)])
    texts = [m["text"] for note in notes_of(side, rid)["notes"] for m in note["messages"]]
    assert (statuses, sorted(texts)) == ([200] * 8, sorted(["words of n1", *(f"page {n}" for n in range(8))]))


def race_sends(side, rid):
    """Pages that send beside a writer that takes no turn."""
    stop = threading.Event()
    review = reviewlib.review_dir(side.vault)
    made = {}

    def write_beside():
        for number in range(1, 400):
            if stop.is_set():
                return
            with contextlib.suppress(FileExistsError):
                with open(review / f"{rid}.send.{number}.json", "xb") as out:
                    out.write(b'{"another": "writer"}')
                made[number] = True
                time.sleep(0.002)

    beside = start(write_beside)
    statuses = together([lambda n=n: message(side, rid, {**EVERY_KIND["send"], "at": f"2026-01-20T10:00:0{n}Z"}).status
                         for n in range(6)])
    stop.set()
    beside.join()
    sends = {path.name.split(".")[2]: json.loads(path.read_text(encoding="utf-8")) for path in review.glob(f"{rid}.send.*.json")}
    lost = [number for number in made if sends[str(number)] != {"another": "writer"}]
    ours = [body["at"] for number, body in sends.items() if "at" in body and body["n"] == int(number)]
    assert (statuses, lost, sorted(ours)) == ([200] * 6, [], [f"2026-01-20T10:00:0{n}Z" for n in range(6)])


def race_verdicts(side, rid):
    statuses = together([lambda n=n: post(side, rid, "verdict", {"document": n % 2, "verdict": "approved"}).status
                         for n in range(4)])
    answers = [name for name in files_of(side, rid) if ".verdict." in name or ".revision." in name]
    assert (sorted(statuses), answers) == ([200, 409, 409, 409], [f"{rid}.verdict.json"])


def race_finish(side, rid):
    """A Finish beside notes: a note is saved before the review is over, or its
    page is told that it is not."""
    calls = [lambda n=n: message(side, rid, notes_post(make_note(f"n{n + 2}"))[1]).status for n in range(6)]
    done, *statuses = together([lambda: post(side, rid, "done", {}).status, *calls])
    held = {note["id"] for note in notes_of(side, rid)["notes"]} - {"n1"}
    assert set(statuses) <= {200, 410}
    assert (done, held) == (200, {f"n{n + 2}" for n, status in enumerate(statuses) if status == 200})


def race_saves(side, rid, other):
    """Two reviews that name one record by two names of its file."""
    base = hashlib.sha256(b"# Record\n").hexdigest()
    texts = [f"saved by {n}\n" for n in range(4)]
    statuses = together([lambda n=n: post(side, (rid, other)[n % 2], "record",
                                          {"document": 0, "text": texts[n], "base": base}).status for n in range(4)])
    assert sorted(statuses) == [200, 409, 409, 409]
    return texts[statuses.index(200)].encode()


def test_writers_at_one_moment_leave_every_word_and_one_winner(open_side, project):
    """Adversarial where: the check and the write are two steps, so two verdicts,
    or two saves from one base, both win; a send replaces one that another
    program wrote under the number it chose; or a note is answered as saved in a
    review that a Finish closed without it."""
    rounds = 3
    side, ids = open_kinds(open_side, project, 6 * rounds)
    for at in range(0, len(ids), 6):
        notes, sends, verdicts, finish, first, second = ids[at:at + 6]
        race_notes(side, notes)
        race_sends(side, sends)
        race_verdicts(side, verdicts)
        record_of(side, at + 3).with_suffix(".html").write_text("<p>none</p>", encoding="utf-8")
        race_finish(side, finish)
        one, two = record_of(side, at + 4), record_of(side, at + 5)
        two.unlink()
        os.link(one, two)
        winner = race_saves(side, first, second)
        assert (one.read_bytes(), two.read_bytes()) == (winner, winner)
    assert leftovers(side) == []


# -- a file that cannot be read or written ------------------------------------

def test_a_torn_notes_file_is_waited_for_and_never_taken_as_an_empty_one(open_side, project):
    """Adversarial where: a file that another writer has not finished is read as
    no notes, and the page's own few replace everything the human wrote."""
    texts = {**{f"{kind}, torn": TORN_TEXT for kind in EVERY_KIND}, "notes, empty": "", "notes, no list": '{"notes": {}}',
             "notes, a list": "[]", "notes, whole after a while": TORN_TEXT}
    side, ids = open_reviews(open_side, project, texts.values())
    whole = json.dumps({"notes": [make_note("n1")], "draft": "from the other writer"}).encode()

    def case(one):
        def finish():
            time.sleep(0.3)
            path = f".compass/tmp/review/{ids[-1]}.notes.{PAGE}.json"
            staged = one.put(f"{path}.other", whole)
            reviewserve.retry_while_open(lambda: os.replace(staged, one.folder / path))

        calls = [lambda rid=rid, name=name: message(one, rid, EVERY_KIND[name.split(",")[0]])
                 for rid, name in zip(ids, texts)]
        # At most as many at once as one project's posts may be at work.
        answers = [*together(calls[:5]), *together([*calls[5:], finish])[:-1]]
        return [dict(zip(texts, answers)), one.review_files()]

    seen, files = compare_both(side, case, [FILES])
    assert {name: answer.status for name, answer in seen.items()} == {**dict.fromkeys(texts, 409), "widget, torn": 400,
                                                                      "notes, whole after a while": 200}
    for rid, (name, text) in list(zip(ids, texts.items()))[:-1]:
        assert files[f"{rid}.notes.{PAGE}.json"] == text.encode(), name
        assert f"{rid}.send.1.json" not in files
    body = notes_of(side, ids[-1])
    assert ([note["id"] for note in body["notes"]], body["draft"]) == (["n1", "n3"], "from the other writer")


@contextlib.contextmanager
def held_open(path, seconds):
    """Another program reads `path` and keeps it open for `seconds`."""
    ready = threading.Event()

    def hold():
        with open(path, "rb"):
            ready.set()
            time.sleep(seconds)

    holder = start(hold)
    ready.wait(5)
    yield
    holder.join()


def test_a_file_that_cannot_be_replaced_keeps_what_it_holds(open_side, project):
    """Adversarial where: a write over a file that a reader holds fails at once,
    is answered as saved though it was not, or leaves its draft or its lock
    behind; or a record that may not be written is written all the same."""
    ids = [project.pair(number, record=OLD.decode("ascii")) for number in range(5)]
    for rid in ids:
        project.put_notes(rid, [make_note("n1")])
    side = open_side(project.folder)
    save = {"document": 0, "text": NEW, "base": OLD_HASH}

    def case(one):
        seen = {}
        notes = [reviewlib.notes_path(request_file(one, rid), PAGE) for rid in ids]
        with held_open(notes[0], 0.3):
            seen["held for a moment"] = message(one, ids[0], EVERY_KIND["notes"])
        with held_open(notes[1], 2.5):
            seen["held for long"] = message(one, ids[1], EVERY_KIND["notes"])
        records = [record_of(one, number) for number in (2, 3)]
        os.link(records[1], records[1].with_name("twin.md"))
        guarded = [notes[4], *records]
        for path in guarded:
            os.chmod(path, 0o444)
        try:
            seen["read-only notes"] = message(one, ids[4], EVERY_KIND["notes"])
            seen["a read-only record"] = one.ask("POST", one.bar(ids[2], "/record"), save)
            seen["a read-only record of two names"] = one.ask("POST", one.bar(ids[3], "/record"), save)
        finally:
            for path in guarded:
                os.chmod(path, 0o644)
        documents = {re.sub(r"(\.md)\..+(\.compass-)", r"\1\2", name): text for name, text in read_folder(one).items()}
        return [seen, one.review_files(), documents]

    seen, files, documents = compare_both(side, case, [FILES, SYSTEM])
    assert seen["held for a moment"].status == 200
    if WINDOWS:
        assert {name: answer.status for name, answer in seen.items()} == {
            "held for a moment": 200, "held for long": 409, "read-only notes": 409, "a read-only record": 503,
            "a read-only record of two names": 503}
        assert [documents[name].encode("latin-1") for name in ("d2.md", "d3.md", "twin.md")] == [OLD] * 3
        assert [name for name in documents if name.endswith((".compass-save", ".compass-backup"))] == []
        assert "half written" not in words(seen["a read-only record of two names"])
    for rid, answer in ((ids[0], seen["held for a moment"]), (ids[1], seen["held for long"]), (ids[4], seen["read-only notes"])):
        held = [note["id"] for note in json.loads(files[f"{rid}.notes.{PAGE}.json"])["notes"]]
        assert held == (["n1", "n3"] if answer.status == 200 else ["n1"])
    assert not [name for name in files if name.endswith((".lock", ".tmp"))]


FULL = "fault-full"


def take_room(path):
    """Whether the disk has room for the file `path`, by the `fault-full` file of
    its folder, which is counted down."""
    marker = os.path.join(os.path.dirname(path), FULL)
    try:
        with open(marker, encoding="ascii") as held:
            left = int(held.read())
    except FileNotFoundError:
        return True
    if left:
        with open(marker, "w", encoding="ascii") as out:
            out.write(str(left - 1))
    return left > 0


def fail_full(path):
    raise OSError(errno.ENOSPC, "No space left on device", str(path))


@pytest.fixture
def world(tmp_path_factory, monkeypatch):
    """The scratch Compass home that `start_faulty` starts the test build on."""
    held = World(tmp_path_factory.mktemp("w"), (None, None))
    monkeypatch.setenv("COMPASS_HOME", str(held.home))
    monkeypatch.setenv(reviewserve.PORT_VARIABLE, str(held.first_port))
    yield held
    held.close()


@pytest.fixture
def full_disk(request, monkeypatch):
    """A service for which `fault-full` files fill the disk: the test build for the
    Rust one, and the writers of the Python one with the same rule."""
    write_text, write_bytes = pathlib.Path.write_text, pathlib.Path.write_bytes

    def limit(write):
        def limited(path, data, *args, **options):
            if not data or take_room(path):
                return write(path, data, *args, **options)
            write(path, data[:len(data) // 2], *args, **options)
            fail_full(path)
        return limited

    def open_limited(path, mode="r", *args, **options):
        handle = open(path, mode, *args, **options)
        if "r" in mode and "+" not in mode or take_room(path):
            return handle
        real = handle.write

        def write(data):
            real(data[:len(data) // 2])
            handle.flush()
            fail_full(path)

        limited = mock.MagicMock(wraps=handle)
        limited.__enter__.return_value = limited
        limited.__exit__.side_effect = lambda *_: handle.close()
        limited.write = write
        return limited

    monkeypatch.setattr(pathlib.Path, "write_text", limit(write_text))
    monkeypatch.setattr(pathlib.Path, "write_bytes", limit(write_bytes))
    monkeypatch.setattr(reviewserve, "open", open_limited, raising=False)
    if request.node.callspec.params["open_side"] == "python":
        yield
        return
    service = request.getfixturevalue("rust_service")
    scratch = request.getfixturevalue("world")
    process = request.getfixturevalue("start_faulty")(scratch.project(bare=True))
    held = service.world, service.pid
    service.world, service.pid = scratch, process.pid
    yield
    service.world, service.pid = held


def fill_disk(folder, whole):
    with open(folder / FULL, "w", encoding="ascii") as out:
        out.write(str(whole))


def test_a_full_disk_keeps_the_old_words_and_takes_the_next_save(full_disk, open_side, project):
    """Adversarial where: a file is written over in place and holds half of what
    the human wrote, a post is answered as saved though the disk took a part, a
    half-written draft or a lock is left, the page's copy of a note counts as
    saved so that the next save leaves it out, or a record that is half written
    is not said to have a backup."""
    kinds = [*EVERY_KIND, "verdict", "done"]
    side, ids = open_kinds(open_side, project, len(kinds) + 3)
    save = {"document": 0, "text": NEW, "base": hashlib.sha256(b"# Record\n").hexdigest()}
    *_, plain, backup, place = ids

    def attempt(one, folder, whole, call):
        before = one.review_files(), read_folder(one)
        fill_disk(folder, whole)
        answer = call()
        (folder / FULL).unlink()
        after = one.review_files(), read_folder(one)
        return answer, before == after

    def case(one):
        review, specs = reviewlib.review_dir(one.vault), one.vault / "specs"
        seen = {}
        for rid, kind in zip(ids, kinds):
            seen[kind] = [*attempt(one, review, 0, lambda: act(one, rid, kind)), act(one, rid, kind)]
        seen["record"] = [*attempt(one, specs, 0, lambda: post(one, plain, "record", save)), post(one, plain, "record", save)]
        for number, twin in ((ids.index(backup), "one.md"), (ids.index(place), "two.md")):
            os.link(record_of(one, number), specs / twin)
        seen["backup"] = [*attempt(one, specs, 0, lambda: post(one, backup, "record", save)), post(one, backup, "record", save)]
        answer, _ = attempt(one, specs, 1, lambda: post(one, place, "record", save))
        documents = {re.sub(r"(\.md)\..+(\.compass-)", r"\1\2", name): text for name, text in read_folder(one).items()}
        return [seen, answer, one.review_files(), documents]

    seen, answer, files, documents = compare_both(side, case, [FILES, SYSTEM])
    found = {name: (first.status, kept, second.status) for name, (first, kept, second) in seen.items()}
    assert found == dict.fromkeys([*kinds, "record", "backup"], (503, True, 200))
    first = json.loads(files[f"{ids[0]}.notes.{PAGE}.json"])["notes"]
    assert [(note["id"], note["resolved"]) for note in first] == [("n1", True), ("n3", False)], "the next save left words out"
    named = re.search(r"\.d\d+\.md\.\S+\.compass-backup", words(answer))
    assert answer.status == 503 and named, words(answer)
    assert (side.vault / "specs" / named.group(0)).read_bytes() == b"# Record\n"
    assert [name for name in documents if name.endswith((".compass-save", ".compass-backup"))] == [
        f".d{ids.index(place)}.md.compass-backup"]
    assert not [name for name in files if name.endswith((".lock", ".tmp"))]


# -- a service that ends in the middle ----------------------------------------

@pytest.fixture
def restart(request):
    """`restart(side)`: a new service for the folder of `side`, whose process has
    ended, with what a killed writer left made 31 s old; its `Side`."""
    ends = []

    def again(side):
        for path in reviewlib.review_dir(side.vault).glob("*.lock"):
            os.utime(path, (time.time() - 31,) * 2)
        if side.name == "rust":
            return request.getfixturevalue("rust_service").open(side.folder, side.secret, None)
        fresh, end = open_python(side.folder, side.secret, True)
        ends.append(end)
        return fresh

    yield again
    for end in ends:
        end()


def send_and_kill(side, path, body, sees):
    """Posts `body` and ends the service's process at the moment `sees()` is true
    or the answer came. Whether the page got its answer."""
    pid = side.pid

    def ask():
        try:
            return side.ask("POST", path, body).status
        except (OSError, http.client.HTTPException):
            return None

    sent = start(ask)
    while sent.result is None and sent.error is None:
        with contextlib.suppress(OSError):
            if sees():
                break
    os.kill(pid, signal.SIGTERM if WINDOWS else signal.SIGKILL)
    assert wait_until(lambda: not reviewpost.is_alive(pid), 10), "the service did not end"
    status = sent.join()
    assert status in (None, 200), f"the post was answered {status}"
    return status is not None


def test_a_post_sent_again_after_its_service_ended_is_stored_once(open_side, restart, project):
    """Adversarial where: the service ends after its write and before its answer,
    the page sends the same post to the next service, which knows no session of
    it, and the note, the draft or the verdict is there twice, or is refused and
    the page keeps asking. The next service takes over the turns that were
    held."""
    rows = {"notes": 200, "draft": 200, "answer": 200, "verdict": 409, "done": 410}
    side, ids = open_kinds(open_side, project, len(rows))
    if side.name == "python":
        side = open_side(project.folder, own_process=True)
    wrote = {"verdict": "verdict.json", "done": "closed"}
    bodies = {"verdict": {"document": 0, "verdict": "approved"}, "done": {}}
    for rid, kind in zip(ids, rows):
        path = side.page(rid, PAGE, "/message") if kind in EVERY_KIND else side.bar(rid, f"/{kind}")
        body = EVERY_KIND.get(kind) or bodies[kind]
        file = reviewlib.review_dir(side.vault) / f"{rid}.{wrote.get(kind, NOTES_LOCK)}"
        before = file.stat().st_mtime_ns if file.exists() else 0
        send_and_kill(side, path, body, lambda: file.exists() and file.stat().st_mtime_ns != before)
        assert file.stat().st_mtime_ns != before, f"the {kind} was not written"
        side = restart(side)
        assert side.ask("POST", path, body).status == rows[kind], kind
    held = {kind: files_of(side, rid) for rid, kind in zip(ids, rows)}
    notes = {kind: json.loads(held[kind][f"{rid}.notes.{PAGE}.json"]) for rid, kind in zip(ids, rows)}
    assert [(note["id"], len(note["messages"])) for note in notes["notes"]["notes"]] == [("n1", 1), ("n3", 1)]
    assert notes["draft"]["drafts"] == {"n1": "typed"}
    assert notes["answer"]["answers"]["q1"]["choice"] == "yes"
    for rid, kind in list(zip(ids, rows))[3:]:
        answers = [name for name in held[kind] if name.endswith(".json") and (".verdict" in name or ".revision" in name)]
        assert answers == [f"{rid}.verdict.json"]


def test_a_record_save_that_is_cut_off_leaves_the_old_or_the_new_text(open_side, restart, project):
    """Adversarial where: the service ends in the middle of a save and the next
    save is refused, or waits, for the turn or the file that the cut one left; a
    page was told that a text is saved that the record does not hold; or the
    record is neither text and has no backup. The system ends a process between
    two of its writes, so a record written in part is what
    `test_a_full_disk_keeps_the_old_words_and_takes_the_next_save` shows."""
    old, new = b"old words\n" * 380_000, b"new words, more\n" * 240_000
    moments = {
        "a file is beside it": lambda record, beside: beside,
        "that file is whole": lambda record, beside: beside and beside[0].stat().st_size >= min(len(old), len(new)),
        "the record changes": lambda record, beside: record.stat().st_mtime_ns != made or record.stat().st_size != len(old),
    }
    rows = [(linked, name) for linked in (False, True) for name in moments]
    ids = [project.pair(number, record=old.decode("ascii")) for number in range(len(rows))]
    side = open_side(project.folder, own_process=True)
    cut = 0
    for number, (rid, (linked, name)) in enumerate(zip(ids, rows)):
        record = record_of(side, number)
        if linked:
            os.link(record, record.with_name(f"twin{number}.md"))
        made = record.stat().st_mtime_ns

        def beside():
            return [path for path in record.parent.iterdir() if path.name.startswith(f".{record.name}.")]

        body = {"document": 0, "text": new.decode("ascii"), "base": hashlib.sha256(old).hexdigest()}
        answered = send_and_kill(side, side.bar(rid, "/record"), body, lambda: moments[name](record, beside()))
        cut += not answered
        data = record.read_bytes()
        kept = [path for path in beside() if path.name.endswith(".compass-backup") and path.read_bytes() == old]
        assert data in (old, new) or kept, f"{rows[number]}: {len(data)} bytes and no backup"
        assert not answered or data == new, f"{rows[number]}: answered and not written"
        side = restart(side)
        again = {"document": 0, "text": "the next save\n", "base": hashlib.sha256(data).hexdigest()}
        assert post(side, rid, "record", again).status == 200, rows[number]
        assert record.read_bytes() == b"the next save\n"
    assert cut >= 3, f"{cut} of {len(rows)} saves were cut off"
