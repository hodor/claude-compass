"""Tests for the text that runs the approval loop of a spec, plan or research
document: every gate that sends a document for review names a `compass review`
command whose flags the review command accepts, and no edited file grows past
its line ceiling.

Adversarial themes: a gate that names a review flag the command does not
accept, so the agent runs a command that fails; a gate that loses its review
command; and an edit that grows an always-loaded file."""

import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from commands import review  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
PIPELINE = REPO / "plugin" / "templates" / "rules" / "compass-pipeline.md"
SPEC_SKILL = REPO / "plugin" / "skills" / "spec" / "SKILL.md"
PLAN_SKILL = REPO / "plugin" / "skills" / "plan" / "SKILL.md"
RESEARCH_SKILL = REPO / "plugin" / "skills" / "research" / "SKILL.md"
PLANNER = REPO / "plugin" / "templates" / "agents" / "planner.md"
RESEARCH_CODEBASE_SKILL = REPO / "plugin" / "skills" / "research-codebase" / "SKILL.md"
BUILD_SKILL = REPO / "plugin" / "skills" / "build" / "SKILL.md"

# Line counts of the edited files before the approval-loop change, plus a
# margin of four lines for the two skills that gain a multi-file review: an
# edit may remove more lines than it adds, never grow a file beyond its ceiling.
# The build skill gains the dispatch branch in step 4 and the fix-loop spawn in
# step 5, so its ceiling carries those lines beside the review margin.
LINE_CEILINGS = {
    PIPELINE: 141,
    SPEC_SKILL: 126,
    PLAN_SKILL: 158,
    RESEARCH_SKILL: 84,
    PLANNER: 172,
    RESEARCH_CODEBASE_SKILL: 212,
    BUILD_SKILL: 113,
}

# The files whose approval gate sends documents through `compass review`.
GATES = (SPEC_SKILL, PLAN_SKILL, RESEARCH_SKILL, RESEARCH_CODEBASE_SKILL, BUILD_SKILL)

REVIEW_CALL = re.compile(r"compass review\b[^`\n]*")


def read(path):
    return path.read_text(encoding="utf-8")


def accepted_flags():
    """The flags the review command's usage text lists."""
    return set(re.findall(r"--[a-z][a-z-]*", review.USAGE))


class ApprovalLoopTextTest(unittest.TestCase):
    def test_every_gate_names_a_review_command_with_flags_the_command_accepts(self):
        """Adversarial where: a gate loses its `compass review` command, or
        names a flag (`--why`, `--title`) the review command does not parse."""
        accepted = accepted_flags()
        self.assertIn("--title", accepted)
        for path in GATES:
            with self.subTest(file=path.name):
                calls = REVIEW_CALL.findall(read(path))
                self.assertTrue(calls, "the gate names no compass review command")
                for call in calls:
                    unknown = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", call)) - accepted
                    self.assertEqual(unknown, set(), call)

    def test_no_edited_file_grows_beyond_its_line_ceiling(self):
        """Adversarial where: the loop is described by adding text on top of
        the chat walkthroughs it replaces, growing files every session loads."""
        for path, ceiling in LINE_CEILINGS.items():
            with self.subTest(file=path.name, ceiling=ceiling):
                self.assertLessEqual(len(read(path).splitlines()), ceiling)


if __name__ == "__main__":
    unittest.main()
