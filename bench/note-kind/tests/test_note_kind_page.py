"""The labelling page `build_sample.py` writes.

Adversarial themes: note text or a note id that breaks out of its element or
attribute, markup that adds a second script or a network address, a page that
shows a note without five exclusive choices, and choices that the scorer does
not accept.
"""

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
    assert len(parsed.fieldsets) == 30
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
    assert len(names) == 30
    for forbidden in ("http://", "https://", "//cdn", "@import", "url(", "fetch(", "XMLHttpRequest"):
        assert forbidden not in page, forbidden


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


class StructureParser(HTMLParser):
    """Collects the intro lines, the progress cells and, per card, the source line and the choices."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines = []
        self.cells = 0
        self.cards = []
        self.body_style = ""
        self._stack = []
        self._card = None
        self._choice = None
        self._capture = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        self._stack.append((tag, classes))
        if tag == "p" and "line" in classes:
            self._capture = ("line", "")
        if tag == "button" and "cell" in classes:
            self.cells += 1
        if tag == "fieldset":
            self._card = {"source": None, "choices": []}
            self.cards.append(self._card)
        if tag == "div" and "src" in classes and self._card is not None:
            self._capture = ("source", "")
        if tag == "label" and "choice" in classes and self._card is not None:
            self._choice = {"svg": False, "word": "", "why": "", "classes": classes}
            self._card["choices"].append(self._choice)
        if self._choice is not None:
            if tag == "svg":
                self._choice["svg"] = True
            if tag == "span" and "word" in classes:
                self._capture = ("word", "")
            if tag == "span" and "why" in classes:
                self._capture = ("why", "")

    def handle_endtag(self, tag):
        if self._capture is not None and tag in ("p", "div", "span"):
            kind, text = self._capture
            self._capture = None
            if kind == "line":
                self.lines.append(text)
            elif kind == "source":
                self._card["source"] = text
            else:
                self._choice[kind] = text
        if tag == "label":
            self._choice = None
        if tag == "fieldset":
            self._card = None
        if self._stack:
            self._stack.pop()

    def handle_data(self, data):
        if self._capture is not None:
            self._capture = (self._capture[0], self._capture[1] + data)


def structure(page):
    parser = StructureParser()
    parser.feed(page)
    return parser


def test_the_first_screen_says_in_five_plain_lines_what_the_page_is_for_and_shows_the_flow(tmp_path):
    """Adversarial where: the intro grows past five lines, names a different count
    than the notes shown, drops the line saying nothing is approved, or loses the
    picture of the flow."""
    _, page = build(tmp_path, make_notes("g", 30))
    parsed = structure(page)
    assert parsed.lines == [
        "Compass wants to learn which of your notes need new research and which are ideas or instructions.",
        "These are 30 notes you wrote on earlier reviews.",
        "Pick what each one was.",
        "Nothing here is being approved. You only say what kind of note each one was.",
        "Compass then tests three ways of guessing and keeps the cheapest one that matches you.",
    ]
    intro = page[page.index('id="intro"') : page.index('id="notes"')]
    assert "<svg" in intro
    for step in ("Your label", "Three methods guess", "Compared with you"):
        assert step in intro


def test_every_note_has_one_card_with_five_choices_each_holding_an_icon_a_word_and_a_one_line_explanation(tmp_path):
    """Adversarial where: a choice is told apart by colour alone, loses its
    explanation, or a card offers a different set of choices than the others."""
    _, page = build(tmp_path, make_notes("g", 30))
    parsed = structure(page)
    assert len(parsed.cards) == 30
    explanations = {
        "needs research": "Compass must go and find something out",
        "idea": "Something to keep and maybe do later",
        "instruction": "Do this",
        "correction": "This is wrong, fix it",
        "I cannot tell": "Not enough here to judge",
    }
    for card in parsed.cards:
        assert [c["word"] for c in card["choices"]] == list(explanations)
        assert all(c["svg"] for c in card["choices"])
        assert [c["why"] for c in card["choices"]] == list(explanations.values())
        colours = [next(k for k in c["classes"] if k.startswith("c-")) for c in card["choices"]]
        assert len(set(colours)) == 5


def test_the_progress_strip_has_one_cell_per_note(tmp_path):
    """Adversarial where: the strip drops or doubles a cell so a jump lands on the wrong note."""
    _, page = build(tmp_path, make_notes("g", 30))
    assert structure(page).cells == 30


def test_a_card_names_only_the_file_name_of_its_source_document(tmp_path):
    """Adversarial where: the folder of the source shows, a note with no source
    shows an empty line, or a hostile file name breaks out of its element."""
    notes = make_notes("g", 30)
    notes[0]["doc"] = "plans/deep/PLAN-027-seed-order.md"
    notes[1]["doc"] = "C:\\work\\folder\\REVIEW-x.md"
    notes[2]["doc"] = ""
    notes[3]["doc"] = "a/<script>alert(1)<b>&.md"
    chosen, page = build(tmp_path, notes)
    by_id = {n["id"]: card["source"] for n, card in zip(chosen, structure(page).cards)}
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
    assert "body { background-color:#0f1115;" in page
    assert "background:#0f1115" in page
    assert "#fff;" not in page.split("</style>")[0].replace("color:#fff;", "")
    assert "\u2014" not in page and "\u2013" not in page


def test_labels_are_kept_in_the_browser_and_the_final_screen_says_where_the_file_goes(tmp_path):
    """Adversarial where: a reload loses the labels, or the human is not told the file is picked up by itself."""
    _, page = build(tmp_path, make_notes("g", 30))
    assert "localStorage.setItem(storeKey" in page
    assert "localStorage.getItem(storeKey" in page
    assert "The file goes to your Downloads folder and Compass picks it up by itself." in page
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
