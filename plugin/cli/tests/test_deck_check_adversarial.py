"""Adversarial tests for `compass deck check`, aimed at what its HTML parsing
and record reading can get wrong.

Adversarial themes: loads the parser never sees (`<use href>`, SVG images,
`image-set()`, script network calls), loads the checker cannot resolve and
must not pass in silence, text that only looks like a load (comments, data
payloads, prose), tables that look coloured but are not, table rows the
parser stops counting, headline words joined by markup, pictures nobody can
see, guess lines "shown" only by a citation, section names matched inside
other words, hostile input (huge pages, deep nesting, quadratic patterns,
odd bytes), and record lines read through CRLF files, branch names that
shadow a commit abbreviation and 5,000-digit line numbers.

Every page is built from the fixture of `test_deck_check.py` and run through
the real command line, so each row is judged by exit code and printed lines.
"""

import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_deck_check import (  # noqa: E402
    COMMIT_MARK, FINDING_HEADLINE, PAGE_PATH, RECORD_PATH, TINY_PNG,
    add_before_body_end, add_in_finding, add_in_head, arrange_slides,
    build_repo, count_lines_naming, load_page, names_line, read_fixture,
    replace_svg, run_check, run_git, run_page, swap,
)

assert build_repo  # fixture re-exported for pytest


DRAWN_SHAPES = ("<rect width=\"1\" height=\"1\"/>" * 3)


def png(identifier="extra-png"):
    return ('<img id="%s" alt="Extra" src="data:image/png;base64,%s">'
            % (identifier, TINY_PNG))


def svg_with(inner, identifier="extra-svg"):
    return ('<svg id="%s" role="img" aria-label="Extra" viewBox="0 0 4 4">'
            '%s%s</svg>' % (identifier, inner, DRAWN_SHAPES))


def with_record(repo, text):
    """A copy of the repository handle whose commit holds `text` as the
    record, so a page built from it cites that commit."""
    (repo.root / RECORD_PATH).write_bytes(text)
    run_git(repo.root, "add", RECORD_PATH)
    run_git(repo.root, "commit", "-q", "-m", "record variant")
    return repo._replace(commit=run_git(repo.root, "rev-parse", "HEAD"))


# ----- overview: a guess must be seen, not only cited

GUESS_ONE = ("<p>The flat layout read 400 files in 12 seconds. "
             "[guess: the disk was idle]</p>\n")
GUESS_TWO = ("<p>The nested layout read the same files in 31 seconds. "
             "[guess]</p>\n")


@pytest.mark.parametrize("name,paragraph,number", [
    ("guess_with_text", GUESS_ONE, 7),
    ("guess_without_text", GUESS_TWO, 8),
], ids=["guess_with_text", "guess_without_text"])
def test_a_guess_line_the_first_slide_only_cites_is_still_a_problem(
        build_repo, name, paragraph, number):
    """Adversarial where: the overview check counts a guess line as shown
    because a first-slide card lists its number in data-src while the card's
    text leaves the guess out, so the reader never sees it on the overview."""
    html = swap(load_page(), paragraph, "")
    run = run_check(build_repo, html)
    assert run.code == 1, run.out
    assert names_line(run.out, number, paragraph[3:20]), run.out


# ----- tables

LEGEND = ('<div class="legend" data-legend="true">Legend: green marks the '
          'faster layout.</div>')
THEAD = "<thead><tr><th>Layout</th><th>Seconds</th></tr></thead>"
GREEN = ' style="background-color:#cfe8cf"'


def table(body, head=THEAD):
    return "<table>%s<tbody>%s</tbody></table>\n%s" % (head, body, LEGEND)


NESTED_THEN_PLAIN = (
    '<table><tbody><tr><td%s><table><tbody><tr><td%s>inner</td></tr>'
    '</tbody></table></td><td>plain text cell</td></tr></tbody></table>\n%s'
    % (GREEN, GREEN, LEGEND))
SLIDE_BREAK = ('</article>\n</section>\n\n<section class="slide" '
               'data-slide-id="s-question">')

PLAIN_TABLE_ROWS = [
    ("body_rows_of_header_cells", add_in_finding(table(
        "<tr><th>flat</th><th>12</th></tr><tr><th>nested</th><th>31</th></tr>"
    )), 1),
    ("header_cell_rows_and_no_thead", add_in_finding(table(
        "<tr><th>flat</th><th>12</th></tr>", head="")), 1),
    ("plain_cell_after_a_nested_table", add_in_finding(NESTED_THEN_PLAIN), 1),
    ("plain_table_inside_a_slide_but_outside_a_card", lambda h: swap(
        h, SLIDE_BREAK, '</article>\n<table><tbody><tr><td>plain</td>'
        '<td>row</td></tr></tbody></table>\n</section>\n\n<section '
        'class="slide" data-slide-id="s-question">'), 1),
    ("plain_table_after_the_last_slide", add_before_body_end(
        '<table><tbody><tr><td>plain</td><td>row</td></tr></tbody></table>'
    ), 1),
    ("row_header_with_coloured_cells", add_in_finding(table(
        "<tr><th>flat</th><td%s>12</td></tr>" % GREEN)), 0),
]


@pytest.mark.parametrize("name,mutate,expected", PLAIN_TABLE_ROWS,
                         ids=[row[0] for row in PLAIN_TABLE_ROWS])
def test_a_plain_table_of_text_rows_never_passes(
        build_repo, name, mutate, expected):
    """Adversarial where: a table body row built from header cells counts as
    no cell and so passes uncoloured, the cells after a nested table are no
    longer counted, a table outside any card is never looked at, or a row
    header beside coloured cells is refused."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == expected, run.out


HEAD_CSS = "<style>.hot{background:#ff6666}</style>"
COLOUR_ROWS = [
    ("white_hex_short", ' style="background:#fff"', "", 1),
    ("white_hex_long", ' style="background:#FFFFFF"', "", 1),
    ("white_word", ' style="background-color:white"', "", 1),
    ("white_rgb", ' style="background:rgb(255, 255, 255)"', "", 1),
    ("white_bgcolor_attribute", ' bgcolor="#ffffff"', "", 1),
    ("fully_clear_rgba", ' style="background:rgba(0,0,0,0)"', "", 1),
    ("text_colour_only", ' style="color:#000000"', "", 1),
    ("bgcolor_attribute", ' bgcolor="#cfe8cf"', "", 0),
    ("uppercase_style_name", ' style="BACKGROUND-COLOR:#CFE8CF"', "", 0),
    ("colour_given_by_a_class", ' class="hot"', HEAD_CSS, 0),
]


@pytest.mark.parametrize("name,attr,css,expected", COLOUR_ROWS,
                         ids=[row[0] for row in COLOUR_ROWS])
def test_a_cell_counts_as_coloured_only_when_it_shows_a_colour(
        build_repo, name, attr, css, expected):
    """Adversarial where: a white or fully clear background, or a text
    colour alone, counts as the cell colour a heatmap needs, or a cell
    coloured by `bgcolor` or by a class of the page's own style sheet is
    refused."""
    body = "<tr><td%s>flat</td><td%s>12</td></tr>" % (attr, attr)
    html = add_in_finding(table(body))(load_page())
    if css:
        html = add_in_head(css)(html)
    run = run_check(build_repo, html)
    assert run.code == expected, run.out


# ----- ids

def three_card_ids(html):
    html = swap(html, 'data-card-id="c-question"', 'data-card-id="c-finding"')
    return swap(html, 'data-card-id="c-idea"', 'data-card-id="c-finding"')


def three_slide_ids(html):
    html = swap(html, 'data-slide-id="s-question"',
                'data-slide-id="s-finding"')
    return swap(html, 'data-slide-id="s-idea"', 'data-slide-id="s-finding"')


def three_picture_ids(html):
    extra = svg_with("", "pic-dup") + svg_with("", "pic-dup")
    return add_in_finding(extra + svg_with("", "pic-dup"))(html)


def two_ids_repeated(html):
    html = swap(html, 'data-card-id="c-question"', 'data-card-id="c-finding"')
    return swap(html, 'data-card-id="c-idea"', 'data-card-id="c-overview"')


ONE_LINE_ROWS = [
    ("card_id_three_times", three_card_ids, ["c-finding"]),
    ("slide_id_three_times", three_slide_ids, ["s-finding"]),
    ("picture_id_three_times", three_picture_ids, ["pic-dup"]),
    ("two_card_ids_each_repeated", two_ids_repeated,
     ["c-finding", "c-overview"]),
]


@pytest.mark.parametrize("name,mutate,ids", ONE_LINE_ROWS,
                         ids=[row[0] for row in ONE_LINE_ROWS])
def test_a_repeated_id_is_one_problem_line_naming_it(
        build_repo, name, mutate, ids):
    """Adversarial where: an id used three times prints one line per extra
    use, or two repeated ids share a line, so the problem count no longer
    matches the number of ids in trouble."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == 1, run.out
    for identifier in ids:
        assert count_lines_naming(run.out, identifier) == 1, run.out


BLANK_ID_ROWS = [
    ("slide_id", lambda h: swap(h, 'data-slide-id="s-question"',
                                'data-slide-id=" "')),
    ("card_id", lambda h: swap(h, 'data-card-id="c-question"',
                               'data-card-id="  "')),
    ("picture_id", lambda h: swap(h, ' id="pic-question"', ' id=" "')),
    ("diagram_node_id", lambda h: swap(h, 'id="node-flat"', 'id=" "')),
]


@pytest.mark.parametrize("name,mutate", BLANK_ID_ROWS,
                         ids=[row[0] for row in BLANK_ID_ROWS])
def test_an_id_made_only_of_spaces_is_a_missing_id(build_repo, name, mutate):
    """Adversarial where: an id attribute holding only whitespace is truthy,
    so a slide, card, picture or diagram node with no usable id passes."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == 1, run.out


# ----- command line contract

def test_json_mode_prints_a_json_document_when_the_page_cannot_be_read(
        build_repo):
    """Adversarial where: with `--json` a page that cannot be read prints
    plain text on stderr and nothing on stdout, so the skill that parses the
    JSON gets an empty string."""
    run = run_page(build_repo, build_repo.root / "nowhere.html", "--json")
    assert run.code == 1, run.out
    document = json.loads(run.stdout)
    assert document.get("ok") is False, run.stdout


def test_json_carries_the_size_counts_and_ok_flag(build_repo):
    """Adversarial where: the JSON document's size, slide count, card count
    or ok flag disagrees with the page and the plain-text run, so the skill
    reads a different page than the human."""
    clean = run_check(build_repo, load_page(), "--json")
    document = json.loads(clean.stdout)
    assert document["ok"] is True, clean.out
    assert document["size"] == build_repo.page.stat().st_size
    assert (document["slides"], document["cards"]) == (5, 5)
    broken = run_check(
        build_repo, swap(load_page(), ' id="pic-question"', ""), "--json")
    assert json.loads(broken.stdout)["ok"] is False
    assert broken.code == 1, broken.out


ARGUMENT_ROWS = [
    ("no_command", []),
    ("no_page", ["check"]),
    ("two_pages", ["check", "a.html", "b.html"]),
    ("units_without_value", ["check", "a.html", "--units"]),
    ("units_unknown_value", ["check", "a.html", "--units", "bogus"]),
    ("unknown_option", ["check", "a.html", "--frobnicate"]),
]


@pytest.mark.parametrize("name,argv", ARGUMENT_ROWS,
                         ids=[row[0] for row in ARGUMENT_ROWS])
def test_a_malformed_command_line_exits_1_with_a_message(
        build_repo, name, argv):
    """Adversarial where: a missing page, a second page, `--units` with no
    or an unknown value, or an unknown option raises a traceback or exits 0
    instead of printing a usage message and exiting 1."""
    import subprocess
    from test_deck_check import LAUNCHER, clean_environment
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), "deck", *argv],
        cwd=str(build_repo.root), env=clean_environment(build_repo.root),
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Traceback" not in result.stderr, result.stderr
    assert result.stderr.strip(), "no message on stderr"


def test_the_plan_units_check_names_each_missing_part_once(build_repo):
    """Adversarial where: `--units plan` stops at the first missing part,
    prints one part twice, or passes a page that holds none of the seven
    parts of a plan."""
    run = run_check(build_repo, load_page(), "--units", "plan")
    assert run.code == 1, run.out
    for part in ("problem", "model", "roles", "data-flow", "stages",
                 "research", "you-decide"):
        assert count_lines_naming(run.out, '"%s"' % part) == 1, run.out


# ----- sections named by a card

def drop_idea_slide(html):
    return arrange_slides(
        html, ["s-overview", "s-question", "s-finding", "s-sources"])


SECTION_ROWS = [
    ("title_only_in_the_navigation", lambda h: swap(
        drop_idea_slide(h), "<nav>", "<nav>Ideas ")),
    ("title_only_in_the_page_title", lambda h: swap(
        drop_idea_slide(h), "<title>Cache layout study</title>",
        "<title>Ideas</title>")),
]


@pytest.mark.parametrize("name,mutate", SECTION_ROWS,
                         ids=[row[0] for row in SECTION_ROWS])
def test_a_section_is_named_by_a_card_not_by_other_page_text(
        build_repo, name, mutate):
    """Adversarial where: `--units sections` takes the section title in the
    navigation or the page title as proof a card names it, so a section no
    card covers passes."""
    run = run_check(build_repo, mutate(load_page()), "--units", "sections")
    assert run.code == 1, run.out
    assert "Ideas" in run.out, run.out


def test_a_section_title_inside_another_word_is_not_named(build_repo):
    """Adversarial where: the section title is matched as a substring of
    the page text, so a section titled `Lat` is "named" by the word `flat`
    and a section no card covers passes."""
    record = read_fixture("page.md").encode("utf-8") + (
        b"\n## Lat\n\nA late note nobody put on a card.\n")
    repo = with_record(build_repo, record)
    run = run_check(repo, load_page(), "--units", "sections")
    assert run.code == 1, run.out
    assert "Lat" in run.out, run.out


# ----- hidden loads the parser must see

OTHER = "https://other.example.test/"
HIDDEN_LOADS = [
    ("use_href", add_in_finding(svg_with(
        '<use href="shapes-hu.svg#a"/>')), "shapes-hu.svg"),
    ("use_xlink_href", add_in_finding(svg_with(
        '<use xlink:href="shapes-hv.svg#a"/>')), "shapes-hv.svg"),
    ("svg_image_href", add_in_finding(svg_with(
        '<image href="%spic-hw.png"/>' % OTHER)), "pic-hw.png"),
    ("svg_image_xlink_href", add_in_finding(svg_with(
        '<image xlink:href="pic-hx.png"/>')), "pic-hx.png"),
    ("css_image_set_plain_string", add_in_head(
        '<style>.x{background:image-set("bg-hy.png" 1x)}</style>'),
     "bg-hy.png"),
    ("css_url_quoted_with_parentheses", add_in_head(
        '<style>.x{background:url("bg-hz(1).png")}</style>'), "bg-hz"),
    ("iframe_srcdoc_holding_an_image", add_in_finding(
        '<iframe srcdoc="&lt;img src=pic-ib.png&gt;"></iframe>'),
     "pic-ib.png"),
    ("svg_fill_attribute_url", add_in_finding(svg_with(
        '<rect fill="url(paint-id.svg#g)"/>')), "paint-id.svg"),
    ("srcset_candidates", add_in_finding(
        '<img id="x1" alt="x" src="data:image/png;base64,%s" '
        'srcset="set-ie.png 1x, set-if.png 2x">' % TINY_PNG), "set-ie.png"),
    ("object_data", add_in_finding('<object data="obj-ig.svg"></object>'),
     "obj-ig.svg"),
    ("embed_src", add_in_finding('<embed src="emb-ih.svg">'), "emb-ih.svg"),
    ("video_poster", add_in_finding(
        '<video poster="post-ii.png"></video>'), "post-ii.png"),
    ("source_srcset", add_in_finding(
        '<picture><source srcset="src-ij.png"></picture>'), "src-ij.png"),
    ("uppercase_tag_and_attribute", add_before_body_end(
        '<SCRIPT SRC="https://cdn.example.test/up-ik.js"></SCRIPT>'),
     "up-ik.js"),
    ("unquoted_attribute", add_before_body_end(
        '<script src=https://cdn.example.test/uq-il.js></script>'),
     "uq-il.js"),
    ("entity_encoded_scheme", add_before_body_end(
        '<script src="&#104;ttps://cdn.example.test/en-im.js"></script>'),
     "en-im.js"),
    ("leading_whitespace_in_address", add_before_body_end(
        '<script src="  https://cdn.example.test/ws-in.js"></script>'),
     "ws-in.js"),
    ("xhr_open", add_before_body_end(
        '<script>var r=new XMLHttpRequest();r.open("GET","xhr-io.json");'
        '</script>'), "xhr-io.json"),
    ("import_scripts", add_before_body_end(
        '<script>importScripts("imp-ip.js");</script>'), "imp-ip.js"),
    ("worker", add_before_body_end(
        '<script>new Worker("wrk-iq.js");</script>'), "wrk-iq.js"),
    ("css_url_uppercase_function", add_in_head(
        '<style>.x{background:URL(bg-ir.png)}</style>'), "bg-ir.png"),
    ("css_import_with_url_function", add_in_head(
        '<style>@import url(imp-is.css);</style>'), "imp-is.css"),
    ("font_face_source", add_in_head(
        '<style>@font-face{font-family:f;src:url(font-it.woff2)}</style>'),
     "font-it.woff2"),
    ("inline_style_attribute", add_in_finding(
        '<p style="background:url(bg-iu.png)">x</p>'), "bg-iu.png"),
]


@pytest.mark.parametrize("name,mutate,target", HIDDEN_LOADS,
                         ids=[row[0] for row in HIDDEN_LOADS])
def test_a_load_hidden_in_markup_or_style_is_one_problem_line(
        build_repo, name, mutate, target):
    """Adversarial where: a load written through an SVG `href`, an SVG
    image, `image-set()`, an escaped or parenthesised CSS address, a
    `srcdoc`, an upper-case or unquoted attribute or an encoded scheme
    goes unseen, so the page shows blank from disk, or one load prints two
    lines."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == 1, run.out
    assert count_lines_naming(run.out, target) == 1, run.out


SCRIPT_CALLS = [
    ("web_socket", 'new WebSocket("wss://live.example.test/jx");',
     "live.example.test/jx"),
    ("event_source", 'new EventSource("https://live.example.test/jy");',
     "live.example.test/jy"),
    ("send_beacon",
     'navigator.sendBeacon("https://live.example.test/jz","x");',
     "live.example.test/jz"),
    ("image_constructor", 'new Image().src="https://live.example.test/ka";',
     "live.example.test/ka"),
    ("created_element_source",
     'var i=document.createElement("img");'
     'i.src="https://live.example.test/kb";', "live.example.test/kb"),
    ("service_worker_register",
     'navigator.serviceWorker.register("sw-kc.js");', "sw-kc.js"),
]


@pytest.mark.parametrize("name,code,target", SCRIPT_CALLS,
                         ids=[row[0] for row in SCRIPT_CALLS])
def test_a_script_network_call_with_a_literal_address_is_a_problem(
        build_repo, name, code, target):
    """Adversarial where: a script that opens a socket, an event stream, a
    beacon, an image or a service worker at an address outside the file
    passes because only `fetch`, `import`, workers and `XMLHttpRequest.open`
    are looked for, though a page opened from disk must load nothing."""
    html = add_before_body_end("<script>%s</script>" % code)(load_page())
    run = run_check(build_repo, html)
    assert run.code == 1, run.out
    assert count_lines_naming(run.out, target) == 1, run.out


NAVIGATING = [
    ("meta_refresh", add_in_head(
        '<meta http-equiv="refresh" content="0;url=https://other.example.'
        'test/kd">'), "other.example.test/kd"),
    ("base_href", add_in_head(
        '<base href="https://other.example.test/ke/">'),
     "other.example.test/ke"),
]


@pytest.mark.parametrize("name,mutate,target", NAVIGATING,
                         ids=[row[0] for row in NAVIGATING])
def test_a_refresh_or_base_address_outside_the_file_is_a_problem(
        build_repo, name, mutate, target):
    """Adversarial where: a meta refresh sends the opened page to the network
    by itself, or a base address moves every relative address to the network,
    and neither is reported because they are not `src`, `<link>` or
    `url()`."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == 1, run.out
    assert count_lines_naming(run.out, target) == 1, run.out


UNRESOLVED = [
    ("fetch_of_a_variable", 'var u=location.search;fetch(u);'),
    ("fetch_of_a_request_object", 'fetch(new Request("kf.json"));'),
    ("fetch_of_a_variable_and_text", 'var b="x";fetch(b+"/kg.json");'),
    ("dynamic_import_of_a_variable", 'var m="./kh.js";import(m);'),
    ("worker_of_a_variable", 'var w="ki.js";new Worker(w);'),
    ("xhr_open_of_a_variable",
     'var u="kj.json";var r=new XMLHttpRequest();r.open("GET",u);'),
]


@pytest.mark.parametrize("name,code", UNRESOLVED,
                         ids=[row[0] for row in UNRESOLVED])
def test_a_load_the_checker_cannot_resolve_is_never_a_silent_pass(
        build_repo, name, code):
    """Adversarial where: a `fetch`, `import()`, worker or request whose
    address is a variable or an expression cannot be read statically, and the
    page passes with exit 0 and no warning, though a page opened from disk
    must load nothing outside itself."""
    run = run_check(build_repo, add_before_body_end(
        "<script>%s</script>" % code)(load_page()))
    flagged = run.code == 1 or "warning" in run.stdout.lower()
    assert flagged, "silent pass:\n" + run.out


NOT_LOADS = [
    ("https_in_prose", add_in_finding(
        "<p>The log lives at https://logs.example.test/run/12.</p>")),
    ("code_sample_card", add_in_finding(
        '<pre><code>curl https://logs.example.test/run/12\n'
        'fetch("data-kk.json")\nimport x from "mod-kl.js"</code></pre>')),
    ("fetch_in_prose", add_in_finding(
        '<p>The loader calls fetch("data-km.json") once.</p>')),
    ("link_the_reader_clicks", add_in_finding(
        '<p><a href="https://logs.example.test/run/12">the log</a></p>')),
    ("css_comment_naming_a_url", add_in_head(
        '<style>/* was url(https://cdn.example.test/kn.png) */.x{}</style>')),
    ("script_comment_naming_a_fetch", add_before_body_end(
        '<script>/* fetch("data-ko.json") */ var a = 1;</script>')),
    ("json_data_block", add_before_body_end(
        '<script type="application/json">{"note":"fetch(\'data-kq.json\')"}'
        '</script>')),
    ("base64_payload_in_a_style_block", add_in_head(
        '<style>.x{background:url(data:image/png;base64,AAAA+/tmp/zzzz)}'
        '</style>')),
    ("base64_payload_in_a_script_string", add_before_body_end(
        '<script>var u="data:image/png;base64,AAAA=/usr/zzzz";</script>')),
    ("data_attribute_on_a_cell", add_in_finding(
        '<table><tbody><tr><td style="background:#cfe8cf" data="12">a</td>'
        '</tr></tbody></table>\n' + LEGEND)),
]


@pytest.mark.parametrize("name,mutate", NOT_LOADS,
                         ids=[row[0] for row in NOT_LOADS])
def test_text_that_only_looks_like_a_load_passes(build_repo, name, mutate):
    """Adversarial where: an address in visible text, a code sample, a
    comment, a string, a data block, a base64 payload that happens to hold a
    path-like run, or a `data` attribute on a table cell is reported as a
    load or a local path, so a clean page fails."""
    run = run_check(build_repo, mutate(load_page()))
    assert run.code == 0, run.out


# ----- local absolute paths

LOCAL_PATH_ROWS = [
    ("file_uri_posix_home", "file:///home/ex/notes-la.md", "notes-la.md"),
    ("file_uri_macos_users", "file:///Users/ex/notes-lb.md", "notes-lb.md"),
    ("unc_share", "\\\\fileserver\\share\\notes-lc.md", "notes-lc.md"),
    ("git_bash_drive", "/c/Users/ex/notes-ld.md", "notes-ld.md"),
    ("url_encoded_windows", "C%3A%5CUsers%5Cex%5Cnotes-le.md",
     "notes-le.md"),
    ("url_encoded_posix", "%2Fhome%2Fex%2Fnotes-lf.md", "notes-lf.md"),
    ("wsl_mount", "/mnt/c/Users/ex/notes-li.md", "notes-li.md"),
    ("home_tilde", "~/notes-lj.md", "notes-lj.md"),
    ("windows_profile_variable", "%USERPROFILE%\\notes-lk.md",
     "notes-lk.md"),
]


@pytest.mark.parametrize("name,path,target", LOCAL_PATH_ROWS,
                         ids=[row[0] for row in LOCAL_PATH_ROWS])
def test_a_machine_path_in_any_form_is_one_problem_line(
        build_repo, name, path, target):
    """Adversarial where: a path from the author's machine written as a file
    address, a share, an encoded drive, a root the check does not list, or a
    home-relative form goes unreported."""
    html = add_in_finding("<p>See %s for the raw log.</p>" % path)(
        load_page())
    run = run_check(build_repo, html)
    assert run.code == 1, run.out
    assert count_lines_naming(run.out, target) == 1, run.out


# ----- headline words

HEADLINE_ROWS = [
    ("26_words_split_by_line_breaks", "<br>".join(["word"] * 26) + ".", 1),
    ("25_words_split_by_line_breaks", "<br>".join(["word"] * 25) + ".", 0),
    ("26_words_in_bold_runs", " ".join(["<b>word</b>"] * 26) + ".", 1),
    ("25_hyphenated_words", " ".join(["well-known"] * 25) + ".", 0),
    ("26_hyphenated_words", " ".join(["well-known"] * 26) + ".", 1),
    ("26_words_joined_by_no_break_spaces", "&nbsp;".join(["word"] * 26) + ".",
     1),
    ("title_abbreviation_is_not_a_sentence_end",
     "Dr. Smith timed the flat layout on 400 files.", 0),
]


@pytest.mark.parametrize("name,headline,expected", HEADLINE_ROWS,
                         ids=[row[0] for row in HEADLINE_ROWS])
def test_headline_words_are_counted_as_the_reader_sees_them(
        build_repo, name, headline, expected):
    """Adversarial where: words split only by a line break are fused into
    one word and a 26-word headline passes, or a title such as `Dr.` ends a
    sentence early and a one-sentence headline fails."""
    run = run_check(build_repo, swap(load_page(), FINDING_HEADLINE, headline))
    assert run.code == expected, run.out


# ----- pictures

PICTURE_ROWS = [
    ("svg_hidden_from_assistive_tools",
     '<svg id="pic-question" aria-hidden="true" role="img" '
     'aria-label="Hidden" viewBox="0 0 4 4"><rect width="2" height="2"/><rect width="2" height="2"/><rect width="2" height="2"/>'
     '</svg>', 1),
    ("label_reference_to_nothing",
     '<svg id="pic-question" role="img" aria-labelledby="no-such-id" '
     'viewBox="0 0 4 4"><rect width="2" height="2"/><rect width="2" height="2"/><rect width="2" height="2"/></svg>', 1),
    ("svg_with_no_shape",
     '<svg id="pic-question" role="img" aria-label="Empty" '
     'viewBox="0 0 4 4"></svg>', 1),
    ("svg_not_displayed",
     '<svg id="pic-question" role="img" aria-label="Gone" '
     'style="display:none"><rect width="2" height="2"/><rect width="2" height="2"/><rect width="2" height="2"/></svg>', 1),
    ("svg_with_hidden_attribute",
     '<svg id="pic-question" role="img" aria-label="Gone" hidden>'
     '<rect width="2" height="2"/><rect width="2" height="2"/><rect width="2" height="2"/></svg>', 1),
    ("svg_zero_width",
     '<svg id="pic-question" role="img" aria-label="Flat" width="0" '
     'height="0"><rect width="2" height="2"/><rect width="2" height="2"/><rect width="2" height="2"/></svg>', 1),
    ("png_with_no_data",
     '<img id="pic-question" alt="Nothing" '
     'src="data:image/png;base64,">', 1),
    ("png_uppercase_media_type",
     '<img id="pic-question" alt="Fine" src="DATA:IMAGE/PNG;base64,%s">'
     % TINY_PNG, 0),
    ("svg_named_by_a_visible_caption",
     '<figure><svg id="pic-question" role="img" aria-labelledby="cap-q" '
     'viewBox="0 0 4 4"><rect width="2" height="2"/><rect width="2" height="2"/><rect width="2" height="2"/></svg>'
     '<figcaption id="cap-q">A caption</figcaption></figure>', 0),
]


@pytest.mark.parametrize("name,markup,expected", PICTURE_ROWS,
                         ids=[row[0] for row in PICTURE_ROWS])
def test_a_picture_nobody_can_see_or_name_is_not_a_picture(
        build_repo, name, markup, expected):
    """Adversarial where: an svg hidden from assistive tools, named by a
    reference to nothing, empty, not displayed or sized zero, or an image
    with an empty payload, satisfies the "holds a named picture" rule, or a
    captioned svg is refused."""
    run = run_check(
        build_repo, replace_svg(load_page(), "pic-question", markup))
    assert run.code == expected, run.out


# ----- record lines

def record_with_line_endings(text, ending):
    return text.replace("\n", ending).encode("utf-8")


RECORD_ROWS = [
    ("crlf_record_clean_page", lambda t: record_with_line_endings(t, "\r\n"),
     "page@{COMMIT}:6-8", 0),
    ("crlf_record_blank_line", lambda t: record_with_line_endings(t, "\r\n"),
     "page@{COMMIT}:5", 1),
    ("crlf_record_last_line", lambda t: record_with_line_endings(t, "\r\n"),
     "page@{COMMIT}:14", 0),
    ("crlf_record_past_the_end", lambda t: record_with_line_endings(
        t, "\r\n"), "page@{COMMIT}:15", 1),
    ("last_line_without_trailing_newline", lambda t: t.rstrip("\n").encode(
        "utf-8"), "page@{COMMIT}:14", 0),
    ("line_after_a_trailing_blank_line", lambda t: (t + "\n").encode("utf-8"),
     "page@{COMMIT}:15", 1),
]


@pytest.mark.parametrize("name,render,note,expected", RECORD_ROWS,
                         ids=[row[0] for row in RECORD_ROWS])
def test_record_line_numbers_hold_for_any_line_ending_or_ending_state(
        build_repo, name, render, note, expected):
    """Adversarial where: a CRLF record keeps a carriage return on blank
    lines so they read as text, the last line of a record with no final
    newline is counted past the end, or a trailing blank line is read as
    content."""
    repo = with_record(build_repo, render(read_fixture("page.md")))
    html = swap(load_page(), 'data-src="page@{COMMIT}:6-8"',
                'data-src="%s"' % note)
    run = run_check(repo, html)
    assert run.code == expected, run.out


LINE_ROWS = [
    ("line_zero", "0", 1),
    ("range_from_zero", "0-3", 1),
    ("negative_line", "-1", 1),
    ("reversed_range", "9-3", 1),
    ("single_line_range", "3-3", 0),
    ("digits_beyond_the_integer_text_limit", "9" * 5000, 1),
    ("range_ending_in_a_huge_number", "1-" + "9" * 5000, 1),
]


@pytest.mark.parametrize("name,lines,expected", LINE_ROWS,
                         ids=[row[0] for row in LINE_ROWS])
def test_odd_line_numbers_are_problems_or_passes_never_crashes(
        build_repo, name, lines, expected):
    """Adversarial where: a zero, negative, reversed or 5,000-digit line
    number raises an uncaught error or passes, or a one-line range `3-3` is
    refused."""
    html = swap(load_page(), 'data-src="page@{COMMIT}:6-8"',
                'data-src="page@{COMMIT}:%s"' % lines)
    run = run_check(build_repo, html)
    assert run.code == expected, run.out


def test_a_huge_range_prints_a_bounded_number_of_problem_lines(build_repo):
    """Adversarial where: a card citing lines 1 to 100,000 of a 14-line record
    prints one problem line per blank or missing line, tens of thousands in
    all, so the output buries the real problems and the skill's read of it."""
    html = swap(load_page(), 'data-src="page@{COMMIT}:6-8"',
                'data-src="page@{COMMIT}:1-100000"')
    run = run_check(build_repo, html)
    assert run.code == 1, run.out[:300]
    assert len(run.out.splitlines()) <= 60, len(run.out.splitlines())


def test_a_branch_named_like_the_commit_abbreviation_does_not_move_the_read(
        build_repo):
    """Adversarial where: a branch or tag whose name equals the abbreviated
    commit the page cites wins over the commit in git's name lookup, so the
    lines are read from another commit and a correct page fails."""
    prefix = build_repo.commit[:7]
    run_git(build_repo.root, "branch", prefix, build_repo.early_commit)
    html = swap(load_page(), 'data-src="page@{COMMIT}:6-8"',
                'data-src="page@%s:6-8"' % prefix)
    run = run_check(build_repo, html)
    assert run.code == 0, run.out


def test_a_record_renamed_after_the_cited_commit_is_read_at_that_commit(
        build_repo):
    """Adversarial where: the record is read by its current path, so a page
    citing the commit before a rename fails against the moved file, or a page
    citing the commit after the rename passes against a record that no longer
    has that name there."""
    root = build_repo.root
    run_git(root, "mv", RECORD_PATH, ".compass/plans/other.md")
    run_git(root, "commit", "-q", "-m", "rename the record")
    renamed = run_git(root, "rev-parse", "HEAD")
    before = run_check(build_repo, load_page())
    assert before.code == 0, before.out
    after = run_check(build_repo._replace(commit=renamed), load_page())
    assert after.code == 1, after.out


# ----- hostile input

def run_bytes(repo, payload, *flags):
    repo.page.write_bytes(payload)
    return run_page(repo, repo.page, *flags)


def clean_page(repo):
    return load_page().replace(COMMIT_MARK, repo.commit)


def test_a_byte_order_mark_or_other_line_endings_do_not_fail_a_clean_page(
        build_repo):
    """Adversarial where: a byte-order mark, CRLF or bare CR line endings in
    the page text turn a clean page into a failing one."""
    page = clean_page(build_repo)
    for label, payload in (
            ("bom", b"\xef\xbb\xbf" + page.encode("utf-8")),
            ("crlf", page.replace("\n", "\r\n").encode("utf-8")),
            ("cr", page.replace("\n", "\r").encode("utf-8"))):
        run = run_bytes(build_repo, payload)
        assert run.code == 0, (label, run.out)


HOSTILE_PAGES = [
    ("empty_file", b""),
    ("one_open_bracket", b"<"),
    ("all_byte_values", bytes(range(256)) * 50),
    ("utf16_page", None),
    ("invalid_utf8_inside_a_clean_page", None),
    ("nul_bytes_inside_a_clean_page", None),
    ("script_never_closed", None),
    ("comment_never_closed", None),
    ("tag_never_closed", None),
    ("5000_nested_divs", None),
    ("100000_nested_divs", None),
    ("50000_nested_spans_in_a_card", None),
]


def hostile_payload(name, page):
    text = page
    if name == "utf16_page":
        return text.encode("utf-16")
    if name == "invalid_utf8_inside_a_clean_page":
        return text.encode("utf-8").replace(b"Cache", b"Caf\xe9")
    if name == "nul_bytes_inside_a_clean_page":
        return text.encode("utf-8").replace(b"Cache", b"Ca\x00che")
    if name == "script_never_closed":
        return text.replace("</body>", "<script>fetch('a.json');").encode()
    if name == "comment_never_closed":
        return text.replace("</body>", "<!-- ").encode()
    if name == "tag_never_closed":
        return text.replace("</body>", '<img src="').encode()
    if name == "5000_nested_divs":
        return text.replace(
            "</body>", "<div>" * 5000 + "x" + "</div>" * 5000 + "</body>"
        ).encode()
    if name == "100000_nested_divs":
        return text.replace(
            "</body>", "<div>" * 100000 + "x" + "</div>" * 100000 + "</body>"
        ).encode()
    return text.replace(
        "<p>Section: Findings</p>",
        "<p>Section: Findings</p>" + "<span>" * 50000 + "x"
        + "</span>" * 50000).encode()


@pytest.mark.parametrize("name,payload", HOSTILE_PAGES,
                         ids=[row[0] for row in HOSTILE_PAGES])
def test_hostile_bytes_end_in_exit_0_or_1_without_a_traceback(
        build_repo, name, payload):
    """Adversarial where: an empty file, binary bytes, another encoding, a
    NUL byte, an unclosed script, comment or tag, or very deep nesting
    raises an uncaught error or hangs instead of ending in a clean verdict."""
    if payload is None:
        payload = hostile_payload(name, clean_page(build_repo))
    started = time.monotonic()
    run = run_bytes(build_repo, payload)
    assert run.code in (0, 1), run.out
    assert time.monotonic() - started < 60


def test_a_ten_megabyte_page_is_checked_in_seconds(build_repo):
    """Adversarial where: the check re-scans the page for each rule or each
    element so a 10 MB page takes minutes, or a page of 20,000 loads prints
    its problems past the point of being read."""
    page = clean_page(build_repo).replace(
        "</body>", "<div>" + ("x" * 1000 + "\n") * 10000 + "</div></body>")
    started = time.monotonic()
    run = run_bytes(build_repo, page.encode("utf-8"))
    elapsed = time.monotonic() - started
    assert run.code == 0, run.out[:300]
    assert elapsed < 15, elapsed


QUADRATIC_ROWS = [
    ("unclosed_url_functions", "<style>" + "url(" * 20000 + "</style>",
     "</head>"),
    ("many_import_words", "<script>" + "import " * 15000 + "</script>",
     "</body>"),
    ("url_function_then_spaces", "<style>url(" + " " * 3000 + "</style>",
     "</head>"),
]


@pytest.mark.parametrize("name,markup,anchor", QUADRATIC_ROWS,
                         ids=[row[0] for row in QUADRATIC_ROWS])
def test_a_repetitive_script_or_style_is_checked_in_linear_time(
        build_repo, name, markup, anchor):
    """Adversarial where: a pattern that rescans the rest of the text from
    each of its starting points makes a 100 KB style or script cost many
    seconds, so a hostile or minified page hangs the check."""
    html = swap(load_page(), anchor, markup + anchor)
    started = time.monotonic()
    run = run_check(build_repo, html)
    elapsed = time.monotonic() - started
    assert run.code in (0, 1), run.out[:300]
    assert elapsed < 6, "%s took %.1fs" % (name, elapsed)


def test_a_page_outside_any_repository_reports_problems_not_a_crash(
        build_repo, tmp_path):
    """Adversarial where: a page copied out of its repository makes the record
    read raise instead of printing one problem line per card naming the
    record that cannot be read."""
    stray = tmp_path / "stray"
    stray.mkdir()
    page = stray / "page.html"
    page.write_bytes(clean_page(build_repo).encode("utf-8"))
    run = run_page(build_repo, page)
    assert run.code == 1, run.out
    assert run.out.count("page.md") >= 5, run.out


def test_a_relative_page_path_and_flag_order_give_the_same_verdict(
        build_repo):
    """Adversarial where: a page named by a path relative to the working
    directory, or `--json` before the page, is read differently from the
    absolute form."""
    import subprocess
    from test_deck_check import LAUNCHER, clean_environment
    build_repo.page.write_bytes(clean_page(build_repo).encode("utf-8"))
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), "deck", "check", "--json",
         PAGE_PATH],
        cwd=str(build_repo.root), env=clean_environment(build_repo.root),
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["ok"] is True


def test_a_record_line_that_only_mentions_the_guess_token_is_not_a_guess():
    """Adversarial where: a line that describes the guess rule in a code span,
    such as "every line holding `[guess` is named", is taken for a guess the
    overview must quote."""
    import decklib
    assert not decklib.GUESS_IN_TEXT.search(
        decklib.INLINE_CODE.sub("", "every record line holding `[guess` is named there"))
    assert not decklib.GUESS_IN_TEXT.search(
        decklib.INLINE_CODE.sub("", "write `[guess: words]` in the card text"))
    assert decklib.GUESS_IN_TEXT.search(
        decklib.INLINE_CODE.sub("", "The disk was idle. [guess: the disk was idle]"))
