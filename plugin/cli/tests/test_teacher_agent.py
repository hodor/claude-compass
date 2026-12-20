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

    def test_body_names_the_tools_the_teacher_uses(self):
        for needle in ("tools.md", "glossary.md", "deck build", "deck check",
                       "--meaning"):
            self.assertIn(needle, self.body, needle)

    def test_body_names_the_limits(self):
        self.assertIn("12 cards", self.body)
        self.assertIn("60 words", self.body)

    def test_body_holds_five_numbered_method_steps(self):
        steps = re.findall(r"^([1-5])[.)] ", self.body, re.MULTILINE)
        self.assertEqual(sorted(set(steps)), ["1", "2", "3", "4", "5"])

    def test_picture_comes_before_words_in_the_method(self):
        match = re.search(r"^1[.)] .*$", self.body, re.MULTILINE)
        self.assertIsNotNone(match)
        first = match.group(0).lower()
        self.assertIn("picture", first)
        self.assertLess(first.index("picture"), first.index("word"))

    def test_every_card_cites_record_lines(self):
        self.assertIn("lines", self.body)
        self.assertRegex(self.body, r"(?i)cites?\b.*record lines")

    def test_teacher_writes_nothing_the_record_lacks(self):
        self.assertRegex(self.body, r"(?i)nothing the record does not hold")

    def test_overflow_becomes_a_second_review(self):
        self.assertRegex(self.body, r"(?i)second review")

    def test_returns_page_path_and_unsimplified_points(self):
        self.assertRegex(self.body, r"(?i)page path")
        self.assertRegex(self.body, r"(?i)could not make simple")

    def test_brief_inputs_are_named(self):
        for needle in ("full record", "own words", ".compass/tmp/"):
            self.assertIn(needle, self.body, needle)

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
    def test_no_skill_or_command_text_counts_13_agents(self):
        pattern = re.compile(r"13 agents|13/13|13 Compass agents", re.IGNORECASE)
        paths = list((PLUGIN / "skills").rglob("*.md"))
        paths.append(PLUGIN / "cli" / "commands" / "models.py")
        for path in paths:
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(pattern.search(text), str(path))

    def test_guide_skill_names_the_teacher(self):
        text = (PLUGIN / "skills" / "guide" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("teacher", text)

    def test_checkup_lists_the_teacher_among_the_agents(self):
        text = (PLUGIN / "skills" / "checkup" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("`teacher`", text)


if __name__ == "__main__":
    unittest.main()
