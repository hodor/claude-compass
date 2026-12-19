"""Adversarial tests for the meaning list, its loader and the icon file check.

The expected meanings, places and terminal characters below (`PLAN_*`) are
the meaning table the icon module ships.

Adversarial themes: a shipped list that drifts from that table (a meaning
missing or extra, a place that no longer points at the text it names, a
terminal character on a meaning the table gives none), a loader that turns a
file it cannot read into an empty list instead of a refusal, an icon path
that leaves the icon folder or matches only on a case-insensitive disk, a
list command that ends in a traceback on a list `load` accepted, an SVG check
that trusts an element's local name but not its namespace, one blind to
document-level constructs a parser drops, one that raises on an XML
declaration it cannot decode, and command output that carries an absolute
path from the person's disk.

Lists and SVG files are written under `tmp_path`; the shipped list is read
only by the tests that pin it against the table. Tests that point the
commands at a temporary list or icon folder do so by replacing
`iconlib.DEFAULT_LIST` and `iconlib.ICONS_DIR` for the one test.
"""

import io
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = CLI_DIR.parent.parent
sys.path.insert(0, str(CLI_DIR))

import iconlib  # noqa: E402

LAUNCHER = CLI_DIR / "compass"

ROOT_OPEN = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
    'viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linecap="round" stroke-linejoin="round">'
)
CIRCLE = '<circle cx="12" cy="12" r="10"/>'

PLAN_ICON_WORDS = {
    "review", "view", "waiting on you", "approved", "needs changes", "note",
    "needs research", "just an idea", "done", "current", "ready",
    "waiting on another task", "intent only", "good", "bad", "resolved",
    "passed", "warning", "failed", "info", "minimize", "select",
    "open in your Markdown editor", "previous slide", "next slide", "what changed",
}
PLAN_WORD_ONLY_WORDS = {
    "confidence high", "confidence medium", "confidence low", "read",
    "unread", "added line", "removed line",
}
PLAN_TERMINAL_WORDS = {"passed", "warning", "failed", "info"}

OBSIDIAN = "plugin/obsidian/compass-review"
VSCODE = "plugin/vscode/compass-review"


def place(path, snippet):
    """A place as the list writes it: the file and a snippet of its text."""
    return f"{path}: {snippet}"


# (meaning word, place, text the table quotes at that place)
PLAN_PLACES = [
    ("review", place(f"{OBSIDIAN}/main.js", 'review: "compass-circle-check"'), "circle-check"),
    ("review", place(f"{VSCODE}/package.json", '"icon": "media/icon.svg"'), "media/icon.svg"),
    ("view", place(f"{OBSIDIAN}/main.js", 'view: "compass-layout-dashboard"'), "layout-dashboard"),
    ("view", place(f"{OBSIDIAN}/main.js", 'this.addRibbonIcon(ICON.view,'), "ICON.view"),
    ("waiting on you", place(f"{OBSIDIAN}/main.js", 'text: "Reviews waiting on you"'), "Reviews waiting on you"),
    ("waiting on you", place(f"{VSCODE}/package.json", '"name": "Reviews waiting on you"'), "Reviews waiting on you"),
    ("waiting on you", place(f"{OBSIDIAN}/main.js", 'text: "Waits on you"'), "Waits on you"),
    ("approved", place(f"{OBSIDIAN}/main.js", '[["approved", "Approve"]'), "Approve"),
    ("approved", place(f"{OBSIDIAN}/main.js", 'state.sent ? `sent:'), "approved"),
    ("approved", place(f"{VSCODE}/media/card.js", 'iconWord(sentMark, approved ? "compass-thumbs-up"'), "approved"),
    ("approved", place(f"{OBSIDIAN}/main.js", 'const agree = buttons.createEl("button", { text: "Agree" });\n      withIcon(agree, ICON.approved);\n      const change = buttons.createEl("button", { text: "Change" });\n      withIcon(change, ICON.needsChanges);\n      const note = act.createEl("textarea", {\n        cls: "compass-choice-note"'), "Agree"),
    ("approved", place(f"{OBSIDIAN}/main.js", 'const agree = buttons.createEl("button", { text: "Agree" });\n    withIcon(agree, ICON.approved);\n    const change = buttons.createEl("button", { text: "Change" });\n    withIcon(change, ICON.needsChanges);\n    const note = act.createEl("textarea", {\n      cls: "compass-decision-note"'), "Agree"),
    ("note", place(f"{OBSIDIAN}/main.js", '"1 note" : "no note"'), "1 note"),
    ("note", place(f"{VSCODE}/media/card.js", 'if (f.hasNote) iconWord(count'), "1 note"),
    ("confidence high", place(f"{OBSIDIAN}/main.js", 'const CONFIDENCES ='), "high"),
    ("read", place(f"{OBSIDIAN}/main.js", 'state.read ? "read" : "unread"'), "unread"),
    ("passed", place("plugin/cli/commands/doctor.py", 'OK, WARN, FAIL ='), "OK"),
    ("passed", place("plugin/cli/commands/coverage.py", 'verdict = "PASS"'), "PASS"),
    ("failed", place("plugin/cli/commands/doctor.py", 'OK, WARN, FAIL ='), "FAIL"),
    ("failed", place("plugin/cli/commands/coverage.py", 'verdict = "PASS"'), "FAIL"),
    ("warning", place("plugin/cli/commands/doctor.py", 'OK, WARN, FAIL ='), "WARN"),
    ("warning", place(f"{OBSIDIAN}/main.js", 'Compass could not read every decision'), "could not read every decision"),
    ("info", place(f"{OBSIDIAN}/main.js", 'text: "Open a document to see its view."'), "Open a document to see its view."),
    ("added line", place(f"{OBSIDIAN}/styles.css", '.compass-change-row.is-add::before {'), "is-add"),
    ("removed line", place(f"{OBSIDIAN}/styles.css", 'content: "-";'), '"-"'),
]


def name_cases(cases):
    """The first element of each `(name, ...)` case, as pytest ids."""
    return [case[0] for case in cases]


def write_list(directory, text, name="meanings.yaml"):
    path = Path(directory) / name
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return path


def write_svg(directory, name, text):
    path = Path(directory) / name
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return path


def run_icons(args):
    """Run `compass icons` in-process; return (exit code, stdout, stderr)."""
    from commands import icons

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = icons.run(args)
    return code, out.getvalue(), err.getvalue()


def run_launcher(args):
    return subprocess.run(
        [sys.executable, str(LAUNCHER), *args],
        capture_output=True, text=True, encoding="utf-8", timeout=60)


def read_shipped_entries():
    return iconlib.load(check_files=False)


def read_place_line(place):
    """The text of the line a place resolves to, or None when the place does
    not resolve to a line of a repo file."""
    try:
        file_name, number = iconlib.resolve_place(place, REPO_ROOT)
    except iconlib.IconListError:
        return None
    lines = (REPO_ROOT / file_name).read_text(encoding="utf-8").splitlines()
    index = number - 1
    return lines[index] if 0 <= index < len(lines) else None


def test_shipped_list_names_exactly_the_plan_meanings():
    """Adversarial where: a list with 19 or 21 icon meanings, a word-only
    meaning promoted to an icon (or an icon meaning demoted to a word), or a
    table meaning renamed, so a place downstream asks for a meaning the list
    does not hold."""
    entries = read_shipped_entries()
    with_icon = {e["word"] for e in entries if e.get("icon")}
    word_only = {e["word"] for e in entries if not e.get("icon")}
    assert len(entries) == len(PLAN_ICON_WORDS) + len(PLAN_WORD_ONLY_WORDS)
    assert with_icon == PLAN_ICON_WORDS
    assert word_only == PLAN_WORD_ONLY_WORDS


def test_shipped_places_name_real_lines_that_carry_the_planned_text():
    """Adversarial where: a place whose snippet no longer resolves, resolves
    to a line with other text, or whose file is gone, so a reader who jumps
    there finds nothing of the meaning. Each row is one place the table quotes."""
    by_word = {e["word"]: e for e in read_shipped_entries()}
    problems = []
    for word, place, anchor in PLAN_PLACES:
        if place not in by_word[word]["shows"]:
            problems.append(f"{word}: {place} is not listed")
            continue
        line = read_place_line(place)
        if line is None:
            problems.append(f"{word}: {place} does not exist")
        elif anchor not in line:
            problems.append(f"{word}: {place} lacks {anchor!r}: {line.strip()!r}")
    assert not problems, "\n".join(problems)


def test_every_listed_place_is_a_real_line_of_a_repo_file():
    """Adversarial where: a place with a backslash path, an absolute path, a
    missing file or a snippet that is absent or ambiguous, which no editor
    can open; checks every
    place of every meaning, not only those the table quotes."""
    problems = []
    for entry in read_shipped_entries():
        for place in entry.get("shows", []):
            if "\\" in place or Path(place.partition(": ")[0]).is_absolute():
                problems.append(f"{entry['id']}: {place} is not repo-relative")
            elif read_place_line(place) is None:
                problems.append(f"{entry['id']}: {place} is not a real line")
    assert not problems, "\n".join(problems)


def test_needs_changes_shows_wherever_approved_shows_a_verdict():
    """Adversarial where: the table puts needs changes "in the same places" as
    approved (the verdict buttons, the sent mark in both add-ons); a list
    that gives it only the button and the decision row leaves the sent mark
    of both add-ons without its icon."""
    by_word = {e["word"]: e for e in read_shipped_entries()}
    verdict_places = {
        place(f"{OBSIDIAN}/main.js", '[["approved", "Approve"]'),
        place(f"{OBSIDIAN}/main.js", 'state.sent ? `sent:'),
        place(f"{VSCODE}/media/card.js", 'iconWord(sentMark, approved ? "compass-thumbs-up"'),
    }
    missing = verdict_places - set(by_word["needs changes"]["shows"])
    assert not missing, f"needs changes lacks {sorted(missing)}"


def test_terminal_characters_exist_only_where_the_plan_gives_them():
    """Adversarial where: a terminal character on a meaning the table keeps as
    an icon or a word (so doctor starts printing it), a terminal entry with no
    plain fallback, or a fallback that is not plain ASCII and so fails on the
    console the fallback exists for."""
    problems = []
    for entry in read_shipped_entries():
        terminal = entry.get("terminal")
        if entry["word"] not in PLAN_TERMINAL_WORDS:
            if terminal:
                problems.append(f"{entry['id']} has a terminal character")
            continue
        if not terminal or not terminal.get("char"):
            problems.append(f"{entry['id']} has no terminal character")
            continue
        fallback = terminal.get("fallback")
        if not fallback or not fallback.isascii():
            problems.append(f"{entry['id']} fallback {fallback!r} is not ASCII")
        if len(terminal["char"]) != 1:
            problems.append(f"{entry['id']} char {terminal['char']!r} is not one character")
    assert not problems, "\n".join(problems)


LIST_HEAD = 'meanings:\n  - id: "a"\n    word: "A"\n    icon: null\n'


UNUSUAL_ENCODINGS = [
    ("byte-order mark", b"\xef\xbb\xbf" + LIST_HEAD.encode()),
    ("tab indentation", b'meanings:\n\t- id: "a"\n\t  word: "A"\n'),
    ("non-utf-8 bytes", b'meanings:\n  - id: "a"\n    word: "\xff\xfe"\n'),
]


@pytest.mark.parametrize(
    "name, payload", UNUSUAL_ENCODINGS, ids=name_cases(UNUSUAL_ENCODINGS))
def test_load_refuses_or_fully_reads_a_list_in_an_unusual_encoding(
        tmp_path, name, payload):
    """Adversarial where: a list whose first line is hidden by a byte-order
    mark, or whose entries use tabs, loads as an empty list with no error and
    every later check passes over nothing; a non-UTF-8 list escapes as a
    UnicodeDecodeError instead of the loader's own refusal. The loader must
    either return the one entry or raise IconListError."""
    path = write_list(tmp_path, payload)
    try:
        entries = iconlib.load(path)
    except iconlib.IconListError:
        return
    assert [e["id"] for e in entries] == ["a"], f"{name}: read as {entries!r}"


WRONG_TYPE_FIELDS = [
    ("icon as a list", '    icon: ["x.svg"]\n'),
    ("word as a list", '    icon: null\n    word: ["B"]\n'),
]


@pytest.mark.parametrize(
    "name, body", WRONG_TYPE_FIELDS, ids=name_cases(WRONG_TYPE_FIELDS))
def test_load_refuses_a_field_of_the_wrong_type_by_name(tmp_path, name, body):
    """Adversarial where: a word or icon that parses as a list reaches code
    that joins it to a path or strips it as text and raises TypeError; the
    loader owns the refusal and names the meaning."""
    (tmp_path / "svg").mkdir()
    text = 'meanings:\n  - id: "a"\n    word: "A"\n' + body
    path = write_list(tmp_path, text)
    with pytest.raises(iconlib.IconListError) as caught:
        iconlib.load(path)
    assert "a" in str(caught.value)


def test_load_keeps_each_icon_inside_the_svg_folder(tmp_path):
    """Adversarial where: an icon value that climbs out of the icon folder
    with `..`, or names an absolute path, passes the existence check because
    a file exists there, so the list can point a build at any file on disk."""
    (tmp_path / "svg").mkdir()
    outside = tmp_path / "outside.svg"
    outside.write_text("x")
    problems = []
    for name, icon in (
        ("parent folder", "../outside.svg"),
        ("backslash parent", "..\\outside.svg"),
        ("absolute path", outside.as_posix()),
    ):
        text = f'meanings:\n  - id: "a"\n    word: "A"\n    icon: "{icon}"\n'
        path = write_list(tmp_path, text.replace("\\", "\\\\"))
        try:
            iconlib.load(path)
        except iconlib.IconListError:
            continue
        problems.append(name)
    assert not problems, f"accepted: {problems}"


def test_load_matches_an_icon_file_by_exact_case(tmp_path):
    """Adversarial where: `X.svg` in the list and `x.svg` on disk passes on a
    case-insensitive disk (Windows, macOS) and fails on Linux, so a list that
    loads on the author's machine breaks the build on another."""
    (tmp_path / "svg").mkdir()
    (tmp_path / "svg" / "x.svg").write_text("x")
    text = 'meanings:\n  - id: "a"\n    word: "A"\n    icon: "X.svg"\n'
    with pytest.raises(iconlib.IconListError) as caught:
        iconlib.load(write_list(tmp_path, text))
    assert "X.svg" in str(caught.value)


def test_load_refuses_ids_that_differ_only_in_case(tmp_path):
    """Adversarial where: words collide case-insensitively but ids do not, so
    `Review` and `review` both load; the two ids name one file or one sprite
    symbol on a case-insensitive disk."""
    text = ('meanings:\n  - id: "review"\n    word: "A"\n'
            '  - id: "Review"\n    word: "B"\n')
    with pytest.raises(iconlib.IconListError) as caught:
        iconlib.load(write_list(tmp_path, text))
    assert "review" in str(caught.value).lower()


UNPRINTABLE_LISTS = [
    ("non-utf-8 bytes", b'meanings:\n  - id: "a"\n    word: "\xff"\n'),
    ("terminal as a string",
     b'meanings:\n  - id: "a"\n    word: "A"\n    terminal: "x"\n'),
    ("terminal as a list",
     b'meanings:\n  - id: "a"\n    word: "A"\n    terminal: ["x"]\n'),
]


@pytest.mark.parametrize(
    "name, payload", UNPRINTABLE_LISTS, ids=name_cases(UNPRINTABLE_LISTS))
def test_list_command_ends_with_an_exit_code_not_a_traceback(
        tmp_path, monkeypatch, name, payload):
    """Adversarial where: a list `load` accepts but `compass icons list`
    cannot print (a terminal value that is not a map) raises AttributeError or
    UnicodeDecodeError out of the command instead of exiting 1 with a message."""
    monkeypatch.setattr(iconlib, "DEFAULT_LIST", write_list(tmp_path, payload))
    try:
        code, out, err = run_icons(["list"])
    except Exception as error:
        pytest.fail(f"{name}: raised {type(error).__name__}: {error}")
    if code == 0:
        assert "a" in out
    else:
        assert code == 1 and err.strip(), f"{name}: exit {code}, no message"


HIDDEN_DEPARTURES = [
    ("shape in a foreign namespace",
     ROOT_OPEN + '<circle xmlns="http://example.invalid/ns" cx="12" cy="12" '
     'r="10"/></svg>'),
    ("xml-stylesheet instruction",
     '<?xml-stylesheet type="text/css" href="icon.css"?>' + ROOT_OPEN
     + CIRCLE + "</svg>"),
    ("no shape drawn", ROOT_OPEN + "</svg>"),
    ("text after a shape", ROOT_OPEN + CIRCLE + "stray text</svg>"),
]


@pytest.mark.parametrize(
    "name, svg", HIDDEN_DEPARTURES, ids=name_cases(HIDDEN_DEPARTURES))
def test_check_svg_names_a_departure_the_parser_hides(tmp_path, name, svg):
    """Adversarial where: the check compares an element's local name only, so a
    `circle` from another namespace passes; the parser drops processing
    instructions, so a stylesheet link that recolours the icon passes; an
    icon with nothing drawn passes; text between shapes is ignored though
    text before the first shape is refused."""
    path = write_svg(tmp_path, "icon.svg", svg)
    assert iconlib.check_svg(path), f"{name}: passed the check"


def test_check_reports_an_unknown_encoding_declaration_as_a_failure(tmp_path):
    """Adversarial where: an XML declaration naming an encoding Python does
    not know raises LookupError from the parser, which the check does not
    catch, so `compass icons check` ends in a traceback and exit 1 with no
    file named."""
    declaration = b'<?xml version="1.0" encoding="no-such-encoding"?>'
    path = write_svg(tmp_path, "icon.svg",
                     declaration + (ROOT_OPEN + CIRCLE + "</svg>").encode())
    result = run_launcher(["icons", "check", str(path)])
    assert "Traceback" not in result.stderr, result.stderr[-300:]
    assert result.returncode == 1
    assert "icon.svg" in result.stdout


def test_check_without_files_prints_no_absolute_path_of_the_disk(
        tmp_path, monkeypatch):
    """Adversarial where: `check` with no arguments globs the icon folder and
    prints each failing file by its absolute path, so the output carries the
    person's home directory; a failing file must be named by a path that does
    not start at the disk root."""
    icons_dir = tmp_path / "icons"
    (icons_dir / "svg").mkdir(parents=True)
    write_svg(icons_dir / "svg", "bad-colour.svg",
              ROOT_OPEN.replace("currentColor", "red") + CIRCLE + "</svg>")
    monkeypatch.setattr(iconlib, "ICONS_DIR", icons_dir)
    code, out, _ = run_icons(["check"])
    assert code == 1
    assert "bad-colour.svg" in out
    assert str(tmp_path) not in out
    assert str(Path.home()) not in out


def test_list_prints_no_absolute_path_of_the_disk():
    """Adversarial where: the list command echoes the list's own location or a
    place as an absolute path, leaking the home directory or the checkout
    location into output people paste."""
    result = run_launcher(["icons", "list"])
    assert result.returncode == 0
    output = result.stdout + result.stderr
    assert str(Path.home()) not in output
    assert str(REPO_ROOT) not in output
    assert str(REPO_ROOT).replace("\\", "/") not in output
