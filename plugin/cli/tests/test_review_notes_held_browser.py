"""What a headless browser shows of a review whose notes file cannot be read for some seconds.

The page of a review is a sandboxed frame inside the review bar, so whether the frame loads
itself again, and whether its bar hears it afterwards, shows only in a browser. The file is
unreadable while it holds half a JSON text. Run these with `pytest -m e2e_browser`; they are
skipped when no Chrome or Edge is installed.
"""
import contextlib
import time

import pytest

from tests.test_review_e2e_faults import (CHROME, browser, find_notes_path, read_note_texts, read_notes, save_note,  # noqa: F401
                                          session, wait_for)

pytestmark = [pytest.mark.e2e_browser, pytest.mark.skipif(CHROME is None, reason="no headless Chrome or Edge installed")]

ALERTS = "Array.from(D.querySelectorAll('[role=alert]')).map(function(x){return x.textContent;}).join(' ')"
SAVED = "Array.from(D.querySelectorAll('.cn-thread')).map(function(x){return x.getAttribute('data-save');}).join(' ')"
SHOWN = "Array.from(D.querySelectorAll('.cn-text')).map(function(x){return x.textContent;}).join('|')"


@contextlib.contextmanager
def unreadable(path):
    whole = path.read_bytes()
    path.write_bytes(whole[: len(whole) // 2])
    try:
        yield
    finally:
        path.write_bytes(whole)


def read_notes_drafts(session):  # noqa: F811
    return list((read_notes(session).get("drafts") or {}).values())


def make_first_note(session):  # noqa: F811
    session.open_bar()
    session.draw_note("pic-overview", "Tall plants shade the path.")
    save_note(session)
    wait_for(lambda: read_note_texts(session) == [["Tall plants shade the path."]], 10, "the first note in the file")


def test_a_page_opened_while_its_notes_cannot_be_read_comes_back_by_itself_and_saves(session):  # noqa: F811
    """Adversarial where: the sandboxed frame does not follow the refresh of the page that says
    its notes cannot be read, or the bar does not take the page that comes after it as its own."""
    make_first_note(session)
    with unreadable(find_notes_path(session)):
        session.browser.open(session.url)
        session.frame_wait("D.body && D.body.textContent.indexOf('cannot be read')>=0", what="the page that says so")
        time.sleep(2.5)
        assert "cannot be read" in session.frame_eval("D.body.textContent")
    session.wait_layer(seconds=10)
    assert "Tall plants shade the path." in session.frame_eval(SHOWN)
    session.go_to_card("c-finding")
    session.draw_note("pic-finding", "Water them at noon.")
    save_note(session)
    wait_for(lambda: ["Water them at noon."] in read_note_texts(session), 10, "the second note in the file")
    assert session.frame_eval(ALERTS) == ""


def test_a_note_that_was_refused_says_so_and_is_stored_by_itself_once(session):  # noqa: F811
    """Adversarial where: the page calls a refused note saved, says nothing, or needs another
    note before it stores this one."""
    make_first_note(session)
    session.go_to_card("c-finding")
    with unreadable(find_notes_path(session)):
        session.draw_note("pic-finding", "Water them at noon.")
        save_note(session)
        assert "unsaved" in session.frame_eval(SAVED)
        session.frame_wait(ALERTS + ".indexOf('not saved yet')>=0", seconds=15, what="the box that says so")
    wait_for(lambda: ["Water them at noon."] in read_note_texts(session), 35, "the refused note in the file")
    session.frame_wait("(" + ALERTS + ")===''", what="the box to go")
    assert "unsaved" not in session.frame_eval(SAVED)
    assert sorted(read_note_texts(session)) == [["Tall plants shade the path."], ["Water them at noon."]]


def test_words_written_while_a_changed_page_loads_its_new_copy_are_kept_when_their_save_is_refused(session):  # noqa: F811
    """Adversarial where: the page asked for its new copy while all was stored, the words are
    refused before that copy takes its place, and the swap throws away the post that waits."""
    make_first_note(session)
    session.go_to_card("c-finding")
    session.draw_note("pic-finding", "x")
    wait_for(lambda: "x" in read_notes_drafts(session), 10, "the half typed words in the file")
    path = find_notes_path(session)
    with unreadable(path):
        # In one turn of the page: it asks for its new copy, as a changed page does, and the words are added.
        assert session.frame_eval(
            "(function(){F.parent.postMessage({type:'compass-reload'},'*');"
            "var f=Array.from(D.querySelectorAll('.cn-field')).filter(function(x){return x.value==='x';})[0];"
            "f.value='Water them at noon.';f.dispatchEvent(new F.Event('input',{bubbles:true}));"
            "var b=Array.from(f.closest('.cn-thread').querySelectorAll('button')).filter(function(x){"
            "return x.textContent.trim()==='Add message';})[0];b.click();return true;})()")
        time.sleep(4)
    time.sleep(3)
    session.wait_layer(seconds=15)
    wait_for(lambda: ["Water them at noon."] in read_note_texts(session)
             or "Water them at noon." in session.frame_eval(SHOWN), 35, "the words in the file or on the page")
