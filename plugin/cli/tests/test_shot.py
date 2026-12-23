"""Tests for `compass shot` against a fake DevTools endpoint.

No real browser starts: `FakeBrowser` answers the HTTP endpoints and the
WebSocket commands a screenshot needs, and a fake launch function starts one
on the port the code picked. Process lookups are replaced by a dictionary so
liveness, termination and replacement are decided by the test.
"""

import base64
import errno
import hashlib
import json
import os
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cdplib  # noqa: E402
from compassapi import shot as shotapi  # noqa: E402
import launchguard  # noqa: E402
import shotlib  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\nfake-image"
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class FakeBrowser:
    """A DevTools endpoint on one port: `/json/version`, `/json/list`,
    `PUT /json/new` and a WebSocket per target. Every command is appended
    to `calls` as `(method, params)`."""

    def __init__(self, port=0, pages=1, on_close=None):
        self.calls = []
        self.opened = []
        self.pages = [{"id": f"page{n}", "type": "page"} for n in range(pages)]
        self.page_height = 2500
        self.loading_polls = 0
        self.navigate_seconds = 0
        self.drop_next_socket = False
        self.reply_text = None
        self.on_close = on_close
        self.active = 0
        self.max_active = 0
        self.guard = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send_json(self, body):
                data = json.dumps(body).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def put_request(self):
                if self.path.startswith("/json/new"):
                    page = {"id": f"new{len(outer.pages)}", "type": "page"}
                    outer.pages.append(page)
                    outer.opened.append(self.path)
                    self._send_json(outer.describe(page))
                else:
                    self.send_error(404)

            def get_request(self):
                if self.headers.get("Upgrade", "").lower() == "websocket":
                    outer.serve_socket(self)
                elif self.path == "/json/version":
                    self._send_json({
                        "Browser": "Chrome/fake",
                        "webSocketDebuggerUrl":
                            f"ws://127.0.0.1:{outer.port}/devtools/browser/b"})
                elif self.path == "/json/list":
                    self._send_json(
                        [outer.describe(page) for page in outer.pages])
                else:
                    self.send_error(404)

        Handler.do_PUT = Handler.put_request
        Handler.do_GET = Handler.get_request
        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.pid = None
        self.running = True

    def describe(self, page):
        return {**page, "webSocketDebuggerUrl":
                f"ws://127.0.0.1:{self.port}/devtools/page/{page['id']}"}

    def shutdown(self):
        if self.running:
            self.running = False
            self.server.shutdown()
            self.server.server_close()

    # server side of the WebSocket protocol

    def _read(self, handler, count):
        data = b""
        while len(data) < count:
            chunk = handler.rfile.read(count - len(data))
            if not chunk:
                raise EOFError
            data += chunk
        return data

    def _read_frame(self, handler):
        first, second = self._read(handler, 2)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._read(handler, 2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._read(handler, 8))[0]
        mask = self._read(handler, 4)
        body = self._read(handler, length)
        return bytes(b ^ mask[i % 4] for i, b in enumerate(body))

    def _text_frame(self, text):
        body = text.encode("utf-8")
        return bytes([0x81, len(body)]) + body

    def _send(self, handler, message):
        body = json.dumps(message).encode("utf-8")
        if len(body) < 126:
            header = bytes([0x81, len(body)])
        else:
            header = bytes([0x81, 126]) + struct.pack(">H", len(body))
        handler.wfile.write(header + body)
        handler.wfile.flush()

    def serve_socket(self, handler):
        accept = base64.b64encode(hashlib.sha1(
            (handler.headers["Sec-WebSocket-Key"] + GUID).encode("ascii")
        ).digest()).decode("ascii")
        handler.send_response(101)
        handler.send_header("Upgrade", "websocket")
        handler.send_header("Connection", "Upgrade")
        handler.send_header("Sec-WebSocket-Accept", accept)
        handler.end_headers()
        with self.guard:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if self.drop_next_socket:
                self.drop_next_socket = False
                return
            polls = 0
            while True:
                request = json.loads(self._read_frame(handler).decode("utf-8"))
                method, params = request["method"], request["params"]
                self.calls.append((method, params))
                if self.reply_text is not None:
                    handler.wfile.write(self._text_frame(self.reply_text))
                    handler.wfile.flush()
                    continue
                if method == "Page.navigate" and params["url"] == "http://":
                    self._send(handler, {"id": request["id"], "error": {
                        "message": "Cannot navigate to invalid URL"}})
                    continue
                if method == "Page.navigate":
                    self._send(handler, {"method": "Page.frameNavigated",
                                         "params": {}})
                    time.sleep(self.navigate_seconds)
                    if "bad.invalid" in params["url"]:
                        result = {"errorText": "net::ERR_NAME_NOT_RESOLVED"}
                    else:
                        result = {"frameId": "f"}
                elif method == "Runtime.evaluate":
                    polls += 1
                    state = ("loading" if polls <= self.loading_polls
                             else "complete")
                    result = {"result": {"type": "string", "value": state}}
                elif method == "Page.getLayoutMetrics":
                    result = {"cssContentSize": {
                        "width": 1400, "height": self.page_height}}
                elif method == "Page.captureScreenshot":
                    result = {"data": base64.b64encode(PNG).decode("ascii")}
                elif method == "Browser.close":
                    if self.on_close:
                        self.on_close(self)
                    result = {}
                elif method == "Emulation.setDeviceMetricsOverride":
                    result = {}
                else:
                    self._send(handler, {"id": request["id"], "error": {
                        "message": "unknown " + method}})
                    continue
                self._send(handler, {"id": request["id"], "result": result})
        except (EOFError, OSError):
            pass
        finally:
            with self.guard:
                self.active -= 1
            handler.close_connection = True

    def list_methods(self):
        return [method for method, _ in self.calls]

    def list_params(self, method):
        return [params for name, params in self.calls if name == method]


class World:
    """A state folder, a process table and the fake browsers the code
    starts through `launch`."""

    def __init__(self, root):
        self.root = root
        self.procs = {}
        self.terminated = []
        self.forced = []
        self.stubborn = None
        self.browsers = []
        self.launches = []
        self.port_files_seen = []
        self.next_pid = 4100

    def launch(self, executable, profile):
        pid = self.next_pid
        self.next_pid += 4
        self.port_files_seen.append(
            (Path(profile) / shotlib.PORT_FILE).exists())
        browser = FakeBrowser(0, on_close=self._handle_close)
        self.launches.append((str(executable), browser.port, str(profile)))
        Path(profile).mkdir(parents=True, exist_ok=True)
        (Path(profile) / shotlib.PORT_FILE).write_text(
            f"{browser.port}\n/devtools/browser/b\n", encoding="utf-8")
        browser.pid = pid
        self.browsers.append(browser)
        self.procs[pid] = "chrome.exe"
        return pid

    def _handle_close(self, browser):
        self.procs.pop(browser.pid, None)

    def take_shot(self, target="http://localhost/page", out=None, **options):
        out = out or self.root / "out.png"
        return shotlib.take_shot(target, out, root=self.root,
                                 launch=self.launch,
                                 executable=Path("fake-chrome"), **options)

    def read_state(self):
        return shotlib.read_state(self.root)


@pytest.fixture
def world(tmp_path, monkeypatch):
    place = World(tmp_path / "home")
    monkeypatch.setattr(shotlib, "read_process_name",
                        lambda pid: place.procs.get(pid))

    def read_command_line(pid):
        if pid not in place.procs:
            return None
        profile = place.root / "shot-profile"
        return f"{place.procs[pid]} --user-data-dir={profile}"

    def terminate(pid, force=False):
        place.terminated.append(pid)
        place.forced.append(force)
        if not place.stubborn or (force and place.stubborn == "soft"):
            place.procs.pop(pid, None)

    monkeypatch.setattr(shotlib, "read_command_line", read_command_line)
    monkeypatch.setattr(shotlib, "terminate", terminate)
    yield place
    for browser in place.browsers:
        browser.shutdown()


def test_first_call_starts_one_browser_and_writes_the_png(world):
    result = world.take_shot(width=800, height=600, wait_ms=0)
    assert result["started"] is True
    assert Path(result["out"]).read_bytes() == PNG
    assert len(world.launches) == 1
    _, port, profile = world.launches[0]
    assert Path(profile) == world.root / "shot-profile"
    state = world.read_state()
    assert state["port"] == port and state["pid"] == result["pid"]
    assert state["tab"] == "page0"
    browser = world.browsers[0]
    assert browser.list_methods() == [
        "Emulation.setDeviceMetricsOverride", "Page.navigate",
        "Runtime.evaluate", "Page.captureScreenshot"]
    assert browser.list_params("Emulation.setDeviceMetricsOverride")[0] == {
        "width": 800, "height": 600, "deviceScaleFactor": 1, "mobile": False}
    assert browser.list_params("Page.navigate")[0] == {
        "url": "http://localhost/page"}


def test_second_call_reuses_the_same_browser_and_tab(world):
    first = world.take_shot()
    second = world.take_shot(target="http://localhost/other")
    assert second["started"] is False
    assert second["pid"] == first["pid"] and second["port"] == first["port"]
    assert len(world.launches) == 1
    urls = [p["url"] for p in world.browsers[0].list_params("Page.navigate")]
    assert urls == ["http://localhost/page", "http://localhost/other"]
    assert world.browsers[0].opened == []


def test_a_dead_process_is_replaced_by_a_new_browser(world):
    first = world.take_shot()
    world.procs.pop(first["pid"])
    second = world.take_shot()
    assert second["started"] is True
    assert second["pid"] != first["pid"]
    assert len(world.launches) == 2
    assert world.read_state()["pid"] == second["pid"]


def test_a_silent_port_ends_the_old_browser_and_starts_a_new_one(world):
    first = world.take_shot()
    world.browsers[0].shutdown()
    second = world.take_shot()
    assert second["started"] is True
    assert world.terminated == [first["pid"]]
    assert world.read_state()["port"] == second["port"]


def test_a_silent_port_leaves_a_process_that_is_not_a_browser_alone(world):
    first = world.take_shot()
    world.procs[first["pid"]] = "notepad.exe"
    world.browsers[0].shutdown()
    second = world.take_shot()
    assert second["started"] is True
    assert world.terminated == []


def test_a_damaged_state_file_is_replaced(world):
    world.root.mkdir(parents=True)
    shotlib.get_state_path(world.root).write_text(
        "{not json", encoding="utf-8")
    assert world.take_shot()["started"] is True


def test_a_state_file_missing_the_pid_counts_as_no_record(world):
    world.root.mkdir(parents=True)
    shotlib.get_state_path(world.root).write_text(
        json.dumps({"port": 9999}), encoding="utf-8")
    assert shotlib.read_state(world.root) is None
    assert world.take_shot()["started"] is True


def test_a_browser_that_dies_during_the_capture_is_replaced_once(world):
    world.take_shot()
    world.browsers[0].drop_next_socket = True
    result = world.take_shot()
    assert result["started"] is True
    assert len(world.launches) == 2
    assert Path(result["out"]).read_bytes() == PNG


def test_a_failure_after_a_fresh_start_is_reported_not_retried(world):
    def launch_and_break(executable, profile):
        pid = world.launch(executable, profile)
        world.browsers[-1].drop_next_socket = True
        return pid

    with pytest.raises(cdplib.CdpError):
        shotlib.take_shot("http://localhost/", world.root / "o.png",
                          root=world.root, launch=launch_and_break,
                          executable=Path("fake-chrome"))
    assert len(world.launches) == 1


def test_full_page_clips_to_the_content_height(world):
    world.take_shot(full_page=True, height=900)
    params = world.browsers[0].list_params("Page.captureScreenshot")[0]
    assert params["captureBeyondViewport"] is True
    assert params["clip"] == {"x": 0, "y": 0, "width": 1400, "scale": 1,
                              "height": 2500}


def test_full_page_height_is_capped(world):
    world.take_shot()
    world.browsers[0].page_height = 90000
    world.take_shot(full_page=True)
    captures = world.browsers[0].list_params("Page.captureScreenshot")
    assert captures[-1]["clip"]["height"] == shotlib.MAX_PAGE_HEIGHT


def test_full_page_never_clips_below_the_viewport(world):
    world.take_shot()
    world.browsers[0].page_height = 100
    world.take_shot(full_page=True, height=900)
    clip = world.browsers[0].list_params("Page.captureScreenshot")[-1]["clip"]
    assert clip["height"] == 900


def test_a_plain_shot_sends_no_clip(world):
    world.take_shot()
    params = world.browsers[0].list_params("Page.captureScreenshot")[0]
    assert "clip" not in params


def test_the_shot_waits_until_the_page_is_complete(world):
    world.take_shot()
    world.browsers[0].loading_polls = 3
    world.take_shot()
    evaluations = world.browsers[0].list_methods().count("Runtime.evaluate")
    assert evaluations == 1 + 4


def test_wait_ms_pauses_before_the_capture(world):
    world.take_shot(wait_ms=0)
    started = time.time()
    world.take_shot(wait_ms=400)
    assert time.time() - started >= 0.4


def test_a_navigation_error_names_the_url_and_writes_nothing(world):
    out = world.root / "bad.png"
    with pytest.raises(shotlib.ShotError) as caught:
        world.take_shot(target="http://bad.invalid/", out=out)
    assert "bad.invalid" in str(caught.value)
    assert "ERR_NAME_NOT_RESOLVED" in str(caught.value)
    assert not out.exists()


def test_a_browser_with_no_page_gets_one_blank_tab(world):
    world.take_shot()
    world.browsers[0].pages.clear()
    world.take_shot()
    assert world.browsers[0].opened == ["/json/new?about:blank"]
    assert world.read_state()["tab"] == "new0"


def test_the_recorded_tab_is_preferred_over_the_first_page(world):
    world.take_shot()
    browser = world.browsers[0]
    browser.pages.append({"id": "other", "type": "page"})
    browser.pages.insert(0, {"id": "first", "type": "page"})
    shotlib.write_state(world.root, {**world.read_state(), "tab": "other"})
    world.take_shot()
    assert world.read_state()["tab"] == "other"


def test_non_page_targets_are_never_picked(world):
    world.take_shot()
    browser = world.browsers[0]
    browser.pages[:] = [{"id": "worker", "type": "service_worker"}]
    world.take_shot()
    assert world.read_state()["tab"] == "new1"


def test_two_calls_at_once_take_turns(world):
    world.take_shot()
    browser = world.browsers[0]
    browser.navigate_seconds = 0.3
    errors = []

    def call(name):
        try:
            world.take_shot(out=world.root / name)
        except Exception as error:  # pragma: no cover - reported below
            errors.append(error)

    threads = [threading.Thread(target=call, args=(f"{n}.png",))
               for n in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert browser.max_active == 1
    assert len(world.launches) == 1
    assert all((world.root / f"{n}.png").read_bytes() == PNG
               for n in range(3))


def test_the_lock_gives_up_after_its_timeout(tmp_path):
    path = tmp_path / "shot.lock"
    with shotlib.FileLock(path):
        with pytest.raises(shotlib.ShotError) as caught:
            with shotlib.FileLock(path, timeout=0.3):
                pass
    assert "shot.lock" in str(caught.value)
    with shotlib.FileLock(path, timeout=0.3):
        pass


def test_stop_closes_the_browser_and_clears_the_record(world):
    result = world.take_shot()
    assert shotlib.stop(world.root) == result["pid"]
    assert "Browser.close" in world.browsers[0].list_methods()
    assert world.read_state() is None
    assert world.terminated == []


def test_stop_without_a_browser_reports_none(world):
    assert shotlib.stop(world.root) is None


def test_stop_ends_a_browser_that_ignores_the_close_command(
        world, monkeypatch):
    result = world.take_shot()
    world.browsers[0].on_close = lambda browser: None
    monkeypatch.setattr(shotlib, "STOP_TIMEOUT", 0.3)
    assert shotlib.stop(world.root) == result["pid"]
    assert world.terminated == [result["pid"]]
    assert world.read_state() is None


def test_stop_forgets_a_browser_whose_port_is_silent(world):
    result = world.take_shot()
    world.browsers[0].shutdown()
    world.procs.pop(result["pid"])
    assert shotlib.stop(world.root) is None
    assert world.read_state() is None


def test_a_call_after_stop_starts_a_new_browser(world):
    world.take_shot()
    shotlib.stop(world.root)
    assert world.take_shot()["started"] is True
    assert len(world.launches) == 2


# ----- CDP client

def test_socket_skips_events_and_returns_the_result(world):
    world.take_shot()
    link = cdplib.Socket(world.browsers[0].describe(
        world.browsers[0].pages[0])["webSocketDebuggerUrl"])
    try:
        assert link.call("Page.navigate", {"url": "http://localhost/"}) == {
            "frameId": "f"}
    finally:
        link.close()


def test_socket_raises_when_the_browser_answers_with_an_error(world):
    world.take_shot()
    link = cdplib.Socket(world.browsers[0].describe(
        world.browsers[0].pages[0])["webSocketDebuggerUrl"])
    try:
        with pytest.raises(cdplib.CdpError) as caught:
            link.call("Nonsense.method")
        assert "Nonsense.method" in str(caught.value)
    finally:
        link.close()


def test_http_json_raises_on_a_missing_path(world):
    world.take_shot()
    with pytest.raises(cdplib.CdpError):
        cdplib.fetch_json(world.browsers[0].port, "/json/absent")


def test_an_unreadable_answer_is_a_cdp_error(world):
    world.take_shot()
    browser = world.browsers[0]
    original = browser.server.RequestHandlerClass.get_request

    def answer_garbage(handler):
        if handler.path == "/json/list":
            handler.send_response(200)
            handler.send_header("Content-Length", "5")
            handler.end_headers()
            handler.wfile.write(b"<html")
        else:
            original(handler)

    browser.server.RequestHandlerClass.do_GET = answer_garbage
    with pytest.raises(cdplib.CdpError) as caught:
        cdplib.fetch_json(browser.port, "/json/list")
    assert "unreadable" in str(caught.value)


def test_a_refused_handshake_is_a_cdp_error():
    class Refuse(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def get_request(self):
            self.send_error(404)

    Refuse.do_GET = Refuse.get_request
    server = ThreadingHTTPServer(("127.0.0.1", 0), Refuse)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(cdplib.CdpError):
            cdplib.Socket(
                f"ws://127.0.0.1:{server.server_address[1]}/devtools/x")
    finally:
        server.shutdown()
        server.server_close()


def test_an_unreachable_target_is_a_cdp_error():
    holder = FakeBrowser()
    port = holder.port
    holder.shutdown()
    with pytest.raises(cdplib.CdpError):
        cdplib.Socket(f"ws://127.0.0.1:{port}/devtools/page/x")


def test_a_lock_error_that_is_not_contention_fails_at_once(
        tmp_path, monkeypatch):
    def refuse(self):
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(shotlib.FileLock, "_try", refuse)
    started = time.time()
    with pytest.raises(shotlib.ShotError) as caught:
        with shotlib.FileLock(tmp_path / "shot.lock", timeout=30):
            pass
    assert time.time() - started < 5
    assert "disk full" in str(caught.value)


# ----- review findings

def test_a_refused_command_leaves_the_healthy_browser_running(world):
    first = world.take_shot()
    with pytest.raises(cdplib.CdpCommandError) as caught:
        world.take_shot(target="http://")
    assert "invalid URL" in str(caught.value)
    assert world.terminated == []
    assert len(world.launches) == 1
    again = world.take_shot()
    assert again["started"] is False and again["pid"] == first["pid"]


def test_a_refused_command_after_a_launch_block_still_names_the_url(
        world, monkeypatch):
    world.take_shot()
    monkeypatch.setenv("COMPASS_NO_LAUNCH", str(world.root / "l.txt"))
    with pytest.raises(cdplib.CdpCommandError):
        shotlib.take_shot("http://", world.root / "o.png", root=world.root)
    assert world.terminated == []


def test_stop_does_not_close_a_browser_when_the_recorded_pid_is_gone(world):
    result = world.take_shot()
    world.procs.pop(result["pid"])
    assert shotlib.stop(world.root) is None
    assert "Browser.close" not in world.browsers[0].list_methods()
    assert world.read_state() is None


def test_stop_leaves_a_reused_pid_and_its_port_alone(world):
    result = world.take_shot()
    world.procs[result["pid"]] = "python.exe"
    assert shotlib.stop(world.root) is None
    assert "Browser.close" not in world.browsers[0].list_methods()
    assert world.terminated == []


def test_a_reused_pid_with_a_live_port_is_not_taken_for_the_browser(world):
    first = world.take_shot()
    world.procs[first["pid"]] = "python.exe"
    second = world.take_shot()
    assert second["started"] is True and second["pid"] != first["pid"]
    assert world.terminated == []
    assert "Browser.close" not in world.browsers[0].list_methods()


def test_a_port_the_profile_does_not_name_is_not_taken_for_the_browser(world):
    first = world.take_shot()
    port_file = world.root / "shot-profile" / shotlib.PORT_FILE
    port_file.write_text("1\n/devtools/browser/x\n", encoding="utf-8")
    second = world.take_shot()
    assert second["started"] is True
    assert world.terminated == [first["pid"]]


def test_a_helper_program_holding_the_pid_is_never_ended(world):
    first = world.take_shot()
    world.procs[first["pid"]] = "chromedriver.exe"
    world.browsers[0].shutdown()
    world.take_shot()
    assert world.terminated == []


def test_a_browser_image_without_our_profile_is_never_ended(
        world, monkeypatch):
    first = world.take_shot()
    world.browsers[0].shutdown()
    monkeypatch.setattr(shotlib, "read_command_line",
                        lambda pid: "chrome.exe --user-data-dir=C:/other")
    world.take_shot()
    assert world.terminated == []
    assert first["pid"] in world.procs


def test_a_process_that_ignores_the_first_request_is_forced(
        world, monkeypatch):
    first = world.take_shot()
    world.browsers[0].shutdown()
    world.stubborn = "soft"
    monkeypatch.setattr(shotlib, "STOP_TIMEOUT", 0.3)
    second = world.take_shot()
    assert second["started"] is True
    assert world.terminated == [first["pid"]] * 2
    assert world.forced == [False, True]


def test_a_process_that_will_not_exit_keeps_its_record_and_blocks_a_restart(
        world, monkeypatch):
    first = world.take_shot()
    world.browsers[0].shutdown()
    world.stubborn = "always"
    monkeypatch.setattr(shotlib, "STOP_TIMEOUT", 0.3)
    with pytest.raises(shotlib.ShotError) as caught:
        world.take_shot()
    assert "did not exit" in str(caught.value)
    assert len(world.launches) == 1
    assert world.read_state()["pid"] == first["pid"]


def test_stop_reports_failure_and_keeps_the_record_when_the_process_stays(
        world, monkeypatch):
    first = world.take_shot()
    world.browsers[0].on_close = lambda browser: None
    world.stubborn = "always"
    monkeypatch.setattr(shotlib, "STOP_TIMEOUT", 0.3)
    with pytest.raises(shotlib.ShotError):
        shotlib.stop(world.root)
    assert world.read_state()["pid"] == first["pid"]


def test_a_state_file_that_cannot_be_written_does_not_end_a_healthy_browser(
        world, monkeypatch):
    first = world.take_shot()
    world.browsers[0].pages[:] = [{"id": "fresh", "type": "page"}]

    def refuse_write(root, state):
        raise PermissionError("held by another program")

    monkeypatch.setattr(shotlib, "write_state", refuse_write)
    second = world.take_shot()
    assert second["started"] is False and second["pid"] == first["pid"]
    assert world.terminated == []
    assert Path(second["out"]).read_bytes() == PNG


def test_a_lookup_failure_during_start_is_not_read_as_an_exit(
        world, monkeypatch):
    real = shotlib.read_process_name
    failures = iter([True, True, False])

    def flaky(pid):
        if next(failures, False):
            raise shotlib.LookupFailed("ps could not run")
        return real(pid)

    monkeypatch.setattr(shotlib, "read_process_name", flaky)
    assert world.take_shot()["started"] is True
    assert world.terminated == []


def test_a_failed_lookup_is_not_read_as_a_gone_process(monkeypatch):
    def broken(pid):
        raise shotlib.LookupFailed("ps could not run")

    monkeypatch.setattr(shotlib, "read_process_name", broken)
    assert shotlib.wait_gone(1, 0.3) is False


def test_a_process_table_that_cannot_run_raises_instead_of_none(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("ps")

    monkeypatch.setattr(shotlib.subprocess, "run", missing)
    with pytest.raises(shotlib.LookupFailed):
        shotlib.read_process_name(os.getpid())


class Done:
    def __init__(self, returncode, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def test_tasklist_output_is_a_name_or_a_confirmed_absence():
    row = '"Chrome.exe","123","Console","1","50,000 K"\n'
    assert shotlib.parse_tasklist(Done(0, row)) == "chrome.exe"
    assert shotlib.parse_tasklist(
        Done(0, "INFO: No tasks are running which match.\n")) is None
    assert shotlib.parse_tasklist(Done(0, "")) is None
    with pytest.raises(shotlib.LookupFailed):
        shotlib.parse_tasklist(Done(1, "", "access denied"))


def test_ps_output_is_a_name_or_a_confirmed_absence():
    assert shotlib.parse_ps(Done(0, "/opt/google/chrome/chrome\n")) == "chrome"
    assert shotlib.parse_ps(Done(1, "")) is None
    with pytest.raises(shotlib.LookupFailed):
        shotlib.parse_ps(Done(127, "", "not found"))
    with pytest.raises(shotlib.LookupFailed):
        shotlib.parse_ps(Done(1, "garbled", ""))


@pytest.mark.parametrize("text", ["not json", "null", "[1, 2]", '"text"'])
def test_a_reply_that_is_not_a_devtools_message_is_a_transport_error(
        world, text):
    world.take_shot()
    browser = world.browsers[0]
    browser.reply_text = text
    link = cdplib.Socket(browser.describe(
        browser.pages[0])["webSocketDebuggerUrl"])
    try:
        with pytest.raises(cdplib.CdpTransportError):
            link.call("Page.navigate", {"url": "http://x/"})
    finally:
        link.close()


def test_a_non_object_result_is_a_transport_error(world):
    world.take_shot()
    browser = world.browsers[0]
    browser.reply_text = '{"id": 1, "result": [1]}'
    link = cdplib.Socket(browser.describe(
        browser.pages[0])["webSocketDebuggerUrl"])
    try:
        with pytest.raises(cdplib.CdpTransportError):
            link.call("Page.navigate", {"url": "http://x/"})
    finally:
        link.close()


def test_a_replaced_browser_that_speaks_nonsense_is_replaced_once(world):
    world.take_shot()
    world.browsers[0].reply_text = "not json"
    result = world.take_shot()
    assert result["started"] is True
    assert len(world.launches) == 2


@pytest.mark.parametrize("url", [
    "ws://127.0.0.1:abc/devtools/page/x",
    "ws://127.0.0.1:99999999/devtools/page/x",
    "ws://nohost/devtools/page/x",
    "ws://[::1/devtools/page/x",
    "not a url",
    "",
])
def test_a_malformed_devtools_address_is_a_transport_error(url):
    with pytest.raises(cdplib.CdpTransportError):
        cdplib.Socket(url)


def test_stop_survives_a_malformed_browser_address(world, monkeypatch):
    result = world.take_shot()
    monkeypatch.setattr(shotlib, "read_version", lambda port: {
        "Browser": "Chrome", "webSocketDebuggerUrl": "ws://127.0.0.1:abc/x"})
    world.procs[result["pid"]] = "chrome.exe"
    assert shotlib.stop(world.root) == result["pid"]
    assert world.read_state() is None


def test_chrome_in_the_per_user_folder_is_found(tmp_path, monkeypatch):
    chrome = tmp_path / "Google" / "Chrome" / "Application" / "chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.write_bytes(b"")
    monkeypatch.delenv("COMPASS_SHOT_BROWSER", raising=False)
    monkeypatch.setattr(shotlib.shutil, "which", lambda name: None)
    monkeypatch.setattr(shotlib, "WINDOWS_BROWSERS", ())
    monkeypatch.setattr(shotlib, "MACOS_BROWSERS", ())
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert shotlib.find_executable() == chrome


def test_edge_in_the_per_user_folder_is_found(tmp_path, monkeypatch):
    edge = tmp_path / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    edge.parent.mkdir(parents=True)
    edge.write_bytes(b"")
    monkeypatch.delenv("COMPASS_SHOT_BROWSER", raising=False)
    monkeypatch.setattr(shotlib.shutil, "which", lambda name: None)
    monkeypatch.setattr(shotlib, "WINDOWS_BROWSERS", ())
    monkeypatch.setattr(shotlib, "MACOS_BROWSERS", ())
    monkeypatch.delenv("PROGRAMFILES", raising=False)
    monkeypatch.delenv("PROGRAMFILES(X86)", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert shotlib.find_executable() == edge


def test_a_macos_app_bundle_is_found(tmp_path, monkeypatch):
    bundle = tmp_path / "Chrome.app" / "Contents" / "MacOS" / "Google Chrome"
    bundle.parent.mkdir(parents=True)
    bundle.write_bytes(b"")
    monkeypatch.delenv("COMPASS_SHOT_BROWSER", raising=False)
    monkeypatch.setattr(shotlib.shutil, "which", lambda name: None)
    monkeypatch.setattr(shotlib, "WINDOWS_BROWSERS", ())
    monkeypatch.setattr(shotlib, "MACOS_BROWSERS", (str(bundle),))
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        monkeypatch.delenv(variable, raising=False)
    assert shotlib.find_executable() == bundle


# ----- processes, browsers, ports

def test_process_name_finds_this_process_and_misses_a_finished_one():
    assert shotlib.read_process_name(os.getpid())
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    assert shotlib.read_process_name(child.pid) is None


def test_browser_names_are_recognised():
    assert shotlib.is_browser_name("chrome.exe")
    assert shotlib.is_browser_name("msedge.exe")
    assert shotlib.is_browser_name("google chrome")
    assert not shotlib.is_browser_name("chromedriver.exe")
    assert not shotlib.is_browser_name("chrome_crashpad_handler.exe")
    assert not shotlib.is_browser_name("chromedriver")
    assert not shotlib.is_browser_name("python.exe")
    assert not shotlib.is_browser_name(None)


def test_the_port_comes_from_the_file_the_browser_writes(tmp_path):
    (tmp_path / shotlib.PORT_FILE).write_text(
        "40123\n/devtools/browser/abc\n", encoding="utf-8")
    assert shotlib.read_port_file(tmp_path) == 40123


@pytest.mark.parametrize("text", ["", "\n", "not a port\n", "0\n", "-5\n"])
def test_a_port_file_without_a_usable_port_reads_as_none(tmp_path, text):
    (tmp_path / shotlib.PORT_FILE).write_text(text, encoding="utf-8")
    assert shotlib.read_port_file(tmp_path) is None


def test_a_missing_port_file_reads_as_none(tmp_path):
    assert shotlib.read_port_file(tmp_path) is None


def test_a_port_file_left_by_a_former_browser_is_not_used(world):
    profile = world.root / "shot-profile"
    profile.mkdir(parents=True)
    (profile / shotlib.PORT_FILE).write_text(
        "1\n/devtools/browser/old\n", encoding="utf-8")
    result = world.take_shot()
    assert world.port_files_seen == [False]
    assert result["port"] == world.browsers[0].port != 1


def test_the_recorded_port_is_the_one_the_browser_chose(world):
    result = world.take_shot()
    assert result["port"] == world.browsers[0].port
    assert world.read_state()["port"] == result["port"]


def test_a_browser_that_exits_before_listening_is_reported(world):
    def launch_and_die(executable, profile):
        return world.next_pid

    with pytest.raises(shotlib.ShotError) as caught:
        shotlib.take_shot("http://localhost/", world.root / "o.png",
                          root=world.root, launch=launch_and_die,
                          executable=Path("fake-chrome"))
    assert "exited before it listened" in str(caught.value)
    assert world.read_state() is None


def test_a_browser_that_never_listens_is_ended_after_the_timeout(
        world, monkeypatch):
    monkeypatch.setattr(shotlib, "START_TIMEOUT", 0.5)

    def launch_and_stay_silent(executable, profile):
        world.procs[world.next_pid] = "chrome.exe"
        return world.next_pid

    with pytest.raises(shotlib.ShotError) as caught:
        shotlib.take_shot("http://localhost/", world.root / "o.png",
                          root=world.root, launch=launch_and_stay_silent,
                          executable=Path("fake-chrome"))
    assert "did not start listening" in str(caught.value)
    assert world.terminated == [world.next_pid]
    assert world.read_state() is None


def test_the_browser_named_by_the_environment_wins(tmp_path, monkeypatch):
    fake = tmp_path / "chrome.exe"
    fake.write_bytes(b"")
    monkeypatch.setenv("COMPASS_SHOT_BROWSER", str(fake))
    assert shotlib.find_executable() == fake


def test_an_environment_browser_that_is_not_a_file_is_an_error(
        tmp_path, monkeypatch):
    monkeypatch.setenv("COMPASS_SHOT_BROWSER", str(tmp_path / "absent.exe"))
    with pytest.raises(shotlib.ShotError):
        shotlib.find_executable()


def test_no_browser_anywhere_is_an_error_naming_the_variable(monkeypatch):
    monkeypatch.delenv("COMPASS_SHOT_BROWSER", raising=False)
    monkeypatch.setattr(shotlib.shutil, "which", lambda name: None)
    monkeypatch.setattr(shotlib, "install_candidates", lambda: [])
    with pytest.raises(shotlib.ShotError) as caught:
        shotlib.find_executable()
    assert "COMPASS_SHOT_BROWSER" in str(caught.value)


def allow_launches(monkeypatch):
    """Turn the launch guard off for a test that stands its own `Popen` under
    the launch."""
    monkeypatch.setattr(launchguard, "blocked", lambda what: False)


def test_the_browser_starts_headless_with_its_own_profile(
        tmp_path, monkeypatch):
    allow_launches(monkeypatch)
    started = []

    class FakeProcess:
        pid = 777

    def record_popen(command, **options):
        started.append((command, options))
        return FakeProcess()

    monkeypatch.setattr(shotlib.subprocess, "Popen", record_popen)
    pid = shotlib.spawn_browser(Path("chrome.exe"), tmp_path / "profile")
    assert pid == 777
    command, options = started[0]
    assert "--headless=new" in command
    assert "--remote-debugging-port=0" in command
    assert f"--user-data-dir={tmp_path / 'profile'}" in command
    assert not any(arg.startswith("--headless") and arg != "--headless=new"
                   for arg in command)
    assert options["stdout"] is subprocess.DEVNULL
    assert (tmp_path / "profile").is_dir()


def test_starting_the_browser_clears_the_port_file_of_a_former_one(
        tmp_path, monkeypatch):
    allow_launches(monkeypatch)
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / shotlib.PORT_FILE).write_text("1\n", encoding="utf-8")

    class FakeProcess:
        pid = 5

    monkeypatch.setattr(shotlib.subprocess, "Popen",
                        lambda command, **options: FakeProcess())
    shotlib.spawn_browser(Path("chrome.exe"), profile)
    assert not (profile / shotlib.PORT_FILE).exists()


def test_a_browser_that_cannot_be_started_is_a_shot_error(
        tmp_path, monkeypatch):
    allow_launches(monkeypatch)

    def refuse_popen(*args, **kwargs):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(shotlib.subprocess, "Popen", refuse_popen)
    with pytest.raises(shotlib.ShotError) as caught:
        shotlib.spawn_browser(Path("chrome.exe"), tmp_path / "profile")
    assert "chrome.exe" in str(caught.value)
    assert "Access is denied" in str(caught.value)


def test_a_browser_that_cannot_be_started_exits_the_script_with_one_line(
        tmp_path, monkeypatch, capsys):
    from commands import code

    allow_launches(monkeypatch)
    monkeypatch.setenv("COMPASS_HOME", str(tmp_path / "home"))
    fake = tmp_path / "chrome.exe"
    fake.write_bytes(b"")
    monkeypatch.setenv("COMPASS_SHOT_BROWSER", str(fake))

    def refuse_popen(*args, **kwargs):
        raise FileNotFoundError(2, "not found")

    monkeypatch.setattr(shotlib.subprocess, "Popen", refuse_popen)
    out_png = tmp_path / "a.png"
    exit_code = code.run(["-c", "from compassapi import shot\n"
                          f"shot.take('http://x/', {str(out_png)!r})"])
    err = capsys.readouterr().err
    assert exit_code == 1
    assert err.count("\n") == 1 and "could not start" in err
    assert not err.startswith("compass code: OSError")


def test_the_launch_guard_stops_the_browser_and_records_the_start(
        tmp_path, monkeypatch):
    record = tmp_path / "launches.txt"
    monkeypatch.setenv("COMPASS_NO_LAUNCH", str(record))

    def refuse_popen(*args, **kwargs):
        raise AssertionError("a browser was started")

    monkeypatch.setattr(shotlib.subprocess, "Popen", refuse_popen)
    with pytest.raises(shotlib.LaunchBlocked):
        shotlib.spawn_browser(Path("chrome.exe"), tmp_path / "profile")
    assert "shot headless browser" in record.read_text(encoding="utf-8")
    assert not (tmp_path / "profile").exists()
    assert launchguard.blocked("probe") is True


# ----- the API

@pytest.fixture
def recorded(monkeypatch):
    calls = []

    def record_shot(target, out, **options):
        calls.append((target, out, options))
        return {"out": out, "bytes": 5, "pid": 42, "port": 9333,
                "started": len(calls) == 1}

    monkeypatch.setattr(shotlib, "take_shot", record_shot)
    return calls


def test_a_url_passes_through_with_the_default_size(recorded, tmp_path):
    result = shotapi.take("http://localhost:8770/r/1", tmp_path / "a.png")
    target, written, options = recorded[0]
    assert target == "http://localhost:8770/r/1"
    assert written == tmp_path / "a.png"
    assert options == {"width": 1400, "height": 900, "wait_ms": 300,
                       "full_page": False}
    assert result == shotapi.Shot((tmp_path / "a.png").resolve(), True)


def test_the_second_shot_reports_the_browser_as_reused(recorded, tmp_path):
    first = shotapi.take("http://x/", tmp_path / "a.png")
    second = shotapi.take("http://x/", tmp_path / "b.png")
    assert first.started is True and second.started is False
    assert second.path == (tmp_path / "b.png").resolve()


def test_options_reach_the_shot(recorded, tmp_path):
    shotapi.take("http://x/", tmp_path / "a.png", width=640, height=480,
                    wait_ms=0, full_page=True)
    assert recorded[0][2] == {"width": 640, "height": 480, "wait_ms": 0,
                              "full_page": True}


def test_a_file_path_becomes_a_file_url(recorded, tmp_path):
    page = tmp_path / "deck page.html"
    page.write_text("<p>x</p>", encoding="utf-8")
    shotapi.take(str(page), tmp_path / "a.png")
    assert recorded[0][0] == page.resolve().as_uri()
    assert recorded[0][0].startswith("file:///")


def test_a_missing_file_raises_and_takes_no_shot(recorded, tmp_path):
    with pytest.raises(FileNotFoundError) as caught:
        shotapi.take(tmp_path / "absent.html", tmp_path / "a.png")
    assert "absent.html" in str(caught.value)
    assert recorded == []


@pytest.mark.parametrize("options", [
    {"width": 0}, {"width": -5}, {"width": "wide"}, {"width": 1.5},
    {"width": True}, {"height": 0}, {"height": None}, {"wait_ms": -1},
    {"wait_ms": "300"},
])
def test_a_bad_size_or_wait_raises_before_any_shot(
        options, recorded, tmp_path):
    with pytest.raises(ValueError) as caught:
        shotapi.take("http://x/", tmp_path / "a.png", **options)
    assert next(iter(options)) in str(caught.value)
    assert recorded == []


def test_a_zero_wait_is_allowed(recorded, tmp_path):
    shotapi.take("http://x/", tmp_path / "a.png", wait_ms=0)
    assert recorded[0][2]["wait_ms"] == 0


def test_stop_shot_returns_the_pid_or_none(monkeypatch):
    answers = iter([4242, None])
    monkeypatch.setattr(shotlib, "stop", lambda: next(answers))
    assert shotapi.stop() == 4242
    assert shotapi.stop() is None


def test_a_shot_error_passes_through_the_api(monkeypatch, tmp_path):
    def raise_shot_error(*args, **kwargs):
        raise shotlib.ShotError("no Chrome or Edge found")

    monkeypatch.setattr(shotlib, "take_shot", raise_shot_error)
    with pytest.raises(shotlib.ShotError):
        shotapi.take("http://x/", tmp_path / "a.png")


def test_with_launches_off_the_api_starts_nothing(tmp_path, monkeypatch):
    record = tmp_path / "launches.txt"
    monkeypatch.setenv("COMPASS_NO_LAUNCH", str(record))
    monkeypatch.setenv("COMPASS_HOME", str(tmp_path / "home"))
    fake = tmp_path / "chrome.exe"
    fake.write_bytes(b"")
    monkeypatch.setenv("COMPASS_SHOT_BROWSER", str(fake))

    def refuse_popen(*args, **kwargs):
        raise AssertionError("a browser was started")

    monkeypatch.setattr(shotlib.subprocess, "Popen", refuse_popen)
    out_png = tmp_path / "a.png"
    with pytest.raises(shotlib.LaunchBlocked) as caught:
        shotapi.take("http://x/", out_png)
    assert "COMPASS_NO_LAUNCH" in str(caught.value)
    assert "shot headless browser" in record.read_text(encoding="utf-8")
    assert not out_png.exists()
    assert shotlib.read_state(tmp_path / "home") is None


def test_a_missing_browser_does_not_hide_a_blocked_launch(
        tmp_path, monkeypatch):
    record = tmp_path / "launches.txt"
    monkeypatch.setenv("COMPASS_NO_LAUNCH", str(record))
    monkeypatch.delenv("COMPASS_SHOT_BROWSER", raising=False)
    monkeypatch.setattr(shotlib.shutil, "which", lambda name: None)
    monkeypatch.setattr(shotlib, "install_candidates", lambda: [])
    with pytest.raises(shotlib.LaunchBlocked):
        shotlib.take_shot("http://x/", tmp_path / "a.png",
                          root=tmp_path / "home")
    assert "shot headless browser" in record.read_text(encoding="utf-8")


def test_the_shot_module_is_documented_and_typed():
    module = shotapi
    assert module.__doc__.strip().splitlines()[0]
    for function in (module.take, module.stop):
        assert function.__doc__ and function.__doc__.strip()
        hints = function.__annotations__
        assert "return" in hints, function.__name__
    take_hints = module.take.__annotations__
    assert {"target", "out", "width", "height", "wait_ms", "full_page"} \
        <= set(take_hints)


def test_the_shot_module_imports_with_nothing_else_set_up(tmp_path):
    done = subprocess.run(
        [sys.executable, "-c", "from compassapi import shot; "
         "print(shot.take.__name__, shot.stop.__name__)"],
        cwd=tmp_path, capture_output=True, text=True, timeout=60,
        env={**os.environ, "PYTHONPATH": str(Path(shotlib.__file__).parent)})
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "take stop"
