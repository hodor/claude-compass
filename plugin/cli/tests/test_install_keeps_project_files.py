"""An install into `.claude/cli` (and the editor bundles) replaces the files
Compass ships, retires the ones it stopped shipping, and leaves every other
file in the folder untouched."""

import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

CLI_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI_DIR))

from commands import self_update  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class InstallKeepsProjectFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = self.tmp / "src"
        self.dest = self.tmp / "project" / ".claude" / "cli"
        write(self.src / "compass", "entry v2\n")
        write(self.src / "creative" / "canon.py", "canon v2\n")
        write(self.src / "creative" / "patterns.py", "patterns v2\n")
        write(self.src / "__pycache__" / "x.pyc", "bytecode\n")

    def install(self):
        return self_update._copy_tree_best_effort(self.src, self.dest)

    def test_project_tools_in_a_shipped_folder_survive_a_first_install(self):
        write(self.dest / "creative" / "canon.py", "canon v1\n")
        write(self.dest / "creative" / "leaks.py", "project tool\n")
        write(self.dest / "creative" / "hub_board.py", "project tool 2\n")
        self.install()
        self.assertEqual((self.dest / "creative" / "leaks.py").read_text(), "project tool\n")
        self.assertEqual((self.dest / "creative" / "hub_board.py").read_text(), "project tool 2\n")
        self.assertEqual((self.dest / "creative" / "canon.py").read_text(), "canon v2\n")

    def test_project_tools_survive_repeated_installs(self):
        self.install()
        write(self.dest / "creative" / "links.py", "project\n")
        write(self.dest / "mytools" / "board.py", "project folder\n")
        self.install()
        self.install()
        self.assertTrue((self.dest / "creative" / "links.py").is_file())
        self.assertTrue((self.dest / "mytools" / "board.py").is_file())

    def test_a_file_compass_stopped_shipping_is_retired(self):
        write(self.src / "creative" / "old.py", "old\n")
        write(self.src / "gone" / "only.py", "only\n")
        self.install()
        (self.src / "creative" / "old.py").unlink()
        shutil.rmtree(self.src / "gone")
        removed = self.install()
        self.assertEqual(sorted(removed), ["creative/old.py", "gone/only.py"])
        self.assertFalse((self.dest / "creative" / "old.py").exists())
        self.assertFalse((self.dest / "gone").exists())
        self.assertTrue((self.dest / "creative" / "canon.py").is_file())

    def test_a_retired_file_the_project_kept_beside_its_own_files_keeps_the_folder(self):
        write(self.src / "creative" / "old.py", "old\n")
        self.install()
        write(self.dest / "creative" / "mine.py", "mine\n")
        (self.src / "creative" / "old.py").unlink()
        self.install()
        self.assertTrue((self.dest / "creative" / "mine.py").is_file())

    def test_no_list_means_nothing_unknown_is_removed(self):
        write(self.dest / "stale_from_old_version.py", "?\n")
        self.assertEqual(self.install(), [])
        self.assertTrue((self.dest / "stale_from_old_version.py").is_file())

    def test_a_list_entry_escaping_the_folder_is_ignored(self):
        outside = self.tmp / "project" / "precious.txt"
        write(outside, "keep\n")
        self.install()
        with open(self.dest / self_update.SHIPPED_LIST, "a", encoding="utf-8") as f:
            f.write("../../precious.txt\n")
        self.install()
        self.assertTrue(outside.is_file())

    def test_pycache_is_not_shipped_or_listed(self):
        self.install()
        self.assertFalse((self.dest / "__pycache__" / "x.pyc").exists())
        listed = (self.dest / self_update.SHIPPED_LIST).read_text(encoding="utf-8")
        self.assertNotIn("__pycache__", listed)
        self.assertIn("creative/canon.py\n", listed)

    def test_install_tree_command_prints_retired_files(self):
        write(self.src / "old.py", "old\n")
        self.install()
        (self.src / "old.py").unlink()
        out = io.StringIO()
        with redirect_stdout(out):
            code = self_update.run(["--install-tree", str(self.src), str(self.dest)])
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue(), "removed retired Compass file: old.py\n")

    def test_install_tree_command_rejects_missing_arguments(self):
        self.assertEqual(self_update.run(["--install-tree", str(self.src)]), 1)
        self.assertEqual(self_update.run(["--install-tree", str(self.tmp / "none"), str(self.dest)]), 1)

    def test_install_tree_from_the_command_line_keeps_a_project_tool(self):
        write(self.dest / "creative" / "trope_board.py", "project\n")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = subprocess.run(
            [sys.executable, str(CLI_DIR / "compass"), "self-update",
             "--install-tree", str(self.src), str(self.dest)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
            creationflags=flags, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.dest / "creative" / "trope_board.py").is_file())
        self.assertEqual((self.dest / "compass").read_text(), "entry v2\n")


class SkillsInstallWithoutWholesaleDelete(unittest.TestCase):
    def test_setup_and_update_never_delete_the_installed_cli_or_bundles(self):
        skills = CLI_DIR.parent / "skills"
        for name in ("setup", "update"):
            text = (skills / name / "SKILL.md").read_text(encoding="utf-8")
            for folder in ("cli", "obsidian", "vscode"):
                with self.subTest(skill=name, folder=folder):
                    self.assertNotIn(f"rm -rf .claude/{folder}", text)
            self.assertIn("--install-tree", text)


if __name__ == "__main__":
    unittest.main()
