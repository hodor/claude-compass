"""The labelling page when each note comes with what it answered.

Adversarial themes: a slide that shows the parts in the wrong order or drops one,
a note with no context that is still drawn, a page that hides how many notes
were left out, a fifth choice that demands a comment or is scored, a long
question or passage that fills the screen, context text that breaks out of its element, and
a field marked "not found" that is shown anyway. Every text here is invented.
"""

import json
import re

import pytest

from note_kind_helpers import load_module, make_notes, write_notes_file
from test_note_kind_comments import script_of
from test_note_kind_page import note_slides, parse, structure

def record(asked="", title="", about="", passage="", after="", **levels):
    """A context record; a field with text is "found", one without is "not found"."""
    base = {
        "asked": asked, "about": about or title, "passage": passage, "after": after,
    }
    confidence = {f: ("found" if text else "not found") for f, text in base.items()}
    confidence.update(levels)
    return {
        "asked": asked, "about_title": title, "about": about, "passage": passage,
        "after": after, "confidence": confidence,
    }


def build_with(tmp_path, notes, contexts):
    sample = load_module("build_sample")
    source = write_notes_file(tmp_path / "source.json", notes)
    contexts_path = tmp_path / "contexts.json"
    contexts_path.write_text(json.dumps(contexts), encoding="utf-8")
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    chosen = sample.build_sample([source], out, contexts_path)
    return chosen, (out / "page.html").read_text(encoding="utf-8"), out


def full_contexts(notes):
    return {
        n["id"]: record(
            asked=f"Question for {n['id']}?", title="Invented doc", about="an invented sentence",
            passage=f"Passage of {n['id']}", after="The next change: \"Invented subject\".",
        )
        for n in notes
    }


def test_a_slide_flows_from_what_compass_asked_to_the_passage_to_the_note_and_ends_with_what_happened_next(tmp_path):
    """Adversarial where: the note comes before what it answered, a box is
    missing, the labels differ from the words the human is told, the document
    summary sentence returns, or the boxes are not joined by arrows."""
    notes = make_notes("g", 30)
    chosen, page, _ = build_with(tmp_path, notes, full_contexts(notes))
    for note, slide in zip(chosen, note_slides(page)):
        asked, passage, wrote = slide["boxes"]
        assert [b["label"] for b in slide["boxes"]] == ["COMPASS ASKED", "YOU WERE ON", "YOU WROTE"]
        assert [next(c for c in b["classes"] if c.startswith("b-")) for b in slide["boxes"]] == ["b-ask", "b-page", "b-wrote"]
        assert slide["arrows"] == 2
        assert asked["text"] == f"Question for {note['id']}?" and asked["sub"] == "Invented doc"
        assert passage["text"] == f"Passage of {note['id']}" and passage["sub"] is None
        assert wrote["wrote"] == note["text"]
        assert slide["then"] == 'Then: The next change: "Invented subject".'
    assert "an invented sentence" not in page


def test_a_slide_with_no_after_text_has_no_then_line_and_a_slide_with_no_passage_has_two_boxes(tmp_path):
    """Adversarial where: a blank after text shows a bare "Then:", or a missing
    passage leaves an empty box or a dangling arrow."""
    notes = make_notes("g", 30)
    contexts = {n["id"]: record(asked="A question?", title="Invented doc", about="an invented sentence")
                for n in notes}
    _, page, _ = build_with(tmp_path, notes, contexts)
    slide = note_slides(page)[0]
    assert [b["label"] for b in slide["boxes"]] == ["COMPASS ASKED", "YOU WROTE"]
    assert slide["arrows"] == 1 and slide["then"] is None
    assert "Then:" not in page and "YOU WERE ON" not in page


def test_a_field_marked_not_found_is_not_shown_even_when_it_holds_text(tmp_path):
    """Adversarial where: a stale text in a field the lookup gave up on reaches the human."""
    notes = make_notes("g", 30)
    contexts = {n["id"]: record(asked="Real question?", passage="Stale passage", after="Stale after")
                for n in notes}
    for context in contexts.values():
        context["confidence"]["passage"] = "not found"
        context["confidence"]["after"] = "not found"
    _, page, _ = build_with(tmp_path, notes, contexts)
    assert "Stale" not in page
    assert "Real question?" in page


def test_a_note_whose_question_is_not_known_is_not_drawn_even_with_a_passage_and_the_page_and_report_say_why(tmp_path):
    """Adversarial where: a note with a passage but no known question is drawn,
    the page hides the number left out, or the report loses the reason."""
    notes = make_notes("g", 36)
    contexts = full_contexts(notes[:32])
    contexts[notes[32]["id"]] = record()
    contexts[notes[33]["id"]] = record(title="Doc only", about="only a document", passage="a passage but no question")
    chosen, page, out = build_with(tmp_path, notes, contexts)
    left = {n["id"] for n in notes[32:]}
    sample = load_module("build_sample")
    known, drawn = 32, min(32, sample.SAMPLE_SIZE)
    assert len(chosen) == drawn
    assert not left & {n["id"] for n in chosen}
    intro = structure(page).slides[0]
    assert re.findall(r"\d+", intro["h1"]) == [str(drawn)]
    assert re.findall(r"\d+", intro["line"]) == [str(len(left))]
    report = (out / "context-report.txt").read_text(encoding="utf-8")
    assert re.findall(r"\d+", report.splitlines()[0]) == [str(drawn), str(known), str(len(left))]
    for note in notes[32:34]:
        assert re.search(rf"^{note['id']}  asked not found$", report, re.MULTILINE), note["id"]
    for note in notes[34:]:
        assert f"{note['id']}  no context record" in report


def test_fewer_than_thirty_notes_with_context_are_all_drawn_and_the_page_says_the_number(tmp_path):
    """Adversarial where: a pool short of thirty is refused, padded with notes
    that have no context, or announced with the wrong count."""
    notes = make_notes("g", 40)
    chosen, page, _ = build_with(tmp_path, notes, full_contexts(notes[:12]))
    assert len(chosen) == 12
    assert {n["id"] for n in chosen} == {n["id"] for n in notes[:12]}
    assert "Sort 12 of your old notes" in page
    assert "28 other notes were left out" in page
    assert page.count("<fieldset") == 12 and structure(page).dots == 14


def test_one_note_left_out_is_said_in_the_singular_and_none_left_out_adds_no_line(tmp_path):
    """Adversarial where: a count of one reads 'notes were', or a line about nothing appears."""
    notes = make_notes("g", 31)
    _, page, _ = build_with(tmp_path, notes, full_contexts(notes[:30]))
    assert "1 other note was left out" in page
    notes = make_notes("g", 30)
    _, page, _ = build_with(tmp_path, notes, full_contexts(notes))
    assert "left out" not in page


def test_a_pool_where_no_note_has_context_is_refused_before_anything_is_written(tmp_path):
    """Adversarial where: an empty page is written for a pool with no context."""
    sample = load_module("build_sample")
    notes = make_notes("g", 30)
    source = write_notes_file(tmp_path / "source.json", notes)
    contexts = tmp_path / "contexts.json"
    contexts.write_text(json.dumps({n["id"]: record() for n in notes}), encoding="utf-8")
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    with pytest.raises(ValueError, match="no note in the sources has context"):
        sample.build_sample([source], out, contexts)
    assert not out.exists()


def test_every_card_offers_a_fifth_grey_choice_that_needs_no_comment_and_key_five_picks_it(tmp_path):
    """Adversarial where: the choice is missing, shares a colour with another,
    waits for text like a correction, has no key, or is not saved as its label."""
    notes = make_notes("g", 30)
    chosen, page, _ = build_with(tmp_path, notes, full_contexts(notes))
    cards = parse(page).fieldsets
    assert len(cards) == len(chosen)
    for card in cards:
        values = [r[2] for r in card["radios"]]
        assert values[-1] == "cannot tell" and len(values) == 5
    colours = dict(re.findall(r"\.c-([a-z]+) \{ --c:(#[0-9a-f]{6}); \}", page))
    assert colours["cannot"] not in {colour for kind, colour in colours.items() if kind != "cannot"}
    red, green, blue = (int(colours["cannot"][i:i + 2], 16) for i in (1, 3, 5))
    assert max(red, green, blue) - min(red, green, blue) < 40, colours["cannot"]
    script = script_of(page)
    kinds = json.loads(re.search(r"var kinds = (\[[^\]]*\]);", script).group(1))
    assert kinds[4] == "cannot tell"
    assert re.search(r'key === "5"\)\s*\{[^}]*pick\(kinds\[4\]\)', script)
    needs_text = re.search(r"function needsText\(id\) \{([^}]*)\}", script).group(1)
    assert '"correction"' in needs_text and "cannot tell" not in needs_text
    assert 'data-count="cannot tell"' in page


def test_every_text_in_the_flow_is_cut_at_a_word_within_its_cap_and_the_full_text_is_in_the_tooltip(tmp_path):
    """Adversarial where: a long question, passage, title or after text fills the
    slide, the cut falls inside a word or overshoots its cap, a short text gets
    an ellipsis, or the tooltip loses the full text."""
    notes = make_notes("g", 30)
    contexts = full_contexts(notes)
    long_asked = "alpha " * 40
    long_passage = "bravo\n" * 60
    long_title = "charlie " * 30
    long_after = "delta " * 60
    contexts[notes[0]["id"]].update(asked=long_asked, passage=long_passage, about_title=long_title, after=long_after)
    contexts[notes[1]["id"]].update(asked="x" * 300)
    chosen, page, _ = build_with(tmp_path, notes, contexts)
    by_id = {n["id"]: s for n, s in zip(chosen, note_slides(page))}
    asked, passage, wrote = by_id[notes[0]["id"]]["boxes"]
    assert len(asked["text"]) <= 110 and asked["text"].endswith("alpha...")
    assert asked["title"] == long_asked.strip()
    assert len(passage["text"]) <= 140 and passage["text"].endswith("bravo...")
    assert passage["title"] == long_passage.strip()
    assert len(asked["sub"]) <= 80 and asked["sub"].endswith("charlie...")
    then = by_id[notes[0]["id"]]["then"]
    assert then.startswith("Then: delta") and len(then) <= len("Then: ") + 160 and then.endswith("delta...")
    solid = by_id[notes[1]["id"]]["boxes"][0]
    assert len(solid["text"]) <= 110 and solid["text"].endswith("...")
    short = by_id[notes[2]["id"]]["boxes"]
    assert short[0]["text"] == f"Question for {notes[2]['id']}?" and short[1]["text"] == f"Passage of {notes[2]['id']}"


def test_a_very_long_note_is_shown_in_full_inside_the_one_box_that_scrolls(tmp_path):
    """Adversarial where: a long note is cut, or its box grows past the window
    instead of scrolling."""
    notes = make_notes("g", 30)
    notes[0]["text"] = "word " * 800
    chosen, page, _ = build_with(tmp_path, notes, full_contexts(notes))
    slide = note_slides(page)[[n["id"] for n in chosen].index(notes[0]["id"])]
    assert slide["boxes"][2]["wrote"] == notes[0]["text"]
    css = page.split("</style>")[0]
    assert ".wrote { margin:0; width:100%; min-height:0; overflow:auto;" in css
    assert "max-height:clamp(" in css


def test_hostile_context_text_stays_inert_and_the_page_keeps_one_script(tmp_path):
    """Adversarial where: a question, passage, title or sentence holding markup
    adds a script, an attribute or a network address, or breaks a block."""
    notes = make_notes("g", 30)
    hostile = '</div></blockquote></fieldset><script>evil()</script><img src=x onerror=alert(1)> @@SCRIPT@@ "\' {text}'
    contexts = {
        n["id"]: record(asked=hostile, title=hostile, about=hostile, passage=hostile, after=hostile)
        for n in notes
    }
    chosen, page, _ = build_with(tmp_path, notes, contexts)
    parsed = parse(page)
    assert parsed.scripts == 1 and page.count("</script>") == 1
    assert not [a for a in parsed.attrs if a[1].startswith("on")]
    assert not [a for a in parsed.attrs if a[1] in ("src", "href", "action")]
    assert len(parsed.fieldsets) == 30
    assert "&lt;script&gt;evil()" in page
    slide = note_slides(page)[0]
    asked, passage, _ = slide["boxes"]
    assert asked["title"] == hostile and passage["title"] == hostile
    assert asked["text"].startswith("</div></blockquote></fieldset><script>evil()")
    assert "<img" not in page
    assert "\u2014" not in page and "\u2013" not in page


def test_the_page_without_contexts_keeps_its_source_line_and_shows_no_context_boxes(tmp_path):
    """Adversarial where: the plain build gains empty context blocks or loses its 'Written in' line."""
    sample = load_module("build_sample")
    notes = make_notes("g", 30)
    notes[0]["doc"] = "plans/PLAN-001.md"
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    sample.build_sample([write_notes_file(tmp_path / "s.json", notes)], out)
    page = (out / "page.html").read_text(encoding="utf-8")
    assert "Written in PLAN-001.md" in page
    assert "COMPASS ASKED" not in page and "YOU WERE ON" not in page and "Then:" not in page
    assert not (out / "context-report.txt").exists()


def test_the_report_lists_the_first_hundred_characters_of_the_question_and_the_passage(tmp_path):
    """Adversarial where: the report prints whole texts or newlines, or drops a confidence."""
    notes = make_notes("g", 30)
    contexts = full_contexts(notes)
    contexts[notes[0]["id"]]["asked"] = "Q" * 150 + "\nsecond line"
    contexts[notes[0]["id"]]["confidence"]["passage"] = "partly"
    _, _, out = build_with(tmp_path, notes, contexts)
    report = (out / "context-report.txt").read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(report) if line.startswith(notes[0]["id"] + "  "))
    assert report[start] == f"{notes[0]['id']}  asked=found about=found passage=partly after=found"
    assert report[start + 1] == "    asked: " + "Q" * 100
    assert report[start + 2].startswith("    passage: Passage of g01")





def test_at_1100_pixels_and_up_the_five_choices_share_one_row_and_below_that_they_wrap(tmp_path):
    """Adversarial where: the choice grid stays at a column width that wraps the
    fifth card on a wide window, or the wide rule leaks to narrow windows."""
    _, page, _ = build_with(tmp_path, make_notes("g", 30), full_contexts(make_notes("g", 30)))
    css = page.split("</style>")[0]
    wide = css[css.index("@media (min-width: 1100px)") :].split("@media (max-width: 900px)")[0]
    assert "grid-template-columns:repeat(5, minmax(0, 1fr))" in wide and ".choices" in wide
    assert "repeat(auto-fit, minmax(210px, 1fr))" in css.split("@media (min-width: 1100px)")[0]
    narrow = css[css.index("@media (max-width: 900px)") :]
    assert ".flow { flex-direction:column;" in narrow


def test_the_draw_rule_is_the_known_question_for_any_note_whatever_its_id_or_source(tmp_path):
    """Adversarial where: the rule special-cases ids, so a note with a passage
    and no question is drawn, or one with a "partly" question is dropped."""
    notes = make_notes("g", 34)
    contexts = full_contexts(notes[:29])
    contexts[notes[30]["id"]] = record(passage="passage, no question")
    contexts[notes[31]["id"]] = record(asked="stale text", passage="p")
    contexts[notes[31]["id"]]["confidence"]["asked"] = "not found"
    partly = full_contexts(notes[32:33])
    partly[notes[32]["id"]]["confidence"]["asked"] = "partly"
    contexts.update(partly)
    chosen, page, _ = build_with(tmp_path, notes, contexts)
    ids = {n["id"] for n in chosen}
    assert notes[30]["id"] not in ids and notes[31]["id"] not in ids and notes[33]["id"] not in ids
    assert "4 other notes were left out" in page
    assert len(chosen) == 30 and notes[32]["id"] in ids


def test_a_carry_file_starts_the_page_with_the_earlier_labels_and_comments_of_drawn_notes_only(tmp_path):
    """Adversarial where: carried state reaches a note not on the page, a
    carried correction loses its comment, a blank comment is carried, an
    unknown label is carried, or the state is not in the page script."""
    notes = make_notes("g", 30)
    sample = load_module("build_sample")
    source = write_notes_file(tmp_path / "source.json", notes)
    contexts = tmp_path / "contexts.json"
    contexts.write_text(json.dumps(full_contexts(notes)), encoding="utf-8")
    on = notes[0]["id"]
    carry = tmp_path / "carry.json"
    carry.write_text(json.dumps({
        "note-kind-labels-": {on: "correction", "elsewhere": "idea", notes[1]["id"]: "not a label"},
        "-comments": {on: "CARRIED-COMMENT-1 invented", "elsewhere": "CARRIED-OTHER", notes[2]["id"]: "   "},
    }), encoding="utf-8")
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    sample.build_sample([source], out, contexts, carry)
    page = (out / "page.html").read_text(encoding="utf-8")
    script = script_of(page)
    state = json.loads(re.search(r"var carry = (\{.*?\});\n", script).group(1))
    assert state == {"labels": {on: "correction"}, "comments": {on: "CARRIED-COMMENT-1 invented"}}
    assert "CARRIED-OTHER" not in page and "elsewhere" not in page
    assert "if (!labels[id] && kinds.indexOf(carry.labels[id]) >= 0)" in script
    assert 'typeof comments[id] !== "string" && typeof carry.comments[id] === "string"' in script
    report = (out / "context-report.txt").read_text(encoding="utf-8")
    assert "carried into the page: 1 labels, 1 comments" in report


def test_carry_accepts_the_labels_file_shape_too_and_a_page_without_carry_starts_empty(tmp_path):
    """Adversarial where: the shape the page saves is refused as a carry, or a
    page built with no carry holds state."""
    sample = load_module("build_sample")
    notes = make_notes("g", 30)
    source = write_notes_file(tmp_path / "source.json", notes)
    carry = tmp_path / "carry.json"
    carry.write_text(json.dumps({"labels": {notes[0]["id"]: "idea"}, "comments": {notes[0]["id"]: "kept words"}}), encoding="utf-8")
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    sample.build_sample([source], out, None, carry)
    assert '"labels": {"%s": "idea"}' % notes[0]["id"] in (out / "page.html").read_text(encoding="utf-8")
    sample.build_sample([source], out)
    assert "var carry = {labels: {}, comments: {}};" in (out / "page.html").read_text(encoding="utf-8")


def test_carried_text_cannot_close_the_script_or_start_a_comment_or_a_line_break_in_it(tmp_path):
    """Adversarial where: a carried comment with a script end tag, a comment
    opener, an ampersand or a line separator ends the script early or breaks it."""
    sample = load_module("build_sample")
    notes = make_notes("g", 30)
    source = write_notes_file(tmp_path / "source.json", notes)
    hostile = '</script><script>evil()</script><!-- & \u2028 \u2029 "quoted" \\ @@SCRIPT@@'
    carry = tmp_path / "carry.json"
    carry.write_text(json.dumps({"labels": {notes[0]["id"]: "correction"}, "comments": {notes[0]["id"]: hostile}}), encoding="utf-8")
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    sample.build_sample([source], out, None, carry)
    page = (out / "page.html").read_text(encoding="utf-8")
    assert page.count("<script") == 1 and page.count("</script>") == 1 and "<!--" not in page
    assert "\u2028" not in page and "\u2029" not in page
    state = json.loads(re.search(r"var carry = (\{.*?\});\n", script_of(page)).group(1))
    assert state["comments"][notes[0]["id"]] == hostile


def test_the_command_line_carry_prints_how_many_labels_and_comments_landed(tmp_path):
    """Adversarial where: the count includes notes off the page or is not printed."""
    import subprocess
    import sys

    from note_kind_helpers import NOTE_KIND_DIR

    notes = make_notes("g", 30)
    source = write_notes_file(tmp_path / "source.json", notes)
    carry = tmp_path / "carry.json"
    carry.write_text(json.dumps({"labels": {notes[0]["id"]: "idea", "zz": "idea"}, "comments": {notes[1]["id"]: "words"}}), encoding="utf-8")
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    done = subprocess.run([sys.executable, str(NOTE_KIND_DIR / "build_sample.py"), str(source), "--carry", str(carry), "--out", str(out)],
                          capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    assert "carried into the page: 1 labels, 1 comments" in done.stdout
    assert "words" not in done.stdout
