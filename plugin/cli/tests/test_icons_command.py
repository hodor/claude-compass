"""Tests for `compass icons list` and `compass icons check`.

Contract pinned here: `icons check [file...]` holds every SVG to one exact
template (the root attributes of a 24 px Lucide drawing; only `path`,
`circle`, `ellipse`, `line`, `polyline`, `polygon` and `rect` inside; no
`style`; no `transform`; no colour but `currentColor`), names each failing
file and exits 1, and exits 0 when every file passes. `icons list` prints
every meaning of the shipped list with its word. The launcher reaches the
command, so `icons` is registered in `maincli`.

Adversarial themes: a check that validates only the root and not the shapes,
one that looks at a stroke width on the root but not on a shape, a colour
test that knows `#000` but not `red` or `rgb()`, a template that rejects an
exact Lucide copy or the legal `currentColor` fill, a check that stops at the
first failing file or names a passing one, a malformed or missing file that
ends in a traceback instead of an exit 1, and a list that drops a meaning's
word.

Every SVG is written under `tmp_path`; the only shipped file read is the
meaning list.
"""

import io
import re
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

CLI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CLI_DIR))

LAUNCHER = CLI_DIR / "compass"
SHIPPED_LIST = CLI_DIR / "icons" / "meanings.yaml"

ROOT_OPEN = (
    '<svg\n  xmlns="http://www.w3.org/2000/svg"\n  width="{width}"\n'
    '  height="{height}"\n  viewBox="{view_box}"\n  fill="{fill}"\n'
    '  stroke="{stroke}"\n  stroke-width="{stroke_width}"\n'
    '  stroke-linecap="{linecap}"\n  stroke-linejoin="{linejoin}"\n>\n'
)
ROOT_DEFAULTS = {
    "width": "24",
    "height": "24",
    "view_box": "0 0 24 24",
    "fill": "none",
    "stroke": "currentColor",
    "stroke_width": "2",
    "linecap": "round",
    "linejoin": "round",
}
CIRCLE_CHECK_SHAPES = (
    '  <circle cx="12" cy="12" r="10" />\n  <path d="m9 12 2 2 4-4" />\n'
)


def build_svg(shapes=CIRCLE_CHECK_SHAPES, **root_overrides):
    """An SVG in Lucide's source layout, with root attributes overridden by
    keyword."""
    root = dict(ROOT_DEFAULTS, **root_overrides)
    return ROOT_OPEN.format(**root) + shapes + "</svg>\n"


def write_svg(directory, name, text):
    path = Path(directory) / name
    path.write_text(text, encoding="utf-8")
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


def read_shipped_words():
    """The `word:` values of the shipped meaning list."""
    text = SHIPPED_LIST.read_text(encoding="utf-8")
    words = []
    for line in text.splitlines():
        match = re.match(r"\s*(?:-\s*)?word:\s*(.+?)\s*$", line)
        if match:
            words.append(match.group(1).strip("\"'"))
    return words


def test_check_passes_an_exact_lucide_copy(tmp_path):
    """Adversarial where: a template stricter than Lucide's own source layout
    (for example one that demands a `class` attribute, a different attribute
    order or no `fill=\"currentColor\"` on a dot) rejects the very drawings
    the set starts from; each legal file here must exit 0 and be named in no
    failure."""
    legal = {
        "circle-check.svg": build_svg(),
        "dot.svg": build_svg(
            '  <circle cx="12" cy="12" r="1" fill="currentColor" />\n'),
        "every-shape.svg": build_svg(
            '  <path d="M4 4h4" />\n  <circle cx="12" cy="12" r="3" />\n'
            '  <ellipse cx="12" cy="12" rx="6" ry="3" />\n'
            '  <line x1="4" y1="20" x2="20" y2="20" />\n'
            '  <polyline points="4 4 8 8 12 4" />\n'
            '  <polygon points="12 2 22 22 2 22" />\n'
            '  <rect x="3" y="3" width="6" height="6" rx="1" />\n'),
    }
    problems = []
    for name, text in legal.items():
        path = write_svg(tmp_path, name, text)
        code, out, err = run_icons(["check", str(path)])
        if code != 0:
            problems.append(f"{name}: exit {code}: {out}{err}")
    assert not problems, "\n".join(problems)


def test_check_fails_each_departure_from_the_template(tmp_path):
    """Adversarial where: a check that tests only the root, only the first
    shape, or only the colours it thought of, passes a drawing the set must
    not hold; each departure here is a file that must exit 1 and be named,
    with every other attribute left legal so the single departure is the
    only reason."""
    departures = {
        "stroke-hex-on-root": build_svg(stroke="#000000"),
        "stroke-named-colour-on-root": build_svg(stroke="red"),
        "fill-colour-on-root": build_svg(fill="black"),
        "stroke-width-1-5-on-root": build_svg(stroke_width="1.5"),
        "stroke-width-3-on-root": build_svg(stroke_width="3"),
        "width-16": build_svg(width="16", height="16"),
        "view-box-16": build_svg(view_box="0 0 16 16"),
        "linecap-butt": build_svg(linecap="butt"),
        "linejoin-miter": build_svg(linejoin="miter"),
        "fill-hex-on-last-shape": build_svg(
            '  <circle cx="12" cy="12" r="10" />\n'
            '  <path d="m9 12 2 2 4-4" fill="#fff" />\n'),
        "stroke-rgb-on-shape": build_svg(
            '  <circle cx="12" cy="12" r="10" stroke="rgb(0,0,0)" />\n'),
        "stroke-width-on-shape": build_svg(
            '  <circle cx="12" cy="12" r="10" />\n'
            '  <path d="m9 12 2 2 4-4" stroke-width="4" />\n'),
        "style-attribute-on-shape": build_svg(
            '  <path d="m9 12 2 2 4-4" style="stroke:red" />\n'),
        "style-element": build_svg(
            '  <style>path { stroke: red }</style>\n'
            '  <path d="m9 12 2 2 4-4" />\n'),
        "transform-on-shape": build_svg(
            '  <path d="m9 12 2 2 4-4" transform="rotate(45 12 12)" />\n'),
        "transform-on-root": build_svg().replace(
            '>\n', ' transform="scale(2)"\n>\n', 1),
        "group-element": build_svg(
            '  <g>\n    <path d="m9 12 2 2 4-4" />\n  </g>\n'),
        "text-element": build_svg('  <text x="4" y="12">ok</text>\n'),
        "image-element": build_svg('  <image href="x.png" />\n'),
        "defs-element": build_svg(
            '  <defs><path id="a" d="M0 0" /></defs>\n'
            '  <use href="#a" />\n'),
    }
    problems = []
    for name, text in departures.items():
        path = write_svg(tmp_path, f"{name}.svg", text)
        code, out, err = run_icons(["check", str(path)])
        if code != 1:
            problems.append(f"{name}: exit {code}, expected 1")
        elif f"{name}.svg" not in out + err:
            problems.append(f"{name}: the failure does not name its file")
    assert not problems, "\n".join(problems)


def test_check_names_every_failing_file_and_no_passing_one(tmp_path):
    """Adversarial where: a check that stops at the first failure hides the
    rest, and one that prints the whole argument list names a passing file as
    broken; with one good file between two bad ones, both bad files are named,
    the good one is not, and the exit is 1."""
    bad_first = write_svg(tmp_path, "aaa-bad-colour.svg",
                          build_svg(stroke="blue"))
    good = write_svg(tmp_path, "mmm-good-icon.svg", build_svg())
    bad_last = write_svg(tmp_path, "zzz-bad-width.svg",
                         build_svg(stroke_width="1"))
    code, out, err = run_icons(
        ["check", str(bad_first), str(good), str(bad_last)])
    report = out + err
    assert code == 1
    assert "aaa-bad-colour.svg" in report
    assert "zzz-bad-width.svg" in report
    assert "mmm-good-icon.svg" not in report


def test_check_fails_an_unreadable_file_without_a_traceback(tmp_path):
    """Adversarial where: an XML parser error or a missing path escapes as an
    exception and ends the run in a traceback, so a broken or absent file
    neither exits 1 nor appears by name; both must exit 1 naming the file."""
    broken = write_svg(tmp_path, "broken.svg", '<svg><path d="M0 0"></svg>')
    not_svg = write_svg(tmp_path, "not-svg.svg", "plain text, not markup")
    absent = tmp_path / "absent.svg"
    problems = []
    for path in (broken, not_svg, absent):
        try:
            code, out, err = run_icons(["check", str(path)])
        except Exception as error:  # noqa: BLE001 - the escape is the defect
            problems.append(f"{path.name}: raised {error!r}")
            continue
        if code != 1:
            problems.append(f"{path.name}: exit {code}, expected 1")
        elif path.name not in out + err:
            problems.append(f"{path.name}: the failure does not name it")
    assert not problems, "\n".join(problems)


def test_list_prints_every_meaning_with_its_word():
    """Adversarial where: a list that prints ids only, truncates after the
    first block, or skips the word-only meanings leaves the person reading it
    unable to confirm the meanings are the things Compass shows; every `word:`
    of the shipped list must appear in the output, and the list holds the 20
    meanings the first set names."""
    words = read_shipped_words()
    assert len(set(words)) >= 20, f"only {len(set(words))} distinct words"
    code, out, err = run_icons(["list"])
    assert code == 0, err
    missing = [word for word in words if word not in out]
    assert not missing, f"words missing from `icons list`: {missing}"


def test_launcher_runs_the_icons_command():
    """Adversarial where: a command module that is complete but not
    registered in `maincli` passes every in-process test and still answers
    `unknown command` to the person typing `compass icons list`; the launcher
    must reach both subcommands."""
    listing = run_launcher(["icons", "list"])
    assert listing.returncode == 0, listing.stderr
    assert read_shipped_words()[0] in listing.stdout
    checked = run_launcher(["icons", "check", str(CLI_DIR / "absent-icon.svg")])
    assert checked.returncode == 1
    assert "absent-icon.svg" in checked.stdout + checked.stderr
