"""Tests for the widget types the served review bar loads, and for the
`web-review` skill's widget section.

What they pin (builds on `test_review_web.py`).

    GET /r/<id>/<token>     the served bar carries one element with the
                            attribute `data-widget-types`, a space separated
                            list of the registered widget type names: note,
                            mark, answer, choice, waiting, verdict, done.
    web-review SKILL.md     a section on widgets names the factory, the type
                            and the registration, and holds one example.
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web import WebProject  # noqa: E402

BUILT_IN_TYPES = {"note", "mark", "answer", "choice", "waiting", "verdict", "done"}
SKILL = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     "skills", "web-review", "SKILL.md")


def listed_types(markup):
    found = re.findall(r'<[^>]*\sdata-widget-types="([^"]*)"[^>]*>', markup)
    return found


class ServedBarWidgetTypes(WebProject):
    def test_the_served_bar_lists_each_widget_type_it_loads_once(self):
        """Adversarial where: the bar loads widgets it does not announce (so a
        probe cannot tell which types a page understands), announces a type it
        did not load, lists one twice, or lists the types on a bar of a lone
        record but not on the bar of a record with its page."""
        for label, args in (("record with its page", (self.doc, self.page)), ("lone record", (self.doc,)), ("lone page", (self.page,))):
            with self.subTest(label):
                self.start(*args)
                status, _, text = self.bar()
                self.assertEqual(status, 200)
                lists = listed_types(text)
                self.assertEqual(len(lists), 1, "exactly one element carries data-widget-types")
                names = lists[0].split()
                self.assertEqual(len(names), len(set(names)), "no type is listed twice")
                self.assertEqual(set(names), BUILT_IN_TYPES)

    def test_the_bar_ships_the_widget_registry_its_list_describes(self):
        """Adversarial where: the list names widget types but the bar serves no
        registry script to hold them, so the page shows a plain marker where a
        control should be."""
        self.start(self.doc, self.page)
        text = self.bar()[2]
        script = "\n".join(re.findall(r"<script\b[^>]*>(.*?)</script>", text, flags=re.DOTALL))
        self.assertIn("createWidgetRegistry", script)


class SkillWidgetSection(unittest.TestCase):
    def test_the_skill_teaches_registering_a_factory_with_a_type_and_shows_an_example(self):
        """Adversarial where: the skill still teaches adding a control by editing
        the layer, names no type, or gives no example a person can copy."""
        with open(SKILL, encoding="utf-8") as handle:
            text = handle.read()
        sections = re.split(r"(?m)^#{2,3} ", text)
        widget = [s for s in sections if re.match(r"[^\n]*widget", s, flags=re.IGNORECASE)]
        self.assertEqual(len(widget), 1, "one section is headed by the word widget")
        body = widget[0].lower()
        for word in ("factory", "type", "register"):
            self.assertIn(word, body)
        self.assertIn("```", widget[0], "the section holds a code example")
