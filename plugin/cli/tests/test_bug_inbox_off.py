"""Proof that a machine whose developer switch is off sees nothing of the inbox.

`OldAndNewTests` runs every command of `hooks.json`, a crash and a
`capture-bug` in a scratch project, and a crash, a `capture-bug` and a missing
vault in a folder that holds none. It does so three times: on the plugin as it
is at the commit `BASELINE`, on the present code with the switch off, and on
the present code with the switch on. The first two print the same, start the
same processes and leave the same files. The third leaves a copy in the inbox,
which shows that the comparison can see one; each test asks for that first.

Adversarial themes: a copy, a project list or an empty folder made on the
machine of a person who only uses Compass, one more line after their crash, a
process that starts and finds out that it has nothing to do, and a broken
switch file that reads as on for one of the paths.

Forms these tests hold the code to:

- The reply of `capture-bug` with the switch off is the line `captured bug
  <fingerprint>` and one line on the public issue. A crash prints its message
  alone. In a folder with no vault `capture-bug` prints the lookup's error and
  exits 1, and a crash there is recorded nowhere.
- With the switch off, `buginbox.sweep()` and `capture-bug --inbox` read and
  write nothing in the Compass home, not even the project list. `--inbox` then
  exits 1 and its message holds the words "developer switch".

A change of what the hooks print, start or leave that is meant for everyone
moves `BASELINE` to a commit that holds it. A clone that lacks the commit skips
the comparison.
"""

import collections
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1]
REPO = CLI.parents[1]
sys.path.insert(0, str(CLI))
sys.path.insert(0, str(CLI / "tests"))

import bugs  # noqa: E402
import maincli  # noqa: E402
import reviewprojects  # noqa: E402
import tmplib  # noqa: E402
from test_bugs_public_path import PublicPathFixture, write_text  # noqa: E402

BASELINE = "184d2719ee41f725d0fe190419b5820e6f2d4d44"
VERSION = "7.8.9"
SENTENCE = "the plum row is gone"
FAULT = "the shed door is stuck"
COPY_NAME = re.compile(r"bugs/[0-9a-f]{8}/[0-9a-f]{16}\.json")
LIMIT_SECONDS = 120
# How long the scan that the drift hook leaves behind may take.
SCAN_SECONDS = 60
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Loaded by every Python process of a run before its own code. Each process
# writes its command line, those of the processes it starts, and the places it
# writes to into a file of its own. With COMPASS_TEST_FAULT set, `compass
# hot-path` raises.
RECORDER = textwrap.dedent('''
    import json
    import os
    import sys
    import time
    import types

    _log = os.path.join(os.environ["COMPASS_TEST_LOG"], f"{os.getpid()}-{time.time_ns()}.jsonl")
    _handle = os.open(_log, os.O_CREAT | os.O_WRONLY | os.O_APPEND)
    _WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT


    def _note(kind, value):
        os.write(_handle, (json.dumps([kind, value]) + "\\n").encode("utf-8"))


    def _watch(event, args):
        if event == "subprocess.Popen":
            command = args[1]
            _note("start", command if isinstance(command, str) else [os.fspath(part) for part in command])
        elif event in ("os.system", "os.startfile", "os.exec", "os.posix_spawn", "os.spawn"):
            _note("start", [event, repr(args)])
        elif event == "open":
            path, _mode, flags = args
            if isinstance(path, (str, bytes)) and flags & _WRITES:
                _note("write", os.path.abspath(os.fsdecode(path)))
        elif event in ("os.mkdir", "os.remove", "os.rmdir"):
            _note("write", os.path.abspath(os.fsdecode(args[0])))
        elif event == "os.rename":
            _note("write", os.path.abspath(os.fsdecode(args[1])))


    _note("start", list(sys.orig_argv))
    sys.addaudithook(_watch)

    if os.environ.get("COMPASS_TEST_FAULT"):
        def run(args):
            raise RuntimeError(os.environ["COMPASS_TEST_FAULT"])

        _faulty = types.ModuleType("commands.hot_path")
        _faulty.run = run
        sys.modules["commands.hot_path"] = _faulty
''')

# The input of the hook commands, by event and the matcher that picks them.
EVENTS = {
    ("PreToolUse", "Bash|Write|Edit|MultiEdit"): {
        "agent_id": "a1", "agent_type": "builder", "tool_name": "Bash", "tool_input": {"command": "git reset --hard"}},
    ("PostToolUse", "Read|Edit|Write|MultiEdit"): {
        "tool_name": "Write", "tool_input": {"file_path": "{project}/plums/bed.py"}},
    ("SessionStart", "startup"): {"source": "startup"},
    ("SessionStart", "compact"): {"source": "compact"},
    ("SubagentStop", None): {
        "agent_id": "a1", "agent_type": "researcher", "last_assistant_message": "The plums are ripe."},
}
VAULT_WRITE = {"tool_name": "Write", "tool_input": {"file_path": "{project}/.compass/specs/SPEC-001-plums.md"}}

CONVENTION = textwrap.dedent('''\
    ---
    title: "Beds hold plums"
    type: convention
    id: CONV-001
    status: active
    tier: "judgment"
    paths:
      - "plums/**/*.py"
    area: "backend"
    tags: []
    summary: "Beds hold plums"
    created: 2026-12-01
    updated: 2026-12-01
    ---

    Beds hold plums.
''')
SPEC = textwrap.dedent('''\
    ---
    title: "Plums"
    type: spec
    status: draft
    confidence: low
    area: backend
    tags: [plums]
    summary: "plums in rows"
    created: 2026-12-01
    updated: 2026-12-01
    ---

    # Plums

    See `plums/bed.py:1`.
''')

Run = collections.namedtuple("Run", "side printed started written files")


def git(folder, *args):
    environment = dict(os.environ, GIT_AUTHOR_DATE="2026-12-01T10:00:00Z", GIT_COMMITTER_DATE="2026-12-01T10:00:00Z")
    return subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false", *args],
        cwd=folder, env=environment, check=True, capture_output=True, timeout=LIMIT_SECONDS, creationflags=NO_WINDOW)


def export_baseline(folder):
    """`plugin/cli` and `plugin/hooks` of `BASELINE` in `folder`."""
    found = subprocess.run(["git", "cat-file", "-e", BASELINE], cwd=REPO, capture_output=True, creationflags=NO_WINDOW)
    if found.returncode:
        raise unittest.SkipTest(f"this clone does not hold the commit {BASELINE[:10]}")
    done = git(REPO, "archive", "--format=tar", BASELINE, "plugin/cli", "plugin/hooks", ":(exclude)plugin/cli/tests")
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
        archive.extractall(folder, filter="data")
    return folder / "plugin"


class Machine:
    """One scratch machine: a person's folder, a project with `plugin`
    installed, and `barren`, a folder with no vault."""

    def __init__(self, root, plugin, switch):
        self.root = root
        self.project, self.barren = root / "orchard", root / "barren"
        self.log, self.person = root / "log", root / "person"
        for folder in (self.barren, self.log, self.person, root / "recorder"):
            folder.mkdir(parents=True)
        write_text(root / "recorder" / "sitecustomize.py", RECORDER)
        self.hooks = json.loads((plugin / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        vault = self.project / ".compass"
        write_text(vault / "meta" / "plugin.yaml", f"plugin:\n  name: compass\n  version: {VERSION}\n")
        write_text(vault / "conventions" / "CONV-001-beds.md", CONVENTION)
        write_text(vault / "specs" / "SPEC-001-plums.md", SPEC)
        write_text(vault / "tmp" / "review" / "keep.txt", "")
        write_text(vault / "tmp" / "owners" / "s1", "")
        write_text(self.project / "plums" / "bed.py", "ROWS = 3\n")
        write_text(self.project / ".gitignore", ".claude/\n.compass/tmp/\n")
        git(self.project, "init", "-q")
        git(self.project, "add", ".")
        git(self.project, "commit", "-q", "-m", "first")
        shutil.copytree(plugin / "cli", self.project / ".claude" / "cli",
                        ignore=shutil.ignore_patterns("tests", "__pycache__"))
        if switch:
            source = root / "source" / ".compass"
            source.mkdir(parents=True)
            write_text(self.person / ".compass" / "meta" / "developer.json", json.dumps({"vault": str(source)}))
        self.printed = {}

    def environment(self, folder):
        programs = [str(Path(one).parent) for one in (sys.executable, SHELL, shutil.which("git"))]
        kept = {name: value for name, value in os.environ.items()
                if not name.upper().startswith(("COMPASS_", "CLAUDE", "PYTEST", "PYTHON"))}
        for name in [name for name in kept if name.upper() == "PATH"]:
            del kept[name]
        return {
            **kept,
            "PATH": os.pathsep.join(programs),
            "HOME": str(self.person), "USERPROFILE": str(self.person),
            "APPDATA": str(self.person / "roaming"), "LOCALAPPDATA": str(self.person / "local"),
            "XDG_CONFIG_HOME": str(self.person / "config"),
            "COMPASS_NO_LAUNCH": os.environ["COMPASS_NO_LAUNCH"],
            "COMPASS_REVIEW_PORT": os.environ["COMPASS_REVIEW_PORT"],
            "COMPASS_REVIEW_HOME_PORT": os.environ["COMPASS_REVIEW_HOME_PORT"],
            "COMPASS_TEST_LOG": str(self.log),
            "CLAUDE_PROJECT_DIR": str(folder),
            "PYTHONPATH": str(self.root / "recorder"), "PYTHONDONTWRITEBYTECODE": "1",
        }

    def run(self, name, argv, folder, text="", **more):
        done = subprocess.run(argv, cwd=folder, env={**self.environment(folder), **more}, input=text,
                              capture_output=True, text=True, encoding="utf-8", timeout=LIMIT_SECONDS,
                              creationflags=NO_WINDOW)
        self.printed[name] = (done.returncode, self.plain(done.stdout), self.plain(done.stderr))

    def compass(self, name, folder, *args, **more):
        self.run(name, [sys.executable, str(self.project / ".claude" / "cli" / "compass"), *args], folder, **more)

    def run_all(self):
        """Every hook command, then the reports and crashes of a person's day."""
        for event, groups in self.hooks.items():
            for group in groups:
                matcher = group.get("matcher")
                fields = EVENTS.get((event, matcher)) or EVENTS.get((event, None))
                if fields is None:
                    fields = VAULT_WRITE if event == "PostToolUse" else {}
                body = {"hook_event_name": event, "session_id": "s1", "cwd": str(self.project), **fields}
                text = json.dumps(body).replace("{project}", self.project.as_posix())
                for number, hook in enumerate(group["hooks"]):
                    self.run(f"{event} {matcher} {number}: {hook['command']}", [SHELL, "-c", hook["command"]],
                             self.project, text)
                    self.wait_for_scan()
        broken = json.dumps({"agent_id": "a1", "tool_name": "Bash", "tool_input": ["plum"]})
        self.compass("crash of a hook", self.project, "guard", "--hook", text=broken)
        self.compass("crash", self.project, "hot-path", COMPASS_TEST_FAULT=FAULT)
        self.compass("report", self.project, "capture-bug", SENTENCE)
        self.compass("crash with no vault", self.barren, "hot-path", COMPASS_TEST_FAULT=FAULT)
        self.compass("report with no vault", self.barren, "capture-bug", SENTENCE)
        self.compass("no vault", self.barren, "sync")
        started, written = self.read_log()
        return Run(self, self.printed, started, written, self.read_files())

    def wait_for_scan(self):
        """Wait until the scan that the drift hook leaves behind has ended."""
        deadline = time.monotonic() + SCAN_SECONDS
        while (self.project / ".compass" / "tmp" / "drift.lock").exists():
            if time.monotonic() > deadline:
                raise AssertionError("the scan of the drift hook does not end")
            time.sleep(0.05)

    def plain(self, text):
        """`text` with the machine's own folder as `<root>` and forward slashes."""
        text = text.replace("\\\\", "/").replace("\\", "/")
        return re.sub(re.escape(self.root.as_posix()), "<root>", text, flags=re.IGNORECASE)

    def read_log(self):
        """`(how often each command line was started, the places outside the
        project that were written to)`, numbers as `0`."""
        started, written = collections.Counter(), set()
        temporary = Path(tempfile.gettempdir()).as_posix()
        for path in sorted(self.log.iterdir()):
            for line in path.read_text(encoding="utf-8").split("\n"):
                if not line:
                    continue
                kind, value = json.loads(line)
                if kind == "start":
                    words = [value] if isinstance(value, str) else value
                    started[re.sub(r"\d+", "0", self.plain(" ".join(words)))] += 1
                    continue
                place = self.plain(value)
                if place.startswith("<root>/orchard/") or os.path.basename(place).upper() in ("NUL", "NULL"):
                    continue
                if place.startswith(temporary):
                    place = "<temp>"
                written.add(re.sub(r"\d+", "0", re.sub(r"\.\d+\.[^/]*\.tmp$", ".tmp", place)))
        return started, written

    def read_files(self):
        """`{place: content}` of every file outside the project, and the names
        alone of the vault's files. The project list is read without times."""
        found = {}
        for path in sorted(self.root.rglob("*")):
            place = path.relative_to(self.root).as_posix()
            if place.split("/")[0] in ("log", "recorder", "source") or not path.is_file():
                continue
            if place.startswith("orchard/"):
                if place.startswith("orchard/.compass/") and "/tmp/compass-bugs/" not in place:
                    found[re.sub(r"\d+", "0", place)] = None
                continue
            content = self.plain(path.read_text(encoding="utf-8"))
            if path.name == "projects.json":
                content = re.sub(r'("(?:first|last)_seen": )"[^"]*"', r"\1null", content)
            found[place] = content
        return found


SHELL = shutil.which("sh") or shutil.which("bash")


@unittest.skipIf(SHELL is None or shutil.which("git") is None, "sh and git run the hooks")
class OldAndNewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = Path(tempfile.mkdtemp())
        cls.addClassCleanup(tmplib.remove_tree, base)
        cls.old = Machine(base / "old", export_baseline(base / "baseline"), switch=False).run_all()
        cls.off = Machine(base / "off", REPO / "plugin", switch=False).run_all()
        cls.on = Machine(base / "on", REPO / "plugin", switch=True).run_all()

    def read_runs(self):
        """The runs on the old code, and on the present code with the switch
        off and on, once the last one is seen to have left its five copies."""
        copies = [place for place in self.on.files if COPY_NAME.search(place)]
        self.assertEqual(len(copies), 5, f"the run with the switch on leaves other copies than expected: {copies}")
        return self.old, self.off, self.on

    def test_every_command_prints_the_same_as_before(self):
        """Adversarial where: a crash gets one more line, a hook writes a word
        into the session's context, or a folder with no vault gets an answer
        other than the lookup's error."""
        old, off, on = self.read_runs()
        self.assertEqual(set(off.printed), set(old.printed))
        for name, printed in old.printed.items():
            if name != "report":
                with self.subTest(name):
                    self.assertEqual(off.printed[name], printed)
        code, out, err = off.printed["report"]
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"\Acaptured bug [0-9a-f]{8}\n[^\n]*`compass file-bugs`\n\Z")
        self.assertEqual(old.printed["crash"], (1, "", f"compass hot-path: {FAULT}\n"))
        self.assertNotEqual(on.printed["crash"], off.printed["crash"])

    def test_every_command_starts_the_same_processes_as_before(self):
        """Adversarial where: a hook or a report starts a program that finds
        the switch off and ends, which costs every session of every user. With
        the switch on a record is copied by the process that made it."""
        old, off, on = self.read_runs()
        self.assertTrue(any("drift --apply" in line for line in old.started), old.started)
        self.assertEqual(off.started, old.started)
        self.assertEqual(on.started, old.started)

    def test_the_same_files_are_left_and_nothing_else_is_written(self):
        """Adversarial where: an empty inbox, a lock, a settings change or a
        list of projects appears in the home of a person who only uses
        Compass, or a file is written there and removed again."""
        old, off, _on = self.read_runs()
        self.assertIn("person/.compass/projects.json", old.files)
        self.assertEqual(off.files, old.files)
        self.assertEqual(off.written, old.written)


class SwitchedOffTests(PublicPathFixture):
    def files_of(self, *folders):
        return {path: path.read_bytes() if path.is_file() else None
                for folder in folders for path in sorted(folder.rglob("*"))}

    def use_every_road(self, barren):
        """Each way a report could leave the project."""
        fault = RuntimeError(FAULT)
        for folder in (self.vault.parent, barren):
            os.chdir(folder)
            os.environ["CLAUDE_PROJECT_DIR"] = str(folder)
            self.run_compass("capture-bug", SENTENCE)
            with mock.patch.object(maincli, "dispatch", side_effect=fault):
                self.run_compass("tree")
        os.chdir(self.vault.parent)
        bugs.capture(self.vault, "sync", SENTENCE, SENTENCE)
        self.assertIsNotNone(importlib.util.find_spec("buginbox"), "no module keeps the inbox")
        importlib.import_module("buginbox").sweep()
        return self.run_compass("capture-bug", "--inbox")

    def test_a_switch_that_is_not_on_lets_nothing_out_on_any_road(self):
        """Adversarial where: one of the roads asks whether the switch file is
        there and not what it says, or reads the project list of a machine that
        is switched off."""
        barren = self.tmp / "barren"
        barren.mkdir()
        reviewprojects.add(self.vault)
        vault = str(self.vault)
        rows = {
            "no file": None,
            "cut in half": json.dumps({"vault": vault})[:-4],
            "no vault named": json.dumps({"on": True}),
            "a relative vault": json.dumps({"vault": ".compass"}),
            "a vault that is gone": json.dumps({"vault": str(self.tmp / "gone" / ".compass")}),
        }
        listing = reviewprojects.list_path()
        for name, content in rows.items():
            with self.subTest(name):
                self.switch_file.unlink(missing_ok=True)
                if content is not None:
                    write_text(self.switch_file, content)
                person = [self.home, self.tmp / "claude", self.tmp / "person", barren]
                before, touched = self.files_of(*person), listing.stat().st_mtime_ns
                code, out, err, _stdin = self.use_every_road(barren)
                self.assertEqual(self.files_of(*person), before)
                self.assertEqual(listing.stat().st_mtime_ns, touched)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("developer switch", err)
        self.switch_on()
        with self.subTest("a home that cannot be reached"):
            before = self.files_of(self.tmp / "claude", self.tmp / "person", barren)
            with mock.patch.dict(os.environ, {"COMPASS_HOME": str(write_text(self.tmp / "a-file", "") / "home")}):
                code, out, err, _stdin = self.use_every_road(barren)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("developer switch", err)
            self.assertEqual(self.files_of(self.tmp / "claude", self.tmp / "person", barren), before)
        self.assertEqual(self.use_every_road(barren)[0], 0)
        copies = [path for path in self.files_of(self.home) if COPY_NAME.search(path.as_posix())]
        self.assertEqual(len(copies), 5, copies)


if __name__ == "__main__":
    unittest.main()
