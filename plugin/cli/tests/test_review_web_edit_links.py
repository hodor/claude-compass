"""Tests that a save of a record that has more than one hard link name keeps
every name showing the file (builds on `test_review_web_edit.py`).

Adversarial themes: a failure part way through writing in place with no copy of
the old text, a save that moves a new file over one name and leaves the
other names holding the old text, a shorter text that leaves the tail of the
old bytes, and a refused save that changes the shared bytes.
"""

import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewserve  # noqa: E402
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


class BackupBeforeWritingInPlace(HardLinkedRecord):
    def backups(self):
        return sorted(p for p in self.doc.parent.iterdir() if p.name.endswith(".compass-backup"))

    def test_a_failure_while_writing_in_place_leaves_a_backup_holding_the_old_bytes(self):
        """Adversarial where: the in-place write dies after cutting or half
        writing the file and no copy of the old text exists anywhere."""
        self.link_twin()
        old = self.doc.read_bytes()
        syncs = []
        real = os.fsync

        def fail_on_second(fileno):
            syncs.append(fileno)
            if len(syncs) == 2:
                raise OSError("disk went away")
            return real(fileno)

        with mock.patch.object(os, "fsync", fail_on_second):
            with self.assertRaises(OSError) as raised:
                reviewserve.write_whole(self.doc, NEW_TEXT.encode("utf-8"),
                                        reviewserve.hashlib.sha256(old).hexdigest())
        found = self.backups()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].read_bytes(), old)
        self.assertIn(found[0].name, str(raised.exception))

    def test_a_backup_that_cannot_be_written_refuses_the_save_and_writes_nothing(self):
        """Adversarial where: the save goes on without a copy of the old text,
        or a half written backup stays beside the record."""
        twin = self.link_twin()
        self.start(self.doc)
        base = self.loaded_hash(0)
        old = self.doc.read_bytes()

        def fail_first(fileno):
            raise OSError("no space for the backup")

        with mock.patch.object(os, "fsync", fail_first):
            with self.assertRaises(OSError):
                reviewserve.write_whole(self.doc, NEW_TEXT.encode("utf-8"), base)
        self.assertEqual(self.record_bytes(), old)
        self.assertEqual(twin.read_bytes(), old)
        self.assertEqual(self.backups(), [])

    def test_a_good_save_leaves_no_backup(self):
        """Adversarial where: every save litters the folder with a backup."""
        self.link_twin()
        self.start(self.doc)
        self.assertEqual(self.save(0, NEW_TEXT, self.loaded_hash(0))[0], 200)
        self.assertEqual(self.backups(), [])
