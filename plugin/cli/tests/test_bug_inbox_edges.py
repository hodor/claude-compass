"""Tests for the edges of the inbox and of the developer switch: the ledger that
keeps each report counted once, the text edits of the person's settings, and
what happens between two file operations.

Adversarial themes: reports of a linked worktree, of an emptied folder or of a
copy that was refused, counted twice or lost; a state that stays with a bug's
older name; a sentence that is listed as a crash; two switch commands that run
at the same moment, or one that is ended in the middle, and leave a setting
nobody undoes; and a crash whose message waits for a drive that is away.
"""

import concurrent.futures
import contextlib
import io
import itertools
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI))
sys.path.insert(0, str(CLI / "tests"))

import buginbox  # noqa: E402
import bugs  # noqa: E402
import bugswitch  # noqa: E402
import maincli  # noqa: E402
import reviewprojects  # noqa: E402
import test_bug_inbox  # noqa: E402
from test_bug_inbox import FAULT, GIT, LIMIT_SECONDS, SENTENCE, SIDE_BY_SIDE, total  # noqa: E402
from test_bugs_public_path import write_text  # noqa: E402

# How many random days of reports, and how many random settings files, are tried.
DAYS = 30
SETTINGS_FILES = 400
# How long the message of a crash may take, below the 15 seconds of the guard hook.
MESSAGE_SECONDS = 12


class LedgerTests(test_bug_inbox.InboxFixture):
    def counts(self):
        """`[(project, count), ...]` of the inbox's copies."""
        return sorted((copy["project"], copy["count"]) for copy in self.copies().values())

    def sweep_twice(self):
        """Two sweeps, of which the second changes no file."""
        self.sweep()
        before = self.read_stamps()
        self.sweep()
        self.assertEqual(self.read_stamps(), before)

    def add_worktree(self, folder):
        """The `.compass` path in a linked worktree of the project at `folder`."""
        for args in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "first"],
                     ["worktree", "add", "-q", "--detach", str(self.tmp / "tree")]):
            self.git(folder, *args)
        return self.tmp / "tree" / ".compass"

    def git(self, folder, *args):
        subprocess.run([GIT, "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args],
                       cwd=folder, check=True, capture_output=True, timeout=LIMIT_SECONDS)

    @unittest.skipIf(GIT is None, "git makes the worktree")
    def test_records_left_in_a_worktree_count_for_the_project_once(self):
        """Adversarial where: a record that an older Compass left in a linked
        worktree is never copied, hides the main checkout's own count, or is
        lost from the inbox when the worktree is removed."""
        shed = self.add_project("shed")
        tree = self.add_worktree(shed.parent)
        self.write_older(tree, count=4)
        self.sweep()
        self.assertEqual(self.counts(), [("shed", 4)])
        self.write_older(shed, count=3)
        self.write_older(tree, count=5)
        self.sweep_twice()
        self.assertEqual(self.counts(), [("shed", 8)])
        self.git(shed.parent, "worktree", "remove", "--force", str(tree.parent))
        self.write_older(shed, count=4)
        self.sweep_twice()
        self.assertEqual(self.counts(), [("shed", 9)])

    @unittest.skipIf(GIT is None, "git makes the worktree")
    def test_a_main_checkout_that_gets_a_vault_takes_over_the_worktrees_copy(self):
        """Adversarial where: the bugs of a worktree are copied under its own
        name while the main checkout has no vault, and counted again under the
        main checkout's name afterwards."""
        root = self.tmp / "shed"
        write_text(root / "a.txt", "")
        tree = self.add_worktree(root)
        write_text(tree / "index.md", "")
        reviewprojects.add(tree)
        self.write_older(tree, count=4)
        self.sweep()
        self.assertEqual(self.counts(), [("tree", 4)])
        write_text(root / ".compass" / "index.md", "")
        reviewprojects.add(root / ".compass")
        self.write_older(root / ".compass", count=2)
        self.sweep_twice()
        self.assertEqual(self.counts(), [("shed", 6)])

    @unittest.skipIf(GIT is None, "git makes the worktree")
    def test_a_worktrees_record_stays_with_a_bug_whose_project_record_is_gone(self):
        """Adversarial where: the main checkout's record told that the crash has
        a new name, its folder is emptied, and the worktree's record under the
        older name is copied beside the bug that counts it already."""
        shed = self.add_project("shed")
        tree = self.add_worktree(shed.parent)
        self.write_older_crash(shed, 7, 3)
        self.write_older_crash(tree, 7, 5)
        self.crash(shed.parent)
        self.sweep()
        self.assertEqual(self.counts(), [("shed", 9)])
        shutil.move(shed / "tmp", self.tmp / "emptied")
        self.sweep_twice()
        self.crash(shed.parent)
        self.sweep_twice()
        self.assertEqual(self.counts(), [("shed", 10)])

    def test_an_older_record_that_began_anew_before_it_was_joined_counts_whole(self):
        """Adversarial where: a crash has its new name, an older Compass writes
        the older name, begins that record anew, and the join takes the reports
        of the first of these two records for known ones."""
        shed = self.add_project("shed")
        self.write_older_crash(shed, 9, 1)
        self.crash(shed.parent)
        path = self.record_of(shed, self.write_older_crash(shed, 7, 5))
        record = json.loads(path.read_bytes())
        path.write_text(json.dumps({**record, "first_seen": "2026-12-03"}))
        self.sweep()
        path.write_text(json.dumps({**record, "first_seen": "2026-12-05", "count": 3}))
        self.crash(shed.parent)
        self.sweep_twice()
        self.assertEqual(self.counts(), [("shed", 2 + 5 + 3 + 1)])

    def test_a_project_whose_lock_cannot_be_taken_holds_up_no_other(self):
        """Adversarial where: the first project of the list is refused as a
        whole, the sweep ends there, and the listing says nothing of it."""
        first, second = self.add_project("a-first"), self.add_project("b-second")
        self.write_older(first)
        self.sweep()
        lock = self.home / "bug-locks" / f"{self.copy_file().stem}.lock"
        shutil.move(lock, self.tmp / "set-aside.lock")
        lock.mkdir()
        self.write_older(first, count=9)
        self.write_older(second, count=2)
        code, out, err, _stdin = self.run_compass("capture-bug", "--inbox")
        self.assertEqual((code, out.split("\n")[-2]), (0, "1 recorded, 1 not yet told"))
        self.assertEqual(self.counts(), [("a-first", 3), ("b-second", 2)])
        self.assertIn(" 1 projects or bug records could not be copied", err)

    def test_a_hidden_project_is_swept(self):
        """Adversarial where: a project the person took off the page of his
        projects keeps its bugs to itself."""
        shed = self.add_project("shed")
        self.write_older(shed)
        reviewprojects.hide(shed.parent)
        self.sweep()
        self.assertEqual(self.counts(), [("shed", 3)])

    def test_the_state_follows_the_bug_to_its_new_name(self):
        """Adversarial where: a crash gets its name by function and is reported
        as new, though its state under the older name says that it is fixed; or
        a project that still has the older name loses that state; or the state
        that the new name has already is replaced."""
        shed, pond = self.add_project("shed"), self.add_project("pond")
        older = self.write_older_crash(shed, 7, 6)
        self.write_older_crash(pond, 7, 2)
        self.sweep()
        state = write_text(self.inbox / older / "state.json", '{"state":  "Released"}')
        self.crash(shed.parent)
        newer, = {fingerprint for fingerprint, _name in self.copies()} - {older}
        self.assertEqual((self.inbox / newer / "state.json").read_bytes(), state.read_bytes())
        write_text(self.inbox / newer / "state.json", '{"state": "Not fixing"}')
        self.crash(pond.parent)
        self.assertEqual(buginbox.read_state(newer), ("Not fixing", False))
        self.assertEqual(self.counts(), [("pond", 3), ("shed", 7)])

    def test_the_last_project_takes_the_state_with_it(self):
        """Adversarial where: the state is copied and stays under a name that no
        project reports any more."""
        shed = self.add_project("shed")
        older = self.write_older_crash(shed, 7, 6)
        self.sweep()
        write_text(self.inbox / older / "state.json", '{"state": "Being fixed"}')
        self.crash(shed.parent)
        (newer, _name), = self.copies()
        self.assertEqual(buginbox.read_state(newer), ("Being fixed", False))
        self.assertFalse((self.inbox / older / "state.json").exists())

    def test_a_copy_in_use_is_never_taken_for_a_missing_one(self):
        """Adversarial where: another program has the copy open for a moment,
        the sweep writes it anew from the project's record, and the reports from
        before that record began are gone."""
        shed = self.add_project("shed")
        self.write_older(shed, count=5)
        self.sweep()
        shutil.move(shed / "tmp", self.tmp / "emptied")
        self.write_older(shed, count=1, first_seen="2026-12-09")
        real = Path.read_bytes

        def refuse(path):
            if self.inbox in path.parents:
                raise PermissionError(13, "in use")
            return real(path)

        with mock.patch.object(Path, "read_bytes", refuse):
            self.sweep()
        self.sweep()
        self.assertEqual(self.counts(), [("shed", 6)])

    def play_day(self, number, vault):
        """Reports, crashes, records of an older Compass, emptied folders and
        refused copies in a random order. The first sweep whose inbox holds
        another number of reports than were made ends the day, with the steps
        up to it; None when there is none."""
        rnd, clock, made, steps = random.Random(number), itertools.count(), 0, []

        def tell_time():
            seconds = next(clock)
            return f"2026-12-24T10:{seconds // 60:02d}:{seconds % 60:02d}Z"

        def report_older():
            line = rnd.choice((7, 9))
            path = self.record_of(vault, bugs.fingerprint("tree", f"RuntimeError at mock.py:{line}"))
            if not path.exists():
                self.write_older_crash(vault, line, 0)
                path.write_text(json.dumps({**json.loads(path.read_bytes()), "first_seen": tell_time()}))
            record = json.loads(path.read_bytes())
            path.write_text(json.dumps({**record, "count": record["count"] + 1}))

        with mock.patch.object(bugs, "_now", tell_time):
            for _ in range(rnd.randint(4, 14)):
                step = rnd.choice(("report", "crash", "crash", "refused crash", "older", "older", "empty", "sweep"))
                steps.append(step)
                if step == "report":
                    bugs.capture(vault, "sync", SENTENCE, SENTENCE)
                elif step == "crash":
                    self.crash(vault.parent)
                elif step == "refused crash":
                    with mock.patch.dict(sys.modules, {"buginbox": None}):
                        self.crash(vault.parent)
                elif step == "older":
                    report_older()
                else:
                    buginbox.sweep()
                    if step == "empty" and (vault / "tmp").exists():
                        shutil.move(vault / "tmp", vault.parent / f"emptied-{len(steps)}")
                made += step not in ("empty", "sweep")
                if step == "sweep" and total(self.copies_of(vault.parent.name)) != made:
                    break
            buginbox.sweep()
        held = total(self.copies_of(vault.parent.name))
        return None if held == made else f"day {number}: {made} made, {held} held after {steps}"

    def test_each_report_is_counted_once_in_any_order(self):
        """Adversarial where: an order of reports, joined names, emptied folders
        and refused copies counts a report twice or drops one. The invariant:
        after a sweep the inbox holds as many reports as were made."""
        problems = []
        for number in range(DAYS):
            shutil.move(self.home, self.tmp / f"home-{number}")
            self.switch_on()
            problems.append(self.play_day(number, self.add_project(f"plot-{number}")))
        self.assertEqual([problem for problem in problems if problem], [])


class ListedWordsTests(test_bug_inbox.InboxFixture):
    def test_a_sentence_is_never_listed_as_a_crash(self):
        """Adversarial where: a person's sentence has the form of a crash and
        comes a second time in other capitals or spaces, which is the same bug,
        and the listing shows his words."""
        first = "Timeout at acme-client in checkout"
        rows = {
            "once": [first],
            "again as it was": [first, first],
            "again in other capitals": [first, "Timeout at Acme-Client in checkout"],
            "again in other spaces": ["Timeout  at acme-client in checkout", first],
        }
        for name, sentences in rows.items():
            with self.subTest(name):
                shutil.move(self.home, self.tmp / f"home {name}")
                (self.vault / "tmp").mkdir(exist_ok=True)
                shutil.move(self.vault / "tmp", self.tmp / f"tmp {name}")
                self.switch_on()
                for sentence in sentences:
                    self.assertEqual(self.report(self.vault.parent, sentence)[0], 0)
                (line,), _last = self.list_inbox()
                self.assertNotIn("acme", line.lower())
                self.assertRegex(line, rf"\b{len(sentences)}\b")


class SlowSwitchTests(test_bug_inbox.InboxFixture):
    def test_a_crash_is_shown_while_the_switchs_vault_does_not_answer(self):
        """Adversarial where: the vault that the switch names is on a share that
        is away, each look at it takes longer than the hook's limit, and the
        crash comes before its message."""
        away = self.tmp / "away" / ".compass"
        write_text(self.switch_file, json.dumps({"vault": str(away)}))
        answer, shown = threading.Event(), threading.Event()
        real_isdir, real_stat = os.path.isdir, os.stat

        def look(real):
            def wait(path, *args, **kwargs):
                if isinstance(path, (str, os.PathLike)) and os.fspath(path) == str(away):
                    answer.wait(LIMIT_SECONDS)
                return real(path, *args, **kwargs)
            return wait

        class Screen(io.StringIO):
            def write(self, text):
                if FAULT in text:
                    shown.set()
                return super().write(text)

        self.go_to(self.vault.parent)
        with mock.patch.object(os.path, "isdir", look(real_isdir)), mock.patch.object(os, "stat", look(real_stat)), \
                mock.patch.object(maincli, "dispatch", side_effect=RuntimeError(FAULT)), \
                contextlib.redirect_stderr(Screen()):
            crash = threading.Thread(target=maincli.main, args=(["tree"],), daemon=True)
            crash.start()
            in_time = shown.wait(MESSAGE_SECONDS)
            answer.set()
            crash.join(LIMIT_SECONDS)
        self.assertEqual(total(bugs.load_all(self.vault)), 1)
        self.assertTrue(in_time, f"the crash was not shown within {MESSAGE_SECONDS} seconds")


# Turns the switch on or off, as argv[2] says, and ends itself at the start or
# the end of the file operation numbered argv[4]. Prints how many there are.
ENDED_SWITCH = test_bug_inbox.ENDED_WRITER.split("def report():")[0].replace(
    "vault, text, stop = sys.argv[2], sys.argv[3], int(sys.argv[4])", "stop = int(sys.argv[4])") + """
import bugswitch
turn = (lambda: bugswitch.turn_on(sys.argv[3])) if sys.argv[2] == "on" else bugswitch.turn_off
sys.setprofile(watch)
turn()
sys.setprofile(None)
os.write(1, b"%d" % passed)
"""


class SettingsTests(test_bug_inbox.InboxFixture):
    HIDDEN = {"report-bug": "name-only"}

    def setUp(self):
        super().setUp()
        self.switch_file.unlink()
        self.settings = self.tmp / "claude" / "settings.json"
        self.settings.parent.mkdir()

    def is_hidden(self):
        settings = json.loads(self.settings.read_bytes().decode("utf-8-sig"))
        return settings.get("skillOverrides", {}).get("report-bug") == "name-only"

    def test_a_name_that_is_repeated_or_escaped_is_the_one_that_counts(self):
        """Adversarial where: the edit goes to the first of two members of one
        name, of which only the last counts, or an escaped name is not found and
        gets a second member."""
        rows = {
            "two skillOverrides": (b'{"skillOverrides": {"plan": "off"}, "b": 1, "skillOverrides": {"review": "on"}}',
                                   {"review": "on"}),
            "the first one is null": (b'{"skillOverrides": null, "skillOverrides": {}}', {}),
            "the skill twice": (b'{"skillOverrides": {"report-bug": "off", "report-bug": "on"}}', {}),
            "escaped names": (b'{"skill\\u004fverrides": {"report\\u002dbug": "off"}}', {}),
            "the skill's name elsewhere": (
                b'{"report-bug": "off", "env": {"skillOverrides": "{\\"report-bug\\""}}', {}),
        }
        for name, (content, others) in rows.items():
            with self.subTest(name):
                self.settings.write_bytes(content)
                bugswitch.turn_on(self.vault)
                self.assertEqual(json.loads(self.settings.read_bytes()),
                                 {**json.loads(content), "skillOverrides": {**others, **self.HIDDEN}})
                self.assertIsNone(bugswitch.turn_off())
                self.assertEqual(self.settings.read_bytes(), content)

    def make_settings(self, rnd):
        """The text of a random settings file, in no layout anybody would type."""
        def space():
            return "".join(rnd.choices((" ", "\n", "\t", "\r\n"), k=rnd.randint(0, 2)))

        def join(parts):
            return f",{space()}".join(part + space() for part in parts)

        def value(depth):
            kind = rnd.randint(0, 5 if depth < 3 else 3)
            if kind == 4:
                return f"[{space()}{join(value(depth + 1) for _ in range(rnd.randint(0, 3)))}]"
            if kind == 5:
                return members(depth + 1)
            texts = '"{\\"}"', '"\\u00e9\u00e9"', '"skillOverrides"', '""', '"]"'
            return rnd.choice(("1.0", "-2e5", "null", "true", *texts))

        def members(depth, *more):
            names = "model", "env", "a", "\u00e9", 'a\\"b'
            pairs = [(rnd.choice(names), value(depth)) for _ in range(rnd.randint(0, 3))] + list(more)
            rnd.shuffle(pairs)
            return "{" + space() + join(f'"{name}"{space()}:{space()}{one}' for name, one in pairs) + "}"

        skill = [[], [("report-bug", rnd.choice(('"off"', '"name-only"', "[1, 2]")))]][rnd.randint(0, 1)]
        overrides = [("skillOverrides", members(2, *skill))] if rnd.randint(0, 2) else []
        return rnd.choice(("", "\ufeff")) + space() + members(0, *overrides) + space()

    def test_only_the_one_setting_changes_and_comes_back(self):
        """Adversarial where: a layout, a repeated name, a text that looks like
        JSON or a file that another program wrote anew in between makes the edit
        change something else. Round trip: `on` changes one setting, `off` gives
        the same bytes, or the same settings when the file was written anew."""
        rnd = random.Random(7)
        for number in range(SETTINGS_FILES):
            content = self.make_settings(rnd).encode("utf-8")
            with self.subTest(content):
                self.settings.write_bytes(content)
                before = json.loads(content.decode("utf-8-sig"))
                bugswitch.turn_on(self.vault)
                settings = json.loads(self.settings.read_bytes().decode("utf-8-sig"))
                overrides = {**before.get("skillOverrides", {}), **self.HIDDEN}
                self.assertEqual(settings, {**before, "skillOverrides": overrides})
                if number % 3:
                    self.assertIsNone(bugswitch.turn_off())
                    self.assertEqual(self.settings.read_bytes(), content)
                else:
                    members = [*settings.items(), ("theme", "dark")]
                    rnd.shuffle(members)
                    self.settings.write_text(json.dumps(dict(members), indent=2), encoding="utf-8")
                    self.assertIsNone(bugswitch.turn_off())
                    self.assertEqual(json.loads(self.settings.read_bytes()), {**before, "theme": "dark"})

    def test_what_the_person_chose_for_the_skill_since_stays(self):
        """Adversarial where: the person gives the skill another setting while
        the switch is on, or takes it out, and `off` writes the one from before
        over his choice."""
        for name, chosen in {"another setting": {"report-bug": "on"}, "none": {}}.items():
            with self.subTest(name):
                self.settings.write_bytes(b'{"skillOverrides": {"report-bug": "off"}}')
                bugswitch.turn_on(self.vault)
                content = json.dumps({"skillOverrides": chosen}).encode("utf-8")
                self.settings.write_bytes(content)
                self.assertIsNone(bugswitch.turn_off())
                self.assertEqual(self.settings.read_bytes(), content)

    def test_a_change_another_program_makes_during_on_is_kept(self):
        """Adversarial where: Claude Code writes the settings file after `on` has
        read it, and `on` puts the older text back."""
        self.settings.write_bytes(b'{"model": "opus"}')
        self.run_beside_the_first_write(
            lambda: bugswitch.turn_on(self.vault), lambda: self.settings.write_bytes(b'{"model": "sonnet"}'))
        self.assertEqual(json.loads(self.settings.read_bytes())["model"], "sonnet")
        self.assertEqual(self.is_hidden(), self.switch_file.exists())

    def test_a_change_another_program_makes_during_off_is_kept(self):
        """Adversarial where: Claude Code writes the settings file after `off`
        has read it, and `off` puts the older text back."""
        self.settings.write_bytes(b'{"model": "opus"}')
        bugswitch.turn_on(self.vault)
        changed = self.settings.read_bytes().replace(b"opus", b"sonnet")
        self.run_beside_the_first_write(bugswitch.turn_off, lambda: self.settings.write_bytes(changed))
        self.assertEqual(json.loads(self.settings.read_bytes())["model"], "sonnet")

    def test_a_settings_file_broken_since_does_not_keep_the_switch_on(self):
        """Adversarial where: the person's file has a slip in it, so `off` fails
        and the machine stays switched on, the file is written over, or nobody
        says which setting is left in it."""
        self.settings.write_bytes(b'{"skillOverrides": {"report-bug": "off"}}')
        self.assertEqual(self.run_compass("capture-bug", "--developer", "on", typed="yes\n")[0], 0)
        broken = self.settings.read_bytes()[:-1]
        self.settings.write_bytes(broken)
        code, _out, err, _stdin = self.run_compass("capture-bug", "--developer", "off", typed="yes\n")
        self.assertEqual(code, 1)
        self.assertFalse(self.switch_file.exists())
        self.assertEqual(self.settings.read_bytes(), broken)
        self.assertIn(str(self.settings), err)
        self.assertIn('set it to "off"', err)

    def test_a_refused_change_leaves_no_file_behind(self):
        """Adversarial where: the settings file may not be written, and a second
        file with the person's settings in it stays beside it."""
        self.settings.write_bytes(b'{"model": "opus"}')
        real = os.replace

        def refuse(source, place, *args, **kwargs):
            if Path(place) == Path(os.path.realpath(self.settings)):
                raise PermissionError(13, "in use", str(source), None, str(place))
            return real(source, place, *args, **kwargs)

        with mock.patch.object(os, "replace", refuse):
            code, _out, err, _stdin = self.run_compass("capture-bug", "--developer", "on", typed="yes\n")
        self.assertEqual(code, 1)
        self.assertIn(f"{self.settings} cannot be changed", err)
        self.assertEqual([path.name for path in self.settings.parent.iterdir()], ["settings.json"])
        self.assertEqual(self.settings.read_bytes(), b'{"model": "opus"}')
        self.assertFalse(self.switch_file.exists())

    def test_a_settings_file_behind_a_link_is_written_where_it_lies(self):
        """Adversarial where: the person keeps the file in a repository of his
        own and a link in its place; the link is replaced by a file."""
        kept = write_text(self.tmp / "kept" / "settings.json", '{"model": "opus"}')
        try:
            os.symlink(kept, self.settings)
        except OSError:
            self.skipTest("this account may make no symbolic link")
        bugswitch.turn_on(self.vault)
        self.assertEqual(json.loads(kept.read_bytes()), {"model": "opus", "skillOverrides": self.HIDDEN})
        bugswitch.turn_off()
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(kept.read_bytes(), b'{"model": "opus"}')

    def test_two_switch_commands_at_the_same_moment_leave_no_setting_behind(self):
        """Adversarial where: a second `on` or `off` runs between the moments
        when the first reads the two files and writes them. The switch is gone
        and the skill stays hidden with nothing to undo it, or the switch is on
        and the skill does not follow."""
        content = b'{"model": "opus"}'
        rows = {
            "on beside on": (False, lambda: bugswitch.turn_on(self.vault)),
            "off beside on": (True, bugswitch.turn_off),
        }
        for name, (is_on, second) in rows.items():
            with self.subTest(name):
                self.settings.write_bytes(content)
                self.switch_file.unlink(missing_ok=True)
                if is_on:
                    bugswitch.turn_on(self.vault)
                self.run_beside_the_first_write(lambda: bugswitch.turn_on(self.vault), second)
                self.assertEqual(self.is_hidden(), self.switch_file.exists())
                bugswitch.turn_off()
                self.assertEqual(self.settings.read_bytes(), content)

    def run_beside_the_first_write(self, first, second):
        """Run `first`, and `second` on a thread from the moment `first` writes.
        `second` gets a second to end before `first` goes on. Either may be
        refused."""
        def run(action):
            with contextlib.suppress(OSError, ValueError):
                action()

        other = threading.Thread(target=run, args=(second,), daemon=True)
        real = bugs.put_file

        def put(*args, **kwargs):
            if threading.current_thread() is not other and other.ident is None:
                other.start()
                other.join(1)
            return real(*args, **kwargs)

        with mock.patch.object(bugs, "put_file", put):
            run(first)
            other.join(LIMIT_SECONDS)

    def test_a_switch_command_ended_at_any_file_operation_can_be_undone(self):
        """Adversarial where: the process ends between two file operations, and
        the settings are cut in half, or the skill is hidden and no `off` knows
        what was there before."""
        content = b'{"model": "opus", "skillOverrides": {"report-bug": "off"}}'

        def run(word, number):
            ground = self.tmp / f"{word}-{number}"
            home, settings = ground / "home", ground / "claude" / "settings.json"
            write_text(settings, content.decode())
            environment = {**os.environ, "COMPASS_HOME": str(home), "CLAUDE_CONFIG_DIR": str(settings.parent),
                           "PYTHONDONTWRITEBYTECODE": "1"}

            def turn(word, stop):
                return subprocess.run([sys.executable, "-c", ENDED_SWITCH, str(CLI), word, str(self.vault), str(stop)],
                                      env=environment, capture_output=True, timeout=LIMIT_SECONDS)

            if word == "off":
                turn("on", -1)
            done = turn(word, number)
            left = json.loads(settings.read_bytes())
            self.assertEqual(left["model"], "opus")
            turn("off", -1)
            self.assertEqual(settings.read_bytes(), content, f"{word} ended at {number}")
            self.assertFalse((home / "meta" / "developer.json").exists())
            return done

        for word in ("on", "off"):
            with self.subTest(word):
                whole = run(word, -1)
                self.assertEqual(whole.returncode, 0, whole.stderr)
                places = int(whole.stdout)
                with concurrent.futures.ThreadPoolExecutor(SIDE_BY_SIDE) as pool:
                    codes = [one.returncode for one in pool.map(run, [word] * places, range(places))]
                self.assertEqual(set(codes), {9})


if __name__ == "__main__":
    unittest.main()
