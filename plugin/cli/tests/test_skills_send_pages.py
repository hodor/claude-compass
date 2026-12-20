"""Tests that every skill sending a Markdown record to `compass review` names
the record's page in the same command.

`compass review` refuses a `.md` record shown in the browser unless its `.html`
page is sent beside it, so a skill whose example command lists only records
sends the human a title and a "You decide" box with nothing to read.

Adversarial themes: a record placeholder left without a page placeholder (the
page-less original sentence), a page named for only some of several records,
a skill whose example command was removed so the check passes on nothing, and
an optional record in square brackets that loses its page.
"""

import re
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2] / "skills"

SENDERS = [
    "spec", "specs", "plan", "autopilot", "research", "research-codebase",
    "research-papers", "build", "consolidate", "conventions", "vault-health",
]

# A review example in code: `compass review <...> ...` up to the closing backtick.
EXAMPLE = re.compile(r"`compass review (<[^`]*?)(?:\s--title|\s--why|`)")
PLACEHOLDER = re.compile(r"<([^<>]*)>")


def examples(name):
    text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    return [m.group(1) for m in EXAMPLE.finditer(text)]


def split(arguments):
    """`(records, pages)`: the placeholders of a review command's file list."""
    names = PLACEHOLDER.findall(arguments)
    pages = [n for n in names if n.endswith("page")]
    return [n for n in names if not n.endswith("page")], pages


class SkillsSendPages(unittest.TestCase):
    def test_every_sending_skill_has_a_review_example(self):
        """Adversarial where: the example is reworded out of the recognised
        shape, so the page check below passes with nothing to check."""
        for name in SENDERS:
            with self.subTest(skill=name):
                self.assertTrue(examples(name), f"{name} has no `compass review <...>` example")

    def test_every_record_in_an_example_is_followed_by_its_page(self):
        """Adversarial where: an example names a record with no page, or one
        page for several records, so the browser refuses the send."""
        for name in SENDERS:
            for arguments in examples(name):
                with self.subTest(skill=name, command=arguments[:60]):
                    records, pages = split(arguments)
                    self.assertTrue(records, "example names no record")
                    self.assertEqual(
                        len(pages), len(records),
                        f"{name}: {len(records)} record(s) {records} but {len(pages)} page(s) {pages}",
                    )

    def test_each_page_follows_its_own_record(self):
        """Adversarial where: the pages are gathered at the end or swapped, so
        a page sits beside a record that is not its own."""
        for name in SENDERS:
            for arguments in examples(name):
                with self.subTest(skill=name, command=arguments[:60]):
                    names = PLACEHOLDER.findall(arguments)
                    for at, token in enumerate(names):
                        if token.endswith("page"):
                            self.assertGreater(at, 0, "a page leads the list")
                            self.assertFalse(names[at - 1].endswith("page"), f"{token} follows another page")

    def test_the_page_is_made_through_the_web_review_skill(self):
        """Adversarial where: the command names a page but the skill never says
        where the page comes from, so the agent sends a missing file."""
        for name in SENDERS:
            with self.subTest(skill=name):
                text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn("web-review", text, f"{name} does not name the web-review skill")


class Parser(unittest.TestCase):
    def test_a_page_less_example_is_caught(self):
        """Adversarial where: the check itself accepts the original page-less
        sentence."""
        records, pages = split("<spec file>")
        self.assertEqual((len(records), len(pages)), (1, 0))

    def test_an_optional_record_keeps_its_page(self):
        records, pages = split("<plan draft file> <plan draft page> [<detail file> <detail page>]")
        self.assertEqual((len(records), len(pages)), (2, 2))


if __name__ == "__main__":
    unittest.main()
