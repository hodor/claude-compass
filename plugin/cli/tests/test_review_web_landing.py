"""Tests for a review address that ends in `#first-question`.

The bar opens, and once the page reports its open questions, the card of the
first unanswered question is shown, in view and focused. A review of several
pages opens the first page that holds an open question; with none, it opens at
its top. The links of the bar's "Waiting on you" list end in `#first-question`.

Each test runs a headless browser on a scratch project and a scratch port; no
window opens.

Adversarial themes: the first question taken instead of the first open one, the
page chosen by which frame reports first, focus set in a document that is not
on screen, a landing that repeats on every later report, a plain address that
lands too, and a waiting link that loses the fragment when the list is redrawn.
"""

import json
import time

import pytest

import reviewlib
from tests import review_browser as rb

CHROME = rb.find_chrome()

pytestmark = [
    pytest.mark.e2e_browser,
    pytest.mark.skipif(CHROME is None, reason="no headless Chrome or Edge installed (shotlib.find_executable "
                                              "found none; set COMPASS_SHOT_BROWSER to its executable)"),
]

FRAGMENT = "#first-question"
GARDEN = (rb.RECORD_REL, rb.PAGE_REL)
COMPOST = (rb.COMPOST_RECORD_REL, rb.COMPOST_PAGE_REL)
GARDEN_QUESTIONS = {
    "c-q1": "Do tall plants go on the north side?",
    "c-q2": "Does the path stay on the south side?",
    "c-q3": "Does the sun map show each hour?",
}
COMPOST_QUESTIONS = {
    "k-q1": "Does the compost bin go beside the north beds?",
    "k-q2": "Does the bin stay covered?",
}


def question(card, words):
    return {"id": card, "part": "question", "headline": words,
            "picture": rb.picture("pic-" + card, "A bed with a compass arrow"),
            "text": [words], "choices": ["Yes", "No"], "recommended": "Yes", "lines": "3-4", "sources": []}


def asking(cards, questions):
    """`cards` with the question cards `questions` after the overview."""
    rest = [c for c in cards["cards"][1:] if c["part"] != "question"]
    cards["cards"] = [cards["cards"][0], *(question(*item) for item in questions.items()), *rest]
    return cards


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    started = rb.HeadlessBrowser(CHROME, tmp_path_factory.mktemp("landing-browser"))
    yield started
    started.close()


@pytest.fixture
def project(browser):
    made = rb.GardenProject()
    try:
        made.build_page(asking(rb.garden_cards(), GARDEN_QUESTIONS))
        made.build_page(asking(rb.compost_cards(), COMPOST_QUESTIONS))
        made.commit_all("pages with questions")
        made.serve()
        browser.open("about:blank")
        yield made
    finally:
        try:
            browser.open("about:blank")
        finally:
            made.stop_service()
            made.remove()


def send(project, files, answered=()):
    """A review of `files` with the questions `answered` already answered;
    returns its id and bar address."""
    rid = project.request_review(files)
    path = reviewlib.review_dir(project.vault) / f"{rid}.request.json"
    for card in answered:
        page = GARDEN if card.startswith("c-") else COMPOST
        reviewlib.save_answer(path, files.index(page[1]), card, "yes", "", "about")
    return rid, project.bar_url(rid)


FOCUSED = ("(function(){var a=D.activeElement;var f=a&&a.closest&&a.closest('fieldset[data-answer-id]');"
           "return f?f.getAttribute('data-answer-id'):'';})()")


def in_view(selector):
    """Script for the shown page frame: whether `selector` is on screen."""
    return ("(function(){var e=D.querySelector(%s);if(!e||!e.offsetParent)return false;"
            "var r=e.getBoundingClientRect();return r.height>0&&r.top<F.innerHeight&&r.bottom>0"
            "&&r.left<F.innerWidth&&r.right>0;})()" % json.dumps(selector))


def fieldset(card):
    return f'fieldset[data-answer-id="{card}"]'


def wait_layer(browser):
    browser.wait("!!(D && D.querySelector('.cn-mode') && F.CompassNotes)", seconds=20, frame=True,
                 what="the note layer in the page frame")


def check_landed(browser, card):
    browser.wait(f"{FOCUSED} === {json.dumps(card)}", seconds=20, frame=True, what=f"focus on question {card}")
    browser.wait(in_view(fieldset(card)), frame=True, what=f"question {card} in view")
    time.sleep(2)  # later copies of the bar and later reports arrive
    assert browser.eval(FOCUSED, frame=True) == card, "the landing did not hold"
    assert browser.eval(in_view(fieldset(card)), frame=True)
    assert browser.eval("document.activeElement === " + rb.SHOWN_FRAME), "the page frame does not hold the focus"


def check_top(browser):
    wait_layer(browser)
    time.sleep(2)
    assert browser.eval(in_view('[data-card-id="c-overview"]'), frame=True), "the review did not open at its top"
    assert browser.eval(FOCUSED, frame=True) == ""


@pytest.mark.parametrize("answered, landing", [
    (("c-q1",), "c-q2"),
    ((), "c-q1"),
    (("c-q1", "c-q3"), "c-q2"),
], ids=["first answered", "none answered", "one open between answered"])
def test_the_address_lands_on_the_first_open_question(browser, project, answered, landing):
    """Adversarial where: the first question card is taken whether or not it
    holds an answer, or the card is brought into view without the focus."""
    _, url = send(project, GARDEN, answered)
    browser.open(url + FRAGMENT)
    check_landed(browser, landing)


@pytest.mark.parametrize("answered, fragment", [
    (tuple(GARDEN_QUESTIONS), FRAGMENT),
    ((), ""),
], ids=["no open question", "plain address"])
def test_a_review_opens_at_its_top_with_no_open_question_or_no_fragment(browser, project, answered, fragment):
    """Adversarial where: with every question answered the last or first one is
    still taken, or every bar address lands on a question."""
    _, url = send(project, GARDEN, answered)
    browser.open(url + fragment)
    check_top(browser)


@pytest.mark.parametrize("answered, landing", [
    (tuple(GARDEN_QUESTIONS), "k-q1"),
    (("c-q1", "c-q2"), "c-q3"),
], ids=["first page answered", "both pages open"])
def test_a_review_of_several_pages_lands_on_the_first_page_with_an_open_question(browser, project, answered,
                                                                                landing):
    """Adversarial where: only the first page is asked for its open questions,
    or the page that reports last takes the view from the first."""
    _, url = send(project, GARDEN + COMPOST, answered)
    browser.open(url + FRAGMENT)
    check_landed(browser, landing)


def test_the_view_moves_to_the_question_once_and_then_stays_with_the_person(browser, project):
    """Adversarial where: the fragment stays in the address, so each later
    report of open questions pulls the person to the next one."""
    rid, url = send(project, GARDEN)
    browser.open(url + FRAGMENT)
    check_landed(browser, "c-q1")
    browser.eval("D.querySelector(%s).click()" % json.dumps(fieldset("c-q1") + " input[type=radio]"), frame=True)
    notes = reviewlib.review_dir(project.vault) / f"{rid}.notes.1.json"
    deadline = time.monotonic() + 15
    while not (notes.exists() and "c-q1" in json.loads(notes.read_text(encoding="utf-8")).get("answers", {})):
        assert time.monotonic() < deadline, "the answer was not saved"
        time.sleep(0.1)
    browser.eval("F.deckGoTo(D.querySelector('[data-card-id=\"c-overview\"]').closest('section.slide')"
                 ".getAttribute('data-slide-id'))", frame=True)
    browser.eval("D.activeElement && D.activeElement.blur()", frame=True)
    time.sleep(4)
    assert browser.eval(in_view('[data-card-id="c-overview"]'), frame=True), "the view moved on its own"
    assert browser.eval(FOCUSED, frame=True) == ""


HREFS = "Array.from(document.querySelectorAll('.waiting-on-you a')).map(function(a){return a.getAttribute('href');})"


def test_a_click_in_the_waiting_list_lands_on_that_reviews_first_open_question(browser, project):
    """Adversarial where: the list links to the bare bar address, a list redrawn
    from a later copy of the bar drops the fragment, or the click lands on the
    question of the review left behind."""
    _, url = send(project, GARDEN)
    other, _ = send(project, COMPOST, answered=("k-q1",))
    browser.open(url)
    wait_layer(browser)
    browser.wait(f"{HREFS}.some(function(h){{return h.indexOf({json.dumps(other)})>=0;}})",
                 what="the other review in the waiting list")
    drawn = browser.eval(HREFS)
    assert all(h.endswith(FRAGMENT) for h in drawn), drawn

    third = ".compass/specs/SPEC-003-paths.md"
    project.write_record("# Paths\n\nWhich path edge is used?\n", third)
    project.commit_all("paths record")
    third_page = ".compass/specs/SPEC-003-paths.html"
    (project.root / third_page).write_bytes((project.root / rb.PAGE_REL).read_bytes())
    project.commit_all("paths page")
    later = project.request_review((third, third_page))
    browser.wait(f"{HREFS}.some(function(h){{return h.indexOf({json.dumps(later)})>=0;}})", seconds=30,
                 what="the later review in the redrawn list")
    redrawn = browser.eval(HREFS)
    assert all(h.endswith(FRAGMENT) for h in redrawn), redrawn

    browser.eval("Array.from(document.querySelectorAll('.waiting-on-you a')).find(function(a){"
                 "return a.getAttribute('href').indexOf(%s)>=0;}).click()" % json.dumps(other))
    browser.wait(f"location.pathname.indexOf({json.dumps(other)})>=0", what="the other review's bar")
    check_landed(browser, "k-q2")
