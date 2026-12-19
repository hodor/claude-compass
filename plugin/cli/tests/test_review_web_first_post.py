"""Post-build tests for the browser as the first review surface, for what only
the written code reveals: what `webbrowser.get()` returns on a headless Linux
session, which per-user editor extension the automatic install and
`compass review --editor` put in the user's editor once the browser leads the
surface order, the reason a machine with no browser gives, and the order a
request that names no surface is resolved in.

Adversarial themes: a console-only browser taken for a browser; an extension
installed for an editor the review never goes to, or left out for the editor
it does go to; a missing browser that leaves the human no word on why a review
did not open; a request with no surface placed by the browser's folder instead
of the editor's.

No browser is opened and no editor starts: the stand-ins of
`test_review_web_first.py` replace the browser's delivery, opener and service,
and the editor fakes stand in for VS Code, Cursor and Obsidian.
"""

import json
import os
import sys
import tempfile
import unittest
import webbrowser
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import reviewlib  # noqa: E402
import test_review_vscode as vs  # noqa: E402
import test_review_web_first as wf  # noqa: E402


class ConsoleBrowser(unittest.TestCase):
    def test_a_console_only_browser_is_not_a_browser_for_the_review_page(self):
        """Adversarial where: on a headless Linux session with `TERM` set,
        `webbrowser.get()` returns a text browser (lynx, w3m, links, elinks,
        www-browser); `find_browser` takes it for a browser, so a review
        opens in a program that cannot show the page, blocks the terminal until
        it exits, and the Markdown editors are never offered the document."""
        rows = (
            ("lynx", webbrowser.GenericBrowser("lynx"), False),
            ("w3m", webbrowser.GenericBrowser("w3m"), False),
            ("links", webbrowser.GenericBrowser("links"), False),
            ("www-browser", webbrowser.GenericBrowser("www-browser"), False),
            ("elinks", webbrowser.Elinks("elinks"), False),
            ("firefox", webbrowser.Mozilla("firefox"), True),
            ("chrome", webbrowser.Chrome("google-chrome"), True),
            ("a background firefox", webbrowser.BackgroundBrowser("firefox"), True),
            ("xdg-open, which hands the page to the desktop's browser", webbrowser.GenericBrowser("xdg-open"), True),
        )
        web = wf.web_module()
        with tempfile.TemporaryDirectory() as tmp:
            document = Path(tmp) / "project" / ".compass" / "specs" / "SPEC-001-x.md"
            document.parent.mkdir(parents=True)
            document.write_text("# X\n", encoding="utf-8")
            for label, browser, expected in rows:
                with self.subTest(label), mock.patch.object(webbrowser, "get", lambda *a, **k: browser):
                    self.assertEqual(bool(wf.REAL_FIND_BROWSER()), expected)
                    context, reason = web.configuration(document)
                    self.assertEqual(context is not None, expected, reason)


class AutomaticInstall(wf.WebFirst):
    def test_the_automatic_install_puts_the_extension_in_the_editor_the_review_goes_to(self):
        """Adversarial where: with the browser first, the update installs an
        extension into the user's VS Code or Cursor for a project whose
        reviews open in the browser, or skips it for the editor a machine with
        no browser (or a project naming one) really sends the review to, so
        the first review waits on a missing extension."""
        rows = (
            ("a browser and no setting", None, True, ("code",), None),
            ("no browser and no setting", None, False, ("code",), "vscode"),
            ("web named, no browser", "web", False, ("code",), "vscode"),
            ("web named, a browser", "web", True, ("code",), None),
            ("vscode named, a browser", "vscode", True, ("code",), "vscode"),
            ("cursor named, both on the path", "cursor", True, ("code", "cursor"), "cursor"),
            ("web named, no browser, both on the path", "web", False, ("code", "cursor"), "vscode"),
        )
        with self.fakes():
            for label, setting, browser, commands, installed_in in rows:
                with self.subTest(label):
                    self.has_browser = browser
                    self.arrange(setting, commands, extension=False, prefers=setting not in (None, "web"))
                    reviewlib.install(self.vault, automatic=True)
                    by_update = self.installers()
                    self.arrange(setting, commands, extension=False, prefers=setting not in (None, "web"))
                    surface, _, reason = reviewlib.choose(self.spec)
                    by_review = self.installers()
                    self.assertEqual(by_update, by_review, f"update: {by_update}; review: {by_review}; {reason}")
                    self.assertEqual(by_update, {vs.COMMANDS[installed_in]} if installed_in else set())
                    self.assertEqual(surface.NAME if surface else None, installed_in or "web")

    def installers(self):
        """The editor commands that were asked to install an extension."""
        return {vs._stem(list(args)) for args, _ in self.launched
                if not isinstance(args, str) and "--install-extension" in args}


class EditorFlag(wf.WebFirst):
    def test_editor_flag_installs_the_extension_for_a_project_that_has_a_browser(self):
        """Adversarial where: the automatic install no longer installs VS Code
        and Cursor extensions for a project with a browser, and the explicit
        `compass review --editor vscode|cursor` was folded into that rule, so
        the human who asked for the editor gets the setting and no extension."""
        with self.fakes():
            for name, command in (("vscode", "code"), ("cursor", "cursor")):
                with self.subTest(name):
                    self.has_browser = True
                    self.arrange(None, (command,), extension=False)
                    code, out, err = self.review("--editor", name)
                    self.assertEqual(code, 0, out + err)
                    self.assertEqual(self.ops().count("install"), 1, self.launched)
                    self.assertEqual(self.next_review(), name)
                    self.assertEqual(self.delivered, [])


class NoBrowserReason(wf.WebFirst):
    def test_a_review_with_no_browser_and_no_editor_says_the_browser_is_missing(self):
        """Adversarial where: a machine with no browser prints
        `not configured:` with the reason of the last surface asked, such as a
        missing `.compass` folder or an editor's setup step, so the human is
        never told that the page cannot open because there is no browser."""
        with self.fakes():
            for setting in (None, "web"):
                with self.subTest(setting=setting):
                    self.has_browser = False
                    self.arrange(setting)
                    surface, _, reason = reviewlib.choose(self.spec)
                    self.assertIsNone(surface)
                    self.assertIn("browser", reason)
                    code, out, _ = self.review(str(self.spec), "--no-wait")
                    self.assertEqual(code, 1, out)
                    self.assertTrue(out.startswith("not configured:"), out)
                    self.assertIn("browser", out)
            self.arrange("web")
            status, detail, fix = reviewlib.editor_report(self.vault)
            self.assertEqual(status, "WARN", detail)
            self.assertIn("browser", detail)
            self.assertTrue(fix)


class RequestWithNoSurface(wf.WebFirst):
    def test_a_request_with_no_surface_is_placed_by_the_obsidian_vault_before_the_browser(self):
        """Adversarial where: a request written with no `surface` (by an older
        Compass) is placed by the browser first now that `web` leads
        `SURFACES`; with the Obsidian vault at the project folder the file is
        relative to that vault, the browser reads it under `.compass` twice,
        and the document is not found as under review."""
        self.arrange(None)
        (self.project / ".obsidian").mkdir()
        request = {"id": "20260101T000000-aaaaaa", "file": ".compass/specs/SPEC-001-x.md"}
        path = self.vault / "tmp" / "review" / f"{request['id']}.request.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(request), encoding="utf-8")
        self.assertEqual(reviewlib.under_review(self.vault, self.spec), request)


if __name__ == "__main__":
    unittest.main()
