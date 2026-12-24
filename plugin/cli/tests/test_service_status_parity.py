"""What the review service says of a review's files, and its waiting list,
against `reviewlib` and `reviewindex` on the same folder.

The contract of the command line. Every line of output is JSON in UTF-8, with
members in any order; a number may be written in any form of its value.

`compass-review-service parity status <vault> --now <seconds>`
prints one array, with one entry in any order for each `*.request.json` of the
review folder, a closed review and a request that is not a whole JSON object
included. `<seconds>` is a decimal count since the epoch; every rule that reads
the clock reads this time. The times of files and the processes that run are the
real ones. An entry has these members and no other:

    id        the file's name without `.request.json`
    shown     the first value of `reviewlib.judge_status`, or null
    again     its second value, the seconds to the next look, or null
    answer    the answer part of `reviewlib.review_state`
    works     `reviewlib.compass_works`
    open      `{"<position>": [answer id]}`, `reviewlib.open_questions` for
              every position; null when `reviewlib.locate` gives None
    verdicts  `{"<position>": word}`, `reviewlib.current_verdicts`
    next      `reviewlib.next_version`: null, `{"id": null}` or `{"id": "<id>"}`
    mark      `bar_mark`: 16 hex digits, the same in every run for the same
              shown facts, or `gone`

For a request that is not a whole JSON object, `open` and `next` are null,
`verdicts` is `{}` and `mark` is `gone`.

`compass-review-service parity waitlist <vault> --now <seconds>`
keeps one waiting list and answers each line of its input, a JSON array, with
one line, written out at once. It ends with code 0 at the end of the input. Its
clock is `<seconds>`, for the age of an answer and for the first version. The
list is built by the first command that needs it.

    ["sync"]                      list the folder again, as with no watch;
                                  `{"version"}`
    ["changed", "<name>", ...]    take in these files of the review folder, as
                                  its watch names them; `{"version"}`
    ["page", <offset>, <id>]      `{"version", "count", "items": [[id, title]]}`,
                                  20 of the reviews but `<id>`, newest first, and
                                  how many there are; `<id>` may be null
    ["news", <version>, <id>]     what the bar of `<id>` that holds `<version>`
                                  has to change: null, or `{"seen", "reset",
                                  "count", "add": [[id, title]], "remove": [id]}`
                                  as `Service.waiting_news` of `reviewserve`
    ["drop"]                      forget the list, as when the last page of the
                                  project is gone; null

The first version is the clock in milliseconds, and at most one more for each
request file and one. It rises by one for each review that joins, leaves, or
takes another title or time. After a `drop` the list is built again with a
version above every one given before, and `news` for any of those is a `reset`.

`COMPASS_PARITY_SEEDS=<n>` compares the random folders of the seeds 0 to n-1
when n is above 40.

Adversarial themes: a wait counted from the wrong file or one second off; a rule
that reads the real clock; a session, a process or a count taken for another
type; a list that keeps a review that left; a version a page already holds given
a second time.
"""

import collections
import contextlib
import functools
import json
import os
import queue
import random
import re
import secrets
import shutil
import subprocess
import threading
import time
import unittest
from unittest import mock

import pytest

import reviewlib
import reviewserve
from tests import servicebin, servicevaults, test_review, test_review_stalled
from tests.servicevaults import DEAD_PID, LIVE_PID, format_utc

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SEEDS = 40
SHOWN = 4
SHOWN_AT_ONCE = 20
HISTORY = 4096
DAY = 24 * 3600
# The clock of the folders written by hand, years from the real one.
NOW = 1_900_000_000
MEMBERS = {"id", "shown", "again", "answer", "works", "open", "verdicts", "next", "mark"}
JUDGED = {"working", "taken", "done", "stopped", "handed_off", "session_gone", "unheard", "rest"}


@pytest.fixture(scope="module")
def binary():
    return servicebin.build_host_binary()


# ----- the Python side

class Clock:
    """The `time` module with `time()` standing at `now`."""

    def __init__(self, now):
        self.now = now

    def time(self):
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


def set_clock(now):
    return mock.patch.object(reviewlib, "time", Clock(now))


def list_requests(vault):
    return sorted(reviewlib.review_dir(vault).glob("*.request.json"))


def cut_suffix(path):
    return path.name[: -len(".request.json")]


def read_python_entry(vault, path):
    request = reviewlib.read_json(path)
    shown, again = reviewlib.judge_status(path, request)
    located = reviewlib.locate(vault, request) if request else None
    questions = reviewlib.open_questions(vault, path, request, range(len(located[1]))) if located else None
    entry = {
        "id": cut_suffix(path), "shown": shown, "again": again,
        "answer": reviewlib.review_state(path, request, only=("answer",))["parts"]["answer"],
        "works": reviewlib.compass_works(path), "open": questions,
        "verdicts": reviewlib.current_verdicts(path, request) if request else {},
        "next": reviewlib.next_version(path, request) if request else None,
    }
    return json.loads(json.dumps(entry))


def read_python_status(vault, now):
    """`{id: entry}` of `reviewlib` for a folder that stands still. Each file is
    read once and the folder listed once."""
    directory = reviewlib.review_dir(vault)
    listing = reviewlib._make_listing(os.listdir(directory))
    with set_clock(now), mock.patch.object(reviewlib, "read_json", functools.cache(reviewlib.read_json)), \
            reviewlib.listed_by(directory, listing), reviewlib._share_later_requests(), reviewlib.resolved_once():
        return {cut_suffix(path): read_python_entry(vault, path) for path in list_requests(vault)}


# ----- the service's side

def read_service_status(binary, vault, now):
    done = subprocess.run(servicebin.build_command(binary) + ["parity", "status", str(vault), "--now", repr(now)],
                          capture_output=True, timeout=60, creationflags=NO_WINDOW)
    assert done.returncode == 0, f"parity status exited {done.returncode}: {done.stderr.decode('utf-8', 'replace')}"
    listed = json.loads(done.stdout.decode("utf-8"))
    assert all(set(entry) == MEMBERS for entry in listed), f"other members: {ascii(listed[:1])}"
    found = {entry["id"]: entry for entry in listed}
    assert len(found) == len(listed), "a review is listed twice"
    return found


def normalize(value):
    """`value` with one form for each number, and true apart from 1."""
    if isinstance(value, dict):
        return {key: normalize(member) for key, member in value.items()}
    if isinstance(value, list):
        return [normalize(member) for member in value]
    if isinstance(value, bool):
        return str(value)
    return int(value) if isinstance(value, float) and value.is_integer() else value


def diff_entry(got, want):
    """The members of `want` that `got` says differently."""
    wrong = [name for name in want if name != "again" and normalize(got[name]) != normalize(want[name])]
    a, b = got["again"], want["again"]
    if (a is None) != (b is None) or (a is not None and abs(a - b) > 0.001):
        wrong.append("again")
    return wrong


def diff_status(got, want):
    """What the service says differently from Python, as text; empty when
    nothing differs."""
    wrong = [f"only the service: {rid}" for rid in sorted(got.keys() - want.keys())]
    wrong += [f"only Python: {rid}" for rid in sorted(want.keys() - got.keys())]
    for rid in sorted(got.keys() & want.keys()):
        wrong += [f"{rid} {name}: service {ascii(got[rid][name])}, Python {ascii(want[rid][name])}"
                  for name in diff_entry(got[rid], want[rid])]
        mark = got[rid]["mark"]
        if not (isinstance(mark, str) and re.fullmatch("gone|[0-9a-f]{16}", mark)):
            wrong.append(f"{rid} mark: {ascii(mark)}")
    return "; ".join(wrong[:SHOWN])


def name_state(entry):
    """The judged state of an entry, `stored` for a status passed on as it
    stands, or None."""
    shown = entry["shown"]
    return None if shown is None else shown["state"] if shown.get("judged") else "stored"


# ----- parity status

def test_random_folders_read_as_python_reads_them(binary, tmp_path):
    """Adversarial where: a rule of the status, the answer part, the open
    questions, the verdicts or the next version differs on some combination of
    owners, turns, waiters, marks, counts and times."""
    count = max(SEEDS, int(os.environ.get("COMPASS_PARITY_SEEDS") or 0))
    drawn = 1_000_000 + secrets.randbelow(2**31)
    differ, seen = [], collections.defaultdict(set)
    for seed in [*range(count), drawn]:
        vault, now = servicevaults.build_worked_vault(tmp_path / f"p{seed}", seed)
        for look in (now, now + random.Random(seed).choice([700, 3 * 3600, 90_000])):
            want = read_python_status(vault, look)
            if seed != drawn:
                for entry in want.values():
                    seen["state"].add(name_state(entry))
                    seen["answer"].add(entry["answer"])
                    seen["works"].add(entry["works"])
                    seen["next"].add(entry["next"] and type(entry["next"]["id"]).__name__)
                    seen["again"].add(entry["again"] if entry["again"] in (None, 30) else "a count")
                    seen["open"].add(entry["open"] is None or bool(entry["open"]))
                    seen["verdicts"] |= set(entry["verdicts"].values())
                seen["request"] |= {reviewlib.read_json(path) is None for path in list_requests(vault)}
            wrong = diff_status(read_service_status(binary, vault, look), want)
            if wrong:
                differ.append(f"  seed {seed} at {look - now} s: {wrong}")
    assert seen == {
        "state": JUDGED | {"stored", None}, "answer": {"idle", "saved_waiting", "taken"}, "works": {True, False},
        "next": {None, "NoneType", "str"}, "again": {None, 30, "a count"}, "open": {True, False},
        "verdicts": {"approved", "changes"}, "request": {True, False}}, "the folders miss a case"
    assert not differ, (f"{len(differ)} looks differ (seed drawn this run: {drawn}; "
                        "servicevaults.build_worked_vault(<new folder>, <seed>) writes one again)\n"
                        + "\n".join(differ[:SHOWN]))


def make_turn(state, at, started=None, prior=None, ended=None, last="", pid=None):
    """A turn record; each time is a count of seconds before `NOW`."""
    def moment(ago):
        return None if ago is None else NOW - ago

    return {"state": state, "at": NOW - at, "started_at": moment(started), "prior_started_at": moment(prior),
            "ended_at": moment(at if state == "ended" else ended), "pid": pid, "last": last}


def write_work(reviews, word="changes", answered=5000, taken=5000, send=None, status=None, status_file=100, turn=None,
               waiter=None, settled=None, note=False, other=None, page=None, closed=False):
    """Review 2 with one answer, and what Compass left beside it. Times are
    seconds before `NOW`; `other` is that of a later review of the session."""
    name, text = ("probe.md", "# probe\n") if page is None else ("probe.html", page)
    documents = [reviews.page(name, text=text)]
    rid = reviews.request(2, documents, revisable=True, sent=NOW - 9000)

    def put(suffix, body="", ago=0):
        os.utime(reviews.put(f"{rid}.{suffix}", body), (NOW - ago, NOW - ago))

    put("verdict.json", {"id": rid, "verdict": word, "files": [], "at": format_utc(NOW - answered)})
    if taken is not None:
        put("verdict.taken", ago=taken)
    if send is not None:
        put("send.1.json", {"n": 1, "index": 0}, send)
        put("send.1.taken", ago=send)
    if status is not None:
        state, ago, counts = status
        put("progress.json", {"state": state, "text": "Words", "at": format_utc(NOW - ago), **counts}, status_file)
    if turn is not None:
        put("owner", "session")
        turns = reviews.vault / "tmp" / "turns"
        turns.mkdir()
        (turns / "session.json").write_text(json.dumps(turn), encoding="utf-8")
    if waiter is not None:
        put(f"waiter.{waiter}")
    if settled is not None:
        put("settled", settled)
    if note:
        put("notes.0.json", {"notes": [{"id": "n1", "messages": [{"author": "human", "text": "words"}]}]})
    if other is not None:
        reviews.request(3, [reviews.page("other.md", text="# other\n")], sent=NOW - other, session="session")
    if closed:
        put("closed")
    return rid


ENDED = make_turn("ended", 0)
LAST = "\u00e9\U0001f33f " * 200
# `(work, (state, seconds to the next look))`, and further members of the entry.
STORED_AGAIN, STORED = ("stored", 30), ("stored", None)
MOMENTS = {
    "working-a-second-under-ten-minutes": ({"status": ("working", 599, {})}, ("stored", 1)),
    "working-ten-minutes": ({"status": ("working", 600, {})}, ("stopped", None)),
    "a-marker-counts-as-progress": ({"status": ("working", 5000, {}), "taken": 599}, ("stored", 1)),
    "an-answer-counts-as-progress": ({"status": ("working", 5000, {}), "answered": 599}, ("stored", 1)),
    "ten-minutes-with-a-waiter": ({"status": ("working", 600, {}), "waiter": LIVE_PID}, STORED_AGAIN),
    "ten-minutes-with-a-dead-waiter": ({"status": ("working", 600, {}), "waiter": DEAD_PID}, ("stopped", None)),
    "woken-a-second-under-two-minutes": ({"taken": None, "turn": make_turn("woken", 119)}, (None, 30)),
    "woken-two-minutes": ({"taken": None, "turn": make_turn("woken", 120)}, ("unheard", None)),
    "quiet-a-second-under-a-quarter-hour": ({"turn": make_turn("running", 899)}, ("working", 30)),
    "quiet-a-quarter-hour": ({"turn": make_turn("running", 900)}, ("stopped", None)),
    "taken-a-second-under-ten-minutes": ({"taken": 599, "turn": make_turn("ended", 5000)}, ("taken", 1)),
    "taken-ten-minutes": ({"taken": 600, "turn": make_turn("ended", 5000)}, ("stopped", None)),
    "the-turn-ended-as-the-answer-was-taken": ({"taken": 100, "turn": make_turn("ended", 100)}, ("stopped", None)),
    "a-status-as-the-turn-began": (
        {"status": ("working", 100, {}), "turn": make_turn("running", 1, 100, 4000, 200)}, ("working", 30)),
    "a-status-before-the-turn-began": (
        {"status": ("working", 101, {}), "turn": make_turn("running", 1, 100, 4000, 200)}, ("stopped", None)),
    "the-first-turn-since-the-answer": (
        {"answered": 100, "taken": 50, "turn": make_turn("running", 1, 100, 101, 200)}, ("working", 30)),
    "the-second-turn-since-the-answer": (
        {"answered": 100, "taken": 50, "turn": make_turn("running", 1, 90, 100, 200)}, ("taken", 30)),
    "the-session-is-gone": ({"turn": make_turn("ended", 0, pid=DEAD_PID)}, ("session_gone", None)),
    "the-session-is-gone-and-a-waiter-waits": (
        {"turn": make_turn("closed", 0), "waiter": LIVE_PID}, (None, 30)),
    "settled": ({"settled": {"send": 0, "answers": 1}, "turn": ENDED}, ("rest", None)),
    "settled-before-the-answer": ({"settled": {"send": 0, "answers": 0}, "turn": ENDED}, ("stopped", None)),
    "settled-with-true-for-a-count": ({"settled": {"send": 0, "answers": True}, "turn": ENDED}, ("stopped", None)),
    "approved": ({"word": "approved", "turn": ENDED}, ("rest", None)),
    "a-send-with-no-open-note": ({"send": 4000, "turn": ENDED}, ("done", None)),
    "a-send-with-an-open-note": ({"send": 4000, "note": True, "turn": ENDED}, ("stopped", None)),
    "done-after-the-answer": (
        {"status": ("done", 10, {"after_answers": 1}), "turn": ENDED}, STORED, {"answer": "idle"}),
    "done-before-the-answer": (
        {"status": ("done", 10, {"after_answers": 0}), "turn": ENDED}, ("stopped", None), {"answer": "taken"}),
    "done-with-no-count-as-the-answer-was-taken": (
        {"status": ("done", 10, {}), "status_file": 5000}, STORED, {"answer": "idle"}),
    "done-with-no-count-before-the-answer-was-taken": (
        {"status": ("done", 10, {}), "status_file": 5001}, STORED, {"answer": "taken"}),
    "working-with-the-answers-done": (
        {"status": ("working", 10, {"answers_done": 1})}, ("stored", 590), {"answer": "idle"}),
    "a-review-asked-for-as-the-answer-came": ({"other": 5000, "turn": ENDED}, ("handed_off", 30)),
    "a-review-asked-for-before-the-answer": ({"other": 5001, "turn": ENDED}, ("stopped", None)),
    "closed-while-a-turn-runs": ({"turn": make_turn("running", 1), "closed": True}, ("rest", None)),
    "the-last-words-of-the-turn": (
        {"turn": make_turn("ended", 0, last=LAST)}, ("stopped", None), {"last": " ".join(LAST.split())[:240]}),
    "a-second-under-a-day": ({"answered": DAY - 1, "taken": DAY - 1}, (None, None), {"next": {"id": None}}),
    "a-day": ({"answered": DAY, "taken": DAY}, (None, None), {"next": None}),
    "guesses-follow-the-answer-of-their-card": (
        {"page": "".join(f'<fieldset data-answer-id="{key}"></fieldset>' for key in ("a.g10", "b", "a", "a.g2"))},
        (None, None), {"open": {"0": ["a", "a.g2", "a.g10", "b"]}}),
}


@pytest.mark.parametrize("name", MOMENTS)
def test_each_state_and_wait_starts_at_its_own_second(binary, tmp_path, name):
    """Adversarial where: a wait ends one second off, on the real clock, or is
    counted from another file; or one way to a state is missed."""
    work, expected, *more = MOMENTS[name]
    reviews = servicevaults.Reviews(tmp_path)
    rid = write_work(reviews, **work)
    want = read_python_status(reviews.vault, NOW)
    entry = {**want[rid], "last": (want[rid]["shown"] or {}).get("last")}
    assert (name_state(entry), entry["again"]) == expected
    for member, value in (more[0] if more else {}).items():
        assert entry[member] == value
    wrong = diff_status(read_service_status(binary, reviews.vault, NOW), want)
    assert not wrong, wrong


# ----- the folders of test_review_stalled.py

STALLED = {f"{case.__class__.__name__}.{case._testMethodName}": (case.__class__, case._testMethodName)
           for suite in unittest.defaultTestLoader.loadTestsFromModule(test_review_stalled) for case in suite
           if isinstance(case, test_review.ReviewProject)}


_committed = {}


@pytest.fixture
def committed(tmp_path_factory):
    """`(folder, commit)`: the repository that the setup of a stalled case makes,
    so that every later case takes a copy of it. It is made once, inside a test,
    where the suite's guards against browsers and services hold."""
    if _committed:
        return _committed["made"]
    held = tmp_path_factory.mktemp("committed") / "git"

    class Probe(test_review_stalled.StoppedAfterAVerdict):
        def runTest(self):
            shutil.copytree(self.tmp / ".git", held, ignore=shutil.ignore_patterns("hooks"))
            self.head = self.git("rev-parse", "HEAD").stdout

    case = Probe()
    case.debug()
    _committed["made"] = held, case.head
    return _committed["made"]


def copy_repository(committed):
    """A stand-in for the `git` of a case during its setup."""
    held, head = committed

    def git(self, *args):
        if args[0] == "init":
            shutil.copytree(held, self.tmp / ".git")
        return subprocess.CompletedProcess(args, 0, head if args[0] == "rev-parse" else "", "")
    return git


@pytest.mark.parametrize("name", STALLED)
def test_the_folder_of_a_stalled_case_reads_the_same(binary, committed, shared_review_service, monkeypatch, name):
    """Adversarial where: a folder on which the Python rules once went wrong
    reads otherwise in Rust, at any step where the case reads it."""
    kind, method = STALLED[name]
    case, compared, inside = kind(method), [], []

    def compare(vault, now):
        now = time.time() if now is None else now
        want = read_python_status(vault, now)
        wrong = diff_status(read_service_status(binary, vault, now), want)
        assert not wrong, f"look {len(compared) + 1}: {wrong}"
        compared.append(vault)

    def watch(function):
        """`function`, with the folder compared before a call the case makes."""
        def call(path, *args, **options):
            if inside or threading.current_thread() is not threading.main_thread():
                return function(path, *args, **options)
            inside.append(function)
            try:
                compare(reviewlib.vault_of_request(path), options.get("now"))
                return function(path, *args, **options)
            finally:
                inside.pop()
        return call

    set_up, run = case.setUp, getattr(case, method)

    def start():
        with monkeypatch.context() as patch:
            if issubclass(kind, test_review_stalled.ServeProject):
                patch.setattr(test_review.ReviewProject, "git", copy_repository(committed))
            set_up()
        for function in ("read_shown_status", "review_state", "compass_works"):
            monkeypatch.setattr(reviewlib, function, watch(getattr(reviewlib, function)))

    def run_and_compare():
        run()
        inside.append(run)
        compare(case.vault, None)

    case.setUp, case.shared_review_service = start, shared_review_service
    setattr(case, method, run_and_compare)
    case.debug()
    assert compared


# ----- the mark of a bar

def answer_question(reviews, rid):
    reviews.notes(rid, {"q1": {"choice": "yes"}})


def save_draft(reviews, rid):
    reviews.put(f"{rid}.notes.0.json", {"notes": [], "answers": {"q1": {"choice": "yes"}}, "draft": "half a word"})


def write_progress(text):
    return lambda reviews, rid: reviews.put(f"{rid}.progress.json", {"state": "working", "text": text})


def approve(reviews, rid):
    reviews.answer(rid, at=format_utc(NOW - 60), taken=False)


def revise(reviews, rid):
    entry = {"file": "f", "read": True, "index": 0}
    reviews.put(f"{rid}.revision.0.1.json",
                {"id": rid, "verdict": "changes", "files": [entry], "at": format_utc(NOW - 50)})


def take_all(reviews, rid):
    for name in ("verdict", "revision.0.1"):
        reviews.put(f"{rid}.{name}.taken")


# `(change, whether the bar shows something else after it)`, one after the other on one review.
MARK_STEPS = {
    "nothing": (lambda reviews, rid: None, False),
    "seen": (lambda reviews, rid: reviews.put(f"{rid}.seen"), False),
    "a question answered": (answer_question, True),
    "a draft": (save_draft, False),
    "progress": (write_progress("One"), True),
    "other words": (write_progress("Two"), True),
    "a verdict": (approve, True),
    "a revision": (revise, True),
    "the answers taken": (take_all, True),
    "a send": (lambda reviews, rid: reviews.put(f"{rid}.send.1.json", {"n": 1, "index": 0}), True),
    "a review of another document": (
        lambda reviews, rid: reviews.request(3, [reviews.page("other.html")]), False),
    "closed": (lambda reviews, rid: reviews.put(f"{rid}.closed"), True),
    "a next version": (lambda reviews, rid: reviews.request(4, ["specs/probe.html"]), True),
    "a request cut short": (lambda reviews, rid: reviews.put(f"{rid}.request.json", '{"id": '), True),
}


def test_a_mark_changes_exactly_with_what_the_bar_shows(binary, tmp_path):
    """Adversarial where: a page reloads its bar for a change it does not show,
    keeps a bar that is out of date, or every run gives another mark."""
    reviews = servicevaults.Reviews(tmp_path)
    rid = reviews.request(2, [reviews.page("probe.html")], revisable=True)
    marks, wrong = [None, None], []
    for name, (change, shows) in {"start": MARK_STEPS["nothing"], **MARK_STEPS}.items():
        change(reviews, rid)
        with set_clock(NOW):
            found = [reviewserve.Service(reviews.vault).bar_mark(rid),
                     read_service_status(binary, reviews.vault, NOW)[rid]["mark"]]
        if name != "start":
            assert (found[0] != marks[0]) == shows, f"Python's mark after {name}"
            if (found[1] != marks[1]) != shows:
                wrong.append(f"{name}: {marks[1]} then {found[1]}")
        marks = found
    assert marks[0] == "gone"
    if marks[1] != "gone":
        wrong.append(f"a request cut short: {marks[1]}")
    assert not wrong, wrong


# ----- parity waitlist

class ServiceList:
    """One `parity waitlist` process; `ask` gives its answer to one command."""

    def __init__(self, binary, vault, now=NOW):
        self.process = subprocess.Popen(
            servicebin.build_command(binary) + ["parity", "waitlist", str(vault), "--now", repr(now)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        self.lines = queue.Queue()
        threading.Thread(target=self.read_lines, daemon=True).start()

    def read_lines(self):
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def ask(self, *command, seconds=60):
        with contextlib.suppress(OSError):
            self.process.stdin.write(json.dumps(command).encode("ascii") + b"\n")
            self.process.stdin.flush()
        try:
            line = self.lines.get(timeout=seconds)
        except queue.Empty:
            pytest.fail(f"no answer to {command[0]} within {seconds} s")
        if line is None:
            error = self.process.stderr.read().decode("utf-8", "replace")
            pytest.fail(f"parity waitlist exited {self.process.wait(10)} at {command[0]}: {error}")
        return json.loads(line)

    def page(self, offset=0, but=None):
        return self.ask("page", offset, but)

    def __enter__(self):
        return self

    def __exit__(self, kind, *_):
        with contextlib.suppress(OSError):
            self.process.stdin.close()
        try:
            code = self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            code = self.process.wait()
        self.process.stdout.close()
        self.process.stderr.close()
        assert kind is not None or code == 0, f"parity waitlist ended with {code} at the end of its input"


class PythonList:
    """`reviewserve`'s waiting list of a folder, asked as `ServiceList` is. Its
    versions start from the real clock."""

    def __init__(self, vault):
        self.service = reviewserve.Service(vault)
        self.index = self.service.index()

    def page(self, offset=0, but=None):
        items, count = self.index.read_waiting_page(but, offset, SHOWN_AT_ONCE)
        return {"version": self.index.version, "count": count, "items": [list(pair) for pair in items]}


def compare_news(got, want, first):
    """What differs between two answers to `news`; `first` holds the first
    version of each side, the service's and Python's."""
    if got is None or want is None:
        return [] if got is want else [f"service {ascii(got)}, Python {ascii(want)}"]
    sides = [{**news, "seen": news["seen"] - start, "remove": sorted(news["remove"])}
             for news, start in zip((got, want), first)]
    return [f"{name}: service {ascii(sides[0].get(name))}, Python {ascii(value)}"
            for name, value in sides[1].items() if normalize(sides[0].get(name)) != normalize(value)]


def write_waiting(tmp_path, count):
    """`count` waiting reviews of one document each. The higher a number, the
    older its request file; every third one shares the time of the one before."""
    reviews = servicevaults.Reviews(tmp_path)
    rids = [reviews.request(n, [reviews.page(f"d{n}.md", text="# d\n")], sent=NOW - 60 * (n - (n % 3 == 0)))
            for n in range(1, count + 1)]
    return reviews, rids


def order_newest_first(reviews, rids):
    def read_place(rid):
        return (reviews.review / f"{rid}.request.json").stat().st_mtime_ns, rid
    return sorted(rids, key=read_place, reverse=True)


def test_a_waiting_page_holds_twenty_newest_first(binary, tmp_path):
    """Adversarial where: the order is that of the ids, a page repeats or skips
    a review at its edge, the reader's own review is counted, or the first
    version is not the clock's milliseconds."""
    reviews, rids = write_waiting(tmp_path, 41)
    ordered = order_newest_first(reviews, rids)
    own = ordered[7]
    others = [rid for rid in ordered if rid != own]
    wrong = []
    with ServiceList(binary, reviews.vault) as service, set_clock(NOW):
        python = PythonList(reviews.vault)
        for but, listed in ((None, ordered), (own, others), ("20200101T000000-aaaaaa", ordered)):
            for offset in (0, 19, 20, 21, 40, 41):
                got, want = service.page(offset, but), python.page(offset, but)
                assert [rid for rid, _ in want["items"]] == listed[offset: offset + SHOWN_AT_ONCE]
                if (got["items"], got["count"]) != (want["items"], want["count"]):
                    wrong.append(f"page {offset} but {but}: {ascii(got)[:200]}")
        version = service.page()["version"]
    assert not wrong, wrong[:SHOWN]
    assert NOW * 1000 <= version <= NOW * 1000 + len(rids) + 1


def join(count, sent=0, start=100):
    """`count` new reviews, whose request files are `sent` seconds older than
    `NOW`."""
    def change(reviews, rids):
        return [f"{reviews.request(start + n, [reviews.page(f'j{n}.md', text='# j')], sent=NOW - sent)}.request.json"
                for n in range(count)]
    return change


def close(*positions):
    def change(reviews, rids):
        return [reviews.put(f"{rids[position]}.closed").name for position in positions]
    return change


def retitle(reviews, rids):
    reviews.request(4, ["specs/d4.md"], sent=NOW - 240, title="Another\n title")
    return [f"{rids[3]}.request.json"]


def name_oddly(reviews, rids):
    """A waiting review whose id is no name an address can hold."""
    path = reviews.put("a b.request.json", {"id": "a b", "file": "specs/d1.md", "surface": "web"})
    os.utime(path, (NOW, NOW))
    return ["a b.request.json"]


# `(changes of a list of 25, what the bar of the newest review is told)`: "nothing", "reset", or how many
# reviews are added and removed.
NEWS = {
    "nothing-changed": ([], "nothing"),
    "a-file-that-changes-no-entry": ([lambda reviews, rids: [reviews.put(f"{rids[5]}.seen").name]], "nothing"),
    "one-joins-as-the-newest": ([join(1)], (1, 0)),
    "one-joins-as-the-oldest": ([join(1, sent=9000)], (21, 0)),
    "one-leaves": ([close(5)], (20, 1)),
    "the-reader-s-own-leaves": ([close(0)], (20, 0)),
    "one-takes-another-title": ([retitle], (20, 0)),
    "one-joins-and-leaves": (
        [join(1), lambda reviews, rids: [reviews.put(f"{reviews.name(100)}.closed").name]], (20, 1)),
    "twenty-join": ([join(20)], (20, 0)),
    "twenty-one-join": ([join(21)], "reset"),
    "twenty-one-leave": ([close(*range(1, 22))], (3, 21)),
    "an-id-that-is-no-name": ([name_oddly], "nothing"),
}


# A listing names no file that was written again in place.
@pytest.mark.parametrize("name, told", [(name, told) for name in NEWS for told in ("changed", "sync")
                                        if (name, told) != ("one-takes-another-title", "sync")])
def test_a_bar_is_told_what_changed(binary, tmp_path, name, told):
    """Adversarial where: a bar gets a list with a hole in it, keeps a review
    that left, is told of its own review, or is sent every review of a long list
    as if each were new."""
    changes, expected = NEWS[name]
    reviews, rids = write_waiting(tmp_path, 25)
    with ServiceList(binary, reviews.vault) as service, set_clock(NOW):
        python = PythonList(reviews.vault)
        first = service.page()["version"], python.page()["version"]
        for change in changes:
            names = change(reviews, rids)
            if told == "changed":
                service.ask("changed", *names)
                python.index.update(names)
            else:
                service.ask("sync")
                python.index.sync()
        want = python.service.waiting_news(rids[0], first[1])
        found = "nothing" if want is None else "reset" if want["reset"] else (len(want["add"]), len(want["remove"]))
        assert found == expected
        wrong = compare_news(service.ask("news", first[0], rids[0]), want, first)
        ahead = service.ask("news", service.page()["version"] + 1, rids[0])
    assert not wrong, wrong
    assert ahead and ahead["reset"], f"a version above the list's: {ascii(ahead)[:200]}"


class Walk:
    """Random changes of one review folder, the same for the same seed."""

    def __init__(self, tmp_path, seed):
        self.rng = random.Random(seed)
        self.reviews, self.rids = write_waiting(tmp_path, 23)
        self.number = 200

    def ask(self):
        """A review of one or two documents, some of them held by an earlier
        review, some with a question."""
        self.number += 1
        names = self.rng.sample(["d1.md", "d2.md", "p1.html", "p2.html"], self.rng.randint(1, 2))
        files = [f"specs/{name}" for name in names]
        rid = self.reviews.request(self.number, files, sent=NOW - self.rng.randint(0, 25) * 60,
                                   revisable=self.rng.random() < 0.8)
        self.rids.append(rid)
        return [f"{rid}.request.json"]

    def flip(self, suffix, body=""):
        """Write a file of a review, or take it away when it is there."""
        name = f"{self.rng.choice(self.rids)}.{suffix}"
        path = self.reviews.review / name
        if path.exists():
            path.unlink()
        else:
            self.reviews.put(name, body)
        return [name]

    def answer(self):
        rid = self.rng.choice(self.rids[-8:])
        self.reviews.answer(rid, at=format_utc(NOW - self.rng.choice([60, 2 * DAY])))
        return [f"{rid}.verdict.json", f"{rid}.verdict.taken"]

    def answer_question(self):
        rid = self.rng.choice(self.rids[-8:])
        self.reviews.notes(rid, {"q1": {"choice": self.rng.choice(["yes", "-"])}}, index=self.rng.randint(0, 1))
        return [path.name for path in self.reviews.review.glob(f"{rid}.notes.*.json")]

    def write_page(self):
        name = self.rng.choice(["p1.html", "p2.html"])
        self.reviews.page(name, ids=self.rng.choice([("q1",), (), ("q1", "q2")]))
        return []

    def withdraw(self):
        path = self.reviews.review / f"{self.rng.choice(self.rids)}.request.json"
        path.unlink(missing_ok=True)
        return [path.name]

    def step(self):
        """The names of the files of the review folder that one change wrote."""
        moves = [self.ask] * 4 + [self.answer] * 4 + [self.answer_question] * 2 + [self.write_page] * 2 + [
            self.withdraw, lambda: self.flip("closed"), lambda: self.flip("closed"), lambda: self.flip("moved.0")]
        return self.rng.choice(moves)()


@pytest.mark.parametrize("seed", range(6))
def test_a_list_kept_up_equals_python_after_every_change(binary, tmp_path, seed):
    """Adversarial where: a list kept by the names of changed files drifts from
    the folder: a review replaced, answered, withdrawn or with a page rewritten
    stays, or its version rises for no change or not for one."""
    walk, wrong, entered = Walk(tmp_path, seed), [], set()
    for name in ("p1.html", "p2.html"):
        walk.reviews.page(name)
    with ServiceList(binary, walk.reviews.vault) as service, set_clock(NOW):
        python = PythonList(walk.reviews.vault)
        first = service.page()["version"], python.page()["version"]
        for step in range(40):
            names = walk.step()
            service.ask("changed", *names)
            service.ask("sync")
            python.index.update(names)
            python.index.sync()
            got, want = service.page(), python.page()
            entered.add(want["version"] - first[1])
            if (got["items"], got["count"], got["version"] - first[0]) != (
                    want["items"], want["count"], want["version"] - first[1]):
                wrong.append(f"step {step}, page: {ascii(got)[:150]}, Python {ascii(want)[:150]}")
            back, but = walk.rng.randint(0, want["version"] - first[1]), walk.rng.choice(walk.rids)
            news = compare_news(service.ask("news", first[0] + back, but),
                                python.service.waiting_news(but, first[1] + back), first)
            wrong += [f"step {step}, news since {back}: {line}" for line in news]
            if wrong:
                break
        listed = [entry["id"] for entry in reviewlib.list_waiting_reviews(walk.reviews.vault)]
        assert wrong or set(listed) == set(python.index.waiting), "Python's own two lists differ"
    assert not wrong, wrong[:SHOWN]
    assert len(entered) > 10, "the walk changed too little"


def test_the_list_keeps_4096_changes(binary, tmp_path):
    """Adversarial where: the history is shorter, so a page that was away for a
    moment draws its whole list again, or has no end."""
    reviews, rids = write_waiting(tmp_path, 8)
    names = [f"{rid}.closed" for rid in rids]
    with ServiceList(binary, reviews.vault) as service:
        start = service.page()["version"]
        for turn in range(HISTORY // len(names)):
            for name in names:
                if turn % 2:
                    (reviews.review / name).unlink()
                else:
                    reviews.put(name)
            version = service.ask("changed", *names)["version"]
        held = service.ask("news", start, None)
        reviews.put(names[0])
        service.ask("changed", names[0])
        past, recent = service.ask("news", start, None), service.ask("news", start + 1, None)
    assert version == start + HISTORY
    assert (held["reset"], len(held["add"]), held["remove"]) == (False, len(rids), [])
    assert past["reset"] is True and recent["reset"] is False


def test_a_list_built_again_resets_every_page_drawn_before(binary, tmp_path):
    """Adversarial where: the new list starts from the clock below a version it
    gave before, or at it, so an old page is told nothing and keeps a review that
    left while no page was open."""
    reviews, rids = write_waiting(tmp_path, 4)
    given, wrong = [], []
    with ServiceList(binary, reviews.vault) as service:
        given.append(service.page()["version"])
        for closed in range(3):
            for _ in range(5):
                marker = reviews.put(f"{rids[0]}.closed")
                given.append(service.ask("changed", marker.name)["version"])
                marker.unlink()
                given.append(service.ask("changed", marker.name)["version"])
            assert service.ask("drop") is None
            if closed:
                reviews.put(f"{rids[closed]}.closed")
            left = order_newest_first(reviews, [rids[0], *rids[closed + 1:]])
            for seen in sorted({given[0], given[-1], max(given)}):
                news = service.ask("news", seen, None)
                if not (news and news["reset"] and news["seen"] > max(given)
                        and [rid for rid, _ in news["add"]] == left and news["count"] == len(left)):
                    wrong.append(f"build {closed + 2}, seen {seen - given[0]}: {ascii(news)}")
            given.append(service.page()["version"])
    assert len(set(given)) == len(given), "a version was given twice"
    assert not wrong, wrong[:SHOWN]
