"""Statuses read from values that the random folders of
`test_service_status_parity.py` never hold.

Each row writes one review, and the service has to say of it what `reviewlib`
says. `expected` names what Python says, so a row whose folder stops exercising
its rule fails on its own.

Adversarial themes: file numbers of one and of two digits ordered as text; a
count or a position past 64 bits taken for none; an owner file that is no text;
a turn time that is no number.
"""

import json
import os

import pytest

from tests import servicebin, servicevaults
from tests.servicevaults import format_utc
from tests.test_service_status_parity import NOW, diff_status, name_state, read_python_status, read_service_status

PAST_64_BITS = 2**64


@pytest.fixture(scope="module")
def binary():
    return servicebin.build_host_binary()


class Work:
    """One review of two documents that nobody answered, with files written
    beside it. A time is a count of seconds before `NOW`."""

    def __init__(self, tmp_path):
        self.reviews = servicevaults.Reviews(tmp_path)
        documents = [self.reviews.page(name, text="# d\n") for name in ("a.md", "b.md")]
        self.rid = self.reviews.request(2, documents, revisable=True, sent=NOW - 9000, session="asked")

    def put(self, suffix, body="", ago=0):
        os.utime(self.reviews.put(f"{self.rid}.{suffix}", body), (NOW - ago, NOW - ago))

    def answer(self, suffix, word, ago, index=None):
        """An answer that is taken as it is written; with `index`, on that
        document alone."""
        entries = [] if index is None else [{"file": "f", "read": True, "index": index}]
        self.put(f"{suffix}.json", {"id": self.rid, "verdict": word, "files": entries, "at": format_utc(NOW - ago)})
        self.put(f"{suffix}.taken", ago=ago)

    def send(self, number, ago, index=0, taken=True):
        self.put(f"send.{number}.json", {"n": number, "index": index}, ago)
        if taken:
            self.put(f"send.{number}.taken", ago=ago)

    def turn(self, session, state, at, **times):
        folder = self.reviews.vault / "tmp" / "turns"
        folder.mkdir(exist_ok=True)
        (folder / f"{session}.json").write_text(
            json.dumps({"state": state, "at": at, "pid": None, "last": "", **times}), encoding="utf-8")


def revise_ten_times(work):
    work.answer("verdict", "changes", 5000)
    for number in range(1, 11):
        work.answer(f"revision.1.{number}", "approved" if number == 10 else "changes", 4000, index=1)


def answer_in_part_nine_and_ten(work):
    work.answer("verdict.10", "changes", 4000, index=0)
    work.answer("verdict.9", "approved", 5000, index=0)


def send_nine_and_ten(work):
    work.send(9, 5000)
    work.send(10, 100, taken=False)
    work.turn("asked", "ended", NOW)


def send_on_no_document(index):
    return lambda work: work.send(1, 5000, index=index)


def settle(count):
    def build(work):
        work.answer("verdict", "changes", 5000)
        work.turn("asked", "ended", NOW, ended_at=NOW)
        work.put("settled", {"send": 0, "answers": count})
    return build


def own(data):
    """A review whose owner file holds `data`. The turn of the session that
    asked for it runs, and that of the session `owner` ended."""
    def build(work):
        work.answer("verdict", "changes", 50)
        work.turn("asked", "running", NOW, started_at=NOW - 10)
        work.turn("owner", "ended", NOW, ended_at=NOW)
        (work.reviews.review / f"{work.rid}.owner").write_bytes(data)
    return build


def run_turn_at(at):
    def build(work):
        work.answer("verdict", "changes", 50)
        work.turn("asked", "running", at, started_at=NOW - 10)
    return build


# `(build, (state, seconds to the next look), further members of the entry)`
ROWS = {
    "the-tenth-revision-is-newer-than-the-ninth": (
        revise_ten_times, (None, None), {"verdicts": {"0": "changes", "1": "approved"}}),
    "the-ninth-part-answer-is-older-than-the-tenth": (
        answer_in_part_nine_and_ten, (None, None), {"verdicts": {"0": "approved"}}),
    "the-tenth-send-is-newer-than-the-ninth": (send_nine_and_ten, ("unheard", None), {"works": False}),
    "a-send-on-a-position-below-zero-is-a-send": (send_on_no_document(-1), (None, None), {"works": True}),
    "a-send-on-a-position-past-64-bits-is-a-send": (send_on_no_document(PAST_64_BITS), (None, None), {"works": True}),
    "a-settled-count-past-64-bits-covers-every-answer": (settle(PAST_64_BITS), ("rest", None), {}),
    "a-settled-count-below-64-bits-covers-none": (settle(-PAST_64_BITS), ("stopped", None), {}),
    "an-owner-file-names-its-session": (own(b"owner\r\n"), ("stopped", None), {}),
    "an-owner-file-that-is-no-text-names-nobody": (own(b"owner\xff"), ("working", 30), {}),
    "an-owner-file-with-a-byte-order-mark-names-no-session": (own(b"\xef\xbb\xbfowner"), (None, None), {}),
    "a-turn-time-that-is-no-number-is-no-running-turn": (run_turn_at(float("nan")), ("stopped", None), {}),
    "a-turn-time-with-no-end-is-a-running-turn": (run_turn_at(float("inf")), ("working", 30), {}),
}


@pytest.mark.parametrize("name", ROWS)
def test_a_value_no_random_folder_holds_reads_as_in_python(binary, tmp_path, name):
    """Adversarial where: a tenth file sorts before the ninth, a number too
    large for 64 bits counts as none, or bytes that are no text are mended into
    the name of a session."""
    build, expected, members = ROWS[name]
    work = Work(tmp_path)
    build(work)
    want = read_python_status(work.reviews.vault, NOW)
    entry = want[work.rid]
    assert (name_state(entry), entry["again"]) == expected
    assert {member: entry[member] for member in members} == members
    wrong = diff_status(read_service_status(binary, work.reviews.vault, NOW), want)
    assert not wrong, wrong
