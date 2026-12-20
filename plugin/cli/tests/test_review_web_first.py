"""Tests for the browser as the first review surface: `web` leads the surface
order, a review of a document inside `.compass` opens in the browser unless the
project names a Markdown editor, `compass review --editor` writes and removes
the Markdown preference line, and a machine with no browser, or a document
outside `.compass`, goes to the first Markdown editor that shows it.

The interface these tests hold the builder to.

    review_surfaces.SURFACES        `web` first, then obsidian, vscode, cursor.
    review_surfaces.web.find_browser()
                                    the browser `webbrowser.get()` finds, or a
                                    falsy value when `webbrowser.get()` raises
                                    `webbrowser.Error`; never raises.
    review_surfaces.web.configuration(document)
                                    `({"root": <folder holding .compass>}, None)`
                                    when `document` sits below a `.compass`
                                    folder and a browser is found, whatever
                                    `review_editor` says; else `(None, <reason>)`.
    reviewlib.prefers_markdown(vault)
                                    true when plugin.yaml holds the top-level
                                    line `review_prefers: markdown`.
    compass review --editor <obsidian|vscode|cursor>
                                    writes `review_editor: <name>` and the line
                                    `review_prefers: markdown` beside it.
    compass review --editor web     writes `review_editor: web` and removes the
                                    `review_prefers: markdown` line, every other
                                    line kept byte for byte.

Adversarial themes: a preference line that is not removed or that takes a
lookalike line with it, a second preference line from a repeated run, a line
glued to the last line of a file with no final newline, line endings mixed by
an added line; `web` offered when no browser exists; a document outside
`.compass` pushed into the browser; the doctor row naming a surface delivery
does not use; the suite opening a real browser or starting a service.

No browser is opened and no service starts: every test installs its own
browser lookup and replaces `web.deliver`, `web.open_browser` and
`web.prepare` with recorders, and the editor fakes of
`test_review_editor_selection.py` stand in for VS Code, Cursor and Obsidian.
"""

import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
import webbrowser
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import review_surfaces  # noqa: E402
import reviewlib  # noqa: E402
import test_review_editor_selection as sel  # noqa: E402
import test_review_vscode as vs  # noqa: E402
from test_review_needs_page import allow_records_alone  # noqa: E402
from review_surfaces import obsidian as obsidian_surface  # noqa: E402

TESTS_DIR = Path(__file__).resolve().parent
PREFERENCE = "review_prefers: markdown"
CONTROLLER = object()
OPENS_IN = re.compile(r"^reviews open in (\w+)")
EDITOR_OR_PREFERENCE = re.compile(r"^review_(editor|prefers):")


def web_module():
    return importlib.import_module("review_surfaces.web")


REAL_FIND_BROWSER = getattr(web_module(), "find_browser", None)


class WebFirst(sel.Selection):
    """The editor fakes and Obsidian vault list of the shared-rule tests, with
    a browser lookup that answers from `self.has_browser` and recorders in
    place of the browser surface's delivery, browser opener and service."""

    def setUp(self):
        super().setUp()
        allow_records_alone(self)
        self.has_browser = False
        self.delivered = []
        self.browser_opened = []
        web = web_module()
        stand_ins = (
            ("find_browser", lambda: CONTROLLER if self.has_browser else None, True),
            ("deliver", lambda *args, **kwargs: self.delivered.append(args), False),
            ("open_browser", self.browser_opened.append, False),
            ("prepare", lambda *args, **kwargs: "web: stand-in", False),
        )
        for attr, value, create in stand_ins:
            patcher = mock.patch.object(web, attr, value, create=create)
            patcher.start()
            self.addCleanup(patcher.stop)

    def yaml_text(self):
        return self.plugin_yaml.read_bytes().decode("utf-8")

    def request_surfaces(self):
        return [json.loads(p.read_text(encoding="utf-8"))["surface"] for p in self.requests()]

    def next_review(self, document=None):
        """Send one review with no wait; the surface its request names."""
        for stale in self.requests():
            stale.unlink()
        code, out, err = self.review(str(document or self.spec), "--no-wait")
        self.assertEqual(code, 0, out + err)
        surfaces = self.request_surfaces()
        self.assertEqual(len(surfaces), 1, out)
        return surfaces[0]

    def commit(self, *paths):
        for args in (["add", *map(str, paths)], ["commit", "-q", "-m", "more"]):
            vs.REAL_RUN(["git", *args], cwd=self.project, check=True, capture_output=True)


class Order(unittest.TestCase):
    def test_web_leads_the_registry_and_the_editors_keep_their_order(self):
        """Adversarial where: `web` stays last (so a project with no setting
        is never sent to the browser), or moving it first reorders the
        Markdown editors the no-browser case offers a document to in turn."""
        order = [surface.NAME for surface in review_surfaces.SURFACES]
        self.assertEqual(order, ["web", "obsidian", "vscode", "cursor"])
        self.assertIs(review_surfaces.named("web"), review_surfaces.SURFACES[0])


class Default(WebFirst):
    def test_a_browser_and_no_setting_choose_web_in_every_editor_state(self):
        """Adversarial where: an Obsidian vault folder, a listed vault or a
        ready VS Code beats the browser for a project that never named an
        editor, the doctor row names another editor, or doctor asks for an
        Obsidian step although the review goes to the browser."""
        self.has_browser = True
        states = {
            "no plugin.yaml at all": None,
            "plugin.yaml without a review_editor line": {},
            "an Obsidian folder Obsidian does not list": {"obsidian": "unlisted"},
            "an Obsidian vault listed with the plugin": {"obsidian": "listed"},
            "code on the PATH with its extension": {"commands": ("code",), "extension": True},
            "every editor ready": {"commands": ("code", "cursor"), "extension": True, "obsidian": "listed"},
        }
        with self.fakes():
            for label, state in states.items():
                with self.subTest(label):
                    if state is None:
                        self.plugin_yaml.unlink(missing_ok=True)
                    else:
                        self.arrange(**state)
                    self.assertEqual(reviewlib.selected_surface(self.vault).NAME, "web")
                    surface, context, reason = reviewlib.choose(self.spec)
                    self.assertEqual((surface.NAME, reason), ("web", None))
                    self.assertEqual(Path(context["root"]).resolve(), self.project.resolve())
                    status, detail, fix = reviewlib.editor_report(self.vault)
                    self.assertEqual(status, "OK", detail)
                    self.assertRegex(detail, r"^reviews open in web")
                    self.assertFalse(sel.STEP.match(fix or ""), fix)

    def test_the_review_command_delivers_to_the_browser_and_not_to_an_editor(self):
        """Adversarial where: `selected_surface` says web while the delivery
        of `compass review` still writes an editor's request or launches an
        editor."""
        self.has_browser = True
        with self.fakes():
            self.arrange(commands=("code",), extension=True, obsidian="listed")
            self.assertEqual(self.next_review(), "web")
            self.assertEqual(len(self.delivered), 1, self.delivered)
            self.assertEqual(self.opened, [])
            self.assertNotIn("open", self.ops())

    def test_a_named_editor_with_the_preference_line_beats_the_browser(self):
        """Adversarial where: the browser, now first in the order, outranks the
        setting, so a project that holds its Markdown preference is sent to
        the browser anyway, in `choose` or in the doctor row."""
        self.has_browser = True
        rows = (
            ("vscode", ("code",), "none"),
            ("cursor", ("code", "cursor"), "none"),
            ("obsidian", (), "listed"),
        )
        with self.fakes():
            for name, commands, obsidian in rows:
                with self.subTest(name):
                    self.arrange(setting=name, commands=commands, extension=True, obsidian=obsidian)
                    with open(self.plugin_yaml, "a", encoding="utf-8", newline="") as handle:
                        handle.write(PREFERENCE + "\n")
                    self.assertEqual(reviewlib.selected_surface(self.vault).NAME, name)
                    self.assertEqual(reviewlib.choose(self.spec)[0].NAME, name)
                    self.assertRegex(reviewlib.editor_report(self.vault)[1], rf"^reviews open in {name}")


class NoBrowser(WebFirst):
    STATES = (
        ("Obsidian listed", {"obsidian": "listed"}, "obsidian"),
        ("only code ready", {"commands": ("code",), "extension": True}, "vscode"),
        ("only cursor ready", {"commands": ("cursor",), "extension": True}, "cursor"),
        ("code, cursor and Obsidian ready",
         {"commands": ("code", "cursor"), "extension": True, "obsidian": "listed"}, "obsidian"),
        ("code and cursor ready", {"commands": ("code", "cursor"), "extension": True}, "vscode"),
    )

    def test_web_named_with_no_browser_goes_to_the_first_ready_markdown_editor(self):
        """Adversarial where: `review_editor: web` on a machine with no
        browser ends in `not configured`, picks the editor out of order, or
        leaves the doctor row naming the browser with no word on why reviews
        open elsewhere; and the same states reach the browser once one exists."""
        with self.fakes():
            for label, state, expected in self.STATES:
                with self.subTest(label):
                    self.has_browser = False
                    self.arrange(setting="web", **state)
                    surface, _, reason = reviewlib.choose(self.spec)
                    self.assertEqual((surface.NAME, reason), (expected, None))
                    status, detail, _ = reviewlib.editor_report(self.vault)
                    self.assertEqual(status, "OK", detail)
                    self.assertRegex(detail, rf"^reviews open in {expected}")
                    self.assertIn("browser", detail.lower())
                with self.subTest(label + ", with a browser"):
                    self.has_browser = True
                    self.arrange(setting="web", **state)
                    self.assertEqual(reviewlib.choose(self.spec)[0].NAME, "web")
                    self.assertRegex(reviewlib.editor_report(self.vault)[1], r"^reviews open in web")

    def test_the_review_command_follows_the_fallback_editor(self):
        """Adversarial where: `choose` falls back to Obsidian but `compass
        review` still hands the review to the browser, or opens it in both."""
        with self.fakes():
            self.arrange(setting="web", obsidian="listed")
            self.assertEqual(self.next_review(), "obsidian")
            self.assertEqual(len(self.opened), 1)
            self.assertEqual(self.delivered, [])
            self.assertEqual(self.browser_opened, [])

    def test_web_named_with_no_browser_and_no_editor_says_not_configured(self):
        """Adversarial where: the review is written for a browser that does not
        exist (so it waits for ever), the exit code is 0, or the doctor row
        claims reviews open in the browser."""
        with self.fakes():
            self.arrange(setting="web")
            surface, _, reason = reviewlib.choose(self.spec)
            self.assertIsNone(surface)
            self.assertTrue(reason)
            self.assertNotRegex(reviewlib.editor_report(self.vault)[1], r"^reviews open in web")
            code, out, _ = self.review(str(self.spec), "--no-wait")
            self.assertEqual(code, 1, out)
            self.assertTrue(out.startswith("not configured:"), out)
            self.assertEqual(self.requests(), [])
            self.assertEqual((self.delivered, self.browser_opened, self.opened), ([], [], []))


class FindBrowser(WebFirst):
    def test_a_machine_with_no_browser_reads_as_none_through_configuration(self):
        """Adversarial where: `webbrowser.Error` from a server or container
        escapes `find_browser` or `configuration` instead of reading as "no
        browser", or a found browser is not enough for a context."""
        self.assertIsNotNone(REAL_FIND_BROWSER, "web.find_browser does not exist")
        web = web_module()
        with mock.patch.object(web, "find_browser", REAL_FIND_BROWSER, create=True):
            with self.subTest("webbrowser.get raises"), mock.patch(
                    "webbrowser.get", side_effect=webbrowser.Error("could not locate runnable browser")):
                self.assertFalse(web.find_browser())
                context, reason = web.configuration(self.spec)
                self.assertIsNone(context)
                self.assertTrue(reason)
            with self.subTest("webbrowser.get answers"), mock.patch("webbrowser.get", return_value=CONTROLLER):
                self.assertTrue(web.find_browser())
                context, reason = web.configuration(self.spec)
                self.assertIsNone(reason)
                self.assertEqual(Path(context["root"]).resolve(), self.project.resolve())


class Configuration(WebFirst):
    def test_a_context_needs_a_browser_and_a_document_below_a_compass_folder(self):
        """Adversarial where: a folder merely named like `.compass`, a document
        beside the vault, or a vault of another project found from the
        environment is given to the browser; or any setting is still needed
        for a context; or no browser still gives one."""
        elsewhere = self.tmp / "elsewhere"
        files = {
            "vault record": self.spec,
            "vault page": self.vault / "tmp" / "page-probe" / "probe.html",
            "deep vault record": self.vault / "specs" / "network" / "cache" / "SPEC-002-deep.md",
            "another project's vault record": elsewhere / ".compass" / "specs" / "SPEC-009-y.md",
            "project README": self.project / "README.md",
            "docs folder": self.project / "docs" / "n.md",
            "folder ending in .compass": self.project / "my.compass" / "n.md",
            "folder starting with .compass": self.project / ".compass.bak" / "n.md",
            "folder named compass": self.project / "compass" / "n.md",
        }
        roots = {"vault record": self.project, "vault page": self.project, "deep vault record": self.project,
                 "another project's vault record": elsewhere}
        for path in files.values():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# n\n", encoding="utf-8")
        web = web_module()
        for setting in (None, "web", "vscode"):
            if setting:
                self.arrange(setting=setting)
            for browser in (True, False):
                self.has_browser = browser
                for label, path in files.items():
                    with self.subTest(f"{label}, setting {setting}, browser {browser}"):
                        context, reason = web.configuration(path)
                        if browser and label in roots:
                            self.assertIsNone(reason)
                            self.assertEqual(Path(context["root"]).resolve(), roots[label].resolve())
                        else:
                            self.assertIsNone(context)
                            self.assertTrue(reason)


class OutsideTheVault(WebFirst):
    def make_doc(self):
        doc = self.project / "docs" / "n.md"
        doc.parent.mkdir(exist_ok=True)
        doc.write_text("# n\n", encoding="utf-8")
        self.commit(doc)
        return doc

    def test_a_document_outside_compass_goes_to_the_obsidian_vault_that_holds_it(self):
        """Adversarial where: a found browser takes a document the note layer
        cannot serve, so the review opens a page that cannot show it and the
        Obsidian vault that holds the document never gets it."""
        self.has_browser = True
        doc = self.make_doc()
        for setting in (None, "web"):
            with self.subTest(f"setting {setting}"), self.fakes():
                self.arrange(setting=setting)
                (self.project / ".obsidian").mkdir(exist_ok=True)
                self.config.write_text(json.dumps({"vaults": {"abc123": {"path": str(self.project)}}}),
                                       encoding="utf-8")
                obsidian_surface.install_plugin(self.project, with_bases=False)
                surface, _, reason = reviewlib.choose(doc)
                self.assertEqual((surface.NAME, reason), ("obsidian", None))
                self.opened.clear()
                self.assertEqual(self.next_review(doc), "obsidian")
                self.assertEqual(self.delivered, [])
                self.assertEqual(self.browser_opened, [])

    def test_a_document_outside_compass_with_nothing_ready_is_not_configured_and_opens_no_browser(self):
        """Adversarial where: with a browser found and nothing else ready, the
        document is sent to the browser, or the command exits 0 with no review
        shown anywhere."""
        self.has_browser = True
        doc = self.make_doc()
        for setting in (None, "web"):
            with self.subTest(f"setting {setting}"), self.fakes():
                self.arrange(setting=setting)
                surface, _, reason = reviewlib.choose(doc)
                self.assertIsNone(surface)
                self.assertTrue(reason)
                code, out, _ = self.review(str(doc), "--no-wait")
                self.assertEqual(code, 1, out)
                self.assertTrue(out.startswith("not configured:"), out)
                self.assertEqual(self.requests(), [])
                self.assertEqual((self.delivered, self.browser_opened, self.opened), ([], [], []))


class PreferenceFlag(WebFirst):
    def test_a_markdown_editor_records_the_preference_and_the_browser_clears_it(self):
        """Adversarial where: `--editor obsidian|vscode|cursor` writes the
        editor but no preference (so the next review still opens in the
        browser), or `--editor web` leaves the preference (so a later reading
        takes the project for a Markdown one); each checked by the editor the
        next review really goes to."""
        self.has_browser = True
        with self.fakes():
            for name in ("obsidian", "vscode", "cursor"):
                with self.subTest(name):
                    self.arrange(commands=("code", "cursor"), extension=True, obsidian="listed")
                    self.assertEqual(reviewlib.choose(self.spec)[0].NAME, "web")
                    code, out, err = self.review("--editor", name)
                    self.assertEqual(code, 0, out + err)
                    lines = self.yaml_text().splitlines()
                    self.assertEqual(lines.count(f"review_editor: {name}"), 1, lines)
                    self.assertEqual(lines.count(PREFERENCE), 1, lines)
                    self.assertTrue(reviewlib.prefers_markdown(self.vault))
                    self.assertEqual(reviewlib.choose(self.spec)[0].NAME, name)
                    self.assertRegex(reviewlib.editor_report(self.vault)[1], rf"^reviews open in {name}")
                    self.assertEqual(self.next_review(), name)
                    self.assertEqual(self.delivered, [])

                    code, out, err = self.review("--editor", "web")
                    self.assertEqual(code, 0, out + err)
                    lines = self.yaml_text().splitlines()
                    self.assertEqual(lines.count("review_editor: web"), 1, lines)
                    self.assertNotIn(PREFERENCE, lines)
                    self.assertFalse(reviewlib.prefers_markdown(self.vault))
                    self.assertEqual(reviewlib.choose(self.spec)[0].NAME, "web")
                    self.assertEqual(self.next_review(), "web")
                    self.assertEqual(len(self.delivered), 1)
                    self.delivered.clear()

    def test_adding_the_preference_changes_no_other_line_and_never_doubles_it(self):
        """Adversarial where: the added line is glued to a last line with no
        final newline, ends in the wrong line ending, loses a byte-order mark,
        is skipped because a nested or commented lookalike was taken for it,
        lands away from the editor line, or is added a second time by a
        repeated run or when the file already holds it."""
        texts = {
            "plain": "name: compass\ntail: x\n",
            "no final newline": "name: compass\ntail: x",
            "CRLF": "name: compass\r\ntail: x\r\n",
            "byte-order mark": "\ufeffname: compass\ntail: x\n",
            "empty file": "",
            "only lookalikes": "name: x\nnotes: |\n  review_prefers: markdown\n# review_prefers: markdown\n",
            "setup-written editor line": "name: x\nreview_editor: obsidian\ntail: y\n",
            "already preferred": "name: x\nreview_editor: obsidian\nreview_prefers: markdown\ntail: y\n",
        }

        def other_lines(text):
            kept = []
            for line in text.lstrip("\ufeff").splitlines():
                if not EDITOR_OR_PREFERENCE.match(line):
                    kept.append(line)
            return kept

        with self.fakes():
            self.arrange(commands=("code",), extension=True)
            for label, text in texts.items():
                with self.subTest(label):
                    self.plugin_yaml.write_bytes(text.encode("utf-8"))
                    self.assertEqual(self.review("--editor", "vscode")[0], 0)
                    written = self.yaml_text()
                    lines = written.lstrip("\ufeff").splitlines()
                    self.assertEqual(lines.count("review_editor: vscode"), 1, lines)
                    self.assertEqual(lines.count(PREFERENCE), 1, lines)
                    self.assertEqual(abs(lines.index("review_editor: vscode") - lines.index(PREFERENCE)), 1, lines)
                    self.assertEqual(other_lines(written), other_lines(text))
                    self.assertEqual(written.startswith("\ufeff"), text.startswith("\ufeff"))
                    self.assertEqual(written.count("\ufeff"), text.count("\ufeff"))
                    if "\r\n" in text:
                        self.assertEqual(written.count("\n"), written.count("\r\n"), repr(written))
                    else:
                        self.assertNotIn("\r", written)
                    self.assertEqual(self.review("--editor", "vscode")[0], 0)
                    self.assertEqual(self.yaml_text(), written, "a repeated run changes the file")

    def test_editor_web_removes_only_the_preference_line_and_keeps_every_other_byte(self):
        """Adversarial where: removing the preference deletes a nested or
        commented lookalike with it, eats the line before it, drops the last
        line's ending, rewrites the line endings, or rewrites a file that
        already says web."""
        rows = {
            "preference below the editor line": (
                "name: compass\nreview_editor: obsidian\nreview_prefers: markdown\ntail: x\n",
                "name: compass\nreview_editor: web\ntail: x\n"),
            "preference above the editor line": (
                "review_prefers: markdown\nreview_editor: vscode\ntail: x\n",
                "review_editor: web\ntail: x\n"),
            "preference as the last line with no final newline": (
                "name: x\nreview_editor: cursor\nreview_prefers: markdown",
                "name: x\nreview_editor: web\n"),
            "CRLF": (
                "name: x\r\nreview_editor: obsidian\r\nreview_prefers: markdown\r\ntail: y\r\n",
                "name: x\r\nreview_editor: web\r\ntail: y\r\n"),
            "lookalikes kept": (
                "name: x\nnotes: |\n  review_prefers: markdown\n# review_prefers: markdown\n"
                "review_editor: obsidian\nreview_prefers: markdown\n",
                "name: x\nnotes: |\n  review_prefers: markdown\n# review_prefers: markdown\n"
                "review_editor: web\n"),
            "setup-written file with no preference": (
                "name: x\nreview_editor: obsidian\ntail: y\n",
                "name: x\nreview_editor: web\ntail: y\n"),
            "already web": ("review_editor: web\nname: x\n", "review_editor: web\nname: x\n"),
        }
        self.has_browser = True
        for label, (before, after) in rows.items():
            with self.subTest(label):
                self.plugin_yaml.parent.mkdir(parents=True, exist_ok=True)
                self.plugin_yaml.write_bytes(before.encode("utf-8"))
                code, out, err = self.review("--editor", "web")
                self.assertEqual(code, 0, out + err)
                self.assertEqual(self.yaml_text(), after)
                self.assertFalse(reviewlib.prefers_markdown(self.vault))


class PreferenceReader(WebFirst):
    def test_prefers_markdown_reads_only_the_top_level_line(self):
        """Adversarial where: a commented or nested lookalike, another value,
        or a missing plugin.yaml reads as a preference (or raises), or a CRLF
        file loses the one real line."""
        rows = {
            "the line": ("review_editor: obsidian\nreview_prefers: markdown\n", True),
            "the line with CRLF": ("review_editor: obsidian\r\nreview_prefers: markdown\r\n", True),
            "the line as the last line with no newline": ("review_editor: obsidian\nreview_prefers: markdown", True),
            "no line": ("review_editor: obsidian\n", False),
            "a commented line": ("review_editor: obsidian\n# review_prefers: markdown\n", False),
            "a nested line": ("review_editor: obsidian\nnotes: |\n  review_prefers: markdown\n", False),
            "another value": ("review_editor: obsidian\nreview_prefers: web\n", False),
            "an empty file": ("", False),
        }
        self.plugin_yaml.parent.mkdir(parents=True, exist_ok=True)
        for label, (text, expected) in rows.items():
            with self.subTest(label):
                self.plugin_yaml.write_bytes(text.encode("utf-8"))
                self.assertEqual(bool(reviewlib.prefers_markdown(self.vault)), expected)
        with self.subTest("no plugin.yaml"):
            self.plugin_yaml.unlink()
            self.assertFalse(reviewlib.prefers_markdown(self.vault))


class DoctorAndDelivery(WebFirst):
    def test_doctor_and_delivery_agree_in_every_setting_browser_and_editor_state(self):
        """Adversarial where: the doctor row names an editor the review does
        not go to, claims the browser on a machine that has none, or the
        browser is chosen with no browser found, or not chosen for a project
        whose setting is unset or `web` when one is found."""
        settings = (None, "web", "obsidian", "vscode")
        paths = ((), ("code",))
        states = [(s, b, p, o) for s in settings for b in (False, True) for p in paths
                  for o in ("none", "unlisted", "listed")]
        with self.fakes():
            for setting, browser, commands, obsidian in states:
                label = f"setting={setting} browser={browser} path={commands} obsidian={obsidian}"
                with self.subTest(label):
                    self.has_browser = browser
                    self.arrange(setting, commands, True, obsidian)
                    status, detail, _ = reviewlib.editor_report(self.vault)
                    self.arrange(setting, commands, True, obsidian)
                    surface, _, reason = reviewlib.choose(self.spec)
                    self.assertNotEqual(status, "FAIL", detail)
                    opens_in = OPENS_IN.match(detail)
                    if surface is not None:
                        self.assertIn(surface.NAME, detail)
                        if opens_in:
                            self.assertEqual(opens_in[1], surface.NAME)
                    else:
                        self.assertFalse(status == "OK" and opens_in, f"doctor: {detail}; delivery: {reason}")
                    if browser and setting in (None, "web"):
                        self.assertEqual(getattr(surface, "NAME", None), "web", label)
                    if not browser:
                        self.assertNotEqual(getattr(surface, "NAME", None), "web", label)
                        self.assertFalse(opens_in and opens_in[1] == "web", detail)


class Hermetic(unittest.TestCase):
    def test_the_suite_finds_no_browser_until_a_test_installs_one(self):
        """Adversarial where: the suite sees the browser of the machine it runs
        on, so selection tests give `web` on a developer's machine and
        another surface on a server."""
        web = web_module()
        self.assertFalse(web.find_browser())
        project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, project, ignore_errors=True)
        record = project / ".compass" / "specs" / "SPEC-001-x.md"
        record.parent.mkdir(parents=True)
        record.write_text("# X\n", encoding="utf-8")
        context, reason = web.configuration(record)
        self.assertIsNone(context)
        self.assertTrue(reason)


GUARD_PROBE = textwrap.dedent('''
    import sys
    import webbrowser

    import pytest


    @pytest.fixture
    def harmless_browsers(monkeypatch):
        monkeypatch.setattr(webbrowser, "_browsers", {})
        monkeypatch.setattr(webbrowser, "_tryorder", [])
        webbrowser.register("probe", None, webbrowser.GenericBrowser([sys.executable, "-c", "pass"]),
                            preferred=True)


    def test_reaches_the_real_open(harmless_browsers):
        try:
            webbrowser.open("http://127.0.0.1:9/")
        except webbrowser.Error:
            pass


    def test_opens_nothing():
        assert sys.version_info[0] == 3


    def test_installs_its_own_open(monkeypatch):
        seen = []
        monkeypatch.setattr(webbrowser, "open", seen.append)
        webbrowser.open("http://127.0.0.1:9/")
        assert seen == ["http://127.0.0.1:9/"]
''')


class Guard(unittest.TestCase):
    def test_a_test_that_reaches_the_real_webbrowser_open_fails_through_the_conftest_guard(self):
        """Adversarial where: the guard is missing (so a test that forgets its
        stand-in opens a browser window), fails every test that touches
        `webbrowser`, or fails a test that installed its own opener. The probe
        file runs under this suite's conftest and registers a command that
        does nothing as the only browser, so no window can open even when the
        guard is missing."""
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        probe = folder / "test_probe.py"
        probe.write_text(GUARD_PROBE, encoding="utf-8")
        report = folder / "report.xml"
        env = {k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"}
        env["PYTHONPATH"] = str(TESTS_DIR) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", str(probe), "-p", "conftest", "-p", "no:cacheprovider",
             "--rootdir", str(folder), f"--junitxml={report}", "-q"],
            cwd=folder, env=env, capture_output=True, text=True, encoding="utf-8", timeout=180)
        self.assertTrue(report.exists(), proc.stdout + proc.stderr)
        verdicts = {}
        for case in ET.parse(report).getroot().iter("testcase"):
            verdicts[case.get("name")] = [child.tag for child in case if child.tag in ("failure", "error")]
        names = {"test_reaches_the_real_open", "test_opens_nothing", "test_installs_its_own_open"}
        self.assertEqual(set(verdicts), names, proc.stdout + proc.stderr)
        self.assertTrue(verdicts["test_reaches_the_real_open"], "no guard failed the test that opened a browser")
        self.assertEqual(verdicts["test_opens_nothing"], [], proc.stdout)
        self.assertEqual(verdicts["test_installs_its_own_open"], [], proc.stdout)


if __name__ == "__main__":
    unittest.main()
