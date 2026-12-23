"""Tests for the cost and the result of `reviewlib.list_waiting_reviews`.

What they pin. One call lists the review folder once and opens each request
file a bounded number of times, whatever the number of reviews in it, and
returns what the same rules return when each of them reads the folder for
itself.

Adversarial themes: a rule that goes back to the folder for every review, a
rule that reads another review's files, a later request the listing does not
show, and an answered review whose page still holds a question.
"""

import collections
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402

QUESTION = '<fieldset data-answer-id="c-more" data-about="More?"><input type="radio" value="yes"></fieldset>'

_listed = None
_opened = None


def _record_reads(event, args):
    if _listed is not None and event in ("os.scandir", "os.listdir") and args[0] is not None:
        _listed.append(os.path.normcase(os.path.normpath(os.fsdecode(args[0]))))
    if _opened is not None and event == "open" and isinstance(args[0], (str, os.PathLike)):
        _opened.append(os.path.basename(os.fsdecode(args[0])))


sys.addaudithook(_record_reads)


def find_later_by_reading_each(request_path, request, only=None):
    """`reviewlib._later_requests` as one reading of each later request file for
    every search."""
    stamp = Path(request_path).name[:reviewlib.STAMP]
    vault = reviewlib.vault_of_request(request_path)
    mine = reviewlib._placed(request, vault, only)
    found = []
    for other in sorted(Path(request_path).parent.glob("*.request.json")) if mine else []:
        if other.name[:reviewlib.STAMP] <= stamp:
            continue
        later = reviewlib.read_json(other)
        if reviewlib.is_read_only(later) and not reviewlib.is_read_only(request):
            continue
        if later is not None and any(reviewlib._same_path(a, b)
                                     for a in reviewlib._placed(later, vault) for b in mine):
            found.append((other, later))
    return found


def list_by_folder_reads(compass_vault, except_id=None):
    """The waiting list with every rule reading the folder, and every later
    request, for itself."""
    with mock.patch.object(reviewlib, "_later_requests", find_later_by_reading_each):
        return list_each_review(compass_vault, except_id)


def list_each_review(compass_vault, except_id):
    directory = reviewlib.review_dir(compass_vault)
    try:
        with os.scandir(directory) as entries:
            names = {entry.name for entry in entries}
    except OSError:
        return []
    found = []
    for name in names:
        if not name.endswith(".request.json"):
            continue
        stem = name[: -len(".request.json")]
        if f"{stem}.closed" in names:
            continue
        path = directory / name
        request = reviewlib.read_json(path)
        review_id = request.get("id") if isinstance(request, dict) else None
        if not isinstance(review_id, str) or review_id == except_id:
            continue
        if f"{stem}.verdict.json" in names and not any(
                file.lower().endswith(".html") for file in reviewlib.request_files(request)):
            continue
        if not reviewlib.waits_on_human(path, request):
            continue
        try:
            sent = path.stat().st_mtime_ns
        except OSError:
            continue
        found.append((sent, review_id, reviewlib.read_review_title(request, review_id)))
    found.sort(reverse=True)
    return [{"id": review_id, "title": title} for _, review_id, title in found]


class Folder(unittest.TestCase):
    """A vault whose review folder is written file by file."""

    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.vault = Path(held.name) / ".compass"
        self.directory = reviewlib.review_dir(self.vault)
        self.directory.mkdir(parents=True)
        self.sent = 0

    def write_document(self, name, text="# Seeds\n"):
        path = self.vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def write(self, name, body=None):
        path = self.directory / name
        path.write_text("" if body is None else json.dumps(body), encoding="utf-8")
        return path

    def write_request(self, label, *files, **extra):
        """A request named `label`, each one newer than the one before."""
        self.sent += 1
        rid = f"20261101T{self.sent:06d}-{label}"
        for name in files:
            if not (self.vault / name).exists():
                self.write_document(name)
        path = self.write(f"{rid}.request.json",
                          {"id": rid, "surface": "web", "files": [{"file": name} for name in files],
                           "title": label, **extra})
        stamp = 10**18 + self.sent * 10**9
        os.utime(path, ns=(stamp, stamp))
        return rid

    def write_answer(self, rid, indexes, word="approved", name=None):
        """An answer file for the documents at `indexes`; the whole
        `<id>.verdict.json` with no `name`."""
        self.write(f"{rid}.{name or 'verdict.json'}",
                   {"id": rid, "verdict": word,
                    "files": [{"index": i, "file": f"{i}", "read": True, "note": None} for i in indexes]})

    def record_listed_folders(self, call):
        """The folders `call` lists, in order, and its value."""
        global _listed
        _listed = []
        try:
            value = call()
            return list(_listed), value
        finally:
            _listed = None


class OneListing(Folder):
    def fill(self, count):
        """`count` rounds of the reviews whose verdict rests on the files
        beside them."""
        for number in range(count):
            self.write_request(f"new{number}", f"specs/new{number}.md")
            part = self.write_request(f"part{number}", f"specs/a{number}.md", f"specs/b{number}.md")
            self.write_answer(part, [0], name="verdict.0.json")
            self.write_document(f"specs/asked{number}.html", QUESTION)
            asked = self.write_request(f"asked{number}", f"specs/asked{number}.html", revisable=True)
            self.write_answer(asked, [0], "changes")

    def count_listings(self, rounds):
        self.fill(rounds)
        listed, waiting = self.record_listed_folders(lambda: reviewlib.list_waiting_reviews(self.vault))
        self.assertEqual(len(waiting), 3 * rounds)
        folder = os.path.normcase(os.path.normpath(str(self.directory)))
        return listed.count(folder)

    def test_a_few_reviews_take_one_listing_of_the_folder(self):
        """Adversarial where: a rule reads the folder again for each review."""
        self.assertEqual(self.count_listings(2), 1)

    def test_many_reviews_take_one_listing_of_the_folder(self):
        """Adversarial where: the number of listings grows with the reviews."""
        self.assertEqual(self.count_listings(25), 1)

    def test_a_later_call_lists_the_folder_again(self):
        """Adversarial where: the names of the first call are kept, so a review
        sent after it never shows."""
        self.write_request("first", "specs/first.md")
        self.assertEqual(len(reviewlib.list_waiting_reviews(self.vault)), 1)
        self.write_request("second", "specs/second.md")
        self.assertEqual(len(reviewlib.list_waiting_reviews(self.vault)), 2)


class RequestReads(Folder):
    def count_most_opens(self, rounds):
        global _opened
        for number in range(rounds):
            self.write_document(f"specs/asked{number}.html", QUESTION)
            rid = self.write_request(f"asked{number}", f"specs/asked{number}.html", revisable=True)
            self.write_answer(rid, [0], "changes")
        _opened = []
        try:
            waiting = reviewlib.list_waiting_reviews(self.vault)
            opened = collections.Counter(name for name in _opened if name.endswith(".request.json"))
        finally:
            _opened = None
        self.assertEqual(len(waiting), rounds)
        return max(opened.values())

    def test_an_answered_review_does_not_read_every_later_request_again(self):
        """Adversarial where: each answered, revisable review opens all the
        requests sent after it, to see whether one replaces it."""
        self.assertLessEqual(self.count_most_opens(25), 2)

    def test_a_request_older_than_every_answered_review_is_not_opened_once_closed(self):
        """Adversarial where: the search for later requests reads the whole
        history of the folder."""
        global _opened
        closed = [self.write_request(f"old{n}", f"specs/old{n}.md") for n in range(3)]
        for rid in closed:
            self.write(f"{rid}.closed")
        self.write_document("specs/asked.html", QUESTION)
        asked = self.write_request("asked", "specs/asked.html", revisable=True)
        self.write_answer(asked, [0], "changes")
        _opened = []
        try:
            waiting = reviewlib.list_waiting_reviews(self.vault)
            opened = set(_opened)
        finally:
            _opened = None
        self.assertEqual([entry["id"] for entry in waiting], [asked])
        self.assertEqual(opened & {f"{rid}.request.json" for rid in closed}, set())


class SameResult(Folder):
    def test_a_varied_folder_gives_the_list_the_folder_reads_give(self):
        """Adversarial where: one rule sees other names from the listing than
        from the folder: a partial answer, a revision, a send, a moved
        document, a later request or a file of a review with a longer id."""
        expected = {}

        def waits(label, *files, **extra):
            expected[self.write_request(label, *files, **extra)] = label

        waits("requested", "specs/requested.md")
        waits("opened", "specs/opened.md")
        self.write(f"{list(expected)[-1]}.seen")
        waits("part", "specs/p0.md", "specs/p1.md")
        self.write_answer(list(expected)[-1], [0], name="verdict.0.json")
        waits("garbled-part", "specs/g0.md", "specs/g1.md")
        (self.directory / f"{list(expected)[-1]}.verdict.0.json").write_text("{", encoding="utf-8")
        (self.directory / f"{list(expected)[-1]}.verdict.json.tmp").write_text("{", encoding="utf-8")

        both = self.write_request("both-parts", "specs/q0.md", "specs/q1.md")
        self.write_answer(both, [0], name="verdict.0.json")
        self.write_answer(both, [1], name="verdict.1.json")
        whole = self.write_request("whole", "specs/whole.md")
        self.write_answer(whole, [0])
        shut = self.write_request("shut", "specs/shut.md")
        self.write(f"{shut}.closed")
        page_read = self.write_request("read-only", "specs/read.md", read_only=True)

        for label, held in (("open-question", {}), ("answered-question", {"c-more": {"choice": "yes"}})):
            self.write_document(f"specs/{label}.html", QUESTION)
            rid = self.write_request(label, f"specs/{label}.html", revisable=True)
            self.write_answer(rid, [0], "changes")
            self.write(f"{rid}.notes.0.json", {"notes": [], "answers": held})
            self.write(f"{rid}.send.1.json", {"id": rid, "n": 1, "index": 0})
            self.write(f"{rid}.send.1.taken")
            self.write_answer(rid, [0], "changes", name="revision.0.1.json")
            if label == "open-question":
                expected[rid] = label

        self.write_document("specs/replaced.html", QUESTION)
        replaced = self.write_request("replaced", "specs/replaced.html", revisable=True)
        self.write_answer(replaced, [0], "changes")
        waits("replacing", "specs/replaced.html")

        self.write_document("specs/twice.html", QUESTION)
        early = self.write_request("replaced-twice", "specs/twice.html", revisable=True)
        self.write_answer(early, [0], "changes")
        later = self.write_request("replaced-once", "specs/twice.html", revisable=True)
        self.write_answer(later, [0], "changes")
        self.write_request("page-only", "specs/twice.html", read_only=True)
        expected[later] = "replaced-once"

        self.write_document("specs/kept.html", QUESTION)
        self.write_document("specs/taken.html", QUESTION)
        halved = self.write_request("halved", "specs/kept.html", "specs/taken.html", revisable=True)
        self.write_answer(halved, [0, 1], "changes")
        self.write(f"{halved}.moved.1")
        expected[halved] = "halved"

        for name in ("one", "two", "gone"):
            self.write_document(f"specs/{name}.html", QUESTION)
        shared = self.write_request("part-taken", "specs/one.html", "specs/two.html", revisable=True)
        self.write_answer(shared, [0, 1], "changes")
        waits("takes-one", "specs/two.html")
        expected[shared] = "part-taken"
        dropped = self.write_request("replaced-by-closed", "specs/gone.html", revisable=True)
        self.write_answer(dropped, [0], "changes")
        closer = self.write_request("closer", "specs/gone.html")
        self.write(f"{closer}.closed")

        waits("longer", "specs/longer.md", "specs/longer2.md")
        longer = list(expected)[-1]
        self.write(f"{longer}.more.request.json", {"id": "not-listed-by-name", "read_only": True})
        self.write(f"{longer}.verdict.1.json", {"id": "another", "verdict": "approved"})
        self.write("stray.txt")
        (self.directory / "20261101T999999-broken.request.json").write_text("{", encoding="utf-8")

        result = reviewlib.list_waiting_reviews(self.vault)
        self.assertEqual({entry["id"]: entry["title"] for entry in result}, expected)
        self.assertEqual(result, list_by_folder_reads(self.vault))
        for rid in (*expected, both, whole, shut, page_read, replaced):
            self.assertEqual(reviewlib.list_waiting_reviews(self.vault, rid),
                             list_by_folder_reads(self.vault, rid), rid)

    def test_a_vault_with_no_review_folder_lists_nothing(self):
        """Adversarial where: the listing of a folder that is absent raises."""
        self.assertEqual(reviewlib.list_waiting_reviews(self.vault / "none"), [])


if __name__ == "__main__":
    unittest.main()
