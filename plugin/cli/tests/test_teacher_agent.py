"""The teacher agent definition: frontmatter, the method it follows, and its
place in the model roster, the capture hook and the texts that count agents."""

import json
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import decklib  # noqa: E402
import modelslib  # noqa: E402

PLUGIN = Path(__file__).resolve().parents[2]
TEACHER = PLUGIN / "templates" / "agents" / "teacher.md"


def split_agent(text):
    """Return `(frontmatter dict, body)` for an agent definition."""
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
    assert match, "agent file has no frontmatter"
    front = {}
    for line in match.group(1).split("\n"):
        key, _, value = line.partition(":")
        front[key.strip()] = value.strip().strip('"')
    return front, match.group(2)


def tool_set(front):
    return {tool.strip() for tool in front["tools"].split(",")}


class TeacherFrontmatterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = TEACHER.read_text(encoding="utf-8")
        cls.front, cls.body = split_agent(cls.text)

    def test_name_is_teacher(self):
        self.assertEqual(self.front["name"], "teacher")

    def test_tools_hold_write_and_bash_and_not_edit(self):
        tools = tool_set(self.front)
        self.assertEqual(tools, {"Read", "Grep", "Glob", "Write", "Bash"})
        self.assertNotIn("Edit", tools)

    def test_skills_are_obsidian_and_web_review(self):
        skills = {s.strip() for s in self.front["skills"].split(",")}
        self.assertEqual(skills, {"obsidian", "web-review"})

    def test_turn_limit_gives_eight_turns_to_each_card_of_a_full_page(self):
        self.assertGreaterEqual(
            int(self.front["maxTurns"]), 8 * decklib.CARD_LIMIT
        )

    def test_runs_in_the_background(self):
        self.assertEqual(self.front["background"], "true")

    def test_model_and_effort_equal_the_strong_tier_on_claude(self):
        model, effort, _ = modelslib.resolve(
            "teacher", config=modelslib.empty_config(), environ={}
        )
        self.assertEqual(self.front["model"], model)
        self.assertEqual(self.front["effort"], effort)
        self.assertEqual(model, modelslib.HOST_CATALOGS["claude-code"]["strong"])


class TeacherBodyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.body = split_agent(TEACHER.read_text(encoding="utf-8"))[1]

    def test_body_names_the_limits(self):
        self.assertIn(f"{decklib.CARD_LIMIT} cards", self.body)
        self.assertIn(f"{decklib.CARD_WORD_LIMIT} words", self.body)

    def test_method_steps_are_numbered_in_order_from_one(self):
        steps = [int(n) for n in re.findall(r"^(\d+)[.)] ", self.body, re.MULTILINE)]
        self.assertTrue(steps, "the body holds no numbered method step")
        self.assertEqual(steps, list(range(1, len(steps) + 1)))

    def test_no_dash_characters(self):
        self.assertNotIn("\u2014", self.body)
        self.assertNotIn("\u2013", self.body)


class TeacherRosterTests(unittest.TestCase):
    def test_teacher_is_a_strong_tier_agent_file(self):
        self.assertEqual(modelslib.DEFAULT_ROSTER["teacher"], "strong")
        self.assertIn("teacher.md", modelslib.AGENT_FILES)

    def test_every_agent_file_exists_in_templates(self):
        for name in modelslib.AGENT_FILES:
            self.assertTrue((PLUGIN / "templates" / "agents" / name).is_file(), name)


class TeacherHookTests(unittest.TestCase):
    def test_subagent_stop_matcher_lists_both_teacher_names(self):
        data = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        alternatives = data["hooks"]["SubagentStop"][0]["matcher"].split("|")
        self.assertIn("teacher", alternatives)
        self.assertIn("compass:teacher", alternatives)


class AgentCountTextTests(unittest.TestCase):
    def test_every_agent_count_in_skill_or_command_text_is_the_roster_size(self):
        pattern = re.compile(r"\b(\d+)(?:/\d+)? (?:Compass )?agents\b", re.IGNORECASE)
        paths = list((PLUGIN / "skills").rglob("*.md"))
        paths.append(PLUGIN / "cli" / "commands" / "models.py")
        expected = len(modelslib.AGENT_FILES)
        found = 0
        for path in paths:
            for match in pattern.finditer(path.read_text(encoding="utf-8")):
                found += 1
                with self.subTest(file=str(path), text=match.group(0)):
                    self.assertEqual(int(match.group(1)), expected)
        self.assertTrue(found, "no text counts the agents")

    def test_checkup_lists_every_agent(self):
        text = (PLUGIN / "skills" / "checkup" / "SKILL.md").read_text(encoding="utf-8")
        for name in modelslib.AGENT_FILES:
            with self.subTest(agent=name):
                self.assertIn(f"`{name[:-len('.md')]}`", text)


if __name__ == "__main__":
    unittest.main()
