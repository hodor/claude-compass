"""The comment box on every note card and the labels file that carries the comments.

Adversarial themes: a correction that can be saved or passed over with no text,
number or arrow keys that fire while the human types, a comment that is lost on
reload or breaks out of the page, a labels file of either shape that the scorer
misreads, a correction with no comment accepted in the new shape, and the
human's private comment text reaching a scorer's output or a model prompt.
"""

import json
import re
import subprocess
import sys

import pytest

from note_kind_fakes import Sandbox, load_run_methods
from note_kind_helpers import NOTE_KIND_DIR, build_calls, build_gold, load_module, make_notes
from test_note_kind_page import build, parse

PRIVATE = "PRIVATE-COMMENT-4417 the figure is wrong"
PLAIN_LABEL = "Comment for Compass, optional"
NEED_LABEL = "What needs to be corrected? (required)"
GOLD = build_gold()
CALLS = build_calls()


def script_of(page):
    return re.search(r"<script>(.*)</script>", page, re.DOTALL).group(1)


def function_body(script, name):
    """The text of `function name(...) { ... }` up to its closing brace at the same indent."""
    start = script.index(f"  function {name}(")
    end = script.index("\n  }\n", start)
    return script[start:end]


class BoxParser:
    """Per card: the textareas, their label text and attributes."""

    def __init__(self, page):
        from html.parser import HTMLParser

        outer = self
        self.cards = []
        self.stray = 0

        class P(HTMLParser):
            def __init__(self):
                super().__init__(convert_charrefs=True)
                self.card = None
                self.in_label = False

            def handle_starttag(self, tag, attrs):
                a = dict(attrs)
                if tag == "fieldset":
                    self.card = {"boxes": [], "label": "", "say": None}
                    outer.cards.append(self.card)
                elif tag == "textarea":
                    if self.card is None:
                        outer.stray += 1
                    else:
                        self.card["boxes"].append(a)
                elif tag == "span" and "cmt-label" in (a.get("class") or "").split():
                    self.in_label = True

            def handle_endtag(self, tag):
                if tag == "span":
                    self.in_label = False
                if tag == "fieldset":
                    self.card = None

            def handle_data(self, data):
                if self.in_label and self.card is not None:
                    self.card["label"] += data

        P().feed(page)


def test_every_note_slide_has_one_comment_box_labelled_optional_and_the_page_keeps_one_script_tag(tmp_path):
    """Adversarial where: a card lacks its box, a box sits outside its card so a
    comment lands on another note, the label text differs between cards, a
    second script tag or an inline handler appears, or a box arrives filled."""
    notes = make_notes("g", 30)
    chosen, page = build(tmp_path, notes)
    boxes = BoxParser(page)
    assert boxes.stray == 0
    assert len(boxes.cards) == len(chosen)
    for card in boxes.cards:
        assert len(card["boxes"]) == 1
        assert card["label"] == PLAIN_LABEL
    assert page.count("<textarea") == len(chosen)
    assert not re.search(r"<textarea[^>]*>[^<]", page)
    assert page.count("<script") == 1
    assert not [a for a in parse(page).attrs if a[1].startswith("on")]


def test_a_correction_asks_for_text_takes_focus_and_does_not_move_on_while_the_other_labels_do(tmp_path):
    """Adversarial where: picking correction moves to the next note with no text
    asked, the required label or the focus is missing, or another label stops
    moving on at once."""
    _, page = build(tmp_path, make_notes("g", 30))
    script = script_of(page)
    assert f'var NEED_LABEL = "{NEED_LABEL}";' in script
    assert f'var PLAIN_LABEL = "{PLAIN_LABEL}";' in script
    pick = function_body(script, "pick")
    assert 'if (kind === "correction") {' in pick
    correction_branch, other_branch = pick.split("} else {")
    assert "boxOf(index).focus();" in correction_branch
    assert "show(" not in correction_branch
    assert "show(pos + 1);" in other_branch
    card = function_body(script, "paintCard")
    assert 'label === "correction"' in card
    assert 'box.required = need;' in card
    assert "need ? NEED_LABEL : PLAIN_LABEL" in card


def test_a_correction_without_text_is_open_in_the_dots_with_a_mark_that_is_not_colour_alone(tmp_path):
    """Adversarial where: the progress dot of a correction with no text looks
    finished, or differs from a finished correction by colour alone."""
    _, page = build(tmp_path, make_notes("g", 30))
    script = script_of(page)
    cell = function_body(script, "paintDot")
    assert '" need"' in cell
    assert 'needs text' in cell
    css = page.split("</style>")[0]
    assert ".dot.need { width:14px; border-radius:3px;" in css
    assert "box-shadow:0 0 0 2px var(--red)" in css
    assert "repeating-linear-gradient" in css
    assert 'function needsText(id) { return labels[id] === "correction" && !hasText(id); }' in script
    assert 'function hasText(id) { return (comments[id] || "").trim() !== ""; }' in script


def test_enter_and_next_move_on_only_once_a_correction_holds_text_and_shift_enter_stays_in_the_box(tmp_path):
    """Adversarial where: Enter or Next or the right arrow leaves a correction
    that has no text, Shift+Enter moves on instead of adding a line, or Enter
    in a box of another label does nothing."""
    _, page = build(tmp_path, make_notes("g", 30))
    script = script_of(page)
    advance = function_body(script, "advance")
    assert "needsText(ids[pos - 1])" in advance
    assert "boxOf(pos - 1).focus();" in advance
    assert advance.index("return;") < advance.index("show(pos + 1);")
    assert 'next.addEventListener("click", advance);' in script
    assert 'key === "Enter" && !event.shiftKey && !event.isComposing' in script
    assert 'event.preventDefault(); advance();' in script


def test_number_and_arrow_keys_do_nothing_while_the_human_types_in_a_comment_box(tmp_path):
    """Adversarial where: typing 1 to 4 or an arrow key in the box picks a label
    or changes note, because the key handler runs before the box check."""
    _, page = build(tmp_path, make_notes("g", 30))
    script = script_of(page)
    handler = script[script.index('document.addEventListener("keydown"') :]
    guard = handler.index('event.target.tagName === "TEXTAREA"')
    assert guard < handler.index('key >= "1" && key <= "4"')
    assert guard < handler.index('key === "ArrowRight"')
    assert guard < handler.index('key === "ArrowLeft"')
    inside = handler[guard : handler.index("return;\n    }", guard)]
    assert "pick(" not in inside and "show(" not in inside


def test_comments_are_kept_in_the_browser_as_typed_and_the_label_storage_key_is_unchanged(tmp_path):
    """Adversarial where: a reload loses a comment, comments share the key of the
    labels so the labels already picked are unreadable, or the key changes."""
    _, page = build(tmp_path, make_notes("g", 30))
    script = script_of(page)
    assert r'var storeKey = "note-kind-labels-" + hash(ids.join("\n"));' in script
    assert 'var commentKey = storeKey + "-comments";' in script
    assert "localStorage.setItem(storeKey, JSON.stringify(labels))" in script
    assert "localStorage.setItem(commentKey, JSON.stringify(comments))" in script
    assert "localStorage.getItem(commentKey" in script
    box_handler = script[script.index('.addEventListener("input"') :]
    assert box_handler.index("storeComments();") < box_handler.index("paintCount();")
    assert "innerHTML" not in script and "insertAdjacentHTML" not in script


def test_the_final_screen_counts_unfinished_corrections_and_comments_and_save_jumps_to_the_first_unfinished_note(tmp_path):
    """Adversarial where: a correction with no text counts as done, the save
    button downloads with one unfinished, or the screen hides how many notes
    carry a comment."""
    _, page = build(tmp_path, make_notes("g", 30))
    script = script_of(page)
    assert 'data-count="needtext"' in page and 'data-count="commented"' in page
    assert "corrections without text" in page and "notes with a comment" in page
    done = function_body(script, "paintDone")
    assert "var unfinishedCount = open + waiting;" in done
    assert "notes not finished" in done
    assert "Go to the first note not finished" in done
    assert 'function unfinished(id) { return !labels[id] || needsText(id); }' in script
    save = script[script.index('getElementById("save").addEventListener') :]
    assert save.index("firstUnfinished()") < save.index("link.click()")


def test_hostile_text_cannot_reach_the_page_through_the_comment_box_and_the_page_stays_clean(tmp_path):
    """Adversarial where: a note text or id that closes a textarea, or the script
    that writes comment text as markup, lets a comment run as page content; or
    the page gains a dash, table or network address."""
    notes = make_notes("g", 30)
    notes[0]["text"] = "</textarea><script>evil()</script>"
    notes[1]["id"] = '"></textarea><b id="'
    _, page = build(tmp_path, notes)
    assert page.count("<script") == 1 and page.count("</script>") == 1
    assert len(BoxParser(page).cards) == 30
    assert "&lt;/textarea&gt;" in page
    assert "<table" not in page.lower()
    assert "\u2014" not in page and "\u2013" not in page
    for forbidden in ("http://", "https://", "//cdn", "@import", "url(", "fetch(", "XMLHttpRequest"):
        assert forbidden not in page, forbidden
    script = script_of(page)
    assert ".value = " in script or "box.value = text" in script
    assert "innerHTML" not in script


# ---------------------------------------------------------------- score.py


def score_args(tmp_path, labels, calls=None):
    (tmp_path / "labels.json").write_text(
        labels if isinstance(labels, str) else json.dumps(labels), encoding="utf-8"
    )
    (tmp_path / "calls.json").write_text(
        json.dumps(calls or {m: [CALLS, CALLS] for m in ("claude", "second", "both")}),
        encoding="utf-8",
    )
    return subprocess.run(
        [
            sys.executable,
            str(NOTE_KIND_DIR / "score.py"),
            "--labels",
            str(tmp_path / "labels.json"),
            "--calls",
            str(tmp_path / "calls.json"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def with_comments(**extra):
    comments = {"c1": PRIVATE + " one", "c2": PRIVATE + " two"}
    comments.update(extra)
    return {"labels": dict(GOLD), "comments": comments}


def test_score_py_accepts_the_flat_shape_and_the_shape_with_comments_and_scores_them_the_same(tmp_path):
    """Adversarial where: the new shape is read as note ids, so every call is an
    extra note, or the flat shape stops working, or the two shapes score apart."""
    flat = score_args(tmp_path, GOLD)
    nested = score_args(tmp_path, with_comments())
    assert flat.returncode == 0, flat.stderr
    assert nested.returncode == 0, nested.stderr
    assert flat.stdout == nested.stdout


def test_score_py_in_the_new_shape_accepts_a_missing_comments_object_when_no_note_is_a_correction(tmp_path):
    """Adversarial where: a labels file with no correction is refused for lacking comments."""
    labels = {k: v for k, v in GOLD.items() if v != "correction"}
    calls = {k: v for k, v in CALLS.items() if k in labels}
    done = score_args(tmp_path, {"labels": labels}, {m: [calls, calls] for m in ("claude", "second", "both")})
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize(
    "comments",
    [
        {"c1": PRIVATE},
        {"c1": PRIVATE, "c2": ""},
        {"c1": PRIVATE, "c2": "  \n\t "},
        {},
    ],
    ids=["one correction bare", "empty text", "blank text", "no comments"],
)
def test_score_py_refuses_a_new_shape_correction_with_no_comment_and_never_prints_a_comment(tmp_path, comments):
    """Adversarial where: a correction with an empty, blank or absent comment is
    scored, or the refusal quotes the comment text a note does hold."""
    done = score_args(tmp_path, {"labels": dict(GOLD), "comments": comments})
    assert done.returncode != 0
    assert done.stdout == ""
    assert done.stderr.startswith("error: correction without a comment: ")
    assert "c2" in done.stderr
    assert PRIVATE not in done.stderr and "Traceback" not in done.stderr


def test_the_flat_shape_correction_needs_no_comment(tmp_path):
    """Adversarial where: the old flat file is refused for lacking comments."""
    assert score_args(tmp_path, GOLD).returncode == 0


@pytest.mark.parametrize(
    "labels",
    [
        {"labels": dict(GOLD), "comments": ["c1"]},
        {"labels": dict(GOLD), "comments": {"c1": 5, "c2": PRIVATE}},
        {"labels": dict(GOLD), "comments": {"zz": PRIVATE, "c1": PRIVATE, "c2": PRIVATE}},
        {"labels": dict(GOLD), "comments": {"c1": PRIVATE, "c2": PRIVATE}, "notes": PRIVATE},
    ],
    ids=["comments is a list", "comment is a number", "comment for an unknown note", "unknown key"],
)
def test_score_py_refuses_a_malformed_new_shape_with_an_error_line_that_holds_no_comment_text(tmp_path, labels):
    """Adversarial where: a malformed new-shape file ends in a traceback, is
    scored anyway, or its error line quotes a comment."""
    done = score_args(tmp_path, labels)
    assert done.returncode != 0
    assert done.stdout == ""
    assert done.stderr.startswith("error: ")
    assert "Traceback" not in done.stderr and PRIVATE not in done.stderr


def test_score_py_output_never_holds_a_comment_and_scoring_uses_the_labels_alone(tmp_path):
    """Adversarial where: the printed result echoes comment text, or a comment
    changes a measure."""
    done = score_args(tmp_path, with_comments())
    assert done.returncode == 0, done.stderr
    assert "PRIVATE-COMMENT" not in done.stdout + done.stderr
    assert json.loads(done.stdout.split("\n\n")[0])["answer"]["method"] == "claude"
    other = score_args(tmp_path, with_comments(c1="a different private text"))
    assert other.stdout == done.stdout


def test_score_py_still_refuses_two_ids_repeated_inside_the_comments_object(tmp_path):
    """Adversarial where: a repeated id in the comments object is silently resolved."""
    text = (
        '{"labels": ' + json.dumps(GOLD) + ', "comments": '
        '{"c1": "a", "c1": "b", "c2": "c"}}'
    )
    done = score_args(tmp_path, text)
    assert done.returncode != 0 and "repeated id: c1" in done.stderr
    assert "Traceback" not in done.stderr


# ----------------------------------------------------------- run_methods.py


def test_run_methods_never_reads_the_labels_file_so_comments_reach_no_prompt_and_no_saved_file(tmp_path):
    """Adversarial where: a labels file with comments beside the sample is read
    and its text lands in a model prompt, the saved calls or the calls files."""
    rm = load_run_methods()
    box = Sandbox(tmp_path)
    notes = [{"id": "n1", "text": "Rename the save button"}, {"id": "n2", "text": "Check the budget"}]
    (box.out / "sample.json").write_text(json.dumps(notes), encoding="utf-8")
    (box.out / "labels.json").write_text(
        json.dumps({"labels": {"n1": "instruction", "n2": "correction"}, "comments": {"n2": PRIVATE}}),
        encoding="utf-8",
    )
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return json.dumps({"call": "no research"})

    rm.run_all(notes, ask, ask)
    assert prompts and not [p for p in prompts if "PRIVATE-COMMENT" in p]
    assert all(p.split("NOTE:", 1)[1].strip() in ("Rename the save button", "Check the budget") for p in prompts)
    source = (NOTE_KIND_DIR / "run_methods.py").read_text(encoding="utf-8")
    assert "labels" not in source.lower().replace("labelled", "")
