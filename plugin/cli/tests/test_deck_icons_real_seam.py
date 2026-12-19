"""`compass deck build` against the real `iconlib` and the shipped sprite.

The page embeds the shipped sprite once, names real symbol ids in its
`data-icons` map, passes `deck check`, and shows a card part the icon list does
not hold as its word alone. A missing or stale sprite gives a page of words
alone and one warning that names `compass icons build`. No stand-in `iconlib`
is used; a copy of the command line has its sprite damaged. No test opens a
connection.
"""

import json
import re
import shutil
import sys

import pytest

from .test_deck_build import (
    CLI_DIR,
    ICON_MEANINGS,
    build,
    check_page,
    create_project,
    has_class,
    list_articles,
    load_cards,
    parse_page,
    read_html,
    squeeze,
)
from .test_deck_check import write_text

sys.path.insert(0, str(CLI_DIR))

SHIPPED_SPRITE = CLI_DIR / "icons" / "build" / "sprite.svg"
SYMBOL_IDS = re.compile(r'<symbol id="([^"]+)"')
PART_WORD = {"overview": "Overview", "question": "Question",
             "finding": "Finding", "constraint": "Constraint",
             "idea": "Idea", "sources": "Sources"}


@pytest.fixture
def project(tmp_path):
    return create_project(tmp_path)


def shipped_symbols():
    return SYMBOL_IDS.findall(SHIPPED_SPRITE.read_text(encoding="utf-8"))


def copy_with_damage(base, name, damage):
    """A copy of the command line whose built sprite `damage` has changed."""
    target = base / name
    shutil.copytree(CLI_DIR, target, ignore=shutil.ignore_patterns(
        "tests", "__pycache__", "*.pyc"))
    damage(target / "icons" / "build" / "sprite.svg")
    return target / "compass"


def remove_sprite(path):
    path.unlink()


def redraw_a_symbol(path):
    text = path.read_text(encoding="utf-8")
    write_text(path, text.replace(' d="', ' d="M0 0h1 ', 1))


def kickers(tree):
    return [s for s in tree.find_all("p") if has_class(s, "kicker")]


def test_the_real_build_embeds_the_shipped_sprite_once_and_maps_real_ids(
        project):
    """Adversarial where: a real build fails for a meaning the list lacks,
    embeds the sprite twice or not at all, or maps a meaning to an id the
    sprite does not hold."""
    import iconlib
    run = build(project, load_cards())
    assert run.code == 0, run.out
    assert not [line for line in run.stdout.splitlines()
                if line.startswith("warning:") and "icon" in line], run.out
    html = read_html(project)
    tree = parse_page(html)
    held = shipped_symbols()
    assert held
    page_symbols = [n.attrs["id"] for n in tree.find_all("symbol")]
    assert sorted(page_symbols) == sorted(held)
    assert len(page_symbols) == len(set(page_symbols))
    maps = [n.attrs["data-icons"] for n in tree.walk()
            if "data-icons" in n.attrs]
    assert len(maps) == 1, maps
    mapping = json.loads(maps[0])
    assert set(mapping) == set(ICON_MEANINGS)
    for meaning, symbol in mapping.items():
        assert symbol == iconlib.icon_id(meaning.replace(" ", "-"))
        assert symbol in held
    assert tree.find_all("img") == []
    for use in tree.find_all("use"):
        href = use.attrs.get("href", "")
        assert href.startswith("#") and href[1:] in held, href


def test_the_real_page_passes_deck_check(project):
    """Adversarial where: the embedded sprite or the icon map makes the page
    fail the checker it is built to pass."""
    assert build(project, load_cards()).code == 0
    run = check_page(project)
    assert run.code == 0, run.out
    assert "problem:" not in run.out


def test_a_part_the_list_does_not_name_shows_its_word_alone(project):
    """Adversarial where: a card part with no icon meaning (overview,
    question, finding, constraint, sources) fails the build, or draws an icon
    in place of its word, or loses its word."""
    doc = load_cards()
    parts = {c["part"] for c in doc["cards"]}
    assert {"overview", "question", "finding"} <= parts
    run = build(project, doc)
    assert run.code == 0, run.out
    assert "no meaning" not in run.out
    tree = parse_page(read_html(project))
    words = {squeeze(k.text()) for k in kickers(tree)}
    for part in parts:
        assert PART_WORD[part] in words, (part, words)
    for kicker in kickers(tree):
        assert kicker.find_all("svg") == [], kicker.text()
        assert kicker.find_all("use") == [], kicker.text()
    assert len(kickers(tree)) == len(list_articles(tree))


@pytest.mark.parametrize("damage", [remove_sprite, redraw_a_symbol],
                         ids=["missing", "stale"])
def test_a_missing_or_stale_sprite_gives_words_alone_and_one_warning(
        project, tmp_path, damage):
    """Adversarial where: a missing or stale sprite fails the page, leaves a
    sprite, `use` or `data-icons` map behind, drops a word, stays silent, or
    warns without naming the command that repairs it."""
    launcher = copy_with_damage(tmp_path, "damaged", damage)
    run = build(project, load_cards(), launcher=launcher)
    assert run.code == 0, run.out
    assert "Traceback" not in run.out, run.out
    warnings = [line for line in run.stdout.splitlines()
                if line.startswith("warning:") and "icon" in line]
    assert len(warnings) == 1, run.out
    assert "compass icons build" in warnings[0]
    html = read_html(project)
    tree = parse_page(html)
    assert tree.find_all("symbol") == []
    assert tree.find_all("use") == []
    assert tree.find_all("img") == []
    assert "data-icons" not in html
    words = {squeeze(k.text()) for k in kickers(tree)}
    assert {PART_WORD[a.attrs["data-part"]]
            for a in list_articles(tree)} <= words
    assert check_page(project).code == 0
