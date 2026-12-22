"""Tests for a review that is a page to read: `compass review <record> <page>
--read-only`, the request it writes, the bar and page the browser shows for
it, and the library and service rules that keep it from taking an answer.

Adversarial themes: a command that waits for a verdict nobody can give, a
request written for a surface that cannot show it, a bar or page that still
carries Approve, Needs changes, Finish review, Edit here or the note layer, a
verdict or finish that is accepted and writes a file, a page to read listed as
waiting on the human, a rerun that leaves two live pages, a window that never
closes, and a review without the option that lost its controls.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewindex  # noqa: E402
import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from commands import review as review_command  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.test_review_lean import BAR_HARNESS  # noqa: E402
from tests.test_review_serve import http_request  # noqa: E402
from tests.test_review_web import WebProject  # noqa: E402

TITLE = "Where Compass's tokens went"
SKILL = Path(__file__).resolve().parents[2] / "skills" / "web-review" / "SKILL.md"
NODE = shutil.which("node")
NOT_SHOWN = "not shown: a page to read opens in the browser (compass review --editor web)\n"


def actions(text):
    return re.findall(r'data-action="([a-z-]+)"', text)


class ReadOnlyProject(WebProject):
    """A committed record and page reviewed in the browser."""

    def read(self, *extra):
        """`compass review <record> <page> --read-only`; (code, out, err)."""
        return self.review(str(self.doc), str(self.page), "--read-only", "--title", TITLE, *extra)

    def sent(self, *extra):
        """Send a page to read with the service running; the request."""
        if self.service is None:
            self.serve()
        code, out, err = self.read(*extra)
        self.assertEqual(code, 0, (out, err))
        self.rid = out.split()[1]
        return json.loads(self.request_path(self.rid).read_text(encoding="utf-8"))

    def request_file(self, rid=None):
        return self.request_path(rid or self.rid)

    def build_address(self, rid):
        """The address of the review bar of `rid` on the running service."""
        return f"http://127.0.0.1:{self.service.port}/r/{rid}/{reviewserve.token_for(self.secret(), rid)}"

    def stand_in_for_wait(self):
        waiter = mock.patch.object(review_command, "_wait", side_effect=AssertionError("the command waited"))
        waiter.start()
        self.addCleanup(waiter.stop)


class Request(ReadOnlyProject):
    def test_the_request_holds_read_only_true_and_no_revisable(self):
        """Adversarial where: the flag is written as a string, or `revisable`
        is written beside it, so the page is taken for a review to revise."""
        request = self.sent()
        self.assertIs(request.get("read_only"), True)
        self.assertNotIn("revisable", request)
        self.assertNotIn("revision", request)
        self.assertEqual(request["surface"], "web")
        self.assertEqual(request["title"], TITLE)

    def test_the_command_returns_at_once_with_one_line_and_no_waiting_line(self):
        """Adversarial where: the command waits for a verdict that cannot come,
        prints a `waiting:` hint after the acknowledgement window, or prints
        more than the usual line."""
        self.stand_in_for_wait()
        self.serve()
        code, out, err = self.read()
        self.assertEqual(code, 0, (out, err))
        self.assertEqual(len(out.strip().splitlines()), 1, out)
        self.assertEqual(out, f"requested {out.split()[1]} specs/SPEC-001-x.md {self.build_address(out.split()[1])}\n")
        self.assertNotIn("waiting:", out + err)
        self.assertEqual(self.browser, [self.browser[0]])

    def test_a_service_that_does_not_start_prints_no_address(self):
        """Adversarial where: the line carries an address that nothing answers
        at, or the command fails for want of one."""
        self.stand_ins()
        with mock.patch.object(web, "deliver", lambda context, path: None):
            code, out, err = self.read()
        self.assertEqual(code, 0, (out, err))
        self.assertRegex(out, r"^requested \S+ specs/SPEC-001-x\.md\n$")
        code, out, _ = self.review("--status")
        self.assertRegex(out, r"^reading \S+ specs/SPEC-001-x\.md \(\+1 more\)\n$")

    def test_a_why_line_is_kept_as_for_any_review(self):
        """Adversarial where: `--why` is refused or dropped on a page to read."""
        self.serve()
        code, out, err = self.read("--why", f"{self.doc}=the reading")
        self.assertEqual(code, 0, (out, err))
        request = json.loads(self.request_path(out.split()[1]).read_text(encoding="utf-8"))
        self.assertEqual([f["why"] for f in request["files"]], ["the reading", None])

    def test_a_page_to_read_carries_no_notes_or_changes_of_an_earlier_review(self):
        """Adversarial where: a page to read starts with the notes or the diff
        of an earlier review of the same record."""
        self.serve()
        first = self.send(str(self.doc), str(self.page))
        self.write_notes(first["id"], [], file=self.rel(self.doc))
        request = self.sent()
        names = [p.name for p in reviewlib.review_dir(self.vault).iterdir() if p.name.startswith(request["id"])]
        self.assertEqual(names, [f"{request['id']}.request.json"])


class Refused(ReadOnlyProject):
    def test_another_surface_writes_nothing_and_says_where_a_page_to_read_opens(self):
        """Adversarial where: a page to read goes to an editor that cannot show
        it, or the refusal is a `not configured` line on stdout."""
        self.setting("review_editor: obsidian\nreview_prefers: markdown\n")
        self.configure()
        code, out, err = self.read()
        self.assertEqual((code, out, err), (1, "", NOT_SHOWN))
        self.assertFalse(reviewlib.review_dir(self.vault).exists() and
                         list(reviewlib.review_dir(self.vault).glob("*.request.json")))

    def test_no_surface_at_all_gives_the_same_words(self):
        """Adversarial where: with no surface ready the refusal names the
        missing editor instead of where a page to read opens."""
        self.setting("")
        code, out, err = self.read()
        self.assertEqual((code, out, err), (1, "", NOT_SHOWN))
        self.assertFalse(list(reviewlib.review_dir(self.vault).glob("*.request.json")))

    def test_options_that_wait_or_run_apart_exit_1_with_the_usage_line(self):
        """Adversarial where: `--read-only` is combined with a wait or a
        separate run and one of them is silently dropped."""
        self.serve()
        cases = (["--timeout", "5"], ["--no-wait"], ["--cancel", "x"], ["--serve"], ["--wait", "x"],
                 ["--close", "x"], ["--status"], ["--install"], ["--editor", "web"])
        for extra in cases:
            code, out, err = self.review(str(self.doc), str(self.page), "--read-only", *extra)
            self.assertEqual(code, 1, extra)
            self.assertIn(review_command.USAGE, err, extra)
        self.assertFalse(list(reviewlib.review_dir(self.vault).glob("*.request.json")))

    def test_the_usage_text_and_the_docstring_name_the_option(self):
        """Adversarial where: the option works and is named nowhere."""
        self.assertIn("--read-only", review_command.USAGE)
        self.assertIn("--read-only", review_command.__doc__)
        self.assertIn("read_only", reviewlib.__doc__)


class Bar(ReadOnlyProject):
    def test_the_bar_holds_close_and_the_state_line_and_no_answering_control(self):
        """Adversarial where: the bar of a page to read keeps Approve, Needs
        changes, Finish review, Edit here or a note box."""
        self.sent()
        status, _, bar = self.bar()
        self.assertEqual(status, 200)
        self.assertEqual(actions(bar), ["close"])
        for words in ("Approve this document", "Needs changes", "Finish review", "Edit here", "<textarea",
                      "Open in your Markdown editor", "data-widget-types", "You decide"):
            self.assertNotIn(words, bar)
        self.assertIn('data-state="to_read"', bar)
        self.assertIn("To read: nothing to answer", bar)
        self.assertRegex(bar, r'aria-label="Close"')
        self.assertIn('class="review-title"', bar)
        self.assertIn("Where Compass&#x27;s tokens went", bar)

    def test_the_bar_loads_no_note_layer(self):
        """Adversarial where: the bar script still carries the layer."""
        self.sent()
        _, _, bar = self.bar()
        self.assertNotIn("CompassNotes", bar)
        self.assertNotIn("createWidgetRegistry", bar)

    def test_a_review_without_the_option_still_shows_its_controls(self):
        """Adversarial where: the read-only bar replaces the ordinary one."""
        self.serve()
        request = self.send(str(self.doc), str(self.page), "--title", "Ship it?")
        self.rid = request["id"]
        self.assertIs(request.get("revisable"), True)
        self.assertNotIn("read_only", request)
        _, _, bar = self.bar()
        for action in ("approve", "changes", "done", "edit"):
            self.assertIn(f'data-action="{action}"', bar)
        self.assertNotIn('data-state="to_read"', bar)
        self.assertNotIn('data-action="close"', bar)

    def test_a_closed_page_to_read_shows_the_closed_words_and_close_off(self):
        """Adversarial where: a closed page still offers Close."""
        self.sent()
        reviewlib.closed_path(self.request_file()).write_bytes(b"")
        _, _, bar = self.bar()
        self.assertIn("data-finished", bar)
        self.assertIn('data-state="closed"', bar)
        self.assertRegex(bar, r'<button[^>]*data-action="close"[^>]*\bdisabled\b')


class Page(ReadOnlyProject):
    def served(self):
        status, _, body = http_request(self.service.port, "GET", f"/r/{self.rid}/1/{self.token()}")
        self.assertEqual(status, 200)
        return body.decode("utf-8", "replace")

    def test_the_page_is_served_without_the_note_layer_or_a_way_to_post(self):
        """Adversarial where: the layer, its state block or the host script
        reach the page, so something on it can post notes or wait."""
        self.sent()
        text = self.served()
        for marker in ("compass-notes-state", "CompassNotes", "createWidgetRegistry", "/message", "EventSource"):
            self.assertNotIn(marker, text, marker)
        self.assertIn("CompassCharacter", text)
        self.assertIn("To read: nothing to answer", text)

    def test_the_page_draws_the_character_with_the_words_of_the_state(self):
        """Adversarial where: the boot script never draws the character, or
        draws it with the words of a review that waits on the human."""
        if NODE is None:
            self.skipTest("node is not installed")
        self.sent()
        script = re.findall(r"<script>(.*?)</script>", self.served(), re.DOTALL)[-1]
        program = r"""
const calls = [];
global.window = { CompassCharacter: { create(o) { calls.push({ look: o.look, words: o.words("x") }); } } };
global.document = { body: {} };
new Function("window", "document", process.argv[1])(global.window, global.document);
console.log(JSON.stringify(calls));
"""
        done = subprocess.run([NODE, "-e", program, script], capture_output=True, text=True, encoding="utf-8",
                              timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [{"look": "state_lifecycle_open", "words": "To read: nothing to answer"}])


class Refusals(ReadOnlyProject):
    def test_an_approval_or_a_finish_gets_409_and_writes_no_file(self):
        """Adversarial where: an approval, a request for changes or a finish
        sent to the service is written as an answer or closes the review."""
        self.sent()
        before = self.snapshot()
        self.assertEqual(self.verdict(0, "approved"), 409)
        self.assertEqual(self.verdict(0, "changes", note="no"), 409)
        self.assertEqual(self.route("done", {})[0], 409)
        self.assertEqual(self.route("record", {"document": 0, "text": "x", "base": "0"})[0], 409)
        status, _, _ = http_request(self.service.port, "POST", f"/r/{self.rid}/1/{self.token()}/message",
                                    body={"type": "send", "notes": []})
        self.assertEqual(status, 409)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(reviewlib.closed_path(self.request_file()).exists())

    def test_the_library_refuses_an_answer_and_a_finish(self):
        """Adversarial where: the library writes an answer the service would
        refuse."""
        request = self.sent()
        path = self.request_file()
        with self.assertRaises(reviewlib.AnswerRefused) as caught:
            reviewlib.answer_document(path, request, 0, "approved")
        self.assertEqual(caught.exception.reason, "read_only")
        with self.assertRaises(reviewlib.AnswerRefused) as caught:
            reviewlib.finish(path)
        self.assertEqual(caught.exception.reason, "read_only")
        self.assertEqual(self.snapshot().keys() & {f"{self.rid}.closed"}, set())

    def test_close_writes_the_closed_marker_and_a_second_close_gets_410(self):
        """Adversarial where: Close writes a verdict, writes nothing, or can be
        used on a review that is not a page to read."""
        self.sent()
        status, answer = self.route("close", {})
        self.assertEqual((status, answer), (200, {"type": "closed"}))
        self.assertTrue(reviewlib.closed_path(self.request_file()).exists())
        self.assertEqual([n for n in self.snapshot() if ".verdict" in n], [])
        self.assertEqual(self.route("close", {})[0], 410)

    def test_close_on_an_ordinary_review_gets_409(self):
        """Adversarial where: Close ends a review whose answer is wanted."""
        self.serve()
        self.rid = self.send(str(self.doc), str(self.page))["id"]
        self.assertEqual(self.route("close", {})[0], 409)
        self.assertFalse(reviewlib.closed_path(self.request_file()).exists())


class Lifecycle(ReadOnlyProject):
    def ids(self, *stamps):
        made = iter(f"{stamp}-aaaaaa" for stamp in stamps)
        patcher = mock.patch.object(reviewlib, "new_id", lambda: next(made))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_newer_request_of_the_same_record_closes_the_older_page(self):
        """Adversarial where: running the reading again leaves two live pages."""
        self.ids("20990101T000001", "20990101T000002")
        older = self.sent()
        older_path = self.request_file()
        self.assertFalse(reviewlib.is_closed(older_path, older))
        code, out, _ = self.read()
        self.assertEqual(code, 0)
        newer_path = self.request_path(out.split()[1])
        self.assertTrue(reviewlib.is_closed(older_path, older))
        self.assertEqual(reviewlib.review_state(older_path, older)["parts"]["lifecycle"], "replaced")
        self.assertFalse(reviewlib.is_closed(newer_path, json.loads(newer_path.read_text(encoding="utf-8"))))

    def test_it_closes_revise_seconds_after_its_request_and_not_before(self):
        """Adversarial where: the window counts from an answer that never
        exists, so the page never closes, or it closes at once."""
        request = self.sent()
        path = self.request_file()
        os.utime(path, (1_000_000, 1_000_000))
        self.assertFalse(reviewlib.is_closed(path, request, now=1_000_000 + reviewlib.REVISE_SECONDS - 1))
        self.assertTrue(reviewlib.is_closed(path, request, now=1_000_000 + reviewlib.REVISE_SECONDS))

    def test_the_state_and_every_listing_leave_it_as_nothing_waits(self):
        """Adversarial where: a page to read is listed as waiting on the human,
        pending, or under review, or its status says a verdict is open."""
        request = self.sent()
        code, out, _ = self.review("--status")
        self.assertEqual((code, out),
                         (0, f"reading {self.rid} specs/SPEC-001-x.md (+1 more) {self.build_address(self.rid)}\n"))
        self.assertEqual(reviewlib.pending(self.vault), [])
        self.assertEqual(reviewlib.list_waiting_reviews(self.vault), [])
        self.assertIsNone(reviewlib.under_review(self.vault, self.page))
        code, out, _ = self.review("--status", self.rid)
        self.assertEqual(code, 0, out)
        self.assertIn("verdict: none (to read)", out)
        self.assertNotIn("verdict specs/", out)
        self.assertRegex(out, r"allowed: none")
        code, out, _ = self.review("--status", self.rid, "--json")
        state = json.loads(out)
        self.assertIs(state["read_only"], True)
        self.assertEqual(state["allowed"], [])
        self.assertEqual(state["parts"]["verdict"], [])
        self.assertTrue(all(reason == reviewlib.READ_ONLY_REFUSAL for reason in state["refused"].values()))
        self.assertIn("approve", state["refused"])
        self.assertIn(request["id"], out)

    def test_status_lists_each_open_page_to_read_after_the_waiting_reviews(self):
        """Adversarial where: a closed or replaced page keeps its line, a page
        to read is called pending, or the waiting review loses its line."""
        self.ids("20990101T000001", "20990101T000002", "20990101T000003", "20990101T000004")
        self.serve()
        waiting = self.send(str(self.plan), "--title", "Ship it?")["id"]
        replaced = self.sent()["id"]
        newer = self.read()[1].split()[1]
        code, out, _ = self.review("--status")
        self.assertEqual(code, 0, out)
        self.assertEqual([line.split()[:2] for line in out.splitlines()],
                         [["pending", waiting], ["reading", newer]])
        self.assertNotIn(replaced, out)
        self.assertEqual(out.splitlines()[1].split()[-1], self.build_address(newer))
        self.assertEqual(self.review("--close", newer)[0], 0)
        self.assertEqual([line.split()[0] for line in self.review("--status")[1].splitlines()], ["pending"])

    def test_waiting_on_a_page_to_read_exits_1(self):
        """Adversarial where: `--wait` blocks for ever on a page that nobody
        answers."""
        self.sent()
        code, out, err = self.review("--wait", self.rid, "--timeout", "1")
        self.assertEqual(code, 1)
        self.assertIn("nothing to wait for", err)

    def test_close_by_command_writes_the_marker(self):
        """Adversarial where: `--close` refuses a page to read that no document
        waits on."""
        self.sent()
        code, _, err = self.review("--close", self.rid)
        self.assertEqual(code, 0, err)
        self.assertTrue(reviewlib.closed_path(self.request_file()).exists())


class BesideReviewsThatAskForAnAnswer(ReadOnlyProject):
    def ids(self, *stamps):
        made = iter(f"{stamp}-aaaaaa" for stamp in stamps)
        patcher = mock.patch.object(reviewlib, "new_id", lambda: next(made))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_page_to_read_of_a_waiting_record_leaves_that_review_waiting(self):
        """Adversarial where: sending a page to read withdraws the review whose
        answer a person still owes."""
        self.serve()
        waiting = self.send(str(self.doc), str(self.page), "--title", "Ship it?")
        self.rid = waiting["id"]
        code, out, _ = self.read()
        self.assertEqual(code, 0, out)
        path = self.request_path(waiting["id"])
        self.assertTrue(path.exists())
        self.assertEqual([r["id"] for r in reviewlib.pending(self.vault)], [waiting["id"]])
        self.assertFalse(reviewlib.is_closed(path, waiting))

    def test_a_page_to_read_is_not_the_next_version_of_a_review_that_asked_for_changes(self):
        """Adversarial where: an older review that asked for changes offers a
        page to read as its next version."""
        self.ids("20990101T000001", "20990101T000002")
        self.serve()
        asked = self.send(str(self.doc), str(self.page), "--title", "Ship it?")
        path = self.request_path(asked["id"])
        reviewlib.answer_document(path, asked, 0, "changes", "narrow it")
        self.assertEqual(reviewlib.next_version(path, asked), {"id": None})
        self.read()
        self.assertEqual(reviewlib.next_version(path, asked), {"id": None})
        self.assertFalse(reviewlib.is_closed(path, asked))

    def test_a_page_to_read_takes_no_tab_of_a_review_that_waits_for_an_answer_or_a_next_version(self):
        """Adversarial where: the tab a person is answering in, or waits in for
        the next version, moves to a page that asks nothing."""
        self.ids("20990101T000001", "20990101T000002", "20990101T000003")
        self.serve()
        asked = self.send(str(self.doc), str(self.page), "--title", "Ship it?")
        path = self.request_path(asked["id"])
        documents = set(reviewlib.request_files(asked))
        older = self.sent()
        self.assertFalse(self.service.leaves_for(asked["id"], documents, True))
        self.assertTrue(self.service.leaves_for(older["id"], documents, True))
        reviewlib.answer_document(path, asked, 0, "changes", "narrow it")
        reviewlib.closed_path(path).write_bytes(b"")
        self.assertFalse(self.service.leaves_for(asked["id"], documents, True))
        self.assertTrue(self.service.leaves_for(asked["id"], documents))

    def test_a_finished_review_with_nothing_to_come_gives_its_tab_to_a_page_to_read(self):
        """Adversarial where: the rule that spares a waiting tab also strands a
        finished one, so a second tab opens for every reading."""
        self.serve()
        asked = self.send(str(self.doc), str(self.page), "--title", "Ship it?")
        reviewlib.closed_path(self.request_path(asked["id"])).write_bytes(b"")
        self.assertTrue(self.service.leaves_for(asked["id"], set(), True))

    def test_the_next_review_shows_the_changes_since_the_last_one_that_asked(self):
        """Adversarial where: the commit of a page to read becomes the base of
        the next diff, and what changed before it is lost from the review."""
        self.ids("20990101T000001", "20990101T000002", "20990101T000003")
        self.serve()
        first = self.send(str(self.doc), str(self.page), "--title", "Ship it?")
        reviewlib.answer_document(self.request_path(first["id"]), first, 0, "approved")
        self.doc.write_text(self.doc.read_text(encoding="utf-8") + "added before the reading\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")
        self.sent()
        later = self.send(str(self.doc), str(self.page), "--title", "Again")
        record = reviewlib.changes_path(self.request_path(later["id"]))
        self.assertIn("added before the reading", record.read_text(encoding="utf-8"))

    def test_a_review_after_a_page_to_read_is_not_marked_a_revision_of_it(self):
        """Adversarial where: a review is marked as a revision of a page that
        asked nothing, so its page opens with a box about changes since."""
        self.ids("20990101T000001", "20990101T000002")
        self.sent()
        later = self.send(str(self.doc), str(self.page), "--title", "Again")
        self.assertNotIn("revision", later)


class ServiceList(ReadOnlyProject):
    def index(self):
        index = reviewindex.ReviewIndex(self.vault, lazy=True)
        index.finish()
        return index

    def test_the_index_holds_it_open_until_its_age_and_lists_it_as_nothing_waits(self):
        """Adversarial where: a page to read has no answer file, so the index
        takes it for an unanswered review that waits on the human."""
        self.sent()
        index = self.index()
        self.assertNotIn(self.rid, index.waiting)
        self.assertIn(self.rid, index.open)
        self.assertEqual(index.ends[self.rid], self.request_file().stat().st_mtime + reviewlib.REVISE_SECONDS)
        os.utime(self.request_file(), (1_000_000, 1_000_000))
        aged = self.index()
        self.assertNotIn(self.rid, aged.open)
        self.assertNotIn(self.rid, aged.waiting)

    def test_the_index_ends_the_older_page_when_a_newer_one_arrives(self):
        """Adversarial where: the index judges only the new file, so the older
        page stays open in the service."""
        made = iter(("20990101T000001-aaaaaa", "20990101T000002-aaaaaa"))
        patcher = mock.patch.object(reviewlib, "new_id", lambda: next(made))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sent()
        index = self.index()
        newer = self.read()[1].split()[1]
        index.update([f"{newer}.request.json"])
        self.assertNotIn(self.rid, index.open)
        self.assertIn(newer, index.open)

    def test_the_served_bars_list_the_asking_review_and_never_the_page_to_read(self):
        """Adversarial where: a bar of the service names a page to read under
        "Waiting on you", or the page to read carries no mark to be pushed to."""
        self.serve()
        asking = self.send(str(self.doc), str(self.page), "--title", "Ship it?")["id"]
        self.sent()
        _, _, other = self.bar(rid=asking)
        self.assertIn('<nav class="waiting-on-you" data-count="0"', other)
        _, _, own = self.bar()
        nav = re.search(r'<nav class="waiting-on-you"[^>]*>', own).group(0)
        self.assertIn('data-count="1"', nav)
        self.assertRegex(nav, r'data-seen="\d+" data-at="[0-9a-f]{16}"')
        self.assertIn(f'?go={asking}#first-question"', own)


@unittest.skipUnless(NODE, "node is needed to run the page scripts")
class PushedBar(unittest.TestCase):
    def test_it_reads_the_bar_only_on_the_services_word_and_patches_the_list(self):
        """Adversarial where: the bar of a page to read reads itself on a
        timer, or has no hook for the news the service sends."""
        add = {"reset": False, "add": [["b", "Beta"], ["a", "Alpha"]], "remove": []}
        config = {"script": "window.addEventListener = function () {};\n" + web.READ_ONLY_BAR_SCRIPT,
                  "steps": [{"run": 6}, {"waiting": add}, {"changed": True}], "hidden": False, "pushed": True}
        done = subprocess.run([NODE, "-e", BAR_HARNESS], input=json.dumps(config), capture_output=True, text=True,
                              encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        quiet, added, told = json.loads(done.stdout)
        self.assertEqual((quiet["fetches"], quiet["scheduled"]), (0, 0))
        self.assertEqual((added["links"], added["fetches"]),
                         ([["/r/abc/tok?go=b#first-question", "Beta"], ["/r/abc/tok?go=a#first-question", "Alpha"]], 0))
        self.assertEqual(added["title"], "(2 waiting) Review")
        self.assertEqual((told["fetches"], told["scheduled"]), (1, 0))


class Skill(unittest.TestCase):
    def test_the_skill_says_a_page_with_nothing_to_decide_goes_with_read_only(self):
        """Adversarial where: the agent is never told when to use the option."""
        text = SKILL.read_text(encoding="utf-8")
        self.assertIn("--read-only", text)
        paragraph = next(p for p in text.split("\n\n") if "--read-only" in p)
        self.assertIn("You decide", paragraph)
        self.assertRegex(paragraph, r"wait")


if __name__ == "__main__":
    unittest.main()
