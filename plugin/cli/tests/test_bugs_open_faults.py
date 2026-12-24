"""Tests for faults of the bug store and of the road to GitHub that need a
rare state: input typed ahead, a removed worktree, an older name, a file that
stays or cannot be opened, and text that GitHub or a terminal does not take.
"""

import json
import os
import subprocess
import sys
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI))
sys.path.insert(0, str(CLI / "tests"))

import bugs  # noqa: E402
from commands import file_bugs  # noqa: E402
from test_bugs_public_path import ISSUES, GhStandIn, write_text  # noqa: E402
from test_bugs_report_road import GUARD_HOOK_SECONDS, RoadFixture  # noqa: E402

# Runs `file-bugs --apply` in a console without a window. `yes` is typed twice
# while the first search still runs, and `no` twice after the questions show.
CONSOLE_CHILD = textwrap.dedent("""
    import ctypes, json, os, sys, threading, time
    from ctypes import wintypes
    sys.path.insert(0, sys.argv[1])
    result = open(sys.argv[2], "w", encoding="utf-8")
    sys.stdout = sys.stderr = open(sys.argv[2] + ".screen", "w", encoding="utf-8")
    sys.stdin = open("CONIN$", "r", encoding="utf-8")
    kernel = ctypes.windll.kernel32
    kernel.CreateFileW.restype = wintypes.HANDLE
    console = wintypes.HANDLE(kernel.CreateFileW("CONIN$", 0xC0000000, 3, None, 3, 0, None))

    class Record(ctypes.Structure):
        _fields_ = [("type", wintypes.WORD), ("down", wintypes.BOOL), ("repeat", wintypes.WORD),
                    ("key", wintypes.WORD), ("scan", wintypes.WORD), ("char", wintypes.WCHAR),
                    ("state", wintypes.DWORD)]

    def type_line(word):
        for char in word + "\\r":
            for down in (1, 0):
                record = Record(1, down, 1, 13 if char == "\\r" else 0, 0, char, 0)
                kernel.WriteConsoleInputW(console, ctypes.byref(record), 1, ctypes.byref(wintypes.DWORD()))

    posted = []

    def gh(args):
        if args[1] == "create":
            posted.append(args[args.index("--title") + 1])
            return 0, "https://example.invalid/issues/1", ""
        time.sleep(1.5)
        return 0, "[]", ""

    import maincli
    from commands import file_bugs
    file_bugs._gh = gh
    for delay, word in ((0.3, "yes"), (0.4, "yes"), (3, "no"), (6, "no")):
        timer = threading.Timer(delay, type_line, [word])
        timer.daemon = True
        timer.start()
    maincli.main(["file-bugs", "--apply"])
    json.dump(posted, result)
    result.close()
    os._exit(0)
""")


class PublicPostFaults(RoadFixture):
    @unittest.skipUnless(sys.platform == "win32", "types into a Windows console")
    def test_a_yes_typed_before_the_question_posts_nothing(self):
        """Adversarial where: a second `yes` waits in the terminal's input and
        answers a question the person has not seen."""
        self.switch_on()
        for word in ("plum", "pear"):
            bugs.capture(self.vault, "sync", word, word)
        script = write_text(self.tmp / "child.py", CONSOLE_CHILD)
        result = self.tmp / "posted.json"
        subprocess.run([sys.executable, str(script), str(CLI), str(result)], cwd=self.vault.parent, check=True,
                       timeout=60, creationflags=subprocess.CREATE_NO_WINDOW,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertEqual(json.loads(result.read_text(encoding="utf-8")), [])

    def test_a_switch_set_in_a_linked_worktree_outlives_the_worktree(self):
        """Adversarial where: the switch names the worktree's vault, reads as
        off once the worktree is removed, and the next post asks nobody."""
        tree = self.tmp / "orchard-tree"
        run = ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false"]
        with mock.patch.dict(os.environ, {"PATH": self.real_path}):
            for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "first"],
                         ["worktree", "add", "-q", "--detach", str(tree)]):
                subprocess.run([*run, *args], cwd=self.vault.parent, check=True, capture_output=True, timeout=60)
            os.environ["CLAUDE_PROJECT_DIR"] = str(tree)
            os.chdir(tree)
            code, _out, err, _stdin = self.run_compass("capture-bug", "--developer", "on", typed="yes\n")
            self.assertEqual(code, 0, err)
            os.environ["CLAUDE_PROJECT_DIR"] = str(self.vault.parent)
            os.chdir(self.vault.parent)
            subprocess.run([*run, "worktree", "remove", "--force", str(tree)], check=True, capture_output=True,
                           timeout=60)
        bugs.capture(self.vault, "sync", "A", "A")
        gh = self.use_gh()
        self.run_compass("file-bugs", "--apply", typed="", terminal=False)
        self.assertEqual(gh.created, [])

    def setUp(self):
        self.real_path = os.environ["PATH"]
        super().setUp()

    def test_an_issue_under_the_older_name_of_a_crash_is_found(self):
        """Adversarial where: another project posted the crash under the name
        by line, the search asks for the new name only, and it is posted twice."""
        older = self.write_older(3)
        self.record_crash()
        gh = GhStandIn(issues=[{"url": f"{ISSUES}4", "state": "OPEN",
                                "title": f"[compass-bug {older.stem}] sync: KeyError at bed.py:7"}])
        with mock.patch.object(file_bugs, "_gh", gh):
            self.run_compass("file-bugs", "--apply")
        self.assertEqual(gh.created, [])

    def test_a_null_character_in_one_report_does_not_stop_the_queue(self):
        """Adversarial where: no process takes a null character as an argument,
        so `gh` is never started, the command crashes at the same bug on every
        run and the bugs after it are never posted."""
        for word in ("plum", "pear"):
            bugs.capture(self.vault, "sync", word, f"{word}\x00row")
        fine = bugs.capture(self.vault, "sync", "fig", "fig")
        real = subprocess.run
        answer = "import sys; print('[]' if 'list' in sys.argv else 'https://example.invalid/issues/1')"

        def run(command, **more):
            return real([sys.executable, "-c", answer, *command[1:]], **more)

        with mock.patch.object(file_bugs.subprocess, "run", run):
            _code, _out, err, _stdin = self.run_compass("file-bugs", "--apply")
        self.assertNotIn("embedded null character", err)
        self.assertTrue(self.filed()[fine])

    def test_a_letter_with_no_picture_is_written_as_its_escape(self):
        """Adversarial where: Python calls a filler letter, a blank Braille
        cell or a variation selector printable, a terminal shows nothing, and
        hidden text is posted that the person never saw."""
        for char in "\u3164\u115f\uffa0\u2800\u034f\U000e0141":
            with self.subTest(ascii(char)):
                self.assertEqual(file_bugs._visible(f"plum{char}row"), f"plum{ascii(char)[1:-1]}row")

    def test_a_title_fits_the_limit_of_github(self):
        """Adversarial where: a whole command line in `--command` makes a title
        over 256 characters, and the post fails on every run."""
        bugs.capture(self.vault, "compass review " + "plum " * 50, "A", "A")
        self.assertLessEqual(len(file_bugs._issue_title(bugs.load_all(self.vault)[0])), 256)


class StoreFaults(RoadFixture):
    def test_reports_added_to_an_older_file_that_stayed_are_counted(self):
        """Adversarial where: the older file could not be removed, an older
        Compass adds reports and an issue to it, and the next crash deletes the
        file with both in it."""
        older = self.write_older(6)
        real = Path.unlink

        def refuse(path, *args, **kwargs):
            if path == older:
                raise PermissionError(13, "in use")
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", refuse):
            self.record_crash()
        record = json.loads(older.read_text(encoding="utf-8"))
        older.write_text(json.dumps({**record, "count": 11, "filed": True, "issue_url": f"{ISSUES}9"}),
                         encoding="utf-8")
        self.record_crash()
        record = self.load_one()
        self.assertEqual((record["count"], record["issue_url"]), (13, f"{ISSUES}9"))

    def test_records_that_cannot_be_opened_do_not_hold_a_crash_back(self):
        """Adversarial where: each refused record is tried for a second, so
        sixteen of them hold the message of a crash past the hook's limit. A
        folder stands in for a refused file."""
        for number in range(16):
            (self.vault / "tmp" / "compass-bugs" / f"{number:08x}.json").mkdir(parents=True)
        begin = time.monotonic()
        self.record_crash()
        self.assertLess(time.monotonic() - begin, GUARD_HOOK_SECONDS)


if __name__ == "__main__":
    unittest.main()
