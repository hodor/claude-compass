"""Tests for the answers a review page collects on every question card and every
marked guess, and the block a send and a verdict hand to Compass.

The interface these tests hold the builder to.

    Card list: a card of part `question` may carry `choices`, a list of one-word
    strings. `compass deck build` draws, for each question card and each marked
    guess, one answer: a `fieldset` carrying `data-answer-id="<id>"` that holds
    one group of radio inputs (one shared `name`, a `value` and a visible label
    each) and one named `textarea`. A question card without `choices` offers
    Yes, No and Not sure; a guess offers Right, Wrong and Not sure. A question's
    answer id is its card id; a guess's answer id is `<card-id>.g<k>`, `k`
    counting from 1 among the marked guesses of that card in the order they
    appear. `compass deck check` fails a question card or a guess whose answer
    has no field with an accessible name.

    Message of the layer: `{"type": "answer", "id", "choice", "text"}`; `choice`
    is a one-word string or null when none is chosen, `text` a string (empty when
    nothing is typed). It carries the whole answer each time, and an optional
    integer `rev` that the host answers with `{"type": "saved", "rev"}` once the
    file is written and read back. The note service (`/message`) and the Obsidian
    add-on write it into the notes file of the document the page is, under
    `answers`, keyed by id: `{"choice", "text", "about", "at"}`. `about` is a
    string holding the words of the question or guess answered, `at` an ISO
    time. A write of notes, a draft or a send leaves `answers` as it is. The
    state block the service puts on a served page, and the state the add-on puts
    in its frame, carry the file's answers as `saved.answers`.

    What a send hands on: after its `sent` line and the `note` lines, one block.
    First line `answers <review-id> send <n>: <K> changed of <M>`, `M` being the
    answers the notes file holds and `K` those that changed since the previous
    send (all of them at the first send). Then one line per changed answer,
    `<id> <choice> <text>`: `choice` one word or `-` when none is chosen, `text`
    the answer's text as a JSON string. The lines follow page order: slide, then
    card, then guess (the question's own answer before its guesses). A send with
    no changed answer prints no block. A verdict prints the same block with every
    answer held, its first line beginning `answers <review-id> ` and ending
    `of <M>`. Changed-since is kept in the notes file (a `sent_answers`
    snapshot of what the last handed-on send printed), so these tests only
    observe it through two sends.

    Size: each line is at most 64 bytes longer than the answer's own JSON text
    (measured with ASCII escapes, `ensure_ascii=True`), plus the first line.

Adversarial themes: an answer line split by a line break or ended by a quote in
the text; an id or choice in the wrong place of the line; 30 answers coming back
in id order or arrival order instead of page order; an answer sent again though
unchanged, or a changed one left out, or an empty block printed; a repost of an
identical answer counted as a change; an answer write that drops the notes, the
draft or the other answers; a block that outgrows the answers it carries; a
verdict that prints only what changed; a guess id that follows list position and
changes when cards are inserted before it; a message of the wrong shape written
into the file.

Every send goes through the real service in this process and every wait through
the real `compass review --wait`; the page is built by the real launcher.
"""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_deck_build import (  # noqa: E402
    build,
    clone_card,
    create_project,
    load_cards,
    pick_card,
    read_html,
)
from tests.test_review_notes import NotesProject, make_message, make_note  # noqa: E402
from tests.test_review_serve import PAGE_INDEX, PAGE_REL, ServeProject  # noqa: E402

SKILL = Path(__file__).resolve().parents[2] / "skills" / "web-review" / "SKILL.md"
CHOICE_WORDS = ("yes", "no", "right", "wrong")
OVERHEAD = 64

# Page order of the 30 answers of the built page: the overview's two guesses,
# 13 questions, the finding (no answer), a question that holds two guesses, then
# 12 questions. Ids sort differently as text (`q1`, `q10`, `q11`, ...).
EXPECTED_IDS = (
    ["c-overview.g1", "c-overview.g2"]
    + ["q%d" % n for n in range(1, 14)]
    + ["q14", "q14.g1", "q14.g2"]
    + ["q%d" % n for n in range(15, 27)]
)


def typed_text(n):
    """200 characters holding a line break, a quote and non-ASCII letters."""
    head = 'Answer %d says "yes".\nSecond line: na\u00efve caf\u00e9, Zo\u00eb, \u65e5\u672c\u8a9e.' % n
    return head + "x" * (200 - len(head))


def choice_of(n):
    return None if n % 5 == 0 else CHOICE_WORDS[n % len(CHOICE_WORDS)]


def make_cards():
    doc = load_cards()
    base = pick_card(doc, "c-question")

    def question(n):
        card = clone_card(base, str(n), "q%d" % n)
        if n % 3 == 0:
            card["choices"] = ["Flat", "Nested", "Neither"]
        if n == 14:
            card["ask_guesses"] = "yes"
            card["text"] = card["text"] + [
                "The first run read 400 files. [guess: the cache was warm]",
                "The second run read them again. [guess: no restart between runs]",
            ]
        return card

    cards = [pick_card(doc, "c-overview")]
    cards += [question(n) for n in range(1, 14)]
    cards.append(pick_card(doc, "c-finding"))
    cards += [question(n) for n in range(14, 27)]
    cards += [pick_card(doc, "c-idea"), pick_card(doc, "c-sources")]
    doc["cards"] = cards
    return doc


_PAGE = []


def built_page():
    if not _PAGE:
        base = tempfile.mkdtemp()
        project = create_project(base)
        held = os.environ.get("COMPASS_DECK_CARD_LIMIT")
        os.environ["COMPASS_DECK_CARD_LIMIT"] = "100"
        try:
            run = build(project, make_cards())
        finally:
            if held is None:
                os.environ.pop("COMPASS_DECK_CARD_LIMIT", None)
            else:
                os.environ["COMPASS_DECK_CARD_LIMIT"] = held
        if run.code != 0:
            shutil.rmtree(base, ignore_errors=True)
            raise AssertionError("the page of 26 question cards did not build: " + run.out)
        _PAGE.append(read_html(project).encode("utf-8"))
        shutil.rmtree(base, ignore_errors=True)
    return _PAGE[0]


def answer_message(answer_id, choice, text, **extra):
    return {"type": "answer", "id": answer_id, "choice": choice, "text": text, **extra}


def parse_line(line):
    answer_id, choice, rest = line.split(" ", 2)
    return answer_id, choice, json.loads(rest)


class AnswerProject(ServeProject):
    """A review of a record and the page built from 26 question cards."""

    def setUp(self):
        NotesProject.setUp(self)
        self.page = self.vault / "specs" / "SPEC-001-x.html"
        self.page.write_bytes(built_page())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "page")
        self.rid = self.send(str(self.doc), str(self.page))["id"]
        self.serve_json = reviewlib.review_dir(self.vault) / "serve.json"
        self.addCleanup(self.stop_command_line_service)
        self.sends = 0

    def put_answers(self, service, numbers, **by_number):
        """Post the answers of the questions `q<n>` (ids `by_number` can swap)."""
        for n in numbers:
            status, _, answer = self.post(service, answer_message("q%d" % n, choice_of(n), typed_text(n)))
            self.assertEqual(status, 200, (n, answer))

    def put_all(self, service):
        """All 30 answers, posted in the reverse of page order."""
        posts = [("q%d" % n, choice_of(n), typed_text(n)) for n in range(1, 27)]
        posts += [("c-overview.g1", "right", typed_text(101)), ("c-overview.g2", None, typed_text(102)),
                  ("q14.g1", "wrong", typed_text(103)), ("q14.g2", "right", typed_text(104))]
        for answer_id, choice, text in reversed(posts):
            status, _, answer = self.post(service, answer_message(answer_id, choice, text))
            self.assertEqual(status, 200, (answer_id, answer))
        return {answer_id: (choice, text) for answer_id, choice, text in posts}

    def post_send(self, service, notes=()):
        self.sends += 1
        status, _, _ = self.post(service, {"type": "send", "n": self.sends, "at": "2026-01-02T10:00:00+00:00",
                                           "notes": list(notes)})
        self.assertEqual(status, 200)

    def wait_out(self):
        code, out, err = self.wait_for(self.rid)
        self.assertEqual(code, 0, (out, err))
        return out

    def block(self, out):
        """`(first line, [answer lines])` of the one block in `out`, with every
        line after the first and before the end of the output an answer line."""
        lines = out.splitlines()
        starts = [i for i, line in enumerate(lines) if line.startswith("answers ")]
        self.assertEqual(len(starts), 1, out)
        rest = lines[starts[0] + 1:]
        return lines[starts[0]], rest


class Collecting(AnswerProject):
    def test_an_answer_message_is_stored_by_id_with_its_words_and_survives_other_writes_and_a_reload(self):
        """Adversarial where: the answer lands in the draft or the notes, a later
        answer for another id replaces the first, a notes or draft write or a reload
        drops the stored answers, `about` is empty or `at` is no time, or the answer
        is called saved before the file holds it."""
        service = self.serve()
        self.get_page(service)
        status, _, saved = self.post(service, answer_message("c-overview.g1", "wrong", "the 4\n\"idle\" disk \u00e9", rev=3))
        self.assertEqual((status, saved["type"], saved["rev"]), (200, "saved", 3))
        stored = self.notes_body()["answers"]["c-overview.g1"]
        self.assertEqual((stored["choice"], stored["text"]), ("wrong", "the 4\n\"idle\" disk \u00e9"))
        self.assertIn("disk was idle", stored["about"])
        datetime.fromisoformat(stored["at"])
        self.post(service, answer_message("q3", "yes", "second"))
        self.post(service, answer_message("c-overview.g1", None, "replaced"))
        note = make_note("n1", messages=[make_message("human", "a note", 1)])
        self.post(service, {"type": "notes", "rev": 1, "notes": [note]})
        self.post(service, {"type": "draft", "note": "n1", "text": "half typed"})
        answers = self.notes_body()["answers"]
        self.assertEqual(sorted(answers), ["c-overview.g1", "q3"])
        self.assertEqual((answers["c-overview.g1"]["choice"], answers["c-overview.g1"]["text"]), (None, "replaced"))
        self.assertEqual(answers["q3"]["text"], "second")
        state = self.page_state(self.get_page(service)[2])
        self.assertEqual(state["saved"]["answers"]["q3"]["choice"], "yes")
        self.assertEqual(state["saved"]["answers"]["c-overview.g1"]["text"], "replaced")

    def test_an_answer_message_of_the_wrong_shape_is_refused_and_writes_nothing(self):
        """Adversarial where: a text that is a number, a choice that is a list or
        a missing id is stored as given (one bad field among good ones), so the
        notes file holds a value the block cannot print."""
        service = self.serve()
        self.post(service, answer_message("q1", "yes", "kept"))
        before = self.notes_body()["answers"]
        rows = {
            "text is a number": answer_message("q2", "yes", 7),
            "choice is a list": answer_message("q2", ["yes"], "words"),
            "no id": {"type": "answer", "choice": "yes", "text": "words"},
            "id is a number": answer_message(5, "yes", "words"),
        }
        for name, message in rows.items():
            with self.subTest(name):
                status, _, _ = self.post(service, message)
                self.assertGreaterEqual(status, 400)
                self.assertLess(status, 500)
                self.assertEqual(self.notes_body()["answers"], before)


class Sending(AnswerProject):
    def test_thirty_answers_come_as_one_block_of_31_lines_in_page_order_with_every_text_whole(self):
        """Adversarial where: the block lists ids in arrival or alphabetical order,
        a line break or quote in a text splits or ends its line, a non-ASCII letter
        is lost, a text is cut at 200 characters, a missing choice is not `-`, a
        guess is not between its card and the next, or a line outgrows its text by
        more than 64 bytes."""
        service = self.serve()
        held = self.put_all(service)
        self.post_send(service)
        out = self.wait_out()
        first, rest = self.block(out)
        self.assertEqual(first, f"answers {self.rid} send 1: 30 changed of 30")
        self.assertEqual(len(rest), 30, out)
        parsed = [parse_line(line) for line in rest]
        self.assertEqual([p[0] for p in parsed], EXPECTED_IDS)
        for answer_id, choice, text in parsed:
            expected_choice, expected_text = held[answer_id]
            self.assertEqual(text, expected_text, answer_id)
            self.assertEqual(choice, expected_choice if expected_choice else "-", answer_id)
            self.assertNotRegex(choice, r"\s")
        for line, (answer_id, _, text) in zip(rest, parsed):
            own = len(json.dumps(text).encode("utf-8"))
            self.assertLessEqual(len(line.encode("utf-8")), own + OVERHEAD, line[:60])
        block_bytes = sum(len(line.encode("utf-8")) + 1 for line in [first] + rest)
        limit = sum(len(json.dumps(p[2]).encode("utf-8")) for p in parsed) + OVERHEAD * 30 + len(first) + 1
        self.assertLessEqual(block_bytes, limit)

    def test_a_second_send_hands_on_only_the_answers_changed_since_the_first_and_none_changed_prints_no_block(self):
        """Adversarial where: an answer is sent again though unchanged, a repost of
        the identical answer counts as a change, a change of the choice alone or of
        the text alone is missed, a choice-only answer loses its empty text, or a send
        with nothing changed prints an empty block."""
        service = self.serve()
        self.put_all(service)
        self.post_send(service)
        self.wait_out()
        with self.subTest("one changed text among reposted unchanged answers"):
            self.post(service, answer_message("q3", choice_of(3), typed_text(3)))
            self.post(service, answer_message("q7", choice_of(7), "new words for seven"))
            self.post_send(service)
            first, rest = self.block(self.wait_out())
            self.assertEqual(first, f"answers {self.rid} send 2: 1 changed of 30")
            self.assertEqual([parse_line(r) for r in rest], [("q7", choice_of(7), "new words for seven")])
        with self.subTest("a change of the choice alone, the text left empty"):
            self.post(service, answer_message("q9", "no", ""))
            self.post_send(service)
            first, rest = self.block(self.wait_out())
            self.assertEqual(first, f"answers {self.rid} send 3: 1 changed of 30")
            self.assertEqual([parse_line(r) for r in rest], [("q9", "no", "")])
        with self.subTest("nothing changed"):
            self.post(service, answer_message("q9", "no", ""))
            self.post_send(service)
            out = self.wait_out()
            self.assertEqual([line for line in out.splitlines() if line.startswith("answers ")], [], out)
            self.assertIn(f"sent {self.rid} 4:", out)

    def test_the_block_follows_the_note_lines_of_the_send(self):
        """Adversarial where: the answers are printed before the sent line or among
        the note lines, so a reader taking the lines after `sent` as notes meets an
        answer line, or the notes of the send are lost when answers come with them."""
        service = self.serve()
        note = make_note("n1", messages=[make_message("human", "please rework this", 1)])
        self.post(service, {"type": "notes", "rev": 1, "notes": [note]})
        self.post(service, answer_message("q2", "yes", "two"))
        self.post(service, answer_message("c-overview.g1", "right", "one"))
        self.post_send(service, ["n1"])
        out = self.wait_out()
        lines = out.splitlines()
        sent = next(i for i, line in enumerate(lines) if line.startswith("sent "))
        note_at = next(i for i, line in enumerate(lines) if line.startswith("note n1"))
        first_at = next(i for i, line in enumerate(lines) if line.startswith("answers "))
        self.assertLess(sent, note_at)
        self.assertLess(note_at, first_at)
        self.assertIn("please rework this", "\n".join(lines[note_at:first_at]))
        self.assertEqual(lines[first_at], f"answers {self.rid} send 1: 2 changed of 2")
        self.assertEqual([parse_line(r)[0] for r in lines[first_at + 1:]], ["c-overview.g1", "q2"])

    def test_a_verdict_prints_every_answer_though_all_were_sent_before(self):
        """Adversarial where: the verdict prints only what changed since the last
        send (nothing here), or leaves the block out, so the agent that acts on the
        verdict never sees the answers it was already given."""
        service = self.serve()
        held = self.put_all(service)
        self.post_send(service)
        self.wait_out()
        request = json.loads(self.request_path(self.rid).read_text(encoding="utf-8"))
        names = reviewlib.request_files(request)
        verdict = {"id": self.rid, "file": request["file"], "verdict": "approved", "notes": "", "at": "t",
                   "files": [{"file": name, "read": True, "note": "", "verdict": "approved"} for name in names]}
        reviewlib.verdict_path(self.request_path(self.rid)).write_text(json.dumps(verdict), encoding="utf-8")
        out = self.wait_out()
        first, rest = self.block(out)
        self.assertTrue(first.startswith(f"answers {self.rid} "), first)
        self.assertTrue(first.endswith("of 30"), first)
        self.assertEqual([parse_line(r)[0] for r in rest[:30]], EXPECTED_IDS)
        for answer_id, _, text in [parse_line(r) for r in rest[:30]]:
            self.assertEqual(text, held[answer_id][1], answer_id)


class Documents(unittest.TestCase):
    def test_the_skill_names_choices_and_the_first_line_of_the_block_and_reviewlib_documents_the_block(self):
        """Adversarial where: the agent is never told that a question card lists
        `choices`, or how to read the block (its first line, one line per id, the
        text as JSON), or the reviewlib docstring says nothing of `answers`."""
        skill = SKILL.read_text(encoding="utf-8")
        held = {
            "the skill names choices": skill.count("choices"),
            "the skill states the first line": skill.count("answers <review-id> send <n>: <K> changed of <M>"),
            "the skill says JSON string": len(re.findall(r"(?i)JSON string", skill)),
            "reviewlib documents answers": reviewlib.__doc__.count("answers"),
            "reviewlib documents the first line": reviewlib.__doc__.count("changed of"),
        }
        for what, count in held.items():
            with self.subTest(what):
                self.assertGreaterEqual(count, 1, what)


if __name__ == "__main__":
    unittest.main()
