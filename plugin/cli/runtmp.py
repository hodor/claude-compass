"""One test run's temporary files and processes.

`install()` turns the current process into a test run. The run keeps all its
temporary files in one run folder under a base of its own and removes it at
the end, so it leaves nothing in the system's temp folder (`%TEMP%` on
Windows). It also ends, and reports, every process it started that is still
alive at the end.

The base is the project temp folder, `.tmp-tests/` at the root of the project
that holds this module, or the folder `COMPASS_TEST_TMP` names. A run sweeps
the run folders an earlier, killed run left there: any run folder older than
one day goes. git, run from a run folder, finds no repository above the base,
and the vault lookups stop at the project temp folder.

The run folder becomes `tempfile.tempdir` and the value of `TEMP`, `TMP` and
`TMPDIR`, so child processes (the compass CLI, git, node) write there too.
`COMPASS_REAL_TEMP` keeps the folder `TEMP` named before. Under pytest-xdist
the controller owns the run folder and every worker, which inherits the
controller's environment, makes its own folder inside it. A run removes its
folder with a handler that clears the read-only bit and retries, which a git
repository's object files on Windows need. `COMPASS_TEST_KEEP=1` keeps the
folder after the run.

On Windows the run joins a job object of its own, which holds every process
the run starts, also one whose parent has ended or that asked for no console.
The job ends them when the run's process ends for any reason. A run ends only
processes of its own job. Without a job it follows parent ids, and counts a
process only when it started no earlier than the parent it names. Elsewhere it
finds its descendants through `ps`, which leaves out an orphan.

The repository's root `conftest.py` installs the run for pytest, and the tests
packages install it for `python -m unittest`. A run that ends without pytest
removes its folder and ends its processes from `atexit`, and exits 1 when it
had to end one.
"""

import atexit
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import proctree
import tmplib

BASE_ENV = "COMPASS_TEST_TMP"
RUN_ENV = "COMPASS_TEST_RUN_TMP"
REAL_TEMP_ENV = "COMPASS_REAL_TEMP"
KEEP_ENV = "COMPASS_TEST_KEEP"
XDIST_ENV = "PYTEST_XDIST_WORKER"
RUN_PREFIX = "run-"
WORKER_PREFIX = "worker-"
STALE_SECONDS = 24 * 60 * 60
TEMP_VARIABLES = ("TEMP", "TMP", "TMPDIR")
END_SECONDS = 10
POLL_SECONDS = 0.1
PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONSOLE_HOST = "conhost.exe"


def base_folder():
    """The folder that holds the run folders."""
    configured = os.environ.get(BASE_ENV, "").strip()
    if configured:
        return Path(configured)
    return PROJECT_ROOT / tmplib.PROJECT_TEMP


def _run_started(name):
    """The start time a run folder name `run-<epoch>-<pid>-<random>` carries,
    or None for any other name."""
    if not name.startswith(RUN_PREFIX):
        return None
    try:
        return int(name[len(RUN_PREFIX):].split("-", 1)[0])
    except ValueError:
        return None


def sweep_stale_runs(base, now=None):
    """Remove the run folders under `base` that started more than a day ago,
    which a killed run left behind."""
    now = time.time() if now is None else now
    try:
        entries = list(os.scandir(base))
    except OSError:
        return
    for entry in entries:
        started = _run_started(entry.name)
        if started is not None and now - started > STALE_SECONDS:
            tmplib.remove_tree(entry.path)


def _create_run_folder():
    """A new run folder: inside the controller's folder for an xdist worker,
    else under the base, after the base is swept of stale runs."""
    inherited = os.environ.get(RUN_ENV, "").strip()
    is_worker = bool(os.environ.get(XDIST_ENV)) and inherited and Path(inherited).is_dir()
    os.environ.setdefault(REAL_TEMP_ENV, tempfile.gettempdir())
    if is_worker:
        return Path(tempfile.mkdtemp(prefix=WORKER_PREFIX, dir=inherited))
    base = base_folder()
    if base.name == tmplib.PROJECT_TEMP:
        tmplib.project_temp(base.parent)
    else:
        base.mkdir(parents=True, exist_ok=True)
    return new_run_folder(base)


def new_run_folder(base):
    """A new run folder under `base`, after `base` is swept of stale runs."""
    sweep_stale_runs(base)
    return Path(tempfile.mkdtemp(prefix=f"{RUN_PREFIX}{int(time.time())}-{os.getpid()}-", dir=base))


def point_temp_at(folder, environment):
    """Set `environment` so its processes keep their temporary files in
    `folder` and git finds no repository above the folder's base."""
    for name in TEMP_VARIABLES:
        environment[name] = str(folder)
    tmplib.stop_git_at(Path(folder).parent, environment)


class ProcessWatch:
    """The processes this process starts, directly or through its children."""

    def __init__(self):
        self.job = None

    def start(self):
        """Watch every process started from now on."""
        if sys.platform == "win32":
            job = proctree.WindowsJob.create()
            if job is not None and job.assign(os.getpid()):
                self.job = job
            elif job is not None:
                job.close()

    def alive(self):
        """`{pid: program name}` of the watched processes that are running.
        The console host Windows starts beside a console program ends with it
        and is left out."""
        if sys.platform != "win32":
            return _posix_descendants(os.getpid())
        table = proctree.process_table() or {}
        pids = None if self.job is None else self.job.pids()
        if pids is None:
            pids = find_descendants(table, os.getpid(), proctree.read_start_time)
        return {
            pid: table[pid][1]
            for pid in pids
            if pid != os.getpid() and pid in table and table[pid][1].lower() != CONSOLE_HOST
        }

    def end(self, seconds=END_SECONDS):
        """Give the watched processes `seconds` to end by themselves, then end
        the rest. Returns one line for each process that had to be ended."""
        deadline = time.monotonic() + seconds
        left = self.alive()
        while left and time.monotonic() < deadline:
            time.sleep(POLL_SECONDS)
            left = self.alive()
        if not left:
            return []
        starts = self._read_starts(left)
        commands = _command_lines(left)
        lines = [f"  {pid} {name} {commands.get(pid, '')}".rstrip() for pid, name in sorted(left.items())]
        starts.update(self._read_starts(pid for pid in self.alive() if pid not in starts))
        for pid, started in starts.items():
            self._end_one(pid, started)
        return lines

    def _read_starts(self, pids):
        """`{pid: start time}` for the pids a run without a job identifies by
        their start."""
        by_start = sys.platform == "win32" and self.job is None
        return {pid: proctree.read_start_time(pid) if by_start else None for pid in pids}

    def _end_one(self, pid, started):
        """End `pid` if it is still the process that was listed."""
        if sys.platform != "win32":
            _end_posix(pid)
        elif self.job is not None:
            self.job.end_member(pid)
        elif started is not None:
            proctree.terminate_pid(pid, started)


def find_descendants(table, root, read_start):
    """The pids of `table`, `{pid: (parent pid, name)}`, whose chain of parents
    reaches `root`. With `read_start`, which gives the start time of a pid or
    None, a process counts only when it started no earlier than the parent it
    names, since the id of an ended process passes to a new one."""
    found = {root}
    grew = True
    while grew:
        grew = False
        for pid, (parent, _name) in table.items():
            if parent not in found or pid in found:
                continue
            if read_start is not None:
                started, parent_started = read_start(pid), read_start(parent)
                if started is None or parent_started is None or started < parent_started:
                    continue
            found.add(pid)
            grew = True
    return found - {root}


def _posix_descendants(root):
    listing = subprocess.Popen(
        ["ps", "-eo", "pid=,ppid=,stat=,comm="], stdout=subprocess.PIPE, text=True)
    output = listing.communicate(timeout=proctree.KILL_WAIT_SECONDS)[0]
    table = {}
    zombies = {listing.pid}
    for line in output.splitlines():
        pid, parent, state, name = line.split(None, 3)
        table[int(pid)] = (int(parent), name)
        if state.startswith("Z"):
            zombies.add(int(pid))
    return {pid: table[pid][1] for pid in find_descendants(table, root, None) if pid not in zombies}


def _command_lines(pids):
    """`{pid: command line}` for a failure report, as far as the system tells."""
    if sys.platform == "win32":
        query = " or ".join(f"ProcessId={pid}" for pid in pids)
        command = [
            "powershell", "-NoProfile", "-NonInteractive", "-Command",
            f"Get-CimInstance Win32_Process -Filter '{query}' | "
            "ForEach-Object { \"$($_.ProcessId) $($_.CommandLine)\" }",
        ]
        options = {"creationflags": subprocess.CREATE_NO_WINDOW}
    else:
        command = ["ps", "-o", "pid=,args=", "-p", ",".join(str(pid) for pid in pids)]
        options = {}
    try:
        done = subprocess.run(command, capture_output=True, text=True, errors="replace",
                              timeout=proctree.KILL_WAIT_SECONDS, **options)
    except (OSError, subprocess.SubprocessError):
        return {}
    found = {}
    for line in done.stdout.splitlines():
        pid, _, rest = line.strip().partition(" ")
        if pid.isdigit():
            found[int(pid)] = rest
    return found


def _end_posix(pid):
    import signal

    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def is_running(pid):
    """Whether a process with the id `pid` is running."""
    if sys.platform == "win32":
        return pid in proctree.process_table()
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def kill_tree(process, job=None):
    """Kill the `subprocess.Popen` object `process` and everything it started;
    `job` is the Windows job holding it, when there is one. Elsewhere the
    descendants are listed first, so the ones outside its group go too."""
    below = [] if sys.platform == "win32" else list(_posix_descendants(process.pid))
    proctree.kill(process, job)
    for pid in below:
        _end_posix(pid)


def end_trees(*processes):
    """End each of the `subprocess.Popen` objects `processes` that is still
    running, with everything it started, and close its pipes. The teardown of
    a test that starts processes."""
    for process in processes:
        if process.poll() is None:
            kill_tree(process)
            process.wait(proctree.KILL_WAIT_SECONDS)
        for pipe in (process.stdin, process.stdout, process.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass


class TestRun:
    """The run folder and the processes of one test process. An xdist worker
    watches no processes of its own: the controller's watch holds them."""

    __test__ = False

    def __init__(self):
        self.watch = None
        if not os.environ.get(XDIST_ENV):
            self.watch = ProcessWatch()
            self.watch.start()
        self.path = _create_run_folder()
        self.released = False

    def redirect(self):
        """Point `tempfile` and the temp environment variables at the folder."""
        tempfile.tempdir = str(self.path)
        point_temp_at(self.path, os.environ)
        os.environ[RUN_ENV] = str(self.path)

    def end_processes(self):
        """End the run's processes that are still alive. Returns the report
        of the ones that had to be ended, or an empty string."""
        if self.watch is None:
            return ""
        lines = self.watch.end()
        if not lines:
            return ""
        return "compass test run: processes left running, now ended:\n" + "\n".join(lines) + "\n"

    def release(self):
        """Remove the folder, unless `COMPASS_TEST_KEEP` asks to keep it."""
        if self.released:
            return
        self.released = True
        if os.environ.get(KEEP_ENV):
            return
        if not tmplib.remove_tree(self.path):
            sys.stderr.write(f"compass test run: could not remove {self.path}\n")

    def finish(self):
        """End the run: processes first, since a live process can hold a file
        of the folder. Returns the report of the processes that were ended."""
        if self.released:
            return ""
        try:
            return self.end_processes()
        finally:
            self.release()

    def finish_at_exit(self):
        try:
            report = self.finish()
        except Exception as error:
            report = f"compass test run: could not end the run: {error!r}\n"
        if report:
            sys.stderr.write(report)
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(1)


_installed = None


def install():
    """Make this process a test run, once. Returns its `TestRun`."""
    global _installed
    if _installed is None:
        _installed = TestRun()
        _installed.redirect()
        atexit.register(_installed.finish_at_exit)
    return _installed
