"""Tests for the card-source format comparison harness: `compare.py`.

Adversarial themes: a byte comparison that normalises line endings, trailing
whitespace or encoding calls two different pages the same; a standard-library
check that matches on a name prefix lets third-party packages through (and one
that hardcodes "yaml" lets every other outsider through); a diff counter that
skips lines starting with "---" or "+++" undercounts changed lines whose text
begins with dashes, and one that compares line sets ignores repeated lines; a
winner picker that lets a failing form with fewer diff lines win, that treats
0 as "no value", that lets list order break a tie, or that breaks a tie toward
the wrong form defeats the pass rule fixed before any run.

Module contract the tests pin
-----------------------------
compare.py   (importable from bench/card-source/)
    rebuilds_same_bytes(original, rebuilt) -> bool
        original, rebuilt   bytes. True only when the two are byte-for-byte
                            equal: no normalisation of any kind.
    count_diff_lines(before, after) -> int
        before, after   str, the whole source file before and after one card
                        changed. Returns the number of lines a zero-context
                        unified diff marks removed plus the number it marks
                        added; file headers are not counted. 0 when equal.
    form_passes(result) -> bool
        result   dict holding at least
                   "same_bytes"      bool, the output of rebuilds_same_bytes
                   "reader_modules"  list[str], the modules the CLI reader for
                                     the form imports (dotted names allowed;
                                     a reader that imports nothing gives [])
        True when same_bytes is True and every module's top-level package is
        in the standard library (sys.stdlib_module_names).
    pick_winner(results) -> str | None
        results   list of dicts, each holding the keys form_passes reads plus
                    "form"        str: "json", "yaml" or "markdown"
                    "diff_lines"  int, the output of count_diff_lines
        Returns the "form" of the passing result with the fewest diff_lines.
        A tie among passing forms that includes "json" returns "json".
        Returns None when no form passes. The result does not depend on the
        order of the list.
"""

import itertools
import sys
from pathlib import Path

import pytest

CARD_SOURCE_DIR = Path(__file__).resolve().parent.parent
if str(CARD_SOURCE_DIR) not in sys.path:
    sys.path.insert(0, str(CARD_SOURCE_DIR))

import compare  # noqa: E402


def _result(form, diff_lines, same_bytes=True, reader_modules=("json",)):
    return {
        "form": form,
        "diff_lines": diff_lines,
        "same_bytes": same_bytes,
        "reader_modules": list(reader_modules),
    }


def test_rebuilds_same_bytes_demands_byte_equality():
    """Adversarial where: a comparison that strips trailing whitespace,
    normalises CRLF, decodes before comparing, or checks only a prefix or a
    length calls a rebuilt page equal to the committed one when one byte
    differs, so a form that cannot reproduce the page passes the first gate."""
    page = ("<p>caf\u00e9</p>\n" * 600).encode("utf-8")
    rows = {
        "identical": (page, page, True),
        "one trailing newline added": (page, page + b"\n", False),
        "one trailing newline lost": (page, page[:-1], False),
        "last byte changed in a long page": (page, page[:-1] + b"X", False),
        "crlf for lf, same length class": (b"a\nb\n", b"a\r\nb\r\n", False),
        "utf-8 e-acute against latin-1 e-acute": (
            "caf\u00e9".encode("utf-8"),
            "caf\u00e9".encode("latin-1"),
            False,
        ),
        "byte order mark prefixed": (page, b"\xef\xbb\xbf" + page, False),
        "interior space for tab": (b"a\tb", b"a b", False),
    }
    for name, (original, rebuilt, expected) in rows.items():
        with_name = f"{name}: {compare.rebuilds_same_bytes(original, rebuilt)!r}"
        assert compare.rebuilds_same_bytes(original, rebuilt) is expected, with_name


def test_count_diff_lines_counts_removed_plus_added_lines():
    """Adversarial where: a counter that skips lines starting with "---" or
    "+++" (mistaking them for diff headers), compares line sets so repeated
    lines vanish, or counts only added lines reports a changed card as cheaper
    than it is, which reorders the forms on the one number the winner is
    picked by."""
    rows = {
        "equal files": ("a\nb\n", "a\nb\n", 0),
        "one line replaced": ("a\nb\nc\n", "a\nX\nc\n", 2),
        "one line appended": ("a\nb\n", "a\nb\nc\n", 1),
        "one line removed": ("a\nb\nc\n", "a\nc\n", 1),
        "one line grows to three": ("a\nb\nc\n", "a\nb1\nb2\nb3\nc\n", 4),
        "two separate edits": ("a\nb\nc\nd\ne\n", "a\nX\nc\nY\ne\n", 4),
        "removed line begins with dashes": ("a\n-- b\n", "a\nc\n", 2),
        "added line begins with pluses": ("a\nc\n", "a\n++ b\n", 2),
        "repeated line dropped once": ("x\nx\nx\n", "x\nx\n", 1),
        "no trailing newline, last line changed": ("a\nb", "a\nc", 2),
    }
    for name, (before, after, expected) in rows.items():
        got = compare.count_diff_lines(before, after)
        assert got == expected, f"{name}: expected {expected}, got {got}"


def test_form_passes_needs_same_bytes_and_a_stdlib_only_reader():
    """Adversarial where: a gate that checks only one of the two conditions,
    that matches stdlib by name prefix ("jsonschema" starts with "json"), that
    hardcodes the single module "yaml", that looks only at the first module of
    the list, or that ignores dotted names lets a form through that the CLI
    cannot read with the standard library alone, or one that rebuilds a
    different page."""
    rows = {
        "same bytes, json": (True, ["json"], True),
        "same bytes, no imports at all": (True, [], True),
        "same bytes, several stdlib modules": (True, ["json", "re", "pathlib"], True),
        "same bytes, dotted stdlib module": (True, ["xml.etree.ElementTree"], True),
        "same bytes, tomllib": (True, ["tomllib"], True),
        "same bytes, yaml": (True, ["yaml"], False),
        "same bytes, dotted yaml module": (True, ["yaml.constructor"], False),
        "same bytes, ruamel.yaml": (True, ["ruamel.yaml"], False),
        "same bytes, jsonschema shares the json prefix": (True, ["jsonschema"], False),
        "same bytes, outsider listed last": (True, ["json", "re", "yaml"], False),
        "same bytes, outsider listed first": (True, ["yaml", "json"], False),
        "different bytes, stdlib reader": (False, ["json"], False),
        "different bytes, no imports": (False, [], False),
        "different bytes, outside reader": (False, ["yaml"], False),
    }
    for name, (same_bytes, modules, expected) in rows.items():
        result = _result("x", 1, same_bytes=same_bytes, reader_modules=modules)
        got = compare.form_passes(result)
        assert got is expected, f"{name}: expected {expected}, got {got}"


def test_pick_winner_takes_the_fewest_diff_lines_among_passing_forms():
    """Adversarial where: a picker that takes the minimum over every form
    instead of the passing ones lets a form that cannot rebuild the page, or
    cannot be read with the standard library, win on a low diff count; one
    that drops a diff count of 0 as falsy skips the cheapest form; one that
    compares by string order picks 10 below 9."""
    rows = {
        "markdown cheaper than json": (
            [_result("json", 8), _result("markdown", 4)],
            "markdown",
        ),
        "json cheaper than markdown": (
            [_result("json", 4), _result("markdown", 8)],
            "json",
        ),
        "one line apart is not a tie": (
            [_result("json", 6), _result("markdown", 5)],
            "markdown",
        ),
        "one line apart the other way": (
            [_result("json", 5), _result("markdown", 6)],
            "json",
        ),
        "yaml fails the reader and has the fewest lines": (
            [
                _result("json", 6),
                _result("yaml", 2, reader_modules=["yaml"]),
                _result("markdown", 9),
            ],
            "json",
        ),
        "markdown fails the bytes and has the fewest lines": (
            [
                _result("json", 6),
                _result("yaml", 8, reader_modules=["yaml"]),
                _result("markdown", 1, same_bytes=False, reader_modules=[]),
            ],
            "json",
        ),
        "only markdown passes": (
            [
                _result("json", 3, same_bytes=False),
                _result("yaml", 3, reader_modules=["yaml"]),
                _result("markdown", 40, reader_modules=[]),
            ],
            "markdown",
        ),
        "zero diff lines still ranks": (
            [_result("json", 3), _result("markdown", 0, reader_modules=[])],
            "markdown",
        ),
        "diff counts compare as numbers, not text": (
            [_result("json", 10), _result("markdown", 9, reader_modules=[])],
            "markdown",
        ),
    }
    for name, (results, expected) in rows.items():
        got = compare.pick_winner(results)
        assert got == expected, f"{name}: expected {expected!r}, got {got!r}"


def test_pick_winner_breaks_a_tie_toward_json():
    """Adversarial where: a picker that keeps the first minimum seen, or the
    last, lets list order decide a tie, so the answer flips
    with how the harness happens to list the forms instead of going to JSON,
    which needs no new reader."""
    rows = {
        "json first": [_result("json", 6), _result("markdown", 6)],
        "json last": [_result("markdown", 6), _result("json", 6)],
        "json in the middle of three": [
            _result("markdown", 6, reader_modules=[]),
            _result("json", 6),
            _result("yaml", 6),
        ],
        "tie only among the passing, failing form has fewer lines": [
            _result("yaml", 6),
            _result("markdown", 2, same_bytes=False),
            _result("json", 6),
        ],
    }
    for name, results in rows.items():
        got = compare.pick_winner(results)
        assert got == "json", f"{name}: expected 'json', got {got!r}"


def test_pick_winner_returns_none_when_no_form_passes():
    """Adversarial where: a picker that falls back to the overall minimum, or
    to "json", when nothing passes reports a winner for a stage in which no
    form can be adopted, and a file format would be fixed on it."""
    results = [
        _result("json", 6, same_bytes=False),
        _result("yaml", 3, reader_modules=["yaml"]),
        _result("markdown", 4, same_bytes=False, reader_modules=[]),
    ]
    assert compare.pick_winner(results) is None
    assert compare.pick_winner([]) is None


def test_pick_winner_does_not_depend_on_list_order():
    """Adversarial where: any ordering dependence in the picker (first or last
    match wins, stable sort leaking input order) means the same measurements
    yield different answers across runs. Metamorphic: every permutation of
    one set of results names the same winner."""
    mixed = [
        _result("json", 7),
        _result("yaml", 2, reader_modules=["yaml"]),
        _result("markdown", 5, reader_modules=[]),
    ]
    tied = [
        _result("json", 5),
        _result("markdown", 5, reader_modules=[]),
        _result("yaml", 5),
    ]
    for name, results, expected in (
        ("distinct", mixed, "markdown"),
        ("tied", tied, "json"),
    ):
        for ordering in itertools.permutations(results):
            got = compare.pick_winner(list(ordering))
            order = [r["form"] for r in ordering]
            assert got == expected, f"{name} order {order}: got {got!r}"
