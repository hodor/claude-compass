"""Tests for the build skill's fix loop: the skill runs
`compass test-checkpoint cycle` with the evidence flag, and that command and
flag are ones the CLI registers."""

import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
from commands import test_checkpoint  # noqa: E402

SKILL = Path(__file__).resolve().parents[2] / "skills" / "build" / "SKILL.md"


class BuildSkillCycleTests(unittest.TestCase):
    def test_the_skill_runs_the_registered_cycle_command_with_its_evidence_flag(self):
        """Adversarial where: the fix loop never names the cycle command,
        names it without the evidence flag, or names a flag the command does
        not accept, so a cycle is judged by hand."""
        calls = re.findall(r"compass test-checkpoint cycle[^`\n]*", SKILL.read_text(encoding="utf-8"))
        self.assertTrue(calls, "the build skill never runs `compass test-checkpoint cycle`")
        self.assertIn("test-checkpoint", maincli.VALID_COMMANDS)
        accepted = set(re.findall(r"--[a-z][a-z-]*", test_checkpoint.USAGE))
        self.assertIn("--evidence", accepted)
        given = [set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", call)) for call in calls]
        self.assertTrue(any("--evidence" in flags for flags in given), calls)
        for call, flags in zip(calls, given):
            with self.subTest(call=call[:80]):
                self.assertEqual(flags - accepted, set())


if __name__ == "__main__":
    unittest.main()
