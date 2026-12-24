"""Tests for the bug record: how it is written, named, versioned and placed.

Adversarial themes: writers that overwrite each other's count, a writer ended
between two file operations, a half-written record that blocks its bug for
good, a refused read taken for a broken record, a record that goes away with
its worktree, a crash that gets a new name when its line moves, and an older
record that is lost or counted twice when its name changes.

Names and forms these tests hold the code to:

- A record is `<vault>/tmp/compass-bugs/<fingerprint>.json`. Only records end
  in `.json`: drafts, the lock and kept broken files have another ending.
- `version` is the first version seen and `last_version` the latest. A version
  the caller gives wins over the one in `meta/plugin.yaml`; an unreadable
  `plugin.yaml` gives None.
- `first_seen` and `last_seen` are `YYYY-MM-DDTHH:MM:SSZ`, in UTC. A
  `first_seen` that is already in a record stays as it is.
- The signature of a crash is `<error type> at <file name> in <function>`.
- An older record's name moves to the field `was`. When several records turn
  out to be one crash, their counts add up and an issue address is kept.
- A broken record is one that holds no JSON object, or whose `count` is not a
  whole number. It is kept, byte for byte, in a file of its own beside the
  records whose name holds the fingerprint and ends in `.unreadable`.
- `load_all` returns the readable records and names each broken or kept file
  on standard error.
- `capture`, `load_all` and `mark_filed` given a linked worktree's vault all
  work on the vault of the main checkout.
- Files are moved into place with `os.replace` (`Path.replace` calls it).
"""

import builtins
import concurrent.futures
import datetime
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI))

import bugs  # noqa: E402
import convlib  # noqa: E402
import maincli  # noqa: E402
import runtmp  # noqa: E402
from commands import context_check, conventions, guard, session_state, sync  # noqa: E402

VERSION = "7.8.9"
TEXT = "the plum row is gone"
STAMP = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"
# The longest any one child process of these tests may take.
LIMIT_SECONDS = 240


def write_version(vault, version):
    (vault / "meta").mkdir(parents=True, exist_ok=True)
    (vault / "meta" / "plugin.yaml").write_text(
        f"plugin:\n  name: compass\n  version: {version}\n", encoding="utf-8")


def bug_files(vault, ending):
    folder = vault / "tmp" / "compass-bugs"
    return sorted(path for path in folder.iterdir() if path.name.endswith(ending)) if folder.is_dir() else []


def record_file(vault, fingerprint):
    return vault / "tmp" / "compass-bugs" / f"{fingerprint}.json"


def write_record(vault, fields):
    path = record_file(vault, fields["fingerprint"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(fields, indent=2) + "\n", encoding="utf-8")
    return path


def read_utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, microsecond=0)


def parse_stamp(text):
    return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")


class StoreFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        environment = mock.patch.dict(os.environ, {"COMPASS_HOME": str(self.tmp / "home")})
        environment.start()
        self.addCleanup(environment.stop)
        self.vault = self.make_vault("orchard")

    def make_vault(self, name):
        vault = self.tmp / name / ".compass"
        write_version(vault, VERSION)
        return vault

    def capture(self, vault=None, text=TEXT, **more):
        return bugs.capture(vault or self.vault, "sync", text, text, **more)

    def load(self, vault=None):
        """`(records, what was printed on standard error)`."""
        err = io.StringIO()
        with redirect_stderr(err):
            records = bugs.load_all(vault or self.vault)
        return records, err.getvalue()

    def load_one(self, vault=None):
        records, _err = self.load(vault)
        self.assertEqual(len(records), 1)
        return records[0]


# Records the bug 25 times once a line arrives on standard input.
CROWD_WRITER = """
import sys
sys.path.insert(0, sys.argv[1])
import bugs
print("ready", flush=True)
sys.stdin.readline()
for _ in range(25):
    bugs.capture(sys.argv[2], "sync", sys.argv[3], sys.argv[3])
"""


class CrowdTests(StoreFixture):
    def test_a_report_during_another_writers_move_is_counted(self):
        """Adversarial where: the second writer reads the count between the
        first one's read and its write, and one report is gone. The first
        writer is held just before it moves its file into place."""
        target = record_file(self.vault, self.capture())
        entered, release = threading.Event(), threading.Event()
        real = os.replace

        def hold(source, place, *args, **kwargs):
            if Path(place) == target and not entered.is_set():
                entered.set()
                release.wait(30)
            return real(source, place, *args, **kwargs)

        writers = [threading.Thread(target=self.capture, daemon=True) for _ in range(2)]
        with mock.patch.object(os, "replace", hold):
            writers[0].start()
            self.assertTrue(entered.wait(10), "the record is not moved into place")
            writers[1].start()
            writers[1].join(0.5)
            release.set()
            for writer in writers:
                writer.join(30)
        self.assertEqual(self.load_one()["count"], 3)

    def test_twenty_processes_that_record_at_once_lose_no_report(self):
        """Adversarial where: two writers read the same count and each writes
        it plus one, a writer meets a record that is being replaced, or a
        writer gives up its wait for the lock and drops the report."""
        writers = [subprocess.Popen(
            [sys.executable, "-c", CROWD_WRITER, str(CLI), str(self.vault), TEXT],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
            for _ in range(20)]
        self.addCleanup(runtmp.end_trees, *writers)
        for writer in writers:
            self.assertEqual(writer.stdout.readline(), "ready\n")
        for writer in writers:
            writer.stdin.write("\n")
            writer.stdin.flush()
        deadline = time.monotonic() + LIMIT_SECONDS
        faults = []
        for writer in writers:
            _out, err = writer.communicate(timeout=max(1, deadline - time.monotonic()))
            if writer.returncode:
                faults.append(err.strip().split("\n")[-1])
        self.assertEqual(faults, [])
        self.assertEqual(self.load_one()["count"], 500)


# Records one new bug and then repeats it, and ends itself at the start or the
# end of the file operation numbered argv[4], as a kill would: nothing is
# flushed and no handler runs. Operations that only look at a path are not
# counted. Prints one x per finished report, then the number of places it can
# end at.
ENDED_WRITER = """
import os
import sys
sys.path.insert(0, sys.argv[1])
import bugs
import reviewserve
vault, text, stop = sys.argv[2], sys.argv[3], int(sys.argv[4])
FILE_MODULES = {"_io", "io", "nt", "posix", "msvcrt", "fcntl"}
CHANGES = {"open", "write", "writelines", "flush", "truncate", "ftruncate", "close", "__exit__", "fsync", "mkdir",
           "replace", "rename", "link", "unlink", "remove", "rmdir", "locking", "flock", "lockf"}
passed = 0


def watch(frame, event, called):
    global passed
    if event not in ("c_call", "c_return"):
        return
    if getattr(called, "__name__", "") not in CHANGES:
        return
    owner = getattr(called, "__self__", None)
    names = {getattr(called, "__module__", None), getattr(owner, "__name__", None), type(owner).__module__}
    if names & FILE_MODULES:
        if passed == stop:
            os._exit(9)
        passed += 1


for _ in range(2):
    sys.setprofile(watch)
    bugs.capture(vault, "sync", text, text)
    sys.setprofile(None)
    os.write(1, b"x")
os.write(1, b" %d" % passed)
"""


class EndedWriterTests(StoreFixture):
    def run_writer(self, vault, stop):
        return subprocess.run([sys.executable, "-c", ENDED_WRITER, str(CLI), str(vault), TEXT, str(stop)],
                              capture_output=True, timeout=LIMIT_SECONDS)

    def test_a_writer_ended_at_any_file_operation_harms_no_record(self):
        """Adversarial where: a writer that ends between two file operations
        leaves an empty or half-written record, a lock nobody frees, or a
        draft that is listed as a bug. Each place it can end at is tried."""
        whole = self.run_writer(self.vault, -1)
        self.assertEqual(whole.returncode, 0, whole.stderr)
        places = int(whole.stdout.split()[1])
        self.assertGreater(places, 4)
        vaults = [self.make_vault(f"plot-{number}") for number in range(places)]
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            runs = list(pool.map(self.run_writer, vaults, range(places)))
        problems = []
        for number, (vault, run) in enumerate(zip(vaults, runs)):
            self.assertEqual(run.returncode, 9, run.stderr)
            finished = run.stdout.count(b"x")
            try:
                self.check_vault(vault, finished)
            except Exception as error:
                problems.append(f"ended at {number} of {places}, {finished} finished: {type(error).__name__}: {error}")
        self.assertEqual(problems, [])

    def check_vault(self, vault, finished):
        for path in bug_files(vault, ".json"):
            self.assertIsInstance(json.loads(path.read_text(encoding="utf-8")), dict)
        records, err = self.load(vault)
        self.assertEqual(err, "")
        held = sum(record["count"] for record in records)
        self.assertIn(held, (finished, finished + 1))
        self.capture(vault)
        self.assertEqual(self.load_one(vault)["count"], held + 1)
        self.assertEqual(bug_files(vault, ".unreadable"), [])


class BrokenRecordTests(StoreFixture):
    def test_a_broken_record_is_kept_aside_and_the_bug_is_recorded_anew(self):
        """Adversarial where: a record that cannot be read raises on every
        later report of its bug, or is overwritten and its text is gone."""
        whole = record_file(self.vault, self.capture()).read_bytes()
        rows = {
            "cut in half": whole[:len(whole) // 2],
            "empty": b"",
            "null": b"null",
            "a list": b"[]",
            "bytes that are not text": whole.replace(b"plum", b"\xff\xfe"),
            "a count that is a text": whole.replace(b'"count": 1', b'"count": "three"'),
        }
        for number, (name, content) in enumerate(rows.items()):
            with self.subTest(name):
                self.assertNotEqual(content, whole)
                vault = self.make_vault(f"plot-{number}")
                fingerprint = self.capture(vault)
                record_file(vault, fingerprint).write_bytes(content)
                self.assertEqual(self.capture(vault), fingerprint)
                self.assertEqual(self.load_one(vault)["count"], 1)
                kept = bug_files(vault, ".unreadable")
                self.assertEqual([path.read_bytes() for path in kept], [content])
                self.assertIn(fingerprint, kept[0].name)

    def test_a_second_broken_record_does_not_replace_the_first(self):
        """Adversarial where: both broken files of one bug go to the same name
        and the first is lost."""
        contents = [b'{"count": 1, "detail": "fir', b'{"count": 1, "detail": "sec']
        for content in contents:
            record_file(self.vault, self.capture()).write_bytes(content)
            self.capture()
        self.assertEqual(sorted(path.read_bytes() for path in bug_files(self.vault, ".unreadable")), contents)

    def test_the_listing_names_a_broken_record(self):
        """Adversarial where: the listing skips the file without a word, so a
        report nobody can read looks like no report."""
        cut = self.capture(text="the pear row is gone")
        record_file(self.vault, cut).write_bytes(b'{"count": 1, "det')
        whole = self.capture()
        records, err = self.load()
        self.assertEqual([record["fingerprint"] for record in records], [whole])
        self.assertIn(cut, err)
        self.capture(text="the pear row is gone")
        records, err = self.load()
        self.assertEqual(len(records), 2)
        self.assertIn(bug_files(self.vault, ".unreadable")[0].name, err)

    def test_a_refused_read_or_move_is_tried_again(self):
        """Adversarial where: Windows refuses to open a record that is being
        replaced, or to replace one that is open, and the report is dropped or
        a good record is put aside as broken."""
        for name in ("read", "move"):
            with self.subTest(name):
                vault = self.make_vault(f"plot-{name}")
                target = record_file(vault, self.capture(vault))
                refusals = [PermissionError(13, "in use")] * 2

                def refuse(real, position):
                    def call(*args, **kwargs):
                        named = args[position] if len(args) > position else None
                        mode = args[1] if len(args) > 1 else kwargs.get("mode", "r")
                        reads = position == 1 or "r" in mode
                        if isinstance(named, (str, Path)) and Path(named) == target and reads and refusals:
                            raise refusals.pop()
                        return real(*args, **kwargs)
                    return call

                if name == "read":
                    patches = [mock.patch.object(module, "open", refuse(io.open, 0)) for module in (io, builtins)]
                else:
                    patches = [mock.patch.object(os, "replace", refuse(os.replace, 1))]
                for patch in patches:
                    patch.start()
                try:
                    self.capture(vault)
                finally:
                    for patch in patches:
                        patch.stop()
                self.assertEqual(refusals, [])
                self.assertEqual(self.load_one(vault)["count"], 2)
                self.assertEqual(bug_files(vault, ".unreadable"), [])


class VersionTests(StoreFixture):
    def test_a_record_holds_the_first_and_the_last_version(self):
        """Adversarial where: a repeat after an update still names the old
        version alone, so a bug that came back after its fix looks old."""
        self.capture()
        record = self.load_one()
        self.assertEqual((record["version"], record["last_version"]), (VERSION, VERSION))
        write_version(self.vault, "7.10.0")
        self.capture()
        record = self.load_one()
        self.assertEqual((record["version"], record["last_version"]), (VERSION, "7.10.0"))
        self.capture(version="8.0.0")
        record = self.load_one()
        self.assertEqual((record["version"], record["last_version"]), (VERSION, "8.0.0"))

    def test_a_record_without_a_last_version_gets_one(self):
        """Adversarial where: a repeat of a record an older Compass wrote
        raises on the missing field, or moves its first version."""
        fingerprint = self.capture()
        write_record(self.vault, {
            "fingerprint": fingerprint, "command": "sync", "signature": TEXT, "detail": TEXT, "version": "1.2.3",
            "count": 4, "first_seen": "2026-12-01", "last_seen": "2026-12-02", "filed": False, "issue_url": None})
        self.capture()
        record = self.load_one()
        self.assertEqual((record["version"], record["last_version"]), ("1.2.3", VERSION))
        self.assertEqual((record["count"], record["first_seen"]), (5, "2026-12-01"))
        self.assertRegex(record["last_seen"], STAMP)

    def test_a_plugin_file_that_gives_no_version_costs_no_report(self):
        """Adversarial where: an unreadable `plugin.yaml` raises inside the
        recording, or the version is read from another key's line."""
        rows = {
            "no file": (None, None),
            "no version": (b"plugin:\n  name: compass\n", None),
            "bytes that are not text": (b"plugin:\n  name: \xff\xfe\n  version: 7.8.9\n", None),
            "another key before it": (b"min_version: 1.0.0\nplugin:\n  version: 7.8.9\n", VERSION),
        }
        for number, (name, (content, expected)) in enumerate(rows.items()):
            with self.subTest(name):
                vault = self.make_vault(f"plot-{number}")
                target = vault / "meta" / "plugin.yaml"
                target.unlink()
                if content is not None:
                    target.write_bytes(content)
                self.capture(vault)
                self.assertEqual(self.load_one(vault)["last_version"], expected)

    def test_a_crash_of_each_command_holds_the_version(self):
        """Adversarial where: one of the six places that record a crash gives
        no version and the record holds none."""
        def explode(*args, **kwargs):
            raise RuntimeError("the shed door is stuck")

        def event(vault, **fields):
            return json.dumps({"hook_event_name": "PostToolUse", "session_id": "s1", "tool_name": "Write",
                               "tool_input": {"file_path": str(vault / "index.md")}, **fields})

        rows = {
            "validate": (maincli, "dispatch", lambda: maincli.main(["validate"]), {}),
            "sync": (sync, "sync", lambda: sync.run(["--hook"]), {}),
            "guard": (guard, "decide", lambda: guard.run(["--hook"]), {"agent_id": "a1"}),
            "context-check": (context_check, "decide", lambda: context_check.run(["--hook"]), {}),
            "conventions": (convlib, "fetch", lambda: conventions.run(["--hook"]), {}),
            "session-state": (session_state, "_hook", lambda: session_state.run(["--hook"]), {}),
        }
        for name, (module, function, run, fields) in rows.items():
            with self.subTest(name):
                vault = self.make_vault(f"plot-{name}")
                with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(vault.parent)}), \
                        mock.patch.object(module, function, explode), \
                        mock.patch.object(sys, "stdin", io.StringIO(event(vault, **fields))), \
                        redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    os.environ.pop("COMPASS_WORKER_SESSION", None)
                    run()
                record = self.load_one(vault)
                self.assertEqual((record["command"], record["version"], record["last_version"]),
                                 (name, VERSION, VERSION))


# Prints how far the local clock is from UTC, in hours, and records one bug.
FAR_CLOCK_WRITER = """
import sys, time
sys.path.insert(0, sys.argv[1])
import bugs
now = time.time()
print(round((time.mktime(time.gmtime(now)) - now) / 3600))
bugs.capture(sys.argv[2], "sync", sys.argv[3], sys.argv[3])
"""


class TimeTests(StoreFixture):
    def test_the_times_are_utc_to_the_second_and_a_repeat_moves_the_last_one(self):
        """Adversarial where: the record holds the local date, so two machines
        order the same reports differently, or a repeat moves the first time."""
        before = read_utc_now()
        done = subprocess.run([sys.executable, "-c", FAR_CLOCK_WRITER, str(CLI), str(self.vault), TEXT],
                              env=dict(os.environ, TZ="TST-9"), capture_output=True, text=True, timeout=LIMIT_SECONDS)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotEqual(done.stdout.strip(), "0", "the child's clock is not away from UTC")
        after = read_utc_now()
        record = self.load_one()
        for field in ("first_seen", "last_seen"):
            self.assertRegex(record[field], STAMP)
            self.assertTrue(before <= parse_stamp(record[field]) <= after, record[field])
        long_ago = "2020-02-03T04:05:06Z"
        write_record(self.vault, {**record, "first_seen": long_ago, "last_seen": long_ago})
        self.capture()
        record = self.load_one()
        self.assertEqual(record["first_seen"], long_ago)
        self.assertGreaterEqual(parse_stamp(record["last_seen"]), before)


def run_git(folder, *args):
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false",
                    *args], cwd=folder, check=True, capture_output=True, timeout=LIMIT_SECONDS)


class PlaceTests(StoreFixture):
    def make_checkout(self, name, inside, main_vault=True):
        """The project folders of a main checkout and of its linked worktree,
        where the project is the folder `inside` of the repository."""
        main, tree = self.tmp / name, self.tmp / f"{name}-tree"
        project = main / inside
        project.mkdir(parents=True)
        (project / "readme.md").write_text("plums\n", encoding="utf-8")
        if main_vault:
            write_version(project / ".compass", VERSION)
        run_git(main, "init", "-q")
        run_git(main, "add", "-A")
        run_git(main, "commit", "-q", "-m", "first")
        run_git(main, "worktree", "add", "-q", "--detach", str(tree))
        self.assertTrue((tree / ".git").is_file())
        if not main_vault:
            write_version(tree / inside / ".compass", VERSION)
        return main, tree

    def test_a_bug_of_a_linked_worktree_outlives_the_worktree(self):
        """Adversarial where: the record lies in the worktree's own vault and
        is deleted with it, or a project below the top of the repository is
        looked for at the top."""
        for name, inside in {"at the top": ".", "in a subfolder": "apps/shed"}.items():
            with self.subTest(name):
                main, tree = self.make_checkout(name.replace(" ", "-"), inside)
                home, away = main / inside / ".compass", tree / inside / ".compass"
                self.capture(home)
                fingerprint = self.capture(away)
                self.assertEqual(self.load_one(away)["count"], 2)
                bugs.mark_filed(away, fingerprint, "https://example.invalid/issues/1")
                run_git(main, "worktree", "remove", "--force", str(tree))
                self.assertFalse(tree.exists())
                record = self.load_one(home)
                self.assertEqual((record["fingerprint"], record["count"], record["filed"]), (fingerprint, 2, True))

    def test_a_worktree_whose_main_checkout_has_no_vault_keeps_its_bug(self):
        """Adversarial where: the record is lost, or a `.compass` folder
        appears in a checkout that has none. A main checkout that has one gets
        the record."""
        for has_vault in (False, True):
            with self.subTest(has_vault=has_vault):
                main, tree = self.make_checkout(f"vault-{has_vault}", ".", main_vault=has_vault)
                self.capture(tree / ".compass")
                self.load_one(tree / ".compass")
                self.assertEqual((main / ".compass").exists(), has_vault)
                self.assertEqual(len(bug_files(main / ".compass", ".json")), int(has_vault))
                self.assertEqual(len(bug_files(tree / ".compass", ".json")), int(not has_vault))


WATER = "def water():\n    raise KeyError('plum')\n"


class CrashNameTests(StoreFixture):
    def record_crash(self, source=WATER, function="water", file="bed.py", vault=None):
        """The fingerprint of the crash that calling `function` of `source`
        gives, recorded as the command line records one."""
        scope = {}
        exec(compile(source, str(self.tmp / file), "exec"), scope)
        try:
            scope[function]()
        except Exception as error:
            return bugs.capture_exception(vault or self.vault, "sync", error)
        self.fail("the source did not raise")

    def write_older(self, line, count, vault=None, function="water", folder="<path>", issue_url=None, detail=None):
        """A crash record as an older Compass wrote it: named by its line."""
        signature = f"KeyError at bed.py:{line}"
        fingerprint = hashlib.sha1(f"sync|{signature}".lower().encode("utf-8")).hexdigest()[:8]
        write_record(vault or self.vault, {
            "fingerprint": fingerprint, "command": "sync", "signature": signature,
            "detail": detail or (
                "Traceback (most recent call last):\n"
                f'  File "<plugin>/cli/maincli.py", line 251, in main\n    return dispatch(command, rest)\n'
                f'  File "{folder}", line {line}, in {function}\n'
                "    raise KeyError('plum')\nKeyError: 'plum'\n"),
            "version": None, "count": count, "first_seen": "2026-12-01", "last_seen": "2026-12-02",
            "filed": issue_url is not None, "issue_url": issue_url})
        return fingerprint

    def test_a_crash_keeps_its_name_when_its_line_moves(self):
        """Adversarial where: an edit above the crash gives it a new name and a
        second issue. Another function, file or error type is another bug."""
        moved = "import os\n\n\n" + WATER
        first = self.record_crash()
        self.assertEqual(self.load_one()["signature"], "KeyError at bed.py in water")
        rows = {
            "the line moved": ({"source": moved}, True),
            "another message": ({"source": WATER.replace("plum", "pear")}, True),
            "another function": ({"source": WATER.replace("water", "prune"), "function": "prune"}, False),
            "another error type": ({"source": WATER.replace("KeyError", "IndexError")}, False),
            "another file": ({"file": "shed.py"}, False),
        }
        for name, (crash, same) in rows.items():
            with self.subTest(name):
                self.assertEqual(self.record_crash(**crash) == first, same)
        counts = {record["fingerprint"]: record["count"] for record in self.load()[0]}
        self.assertEqual(counts.pop(first), 3)
        self.assertEqual(list(counts.values()), [1, 1, 1])

    def test_an_older_record_takes_the_new_name_and_keeps_its_history(self):
        """Adversarial where: the crash starts again at one under its new name,
        and the issue that was filed for it is filed a second time."""
        address = "https://example.invalid/issues/7"
        chained = ('Traceback (most recent call last):\n  File "<path>", line 9, in prune\nIndexError: 4\n\n'
                   "During handling of the above exception, another exception occurred:\n\n"
                   'Traceback (most recent call last):\n  File "<path>", line 2, in water\nKeyError: \'plum\'\n')
        rows = {
            "a file outside the plugin": {},
            "a file of the plugin": {"folder": "<plugin>/cli/bed.py"},
            "a crash while handling another": {"detail": chained},
        }
        for number, (name, more) in enumerate(rows.items()):
            with self.subTest(name):
                vault = self.make_vault(f"plot-{number}")
                older = self.write_older(2, 6, vault=vault, issue_url=address, **more)
                self.assertEqual(self.load_one(vault)["count"], 6)
                fingerprint = self.record_crash("import os\n" + WATER, vault=vault)
                self.assertNotEqual(fingerprint, older)
                record = self.load_one(vault)
                self.assertEqual(record["fingerprint"], fingerprint)
                self.assertEqual(record["was"], older)
                self.assertEqual((record["count"], record["first_seen"]), (7, "2026-12-01"))
                self.assertEqual((record["filed"], record["issue_url"]), (True, address))
                self.assertEqual(bug_files(vault, ".json"), [record_file(vault, fingerprint)])

    def test_several_records_of_one_crash_become_one_with_every_report_counted(self):
        """Adversarial where: the second older record is renamed over the
        first, or over a record that has the new name already."""
        address = "https://example.invalid/issues/7"
        with self.subTest("two older names"):
            vault = self.make_vault("plot-1")
            self.write_older(2, 3, vault=vault, issue_url=address)
            self.write_older(5, 4, vault=vault)
            self.record_crash(vault=vault)
            record = self.load_one(vault)
            self.assertEqual((record["count"], record["filed"], record["issue_url"]), (8, True, address))
        with self.subTest("an older name beside the new one"):
            vault = self.make_vault("plot-2")
            self.record_crash(vault=vault)
            self.write_older(5, 4, vault=vault, issue_url=address)
            self.record_crash(vault=vault)
            record = self.load_one(vault)
            self.assertEqual((record["count"], record["filed"], record["issue_url"]), (6, True, address))

    def test_an_older_record_of_another_function_is_left_alone(self):
        """Adversarial where: the older record is looked up by the line of the
        new crash, which now holds another function, and two bugs are joined."""
        self.write_older(2, 6, function="prune")
        fingerprint = self.record_crash()
        counts = {record["fingerprint"]: record["count"] for record in self.load()[0]}
        self.assertEqual(counts.pop(fingerprint), 1)
        self.assertEqual(list(counts.values()), [6])


if __name__ == "__main__":
    unittest.main()
