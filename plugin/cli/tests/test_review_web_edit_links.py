"""Tests that a save of a record that has more than one hard link name keeps
every name showing the file (builds on `test_review_web_edit.py`).

Adversarial themes: a failure part way through writing in place with no copy of
the old text, a save that moves a new file over one name and leaves the
other names holding the old text, a shorter text that leaves the tail of the
old bytes, and a refused save that changes the shared bytes.
"""

import contextlib
import ctypes
import os
import sys
import threading
import unittest
from pathlib import Path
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


class RecordRefusedOnce(HardLinkedRecord):
    def test_a_save_reads_the_record_again_wherever_one_read_of_it_is_refused(self):
        """Adversarial where: one of the reads is made once, and a save that is
        already on the disk is answered as one that was not written."""
        self.start(self.doc)
        real = Path.read_bytes
        for linked in (False, True):
            if linked:
                self.link_twin()
            for at in range(1, 20):
                reads = []

                def read_bytes(path):
                    if path.name == self.doc.name:
                        reads.append(path)
                        if len(reads) == at:
                            raise PermissionError(13, "held open", str(path))
                    return real(path)

                text = f"{NEW_TEXT}{linked} {at}\n"
                base = self.loaded_hash(0)
                with self.subTest(linked=linked, at=at), mock.patch.object(Path, "read_bytes", read_bytes):
                    status, answer = self.save(0, text, base)
                    self.assertEqual(status, 200, answer)
                self.assertEqual(self.record_bytes(), text.encode("utf-8"))
                if len(reads) < at:
                    break
            self.assertGreater(at, 3)


@contextlib.contextmanager
def held_by_another(path, share, seconds):
    """Another program holds `path` open for `seconds` and lets others open it as
    `share` says: 0 not at all, 1 for reading."""
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(path), 0x80000000, share, None, 3, 0x80, None)
    assert handle != ctypes.c_void_p(-1).value, "the file could not be held"
    timer = threading.Timer(seconds, kernel.CloseHandle, [handle])
    timer.start()
    try:
        yield
    finally:
        timer.join()


@unittest.skipUnless(sys.platform == "win32", "a file another program holds open refuses a write on Windows only")
class RecordHeldByAnotherProgram(HardLinkedRecord):
    def beside(self):
        return sorted(p.name for p in self.doc.parent.iterdir() if ".compass-" in p.name)

    def test_a_save_waits_for_a_record_that_is_held_for_a_moment(self):
        """Adversarial where: the first refused read or move answers 503 and the
        words typed on the page are not saved."""
        self.start(self.doc)
        for linked in (False, True):
            if linked:
                twin = self.link_twin()
            for share in (0, 1):
                with self.subTest(linked=linked, share=share):
                    text = f"{NEW_TEXT}{linked} {share}\n"
                    base = self.loaded_hash(0)
                    with held_by_another(self.doc, share, 0.3):
                        status, answer = self.save(0, text, base)
                    self.assertEqual(status, 200, answer)
                    self.assertEqual(self.record_bytes(), text.encode("utf-8"))
                    self.assertEqual(self.beside(), [])
        self.assertEqual(twin.read_bytes(), self.record_bytes())

    def test_a_record_that_stays_held_is_refused_and_stays_as_it_was(self):
        self.start(self.doc)
        old, base = self.record_bytes(), self.loaded_hash(0)
        for share in (0, 1):
            with self.subTest(share=share):
                with held_by_another(self.doc, share, 4):
                    self.assertEqual(self.save(0, NEW_TEXT, base)[0], 503)
                self.assertEqual(self.record_bytes(), old)
                self.assertEqual(self.beside(), [])

    def test_a_saved_record_that_cannot_be_read_back_is_answered_as_saved(self):
        """Adversarial where: the text is on the disk, the page is told that it is
        not, and its next save is refused as one over a changed record."""
        self.start(self.doc)
        base, real, holds = self.loaded_hash(0), os.replace, []

        def replace(source, target):
            real(source, target)
            holds.append(held_by_another(self.doc, 0, 4))
            holds[0].__enter__()

        with mock.patch.object(os, "replace", replace):
            status, answer = self.save(0, NEW_TEXT, base)
        holds[0].__exit__(None, None, None)
        self.assertEqual(status, 200, answer)
        self.assertEqual(self.save(0, OTHER_TEXT, answer["hash"])[0], 200)

    def test_words_another_program_wrote_while_the_save_waited_are_kept(self):
        """Adversarial where: the hash is checked once, before the wait, and the
        save goes over what the other program wrote meanwhile."""
        for linked in (False, True):
            with self.subTest(linked=linked):
                self.doc.write_bytes(b"as loaded\n")
                if linked:
                    self.link_twin()
                refused = []
                target, real = "open" if linked else "replace", open if linked else os.replace

                def meet_another(first, *args, **kwargs):
                    if not refused and (not linked or (first == self.doc and args == ("r+b",))):
                        refused.append(first)
                        self.doc.write_bytes(b"of the other program\n")
                        raise PermissionError(13, "held open")
                    return real(first, *args, **kwargs)

                where = reviewserve if linked else os
                with mock.patch.object(where, target, meet_another, create=True):
                    with self.assertRaises(reviewserve.Refusal) as raised:
                        reviewserve.write_whole(self.doc, NEW_TEXT.encode("utf-8"),
                                                reviewserve.hashlib.sha256(b"as loaded\n").hexdigest())
                self.assertEqual((raised.exception.status, len(refused)), (409, 1))
                self.assertEqual(self.record_bytes(), b"of the other program\n")
                self.assertEqual(self.beside(), [])
