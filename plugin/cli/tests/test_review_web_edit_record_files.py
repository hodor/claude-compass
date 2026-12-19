"""Tests for what only the implementation of the review page's record save
reveals: the file replace behind a save (a sibling staged and moved over the
record), the record the page position resolves to, the body limit, and a
base that is not text the service can compare.

Adversarial themes: an edit made by another program during a save that the
save then replaces, a record that is a symlink read through or replaced, a
refused save that leaves a staged sibling behind, a body exactly at the limit,
and a base string that crashes the comparison instead of being refused.
"""

import json
import os
import pathlib
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_serve import http_request  # noqa: E402
from tests.test_review_web_edit import NEW_TEXT, OTHER_TEXT, EditProject, sha  # noqa: E402

MAX_BODY = 4 * 1024 * 1024


class ReplaceWindow(EditProject):
    def test_an_edit_made_by_another_program_while_the_save_is_staged_is_not_replaced(
        self,
    ):
        """Adversarial where: the hash is read once, then the new bytes are
        written to a sibling and moved over the record, so an edit another
        program makes in between (Obsidian saving the same note) is silently
        replaced by the page's text; the hash must be read again just before
        the move."""
        self.start(self.doc)
        base = self.loaded_hash(0)
        record = self.doc
        external = b"edited-by-obsidian-9137\n"
        original = pathlib.Path.write_bytes
        fired = []

        def write_then_interfere(path, data):
            result = original(path, data)
            if path.parent == record.parent and path != record and not fired:
                fired.append(path)
                with open(record, "wb") as handle:
                    handle.write(external)
            return result

        with mock.patch.object(pathlib.Path, "write_bytes", write_then_interfere):
            status, _ = self.save(0, NEW_TEXT, base)
        self.assertTrue(
            fired, "the save staged no sibling file, so the window was never opened"
        )
        self.assertEqual(self.record_bytes(), external)
        self.assertEqual(status, 409)


class RecordFiles(EditProject):
    def test_a_refused_or_blocked_replace_leaves_the_old_bytes_and_no_staged_sibling(
        self,
    ):
        """Adversarial where: a save the disk refuses (a read-only record, a
        stale base) leaves a half-written sibling beside the record or changes
        the record's bytes, or answers 500 instead of a refusal."""
        self.start(self.doc)
        base = self.loaded_hash(0)
        before_names = sorted(p.name for p in self.doc.parent.iterdir())
        before = self.record_bytes()
        rows = {}
        os.chmod(self.doc, 0o444)
        self.addCleanup(os.chmod, self.doc, 0o644)
        rows["a read-only record"] = self.save(0, NEW_TEXT, base)[0]
        os.chmod(self.doc, 0o644)
        rows["a stale base"] = self.save(0, NEW_TEXT, sha(b"stale"))[0]
        for name, status in rows.items():
            with self.subTest(name):
                self.assertIn(status, (200, 409, 503))
        if rows["a read-only record"] != 200:
            self.assertEqual(self.record_bytes(), before)
        self.assertEqual(
            sorted(p.name for p in self.doc.parent.iterdir()), before_names
        )

    def test_a_save_over_a_hard_linked_record_leaves_the_record_new_and_no_stray_file(
        self,
    ):
        """Adversarial where: a record that has a second hard link name makes
        the save fail, keep the old text at the record's own name, or leave the
        staged sibling beside it."""
        twin = self.doc.with_name("SPEC-001-twin.md")
        try:
            os.link(self.doc, twin)
        except OSError:
            self.skipTest("hard links are not available here")
        self.start(self.doc)
        before_names = sorted(p.name for p in self.doc.parent.iterdir())
        status, _ = self.save(0, NEW_TEXT, self.loaded_hash(0))
        self.assertEqual(status, 200)
        self.assertEqual(self.record_bytes(), NEW_TEXT.encode("utf-8"))
        self.assertEqual(
            sorted(p.name for p in self.doc.parent.iterdir()), before_names
        )

    def test_a_record_that_is_a_symlink_out_of_the_project_is_neither_read_nor_replaced(
        self,
    ):
        """Adversarial where: the `.md` beside a page is a symlink to a file
        outside the project; the load answers that file's text, or the save
        writes through or over it. The record beside the page is derived
        without resolving it."""
        with tempfile.TemporaryDirectory() as outside_dir:
            outside = pathlib.Path(outside_dir) / "secret-notes.md"
            outside.write_bytes(b"outside-secret-4471\n")
            self.doc.unlink()
            try:
                os.symlink(outside, self.doc)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are not available here")
            self.start(self.page)
            status, answer = self.load(0)
            self.assertNotIn(b"outside-secret-4471", json.dumps(answer).encode("utf-8"))
            self.assertIn(status, (404, 422))
            self.assertEqual(self.save(0, NEW_TEXT, sha(outside.read_bytes()))[0], 404)
            self.assertEqual(outside.read_bytes(), b"outside-secret-4471\n")

    def test_a_page_with_no_record_and_a_record_that_is_a_folder_are_refused_and_nothing_is_created(
        self,
    ):
        """Adversarial where: the save creates the `.md` beside a page that has
        none, or a folder named like the record is read or replaced."""
        self.start(self.page)
        base = self.loaded_hash(0)
        self.doc.unlink()
        for name, make in (
            ("no record", lambda: None),
            ("a folder as the record", self.doc.mkdir),
        ):
            with self.subTest(name):
                make()
                names = sorted(p.name for p in self.doc.parent.iterdir())
                self.assertEqual(self.load(0)[0], 404)
                self.assertEqual(self.save(0, NEW_TEXT, base)[0], 404)
                self.assertEqual(
                    sorted(p.name for p in self.doc.parent.iterdir()), names
                )
                if self.doc.is_dir():
                    self.doc.rmdir()


class BodyLimit(EditProject):
    def body_of_length(self, wanted, base):
        """A save body of exactly `wanted` bytes."""
        head = json.dumps({"document": 0, "text": "", "base": base}).encode("utf-8")
        filler = wanted - len(head)
        text = "a" * filler
        body = json.dumps({"document": 0, "text": text, "base": base}).encode("utf-8")
        self.assertEqual(len(body), wanted)
        return body, text

    def test_a_body_of_exactly_the_limit_saves_and_one_byte_over_is_refused_and_writes_nothing(
        self,
    ):
        """Adversarial where: the limit is off by one at the edge (a body of
        exactly 4 MiB refused, or one byte more let through), or the refusal
        writes a partial record."""
        self.start(self.doc)
        base = self.loaded_hash(0)
        path = f"/r/{self.rid}/{self.token()}/record"
        over, _ = self.body_of_length(MAX_BODY + 1, base)
        before_files, before = self.snapshot(), self.record_bytes()
        status, _, _ = http_request(self.service.port, "POST", path, body=over)
        self.assertEqual(status, 413)
        self.untouched(before_files, before)
        exact, text = self.body_of_length(MAX_BODY, base)
        status, _, raw = http_request(self.service.port, "POST", path, body=exact)
        self.assertEqual(status, 200)
        self.assertEqual(self.record_bytes(), text.encode("utf-8"))
        self.assertEqual(json.loads(raw)["hash"], sha(self.record_bytes()))


class UncomparableBase(EditProject):
    def test_a_base_that_is_not_encodable_text_is_refused_and_the_service_keeps_answering(
        self,
    ):
        """Adversarial where: a base holding a lone surrogate (valid JSON
        escape) raises inside the hash comparison and ends the request with no
        refusal, or leaves the review's answer lock held so the next save
        waits."""
        self.start(self.doc)
        path = f"/r/{self.rid}/{self.token()}/record"
        body = b'{"document": 0, "text": "kept out", "base": "\\ud800"}'
        before_files, before = self.snapshot(), self.record_bytes()
        try:
            status, _, _ = http_request(self.service.port, "POST", path, body=body)
        except OSError:
            status = None
        self.assertIn(status, (400, 409))
        self.untouched(before_files, before)
        self.assertEqual(self.save(0, OTHER_TEXT, self.loaded_hash(0))[0], 200)


class HardLinkedRecord(EditProject):
    def test_a_save_of_a_hard_linked_record_shows_in_every_name_and_leaves_no_backup(
        self,
    ):
        """Adversarial where: the save replaces one name with a new file so
        the other name of the same record keeps showing the old text, or the
        in-place write leaves its backup sibling behind after a good save, or a
        longer old text keeps its tail after a shorter new one."""
        twin = self.doc.with_name("SPEC-001-twin.md")
        try:
            os.link(self.doc, twin)
        except OSError:
            self.skipTest("hard links are not available here")
        self.start(self.doc)
        before_names = sorted(p.name for p in self.doc.parent.iterdir())
        shorter = "short\n"
        self.assertLess(len(shorter), len(self.record_bytes()))
        status, answer = self.save(0, shorter, self.loaded_hash(0))
        self.assertEqual(status, 200)
        self.assertEqual(twin.read_bytes(), shorter.encode("utf-8"))
        self.assertEqual(self.record_bytes(), shorter.encode("utf-8"))
        self.assertEqual(answer["hash"], sha(shorter.encode("utf-8")))
        self.assertEqual(
            sorted(p.name for p in self.doc.parent.iterdir()), before_names
        )
