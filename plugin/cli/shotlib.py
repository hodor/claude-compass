"""One shared headless browser for page screenshots.

The first `take_shot` starts one headless Chrome or Edge with a remote
debugging port and a profile folder of its own, and records the port, the
process id and the open tab in `<home>/shot.json`. Every later call reads
that record, checks the process and the port still answer, attaches over the
DevTools Protocol, reuses the one tab, navigates, waits and captures. A
record whose process is gone or whose port is silent is replaced by a fresh
start. A file lock held for the whole call serialises two callers.

`<home>` is `$COMPASS_HOME` or `~/.compass`. The browser never has a window:
it starts with `--headless=new` only, and `launchguard` turns the start into
a recorded line when `COMPASS_NO_LAUNCH` is set.
"""

import base64
import errno
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import cdplib
import launchguard
import sessionslib

PORT_FILE = "DevToolsActivePort"
START_TIMEOUT = 20
NAV_TIMEOUT = 30
LOCK_TIMEOUT = 180
STOP_TIMEOUT = 5
MAX_PAGE_HEIGHT = 16384
DEFAULT_WIDTH = 1400
DEFAULT_HEIGHT = 900
DEFAULT_WAIT_MS = 300

BROWSER_NAMES = ("chrome", "msedge", "microsoft-edge", "chromium")
WINDOWS_BROWSERS = (
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
)
PATH_BROWSERS = ("google-chrome", "google-chrome-stable", "chromium",
                 "chromium-browser", "chrome", "msedge", "microsoft-edge")


class ShotError(RuntimeError):
    """A screenshot could not be taken; the message says why."""


class LaunchBlocked(ShotError):
    """Launches are turned off by `COMPASS_NO_LAUNCH`; nothing was started."""


# ----- locations

def get_state_path(root):
    return Path(root) / "shot.json"


def get_profile_path(root):
    return Path(root) / "shot-profile"


def get_lock_path(root):
    return Path(root) / "shot.lock"


# ----- lock

LOCK_BUSY = (errno.EACCES, errno.EAGAIN, errno.EDEADLK)

class FileLock:
    """An exclusive lock on one file, held until the block ends. Waits up to
    `timeout` seconds for another holder."""

    def __init__(self, path, timeout=LOCK_TIMEOUT):
        self.path = Path(path)
        self.timeout = timeout
        self.handle = None

    def _try(self):
        if sys.platform == "win32":
            import msvcrt
            self.handle.seek(0)
            msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _release(self):
        if sys.platform == "win32":
            import msvcrt
            self.handle.seek(0)
            msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, "a+b")
        deadline = time.time() + self.timeout
        while True:
            try:
                self._try()
                return self
            except OSError as error:
                if error.errno not in LOCK_BUSY:
                    self.handle.close()
                    raise ShotError(f"cannot lock {self.path}: {error}") \
                        from error
                if time.time() >= deadline:
                    self.handle.close()
                    raise ShotError(
                        f"another `compass shot` holds {self.path} and did "
                        f"not finish within {self.timeout} seconds")
                time.sleep(0.1)

    def __exit__(self, *exc):
        try:
            self._release()
        finally:
            self.handle.close()


# ----- state record

def read_state(root):
    try:
        data = json.loads(get_state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("port"), int) \
            or not isinstance(data.get("pid"), int):
        return None
    return data


def write_state(root, state):
    path = get_state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix(".json.tmp")
    scratch.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    os.replace(scratch, path)


def clear_state(root):
    try:
        get_state_path(root).unlink()
    except FileNotFoundError:
        pass


# ----- processes

def read_process_name(pid):
    """Lower-case image name of process `pid`, or None when it does not
    exist."""
    try:
        if sys.platform == "win32":
            done = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=15)
            line = done.stdout.strip().splitlines()[0] if done.stdout.strip() \
                else ""
            if not line.startswith('"'):
                return None
            return line.split('","')[0].strip('"').lower()
        done = subprocess.run(["ps", "-p", str(pid), "-o", "comm="],
                              capture_output=True, text=True, timeout=15)
        name = done.stdout.strip()
        return Path(name).name.lower() if name else None
    except (OSError, subprocess.SubprocessError):
        return None


def is_browser_name(name):
    return bool(name) and any(word in name for word in BROWSER_NAMES)


def terminate(pid):
    """End process `pid` and its children."""
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=30)
        else:
            try:
                os.killpg(pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGTERM)
    except (OSError, subprocess.SubprocessError):
        pass


def wait_gone(pid, seconds):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if read_process_name(pid) is None:
            return True
        time.sleep(0.2)
    return read_process_name(pid) is None


# ----- browser

def find_executable():
    """The Chrome or Edge to start: `COMPASS_SHOT_BROWSER`, else one on the
    PATH, else an install folder of this machine."""
    named = os.environ.get("COMPASS_SHOT_BROWSER")
    if named:
        if not Path(named).is_file():
            raise ShotError(f"COMPASS_SHOT_BROWSER names no file: {named}")
        return Path(named)
    for name in PATH_BROWSERS:
        found = shutil.which(name)
        if found:
            return Path(found)
    for candidate in WINDOWS_BROWSERS:
        if Path(candidate).is_file():
            return Path(candidate)
    raise ShotError("no Chrome or Edge found; set COMPASS_SHOT_BROWSER to "
                    "the browser's executable")


def clear_port_file(profile):
    """Remove the port file a former browser left in `profile`."""
    try:
        (Path(profile) / PORT_FILE).unlink()
    except FileNotFoundError:
        pass


def read_port_file(profile):
    """The port the browser chose, read from the file it writes in its
    profile folder once it listens; None until then."""
    try:
        first = (Path(profile) / PORT_FILE).read_text(
            encoding="utf-8").splitlines()[0]
        port = int(first.strip())
    except (OSError, IndexError, ValueError):
        return None
    return port if port > 0 else None


def refuse_blocked_launch(what="shot headless browser"):
    """Record the launch and raise `LaunchBlocked` when launches are turned
    off by `COMPASS_NO_LAUNCH`."""
    if launchguard.blocked(what):
        raise LaunchBlocked("launches are turned off (COMPASS_NO_LAUNCH); "
                            "no browser started")


def spawn_browser(executable, profile):
    """Start the browser with no window and return its process id. The
    browser picks its own debugging port (`--remote-debugging-port=0`) and
    writes it to `DevToolsActivePort` in `profile`."""
    refuse_blocked_launch(f"shot headless browser {executable}")
    Path(profile).mkdir(parents=True, exist_ok=True)
    clear_port_file(profile)
    command = [str(executable), "--headless=new", "--disable-gpu",
               "--no-first-run", "--no-default-browser-check",
               f"--window-size={DEFAULT_WIDTH},{DEFAULT_HEIGHT}",
               "--remote-debugging-port=0",
               f"--user-data-dir={profile}", "about:blank"]
    options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
               "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        options["creationflags"] = (subprocess.DETACHED_PROCESS
                                    | subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        options["start_new_session"] = True
    return subprocess.Popen(command, **options).pid


def read_version(port):
    """The browser's `/json/version` answer, or None when nothing answers."""
    try:
        answer = cdplib.fetch_json(port, "/json/version")
    except (OSError, ValueError, cdplib.CdpError):
        return None
    return answer if isinstance(answer, dict) and answer.get("Browser") \
        else None


def is_alive(state):
    return read_process_name(state["pid"]) is not None \
        and read_version(state["port"]) is not None


def discard(root, state):
    """Forget the recorded browser, ending its process when it still runs."""
    if is_browser_name(read_process_name(state["pid"])):
        terminate(state["pid"])
        wait_gone(state["pid"], STOP_TIMEOUT)
    clear_state(root)


def ensure_browser(root, launch=None, executable=None):
    """`(state, started)`: the record of a browser that answers, started
    when the recorded one is missing, dead or silent."""
    state = read_state(root)
    if state and is_alive(state):
        return state, False
    if state:
        discard(root, state)
    if launch is None:
        refuse_blocked_launch()
        launch = spawn_browser
    executable = executable or find_executable()
    profile = get_profile_path(root)
    clear_port_file(profile)
    pid = launch(executable, profile)
    deadline = time.time() + START_TIMEOUT
    port = None
    while port is None or read_version(port) is None:
        if read_process_name(pid) is None:
            raise ShotError("the browser exited before it listened; check "
                            f"that no other browser holds {profile}")
        if time.time() >= deadline:
            terminate(pid)
            raise ShotError("the browser did not start listening within "
                            f"{START_TIMEOUT} seconds")
        time.sleep(0.2)
        port = read_port_file(profile)
    state = {"port": port, "pid": pid, "browser": str(executable),
             "profile": str(profile), "tab": None}
    write_state(root, state)
    return state, True


def pick_tab(state):
    """The one tab shots use: the recorded one, else the first page, else a
    new blank page."""
    port = state["port"]
    pages = [target for target in cdplib.fetch_json(port, "/json/list")
             if target.get("type") == "page"]
    for target in pages:
        if target.get("id") == state.get("tab"):
            return target
    if pages:
        return pages[0]
    return cdplib.fetch_json(port, "/json/new?about:blank", "PUT")


# ----- capture

def wait_loaded(link):
    deadline = time.time() + NAV_TIMEOUT
    while time.time() < deadline:
        answer = link.call("Runtime.evaluate", {
            "expression": "document.readyState", "returnByValue": True})
        if answer.get("result", {}).get("value") == "complete":
            return
        time.sleep(0.1)
    raise ShotError(f"the page did not finish loading within {NAV_TIMEOUT} "
                    f"seconds")


def capture(tab, url, width, height, wait_ms, full_page):
    """PNG bytes of `url` shown in `tab`."""
    link = cdplib.Socket(tab["webSocketDebuggerUrl"])
    try:
        link.call("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": height, "deviceScaleFactor": 1,
            "mobile": False})
        navigation = link.call("Page.navigate", {"url": url})
        if navigation.get("errorText"):
            raise ShotError(f"could not open {url}: "
                            f"{navigation['errorText']}")
        wait_loaded(link)
        if wait_ms:
            time.sleep(wait_ms / 1000)
        params = {"format": "png"}
        if full_page:
            metrics = link.call("Page.getLayoutMetrics")
            size = metrics.get("cssContentSize") or metrics.get("contentSize")
            if size:
                params["captureBeyondViewport"] = True
                params["clip"] = {
                    "x": 0, "y": 0, "width": width, "scale": 1,
                    "height": min(max(height, math.ceil(size["height"])),
                                  MAX_PAGE_HEIGHT)}
        shot = link.call("Page.captureScreenshot", params)
        return base64.b64decode(shot["data"])
    finally:
        link.close()


def take_shot(target, out, width=DEFAULT_WIDTH, height=DEFAULT_HEIGHT,
              wait_ms=DEFAULT_WAIT_MS, full_page=False, root=None,
              launch=None, executable=None):
    """Write a PNG of `target` (a URL) to `out`. Returns a dict with the
    output path, its size, the browser pid, the port and `started`, true
    when this call started the browser."""
    root = Path(root) if root else sessionslib.compass_home()
    out = Path(out)
    with FileLock(get_lock_path(root)):
        for attempt in (1, 2):
            state, started = ensure_browser(root, launch, executable)
            try:
                tab = pick_tab(state)
                if state.get("tab") != tab.get("id"):
                    state["tab"] = tab.get("id")
                    write_state(root, state)
                png = capture(tab, target, width, height, wait_ms, full_page)
                break
            except (cdplib.CdpError, OSError):
                if started or attempt == 2:
                    raise
                # The browser died between the liveness check and the
                # capture; the next pass replaces it.
                discard(root, state)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(png)
    return {"out": str(out), "bytes": len(png), "pid": state["pid"],
            "port": state["port"], "started": started}


def stop(root=None):
    """End the shared browser. Returns the stopped pid, or None when none
    was running."""
    root = Path(root) if root else sessionslib.compass_home()
    with FileLock(get_lock_path(root)):
        state = read_state(root)
        if not state:
            return None
        pid = state["pid"]
        info = read_version(state["port"])
        if info and info.get("webSocketDebuggerUrl"):
            try:
                link = cdplib.Socket(info["webSocketDebuggerUrl"])
                try:
                    link.call("Browser.close")
                finally:
                    link.close()
            except (cdplib.CdpError, OSError):
                pass
        if not wait_gone(pid, STOP_TIMEOUT) \
                and is_browser_name(read_process_name(pid)):
            terminate(pid)
            wait_gone(pid, STOP_TIMEOUT)
        clear_state(root)
    return pid
