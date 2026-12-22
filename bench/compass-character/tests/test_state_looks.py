"""Tests for the looks of Pixel Buddy in `draw.py`: one look for every state
and one animation for every event of the review state list in
`plugin/obsidian/compass-review/machine.js`.

Adversarial themes: a state or event of the table that has no look, or a look
no state or event uses; two items that share a look or a message without the
table proposing the pair; two stills that differ by a mark's colour alone; a
mark that covers an arm; a look that names a part the buddy does not have;
an event that never settles; a new state added with one look and one message;
the three shipped looks and the other designs left as they were.
"""

import itertools
import json
import re
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
DRAW_DIR = TESTS_DIR.parent
if str(DRAW_DIR) not in sys.path:
    sys.path.insert(0, str(DRAW_DIR))

import draw  # noqa: E402

MACHINE_JS = (DRAW_DIR.parents[1] / "plugin" / "obsidian" / "compass-review"
              / "machine.js")
MAJOR_AXES = ("eyes", "mouth", "arms", "rim", "mark", "tone")
MIN_PIXELS_APART = 24
MAX_MESSAGE = 80


def machine():
    text = MACHINE_JS.read_text(encoding="utf-8")
    found = re.search(r"// MACHINE begin\s*const MACHINE = (.*?);\s*"
                      r"// MACHINE end", text, re.DOTALL)
    assert found, "machine.js holds no table"
    return json.loads(found.group(1))


MACHINE = machine()
STATES = [("state_%s_%s" % (s["part"], s["id"]), s)
          for s in MACHINE["states"]]
EVENTS = [("event_%s_%s" % (e["part"], e["id"]), e)
          for e in MACHINE["events"]]
ITEMS = STATES + EVENTS


def axes(look):
    step = draw.STATE_LOOKS[look].steps[draw.STATE_LOOKS[look].still]
    pose = step.pose
    return {"eyes": pose.eyes, "mouth": pose.mouth, "arms": pose.arms,
            "rim": pose.rim, "mark": pose.mark, "tone": pose.tone,
            "heading": step.heading, "slot": pose.slot, "lift": pose.lift,
            "lean": pose.lean}


# ----- the table and the looks name each other

def test_the_table_has_46_states_and_77_events():
    assert (len(STATES), len(EVENTS)) == (46, 77)


@pytest.mark.parametrize("look_id,item", ITEMS, ids=[i for i, _ in ITEMS])
def test_every_state_and_event_names_a_look_that_draw_py_defines(look_id,
                                                                  item):
    assert item["look"] == look_id
    assert look_id in draw.STATE_LOOKS
    assert item["look"] in MACHINE["looks"]


def test_draw_py_defines_no_look_the_table_does_not_use():
    assert set(draw.STATE_LOOKS) == {look for look, _ in ITEMS}
    assert set(MACHINE["looks"]) == set(draw.STATE_LOOKS)


def test_a_look_is_shared_only_by_a_pair_the_table_proposes():
    users = {}
    for look_id, item in ITEMS:
        users.setdefault(item["look"], []).append(look_id)
    proposed = {frozenset(pair) for pair in [p["looks"] for p in MACHINE["decided_pairs"]]}
    for look, items in users.items():
        if len(items) > 1:
            assert frozenset(items) in proposed, (look, items)
    for pair in proposed:
        assert len(pair) == 2
        assert pair <= {look_id for look_id, _ in ITEMS}


def test_every_proposed_pair_names_two_items_with_different_messages():
    messages = {look_id: item["message"] for look_id, item in ITEMS}
    for first, second in [p["looks"] for p in MACHINE["decided_pairs"]]:
        assert messages[first] != messages[second]


# ----- the words

def test_every_message_is_its_own_short_plain_sentence():
    seen = {}
    for look_id, item in ITEMS:
        text = item["message"]
        assert text and len(text) <= MAX_MESSAGE, look_id
        assert text.isascii(), look_id
        assert not re.search("[\u2013\u2014]", text), look_id
        assert text.endswith("."), (look_id, text)
        assert text not in seen, "%s repeats %s" % (look_id, seen[text])
        seen[text] = look_id


def test_no_message_is_a_placeholder_line():
    for look_id, item in ITEMS:
        assert not item["message"].lower().startswith("placeholder"), look_id
        assert "TODO" not in item["message"], look_id


# ----- the pictures

@pytest.mark.parametrize("look_id", sorted(draw.STATE_LOOKS))
def test_every_still_is_a_32_grid_of_palette_letters(look_id):
    rows = draw.look_rows(look_id)
    assert len(rows) == 32 and all(len(row) == 32 for row in rows)
    assert set("".join(rows)) - {"."} <= set(draw.PALETTE)


def test_no_two_stills_look_alike():
    ids = sorted(draw.STATE_LOOKS)
    rows = {look: draw.look_rows(look) for look in ids}
    assert len({tuple(r) for r in rows.values()}) == len(ids)
    for first, second in itertools.combinations(ids, 2):
        a, b = axes(first), axes(second)
        apart = sum(a[name] != b[name] for name in MAJOR_AXES)
        pixels = sum(ca != cb for ra, rb in zip(rows[first], rows[second])
                     for ca, cb in zip(ra, rb))
        assert apart >= 2, "%s and %s differ in %d part" % (
            first, second, apart)
        assert pixels >= MIN_PIXELS_APART, "%s and %s differ by %d pixels" % (
            first, second, pixels)


def test_a_look_that_differs_by_one_part_is_refused_by_the_check_above():
    base = draw.STATE_LOOKS["state_send_idle"]
    twin = base.steps[0].pose._replace(mouth="smile")
    other = draw.look_rows(base)
    changed = draw.look_rows(draw.Look(
        "x", "state", "x", (draw.Step(twin, 90, 1000),), False, 0, ""))
    assert sum(a != b for ra, rb in zip(other, changed)
               for a, b in zip(ra, rb)) < MIN_PIXELS_APART


@pytest.mark.parametrize("look_id", sorted(draw.STATE_LOOKS))
def test_a_mark_never_covers_an_arm(look_id):
    for step in draw.STATE_LOOKS[look_id].steps:
        covered = (draw._mark_of(step.pose).painted()
                   & draw._arms_of(step.pose).painted())
        assert not covered, look_id


@pytest.mark.parametrize("look_id", sorted(draw.STATE_LOOKS))
def test_every_mark_pixel_shows_in_the_still(look_id):
    look = draw.STATE_LOOKS[look_id]
    pose = look.steps[look.still].pose
    mark = draw._mark_of(pose)
    rows = draw.look_rows(look_id)
    for x, y in mark.painted():
        assert rows[y][x] == mark.get(x, y), (look_id, x, y)


# ----- the motion

def test_a_state_loops_and_an_event_plays_once_and_holds_its_reaction():
    for look_id, look in draw.STATE_LOOKS.items():
        assert look.id == look_id and look.steps
        assert all(step.ms > 0 for step in look.steps)
        if look.kind == "state":
            assert look.loop is (len(look.steps) > 1), look_id
            assert look.still == 0
        else:
            assert look.loop is False
            assert look.still == len(look.steps) - 1
            assert look.steps[-1].ms == draw.HOLD_MS
            assert 1 < len(look.steps) <= 26


def test_every_pose_stays_inside_the_grid():
    for look in draw.STATE_LOOKS.values():
        for index in range(len(look.steps)):
            rows = draw.look_rows(look, index)
            assert len(rows) == 32 and all(len(r) == 32 for r in rows)
            assert any(rows[y][x] != "." for y in range(32)
                       for x in range(32))


def test_the_heading_of_every_step_is_a_multiple_of_15():
    for look in draw.STATE_LOOKS.values():
        for step in look.steps:
            assert step.heading % 15 == 0, look.id


def test_a_working_state_turns_the_arrow_through_a_full_circle():
    look = draw.STATE_LOOKS["state_send_working"]
    assert sorted({step.heading % 360 for step in look.steps}) == list(
        range(0, 360, 15))
    assert len({step.pose for step in look.steps}) == 1


# ----- a name for each look

def test_every_look_has_a_plain_name_of_at_most_three_words():
    for look in draw.STATE_LOOKS.values():
        words = look.name.split()
        assert 1 <= len(words) <= 3, look.id
        assert look.name.isascii() and "_" not in look.name


# ----- one look for a new state or event

def test_a_new_state_is_one_look_and_one_message(monkeypatch):
    monkeypatch.setattr(draw, "STATE_LOOKS", dict(draw.STATE_LOOKS))
    draw.state_look("send.fresh", "Fresh", "wide smile wl white excl@tr",
                    "wobble")
    look = draw.STATE_LOOKS["state_send_fresh"]
    assert look.kind == "state" and look.loop
    assert look.name == "Fresh"
    assert len(draw.look_rows("state_send_fresh")) == 32


def test_a_new_event_is_one_look_and_one_message(monkeypatch):
    monkeypatch.setattr(draw, "STATE_LOOKS", dict(draw.STATE_LOOKS))
    draw.event_look("send.fresh_event", "Fresh event",
                    "star smile wl white excl@tr", "hop")
    look = draw.STATE_LOOKS["event_send_fresh_event"]
    assert look.kind == "event" and not look.loop
    assert draw.look_id("event", "send", "fresh_event") == look.id


def test_a_look_defined_twice_is_refused(monkeypatch):
    monkeypatch.setattr(draw, "STATE_LOOKS", dict(draw.STATE_LOOKS))
    with pytest.raises(ValueError, match="defined twice"):
        draw.state_look("send.idle", "Again", "dot flat down white none")


@pytest.mark.parametrize("recipe,problem", [
    ("blank flat down white none", "unknown eyes"),
    ("dot gaping down white none", "unknown mouth"),
    ("dot flat flailing white none", "unknown arms"),
    ("dot flat down mauve none", "unknown rim"),
    ("dot flat down white sparkle", "unknown mark"),
    ("dot flat down white none tone=plaid", "unknown tone"),
    ("dot flat down white excl@middle", "unknown slot"),
    ("dot flat cheer white ques@tl", "covers the arms"),
])
def test_a_look_naming_a_part_the_buddy_lacks_is_refused(monkeypatch, recipe,
                                                         problem):
    monkeypatch.setattr(draw, "STATE_LOOKS", dict(draw.STATE_LOOKS))
    with pytest.raises(ValueError, match=problem):
        draw.state_look("send.bad", "Bad", recipe)
    assert "state_send_bad" not in draw.STATE_LOOKS


def test_an_unknown_motion_is_refused(monkeypatch):
    monkeypatch.setattr(draw, "STATE_LOOKS", dict(draw.STATE_LOOKS))
    with pytest.raises(ValueError, match="unknown move"):
        draw.state_look("send.bad", "Bad", "dot flat down white none",
                        "hop")
    with pytest.raises(ValueError, match="unknown move"):
        draw.event_look("send.bad", "Bad", "dot flat down white none",
                        "bob")


# ----- what stays as it was

def test_the_three_shipped_looks_and_the_other_designs_are_unchanged():
    assert draw.LOOKS == ("working", "done", "waiting")
    assert set(draw.STATE_LOOKS).isdisjoint(draw.LOOKS)
    assert "pixel_buddy" in draw.VARIANTS
    assert len(draw.sprite("pixel_buddy", "done")) == 32


def test_no_two_looks_share_a_name():
    names = [look.name for look in draw.STATE_LOOKS.values()]
    assert len(set(names)) == len(names)
