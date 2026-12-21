"""Adversarial tests for `compass deck build` and `compass deck cards`.

Adversarial themes: a slide list that becomes one long strip behind a
scrollbar at thirty slides; a guess that reaches the page as bracket text; an
overview whose decision is only the card headline; a card id or slide id that
changes, is issued twice, is issued again after its card was removed, or is
accepted when the agent supplies a retired one; ids that carry quotes, angle
brackets, spaces or non-ASCII text; a `--since` that reads an unusable commit as
"no comparison", calls whitespace or attribute order a change, or misses an
id-only change of a picture; card text and picture markup that break out of
the page, its card list block or a comment; a failed check that leaves a
half-built page or a scratch file; a page whose bytes depend on the machine,
the hash seed or the clock; arrow keys that move slides while a note is typed;
colour variables the note layer reads that nothing defines; two hundred cards.

Every build runs the real launcher against a temporary git repository built
by the helpers of `test_deck_build.py`. The keyboard test runs the page's own
script under node against a stand-in document. No test opens a connection.
"""

import copy
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from .test_deck_build import (  # noqa: F401  (project is a fixture)
    CARDS_PATH,
    LAUNCHER,
    Project,
    SINCE_TITLE,
    build,
    check_page,
    clone_card,
    collect_script_text,
    collect_style_text,
    collect_variables,
    commit_page,
    create_project,
    find_article,
    find_since_slide,
    list_articles,
    list_slides,
    load_cards,
    map_card_slides,
    measure_contrast,
    parse_colour,
    parse_css,
    parse_page,
    pick_card,
    project,
    raised_card_limit,
    read_cards,
    read_html,
    resolve_value,
    run_deck,
    squeeze,
    with_second_finding,
)
from .test_deck_check import (
    PAGE_PATH,
    RECORD_PATH,
    clean_environment,
    read_fixture,
    run_git,
    write_text,
)


# ----------------------------------------------------------------- helpers


def question_clones(doc, extra, prefix="q"):
    """The card list with `extra` more question cards, each with its own id."""
    base = pick_card(doc, "c-question")
    for number in range(extra):
        card = copy.deepcopy(base)
        card["id"] = "%s-%02d" % (prefix, number)
        card["headline"] = ("Variant %d of the study asks which cache layout "
                            "reads faster." % number)
        doc["cards"].insert(2, card)
    return doc


def nodes_with_class_part(node, fragment):
    return [n for n in node.walk()
            if any(fragment in token.lower()
                   for token in n.attrs.get("class", "").split())]


def visible_text(tree):
    return " ".join(squeeze(s.text()) for s in list_slides(tree))


def directory_names(project):
    return sorted(p.name for p in project.page.parent.iterdir())


def stored_ids(project):
    return [c["id"] for c in read_cards(project)["cards"]]


@pytest.fixture(scope="module")
def starting_page(tmp_path_factory):
    """The starting card list built once; read-only for the page tests."""
    proj = create_project(tmp_path_factory.mktemp("adversarial-start"))
    run = build(proj, load_cards())
    assert run.code == 0, run.out
    return {"project": proj, "run": run, "html": read_html(proj),
            "tree": parse_page(read_html(proj))}


# ------------------------------------ slide list, guesses, the first slide


@pytest.mark.usefixtures("raised_card_limit")
def test_the_slide_list_needs_no_scrollbar_to_reach_slide_thirty(
        tmp_path_factory):
    """Adversarial where: the slide list is one `overflow-x: auto` strip of
    full titles that does not wrap, so at thirty slides most of it hides
    behind a scrollbar and the human cannot see where they are in the page."""
    proj = create_project(tmp_path_factory.mktemp("thirty"))
    run = build(proj, question_clones(load_cards(), 25))
    assert run.code == 0, run.out
    tree = parse_page(read_html(proj))
    assert len(list_slides(tree)) == 30
    navs = tree.find_all("nav")
    assert len(navs) == 1
    assert len(navs[0].find_all("a")) == 30
    rules = parse_css(collect_style_text(tree))
    names = {"nav.slides", ".slides", "nav"}
    held = {}
    for rule in rules:
        if not any(s.strip() in names for s in rule.selector.split(",")):
            continue
        for name, value in rule.declarations:
            held[name] = value.lower()
    for name in ("overflow", "overflow-x"):
        words = held.get(name, "").split()
        assert not {"auto", "scroll", "hidden", "clip"} & set(words), (
            name, held[name])
    if held.get("display", "").endswith("flex"):
        wrapping = held.get("flex-wrap", "") + " " + held.get("flex-flow", "")
        assert "wrap" in wrapping.split() or "wrap-reverse" in wrapping.split(), (
            "a flex strip that does not wrap", held)


def test_a_guess_is_a_marked_element_with_its_words_and_never_bracket_text(
        starting_page):
    """Adversarial where: a record line `[guess: the disk was idle]` reaches
    the page as the raw bracket text, or the point is an unmarked paragraph
    with no visible "Waiting on you" word, so the human cannot tell a point
    the agent did not check from a finding."""
    run, tree = starting_page["run"], starting_page["tree"]
    assert run.code == 0, run.out
    assert "[guess" not in visible_text(tree).lower(), visible_text(tree)
    first = list_slides(tree)[0]
    marked = nodes_with_class_part(first, "guess")
    assert len(marked) == 2, [m.attrs for m in marked]
    for node in marked:
        assert re.search(r"\bwaiting on you\b", node.text(), re.I), node.text()
    assert any("the disk was idle" in n.text() for n in marked)
    assert "The flat layout read 400 files in 12 seconds." in squeeze(
        first.text())
    assert "The nested layout read the same files in 31 seconds." in squeeze(
        first.text())


def test_the_first_slide_holds_its_own_you_decide_block_apart_from_the_description(
        starting_page):
    """Adversarial where: "You decide" appears only as the card headline, so
    the decision is not set apart from the paragraph that says what the
    document is; or the block sits inside the description element; or it is
    the headline element itself."""
    tree = starting_page["tree"]
    first = list_slides(tree)[0]
    blocks = [n for n in nodes_with_class_part(first, "decide")
              if "you decide" in n.text().lower()]
    assert blocks, "no element with a decide class labelled You decide"
    block = blocks[0]
    assert block.tag != "h2" and not block.has_ancestor("h2")
    descriptions = nodes_with_class_part(first, "doc-what")
    assert descriptions, "the description element is gone"
    for description in descriptions:
        assert "you decide" not in description.text().lower()
        assert description not in list(block.walk())
        assert block not in list(description.walk())
    assert "cache layout" in squeeze(block.text()), squeeze(block.text())
    assert len(squeeze(block.text())) < len(squeeze(first.text()))


# ------------------------------------------------------ id stability, rules


@pytest.mark.usefixtures("raised_card_limit")
def test_ids_hold_through_twenty_seeded_rounds_of_inserts_removals_reorders_and_edits(
        project):
    """Adversarial where: over many revisions a kept card changes its card id
    or slide id, a new card receives an id that any earlier card ever held
    (live or removed), two cards share an id, an id the agent chose is
    rewritten, or the page forgets an id it had issued."""
    rng = random.Random(563)
    doc = load_cards()
    for card in doc["cards"]:
        if card["part"] in ("idea", "sources"):
            del card["id"]
    first = build(project, doc)
    assert first.code == 0, first.out
    stored = read_cards(project)
    ever = {c["id"] for c in stored["cards"]}
    slide_of = map_card_slides(parse_page(read_html(project)))
    seed_card = pick_card(load_cards(), "c-question")
    inserted = removed_total = serial = 0
    for round_number in range(2, 22):
        agent = copy.deepcopy(stored)
        if rng.random() < 0.5:
            agent.pop("used_ids")
        cards = agent["cards"]
        gone = set()
        removable = [c for c in cards if c["part"] != "overview"]
        for card in rng.sample(removable, rng.randint(0, min(2, len(removable)))):
            cards.remove(card)
            gone.add(card["id"])
        for card in cards:
            if card["part"] != "overview" and rng.random() < 0.3:
                card["headline"] = "Edited in round %d: %s." % (
                    round_number, card["id"])
        for _ in range(rng.randint(0, 3)):
            serial += 1
            fresh = copy.deepcopy(seed_card)
            fresh.pop("id")
            fresh["part"] = rng.choice(("question", "constraint", "idea"))
            fresh["headline"] = ("Round %d card %d asks which cache layout "
                                 "reads faster." % (round_number, serial))
            if rng.random() < 0.25:
                fresh["id"] = "x-%d" % serial
            cards.insert(rng.randint(0, len(cards)), fresh)
            inserted += 1
        if rng.random() < 0.5:
            rng.shuffle(cards)
        supplied = [c.get("id") for c in cards]
        removed_total += len(gone)
        run = build(project, agent)
        assert run.code == 0, (round_number, run.out)
        stored = read_cards(project)
        ids = [c["id"] for c in stored["cards"]]
        assert len(ids) == len(cards) == len(set(ids)), (round_number, ids)
        for given, issued in zip(supplied, ids):
            if given is not None:
                assert issued == given, (round_number, given, issued)
            else:
                assert issued not in ever, (round_number, issued)
        assert not gone & set(ids), (round_number, gone & set(ids))
        ever |= set(ids)
        assert ever <= set(stored["used_ids"]), (round_number, ever)
        tree = parse_page(read_html(project))
        now = map_card_slides(tree)
        assert set(now) == set(ids), round_number
        for card_id, slide_id in now.items():
            assert slide_of.setdefault(card_id, slide_id) == slide_id, (
                round_number, card_id)
        slides = [s.attrs["data-slide-id"] for s in list_slides(tree)]
        assert len(set(slides)) == len(slides), (round_number, slides)
    assert inserted >= 15 and removed_total >= 8, (inserted, removed_total)


def test_a_removed_cards_id_is_never_issued_again_even_as_the_next_free_number(
        project):
    """Adversarial where: the next id is counted from the cards still listed
    (the highest number plus one), so removing the newest card and adding
    another reissues its id round after round, and every note on the removed
    card lands on the new one."""
    doc = load_cards()
    for card in doc["cards"]:
        del card["id"]
    assert build(project, doc).code == 0
    stored = read_cards(project)
    ever = [c["id"] for c in stored["cards"]]
    assert len(set(ever)) == 5, ever
    base = pick_card(load_cards(), "c-idea")
    for round_number in range(6):
        agent = copy.deepcopy(stored)
        agent.pop("used_ids")
        newest = agent["cards"].pop()
        fresh = copy.deepcopy(base)
        fresh.pop("id")
        fresh["headline"] = "Another idea number %d for the layout." % round_number
        agent["cards"].append(fresh)
        run = build(project, agent)
        assert run.code == 0, run.out
        stored = read_cards(project)
        issued = stored["cards"][-1]["id"]
        assert issued not in ever, (round_number, issued, newest["id"], ever)
        assert issued != newest["id"]
        ever.append(issued)
    agent = copy.deepcopy(stored)
    removed = agent["cards"].pop()
    agent["cards"].append(copy.deepcopy(fresh))
    agent["cards"][-1]["headline"] = "One more idea after the page was lost."
    project.page.unlink()
    assert build(project, agent).code == 0
    last = read_cards(project)["cards"][-1]["id"]
    assert last not in ever and last != removed["id"], (last, ever)


@pytest.mark.parametrize("rounds_ago", [1, 3], ids=["last_round", "three_rounds_ago"])
def test_an_agent_supplied_id_that_a_removed_card_held_is_refused_by_name(
        project, rounds_ago):
    """Adversarial where: the agent gives a new card the id of a card that was
    removed, the builder accepts it, and the notes saved against the removed
    card appear on the new one; or the refusal does not name the id."""
    doc = with_second_finding()
    assert build(project, doc).code == 0, "the first round"
    twin = pick_card(doc, "c-finding-b")
    doc["cards"].remove(twin)
    assert build(project, doc).code == 0, "the round that removes the card"
    for number in range(rounds_ago - 1):
        doc["cards"].append(clone_card(
            pick_card(doc, "c-idea"), "spare%d" % number))
        assert build(project, doc).code == 0, "spare round %d" % number
    before = project.page.read_bytes()
    doc["cards"].append(clone_card(
        pick_card(doc, "c-finding"), "reuse", "c-finding-b"))
    run = build(project, doc)
    assert run.code != 0, run.out
    assert "c-finding-b" in run.out, run.out
    assert "Traceback" not in run.out, run.out
    assert project.page.read_bytes() == before


def test_deck_cards_output_rebuilds_a_page_identical_except_for_its_round(
        project):
    """Adversarial where: the printed card list loses a field, a character or
    an id on the way out, so a revision built from it is not the page that was
    printed; round-trip: build(cards(page)) == page apart from the round."""
    doc = with_second_finding()
    odd = clone_card(pick_card(doc, "c-question"), "odd", "c-odd")
    odd["text"] = ["Tab\there, \"quotes\", 'single', <b>tags</b>, &amp; \u00e9 "
                   "\u65e5\u672c \U0001f600 and a back\\slash."]
    doc["cards"].insert(2, odd)
    assert build(project, doc).code == 0
    first_html = read_html(project)
    first_cards = run_deck(project, "cards", str(project.page)).stdout
    current = json.loads(first_cards)
    expected_round = 1

    def same_but_round(text):
        return re.sub(r'"round": \d+', '"round": N', text)

    for _ in range(3):
        assert build(project, current).code == 0
        expected_round += 1
        html = read_html(project)
        assert same_but_round(html) == same_but_round(first_html)
        printed = run_deck(project, "cards", str(project.page)).stdout
        assert same_but_round(printed) == same_but_round(first_cards)
        current = json.loads(printed)
        assert current["round"] == expected_round


ODD_IDS = [
    ("space", "c a b"),
    ("double_quote", 'c"q'),
    ("angle_brackets", "<c>"),
    ("tag_with_handler", 'c"><img src=x onerror=alert(1)>'),
    ("entity_text", "c&amp;d"),
    ("non_ascii", "c-\u00e9\u65e5"),
    ("trailing_space", "c-t "),
    ("backslash", "c\\d"),
    ("hash_and_slash", "c#d/e"),
    ("apostrophe", "c'd"),
    ("newline", "c\nd"),
]


@pytest.mark.parametrize("name,odd_id", ODD_IDS, ids=[r[0] for r in ODD_IDS])
def test_an_id_with_markup_or_unusual_characters_is_kept_exactly_or_refused(
        project, name, odd_id):
    """Adversarial where: an id carrying a quote, an angle bracket, a space or
    non-ASCII text is altered on its way into the page or the stored list,
    breaks out of its attribute, makes a page that fails its own check, or
    crashes the builder with a traceback."""
    doc = load_cards()
    doc["cards"].insert(2, clone_card(
        pick_card(doc, "c-question"), "odd", odd_id))
    run = build(project, doc)
    assert "Traceback" not in run.out, run.out
    if run.code != 0:
        assert not project.page.exists(), run.out
        assert run.out.strip(), "a refusal that says nothing"
        return
    tree = parse_page(read_html(project))
    assert tree.find_all("img") == [] or all(
        "onerror" not in i.attrs for i in tree.find_all("img"))
    assert not any(a.startswith("on") for n in tree.walk() for a in n.attrs)
    ids = [a.attrs["data-card-id"] for a in list_articles(tree)]
    assert odd_id in ids, ids
    assert len(set(ids)) == len(ids)
    slides = [s.attrs["data-slide-id"] for s in list_slides(tree)]
    assert len(set(slides)) == len(slides), slides
    assert odd_id in stored_ids(project)
    assert check_page(project).code == 0, check_page(project).out


def test_two_cards_with_identical_text_and_no_ids_get_two_ids_and_two_slides(
        project):
    """Adversarial where: ids are derived from the card's content, so two
    cards with identical words share an id and one of them, with its notes,
    disappears or is merged into the other."""
    doc = load_cards()
    twin = clone_card(pick_card(doc, "c-question"), "same")
    again = copy.deepcopy(twin)
    doc["cards"].insert(2, twin)
    doc["cards"].insert(3, again)
    run = build(project, doc)
    assert run.code == 0, run.out
    ids = stored_ids(project)
    assert len(ids) == 7 and len(set(ids)) == 7, ids
    tree = parse_page(read_html(project))
    assert len(list_articles(tree)) == 7
    assert len({s.attrs["data-slide-id"] for s in list_slides(tree)}) == 7
    assert check_page(project).code == 0


@pytest.mark.usefixtures("raised_card_limit")
def test_an_id_given_back_in_a_carried_used_ids_list_is_honoured_without_a_page(
        project):
    """Adversarial where: the retired ids travel only inside the page, so a
    card list built after the page was renamed away or deleted issues an id a
    removed card held."""
    doc = with_second_finding()
    assert build(project, doc).code == 0
    carried = read_cards(project)
    carried["cards"] = [c for c in carried["cards"] if c["id"] != "c-finding-b"]
    fresh = clone_card(pick_card(doc, "c-finding"), "late")
    carried["cards"].append(fresh)
    fresh["part"] = "idea"
    for number in range(1, 8):
        extra = clone_card(pick_card(doc, "c-idea"), "e%d" % number)
        carried["cards"].append(extra)
    project.page.unlink()
    assert build(project, carried).code == 0
    ids = stored_ids(project)
    assert ids.count("c-finding-b") == 0, ids
    assert len(set(ids)) == len(ids)
    assert not set(ids) & {"c-finding-b"}


BAD_TYPES = [
    ("sources_is_a_number", lambda d: pick_card(d, "c-idea").update(sources=5)),
    ("sources_is_true", lambda d: pick_card(d, "c-idea").update(sources=True)),
    ("used_ids_is_null", lambda d: d.update(used_ids=None)),
    ("used_ids_is_a_number", lambda d: d.update(used_ids=5)),
    ("used_ids_is_an_object", lambda d: d.update(used_ids={"c-1": 1})),
    ("a_card_is_null", lambda d: d["cards"].append(None)),
    ("lines_is_a_list", lambda d: pick_card(d, "c-idea").update(lines=[1])),
    ("text_label_is_a_number", lambda d: pick_card(d, "c-idea").update(
        text=[{"label": 3, "text": "x"}])),
]


@pytest.mark.parametrize("name,mutate", BAD_TYPES, ids=[r[0] for r in BAD_TYPES])
def test_a_card_list_with_a_field_of_the_wrong_type_is_an_error_never_a_traceback(
        project, name, mutate):
    """Adversarial where: one field of a hand-edited card list has the wrong
    JSON type (the `deck cards` output carries `used_ids`, which an agent
    edits), so the builder iterates a number or None and dies with a
    traceback instead of naming the field."""
    doc = load_cards()
    mutate(doc)
    run = build(project, doc)
    assert "Traceback" not in run.out, run.out
    if run.code != 0:
        assert run.out.strip()
        assert not project.page.exists()


# ------------------------------------------------------------ --since cases


def committed_round(project):
    doc = with_second_finding()
    assert build(project, doc).code == 0
    return doc, commit_page(project)


def root_commit(project):
    return run_git(project.root, "rev-list", "--max-parents=0", "HEAD")


UNUSABLE_SINCE = [
    ("unknown_hash", lambda p, last: "0" * 40, ("0000000",)),
    ("empty_text", lambda p, last: "", ("--since",)),
    ("looks_like_an_option", lambda p, last: "--force", ("--force",)),
    ("commit_before_the_page_existed", lambda p, last: root_commit(p),
     ("page.html",)),
]


@pytest.mark.parametrize("name,pick,named", UNUSABLE_SINCE,
                         ids=[r[0] for r in UNUSABLE_SINCE])
def test_a_since_that_cannot_be_read_is_an_error_naming_it_and_leaves_the_page_alone(
        project, name, pick, named):
    """Adversarial where: `--since` names nothing usable (an unknown commit,
    an empty value from an unset shell variable, a commit before the page
    existed) and the builder builds without the "Since your last review"
    slide, or writes a new page, so the human loses the change marks without
    being told."""
    doc, last = committed_round(project)
    before = project.page.read_bytes()
    names_before = directory_names(project)
    run = build(project, doc, "--since", pick(project, last))
    assert run.code != 0, run.out
    assert "Traceback" not in run.out, run.out
    for token in named:
        assert token in run.out, (token, run.out)
    assert project.page.read_bytes() == before
    assert directory_names(project) == names_before


def test_since_the_commit_of_the_current_page_lists_nothing_and_marks_nothing(
        project):
    """Adversarial where: comparing a page with the commit it was built at
    reports every card as new or changed (ids or text compared across a
    rebuild that changed nothing), so a human is asked to re-review a page
    that did not change."""
    doc, last = committed_round(project)
    run = build(project, doc, "--since", last)
    assert run.code == 0, run.out
    assert "0 new, 0 changed, 0 removed" in run.out, run.out
    tree = parse_page(read_html(project))
    assert all("data-mark" not in a.attrs for a in list_articles(tree))
    slide = find_since_slide(tree)
    if slide is not None:
        for card in doc["cards"]:
            assert card["headline"] not in squeeze(slide.text())


def test_the_since_slide_names_the_commit_by_hash_even_when_given_a_ref(
        project):
    """Adversarial where: `--since HEAD` writes the word HEAD into the page,
    which names a different commit by the next round; or a branch name is cut
    to seven characters and shown as if it were a hash."""
    doc, last = committed_round(project)
    pick_card(doc, "c-finding")["text"][0]["text"] = "We timed both once."
    run = build(project, doc, "--since", "HEAD")
    assert run.code == 0, run.out
    slide = find_since_slide(parse_page(read_html(project)))
    text = squeeze(slide.text())
    assert last[:7] in text, text
    assert "HEAD" not in text, text


def test_since_after_the_page_and_its_record_were_renamed_follows_or_names_the_rename(
        project):
    """Adversarial where: the page and its record are renamed in one commit
    and `--since <commit before the rename>` finds no page at the new path:
    the build must keep every card id (the renamed page is the previous
    page), and then either follow the rename or refuse naming the commit, never
    fail with a traceback or silently list every card as new."""
    doc, last = committed_round(project)
    run_git(project.root, "mv", RECORD_PATH, ".compass/plans/renamed.md")
    run_git(project.root, "mv", PAGE_PATH, ".compass/plans/renamed.html")
    run_git(project.root, "commit", "-q", "-m", "rename")
    doc["record"] = ".compass/plans/renamed.md"
    pick_card(doc, "c-finding")["text"][0]["text"] = "We timed both once."
    run = build(project, doc, "--since", last)
    renamed = project.root / ".compass/plans/renamed.html"
    assert "Traceback" not in run.out, run.out
    if run.code == 0:
        assert "0 new, 1 changed, 0 removed" in run.out, run.out
    else:
        assert last[:7] in run.out and "renamed" in run.out, run.out
        run = build(project, doc)
        assert run.code == 0, run.out
    printed = run_deck(project, "cards", str(renamed))
    assert {c["id"] for c in json.loads(printed.stdout)["cards"]} == {
        c["id"] for c in doc["cards"]}


def spaced_text(card):
    words = card["text"][0]["text"]
    card["text"][0]["text"] = words.replace(" ", "  ", 1) + " "


def newline_in_text(card):
    words = card["text"][1]["text"]
    card["text"][1]["text"] = words.replace(" ", "\n", 1)


def padded_headline(card):
    card["headline"] = card["headline"] + " "


def attribute_order(card):
    anchor = '<rect x="1" y="1" width="12" height="12"/>'
    assert anchor in card["picture"]
    card["picture"] = card["picture"].replace(
        anchor, '<rect height="12" width="12" y="1" x="1"/>')


def gaps_between_tags(card):
    card["picture"] = "\n  " + card["picture"].replace("><", ">\n  <") + "\n"


WHITESPACE_ROWS = [
    ("doubled_space_and_trailing_space_in_text", spaced_text),
    ("newline_for_a_space_in_text", newline_in_text),
    ("trailing_space_in_headline", padded_headline),
    ("attribute_order_in_the_picture", attribute_order),
    ("gaps_between_picture_tags", gaps_between_tags),
]


@pytest.mark.parametrize("name,mutate", WHITESPACE_ROWS,
                         ids=[r[0] for r in WHITESPACE_ROWS])
def test_a_change_that_only_moves_whitespace_or_attribute_order_is_not_a_change(
        project, name, mutate):
    """Adversarial where: cards are compared as raw strings, so a trailing
    space, a line break or two attributes in another order marks the card
    changed and names its picture as replaced, and the human is told to check
    notes on a card that looks exactly as before."""
    doc, last = committed_round(project)
    card = pick_card(doc, "c-finding")
    mutate(card)
    run = build(project, doc, "--since", last)
    assert run.code == 0, run.out
    assert "0 new, 0 changed, 0 removed" in run.out, run.out
    assert "picture replaced" not in run.out, run.out
    tree = parse_page(read_html(project))
    assert "data-mark" not in find_article(tree, "c-finding").attrs


def test_a_picture_that_differs_only_in_its_element_ids_is_changed_and_named(
        project):
    """Adversarial where: a picture whose diagram ids were renamed (so every
    note anchored to a node or edge by element id loses its place) is treated
    as unchanged because its drawing looks the same."""
    doc, last = committed_round(project)
    card = pick_card(doc, "c-finding")
    renamed = (card["picture"].replace("node-flat", "node-left")
               .replace("node-nested", "node-right"))
    assert renamed != card["picture"]
    card["picture"] = renamed
    run = build(project, doc, "--since", last)
    assert run.code == 0, run.out
    assert "0 new, 1 changed, 0 removed" in run.out, run.out
    assert "picture replaced on card c-finding" in run.out, run.out


# ------------------------------------------------------- hostile card input

HOSTILE_TITLE = "Title </title><script>alert(2)</script> end"
HOSTILE_LINES = [
    "<script>alert(1)</script>",
    "</script><!-- <script> -->",
    'x onload="alert(1)" y',
    "line\u2028separator\u2029end &amp; &lt;b&gt; a]]>b",
    "@@SLIDES@@ @@TITLE@@ @@CARDS_JSON@@",
]


@pytest.fixture(scope="module")
def hostile(tmp_path_factory):
    proj = create_project(tmp_path_factory.mktemp("hostile"))
    doc = load_cards()
    doc["title"] = HOSTILE_TITLE
    pick_card(doc, "c-overview")["headline"] = (
        "You decide whether <script>alert(1)</script> is allowed.")
    pick_card(doc, "c-question")["text"] = list(HOSTILE_LINES)
    finding = pick_card(doc, "c-finding")
    finding["text"][0]["text"] = '<img src=x onerror="alert(1)"> done'
    finding["sources"] = [{"label": "<b>log</b>",
                           "href": 'https://example.test/?a=1&b="2"<c'}]
    run = build(proj, doc)
    return {"project": proj, "doc": doc, "run": run}


def test_hostile_card_text_stays_text_and_the_page_still_passes_the_check(
        hostile):
    """Adversarial where: card text, a headline, the page title or a source
    label holding markup becomes live markup (a second script, an event
    handler, an image that fires an error), or the build refuses text that is
    only words."""
    proj, doc, run = hostile["project"], hostile["doc"], hostile["run"]
    assert run.code == 0, run.out
    html = read_html(proj)
    tree = parse_page(html)
    assert len(tree.find_all("script")) == 2
    assert not any(a.startswith("on") for n in tree.walk() for a in n.attrs)
    assert tree.find_all("img") == []
    titles = [t.text() for t in tree.find_all("title")
              if t.parent.tag == "head"]
    assert titles == [HOSTILE_TITLE]
    article = find_article(tree, "c-question")
    paragraphs = [p.text() for p in article.find_all("p")]
    assert paragraphs == HOSTILE_LINES
    heading = find_article(tree, "c-overview").find_all("h2")[0].text()
    assert heading == pick_card(doc, "c-overview")["headline"]
    labels = [a.text() for a in find_article(tree, "c-finding").find_all("a")]
    assert labels == ["<b>log</b>"]
    assert check_page(proj).code == 0, check_page(proj).out
    stored = json.loads(run_deck(proj, "cards", str(proj.page)).stdout)
    assert pick_card(stored, "c-question")["text"] == HOSTILE_LINES
    assert stored["title"] == HOSTILE_TITLE


def test_the_embedded_card_list_cannot_be_broken_out_of(hostile):
    """Adversarial where: the JSON block keeps a raw `</script>`, `<!--` or
    `<script` from a card, a raw U+2028, or a raw ampersand, so the block ends
    early, a comment swallows the page (the only comment is the sprite's own
    licence notice), or the block reads back different from the list."""
    html = read_html(hostile["project"])
    start = html.index('id="deck-cards">') + len('id="deck-cards">')
    end = html.index("</script>", start)
    block = html[start:end]
    assert "<" not in block and ">" not in block and "&" not in block
    assert "\u2028" not in block and "\u2029" not in block
    assert json.loads(block)["title"] == HOSTILE_TITLE
    assert html.lower().count("</script") == 2
    sprite = (Path(__file__).resolve().parent.parent / "icons" / "build" /
              "sprite.svg").read_text(encoding="utf-8")
    assert html.count("<!--") == sprite.count("<!--")
    assert html.count("-->") == sprite.count("-->")
    assert len(re.findall(r"<script\b", html, re.I)) == 2


PICTURE_HEAD = ('<svg id="p" role="img" aria-label="A drawing" '
                'viewBox="0 0 4 4"%s><title>A drawing</title>'
                '<rect width="1" height="1"/><rect x="2" width="1" '
                'height="1"/><rect y="2" width="1" height="1"/>')
PICTURE_ROWS = [
    ("script_element", PICTURE_HEAD % "" + "<script>alert(1)</script></svg>"),
    ("onload_attribute", PICTURE_HEAD % ' onload="alert(1)"' + "</svg>"),
    ("markup_after_the_svg", PICTURE_HEAD % "" + "</svg><script>alert(1)</script>"),
    ("unbalanced_comment", PICTURE_HEAD % "" + "<!-- </svg>"),
    ("javascript_link", PICTURE_HEAD % "" +
     '<a href="javascript:alert(1)"><text>x</text></a></svg>'),
    ("animation_handler", PICTURE_HEAD % "" +
     '<rect width="1" height="1"><animate onbegin="alert(1)" '
     'attributeName="x" dur="1s"/></rect></svg>'),
    ("iframe_in_foreign_object", PICTURE_HEAD % "" +
     '<foreignObject><iframe srcdoc="&lt;script&gt;alert(1)&lt;/script&gt;">'
     "</iframe></foreignObject></svg>"),
    ("handler_on_an_image", '<img id="p" src="data:image/png;base64,iVBORw0KGgo=" '
     'alt="A drawing" onerror="alert(1)">'),
]


def test_the_plain_picture_the_hostile_rows_are_built_from_builds(project):
    """Adversarial where: the shape the hostile picture rows share is itself
    refused, so every row passes by refusal and proves nothing."""
    doc = load_cards()
    pick_card(doc, "c-idea")["picture"] = (
        PICTURE_HEAD % "" + "</svg>")
    run = build(project, doc)
    assert run.code == 0, run.out


@pytest.mark.parametrize("name,picture", PICTURE_ROWS,
                         ids=[r[0] for r in PICTURE_ROWS])
def test_a_picture_with_active_content_is_refused_or_built_inert(
        project, name, picture):
    """Adversarial where: a card's picture is pasted into the page as given,
    so a script, an event handler, a javascript link, an iframe, markup after
    the svg or an unclosed comment turns the one inert file into a page that
    runs code or swallows the cards after it."""
    doc = load_cards()
    pick_card(doc, "c-idea")["picture"] = picture
    run = build(project, doc)
    assert "Traceback" not in run.out, run.out
    if run.code != 0:
        assert not project.page.exists()
        return
    html = read_html(project)
    outside = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    assert "<!--" not in outside
    tree = parse_page(html)
    assert len(tree.find_all("script")) == 2, [
        s.text()[:40] for s in tree.find_all("script")]
    for node in tree.walk():
        assert node.tag not in ("iframe", "object", "embed", "foreignobject")
        for attr, value in node.attrs.items():
            assert not attr.startswith("on"), (node.tag, attr)
            assert "javascript:" not in re.sub(r"\s", "", value).lower()
    assert len(re.findall(r"<article\b", outside)) == len(doc["cards"])
    assert check_page(project).code == 0


# ----------------------------------------------- atomic and deterministic


def test_a_failing_check_leaves_the_previous_page_untouched_and_no_scratch_file(
        project):
    """Adversarial where: the page is written in place before the check, so a
    failing build leaves the half-checked page where the good one was, or
    leaves a temporary file in the folder; on a first build it leaves a page
    that never passed."""
    failing = load_cards()
    pick_card(failing, "c-idea").pop("picture")
    first = build(project, failing)
    assert first.code == 1, first.out
    assert not project.page.exists()
    assert directory_names(project) == ["page.md"]
    assert build(project, load_cards()).code == 0
    good = project.page.read_bytes()
    names = directory_names(project)
    again = build(project, failing)
    assert again.code == 1, again.out
    assert project.page.read_bytes() == good, "after a missing picture"
    assert directory_names(project) == names, "after a missing picture"
    third = load_cards()
    pick_card(third, "c-finding")["lines"] = "6-99"
    assert build(project, third).code == 1
    assert project.page.read_bytes() == good, "after a source line past the end"
    assert directory_names(project) == names, "after a source line past the end"


def make_fixed_project(base, name):
    """A repository whose record commit has the same hash wherever it lives."""
    root = Path(base) / name / "repo"
    root.mkdir(parents=True)
    run_git(root, "init", "-q")
    record = root / RECORD_PATH
    record.parent.mkdir(parents=True)
    write_text(record, read_fixture("page.md"))
    run_git(root, "add", RECORD_PATH)
    env = clean_environment()
    env.update(GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.test",
               GIT_COMMITTER_NAME="Test",
               GIT_COMMITTER_EMAIL="test@example.test",
               GIT_AUTHOR_DATE="2026-01-02T03:04:05+0000",
               GIT_COMMITTER_DATE="2026-01-02T03:04:05+0000")
    subprocess.run(["git", "-c", "commit.gpgsign=false", "-c",
                    "core.autocrlf=false", "commit", "-q", "-m", "record"],
                   cwd=str(root), env=env, check=True, timeout=60)
    cards_file = root / CARDS_PATH
    cards_file.parent.mkdir(parents=True)
    return Project(root, cards_file, root / PAGE_PATH, record)


def build_with_seed(proj, doc, seed):
    write_text(proj.cards_file, json.dumps(doc, indent=2))
    env = clean_environment(proj.root)
    env["PYTHONHASHSEED"] = seed
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), "deck", "build", str(proj.cards_file)],
        cwd=str(proj.root), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180)
    assert result.returncode == 0, result.stdout + result.stderr
    return proj.page.read_bytes()


def test_the_same_list_builds_the_same_bytes_in_any_folder_under_any_hash_seed(
        tmp_path):
    """Adversarial where: the page holds a timestamp, the build folder, the
    home folder, or an order that depends on set iteration or the hash seed,
    so two builds of one list differ and a diff of the page shows noise."""
    one = make_fixed_project(tmp_path, "first-place-aaaa")
    two = make_fixed_project(tmp_path, "second-spot-bbbb")
    assert run_git(one.root, "rev-parse", "HEAD") == run_git(
        two.root, "rev-parse", "HEAD")
    doc = with_second_finding()
    for card in doc["cards"]:
        if card["part"] == "idea":
            del card["id"]
    first = build_with_seed(one, doc, "1")
    second = build_with_seed(two, doc, "4242")
    assert first == second
    text = first.decode("utf-8")
    assert not re.search(r"\d{4}-\d{2}-\d{2}", text)
    assert not re.search(r"\d{2}:\d{2}:\d{2}", text)
    for folder in (str(tmp_path), str(tmp_path).replace("\\", "/"),
                   os.path.expanduser("~"), "file://"):
        assert folder not in text, folder
    assert (run_deck(one, "cards", str(one.page)).stdout
            == run_deck(two, "cards", str(two.page)).stdout)


# ------------------------------------------------------------ the browser

KEYBOARD_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const input = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const listeners = {};
const events = [];
function classList() {
  const set = new Set();
  return {
    add(c) { set.add(c); }, remove(c) { set.delete(c); },
    contains(c) { return set.has(c); },
    toggle(c, force) {
      const on = force === undefined ? !set.has(c) : !!force;
      if (on) set.add(c); else set.delete(c);
      return on;
    },
    names() { return Array.from(set); },
  };
}
const slides = input.slideIds.map((id) => ({
  classList: classList(),
  getAttribute(name) { return name === "data-slide-id" ? id : null; },
}));
const links = input.slideIds.map(() => ({
  attrs: {},
  setAttribute(k, v) { this.attrs[k] = v; },
  removeAttribute(k) { delete this.attrs[k]; },
}));
const count = { textContent: "" };
global.document = {
  documentElement: { classList: classList() },
  querySelectorAll(selector) {
    if (selector === "section.slide") return slides;
    if (selector === "nav.slides a") return links;
    return [];
  },
  getElementById(id) {
    if (id === "deck-count") return count;
    return { addEventListener() {} };
  },
  addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
  dispatchEvent(event) { events.push(event); },
};
global.window = { location: { hash: input.hash }, scrollTo() {} };
global.history = { replaceState() {} };
global.CustomEvent = class { constructor(type, init) { this.type = type; this.detail = init && init.detail; } };
vm.runInThisContext(input.code);

function press(key, target, extra) {
  const event = Object.assign({
    key, target, altKey: false, ctrlKey: false, metaKey: false,
    defaultPrevented: false, preventDefault() { this.defaultPrevented = true; },
  }, extra || {});
  (listeners.keydown || []).forEach((fn) => fn(event));
  return event;
}
function state() {
  return {
    current: window.deckCurrent(),
    on: slides.filter((s) => s.classList.contains("on")).map((s) => s.getAttribute("data-slide-id")),
    events: events.length,
    last: events.length ? events[events.length - 1].detail.id : null,
  };
}
const plain = { tagName: "DIV" };
const out = { start: state() };
press("ArrowRight", plain);
out.after_right = state();
const typing = {
  textarea: { tagName: "TEXTAREA" }, input: { tagName: "INPUT" },
  select: { tagName: "SELECT" }, editable: { tagName: "DIV", isContentEditable: true },
};
out.typing = {};
Object.keys(typing).forEach((name) => {
  const before = state();
  const prevented = ["ArrowRight", "ArrowLeft", "Home", "End", "PageDown"].map(
    (key) => press(key, typing[name]).defaultPrevented);
  out.typing[name] = { before, after: state(), prevented };
});
const radio = { tagName: "INPUT", getAttribute(name) { return name === "type" ? "radio" : null; } };
const textInput = { tagName: "INPUT", getAttribute(name) { return name === "type" ? "text" : null; } };
out.radio = { before: state() };
out.radio.right_prevented = press("ArrowRight", radio).defaultPrevented;
out.radio.after_right = state();
out.radio.left_prevented = press("ArrowLeft", radio).defaultPrevented;
out.radio.after_left = state();
out.radio.down_prevented = press("ArrowDown", radio).defaultPrevented;
out.radio.up_prevented = press("ArrowUp", radio).defaultPrevented;
out.radio.after_up_down = state();
out.text_input = { before: state(), prevented: press("ArrowRight", textInput).defaultPrevented, after: state() };
const beforeAlt = state();
press("ArrowLeft", plain, { altKey: true });
out.alt = { before: beforeAlt, after: state() };
press("End", plain);
out.end = state();
press("ArrowRight", plain);
out.past_end = state();
press("Home", plain);
out.home = state();
press("ArrowLeft", plain);
out.before_start = state();
window.deckGoTo(input.slideIds[2]);
out.go_to = state();
console.log(JSON.stringify(out));
"""


def run_keyboard(tmp_path, tree, hash_text):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    ids = [s.attrs["data-slide-id"] for s in list_slides(tree)]
    scripts = collect_script_text(tree)
    assert len(scripts) == 1, len(scripts)
    spec = tmp_path / "keyboard-input.json"
    harness = tmp_path / "keyboard-harness.js"
    write_text(spec, json.dumps(
        {"code": scripts[0], "slideIds": ids, "hash": hash_text}))
    write_text(harness, KEYBOARD_HARNESS)
    result = subprocess.run([node, str(harness), str(spec)],
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert result.returncode == 0, result.stderr
    return ids, json.loads(result.stdout)


def test_arrow_keys_move_slides_only_outside_typing_and_expose_the_slide_in_view(
        starting_page, tmp_path):
    """Adversarial where: an arrow key, Home or End typed in a note's textarea
    (or an input, a select, an editable region) moves the slide instead of the
    caret; Alt+Left (browser back) moves a slide; the keys run past either end;
    or the slide in view is not exactly the one `section.slide.on` and the
    `deck:slide` event name, which is how the note layer reads it."""
    ids, out = run_keyboard(tmp_path, starting_page["tree"], "")
    assert out["start"]["current"] == ids[0]
    assert out["start"]["on"] == [ids[0]]
    assert out["after_right"]["current"] == ids[1]
    assert out["after_right"]["on"] == [ids[1]]
    assert out["after_right"]["last"] == ids[1]
    for name, seen in out["typing"].items():
        assert seen["after"] == seen["before"], name
        assert seen["prevented"] == [False] * 5, name
    assert out["alt"]["after"] == out["alt"]["before"]
    assert out["end"]["current"] == ids[-1] and out["end"]["on"] == [ids[-1]]
    assert out["past_end"]["current"] == ids[-1]
    assert out["home"]["current"] == ids[0] and out["home"]["on"] == [ids[0]]
    assert out["before_start"]["current"] == ids[0]
    assert out["go_to"]["current"] == ids[2] and out["go_to"]["on"] == [ids[2]]
    assert out["go_to"]["last"] == ids[2]


def test_a_page_reopened_at_an_address_hash_starts_on_that_slide_even_for_unusual_ids(
        project, tmp_path):
    """Adversarial where: a browser percent-encodes spaces and non-ASCII text
    in `location.hash`, the page compares the encoded text with the slide id,
    finds nothing, and reopens on the first slide instead of the one in view;
    an unknown hash must still open on the first slide."""
    doc = load_cards()
    doc["cards"].insert(2, clone_card(
        pick_card(doc, "c-question"), "odd", "q \u00e9\u65e5"))
    run = build(project, doc)
    assert "Traceback" not in run.out, run.out
    if run.code != 0:
        return
    tree = parse_page(read_html(project))
    ids = [s.attrs["data-slide-id"] for s in list_slides(tree)]
    odd = "slide-q \u00e9\u65e5"
    assert odd in ids, ids
    encoded = "#" + "".join(
        c if c.isascii() and c.isalnum() or c in "-_" else
        "".join("%%%02X" % b for b in c.encode("utf-8")) for c in odd)
    _, opened = run_keyboard(tmp_path, tree, encoded)
    assert opened["start"]["current"] == odd, opened["start"]
    _, unknown = run_keyboard(tmp_path, tree, "#slide-nowhere")
    assert unknown["start"]["current"] == ids[0]


def test_every_colour_variable_the_note_layer_reads_is_defined_and_readable(
        starting_page):
    """Adversarial where: the page defines a colour under another name than
    the layer's first fallback (`--bg`, `--surface`, `--fg`, `--muted`,
    `--border`, `--accent`, `--text-on-accent`, `--good`, `--bad`), so the
    layer paints its notes with system colours on a dark page; or a good, bad
    or muted colour has too little contrast against the page for its words."""
    rules = parse_css(collect_style_text(starting_page["tree"]))
    variables = collect_variables(rules)
    names = ("--bg", "--surface", "--fg", "--muted", "--border", "--accent",
             "--text-on-accent", "--good", "--bad")
    colours = {}
    for name in names:
        assert name in variables, name
        colour = parse_colour(resolve_value(variables[name], variables))
        assert colour is not None, (name, variables[name])
        colours[name] = colour
    for name in ("--fg", "--muted", "--accent", "--good", "--bad"):
        for ground in ("--bg", "--surface"):
            assert measure_contrast(colours[name], colours[ground]) >= 4.5, (
                name, ground)
    assert measure_contrast(colours["--text-on-accent"],
                            colours["--accent"]) >= 4.5
    assert "color-scheme: dark" in collect_style_text(
        starting_page["tree"]).replace("  ", " ")


@pytest.mark.usefixtures("raised_card_limit")
def test_two_hundred_cards_build_in_seconds_into_a_page_of_sane_size(
        project):
    """Adversarial where: the builder or the check is quadratic in the card
    count, or the page stores each card more than a few times, so a long
    review takes minutes to build or opens as a multi-megabyte file."""
    doc = question_clones(load_cards(), 195)
    started = time.monotonic()
    run = build(project, doc)
    elapsed = time.monotonic() - started
    assert run.code == 0, run.out
    assert elapsed < 15, elapsed
    size = project.page.stat().st_size
    assert size < 4000 * 200, size
    assert "200 cards" in run.out, run.out
    tree = parse_page(read_html(project))
    assert len(list_articles(tree)) == 200
    assert len(tree.find_all("nav")[0].find_all("a")) == 200


def test_arrow_keys_on_a_choice_move_slides_and_never_change_the_choice(
        starting_page, tmp_path):
    """Adversarial where: Left or Right pressed on a Yes / No radio changes the
    picked answer (the browser's own radio arrows) instead of moving the
    slide; Up or Down changes the answer; or a text input loses its caret
    keys to the slide."""
    ids, out = run_keyboard(tmp_path, starting_page["tree"], "")
    radio = out["radio"]
    start = ids.index(radio["before"]["current"])
    assert radio["right_prevented"] is True
    assert radio["after_right"]["current"] == ids[start + 1]
    assert radio["left_prevented"] is True
    assert radio["after_left"]["current"] == ids[start]
    assert radio["down_prevented"] is True and radio["up_prevented"] is True
    assert radio["after_up_down"]["current"] == ids[start]
    text_input = out["text_input"]
    assert text_input["prevented"] is False
    assert text_input["after"]["current"] == text_input["before"]["current"]
