"""Many people and many pages on a slow folder: pages that wait together, that are
left, stopped or asked for at an address that opens nothing, streams that come
back at once, and files whose reads are stuck half way.

The service runs as a process of the `fault-injection` build, whose routes the
docstring of `test_service_ground.py` describes. `fault-part` opens the path its
`file` names, so a named pipe stands for a file whose next bytes never come.

Adversarial themes: a wait that takes a thread or a place from others; a client
that left and is still served; a page that loads itself again for ever where
nothing will come; two streams for one page; a stuck file that cuts a sound one.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.test_review_machine_faults import (  # noqa: E402
    block,  # noqa: F401  (fixture)
    fault_build,  # noqa: F401  (fixture)
    make_request,
    open_events,
    request_path,
    start_faulty,  # noqa: F401  (fixture)
)
from tests.test_review_serve import token_for  # noqa: E402
from tests.test_review_serve_projects import (  # noqa: E402
    WINDOWS_ONLY,
    proves,
    renames_within,
    template,  # noqa: F401  (fixture)
    wait_until,
    world,  # noqa: F401  (fixture)
)
from tests.test_service_ground import (  # noqa: E402
    MB,
    NO_WINDOW,
    PART,
    ask,
    find_refusal_fault,
    open_part,
    part_path,
    receive,
    send,
    write_tmp,
)
from tests.test_service_ground_slow import CLOCK, NAVIGATION, STREAMS, find_wait  # noqa: E402
from tests.test_service_watch_post import count_resources  # noqa: E402

NODE = shutil.which("node")
PAGE_SECONDS = 10
PAGES = 60
STUCK = 8
REFRESH = re.compile(rb"http-equiv=.?refresh", re.IGNORECASE)


def ask_page(project, name="fault-page.html", seconds=40):
    return send(project.port, "GET", part_path(project, name), seconds=seconds, headers=NAVIGATION)


@WINDOWS_ONLY
def test_many_pages_that_wait_for_one_hung_project_take_nothing_from_another(world, start_faulty, block):  # noqa: F811
    """Adversarial where: each page that waits takes a thread, the loop slows with
    their number so that another project pays, one of them is told nothing, or
    their threads and connections stay once they are refused."""
    project, other = world.project(), world.project()
    process = start_faulty(project)
    world.attach(other)
    assert open_events(world, other, seconds=10) == 200
    time.sleep(0.5)
    handles, threads, _ = count_resources(process.pid)
    blocked = block(project.vault / "tmp" / "fault-page.html", b"x")
    began = time.monotonic()
    socks = [ask_page(project) for _ in range(PAGES)]
    time.sleep(1.5)
    assert count_resources(process.pid)[1] <= threads + 4, "pages that wait take threads"
    slowest = 0
    while time.monotonic() - began < PAGE_SECONDS + 1:
        asked = time.monotonic()
        assert open_events(world, other, seconds=10) == 200 and proves(other.port, other.secret)
        slowest = max(slowest, time.monotonic() - asked)
        time.sleep(0.05)
    pages = [receive(sock) for sock in socks]
    assert {page.status for page in pages} == {503} and all(find_wait(page) > 0 for page in pages), pages[:2]
    assert slowest < 2, f"the other project took {slowest:.1f} s"
    blocked.release()
    assert wait_until(lambda: open_events(world, project, seconds=10) == 200, 15), "the project stayed marked"
    assert wait_until(lambda: count_resources(process.pid)[1] <= threads + 1, 10), "threads were left behind"
    assert count_resources(process.pid)[0] <= handles + 12, "handles were left behind"


@WINDOWS_ONLY
def test_clients_that_leave_while_they_wait_leave_nothing_behind(world, start_faulty, block):  # noqa: F811
    """Adversarial where: a page that its person closed or loaded anew keeps its
    connection for good, or the one who stays is not served once the folder
    answers."""
    project = world.project()
    process = start_faulty(project)
    assert open_events(world, project, seconds=10) == 200
    time.sleep(0.5)
    handles = count_resources(process.pid)[0]
    blocked = block(project.vault / "tmp" / "fault-page.html", b"<p>the page</p>")
    for _ in range(PAGES):
        ask_page(project).close()
    stays = ask_page(project)
    time.sleep(1.5)
    blocked.release()
    page = receive(stays)
    assert (page.status, page.body) == (200, b"<p>the page</p>"), page
    left = wait_until(lambda: count_resources(process.pid)[0] <= handles + 12, 15)
    assert left, "the connections of clients that left stay open"
    assert proves(project.port, project.secret)


@WINDOWS_ONLY
def test_a_page_that_came_starts_the_waits_over(world, start_faulty, block):  # noqa: F811
    """Adversarial where: the waits of a folder that was slow once are kept after
    its pages came, so the next slow moment leaves the person waiting for 30 s."""
    project = world.project()
    start_faulty(project)
    waits = []
    for _ in range(2):
        blocked = block(project.vault / "tmp" / "fault-page.html", b"<p>the page</p>")
        waits.append(find_wait(receive(ask_page(project))))
        blocked.release()
        assert wait_until(lambda: open_events(world, project, seconds=10) == 200, 10), "the project stayed marked"
        page = receive(ask_page(project))
        assert (page.status, page.body) == (200, b"<p>the page</p>"), page
    assert waits[0] == waits[1], waits


@WINDOWS_ONLY
def test_a_hold_whose_client_left_before_it_came_leaves(world, start_faulty, block):  # noqa: F811
    """Adversarial where: the client of a held page goes away while the route still
    reads, and the hold it gives is kept for a connection that is closed, so what
    the route counted for the page is counted for good."""
    project = world.project()
    start_faulty(project)
    left = project.vault / "tmp" / "fault-left"
    blocked = block(request_path(project, project.rid), make_request(project, project.rid))
    sock = send(project.port, "GET", project.page("/fault-held"), seconds=10)
    time.sleep(0.2)
    sock.close()
    time.sleep(0.2)
    assert not left.exists()
    blocked.release()
    assert wait_until(left.exists, 10), "the hold of a client that left did not leave"


@WINDOWS_ONLY
def test_a_stop_answers_the_pages_that_wait_and_gives_the_folder_back(world, start_faulty, block):  # noqa: F811
    """Adversarial where: a page that waits, the slow route of a held one, or a
    file whose next bytes do not come, is left with no answer when its project is stopped, its read is waited for, or
    what it gives after the stop reaches a project that is gone."""
    project, other = world.project(), world.project()
    process = start_faulty(project)
    world.attach(other)
    sending = ask_stuck(project, 1)
    blocked = block(request_path(project, project.rid), make_request(project, project.rid))
    held = send(project.port, "GET", project.page("/fault-held"), seconds=20)
    socks = [ask_page(project) for _ in range(5)]
    assert proves(project.port, project.secret)
    [(stuck, sent)] = sending
    began = time.monotonic()
    assert world.stop(project) == 200
    answers = [receive(sock) for sock in (held, *socks)]
    assert {answer.status for answer in answers} == {503}, answers
    with sent:
        assert sent.recv(10) == b"", "a file of a stopped project is still being sent"
    assert time.monotonic() - began < 3, "the stop waited for the folder"
    blocked.release()
    stuck.release()
    assert renames_within(project.folder, 10), "a file of the stopped project stayed open"
    world.attach(project)
    assert open_events(world, project, seconds=10) == 200 and open_events(world, other, seconds=10) == 200
    assert process.poll() is None


@WINDOWS_ONLY
def test_only_a_page_that_can_still_come_loads_itself_again(world, start_faulty, block):  # noqa: F811
    """Adversarial where: an address that opens nothing, or whose review is gone,
    waits for the slow folder or gets the page that loads again, so that a tab
    asks for it for ever."""
    project = world.project()
    start_faulty(project)
    wrong = "0" * 64
    rows = [
        ("a wrong token", 403, project.bar("/fault-part?file=fault-page.html", wrong)),
        ("a wrong id", 403, project.bar("/fault-part?file=fault-page.html").replace(project.rid, "nobody")),
        ("no such address", 404, project.bar("/nope")),
    ]
    gone = f"/r/nobody/1/{token_for(project.secret, 'nobody')}/fault-held"
    assert not REFRESH.search(ask(project.port, "GET", gone, headers=NAVIGATION).body)
    block(project.vault / "tmp" / "fault-page.html", b"x")
    waiting = ask_page(project)
    time.sleep(1.3)
    faults = []
    for name, status, path in rows:
        asked = time.monotonic()
        answer = ask(project.port, "GET", path, headers=NAVIGATION)
        fault = find_refusal_fault(answer, status)
        if fault or REFRESH.search(answer.body) or time.monotonic() - asked > 1:
            faults.append(f"{name}: {fault}, {answer}")
    assert not faults, "\n".join(faults)
    waiting.close()


def test_a_hundred_streams_that_come_back_at_once_are_all_opened(world, start_faulty):  # noqa: F811
    """Adversarial where: every page of a service that is back asks at the same
    moment, and the queue of the project is taken for a folder that does not
    answer, so that they are refused and come back together again."""
    project, other = world.project(), world.project()
    start_faulty(project)
    world.attach(other)
    for _ in range(2):
        held = [world.hold(project.port, project.page("/events")) for _ in range(100)]
        opened = sum(stream.read_until(b"event: hello", 20) for stream in held)
        assert opened == 100, f"{opened} of 100 streams were opened"
        assert open_events(world, other, seconds=5) == 200
        for stream in held:
            stream.leave()


# -- a file whose next bytes do not come --------------------------------------

class StuckFile:
    """A named pipe that gives the first part of a file and then nothing until
    `release`."""

    def __init__(self, number):
        import _winapi

        self.winapi = _winapi
        self.name = f"//./pipe/compass-stuck-{os.getpid()}-{number}-{time.monotonic_ns()}"
        # PIPE_ACCESS_OUTBOUND; a pipe of bytes with room for the first part.
        self.handle = _winapi.CreateNamedPipe(self.name.replace("/", "\\"), 2, 0, 1, 2 * PART, 0, 0, 0)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        try:
            self.winapi.ConnectNamedPipe(self.handle)
        except OSError as error:
            assert error.winerror == 535, error  # ERROR_PIPE_CONNECTED
        self.winapi.WriteFile(self.handle, b"s" * PART)

    def release(self):
        self.winapi.CloseHandle(self.handle)


def ask_stuck(project, count):
    """`count` files of 1 MB whose second part does not come, each with the socket
    that has taken its first."""
    pairs = []
    for number in range(count):
        stuck = StuckFile(number)
        sock = send(project.port, "GET", part_path(project, stuck.name, 0, MB), seconds=40)
        taken = b""
        while taken.count(b"s") < PART:
            chunk = sock.recv(65536)
            assert chunk, taken[:300]
            taken += chunk
        pairs.append((stuck, sock))
    return pairs


@WINDOWS_ONLY
@pytest.mark.parametrize("count", [1, STUCK], ids=["one", "eight"])
def test_files_that_are_stuck_cut_no_sound_file_off(world, start_faulty, count):  # noqa: F811
    """Adversarial where: a file whose next bytes do not come is waited for longer
    than 10 s, or its thread is counted against the other files of its project, so
    that one the disk gives at once ends in its middle."""
    project = world.project()
    start_faulty(project)
    data = write_tmp(project, "fault-file.bin", os.urandom(20 * MB))
    began = time.monotonic()
    pairs = ask_stuck(project, count)
    connection, reply = open_part(project, "fault-file.bin")
    taken = reply.read(MB)
    for _, sock in pairs:
        with sock:
            assert sock.recv(10) == b"", "a stuck file went on"
    ended = time.monotonic() - began
    try:
        taken += reply.read()
    except Exception as error:  # noqa: BLE001
        taken += getattr(error, "partial", b"")
    finally:
        connection.close()
        for stuck, _ in pairs:
            stuck.release()
    assert PAGE_SECONDS - 0.5 < ended < PAGE_SECONDS + 5, f"the stuck files ended after {ended:.1f} s"
    assert len(taken) == len(data) and taken == data, f"{len(taken)} of {len(data)} bytes of the sound file arrived"


# -- the bar ------------------------------------------------------------------

LEAVES = STREAMS[:STREAMS.rindex("(async")] + r"""
(async () => {
  const answers = [];
  const page = pageInBar({ host: process.env.HOST_SCRIPT, relay: process.env.RELAY_SCRIPT, state: { finished: false },
    fetch: async () => { const ok = answers.shift(); return { ok, status: ok ? 200 : 503, json: async () => ({}) }; } });
  await settle();
  const newest = (list) => list[list.length - 1];
  const toBar = (message) => page.tellBar(message);
  const refuse = async () => {
    const source = newest(page.sources);
    source.readyState = 2;
    source.onerror({ type: "error" });
    await settle();
  };
  const runTimers = async () => { for (const timer of timers.splice(0)) if (!timer.stopped) timer.work(); await settle(); };
  const found = {};
  const ready = (instance) => toBar({ type: "compass-ready", instance });
  await refuse();
  await ready("another");
  const open = () => page.sources.filter((source) => !source.closed && source.readyState !== 2).length;
  timers.slice().forEach((timer) => { if (!timer.stopped) timer.work(); });
  await settle();
  found.afterReload = open();
  await refuse();
  await toBar({ type: "compass-bye" });
  timers.slice().forEach((timer) => { if (!timer.stopped) timer.work(); });
  await settle();
  found.afterLeaving = open();
  answers.push(false, true);
  await ready("third");
  await toBar({ type: "compass-post", message: { type: "notes", notes: [] } });
  await ready("fourth");
  await toBar({ type: "compass-post", message: { type: "draft" } });
  newest(page.sources).onmessage({ data: JSON.stringify({ type: "page-changed" }) });
  await settle(); await settle();
  found.told = page.told.map((message) => message.type).filter((type) => type === "compass-reload-now").length;
  console.log(JSON.stringify(found));
})();
"""


def run_bar():
    harness = LEAVES.replace(
        "  if (!options.barLate) held.startBar();",
        "  held.told = [];\n"
        "  const post = frameWindow.postMessage;\n"
        "  frameWindow.postMessage = (m) => { held.told.push(copy(m)); post(m); };\n"
        "  held.tellBar = async (m) => {\n"
        "    const data = Object.assign({ channel: state.channel }, m);\n"
        "    barHandlers.forEach((f) => f({ source: frameWindow, data }));\n"
        "    for (let i = 0; i < 16; i++) await new Promise((r) => setImmediate(r));\n"
        "  };\n"
        "  if (!options.barLate) held.startBar();")
    assert CLOCK in harness and "held.tellBar = " in harness
    env = dict(os.environ, HOST_SCRIPT=reviewserve.HOST_SCRIPT, RELAY_SCRIPT=web.RELAY_SCRIPT)
    done = subprocess.run([NODE, "-e", harness], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env,
                          creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr[-1500:]
    return json.loads(done.stdout)


@pytest.mark.skipif(NODE is None, reason="node is needed to run the relay script")
def test_a_page_that_loads_anew_or_leaves_while_its_stream_waits_has_one_or_none():
    """Adversarial where: the try that waits for the page before is not given up,
    so the page that took its place gets two streams, or a page that left gets
    one."""
    found = run_bar()
    assert (found["afterReload"], found["afterLeaving"]) == (1, 0), found


@pytest.mark.skipif(NODE is None, reason="node is needed to run the relay script")
def test_a_failed_save_of_notes_holds_back_only_the_page_that_made_it():
    """Adversarial where: the notes of a page could not be saved, that page was
    loaded anew with nothing unsaved, and a change of its document never loads it
    again, so the person goes on reading an old page."""
    assert run_bar()["told"] == 1
