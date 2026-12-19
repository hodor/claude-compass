"""Tests for how `find_browser` treats text-mode browsers and how `compass
doctor` reports a machine whose only browser is one.

Adversarial themes: a console browser matched by a name that carries a path, an
upper-case name or an `.exe` suffix, a GUI browser swept up by a substring of a
console browser's name, and a doctor run whose web row stays healthy when the
only browser cannot render the review page.

No browser is started: `webbrowser.get` answers with stand-in objects.
"""

import io
import json
import os
import sys
import unittest
import webbrowser
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_doctor as td  # noqa: E402
from commands import doctor  # noqa: E402
from review_surfaces import web  # noqa: E402


class Named:
    """A `webbrowser` controller reduced to its `name`."""

    def __init__(self, name):
        self.name = name


class FindBrowser(unittest.TestCase):
    def test_find_browser_refuses_exactly_the_console_browsers(self):
        """Adversarial where: a console browser is matched only by its bare
        lower-case name, so a full path, upper case or `.exe` suffix hands the
        review page to a terminal browser, or a GUI browser whose name or
        directory merely contains a console browser's name is refused."""
        refused = ("lynx", "w3m", "links", "elinks", "www-browser", "/usr/bin/lynx", "LYNX",
                   "Links.EXE", "C:/Tools/w3m.exe", "/usr/local/bin/www-browser")
        kept = ("firefox", "google-chrome", "chrome-links", "/opt/lynx/firefox", "/usr/lib/w3m/chromium",
                "xlinks", "lynx-gui", "windows-default", "linksys-viewer.exe")
        for name in refused:
            with self.subTest(refused=name), mock.patch("webbrowser.get", return_value=Named(name)):
                self.assertIsNone(web.find_browser())
        for name in kept:
            with self.subTest(kept=name):
                controller = Named(name)
                with mock.patch("webbrowser.get", return_value=controller):
                    self.assertIs(web.find_browser(), controller)

    def test_find_browser_keeps_a_controller_with_no_usable_name(self):
        """Adversarial where: a controller with no `name`, or a `None` one, is
        read as a console browser or raises, so a machine whose browser object
        is nameless reads as having none."""
        for label, controller in (("no attribute", object()), ("none", Named(None)), ("empty", Named(""))):
            with self.subTest(label), mock.patch("webbrowser.get", return_value=controller):
                self.assertIs(web.find_browser(), controller)

    def test_find_browser_still_answers_none_when_webbrowser_raises(self):
        """Adversarial where: the console check runs before the lookup is known
        to have succeeded, so `webbrowser.Error` escapes instead of reading as
        no browser."""
        with mock.patch("webbrowser.get", side_effect=webbrowser.Error("no runnable browser")):
            self.assertIsNone(web.find_browser())


class DoctorWithOnlyAConsoleBrowser(unittest.TestCase):
    def doctor_rows(self, controller):
        project = td.make_project(self)
        td.build_complete_install(project)
        old = os.environ.get("CLAUDE_PROJECT_DIR")
        os.environ["CLAUDE_PROJECT_DIR"] = str(project)
        self.addCleanup(lambda: os.environ.__setitem__("CLAUDE_PROJECT_DIR", old) if old is not None
                        else os.environ.pop("CLAUDE_PROJECT_DIR", None))
        out = io.StringIO()
        with mock.patch("webbrowser.get", return_value=controller), redirect_stdout(out):
            code = doctor.run(["--json"])
        return code, [row for row in json.loads(out.getvalue())["checks"] if "web" == row["check"].split()[0].lower()
                      or "browser" in row["detail"]]

    def test_doctor_warns_on_a_machine_whose_only_browser_is_a_console_one(self):
        """Adversarial where: the web row reads "starts with the first review"
        on a machine whose only browser is text-mode, so a project whose
        reviews cannot render passes the checkup unremarked; the WARN must
        not flip the exit code."""
        code, rows = self.doctor_rows(Named("lynx"))
        self.assertEqual(code, 0)
        self.assertTrue(rows, "no row names the browser")
        self.assertTrue(any(r["status"] == "WARN" and "no browser" in r["detail"] for r in rows), rows)

    def test_doctor_reads_a_gui_browser_as_healthy(self):
        """Adversarial where: the no-browser wording appears whenever a browser
        controller exists but is not a console one."""
        _, rows = self.doctor_rows(Named("chrome-links"))
        self.assertFalse(any("no browser" in r["detail"] for r in rows), rows)


if __name__ == "__main__":
    unittest.main()
