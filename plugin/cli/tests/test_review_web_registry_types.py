"""The widget types the served bar announces come from the layer's registry.

`widget_layer()` asks the registry, run under Node, which types it holds once
the built-in widgets are registered; the widgets file's text is read only when
Node cannot answer.
"""
import os
import re
import shutil
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from review_surfaces import web  # noqa: E402


@unittest.skipUnless(shutil.which("node"), "node is needed to run the layer")
class RegistryTypes(unittest.TestCase):
    def test_the_types_are_the_registry_s_even_when_a_source_scan_finds_none(self):
        """Adversarial where: the list is a scan of the widgets file's text, so a
        type declared in a shape the scan misses, or built by code, is not
        announced although the registry holds it."""
        with mock.patch.object(web, "registry_types", return_value=None):
            scanned = web.widget_layer()[1]
        self.assertTrue(scanned)
        with mock.patch.object(web, "_WIDGET_TYPE_NAME", re.compile(r"(?!x)x")):
            self.assertEqual(web.widget_layer()[1], scanned)

    def test_a_node_that_cannot_answer_leaves_the_scan_of_the_file(self):
        """Adversarial where: with no Node (or a failed run) the bar announces
        no types at all, so a probe cannot tell what the page understands."""
        registered = web.registry_types()
        self.assertTrue(registered)
        with mock.patch.object(web, "registry_types", return_value=None):
            self.assertEqual(web.widget_layer()[1], registered)

    def test_a_run_that_prints_no_list_is_no_answer(self):
        """Adversarial where: a probe that exits cleanly with a non-list (or a
        list holding a non-string) is taken as the type list."""
        for printed in ("{}", "[1]", "not json", ""):
            with self.subTest(printed=printed), mock.patch.object(web, "_TYPES_SEEN", {}), \
                    mock.patch.object(web.subprocess, "run") as run:
                run.return_value = mock.Mock(returncode=0, stdout=printed)
                self.assertIsNone(web.registry_types())


if __name__ == "__main__":
    unittest.main()
