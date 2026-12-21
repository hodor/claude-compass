"""Tests for `export_character.py`: the review pages' character.js holds the
art of every state and event look exactly as draw.py draws it, and the deck
pictures' three looks (plugin/cli/compassapi/character_looks.json) are Pixel
Buddy exactly as draw.py draws and animates it.

Adversarial themes: character.js or the deck file edited by hand or left behind
after draw.py changes; a frame of the arrow cut at the wrong cell or missing a
heading; a heading order, a duration or a blink that differs from draw.py; a
palette letter whose colour drifts; a rewrite that touches the code around the
data; a check that passes while one of the two files is stale.
"""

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
import export_character  # noqa: E402

VARIANT = "pixel_buddy"
SOURCE = export_character.CHARACTER_JS.read_text(encoding="utf-8")
DECK = json.loads(export_character.DECK_JSON.read_text(encoding="utf-8"))
ART = DECK["art"]


def compose(look, heading):
    """A look at a heading as rows of letters, put together from the shipped
    data the way character.js draws it: body, arrow, face, mark."""
    size = ART["grid"]
    rows = [["."] * size for _ in range(size)]
    data = ART["looks"][look]
    ox, oy = data["disc"]
    layers = [(data["under"], 0, 0), (ART["arrow"][str(heading)], ox, oy),
              (data["face"], 0, 0)]
    if data["mark"]:
        layers.append((data["mark"], 0, 0))
    for grid, dx, dy in layers:
        for y, row in enumerate(grid):
            for x, char in enumerate(row):
                if char != ".":
                    rows[y + dy][x + dx] = char
    return ["".join(row) for row in rows]


def test_character_js_holds_what_the_exporter_writes_today():
    assert export_character.written(SOURCE) == SOURCE, (
        "run python bench/compass-character/export_character.py")
    assert SOURCE == export_character.preview_text()
    assert export_character.main(["--check"]) == 0


def test_the_deck_file_holds_what_the_exporter_writes_today():
    text = export_character.DECK_JSON.read_text(encoding="utf-8")
    assert text == export_character.deck_text()
    assert DECK["looks"] == list(draw.LOOKS)
    assert set(DECK["names"]) == set(draw.LOOKS)


def test_character_js_draws_every_state_and_event_look_and_no_other():
    art = export_character.looks_art()
    assert set(art["looks"]) == set(draw.STATE_LOOKS)
    assert len(art["looks"]) == 116
    assert re.search(r"const ART = ", SOURCE)
    assert "title: id" in SOURCE and "playEvent" in SOURCE


def test_the_check_names_a_stale_character_js(monkeypatch, tmp_path, capsys):
    stale = tmp_path / "character.js"
    stale.write_text(SOURCE.replace('"grid": 32', '"grid": 16', 1),
                     encoding="utf-8")
    monkeypatch.setattr(export_character, "CHARACTER_JS", stale)
    assert export_character.main(["--check"]) == 1
    assert "character.js" in capsys.readouterr().out


def test_the_check_names_a_stale_deck_file(monkeypatch, tmp_path, capsys):
    stale = tmp_path / "character_looks.json"
    stale.write_text(json.dumps(DECK), encoding="utf-8")
    monkeypatch.setattr(export_character, "DECK_JSON", stale)
    assert export_character.main(["--check"]) == 1
    assert "character_looks.json" in capsys.readouterr().out


def test_writing_brings_both_files_up_to_date(monkeypatch, tmp_path):
    js, deck = tmp_path / "character.js", tmp_path / "character_looks.json"
    js.write_text(SOURCE.replace('"grid": 32', '"grid": 16', 1),
                  encoding="utf-8")
    deck.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(export_character, "CHARACTER_JS", js)
    monkeypatch.setattr(export_character, "DECK_JSON", deck)
    assert export_character.main([]) == 0
    assert js.read_text(encoding="utf-8") == SOURCE
    assert deck.read_text(encoding="utf-8") == export_character.deck_text()
    assert export_character.main(["--check"]) == 0


@pytest.mark.parametrize("look", draw.LOOKS)
def test_every_step_of_every_look_equals_draw_py(look):
    headings = ART["looks"][look]["headings"]
    assert headings
    for heading in set(headings):
        assert compose(look, heading) == draw.sprite(VARIANT, look, heading), (
            "%s at %d differs from draw.py" % (look, heading))


def test_the_grid_is_draw_py_grid():
    assert ART["grid"] == draw.grid_size(VARIANT) == 32
    for look, data in ART["looks"].items():
        for key in ("under", "face", "mark"):
            for row in data[key] or ():
                assert len(row) == ART["grid"], (look, key)
        assert len(data["under"]) == len(data["face"]) == ART["grid"]
    for rows in ART["arrow"].values():
        assert len(rows) == 16 and all(len(row) == 16 for row in rows)


def test_the_headings_durations_and_blinks_are_draw_py_animation():
    looks = ART["looks"]
    assert looks["working"]["headings"] == [h % 360 for h in
                                            draw.SPIN_HEADINGS]
    assert looks["working"]["seconds"] == draw.SPIN_SECONDS
    assert looks["waiting"]["headings"] == [h % 360 for h in
                                            draw.WOBBLE_HEADINGS]
    assert looks["waiting"]["seconds"] == draw.WOBBLE_SECONDS
    assert looks["done"]["headings"] == [draw.LOOK_HEADING["done"]] == [0]
    assert looks["done"]["seconds"] is None
    assert looks["working"]["mark"] is None and looks["working"]["blink"] is None
    for look in ("done", "waiting"):
        values, seconds = draw.MARK_BLINK[look]
        assert looks[look]["blink"] == {
            "values": ";".join(str(v) for v in values), "seconds": seconds}
    needed = {str(h) for data in looks.values() for h in data["headings"]}
    assert set(ART["arrow"]) == needed


def test_the_svg_draw_py_animates_plays_the_same_headings_in_the_same_order():
    for look in ("working", "waiting"):
        svg = draw.needle_frames(VARIANT, look)
        frames = re.findall(r'data-heading="(\d+)"[^>]*>.*?values="([^"]+)"',
                            svg)
        steps = len(frames[0][1].split(";"))
        played = [next(int(h) for h, values in frames
                       if values.split(";")[step] == "1")
                  for step in range(steps)]
        assert played == ART["looks"][look]["headings"]


def test_the_palette_is_draw_py_palette_for_every_letter_used():
    used = set()
    for data in ART["looks"].values():
        for key in ("under", "face", "mark"):
            for row in data[key] or ():
                used.update(row)
    for rows in ART["arrow"].values():
        for row in rows:
            used.update(row)
    used.discard(".")
    assert set(ART["palette"]) == used
    for letter, colour in ART["palette"].items():
        assert colour == draw.PALETTE[letter]


def test_a_stale_art_block_is_rewritten_and_nothing_around_it_changes():
    stale = SOURCE.replace('"grid": 32', '"grid": 16', 1)
    assert stale != SOURCE
    assert export_character.written(stale) == SOURCE
    before, block, after = export_character._split(SOURCE)
    assert block.startswith("  // ART begin\n  const ART = {")
    assert block.endswith("};\n  // ART end\n")
    assert "function create" in after and "const LOOKS" in after


def test_an_arrow_pixel_outside_its_disc_is_refused(monkeypatch):
    real = draw.needle_canvas

    def stray(variant, look, heading):
        canvas = real(variant, look, heading)
        canvas.put([(0, 0)], "n")
        return canvas

    monkeypatch.setattr(draw, "needle_canvas", stray)
    with pytest.raises(ValueError, match="leaves its disc"):
        export_character.art()
