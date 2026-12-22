"""Tests for the two Windows probes of the review machine, `probe_start.py` and
`probe_toast.py`, up to the parts only a sign-out or a person can answer.

Every test runs in a scratch folder of its own, under `D:\\compass\\probe-check`
where that drive is there. The Startup and Start menu folders are folders of the
scratch, `%LOCALAPPDATA%` points into it, `schtasks` is a script that keeps one
task file and starts its command, a notification call is a script that records
it and shows nothing, and the registry delete is recorded. Windows PowerShell
runs for real only to write and read shortcuts inside the scratch, and to read
the notification XML without a notifier. The scratch review of `probe_toast` is
a real service on a port from 20000 to 50000 with `COMPASS_NO_LAUNCH` set.

Adversarial themes: quoting of paths with spaces and `&`, a shortcut or task
command that does not start what it names, a clean-up that removes too much or
too little, a second run over a finished one, and a run that goes on after
nothing was installed.
"""

import ctypes
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import types
import urllib.request
import xml.etree.ElementTree as ET
from ctypes import wintypes
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the probes run on Windows")

if sys.platform != "win32":
    pytest.skip("the probes run on Windows", allow_module_level=True)

import winreg  # noqa: E402

BENCH = Path(__file__).resolve().parents[1]
CLI = BENCH.parents[1] / "plugin" / "cli"
for folder in (BENCH, CLI):
    if str(folder) not in sys.path:
        sys.path.append(str(folder))

_no_bytecode = sys.dont_write_bytecode
import probe_start  # noqa: E402
import probe_toast  # noqa: E402
import tmplib  # noqa: E402

sys.dont_write_bytecode = _no_bytecode

CHECK_ROOT = Path(r"D:\compass\probe-check")
POWERSHELL = probe_start.system_program("WindowsPowerShell", "v1.0", "powershell.exe")
TASK_NS = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
NAME = "compass-probe-start"

READ_SHORTCUT = """$ErrorActionPreference = 'Stop'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:CHECK_LINK)
@{ target = $link.TargetPath; arguments = $link.Arguments; folder = $link.WorkingDirectory } | ConvertTo-Json"""

# A stand-in for `schtasks`: one task, held as its XML file.
FAKE_SCHTASKS = r'''
import json, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path

home, args = Path(sys.argv[1]), sys.argv[2:]
with open(home / "calls.jsonl", "a", encoding="utf-8") as handle:
    handle.write(json.dumps(args) + "\n")
task, verb = home / "task.xml", args[0]
if verb == "/create":
    if (home / "refuse").exists():
        print("ERROR: Access is denied.")
        sys.exit(1)
    task.write_bytes(Path(args[args.index("/xml") + 1]).read_bytes())
    sys.exit(0)
if not task.exists():
    print("ERROR: The system cannot find the file specified.")
    sys.exit(1)
if verb == "/delete":
    task.unlink()
elif verb == "/run" and not (home / "starts-nothing").exists():
    ns = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
    run = ET.fromstring(task.read_bytes()).find(f"{ns}Actions/{ns}Exec")
    command = '"%s" %s' % (run.find(ns + "Command").text, run.find(ns + "Arguments").text)
    subprocess.Popen(command, cwd=run.find(ns + "WorkingDirectory").text, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
'''

# A stand-in for `powershell.exe`: a notification call is recorded and never
# made; a shortcut call runs for real only for a link inside the scratch.
FAKE_POWERSHELL = r'''
import json, os, subprocess, sys
from pathlib import Path

home, real, args = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
app, link = os.environ.get("PROBE_APP"), os.environ.get("PROBE_LINK")
if app is None:
    if link is None or home.parent not in Path(link).parents:
        print("refused: a shortcut outside the scratch")
        sys.exit(99)
    if (home / "refuse-shortcut").exists():
        print("refused")
        sys.exit(1)
    sys.exit(subprocess.run([real, *args]).returncode)
with open(home / "notifications.jsonl", "a", encoding="utf-8") as handle:
    handle.write(json.dumps({"app": app, "tag": os.environ.get("PROBE_TAG"), "xml": os.environ.get("PROBE_XML"),
                             "script": args[-1]}) + "\n")
print("shown, setting Enabled")
'''


# ----- the scratch machine


def jsonl(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]


def split_command_line(line):
    shell32, kernel32 = ctypes.WinDLL("shell32"), ctypes.WinDLL("kernel32")
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    count = ctypes.c_int()
    found = shell32.CommandLineToArgvW("x " + line, ctypes.byref(count))
    words = [found[i] for i in range(1, count.value)]
    kernel32.LocalFree(found)
    return words


def read_shortcut(link):
    done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", READ_SHORTCUT],
                          capture_output=True, text=True, env={**os.environ, "CHECK_LINK": str(link)}, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def wait_until(check, seconds=20):
    deadline = time.monotonic() + seconds
    while True:
        found = check()
        if found or time.monotonic() >= deadline:
            return found
        time.sleep(0.1)


class Machine:
    """The scratch folders and stand-ins of one test."""

    def __init__(self, base, monkeypatch):
        self.base = base
        self.local = base / "App Data & co"
        self.startup = base / "Startup"
        self.programs = base / "Programs"
        self.home = base / "stand-ins"
        for folder in (self.local, self.startup, self.programs, self.home):
            folder.mkdir()
        self.state = self.local / NAME
        self.link = self.startup / f"{NAME}.lnk"
        self.registry = []
        self.started = []
        self.shortcut_starts_nothing = False
        schtasks, powershell = self.home / "schtasks.py", self.home / "powershell.py"
        schtasks.write_text(FAKE_SCHTASKS, encoding="utf-8")
        powershell.write_text(FAKE_POWERSHELL, encoding="utf-8")
        monkeypatch.setenv("LOCALAPPDATA", str(self.local))
        monkeypatch.setenv("USERDOMAIN", "SCRATCH")
        monkeypatch.setenv("USERNAME", "garden & planner")
        for name in ("PROBE_APP", "PROBE_LINK", "PROBE_XML", "PROBE_TAG"):
            monkeypatch.delenv(name, raising=False)
        folders = {probe_start.STARTUP_FOLDER: self.startup, probe_start.PROGRAMS_FOLDER: self.programs}
        monkeypatch.setattr(probe_start, "known_folder", folders.__getitem__)
        monkeypatch.setattr(probe_start, "system_program", lambda *parts: str(base / "no-such-program.exe"))
        monkeypatch.setattr(probe_start, "schtasks",
                            lambda *args: [sys.executable, str(schtasks), str(self.home), *args])
        monkeypatch.setattr(probe_start, "powershell",
                            lambda: [sys.executable, str(powershell), str(self.home), POWERSHELL,
                                     "-NoProfile", "-NonInteractive", "-Command"])
        monkeypatch.setattr(probe_start, "is_elevated", lambda: False)
        monkeypatch.setattr(os, "startfile", self.open_shortcut)
        monkeypatch.setattr(winreg, "DeleteKey", lambda hive, key: self.registry.append((hive, key)))

    def open_shortcut(self, link):
        """Start what the shortcut names, as Explorer does at sign-in."""
        if self.shortcut_starts_nothing:
            return
        found = read_shortcut(link)
        self.started.append(subprocess.Popen(
            f'"{found["target"]}" {found["arguments"]}', cwd=found["folder"], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    def scheduler_calls(self):
        return jsonl(self.home / "calls.jsonl")

    def notifications(self):
        return jsonl(self.home / "notifications.jsonl")

    def rows(self, name):
        return probe_start.read_log(self.state, name)

    def logged_processes(self):
        return [row for name in ("task.child", "startup.child", "startup.keeper") for row in self.rows(name)
                if row["event"] in ("start", "keeper-start")]

    def running(self):
        return [row["pid"] for row in self.logged_processes() if probe_start.is_running(row)]

    def read_state(self):
        return json.loads((self.state / "state.json").read_text(encoding="utf-8"))

    def write_state(self, value):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "state.json").write_text(json.dumps(value), encoding="utf-8")

    def close(self):
        for row in self.logged_processes():
            probe_start.kill(row)
        for process in self.started:
            if process.poll() is None:
                process.kill()
            process.wait(10)


@pytest.fixture
def scratch():
    root = CHECK_ROOT if CHECK_ROOT.parent.is_dir() else Path(tempfile.gettempdir())
    root.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="p-", dir=root)).resolve()
    yield base
    assert tmplib.remove_tree(base), f"a process still holds {base}"


@pytest.fixture
def machine(scratch, monkeypatch):
    made = Machine(scratch, monkeypatch)
    yield made
    made.close()


def install(machine):
    return probe_start.run_install(probe_start.Steps(False))


def report(machine, monkeypatch, restart_seconds=8):
    monkeypatch.setattr(probe_start, "SIGN_IN_SECONDS", 10)
    monkeypatch.setattr(probe_start, "RESTART_SECONDS", restart_seconds)
    return probe_start.run_report(probe_start.Steps(False))


# ----- both probes


def dry_run(module):
    return module.main(["--dry-run"])


@pytest.mark.parametrize("module", [probe_start, probe_toast], ids=["start", "toast"])
def test_a_dry_run_of_a_probe_writes_nothing_and_starts_nothing(machine, module, capsys, monkeypatch):
    """Adversarial where: one step skips the dry check and writes, calls the
    scheduler or PowerShell, or deletes from the registry."""
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    before = sorted(machine.base.rglob("*"))
    code = dry_run(module)
    assert code == 0
    assert sorted(machine.base.rglob("*")) == before, "a call of a stand-in or a write leaves a file"
    assert not machine.registry and not machine.started
    assert "Remove the probe." in capsys.readouterr().out


# ----- probe_start: the install


def test_run_writes_a_task_file_and_a_shortcut_that_start_the_copied_probe(machine, capsys):
    """Adversarial where: a path with a space or `&` is split or left
    unescaped, a field that keeps the task unelevated or on battery is wrong,
    or what was started is left running."""
    assert install(machine) == 0
    out = capsys.readouterr().out
    assert "`task` started its child" in out and "`startup` started its child" in out
    script = machine.state / "probe_start.py"
    assert script.read_bytes() == (BENCH / "probe_start.py").read_bytes()

    raw = (machine.state / "task.xml").read_bytes()
    assert raw[:2] in (b"\xff\xfe", b"\xfe\xff"), "schtasks reads the file as the UTF-16 it declares"
    task = ET.fromstring(raw)

    def text(path):
        return task.findtext("/".join(TASK_NS + part for part in path.split("/")))

    assert text("Triggers/LogonTrigger/UserId") == text("Principals/Principal/UserId") == "SCRATCH\\garden & planner"
    assert text("Triggers/LogonTrigger/Enabled") == "true"
    assert text("Principals/Principal/LogonType") == "InteractiveToken"
    assert text("Principals/Principal/RunLevel") == "LeastPrivilege"
    assert text("Settings/RestartOnFailure/Interval") == "PT1M"
    assert text("Settings/RestartOnFailure/Count") == "3"
    assert text("Settings/ExecutionTimeLimit") == "PT0S"
    assert text("Settings/DisallowStartIfOnBatteries") == text("Settings/StopIfGoingOnBatteries") == "false"
    command = Path(text("Actions/Exec/Command"))
    assert command.name.lower() == "pythonw.exe" and command.is_file()
    assert text("Actions/Exec/WorkingDirectory") == str(machine.state)
    assert split_command_line(text("Actions/Exec/Arguments")) == [str(script), "--child", "task", str(machine.state)]

    assert [path.name for path in machine.startup.iterdir()] == [f"{NAME}.lnk"]
    found = read_shortcut(machine.link)
    assert os.path.normcase(found["target"]) == os.path.normcase(str(command))
    assert found["folder"] == str(machine.state)
    assert split_command_line(found["arguments"]) == [str(script), "--keep", str(machine.state)]

    assert machine.read_state()["made"] == {"task": True, "startup": True}
    assert wait_until(lambda: not machine.running()), "a child or the keeper is still running"
    assert [row["code"] for row in machine.rows("startup.keeper") if row["event"] == "child-ended"] == [0]


def test_a_second_run_over_an_installed_probe_changes_nothing(machine):
    """Adversarial where: a second `--run` replaces the state the sign-out
    depends on."""
    machine.link.write_bytes(b"an earlier run")
    assert install(machine) == 2
    assert machine.link.read_bytes() == b"an earlier run" and not machine.state.exists()


def test_run_does_not_ask_for_a_sign_out_when_nothing_was_installed(machine, capsys):
    """Adversarial where: both routes are refused, and the run still ends with
    code 0 and the request to sign out, which then measures nothing."""
    (machine.home / "refuse").write_text("", encoding="utf-8")
    (machine.home / "refuse-shortcut").write_text("", encoding="utf-8")
    code = install(machine)
    out = capsys.readouterr().out
    assert machine.read_state()["made"] == {"task": False, "startup": False}
    assert code != 0
    assert "Neither route could be made" in out and "NOW: sign out" not in out


@pytest.mark.parametrize("refusal", ["refuse", "refuse-shortcut"])
def test_run_asks_for_a_sign_out_when_one_route_was_made(machine, capsys, refusal):
    """Adversarial where: one refused route ends the run as if both were."""
    (machine.home / refusal).write_text("", encoding="utf-8")
    assert install(machine) == 0
    assert "NOW: sign out" in capsys.readouterr().out


def test_run_leaves_no_command_for_a_child_that_does_not_read_it(machine, monkeypatch):
    """Adversarial where: a child that started does not end in time, and the
    `quit` it never read stays for the next one."""
    monkeypatch.setattr(probe_start, "QUIT_SECONDS", 0.5)
    deaf = subprocess.Popen(SLEEPER)
    try:
        row = {"pid": deaf.pid, "at": creation_time(deaf.pid)}
        monkeypatch.setattr(probe_start, "running_child", lambda *args: row)
        assert install(machine) == 0
    finally:
        deaf.kill()
        deaf.wait(10)
    assert not list(machine.state.glob("*.command"))


def test_a_route_that_starts_late_is_still_running_after_the_start_at_sign_in(machine, monkeypatch):
    """Adversarial where: a child does not log its start in time during
    `--run`; the command that was to end it stays, and the child started at the
    next sign-in obeys it at once."""
    monkeypatch.setattr(probe_start, "START_SECONDS", 1)
    machine.shortcut_starts_nothing = True
    (machine.home / "starts-nothing").write_text("", encoding="utf-8")
    assert install(machine) == 0
    assert not list(machine.state.glob("*.command"))
    (machine.home / "starts-nothing").unlink()
    machine.shortcut_starts_nothing = False
    machine.open_shortcut(machine.link)
    assert wait_until(lambda: machine.rows("startup.child"))
    time.sleep(2)
    assert [row["event"] for row in machine.rows("startup.child")] == ["start"]
    assert len(machine.running()) == 2, "the keeper and its child"


# ----- probe_start: the keeper, the processes and their figures


@pytest.mark.parametrize("codes, gap, spawns, result", [
    ([0], 0, 1, 0),
    ([1, 1, 0], 0, 3, 0),
    ([1] * 20, 0, 5, 1),
    ([1] * 20, 14, 5, 1),
    ([1] * 8 + [0], 15, 9, 0),
], ids=["a clean end", "two crashes", "gives up after four restarts", "five crashes in 56 s",
        "the fifth crash 60 s after the first"])
def test_the_keeper_restarts_a_crashed_child_until_five_crashes_fall_in_one_minute(
        scratch, monkeypatch, codes, gap, spawns, result):
    """Adversarial where: a clean end is restarted, the limit is one off, or a
    crash as old as the window still counts."""
    made, ends = [], iter(codes)

    class Child:
        def __init__(self, argv):
            made.append(argv)

        def wait(self):
            return next(ends)

    crashes = iter(range(100))
    monkeypatch.setattr(probe_start, "subprocess", types.SimpleNamespace(Popen=Child))
    monkeypatch.setattr(probe_start, "time", types.SimpleNamespace(
        time=time.time, monotonic=lambda: next(crashes) * gap, sleep=lambda seconds: None))
    assert probe_start.run_keeper(scratch) == result
    assert len(made) == spawns
    assert made[0][2:] == ["--child", "startup", str(scratch)]


def creation_time(pid):
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, pid)
    times = [wintypes.FILETIME() for _ in range(4)]
    assert kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times])
    kernel32.CloseHandle(handle)
    return ((times[0].dwHighDateTime << 32) + times[0].dwLowDateTime) / 1e7 - 11644473600


SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


def test_a_process_is_stopped_only_when_its_creation_time_fits_the_log_row():
    """Adversarial where: an old row whose process id another program now has
    stops that program."""
    child = subprocess.Popen(SLEEPER)
    try:
        born = creation_time(child.pid)
        for late, found in ((-2, False), (-0.5, True), (59.5, True), (60.5, False), (3600, False)):
            row = {"pid": child.pid, "at": born + late}
            assert probe_start.is_running(row) is found, f"a row written {late} s after the start"
        assert probe_start.kill({"pid": child.pid, "at": born - 3600}) is False
        assert child.poll() is None
        assert probe_start.kill({"pid": child.pid, "at": born}) is True
        assert child.wait(10) == 1, "Task Manager ends a process with exit code 1"
        assert probe_start.kill({"pid": child.pid, "at": born}) is False
    finally:
        child.kill()
        child.wait(10)


def test_the_memory_figures_follow_the_child_and_its_peaks_outlive_it():
    """Adversarial where: the counter structure is laid out wrong, so a field
    reads its neighbour, or the peaks of an ended call read as nothing."""
    code = "import sys; block = b'x' * (200 << 20); del block; print('free', flush=True); sys.stdin.read()"
    child = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert child.stdout.readline().strip() == b"free"
        live = probe_start.memory_of(int(child._handle))
        assert live["peak_private_mb"] >= 200 and live["peak_working_set_mb"] >= 200
        assert 1 < live["private_mb"] < 100 and 1 < live["working_set_mb"] < 100
    finally:
        child.communicate(timeout=20)
    ended = probe_start.memory_of(int(child._handle))
    assert ended["peak_private_mb"] >= 200 and ended["peak_working_set_mb"] >= 200


# ----- probe_start: the report and the undo


def test_report_measures_both_routes_after_a_sign_in_and_removes_the_probe(machine, monkeypatch, capsys):
    """Adversarial where: the start at sign-in is not told apart from the ones
    of `--run`, a restart is missed or invented (the stand-in scheduler has
    none), or a process outlives the report."""
    assert install(machine) == 0
    machine.write_state({**machine.read_state(), "install_session": "0:0"})
    machine.open_shortcut(machine.link)
    subprocess.run(probe_start.schtasks("/run", "/tn", NAME), check=True, timeout=60)
    assert report(machine, monkeypatch) == 0

    results = json.loads((machine.state / "results.json").read_text(encoding="utf-8"))
    # The stand-in scheduler restarts nothing, so the report starts the task's child itself for the second test.
    for route, started_by_the_report in (("task", True), ("startup", False)):
        found = results[route]
        assert (found["made_without_admin"], found["started_at_sign_in"], found["probe_made_a_start"]) == (
            True, True, started_by_the_report), (route, found)
        assert found["child_memory"]["private_mb"] > 1
    assert results["startup"]["keeper_memory"]["private_mb"] > 1
    for test in ("exit1", "kill"):
        assert results["startup"][test]["restarted"] is True, results["startup"]
        assert 0.5 < results["startup"][test]["seconds"] < 8
        assert results["startup"][test]["on_a_start_of_the_probe"] is False
        assert results["task"][test]["restarted"] is False, results["task"]
    assert "| startup | yes | yes | yes," in capsys.readouterr().out
    assert not machine.link.exists()
    assert ["/delete", "/tn", NAME, "/f"] in machine.scheduler_calls()
    assert wait_until(lambda: not machine.running())

    figures = (machine.state / "results.json").read_bytes()
    assert probe_start.run_report(probe_start.Steps(False)) == 2
    assert (machine.state / "results.json").read_bytes() == figures


def test_report_with_nothing_installed_reads_and_removes_nothing(machine, capsys):
    """Adversarial where: an empty state is measured, or cleaned, anyway."""
    assert probe_start.run_report(probe_start.Steps(False)) == 2
    assert "Nothing is installed" in capsys.readouterr().out
    assert machine.scheduler_calls() == [] and not machine.state.exists()


def test_report_before_a_sign_out_measures_nothing_and_leaves_the_probe(machine, capsys):
    """Adversarial where: the report runs in the sign-in of `--run` and removes
    the probe before the sign-out."""
    machine.link.write_bytes(b"installed")
    machine.write_state({"installed_at": time.time(), "install_session": probe_start.logon_session(),
                         "made": {"task": True, "startup": True}, "create_output": {}})
    assert probe_start.run_report(probe_start.Steps(False)) == 2
    assert machine.link.exists() and not (machine.state / "results.json").exists()
    assert machine.scheduler_calls() == []


def test_report_of_a_partial_state_says_what_was_not_made_or_not_tested(machine, monkeypatch, capsys):
    """Adversarial where: a route that was not made, or one with no log at all,
    raises or is reported as restarting."""
    machine.write_state({"installed_at": time.time(), "install_session": "0:0",
                         "made": {"task": True, "startup": False}, "create_output": {"startup": "refused"}})
    monkeypatch.setattr(probe_start, "START_SECONDS", 1)
    monkeypatch.setattr(probe_start, "SIGN_IN_SECONDS", 1)
    assert probe_start.run_report(probe_start.Steps(False)) == 0
    results = json.loads((machine.state / "results.json").read_text(encoding="utf-8"))
    assert results["startup"] == {"made_without_admin": False, "output": "refused"}
    assert results["task"]["started_at_sign_in"] is False
    assert "error" in results["task"]["exit1"] and "error" in results["task"]["kill"]
    out = capsys.readouterr().out
    assert "| task | yes | no | not tested | not tested | none |" in out
    assert "| startup | no | - | - | - | - |" in out


def test_a_second_report_keeps_the_figures_of_the_first(machine, monkeypatch, capsys):
    """Adversarial where: `state.json` outlives the clean-up, so a report run
    again measures a probe that is gone and replaces the figures the sign-out
    paid for."""
    machine.write_state({"installed_at": time.time(), "install_session": "0:0",
                         "made": {"task": True, "startup": True}, "create_output": {}})
    results = machine.state / "results.json"
    results.write_text(json.dumps({"measured": "by the first report"}), encoding="utf-8")
    monkeypatch.setattr(probe_start, "START_SECONDS", 1)
    monkeypatch.setattr(probe_start, "SIGN_IN_SECONDS", 1)
    machine.shortcut_starts_nothing = True
    assert probe_start.run_report(probe_start.Steps(False)) == 2
    assert json.loads(results.read_text(encoding="utf-8")) == {"measured": "by the first report"}
    assert "figures kept" in capsys.readouterr().out


def test_a_report_that_could_not_remove_the_probe_is_not_measured_again(machine, monkeypatch, capsys):
    """Adversarial where: the probe is still installed after the report, so a
    second report measures what the clean-up half removed."""
    machine.link.write_bytes(b"installed")
    machine.write_state({"installed_at": time.time(), "install_session": "0:0",
                         "made": {"task": False, "startup": False}, "create_output": {}})
    monkeypatch.setattr(probe_start, "run_undo", lambda steps: 1)
    assert probe_start.run_report(probe_start.Steps(False)) == 1
    results = machine.state / "results.json"
    results.write_text(json.dumps({"measured": "by the first report"}), encoding="utf-8")
    capsys.readouterr()
    assert probe_start.run_report(probe_start.Steps(False)) == 2
    assert json.loads(results.read_text(encoding="utf-8")) == {"measured": "by the first report"}
    assert "figures kept" in capsys.readouterr().out


def test_report_after_an_interrupted_run_says_a_route_was_not_tried(machine, monkeypatch, capsys):
    """Adversarial where: `--run` is stopped between the two routes, and the
    one it never reached is reported as refused for lack of rights."""
    def interrupted():
        raise KeyboardInterrupt

    monkeypatch.setattr(probe_start, "powershell", interrupted)
    with pytest.raises(KeyboardInterrupt):
        install(machine)
    machine.write_state({**machine.read_state(), "install_session": "0:0"})
    for name in ("START_SECONDS", "SIGN_IN_SECONDS", "RESTART_SECONDS"):
        monkeypatch.setattr(probe_start, name, 1)
    capsys.readouterr()
    assert probe_start.run_report(probe_start.Steps(False)) == 0
    results = json.loads((machine.state / "results.json").read_text(encoding="utf-8"))
    assert results["startup"] == {"tried": False}
    assert results["task"]["made_without_admin"] is True
    assert "| startup | not tried | - | - | - | - |" in capsys.readouterr().out


def test_undo_removes_the_probe_and_its_processes_and_nothing_else(machine):
    """Adversarial where: the clean-up takes a neighbour's shortcut, the logs or
    the results, leaves the keeper to restart its child, or stops a program
    that now has a logged process id."""
    assert install(machine) == 0
    machine.open_shortcut(machine.link)
    assert wait_until(lambda: len(machine.running()) == 2), "the keeper and its child"
    other_link = machine.startup / "Another Program.lnk"
    other_link.write_bytes(b"another program")
    (machine.state / "mine.txt").write_text("kept", encoding="utf-8")
    (machine.state / "results.json").write_text("{}", encoding="utf-8")
    bystander = subprocess.Popen(SLEEPER)
    try:
        probe_start.log(machine.state, "task.child", event="start", pid=bystander.pid,
                        at=creation_time(bystander.pid) - 3600)
        before = len(machine.scheduler_calls())
        assert probe_start.run_undo(probe_start.Steps(False)) == 0
        assert bystander.poll() is None
    finally:
        bystander.kill()
        bystander.wait(10)
    assert [path.name for path in machine.startup.iterdir()] == ["Another Program.lnk"]
    assert [call for call in machine.scheduler_calls()[before:] if call[0] != "/query"] == [
        ["/delete", "/tn", NAME, "/f"]]
    left = {path.name for path in machine.state.iterdir()}
    assert {"state.json", "results.json", "mine.txt", "task.child.jsonl", "startup.child.jsonl",
            "startup.keeper.jsonl"} <= left
    assert not left & {"probe_start.py", "task.xml", "task.command", "startup.command"}
    assert wait_until(lambda: not machine.running()), "a process of the probe is still running"
    assert probe_start.run_undo(probe_start.Steps(False)) == 0


# ----- probe_toast: the notification and its identity


ADDRESSES = ["http://127.0.0.1:41234/r/ID/TOKEN#first-question",
             "http://127.0.0.1:41234/r/a b?x=1&y=\"<2>'#first-question"]

# The part of the notification script that reads the XML, with no notifier.
BUILD_ONLY = probe_toast.SHOW_SCRIPT.split("  $notifier =")[0] + """  Write-Output $toast.Content.DocumentElement.GetAttribute('launch')
  Write-Output $toast.Content.DocumentElement.GetAttribute('activationType')
} catch {
  Write-Output ('failed: ' + $_.Exception.Message)
  exit 1
}"""


@pytest.mark.parametrize("address", ADDRESSES, ids=["plain", "markup characters"])
def test_windows_reads_the_launch_address_from_the_notification_xml(address):
    """Adversarial where: the XML is not escaped, or Windows' own XML reader
    refuses it, which the run would show only as a failed call."""
    assert "Notifier" not in BUILD_ONLY and ".Show(" not in BUILD_ONLY
    xml = probe_toast.toast_xml(2, address)
    root = ET.fromstring(xml)
    assert (root.get("launch"), root.get("activationType")) == (address, "protocol")
    assert [node.text for node in root.iter("text")][0] == "Compass probe 2 of 3"
    done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", BUILD_ONLY],
                          capture_output=True, text=True, timeout=60,
                          env={**os.environ, "PROBE_XML": xml, "PROBE_TAG": "probe2"})
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.split("\n")[:2] == [address, "protocol"]


@pytest.mark.parametrize("script", [probe_toast.SHOW_SCRIPT, probe_toast.CLEAR_SCRIPT, probe_start.SHORTCUT_SCRIPT],
                         ids=["show", "clear", "shortcut"])
def test_windows_powershell_parses_each_script_of_the_probes(script):
    """Adversarial where: a brace or quote lost in the Python string, found only
    when the call is made."""
    parse = ("$t = $null; $e = $null; [System.Management.Automation.Language.Parser]::ParseInput("
             "$env:CHECK_SCRIPT, [ref]$t, [ref]$e) | Out-Null; $e | ForEach-Object { $_.Message }; exit $e.Count")
    done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", parse], capture_output=True,
                          text=True, timeout=60, env={**os.environ, "CHECK_SCRIPT": script})
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_start_menu_shortcut_reads_back_with_its_identity(machine):
    """Adversarial where: the identity is set and not saved, or saved on a
    shortcut Windows Script Host cannot read."""
    link = probe_toast.shortcut_path()
    assert link == machine.programs / "Compass.lnk"
    probe_toast.create_shortcut(link, probe_start.windowless_python(), "-c pass", probe_toast.COMPASS_ID)
    assert probe_toast.read_app_id(link) == probe_toast.COMPASS_ID
    found = read_shortcut(link)
    assert os.path.normcase(found["target"]) == os.path.normcase(probe_start.windowless_python())
    assert found["arguments"] == "-c pass"


@pytest.mark.parametrize("identity, removed", [
    (probe_toast.COMPASS_ID, True),
    ("Another.Program", False),
    (probe_toast.COMPASS_ID + ".Other", False),
    (None, False),
], ids=["the probe's", "another identity", "an identity that starts alike", "no identity"])
def test_undo_removes_only_what_the_toast_probe_made(machine, identity, removed):
    """Adversarial where: a shortcut of the same name that the probe did not
    make is deleted, or the results and a neighbouring run's folder go with the
    scratch."""
    link = probe_toast.shortcut_path()
    if identity is None:
        subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", probe_start.SHORTCUT_SCRIPT],
                       check=True, timeout=60, env={**os.environ, "PROBE_LINK": str(link),
                                                    "PROBE_TARGET": sys.executable, "PROBE_ARGUMENTS": "",
                                                    "PROBE_FOLDER": str(machine.base)})
    else:
        probe_toast.create_shortcut(link, sys.executable, "", identity)
    folder = probe_toast.state_folder()
    runs = machine.base / "runs"
    (runs / "probe-toast-1" / "compass-e2e-x").mkdir(parents=True)
    (runs / "other-run").mkdir()
    probe_toast.save_json(folder / "state.json", {"scratch": str(runs / "probe-toast-1")})
    probe_toast.save_json(folder / "results.json", {"1": {}})

    assert probe_toast.run_undo(probe_start.Steps(False)) == 0

    assert link.exists() is not removed
    assert [path.name for path in runs.iterdir()] == ["other-run"]
    assert (folder / "results.json").exists()
    assert machine.registry == [(winreg.HKEY_CURRENT_USER, probe_toast.SETTINGS_KEY)]
    assert [call["app"] for call in machine.notifications()] == [probe_toast.POWERSHELL_ID, probe_toast.COMPASS_ID]
    assert all(call["script"] == probe_toast.CLEAR_SCRIPT for call in machine.notifications())


def test_the_toast_run_leaves_a_compass_shortcut_that_was_there(machine, monkeypatch):
    """Adversarial where: the run overwrites a `Compass` shortcut of the person,
    or cleans up after refusing."""
    link = probe_toast.shortcut_path()
    link.write_bytes(b"the person's own")
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: True))
    assert probe_toast.run_probe(probe_start.Steps(False)) == 2
    assert link.read_bytes() == b"the person's own"
    assert machine.notifications() == [] and machine.registry == []


# ----- probe_toast: the run, with a real scratch review and no notification


@pytest.fixture
def toast_run(machine, monkeypatch):
    """What `run_probe` needs to run whole with nothing shown; yields the folder
    of its scratch runs."""
    sys.path.insert(0, str(CLI / "tests"))
    import review_browser

    runs = machine.base / "runs"
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, tempfile.gettempdir())
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setenv("COMPASS_REVIEW_PORT", str(review_browser.free_port()))
    monkeypatch.setenv("COMPASS_NO_LAUNCH", str(machine.base / "launches.txt"))
    monkeypatch.setattr(probe_toast, "tmplib", types.SimpleNamespace(
        project_temp=lambda root: runs, remove_tree=tmplib.remove_tree))
    monkeypatch.setattr(probe_toast, "REGISTER_SECONDS", 0)
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: True))
    yield runs
    state = probe_toast.read_json(probe_toast.state_folder() / "state.json")
    if state.get("base") and Path(state["base"]).exists():
        probe_toast.run_undo(probe_start.Steps(False))


def launch_address(machine):
    return ET.fromstring(machine.notifications()[0]["xml"]).get("launch")


def service_port(address):
    return int(address.split("//")[1].split("/")[0].split(":")[1])


def answers_on(port):
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def test_the_toast_run_serves_the_address_it_announces_and_removes_everything(machine, toast_run, monkeypatch):
    """Adversarial where: the address of the notification answers nothing, a
    notification goes out under the wrong identity, an answer lands on the
    wrong key, or the service or the scratch project stays."""
    served = []

    def reply(prompt=""):
        if not served:
            address = launch_address(machine)
            with urllib.request.urlopen(address.split("#")[0], timeout=20) as page:
                served.append((address, page.status, page.read()))
        return {"  your number: ": "1", "  > ": "Compass"}.get(prompt, "")

    monkeypatch.setattr("builtins.input", reply)
    assert probe_toast.run_probe(probe_start.Steps(False)) == 0

    address, status, body = served[0]
    assert address.endswith("#first-question") and status == 200 and b"<" in body
    port = service_port(address)
    assert 20000 <= port <= 50000
    shown = [call for call in machine.notifications() if call["xml"]]
    assert [(call["app"], call["tag"]) for call in shown] == [
        (probe_toast.POWERSHELL_ID, "probe1"), (probe_toast.COMPASS_ID, "probe2"),
        (probe_toast.COMPASS_ID, "probe3")]
    assert {ET.fromstring(call["xml"]).get("launch") for call in shown} == {address}

    results = json.loads((probe_toast.state_folder() / "results.json").read_text(encoding="utf-8"))
    assert sorted(results) == ["1", "2", "3"]
    for number, result in results.items():
        assert result["shown"] is True and result["peak_working_set_mb"] > 1
        assert (result["popped_up"], result["name_shown"], result["at_first_question"]) == ("yes", "Compass", "yes")
        assert result["click"] == "the browser comes forward on the review"
        assert ("in_notification_centre" in result) is (number == "3")

    assert wait_until(lambda: not answers_on(port)), "the scratch service still answers"
    assert list(toast_run.iterdir()) == []
    assert list(machine.programs.iterdir()) == []
    assert machine.registry == [(winreg.HKEY_CURRENT_USER, probe_toast.SETTINGS_KEY)]
    assert not (machine.base / "launches.txt").exists() or "127.0.0.1" in (
        machine.base / "launches.txt").read_text(encoding="utf-8")


def test_ctrl_c_during_the_second_notification_still_removes_everything(machine, toast_run, monkeypatch):
    """Adversarial where: an interrupted run keeps the shortcut or the service,
    or loses the answers already given."""
    seen = []

    def reply(prompt=""):
        if probe_toast.shortcut_path().exists():
            seen.append(launch_address(machine))
            raise KeyboardInterrupt
        return {"  your number: ": "1", "  > ": "Windows PowerShell"}.get(prompt, "")

    monkeypatch.setattr("builtins.input", reply)
    with pytest.raises(KeyboardInterrupt):
        probe_toast.run_probe(probe_start.Steps(False))

    results = json.loads((probe_toast.state_folder() / "results.json").read_text(encoding="utf-8"))
    assert results["1"]["name_shown"] == "Windows PowerShell"
    assert wait_until(lambda: not answers_on(service_port(seen[0]))), "the scratch service still answers"
    assert list(toast_run.iterdir()) == []
    assert list(machine.programs.iterdir()) == []


@pytest.mark.parametrize("result, answers, asked", [
    ({"shown": False}, [], []),
    ({"shown": True}, ["2", "2"], ["popped_up", "in_notification_centre"]),
    ({"shown": True}, ["2", "1", "PowerShell", "3"],
     ["popped_up", "in_notification_centre", "name_shown", "click"]),
    ({"shown": True}, ["1", "Compass", "2", "2"], ["popped_up", "name_shown", "click", "at_first_question"]),
], ids=["the call failed", "never seen", "only in the centre, nothing opens", "opens behind, not scrolled"])
def test_the_questions_stop_where_there_is_nothing_left_to_see(monkeypatch, result, answers, asked):
    """Adversarial where: the person is asked about a notification that never
    came, or is not asked about one that waits in the notification centre."""
    replies = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(replies))
    before = dict(result)
    probe_toast.ask_about(probe_start.Steps(False), result)
    assert [key for key in result if key not in before] == asked
    assert next(replies, None) is None, "an answer was never asked for"
