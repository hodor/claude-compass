"""Adversarial tests for the plain-text card file beside a review page, aimed
at what only the code that writes and reads it can get wrong.

Adversarial themes: a page and its card file replaced as a pair, so that one
write can land without the other; a rebuild from the card file that must
reproduce the page it names; characters Python treats as line breaks or
trailing space that the card file's own line reading must not tear apart;
single-line fields that carry padding; a page built before the card file
existed; a vault holding a card file that `compass validate` must not read as
an artifact.

Every run drives the real launcher against a temporary git repository.
"""

import json
import os
import stat
import subprocess
import sys

import pytest

from .test_deck_build import (
    PAGE_PATH,
    build,
    commit_page,
    create_project,
    load_cards,
    pick_card,
    read_cards,
    read_html,
    run_deck,
)
from .test_deck_check import LAUNCHER, RECORD_PATH, clean_environment, run_git, write_text
from .test_deck_source import (
    CARD_FILE_PATH,
    assert_loud_failure,
    build_second_round,
    built_project,
    card_file_of,
)


def second_round_cards():
    doc = load_cards()
    pick_card(doc, "c-question")["headline"] = (
        "The study asks which cache layout reads the import faster overall.")
    return doc


def built_two_rounds(base):
    """Round one built and committed, round two built; returns the project and
    the bytes of the round-one pair and the round-two pair."""
    project = built_project(base)
    first = (project.page.read_bytes(), card_file_of(project).read_bytes())
    commit_page(project)
    run_git(project.root, "add", CARD_FILE_PATH)
    run_git(project.root, "commit", "-q", "-m", "card file")
    with project.record.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("\nA note added after the first round.\n")
    run_git(project.root, "add", RECORD_PATH)
    run_git(project.root, "commit", "-q", "-m", "extend the record")
    run = build(project, second_round_cards())
    assert run.code == 0, run.out
    second = (project.page.read_bytes(), card_file_of(project).read_bytes())
    assert first != second
    return project, first, second


# ------------------------------------------------------ a half-replaced pair


def test_a_page_left_at_the_old_round_is_flagged_and_a_rebuild_heals_it(
        tmp_path):
    """Adversarial where: the page and card file are two separate writes, so
    one can land alone. A check that passes the new card file beside the old
    page lets a stale page be committed; a rebuild from the card file that
    needs the page it replaces (or the record as it is now, not as the file
    names it) cannot heal the pair."""
    project, first, second = built_two_rounds(tmp_path)
    project.page.write_bytes(first[0])
    flagged = run_deck(project, "check", str(project.page))
    assert_loud_failure(flagged)
    assert "cards.md" in flagged.out, flagged.out

    healed = run_deck(project, "build", str(card_file_of(project)))
    assert healed.code == 0, healed.out
    assert project.page.read_bytes() == second[0]
    assert card_file_of(project).read_bytes() == second[1]
    assert run_deck(project, "check", str(project.page)).code == 0


def test_a_card_file_left_at_the_old_round_is_flagged_and_a_rebuild_heals_it(
        tmp_path):
    """Adversarial where: the opposite half of the pair, the new page beside
    the old card file, must also fail the check, and building again from the
    same card list must leave a pair that checks."""
    project, first, second = built_two_rounds(tmp_path)
    card_file_of(project).write_bytes(first[1])
    flagged = run_deck(project, "check", str(project.page))
    assert_loud_failure(flagged)

    healed = build(project, second_round_cards())
    assert healed.code == 0, healed.out
    assert run_deck(project, "check", str(project.page)).code == 0
    assert read_cards(project)["round"] >= 2


@pytest.mark.skipif(sys.platform != "win32",
                    reason="a read-only target blocks os.replace on Windows only")
def test_a_page_that_cannot_be_replaced_fails_loudly_and_the_retry_heals(
        tmp_path):
    """Adversarial where: the page write fails after the card file was
    replaced. The build must exit non-zero with a message, not a traceback,
    and the pair it leaves must fail `deck check` until a retry writes both."""
    project = built_project(tmp_path)
    old_page = project.page.read_bytes()
    os.chmod(str(project.page), stat.S_IREAD)
    try:
        run = build(project, second_round_cards())
        assert_loud_failure(run)
        flagged = run_deck(project, "check", str(project.page))
        assert flagged.code == 1, flagged.out
    finally:
        os.chmod(str(project.page), stat.S_IREAD | stat.S_IWRITE)
    assert project.page.read_bytes() == old_page
    retry = build(project, second_round_cards())
    assert retry.code == 0, retry.out
    assert run_deck(project, "check", str(project.page)).code == 0


# ------------------------------------------------------ the since slide


@pytest.mark.xfail(strict=True, reason=(
    "the card file stores no `since` commit, so a rebuild from it without "
    "`--since` drops the slide and `deck check` passes the result"))
def test_a_rebuild_from_the_card_file_keeps_the_since_slide_it_was_built_with(
        tmp_path):
    """Adversarial where: the card file does not store the commit of the last
    review, so a rebuild from it without `--since` writes a page with no
    "Since your last review" slide and `deck check` passes it, silently
    dropping what the human was shown."""
    project = built_project(tmp_path)
    last_review = commit_page(project)
    with project.record.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("\nA note added after the first round.\n")
    run_git(project.root, "add", RECORD_PATH)
    run_git(project.root, "commit", "-q", "-m", "extend the record")
    run = build(project, second_round_cards(), "--since", last_review)
    assert run.code == 0, run.out
    with_slide = read_html(project)
    assert "Since your last review" in with_slide
    again = run_deck(project, "build", str(card_file_of(project)))
    assert again.code == 0, again.out
    assert read_html(project) == with_slide


# ------------------------------------------------ line breaks and padding

BREAKING_TEXT = {
    "line separator U+2028 inside a line": "before\u2028after",
    "paragraph separator U+2029 inside a line": "before\u2029after",
    "form feed inside a line": "before\x0cafter",
    "next line U+0085 inside a line": "before\x85after",
    "file separator \\x1c inside a line": "before\x1cafter",
    "vertical tab inside a line": "before\x0bafter",
    "a lone carriage return inside a line": "before\rafter",
    "a carriage return and line feed": "before\r\nafter",
    "a non-breaking space at the end": "ends here\u00a0",
    "a form feed at the end": "ends here\x0c",
    "a line that is only a form feed": "first\n\x0c\nlast",
    "a line separator at the end of a line": "first\u2028\nlast",
}

def with_text_everywhere(doc, value):
    """The value in the headline, a paragraph, a label, a labelled paragraph,
    the picture and a source label of one card."""
    card = pick_card(doc, "c-finding")
    card["headline"] = "A headline with " + value + " in it"
    card["text"].append("a paragraph with " + value + " in it")
    card["text"].append({"label": "Label " + value + " here",
                         "text": "a body with " + value + " in it"})
    card["picture"] = card["picture"] + "\n<!-- " + value + " -->"
    card["sources"] = [{"label": "Source " + value + " here",
                        "href": "https://example.org/a"}]
    return doc


@pytest.mark.parametrize("name", sorted(BREAKING_TEXT))
def test_text_with_a_unicode_line_break_is_carried_exactly_or_refused(
        tmp_path, name):
    """Adversarial where: text holding a character `str.splitlines` or
    `str.rstrip` treats as a line break or trailing space is torn into two
    lines or trimmed on one side only, so the card file reads back as another
    list, the page differs from its file, or a rebuild from the file changes
    the page. The build either exits non-zero naming the problem with no page
    written, or the page checks and a rebuild from the file gives the same
    page and file bytes."""
    project = create_project(tmp_path)
    doc = with_text_everywhere(load_cards(), BREAKING_TEXT[name])
    run = build(project, doc)
    if run.code != 0:
        assert_loud_failure(run)
        assert not project.page.exists()
        assert not card_file_of(project).exists()
        return
    checked = run_deck(project, "check", str(project.page))
    assert checked.code == 0, checked.out
    page_bytes = project.page.read_bytes()
    file_bytes = card_file_of(project).read_bytes()
    stored = read_cards(project)
    assert [c["id"] for c in stored["cards"]] == [
        c["id"] for c in load_cards()["cards"]]
    project.page.unlink()
    rebuilt = run_deck(project, "build", str(card_file_of(project)))
    assert rebuilt.code == 0, rebuilt.out
    assert project.page.read_bytes() == page_bytes
    assert card_file_of(project).read_bytes() == file_bytes


PADDED_FIELDS = {
    "id": lambda c: c.__setitem__("id", "c-finding "),
    "id with a leading space": lambda c: c.__setitem__("id", " c-finding"),
    "part": lambda c: c.__setitem__("part", "finding "),
    "lines": lambda c: c.__setitem__("lines", c["lines"] + " "),
    "recommended": lambda c: c.__setitem__("recommended", "Yes "),
    "choice": lambda c: c.__setitem__("choices", ["Yes ", "No"]),
    "source address": lambda c: c.__setitem__(
        "sources", [{"label": "L", "href": "https://example.org/a "}]),
}


@pytest.mark.parametrize("name", sorted(PADDED_FIELDS))
def test_a_padded_single_line_value_is_refused_or_stored_so_the_file_checks(
        tmp_path, name):
    """Adversarial where: a card id, part, lines or choice with a space at its
    end is written as `key: value ` and an editor that trims line ends turns
    it into a different value; the build must refuse it, or write a file whose
    trimmed form still checks against the page."""
    project = create_project(tmp_path)
    doc = load_cards()
    PADDED_FIELDS[name](pick_card(doc, "c-finding"))
    run = build(project, doc)
    if run.code != 0:
        assert_loud_failure(run)
        assert not project.page.exists()
        assert not card_file_of(project).exists()
        return
    path = card_file_of(project)
    trimmed = "\n".join(
        line.rstrip() for line in path.read_text(encoding="utf-8").split("\n"))
    path.write_bytes(trimmed.encode("utf-8"))
    checked = run_deck(project, "check", str(project.page))
    assert checked.code == 0, checked.out


# ------------------------------------------------------ a page before the file


def strip_source(project):
    text = read_html(project)
    marker = ',\n  "source": "page.cards.md"'
    assert marker in text, "the stored list names no source"
    write_text(project.page, text.replace(marker, "", 1))
    card_file_of(project).unlink()


def test_a_page_built_before_the_card_file_existed_still_checks_and_reads(
        tmp_path):
    """Adversarial where: a page with no `source` marker and no card file is a
    page every earlier build made. A check that demands the file fails every
    committed page at once; `deck cards` that demands it cannot read history;
    and the next build must write the file beside it and mark the page."""
    project = built_project(tmp_path)
    before = read_cards(project)
    strip_source(project)
    checked = run_deck(project, "check", str(project.page))
    assert checked.code == 0, checked.out
    assert read_cards(project) == before
    rebuilt = build(project, load_cards())
    assert rebuilt.code == 0, rebuilt.out
    assert card_file_of(project).is_file()
    assert run_deck(project, "check", str(project.page)).code == 0


# ------------------------------------------------------------ the vault scan


def test_compass_validate_does_not_read_a_card_file_as_an_artifact(tmp_path):
    """Adversarial where: `compass validate` that lists `<stem>.cards.md`
    reports a missing type and status for every built page. A real plan with
    no `type` proves the run names files at all."""
    root = tmp_path / "repo"
    plans = root / ".compass" / "plans"
    plans.mkdir(parents=True)
    run_git(root, "init", "-q")
    write_text(root / ".compass" / "index.md", "---\ntitle: Index\n---\n")
    write_text(plans / "PLAN-001-a.md", "---\ntitle: A\n---\n\nBody\n")
    write_text(plans / "PLAN-001-a.cards.md",
               "---\nrecord: .compass/plans/PLAN-001-a.md\ntitle: A\n"
               "round: 1\ncommit: x\nused_ids: \n---\n")
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), "validate"], cwd=str(root),
        env=clean_environment(root), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180)
    out = result.stdout + result.stderr
    assert "PLAN-001-a.md" in out, out
    assert "cards.md" not in out, out


# ------------------------------------------------ a short commit that repeats


def commit_pool(project, count, page):
    """`count` commits that each hold the page, made in one fast-import run;
    returns their full hashes."""
    stream = bytearray()
    for i in range(1, count + 1):
        message = ("pool %d" % i).encode()
        stream += (b"commit refs/heads/pool\nmark :%d\n"
                   b"committer t <t@t> %d +0000\ndata %d\n%s\n"
                   % (i, 1700000000 + i, len(message), message))
        if i > 1:
            stream += b"from :%d\n" % (i - 1)
        stream += (b"M 100644 inline %s\ndata %d\n"
                   % (PAGE_PATH.encode(), len(page))) + page + b"\n"
    marks = project.root / "pool-marks.txt"
    subprocess.run(
        ["git", "fast-import", "--quiet", "--export-marks=%s" % marks],
        cwd=str(project.root), input=bytes(stream), check=True,
        capture_output=True, env=clean_environment(project.root))
    return [line.split()[1] for line in marks.read_text().splitlines()]


@pytest.mark.xfail(strict=True, reason=(
    "`deck check` resolves the seven-character commit the since slide shows, "
    "and a repository holding two commits with that prefix cannot resolve it"))
def test_a_since_page_still_checks_when_its_short_commit_is_shared(tmp_path):
    """Adversarial where: the since slide names the last-review commit by its
    first seven hex digits and `deck check` resolves that prefix again. A
    repository holding a second commit with the same seven digits (a pair in
    about thirty thousand commits) makes git refuse the prefix, so a page built
    correctly fails its check with "names no commit"."""
    project = built_project(tmp_path)
    hashes = commit_pool(project, 40000, project.page.read_bytes())
    by_prefix = {}
    for full in hashes:
        by_prefix.setdefault(full[:7], []).append(full)
    shared = [v[0] for v in by_prefix.values() if len(v) > 1]
    assert shared, "no two of the commits share seven digits"
    doc = load_cards()
    pick_card(doc, "c-finding")["text"][1]["text"] += " It held on a rerun."
    run = build(project, doc, "--since", shared[0])
    assert run.code == 0, run.out
    assert "Since your last review" in read_html(project)
    checked = run_deck(project, "check", str(project.page))
    assert checked.code == 0, checked.out
