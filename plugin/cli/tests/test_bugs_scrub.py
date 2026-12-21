"""Tests for scrubbing and privacy-scanning a bug before it leaves the machine.

A captured bug can hold a traceback with absolute file paths, and `compass
file-bugs --apply` posts it to a public issue tracker. Adversarial themes: a
home directory surviving in a traceback line, a path with a space leaving its
tail behind, a scrub that eats URLs or relative paths, an old record captured
before scrubbing existed reaching the tracker raw, a dry run that shows
something other than what `--apply` posts, a secret or an address reaching the
tracker because the scan was skipped, and a refusal that prints the secret it
refused.
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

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
FAKE_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
FAKE_EMAIL = "mortimer" + "@" + "mailhost-example.io"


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

    def test_a_token_in_the_detail_refuses_the_post(self):
        root = make_vault(self)
        bugs.capture(root, "sync", "A", f"auth failed with {FAKE_TOKEN}")
        code, out, err = self.run_cmd("--apply")
        self.assertEqual(self.created(), [])
        self.assertNotEqual(code, 0)
        self.assertFalse(bugs.load_all(root)[0]["filed"])
        self.assertIn("token", out + err)
        self.assertNotIn(FAKE_TOKEN, out + err)

    def test_an_email_address_in_the_detail_refuses_the_post(self):
        root = make_vault(self)
        bugs.capture(root, "sync", "A", f"sent to {FAKE_EMAIL} failed")
        code, out, err = self.run_cmd("--apply")
        self.assertEqual(self.created(), [])
        self.assertNotEqual(code, 0)
        self.assertIn("email", out + err)
        self.assertNotIn(FAKE_EMAIL, out + err)

    def test_a_token_in_the_signature_refuses_the_post(self):
        root = make_vault(self)
        bugs.capture(root, "sync", f"bad {FAKE_TOKEN}", "plain detail")
        self.run_cmd("--apply")
        self.assertEqual(self.created(), [])

    def test_a_denylist_term_refuses_the_post_without_printing_it(self):
        root = make_vault(self)
        deny = Path(os.environ["COMPASS_PRIVATE_DENYLIST"])
        deny.write_text("zorblax-codename\n", encoding="utf-8")
        bugs.capture(root, "sync", "A", "crash while building zorblax-codename")
        code, out, err = self.run_cmd("--apply")
        self.assertEqual(self.created(), [])
        self.assertNotEqual(code, 0)
        self.assertIn("denylist", out + err)
        self.assertNotIn("zorblax-codename", out + err)

    def test_the_dry_run_reports_a_refusal_and_never_prints_the_secret(self):
        root = make_vault(self)
        bugs.capture(root, "sync", "A", f"auth failed with {FAKE_TOKEN}")
        code, out, err = self.run_cmd()
        self.assertEqual(code, 0)
        self.assertIn("would refuse", out)
        self.assertNotIn(FAKE_TOKEN, out + err)

    def test_one_refused_bug_does_not_block_a_clean_one(self):
        root = make_vault(self)
        bugs.capture(root, "sync", "A", f"auth failed with {FAKE_TOKEN}")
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
