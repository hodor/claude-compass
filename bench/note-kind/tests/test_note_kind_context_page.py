"""The labelling page when each note comes with what it answered.

Adversarial themes: a card that shows the parts in the wrong order or drops one,
a note with no context that is still drawn, a page that hides how many notes
were left out, a fifth choice that demands a comment or is scored, a long
passage that fills the screen, context text that breaks out of its element, and
a field marked "not found" that is shown anyway. Every text here is invented.
"""

import json
import re
from html.parser import HTMLParser

import pytest

from note_kind_helpers import load_module, make_notes, write_notes_file
from test_note_kind_comments import script_of
from test_note_kind_page import parse

BLOCKS = ("aside", "choices", "ctx-asked", "ctx-passage", "ctx-wrote", "ctx-after")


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


class CardParser(HTMLParser):
    """Per card: the ordered block classes, the label of each block and its texts."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cards = []
        self._card = None
        self._text = None
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag == "fieldset":
            self._card = {"blocks": [], "labels": [], "body": {}, "quote": None, "wrote": "",
                          "more": 0, "quote_classes": [], "doc": ""}
            self.cards.append(self._card)
            return
        if self._card is None:
            return
        blocks = [c for c in classes if c in BLOCKS]
        if tag == "div" and blocks:
            self._card["blocks"].append(blocks[0])
        if "ctx-label" in classes:
            self._text = ("labels", None)
        elif "ctx-body" in classes:
            self._text = ("body", self._card["blocks"][-1])
        elif "ctx-doc" in classes:
            self._text = ("doc", None)
        elif tag == "blockquote":
            self._card["quote_classes"] = classes
            self._text = ("quote", None)
        elif tag == "p":
            self._text = ("wrote", None)
        elif tag == "button" and "more" in classes:
            self._card["more"] += 1

    def handle_endtag(self, tag):
        if tag in ("div", "blockquote", "p"):
            self._text = None
        if tag == "fieldset":
            self._card = None

    def handle_data(self, data):
        if self._card is None or self._text is None:
            return
        kind, key = self._text
        if kind == "labels":
            self._card["labels"].append(data)
        elif kind == "body":
            self._card["body"][key] = self._card["body"].get(key, "") + data
        elif kind == "quote":
            self._card["quote"] = (self._card["quote"] or "") + data
        elif kind == "wrote":
            self._card["wrote"] += data
        elif kind == "doc":
            self._card["doc"] += data


def build_with(tmp_path, notes, contexts):
    sample = load_module("build_sample")
    source = write_notes_file(tmp_path / "source.json", notes)
    contexts_path = tmp_path / "contexts.json"
    contexts_path.write_text(json.dumps(contexts), encoding="utf-8")
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    chosen = sample.build_sample([source], out, contexts_path)
    return chosen, (out / "page.html").read_text(encoding="utf-8"), out


def cards_of(page):
    parser = CardParser()
    parser.feed(page)
    return parser.cards


def full_contexts(notes):
    return {
        n["id"]: record(
            asked=f"Question for {n['id']}?", title="Invented doc", about="an invented sentence",
            passage=f"Passage of {n['id']}", after="The next change: \"Invented subject\".",
        )
        for n in notes
    }


def test_a_card_reads_the_aside_the_question_the_passage_the_note_and_what_happened_next_in_that_order(tmp_path):
    """Adversarial where: the note comes before what it answered, a part is
    missing, or the labels differ from the words the human is told."""
    notes = make_notes("g", 30)
    chosen, page, _ = build_with(tmp_path, notes, full_contexts(notes))
    for note, card in zip(chosen, cards_of(page)):
        assert card["blocks"] == ["aside", "ctx-asked", "ctx-passage", "ctx-wrote", "ctx-after", "choices"]
        assert [l for l in card["labels"]] == [
            "Compass had asked you:", "You were answering this part:", "You wrote:", "What happened next:",
        ]
        assert card["body"]["ctx-asked"] == f"Question for {note['id']}?"
        assert card["quote"] == f"Passage of {note['id']}"
        assert card["wrote"] == note["text"]
        assert "Invented doc" in card["doc"] and "an invented sentence" in card["doc"]
    assert page.count("An old note of yours. Nothing here is being approved; you are only telling Compass what kind of note it was.") == 30


def test_a_card_with_no_after_text_has_no_after_block_and_no_bare_label(tmp_path):
    """Adversarial where: a blank after block shows a bare label."""
    notes = make_notes("g", 30)
    contexts = {n["id"]: record(asked="A question?", title="Invented doc", about="an invented sentence", passage="a passage")
                for n in notes}
    _, page, _ = build_with(tmp_path, notes, contexts)
    card = cards_of(page)[0]
    assert card["blocks"] == ["aside", "ctx-asked", "ctx-passage", "ctx-wrote", "choices"]
    assert "What happened next" not in page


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
    assert len(chosen) == 30
    assert not left & {n["id"] for n in chosen}
    lines = []

    class Lines(HTMLParser):
        on = False

        def handle_starttag(self, tag, attrs):
            self.on = tag == "p" and "line" in (dict(attrs).get("class") or "").split()

        def handle_data(self, data):
            if self.on:
                lines.append(data)
                self.on = False

    Lines().feed(page)
    assert "These are 30 notes you wrote on earlier reviews." in lines
    assert "4 other notes were left out because the question Compass had asked could not be found." in lines
    report = (out / "context-report.txt").read_text(encoding="utf-8")
    assert report.splitlines()[0] == "30 notes drawn of 32 with a known question, 4 left out for lack of it"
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
    assert "These are 12 notes you wrote on earlier reviews." in page
    assert "28 other notes were left out" in page
    assert page.count("<fieldset") == 12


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
    _, page, _ = build_with(tmp_path, notes, full_contexts(notes))
    for card in parse(page).fieldsets:
        values = [r[2] for r in card["radios"]]
        assert values[-1] == "cannot tell" and len(values) == 5
    assert page.count('class="choice c-cannot"') == 30
    assert page.count('<span class="word">I cannot tell</span>') == 30
    assert page.count('<span class="why">Not enough here to judge</span>') == 30
    assert ".c-cannot { --c:#8b92a3; }" in page
    script = script_of(page)
    assert 'var kinds = ["needs research", "idea", "instruction", "correction", "cannot tell"];' in script
    assert 'else if (key === "5")' in script and "pick(kinds[4])" in script
    assert 'function needsText(id) { return labels[id] === "correction" && !hasText(id); }' in script
    assert 'function unfinished(id) { return !labels[id] || needsText(id); }' in script
    assert 'data-count="cannot tell"' in page


def test_a_long_passage_is_collapsed_with_a_show_more_button_and_a_short_one_is_not(tmp_path):
    """Adversarial where: a long passage fills the card, a short one gets a
    needless button, or the button is wired with an inline handler."""
    notes = make_notes("g", 30)
    contexts = full_contexts(notes)
    long_lines = "\n".join(f"line {n} of an invented passage" for n in range(1, 10))
    contexts[notes[0]["id"]]["passage"] = long_lines
    contexts[notes[1]["id"]]["passage"] = "word " * 200
    chosen, page, _ = build_with(tmp_path, notes, contexts)
    by_id = {n["id"]: c for n, c in zip(chosen, cards_of(page))}
    for index in (0, 1):
        card = by_id[notes[index]["id"]]
        assert "collapsed" in card["quote_classes"] and card["more"] == 1
    short = by_id[notes[2]["id"]]
    assert "collapsed" not in short["quote_classes"] and short["more"] == 0
    assert ".quote.collapsed { max-height:" in page
    script = script_of(page)
    assert 'querySelectorAll(".more")' in script
    assert not [a for a in parse(page).attrs if a[1].startswith("on")]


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
    card = cards_of(page)[0]
    assert card["body"]["ctx-asked"] == hostile and card["quote"] == hostile
    assert "\u2014" not in page and "\u2013" not in page


def test_the_page_without_contexts_keeps_its_source_line_and_shows_no_context_blocks(tmp_path):
    """Adversarial where: the plain build gains empty context blocks or loses its 'Written in' line."""
    sample = load_module("build_sample")
    notes = make_notes("g", 30)
    notes[0]["doc"] = "plans/PLAN-001.md"
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    sample.build_sample([write_notes_file(tmp_path / "s.json", notes)], out)
    page = (out / "page.html").read_text(encoding="utf-8")
    assert "Written in PLAN-001.md" in page
    assert 'class="ctx ctx-asked"' not in page and 'class="ctx ctx-after"' not in page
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


def test_the_document_line_shows_the_first_sentence_within_160_characters_and_keeps_the_rest_behind_show_more(tmp_path):
    """Adversarial where: the whole summary sits under the question, the cut
    falls inside a word, or a short summary gets a needless show more."""
    notes = make_notes("g", 30)
    sentence = "word " * 60
    contexts = full_contexts(notes)
    contexts[notes[0]["id"]]["about"] = "First sentence ends here. A second sentence follows."
    contexts[notes[1]["id"]]["about"] = sentence.strip()
    chosen, page, _ = build_with(tmp_path, notes, contexts)
    by_id = {n["id"]: c for n, c in zip(chosen, cards_of(page))}
    two = by_id[notes[0]["id"]]["doc"]
    assert two.startswith("In Invented doc: First sentence ends here.") and "A second sentence" in two
    assert "<details><summary>show more</summary>First sentence ends here. A second sentence follows.</details>" in page
    visible = re.search(r'<div class="ctx-doc">In <b>Invented doc</b>: (word[^<]*?)<details>', page).group(1)
    assert len(visible) <= 163 and visible.endswith("...") and not visible.endswith("wor...")
    assert page.count("<details>") == 2
    assert "show more</summary>an invented sentence" not in page


def test_at_1100_pixels_and_up_the_five_choices_share_one_row_and_below_that_they_wrap(tmp_path):
    """Adversarial where: the choice grid stays at a column width that wraps the
    fifth button on a wide window, or the wide rule leaks to narrow windows."""
    _, page, _ = build_with(tmp_path, make_notes("g", 30), full_contexts(make_notes("g", 30)))
    css = page.split("</style>")[0]
    wide = css[css.index("@media (min-width: 1100px)") :].split("@media (max-width: 640px)")[0]
    assert "grid-template-columns:repeat(5, minmax(0, 1fr))" in wide and ".choices" in wide
    assert "repeat(auto-fit, minmax(210px, 1fr))" in css.split("@media (min-width: 1100px)")[0]
    assert ".slide { max-width:76rem; }" in wide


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
