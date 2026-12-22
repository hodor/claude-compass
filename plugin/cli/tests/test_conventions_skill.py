"""Tests for the mining skill, `plugin/skills/conventions/SKILL.md`.

The mining agent runs through `compass dispatch` with its files flag, so the
flag the skill names must be one the dispatch command accepts. The shipped
prose carries no dash characters.
"""

import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SKILL = REPO / "plugin" / "skills" / "conventions" / "SKILL.md"


class ConventionsSkillTests(unittest.TestCase):
    def setUp(self):
        self.text = SKILL.read_text(encoding="utf-8")

    def test_the_dispatch_flag_the_skill_names_is_a_real_dispatch_flag(self):
        """Adversarial where: the skill tells the mining agent to pass a
        `--files` flag that `compass dispatch` does not accept, so every
        mining run stops on a usage error."""
        from commands import dispatch

        self.assertIn("compass dispatch", self.text)
        self.assertIn("--files", self.text)
        self.assertIn("--files", dispatch.USAGE)

    def test_skill_text_carries_no_dash_characters(self):
        """Adversarial where: the skill's prose introduces an em-dash or
        en-dash, which the repository bans in every file a task writes,
        and a wording check never sees."""
        for char, name in ((chr(0x2014), "em-dash"), (chr(0x2013), "en-dash")):
            with self.subTest(char=name):
                self.assertNotIn(char, self.text)


if __name__ == "__main__":
    unittest.main()
