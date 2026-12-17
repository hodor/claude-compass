"""The labelling page `build_sample.py` writes.

Adversarial themes: note text or a note id that breaks out of its element or
attribute, markup that adds a second script or a network address, a page that
shows a note without four exclusive choices, and choices that the scorer does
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


def test_every_note_gets_four_exclusive_choices_the_scorer_accepts_and_hostile_text_stays_inert(tmp_path):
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
        assert len(fieldset["radios"]) == 4
        assert {r[0] for r in fieldset["radios"]} == {"radio"}
        assert {r[1] for r in fieldset["radios"]} == {note["id"]}
        assert sorted(r[2] for r in fieldset["radios"]) == sorted(score.LABELS)
        names.add(note["id"])
    assert len(names) == 30
    for forbidden in ("http://", "https://", "//cdn", "@import", "url(", "fetch(", "XMLHttpRequest", "localStorage"):
        assert forbidden not in page, forbidden


def test_the_page_saves_labels_as_one_object_keyed_by_note_id_under_the_name_the_steps_use(tmp_path):
    """Adversarial where: the saved file is a list or holds the note text, is
    saved under another name than the one the steps tell the human to look for,
    or is offered with notes still open."""
    _, page = build(tmp_path, make_notes("g", 30))
    assert 'link.download = "labels.json"' in page
    assert "labels[set.dataset.id] = picked.value" in page
    assert "if (open) { return; }" in page
    assert "JSON.stringify(labels" in page
