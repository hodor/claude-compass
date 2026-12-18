"""The drawings of the default cards: each card is drawn by its own drawer,
names only words of its own text, holds few words, and changes with a planted
flaw the way its text does."""

import random
import re

import pytest

from card_picture_helpers import load_module, read_picture, tokens

DEFAULT_IDS = ["c%02d" % n for n in range(1, 13)]


@pytest.fixture(scope="module")
def module():
    return load_module("build_cards")


def _flawed(module, card, flaw, seed):
    return module.plant_flaw(card, flaw, random.Random("%s:%s" % (seed, card["id"])))


def _shown_words(card):
    return set(tokens(" ".join([card["headline"]] + list(card["text"]))))


def _drawn_words(picture):
    return " ".join(re.findall(r"<text\b[^>]*>([^<]*)</text>", picture))


def _labels(picture):
    return re.findall(r"<text\b[^>]*>([^<]*)</text>", picture)


def test_every_default_card_has_its_own_drawer(module):
    """Adversarial where: a card falling back to the generic drawing draws its
    sentences in boxes, the picture that fails."""
    source = module.default_source()
    shapes = {card["id"]: source["design"][card["id"]]["shape"] for card in source["cards"]}
    assert sorted(shapes) == DEFAULT_IDS
    for card_id, shape in shapes.items():
        assert shape in module.DRAWERS, card_id
    assert 'aria-label="' in source["overview"]["picture"]
    assert len(_labels(source["overview"]["picture"])) >= 3


@pytest.mark.parametrize("seed", [570, 1, 99])
def test_a_drawing_names_only_words_of_its_own_card_and_no_label_is_a_sentence(module, seed):
    """Adversarial where: a drawing of a flawed card that still names a dropped
    step or the true number shows what the text hides, and a label of more
    than three words is a sentence in a box; for every card, clean and with
    either flaw it may carry, every drawn word is a word of that version."""
    source = module.default_source()
    for card in source["cards"]:
        shape = source["design"][card["id"]]["shape"]
        versions = [card] + [_flawed(module, card, flaw, seed)
                             for flaw in source["design"][card["id"]]["flaws"]]
        for version in versions:
            picture = module._picture(card["id"], version, shape)
            drawn = set(tokens(_drawn_words(picture)))
            assert drawn, card["id"]
            assert drawn <= _shown_words(version), (card["id"], sorted(drawn - _shown_words(version)))
            _, name = read_picture(picture)
            assert set(tokens(name)) <= _shown_words(version), card["id"]
            for label in _labels(picture):
                assert len(label.split()) <= 3, (card["id"], label)


@pytest.mark.parametrize("seed", [570, 1, 99, 2024])
def test_a_planted_flaw_changes_the_drawing(module, seed):
    """Adversarial where: a drawer that ignores the card's number or items
    draws the clean card for a flawed one, so the picture cannot help find the
    flaw and quietly states the right answer."""
    source = module.default_source()
    for card in source["cards"]:
        shape = source["design"][card["id"]]["shape"]
        clean = module._picture(card["id"], card, shape)
        for flaw in source["design"][card["id"]]["flaws"]:
            flawed = module._picture(card["id"], _flawed(module, card, flaw, seed), shape)
            body = lambda svg: re.sub(r'aria-label="[^"]*"|<title>.*?</title>', "", svg)
            assert body(flawed) != body(clean), (card["id"], flaw)
