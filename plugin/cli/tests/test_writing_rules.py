"""Tests for the writing rules the obsidian skill teaches and the one pointer
line the pipeline rules carry: the five callout types, and the Document
Writing section that points to the skill.

Adversarial themes: a rule that names a sixth callout type, a pointer that
lands outside the Document Writing section."""

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SKILL_DIR = REPO / "plugin" / "skills" / "obsidian"
PIPELINE = REPO / "plugin" / "templates" / "rules" / "compass-pipeline.md"

GITHUB_CALLOUTS = {"note", "tip", "important", "warning", "caution"}


class SkillFolder:
    """The obsidian skill's text: `SKILL.md` and the side files beside it, so
    a rule is found whichever file of the skill holds it."""

    @staticmethod
    def read_text(encoding="utf-8"):
        return "\n\n".join(p.read_text(encoding=encoding) for p in sorted(SKILL_DIR.glob("*.md")))


SKILL = SkillFolder()


def squash(text):
    return re.sub(r"\s+", " ", text).lower()


def section(text, heading):
    """The body under a `## heading`, up to the next `## ` heading."""
    return text.split(heading, 1)[1].split("\n## ", 1)[0]


class WritingRulesTest(unittest.TestCase):
    def test_skill_names_the_five_github_callout_types_and_no_other(self):
        """Adversarial where: the skill teaches an Obsidian-only callout type
        (`[!info]`, `[!question]`, `[!example]`) that GitHub draws as a plain
        quote, or leaves one of the five GitHub types unnamed."""
        text = SKILL.read_text(encoding="utf-8")
        used = {m.lower() for m in re.findall(r"\[!([A-Za-z][A-Za-z-]*)\]", text)}
        self.assertEqual(used - GITHUB_CALLOUTS, set(), "types beyond the five GitHub draws")
        self.assertEqual(GITHUB_CALLOUTS - used, set(), "GitHub types the skill never names")

    def test_pipeline_rules_point_to_the_skill(self):
        """Adversarial where: the pointer line lands outside the Document
        Writing section where a writer never meets it."""
        text = PIPELINE.read_text(encoding="utf-8")
        body = section(text, "## Document Writing")
        self.assertRegex(squash(body), r"obsidian")


if __name__ == "__main__":
    unittest.main()
