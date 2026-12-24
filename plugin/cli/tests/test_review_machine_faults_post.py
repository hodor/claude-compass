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
import socket
import threading
import time

import pytest

import reviewpost
import reviewserve
from tests import servicebin
from tests.test_review_machine_faults import (
    BAR,
    FAULTS,
    block,  # noqa: F401  (fixture)
    events_path,
    fault_build,  # noqa: F401  (fixture)
    holds_panic,
    is_named_unreachable,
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
    PORT_LOCK,
    PORT_RECORD,
    WINDOWS_ONLY,
    ask_challenge,
    build_call,
    connect_page,
    proves,
    template,  # noqa: F401  (fixture)
    try_rename,
    wait_until,
    world,  # noqa: F401  (fixture)
)
from tests.test_review_serve_projects_post import make_attach_request, read_until_closed

# The longest a healthy attach takes beside folders that do not answer.
HEALTHY_LIMIT = 2.0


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


@pytest.mark.parametrize("stuck", [5, 15, 20, 40, 70])
def test_attaches_of_unanswering_folders_delay_no_healthy_attach(world, block, stuck):
    """Adversarial where: an attach waits for the folder of another project, so a
    healthy project waits the summed limits of the folders before it, or folders
    that hang keep every attach thread. 70 is more than the attaches the loop
    waits for at once."""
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
    time.sleep(0.5)

    patient_attach(world, healthy.vault, results, "healthy")

    status, seconds = results["healthy"]
    print(f"healthy attach behind {stuck} unanswering folders: {status} in {seconds:.3f} s")
    assert (status, seconds < HEALTHY_LIMIT) == (200, True), (
        f"behind {stuck} unanswering folders the healthy attach was answered {status} after {seconds:.1f} s")
    for thread in threads:
        thread.join(30)
    assert [results.get(number, (None,))[0] for number in range(stuck)] == [503] * stuck


@WINDOWS_ONLY
def test_a_given_up_attach_keeps_no_thread(world, block):
    """Adversarial where: the thread of a given-up attach stays in the open of a
    folder that never answers, so each such folder takes a place for good."""
    first = world.project()
    world.start(first)
    pid = world.read_record()["pid"]
    threads, _ = settle(pid)
    bad = [world.project() for _ in range(5)]
    for project in bad:
        block(serve_json(project), b"{}")

    assert [timed_attach(world, project.vault)[0] for project in bad] == [503] * len(bad)

    after = settle(pid)
    assert after[0] <= threads + 1, f"5 given-up attaches left threads: {threads} -> {after[0]}"


@pytest.mark.parametrize("spelled", ["alike", "another way"])
@pytest.mark.parametrize("leaves", ["closes", "shuts its sending side"])
def test_a_queued_attach_whose_client_has_gone_is_not_started(world, block, leaves, spelled):
    """Adversarial where: an attach that waits for its turn behind one of the
    same project, however its vault is spelled, starts after its client left, or
    a client that only shut its sending side is left with no answer."""
    first = world.project()
    world.start(first)
    main, pid = world.read_record()["port"], world.read_record()["pid"]
    project = world.project()

    def written():
        try:
            return project.info["pid"] == pid
        except (OSError, ValueError, KeyError):
            return False

    results, answer = {}, None
    sock = socket.create_connection(("127.0.0.1", main), timeout=10)
    try:
        other = project.folder / ".." / project.folder.name / ".compass"
        request = make_attach_request(world, project.vault if spelled == "alike" else other)
        # The lock of the port record holds the first attach after it wrote
        # `serve.json`, whose next reader waits.
        with reviewserve.hold_file_lock(world.home / PORT_LOCK, 5):
            thread = threading.Thread(target=patient_attach, args=(world, project.vault, results, "first"),
                                      daemon=True)
            thread.start()
            assert wait_until(written, 3), "the first attach wrote no serve.json"
            block(project.serve_json, project.serve_json.read_bytes())
            sock.sendall(request)
            time.sleep(0.3)
            if leaves == "closes":
                sock.close()
            else:
                sock.shutdown(socket.SHUT_WR)
                answer = read_until_closed(sock, seconds=2.0)
            time.sleep(0.3)
        thread.join(20)
    finally:
        sock.close()
    assert results["first"][0] == 200
    time.sleep(2.0)
    assert not is_named_unreachable(world, project), "the attach of a client that left ran"
    assert answer is None or answer.startswith(b"HTTP/1.1 503 "), answer


def test_an_attach_whose_client_has_gone_does_not_undo_a_later_stop(world):
    """Adversarial where: an attach that a stop overtook is started again for a
    client that left, and serves the project that was stopped."""
    first = world.start(world.project())
    main = world.read_record()["port"]
    world.attach(world.project())
    port, secret = first.port, first.secret
    sock = socket.create_connection(("127.0.0.1", main), timeout=10)
    try:
        request = make_attach_request(world, first.vault)
        with reviewserve.hold_file_lock(world.home / PORT_LOCK, 5):
            sock.sendall(request)
            time.sleep(0.3)
            sock.close()
            time.sleep(0.3)
            assert world.stop(first) == 200
    finally:
        sock.close()
    time.sleep(2.0)
    assert not proves(port, secret), "the stopped project is served again"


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


# -- the guards ---------------------------------------------------------------

HOOKS = ("fault-panic-loop", "fault-panic-serve", "fault-panic-timer", "fault-panic-attach", "fault-slow-attach",
         "fault-slow-look")


def named_project(world, name):
    """A copy of the template in a folder called `name`, which names a fault to
    the test build."""
    project = world.project()
    folder = project.folder.with_name(name)
    project.folder.rename(folder)
    project.folder, project.vault = folder, folder / ".compass"
    return project


def assert_lives(world, process, other):
    """The service still runs, and `other` answers `/ping` and reads its files."""
    worst, proved = sample_ping(other, 1.0)
    assert process.poll() is None, f"the panic ended the service (exit {process.poll()})"
    assert proved and worst < BAR, f"/ping of the other project: worst {worst:.3f} s, proved {proved}"
    assert open_events(world, other) == 200


def test_a_panic_of_the_loop_at_a_request_stays_its_projects(world, start_faulty):
    """Adversarial where: the work the loop does for a request of a project runs
    unguarded, so its panic ends the process."""
    project, other = world.project(), world.project()
    process = start_faulty(project)
    world.attach(other)

    assert open_events(world, project, "fault-panic-loop", seconds=5.0) == 500

    assert_lives(world, process, other)
    assert open_events(world, project) == 200
    assert holds_panic(read_log(project_log(project)), "fault-panic-loop")


@pytest.mark.parametrize("name", ["fault-panic-serve", "fault-panic-attach"])
def test_a_panic_of_an_attach_refuses_that_attach_alone(world, start_faulty, name):
    """Adversarial where: the attach thread, or the loop as it adds the project,
    runs unguarded, so a panic ends the process; or the half-added project keeps
    its claim or its port, and the next attach is answered another way."""
    other = world.project()
    bad = named_project(world, name)
    process = start_faulty(other)

    assert [timed_attach(world, bad.vault)[0] for _ in range(2)] == [500, 500]

    assert_lives(world, process, other)
    assert holds_panic(read_log(project_log(bad)), name)


def test_a_panic_of_a_timer_stays_its_projects(world, start_faulty):
    """Adversarial where: the timers of a project run unguarded, so a panic in one
    ends the process."""
    other = world.project()
    timed = named_project(world, "fault-panic-timer")
    process = start_faulty(other, "--watch-release-seconds", "1", "--idle-release-seconds", "1")
    world.attach(timed)

    assert wait_until(lambda: "fault-panic-timer" in read_log(project_log(timed)), 10), "no timer ran"

    assert_lives(world, process, other)
    assert holds_panic(read_log(project_log(timed)), "fault-panic-timer")

    connect_page(world, timed).leave()

    assert wait_until(lambda: try_rename(timed.folder), 10), "the folder stays watched after the panic"


def test_an_attach_of_reads_each_within_their_limit_is_given_up(world, start_faulty):
    """Adversarial where: only each read of an attach is limited, so a folder that
    answers every read just in time holds the attach past any limit."""
    other = world.project()
    slow = named_project(world, "fault-slow-attach")
    process = start_faulty(other)

    status, body, seconds = timed_attach(world, slow.vault)

    assert (status, b"reachable" in body, seconds < 3.0) == (503, True, True), (status, body, seconds)
    assert_lives(world, process, other)


def test_the_release_binaries_hold_no_hook_id(fault_build):
    """Adversarial where: a hook is compiled outside the feature, so a folder name
    or a review id can crash a user's service."""
    test_build = fault_build.read_bytes()
    assert all(name.encode("ascii") in test_build for name in HOOKS), "an id is missing from the test build"
    manifest = json.loads((servicebin.SERVICE / "bin" / "manifest.json").read_text(encoding="utf-8"))
    for binary in [*(servicebin.SERVICE / "bin" / entry["file"] for entry in manifest.values()),
                   servicebin.build_host_binary()]:
        held = [name for name in HOOKS if name.encode("ascii") in binary.read_bytes()]
        assert not held, f"{binary} holds {held}"


# -- attaches that run side by side -------------------------------------------

def attach_at_once(world, vaults, limit=40):
    """The attaches of `vaults`, started together: `(status, seconds)` of each."""
    results = {}
    threads = [threading.Thread(target=patient_attach, args=(world, vault, results, number), daemon=True)
               for number, vault in enumerate(vaults)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(limit)
    return [results.get(number, (None, None)) for number in range(len(vaults))]


def test_many_projects_attached_at_once_each_get_a_port_of_their_own(world):
    """Adversarial where: two attach threads choose the same port, or one writes
    the port record over the entry of another."""
    first = world.project()
    world.start(first)
    projects = [world.project() for _ in range(30)]
    # Every copy of the template names one port in its `serve.json`.
    results = attach_at_once(world, [project.vault for project in projects])

    assert [status for status, _ in results] == [200] * 30, results
    everyone = [first, *projects]
    assert len({project.port for project in everyone}) == 31
    assert len({project.secret for project in everyone}) == 31
    assert all(project.answers() for project in everyone)
    assert [world.read_recorded_port(project.vault) for project in everyone] == [p.port for p in everyone]


def test_one_project_attached_at_once_under_many_spellings_is_served_once(world):
    """Adversarial where: two spellings of one vault run side by side and each
    adds the project, so it gets two ports, or a waiting spelling is never
    answered."""
    first, project = world.project(), world.project()
    world.start(first)
    vault = str(project.vault)
    name = project.folder.name
    spellings = [vault, vault + os.sep, str(project.folder / ".." / name / ".compass"),
                 str(project.folder / "." / ".compass")]
    if os.name == "nt":
        spellings += [vault.upper(), vault.replace("\\", "/")]

    results = attach_at_once(world, spellings * 3)

    assert [status for status, _ in results] == [200] * len(results), results
    port, secret = project.port, project.secret
    assert proves(port, secret)
    time.sleep(0.5)
    assert (project.port, project.secret) == (port, secret)
    assert world.stop(project) == 200
    assert wait_until(lambda: not proves(port, secret), 5), "a second listener of the project is left"


@WINDOWS_ONLY
def test_a_spelling_waiting_behind_a_given_up_attach_is_refused_and_may_attach_later(world, block):
    """Adversarial where: a thread that waits for its turn behind a given-up
    attach is never answered, or the claim on the project outlives both."""
    first, mute = world.project(), world.project()
    world.start(first)
    silent = block(serve_json(mute), b"{}")
    other = str(mute.folder / ".." / mute.folder.name / ".compass")

    results = attach_at_once(world, [mute.vault, other], limit=10)

    assert [status for status, _ in results] == [503, 503], results
    assert max(seconds for _, seconds in results) < 4.0, results
    silent.release()
    assert wait_until(lambda: timed_attach(world, other)[0] == 200, 10), "the project cannot be attached later"
    assert mute.answers()


# -- what a hung folder leaves behind -----------------------------------------

# The longest a healthy attach may take beside a recorded project that does not answer.
UNDELAYED = 0.4


@WINDOWS_ONLY
def test_a_hung_recorded_project_adds_no_wait_to_another_projects_attach(world, tmp_path):
    """Adversarial where: an attach waits for the folder of a project it has
    nothing to do with."""
    first = world.project()
    world.start(first)
    second = world.project()
    link = tmp_path / "linked"
    share = rf"\\192.0.2.{random.randint(1, 254)}\share"
    try:
        link.symlink_to(share, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"this account cannot make a directory symlink: {error}")
    try:
        plain_new = timed_attach(world, second.vault)[2]
        plain_known = timed_attach(world, second.vault)[2]
        ports = world.read_ports()
        ports[str(link / "project" / ".compass")] = first.port + 30
        (world.home / PORT_RECORD).write_text(json.dumps(ports), encoding="utf-8")

        status, _, new = timed_attach(world, world.project().vault)
        again, _, known = timed_attach(world, second.vault)

        print(f"attach s, new {plain_new:.3f} -> {new:.3f}, known {plain_known:.3f} -> {known:.3f}")
        assert (status, again) == (200, 200)
        assert max(new, known) < UNDELAYED, f"new project {new:.3f} s, known project {known:.3f} s"
    finally:
        link.rmdir()


@WINDOWS_ONLY
def test_repeated_attaches_of_a_hung_folder_keep_a_bounded_number_of_threads(world, block):
    """Adversarial where: the report of a folder that does not answer starts a
    thread that waits in that folder, one more with every attach."""
    first, mute = world.project(), world.project()
    world.start(first)
    pid = world.read_record()["pid"]
    block(serve_json(mute), b"{}")
    log = block(project_log(mute), b"an older line\n")
    threads, _ = settle(pid)

    counts = []
    for _ in range(3):
        assert [timed_attach(world, mute.vault)[0] for _ in range(6)] == [503] * 6
        counts.append(settle(pid)[0])

    print(f"threads before {threads}, after 6, 12, 18 given-up attaches {counts}")
    log.release()
    assert counts[-1] <= threads + 3, f"{threads} threads before, {counts} after 6, 12 and 18 attaches"


@WINDOWS_ONLY
def test_attaches_beside_a_hung_recorded_project_leave_a_bounded_number_of_threads(world, tmp_path):
    """Adversarial where: the thread that looks at a recorded project outlives
    its wait, one more with every attach of any project."""
    first, second = world.project(), world.project()
    world.start(first)
    world.attach(second)
    pid = world.read_record()["pid"]
    threads, _ = settle(pid)
    link = tmp_path / "linked"
    share = rf"\\192.0.2.{random.randint(1, 254)}\share"
    try:
        link.symlink_to(share, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"this account cannot make a directory symlink: {error}")
    try:
        ports = world.read_ports()
        ports[str(link / "project" / ".compass")] = first.port + 30
        (world.home / PORT_RECORD).write_text(json.dumps(ports), encoding="utf-8")

        assert [timed_attach(world, second.vault)[0] for _ in range(20)] == [200] * 20
        during = count_threads_and_handles(pid)[0]
        time.sleep(25.0)
        later = count_threads_and_handles(pid)[0]

        print(f"threads before {threads}, after 20 attaches {during}, 25 s later {later}")
        assert during <= threads + 3, f"{threads} threads before, {during} after 20 attaches, {later} 25 s later"
    finally:
        link.rmdir()


def test_a_deleted_project_behind_a_link_gives_up_its_port(world, tmp_path):
    """Adversarial where: a recorded project that no attach waits for is never
    looked at, so the record only grows and the port of a project that is gone
    stays reserved."""
    first = world.start(world.project())
    real = tmp_path / "real"
    (real / "project").mkdir(parents=True)
    link = tmp_path / "linked"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"this account cannot make a directory symlink: {error}")
    recorded = str(link / "project" / ".compass")
    ports = world.read_ports()
    ports[recorded] = first.port + 1
    (world.home / PORT_RECORD).write_text(json.dumps(ports), encoding="utf-8")

    world.attach(world.project())

    assert wait_until(lambda: recorded not in world.read_ports(), 10), "the gone project stays recorded"
    assert world.attach(world.project()).port == first.port + 1


def link_to(link, target):
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"this account cannot make a directory symlink: {error}")
    return link


def add_to_record(world, **entries):
    """Writes the port record again with `entries`, vault folder to port, after
    those it holds."""
    held = {**world.read_ports(), **entries}
    (world.home / PORT_RECORD).write_text(json.dumps(held), encoding="utf-8")


def test_a_gone_project_is_dropped_though_another_entry_is_written_during_the_look(world, tmp_path):
    """Adversarial where: any write of the record between the look and the write
    cancels every removal, so a record that others write keeps its gone
    projects."""
    world.start(world.project())
    (tmp_path / "plain" / "project").mkdir(parents=True)
    gone = str(tmp_path.resolve() / "plain" / "project" / ".compass")
    other = str(tmp_path.resolve() / "away" / "project" / ".compass")
    add_to_record(world, **{gone: world.first_port + 30})
    newcomer = world.project()
    results = {}

    with reviewserve.hold_file_lock(world.home / PORT_LOCK, 5):
        thread = threading.Thread(target=patient_attach, args=(world, newcomer.vault, results, "new"), daemon=True)
        thread.start()
        time.sleep(1.0)
        add_to_record(world, **{other: world.first_port + 31})

    thread.join(20)
    held = world.read_ports()
    assert (results["new"][0], gone in held, other in held) == (200, False, True), held


@WINDOWS_ONLY
def test_a_linked_project_that_does_not_answer_keeps_no_other_gone_one_recorded(world, tmp_path):
    """Adversarial where: the projects behind a link are looked at one after
    another, so one that does not answer keeps every later one recorded."""
    world.start(world.project())
    (tmp_path / "real" / "project").mkdir(parents=True)
    mute = link_to(tmp_path / "mute", rf"\\192.0.2.{random.randint(1, 254)}\share")
    real = link_to(tmp_path / "linked", tmp_path / "real")
    try:
        hung, gone = (str(link / "project" / ".compass") for link in (mute, real))
        add_to_record(world, **{hung: world.first_port + 30})
        add_to_record(world, **{gone: world.first_port + 31})

        world.attach(world.project())

        assert wait_until(lambda: gone not in world.read_ports(), 10), "the gone project stays recorded"
        assert hung in world.read_ports()
    finally:
        mute.rmdir()
        real.rmdir()


def test_a_project_that_comes_back_during_the_look_behind_a_link_keeps_its_entry(world, tmp_path):
    """Adversarial where: the look finds a project gone, the project comes back
    and records the port it had, and the look then drops the live entry."""
    first = world.start(world.project())
    (tmp_path / "real" / "project").mkdir(parents=True)
    link = link_to(tmp_path / "linked", tmp_path / "real")
    try:
        recorded = str(link / "project" / ".compass")
        add_to_record(world, **{recorded: world.first_port + 30})
        results = {}

        # A second attach of a served project writes the record as it was.
        with reviewserve.hold_file_lock(world.home / PORT_LOCK, 5):
            thread = threading.Thread(target=patient_attach, args=(world, first.vault, results, "again"),
                                      daemon=True)
            thread.start()
            time.sleep(1.0)
            (tmp_path / "real" / "project" / ".compass").mkdir()
            add_to_record(world)

        thread.join(20)
        time.sleep(2.0)
        assert results["again"][0] == 200
        assert recorded in world.read_ports(), "the entry of a project that came back was dropped"
    finally:
        link.rmdir()


@pytest.mark.parametrize("healthy", [3, 4, 40])
def test_a_gone_linked_project_recorded_after_healthy_ones_is_dropped(world, tmp_path, healthy):
    """Adversarial where: only so many looks behind a link run at once and the
    rest are skipped in record order, so a gone project recorded after many
    present ones is never looked at."""
    world.start(world.project())
    real = tmp_path / "real"
    for number in range(healthy):
        (real / f"p{number:02d}" / ".compass").mkdir(parents=True)
    (real / "gone").mkdir(parents=True)
    link = link_to(tmp_path / "linked", real)
    try:
        add_to_record(world, **{str(link / f"p{number:02d}" / ".compass"): world.first_port + 100 + number
                                for number in range(healthy)})
        gone = str(link / "gone" / ".compass")
        add_to_record(world, **{gone: world.first_port + 99})
        newcomers = [world.project() for _ in range(10)]

        attaches = 0
        for project in newcomers:
            world.attach(project)
            attaches += 1
            if wait_until(lambda: gone not in world.read_ports(), 0.5):
                break

        print(f"{healthy} healthy linked projects: gone entry dropped after {attaches} attach(es): "
              f"{gone not in world.read_ports()}")
        assert gone not in world.read_ports(), f"the gone project stays recorded after {attaches} attaches"
        assert len([held for held in world.read_ports() if "linked" in held]) == healthy
    finally:
        link.rmdir()


def test_a_look_held_by_its_folder_stops_no_other_look(world, start_faulty, tmp_path):
    """Adversarial where: the look that attaches wait for is held by one folder,
    and no gone project, behind a link or not, is dropped while it is."""
    other = world.project()
    start_faulty(other)
    (tmp_path / "fault-slow-look").mkdir()
    (tmp_path / "plain" / "project").mkdir(parents=True)
    (tmp_path / "real" / "project").mkdir(parents=True)
    link = link_to(tmp_path / "linked", tmp_path / "real")
    try:
        here = tmp_path.resolve()
        held = str(here / "fault-slow-look" / ".compass")
        gone = [str(here / "plain" / "project" / ".compass"), str(link / "project" / ".compass")]
        add_to_record(world, **{held: world.first_port + 40})
        add_to_record(world, **{gone[0]: world.first_port + 41})
        add_to_record(world, **{gone[1]: world.first_port + 42})

        world.attach(world.project())
        world.attach(world.project())

        assert wait_until(lambda: not set(gone) & set(world.read_ports()), 10), world.read_ports()
        assert held in world.read_ports()
    finally:
        link.rmdir()


def test_a_project_that_comes_back_before_its_removal_keeps_its_entry(world, tmp_path):
    """Adversarial where: the look finds a project gone, the project comes back
    and records the port it had, and the attach then drops the live entry."""
    first = world.start(world.project())
    (tmp_path / "plain" / "project").mkdir(parents=True)
    recorded = str(tmp_path.resolve() / "plain" / "project" / ".compass")
    add_to_record(world, **{recorded: world.first_port + 30})
    results = {}

    with reviewserve.hold_file_lock(world.home / PORT_LOCK, 5):
        thread = threading.Thread(target=patient_attach, args=(world, first.vault, results, "again"), daemon=True)
        thread.start()
        time.sleep(1.0)
        (tmp_path / "plain" / "project" / ".compass").mkdir()
        add_to_record(world)

    thread.join(20)
    assert results["again"][0] == 200
    assert recorded in world.read_ports(), "the entry of a project that came back was dropped"


def test_a_queue_of_many_gone_and_present_projects_empties_and_drops_only_the_gone(world, tmp_path):
    """Adversarial where: a thread of the queue ends with looks left, or looks
    that write the record at once undo one another, so gone projects stay, a
    present one is dropped, or threads are left behind."""
    world.start(world.project())
    pid = world.read_record()["pid"]
    real = tmp_path / "real"
    for number in range(10):
        (real / f"p{number:02d}" / ".compass").mkdir(parents=True)
        (tmp_path / "plain" / f"p{number:02d}" / ".compass").mkdir(parents=True)
    for number in range(40):
        (real / f"g{number:02d}").mkdir(parents=True)
        (tmp_path / "plain" / f"g{number:02d}").mkdir(parents=True)
    link = link_to(tmp_path / "linked", real)
    try:
        plain = tmp_path.resolve() / "plain"
        present = [str(base / f"p{n:02d}" / ".compass") for base in (link, plain) for n in range(10)]
        gone = [str(base / f"g{n:02d}" / ".compass") for base in (link, plain) for n in range(40)]
        add_to_record(world, **{vault: world.first_port + 100 + n for n, vault in enumerate(present + gone)})
        threads, _ = settle(pid)

        for attaches in range(1, 7):
            world.attach(world.project())
            if wait_until(lambda: not set(gone) & set(world.read_ports()), 3):
                break

        held = world.read_ports()
        left = [vault for vault in gone if vault in held]
        print(f"80 gone of 100 recorded: {len(left)} left after {attaches} attach(es)")
        assert not left, f"{len(left)} gone projects stay recorded after {attaches} attaches"
        assert all(vault in held for vault in present), "a present project was dropped"
        after = settle(pid)[0]
        assert after <= threads + 1, f"{threads} threads before, {after} after"
    finally:
        link.rmdir()
