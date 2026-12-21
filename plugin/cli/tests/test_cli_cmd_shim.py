"""`compass.cmd` beside the extensionless CLI entry lets cmd and PowerShell
on Windows run `.claude\\cli\\compass` as a program. The shim ships in the
plugin's CLI folder, every install path copies it into `.claude/cli/`, and
on Windows it runs the CLI with the caller's arguments and exit code, through
`python` or, when that is absent, the `py -3` launcher."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CLI_DIR.parents[1]
sys.path.insert(0, str(CLI_DIR))

from commands import self_update  # noqa: E402

SHIM = CLI_DIR / "compass.cmd"
ON_WINDOWS = os.name == "nt"


def _run_env(path=None):
    env = dict(os.environ)
    env["COMPASS_NO_LAUNCH"] = "1"
    if path is not None:
        env["PATH"] = path
    return env


class ShimShips(unittest.TestCase):
    def test_shim_sits_beside_the_cli_entry(self):
        self.assertTrue(SHIM.is_file(), SHIM)
        self.assertTrue((CLI_DIR / "compass").is_file())

    def test_shim_runs_the_entry_beside_itself_with_every_argument(self):
        text = SHIM.read_text(encoding="utf-8")
        self.assertIn('python "%~dp0compass" %*', text)
        self.assertIn('py -3 "%~dp0compass" %*', text)
        self.assertIn("exit /b %errorlevel%", text)
        # %* inside a ( ) block breaks on an argument holding a parenthesis.
        for line in text.splitlines():
            if "%*" in line:
                self.assertFalse(line.startswith((" ", "\t")), line)

    def test_shim_is_checked_out_with_crlf(self):
        # cmd.exe misparses blocks in an LF batch file; .gitattributes pins CRLF.
        attrs = (REPO_ROOT / ".gitattributes").read_text(encoding="utf-8")
        self.assertRegex(attrs, r"(?m)^\*\.cmd\s+text\s+eol=crlf\s*$")
        raw = SHIM.read_bytes()
        self.assertIn(b"\r\n", raw)
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))

    def test_setup_verifies_the_shim(self):
        skill = (CLI_DIR.parent / "skills" / "setup" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        self.assertIn(".claude/cli/compass.cmd", skill)


class ShimInstalls(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_install_tree_copies_the_shim_and_lists_it_as_shipped(self):
        dest = self.tmp / ".claude" / "cli"
        rc = self_update.install_tree(
            ["--install-tree", str(CLI_DIR), str(dest)]
        )
        self.assertEqual(rc, 0)
        self.assertEqual((dest / "compass.cmd").read_bytes(), SHIM.read_bytes())
        shipped = (dest / self_update.SHIPPED_LIST).read_text(encoding="utf-8")
        self.assertIn("compass.cmd", shipped.splitlines())

    def test_reinstall_over_a_stale_shim_replaces_it(self):
        dest = self.tmp / ".claude" / "cli"
        dest.mkdir(parents=True)
        (dest / "compass.cmd").write_text("@echo stale\r\n", encoding="utf-8")
        self_update._copy_tree_best_effort(CLI_DIR, dest)
        self.assertEqual((dest / "compass.cmd").read_bytes(), SHIM.read_bytes())

    def test_self_update_apply_installs_the_shim(self):
        # _apply copies the plugin's cli folder with the same file-by-file
        # copy; a plugin tree holding only the cli folder exercises it.
        src = self.tmp / "plugin"
        (src / "templates" / "agents").mkdir(parents=True)
        (src / "templates" / "rules").mkdir(parents=True)
        (src / "skills").mkdir(parents=True)
        shutil.copytree(
            CLI_DIR, src / "cli", ignore=shutil.ignore_patterns("tests", "__pycache__")
        )
        project = self.tmp / "project"
        project.mkdir()
        # The tree has no hooks manifest, so the apply stops at the hooks
        # step that follows the CLI copy, before any host or home file.
        with self.assertRaises(FileNotFoundError):
            self_update._apply(src, project, apply_models=False)
        self.assertEqual(
            (project / ".claude" / "cli" / "compass.cmd").read_bytes(),
            SHIM.read_bytes(),
        )


@unittest.skipUnless(ON_WINDOWS, "cmd.exe shim runs only on Windows")
class ShimRunsOnWindows(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cli = self.tmp / "proj dir" / ".claude" / "cli"
        self_update._copy_tree_best_effort(CLI_DIR, self.cli)

    def test_cmd_runs_the_extensionless_name_through_the_shim(self):
        result = subprocess.run(
            ["cmd", "/d", "/c", str(self.cli / "compass"), "--help"],
            capture_output=True,
            text=True,
            env=_run_env(),
            timeout=120,
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Compass vault bookkeeping CLI", result.stdout)

    def test_the_cli_exit_code_passes_through(self):
        result = subprocess.run(
            ["cmd", "/d", "/c", str(self.cli / "compass.cmd"), "no-such-command"],
            capture_output=True,
            text=True,
            env=_run_env(),
            timeout=120,
            stdin=subprocess.DEVNULL,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown command 'no-such-command'", result.stderr)

    def test_arguments_with_parentheses_and_spaces_pass_through(self):
        result = subprocess.run(
            ["cmd", "/d", "/c", str(self.cli / "compass.cmd"),
             "no-such-(v2)", "docs/review(v2).md"],
            capture_output=True,
            text=True,
            env=_run_env(),
            timeout=120,
            stdin=subprocess.DEVNULL,
        )
        self.assertNotEqual(result.returncode, 255, result.stderr)
        self.assertIn("unknown command 'no-such-(v2)'", result.stderr)

    def test_without_python_on_path_the_py_launcher_runs_the_cli(self):
        # A PATH holding only System32 (for `where`) and a fake `py` that
        # records its arguments: the shim must fall back to `py -3`.
        fake = self.tmp / "fakebin"
        fake.mkdir()
        record = self.tmp / "py-args.txt"
        (fake / "py.cmd").write_text(
            f'@echo off\r\necho %*> "{record}"\r\nexit /b 7\r\n', encoding="utf-8"
        )
        system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        result = subprocess.run(
            ["cmd", "/d", "/c", str(self.cli / "compass.cmd"), "doctor", "--x"],
            capture_output=True,
            text=True,
            env=_run_env(f"{fake};{system32}"),
            timeout=60,
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(result.returncode, 7, result.stderr)
        args = record.read_text(encoding="utf-8").strip()
        self.assertTrue(args.startswith("-3 "), args)
        self.assertIn(str(self.cli / "compass"), args)
        self.assertTrue(args.endswith("doctor --x"), args)


if __name__ == "__main__":
    unittest.main()
