"""Tests for the doctor wording on a machine with no browser: the review editor
row and the web row name the missing browser as the reason reviews open in a
Markdown editor, and the web row warns when no Markdown editor can take them.

Adversarial themes: a row that names the Markdown editor with no word on why the
browser was skipped, a web row that reads as healthy with no browser and no
editor, a web row that changes when a browser exists, and a pending Obsidian
step that loses the reason.

No browser is opened and no service starts: the browser lookup and the editor
fakes are the ones of `test_review_web_first.py`.
"""

import os
import sys
import unittest
import webbrowser
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import reviewlib  # noqa: E402
import test_review_web_first as wf  # noqa: E402

NO_BROWSER = "because this machine has no browser"


class NoBrowserRows(wf.WebFirst):
    def test_an_editor_still_to_install_names_the_missing_browser(self):
        """Adversarial where: the row says reviews open in VS Code and that its
        add-on installs on the first review, with no word on the browser."""
        with self.fakes():
            for setting in (None, "web"):
                with self.subTest(f"setting {setting}"):
                    self.arrange(setting, ("code",), extension=False)
                    status, detail, _ = reviewlib.editor_report(self.vault)
                    self.assertEqual(status, "OK", detail)
                    self.assertIn("reviews open in vscode", detail)
                    self.assertIn(NO_BROWSER, detail)
                    self.assertIn("installs on the first review", detail)

    def test_a_pending_obsidian_step_names_the_missing_browser(self):
        """Adversarial where: the step warning for an Obsidian folder Obsidian
        does not list drops the reason the browser was skipped."""
        with self.fakes():
            self.arrange("web", (), extension=False, obsidian="unlisted")
            status, detail, fix = reviewlib.editor_report(self.vault)
            self.assertEqual(status, "WARN", detail)
            self.assertIn("obsidian", detail)
            self.assertIn(NO_BROWSER, detail)
            self.assertTrue(fix)

    def test_the_web_row_says_the_browser_is_missing_and_where_reviews_go(self):
        """Adversarial where: the row reads "starts with the first review" and
        OK on a machine that cannot start one, or names no editor."""
        web = wf.web_module()
        with self.fakes():
            for obsidian, commands in (("listed", ()), ("none", ("code",))):
                with self.subTest(f"obsidian {obsidian}, path {commands}"):
                    self.arrange("web", commands, extension=True, obsidian=obsidian)
                    status, detail, fix = web.doctor(self.vault)
                    expected = "obsidian" if obsidian == "listed" else "vscode"
                    self.assertEqual((status, fix), ("OK", None), detail)
                    self.assertIn("this machine has no browser", detail)
                    self.assertIn(f"reviews open in {expected}", detail)

    def test_the_web_row_warns_when_no_browser_and_no_editor_can_take_reviews(self):
        """Adversarial where: the row stays OK with no browser and no Markdown
        editor, so a project whose reviews go nowhere reads as healthy."""
        web = wf.web_module()
        with self.fakes():
            for setting in (None, "web"):
                with self.subTest(f"setting {setting}"):
                    self.arrange(setting, (), extension=False)
                    status, detail, fix = web.doctor(self.vault)
                    self.assertEqual(status, "WARN", detail)
                    self.assertIn("no browser", detail)
                    self.assertTrue(fix)

    def test_the_web_row_is_unchanged_when_a_browser_exists(self):
        """Adversarial where: the browser wording leaks into the row of a
        machine that has a browser."""
        web = wf.web_module()
        self.has_browser = True
        with self.fakes():
            self.arrange("web", (), extension=False)
            self.assertEqual(web.doctor(self.vault), ("OK", "starts with the first review", None))


class FlaggedConsoleBrowsers(unittest.TestCase):
    def test_a_console_browser_given_with_flags_is_not_a_browser_and_a_gui_one_is(self):
        """Adversarial where: a `BROWSER` value such as `lynx -dump` or a quoted
        path with flags reads as a browser because only the whole command was
        compared with the program names, or a graphical browser with flags is
        refused."""
        rows = (
            ("lynx -dump", False),
            ("w3m -no-cookie", False),
            ("/usr/bin/elinks -dump", False),
            ('"C:/Program Files/lynx/lynx.exe" -dump', False),
            ("C:\\tools\\w3m.exe -v", False),
            ("LYNX -dump", False),
            ("lynx -dump 'unclosed", False),
            ("firefox -new-tab", True),
            ("/usr/bin/firefox -new-tab %s", True),
            ('"C:/Program Files/Mozilla Firefox/firefox.exe" -new-tab', True),
            ("xdg-open", True),
            ("mylynx -dump", True),
        )
        for command, expected in rows:
            with self.subTest(command), mock.patch.object(
                    webbrowser, "get", lambda *a, _b=webbrowser.GenericBrowser(command), **k: _b):
                self.assertEqual(bool(wf.REAL_FIND_BROWSER()), expected)


if __name__ == "__main__":
    unittest.main()
