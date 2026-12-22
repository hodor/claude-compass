"""Checks on the Fountain skill text and the setup and update guidance that
installs Fountain.

The skill keeps its loader frontmatter, stays inside its word budget, and calls
only checker functions that `compassapi.fountain` defines. None of the files
carries a long dash.
"""

import re
import sys
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[3]
FOUNTAIN = REPO / "plugin" / "skills" / "fountain" / "SKILL.md"
SETUP = REPO / "plugin" / "skills" / "setup" / "SKILL.md"
VERIFY = REPO / "plugin" / "skills" / "setup" / "verify.md"
UPDATE = REPO / "plugin" / "skills" / "update" / "SKILL.md"

sys.path.insert(0, str(REPO / "plugin" / "cli"))

from compassapi import fountain  # noqa: E402


def read(path):
    assert path.is_file(), f"Required skill is missing: {path}"
    return path.read_text(encoding="utf-8")


class FountainSkillTextTest(unittest.TestCase):
    def setUp(self):
        self.text = read(FOUNTAIN)

    def test_loader_frontmatter_names_the_skill_and_carries_a_description(self):
        header = re.match(r"\A---\n(.*?)\n---(?:\n|$)", self.text, re.S)
        self.assertIsNotNone(header, "the skill needs loader frontmatter")
        self.assertRegex(header.group(1), r"(?m)^name:\s*fountain\s*$")
        description = re.search(
            r"(?m)^description:([^\n]*(?:\n[ \t]+[^\n]*)*)", header.group(1)
        )
        self.assertIsNotNone(description, "the loader needs a description")
        self.assertTrue(description.group(1).strip())

    def test_skill_fits_word_budget_and_uses_allowed_punctuation(self):
        self.assertLessEqual(len(self.text.split()), 800)
        for character in (chr(0x2013), chr(0x2014)):
            self.assertNotIn(character, self.text)

    def test_every_checker_function_the_skill_calls_exists(self):
        """Adversarial where: the skill tells an agent to run a checker
        function that `compassapi.fountain` does not define, so every check
        after a script edit stops on an AttributeError."""
        called = set(re.findall(r"\bfountain\.(\w+)\(", self.text))
        self.assertTrue(called, "the skill names no checker call")
        missing = sorted(name for name in called
                         if not callable(getattr(fountain, name, None)))
        self.assertEqual(missing, [])


class FountainInstallGuidanceTest(unittest.TestCase):
    """Setup, its verification side file and update describe how Fountain
    reaches a project."""

    def setUp(self):
        self.setup = read(SETUP)
        self.verify = read(VERIFY)
        self.update = read(UPDATE)

    def test_guidance_uses_no_long_dashes(self):
        for name, text in (("setup", self.setup), ("verify", self.verify), ("update", self.update)):
            for character in (chr(0x2013), chr(0x2014)):
                with self.subTest(file=name, character=hex(ord(character))):
                    self.assertNotIn(character, text)


if __name__ == "__main__":
    unittest.main()
