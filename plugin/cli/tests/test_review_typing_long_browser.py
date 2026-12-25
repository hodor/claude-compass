"""A headless browser types like a person for a long time while the review goes on around it.

The page's file changes again and again, saves are refused, a second tab writes, Compass replies
and the service starts again. Run these with `pytest -m e2e_browser`; they are skipped when no
Chrome or Edge is installed.
"""
import json
import random
import time

import pytest

from tests import review_browser as rb
from tests.test_review_e2e_faults import CHROME, browser, read_note_texts, read_notes, session, wait_for  # noqa: F401
from tests.test_review_notes_held_browser import ALERTS, SHOWN, STEERED, make_first_note, write
from tests.test_review_typing_browser import BOX, CURSOR, IS_NEW, LINE, change_page, open_field, press

pytestmark = [pytest.mark.e2e_browser, pytest.mark.skipif(CHROME is None, reason="no headless Chrome or Edge installed")]

LETTERS = "abcdefghijklmnopqrstuvwxyz"
BOX_CURSOR = "(function(a){return [a.value,a.selectionStart,true];})(document.querySelector(%s))" % json.dumps(BOX)


def open_place(session, kind):  # noqa: F811
    if kind != "box":
        open_field(session, kind)
    else:
        make_first_note(session)
        session.browser.eval("(document.querySelector(%s).focus(),true)" % json.dumps(BOX))
    session.browser.eval(STEERED)
    session.browser.eval("(steer.hold=false,true)")


def type_words(session, rng, count):  # noqa: F811
    text = "".join(rng.choice(LETTERS) for _ in range(count))
    for letter in text:
        press(session, letter, rng.choice((0.05, 0.08, 0.12, 0.2, 0.3)))
    return text


@pytest.mark.parametrize("kind", ["note", "answer", "box"])
def test_every_letter_is_there_in_order_once_through_many_versions_of_the_page(session, kind):  # noqa: F811
    """Adversarial where: a version comes between two letters, a refused save is made again over
    the letters after it, or a second tab writes and what this one holds is put back or doubled."""
    rng = random.Random(kind)
    open_place(session, kind)
    bar = session.browser
    second = session.use_tab(rb.open_tab(bar))
    session.extra.append(second.browser)
    second.open_bar()
    bar.focus()
    read = (lambda: bar.eval(BOX_CURSOR)) if kind == "box" else (lambda: session.frame_eval(CURSOR))
    text = type_words(session, rng, 6)
    for round_ in range(3):
        change_page(session)
        text += type_words(session, rng, 8)
        bar.eval("(steer.net='refused',true)")
        text += type_words(session, rng, 8)
        change_page(session)
        if round_ == 1:
            second.browser.focus()
            write(second, "message", "From the second tab.", "", "")
            bar.focus()
        text += type_words(session, rng, 6)
        assert read() == [text, len(text), True]
        bar.eval("(steer.net='stored',true)")
        bar.wait(IS_NEW, seconds=40, what="the new copy once the typing rests")
        session.wait_layer()
        if kind != "box":
            session.frame_wait("D.activeElement.localName==='textarea'", what="the cursor in the new copy")
        assert read() == [text, len(text), True], round_
    text += type_words(session, rng, 5)
    assert read() == [text, len(text), True]
    if kind != "box":
        wait_for(lambda: json.dumps(read_notes(session).get("drafts" if kind == "note" else "answers")).count(json.dumps(text)) == 1,
                 15, "the whole text in the file once")
    assert sorted(t for texts in read_note_texts(session) for t in texts) == ["From the second tab.", "Tall plants shade the path."]
    assert session.frame_eval(ALERTS) == ""


def test_a_page_that_waits_long_for_the_typing_loads_in_the_end_with_all_that_happened(session):  # noqa: F811
    """Adversarial where: the page that waits hears nothing more, and never asks for its copy
    again after a restart of the service, or it loads without the replies or the words."""
    open_place(session, "note")
    bar, text = session.browser, "water"
    press(session, text)
    change_page(session)
    press(session, "s")
    text += "s"
    bar.wait(f"({LINE})!==''", what="the line of the bar")
    session.project.compass("review", "--reply", session.review_id, "n1", "They do until noon.")
    until, restarted = time.monotonic() + 45, False
    while time.monotonic() < until:
        press(session, "x", 2)
        text += "x"
        if not restarted and time.monotonic() > until - 25:
            session.project.restart_service()
            restarted = True
    assert "They do until noon." not in session.frame_eval(SHOWN), "a page that waits shows no new reply"
    assert session.frame_eval(CURSOR) == [text, len(text), True]
    bar.wait(IS_NEW, seconds=60, what="the new copy after the typing")
    session.wait_layer()
    assert "They do until noon." in session.frame_eval(SHOWN)
    session.frame_wait("D.activeElement.localName==='textarea'", what="the cursor in the new copy")
    in_the_new_copy = session.frame_eval(CURSOR)
    assert in_the_new_copy == [text, len(text), True], "the text and the cursor go on in the new copy"
    wait_for(lambda: list(read_notes(session)["drafts"].values()) == [text], 35, "the text in the file")
    assert bar.eval(LINE) == "" and session.frame_eval(ALERTS) == ""


@pytest.mark.parametrize("size", [(1400, 900), (900, 700), (420, 800)])
def test_the_line_about_the_new_version_is_whole_inside_the_window(session, size):  # noqa: F811
    """Adversarial where: a narrow window cuts the line off, or the bar covers it."""
    open_place(session, "note")
    bar = session.browser
    press(session, "water")
    change_page(session)
    press(session, "s")
    bar.wait(f"({LINE})!==''", what="the line of the bar")
    try:
        bar.link.call("Emulation.setDeviceMetricsOverride", {"width": size[0], "height": size[1], "deviceScaleFactor": 1, "mobile": False})
        press(session, "s", 0.4)
        shown = bar.eval("(function(){var e=document.querySelector('[data-new-version]'),r=e.getBoundingClientRect();"
                         "var tops=[[r.left+3,r.top+3],[r.right-3,r.bottom-3]].map(function(p){e.style.pointerEvents='auto';"
                         "var on=document.elementFromPoint(p[0],p[1]);e.style.pointerEvents='none';return on===e;});"
                         "return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,cut:e.scrollWidth>e.clientWidth+1,tops:tops,"
                         "bar:document.querySelector('.top').getBoundingClientRect().bottom};})()")
    finally:
        bar.link.call("Emulation.setDeviceMetricsOverride", {"width": 1400, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    assert shown["left"] >= 0 and shown["right"] <= size[0] and not shown["cut"] and shown["tops"] == [True, True], shown
