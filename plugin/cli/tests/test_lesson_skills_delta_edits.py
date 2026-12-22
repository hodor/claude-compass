"""Checks over the consolidate and lesson-write skill text: neither file
carries a long dash."""

import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2] / "skills"
CONSOLIDATE = SKILLS / "consolidate" / "SKILL.md"
LESSON_WRITE = SKILLS / "lesson-write" / "SKILL.md"


def read(path):
    return path.read_text(encoding="utf-8")


class DashTests(unittest.TestCase):
    def test_skill_files_carry_no_em_or_en_dash(self):
        """Adversarial where: an edited sentence introduces U+2014 or U+2013,
        which the project forbids in every output."""
        banned = (chr(0x2014), chr(0x2013))
        for path in (CONSOLIDATE, LESSON_WRITE):
            with self.subTest(file=path.parent.name):
                text = read(path)
                for ch in banned:
                    self.assertNotIn(ch, text, f"U+{ord(ch):04X} in {path.parent.name}")


if __name__ == "__main__":
    unittest.main()
