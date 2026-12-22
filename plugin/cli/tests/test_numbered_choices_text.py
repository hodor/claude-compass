"""Tests for the text that carries numbered choices to the human: the AGENTS.md
section dsh loads from the rules files, the size budget of the always-loaded
rules file and the guide skill, and the option bullets of the skills and agent
templates.

Adversarial themes: an AGENTS.md that lost or reordered a rules file, a file
that grew past its budget, and an option bullet whose label starts with a
digit (so the tool, which numbers its options, shows the number twice)."""

import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hostlib  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
RULES_DIR = REPO / "plugin" / "templates" / "rules"
PIPELINE = RULES_DIR / "compass-pipeline.md"
SKILLS = sorted((REPO / "plugin" / "skills").glob("*/SKILL.md"))
AGENTS = sorted((REPO / "plugin" / "templates" / "agents").glob("*.md"))

MAX_LINES = 141
MAX_BYTES = 12419


def squash(text):
    return re.sub(r"\s+", " ", text).lower()


def line_count(path):
    return len(path.read_text(encoding="utf-8").splitlines())


def byte_count(path):
    return len(path.read_bytes())


def option_labels(text):
    """Labels of `- **Label...:**` bullets: bold text closed by a colon
    inside the bold span, the form every option bullet takes."""
    return [
        m.group(1).strip() for m in re.finditer(r"(?m)^\s*- \*\*([^*]+?):\*\*", text)
    ]


class NumberedChoicesTextTest(unittest.TestCase):

    def test_pipeline_rules_stay_within_the_line_and_byte_budget(self):
        """Adversarial where: the numbering rule is added on top of the text it
        sits among, growing the file every session loads; the byte bound is
        checked separately because a long line passes a line count."""
        self.assertLessEqual(line_count(PIPELINE), MAX_LINES)
        self.assertLessEqual(byte_count(PIPELINE), MAX_BYTES)

    def test_dsh_instructions_carry_every_rules_file_in_order(self):
        """Adversarial where: the rule reaches `.claude/rules` but the AGENTS.md
        section dsh loads (a host with no AskUserQuestion, where every choice
        is text) is built from other text, drops a rules file, or reorders
        them."""
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            hostlib.materialize_dsh_instructions(project, RULES_DIR)
            agents_md = (project / "AGENTS.md").read_text(encoding="utf-8")
        rules = sorted(RULES_DIR.glob("*.md"))
        self.assertTrue(rules, "no rules file ships")
        position = 0
        for path in rules:
            body = path.read_text(encoding="utf-8").replace("\r\n", "\n").strip()
            with self.subTest(rule=path.name):
                found = agents_md.find(body, position)
                self.assertNotEqual(found, -1, "rules file missing or out of order")
                position = found + len(body)

    def test_no_option_bullet_label_starts_with_a_digit(self):
        """Adversarial where: a skill or agent writes its options as
        `- **1. Approve:**`, so the tool, which numbers its options, shows the
        number twice. Only `- **Label:**` bullets count; numbered protocol
        steps and bold bullets that close the colon outside the bold do not."""
        found = 0
        for path in SKILLS + AGENTS:
            labels = option_labels(path.read_text(encoding="utf-8"))
            found += len(labels)
            for label in labels:
                with self.subTest(file=f"{path.parent.name}/{path.name}", label=label):
                    self.assertFalse(
                        label[0].isdigit(), "option label starts with a digit"
                    )
        self.assertGreaterEqual(
            found, 20, "the bullet pattern found too few option bullets"
        )


GUIDE = REPO / "plugin" / "skills" / "guide" / "SKILL.md"
GUIDE_MAX_LINES = 87
GUIDE_MAX_BYTES = 4132


class GuideSizeTest(unittest.TestCase):
    """The guide skill loads on every guide run, so its size is bounded."""

    def test_guide_stays_within_the_line_and_byte_budget(self):
        """Adversarial where: the question lines are added on top of the text
        they sit among, growing a skill loaded on every guide run; the byte
        bound is checked separately because a long line passes a line count,
        and both bounds sit exactly at today's size so one added byte fails."""
        self.assertLessEqual(line_count(GUIDE), GUIDE_MAX_LINES)
        self.assertLessEqual(byte_count(GUIDE), GUIDE_MAX_BYTES)


if __name__ == "__main__":
    unittest.main()
