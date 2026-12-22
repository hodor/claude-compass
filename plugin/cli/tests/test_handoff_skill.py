"""The handoff skill's template yields a handoff `compass validate` accepts,
and the skill says how to run the `compass` it calls.

Guards two defects: a template frontmatter missing a property validate
expects of a handoff (every handoff written as instructed then warns), and a
bare `compass` call with no resolvable form (the CLI is not on the Bash
PATH of a session, so the first call fails).
"""

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
from commands import validate  # noqa: E402

PLUGIN = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SKILL = os.path.join(PLUGIN, "skills", "handoff", "SKILL.md")


def read_skill():
    with open(SKILL, encoding="utf-8") as handle:
        return handle.read()


def template_frontmatter(text):
    """The property names of the handoff template's frontmatter: the
    `---` block inside the markdown fence of the Create protocol."""
    fence = re.search(r"```markdown\n(.*?)```", text, re.S)
    if not fence:
        return []
    lines = [line.strip() for line in fence.group(1).splitlines()]
    if not lines or lines[0] != "---":
        return []
    names = []
    for line in lines[1:]:
        if line == "---":
            return names
        match = re.match(r"([a-z_]+):", line)
        if match:
            names.append(match.group(1))
    return []


class HandoffTemplateTests(unittest.TestCase):
    def test_template_carries_every_property_validate_expects_of_a_handoff(self):
        names = template_frontmatter(read_skill())
        self.assertIn("type", names)
        missing = [field for field in validate.EXPECTED_FIELDS["handoff"] if field not in names]
        self.assertEqual(missing, [])

    def test_every_compass_call_names_a_command_and_the_installed_launcher(self):
        """Adversarial where: the skill runs a `compass` subcommand the
        launcher does not register, or a bare `compass` with no resolvable
        form, so the first call of every handoff fails."""
        text = read_skill()
        called = re.findall(r"(?m)^\s*compass ([a-z][a-z-]*)", text)
        self.assertTrue(called, "the skill runs no compass command")
        unknown = sorted(set(called) - maincli.VALID_COMMANDS)
        self.assertEqual(unknown, [])
        self.assertIn(".claude/cli/compass", text)


if __name__ == "__main__":
    unittest.main()
