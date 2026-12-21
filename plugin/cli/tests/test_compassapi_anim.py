"""Tests for `compassapi.anim`: the strings it returns are valid, honour
reduced motion, fetch nothing, and carry the data of the shipped layer."""

import json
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


def read_art():
    """The ART object of character.js, read as JSON without the code under
    test."""
    match = re.search(r"const ART = (\{.*?\});\n\s*// ART end", CHARACTER_JS,
                      re.DOTALL)
    assert match, "character.js holds no ART statement"
    return json.loads(match.group(1))


ART = read_art()


def collect_cells(grid_rows, at=(0, 0)):
    """`{(x, y): letter}` for the non-clear cells of grid rows moved by
    `at`."""
    return {(x + at[0], y + at[1]): ch for y, row in enumerate(grid_rows)
            for x, ch in enumerate(row) if ch != "."}


def coloured(cells):
    return {xy: ART["palette"][ch] for xy, ch in cells.items()}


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


def painted_in(group):
    """`{(x, y): colour}` painted by the rects anywhere under `group`."""
    got = {}

    def walk(node, fill):
        fill = node.get("fill", fill)
        if node.tag == SVG + "rect":
            for dx in range(int(node.get("width"))):
                got[(int(node.get("x")) + dx, int(node.get("y")))] = fill
        for child in node:
            walk(child, fill)

    walk(group, None)
    return got


def part_of(svg_text, part):
    root = ET.fromstring(svg_text)
    return next(g for g in root.iter(SVG + "g") if g.get("data-part") == part)


def collect_part(svg_text, part):
    """`{(x, y): colour}` painted inside the group whose data-part is `part`."""
    return painted_in(part_of(svg_text, part))


def frames_of(needle):
    return [g for g in needle.findall(SVG + "g") if g.get("data-heading")]


def played(needle):
    """The headings the live needle shows, one per step, in order."""
    frames = frames_of(needle)
    values = [f.find(SVG + "animate").get("values").split(";")
              for f in frames]
    steps = []
    for step in range(len(values[0])):
        shown = [f for f, v in zip(frames, values) if v[step] == "1"]
        assert len(shown) == 1, "exactly one frame shows at step %d" % step
        steps.append(int(shown[0].get("data-heading")))
    return steps


# ----- the character

@pytest.mark.parametrize("look", LOOKS)
def test_each_look_is_well_formed_svg_with_a_name_and_a_viewbox(look):
    root = ET.fromstring(anim.character(look))
    assert root.tag == SVG + "svg"
    assert root.get("viewBox") == "0 0 32 32"
    assert root.get("role") == "img"
    assert root.get("aria-label").startswith("Compass character")
    assert root.get("focusable") == "false"


@pytest.mark.parametrize("look", LOOKS)
def test_the_body_and_face_pixels_equal_the_grids_in_character_js(look):
    data = ART["looks"][look]
    assert len(data["under"]) == 32
    expected = coloured(collect_cells(data["under"]))
    expected.update(coloured(collect_cells(data["face"])))
    assert collect_painted(anim.character(look), skip=("needle", "mark")) == expected


@pytest.mark.parametrize("look", LOOKS)
def test_each_needle_frame_is_the_arrow_of_its_heading_at_the_disc(look):
    data = ART["looks"][look]
    needle = part_of(anim.character(look), "needle")
    frames = frames_of(needle) or [needle]
    assert {int(f.get("data-heading")) for f in frames} == set(data["headings"])
    for frame in frames:
        heading = frame.get("data-heading")
        assert painted_in(frame) == coloured(
            collect_cells(ART["arrow"][heading], data["disc"]))


@pytest.mark.parametrize("look", ("done", "waiting"))
def test_the_mark_cells_equal_the_mark_grid(look):
    expected = coloured(collect_cells(ART["looks"][look]["mark"]))
    assert collect_part(anim.character(look), "mark") == expected


@pytest.mark.parametrize("look", ("done", "waiting"))
def test_the_still_mark_paints_the_same_cells_as_the_animated_mark(look):
    text = anim.character(look)
    assert collect_part(text, "mark-still") == collect_part(text, "mark")


def test_working_has_no_mark():
    root = ET.fromstring(anim.character("working"))
    assert not [g for g in root.iter(SVG + "g")
                if g.get("data-part") in ("mark", "mark-still")]


def test_the_working_needle_turns_a_full_circle_in_24_steps_in_1_2_seconds():
    needle = part_of(anim.character("working"), "needle")
    assert played(needle) == [15 * i for i in range(24)]
    for frame in frames_of(needle):
        blink = frame.find(SVG + "animate")
        assert (blink.get("dur"), blink.get("repeatCount"),
                blink.get("calcMode"), blink.get("attributeName")) == (
            "1.2s", "indefinite", "discrete", "opacity")


def test_the_waiting_needle_wobbles_either_side_of_north_and_settles():
    needle = part_of(anim.character("waiting"), "needle")
    assert played(needle) == [0, 30, 330, 15, 345, 0, 0, 0]
    assert {f.find(SVG + "animate").get("dur")
            for f in frames_of(needle)} == {"1.6s"}


def test_each_frame_starts_shown_or_hidden_as_its_first_step_says():
    for look in ("working", "waiting"):
        for frame in frames_of(part_of(anim.character(look), "needle")):
            first = frame.find(SVG + "animate").get("values").split(";")[0]
            assert frame.get("opacity") == first


def test_the_waiting_mark_blinks_on_and_off_every_0_8_seconds():
    blink = part_of(anim.character("waiting"), "mark").find(SVG + "animate")
    assert (blink.get("values"), blink.get("dur")) == ("1;0", "0.8s")


def test_the_still_copies_are_hidden_even_when_the_style_is_stripped():
    root = ET.fromstring(anim.character("waiting"))
    still = [g for g in root.iter(SVG + "g") if g.get("class") == "cn-still"]
    assert still and all(g.get("display") == "none" for g in still)


def test_the_done_needle_does_not_move():
    text = anim.character("done")
    needle = part_of(text, "needle")
    assert needle.get("data-heading") == "0"
    assert not list(needle.iter(SVG + "animate"))
    assert part_of(text, "mark").find(SVG + "animate").get("values") == "1;1;1;0"


@pytest.mark.parametrize("look", LOOKS)
def test_no_pixel_is_moved_by_a_transform(look):
    root = ET.fromstring(anim.character(look))
    assert not list(root.iter(SVG + "animateTransform"))
    assert all(e.get("transform") is None for e in root.iter())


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


@pytest.mark.parametrize("look", ("working", "waiting"))
def test_the_still_needle_rests_on_the_frame_the_animation_starts_at(look):
    text = anim.character(look)
    live = part_of(text, "needle")
    still = part_of(text, "needle-still")
    first = played(live)[0]
    assert live.get("data-heading") == still.get("data-heading") == str(first)
    shown = next(f for f in frames_of(live)
                 if f.get("data-heading") == str(first))
    assert painted_in(still) == painted_in(shown)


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
    assert root.get("viewBox") == "0 0 32 32"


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


# ----- the moving pictures for a card

import subprocess  # noqa: E402
import typing  # noqa: E402

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from test_deck_check import (  # noqa: E402
    build_repo, load_page, run_check,
)

assert build_repo  # fixture re-exported for pytest

SMALL_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 20">'
             '<rect x="1" y="1" width="10" height="10" fill="#22c55e"/>'
             '<circle cx="30" cy="10" r="6" fill="#f59e0b"/></svg>')
REDUCED_BLOCK = re.compile(
    r"@media \(prefers-reduced-motion:reduce\)\{([^@]*)\}")
DRAWN = {"rect", "circle", "line", "polygon", "path", "ellipse", "polyline"}


def make_all():
    """One example of each new picture, by name."""
    return {
        "flow_steps": anim.flow_steps(["Write", "Check", "Send"]),
        "before_after": anim.before_after(SMALL_SVG, SMALL_SVG),
        "bars_grow": anim.bars_grow([12, 3], ["Before", "After"]),
        "step_through": anim.step_through(["One", ("Two", SMALL_SVG), "Three"]),
    }


def style_of(svg_text):
    root = ET.fromstring(svg_text)
    return "".join(s.text or "" for s in root.iter(SVG + "style"))


NEW_NAMES = sorted(make_all())


@pytest.mark.parametrize("name", NEW_NAMES)
def test_each_new_picture_is_one_well_formed_svg_with_a_name_and_an_id(name):
    root = ET.fromstring(make_all()[name])
    assert root.tag == SVG + "svg"
    assert root.get("role") == "img"
    assert root.get("aria-label").strip()
    assert re.fullmatch(r"cn-[a-z]+-[0-9a-f]{8}", root.get("id"))
    assert len(root.get("viewBox").split()) == 4
    assert len(list(root.iter(SVG + "style"))) == 1


@pytest.mark.parametrize("name", NEW_NAMES)
def test_each_new_picture_has_a_reduced_motion_rule_that_stops_its_animation(name):
    css = style_of(make_all()[name])
    block = REDUCED_BLOCK.search(css)
    assert block, css
    assert ("animation:none" in block.group(1)
            or ".cn-steps-live{display:none}" in block.group(1))


@pytest.mark.parametrize("name", NEW_NAMES)
def test_each_new_picture_holds_no_script_no_object_and_fetches_nothing(name):
    text = make_all()[name]
    root = ET.fromstring(text)
    tags = {e.tag.rsplit("}", 1)[-1].lower() for e in root.iter()}
    assert not tags & {"script", "foreignobject", "iframe", "object", "embed"}
    assert "<script" not in text.lower()
    assert not re.search(r"\bon\w+=", text)
    bare = re.sub(r'href="#[^"]*"', "", text).replace(anim.SVG_NS, "")
    assert not NETWORK.search(bare)


@pytest.mark.parametrize("name", NEW_NAMES)
def test_each_new_picture_draws_three_shapes_and_labels_of_at_most_three_words(name):
    root = ET.fromstring(make_all()[name])
    drawn = [e for e in root.iter() if e.tag.rsplit("}", 1)[-1] in DRAWN]
    assert len(drawn) >= 3
    for text in root.iter(SVG + "text"):
        assert 1 <= len((text.text or "").split()) <= 3


@pytest.mark.parametrize("name", NEW_NAMES)
def test_the_resting_state_is_the_final_state(name):
    """The base style shows everything and the animation fills backwards, so
    switching it off (reduced motion) leaves the finished picture."""
    css = style_of(make_all()[name])
    outside = re.sub(r"@keyframes [\w-]+\{.*?\}\}", "", css)
    assert "opacity:0" not in outside
    assert "forwards" not in css


def test_the_same_inputs_give_the_same_picture_and_other_inputs_another_id():
    assert anim.flow_steps(["A", "B"]) == anim.flow_steps(["A", "B"])
    first = ET.fromstring(anim.flow_steps(["A", "B"])).get("id")
    other = ET.fromstring(anim.flow_steps(["A", "C"])).get("id")
    assert first != other


# flow_steps

def test_flow_steps_makes_one_box_per_step_and_an_arrow_between():
    root = ET.fromstring(anim.flow_steps(["Write", "Check", "Send", "Done"]))
    boxes = [g for g in root.iter(SVG + "g") if g.get("class") == "cn-flow-step"]
    arrows = [g for g in root.iter(SVG + "g") if g.get("class") == "cn-flow-arrow"]
    assert len(boxes) == 4 and len(arrows) == 3
    assert [b.find(SVG + "text").text for b in boxes] == [
        "Write", "Check", "Send", "Done"]


def test_flow_steps_light_in_order_0_8_seconds_apart():
    root = ET.fromstring(anim.flow_steps(["A", "B", "C"]))
    delays = [re.search(r"animation-delay:([\d.]+)s", g.get("style")).group(1)
              for g in root.iter(SVG + "g") if g.get("class") == "cn-flow-step"]
    assert delays == ["0", "0.8", "1.6"]


@pytest.mark.parametrize("bad", [
    [], ["Only"], ["A"] * 7, "Write Check", None, [1, 2], ["A", ""],
    ["A", "one two three four"], ["A", "bad\x01"], ["A", None]])
def test_flow_steps_refuses_a_bad_list(bad):
    with pytest.raises(ValueError):
        anim.flow_steps(bad)


def test_flow_steps_accepts_exactly_three_words_and_exactly_six_steps():
    anim.flow_steps(["one two three", "A"])
    anim.flow_steps(list("ABCDEF"))


def test_a_label_is_escaped_in_every_picture():
    hostile = '<b>&"x'
    for svg_text in (
            anim.flow_steps([hostile, "Fine"]),
            anim.bars_grow([1, 2], [hostile, "Fine"]),
            anim.before_after(SMALL_SVG, SMALL_SVG, [hostile, "Fine"]),
            anim.step_through([hostile, "Fine"])):
        root = ET.fromstring(svg_text)
        assert hostile in [t.text for t in root.iter(SVG + "text")]
        assert "<b>" not in svg_text


# bars_grow

def bar_widths(svg_text):
    return [float(r.get("width")) for r in ET.fromstring(svg_text).iter(SVG + "rect")
            if r.get("class") == "cn-bar"]


def test_bars_keep_their_share_and_the_longest_fills_the_chart():
    widths = bar_widths(anim.bars_grow([12, 3, 6], ["A", "B", "C"]))
    assert widths[0] == 140
    assert widths[1] == pytest.approx(widths[0] / 4)
    assert widths[2] == pytest.approx(widths[0] / 2)


def test_bars_grow_from_the_left_edge_and_show_each_value():
    text = anim.bars_grow([12, 3], ["Before", "After"])
    assert "transform-origin:0 50%" in style_of(text)
    assert "scaleX(0)" in style_of(text)
    values = [t.text for t in ET.fromstring(text).iter(SVG + "text")
              if t.get("class") == "cn-bar-value"]
    assert values == ["12", "3"]


def test_a_bar_of_zero_has_no_width():
    assert bar_widths(anim.bars_grow([0, 5], ["None", "Five"]))[0] == 0


@pytest.mark.parametrize("values,labels", [
    ([1], ["A"]), ([1, 2], ["A"]), ([1, 2, 3], ["A", "B"]), ([0, 0], ["A", "B"]),
    ([-1, 2], ["A", "B"]), ([True, 2], ["A", "B"]), ([float("nan"), 2], ["A", "B"]),
    ([float("inf"), 2], ["A", "B"]), (["1", 2], ["A", "B"]), ("12", ["A", "B"]),
    ([1] * 9, list("ABCDEFGHI")), ([1, 2], ["A", "b c d e"]), (None, ["A", "B"])])
def test_bars_grow_refuses_bad_values_and_labels(values, labels):
    with pytest.raises(ValueError):
        anim.bars_grow(values, labels)


def test_bars_accept_decimals_and_a_single_nonzero_value():
    assert bar_widths(anim.bars_grow([0.5, 0.25], ["A", "B"]))[1] == 70
    assert bar_widths(anim.bars_grow([0, 1], ["A", "B"])) == [0, 140]


# before_after

def nested_svgs(svg_text):
    root = ET.fromstring(svg_text)
    return [e for e in root.iter(SVG + "svg") if e is not root]


def test_before_after_labels_both_sides_and_nests_both_pictures():
    text = anim.before_after(SMALL_SVG, SMALL_SVG, ["Old", "New"])
    texts = [t.text for t in ET.fromstring(text).iter(SVG + "text")]
    assert texts == ["Old", "New"]
    nested = nested_svgs(text)
    assert len(nested) == 2
    assert all(e.get("viewBox") == "0 0 40 20" for e in nested)


def test_before_after_default_labels_are_before_and_after():
    texts = [t.text for t in ET.fromstring(
        anim.before_after(SMALL_SVG, SMALL_SVG)).iter(SVG + "text")]
    assert texts == ["Before", "After"]


def test_the_after_side_fades_in_after_the_before_side():
    css = style_of(anim.before_after(SMALL_SVG, SMALL_SVG))
    assert ".cn-ba-after{animation:cn-ba-in 0.8s ease 1.2s backwards}" in css
    assert "cn-ba-before{" not in css


def test_before_after_takes_a_picture_sized_by_width_and_height():
    sized = ('<svg xmlns="http://www.w3.org/2000/svg" width="50px" height="30">'
             '<rect width="5" height="5"/></svg>')
    assert nested_svgs(anim.before_after(sized, SMALL_SVG))[0].get("viewBox") == "0 0 50 30"


def test_before_after_takes_an_empty_self_closing_picture():
    anim.before_after('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4"/>',
                      SMALL_SVG)


@pytest.mark.parametrize("bad", [
    [], ["Only"], ["A"] * 7, "AB", None, ["A", 5], ["A", ("B",)],
    ["A", ("B", SMALL_SVG, "x")], ["A", ("one two three four", SMALL_SVG)],
    ["A", ("B", "<svg><script/></svg>")], ["A", ("B", None)], ["A", {"B": 1}]])
def test_step_through_refuses_bad_parts(bad):
    with pytest.raises(ValueError):
        anim.step_through(bad)


def test_step_through_accepts_lists_for_pairs_and_the_exact_bounds():
    anim.step_through([["A", SMALL_SVG], "B"])
    anim.step_through(list("ABCDEF"))


def test_two_step_pictures_on_one_page_never_share_an_id():
    one = ET.fromstring(anim.step_through(["A", "B"]))
    two = ET.fromstring(anim.step_through(["A", "C"]))

    def ids(root):
        return {e.get("id") for e in root.iter() if e.get("id")}

    assert not ids(one) & ids(two)


# a page that uses each picture passes `compass deck check`

def page_with(picture):
    html = load_page()
    old = re.search(r'<svg id="pic-finding".*?</svg>', html, re.S).group(0)
    return html.replace(old, picture)


@pytest.mark.parametrize("name", NEW_NAMES)
def test_a_page_with_each_picture_passes_deck_check(build_repo, name):
    run = run_check(build_repo, page_with(make_all()[name]))
    assert run.code == 0, run.out


def test_deck_check_still_refuses_a_label_over_three_words(build_repo):
    long_label = make_all()["flow_steps"].replace(">Write<", ">a b c d e<")
    run = run_check(build_repo, page_with(long_label))
    assert run.code != 0
    assert "words" in run.out


# the entry point the plan names, and the signatures

def test_the_task_entry_point_runs_through_compass_code():
    launcher = REPO / "plugin" / "cli" / "compass"
    done = subprocess.run(
        [sys.executable, str(launcher), "code", "-c",
         "from compassapi import anim; print(anim.flow_steps(['Write', "
         "'Check', 'Send']))"],
        capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    ET.fromstring(done.stdout.strip())


@pytest.mark.parametrize("name", ["flow_steps", "before_after", "bars_grow",
                                  "step_through"])
def test_each_new_function_has_a_docstring_and_type_hints(name):
    function = getattr(anim, name)
    assert function.__doc__.strip()
    hints = typing.get_type_hints(function)
    assert hints.get("return") is str
    assert len(hints) >= 2


# ----- tools.md and animations.md describe what the module returns

import shlex  # noqa: E402

SKILL_DIR = REPO / "plugin" / "skills" / "web-review"
TOOLS_MD = (SKILL_DIR / "tools.md").read_text(encoding="utf-8")
ANIMATIONS_MD = (SKILL_DIR / "animations.md").read_text(encoding="utf-8")
NEW_FUNCTIONS = ("flow_steps", "before_after", "bars_grow", "step_through")


def test_tools_md_opens_with_pictures_and_motion_before_widgets_and_words():
    headings = re.findall(r"^## (.+)$", TOOLS_MD, re.MULTILINE)
    assert headings.index("Picture kinds") < headings.index("Motion") \
        < headings.index("Widgets")
    opening = TOOLS_MD.split("## ")[0].lower()
    assert opening.index("picture") < opening.index("words")


@pytest.mark.parametrize("name", NEW_FUNCTIONS)
def test_each_new_function_is_in_tools_md_and_animations_md(name):
    assert "anim.%s(" % name in TOOLS_MD
    assert "anim.%s(" % name in ANIMATIONS_MD


@pytest.mark.parametrize("kind", ["Before and after side by side",
                                  "What you should see", "Time line", "Fork"])
def test_each_new_picture_kind_has_its_example_in_tools_md(kind):
    assert kind in TOOLS_MD


def test_every_svg_example_in_tools_md_is_well_formed_and_passes_the_picture_rules():
    import decklib

    blocks = re.findall(r"```svg\n(.*?)\n```", TOOLS_MD, re.S)
    assert len(blocks) >= 9
    for block in blocks:
        ET.fromstring(block)
        card = ('<article data-card-id="c-t" data-part="idea"><h2>zzz</h2>'
                "%s</article>" % block)
        parser = decklib._PageParser()
        parser.feed(card)
        parser.close()
        parser.finish()
        problems = []
        decklib._check_cards(parser, problems)
        assert not [p for p in problems if "picture" in p], (block[:60], problems)


def test_every_anim_call_in_a_tools_md_table_runs():
    calls = re.findall(r"`(anim\.\w+\([^`]*\))`", TOOLS_MD)
    assert len(calls) >= 8
    scope = {"anim": anim, "before_svg": SMALL_SVG, "after_svg": SMALL_SVG}
    for call in calls:
        assert isinstance(eval(call, scope), (str, tuple)), call  # noqa: S307


def test_every_anim_command_line_in_tools_md_runs_through_compass_code():
    launcher = REPO / "plugin" / "cli" / "compass"
    lines = [line for line in re.findall(r"^compass code -c .*$", TOOLS_MD,
                                         re.MULTILINE) if "anim." in line]
    assert len(lines) >= 2
    for line in lines:
        words = shlex.split(line)
        done = subprocess.run([sys.executable, str(launcher)] + words[1:],
                              capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, (line, done.stderr)
        assert "<svg" in done.stdout or "<div" in done.stdout


def test_the_launcher_lists_anim_with_its_summary_line():
    launcher = REPO / "plugin" / "cli" / "compass"
    done = subprocess.run([sys.executable, str(launcher), "code", "--list"],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    row = next(l for l in done.stdout.splitlines() if l.startswith("anim"))
    assert "Ready-to-embed CSS and SMIL animations" in row


# ----- fixes found in review

def test_a_label_is_stored_without_its_surrounding_spaces():
    root = ET.fromstring(anim.flow_steps(["  Write ", "Check\t"]))
    assert [t.text for t in root.iter(SVG + "text")] == ["Write", "Check"]
    assert anim.flow_steps([" A", "B "]) == anim.flow_steps(["A", "B"])


def test_a_picture_with_an_xml_prolog_or_comment_is_nested():
    prolog = '<?xml version="1.0"?>\n<!-- c -->\n' + SMALL_SVG
    nested = nested_svgs(anim.before_after(prolog, SMALL_SVG))
    assert nested[0].get("viewBox") == "0 0 40 20"


@pytest.mark.parametrize("bad", [
    '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 4 4"><use xlink:href="#a"/></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4"><a href="javascript:x()"><rect/></a></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4"><image href="https://example.test/a.png"/></svg>'])
def test_a_nested_picture_may_not_link_outside_itself(bad):
    with pytest.raises(ValueError):
        anim.before_after(bad, SMALL_SVG)


def test_a_nested_picture_may_link_inside_itself_and_embed_an_image():
    inside = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4">'
              '<a href="#x"><rect id="x" width="1" height="1"/></a>'
              '<image href="data:image/png;base64,AAAA" width="2" height="2"/></svg>')
    anim.before_after(inside, SMALL_SVG)


def font_sizes(svg_text):
    return [int(t.get("font-size")) for t in ET.fromstring(svg_text).iter(SVG + "text")]


def test_a_three_word_label_shrinks_to_fit_and_a_short_one_keeps_its_size():
    long_sizes = font_sizes(anim.flow_steps(["one two three", "A"]))
    assert long_sizes[0] < 13 and long_sizes[1] == 13
    assert min(font_sizes(anim.bars_grow([1, 2], ["abcdefgh abcdefgh abcdefgh", "B"]))) < 13


def test_the_font_never_shrinks_below_eight():
    from compassapi.anim import _draw_text
    assert 'font-size="8"' in _draw_text(0, 0, "x" * 80, 13, fit=10)


# ----- step_through moves by clicks inside the picture

def step_markup(parts=("One", "Two", "Three")):
    text = anim.step_through(list(parts))
    return text, ET.fromstring(text)


def live_steps(root):
    return [g for g in root.iter(SVG + "g") if g.get("class") == "cn-step"]


def test_step_through_output_holds_no_href_no_script_and_no_target_rule():
    text, _ = step_markup()
    assert 'href="#' not in text and "href=" not in text
    assert "<script" not in text.lower()
    assert ":target" not in text


def test_step_through_pieces_appear_in_order_with_the_first_one_first():
    _, root = step_markup()
    assert [g.get("id").rsplit("-", 1)[1] for g in live_steps(root)] == ["1", "2", "3"]
    assert [g.get("display") for g in live_steps(root)] == [None, "none", "none"]


def test_button_ids_hold_only_letters_and_digits_so_smil_reads_them():
    _, root = step_markup()
    buttons = [g.get("id") for g in root.iter(SVG + "g")
               if g.get("class") == "cn-step-go"]
    assert len(buttons) == 4
    assert all(re.fullmatch(r"[A-Za-z0-9]+", b) for b in buttons)
    assert len(set(buttons)) == 4


def smil_begins(group):
    return {s.get("to"): s.get("begin") for s in group.findall(SVG + "set")}


def test_clicks_swap_the_pieces_with_set_elements_and_the_ends_have_one_button():
    _, root = step_markup()
    ids = {g.get("id") for g in root.iter(SVG + "g") if g.get("class") == "cn-step-go"}
    first, second, third = live_steps(root)
    key = root.get("id").replace("-", "")
    next1, back2, next2, back3 = (key + n for n in ("n1", "b2", "n2", "b3"))
    assert ids == {next1, back2, next2, back3}
    assert smil_begins(first) == {"inline": back2 + ".click", "none": next1 + ".click"}
    assert smil_begins(second) == {
        "inline": next1 + ".click; " + back3 + ".click",
        "none": next2 + ".click; " + back2 + ".click"}
    assert smil_begins(third) == {"inline": next2 + ".click", "none": back3 + ".click"}
    for group in live_steps(root):
        for animation in group.findall(SVG + "set"):
            assert animation.get("attributeName") == "display"
            for ref in re.findall(r"(\w+)\.click", animation.get("begin")):
                assert ref in ids


def test_reduced_motion_shows_every_piece_stacked_with_no_buttons():
    text, root = step_markup()
    block = REDUCED_BLOCK.search(style_of(text)).group(1)
    assert ".cn-steps-live{display:none}" in block
    assert ".cn-steps-still{display:inline}" in block
    assert "aspect-ratio:260/384" in block
    still = [g for g in root.iter(SVG + "g") if g.get("class") == "cn-step-still"]
    assert [g.get("transform") for g in still] == [
        "translate(0 0)", "translate(0 128)", "translate(0 256)"]
    shown = {t.text for g in still for t in g.iter(SVG + "text")}
    assert {"One", "Two", "Three", "1 of 3", "2 of 3", "3 of 3"} <= shown
    assert not {"Next", "Back"} & shown
    assert not [g for g in still for e in g.iter() if e.get("id")]


def test_the_still_pieces_are_hidden_until_reduced_motion_asks_for_them():
    text, root = step_markup()
    holder = next(g for g in root.iter(SVG + "g") if g.get("class") == "cn-steps-still")
    assert holder.get("display") == "none"
    assert ".cn-steps-still{display:none}" in style_of(text)
    assert root.get("preserveAspectRatio") == "xMidYMin meet"


def test_step_through_nests_the_small_picture_in_the_live_and_the_still_copy():
    assert len(nested_svgs(anim.step_through(["One", ("Two", SMALL_SVG)]))) == 2
