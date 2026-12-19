"""Tests for the pieces that keep two saves of one record from colliding: the
lock keyed by the record's resolved path and the uniquely named staged sibling
(builds on `test_review_web_edit.py`).

Adversarial themes: two names for one file getting two locks, two saves
staging the same sibling name, and a base that is no longer the record's hash
at the moment of the move leaving a staged file behind.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewserve  # noqa: E402


class RecordLocks(unittest.TestCase):
    def test_every_name_of_one_file_takes_the_same_lock_and_other_files_another(self):
        """Adversarial where: a relative spelling or a symlink to the record
        gets its own lock, so two reviews saving it do not wait for each other."""
        with tempfile.TemporaryDirectory() as base:
            base = Path(base).resolve()
            record = base / "a.md"
            other = base / "b.md"
            record.write_bytes(b"x")
            other.write_bytes(b"y")
            names = [record, base / "." / "a.md", base / "sub" / ".." / "a.md"]
            (base / "sub").mkdir()
            link = base / "link.md"
            try:
                os.symlink(record, link)
                names.append(link)
            except (OSError, NotImplementedError):
                pass
            locks = {id(reviewserve.get_record_lock(name)) for name in names}
            self.assertEqual(len(locks), 1)
            self.assertNotEqual(id(reviewserve.get_record_lock(other)), locks.pop())


    def test_two_hard_link_names_of_one_file_take_the_same_lock(self):
        """Adversarial where: two names of one inode resolve to different paths
        and get two locks, so saves through them are not serialized."""
        with tempfile.TemporaryDirectory() as base:
            record = Path(base) / "a.md"
            twin = Path(base) / "twin.md"
            record.write_bytes(b"x")
            try:
                os.link(record, twin)
            except OSError:
                self.skipTest("hard links are not available here")
            self.assertIs(reviewserve.get_record_lock(record), reviewserve.get_record_lock(twin))


class StagedSiblings(unittest.TestCase):
    def test_each_write_stages_a_sibling_of_its_own_name_and_a_refused_one_leaves_none(self):
        """Adversarial where: two saves stage one fixed name and overwrite each
        other's bytes before the move, or a base that no longer matches leaves
        the staged file beside the record."""
        with tempfile.TemporaryDirectory() as base:
            record = Path(base) / "a.md"
            record.write_bytes(b"old")
            held = reviewserve.hashlib.sha256(b"old").hexdigest()
            names = []
            real = os.replace

            def watch(source, target):
                names.append(Path(source).name)
                return real(source, target)

            with mock.patch.object(os, "replace", watch):
                reviewserve.write_whole(record, b"one", held)
                reviewserve.write_whole(record, b"two", reviewserve.hashlib.sha256(b"one").hexdigest())
            self.assertEqual(len(set(names)), 2)
            self.assertEqual(record.read_bytes(), b"two")
            with self.assertRaises(reviewserve.Refusal) as refused:
                reviewserve.write_whole(record, b"three", held)
            self.assertEqual(refused.exception.status, 409)
            self.assertEqual(record.read_bytes(), b"two")
            self.assertEqual(sorted(p.name for p in Path(base).iterdir()), ["a.md"])
