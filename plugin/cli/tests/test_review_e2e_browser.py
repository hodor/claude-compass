"""End-to-end tests of the web review flow in a headless browser.

Each test builds an invented garden-planner record and page with `compass deck
build`, starts the note service on a scratch port, sends the review with
`compass review <record> <page>`, opens the review bar's address in a headless
Chrome or Edge, and plays both sides: the human presses the page's own buttons
and draws with the mouse, Compass runs `compass review --wait`, `--reply`,
`--tour` and `--progress` as separate processes.

Run them alone with `pytest -m e2e_browser`. They are skipped, with the reason,
when no Chrome or Edge is installed. The browser never draws a window
(`--headless=new`), `COMPASS_NO_LAUNCH` stays set in every process, and every
project, home folder, denylist and port is a scratch one.

Adversarial themes: a note whose words were typed but never saved, a send that
never reaches the waiting agent, a revised page that stays out of sight until
the human reopens it, a tour that a stale page plays and claims, words typed
while Compass works, a second send of one review, a send the service refuses,
a send no wait has taken yet, answers that never leave the page, a finished
review whose wait never ends, a notes list or a thread whose order moves
when replies arrive, unsent words in several notes lost when the revised page
loads, a page rebuilt after Compass reported done, Needs changes and the move
to the next version, and a review of two documents.
"""

import json
import re
import time

import pytest

from tests import review_browser as rb

CHROME = rb.find_chrome()

pytestmark = [
    pytest.mark.e2e_browser,
    pytest.mark.skipif(CHROME is None, reason="no headless Chrome or Edge installed (shotlib.find_executable "
                                              "found none; set COMPASS_SHOT_BROWSER to its executable)"),
]

REPLY = "The path stays clear: tall plants sit on the north edge of each bed."
TOUR = [
    {"note": "n1", "card": "c-overview", "text": "The overview keeps the path clear. You asked about the path."},
    {"card": "c-finding", "text": "The finding now counts 1 shaded bed. The second count of the log found it."},
]


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    started = rb.HeadlessBrowser(CHROME, tmp_path_factory.mktemp("e2e-browser"))
    yield started
    started.close()


@pytest.fixture
def session(browser):
    project = rb.GardenProject()
    try:
        browser.open("about:blank")
        made = rb.ReviewSession(project, browser)
        yield made
        if made.waiter is not None:
            made.waiter.kill()
            made.waiter.communicate()
        browser.open("about:blank")
        project.stop_service()
        others = [line for line in project.launched()
                  if not line.startswith(f"http://127.0.0.1:{project.port}/r/")]
        assert not others, f"a launch other than the review's own address was asked for: {others}"
    finally:
        project.stop_service()
        project.remove()


def first_round(session, text="Tall plants also shade the path."):
    """The human draws a note on the overview picture, types `text` without
    saving it and presses Send; returns what the waiting agent printed."""
    session.open_bar()
    session.draw_note("pic-overview", text)
    session.start_wait()
    session.send()
    return session.wait_output()


def revised_round(session):
    """The first round, then Compass answers it and reports done."""
    first_round(session)
    session.compass_round([("n1", REPLY)], TOUR)


def tour_text(session):
    return session.frame_eval("(function(){var t=D.querySelector('.cn-tour');"
                              "return t&&!t.hidden?t.innerText:'';})()")


def test_the_review_bar_shows_the_built_page_with_its_note_layer(session):
    """Adversarial where: the bar's address opens no page frame, the frame
    holds a page other than the one `compass deck build` wrote, or the note
    layer never boots in it."""
    session.open_bar()
    assert session.browser.eval("document.title").endswith(f" - {rb.TITLE}")
    text = session.frame_eval("D.body.innerText")
    assert "You decide where the garden planner places tall plants." in text
    assert rb.FINDING_V1 in session.frame_eval("D.body.innerHTML")
    assert session.frame_eval("!!D.querySelector('#pic-overview')")
    assert "Send to Compass" in text


def test_a_note_typed_but_never_saved_reaches_the_waiting_agent_with_its_text(session):
    """Adversarial where: Send counts only notes whose words were saved with
    Add message, so the typed words stay a draft, Send says there is nothing
    to send, and the agent's wait never ends."""
    out = first_round(session)
    assert re.search(rf"^sent {re.escape(session.review_id)} 1: \S+: 1 open notes$", out, re.M), out
    assert "human: Tall plants also shade the path." in out, out


def test_a_revised_round_shows_the_reply_the_new_page_and_the_tour_without_reopening(session):
    """Adversarial where: the open page keeps the page it loaded before
    Compass rebuilt it, so the human sees the old card text and no "Since your
    last review" until he closes and reopens the page; or the stale page plays
    the tour and claims its round, so the revised page never shows it."""
    revised_round(session)
    session.frame_wait("D.body.innerHTML.indexOf(%s) >= 0" % json.dumps(rb.FINDING_V2), seconds=20,
                       what="the revised finding on the open page")
    session.wait_layer()
    assert session.frame_eval("D.body.innerHTML.indexOf(%s) < 0" % json.dumps(rb.FINDING_V1))
    assert session.frame_eval("!!D.querySelector('.since-page')"), "the revised page has no Since box"
    assert session.frame_eval("D.body.textContent.indexOf(%s) >= 0" % json.dumps(REPLY)), "the reply is not shown"
    first = session.frame_wait("(function(){var t=D.querySelector('.cn-tour');"
                               "return t&&!t.hidden&&getComputedStyle(t).display!=='none'?t.innerText:'';})()",
                               seconds=10, what="the tour starting by itself")
    assert "Step 1 of 2" in first, first
    assert TOUR[0]["text"] in session.frame_eval("D.body.innerText")
    assert session.frame_eval("!D.documentElement.classList.contains('since-open') && "
                              "!!D.querySelector('section.slide.on [data-card-id=c-overview]')"), \
        "the first tour step leaves its card hidden behind the Since box"
    session.press_frame_button("Next")
    second = session.frame_wait("(function(){var t=D.querySelector('.cn-tour');"
                                "return t&&t.innerText.indexOf('Step 2 of 2')>=0?t.innerText:'';})()",
                                what="the second tour step")
    assert TOUR[1]["text"] in second, second
    session.browser.wait("(function(){var f=%s;return f.deckState&&f.deckState.count==='Slide 3 of 5';})()"
                         % rb.SHOWN_FRAME, what="the bar showing the finding's slide")
    assert session.frame_eval("!!D.querySelector('section.slide.on [data-card-id=c-finding]')")


def test_a_second_send_of_the_same_review_reaches_the_waiting_agent(session):
    """Adversarial where: after a revised round the page's send counter, its
    open-note count or its stale session drops the second send, so the words
    typed in reply to Compass stay a draft or Send says there is nothing to
    send."""
    revised_round(session)
    session.frame_wait("!!(F.CompassNotes && D.body.innerText.indexOf('Compass is done') >= 0 && "
                       "D.body.textContent.indexOf(%s) >= 0)" % json.dumps(REPLY), seconds=20,
                       what="the reply and Compass's done status on the open page")
    if tour_text(session):
        session.press_frame_button("End tour")
    session.go_to_card("c-overview")
    if not session.frame_eval("Array.from(D.querySelectorAll('.cn-thread')).some(function(t){"
                              "return !t.hidden && t.textContent.indexOf('shade the path')>=0;})"):
        session.frame_eval("(function(){var b=D.querySelector('[data-note-id=n1]');if(b)b.click();return true;})()")
    session.type_in_note("shade the path", "Then keep the path one metre wide.")
    session.start_wait()
    session.send()
    out = session.wait_output()
    assert re.search(rf"^sent {re.escape(session.review_id)} 2: ", out, re.M), out
    assert "Then keep the path one metre wide." in out, out


def test_words_typed_while_compass_works_survive_the_revised_page_and_go_with_the_next_send(session):
    """Adversarial where: the page keeps the old round's working state while
    the human's cursor sits in a note, so Send stays off and the words stay a
    draft; or the revised page loads without the words typed into the note."""
    first_round(session)

    def human_types():
        session.frame_wait("D.body.textContent.indexOf(%s) >= 0" % json.dumps(REPLY), what="the reply")
        session.type_in_note("shade the path", "Then keep the path one metre wide.")

    session.compass_round([("n1", REPLY)], TOUR, during=human_types)
    session.frame_wait("!!(F.CompassNotes && D.body.innerText.indexOf('Compass is done') >= 0)", seconds=20,
                       what="Compass's done status on the open page")
    session.wait_layer()
    held = session.frame_eval("Array.from(D.querySelectorAll('.cn-field')).map(function(t){return t.value;})")
    assert "Then keep the path one metre wide." in held, held
    if tour_text(session):
        session.press_frame_button("End tour")
    session.start_wait()
    session.send()
    out = session.wait_output()
    assert re.search(rf"^sent {re.escape(session.review_id)} 2: ", out, re.M), out
    assert "Then keep the path one metre wide." in out, out


def test_a_send_the_service_refuses_turns_send_back_on_and_a_second_press_reaches_the_agent(session):
    """Adversarial where: a send the service answers with a refusal leaves
    the page in its sent state with Send off and no word said, so the words
    never reach Compass and nothing tells the human."""
    session.open_bar()
    # The bar makes the page's calls, so the stand-in for a service that drops a save sits in the bar.
    session.browser.eval("(function(){var real=window.fetch;window.fetch=function(url,init){"
                         "var body=init&&init.body?JSON.parse(init.body):null;"
                         "if(body&&body.type==='notes'&&!window.__letNotes){return Promise.resolve(new Response("
                         "JSON.stringify({type:'saved',rev:body.rev}),{status:200,headers:{'Content-Type':"
                         "'application/json'}}));}return real.call(window,url,init);};return true;})()")
    session.draw_note("pic-overview", "Tall plants also shade the path.")
    session.send()
    hint = session.frame_wait("(function(){var b=Array.from(D.querySelectorAll('button')).find(function(x){"
                              "return x.textContent.trim()==='Send to Compass';});var h=D.querySelector('.cn-hint');"
                              "return !b.disabled&&h&&!h.hidden?h.textContent:'';})()", seconds=10,
                              what="Send turned back on with a word on the refused send")
    assert "not sent" in hint.lower(), hint
    assert not any(name.split(".")[1] == "send" for name in session.review_files()), session.review_files()
    session.browser.eval("(window.__letNotes = true)")
    session.start_wait()
    session.send()
    out = session.wait_output()
    assert re.search(rf"^sent {re.escape(session.review_id)} 1: \S+: 1 open notes$", out, re.M), out
    assert "human: Tall plants also shade the path." in out, out


def test_a_send_no_wait_has_taken_stays_open_until_a_wait_hands_it_on(session):
    """Adversarial where: a done that Compass reports without taking the
    newest send marks that send answered, so the send is lost; or the page
    stays stuck once a wait finally takes it and Compass reports done."""
    first_round(session)
    session.project.compass("review", "--progress", session.review_id, "done", "Ready")
    session.frame_wait("D.body.innerText.indexOf('Compass is done') >= 0", what="the first round's done")
    session.type_in_note("shade the path", "Then keep the path one metre wide.")
    session.send()
    session.frame_wait("(function(){var b=Array.from(D.querySelectorAll('button')).find(function(x){"
                       "return x.textContent.trim()==='Send to Compass';});return b.disabled;})()",
                       what="Send off after the second send")
    session.project.compass("review", "--progress", session.review_id, "done", "Ready")
    time.sleep(1.5)
    assert session.frame_eval("Array.from(D.querySelectorAll('button')).find(function(x){"
                              "return x.textContent.trim()==='Send to Compass';}).disabled"), \
        "a done written before the second send was taken reopened Send"
    session.start_wait()
    out = session.wait_output()
    assert re.search(rf"^sent {re.escape(session.review_id)} 2: ", out, re.M), out
    assert "Then keep the path one metre wide." in out, out
    session.project.compass("review", "--progress", session.review_id, "done", "Ready")
    session.frame_wait("(function(){var b=Array.from(D.querySelectorAll('button')).find(function(x){"
                       "return x.textContent.trim()==='Send to Compass';});return !b.disabled;})()",
                       what="Send back on once the taken send is answered")


def test_chosen_and_typed_answers_reach_the_waiting_agent(session):
    """Adversarial where: an answer chosen and typed on the page is never
    posted, so Send says there is nothing to send, or the wait prints no
    answers block."""
    session.open_bar()
    session.go_to_card("c-question")
    radio = session.rect_of("[data-answer-id=c-question] input[type=radio][value=no]")
    session.browser.click(radio[0] + radio[2] / 2, radio[1] + radio[3] / 2)
    area = session.rect_of("[data-answer-id=c-question] textarea")
    session.browser.click(area[0] + area[2] / 2, area[1] + area[3] / 2)
    session.browser.type_text("South beds get the evening sun.")
    time.sleep(0.5)
    session.start_wait()
    session.send()
    out = session.wait_output()
    assert re.search(rf"^answers {re.escape(session.review_id)} send 1: 1 changed of 1$", out, re.M), out
    assert 'c-question no "South beds get the evening sun."' in out, out


def test_finish_review_stays_off_until_the_question_is_answered_then_ends_the_wait_and_closes(session):
    """Adversarial where: Finish review is on while a question is open, stays
    off once the human answers it, or closes the page but writes no answer, so
    the agent's wait never ends, or the next wait does not print closed."""
    done_off = "document.querySelector('[data-action=done]').disabled"
    session.open_bar()
    assert session.browser.eval(done_off), "Finish review is on while the page's question is open"
    session.go_to_card("c-question")
    radio = session.rect_of("[data-answer-id=c-question] input[type=radio][value=no]")
    session.browser.click(radio[0] + radio[2] / 2, radio[1] + radio[3] / 2)
    session.browser.wait("!" + done_off, what="Finish review on once the question is answered")
    session.start_wait()
    session.press_bar_button("done")
    out = session.wait_output()
    assert '"verdict": "approved"' in out.replace("'", '"'), out
    session.start_wait()
    again = session.wait_output()
    assert f"closed {session.review_id}" in again, again


def test_the_notes_list_and_each_thread_keep_their_order_through_a_revised_round(session):
    """Adversarial where: the notes list sorts by what is on screen or by
    arrival, so once Compass replies, the page reloads or the tour moves to
    another slide, a note drops out of document order; or a reply is drawn
    above the message it answers."""
    session.open_bar()
    session.go_to_card("c-finding")
    session.draw_note("pic-finding", "Count the beds twice.")
    session.go_to_card("c-overview")
    session.draw_note("pic-overview", "Name the path.")
    session.go_to_card("c-idea")
    session.draw_note("pic-idea", "Draw the sun map later.")
    session.start_wait()
    session.send()
    session.wait_output()

    def order():
        toggle = session.rect_of(".cn-notes-toggle")
        session.browser.click(toggle[0] + toggle[2] / 2, toggle[1] + toggle[3] / 2)
        rows = session.frame_wait("(function(){var r=Array.from(D.querySelectorAll('.cn-notes-row'));"
                                  "return r.length?r.map(function(b){return b.getAttribute('data-row-note-id');}):null;})()",
                                  what="the notes list")
        session.browser.click(toggle[0] + toggle[2] / 2, toggle[1] + toggle[3] / 2)
        return rows

    document_order = ["n2", "n1", "n3"]
    assert order() == document_order
    session.compass_round(
        [("n1", "Counted twice: the numbers hold."), ("n2", "The path is named in the record."),
         ("n3", "The sun map stays an idea.")],
        [{"note": "n2", "card": "c-overview", "text": "The overview names the path."},
         {"note": "n1", "card": "c-finding", "text": "The finding was counted twice."}])
    session.frame_wait("D.body.innerHTML.indexOf(%s) >= 0" % json.dumps(rb.FINDING_V2), seconds=20,
                       what="the revised page")
    session.wait_layer()
    session.frame_wait("D.body.textContent.indexOf('Counted twice') >= 0", what="the replies")
    assert order() == document_order, "after the replies"
    if tour_text(session):
        session.press_frame_button("Next")
        time.sleep(0.5)
        assert order() == document_order, "with the tour on another slide"
    thread = session.frame_eval(
        "(function(){var t=Array.from(D.querySelectorAll('.cn-thread')).find(function(x){"
        "return x.textContent.indexOf('Count the beds twice.')>=0;});"
        "return Array.from(t.querySelectorAll('.cn-msg')).map(function(m){return m.textContent;});})()")
    human = next(i for i, text in enumerate(thread) if "Count the beds twice." in text)
    reply = next(i for i, text in enumerate(thread) if "Counted twice: the numbers hold." in text)
    assert human < reply, thread


def field_values(session):
    return session.frame_eval("Array.from(D.querySelectorAll('.cn-field')).map(function(t){return t.value;})")


def wait_revised(session, finding=rb.FINDING_V2, seconds=20):
    session.frame_wait("D.body.innerHTML.indexOf(%s) >= 0" % json.dumps(finding), seconds=seconds,
                       what="the revised page on the open tab")
    session.wait_layer()


def visible_tour(session, seconds=10):
    return session.frame_wait("(function(){var t=D.querySelector('.cn-tour');"
                              "return t&&!t.hidden&&getComputedStyle(t).display!=='none'?t.innerText:'';})()",
                              seconds=seconds, what="the tour on the shown page")


def test_every_note_keeps_its_unsaved_words_when_the_revised_page_loads(session):
    """Adversarial where: the page keeps one unsaved draft, so when the
    revised page loads, the words typed in every note but the last are
    gone."""
    session.open_bar()
    session.draw_note("pic-overview", "First words, never saved.")
    session.go_to_card("c-finding")
    session.draw_note("pic-finding", "Second words, never saved.")
    session.project.write_record(rb.RECORD_V2)
    session.project.commit_all("revise the garden planner record")
    session.rebuild_page(rb.PAGE_REL, rb.garden_cards(rb.FINDING_V2))
    session.project.commit_all("revise the garden planner page")
    wait_revised(session)
    held = field_values(session)
    assert "First words, never saved." in held, held
    assert "Second words, never saved." in held, held


def test_a_page_rebuilt_after_done_still_shows_its_tour_on_the_revised_page(session):
    """Adversarial where: Compass reports done before it rebuilds the page,
    the stale page plays the tour and marks the round seen, and the revised
    page that loads next never shows the tour."""
    first_round(session)
    session.compass_round([("n1", REPLY)], TOUR, rebuild_after_done=True)
    wait_revised(session)
    first = visible_tour(session)
    assert "Step 1 of 2" in first, first
    assert TOUR[0]["text"] in session.frame_eval("D.body.innerText")


def test_needs_changes_ends_the_wait_and_the_open_tab_moves_to_the_next_version(session):
    """Adversarial where: Needs changes writes no answer the agent's wait
    reads, the bar takes up to half a minute to say Compass is working, or
    the open tab stays on the old review when Compass sends the revised
    document as a new review."""
    session.open_bar()
    session.type_in_bar("Count the north beds again.")
    session.start_wait()
    session.press_bar_button("changes")
    out = session.wait_output()
    assert '"verdict": "changes"' in out.replace("'", '"'), out
    assert "Count the north beds again." in out, out
    session.project.compass("review", "--progress", session.review_id, "working", "Counting the beds again")
    session.browser.wait("(document.querySelector('.review-state')||{}).textContent.indexOf("
                         "'Counting the beds again') >= 0", seconds=8,
                         what="the bar saying what Compass works on within seconds of the answer")
    session.project.write_record(rb.RECORD_V2)
    session.project.commit_all("revise the garden planner record")
    session.rebuild_page(rb.PAGE_REL, rb.garden_cards(rb.FINDING_V2))
    session.project.commit_all("revise the garden planner page")
    following = session.project.request_review()
    assert following != session.review_id
    session.browser.wait("location.pathname.indexOf(%s) >= 0" % json.dumps(f"/r/{following}/"), seconds=30,
                         what="the open tab moving to the next version's bar")
    session.wait_layer()
    assert session.frame_eval("D.body.innerHTML.indexOf(%s) >= 0" % json.dumps(rb.FINDING_V2))


@pytest.fixture
def two_documents(browser):
    project = rb.GardenProject()
    try:
        browser.open("about:blank")
        made = rb.ReviewSession(project, browser, compost=True)
        yield made
        if made.waiter is not None:
            made.waiter.kill()
            made.waiter.communicate()
        browser.open("about:blank")
    finally:
        project.stop_service()
        project.remove()


def test_a_two_document_review_takes_a_send_from_each_page_tours_across_both_and_answers_each(two_documents):
    """Adversarial where: the second document's page sends into the first
    document's files, the revised round reloads one page only, the tour stops
    at the end of the first document instead of moving to the second tab, or
    approving one document closes the other."""
    session = two_documents
    session.open_bar()
    assert session.browser.eval("document.querySelectorAll('[role=tab]').length") == 2
    session.draw_note("pic-overview", "Tall plants also shade the path.")
    session.start_wait()
    session.send()
    out = session.wait_output()
    assert re.search(r"^sent \S+ 1: specs/SPEC-001-garden\.html: 1 open notes$", out, re.M), out
    session.show_tab(1)
    session.go_to_card("k-finding")
    session.draw_note("pic-k-finding", "Cover the bin with a lid.")
    session.start_wait()
    session.send()
    out = session.wait_output()
    assert re.search(r"^sent \S+ \d+: specs/SPEC-002-compost\.html: 1 open notes$", out, re.M), out
    assert "human: Cover the bin with a lid." in out, out
    session.show_tab(0)
    tour = [{"card": "c-finding", "text": "The garden finding now counts 1 shaded bed."},
            {"card": "k-finding", "text": "The compost finding now says 7 days with a lid."}]
    session.compass_round([], tour, compost=True)
    wait_revised(session)
    first = visible_tour(session)
    assert "Step 1 of 2" in first, first
    session.press_frame_button("Next")
    session.wait_tab(1)
    second = visible_tour(session)
    assert "Step 2 of 2" in second and tour[1]["text"] in second, second
    assert session.frame_eval("D.body.innerHTML.indexOf(%s) >= 0" % json.dumps(rb.COMPOST_FINDING_V2)), \
        "the second document's page was not revised in place"
    session.start_wait()
    session.press_bar_button("approve")
    out = session.wait_output()
    assert re.search(r"^file \S*SPEC-002-compost\S* approved", out, re.M), out
    assert re.search(r"^still open \S+: \S*SPEC-001-garden", out, re.M), out
