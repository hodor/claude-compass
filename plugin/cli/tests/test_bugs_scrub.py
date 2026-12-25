"""Tests for the private text of a bug: what a record holds and what is posted.

A captured bug can hold a traceback with absolute file paths, an address or a
credential, and `compass file-bugs --apply` posts it to a public issue
tracker. Adversarial themes: a home directory surviving in a traceback line, a
folder name with a space leaving its tail behind, a scrub that eats URLs or
relative paths, the second secret of a line kept because the first was found,
a raw record of an older Compass reaching the tracker, a dry run that shows
something other than what `--apply` posts, a text reaching the tracker because
the scan was skipped, and a refusal that prints the text it refused.

Forms these tests hold the code to:

- `bugs.capture` replaces each address by `<email>` and each credential by
  `<secret>` in the command, the signature and the detail, before anything is
  written to disk and before the fingerprint is computed. What
  `compassapi.privacy` lets through, such as `git@` remotes and `logo@2x.png`,
  stays; the address of the person who runs the command is replaced too.
- A private key is replaced from its first line to its last.
- `bugs.scrub` replaces a path to the end of its last folder name, spaces
  included, and the words after an unquoted path stay. A quoted path ends at
  its closing quote. A path never reaches into the next line.
- An unquoted path that ends in a folder name with a space has no end a
  program can find, so no test covers one.
"""

import io
import json
import os
import random
import shutil
import string
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bugs  # noqa: E402
from commands import file_bugs  # noqa: E402

PLUGIN_YAML = (
    "plugin:\n  name: compass\n  version: 0.3.1\n"
    "  repository: https://github.com/hodor/claude-compass\n"
)

# Invented account and tree names, assembled so no literal home path sits in
# this file.
HOME_WIN = "C:" + "\\Users\\" + "mortimer"
HOME_WIN_SPACE = "C:" + "\\Users\\" + "Mor Timer"
HOME_POSIX = "/home/" + "mortimer"
PLUGIN_ROOT = Path(tempfile.gettempdir()) / "scrubtest-tree" / "plugin"
FAKE_EMAIL = "mortimer" + "@" + "mailhost-example.io"
DENYLIST_TERM = "zorblax-codename"


def make_noise(length, letters=string.ascii_letters + string.digits):
    """Random text that holds a digit, a capital and a small letter where
    `letters` has them."""
    must = [kind for kind in ("7", "Q", "k") if kind in letters]
    return "".join(must + random.choices(letters, k=length - len(must)))


FAKE_TOKEN = "ghp_" + make_noise(36)


def make_credentials():
    """`{kind: (text as a tool prints it, the part that must not be kept)}`."""
    capitals = string.ascii_uppercase + string.digits
    noise = {kind: make_noise(length) for kind, length in (
        ("github", 36), ("github-pat", 30), ("anthropic", 40), ("sk", 40), ("slack", 24), ("google", 35),
        ("jwt", 24), ("bearer", 40), ("quoted", 32), ("bare", 32))}
    noise["aws"] = make_noise(16, capitals)
    key_lines = [make_noise(64) for _ in range(3)]
    dashes = "-" * 5
    rows = {
        "github": "ghp_" + noise["github"],
        "github-pat": "github_pat_" + noise["github-pat"],
        "anthropic": "sk-ant-" + noise["anthropic"],
        "sk": "sk-" + noise["sk"],
        "slack": "xoxb-" + noise["slack"],
        "aws": "AKIA" + noise["aws"],
        "google": "AIza" + noise["google"],
        "jwt": "eyJ" + make_noise(12) + ".eyJ" + make_noise(12) + "." + noise["jwt"],
        "bearer": "Bearer " + noise["bearer"],
        "quoted": 'password = "' + noise["quoted"] + '"',
        "bare": "api_key=" + noise["bare"],
    }
    found = {kind: (text, noise[kind]) for kind, text in rows.items()}
    begin, end = (f"{dashes}{word} PRIVATE KEY{dashes}" for word in ("BEGIN", "END"))
    found["private key"] = ("\n".join([begin, *key_lines, end]), key_lines[1])
    return found


def make_vault(test_case):
    tmp = Path(tempfile.mkdtemp())
    test_case.addCleanup(shutil.rmtree, tmp, True)
    root = tmp / ".compass"
    (root / "meta").mkdir(parents=True)
    (root / "meta" / "plugin.yaml").write_text(PLUGIN_YAML, encoding="utf-8")
    saved = {
        name: os.environ.get(name)
        for name in ("CLAUDE_PROJECT_DIR", "COMPASS_PRIVATE_DENYLIST")
    }
    os.environ["CLAUDE_PROJECT_DIR"] = str(root.parent)
    os.environ["COMPASS_PRIVATE_DENYLIST"] = str(tmp / "no-denylist.txt")

    def restore():
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    test_case.addCleanup(restore)
    return root


def write_raw_record(root, fp, command, signature, detail):
    """A record as an older capture stored it, never scrubbed."""
    directory = root / "tmp" / "compass-bugs"
    directory.mkdir(parents=True, exist_ok=True)
    record = {
        "fingerprint": fp, "command": command, "signature": signature,
        "detail": detail, "version": "0.3.1", "count": 1,
        "first_seen": "2026-12-01", "last_seen": "2026-12-01",
        "filed": False, "issue_url": None,
    }
    (directory / f"{fp}.json").write_text(json.dumps(record), encoding="utf-8")


def scrub(text):
    return bugs.scrub(text, plugin_root=PLUGIN_ROOT, home=HOME_WIN)


def mark_kept(text, *private):
    """`text` with each of `private` that is still in it shown as `(kept)`, so
    a failing test prints no credential and no address."""
    for word in private:
        text = text.replace(word, "(kept)")
    return text


class ScrubTests(unittest.TestCase):
    def test_a_windows_home_path_is_replaced(self):
        out = scrub(f'File "{HOME_WIN}\\work\\proj\\app.py", line 3, in main')
        self.assertNotIn("mortimer", out)
        self.assertNotIn("proj", out)
        self.assertIn("line 3, in main", out)

    def test_a_home_with_a_space_leaves_no_tail(self):
        out = bugs.scrub(
            f'File "{HOME_WIN_SPACE}\\work\\app.py", line 3',
            plugin_root=PLUGIN_ROOT, home=HOME_WIN_SPACE)
        self.assertNotIn("Mor", out)
        self.assertNotIn("Timer", out)
        self.assertNotIn("work", out)

    def test_a_path_in_the_plugin_tree_keeps_its_tree_relative_part(self):
        out = scrub(f'File "{PLUGIN_ROOT}\\cli\\bugs.py", line 9, in capture')
        self.assertIn("<plugin>/cli/bugs.py", out)
        self.assertNotIn(str(PLUGIN_ROOT.parent), out)

    def test_the_plugin_tree_also_matches_with_forward_slashes(self):
        out = scrub(f'File "{str(PLUGIN_ROOT).replace(chr(92), "/")}/cli/bugs.py"')
        self.assertIn("<plugin>/cli/bugs.py", out)
        self.assertNotIn(str(PLUGIN_ROOT.parent).replace("\\", "/"), out)

    def test_a_path_outside_the_plugin_tree_is_replaced_whole(self):
        out = scrub('File "D:\\elsewhere\\secretproj\\thing.py", line 4')
        self.assertNotIn("secretproj", out)
        self.assertNotIn("elsewhere", out)
        self.assertNotIn("thing.py", out)

    def test_a_posix_home_path_is_replaced(self):
        out = scrub(f'File "{HOME_POSIX}/code/secretproj/app.py", line 1')
        self.assertNotIn("mortimer", out)
        self.assertNotIn("secretproj", out)

    def test_a_git_bash_drive_path_is_replaced(self):
        out = scrub("cwd was /d/work/secretproj/sub and then failed")
        self.assertNotIn("secretproj", out)
        self.assertIn("and then failed", out)

    def test_a_unc_path_is_replaced(self):
        out = scrub("opened \\\\fileserver\\share\\secretproj\\a.txt ok")
        self.assertNotIn("fileserver", out)
        self.assertNotIn("secretproj", out)
        self.assertIn("ok", out)

    def test_a_tilde_path_is_replaced(self):
        out = scrub("read ~/notes/secretproj/todo.md failed")
        self.assertNotIn("secretproj", out)

    def test_the_home_directory_in_any_case_is_replaced(self):
        out = scrub(f"{HOME_WIN.lower()}\\work\\secretproj\\a.py raised")
        self.assertNotIn("mortimer", out)
        self.assertNotIn("secretproj", out)

    def test_an_unquoted_path_with_spaces_in_its_folder_names_leaves_none_of_them(self):
        """Adversarial where: the path ends at its first space and the rest of
        the folder name, with every folder below it, stays in the text."""
        rows = {
            "drive": "D:\\Garden Plans\\Plum Tree\\bed.md",
            "drive with forward slashes": "D:/Garden Plans/Plum Tree/bed.md",
            "a space in the last folder only": "D:\\Garden\\Plum Tree\\bed.md",
            "several spaces in one name": "D:\\Garden Plans of Plum\\Tree\\bed.md",
            "a numbered copy": "D:\\Garden Plans (2)\\Plum Tree\\bed.md",
            "share": "\\\\shedserver\\Garden Plans\\Plum Tree\\bed.md",
            "below the home folder": HOME_WIN + "\\Garden Plans\\Plum Tree\\bed.md",
            "another account's home folder": HOME_WIN_SPACE + "\\Garden Plans\\Plum Tree\\bed.md",
            "home folder on Linux": HOME_POSIX + "/Garden Plans/Plum Tree/bed.md",
            "home folder as a tilde": "~/Garden Plans/Plum Tree/bed.md",
            "Git Bash drive": "/d/Garden Plans/Plum Tree/bed.md",
        }
        leaks = r"(?i)garden|plans|plum|tree|shedserver|mor\b|timer|mortimer|\(2"
        for name, path in rows.items():
            with self.subTest(name):
                out = scrub(f"KeyError\nfailed reading {path} while saving\nplain next line")
                self.assertNotRegex(out, leaks)
                self.assertRegex(out, r"^KeyError\nfailed reading <path>")
                self.assertTrue(out.endswith(" while saving\nplain next line"), out)

    def test_a_quoted_path_with_spaces_is_replaced_to_its_closing_quote(self):
        """Adversarial where: only a traceback's `File "..."` is read as
        quoted, so the path an error message quotes leaves its tail."""
        single = "D:\\Garden Plans\\Plum Tree\\first bed.md"
        rows = {
            "single quotes": f"'{single}'",
            "double quotes": f'"{single}"',
            "backslashes doubled": f"{single!r}",
            "ends in a folder": "'D:\\Garden Plans\\Plum Tree'",
            "share": "'\\\\shedserver\\Garden Plans\\Plum Tree\\first bed.md'",
            "home folder": f"'{HOME_POSIX}/Garden Plans/Plum Tree/first bed.md'",
        }
        for name, quoted in rows.items():
            with self.subTest(name):
                out = scrub(f"No such file: {quoted} in step 4")
                self.assertNotRegex(out, r"(?i)garden|plans|plum|tree|first|bed|shedserver|mortimer")
                self.assertRegex(out, r"^No such file: ['\"]<path>['\"] in step 4$")

    def test_two_paths_with_spaces_in_one_line_are_both_replaced(self):
        """Adversarial where: the first path hides the second one."""
        out = scrub("copied D:\\Garden Plans\\bed.md to E:\\Plum Tree\\bed.md today")
        self.assertNotRegex(out, r"(?i)garden|plans|plum|tree")
        self.assertTrue(out.startswith("copied <path>"), out)
        self.assertTrue(out.endswith(" today"), out)

    def test_urls_and_relative_paths_survive(self):
        text = "see https://github.com/hodor/claude-compass/issues/9 and plugin/cli/bugs.py:12 or .compass/tmp/x"
        self.assertEqual(scrub(text), text)

    def test_text_with_no_path_is_unchanged(self):
        text = "KeyError: 'name' at sync.py:10 and/or a fraction 1/2"
        self.assertEqual(scrub(text), text)

    def test_scrubbing_twice_changes_nothing_more(self):
        once = scrub(f'File "{HOME_WIN}\\a\\b.py", line 1 and "{PLUGIN_ROOT}\\cli\\c.py"')
        self.assertEqual(scrub(once), once)

    def test_a_non_string_is_returned_as_an_empty_string(self):
        self.assertEqual(scrub(None), "")


class CaptureScrubTests(unittest.TestCase):
    def test_a_captured_exception_holds_no_absolute_path(self):
        root = make_vault(self)
        try:
            raise ValueError("boom")
        except ValueError as exc:
            bugs.capture_exception(root, "sync", exc)
        detail = bugs.load_all(root)[0]["detail"]
        tree = Path(bugs.__file__).resolve().parent.parent
        self.assertNotIn(str(tree), detail)
        self.assertNotIn(str(Path.home()), detail)
        self.assertIn("<plugin>/", detail)

    def test_a_manual_capture_with_a_path_in_the_message_is_scrubbed(self):
        root = make_vault(self)
        bugs.capture(root, "manual", f"failed reading {HOME_WIN}\\secretproj\\a.md", f"detail {HOME_WIN}\\secretproj\\a.md")
        record = bugs.load_all(root)[0]
        for field in ("signature", "detail"):
            self.assertNotIn("secretproj", record[field])
            self.assertNotIn("mortimer", record[field])

    def test_the_same_bug_from_two_home_directories_dedups(self):
        root = make_vault(self)
        first = bugs.capture(root, "manual", f"failed {HOME_WIN}\\a\\x.py", "d")
        second = bugs.capture(root, "manual", f"failed {HOME_POSIX}/a/x.py", "d")
        self.assertEqual(first, second)


class RecordPrivacyTests(unittest.TestCase):
    """What the record on disk holds, read as raw bytes."""

    def read_folder(self, root):
        folder = root / "tmp" / "compass-bugs"
        return "\n".join(path.read_text(encoding="utf-8") for path in folder.iterdir() if path.suffix == ".json")

    def test_a_credential_is_replaced_before_the_record_is_written(self):
        """Adversarial where: one kind of credential stays in the record, or
        only the first line of a private key goes."""
        for kind, (text, private) in make_credentials().items():
            with self.subTest(kind):
                root = make_vault(self)
                bugs.capture(root, "sync", f"refused {text} at login", f"first line\nrefused {text} at login\nlast line")
                self.assertFalse(private in self.read_folder(root), "the credential is in the record")
                record = bugs.load_all(root)[0]
                for field in ("signature", "detail"):
                    self.assertTrue("<secret>" in record[field], f"no <secret> in the {field}")
                self.assertTrue(record["detail"].startswith("first line\nrefused "))
                self.assertTrue(record["detail"].endswith(" at login\nlast line"))

    def test_an_address_is_replaced_and_what_only_looks_like_one_stays(self):
        """Adversarial where: the address of the person who runs the command
        is let through as their own, or a git remote is taken for an address."""
        root = make_vault(self)
        kept = "git@github.com:plumtree/orchard.git and logo@2x.png"
        own = "keeper" + "@" + "orchard-mail.io"
        with mock.patch.dict(os.environ, {
                "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.email", "GIT_CONFIG_VALUE_0": own}):
            bugs.capture(root, FAKE_EMAIL, f"mail to {FAKE_EMAIL} failed", f"from {own} to {FAKE_EMAIL}: {kept}")
        text = self.read_folder(root)
        self.assertFalse(FAKE_EMAIL in text or own in text, "an address is in the record")
        record = bugs.load_all(root)[0]
        self.assertEqual(record["command"], "<email>")
        self.assertEqual(record["signature"], "mail to <email> failed")
        self.assertEqual(record["detail"], f"from <email> to <email>: {kept}")

    def test_every_secret_of_a_line_is_replaced(self):
        """Adversarial where: the scan gives one finding per kind and line, so
        the second token and the second address of a line are kept."""
        root = make_vault(self)
        first, second = "ghp_" + make_noise(36), "ghp_" + make_noise(36)
        other = "keeper" + "@" + "orchard-mail.io"
        bugs.capture(root, "sync", "A", f"{first} then {second}, {FAKE_EMAIL} then {other}")
        detail = mark_kept(bugs.load_all(root)[0]["detail"], first, second, FAKE_EMAIL, other)
        self.assertEqual(detail, "<secret> then <secret>, <email> then <email>")

    def test_a_crash_message_is_cleaned_like_a_written_one(self):
        """Adversarial where: the text of an exception goes to the record by a
        way of its own, uncleaned."""
        root = make_vault(self)
        try:
            raise ValueError(f"refused {FAKE_TOKEN} of {FAKE_EMAIL} in D:\\Garden Plans\\Plum Tree\\bed.md")
        except ValueError as exc:
            bugs.capture_exception(root, "sync", exc)
        last = bugs.load_all(root)[0]["detail"].rstrip("\n").split("\n")[-1]
        self.assertEqual(mark_kept(last, FAKE_TOKEN, FAKE_EMAIL), "ValueError: refused <secret> of <email> in <path>")

    def test_one_bug_with_two_different_secrets_is_one_record(self):
        """Adversarial where: the fingerprint is computed from the raw text, so
        each new token makes a new bug and the name depends on a secret."""
        root = make_vault(self)
        names = {bugs.capture(root, "sync", f"refused ghp_{make_noise(36)}", "d") for _ in range(2)}
        self.assertEqual(len(names), 1)
        self.assertEqual(bugs.load_all(root)[0]["count"], 2)


class FilePayloadTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        original = file_bugs._gh
        self.addCleanup(setattr, file_bugs, "_gh", original)

        def fake_gh(args):
            self.calls.append(args)
            if args[1] == "list":
                return (0, "[]", "")
            if args[1] == "create":
                return (0, "https://github.com/hodor/claude-compass/issues/10", "")
            return (1, "", "?")

        file_bugs._gh = fake_gh

    def run_cmd(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = file_bugs.run(list(args))
        return code, out.getvalue(), err.getvalue()

    def deny(self):
        """Put DENYLIST_TERM on the private denylist."""
        Path(os.environ["COMPASS_PRIVATE_DENYLIST"]).write_text(DENYLIST_TERM + "\n", encoding="utf-8")

    def created(self):
        return [c for c in self.calls if c[1] == "create"]

    def posted_text(self):
        return "\n".join(" ".join(c) for c in self.created())

    def test_an_old_unscrubbed_record_is_scrubbed_before_it_is_posted(self):
        root = make_vault(self)
        write_raw_record(
            root, "aa11bb22", "sync", "KeyError at sync.py:10",
            f'Traceback\n  File "{HOME_WIN}\\work\\secretproj\\sync.py", line 10\nKeyError')
        code, _out, _err = self.run_cmd("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.created()), 1)
        posted = self.posted_text()
        self.assertNotIn("secretproj", posted)
        self.assertNotIn("mortimer", posted)
        self.assertNotIn("Users", posted)

    def test_the_posted_text_holds_no_path_from_the_real_home(self):
        root = make_vault(self)
        try:
            raise RuntimeError("x")
        except RuntimeError as exc:
            bugs.capture_exception(root, "sync", exc)
        self.run_cmd("--apply")
        self.assertEqual(len(self.created()), 1)
        self.assertNotIn(str(Path.home()), self.posted_text())

    def test_the_dry_run_shows_exactly_what_apply_posts(self):
        root = make_vault(self)
        write_raw_record(
            root, "cc33dd44", "sync", "KeyError at sync.py:10",
            f'  File "{HOME_WIN}\\work\\secretproj\\sync.py", line 10\nKeyError: oops')
        _code, dry_out, _err = self.run_cmd()
        self.assertEqual(self.created(), [])
        self.run_cmd("--apply")
        args = self.created()[0]
        title = args[args.index("--title") + 1]
        body = args[args.index("--body") + 1]
        self.assertIn(title, dry_out)
        self.assertIn(body.strip(), dry_out)
        self.assertNotIn("secretproj", dry_out)

    def test_a_dry_run_posts_nothing_and_marks_nothing(self):
        root = make_vault(self)
        bugs.capture(root, "sync", "A", "x")
        code, out, _err = self.run_cmd()
        self.assertEqual(code, 0)
        self.assertEqual(self.created(), [])
        self.assertIn("would file", out)
        self.assertFalse(bugs.load_all(root)[0]["filed"])

    def test_private_text_in_a_raw_record_is_never_posted_or_printed(self):
        """Adversarial where: a record an older Compass wrote with a credential
        or an address in it goes to the tracker, or to the screen, as it is."""
        rows = {
            "a token in the detail": ("A", f"auth failed with {FAKE_TOKEN}", FAKE_TOKEN),
            "an address in the detail": ("A", f"sent to {FAKE_EMAIL} failed", FAKE_EMAIL),
            "a token in the signature": (f"bad {FAKE_TOKEN}", "plain detail", FAKE_TOKEN),
        }
        for name, (signature, detail, private) in rows.items():
            for flags in ([], ["--apply"]):
                with self.subTest(name, flags=flags):
                    root = make_vault(self)
                    write_raw_record(root, "aa11bb22", "sync", signature, detail)
                    self.calls.clear()
                    _code, out, err = self.run_cmd(*flags)
                    self.assertIn("aa11bb22", out + err)
                    self.assertFalse(private in self.posted_text(), "the private text was posted")
                    self.assertFalse(private in out + err, "the private text was printed")

    def test_a_denylist_term_refuses_the_post_without_printing_it(self):
        root = make_vault(self)
        self.deny()
        bugs.capture(root, "sync", "A", f"crash while building {DENYLIST_TERM}")
        code, out, err = self.run_cmd("--apply")
        self.assertEqual(self.created(), [])
        self.assertNotEqual(code, 0)
        self.assertIn("denylist", out + err)
        self.assertFalse(bugs.load_all(root)[0]["filed"])
        self.assertNotIn(DENYLIST_TERM, out + err)

    def test_the_dry_run_reports_a_refusal_and_never_prints_the_secret(self):
        root = make_vault(self)
        self.deny()
        bugs.capture(root, "sync", "A", f"crash while building {DENYLIST_TERM}")
        code, out, err = self.run_cmd()
        self.assertEqual(code, 0)
        self.assertIn("would refuse", out)
        self.assertNotIn(DENYLIST_TERM, out + err)

    def test_one_refused_bug_does_not_block_a_clean_one(self):
        root = make_vault(self)
        self.deny()
        bugs.capture(root, "sync", "A", f"crash while building {DENYLIST_TERM}")
        bugs.capture(root, "validate", "B", "plain failure")
        self.run_cmd("--apply")
        self.assertEqual(len(self.created()), 1)
        self.assertIn("validate", self.posted_text())
        filed = {r["command"]: r["filed"] for r in bugs.load_all(root)}
        self.assertEqual(filed, {"sync": False, "validate": True})

    def test_a_clean_bug_still_files(self):
        root = make_vault(self)
        bugs.capture(root, "sync", "A", "ordinary failure at sync.py:10")
        code, _out, _err = self.run_cmd("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.created()), 1)
        self.assertTrue(bugs.load_all(root)[0]["filed"])


if __name__ == "__main__":
    unittest.main()
