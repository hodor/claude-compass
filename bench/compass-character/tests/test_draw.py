"""Tests for the pixel-art compass character generator: `draw.py`.

Adversarial themes: a sprite that is 15 or 17 pixels wide, or holds a letter
outside the palette; two looks that draw the same pixels; a done look whose
needle leans off north; run-length rects that drop, merge or shift pixels; an
animation whose frames overlap or leave a gap; marks that paint over the body;
a picture whose labels run past three words.
"""

import math
import re
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
DRAW_DIR = TESTS_DIR.parent
if str(DRAW_DIR) not in sys.path:
    sys.path.insert(0, str(DRAW_DIR))

import draw  # noqa: E402

COMBOS = [(v, look) for v in draw.ALL_ORDER for look in draw.LOOKS]


def centroid(pixels):
    xs = [p[0] for p in pixels]
    ys = [p[1] for p in pixels]
    return sum(xs) / len(xs), sum(ys) / len(ys)


def letters(rows, letter):
    return [(x, y) for y, row in enumerate(rows)
            for x, char in enumerate(row) if char == letter]


# ----- the grid and the palette

@pytest.mark.parametrize("variant,look", COMBOS)
def test_every_sprite_is_16_by_16(variant, look):
    rows = draw.sprite(variant, look)
    assert len(rows) == 16
    assert all(len(row) == 16 for row in rows)


@pytest.mark.parametrize("variant,look", COMBOS)
def test_sprites_use_only_the_palette(variant, look):
    for heading in (None, 0, 15, 90, 195, 345):
        used = set("".join(draw.sprite(variant, look, heading)))
        assert used <= set(draw.PALETTE) | {"."}, used - set(draw.PALETTE)


def test_palette_colours_are_hex_and_letters_are_single_characters():
    for letter, colour in draw.PALETTE.items():
        assert len(letter) == 1 and letter != "."
        assert re.fullmatch(r"#[0-9a-f]{6}", colour), colour


def test_four_designs_and_four_hiker_faces_all_differ_from_each_other():
    assert len(draw.VARIANT_ORDER) == 4 and len(draw.FACE_ORDER) == 4
    assert len(draw.ALL_ORDER) == 8
    assert set(draw.ALL_ORDER) == set(draw.VARIANT_ORDER) | set(
        draw.FACE_ORDER)
    assert set(draw.ALL_ORDER) | set(draw.SIMPLE_ORDER) | set(
        draw.CHIBI_ORDER) | set(draw.MORE_ORDER) | set(
            draw.ROSE_ORDER) | set(draw.CHARACTER_ORDER) | set(
                draw.FACE_ROSE_ORDER) | set(draw.PIXEL_ORDER) | set(
                    draw.TOON_ORDER) | set(draw.BUDDY_ORDER) == set(
                        draw.VARIANTS)
    for look in draw.LOOKS:
        sprites = {tuple(draw.sprite(v, look)) for v in draw.ALL_ORDER}
        assert len(sprites) == 8


def test_every_variant_stays_inside_the_grid_at_every_heading():
    for variant in draw.ALL_ORDER:
        for heading in range(0, 360, 15):
            canvas = draw.needle_canvas(variant, "working", heading)
            assert any("n" in row for row in canvas.lines())


def test_unknown_variant_or_look_raises():
    with pytest.raises(ValueError):
        draw.sprite("compassy", "done")
    with pytest.raises(ValueError):
        draw.sprite("pocket", "sleeping")


# ----- the looks

@pytest.mark.parametrize("variant", draw.ALL_ORDER)
def test_the_three_looks_differ_pairwise(variant):
    seen = {look: draw.sprite(variant, look) for look in draw.LOOKS}
    for a in draw.LOOKS:
        for b in draw.LOOKS:
            if a < b:
                assert seen[a] != seen[b], (variant, a, b)


@pytest.mark.parametrize("variant", draw.ALL_ORDER)
def test_looks_differ_even_with_the_same_needle_heading(variant):
    frames = {look: draw.sprite(variant, look, 0) for look in draw.LOOKS}
    assert len({tuple(f) for f in frames.values()}) == 3


@pytest.mark.parametrize("variant", draw.ALL_ORDER)
def test_done_look_needle_points_north(variant):
    assert draw.LOOK_HEADING["done"] == 0
    rows = draw.sprite(variant, "done")
    tip = letters(rows, "n")
    assert tip, "the done look shows the needle's point"
    assert {x for x, _ in tip} <= {7, 8}
    assert max(y for _, y in tip) <= 8
    cx, cy = centroid(tip)
    assert cx == 7.5 and cy < 8


@pytest.mark.parametrize("variant", draw.ALL_ORDER)
def test_needle_pixels_at_north_form_a_symmetric_two_wide_column(variant):
    layers = draw.parts(variant, "done")
    tip, tail = draw.needle_pixels(0, layers["fwd"], layers["back"])
    assert {x for x, _ in tip} == {7, 8}
    assert {x for x, _ in tail} == {7, 8}
    assert min(y for _, y in tip) < 8 <= min(y for _, y in tail)
    for _, y in tip:
        assert (7, y) in tip and (8, y) in tip


@pytest.mark.parametrize("heading,axis,sign", [
    (90, 0, 1), (270, 0, -1), (180, 1, 1), (0, 1, -1)])
def test_needle_tip_leans_toward_its_heading(heading, axis, sign):
    tip, tail = draw.needle_pixels(heading, 4.4, 2.6)
    tip_c, tail_c = centroid(tip), centroid(tail)
    assert sign * (tip_c[axis] - 7.5) > 0
    assert sign * (tail_c[axis] - 7.5) < 0


def test_a_needle_never_reaches_past_the_grid():
    for variant in draw.ALL_ORDER:
        layers = draw.parts(variant, "working")
        for heading in range(0, 360, 5):
            for pixels in draw.needle_pixels(heading, layers["fwd"],
                                             layers["back"]):
                assert all(0 <= x < 16 and 0 <= y < 16 for x, y in pixels)


@pytest.mark.parametrize("variant", draw.ALL_ORDER)
def test_corner_marks_never_cover_the_body(variant):
    done = draw.sprite(variant, "done")
    waiting = draw.sprite(variant, "waiting")
    assert done[2][1] == "y" and waiting[0][14] == "y"
    for look in draw.LOOKS:
        layers = draw.parts(variant, look)
        body = draw.Canvas()
        for canvas in (layers["under"], draw.needle_canvas(
                variant, look, draw.LOOK_HEADING[look]), layers["over"]):
            for y in range(16):
                for x in range(16):
                    if canvas.get(x, y) != ".":
                        body.rows[y][x] = canvas.get(x, y)
        sprite = draw.sprite(variant, look)
        for y in range(16):
            for x in range(16):
                if body.get(x, y) != ".":
                    assert sprite[y][x] == body.get(x, y)


# ----- run-length rects

def rebuild(rows_found, size=16):
    grid = [["."] * size for _ in range(size)]
    for letter, x, y, length in rows_found:
        for i in range(length):
            assert grid[y][x + i] == ".", "a run overlaps another"
            grid[y][x + i] = letter
    return ["".join(row) for row in grid]


@pytest.mark.parametrize("variant,look", COMBOS)
def test_runs_rebuild_the_sprite_exactly(variant, look):
    rows = draw.sprite(variant, look)
    assert rebuild(draw.runs(rows)) == rows


def test_runs_split_at_gaps_and_at_letter_changes():
    assert draw.runs(["aa.a....", "abba...."]) == [
        ("a", 0, 0, 2), ("a", 3, 0, 1),
        ("a", 0, 1, 1), ("b", 1, 1, 2), ("a", 3, 1, 1)]
    assert draw.runs(["........"]) == []
    assert draw.runs(["aaaaaaaa"]) == [("a", 0, 0, 8)]


def test_rects_hold_one_group_for_each_colour_and_one_rect_for_each_run():
    markup = draw.rects(["oy", ".y"])
    assert markup.count("<g ") == 2
    assert markup.count("<rect") == 3
    assert 'fill="#0b1118"' in markup and 'fill="#ffd166"' in markup


# ----- the animation

def animation_values(markup):
    return [v.split(";") for v in re.findall(r'values="([^"]*)"', markup)]


@pytest.mark.parametrize("variant", draw.ALL_ORDER)
def test_working_look_plays_24_needle_frames_and_one_is_visible_at_a_time(
        variant):
    markup = draw.needle_frames(variant, "working")
    groups = re.findall(r'<g data-heading="(\d+)" opacity="(\d)">', markup)
    assert len(groups) == 24
    assert sorted(int(h) for h, _ in groups) == list(range(0, 360, 15))
    tracks = animation_values(markup)
    assert len(tracks) == 24 and all(len(t) == 24 for t in tracks)
    for slot in range(24):
        assert sum(int(t[slot]) for t in tracks) == 1
    assert sum(int(o) for _, o in groups) == 1


@pytest.mark.parametrize("variant", draw.ALL_ORDER)
def test_waiting_look_wobbles_on_both_sides_of_north(variant):
    markup = draw.needle_frames(variant, "waiting")
    headings = {int(h) for h in re.findall(r'data-heading="(\d+)"', markup)}
    assert 0 in headings
    assert any(0 < h < 90 for h in headings)
    assert any(270 < h < 360 for h in headings)
    tracks = animation_values(markup)
    for slot in range(len(draw.WOBBLE_HEADINGS)):
        assert sum(int(t[slot]) for t in tracks) == 1


@pytest.mark.parametrize("variant", draw.ALL_ORDER)
def test_done_look_needle_does_not_move(variant):
    markup = draw.needle_frames(variant, "done")
    assert "<animate" not in markup
    assert markup.count("data-heading=") == 1
    assert 'data-heading="0"' in markup


@pytest.mark.parametrize("variant,look", COMBOS)
def test_sprite_group_is_crisp_unstroked_and_needs_no_script(variant, look):
    group = draw.sprite_group(variant, look, 10, 20, 4)
    assert 'shape-rendering="crispEdges"' in group
    assert 'stroke="none"' in group
    assert 'transform="translate(10 20) scale(4)"' in group
    lowered = group.lower()
    for forbidden in ("<script", "href", "http", "<image", "url("):
        assert forbidden not in lowered
    assert "<animate" in group or look == "done"


def test_static_group_holds_no_animation():
    for look in draw.LOOKS:
        assert "<animate" not in draw.sprite_group(
            "hub", look, animated=False)


# ----- pictures and the page

def text_runs(markup):
    return [html_text for html_text in re.findall(r"<text[^>]*>([^<]*)</text>",
                                                  markup)]


@pytest.mark.parametrize("picture", [
    draw.variant_picture(v) for v in draw.ALL_ORDER
] + [draw.grid_picture(), draw.choice_picture()],
    ids=list(draw.ALL_ORDER) + ["grid", "choice"])
def test_pictures_are_named_labelled_briefly_and_drawn(picture):
    assert re.search(r'<svg id="pic-[a-z]+" role="img" aria-label="[^"]+"',
                     picture)
    assert all(len(words.split()) <= 3 for words in text_runs(picture))
    assert picture.count("<rect") >= 3
    assert "shape-rendering" in picture


def test_variant_picture_shows_each_look_at_three_sizes():
    picture = draw.variant_picture("walker")
    for scale in (8, 4, 1):
        assert picture.count("scale(%d)" % scale) == 3
    assert set(text_runs(picture)) == {"working", "done", "waiting on you"}


def test_cards_open_with_the_overview_then_one_card_for_each_buddy():
    cites = draw.record_text()[1]
    listing = draw.cards(cites)
    ids = [c["id"] for c in listing]
    assert ids[0] == "c-overview" and ids[-1] == "q-choice"
    assert ids[1:-1] == ["c-%s" % v.replace("_", "-")
                         for v in draw.BUDDY_ORDER]
    assert len(listing) <= 12
    for card in listing:
        assert card["picture"].startswith("<svg") and card["lines"]
    choices = listing[-1]["choices"]
    assert all(len(c.split()) == 1 for c in choices)
    assert choices == [draw.VARIANTS[v]["short"] for v in (
        ("pixel_buddy",) + draw.BUDDY_ORDER)] + ["None"]
    assert listing[-1]["recommended"] in choices[:-1]
    for card in listing[1:-1]:
        assert 'data-variant="pixel_buddy"' in card["picture"]


def test_the_page_keeps_the_overview_and_question_ids_across_rounds():
    ids = {c["id"] for c in draw.cards(draw.record_text()[1])}
    assert {"c-overview", "q-choice"} <= ids


def test_record_cites_lines_that_hold_the_words_it_describes():
    text, cites = draw.record_text()
    lines = text.split("\n")

    def cited(key):
        span = [int(n) for n in cites[key].split("-")]
        return " ".join(lines[span[0] - 1:span[-1]])

    assert "round compass" in cited("overview") or "compass" in cited(
        "overview")
    for variant in draw.ALL_ORDER:
        assert any(s in cited(variant) for s in draw.SECTIONS[variant])
    assert "Done" in cited("looks")
    assert cited("choice").startswith("- Which character should Compass")
    assert any(s in cited("simple") for s in draw.SIMPLE_LINES)
    assert draw.SIMPLE_ASK in cited("decisions")
    assert any(s in cited("chibi") for s in draw.CHIBI_LINES)
    assert draw.CHIBI_ASK in cited("decisions")
    assert "Shine is the Hiker face to pick" in cited("choice")
    assert draw.NOTE_N1 in cited("decisions")
    assert "Decisions from the review" in lines[
        int(cites["decisions"].split("-")[0]) - 2]
    assert "Hub keeps its face clear" in cited("choice")
    assert "Walker is the closest" in cited("choice")
    assert text.startswith("---\ntitle:") and "type: research" in text
    assert "status: draft" in text and "created: 2026-12-19" in text


def test_source_and_record_carry_no_em_or_en_dash():
    source = (DRAW_DIR / "draw.py").read_text(encoding="utf-8")
    record = draw.record_text()[0]
    page = (draw.preview_page() + draw.grid_picture() + draw.simple_picture()
            + draw.chibi_picture() + draw.more_picture())
    for text in (source, record, page):
        assert "\u2014" not in text and "\u2013" not in text


# ----- the Hiker faces: the Hiker's case, palette and needle with new eyes
# and mouth

FACE_COMBOS = [(v, look) for v in draw.FACE_ORDER for look in draw.LOOKS]
HEADINGS = (None, 0, 15, 90, 195, 345)


def face_pixels(variant, look):
    """The pixels of the over layer, where the eyes, mouth and hub sit."""
    over = draw.parts(variant, look)["over"]
    return {(x, y) for y in range(16) for x in range(16)
            if over.get(x, y) != "."}


@pytest.mark.parametrize("face,look", FACE_COMBOS)
def test_a_hiker_face_keeps_the_hiker_dial_needle_and_marks(face, look):
    hiker, new = draw.parts("hiker", look), draw.parts(face, look)
    assert new["under"].lines() == hiker["under"].lines()
    assert (new["fwd"], new["back"], new["tail"]) == (
        hiker["fwd"], hiker["back"], hiker["tail"])
    for heading in HEADINGS[1:]:
        assert (draw.needle_canvas(face, look, heading).lines()
                == draw.needle_canvas("hiker", look, heading).lines())


@pytest.mark.parametrize("face,look", FACE_COMBOS)
def test_a_hiker_face_differs_from_the_hiker_only_in_eye_and_mouth_pixels(
        face, look):
    hub = {(7, 7), (8, 7), (7, 8), (8, 8)}
    for heading in HEADINGS:
        old, new = (draw.sprite("hiker", look, heading),
                    draw.sprite(face, look, heading))
        changed = {(x, y) for y in range(16) for x in range(16)
                   if old[y][x] != new[y][x]}
        assert changed, "the face must change something"
        assert changed <= face_pixels("hiker", look) | face_pixels(face, look)
        assert not changed & hub
        assert all(3 <= x <= 12 and 3 <= y <= 12 for x, y in changed)
        eyes = {p for p in changed if p[1] <= 8}
        mouth = {p for p in changed if p[1] >= 9}
        assert eyes and mouth, "both eyes and mouth change"


@pytest.mark.parametrize("face,look", FACE_COMBOS)
def test_a_hiker_face_draws_the_hub_and_only_hiker_letters(face, look):
    over = draw.parts(face, look)["over"]
    assert all(over.get(x, y) == "w" for x, y in
               [(7, 7), (8, 7), (7, 8), (8, 8)])
    hiker_letters = set()
    for heading in HEADINGS:
        hiker_letters |= set("".join(draw.sprite("hiker", look, heading)))
    used = set("".join(over.lines())) - {"."}
    assert used <= {"w", "d"}
    for heading in HEADINGS:
        assert set("".join(draw.sprite(face, look, heading))) <= (
            hiker_letters | {"y"})


@pytest.mark.parametrize("face", draw.FACE_ORDER)
def test_a_hiker_face_is_mirror_symmetric_in_every_look(face):
    for look in draw.LOOKS:
        pixels = face_pixels(face, look)
        left = {(x, y) for x, y in pixels if x <= 7}
        right = {(15 - x, y) for x, y in pixels if x >= 8}
        # the cat's waiting look lifts its left brow above the right one
        expected = ({(5, 3), (6, 3), (4, 4), (5, 4)}
                    if (face, look) == ("cat", "waiting") else set())
        assert left ^ right == expected, (face, look)


@pytest.mark.parametrize("face", draw.FACE_ORDER)
def test_each_hiker_face_has_its_own_eyes_and_mouth(face):
    others = [f for f in draw.FACE_ORDER if f != face] + ["hiker"]
    for look in draw.LOOKS:
        mine = draw.sprite(face, look, 0)
        for other in others:
            assert mine != draw.sprite(other, look, 0), (face, other, look)


@pytest.mark.parametrize("face", draw.FACE_ORDER)
def test_a_hiker_face_waits_with_raised_brows_above_its_eyes(face):
    brows = {p for p in face_pixels(face, "waiting") if p[1] <= 4}
    assert brows - face_pixels(face, "working")


@pytest.mark.parametrize("face", draw.FACE_ORDER)
def test_a_hiker_face_done_look_smiles_and_keeps_the_needle_north(face):
    rows = draw.sprite(face, "done")
    assert {x for x, _ in letters(rows, "n")} <= {7, 8}
    smile = [(x, y) for x, y in face_pixels(face, "done") if y >= 10]
    assert len({x for x, _ in smile}) >= 4, "the smile spans four columns"
    assert any(y >= 11 for _, y in smile)


# ----- the simple Hiker: a plain case, a short needle, faces clear of it

SIMPLE_COMBOS = [(v, look) for v in draw.SIMPLE_ORDER for look in draw.LOOKS]
SIMPLE_FRAMES = sorted(set(draw.SPIN_HEADINGS) | set(draw.WOBBLE_HEADINGS)
                       | set(draw.LOOK_HEADING.values()))


def pixel_set(canvas):
    return {(x, y) for y in range(16) for x in range(16)
            if canvas.get(x, y) != "."}


def coloured(rows):
    return sum(char != "." for row in rows for char in row)


@pytest.mark.parametrize("variant,look", SIMPLE_COMBOS)
def test_a_simple_sprite_is_16_by_16_and_uses_only_the_palette(variant, look):
    for heading in HEADINGS:
        rows = draw.sprite(variant, look, heading)
        assert len(rows) == 16 and all(len(row) == 16 for row in rows)
        assert set("".join(rows)) <= set(draw.PALETTE) | {"."}


def test_the_simple_hiker_has_five_distinct_faces_in_every_look():
    assert len(draw.SIMPLE_ORDER) == 5
    assert set(draw.SIMPLE_ORDER) <= set(draw.VARIANTS)
    assert not set(draw.SIMPLE_ORDER) & set(draw.ALL_ORDER)
    for look in draw.LOOKS:
        sprites = {tuple(draw.sprite(v, look, 0)) for v in draw.SIMPLE_ORDER}
        assert len(sprites) == 5, look


@pytest.mark.parametrize("variant", draw.SIMPLE_ORDER)
def test_the_simple_looks_differ_pairwise(variant):
    for look_a in draw.LOOKS:
        for look_b in draw.LOOKS:
            if look_a < look_b:
                assert (draw.sprite(variant, look_a, 0)
                        != draw.sprite(variant, look_b, 0)), (look_a, look_b)


@pytest.mark.parametrize("variant", draw.SIMPLE_ORDER)
def test_the_simple_done_look_points_the_needle_north(variant):
    tip = letters(draw.sprite(variant, "done"), "n")
    assert tip and {x for x, _ in tip} <= {7, 8}
    assert max(y for _, y in tip) <= 8


@pytest.mark.parametrize("variant,look", SIMPLE_COMBOS)
def test_the_simple_needle_never_overlaps_an_eye_brow_or_mouth_pixel(
        variant, look):
    layers = draw.parts(variant, look)
    face = pixel_set(layers["face"])
    assert face, "the face draws something"
    headings = set(SIMPLE_FRAMES) | set(range(0, 360, 5))
    for heading in headings:
        tip, tail = draw.needle_pixels(heading, layers["fwd"], layers["back"])
        assert not (tip | tail) & face, (variant, look, heading)


@pytest.mark.parametrize("variant,look", SIMPLE_COMBOS)
def test_the_simple_face_sits_above_and_below_the_hub(variant, look):
    face = pixel_set(draw.parts(variant, look)["face"])
    assert all(y <= 5 or y >= 11 for _, y in face)
    assert any(y <= 5 for _, y in face) and any(y >= 11 for _, y in face)


@pytest.mark.parametrize("variant,look", SIMPLE_COMBOS)
def test_the_simple_body_keeps_one_ring_colour_a_plain_dial_and_one_north_mark(
        variant, look):
    under = draw.parts(variant, look)["under"]
    assert set("".join(under.lines())) == {".", "b", "d", "r"}
    assert len(letters(under.lines(), "r")) == 2
    assert {x for x, _ in letters(under.lines(), "r")} == {7, 8}


@pytest.mark.parametrize("variant", draw.SIMPLE_ORDER)
def test_the_simple_waiting_look_lifts_brows_above_the_eyes(variant):
    brows = pixel_set(draw.parts(variant, "waiting")["face"])
    working = pixel_set(draw.parts(variant, "working")["face"])
    assert {p for p in brows - working if p[1] <= 3}


@pytest.mark.parametrize("look", draw.LOOKS)
def test_the_simple_body_uses_fewer_pixels_and_colours_than_the_hiker(look):
    hiker = draw.sprite("hiker", look, 0)
    simple = draw.sprite("simple", look, 0)
    assert coloured(simple) < coloured(hiker)
    assert len(set("".join(simple)) - {"."}) < len(set("".join(hiker)) - {"."})
    simple_body = draw.parts("simple", look)["under"].lines()
    hiker_body = draw.parts("hiker", look)["under"].lines()
    assert coloured(simple_body) < coloured(hiker_body)


@pytest.mark.parametrize("variant", draw.SIMPLE_ORDER)
def test_the_simple_working_look_spins_and_waiting_wobbles_in_smil(variant):
    working = draw.sprite_group(variant, "working")
    assert working.count('attributeName="opacity"') >= 24
    assert "<script" not in working
    waiting = draw.sprite_group(variant, "waiting")
    assert waiting.count("data-heading=") == len(set(
        h % 360 for h in draw.WOBBLE_HEADINGS))


def test_the_simple_picture_shows_the_hiker_and_five_faces_at_8x_and_1x():
    picture = draw.simple_picture()
    assert picture.count("scale(8)") == 18 and picture.count("scale(1)") >= 18
    for variant in ("hiker",) + draw.SIMPLE_ORDER:
        assert 'data-variant="%s"' % variant in picture
    assert all(len(w.split()) <= 3 for w in text_runs(picture))
    assert "shape-rendering" in picture


def test_the_original_hiker_and_its_faces_are_unchanged_by_the_simple_body():
    assert draw.VARIANT_ORDER == ("pocket", "hiker", "hub", "walker")
    assert draw.FACE_ORDER == ("dots", "cat", "sleepy", "shine")
    assert "".join(draw.sprite("hiker", "done")).count("B") > 0
    assert len(draw.ALL_ORDER) == 8


# ----- the chibi Hiker: the simple Hiker's colours with a body that is mostly
# head, low wide eyes, blush, a tiny mouth and small feet or hands

CHIBI_COMBOS = [(v, look) for v in draw.CHIBI_ORDER for look in draw.LOOKS]


def chibi_headings(look):
    """The headings a look's needle takes: all of them while working, the
    wobble while waiting and north when done."""
    if look == "working":
        return set(draw.SPIN_HEADINGS) | set(range(0, 360, 5))
    if look == "waiting":
        return {h % 360 for h in draw.WOBBLE_HEADINGS} | set(
            range(-35, 36, 5))
    return {0}


@pytest.mark.parametrize("variant,look", CHIBI_COMBOS)
def test_a_chibi_sprite_is_16_by_16_and_uses_only_the_palette(variant, look):
    for heading in HEADINGS:
        rows = draw.sprite(variant, look, heading)
        assert len(rows) == 16 and all(len(row) == 16 for row in rows)
        assert set("".join(rows)) <= set(draw.PALETTE) | {"."}


def test_the_chibi_hiker_has_three_distinct_bodies_in_every_look():
    assert len(draw.CHIBI_ORDER) == 3
    assert set(draw.CHIBI_ORDER) <= set(draw.VARIANTS)
    assert not set(draw.CHIBI_ORDER) & (
        set(draw.ALL_ORDER) | set(draw.SIMPLE_ORDER))
    for look in draw.LOOKS:
        sprites = {tuple(draw.sprite(v, look, 0)) for v in draw.CHIBI_ORDER}
        assert len(sprites) == 3, look


@pytest.mark.parametrize("variant", draw.CHIBI_ORDER)
def test_the_chibi_looks_differ_pairwise(variant):
    for look_a in draw.LOOKS:
        for look_b in draw.LOOKS:
            if look_a < look_b:
                assert (draw.sprite(variant, look_a, 0)
                        != draw.sprite(variant, look_b, 0)), (look_a, look_b)


@pytest.mark.parametrize("variant", draw.CHIBI_ORDER)
def test_the_chibi_done_look_points_the_needle_north(variant):
    tip = letters(draw.sprite(variant, "done"), "n")
    assert tip and {x for x, _ in tip} <= {7, 8}
    assert max(y for _, y in tip) <= 8


@pytest.mark.parametrize("variant,look", CHIBI_COMBOS)
def test_the_chibi_needle_never_overlaps_an_eye_brow_or_mouth_pixel(
        variant, look):
    layers = draw.parts(variant, look)
    face = pixel_set(layers["face"])
    assert face, "the face draws something"
    for heading in chibi_headings(look):
        tip, tail = draw.needle_pixels(heading % 360, layers["fwd"],
                                       layers["back"])
        assert not (tip | tail) & face, (variant, look, heading)


@pytest.mark.parametrize("variant,look", CHIBI_COMBOS)
def test_the_chibi_face_draws_over_the_needle_it_never_hides_the_face(
        variant, look):
    face = draw.parts(variant, look)["face"]
    for heading in chibi_headings(look):
        rows = draw.sprite(variant, look, heading)
        for y in range(16):
            for x in range(16):
                if face.get(x, y) != ".":
                    assert rows[y][x] == face.get(x, y), (x, y, heading)


@pytest.mark.parametrize("variant,look", CHIBI_COMBOS)
def test_a_chibi_has_big_eyes_low_and_wide_with_one_shine_pixel_each(
        variant, look):
    face = draw.parts(variant, look)["face"].lines()
    if look == "done":
        eyes = {p for p in pixel_set(draw.parts(variant, look)["face"])
                if 8 <= p[1] <= 9}
        assert {x for x, _ in eyes} == {3, 4, 5, 10, 11, 12}
        return
    white = letters(face, "w")
    for lo, hi in ((3, 4), (11, 12)):
        eye = [(x, y) for x, y in white if lo <= x <= hi and 8 <= y <= 10]
        shine = [(x, y) for x, y in letters(face, "b") if lo <= x <= hi]
        assert len(eye) == 5 and len(shine) == 1
        assert shine[0][1] == 8
    assert not any(y < 8 for _, y in letters(face, "b"))


@pytest.mark.parametrize("variant,look", CHIBI_COMBOS)
def test_a_chibi_has_one_pink_cheek_pixel_each_side_and_a_tiny_mouth(
        variant, look):
    face = draw.parts(variant, look)["face"].lines()
    cheeks = letters(face, "p")
    assert len(cheeks) == 2 and cheeks[0][1] == cheeks[1][1]
    assert cheeks[0][0] + cheeks[1][0] == 15
    assert "p" in draw.PALETTE
    mouth = [p for p in letters(face, "w") if p[1] >= 11]
    assert 2 <= len(mouth) <= 4
    assert all(6 <= x <= 9 for x, _ in mouth)


@pytest.mark.parametrize("variant", draw.CHIBI_ORDER)
def test_the_chibi_waiting_look_lifts_slanted_brows_above_the_eyes(variant):
    waiting = pixel_set(draw.parts(variant, "waiting")["face"])
    working = pixel_set(draw.parts(variant, "working")["face"])
    brows = {p for p in waiting - working if p[1] <= 7}
    assert len(brows) == 4 and {x for x, _ in brows} == {3, 4, 11, 12}


@pytest.mark.parametrize("variant,look", CHIBI_COMBOS)
def test_the_chibi_case_keeps_the_simple_ring_dial_and_one_north_mark(
        variant, look):
    under = draw.parts(variant, look)["under"].lines()
    assert len(letters(under, "r")) == 2
    assert {x for x, _ in letters(under, "r")} == {7, 8}
    assert letters(under, "b") and letters(under, "d")
    assert set("".join(under)) <= {".", "b", "d", "r", "B", "y"}


@pytest.mark.parametrize("variant,look", CHIBI_COMBOS)
def test_the_chibi_head_is_most_of_the_figure(variant, look):
    under = draw.parts(variant, look)["under"].lines()
    head = len(letters(under, "b")) + len(letters(under, "d")) + len(
        letters(under, "r"))
    extras = len(letters(under, "B")) + len(letters(under, "y"))
    assert 0 < extras <= 8 and head > 10 * extras


def test_chibi_feet_and_hands_are_one_to_two_pixels_across():
    for look in draw.LOOKS:
        feet = letters(draw.parts("chibi_feet", look)["under"].lines(), "B")
        assert {y for _, y in feet} == {15}
        assert {x for x, _ in feet} == {5, 6, 9, 10}
        assert letters(draw.parts("chibi_hands", look)["under"].lines(),
                       "B") != feet
    for look in draw.LOOKS:
        hands = letters(draw.parts("chibi_hands", look)["under"].lines(), "B")
        assert len(hands) == 8
        assert all(x in (0, 1, 14, 15) for x, _ in hands)


def test_the_chibi_loop_adds_a_gold_loop_to_the_feet_body():
    for look in draw.LOOKS:
        loop = draw.parts("chibi_loop", look)["under"].lines()
        feet = draw.parts("chibi_feet", look)["under"].lines()
        assert letters(loop, "y") and not letters(feet, "y")
        assert letters(loop, "B") == letters(feet, "B")
        assert all(y == 0 for _, y in letters(loop, "y"))


def test_the_chibi_hands_rise_when_done_and_the_left_hand_when_waiting():
    def hand_rows(look, side):
        under = draw.parts("chibi_hands", look)["under"].lines()
        return {y for x, y in letters(under, "B")
                if (x <= 1) == (side == "left")}

    assert hand_rows("working", "left") == hand_rows("working", "right") == {
        9, 10}
    assert hand_rows("done", "left") == hand_rows("done", "right") == {4, 5}
    assert hand_rows("waiting", "left") == {4, 5}
    assert hand_rows("waiting", "right") == {9, 10}


@pytest.mark.parametrize("variant", draw.CHIBI_ORDER)
def test_a_chibi_never_covers_a_corner_mark(variant):
    assert draw.sprite(variant, "done")[2][1] == "y"
    assert draw.sprite(variant, "done")[3][1] == "y"
    assert draw.sprite(variant, "waiting")[0][14] == "y"
    assert draw.sprite(variant, "waiting")[4][14] == "y"


@pytest.mark.parametrize("variant", draw.CHIBI_ORDER)
def test_the_chibi_working_look_spins_and_waiting_wobbles_in_smil(variant):
    working = draw.sprite_group(variant, "working")
    assert working.count('attributeName="opacity"') >= 24
    assert "<script" not in working
    waiting = draw.sprite_group(variant, "waiting")
    assert waiting.count("data-heading=") == len(set(
        h % 360 for h in draw.WOBBLE_HEADINGS))


def test_the_chibi_picture_shows_simple_shine_and_three_chibis_at_8x_and_1x():
    picture = draw.chibi_picture()
    assert picture.count("scale(8)") == 12 and picture.count("scale(1)") >= 12
    for variant in ("simple_shine",) + draw.CHIBI_ORDER:
        assert 'data-variant="%s"' % variant in picture
    assert all(len(w.split()) <= 3 for w in text_runs(picture))
    assert "shape-rendering" in picture


def test_the_chibi_hiker_leaves_every_earlier_variant_unchanged():
    assert draw.VARIANT_ORDER == ("pocket", "hiker", "hub", "walker")
    assert draw.FACE_ORDER == ("dots", "cat", "sleepy", "shine")
    assert draw.SIMPLE_ORDER == ("simple", "simple_dots", "simple_cat",
                                 "simple_sleepy", "simple_shine")
    assert draw.CHIBI_ORDER == ("chibi_feet", "chibi_loop", "chibi_hands")
    assert draw.PALETTE["p"] == "#ff9eb5"
    assert len(draw.ALL_ORDER) == 8


# ----- the ten more designs: each its own outline, some on their own grid
# size, hub, needle letters and mark letter

MORE_COMBOS = [(v, look) for v in draw.MORE_ORDER for look in draw.LOOKS]


def silhouette(variant):
    """The pixels the body covers in the done look, without the needle or the
    marks, on a 16 by 16 grid (a 32 by 32 grid is folded two to one)."""
    layers = draw.parts(variant, "done")
    k = layers["size"] // 16
    return {(x // k, y // k) for canvas in (layers["under"], layers["over"])
            for x, y in canvas.painted()}


def test_there_are_ten_more_designs_and_none_replaces_an_earlier_one():
    assert len(draw.MORE_ORDER) == 10 == len(set(draw.MORE_ORDER))
    assert not set(draw.MORE_ORDER) & (set(draw.ALL_ORDER) | set(
        draw.SIMPLE_ORDER) | set(draw.CHIBI_ORDER))
    assert draw.CHIBI_ORDER == ("chibi_feet", "chibi_loop", "chibi_hands")
    assert draw.SIMPLE_ORDER[0] == "simple" and len(draw.ALL_ORDER) == 8


@pytest.mark.parametrize("variant,look", MORE_COMBOS)
def test_a_more_design_renders_its_look_on_its_own_square_grid(variant, look):
    size = draw.grid_size(variant)
    assert size in (16, 32)
    for heading in HEADINGS:
        rows = draw.sprite(variant, look, heading)
        assert len(rows) == size and all(len(r) == size for r in rows)
        assert set("".join(rows)) <= set(draw.PALETTE) | {"."}
        assert coloured(rows) > size * size // 6


@pytest.mark.parametrize("variant", draw.MORE_ORDER)
def test_a_more_design_needle_never_reaches_past_its_grid(variant):
    for look in draw.LOOKS:
        layers = draw.parts(variant, look)
        hx, hy = layers["hub"]
        for heading in range(0, 360, 5):
            # drawn on a much larger grid, so nothing is clipped away
            pixels = draw.needle_pixels(heading, layers["fwd"], layers["back"],
                                        layers["half_width"],
                                        (hx + 100, hy + 100), 1000)
            for part in pixels:
                assert part, (variant, look, heading)
                assert all(100 <= x < 100 + layers["size"]
                           and 100 <= y < 100 + layers["size"]
                           for x, y in part), (variant, look, heading)


@pytest.mark.parametrize("variant", draw.MORE_ORDER)
def test_the_three_looks_of_a_more_design_differ_at_the_same_heading(variant):
    frames = {tuple(draw.sprite(variant, look, 0)) for look in draw.LOOKS}
    assert len(frames) == 3


@pytest.mark.parametrize("variant", draw.MORE_ORDER)
def test_a_more_design_done_look_points_its_needle_north_from_its_hub(
        variant):
    layers = draw.parts(variant, "done")
    hx, hy = layers["hub"]
    tip = letters(draw.sprite(variant, "done"), layers["tip"])
    drawn_tip, _ = draw.needle_pixels(0, layers["fwd"], layers["back"],
                                      layers["half_width"], layers["hub"],
                                      layers["size"])
    shown = set(tip) & drawn_tip
    assert shown, "the done look shows the needle's point"
    cx, cy = centroid(drawn_tip)
    assert cx == hx - 0.5 and cy < hy
    assert all(y <= hy for _, y in drawn_tip)


@pytest.mark.parametrize("variant", draw.MORE_ORDER)
def test_a_more_design_spins_through_24_frames_and_wobbles_through_several(
        variant):
    working = draw.needle_frames(variant, "working")
    assert len(re.findall(r'<g data-heading="\d+" opacity="\d">',
                          working)) == 24
    waiting = draw.needle_frames(variant, "waiting")
    headings = re.findall(r'data-heading="(\d+)"', waiting)
    assert len(headings) == len({h % 360 for h in draw.WOBBLE_HEADINGS}) > 1
    for markup, slots in ((working, 24), (waiting, len(draw.WOBBLE_HEADINGS))):
        tracks = animation_values(markup)
        for slot in range(slots):
            assert sum(int(t[slot]) for t in tracks) == 1
    assert "<animate" not in draw.needle_frames(variant, "done")


@pytest.mark.parametrize("variant", draw.MORE_ORDER)
def test_the_working_needle_of_a_more_design_shows_in_every_frame(variant):
    seen = set()
    for heading in draw.SPIN_HEADINGS:
        rows = draw.sprite(variant, "working", heading)
        seen.add(tuple(rows))
    assert len(seen) >= 12, "the spin is visible frame to frame"


@pytest.mark.parametrize("variant,look", [
    (v, look) for v in draw.MORE_ORDER for look in ("done", "waiting")])
def test_a_more_design_shows_its_whole_corner_mark(variant, look):
    layers = draw.parts(variant, look)
    rows = draw.sprite(variant, look)
    for x, y in draw.corner_marks(look, layers["size"]):
        assert rows[y][x] == layers["mark"], (x, y)


@pytest.mark.parametrize("variant", draw.MORE_ORDER)
def test_a_more_design_outline_differs_from_every_other_variant(variant):
    mine = silhouette(variant)
    for other in draw.VARIANTS:
        if other != variant:
            assert len(mine ^ silhouette(other)) >= 12, other


def test_the_sixteen_pixel_more_designs_differ_from_each_other_clearly():
    small = [v for v in draw.MORE_ORDER if draw.grid_size(v) == 16]
    assert len(small) == 9
    for i, a in enumerate(small):
        for b in small[i + 1:]:
            assert len(silhouette(a) ^ silhouette(b)) >= 20, (a, b)


def test_pin_is_two_colours_and_retro_is_four_greens():
    for look in draw.LOOKS:
        for heading in HEADINGS:
            assert set("".join(draw.sprite("pin", look, heading))) == {
                ".", "b", "w"}
            assert set("".join(draw.sprite("retro", look, heading))) <= {
                ".", "1", "2", "3", "4"}


def test_sprout_antenna_hides_behind_the_head_when_it_points_down():
    up = letters(draw.sprite("sprout", "working", 0), "n")
    down = letters(draw.sprite("sprout", "working", 180), "n")
    assert up and all(y <= 2 for _, y in up)
    assert not down


def test_watch_lid_opens_wider_when_done():
    def lid(look):
        under = draw.parts("watch", look)["under"].lines()
        return [(x, y) for x, y in draw.Canvas().cells()
                if x <= 4 and y >= 4 and under[y][x] != "."]

    assert len(lid("done")) > 2 * len(lid("working"))
    assert lid("working") == lid("waiting")
    assert min(x for x, _ in lid("done")) == 0


def test_lantern_glass_lights_up_gold_only_when_done():
    def gold(look):
        return len(letters(draw.parts("lantern", look)["under"].lines(), "y"))

    assert gold("working") == gold("waiting") == 0
    assert gold("done") >= 40


def test_explorer_hat_tips_back_while_it_waits():
    def hat(look):
        over = draw.parts("explorer", look)["over"].lines()
        return {p for p in letters(over, "k") + letters(over, "K")
                + letters(over, "h")}

    assert hat("working") == hat("done")
    tipped = hat("waiting")
    assert tipped != hat("working")
    assert min(y for x, y in tipped if x <= 3) < min(
        y for x, y in tipped if x >= 12)


def test_chibi_32_needle_never_touches_its_eyes_brows_or_mouth():
    for look in draw.LOOKS:
        layers = draw.parts("chibi_big", look)
        face = layers["face"].painted()
        assert face
        for heading in chibi_headings(look):
            tip, tail = draw.needle_pixels(
                heading % 360, layers["fwd"], layers["back"],
                layers["half_width"], layers["hub"], layers["size"])
            assert not (tip | tail) & face, (look, heading)


def test_chibi_32_marks_grow_to_two_by_two_blocks():
    assert len(draw.corner_marks("done", 32)) == 4 * len(
        draw.corner_marks("done"))
    rows = draw.sprite("chibi_big", "waiting")
    assert rows[0][28:32] == "yyyy" and rows[9][28:32] == "yyyy"


def test_the_more_picture_shows_every_more_design_at_4x_and_1x():
    picture = draw.more_picture()
    for variant in draw.MORE_ORDER:
        assert picture.count('data-variant="%s"' % variant) == 6
    assert re.search(r'<svg id="pic-[a-z]+" role="img" aria-label="[^"]+"',
                     picture)
    assert all(len(w.split()) <= 3 for w in text_runs(picture))
    assert picture.count("scale(4)") == 27 and picture.count("scale(2)") == 3


@pytest.mark.parametrize("variant", draw.MORE_ORDER)
def test_a_more_design_card_picture_shows_three_looks_at_three_sizes(variant):
    picture = draw.variant_picture(variant)
    assert picture.count('data-variant="%s"' % variant) == 9
    assert all(len(w.split()) <= 3 for w in text_runs(picture))
    assert 'id="pic-%s"' % variant in picture


def test_the_choice_picture_offers_every_variant():
    picture = draw.choice_picture()
    for variant in draw.VARIANTS:
        assert 'data-variant="%s"' % variant in picture


def test_the_record_describes_each_more_design_in_the_lines_its_card_cites():
    text, cites = draw.record_text()
    lines = text.split("\n")

    def cited(key):
        span = [int(n) for n in cites[key].split("-")]
        return " ".join(lines[span[0] - 1:span[-1]])

    for variant in draw.MORE_ORDER:
        assert all(s in cited(variant) for s in draw.MORE_SECTIONS[variant])
    assert all(s in cited("more") for s in draw.MORE_LINES)
    assert draw.MORE_CHOICE_NOTE in cited("choice")
    assert cited("choice").startswith("- Which character should Compass")


def test_the_preview_page_draws_a_32_grid_design_at_its_own_size():
    page = draw.preview_page()
    assert 'viewBox="0 0 32 32"' in page
    assert '<svg width="256" height="256" viewBox="0 0 32 32">' in page
    for variant in draw.MORE_ORDER:
        assert draw.VARIANTS[variant]["name"] in page


def test_the_overview_and_choice_pictures_show_every_offered_design():
    listing = draw.cards(draw.record_text()[1])
    for card in (listing[0], listing[-1]):
        shown = re.findall(r'data-variant="([a-z_]+)" data-look="done"',
                           card["picture"])
        assert sorted(set(shown)) == sorted(("pixel_buddy",)
                                            + draw.BUDDY_ORDER)
    assert 'id="pic-cast"' in listing[0]["picture"]


def test_every_card_fits_the_page_word_limits():
    for card in draw.cards(draw.record_text()[1]):
        assert len(card["headline"].split()) <= 25, card["id"]
        words = 0
        for item in card["text"]:
            if isinstance(item, dict):
                words += len(item["label"].split()) + len(item["text"].split())
            else:
                words += len(item.split())
        assert words <= 60, (card["id"], words)


# ----- the compass roses: map and chart roses whose rose or needle turns

ROSE_COMBOS = [(v, look) for v in draw.ROSE_ORDER for look in draw.LOOKS]
ROSE_HEADINGS = sorted(set(draw.SPIN_HEADINGS) | {
    h % 360 for h in draw.WOBBLE_HEADINGS})


def turning(variant, look, heading):
    """The pixels of the part that turns at a heading."""
    return draw.needle_canvas(variant, look, heading).painted()


def test_there_are_ten_roses_listed_before_the_earlier_designs():
    assert len(draw.ROSE_ORDER) == 10 == len(set(draw.ROSE_ORDER))
    assert not set(draw.ROSE_ORDER) & (set(draw.ALL_ORDER) | set(
        draw.MORE_ORDER) | set(draw.SIMPLE_ORDER) | set(draw.CHIBI_ORDER))
    text, cites = draw.record_text()
    first_rose = int(cites[draw.ROSE_ORDER[0]].split("-")[0])
    first_old = int(cites[draw.ALL_ORDER[0]].split("-")[0])
    assert first_rose < first_old
    assert text.index("## Compass roses") < text.index("## Pocket")


@pytest.mark.parametrize("variant,look", ROSE_COMBOS)
def test_a_rose_renders_its_look_on_its_own_grid_in_palette_letters(
        variant, look):
    size = draw.grid_size(variant)
    assert size in (16, 32)
    for heading in (None, 0, 15, 45, 90, 200, 330):
        rows = draw.sprite(variant, look, heading)
        assert len(rows) == size and all(len(r) == size for r in rows)
        assert set("".join(rows)) <= set(draw.PALETTE) | {"."}


@pytest.mark.parametrize("variant", draw.ROSE_ORDER)
def test_a_rose_turning_part_stays_inside_its_grid_and_never_vanishes(
        variant):
    size = draw.grid_size(variant)
    north = len(turning(variant, "working", 0))
    for heading in range(0, 360, 5):
        pixels = turning(variant, "working", heading)
        # clipping at the grid edge or a point dropping out would shrink it
        assert len(pixels) >= 0.8 * north, (variant, heading)
        assert all(0 <= x < size and 0 <= y < size for x, y in pixels)


@pytest.mark.parametrize("variant", draw.ROSE_ORDER)
def test_a_rose_leaves_the_bottom_row_clear_unless_it_holds_a_letter(
        variant):
    size = draw.grid_size(variant)
    for look in draw.LOOKS:
        for heading in ROSE_HEADINGS:
            rows = draw.sprite(variant, look, heading)
            marks = set(draw.corner_marks(look, size))
            for x, y in [(x, size - 1) for x in range(size)]:
                assert rows[y][x] == "." or (x, y) in marks or (
                    variant == "rose_classic"), (variant, look, x, y)


@pytest.mark.parametrize("variant", draw.ROSE_ORDER)
def test_the_three_looks_of_a_rose_differ_at_the_same_heading(variant):
    frames = {tuple(draw.sprite(variant, look, 0)) for look in draw.LOOKS}
    assert len(frames) == 3


@pytest.mark.parametrize("variant", draw.ROSE_ORDER)
def test_a_rose_turns_through_24_frames_and_wobbles_through_several(variant):
    working = draw.needle_frames(variant, "working")
    assert len(re.findall(r'<g data-heading="\d+" opacity="\d">',
                          working)) == 24
    waiting = draw.needle_frames(variant, "waiting")
    assert len(re.findall(r'data-heading="(\d+)"', waiting)) == len(
        {h % 360 for h in draw.WOBBLE_HEADINGS}) > 1
    for markup, slots in ((working, 24), (waiting, len(draw.WOBBLE_HEADINGS))):
        tracks = animation_values(markup)
        for slot in range(slots):
            assert sum(int(t[slot]) for t in tracks) == 1
    assert "<animate" not in draw.needle_frames(variant, "done")


@pytest.mark.parametrize("variant", draw.ROSE_ORDER)
def test_every_frame_of_a_rose_spin_is_a_different_picture(variant):
    frames = {tuple(draw.sprite(variant, "working", h))
              for h in draw.SPIN_HEADINGS}
    assert len(frames) >= 20


@pytest.mark.parametrize("variant", draw.ROSE_ORDER)
def test_a_rose_done_look_points_north_with_red_at_the_top(variant):
    layers = draw.parts(variant, "done")
    size, (hx, hy) = layers["size"], layers["hub"]
    north = turning(variant, "done", 0)
    # at heading 0 the turning part is balanced about the north line
    cx, _ = centroid(north)
    assert abs(cx - (hx - 0.5)) <= 0.6, cx
    canvas = draw.needle_canvas(variant, "done", 0)
    top = min(y for _, y in north)
    tip = [(x, y) for x, y in north if y <= top + 2]
    assert any(abs(x + 0.5 - hx) <= 2 and canvas.get(x, y) in {
        "n", "r", "R", "u", "y", "w"} for x, y in tip), tip
    assert top < hy - size // 4


@pytest.mark.parametrize("variant", draw.ROSE_ORDER)
def test_a_rose_done_look_lights_a_north_cue_the_working_look_lacks(variant):
    working = draw.sprite(variant, "working", 0)
    done = draw.sprite(variant, "done", 0)
    size = draw.grid_size(variant)
    marks = set(draw.corner_marks("done", size))
    changed = {(x, y) for y in range(size) for x in range(size)
               if working[y][x] != done[y][x] and (x, y) not in marks}
    assert changed, "done shows more than the sparkle"
    assert any(y < size // 2 or x < 2 or x > size - 3 for x, y in changed)


@pytest.mark.parametrize("variant", draw.ROSE_ORDER)
def test_a_rose_waiting_look_differs_from_working_beyond_the_mark(variant):
    size = draw.grid_size(variant)
    marks = set(draw.corner_marks("waiting", size))
    working = draw.sprite(variant, "working", 0)
    waiting = draw.sprite(variant, "waiting", 0)
    assert any(working[y][x] != waiting[y][x] and (x, y) not in marks
               for y in range(size) for x in range(size))


@pytest.mark.parametrize("variant,look", [
    (v, look) for v in draw.ROSE_ORDER for look in ("done", "waiting")])
def test_a_rose_shows_its_whole_corner_mark(variant, look):
    layers = draw.parts(variant, look)
    for heading in (None, 0) + tuple(
            h % 360 for h in draw.WOBBLE_HEADINGS):
        rows = draw.sprite(variant, look, heading)
        for x, y in draw.corner_marks(look, layers["size"]):
            assert rows[y][x] == layers["mark"], (x, y, heading)


def test_the_roses_differ_from_each_other_and_from_every_earlier_design():
    for variant in draw.ROSE_ORDER:
        mine = draw.sprite(variant, "done", 0)
        for other in draw.VARIANTS:
            if other == variant or other in draw.FACE_ROSE_ORDER:
                continue
            theirs = draw.sprite(other, "done", 0)
            if len(theirs) != len(mine):
                continue
            changed = sum(a != b for ra, rb in zip(mine, theirs)
                          for a, b in zip(ra, rb))
            assert changed >= len(mine) * len(mine) // 10, (variant, other)


def test_the_rose_silhouettes_differ_pairwise():
    small = {}
    for variant in draw.ROSE_ORDER:
        small[variant] = silhouette(variant) | {
            (x // (draw.grid_size(variant) // 16), y // (
                draw.grid_size(variant) // 16))
            for x, y in turning(variant, "done", 0)}
    for i, a in enumerate(draw.ROSE_ORDER):
        for b in draw.ROSE_ORDER[i + 1:]:
            if draw.grid_size(a) == draw.grid_size(b):
                assert len(small[a] ^ small[b]) >= 10, (a, b)


def test_classic_letters_stay_still_while_the_rose_turns_and_n_lights_up():
    working = draw.parts("rose_classic", "working")["over"]
    for look, colour in (("working", "w"), ("done", "y"), ("waiting", "n")):
        over = draw.parts("rose_classic", look)["over"]
        assert over.get(14, 0) == colour
        assert over.get(28, 14) == working.get(28, 14) == "w"
    for heading in (0, 45, 90):
        rows = draw.sprite("rose_classic", "working", heading)
        assert rows[0][14] == "w" and rows[14][28] == "w"


def test_eight_winds_and_brass_keep_the_rose_still_and_turn_a_needle():
    for variant in ("rose_eight", "rose_brass"):
        layers = draw.parts(variant, "working")
        assert "turn" not in layers
        assert draw.needle_canvas(variant, "working", 90).painted() != \
            draw.needle_canvas(variant, "working", 0).painted()
        under = layers["under"].lines()
        assert draw.parts(variant, "waiting")["under"].lines() == under or (
            variant == "rose_eight")


def test_mariner_and_bearing_markers_light_gold_when_done_and_red_waiting():
    for variant in ("rose_mariner", "rose_bearing"):
        colours = {look: draw.parts(variant, look)["over"].get(15, 0)
                   for look in draw.LOOKS}
        assert colours == {"working": "m", "done": "y", "waiting": "n"}


def test_bearing_red_tick_meets_the_marker_only_at_north():
    north = draw.needle_canvas("rose_bearing", "done", 0)
    assert {north.get(15, 3), north.get(16, 3)} & {"n"}
    east = draw.needle_canvas("rose_bearing", "working", 90)
    assert "n" not in {east.get(x, y) for x in range(13, 19)
                       for y in range(0, 6)}


def test_mariner_has_sixteen_points():
    canvas = draw.needle_canvas("rose_mariner", "done", 0)
    tips = 0
    for i in range(16):
        x, y = draw._polar(16, 16, 22.5 * i, 5.0)
        if canvas.get(int(x), int(y)) != ".":
            tips += 1
    assert tips == 16


def test_fleur_north_arm_is_a_red_fleur_de_lis_wider_than_a_point():
    canvas = draw.needle_canvas("rose_fleur", "done", 0)
    red_rows = {}
    for x, y in canvas.painted():
        if canvas.get(x, y) in ("n", "r"):
            red_rows.setdefault(y, set()).add(x)
    assert red_rows and max(red_rows) < 16
    assert max(len(xs) for xs in red_rows.values()) >= 7


def test_antique_keeps_to_the_map_palette():
    allowed = {".", "P", "q", "Q", "R"}
    for look in draw.LOOKS:
        for heading in (0, 45, 200):
            assert set("".join(draw.sprite("rose_antique", look,
                                           heading))) <= allowed


def test_map_app_is_flat_and_rings_blue_when_done_amber_while_waiting():
    rings = {look: draw.parts("rose_app", look)["under"].get(3, 3)
             for look in draw.LOOKS}
    assert rings == {"working": "w", "done": "b", "waiting": "y"}
    for look in draw.LOOKS:
        layers = draw.parts("rose_app", look)
        body = set("".join(layers["under"].lines() + layers["over"].lines()
                           + draw.needle_canvas("rose_app", look,
                                                45).lines()))
        assert len(body - {"."}) <= 4


def test_little_rose_and_map_app_read_at_16_pixels():
    for variant in ("rose_little", "rose_app"):
        assert draw.grid_size(variant) == 16
        rows = draw.sprite(variant, "done")
        red = letters(rows, "n") + letters(rows, "r")
        assert red and max(y for _, y in red) < 8
        assert coloured(rows) >= 40


def test_rose_face_keeps_its_face_small_and_drawn_over_the_rose():
    for look in draw.LOOKS:
        layers = draw.parts("rose_face", look)
        face = layers["face"].painted()
        assert face and all(12 <= x <= 19 and 11 <= y <= 20
                            for x, y in face)
        for heading in (0, 45, 200):
            rows = draw.sprite("rose_face", look, heading)
            assert all(rows[y][x] == layers["face"].get(x, y)
                       for x, y in face)


def test_every_rose_card_picture_shows_its_three_looks_at_three_sizes():
    for variant in draw.ROSE_ORDER:
        picture = draw.variant_picture(variant)
        assert picture.count('data-variant="%s"' % variant) == 9
        assert all(len(w.split()) <= 3 for w in text_runs(picture))


def test_the_record_describes_each_rose_in_the_lines_its_card_cites():
    text, cites = draw.record_text()
    lines = text.split("\n")

    def cited(key):
        span = [int(n) for n in cites[key].split("-")]
        return " ".join(lines[span[0] - 1:span[-1]])

    for variant in draw.ROSE_ORDER:
        assert all(s in cited(variant) for s in draw.ROSE_SECTIONS[variant])
    assert all(s in cited("roses") for s in draw.ROSE_LINES)
    assert draw.ROSE_CHOICE_NOTE in cited("choice")


# ----- the rose characters: a rose style with a face and a personality

CHARACTER_COMBOS = [(v, look) for v in draw.CHARACTER_ORDER
                    for look in draw.LOOKS]
HOPPERS = tuple(v for v in draw.CHARACTER_ORDER if v != "char_cardinal")
WAVERS = ("char_skipper", "char_bezel")


def face_set(variant, look):
    return draw.parts(variant, look)["face"].painted()


def test_there_are_ten_characters_listed_first_in_the_record():
    assert len(draw.CHARACTER_ORDER) == 10 == len(set(draw.CHARACTER_ORDER))
    assert not set(draw.CHARACTER_ORDER) & set(draw.ROSE_ORDER)
    text, cites = draw.record_text()
    assert text.index("## Rose characters") < text.index("## Compass roses")
    first = int(cites[draw.CHARACTER_ORDER[0]].split("-")[0])
    assert first < int(cites[draw.ROSE_ORDER[0]].split("-")[0])
    assert draw.CHARACTER_CHOICE_NOTE in text


@pytest.mark.parametrize("variant,look", CHARACTER_COMBOS)
def test_a_character_renders_its_look_on_its_grid_in_palette_letters(
        variant, look):
    size = draw.grid_size(variant)
    assert size in (16, 32)
    for heading in (None, 0, 15, 45, 90, 200, 330):
        rows = draw.sprite(variant, look, heading)
        assert len(rows) == size and all(len(r) == size for r in rows)
        assert set("".join(rows)) <= set(draw.PALETTE) | {"."}
        assert coloured(rows) > size * size // 10


@pytest.mark.parametrize("variant", draw.CHARACTER_ORDER)
def test_a_character_turning_part_stays_whole_inside_its_grid(variant):
    size = draw.grid_size(variant)
    layers = draw.parts(variant, "working")
    for heading in range(0, 360, 5):
        pixels = turning(variant, "working", heading)
        assert pixels and all(0 <= x < size and 0 <= y < size
                              for x, y in pixels)
        if "turn" not in layers:
            hx, hy = layers["hub"]
            tip, tail = draw.needle_pixels(
                heading, layers["fwd"], layers["back"], layers["half_width"],
                (hx + 100, hy + 100), 1000)
            assert all(100 <= x < 100 + size and 100 <= y < 100 + size
                       for x, y in tip | tail)
    if "turn" in layers:
        counts = [len(turning(variant, "working", h))
                  for h in range(0, 360, 5)]
        assert min(counts) >= 0.7 * max(counts), "nothing is clipped away"


@pytest.mark.parametrize("variant", draw.CHARACTER_ORDER)
def test_the_three_looks_of_a_character_differ_at_the_same_heading(variant):
    frames = {tuple(draw.sprite(variant, look, 0)) for look in draw.LOOKS}
    assert len(frames) == 3
    faces = {frozenset(face_set(variant, look)) for look in draw.LOOKS}
    assert len(faces) == 3, "each look has its own expression"


@pytest.mark.parametrize("variant", draw.CHARACTER_ORDER)
def test_a_character_spins_in_24_frames_wobbles_in_several_rests_when_done(
        variant):
    working = draw.needle_frames(variant, "working")
    assert len(re.findall(r'<g data-heading="\d+" opacity="\d">',
                          working)) == 24
    waiting = draw.needle_frames(variant, "waiting")
    assert len(re.findall(r'data-heading="(\d+)"', waiting)) > 1
    for markup, slots in ((working, 24), (waiting, len(draw.WOBBLE_HEADINGS))):
        tracks = animation_values(markup)
        for slot in range(slots):
            assert sum(int(t[slot]) for t in tracks) == 1
    assert "<animate" not in draw.needle_frames(variant, "done")
    frames = {tuple(draw.sprite(variant, "working", h))
              for h in draw.SPIN_HEADINGS}
    assert len(frames) >= 20


@pytest.mark.parametrize("variant", draw.CHARACTER_ORDER)
def test_a_character_done_look_points_its_rose_or_needle_north(variant):
    layers = draw.parts(variant, "done")
    hx, hy = layers["hub"]
    north = turning(variant, "done", 0)
    cx, cy = centroid(north)
    assert abs(cx - (hx - 0.5)) <= 1.0, cx
    top = min(y for _, y in north)
    canvas = draw.needle_canvas(variant, "done", 0)
    assert any(abs(x + 0.5 - hx) <= 3 for x, y in north if y <= top + 1)
    assert {canvas.get(x, y) for x, y in north if y <= top + 3} & {
        "n", "r", "R", "u", "y", "w", "b"}
    assert top < hy


@pytest.mark.parametrize("variant,look", CHARACTER_COMBOS)
def test_a_character_face_always_shows_over_what_turns(variant, look):
    face = draw.parts(variant, look)["face"]
    assert face.painted()
    for heading in (0, 30, 90, 180, 270, 330):
        rows = draw.sprite(variant, look, heading)
        for x, y in face.painted():
            assert rows[y][x] == face.get(x, y), (x, y, heading)


@pytest.mark.parametrize("variant", draw.CHARACTER_ORDER)
def test_a_waiting_character_lifts_its_brows_above_its_working_eyes(variant):
    working = face_set(variant, "working")
    waiting = face_set(variant, "waiting")
    assert min(y for _, y in waiting) < min(y for _, y in working)


@pytest.mark.parametrize("variant", draw.CHARACTER_ORDER)
def test_a_done_character_smiles_wider_than_it_does_while_working(variant):
    def mouth(look):
        face = face_set(variant, look)
        low = max(y for _, y in face)
        return {x for x, y in face if y >= low - 1
                and draw.parts(variant, look)["face"].get(x, y) != "p"}

    assert len(mouth("done")) > len(mouth("working"))


@pytest.mark.parametrize("variant", HOPPERS)
def test_a_done_character_hops_above_its_shadow(variant):
    working = draw.parts(variant, "working")
    done = draw.parts(variant, "done")
    assert done["hub"][1] < working["hub"][1]
    size = done["size"]
    bottom = draw.sprite(variant, "done")[size - 1] + draw.sprite(
        variant, "done")[size - 2]
    assert "d" in bottom or "q" in bottom


@pytest.mark.parametrize("variant,look", [
    (v, look) for v in draw.CHARACTER_ORDER for look in ("done", "waiting")])
def test_a_character_shows_its_whole_corner_mark(variant, look):
    layers = draw.parts(variant, look)
    wobble = tuple(h % 360 for h in draw.WOBBLE_HEADINGS)
    for heading in (None,) + (wobble if look == "waiting" else (0,)):
        rows = draw.sprite(variant, look, heading)
        for x, y in draw.corner_marks(look, layers["size"]):
            assert rows[y][x] == layers["mark"], (x, y, heading)


def character_outline(variant):
    layers = draw.parts(variant, "working")
    k = layers["size"] // 16
    cells = set()
    for canvas in (layers["under"], layers["over"],
                   draw.needle_canvas(variant, "working", 0)):
        cells |= {(x // k, y // k) for x, y in canvas.painted()}
    return cells


def test_the_characters_have_different_outlines():
    for i, a in enumerate(draw.CHARACTER_ORDER):
        for b in draw.CHARACTER_ORDER[i + 1:]:
            if draw.grid_size(a) == draw.grid_size(b):
                changed = character_outline(a) ^ character_outline(b)
                assert len(changed) >= 12, (a, b)


def test_each_character_differs_from_every_plain_rose():
    for variant in draw.CHARACTER_ORDER:
        mine = draw.sprite(variant, "done", 0)
        for rose in draw.ROSE_ORDER:
            theirs = draw.sprite(rose, "done", 0)
            if len(theirs) == len(mine):
                changed = sum(a != b for ra, rb in zip(mine, theirs)
                              for a, b in zip(ra, rb))
                assert changed >= len(mine) * len(mine) // 10, (variant, rose)


@pytest.mark.parametrize("variant", WAVERS)
def test_a_waving_character_raises_a_hand_only_while_waiting(variant):
    def raised(look):
        rows = draw.sprite(variant, look, 0)
        return [(x, y) for y in range(4, 14) for x in range(0, 2)
                if rows[y][x] != "."]

    assert raised("waiting") and not raised("working")


def test_cardinal_juggles_its_letters_and_raises_its_arms_when_done():
    def letter_cells(look, heading):
        return turning("char_cardinal", look, heading)

    assert letter_cells("working", 0) != letter_cells("working", 45)
    north = draw.needle_canvas("char_cardinal", "done", 0)
    assert {north.get(x, y) for x in range(13, 19) for y in range(0, 5)} & {
        "y"}
    waiting = draw.needle_canvas("char_cardinal", "waiting", 0)
    assert {waiting.get(x, y) for x in range(13, 19) for y in range(0, 5)} & {
        "n"}

    def arm_top(look):
        under = draw.parts("char_cardinal", look)["under"]
        return min(y for x, y in under.painted() if x <= 9)

    assert arm_top("done") < arm_top("working")


def test_navigator_needle_turns_on_the_compass_in_its_hands_below_the_face():
    layers = draw.parts("char_navigator", "working")
    face = layers["face"].painted()
    assert layers["hub"][1] > max(y for _, y in face)
    for heading in range(0, 360, 15):
        assert not turning("char_navigator", "working", heading) & face


def test_skipper_bezel_and_dot_north_cues_light_gold_when_done():
    def marker(variant, look):
        over = draw.parts(variant, look)["over"]
        top = min(y for x, y in over.painted() if x == 15)
        return {over.get(15, top)}

    for variant in ("char_skipper", "char_bezel"):
        assert {look: marker(variant, look) for look in draw.LOOKS} == {
            "working": {"m"}, "done": {"y"}, "waiting": {"n"}}
    dot = {look: draw.parts("char_dot", look)["over"] for look in draw.LOOKS}
    assert dot["done"].get(16, 7) == "y" and dot["working"].get(16, 9) == "w"


def test_sage_keeps_the_map_palette_and_warms_its_edge_when_done():
    allowed = {".", "P", "q", "Q", "R"}
    for look in draw.LOOKS:
        for heading in (0, 45, 200):
            assert set("".join(draw.sprite("char_sage", look,
                                           heading))) <= allowed
    assert "R" in "".join(draw.parts("char_sage", "done")["under"].lines())


def test_brassy_needle_never_touches_its_eyes_or_mouth():
    for look in draw.LOOKS:
        layers = draw.parts("char_brassy", look)
        face = {p for p in layers["face"].painted()
                if layers["face"].get(*p) != "p"}
        for heading in chibi_headings(look):
            tip, tail = draw.needle_pixels(
                heading % 360, layers["fwd"], layers["back"],
                layers["half_width"], layers["hub"], layers["size"])
            assert not (tip | tail) & face, (look, heading)


def test_twirl_is_16_pixels_and_zephyr_cloud_stays_while_its_rose_turns():
    assert draw.grid_size("char_twirl") == 16
    layers = draw.parts("char_zephyr", "working")
    cloud = layers["under"].lines()
    face = layers["face"].painted()
    for heading in (0, 90, 180):
        rows = draw.sprite("char_zephyr", "working", heading)
        assert all(rows[y][x] == cloud[y][x]
                   for y in range(4, 12) for x in range(2, 14)
                   if cloud[y][x] != "." and (x, y) not in face)


def test_the_record_describes_each_character_in_the_lines_its_card_cites():
    text, cites = draw.record_text()
    lines = text.split("\n")

    def cited(key):
        span = [int(n) for n in cites[key].split("-")]
        return " ".join(lines[span[0] - 1:span[-1]])

    for variant in draw.CHARACTER_ORDER:
        assert all(s in cited(variant)
                   for s in draw.CHARACTER_SECTIONS[variant])
    assert all(s in cited("characters") for s in draw.CHARACTER_LINES)
    assert draw.CHARACTER_CHOICE_NOTE in cited("choice")


# ----- the rose faces: each plain rose unchanged, with a face of its own

FACE_COMBOS = [(v, look) for v in draw.FACE_ROSE_ORDER for look in draw.LOOKS]
ROSE_FACE_HEADINGS = (0, 15, 30, 45, 90, 180, 270, 330, 345)


def rose_of(face):
    return draw.VARIANTS[face]["rose"]


def normalised(variant, look, part):
    """A face part's pixels relative to the grid's centre."""
    layers = draw.parts(variant, look)
    half = layers["size"] // 2
    return frozenset((x - half, y - half)
                     for x, y in layers[part].painted())


def test_every_rose_has_one_face_and_every_face_one_rose():
    roses = [rose_of(face) for face in draw.FACE_ROSE_ORDER]
    assert roses == list(draw.ROSE_ORDER)
    assert len(set(draw.FACE_ROSE_ORDER)) == 10
    names = [draw.VARIANTS[v]["short"] for v in draw.FACE_ROSE_ORDER]
    assert len(set(names)) == 10
    assert not set(names) & {draw.VARIANTS[v]["short"]
                             for v in draw.ROSE_ORDER}


@pytest.mark.parametrize("face,look", FACE_COMBOS)
def test_a_rose_face_leaves_its_rose_turning_exactly_as_the_plain_rose(
        face, look):
    rose = rose_of(face)
    mine, plain = draw.parts(face, look), draw.parts(rose, look)
    assert mine["under"].lines() == plain["under"].lines()
    for key in ("size", "hub", "fwd", "back", "tail", "tip", "mark",
                "half_width"):
        assert mine.get(key) == plain.get(key), key
    for heading in ROSE_FACE_HEADINGS:
        assert (draw.needle_canvas(face, look, heading).lines()
                == draw.needle_canvas(rose, look, heading).lines())
    assert draw.needle_frames(face, look) == draw.needle_frames(rose, look)


@pytest.mark.parametrize("face,look", FACE_COMBOS)
def test_a_rose_face_changes_only_its_centre_disc_and_face_pixels(
        face, look):
    rose = rose_of(face)
    layers = draw.parts(face, look)
    size = layers["size"]
    radius = draw.ROSE_FACES[rose][2][0]
    centre = size / 2
    drawn = layers["face"].painted()
    for heading in (None,) + ROSE_FACE_HEADINGS:
        mine = draw.sprite(face, look, heading)
        plain = draw.sprite(rose, look, heading)
        for y in range(size):
            for x in range(size):
                if mine[y][x] == plain[y][x] or (x, y) in drawn:
                    continue
                assert math.hypot(x + 0.5 - centre, y + 0.5 - centre) <= (
                    radius), (face, look, heading, x, y)


@pytest.mark.parametrize("face,look", FACE_COMBOS)
def test_a_rose_face_always_shows_over_the_turning_rose(face, look):
    layers = draw.parts(face, look)
    for heading in (None,) + ROSE_FACE_HEADINGS:
        rows = draw.sprite(face, look, heading)
        for x, y in layers["face"].painted():
            assert rows[y][x] == layers["face"].get(x, y), (x, y, heading)


@pytest.mark.parametrize("part", ["eyes", "mouth"])
def test_no_two_rose_faces_share_an_eye_or_mouth_drawing(part):
    drawings = {}
    for face in draw.FACE_ROSE_ORDER:
        for look in draw.LOOKS:
            drawing = normalised(face, look, part)
            assert drawing, (face, look, part)
            owner = drawings.setdefault(drawing, face)
            assert owner == face, (part, face, owner, look)


def test_the_face_pixels_differ_between_every_pair_of_rose_faces():
    for look in draw.LOOKS:
        faces = {face: normalised(face, look, "face")
                 for face in draw.FACE_ROSE_ORDER}
        for i, a in enumerate(draw.FACE_ROSE_ORDER):
            for b in draw.FACE_ROSE_ORDER[i + 1:]:
                assert len(faces[a] ^ faces[b]) >= 4, (look, a, b)


@pytest.mark.parametrize("face", draw.FACE_ROSE_ORDER)
def test_a_rose_face_has_its_own_eyes_and_mouth_in_every_look(face):
    for part in ("eyes", "mouth"):
        drawings = {normalised(face, look, part) for look in draw.LOOKS}
        assert len(drawings) == 3, (face, part)


@pytest.mark.parametrize("face", draw.FACE_ROSE_ORDER)
def test_a_rose_face_keeps_the_rose_corner_marks_whole(face):
    for look, headings in (("done", (None, 0)), ("waiting", (None,) + tuple(
            h % 360 for h in draw.WOBBLE_HEADINGS))):
        layers = draw.parts(face, look)
        for heading in headings:
            rows = draw.sprite(face, look, heading)
            for x, y in draw.corner_marks(look, layers["size"]):
                assert rows[y][x] == layers["mark"]


def test_rose_faces_keep_the_north_cue_their_rose_had_at_the_centre():
    for face, done, waiting in (("face_princess", "y", "n"),
                                ("face_baron", "E", "n"),
                                ("face_zippy", "y", "n")):
        over = {look: "".join(draw.parts(face, look)["over"].lines())
                for look in draw.LOOKS}
        assert waiting in over["waiting"] and done in over["done"]
        assert over["waiting"].count("n") > over["working"].count("n")


def test_the_pair_picture_shows_the_plain_rose_above_its_face():
    for face in draw.FACE_ROSE_ORDER:
        picture = draw.pair_picture(face)
        assert picture.count('data-variant="%s"' % rose_of(face)) == 3
        assert picture.count('data-variant="%s"' % face) == 6
        assert all(len(w.split()) <= 3 for w in text_runs(picture))
        assert re.search(r'<svg id="pic-[a-z-]+" role="img" aria-label=',
                         picture)


def test_the_record_lists_the_rose_faces_first_and_cites_each():
    text, cites = draw.record_text()
    lines = text.split("\n")
    assert text.index("## Rose faces") < text.index("## Rose characters")

    def cited(key):
        span = [int(n) for n in cites[key].split("-")]
        return " ".join(lines[span[0] - 1:span[-1]])

    for face in draw.FACE_ROSE_ORDER:
        assert all(s in cited(face) for s in draw.FACE_SECTIONS[face])
    assert draw.FACE_CHOICE_NOTE in cited("choice")


# ----- Pixel with its eyes outside the dial, and the rubber-hose cartoons

NEW_ORDER = draw.PIXEL_ORDER + draw.TOON_ORDER + draw.BUDDY_ORDER
NEW_COMBOS = [(v, look) for v in NEW_ORDER for look in draw.LOOKS]
DIALLED = draw.PIXEL_ORDER + ("toon_pixel",)
EVERY_FACE = draw.FACE_ROSE_ORDER + NEW_ORDER


def shape(variant, look, part):
    """A face part's pixels and letters moved so its top left is (0, 0)."""
    canvas = draw.parts(variant, look)[part]
    painted = canvas.painted()
    left = min(x for x, _ in painted)
    top = min(y for _, y in painted)
    return frozenset((x - left, y - top, canvas.get(x, y))
                     for x, y in painted)


def test_there_are_four_pixel_designs_and_four_cartoons_built_on_liked_faces():
    assert len(draw.PIXEL_ORDER) >= 4 and len(draw.TOON_ORDER) >= 4
    assert {draw.VARIANTS[v]["base"] for v in draw.PIXEL_ORDER} == {
        "face_pixel"}
    assert {draw.VARIANTS[v]["base"] for v in draw.TOON_ORDER} == {
        "face_pixel", "face_sunny", "face_professor", "face_captain"}
    for kept in ("face_sunny", "face_professor", "face_captain"):
        assert kept in draw.PAGE_ORDER


@pytest.mark.parametrize("part", ["eyes", "mouth"])
def test_no_design_shares_an_eye_or_mouth_drawing_wherever_it_sits(part):
    owners = {}
    for variant in EVERY_FACE:
        for look in draw.LOOKS:
            drawing = shape(variant, look, part)
            owner = owners.setdefault(drawing, variant)
            if variant in NEW_ORDER or owner in NEW_ORDER:
                assert owner == variant, (part, variant, owner, look)


def test_the_face_pixels_differ_between_every_pair_of_new_designs():
    for look in draw.LOOKS:
        faces = {v: normalised(v, look, "face") for v in EVERY_FACE}
        for a in NEW_ORDER:
            for b in EVERY_FACE:
                if a != b:
                    assert len(faces[a] ^ faces[b]) >= 4, (look, a, b)


@pytest.mark.parametrize("variant", NEW_ORDER)
def test_a_new_design_has_its_own_eyes_and_mouth_in_every_look(variant):
    for part in ("eyes", "mouth"):
        assert len({shape(variant, look, part)
                    for look in draw.LOOKS}) == 3, (variant, part)


@pytest.mark.parametrize("variant,look", [
    (v, look) for v in DIALLED for look in draw.LOOKS])
def test_pixel_eyes_sit_outside_the_dial(variant, look):
    layers = draw.parts(variant, look)
    cx, cy, radius = layers["dial"]
    for x, y in layers["eyes"].painted():
        assert math.hypot(x + 0.5 - cx, y + 0.5 - cy) > radius, (x, y)


@pytest.mark.parametrize("variant,look", [
    (v, look) for v in DIALLED for look in draw.LOOKS])
def test_pixel_keeps_the_map_app_disc_and_arrow(variant, look):
    layers = draw.parts(variant, look)
    cx, cy, _ = layers["dial"]
    ox, oy = int(cx) - 8, int(cy) - 8
    plain = draw.parts("rose_app", look)
    face = layers["face"].painted()
    rows = draw.sprite(variant, look, 0)
    for x, y in plain["under"].painted():
        if (x + ox, y + oy) not in face:
            assert layers["under"].get(x + ox, y + oy) == plain[
                "under"].get(x, y)
    for heading in (0, 45, 90, 180, 300):
        arrow = draw.needle_canvas("rose_app", look, heading)
        mine = draw.needle_canvas(variant, look, heading)
        for x, y in arrow.painted():
            assert mine.get(x + ox, y + oy) == arrow.get(x, y), heading
    assert any("n" in row for row in rows)


@pytest.mark.parametrize("variant,look", NEW_COMBOS)
def test_a_new_design_shows_its_face_over_everything_that_turns(
        variant, look):
    layers = draw.parts(variant, look)
    for heading in [None] + [h % 360 for h in draw.WOBBLE_HEADINGS] + list(
            range(0, 360, 45)):
        rows = draw.sprite(variant, look, heading)
        for x, y in layers["face"].painted():
            assert rows[y][x] == layers["face"].get(x, y), (x, y, heading)


@pytest.mark.parametrize("variant", NEW_ORDER)
def test_a_new_design_keeps_its_corner_marks_whole(variant):
    for look, headings in (("done", (None, 0)), ("waiting", (None,) + tuple(
            h % 360 for h in draw.WOBBLE_HEADINGS))):
        layers = draw.parts(variant, look)
        for heading in headings:
            rows = draw.sprite(variant, look, heading)
            for x, y in draw.corner_marks(look, layers["size"]):
                assert rows[y][x] == layers["mark"], (look, heading, x, y)


@pytest.mark.parametrize("variant", NEW_ORDER)
def test_a_new_design_spins_while_working_and_rests_when_done(variant):
    frames = {tuple(draw.needle_canvas(variant, "working", h).lines())
              for h in draw.SPIN_HEADINGS}
    assert len(frames) >= 12
    assert draw.needle_frames(variant, "done").count("data-heading") == 1


@pytest.mark.parametrize("variant", draw.TOON_ORDER)
def test_a_cartoon_has_white_gloves_and_shoes_on_bendy_limbs(variant):
    for look in draw.LOOKS:
        canvas = draw.needle_canvas(variant, look, draw.LOOK_HEADING[look])
        rows = canvas.lines()
        assert sum(row.count("w") for row in rows) >= 16, look
        assert sum(row.count("x") for row in rows) >= 30, look
        assert "".join(rows).count(body_shoe(variant)) >= 10, look


def body_shoe(variant):
    return {"toon_pixel": "b", "toon_sunny": "n", "toon_professor": "h",
            "toon_captain": "B"}[variant]


def limbs_of(variant, look, heading):
    """The turning pixels below the head and outside its width."""
    rows = draw.needle_canvas(variant, look, heading).lines()
    return frozenset((x, y) for y, row in enumerate(rows)
                     for x, char in enumerate(row)
                     if char in "xw" and (y > 21 or x < 6 or x > 25))


@pytest.mark.parametrize("variant", draw.TOON_ORDER)
def test_a_cartoon_runs_then_strikes_a_pose_and_moves_while_it_waits(
        variant):
    strides = {limbs_of(variant, "working", h) for h in draw.SPIN_HEADINGS}
    assert len(strides) >= 2
    waits = {limbs_of(variant, "waiting", h % 360)
             for h in draw.WOBBLE_HEADINGS}
    assert len(waits) >= 2
    done = limbs_of(variant, "done", 0)
    assert done not in strides and done not in waits
    assert len({frozenset(done)} | {limbs_of(v, "done", 0)
                                    for v in draw.TOON_ORDER
                                    if v != variant}) == len(
        draw.TOON_ORDER)


@pytest.mark.parametrize("variant", NEW_ORDER)
def test_a_new_design_lights_its_north_cue_or_hops_when_done(variant):
    done = draw.sprite(variant, "done")
    working = draw.sprite(variant, "working", 0)
    assert done != working
    if variant in draw.PIXEL_ORDER:
        assert "d" in done[-1]


def test_the_record_describes_each_new_design_in_the_lines_its_card_cites():
    text, cites = draw.record_text()
    lines = text.split("\n")
    assert text.index("## Pixel and cartoon characters") < text.index(
        "## Rose faces")

    def cited(key):
        span = [int(n) for n in cites[key].split("-")]
        return " ".join(lines[span[0] - 1:span[-1]])

    for variant in draw.PIXEL_ORDER + draw.TOON_ORDER:
        assert all(s in cited(variant) for s in draw.TOON_SECTIONS[variant])
    assert draw.TOON_CHOICE_NOTE in cited("choice")


# ----- the buddy family

def body_of(variant, look="working"):
    """The pixels of a buddy's body: its under layer without the shadow."""
    layers = draw.parts(variant, look)
    return {(x, y) for x, y in layers["under"].painted()
            if layers["under"].get(x, y) != "d"}


def test_there_are_at_least_eight_buddies_in_two_grid_sizes():
    assert len(draw.BUDDY_ORDER) >= 8
    sizes = {draw.grid_size(v) for v in draw.BUDDY_ORDER}
    assert sizes == {16, 32}
    assert all(draw.VARIANTS[v]["base"] == "pixel_buddy"
               for v in draw.BUDDY_ORDER)


@pytest.mark.parametrize("look", draw.LOOKS)
def test_the_buddy_disc_is_the_map_app_drawing_at_any_size(look):
    plain = draw.parts("rose_app", look)
    canvas = draw.Canvas()
    draw._map_dial(canvas, 8.0, 8.0, 7.2, look)
    assert canvas.lines() == plain["under"].lines()
    for heading in (0, 30, 90, 135, 210, 345):
        arrow = draw.Canvas()
        draw._map_arrow(arrow, 8.0, 8.0, 7.2, heading)
        assert arrow.lines() == draw.needle_canvas(
            "rose_app", look, heading).lines()


@pytest.mark.parametrize("variant,look", [
    (v, look) for v in draw.BUDDY_ORDER for look in draw.LOOKS])
def test_a_buddy_wears_the_map_app_disc_and_arrow_on_its_belly(
        variant, look):
    layers = draw.parts(variant, look)
    cx, cy, radius = layers["dial"]
    size = layers["size"]
    disc = draw.Canvas(size)
    draw._map_dial(disc, cx, cy, radius, look)
    for x, y in disc.painted():
        assert layers["under"].get(x, y) == disc.get(x, y), (x, y)
    for heading in (0, 45, 90, 180, 270):
        arrow = draw.Canvas(size)
        draw._map_arrow(arrow, cx, cy, radius, heading)
        mine = draw.needle_canvas(variant, look, heading)
        assert arrow.painted()
        for x, y in arrow.painted():
            assert mine.get(x, y) == arrow.get(x, y), heading
    eyes_bottom = max(y for _, y in layers["eyes"].painted())
    assert eyes_bottom < cy - radius + 1
    assert all(math.hypot(x + 0.5 - cx, y + 0.5 - cy) > radius - 0.5
               for x, y in layers["face"].painted())


def test_the_buddies_are_smaller_than_pixel_buddy():
    big = len(body_of("pixel_buddy")) / 32 ** 2
    for variant in draw.BUDDY_ORDER:
        size = draw.grid_size(variant)
        body = body_of(variant)
        if size == 32:
            assert len(body) / size ** 2 < big * 0.6, variant
        rows = {y for _, y in body}
        assert max(rows) - min(rows) + 1 <= 24, variant


def test_every_buddy_has_its_own_body_shape():
    for size in (16, 32):
        group = [v for v in draw.BUDDY_ORDER if draw.grid_size(v) == size]
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                assert len(body_of(a) ^ body_of(b)) >= 12, (a, b)


def arm_outside(variant, heading):
    """The turning pixels of a waiting buddy that lie off its body."""
    canvas = draw.needle_canvas(variant, "waiting", heading)
    body = body_of(variant, "waiting")
    return frozenset(p for p in canvas.painted() if p not in body)


@pytest.mark.parametrize("variant", draw.BUDDY_ORDER)
def test_a_waiting_buddy_waves_a_long_arm_clear_of_its_body(variant):
    frames = {arm_outside(variant, h % 360) for h in draw.WOBBLE_HEADINGS}
    assert len(frames) >= 3
    least = 6 if draw.grid_size(variant) == 32 else 3
    for frame in frames:
        assert len(frame) >= least, variant
    body_top = min(y for _, y in body_of(variant, "waiting"))
    highest = min(min(y for _, y in frame) for frame in frames)
    assert highest < body_top + 3, variant


@pytest.mark.parametrize("variant", draw.BUDDY_ORDER)
def test_a_done_buddy_hops_with_its_arms_up(variant):
    size = draw.grid_size(variant)
    assert "d" in draw.sprite(variant, "done")[-1]
    working = body_of(variant, "working")
    done = body_of(variant, "done")
    assert min(y for _, y in done) < min(y for _, y in working)
    arms = draw.needle_canvas(variant, "done", 0)
    cx, cy, radius = draw.parts(variant, "done")["dial"]
    raised = [y for x, y in arms.painted()
              if x < size // 4 or x >= size - size // 4]
    assert min(raised) < cy - radius, variant


def test_the_record_describes_each_buddy_in_the_lines_its_card_cites():
    text, cites = draw.record_text()
    lines = text.split("\n")
    assert text.index("## Buddy family") < text.index(
        "## Pixel and cartoon characters")

    def cited(key):
        span = [int(n) for n in cites[key].split("-")]
        return " ".join(lines[span[0] - 1:span[-1]])

    for variant in draw.BUDDY_ORDER:
        assert all(s in cited(variant) for s in draw.BUDDY_SECTIONS[variant])
    assert draw.BUDDY_CHOICE_NOTE in cited("choice")
