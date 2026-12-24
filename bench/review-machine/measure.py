"""What the review service costs on a machine with many projects: private
memory, processor cycles while idle, the time the waiting list takes, the time
from a click to a drawn review, and the bytes a click loads.

    python measure.py --design per-project|machine [--home] [--check] [--only FIGURES] [--rebuild]
                      [--idle-seconds N]

`per-project` measures one service in each project. `machine` measures the one
service every project attaches to. Each design runs `compass review --serve` in
each scratch project of `make_projects` and reads what it leaves behind.
`--home` adds the page for every project (machine only). `--check` compares
each figure with its budget and exits 1 on a miss. `--only` names figures,
with commas between them: `--check` compares those alone, and a run that names
process figures alone asks no review route and runs no tab bench. A
`per-project` run of every figure
with the full idle window writes `BASELINE.md`, which `--check` takes the
memory budget of a `per-project` run from. The `machine` design runs with
`COMPASS_REVIEW_SERVICE=rust`.

Every process runs under `D:\\compass\\review-machine` with a scratch Compass
home, on ports outside the range the machine's own review services use, with
window launches off.
"""

import argparse
import concurrent.futures
import ctypes
import html
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLI = HERE.parents[1] / "plugin" / "cli"
COMPASS = CLI / "compass"
BASELINE = HERE / "BASELINE.md"
SCRATCH = Path(r"D:\compass\review-machine") if sys.platform == "win32" else HERE / "scratch"
SCRATCH_HOME = SCRATCH / "home"
GUARDED_PORTS = range(8760, 8970)
PROJECT_PORT = 41000
TABS_PORT = 41100
HOME_PORT = 41900
IDLE_SECONDS = 600
SETTLE_SECONDS = 5
WARM_ASKS = 30
FAN_OUTS = 15
CLICKS = 5
BASELINE_TABS = 8
START_SECONDS = 180
DRAW_SECONDS = 30
NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
MACHINE_RECORD = "review-service.json"
DRAWN = "!!(D && D.querySelector('.cn-mode') && F.CompassNotes)"
LOADED_BYTES = ("performance.getEntriesByType('navigation').concat(performance.getEntriesByType('resource'))"
                ".reduce(function (sum, entry) { return sum + entry.encodedBodySize; }, 0)")
HOME_DRAWN = "document.readyState === 'complete' && !!document.querySelector('a[href*=\"/go/\"]')"
FIGURES = re.compile(r"^```json\n(.*?)^```", re.M | re.S)

# The figures read from the processes, with no review route.
PROCESS_FIGURES = ("private_mb", "idle_cpu_s")
HOME_FIGURES = ("home_list_cold_ms", "home_list_warm_ms", "home_draw_s", "home_page_bytes", "home_tab_cpu_s",
                "home_tab_heap_mb", "home_open_service_cpu_s", "home_click_ms")
ALL_FIGURES = (*PROCESS_FIGURES, "list_all_warm_ms", *HOME_FIGURES)
MACHINE_MEMORY_MB = 10.0
MEMORY_PER_PROJECT_MB = 0.5
IDLE_CPU_SECONDS = 0.1
LIST_WARM_MS = 50
PAGE_BYTES = 150 * 1024
DRAW_PAGE_SECONDS = 1.0


# ----- guards

def check_port(port):
    """Raise ValueError for a port of the machine's own review services."""
    if port in GUARDED_PORTS:
        raise ValueError(f"port {port} belongs to the review services of this machine "
                         f"({GUARDED_PORTS.start} to {GUARDED_PORTS.stop - 1})")


def check_home(path):
    """Raise ValueError unless `path` is a Compass home inside the bench's
    scratch folder, however the path is spelled. An empty or absent value
    stands for `~/.compass`."""
    if path is None or not str(path).strip():
        raise ValueError("no Compass home named, which stands for ~/.compass")
    if not is_in_scratch(path):
        raise ValueError(f"the Compass home {path} is not inside {SCRATCH}")


def is_in_scratch(path):
    """Whether `path`, once resolved, lies inside the bench's scratch folder."""
    found = os.path.normcase(os.path.realpath(path))
    return found.startswith(os.path.normcase(os.path.realpath(SCRATCH)) + os.sep)


def bench_env(home):
    """The environment of every process the bench starts, with `home` as its
    Compass home. The scratch folder is the temporary folder too, so a service
    that starts another for a project inside it keeps window launches off."""
    check_home(home)
    for port in (PROJECT_PORT, TABS_PORT, HOME_PORT):
        check_port(port)
    user = str(Path(home).parent / "user")
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_PROJECT_DIR")}
    env.update({
        "COMPASS_HOME": str(home),
        "COMPASS_NO_LAUNCH": str(SCRATCH / "launches.txt"),
        "COMPASS_REVIEW_PORT": str(PROJECT_PORT),
        "COMPASS_REVIEW_HOME_PORT": str(HOME_PORT),
        "COMPASS_PRIVATE_DENYLIST": str(Path(home).parent / "denylist.txt"),
        "HOME": user, "USERPROFILE": user,
        "TEMP": str(SCRATCH), "TMP": str(SCRATCH), "TMPDIR": str(SCRATCH),
        "GIT_CEILING_DIRECTORIES": str(SCRATCH),
        "PYTHONIOENCODING": "utf-8",
    })
    return env


def use_scratch():
    """Give this process the environment of the bench, and the Compass modules
    on its import path; the environment for the processes it starts. This
    process keeps its own user folder, which a headless browser needs to
    start."""
    env = bench_env(str(SCRATCH_HOME))
    SCRATCH_HOME.mkdir(parents=True, exist_ok=True)
    Path(env["HOME"]).mkdir(exist_ok=True)
    own = {name: os.environ[name] for name in ("HOME", "USERPROFILE") if name in os.environ}
    os.environ.clear()
    os.environ.update({name: value for name, value in env.items() if name not in ("HOME", "USERPROFILE")})
    os.environ.update(own)
    tempfile.tempdir = None
    for folder in (str(HERE), str(CLI), str(CLI / "tests")):
        if folder not in sys.path:
            sys.path.insert(0, folder)
    return env


# ----- process counters

def _kernel():
    if sys.platform != "win32":
        raise SystemExit("the process counters of this bench are read on Windows only")
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetCurrentThread.restype = wintypes.HANDLE
    kernel.QueryProcessCycleTime.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_uint64)]
    kernel.QueryThreadCycleTime.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_uint64)]
    kernel.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    return kernel


class _MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_uint32), ("faults", ctypes.c_uint32)] + [
        (name, ctypes.c_size_t) for name in (
            "peak_working_set", "working_set", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "pagefile",
            "peak_pagefile", "private")]


def read_counters(pid):
    """`(private MB, processor cycles)` of the process `pid`."""
    kernel = _kernel()
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        raise OSError(ctypes.get_last_error(), f"process {pid} cannot be opened")
    try:
        memory = _MemoryCounters()
        memory.cb = ctypes.sizeof(memory)
        cycles = ctypes.c_uint64()
        if not (kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.cb)
                and kernel.QueryProcessCycleTime(handle, ctypes.byref(cycles))):
            raise OSError(ctypes.get_last_error(), f"process {pid} cannot be read")
        return memory.private / 1048576, cycles.value
    finally:
        kernel.CloseHandle(handle)


def read_cycle_rate(seconds=0.5):
    """Processor cycles per second of one busy thread, which turns a cycle
    count into processor seconds."""
    kernel = _kernel()
    before, after = ctypes.c_uint64(), ctypes.c_uint64()
    thread = kernel.GetCurrentThread()
    kernel.QueryThreadCycleTime(thread, ctypes.byref(before))
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        pass
    kernel.QueryThreadCycleTime(thread, ctypes.byref(after))
    return (after.value - before.value) / seconds


# ----- services

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch(url, timeout=60):
    with _OPENER.open(url, timeout=timeout) as answer:
        return answer.read()


def wait_until(condition, seconds, what, every=0.01):
    """The first truthy value of `condition()` within `seconds`."""
    deadline = time.monotonic() + seconds
    while True:
        found = condition()
        if found:
            return found
        if time.monotonic() > deadline:
            raise SystemExit(f"timed out after {seconds} s waiting for {what}")
        time.sleep(every)


def kill_serving(vault):
    """End the process that proves itself the service of `vault`, if any."""
    import reviewserve
    found = reviewserve.find_running(vault)
    if found is not None:
        try:
            os.kill(found["pid"], 9)
        except OSError:
            pass


def start_service(project, port, env):
    """Run `compass review --serve` in `project` and return its service once it
    proves itself: `{"pid", "port", "secret", "kind", "child", "vault"}`.
    `kind` is `machine` when the process is the one the machine record names,
    else `per-project`. A project already served is refused, so every figure
    is of a process this run started."""
    import reviewserve
    check_port(port)
    vault = Path(project) / ".compass"
    earlier = reviewserve.find_running(vault)
    if earlier is not None:
        raise SystemExit(f"a service of an earlier run serves {project}: stop process {earlier['pid']}")
    child = subprocess.Popen([sys.executable, str(COMPASS), "review", "--serve", "--port", str(port)],
                             cwd=project, env={**env, "CLAUDE_PROJECT_DIR": str(project)}, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)

    def serving():
        if child.poll() not in (None, 0):
            raise SystemExit(f"compass review --serve exited {child.returncode} in {project}")
        return reviewserve.find_running(vault)

    try:
        info = wait_until(serving, START_SECONDS, f"a service for {project}")
        check_port(info["port"])
        record = Path(env["COMPASS_HOME"]) / MACHINE_RECORD
        machine = record.is_file() and json.loads(record.read_text(encoding="utf-8")).get("pid") == info["pid"]
    except BaseException:
        child.kill()
        child.wait()
        kill_serving(vault)
        raise
    return {**info, "kind": "machine" if machine else "per-project", "child": child, "vault": vault}


def stop_services(services):
    """End every service of `services` by its process id, also one that
    started itself again under another id."""
    for service in services:
        if service["child"].poll() is None:
            service["child"].kill()
            service["child"].wait()
        kill_serving(service["vault"])


def review_url(service, review_id, tail=""):
    import reviewserve
    token = reviewserve.token_for(service["secret"], review_id)
    return f"http://127.0.0.1:{service['port']}/r/{review_id}/{token}{tail}"


def wait_list(service, project):
    """Wait until the waiting list holds every waiting review of `project` but
    the one the address names."""
    url = review_url(service, project["waiting"][0], "/waiting?after=0")
    expected = len(project["waiting"]) - 1
    wait_until(lambda: json.loads(fetch(url))["count"] == expected, START_SECONDS,
               f"a list of {expected} waiting reviews of {project['name']}", every=0.02)
    return url


def is_drawn(browser, expression, seconds, frame=False):
    """Whether `expression` turns true in the page within `seconds`, looked at
    every few milliseconds."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if browser.eval(expression, frame=frame):
                return True
        except Exception:  # noqa: BLE001 - the page is between two documents
            pass
        time.sleep(0.005)
    return False


def median_ms(action, times):
    action()
    taken = []
    for _ in range(times):
        begin = time.perf_counter()
        action()
        taken.append((time.perf_counter() - begin) * 1000)
    return statistics.median(taken)


# ----- the browser

def open_browser():
    import review_browser
    executable = review_browser.find_chrome()
    if executable is None:
        raise SystemExit("no Chrome or Edge to run headless")
    return review_browser.HeadlessBrowser(executable, SCRATCH / "browser")


def time_until_drawn(browser, script, previous, seconds=DRAW_SECONDS):
    """Milliseconds from running `script` in the page until the address has left
    `previous` and the review's page shows its note layer."""
    begin = time.perf_counter()
    browser.eval(f"setTimeout(function(){{{script}}},0)")

    def drawn():
        try:
            return (browser.eval(f"location.pathname !== {json.dumps(previous)}")
                    and browser.eval(DRAWN, frame=True))
        except Exception:  # noqa: BLE001 - the page is between two documents
            return False

    wait_until(drawn, seconds, "the clicked review to draw", every=0.005)
    return (time.perf_counter() - begin) * 1000


def click_waiting_links(browser, url, clicks=CLICKS):
    """Median milliseconds from a click on a review in the bar's waiting list to
    that review drawn, over `clicks` reviews."""
    browser.open(url)
    browser.wait(DRAWN, seconds=DRAW_SECONDS, frame=True, what="the first review to draw")
    taken = []
    for number in range(clicks):
        previous = browser.eval("location.pathname")
        taken.append(time_until_drawn(
            browser, f"document.querySelectorAll('.waiting-on-you a')[{number}].click()", previous))
    return statistics.median(taken)


def page_bytes(url):
    """The bytes a browser with an empty cache loads for the page at `url`: the
    document, its scripts and styles, and its first page frame."""
    base = url[:url.index("/", len("http://"))]
    body = fetch(url)
    text = body.decode("utf-8", errors="replace")
    named = re.findall(r'(?:src|href)="(/static/[^"]+)"', text) + re.findall(r'<iframe src="([^"]+)"', text)[:1]
    return len(body) + sum(len(fetch(base + html.unescape(path))) for path in named)


def read_new_text(path, start):
    """What the file at `path` holds past its first `start` bytes."""
    return path.read_bytes()[start:].decode("utf-8", errors="replace") if path.is_file() else ""


def home_address(project, env):
    """The address of the page for every project, as `compass review --all`
    prints it or hands it to a browser."""
    launches = Path(env["COMPASS_NO_LAUNCH"])
    start = launches.stat().st_size if launches.is_file() else 0
    done = subprocess.run([sys.executable, str(COMPASS), "review", "--all"], cwd=project,
                          env={**env, "CLAUDE_PROJECT_DIR": str(project)}, capture_output=True, text=True,
                          encoding="utf-8", timeout=START_SECONDS, creationflags=NO_WINDOW)
    said = done.stdout + read_new_text(launches, start)
    found = re.findall(r"http://127\.0\.0\.1:(\d+)(/home/[A-Za-z0-9_-]+)", said)
    if done.returncode != 0 or not found:
        raise SystemExit(f"compass review --all named no page for every project: {done.stdout}{done.stderr}")
    port, path = found[-1]
    check_port(int(port))
    return f"http://127.0.0.1:{port}{path}"


def measure_home(project, pid, env, rate, idle_seconds):
    """The figures of the page for every project, which the service `pid`
    serves."""
    url = home_address(project, env)
    begin = time.perf_counter()
    fetch(url)
    cold = (time.perf_counter() - begin) * 1000
    figures = {"home_list_cold_ms": cold, "home_list_warm_ms": median_ms(lambda: fetch(url), WARM_ASKS)}
    browser = open_browser()
    try:
        begin = time.perf_counter()
        browser.link.call("Page.navigate", {"url": url})
        if not is_drawn(browser, HOME_DRAWN, DRAW_SECONDS):
            raise SystemExit(f"the page for every project did not draw in {DRAW_SECONDS} s")
        figures["home_draw_s"] = time.perf_counter() - begin
        figures["home_page_bytes"] = browser.eval(LOADED_BYTES)
        browser.link.call("Performance.enable")

        def read_metric(name):
            found = browser.link.call("Performance.getMetrics")["metrics"]
            return next(m["value"] for m in found if m["name"] == name)

        before, cycles = read_metric("TaskDuration"), read_counters(pid)[1]
        time.sleep(idle_seconds)
        figures["home_tab_cpu_s"] = (read_metric("TaskDuration") - before) * IDLE_SECONDS / idle_seconds
        figures["home_tab_heap_mb"] = read_metric("JSHeapUsedSize") / 1048576
        figures["home_open_service_cpu_s"] = (read_counters(pid)[1] - cycles) / rate * IDLE_SECONDS / idle_seconds
        previous = browser.eval("location.pathname")
        figures["home_click_ms"] = time_until_drawn(
            browser, "document.querySelector('a[href*=\"/go/\"]').click()", previous)
    finally:
        browser.close()
    return figures


# ----- the run

def measure(design, projects, env, idle_seconds, with_home, with_lists=True):
    """The figures of `design` over `projects`, the project with the most
    waiting reviews first. Without `with_lists`, only the processes are
    measured, and no review route is asked."""
    services, cold, lists = [], [], []
    try:
        for number, project in enumerate(projects):
            begin = time.perf_counter()
            service = start_service(project["path"], PROJECT_PORT + number, env)
            services.append(service)
            if service["kind"] != design:
                raise SystemExit(f"compass review --serve gave a {service['kind']} service, not a {design} one")
            if not with_lists:
                continue
            lists.append(wait_list(service, project))
            cold.append((time.perf_counter() - begin) * 1000)
            print(f"  {project['name']}: list full {cold[-1]:.0f} ms after the start", flush=True)
        if with_lists:
            warm = [median_ms(lambda: fetch(url), WARM_ASKS) for url in lists]
            with concurrent.futures.ThreadPoolExecutor(len(lists)) as pool:
                fan_out = median_ms(lambda: list(pool.map(fetch, lists)), FAN_OUTS)
            for service, project in zip(services, projects):
                fetch(review_url(service, project["waiting"][0]))

        rate = read_cycle_rate()
        time.sleep(SETTLE_SECONDS)
        pids = [s["pid"] for s in services]
        before = {pid: read_counters(pid) for pid in set(pids)}
        print(f"  idle for {idle_seconds} s", flush=True)
        time.sleep(idle_seconds)
        after = {pid: read_counters(pid) for pid in set(pids)}

        rows = []
        for number, (service, project) in enumerate(zip(services, projects)):
            private, cycles = after[service["pid"]]
            idle = cycles - before[service["pid"]][1]
            rows.append({"name": project["name"], "waiting": len(project["waiting"]), "ended": project["ended"],
                         "private_mb": private, "idle_cycles": idle,
                         "idle_cpu_s": idle / rate * IDLE_SECONDS / idle_seconds})
            if with_lists:
                rows[-1].update(list_cold_ms=cold[number], list_warm_ms=warm[number])
        figures = {"private_mb": sum(after[pid][0] for pid in set(pids)),
                   "idle_cpu_s": sum(after[pid][1] - before[pid][1] for pid in set(pids))
                   / rate * IDLE_SECONDS / idle_seconds}
        if with_lists:
            browser = open_browser()
            try:
                for number in (0, 1):
                    url = review_url(services[number], projects[number]["waiting"][0])
                    rows[number]["click_ms"] = click_waiting_links(browser, url)
                    rows[number]["page_bytes"] = page_bytes(url)
            finally:
                browser.close()
            figures["list_all_warm_ms"] = fan_out
        if with_home:
            figures.update(measure_home(projects[0]["path"], pids[0], env, rate, idle_seconds))
    finally:
        stop_services(services)
    return {"design": design, "projects": len(projects), "processes": len(set(pids)), "idle_seconds": idle_seconds,
            "cycles_per_second": rate, "figures": figures, "rows": rows}


def find_misses(result, baseline, only=None):
    """One line for each figure of `result` over its budget. With `only`, those
    figures alone count, and each one not measured is a line too."""
    figures = result["figures"]
    unmeasured = [f"{name}: not measured" for name in only or () if name not in figures]
    if only is not None:
        figures = {name: value for name, value in figures.items() if name in only}
    budgets = {"idle_cpu_s": IDLE_CPU_SECONDS, "home_list_warm_ms": LIST_WARM_MS, "home_page_bytes": PAGE_BYTES,
               "home_draw_s": DRAW_PAGE_SECONDS, "home_tab_cpu_s": IDLE_CPU_SECONDS}
    if result["design"] == "machine":
        budgets["private_mb"] = MACHINE_MEMORY_MB
    else:
        largest = max(baseline["rows"], key=lambda row: row["waiting"])
        budgets["private_mb"] = largest["private_mb"] + MEMORY_PER_PROJECT_MB * (result["projects"] - 1)
    return unmeasured + [f"{name}: {figures[name]:.3f} is over the budget of {budget:.3f}"
                         for name, budget in budgets.items() if name in figures and figures[name] > budget]


def read_baseline():
    found = FIGURES.search(BASELINE.read_text(encoding="utf-8")) if BASELINE.is_file() else None
    if found is None:
        raise SystemExit("BASELINE.md holds no figures: run measure.py --design per-project first")
    return json.loads(found.group(1))


def describe_rows(result, tabs):
    """The report of a run: the measured rows as Markdown, or one line for a
    run of the process figures alone."""
    if "list_all_warm_ms" not in result["figures"]:
        return (f"{result['projects']} projects, {result['processes']} processes: "
                f"{result['figures']['private_mb']:.1f} private MB, "
                f"{result['figures']['idle_cpu_s']:.3f} idle processor s per 10 min")
    rows = result["rows"]
    largest, others = rows[0], rows[1:]

    def middle(key):
        return statistics.median(row[key] for row in others)

    figures = result["figures"]
    total_cold = sum(row["list_cold_ms"] for row in rows)
    shared = result["processes"] < result["projects"]

    def of_one_process(value, form):
        return "shared" if shared else format(value, form)

    lines = [
        "| Service | Processes | Private MB | Idle processor s per 10 min | List cold ms | List warm ms "
        "| Click to drawn ms | Bytes a click loads |",
        "|---|---|---|---|---|---|---|---|",
        f"| the project with {largest['waiting']:,} waiting | 1 | {of_one_process(largest['private_mb'], '.1f')} "
        f"| {of_one_process(largest['idle_cpu_s'], '.3f')} | {largest['list_cold_ms']:.0f} "
        f"| {largest['list_warm_ms']:.1f} | {largest['click_ms']:.0f} | {largest['page_bytes']:,} |",
        f"| one project with {others[0]['waiting']} waiting and {others[0]['ended']} ended (median of "
        f"{len(others)}; click and bytes of {others[0]['name']}) | 1 | {of_one_process(middle('private_mb'), '.1f')} "
        f"| {of_one_process(middle('idle_cpu_s'), '.3f')} | {middle('list_cold_ms'):.0f} "
        f"| {middle('list_warm_ms'):.1f} | {others[0]['click_ms']:.0f} | {others[0]['page_bytes']:,} |",
        f"| all {result['projects']} projects | {result['processes']} | {figures['private_mb']:.1f} "
        f"| {figures['idle_cpu_s']:.3f} | {total_cold:.0f} (starts in turn) "
        f"| {figures['list_all_warm_ms']:.1f} (asked at once) | | |",
    ]
    for name, value in figures.items():
        if name.startswith("home_"):
            lines.append(f"\n{name}: {value:.3f}")
    if tabs is not None:
        draw = "none drew" if tabs["draw_ms"] is None else f"median draw {tabs['draw_ms']:.0f} ms"
        lines.append(f"\n{tabs['tabs']} tabs of one project: {tabs['drawn']} drew ({draw}), "
                     f"{tabs['updated']} got a live update.")
    return "\n".join(lines)


def describe_baseline(result, tabs):
    """The whole text of `BASELINE.md`."""
    import make_projects
    shape = make_projects.SHAPE
    commit = subprocess.run(["git", "rev-parse", "--short=10", "HEAD"], cwd=HERE, capture_output=True,
                            text=True, encoding="utf-8", check=True, creationflags=NO_WINDOW).stdout.strip()
    kept = {key: result[key] for key in ("design", "projects", "processes", "idle_seconds", "cycles_per_second",
                                         "figures", "rows")}
    kept["tabs"] = tabs
    return (
        "# Cost of one review service per project\n\n"
        f"Measured {time.strftime('%Y-%m-%d')} by `python measure.py --design per-project`, code at `{commit}`, on "
        f"{platform.system()} {platform.release()}, {os.cpu_count()} logical processors, Python "
        f"{platform.python_version()}.\n\n"
        f"Projects: one with {shape['largest_waiting']:,} waiting reviews, and {shape['projects']} with "
        f"{shape['waiting']} waiting and {shape['ended']} ended reviews each, all written through `reviewlib` "
        "(`make_projects.py`).\n\n"
        f"{describe_rows(result, tabs)}\n\n"
        "- Private MB: private bytes after the idle window, each service having read its reviews and drawn one bar.\n"
        f"- Idle processor: `QueryProcessCycleTime` over {result['idle_seconds']} s with no page connected, as "
        f"seconds at {result['cycles_per_second'] / 1e9:.2f} billion cycles per second, per 10 minutes.\n"
        "- List cold: from the start of `compass review --serve` to a waiting list that holds every waiting review. "
        "The files are in the system's file cache.\n"
        f"- List warm: the median of {WARM_ASKS} asks of the bar's waiting list, which answers 20 rows and a count.\n"
        f"- Click to drawn: the median of {CLICKS} clicks in a bar's \"Waiting on you\" list, in a headless "
        "browser, to the clicked review's page with its note layer.\n"
        "- Bytes a click loads: the bar, its scripts and styles, and its page, with an empty cache.\n"
        "- Tabs: a shown review holds 2 connections (`/live` and its page's event stream) and a browser opens "
        "at most 6 to one port, so the tabs past the third wait.\n\n"
        "The figures `--check` reads:\n\n"
        f"```json\n{json.dumps(kept, indent=1)}\n```\n")


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Measure the cost of the review service on scratch projects.")
    parser.add_argument("--design", choices=("per-project", "machine"), required=True)
    parser.add_argument("--home", action="store_true", help="also measure the page for every project")
    parser.add_argument("--check", action="store_true", help="exit 1 when a figure is over its budget")
    parser.add_argument("--only", type=lambda text: tuple(text.split(",")),
                        help=f"the figures to check, with commas between them: {', '.join(ALL_FIGURES)}")
    parser.add_argument("--rebuild", action="store_true", help="build the scratch projects again")
    parser.add_argument("--idle-seconds", type=int, default=IDLE_SECONDS)
    args = parser.parse_args(argv)
    if args.home and args.design != "machine":
        parser.error("--home goes with --design machine")
    for name in args.only or ():
        if name not in ALL_FIGURES:
            parser.error(f"--only names no figure {name!r}")
        if name in HOME_FIGURES and not args.home:
            parser.error(f"--only {name} goes with --home")
    if args.idle_seconds < 1:
        parser.error("--idle-seconds is at least 1")
    return args


def main(argv=None):
    args = parse_args(argv)
    _kernel()
    env = use_scratch()
    if args.design == "machine":
        env["COMPASS_REVIEW_SERVICE"] = "rust"
    else:
        env.pop("COMPASS_REVIEW_SERVICE", None)
    baseline = read_baseline() if args.check and args.design == "per-project" else None
    import make_projects
    import tabs as tab_bench
    with_lists = args.home or args.only is None or not set(args.only) <= set(PROCESS_FIGURES)
    if with_lists:
        open_browser().close()
    projects = make_projects.build(SCRATCH / "projects", rebuild=args.rebuild)
    result = measure(args.design, projects, env, args.idle_seconds, args.home, with_lists)
    print(describe_rows(result, None), flush=True)
    if args.design == "per-project" and with_lists:
        opened = tab_bench.run(BASELINE_TABS, env)
        print(f"{opened['tabs']} tabs of one project: {opened['drawn']} drew, {opened['updated']} got a live update")
        if args.idle_seconds == IDLE_SECONDS:
            BASELINE.write_text(describe_baseline(result, opened), encoding="utf-8", newline="\n")
            print(f"wrote {BASELINE}")
        else:
            print(f"{BASELINE.name} is written by a run of every figure with the full idle window of "
                  f"{IDLE_SECONDS} s")
    if not args.check:
        return 0
    misses = find_misses(result, baseline, args.only)
    for miss in misses:
        print(miss)
    return 1 if misses else 0


if __name__ == "__main__":
    sys.exit(main())
