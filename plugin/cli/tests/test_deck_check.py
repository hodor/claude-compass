"""Tests for `compass deck check`: the rules a review page must meet.

Adversarial themes: a page that loads a script, image, style or data file
from outside itself and so shows blank when opened from disk; a local
absolute path inside the page; missing or repeated slide, card, picture and
diagram ids; a card with no picture, an unnamed picture or a headline past 25
words; source lines read from the working tree when the page names a commit;
a guess line of the record the overview leaves out; a plain table of text
rows; an idea card before a finding; a finding card missing one of its three
labelled parts; shorthand that must warn without failing; a `##` section of
the record no card covers.

Every page is built from `fixtures/deck/page.html` and its record
`fixtures/deck/page.md`, copied into a temporary git repository whose record
commit the page names. Each mutation asserts that its anchor text exists in
the page, so a mutation that matches nothing fails loudly instead of leaving
the clean page to pass unnoticed. No test opens a connection.
"""

import json
import os
import re
import subprocess
import sys
from collections import namedtuple
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
LAUNCHER = TESTS_DIR.parent / "compass"
FIXTURES = TESTS_DIR / "fixtures" / "deck"

COMMIT_MARK = "{COMMIT}"
RECORD_PATH = ".compass/plans/page.md"
PAGE_PATH = ".compass/plans/page.html"
RECORD_LAST_LINE = 14

FINDING_HEADLINE = (
    "The flat layout read 400 files in 12 seconds while the nested layout "
    "took 31 seconds.")
FINDING_ANCHOR = "<p>Section: Findings</p>\n"
TINY_PNG = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4"
            "DwABBAEAX+XDSwAAAABJRU5ErkJggg==")

Repo = namedtuple("Repo", "root page commit early_commit")
Run = namedtuple("Run", "code stdout stderr out")


def clean_environment(root=None):
    """The process environment minus every git variable, aimed at `root`."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if root is not None:
        env["CLAUDE_PROJECT_DIR"] = str(root)
    return env


def run_git(root, *args):
    result = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.test",
         "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args],
        cwd=str(root), env=clean_environment(), capture_output=True,
        text=True, encoding="utf-8", errors="replace", check=True, timeout=60)
    return result.stdout.strip()


def write_text(path, text):
    path.write_bytes(text.encode("utf-8"))


def read_fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def build_repo(tmp_path):
    """A repository with an early commit holding no record, then a commit
    holding the record the page cites."""
    root = tmp_path / "repo"
    root.mkdir()
    run_git(root, "init", "-q")
    write_text(root / "README.md", "start\n")
    run_git(root, "add", "README.md")
    run_git(root, "commit", "-q", "-m", "start")
    early = run_git(root, "rev-parse", "HEAD")
    record = root / RECORD_PATH
    record.parent.mkdir(parents=True)
    write_text(record, read_fixture("page.md"))
    run_git(root, "add", RECORD_PATH)
    run_git(root, "commit", "-q", "-m", "record")
    commit = run_git(root, "rev-parse", "HEAD")
    return Repo(root, root / PAGE_PATH, commit, early)


def load_page():
    return read_fixture("page.html")


def swap(html, old, new, count=1):
    assert html.count(old) == count, (
        "mutation anchor found %d times, expected %d: %r"
        % (html.count(old), count, old))
    return html.replace(old, new)


def run_check(repo, html, *flags):
    write_text(repo.page, html.replace(COMMIT_MARK, repo.commit))
    return run_page(repo, repo.page, *flags)


def run_page(repo, page, *flags):
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), "deck", "check", str(page), *flags],
        cwd=str(repo.root), env=clean_environment(repo.root),
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    run = Run(result.returncode, result.stdout, result.stderr,
              result.stdout + "\n" + result.stderr)
    assert "unknown command" not in run.out, run.out
    assert "Traceback" not in run.out, run.out
    return run


def count_lines_naming(out, target):
    return sum(1 for line in out.splitlines() if target in line)


def names_line(out, number, snippet):
    """True when the output names a record line by its number or its text."""
    if snippet in out:
        return True
    return re.search(r"(?i)(?:\bline\s+|:|\bL)%d(?!\d)" % number, out) is not None


def size_is_printed(out, size):
    forms = {str(size), "%.1f" % (size / 1024), "%.0f" % (size / 1024),
             "%.2f" % (size / 1024)}
    return any(form in out for form in forms)


def build_headline(words):
    return "Flat " + " ".join(["layout"] * (words - 1)) + "."


def split_slides(html):
    pattern = re.compile(
        r'<section class="slide[^"]*" data-slide-id="([^"]+)">.*?</section>\n?',
        re.S)
    matches = list(pattern.finditer(html))
    head = html[:matches[0].start()]
    tail = html[matches[-1].end():]
    blocks = {m.group(1): m.group(0) for m in matches}
    return head, blocks, tail


def arrange_slides(html, order, extra=None):
    head, blocks, tail = split_slides(html)
    blocks.update(extra or {})
    return head + "".join(blocks[slide_id] for slide_id in order) + tail


def clone_finding_slide(html):
    _, blocks, _ = split_slides(html)
    block = blocks["s-finding"]
    block = block.replace('data-slide-id="s-finding"',
                          'data-slide-id="s-finding-b"')
    return block.replace('data-card-id="c-finding"',
                         'data-card-id="c-finding-b"')


def add_before_body_end(markup):
    return lambda html: swap(html, "</body>", markup + "\n</body>")


def add_in_head(markup):
    return lambda html: swap(html, "</head>", markup + "\n</head>")


def add_in_finding(markup):
    return lambda html: swap(html, FINDING_ANCHOR,
                             FINDING_ANCHOR + markup + "\n")


def replace_svg(html, svg_id, markup):
    pattern = re.compile(r'<svg id="%s".*?</svg>' % re.escape(svg_id), re.S)
    assert pattern.search(html), svg_id
    return pattern.sub(lambda _: markup, html, count=1)


def test_a_clean_page_passes_and_prints_its_size(build_repo):
    """Adversarial where: the checker reports a problem on a page that meets
    every rule, exits nonzero, prints a warning for plain text, or leaves the
    byte size out of its output."""
    html = load_page()
    run = run_check(build_repo, html)
    assert run.code == 0, run.out
    size = build_repo.page.stat().st_size
    assert size_is_printed(run.out, size), (size, run.out)
    assert "warn" not in run.out.lower(), run.out


LOAD_PROBLEMS = [
    ("script_network",
     add_before_body_end(
         '<script src="https://cdn.example.test/lib-alpha.js"></script>'),
     "lib-alpha.js"),
    ("script_protocol_relative",
     add_before_body_end(
         '<script src="//cdn.example.test/lib-beta.js"></script>'),
     "lib-beta.js"),
    ("image_sibling",
     add_in_finding('<img id="extra-one" alt="Extra chart" '
                    'src="pic-gamma.png">'),
     "pic-gamma.png"),
    ("image_network",
     add_in_finding('<img id="extra-one" alt="Extra chart" '
                    'src="https://img.example.test/pic-nu.png">'),
     "pic-nu.png"),
    ("fetch_sibling",
     add_before_body_end('<script>fetch("data-delta.json");</script>'),
     "data-delta.json"),
    ("stylesheet_link",
     add_in_head('<link rel="stylesheet" href="style-epsilon.css">'),
     "style-epsilon.css"),
    ("css_url_network",
     add_in_head('<style>.x{background:url(https://cdn.example.test/'
                 'bg-zeta.png)}</style>'),
     "bg-zeta.png"),
    ("css_url_sibling",
     add_in_head('<style>.x{background:url(bg-eta.png)}</style>'),
     "bg-eta.png"),
    ("css_import",
     lambda html: swap(html, "<style>\n",
                       '<style>\n@import "theme-theta.css";\n'),
     "theme-theta.css"),
    ("script_dynamic_import",
     add_before_body_end('<script>import("./mod-iota.js");</script>'),
     "mod-iota.js"),
    ("script_module_import",
     add_before_body_end('<script type="module">import { go } from '
                         '"./mod-kappa.js";</script>'),
     "mod-kappa.js"),
    ("frame_sibling",
     add_in_finding('<iframe src="frame-mu.html"></iframe>'),
     "frame-mu.html"),
]


@pytest.mark.parametrize("name,mutate,target", LOAD_PROBLEMS,
                         ids=[row[0] for row in LOAD_PROBLEMS])
def test_a_load_from_outside_the_file_is_one_problem_line(
        build_repo, name, mutate, target):
    """Adversarial where: a script, image, stylesheet, import, fetch or frame
    that a page opened from disk cannot load passes unreported, or one such
    load prints two problem lines or none naming its target."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == 1, run.out
    assert count_lines_naming(run.out, target) == 1, run.out


LOCAL_TARGETS = [
    ("link_network_in_text",
     add_in_finding('<p><a href="https://example.test/read-more-chi">'
                    'Read more</a></p>')),
    ("link_same_file_anchor",
     add_in_finding('<p><a href="#s-sources">Jump to sources</a></p>')),
    ("image_data_png",
     add_in_finding('<img id="extra-one" alt="Extra chart" '
                    'src="data:image/png;base64,%s">' % TINY_PNG)),
    ("image_blob",
     add_in_finding('<img id="extra-one" alt="Extra chart" '
                    'src="blob:null/0f0f0f">')),
    ("css_url_data",
     add_in_head('<style>.x{background:url(data:image/png;base64,%s)}'
                 '</style>' % TINY_PNG)),
    ("fetch_data",
     add_before_body_end('<script>fetch("data:text/plain,hello");</script>')),
    ("link_with_home_path_in_address",
     add_in_finding('<p><a href="https://example.test/home/example/'
                    'guide-sigma.html">Guide</a></p>')),
]


@pytest.mark.parametrize("name,mutate", LOCAL_TARGETS,
                         ids=[row[0] for row in LOCAL_TARGETS])
def test_targets_inside_the_file_and_clickable_links_pass(
        build_repo, name, mutate):
    """Adversarial where: a `data:` or `blob:` load, a same-file anchor, or a
    link the reader clicks is reported as a load from outside the file."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == 0, run.out


ABSOLUTE_PATHS = [
    ("windows_forward_slash", "C:/Users/example/notes-xi.md", "notes-xi.md"),
    ("windows_backslash", "C:\\Users\\example\\notes-omicron.md",
     "notes-omicron.md"),
    ("posix_home", "/home/example/notes-pi.md", "notes-pi.md"),
    ("macos_users", "/Users/example/notes-rho.md", "notes-rho.md"),
]


@pytest.mark.parametrize("name,path,target", ABSOLUTE_PATHS,
                         ids=[row[0] for row in ABSOLUTE_PATHS])
def test_a_local_absolute_path_is_one_problem_line(
        build_repo, name, path, target):
    """Adversarial where: a path from the author's machine in the page text
    goes unreported for one operating system's form, or prints twice."""
    html = add_in_finding("<p>See %s for the raw log.</p>" % path)(load_page())
    run = run_check(build_repo, html)
    assert run.code == 1, run.out
    assert count_lines_naming(run.out, target) == 1, run.out


ID_ROWS = [
    ("slide_id_missing", lambda h: swap(
        h, '<section class="slide" data-slide-id="s-question">',
        '<section class="slide">'), 1, ()),
    ("card_id_missing", lambda h: swap(
        h, 'data-card-id="c-question" ', ""), 1, ()),
    ("slide_id_repeated", lambda h: swap(
        h, 'data-slide-id="s-question"', 'data-slide-id="s-overview"'), 1,
     ("s-overview",)),
    ("card_id_repeated", lambda h: swap(
        h, 'data-card-id="c-question"', 'data-card-id="c-finding"'), 1,
     ("c-finding",)),
    ("picture_id_missing", lambda h: swap(h, ' id="pic-question"', ""), 1, ()),
    ("picture_id_repeated_in_card", lambda h: swap(
        h, "<p>Section: Question</p>",
        '<svg id="pic-question" role="img" aria-label="A second view" '
        'viewBox="0 0 4 4"><title>A second view</title>'
        '<rect width="1" height="1"/><rect width="1" height="1"/>'
        '<rect width="1" height="1"/></svg>\n'
        "<p>Section: Question</p>"), 1, ()),
    ("node_id_missing", lambda h: swap(
        h, '<g class="node" id="node-flat">', '<g class="node">'), 1, ()),
    ("edge_id_missing", lambda h: swap(
        h, '<g class="edge" id="edge-compare">', '<g class="edge">'), 1, ()),
    ("node_id_repeated_in_card", lambda h: swap(
        h, 'id="node-nested"', 'id="node-flat"'), 1, ()),
    ("picture_and_node_ids_reused_in_another_card", lambda h: swap(
        swap(h, 'id="pic-question"', 'id="pic-finding"'),
        'id="pic-idea"', 'id="node-flat"'), 0, ()),
]


@pytest.mark.parametrize("name,mutate,expected,named", ID_ROWS,
                         ids=[row[0] for row in ID_ROWS])
def test_slide_card_picture_and_diagram_ids_must_be_present_and_unique(
        build_repo, name, mutate, expected, named):
    """Adversarial where: a slide, card, picture, node or edge with no id or a
    repeated id inside its scope passes, a repeated card id is reported
    without naming it, or an id reused in a different card is reported as a
    repeat."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == expected, run.out
    for token in named:
        assert token in run.out, run.out


QUESTION_SVG_UNNAMED = ('<svg id="pic-question" viewBox="0 0 40 20">'
                        '<rect x="1" y="1" width="16" height="16"/>'
                        '<rect x="22" y="1" width="16" height="16"/>'
                        '<line x1="17" y1="9" x2="22" y2="9"/></svg>')
QUESTION_PNG = ('<img id="pic-question" alt="A question mark" '
                'src="data:image/png;base64,%s">' % TINY_PNG)
QUESTION_PNG_NO_ALT = ('<img id="pic-question" '
                       'src="data:image/png;base64,%s">' % TINY_PNG)

PICTURE_ROWS = [
    ("svg_removed", lambda h: replace_svg(h, "pic-question", ""), 1),
    ("svg_without_accessible_name",
     lambda h: replace_svg(h, "pic-question", QUESTION_SVG_UNNAMED), 1),
    ("png_without_alt",
     lambda h: replace_svg(h, "pic-question", QUESTION_PNG_NO_ALT), 1),
    ("png_with_alt",
     lambda h: replace_svg(h, "pic-question", QUESTION_PNG), 0),
]


@pytest.mark.parametrize("name,mutate,expected", PICTURE_ROWS,
                         ids=[row[0] for row in PICTURE_ROWS])
def test_every_card_holds_a_named_picture(build_repo, name, mutate, expected):
    """Adversarial where: a card with no picture or an unnamed picture
    passes, or a card whose picture is a `data:image/png` image with an alt
    text is refused."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == expected, run.out


HEADLINE_ROWS = [
    ("twenty_five_words", 25, 0),
    ("twenty_six_words", 26, 1),
    ("thirty_words", 30, 1),
]


@pytest.mark.parametrize("name,words,expected", HEADLINE_ROWS,
                         ids=[row[0] for row in HEADLINE_ROWS])
def test_a_card_headline_is_at_most_25_words(
        build_repo, name, words, expected):
    """Adversarial where: the 25-word limit is applied as less than 25 or as
    25 or more, so a headline of exactly 25 words is refused or one of 26
    words passes."""
    html = swap(load_page(), FINDING_HEADLINE, build_headline(words))
    run = run_check(build_repo, html)
    assert run.code == expected, run.out


def source_row(value):
    return lambda h: swap(h, 'data-src="page@{COMMIT}:6-8"',
                          'data-src="%s"' % value)


SOURCE_ROWS = [
    ("last_line_alone", source_row("page@{COMMIT}:14"), 0),
    ("first_line_alone", source_row("page@{COMMIT}:1"), 0),
    ("comma_list", source_row("page@{COMMIT}:7,8"), 0),
    ("line_past_the_end", source_row("page@{COMMIT}:15"), 1),
    ("range_ends_past_the_end", source_row("page@{COMMIT}:6-15"), 1),
    ("blank_line", source_row("page@{COMMIT}:5"), 1),
    ("comma_list_with_one_blank_line", source_row("page@{COMMIT}:7,9"), 1),
    ("commit_unknown", source_row("page@%s:6-8" % ("0" * 40)), 1),
    ("unknown_record_stem", source_row("nonesuch@{COMMIT}:6-8"), 1),
    ("no_commit", source_row("page:6-8"), 1),
    ("no_lines", source_row("page@{COMMIT}"), 1),
    ("lines_not_a_number", source_row("page@{COMMIT}:six"), 1),
    ("note_missing", lambda h: swap(
        h, ' data-src="page@{COMMIT}:6-8"', ""), 1),
]


@pytest.mark.parametrize("name,mutate,expected", SOURCE_ROWS,
                         ids=[row[0] for row in SOURCE_ROWS])
def test_a_card_names_source_lines_that_exist_and_are_not_blank(
        build_repo, name, mutate, expected):
    """Adversarial where: the last line of the record counts as past the end,
    a blank line, one blank line in a comma list, an unknown commit or stem
    or a malformed or missing note passes, or the first and last lines of
    the record are refused."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == expected, run.out


def test_a_commit_that_predates_the_record_is_a_problem(build_repo):
    """Adversarial where: the check reads the record from the working tree
    and accepts a commit that does not yet hold the record."""
    html = swap(load_page(), 'data-src="page@{COMMIT}:6-8"',
                'data-src="page@%s:6-8"' % build_repo.early_commit)
    run = run_check(build_repo, html)
    assert run.code == 1, run.out


def test_source_lines_are_read_at_the_named_commit(build_repo):
    """Adversarial where: the lines are read from the working tree or the
    newest commit, so a later edit that shortens the record or blanks a cited
    line breaks a page that cited the earlier commit correctly."""
    page = load_page().replace(COMMIT_MARK, build_repo.commit)
    short = "# Cache layout study\n\n## Question\nWhich layout?\n"
    write_text(build_repo.root / RECORD_PATH, short)
    run_git(build_repo.root, "add", RECORD_PATH)
    run_git(build_repo.root, "commit", "-q", "-m", "shorten the record")
    write_text(build_repo.root / RECORD_PATH, "\n\n\n\n")
    run = run_check(build_repo, page)
    assert run.code == 0, run.out


OVERVIEW_GUESS_FIRST = ("<p>The flat layout read 400 files in 12 seconds. "
                        "[guess: the disk was idle]</p>\n")
OVERVIEW_GUESS_SECOND = ("<p>The nested layout read the same files in 31 "
                         "seconds. [guess]</p>\n")


def drop_overview_guess(html, paragraph, new_lines):
    html = swap(html, paragraph, "")
    return swap(html, 'data-src="page@{COMMIT}:3,4,7,8"',
                'data-src="page@{COMMIT}:%s"' % new_lines)


OVERVIEW_ROWS = [
    ("guess_with_text_missing",
     lambda h: drop_overview_guess(h, OVERVIEW_GUESS_FIRST, "3,4,8"),
     1, 7, "the disk was idle"),
    ("guess_without_text_missing",
     lambda h: drop_overview_guess(h, OVERVIEW_GUESS_SECOND, "3,4,7"),
     1, 8, "nested layout read the same files"),
    ("guess_only_on_a_later_slide",
     lambda h: swap(
         drop_overview_guess(h, OVERVIEW_GUESS_SECOND, "3,4,7"),
         "<p>Section: Question</p>",
         "<p>Section: Question</p>\n" + OVERVIEW_GUESS_SECOND.strip()),
     1, 8, "nested layout read the same files"),
    ("first_slide_without_the_you_decide_question",
     lambda h: swap(
         h, "You decide which cache layout the nightly import should use.",
         "Choose which cache layout the nightly import should use."),
     1, None, None),
]


@pytest.mark.parametrize("name,mutate,expected,number,snippet", OVERVIEW_ROWS,
                         ids=[row[0] for row in OVERVIEW_ROWS])
def test_the_first_slide_holds_the_question_and_every_guess_line(
        build_repo, name, mutate, expected, number, snippet):
    """Adversarial where: a record line holding a guess mark, with or without
    text after it, is left off the first slide, or is named only on a later
    slide, or the first slide drops the "You decide" question, and the
    problem does not name the line."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == expected, run.out
    if number is not None:
        assert names_line(run.out, number, snippet), run.out


GREY_TABLE = (
    '<table><thead><tr><th>Layout</th><th>Seconds</th></tr></thead><tbody>'
    '<tr><td%(a)s>flat</td><td%(b)s>12</td></tr>'
    '<tr><td%(c)s>nested</td><td%(d)s>31</td></tr></tbody></table>')
GREEN = ' style="background-color:#cfe8cf"'
LEGEND = ('<div class="legend" data-legend="true">Legend: green marks the '
          'faster layout.</div>')


def table_markup(a, b, c, d, legend):
    return GREY_TABLE % {"a": a, "b": b, "c": c, "d": d} + (
        "\n" + LEGEND if legend else "")


TABLE_ROWS = [
    ("coloured_cells_with_a_legend",
     table_markup(GREEN, GREEN, GREEN, GREEN, True), 0),
    ("no_colour_on_any_cell",
     table_markup("", "", "", "", True), 1),
    ("one_cell_without_colour",
     table_markup(GREEN, GREEN, GREEN, "", True), 1),
    ("coloured_cells_without_a_legend",
     table_markup(GREEN, GREEN, GREEN, GREEN, False), 1),
]


@pytest.mark.parametrize("name,markup,expected", TABLE_ROWS,
                         ids=[row[0] for row in TABLE_ROWS])
def test_a_table_passes_only_when_every_body_cell_is_coloured_and_it_has_a_legend(
        build_repo, name, markup, expected):
    """Adversarial where: a plain table of text rows passes, a table with
    one uncoloured body cell among coloured ones passes, a coloured table
    with no legend passes, or uncoloured header cells fail a coloured
    table."""
    html = add_in_finding(markup)(load_page())
    run = run_check(build_repo, html)
    assert run.code == expected, run.out


def reorder_with_second_finding(order):
    def mutate(html):
        extra = {"s-finding-b": clone_finding_slide(html)}
        return arrange_slides(html, order, extra)
    return mutate


ORDER_ROWS = [
    ("idea_before_the_finding",
     lambda h: arrange_slides(
         h, ["s-overview", "s-idea", "s-question", "s-finding", "s-sources"]),
     1),
    ("idea_between_two_findings",
     reorder_with_second_finding(
         ["s-overview", "s-question", "s-finding", "s-idea", "s-finding-b",
          "s-sources"]),
     1),
    ("idea_after_every_finding",
     reorder_with_second_finding(
         ["s-overview", "s-question", "s-finding", "s-finding-b", "s-idea",
          "s-sources"]),
     0),
    ("sources_before_the_idea",
     lambda h: arrange_slides(
         h, ["s-overview", "s-question", "s-finding", "s-sources", "s-idea"]),
     0),
]


@pytest.mark.parametrize("name,mutate,expected", ORDER_ROWS,
                         ids=[row[0] for row in ORDER_ROWS])
def test_idea_cards_come_after_every_card_except_sources(
        build_repo, name, mutate, expected):
    """Adversarial where: an idea card ahead of a question or finding passes,
    one finding after the idea among several passes because only the first
    finding is compared, or a sources card on either side of the ideas is
    refused."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == expected, run.out


FINDING_PARTS = [
    ("what_was_done",
     "<p><strong>What was done.</strong> We timed both layouts on the same "
     "400 files.</p>\n"),
    ("what_was_found",
     "<p><strong>What was found.</strong> The flat layout took 12 seconds and "
     "the nested layout took 31 seconds, so the flat layout is about 2.6 "
     "times faster.</p>\n"),
    ("why_it_matters",
     "<p><strong>Why it matters to this project.</strong> The nightly import "
     "must finish inside its time window.</p>\n"),
]


@pytest.mark.parametrize("name,paragraph", FINDING_PARTS,
                         ids=[row[0] for row in FINDING_PARTS])
def test_a_finding_card_missing_a_labelled_part_fails(
        build_repo, name, paragraph):
    """Adversarial where: a finding card passes with only two of its three
    parts, so a missing "why it matters" or any other part goes unreported."""
    run = run_check(build_repo, swap(load_page(), paragraph, ""))
    assert run.code == 1, run.out


SHORTHAND_ROWS = [
    ("letter_code_with_number", "CT3", True),
    ("letter_code_with_two_digits", "F12", True),
    ("two_capitals", "QX", True),
    ("three_capitals", "QRX", True),
    ("six_capitals", "ABCDEF", True),
    ("seven_capitals", "ABCDEFG", False),
]


@pytest.mark.parametrize("name,token,warns", SHORTHAND_ROWS,
                         ids=[row[0] for row in SHORTHAND_ROWS])
def test_unexplained_shorthand_warns_and_never_fails(
        build_repo, name, token, warns):
    """Adversarial where: shorthand with no explanation fails the page
    instead of warning, a word of seven capitals warns, or a word of two to
    six capitals goes unwarned."""
    html = add_in_finding("<p>The %s run was measured.</p>" % token)(
        load_page())
    run = run_check(build_repo, html)
    assert run.code == 0, run.out
    if warns:
        assert token in run.out, run.out
        assert "warn" in run.out.lower(), run.out
    else:
        assert re.search(r"\b%s\b" % token, run.out) is None, run.out


def test_units_sections_names_a_section_no_card_covers(build_repo):
    """Adversarial where: `--units sections` passes a page whose cards leave
    one `##` section of the record unnamed, or fails a page whose cards
    cover every section."""
    clean = run_check(build_repo, load_page(), "--units", "sections")
    assert clean.code == 0, clean.out
    html = arrange_slides(
        load_page(), ["s-overview", "s-question", "s-finding", "s-sources"])
    run = run_check(build_repo, html, "--units", "sections")
    assert run.code == 1, run.out
    assert "Ideas" in run.out or names_line(run.out, 10, "Ideas"), run.out


def test_json_output_parses_and_carries_the_problem(build_repo):
    """Adversarial where: `--json` mixes text with the JSON document so the
    skill cannot parse it, or drops the problem it reports."""
    html = add_before_body_end(
        '<script src="https://cdn.example.test/lib-alpha.js"></script>')(
            load_page())
    run = run_check(build_repo, html, "--json")
    assert run.code == 1, run.out
    document = json.loads(run.stdout)
    assert "lib-alpha.js" in json.dumps(document)
    clean = run_check(build_repo, load_page(), "--json")
    assert clean.code == 0, clean.out
    json.loads(clean.stdout)


def test_a_missing_page_is_an_error_not_a_crash(build_repo):
    """Adversarial where: a page path that does not exist raises a traceback
    or exits 0."""
    run = run_page(build_repo, build_repo.root / "nowhere.html")
    assert run.code != 0, run.out
    assert "nowhere" in run.out, run.out
