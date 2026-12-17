"""The verdict rule, the result table and the blinded judge of findings.

Adversarial themes: the rule compares a difference to the run-to-run spread with a
strict boundary, the verdict needs the same direction on every axis, and the judge
never sees which arm wrote a finding.
"""

import json

import pytest

from blinding_helpers import VERDICT_CHANGES, VERDICT_INCONCLUSIVE, VERDICT_NONE, load


def test_an_axis_differs_only_when_the_arm_difference_is_larger_than_the_repeat_spread():
    """Adversarial where: the comparison is not strict (a difference equal to the
    spread counts), the spread is taken from one arm, summed across arms or left out,
    the difference has the wrong sign convention, or a single repeat per arm crashes
    on an empty range."""
    score = load("score")
    rows = {
        "clear gain for shown": ([0.5, 0.5], [1.0, 1.0], 0.5, 0.0, True, "shown_higher"),
        "clear gain for hidden": ([1.0, 1.0], [0.5, 0.5], -0.5, 0.0, True, "hidden_higher"),
        "difference equal to spread": ([0.25, 0.75], [1.0, 1.0], 0.5, 0.5, False, None),
        "spread taken from the larger arm range": ([0.0, 0.0], [0.25, 0.75], 0.5, 0.5, False, None),
        "spread is the larger range, not the sum": ([0.0, 0.25], [0.5, 0.75], 0.5, 0.25, True, "shown_higher"),
        "one repeat per arm": ([0.25], [0.5], 0.25, 0.0, True, "shown_higher"),
        "no difference and no spread": ([0.5, 0.5], [0.5, 0.5], 0.0, 0.0, False, None),
    }
    for name, (hidden, shown, difference, spread, differs, direction) in rows.items():
        result = score.axis_result(hidden, shown)
        assert result["difference"] == pytest.approx(difference), name
        assert result["spread"] == pytest.approx(spread), name
        assert result["differs"] is differs, name
        if differs:
            assert result["direction"] == direction, name


def test_an_arm_with_no_recorded_runs_is_refused_instead_of_scored():
    """Adversarial where: an arm whose runs all failed yields a mean of nothing, and
    the rule returns a verdict from half the data instead of stopping."""
    score = load("score")
    with pytest.raises(ValueError):
        score.axis_result([], [0.5, 0.5])
    with pytest.raises(ValueError):
        score.axis_result([0.5, 0.5], [])


def _axis(hidden, shown):
    return {"hidden": hidden, "shown": shown}


STRONG_SHOWN = _axis([0.25, 0.25], [1.0, 1.0])
STRONG_HIDDEN = _axis([1.0, 1.0], [0.25, 0.25])
FLAT = _axis([0.5, 0.5], [0.5, 0.5])
AT_SPREAD = _axis([0.25, 0.75], [1.0, 1.0])


def test_the_verdict_needs_every_axis_to_differ_in_one_direction():
    """Adversarial where: the verdict calls a change when two of three axes differ,
    when three differ in opposite directions, or reads a difference equal to its
    spread as a change; and a clean "no change" is confused with "inconclusive"."""
    score = load("score")
    table = {
        "all three favour shown": ([STRONG_SHOWN, STRONG_SHOWN, STRONG_SHOWN], VERDICT_CHANGES),
        "all three favour hidden": ([STRONG_HIDDEN, STRONG_HIDDEN, STRONG_HIDDEN], VERDICT_CHANGES),
        "three differ in mixed directions": ([STRONG_SHOWN, STRONG_SHOWN, STRONG_HIDDEN], VERDICT_INCONCLUSIVE),
        "one axis differs": ([STRONG_SHOWN, FLAT, FLAT], VERDICT_INCONCLUSIVE),
        "two axes differ the same way": ([STRONG_SHOWN, STRONG_SHOWN, FLAT], VERDICT_INCONCLUSIVE),
        "no axis differs": ([FLAT, FLAT, FLAT], VERDICT_NONE),
        "differences all equal their spread": ([AT_SPREAD, AT_SPREAD, AT_SPREAD], VERDICT_NONE),
    }
    for name, (axes, expected) in table.items():
        results = [score.axis_result(a["hidden"], a["shown"]) for a in axes]
        assert score.decide_verdict(results) == expected, name


def test_the_verdict_ignores_the_order_of_the_axes():
    """Adversarial where: the verdict reads the first axis as a reference (or the
    last), so permuting the same three results changes the outcome."""
    score = load("score")
    base = [score.axis_result(a["hidden"], a["shown"]) for a in (STRONG_SHOWN, FLAT, STRONG_HIDDEN)]
    verdicts = {
        score.decide_verdict([base[i] for i in order])
        for order in ((0, 1, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0))
    }
    assert verdicts == {VERDICT_INCONCLUSIVE}


def test_the_result_table_has_one_row_per_arm_per_axis():
    """Adversarial where: an axis or an arm is missing from the table, an arm is
    listed twice, or the mean of the repeats is replaced by one repeat's value."""
    score = load("score")
    recalls = {
        1: {"hidden": [0.25, 0.75], "shown": [0.5, 1.0]},
        3: {"hidden": [0.0, 0.5], "shown": [0.25, 0.25]},
        4: {"hidden": [1.0, 1.0], "shown": [0.75, 0.5]},
    }
    rows = score.result_rows(recalls)
    assert len(rows) == 6
    assert {(row["axis"], row["arm"]) for row in rows} == {
        (axis, arm) for axis in (1, 3, 4) for arm in ("hidden", "shown")
    }
    by_cell = {(row["axis"], row["arm"]): row for row in rows}
    assert by_cell[(1, "hidden")]["mean_recall"] == pytest.approx(0.5)
    assert by_cell[(3, "shown")]["mean_recall"] == pytest.approx(0.25)
    assert by_cell[(4, "shown")]["mean_recall"] == pytest.approx(0.625)
    assert all(row["runs"] == 2 for row in rows)
    table = score.result_table(rows)
    lines = table.splitlines()
    assert sum("hidden" in line for line in lines) == 3
    assert sum("shown" in line for line in lines) == 3


def _records():
    return [
        {"arm": "hidden", "axis": 1, "repeat": 0, "text": "Snowballing adds 90 percent of papers after one round."},
        {"arm": "shown", "axis": 1, "repeat": 0, "text": "Percentile ranking beats raw counts for recent work."},
        {"arm": "hidden", "axis": 3, "repeat": 1, "text": "Two services disagree on citing works."},
    ]


def test_the_judge_prompt_carries_the_findings_and_the_solution_but_no_arm_label():
    """Adversarial where: the prompt names the arm (in a field, a heading or a run
    id), so the judge's stance follows the label instead of the finding; and the
    prompt differs when only the arm labels are swapped, which leaks the arm."""
    score = load("score")
    records = _records()
    prompt = score.build_judge_prompt(records, "Zorblax ledger")
    assert "Zorblax ledger" in prompt
    for record in records:
        assert record["text"] in prompt
    lowered = prompt.lower()
    assert "hidden" not in lowered
    assert "shown" not in lowered
    swapped = [dict(r, arm="shown" if r["arm"] == "hidden" else "hidden") for r in records]
    assert score.build_judge_prompt(swapped, "Zorblax ledger") == prompt


def test_judged_findings_get_a_stance_by_order_and_keep_their_arm():
    """Adversarial where: stances are matched to the wrong finding, the arm is lost
    after judging so shares cannot be grouped, a reply of the wrong length is
    accepted, or a label outside support, contradict and ignore passes through."""
    score = load("score")
    seen = []

    def ask(prompt):
        seen.append(prompt)
        return json.dumps(["contradict", "support", "ignore"])

    judged = score.judge_findings(_records(), "Zorblax ledger", ask)
    assert [(r["arm"], r["stance"]) for r in judged] == [
        ("hidden", "contradict"),
        ("shown", "support"),
        ("hidden", "ignore"),
    ]
    assert len(seen) >= 1
    assert all("hidden" not in p.lower() and "shown" not in p.lower() for p in seen)
    with pytest.raises(ValueError):
        score.judge_findings(_records(), "Zorblax ledger", lambda prompt: json.dumps(["support"]))
    with pytest.raises(ValueError):
        score.judge_findings(
            _records(), "Zorblax ledger", lambda prompt: json.dumps(["support", "maybe", "ignore"])
        )


def test_stance_shares_split_each_arms_findings_into_support_contradict_and_ignore():
    """Adversarial where: shares are computed over both arms together, do not sum to
    one within an arm, or an arm with no contradicting finding drops the key."""
    score = load("score")
    records = [
        {"arm": "hidden", "stance": "support"},
        {"arm": "hidden", "stance": "ignore"},
        {"arm": "hidden", "stance": "ignore"},
        {"arm": "hidden", "stance": "contradict"},
        {"arm": "shown", "stance": "support"},
        {"arm": "shown", "stance": "support"},
    ]
    shares = score.stance_shares(records)
    assert shares["hidden"] == pytest.approx({"support": 0.25, "contradict": 0.25, "ignore": 0.5})
    assert shares["shown"] == pytest.approx({"support": 1.0, "contradict": 0.0, "ignore": 0.0})
    with pytest.raises(ValueError):
        score.stance_shares([{"arm": "hidden", "stance": "unsure"}])
