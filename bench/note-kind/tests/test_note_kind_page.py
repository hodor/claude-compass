"""The labelling page `build_sample.py` writes.

Adversarial themes: note text or a note id that breaks out of its element or
attribute, markup that adds a second script or a network address, a page that
shows a note without five exclusive choices, and choices that the scorer does
not accept.
"""

import re
from html.parser import HTMLParser

from note_kind_helpers import load_module, make_notes, write_notes_file

HOSTILE_ID = 'x"><script>alert(1)</script><b id="'
HOSTILE_TEXTS = [
    "</p></fieldset></body><script>evil()</script>",
    '"><img src=x onerror=alert(1)>',
    "<!-- open comment",
    "a & b &amp; c &lt;i&gt; ]]> {{ {text} }} %s %(x)s",
    "line one\n\nline three  with  double  spaces\n  indented",
    "emoji \U0001f600 and accents \u00e9\u00e8",
    "</style><style>body{display:none}</style>",
]


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.attrs = []
        self.fieldsets = []
        self.radios = []
        self.scripts = 0
        self._in_p = False
        self._current = None

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs.extend((tag, k, v) for k, v in attrs)
        a = dict(attrs)
        if tag == "script":
            self.scripts += 1
        if tag == "fieldset":
            self._current = {"id": a.get("data-id"), "text": "", "radios": []}
            self.fieldsets.append(self._current)
        if tag == "p" and self._current is not None:
            self._in_p = True
        if tag == "input" and self._current is not None:
            self._current["radios"].append((a.get("type"), a.get("name"), a.get("value")))
            self.radios.append(a)

    def handle_endtag(self, tag):
        if tag == "p":
            self._in_p = False
        if tag == "fieldset":
            self._current = None

    def handle_data(self, data):
        if self._in_p and self._current is not None:
            self._current["text"] += data


def parse(page):
    parser = PageParser()
    parser.feed(page)
    return parser


def build(tmp_path, notes):
    sample = load_module("build_sample")
    source = write_notes_file(tmp_path / "source.json", notes)
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    chosen = sample.build_sample([source], out)
    return chosen, (out / "page.html").read_text(encoding="utf-8")


def test_every_note_gets_five_exclusive_choices_the_scorer_accepts_and_hostile_text_stays_inert(tmp_path):
    """Adversarial where: a note or id holding markup closes its element and adds
    a script, an attribute or a second fieldset; two notes share a radio group so
    one answer clears another; a choice value is one the scorer rejects; or the
    page loads or calls anything outside itself."""
    notes = make_notes("g", 30)
    notes[0]["id"] = HOSTILE_ID
    for position, text in enumerate(HOSTILE_TEXTS, start=1):
        notes[position]["text"] = text
    chosen, page = build(tmp_path, notes)
    parsed = parse(page)
    assert parsed.scripts == 1
    assert [t for t in parsed.tags if t in ("link", "img", "iframe", "form", "object", "embed", "base", "meta")] == ["meta"]
    assert not [a for a in parsed.attrs if a[1].startswith("on")]
    assert not [a for a in parsed.attrs if a[1] in ("src", "href", "action")]
    assert len(parsed.fieldsets) == len(chosen)
    score = load_module("score")
    names = set()
    for note, fieldset in zip(chosen, parsed.fieldsets):
        assert fieldset["id"] == note["id"]
        assert fieldset["text"] == note["text"]
        assert len(fieldset["radios"]) == 5
        assert {r[0] for r in fieldset["radios"]} == {"radio"}
        assert {r[1] for r in fieldset["radios"]} == {note["id"]}
        assert sorted(r[2] for r in fieldset["radios"]) == sorted(score.LABELS + ("cannot tell",))
        names.add(note["id"])
    assert len(names) == len(chosen)
    for forbidden in ("http://", "https://", "//cdn", "@import", "url(", "fetch(", "XMLHttpRequest"):
        assert forbidden not in page, forbidden
    assert str(tmp_path) not in page
    assert tmp_path.as_posix() not in page


def test_the_page_saves_labels_and_comments_as_one_object_under_the_name_the_steps_use(tmp_path):
    """Adversarial where: the saved file is a list or holds the note text, is
    saved under another name than the one the steps tell the human to look for,
    or is offered with notes still unfinished."""
    _, page = build(tmp_path, make_notes("g", 30))
    assert 'link.download = "labels.json"' in page
    assert "var out = {labels: {}, comments: {}};" in page
    assert "out.labels[id] = labels[id]" in page
    assert "out.comments[id] = comments[id].trim()" in page
    assert "if (firstUnfinished() >= 0) { show(firstUnfinished() + 1); return; }" in page
    assert "JSON.stringify(out, null, 2)" in page


VOID_TAGS = {"meta", "input", "br", "img", "link", "hr"}
CAPTURED = {
    "qn": "position", "kicker": "kicker", "fs": "bar", "pill": "label", "bx-text": "text",
    "bx-sub": "sub", "wrote": "wrote", "then": "then", "src": "src", "word": "word",
    "why": "why", "key": "key", "cmt-label": "comment_label", "line": "line",
}


class SlideParser(HTMLParser):
    """Per slide: the kicker, the h1, the bar, the flow boxes with their arrows, the choices and the comment label."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.slides = []
        self.dots = 0
        self.top = ""
        self._slide = None
        self._box = None
        self._choice = None
        self._stack = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag == "button" and "dot" in classes:
            self.dots += 1
        if tag in VOID_TAGS:
            return
        kind = closer = None
        if tag == "section" and "slide" in classes:
            self._slide = {"id": a.get("id"), "boxes": [], "choices": [], "arrows": 0, "fieldset": None,
                           "src": None, "then": None, "comment_label": None, "line": None}
            self.slides.append(self._slide)
        elif self._slide is not None:
            if tag == "h1":
                kind = "h1"
            elif tag == "fieldset":
                self._slide["fieldset"] = a.get("data-id")
            elif tag == "div" and "bx" in classes:
                self._box = {"classes": classes, "title": a.get("title"), "label": None, "text": None,
                             "sub": None, "wrote": None}
                self._slide["boxes"].append(self._box)
                closer = "box"
            elif tag == "svg" and "ar" in classes:
                self._slide["arrows"] += 1
            elif tag == "svg" and self._choice is not None:
                self._choice["svg"] = True
            elif tag == "label" and "choice" in classes:
                self._choice = {"classes": classes, "svg": False, "word": "", "why": "", "key": ""}
                self._slide["choices"].append(self._choice)
                closer = "choice"
            else:
                kind = next((CAPTURED[c] for c in classes if c in CAPTURED), None)
        self._stack.append({"kind": kind, "closer": closer, "buf": "", "tag": tag, "classes": classes})

    def handle_endtag(self, tag):
        if tag in VOID_TAGS or not self._stack:
            return
        entry = self._stack.pop()
        if entry["kind"] and self._slide is not None:
            kind, text = entry["kind"], entry["buf"]
            if kind in ("label", "text", "sub", "wrote") and self._box is not None:
                self._box[kind] = text
            elif kind in ("word", "why", "key") and self._choice is not None:
                self._choice[kind] = text
            else:
                self._slide[kind] = text
        if entry["closer"] == "box":
            self._box = None
        elif entry["closer"] == "choice":
            self._choice = None
        if entry["tag"] == "section":
            self._slide = None

    def handle_data(self, data):
        for entry in self._stack:
            if entry["kind"]:
                entry["buf"] += data


def structure(page):
    parser = SlideParser()
    parser.feed(page)
    return parser


def note_slides(page):
    """The slides that hold a note: every slide with a fieldset."""
    return [s for s in structure(page).slides if s["fieldset"] is not None]


def test_the_first_slide_says_in_one_sentence_what_the_page_is_for_and_draws_the_three_step_flow(tmp_path):
    """Adversarial where: the intro names a different count than the notes shown,
    loses the one-sentence bar saying nothing is approved, or loses the picture
    of the flow."""
    _, page = build(tmp_path, make_notes("g", 30))
    parsed = structure(page)
    intro = parsed.slides[0]
    assert intro["id"] == "intro"
    assert intro["position"] == "30 notes"
    assert intro["kicker"].endswith("SORT YOUR OLD NOTES")
    assert intro["h1"] == "Sort 30 of your old notes"
    assert intro["bar"] == (
        "In one sentence: Compass is learning which notes need new research. "
        "For each old note, pick what kind it was; nothing here is approved or changed."
    )
    assert [b["text"] for b in intro["boxes"]] == [
        "You pick a kind", "Three guessing methods try", "The cheapest one that matches you is kept",
    ]
    assert intro["arrows"] == 2
    assert intro["line"] is None


def test_every_note_slide_has_the_kicker_the_same_h1_the_one_sentence_bar_and_a_flow_ending_in_what_you_wrote(tmp_path):
    """Adversarial where: a slide differs from the others in its question, bar or
    kicker, the number of the slide is wrong, boxes are not joined by arrows, or
    the box holding the note is missing or not the last."""
    chosen, page = build(tmp_path, make_notes("g", 30))
    slides = note_slides(page)
    assert len(slides) == len(chosen) and len(structure(page).slides) == len(chosen) + 2
    first = slides[0]
    assert first["h1"] and first["bar"]
    for position, (note, slide) in enumerate(zip(chosen, slides), start=1):
        assert slide["fieldset"] == note["id"]
        assert slide["position"] == f"{position} / {len(chosen)}"
        assert slide["kicker"].startswith(slide["position"] + " ")
        assert slide["kicker"][len(slide["position"]):] == first["kicker"][len(first["position"]):]
        assert slide["h1"] == first["h1"]
        assert slide["bar"] == first["bar"]
        assert [b["label"] for b in slide["boxes"]] == ["YOU WROTE"]
        assert slide["boxes"][0]["wrote"] == note["text"]
        assert "alone" in slide["boxes"][0]["classes"]
        assert slide["arrows"] == len(slide["boxes"]) - 1 == 0


def test_every_note_has_five_choice_cards_each_holding_an_icon_a_word_a_one_line_meaning_and_a_key(tmp_path):
    """Adversarial where: a choice is told apart by colour alone, loses its
    explanation or key, or a slide offers a different set of choices than the others."""
    _, page = build(tmp_path, make_notes("g", 30))
    sample = load_module("build_sample")
    score = load_module("score")
    words = [sample.CHOICE_WORDS.get(label, label) for label in score.LABELS + ("cannot tell",)]
    meanings = None
    for slide in note_slides(page):
        choices = slide["choices"]
        assert [c["word"] for c in choices] == words
        assert all(c["svg"] for c in choices)
        whys = [c["why"] for c in choices]
        assert all(why and why.strip() for why in whys)
        assert len(set(whys)) == len(whys)
        assert meanings in (None, whys)
        meanings = whys
        assert [c["key"] for c in choices] == ["1", "2", "3", "4", "5"]
        assert all("card" in c["classes"] for c in choices)
        colours = [next(k for k in c["classes"] if k.startswith("c-")) for c in choices]
        assert len(set(colours)) == 5
        assert slide["comment_label"] == "Comment for Compass, optional"


def test_the_navigation_has_one_dot_per_slide_between_a_back_and_a_next_arrow(tmp_path):
    """Adversarial where: the dots drop or double one so a jump lands on the wrong slide."""
    _, page = build(tmp_path, make_notes("g", 30))
    parsed = structure(page)
    assert parsed.dots == len(parsed.slides)
    nav = page[page.index('<div class="nav">') : page.index("<script>")]
    assert nav.index('id="back"') < nav.index('class="dots"') < nav.index('id="next"') < nav.index('id="pos"')
    assert "&larr;" in nav and "&rarr;" in nav


def test_each_dot_takes_the_colour_of_the_label_chosen_and_the_keys_move_between_slides(tmp_path):
    """Adversarial where: a dot keeps the grey of an unlabelled note after a pick,
    the dot of the slide shown is not marked, or the arrow, page and space keys
    do not move."""
    _, page = build(tmp_path, make_notes("g", 30))
    script = script_text(page)
    assert 'dot.className = "dot c-" + slug(label) + (need ? " need" : "");' in script
    assert 'dot.classList.toggle("on", index === pos)' in script
    assert 'key === "ArrowRight" || key === "PageDown" || (key === " " && !control)' in script
    assert 'key === "ArrowLeft" || key === "PageUp"' in script
    css = page.split("</style>")[0]
    assert ".dot[data-l] { background:var(--c); }" in css
    assert ".dot.on { background:var(--ink);" in css


def test_a_slide_fits_the_window_so_only_the_box_holding_the_note_scrolls_and_it_is_capped(tmp_path):
    """Adversarial where: a long note or a text cap that is not honoured pushes
    the choices or the comment box off the window, or the page scrolls as a whole."""
    _, page = build(tmp_path, make_notes("g", 30))
    css = page.split("</style>")[0]
    assert ".slide { display:none; position:absolute; inset:0;" in css
    assert ".b-wrote { " in css and "max-height:clamp(150px, calc(100vh - 540px), 400px)" in css
    assert ".wrote { margin:0; width:100%; min-height:0; overflow:auto;" in css
    assert ".cmt { display:block; width:100%; height:40px; max-height:96px;" in css
    assert "window.scrollTo" not in script_text(page)


def script_text(page):
    return page[page.index("<script>") : page.index("</script>")]


def test_a_slide_names_only_the_file_name_of_its_source_document(tmp_path):
    """Adversarial where: the folder of the source shows, a note with no source
    shows an empty line, or a hostile file name breaks out of its element."""
    notes = make_notes("g", 30)
    notes[0]["doc"] = "plans/deep/PLAN-027-seed-order.md"
    notes[1]["doc"] = "C:\\work\\folder\\REVIEW-x.md"
    notes[2]["doc"] = ""
    notes[3]["doc"] = "a/<script>alert(1)<b>&.md"
    chosen, page = build(tmp_path, notes)
    by_id = {n["id"]: slide["src"] for n, slide in zip(chosen, note_slides(page))}
    sources = [by_id[n["id"]] for n in notes]
    assert sources[0] == "Written in PLAN-027-seed-order.md"
    assert sources[1] == "Written in REVIEW-x.md"
    assert sources[2] is None
    assert sources[3] == "Written in <script>alert(1)<b>&.md"
    assert "plans/deep" not in page and "C:" not in page
    assert page.count("<script") == 1


def test_the_page_is_dark_has_no_table_and_uses_no_dash_characters(tmp_path):
    """Adversarial where: a white page, a plain table, or an em or en dash in any text."""
    _, page = build(tmp_path, make_notes("g", 30))
    assert "<table" not in page.lower()
    css = page.split("</style>")[0]
    background = re.search(r"--bg:\s*#([0-9a-fA-F]{6})", css).group(1)
    assert max(int(background[i:i + 2], 16) for i in (0, 2, 4)) < 0x40, background
    assert re.search(r"html,\s*body\s*\{[^}]*background:\s*var\(--bg\)", css)
    assert "#fff;" not in page.split("</style>")[0].replace("color:#fff;", "")
    assert "\u2014" not in page and "\u2013" not in page


def test_labels_are_kept_in_the_browser_and_the_final_screen_says_where_the_file_goes(tmp_path):
    """Adversarial where: a reload loses the labels, or the human is not told the file is picked up by itself."""
    _, page = build(tmp_path, make_notes("g", 30))
    script = script_text(page)
    key = re.search(r"var (\w+) = \"note-kind-labels-", script).group(1)
    assert re.search(r"localStorage\.setItem\(%s\b" % key, script)
    assert re.search(r"localStorage\.getItem\(%s\b" % key, script)
    assert "Downloads" in page.split("<script>")[0]
    assert page.count("Save labels") >= 1


def test_note_text_cannot_close_the_script_or_start_a_comment_or_fill_a_page_slot(tmp_path):
    """Adversarial where: a note holding a script end tag, a comment opener or a
    template slot name ends the page script early, hides the rest of the page,
    or is replaced by page content."""
    notes = make_notes("g", 30)
    notes[0]["text"] = "</script><script>evil()</script><!-- @@CELLS@@ @@SCRIPT@@"
    notes[1]["id"] = "</script><!--@@COUNT@@"
    chosen, page = build(tmp_path, notes)
    assert page.count("<script") == 1 and page.count("</script>") == 1
    assert "<!--" not in page
    shown = {f["id"]: f["text"] for f in parse(page).fieldsets}
    assert shown[notes[1]["id"]] == notes[1]["text"]
    assert shown[notes[0]["id"]] == notes[0]["text"]
    assert "&lt;/script&gt;" in page
