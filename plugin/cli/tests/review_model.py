"""A scratch review and a model of its file-read states, built from the state
list in `plugin/obsidian/compass-review/machine.js`.

`ReviewWorld` is one review of a few documents in a scratch project. Each of its
methods is one call of the library or of the `compass review` command (claim the
review, answer a document, save a send, hand it on, report progress, finish,
close, cancel, write a newer review, let a day pass) and `parts()` reads the
review back through `reviewlib.review_state`.

`reach(world, part, state)` is the shortest path of those calls to a state of one
file-read part. `DRIVERS` holds, per event of the table, the call that fires it;
`run_transition(event, source)` reaches the source state, fires the event and
asserts the part reads what the table says. `run_refusal(part, state, action)`
reaches a state and asserts that the table lists the action as refused there and
that attempting the action is refused and writes nothing.

`TableModel` keeps the file-read parts of a review as the table says: each move
is an event looked up in the table, whose source and target come from it.
`make_machine` builds a Hypothesis `RuleBasedStateMachine` that calls the library
at random, moves the model by the table's events and compares the model with
`review_state` after every step.

Hypothesis is imported only when a machine is built, so a missing install
fails with `require_hypothesis`, which names `requirements-test.txt`.
"""

import contextlib
import importlib
import io
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import reviewlib  # noqa: E402
from commands import review as review_command  # noqa: E402

REQUIREMENTS = Path(__file__).with_name("requirements-test.txt")
FILE_PARTS = reviewlib.FILE_PARTS
OPEN_LIFECYCLES = ("open", "part_answered", "all_answered")
OUTSTANDING_SENDS = ("saved_waiting", "taken", "working")
ENDING_AFTER = 10
LATER_SECONDS = 25 * 3600
REFUSED = "refused"
FIRED = "fired"
SESSION = "11111111-2222-3333-4444-555555555555"
TURN_AGO = 3600
REFUSALS = (reviewlib.AnswerRefused, reviewlib.NotesError)


class Undrivable(Exception):
    """The table names a move that no call of the library fires or reads."""


class SetupBroken(Exception):
    """A path of calls did not reach the state it is named for: the test is
    wrong, not the code."""


def table():
    return reviewlib.load_machine()


def require_hypothesis(importer=importlib.import_module):
    """Import Hypothesis through `importer`; when it is missing, fail with the
    name of the file that lists the packages the tests need."""
    try:
        return importer("hypothesis")
    except ImportError as error:
        raise AssertionError(
            f"Hypothesis cannot be imported ({error}); install the packages named in {REQUIREMENTS.name}") from error


def a_note(note_id):
    return {"id": note_id, "kind": "comment", "anchor": {"card_id": f"c-{note_id}", "card": "Intro",
                                                           "quote": "quoted words"},
            "resolved": False, "deleted": False,
            "messages": [{"author": "human", "at": "2026-01-01T10:00:00+00:00", "text": f"words of {note_id}"}]}


class ReviewWorld:
    """One review in a scratch project. `documents` is how many documents the
    review lists; the review is revisable, as every review the command writes."""

    def __init__(self, documents=2):
        self._scratch = tempfile.TemporaryDirectory(prefix="compass-model-", ignore_cleanup_errors=True)
        self.root = Path(self._scratch.name).resolve() / "project"
        self.vault = self.root / ".compass"
        (self.vault / "specs").mkdir(parents=True)
        self.documents = []
        for number in range(1, documents + 1):
            path = self.vault / "specs" / f"SPEC-{number:03d}-part.md"
            path.write_text(f"# Document {number}\n", encoding="utf-8")
            self.documents.append(path)
        self.later = 0
        self.request, self.path = self._write_request()

    def close_scratch(self):
        self._scratch.cleanup()

    def _write_request(self):
        listed = [(path, None) for path in self.documents] if len(self.documents) > 1 else None
        return reviewlib.write_request(self.vault, "web", self.vault, self.documents[0], documents=listed,
                                       revisable=True)

    def listed(self):
        """The `(relative name, path)` pairs the waiting command works with."""
        return list(zip(reviewlib.request_files(self.request), self.documents))

    @property
    def review_id(self):
        return self.request["id"]

    # reading

    def state(self):
        return reviewlib.review_state(self.path)

    def parts(self):
        return self.state()["parts"]

    def part(self, name):
        """The state of a part; for the verdict part, the state of the first
        document."""
        value = self.parts()[name]
        return value[0]["state"] if name == "verdict" else value

    def snapshot(self):
        """Every file of the review folder with its bytes."""
        folder = reviewlib.review_dir(self.vault)
        return {path.name: path.read_bytes() for path in sorted(folder.glob("*")) if path.is_file()}

    # calls

    def claim(self):
        reviewlib.seen_path(self.path).touch()

    def ensure_notes(self):
        """The notes file of the first document, holding note `n1`; returns the
        ids of the notes a send names."""
        if not reviewlib.notes_path(self.path, 0).exists():
            reviewlib.save_page_notes(self.path, 0, [a_note("n1")], {}, {})
        return ["n1"]

    def add_note(self):
        reviewlib.save_page_notes(self.path, 0, [a_note("n2")], {}, {})

    def send(self):
        """Save a send of the first document's notes, as the service does when
        a page presses Send."""
        return reviewlib.write_send(self.path, 0, self.ensure_notes())

    def send_nothing(self):
        return reviewlib.write_send(self.path, 0, [])

    def take_printing(self):
        """The waiting command's hand-on of the earliest send nobody took:
        `(True, text printed)` when it printed one."""
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            handed = review_command._hand_send(self.request, self.path, self.listed())
        return handed, printed.getvalue()

    def take(self):
        return self.take_printing()[0]

    def unmark_sends(self):
        """Remove the marker of every send, as a waiting command that stopped
        after printing and before writing it leaves them."""
        for _, path, _ in reviewlib.send_files(self.path):
            reviewlib.marker_of(path).unlink(missing_ok=True)

    def hand_on(self):
        """The waiting command's hand-on of an answer or a revision."""
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(reviewlib, "changes_since", lambda *a, **k: []):
            return review_command._hand_on(self.request, self.path, self.listed(), self.root, self.vault, self.vault)

    def answers_all_taken(self):
        """Whether every answer and revision file of the review has its marker,
        read from the folder's names alone."""
        folder = reviewlib.review_dir(self.vault)
        files = [*folder.glob(f"{self.review_id}.verdict*.json"), *folder.glob(f"{self.review_id}.revision.*.json")]
        return all(path.with_suffix(".taken").exists() for path in files)

    def newest_send_taken(self):
        """Whether the newest send of the review, if any, has its marker."""
        sends = reviewlib.send_files(self.path)
        return not sends or reviewlib.marker_of(sends[-1][1]).exists()

    def progress(self, state):
        reviewlib.set_progress(self.path, state, f"{state} text")

    def own(self):
        reviewlib.set_owner(self.path, SESSION)

    def turn(self, state):
        """Record the turn of the session that owns the review: `ended` an hour
        ago, so before any hand-on the next call makes, or `running` now."""
        self.own()
        path = reviewlib.turn_path(reviewlib.review_dir(self.vault), SESSION)
        path.parent.mkdir(parents=True, exist_ok=True)
        at = datetime.now(timezone.utc).timestamp() - (TURN_AGO if state == "ended" else 0)
        path.write_text(json.dumps({"state": state, "at": at, "ended_at": None if state == "running" else at,
                                    "pid": None, "last": ""}), encoding="utf-8")

    def end_turn(self):
        """The session's turn ends now, after every hand-on made so far."""
        self.turn("running")
        path = reviewlib.turn_path(reviewlib.review_dir(self.vault), SESSION)
        body = json.loads(path.read_text(encoding="utf-8"))
        body.update(state="ended", at=body["at"] + 1, ended_at=body["at"] + 1)
        path.write_text(json.dumps(body), encoding="utf-8")

    def stop(self):
        """The session ends its turn with its work unfinished: a taken send, or
        with no send a `changes` answer it took, and no newer review."""
        if not reviewlib.send_files(self.path):
            self.answer(0, "changes", "rework it")
            self.hand_on()
        self.end_turn()

    def other_review(self):
        """The session asks for a review of another document after a `changes`
        answer it took."""
        self.own()
        if self.verdict_word() != "changes":
            self.answer(0, "changes", "rework it")
            self.hand_on()
        other = self.vault / "specs" / "SPEC-900-other.md"
        other.write_text("# Other\n", encoding="utf-8")
        with mock.patch.object(reviewlib, "new_id", lambda: "29991231T235800-000001"):
            self.other = reviewlib.write_request(self.vault, "web", self.vault, other, revisable=True)
        reviewlib.set_owner(self.other[1], SESSION)

    def verdict_word(self):
        return reviewlib.current_verdicts(self.path, self.request).get(0)

    def return_to_work(self):
        """The review waited on, if any, is answered, and a turn runs."""
        other = getattr(self, "other", None)
        if other:
            reviewlib.answer_document(other[1], other[0], 0, "approved", "")
        self.turn("running")

    def answer(self, position, word, note=""):
        return reviewlib.answer_document(self.path, self.request, position, word, note)

    def answer_all(self, word="approved"):
        for position in range(len(self.documents)):
            self.answer(position, word)

    def finish(self):
        return reviewlib.finish(self.path)

    def close(self):
        """`compass review --close <id>`: the documents still waiting on the
        human, empty when the review closed."""
        return reviewlib.close(self.vault, self.review_id)

    def cancel(self):
        return reviewlib.cancel(self.vault, self.review_id)

    def newer(self):
        """Write a review of the same documents whose id sorts after every
        review of the same second."""
        self.later += 1
        later_id = f"29991231T2359{self.later:02d}-{self.later:06x}"
        with mock.patch.object(reviewlib, "new_id", lambda: later_id):
            return self._write_request()

    def age(self, seconds=LATER_SECONDS):
        """Let `seconds` pass for the answers: each answer and revision file
        gets the time it was written that long ago."""
        folder = reviewlib.review_dir(self.vault)
        stamp = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
        for path in [*folder.glob(f"{self.review_id}.verdict*.json"), *folder.glob(f"{self.review_id}.revision.*.json")]:
            body = json.loads(path.read_text(encoding="utf-8"))
            body["at"] = stamp
            path.write_text(json.dumps(body), encoding="utf-8")

    def attempt(self, prepare, call):
        """Run `prepare`, then `call`: `REFUSED` when the call raised a refusal
        and left every file of the review folder as it was, `FIRED` when it
        went through. A refusal that wrote something is a failure."""
        prepare()
        before = self.snapshot()
        try:
            call()
        except REFUSALS:
            after = self.snapshot()
            assert before == after, (f"the call was refused and still changed "
                                     f"{sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))}")
            return REFUSED
        return FIRED


# The calls that reach a state of a file-read part from a new review.
PATHS = {
    ("lifecycle", "requested"): [],
    ("lifecycle", "open"): [ReviewWorld.claim],
    ("lifecycle", "part_answered"): [ReviewWorld.claim, lambda w: w.answer(0, "approved")],
    ("lifecycle", "all_answered"): [ReviewWorld.claim, ReviewWorld.answer_all],
    ("lifecycle", "closed"): [ReviewWorld.finish],
    ("lifecycle", "withdrawn"): [ReviewWorld.cancel],
    ("lifecycle", "replaced"): [ReviewWorld.claim, ReviewWorld.answer_all, ReviewWorld.newer],
    ("send", "idle"): [],
    ("send", "saved_waiting"): [ReviewWorld.send],
    ("send", "taken"): [ReviewWorld.send, ReviewWorld.take],
    ("send", "working"): [ReviewWorld.send, ReviewWorld.take, lambda w: w.progress("working")],
    ("send", "done"): [ReviewWorld.send, ReviewWorld.take, lambda w: w.progress("done")],
    ("send", "stranded"): [ReviewWorld.send, ReviewWorld.cancel],
    ("send", "saved_unheard"): [lambda w: w.turn("ended"), ReviewWorld.send],
    ("send", "stopped"): [ReviewWorld.send, ReviewWorld.take, ReviewWorld.end_turn],
    ("send", "handed_off"): [ReviewWorld.send, ReviewWorld.take, ReviewWorld.other_review],
    ("answer", "idle"): [],
    ("answer", "saved_waiting"): [ReviewWorld.claim, lambda w: w.answer(0, "approved")],
    ("answer", "taken"): [ReviewWorld.claim, lambda w: w.answer(0, "approved"), ReviewWorld.hand_on],
    ("verdict", "unanswered"): [],
    ("verdict", "approved"): [lambda w: w.answer(0, "approved")],
    ("verdict", "changes"): [lambda w: w.answer(0, "changes", "rework it")],
    ("next", "no_next"): [],
    ("next", "preparing"): [lambda w: w.answer(0, "changes", "rework it")],
    ("next", "next_ready"): [lambda w: w.answer(0, "changes", "rework it"), ReviewWorld.newer],
}


def reach(world, part, state):
    """Make `world` read `state` for `part` by the shortest path of calls."""
    if (part, state) not in PATHS:
        raise Undrivable(f"no call of the library makes the review read {part} {state}")
    for step in PATHS[(part, state)]:
        step(world)
    read = world.part(part)
    if read != state:
        raise SetupBroken(f"the path to {part} {state} left the review reading {read!r}")


class Driver:
    """How one event of the table is fired: `fire(world)` makes the call,
    returning `REFUSED` or `FIRED` for a call that may be refused; `setup`
    replaces the path to the source state; `documents` is how many documents
    the review lists; `sources` limits the source states the call reaches."""

    def __init__(self, fire, documents=2, setup=None, sources=None):
        self.fire = fire
        self.documents = documents
        self.setup = setup
        self.sources = sources


def _stale_done(world, source):
    reach(world, "send", "done")
    if source == "saved_unheard":
        world.turn("ended")
    world.send()


def _taken_twice(world):
    """A waiting command that stopped after printing the send and before writing
    its marker: the next waiting command prints the send again."""
    handed, first = world.take_printing()
    world.unmark_sends()
    again, second = world.take_printing()
    assert handed and again and first == second, "the send was not printed again after its marker was lost"
    world.unmark_sends()


def _changes_with_the_rest_answered(world, source):
    """A review whose first document asks for changes and whose other documents
    are approved, so a day with no change closes it while the next version is
    still being prepared."""
    world.claim()
    world.answer(0, "changes", "rework it")
    for position in range(1, len(world.documents)):
        world.answer(position, "approved")


def _then(prepare, call):
    return lambda world: world.attempt(lambda: prepare(world), lambda: call(world))


def _hand_on_then_age(world):
    """Hand every answer on, then let a day pass: an answer nobody took keeps
    the review open."""
    while world.hand_on():
        pass
    world.age()


def _answer_while_working(world):
    """Answer the first document with the word it does not hold while a send is
    under way."""
    world.send()
    word = "changes" if world.part("verdict") != "changes" else "approved"
    return world.attempt(lambda: None, lambda: world.answer(0, word, "rework it"))


def _finish_while_working(world):
    world.send()
    return world.attempt(lambda: None, world.finish)


def _read_twice(world):
    first = world.parts()
    assert world.parts() == first, "two readings of the same files differ"


def _second_take(world):
    return REFUSED if not world.take() else FIRED


def _closing(world):
    waiting = world.close()
    return None if not waiting else REFUSED


# The call that fires each event whose result a file shows.
DRIVERS = {
    "page_claims": Driver(lambda w: w.claim()),
    "first_answer": Driver(lambda w: w.answer(0, "approved")),
    "only_answer": Driver(lambda w: w.answer(0, "approved"), documents=1),
    "last_answer": Driver(lambda w: w.answer(1, "approved")),
    "answer_revised": Driver(lambda w: w.answer(0, "changes", "rework it")),
    "finish_pressed": Driver(lambda w: w.finish()),
    "finish_refused_working": Driver(_finish_while_working),
    "close_command": Driver(_closing),
    "time_closes": Driver(_hand_on_then_age),
    "cancelled": Driver(lambda w: w.cancel()),
    "newer_review": Driver(lambda w: w.newer()),
    "answer_refused_ended": Driver(_then(lambda w: None, lambda w: w.answer(0, "changes", "rework it"))),
    "save_with_listener": Driver(lambda w: w.send()),
    "waiter_takes_send": Driver(lambda w: w.take(), sources=("saved_waiting", "saved_unheard")),
    "save_without_listener": Driver(lambda w: (w.turn("ended"), w.send())),
    "listener_lost": Driver(lambda w: w.turn("ended")),
    "agent_stopped": Driver(ReviewWorld.stop),
    "agent_hands_off": Driver(ReviewWorld.other_review),
    "agent_returns": Driver(ReviewWorld.return_to_work),
    "second_waiter_refused": Driver(_second_take),
    "delivery_repeated": Driver(_taken_twice, sources=("saved_waiting",)),
    "agent_working": Driver(lambda w: w.progress("working")),
    "agent_done": Driver(lambda w: w.progress("done"), sources=("taken", "working", "stopped", "handed_off")),
    "stale_done_ignored": Driver(lambda w: None, setup=_stale_done, sources=("saved_waiting", "saved_unheard")),
    "send_stranded": Driver(lambda w: w.cancel(), sources=("saved_waiting", "saved_unheard", "taken", "working",
                                                           "stopped", "handed_off")),
    "send_refused_nothing": Driver(_then(lambda w: None, lambda w: w.send_nothing())),
    "reload_keeps_send": Driver(_read_twice, sources=("saved_waiting", "saved_unheard", "taken", "working",
                                                      "stopped", "handed_off")),
    "approve_pressed": Driver(lambda w: w.answer(0, "approved")),
    "changes_pressed": Driver(lambda w: w.answer(0, "changes", "rework it")),
    "same_answer_again": Driver(_then(lambda w: None, lambda w: w.answer(0, "approved"))),
    "finish_approves": Driver(lambda w: w.finish()),
    "answer_written": Driver(lambda w: w.answer(1, "approved")),
    "waiter_takes_answer": Driver(lambda w: w.hand_on()),
    "agent_done_with_answer": Driver(lambda w: w.progress("done")),
    "answer_ends_with_review": Driver(lambda w: w.finish()),
    "answer_refused_working": Driver(_answer_while_working),
    "changes_pending": Driver(lambda w: w.answer(0, "changes", "rework it")),
    "next_exists": Driver(lambda w: w.newer()),
    "last_changes_approved": Driver(lambda w: w.answer(0, "approved")),
    "time_drops_next": Driver(_hand_on_then_age, setup=_changes_with_the_rest_answered),
    "cancel_drops_next": Driver(lambda w: w.cancel()),
}
FILE_SOURCES = {("send", "sending"): "idle"}


def driver_for(event_id, source):
    driver = DRIVERS.get(event_id)
    if driver is None or (driver.sources is not None and source not in driver.sources):
        return None
    return driver


def transition_pairs(machine):
    """`(event id, source state)` for every source of every event."""
    return [(event["id"], source) for event in machine["events"] for source in event["from"]]


def run_transition(event_id, source):
    """Reach `source`, fire the event, and assert the part reads what the table
    says. Raises `Undrivable` for a move no call of the library fires or reads,
    `AssertionError` when the review reads something else."""
    event = next(e for e in table()["events"] if e["id"] == event_id)
    driver = driver_for(event_id, source)
    if driver is None:
        raise Undrivable(f"no call of the library fires {event_id} from {event['part']} {source}")
    part = event["part"]
    file_source = FILE_SOURCES.get((part, source), source)
    world = ReviewWorld(driver.documents)
    try:
        if driver.setup:
            driver.setup(world, file_source)
            read = world.part(part)
            if read != file_source:
                raise SetupBroken(f"the setup of {event_id} left the review reading {part} {read!r}")
        else:
            reach(world, part, file_source)
        outcome = driver.fire(world)
        if event["kind"] == "refusal":
            assert outcome == REFUSED, f"{event_id} was not refused from {part} {source}"
        target = source if event["to"] == "=" else event["to"]
        read = world.part(part)
        assert read == target, f"after {event_id} from {part} {source} the review reads {read!r}, the table says {target!r}"
    finally:
        world.close_scratch()


def refused_pairs(machine):
    """`(part, state, action)` for every action a file-read state of the table
    does not allow, in a part that governs the action."""
    pairs = []
    for action, spec in machine["actions"].items():
        for part in spec["parts"]:
            if part not in FILE_PARTS:
                continue
            for state in machine["states"]:
                if state["part"] == part and action not in state["allows"]:
                    pairs.append((part, state["id"], action))
    return pairs


ATTEMPTS = {
    "send": ReviewWorld.send,
    "note": ReviewWorld.add_note,
    "approve": lambda w: w.answer(0, "approved"),
    "changes": lambda w: w.answer(0, "changes", "rework it"),
    "finish": ReviewWorld.finish,
}


def run_refusal(part, state, action):
    """Reach `state` of `part` (in a review of one document when the part is the
    verdict, so the state is the review's only one), assert `review_state` lists `action` as refused
    with a reason of the table, and assert the action is refused and writes
    nothing."""
    machine = table()
    world = ReviewWorld(1 if part == "verdict" else 2)
    try:
        world.ensure_notes()
        reach(world, part, state)
        read = world.state()
        assert action in read["refused"], f"review_state does not list {action} as refused while {part} reads {state}"
        reasons = {reviewlib._refusal(machine, s, action) for s in machine["states"]
                   if s["part"] in FILE_PARTS and s["part"] in machine["actions"][action]["parts"]
                   and action not in s["allows"]}
        assert read["refused"][action] in reasons, f"the reason for {action} is not one the table holds"
        outcome = world.attempt(lambda: None, lambda: ATTEMPTS[action](world))
        assert outcome == REFUSED, f"{action} went through while {part} reads {state}"
    finally:
        world.close_scratch()


class ModelError(AssertionError):
    """The model asked the table for a move it does not hold."""


class TableModel:
    """The file-read parts of a review as the table moves them. Every move is
    an event of the table: its source must hold the part's state and its target
    is the table's. A move the table has no event for is a `derive`, which
    must be named in `holes`."""

    def __init__(self, machine, documents, holes=()):
        self.machine = machine
        self.events = {event["id"]: event for event in machine["events"]}
        self.states = {(state["part"], state["id"]): state for state in machine["states"]}
        self.parts = {name: machine["parts"][name]["initial"] for name in ("lifecycle", "send", "answer", "next")}
        self.verdicts = [machine["parts"]["verdict"]["initial"]] * documents
        self.holes = set(holes)
        self.reached = set()

    def fire(self, event_id, document=None):
        event = self.events[event_id]
        part = event["part"]
        current = self.verdicts[document] if part == "verdict" else self.parts[part]
        if current not in event["from"]:
            raise ModelError(f"{event_id} fires from {event['from']}, and {part} reads {current!r}")
        target = current if event["to"] == "=" else event["to"]
        if part == "verdict":
            self.verdicts[document] = target
        else:
            self.parts[part] = target
        self.reached.add((event_id, current))

    def derive(self, part, target, document=None):
        """Move a part by a change no event of the table lists."""
        current = self.verdicts[document] if part == "verdict" else self.parts[part]
        if (part, current, target) not in self.holes:
            raise ModelError(f"the table has no event for {part} {current!r} -> {target!r}")
        if part == "verdict":
            self.verdicts[document] = target
        else:
            self.parts[part] = target

    @property
    def lifecycle(self):
        return self.parts["lifecycle"]

    @property
    def send(self):
        return self.parts["send"]

    def allows(self, action):
        for part in self.machine["actions"][action]["parts"]:
            if part not in FILE_PARTS:
                continue
            if part == "verdict":
                options = [self.states[("verdict", v)] for v in self.verdicts]
                if options and not any(action in o["allows"] for o in options):
                    return False
            elif action not in self.states[(part, self.parts[part])]["allows"]:
                return False
        return True

    def allowed(self):
        return [action for action in self.machine["actions"] if self.governed(action) and self.allows(action)]

    def undecided(self):
        return [action for action in self.machine["actions"] if not self.governed(action)]

    def governed(self, action):
        return any(part in FILE_PARTS for part in self.machine["actions"][action]["parts"])

    def expected_parts(self):
        return {"lifecycle": self.parts["lifecycle"], "send": self.parts["send"], "answer": self.parts["answer"],
                "verdict": list(self.verdicts), "next": self.parts["next"]}


def verdict_states(parts):
    return [entry["state"] for entry in parts["verdict"]]


def newest_send_answered(world):
    """Whether a notes file of the review holds a `done` status written after
    the newest send, read from the files without `reviewlib.review_state`."""
    sends = reviewlib.send_files(world.path)
    if not sends:
        return None
    newest = sends[-1][0]
    for _, path in reviewlib.notes_files(world.path):
        status = (reviewlib.read_notes(path) or {}).get("status")
        if isinstance(status, dict) and status.get("state") == "done" and (status.get("after_send") or 0) >= newest:
            return True
    return False


def make_machine(gap_pairs, holes, documents=2):
    """The Hypothesis state machine. A move listed in `gap_pairs`, the
    `(event id, source state)` pairs the code does not carry out, is never
    called; `holes` are the `(part, from, to)` changes the table has no event
    for."""
    from hypothesis import strategies as st
    from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

    machine = table()

    def can(model, event_id):
        event = model.events[event_id]
        part = event["part"]
        sources = [model.parts[part]] if part != "verdict" else model.verdicts
        return any(source in event["from"] and (event_id, source) not in gap_pairs for source in sources)

    class ReviewMachine(RuleBasedStateMachine):
        reached = set()

        def __init__(self):
            super().__init__()
            self.world = ReviewWorld(documents)
            self.model = TableModel(machine, documents, holes)
            self.calls = 0

        def teardown(self):
            type(self).reached |= self.model.reached
            self.world.close_scratch()

        def settled(self):
            """Whether enough calls were made for the moves that end the review
            to be offered, so a run spends most of its calls before the end."""
            return self.calls >= ENDING_AFTER

        def settle_next(self):
            """The next-version part follows the verdicts: a document that asks
            for changes starts a next version, and none asking ends it."""
            model = self.model
            asking = "changes" in model.verdicts
            if asking and model.parts["next"] == "no_next":
                model.fire("changes_pending")
            elif not asking and model.parts["next"] != "no_next":
                model.fire("last_changes_approved")

        def strand(self):
            if self.model.send in OUTSTANDING_SENDS:
                self.model.fire("send_stranded")
            self.end_answers()

        def end_answers(self):
            """A review that ended holds no answer waiting on Compass."""
            if self.model.parts["answer"] != "idle":
                self.model.fire("answer_ends_with_review")

        def pick(self, action, choice):
            eligible = [i for i, v in enumerate(self.model.verdicts)
                        if action in self.model.states[("verdict", v)]["allows"]]
            return eligible[choice % len(eligible)] if eligible else None

        def can_answer(self, action):
            model = self.model
            return (model.lifecycle in OPEN_LIFECYCLES and model.allows(action)
                    and self.pick(action, 0) is not None
                    and can(model, "approve_pressed" if action == "approve" else "changes_pressed"))

        def answer(self, action, word, choice):
            self.calls += 1
            model = self.model
            document = self.pick(action, choice)
            before = model.verdicts[document]
            unanswered = model.verdicts.count("unanswered")
            model.fire("approve_pressed" if action == "approve" else "changes_pressed", document)
            if before == "unanswered":
                if unanswered == 1:
                    model.fire("only_answer" if len(model.verdicts) == 1 else "last_answer")
                elif model.lifecycle == "open":
                    model.fire("first_answer")
            elif model.lifecycle == "all_answered":
                model.fire("answer_revised")
            self.settle_next()
            if model.parts["answer"] != "saved_waiting":
                model.fire("answer_written")
            self.world.answer(document, word, "rework it" if word == "changes" else "")

        @precondition(lambda self: self.model.lifecycle == "requested" and can(self.model, "page_claims"))
        @rule()
        def claim(self):
            self.calls += 1
            self.model.fire("page_claims")
            self.world.claim()

        @precondition(lambda self: self.can_answer("approve"))
        @rule(choice=st.integers(0, 3))
        def approve(self, choice):
            self.answer("approve", "approved", choice)

        @precondition(lambda self: self.can_answer("changes"))
        @rule(choice=st.integers(0, 3))
        def ask_for_changes(self, choice):
            self.answer("changes", "changes", choice)

        @precondition(lambda self: self.model.lifecycle in OPEN_LIFECYCLES and self.model.allows("send")
                      and can(self.model, "send_pressed") and ("save_with_listener", "sending") not in gap_pairs)
        @rule()
        def send_notes(self):
            self.calls += 1
            self.model.fire("send_pressed")
            self.model.fire("save_with_listener")
            self.world.send()

        @precondition(lambda self: self.model.send == "saved_waiting" and can(self.model, "waiter_takes_send"))
        @rule()
        def hand_send(self):
            self.calls += 1
            self.model.fire("waiter_takes_send")
            assert self.world.take(), "the waiting command found no send to hand on"

        @precondition(lambda self: self.model.send in ("taken", "working"))
        @rule()
        def hand_send_again(self):
            self.calls += 1
            if self.model.send == "taken":
                self.model.fire("second_waiter_refused")
            assert not self.world.take(), "a send already handed on was handed on again"

        @precondition(lambda self: self.model.send == "taken" and can(self.model, "agent_working"))
        @rule()
        def report_working(self):
            self.calls += 1
            self.model.fire("agent_working")
            self.world.progress("working")

        @precondition(lambda self: self.model.send in ("taken", "working") and can(self.model, "agent_done"))
        @rule()
        def report_done(self):
            self.calls += 1
            self.model.fire("agent_done")
            if self.model.parts["answer"] == "taken":
                self.model.fire("agent_done_with_answer")
            self.world.progress("done")

        @precondition(lambda self: self.model.lifecycle != "withdrawn")
        @rule()
        def hand_on(self):
            self.calls += 1
            self.world.hand_on()
            if self.model.parts["answer"] == "saved_waiting" and self.world.answers_all_taken():
                self.model.fire("waiter_takes_answer")

        @precondition(lambda self: self.settled() and self.model.lifecycle in OPEN_LIFECYCLES
                      and self.model.allows("finish") and can(self.model, "finish_pressed"))
        @rule()
        def finish_review(self):
            model = self.model
            model.fire("finish_pressed")
            for document, verdict in enumerate(model.verdicts):
                if verdict != "approved":
                    model.fire("finish_approves", document)
            self.settle_next()
            self.end_answers()
            self.world.finish()

        @precondition(lambda self: self.settled() and self.model.lifecycle == "all_answered"
                      and can(self.model, "close_command"))
        @rule()
        def close_review(self):
            self.model.fire("close_command")
            self.strand()
            assert self.world.close() == [], "the review stayed open though every document is answered"

        @precondition(lambda self: self.settled() and self.model.lifecycle in ("requested", "open", "part_answered")
                      and can(self.model, "cancelled"))
        @rule()
        def cancel_review(self):
            model = self.model
            model.fire("cancelled")
            self.strand()
            model.verdicts = []
            if model.parts["next"] != "no_next":
                model.fire("cancel_drops_next")
            assert self.world.cancel(), "a review nobody answered was not withdrawn"

        @precondition(lambda self: self.settled() and self.model.lifecycle == "all_answered"
                      and can(self.model, "newer_review"))
        @rule()
        def write_newer_review(self):
            model = self.model
            model.fire("newer_review")
            self.strand()
            if model.parts["next"] == "preparing":
                model.fire("next_exists")
            self.world.newer()

        @precondition(lambda self: self.settled() and self.model.lifecycle == "all_answered"
                      and can(self.model, "time_closes"))
        @rule()
        def let_a_day_pass(self):
            model = self.model
            if not (self.world.answers_all_taken() and self.world.newest_send_taken()):
                # An answer or send nobody took keeps the review open through the day.
                self.world.age()
                self.the_review_reads_as_the_table_says()
                self.world.age(0)
                return
            model.fire("time_closes")
            self.strand()
            if model.parts["next"] == "preparing":
                model.fire("time_drops_next")
            self.world.age()

        @precondition(lambda self: self.model.lifecycle in reviewlib.ENDED_LIFECYCLES)
        @rule()
        def read_the_ended_review_again(self):
            """An ended review takes no call; the invariant reads it again."""

        @invariant()
        def the_review_reads_as_the_table_says(self):
            state = self.world.state()
            model = self.model
            parts = state["parts"]
            assert all(entry["moved"] is False for entry in parts["verdict"]), "a document was read as moved"
            read = {"lifecycle": parts["lifecycle"], "send": parts["send"], "answer": parts["answer"],
                    "verdict": verdict_states(parts), "next": parts["next"]}
            assert read == model.expected_parts()
            assert state["allowed"] == model.allowed()
            assert sorted(state["refused"]) == sorted(a for a in model.machine["actions"]
                                                      if model.governed(a) and not model.allows(a))
            assert state["undecided"] == model.undecided()
            answered = newest_send_answered(self.world)
            if answered is None:
                assert parts["send"] == "idle", f"no send is saved and the review reads send {parts['send']!r}"
            elif answered:
                assert parts["send"] == "done", f"the newest send is answered and the review reads send {parts['send']!r}"
            else:
                assert parts["send"] in ("saved_waiting", "taken", "working", "stranded"), (
                    f"the newest send is unanswered and the review reads send {parts['send']!r}")

    return ReviewMachine


def run_machine(machine_class, examples, steps, shrink=True):
    """Run the machine `examples` times of up to `steps` calls, with no stored
    example database and a fixed seed, so a run of the same code repeats. With
    `shrink` False a failing run is reported as found, without a search for a
    shorter one."""
    from hypothesis import HealthCheck, Phase, settings
    from hypothesis.stateful import run_state_machine_as_test

    phases = tuple(Phase) if shrink else (Phase.generate,)
    run_state_machine_as_test(machine_class, settings=settings(
        max_examples=examples, stateful_step_count=steps, deadline=None, database=None, derandomize=True,
        phases=phases, suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much]))
