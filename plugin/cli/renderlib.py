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

The tool folder, `tools/` in the Compass system folder, holds the Python
environment of the render tools (`venvs/render`) and a TinyTeX LaTeX
(`tinytex`). This module knows their layout, the pinned versions, the TinyTeX
release address of a platform, the environment a tool command runs in, and
the download and unpack steps; `compassapi.render` decides what to run.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path
from typing import NamedTuple

DEFAULT_TIMEOUT_SECONDS = 300
DEFAULT_LAST_LINES = 30
TRAPS_FILE = Path(__file__).resolve().parent / "render_traps.json"
SETTINGS_KEYS = ("timeout_seconds", "last_lines")
LINE_END = re.compile(r"\r\n|\r|\n")
# Seconds to wait for the pipe to drain after the process tree is ended.
DRAIN_SECONDS = 10

MANIM_VERSION = "0.22.1"
MIN_PYTHON = (3, 11)
INSTALL_TIMEOUT_SECONDS = 900
TINYTEX_VERSION = "2026.12.04"
TINYTEX_RELEASES = "https://github.com/rstudio/tinytex-releases/releases/download"
# The LaTeX packages Manim's own documentation lists for a minimal LaTeX, and
# dvisvgm, which turns the LaTeX output into the SVG Manim draws.
LATEX_PACKAGES = (
    "amsmath babel-english cbfonts-fd cm-super count1to ctex doublestroke dvisvgm everysel "
    "fontspec frcursive fundus-calligra gnu-freefont jknapltx latex-bin "
    "mathastext microtype multitoc physics preview prelim2e ragged2e relsize rsfs "
    "setspace standalone tipa wasy wasysym xcolor xetex xkeyval"
).split()
# Per platform: the folder an unpacked archive leaves, the folder of its
# programs inside it, and the package manager's file name.
TINYTEX_LAYOUT = {
    "Windows": ("TinyTeX", "bin/windows", "tlmgr.bat"),
    "Linux": (".TinyTeX", "bin/x86_64-linux", "tlmgr"),
    "Darwin": (".TinyTeX", "bin/universal-darwin", "tlmgr"),
}
TINYTEX_MARKER = "compass-latex.json"
TOOLS = ("manim",)
# Prints "<major>.<minor>" of the interpreter that runs it.
PYTHON_VERSION_PROBE = "import sys; print('%d.%d' % sys.version_info[:2])"
# Prints the installed version of Manim, and fails when it is not installed.
MANIM_VERSION_PROBE = "import importlib.metadata as m; print(m.version('manim'))"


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


def find_tool_folder(home=None):
    """`tools/` inside the Compass system folder."""
    return (find_compass_home() if home is None else Path(home)) / "tools"


def find_venv_interpreter(venv, system):
    """The interpreter of the environment at `venv`: `Scripts/python.exe` on
    Windows, `bin/python` elsewhere."""
    return Path(venv) / ("Scripts/python.exe" if system == "Windows" else "bin/python")


def find_render_venv(home=None):
    """The folder of the render tools' Python environment."""
    return find_tool_folder(home) / "venvs" / "render"


def find_tinytex_dir(home=None):
    """The folder TinyTeX is unpacked into."""
    return find_tool_folder(home) / "tinytex"


def find_tinytex_bin(tinytex_dir):
    """The folder holding `tlmgr` inside an unpacked TinyTeX, or None."""
    for pattern in ("*/bin/*/tlmgr", "*/bin/*/tlmgr.bat"):
        for found in sorted(Path(tinytex_dir).glob(pattern)):
            return found.parent
    return None


def find_tinytex_asset(system, machine):
    """`(file name, address)` of the TinyTeX release archive for a platform,
    or None for a platform TinyTeX does not ship. `system` is
    `platform.system()` and `machine` is `platform.machine()`."""
    if system == "Windows":
        key, extension = "windows", "exe"
    elif system == "Darwin":
        key, extension = "darwin", "tar.xz"
    elif system == "Linux" and machine.lower() in ("x86_64", "amd64"):
        key, extension = "linux-x86_64", "tar.xz"
    elif system == "Linux" and machine.lower() in ("aarch64", "arm64"):
        key, extension = "linux-arm64", "tar.xz"
    else:
        return None
    name = f"TinyTeX-1-{key}-v{TINYTEX_VERSION}.{extension}"
    return name, f"{TINYTEX_RELEASES}/v{TINYTEX_VERSION}/{name}"


def build_tool_environment(tool, system, home=None, base=None):
    """The environment for a command of `tool`: the process environment with
    the tool environment's program folder first on PATH, TinyTeX's program
    folder after it when TinyTeX is installed, and `VIRTUAL_ENV` set. None
    when the tool environment does not exist. `base` is the environment to
    extend, `os.environ` by default."""
    if tool not in TOOLS:
        raise ValueError(f"tool must be one of {', '.join(TOOLS)}, not {tool!r}")
    venv = find_render_venv(home)
    interpreter = find_venv_interpreter(venv, system)
    if not interpreter.exists():
        return None
    env = dict(os.environ if base is None else base)
    path_key = next((key for key in env if key.upper() == "PATH"), "PATH")
    folders = [str(interpreter.parent)]
    tex_bin = find_tinytex_bin(find_tinytex_dir(home))
    if tex_bin is not None:
        folders.append(str(tex_bin))
    env[path_key] = os.pathsep.join(folders + [env.get(path_key, "")])
    env["VIRTUAL_ENV"] = str(venv)
    return env


def fetch_file(url, dest):
    """Download `url` to `dest` through a `.part` file, so a failed download
    leaves no half file under the final name; the next download overwrites
    the `.part` file."""
    dest = Path(dest)
    part = dest.with_name(dest.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "compass-render-setup"})
    with urllib.request.urlopen(request, timeout=60) as response, open(part, "wb") as handle:
        shutil.copyfileobj(response, handle, 1 << 20)
    os.replace(part, dest)


def unpack_tar(archive, target):
    """Unpack a tar archive into `target`. A member that would land outside
    `target` stops the unpack."""
    target = Path(target).resolve()
    with tarfile.open(archive) as handle:
        for member in handle.getmembers():
            if not (target / member.name).resolve().is_relative_to(target):
                raise ValueError(f"{archive} holds {member.name}, which lies outside {target}")
        if hasattr(tarfile, "data_filter"):
            handle.extractall(target, filter="data")
        else:
            handle.extractall(target)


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


def run_process(argv, timeout, env=None):
    """Run `argv` with standard input closed and `timeout` seconds to finish,
    in the process environment `env` (this process's own when None). A command
    that cannot start comes back as exit status 1 with the operating system's
    message as its output. The program name is looked up on PATH first, so a
    Windows `.cmd` shim such as `npx` starts like any other program."""
    resolved = shutil.which(argv[0]) if argv else None
    command = [resolved, *argv[1:]] if resolved else list(argv)
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=env, **_build_popen_options(),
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
