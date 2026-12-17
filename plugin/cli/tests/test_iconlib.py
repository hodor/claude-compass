"""Tests for `iconlib.load`: the loader of the meaning list, the one file
that names each meaning with its word, its icon and its terminal character.

Contract pinned here: `iconlib.load(path)` reads a meaning list and refuses a
list with a meaning that has no word, two meanings with one id, a meaning whose
icon file does not exist, and two meanings that share one word. Each refusal
names the offending value. Icon files sit in an `svg` folder beside the list.

Adversarial themes: a loader that skips the word check when the word key is
absent, one that checks only the first duplicate or only the last entry, a
file-existence check that is skipped for icons after the first, a word
comparison that collapses words sharing a prefix, a refusal that does not say
which value was at fault, and a loader that refuses a well-formed list.

The tests build their own meaning lists under `tmp_path`; none reads the
shipped list.
"""

import sys
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CLI_DIR))

LUCIDE_CIRCLE_CHECK = """<svg
  xmlns="http://www.w3.org/2000/svg"
  width="24"
  height="24"
  viewBox="0 0 24 24"
  fill="none"
  stroke="currentColor"
  stroke-width="2"
  stroke-linecap="round"
  stroke-linejoin="round"
>
  <circle cx="12" cy="12" r="10" />
  <path d="m9 12 2 2 4-4" />
</svg>
"""

GOOD_ROWS = [
    ("review", "review", "circle-check.svg"),
    ("view", "view", "layout-dashboard.svg"),
    ("clock", "waiting on you", "clock.svg"),
    ("thumb-up", "approved", "thumbs-up.svg"),
    ("pencil", "needs changes", "pencil.svg"),
    ("message", "note", "message-square.svg"),
    ("flask", "needs research", "flask-conical.svg"),
    ("bulb", "just an idea", "lightbulb.svg"),
    ("flag", "done", "flag.svg"),
    ("play", "current", "play.svg"),
]


def render_entry(entry_id, word, icon):
    """One meaning as the list's row text; a `None` field is left out."""
    lines = [f'  - id: "{entry_id}"']
    if word is not None:
        lines.append(f'    word: "{word}"')
    if icon is not None:
        lines.append(f'    icon: "{icon}"')
    lines.append(
        '    shows: ["plugin/obsidian/compass-review/main.js: '
        'review: \\"compass-circle-check\\""]')
    lines.append("    terminal: null")
    return "\n".join(lines)


def write_set(root, rows):
    """Write a meaning list for `rows` under `root` with a Lucide-shaped SVG
    for every icon a row names, except icons whose name starts with
    `ghost-`, which are never written. Returns the list's path."""
    icon_dir = root / "icons"
    svg_dir = icon_dir / "svg"
    svg_dir.mkdir(parents=True, exist_ok=True)
    body = ["meanings:"]
    for entry_id, word, icon in rows:
        body.append(render_entry(entry_id, word, icon))
        if icon is not None and not icon.startswith("ghost-"):
            (svg_dir / icon).write_text(LUCIDE_CIRCLE_CHECK, encoding="utf-8")
    path = icon_dir / "meanings.yaml"
    path.write_text("\n".join(body) + "\n", encoding="utf-8")
    return path


def load_without_refusal(path):
    """Load `path`; fail the test with the loader's own message if it refuses."""
    import iconlib

    try:
        iconlib.load(path)
    except ModuleNotFoundError:
        raise
    except Exception as error:  # noqa: BLE001 - any refusal is the failure
        pytest.fail(f"a well-formed list was refused: {error!r}")


def collect_refusals(tmp_path, cases):
    """Run each named case `(name, rows, must_name)` and return the cases the
    loader did not refuse, or refused without naming `must_name`."""
    import iconlib

    problems = []
    for index, (name, rows, must_name) in enumerate(cases):
        root = tmp_path / f"case{index}"
        root.mkdir()
        path = write_set(root, rows)
        try:
            iconlib.load(path)
        except Exception as error:  # noqa: BLE001 - any refusal counts
            if must_name not in str(error):
                problems.append(f"{name}: refused without naming "
                                f"{must_name!r}: {error!r}")
        else:
            problems.append(f"{name}: not refused")
    return problems


def test_load_accepts_a_well_formed_list(tmp_path):
    """Adversarial where: a loader that refuses a list with distinct ids,
    distinct words and existing icon files makes every refusal test below
    pass for the wrong reason, so this list must load."""
    path = write_set(tmp_path, GOOD_ROWS)
    load_without_refusal(path)


def test_load_refuses_a_meaning_without_a_word(tmp_path):
    """Adversarial where: a loader that reads the word with a default, or
    checks it only when the key is present, lets a meaning reach the screen
    with no word beside its icon; one empty or absent word among ten good
    ones must be refused and named by id."""
    cases = [
        ("word key absent in the middle", GOOD_ROWS[:4]
         + [("wordless", None, "wordless.svg")] + GOOD_ROWS[4:], "wordless"),
        ("word key absent in the last entry", GOOD_ROWS
         + [("last-wordless", None, "last-wordless.svg")], "last-wordless"),
        ("word empty", GOOD_ROWS
         + [("empty-word", "", "empty-word.svg")], "empty-word"),
        ("word only spaces", GOOD_ROWS
         + [("blank-word", "   ", "blank-word.svg")], "blank-word"),
    ]
    problems = collect_refusals(tmp_path, cases)
    assert not problems, "\n".join(problems)


def test_load_refuses_a_duplicate_id(tmp_path):
    """Adversarial where: a loader that keeps ids in a dict silently lets
    the second meaning replace the first; two meanings with one id must be
    refused and the id named, wherever in the list the pair sits."""
    first_and_last = GOOD_ROWS + [("review", "another word", "circle-check.svg")]
    adjacent = GOOD_ROWS[:1] + [("review", "second review", "circle-check.svg")] \
        + GOOD_ROWS[1:]
    cases = [
        ("duplicate at the list ends", first_and_last, "review"),
        ("duplicate adjacent to its twin", adjacent, "review"),
    ]
    problems = collect_refusals(tmp_path, cases)
    assert not problems, "\n".join(problems)


def test_load_refuses_an_icon_file_that_does_not_exist(tmp_path):
    """Adversarial where: a loader that checks only the first icon, or only
    that the field is non-empty, accepts a meaning whose drawing is not on
    disk; a missing file among nine present ones must be refused and its file
    name given."""
    missing_last = GOOD_ROWS + [("ghost", "ghost word", "ghost-icon.svg")]
    missing_first = [("ghost", "ghost word", "ghost-icon.svg")] + GOOD_ROWS
    cases = [
        ("missing icon at the end", missing_last, "ghost-icon.svg"),
        ("missing icon at the start", missing_first, "ghost-icon.svg"),
    ]
    problems = collect_refusals(tmp_path, cases)
    assert not problems, "\n".join(problems)


def test_load_refuses_two_meanings_that_share_one_word(tmp_path):
    """Adversarial where: a loader that checks word uniqueness only within
    adjacent rows lets two meanings read the same beside different icons;
    the shared word must be refused and named, even at the list's far ends."""
    shared_far = GOOD_ROWS + [("second-approved", "approved", "check.svg")]
    shared_adjacent = GOOD_ROWS[:4] + [
        ("second-approved", "approved", "check.svg")] + GOOD_ROWS[4:]
    cases = [
        ("shared word at the far ends", shared_far, "approved"),
        ("shared word on neighbouring rows", shared_adjacent, "approved"),
    ]
    problems = collect_refusals(tmp_path, cases)
    assert not problems, "\n".join(problems)


def test_load_keeps_words_that_only_share_a_prefix(tmp_path):
    """Adversarial where: a uniqueness check built on substring or prefix
    matching refuses `note` beside `notes` or `done` beside `done early`,
    although the two words differ; such a list is well formed and must
    load."""
    rows = GOOD_ROWS + [
        ("notes", "notes", "notes.svg"),
        ("done-early", "done early", "done-early.svg"),
        ("current-task", "current task", "current-task.svg"),
    ]
    path = write_set(tmp_path, rows)
    load_without_refusal(path)
