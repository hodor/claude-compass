"""Tests for `plugin/skills/control-loop/SKILL.md`, the guided creation of a control
loop step by step.

Public contract these tests pin:

    Frontmatter `name: control-loop` and a non-empty `description`.

    Sections headed `## Step N: ...` numbered from 0 without a gap, in order,
    each holding a line that starts with `Done when:` (bold markers allowed).

    Every `compass loop <subcommand>` the skill names is a subcommand listed in
    `commands/loop.py`'s `USAGE`.

    The skill points to `loop_templates/loop.json` for the defaults instead of
    restating them: no numeric default of that template appears beside its key.

Adversarial themes: a step missing its checkable criterion, a renamed or
invented subcommand, and a template default copied into prose where it goes
stale.
"""

import json
import re
import sys
import unittest
from pathlib import Path

CLI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CLI_DIR))

from commands import loop as loop_command  # noqa: E402

PLUGIN = CLI_DIR.parent
SKILL = PLUGIN / "skills" / "control-loop" / "SKILL.md"
LOOP_TEMPLATE = CLI_DIR / "loop_templates" / "loop.json"

STEP_HEADING = re.compile(r"^## Step (\d+)\b.*$", re.MULTILINE)
DONE_WHEN = re.compile(r"^\s*(?:[-*]\s+)?\**Done when:", re.MULTILINE)
LOOP_SUBCOMMAND = re.compile(r"\bcompass[ \t]+loop[ \t]+([a-z][a-z0-9-]*)")
NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?!\w|\.\d)")


def read_skill():
    return SKILL.read_text(encoding="utf-8")


def frontmatter(text):
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fields = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip().strip('"')
    return {}


def step_sections(text):
    """Map step number -> section body, from each `## Step N` heading to the
    next level-2 heading."""
    sections = {}
    headings = list(re.finditer(r"^## .*$", text, re.MULTILINE))
    for index, heading in enumerate(headings):
        match = STEP_HEADING.match(heading.group(0))
        if not match:
            continue
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        sections[int(match.group(1))] = text[heading.end():end]
    return sections


def usage_subcommands():
    return set(re.findall(r"compass loop ([a-z][a-z0-9-]*)", loop_command.USAGE))


class LoopSkillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read_skill()
        cls.steps = step_sections(cls.text)

    def test_frontmatter_names_control_loop_with_a_description(self):
        fields = frontmatter(self.text)
        self.assertEqual(fields.get("name"), "control-loop")
        self.assertTrue(fields.get("description"), "description is empty")

    def test_steps_run_contiguously_from_zero_each_with_done_when(self):
        numbers = [int(m.group(1)) for m in STEP_HEADING.finditer(self.text)]
        self.assertTrue(numbers, "the skill has no `## Step N` heading")
        self.assertEqual(numbers, list(range(len(numbers))))
        missing = [n for n, body in sorted(self.steps.items()) if not DONE_WHEN.search(body)]
        self.assertEqual(missing, [], "steps without a Done when: line")

    def test_every_loop_subcommand_named_is_in_usage(self):
        named = set(LOOP_SUBCOMMAND.findall(self.text))
        self.assertTrue(named, "the skill names no compass loop subcommand")
        unknown = sorted(named - usage_subcommands())
        self.assertEqual(unknown, [])

    def test_no_template_default_beside_its_key(self):
        """Adversarial where: the prose restates `max_turns: 30` or a budget
        default, which goes stale the day the template changes."""
        template = json.loads(LOOP_TEMPLATE.read_text(encoding="utf-8"))
        offenders = []
        for key, default in template.items():
            if isinstance(default, bool) or not isinstance(default, (int, float)):
                continue
            for line in self.text.splitlines():
                for found in re.finditer(r"(?<![\w])" + re.escape(key) + r"(?![\w])", line):
                    window = line[max(0, found.start() - 15):found.end() + 30]
                    numbers = [float(n) for n in NUMBER.findall(window)]
                    if float(default) in numbers:
                        offenders.append(f"{key}={default}: {line.strip()}")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
