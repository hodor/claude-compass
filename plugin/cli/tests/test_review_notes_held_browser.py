"""What a headless browser shows of a review page whose saves are refused or whose file changes.

The page of a review is a sandboxed frame inside the review bar, so whether the frame loads
itself again, whether its bar hears it afterwards, and what is left of the words on it when the
bar puts a new copy in its place, show only in a browser. The notes file is unreadable while it
holds half a JSON text. Run these with `pytest -m e2e_browser`; they are skipped when no Chrome
or Edge is installed.
"""
import contextlib
import json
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


# In the bar: what becomes of each post (`net`), and the `load` of a new copy, which waits in
# `ready` while `hold` is set. A page that posts `go-now` lets the waiting copy load.
STEERED = """(function(){
  var real = window.fetch, at = window.steer = { net: 'stored', hold: true, ready: [], silent: [], left: [] };
  window.fetch = function (url, init) {
    if (!init || init.method !== 'POST' || String(url).slice(-8) !== '/message' || at.net === 'stored') return real.apply(window, arguments);
    if (at.net === 'refused') return Promise.resolve(new Response('{"error":"refused"}', { status: 503 }));
    return new Promise(function (_, reject) { at.silent.push(reject); });
  };
  at.answer = function () { at.net = 'stored'; at.silent.splice(0).forEach(function (f) { f(new TypeError('Failed to fetch')); }); };
  document.addEventListener('load', function (e) {
    if (e.target.tagName !== 'IFRAME' || !at.hold) return;
    e.stopImmediatePropagation();
    at.ready.push(e.target);
  }, true);
  at.go = function () { at.hold = false; at.ready.splice(0).forEach(function (f) { f.dispatchEvent(new Event('load')); }); };
  window.addEventListener('message', function (e) { if (e.data && e.data.type === 'go-now') at.go(); });
  var leave = window.compassLeave;
  window.compassLeave = function (frame, written, go, stay) {
    leave(frame, written, function (field) { at.left.push('goes'); go(field); }, function () { at.left.push('stays'); stay(); });
  };
  return true;
})()"""
# In the page: writes `text` as a message, as half typed words or as an answer.
WRITE = """(function(kind, text, before, after){
  if (before) F.parent.postMessage({ type: before }, '*');
  var thread = D.querySelector('.cn-thread[data-note-id=n1]') || D.querySelector('.cn-thread');
  var field = kind === 'answer' ? D.querySelector('[data-answer-id=c-question] textarea') : thread.querySelector('.cn-field');
  field.value = text;
  field.dispatchEvent(new F.Event('input', { bubbles: true }));
  if (kind === 'message') Array.from(thread.querySelectorAll('button')).filter(function (b) {
    return b.textContent.trim() === 'Add message'; })[0].click();
  if (after) F.parent.postMessage({ type: after }, '*');
  return true;
})(%s)"""
WORDS = {"message": SHOWN, "draft": "Array.from(D.querySelectorAll('.cn-field')).map(function(x){return x.value;}).join('|')",
         "answer": "D.querySelector('[data-answer-id=c-question] textarea').value"}


def write(session, *args):  # noqa: F811
    session.frame_eval(WRITE % ", ".join(json.dumps(a) for a in args))


def count_stored(session, kind, text):  # noqa: F811
    body = read_notes(session)
    if kind == "message":
        return sum(texts.count(text) for texts in read_note_texts(session))
    return json.dumps(body.get("drafts" if kind == "draft" else "answers") or {}).count(json.dumps(text))


@pytest.mark.parametrize("net", ["stored", "refused", "silent"])
def test_words_written_while_a_new_copy_loads_stay_on_the_page_and_are_stored_once(session, net):  # noqa: F811
    """Adversarial where: the new copy was made before the words, takes the page's place, and the
    words are gone, or are in the file and on no page. They are written when the copy is asked
    for, when it has loaded, or on their way to the bar when it decides."""
    make_first_note(session)
    bar = session.browser
    bar.eval(STEERED)
    for kind in ("message", "draft", "answer"):
        for moment in ("asked", "loaded", "under way"):
            text = f"{kind} {moment} {net}"
            bar.eval("(steer.hold=true,steer.left=[],steer.net=%s,document.querySelector('.stage iframe').was=true)" % json.dumps(net))
            if moment == "asked":
                write(session, kind, text, "compass-reload", "")
                bar.wait("steer.ready.length", what="the new copy")
                bar.eval("steer.go()||true")
            else:
                session.frame_eval("(F.parent.postMessage({type:'compass-reload'},'*'),true)")
                bar.wait("steer.ready.length", what="the new copy")
                write(session, kind, text, *(("go-now", "") if moment == "under way" else ("", "go-now")))
            bar.wait("steer.left.length", what="the bar to decide")
            assert bar.eval("steer.left[0]") == "stays", text
            for _ in range(4):
                assert text in session.frame_eval(WORDS[kind]), f"{text!r} is not on the page"
                time.sleep(0.15)
            if net != "stored":
                assert count_stored(session, kind, text) == 0 and bar.eval("steer.left.length") == 1, text
            bar.eval("steer.answer()||true")
            wait_for(lambda: count_stored(session, kind, text) == 1, 15, f"{text!r} in the file")
            bar.wait("(function(){var f=document.querySelectorAll('.stage iframe');return f.length===1&&!f[0].was;})()",
                     what="the new copy in place")
            session.wait_layer()
            assert text in session.frame_eval(WORDS[kind]), f"{text!r} is not on the new copy"
            assert session.frame_eval(ALERTS) == "", text
            assert count_stored(session, kind, text) == 1, text


def test_a_copy_that_does_not_load_takes_no_words_with_it(session):  # noqa: F811
    """Adversarial where: the wait for the copy ends and the page is loaded again over a refused
    message, or, with nothing written on it, is left without the new version."""
    make_first_note(session)
    bar = session.browser
    bar.eval(STEERED)
    bar.eval("(steer.net='refused',true)")
    session.frame_eval("(F.parent.postMessage({type:'compass-reload'},'*'),true)")
    write(session, "message", "said in the wait", "", "")
    bar.wait("steer.left.length", seconds=25, what="the end of the wait")
    assert "said in the wait" in session.frame_eval(SHOWN) and bar.eval("steer.left[0]") == "stays"
    bar.eval("(steer.left=[],steer.answer(),true)")
    wait_for(lambda: count_stored(session, "message", "said in the wait") == 1, 35, "the message in the file")
    # The next copy, with nothing written since, does not load either.
    bar.wait("steer.left.length", seconds=25, what="the end of the second wait")
    assert bar.eval("steer.left[0]") == "goes"
    session.wait_layer()
    assert "said in the wait" in session.frame_eval(SHOWN)
    assert bar.eval("document.querySelectorAll('.stage iframe').length") == 1


def test_letters_typed_while_the_file_of_the_page_changes_all_reach_the_note(session):  # noqa: F811
    """Adversarial where: the new copy takes the page's place between two letters, once the text
    so far is saved, and the cursor is gone: the rest of the sentence is typed nowhere."""
    make_first_note(session)
    session.go_to_card("c-finding")
    session.draw_note("pic-finding", "")
    page = session.project.vault / "specs" / "SPEC-001-garden.html"
    bar, text = session.browser, "waterthemeverymorningbeforethesunreachesthebeds"
    for at, letter in enumerate(text):
        if at == 6:
            page.write_bytes(page.read_bytes() + b"<!-- another version -->")
        code = {"key": letter, "code": f"Key{letter.upper()}", "windowsVirtualKeyCode": ord(letter.upper())}
        bar.link.call("Input.dispatchKeyEvent", {"type": "keyDown", "text": letter, **code})
        bar.link.call("Input.dispatchKeyEvent", {"type": "keyUp", **code})
        time.sleep(0.15)
    time.sleep(1)
    session.wait_layer()
    assert session.frame_eval(WORDS["draft"]).strip("|") == text
