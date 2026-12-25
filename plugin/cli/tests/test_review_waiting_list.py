"""Tests for the "Waiting on you" list of the review bar and the addresses of
`compass review --status`.

What they pin (builds on `test_review_web.py` and `test_review_bar_project.py`).

    `reviewlib.list_waiting_reviews(compass_vault, except_id=None)` lists the
    reviews of the project that wait on the human: each one's lifecycle in
    `review_state` is `requested`, `open` or `part_answered` (a document has no
    answer yet), or `all_answered` while a document holds an open question. A
    closed, withdrawn or replaced review never waits. Each entry is
    `{"id", "title"}`, newest request first; a review with no title is named by
    the file name of its first document. `except_id` leaves one review out.

    `web.bar_html(..., waiting=[{"title", "url"}, ...])` carries a
    `<nav class="waiting-on-you" data-count="N">` holding one link per entry
    (the title as its text, the url as its target), always present and
    `hidden` when the list is empty. The tab title opens with `(N waiting) `,
    N being every review that waits, the one the page shows included
    (`own_waits=True`, marked `data-own="1"` on the list element); with none it
    is unchanged. Every text is escaped.

    The service's bar for a review lists the other waiting reviews with the
    route `/r/<id>/<token>` of each, and no path of the machine. The bar's
    script rewrites the list and the tab title from each new copy of the bar
    it polls, so the list changes without a reload.

    `compass review --status` with no id prints each pending line with the
    address `http://127.0.0.1:<port>/r/<id>/<token>` appended when the
    service runs, and unchanged when it does not.

Adversarial themes: a title that is markup, a review that answered or closed
still listed, the review being viewed listed beside itself, a link carrying
another review's token, oldest first order, a list that exists only in the
first copy of the page, a count shown for an empty list, and an address
printed when no service runs.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewindex  # noqa: E402
import reviewlib  # noqa: E402
from tests.test_review_web import BAR_ADDRESS, WebProject, web_module  # noqa: E402
from tests.test_review_web_next_version import NODE_HARNESS  # noqa: E402

DOCS = [{"title": "Plan", "page": None, "verdict": None}]
ONE = {"title": "Ship the quokka tier?", "url": "/r/20261219T101500-aaaaaa/" + "a" * 64}
TWO = {"title": "Rename the vault?", "url": "/r/20261220T101500-bbbbbb/" + "b" * 64}


def build_bar(**kw):
    return web_module().bar_html("Approve?", DOCS, **kw)


def strip_scripts(page):
    return re.sub(r"<script>.*?</script>", "", page, flags=re.DOTALL)


def find_list(page):
    return re.search(r'<nav class="waiting-on-you"([^>]*)>(.*?)</nav>', strip_scripts(page), re.DOTALL)


def read_links(page):
    found = find_list(page)
    return re.findall(r'<a href="([^"]*)"[^>]*>(.*?)</a>', found.group(2)) if found else []


def read_tab_title(page):
    return re.search(r"<title>(.*?)</title>", page).group(1)


class Markup(unittest.TestCase):
    def test_each_waiting_review_is_a_link_with_its_question_in_the_given_order(self):
        """Adversarial where: the entries come out sorted again, the title is
        not the link text, or the url is not the link target."""
        page = build_bar(waiting=[TWO, ONE])
        self.assertEqual(read_links(page), [(TWO["url"] + "#first-question", TWO["title"]), (ONE["url"] + "#first-question", ONE["title"])])
        self.assertIn('data-count="2"', find_list(page).group(1))
        self.assertNotIn("hidden", find_list(page).group(1))

    def test_no_entries_leave_a_hidden_empty_list_and_the_plain_title(self):
        """Adversarial where: an empty list shows, no element exists for the
        script to fill later, or the title carries a count of zero."""
        for waiting in (None, []):
            page = build_bar(waiting=waiting)
            found = find_list(page)
            self.assertIsNotNone(found)
            self.assertIn("hidden", found.group(1))
            self.assertIn('data-count="0"', found.group(1))
            self.assertEqual(read_links(page), [])
            self.assertEqual(read_tab_title(page), "Approve?")

    def test_the_count_opens_the_tab_title_before_the_project_name(self):
        """Adversarial where: the count is missing from the title, trails it,
        or counts something other than the entries."""
        page = build_bar(waiting=[ONE, TWO], project="garden-planner")
        self.assertEqual(read_tab_title(page), "(2 waiting) garden-planner - Approve?")
        self.assertEqual(read_tab_title(build_bar(waiting=[ONE])), "(1 waiting) Approve?")

    def test_a_title_that_is_markup_is_escaped_in_the_text_and_the_target(self):
        """Adversarial where: a question with tags or quotes becomes markup of
        the page, or breaks out of the link target."""
        hostile = {"title": '<img src=x onerror=alert(1)>"&', "url": '/r/x/y"><script>alert(2)</script>'}
        page = strip_scripts(build_bar(waiting=[hostile]))
        self.assertNotIn("<img", page)
        self.assertNotIn("<script>alert", page)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;&quot;&amp;", page)

    def test_the_list_sits_outside_the_header_row(self):
        """Adversarial where: a long list lands inside the one-row header and
        pushes the tabs and buttons out of line."""
        page = strip_scripts(build_bar(waiting=[ONE, TWO]))
        header = re.search(r'<header class="top">.*?</header>', page, re.DOTALL).group(0)
        self.assertNotIn("waiting-on-you", header)


class Waiting(WebProject):
    def send_three(self):
        """Three reviews, oldest first, one document each; the request files
        get distinct times so the order does not rest on the clock tick."""
        self.serve()
        ids = []
        for number, (document, title) in enumerate(((self.plan, "Plan question"), (self.doc, "Spec question"),
                                                    (self.spec2, "Second spec question"))):
            ids.append(self.send(str(document), "--title", title)["id"])
            path = reviewlib.review_dir(self.vault) / f"{ids[-1]}.request.json"
            os.utime(path, ns=(10**18 + number * 10**9, 10**18 + number * 10**9))
        return ids

    def list_waiting(self, except_id=None):
        return [(w["id"], w["title"]) for w in reviewlib.list_waiting_reviews(self.vault, except_id)]


def hold_reads(name, times):
    """For the block, the first `times` reads of the file `name` are refused the
    way Windows refuses a file another process holds open."""
    left = [times]
    read = Path.read_text

    def read_text(path, *args, **kwargs):
        if path.name == name and left[0]:
            left[0] -= 1
            raise PermissionError(13, "Permission denied", str(path))
        return read(path, *args, **kwargs)

    return mock.patch.object(Path, "read_text", read_text)


class Library(Waiting):
    def test_waiting_reviews_come_newest_first_and_leave_out_the_one_asked(self):
        """Adversarial where: the order is oldest first or by id text, or the
        review being viewed is listed beside itself."""
        a, b, c = self.send_three()
        self.assertEqual(self.list_waiting(), [(c, "Second spec question"), (b, "Spec question"), (a, "Plan question")])
        self.assertEqual(self.list_waiting(except_id=c), [(b, "Spec question"), (a, "Plan question")])

    def test_an_answered_closed_or_withdrawn_review_is_not_waiting(self):
        """Adversarial where: a review the human answered, closed or withdrew
        still reads as waiting."""
        a, b, c = self.send_three()
        self.assertEqual(self.verdict(0, "approved", rid=a), 200)
        self.assertEqual([i for i, _ in self.list_waiting()], [c, b])
        reviewlib.closed_path(reviewlib.review_dir(self.vault) / f"{b}.request.json").write_bytes(b"")
        self.assertEqual([i for i, _ in self.list_waiting()], [c])
        self.assertTrue(reviewlib.cancel(self.vault, c))
        self.assertEqual(self.list_waiting(), [])

    def test_a_partly_answered_review_waits_until_every_document_has_an_answer(self):
        """Adversarial where: one answer of two takes the review off the list."""
        self.serve()
        rid = self.send(str(self.plan), str(self.spec2), "--title", "Two")["id"]
        self.assertEqual(self.verdict(0, "approved", rid=rid), 200)
        self.assertEqual(self.list_waiting(), [(rid, "Two")])
        self.assertEqual(self.verdict(1, "approved", rid=rid), 200)
        self.assertEqual(self.list_waiting(), [])

    def test_an_answered_review_waits_while_its_page_holds_an_open_question(self):
        """Adversarial where: the one answer file of a single document review
        is taken as the end of the wait, though Finish review still refuses."""
        self.serve()
        rid = self.send(str(self.page), "--title", "Page question")["id"]
        self.assertEqual(self.verdict(0, "changes", "rework", rid=rid), 200)
        self.assertEqual(self.list_waiting(), [(rid, "Page question")])
        self.answer_questions(reviewlib.read_json(reviewlib.review_dir(self.vault) / f"{rid}.request.json"))
        self.assertEqual(self.list_waiting(), [])

    def test_the_index_reads_a_page_again_when_it_is_rewritten(self):
        """Adversarial where: a question added to an answered page reaches no
        list, since no file of the review folder changed."""
        self.serve()
        rid = self.send(str(self.page), "--title", "Page question")["id"]
        self.assertEqual(self.verdict(0, "changes", "rework", rid=rid), 200)
        self.answer_questions(reviewlib.read_json(reviewlib.review_dir(self.vault) / f"{rid}.request.json"))
        index = reviewindex.ReviewIndex(self.vault)
        self.assertNotIn(rid, index.waiting)
        asked = '<fieldset data-answer-id="c-more" data-about="More?"><input type="radio" value="yes"></fieldset>'
        self.page.write_text(self.page.read_text(encoding="utf-8") + asked, encoding="utf-8")
        index.sync()
        self.assertIn(rid, index.waiting)

    def test_the_index_holds_a_request_that_was_busy_when_it_was_first_read(self):
        """Adversarial where: the one refused read leaves the file listed with no
        request for good, so the review is in no list and follows no other."""
        self.serve()
        index = reviewindex.ReviewIndex(self.vault)
        rid = self.send(str(self.plan))["id"]
        name = f"{rid}.request.json"
        with hold_reads(name, 2):
            index.update({name})
        self.assertIn(rid, index.waiting)

    def test_the_index_reads_a_request_again_after_it_stayed_busy(self):
        """Adversarial where: a file held for longer than the index waits is
        recorded as taken in, and no later look reads it."""
        self.serve()
        index = reviewindex.ReviewIndex(self.vault)
        rid = self.send(str(self.plan))["id"]
        name = f"{rid}.request.json"
        with hold_reads(name, 10**6):
            index.update({name})
        self.assertNotIn(rid, index.waiting)
        index.sync()
        self.assertIn(rid, index.waiting)

    def test_a_held_page_keeps_its_review_on_the_list_and_is_read_again(self):
        """Adversarial where: a page another process holds has no question, so
        its waiting review leaves the list until something else changes."""
        self.serve()
        rid = self.send(str(self.page), "--title", "Page question")["id"]
        self.assertEqual(self.verdict(0, "changes", "rework", rid=rid), 200)
        with hold_reads(self.page.name, 10**6):
            index = reviewindex.ReviewIndex(self.vault)
            self.assertNotIn(rid, index.waiting)
        index.sync()
        self.assertIn(rid, index.waiting)
        version = index.version
        self.page.write_text(self.page.read_text(encoding="utf-8") + " ", encoding="utf-8")
        with hold_reads(self.page.name, 10**6):
            index.sync()
        self.assertIn(rid, index.waiting)
        self.assertEqual(index.version, version)
        self.answer_questions(reviewlib.read_json(reviewlib.review_dir(self.vault) / f"{rid}.request.json"))
        index.sync()
        self.assertNotIn(rid, index.waiting)

    def test_a_held_notes_file_keeps_an_answered_review_off_the_list_and_is_read_again(self):
        """Adversarial where: a notes file another process holds has no answer,
        so an answered review waits until something else changes."""
        self.serve()
        rid = self.send(str(self.page), "--title", "Page question")["id"]
        self.assertEqual(self.verdict(0, "changes", "rework", rid=rid), 200)
        request = reviewlib.read_json(reviewlib.review_dir(self.vault) / f"{rid}.request.json")
        self.answer_questions(request)
        name = f"{rid}.notes.0.json"
        with hold_reads(name, 10**6):
            index = reviewindex.ReviewIndex(self.vault)
            self.assertNotIn(rid, index.waiting)
            index.update({name})
            self.assertNotIn(rid, index.waiting)
        notes = reviewlib.review_dir(self.vault) / name
        old = notes.stat().st_mtime_ns
        notes.write_text("{}", encoding="utf-8")
        os.utime(notes, ns=(old, old))
        index.sync()
        self.assertIn(rid, index.waiting, "the held file is read at the next look")

    def test_the_index_lists_a_file_that_the_notices_left_out(self):
        """Adversarial where: taking in one notice records the whole folder as
        seen, so a request written before the notice was handled is in no list
        until its own notice arrives."""
        self.serve()
        index = reviewindex.ReviewIndex(self.vault)
        first = self.send(str(self.plan))["id"]
        second = self.send(str(self.spec2))["id"]
        index.update({f"{first}.request.json"})
        index.sync()
        self.assertIn(second, index.waiting)

    def test_the_index_lists_again_a_folder_whose_time_is_younger_than_a_clock_tick(self):
        """Adversarial where: a file written in the same tick as the last change
        leaves the folder's time as it was, so the listing made between the two
        stands for both."""
        self.serve()
        index = reviewindex.ReviewIndex(self.vault)
        now = time.time_ns()
        with mock.patch.object(index, "_stamp", lambda path=None: now):
            index.sync()
            rid = self.send(str(self.plan))["id"]
            index.sync()
        self.assertIn(rid, index.waiting)

    def test_the_index_notices_a_folder_removed_while_its_time_is_unsettled(self):
        """Adversarial where: a folder to be listed again is marked as a missing
        folder is, so the index keeps the reviews of a folder that is gone."""
        self.serve()
        index = reviewindex.ReviewIndex(self.vault)
        now = time.time_ns()
        with mock.patch.object(index, "_stamp", lambda path=None: now):
            rid = self.send(str(self.plan))["id"]
            index.sync()
        self.assertIn(rid, index.waiting)
        with mock.patch.object(index, "_stamp", lambda path=None: None), \
                mock.patch.object(index, "_scan", lambda: {}):
            index.sync()
        self.assertNotIn(rid, index.waiting)

    def test_the_index_does_not_list_again_a_folder_whose_old_time_stands(self):
        """Adversarial where: every look lists the folder, so reading one review
        costs more with each review beside it."""
        self.serve()
        index = reviewindex.ReviewIndex(self.vault)
        old = time.time_ns() - 60 * 10**9
        listings = []
        real = index._scan
        with mock.patch.object(index, "_stamp", lambda path=None: old), \
                mock.patch.object(index, "_scan", lambda: listings.append(1) or real()):
            index.sync()
            index.sync()
        self.assertEqual(len(listings), 1)

    def test_a_closed_review_with_an_open_question_does_not_wait(self):
        """Adversarial where: a review that takes no answer stays listed for
        the question it can no longer receive."""
        self.serve()
        rid = self.send(str(self.page), "--title", "Page question")["id"]
        self.assertEqual(self.verdict(0, "changes", "rework", rid=rid), 200)
        reviewlib.closed_path(reviewlib.review_dir(self.vault) / f"{rid}.request.json").write_bytes(b"")
        self.assertEqual(self.list_waiting(), [])

    def test_a_review_with_no_title_is_named_by_its_first_document(self):
        """Adversarial where: an untitled review is listed with an empty or
        None question."""
        self.serve()
        rid = self.send(str(self.plan))["id"]
        self.assertEqual(self.list_waiting(), [(rid, self.plan.name)])

    def test_a_title_is_one_line(self):
        """Adversarial where: a title with a line break reaches the list as
        two lines."""
        self.serve()
        rid = self.send(str(self.plan), "--title", "first line\nsecond   line")["id"]
        self.assertEqual(self.list_waiting(), [(rid, "first line second line")])


class Served(Waiting):
    def test_a_bar_lists_every_other_waiting_review_through_its_own_go_route(self):
        """Adversarial where: the bar lists itself, lists another review by
        anything but its own token and that review's id, lists them oldest first,
        or carries a local path."""
        a, b, c = self.send_three()
        self.rid = c
        status, _, text = self.bar()
        self.assertEqual(status, 200)
        self.assertEqual(read_links(text), [(f"/r/{c}/{self.token(c)}?go={b}#first-question", "Spec question"),
                                       (f"/r/{c}/{self.token(c)}?go={a}#first-question", "Plan question")])
        self.assertTrue(read_tab_title(text).startswith(f"(3 waiting) {self.vault.resolve().parent.name} - "))
        project = self.vault.resolve().parent
        for local in (str(project), project.as_posix(), str(self.vault), self.vault.as_posix()):
            self.assertNotIn(local, text)

    def test_a_lone_review_lists_nothing_and_its_title_counts_it(self):
        """Adversarial where: the review is listed beside itself, or the tab of
        the only waiting review shows no count."""
        self.start(self.plan)
        text = self.bar()[2]
        self.assertEqual(read_links(text), [])
        self.assertIn('data-count="0"', find_list(text).group(1))
        self.assertIn("hidden", find_list(text).group(1))
        self.assertIn('data-own="1"', find_list(text).group(1))
        self.assertTrue(read_tab_title(text).startswith("(1 waiting) "), read_tab_title(text))

    def test_a_partly_answered_review_counts_itself_in_its_own_title(self):
        """Adversarial where: the first answer drops the review from the count
        while a document still waits."""
        self.start(self.plan, self.spec2)
        self.assertEqual(self.verdict(0, "approved"), 200)
        self.assertTrue(read_tab_title(self.bar()[2]).startswith("(1 waiting) "))

    def test_a_partly_answered_review_is_listed_on_the_other_bars_until_the_last_answer(self):
        """Adversarial where: the service's list drops a review on its first
        answer, or keeps it after its last one."""
        self.serve()
        two = self.send(str(self.plan), str(self.spec2), "--title", "Two documents")["id"]
        self.rid = self.send(str(self.doc), "--title", "Spec question")["id"]
        self.assertEqual(self.verdict(0, "approved", rid=two), 200)
        link = (f"/r/{self.rid}/{self.token(self.rid)}?go={two}#first-question", "Two documents")
        self.assertEqual(read_links(self.bar()[2]), [link])
        self.assertEqual(self.verdict(1, "approved", rid=two), 200)
        self.assertEqual(read_links(self.bar()[2]), [])

    def test_open_questions_keep_an_answered_review_listed_until_they_are_answered(self):
        """Adversarial where: a request for changes drops a review whose page
        still asks a question, or the answered question leaves it listed."""
        self.serve()
        asked = self.send(str(self.page), "--title", "Page question")["id"]
        self.rid = self.send(str(self.plan), "--title", "Plan question")["id"]
        self.assertEqual(self.verdict(0, "changes", "rework", rid=asked), 200)
        self.assertEqual([t for _, t in read_links(self.bar()[2])], ["Page question"])
        self.assertTrue(read_tab_title(self.bar()[2]).startswith("(2 waiting) "))
        self.answer_questions(reviewlib.read_json(reviewlib.review_dir(self.vault) / f"{asked}.request.json"))
        self.assertEqual(read_links(self.bar()[2]), [])
        self.assertTrue(read_tab_title(self.bar()[2]).startswith("(1 waiting) "))

    def test_the_list_follows_the_files_on_the_next_look(self):
        """Adversarial where: the list is built once and a later copy of the bar
        keeps showing a review that was answered, or misses a new one."""
        a, _, c = self.send_three()
        self.rid = c
        self.assertEqual(len(read_links(self.bar()[2])), 2)
        self.assertEqual(self.verdict(0, "approved", rid=a), 200)
        self.assertEqual([t for _, t in read_links(self.bar()[2])], ["Spec question"])
        fresh = self.send(str(self.page), "--title", "Page question")["id"]
        self.assertIn(f"/r/{c}/{self.token(c)}?go={fresh}#first-question", [u for u, _ in read_links(self.bar()[2])])

    def test_a_closed_review_still_lists_the_ones_that_wait(self):
        """Adversarial where: the list is dropped from a finished bar, so a
        human who ends one review forgets the others."""
        a, _, _ = self.send_three()
        self.rid = a
        self.assertEqual(self.verdict(0, "approved"), 200)
        self.route("done", {})
        text = self.bar()[2]
        self.assertIn("data-finished", text)
        self.assertEqual(len(read_links(text)), 2)
        self.assertNotIn("data-own", find_list(text).group(1))
        self.assertTrue(read_tab_title(text).startswith("(2 waiting) "), read_tab_title(text))


class Status(Waiting):
    def read_lines(self):
        code, out, err = self.review("--status")
        self.assertEqual(code, 0, err)
        return out.splitlines()

    def test_each_pending_line_ends_with_the_address_to_open_when_the_service_runs(self):
        """Adversarial where: the address is missing, belongs to another
        review, uses another token, or replaces the file name."""
        a, b, c = self.send_three()
        lines = self.read_lines()
        self.assertEqual(len(lines), 3)
        by_id = {line.split(" ")[1]: line for line in lines}
        self.assertEqual(sorted(by_id), sorted((a, b, c)))
        for rid, line in by_id.items():
            words = line.split(" ")
            self.assertEqual(words[0], "pending")
            found = BAR_ADDRESS.match(words[-1])
            self.assertIsNotNone(found, line)
            self.assertEqual((int(found.group(1)), found.group(2), found.group(3)),
                             (self.service.port, rid, self.token(rid)))

    def test_the_address_follows_the_more_documents_note(self):
        """Adversarial where: the address is put before the `(+n more)` note
        and breaks the line a reader or a script splits."""
        self.serve()
        rid = self.send(str(self.plan), str(self.doc), str(self.spec2), "--title", "Three")["id"]
        line = self.read_lines()[0]
        self.assertTrue(line.startswith(f"pending {rid} {self.rel(self.plan)} (+2 more) http://127.0.0.1:"), line)

    def test_with_no_service_the_line_is_the_plain_one(self):
        """Adversarial where: an address is invented, or the stale serve.json
        of a dead service is trusted."""
        self.serve()
        rid = self.send(str(self.plan))["id"]
        self.service.stop()
        self.assertEqual(self.read_lines(), [f"pending {rid} {self.rel(self.plan)}"])


BAR_PRELUDE = r"""
const LIST = new El({ "class": "waiting-on-you", "data-count": "0", hidden: "" });
LIST.innerHTML = "";
"""


def run_node(replies, start_text=""):
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is not installed")
    harness = NODE_HARNESS.replace("const document = {", BAR_PRELUDE + "\nconst document = {", 1).replace(
        'sel === ".review-state" ? banner : null;',
        'sel === ".review-state" ? banner : sel === ".waiting-on-you" ? LIST : null;',
    ).replace(
        "rounds.push({ fetched: fetched.length,",
        "rounds.push({ list: LIST.innerHTML, hidden: LIST.hidden, count: LIST.getAttribute(\"data-count\"),"
        " title: document.title, fetched: fetched.length,",
    )
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "bar.js").write_text(web_module().BAR_SCRIPT, encoding="utf-8")
        (base / "harness.js").write_text(harness, encoding="utf-8")
        scenario = {"start": "open", "startText": start_text, "replies": replies, "rounds": len(replies) + 1,
                    "finished": False, "doneOff": True}
        (base / "scenario.json").write_text(json.dumps(scenario), encoding="utf-8")
        done = subprocess.run([node, str(base / "harness.js"), str(base / "bar.js"), str(base / "scenario.json")],
                              capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)["rounds"]


class OwnReviewInTheTitle(unittest.TestCase):
    def test_the_title_counts_the_shown_review_beside_the_listed_ones(self):
        """Adversarial where: the waiting review of the page is left out of the
        title, or is added to the count of the list."""
        page = build_bar(waiting=[ONE, TWO], own_waits=True)
        self.assertEqual(read_tab_title(page), "(3 waiting) Approve?")
        self.assertIn('data-count="2"', find_list(page).group(1))
        self.assertIn(">Waiting on you (2)<", page)
        self.assertEqual(read_tab_title(build_bar(own_waits=True)), "(1 waiting) Approve?")


class ScriptFollowsTheList(unittest.TestCase):
    def test_a_polled_copy_rewrites_the_list_the_count_and_the_tab_title(self):
        """Adversarial where: the list is read only from the first copy of the
        page, a copy with entries leaves the list hidden, a later copy with
        none leaves the old entries, or the tab title keeps its first words."""
        replies = [build_bar(waiting=[ONE, TWO]), build_bar(waiting=[ONE]), build_bar(waiting=[])]
        rounds = run_node(replies)
        seen = rounds[:3]
        self.assertEqual([r["count"] for r in seen], ["2", "1", "0"])
        self.assertEqual([r["hidden"] for r in seen], [False, False, True])
        self.assertIn(TWO["url"], seen[0]["list"])
        self.assertIn(ONE["url"], seen[0]["list"])
        self.assertNotIn(TWO["url"], seen[1]["list"])
        self.assertEqual(seen[2]["list"], "")
        self.assertEqual([r["title"] for r in seen], ["(2 waiting) Approve?", "(1 waiting) Approve?", "Approve?"])

    def test_the_list_is_filled_with_the_server_markup_unchanged(self):
        """Adversarial where: the script builds the links from the text and
        drops the escaping of a title."""
        hostile = {"title": "<b>x</b> & y", "url": "/r/x/y"}
        rounds = run_node([build_bar(waiting=[hostile])])
        self.assertIn("&lt;b&gt;x&lt;/b&gt; &amp; y", rounds[0]["list"])
        self.assertNotIn("<b>", rounds[0]["list"])
