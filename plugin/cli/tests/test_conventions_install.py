"""Tests for how the install skills carry the conventions store.

`plugin/skills/setup/SKILL.md` seeds the empty `.compass/conventions/`
folder in its vault scaffold, runs `compass sync` once so the folder's
`index.md` is the generated file, and verifies the `conventions --hook`
entry in `.claude/settings.json`. `plugin/skills/update/SKILL.md` seeds a
missing folder on an older install, regenerates the index on every update,
leaves every entry file alone, and reports the active count. The skills
are the contract: an agent follows their text, so the text is what these
tests read.

Adversarial themes: a scaffold tree that omits the folder, a seed that
creates the folder but never runs the sync that writes its index, a hook
check that is dropped, an update that still claims the vault is untouched,
and an update that names no index regeneration or says nothing about the
entry files it must leave alone.
"""

import re
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2] / "skills"


def read_skill(name):
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def read_section(text, heading_prefix):
    """The body of the `##` or `###` section whose heading starts with
    `heading_prefix`, up to the next heading of the same or higher level."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines)
                 if line.startswith(heading_prefix))
    level = len(lines[start]) - len(lines[start].lstrip("#"))
    body = []
    for line in lines[start + 1:]:
        marks = len(line) - len(line.lstrip("#"))
        if line.startswith("#") and 0 < marks <= level and line[marks] == " ":
            break
        body.append(line)
    return "\n".join(body)


def split_paragraphs(text):
    return [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text)]


def find_conventions_paragraphs(text):
    return [p for p in split_paragraphs(text) if "conventions" in p.lower()]


class SetupSkillTests(unittest.TestCase):
    def setUp(self):
        self.text = read_skill("setup")

    def test_scaffold_lists_the_store_folder_and_runs_sync_once_for_its_index(self):
        """Adversarial where: the scaffold tree omits `conventions/`, or the
        folder is created without the `compass sync` run, so a new project
        ships a store whose `index.md` is absent or hand written instead of
        the generated file. Both claims are read inside the new-project
        scaffold section."""
        scaffold = read_section(self.text, "### 3A")
        tree = re.search(r"```\n(\.compass/\n.*?)```", scaffold, re.DOTALL)
        self.assertIsNotNone(tree, "3A has no scaffold tree")
        self.assertRegex(tree.group(1), r"(?m)^\s+conventions/")
        seeding = [p for p in split_paragraphs(scaffold)
                   if "conventions" in p.lower() and "compass sync" in p]
        self.assertTrue(
            seeding, "3A names no `compass sync` run for the conventions index")
        self.assertRegex(" ".join(seeding).lower(), r"index")

    def test_setup_verifies_and_reports_the_conventions_hook_entry(self):
        """Adversarial where: the copied manifest carries the entry but the
        skill never checks that it reached `.claude/settings.json` or never
        reports it, so a merge that dropped it ships a store whose rules
        never load. The check is read in the hooks step, the report line in
        the setup report."""
        hooks = read_section(self.text, "### 2b")
        verifying = [p for p in split_paragraphs(hooks)
                     if "conventions --hook" in p and "settings.json" in p]
        self.assertTrue(
            verifying, "step 2b never names the `conventions --hook` entry in settings.json")
        report = read_section(self.text, "## Output format")
        self.assertIn("conventions", report.lower())


class UpdateSkillTests(unittest.TestCase):
    def setUp(self):
        self.text = read_skill("update")

    def test_the_vault_is_no_longer_claimed_untouched_without_the_index_exception(self):
        """Adversarial where: the description and the opening line keep
        saying the `.compass` vault is never touched while the update now
        rewrites the generated conventions index, so a reader trusts a
        promise the skill breaks. Every line that makes the claim must name
        the conventions index in the same line."""
        claim = re.compile(
            r"does not touch the \.compass vault|vault is never touched",
            re.IGNORECASE)
        lines = [line for line in self.text.splitlines() if claim.search(line)]
        self.assertTrue(lines, "the vault-untouched claim is gone from both places")
        unqualified = [line[:80] for line in lines
                       if "conventions" not in line.lower()]
        self.assertEqual(unqualified, [])

    def test_update_seeds_a_missing_store_and_regenerates_the_index_leaving_entries_alone(self):
        """Adversarial where: the skill regenerates nothing (the index goes
        stale on an older install), seeds nothing (the hook fires against
        no folder), or fails to say the entry files are never written or
        removed, so an agent is free to rewrite them. Rows: the seed of a
        missing folder, the regeneration through `compass sync`, the
        entry-file promise."""
        text = " ".join(find_conventions_paragraphs(self.text)).lower()
        self.assertTrue(text, "update names the conventions store nowhere")
        rows = {
            "seeds a missing folder": r"(missing|absent|older install|no conventions)",
            "regenerates the index with sync": r"index.*(regenerat|compass sync)|(regenerat|compass sync).*index",
            "leaves entry files alone": r"(never|not|leaves?|untouched|unchanged|without touching)[^.]{0,60}entr(y|ies)|entr(y|ies)[^.]{0,60}(never|untouched|unchanged|left alone)",
        }
        missing = [name for name, pattern in rows.items()
                   if not re.search(pattern, text)]
        self.assertEqual(missing, [], text)

    def test_update_report_names_the_active_count_line(self):
        """Adversarial where: the update runs the regeneration but its
        report omits the `conventions: N active` line, so the human cannot
        see that the store was read, or the count format drifts away from
        the line doctor and sync print."""
        report = read_section(self.text, "### 7")
        self.assertIn("conventions: n active", re.sub(r"\s+", " ", report).lower())
