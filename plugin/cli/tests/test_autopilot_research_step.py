"""The autopilot skill's plan-approval checkpoint carries the grading the
research entry point's gate settled, and the autopilot may use every tool the
entry point declares.

Guards two defects: the grading field spelled differently from the research
entry point's, so the gate's answer never reaches the checkpoint by name; and a
tool the research entry point needs missing from the autopilot's allowed tools.
"""

import os
import re
import unittest

PLUGIN = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AUTOPILOT = os.path.join(PLUGIN, "skills", "autopilot", "SKILL.md")
RESEARCH = os.path.join(PLUGIN, "skills", "research", "SKILL.md")


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


class AutopilotResearchStepTests(unittest.TestCase):
    def setUp(self):
        self.text = read(AUTOPILOT)

    def test_grading_field_is_spelled_as_the_research_entry_point_spells_it(self):
        research = read(RESEARCH)
        for state in ("grading: allowed", "grading: refused"):
            with self.subTest(state=state):
                self.assertIn(state, research)
                self.assertIn(state, self.text)

    def test_autopilot_holds_every_tool_the_research_entry_point_declares(self):
        def tools(text):
            match = re.search(r"^allowed-tools:\s*\[(.*?)\]", text, re.M)
            self.assertIsNotNone(match)
            return {t.strip() for t in match.group(1).split(",")}

        missing = tools(read(RESEARCH)) - tools(self.text)
        self.assertEqual(missing, set())


if __name__ == "__main__":
    unittest.main()
