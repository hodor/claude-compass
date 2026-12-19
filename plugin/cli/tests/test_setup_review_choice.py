"""Tests for how the setup and update skills describe the review choice: the
browser listed first and recommended, the Markdown editors offered as a
preference, the review rule in `verify.md`, and the update report relaying the
move of a project that names a Markdown editor to the browser.

The skills are text the orchestrator follows, so the tests read the shipped
files and hold the words that make the behavior: order, the one label, the
command each option runs, the single question.

Options are bullet lines, as the file's own CLAUDE.md question writes them.

Adversarial themes: the recommendation left on Obsidian or on a second option;
the browser listed after an editor; an editor offered without saying it is a
preference, or without its PATH condition; a second question for
`markdown_editor`; the banned question or recommendation sentence anywhere in
the skills; the rule in `verify.md` still putting the editor first;
the update skill reporting the change without relaying the line.
"""

import re
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2] / "skills"
SETUP = (SKILLS / "setup" / "SKILL.md").read_text(encoding="utf-8")
VERIFY = (SKILLS / "setup" / "verify.md").read_text(encoding="utf-8")
UPDATE = (SKILLS / "update" / "SKILL.md").read_text(encoding="utf-8")
STALE_RECOMMENDATION = "Obsidian when the project already has a `.obsidian/` folder"


def section(text, heading):
    """The lines from the `###` heading starting with `heading` to the next
    heading of the same or a higher level."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"### {heading}"))
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"#{1,3} ", lines[i])), len(lines))
    return "\n".join(lines[start:end])


def rule_paragraph(text):
    """The paragraph of `text` that states the review editor rule."""
    return next(p for p in text.split("\n\n") if "review_editor" in p)


def bullets(block):
    return [line.strip() for line in block.splitlines() if re.match(r"\s*(?:[-*]|\d+\.)\s", line)]


def option(block, name):
    found = [line for line in bullets(block) if name.lower() in line.lower()]
    assert found, f"no option names {name}"
    return found[0]


class SetupChoice(unittest.TestCase):
    def setUp(self):
        self.block = section(SETUP, "4b.")

    def test_the_question_is_where_reviews_open_and_the_old_wording_is_gone(self):
        """Adversarial where: setup also asks "Which editor should reviews open
        in?", or the recommendation of Obsidian for a project with a
        `.obsidian/` folder appears in setup, `verify.md` or the update skill
        and steers the choice away from the browser."""
        self.assertIn("Where should reviews open?", self.block)
        self.assertNotIn("Which editor should reviews open in?", SETUP)
        for name, text in (("setup", SETUP), ("verify.md", VERIFY), ("update", UPDATE)):
            with self.subTest(name):
                self.assertNotIn(STALE_RECOMMENDATION, text)
                self.assertNotRegex(text, r"(?is)recommended[^.]*\.obsidian")

    def test_the_browser_comes_first_and_alone_carries_the_recommendation(self):
        """Adversarial where: the browser is listed after an editor, the label
        stays on Obsidian or lands on a second option, or the browser option
        has no command, so choosing it writes nothing."""
        options = bullets(self.block)
        self.assertIn("Your browser (Recommended)", options[0])
        self.assertEqual([line for line in options if "(Recommended)" in line], [options[0]])
        position = {name: options.index(option(self.block, name)) for name in ("Obsidian", "VS Code", "Cursor")}
        self.assertLess(0, min(position.values()))
        self.assertLess(position["Obsidian"], position["VS Code"])
        self.assertLess(position["VS Code"], position["Cursor"])
        self.assertIn("compass review --editor web", self.block)

    def test_each_editor_is_offered_as_a_preference_that_runs_its_own_command(self):
        """Adversarial where: an editor is offered without saying it is the
        project preference (so the human cannot tell it is a different choice
        from the browser), VS Code or Cursor is offered on a machine without
        its command, or the answer is not passed to `--editor`."""
        for name in ("Obsidian", "VS Code", "Cursor"):
            with self.subTest(name):
                line = option(self.block, name)
                self.assertRegex(line, r"(?i)preference")
                self.assertRegex(line, r"(?i)opens? reviews in")
        self.assertRegex(self.block, r"(?s)`code`.{0,40}PATH")
        self.assertRegex(self.block, r"(?s)`cursor`.{0,40}PATH")
        explicit = all(f"--editor {name}" in self.block for name in ("obsidian", "vscode", "cursor"))
        self.assertTrue(explicit or re.search(r"--editor <(?:answer|name|editor)>", self.block))

    def test_setup_asks_one_question_and_leaves_markdown_editor_unset(self):
        """Adversarial where: setup asks a second question for the editor that
        Open uses, writes `markdown_editor` itself, or lets `migrate` skip the
        question or hide a held preference below the browser."""
        quoted_questions = re.findall(r'"[^"\n]*\?"', self.block)
        self.assertEqual(quoted_questions, ["\"Where should reviews open?\""])
        self.assertRegex(self.block, r"markdown_editor[^.]*unset|unset[^.]*markdown_editor")
        self.assertRegex(self.block, r"(?i)system")
        self.assertIn("migrate", self.block)
        sentences = re.split(r"(?<=[.!?])\s+", self.block)
        self.assertTrue(
            any("review_prefers" in s and re.search(r"(?i)\bfirst\b", s) for s in sentences),
            "no sentence puts a held review_prefers preference first",
        )


class VerifyRule(unittest.TestCase):
    def test_the_rule_puts_the_browser_before_the_editors_and_names_the_preference(self):
        """Adversarial where: `verify.md` describes the setting, then the
        first ready editor, so a person or agent checking a review reads the
        browser out of the rule, or the preference line is not named."""
        paragraph = rule_paragraph(VERIFY)
        self.assertIn("review_prefers: markdown", paragraph)
        self.assertIn("`web`", paragraph)
        browser = paragraph.index("browser")
        self.assertLess(browser, paragraph.index("first editor"))
        self.assertLess(browser, paragraph.index("installed"))


class UpdateReport(unittest.TestCase):
    def test_the_report_relays_the_change_line_as_it_is(self):
        """Adversarial where: the update moves a project to the browser
        and the report of `/compass:update` never mentions it, so the human
        finds the change by surprise, or the skill rewords the line instead of
        relaying it."""
        block = section(UPDATE, "7.")
        sentences = re.split(r"(?<=[.!?])\s+", block)
        relaying = [s for s in sentences if "reviews now open in your browser" in s]
        self.assertTrue(relaying, "step 7 never names the change line")
        self.assertTrue(any("as it is" in s for s in relaying), relaying)


if __name__ == "__main__":
    unittest.main()
