"""Tests for the widget types the served review bar loads.

What they pin (builds on `test_review_web.py`).

    GET /r/<id>/<token>     the served bar carries one element with the
                            attribute `data-widget-types`, a space separated
                            list of the registered widget type names.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web import WebProject, web_module  # noqa: E402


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
                self.assertEqual(sorted(names), sorted(web_module().widget_layer()[1]))
