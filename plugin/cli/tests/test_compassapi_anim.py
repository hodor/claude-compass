"""Tests for `compassapi.anim`: the strings it returns are valid, honour
reduced motion, fetch nothing, and carry the data of the shipped layer."""

import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from compassapi import anim  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
CHARACTER_JS = (REPO / "plugin" / "obsidian" / "compass-review" /
                "character.js").read_text(encoding="utf-8")
NOTES_JS = (REPO / "plugin" / "obsidian" / "compass-review" /
            "notes.js").read_text(encoding="utf-8")
LOOKS = ("working", "done", "waiting")
SVG = "{http://www.w3.org/2000/svg}"
REDUCED = "prefers-reduced-motion"
NETWORK = re.compile(r"https?:|//[a-z0-9.-]+\.[a-z]|url\(|@import|href=|src=",
                     re.IGNORECASE)


def read_block(name):
    """The text of `const <name> = ...;` in character.js, found without the
    code under test."""
    start = CHARACTER_JS.index("const %s = " % name)
    return CHARACTER_JS[start:CHARACTER_JS.index("\n  const ", start + 1)]


def read_rows(text):
    """Every 16-cell grid row (letters and dots) inside `text`, in order."""
    return re.findall(r'"([.A-Za-z]{16})"', text)


def collect_cells(grid_rows):
    """`{(x, y): letter}` for the non-clear cells of grid rows."""
    return {(x, y): ch for y, row in enumerate(grid_rows)
            for x, ch in enumerate(row) if ch != "."}


def read_face_rows(look):
    """The 16 rows of one look's face, from the FACE block."""
    text = read_block("FACE")
    start = text.index("%s: [" % look)
    return read_rows(text[start:text.index("]", start)])


def read_mark_rows(look):
    """The 16 rows of one look's mark, from the MARK block."""
    text = read_block("MARK")
    start = text.index("%s: [" % look)
    return read_rows(text[start:text.index("]", start)])


def read_palette():
    """`{letter: colour}` from the PALETTE block."""
    return dict(re.findall(r'(\w): "(#[0-9a-f]{6})"', read_block("PALETTE")))


def collect_painted(svg_text, skip=()):
    """`{(x, y): colour}` painted by the rects of an SVG string, leaving out
    groups whose data-part is in `skip` and the hidden still copies."""
    root = ET.fromstring(svg_text)
    found = {}

    def walk(node, fill, hidden):
        part = node.get("data-part")
        fill = node.get("fill", fill)
        if part in skip or node.get("class") == "cn-still":
            hidden = True
        if node.tag == SVG + "rect" and not hidden:
            for dx in range(int(node.get("width"))):
                found[(int(node.get("x")) + dx, int(node.get("y")))] = fill
        for child in node:
            walk(child, fill, hidden)

    walk(root, None, False)
    return found


# ----- the character

@pytest.mark.parametrize("look", LOOKS)
def test_each_look_is_well_formed_svg_with_a_name_and_a_viewbox(look):
    root = ET.fromstring(anim.character(look))
    assert root.tag == SVG + "svg"
    assert root.get("viewBox") == "0 0 16 16"
    assert root.get("role") == "img"
    assert root.get("aria-label").startswith("Compass character")
    assert root.get("focusable") == "false"


@pytest.mark.parametrize("look", LOOKS)
def test_the_body_and_face_pixels_equal_the_grids_in_character_js(look):
    colours = read_palette()
    under = read_rows(read_block("UNDER"))
    assert len(under) == 16
    expected = {}
    for grid in (under, read_face_rows(look)):
        for xy, letter in collect_cells(grid).items():
            expected[xy] = colours[letter]
    assert collect_painted(anim.character(look), skip=("needle", "mark")) == expected


def collect_part(svg_text, part):
    """`{(x, y): colour}` painted inside the group whose data-part is `part`."""
    root = ET.fromstring(svg_text)
    group = next(g for g in root.iter(SVG + "g") if g.get("data-part") == part)
    got = {}
    for fill_group in group.findall(SVG + "g"):
        for rect in fill_group.findall(SVG + "rect"):
            for dx in range(int(rect.get("width"))):
                got[(int(rect.get("x")) + dx, int(rect.get("y")))] = fill_group.get("fill")
    return got


@pytest.mark.parametrize("look", LOOKS)
def test_the_needle_cells_equal_the_needle_grid(look):
    colours = read_palette()
    needle = collect_cells(read_rows(read_block("NEEDLE")))
    expected = {xy: colours[ch] for xy, ch in needle.items()}
    assert collect_part(anim.character(look), "needle") == expected


@pytest.mark.parametrize("look", ("done", "waiting"))
def test_the_mark_cells_equal_the_mark_grid(look):
    colours = read_palette()
    expected = {xy: colours[ch] for xy, ch in collect_cells(read_mark_rows(look)).items()}
    assert collect_part(anim.character(look), "mark") == expected


@pytest.mark.parametrize("look", ("done", "waiting"))
def test_the_still_mark_paints_the_same_cells_as_the_animated_mark(look):
    text = anim.character(look)
    assert collect_part(text, "mark-still") == collect_part(text, "mark")


def test_working_has_no_mark():
    root = ET.fromstring(anim.character("working"))
    assert not [g for g in root.iter(SVG + "g")
                if g.get("data-part") in ("mark", "mark-still")]


def test_the_working_needle_turns_four_quarter_turns_in_1_2_seconds():
    root = ET.fromstring(anim.character("working"))
    turn = next(root.iter(SVG + "animateTransform"))
    assert turn.get("type") == "rotate"
    assert turn.get("dur") == "1.2s"
    assert turn.get("repeatCount") == "indefinite"
    assert turn.get("calcMode") == "discrete"
    assert [v.split()[0] for v in turn.get("values").split(";")] == [
        "90", "180", "270", "360", "450"]
    assert turn.get("keyTimes") == "0;0.25;0.5;0.75;1"
    assert all(v.split()[1:] == ["8", "8"] for v in turn.get("values").split(";"))


def test_the_waiting_needle_swings_north_east_north_west():
    root = ET.fromstring(anim.character("waiting"))
    turn = next(root.iter(SVG + "animateTransform"))
    assert [v.split()[0] for v in turn.get("values").split(";")] == [
        "0", "90", "0", "-90", "0"]
    assert turn.get("dur") == "1.6s"


def test_the_waiting_mark_blinks_on_and_off_every_0_8_seconds():
    root = ET.fromstring(anim.character("waiting"))
    blink = next(root.iter(SVG + "animate"))
    assert (blink.get("values"), blink.get("dur")) == ("1;0", "0.8s")


def test_the_still_copies_are_hidden_even_when_the_style_is_stripped():
    root = ET.fromstring(anim.character("waiting"))
    still = [g for g in root.iter(SVG + "g") if g.get("class") == "cn-still"]
    assert still and all(g.get("display") == "none" for g in still)


def test_the_done_needle_does_not_move():
    root = ET.fromstring(anim.character("done"))
    assert not list(root.iter(SVG + "animateTransform"))
    assert next(root.iter(SVG + "animate")).get("values") == "1;1;1;0"


@pytest.mark.parametrize("look", LOOKS)
def test_every_animation_is_paired_with_a_still_copy_shown_under_reduced_motion(look):
    text = anim.character(look)
    root = ET.fromstring(text)
    animated = [g for g in root.iter(SVG + "g") if g.get("class") == "cn-live"]
    still = [g for g in root.iter(SVG + "g") if g.get("class") == "cn-still"]
    assert len(animated) == len(still)
    for group in animated:
        assert [e for e in group.iter()
                if e.tag in (SVG + "animate", SVG + "animateTransform")]
    for group in still:
        assert not [e for e in group.iter() if e.tag.endswith("animate")
                    or e.tag.endswith("animateTransform")]
    css = root.find(SVG + "style").text
    assert REDUCED in css
    assert ".cn-live{display:none}" in css
    assert ".cn-still{display:none}" in css


def test_the_still_needle_rests_at_the_heading_the_animation_starts_at():
    root = ET.fromstring(anim.character("working"))
    live = next(g for g in root.iter(SVG + "g") if g.get("data-part") == "needle")
    still = next(g for g in root.iter(SVG + "g") if g.get("data-part") == "needle-still")
    assert live.get("transform") == still.get("transform") == "rotate(90 8 8)"


@pytest.mark.parametrize("bad", ["", "Working", "thinking", "done ", None, 3,
                                 ["done"], "../done"])
def test_an_unknown_look_is_refused_naming_the_looks(bad):
    with pytest.raises(ValueError) as caught:
        anim.character(bad)
    assert "working, done, waiting" in str(caught.value)


@pytest.mark.parametrize("bad", [0, -1, 2.5, "64", True, None])
def test_a_bad_size_is_refused(bad):
    with pytest.raises(ValueError):
        anim.character("done", size=bad)


def test_size_sets_width_and_height_only():
    root = ET.fromstring(anim.character("done", size=128))
    assert (root.get("width"), root.get("height")) == ("128", "128")
    assert root.get("viewBox") == "0 0 16 16"


@pytest.mark.parametrize("look", LOOKS)
def test_the_character_holds_no_script_and_fetches_nothing(look):
    text = anim.character(look)
    assert "<script" not in text.lower()
    for node in ET.fromstring(text).iter():
        assert not [a for a in node.attrib if a.lower().startswith("on")]
    assert not NETWORK.search(text.replace('xmlns="%s"' % anim.SVG_NS, ""))


@pytest.mark.parametrize("look", LOOKS)
def test_the_aria_label_is_the_one_in_character_js(look):
    names = dict(re.findall(r'(\w+): "(Compass character[^"]*)"', read_block("NAMES")))
    assert ET.fromstring(anim.character(look)).get("aria-label") == names[look]


def test_the_looks_are_the_three_in_character_js():
    listed = re.findall(r'"(\w+)"', read_block("LOOKS"))
    assert tuple(listed) == LOOKS


# ----- the working band

def test_the_band_html_is_a_status_with_a_screen_reader_line():
    html, _ = anim.working_band()
    root = ET.fromstring(html)
    assert root.get("class") == "cn-band"
    assert root.get("role") == "status"
    assert root[0].get("class") == "cn-band-words"
    assert root[0].text == "Compass is working"


def test_the_band_css_is_the_band_rules_of_notes_js():
    _, css = anim.working_band()
    for line in re.findall(r'^\s*"(\.cn-band[^"]*|@keyframes cn-sweep[^"]*)",?$',
                           NOTES_JS, re.MULTILINE):
        assert line in css
    assert "@keyframes cn-sweep" in css
    assert "animation:cn-sweep 1.8s ease-in-out infinite" in css


def test_the_band_stops_under_reduced_motion():
    _, css = anim.working_band()
    assert re.search(r"@media \(prefers-reduced-motion:reduce\)\{\.cn-band\{animation:none\}\}", css)


def test_the_band_accent_is_set_and_none_leaves_the_page_colour():
    _, red = anim.working_band(accent="#ff0000")
    assert ".cn-band{--cn-accent:#ff0000}" in red
    _, bare = anim.working_band(accent=None)
    assert "--cn-accent:" not in bare.split("{position")[0]


@pytest.mark.parametrize("bad", ["red;}body{display:none", "#fff}", "url(x)",
                                 "", 5, "red blue", "red\n", "#12345", "inherit", "#1234567"])
def test_a_bad_accent_is_refused(bad):
    with pytest.raises(ValueError):
        anim.working_band(accent=bad)


def test_the_band_fetches_nothing():
    html, css = anim.working_band()
    assert not NETWORK.search(html + css)


def test_braces_balance_in_every_css():
    for css in (anim.working_band()[1], anim.card_enter("article")):
        assert css.count("{") == css.count("}")


# ----- the card moving in

def test_card_enter_slides_the_selector_in_and_stops_under_reduced_motion():
    css = anim.card_enter('article[data-card-id="c-1"]')
    assert '@keyframes cn-card-enter{from{transform:translateX(-240px)}' in css
    assert 'article[data-card-id="c-1"]{animation:cn-card-enter' in css
    assert "cubic-bezier(.2,.8,.2,1)" in css
    assert " backwards}" in css
    assert css.endswith('@media (prefers-reduced-motion:reduce){'
                        'article[data-card-id="c-1"]{animation:none}}')


def test_card_enter_matches_the_probe_numbers():
    probe = (REPO / "bench" / "svg-animation" / "probe.py").read_text(encoding="utf-8")
    assert 'CARD = {"from": -240, "ms": 800}' in probe
    assert "cubic-bezier(.2, .8, .2, 1)" in probe
    css = anim.card_enter("x")
    assert "-240px" in css and " 0.8s " in css


def test_card_enter_trims_the_selector():
    assert "\narticle{animation" in anim.card_enter("  article  ")


@pytest.mark.parametrize("bad", [
    "", "   ", "a{color:red}", "a}", "a;b", "@import 'x'", "a/*x*/", "a\nb",
    "a<b", None, 3, ["a"], "a[b", "a(b", "a]b", "a)(", 'a[href="x]', "a'b", "a\\"])
def test_a_selector_that_is_not_plain_is_refused(bad):
    with pytest.raises(ValueError):
        anim.card_enter(bad)


def test_card_enter_fetches_nothing():
    assert not NETWORK.search(anim.card_enter(".card"))


# ----- one source

def test_the_character_and_band_come_from_the_shipped_files():
    assert anim.CHARACTER_FILE == REPO / "plugin" / "obsidian" / "compass-review" / "character.js"
    assert anim.NOTES_FILE == REPO / "plugin" / "obsidian" / "compass-review" / "notes.js"


def test_a_missing_character_file_is_a_clear_error(monkeypatch, tmp_path):
    anim._character_data.cache_clear()
    monkeypatch.setattr(anim, "CHARACTER_FILE", tmp_path / "gone.js")
    try:
        with pytest.raises(FileNotFoundError):
            anim.character("done")
    finally:
        anim._character_data.cache_clear()


def test_a_character_file_without_the_data_is_a_value_error(monkeypatch, tmp_path):
    empty = tmp_path / "character.js"
    empty.write_text("const GRID = 16;\n", encoding="utf-8")
    anim._character_data.cache_clear()
    monkeypatch.setattr(anim, "CHARACTER_FILE", empty)
    try:
        with pytest.raises(ValueError):
            anim.character("done")
    finally:
        anim._character_data.cache_clear()


def test_the_module_summary_line_is_what_code_list_prints():
    first = anim.__doc__.strip().splitlines()[0]
    assert first == "Ready-to-embed CSS and SMIL animations for review pages, no library."
