"""Tests for the preview `character.js` that `export_character.py --out`
writes: the renderer that plays one-shot event animations and the art of every
look in `draw.STATE_LOOKS`.

Adversarial themes: a look of the table missing from the file or left in it
after the table dropped it; a pose whose rows differ from draw.py's by one
cell; an event that settles into the wrong state; a repeated event
(`=`) that has no state to settle into; a row index past the pool; the shipped
`character.js` touched by the preview; a file that is not plain ASCII.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
DRAW_DIR = TESTS_DIR.parent
if str(DRAW_DIR) not in sys.path:
    sys.path.insert(0, str(DRAW_DIR))

import draw  # noqa: E402
import export_character  # noqa: E402

MACHINE = export_character.load_machine()
EVENTS = {"event_%s_%s" % (e["part"], e["id"]): e for e in MACHINE["events"]}


def preview_art(text):
    match = re.search(r"const ART = (\{.*?\});\n\s*// ART end", text,
                      re.DOTALL)
    assert match, "the preview holds no ART statement"
    return json.loads(match.group(1))


@pytest.fixture(scope="module")
def preview(tmp_path_factory):
    out = tmp_path_factory.mktemp("preview") / "character-preview.js"
    assert export_character.main(["--out", str(out)]) == 0
    return out.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def art(preview):
    return preview_art(preview)


def compose(art, look, index):
    """A step of a look put together from the file's data the way the
    renderer draws it: body, arrow, then arms, face and mark."""
    data = art["looks"][look]
    pose_id, heading, _ = data["steps"][index]
    pose = art["poses"][pose_id]
    rows = [list(art["rows"][i]) for i in pose["under"]]
    ox, oy = pose["disc"]
    for y, row in enumerate(art["arrow"][str(heading % 360)]):
        for x, char in enumerate(row):
            if char != ".":
                rows[y + oy][x + ox] = char
    for y, i in enumerate(pose["over"]):
        for x, char in enumerate(art["rows"][i]):
            if char != ".":
                rows[y][x] = char
    return ["".join(row) for row in rows]


def test_the_preview_is_plain_ascii_with_one_art_statement(preview):
    assert preview.isascii()
    assert preview.count("// ART begin") == 1
    assert preview.count("// ART end") == 1
    assert not re.search("[\u2013\u2014]", preview)


def test_the_file_holds_the_look_of_every_state_and_event_and_no_other(art):
    wanted = ({"state_%s_%s" % (s["part"], s["id"]) for s in MACHINE["states"]}
              | set(EVENTS))
    assert set(art["looks"]) == wanted == set(draw.STATE_LOOKS)


def test_every_step_of_every_look_equals_what_draw_py_draws(art):
    for look_id, look in draw.STATE_LOOKS.items():
        data = art["looks"][look_id]
        assert len(data["steps"]) == len(look.steps)
        assert data["still"] == look.still
        for index in range(len(look.steps)):
            assert compose(art, look_id, index) == draw.look_rows(
                look_id, index), "%s step %d" % (look_id, index)


def test_the_times_headings_and_flags_are_draw_pys(art):
    for look_id, look in draw.STATE_LOOKS.items():
        data = art["looks"][look_id]
        assert [s[2] for s in data["steps"]] == [s.ms for s in look.steps]
        assert [s[1] for s in data["steps"]] == [s.heading % 360
                                                 for s in look.steps]
        assert data["kind"] == look.kind and data["loop"] is look.loop
        assert data["name"] == look.name


def test_an_event_settles_into_the_state_the_table_says(art):
    for look_id, event in EVENTS.items():
        target = event["from"][0] if event["to"] == "=" else event["to"]
        expected = "state_%s_%s" % (event["part"], target)
        assert art["looks"][look_id]["settle"] == expected, look_id
        assert art["looks"][expected]["kind"] == "state"


def test_a_state_has_no_settle_and_an_event_always_has_one(art):
    for look_id, data in art["looks"].items():
        assert ("settle" in data) is (data["kind"] == "event"), look_id


def test_every_pose_and_row_index_is_inside_its_pool(art):
    rows = art["rows"]
    for pose in art["poses"].values():
        assert len(pose["under"]) == len(pose["over"]) == art["grid"] == 32
        assert all(0 <= i < len(rows) for i in pose["under"] + pose["over"])
        assert all(len(rows[i]) == 32 for i in pose["under"] + pose["over"])
    for data in art["looks"].values():
        for pose_id, heading, ms in data["steps"]:
            assert pose_id in art["poses"] and ms > 0
            assert str(heading) in art["arrow"]


def test_the_rows_are_pooled_so_the_file_stays_small(art, preview):
    total = sum(len(p["under"]) + len(p["over"])
                for p in art["poses"].values())
    assert len(art["rows"]) < total / 2
    assert len(preview.encode("ascii")) < 400_000


def test_the_palette_names_every_letter_the_file_draws(art):
    used = set()
    for row in art["rows"]:
        used.update(row)
    for rows in art["arrow"].values():
        for row in rows:
            used.update(row)
    used.discard(".")
    assert set(art["palette"]) == used
    for letter, colour in art["palette"].items():
        assert colour == draw.PALETTE[letter]


def test_the_renderer_is_in_the_file_and_plays_events_once(preview):
    for name in ("function create", "playEvent", "setState", "dispose"):
        assert name in preview
    assert 'repeatCount' in preview and "freeze" in preview


def test_writing_the_preview_leaves_the_shipped_character_alone(tmp_path):
    before = export_character.CHARACTER_JS.read_bytes()
    assert export_character.main(["--out", str(tmp_path / "p.js")]) == 0
    assert export_character.CHARACTER_JS.read_bytes() == before
    assert export_character.main(["--check"]) == 0


def test_the_preview_is_written_the_same_each_time(tmp_path):
    first, second = tmp_path / "a.js", tmp_path / "b.js"
    export_character.main(["--out", str(first)])
    export_character.main(["--out", str(second)])
    assert first.read_bytes() == second.read_bytes()


def test_out_makes_the_folders_it_needs(tmp_path):
    target = tmp_path / "deep" / "er" / "character-preview.js"
    assert export_character.main(["--out", str(target)]) == 0
    assert target.is_file()


def test_out_without_a_file_prints_the_usage_and_writes_nothing(capsys):
    assert export_character.main(["--out"]) == 2
    assert "--out" in capsys.readouterr().out


def test_a_state_the_table_gains_needs_one_look(monkeypatch):
    table = json.loads(json.dumps(MACHINE))
    table["states"].append(dict(table["states"][0], id="fresh",
                                look="state_lifecycle_fresh"))
    table["parts"]["lifecycle"]["states"].append("fresh")
    with pytest.raises(ValueError, match="state_lifecycle_fresh"):
        export_character.looks_art(table)


def test_a_look_the_table_dropped_is_refused(monkeypatch):
    table = json.loads(json.dumps(MACHINE))
    table["states"] = [s for s in table["states"]
                       if not (s["part"] == "tab" and s["id"] == "owner")]
    with pytest.raises(ValueError, match="state_tab_owner"):
        export_character.looks_art(table)


def test_an_event_that_leaves_the_state_as_it_is_settles_into_its_first_origin():
    event = next(e for e in MACHINE["events"] if e["to"] == "=")
    assert export_character.settle_of(event) == "state_%s_%s" % (
        event["part"], event["from"][0])


def test_the_exporter_cli_writes_the_file_from_the_command_line(tmp_path):
    out = tmp_path / "cli.js"
    done = subprocess.run(
        [sys.executable, str(DRAW_DIR / "export_character.py"), "--out",
         str(out)], capture_output=True, timeout=120)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert out.is_file()
