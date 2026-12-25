"""A fault or a slow folder of one project stops no other, and leaves a log.

The service runs as a process and is reached over HTTP and through its files.

Two builds are used. The release build meets real faults of a folder: a file
whose open does not return (an oplock on Windows, a named pipe elsewhere), a
thousand reviews, a lock another process holds, an attach that fails. The test
build is `cargo build --release --features fault-injection`; in it a review id
names a fault, as `FAULTS` lists them.

    <vault>/tmp/review-service.log          the log of one project
    <COMPASS_HOME>/review-service-YYYY-MM.log   the log of the process

Adversarial themes: a project's file read on the loop thread; one worker or one
attach queue shared by all projects; a project that could not be read taken as
one with no open review; a panic that ends a thread and nothing replaces it; a
lock left poisoned; a panic with no log; a log that grows without end or is
moved when it must stay.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from tests import servicebin  # noqa: E402
from tests.test_review_serve import free_start_port, http_request, token_for  # noqa: E402
from tests.test_review_serve_projects import (  # noqa: E402
    MACHINE_RECORD,
    NO_WINDOW,
    WINDOWS_ONLY,
    connect_page,
    proves,
    renames_within,
    template,  # noqa: F401  (fixture)
    wait_until,
    world,  # noqa: F401  (fixture)
)

# The longest `/ping` of a project may take while another project is in trouble.
BAR = 0.2
# The longest an attach of a folder that does not answer may take.
CHECK_BAR = 2.5
LOG_BYTES = 256 * 1024
FEATURE = "fault-injection"
FAULTS = {
    "handler": "fault-panic-handler",   # the handler of a request for this review panics
    "list": "fault-panic-list",         # the reading of this review's request file panics
    "locked": "fault-panic-locked",     # the handler panics while it holds the project table's lock
    "watch": "fault-panic-watch",       # a change of a file with this name panics the watch thread
    "process": "fault-panic-process",   # this review asked on the main port panics outside every project
    "sleep": "fault-sleep-list",        # the reading of this review's request file sleeps 30 s
}
SOURCE_LINE = re.compile(r"[\w.:\\/-]*\.rs:\d+(?::\d+)?")
TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:?\d\d)?")


# -- logs ---------------------------------------------------------------------

def read_log(path):
    return path.read_bytes().decode("utf-8", "replace") if path.is_file() else ""


def project_log(project):
    return project.vault / "tmp" / "review-service.log"


def month_log(world):
    return world.home / f"review-service-{time.strftime('%Y-%m')}.log"


def holds_panic(text, fault):
    """Whether `text` holds the message of the panic `fault` names and the
    source file and line of a panic."""
    return fault in text and SOURCE_LINE.search(text) is not None


def is_named_unreachable(world, project):
    """Whether a log says that `project` is not reachable."""
    if "reachable" in read_log(project_log(project)).lower():
        return True
    return any("reachable" in line.lower() and project.folder.name in line
               for line in read_log(month_log(world)).splitlines())


# -- calls --------------------------------------------------------------------

def sample_ping(project, seconds, until=None):
    """`(worst time, whether every answer proved)` of `/ping` on `project`,
    asked for `seconds` and then while `until()` is false, at most 60 s."""
    started = time.monotonic()
    worst, proved = 0.0, True
    port, secret = project.port, project.secret
    while True:
        asked = time.monotonic()
        proved = proves(port, secret) and proved
        now = time.monotonic()
        worst = max(worst, now - asked)
        over = now - started >= seconds and (until is None or until())
        if over or not proved or now - started > 60:
            return worst, proved
        time.sleep(0.01)


def events_path(project, rid):
    return f"/r/{rid}/1/{token_for(project.secret, rid)}/events"


def live_path(project, rid):
    return f"/r/{rid}/{token_for(project.secret, rid)}/live?page=abcdefgh1234"


def read_held_status(held, seconds):
    held.read_until(b"\r\n", seconds)
    words = held.received.split(b"\r\n")[0].split()
    return int(words[1]) if len(words) > 1 else None


def open_events(world, project, rid=None, seconds=1.0):
    """The status of a new event stream of `project`, which is closed again;
    None when none came within `seconds`."""
    held = world.hold(project.port, events_path(project, rid or project.rid))
    status = read_held_status(held, seconds)
    held.leave()
    return status


def timed_attach(world, vault):
    """`(status, body, seconds)` of a proved attach; a call with no answer has
    the status None."""
    started = time.monotonic()
    try:
        status, _, body = world.attach_body(json.dumps({"vault": str(vault)}).encode("utf-8"))
    except OSError:
        status, body = None, b""
    return status, body, time.monotonic() - started


def in_thread(work):
    """Runs `work` on a thread; `(thread, list that gets its result)`."""
    result = []
    thread = threading.Thread(target=lambda: result.append(work()), daemon=True)
    thread.start()
    return thread, result


# -- reviews ------------------------------------------------------------------

def request_path(project, rid):
    return reviewlib.review_dir(project.vault) / f"{rid}.request.json"


def make_request(project, rid):
    """The bytes of a request file of a new review `rid`, a copy of the
    project's own."""
    body = json.loads(project.request_file().read_text(encoding="utf-8"))
    body["id"] = rid
    return json.dumps(body).encode("utf-8")


def add_review(project, rid):
    path = request_path(project, rid)
    path.write_bytes(make_request(project, rid))
    return path


# -- a file whose open does not return ----------------------------------------

class BlockedFile:
    """The file at `path`, holding `data`, whose open for reading waits until
    `release`. On Windows the lock is on the file before it comes to `path`, so
    no program reads `data` without waiting."""

    def __init__(self, path, data):
        self.path, self.data, self.handle = path, data, None
        if sys.platform != "win32":
            path.unlink(missing_ok=True)
            os.mkfifo(path)
            self.handle = True
            return
        self.path = path.with_name(path.name + ".held")
        self.path.write_bytes(data)
        self._take_oplock(access=0x80010000)  # GENERIC_READ and DELETE, which a rename needs
        self._rename(path)

    def _rename(self, path):
        """Move the file to `path` through the handle that has the lock: an open by
        name would break it."""
        import ctypes
        from ctypes import wintypes

        name = str(path)

        class RenameInfo(ctypes.Structure):
            _fields_ = [("flags", wintypes.DWORD), ("root", wintypes.HANDLE), ("length", wintypes.DWORD),
                        ("name", wintypes.WCHAR * (len(name) + 1))]

        # Replace the file that is there (1), also while a program has it open (2).
        info = RenameInfo(3, None, len(name) * 2, name)
        rename = self.kernel.SetFileInformationByHandle
        rename.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        deadline = time.monotonic() + 10
        while not rename(self.handle, 22, ctypes.byref(info), ctypes.sizeof(info)):  # FileRenameInfoEx
            error = ctypes.get_last_error()
            if time.monotonic() > deadline:
                self.release()
                raise ctypes.WinError(error)
            time.sleep(0.01)
        self.path = path

    def _take_oplock(self, access=0x80000000):  # GENERIC_READ
        import ctypes
        from ctypes import wintypes

        class Overlapped(ctypes.Structure):
            _fields_ = [("internal", ctypes.c_void_p), ("internal_high", ctypes.c_void_p),
                        ("offset", wintypes.DWORD), ("offset_high", wintypes.DWORD), ("event", wintypes.HANDLE)]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                           ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel = kernel
        deadline = time.monotonic() + 10
        while True:
            # Every share, OPEN_EXISTING, FILE_FLAG_OVERLAPPED.
            handle = kernel.CreateFileW(str(self.path), access, 7, None, 3, 0x40000000, None)
            self.overlapped = Overlapped()
            # FSCTL_REQUEST_BATCH_OPLOCK is granted when the call stays pending (997).
            done = kernel.DeviceIoControl(handle, 0x00090008, None, 0, None, 0, None, ctypes.byref(self.overlapped))
            if not done and ctypes.get_last_error() == 997:
                self.handle = handle
                return
            kernel.CloseHandle(handle)
            assert time.monotonic() < deadline, f"no oplock on {self.path}"
            time.sleep(0.1)

    def release(self):
        if self.handle is None:
            return
        if sys.platform == "win32":
            self.kernel.CloseHandle(self.handle)
        else:
            try:
                writer = os.open(self.path, os.O_WRONLY | os.O_NONBLOCK)
                os.write(writer, self.data)
                os.close(writer)
            except OSError:
                pass
            beside = self.path.with_name(self.path.name + ".new")
            beside.write_bytes(self.data)
            os.replace(beside, self.path)
        self.handle = None


@pytest.fixture
def block():
    """`block(path, data)` makes a `BlockedFile`, released at the test's end."""
    held = []

    def make(path, data):
        held.append(BlockedFile(path, data))
        return held[-1]

    yield make
    for blocked in held:
        blocked.release()


# -- the test build -----------------------------------------------------------

def load_build_script():
    spec = importlib.util.spec_from_file_location("compass_service_build", servicebin.BUILD_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def fault_build():
    """The host binary with the `fault-injection` feature, in a target folder of
    its own. A crate with no such feature gives a plain build, in which no
    review id names a fault."""
    cargo = shutil.which("cargo")
    if cargo is None:
        pytest.fail("cargo is not on PATH, so the test build cannot be made", pytrace=False)
    script = load_build_script()
    home = script.find_build_home()
    target = script.find_host_target()
    plain = script.find_target_dir(home)
    target_dir = plain.with_name(plain.name + "-faults")
    env = script.make_env(home)
    command = [cargo, "build", "--release", "--locked", "--target", target, "--target-dir", str(target_dir)]

    def build(extra):
        return subprocess.run([*command, *extra], cwd=str(servicebin.SERVICE), env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=900, creationflags=NO_WINDOW)

    done = build(["--features", FEATURE])
    if done.returncode and FEATURE in done.stderr and "feature" in done.stderr:
        done = build([])
    if done.returncode:
        pytest.fail(f"the test build failed:\n{done.stderr[-4000:]}", pytrace=False)
    binary = target_dir / target / "release" / (script.NAME + (".exe" if sys.platform == "win32" else ""))
    assert binary.is_file(), binary
    return binary


@pytest.fixture
def start_faulty(world, fault_build):
    """`start_faulty(project, *flags)` starts the test build on the world's home,
    as a child of this process so its exit code is read, attaches `project` and
    returns the process."""
    processes = []

    def start(project, *flags):
        argv = [*servicebin.build_command(fault_build), "serve", "--home", str(world.home),
                "--port", str(free_start_port(1)), *flags]
        process = subprocess.Popen(argv, cwd=str(world.home), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        processes.append(process)

        def is_up():
            try:
                record = world.read_record()
            except (OSError, ValueError):
                return False
            return record.get("pid") == process.pid and proves(record["port"], record["secret"])

        assert wait_until(is_up, 20), f"the test build did not start (exit {process.poll()})"
        world.attach(project)
        return process

    yield start
    for process in processes:
        if process.poll() is None:
            process.kill()
        process.wait(10)


def assert_serves(world, project, stream):
    """`project` answers `/ping` under the bar, keeps the stream it held, and
    reads its files for a new one."""
    worst, proved = sample_ping(project, 1.0)
    assert proved and worst < BAR, f"/ping of the other project: worst {worst:.3f} s, proved {proved}"
    assert not stream.ends(0.2), "the stream of the other project was ended"
    assert open_events(world, project) == 200, "the other project reads its files no more"


# -- a slow folder ------------------------------------------------------------

SHORT_IDLE = ("--watch-release-seconds", "1", "--idle-release-seconds", "3")


@pytest.mark.parametrize("trigger", ["events of the blocked review", "second attach", "last page leaves",
                                     "release timer", "a read that sleeps in the test build"])
def test_a_read_that_blocks_in_one_project_holds_up_no_other(world, block, request, trigger):
    """Adversarial where: one of the places that reads a project's files still
    runs on the loop thread, or on a worker two projects share; or a read past
    its deadline is taken as "no open review" and the project is released."""
    slow, other = world.project(), world.project()
    sleeps = trigger == "a read that sleeps in the test build"
    if sleeps:
        request.getfixturevalue("start_faulty")(slow)
    else:
        world.start(slow, *(SHORT_IDLE if trigger == "release timer" else ()))
    world.attach(other)
    stream = connect_page(world, other)
    page = connect_page(world, slow) if trigger == "last page leaves" else None

    rid = FAULTS["sleep"] if sleeps else "20990101T000000-blocked"
    if sleeps:
        add_review(slow, rid)
    else:
        blocked = block(request_path(slow, rid), make_request(slow, rid))
    if trigger in ("events of the blocked review", "a read that sleeps in the test build"):
        world.hold(slow.port, events_path(slow, rid))
    elif trigger == "second attach":
        in_thread(lambda: timed_attach(world, slow.vault))
    elif page is not None:
        page.leave()

    worst, proved = sample_ping(other, 5.0 if trigger == "release timer" else 2.0)
    assert proved and worst < BAR, f"/ping of the other project: worst {worst:.3f} s, proved {proved}"
    assert open_events(world, other) == 200, "the other project's reading waits on the blocked one"
    assert wait_until(lambda: is_named_unreachable(world, slow), 5), "no log names the project not reachable"

    assert slow.answers()
    if not sleeps:
        blocked.release()
        assert wait_until(lambda: open_events(world, slow, seconds=2.0) == 200, 10), (
            "the project does not serve again once its folder answers")


def test_a_folder_that_does_not_answer_an_attach_is_refused_in_time_and_holds_up_no_attach(world, block):
    """Adversarial where: one attach thread serves every project, so a folder
    that does not answer holds every later attach; or the check that ran late
    leaves the project recorded as attached with no listener, so it can never be
    attached again."""
    other = world.project()
    world.start(other)
    slow, third = world.project(), world.project()
    info = reviewlib.review_dir(slow.vault) / "serve.json"
    blocked = block(info, b"{}")

    attaching, result = in_thread(lambda: timed_attach(world, slow.vault))
    time.sleep(0.3)
    status, _, seconds = timed_attach(world, third.vault)
    assert (status, seconds < CHECK_BAR) == (200, True), f"another project's attach: {status} after {seconds:.2f} s"
    worst, proved = sample_ping(other, 0.5)
    assert proved and worst < BAR, f"/ping of the other project: worst {worst:.3f} s, proved {proved}"

    attaching.join(20)
    assert result, "the attach of the folder that does not answer never ended"
    status, body, seconds = result[0]
    assert status is not None and seconds <= CHECK_BAR, f"no answer in time: {status} after {seconds:.2f} s"
    assert b"reachable" in body.lower(), f"the answer does not say not reachable: {status} {body!r}"
    assert is_named_unreachable(world, slow), "no log names the project not reachable"

    blocked.release()
    assert wait_until(lambda: timed_attach(world, slow.vault)[0] == 200, 10), "the project cannot be attached later"
    assert slow.answers(), "attached, and no listener proves its secret"


def test_a_project_with_a_thousand_reviews_holds_up_no_other(world):
    """Adversarial where: the loop thread reads a large review folder, at the
    first attach or when a page comes or goes."""
    other, huge = world.project(), world.project()
    world.start(other)
    for number in range(1000):
        add_review(huge, f"20990101T000000-{number:04d}")

    attaching, result = in_thread(lambda: wait_until(lambda: timed_attach(world, huge.vault)[0] == 200, 30))
    worst, proved = sample_ping(other, 6.0, until=lambda: not attaching.is_alive())
    assert proved and worst < BAR, f"at the first attach: /ping of the other project took {worst:.3f} s"
    assert result == [True], "the large project is never attached"

    stream = world.hold(huge.port, events_path(huge, huge.rid))
    assert read_held_status(stream, 30) == 200, "the large project never serves a page"
    for _ in range(5):
        stream.leave()
        worst, proved = sample_ping(other, 0.5)
        assert proved and worst < BAR, f"as a page leaves: /ping of the other project took {worst:.3f} s"
        stream = world.hold(huge.port, events_path(huge, huge.rid))
        worst, proved = sample_ping(other, 0.5)
        assert proved and worst < BAR, f"as a page comes: /ping of the other project took {worst:.3f} s"
        assert read_held_status(stream, 30) == 200


@pytest.mark.parametrize("name", ["review-ports.lock", "serve.lock"])
def test_a_lock_another_process_holds_holds_up_no_other_project(world, name):
    """Adversarial where: the loop thread waits on a file lock that a Python
    writer holds."""
    locked, other = world.project(), world.project()
    world.start(locked)
    world.attach(other)
    stream = connect_page(world, other)
    page = connect_page(world, locked)
    path = world.home / name if name == "review-ports.lock" else reviewlib.review_dir(locked.vault) / name

    with reviewserve.hold_file_lock(path, 5):
        attaching, _ = in_thread(lambda: timed_attach(world, world.project().vault))
        page.leave()
        assert_serves(world, other, stream)
    attaching.join(20)
    assert locked.answers()


# -- a panic ------------------------------------------------------------------

@pytest.mark.parametrize("where", ["handler", "list", "locked", "list read by a timer"])
def test_a_panic_in_one_project_stops_no_other_and_is_logged(world, start_faulty, where):
    """Adversarial where: a panic ends the process or a thread that serves every
    project; its request is never answered; it leaves no trace or goes to
    another project's log; a lock it held stays poisoned; the project stays
    broken once its cause is gone."""
    faulty, other = world.project(), world.project()
    by_timer = where == "list read by a timer"
    fault = FAULTS["list" if by_timer else where]
    process = start_faulty(faulty, *(SHORT_IDLE if by_timer else ()))
    world.attach(other)
    stream = connect_page(world, other)

    path = None
    if where == "handler":
        held = world.hold(faulty.port, live_path(faulty, fault))
        assert read_held_status(held, 5) == 500, "the request that met the panic is not answered 500"
    else:
        path = add_review(faulty, fault)
        if not by_timer:
            held = world.hold(faulty.port, events_path(faulty, fault))
            assert read_held_status(held, 5) == 500, "the request that met the panic is not answered 500"

    assert wait_until(lambda: holds_panic(read_log(project_log(faulty)), fault), 8), (
        f"the project's log holds no panic with its file and line:\n{read_log(project_log(faulty))}")
    assert process.poll() is None, f"the panic ended the process with {process.returncode}"
    assert_serves(world, other, stream)
    assert fault not in read_log(project_log(other))

    if path is not None:
        path.unlink()
    assert open_events(world, faulty, seconds=3.0) == 200, "the project's next request does not read its files"
    assert timed_attach(world, faulty.vault)[0] == 200
    assert timed_attach(world, world.project().vault)[0] == 200, "no project can be attached after the panic"
    assert world.stop(faulty) == 200


def test_a_panic_in_the_watch_thread_stops_no_other_and_leaves_no_folder_held(world, start_faulty):
    """Adversarial where: a panic of the watch thread ends the process, ends the
    other project's stream, goes unlogged, or unwinds past the folder handles so
    that no project folder can be renamed again. On a system other than Windows
    the panic is in the callback of `notify`."""
    faulty, other = world.project(), world.project()
    process = start_faulty(faulty, "--watch-release-seconds", "1", "--idle-release-seconds", "60")
    world.attach(other)
    stream = connect_page(world, other)
    page = connect_page(world, faulty)
    fault = FAULTS["watch"]

    add_review(faulty, fault).unlink()

    assert wait_until(lambda: holds_panic(read_log(project_log(faulty)) + read_log(month_log(world)), fault), 5), (
        "no log holds the panic of the watch thread with its file and line")
    if sys.platform == "win32":
        text = read_log(project_log(faulty)) + read_log(month_log(world))
        assert "watch" in SOURCE_LINE.sub("", text).replace(fault, ""), "the log does not name the thread"
    assert process.poll() is None, f"the panic ended the process with {process.returncode}"
    assert_serves(world, other, stream)
    assert open_events(world, faulty, seconds=3.0) == 200

    page.leave()
    stream.leave()
    if sys.platform == "win32":
        for project in (other, faulty):
            assert renames_within(project.folder, 6), f"{project.folder.name} is still held after its pages left"


def test_a_panic_outside_a_project_ends_the_process_with_a_log_and_a_new_service_starts(world, start_faulty):
    """Adversarial where: every panic is caught, so a broken process lives on and
    nothing restarts it; it exits with another code; the trace goes nowhere; the
    month's log is moved aside to make room."""
    project = world.project()
    process = start_faulty(project)
    record = world.read_record()
    fault = FAULTS["process"]
    filler = b"an older line of the month\n" * 12000
    assert len(filler) > LOG_BYTES
    month_log(world).write_bytes(filler)

    held = world.hold(record["port"], f"/r/{fault}/{token_for(record['secret'], fault)}/live?page=abcdefgh1234")
    held.read_until(b"\r\n", 2)

    assert wait_until(lambda: process.poll() is not None, 10), "the process goes on after a panic outside a project"
    assert process.returncode == 1
    written = month_log(world).read_bytes()
    assert written.startswith(filler), "the month's log was moved or cut"
    assert not list(world.home.glob("review-service-*.log.*"))
    assert holds_panic(written[len(filler):].decode("utf-8", "replace"), fault), written[len(filler):]
    assert fault not in read_log(project_log(project))

    world.start(project)
    assert world.read_record()["pid"] != process.pid
    assert project.answers()


# -- the size of the logs -----------------------------------------------------

@pytest.mark.parametrize("size, moves", [(LOG_BYTES, True), (200 * 1024, False)])
def test_a_project_log_moves_aside_only_past_its_size(world, start_faulty, size, moves):
    """Adversarial where: the log grows without end, moves before 256 KB, loses
    the lines it held, or cannot move over the log moved before it."""
    project = world.project()
    start_faulty(project)
    log = project_log(project)
    former = log.with_name(log.name + ".1")
    filler = (b"x" * 63 + b"\n") * (size // 64)
    assert len(filler) == size
    log.write_bytes(filler)
    former.write_bytes(b"moved before\n")
    fault = FAULTS["handler"]

    held = world.hold(project.port, live_path(project, fault))
    read_held_status(held, 5)
    assert wait_until(lambda: fault in read_log(log), 5), "the fault is not in the project's log"

    if moves:
        assert former.read_bytes() == filler
        assert log.stat().st_size < LOG_BYTES
    else:
        assert former.read_bytes() == b"moved before\n"
        assert log.read_bytes().startswith(filler)


def test_a_fault_that_repeats_is_written_once_a_minute_with_its_count(world):
    """Adversarial where: each repeat writes a line, so a failing loop fills the
    disk; the repeats are dropped with no count; a different fault is silenced
    with them."""
    served = world.project()
    world.start(served)
    broken = world.project(bare=True)
    (broken.vault / "tmp").write_text("a file where a folder belongs", encoding="utf-8")
    other = world.project(bare=True)
    (other.vault / "tmp" / "review" / "serve.json").mkdir(parents=True)

    def lines():
        return read_log(month_log(world)).splitlines()

    def fail_attach(project):
        assert timed_attach(world, project.vault)[0] != 200, f"{project.folder.name} was attached"

    fail_attach(broken)
    assert wait_until(lambda: lines(), 5), "the month's log does not hold the process's own error"
    first = len(lines())
    started = time.monotonic()
    for _ in range(136):
        fail_attach(broken)
    assert time.monotonic() - started < 50, "the repeats took too long to fall in one minute"
    assert len(lines()) <= first + 1, f"136 repeats added {len(lines()) - first} lines"

    before = len(lines())
    fail_attach(other)
    assert wait_until(lambda: len(lines()) > before, 5), "a different fault is not written"

    time.sleep(max(0.0, started + 62 - time.monotonic()))
    fail_attach(broken)

    def gives_the_count():
        return any(re.search(r"\b13[678]\b", TIMESTAMP.sub("", line)) for line in lines())

    assert wait_until(gives_the_count, 5), "no line gives the count of the repeats:\n" + "\n".join(lines()[-5:])


# -- the builds ---------------------------------------------------------------

def test_only_the_test_build_holds_the_fault_hooks(world, fault_build):
    """Adversarial where: the feature is on by default or its hooks are compiled
    outside it, so a review id can crash a user's service."""
    marker = FEATURE.encode("ascii")
    marked = marker in fault_build.read_bytes()
    assert marked, "the test build holds no marker, so its absence shows nothing"
    manifest = json.loads((servicebin.SERVICE / "bin" / "manifest.json").read_text(encoding="utf-8"))
    released = [servicebin.SERVICE / "bin" / entry["file"] for entry in manifest.values()]
    assert len(released) == 5
    for binary in [*released, servicebin.build_host_binary()]:
        marked = marker in binary.read_bytes()
        assert not marked, f"{binary} holds the fault hooks"

    project = world.project()
    world.start(project)
    pid = json.loads((world.home / MACHINE_RECORD).read_text(encoding="utf-8"))["pid"]
    for name in ("list", "locked", "sleep"):
        add_review(project, FAULTS[name])
        assert open_events(world, project, FAULTS[name], seconds=2.0) == 200, f"the release build met {name}"
    assert project.answers() and world.read_record()["pid"] == pid
