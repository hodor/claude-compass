"""What a headless browser shows of a review page whose file changes while a person types.

The page is a sandboxed frame inside the review bar, so who holds the keyboard, where the cursor
is and whether a composition is open show only in a browser. Run these with `pytest -m e2e_browser`;
they are skipped when no Chrome or Edge is installed.
"""
import json
import time

import pytest

from tests.test_review_e2e_faults import CHROME, browser, read_notes, session, wait_for  # noqa: F401
from tests.test_review_notes_held_browser import STEERED, make_first_note, read_notes_drafts

pytestmark = [pytest.mark.e2e_browser, pytest.mark.skipif(CHROME is None, reason="no headless Chrome or Edge installed")]

LINE = "(document.querySelector('[data-new-version]')||{}).textContent||''"
IS_OLD = "document.querySelector('.stage iframe').was===true&&document.querySelectorAll('.stage iframe').length===1"
IS_NEW = "document.querySelectorAll('.stage iframe').length===1&&!document.querySelector('.stage iframe').was"
CURSOR = "(function(a){return [a.value,a.selectionStart,D.hasFocus()];})(D.activeElement)"
ANSWER = "[data-answer-id=c-question] textarea"
BOX = "[role=tabpanel]:not([hidden]) .controls textarea"


def change_page(session):  # noqa: F811
    page = session.project.vault / "specs" / "SPEC-001-garden.html"
    session.browser.eval("document.querySelector('.stage iframe').was=true")
    page.write_bytes(page.read_bytes() + b"<!-- another version -->")


def press(session, text, wait=0.15):  # noqa: F811
    for letter in text:
        code = {"key": letter, "code": f"Key{letter.upper()}", "windowsVirtualKeyCode": ord(letter.upper())}
        session.browser.link.call("Input.dispatchKeyEvent", {"type": "keyDown", "text": letter, **code})
        session.browser.link.call("Input.dispatchKeyEvent", {"type": "keyUp", **code})
        time.sleep(wait)


def press_left(session, times):  # noqa: F811
    for _ in range(times):
        for kind in ("keyDown", "keyUp"):
            session.browser.link.call("Input.dispatchKeyEvent", {"type": kind, "key": "ArrowLeft", "code": "ArrowLeft",
                                                                "windowsVirtualKeyCode": 37})


def open_field(session, kind):  # noqa: F811
    make_first_note(session)
    if kind == "note":
        session.go_to_card("c-finding")
        session.draw_note("pic-finding", "")
    else:
        session.go_to_card("c-question")
        session.frame_eval("(D.querySelector(%s).focus(),true)" % json.dumps(ANSWER))
    assert session.browser.eval("document.activeElement.localName") == "iframe"


@pytest.mark.parametrize("kind", ["note", "answer"])
def test_the_page_waits_for_the_typing_and_the_new_one_has_the_cursor_where_it_was(session, kind):  # noqa: F811
    """Adversarial where: the copy comes between two letters, or it comes after them with the
    cursor nowhere, at the end, or in another field, so the next letters are lost or misplaced."""
    open_field(session, kind)
    bar = session.browser
    press(session, "water")
    change_page(session)
    press(session, "thembeds", 0.4)
    assert bar.eval(IS_OLD) and "New version ready" in bar.eval(LINE)
    press_left(session, 4)
    time.sleep(3)
    assert bar.eval(IS_OLD), "three seconds after the last key"
    bar.wait(IS_NEW, seconds=15, what="the new copy")
    session.wait_layer()
    session.frame_wait("D.activeElement.localName==='textarea'", what="the cursor in the new copy")
    assert session.frame_eval(CURSOR) == ["waterthembeds", 9, True]
    assert bar.eval(LINE) == ""
    press(session, "all")
    assert session.frame_eval(CURSOR) == ["waterthemallbeds", 12, True]
    wait_for(lambda: "waterthemallbeds" in json.dumps(read_notes(session)), 10, "the whole text in the file")


def test_letters_typed_in_the_box_of_the_bar_stay_there_and_hold_the_page(session):  # noqa: F811
    """Adversarial where: the bar asks only the page, or the new page takes the focus from the box."""
    make_first_note(session)
    bar = session.browser
    box = "document.querySelector(%s)" % json.dumps(BOX)
    bar.eval(f"({box}.focus(),true)")
    press(session, "more")
    change_page(session)
    press(session, "waterplease", 0.4)
    assert bar.eval(IS_OLD) and "New version ready" in bar.eval(LINE)
    bar.wait(IS_NEW, seconds=15, what="the new copy")
    session.wait_layer()
    press(session, "now")
    assert bar.eval(f"[{box}.value,document.activeElement==={box}]") == ["morewaterpleasenow", True]


def test_an_open_composition_holds_the_page_for_as_long_as_it_lasts(session):  # noqa: F811
    """Adversarial where: five seconds with no key end a composition that waits for the choice of a word."""
    open_field(session, "note")
    bar = session.browser
    bar.link.call("Input.imeSetComposition", {"text": "mizu", "selectionStart": 4, "selectionEnd": 4})
    change_page(session)
    time.sleep(8)
    assert bar.eval(IS_OLD) and "New version ready" in bar.eval(LINE)
    bar.link.call("Input.insertText", {"text": "water"})
    bar.wait(IS_NEW, seconds=15, what="the new copy")
    session.wait_layer()
    session.frame_wait("D.activeElement.localName==='textarea'", what="the cursor in the new copy")
    assert session.frame_eval(CURSOR) == ["water", 5, True]


@pytest.mark.parametrize("how", ["left for the page", "left for the bar", "sent"])
def test_the_new_page_comes_at_once_when_the_field_is_left_or_the_notes_are_sent(session, how):  # noqa: F811
    """Adversarial where: the person has stopped, and the old page stays for the rest of the wait."""
    open_field(session, "note")
    bar = session.browser
    press(session, "water")
    change_page(session)
    bar.wait(f"({LINE})!==''", what="the line of the bar")
    press(session, "s")
    at = time.monotonic()
    if how == "left for the page":
        session.frame_eval("(D.activeElement.blur(),true)")
    elif how == "left for the bar":
        bar.eval("(document.querySelector(%s).focus(),true)" % json.dumps(BOX))
    else:
        session.press_frame_button("Send to Compass")
    bar.wait(IS_NEW, seconds=15, what="the new copy")
    assert time.monotonic() - at < 4
    session.wait_layer()
    wait_for(lambda: "waters" in json.dumps(read_notes(session)), 10, "the text in the file")
    if how == "left for the bar":
        assert bar.eval("document.activeElement.localName") == "textarea", "the focus stays in the bar"


def test_a_note_does_not_say_saved_while_its_half_typed_text_is_refused(session):  # noqa: F811
    """Adversarial where: the label looks only at the save of the notes, and says Saved for as long
    as the text on the page is not in the file."""
    open_field(session, "note")
    bar = session.browser
    label = "D.activeElement.closest('.cn-thread').querySelector('.cn-save').textContent"
    bar.eval(STEERED)
    press(session, "wa")
    session.frame_wait(f"{label}==='Saved'", what="the first letters stored")
    bar.eval("(steer.net='refused',true)")
    press(session, "ter")
    time.sleep(2)
    assert session.frame_eval(f"[{label},D.activeElement.value]") == ["Saving", "water"]
    assert read_notes_drafts(session) == ["wa"]
    bar.eval("steer.answer()||true")
    session.frame_wait(f"{label}==='Saved'", seconds=20, what="the whole text stored")
    assert read_notes_drafts(session) == ["water"]
