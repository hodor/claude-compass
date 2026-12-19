"""Tests that a save of the record from the review page never empties it: a
text of only white space is refused 400 like an empty one, and the record's
bytes stay as they were (builds on `test_review_web_edit.py`)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web_edit import EditProject  # noqa: E402


class EmptyingSaves(EditProject):
    def test_a_text_of_only_white_space_is_refused_and_the_record_is_untouched(self):
        """Adversarial where: spaces or line ends alone pass as text and leave
        the record blank in effect, or the refusal still writes."""
        self.start(self.doc)
        base = self.loaded_hash(0)
        before_files, before = self.snapshot(), self.record_bytes()
        for name, text in {"spaces": "   ", "line ends": "\r\n\n", "a tab": "\t"}.items():
            with self.subTest(name):
                self.assertEqual(self.save(0, text, base)[0], 400)
                self.untouched(before_files, before)
