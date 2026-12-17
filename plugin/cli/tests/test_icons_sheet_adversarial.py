"""Adversarial tests for the web seam of `iconlib` and `compass icons sheet`,
aimed at what the implementation does and the task text did not spell out.

Adversarial themes: a page frame that is light where a
light page is refused; a guess sitting that ends in a download no command reads; a
sprite that is missing, empty or older than the svg folder and is embedded
anyway; hostile words and ids that break out of an attribute; a guess page
that carries the answer key in an attribute; a shuffle that is the list
order in disguise; a card whose icon and input name two different meanings; a
printed contrast that is not the contrast of the colours the page draws; a
default page path that lands outside the project's scratch folder; an option
that swallows the next flag as its value; a size list that is huge, has
duplicates or sits on the cap.

Lists and pages are written under `tmp_path`; the shipped list is only read.
Tests that point the library at another list replace `iconlib.DEFAULT_LIST`
for the one test. The browser is replaced by a recorder in every test that
runs the command.
"""

import io
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import webbrowser
from contextlib import redirect_stderr, redirect_stdout
from html.parser import HTMLParser
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = CLI_DIR.parent.parent
sys.path.insert(0, str(CLI_DIR))

import iconlib  # noqa: E402

LAUNCHER = CLI_DIR / "compass"
THEMES = ("light", "dark")
SIZE_CAP = 512
SHAPES = {"path", "circle", "ellipse", "line", "polyline", "polygon", "rect"}
DARK_LUMINANCE = 0.179


# ---------------------------------------------------------------- helpers


class Scan(HTMLParser):
    """Every place a page can hold text: text, comments, attributes."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.places = []
        self.stack = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            self.places.append((f"<{tag} {name}>", value or "", tag, name))
        if tag not in ("meta", "input", "link", "br", "use", "circle",
                       "path", "rect", "line", "polyline", "polygon",
                       "ellipse"):
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        for name, value in attrs:
            self.places.append((f"<{tag} {name}>", value or "", tag, name))

    def handle_endtag(self, tag):
        if tag in self.stack:
            while self.stack and self.stack.pop() != tag:
                pass

    def handle_data(self, data):
        where = self.stack[-1] if self.stack else "document"
        self.places.append((f"text in <{where}>", data, where, None))

    def handle_comment(self, data):
        self.places.append(("comment", data, "#comment", None))


def scan(page):
    parser = Scan()
    parser.feed(page)
    parser.close()
    return parser.places


class Card(HTMLParser):
    """Each `<li class="card">` of a guess page: its drawn icon and input."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cards = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "section" and "data-theme" in attrs:
            self.theme = attrs["data-theme"]
        if tag == "li" and "card" in (attrs.get("class") or "").split():
            self.current = {"theme": getattr(self, "theme", None),
                            "svgs": [], "inputs": [], "uses": []}
            self.cards.append(self.current)
        elif self.current is not None:
            if tag == "svg" and "data-icon" in attrs:
                self.current["svgs"].append(attrs)
            elif tag == "input":
                self.current["inputs"].append(attrs)
            elif tag == "use":
                self.current["uses"].append(attrs)

    handle_startendtag = handle_starttag


def read_cards(page):
    parser = Card()
    parser.feed(page)
    parser.close()
    return parser.cards


def read_meanings():
    return iconlib.load()


def icon_meanings():
    return [m for m in read_meanings() if m.get("icon")]


def squash(text):
    return " ".join(re.split(r"[\s_-]+", text.lower())).strip()


def has_word(haystack, word):
    return re.search(rf"(?<![a-z0-9]){re.escape(squash(word))}(?![a-z0-9])",
                     squash(haystack)) is not None


def run_icons(args):
    from commands import icons

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = icons.run(args)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def guard_browser(monkeypatch):
    calls = []

    def record(name):
        def recorder(*args, **kwargs):
            calls.append((name, args, kwargs))
            return True
        return recorder

    for name in ("open", "open_new", "open_new_tab"):
        monkeypatch.setattr(webbrowser, name, record(f"webbrowser.{name}"))
    monkeypatch.setattr(os, "startfile", record("os.startfile"),
                        raising=False)
    monkeypatch.setattr(os, "system", record("os.system"))

    class Dummy:
        returncode = 0

        def __init__(self, *args, **kwargs):
            pass

        def communicate(self, *args, **kwargs):
            return ("", "")

        def wait(self, *args, **kwargs):
            return 0

    def launch(*args, **kwargs):
        calls.append(("subprocess.Popen", args, kwargs))
        return Dummy()

    monkeypatch.setattr(subprocess, "Popen", launch)
    return calls


@pytest.fixture
def fresh_meaning_table():
    """Drop any cached meaning table around a test that swaps the list."""
    def clear():
        table = getattr(iconlib, "_meaning_table", None)
        if table is not None and hasattr(table, "cache_clear"):
            table.cache_clear()
    clear()
    yield
    clear()


def write_list(folder, entries):
    """Write a meaning list with the shipped svg folder beside it; point
    `iconlib.DEFAULT_LIST` at it is left to the caller."""
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copytree(CLI_DIR / "icons" / "svg", folder / "svg",
                    dirs_exist_ok=True)
    lines = ["meanings:"]
    for entry in entries:
        lines += [f'  - id: "{entry["id"]}"', f'    word: "{entry["word"]}"',
                  f'    icon: "{entry["icon"]}"', "    shows: []",
                  "    terminal: null"]
    path = folder / "meanings.yaml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ------------------------------------------------ colour and CSS helpers


NAMED = {"white": (255, 255, 255), "black": (0, 0, 0)}


def css_vars_and_rules(page):
    style = re.search(r"<style>(.*?)</style>", page, re.S).group(1)
    style = re.sub(r"/\*.*?\*/", "", style, flags=re.S)
    rules = {}
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", style):
        decls = {}
        for part in body.split(";"):
            name, colon, value = part.partition(":")
            if colon:
                decls[name.strip()] = value.strip()
        for one in selector.split(","):
            rules.setdefault(one.strip(), {}).update(decls)
    return rules


def substitute(value, variables):
    for _ in range(5):
        match = re.search(r"var\(\s*(--[\w-]+)\s*\)", value)
        if not match:
            break
        value = value.replace(match.group(0), variables[match.group(1)])
    return value


def parse_colour(text):
    text = text.strip().lower()
    if text in NAMED:
        return NAMED[text]
    match = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})", text)
    if match:
        digits = match.group(1)
        if len(digits) == 3:
            digits = "".join(c * 2 for c in digits)
        return tuple(int(digits[i:i + 2], 16) for i in (0, 2, 4))
    match = re.fullmatch(r"rgba?\(\s*(\d+)[ ,]+(\d+)[ ,]+(\d+).*\)", text)
    if match:
        return tuple(int(g) for g in match.groups())
    raise AssertionError(f"cannot evaluate the colour {text!r}")


def luminance(rgb):
    channels = []
    for value in rgb:
        value /= 255
        channels.append(value / 12.92 if value <= 0.03928
                        else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def ratio(first, second):
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def rule_colour(rules, selector, prop, variables, inherit=None):
    declared = rules.get(selector, {}).get(prop)
    if declared is None and prop == "background":
        declared = rules.get(selector, {}).get("background-color")
    if declared is None:
        return inherit
    return parse_colour(substitute(declared, variables))


# ------------------------------------------------- 1. the page frame


def test_page_frame_is_dark_and_only_the_light_half_is_light():
    """Adversarial where: a page with a white background is refused;
    a body, heading, intro or save bar left light grey or white around the
    two halves puts a light page around the dark half. The body background
    must be dark, the heading and intro readable on it (4.5 to 1), the save
    bar (when styled) dark, and only the half named light may be light."""
    page = iconlib.build_sheet(guess=True)
    rules = css_vars_and_rules(page)
    variables = {name: value for name, value in rules.get(":root", {}).items()
                 if name.startswith("--")}
    problems = []
    body = rule_colour(rules, "body", "background", variables)
    if body is None:
        pytest.fail("the page sets no background on body")
    if luminance(body) > DARK_LUMINANCE:
        problems.append(f"body background {body} is not dark "
                        f"(luminance {luminance(body):.2f})")
    ink = rule_colour(rules, "body", "color", variables)
    heading = rule_colour(rules, "h1", "color", variables, inherit=ink)
    intro = rule_colour(rules, ".intro", "color", variables, inherit=ink)
    for label, colour in (("heading", heading), ("intro", intro)):
        if colour is None:
            problems.append(f"{label} has no colour")
        elif ratio(colour, body) < 4.5:
            problems.append(f"{label} {colour} on body {body} is "
                            f"{ratio(colour, body):.1f} to 1, under 4.5")
    bar = rule_colour(rules, ".bar", "background", variables)
    if bar is not None and luminance(bar) > DARK_LUMINANCE:
        problems.append(f"save bar background {bar} is light")
    light_bg = parse_colour(rules['[data-theme="light"]']["--bg"])
    dark_bg = parse_colour(rules['[data-theme="dark"]']["--bg"])
    if luminance(light_bg) < 0.5:
        problems.append(f"the light half's background {light_bg} is not light")
    if luminance(dark_bg) > DARK_LUMINANCE:
        problems.append(f"the dark half's background {dark_bg} is not dark")
    assert not problems, "\n".join(problems)


# -------------------------------------- 2. a sitting reaches a saved file


def run_browser_save(tmp_path, page):
    """Run the page's own script under node with a stub of the DOM, fill
    each input, click Save and return the downloaded file's name and text."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    inputs = []
    for card in read_cards(page):
        for field in card["inputs"]:
            inputs.append({"meaning": field["data-meaning"],
                           "size": field["data-size"],
                           "scale": field["data-scale"],
                           "half": field["data-half"]})
    script = re.findall(r"<script>(.*?)</script>", page, re.S)[-1]
    work = tmp_path / "browser"
    work.mkdir()
    (work / "script.js").write_text(script, encoding="utf-8")
    (work / "inputs.json").write_text(json.dumps(inputs), encoding="utf-8")
    (work / "run.js").write_text("""
const fs = require("fs");
const inputs = JSON.parse(fs.readFileSync(process.argv[2] + "/inputs.json", "utf8"));
const src = fs.readFileSync(process.argv[2] + "/script.js", "utf8");
const handlers = {};
let blob = null;
const link = { click() {}, remove() {} };
const nodes = inputs.map((entry, i) => ({
  dataset: { meaning: entry.meaning, size: entry.size, scale: entry.scale, half: entry.half },
  value: "guess " + i + " \\u00e9",
  parentNode: { classList: { toggle() {} } },
  addEventListener() {},
}));
const document = {
  querySelectorAll() { return nodes; },
  getElementById(id) {
    return { textContent: "", addEventListener(type, fn) { handlers[id] = fn; } };
  },
  createElement() { return link; },
  body: { appendChild() {} },
};
const fakeUrl = { createObjectURL(b) { blob = b; return "blob:x"; } };
new Function("document", "URL", src)(document, fakeUrl);
handlers.save();
blob.text().then((text) => {
  fs.writeFileSync(process.argv[2] + "/" + link.download, text, "utf8");
  console.log(link.download);
});
""", encoding="utf-8")
    done = subprocess.run([node, str(work / "run.js"), str(work)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    name = done.stdout.strip()
    return name, (work / name).read_text(encoding="utf-8"), len(inputs)


def make_project(tmp_path):
    project = tmp_path / "project"
    (project / ".compass").mkdir(parents=True)
    return project


def vault_files(project):
    return {p for p in (project / ".compass").rglob("*") if p.is_file()}


def test_a_sitting_reaches_a_saved_file_under_the_project(
        tmp_path, monkeypatch):
    """Adversarial where: the guess page's Save button downloads
    `icon-guesses-<time>.json` and nothing reads it back, so
    `save_guesses` has no caller and the five-person round has no file under
    the project to read. The guess mode saves what the person types for
    each meaning, one file per sitting: the download made by the page's own
    script must go through `compass icons guesses <file>` and come out as
    one new file under the project's vault holding every answer with its
    meaning, size, scale and typed text, and the usage must name the
    command."""
    page = iconlib.build_sheet(guess=True, sizes=[10, 12])
    name, text, count = run_browser_save(tmp_path, page)
    assert re.fullmatch(r"icon-guesses-\d{8}T\d{6}\.json", name), name
    download = tmp_path / name
    download.write_text(text, encoding="utf-8")
    code, out, err = run_icons(["--help"])
    assert "guesses" in out, "usage does not name a way to store a download"
    project = make_project(tmp_path)
    before = vault_files(project)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    monkeypatch.chdir(project)
    code, out, err = run_icons(["guesses", str(download)])
    assert code == 0, out + err
    created = vault_files(project) - before
    assert len(created) == 1, sorted(str(p) for p in created)
    saved = json.loads(next(iter(created)).read_text(encoding="utf-8"))
    rows = saved["answers"] if isinstance(saved, dict) else saved
    sent = json.loads(text)["answers"]
    assert len(rows) == count == len(sent)
    key = lambda r: (r["meaning"], r["size"], r["scale"], r.get("theme"))
    assert sorted(rows, key=key) == sorted(sent, key=key)
    assert {r["size"] for r in rows} == {10, 12}
    assert any("\u00e9" in r["guess"] for r in rows)


@pytest.mark.parametrize("name, damage", [
    ("a row with no size", lambda rows: rows[3].pop("size")),
    ("a meaning the list does not hold",
     lambda rows: rows[3].update(meaning="no-such-meaning")),
    ("a scale of 3", lambda rows: rows[3].update(scale=3)),
    ("no rows at all", lambda rows: rows.clear()),
], ids=lambda value: value if isinstance(value, str) else "")
def test_a_damaged_download_is_refused_and_nothing_is_stored(
        tmp_path, monkeypatch, name, damage):
    """Adversarial where: a downloaded file edited or cut short (one bad row
    among good ones, a meaning nobody defined, a scale the page never draws,
    an empty sitting) that is stored anyway puts a row into the round that
    cannot be placed on an icon; the command must exit 1, say why on stderr,
    leave the vault unchanged and not end in a traceback."""
    page = iconlib.build_sheet(guess=True)
    rows = []
    for card in read_cards(page)[:12]:
        field = card["inputs"][0]
        rows.append({"meaning": field["data-meaning"],
                     "size": int(field["data-size"]),
                     "scale": int(field["data-scale"]),
                     "theme": field["data-half"], "guess": "something"})
    damage(rows)
    download = tmp_path / "icon-guesses-20260101T000000.json"
    download.write_text(json.dumps({"saved": "2026-01-01T00:00:00Z",
                                    "answers": rows}), encoding="utf-8")
    project = make_project(tmp_path)
    before = vault_files(project)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    monkeypatch.chdir(project)
    code, out, err = run_icons(["guesses", str(download)])
    assert code == 1, f"{name}: exit {code}\n{out}{err}"
    assert err.strip() and "Traceback" not in err, err
    assert vault_files(project) == before


def test_save_guesses_refuses_answers_that_cannot_be_placed(tmp_path):
    """Adversarial where: `save_guesses` writes any meaning text, any scale
    and an empty list, so a typo in a hand-built answer or a download with
    no rows becomes a file in the round. Each row must raise and leave the
    folder empty: a meaning absent from the list, a meaning with no icon (the
    guess page never draws it), a scale of 3, a bool size and no answers at
    all."""
    good = {"meaning": "note", "size": 12, "scale": 1, "guess": "bubble"}
    rows = {
        "unknown meaning": [dict(good, meaning="not-a-meaning")],
        "word-only meaning": [dict(good, meaning="confidence-high")],
        "bare file stem": [dict(good, meaning="lock")],
        "scale 3": [dict(good, scale=3)],
        "bool size": [dict(good, size=True)],
        "no answers": [],
    }
    problems = []
    for name, answers in rows.items():
        folder = tmp_path / name.replace(" ", "-")
        folder.mkdir()
        try:
            iconlib.save_guesses(folder, answers)
        except (ValueError, TypeError, LookupError):
            pass
        else:
            problems.append(f"{name}: written")
        if list(folder.iterdir()):
            problems.append(f"{name}: left a file behind")
    assert not problems, "\n".join(problems)


# ------------------------------------------- 3. a missing or stale sprite


def shipped_sprite():
    return iconlib.SPRITE_FILE.read_bytes().decode("utf-8")


def sprite_cases(tmp_path):
    base = shipped_sprite()
    cases = {}
    cases["file missing"] = None
    cases["file empty"] = ""
    cases["sprite with no symbol"] = re.sub(r"<symbol.*?</symbol>", "", base,
                                            flags=re.S)
    cases["symbol for one icon removed"] = re.sub(
        r'<symbol id="compass-lock".*?</symbol>', "", base, flags=re.S)
    first_path = re.search(r'<symbol id="compass-lock".*?d="([^"]+)"', base,
                           re.S).group(1)
    cases["symbol drawn differently from its svg file"] = base.replace(
        first_path, first_path.replace("M", "M1", 1), 1)
    return cases


NAMES_OF_THE_BREAK = {
    "symbol for one icon removed": ("compass-lock", "lock"),
    "symbol drawn differently from its svg file": ("compass-lock", "lock"),
}


def test_a_missing_empty_or_stale_sprite_is_an_error_not_an_empty_sprite(
        tmp_path, monkeypatch, fresh_meaning_table):
    """Adversarial where: `sprite()` returns whatever the built file holds,
    so a deleted, emptied or out-of-date sprite is embedded and every
    `<use>` on the page draws nothing with no message. A sprite that is
    missing, empty, has no symbols, lacks the symbol of one icon, or draws
    one icon differently from its svg file must make `sprite()` (or
    `icon_id` of the affected meaning) raise, naming the cause; never
    return an empty or partial sprite."""
    problems = []
    for name, text in sprite_cases(tmp_path).items():
        target = tmp_path / f"{len(problems)}-sprite.svg"
        if text is not None:
            target.write_text(text, encoding="utf-8")
        monkeypatch.setattr(iconlib, "SPRITE_FILE", target)
        raised = None
        returned = None
        try:
            returned = iconlib.sprite()
            iconlib.icon_id("good" if "lock" not in name else "waiting-on-another-task")
        except Exception as error:  # noqa: BLE001 - any refusal counts
            raised = error
        if raised is None:
            problems.append(f"{name}: no error; sprite() returned "
                            f"{len(returned or '')} characters")
            continue
        wanted = NAMES_OF_THE_BREAK.get(name)
        if wanted and not any(word in str(raised) for word in wanted):
            problems.append(f"{name}: error does not name the symbol: "
                            f"{raised}")
    assert not problems, "\n".join(problems)


def test_sheet_with_a_broken_sprite_exits_1_writes_nothing_opens_nothing(
        tmp_path, monkeypatch, guard_browser, fresh_meaning_table):
    """Adversarial where: the command that builds the page from an empty
    sprite exits 0 with a page of blank icons and opens it in the browser;
    it must exit 1, say why on stderr without a traceback, write no page and
    open nothing."""
    empty = tmp_path / "sprite.svg"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setattr(iconlib, "SPRITE_FILE", empty)
    page = tmp_path / "sheet.html"
    code, out, err = run_icons(["sheet", "--out", str(page)])
    assert code == 1, out + err
    assert err.strip() and "Traceback" not in err
    assert not page.exists()
    assert guard_browser == []


# ----------------------------------------------------- 4. inline output


def test_inline_is_standalone_svg_holding_only_template_shapes():
    """Adversarial where: an inline icon that is not valid XML on its own,
    lacks the namespace (so it draws nothing outside HTML), carries an id
    (a second copy on one page then duplicates it), an event handler, a
    style, a link, a title or any element beyond the template's shapes
    would put markup into every page that pastes it; each meaning with an
    icon is parsed and its root attributes and children checked against the
    template."""
    import xml.etree.ElementTree as ElementTree

    allowed = {"xmlns", "width", "height", "viewBox", "fill", "stroke",
               "stroke-width", "stroke-linecap", "stroke-linejoin",
               "aria-hidden", "focusable"}
    problems = []
    for meaning in icon_meanings():
        text = iconlib.inline(meaning["id"], size=20)
        try:
            root = ElementTree.fromstring(text)
        except ElementTree.ParseError as error:
            problems.append(f"{meaning['id']}: not XML ({error})")
            continue
        label = meaning["id"]
        if root.tag != "{http://www.w3.org/2000/svg}svg":
            problems.append(f"{label}: root is {root.tag}")
        extra = set(root.attrib) - allowed
        if extra:
            problems.append(f"{label}: root attributes {sorted(extra)}")
        if "xmlns" not in text.split(">", 1)[0]:
            problems.append(f"{label}: no xmlns")
        for child in root:
            tag = child.tag.rpartition("}")[2]
            if tag not in SHAPES:
                problems.append(f"{label}: element <{tag}>")
            if set(child.attrib) & {"id", "style", "href"} or any(
                    a.startswith("on") for a in child.attrib):
                problems.append(f"{label}: <{tag}> {sorted(child.attrib)}")
        if text.count("<svg") != 1 or "<script" in text:
            problems.append(f"{label}: more than one svg or a script")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("size", [
    0, -1, True, False, 16.5, 16.0, "16", None, float("nan"),
    '16" onload="x', [16]])
def test_inline_refuses_a_size_that_is_not_a_whole_number_of_one_or_more(
        size):
    """Adversarial where: a size taken as text, float or bool would reach
    the `width` attribute unchanged (a quote in it breaks out of the
    attribute); each value must raise, and the boundary 1 must draw."""
    with pytest.raises((ValueError, TypeError)):
        iconlib.inline("note", size=size)
    assert 'width="1"' in iconlib.inline("note", size=1)


# ---------------------------------------- 5. hostile words and ids


def test_hostile_words_and_ids_stay_text_on_the_sheet_and_in_guess_mode(
        tmp_path, monkeypatch, fresh_meaning_table):
    """Adversarial where: a meaning word or id from a list holding `<`, a
    quote, `&amp;` or non-ASCII letters that is written into the page
    unescaped breaks out of its element or attribute (a script runs, an
    attribute ends early, an entity is decoded into another character) or
    is damaged on the way to disk. After parsing, every word must come back
    as its text, every id as its attribute, no element may appear that the
    template does not hold, and in guess mode no word may appear."""
    entries = [
        {"id": 'a\\"b', "word": "<script>alert(1)</script>", "icon": "lock.svg"},
        {"id": "x<y", "word": 'say \\"hi\\" & co', "icon": "check.svg"},
        {"id": "p&amp;q", "word": "caf\u00e9 \u6ce8\u610f", "icon": "info.svg"},
    ]
    ids = ['a"b', "x<y", "p&amp;q"]
    words = ["<script>alert(1)</script>", 'say "hi" & co', "caf\u00e9 \u6ce8\u610f"]
    monkeypatch.setattr(iconlib, "DEFAULT_LIST",
                        write_list(tmp_path / "list", entries))
    sheet = iconlib.build_sheet()
    problems = []
    texts = [p[1] for p in scan(sheet) if p[0].startswith("text in <span>")]
    for word in words:
        if word not in texts:
            problems.append(f"word {word!r} does not come back as text")
    if len(re.findall(r"<script", sheet)) != 1:
        problems.append("a script element other than the page's own")
    sheet_icons = {p[1] for p in scan(sheet) if p[3] == "data-icon"}
    guess = iconlib.build_sheet(guess=True)
    guess_meanings = {p[1] for p in scan(guess) if p[3] == "data-meaning"}
    guess_icons = {p[1] for p in scan(guess) if p[3] == "data-icon"}
    for label, found in (("sheet data-icon", sheet_icons),
                         ("guess data-icon", guess_icons),
                         ("guess data-meaning", guess_meanings)):
        if found != set(ids):
            problems.append(f"{label} is {sorted(found)}, expected "
                            f"{sorted(ids)}")
    if len(re.findall(r"<script", guess)) != 1:
        problems.append("guess page: a script element other than the page's")
    visible = " ".join(p[1] for p in scan(guess) if p[0].startswith("text in"))
    for word in words:
        if word in visible:
            problems.append(f"guess page shows the word {word!r}")
    assert not problems, "\n".join(problems)


# --------------------------------------------------- 6. guess mode


def test_guess_page_shows_no_meaning_word_or_id_in_text_a_person_sees_or_hears():
    """Adversarial where: a guess page that hides the words on screen but
    carries them in a text node, a `title`, `alt`, `aria-label`,
    `placeholder`, `value` or `name` attribute gives the answer to the person
    guessing, by eye or by screen reader (an `aria-describedby` target is a
    text node, so it is covered by the text rule). Plan: "no word appears on
    the page". The attributes `data-icon` and `data-meaning`, a symbol `id`
    and a `use` `href` may carry a meaning id: the page needs them to save
    each answer against its icon and a person guessing neither sees nor
    hears them."""
    page = iconlib.build_sheet(guess=True, sizes=[12])
    meanings = read_meanings()
    heard = {"title", "alt", "aria-label", "placeholder", "value", "name"}
    leaks = []
    for where, value, tag, name in scan(page):
        if tag == "#comment":
            continue
        if name is not None and name not in heard:
            continue
        for meaning in meanings:
            for label in (meaning["word"], meaning["id"]):
                if has_word(value, label):
                    leaks.append(f"{where}: {label!r}")
    assert not sorted(set(leaks)), "\n".join(sorted(set(leaks)))


def test_guess_shuffle_differs_per_sitting_and_is_not_the_list_order():
    """Adversarial where: a shuffle seeded the same way every sitting, or a
    list reversed, rotated or sorted, lets a guesser (or a second sitting)
    infer the meaning from the position of an icon; two pages built
    back to back must show different orders, and neither may equal the list
    order, its reverse, an alphabetical order by id or by word, or a
    rotation of the list."""
    listed = [m["id"] for m in icon_meanings()]
    shapes = {
        "list order": listed,
        "reversed": listed[::-1],
        "by id": sorted(listed),
        "by word": [m["id"] for m in sorted(icon_meanings(),
                                            key=lambda m: m["word"])],
    }
    for turn in range(1, len(listed)):
        shapes[f"rotated {turn}"] = listed[turn:] + listed[:turn]
    orders = []
    for _ in range(2):
        order = []
        for card in read_cards(iconlib.build_sheet(guess=True)):
            if card["theme"] != "light":
                continue
            meaning = card["inputs"][0]["data-meaning"]
            if meaning not in order:
                order.append(meaning)
        orders.append(order)
    assert orders[0] != orders[1], "two sittings show the same order"
    problems = [f"sitting {number} follows {name}"
                for number, order in enumerate(orders, 1)
                for name, shape in shapes.items() if order == shape]
    assert not problems, "\n".join(problems)


def test_every_guess_card_pairs_its_icon_with_its_own_meaning_and_size():
    """Adversarial where: shuffling the drawn icons apart from their inputs
    saves a person's answer against another meaning or size; in each card
    of a `--sizes 10,12` page the drawn icon, the input and the symbol the
    icon uses must name the same meaning, size, scale and half, and every
    meaning, size, scale and half must appear exactly once."""
    page = iconlib.build_sheet(guess=True, sizes=[10, 12])
    cards = read_cards(page)
    problems, seen = [], []
    for card in cards:
        if len(card["svgs"]) != 1 or len(card["inputs"]) != 1:
            problems.append(f"card with {len(card['svgs'])} icons and "
                            f"{len(card['inputs'])} inputs")
            continue
        svg, field = card["svgs"][0], card["inputs"][0]
        for icon_key, input_key in (("data-icon", "data-meaning"),
                                    ("data-size", "data-size"),
                                    ("data-scale", "data-scale")):
            if svg[icon_key] != field[input_key]:
                problems.append(f"icon {icon_key}={svg[icon_key]!r}, input "
                                f"{input_key}={field[input_key]!r}")
        if field["data-half"] != card["theme"]:
            problems.append(f"input half {field['data-half']} in the "
                            f"{card['theme']} half")
        if card["uses"][0]["href"] != "#" + iconlib.icon_id(
                field["data-meaning"]):
            problems.append(f"{field['data-meaning']} draws "
                            f"{card['uses'][0]['href']}")
        seen.append((field["data-meaning"], field["data-size"],
                     field["data-scale"], field["data-half"]))
    expected = {(m["id"], str(s), str(k), t) for m in icon_meanings()
                for s in (10, 12) for k in (1, 2) for t in THEMES}
    if sorted(seen) != sorted(expected):
        problems.append(f"{len(seen)} cards, expected {len(expected)} "
                        f"distinct")
    assert not problems, "\n".join(problems[:20])


# ------------------------------------------------------- 7. sizes


@pytest.mark.parametrize("text, expected", [
    ("14,14", {14}),
    ("14, 16", {14, 16}),
    (" 14 ,16 ", {14, 16}),
    ("16,14,16,14", {14, 16}),
    ("1", {1}),
    (str(SIZE_CAP), {SIZE_CAP}),
], ids=["duplicate", "space after comma", "spaces around", "interleaved "
        "duplicates", "smallest", "at the cap"])
def test_sheet_accepts_these_size_lists_and_draws_each_size_once(
        tmp_path, guard_browser, text, expected):
    """Adversarial where: a duplicate size drawn twice (a second column of
    the same icons), a space that makes a legal size illegal, or the cap
    itself refused; each written page must hold each size once at 1x and 2x
    in both halves."""
    page = tmp_path / "sheet.html"
    code, out, err = run_icons(["sheet", "--sizes", text, "--out", str(page),
                                "--no-open"])
    assert code == 0, out + err
    cells = [p for p in scan(page.read_text(encoding="utf-8"))
             if p[3] == "data-size" and p[2] == "svg"]
    count = len(icon_meanings())
    assert len(cells) == count * len(expected) * 2 * 2
    assert {int(c[1]) for c in cells} == expected


@pytest.mark.parametrize("text", [
    str(SIZE_CAP + 1), "99999999999999999999", "14.5", "14,", ",14", "14,,16",
    "1e3", "0x10", "+14", "-0", "\u0661\u0662", "14 16", "  ", "14;16"])
def test_sheet_refuses_these_size_lists_and_writes_nothing(
        tmp_path, guard_browser, text):
    """Adversarial where: sizes above the cap, past an integer limit, with
    decimals, empty members, an exponent, hex, a sign, non-ASCII digits or a
    wrong separator accepted or ended in a traceback; each must exit 1 with
    a message naming sizes, write no page and open nothing."""
    page = tmp_path / "sheet.html"
    code, out, err = run_icons(["sheet", "--sizes", text, "--out", str(page)])
    assert code == 1, out + err
    assert "size" in err.lower() and "Traceback" not in err, err
    assert not page.exists()
    assert guard_browser == []


def test_a_long_size_list_builds_every_cell_and_each_size_pair_once():
    """Adversarial where: a long list of sizes (300 of them) that is
    truncated, slows to a crawl or repeats a cell would give a sheet that
    lies about what it shows; the page must hold icons x sizes x 2 scales x
    2 halves cells, all distinct."""
    sizes = list(range(1, 301))
    page = iconlib.build_sheet(sizes=sizes)
    keys = [(p[1]) for p in scan(page) if p[3] == "data-size" and p[2] == "svg"]
    assert len(keys) == len(icon_meanings()) * len(sizes) * 2 * 2


# ------------------------------------------------------- 8. contrast


@pytest.mark.parametrize("colors", [
    None,
    {"light": {"foreground": "#336699", "background": "#FFEEDD"}},
    {"dark": {"foreground": "#AABBCC", "background": "#112233"}},
    {"light": {"foreground": "#7a7a7a", "background": "#ffffff"},
     "dark": {"foreground": "#666666", "background": "#000000"}},
], ids=["defaults", "light uppercase", "dark uppercase", "both"])
def test_the_printed_contrast_is_that_of_the_colours_the_page_draws(colors):
    """Adversarial where: a contrast printed from the inputs while the
    page's styles draw the icons and the half in other colours (a template
    colour that ignores the inputs) tells a person an icon passes when it
    does not. For each half the colours are read from the page's own
    styles, the icon colour and half background are resolved the way a
    browser would, the ratio is recomputed, and it must equal the printed
    number to two decimals and the recorded foreground and background."""
    page = iconlib.build_sheet(colors=colors)
    rules = css_vars_and_rules(page)
    problems = []
    for theme in THEMES:
        variables = {k: v for k, v in rules[f'[data-theme="{theme}"]'].items()
                     if k.startswith("--")}
        icon = rule_colour(rules, "svg[data-icon]", "color", variables)
        ground = rule_colour(rules, ".half", "background", variables)
        if icon is None or ground is None:
            problems.append(f"{theme}: the styles do not set the icon colour "
                            f"or the half background")
            continue
        half = re.search(
            rf'<section class="half" data-theme="{theme}".*?</section>',
            page, re.S).group(0)
        printed = float(re.search(r'data-contrast="([\d.]+)"', half).group(1))
        shown = re.search(r"<b>([\d.]+) to 1</b>", half).group(1)
        want = ratio(icon, ground)
        if abs(printed - want) > 0.0051 or shown != f"{printed:.2f}":
            problems.append(f"{theme}: printed {printed} / {shown}, the "
                            f"styles draw {want:.3f}")
        recorded = (parse_colour(re.search(r'data-foreground="([^"]+)"',
                                           half).group(1)),
                    parse_colour(re.search(r'data-background="([^"]+)"',
                                           half).group(1)))
        if recorded != (icon, ground):
            problems.append(f"{theme}: recorded colours {recorded} differ "
                            f"from the drawn {(icon, ground)}")
    assert not problems, "\n".join(problems)


def test_colour_forms_are_read_the_same_or_refused_never_misread():
    """Adversarial where: `#FFF` read as black or as a different grey,
    `#FFFFFF80` read with its alpha dropped (white on white then prints
    21 to 1 for a half that is half see-through), or an uppercase colour
    that differs from its lowercase twin would print a contrast the eye does
    not see. A form is either read as the same ratio as its six-digit
    lowercase twin or refused with ValueError; alpha and non-hex forms must
    be refused or blended, never ignored."""
    black = "#000000"
    twin = iconlib.contrast_ratio("#ffffff", black)
    assert abs(iconlib.contrast_ratio("#FFFFFF", black) - twin) < 1e-9
    assert abs(iconlib.contrast_ratio("#FfFfFf", black) - twin) < 1e-9
    try:
        short = iconlib.contrast_ratio("#fff", black)
    except ValueError:
        pass
    else:
        assert abs(short - twin) < 1e-9, f"#fff read as {short}"
    for form in ("#ffffff80", "#ffffff00", "rgba(255,255,255,0.5)",
                 "white", "#ggg", "ffffff", "#fffffff", ""):
        try:
            got = iconlib.contrast_ratio(form, black)
        except ValueError:
            continue
        assert abs(got - twin) > 1e-9 or form == "white", (
            f"{form!r} read as opaque white: {got}")


def test_a_misspelt_colour_key_or_half_is_refused_not_dropped():
    """Adversarial where: `{"light": {"foregroud": "#000000"}}` merged
    into the pair and then ignored leaves the default colours in place and
    the person reading a contrast of colours they never asked for; an
    unknown key, a half that is not a map and an unknown half must each
    raise ValueError."""
    rows = {
        "misspelt key": {"light": {"foregroud": "#000000"}},
        "unknown half": {"sepia": {"foreground": "#000000"}},
        "half is not a map": {"light": "#000000"},
    }
    problems = []
    for name, colors in rows.items():
        try:
            iconlib.build_sheet(colors=colors)
        except (ValueError, TypeError, AttributeError) as error:
            if not isinstance(error, ValueError):
                problems.append(f"{name}: raised {type(error).__name__}, "
                                f"not ValueError")
        else:
            problems.append(f"{name}: accepted")
    assert not problems, "\n".join(problems)


# -------------------------------------- 9. where the page is written


def test_default_page_lands_under_the_project_scratch_folder_not_in_plugin(
        tmp_path, monkeypatch, guard_browser):
    """Adversarial where: with no `--out` the page is written into the
    system temp folder (found by nobody, gone on reboot) or into the plugin
    tree (which ships to users); it must land under `<project>/.compass/tmp/`
    of the project the command runs in, and the printed `wrote` path must
    name the file that exists, for the sheet and for `--guess`."""
    project = make_project(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    monkeypatch.chdir(project)
    scratch = (project / ".compass" / "tmp").resolve()
    problems = []
    for flags in ([], ["--guess"]):
        code, out, err = run_icons(["sheet", "--no-open", *flags])
        assert code == 0, out + err
        match = re.search(r"wrote (.+)", out)
        assert match, out
        path = Path(match.group(1).strip()).resolve()
        if not path.is_file():
            problems.append(f"{flags}: {path} does not exist")
        if scratch not in path.parents:
            problems.append(f"{flags}: {path} is not under {scratch}")
        if (REPO_ROOT / "plugin").resolve() in path.parents:
            problems.append(f"{flags}: {path} is inside plugin/")
    assert not problems, "\n".join(problems)


def test_an_option_never_takes_the_next_flag_as_its_value(
        tmp_path, monkeypatch, guard_browser):
    """Adversarial where: `sheet --out --no-open` reads `--no-open` as the
    file name, writes a file called `--no-open` into the working folder and
    opens the browser anyway; an option with a missing value (the next
    token is another flag, or the list ends) must exit 1 with a message,
    write nothing and open nothing."""
    monkeypatch.chdir(tmp_path)
    problems = []
    for args in (["sheet", "--out", "--no-open"], ["sheet", "--out"],
                 ["sheet", "--sizes"], ["sheet", "--sizes", "--guess"],
                 ["sheet", "--out", "--guess", "--no-open"]):
        code, out, err = run_icons(args)
        if code != 1:
            problems.append(f"{args}: exit {code}")
    leftovers = sorted(p.name for p in tmp_path.iterdir())
    if leftovers:
        problems.append(f"files written: {leftovers}")
    if guard_browser:
        problems.append(f"browser opened {len(guard_browser)} time(s)")
    assert not problems, "\n".join(problems)


def test_the_opened_address_is_the_page_written_even_with_odd_characters(
        tmp_path, monkeypatch, guard_browser):
    """Adversarial where: a folder holding a space, `#`, `%` and non-ASCII
    letters turns the opened address into another file or a fragment; the
    one open call must carry a file address that reads back to exactly the
    page written, and a browser that reports failure must leave exit 0
    with the page's path on stderr (the page exists)."""
    folder = tmp_path / "a b#c%d \u00e9\u6ce8"
    page = folder / "sheet.html"
    code, out, err = run_icons(["sheet", "--out", str(page)])
    assert code == 0, out + err
    assert len(guard_browser) == 1, guard_browser
    address = guard_browser[0][1][0]
    assert address.startswith("file:///"), address
    path = urllib.request.url2pathname(address[len("file:"):])
    assert Path(path).resolve() == page.resolve()
    guard_browser.clear()
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: False)
    code, out, err = run_icons(["sheet", "--out", str(page)])
    assert code == 0 and page.exists(), out + err
    assert str(page.name) in err or str(page.name) in out
    assert "Traceback" not in err


def test_out_naming_a_folder_or_a_file_under_a_file_exits_1_without_opening(
        tmp_path, guard_browser):
    """Adversarial where: `--out` naming an existing folder, or a path whose
    parent is a file, must end in a message and exit 1 rather than a
    traceback or a browser pointed at nothing."""
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    folder = tmp_path / "folder"
    folder.mkdir()
    problems = []
    for name, target in (("a folder", folder),
                         ("under a file", blocker / "sheet.html")):
        code, out, err = run_icons(["sheet", "--out", str(target)])
        if code != 1 or not err.strip() or "Traceback" in err:
            problems.append(f"{name}: exit {code}, stderr {err!r}")
    if guard_browser:
        problems.append("the browser was opened")
    assert not problems, "\n".join(problems)


# ------------------------------ 10. the command line as a person meets it


def run_launcher(*args):
    return subprocess.run([sys.executable, str(LAUNCHER), *args],
                          capture_output=True, text=True, cwd=REPO_ROOT,
                          timeout=120)


def test_build_check_passes_and_the_bare_command_lists_the_icon_subcommands():
    """Adversarial where: a change to the library that leaves the built
    outputs drifting from the svg folder (`build --check` exits 1), or a
    new subcommand that works but is missing from the one-line description
    people read in the bare `compass` listing, where nobody learns that
    `sheet` exists; the check must exit 0 and the icons entry of the listing
    must name `sheet` and `build`."""
    check = run_launcher("icons", "build", "--check")
    assert check.returncode == 0, check.stdout + check.stderr
    bare = run_launcher()
    lines = bare.stdout.splitlines()
    start = next(i for i, line in enumerate(lines)
                 if re.match(r"\s{2,}icons\s", line))
    block = [lines[start]]
    for line in lines[start + 1:]:
        if re.match(r"\s{2,}\S+\s{2,}\S", line) or not line.strip():
            break
        block.append(line)
    text = " ".join(block)
    missing = [word for word in ("sheet", "build") if word not in text]
    assert not missing, f"the icons entry does not name {missing}: {text}"
