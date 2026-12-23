"""The launch guard holds while another thread has emptied the environment, and
every place in `plugin/cli` that can open a window asks it first.

`mock.patch.dict(os.environ)` empties the environment before it fills it again,
so a thread that reads it in between sees no `COMPASS_NO_LAUNCH`. Each test
that attempts a launch stands a raising opener under it, so a guard that lets
one through fails the test without opening anything.
"""

import ast
import contextlib
import os
import subprocess
import tempfile
import threading
import webbrowser
from pathlib import Path

import pytest

import launchguard
import reviewserve
import shotlib
from review_surfaces import obsidian, vscode, web

CLI = Path(__file__).resolve().parents[1]
REAL_BROWSER_OPEN = webbrowser.open
PROGRAM_OUTSIDE_TEMP = str(Path(os.path.abspath(os.sep)) / "compass-fake-bin" / "code.exe")
WAIT_SECONDS = 10


@contextlib.contextmanager
def emptied_environment():
    """`os.environ` emptied by another thread for the length of the block."""
    emptied, finished = threading.Event(), threading.Event()
    saved = dict(os.environ)

    def empty_then_restore():
        os.environ.clear()
        emptied.set()
        finished.wait(WAIT_SECONDS)
        os.environ.update(saved)

    thread = threading.Thread(target=empty_then_restore)
    thread.start()
    try:
        assert emptied.wait(WAIT_SECONDS)
        yield
    finally:
        finished.set()
        thread.join(WAIT_SECONDS)


@pytest.fixture
def started(monkeypatch):
    """Every real opener replaced by one that records the call and raises.
    `webbrowser.open` stays the real function, over a `webbrowser.get` that
    raises."""
    calls = []

    def refuse(*args, **kwargs):
        calls.append(args)
        raise AssertionError(f"a launch was run: {args}")

    monkeypatch.setattr(os, "startfile", refuse, raising=False)
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(webbrowser, "open", REAL_BROWSER_OPEN)
    monkeypatch.setattr(webbrowser, "_tryorder", ["compass-test"])
    monkeypatch.setattr(webbrowser, "get", refuse)
    return calls


@pytest.fixture
def session_record():
    """The launch record of the test session, emptied after the test so the
    launches the test provokes on purpose do not fail it."""
    record = Path(os.environ["COMPASS_NO_LAUNCH"])
    yield record
    record.write_text("", encoding="utf-8")


def deliver_to_editor(tmp_path):
    vscode.deliver({"command": PROGRAM_OUTSIDE_TEMP, "root": tmp_path / "editor-root"}, None)


def launch_blocked_editor(kind, target):
    with pytest.raises(reviewserve.LaunchBlocked):
        reviewserve.launch_editor(kind, target)


def start_shot_browser(tmp_path):
    with pytest.raises(shotlib.LaunchBlocked):
        shotlib.spawn_browser(Path("chrome.exe"), tmp_path / "shot-profile")


LAUNCHES = {
    "obsidian address": (lambda tmp: obsidian.open_uri("obsidian://open?path=address-launch"), "address-launch"),
    "review page": (lambda tmp: web.open_browser("http://127.0.0.1:1/page-launch"), "page-launch"),
    "editor window": (deliver_to_editor, "editor-root"),
    "editor command": (lambda tmp: launch_blocked_editor("command", [PROGRAM_OUTSIDE_TEMP, "command-launch"]),
                       "command-launch"),
    "system handler": (lambda tmp: launch_blocked_editor("system", "system-launch.md"), "system-launch"),
    "shot browser": (start_shot_browser, "shot headless browser"),
}


@pytest.mark.parametrize("name", list(LAUNCHES))
def test_a_launch_is_refused_while_another_thread_has_emptied_the_environment(
        name, tmp_path, started, session_record):
    launch, recorded = LAUNCHES[name]
    with emptied_environment():
        assert "COMPASS_NO_LAUNCH" not in os.environ
        launch(tmp_path)
    assert started == []
    lines = session_record.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and recorded in lines[0]


def test_a_stand_in_program_in_the_temporary_folder_runs_with_the_environment_emptied():
    stand_in = str(Path(tempfile.gettempdir()) / "stand-in-editor.py")
    with emptied_environment():
        assert launchguard.blocked_program([stand_in], "stand-in") is False


def test_the_environment_names_the_record_over_the_one_the_process_holds(tmp_path, monkeypatch, session_record):
    own = tmp_path / "own-launches.txt"
    monkeypatch.setenv("COMPASS_NO_LAUNCH", str(own))
    assert launchguard.blocked("own-record-launch") is True
    assert "own-record-launch" in own.read_text(encoding="utf-8")


def test_a_service_for_a_temporary_project_keeps_the_guard_with_the_environment_emptied(tmp_path):
    record = os.environ["COMPASS_NO_LAUNCH"]
    with emptied_environment():
        env = reviewserve.build_service_environment(tmp_path / ".compass", tmp_path)
    assert env["COMPASS_NO_LAUNCH"] == record


def test_a_respawned_service_keeps_the_guard_with_the_environment_emptied(tmp_path, monkeypatch):
    record = os.environ["COMPASS_NO_LAUNCH"]
    spawned = []
    service = reviewserve.Service(tmp_path / ".compass", port=0)
    monkeypatch.setattr(service, "stop", lambda: None)
    monkeypatch.setattr(reviewserve, "imports_cleanly", lambda: True)
    monkeypatch.setattr(reviewserve, "spawn_service", lambda argv, cwd=None, env=None: spawned.append(env))
    with emptied_environment():
        service.respawn()
    assert [env["COMPASS_NO_LAUNCH"] for env in spawned] == [record]


@pytest.mark.parametrize("record", ["", None])
def test_holding_launches_with_no_record_is_refused(record):
    with pytest.raises(ValueError):
        launchguard.hold_launches(record)
    assert launchguard.find_launch_record()


def test_a_service_for_a_real_project_gets_no_guard_from_the_process(tmp_path):
    project = Path(os.path.abspath(os.sep)) / "compass-fake-project"
    env = reviewserve.build_service_environment(project / ".compass", project)
    assert "COMPASS_NO_LAUNCH" not in env


# ----- every opener call site asks the guard
#
# The scan reads what the source writes: module-qualified names and literal
# program names. A program name held in a variable is visible to it only for
# `subprocess.Popen`, the call that leaves a program running.

GUARD_CALLS = {"launchguard.blocked", "launchguard.blocked_program", "launchguard.blocked_browser"}
RAISING_GUARDS = {"refuse_blocked_launch"}
OPENERS = {"os.startfile", "webbrowser.open", "webbrowser.open_new", "webbrowser.open_new_tab"}
PROCESS_STARTS = {"subprocess.Popen", "subprocess.getoutput", "subprocess.getstatusoutput", "os.system",
                  "os.popen", "asyncio.create_subprocess_exec", "asyncio.create_subprocess_shell"}
PROCESS_START_PREFIXES = ("os.spawn", "os.exec", "os.posix_spawn")
SUBPROCESS_CALLS = {"subprocess.run", "subprocess.call", "subprocess.check_call", "subprocess.check_output"}
HANDLER_PROGRAMS = {"open", "xdg-open", "gio", "explorer", "rundll32", "start", "osascript", "chrome",
                    "msedge", "chromium", "firefox", "code", "cursor", "obsidian", "notepad"}
SHELLS = {"cmd", "powershell", "pwsh"}
WATCHED_MODULES = {"os", "subprocess", "webbrowser"}

# Sites that open no window: how many each function holds, and what they start.
NO_WINDOW = {
    ("commands/capture_check.py", "_spawn_worker"): (1, "a `compass` worker with no console window"),
    ("commands/clone.py", "_clone"): (1, "a `git clone` with captured output"),
    ("commands/drift.py", "_spawn_scan"): (1, "a `compass` worker with no console window"),
    ("commands/with_tmp.py", "run"): (1, "the command its caller typed"),
    ("dispatchlib.py", "launch_once"): (1, "a command-line agent with captured output"),
    ("driftlib.py", "__init__"): (1, "a `git` object reader"),
    ("launchguard.py", "blocked_browser"): (1, "reads which function `webbrowser.open` is"),
    ("looprunner.py", "_run_process"): (1, "a loop step command with captured output"),
    ("renderlib.py", "run_process"): (1, "a render recipe with captured output"),
    ("review_surfaces/web.py", "find_browser"): (1, "names the system handler; callers test only that one exists"),
    ("reviewlib.py", "_git_together"): (1, "`git` processes with captured output"),
    ("reviewserve.py", "spawn_service"): (2, "the review service, which has no window of its own"),
    ("runtmp.py", "_posix_descendants"): (1, "a process listing"),
    ("sensorlib.py", "run_sensor"): (1, "a sensor command with captured output"),
    ("sensorlib.py", "scan_ast_grep"): (1, "an `ast-grep` scan with captured output"),
    ("triallib.py", "_run_tests"): (1, "a trial's test command with captured output"),
}


def read_dotted_name(node):
    """`a.b.c` for a chain of names and attributes, else None."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        head = read_dotted_name(node.value)
        return f"{head}.{node.attr}" if head else None
    return None


def read_program_name(word):
    """The bare, lower-case program name of a command word."""
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name.removesuffix(".exe")


def is_handler_command(call):
    """Whether a `subprocess` call is written to run a program that opens a
    window or hands its argument to the system's handler."""
    command = call.args[0] if call.args else next(
        (keyword.value for keyword in call.keywords if keyword.arg == "args"), None)
    if isinstance(command, ast.Constant) and isinstance(command.value, str):
        words = command.value.split()
    elif isinstance(command, (ast.List, ast.Tuple)) and command.elts and isinstance(command.elts[0], ast.Constant):
        words = [word.value for word in command.elts
                 if isinstance(word, ast.Constant) and isinstance(word.value, str)]
    else:
        return False
    if not words:
        return False
    program = read_program_name(words[0])
    if program in SHELLS:
        return any(word.lower().startswith(("start", "invoke-item")) for word in words[1:])
    return program in HANDLER_PROGRAMS


def is_opener(node):
    if isinstance(node, ast.Attribute):
        name = read_dotted_name(node)
        if name in OPENERS or name in PROCESS_STARTS or node.attr.startswith("ShellExecute"):
            return True
        if name and name.startswith(PROCESS_START_PREFIXES):
            return True
        return (node.attr.startswith("open") and isinstance(node.value, ast.Call)
                and read_dotted_name(node.value.func) == "webbrowser.get")
    return (isinstance(node, ast.Call) and read_dotted_name(node.func) in SUBPROCESS_CALLS
            and is_handler_command(node))


def is_guard(expression):
    """Whether `expression` is true whenever launches are turned off: a guard
    call, or an `or` holding one."""
    if isinstance(expression, ast.BoolOp) and isinstance(expression.op, ast.Or):
        return any(is_guard(value) for value in expression.values)
    return isinstance(expression, ast.Call) and read_dotted_name(expression.func) in GUARD_CALLS


def is_guard_statement(statement):
    """Whether `statement` leaves its block when launches are turned off."""
    if isinstance(statement, ast.If):
        return is_guard(statement.test) and isinstance(statement.body[-1], (ast.Return, ast.Raise))
    return (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)
            and read_dotted_name(statement.value.func) in RAISING_GUARDS)


def is_guarded(path):
    """Whether the site at the end of `path`, the chain of nodes from the
    module down to it, is reached only when the guard lets a launch through:
    a guard statement comes before it in an enclosing block of its function,
    or an earlier `not <guard>` operand of an `and` short-circuits it."""
    for parent, child in zip(reversed(path[:-1]), reversed(path[1:])):
        if isinstance(parent, ast.BoolOp) and isinstance(parent.op, ast.And):
            earlier = parent.values[:parent.values.index(child)]
            if any(isinstance(value, ast.UnaryOp) and isinstance(value.op, ast.Not) and is_guard(value.operand)
                   for value in earlier):
                return True
        for field in ("body", "orelse", "finalbody"):
            block = getattr(parent, field, None)
            if isinstance(block, list) and child in block:
                if any(is_guard_statement(statement) for statement in block[:block.index(child)]):
                    return True
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return False
    return False


def find_sites(source):
    """`[(function, line, guarded)]` for every place `source` can open a window
    or start a program that could."""
    sites = []

    def visit(node, path, function):
        path = path + [node]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = node.name
        if is_opener(node):
            sites.append((function, node.lineno, is_guarded(path)))
        for child in ast.iter_child_nodes(node):
            visit(child, path, function)

    visit(ast.parse(source), [], "<module>")
    return sites


def read_cli_sources():
    """`{relative path: source}` of every Python file of `plugin/cli` outside
    its tests, the extensionless `compass` script among them."""
    files = [*CLI.rglob("*.py"), CLI / "compass"]
    return {path.relative_to(CLI).as_posix(): path.read_text(encoding="utf-8")
            for path in files if path.relative_to(CLI).parts[0] != "tests"}


def test_every_opener_call_site_asks_the_launch_guard():
    unguarded, listed = [], {}
    for name, source in read_cli_sources().items():
        for function, line, guarded in find_sites(source):
            if (name, function) in NO_WINDOW:
                listed[name, function] = listed.get((name, function), 0) + 1
            elif not guarded:
                unguarded.append(f"{name}:{line} in {function}")
    assert unguarded == []
    assert listed == {site: count for site, (count, _) in NO_WINDOW.items()}


def test_the_openers_are_reached_through_their_module_names():
    """A renamed import or a `from` import would hide an opener from the scan."""
    hidden = []
    for name, source in read_cli_sources().items():
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and node.module in WATCHED_MODULES:
                hidden.append(f"{name}:{node.lineno} from {node.module}")
            if isinstance(node, ast.Import):
                hidden.extend(f"{name}:{node.lineno} import {alias.name} as {alias.asname}"
                              for alias in node.names if alias.name in WATCHED_MODULES and alias.asname)
    assert hidden == []


@pytest.mark.parametrize("source", [
    "def f(url):\n    webbrowser.open(url)\n",
    "def f(url):\n    webbrowser.get().open(url)\n",
    "def f(path):\n    os.startfile(path)\n",
    "def f(path):\n    subprocess.run(['xdg-open', path])\n",
    "def f(path):\n    subprocess.run(args=['/usr/bin/open', path])\n",
    "def f(path):\n    subprocess.run(['cmd', '/c', 'start', '', path])\n",
    "def f(path):\n    subprocess.run('start notes.md', shell=True)\n",
    "def f(argv):\n    subprocess.Popen(argv)\n",
    "def f(argv):\n    start = subprocess.Popen\n",
    "def f(url):\n    launchguard.blocked(url)\n    webbrowser.open(url)\n",
    "def f(url):\n    if not launchguard.blocked(url):\n        return\n    webbrowser.open(url)\n",
    "def f(url):\n    if dry and launchguard.blocked(url):\n        return\n    webbrowser.open(url)\n",
    "def f(url):\n    if other(url):\n        if launchguard.blocked(url):\n            return\n"
    "    webbrowser.open(url)\n",
    "def f(url):\n    if launchguard.blocked(url) and webbrowser.open(url):\n        pass\n",
])
def test_the_scan_reports_an_opener_that_skips_the_guard(source):
    assert [guarded for _, _, guarded in find_sites(source)] == [False]


@pytest.mark.parametrize("source", [
    "def f(url):\n    if launchguard.blocked(url):\n        return\n    webbrowser.open(url)\n",
    "def f(url):\n    if not url or launchguard.blocked(url):\n        return\n    webbrowser.open(url)\n",
    "def f(url):\n    refuse_blocked_launch(url)\n    try:\n        return subprocess.Popen(url)\n"
    "    except OSError:\n        raise\n",
    "def f(url):\n    if not launchguard.blocked_browser(url) and not webbrowser.open(url):\n        pass\n",
])
def test_the_scan_accepts_an_opener_behind_the_guard(source):
    assert [guarded for _, _, guarded in find_sites(source)] == [True]
