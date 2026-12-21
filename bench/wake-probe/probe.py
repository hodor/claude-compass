#!/usr/bin/env python3
"""Probe for what wakes an idle Claude Code session and what its hooks receive.

One script serves every part of the probe plugin:

  monitor      the plugin monitor: prints one line per new `monitor-*` trigger file
  rewake       the `asyncRewake` hook: exits 2 with a message on a new `rewake-*` file
  log EVENT    a logging hook: appends the hook's whole stdin input as one JSON line
  trigger KIND creates a trigger file (KIND is `monitor` or `rewake`)
  lock hold|check PATH
               holds an OS byte lock until killed, or reports whether it is held
  survivor     a background command that appends a heartbeat line at an interval
  survive-check
               reports whether the survivor's heartbeat is still arriving
  whoami       finds the Claude Code process id of the session this process runs in
  verdict      reads the log and prints, per trigger, whether the agent took a turn
  report       prints one line per log line, with the keys of each hook's input

State lives in one directory, `WAKE_PROBE_DIR`, else `<CLAUDE_PROJECT_DIR>/.wake-probe`,
else `<cwd>/.wake-probe`:

  probe-log.jsonl   one JSON object per line from every part, in time order
  survivor.jsonl    the survivor's heartbeat lines
  triggers/         trigger files, named `<kind>-<millis>-<pid>`

Every log line carries `ts` (epoch seconds), `source`, `pid` and `dir` (the state
directory it was written to). A hook line also carries `event` and `input`, the
parsed stdin of the hook.
"""

import argparse
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time

LOG_NAME = "probe-log.jsonl"
SURVIVOR_NAME = "survivor.jsonl"
TRIGGER_DIR = "triggers"
TRIGGER_KINDS = ("monitor", "rewake")
LOG_LOCK_WAIT = 15.0
IDLE_EVENTS = ("Stop", "SessionStart")
SESSION_BOUNDARY_EVENTS = ("SessionStart", "SessionEnd")

EXIT_FREE = 0
EXIT_HELD = 3

TH32CS_SNAPPROCESS = 0x2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
INVALID_HANDLE_VALUE = 2**64 - 1 if sys.maxsize > 2**32 else 2**32 - 1


def state_dir():
    """The directory every part of the probe reads and writes."""
    explicit = os.environ.get("WAKE_PROBE_DIR")
    if explicit:
        return explicit
    base = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    return os.path.join(base, ".wake-probe")


def trigger_dir():
    return os.path.join(state_dir(), TRIGGER_DIR)


def take_lock(fd):
    """Lock the first byte of the open descriptor without waiting; OSError when
    another descriptor holds it."""
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def free_lock(fd):
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


def lock_is_held(path):
    """True when another process holds the byte lock on `path`. A free lock is
    taken and released again at once."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    try:
        try:
            take_lock(fd)
        except OSError:
            return True
        free_lock(fd)
        return False
    finally:
        os.close(fd)


@contextlib.contextmanager
def log_lock():
    """Serialize log appends across processes with a lock file beside the log.
    Raises TimeoutError when the lock stays taken for LOG_LOCK_WAIT seconds."""
    os.makedirs(state_dir(), exist_ok=True)
    fd = os.open(os.path.join(state_dir(), LOG_NAME + ".lock"), os.O_RDWR | os.O_CREAT)
    deadline = time.monotonic() + LOG_LOCK_WAIT
    try:
        while True:
            try:
                take_lock(fd)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError("log lock held for %.0f s" % LOG_LOCK_WAIT)
                time.sleep(0.01)
        try:
            yield
        finally:
            free_lock(fd)
    finally:
        os.close(fd)


def append_line(name, record):
    data = (json.dumps(record, ensure_ascii=True) + "\n").encode("utf-8")
    with log_lock():
        with open(os.path.join(state_dir(), name), "ab") as handle:
            handle.write(data)


def log(source, **fields):
    record = {"ts": time.time(), "source": source, "pid": os.getpid(), "dir": state_dir()}
    record.update(fields)
    append_line(LOG_NAME, record)
    return record


def read_log(path=None):
    """The log's lines as parsed objects, each with its 1-based `line` number.
    A line that is not JSON is kept as `{"line": n, "unparsed": text}`."""
    path = path or os.path.join(state_dir(), LOG_NAME)
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for number, text in enumerate(handle, 1):
            text = text.strip()
            if not text:
                continue
            try:
                row = json.loads(text)
            except ValueError:
                row = {"unparsed": text}
            if not isinstance(row, dict):
                row = {"unparsed": text}
            row["line"] = number
            rows.append(row)
    return rows


def trigger_names(kind):
    """Trigger files of one kind now in the trigger folder, sorted by name. A
    folder that does not exist yet holds none."""
    prefix = kind + "-"
    try:
        names = os.listdir(trigger_dir())
    except FileNotFoundError:
        return []
    return sorted(n for n in names if n.startswith(prefix) and not n.endswith(".tmp"))


def make_trigger(kind):
    """Create one trigger file whole, so a watcher never sees a half-written one.
    The log line comes first, so a watcher's line always follows it."""
    name = "%s-%d-%d" % (kind, int(time.time() * 1000), os.getpid())
    folder = trigger_dir()
    os.makedirs(folder, exist_ok=True)
    final = os.path.join(folder, name)
    partial = final + ".tmp"
    with open(partial, "w", encoding="utf-8") as handle:
        json.dump({"ts": time.time(), "kind": kind}, handle)
    log("trigger", kind=kind, name=name)
    os.replace(partial, final)
    return name


def watch(source, kind, poll, max_seconds, on_new):
    """Start line, then poll for new trigger files of `kind` until `on_new(name)`
    returns an exit code or the time runs out (then `timeout`/`end` and exit 0)."""
    seen = set(trigger_names(kind))
    log(
        source,
        phase="start",
        ppid=os.getppid(),
        cwd=os.getcwd(),
        session=os.environ.get("CLAUDE_CODE_SESSION_ID"),
        baseline=sorted(seen),
    )
    deadline = time.monotonic() + max_seconds if max_seconds else None
    while deadline is None or time.monotonic() < deadline:
        for name in trigger_names(kind):
            if name in seen:
                continue
            seen.add(name)
            code = on_new(name)
            if code is not None:
                return code
        time.sleep(poll)
    log(source, phase="end")
    return 0


def run_monitor(poll, max_seconds):
    """Print one line per trigger file that appears after the start. Nothing else
    reaches stdout, because every stdout line is a notification to Claude."""

    def emit(name):
        print("wake-probe monitor: trigger %s" % name, flush=True)
        log("monitor", phase="emit", name=name)

    return watch("monitor", "monitor", poll, max_seconds, emit)


def run_rewake(poll, max_seconds):
    """Wait for a new `rewake-*` file, then exit 2 with a message on stderr, which
    an `asyncRewake` hook shows to Claude as a system reminder."""

    def fire(name):
        log("rewake", phase="fire", name=name)
        sys.stderr.write("wake-probe rewake: trigger %s\n" % name)
        sys.stderr.flush()
        return 2

    return watch("rewake", "rewake", poll, max_seconds, fire)


def run_log(event):
    """Append the hook's stdin as one line. Prints nothing, because a hook's
    stdout can reach Claude."""
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    fields = {
        "event": event,
        "ppid": os.getppid(),
        "cwd": os.getcwd(),
        "session_env": os.environ.get("CLAUDE_CODE_SESSION_ID"),
    }
    try:
        fields["input"] = json.loads(raw)
    except ValueError:
        fields["input"] = None
        fields["raw"] = raw
    log("hook", **fields)
    return 0


def run_lock_hold(path, seconds):
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    try:
        try:
            take_lock(fd)
        except OSError:
            print("busy", flush=True)
            return 1
        print("held", flush=True)
        deadline = time.monotonic() + seconds if seconds else None
        while deadline is None or time.monotonic() < deadline:
            time.sleep(0.1)
        free_lock(fd)
        return 0
    finally:
        os.close(fd)


def run_lock_check(path):
    held = lock_is_held(path)
    print("held" if held else "free", flush=True)
    return EXIT_HELD if held else EXIT_FREE


def run_survivor(interval, max_seconds):
    """Append a heartbeat line every `interval` seconds until a stop signal, the
    time limit or a kill."""
    stop = {"signal": None}

    def on_signal(signum, _frame):
        stop["signal"] = int(signum)

    for name in ("SIGTERM", "SIGINT", "SIGBREAK", "SIGHUP"):
        number = getattr(signal, name, None)
        if number is not None:
            with contextlib.suppress(ValueError, OSError):
                signal.signal(number, on_signal)
    log(
        "survivor",
        phase="start",
        ppid=os.getppid(),
        session=os.environ.get("CLAUDE_CODE_SESSION_ID"),
    )
    deadline = time.monotonic() + max_seconds if max_seconds else None
    count = 0
    while stop["signal"] is None and (deadline is None or time.monotonic() < deadline):
        count += 1
        append_line(
            SURVIVOR_NAME, {"ts": time.time(), "pid": os.getpid(), "ppid": os.getppid(), "n": count}
        )
        time.sleep(interval)
    log(
        "survivor",
        phase="signal" if stop["signal"] is not None else "end",
        beats=count,
        signum=stop["signal"],
    )
    return 0


def survivor_age():
    """Seconds since the last heartbeat line, or None when there is none."""
    path = os.path.join(state_dir(), SURVIVOR_NAME)
    if not os.path.exists(path):
        return None
    last = None
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for text in handle:
            text = text.strip()
            if not text:
                continue
            try:
                last = json.loads(text)
            except ValueError:
                continue
    if not isinstance(last, dict) or "ts" not in last:
        return None
    return time.time() - float(last["ts"])


def run_survive_check(within):
    age = survivor_age()
    if age is None:
        print("no-heartbeat in %s" % os.path.join(state_dir(), SURVIVOR_NAME))
        return 2
    if age <= within:
        print("alive age=%.1fs" % age)
        return 0
    print("stopped age=%.1fs" % age)
    return 1


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    def kernel32():
        """kernel32 with argument and result types set for every call the probe makes."""
        dll = ctypes.WinDLL("kernel32", use_last_error=True)
        entry = ctypes.POINTER(ProcessEntry)
        dll.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        dll.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        dll.Process32FirstW.argtypes = [ctypes.c_void_p, entry]
        dll.Process32FirstW.restype = wintypes.BOOL
        dll.Process32NextW.argtypes = [ctypes.c_void_p, entry]
        dll.Process32NextW.restype = wintypes.BOOL
        dll.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        dll.OpenProcess.restype = ctypes.c_void_p
        dll.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
        dll.GetExitCodeProcess.restype = wintypes.BOOL
        dll.CloseHandle.argtypes = [ctypes.c_void_p]
        dll.CloseHandle.restype = wintypes.BOOL
        return dll


def process_table():
    """Map pid to (parent pid, executable name) for every running process."""
    if sys.platform == "win32":
        return _process_table_windows()
    out = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid=,comm="],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    ).stdout
    table = {}
    for text in out.splitlines():
        parts = text.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            table[int(parts[0])] = (int(parts[1]), os.path.basename(parts[2]))
    return table


def _process_table_windows():
    kernel = kernel32()
    snapshot = kernel.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == INVALID_HANDLE_VALUE:
        raise OSError("CreateToolhelp32Snapshot failed (error %d)" % ctypes.get_last_error())
    table = {}
    entry = ProcessEntry()
    entry.dwSize = ctypes.sizeof(ProcessEntry)
    try:
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            table[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return table


def ancestor_chain(table, pid, limit=40):
    """The process `pid` followed by its parents, each as {"pid", "name"}; the
    walk stops at a parent missing from the table or at a repeated pid."""
    chain, seen = [], set()
    while pid in table and pid not in seen and len(chain) < limit:
        seen.add(pid)
        parent, name = table[pid]
        chain.append({"pid": pid, "name": name})
        pid = parent
    return chain


def walk_for_claude(chain):
    """The first ancestor, after the process itself, whose name holds `claude`."""
    for item in chain[1:]:
        if "claude" in item["name"].lower():
            return item
    return None


def pid_alive(pid):
    """True while process `pid` runs. Windows reads the process's exit code, where
    STILL_ACTIVE means running; other systems send signal 0."""
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    kernel = kernel32()
    handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        kernel.CloseHandle(handle)


def agents_row(session_id, runner=subprocess.run):
    """The `claude agents --json` row whose `sessionId` is `session_id`, with an
    `error` text in place of the row when the listing cannot answer."""
    exe = shutil.which("claude")
    if not exe:
        return {"error": "claude not on PATH"}
    try:
        done = runner(
            [exe, "agents", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"error": "%s: %s" % (type(exc).__name__, exc)}
    try:
        rows = json.loads(done.stdout)
    except ValueError:
        return {"error": "not JSON (exit %s)" % done.returncode}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("sessionId") == session_id:
            return row
    return {"error": "no row for session %s" % session_id}


def run_whoami(use_agents):
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    chain = ancestor_chain(process_table(), os.getpid())
    walk = walk_for_claude(chain)
    result = {
        "session_id": session,
        "self_pid": os.getpid(),
        "chain": chain,
        "walk_pid": walk["pid"] if walk else None,
        "walk_name": walk["name"] if walk else None,
        "walk_alive": pid_alive(walk["pid"]) if walk else None,
    }
    if use_agents and session:
        row = agents_row(session)
        result["agents_pid"] = row.get("pid")
        result["agents_status"] = row.get("status")
        result["agents_error"] = row.get("error")
    else:
        result["agents_pid"] = result["agents_status"] = None
        result["agents_error"] = "not asked" if not use_agents else "no session id"
    result["agree"] = result["walk_pid"] is not None and result["walk_pid"] == result["agents_pid"]
    print(json.dumps(result, indent=2))
    return 0


def session_of(row):
    """The `session_id` in a hook row's input, or None."""
    data = row.get("input") if row else None
    return data.get("session_id") if isinstance(data, dict) else None


def verdicts(rows):
    """One verdict per trigger row.

    The anchor is the last hook line before the trigger. The session was idle at
    the trigger when that line is a Stop or a SessionStart; `idle_seconds` is the
    time from it to the trigger. `turn` is the first hook line after the trigger
    in the same session, before any session boundary:
      woke            a Stop line, with no UserPromptSubmit before it
      human-prompted  a UserPromptSubmit line
      no-turn         neither line before the session ended or a new one began
      not-idle        the anchor is another event: the agent was mid-turn
    `emitted` is the monitor or rewake line for the trigger's name anywhere in the
    log, and `emit_count` how many such lines there are.
    """
    out = []
    for index, row in enumerate(rows):
        if row.get("source") != "trigger":
            continue
        name = row.get("name")
        marks = [r for r in rows if r.get("name") == name and r.get("phase") in ("emit", "fire")]
        before = [r for r in rows[:index] if r.get("source") == "hook"]
        anchor = before[-1] if before else None
        idle = anchor is None or anchor.get("event") in IDLE_EVENTS
        turn, evidence = ("no-turn" if idle else "not-idle"), None
        session = session_of(anchor)
        for later in rows[index + 1 :] if idle else []:
            if later.get("source") != "hook":
                continue
            event = later.get("event")
            other = session_of(later)
            if event in SESSION_BOUNDARY_EVENTS or (session and other and other != session):
                break
            if event == "UserPromptSubmit":
                turn, evidence = "human-prompted", later
                break
            if event == "Stop":
                turn, evidence = "woke", later
                break
        tasks = None
        if evidence and isinstance(evidence.get("input"), dict):
            tasks = evidence["input"].get("background_tasks")
        out.append(
            {
                "trigger": name,
                "kind": row.get("kind"),
                "trigger_line": row["line"],
                "emitted": bool(marks),
                "emit_count": len(marks),
                "emitted_line": marks[0]["line"] if marks else None,
                "was_idle": idle and anchor is not None,
                "anchor_line": anchor["line"] if anchor else None,
                "idle_seconds": round(row["ts"] - anchor["ts"], 1) if anchor and idle else None,
                "turn": turn,
                "turn_line": evidence["line"] if evidence else None,
                "turn_event": evidence.get("event") if evidence else None,
                "background_tasks_at_stop": tasks if isinstance(tasks, list) else None,
            }
        )
    return out


def run_verdict(as_json):
    result = verdicts(read_log())
    if as_json:
        print(json.dumps(result, indent=2))
        return 0
    if not result:
        print("no trigger in %s" % os.path.join(state_dir(), LOG_NAME))
    for item in result:
        idle = "-" if item["idle_seconds"] is None else "%ss" % item["idle_seconds"]
        print(
            "trigger=%s kind=%s idle=%s emitted=%s emit_count=%d turn=%s turn_line=%s "
            "trigger_line=%s"
            % (
                item["trigger"],
                item["kind"],
                idle,
                "yes" if item["emitted"] else "no",
                item["emit_count"],
                item["turn"],
                item["turn_line"],
                item["trigger_line"],
            )
        )
    return 0


def report_line(row):
    """One text line for a log row: number, time, source, event or phase, name and,
    for a hook, the keys of its input and the count of its background tasks."""
    parts = ["%d" % row["line"]]
    if "unparsed" in row:
        return "%d unparsed" % row["line"]
    parts.append(time.strftime("%H:%M:%S", time.localtime(row["ts"])))
    parts.append(row.get("source", "?"))
    for key in ("event", "phase", "kind", "name"):
        if row.get(key):
            parts.append("%s=%s" % (key, row[key]))
    data = row.get("input")
    if isinstance(data, dict):
        parts.append("keys=" + ",".join(sorted(data)))
        if isinstance(data.get("background_tasks"), list):
            parts.append("background_tasks=%d" % len(data["background_tasks"]))
        if data.get("source"):
            parts.append("start_source=%s" % data["source"])
    return " ".join(parts)


def run_report():
    rows = read_log()
    if not rows:
        print("no log in %s" % os.path.join(state_dir(), LOG_NAME))
    for row in rows:
        print(report_line(row))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="probe.py", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("monitor", "rewake"):
        p = sub.add_parser(name)
        p.add_argument("--poll", type=float, default=0.5)
        p.add_argument("--max-seconds", type=float, default=0.0)
    p = sub.add_parser("log")
    p.add_argument("event")
    p = sub.add_parser("trigger")
    p.add_argument("kind", choices=TRIGGER_KINDS)
    p = sub.add_parser("lock")
    p.add_argument("action", choices=("hold", "check"))
    p.add_argument("path")
    p.add_argument("--seconds", type=float, default=0.0)
    p = sub.add_parser("survivor")
    p.add_argument("--interval", type=float, default=2.0)
    p.add_argument("--max-seconds", type=float, default=0.0)
    p = sub.add_parser("survive-check")
    p.add_argument("--within", type=float, default=10.0)
    p = sub.add_parser("whoami")
    p.add_argument("--no-agents", action="store_true")
    p = sub.add_parser("verdict")
    p.add_argument("--json", action="store_true")
    sub.add_parser("report")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.cmd == "monitor":
        return run_monitor(args.poll, args.max_seconds)
    if args.cmd == "rewake":
        return run_rewake(args.poll, args.max_seconds)
    if args.cmd == "log":
        return run_log(args.event)
    if args.cmd == "trigger":
        print(make_trigger(args.kind))
        return 0
    if args.cmd == "lock":
        if args.action == "hold":
            return run_lock_hold(args.path, args.seconds)
        return run_lock_check(args.path)
    if args.cmd == "survivor":
        return run_survivor(args.interval, args.max_seconds)
    if args.cmd == "survive-check":
        return run_survive_check(args.within)
    if args.cmd == "whoami":
        return run_whoami(not args.no_agents)
    if args.cmd == "report":
        return run_report()
    return run_verdict(args.json)


if __name__ == "__main__":
    sys.exit(main())
