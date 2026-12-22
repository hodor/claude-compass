"""The setup skill offers longer session retention through `compass retention`.

Guards two defects: the offer step disappearing from the skill, and the skill
naming a `compass` subcommand that is not registered in `COMMAND_SPECS`.
"""

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
from commands import retention  # noqa: E402

SKILL = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "skills", "setup", "SKILL.md",
)

# `compass <word>` where word is a lowercase kebab-case command token.
# Slash commands (`/compass:vision`) have a colon right after `compass`
# and never match; capitalised prose ("Compass is", "compass CLI") neither.
COMMAND_REF = re.compile(r"\bcompass[ \t]+([a-z][a-z0-9-]*)\b")
INLINE_CODE = re.compile(r"`([^`\n]+)`")
OFFERED_DAYS = re.compile(r"\bcompass[ \t]+retention[ \t]+--set[ =]([^\s`]+)")


def read_skill():
    with open(SKILL, encoding="utf-8") as handle:
        return handle.read()


def command_references(text):
    """Subcommand names the skill invokes: tokens inside inline code spans
    and non-comment lines of fenced code blocks. Plain prose is ignored."""
    names = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            if line.lstrip().startswith("#"):
                continue
            segments = [line]
        else:
            segments = INLINE_CODE.findall(line)
        for segment in segments:
            names.extend(COMMAND_REF.findall(segment))
    return names


class SetupRetentionTests(unittest.TestCase):
    def test_every_offered_retention_value_is_accepted(self):
        """Adversarial where: the skill offers a `--set` value the retention
        command refuses, so the human copies a line that fails."""
        offered = OFFERED_DAYS.findall(read_skill())
        self.assertTrue(offered, "setup skill offers no retention value")
        for raw in offered:
            with self.subTest(value=raw):
                self.assertIsNotNone(retention._parse_days(raw))

    def test_every_named_command_is_registered(self):
        registered = {name for name, _ in maincli.COMMAND_SPECS}
        names = command_references(read_skill())
        self.assertIn("retention", names)
        unknown = sorted({n for n in names if n not in registered})
        self.assertEqual(unknown, [], "setup skill names unregistered commands")

    def test_reference_parser_skips_slash_commands_and_prose(self):
        sample = (
            "Run `/compass:vision` then `compass doctor`.\n"
            "The compass CLI and Compass is prose, compass vault too.\n"
            "```bash\n"
            "# the compass binary comment\n"
            "python .claude/cli/compass sync\n"
            "```\n"
        )
        self.assertEqual(command_references(sample), ["doctor", "sync"])


if __name__ == "__main__":
    unittest.main()
