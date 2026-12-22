"""Tests for how the setup and update skills describe the review choice: the
browser listed first and recommended, every review surface offered through
`compass review --editor`, one question, and the update report relaying the
move of a project that names a Markdown editor to the browser.

Options are bullet lines.

Adversarial themes: the recommendation left on Obsidian or on a second option;
the browser listed after an editor; a surface the CLI registers that setup does
not offer; a second question; the update skill waiting for another line than
the one the CLI prints.
"""

import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import review_surfaces  # noqa: E402
import reviewlib  # noqa: E402

SKILLS = Path(__file__).resolve().parents[2] / "skills"
SETUP = (SKILLS / "setup" / "SKILL.md").read_text(encoding="utf-8")
UPDATE = (SKILLS / "update" / "SKILL.md").read_text(encoding="utf-8")


def section(text, heading):
    """The lines from the `###` heading starting with `heading` to the next
    heading of the same or a higher level."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"### {heading}"))
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"#{1,3} ", lines[i])), len(lines))
    return "\n".join(lines[start:end])


def bullets(block):
    return [line.strip() for line in block.splitlines() if re.match(r"\s*(?:[-*]|\d+\.)\s", line)]


def option(block, name):
    found = [line for line in bullets(block) if name.lower() in line.lower()]
    assert found, f"no option names {name}"
    return found[0]


class SetupChoice(unittest.TestCase):
    def setUp(self):
        self.block = section(SETUP, "4b.")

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

    def test_every_review_surface_is_offered_as_a_value_of_the_editor_command(self):
        """Adversarial where: the CLI registers a surface setup does not offer,
        or the answer is not passed to `--editor`."""
        self.assertIn("compass review --editor <answer>", self.block)
        for surface in review_surfaces.SURFACES:
            with self.subTest(surface.NAME):
                self.assertIn(f"`{surface.NAME}`", self.block)

    def test_setup_asks_one_question(self):
        """Adversarial where: setup asks a second question for the editor that
        Open uses."""
        self.assertEqual(len(re.findall(r'"[^"\n]*\?"', self.block)), 1)


class UpdateReport(unittest.TestCase):
    def test_the_report_names_the_line_the_move_to_the_browser_prints(self):
        """Adversarial where: the update moves a project to the browser and
        `/compass:update` waits for another line than the CLI prints, so the
        human finds the change by surprise."""
        with tempfile.TemporaryDirectory() as raw:
            settings = Path(raw) / "meta" / "plugin.yaml"
            settings.parent.mkdir()
            settings.write_text("review_editor: obsidian\n", encoding="utf-8")
            printed = reviewlib.to_web(raw)
        self.assertIn(printed.split(";")[0], section(UPDATE, "7."))


if __name__ == "__main__":
    unittest.main()
