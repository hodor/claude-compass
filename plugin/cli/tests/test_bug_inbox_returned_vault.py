"""Tests for a main checkout whose vault is away for a time, so that a linked
worktree of the project gets copies of its own in the inbox.

Adversarial themes: reports that the worktree got in the meantime, a worktree
that is gone when the vault is back, a bug that only the worktree has, a state
that a session gave meanwhile, and a new project in the worktree's old place.
"""

import json
import shutil
import sys
import unittest
import unittest.mock
from pathlib import Path

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI))
sys.path.insert(0, str(CLI / "tests"))

import buginbox  # noqa: E402
import reviewprojects  # noqa: E402
import test_bug_inbox  # noqa: E402
import test_bug_inbox_edges  # noqa: E402
from test_bug_inbox import GIT  # noqa: E402
from test_bugs_public_path import write_text  # noqa: E402


@unittest.skipIf(GIT is None, "git makes the worktree")
class ReturnedVaultTests(test_bug_inbox.InboxFixture):
    git = test_bug_inbox_edges.LedgerTests.git

    def setUp(self):
        """The project `shed` with 3 reports and its worktree with 4."""
        super().setUp()
        self.shed = self.add_project("shed")
        self.tree = test_bug_inbox_edges.LedgerTests.add_worktree(self, self.shed.parent)
        self.write_older(self.shed, count=3)
        self.write_older(self.tree, count=4)
        self.sweep()
        self.assertEqual(self.counts(), [("shed", 7)])
        shutil.move(self.shed, self.tmp / "away")

    def counts(self):
        return sorted((copy["project"], copy["count"]) for copy in self.copies().values())

    def bring_back(self):
        shutil.move(self.tmp / "away", self.shed)
        self.sweep()

    def remove_tree(self):
        self.git(self.shed.parent, "worktree", "remove", "--force", str(self.tree.parent))

    def test_reports_the_worktree_got_in_the_meantime_are_added(self):
        """Adversarial where: the worktree is removed, so that its own copy is
        the only place that holds its last report and its own bug."""
        for name, is_removed in {"the worktree stays": False, "the worktree is gone": True}.items():
            with self.subTest(name):
                self.write_older(self.tree, count=5 + is_removed)
                self.write_older(self.tree, "1a1b2c3d", count=2)
                self.sweep()
                state = write_text(self.inbox / "1a1b2c3d" / "state.json", '{"state": "Being fixed"}')
                if is_removed:
                    self.remove_tree()
                self.bring_back()
                self.assertEqual(self.counts(), [("shed", 2), ("shed", 8 + is_removed)])
                self.assertTrue(state.exists())
                before = self.read_stamps()
                self.sweep()
                self.assertEqual(self.read_stamps(), before)
                if not is_removed:
                    shutil.move(self.shed, self.tmp / "away")

    def test_a_new_project_in_the_worktrees_place_keeps_its_copies(self):
        """Adversarial where: the reports of an unrelated project are counted
        for the one whose worktree lay in that folder before, at every sweep."""
        self.remove_tree()
        write_text(self.tree / "index.md", "")
        reviewprojects.add(self.tree)
        self.write_older(self.tree, count=9, first_seen="2026-12-20")
        for _ in range(2):
            self.sweep()
        shutil.move(self.tmp / "away", self.shed)
        for _ in range(2):
            self.sweep()
            self.assertEqual(self.counts(), [("shed", 7), ("tree", 9)])

    def test_a_sweep_with_nothing_new_writes_nothing_and_reads_no_record(self):
        """Adversarial where: a project that has worktrees is read whole at
        every sweep, which runs often."""
        self.bring_back()
        notes = {path: path.stat().st_mtime_ns for path in (self.home / "bug-sweeps").iterdir()}
        with unittest.mock.patch.object(buginbox.bugs, "read_records", side_effect=AssertionError("records are read")):
            self.assertEqual(buginbox.sweep(), 0)
        self.assertEqual({path: path.stat().st_mtime_ns for path in notes}, notes)
        self.assertEqual(json.loads(next(iter(self.inbox.glob("*/*.json"))).read_bytes())["count"], 7)


if __name__ == "__main__":
    unittest.main()
