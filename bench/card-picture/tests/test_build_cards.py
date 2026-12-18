"""Building the 12 judged cards: assignment, versions and pages.

The interface the builder must meet is stated in the docstring at the top of
test_score.py. These tests drive `build_cards.py` through its command line, on
the card source tests/fixtures/source.json, and read the files it writes.

Adversarial themes: an assignment written after the pages (so a failed build
leaves nothing to audit), two versions of a card that differ in more than the
picture, a planted flaw that the picture of the card undoes, a blank version
that states a fact, a page the deck check refuses, and an assignment that is
not balanced or not reproducible from its seed.
"""

import json
import re

import pytest

from card_picture_helpers import (
    JUDGED_IDS,
    OVERVIEW_ID,
    SOURCE,
    load_module,
    read_json,
    read_picture,
    run_build,
    run_deck,
    shown_text,
    tokens,
)

SEED = 7
BLANK_TAGS = {"svg", "title", "rect", "path", "circle"}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """One successful build with seed 7, and a second build into another folder with the same seed."""
    first = tmp_path_factory.mktemp("first") / "out"
    second = tmp_path_factory.mktemp("second") / "out"
    done = run_build(first, seed=SEED)
    again = run_build(second, seed=SEED)
    assert done.returncode == 0, done.stdout + done.stderr
    assert again.returncode == 0, again.stdout + again.stderr
    return {"out": first, "again": second}


JUDGING_PAGE = "card-picture-judging.html"


def pages_of(out):
    """The pages `deck build` wrote; the judging page is derived from them."""
    return sorted(page for page in out.glob("*.html")
                  if page.name != JUDGING_PAGE)


def stored_cards(page):
    done = run_deck("cards", str(page))
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)["cards"]


def numbers_changed(clean, flawed):
    """The old-to-new pairs of the number tokens that differ, or None when a word differs too."""
    old, new = tokens(shown_text(clean)), tokens(shown_text(flawed))
    if len(old) != len(new):
        return None
    pairs = set()
    for before, after in zip(old, new):
        if before == after:
            continue
        if not (before.isdigit() and after.isdigit()):
            return None
        pairs.add((before, after))
    return pairs


def test_assignment_halves_the_cards_by_picture_and_by_flaw_in_every_cell():
    """Adversarial where: half the cards with pictures and half flawed is not
    enough if the flawed cards all land in one arm (then flaws found cannot be
    compared); each of the four cells must hold 3 of 12 cards, for every seed,
    with both flaw kinds present and clean cards carrying None."""
    build = load_module("build_cards")
    for seed in range(40):
        assignment = build.make_assignment(JUDGED_IDS, seed)
        assert assignment["seed"] == seed
        cards = assignment["cards"]
        assert sorted(entry["id"] for entry in cards) == JUDGED_IDS, seed
        cells = {}
        for entry in cards:
            cells.setdefault((entry["picture"], entry["flaw"] is not None), []).append(entry)
            assert entry["flaw"] in (None, "number", "step"), seed
        assert {key: len(value) for key, value in cells.items()} == {
            (True, True): 3,
            (True, False): 3,
            (False, True): 3,
            (False, False): 3,
        }, seed
        kinds = {entry["flaw"] for entry in cards if entry["flaw"]}
        assert kinds == {"number", "step"}, seed


def test_assignment_is_random_in_the_seed_and_repeatable_for_one_seed():
    """Adversarial where: an assignment fixed by card order (the first six
    with pictures) is no randomisation; across 40 seeds the set of cards with a
    picture must vary and must not equal the first six or the odd cards, and
    one seed must always give the same assignment."""
    build = load_module("build_cards")
    with_picture = set()
    for seed in range(40):
        again = build.make_assignment(JUDGED_IDS, seed)
        assert again == build.make_assignment(JUDGED_IDS, seed), seed
        with_picture.add(frozenset(entry["id"] for entry in again["cards"] if entry["picture"]))
    assert len(with_picture) >= 10
    assert frozenset(JUDGED_IDS[:6]) not in with_picture
    assert frozenset(JUDGED_IDS[0::2]) not in with_picture
    assert frozenset(JUDGED_IDS[1::2]) not in with_picture


def test_the_command_line_records_the_assignment_with_the_seed_it_was_given(built):
    """Adversarial where: a seed left at its default, or an assignment that
    differs between two runs with one seed, would make the recorded assignment
    not reproduce the judging; the seed 7 passed is not a default."""
    first = read_json(built["out"] / "assignment.json")
    again = read_json(built["again"] / "assignment.json")
    assert first["seed"] == SEED
    assert first == again
    assert sorted(entry["id"] for entry in first["cards"]) == JUDGED_IDS
    assert OVERVIEW_ID not in {entry["id"] for entry in first["cards"]}


def test_the_assignment_is_written_before_any_page_and_survives_a_failed_build(tmp_path):
    """Adversarial where: an assignment written after the pages leaves none when
    a page fails to build, and the pages could then be chosen to fit the
    outcome; with the last card made unbuildable (an unknown part) the build
    must exit non-zero, write no page, and still leave a whole assignment of 12
    cards. In a good build the assignment file is no newer than any page."""
    source = read_json(SOURCE)
    source["cards"][-1]["part"] = "bogus"
    broken_source = tmp_path / "broken.json"
    broken_source.write_text(json.dumps(source), encoding="utf-8")
    out = tmp_path / "out"
    done = run_build(out, source=broken_source, seed=SEED)
    assert done.returncode != 0
    assert pages_of(out) == []
    recorded = read_json(out / "assignment.json")
    assert recorded["seed"] == SEED
    assert sorted(entry["id"] for entry in recorded["cards"]) == JUDGED_IDS


def test_the_assignment_file_is_no_newer_than_any_built_page(built):
    """Adversarial where: an assignment file rewritten after the pages were
    written (so the assignment follows the pages) shows as a modification time
    later than a page's."""
    out = built["out"]
    pages = pages_of(out)
    assert pages
    recorded = (out / "assignment.json").stat().st_mtime_ns
    for page in pages:
        assert recorded <= page.stat().st_mtime_ns, page.name


def test_every_built_page_passes_deck_check_and_holds_each_judged_card_once(built):
    """Adversarial where: a page the deck check refuses (a card with no picture
    is refused, so the blank frame must stand in), a judged card on two pages
    or on none, and the overview card missing from a page or counted as one of
    the 12 cards."""
    out = built["out"]
    pages = pages_of(out)
    assert pages
    seen = []
    for page in pages:
        checked = run_deck("check", str(page))
        assert checked.returncode == 0, page.name + "\n" + checked.stdout
        assert checked.stdout.startswith("ok:"), page.name
        ids = [card["id"] for card in stored_cards(page)]
        assert ids[0] == OVERVIEW_ID, page.name
        seen += [card_id for card_id in ids if card_id != OVERVIEW_ID]
    assert sorted(seen) == JUDGED_IDS


def test_each_page_shows_the_version_its_assignment_names(built):
    """Adversarial where: a page built from the wrong version (the picture on
    the cards assigned a blank frame, or the reverse) makes the recorded
    assignment untrue of what the human saw."""
    out = built["out"]
    assignment = {entry["id"]: entry for entry in read_json(out / "assignment.json")["cards"]}
    versions = read_json(out / "versions.json")
    shown = {}
    for page in pages_of(out):
        for card in stored_cards(page):
            shown[card["id"]] = card
    for card_id, entry in assignment.items():
        wanted = versions[card_id]["with_picture" if entry["picture"] else "without_picture"]
        for key in ("headline", "text", "picture", "part", "lines"):
            assert shown[card_id][key] == wanted[key], (card_id, key)


def test_the_two_versions_of_a_card_have_identical_text(built):
    """Adversarial where: versions that differ in a headline, a step, the cited
    lines or the sources (a picture change that drags text with it) would
    measure the text and not the picture; the two versions may differ in
    `picture` alone, and the picture must really differ."""
    versions = read_json(built["out"] / "versions.json")
    assert sorted(versions) == JUDGED_IDS
    for card_id, pair in versions.items():
        with_picture, without_picture = pair["with_picture"], pair["without_picture"]
        assert set(with_picture) == set(without_picture), card_id
        for key in with_picture:
            if key != "picture":
                assert with_picture[key] == without_picture[key], (card_id, key)
        assert with_picture["picture"] != without_picture["picture"], card_id
        assert with_picture["picture"].strip(), card_id
        assert without_picture["picture"].strip(), card_id


def test_planted_flaws_change_one_number_or_drop_one_step_and_clean_cards_match_the_source(built):
    """Adversarial where: a flaw that changes a word, changes two different
    numbers, drops two steps, or is planted in a card the assignment calls
    clean would break the half-and-half design; a clean card's text must equal
    the source's."""
    out = built["out"]
    source = {card["id"]: card for card in read_json(SOURCE)["cards"]}
    assignment = {entry["id"]: entry for entry in read_json(out / "assignment.json")["cards"]}
    versions = read_json(out / "versions.json")
    for card_id, entry in assignment.items():
        clean, built_card = source[card_id], versions[card_id]["with_picture"]
        if entry["flaw"] is None:
            assert built_card["headline"] == clean["headline"], card_id
            assert built_card["text"] == clean["text"], card_id
        elif entry["flaw"] == "number":
            pairs = numbers_changed(clean, built_card)
            assert pairs is not None, card_id
            assert len(pairs) == 1, (card_id, pairs)
        else:
            assert built_card["headline"] == clean["headline"], card_id
            assert len(built_card["text"]) == len(clean["text"]) - 1, card_id
            remaining = list(clean["text"])
            for item in built_card["text"]:
                assert item in remaining, (card_id, item)
                remaining.remove(item)


def test_a_picture_states_no_fact_its_text_lacks_and_the_blank_frame_states_none(built):
    """Adversarial where: a picture drawn from the clean card and kept on a
    flawed card (it still reads the true number, or the removed step) tells the
    human what the text hides; every word and number the picture names must be
    in the version's own headline and text, and the picture must carry words
    on the drawing itself. The blank version must be a few faint shapes with
    no visible word, name itself blank and hold no digit, so it adds nothing
    either."""
    versions = read_json(built["out"] / "versions.json")
    for card_id, pair in versions.items():
        text_words = set(tokens(shown_text(pair["with_picture"])))
        _, drawn_name = read_picture(pair["with_picture"]["picture"])
        named = set(tokens(drawn_name))
        assert named, card_id
        assert named <= text_words, (card_id, sorted(named - text_words))
        assert "blank" not in named, card_id
        assert "<text" in pair["with_picture"]["picture"], card_id

        tags, blank_name = read_picture(pair["without_picture"]["picture"])
        assert set(tags) <= BLANK_TAGS, (card_id, tags)
        assert "text" not in tags, card_id
        assert sum(tags.count(tag) for tag in ("rect", "path", "circle")) >= 3, card_id
        assert "blank" in tokens(blank_name), card_id
        assert not re.search(r"\d", blank_name), card_id


def test_the_judging_page_drops_the_picture_area_of_exactly_the_cards_shown_without_one(built):
    """Adversarial where: a card shown without a picture that still carries a
    frame tells the human a picture is missing, and a card assigned a picture
    that loses it on the judging page wipes out the half of the test with
    pictures; the judging page must hold a picture area for each card with a
    picture and for the overview, none for the rest, and every card's
    headline."""
    out = built["out"]
    judged = (out / JUDGING_PAGE).read_text(encoding="utf-8")
    assignment = read_json(out / "assignment.json")["cards"]
    for entry in assignment:
        opening = re.search(r'<article\b[^>]*data-card-id="%s"[^>]*>' % entry["id"], judged)
        assert opening, entry["id"]
        following = judged[opening.end():].split("</article>", 1)[0]
        assert ('class="picture"' in following) is entry["picture"], entry["id"]
        assert ("no-picture" in opening.group()) is (not entry["picture"]), entry["id"]
    assert judged.count('class="picture"') == 1 + sum(e["picture"] for e in assignment)
    for entry in assignment:
        drawn = '<svg id="pic-%s"' % entry["id"] in judged
        assert drawn is entry["picture"], entry["id"]
