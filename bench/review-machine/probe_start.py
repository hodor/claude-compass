"""Tries two ways for Windows to start a process at sign-in and start it again
after a crash, with no administrator rights.

    python probe_start.py --run [--dry-run]     install both, check that each starts
    python probe_start.py --report [--dry-run]  after a sign-out and sign-in: measure, then remove
    python probe_start.py --undo [--dry-run]    remove everything installed
    python probe_start.py --dry-run             print every step of the three

Route `task` is a Task Scheduler task of the current user with a sign-in
trigger and restart on failure. Route `startup` is a shortcut in the Startup
folder that starts a keeper, a small process that starts its child again when
the child ends with a code other than 0.

The child of both routes is this file's copy in the state folder, run with
`--child`: it writes its start time to a log and waits for a command. The state
folder is `%LOCALAPPDATA%/compass-probe-start`; its logs and `results.json`
stay after `--undo`. One install is reported once. A process is stopped by the
process id it logged, and only when its creation time matches that log line.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

NAME = "compass-probe-start"
ROUTES = ("task", "startup")
CHILD_LIFE_SECONDS = 4 * 3600
COMMAND_POLL_SECONDS = 0.5
# The keeper starts its child again after this pause, and gives up past this many
# restarts within the window.
KEEPER_PAUSE_SECONDS = 1
KEEPER_RESTARTS, KEEPER_WINDOW_SECONDS = 4, 60
START_SECONDS = 30
SIGN_IN_SECONDS = 120
# Task Scheduler's shortest restart interval is one minute.
RESTART_SECONDS = 150
QUIT_SECONDS = 10
# The longest one call of `schtasks`, PowerShell or `compass` may take.
CALL_SECONDS = 60
# How long before its first log line a process may have been created.
BIRTH_SECONDS = 60

STARTUP_FOLDER, PROGRAMS_FOLDER = 7, 2

PROCESS_TERMINATE = 0x0001
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 0x0102

SHORTCUT_SCRIPT = """$ErrorActionPreference = 'Stop'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:PROBE_LINK)
$link.TargetPath = $env:PROBE_TARGET
$link.Arguments = $env:PROBE_ARGUMENTS
$link.WorkingDirectory = $env:PROBE_FOLDER
$link.Save()"""

TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Compass throwaway probe: writes its start time to a log</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{user}</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>3</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>
      <Arguments>{arguments}</Arguments>
      <WorkingDirectory>{folder}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


# ----- places


def state_folder():
    return Path(os.environ["LOCALAPPDATA"]) / NAME


def known_folder(number):
    """The path of the shell folder `number` of the current user."""
    import ctypes

    buffer = ctypes.create_unicode_buffer(1024)
    ctypes.OleDLL("shell32").SHGetFolderPathW(None, number, None, 0, buffer)
    return Path(buffer.value)


def shortcut_path():
    return known_folder(STARTUP_FOLDER) / f"{NAME}.lnk"


def system_program(*parts):
    return str(Path(os.environ["SystemRoot"]).joinpath("System32", *parts))


def schtasks(*args):
    return [system_program("schtasks.exe"), *args]


def powershell():
    """The start of a Windows PowerShell 5.1 call; the script goes last."""
    return [system_program("WindowsPowerShell", "v1.0", "powershell.exe"), "-NoProfile", "-NonInteractive",
            "-Command"]


def windowless_python():
    """The `pythonw.exe` of the interpreter outside every virtual environment."""
    return str(Path(sys._base_executable).with_name("pythonw.exe"))


# ----- the log


def log(folder, name, **row):
    row = {"at": time.time(), "pid": os.getpid(), **row}
    with open(Path(folder) / f"{name}.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")


def read_log(folder, name):
    """The rows of the log `name`; a line that is still being written is left
    for the next read."""
    try:
        text = (Path(folder) / f"{name}.jsonl").read_text(encoding="utf-8")
    except OSError:
        return []
    rows = []
    for line in text.split("\n"):
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


# ----- processes


def _kernel32():
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    return kernel32


def memory_of(handle):
    """The memory figures of the process behind `handle`, in MB; the peaks can
    be read after the process has ended."""
    import ctypes
    from ctypes import wintypes

    names = ("peak_working_set", "working_set", "peak_paged_pool", "paged_pool", "peak_nonpaged_pool",
             "nonpaged_pool", "pagefile", "peak_private", "private")

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("page_faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in names]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    if not _kernel32().K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        return None
    return {f"{name}_mb": round(getattr(counters, name) / 1048576, 1)
            for name in ("private", "working_set", "peak_private", "peak_working_set")}


def find_process(row):
    """A handle to the running process that wrote the log row `row`, or None.
    A process that took the same id later was created after the row, so it is
    never the one returned."""
    import ctypes
    from ctypes import wintypes

    kernel32 = _kernel32()
    access = PROCESS_TERMINATE | PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE
    handle = kernel32.OpenProcess(access, False, row["pid"])
    if not handle:
        return None
    times = [wintypes.FILETIME() for _ in range(4)]
    if (kernel32.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT
            and kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times])):
        created = ((times[0].dwHighDateTime << 32) + times[0].dwLowDateTime) / 1e7 - 11644473600
        if row["at"] - BIRTH_SECONDS <= created <= row["at"] + 1:
            return handle
    kernel32.CloseHandle(handle)
    return None


def is_running(row):
    handle = find_process(row)
    if handle is None:
        return False
    _kernel32().CloseHandle(handle)
    return True


def kill(row):
    """Stop the process of `row` as Task Manager does, with exit code 1;
    returns whether a running process ended."""
    handle = find_process(row)
    if handle is None:
        return False
    kernel32 = _kernel32()
    ended = bool(kernel32.TerminateProcess(handle, 1)) and kernel32.WaitForSingleObject(handle, 5000) == 0
    kernel32.CloseHandle(handle)
    return ended


def logon_session():
    """The id of this sign-in: every process of one sign-in has the same, and a
    sign-out and sign-in makes a new one."""
    import ctypes
    from ctypes import wintypes

    class Luid(ctypes.Structure):
        _fields_ = [("low", wintypes.DWORD), ("high", wintypes.LONG)]

    class Statistics(ctypes.Structure):
        _fields_ = [("token_id", Luid), ("authentication_id", Luid), ("expiration", ctypes.c_longlong),
                    ("token_type", ctypes.c_int), ("impersonation", ctypes.c_int),
                    ("charged", wintypes.DWORD), ("available", wintypes.DWORD),
                    ("groups", wintypes.DWORD), ("privileges", wintypes.DWORD), ("modified_id", Luid)]

    kernel32 = _kernel32()
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
    token = wintypes.HANDLE()
    token_query, token_statistics = 0x0008, 10
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), token_query, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    statistics, length = Statistics(), wintypes.DWORD()
    try:
        if not advapi32.GetTokenInformation(token, token_statistics, ctypes.byref(statistics),
                                            ctypes.sizeof(statistics), ctypes.byref(length)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(token)
    return f"{statistics.authentication_id.high}:{statistics.authentication_id.low}"


def is_elevated():
    import ctypes

    return bool(ctypes.windll.shell32.IsUserAnAdmin())


# ----- the processes the routes start


def run_child(route, folder):
    """Log the start, then end with code 1 on the command `exit1` and with code
    0 on `quit` or after its lifetime."""
    name = f"{route}.child"
    log(folder, name, event="start", session=logon_session())
    command = Path(folder) / f"{route}.command"
    deadline = time.monotonic() + CHILD_LIFE_SECONDS
    while time.monotonic() < deadline:
        try:
            word = command.read_text(encoding="utf-8").strip()
        except OSError:
            word = ""
        if word in ("exit1", "quit"):
            command.unlink(missing_ok=True)
            log(folder, name, event=word)
            return 1 if word == "exit1" else 0
        time.sleep(COMMAND_POLL_SECONDS)
    return 0


def run_keeper(folder):
    """Start the child of the route `startup`, and start it again each time it
    ends with a code other than 0."""
    log(folder, "startup.keeper", event="keeper-start")
    restarts = []
    while True:
        child = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--child", "startup", str(folder)])
        code = child.wait()
        log(folder, "startup.keeper", event="child-ended", code=code)
        if code == 0:
            return 0
        now = time.monotonic()
        restarts = [at for at in restarts if now - at < KEEPER_WINDOW_SECONDS] + [now]
        if len(restarts) > KEEPER_RESTARTS:
            log(folder, "startup.keeper", event="gave-up")
            return 1
        time.sleep(KEEPER_PAUSE_SECONDS)


# ----- steps


class Steps:
    """The actions of the probe. With `dry`, each one is printed and none runs."""

    def __init__(self, dry):
        self.dry = dry

    def say(self, text):
        print(text, flush=True)

    def describe(self, argv, env=None, script=None, cwd=None):
        self.say("  run: " + subprocess.list2cmdline(argv))
        if cwd:
            self.say(f"       in {cwd}")
        for key, value in (env or {}).items():
            self.say(f"       with {key}={value}")
        if script:
            self.say("       script:")
            for line in script.splitlines():
                self.say("         " + line)

    def command(self, argv, env=None, script=None, cwd=None):
        """Run `argv`; `script` is a PowerShell script passed as its last
        argument. Returns the finished process, or None in a dry run."""
        self.describe(argv, env, script, cwd)
        if self.dry:
            return None
        try:
            done = subprocess.run([*argv, script] if script else argv, capture_output=True, text=True,
                                  errors="replace", cwd=cwd, env={**os.environ, **(env or {})},
                                  timeout=CALL_SECONDS)
        except subprocess.TimeoutExpired:
            done = subprocess.CompletedProcess(argv, 1, "", f"no end within {CALL_SECONDS} s")
        output = (done.stdout + done.stderr).strip()
        self.say(f"       exit {done.returncode}" + (f": {output}" if output else ""))
        return done

    def make_folder(self, path):
        self.say(f"  make folder: {path}")
        if not self.dry:
            path.mkdir(parents=True, exist_ok=True)

    def write(self, path, text, encoding="utf-8"):
        self.say(f"  write: {path}")
        if self.dry:
            for line in text.splitlines():
                self.say("         " + line)
            return
        scratch = path.with_name(path.name + ".new")
        scratch.write_text(text, encoding=encoding)
        os.replace(scratch, path)

    def copy(self, source, target):
        self.say(f"  copy: {source} -> {target}")
        if not self.dry:
            target.write_bytes(source.read_bytes())

    def keep_aside(self, path, stamp):
        """Rename a file of an earlier run, so this run starts a new one."""
        self.say(f"  if there: rename {path} to {path.name}.{stamp}")
        if not self.dry and path.exists():
            os.replace(path, path.with_name(f"{path.name}.{stamp}"))

    def remove(self, path):
        self.say(f"  remove: {path}")
        if not self.dry:
            path.unlink(missing_ok=True)

    def open_with_shell(self, path):
        self.say(f"  open as Explorer does at sign-in: {path}")
        if not self.dry:
            os.startfile(path)

    def wait_for(self, what, seconds, find):
        """The first value `find()` returns that is not None, or None after
        `seconds`."""
        self.say(f"  wait up to {seconds} s for {what}")
        if self.dry:
            return None
        deadline = time.monotonic() + seconds
        while True:
            found = find()
            if found is not None or time.monotonic() >= deadline:
                return found
            time.sleep(0.2)


def task_exists():
    done = subprocess.run(schtasks("/query", "/tn", NAME), capture_output=True, timeout=CALL_SECONDS)
    return done.returncode == 0


def starts(folder, route):
    return [row for row in read_log(folder, f"{route}.child") if row.get("event") == "start"]


def start_route(steps, route):
    if route == "task":
        steps.command(schtasks("/run", "/tn", NAME))
    else:
        steps.open_with_shell(shortcut_path())


def running_child(steps, folder, route, measured=None):
    """The start row of the route's running child, started now if none runs.
    With `measured`, the figures of the route, a start made here is noted in
    them and in the log `probe`, so it never counts as a start at sign-in."""
    def latest():
        rows = starts(folder, route)
        return rows[-1] if rows and is_running(rows[-1]) else None

    if steps.dry:
        steps.say(f"  if no child of `{route}` runs, start one:")
    elif latest() is not None:
        return latest()
    if measured is not None and not steps.dry:
        measured["probe_made_a_start"] = True
        log(folder, "probe", event="start-on-demand", route=route, session=logon_session())
    start_route(steps, route)
    return steps.wait_for(f"the child of `{route}` to log its start", START_SECONDS, latest)


def command_child(steps, folder, route, word):
    steps.write(folder / f"{route}.command", word)


# ----- the three runs


def run_install(steps):
    folder, link = state_folder(), shortcut_path()
    steps.say("Install both routes, check that each starts, then stop what was started.")
    steps.say(f"  check: this shell is not elevated, no task `{NAME}` exists and no {link}")
    if not steps.dry:
        if is_elevated():
            steps.say("This shell is elevated. Run from a shell that is not, so the result says what a user can do.")
            return 2
        if link.exists() or task_exists():
            steps.say("The probe is already installed. Run --report or --undo first.")
            return 2
    steps.make_folder(folder)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for old in ("task.child.jsonl", "startup.child.jsonl", "startup.keeper.jsonl", "probe.jsonl", "state.json",
                "results.json", "task.command", "startup.command"):
        steps.keep_aside(folder / old, stamp)
    script = folder / "probe_start.py"
    steps.copy(Path(__file__).resolve(), script)

    from xml.sax.saxutils import escape

    python = windowless_python()
    user = os.environ["USERDOMAIN"] + "\\" + os.environ["USERNAME"]
    xml = TASK_XML.format(user=escape(user), command=escape(python), folder=escape(str(folder)),
                          arguments=escape(f'"{script}" --child task "{folder}"'))
    steps.write(folder / "task.xml", xml, encoding="utf-16")
    state = {"installed_at": time.time(), "install_session": None if steps.dry else logon_session(),
             "made": {"task": False, "startup": False}, "create_output": {}}

    def save_state():
        steps.write(folder / "state.json", "<install time, this sign-in's id, the routes made>" if steps.dry
                    else json.dumps(state, indent=1))

    save_state()
    steps.say("Route task:")
    done = steps.command(schtasks("/create", "/tn", NAME, "/xml", str(folder / "task.xml")))
    if done is not None:
        state["made"]["task"] = done.returncode == 0
        state["create_output"]["task"] = (done.stdout + done.stderr).strip()
        save_state()

    steps.say("Route startup:")
    done = steps.command(
        powershell(), script=SHORTCUT_SCRIPT,
        env={"PROBE_LINK": str(link), "PROBE_TARGET": python, "PROBE_FOLDER": str(folder),
             "PROBE_ARGUMENTS": f'"{script}" --keep "{folder}"'})
    if done is not None:
        state["made"]["startup"] = done.returncode == 0 and link.exists()
        state["create_output"]["startup"] = (done.stdout + done.stderr).strip()
        save_state()

    steps.say("Check that each route starts its child, then end it:")
    for route in ROUTES:
        if not steps.dry and not state["made"][route]:
            steps.say(f"  `{route}` could not be made with no administrator rights")
            continue
        row = running_child(steps, folder, route)
        if not steps.dry:
            steps.say(f"  `{route}` " + ("started its child" if row else "did NOT start its child"))
        if steps.dry or row is not None:
            command_child(steps, folder, route, "quit")
            steps.wait_for(f"the child of `{route}` to end", QUIT_SECONDS,
                           lambda: True if not is_running(row) else None)
        # A command no child read would end the child started at the next sign-in.
        steps.remove(folder / f"{route}.command")
    steps.say("")
    if not steps.dry and not any(state["made"].values()):
        steps.say("Neither route could be made with no administrator rights, so a sign-out would measure "
                  f"nothing. The output of each is in {folder / 'state.json'}.")
        return 1
    steps.say("NOW: sign out of Windows (Start, your name, Sign out) and sign in again.")
    steps.say("Then run: python " + str(Path(__file__).resolve()) + " --report")
    return 0


def measure_route(steps, folder, route, state):
    def signed_in():
        made = [row for row in read_log(folder, "probe") if row.get("route") == route]
        return next((row for row in starts(folder, route)
                     if row["at"] > state["installed_at"] and row["session"] != state["install_session"]
                     and not any(mark["session"] == row["session"] and mark["at"] <= row["at"] for mark in made)),
                    None)

    steps.say(f"Route {route}:")
    at_sign_in = steps.wait_for(f"a start of `{route}` in this sign-in", SIGN_IN_SECONDS, signed_in)
    result = {"made_without_admin": True, "started_at_sign_in": at_sign_in is not None,
              "probe_made_a_start": False}
    current = running_child(steps, folder, route, result)

    if not steps.dry and current is not None:
        handle = find_process(current)
        if handle is not None:
            result["child_memory"] = memory_of(handle)
            _kernel32().CloseHandle(handle)
    if route == "startup":
        steps.say("  read the memory of the keeper, the one extra process")
        keepers = [row for row in read_log(folder, "startup.keeper") if row.get("event") == "keeper-start"]
        handle = None if steps.dry or not keepers else find_process(keepers[-1])
        if handle is not None:
            result["keeper_memory"] = memory_of(handle)
            _kernel32().CloseHandle(handle)

    for test in ("exit1", "kill"):
        current = running_child(steps, folder, route, result)
        if current is None and not steps.dry:
            result[test] = {"error": "the route started no child"}
            continue
        since = time.time()
        if test == "exit1":
            command_child(steps, folder, route, "exit1")
            ended = steps.wait_for("the child to log its exit", QUIT_SECONDS, lambda: next(
                (row for row in read_log(folder, f"{route}.child")
                 if row.get("event") == "exit1" and row["at"] >= since), None))
            since = ended["at"] if ended else since
        else:
            steps.say("  stop the child by its logged process id, as Task Manager does")
            if not steps.dry and not kill(current):
                result[test] = {"error": "the child could not be stopped"}
                continue
        again = steps.wait_for(f"a new start after the {test}", RESTART_SECONDS, lambda: next(
            (row for row in starts(folder, route) if row["at"] > since and row["pid"] != current["pid"]), None))
        result[test] = {"restarted": again is not None,
                        "seconds": round(again["at"] - since, 1) if again else None,
                        "on_a_start_of_the_probe": at_sign_in is None or result["probe_made_a_start"]}
        if route == "task":
            done = steps.command(schtasks("/query", "/tn", NAME, "/v", "/fo", "list"))
            if done is not None:
                result[test]["task_query"] = done.stdout.strip()
    return result


def table(results):
    def restart(found):
        if not found or "error" in found:
            return "not tested"
        words = f"yes, {found['seconds']} s" if found["restarted"] else f"no, within {RESTART_SECONDS} s"
        return words + (" (on a start the probe made)" if found["on_a_start_of_the_probe"] else "")

    lines = ["| Route | Made with no administrator rights | Started at sign-in | After exit code 1 | After a kill "
             "| Extra process |", "|---|---|---|---|---|---|"]
    for route in ROUTES:
        found = results.get(route, {})
        if not found.get("made_without_admin"):
            made = "not tried" if found.get("tried") is False else "no"
            lines.append(f"| {route} | {made} | - | - | - | - |")
            continue
        keeper = found.get("keeper_memory")
        extra = (f"keeper, {keeper['private_mb']} MB private, {keeper['working_set_mb']} MB working set"
                 if keeper else "none" if route == "task" else "keeper, not read")
        lines.append(f"| {route} | yes | {'yes' if found['started_at_sign_in'] else 'no'} | "
                     f"{restart(found.get('exit1'))} | {restart(found.get('kill'))} | {extra} |")
    return "\n".join(lines)


def run_report(steps):
    folder = state_folder()
    steps.say("Measure both routes in this sign-in, write the results, then remove the probe.")
    steps.say(f"  read: {folder / 'state.json'}")
    steps.say("  check: this shell is not elevated, this is a later sign-in than the one of --run "
              "and the install was not measured before")
    if steps.dry:
        state = {"installed_at": 0, "install_session": None, "made": {"task": True, "startup": True}}
    else:
        try:
            state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        except OSError:
            steps.say("Nothing is installed: run --run first.")
            return 2
        if is_elevated():
            steps.say("This shell is elevated. Run from a shell that is not.")
            return 2
        if logon_session() == state["install_session"]:
            steps.say("No sign-out and sign-in since --run: nothing measured, nothing removed.")
            return 2
        figures = folder / "results.json"
        # Figures with no probe left to measure are as final as a finished report.
        if state.get("reported") or figures.exists() and not (shortcut_path().exists() or task_exists()):
            steps.say(f"Nothing measured, figures kept: {figures} holds those of this install. "
                      "--undo removes anything left.")
            return 2
    results = {}
    for route in ROUTES:
        if state["made"][route]:
            results[route] = measure_route(steps, folder, route, state)
        elif route in state["create_output"]:
            results[route] = {"made_without_admin": False, "output": state["create_output"][route]}
        else:
            results[route] = {"tried": False}
        steps.write(folder / "results.json", f"<the measured figures up to `{route}`>" if steps.dry
                    else json.dumps(results, indent=1))
    steps.write(folder / "state.json", "<the state, marked as reported>" if steps.dry
                else json.dumps({**state, "reported": True}, indent=1))
    if not steps.dry:
        steps.say("")
        steps.say(table(results))
        steps.say("")
    code = run_undo(steps)
    steps.say(f"Results: {folder / 'results.json'}")
    return code


def run_undo(steps):
    folder, link = state_folder(), shortcut_path()
    steps.say("Remove the probe.")
    steps.remove(link)
    steps.command(schtasks("/delete", "/tn", NAME, "/f"))
    steps.say("  stop each process of the probe still running, by its logged process id (keeper first)")
    if not steps.dry:
        rows = [row for row in read_log(folder, "startup.keeper") if row.get("event") == "keeper-start"]
        for route in ROUTES:
            rows += starts(folder, route)
        for row in rows:
            if kill(row):
                steps.say(f"       stopped process {row['pid']}")
    for name in ("probe_start.py", "task.xml", "task.command", "startup.command"):
        steps.remove(folder / name)
    if steps.dry:
        steps.say(f"  check: `schtasks /query /tn {NAME}` finds no task and {link} is gone")
        return 0
    if task_exists() or link.exists():
        steps.say("NOT removed: the task or the shortcut is still there.")
        return 1
    steps.say(f"Removed. The logs stay in {folder}.")
    return 0


def main(argv):
    if len(argv) == 3 and argv[0] == "--child":
        return run_child(argv[1], argv[2])
    if len(argv) == 2 and argv[0] == "--keep":
        return run_keeper(argv[1])

    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    for name in ("run", "report", "undo"):
        mode.add_argument(f"--{name}", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="print every step and change nothing")
    options = parser.parse_args(argv)
    if sys.platform != "win32":
        print("This probe runs on Windows.")
        return 2
    chosen = [run for flag, run in ((options.run, run_install), (options.report, run_report),
                                    (options.undo, run_undo)) if flag]
    if not chosen and not options.dry_run:
        parser.error("give --run, --report, --undo or --dry-run")
    steps = Steps(options.dry_run)
    code = 0
    for run in chosen or (run_install, run_report):
        code = run(steps) or code
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
