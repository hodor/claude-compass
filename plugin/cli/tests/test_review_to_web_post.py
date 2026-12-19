"""Post-build tests for moving a project to the browser and the preference line
deciding where a review goes, for what only the written code reveals: the
branch `to_web` takes when the file cannot be written, and the agreement of
delivery, the doctor rows and the request a real review writes across every
preference, setting, browser and editor state.

Adversarial themes: a failed write that leaves a half-written plugin.yaml, a
temporary file, an exception that stops the update, or a notice that hides the
failure; a doctor row, a delivered request and `selected_surface` that name
different surfaces once the preference line or Cursor is in the state.

No browser opens and no editor starts: the stand-ins of
`test_review_web_first.py` replace the browser's delivery, opener and service,
and the editor fakes stand in for VS Code, Cursor and Obsidian.
"""

import os
import re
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
import test_review_web_first as wf  # noqa: E402

FAILED = "reviews could not be moved to your browser"
OLD = b"plugin:\n  name: compass\nreview_editor: vscode\nnotes: kept\n"
MOVED = b"plugin:\n  name: compass\nreview_editor: web\nmarkdown_editor: vscode\nnotes: kept\n"


class MoveFails(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = self.tmp / ".compass"
        (self.vault / "meta").mkdir(parents=True)
        self.plugin_yaml = self.vault / "meta" / "plugin.yaml"
        self.plugin_yaml.write_bytes(OLD)

    def meta_files(self):
        return sorted(p.name for p in (self.vault / "meta").iterdir())

    def test_a_write_that_fails_leaves_the_file_whole_says_so_and_does_not_stop_install(self):
        """Adversarial where: a file the move cannot replace (read-only, held
        open by another program) raises out of `install` and stops the update,
        leaves a half-written plugin.yaml or a `.tmp` file beside it, returns
        nothing so the human never learns reviews did not move, or marks the
        project moved so the next update does not try again."""
        seen = []

        class Recorder:
            NAME = "vscode"

            @staticmethod
            def install(vault, shipped_root=None):
                seen.append(reviewlib.review_editor(vault))

        failures = {
            "the replace is refused": mock.patch.object(reviewlib.os, "replace", side_effect=PermissionError("held open")),
            "the temporary file cannot be written": mock.patch.object(Path, "write_bytes", side_effect=PermissionError("full")),
        }
        for label, failure in failures.items():
            with self.subTest(label):
                self.plugin_yaml.write_bytes(OLD)
                seen.clear()
                with failure, mock.patch.object(review_surfaces, "SURFACES", [Recorder]):
                    returned = reviewlib.install(self.vault)
                lines = [returned] if isinstance(returned, str) else list(returned or [])
                self.assertTrue(lines and lines[0].startswith(FAILED), lines)
                self.assertEqual(seen, ["vscode"], "the surfaces still ran, on the unmoved project")
                self.assertEqual(self.plugin_yaml.read_bytes(), OLD)
                self.assertEqual(self.meta_files(), ["plugin.yaml"])
                self.assertEqual(reviewlib.to_web(self.vault).startswith("reviews now open"), True, "the next update moves it")
                self.assertEqual(self.plugin_yaml.read_bytes(), MOVED)


class Agreement(wf.WebFirst):
    OPENS_IN = re.compile(r"^reviews (?:open|are meant to open) in (\w+)")

    def test_selection_delivery_doctor_rows_and_a_real_review_name_one_surface(self):
        """Adversarial where: with the preference line, Cursor or a browser in
        the state, `selected_surface`, `choose`, the doctor's `review editor`
        row, the browser's own row and the request a real review writes name
        different surfaces; the browser is chosen with no browser found or
        skipped with one found and no preference; a Markdown editor the
        project's `review_editor` names loses to another when the preference
        line is set."""
        settings = (None, "web", "obsidian", "vscode", "cursor")
        paths = ((), ("code", "cursor"))
        web = wf.web_module()
        with self.fakes():
            for prefers in (False, True):
                for setting in settings:
                    for browser in (False, True):
                        for commands in paths:
                            for obsidian in ("none", "unlisted", "listed"):
                                label = f"prefers={prefers} setting={setting} browser={browser} path={commands} obsidian={obsidian}"
                                with self.subTest(label):
                                    self.check_state(web, prefers, setting, browser, commands, obsidian)

    def check_state(self, web, prefers, setting, browser, commands, obsidian):
        self.has_browser = browser
        self.arrange(setting, commands, True, obsidian, prefers=prefers)
        selected = getattr(reviewlib.selected_surface(self.vault, self.spec), "NAME", None)
        status, detail, _ = reviewlib.editor_report(self.vault)
        row_status, row_detail, _ = web.doctor(self.vault)
        for stale in self.requests():
            stale.unlink()
        code, out, err = self.review(str(self.spec), "--no-wait")
        opens_in = self.OPENS_IN.match(detail)
        if not browser:
            self.assertNotEqual(selected, "web")
        if browser and not prefers:
            self.assertEqual(selected, "web")
        if prefers and setting in ("obsidian", "vscode", "cursor"):
            self.assertEqual(selected, setting, "the named editor loses to another with the preference line")
        if browser:
            self.assertEqual((row_status, row_detail), ("OK", "starts with the first review"))
        if code == 0:
            self.assertEqual(self.request_surfaces(), [selected], out)
            self.assertEqual(getattr(reviewlib.choose(self.spec)[0], "NAME", None), selected)
            self.assertEqual(opens_in and opens_in[1], selected, detail)
            self.assertEqual(status, "OK", detail)
            if not browser:
                self.assertEqual(row_status, "OK", row_detail)
                self.assertIn(f"reviews open in {selected}", row_detail)
        else:
            self.assertTrue(out.startswith("not configured:"), out + err)
            self.assertEqual(self.requests(), [])
            self.assertFalse(status == "OK" and opens_in, f"doctor: {detail}; review: {out}")
            if not browser:
                self.assertEqual(row_status, "WARN", row_detail)


if __name__ == "__main__":
    unittest.main()
