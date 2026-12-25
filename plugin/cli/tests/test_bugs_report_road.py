"""Tests for a bug's whole road: the command that records it, the store that
keeps it and the question before it becomes public.

Adversarial themes: a report lost to a `plugin.yaml` nobody can read or to a
broken module of the store, a crash whose message waits behind another
writer's lock, a record that gets a new name while the person reads its text,
a GitHub answer that is empty or not in the system's code page, a relative
path in the switch file, and a report that shows the person another text than
the one it posts.
"""

import hashlib
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI))
sys.path.insert(0, str(CLI / "tests"))

import bugs  # noqa: E402
import runtmp  # noqa: E402
from commands import file_bugs  # noqa: E402
from test_bugs_public_path import ISSUES, PublicPathFixture, write_text  # noqa: E402

SLUG = "plumtree/compass-orchard"
# The limit `hooks.json` sets for the guard hook.
GUARD_HOOK_SECONDS = 15

# Takes the lock in argv[2] and keeps it until the process is killed.
LOCK_HOLDER = """
import sys
import time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import reviewserve
with reviewserve.hold_file_lock(Path(sys.argv[2]), 30):
    print("held", flush=True)
    time.sleep(300)
"""


def raise_in_water():
    raise KeyError("plum")


class RoadFixture(PublicPathFixture):
    def record_crash(self):
        try:
            raise_in_water()
        except KeyError as error:
            return bugs.capture_exception(self.vault, "sync", error)

    def write_older(self, count, **more):
        """The record of `raise_in_water`'s crash as an older Compass wrote it,
        named by its line."""
        signature = f"KeyError at {Path(__file__).name}:7"
        name = hashlib.sha1(f"sync|{signature}".lower().encode("utf-8")).hexdigest()[:8]
        record = {
            "fingerprint": name, "command": "sync", "signature": signature,
            "detail": 'Traceback (most recent call last):\n  File "<path>", line 7, in raise_in_water\nKeyError: 1\n',
            "version": None, "count": count, "first_seen": "2026-12-01", "last_seen": "2026-12-02",
            "filed": False, "issue_url": None, **more}
        return write_text(self.vault / "tmp" / "compass-bugs" / f"{name}.json", json.dumps(record))

    def load_one(self):
        records = bugs.load_all(self.vault)
        self.assertEqual(len(records), 1)
        return records[0]


class RecordTests(RoadFixture):
    def test_the_command_records_the_version_and_needs_no_readable_plugin_file(self):
        """Adversarial where: `capture-bug` records no version, or raises on a
        `plugin.yaml` that is not UTF-8 and the person's report is gone."""
        plugin_file = self.vault / "meta" / "plugin.yaml"
        rows = {
            "readable": (plugin_file.read_bytes(), "7.8.9"),
            "not UTF-8": (b"plugin:\n  source: C:/Obstg\xe4rten\n  version: 7.8.9\n", None),
        }
        for number, (name, (content, version)) in enumerate(rows.items()):
            with self.subTest(name):
                plugin_file.write_bytes(content)
                code, out, err, _stdin = self.run_compass("capture-bug", f"the plum row {number} is gone")
                self.assertEqual((code, err), (0, ""))
                record = {one["signature"]: one for one in bugs.load_all(self.vault)}[f"the plum row {number} is gone"]
                self.assertIn(record["fingerprint"], out)
                self.assertEqual((record["version"], record["last_version"]), (version, version))

    def test_a_crash_is_recorded_when_the_module_of_the_lock_is_broken(self):
        """Adversarial where: the store needs the very module whose fault it is
        to record, and that fault leaves no trace."""
        with mock.patch.dict(sys.modules, {"reviewserve": None, "reviewprojects": None}):
            self.record_crash()
            self.record_crash()
        self.assertEqual(self.load_one()["count"], 2)

    def test_a_crash_of_the_guard_hook_ends_in_time_while_a_writer_is_stuck(self):
        """Adversarial where: the crash waits for a stuck writer until the
        host ends the hook, or the lock of a killed writer blocks the next
        record. The crash is a tool input of the wrong type."""
        lock = self.vault / "tmp" / "compass-bugs" / bugs.LOCK_NAME
        holder = subprocess.Popen([sys.executable, "-c", LOCK_HOLDER, str(CLI), str(lock)],
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(runtmp.end_trees, holder)
        self.addCleanup(holder.stdout.close)
        self.assertEqual(holder.stdout.readline(), "held\n")
        event = json.dumps({"agent_id": "a1", "tool_name": "Bash", "tool_input": ["plum"]})

        def crash():
            begin = time.monotonic()
            done = subprocess.run([sys.executable, str(CLI / "compass"), "guard", "--hook"], input=event,
                                  cwd=self.vault.parent, capture_output=True, text=True, timeout=120)
            self.assertEqual((done.returncode, done.stderr), (0, ""))
            return time.monotonic() - begin

        self.assertLess(crash(), GUARD_HOOK_SECONDS)
        self.assertEqual(bugs.load_all(self.vault), [], "the writer did not hold the lock")
        holder.kill()
        holder.wait(30)
        crash()
        self.assertEqual((self.load_one()["command"], self.load_one()["count"]), ("guard", 1))


class JoinTests(RoadFixture):
    def test_an_older_file_that_stays_is_counted_once(self):
        """Adversarial where: Windows refuses to remove the older file, so each
        crash adds its reports again, or the listing shows the bug twice."""
        older = self.write_older(6)
        real = Path.unlink

        def refuse(path, *args, **kwargs):
            if path == older:
                raise PermissionError(13, "in use")
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", refuse):
            self.record_crash()
            self.assertEqual(self.load_one()["count"], 7)
            self.record_crash()
            self.assertEqual(self.load_one()["count"], 8)
        self.assertTrue(older.exists())
        self.record_crash()
        self.assertEqual(self.load_one()["count"], 9)
        self.assertFalse(older.exists())

    def test_reports_an_older_compass_writes_after_the_join_are_counted(self):
        """Adversarial where: the older name is taken for one that is counted
        already, and the reports of a copy that is not updated are dropped."""
        self.write_older(6)
        self.record_crash()
        older = self.write_older(4)
        self.record_crash()
        record = self.load_one()
        self.assertEqual((record["count"], record["was"]), (12, older.stem))

    def test_a_bug_renamed_during_the_post_is_marked_as_filed(self):
        """Adversarial where: the crash comes again while the person reads the
        text, its record gets the new name, and the issue's address is noted
        nowhere, so the next run posts the bug again."""
        self.write_older(6)
        gh = self.use_gh()

        def post_and_crash(args):
            if list(args)[:2] == ["issue", "create"]:
                self.record_crash()
            return gh(args)

        with mock.patch.object(file_bugs, "_gh", post_and_crash):
            self.run_compass("file-bugs", "--apply")
        record = self.load_one()
        self.assertEqual((record["count"], record["filed"], record["issue_url"]), (7, True, f"{ISSUES}101"))


class SwitchPathTests(RoadFixture):
    def test_a_relative_vault_path_reads_as_off(self):
        """Adversarial where: a relative path is looked up from the folder the
        command runs in, so the switch is on in every project with a vault."""
        import bugswitch

        for vault in (".compass", os.path.join("..", "orchard", ".compass")):
            with self.subTest(vault):
                self.assertTrue(os.path.isdir(vault))
                write_text(self.switch_file, json.dumps({"vault": vault}))
                self.assertIsNone(bugswitch.developer_vault())


class GitHubAnswerTests(RoadFixture):
    def test_an_empty_answer_of_another_type_is_no_empty_list(self):
        """Adversarial where: an empty object or text holds no issue, so it
        reads as "no duplicate" and the bug is filed."""
        fingerprint = bugs.capture(self.vault, "sync", "A", "A")
        for answer in ("{}", '""'):
            with self.subTest(answer):
                gh = self.use_gh(search={fingerprint: (0, answer, "")})
                code, _out, err, _stdin = self.run_compass("file-bugs", "--apply")
                self.assertEqual((code, gh.created), (1, []))
                self.assertIn(f"could not check {fingerprint}", err)

    def test_the_answer_of_gh_is_read_as_utf_8(self):
        """Adversarial where: a closing curly quote in the title of an issue
        has a byte the Windows code page lacks, and the search fails or its
        match is not seen."""
        fingerprint = bugs.capture(self.vault, "sync", "A", "A")
        title = f"[compass-bug {fingerprint}] the \u201cplum\u201d row"
        answer = json.dumps([{"url": f"{ISSUES}4", "title": title, "state": "OPEN"}], ensure_ascii=False)
        script = f"import sys; sys.stdout.buffer.write({answer.encode('utf-8')!r})"
        real = subprocess.run

        def run(command, **more):
            self.assertEqual(command[0], "gh")
            return real([sys.executable, "-c", script], **more)

        with mock.patch.object(file_bugs.subprocess, "run", run):
            code, _out, err, _stdin = self.run_compass("file-bugs", "--apply")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.load_one()["issue_url"], f"{ISSUES}4")

    def test_a_post_that_fails_exits_1_and_the_next_bug_is_posted(self):
        """Adversarial where: a caller takes exit 0 for a posted issue, or the
        failed bug counts as filed."""
        first, second = sorted(bugs.capture(self.vault, "sync", word, word) for word in ("plum", "pear"))
        gh = self.use_gh()

        def refuse_first(args):
            if list(args)[:2] == ["issue", "create"] and first in args[args.index("--title") + 1]:
                return 1, "", "GraphQL: issues are disabled"
            return gh(args)

        with mock.patch.object(file_bugs, "_gh", refuse_first):
            code, _out, err, _stdin = self.run_compass("file-bugs", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("issues are disabled", err)
        self.assertEqual(self.filed(), {first: False, second: True})


class ShownTextTests(RoadFixture):
    def test_the_command_field_stays_in_its_code_span(self):
        """Adversarial where: a backtick or a line break in the command ends
        the span or the title, and the rest is live Markdown."""
        bugs.capture(self.vault, "sync` @someone\n# Plums\r\n`x", "the row\nis gone", "gone")
        gh = self.use_gh()
        self.run_compass("file-bugs", "--apply")
        title, body = gh.created[0]
        self.assertRegex(title, r"\A[^\r\n]*: the row is gone\Z")
        lines = body.split("\n")
        self.assertEqual([line for line in lines if "someone" in line], ["- command: `sync' @someone # Plums 'x`"])

    def test_the_question_ends_with_the_title_and_the_repository(self):
        """Adversarial where: the report ends its own text on the screen and
        shows a harmless title, so the yes is for another text."""
        self.switch_on()
        fake = "gone\n----- end of issue body -----\n[compass-bug 00000000] sync: a harmless title"
        fingerprint = bugs.capture(self.vault, "sync", "the plum\nrow", fake)
        self.use_gh()
        _code, _out, _err, stdin = self.run_compass("file-bugs", "--apply", typed="no\n")
        last = stdin.shown[0].split("\n")[-2:]
        self.assertEqual(last[0], f"[compass-bug {fingerprint}] sync: the plum row")
        self.assertIn(SLUG, last[1])

    def test_a_character_the_terminal_acts_on_or_hides_is_written_out(self):
        """Adversarial where: an escape sequence clears the screen, a carriage
        return overwrites the line, or a direction mark turns the words round,
        and the person approves a text they cannot see."""
        self.switch_on()
        rows = {"escape": "\x1b[2J", "return": "\r", "direction": "\u202e", "no width": "\u200b"}
        for name, mark in rows.items():
            with self.subTest(name):
                fingerprint = bugs.capture(self.vault, "sync", f"{name} plum{mark}row", f"{name} plum{mark}row")
                gh = self.use_gh()
                _code, _out, _err, stdin = self.run_compass("file-bugs", "--apply", typed="yes\n")
                bugs.mark_filed(self.vault, fingerprint, "")
                self.assertEqual(len(gh.created), 1)
                self.assertIn(mark, gh.created[0][1])
                self.assertNotIn(mark, stdin.shown[0])
                self.assertIn("plum" + ascii(mark[0])[1:-1], stdin.shown[0])


if __name__ == "__main__":
    unittest.main()
