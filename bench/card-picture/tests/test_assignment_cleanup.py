"""Assignment tests: which kind of flaw a card is given.

Adversarial theme: a card that can carry one kind of flaw only is given the
other kind, which `plant_flaw` would refuse, stopping the build for a seed.
"""

from card_picture_helpers import load_module

IDS = ["c%02d" % n for n in range(1, 13)]


def mixed_carries():
    """Four cards carrying a number only, four a dropped item only, four both."""
    carries = {}
    for n, card_id in enumerate(IDS):
        carries[card_id] = (("number",), ("step",), ("number", "step"))[n // 4]
    return carries


def test_every_flawed_card_is_given_a_kind_it_can_carry_and_each_half_holds_its_quarter():
    build = load_module("build_cards")
    carries = mixed_carries()
    for seed in range(60):
        assignment = build.make_assignment(IDS, seed, carries)
        flawed = [entry for entry in assignment["cards"] if entry["flaw"]]
        for entry in flawed:
            assert entry["flaw"] in carries[entry["id"]], (seed, entry)
        for shown in (True, False):
            arm = [entry for entry in assignment["cards"] if entry["picture"] is shown]
            assert len(arm) == 6, seed
            assert sum(bool(entry["flaw"]) for entry in arm) == 3, seed


def test_a_half_with_too_few_capable_cards_flaws_every_capable_card_before_any_other():
    """Only two cards can carry a flaw; whichever half they fall in, they are
    flawed with a kind they carry, so the only refused cards are the ones no
    assignment could have served."""
    build = load_module("build_cards")
    carries = {card_id: () for card_id in IDS}
    carries["c03"] = ("step",)
    carries["c09"] = ("number",)
    for seed in range(60):
        assignment = build.make_assignment(IDS, seed, carries)
        by_id = {entry["id"]: entry for entry in assignment["cards"]}
        assert by_id["c03"]["flaw"] == "step", seed
        assert by_id["c09"]["flaw"] == "number", seed
