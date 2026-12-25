"""What a person is told about a save, against what the review's files then hold,
asked of the Python and of the Rust service.

Adversarial themes: a write that goes on after the page was told it failed, a
review closed over words that could not be read, and a verdict changed on a review
that a newer one replaced.
"""

import hashlib
import time

import pytest

import reviewlib
from tests.servicepair import open_side, rust_service  # noqa: F401
from tests.test_review_machine_faults import block  # noqa: F401  (fixture)
from tests.test_review_notes import make_message, make_note
from tests.test_review_page_writes import TORN_TEXT
from tests.test_service_writes_parity import (
    PAGE, files_of, make_project, message, record_of, start)

RECORD, NEW_RECORD = "# Record\n", "# Record, edited\n"
# A read that lasts longer than the second after which the Rust service gives up on it.
SLOW = 1.4


@pytest.fixture
def project(tmp_path):
    return make_project(tmp_path / "project")


def ask_send(side, rid):
    return message(side, rid, {"type": "send", "notes": ["n1"], "at": "2026-01-20T10:00:00Z"})


def ask_approve(side, rid):
    return side.ask("POST", side.bar(rid, "/verdict"), {"document": 0, "verdict": "approved"})


def ask_record(side, rid):
    base = hashlib.sha256(RECORD.encode()).hexdigest()
    return side.ask("POST", side.bar(rid, "/record"), {"document": 0, "text": NEW_RECORD, "base": base})


@pytest.mark.parametrize("ask, is_record", [(ask_send, False), (ask_approve, False), (ask_record, True)],
                         ids=["send", "verdict", "record"])
def test_a_post_that_is_told_it_failed_writes_nothing_afterwards(open_side, project, block, ask, is_record):  # noqa: F811
    """Adversarial where: a file answers after more than a second, the post is
    answered as failed, and its thread still writes, so a person who presses
    again sends twice or is refused for their own first press."""
    rid = project.pair(0, record=RECORD)
    project.put_notes(rid, [make_note("n1", messages=[make_message("human", "mine", 3)])])
    side = open_side(project.folder)
    record = record_of(side, 0)
    slow = record if is_record else reviewlib.review_dir(side.vault) / f"{rid}.notes.{PAGE}.json"
    before = files_of(side, rid), record.read_bytes()
    blocked = block(slow, slow.read_bytes())
    sent = start(lambda: ask(side, rid))
    time.sleep(SLOW)
    blocked.release()
    status = sent.join().status
    time.sleep(1)
    is_stored = (files_of(side, rid), record.read_bytes()) != before
    assert (status == 200) == is_stored, f"answered {status}, stored: {is_stored}"


@pytest.mark.parametrize("position", [0, PAGE], ids=["record", "page"])
def test_a_finish_over_a_torn_notes_file_closes_nothing(open_side, project, position):
    """Adversarial where: only a page's notes file is read for a Finish, so a
    review closes over a Markdown document whose notes cannot be read."""
    rid = project.pair(0, record=RECORD)
    torn = project.put_notes(rid, [make_note("n1")], index=position)
    torn.write_text(TORN_TEXT, encoding="utf-8")
    side = open_side(project.folder)
    before = files_of(side, rid)
    answer = side.ask("POST", side.bar(rid, "/done"), {})
    assert (answer.status, files_of(side, rid)) == (409, before)


@pytest.mark.parametrize("is_listed_later, status", [(False, 200), (True, 409)], ids=["newest", "listed later"])
def test_a_verdict_changes_only_while_no_newer_review_lists_its_document(open_side, project, is_listed_later, status):
    """Adversarial where: a page left open changes the verdict of a document that a
    newer review asks about, so the document holds two current verdicts."""
    names = [project.page(name, text=RECORD) for name in ("a.md", "b.md")]
    rid = project.request(1, names, revisable=True)
    project.answer(rid, "verdict.0", index=0)
    if is_listed_later:
        project.request(2, names[:1], revisable=True)
    side = open_side(project.folder)
    before = files_of(side, rid)
    answer = side.ask("POST", side.bar(rid, "/verdict"), {"document": 0, "verdict": "changes", "note": "shorter"})
    assert (answer.status, files_of(side, rid) == before) == (status, is_listed_later), answer.body
