"""Memory of the review service beside the interpreter alone.

    python memory.py <plugin/cli folder> [reviews,reviews...]

For each count it builds that many open reviews, starts the service in its own
process, waits until it has read them all, asks for one bar and prints the
private bytes and the working set before and after the working set is given
back. `interpreter` is a process that only sleeps.
"""

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from ctypes import wintypes
from pathlib import Path

CLI = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(CLI))
sys.path.insert(0, str(CLI / "tests"))
import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from review_browser import free_port  # noqa: E402

COUNTS = [int(n) for n in (sys.argv[2] if len(sys.argv) > 2 else "0,1000").split(",")]
KERNEL = ctypes.WinDLL("kernel32")


class Counters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in ("peak_ws", "ws", "a", "b", "c", "d", "pagefile", "peak_pagefile",
                                             "private")]


def memory(pid):
    handle = KERNEL.OpenProcess(0x1000, False, pid)
    found = Counters()
    found.cb = ctypes.sizeof(found)
    KERNEL.K32GetProcessMemoryInfo(wintypes.HANDLE(handle), ctypes.byref(found), found.cb)
    KERNEL.CloseHandle(wintypes.HANDLE(handle))
    return found.private / 1048576, found.ws / 1048576


def show(name, pid):
    private, working = memory(pid)
    print(f"{name:28} private {private:6.1f} MB   working set {working:6.1f} MB", flush=True)


def build(vault, count):
    reviews = reviewlib.review_dir(vault)
    reviews.mkdir(parents=True)
    (vault / "specs").mkdir()
    for number in range(count):
        rid = f"20260101T000000-{number:06d}"
        (vault / "specs" / f"p{number:06d}.html").write_text("<html><body><p>x</p></body></html>", encoding="utf-8")
        body = {"id": rid, "surface": "web", "file": f"specs/p{number:06d}.html", "title": f"Review {number}",
                "revisable": True, "session": "0" * 36, "project": "garden", "commit": "0" * 40, "return": True}
        (reviews / f"{rid}.request.json").write_text(json.dumps(body, indent=2), encoding="utf-8")


def main():
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    time.sleep(1)
    show("interpreter", sleeper.pid)
    sleeper.kill()
    for count in COUNTS:
        with tempfile.TemporaryDirectory() as folder:
            vault = Path(folder) / ".compass"
            build(vault, count)
            port = free_port()
            code = (f"import sys; sys.path.insert(0, {str(CLI)!r}); import reviewserve; "
                    f"sys.exit(reviewserve.run_foreground({str(vault)!r}, {port}))")
            env = {**os.environ, "COMPASS_NO_LAUNCH": "1", "COMPASS_HOME": str(Path(folder) / "home")}
            process = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, env=env)
            try:
                while True:
                    info = reviewserve.read_info(vault)
                    if info is not None and reviewserve.probe_service(info):
                        break
                    time.sleep(0.1)
                if count:
                    rid = f"20260101T000000-{count - 1:06d}"
                    address = f"http://127.0.0.1:{info['port']}/r/{rid}/{reviewserve.token_for(info['secret'], rid)}"
                    while f'data-count="{count - 1}"'.encode() not in urllib.request.urlopen(address).read():
                        time.sleep(0.2)
                time.sleep(0.5)
                show(f"service, {count} reviews", process.pid)
                time.sleep(4)
                show(f"  after it gives back", process.pid)
            finally:
                process.kill()
                process.wait()


main()
