"""A walk over every post of the page and of the bar while the files it needs hang,
are held by another program or are locked by another writer, asked of the Python and
of the Rust service.

One rule is held against the files: a post that is answered with 200 is stored once,
a post that is refused is not stored at all, and one that is refused and made again
is stored once.
"""

import collections
import hashlib
import http.client
import json
import random
import sys
import threading
import time

import pytest

import reviewlib
from tests.servicepair import open_side, rust_service  # noqa: F401
from tests.test_review_machine_faults import block, fault_build, start_faulty  # noqa: F401  (fixtures)
from tests.test_review_notes import make_message, make_note
from tests.test_review_serve_projects import post_call, template, token_for, wait_until, world  # noqa: F401
from tests.test_service_writes_held import hold_by_another
from tests.test_service_writes_parity import PAGE, QUESTIONS, make_project, message, record_of, start, words

RECORD, NEW_RECORD = "# Record\n", "# Record, edited\n"
BASE = hashlib.sha256(RECORD.encode()).hexdigest()
CASES, AT_ONCE = 72, 6
UNREAD = "cannot be read now. Try again."
MANY = 700


def read_notes_file(files, rid):
    body = json.loads(files.get(f"{rid}.notes.{PAGE}.json", b"{}"))
    return body if isinstance(body, dict) else {}


def count_files(files, rid, middle):
    return sum(name.startswith(f"{rid}.{middle}") and name.endswith(".json") for name in files)


def count_words(files, rid, text):
    """How many messages of the notes file say `text`."""
    return sum(said.get("text") == text for note in read_notes_file(files, rid)["notes"] for said in note["messages"])


def new_notes(count):
    return [make_note(f"n{number}", messages=[make_message("human", "new words", number % 50)])
            for number in range(5, 5 + count)]


# By the kind of post: the message or the bar's path and body, and how often the files
# hold it.
MESSAGES = {
    "notes": ({"type": "notes", "notes": new_notes(1), "rev": 1}, lambda f, r: count_words(f, r, "new words")),
    "many notes": ({"type": "notes", "notes": new_notes(MANY), "rev": 1},
                   lambda f, r: count_words(f, r, "new words") / MANY),
    "draft": ({"type": "draft", "note": "n1", "text": "typed", "rev": 1},
              lambda f, r: read_notes_file(f, r).get("drafts") == {"n1": "typed"}),
    "answer": ({"type": "answer", "id": "q1", "choice": "no", "text": "so", "rev": 1},
               lambda f, r: read_notes_file(f, r)["answers"]["q1"]["choice"] == "no"),
    "widget": ({"type": "widget", "record": {"type": "slider", "id": "s", "value": 2}, "rev": 1},
               lambda f, r: len(read_notes_file(f, r).get("widgets", {}))),
    "send": ({"type": "send", "notes": ["n1"], "at": "2026-01-20T10:00:00Z"}, lambda f, r: count_files(f, r, "send.")),
    "tour": ({"type": "tour", "seen": True, "round": 2, "page": None},
             lambda f, r: read_notes_file(f, r).get("tour_seen") == 2),
    "move-accepted": ({"type": "move-accepted", "note": "n1", "card_id": "c-new"},
                      lambda f, r: read_notes_file(f, r)["notes"][0]["anchor"]["card_id"] == "c-new"),
}
BAR = {
    "verdict": ({"document": 0, "verdict": "approved"}, lambda f, r: count_files(f, r, "verdict")),
    "changes": ({"document": 0, "verdict": "changes", "note": "shorter"}, lambda f, r: count_files(f, r, "verdict")),
    "done": ({}, lambda f, r: count_files(f, r, "verdict") if f"{r}.closed" in f else 0),
    "close": ({}, lambda f, r: f"{r}.closed" in f),
    "record": ({"document": 0, "text": NEW_RECORD, "base": BASE}, lambda f, r: f["record"] == NEW_RECORD.encode()),
}
ANSWERS = {"q1": {"choice": "yes", "text": ""}, "q&2": {"choice": None, "text": "because"},
           "c.g1": {"choice": "keep", "text": ""}}


class Case:
    def __init__(self, side, block, rng, kind, number, rid):  # noqa: F811
        self.side, self.block, self.rng, self.kind, self.rid = side, block, rng, kind, rid
        self.record = record_of(side, number)
        self.review = reviewlib.review_dir(side.vault)
        self.notes = self.review / f"{rid}.notes.{PAGE}.json"
        self.held = []

    def ask(self):
        if self.kind in MESSAGES:
            return message(self.side, self.rid, MESSAGES[self.kind][0])
        path = "/verdict" if self.kind == "changes" else f"/{self.kind}"
        return self.side.ask("POST", self.side.bar(self.rid, path), BAR[self.kind][0])

    def count(self):
        """How often the files hold the post, once no writer is at work on them: a
        thread whose post was refused keeps its locks while a file hangs."""
        until = time.monotonic() + 15
        while left := self.list_left():
            assert time.monotonic() < until, f"{self}: {left} are left"
            time.sleep(0.05)
        files = {path.name: path.read_bytes() for path in self.review.glob(f"{self.rid}*")}
        files["record"] = self.record.read_bytes()
        return int(({**MESSAGES, **BAR}[self.kind][1])(files, self.rid))

    def list_left(self):
        beside = [*self.review.glob(f"{self.rid}*"), *self.record.parent.glob(f".{self.record.name}*")]
        ends = (".lock", ".tmp", ".compass-save", ".compass-backup")
        return [path.name for path in beside if path.name.endswith(ends)]

    def lock(self, path, seconds):
        """Another writer has the turn to write `path`."""
        lock = path.with_name(path.name + ".lock")
        lock.touch(exist_ok=False)
        time.sleep(seconds)
        lock.unlink()

    def hang(self, path, seconds):
        blocked = self.block(path, path.read_bytes())
        time.sleep(seconds)
        blocked.release()

    def hold(self, path, seconds):
        with hold_by_another(path, self.rng.choice([0, 1]), seconds):
            pass

    def obstruct(self):
        """Puts one or two things in the way, each for 0.2 to 3 s, and returns once
        they are there."""
        request = self.review / f"{self.rid}.request.json"
        files = [self.record] * 2 + [request] if self.kind == "record" else [self.notes, self.notes, request]
        ways = [(self.hang, path) for path in files] + [(self.lock, self.review / f"{self.rid}.answer")]
        if sys.platform == "win32":
            ways += [(self.hold, path) for path in files]
        if self.kind in MESSAGES:
            ways += [(self.lock, self.notes)] * 2
        if self.kind == "send":
            ways += [(self.lock, self.review / f"{self.rid}.send")] * 2
        first = self.rng.choice(ways)
        # A file has one obstacle at most: the second would wait for the first.
        others = [way for way in ways if way[1] != first[1]]
        chosen = [first] + ([self.rng.choice(others)] if self.rng.random() < 0.4 else [])
        self.said = [(way.__name__, path.name, round(self.rng.uniform(0.2, 3), 2)) for way, path in chosen]
        for (way, path), (_, _, seconds) in zip(chosen, self.said):
            self.held.append(start(lambda way=way, path=path, seconds=seconds: way(path, seconds)))
        time.sleep(0.15)

    def __str__(self):
        return f"{self.kind} of {self.rid} behind {self.said}"

    def walk(self):
        """The status of the post, whose files are held against it."""
        self.obstruct()
        answer = self.ask()
        for obstacle in self.held:
            obstacle.join()
        # A thread that goes on after its refusal would write by now.
        time.sleep(0.6)
        count = self.count()
        assert count == (answer.status == 200), f"{self}: {answer.status} {words(answer)!r}, stored {count} times"
        status, until = answer.status, time.monotonic() + 30
        while answer.status != 200:
            assert time.monotonic() < until, f"{self}: made again, {answer.status} {words(answer)!r}"
            answer = self.ask()
            # The files of another review hang or are held still. Any other refusal is of this post.
            is_kept_waiting = answer.status == 503 or (answer.status == 409 and UNREAD in words(answer))
            assert answer.status == 200 or is_kept_waiting, f"{self}: made again, {answer.status} {words(answer)!r}"
            time.sleep(0.05)
        assert self.count() == 1, f"{self}: made again, stored {self.count()} times"
        return status


@pytest.mark.parametrize("seed", range(3))
def test_what_is_told_of_a_post_is_what_the_files_hold_whatever_is_in_its_way(open_side, tmp_path, block, seed):  # noqa: F811
    """Adversarial where: a file answers after the page was told that it does not, a
    lock is given back in that moment, a long save is taken for a file that hangs, or
    a stored file that cannot be read back is told as not stored."""
    project = make_project(tmp_path / "project")
    kinds = [*MESSAGES, *BAR]
    ids = []
    for number in range(CASES):
        kind = kinds[number % len(kinds)]
        ids.append(project.pair(number, QUESTIONS, record=RECORD, **({"read_only": True} if kind == "close" else {})))
        project.put_notes(ids[-1], [make_note("n1", messages=[make_message("human", "mine", 3)])], answers=ANSWERS)
    side = open_side(project.folder)
    rng = random.Random(f"walk {seed}")
    cases = [Case(side, block, random.Random(rng.random()), kinds[number % len(kinds)], number, rid)
             for number, rid in enumerate(ids)]
    statuses, faults, waiting = collections.Counter(), [], collections.deque(cases)
    turn = threading.Lock()

    def work():
        while True:
            with turn:
                if not waiting:
                    return
                case = waiting.popleft()
            try:
                status = case.walk()
                with turn:
                    statuses[status] += 1
            except AssertionError as error:
                faults.append(str(error).split("\n")[0])

    for running in [start(work) for _ in range(AT_ONCE)]:
        running.join(400)
    assert not faults, "\n".join(faults)
    time.sleep(1)
    assert [str(case) for case in cases if case.count() != 1] == [], "stored again, or lost, after the last answer"
    print(dict(statuses))
    assert statuses[200] > 0 and len(statuses) > 1, statuses


@pytest.mark.parametrize("is_stopped", [False, True], ids=["served", "stopped"])
def test_a_save_that_hangs_while_it_is_written_is_told_as_it_ended(world, start_faulty, is_stopped):  # noqa: F811
    """Adversarial where: the write goes on after the page was told that it failed,
    or the last project is stopped meanwhile and the service ends in the middle of
    the write. The disk does not answer for 2.5 s."""
    project = world.project()
    process = start_faulty(project)
    review = reviewlib.review_dir(project.vault)
    (review / "fault-hang").write_text("2500", encoding="utf-8")
    body = json.dumps({"document": 0, "verdict": "changes", "note": "shorter"}).encode()

    def ask():
        connection = http.client.HTTPConnection("127.0.0.1", project.port, timeout=20)
        connection.request("POST", f"/r/{project.rid}/{token_for(project.secret, project.rid)}/verdict", body,
                           {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{project.port}"})
        reply = connection.getresponse()
        return reply.status, reply.read()

    sent = start(ask)
    time.sleep(1.5)
    if is_stopped:
        assert post_call(project.port, project.secret, "stop", {})[0] == 200
    status, said = sent.join()
    assert status == 200, said
    assert len([path for path in review.iterdir() if ".verdict" in path.name]) == 1
    assert not is_stopped or wait_until(lambda: process.poll() == 0, 10), "the service did not end"
