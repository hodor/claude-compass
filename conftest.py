"""Temporary files of every pytest run in this repository.

A run keeps all its temporary files in one run folder under a Compass-owned
base and removes it at the end, so no test run leaves anything in the
system's temp folder (`%TEMP%` on Windows).

The base is `~/.compass/test-tmp`, or the folder `COMPASS_TEST_TMP` names. It
is a fixed place on the user's profile, so a run can sweep the run folders an
earlier, killed run left behind: any run folder older than one day goes.

The run folder is created when this file is imported, which is before any
other conftest or test module. It becomes `tempfile.tempdir` and the value of
`TEMP`, `TMP` and `TMPDIR`, so child processes (the compass CLI, git, node)
write there too. `COMPASS_REAL_TEMP` keeps the folder `TEMP` named before.

Under pytest-xdist the controller owns the run folder and every worker, which
inherits the controller's environment, makes its own folder inside it. A run
removes its folder with a handler that clears the read-only bit and retries,
which a git repository's object files on Windows need. `COMPASS_TEST_KEEP=1`
keeps the folder after the run.

The folder is removed by the session-scoped autouse fixture
`compass_test_tmp`, and by the `pytest_unconfigure` hook and `atexit` for a
run in which no test ran.
"""

import atexit
import os
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

import pytest

BASE_ENV = "COMPASS_TEST_TMP"
RUN_ENV = "COMPASS_TEST_RUN_TMP"
REAL_TEMP_ENV = "COMPASS_REAL_TEMP"
KEEP_ENV = "COMPASS_TEST_KEEP"
RUN_PREFIX = "run-"
WORKER_PREFIX = "worker-"
STALE_SECONDS = 24 * 60 * 60
REMOVE_ATTEMPTS = 5
REMOVE_PAUSE_SECONDS = 0.2
TEMP_VARIABLES = ("TEMP", "TMP", "TMPDIR")


def base_folder():
    """The Compass-owned folder that holds the run folders."""
    configured = os.environ.get(BASE_ENV, "").strip()
    if configured:
        return Path(configured)
    return Path.home() / ".compass" / "test-tmp"


def _make_writable(path):
    """Clear the read-only bit of `path` and give its folder write access."""
    try:
        mode = os.lstat(path).st_mode
        if not stat.S_ISLNK(mode):
            os.chmod(path, mode | stat.S_IWRITE | stat.S_IREAD | (stat.S_IEXEC if stat.S_ISDIR(mode) else 0))
    except OSError:
        pass
    parent = os.path.dirname(path)
    try:
        parent_mode = os.lstat(parent).st_mode
        os.chmod(parent, parent_mode | stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    except OSError:
        pass


def _retry_after_clearing_read_only(function, path, *_error):
    """The `shutil.rmtree` error handler: clear the read-only bit of `path`
    and run the failed operation once more."""
    _make_writable(path)
    try:
        function(path)
    except OSError:
        pass


def remove_tree(path):
    """Remove the folder `path`, clearing read-only bits and retrying while a
    process still holds a file. Returns whether the folder is gone."""
    path = Path(path)
    for attempt in range(REMOVE_ATTEMPTS):
        if not path.exists():
            return True
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_retry_after_clearing_read_only)
        else:
            shutil.rmtree(path, onerror=_retry_after_clearing_read_only)
        if not path.exists():
            return True
        time.sleep(REMOVE_PAUSE_SECONDS)
    return not path.exists()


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
            remove_tree(entry.path)


class RunFolder:
    """The temporary folder of one pytest process."""

    def __init__(self, path):
        self.path = Path(path)
        self.released = False

    def redirect(self):
        """Point `tempfile` and the temp environment variables at the folder."""
        tempfile.tempdir = str(self.path)
        for name in TEMP_VARIABLES:
            os.environ[name] = str(self.path)
        os.environ[RUN_ENV] = str(self.path)

    def release(self):
        """Remove the folder, unless `COMPASS_TEST_KEEP` asks to keep it."""
        if self.released:
            return
        self.released = True
        if os.environ.get(KEEP_ENV):
            return
        if not remove_tree(self.path):
            sys.stderr.write(f"compass test-tmp: could not remove {self.path}\n")


def _create_run_folder():
    """A new run folder: inside the controller's folder for an xdist worker,
    else under the base, after the base is swept of stale runs."""
    inherited = os.environ.get(RUN_ENV, "").strip()
    is_worker = bool(os.environ.get("PYTEST_XDIST_WORKER")) and inherited and Path(inherited).is_dir()
    os.environ.setdefault(REAL_TEMP_ENV, tempfile.gettempdir())
    if is_worker:
        return Path(tempfile.mkdtemp(prefix=WORKER_PREFIX, dir=inherited))
    base = base_folder()
    base.mkdir(parents=True, exist_ok=True)
    sweep_stale_runs(base)
    return Path(tempfile.mkdtemp(prefix=f"{RUN_PREFIX}{int(time.time())}-{os.getpid()}-", dir=base))


RUN = RunFolder(_create_run_folder())
RUN.redirect()
atexit.register(RUN.release)


@pytest.fixture(scope="session", autouse=True)
def compass_test_tmp():
    """Hold every temporary file of the session in the run folder, and remove
    the folder when the session ends. Yields the folder."""
    RUN.redirect()
    yield RUN.path
    RUN.release()


def pytest_unconfigure(config):
    RUN.release()
