"""Tests for the parts of the bug road that work only in a rare state.

Adversarial themes: a developer switch that cannot be read and so lets a post
through unasked, an answer that waits in the terminal before the question, an
open issue hidden behind a closed one, an issue whose address no record holds,
a crash that waits for each of many refused records, and an older record's
reports that are lost or counted twice when its file outlives the join.

Where two guards of the code cover the same fault, each has a test that the
other one does not pass. Time in the store is a clock of the test, so no test
here waits for a limit.
"""

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI))
sys.path.insert(0, str(CLI / "tests"))

import bugs  # noqa: E402
import bugswitch  # noqa: E402
from commands import file_bugs  # noqa: E402
from test_bugs_public_path import ISSUES, Typed, write_text  # noqa: E402
from test_bugs_report_road import GUARD_HOOK_SECONDS, RoadFixture  # noqa: E402

GIT = ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false"]
WINDOWS = sys.platform == "win32"


class ConsentTests(RoadFixture):
    def setUp(self):
        self.real_path = os.environ["PATH"]
        super().setUp()

    def test_only_a_machine_with_no_switch_posts_unasked(self):
        """Adversarial where: a switch file that is there and cannot be used,
        or a Compass home that cannot be reached, reads as no switch, and the
        issue goes out with no question. There is no terminal here."""
        def write_switch(text):
            return lambda: write_text(self.switch_file, text) and None

        def put_a_folder():
            self.switch_file.mkdir(parents=True)

        rows = {
            "no switch file": (lambda: None, 1),
            "no Compass home folder": (lambda: self.move_home(self.tmp / "nothing" / "home"), 1),
            "an empty file": (write_switch(""), 0),
            "a relative vault": (write_switch('{"vault": ".compass"}'), 0),
            "a vault that is gone": (write_switch(json.dumps({"vault": str(self.tmp / "gone" / ".compass")})), 0),
            "a folder in the file's place": (put_a_folder, 0),
            "a home that links to a folder that is gone": (self.link_the_home_to_nothing, 0),
        }
        if WINDOWS:
            rows["a home on a missing drive"] = (lambda: self.move_home(f"{self.find_free_drive()}:/home"), 0)
            rows["a home on a share out of reach"] = (self.lose_the_share, 0)
        for number, (name, (prepare, posts)) in enumerate(rows.items()):
            with self.subTest(name):
                self.home = self.tmp / f"home-{number}"
                self.home.mkdir()
                self.move_home(self.home)
                word = f"row {number}"
                fingerprint = bugs.capture(self.vault, "sync", word, word)
                gh = self.use_gh()
                with prepare() or contextlib.nullcontext():
                    code, _out, err, _stdin = self.run_compass("file-bugs", "--apply", typed="yes\n", terminal=False)
                self.assertEqual(len(gh.created), posts)
                self.assertEqual(code, 0 if posts else 1)
                if not posts:
                    self.assertIn("terminal", err)
                bugs.mark_filed(self.vault, fingerprint, "")

    def move_home(self, home):
        os.environ["COMPASS_HOME"] = str(home)

    def link_the_home_to_nothing(self):
        gone, link = self.tmp / "gone-home", self.tmp / "linked-home"
        gone.mkdir()
        if WINDOWS:
            import _winapi

            _winapi.CreateJunction(str(gone), str(link))
        else:
            link.symlink_to(gone)
        gone.rename(self.tmp / "moved-home")
        self.move_home(link)

    def find_free_drive(self):
        return next(letter for letter in "QRSTUVWXYZPONMLKJIHGFED" if not os.path.exists(f"{letter}:/"))

    def lose_the_share(self):
        """Point the home at a share. Under the patch this gives, every look at
        a file there fails as Windows fails it when the network name is not
        found."""
        share = "\\\\shedserver\\garden"
        self.move_home(share + "\\home")

        def refuse(real):
            def look(path, *args, **kwargs):
                if str(path).replace("/", "\\").startswith(share):
                    raise FileNotFoundError(2, "The network name cannot be found", str(path), 67)
                return real(path, *args, **kwargs)
            return look

        return mock.patch.multiple(os, stat=refuse(os.stat), lstat=refuse(os.lstat))

    def test_the_switch_set_in_a_linked_worktree_names_the_main_checkouts_vault(self):
        """Adversarial where: the switch names the worktree's vault, so it is
        off once the worktree is removed."""
        tree = self.tmp / "orchard-tree"
        with mock.patch.dict(os.environ, {"PATH": self.real_path}):
            for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "first"],
                         ["worktree", "add", "-q", "--detach", str(tree)]):
                subprocess.run([*GIT, *args], cwd=self.vault.parent, check=True, capture_output=True, timeout=60)
        self.enter(tree)
        code, _out, err, stdin = self.run_compass("capture-bug", "--developer", "on", typed="yes\n")
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.samefile(bugswitch.developer_vault(), self.vault))
        self.assertNotIn(str(tree), stdin.shown[0])

    def test_a_switch_file_that_cannot_be_changed_is_named_and_is_no_bug(self):
        """Adversarial where: the refusal of the system ends in a crash, which
        is recorded as a fault of Compass. A folder is in the file's place."""
        self.switch_file.mkdir(parents=True)
        for word in ("on", "off"):
            with self.subTest(word):
                code, out, err, _stdin = self.run_compass("capture-bug", "--developer", word, typed="yes\n")
                self.assertEqual(code, 1)
                self.assertIn(str(self.switch_file), err)
                self.assertNotIn(f"developer switch {word}\n", out)
                self.assertEqual(bugs.load_all(self.vault), [])

    def test_an_answer_is_not_read_when_the_waiting_input_cannot_be_emptied(self):
        """Adversarial where: the console cannot be opened or the terminal
        refuses to drop its input, and a `yes` from before the question is
        taken for the answer."""
        with tempfile.TemporaryFile(dir=self.tmp) as plain_file:
            typed = Typed("yes\n", True, lambda: "")
            typed.fileno = plain_file.fileno
            real = os.open

            def refuse_console(path, *args, **kwargs):
                if str(path).upper().startswith("CONIN$"):
                    raise OSError(22, "no console")
                return real(path, *args, **kwargs)

            with mock.patch.object(sys, "stdin", typed), mock.patch.object(os, "open", refuse_console), \
                    mock.patch.object(sys, "stdout"):
                self.assertIsNone(bugswitch.ask("post it? "))


class IssueTests(RoadFixture):
    def test_an_open_issue_under_an_older_name_wins_over_a_closed_one(self):
        """Adversarial where: the search stops at the first name that has an
        issue, and an open one under the next name is not seen."""
        older = self.write_older(3)
        fingerprint = self.record_crash()
        gh = self.use_gh(issues=[
            {"url": f"{ISSUES}8", "state": "CLOSED", "title": f"[compass-bug {fingerprint}] sync: KeyError"},
            {"url": f"{ISSUES}4", "state": "OPEN", "title": f"[compass-bug {older.stem}] sync: KeyError"}])
        self.run_compass("file-bugs", "--apply")
        self.assertEqual(gh.created, [])
        self.assertEqual(self.load_one()["issue_url"], f"{ISSUES}4")

    def test_an_issue_that_no_record_can_hold_is_named_and_the_queue_goes_on(self):
        """Adversarial where: the record cannot be opened after the post, so
        the address of a public issue is lost without a word, or the bugs after
        it are not posted."""
        first, second = sorted(bugs.capture(self.vault, "sync", word, word) for word in ("plum", "pear"))
        gh = self.use_gh()
        real = Path.read_bytes

        def refuse(path):
            if path.stem == first and gh.created:
                raise PermissionError(13, "in use")
            return real(path)

        with mock.patch.object(Path, "read_bytes", refuse):
            code, _out, err, _stdin = self.run_compass("file-bugs", "--apply")
        self.assertEqual(code, 1)
        self.assertIn(f"{ISSUES}101", err)
        self.assertEqual(self.filed(), {first: False, second: True})

    def test_the_version_stays_in_a_code_span(self):
        """Adversarial where: the version is read from a file anyone can write,
        and a name in it is a live mention on a public page."""
        for version in ("@someone", "7.8.9`@someone"):
            with self.subTest(version):
                fingerprint = bugs.capture(self.vault, "sync", version, "gone", version=version)
                gh = self.use_gh()
                self.run_compass("file-bugs", "--apply")
                bugs.mark_filed(self.vault, fingerprint, "")
                line = next(line for line in gh.created[0][1].split("\n") if "compass version" in line)
                self.assertRegex(line, r"\A- compass version: `[^`]*@someone[^`]*`\Z")


    def test_an_issue_fits_on_a_windows_command_line(self):
        """Adversarial where: a whole file in `--command`, or a report of
        quotes that are each written as two characters, makes a call that
        Windows refuses on every run."""
        bugs.capture(self.vault, "plum " * 8_000, "gone", '"' * 8_000)
        gh = self.use_gh()
        self.run_compass("file-bugs", "--apply")
        self.assertLess(len(subprocess.list2cmdline(gh.created[0])), 32_000)


class Clock:
    """The `time` of the store: it moves only when the store sleeps or a test
    moves it."""

    time_ns = staticmethod(time.time_ns)

    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class CrashTimeTests(RoadFixture):
    def record_on_clock(self, read):
        """The seconds one crash takes when `read(clock, real, path)` stands in
        for each read of a file."""
        clock, real = Clock(), Path.read_bytes
        with mock.patch.object(bugs, "time", clock), \
                mock.patch.object(Path, "read_bytes", lambda path: read(clock, real, path)):
            begin = clock.now
            self.record_crash()
            return clock.now - begin

    def write_plain(self, number):
        for index in range(number):
            write_text(self.vault / "tmp" / "compass-bugs" / f"{index:08x}.json", '{"count": 1}')

    def test_refused_records_share_one_wait(self):
        """Adversarial where: each refused record is tried for a second of its
        own. Four of them stay below the limit of the whole search, which would
        hide that."""
        self.write_plain(4)

        def refuse(clock, real, path):
            if path.stem.startswith("0000"):
                raise PermissionError(13, "in use")
            return real(path)

        seconds = self.record_on_clock(refuse)
        self.assertGreater(seconds, 0)
        self.assertLess(seconds, 2)

    def test_slow_records_end_the_search_and_the_next_crash_goes_on(self):
        """Adversarial where: many records that open slowly, with none refused,
        hold a crash past the hook's limit, or the older record that was not
        reached is never counted."""
        self.write_plain(2 * GUARD_HOOK_SECONDS)
        older = self.write_older(6)
        self.assertGreater(older.stem, f"{2 * GUARD_HOOK_SECONDS:08x}")

        def slow(clock, real, path):
            clock.now += 1
            return real(path)

        self.assertLess(self.record_on_clock(slow), GUARD_HOOK_SECONDS)
        self.assertTrue(older.exists())
        fingerprint = self.record_crash()
        counts = {record["fingerprint"]: record["count"] for record in bugs.load_all(self.vault)}
        self.assertEqual(counts[fingerprint], 8)


class OlderFileTests(RoadFixture):
    def refuse(self, name, older):
        """A patch under which `Path.<name>` of the file `older` is refused."""
        real = getattr(Path, name)

        def call(path, *args, **kwargs):
            if path == older:
                raise PermissionError(13, "in use")
            return real(path, *args, **kwargs)

        return mock.patch.object(Path, name, call)

    def miss_a_read(self, older):
        with self.refuse("unlink", older):
            self.record_crash()
        with self.refuse("read_bytes", older):
            self.record_crash()
        return 6 + 2

    def report_during_the_join(self, older):
        real, added = os.replace, []

        def replace(source, target, *args, **kwargs):
            real(source, target, *args, **kwargs)
            if not added:
                added.append(1)
                self.write_older(7)

        with mock.patch.object(os, "replace", replace):
            self.record_crash()
        self.assertEqual(added, [1])
        return 7 + 1

    def begin_anew(self, older):
        with self.refuse("unlink", older):
            self.record_crash()
        self.write_older(8, first_seen="2026-12-20")
        return 6 + 1 + 8

    def test_each_report_in_an_older_file_that_stays_is_counted_once(self):
        """Adversarial where: the count already taken from the file is
        forgotten, taken for the count of another file, or stands for reports
        that came after it."""
        rows = {
            "one crash cannot read the file": self.miss_a_read,
            "a report comes while the file is joined": self.report_during_the_join,
            "a new file has the name of the counted one": self.begin_anew,
        }
        for number, (name, happen) in enumerate(rows.items()):
            with self.subTest(name):
                self.vault = self.make_project(f"plot-{number}")
                older = self.write_older(6)
                reports = happen(older)
                self.record_crash()
                self.assertEqual(self.load_one()["count"], reports + 1)
                self.assertFalse(older.exists())


class OddTextTests(RoadFixture):
    def test_a_record_nested_too_deep_is_set_aside(self):
        """Adversarial where: the error of a record nested too deep is not the
        one of a broken record, and its bug can never be recorded again."""
        fingerprint = bugs.capture(self.vault, "sync", "A", "A")
        path = self.vault / "tmp" / "compass-bugs" / f"{fingerprint}.json"
        content = '{"count": 3, "detail": ' + "[" * 200_000
        path.write_text(content, encoding="utf-8")
        self.assertEqual(bugs.capture(self.vault, "sync", "A", "A"), fingerprint)
        self.assertEqual(self.load_one()["count"], 1)
        kept = list(path.parent.glob("*.unreadable"))
        self.assertEqual([one.read_text(encoding="utf-8") for one in kept], [content])

    def test_a_long_run_of_separators_is_cleaned_in_linear_time(self):
        """Adversarial where: the search for a path starts again at each of the
        separators, so 40,000 of them hold a report for ten seconds."""
        begin = time.monotonic()
        for separator in ("\\", "/"):
            bugs.scrub(separator * 40_000, plugin_root="/srv/orchard/plugin", home="/srv/plum")
        self.assertLess(time.monotonic() - begin, 3)


if __name__ == "__main__":
    unittest.main()
