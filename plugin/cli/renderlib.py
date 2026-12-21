"""Running a build command for the `render` module of `compassapi`.

A build runs with its standard input closed, so a prompt reads end of file
instead of waiting, and with a time limit. A run that outlives the limit is
ended together with every process it started: a job object on Windows, a
process group elsewhere. The command's standard output and standard error are
merged into one text.

`take_last_lines` cuts a failure's output to its last lines, counting a carriage
return as a line end so a progress bar does not hide the lines before it.
`match_traps` reads `render_traps.json`, a list of known failures; each entry
has an `id`, a regular expression `pattern` searched in the output, the
`cause` and the `fix`. Both texts may use `\\1` for a group of the pattern.

The settings file `meta/render.json` in the Compass system folder
(`COMPASS_HOME`, default `~/.compass`) holds the defaults `timeout_seconds`
and `last_lines`.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

DEFAULT_TIMEOUT_SECONDS = 300
DEFAULT_LAST_LINES = 30
TRAPS_FILE = Path(__file__).resolve().parent / "render_traps.json"
SETTINGS_KEYS = ("timeout_seconds", "last_lines")
LINE_END = re.compile(r"\r\n|\r|\n")
# Seconds to wait for the pipe to drain after the process tree is ended.
DRAIN_SECONDS = 10


class ProcessResult(NamedTuple):
    """What a finished run left: the exit status, the merged output text, and
    whether the time limit ended it."""

    returncode: int
    output: str
    timed_out: bool = False


def find_compass_home():
    """The Compass system folder: `COMPASS_HOME` when set, else `~/.compass`."""
    configured = os.environ.get("COMPASS_HOME", "").strip()
    return Path(configured) if configured else Path.home() / ".compass"


def _is_positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def load_settings(home=None):
    """The default time limit and tail length. A missing file, a file that is
    not a JSON object, and a value that is not a positive whole number each
    leave the built-in default in place."""
    settings = {"timeout_seconds": DEFAULT_TIMEOUT_SECONDS, "last_lines": DEFAULT_LAST_LINES}
    home = find_compass_home() if home is None else Path(home)
    path = home / "meta" / "render.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return settings
    if not isinstance(data, dict):
        return settings
    for key in SETTINGS_KEYS:
        if _is_positive_int(data.get(key)):
            settings[key] = data[key]
    return settings


def take_last_lines(text, count):
    """The last `count` non-blank lines of `text`. A carriage return, a line
    feed and a carriage return followed by a line feed each end one line."""
    lines = [line for line in LINE_END.split(text) if line.strip()]
    return lines[-count:] if count > 0 else []


def load_traps():
    return json.loads(TRAPS_FILE.read_text(encoding="utf-8"))


def match_traps(output, traps=None):
    """Every known failure the output shows, as `(id, cause, fix)` in file
    order, with the groups of the pattern filled into the texts."""
    found = []
    for trap in load_traps() if traps is None else traps:
        match = re.search(trap["pattern"], output)
        if match:
            found.append((trap["id"], match.expand(trap["cause"]), match.expand(trap["fix"])))
    return found


class _WindowsJob:
    """A Windows job object holding a process and everything it starts."""

    PROCESS_SET_QUOTA = 0x0100
    PROCESS_TERMINATE = 0x0001

    def __init__(self, pid):
        import ctypes
        from ctypes import wintypes

        self._kernel32 = kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = kernel32.CreateJobObjectW(None, None)
        self.assigned = False
        if not self.handle:
            return
        process = kernel32.OpenProcess(self.PROCESS_SET_QUOTA | self.PROCESS_TERMINATE, False, pid)
        if process:
            self.assigned = bool(kernel32.AssignProcessToJobObject(self.handle, process))
            kernel32.CloseHandle(process)

    def terminate(self):
        """End every process in the job. False when the process never joined
        the job."""
        if not self.assigned:
            return False
        return bool(self._kernel32.TerminateJobObject(self.handle, 1))

    def close(self):
        if self.handle:
            self._kernel32.CloseHandle(self.handle)
            self.handle = None


def _build_popen_options():
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {"start_new_session": True}


def _end_tree(process, job):
    """End `process` and every process it started."""
    if sys.platform == "win32":
        if not (job is not None and job.terminate()):
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                check=False,
            )
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        process.kill()
    except OSError:
        pass


def _decode(data):
    return (data or b"").decode("utf-8", errors="replace")


def run_process(argv, timeout):
    """Run `argv` with standard input closed and `timeout` seconds to finish.
    A command that cannot start comes back as exit status 1 with the
    operating system's message as its output. The program name is looked up on
    PATH first, so a Windows `.cmd` shim such as `npx` starts like any other
    program."""
    resolved = shutil.which(argv[0]) if argv else None
    command = [resolved, *argv[1:]] if resolved else list(argv)
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            **_build_popen_options(),
        )
    except OSError as exc:
        return ProcessResult(1, f"{type(exc).__name__}: {exc}\n")
    job = _WindowsJob(process.pid) if sys.platform == "win32" else None
    try:
        try:
            data, _ = process.communicate(timeout=timeout)
            return ProcessResult(process.returncode, _decode(data))
        except subprocess.TimeoutExpired as expired:
            _end_tree(process, job)
            try:
                data, _ = process.communicate(timeout=DRAIN_SECONDS)
            except subprocess.TimeoutExpired:
                data = expired.output
            return ProcessResult(process.returncode if process.returncode is not None else 1, _decode(data), True)
    finally:
        if job is not None:
            job.close()
