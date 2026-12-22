"""Tests for the commands the build and autopilot skills name: every
`compass <command>` they tell the agent to run is a registered command, and
every flag given to a command that publishes its usage text is one that usage
lists.

Adversarial themes: a skill that names a command the CLI does not register,
or a flag the command does not accept, so the agent runs a command that fails.
"""

import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
BUILD = REPO / "plugin" / "skills" / "build" / "SKILL.md"
AUTOPILOT = REPO / "plugin" / "skills" / "autopilot" / "SKILL.md"

CALL = re.compile(r"compass ([a-z][a-z-]*)([^`\n]*)")
FLAG = re.compile(r"(?<![\w-])--[a-z][a-z-]*")


def usage_flags(command):
    """The flags the command's usage text lists, or None when the command
    publishes no usage text."""
    module = __import__("commands." + command.replace("-", "_"), fromlist=["USAGE"])
    usage = getattr(module, "USAGE", None)
    return set(FLAG.findall(usage)) if usage else None


def named_calls(path):
    """(command, rest of the line) of every `compass <command>` in `path`."""
    return CALL.findall(path.read_text(encoding="utf-8"))


class BuildSkillDispatchTests(unittest.TestCase):
    def test_every_command_the_skills_name_is_registered_with_flags_it_accepts(self):
        """Adversarial where: the build skill's dispatch step names
        `compass dispatch --explain` with a flag the dispatcher dropped, or a
        skill names a command that is not registered."""
        for path in (BUILD, AUTOPILOT):
            calls = named_calls(path)
            self.assertTrue(calls, path.name)
            for command, rest in calls:
                with self.subTest(file=path.name, command=command, call=rest.strip()[:80]):
                    self.assertIn(command, maincli.VALID_COMMANDS)
                    accepted = usage_flags(command)
                    if accepted is not None:
                        self.assertEqual(set(FLAG.findall(rest)) - accepted, set())

    def test_the_build_skill_sends_a_builder_through_dispatch(self):
        """Adversarial where: the build skill loses its `compass dispatch`
        command, so no builder ever runs on a cheaper family."""
        self.assertIn("dispatch", {command for command, _ in named_calls(BUILD)})


if __name__ == "__main__":
    unittest.main()
