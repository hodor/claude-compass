"""The context records `build_contexts.py` recovers for notes.

A fixture review folder and a temporary git repository stand in for the real
ones; every document, question and note in them is invented. Adversarial
themes: a context found in the wrong document, a field marked found when it came
from a guess or from the working tree, an old `.compass/`-relative path or a
missing commit that crashes the lookup or invents text, a note with no
per-document verdict, two notes with the same words that share one verdict, and
a record that is missing a field the page and the prompts read.
"""

import json
import os
import subprocess
import sys

import pytest

from note_kind_helpers import NOTE_KIND_DIR, load_with_siblings

FIELDS = ("asked", "about", "passage", "after")
LEVELS = {"found", "partly", "not found"}
PAGE = ".compass/research/choices/CHOICES-x.md"
PAGES = {"choices-research": PAGE}
REQUEST_AT = "2026-02-01T00:00:00.000Z"

PLAN_AT_REQUEST = """---
title: "Alpha plan"
summary: "an invented plan about widgets"
---

# Alpha plan

> You decide: approve the widget budget.

Second paragraph about gadgets.
"""

PLAN_NOW = PLAN_AT_REQUEST.replace("an invented plan about widgets", "a rewritten plan about widgets")

SPEC = """---
title: Beta spec
---

# Beta spec

Body.
"""

PAGE_FIRST = """---
title: "Choices: invented ideas"
summary: "one screen of invented ideas to tick"
---

> [!IMPORTANT]
> You decide: untick what you do not want, then approve.

## 1 First group

- [x] Ship widgets weekly.
- [x] Paint gadgets blue.

## 2 Second group

Pick one.

- [ ] Retire gadgets.
"""

PAGE_ANSWERED = (
    PAGE_FIRST.replace(
        "- [x] Ship widgets weekly.", '- [ ] Ship widgets weekly.\n  - Your note: "keep it monthly"'
    ).replace("Pick one.", 'Your note on this section: "needs a study"\n\nPick one.')
)

ISSUE = """author:\tsomeone
status:\tnone
--
Opening line of the first comment.

A paragraph about pins.

Also seen: a pin saying "invented decision text" was placed.
--
author:\tsomeone
--
Opening line of the second comment.
"""


def git(repo, *args, when=None):
    env = dict(os.environ)
    if when:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = f"{when}T12:00:00 +0000"
    done = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", env=env
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def commit(repo, files, subject, when):
    for path, text in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        git(repo, "add", path)
    git(repo, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-m", subject, when=when)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def world(tmp_path):
    """A repository with a plan, a spec and a choice page in history, and an empty review folder."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    shas = {}
    shas["plan"] = commit(repo, {".compass/plans/PLAN-001-alpha.md": PLAN_AT_REQUEST,
                                 ".compass/specs/SPEC-002-beta.md": SPEC}, "Add alpha", "2026-01-01")
    shas["page"] = commit(repo, {PAGE: PAGE_FIRST}, "Add the choice page", "2026-01-02")
    commit(repo, {".compass/plans/PLAN-001-alpha.md": PLAN_AT_REQUEST + "\nearly\n"}, "Early tweak", "2026-01-09")
    shas["answered"] = commit(repo, {PAGE: PAGE_ANSWERED}, "Record the answers", "2026-01-10")
    commit(repo, {".compass/plans/PLAN-001-alpha.md": PLAN_NOW}, "Rewrite the alpha plan", "2026-03-01")
    commit(repo, {".compass/plans/PLAN-001-alpha.md": PLAN_NOW + "\nlater\n"}, "Touch alpha again", "2026-04-01")
    review = tmp_path / "review"
    review.mkdir()
    return {"repo": repo, "review": review, "sha": shas}


def write_review(world, rid, request, verdict, partial=None):
    request = {"id": rid, "surface": "obsidian", **request}
    (world["review"] / f"{rid}.request.json").write_text(json.dumps(request), encoding="utf-8")
    name = f"{rid}.verdict.json" if partial is None else f"{rid}.verdict.{partial}.json"
    verdict = {"id": rid, "verdict": "changes", "comments": [], "edited": [], "at": REQUEST_AT, **verdict}
    (world["review"] / name).write_text(json.dumps(verdict), encoding="utf-8")


def contexts_of(world, notes, issue=""):
    module = load_with_siblings("build_contexts")
    return module.build_contexts(notes, world["review"], world["repo"], issue, PAGES)


def note(rid, text, src="verdict", doc="", n=1):
    return {"src": src, "id": rid, "doc": doc, "text": text, "n": n}


def test_a_gate_note_gets_its_question_its_document_and_what_the_repository_did_next(world):
    """Adversarial where: an old `.compass/`-relative path finds no document, the
    document is read from the working tree instead of the request's commit, or
    the next change is one made before the verdict or the second after it."""
    write_review(world, "r1", {"file": "plans/PLAN-001-alpha.md", "title": "Approve alpha?",
                               "commit": world["sha"]["plan"]}, {"notes": "too vague"})
    _, contexts = contexts_of(world, [note("r1", "too vague")])
    record = contexts["r1"]
    assert record["asked"] == "Approve alpha?"
    assert record["about_title"] == "Alpha plan"
    assert record["about"] == "an invented plan about widgets"
    assert record["after"] == 'The next change to this document in the project history: "Rewrite the alpha plan".'
    assert record["confidence"] == {"asked": "found", "about": "found", "passage": "not found", "after": "found"}
    assert record["passage"] == ""


def test_a_missing_commit_reads_the_working_tree_and_says_partly(world):
    """Adversarial where: a request naming a commit that is gone crashes the
    lookup, is marked found, or leaves the document unread."""
    write_review(world, "r2", {"file": "plans/PLAN-001-alpha.md", "title": "Approve alpha?",
                               "commit": "0" * 40}, {"notes": "too vague"})
    write_review(world, "r3", {"file": "plans/PLAN-001-alpha.md", "title": "Approve alpha?"},
                 {"notes": "too vague too"})
    _, contexts = contexts_of(world, [note("r2", "too vague"), note("r3", "too vague too", n=2)])
    for rid in ("r2", "r3"):
        assert contexts[rid]["about"] == "a rewritten plan about widgets"
        assert contexts[rid]["confidence"]["about"] == "partly"
        assert contexts[rid]["confidence"]["asked"] == "found"


def test_a_document_that_is_gone_everywhere_says_not_found_and_invents_nothing(world):
    """Adversarial where: a document in no commit and no working tree gets a
    made-up title or sentence, or the lookup raises."""
    write_review(world, "r4", {"file": "plans/PLAN-404-gone.md", "title": "Approve the gone plan?"},
                 {"notes": "where is it"})
    _, contexts = contexts_of(world, [note("r4", "where is it")])
    record = contexts["r4"]
    assert (record["about_title"], record["about"], record["after"]) == ("", "", "")
    assert record["confidence"]["about"] == "not found"
    assert record["asked"] == "Approve the gone plan?"


def test_a_document_found_only_by_its_file_name_after_a_move_is_partly_known(world):
    """Adversarial where: a document that moved folders is reported not found, or
    reported found although the path in the request no longer exists."""
    write_review(world, "r5", {"file": "plans/old-folder/PLAN-001-alpha.md", "title": "Approve alpha?",
                               "commit": "0" * 40}, {"notes": "moved"})
    _, contexts = contexts_of(world, [note("r5", "moved")])
    assert contexts["r5"]["about_title"] == "Alpha plan"
    assert contexts["r5"]["confidence"]["about"] == "partly"


def test_a_document_with_no_summary_gives_its_title_and_heading_alone_with_partly(world):
    """Adversarial where: a missing summary is filled with a guess, or the title is lost with it."""
    write_review(world, "r6", {"file": "specs/SPEC-002-beta.md", "title": "Approve beta?",
                               "commit": world["sha"]["plan"]}, {"notes": "hm"})
    _, contexts = contexts_of(world, [note("r6", "hm")])
    assert contexts["r6"]["about_title"] == "Beta spec"
    assert contexts["r6"]["about"] == ""
    assert contexts["r6"]["confidence"]["about"] == "partly"


def test_a_line_number_in_a_request_gives_that_line_as_a_passage_marked_partly(world):
    """Adversarial where: the quote marker stays in the passage, a line past the
    end of the document yields text, or the passage is marked found."""
    write_review(world, "r7", {"file": "plans/PLAN-001-alpha.md", "title": "Approve alpha?",
                               "files": [{"file": "plans/PLAN-001-alpha.md", "why": "8"}],
                               "commit": world["sha"]["plan"]}, {"notes": "no"})
    write_review(world, "r8", {"file": "plans/PLAN-001-alpha.md", "title": "Approve alpha?",
                               "files": [{"file": "plans/PLAN-001-alpha.md", "why": "999"}],
                               "commit": world["sha"]["plan"]}, {"notes": "no again"})
    _, contexts = contexts_of(world, [note("r7", "no"), note("r8", "no again", n=2)])
    assert contexts["r7"]["passage"] == "You decide: approve the widget budget."
    assert contexts["r7"]["confidence"]["passage"] == "partly"
    assert contexts["r8"]["passage"] == ""
    assert contexts["r8"]["confidence"]["passage"] == "not found"
    assert contexts["r7"]["asked"] == "Approve alpha?"


def test_a_comment_with_a_quote_or_a_line_gives_the_exact_passage(world):
    """Adversarial where: a comment's quote is ignored, its line number is read
    against the wrong document, or a comment about another note is used."""
    write_review(world, "r9", {"file": "plans/PLAN-001-alpha.md", "title": "Approve alpha?",
                               "commit": world["sha"]["plan"]},
                 {"notes": "quoted", "comments": [
                     {"file": "plans/PLAN-001-alpha.md", "note": "other note", "quote": "WRONG"},
                     {"file": "plans/PLAN-001-alpha.md", "note": "quoted", "quote": "the budget sentence"}]})
    write_review(world, "r10", {"file": "plans/PLAN-001-alpha.md", "title": "Approve alpha?",
                                "commit": world["sha"]["plan"]},
                 {"notes": "lined", "comments": [
                     {"file": "plans/PLAN-001-alpha.md", "note": "lined", "line": 10}]})
    _, contexts = contexts_of(world, [note("r9", "quoted"), note("r10", "lined", n=2)])
    assert contexts["r9"]["passage"] == "the budget sentence"
    assert contexts["r9"]["confidence"]["passage"] == "found"
    assert contexts["r10"]["passage"] == "Second paragraph about gadgets."
    assert contexts["r10"]["confidence"]["passage"] == "found"


def test_a_note_starting_with_a_document_name_is_about_that_document_and_carries_its_why(world):
    """Adversarial where: a note in a many-file review is read against the first
    file, or the words saying what to check in that file are dropped."""
    write_review(
        world,
        "r11",
        {"file": "plans/PLAN-001-alpha.md", "title": "Approve these two?", "commit": world["sha"]["plan"],
         "files": [{"file": "plans/PLAN-001-alpha.md", "why": None},
                   {"file": "specs/SPEC-002-beta.md", "why": "check the budget"}]},
        {"notes": "SPEC-002-beta: costs too much",
         "files": [{"file": "specs/SPEC-002-beta.md", "read": True, "note": "costs too much"}]},
    )
    _, contexts = contexts_of(world, [note("r11", "SPEC-002-beta: costs too much")])
    record = contexts["r11"]
    assert record["about_title"] == "Beta spec"
    assert record["asked"] == "Approve these two?\nFor this document: check the budget"


def test_a_gate_with_several_files_and_a_bare_note_marks_the_document_partly(world):
    """Adversarial where: the main file of a several-file gate is marked found for a note that names none."""
    write_review(
        world,
        "r12",
        {"file": "plans/PLAN-001-alpha.md", "title": "Approve these two?", "commit": world["sha"]["plan"],
         "files": [{"file": "plans/PLAN-001-alpha.md", "why": None},
                   {"file": "specs/SPEC-002-beta.md", "why": None}]},
        {"notes": "all of it is long"},
    )
    _, contexts = contexts_of(world, [note("r12", "all of it is long")])
    assert contexts["r12"]["about_title"] == "Alpha plan"
    assert contexts["r12"]["confidence"]["about"] == "partly"


def write_partials(world, rid, docs):
    """One per-document verdict file per (file number, document) pair, all holding the same note."""
    for number, doc in docs:
        write_review(
            world,
            rid,
            {"file": "plans/PLAN-001-alpha.md", "title": "Live checks?", "commit": world["sha"]["plan"],
             "files": [{"file": d, "why": None} for _, d in docs]},
            {"notes": "x: cannot find this", "files": [{"file": doc, "read": False, "note": "cannot find this"}]},
            partial=number,
        )


def test_two_notes_with_the_same_words_each_claim_one_per_document_verdict_in_turn(world):
    """Adversarial where: two notes with the same words claim the same verdict
    file, or a note with no id is dropped from the pool."""
    write_partials(world, "r13", [(2, "plans/PLAN-001-alpha.md"), (3, "plans/PLAN-404-gone.md")])
    notes = [note("", "cannot find this", "verdict-partial", "plans/PLAN-a.md", 1),
             note("", "cannot find this", "verdict-partial", "plans/PLAN-b.md", 2)]
    pool, contexts = contexts_of(world, notes)
    assert [n["id"] for n in pool] == ["r13.2", "r13.3"]
    assert contexts["r13.2"]["about_title"] == "Alpha plan"
    assert contexts["r13.3"]["about_title"] == ""
    assert contexts["r13.2"]["asked"] == "Live checks?"


def test_the_folder_of_a_per_document_notes_document_picks_between_verdicts_with_the_same_words(world):
    """Adversarial where: the folder hint is ignored and the first verdict file is taken."""
    write_partials(world, "r14", [(0, "plans/PLAN-001-alpha.md"), (1, "specs/SPEC-002-beta.md")])
    pool, contexts = contexts_of(world, [note("", "cannot find this", "verdict-partial", "specs/SPEC-9.md", 1)])
    assert pool[0]["id"] == "r14.1"
    assert contexts["r14.1"]["about_title"] == "Beta spec"


def test_a_note_with_no_matching_verdict_file_stays_in_the_pool_with_nothing_found(world):
    """Adversarial where: an unmatched per-document note vanishes from the pool or raises."""
    pool, contexts = contexts_of(world, [note("", "no such words", "verdict-partial", "x/y.md", 7)])
    assert len(pool) == 1
    record = contexts[pool[0]["id"]]
    assert {record["confidence"][f] for f in FIELDS} == {"not found"}


def test_a_note_under_an_idea_of_a_choice_page_gets_that_idea_the_question_and_the_commit_that_recorded_it(world):
    """Adversarial where: the passage is the note line, the neighbouring idea or
    the whole page, the question comes from a review after the note, or the
    recording commit is not the first one holding the words."""
    write_review(world, "20260102T000000-aaaaaa",
                 {"file": PAGE, "files": [{"file": PAGE, "why": "3 invented lines"}],
                  "title": "Which ideas go in?", "commit": world["sha"]["page"]}, {"notes": ""})
    write_review(world, "20260201T000000-bbbbbb",
                 {"file": PAGE, "title": "A later review of the page", "commit": world["sha"]["answered"]},
                 {"notes": ""})
    _, contexts = contexts_of(world, [note("C1", "keep it monthly", "choices-research")])
    record = contexts["C1"]
    assert record["passage"] == "Ship widgets weekly."
    assert record["asked"] == "Which ideas go in?\nFor this document: 3 invented lines"
    assert record["about_title"] == "Choices: invented ideas"
    assert record["after"] == 'Your note was recorded in the project history: "Record the answers".'
    assert record["confidence"] == {"asked": "found", "about": "found", "passage": "found", "after": "found"}


def test_a_note_on_a_whole_section_of_a_choice_page_gets_the_section_without_the_note_line(world):
    """Adversarial where: the section passage keeps the note's own line, loses
    its heading, or shows the checkbox marks."""
    _, contexts = contexts_of(world, [note("C2", "needs a study", "choices-research")])
    passage = contexts["C2"]["passage"]
    assert passage.splitlines() == ["2 Second group", "Pick one.", "- Retire gadgets."]
    assert "needs a study" not in passage


def test_a_choice_page_with_no_review_falls_back_to_its_you_decide_line_marked_partly(world):
    """Adversarial where: with no request the question is left empty, or marked found."""
    _, contexts = contexts_of(world, [note("C1", "keep it monthly", "choices-research")])
    assert contexts["C1"]["asked"] == "You decide: untick what you do not want, then approve."
    assert contexts["C1"]["confidence"]["asked"] == "partly"


def test_words_that_never_appear_on_a_choice_page_find_nothing(world):
    """Adversarial where: a note absent from the page's history is given a passage anyway."""
    _, contexts = contexts_of(world, [note("C9", "words nobody wrote", "choices-research")])
    assert {contexts["C9"]["confidence"][f] for f in FIELDS} == {"not found"}


def test_a_note_quoted_in_an_issue_thread_gets_the_paragraph_and_the_comment_opening(world):
    """Adversarial where: the passage is the whole thread, the comment opening is
    taken from another comment, or the question is invented."""
    _, contexts = contexts_of(world, [note("I1", "invented decision text", "issue89")], issue=ISSUE)
    record = contexts["I1"]
    assert record["passage"] == 'Also seen: a pin saying "invented decision text" was placed.'
    assert record["about_title"] == "the review design notes"
    assert record["about"] == "Opening line of the first comment."
    assert record["asked"] == ""
    assert record["confidence"]["asked"] == "not found"
    assert record["confidence"]["passage"] == "partly"


def test_a_note_with_no_review_files_or_an_unknown_source_stays_in_the_pool_with_nothing_found(world):
    """Adversarial where: a note whose request file is missing, or whose source
    is not known, raises or is dropped."""
    pool, contexts = contexts_of(world, [note("nope", "text", "verdict"), note("zz", "text two", "mystery", n=2)])
    assert [n["id"] for n in pool] == ["nope", "zz"]
    for rid in ("nope", "zz"):
        assert {contexts[rid]["confidence"][f] for f in FIELDS} == {"not found"}


def test_every_record_holds_all_its_fields_and_only_known_confidence_levels(world):
    """Adversarial where: a record lacks a field the page or the prompts read, or
    a confidence level is spelled another way."""
    write_review(world, "r1", {"file": "plans/PLAN-001-alpha.md", "title": "Approve alpha?",
                               "commit": world["sha"]["plan"]}, {"notes": "too vague"})
    _, contexts = contexts_of(world, [note("r1", "too vague"), note("C1", "keep it monthly", "choices-research"),
                                      note("I1", "invented decision text", "issue89", n=3), note("q", "x", "mystery", n=4)],
                              issue=ISSUE)
    for record in contexts.values():
        assert set(record) == {"asked", "about_title", "about", "passage", "after", "confidence"}
        assert set(record["confidence"]) == set(FIELDS)
        assert set(record["confidence"].values()) <= LEVELS
        for field in ("asked", "about_title", "about", "passage", "after"):
            assert isinstance(record[field], str)


@pytest.mark.parametrize(
    "text, expected",
    [
        ('---\ntitle: "Quoted \\"title\\""\nsummary: plain words\n---\n', ("Quoted \"title\"", "plain words")),
        ("---\ntitle: 'Single'\nsummary: >\n  folded\n  over two lines\n---\n", ("Single", "folded over two lines")),
        ("---\nsummary: only a sentence\n---\n# Heading Title\n", ("Heading Title", "only a sentence")),
        ("no frontmatter\n# Just a heading\n", ("Just a heading", "")),
        ("", ("", "")),
    ],
    ids=["quoted", "folded", "heading fallback", "no frontmatter", "empty"],
)
def test_document_info_reads_title_and_summary_from_the_frontmatter_forms_the_vault_uses(text, expected):
    """Adversarial where: an escaped quote, a folded sentence or a missing title breaks the read."""
    module = load_with_siblings("build_contexts")
    title, summary, _ = module.document_info(text, "found")
    assert (title, summary) == expected


def test_the_command_writes_the_records_and_the_pool_only_under_the_note_kind_folder(tmp_path, world):
    """Adversarial where: the records land outside the private folder, the pool
    keeps a note with no id, or the command prints note text."""
    write_review(world, "r1", {"file": "plans/PLAN-001-alpha.md", "title": "SECRET-QUESTION?",
                               "commit": world["sha"]["plan"]}, {"notes": "SECRET-NOTE"})
    notes = tmp_path / "notes.json"
    notes.write_text(json.dumps([note("r1", "SECRET-NOTE")]), encoding="utf-8")
    issue = tmp_path / "issue.txt"
    issue.write_text("", encoding="utf-8")
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    args = [sys.executable, str(NOTE_KIND_DIR / "build_contexts.py"), "--notes", str(notes),
            "--review-dir", str(world["review"]), "--issue", str(issue), "--repo", str(world["repo"])]
    done = subprocess.run([*args, "--out", str(out)], capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    assert json.loads((out / "contexts.json").read_text(encoding="utf-8"))["r1"]["asked"] == "SECRET-QUESTION?"
    assert json.loads((out / "pool.json").read_text(encoding="utf-8"))[0]["id"] == "r1"
    assert "SECRET" not in done.stdout + done.stderr
    elsewhere = subprocess.run([*args, "--out", str(tmp_path / "elsewhere")], capture_output=True, text=True, encoding="utf-8")
    assert elsewhere.returncode != 0 and not (tmp_path / "elsewhere").exists()
