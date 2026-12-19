"""Tests that a save of a record that has more than one hard link name keeps
every name showing the file (builds on `test_review_web_edit.py`).

Adversarial themes: a save that moves a new file over one name and leaves the
other names holding the old text, a shorter text that leaves the tail of the
old bytes, and a refused save that changes the shared bytes.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web_edit import NEW_TEXT, OTHER_TEXT, EditProject  # noqa: E402


class HardLinkedRecord(EditProject):
    def link_twin(self):
        twin = self.doc.with_name("SPEC-001-twin.md")
        try:
            os.link(self.doc, twin)
        except OSError:
            self.skipTest("hard links are not available here")
        return twin

    def test_both_names_show_the_new_text_after_a_save_longer_or_shorter_than_the_old(self):
        """Adversarial where: the record's own name gets the new text and the
        twin keeps the old, or a shorter text leaves old bytes after its end."""
        twin = self.link_twin()
        self.start(self.doc)
        self.assertGreater(len(self.doc.read_bytes()), len(OTHER_TEXT))
        for text in (OTHER_TEXT, NEW_TEXT + "a much longer tail\n" * 20):
            with self.subTest(len(text)):
                status, _ = self.save(0, text, self.loaded_hash(0))
                self.assertEqual(status, 200)
                self.assertEqual(self.record_bytes(), text.encode("utf-8"))
                self.assertEqual(twin.read_bytes(), text.encode("utf-8"))
                self.assertEqual(self.doc.stat().st_nlink, 2)

    def test_a_stale_base_on_a_hard_linked_record_writes_nothing_to_either_name(self):
        """Adversarial where: the in-place write skips the hash check that the
        moved file passes."""
        twin = self.link_twin()
        self.start(self.doc)
        base = self.loaded_hash(0)
        twin.write_bytes(b"edited elsewhere\n")
        self.assertEqual(self.save(0, NEW_TEXT, base)[0], 409)
        self.assertEqual(self.record_bytes(), b"edited elsewhere\n")
        self.assertEqual(twin.read_bytes(), b"edited elsewhere\n")
