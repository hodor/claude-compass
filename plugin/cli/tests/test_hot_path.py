"""Tests for TASK-503's hot-path capped set.

The capped set gains `.compass/conventions/index.md` beside the existing
three files, `hot_path.measure` counts its tokens, and the module
docstring names the new member.

Adversarial themes: a measure that skips the new file leaves an
unbounded start-here read invisible to every cap check, and a docstring
that falls behind the list hides which files the cap binds.
"""

import os
import shutil
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from commands import hot_path  # noqa: E402

CONVENTIONS_INDEX = "conventions/index.md"


def make_vault(test_case):
    """A throwaway vault under the worktree's `.compass/tmp/fixtures`, the
    plan's own fixture home, with nothing else, so every measured number
    comes from the fixture."""
    base = Path(__file__).resolve().parents[3] / ".compass" / "tmp" / "fixtures"
    base.mkdir(parents=True, exist_ok=True)
    project = base / uuid.uuid4().hex
    project.mkdir()
    test_case.addCleanup(shutil.rmtree, project, True)
    (project / ".compass").mkdir()
    return project / ".compass"


class HotPathCappedSetTests(unittest.TestCase):
    def test_measure_counts_the_conventions_index_tokens(self):
        """Adversarial where: the file is listed but a missing file guard
        keeps it out of the sum, or is never listed at all. Writing the
        index must move the measure by exactly its own token count."""
        root = make_vault(self)
        (root / "index.md").write_text("a" * 400, encoding="utf-8")
        (root / "active.md").write_text("b" * 400, encoding="utf-8")
        (root / "lessons").mkdir()
        (root / "lessons" / "index.md").write_text("c" * 400, encoding="utf-8")
        before = hot_path.measure(root)
        (root / "conventions").mkdir()
        (root / "conventions" / "index.md").write_text("d" * 400, encoding="utf-8")
        after = hot_path.measure(root)
        self.assertEqual(after - before, 100)  # 400 chars / 4 tokens

    def test_docstring_names_every_member_of_the_capped_set(self):
        """Adversarial where: the capped set grows a member and the
        docstring listing the set does not. The docstring is the record a
        maintainer reads before editing the list, so every listed file
        must be named in it."""
        failures = []
        for rel in hot_path.HOT_PATH_FILES:
            with self.subTest(rel=rel):
                try:
                    self.assertIn(rel, hot_path.__doc__ or "")
                except AssertionError as exc:
                    failures.append(f"{rel}: {exc}")
        self.assertEqual(
            failures, [], f"unnamed members: {'; '.join(failures)}"
        )


if __name__ == "__main__":
    unittest.main()
