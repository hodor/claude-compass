"""Tests for the road from a recorded bug to a public GitHub issue.

A bug record can name other projects, so nothing on the reporting path sends
an agent to GitHub, and on a machine whose developer switch is on only a
person at a terminal posts. Adversarial themes: a broken switch file that
reads as on, a pipe that answers "yes" in the person's place, an input that
ends at the question, a private text shown before the check, a failed search
that reads as "no duplicate", a closed issue that reads as open, and a report
text that closes its own code block.

Names and forms these tests hold the code to:

- `bugswitch.developer_vault()` returns a `Path` or None. The switch file is
  `<COMPASS_HOME>/meta/developer.json` and holds `{"vault": "<path of the
  .compass folder>"}`.
- A terminal means `sys.stdin.isatty()`. Each question reads one line from
  `sys.stdin`, through `input()` or `readline()`, and the answer is yes when
  the line without its line end is `yes`. An input that ends at the question
  counts as no terminal.
- With no terminal the message holds the word "terminal".
- A project holds the plugin's source when `plugin/.claude-plugin/plugin.json`
  beside its vault gives the name `compass`.
- `capture-bug --developer on|off` names the vault and `developer.json` before
  it asks.
- Every GitHub call goes through `file_bugs._gh(args)`, which returns
  `(exit code, stdout, stderr)`. The search asks for the issue's `state`.
- A bug whose only match is a closed issue gets no new issue.
- The one-line texts on reporting (the skill's description, its row in
  `docs/reference.md`, the `capture-bug` line of `compass --help`) say that the
  bug is recorded and name neither GitHub nor an issue.
"""

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI))

import bugs  # noqa: E402
import maincli  # noqa: E402
import vaultlib  # noqa: E402
from commands import file_bugs  # noqa: E402

PLUGIN_YAML = (
    "plugin:\n  name: compass\n  version: 7.8.9\n  source: {source}\n"
    "  repository: https://github.com/plumtree/compass-orchard\n"
)
ISSUES = "https://github.com/plumtree/compass-orchard/issues/"
DENYLIST_TERM = "zorblax-codename"


def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class Screen(io.StringIO):
    def isatty(self):
        return True


class Typed(io.StringIO):
    """Standard input holding what is typed or piped. `shown` keeps what the
    screen held at each question."""

    def __init__(self, text, terminal, screen):
        super().__init__(text)
        self.terminal = terminal
        self.screen = screen
        self.shown = []

    def isatty(self):
        return self.terminal

    def readline(self, *args):
        self.shown.append(self.screen())
        return super().readline(*args)


class GhStandIn:
    """`gh issue list` and `gh issue create` with no network. `issues` are the
    repository's issues; `search` replaces the answer of the search for the
    fingerprints it names. A list answers as `gh` does: only the state and the
    fields the call asks for."""

    def __init__(self, issues=(), search=None):
        self.issues = list(issues)
        self.search = search or {}
        self.created = []

    def __call__(self, args):
        args = list(args)
        if args[:2] == ["issue", "create"]:
            self.created.append((args[args.index("--title") + 1], args[args.index("--body") + 1]))
            return 0, f"{ISSUES}{100 + len(self.created)}\n", ""
        if args[:2] != ["issue", "list"]:
            return 1, "", "unknown command"
        asked = args[args.index("--search") + 1]
        for fingerprint, answer in self.search.items():
            if fingerprint in asked:
                return answer
        state = args[args.index("--state") + 1].upper() if "--state" in args else "OPEN"
        fields = args[args.index("--json") + 1].split(",")
        rows = [{field: issue[field] for field in fields if field in issue}
                for issue in self.issues
                if state in ("ALL", issue["state"]) and any(word in issue["title"] for word in asked.split())]
        return 0, json.dumps(rows), ""


class PublicPathFixture(unittest.TestCase):
    """A scratch project, a scratch Compass home and user folder, and no `gh`
    on the path."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        empty = self.tmp / "empty-path"
        empty.mkdir()
        self.denylist = self.tmp / "denylist.txt"
        environment = mock.patch.dict(os.environ, {
            "COMPASS_HOME": str(self.home),
            "COMPASS_PRIVATE_DENYLIST": str(self.denylist),
            "CLAUDE_CONFIG_DIR": str(self.tmp / "claude"),
            "COMPASS_OBSIDIAN_CONFIG": str(self.tmp / "no-obsidian.json"),
            "HOME": str(self.tmp / "person"),
            "USERPROFILE": str(self.tmp / "person"),
            "PATH": str(empty),
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.vault = self.make_project("orchard", source=True)
        self.enter(self.vault.parent)

    def make_project(self, name, source=False):
        root = self.tmp / name
        write_text(root / ".compass" / "meta" / "plugin.yaml", PLUGIN_YAML.format(source=self.tmp / "orchard" / "plugin"))
        if source:
            write_text(root / "plugin" / ".claude-plugin" / "plugin.json", json.dumps({"name": "compass"}))
            write_text(root / "plugin" / "cli" / "maincli.py", "")
        return root / ".compass"

    def enter(self, folder):
        os.environ["CLAUDE_PROJECT_DIR"] = str(folder)
        before = os.getcwd()
        os.chdir(folder)
        self.addCleanup(os.chdir, before)

    @property
    def switch_file(self):
        return self.home / "meta" / "developer.json"

    def switch_on(self):
        write_text(self.switch_file, json.dumps({"vault": str(self.vault)}))

    def use_gh(self, **answers):
        gh = GhStandIn(**answers)
        patch = mock.patch.object(file_bugs, "_gh", gh)
        patch.start()
        self.addCleanup(patch.stop)
        return gh

    def run_compass(self, *args, typed="", terminal=True):
        """`(exit code, stdout, stderr, stdin)` of one command. `typed=None`
        runs it with no standard input."""
        out, err = Screen(), Screen()
        stdin = None if typed is None else Typed(typed, terminal, lambda: out.getvalue() + err.getvalue())
        with redirect_stdout(out), redirect_stderr(err), mock.patch.object(sys, "stdin", stdin):
            code = maincli.main(list(args))
        return code, out.getvalue(), err.getvalue(), stdin

    def filed(self):
        return {record["fingerprint"]: record["filed"] for record in bugs.load_all(self.vault)}


class SwitchTests(PublicPathFixture):
    def read_switch(self):
        import bugswitch

        return bugswitch.developer_vault()

    def test_the_switch_gives_the_vault_its_file_names(self):
        """Adversarial where: the switch answers with the project the command
        runs in instead of the vault the file names, so every project on the
        machine takes itself for the Compass repository."""
        self.assertIsNone(self.read_switch())
        self.switch_on()
        self.enter(self.make_project("shed").parent)
        found = self.read_switch()
        self.assertIsNotNone(found)
        self.assertTrue(os.path.samefile(found, self.vault))

    def test_a_broken_switch_file_reads_as_off(self):
        """Adversarial where: one broken form of the file raises in every
        command that asks, or reads as on with no vault behind it."""
        vault = str(self.vault)
        a_file = write_text(self.tmp / "a-file", "x")
        rows = {
            "empty file": b"",
            "cut in half": json.dumps({"vault": vault}).encode()[:-4],
            "bytes that are not text": b'{"vault": "\xff\xfe"}',
            "a list": json.dumps([vault]).encode(),
            "a bare text": json.dumps(vault).encode(),
            "null": b"null",
            "no vault named": json.dumps({"developer": True}).encode(),
            "the vault is true": b'{"vault": true}',
            "the vault is a number": b'{"vault": 1}',
            "the vault is null": b'{"vault": null}',
            "the vault is a list": json.dumps({"vault": [vault]}).encode(),
            "the vault is an empty text": b'{"vault": ""}',
            "the vault holds a null character": b'{"vault": "shed\\u0000"}',
            "the vault does not exist": json.dumps({"vault": str(self.tmp / "gone" / ".compass")}).encode(),
            "the vault is a file": json.dumps({"vault": str(a_file)}).encode(),
        }
        self.switch_file.parent.mkdir(parents=True)
        for name, content in rows.items():
            with self.subTest(name):
                self.switch_file.write_bytes(content)
                self.assertIsNone(self.read_switch())
        with self.subTest("a folder in the file's place"):
            self.switch_file.unlink()
            self.switch_file.mkdir()
            self.assertIsNone(self.read_switch())

    def test_a_mark_inside_a_project_turns_nothing_on(self):
        """Adversarial where: a cloned project carries the mark in its own
        vault, or a copy of the plugin, and switches on the machine of a person
        who only uses Compass."""
        mark = json.dumps({"vault": str(self.vault)})
        write_text(self.vault / "meta" / "developer.json", mark)
        write_text(self.vault.parent / "meta" / "developer.json", mark)
        self.assertIsNone(self.read_switch())


class SwitchCommandTests(PublicPathFixture):
    def test_only_a_typed_yes_changes_the_switch(self):
        """Adversarial where: a bare Enter, a "y" or a refusal counts as
        consent, or the change is reported and never written."""
        rows = {
            "on, yes": ("on", False, "yes\n", True),
            "on, y": ("on", False, "y\n", False),
            "on, no": ("on", False, "no\n", False),
            "on, bare Enter": ("on", False, "\n", False),
            "on, yes among other words": ("on", False, "yes please\n", False),
            "off, yes": ("off", True, "yes\n", False),
            "off, no": ("off", True, "no\n", True),
        }
        for name, (word, before, typed, after) in rows.items():
            with self.subTest(name):
                self.switch_file.unlink(missing_ok=True)
                if before:
                    self.switch_on()
                code, _out, err, _stdin = self.run_compass("capture-bug", "--developer", word, typed=typed)
                if typed == "yes\n":
                    self.assertEqual(code, 0, err)
                self.assertEqual(self.is_on(), after)

    def is_on(self):
        import bugswitch

        vault = bugswitch.developer_vault()
        return vault is not None and os.path.samefile(vault, self.vault)

    def test_the_change_is_on_the_screen_when_the_question_comes(self):
        """Adversarial where: the person is asked for a yes before they can see
        which vault and which file it is about."""
        _code, _out, _err, stdin = self.run_compass("capture-bug", "--developer", "on", typed="no\n")
        self.assertEqual(len(stdin.shown), 1)
        self.assertIn(str(self.vault), stdin.shown[0])
        self.assertIn("developer.json", stdin.shown[0])

    def test_a_process_with_no_terminal_cannot_change_the_switch(self):
        """Adversarial where: an agent pipes "yes" into the command, or runs it
        on the null device, which Windows reports as a terminal."""
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        rows = {
            "on, a piped yes": ("on", {"input": "yes\n"}),
            "on, the null device": ("on", {"stdin": subprocess.DEVNULL}),
            "off, a piped yes": ("off", {"input": "yes\n"}),
        }
        for name, (word, source) in rows.items():
            with self.subTest(name):
                self.switch_file.unlink(missing_ok=True)
                if word == "off":
                    self.switch_on()
                before = self.switch_file.read_bytes() if self.switch_file.exists() else None
                done = subprocess.run(
                    [sys.executable, str(CLI / "compass"), "capture-bug", "--developer", word],
                    env=env, cwd=self.vault.parent, capture_output=True, text=True, encoding="utf-8",
                    timeout=120, **source)
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn("terminal", (done.stdout + done.stderr).lower())
                after = self.switch_file.read_bytes() if self.switch_file.exists() else None
                self.assertEqual(after, before)
        self.assertEqual(bugs.load_all(self.vault), [])

    def test_a_project_without_the_plugins_source_cannot_switch_on(self):
        """Adversarial where: an ordinary project names itself the Compass
        vault, because it holds an installed copy, a plugin of its own, or the
        path of the source in its `plugin.yaml`."""
        plain = self.make_project("shed")
        installed = self.make_project("pond")
        write_text(installed.parent / ".claude" / "cli" / "maincli.py", "")
        write_text(installed.parent / ".claude" / "skills" / "report-bug" / "SKILL.md", "")
        other = self.make_project("barn")
        write_text(other.parent / "plugin" / ".claude-plugin" / "plugin.json", json.dumps({"name": "gardenkit"}))
        for name, vault in {"plain": plain, "installed copy": installed, "another plugin": other}.items():
            with self.subTest(name):
                self.enter(vault.parent)
                code, out, err, stdin = self.run_compass("capture-bug", "--developer", "on", typed="yes\n")
                self.assertEqual(code, 1)
                self.assertNotIn("unknown flag", out + err)
                self.assertEqual(stdin.shown, [])
                self.assertFalse(self.switch_file.exists())

    def test_a_wrong_word_after_the_flag_is_refused_with_both_words_named(self):
        """Adversarial where: a mistyped word switches on, or is recorded as
        the text of a bug."""
        for args in (["--developer"], ["--developer", "maybe"], ["--developer", "ON", "now"]):
            with self.subTest(" ".join(args)):
                code, out, err, stdin = self.run_compass("capture-bug", *args, typed="yes\n")
                self.assertEqual(code, 1)
                self.assertIn("on|off", out + err)
                self.assertEqual(stdin.shown, [])
                self.assertFalse(self.switch_file.exists())
                self.assertEqual(bugs.load_all(self.vault), [])


class ReplyTests(PublicPathFixture):
    MESSAGE = "sync drops the plum tree row"

    def test_the_reply_is_the_fingerprint_and_the_persons_choice(self):
        """Adversarial where: the reply spends the session's context on the
        message it was just given, or hands the agent the posting command with
        nobody asked."""
        code, out, err, _stdin = self.run_compass("capture-bug", self.MESSAGE)
        self.assertEqual((code, err), (0, ""))
        fingerprint = bugs.load_all(self.vault)[0]["fingerprint"]
        lines = out.rstrip("\n").split("\n")
        self.assertEqual(lines[0], f"captured bug {fingerprint}")
        self.assertEqual(len(lines), 2)
        self.assertIn("public GitHub issue", lines[1])
        self.assertRegex(lines[1], r"ask the user first.*`compass file-bugs`")
        self.assertNotIn("--apply", out)

    def test_a_switched_on_machine_is_never_pointed_at_github(self):
        """Adversarial where: the reply or one of the errors still names the
        public path, and an agent that follows it tries to post."""
        self.switch_on()
        empty = self.tmp / "no-vault-here"
        empty.mkdir()
        rows = {
            "recorded": ([self.MESSAGE], 0, None),
            "no message": ([], 1, None),
            "unknown flag": (["--comand", "sync", "oops"], 1, None),
            "wrong switch word": (["--developer", "maybe"], 1, None),
            "switch with no terminal": (["--developer", "on"], 1, None),
            "no vault": ([self.MESSAGE], 0, empty),
        }
        for name, (args, expected, folder) in rows.items():
            with self.subTest(name):
                if folder is not None:
                    self.enter(folder)
                    with self.assertRaises(FileNotFoundError):
                        vaultlib.find_vault_root()
                code, out, err, _stdin = self.run_compass("capture-bug", *args, terminal=False)
                self.assertEqual(code, expected)
                self.assertNotRegex((out + err).lower(), r"file-bugs|github|issue")
                if expected == 0:
                    fingerprint = bugs.load_all(self.vault)[0]["fingerprint"]
                    self.assertEqual(out, f"captured bug {fingerprint}\n")


class PublicPostTests(PublicPathFixture):
    def test_a_switched_on_machine_posts_only_on_a_typed_yes(self):
        """Adversarial where: any answer but the whole word posts, or an agent
        that has no terminal answers for the person."""
        self.switch_on()
        rows = {
            "yes": ("yes\n", True, 1, 0),
            "y": ("y\n", True, 0, None),
            "no": ("no\n", True, 0, None),
            "bare Enter": ("\n", True, 0, None),
            "yes among other words": ("yes please\n", True, 0, None),
            "a piped yes": ("yes\n", False, 0, 1),
            "an input that ends at the question": ("", True, 0, 1),
            "no standard input": (None, True, 0, 1),
        }
        for name, (typed, terminal, posts, expected) in rows.items():
            with self.subTest(name):
                shutil.rmtree(self.vault / "tmp", True)
                fingerprint = bugs.capture(self.vault, "sync", "the row is gone", "the row is gone")
                gh = self.use_gh()
                code, out, err, _stdin = self.run_compass("file-bugs", "--apply", typed=typed, terminal=terminal)
                self.assertEqual(len(gh.created), posts)
                self.assertEqual(self.filed(), {fingerprint: bool(posts)})
                if expected is not None:
                    self.assertEqual(code, expected)
                if expected == 1:
                    self.assertIn("terminal", (out + err).lower())

    def test_each_issue_has_its_own_question(self):
        """Adversarial where: one yes posts the whole queue."""
        self.switch_on()
        for word in ("plum", "pear", "fig"):
            bugs.capture(self.vault, "sync", f"the {word} row is gone", f"the {word} row is gone")
        gh = self.use_gh()
        _code, _out, _err, stdin = self.run_compass("file-bugs", "--apply", typed="no\nyes\nno\n")
        self.assertEqual(len(stdin.shown), 3)
        self.assertEqual(len(gh.created), 1)
        self.assertEqual(sorted(self.filed().values()), [False, False, True])

    def test_the_whole_text_is_on_the_screen_when_the_question_comes(self):
        """Adversarial where: the person says yes to a title or to a text that
        differs from the one posted. The dry run posts nothing, so it asks
        nothing."""
        self.switch_on()
        bugs.capture(self.vault, "sync", "the row is gone", "first line\nlast line of the report")
        gh = self.use_gh()
        code, _out, _err, stdin = self.run_compass("file-bugs", typed="yes\n")
        self.assertEqual((code, stdin.shown, gh.created), (0, [], []))
        _code, _out, _err, stdin = self.run_compass("file-bugs", "--apply", typed="yes\n")
        self.assertEqual(len(gh.created), 1)
        self.assertEqual(len(stdin.shown), 1)
        title, body = gh.created[0]
        self.assertIn(title, stdin.shown[0])
        self.assertIn(body.strip(), stdin.shown[0])

    def test_the_privacy_check_comes_before_the_question(self):
        """Adversarial where: a text the check refuses is shown and offered
        for posting, and a yes sends it."""
        self.switch_on()
        write_text(self.denylist, DENYLIST_TERM + "\n")
        bugs.capture(self.vault, "sync", "A", f"crash while building {DENYLIST_TERM}")
        bugs.capture(self.vault, "validate", "B", "plain failure")
        gh = self.use_gh()
        code, out, err, stdin = self.run_compass("file-bugs", "--apply", typed="yes\nyes\n")
        self.assertEqual(len(stdin.shown), 1)
        self.assertEqual([title.split("] ")[1] for title, _body in gh.created], ["validate: B"])
        self.assertNotIn(DENYLIST_TERM, out + err)
        self.assertEqual(code, 1)


class SearchTests(PublicPathFixture):
    def test_a_search_that_gives_no_list_files_nothing(self):
        """Adversarial where: a search that failed reads as "no duplicate", so
        the same bug is filed again on every network fault."""
        rows = {
            "exits 1": (1, "", "could not resolve host"),
            "exits 1 with a list printed": (1, "[]", "rate limit"),
            "gh is not installed": (127, "", "gh not found on PATH"),
            "broken JSON": (0, '[{"url": "https://gi', ""),
            "nothing printed": (0, "", ""),
            "an object": (0, '{"message": "try later"}', ""),
            "null": (0, "null", ""),
            "a list of texts": (0, '["try later"]', ""),
        }
        for name, answer in rows.items():
            for flags in ([], ["--apply"]):
                with self.subTest(name, flags=flags):
                    shutil.rmtree(self.vault / "tmp", True)
                    fingerprint = bugs.capture(self.vault, "sync", "the row is gone", "the row is gone")
                    gh = self.use_gh(search={fingerprint: answer})
                    _code, out, err, _stdin = self.run_compass("file-bugs", *flags)
                    self.assertEqual(gh.created, [])
                    said = [line for line in (out + err).split("\n") if "could not check" in line]
                    self.assertEqual(len(said), 1, out + err)
                    self.assertIn(fingerprint, said[0])
                    self.assertNotIn("would file " + fingerprint, out)
                    self.assertEqual(self.filed(), {fingerprint: False})

    def test_a_failed_search_holds_back_its_own_bug_only(self):
        """Adversarial where: the first failed search ends the run, or the
        failed bug is filed with the others."""
        lost = bugs.capture(self.vault, "sync", "the row is gone", "the row is gone")
        found = bugs.capture(self.vault, "validate", "the date is refused", "the date is refused")
        gh = self.use_gh(search={lost: (1, "", "could not resolve host")})
        self.run_compass("file-bugs", "--apply")
        self.assertEqual(len(gh.created), 1)
        self.assertEqual(self.filed(), {lost: False, found: True})

    def test_a_closed_issue_is_reported_closed_and_the_bug_stays_unfiled(self):
        """Adversarial where: a bug that came back after its issue was closed
        counts as already open and is never seen again. An open issue beside
        the closed one still counts."""
        rows = {
            "closed": (["CLOSED"], False),
            "a closed one before an open one": (["CLOSED", "OPEN"], True),
            "an open one before a closed one": (["OPEN", "CLOSED"], True),
        }
        for name, (states, filed) in rows.items():
            with self.subTest(name):
                shutil.rmtree(self.vault / "tmp", True)
                fingerprint = bugs.capture(self.vault, "sync", "the row is gone", "the row is gone")
                issues = [{"url": f"{ISSUES}{40 + number}", "state": state,
                           "title": f"[compass-bug {fingerprint}] sync: the row is gone"}
                          for number, state in enumerate(states)]
                gh = self.use_gh(issues=issues)
                _code, out, err, _stdin = self.run_compass("file-bugs", "--apply")
                self.assertEqual(gh.created, [])
                self.assertEqual(self.filed(), {fingerprint: filed})
                record = bugs.load_all(self.vault)[0]
                if filed:
                    self.assertEqual(record["issue_url"], f"{ISSUES}{40 + states.index('OPEN')}")
                else:
                    self.assertIsNone(record["issue_url"])
                    line = next(line for line in (out + err).split("\n") if f"{ISSUES}40" in line)
                    self.assertIn("closed", line)
                    self.assertNotIn("already open", line)


def split_code_block(body):
    """`(text inside, text after)` of the first fenced block of `body`, as
    Markdown reads it: the block ends at the first line that holds only
    backticks, at least as many as the opening line."""
    lines = body.split("\n")
    start = next(i for i, line in enumerate(lines) if re.fullmatch(r"`{3,}", line))
    size = len(lines[start])
    end = next(i for i in range(start + 1, len(lines)) if re.fullmatch(r" {0,3}`{%d,}[ \t]*" % size, lines[i]))
    return "\n".join(lines[start + 1:end]), "\n".join(lines[end + 1:])


class IssueTextTests(PublicPathFixture):
    def test_a_report_stays_inside_its_code_block(self):
        """Adversarial where: a closing fence in the report ends the block, and
        the rest of the report is live Markdown on a public page."""
        rows = {
            "no backtick": "KeyError: name",
            "a run of two": "``\nafter @someone",
            "a run of three": "before\n```\nafter @someone",
            "a run of four": "before\n````\nafter @someone",
            "a run of nine inside a line": "before " + "`" * 9 + " and\n" + "`" * 8 + "\nafter",
            "a run at both ends": "```\nmiddle\n```",
        }
        for name, detail in rows.items():
            with self.subTest(name):
                shutil.rmtree(self.vault / "tmp", True)
                bugs.capture(self.vault, "sync", "the row is gone", detail)
                gh = self.use_gh()
                self.run_compass("file-bugs", "--apply")
                inside, after = split_code_block(gh.created[0][1])
                self.assertEqual(inside, detail)
                self.assertEqual(after.strip(), "")


class WordingTests(unittest.TestCase):
    ROOT = CLI.parents[1]

    def read_skill(self):
        """`(frontmatter, body)` of the reporting skill."""
        text = (self.ROOT / "plugin" / "skills" / "report-bug" / "SKILL.md").read_text(encoding="utf-8")
        _start, front, body = text.split("---\n", 2)
        return front, body.strip()

    def test_the_one_line_texts_say_the_bug_is_recorded_and_no_more(self):
        """Adversarial where: the line an agent sees in every session still
        says that a report goes to GitHub."""
        front, _body = self.read_skill()
        reference = (self.ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
        rows = {
            "skill description": re.search(r"^description: (.*)$", front, re.MULTILINE).group(1),
            "reference row": re.search(r"^\| `/compass:report-bug` \|(.*)\|$", reference, re.MULTILINE).group(1),
            "help line": dict(maincli.COMMAND_SPECS)["capture-bug"],
        }
        for name, line in rows.items():
            with self.subTest(name):
                self.assertRegex(line.lower(), r"\brecord")
                self.assertNotRegex(line.lower(), r"github|\bissues?\b|\bfil(e|es|ed|ing)\b")

    def test_the_skill_records_the_bug_and_leaves_github_to_the_user(self):
        """Adversarial where: the skill walks the agent from the record to the
        post in one go, before the user asked and saw the dry run."""
        _front, body = self.read_skill()
        self.assertLessEqual(len(body.split("\n")), 15)
        self.assertIn("compass capture-bug", body)
        first = body.index("compass file-bugs")
        self.assertLess(body.index("compass capture-bug"), first)
        self.assertRegex(body[:first].lower(), r"(?s)user.*\basked\b.*public|public.*user.*\basked\b")
        if "--apply" in body:
            self.assertRegex(body[:body.index("--apply")].lower(), r"dry[ -]run")


if __name__ == "__main__":
    unittest.main()
