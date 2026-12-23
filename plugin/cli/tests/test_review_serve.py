"""Tests for the Compass note service (`plugin/cli/reviewserve.py`, started by
`compass review --serve`): it serves a review's page with the note layer, saves
the layer's messages into the review files through `reviewlib`, and sends
Compass's replies, status, tour and move proposals to the open page.

The interface these tests hold the builder to.

    reviewserve.DEFAULT_PORT == 8770        the first port a start tries
    reviewserve.IDLE_SECONDS == 3600        how long a service with no open review
                                            and no connected page stays up
    reviewserve.token_for(secret, review_id) -> str
        The lowercase hex digest (64 characters) of HMAC-SHA256 keyed with the
        secret's UTF-8 bytes over the review id's UTF-8 bytes. One token per
        review, the same for every document of it.
    reviewserve.Service(compass_vault, port=DEFAULT_PORT, idle_seconds=IDLE_SECONDS)
        `compass_vault` is the project's `.compass` folder. `port` is the FIRST
        port tried: the service takes the first port from it upward that no other
        program holds (it is never shared: on Windows the socket sets
        SO_EXCLUSIVEADDRUSE and leaves address reuse off, so a port held by a
        socket that allows reuse is still refused). Methods and properties:
          start()     binds, writes `serve.json`, serves on a background daemon
                      thread, and returns; `serve_forever()` is the blocking form
                      the command line uses.
          stop()      ends the service; calling it twice is fine.
          port, address ("http://127.0.0.1:<port>"), secret (a str of at least
          32 characters, different for every project).
        With `idle_seconds=N` it stops itself once, for N seconds, no review of
        its vault was open (a review is open while its request file exists and
        `<id>.closed` does not) and no page was connected; it checks at least
        once a second.

    `<compass_vault>/tmp/review/serve.json` is `{"port": int, "pid": int,
    "secret": str}`. The secret stays in the file across restarts.

    Routes, `i` being the 0-based position of a listed `.html` document and
    `<token>` being `token_for(secret, <id>)`. The page of `i` is the path
    `reviewlib.locate` gives for it; a listed document that is not a `.html`
    page has no route.
      GET  /r/<id>/<i>/<token>          200 text/html: the page with, before its
           last closing body tag and in this order, the state block
           `<script type="application/json" id="compass-notes-state">` holding
           `{"saved": {"notes", "draft", "draft_note", "status", "tour"},
           "sends": <highest send number>, "seen_round": <tour_seen>}` as
           `main.js` writes it, the layer's source, and a host script that calls
           `CompassNotes.boot(...)` once, posts to `<page address>/message`,
           listens on `<page address>/events` and shows "not saved: run compass
           review --serve" when it cannot reach the service. Each GET starts a
           new page session: the highest `rev` seen is forgotten. The first GET
           of a review writes `<id>.seen`.
      POST /r/<id>/<i>/<token>/message  the body is one JSON object the layer
           posts: `{"type": "notes", "rev", "notes"}`, `{"type": "draft",
           "note", "text", "rev"}`, `{"type": "send", "n", "at", "notes"}`,
           `{"type": "tour", "seen": true, "round"}` or `{"type":
           "move-accepted", "note", "card_id"}`. A message that is accepted is
           answered 200 with `{"type": "saved", "rev": <its rev or null>}` after
           the file is written and read back. A `notes` or `draft` message whose
           `rev` is LESS than the highest `rev` of its kind saved in this page
           session is not applied; an equal `rev` is applied. A body that is not
           a JSON object of a known type, a send naming a note the saved file
           does not hold, a body over the size limit and a bad Content-Length are
           answered with a 4xx and write nothing.
      GET  /r/<id>/<i>/<token>/events   200 text/event-stream: headers are sent
           at once; each frame is `data: <one JSON object>` and a blank line. The
           service reads the review's notes files every 250 ms and sends the
           layer's host messages as the files change: `{"type": "replies",
           "notes"}`, `{"type": "status", "status"}`, `{"type": "tour",
           "steps"}` and `{"type": "move-proposal", "note", "card_id"}`.
      POST /stop                        a call that proves it holds the secret
           (`build_call`) ends the service; any other is answered 403 and the
           service goes on. The secret is in no body.
    A request whose Host is not `127.0.0.1:<port>` (or `localhost:<port>`), or
    that has no Host, is answered 403. A POST whose Origin is missing or is not
    `http://127.0.0.1:<port>` (or `http://localhost:<port>`) is answered 403. A
    missing or wrong token is answered 403. A review that is closed or withdrawn,
    an id the service does not hold and an index outside the review are answered
    404 or 410 (400 for an index that is not a number). No answer carries
    `Access-Control-Allow-Origin`; every answer carries `Cache-Control: no-store`
    and `Referrer-Policy: no-referrer`.

    Command line (`commands/review.py`):
      compass review --serve [--port N]            run the service in this terminal
      compass review --serve --detach [--port N]   start it in the background
      compass review --serve --stop                end the running one
    `--port N` is the first port tried (default 8770). A start prints the
    service's address `http://127.0.0.1:<port>` and, for each open review, the
    full address of each of its `.html` pages (`.../r/<id>/<i>/<token>`), in any
    line layout. A start that finds a running service starts nothing and prints
    the same. `--detach` returns once the service answers, with the child's
    input and output closed. `--stop` proves the secret to `/stop`; it never
    ends a process by the pid in `serve.json` alone.

Adversarial themes: a page that any program on the machine can read or write
through a port on 127.0.0.1 (a token that does not bind to the review, a Host or
Origin check that matches by prefix, a POST with no Origin, a CORS header), a
port taken from another program on Windows by a socket that allows reuse, two
starts that each make a service, a detached child that keeps its parent's pipes,
a stop that kills whatever pid the file names, an id or index that walks out of
the review folder, a body with no size limit or a Content-Length the server
waits on, a layer message that is half malformed, a stale revision that
replaces a newer one, a reload whose revisions start again at 1, notes text that
closes the state block's script element, a closing body tag inside a comment or
a script, a closed review that still takes writes, a page file rewritten by the
service, and a reply that reaches the open page late.

The fixture is a committed temp project holding a record and its page, reviewed
through the real `compass review` request shape with the page listed second.
"""

import hashlib
import hmac
import http.client
import importlib
import json
import os
import queue
import random
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import runtmp  # noqa: E402
from tests.test_review_notes import (  # noqa: E402
    COMPASS,
    NotesProject,
    make_message,
    make_note,
)

DECK_PAGE = Path(__file__).resolve().parent / "fixtures" / "deck" / "page.html"
LAYER = Path(__file__).resolve().parents[2] / "obsidian" / "compass-review" / "notes.js"
PAGE_INDEX = 1
PAGE_REL = "specs/SPEC-001-x.html"
REPLY_SECONDS = 1.0
SEND_SECONDS = 2.0
DETACH_SECONDS = 2.0
HOSTILE_TEXT = "</script><script>alert(1)</script><!-- open comment"
STATE_BLOCK = re.compile(r'<script[^>]*id="compass-notes-state"[^>]*>(.*?)</script>', re.DOTALL)
BAR_LINE = re.compile(r'^(\S+) "([^"\n]*)": http://127\.0\.0\.1:(\d+)/r/([^/\s]+)/([0-9a-f]{64})$', re.MULTILINE)
PAGE_ADDRESS = re.compile(r"http://127\.0\.0\.1:\d+/r/[^/\s]+/\d+/[0-9a-f]{64}")
SERVICE_ADDRESS = re.compile(r"http://127\.0\.0\.1:(\d+)")


def token_for(secret, review_id):
    """The token the contract defines, computed without the module under test."""
    return hmac.new(secret.encode("utf-8"), review_id.encode("utf-8"), hashlib.sha256).hexdigest()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def exclusive(sock):
    if sys.platform == "win32":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)


def free_start_port(count):
    """A port whose next `count` - 1 neighbours are free as well."""
    for _ in range(300):
        first = random.randint(20000, 50000)
        socks = []
        try:
            for step in range(count):
                sock = socket.socket()
                exclusive(sock)
                sock.bind(("127.0.0.1", first + step))
                socks.append(sock)
        except OSError:
            continue
        finally:
            for sock in socks:
                sock.close()
        return first
    raise RuntimeError("no free run of ports")


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def wait_port_closed(port, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not port_open(port):
            return True
        time.sleep(0.1)
    return not port_open(port)


def stop_service(service):
    """Stop `service` and wait for its code watch to end. The watcher reads the
    watched files until then, and Windows removes no folder that holds an open
    file."""
    import reviewserve

    service.stop()
    if service.code_watch is not None:
        service.code_watch.join(reviewserve.CODE_WATCH_JOIN_SECONDS)
        if service.code_watch.is_alive():
            raise AssertionError("the code watch outlived its service")


def pid_alive(pid):
    if sys.platform == "win32":
        import ctypes

        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        code = ctypes.c_ulong()
        got = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return bool(got) and code.value == 259
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kill_pid(pid):
    if pid == os.getpid() or not pid_alive(pid):
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        os.kill(pid, 9)


def hold(port, reuse):
    """A listening socket another program could own: `reuse` sets SO_REUSEADDR as
    Python's own HTTP servers do."""
    sock = socket.socket()
    if reuse:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    sock.listen(5)
    return sock


# The headers a browser sends when it navigates a window to an address.
NAVIGATION = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}


def ask_challenge(port):
    """A one-time challenge of the service on `port`."""
    return json.loads(http_request(port, "GET", "/ping?nonce=" + secrets.token_hex(16))[2])["challenge"]


def build_call(port, secret, name, body, challenge):
    """`(body bytes, headers)` of a proved `POST /<name>`, as the contract defines
    them, computed without the module under test."""
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    message = name.encode("ascii") + b"\0" + f"{port}\0{challenge}\0".encode("ascii") + data
    proof = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return data, {"X-Compass-Challenge": challenge, "X-Compass-Proof": proof}


def post_call(port, secret, name, body, **options):
    """A proved `POST /<name>` over a challenge of its own."""
    data, headers = build_call(port, secret, name, body, ask_challenge(port))
    return http_request(port, "POST", f"/{name}", body=data, headers=headers, **options)


def http_request(port, method, path, body=None, headers=None, host="auto", origin="auto"):
    """One request; `host` / `origin` None leave the header out, "auto" gives the
    service's own (an Origin only on a POST). Returns (status, headers, bytes)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        if host == "auto":
            host = f"127.0.0.1:{port}"
        if host is not None:
            conn.putheader("Host", host)
        if origin == "auto":
            origin = f"http://127.0.0.1:{port}" if method == "POST" else None
        if origin is not None:
            conn.putheader("Origin", origin)
        data = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode("utf-8"))
        for key, value in (headers or {}).items():
            conn.putheader(key, value)
        if method == "POST":
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(len(data)))
        conn.endheaders()
        try:
            conn.send(data)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            # A service that refuses a body by its Content-Length answers and
            # closes before reading it; its answer is already on the socket.
            pass
        response = conn.getresponse()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
    finally:
        conn.close()


def raw_status(port, payload, seconds=5, send_more=None):
    """Send raw bytes and return the status code of the answer, or None when the
    connection ended with no answer; raises TimeoutError when the server neither
    answers nor closes within `seconds`."""
    with socket.create_connection(("127.0.0.1", port), timeout=seconds) as sock:
        sock.sendall(payload)
        if send_more is not None:
            try:
                send_more(sock)
            except OSError:
                pass
        buffer = b""
        try:
            while b"\r\n" not in buffer:
                chunk = sock.recv(4096)
                if not chunk:
                    return None
                buffer += chunk
        except ConnectionError:
            return None
        except socket.timeout:
            raise TimeoutError("the server held the connection with no answer")
    return int(buffer.split(b"\r\n", 1)[0].split()[1])


class EventStream:
    """An open `/events` connection; frames are read on a thread."""

    def __init__(self, port, path):
        self.connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        self.connection.putrequest("GET", path, skip_accept_encoding=True)
        self.connection.putheader("Accept", "text/event-stream")
        self.connection.endheaders()
        self.response = self.connection.getresponse()
        self.status = self.response.status
        self.headers = {k.lower(): v for k, v in self.response.getheaders()}
        self.frames = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        data = []
        try:
            while True:
                line = self.response.readline()
                if not line:
                    break
                text = line.decode("utf-8").rstrip("\r\n")
                if text == "":
                    if data:
                        self.frames.put((time.monotonic(), "\n".join(data)))
                        data = []
                elif text.startswith("data:"):
                    data.append(text[5:].lstrip(" "))
        except Exception:  # noqa: BLE001 - the connection ending is the end of the stream
            pass
        finally:
            self.frames.put(None)

    def wait_for(self, predicate, seconds):
        """`(arrival time, message)` of the first message `predicate` accepts, or
        None when none arrives in `seconds`."""
        deadline = time.monotonic() + seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                item = self.frames.get(timeout=remaining)
            except queue.Empty:
                return None
            if item is None:
                return None
            when, text = item
            try:
                message = json.loads(text)
            except ValueError:
                continue
            if isinstance(message, dict) and predicate(message):
                return when, message

    def close(self):
        self.connection.close()


class ServeProject(NotesProject):
    """A committed project with a record and its page, reviewed through
    `compass review`: the record is document 0 and the page document 1."""

    def setUp(self):
        super().setUp()
        self.page = self.vault / "specs" / "SPEC-001-x.html"
        self.page.write_bytes(DECK_PAGE.read_bytes())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "page")
        self.rid = self.send(str(self.doc), str(self.page))["id"]
        self.assertEqual(self.git("status", "--porcelain").stdout, "")
        self.serve_json = reviewlib.review_dir(self.vault) / "serve.json"
        self.addCleanup(self.stop_command_line_service)

    # -- the service ------------------------------------------------------

    def module(self):
        return importlib.import_module("reviewserve")

    shared_review_service = None

    @pytest.fixture(autouse=True)
    def _use_shared_review_service(self, shared_review_service):
        self.shared_review_service = shared_review_service

    def serve(self, vault=None, own=False, **options):
        """A service in this process: the run's shared one answering for this
        project, or, for a test of the service itself (`own`, another vault or
        service options), a new one on a port nothing holds."""
        if self.shared_review_service is not None and not own and vault is None and not options:
            service = self.shared_review_service.attach(self.vault)
            self.addCleanup(self.shared_review_service.release)
            return service
        service = self.module().Service(vault or self.vault, port=free_start_port(1), **options)
        service.start()
        self.addCleanup(service.stop)
        return service

    def secret(self):
        return json.loads(self.serve_json.read_text(encoding="utf-8"))["secret"]

    def token(self, rid=None):
        return token_for(self.secret(), rid or self.rid)

    def path(self, index=PAGE_INDEX, rid=None, token=None, tail=""):
        rid = rid or self.rid
        return f"/r/{rid}/{index}/{self.token(rid) if token is None else token}{tail}"

    def get_page(self, service, **kw):
        status, headers, body = http_request(service.port, "GET", self.path(**kw))
        return status, headers, body.decode("utf-8", "replace")

    def post(self, service, message, **kw):
        status, headers, body = http_request(service.port, "POST", self.path(tail="/message", **kw), body=message)
        try:
            answer = json.loads(body)
        except ValueError:
            answer = None
        return status, headers, answer

    def page_state(self, text):
        found = STATE_BLOCK.search(text)
        self.assertIsNotNone(found, "the served page holds no state block")
        return json.loads(found.group(1))

    def notes_body(self, index=PAGE_INDEX):
        return self.read_notes(self.rid, index)

    def review_snapshot(self):
        """Every file of the review folder but the service's own, with its bytes."""
        directory = reviewlib.review_dir(self.vault)
        return {p.name: p.read_bytes() for p in sorted(directory.iterdir())
                if p.is_file() and not p.name.startswith("serve.")}

    def set_title(self, rid, title):
        path = self.request_path(rid)
        request = json.loads(path.read_text(encoding="utf-8"))
        request["title"] = title
        path.write_text(json.dumps(request), encoding="utf-8")

    def seen(self, rid=None):
        return reviewlib.seen_path(self.request_path(rid or self.rid))

    # -- the command line -------------------------------------------------

    def command(self, *args, timeout=60):
        return subprocess.run([sys.executable, str(COMPASS), "review", *args], cwd=self.tmp, capture_output=True,
                              text=True, encoding="utf-8", timeout=timeout)

    def detach(self, port, expect_zero=True):
        result = self.command("--serve", "--detach", "--port", str(port))
        if expect_zero:
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        return result

    def stop_command_line_service(self):
        """End any service a test started as a process, whatever state it is in."""
        if not self.serve_json.exists():
            return
        try:
            pid = json.loads(self.serve_json.read_text(encoding="utf-8")).get("pid")
        except (OSError, ValueError):
            return
        if isinstance(pid, int) and pid != os.getpid() and pid_alive(pid):
            try:
                self.command("--serve", "--stop", timeout=20)
            except subprocess.TimeoutExpired:
                pass
            time.sleep(0.3)
            kill_pid(pid)


class ServedPage(ServeProject):
    def test_the_served_page_holds_the_layer_once_the_state_and_one_boot_call(self):
        """Adversarial where: the layer is injected twice or not at all, the
        injection lands inside a comment or script that names a closing body tag,
        a page with no closing body tag or an upper-case one gets nothing, the
        state block is missing or placed after the call that reads it, the host
        script has no message or events address, or the page carries a local
        absolute path."""
        original = self.page.read_bytes()
        layer = LAYER.read_text(encoding="utf-8")
        head = layer[:400]
        tricky = ("<!doctype html><html><head><meta charset=\"utf-8\"><title>t</title></head><body>"
                  "<!-- </body> --><script>var tail = '</body>';</script><section data-slide-id=\"s1\">"
                  "<article data-card-id=\"c1\"><h2>One</h2></article></section></body></html>")
        pages = {
            "deck page": original.decode("utf-8"),
            "closing tag named in a comment and a script": tricky,
            "no closing body tag": "<!doctype html><html><body><section data-slide-id=\"s1\"></section>",
            "upper-case closing tag with a space": tricky.replace("</body></html>", "</BODY ></html>"),
        }
        service = self.serve()
        for name, text in pages.items():
            with self.subTest(name):
                self.page.write_bytes(text.encode("utf-8"))
                status, headers, served = self.get_page(service)
                self.assertEqual(status, 200)
                self.assertTrue(headers["content-type"].startswith("text/html"), headers["content-type"])
                self.assertEqual(served.count(head), 1)
                self.assertEqual(served.count("function boot(host)"), 1)
                self.assertEqual(served.count("CompassNotes.boot("), 1)
                self.assertEqual(len(STATE_BLOCK.findall(served)), 1)
                state_at = STATE_BLOCK.search(served).start()
                layer_at = served.index(head)
                boot_at = served.index("CompassNotes.boot(")
                self.assertLess(state_at, boot_at)
                self.assertLess(layer_at, boot_at)
                after_tricky = max(served.rfind("<!-- </body> -->"), served.rfind("var tail = '</body>';"))
                self.assertLess(after_tricky, min(state_at, layer_at), "injected inside a comment or script")
                if name != "no closing body tag":
                    closes = [m.start() for m in re.finditer(r"</body\s*>", served, re.IGNORECASE)]
                    self.assertLess(boot_at, closes[-1])
                self.assertIn('"compass-ready"', served[state_at:])
                self.assertIn('"compass-post"', served[state_at:])
                self.assertIn("not saved: run compass review --serve", served)
                for local in (str(self.base), self.base.as_posix(), str(self.tmp)):
                    self.assertNotIn(local, served)
        self.page.write_bytes(original)

    def test_the_state_block_holds_the_saved_notes_draft_and_sends_and_cannot_be_broken_out_of(self):
        """Adversarial where: a page with no notes file gets no state, a draft or
        its note is left out of the state, the send count is read from the wrong
        file, or note text that closes the script element is written raw into the
        page and runs."""
        service = self.serve()
        empty = self.page_state(self.get_page(service)[2])
        self.assertEqual(empty["saved"]["notes"], [])
        self.assertEqual(empty["saved"]["draft"], "")
        self.assertEqual(empty["sends"], 0)
        note = make_note("n1", messages=[make_message("human", HOSTILE_TEXT + " \u00e9\u4e2d", 1)])
        self.assertEqual(self.post(service, {"type": "notes", "rev": 1, "notes": [note]})[0], 200)
        self.assertEqual(self.post(service, {"type": "draft", "note": "n1", "text": "half </script> typed", "rev": 2})[0], 200)
        self.assertEqual(self.post(service, {"type": "send", "n": 1, "at": "2026-01-02T10:00:00+00:00", "notes": ["n1"]})[0], 200)
        text = self.get_page(service)[2]
        state = self.page_state(text)
        self.assertEqual(state["saved"]["notes"][0]["id"], "n1")
        self.assertEqual(state["saved"]["notes"][0]["messages"][0]["text"], HOSTILE_TEXT + " \u00e9\u4e2d")
        self.assertEqual(state["saved"]["draft"], "half </script> typed")
        self.assertEqual(state["saved"]["draft_note"], "n1")
        self.assertEqual(state["sends"], 1)
        self.assertNotIn("alert(1)</script>", text)

    def test_the_token_is_the_hmac_of_the_secret_and_the_review_id_and_the_secret_is_per_project(self):
        """Adversarial where: the token ignores the review id (one token opens
        every review), is not derived from the secret, the secret is short or the
        same for every project, or serve.json lacks a field."""
        service = self.serve()
        stored = json.loads(self.serve_json.read_text(encoding="utf-8"))
        self.assertEqual(stored["port"], service.port)
        self.assertEqual(stored["pid"], os.getpid())
        self.assertEqual(stored["secret"], service.secret)
        self.assertGreaterEqual(len(stored["secret"]), 32)
        self.assertEqual(self.module().token_for(stored["secret"], self.rid), token_for(stored["secret"], self.rid))
        self.assertNotEqual(token_for(stored["secret"], self.rid), token_for(stored["secret"], self.rid + "x"))
        other = self.base / "other" / ".compass"
        other.mkdir(parents=True)
        second = self.serve(vault=other)
        self.assertNotEqual(second.secret, service.secret)
        self.assertEqual(self.get_page(service)[0], 200)
        self.assertEqual(self.module().DEFAULT_PORT, 8770)
        self.assertEqual(self.module().IDLE_SECONDS, 3600)

    def test_the_first_get_writes_the_seen_file_and_a_refused_get_does_not(self):
        """Adversarial where: the claim file is written by a request the service
        refused (a wrong token, a foreign Host), is never written, or a second GET
        fails because the file already exists."""
        service = self.serve()
        self.assertFalse(self.seen().exists())
        self.assertEqual(self.get_page(service, token="0" * 64)[0], 403)
        self.assertEqual(http_request(service.port, "GET", self.path(), host="evil.example")[0], 403)
        self.assertFalse(self.seen().exists(), "a refused GET wrote the claim")
        self.assertEqual(self.get_page(service)[0], 200)
        self.assertTrue(self.seen().exists(), "the first good GET wrote no claim")
        self.assertEqual(self.get_page(service)[0], 200, "a second GET failed")

    def test_serving_never_changes_the_committed_page_or_the_record(self):
        """Adversarial where: the note layer is written into the page file on
        disk, a save rewrites the record, or serving leaves the working tree
        dirty so the review's commit no longer matches."""
        before = (sha(self.page), sha(self.doc))
        service = self.serve()
        self.assertEqual(self.get_page(service)[0], 200, "the first GET")
        note = make_note("n1")
        self.assertEqual(self.post(service, {"type": "notes", "rev": 1, "notes": [note]})[0], 200)
        stream = EventStream(service.port, self.path(tail="/events"))
        self.addCleanup(stream.close)
        self.assertEqual(self.get_page(service)[0], 200, "a GET with a stream open")
        self.assertEqual((sha(self.page), sha(self.doc)), before)
        self.assertEqual(self.git("status", "--porcelain").stdout, "")


class Refusals(ServeProject):
    ROUTES = [("GET", ""), ("POST", "/message"), ("GET", "/events")]

    def test_every_route_refuses_a_missing_or_wrong_token_and_writes_nothing(self):
        """Adversarial where: one route forgets the token check (the stream or the
        message route are the easy ones to leave open), a token of another review
        or of a near length is accepted, a prefix of the right token passes, or a
        refused request still writes a claim, a notes file or a send."""
        service = self.serve()
        right = self.token()
        before = self.review_snapshot()
        note = {"type": "notes", "rev": 1, "notes": [make_note("n1")]}
        tokens = {
            "wrong": "0" * 64,
            "the right token with its last character changed": right[:-1] + ("0" if right[-1] != "0" else "1"),
            "a prefix of the right token": right[:32],
            "the right token and more": right + "0",
            "another review's token": token_for(self.secret(), self.rid + "-other"),
            "empty": "",
        }
        for route, tail in self.ROUTES:
            for name, token in tokens.items():
                with self.subTest(route=tail or "page", token=name):
                    path = f"/r/{self.rid}/{PAGE_INDEX}/{token}{tail}"
                    status, _, _ = http_request(service.port, route, path, body=note if route == "POST" else None)
                    self.assertEqual(status, 403)
            with self.subTest(route=tail or "page", token="absent"):
                path = f"/r/{self.rid}/{PAGE_INDEX}" + (tail or "")
                status, _, _ = http_request(service.port, route, path, body=note if route == "POST" else None)
                self.assertEqual(status, 403)
        self.assertEqual(self.review_snapshot(), before)

    def test_a_foreign_host_a_foreign_origin_and_a_post_with_no_origin_are_refused(self):
        """Adversarial where: the Host check is a prefix or substring match (a
        DNS-rebound name that starts with the address passes), the Origin of a
        POST is not checked or only checked when present, the other port of the
        same machine is trusted, or a request with no Host at all is served."""
        service = self.serve()
        port = service.port
        before = self.review_snapshot()
        note = {"type": "notes", "rev": 1, "notes": [make_note("n1")]}
        for name, host in [("another name", "evil.example"), ("another name with the port", f"evil.example:{port}"),
                           ("the address as a prefix", f"127.0.0.1.evil.example:{port}"),
                           ("the address with another port", f"127.0.0.1:{port + 1}"),
                           ("the address with no port", "127.0.0.1")]:
            with self.subTest(host=name):
                self.assertEqual(http_request(port, "GET", self.path(), host=host)[0], 403)
                self.assertEqual(http_request(port, "POST", self.path(tail="/message"), body=note, host=host)[0], 403)
        with self.subTest(host="absent"):
            payload = f"GET {self.path()} HTTP/1.0\r\n\r\n".encode()
            self.assertEqual(raw_status(port, payload), 403)
        for name, origin in [("another site", "http://evil.example"), ("the null origin", "null"),
                             ("the address with no port", "http://127.0.0.1"),
                             ("the address with another port", f"http://127.0.0.1:{port + 1}"),
                             ("the address as a prefix", f"http://127.0.0.1:{port}.evil.example"),
                             ("the right host over https", f"https://127.0.0.1:{port}"), ("no origin", None)]:
            with self.subTest(origin=name):
                status, _, _ = http_request(port, "POST", self.path(tail="/message"), body=note, origin=origin)
                self.assertEqual(status, 403)
        self.assertEqual(self.review_snapshot(), before)
        self.assertEqual(http_request(port, "POST", self.path(tail="/message"), body=note)[0], 200)

    def test_every_answer_carries_no_cors_header_and_the_two_privacy_headers(self):
        """Adversarial where: an error answer (the 403 and 404 paths are built
        apart from the 200 ones) leaves out a header, an OPTIONS preflight is
        answered with Access-Control-Allow-Origin, or the event stream is cached
        or leaks its address in a Referer."""
        service = self.serve()
        port = service.port
        note = {"type": "notes", "rev": 1, "notes": [make_note("n1")]}
        answers = {
            "page": http_request(port, "GET", self.path()),
            "message": http_request(port, "POST", self.path(tail="/message"), body=note),
            "wrong token": http_request(port, "GET", self.path(token="0" * 64)),
            "foreign host": http_request(port, "GET", self.path(), host="evil.example"),
            "foreign origin": http_request(port, "POST", self.path(tail="/message"), body=note, origin="http://evil.example"),
            "index outside the review": http_request(port, "GET", self.path(index=99)),
            "malformed body": http_request(port, "POST", self.path(tail="/message"), body=b"{not json"),
            "preflight": http_request(port, "OPTIONS", self.path(tail="/message"), headers={
                "Origin": "http://evil.example", "Access-Control-Request-Method": "POST"}),
            "unknown path": http_request(port, "GET", "/nowhere"),
        }
        for name, (status, headers, _) in answers.items():
            with self.subTest(answer=name, status=status):
                self.assertNotIn("access-control-allow-origin", headers)
                self.assertEqual(headers.get("cache-control"), "no-store")
                self.assertEqual(headers.get("referrer-policy"), "no-referrer")
        stream = EventStream(port, self.path(tail="/events"))
        self.addCleanup(stream.close)
        self.assertEqual(stream.status, 200)
        self.assertTrue(stream.headers["content-type"].startswith("text/event-stream"), stream.headers)
        self.assertNotIn("access-control-allow-origin", stream.headers)
        self.assertEqual(stream.headers.get("cache-control"), "no-store")
        self.assertEqual(stream.headers.get("referrer-policy"), "no-referrer")

    def test_the_stop_route_needs_a_proof_of_the_secret_and_a_pid_or_a_token_is_no_proof(self):
        """Adversarial where: the service ends on any POST to its stop route, on
        the pid in serve.json, or on a review's token, which a page that holds one
        review could then use to end the service."""
        service = self.serve()
        port = service.port
        for body in ({}, {"secret": self.secret()}, {"pid": os.getpid()}):
            with self.subTest(body=sorted(body)):
                self.assertEqual(http_request(port, "POST", "/stop", body=body)[0], 403)
        for name, key in (("empty", ""), ("another", "x" * 40), ("a review's token", self.token()),
                          ("the secret cut short", self.secret()[:-1])):
            with self.subTest(name):
                self.assertEqual(post_call(port, key, "stop", {})[0], 403)
        self.assertEqual(self.get_page(service)[0], 200)


class Saving(ServeProject):
    def test_a_notes_message_writes_the_notes_file_answers_saved_with_its_rev_and_keeps_a_reply(self):
        """Adversarial where: the answer comes before the file is written, carries
        another rev, the first write fails because no notes file exists, the file
        names the wrong index, or a later page post (that never saw Compass's
        reply) drops the reply or the page's own note."""
        service = self.serve()
        first = make_note("n1", messages=[make_message("human", "first words", 1)])
        status, _, answer = self.post(service, {"type": "notes", "rev": 3, "notes": [first]})
        self.assertEqual(status, 200)
        self.assertEqual((answer["type"], answer["rev"]), ("saved", 3))
        body = self.notes_body()
        self.assertEqual((body["id"], body["index"], body["file"]), (self.rid, PAGE_INDEX, PAGE_REL))
        self.assertEqual([n["id"] for n in body["notes"]], ["n1"])
        self.assertEqual(body["notes"][0]["messages"][0]["text"], "first words")
        self.assertFalse(self.notes_path(self.rid, 0).exists())
        reviewlib.reply(self.request_path(self.rid), "n1", "asked back")
        second = make_note("n2", messages=[make_message("human", "second note", 4)])
        status, _, answer = self.post(service, {"type": "notes", "rev": 4, "notes": [first, second]})
        self.assertEqual((status, answer["rev"]), (200, 4))
        body = self.notes_body()
        self.assertEqual([n["id"] for n in body["notes"]], ["n1", "n2"])
        self.assertEqual([m["text"] for m in body["notes"][0]["messages"]], ["first words", "asked back"])

    def test_a_kind_changed_on_the_page_is_saved_to_the_note_in_the_file_and_keeps_everything_else(self):
        """Adversarial where: the merge treats a note's kind as fixed once the
        note is in the file, so a human who changes a note to good or bad after
        starting it sees the change on the page and loses it on reload; or the
        change rewrites the note and drops a reply Compass wrote meanwhile."""
        service = self.serve()
        self.get_page(service)
        first = make_note("n1", kind="note", messages=[make_message("human", "first words", 1)])
        self.assertEqual(self.post(service, {"type": "notes", "rev": 1, "notes": [first]})[0], 200)
        reviewlib.reply(self.request_path(self.rid), "n1", "asked back")
        for rev, kind in ((2, "bad"), (3, "good"), (4, "note"), (5, "bad")):
            with self.subTest(kind=kind, rev=rev):
                status, _, answer = self.post(service, {"type": "notes", "rev": rev, "notes": [{**first, "kind": kind}]})
                self.assertEqual((status, answer["rev"]), (200, rev))
                note = self.notes_body()["notes"][0]
                self.assertEqual(note["kind"], kind)
                self.assertEqual(note["anchor"], first["anchor"])
                self.assertEqual([m["text"] for m in note["messages"]], ["first words", "asked back"])
        self.assertEqual(self.notes_body()["notes"][0]["kind"], "bad")

    def test_an_older_rev_never_replaces_a_newer_save_an_equal_rev_does_and_a_reload_starts_again(self):
        """Adversarial where: a slow older post lands last and turns a resolved
        note open or a newer draft back to older text, an equal rev is dropped
        (a retry is lost), or the rev of a reloaded page (which starts again at 1)
        is compared with the old page's and every save after a reload is ignored."""
        service = self.serve()
        base = make_note("n1", messages=[make_message("human", "words", 1)])
        resolved = {**base, "resolved": True}
        self.get_page(service)
        self.assertEqual(self.post(service, {"type": "notes", "rev": 1, "notes": [base]})[0], 200)
        with self.subTest("draft: older"):
            self.post(service, {"type": "draft", "note": "n1", "text": "newer text", "rev": 5})
            status, _, _ = self.post(service, {"type": "draft", "note": "n1", "text": "older text", "rev": 4})
            self.assertIn(status, (200, 409))
            self.assertEqual(self.notes_body()["draft"], "newer text")
        with self.subTest("draft: equal"):
            self.post(service, {"type": "draft", "note": "n1", "text": "same rev text", "rev": 5})
            self.assertEqual(self.notes_body()["draft"], "same rev text")
        with self.subTest("notes: older"):
            self.post(service, {"type": "notes", "rev": 8, "notes": [resolved]})
            self.assertTrue(self.notes_body()["notes"][0]["resolved"])
            status, _, _ = self.post(service, {"type": "notes", "rev": 7, "notes": [base]})
            self.assertIn(status, (200, 409))
            self.assertTrue(self.notes_body()["notes"][0]["resolved"])
        with self.subTest("notes: equal"):
            more = {**resolved, "messages": resolved["messages"] + [make_message("human", "same rev words", 3)]}
            self.post(service, {"type": "notes", "rev": 8, "notes": [more]})
            texts = [m["text"] for m in self.notes_body()["notes"][0]["messages"]]
            self.assertIn("same rev words", texts)
        with self.subTest("a reloaded page starts again at rev 1"):
            self.get_page(service)
            status, _, answer = self.post(service, {"type": "draft", "note": "n1", "text": "after reload", "rev": 1})
            self.assertEqual(status, 200)
            self.assertEqual(self.notes_body()["draft"], "after reload")

    def test_a_send_writes_the_next_send_file_ends_the_wait_and_a_send_of_an_unsaved_note_is_refused(self):
        """Adversarial where: the send file is written before the notes it names
        are on disk, the wait does not wake on a service write for seconds, the
        sent line names the wrong document, a second send reuses number 1, or a
        send naming a note the file does not hold is written or crashes the
        service."""
        service = self.serve()
        note = make_note("n1", messages=[make_message("human", "please rework this", 1)])
        self.assertEqual(self.post(service, {"type": "notes", "rev": 1, "notes": [note]})[0], 200)
        waiter = self.run_compass("--wait", self.rid, "--timeout", "30")
        self.addCleanup(lambda: waiter.poll() is None and waiter.kill())
        time.sleep(2.5)
        self.assertIsNone(waiter.poll(), "the wait ended before any send")
        with self.subTest("a send naming an unsaved note"):
            status, _, _ = self.post(service, {"type": "send", "n": 1, "at": "2026-01-02T10:00:00+00:00", "notes": ["ghost"]})
            self.assertGreaterEqual(status, 400)
            self.assertLess(status, 500)
            self.assertFalse(self.send_path(self.rid, 1).exists())
            self.assertIsNone(waiter.poll())
        with self.subTest("a send"):
            status, _, _ = self.post(service, {"type": "send", "n": 1, "at": "2026-01-02T10:00:00+00:00", "notes": ["n1"]})
            sent_at = time.monotonic()
            self.assertEqual(status, 200)
            out, _ = waiter.communicate(timeout=SEND_SECONDS + 3)
            self.assertLessEqual(time.monotonic() - sent_at, SEND_SECONDS)
            self.assertEqual(waiter.returncode, 0, out)
            self.assertIn(f"sent {self.rid} 1: {PAGE_REL}: 1 open notes", out)
            self.assertIn("please rework this", out)
            send = json.loads(self.send_path(self.rid, 1).read_text(encoding="utf-8"))
            self.assertEqual((send["id"], send["n"], send["index"]), (self.rid, 1, PAGE_INDEX))
        with self.subTest("the next send"):
            self.post(service, {"type": "send", "n": 2, "at": "2026-01-03T10:00:00+00:00", "notes": ["n1"]})
            self.assertTrue(self.send_path(self.rid, 2).exists())

    def test_a_tour_seen_never_goes_down_and_an_accepted_move_changes_the_anchor_and_drops_the_proposal(self):
        """Adversarial where: an older tour round lowers tour_seen so the tour
        shows again, a move-accepted message is dropped or moves another note, or
        the proposal stays after the move."""
        service = self.serve()
        note = make_note("n1")
        note["proposal"] = {"card_id": "c-new", "at": "2026-01-03T10:00:00+00:00"}
        other = make_note("n2")
        self.write_notes(self.rid, [note, other], index=PAGE_INDEX, file=PAGE_REL)
        for round_number, expected in [(2, 2), (1, 2), (3, 3)]:
            with self.subTest(round=round_number):
                self.assertEqual(self.post(service, {"type": "tour", "seen": True, "round": round_number})[0], 200)
                self.assertEqual(self.notes_body()["tour_seen"], expected)
        self.assertEqual(self.post(service, {"type": "move-accepted", "note": "n1", "card_id": "c-new"})[0], 200)
        body = self.notes_body()
        moved = next(n for n in body["notes"] if n["id"] == "n1")
        untouched = next(n for n in body["notes"] if n["id"] == "n2")
        self.assertEqual(moved["anchor"]["card_id"], "c-new")
        self.assertNotIn("proposal", moved)
        self.assertEqual(untouched["anchor"]["card_id"], "c-n2")

    def test_concurrent_posts_from_one_page_lose_nothing_and_an_open_stream_blocks_no_request(self):
        """Adversarial where: the service handles one request at a time so an open
        event stream stalls every save, concurrent notes saves overwrite each
        other (a lost note), or two sends at once share one number."""
        service = self.serve()
        stream = EventStream(service.port, self.path(tail="/events"))
        self.addCleanup(stream.close)
        results = {}

        def save(k):
            note = make_note(f"n{k}", messages=[make_message("human", f"note {k}", 1)])
            results[f"notes{k}"] = self.post(service, {"type": "notes", "rev": 5, "notes": [note]})[0]

        threads = [threading.Thread(target=save, args=(k,)) for k in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(sorted(results.values()), [200] * 8)
        self.assertEqual(sorted(n["id"] for n in self.notes_body()["notes"]), sorted(f"n{k}" for k in range(8)))

        def send(k):
            results[f"send{k}"] = self.post(service, {"type": "send", "n": k, "at": "2026-01-02T10:00:00+00:00",
                                                       "notes": ["n0"]})[0]

        threads = [threading.Thread(target=send, args=(k,)) for k in (1, 2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual((results["send1"], results["send2"]), (200, 200))
        self.assertTrue(self.send_path(self.rid, 1).exists() and self.send_path(self.rid, 2).exists())


class Live(ServeProject):
    def start_stream(self, service):
        stream = EventStream(service.port, self.path(tail="/events"))
        self.addCleanup(stream.close)
        self.assertEqual(stream.status, 200)
        time.sleep(0.6)
        return stream

    def test_what_compass_writes_reaches_an_open_stream_within_a_second(self):
        """Adversarial where: a reply, a status, a tour or a move proposal written
        by the command line reaches the page only on reload, is sent in a shape
        the layer's `receive` does not read, or arrives more than a second
        after it is written."""
        service = self.serve()
        self.write_notes(self.rid, [make_note("n1"), make_note("n2")], index=PAGE_INDEX, file=PAGE_REL)
        steps = self.base / "steps.json"
        steps.write_text(json.dumps([{"note": "n1", "text": "One change."}]), encoding="utf-8")
        stream = self.start_stream(service)

        def has_text(message, text):
            return any(m.get("text") == text for n in message.get("notes") or [] for m in n.get("messages") or [])

        rows = [
            ("a reply", ["--reply", self.rid, "n1", "the answer words"],
             lambda m: m.get("type") == "replies" and has_text(m, "the answer words")),
            ("a status", ["--progress", self.rid, "working", "On it", "--step", "1", "--of", "2"],
             lambda m: m.get("type") == "status" and (m.get("status") or {}).get("state") == "working"
             and (m.get("status") or {}).get("text") == "On it" and (m.get("status") or {}).get("step") == 1
             and (m.get("status") or {}).get("of") == 2),
            ("a tour", ["--tour", self.rid, str(steps)],
             lambda m: m.get("type") == "tour" and m.get("steps") == [{"note": "n1", "text": "One change."}]),
            ("a move proposal", ["--propose-move", self.rid, "n2", "c-elsewhere"],
             lambda m: m.get("type") == "move-proposal" and m.get("note") == "n2" and m.get("card_id") == "c-elsewhere"),
        ]
        for name, args, predicate in rows:
            with self.subTest(name):
                done = self.run_compass(*args)
                out, err = done.communicate(timeout=60)
                self.assertEqual(done.returncode, 0, (out, err))
                finished = time.monotonic()
                got = stream.wait_for(predicate, REPLY_SECONDS)
                self.assertIsNotNone(got, f"{name} did not reach the stream within {REPLY_SECONDS} s")
                self.assertLessEqual(got[0] - finished, REPLY_SECONDS)

    def test_an_unchanged_notes_file_is_not_sent_again_on_every_poll(self):
        """Adversarial where: the 250 ms poll sends the whole reply list each tick
        (the page redraws four times a second and every unread mark flickers)
        instead of sending when a file changes."""
        service = self.serve()
        note = make_note("n1", messages=[make_message("human", "asked", 1)])
        self.write_notes(self.rid, [note], index=PAGE_INDEX, file=PAGE_REL)
        reviewlib.reply(self.request_path(self.rid), "n1", "an old answer")
        stream = self.start_stream(service)
        end = time.monotonic() + 2.0
        count = 0
        while end - time.monotonic() > 0 and stream.wait_for(lambda m: m.get("type") == "replies", end - time.monotonic()):
            count += 1
        self.assertLessEqual(count, 1, "an unchanged reply was sent again")


class Adversarial(ServeProject):
    def test_an_id_or_index_that_walks_out_of_the_review_folder_reads_and_writes_nothing(self):
        """Adversarial where: the id is joined into a path so `../secret` reads a
        request outside the review folder and writes its claim there (the token
        is no help: the test signs the hostile id with the real secret), or an
        index that is negative, fractional, text or the record's own opens or
        writes something."""
        service = self.serve()
        port = service.port
        review_dir = reviewlib.review_dir(self.vault)
        decoy = review_dir.parent / "secret.request.json"
        decoy.write_bytes(self.request_path(self.rid).read_bytes())
        outside = {p.name for p in review_dir.parent.iterdir()}
        before = self.review_snapshot()
        hostile = [("..%2Fsecret", "../secret"), ("..%5Csecret", "..\\secret"), ("%2e%2e%2fsecret", "../secret"),
                   ("x%00", "x\x00"), (f"{self.rid}%2F..%2F..%2Fsecret", f"{self.rid}/../../secret")]
        note = {"type": "notes", "rev": 1, "notes": [make_note("n1")]}
        for raw, decoded in hostile:
            for method, tail in [("GET", ""), ("POST", "/message"), ("GET", "/events")]:
                with self.subTest(id=raw, route=tail or "page"):
                    path = f"/r/{raw}/{PAGE_INDEX}/{token_for(self.secret(), decoded)}{tail}"
                    payload = note if method == "POST" else None
                    status, _, _ = http_request(port, method, path, body=payload)
                    self.assertIn(status, (400, 403, 404))
        with self.subTest("raw dot segments"):
            status, _, _ = http_request(port, "GET", f"/r/../secret/{PAGE_INDEX}/{token_for(self.secret(), '..')}")
            self.assertIn(status, (400, 403, 404))
        for index in ["-1", "99", "abc", "1.0", "0", "..%2F1", "1%2F..%2F0", "%00"]:
            for method, tail in [("GET", ""), ("POST", "/message"), ("GET", "/events")]:
                with self.subTest(index=index, route=tail or "page"):
                    path = f"/r/{self.rid}/{index}/{self.token()}{tail}"
                    payload = note if method == "POST" else None
                    status, _, _ = http_request(port, method, path, body=payload)
                    self.assertIn(status, (400, 404))
        self.assertEqual(self.review_snapshot(), before)
        self.assertEqual({p.name for p in review_dir.parent.iterdir()}, outside)
        self.assertEqual(self.get_page(service)[0], 200)

    def test_a_body_over_the_limit_a_bad_content_length_and_malformed_json_are_refused_and_write_nothing(self):
        """Adversarial where: a 40 MB body is read into memory and saved, a
        Content-Length of ten trillion (or a word, or a negative number) makes the
        handler wait for bytes that never come, a missing length is read as an
        empty save, or a body that is not a JSON object of a known type is a 500
        that kills the thread serving the page."""
        service = self.serve()
        port = service.port
        target = self.path(tail="/message")
        before = self.review_snapshot()
        head = (f"POST {target} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:{port}\r\n"
                "Content-Type: application/json\r\n")
        with self.subTest("a body of 40 MB"):
            pad = '{"type":"notes","rev":1,"notes":[],"pad":"' + "x" * (40 * 1024 * 1024) + '"}'
            data = pad.encode()
            payload = (head + f"Content-Length: {len(data)}\r\n\r\n").encode()

            def rest(sock):
                sock.sendall(data)

            status = raw_status(port, payload, seconds=20, send_more=rest)
            self.assertTrue(status is None or 400 <= status < 500, status)
        for name, length in [("ten trillion declared and none sent", "Content-Length: 10000000000000\r\n"),
                             ("a word", "Content-Length: abc\r\n"), ("a negative number", "Content-Length: -5\r\n"),
                             ("none", "")]:
            with self.subTest(length=name):
                status = raw_status(port, (head + length + "\r\n").encode(), seconds=5)
                self.assertTrue(status is None or 400 <= status < 500, status)
        bodies = {
            "truncated json": b'{"type":"notes","rev":1,"notes":[',
            "a list": b"[]",
            "null": b"null",
            "a string": b'"notes"',
            "an unknown type": b'{"type":"nope"}',
            "no type": b'{"rev":1,"notes":[]}',
            "a number type": b'{"type":5,"rev":1,"notes":[]}',
            "bytes that are not utf-8": b"\xff\xfe\x00\x01",
            "empty": b"",
            "notes that is a string": b'{"type":"notes","rev":1,"notes":"zzz"}',
            "a rev that is a word": b'{"type":"notes","rev":"x","notes":[]}',
            "a draft with no text": b'{"type":"draft","note":"n1","rev":1}',
            "a tour with no round": b'{"type":"tour","seen":true}',
            "a move with an empty card": b'{"type":"move-accepted","note":"n1","card_id":""}',
        }
        for name, body in bodies.items():
            with self.subTest(body=name):
                status, _, _ = http_request(port, "POST", target, body=body)
                self.assertGreaterEqual(status, 400)
                self.assertLess(status, 500)
        self.assertEqual(self.review_snapshot(), before)
        self.assertEqual(self.get_page(service)[0], 200, "the service stopped answering after the bad bodies")
        good = make_note("n1")
        with self.subTest("one malformed note among good ones"):
            status, _, _ = self.post(service, {"type": "notes", "rev": 1, "notes": [good, 5, "x", {"no": "id"}, make_note("n2")]})
            if status == 200:
                self.assertEqual([n["id"] for n in self.notes_body()["notes"]], ["n1", "n2"])
            else:
                self.assertTrue(400 <= status < 500, status)
        self.assertEqual(self.get_page(service)[0], 200, "the service stopped answering after the mixed note list")

    def test_a_closed_or_withdrawn_review_answers_404_or_410_and_takes_no_write(self):
        """Adversarial where: a review the human closed (or a newer request
        withdrew) still takes notes into files nobody reads, writes a claim for a
        review that is gone, or serves its page."""
        service = self.serve()
        first = self.rid
        second = self.send(str(self.doc), str(self.page))["id"]
        self.assertFalse(self.request_path(first).exists(), "the newer request withdraws the older one")
        reviewlib.closed_path(self.request_path(second)).write_bytes(b"")
        before = self.review_snapshot()
        note = {"type": "notes", "rev": 1, "notes": [make_note("n1")]}
        for name, rid in [("withdrawn", first), ("closed", second)]:
            for method, tail in [("GET", ""), ("POST", "/message"), ("GET", "/events")]:
                with self.subTest(review=name, route=tail or "page"):
                    path = f"/r/{rid}/{PAGE_INDEX}/{token_for(self.secret(), rid)}{tail}"
                    status, _, text = http_request(service.port, method, path, body=note if method == "POST" else None)
                    if name == "closed" and not tail:
                        self.assertEqual(status, 200)
                        self.assertIn(b'"finished": true', text)
                    else:
                        self.assertIn(status, (404, 410))
        self.assertEqual(self.review_snapshot(), before)

    def test_a_record_with_no_page_has_no_route_and_the_page_still_serves(self):
        """Adversarial where: document 0 (the Markdown record) is served as a page
        with the layer injected into raw Markdown."""
        service = self.serve()
        status, _, _ = http_request(service.port, "GET", self.path(index=0))
        self.assertIn(status, (400, 404))
        self.assertEqual(self.get_page(service)[0], 200)


class Starting(ServeProject):
    def test_a_start_while_another_program_holds_the_port_takes_the_next_free_one(self):
        """Adversarial where: the service binds a port another program holds
        (on Windows a socket that allows reuse binds over any open port, so the
        two share it and the other program's traffic is served the notes), gives
        up instead of trying the next port, or writes the wrong port to
        serve.json."""
        module = self.module()
        rows = [("a holder that allows reuse", [True], 1), ("a plain holder", [False], 1),
                ("two holders in a row", [True, False], 2)]
        for name, reuse, skipped in rows:
            with self.subTest(name):
                first = free_start_port(skipped + 1)
                holders = [hold(first + k, flag) for k, flag in enumerate(reuse)]
                self.addCleanup(lambda held=holders: [h.close() for h in held])
                service = module.Service(self.vault, port=first)
                service.start()
                self.addCleanup(service.stop)
                self.assertEqual(service.port, first + skipped)
                self.assertEqual(service.address, f"http://127.0.0.1:{first + skipped}")
                self.assertEqual(json.loads(self.serve_json.read_text(encoding="utf-8"))["port"], first + skipped)
                self.assertEqual(http_request(service.port, "GET", self.path(token=token_for(service.secret, self.rid)))[0], 200)
                with socket.create_connection(("127.0.0.1", first), timeout=3):
                    holders[0].settimeout(3)
                    accepted, _ = holders[0].accept()
                    self.assertEqual(accepted.getsockname()[1], first)
                    accepted.close()
                service.stop()

    def test_a_service_with_no_open_review_and_no_page_stops_itself_after_its_idle_time(self):
        """Adversarial where: the service never stops, stops while a review is
        open, or keeps running after the last review closes."""
        empty = self.base / "empty" / ".compass"
        empty.mkdir(parents=True)
        with self.subTest("no review was ever open"):
            idle = self.serve(vault=empty, idle_seconds=1)
            self.assertTrue(wait_port_closed(idle.port, 8), "the idle service is still listening")
        with self.subTest("a review is open"):
            busy = self.serve(idle_seconds=1)
            time.sleep(3.5)
            self.assertEqual(http_request(busy.port, "GET", self.path(token=token_for(busy.secret, self.rid)))[0], 200)
            busy.stop()
        with self.subTest("the last review closes"):
            closing = self.serve(idle_seconds=1)
            reviewlib.closed_path(self.request_path(self.rid)).write_bytes(b"")
            self.assertTrue(wait_port_closed(closing.port, 8), "the service outlived its last review")


class BarAddress(ServeProject):
    def redirect_target(self, text, pathname, framed):
        """What `location.replace` receives when the served page's redirect script
        runs in node as the top window (`framed` False) or inside a frame; None
        when it is not called."""
        found = re.search(r"<script>(\s*if \(window\.top === window\.self\).*?)</script>", text, re.DOTALL)
        self.assertIsNotNone(found, "the served page holds no top-window redirect")
        harness = ("var calls = []; var window = {}; window.self = window; window.top = "
                   + ("{}" if framed else "window")
                   + "; var location = {pathname: process.argv[1], replace: function (u) { calls.push(u); }};"
                   + found.group(1) + "; console.log(JSON.stringify(calls));")
        result = subprocess.run(["node", "-e", harness, pathname], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = json.loads(result.stdout)
        self.assertLessEqual(len(calls), 1)
        return calls[0] if calls else None

    @unittest.skipUnless(shutil.which("node"), "node runs the page script")
    def test_a_page_opened_as_the_top_window_goes_to_its_own_bar_and_a_framed_page_stays(self):
        """Adversarial where: the redirect is missing from the served page, the bar address
        keeps the document index or loses the token, the guard is absent so the page inside
        the bar's frame loops back to the bar, or the redirect fires on an address that is
        already a bar."""
        service = self.serve()
        status, _, text = self.get_page(service)
        self.assertEqual(status, 200)
        page_path = self.path()
        bar = f"/r/{self.rid}/{self.token()}"
        self.assertEqual(self.redirect_target(text, page_path, framed=False), bar)
        self.assertIsNone(self.redirect_target(text, page_path, framed=True))
        self.assertIsNone(self.redirect_target(text, bar, framed=False))
        self.assertLess(text.index("window.top === window.self"), text.index("CompassNotes.boot("))
        bar_status, _, bar_body = http_request(service.port, "GET", bar)
        self.assertEqual(bar_status, 200)
        self.assertIn(f"/r/{self.rid}/{PAGE_INDEX}/{self.token()}", bar_body.decode("utf-8", "replace"))
        self.assertNotIn("window.top === window.self", bar_body.decode("utf-8", "replace"))

    @unittest.skipUnless(shutil.which("node"), "node runs the page script")
    def test_each_review_page_goes_to_its_own_review_bar(self):
        """Adversarial where: the bar address names the first review served."""
        service = self.serve()
        second = self.send(str(self.doc), str(self.page))["id"]
        self.assertNotEqual(second, self.rid)
        _, _, text = self.get_page(service, rid=second)
        self.assertEqual(self.redirect_target(text, self.path(rid=second), framed=False),
                         f"/r/{second}/{self.token(second)}")
        digits = f"/r/12345/{'a' * 64}"
        self.assertIsNone(self.redirect_target(text, digits, framed=False), "a bar address with a numeric id moved")

    def test_the_start_output_names_each_open_review_on_one_line_and_collapses_a_hostile_title(self):
        """Adversarial where: a title with a newline or a quote splits the one line per
        review, or a review with no title prints an empty name."""
        second_page = self.vault / "specs" / "SPEC-002-y.html"
        second_page.write_bytes(self.page.read_bytes())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "second page")
        titled = self.send(str(self.spec2), str(second_page))["id"]
        self.set_title(titled, 'two\nlines "quoted"')
        out = self.command("--serve", "--detach", "--port", str(free_start_port(1))).stdout
        lines = [line for line in out.splitlines() if "/r/" in line]
        self.assertEqual(len(lines), 2, out)
        self.assertEqual({m[0]: m[1] for m in BAR_LINE.findall(out)}.get(titled), "two lines 'quoted'", out)
        self.assertTrue(any(line.startswith(f"{self.rid} \"specs/") for line in lines), out)
        self.assertIsNone(PAGE_ADDRESS.search(out))


class CommandLine(ServeProject):
    def start_port(self, count=2):
        return free_start_port(count)

    def service_port(self):
        return json.loads(self.serve_json.read_text(encoding="utf-8"))["port"]

    def test_detach_returns_within_two_seconds_with_its_output_closed_and_the_service_answers(self):
        """Adversarial where: the child keeps the parent's output pipe open so the
        command that started it never reaches end of file, the command waits for
        the service to end, the printed address is not the service's, or a
        printed page address carries no working token."""
        self.set_title(self.rid, "Round 2 deck")
        port = self.start_port()
        started = time.monotonic()
        proc = subprocess.Popen([sys.executable, str(COMPASS), "review", "--serve", "--detach", "--port", str(port)],
                                cwd=self.tmp, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8")
        self.addCleanup(runtmp.end_trees, proc)
        out, err = proc.communicate(timeout=DETACH_SECONDS + 10)
        elapsed = time.monotonic() - started
        self.assertEqual(proc.returncode, 0, (out, err))
        self.assertLessEqual(elapsed, DETACH_SECONDS, "the command (and every pipe it opened) ended late")
        info = json.loads(self.serve_json.read_text(encoding="utf-8"))
        self.assertEqual(info["port"], port)
        self.assertNotEqual(info["pid"], proc.pid)
        self.assertTrue(pid_alive(info["pid"]))
        self.assertIn(f"http://127.0.0.1:{port}", out)
        bars = BAR_LINE.findall(out)
        self.assertIn((self.rid, "Round 2 deck", str(port), self.rid, token_for(info["secret"], self.rid)), bars)
        self.assertIsNone(PAGE_ADDRESS.search(out), "a bare page address is printed")
        token = token_for(info["secret"], self.rid)
        status, _, body = http_request(port, "GET", f"/r/{self.rid}/{token}")
        self.assertEqual(status, 200)
        status, _, body = http_request(port, "GET", f"/r/{self.rid}/{PAGE_INDEX}/{token}")
        self.assertEqual(status, 200)
        self.assertIn(b"CompassNotes.boot(", body)

    def test_three_starts_at_once_leave_one_service_and_each_prints_its_address(self):
        """Adversarial where: each start finds no service and makes its own (a
        second service on the next port, with a second secret that breaks the
        pages already open), or a start that loses the race exits non-zero."""
        port = self.start_port(3)
        procs = [subprocess.Popen([sys.executable, str(COMPASS), "review", "--serve", "--detach", "--port", str(port)],
                                  cwd=self.tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  encoding="utf-8") for _ in range(3)]
        self.addCleanup(runtmp.end_trees, *procs)
        outputs = [p.communicate(timeout=60) for p in procs]
        for proc, (out, err) in zip(procs, outputs):
            self.assertEqual(proc.returncode, 0, (out, err))
        chosen = self.service_port()
        for out, _ in outputs:
            self.assertIn(f"http://127.0.0.1:{chosen}", out)
        listening = [p for p in range(port, port + 3) if port_open(p)]
        self.assertEqual(listening, [chosen])
        self.assertTrue(pid_alive(json.loads(self.serve_json.read_text(encoding="utf-8"))["pid"]))

    def test_a_start_that_finds_a_service_starts_nothing_and_prints_each_open_review_bar_but_not_a_closed_one(self):
        """Adversarial where: a second start makes a second service, prints no page
        address (the reason it is run), prints the review bar of a
        review that is closed, or prints a bare page address."""
        port = self.start_port(2)
        self.detach(port)
        info = json.loads(self.serve_json.read_text(encoding="utf-8"))
        second_page = self.vault / "specs" / "SPEC-002-y.html"
        second_page.write_bytes(self.page.read_bytes())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "second page")
        closed_id = self.send(str(self.spec2), str(second_page))["id"]
        reviewlib.closed_path(self.request_path(closed_id)).write_bytes(b"")
        result = self.detach(port + 1)
        self.assertEqual(self.service_port(), port)
        self.assertFalse(port_open(port + 1))
        self.assertIn(f"http://127.0.0.1:{port}", result.stdout)
        bars = {m[0]: m[4] for m in BAR_LINE.findall(result.stdout)}
        self.assertEqual(bars.get(self.rid), token_for(info["secret"], self.rid))
        self.assertNotIn(closed_id, result.stdout)
        self.assertEqual(len(bars), 1)
        self.assertIsNone(PAGE_ADDRESS.search(result.stdout))

    def test_stop_ends_the_service_and_a_restart_keeps_the_secret_so_a_page_left_open_still_works(self):
        """Adversarial where: stop leaves the process or the port, the secret is
        made again on restart (every open page then answers 403), or the restart
        refuses because the old serve.json is still there."""
        port = self.start_port(2)
        self.detach(port)
        info = json.loads(self.serve_json.read_text(encoding="utf-8"))
        result = self.command("--serve", "--stop", timeout=30)
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertTrue(wait_port_closed(info["port"], 5), "the port still answers after --stop")
        deadline = time.monotonic() + 5
        while pid_alive(info["pid"]) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(pid_alive(info["pid"]), "the process outlived --stop")
        self.detach(port)
        again = json.loads(self.serve_json.read_text(encoding="utf-8"))
        self.assertEqual(again["secret"], info["secret"])
        self.assertTrue(pid_alive(again["pid"]))
        status, _, _ = http_request(again["port"], "GET", f"/r/{self.rid}/{PAGE_INDEX}/{token_for(info['secret'], self.rid)}")
        self.assertEqual(status, 200)

    def test_a_stale_serve_json_is_replaced_and_stop_never_ends_a_process_by_the_pid_it_names(self):
        """Adversarial where: --stop kills whatever pid serve.json names (here an
        unrelated live process), or a start refuses to run because serve.json
        names a service that does not answer."""
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(runtmp.end_trees, sleeper)
        dead = self.start_port(1)
        self.serve_json.write_text(json.dumps({"port": dead, "pid": sleeper.pid, "secret": "s" * 40}), encoding="utf-8")
        self.command("--serve", "--stop", timeout=30)
        time.sleep(0.5)
        self.assertIsNone(sleeper.poll(), "--stop ended a process that is not the service")
        port = self.start_port(2)
        self.detach(port)
        fresh = json.loads(self.serve_json.read_text(encoding="utf-8"))
        self.assertNotEqual(fresh["pid"], sleeper.pid)
        self.assertEqual(fresh["port"], port)
        self.assertIsNone(sleeper.poll())
        self.assertEqual(http_request(port, "GET", f"/r/{self.rid}/{PAGE_INDEX}/{token_for(fresh['secret'], self.rid)}")[0], 200)

    def test_serve_in_the_foreground_prints_its_address_stays_up_and_ends_on_stop(self):
        """Adversarial where: --serve without --detach returns at once (the
        service would die with the command), prints no address, or ignores --stop."""
        port = self.start_port(2)
        proc = subprocess.Popen([sys.executable, str(COMPASS), "review", "--serve", "--port", str(port)], cwd=self.tmp,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
        self.addCleanup(runtmp.end_trees, proc)
        lines = queue.Queue()
        threading.Thread(target=lambda: [lines.put(line) for line in proc.stdout], daemon=True).start()
        seen = ""
        deadline = time.monotonic() + 15
        while f"http://127.0.0.1:{port}" not in seen and time.monotonic() < deadline:
            try:
                seen += lines.get(timeout=0.5)
            except queue.Empty:
                pass
        self.assertIn(f"http://127.0.0.1:{port}", seen)
        self.assertIsNone(proc.poll(), "the foreground service returned")
        secret = self.secret()
        self.assertEqual(http_request(port, "GET", f"/r/{self.rid}/{PAGE_INDEX}/{token_for(secret, self.rid)}")[0], 200)
        self.assertEqual(self.command("--serve", "--stop", timeout=30).returncode, 0)
        self.assertEqual(proc.wait(timeout=10), 0)

    def test_flags_that_do_not_belong_together_exit_1_name_the_serve_usage_and_start_nothing(self):
        """Adversarial where: --detach, --stop or --port outside --serve is
        ignored, --stop together with --detach starts and stops at once, a file
        or --wait is mixed into a service run, or no .compass vault is found and
        the service starts anyway."""
        port = self.start_port(1)
        rows = [("--detach alone", ["--detach"]), ("--stop alone", ["--stop"]), ("--port alone", ["--port", str(port)]),
                ("stop with detach", ["--serve", "--stop", "--detach"]),
                ("serve with a file", ["--serve", "--detach", "--port", str(port), str(self.doc)]),
                ("serve with wait", ["--serve", "--detach", "--wait", self.rid]),
                ("a port that is not a number", ["--serve", "--detach", "--port", "x"]),
                ("a port out of range", ["--serve", "--detach", "--port", "70000"])]
        for name, args in rows:
            with self.subTest(name):
                result = self.command(*args, timeout=30)
                self.assertEqual(result.returncode, 1, (result.stdout, result.stderr))
                self.assertIn("compass review --serve", result.stderr)
        self.assertFalse(port_open(port))
        self.assertFalse(self.serve_json.exists())
        nowhere = self.base / "novault"
        nowhere.mkdir()
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        result = subprocess.run([sys.executable, str(COMPASS), "review", "--serve", "--detach", "--port", str(port)],
                                cwd=nowhere, env=env, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 1, ("no vault", result.stdout, result.stderr))
        self.assertFalse(port_open(port), "a service started with no vault")
