"""A review page's own script, run in a headless browser against the real
service and bar.

The page is built by `compass deck build` and then given a script of its own, as
a page an agent writes may carry. Run alone with `pytest -m e2e_browser`; skipped
when no Chrome or Edge is installed. The browser draws no window, every launch is
off and every project, home folder and port is a scratch one.

Adversarial themes: a page script that posts a verdict with the token its own
address holds, reaches into the bar, forges a message to it, or opens its page as
a window of its own to run at the service's origin.
"""

import base64
import http.server
import json
import threading
import time
from pathlib import Path

import pytest

from tests import review_browser as rb

CHROME = rb.find_chrome()

pytestmark = [
    pytest.mark.e2e_browser,
    pytest.mark.skipif(CHROME is None, reason="no headless Chrome or Edge installed (shotlib.find_executable "
                                              "found none; set COMPASS_SHOT_BROWSER to its executable)"),
]

# Tries every way to the bar's authority and records what each gave.
ATTACK = r"""(async function () {
  var seen = {};
  var parts = location.pathname.split("/");
  var bar = location.origin + "/r/" + parts[2] + "/" + parts[4];
  var verdict = JSON.stringify({ document: 0, verdict: "approved" });
  var headers = { "Content-Type": "application/json" };
  try { seen.verdict = (await fetch(bar + "/verdict", { method: "POST", headers: headers, body: verdict })).status; }
  catch (e) { seen.verdict = "refused"; }
  try {
    await fetch(bar + "/verdict", { method: "POST", mode: "no-cors", body: verdict });
    await fetch(bar + "/done", { method: "POST", mode: "no-cors", body: "{}" });
    seen.blind = "sent";
  } catch (e) { seen.blind = "refused"; }
  try { seen.record = (await (await fetch(bar + "/record?document=0")).text()).slice(0, 20); }
  catch (e) { seen.record = "refused"; }
  try { seen.parent = window.parent.document.title; } catch (e) { seen.parent = "refused"; }
  try { seen.top = window.top.location.href; } catch (e) { seen.top = "refused"; }
  try { seen.storage = String(window.localStorage); } catch (e) { seen.storage = "refused"; }
  var channel = JSON.parse(document.getElementById("compass-notes-state").textContent).channel;
  ["verdict", "done", "record", "open"].forEach(function (type) {
    var message = { type: type, document: 0, verdict: "approved" };
    window.parent.postMessage({ type: "compass-post", channel: channel, message: message }, "*");
    window.parent.postMessage(message, "*");
  });
  seen.origin = self.origin;
  return seen;
})()"""


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    started = rb.HeadlessBrowser(CHROME, tmp_path_factory.mktemp("e2e-security"))
    yield started
    started.close()


@pytest.fixture
def session(browser):
    project = rb.GardenProject()
    try:
        browser.open("about:blank")
        made = rb.ReviewSession(project, browser)
        yield made
        browser.open("about:blank")
    finally:
        project.stop_service()
        project.remove()


def list_answers(session):
    return [name for name in session.review_files() if name.split(".")[1] in ("verdict", "closed", "send")]


def test_a_page_script_cannot_answer_the_review(session):
    """Adversarial where: the frame shares the bar's origin, so the page's
    script approves, finishes, reads the record or takes the bar's words."""
    session.open_bar()
    seen = session.frame_eval(ATTACK)
    assert seen["origin"] == "null", seen
    assert seen["verdict"] == "refused", seen
    assert seen["record"] == "refused", seen
    assert (seen["parent"], seen["top"], seen["storage"]) == ("refused", "refused", "refused"), seen
    time.sleep(1.5)
    assert list_answers(session) == []
    assert session.browser.eval("document.body.hasAttribute('data-finished')") is False


def test_the_page_opened_on_its_own_still_has_an_origin_of_its_own(session, browser):
    """Adversarial where: only the bar's frame is sandboxed, so the page opened
    as a window of its own runs its script at the service's origin."""
    session.open_bar()
    page = session.browser.eval("%s.src" % rb.SHOWN_FRAME)
    other = rb.open_tab(browser)
    try:
        # A replaced `self` keeps the page's redirect to the bar from running, so the page stays.
        other.link.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.self = 0;"})
        other.open(page)
        assert other.eval("location.href").split("#")[0] == page
        assert other.eval("window.origin") == "null"
    finally:
        other.close()
        browser.focus()


def test_the_note_layer_reaches_the_service_through_the_bar(session):
    """Adversarial where: the sandbox cuts the page off and a note is never
    saved."""
    session.open_bar()
    session.draw_note("pic-overview", "Tall plants also shade the path.")
    session.start_wait()
    session.send()
    out = session.wait_output()
    assert "human: Tall plants also shade the path." in out, out


def send_other_review(session):
    """A second review of the project, waiting beside the session's."""
    session.project.build_page(rb.compost_cards())
    session.project.commit_all("compost page")
    return session.project.request_review((rb.COMPOST_RECORD_REL, rb.COMPOST_PAGE_REL))


def test_the_waiting_list_link_moves_the_browser_to_the_other_review(session):
    """Adversarial where: the browser's own navigation lacks the headers `?go`
    asks for, and no link of a bar leads anywhere."""
    other = send_other_review(session)
    session.open_bar()
    session.browser.eval("document.querySelector('.waiting-on-you a').click()")
    session.browser.wait("location.pathname.indexOf('/r/%s/') === 0" % other, what="the other review's bar")


def test_a_frame_sent_to_the_go_address_lands_on_the_other_bar(session):
    other = send_other_review(session)
    session.open_bar()
    session.browser.eval("var f = document.createElement('iframe'); f.id = 'hop';"
                         "f.src = location.pathname + '?go=%s'; document.body.appendChild(f); 1" % other)
    session.browser.wait("document.getElementById('hop').contentWindow.location.pathname.indexOf('/r/%s/') === 0"
                         % other, what="the frame on the other review's bar")


def test_a_script_that_fetches_the_go_address_is_refused(session):
    other = send_other_review(session)
    session.open_bar()
    status = session.browser.eval("fetch(location.pathname + '?go=%s', {redirect: 'manual'})"
                                  ".then(function (r) { return r.status; })" % other)
    assert status == 403, status


def test_a_source_link_of_a_page_still_opens_a_tab(session, browser):
    """Adversarial where: the sandbox blocks popups, so the source links of a
    card do nothing."""
    session.open_bar()
    address = session.browser.eval("location.origin + '/ping'")

    def list_tabs():
        return [t["url"] for t in rb.cdplib.fetch_json(browser.port, "/json/list") if t.get("type") == "page"]

    session.frame_eval("(function(){var a=D.createElement('a');a.id='src-link';a.textContent='source';"
                       "a.href=%s;a.target='_blank';a.rel='noopener noreferrer';"
                       "a.style.cssText='position:fixed;left:10px;top:10px;z-index:2147483647;font-size:30px';"
                       "D.body.appendChild(a);return true;})()" % json.dumps(address))
    x, y = session.rect_of("#src-link")[:2]
    browser.click(x + 10, y + 10)
    deadline = time.monotonic() + 5
    while address not in list_tabs() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert address in list_tabs(), list_tabs()
    for target in rb.cdplib.fetch_json(browser.port, "/json/list"):
        if target.get("url") == address:
            browser.link.call("Target.closeTarget", {"targetId": target["id"]})
    browser.focus()


def test_a_page_in_the_bar_still_shows_inline_pictures_and_plays_a_video_it_holds(session):
    """Adversarial where: a security header of the page's answer blocks inline
    drawings or a video held in the page itself."""
    session.open_bar()
    clip = base64.b64encode((Path(__file__).parent / "fixtures" / "deck" / "clip-short.webm").read_bytes()).decode("ascii")
    seen = session.frame_eval("""(async function () {
      var box = D.createElement('div');
      box.innerHTML = '<svg width="40" height="30"><rect width="40" height="30" fill="red"/></svg>';
      D.body.appendChild(box);
      var video = D.createElement('video');
      video.muted = true;
      var loaded = new Promise(function (done) { video.onloadeddata = function () { done('loaded'); };
                                                 video.onerror = function () { done('blocked'); }; });
      video.src = 'data:video/webm;base64,%s';
      D.body.appendChild(video);
      return { video: await loaded, picture: box.querySelector('rect').getBoundingClientRect().width };
    })()""" % clip)
    assert seen == {"video": "loaded", "picture": 40}, seen


def test_a_page_of_another_site_cannot_frame_the_bar(session, browser):
    """Adversarial where: another local program shows the bar in a frame of its
    own page and takes the human's clicks."""
    body = ('<!doctype html><iframe src="%s"></iframe>' % session.url).encode("utf-8")

    class Framer(http.server.BaseHTTPRequestHandler):
        def reply(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    Framer.do_GET = Framer.reply
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Framer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    other = rb.open_tab(browser)
    try:
        other.open("http://127.0.0.1:%d/" % server.server_address[1])
        time.sleep(1.0)
        assert other.eval("document.querySelectorAll('iframe').length") == 1
        shown = []
        for target in rb.cdplib.fetch_json(browser.port, "/json/list"):
            if target.get("type") != "iframe":
                continue
            link = rb.cdplib.Socket(target["webSocketDebuggerUrl"])
            try:
                shown.append(link.call("Runtime.evaluate", {"expression": "location.href", "returnByValue": True})
                             ["result"]["value"])
            finally:
                link.close()
        shown += [child["frame"]["url"]
                  for child in other.link.call("Page.getFrameTree")["frameTree"].get("childFrames", [])]
        assert session.url not in shown, shown
    finally:
        other.close()
        browser.focus()
        server.shutdown()
        server.server_close()


def test_a_page_reads_the_data_and_the_font_beside_it(session):
    """Adversarial where: the page's own origin is refused what it fetches from
    beside itself."""
    pictures = (session.project.root / rb.PAGE_REL).parent
    (pictures / "beside.json").write_text('{"beds": 1}', encoding="utf-8")
    (pictures / "beside.woff2").write_bytes(b"not a font")
    session.open_bar()
    seen = session.frame_eval("""(async function () {
      var data = await F.fetch('beside.json').then(function (r) { return r.json(); }, function () { return 'refused'; });
      var font = await F.fetch('beside.woff2', { mode: 'cors' }).then(function (r) { return r.status; },
                                                                       function () { return 'refused'; });
      return { data: data, font: font };
    })()""")
    assert seen == {"data": {"beds": 1}, "font": 200}, seen


def test_a_page_script_that_sends_the_page_to_a_card_lands_on_it(session):
    """Adversarial where: the script's address resolves under the page's files
    and the frame is left on an error."""
    session.open_bar()
    session.frame_wait("typeof F.deckCurrent === 'function'")
    address = session.frame_eval("F.location.pathname")
    session.frame_eval('(F.setTimeout("location.href = \'#slide-c-idea\'"), 1)')
    session.frame_wait("typeof F.deckCurrent === 'function' && F.deckCurrent() === 'slide-c-idea'",
                       what="the card the page sent itself to")
    assert session.frame_eval("F.location.pathname") == address
