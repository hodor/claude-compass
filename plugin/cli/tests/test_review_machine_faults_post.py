"""What a queue of attaches, a stuck thread and a repeated fault cost the other
projects of the service.

Adversarial themes: attaches that wait for one another in one queue; a project
left marked not reachable; a release that drops the answer of a waiting page or
keeps the process alive for a stuck thread; a thread or a handle left behind by
each slow read; a repeated fault that grows the month's log; a log write on the
loop thread.
"""

import ctypes
import http.client
import json
import os
import random
import shutil
import threading
import time

import pytest

import reviewpost
from tests.test_review_machine_faults import (
    BAR,
    FAULTS,
    block,  # noqa: F401  (fixture)
    events_path,
    fault_build,  # noqa: F401  (fixture)
    live_path,
    month_log,
    open_events,
    project_log,
    read_held_status,
    read_log,
    sample_ping,
    start_faulty,  # noqa: F401  (fixture)
    timed_attach,
)
from tests.test_review_serve_projects import (  # noqa: F401
    PORT_RECORD,
    WINDOWS_ONLY,
    ask_challenge,
    build_call,
    template,  # noqa: F401  (fixture)
    wait_until,
    world,  # noqa: F401  (fixture)
)

# The longest a command waits for the service it starts, `DETACH_SECONDS`.
CLIENT_LIMIT = 20


def serve_json(project):
    return project.vault / "tmp" / "review" / "serve.json"


def patient_attach(world, vault, results, key):
    """A proved attach that waits 90 s for its answer; puts `(status, seconds)`
    into `results[key]`."""
    record = world.read_record()
    port = record["port"]
    body = json.dumps({"vault": str(vault)}).encode("utf-8")
    data, headers = build_call(port, record["secret"], "attach", body, ask_challenge(port))
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=90)
    started = time.monotonic()
    try:
        connection.request("POST", "/attach", body=data,
                           headers={**headers, "Origin": f"http://127.0.0.1:{port}"})
        results[key] = (connection.getresponse().status, time.monotonic() - started)
    except OSError:
        results[key] = (None, time.monotonic() - started)
    finally:
        connection.close()


def block_own_review(project, block):
    """Blocks the open of the request file of the project's own review."""
    path = project.request_file()
    return block(path, path.read_bytes())


def wait_for_events(world, project, seconds=15):
    return wait_until(lambda: open_events(world, project, seconds=2.0) == 200, seconds)


@pytest.mark.parametrize("stuck", [5, 15])
def test_attaches_of_unanswering_folders_keep_no_healthy_attach_past_the_client_limit(world, block, stuck):
    """Adversarial where: attaches run one at a time in the order they arrive,
    so a healthy project waits the summed limits of the folders before it."""
    first = world.project()
    world.start(first)
    bad = [world.project() for _ in range(stuck)]
    healthy = world.project()
    for project in bad:
        block(serve_json(project), b"{}")
    results = {}
    threads = [threading.Thread(target=patient_attach, args=(world, project.vault, results, number), daemon=True)
               for number, project in enumerate(bad)]
    for thread in threads:
        thread.start()
    time.sleep(1.0)

    patient_attach(world, healthy.vault, results, "healthy")

    status, seconds = results["healthy"]
    assert (status, seconds < CLIENT_LIMIT) == (200, True), (
        f"behind {stuck} unanswering folders the healthy attach was answered {status} after {seconds:.1f} s")


def test_a_project_is_marked_and_cleared_again_each_time_its_folder_stops_and_answers(world, block):
    """Adversarial where: the not reachable mark is set once and never cleared,
    or cleared for good, so a second stall is not noticed; an attach of the
    marked project is answered as attached."""
    project = world.project()
    world.start(project)
    pid = world.read_record()["pid"]
    for round_ in (1, 2):
        blocked = block_own_review(project, block)
        held = world.hold(project.port, events_path(project, project.rid))
        assert read_held_status(held, 5) == 503, f"round {round_}: the stalled page is not refused"
        status, body, _ = timed_attach(world, project.vault)
        assert (status, b"reachable" in body) == (503, True), f"round {round_}: attach answered {status} {body!r}"

        blocked.release()

        assert wait_for_events(world, project), f"round {round_}: the project does not serve again"
        assert timed_attach(world, project.vault)[0] == 200, f"round {round_}: the attach is still refused"
    assert world.read_record()["pid"] == pid


def test_a_project_stopped_while_its_read_is_out_answers_its_page_and_attaches_again(world, block):
    """Adversarial where: the release drops the connection that waits for the
    read, or the late reply of the old worker acts on the project attached
    again on the same port."""
    slow, other = world.project(), world.project()
    world.start(slow)
    world.attach(other)
    pid = world.read_record()["pid"]
    blocked = block_own_review(slow, block)
    held = world.hold(slow.port, events_path(slow, slow.rid))
    time.sleep(0.2)

    assert world.stop(slow) == 200
    assert read_held_status(held, 3) == 503, "the page that waited on the read got no answer"
    assert timed_attach(world, slow.vault)[0] == 200, "the stopped project cannot be attached again"
    again = world.hold(slow.port, events_path(slow, slow.rid))
    assert read_held_status(again, 5) == 503
    blocked.release()

    assert wait_for_events(world, slow)
    assert open_events(world, other) == 200
    assert world.read_record()["pid"] == pid


def test_the_process_ends_when_its_only_project_is_stopped_with_a_read_out(world, block):
    """Adversarial where: the process waits for the thread that is stuck in the
    read, and stays with no project."""
    project = world.project()
    world.start(project)
    pid = world.read_record()["pid"]
    block_own_review(project, block)
    held = world.hold(project.port, events_path(project, project.rid))
    assert read_held_status(held, 5) == 503

    assert world.stop(project) == 200

    assert wait_until(lambda: not reviewpost.is_alive(pid), 8), "the process stays"


# -- threads and handles ------------------------------------------------------

def count_threads_and_handles(pid):
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("thread", wintypes.DWORD),
                    ("owner", wintypes.DWORD), ("priority", wintypes.LONG), ("delta", wintypes.LONG),
                    ("flags", wintypes.DWORD)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.Thread32First.argtypes = kernel.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel.CreateToolhelp32Snapshot(4, 0)
    entry, threads = Entry(size=ctypes.sizeof(Entry)), 0
    more = kernel.Thread32First(snapshot, ctypes.byref(entry))
    while more:
        threads += entry.owner == pid
        more = kernel.Thread32Next(snapshot, ctypes.byref(entry))
    kernel.CloseHandle(snapshot)
    process = kernel.OpenProcess(0x1000, False, pid)
    handles = wintypes.DWORD()
    assert kernel.GetProcessHandleCount(process, ctypes.byref(handles))
    kernel.CloseHandle(process)
    return threads, handles.value


def settle(pid):
    """The counts once the threads of past reads are over."""
    time.sleep(2.0)
    return count_threads_and_handles(pid)


@WINDOWS_ONLY
def test_slow_reads_leave_no_thread_or_handle_behind(world, block):
    """Adversarial where: each stalled read, each page asked of a marked project
    or each attach of an unanswering folder starts a thread or keeps a handle
    that is never given up."""
    project, mute = world.project(), world.project()
    world.start(project)
    pid = world.read_record()["pid"]

    def stall():
        blocked = block_own_review(project, block)
        held = world.hold(project.port, events_path(project, project.rid))
        assert read_held_status(held, 5) == 503
        held.leave()
        return blocked

    def recover(blocked):
        blocked.release()
        assert wait_for_events(world, project)

    recover(stall())
    threads, handles = settle(pid)

    for _ in range(12):
        recover(stall())
    after = settle(pid)
    assert after[0] <= threads + 1 and after[1] <= handles + 8, f"12 stalls: {(threads, handles)} -> {after}"

    blocked = stall()
    marked = count_threads_and_handles(pid)
    for _ in range(30):
        assert open_events(world, project) == 503
    asked = count_threads_and_handles(pid)
    assert asked[0] <= marked[0] + 1, f"30 pages of a marked project: {marked} -> {asked}"
    recover(blocked)

    silent = block(serve_json(mute), b"{}")
    for _ in range(8):
        assert timed_attach(world, mute.vault)[0] == 503
    stuck = settle(pid)
    assert stuck[0] <= threads + 1, f"8 attaches of one unanswering folder: {(threads, handles)} -> {stuck}"
    silent.release()
    after = settle(pid)
    assert after[0] <= threads + 1, f"the attach thread did not end: {(threads, handles)} -> {after}"


# -- the month's log ----------------------------------------------------------

def test_a_project_that_stalls_again_and_again_adds_one_line_to_the_month_log(world, block):
    """Adversarial where: the report of a not reachable project carries a time
    or a count in its message, so each stall is a new fault and the month's log
    grows with every one."""
    projects = [world.project() for _ in range(3)]
    world.start(projects[0])
    for project in projects[1:]:
        world.attach(project)

    for _ in range(3):
        blocked = [block_own_review(project, block) for project in projects]
        held = [world.hold(project.port, events_path(project, project.rid)) for project in projects]
        for page in held:
            assert read_held_status(page, 6) == 503
            page.leave()
        for file in blocked:
            file.release()
        for project in projects:
            assert wait_for_events(world, project)

    lines = [line for line in read_log(month_log(world)).splitlines() if "not reachable" in line]
    for project in projects:
        own = [line for line in lines if project.folder.name in line]
        assert len(own) == 1, f"{project.folder.name}: {len(own)} lines for 3 stalls within a minute"


def test_panics_at_once_in_many_projects_are_each_one_whole_line_of_their_own_log(world, start_faulty):
    """Adversarial where: two panics of the same instant share a lock or a log,
    so a line is lost, torn or written to another project; a panic of a project
    also grows the month's log."""
    projects = [world.project() for _ in range(8)]
    process = start_faulty(projects[0])
    for project in projects[1:]:
        world.attach(project)
    fault = FAULTS["handler"]
    month = read_log(month_log(world))

    held = [world.hold(project.port, live_path(project, fault)) for project in projects for _ in range(5)]
    statuses = [read_held_status(page, 10) for page in held]

    assert statuses == [500] * len(held)
    for project in projects:
        lines = read_log(project_log(project)).splitlines()
        assert len(lines) == 5, f"{project.folder.name}: {len(lines)} lines for 5 panics"
        assert all(line.count("panic in thread") == 1 and fault in line for line in lines), lines
    assert read_log(month_log(world)) == month
    assert process.poll() is None


def test_reporting_a_stalled_project_opens_no_file_of_it_on_the_loop_thread(world, block):
    """Adversarial where: the loop writes the project's log itself when it marks
    the project not reachable, and the disk that does not answer holds that
    write, and with it every project."""
    slow, other = world.project(), world.project()
    world.start(slow)
    world.attach(other)
    log = project_log(slow)
    block(log, b"an older line\n")
    block_own_review(slow, block)

    held = world.hold(slow.port, events_path(slow, slow.rid))
    worst, proved = sample_ping(other, 3.0)

    assert proved and worst < BAR, f"/ping of the other project: worst {worst:.3f} s"
    assert read_held_status(held, 3) == 503
    assert open_events(world, other) == 200


# -- what another project leaves behind ---------------------------------------

@WINDOWS_ONLY
def test_a_recorded_project_behind_a_link_to_a_dead_share_holds_up_no_attach(world, tmp_path):
    """Adversarial where: the look for gone projects runs on the attach itself,
    so a recorded project whose local path leads to a share that does not answer
    makes every new project's attach time out."""
    first = world.project()
    world.start(first)
    link = tmp_path / "linked"
    # An address of TEST-NET-1, new each run since the system remembers a failure.
    share = rf"\\192.0.2.{random.randint(1, 254)}\share"
    try:
        link.symlink_to(share, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"this account cannot make a directory symlink: {error}")
    try:
        recorded = str(link / "project" / ".compass")
        ports = world.read_ports()
        ports[recorded] = first.port + 30
        (world.home / PORT_RECORD).write_text(json.dumps(ports), encoding="utf-8")
        second = world.project()

        status, body, seconds = timed_attach(world, second.vault)

        assert (status, seconds < 5) == (200, True), f"{status} after {seconds:.1f} s {body!r}"
        assert recorded in world.read_ports(), "a project that could not be looked at was dropped as gone"
    finally:
        link.rmdir()


@WINDOWS_ONLY
def test_a_watch_put_back_on_a_folder_that_does_not_answer_holds_up_no_other(world):
    """Adversarial where: the loop waits for a lost folder to be watched again,
    so a folder that became a link to a dead share stops every project until
    the system gives the open up."""
    slow, other = world.project(), world.project()
    world.start(slow)
    world.attach(other)
    held = world.hold(slow.port, events_path(slow, slow.rid))
    assert read_held_status(held, 5) == 200
    review = slow.vault / "tmp" / "review"
    share = rf"\\192.0.2.{random.randint(1, 254)}\share"
    shutil.rmtree(review)
    assert wait_until(lambda: not os.path.lexists(review), 5), "the watched folder cannot be removed"
    try:
        review.symlink_to(share, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"this account cannot make a directory symlink: {error}")
    try:
        worst, proved = sample_ping(other, 4.0)

        assert proved and worst < BAR, f"/ping of the other project: worst {worst:.3f} s, proved {proved}"
    finally:
        review.rmdir()


def test_a_panic_while_attaches_are_queued_leaves_every_attach_answered(world, block, start_faulty):
    """Adversarial where: the panic of one project's thread, or the lock it held,
    stops the attach queue, so the attaches behind the running one stay open."""
    faulty = world.project()
    process = start_faulty(faulty)
    bad = [world.project() for _ in range(3)]
    healthy = world.project()
    for project in bad:
        block(serve_json(project), b"{}")
    results = {}
    threads = [threading.Thread(target=patient_attach, args=(world, project.vault, results, number), daemon=True)
               for number, project in enumerate([*bad, healthy])]
    for thread in threads:
        thread.start()
        time.sleep(0.1)

    held = world.hold(faulty.port, live_path(faulty, FAULTS["locked"]))
    assert read_held_status(held, 5) == 500
    for thread in threads:
        thread.join(20)

    assert [results.get(number, (None,))[0] for number in range(4)] == [503, 503, 503, 200], results
    assert process.poll() is None
