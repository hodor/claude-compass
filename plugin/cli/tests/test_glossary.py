"""Tests for the shared glossary the teacher reads: every thing the human
meets on a page has one line with its name, what it looks like, and a plain
name, and the builder's protocol keeps the list current."""

import ast
import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
GLOSSARY = REPO / "plugin" / "skills" / "web-review" / "glossary.md"
WIDGETS_JS = REPO / "plugin" / "obsidian" / "compass-review" / "widgets" / "index.js"
ANIM_PY = REPO / "plugin" / "cli" / "compassapi" / "anim.py"
BUILDER = REPO / "plugin" / "templates" / "agents" / "builder.md"
ORIGINALS = REPO / "plugin" / "cli" / "tests" / "fixtures" / "plain_words" / "originals.json"

LINE = re.compile(r"^- \*\*(?P<name>[^*]+)\*\* - looks: (?P<look>.+?); say: (?P<say>.+)$")
COMPLAINT_NAMES = (
    "review_editor",
    "--editor",
    "/compass:update",
    "working band",
    "Waiting on you",
)


def entries():
    """The parsed lines of the glossary as (name, look, say) tuples, and the
    lines that did not parse."""
    parsed, broken = [], []
    for raw in GLOSSARY.read_text(encoding="utf-8").splitlines():
        if not raw.startswith("- "):
            continue
        m = LINE.match(raw)
        if m:
            parsed.append((m["name"].strip(), m["look"].strip(), m["say"].strip()))
        else:
            broken.append(raw)
    return parsed, broken


def names():
    return {name.lower() for name, _, _ in entries()[0]}


def widget_types():
    text = WIDGETS_JS.read_text(encoding="utf-8")
    return re.findall(r'^\s*const [A-Z]+ = \{ name: "(\w+)"', text, re.MULTILINE)


def anim_functions():
    tree = ast.parse(ANIM_PY.read_text(encoding="utf-8"))
    return [n.name for n in tree.body
            if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")]


class GlossaryLines(unittest.TestCase):
    def test_glossary_file_exists_with_entries(self):
        self.assertTrue(GLOSSARY.is_file())
        self.assertGreater(len(entries()[0]), 10)

    def test_every_list_line_parses_into_name_look_and_plain_name(self):
        parsed, broken = entries()
        self.assertEqual(broken, [])
        for name, look, say in parsed:
            self.assertTrue(name, name)
            self.assertTrue(look, name)
            self.assertTrue(say, name)

    def test_no_plain_name_holds_a_code_form(self):
        for name, _, say in entries()[0]:
            self.assertNotIn("_", say, name)
            self.assertNotIn("--", say, name)
            self.assertNotIn("/compass:", say, name)

    def test_no_look_is_empty_of_words_a_human_sees(self):
        for name, look, _ in entries()[0]:
            self.assertGreaterEqual(len(look.split()), 3, name)

    def test_names_are_unique(self):
        listed = [n.lower() for n, _, _ in entries()[0]]
        self.assertEqual(len(listed), len(set(listed)))


class GlossaryCoverage(unittest.TestCase):
    def test_widget_source_yields_the_seven_types(self):
        self.assertEqual(
            sorted(widget_types()),
            ["answer", "choice", "done", "mark", "note", "verdict", "waiting"])

    def test_every_widget_has_an_entry(self):
        listed = names()
        for widget in widget_types():
            self.assertTrue(
                any(widget in n.split() or n == widget for n in listed),
                "no glossary entry for widget %r" % widget)

    def test_every_public_anim_function_has_an_entry(self):
        functions = anim_functions()
        self.assertIn("working_band", functions)
        listed = names()
        for fn in functions:
            self.assertTrue(
                any(fn in n for n in listed),
                "no glossary entry for compassapi.anim.%s" % fn)

    def test_review_bar_controls_have_entries(self):
        listed = names()
        for control in ("send to compass", "approve this document",
                        "needs changes", "finish review"):
            self.assertIn(control, listed)

    def test_each_complaint_code_name_has_an_entry(self):
        listed = names()
        original_text = ORIGINALS.read_text(encoding="utf-8")
        for code_name in COMPLAINT_NAMES:
            self.assertTrue(
                any(code_name.lower() in n for n in listed),
                "no glossary entry for %r" % code_name)
        # the fixture really holds the cards the names come from
        cards = json.loads(original_text)
        joined = " ".join(" ".join(c.get("text", [])) + c.get("headline", "")
                          for c in cards)
        for code_name in ("review_editor", "--editor", "/compass:update",
                          "working band", "Waiting on you"):
            self.assertIn(code_name, joined)


class BuilderProtocol(unittest.TestCase):
    def setUp(self):
        self.text = BUILDER.read_text(encoding="utf-8")

    def test_builder_updates_the_glossary(self):
        self.assertIn("glossary.md", self.text)

    def test_builder_leaves_cards_to_the_teacher(self):
        self.assertIn("teacher", self.text)
        self.assertRegex(self.text, r"never writes cards or questions")

    def test_project_glossary_path_is_named(self):
        self.assertIn(".compass/glossary.md", self.text)


if __name__ == "__main__":
    unittest.main()
