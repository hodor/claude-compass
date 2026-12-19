"""Tests for the pixel-art compass character generator: `draw.py`.

Adversarial themes: a sprite that is 15 or 17 pixels wide, or holds a letter
outside the palette; two looks that draw the same pixels; a done look whose
needle leans off north; run-length rects that drop, merge or shift pixels; an
animation whose frames overlap or leave a gap; marks that paint over the body;
a picture whose labels run past three words.
"""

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
    assert set(draw.ALL_ORDER) | set(draw.SIMPLE_ORDER) == set(draw.VARIANTS)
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


def test_cards_cover_the_overview_each_variant_and_a_question():
    cites = draw.record_text()[1]
    listing = draw.cards(cites)
    ids = [c["id"] for c in listing]
    assert ids[0] == "c-overview" and ids[-1] == "q-choice"
    assert ids[1:-1] == ["c-%s" % v for v in draw.ALL_ORDER] + [
        "c-simple-hiker"]
    for card in listing:
        assert card["picture"].startswith("<svg") and card["lines"]
    choices = listing[-1]["choices"]
    assert listing[-1]["recommended"] in choices
    assert all(len(c.split()) <= 2 for c in choices)
    assert choices[:-1] == [draw.VARIANTS[v]["short"] for v in
                            draw.ALL_ORDER + draw.SIMPLE_ORDER]
    assert listing[-1]["recommended"] in {
        draw.VARIANTS[v]["short"] for v in draw.SIMPLE_ORDER}


def test_the_page_keeps_every_card_id_it_was_first_sent_with():
    ids = {c["id"] for c in draw.cards(draw.record_text()[1])}
    assert {"c-overview", "c-pocket", "c-hiker", "c-hub", "c-walker",
            "q-choice"} <= ids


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
    page = draw.preview_page() + draw.grid_picture() + draw.simple_picture()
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
