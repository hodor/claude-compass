"""The setup skill's first commit of the scaffolded vault, run as written."""

import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[2] / "skills" / "setup" / "SKILL.md"
IDENTITY = {"GIT_AUTHOR_NAME": "Scratch", "GIT_AUTHOR_EMAIL": "scratch@example.invalid",
            "GIT_COMMITTER_NAME": "Scratch", "GIT_COMMITTER_EMAIL": "scratch@example.invalid"}


def scaffold_commands():
    """The argv of every command in the fenced block that commits the vault."""
    for block in re.findall(r"^```bash\n(.*?)^```", SKILL.read_text(encoding="utf-8"), re.M | re.S):
        if "Scaffold the Compass vault" in block:
            return [shlex.split(line) for line in block.splitlines() if line.strip()]
    raise AssertionError("the setup skill has no scaffold commit block")


class SetupScaffoldCommitTests(unittest.TestCase):
    def commit_scaffold(self, gitignore):
        project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, project, True)
        # Only the scratch repository and its own settings reach git.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(IDENTITY, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

        def git(argv):
            done = subprocess.run(argv, cwd=project, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, f"{' '.join(argv)}: {done.stderr}")
            return done.stdout

        git(["git", "init", "-q"])
        (project / ".compass" / "tmp").mkdir(parents=True)
        (project / ".compass" / "index.md").write_text("# Project Index\n", encoding="utf-8")
        (project / ".compass" / "tmp" / "scratch.log").write_text("x\n", encoding="utf-8")
        if gitignore:
            (project / ".gitignore").write_text(gitignore, encoding="utf-8")
        for argv in scaffold_commands():
            git(argv)
        return git(["git", "ls-tree", "-r", "--name-only", "HEAD"]).split()

    def test_setup_commits_the_vault_when_tmp_is_ignored(self):
        self.assertEqual(self.commit_scaffold(".compass/tmp/\n"), [".compass/index.md"])

    def test_setup_commits_the_vault_without_tmp_when_nothing_ignores_it(self):
        self.assertEqual(self.commit_scaffold(""), [".compass/index.md"])


if __name__ == "__main__":
    unittest.main()
