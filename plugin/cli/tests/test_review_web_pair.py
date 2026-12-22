"""Tests for the review bar's one tab per record and page, and for the room the
bar leaves at the bottom of the Claude desktop app's browser pane.

What they pin (builds on `test_review_web.py`).

    review_surfaces.web.pair_documents(documents)
        `documents` is the list `bar_html` takes, each `{"title", "page",
        "verdict"}` with an optional `"rel"`, the name the review lists. Returns
        the bar's entries in tab order. A `.md` record and the `.html` page of
        the same folder and the same name (extensions compared without case,
        the stem compared exactly) are one entry: titled as the record, showing
        the page, `position` the record's, `paired` True, the verdict
        `approved` when both halves are approved, `changes` when either is, else
        None; it sits where the earlier of the two was listed. Every other
        document is an entry of its own with `paired` False and `position` its
        own position. A document with no `rel` is never paired.

    GET /r/<id>/<token>     a record and its page are one tab (`role="tab"`)
        whose `data-document` is the record's position; its panel shows the
        page, and the review's question is the title of the review, in
        `<h1 class="review-title">` above the tab row. The
        controls answer for both documents: Approve and Needs changes write
        the same verdict and note for both, Open opens the `.md`. A lone record
        keeps its "You decide" card; a lone page has no question line.

    The served bar and its script: a user agent holding `Claude/<digits>` puts
    the class `in-claude-app` on <html>; the style sets `--host-inset-bottom`
    to `HOST_INSET_BOTTOM_PX` pixels under that class and to 0 otherwise, and
    the body pads its bottom by that property.

Adversarial themes: a stem that matches in another folder, a different stem
with the same extension pairing, a page listed before its record, two records
sharing a stem, a pair that shows only one half's verdict, an answer that
reaches only one half, an inset that applies to every browser.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_review_web import RECORD_TITLE, TITLE, WebProject, web_module  # noqa: E402

CLAUDE_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/130.0.0.0 Safari/537.36 Claude/0.14.2")
CHROME_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/130.0.0.0 Safari/537.36")


def make_entry(rel, title=None, page=None, verdict=None):
    stem = rel.rsplit("/", 1)[-1]
    return {"rel": rel, "title": title or stem, "page": page, "verdict": verdict}


def read_tab_positions(text):
    tabs = re.findall(r'<[^>]*role="tab"[^>]*>', text)
    return [re.search(r'data-document="(\d+)"', t).group(1) for t in tabs]


class Pairing(unittest.TestCase):
    """`pair_documents` over lists of names; no service runs."""

    def pair(self, *documents):
        return web_module().pair_documents(list(documents))

    def test_a_record_and_the_page_of_the_same_folder_and_stem_are_one_entry(self):
        """Adversarial where: a pair stays two entries, the entry is titled by
        the page instead of the record, or carries the page's position, so the
        controls would answer for one half."""
        found = self.pair(make_entry("specs/X.md", "Record", None), make_entry("specs/X.html", "Deck", "/r/a/1/t"))
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0]["title"], found[0]["page"], found[0]["position"], found[0]["paired"]),
                         ("Record", "/r/a/1/t", 0, True))

    def test_only_the_same_folder_and_the_same_stem_pair(self):
        """Adversarial where: pairing looks at the stem alone (another folder
        pairs), at the extension alone (X.md with Y.html pairs), or at a prefix
        (X.md with X2.html pairs)."""
        rows = {
            "another folder": ("specs/X.md", "plans/X.html"),
            "another stem": ("specs/X.md", "specs/Y.html"),
            "a longer stem": ("specs/X.md", "specs/X2.html"),
            "a shorter stem": ("specs/X2.md", "specs/X.html"),
            "a different case of the stem": ("specs/X.md", "specs/x.html"),
            "a record beside a record": ("specs/X.md", "specs/X.md"),
            "a page beside a page": ("specs/X.html", "specs/X.html"),
        }
        for name, (first, second) in rows.items():
            with self.subTest(name):
                found = self.pair(make_entry(first), make_entry(second))
                self.assertEqual([d["paired"] for d in found], [False, False])
                self.assertEqual([d["position"] for d in found], [0, 1])

    def test_extensions_are_compared_without_case_like_the_answer_path(self):
        """Adversarial where: the bar pairs by a rule the answer path does not
        share, so a pair's one answer would reach a different set of documents
        than the tab shows."""
        names = ["specs/X.MD", "specs/X.Html", "specs/Y.md", "specs/Y.htm"]
        found = self.pair(*(make_entry(n) for n in names))
        self.assertEqual([(d["position"], d["paired"]) for d in found], [(0, True), (2, False), (3, False)])
        request = {"files": [{"file": n} for n in names]}
        self.assertEqual(reviewlib.unit_positions(request, 0), [0, 1])
        self.assertEqual(reviewlib.unit_positions(request, 1), [0, 1])
        self.assertEqual(reviewlib.unit_positions(request, 2), [2])

    def test_among_three_documents_the_two_that_pair_merge_and_the_third_stands_alone(self):
        """Adversarial where: one pair in the list pairs everything, or leaves
        the third document without its own position."""
        found = self.pair(make_entry("a/PLAN.md"), make_entry("a/X.md", "Record"), make_entry("a/X.html", "Deck", "/r/a/2/t"))
        self.assertEqual([(d["title"], d["position"], d["paired"]) for d in found],
                         [("PLAN.md", 0, False), ("Record", 1, True)])

    def test_a_page_listed_before_its_record_gives_one_entry_at_the_earlier_place_with_the_records_position(self):
        """Adversarial where: the pair is dropped when the page comes first, is
        placed after the document between them, or takes the page's position."""
        found = self.pair(make_entry("a/X.html", "Deck", "/r/a/0/t"), make_entry("a/Z.md"), make_entry("a/X.md", "Record"))
        self.assertEqual([(d["title"], d["position"], d["paired"]) for d in found],
                         [("Record", 2, True), ("Z.md", 1, False)])
        self.assertEqual(found[0]["page"], "/r/a/0/t")

    def test_two_pages_with_one_stem_leave_the_second_page_alone(self):
        """Adversarial where: a record claims two pages, or one page is claimed
        by two records."""
        found = self.pair(make_entry("a/X.md"), make_entry("a/X.html", page="/p1"), make_entry("a/X.html", page="/p2"))
        self.assertEqual([(d["position"], d["paired"]) for d in found], [(0, True), (2, False)])
        found = self.pair(make_entry("a/X.md"), make_entry("a/X.md"), make_entry("a/X.html", page="/p"))
        self.assertEqual([(d["position"], d["paired"]) for d in found], [(0, True), (1, False)])

    def test_the_pair_verdict_is_approved_only_when_both_halves_are_and_changes_when_either_is(self):
        """Adversarial where: the pair shows the record's verdict alone, the
        page's alone, or Approved while a half is still open."""
        rows = [
            (None, None, None), ("approved", None, None), (None, "approved", None),
            ("approved", "approved", "approved"), ("changes", "approved", "changes"),
            ("approved", "changes", "changes"), ("changes", None, "changes"), (None, "changes", "changes"),
            ("changes", "changes", "changes"),
        ]
        for record, page, wanted in rows:
            with self.subTest(record=record, page=page):
                found = self.pair(make_entry("a/X.md", verdict=record), make_entry("a/X.html", verdict=page))
                self.assertEqual(found[0]["verdict"], wanted)

    def test_a_document_with_no_name_is_never_paired(self):
        """Adversarial where: a caller that does not know the names (the old
        document list) gets its documents merged or dropped."""
        plain = [{"title": "A", "page": None, "verdict": None}, {"title": "B", "page": "/p", "verdict": None}]
        found = self.pair(*plain)
        self.assertEqual([(d["title"], d["position"], d["paired"]) for d in found], [("A", 0, False), ("B", 1, False)])


class OneTab(WebProject):
    def start(self, *docs, **kw):
        request = super().start(*docs, **kw)
        self.answer_questions(request)
        return request

    def put(self, rid, name, body):
        body = {"id": rid, **body, "at": "2026-01-01T00:00:00+00:00"}
        (reviewlib.review_dir(self.vault) / f"{rid}.{name}").write_text(json.dumps(body, indent=2), encoding="utf-8")

    def test_a_record_and_its_page_show_as_one_tab_with_the_page_and_the_question(self):
        """Adversarial where: the pair keeps two tabs with the first one a
        title card, the page is not the tab's content, the question is not
        shown above it, or the tab is titled by the page."""
        self.start(self.doc, self.page)
        status, _, text = self.bar()
        self.assertEqual(status, 200)
        self.assertEqual(read_tab_positions(text), ["0"])
        self.assertIn(f"/r/{self.rid}/1/{self.token()}", text)
        self.assertNotIn("You decide", text)
        self.assertEqual(re.findall(r'role="tab"[^>]*>([^<]*)</button>', text), [RECORD_TITLE])
        panels = re.findall(r'<section role="tabpanel"', text)
        self.assertEqual(len(panels), 1)
        ask = re.search(r'<header class="top"><h1 class="review-title"[^>]*>([^<]*)</h1>.*?</header>', text, re.DOTALL)
        self.assertIsNotNone(ask)
        self.assertEqual(ask.group(1), TITLE)
        self.assertLess(text.index('class="review-title"'), text.index("<iframe"))
        self.assertEqual(text.count("<iframe"), 1)
        self.assertEqual(text.count('data-action="approve"'), 1)

    def test_the_question_above_the_page_is_escaped(self):
        """Adversarial where: a title with markup reaches the page line raw."""
        self.start(self.doc, self.page, title="Ship <b>it</b> & \"go\"?")
        text = self.bar()[2]
        self.assertIn('<h1 class="review-title" title="Ship &lt;b&gt;it&lt;/b&gt; &amp; &quot;go&quot;?">'
                      'Ship &lt;b&gt;it&lt;/b&gt; &amp; &quot;go&quot;?</h1>', text)
        self.assertNotIn("<b>it</b>", text)

    def test_a_lone_record_and_a_lone_page_keep_their_own_tabs(self):
        """Adversarial where: pairing swallows a document that has no partner,
        or the lone record loses its "You decide" card."""
        self.start(self.doc)
        text = self.bar()[2]
        self.assertEqual(read_tab_positions(text), ["0"])
        self.assertIn("You decide", text)
        self.assertNotIn("<iframe", text)
        self.start(self.page)
        text = self.bar()[2]
        self.assertEqual(read_tab_positions(text), ["0"])
        self.assertIn("<iframe", text)
        self.assertNotIn('class="review-title"', text)

    def test_among_three_documents_the_pair_is_one_tab_and_the_rest_keep_theirs(self):
        """Adversarial where: positions shift after a merged tab, so a control
        answers the wrong document."""
        self.start(self.plan, self.doc, self.page, self.spec2)
        text = self.bar()[2]
        self.assertEqual(read_tab_positions(text), ["0", "1", "3"])
        for action in ("approve", "changes", "open"):
            controls = re.findall(rf'<[^>]*data-action="{action}"[^>]*>', text)
            self.assertEqual([re.search(r'data-document="(\d+)"', c).group(1) for c in controls],
                             ["0", "1", "3"], action)
        self.assertEqual(text.count("<iframe"), 1)
        self.assertEqual(text.count('class="review-title"'), 1)

    def test_a_page_listed_before_its_record_is_one_tab_answering_through_the_records_position(self):
        """Adversarial where: the page-first order leaves two tabs, or the
        controls carry the page's position and Open launches the page."""
        self.start(self.page, self.doc)
        text = self.bar()[2]
        self.assertEqual(read_tab_positions(text), ["1"])
        self.assertIn(f"/r/{self.rid}/0/{self.token()}", text)

    def test_the_tab_state_reflects_the_pair(self):
        """Adversarial where: the bar of a pair shows Approved after one half
        was answered by another surface, or shows nothing after both were."""
        self.start(self.doc, self.page)
        request_path = reviewlib.review_dir(self.vault) / f"{self.rid}.request.json"
        request = json.loads(request_path.read_text(encoding="utf-8"))
        name = request["files"][1]["file"]
        self.put(self.rid, "verdict.1.json", {
            "file": name, "verdict": "approved", "notes": "", "comments": [], "edited": [],
            "files": [{"file": name, "read": True, "verdict": "approved", "index": 1}]})
        markup = re.sub(r"<(style|script)>.*?</\1>", "", self.bar()[2], flags=re.DOTALL)
        self.assertNotIn("data-verdict", markup)
        self.assertEqual(self.verdict(0, "approved"), 200)
        text = self.bar()[2]
        self.assertRegex(text, r'data-verdict="approved">You approved this document</p>')
        self.assertEqual(self.verdict(1, "changes", "rework"), 200)
        text = self.bar()[2]
        self.assertRegex(text, r'data-verdict="changes">You asked for changes</p>')

    def test_a_pair_whose_halves_differ_shows_changes_but_offers_every_answer(self):
        """Adversarial where: a record approved and a page sent back (answered
        apart in another surface) loads as a settled "Needs changes", so a press
        of Needs changes says it was sent and the approved half is never
        revised."""
        self.start(self.doc, self.page)
        request_path = reviewlib.review_dir(self.vault) / f"{self.rid}.request.json"
        request = json.loads(request_path.read_text(encoding="utf-8"))
        for index, word in ((0, "approved"), (1, "changes")):
            name = request["files"][index]["file"]
            self.put(self.rid, f"verdict.{index}.json", {
                "file": name, "verdict": word, "notes": "n" if word == "changes" else "", "comments": [],
                "edited": [], "files": [{"file": name, "read": True, "verdict": word, "index": index}]})
        text = self.bar()[2]
        markup = re.sub(r"<(style|script)>.*?</\1>", "", text, flags=re.DOTALL)
        self.assertRegex(markup, r'data-verdict="changes" data-settled="false">You asked for changes</p>')
        self.assertNotIn("data-sent", markup)

    def test_open_on_the_pair_opens_the_markdown_record(self):
        """Adversarial where: Open on the merged tab launches the page's HTML."""
        self.start(self.doc, self.page)
        self.assertEqual(self.open_document({"document": 0}), 200)
        self.assertEqual(len(self.launched), 1)
        target = self.launched[0][1]
        flat = " ".join(map(str, target)) if isinstance(target, (list, tuple)) else str(target)
        self.assertIn("SPEC-001-x", flat.replace("%2F", "/"))
        self.assertNotIn(".html", flat)


class PairAnswers(WebProject):
    def start(self, *docs, **kw):
        request = super().start(*docs, **kw)
        self.answer_questions(request)
        return request

    def test_approving_the_paired_tab_writes_both_documents_in_one_verdict(self):
        """Adversarial where: the answer reaches the record only, so the page
        stays open and the review never settles."""
        self.start(self.doc, self.page)
        status, answer = self.route("verdict", {"document": 0, "verdict": "approved", "note": ""})
        self.assertEqual(status, 200)
        self.assertEqual(answer["documents"], [0, 1])
        self.assertEqual(self.review_files(), [f"{self.rid}.verdict.json"])
        body = self.read("verdict.json")
        self.assertEqual([(f["file"], f["verdict"]) for f in body["files"]],
                         [(self.rel(self.doc), "approved"), (self.rel(self.page), "approved")])

    def test_needs_changes_on_the_paired_tab_writes_the_same_note_to_both_documents(self):
        """Adversarial where: the note lands on one half, or is altered on the
        way, or the second half gets a blank verdict."""
        self.start(self.doc, self.page)
        note = "Fix <b>the</b> intro & \"quote\""
        self.assertEqual(self.verdict(0, "changes", note), 200)
        body = self.read("verdict.json")
        self.assertEqual([(f["file"], f["verdict"], f["note"]) for f in body["files"]],
                         [(self.rel(self.doc), "changes", note), (self.rel(self.page), "changes", note)])

    def test_changing_the_answer_of_the_pair_revises_both_halves(self):
        """Adversarial where: the second answer reaches one half, leaving the
        pair at two verdicts."""
        self.start(self.doc, self.page)
        self.assertEqual(self.verdict(0, "approved"), 200)
        self.assertEqual(self.verdict(0, "changes", "rework"), 200)
        self.assertEqual(self.review_files(), [f"{self.rid}.revision.0.1.json", f"{self.rid}.revision.1.1.json",
                                               f"{self.rid}.verdict.json"])
        request_path = reviewlib.review_dir(self.vault) / f"{self.rid}.request.json"
        request = json.loads(request_path.read_text(encoding="utf-8"))
        self.assertEqual(reviewlib.current_verdicts(request_path, request), {0: "changes", 1: "changes"})

    def test_the_answer_on_a_pair_leaves_a_third_document_open(self):
        """Adversarial where: answering a pair answers the whole review."""
        self.start(self.plan, self.doc, self.page)
        self.assertEqual(self.verdict(1, "approved"), 200)
        request_path = reviewlib.review_dir(self.vault) / f"{self.rid}.request.json"
        request = json.loads(request_path.read_text(encoding="utf-8"))
        self.assertEqual(reviewlib.current_verdicts(request_path, request), {1: "approved", 2: "approved"})
        self.assertEqual(self.review_files(), [f"{self.rid}.verdict.1.json"])

    def test_an_answer_naming_the_page_position_still_answers_the_pair(self):
        """Adversarial where: a client of the earlier two-tab bar posting the
        page's position is refused or answers one half."""
        self.start(self.doc, self.page)
        self.assertEqual(self.verdict(1, "approved"), 200)
        body = self.read("verdict.json")
        self.assertEqual(sorted(f["file"] for f in body["files"]), sorted([self.rel(self.doc), self.rel(self.page)]))


class HostInset(WebProject):
    def test_the_served_bar_marks_the_claude_app_and_reserves_the_bottom_strip(self):
        """Adversarial where: the class or the property is missing from the
        served page, so the app's toolbar covers Approve."""
        self.start(self.doc, self.page)
        text = self.bar()[2]
        self.assertIn("in-claude-app", text)
        self.assertIn("--host-inset-bottom", text)
        self.assertRegex(text, r"Claude\\/\\d\+")
        inset = web_module().HOST_INSET_BOTTOM_PX
        self.assertRegex(text, rf"html\.in-claude-app\s*\{{\s*--host-inset-bottom:\s*{inset}px")
        self.assertRegex(text, r":root\s*\{\s*--host-inset-bottom:\s*0px")
        self.assertRegex(text, r"body\s*\{\s*padding-bottom:\s*var\(--host-inset-bottom\)")


class HostInsetRule(unittest.TestCase):
    def test_the_inset_is_one_named_constant_the_style_follows(self):
        """Adversarial where: the size is written in two places, so changing
        one leaves the other behind."""
        web = web_module()
        sizes = re.findall(r"--host-inset-bottom:\s*(\d+)px", web.BAR_STYLE)
        self.assertEqual(sizes, ["0", str(web.HOST_INSET_BOTTOM_PX)])

    def test_only_a_user_agent_with_claude_and_a_version_gets_the_class(self):
        """Adversarial where: the detection matches every Chrome, or the word
        Claude with no version, or matches nothing the real agent holds."""
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        script = next(line for line in web_module().BAR_SCRIPT.splitlines() if "in-claude-app" in line)
        harness = (
            "const agents = JSON.parse(process.argv[2]);\n"
            "const out = agents.map((agent) => {\n"
            "  const added = [];\n"
            "  const navigator = { userAgent: agent };\n"
            "  const document = { documentElement: { classList: { add: (c) => added.push(c) } } };\n"
            f"  {script}\n"
            "  return added;\n"
            "});\n"
            "console.log(JSON.stringify(out));\n")
        agents = [CLAUDE_AGENT, CHROME_AGENT, "Mozilla/5.0 Claude/", "Mozilla/5.0 Claude", "Mozilla/5.0 Claude/x1"]
        with tempfile.TemporaryDirectory() as raw:
            script_file = Path(raw) / "inset.js"
            script_file.write_text(harness, encoding="utf-8")
            done = subprocess.run([node, str(script_file), json.dumps(agents)], capture_output=True, text=True,
                                  timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [["in-claude-app"], [], [], [], []])
