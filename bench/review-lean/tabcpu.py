"""Processor time of a headless browser showing a review, per minute, against a
blank page.

    python tabcpu.py <plugin/cli folder> <seconds> [state,state...]

States: blank, ready, working, answered, readonly. `processes` is the user and
kernel time of every process of the browser; `tab` is the DevTools
`TaskDuration` of the page's main thread. Each state is left to settle for
`SETTLE_SECONDS` before it is timed, so what runs only on entering it is over.
"""

import ctypes
import json
import sys
import tempfile
import time
import urllib.request
from ctypes import wintypes
from pathlib import Path

CLI = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(CLI))
sys.path.insert(0, str(CLI / "tests"))
import proctree  # noqa: E402
import review_browser as rb  # noqa: E402

SECONDS = float(sys.argv[2])
STATES = sys.argv[3].split(",") if len(sys.argv) > 3 else ["blank", "ready", "working", "answered"]
SETTLE_SECONDS = 20
KERNEL = ctypes.WinDLL("kernel32")


def tree_seconds(root):
    """Processor seconds of `root` and every descendant, by pid."""
    parents = proctree._process_parents()
    found = {root}
    while True:
        grown = found | {pid for pid, parent in parents.items() if parent in found}
        if grown == found:
            break
        found = grown
    times = {}
    for pid in found:
        handle = KERNEL.OpenProcess(0x1000, False, pid)
        if not handle:
            continue
        spent = [wintypes.FILETIME() for _ in range(4)]
        KERNEL.GetProcessTimes(wintypes.HANDLE(handle), *map(ctypes.byref, spent))
        times[pid] = sum((t.dwHighDateTime << 32 | t.dwLowDateTime) for t in spent[2:]) / 1e7
        KERNEL.CloseHandle(wintypes.HANDLE(handle))
    return times


def task_seconds(browser):
    metrics = browser.link.call("Performance.getMetrics")["metrics"]
    return next(m["value"] for m in metrics if m["name"] == "TaskDuration")


def measure(browser, name):
    time.sleep(SETTLE_SECONDS)
    before, task = tree_seconds(browser.process.pid), task_seconds(browser)
    time.sleep(SECONDS)
    after, task_after = tree_seconds(browser.process.pid), task_seconds(browser)
    spent = sum(after[pid] - before.get(pid, 0) for pid in after)
    running = browser.eval("document.getAnimations().length + Array.from(document.querySelectorAll('iframe'))"
                           ".reduce(function(n,f){return n+f.contentDocument.getAnimations().length;},0)")
    print(f"{name:10} processes {spent * 60 / SECONDS:6.2f} s/min   tab {(task_after - task) * 60 / SECONDS:6.3f} s/min"
          f"   animations running {running}", flush=True)


def main():
    project = rb.GardenProject()
    browser = rb.HeadlessBrowser(rb.find_chrome(), tempfile.mkdtemp(prefix="tab-browser-", dir=project.base))
    try:
        browser.link.call("Performance.enable")
        project.build_page(rb.compost_cards())
        session = rb.ReviewSession(project, browser)
        for state in STATES:
            if state == "blank":
                browser.open("about:blank")
            else:
                if session.review_id:
                    project.compass("review", "--cancel", session.review_id, check=False)
                session.review_id = project.request_review((rb.COMPOST_RECORD_REL, rb.COMPOST_PAGE_REL))
                session.url = project.bar_url(session.review_id)
                browser.open("about:blank")
                session.open_bar()
                print(f"{state:10} bar page {len(urllib.request.urlopen(session.url).read())} bytes", flush=True)
                if state == "working":
                    session.draw_note("pic-k-overview", "Keep the bin covered.")
                    session.start_wait()
                    session.send()
                    session.wait_output()
                    project.compass("review", "--progress", session.review_id, "working", "Reading your note")
                elif state == "answered":
                    session.press_bar_button("approve")
            measure(browser, state)
    finally:
        browser.close()
        project.stop_service()
        time.sleep(0.3)
        project.remove()


main()
