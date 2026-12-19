"""Tests for editing the record on the review page: the "Edit here" control on
the bar, the route that loads a record's Markdown with its hash, and the route
that saves an edit back.

The interface these tests hold the builder to (builds on `test_review_web.py`;
`<i>` is the 0-based position of a listed document, a JSON integer).

    Bar        `GET /r/<id>/<token>` holds, beside the `open` control of each
               document, an element with `data-action="edit"` and
               `data-document="<i>"` whose text is "Edit here". The bar of a
               closed review offers no enabled edit control (no such element, or
               one carrying `disabled`).
    Load       `GET /r/<id>/<token>/record?document=<i>` answers 200
               `{"type": "record", "document": <i>, "text": <the record's text>,
               "hash": <lowercase hex SHA-256 of the record's bytes on disk>}`.
               The text keeps its line ends exactly (CRLF stays CRLF). The
               answer names no path.
    Save       `POST /r/<id>/<token>/record` with `{"document", "text", "base"}`:
               when the record's bytes on disk still have the hash `base`, the
               record is replaced whole by `text` encoded as UTF-8 with no
               translation of line ends, read back, and answered 200
               `{"type": "saved", "document": <i>, "hash": <hash of the bytes
               read back>}`. A `base` that no longer matches answers 409 and
               writes nothing. A closed review answers 410. A review whose
               Compass works on a send (`reviewlib.compass_works`) answers 409.
               A body that is not a JSON object of exactly the keys `document`,
               `text` and `base`, a `document` that is not an integer, a `text`
               or `base` that is not a string answer 400; a position past the
               last document answers 404. A refusal writes nothing. The record is
               named by position: a page position saves the `.md` beside it.
    Guards     The token, Host and Origin rules of the other routes hold on
               both routes: 403 and nothing written.

Adversarial themes: a save that lands over an edit made elsewhere, two saves
from one base that both win, a stale base that is let through, a path taken
where a position is promised, a record written through a refusal, line ends or
non-ASCII text changed on the way to disk, an answer of "saved" that is not
what the disk holds, and an edit control that survives the close of the review.
"""

import hashlib
import json
import os
import re
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_serve import http_request, token_for  # noqa: E402
from tests.test_review_web import WebProject  # noqa: E402

CRLF_RECORD = "---\r\ntitle: Quokka plan\r\n---\r\n\r\nline one\r\nline two\r\n".encode("utf-8")
NEW_TEXT = "---\ntitle: Quokka plan\n---\n\nrewritten on the page\n"
OTHER_TEXT = "elsewhere-edit-77\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


class EditProject(WebProject):
    def record_bytes(self, path=None):
        return (path or self.doc).read_bytes()

    def load(self, document, token=None, rid=None, **kw):
        rid = rid or self.rid
        token = self.token(rid) if token is None else token
        status, _, raw = http_request(self.service.port, "GET",
                                      f"/r/{rid}/{token}/record?document={document}", **kw)
        try:
            return status, json.loads(raw)
        except ValueError:
            return status, None

    def save(self, document, text, base, **kw):
        return self.route("record", {"document": document, "text": text, "base": base}, **kw)

    def loaded_hash(self, document=0):
        status, answer = self.load(document)
        self.assertEqual(status, 200)
        return answer["hash"]

    def untouched(self, before_files, before_record, path=None):
        self.assertEqual(self.snapshot(), before_files)
        self.assertEqual(self.record_bytes(path), before_record)


class EditControl(EditProject):
    def test_the_bar_offers_edit_here_beside_open_for_each_record_and_not_once_closed(self):
        """Adversarial where: the control is missing for one tab, names another
        document than its tab, carries other words than "Edit here", or stays
        enabled on the bar of a closed review where every save is refused."""
        self.start(self.doc, self.plan)
        text = self.bar()[2]
        edits = re.findall(r'<[^>]*data-action="edit"[^>]*>', text)
        self.assertEqual(sorted(re.search(r'data-document="(\d+)"', e).group(1) for e in edits), ["0", "1"])
        self.assertIn("Edit here", text)
        self.assertEqual(self.route("done", {})[0], 200)
        closed = self.bar()[2]
        for control in re.findall(r'<[^>]*data-action="edit"[^>]*>', closed):
            self.assertIn("disabled", control)


class LoadingTheRecord(EditProject):
    def test_load_answers_the_text_exactly_with_the_hash_of_the_bytes_and_no_path(self):
        """Adversarial where: the load changes CRLF to LF (so the hash the page
        holds no longer describes what it shows), hashes the decoded text and
        not the bytes, names the record by path, or answers the page position
        with something other than the record beside it."""
        rows = {
            "an LF record": ("---\ntitle: Quokka plan\n---\n\nplain body \u00e9\u4e2d\n".encode("utf-8"), 0),
            "a CRLF record": (CRLF_RECORD, 0),
            "the page position of a record with its page": (CRLF_RECORD, 1),
        }
        self.start(self.doc, self.page)
        for name, (data, position) in rows.items():
            with self.subTest(name):
                self.doc.write_bytes(data)
                status, answer = self.load(position)
                self.assertEqual(status, 200)
                self.assertEqual(answer["type"], "record")
                self.assertEqual(answer["document"], position)
                self.assertEqual(answer["text"].encode("utf-8"), data)
                self.assertEqual(answer["hash"], sha(data))
                self.assertNotIn(str(self.doc), json.dumps(answer))
                self.assertNotIn(self.doc.as_posix(), json.dumps(answer))

    def test_load_refuses_a_position_that_is_not_one_and_a_path(self):
        """Adversarial where: the load takes a path where a position is
        promised, a missing, non numeric or negative position reads some file,
        or a position past the end is answered 200 with an empty record."""
        self.start(self.doc, self.plan)
        self.assertEqual(self.load(0)[0], 200, "the route answers a valid position")
        for name, query, wanted in (
            ("no document", "", {400, 404}),
            ("a path", f"?document={self.doc}", {400, 404}),
            ("a relative path", f"?document={self.rel(self.doc)}", {400, 404}),
            ("a word", "?document=zero", {400, 404}),
            ("negative", "?document=-1", {400, 404}),
            ("past the end", "?document=2", {404}),
            ("a path key", f"?path={self.doc}", {400, 404}),
        ):
            with self.subTest(name):
                path = f"/r/{self.rid}/{self.token()}/record{query}"
                status, _, raw = http_request(self.service.port, "GET", path)
                self.assertIn(status, wanted)
                self.assertNotIn(b"spec-one-body", raw)


class SavingTheRecord(EditProject):
    def test_a_save_writes_the_record_whole_reads_it_back_and_answers_the_hash_of_the_disk(self):
        """Adversarial where: the write translates line ends or adds a BOM, the
        answer's hash is of the text sent and not of the bytes on disk, a save
        of an unchanged text is refused, the next save from the returned hash
        is refused, or a save changes a file other than the record."""
        rows = {
            "an LF text": NEW_TEXT,
            "a CRLF text": "one\r\ntwo\r\n\r\nthree",
            "non ASCII text": "caf\u00e9 \u4e2d\u6587 \U0001F98E\n",
            "no final line end": "no newline at the end",
        }
        self.start(self.doc, self.plan)
        plan_before = self.plan.read_bytes()
        for name, text in rows.items():
            with self.subTest(name):
                base = self.loaded_hash(0)
                status, answer = self.save(0, text, base)
                self.assertEqual(status, 200)
                self.assertEqual(answer["type"], "saved")
                self.assertEqual(answer["document"], 0)
                self.assertEqual(self.record_bytes(), text.encode("utf-8"))
                self.assertEqual(answer["hash"], sha(self.record_bytes()))
        with self.subTest("an unchanged text from the current hash"):
            base = self.loaded_hash(0)
            status, answer = self.save(0, self.doc.read_text(encoding="utf-8", newline=""), base)
            self.assertEqual(status, 200)
        self.assertEqual(self.plan.read_bytes(), plan_before)
        self.assertEqual(self.review_files(), [])

    def test_the_edit_shows_in_git_diff_as_an_edit_made_elsewhere_does(self):
        """Adversarial where: the save writes outside the work tree or to a
        copy, so `git diff` against the review's commit does not list the
        record the human edited on the page."""
        self.start(self.doc)
        self.assertEqual(self.git("diff", "--name-only").stdout.split(), [])
        status, _ = self.save(0, NEW_TEXT, self.loaded_hash(0))
        self.assertEqual(status, 200)
        self.assertEqual(self.git("diff", "--name-only").stdout.split(), [".compass/specs/SPEC-001-x.md"])

    def test_a_position_saves_the_record_at_that_position(self):
        """Adversarial where: position 1 writes the record of position 0 (or
        the reverse), or a save in one document of two touches the other."""
        self.start(self.doc, self.plan)
        doc_before = self.record_bytes()
        status, answer = self.save(1, NEW_TEXT, self.loaded_hash(1))
        self.assertEqual((status, answer["document"]), (200, 1))
        self.assertEqual(self.plan.read_bytes(), NEW_TEXT.encode("utf-8"))
        self.assertEqual(self.record_bytes(), doc_before)

    def test_the_page_position_of_a_record_with_its_page_saves_the_record_beside_it(self):
        """Adversarial where: a page position writes a file named from the page
        (the committed page is overwritten with Markdown) or is refused though
        the tab shows the record's Edit here at that position."""
        self.start(self.doc, self.page)
        page_before = self.page.read_bytes()
        status, _ = self.save(1, OTHER_TEXT, self.loaded_hash(1))
        self.assertEqual(status, 200)
        self.assertEqual(self.record_bytes(), OTHER_TEXT.encode("utf-8"))
        self.assertEqual(self.page.read_bytes(), page_before)


class StaleBase(EditProject):
    def test_a_base_that_no_longer_matches_answers_409_and_writes_nothing(self):
        """Adversarial where: the save overwrites an edit made in Obsidian after
        the page loaded (the page's text wins silently), a hash of the old text
        is accepted after another save, or a base that is not a hash at all is
        let through."""
        self.start(self.doc)
        loaded = self.loaded_hash(0)
        with self.subTest("the record changed on disk after the load"):
            self.doc.write_text(OTHER_TEXT, encoding="utf-8", newline="")
            before_files, before = self.snapshot(), self.record_bytes()
            self.assertEqual(self.save(0, NEW_TEXT, loaded)[0], 409)
            self.untouched(before_files, before)
        with self.subTest("the hash from before this page's own earlier save"):
            current = self.loaded_hash(0)
            self.assertEqual(self.save(0, NEW_TEXT, current)[0], 200)
            before_files, before = self.snapshot(), self.record_bytes()
            self.assertEqual(self.save(0, "second stale text", current)[0], 409)
            self.untouched(before_files, before)
        for name, base in (("an empty base", ""), ("a word", "not-a-hash"), ("the hash of the empty record", sha(b""))):
            with self.subTest(name):
                before_files, before = self.snapshot(), self.record_bytes()
                self.assertEqual(self.save(0, "should not land", base)[0], 409)
                self.untouched(before_files, before)

    def test_two_saves_from_one_base_leave_exactly_one_winner(self):
        """Adversarial where: the hash is compared and the file written as two
        steps with nothing between them, so two saves loaded together both
        pass the check and the later one silently replaces the earlier."""
        self.start(self.doc)
        base = self.loaded_hash(0)
        texts = ["winner-a\n", "winner-b\n"]
        statuses = [None, None]
        gate = threading.Barrier(2)

        def attempt(index):
            gate.wait()
            statuses[index] = self.save(0, texts[index], base)[0]

        threads = [threading.Thread(target=attempt, args=(i,)) for i in (0, 1)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(sorted(statuses), [200, 409])
        self.assertEqual(self.record_bytes(), texts[statuses.index(200)].encode("utf-8"))


class MalformedSaves(EditProject):
    def test_a_save_that_names_a_path_or_has_a_bad_field_is_refused_and_writes_nothing(self):
        """Adversarial where: a path key or a path as the document picks the file
        the service writes, a field of the wrong type is coerced and written, a
        position out of range writes the last record, or one bad field among
        good ones is let through."""
        self.start(self.doc, self.plan)
        base = self.loaded_hash(0)
        good = {"document": 0, "text": NEW_TEXT, "base": base}
        doc_bytes, plan_bytes = self.doc.read_bytes(), self.plan.read_bytes()
        rows = {
            "an extra path key": ({**good, "path": str(self.doc)}, {400}),
            "a path as the document": ({**good, "document": str(self.doc)}, {400}),
            "a relative path as the document": ({**good, "document": self.rel(self.doc)}, {400}),
            "a numeral string document": ({**good, "document": "0"}, {400}),
            "true as the document": ({**good, "document": True}, {400}),
            "a float document": ({**good, "document": 0.0}, {400}),
            "a negative document": ({**good, "document": -1}, {400, 404}),
            "a document past the end": ({**good, "document": 2}, {404}),
            "no document": ({"text": NEW_TEXT, "base": base}, {400}),
            "no text": ({"document": 0, "base": base}, {400}),
            "a null text": ({**good, "text": None}, {400}),
            "a number as the text": ({**good, "text": 5}, {400}),
            "a list as the text": ({**good, "text": ["a"]}, {400}),
            "no base": ({"document": 0, "text": NEW_TEXT}, {400}),
            "a number as the base": ({**good, "base": 12}, {400}),
            "a list body": ([good], {400}),
        }
        for name, (body, wanted) in rows.items():
            with self.subTest(name):
                before_files = self.snapshot()
                before = (self.doc.read_bytes(), self.plan.read_bytes())
                self.assertIn(self.route("record", body)[0], wanted)
                self.assertEqual(self.snapshot(), before_files)
                self.assertEqual((self.doc.read_bytes(), self.plan.read_bytes()), before)
        with self.subTest("a body that is not JSON"):
            path = f"/r/{self.rid}/{self.token()}/record"
            status, _, _ = http_request(self.service.port, "POST", path, body=b"{not json")
            self.assertEqual(status, 400)
            self.assertEqual((self.doc.read_bytes(), self.plan.read_bytes()), (doc_bytes, plan_bytes))


class RefusedStates(EditProject):
    def test_a_save_on_a_closed_review_and_during_a_send_round_writes_nothing(self):
        """Adversarial where: a save lands after the review closed (the record
        changes under a finished review), lands while Compass works on a send
        (the text Compass is reading moves), or keeps being refused once
        Compass has answered the send."""
        self.start(self.doc)
        base = self.loaded_hash(0)
        name = self.rel(self.doc)
        with self.subTest("during a send round"):
            self.write_send(self.rid, 1, index=0, file=name)
            before_files, before = self.snapshot(), self.record_bytes()
            self.assertEqual(self.save(0, NEW_TEXT, base)[0], 409)
            self.untouched(before_files, before)
        with self.subTest("once Compass answered that send"):
            self.write_notes(self.rid, [], index=0, file=name, status={"state": "done", "after_send": 1})
            self.assertEqual(self.save(0, NEW_TEXT, base)[0], 200)
            self.assertEqual(self.record_bytes(), NEW_TEXT.encode("utf-8"))
        with self.subTest("a closed review"):
            current = self.loaded_hash(0)
            self.assertEqual(self.route("done", {})[0], 200)
            before_files, before = self.snapshot(), self.record_bytes()
            self.assertEqual(self.save(0, OTHER_TEXT, current)[0], 410)
            self.untouched(before_files, before)


class Guards(EditProject):
    def test_the_load_and_save_routes_refuse_the_wrong_token_host_and_origin_and_write_nothing(self):
        """Adversarial where: the new routes forget the token check, take the
        token of another review, answer a foreign Host or Origin, or take a
        POST with no Origin, so a page on another site can read or rewrite the
        record."""
        self.start(self.doc)
        base = self.loaded_hash(0)
        before_files, before = self.snapshot(), self.record_bytes()
        other = token_for(self.secret(), self.rid + "-other")
        body = {"document": 0, "text": NEW_TEXT, "base": base}
        cases = {
            "load, wrong token": ("GET", "record?document=0", None, {}, "0" * 64),
            "load, another review's token": ("GET", "record?document=0", None, {}, other),
            "load, foreign host": ("GET", "record?document=0", None, {"host": "evil.example"}, None),
            "save, wrong token": ("POST", "record", body, {}, "0" * 64),
            "save, another review's token": ("POST", "record", body, {}, other),
            "save, foreign origin": ("POST", "record", body, {"origin": "http://evil.example"}, None),
            "save, no origin": ("POST", "record", body, {"origin": None}, None),
            "save, foreign host": ("POST", "record", body, {"host": "evil.example"}, None),
        }
        for name, (method, tail, payload, headers, token) in cases.items():
            with self.subTest(name):
                path = f"/r/{self.rid}/{token or self.token()}/{tail}"
                status, answer_headers, raw = http_request(self.service.port, method, path, body=payload, **headers)
                self.assertEqual(status, 403)
                self.assertNotIn("access-control-allow-origin", answer_headers)
                self.assertNotIn(b"spec-one-body", raw)
        self.untouched(before_files, before)
