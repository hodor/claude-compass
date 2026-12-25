"""The event stream of a page and the reload after a failed save, in a real
headless browser.

A small server stands for the review service: it serves a bar that holds one
page in its sandboxed frame, with the scripts the service puts in both, and
answers the page's stream and posts with the status a test sets. The browser's
own `EventSource` decides what is a refused stream and what is a dropped one.
Skipped, with the reason, where no Chrome or Edge is installed.

Adversarial themes: a stream that stays closed after a refusal the service got
over; one asked for again for ever at an address that is over; two open streams
for one page; a page kept from its new copy by words that another copy lost.
"""

import http.server
import json
import os
import socket
import socketserver
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests import review_browser as rb  # noqa: E402
from tests.test_review_serve_projects import wait_until  # noqa: E402

CHROME = rb.find_chrome()

pytestmark = [
    pytest.mark.e2e_browser,
    pytest.mark.skipif(CHROME is None, reason="no headless Chrome or Edge installed"),
]

CHANNEL = "d" * 64
STATE = json.dumps({"channel": CHANNEL, "finished": False})
PAGE = ('<!doctype html><body><script type="application/json" id="compass-notes-state">' + STATE + "</script><script>"
        "window.CompassNotes={boot:function(host){window.host=host;host.listen(function(){});}};</script><script>"
        + reviewserve.HOST_SCRIPT + "</script></body>")
BAR = ('<!doctype html><body><div role="tabpanel"><div class="stage"><iframe sandbox="allow-scripts" src="/r/abc/1/t" '
       'data-channel="' + CHANNEL + '"></iframe></div></div><script>' + web.RELAY_SCRIPT + "</script></body>")


class Service(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """Answers `/events` with `events` and a post with `posts`, the statuses that
    a test sets; `questions` is the status for the bar's own question about its
    stream, None for that of `events`. `asked` holds the time of each stream the
    page asked for, `opened` the most that were open at once, `streams` those open
    now, and `questioned` the questions that were answered with a stream."""

    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, port=0):
        self.events, self.questions, self.posts = 200, None, 200
        self.questioned = []
        self.asked, self.streams, self.opened, self.pages = [], [], 0, 0
        self.lock = threading.Lock()
        self.sockets = []
        super().__init__(("127.0.0.1", port), Handler)
        self.thread = threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    def handle_error(self, request, client_address):
        """A browser that closes a connection is no fault."""

    def tell(self, message):
        for stream in list(self.streams):
            stream.write(b"data: " + json.dumps(message).encode() + b"\n\n")

    def drop(self):
        with self.lock:
            streams, self.streams = self.streams, []
        for stream in streams:
            stream.gone.set()

    def get_request(self):
        request, address = super().get_request()
        self.sockets.append(request)
        return request, address

    def end(self):
        """Stops, with every connection closed, as a process that ends does."""
        self.shutdown()
        self.server_close()
        self.drop()
        for held in self.sockets:
            try:
                held.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # closed before


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        """Nothing is written of a request."""

    def write(self, data):
        try:
            self.wfile.write(data)
        except OSError:
            self.gone.set()

    def answer(self, status, body, kind):
        self.send_response(status)
        for name, value in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store")):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802  (named by the base class)
        service = self.server
        path = self.path.split("?")[0]
        if path == "/":
            return self.answer(200, BAR.encode(), "text/html; charset=utf-8")
        if path == "/r/abc/1/t":
            service.pages += 1
            return self.answer(200, PAGE.encode(), "text/html; charset=utf-8")
        if not path.endswith("/events"):
            return self.answer(200, b"{}", "application/json")
        is_stream = self.headers.get("Accept") == "text/event-stream"
        if is_stream:
            service.asked.append(time.monotonic())
        status = service.events if is_stream or service.questions is None else service.questions
        if status != 200:
            return self.answer(status, b"{}", "application/json")
        self.gone = threading.Event()
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.write(b"retry: 200\n\n")
        with service.lock:
            (service.streams if is_stream else service.questioned).append(self)
        while not self.gone.wait(0.05):
            self.write(b": alive\n\n")
            if is_stream:
                with service.lock:
                    service.opened = max(service.opened, sum(not held.gone.is_set() for held in service.streams))
        with service.lock:
            if self in service.streams:
                service.streams.remove(self)

    def do_POST(self):  # noqa: N802  (named by the base class)
        self.rfile.read(int(self.headers["Content-Length"]))
        self.answer(self.server.posts, b'{"type": "saved"}', "application/json")


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    started = rb.HeadlessBrowser(CHROME, tmp_path_factory.mktemp("relay"))
    yield started
    started.close()


@pytest.fixture
def services(browser):
    started = []

    def start(port=0):
        started.append(Service(port))
        return started[-1]

    yield start
    browser.open("about:blank")
    for service in started:
        service.end()


def open_bar(browser, service):
    browser.open(f"http://127.0.0.1:{service.server_port}/")
    browser.wait("!!F.host", frame=True, what="the page in the bar")


@pytest.mark.parametrize("status", [500, 503])
def test_a_stream_refused_for_a_while_opens_again_and_is_the_only_one(browser, services, status):
    """Adversarial where: the browser ends a refused stream for good and nothing
    opens it again, sooner than it should, or twice."""
    service = services()
    service.events = status
    open_bar(browser, service)
    assert wait_until(lambda: len(service.asked) >= 3, 15), service.asked
    service.events = 200
    assert wait_until(lambda: service.streams, 15), "the stream did not come back"
    time.sleep(1.5)
    assert (len(service.streams), service.opened) == (1, 1)
    waits = [after - before for before, after in zip(service.asked, service.asked[1:])]
    assert 0.8 < waits[0] < 2 and 1.6 < waits[1] < 4, waits


def test_the_question_why_a_stream_was_refused_holds_no_stream_open(browser, services):
    """Adversarial where: the service is well again when the bar asks why it
    refused, and the stream it answers with stays open, so the page counts twice
    and takes one of the few connections a browser has for an address."""
    service = services()
    service.events, service.questions = 503, 200
    open_bar(browser, service)
    assert wait_until(lambda: len(service.questioned) >= 2, 15), "the bar asked nothing"
    service.events = 200
    assert wait_until(lambda: service.streams, 15), "the stream did not come back"
    assert wait_until(lambda: all(held.gone.is_set() for held in service.questioned), 3), "a question stays open"


@pytest.mark.parametrize("status", [403, 404, 410])
def test_a_stream_of_an_address_that_is_over_is_asked_for_once(browser, services, status):
    """Adversarial where: a tab left open on a review that is over asks for its
    stream again and again."""
    service = services()
    service.events = status
    open_bar(browser, service)
    assert wait_until(lambda: service.asked, 10)
    time.sleep(4)
    assert len(service.asked) == 1, service.asked


@pytest.mark.parametrize("how", ["dropped", "away", "away for long"])
def test_a_stream_that_was_cut_opens_again_and_is_the_only_one(browser, services, how):
    """Adversarial where: a dropped connection, or a service that does not listen
    for a moment, is taken for an address that is over; or the browser and the bar
    both open the stream again."""
    service = services()
    open_bar(browser, service)
    assert wait_until(lambda: service.streams, 10)
    if how == "dropped":
        service.drop()
    else:
        port = service.server_port
        service.end()
        time.sleep(0.5 if how == "away" else 8)
        service = services(port)
    assert wait_until(lambda: service.streams, 40), "the stream did not come back"
    time.sleep(2.5)
    assert (len(service.streams), service.opened) == (1, 1)


@pytest.mark.parametrize("who", ["the page that wrote them", "the page loaded after it"])
def test_notes_that_were_not_saved_hold_back_only_the_page_that_wrote_them(browser, services, who):
    """Adversarial where: a changed page loads anew over notes that were refused,
    or the page loaded after it is kept from its new copy by words it never had."""
    service = services()
    open_bar(browser, service)
    assert wait_until(lambda: service.streams, 10)
    service.posts = 503
    browser.eval("F.host.post({type: 'notes', rev: 1, notes: []})", frame=True)
    time.sleep(0.5)
    if who == "the page loaded after it":
        browser.eval("F.location.reload()", frame=True)
        assert wait_until(lambda: service.pages == 2, 10)
        assert wait_until(lambda: len(service.asked) == 2 and service.streams, 10)
    pages = service.pages
    service.tell({"type": "page-changed"})
    if who == "the page loaded after it":
        assert wait_until(lambda: service.pages > pages, 10), "the page stays old"
        return
    time.sleep(2)
    assert service.pages == pages, "the notes went with the page"
    service.posts = 200
    assert wait_until(lambda: service.pages > pages, 15), "the page stays old though its notes are saved"
