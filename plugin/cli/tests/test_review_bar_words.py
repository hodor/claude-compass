"""Tests for the words and grouping of the review bar's answer controls.

What they pin (builds on `test_review_web.py`).

    A document's panel holds its own answer group: "Approve this document" and
    "Needs changes", with the hint that the review stays open under them. The
    review's "Finish review" button sits in the bar header, apart from every
    panel, with the hint that it approves what is unanswered and closes the
    review. No button reads "Done"; the protocol's `data-action="done"` is
    unchanged. A document that holds an answer says "You approved this
    document" or "You asked for changes" while both answer buttons stay on. A
    finished review says "Review finished: closed, read-only" in the bar and
    the state line.

Adversarial themes: a Finish button placed inside a panel where it reads as a
per-document answer, a hint missing from one of several panels, an answered
document that still shows the old "Approved" or "Sent" wording, a finished bar
that keeps offering the hint of an open review, a Done label left in a script
string.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web import web_module  # noqa: E402

ANSWER_HINT = "The review stays open: you can keep adding notes or change your answer."
FINISH_HINT = "Approves anything not yet answered and closes the review. Nothing can be changed after."
DOCS = [
    {"title": "Plan", "page": None, "verdict": None},
    {"title": "Spec", "page": None, "verdict": "approved"},
    {"title": "Notes", "page": None, "verdict": "changes"},
]


def panels(page):
    return re.findall(r'<section role="tabpanel".*?</section>', page, re.DOTALL)


def header(page):
    return re.search(r'<header class="top">.*?</header>', page, re.DOTALL).group(0)


def labels(markup, action):
    """The accessible names of the buttons for `action`."""
    return re.findall(rf'<button[^>]*data-action="{action}"[^>]*aria-label="([^"]*)"', markup)


def contents(markup, action):
    return re.findall(rf'<button[^>]*data-action="{action}"[^>]*>(.*?)</button>', markup, re.DOTALL)


def visible_text(markup):
    """The text a reader sees: tags, attribute values and the screen-reader-only labels removed."""
    markup = re.sub(r'<span class="sr">.*?</span>', "", markup, flags=re.DOTALL)
    markup = re.sub(r"<script>.*?</script>|<style>.*?</style>", "", markup, flags=re.DOTALL)
    return re.sub(r"<[^>]*>", " ", markup)


def test_every_panel_carries_the_answer_buttons_and_their_hint():
    page = web_module().bar_html("Ship it?", DOCS)
    found = panels(page)
    assert len(found) == 3
    for panel in found:
        assert labels(panel, "approve") == ["Approve this document"]
        assert labels(panel, "changes") == ["Needs changes"]
        for action in ("approve", "changes"):
            [inside] = contents(panel, action)
            assert inside.startswith('<svg class="ico"') and not visible_text(inside).strip(), action
        assert panel.count(ANSWER_HINT) == 2
        assert ANSWER_HINT not in visible_text(panel)
        assert "What should change?" not in visible_text(panel)
        assert labels(panel, "done") == []


def test_finish_review_sits_in_the_bar_header_with_its_hint_and_outside_every_panel():
    page = web_module().bar_html("Ship it?", DOCS)
    assert labels(header(page), "done") == ["Finish review"]
    assert FINISH_HINT in header(page)
    assert FINISH_HINT not in visible_text(header(page))
    [inside] = contents(header(page), "done")
    assert inside.startswith('<svg class="ico"') and not visible_text(inside).strip()
    assert ANSWER_HINT not in header(page)
    assert all("Finish review" not in panel and FINISH_HINT not in panel for panel in panels(page))
    assert 'data-action="done"' in page


def test_no_button_of_the_bar_reads_done():
    for kwargs in ({}, {"working": True}, {"finished": True}):
        page = web_module().bar_html("Ship it?", DOCS, **kwargs)
        assert not re.search(r"<button[^>]*>\s*Done\s*</button>", page)
        script = re.search(r"<script>(.*?)</script>", page, re.DOTALL).group(1)
        assert "Done" not in script


def test_an_answered_document_says_its_answer_plainly_and_keeps_both_buttons_on():
    found = panels(web_module().bar_html("Ship it?", DOCS))
    assert re.search(r'<p class="state"[^>]*>You approved this document</p>', found[1])
    assert re.search(r'<p class="state"[^>]*>You asked for changes</p>', found[2])
    assert re.search(r'<p class="state"[^>]*></p>', found[0])
    for panel in found[1:]:
        for action in ("approve", "changes"):
            tag = re.search(rf'<button[^>]*data-action="{action}"[^>]*>', panel).group(0)
            assert not re.search(r"\sdisabled(\s|>)", tag)


def test_a_finished_review_says_so_in_the_bar_and_the_state_line_and_drops_the_open_hint():
    page = web_module().bar_html("Ship it?", DOCS, finished=True)
    closed = "Review finished: closed, read-only"
    assert f'<p class="finished" role="status">{closed}</p>' in header(page)
    assert re.search(rf'<p class="review-state"[^>]*data-state="closed">{closed}</p>', page)
    assert FINISH_HINT not in header(page)
    assert re.search(r"\sdisabled(\s|>)", re.search(r'<button[^>]*data-action="done"[^>]*>', page).group(0))


def test_the_script_words_a_send_with_the_plain_answer_wording():
    script = web_module().BAR_SCRIPT
    assert "You approved this document" in script and "You asked for changes" in script
    assert "Finish review is ready when Compass is done." in script
    assert "__" not in re.sub(r"__proto__", "", script)
