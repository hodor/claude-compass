"""Tests for TASK-504's mining skill, `plugin/skills/conventions/SKILL.md`.

The skill does not exist yet, so every test fails to read its text until
the task builds the file; the read happens inside each test, never at
module import, so the rest of the suite still collects. The contract
comes from the plan text only: the mining agent drafts entries from the
evidence pack, every entry carries evidence links and lands as status
draft, inconsistent folders are recorded as "no convention here", the
agent's writes stay under `.compass/conventions/` and `.compass/tmp/`,
the agent runs through the dispatch form with its files flag where the
free-form dispatch exists and as a spawned subagent otherwise, and the
drafted set reaches the human as one review whose verdict flips entries
to active, edits them, or leaves them draft.

Adversarial themes: a skill rewrite that drops the draft status or the
evidence links, one that stops naming the no-convention case, one that
lets the mining agent write beside the vault, one that loses the cheap
dispatch form or its fallback, one that drops the single review gate, one
that slips dash characters into the shipped prose, and one that drops the
ban on writing files of the mined project itself.
"""

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SKILL = REPO / "plugin" / "skills" / "conventions" / "SKILL.md"


def squash(text):
    return re.sub(r"\s+", " ", text).lower()


class ConventionsSkillTests(unittest.TestCase):
    def setUp(self):
        self.text = SKILL.read_text(encoding="utf-8")

    def test_skill_tells_the_mining_agent_to_land_drafts_with_evidence_links(self):
        """Adversarial where: the skill forgets that entries land as
        status draft or that each carries evidence links, so the mined set
        either loads before the human approves it or reaches the one gate
        with claims no one can check."""
        body = squash(self.text)
        self.assertIn(".compass/conventions", body)
        self.assertIn("draft", body)
        self.assertRegex(body, r"evidence.{0,40}link")

    def test_skill_names_the_no_convention_case_for_inconsistent_folders(self):
        """Adversarial where: the skill omits the no-convention case, so
        the mining agent invents a rule for a folder whose code is split
        evenly instead of recording the honest absence."""
        self.assertIn("no convention here", squash(self.text))

    def test_skill_confines_the_mining_agents_writes_to_drafts_and_scratch(self):
        """Adversarial where: the skill forgets one of the two write
        homes, so the mining agent plants scratch or drafts inside the
        mined project's own files, the leak the fixture-hash tests exist
        to catch."""
        body = squash(self.text)
        self.assertIn(".compass/conventions", body)
        self.assertIn(".compass/tmp", body)

    def test_skill_names_the_dispatch_form_and_the_subagent_fallback(self):
        """Adversarial where: the skill drops the cheap dispatch form, so
        the mining agent runs on the session's model instead of the
        cheapest enabled family, or drops the fallback, so a host without
        the free-form dispatch cannot run the miner at all."""
        body = squash(self.text)
        self.assertIn("compass dispatch", body)
        self.assertIn("--files", body)
        self.assertIn("subagent", body)

    def test_skill_presents_the_drafted_set_as_one_review_with_its_verdict(self):
        """Adversarial where: the skill loses the single review gate or
        the verdict's outcomes, so the human never sees the drafted set as
        one surface, or cannot flip an entry to active, edit it, or leave
        it draft."""
        body = squash(self.text)
        self.assertIn("review", body)
        self.assertIn("active", body)
        self.assertIn("draft", body)

    def test_skill_forbids_the_mining_agent_from_writing_into_the_mined_project(self):
        """Adversarial where: the skill drops the ban on writing files of
        the mined project, so a dispatched mining agent edits the very
        repository it mines instead of only the vault's drafts and
        scratch, the leak the fixture-hash tests exist to catch."""
        self.assertIn("never a file of the mined project", squash(self.text))

    def test_skill_text_carries_no_dash_characters(self):
        """Adversarial where: the skill's prose introduces an em-dash or
        en-dash, which the repository bans in every file a task writes,
        and a wording check never sees."""
        for char, name in ((chr(0x2014), "em-dash"), (chr(0x2013), "en-dash")):
            with self.subTest(char=name):
                self.assertNotIn(char, self.text)


if __name__ == "__main__":
    unittest.main()
