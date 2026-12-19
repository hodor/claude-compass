"""Tests for the SVG animation probe's pass rule: `probe.py`.

Adversarial themes: a check that treats a missing place, size or licence as a
pass; a size cutoff that is off by one at the limit; a licence test that lets
copyleft or unknown text through; a picker that returns the first of two equal
winners, or lets a candidate marked Bad, unmarked, or failing the rule win.

Module contract the tests pin
-----------------------------
probe.py   (importable from bench/svg-animation/)
    The size limit is 61440 bytes (60 KB, 1 KB = 1024 bytes); the places a
    candidate must run from a page opened from disk are "browser", "obsidian"
    and "vscode".
    passes(candidate) -> bool
        candidate   dict {"name": str,
                          "runs_from_disk": {place: bool, ...},
                          "licence": str (SPDX id) | None,
                          "added_bytes": int | None}
        returns     True only when every one of the three places is present in
                    "runs_from_disk" and True, the licence is a permissive
                    one that allows shipping (MIT, Apache-2.0, BSD-3-Clause),
                    and added_bytes is an int <= 61440. A missing or
                    None field, an unknown licence, a copyleft licence, and a
                    place left out all give False, never an exception.
    choose(candidates, marks) -> str | None
        candidates  list of candidate dicts.
        marks       {name: "Good" | "Bad"}; a name with no entry is unmarked.
        returns     the name of the candidate that passes(), is marked "Good"
                    and has the smallest added_bytes among those; None when
                    no candidate qualifies or when two or more qualifying
                    candidates share the smallest added_bytes. The result
                    does not depend on the order of `candidates`.
"""

import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
PROBE_DIR = TESTS_DIR.parent
if str(PROBE_DIR) not in sys.path:
    sys.path.insert(0, str(PROBE_DIR))

import probe  # noqa: E402

LIMIT = 61440
ALL_PLACES = {"browser": True, "obsidian": True, "vscode": True}


def cand(name, *, places=None, licence="MIT", added_bytes=40000):
    return {
        "name": name,
        "runs_from_disk": dict(ALL_PLACES if places is None else places),
        "licence": licence,
        "added_bytes": added_bytes,
    }


def test_passes_requires_every_place_a_shippable_licence_and_the_size_limit():
    """Adversarial where: a pass check that ignores one webview, accepts a
    missing key as true, lets GPL or unknown licence text through, or uses
    `<` instead of `<=` at 61440 bytes (and `<=` at 61441)."""
    rows = [
        ("all three, MIT, well under limit", cand("a"), True),
        ("Apache-2.0 is shippable", cand("a", licence="Apache-2.0"), True),
        ("BSD-3-Clause is shippable", cand("a", licence="BSD-3-Clause"), True),
        ("plain CSS or SMIL adds zero bytes", cand("a", added_bytes=0), True),
        ("exactly at the limit", cand("a", added_bytes=LIMIT), True),
        ("one byte over the limit", cand("a", added_bytes=LIMIT + 1), False),
        (
            "browser fails alone",
            cand("a", places={**ALL_PLACES, "browser": False}),
            False,
        ),
        (
            "obsidian fails alone",
            cand("a", places={**ALL_PLACES, "obsidian": False}),
            False,
        ),
        (
            "vscode fails alone",
            cand("a", places={**ALL_PLACES, "vscode": False}),
            False,
        ),
        (
            "vscode key missing, others true",
            cand("a", places={"browser": True, "obsidian": True}),
            False,
        ),
        ("no places recorded", cand("a", places={}), False),
        ("GPL-3.0-only", cand("a", licence="GPL-3.0-only"), False),
        ("AGPL-3.0-only", cand("a", licence="AGPL-3.0-only"), False),
        ("unknown licence text", cand("a", licence="see website"), False),
        ("empty licence", cand("a", licence=""), False),
        ("no licence recorded", cand("a", licence=None), False),
        ("size not measured", cand("a", added_bytes=None), False),
    ]
    wrong = []
    for label, candidate, want in rows:
        got = probe.passes(candidate)
        if got is not want:
            wrong.append(f"{label}: want {want!r}, got {got!r}")
    assert not wrong, "\n".join(wrong)


def test_choose_picks_the_smallest_good_passing_candidate_and_no_one_on_a_tie():
    """Adversarial where: a picker that takes the first of two equal sizes, lets
    a smaller candidate win while marked Bad or unmarked or failing the pass
    rule, ignores marks, or depends on list order."""
    big_ok = cand("big", added_bytes=50000)
    small_ok = cand("small", added_bytes=12345)
    mid_ok = cand("mid", added_bytes=30001)
    tiny_bad_mark = cand("tiny-bad", added_bytes=100)
    tiny_unmarked = cand("tiny-unmarked", added_bytes=200)
    tiny_fails_rule = cand("tiny-fails", added_bytes=300, licence="GPL-3.0-only")
    tiny_too_big = cand("over", added_bytes=LIMIT + 1)
    twin_a = cand("twin-a", added_bytes=7000)
    twin_b = cand("twin-b", added_bytes=7000)
    pricey_a = cand("pricey-a", added_bytes=55555)
    pricey_b = cand("pricey-b", added_bytes=55555)

    good = "Good"
    rows = [
        (
            "smallest Good wins",
            [big_ok, small_ok, mid_ok],
            {"big": good, "small": good, "mid": good},
            "small",
        ),
        (
            "only the Good one counts",
            [big_ok, small_ok],
            {"big": good, "small": "Bad"},
            "big",
        ),
        (
            "smaller candidate marked Bad is skipped",
            [tiny_bad_mark, mid_ok],
            {"tiny-bad": "Bad", "mid": good},
            "mid",
        ),
        (
            "smaller unmarked candidate is skipped",
            [tiny_unmarked, mid_ok],
            {"mid": good},
            "mid",
        ),
        (
            "smaller Good candidate failing the rule is skipped",
            [tiny_fails_rule, mid_ok],
            {"tiny-fails": good, "mid": good},
            "mid",
        ),
        (
            "Good candidate over the limit is skipped",
            [tiny_too_big, mid_ok],
            {"over": good, "mid": good},
            "mid",
        ),
        (
            "a tie at the smallest size goes to no one",
            [twin_a, twin_b, big_ok],
            {"twin-a": good, "twin-b": good, "big": good},
            None,
        ),
        (
            "tie order reversed goes to no one",
            [big_ok, twin_b, twin_a],
            {"twin-a": good, "twin-b": good, "big": good},
            None,
        ),
        (
            "a tie above the smallest does not matter",
            [small_ok, pricey_a, pricey_b],
            {"small": good, "pricey-a": good, "pricey-b": good},
            "small",
        ),
        (
            "an equal-size twin marked Bad is no tie",
            [twin_a, twin_b],
            {"twin-a": good, "twin-b": "Bad"},
            "twin-a",
        ),
        (
            "an equal-size twin failing the rule is no tie",
            [twin_a, cand("twin-gpl", added_bytes=7000, licence="GPL-3.0-only")],
            {"twin-a": good, "twin-gpl": good},
            "twin-a",
        ),
        (
            "no one marked Good",
            [big_ok, small_ok],
            {"big": "Bad", "small": "Bad"},
            None,
        ),
        ("no marks at all", [big_ok, small_ok], {}, None),
        ("no candidates", [], {"ghost": good}, None),
        (
            "a mark for a name not in the list is ignored",
            [big_ok],
            {"big": good, "ghost": good},
            "big",
        ),
    ]
    wrong = []
    for label, candidates, marks, want in rows:
        got = probe.choose(candidates, marks)
        if got != want:
            wrong.append(f"{label}: want {want!r}, got {got!r}")
    assert not wrong, "\n".join(wrong)
