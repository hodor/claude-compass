"""Edges that only the written build_cards.py and score.py reveal.

Adversarial themes: a second build into an output folder that already holds
an assignment, time stamps that carry a UTC offset or cannot be read, planted
flaws on cards that cannot carry the kind of flaw assigned, markup characters
and non-ASCII letters in card words, and the default cards the module ships
(every flaw must show as a wrong count or sum, every clean card must be
consistent, the record's cited lines must be the card's words, the page must
pass the deck check without a warning).
"""

import json
import re
import subprocess
import sys

import pytest

from card_picture_helpers import (
    CARD_PICTURE_DIR,
    SOURCE,
    clean_env,
    load_module,
    read_json,
    run_build,
    run_deck,
)

FIRST_NUMBER = re.compile(r"\d+")


def note(card_id, kind, at, text="sure"):
    return {
        "id": "n-" + card_id,
        "kind": kind,
        "anchor": {"card_id": card_id, "card": card_id, "quote": ""},
        "resolved": False,
        "deleted": False,
        "messages": [{"author": "human", "at": at, "text": text}],
    }


def write_notes(folder, notes):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "r1.notes.0.json").write_text(json.dumps({"notes": notes}), encoding="utf-8")


def picture_of(card_id):
    return (
        '<svg id="pic-%s" role="img" aria-label="a picture of the card" viewBox="0 0 40 20">'
        '<title>a picture of the card</title><rect x="1" y="1" width="38" height="10"/>'
        '<rect x="1" y="13" width="18" height="6"/><rect x="21" y="13" width="18" height="6"/></svg>' % card_id
    )


def make_source(cards, record="edges.md"):
    """A card source whose record states every card; `cards` is [(id, headline, items)]."""
    record_lines = ["# Edges", "", "You decide which cards are right."]
    built = []
    for card_id, headline, items in cards:
        first = len(record_lines) + 1
        record_lines.extend([headline] + list(items))
        built.append(
            {
                "id": card_id,
                "part": "constraint",
                "headline": headline,
                "text": list(items),
                "lines": "%d-%d" % (first, len(record_lines)),
                "picture": picture_of(card_id),
                "sources": [],
            }
        )
    overview = {
        "id": "c-overview",
        "part": "overview",
        "headline": "You decide which cards are right.",
        "text": ["Mark each card."],
        "lines": "3",
        "picture": picture_of("c-overview"),
        "sources": [],
    }
    return {
        "title": "Edges",
        "record": record,
        "record_text": "\n".join(record_lines) + "\n",
        "overview": overview,
        "cards": built,
    }


def write_source(path, source):
    path.write_text(json.dumps(source, ensure_ascii=False), encoding="utf-8")
    return path


def run_default_build(out, seed=None):
    """build_cards.py with no --source, as its entry point is run."""
    command = [sys.executable, str(CARD_PICTURE_DIR / "build_cards.py"), "--out", str(out)]
    if seed is not None:
        command += ["--seed", str(seed)]
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=clean_env(), timeout=300)


def consistent(card):
    """True when the first number of the headline is the count of the items or the sum of their numbers."""
    total = FIRST_NUMBER.search(card["headline"])
    items = [item if isinstance(item, str) else item["label"] + " " + item["text"] for item in card["text"]]
    if not total:
        return True
    wanted = int(total.group())
    found = [FIRST_NUMBER.search(item) for item in items]
    if wanted == len(items):
        return True
    return all(found) and sum(int(n.group()) for n in found) == wanted


def assigned_versions(build, source, seed):
    """The assignment and the versions `build_cards.build` makes for `source`
    and `seed`, without writing a folder or building a page."""
    cards = source["cards"]
    design = source.get("design", {})
    carries = {card["id"]: build.flaw_kinds(card, design.get(card["id"], {}).get("flaws")) for card in cards}
    assignment = build.make_assignment([card["id"] for card in cards], seed, carries)
    shapes = {card_id: entry["shape"] for card_id, entry in design.items() if entry.get("shape")}
    versions = build.make_versions(cards, assignment, shapes)
    for entry in assignment["cards"]:
        if entry["flaw"]:
            assert entry["flaw"] in carries[entry["id"]], (seed, entry)
    return assignment, versions


def test_a_second_build_into_a_folder_with_an_assignment_never_replaces_that_assignment(tmp_path):
    """Adversarial where: a judging run in progress is scored against the
    assignment file; a second build with another seed into the same folder
    that rewrites assignment.json makes the notes already marked score against
    cards that the human never saw in that arm. The recorded assignment must be
    byte-equal after the second run, whether the run refuses or reuses it."""
    out = tmp_path / "out"
    first = run_build(out, seed=7)
    assert first.returncode == 0, first.stdout + first.stderr
    recorded = (out / "assignment.json").read_bytes()
    second = run_build(out, seed=8)
    assert (out / "assignment.json").read_bytes() == recorded, (second.returncode, second.stdout, second.stderr)


@pytest.mark.parametrize(
    "case, bad_time",
    [
        ("text that is not a time", "not-a-time"),
        ("a number for a time", 12345),
    ],
)
def test_one_unreadable_time_in_a_message_leaves_every_other_mark_and_the_command_line_report(tmp_path, case, bad_time):
    """Adversarial where: two readable marks and one note whose human message
    has an unreadable `at` (asymmetrically malformed input); the whole
    reading must not abort, so the readable mark survives in read_marks and the
    command line still prints a report and exits 0."""
    score = load_module("score")
    notes = tmp_path / "notes"
    write_notes(
        notes,
        [
            note("c01", "good", "2026-12-01T10:00:05Z"),
            note("c02", "bad", bad_time),
            note("c03", "bad", "2026-12-01T10:00:30Z"),
        ],
    )
    marks = score.read_marks(notes)
    assert marks["c01"]["call"] == "good", case
    assert marks["c03"]["call"] == "bad", case
    done = subprocess.run(
        [sys.executable, str(CARD_PICTURE_DIR / "score.py"), str(CARD_PICTURE_DIR / "tests" / "fixtures" / "assignment.json"), str(notes)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert done.returncode == 0, (case, done.stderr)
    assert done.stdout.startswith("with picture:"), case


def test_seconds_per_card_follow_the_instant_when_times_carry_offsets_and_formats_differ(tmp_path):
    """Adversarial where: marks written as 12:00:10+02:00 (10:00:10 UTC),
    09:00:40-01:00 (10:00:40 UTC) and a naive 10:01:40 (read as UTC) sort wrongly
    by text and are wrong by a whole hour when the offset is dropped; start
    carries its own offset (+05:30). Instants give 10, 30 and 60 seconds, so
    the arm with c01 and c03 means 35.0 and the arm with c02 means 30.0."""
    score = load_module("score")
    notes = tmp_path / "notes"
    write_notes(
        notes,
        [
            note("c01", "good", "2026-12-01T12:00:10+02:00"),
            note("c02", "good", "2026-12-01T09:00:40-01:00"),
            note("c03", "good", "2026-12-01T10:01:40"),
        ],
    )
    assignment = {
        "seed": 1,
        "cards": [
            {"id": "c01", "picture": True, "flaw": None},
            {"id": "c02", "picture": False, "flaw": None},
            {"id": "c03", "picture": True, "flaw": None},
        ],
    }
    result = score.score_marks(assignment, score.read_marks(notes), start="2026-12-01T15:30:00+05:30")
    assert result["with_picture"]["mean_seconds"] == pytest.approx(35.0)
    assert result["without_picture"]["mean_seconds"] == pytest.approx(30.0)


def test_a_card_that_cannot_carry_its_flaw_fails_the_build_naming_the_card_and_leaves_no_page(tmp_path):
    """Adversarial where: every card has one item and no digit, so neither a
    number can be changed nor an item dropped; the build must exit non-zero
    with the card's id in its message (a bare traceback or a silent success
    with an unflawed card would unbalance the halves), after the assignment was
    recorded and before any page."""
    source = make_source([("c%02d" % n, "The job has parts.", ["Only part."]) for n in range(1, 13)])
    path = write_source(tmp_path / "source.json", source)
    out = tmp_path / "out"
    done = run_build(out, source=path, seed=3)
    assert done.returncode != 0
    assert "Traceback" not in done.stderr
    assert re.search(r"c\d\d", done.stderr), done.stderr
    assert (out / "assignment.json").is_file()
    assert sorted(out.glob("*.html")) == []


def test_flaw_kinds_are_given_only_to_cards_that_can_carry_them():
    """Adversarial where: six cards hold one item and a number (a number can
    change, no item can drop) and six hold three items and no digit (an item
    can drop, no number can change); the kind of flaw is drawn from the seed
    alone, so a build that hands a number flaw to a card with no digit stops
    half of all seeds. Every seed tried must build, and each flawed card must
    differ from its source by a kind it can carry."""
    cards = [("c%02d" % n, "The job has %d part." % n, ["Part %d." % n]) for n in range(1, 7)]
    cards += [("c%02d" % n, "The job has parts.", ["Open.", "Copy.", "Check."]) for n in range(7, 13)]
    build = load_module("build_cards")
    source = make_source(cards)
    failures = []
    for seed in range(60):
        try:
            assigned_versions(build, source, seed)
        except ValueError as exc:
            failures.append((seed, str(exc)))
    assert failures == []


def test_markup_characters_and_non_ascii_letters_survive_into_pictures_and_pages(tmp_path):
    """Adversarial where: a headline holding a quote, an ampersand, angle
    brackets and accented letters, a record named with an accent; escaping the
    picture's name wrongly breaks the svg and the deck check, and a wrong
    encoding turns the letters into others. The page must pass the deck check
    and the stored headline must equal the source's."""
    headline = 'Caf\u00e9 "A & B" <b> \u00f1 3 \u00e9tapes.'
    items = ["\u00c9tape \u201cun\u201d & <deux>.", "Passo \u00e7\u00e3o.", "\u00daltimo."]
    cards = [("c%02d" % n, headline, items) for n in range(1, 13)]
    source = make_source(cards, record="relat\u00f3rio.md")
    path = write_source(tmp_path / "source.json", source)
    out = tmp_path / "out"
    done = run_build(out, source=path, seed=3)
    assert done.returncode == 0, done.stdout + done.stderr
    pages = sorted(page for page in out.glob("*.html")
                   if page.name != "card-picture-judging.html")
    assert [page.name for page in pages] == ["relat\u00f3rio.html"]
    assert (out / "card-picture-judging.html").is_file()
    assert run_deck("check", str(pages[0])).returncode == 0
    versions = read_json(out / "versions.json")
    clean = [entry["id"] for entry in read_json(out / "assignment.json")["cards"] if entry["flaw"] is None]
    assert len(clean) == 6
    for card_id in clean:
        assert versions[card_id]["with_picture"]["headline"] == headline, card_id
        assert versions[card_id]["with_picture"]["text"] == items, card_id


@pytest.mark.parametrize("seed", [0, 1, 570, 12345])
def test_every_flawed_default_card_shows_a_wrong_count_or_sum_and_every_clean_one_is_consistent(seed):
    """Adversarial where: a planted flaw that leaves the card consistent (a
    changed number that makes the count right again, a dropped item the total
    does not need) is no flaw, and a clean default card that already
    miscounts is a flaw the assignment does not know; for the cards the module
    ships, flawed means inconsistent and clean means consistent, every seed."""
    build = load_module("build_cards")
    source = build.default_source()
    assignment, versions = assigned_versions(build, source, seed)
    assignment = {entry["id"]: entry for entry in assignment["cards"]}
    assert sorted(assignment) == sorted(card["id"] for card in source["cards"])
    for card_id, entry in assignment.items():
        shown = versions[card_id]["with_picture"]
        assert consistent(shown) is (entry["flaw"] is None), (seed, card_id, entry["flaw"], shown["headline"], shown["text"])


def test_default_build_cites_the_record_lines_of_each_clean_card_and_its_page_passes_without_a_warning(tmp_path):
    """Adversarial where: the `lines` of a default card counted from the wrong
    line of the record (off by one at the blank line between cards) cites other
    words than the card shows; the committed record's cited lines of every
    clean card must equal its headline and items. The deck check of the page
    must print no warning, since the human reads a page its own checker
    flags."""
    out = tmp_path / "out"
    done = run_default_build(out)
    assert done.returncode == 0, done.stdout + done.stderr
    record = (out / "card-picture-cards.md").read_text(encoding="utf-8").splitlines()
    assignment = {entry["id"]: entry for entry in read_json(out / "assignment.json")["cards"]}
    versions = read_json(out / "versions.json")
    for card_id, entry in assignment.items():
        if entry["flaw"] is not None:
            continue
        card = versions[card_id]["with_picture"]
        first, last = (int(n) for n in card["lines"].split("-"))
        assert record[first - 1 : last] == [card["headline"]] + card["text"], card_id
    checked = run_deck("check", str(out / "card-picture-cards.html"))
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert "warning" not in (checked.stdout + checked.stderr).lower(), checked.stdout + checked.stderr
