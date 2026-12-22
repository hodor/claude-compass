"""Known faults of the web review round trip, each kept as a failing test.

Each test plays the moment of one fault in a headless browser and through the
`compass review` command line, with the same scratch project, home folder,
note service port and `COMPASS_NO_LAUNCH` guard as `test_review_e2e_browser.py`.
Run them alone with `pytest -m e2e_browser tests/test_review_e2e_faults.py -rxs`;
they are skipped, with the reason, when no Chrome or Edge is installed.

A test first drives the review into the faulty moment and checks the facts it
needs: if the harness itself misbehaves it fails with a plain assertion. It
then raises `DefectShown`, naming what the page showed and what the review
files held, as soon as the faulty state is seen. The lines after that assert
what the review should do. Each test is marked
`xfail(raises=DefectShown, strict=True)`: while the fault exists the test
reports as expected-failed with its message, and once the fault is gone the
test passes, which a strict mark reports as a failure until the mark is
removed.

Faults: a service restart on the same port with a page open; a service start on
another port with a page open; a second tab of one review; two waiting commands
taking one send; a send printed with no marker written; a send whose answer was
lost on the way back to the page; a review withdrawn with a send outstanding; a
newer review of the same documents with a send outstanding.
"""

import json
import re
import subprocess
import time
import http.client

import pytest

from tests import review_browser as rb

CHROME = rb.find_chrome()

pytestmark = [
    pytest.mark.e2e_browser,
    pytest.mark.skipif(CHROME is None, reason="no headless Chrome or Edge installed (shotlib.find_executable "
                                              "found none; set COMPASS_SHOT_BROWSER to its executable)"),
]

CONNECTION_NOTICE = "not saved: run compass review --serve"
OWN_ADDRESS = re.compile(r"^http://127\.0\.0\.1:\d+/r/")
WORDS = "Tall plants also shade the path."


def mark_known_fault(reason):
    return pytest.mark.xfail(raises=rb.DefectShown, strict=True, reason=reason)


def end_command(process):
    """End a command a test started and collect what is left of its output."""
    if process.poll() is None:
        process.kill()
    try:
        process.communicate()
    except ValueError:
        pass


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    started = rb.HeadlessBrowser(CHROME, tmp_path_factory.mktemp("e2e-faults"))
    yield started
    started.close()


@pytest.fixture
def session(browser):
    project = rb.GardenProject()
    extra = []
    try:
        browser.open("about:blank")
        made = rb.ReviewSession(project, browser)
        made.extra = extra
        yield made
        for item in extra:
            if hasattr(item, "kill"):
                end_command(item)
            else:
                item.close()
        if made.waiter is not None:
            end_command(made.waiter)
        browser.open("about:blank")
        project.stop_service()
        others = [line for line in project.launched() if not OWN_ADDRESS.match(line)]
        assert not others, f"a launch other than a review's own address was asked for: {others}"
    finally:
        project.stop_service()
        project.remove()


def read_page_state(session):
    """What the human's page shows: the character's look and words, the status
    line, the hint, every notice, whether Send is off, and the bar's line."""
    shown = session.frame_eval(
        "(function(){var c=D.querySelector('.cn-character'),m=D.querySelector('.cn-character-message'),"
        "s=D.querySelector('.cn-status'),h=D.querySelector('.cn-hint'),"
        "b=Array.from(D.querySelectorAll('button')).find(function(x){return x.textContent.trim()==='Send to Compass';});"
        "return {look:c?c.getAttribute('data-look'):null,said:m?m.textContent.trim():'',"
        "status:s&&!s.hidden?s.textContent.trim():'',hint:h&&!h.hidden?h.textContent.trim():'',"
        "notices:Array.from(D.querySelectorAll('[role=alert]')).map(function(x){return x.textContent;}),"
        "send_off:b?b.disabled:null};})()")
    bar = session.browser.eval("(document.querySelector('.review-state')||{}).textContent||''")
    return {**(shown or {}), "bar": (bar or "").strip()}


def find_notes_path(session):
    return session.project.vault / "tmp" / "review" / f"{session.review_id}.notes.1.json"


def read_notes(session):
    path = find_notes_path(session)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"notes": []}


def write_notes(session, body):
    find_notes_path(session).write_text(json.dumps(body, indent=1), encoding="utf-8")


def read_note_texts(session):
    return [[m.get("text") for m in n.get("messages", [])] for n in read_notes(session)["notes"]]


def save_note(session):
    """Press the last shown "Add message" button of the page."""
    pressed = session.frame_eval(
        "(function(){var b=Array.from(D.querySelectorAll('button')).filter(function(x){"
        "return x.textContent.trim()==='Add message'&&x.offsetParent;});if(!b.length)return 0;"
        "b[b.length-1].click();return b.length;})()")
    assert pressed, "the page shows no Add message button"
    time.sleep(0.5)


def wait_for(check, seconds, what):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting for {what}")


def wait_connected(session, seconds=40):
    """Wait until the page frame shows no connection notice."""
    wait_for(lambda: not session.frame_eval("Array.from(D.querySelectorAll('[role=alert]')).length"), seconds,
             "the page to show no connection notice")


def check_service_answers(project):
    """Whether the project's note service answers on the port `serve.json` names."""
    info = json.loads((project.vault / "tmp" / "review" / "serve.json").read_text(encoding="utf-8"))
    connection = http.client.HTTPConnection("127.0.0.1", info["port"], timeout=3)
    try:
        connection.request("GET", "/ping")
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def stop_reading(waiter, seconds):
    """What a waiting command printed within `seconds`, or "" when it printed
    nothing and was ended."""
    try:
        out, err = waiter.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:
        waiter.kill()
        waiter.communicate()
        return ""
    return out + err


def hold_after_print(session, text):
    """The human sends one note holding `text`; the first waiting command
    starts printing it into a pipe nobody reads, so it stops inside the print
    with the send's marker unwritten. Returns that waiting command."""
    session.open_bar()
    session.draw_note("pic-overview", text)
    held = session.start_wait()
    session.send()
    wait_for(lambda: session.list_send_files(), 15, "the send file")
    time.sleep(2.5)
    assert held.poll() is None, "the first waiting command ended instead of stopping inside its print"
    assert not session.list_taken_markers(), session.list_taken_markers()
    return held


LARGE_NOTE = (WORDS + " ") * 12000


@mark_known_fault("restart: a service restart empties the page's saved copy of each note, so the page's older value "
             "of a note field replaces the one another writer saved (reviewserve.py:1409 Page(), reviewlib.py:2004)")
def test_a_restart_on_the_same_port_keeps_a_note_field_another_writer_changed(session):
    """Adversarial where: the service forgets the copy of each note it last
    saved for an open page, so the next save from that page applies every field
    of every note it holds over the file, and a note another writer marked
    resolved in the meantime turns open again."""
    session.open_bar()
    session.draw_note("pic-overview", WORDS)
    save_note(session)
    wait_for(lambda: read_note_texts(session) == [[WORDS]], 10, "the first note in the files")
    session.project.restart_service()
    wait_connected(session)
    body = read_notes(session)
    for note in body["notes"]:
        note["resolved"] = True
    write_notes(session, body)
    session.go_to_card("c-finding")
    session.draw_note("pic-finding", "Count the beds twice.")
    save_note(session)
    wait_for(lambda: len(read_notes(session)["notes"]) == 2, 10, "the second note in the files")
    resolved = {n["id"]: n.get("resolved") for n in read_notes(session)["notes"]}
    if resolved.get("n1") is not True:
        raise rb.DefectShown(f"after a restart on the same port, a save from the open page turned note n1 open "
                             f"again over the resolved value another writer saved; notes: {resolved}; "
                             f"page: {read_page_state(session)}")
    assert resolved["n1"] is True


@mark_known_fault("another port: a page keeps retrying the old address for good, shows the notice that tells the human "
             "to start the service, and its send never arrives (reviewserve.py:321 EventSource, :330 onerror)")
def test_a_page_finds_the_service_after_it_starts_on_another_port(session):
    """Adversarial where: the service is stopped and starts again on another
    port, and the open page, which knows only its own address, retries it for
    good while the service it asks for runs elsewhere."""
    session.open_bar()
    session.draw_note("pic-overview", WORDS)
    held = session.project.port
    session.project.restart_service(port=rb.free_port())
    assert session.project.port != held
    assert check_service_answers(session.project)
    try:
        wait_connected(session, seconds=20)
    except AssertionError:
        raise rb.DefectShown(f"20 s after the service started on port {session.project.port}, the page still "
                             f"asks port {held} and shows the notice to run the service; page: {read_page_state(session)}")
    session.start_wait()
    session.send()
    out = session.wait_output()
    assert re.search(rf"^sent {re.escape(session.review_id)} 1: ", out, re.M), out


@mark_known_fault("two tabs: the second tab of a review replaces the service's page session, so its notes are refused "
             "while the first tab saves, it is told nothing, and neither tab says the review is open in another "
             "tab (reviewserve.py:960 replace_page, :1220 notes_rev)")
def test_the_second_tab_of_one_review_says_the_review_is_open_in_another_tab(session):
    """Adversarial where: both tabs write notes into one review, the later tab's
    save is refused as older than the earlier tab's, its page says Saving for
    good, and the human is never told that two tabs hold the review."""
    first = session
    first.open_bar()
    second_tab = rb.open_tab(first.browser)
    first.extra.append(second_tab)
    second = first.use_tab(second_tab)
    second.open_bar()
    first.browser.focus()
    first.go_to_card("c-overview")
    first.draw_note("pic-overview", "From the first tab, note one.")
    save_note(first)
    first.go_to_card("c-finding")
    first.draw_note("pic-finding", "From the first tab, note two.")
    save_note(first)
    wait_for(lambda: len(read_notes(first)["notes"]) == 2, 10, "the first tab's two notes in the files")
    second_tab.focus()
    second.draw_note("pic-overview", "From the second tab.")
    save_note(second)
    time.sleep(2)
    held = [t for texts in read_note_texts(first) for t in texts]
    words = second_tab.eval("document.body.innerText") + " " + second.frame_eval("D.body.innerText")
    saving = second.frame_eval("Array.from(D.querySelectorAll('.cn-save')).map(function(x){return x.textContent;})")
    if "another tab" not in words:
        raise rb.DefectShown(f"the second tab says nothing of another tab; its own note is {'in' if 'From the second tab.' in held else 'missing from'} "
                             f"the files (held: {held}); its note says {saving}; page: {read_page_state(second)}")
    assert "Use this tab" in words, words
    assert "From the second tab." not in held, held


@mark_known_fault("two waiters: two waiting commands on one review both print one send, because a send is marked taken "
             "only after its text is printed and nothing claims it first (commands/review.py:734 _hand_send, "
             ":755-756)")
def test_two_waiting_commands_on_one_review_do_not_both_take_one_send(session):
    """Adversarial where: the first waiting command is still printing a send
    when the second looks for one, no marker names the send taken, and both
    print it, so two agents answer the same notes."""
    held = hold_after_print(session, LARGE_NOTE)
    second = session.project.start_wait(session.review_id)
    session.extra.append(second)
    printed_second = stop_reading(second, 60)
    first, err = held.communicate(timeout=60)
    session.waiter = None
    line = re.compile(rf"^sent {re.escape(session.review_id)} 1: ", re.M)
    markers = session.list_taken_markers()
    if line.search(first) and line.search(printed_second):
        raise rb.DefectShown(f"both waiting commands printed send 1 of one review; markers: {markers}; "
                             f"page: {read_page_state(session)}")
    assert len([out for out in (first, printed_second) if line.search(out)]) == 1


@mark_known_fault("lost marker: a waiting command that ends after it printed a send and before it wrote the marker leaves "
             "the send untaken, and the next waiting command prints it again with no sign it was printed once "
             "(commands/review.py:755-756)")
def test_a_send_printed_with_no_marker_written_is_not_printed_again_unmarked(session):
    """Adversarial where: the waiting command ends between the print and the
    marker, so the send is recreated in the files as one nobody has read, and
    the next waiting command hands the same text on as if it were new."""
    held = hold_after_print(session, LARGE_NOTE)
    line = re.compile(rf"^sent {re.escape(session.review_id)} 1: ", re.M)
    reached = held.stdout.read(300)
    assert line.search(reached), reached
    held.kill()
    held.communicate()
    session.waiter = None
    assert not session.list_taken_markers()
    again = session.project.start_wait(session.review_id)
    session.extra.append(again)
    printed = stop_reading(again, 60)
    if line.search(printed):
        raise rb.DefectShown(f"the send the first waiting command had already printed was printed again as new; "
                             f"markers: {session.list_taken_markers()}; page: {read_page_state(session)}")
    assert "again" in printed.lower() or printed == "", printed


@mark_known_fault("lost answer: the page treats a send whose answer was lost as not sent and writes a second send of "
             "the same notes when the human presses Send again (web.py RELAY_SCRIPT send catch, "
             "reviewlib.py:2285 write_send)")
def test_a_send_whose_answer_was_lost_is_not_sent_twice_when_sent_again(session):
    """Adversarial where: the service saved the send and the page never got the
    answer, so the page says "Not sent" for a send the files hold, and the
    second press writes a second send of the same notes."""
    session.open_bar()
    session.browser.eval("(function(){var real=window.fetch;window.fetch=function(url,init){"
                         "var body=init&&init.body?JSON.parse(init.body):null;"
                         "if(body&&body.type==='send'&&!window.__letSend){return real.call(window,url,init).then(function(){"
                         "return Promise.reject(new TypeError('Failed to fetch'));});}return real.call(window,url,init);};"
                         "return true;})()")
    session.draw_note("pic-overview", WORDS)
    session.send()
    wait_for(lambda: "not sent" in read_page_state(session)["hint"].lower(), 10, "the page's word on the lost answer")
    said = read_page_state(session)
    held = session.list_send_files()
    assert len(held) == 1, held
    session.browser.eval("(window.__letSend = true)")
    wait_for(lambda: not read_page_state(session)["send_off"], 10, "Send turned back on")
    session.send()
    time.sleep(2)
    after = session.list_send_files()
    if len(after) > 1:
        raise rb.DefectShown(f"the page said {said['hint']!r} while the files held send 1, and a second press wrote "
                             f"another send of the same notes: {after}")
    assert len(after) == 1, after
    assert "not sent" not in read_page_state(session)["hint"].lower()


@mark_known_fault("withdrawn: a review withdrawn with a send outstanding leaves the send in the files and its page shows "
             "the notice that tells the human to start a service that runs (commands/review.py:1038, "
             "reviewlib.py:1462 cancel, reviewserve.py:1285-1295 stream end)")
def test_a_withdrawn_review_tells_its_page_it_was_withdrawn(session):
    """Adversarial where: the review is withdrawn after the human sent, the
    page's stream ends with no word, and the page tells the human the service
    is down while it runs, with Send off and the bar still saying Compass is
    ready."""
    session.open_bar()
    session.draw_note("pic-overview", WORDS)
    session.send()
    wait_for(lambda: session.list_send_files(), 10, "the send file")
    session.project.compass("review", "--cancel", session.review_id)
    request = session.project.vault / "tmp" / "review" / f"{session.review_id}.request.json"
    assert not request.exists()
    assert check_service_answers(session.project)
    wait_for(lambda: read_page_state(session)["notices"], 10, "any word on the withdrawal")
    state = read_page_state(session)
    if CONNECTION_NOTICE in state["notices"]:
        raise rb.DefectShown(f"the review was withdrawn with {session.list_send_files()} outstanding and the page shows "
                             f"{state['notices']} while the service runs; page: {state}")
    words = " ".join(state["notices"]) + " " + state["bar"]
    assert re.search(r"withdrawn|cancel+ed|replaced", words, re.I), state


@mark_known_fault("replaced: a newer review of the same documents closes the older review and moves its documents, but "
             "carries no outstanding send over, so the newer review's waiting command prints nothing "
             "(commands/review.py:1034-1038, reviewlib.py:700 move_out, :801 carried_notes)")
def test_a_newer_review_carries_an_outstanding_send_to_its_waiting_command(session):
    """Adversarial where: the human sent, nobody had taken the send, and Compass
    asked for a newer review of the same documents; the notes carry over and the
    send stays behind in a closed review, so the newer review's waiting command
    never hears of it and the page shows nothing outstanding."""
    session.open_bar()
    session.draw_note("pic-overview", WORDS)
    session.send()
    wait_for(lambda: session.list_send_files(), 10, "the send file")
    old = session.review_id
    following = session.project.request_review()
    session.browser.wait("location.pathname.indexOf(%s) >= 0" % json.dumps(f"/r/{following}/"), seconds=30,
                         what="the open tab moving to the newer review")
    session.wait_layer()
    state = read_page_state(session)
    waiter = session.project.start_wait(following)
    session.extra.append(waiter)
    printed = stop_reading(waiter, 6)
    left = [n for n in session.review_files() if n.startswith(old) and ".send." in n]
    if not re.search(rf"^sent {re.escape(following)} \d+: ", printed, re.M):
        raise rb.DefectShown(f"the older review keeps {left} with no marker, the newer review's waiting command "
                             f"printed {printed!r} in 6 s, and its page shows {state}")
    assert "human: " + WORDS in printed, printed
