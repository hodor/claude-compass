"""Tests for the answers "Open in your Markdown editor" gives on the review bar.

What they pin.

    Route       `POST <bar>/open` answers what happened: `200 {"type":
                "opened", "editor": <name>}` when the editor was started;
                `503 {"type": "blocked", "error"}` when launches are turned off
                in the service (`COMPASS_NO_LAUNCH`), so nothing was started;
                an error status with `{"error"}` naming the reason when the
                launch failed or the editor setting is unusable. The word
                "opened" is never answered for a launch that did not happen.
    Launcher    `launch_editor` raises `LaunchBlocked` (an `OSError`) when the
                guard blocks the launch, for a command and for a handler
                address alike.
    Bar         The bar script shows one short line for each outcome: "Opened
                in <editor>." or the reason it did not open.
    Service     A detached service never starts with launches off unless it
                serves a project under the temporary folder.

Adversarial themes: a blocked launch reported as opened, a blocked launch
reported as a plain failure with no reason, the reason lost on the page, a
service for a real project that inherits the test-suite guard, and a vault
path that only looks like it is under the temporary folder.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from review_surfaces import obsidian  # noqa: E402
from tests.test_review_web import WebProject, serve_module, web_module  # noqa: E402
from tests.test_review_web_edit_page import HARNESS  # noqa: E402

FAKE_BIN = Path(os.path.abspath(os.sep)) / "compass-fake-bin"
REAL_OPEN_URI = obsidian.open_uri


def clear_launch_record():
    """Empty the file `COMPASS_NO_LAUNCH` names, so the suite's own guard does
    not fail a test for the blocked launches it provokes on purpose."""
    record = os.environ.get("COMPASS_NO_LAUNCH")
    if record:
        Path(record).write_text("", encoding="utf-8")


class RealLauncher(WebProject):
    """A project whose handler launch is the real one, behind the suite's
    guard: the project helpers stand in for `open_uri`, and this puts it back."""

    def setUp(self):
        super().setUp()
        self.real_launch = serve_module().launch_editor
        self.addCleanup(clear_launch_record)
        patcher = mock.patch.object(obsidian, "open_uri", REAL_OPEN_URI)
        patcher.start()
        self.addCleanup(patcher.stop)


class OpenAnswers(RealLauncher):

    def serve_with_real_launcher(self):
        service = self.serve()
        patcher = mock.patch.object(serve_module(), "launch_editor", self.real_launch)
        patcher.start()
        self.addCleanup(patcher.stop)
        return service

    def use_code_command(self):
        real = shutil.which

        def find_program(cmd, *args, **kwargs):
            if Path(str(cmd)).stem.lower() == "code":
                return str(FAKE_BIN / "code.exe")
            return real(cmd, *args, **kwargs)

        patcher = mock.patch.object(shutil, "which", find_program)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open_answer(self, document=0):
        return self.route("open", {"document": document})

    def test_a_launch_the_guard_blocks_is_answered_blocked_and_never_opened(self):
        """Adversarial where: the route answers 200 "opened" although nothing
        started."""
        self.start(self.doc, self.page)
        self.serve_with_real_launcher()
        for editor in ("obsidian", "system", "vscode"):
            with self.subTest(editor):
                if editor == "vscode":
                    self.use_code_command()
                self.setting(f"markdown_editor: {editor}\nreview_editor: web\n")
                status, answer = self.open_answer()
                self.assertNotEqual(status, 200)
                self.assertEqual(answer.get("type"), "blocked")
                self.assertIn("launches are off", answer["error"])

    def test_the_blocked_answer_says_how_to_get_a_service_that_opens(self):
        """Adversarial where: the reason names the guard variable only, so a
        reader cannot act on it."""
        self.start(self.doc, self.page)
        self.serve_with_real_launcher()
        self.setting("markdown_editor: system\nreview_editor: web\n")
        reason = self.open_answer()[1]["error"]
        self.assertIn("compass review --serve --stop", reason)

    def test_a_launch_that_starts_is_answered_opened_with_the_editor_named(self):
        """Adversarial where: the answer drops the editor's name, or names the
        wrong editor for the kind of launch."""
        self.start(self.doc, self.page)
        self.serve_with_real_launcher()
        rows = {"obsidian": "Obsidian", "system": "your system's Markdown app", "vscode": "VS Code"}
        for editor, label in rows.items():
            with self.subTest(editor):
                self.setting(f"markdown_editor: {editor}\nreview_editor: web\n")
                if editor == "vscode":
                    self.use_code_command()
                with mock.patch("review_surfaces.obsidian.open_uri", return_value=True), \
                        mock.patch("launchguard.blocked_program", return_value=False), \
                        mock.patch("subprocess.Popen"):
                    status, answer = self.open_answer()
                self.assertEqual(status, 200)
                self.assertEqual(answer, {"type": "opened", "editor": label})

    def test_a_launch_that_fails_is_answered_with_the_reason(self):
        """Adversarial where: a launcher failure is answered as opened, or its
        reason is dropped."""
        self.start(self.doc, self.page)
        self.serve_with_real_launcher()
        self.setting("markdown_editor: system\nreview_editor: web\n")
        with mock.patch("review_surfaces.obsidian.open_uri", side_effect=OSError("no handler for .md")):
            status, answer = self.open_answer()
        self.assertGreaterEqual(status, 500)
        self.assertNotEqual(answer.get("type"), "opened")
        self.assertIn("no handler for .md", answer["error"])

    def test_an_unusable_editor_setting_is_answered_with_the_reason(self):
        """Adversarial where: a setting naming a program that is not there falls
        through to a default launch with no word to the human."""
        self.start(self.doc, self.page)
        self.serve_with_real_launcher()
        self.setting("markdown_editor: emacs\nreview_editor: web\n")
        status, answer = self.open_answer()
        self.assertEqual(status, 422)
        self.assertIn("emacs", answer["error"])


class Launcher(RealLauncher):
    def test_launch_editor_raises_launch_blocked_when_the_guard_blocks(self):
        """Adversarial where: a blocked command or handler launch returns
        quietly, so every caller reports success; or the error is not an
        OSError and a caller that handles launch failures misses it."""
        serve = serve_module()
        self.assertTrue(issubclass(serve.LaunchBlocked, OSError))
        with self.subTest("a handler address"):
            with self.assertRaises(serve.LaunchBlocked):
                serve.launch_editor("uri", "obsidian://open?path=x")
        with self.subTest("a file handed to the system"):
            with self.assertRaises(serve.LaunchBlocked):
                serve.launch_editor("system", str(self.doc))
        with self.subTest("a command outside the temporary folder"):
            with mock.patch("subprocess.Popen") as popen:
                with self.assertRaises(serve.LaunchBlocked):
                    serve.launch_editor("command", [str(FAKE_BIN / "code.exe"), "--reuse-window", str(self.doc)])
            popen.assert_not_called()

    def test_the_blocked_launch_is_still_recorded_for_the_suite(self):
        """Adversarial where: the check for a blocked launch swallows the line
        the guard writes, so a test that opens a window is not caught."""
        with self.assertRaises(serve_module().LaunchBlocked):
            serve_module().launch_editor("uri", "obsidian://open?path=recorded-target")
        record = Path(os.environ["COMPASS_NO_LAUNCH"]).read_text(encoding="utf-8")
        self.assertIn("recorded-target", record)

    def test_obsidian_open_uri_says_whether_it_launched(self):
        """Adversarial where: `open_uri` answers the same for a blocked launch
        and a started one."""
        self.assertIs(obsidian.open_uri("obsidian://open?path=x"), False)
        with mock.patch.dict(os.environ, {"COMPASS_NO_LAUNCH": ""}), \
                mock.patch("os.startfile", create=True), mock.patch("subprocess.run"):
            self.assertIs(obsidian.open_uri("obsidian://open?path=x"), True)


class BarOutcomes(WebProject):
    def run_open(self, reply):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        script = self.base / "bar.js"
        harness = self.base / "harness.js"
        script.write_text(web_module().BAR_SCRIPT, encoding="utf-8")
        harness.write_text(HARNESS, encoding="utf-8")
        scenario = json.dumps({"steps": [{"click": "open", "reply": reply}]})
        done = subprocess.run([node, str(harness), str(script), scenario], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        log = json.loads(done.stdout)
        self.assertEqual([(c["method"], c["url"]) for c in log[0]["calls"]], [("POST", "/r/id/token/open")])
        return log[0]["look"]["aside"]

    def test_an_opened_answer_names_the_editor(self):
        """Adversarial where: the line never names where the record opened."""
        line = self.run_open({"status": 200, "body": {"type": "opened", "editor": "Obsidian"}})
        self.assertEqual(line, "Opened in Obsidian.")

    def test_an_opened_answer_without_a_name_still_says_opened(self):
        """Adversarial where: an answer with no `editor` prints "undefined"."""
        line = self.run_open({"status": 200, "body": {"type": "opened"}})
        self.assertEqual(line, "Opened in your Markdown editor.")
        self.assertNotIn("undefined", line)

    def test_a_blocked_answer_shows_the_reason_and_not_opened(self):
        """Adversarial where: the blocked status is shown as the plain failure
        line, so the reason is lost, or as opened."""
        reason = "launches are off in this service; stop it and open the review again"
        line = self.run_open({"status": 503, "body": {"type": "blocked", "error": reason}})
        self.assertIn("Not opened", line)
        self.assertIn(reason, line)
        self.assertNotIn("Opened in", line)

    def test_a_blocked_type_under_status_200_is_still_not_opened(self):
        """Adversarial where: the script reads the status alone, so a body that
        says blocked is shown as opened."""
        line = self.run_open({"status": 200, "body": {"type": "blocked", "error": "launches are off"}})
        self.assertIn("Not opened", line)
        self.assertNotIn("Opened in", line)

    def test_a_failure_shows_its_reason(self):
        """Adversarial where: every failure reads "Could not open the editor."
        and nothing else."""
        for status, reason in ((502, "the editor could not be started (no editor)"),
                               (422, "markdown_editor names vscode, and `code` is not on the PATH"),
                               (404, "no record beside this document")):
            with self.subTest(status):
                line = self.run_open({"status": status, "body": {"error": reason}})
                self.assertIn("Could not open the editor", line)
                self.assertIn(reason.rstrip("."), line)

    def test_a_failure_with_no_reason_still_says_so(self):
        """Adversarial where: an answer without an `error` shows "undefined" or
        an empty line."""
        line = self.run_open({"status": 500, "body": {}})
        self.assertIn("Could not open the editor", line)
        self.assertNotIn("undefined", line)

    def test_a_service_that_does_not_answer_is_named(self):
        """Adversarial where: a network failure shows nothing, or the same line
        as a refusal."""
        line = self.run_open({"network": True})
        self.assertIn("Could not open the editor", line)
        self.assertIn("did not answer", line)


class DetachedLaunchEnvironment(WebProject):
    def setUp(self):
        super().setUp()
        self.addCleanup(clear_launch_record)

    def read_child_env(self, vault, parent_env):
        """The environment `start_detached` hands the service for `vault`."""
        serve = serve_module()
        seen = {}

        class Child:
            def poll(self):
                return 1

        def spawn(argv, cwd=None, env=None):
            seen["env"] = env
            return Child()

        with mock.patch.object(serve, "spawn_service", spawn), mock.patch.dict(os.environ, parent_env, clear=False):
            serve.start_detached(vault, 8770)
        return seen["env"]

    def test_a_service_for_a_real_project_drops_the_guard_variable(self):
        """Adversarial where: the service started from a test process keeps
        `COMPASS_NO_LAUNCH`, so every open it is asked for is dropped."""
        elsewhere = FAKE_BIN / "project" / ".compass"
        env = self.read_child_env(elsewhere, {"COMPASS_NO_LAUNCH": str(self.base / "launches.txt")})
        self.assertNotIn("COMPASS_NO_LAUNCH", env)

    def test_a_service_for_a_project_under_the_temporary_folder_keeps_it(self):
        """Adversarial where: the variable is dropped for a test's project too,
        so a test that starts a detached service opens real windows."""
        record = str(self.base / "launches.txt")
        env = self.read_child_env(self.vault, {"COMPASS_NO_LAUNCH": record})
        self.assertEqual(env["COMPASS_NO_LAUNCH"], record)

    def test_a_path_that_climbs_out_of_the_temporary_folder_is_not_under_it(self):
        """Adversarial where: the check compares the path as written, so
        `<temp>/../elsewhere` counts as temporary."""
        sneaky = Path(tempfile.gettempdir()) / ".." / "compass-fake-elsewhere" / ".compass"
        env = self.read_child_env(sneaky, {"COMPASS_NO_LAUNCH": str(self.base / "launches.txt")})
        self.assertNotIn("COMPASS_NO_LAUNCH", env)

    def test_a_sibling_folder_with_the_temporary_folder_as_a_name_prefix_is_not_under_it(self):
        """Adversarial where: the check is a string prefix, so
        `<temp>-other` counts as temporary."""
        sibling = Path(str(Path(tempfile.gettempdir()).resolve()) + "-other") / "project" / ".compass"
        env = self.read_child_env(sibling, {"COMPASS_NO_LAUNCH": str(self.base / "launches.txt")})
        self.assertNotIn("COMPASS_NO_LAUNCH", env)

    def test_every_other_variable_reaches_the_service_unchanged(self):
        """Adversarial where: dropping the guard variable drops or rewrites the
        rest of the environment."""
        env = self.read_child_env(FAKE_BIN / "project" / ".compass",
                                  {"COMPASS_NO_LAUNCH": "x", "COMPASS_TEST_KEEP": "kept"})
        self.assertEqual(env["COMPASS_TEST_KEEP"], "kept")
        self.assertEqual(env["CLAUDE_PROJECT_DIR"], str((FAKE_BIN / "project").resolve()))

    def test_the_process_of_the_caller_keeps_its_guard(self):
        """Adversarial where: the variable is removed from the calling process,
        so every later test in the run opens windows."""
        before = os.environ["COMPASS_NO_LAUNCH"]
        self.read_child_env(FAKE_BIN / "project" / ".compass", {})
        self.assertEqual(os.environ["COMPASS_NO_LAUNCH"], before)
