"""The folder watch of the review service under churn, overflow and many holds.

The scenarios drive `selftest follow` with the standard library only, so that
the same ones run here and, as `python3 <this file> <linux binary> <folder>
<scenario>`, under WSL on its own file system. The last test holds folders
through the pages of a running service.

Adversarial themes: a watch lost to a folder remade faster than it is watched
again; one folder's end taking another's watch; a change that follows a burst or
dropped records and is never told; threads, handles or memory that stay after
their holds are gone.
"""

import os
import queue
import random
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WINDOWS = sys.platform == "win32"
START = 30.0
TOLD = 4.0


# ----- what a process holds

def count_resources(pid):
    """`(handles or descriptors, threads, private kilobytes)` of process `pid`."""
    if not WINDOWS:
        status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
        fields = dict(line.split(":", 1) for line in status.splitlines())
        return len(os.listdir(f"/proc/{pid}/fd")), int(fields["Threads"]), int(fields["VmRSS"].split()[0])
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in ("peak_ws", "ws", "peak_paged", "paged", "peak_nonpaged", "nonpaged",
                                                 "pagefile", "peak_pagefile", "private")]

    class Thread(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("thread", wintypes.DWORD),
                    ("owner", wintypes.DWORD), ("base", wintypes.LONG), ("delta", wintypes.LONG),
                    ("flags", wintypes.DWORD)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for name in ("GetProcessHandleCount", "K32GetProcessMemoryInfo", "CloseHandle", "Thread32First", "Thread32Next"):
        getattr(kernel, name).argtypes = None
    process = wintypes.HANDLE(kernel.OpenProcess(0x1000 | 0x0010, False, pid))
    assert process.value, f"cannot open process {pid}"
    handles, counters = wintypes.DWORD(), Counters(cb=ctypes.sizeof(Counters))
    assert kernel.GetProcessHandleCount(process, ctypes.byref(handles))
    assert kernel.K32GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb)
    kernel.CloseHandle(process)
    snapshot = wintypes.HANDLE(kernel.CreateToolhelp32Snapshot(0x4, 0))
    entry, threads = Thread(size=ctypes.sizeof(Thread)), 0
    more = kernel.Thread32First(snapshot, ctypes.byref(entry))
    while more:
        threads += entry.owner == pid
        more = kernel.Thread32Next(snapshot, ctypes.byref(entry))
    kernel.CloseHandle(snapshot)
    return handles.value, threads, counters.private // 1024


def set_suspended(process, suspended):
    if not WINDOWS:
        os.kill(process.pid, signal.SIGSTOP if suspended else signal.SIGCONT)
        return
    import ctypes
    from ctypes import wintypes

    call = ctypes.WinDLL("ntdll").NtSuspendProcess if suspended else ctypes.WinDLL("ntdll").NtResumeProcess
    assert call(wintypes.HANDLE(int(process._handle))) == 0


# ----- one `selftest follow`

class Follow:
    def __init__(self, command, root, folders, ready_within=START):
        self.process = subprocess.Popen([*command, "selftest", "follow", *map(str, folders)], cwd=str(root),
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        creationflags=NO_WINDOW)
        self.lines, self.seen = queue.Queue(), []
        for stream, mark in ((self.process.stdout, ""), (self.process.stderr, "stderr: ")):
            threading.Thread(target=self._read, args=(stream, mark), daemon=True).start()
        self.wait("ready", ready_within)

    def _read(self, stream, mark):
        for line in stream:
            self.lines.put(mark + line.decode("utf-8", "replace").rstrip("\r\n"))

    def wait(self, wanted, within=TOLD):
        """Takes lines until one is `wanted`, a line or a test of a line."""
        matches = wanted if callable(wanted) else wanted.__eq__
        end, before = time.monotonic() + within, len(self.seen)
        while True:
            try:
                line = self.lines.get(timeout=max(0.0, end - time.monotonic()))
            except queue.Empty:
                raise AssertionError(f"no {getattr(wanted, '__name__', wanted)!r} within {within} s; "
                                     f"got {self.seen[before:][-8:]}; before it {self.seen[:before][-8:]}") from None
            self.seen.append(line)
            if matches(line):
                return line

    def listen(self, quiet=0.7, longest=20.0):
        """The lines up to the first silence of `quiet` seconds."""
        got, end = [], time.monotonic() + longest
        while time.monotonic() < end:
            try:
                got.append(self.lines.get(timeout=quiet))
            except queue.Empty:
                break
        self.seen += got
        return got

    def send(self, line):
        self.process.stdin.write(f"{line}\n".encode("ascii"))
        self.process.stdin.flush()

    def write_is_told(self, number, folder, name, within=TOLD):
        (Path(folder) / name).write_bytes(b"x")
        self.wait(f"changed {number} {name}", within)

    def stderr(self):
        return [line for line in self.seen if line.startswith("stderr: ")]

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(10)


def remove(folder):
    """Removes `folder`, trying again while Windows still lists a removed file."""
    end = time.monotonic() + 5
    while True:
        try:
            shutil.rmtree(folder)
            return
        except OSError:
            assert time.monotonic() < end, f"{folder} stays"
            time.sleep(0.005)


def make(folder):
    end = time.monotonic() + 5
    while True:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            return
        except OSError:
            assert time.monotonic() < end, f"{folder} cannot be made"
            time.sleep(0.005)


def link_folder(target, link):
    if WINDOWS:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def remove_link(link):
    if WINDOWS:
        os.rmdir(link)
    else:
        os.unlink(link)


# ----- scenarios

def scenario_churn(command, root, follows):
    """A folder removed and made again in quick turns, some turns long enough
    for it to be watched in between."""
    folder, via, target = root / "reviews", root / "via", root / "target"
    make(folder)
    make(target)
    link_folder(target, via)
    follow = Follow(command, root, [folder, via])
    follows.append(follow)
    pick = random.Random(799)
    for turn in range(60):
        for held in (folder, target):
            remove(held)
        time.sleep(pick.choice([0, 0, 0.001, 0.01, 0.05]) if turn % 15 else 1.2)
        for held in (folder, target):
            make(held)
            if pick.random() < 0.5:
                (held / f"turn-{turn}.json").write_bytes(b"x")
        time.sleep(pick.choice([0, 0, 0.002, 0.02]) if turn % 20 != 7 else 1.3)
    follow.listen(quiet=2.5)
    assert follow.process.poll() is None, follow.seen[-10:]
    follow.write_is_told(0, folder, "last.json")
    follow.write_is_told(1, target, "last-linked.json")
    for number in (0, 1):
        told = [line for line in follow.seen if line in (f"lost {number}", f"watched {number}")]
        assert told.count(f"lost {number}") == told.count(f"watched {number}"), f"watch {number}: {told}"
        assert all(a != b for a, b in zip(told, told[1:])), f"watch {number} told twice: {told}"


def scenario_siblings(command, root, follows):
    """Folders under one parent, each removed and released at once, leave the
    watch of the folder beside them alone."""
    parent = root / "projects"
    keeper = parent / "keeper"
    make(keeper)
    others = [parent / f"other-{n:02d}" for n in range(60)]
    for folder in others:
        make(folder)
    follow = Follow(command, root, [keeper, *others])
    follows.append(follow)
    for number, folder in enumerate(others, 1):
        if number % 2:
            remove(folder)
            follow.send(f"release {number}")
        else:
            follow.send(f"release {number}")
            remove(folder)
    follow.listen(quiet=1.5)
    released = sum(line.startswith("released ") for line in follow.seen)
    assert released == len(others), f"{released} releases of {len(others)}"
    assert "lost 0" not in follow.seen, f"the folder beside was lost: {follow.seen[-12:]}; {follow.stderr()[:5]}"
    assert not follow.stderr(), follow.stderr()[:5]
    follow.write_is_told(0, keeper, "kept.json", within=1.0)


def scenario_parent_removed(command, root, follows):
    """Two folders of one parent that goes and comes back are both watched
    again, and the one removed alone does not end the other."""
    parent = root / "projects"
    first, second = parent / "one", parent / "two"
    make(first)
    make(second)
    follow = Follow(command, root, [first, second])
    follows.append(follow)
    remove(first)
    follow.wait("lost 0")
    follow.write_is_told(1, second, "still.json", within=1.0)
    assert "lost 1" not in follow.seen, follow.seen
    make(first)
    follow.wait("watched 0")
    for _ in range(3):
        remove(parent)
        follow.listen(quiet=0.3, longest=2)
        make(first)
        make(second)
        follow.listen(quiet=2.0)
        follow.write_is_told(0, first, f"one-{time.monotonic_ns()}.json")
        follow.write_is_told(1, second, f"two-{time.monotonic_ns()}.json")


def scenario_link_retargeted(command, root, follows):
    """A held link whose target goes, and which then points elsewhere, is
    watched where it points."""
    first, second, via = root / "first", root / "second", root / "via"
    make(first)
    make(second)
    link_folder(first, via)
    follow = Follow(command, root, [via])
    follows.append(follow)
    remove(first)
    follow.wait("lost 0")
    remove_link(via)
    time.sleep(1.5)
    link_folder(second, via)
    follow.wait("watched 0")
    follow.write_is_told(0, second, "elsewhere.json")


def scenario_burst(command, root, follows):
    """A change made at the end of a burst of a few thousand files is told, and
    so is a later one by its name."""
    folder = root / "reviews"
    make(folder)
    follow = Follow(command, root, [folder])
    follows.append(follow)
    for number in range(4000):
        (folder / f"burst-{number:05d}.json").write_bytes(b"x")
    (folder / "after.json").write_bytes(b"x")
    follow.wait(lambda line: line in ("changed 0 after.json", "changed 0 "), 30)
    follow.listen()
    follow.write_is_told(0, folder, "later.json", within=1.0)
    assert follow.process.poll() is None and not follow.stderr(), follow.stderr()[:5]


def scenario_overflow(command, root, follows):
    """Records the system drops while the service cannot run are told as any
    file, a folder removed in that time is told lost, and both folders are
    watched afterwards."""
    folder, gone = root / "reviews", root / "pages"
    make(folder)
    make(gone)
    follow = Follow(command, root, [folder, gone])
    follows.append(follow)
    set_suspended(follow.process, True)
    try:
        for number in range(3000 if WINDOWS else 20000):
            (folder / f"a-long-name-so-that-few-records-fill-the-buffer-{number:06d}.json").write_bytes(b"x")
        remove(gone)
    finally:
        set_suspended(follow.process, False)
    told = follow.listen(quiet=2.5, longest=60)
    assert "changed 0 " in told, f"the dropped records were not told: {len(told)} lines, last {told[-5:]}"
    assert "lost 1" in told, f"the removed folder was not told lost: {[s for s in told if ' 1' in s][-5:]}"
    make(gone)
    follow.wait("watched 1")
    follow.write_is_told(0, folder, "after.json")
    follow.write_is_told(1, gone, "back.json")


def scenario_absent_for_a_while(command, root, follows):
    """A held folder that is not there for several retries, or is a file, is
    watched once it is a folder, and the retries keep nothing."""
    deep, filed, dropped = root / "a" / "b" / "c", root / "filed", root / "dropped"
    filed.write_bytes(b"x")
    follow = Follow(command, root, [deep, filed, dropped])
    follows.append(follow)
    time.sleep(2.5)
    early = count_resources(follow.process.pid)
    time.sleep(5.0)
    late = count_resources(follow.process.pid)
    assert late[0] <= early[0] + 2 and late[1] <= early[1] + 1, f"retries keep things: {early} then {late}"
    assert not follow.listen(quiet=0.3, longest=1), follow.seen
    follow.send("release 2")
    follow.wait("released 2")
    make(deep)
    filed.unlink()
    make(filed)
    make(dropped)
    wanted = {"watched 0", "watched 1"}
    for _ in range(2):
        wanted.discard(follow.wait(lambda line: line in wanted))
    follow.write_is_told(0, deep, "deep.json", within=1.0)
    follow.write_is_told(1, filed, "filed.json", within=1.0)
    (dropped / "no.json").write_bytes(b"x")
    assert not [s for s in follow.listen(quiet=1.5) if s.startswith(("watched 2", "changed 2"))], follow.seen


def scenario_released_folders(command, root, follows):
    """Hundreds of folders released, each also held twice, leave the threads and
    handles of a service that holds one."""
    folders = ["keeper"] + [f"f{n:03d}" for n in range(300)]
    for name in folders:
        make(root / name)
    alone = Follow(command, root, ["keeper"])
    follows.append(alone)
    alone.listen()
    base = count_resources(alone.process.pid)
    alone.close()
    follow = Follow(command, root, folders + folders[1:])
    follows.append(follow)
    follow.listen()
    held = count_resources(follow.process.pid)
    for number in range(1, len(folders) * 2 - 1):
        follow.send(f"release {number}")
    follow.listen(quiet=2.0)
    after = count_resources(follow.process.pid)
    print(f"one held {base}; 301 held {held}; released {after}")
    assert after[0] <= base[0] + 4, f"handles: one held {base}, 301 held {held}, released {after}"
    assert after[1] <= base[1], f"threads: one held {base}, 301 held {held}, released {after}"
    for name in folders[1:]:
        (root / name).rename(root / f"{name}-moved")
    follow.write_is_told(0, root / "keeper", "kept.json", within=1.0)


def scenario_nested(command, root, follows):
    """A held folder inside a held folder goes alone, then with its parent, and
    both are watched again each time."""
    outer, inner = root / "review", root / "review" / "pages"
    make(inner)
    follow = Follow(command, root, [outer, inner])
    follows.append(follow)
    remove(inner)
    follow.wait("lost 1")
    make(inner)
    follow.wait("watched 1")
    follow.write_is_told(1, inner, "inner.json")
    follow.write_is_told(0, outer, "outer.json")
    assert "lost 0" not in follow.seen, follow.seen
    remove(outer)
    follow.listen(quiet=1.0)
    make(inner)
    follow.listen(quiet=2.5)
    follow.write_is_told(1, inner, "inner-again.json")
    follow.write_is_told(0, outer, "outer-again.json")


def scenario_renamed_aside(command, root, follows):
    """A held folder renamed away, with a new one made in its place, is watched
    in its place."""
    folder = root / "reviews"
    make(folder)
    follow = Follow(command, root, [folder])
    follows.append(follow)
    folder.rename(root / "reviews-old")
    make(folder)
    time.sleep(2.5)
    follow.listen()
    follow.write_is_told(0, folder, "new.json")


def open_folder(folder):
    """A handle on `folder` that lets others remove it; returns how to close it."""
    if not WINDOWS:
        number = os.open(folder, os.O_RDONLY)
        return lambda: os.close(number)
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel.CreateFileW(str(folder), 0x80000000, 7, None, 3, 0x02000000, None))
    return lambda: kernel.CloseHandle(handle)


def scenario_removed_while_open(command, root, follows):
    """A held folder removed while another program still has it open, and made
    again, is watched again."""
    folder = root / "reviews"
    make(folder)
    follow = Follow(command, root, [folder])
    follows.append(follow)
    close = open_folder(folder)
    try:
        folder.rmdir()
        make(folder)
        time.sleep(2.5)
        follow.listen()
        follow.write_is_told(0, folder, "new.json")
    finally:
        close()


def scenario_overflow_with_many_folders(command, root, follows):
    """After dropped records, every one of many held folders that is told lost
    is told watched again."""
    folders = [root / f"f{n:03d}" for n in range(200)]
    for folder in folders:
        make(folder)
    follow = Follow(command, root, folders)
    follows.append(follow)
    set_suspended(follow.process, True)
    try:
        for number in range(3000 if WINDOWS else 20000):
            (folders[0] / f"a-long-name-so-that-few-records-fill-the-buffer-{number:06d}.json").write_bytes(b"x")
    finally:
        set_suspended(follow.process, False)
    started = time.monotonic()
    told = follow.listen(quiet=3.0, longest=60)
    lost = {line.split()[1] for line in told if line.startswith("lost ")}
    watched = {line.split()[1] for line in told if line.startswith("watched ")}
    print(f"{len(lost)} lost, {len(watched)} watched again, after {time.monotonic() - started - 3:.1f} s; "
          f"stderr {follow.stderr()[:3]}")
    assert lost == watched, f"{len(lost)} lost, {len(watched)} watched again"
    for number in (0, 100, 199):
        follow.write_is_told(number, folders[number], "after.json", within=1.0)


def scenario_folders_that_never_answer(command, root, follows):
    """Shares of addresses that never answer keep at most 16 opening threads,
    and a change in a folder held beside them is told."""
    keeper = root / "keeper"
    make(keeper)
    # 192.0.2.0/24 is kept for documentation: nothing answers there, and an open fails after about 21 s.
    dead = [rf"\\192.0.2.{n}\share\pages" for n in range(1, 25)]
    started = time.monotonic()
    follow = Follow(command, root, [keeper, *dead], ready_within=200)
    follows.append(follow)
    print(f"ready after {time.monotonic() - started:.0f} s")
    assert time.monotonic() - started > 20, "the shares answered, so no open had to wait"
    peak, waits = 0, []
    end = time.monotonic() + 75
    turn = 0
    while time.monotonic() < end:
        written = time.monotonic()
        (keeper / f"k{turn}.json").write_bytes(b"x")
        follow.wait(f"changed 0 k{turn}.json", 15)
        waits.append(time.monotonic() - written)
        for _ in range(10):
            peak = max(peak, count_resources(follow.process.pid)[1])
            time.sleep(0.2)
        turn += 1
    print(f"most threads {peak}; {turn} changes told, slowest {max(waits):.1f} s")
    # The main, stdin and watch threads, and those the system adds, beside the opening ones.
    assert peak <= 16 + 8, f"{peak} threads"
    # A share that has not answered is told watched, and lost when its open fails.
    assert "lost 0" not in follow.seen and not [line for line in follow.seen if line.startswith("changed ")
                                               and not line.startswith("changed 0 ")], follow.seen[-10:]


SCENARIOS = {name[len("scenario_"):]: body for name, body in dict(globals()).items() if name.startswith("scenario_")}


def run_scenario(command, root, name):
    follows = []
    try:
        SCENARIOS[name](command, Path(root), follows)
    finally:
        for follow in follows:
            follow.close()


if __name__ == "__main__":
    run_scenario([sys.argv[1]], sys.argv[2], sys.argv[3])
    sys.exit(0)


# ----- under pytest

import pytest  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests import servicebin  # noqa: E402
from tests.test_review_serve_projects import connect_page, template, world  # noqa: E402,F401


# The scenarios a system's watch does not meet, each with what it does there.
LIMITS = {
    ("renamed_aside", "win32"): "the handle follows the renamed folder, so the one made in its place is not watched",
    ("removed_while_open", "linux"): "inotify reports no removal while a program has the folder open",
}


def mark_limit(request, name, system):
    if (name, system) in LIMITS:
        request.applymarker(pytest.mark.xfail(reason=LIMITS[name, system], strict=True, raises=AssertionError))


@pytest.fixture(scope="module", name="command")
def build_command():
    return servicebin.build_command(servicebin.build_host_binary())


LINUX = [name for name in SCENARIOS if name != "folders_that_never_answer"]


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_the_watch_holds_up_here(request, command, tmp_path, name):
    """Adversarial where: each scenario's own claim, on this system."""
    if name == "folders_that_never_answer" and not WINDOWS:
        pytest.skip("a share that never answers is made with a Windows UNC path")
    mark_limit(request, name, sys.platform)
    run_scenario(command, tmp_path, name)


RUN_UNDER_WSL = """
scratch=$(mktemp -d /tmp/crs-watch-post.XXXXXX) || exit 90
cp -- "$(wslpath -a "$1")" "$scratch/service" && chmod +x "$scratch/service" && mkdir "$scratch/root" || exit 91
timeout 250 python3 "$(wslpath -a "$2")" "$scratch/service" "$scratch/root" "$3" 2>&1
code=$?
rm -rf -- "$scratch"
exit $code
"""


@pytest.mark.parametrize("name", LINUX)
def test_the_watch_holds_up_on_linux(request, name):
    """Adversarial where: each scenario's own claim, on inotify, with the
    committed Linux binary on a Linux file system."""
    if not WINDOWS or shutil.which("wsl") is None:
        pytest.skip("runs from Windows under WSL")
    listed = subprocess.run(["wsl", "-l", "-q"], capture_output=True, creationflags=NO_WINDOW).stdout
    if "Ubuntu" not in listed.decode("utf-16-le", "replace").split():
        pytest.skip("WSL has no Ubuntu")
    mark_limit(request, name, "linux")
    binary = servicebin.SERVICE / "bin" / "x86_64-unknown-linux-musl" / "compass-review-service"
    done = subprocess.run(["wsl", "-d", "Ubuntu", "--exec", "bash", "-c", RUN_UNDER_WSL, "bash", str(binary),
                           str(Path(__file__).resolve()), name],
                          capture_output=True, timeout=300, creationflags=NO_WINDOW)
    said = (done.stdout + done.stderr).decode("utf-8", "replace")
    print(said[-600:])
    assert done.returncode == 0, said[-3000:]


def settle(pid):
    """The process's counts once its watch release time is over and they stand
    still."""
    time.sleep(2.5)
    before = count_resources(pid)
    for _ in range(20):
        time.sleep(0.5)
        now = count_resources(pid)
        if now[:2] == before[:2]:
            return now
        before = now
    return before


def test_hundreds_of_page_holds_leave_no_thread_handle_or_memory(world):  # noqa: F811
    """Adversarial where: a page that leaves, at once or after its stream
    opened, keeps a hold, a watch thread, a handle or a buffer."""
    project = world.start(world.project(), "--watch-release-seconds", "1", "--idle-release-seconds", "600")
    pid = project.info["pid"]

    def turn(count):
        for number in range(count):
            held = world.hold(project.port, project.page("/events"))
            if number % 3:
                assert held.read_until(b"\r\n\r\n"), f"turn {number}: the stream did not open"
            held.leave()
            world.holds.remove(held)

    turn(100)
    base = settle(pid)
    turn(600)
    pages = [connect_page(world, project) for _ in range(20)]
    for page in pages:
        page.leave()
        world.holds.remove(page)
    turn(100)
    after = settle(pid)
    print(f"after 100 turns {base}; after 820 {after}")
    assert after[0] <= base[0] + 4 and after[1] <= base[1], f"handles, threads, KiB: {base} then {after}"
    assert after[2] <= base[2] + 4096, f"private memory grew: {base[2]} KiB then {after[2]} KiB"
    review = project.vault / "tmp" / "review"
    aside = review.with_name("review-aside")
    review.rename(aside)
    aside.rename(review)
