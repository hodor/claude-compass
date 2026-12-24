"""The live updates of both review services: the event stream of an open page,
`GET /r/<id>/<i>/<token>/events[?page=<hash>]`, and the request a review bar
keeps open, `GET /r/<id>/<token>/live?page=<page id>[&seen=<version>&at=<mark>]`.

Each case runs on the Python service and on the Rust one through `servicepair`.
A test whose name ends in `_in_the_machine_service` is about the Rust service
alone, and its docstring says why.

What a stream sends. A message is a frame of `data: <JSON>` lines with no event
name. The Rust service opens a stream with one named frame, `hello`, which a page
does not hear; any other named frame is a fault. Messages are compared as values,
so the order of the members of an object is free, and every time text is left
out, because each copy of the project is changed at its own time.

What a bar is told. A version of the waiting list is compared by how far it is
from the one the bar was drawn with, and a mark only as another one than the bar
had, or as `gone`.

Times. No case needs a clock of its own. A status that time alone changes comes
from files dated back, so that its second is `STALL_LEAD` seconds away.

The limits are those the plan gives the machine's service: 20 KB of private
memory for an open page beside its notes, 0.05 s of processor time in 60 s with
nothing happening, 200 ms from a reply to the page. A page whose unsent bytes
pass 16 MB is closed, the limit `reviewloop.BACKLOG_BYTES` has.

Adversarial themes: a message told twice, or never, or before the one it rests
on; a page that hears of another review; a change made while no page was there; a
status that waits for a file to change; a poll in place of a wait; a page that
stops reading and keeps the memory or the turn of the others.
"""

import concurrent.futures
import contextlib
import hashlib
import http.client
import json
import os
import re
import socket
import sys
import threading
import time
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.servicepair import Accepted, Side, compare, open_side, rust_service  # noqa: E402, F401
from tests.servicevaults import Reviews  # noqa: E402
from tests.test_review_machine_faults import BlockedFile  # noqa: E402
from tests.test_review_serve_projects import (  # noqa: E402
    WINDOWS_ONLY,
    refused_to_be_listed,
    remove_folder,
    renames_within,
    template,  # noqa: F401  (fixture)
    wait_until,
    world,  # noqa: F401  (fixture)
)
from tests.test_service_build import read_linux_counters, read_windows_counters  # noqa: E402

KB = 1024
MB = 1024 * KB
# The longest a message that is due may take to arrive before the case fails.
ARRIVE = 5.0
# How long a page is listened to for a message that must not come.
QUIET = 0.3
REPLY_LIMIT = 0.2
# The seconds until the status of a stopped agent is due.
STALL_LEAD = 3
BACKLOG = 16 * MB
OPEN_PAGES = 1000
PAGE_MEMORY = 20 * KB
IDLE_CPU_SHARE = 0.05 / 60
IDLE_WINDOW = 20
SESSION = "session-one"
TIME_TEXT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(\+00:00|Z)")
OWN_TIMES = Accepted("each copy of the project is changed at its own time",
                     lambda value: TIME_TEXT.sub("<time>", value) if isinstance(value, str) else value)


# -- the project --------------------------------------------------------------

def make_message(text, author="human", at="2026-01-01T10:00:00+00:00"):
    return {"author": author, "at": at, "text": text}


def make_note(text="words of n1", note_id="n1"):
    return {"id": note_id, "kind": "comment", "anchor": {"card_id": "c1", "card": "Intro", "quote": "words"},
            "resolved": False, "deleted": False, "messages": [make_message(text)]}


def build_project(folder, count=1):
    """A project of `count` reviews that wait on the human, each of one page of
    its own with one note. Review `i` is `Reviews.name(i)`, from 1. An answered one
    stays open, because Compass can revise its page."""
    reviews = Reviews(folder)
    now = time.time()
    for number in range(1, count + 1):
        page = reviews.page(f"p{number}.html", text="<html><body>page</body></html>")
        rid = reviews.request(number, [page], sent=now - 1000 + number, revisable=True)
        reviews.put(f"{rid}.notes.0.json", {"notes": [make_note()], "status": None, "tour": []})
    return folder


def succeeds(action, *args):
    """Whether `action(*args)` was carried out; on Windows a file that another
    program has open refuses it."""
    try:
        action(*args)
        return True
    except OSError:
        return False


def write_whole(path, data):
    """Puts `data` at `path` by one rename."""
    beside = path.with_name(path.name + ".test.tmp")
    beside.write_bytes(data)
    assert wait_until(lambda: succeeds(os.replace, beside, path), 5), f"{path} is held open"


class Review:
    """Review `number` of the project that `side` serves: its files, and the
    streams of its page, which is in the folder `folder`."""

    def __init__(self, side, number=1, folder="specs"):
        self.side = side
        self.number = number
        self.rid = Reviews.name(number)
        self.path = reviewlib.review_dir(side.vault) / f"{self.rid}.request.json"
        self.notes = reviewlib.notes_path(self.path, 0)
        self.page = side.vault / folder / f"p{number}.html"

    def hash(self):
        return hashlib.sha256(self.page.read_bytes()).hexdigest()

    def open(self, query=None):
        """A new stream of the page as its file is now, or with `query`."""
        return Stream(self.side, self.number, f"?page={self.hash()}" if query is None else query)

    def change(self, edit):
        """Writes the notes file once, after `edit(body)`."""
        body = json.loads(self.notes.read_text(encoding="utf-8"))
        edit(body)
        write_whole(self.notes, json.dumps(body).encode("ascii"))

    def reply(self, text="an answer"):
        reviewlib.reply(self.path, "n1", text)

    def progress(self, state, text="words", **options):
        reviewlib.set_progress(self.path, state, text, **options)

    def answer(self, word="changes"):
        reviewlib.answer_document(self.path, reviewlib.read_json(self.path), 0, word, "rework it")

    def list_answers(self):
        return reviewlib._answer_files(self.path, reviewlib.read_json(self.path))

    def take_answers(self):
        for answer in self.list_answers():
            reviewlib.marker_of(answer).write_bytes(b"")

    def send(self):
        """A send of the page's notes, handed on to Compass."""
        body = {"id": self.rid, "n": 1, "index": 0, "file": f"specs/{self.page.name}",
                "at": "2026-01-09T10:00:00+00:00"}
        sent = self.path.with_name(f"{self.rid}.send.1.json")
        reviewlib.marker_of(sent).write_bytes(b"")
        write_whole(sent, json.dumps(body).encode("ascii"))

    def rebuild(self):
        write_whole(self.page, b"<html><body>rebuilt</body></html>")

    def close(self):
        reviewlib.closed_path(self.path).write_bytes(b"")

    def withdraw(self):
        assert wait_until(lambda: succeeds(self.path.unlink), 5), f"{self.path} is held open"

    def ask(self):
        """Writes the request of the review, for a page of its own."""
        self.page.write_bytes(b"<html><body>page</body></html>")
        file = f"specs/{self.page.name}"
        body = {"id": self.rid, "surface": "web", "file": file, "files": [{"file": file}],
                "title": f"Review {self.number}", "revisable": True}
        write_whole(self.path, json.dumps(body).encode("ascii"))


# -- the requests a page holds ------------------------------------------------

def connect(port, path, receive_bytes=None):
    """A socket on which `GET path` was sent."""
    sock = socket.socket()
    if receive_bytes is not None:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, receive_bytes)
    sock.settimeout(10)
    sock.connect(("127.0.0.1", port))
    sock.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode("ascii"))
    return sock


def hang_up(sock):
    with contextlib.suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)
    sock.close()


class Stream:
    """One open event stream, read on a thread. `heard` holds `(arrival,
    message)`, `named` the event names of the frames a page does not hear."""

    def __init__(self, side, number=1, query=""):
        self.sock = connect(side.port, side.page(Reviews.name(number), 0, "/events" + query))
        self.reply = http.client.HTTPResponse(self.sock)
        self.reply.begin()
        assert self.reply.status == 200, f"the stream was refused with {self.reply.status}"
        self.heard, self.named = [], []
        self.taken = 0
        self.ended = False
        self.news = threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        name, data = None, []
        with contextlib.suppress(OSError, ValueError, http.client.HTTPException, AttributeError):
            self.sock.settimeout(None)
            while line := self.reply.readline():
                field, _, value = line.decode("utf-8").rstrip("\r\n").partition(": ")
                if field == "event":
                    name = value
                elif field == "data":
                    data.append(value)
                elif not field and data:
                    message = json.loads("\n".join(data))
                    with self.news:
                        if name is None:
                            self.heard.append((time.monotonic(), message))
                        else:
                            self.named.append(name)
                        self.news.notify_all()
                    name, data = None, []
        with self.news:
            self.ended = True
            self.news.notify_all()

    def wait_for(self, check, seconds):
        with self.news:
            return self.news.wait_for(check, seconds)

    def list_untaken(self):
        return [message for _, message in self.heard[self.taken:]]

    def take(self):
        """The messages that arrived since the last call."""
        with self.news:
            fresh = self.list_untaken()
            self.taken = len(self.heard)
        return fresh

    def read_to(self, kind, seconds=ARRIVE, settle=0.1):
        """The messages from the last one taken to the first of type `kind`, and
        those that follow it within `settle`."""
        def is_there():
            return any(message.get("type") == kind for message in self.list_untaken())

        self.wait_for(lambda: is_there() or self.ended, seconds)
        if not is_there():
            raise AssertionError(f"no {kind} reached the page in {seconds} s; it heard "
                                 f"{[message.get('type') for message in self.list_untaken()]}"
                                 + (", and the stream ended" if self.ended else ""))
        time.sleep(settle)
        return self.take()

    def listen(self, seconds=QUIET):
        """The messages that have not been taken once `seconds` have passed."""
        time.sleep(seconds)
        return self.take()

    def has_ended(self, seconds=ARRIVE):
        return bool(self.wait_for(lambda: self.ended, seconds))

    def leave(self):
        hang_up(self.sock)


class Bar:
    """One live request of a review bar, held until it is answered."""

    made = 0

    def __init__(self, side, number=1, seen=None, mark=None):
        Bar.made += 1
        query = f"?page=bar{Bar.made:08d}" + ("" if seen is None else f"&seen={seen}")
        query += "" if mark is None else f"&at={mark}"
        self.sock = connect(side.port, side.bar(Reviews.name(number), "/live" + query))

    def is_answered(self, seconds=ARRIVE):
        self.sock.settimeout(seconds)
        try:
            return bool(self.sock.recv(1, socket.MSG_PEEK))
        except TimeoutError:
            return False

    def read(self, seconds=ARRIVE):
        """The news the request was answered with, or None when it is still held
        after `seconds`."""
        if not self.is_answered(seconds):
            return None
        self.sock.settimeout(ARRIVE)
        reply = http.client.HTTPResponse(self.sock)
        reply.begin()
        body = reply.read()
        assert reply.status == 200, f"the live request was refused with {reply.status}: {body[:200]!r}"
        return json.loads(body)

    def leave(self):
        hang_up(self.sock)


@contextlib.contextmanager
def open_pages(*held):
    """Closes the requests `held`, and each one added to the list it gives."""
    pages = list(held)
    try:
        yield pages
    finally:
        for page in pages:
            page.leave()


def read_drawn(side, number=1):
    """`(version, mark, count)` a bar of the review would be drawn with now: a
    request that names an old version is given the whole list, and one that names
    another mark the present one."""
    with open_pages(Bar(side, number, seen=1), Bar(side, number, mark="0")) as (listed, marked):
        news, changed = listed.read(), marked.read()
        assert news and news.get("waiting"), f"a bar with an old list is told nothing: {news}"
        assert changed and changed.get("changed"), f"a bar with another mark is told nothing: {changed}"
        return news["waiting"]["seen"], changed["changed"], news["waiting"]["count"]


def list_types(messages):
    return [message["type"] for message in messages]


# -- the event stream ---------------------------------------------------------

def edit_all_at_once(body):
    """A reply, a tour, a done status and a proposed move, in one write."""
    note = body["notes"][0]
    text = "a line\nand \u2028 \U0001f600 </script> \ud83d"
    note["messages"].append(make_message(text, "compass", "2027-01-01T10:00:00Z"))
    note["proposal"] = {"card_id": "c9", "at": "2027-01-01T10:00:01Z"}
    body["tour"] = [{"note": "n1", "text": "Changed again."}]
    body["status"] = {**body["status"], "state": "done", "text": "All of it"}


def edit_nothing_new(body):
    """What the page shows by itself, or shows already."""
    body["draft"] = "half a sent"
    body["notes"][0]["resolved"] = True
    body["status"] = dict(reversed(body["status"].items()))


# name: (what is done, the last message it brings, every type it brings)
SCRIPT = {
    "a reply": (lambda r: r.reply(), "replies", ["replies"]),
    "a working status": (lambda r: r.progress("working", "Reading", step=1, of=3), "status", ["status"]),
    "a note cleared of its confidence": (
        lambda r: r.change(lambda body: body["notes"][0].update(confidence=None)), "replies", ["replies"]),
    "a change with nothing to tell": (lambda r: r.change(edit_nothing_new), None, []),
    "a tour": (lambda r: reviewlib.set_tour(r.path, [{"note": "n1", "text": "Changed."}]), "tour", ["tour"]),
    "a done status": (lambda r: r.progress("done", "Ready"), "status", ["status"]),
    "an answer": (lambda r: r.answer("changes"), "answer-state", ["answer-state"]),
    "the answer handed on": (lambda r: r.take_answers(), "answer-state", ["answer-state"]),
    "work on the answer": (lambda r: r.progress("working", "Rework"), "status", ["status"]),
    "a second answer": (lambda r: r.answer("approved"), "answer-state", ["answer-state"]),
    "a proposed move": (lambda r: reviewlib.propose_move(r.path, "n1", "c2"), "move-proposal",
                        ["replies", "move-proposal"]),
    "everything in one write": (lambda r: r.change(edit_all_at_once), "move-proposal",
                                ["replies", "tour", "status", "move-proposal"]),
    "the review closed": (lambda r: r.close(), "finished", ["finished"]),
}


def test_a_stream_tells_each_step_of_a_review_once_and_in_order(open_side, tmp_path):
    """Adversarial where: a step is told twice or not at all, a status leaves
    before the reply or the tour it speaks of, or a stream goes on after
    `finished`."""
    side = open_side(build_project(tmp_path / "project"))

    def case(side):
        review = Review(side)
        with open_pages(review.open()) as (stream,):
            told = {"the opening": stream.read_to("answer-state")}
            for name, (act, last, _) in SCRIPT.items():
                act(review)
                told[name] = stream.listen() if last is None else stream.read_to(last)
            assert stream.has_ended(), "the stream of a closed review stays open"
            told["after the end"] = stream.take()
            assert stream.named in ([], ["hello"]), f"frames with a name: {stream.named}"
        return told

    told = compare(side, case, accepted=[OWN_TIMES])
    wanted = {name: types for name, (_, _, types) in SCRIPT.items()}
    assert {name: list_types(messages) for name, messages in told.items()} == {
        "the opening": ["replies", "answer-state"], **wanted, "after the end": []}


def run_rebuilt_at_work(review):
    review.send()
    review.progress("working", "Answering")
    with open_pages(review.open()) as (stream,):
        told = [stream.read_to("status")]
        review.rebuild()
        review.reply()
        told += [stream.read_to("replies", settle=QUIET)]
        review.progress("done", "Ready")
        told += [stream.read_to("page-changed")]
        assert stream.has_ended(), "the stream goes on after page-changed"
        return told + [stream.take()]


def run_rebuilt_at_rest(review):
    with open_pages(review.open()) as (stream,):
        told = [stream.read_to("answer-state")]
        review.rebuild()
        told += [stream.read_to("page-changed")]
        assert stream.has_ended(), "the stream goes on after page-changed"
        return told + [stream.take()]


def run_opened_late(review):
    old = review.hash()
    review.rebuild()
    with open_pages(review.open(f"?page={old}")) as (stream,):
        assert stream.has_ended(), "the page of an older build is not told"
        return [stream.take()]


def run_written_again(review):
    """The page file is written again with the same bytes; the reply shows that
    the stream is still there."""
    with open_pages(review.open()) as (stream,):
        told = [stream.read_to("answer-state")]
        write_whole(review.page, review.page.read_bytes())
        told += [stream.listen()]
        review.reply()
        return told + [stream.read_to("replies")]


def run_without_a_hash(review):
    """No hash, one of 63 digits and one in capitals name no page."""
    told = []
    with open_pages() as pages:
        for query in ("", f"?page={review.hash()[1:]}", f"?page={review.hash().upper()}"):
            pages.append(review.open(query))
            told += [pages[-1].read_to("answer-state")]
        review.rebuild()
        told += [pages[0].listen()] + [page.take() for page in pages[1:]]
        review.reply()
        return told + [page.read_to("replies") for page in pages]


def run_withdrawn(review):
    with open_pages(review.open()) as (stream,):
        told = [stream.read_to("answer-state")]
        review.withdraw()
        assert stream.has_ended(), "the stream of a withdrawn review stays open"
        return told + [stream.take()]


OPENING = ["replies", "answer-state"]
# name: (what happens to the page, the types it is told in each part of it)
ENDINGS = {
    "rebuilt while Compass works": (run_rebuilt_at_work, [
        [*OPENING, "status"], ["replies"], ["page-changed"], []]),
    "rebuilt with no work open": (run_rebuilt_at_rest, [OPENING, ["page-changed"], []]),
    "rebuilt before the stream opened": (run_opened_late, [["answer-state", "page-changed"]]),
    "written again unchanged": (run_written_again, [OPENING, [], ["replies"]]),
    "a stream that names no page": (run_without_a_hash, [OPENING] * 3 + [[]] * 3 + [["replies"]] * 3),
    "the review withdrawn": (run_withdrawn, [OPENING, []]),
}


def test_a_page_is_told_to_reload_once_its_file_differs_and_no_work_is_open(open_side, tmp_path):
    """Adversarial where: the page reloads in the middle of the work, plays the
    done status on the old page, reloads for a file that did not change, is never
    told because it opened after the rebuild, or hears `finished` for a review
    that was withdrawn. The cases run side by side, each on a review of its own."""
    side = open_side(build_project(tmp_path / "project", len(ENDINGS)))

    def case(side):
        with concurrent.futures.ThreadPoolExecutor(len(ENDINGS)) as pool:
            running = {name: pool.submit(run, Review(side, number))
                       for number, (name, (run, _)) in enumerate(ENDINGS.items(), 1)}
            return {name: one.result() for name, one in running.items()}

    told = compare(side, case, accepted=[OWN_TIMES])
    assert {name: [list_types(part) for part in parts] for name, parts in told.items()} == {
        name: types for name, (_, types) in ENDINGS.items()}


def test_a_page_that_comes_back_hears_what_it_missed(open_side, tmp_path):
    """Adversarial where: what changed while no stream was open counts as told,
    because the service took the change in and had nobody to tell."""
    side = open_side(build_project(tmp_path / "project"))

    def case(side):
        review = Review(side)
        with open_pages(review.open()) as (stream,):
            told = [stream.read_to("answer-state")]
        time.sleep(0.2)
        review.reply("while away")
        review.progress("working", "Reading")
        time.sleep(0.2)
        with open_pages(review.open()) as (stream,):
            told += [stream.read_to("status")]
        return told

    first, second = compare(side, case, accepted=[OWN_TIMES])
    assert (list_types(first), list_types(second)) == (OPENING, [*OPENING, "status"])
    assert second[0]["notes"][0]["messages"][-1]["text"] == "while away"


def test_what_a_page_was_served_with_is_not_told_again(open_side, tmp_path):
    """Adversarial where: a stream starts from nothing, so a page that was just
    drawn plays its replies, its tour and its proposed move a second time. It
    needs the page route, which gives the stream what the page was served."""
    side = open_side(build_project(tmp_path / "project"))

    def case(side):
        review = Review(side)
        review.progress("working", "Reading")
        review.change(edit_all_at_once)
        served = side.ask("GET", side.page(review.rid, 0))
        assert served.status == 200, f"the page was not served: {served.status}"
        with open_pages(review.open()) as (stream,):
            told = [stream.read_to("answer-state", settle=QUIET)]
            review.change(lambda body: body["status"].update(text="after the page was drawn"))
            return told + [stream.read_to("status")]

    told = compare(side, case, accepted=[OWN_TIMES])
    assert [list_types(part) for part in told] == [["answer-state"], ["status"]]


def time_reply(review, streams):
    """The seconds from the start of a reply of Compass until the last of
    `streams` heard it."""
    held = [len(stream.heard) for stream in streams]
    began = time.monotonic()
    review.reply()
    for stream, count in zip(streams, held):
        assert stream.wait_for(lambda: len(stream.heard) > count, ARRIVE), "a page did not hear a reply"
    return max(stream.heard[count][0] for stream, count in zip(streams, held)) - began


def test_every_page_of_a_review_hears_a_reply_in_200_ms_and_no_other_page_does(open_side, tmp_path):
    """Adversarial where: only the newest stream of a review is told, the streams
    are looked at on a clock, or a reply reaches the page of another review. The
    fastest of three replies counts, so that a busy machine fails nothing."""
    side = open_side(build_project(tmp_path / "project", 2))
    review, other = Review(side, 1), Review(side, 2)
    with open_pages(*(review.open() for _ in range(20)), other.open()) as pages:
        for page in pages:
            page.read_to("answer-state", settle=0)
        spent = [time_reply(review, pages[:20]) for _ in range(3)]
        time.sleep(QUIET)
        assert [list_types(page.take()) for page in pages] == [["replies"] * 3] * 20 + [[]]
    assert min(spent) <= REPLY_LIMIT, f"a reply took {[f'{one * 1000:.0f} ms' for one in spent]}"


@contextlib.contextmanager
def held_against_reading(path, data):
    """Puts a file of `data` at `path` that no other program can read until the
    block ends. Its end changes nothing in the folder, so it brings no notice."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    beside = path.with_name(path.name + ".test.tmp")
    beside.write_bytes(data)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    # GENERIC_READ, FILE_SHARE_DELETE so that it can be renamed, OPEN_EXISTING.
    handle = kernel.CreateFileW(str(beside), 0x80000000, 4, None, 3, 0x80, None)
    assert handle != wintypes.HANDLE(-1).value, ctypes.get_last_error()
    with os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY), "rb"):
        assert wait_until(lambda: succeeds(os.replace, beside, path), 5), f"{path} is held open"
        yield


@contextlib.contextmanager
def half_written(path, data):
    path.write_bytes(data[:len(data) // 2])
    yield
    path.write_bytes(data)


@pytest.mark.parametrize("trouble, seconds", [
    pytest.param(held_against_reading, 2, marks=WINDOWS_ONLY, id="held by another program"),
    pytest.param(half_written, 0.5, id="half written"),
])
def test_a_notes_file_that_cannot_be_read_delays_its_own_page_alone(open_side, tmp_path, trouble, seconds):
    """Adversarial where: the wait for the file holds up the pages of other
    reviews, a half file is told as no notes, or the page never hears of a file
    that was let go with no further change in the folder."""
    side = open_side(build_project(tmp_path / "project", 2))
    review, other = Review(side, 1), Review(side, 2)
    body = json.loads(review.notes.read_text(encoding="utf-8"))
    body["notes"][0]["messages"].append(make_message("at last", "compass", "2027-01-01T10:00:00Z"))
    with open_pages(review.open(), other.open()) as (stream, apart):
        stream.read_to("answer-state")
        apart.read_to("answer-state")
        with trouble(review.notes, json.dumps(body).encode("ascii")):
            until = time.monotonic() + seconds
            spent = [time_reply(other, [apart]) for _ in range(3)]
            time.sleep(max(0.0, until - time.monotonic()))
            assert stream.take() == [], "a file that cannot be read was told"
        told = stream.read_to("replies", 1.5)
    assert list_types(told) == ["replies"] and told[0]["notes"][0]["messages"][-1]["text"] == "at last"
    assert min(spent) <= REPLY_LIMIT and max(spent) <= 1, f"the page of another review waited {spent}"


def date_back(review, due):
    """Leaves the review with an answer Compass took and a working status, so
    that its agent counts as stopped at the time `due`."""
    review.answer("changes")
    review.take_answers()
    review.progress("working", "Half way")
    long_ago = time.time() - 3 * 3600
    old = datetime.fromtimestamp(long_ago, timezone.utc).isoformat()
    review.change(lambda body: body["status"].update(at=old))
    for answer in review.list_answers():
        write_whole(answer, json.dumps({**json.loads(answer.read_text(encoding="utf-8")), "at": old}).encode("ascii"))
    for path in review.path.parent.glob(f"{review.rid}.*"):
        os.utime(path, (long_ago, long_ago))
    taken = due - reviewlib.STALL_SECONDS
    for answer in review.list_answers():
        os.utime(reviewlib.marker_of(answer), (taken, taken))


def end_turn(review):
    """Records that the turn of the session that owns the review ended before
    Compass took the answer."""
    reviewlib.set_owner(review.path, SESSION)
    path = reviewlib.turn_path(review.path.parent, SESSION)
    path.parent.mkdir(parents=True, exist_ok=True)
    then = time.time() - 3 * 3600
    path.write_text(json.dumps({"state": "ended", "at": then, "ended_at": then, "started_at": None,
                                "prior_started_at": None, "pid": None, "last": "last words"}), encoding="utf-8")


def test_a_stopped_agent_is_told_at_its_second_with_no_file_changing(open_side, tmp_path):
    """Adversarial where: the status is judged only when a file changes or on a
    fixed clock, the bar is forgotten beside the page, or the stop is told more
    than once. The first review has no session, the second one whose turn ended."""
    side = open_side(build_project(tmp_path / "project", 2))
    plain, owned = Review(side, 1), Review(side, 2)
    end_turn(owned)
    due = time.time() + STALL_LEAD
    for review in (plain, owned):
        date_back(review, due)
    time.sleep(0.3)
    held = [plain.open(), owned.open(), *(Bar(side, number, mark=read_drawn(side, number)[1]) for number in (1, 2))]
    with open_pages(*held) as (*streams, first_bar, second_bar):
        opened = [stream.read_to("status") for stream in streams]
        assert not first_bar.is_answered(0.1) and not second_bar.is_answered(0.1)
        assert time.time() < due - 0.5, "the pages opened too late for the case"
        assert [part[-1]["status"]["state"] for part in opened] == ["working", "taken"]
        shift = time.time() - time.monotonic()
        told = [stream.read_to("status", STALL_LEAD + 2) for stream in streams]
        late = [stream.heard[-1][0] + shift - due for stream in streams]
        news = [bar.read(1) for bar in (first_bar, second_bar)]
        assert [[message["status"]["state"] for message in part] for part in told] == [["stopped"]] * 2
        # A look is never sooner than 1 s after the one before.
        assert all(-0.1 <= one <= 1.3 for one in late), f"told {late} s after it was due"
        assert all(one and one.get("changed") for one in news), f"the bars were told {news}"
        assert [stream.listen() for stream in streams] == [[], []], "the stop was told again"


def test_a_page_that_takes_no_bytes_is_closed_and_holds_up_no_other(open_side, tmp_path):
    """Adversarial where: what a page does not read is kept for it without end,
    or the service waits for that page before it tells the next one. Twice the
    limit is sent, so the socket's own buffers do not decide the case."""
    side = open_side(build_project(tmp_path / "project", 2))
    review, other = Review(side, 1), Review(side, 2)
    text = "x" * (2 * MB)
    lazy = connect(side.port, side.page(review.rid, 0, "/events"), receive_bytes=4096)
    with open_pages(review.open(), other.open()) as (stream, apart), contextlib.closing(lazy):
        stream.read_to("answer-state")
        apart.read_to("answer-state")
        spent, sent = [], 0
        while sent < 2 * BACKLOG:
            at = f"2027-01-01T10:00:00.{sent // MB:06d}+00:00"
            review.change(lambda body: body["notes"][0].update(messages=[make_message(text, "compass", at)]))
            told = stream.read_to("replies", settle=0)
            assert told[-1]["notes"][0]["messages"][0]["at"] == at, "a change was not told to the page that reads"
            sent += len(text)
            spent.append(time_reply(other, [apart]))
        got = 0
        with contextlib.suppress(ConnectionError):
            while chunk := lazy.recv(MB):  # a connection still held raises TimeoutError
                got += len(chunk)
    assert got < BACKLOG + 4 * MB, f"the page was given {got} bytes of the {sent} it had not read"
    assert min(spent) <= REPLY_LIMIT and max(spent) <= 1, f"the page of another review waited {spent}"


def test_the_page_of_a_folder_made_again_is_told(open_side, tmp_path):
    """Adversarial where: the watch of a page's folder dies with the folder, or a
    page file that is gone counts as changed."""
    project = tmp_path / "project"
    reviews = Reviews(project)
    (reviews.vault / "specs" / "deep").mkdir()
    page = reviews.page("deep/p1.html", text="<html><body>page</body></html>")
    rid = reviews.request(1, [page])
    reviews.put(f"{rid}.notes.0.json", {"notes": [make_note()], "status": None, "tour": []})
    side = open_side(project)
    review = Review(side, 1, "specs/deep")
    with open_pages(review.open()) as (stream,):
        stream.read_to("answer-state")
        remove_folder(review.page.parent)
        assert stream.listen(1.2) == [], "a page file that is gone was told as changed"
        assert wait_until(lambda: succeeds(review.page.parent.mkdir), 5)
        review.rebuild()
        assert list_types(stream.read_to("page-changed", 3)) == ["page-changed"]


def test_a_review_folder_that_cannot_be_listed_once_closes_no_page(open_side, tmp_path):
    """Adversarial where: a listing that failed is taken for an empty folder, so
    every review counts as withdrawn: the streams end, and the bars are told that
    all the reviews that wait are gone."""
    side = open_side(build_project(tmp_path / "project", 2))
    review = Review(side)
    seen, mark, _ = read_drawn(side)
    with open_pages(review.open(), Bar(side, 1, seen, mark)) as (stream, bar):
        stream.read_to("answer-state")
        assert not bar.is_answered(0.1)
        with refused_to_be_listed(review.path.parent):
            review.path.with_name("other.json").write_bytes(b"{}")
            time.sleep(0.5)
        assert not stream.has_ended(0.2), "the stream of an open review ended"
        news = bar.read(QUIET)
        assert news is None, f"the bar was told of a change that no review had: {news}"
        review.reply("once it can be listed")
        assert list_types(stream.read_to("replies")) == ["replies"]


@WINDOWS_ONLY
def test_the_turn_record_that_cannot_be_read_for_a_moment_changes_no_status(open_side, tmp_path):
    """Adversarial where: a turn record that another program holds counts as no
    record, so the page and the bar are told of an agent that nothing is known of."""
    side = open_side(build_project(tmp_path / "project"))
    review = Review(side)
    review.answer("changes")
    review.take_answers()
    review.progress("working", "Half way")
    end_turn(review)
    turn = reviewlib.turn_path(review.path.parent, SESSION)
    seen, mark, _ = read_drawn(side)
    with open_pages(review.open(), Bar(side, 1, seen, mark)) as (stream, bar):
        stream.read_to("status")
        assert not bar.is_answered(0.1)
        with held_against_reading(turn, turn.read_bytes()):
            review.path.with_name("other.json").write_bytes(b"{}")
            told = stream.listen(1)
        assert told == [], "the page was told of a change that no file had"
        news = bar.read(QUIET)
        assert news is None, f"the bar was told of a change that no file had: {news}"


def test_notes_written_again_with_the_same_words_are_told_once(open_side, tmp_path):
    """Adversarial where: a note that is not whole counts as news at each look, so
    a page is given the same notes whenever their file is written."""
    side = open_side(build_project(tmp_path / "project"))

    def case(side):
        review = Review(side)
        with open_pages(review.open()) as (stream,):
            told = [stream.read_to("answer-state")]
            review.change(lambda body: body["notes"].append({**make_note(), "id": 7}))
            told += [stream.read_to("replies", settle=QUIET)]
            for _ in range(3):
                write_whole(review.notes, review.notes.read_bytes())
                told += [stream.listen()]
            return told

    told = compare(side, case)
    assert [list_types(part) for part in told] == [OPENING, ["replies"], [], [], []]


# -- the live request of a bar ------------------------------------------------

def ask_while_away(side, first, count, waiting):
    """Asks for `count` reviews and waits until the service lists `waiting`."""
    for number in range(first, first + count):
        Review(side, number).ask()
    assert wait_until(lambda: read_drawn(side)[2] == waiting, ARRIVE), "the waiting list did not take the changes in"


def name_news(news, first):
    """`news` with its version as the distance from `first`, and a mark as
    `gone` or `another`."""
    if "changed" in news:
        return {**news, "changed": "gone" if news["changed"] == "gone" else "another"}
    return {**news, "waiting": {**news["waiting"], "seen": news["waiting"]["seen"] - first}}


def converse(side, act, away=False, ahead=0, silent=False):
    """What the bar of review 1 is told of `act`, asking again after each news as
    a bar does until the request stays open. With `away` it asks for the first
    time after `act`; with `ahead` it holds a version that far past the present
    one, and nothing is done."""
    first, mark, _ = read_drawn(side)
    seen, told = first + ahead, []
    if away:
        act(side)
    with open_pages(Bar(side, 1, seen, mark)) as bars:
        if not away and not ahead:
            assert not bars[-1].is_answered(0.1), f"news with nothing changed: {bars[-1].read()}"
            act(side)
        while (news := bars[-1].read(QUIET if told or silent else ARRIVE)) is not None:
            assert set(news) in ({"move", "changed"}, {"move", "waiting"}) and news["move"] is None, news
            told.append(name_news(news, first))
            assert len(told) < 5, f"the bar is told without end: {told}"
            seen = news.get("waiting", {}).get("seen", seen)
            mark = news.get("changed", mark)
            bars.append(Bar(side, 1, seen, mark))
    return told


def title(number):
    return [Reviews.name(number), f"Review {number}"]


def give_list(seen, count, add, remove=(), reset=False):
    return {"move": None, "waiting": {"seen": seen, "reset": reset, "count": count,
                                      "add": [title(number) for number in add],
                                      "remove": [Reviews.name(number) for number in remove]}}


ANOTHER = {"move": None, "changed": "another"}
# In order, on one project that starts with reviews 1 to 3: (what is done, the options of `converse`, what it brings)
NEWS = {
    "a review is asked for": (lambda s: Review(s, 4).ask(), {}, [give_list(1, 3, [4])]),
    "another review is answered": (lambda s: Review(s, 4).answer(), {}, [give_list(1, 2, [3, 2], [4])]),
    "another review is withdrawn": (lambda s: Review(s, 3).withdraw(), {}, [give_list(1, 1, [2], [3])]),
    "a reply in another review": (lambda s: Review(s, 2).reply(), {"silent": True}, []),
    "a reply in its own review": (lambda s: Review(s, 1).reply(), {"silent": True}, []),
    "Compass works on its own review": (lambda s: Review(s, 1).progress("working", "Reading"), {}, [ANOTHER]),
    "its own review is answered": (lambda s: Review(s, 1).answer(), {}, [give_list(1, 1, [2]), ANOTHER]),
    "its own review is withdrawn": (lambda s: Review(s, 1).withdraw(), {}, [{"move": None, "changed": "gone"}]),
    "20 reviews while it was away": (lambda s: ask_while_away(s, 100, 20, 21), {"away": True},
                                     [give_list(20, 21, range(119, 99, -1))]),
    "21 reviews while it was away": (lambda s: ask_while_away(s, 200, 21, 42), {"away": True},
                                     [give_list(21, 42, range(220, 200, -1), reset=True)]),
    "a version the service never gave": (None, {"ahead": 1000}, [give_list(0, 42, range(220, 200, -1), reset=True)]),
}


def test_a_bar_is_told_what_changed_once_and_of_nothing_else(open_side, tmp_path):
    """Adversarial where: a bar is answered for a change it does not show, is
    given the same change again, misses one made while it was away, is given a
    list it cannot join to its own, or is refused once its review is withdrawn."""
    side = open_side(build_project(tmp_path / "project", 3))

    def case(side):
        return {name: converse(side, act, **options) for name, (act, options, _) in NEWS.items()}

    told = compare(side, case)
    assert told == {name: wanted for name, (_, _, wanted) in NEWS.items()}


def test_a_new_review_reaches_every_bar_that_lists_it(open_side, tmp_path):
    """Adversarial where: one bar of a review, or one of those that hold the same
    version, is left out, or a bar that asked for its own review alone is
    answered."""
    side = open_side(build_project(tmp_path / "project", 5))
    seen, mark, _ = read_drawn(side)
    with open_pages(*(Bar(side, 1 + number % 5, seen) for number in range(50)), Bar(side, 1, mark=mark)) as bars:
        assert not bars[0].is_answered(0.2) and not bars[49].is_answered(0.1)
        Review(side, 6).ask()
        told = [bar.read() for bar in bars[:50]]
        assert told == [{"move": None, "waiting": {"seen": seen + 1, "reset": False, "count": 5, "add": [title(6)],
                                                   "remove": []}}] * 50
        assert not bars[50].is_answered(QUIET), "a bar that named no version was told of the list"


# -- a service with nothing to do ---------------------------------------------

class Probe(BlockedFile):
    """Tells whether a program has opened the file at `path` for the first time
    since. The one that opens it waits until `release`."""

    def __init__(self, path):
        self.path, self.handle = path, None
        self._take_oplock()

    def is_opened(self):
        return self.overlapped.internal != 0x103  # STATUS_PENDING: nobody has


@contextlib.contextmanager
def probing(*paths):
    probes = []
    try:
        for path in paths:
            probes.append(Probe(path))
        yield probes
    finally:
        for probe in probes:
            probe.release()


@WINDOWS_ONLY
@pytest.mark.parametrize("left", [False, True], ids=["pages open and no time due", "a time due and the pages gone"])
def test_no_file_is_read_while_nothing_changes(open_side, tmp_path, left):
    """Adversarial where: the service looks at the files on a clock in place of
    waiting for a change, or the look a page waited for still comes once the page
    is gone. The end shows that the probes see a look: a notes file with another
    time of change is read again for the page that opens, kept in memory or not."""
    side = open_side(build_project(tmp_path / "project"))
    review = Review(side)
    due = time.time() + STALL_LEAD
    if left:
        date_back(review, due)
        time.sleep(0.3)
    seen, mark, _ = read_drawn(side)
    with open_pages(review.open(), Bar(side, 1, seen, mark)) as (stream, bar):
        stream.read_to("status" if left else "answer-state")
        assert not bar.is_answered(0.1)
        if left:
            stream.leave()
            bar.leave()
        time.sleep(0.5)
        with probing(review.path, review.notes) as probes:
            time.sleep(max(2.0, due + 1.5 - time.time()) if left else 2.0)
            assert [probe.is_opened() for probe in probes] == [False, False], "a file was read with nothing to tell"
            os.utime(review.notes)  # opens the file for its times alone, which no probe reports
            with contextlib.closing(connect(side.port, side.page(review.rid, 0, "/events"))):
                assert wait_until(lambda: any(probe.is_opened() for probe in probes), 5), "the probes see nothing"


# -- the machine's service alone ----------------------------------------------

def start_alone(world, count, *flags):
    """The side of a project of `count` reviews on a Rust service of its own."""
    project = world.project(bare=True)
    build_project(project.folder, count)
    world.start(project, *flags)
    return Side("rust", project.folder, project.secret, world.read_record()["pid"])


def test_a_page_back_after_the_watch_ended_hears_what_it_missed_in_the_machine_service(world):
    """Adversarial where: a stream the service ended still counts as a page, so
    the watch goes on; or changes made while nothing was watched are never taken
    in, and the bar is told that its old list still stands. The Python service
    never ends its watch."""
    side = start_alone(world, 2, "--watch-release-seconds", "1")
    review = Review(side)
    seen, mark, _ = read_drawn(side)
    with open_pages(review.open()) as (ended,):
        ended.read_to("answer-state")
        review.rebuild()
        ended.read_to("page-changed")
        assert ended.has_ended(), "the stream goes on after page-changed"
        if sys.platform == "win32":
            assert renames_within(side.folder, 4), "the watch goes on after the service ended the last stream"
        else:
            time.sleep(3)
    review.reply("while nothing was watched")
    Review(side, 3).ask()
    with open_pages(review.open(), Bar(side, 1, seen, mark)) as (stream, bar):
        told, news = stream.read_to("answer-state"), bar.read()
        assert told[0]["notes"][0]["messages"][-1]["text"] == "while nothing was watched"
        assert news and news["waiting"]["reset"] is True and news["waiting"]["seen"] > seen, news
        assert news["waiting"]["add"] == [title(3), title(2)]
        review.reply("with the watch back")
        assert stream.read_to("replies")[-1]["notes"][0]["messages"][-1]["text"] == "with the watch back"


def read_counters(pid):
    """`(private bytes, processor seconds)` of the process `pid`."""
    return (read_windows_counters if sys.platform == "win32" else read_linux_counters)(pid)


def read_head(sock, needle):
    held = b""
    while needle not in held:
        chunk = sock.recv(65536)
        assert chunk, f"the service closed a page: {held[-200:]!r}"
        held += chunk


def check_cost_of_open_pages(side):
    """Opens `OPEN_PAGES` pages over the ten reviews of `side`, each its stream
    and the request of its bar, and holds the process of `side` to the budget of
    the machine's service."""
    drawn = {number: read_drawn(side, number) for number in range(1, 11)}
    hashes = {number: Review(side, number).hash() for number in drawn}
    time.sleep(1)
    before, _ = read_counters(side.pid)
    with open_pages() as bars, contextlib.ExitStack() as held:
        streams = []
        for place in range(OPEN_PAGES):
            number = 1 + place % 10
            path = side.page(Reviews.name(number), 0, f"/events?page={hashes[number]}")
            streams.append(held.enter_context(contextlib.closing(connect(side.port, path))))
            bars.append(Bar(side, number, *drawn[number][:2]))
        for sock in streams:
            read_head(sock, b'"answer-state"')
        time.sleep(2)
        private, idle = read_counters(side.pid)
        time.sleep(IDLE_WINDOW)
        spent = read_counters(side.pid)[1] - idle
        Review(side, 1).reply("to be heard")
        for sock in streams[::10]:
            read_head(sock, b"to be heard")
        Review(side, 11).ask()
        assert all(bar.read() for bar in bars), "a bar was not told of the new review"
    grown = (private - before) / OPEN_PAGES
    limit = PAGE_MEMORY + Review(side).notes.stat().st_size
    assert grown <= limit, f"a page takes {grown / KB:.1f} KB of private memory, over {limit / KB:.1f}"
    assert spent <= IDLE_CPU_SHARE * IDLE_WINDOW, f"{spent:.4f} s of processor time in {IDLE_WINDOW} s"


@pytest.mark.skipif(sys.platform not in ("win32", "linux"), reason="process counters are read on Windows and Linux")
def test_a_thousand_open_pages_cost_little_memory_and_no_processor_time_in_the_machine_service(world):
    """Adversarial where: each page keeps a thread, a copy of the review or a
    buffer of its own, or a timer or a poll runs for it while nothing changes. The
    limits are a budget the Python service was not given."""
    check_cost_of_open_pages(start_alone(world, 10))
