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


class HotPathClaimsTests(unittest.TestCase):
    """Adversarial themes: text that says spawned agents load the measured
    files, when the measure reads files on disk and observes no session."""

    def test_the_docstring_says_it_estimates_file_size_and_observes_no_session(self):
        doc = " ".join((hot_path.__doc__ or "").lower().split())
        self.assertIn("estimate", doc)
        self.assertIn("not a measurement of any session", doc)

    def test_the_docstring_does_not_claim_a_spawned_agent_loads_the_files(self):
        doc = " ".join((hot_path.__doc__ or "").lower().split())
        for claim in ("every spawned agent's", "spawned agent loads", "agents load"):
            self.assertNotIn(claim, doc)

    def test_the_command_list_line_says_estimate_not_load(self):
        import maincli

        line = dict(maincli.COMMAND_SPECS)["hot-path"].lower()
        self.assertIn("estimat", line)
        self.assertNotIn("load", line)

    def test_the_run_output_keeps_its_first_line(self):
        import io
        from contextlib import redirect_stdout

        root = make_vault(self)
        (root / "index.md").write_text("a" * 400, encoding="utf-8")
        old = os.environ.get("CLAUDE_PROJECT_DIR")
        os.environ["CLAUDE_PROJECT_DIR"] = str(root.parent)
        self.addCleanup(
            lambda: os.environ.__setitem__("CLAUDE_PROJECT_DIR", old)
            if old is not None else os.environ.pop("CLAUDE_PROJECT_DIR", None))
        out = io.StringIO()
        with redirect_stdout(out):
            hot_path.run([])
        self.assertTrue(out.getvalue().startswith("100 / 5000\n"))


if __name__ == "__main__":
    unittest.main()
