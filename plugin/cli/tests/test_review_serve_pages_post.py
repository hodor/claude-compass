"""Page accounting, watch churn and refused requests of the review service binary.

Adversarial themes: a page count that drifts when pages come and go at once or
die mid-request; a watch or handle that outlives its page; a retry of a lost
folder that leaks or spins while the folder is removed and made again; a time
read from a file that the timers cannot take; a time flag that is not a whole
number of seconds above zero.
"""

import json
import shutil
import socket
import struct
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import reviewlib
from tests import servicebin
from tests.test_review_serve import free_start_port, token_for
from tests.test_review_serve_projects import (  # noqa: F401  (template and world are fixtures)
    IDLE_SECONDS,
    PAGE,
    REVISABLE,
    SHORT,
    SLACK,
    WATCH_SECONDS,
    WINDOWS_ONLY,
    close_review,
    connect_page,
    end_by_age,
    held_within,
    move_documents,
    open_events,
    port_open,
    read_cpu_seconds,
    read_status,
    remove_folder,
    renames_within,
    restore_folder,
    sleep_until,
    template,
    times,
    try_rename,
    wait_port_closed,
    world,
)

PAGE_ID = "abcdefgh1234"


def read_status_line(held, seconds=2.0):
    held.read_until(b"\r\n", seconds)
    return held.received.split(b"\r\n")[0].split(b" ")[1:2]


def abandon(port, data, reset, pause=0.0):
    """Send `data` and leave without reading: a clean close, or with `reset` an
    abortive one that the service sees as a connection error."""
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    try:
        sock.sendall(data)
        if pause:
            time.sleep(pause)
        if reset:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("HH" if sys.platform == "win32"
                                                                             else "ii", 1, 0))
    except OSError:
        pass
    finally:
        sock.close()


def request_bytes(port, path, host=None):
    return f"GET {path} HTTP/1.1\r\nHost: {host or f'127.0.0.1:{port}'}\r\n\r\n".encode("ascii")


def churn_clients(project):
    """One client of each way to come and go, as `(name, data, reset, pause)`."""
    port = project.port
    events, live = request_bytes(port, project.page("/events")), request_bytes(port, project.live())
    wrong = request_bytes(port, project.page("/events", token="0" * 64))
    record = request_bytes(port, f"/r/{project.rid}/0/{project.token}/events")
    cases = []
    for name, data in (("events", events), ("live", live)):
        cases += [
            (f"{name} leaves at once", data, False, 0.0),
            (f"{name} resets at once", data, True, 0.0),
            (f"{name} stays a moment", data, False, 0.05),
            (f"{name} resets after a moment", data, True, 0.05),
            (f"{name} leaves mid-headers", data[:-6], False, 0.0),
            (f"{name} resets mid-headers", data[:-6], True, 0.02),
            (f"{name} followed by more bytes", data + b"GET /ping HTTP/1.1\r\n", False, 0.02),
        ]
    cases += [("wrong token", wrong, False, 0.02), ("page of a record", record, True, 0.02),
              ("two pages on one socket", live + events, False, 0.05), ("nothing sent", b"", False, 0.0)]
    return cases


def test_pages_that_come_and_go_at_once_leave_the_page_count_exact(world):
    """Adversarial where: a page that leaves, resets or dies mid-headers is
    counted twice or never, so a project is released while a page is connected,
    or is never released once the last one has left."""
    world.start(world.project(), *SHORT)
    project = world.attach(world.project())
    move_documents(project, project.rid, "deep/nest")
    port = project.port
    keeper = connect_page(world, project, "live")
    cases = churn_clients(project) * 25
    with ThreadPoolExecutor(32) as pool:
        list(pool.map(lambda case: abandon(port, *case[1:]), cases))
    assert project.answers()
    close_review(project)

    # A count below the truth releases the project, or ends its watch, under the keeper.
    time.sleep(max(IDLE_SECONDS, WATCH_SECONDS) + 2)
    assert port_open(port), "released with a page connected"
    assert not keeper.closed_by_service
    if sys.platform == "win32":
        assert not try_rename(project.vault / "tmp"), "the watch ended with a page connected"
        assert renames_within(project.vault / "specs" / "deep", 1), "a departed page still watches its folder"

    # A count above the truth keeps the project after the keeper left.
    since = time.monotonic()
    keeper.leave()
    if sys.platform == "win32":
        assert renames_within(project.folder, WATCH_SECONDS + 4), "a page that left still holds a folder"
    assert wait_port_closed(port, max(0.0, since + IDLE_SECONDS + SLACK - time.monotonic())), \
        "not released, so a page that left is still counted"


def test_a_stop_under_many_pages_leaves_nothing_held_and_counts_anew(world):
    """Adversarial where: `/stop` while pages are connecting, leaving and half
    sent leaves a connection open, a folder held or a count that the next attach
    of the project inherits, or takes another project's page with it."""
    other = world.start(world.project(), *SHORT)
    project = world.attach(world.project())
    move_documents(project, project.rid, "deep/nest")
    other_page = connect_page(world, other)
    port = project.port
    pages = [open_events(world, project, project.rid) for _ in range(5)]
    pages += [world.hold(port, project.live()) for _ in range(20)]
    half = socket.create_connection(("127.0.0.1", port), timeout=10)
    half.sendall(request_bytes(port, project.page("/events"))[:-4])
    data = request_bytes(port, project.page("/events"))

    def come_and_go(number):
        try:
            abandon(port, data, number % 2 == 0, 0.01 * (number % 4))
        except OSError:
            pass  # the port closed under the stop

    with ThreadPoolExecutor(16) as pool:
        running = [pool.submit(come_and_go, number) for number in range(80)]
        time.sleep(0.02)
        assert world.stop(project) == 200
        for one in running:
            one.result()

    assert [page.ends() for page in pages] == [True] * len(pages), "a page of the stopped project stays open"
    half.settimeout(10)
    try:
        answer = half.recv(65536)
    except ConnectionError:
        answer = b""
    half.close()
    assert not answer or answer.split(b" ")[1] == b"503", answer
    assert wait_port_closed(port, 5)
    if sys.platform == "win32":
        assert renames_within(project.folder, 3), "a folder of the stopped project is held"
        assert not try_rename(other.folder), "the other project's page lost its watch"
    assert not other_page.ends(1), "the other project's page was ended"

    world.attach(project)
    port = project.port
    page = connect_page(world, project, "live")
    close_review(project)
    time.sleep(IDLE_SECONDS + 2)
    assert port_open(port), "released with a page connected after the attach"
    since = time.monotonic()
    page.leave()
    assert wait_port_closed(port, max(0.0, since + IDLE_SECONDS + SLACK - time.monotonic())), \
        "a count from before the stop keeps the project"


def read_handle_and_memory(pid):
    """`(open handles, private bytes)` of the Windows process `pid`."""
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                "peak_set", "set", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "pagefile",
                "peak_pagefile", "private")]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)
    assert handle, ctypes.get_last_error()
    try:
        count, counters = wintypes.DWORD(), Counters()
        counters.cb = ctypes.sizeof(counters)
        assert kernel.GetProcessHandleCount(handle, ctypes.byref(count))
        assert kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        return count.value, counters.private
    finally:
        kernel.CloseHandle(handle)


def cycle_pages(project, count):
    """`count` times: a stream opens and leaves, then a live request does."""
    port = project.port
    events, live = request_bytes(port, project.page("/events")), request_bytes(port, project.live())
    for _ in range(count):
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            sock.sendall(events)
            received = b""
            while b"hello" not in received:
                chunk = sock.recv(4096)
                assert chunk, received
                received += chunk
        abandon(port, live, False)


@WINDOWS_ONLY
def test_a_thousand_pages_leave_no_handle_and_no_memory_behind(world):
    """Adversarial where: each open and close of a page keeps a socket, a folder
    handle, a watch buffer or a registry entry."""
    project = world.start(world.project(), *times(30, 60))
    move_documents(project, project.rid, "deep/nest")
    pid = world.read_record()["pid"]
    cycle_pages(project, 100)
    time.sleep(1)
    handles, memory = read_handle_and_memory(pid)
    cycle_pages(project, 1000)
    time.sleep(1)
    handles_after, memory_after = read_handle_and_memory(pid)
    print(f"handles {handles} -> {handles_after}, private bytes {memory} -> {memory_after}")
    assert handles_after - handles <= 8, (handles, handles_after)
    # A watch buffer is 64 KB, so one leaked in ten cycles passes 4 MB.
    assert memory_after - memory < 4 * 1024 * 1024, (memory, memory_after)
    assert renames_within(project.vault / "specs" / "deep", 1), "a departed page still watches its folder"
    assert project.answers()


def connect_again(world, project, stream):
    """`stream`, or the one that follows it when the service has ended it, as a
    browser connects again."""
    stream.read_until(b"\0", 0.1)
    if not stream.closed_by_service:
        return stream
    stream.leave()
    return connect_page(world, project)


@WINDOWS_ONLY
@pytest.mark.parametrize("with_review", [True, False], ids=["both folders", "the page folder"])
def test_folders_removed_and_made_over_and_over_end_up_watched_once(world, with_review):
    """Adversarial where: a folder that goes and comes back inside the 1 s retry
    is left unwatched, each lost watch leaves its handle or a second retry
    behind, or the retry spins. A review whose request file is gone is withdrawn,
    which ends the stream of its page; a page folder that goes ends no stream."""
    world.start(world.project(), *times(2, 60))
    project = world.attach(world.project())
    move_documents(project, project.rid, "deep/nest")
    review = reviewlib.review_dir(project.vault)
    nest = project.vault / "specs" / "deep" / "nest"
    stream, bar = connect_page(world, project), connect_page(world, project, "live")
    folders = (review, nest) if with_review else (nest,)
    backups = {folder: world.base / f"backup-{number}" for number, folder in enumerate(folders)}
    for folder, backup in backups.items():
        shutil.copytree(folder, backup)
    pid = world.read_record()["pid"]
    handles, _ = read_handle_and_memory(pid)

    # Gaps below, at and above the retry time.
    for pause in [0.0, 0.05, 0.3, 0.95, 1.0, 1.05, 1.4, 0.0, 0.0, 0.2] * 2:
        for folder, backup in backups.items():
            remove_folder(folder)
        time.sleep(pause)
        for folder, backup in backups.items():
            restore_folder(backup, folder)
        time.sleep(pause / 2)
        if with_review:
            stream = connect_again(world, project, stream)

    assert project.answers()
    assert held_within(project.vault / "tmp", 3), "the review folder is left unwatched"
    assert held_within(nest.parent, 3), "the page folder is left unwatched"
    before = read_cpu_seconds(pid)
    time.sleep(3)
    assert read_cpu_seconds(pid) - before <= 0.25, "the retry spins"
    handles_after, _ = read_handle_and_memory(pid)
    assert handles_after - handles <= 4, (handles, handles_after)
    stream.read_until(b"\0", 0.1)
    assert not stream.closed_by_service, "the stream of an open review ended"
    for page in (stream, bar):
        page.leave()
    assert renames_within(project.folder, 2 + 4), "a handle of a lost watch outlives its page"


REFUSED = [
    # name, path after the port is known, status
    ("the record's position", "/r/{rid}/0/{token}/events", b"404"),
    ("one past the last document", "/r/{rid}/2/{token}/events", b"404"),
    ("six digits, the longest number", "/r/{rid}/999999/{token}/events", b"404"),
    ("seven digits", "/r/{rid}/0000001/{token}/events", b"400"),
    ("a signed position", "/r/{rid}/+1/{token}/events", b"400"),
    ("no position", "/r/{rid}//{token}/events", b"400"),
    ("a review never made", "/r/{ghost}/1/{ghost_token}/events", b"404"),
    ("an id of 81 characters", "/r/{long}/1/{long_token}/events", b"403"),
    ("an id that climbs out", "/r/..%2F{rid}/1/{dotted_token}/events", b"403"),
    ("live with no page id", "/r/{rid}/{token}/live", b"400"),
    ("live with a page id of 7", "/r/{rid}/{token}/live?page=abcdefg", b"400"),
    ("live with a page id of 41", "/r/{rid}/{token}/live?page=" + "a" * 41, b"400"),
    ("live with an empty page id", "/r/{rid}/{token}/live?page=", b"400"),
    ("a path one part too long", "/r/{rid}/1/{token}/events/x", b"404"),
]
TAKEN = [
    ("a page id of 8", "/r/{rid}/{token}/live?page=abcdefgh"),
    ("a page id of 40", "/r/{rid}/{token}/live?page=" + "a" * 40),
    ("a position with leading zeros", "/r/{rid}/000001/{token}/events"),
]


def test_a_refused_page_request_is_answered_and_counts_as_no_page(world):
    """Adversarial where: a request that names no page of the review is held,
    crashes the loop or is counted, or a bound of the position or page id is off
    by one."""
    world.start(world.project(), *SHORT)
    project = world.attach(world.project())
    port, rid = project.port, project.rid
    ghost, long = reviewlib.new_id(), "a" * 81
    names = {"rid": rid, "token": project.token, "ghost": ghost, "ghost_token": token_for(project.secret, ghost),
             "long": long, "long_token": token_for(project.secret, long),
             "dotted_token": token_for(project.secret, f"../{rid}")}
    answered = {}
    for name, path, _ in REFUSED:
        held = world.hold(port, path.format(**names))
        answered[name] = read_status_line(held)
        held.leave()
    assert answered == {name: [status] for name, _, status in REFUSED}

    for name, path in TAKEN:
        held = world.hold(port, path.format(**names))
        status = read_status_line(held, 0.5)
        assert status in ([], [b"200"]), (name, status)
        assert not held.closed_by_service, name
        held.leave()
    assert read_status(port, "HEAD", f"/r/{rid}/{PAGE}/{project.token}/events") != 200
    close_review(project)
    since = time.monotonic()
    if sys.platform == "win32":
        assert renames_within(project.folder, WATCH_SECONDS + 4), "a refused request watches a folder"
    assert wait_port_closed(port, max(0.0, since + IDLE_SECONDS + SLACK - time.monotonic())), \
        "a refused request keeps the project"


@pytest.mark.parametrize("at, over", [
    ("9999-12-31T23:59:59+00:00", False),
    ("0001-01-01T00:00:00+00:00", True),
], ids=["an answer far ahead of the clock", "an answer far behind the clock"])
def test_an_answer_time_far_from_the_clock_neither_breaks_nor_spins_the_timers(world, at, over):
    """Adversarial where: the time left until a review ends by age overflows or
    goes negative when the answer's time is years off the clock, so the loop
    panics, spins, or releases the wrong projects."""
    world.start(world.project(), *SHORT)
    project = world.project()
    path = project.request_file()
    request = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**request, "revisable": True}), encoding="utf-8")
    verdict = {"id": project.rid, "verdict": "approved", "files": [], "at": at}
    reviewlib.verdict_path(path).write_text(json.dumps(verdict), encoding="utf-8")
    reviewlib.taken_path(path, None).write_bytes(b"")
    world.attach(project)
    since = time.monotonic()
    port = project.port
    pid = world.read_record()["pid"]
    before = read_cpu_seconds(pid)
    time.sleep(IDLE_SECONDS - 2)
    assert read_cpu_seconds(pid) - before <= 0.25, "the loop spins"
    assert project.answers()
    if over:
        assert wait_port_closed(port, max(0.0, since + IDLE_SECONDS + SLACK - time.monotonic())), \
            "a review that ended long ago keeps the project"
    else:
        time.sleep(4)
        assert port_open(port), "a review that has not ended does not keep the project"


BAD_FLAGS = [
    *[(flag, value) for flag in ("--watch-release-seconds", "--idle-release-seconds")
      for value in ("0", "00", "-1", "1.5", "3s", "", " 1", "4294967296")],
    ("--watch-release-seconds",),
    ("--idle-release-seconds",),
    ("--release-seconds", "5"),
]


def test_a_time_flag_that_is_no_whole_number_above_zero_starts_nothing(tmp_path):
    """Adversarial where: a zero, signed, fractional, overflowing or missing
    time is taken as a time, or replaced by the default, and the service
    starts."""
    command = servicebin.build_command(servicebin.build_host_binary())
    outcomes = {}
    for number, flags in enumerate(BAD_FLAGS):
        home = tmp_path / f"h{number}"
        home.mkdir()
        argv = [*command, "serve", "--home", str(home), "--port", str(free_start_port(1)), *flags]
        try:
            done = subprocess.run(argv, capture_output=True, timeout=10,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            outcomes[flags] = "served"
            continue
        outcomes[flags] = (done.returncode, any(home.iterdir()))
    assert outcomes == dict.fromkeys(BAD_FLAGS, (2, False))


def test_a_review_closed_before_its_age_end_does_not_put_off_the_release(world):
    """Adversarial where: the timer set for a review's end by age is read as
    that end although the review was closed before it, so the release time
    starts again and the idle project stays past its time."""
    age_end, idle, late = 5, 8, 2
    world.start(world.project(), *times(1, idle))
    project = world.project()
    end_by_age(project, project.rid, age_end, REVISABLE)
    since = time.monotonic()
    world.attach(project)
    attached = time.monotonic()
    port = project.port
    close_review(project)
    sleep_until(since + idle - 2)
    assert port_open(port), "released before its time"
    # The review ended at the attach, so the release time read from then has
    # passed well before `age_end + idle`.
    assert wait_port_closed(port, max(0.0, attached + idle + late - time.monotonic())), \
        "the release time started again at the closed review's age end"
