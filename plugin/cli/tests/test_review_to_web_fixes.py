"""Tests for three defects around moving a project to the browser: an update
that writes its stale copy of plugin.yaml back over the move, an Open control
that cannot start the editor `markdown_editor: cursor` names, and a doctor row
that says reviews go to the terminal on a browserless machine whose Markdown
editor installs its add-on on the first review.

Adversarial themes: the move undone by the version or commit rewrite in the
local-source path and in the remote path; a notice that repeats on every
update; Cursor missing from the Open control or launched without its own
command; a missing `cursor` command that starts something else; a WARN row
for an editor the first review sets up.
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import review_surfaces  # noqa: E402
import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
import test_review_editor_to_web as tw  # noqa: E402
import test_review_web_first as wf  # noqa: E402
import test_self_update as su  # noqa: E402
from commands import self_update  # noqa: E402

MOVED = "reviews now open in your browser"


class UpdateKeepsTheMove(su.SelfUpdateFixture):
    """A project on `review_editor: cursor` ends on `web` with the old editor
    kept as `markdown_editor`, whichever way the update records its version."""

    def setUp(self):
        super().setUp()
        tw.browser_stand_ins(self, lambda: True)
        self.forbid_network()

    @staticmethod
    def add_review_assets(src):
        """Give the source tree the review add-on files an apply installs from."""
        plugin_dir = src / "obsidian" / "compass-review"
        plugin_dir.mkdir(parents=True, exist_ok=True)
        for name in ("main.js", "manifest.json", "styles.css", "notes.js", "widgets/index.js", "character.js"):
            (plugin_dir / name).parent.mkdir(parents=True, exist_ok=True)
            (plugin_dir / name).write_text(f"// {name}", encoding="utf-8")
        fountain = Path(__file__).resolve().parents[2] / "obsidian" / "fountain"
        shutil.copytree(fountain, src / "obsidian" / "fountain", dirs_exist_ok=True)
        return src

    def add_editor_line(self):
        with open(self.vault / "meta" / "plugin.yaml", "a", encoding="utf-8", newline="") as handle:
            handle.write("review_editor: cursor\n")

    def assert_moved_once(self, result, version):
        lines = self.plugin_yaml().splitlines()
        self.assertEqual([line for line in lines if line.startswith("review_editor")], ["review_editor: web"])
        self.assertEqual([line for line in lines if line.startswith("markdown_editor")], ["markdown_editor: cursor"])
        self.assertIn(f"  version: {version}", lines)
        self.assertIn("keep me verbatim", self.plugin_yaml())
        self.assertIn(tw.change_line("cursor"), result["notice"])

    def test_a_local_source_with_a_new_version_keeps_the_move(self):
        """Adversarial where: the version bump rewrites the text read before
        the apply, restoring `review_editor: cursor` and dropping
        `markdown_editor`, so every update says it moved the project again."""
        src = self.add_review_assets(su.make_plugin_tree(self.project / "plugin", version="0.9.1"))
        self.write_plugin_yaml(source=str(src))
        self.add_editor_line()
        result = self.perform(force=True)
        self.assert_moved_once(result, "0.9.1")
        again = self.perform(force=True)
        self.assertNotIn(MOVED, again.get("notice") or "")
        self.assertEqual(self.plugin_yaml().count("markdown_editor"), 1)

    def test_a_remote_update_with_a_new_commit_keeps_the_move(self):
        """Adversarial where: the commit and version rewrite of a remote
        update writes the stale text back over the move."""
        self.write_plugin_yaml(source=str(self.project.parent / "somewhere-else"), commit="old111")
        self.add_editor_line()
        self.add_review_assets(self.external_src)
        self.fake_remote(sha="new222")
        result = self.perform(force=True)
        self.assertEqual(result["status"], "updated")
        self.assert_moved_once(result, "9.9.9")
        self.assertIn("commit: new222", self.plugin_yaml())
        self.fake_remote(sha="new333")
        again = self.perform(force=True)
        self.assertNotIn(MOVED, again.get("notice") or "")


class OpenControlStartsCursor(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = self.tmp / ".compass"
        (self.vault / "meta").mkdir(parents=True)
        self.record = self.vault / "plans" / "PLAN-001-x.md"

    def test_cursor_opens_the_record_in_a_reused_window_and_a_missing_command_is_refused(self):
        """Adversarial where: `markdown_editor: cursor`, which `to_web` writes,
        answers 422 from the Open button; the launch uses the `code` command;
        or a machine without `cursor` on the PATH starts something else."""
        (self.vault / "meta" / "plugin.yaml").write_text("markdown_editor: cursor\n", encoding="utf-8")
        with mock.patch.object(reviewserve.shutil, "which", lambda name: f"/bin/{name}" if name == "cursor" else None):
            kind, target = reviewserve.editor_launch(self.vault, self.record)
        self.assertEqual((kind, target), ("command", ["/bin/cursor", "--reuse-window", str(self.record)]))
        with mock.patch.object(reviewserve.shutil, "which", lambda name: "/bin/code" if name == "code" else None):
            with self.assertRaises(reviewserve.Refusal) as caught:
                reviewserve.editor_launch(self.vault, self.record)
        self.assertEqual(caught.exception.status, 422)
        self.assertIn("cursor", caught.exception.text)


class BrowserlessDoctorRow(wf.WebFirst):
    def test_an_editor_that_installs_on_the_first_review_can_take_reviews(self):
        """Adversarial where: the web row warns that reviews are asked in the
        terminal when the named editor's add-on is not installed yet, though
        the first review installs it and opens the editor."""
        web = wf.web_module()
        with self.fakes():
            for name in ("vscode", "cursor"):
                with self.subTest(name):
                    self.arrange(name, ("code", "cursor"), extension=False, prefers=True)
                    editor_status, editor_detail, _ = reviewlib_report(self.vault)
                    self.assertEqual(editor_status, "WARN", editor_detail)
                    self.assertIn("first review installs it", editor_detail)
                    status, detail, fix = web.doctor(self.vault)
                    self.assertEqual((status, fix), ("OK", None), detail)
                    self.assertIn("no browser", detail)
                    self.assertIn(name, detail)


class MovedProjectKeepsItsEditor(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = self.tmp / ".compass"
        (self.vault / "meta").mkdir(parents=True)
        self.path = self.vault / "meta" / "plugin.yaml"

    def test_an_empty_markdown_editor_value_is_unset_and_gets_the_old_editor(self):
        """Adversarial where: a `markdown_editor` line holding nothing, `null`
        or `~` counts as set, so the move loses the old editor while the
        notice says the Markdown opens in it; or the line is added a second
        time."""
        for label, held in (("null", "null"), ("tilde", "~"), ("blank", ""), ("empty quotes", '""')):
            with self.subTest(label):
                self.path.write_bytes(f"review_editor: obsidian\nmarkdown_editor: {held}\nz: 1\n".encode())
                self.assertEqual(reviewlib.to_web(self.vault), tw.change_line("obsidian"))
                self.assertEqual(reviewlib.markdown_editor(self.vault), "obsidian")
                self.assertEqual(self.path.read_bytes(),
                                 b"review_editor: web\nmarkdown_editor: obsidian\nz: 1\n")

    def test_editor_names_are_read_without_regard_to_case_everywhere(self):
        """Adversarial where: `review_editor: Obsidian` moves to the browser
        in `to_web` but the selection and the doctor row see an unknown
        editor, or the kept `markdown_editor` keeps its capitals."""
        self.path.write_bytes(b"review_editor: VSCode\nmarkdown_editor: Cursor\n")
        self.assertEqual(reviewlib.review_editor(self.vault), "vscode")
        self.assertEqual(reviewlib.markdown_editor(self.vault), "cursor")
        self.assertIsNotNone(review_surfaces.named(reviewlib.review_editor(self.vault)))
        self.assertNotEqual(reviewlib.editor_report(self.vault)[0], "FAIL")
        self.assertEqual(reviewlib.to_web(self.vault), tw.change_line("vscode"))
        self.assertEqual(self.path.read_bytes(), b"review_editor: web\nmarkdown_editor: Cursor\n")


def reviewlib_report(vault):
    import reviewlib

    return reviewlib.editor_report(vault)


if __name__ == "__main__":
    unittest.main()
