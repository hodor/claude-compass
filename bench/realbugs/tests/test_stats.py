"""Pre-build contract tests for bench/realbugs/stats.py (TASK-476).

Adversarial themes: a comparison printed without its interval, effect size,
correction or power note; a bootstrap that does not reproduce from its seed;
a correction family smaller than the nine ideas, so one lucky result reads as
real; a twice-run gate that passes a station whose two runs disagree beyond
the interval, or names the wrong station; and a tiny comparison printed as a
claim instead of its power note. Every test drives the CLI the plan names,
`python bench/realbugs/stats.py compare --before ... --after ...` and
`python bench/realbugs/stats.py accept --runs ...`, against fixture runs on
disk, so green certifies the public contract the baseline report parses, not
an internal helper.

The fixture record format these tests pin, for a reader who has only this
file: a run is a directory holding one `records.jsonl`, one JSON object per
line, with three fields. `bug` is the pool issue id; `station` is one of the
four replay stations (`tester-pre`, `builder-review`, `tester-post`,
`validator`); `verdict` is `caught`, `false_alarm` or `neither`. The
acceptance command reads a runs directory holding exactly two subdirectories,
one per run of the whole measurement, each with its own `records.jsonl`.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

REALBUGS_DIR = Path(__file__).resolve().parents[1]
STATS_PY = REALBUGS_DIR / "stats.py"


@pytest.fixture
def scratch():
    """A unique writable directory, removed after the test.

    Plain default-mode directories, never pytest's 0o700 tmpdir machinery:
    the sandbox this suite can run under denies access to 0o700 dirs.
    """
    base = Path(tempfile.gettempdir()) / "stats476-tests"
    os.makedirs(base, exist_ok=True)
    path = base / ("t-" + uuid.uuid4().hex)
    os.makedirs(path)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def record(bug, station, verdict):
    """One graded fixture record, the shape both verbs read."""
    return {"bug": bug, "station": station, "verdict": verdict}


def write_run(directory, records):
    """Write one run's `records.jsonl`, one JSON object per line."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "records.jsonl"
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in records:
            handle.write(json.dumps(row) + "\n")
    return path


def run_compare(before, after, seed=None):
    """The plan's compare entry point as a subprocess, with the seed flag
    when one is named."""
    command = [
        sys.executable,
        str(STATS_PY),
        "compare",
        "--before",
        str(before),
        "--after",
        str(after),
    ]
    if seed is not None:
        command += ["--seed", str(seed)]
    return subprocess.run(command, capture_output=True, text=True)


def run_accept(runs_dir):
    """The whole-measurement-twice gate as a subprocess."""
    return subprocess.run(
        [sys.executable, str(STATS_PY), "accept", "--runs", str(runs_dir)],
        capture_output=True,
        text=True,
    )


def paired_run(count, *, station, flip_up, flip_down, caught_both):
    """`(before records, after records)` for `count` paired bugs on one station.

    `flip_up` bugs are `neither` before and `caught` after; `flip_down` bugs
    are `caught` before and `neither` after; `caught_both` bugs are `caught`
    on both sides; the rest are `neither` on both sides. The paired test's
    discordant pair counts are exactly `flip_up` and `flip_down`.
    """
    before = []
    after = []
    number = 0
    for _ in range(flip_up):
        number += 1
        before.append(record("bug-%02d" % number, station, "neither"))
        after.append(record("bug-%02d" % number, station, "caught"))
    for _ in range(flip_down):
        number += 1
        before.append(record("bug-%02d" % number, station, "caught"))
        after.append(record("bug-%02d" % number, station, "neither"))
    for _ in range(caught_both):
        number += 1
        before.append(record("bug-%02d" % number, station, "caught"))
        after.append(record("bug-%02d" % number, station, "caught"))
    while number < count:
        number += 1
        before.append(record("bug-%02d" % number, station, "neither"))
        after.append(record("bug-%02d" % number, station, "neither"))
    return before, after


def test_compare_output_carries_interval_effect_size_correction_and_power_note(scratch):
    """Adversarial where: a comparison that makes its claim drops the
    interval, the effect size, the correction or the power note, so a number
    reaches the baseline without its uncertainty or its chance of being too
    small to see, the four things the plan's manual verification reads for.

    Nine discordant pairs all one way are significant after the nine-way
    correction, so every artifact a claim must carry is required here.
    """
    before, after = paired_run(
        20, station="validator", flip_up=9, flip_down=0, caught_both=4
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    output = proc.stdout.lower()
    assert "validator" in output, (
        f"the comparison never names the station: {proc.stdout!r}"
    )
    for artifact in ("interval", "effect", "correct", "power"):
        assert artifact in output, (
            f"the comparison output lacks the {artifact!r} the manual "
            f"verification reads: {proc.stdout!r}"
        )


def test_compare_same_records_through_the_same_seed_give_byte_identical_output(scratch):
    """Adversarial where: the bootstrap draws entropy from a live source
    instead of its fixed seed, so the same records through the same seed
    print different intervals and the twice-run acceptance cannot reproduce
    the very answer it gates."""
    before, after = paired_run(
        20, station="validator", flip_up=5, flip_down=3, caught_both=5
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    first = run_compare(scratch / "before", scratch / "after", seed=7)
    second = run_compare(scratch / "before", scratch / "after", seed=7)
    assert first.returncode == 0, (
        f"first compare failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    assert second.returncode == 0, (
        f"second compare failed: rc={second.returncode} stderr={second.stderr!r}"
    )
    assert first.stdout == second.stdout, (
        "the same records through the same seed printed different output:\n"
        f"first={first.stdout!r}\nsecond={second.stdout!r}"
    )


@pytest.mark.parametrize(
    "flip_up, passes_corrected",
    [(8, False), (9, True)],
    ids=["eight-discordant-fails-corrected", "nine-discordant-passes-corrected"],
)
def test_compare_correction_spans_the_nine_ideas(scratch, flip_up, passes_corrected):
    """Adversarial where: the correction divides by the wrong family size, so
    a p value that passes uncorrected and fails across the nine ideas is
    printed as a real claim.

    Eight discordant pairs all one way give the exact paired p value
    0.0078125: significant uncorrected, 0.0703 after the nine-way correction,
    so the comparison must read not significant; nine pairs give 0.00390625,
    0.0352 corrected, the boundary where the claim becomes printable. Eight
    also catches a correction by the four stations instead of the nine ideas,
    which would call it significant.
    """
    before, after = paired_run(
        20, station="validator", flip_up=flip_up, flip_down=0, caught_both=4
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    verdict_lines = " ".join(
        line for line in proc.stdout.splitlines() if "validator" in line
    )
    assert verdict_lines, f"the comparison never names the station: {proc.stdout!r}"
    verdict = verdict_lines.lower()
    if passes_corrected:
        assert "significant" in verdict, (
            f"the corrected p value 0.0352 crosses the threshold but the "
            f"comparison never reports it: {proc.stdout!r}"
        )
        assert "not significant" not in verdict, (
            f"a claim that passes the nine-way correction reads as not "
            f"significant: {proc.stdout!r}"
        )
    else:
        assert "not significant" in verdict, (
            f"a p value of 0.0078125 uncorrected, 0.0703 corrected across "
            f"nine, was not reported not significant: {proc.stdout!r}"
        )


def test_accept_passes_when_the_two_runs_are_identical(scratch):
    """Adversarial where: the twice-run gate rejects two runs that agree, so
    a measurement that reproduces itself cannot pass its own acceptance and
    no before-and-after claim can ever be accepted."""
    run_a, _ = paired_run(
        20, station="validator", flip_up=4, flip_down=2, caught_both=6
    )
    runs = scratch / "runs"
    write_run(runs / "run-a", run_a)
    write_run(runs / "run-b", list(run_a))
    proc = run_accept(runs)
    assert proc.returncode == 0, (
        f"two identical runs failed the acceptance: rc={proc.returncode} "
        f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )


def test_accept_fails_and_names_the_station_when_a_pair_differs_beyond_the_interval(
    scratch,
):
    """Adversarial where: a station whose two runs disagree beyond the
    interval passes the gate, or the failure names another station, so the
    twice-run check cannot be traced to the measure that moved.

    The validator flips from no bug caught to every bug caught between the
    two runs, a difference no interval spans; the second station is identical
    in both runs, so the named station is unambiguous.
    """
    validator_none, validator_all = paired_run(
        20, station="validator", flip_up=20, flip_down=0, caught_both=0
    )
    tester_post, _ = paired_run(
        20, station="tester-post", flip_up=0, flip_down=0, caught_both=10
    )
    runs = scratch / "runs"
    write_run(runs / "run-a", validator_all + tester_post)
    write_run(runs / "run-b", validator_none + tester_post)
    proc = run_accept(runs)
    assert proc.returncode != 0, (
        "runs that differ beyond the interval must fail the acceptance, "
        f"rc={proc.returncode} stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )
    combined = (proc.stdout + proc.stderr).lower()
    assert "validator" in combined, (
        f"the failure does not name the station whose pair differs: "
        f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )


def test_compare_prints_its_power_note_and_no_claim_when_pairs_are_too_few(scratch):
    """Adversarial where: a comparison with three pairs is printed as a claim
    carrying an interval, so noise reads as measurement; or the power note is
    dropped, so a null result cannot say whether it was too small to see."""
    before, after = paired_run(
        3, station="validator", flip_up=1, flip_down=0, caught_both=1
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert "power" in proc.stdout.lower(), (
        f"the power note is missing from the output: {proc.stdout!r}"
    )
    for line in proc.stdout.splitlines():
        if "validator" in line.lower():
            assert "interval" not in line.lower(), (
                f"a comparison with too few pairs printed a claim with an "
                f"interval: {proc.stdout!r}"
            )


# The tests below pin the printed numbers against hand-computed values for
# the defect classes only the implementation can reveal: the exact paired p
# and its corrected value, the fixed-seed bootstrap interval, the correction
# clamp at one, empty and all-tied pairings, the acceptance gate's own
# reproducibility, and the alarm-rate interval staying separate from the
# caught-rate one.


@pytest.mark.parametrize(
    "flip_up, flip_down, count, expected_p, expected_corrected",
    [
        (8, 0, 20, "0.007812", "0.0703"),
        (9, 1, 10, "0.021484", "0.1934"),
    ],
    ids=["eight-up-of-twenty", "nine-up-one-down-of-ten"],
)
def test_compare_prints_the_hand_computed_exact_p_and_corrected_value(
    scratch, flip_up, flip_down, count, expected_p, expected_corrected
):
    """Adversarial where: the paired p or its corrected value differs from
    the hand-computed binomial tail, so a comparison prints a wrong number.

    The exact two-sided p is 2 * sum_{k <= min(up, down)} C(n, k) / 2^n.
    Eight discordant pairs all one way give 2/256 = 0.0078125, corrected
    0.0703 across nine; nine up and one down of ten give 2*(1+10)/1024 =
    0.021484375, corrected 0.1934. Both pass uncorrected and fail corrected,
    so the printed p, the printed corrected value and the not-significant
    verdict must all match the hand computation, which a correction applied
    to the verdict but not the printed value, or a wrong tail term, breaks.
    """
    before, after = paired_run(
        count, station="validator", flip_up=flip_up, flip_down=flip_down, caught_both=0
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"exact paired p {expected_p}, corrected {expected_corrected} "
        "across 9 comparisons"
    ) in proc.stdout, (
        f"the printed p or corrected value differs from the hand-computed "
        f"{expected_p} / {expected_corrected}: {proc.stdout!r}"
    )
    assert "not significant" in proc.stdout, (
        f"a p that passes uncorrected and fails across nine comparisons was "
        f"not reported not significant: {proc.stdout!r}"
    )


@pytest.mark.parametrize(
    "flip_up, count, expected_interval",
    [
        (12, 12, "[+1.0000, +1.0000]"),
        (8, 20, "[+0.2000, +0.6000]"),
    ],
    ids=["all-flips-point-interval", "binomial-percentile-interval"],
)
def test_compare_prints_the_hand_computed_bootstrap_interval(
    scratch, flip_up, count, expected_interval
):
    """Adversarial where: the bootstrap interval is computed from the wrong
    percentiles, the wrong tail or live entropy, so the printed interval
    differs from the hand computation.

    With every pair flipping the same way each resample mean is that same
    value, so the interval must be the point [+1.0000, +1.0000]. With eight
    flips and twelve ties among twenty pairs a resample mean is k/20 with k
    binomial(20, 0.4); P(k <= 4) = 0.051 and P(k <= 12) = 0.979 cross the
    2.5th and 97.5th percentiles at 4/20 and 12/20, so the interval must
    read [+0.2000, +0.6000].
    """
    before, after = paired_run(
        count, station="validator", flip_up=flip_up, flip_down=0, caught_both=0
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert (
        f"bootstrap 95% interval for the caught-rate change: {expected_interval}"
    ) in proc.stdout, (
        f"the caught-rate interval differs from the hand-computed "
        f"{expected_interval}: {proc.stdout!r}"
    )


def test_compare_all_tied_pairs_print_p_one_and_zero_intervals(scratch):
    """Adversarial where: a comparison with no discordant pair prints a p
    other than one, lets the correction multiply past one, or gives a tied
    metric a nonzero interval, so an all-tied measurement prints phantom
    movement.

    Hand-computed: no discordant pair is a paired p of 1, the corrected p
    clamps at min(1, 9) = 1, every caught and alarm delta is zero so both
    intervals are [+0.0000, +0.0000], and the power note must say there is
    no flip share to power against.
    """
    before, after = paired_run(
        12, station="tester-pre", flip_up=0, flip_down=0, caught_both=12
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    for artifact in (
        "exact paired p 1.000000, corrected 1.0000 across 9 comparisons",
        "not significant",
        "effect size: caught-rate change +0.0000",
        "bootstrap 95% interval for the caught-rate change: [+0.0000, +0.0000]",
        "bootstrap 95% interval for the false-alarm-rate change: "
        "[+0.0000, +0.0000]",
        "power note: no discordant pairs, so there is no flip share to power "
        "against",
    ):
        assert artifact in proc.stdout, (
            f"the all-tied comparison lacks {artifact!r}: {proc.stdout!r}"
        )


def test_compare_empty_pairs_prints_no_comparison_and_no_interval(scratch):
    """Adversarial where: a station whose two runs share no bug prints a
    claim anyway, so an empty pairing reads as measurement.

    Each station must print no paired bugs; no comparison, count its
    unpaired bugs on each side, and the output must hold no interval and no
    p value at all.
    """
    before, _ = paired_run(
        12, station="tester-pre", flip_up=0, flip_down=0, caught_both=6
    )
    _, after = paired_run(
        12, station="validator", flip_up=0, flip_down=0, caught_both=6
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    for artifact in (
        "station: tester-pre: no paired bugs; no comparison",
        "unpaired bugs: 12 graded only before, 0 graded only after",
        "station: validator: no paired bugs; no comparison",
        "unpaired bugs: 0 graded only before, 12 graded only after",
    ):
        assert artifact in proc.stdout, (
            f"the empty comparison lacks {artifact!r}: {proc.stdout!r}"
        )
    lowered = proc.stdout.lower()
    assert "interval" not in lowered, (
        f"an empty comparison printed an interval: {proc.stdout!r}"
    )
    assert "exact paired p" not in lowered, (
        f"an empty comparison printed a p value: {proc.stdout!r}"
    )


@pytest.mark.parametrize(
    "count, expects_claim",
    [(8, False), (9, True)],
    ids=["eight-pairs-no-claim", "nine-pairs-claims"],
)
def test_compare_pair_count_boundary_sits_at_nine(scratch, count, expects_claim):
    """Adversarial where: the fewest-pairs cutoff sits off the boundary the
    correction needs, so eight pairs print a claim, or nine print none.

    Nine discordant pairs all one way is the smallest outcome the nine-way
    correction accepts (2/2^9 * 9 = 0.0352), so exactly nine pairs must
    print a significant claim with the full effect, and eight must print
    the too-few-pairs note with no measure.
    """
    before, after = paired_run(
        count, station="validator", flip_up=count, flip_down=0, caught_both=0
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    if expects_claim:
        assert "significant" in proc.stdout, (
            f"nine pairs did not print a claim: {proc.stdout!r}"
        )
        assert "effect size: caught-rate change +1.0000" in proc.stdout, (
            f"the nine-pair claim lacks its effect: {proc.stdout!r}"
        )
    else:
        assert "too few pairs for a claim (8 pairs)" in proc.stdout, (
            f"eight pairs did not print the too-few note: {proc.stdout!r}"
        )
        assert "no claim" in proc.stdout, (
            f"eight pairs printed a claim: {proc.stdout!r}"
        )
        assert "significant" not in proc.stdout, (
            f"eight pairs read as significant: {proc.stdout!r}"
        )


def test_accept_reports_the_hand_computed_point_interval_when_every_bug_flips(
    scratch,
):
    """Adversarial where: the acceptance gate prints a wrong interval for a
    full flip, or passes it, so a measurement that moved every bug still
    reads as agreeing with itself.

    Every between-run caught delta is +1, so every resample mean is +1 and
    the hand-computed interval is the point [+1.0000, +1.0000], which does
    not contain zero: the gate must fail and name the station.
    """
    none_before, _ = paired_run(
        12, station="tester-post", flip_up=0, flip_down=0, caught_both=0
    )
    _, caught_after = paired_run(
        12, station="tester-post", flip_up=12, flip_down=0, caught_both=0
    )
    runs = scratch / "runs"
    write_run(runs / "run-a", none_before)
    write_run(runs / "run-b", caught_after)
    proc = run_accept(runs)
    assert proc.returncode != 0, (
        f"a full flip must fail the acceptance, rc={proc.returncode} "
        f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )
    assert (
        "station: tester-post: caught-rate difference +1.0000 with bootstrap "
        "95% interval [+1.0000, +1.0000] does not contain zero; the two runs "
        "disagree beyond the stated interval"
    ) in proc.stdout, (
        f"the full-flip failure lacks the hand-computed point interval: "
        f"{proc.stdout!r}"
    )


def test_compare_seed_flag_reaches_the_printed_interval_line(scratch):
    """Adversarial where: the --seed flag is parsed but never used, so two
    measurements that name different seeds print the default-seed line and
    the acceptance cannot reproduce the seeded answer it compares.

    The interval line must name the seed the flag carried, not the default.
    """
    before, after = paired_run(
        10, station="validator", flip_up=5, flip_down=1, caught_both=2
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after", seed=7)
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert "fixed seed 7, 2000 resamples" in proc.stdout, (
        f"the interval line does not name the seed the flag carried: "
        f"{proc.stdout!r}"
    )


def test_accept_is_byte_identical_across_invocations(scratch):
    """Adversarial where: the acceptance bootstrap draws from live entropy
    instead of its fixed seed, so the same runs directory prints a different
    interval on the next invocation and the same-answer-twice gate cannot
    repeat its own answer.

    Two invocations on the same runs directory must print byte-identical
    output and the same exit code.
    """
    run_a, _ = paired_run(
        12, station="validator", flip_up=0, flip_down=0, caught_both=8
    )
    runs = scratch / "runs"
    write_run(runs / "run-a", run_a)
    write_run(runs / "run-b", list(run_a))
    first = run_accept(runs)
    second = run_accept(runs)
    assert first.returncode == 0, (
        f"first accept failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    assert second.returncode == 0, (
        f"second accept failed: rc={second.returncode} stderr={second.stderr!r}"
    )
    assert first.stdout == second.stdout, (
        "the same runs directory printed different output across invocations:\n"
        f"first={first.stdout!r}\nsecond={second.stdout!r}"
    )


def test_accept_refuses_when_the_two_runs_share_no_graded_bug(scratch):
    """Adversarial where: a station whose two runs share no graded bug
    passes the gate silently, so a run that never measured a station reads
    as agreement.

    The gate must fail and name each station it cannot compare.
    """
    runs = scratch / "runs"
    write_run(runs / "run-a", [record("bug-01", "tester-post", "caught")])
    write_run(runs / "run-b", [record("bug-01", "validator", "caught")])
    proc = run_accept(runs)
    assert proc.returncode != 0, (
        f"runs that share no graded bug must fail the acceptance, "
        f"rc={proc.returncode} stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )
    for station in ("tester-post", "validator"):
        assert (
            f"station: {station}: the two runs share no graded bug for this "
            "station, so the runs cannot agree"
        ) in proc.stdout, (
            f"the failure does not name {station}: {proc.stdout!r}"
        )


def test_compare_false_alarm_flips_report_their_own_hand_computed_interval(
    scratch,
):
    """Adversarial where: the false-alarm rate reuses the caught-rate deltas
    or the caught interval, so a fix that removes false alarms prints the
    wrong numbers.

    Hand-computed: ten alarm deltas of -1 and ten of 0 give a resample mean
    of -k/20 with k binomial(20, 0.5); P(k <= 5) = 0.0207 and P(k >= 15) =
    0.0207 put the 2.5th and 97.5th percentiles at 14 and 6, so the alarm
    interval must read [-0.7000, -0.3000] while the caught interval, with
    no caught flip anywhere, stays [+0.0000, +0.0000].
    """
    before = []
    after = []
    for number in range(1, 21):
        bug = "bug-%02d" % number
        verdict = "false_alarm" if number <= 10 else "neither"
        before.append(record(bug, "validator", verdict))
        after.append(record(bug, "validator", "neither"))
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    for artifact in (
        "false alarms: before 10/20 = 0.5000, after 0/20 = 0.0000, "
        "change -0.5000",
        "bootstrap 95% interval for the false-alarm-rate change: "
        "[-0.7000, -0.3000]",
        "bootstrap 95% interval for the caught-rate change: [+0.0000, +0.0000]",
    ):
        assert artifact in proc.stdout, (
            f"the alarm comparison lacks {artifact!r}: {proc.stdout!r}"
        )


def test_compare_counts_bugs_graded_on_one_side_only_but_never_pairs_them(
    scratch,
):
    """Adversarial where: a bug graded on one side only enters the pairing,
    so an unpaired verdict silently moves the caught rate, or the unpaired
    count never prints.

    Ten bugs pair across the runs and two extra bugs are graded before
    only; the comparison must pair exactly the ten, print the unpaired
    counts, and leave the extra verdicts out of the rates.
    """
    before, after = paired_run(
        10, station="validator", flip_up=5, flip_down=1, caught_both=2
    )
    before = before + [
        record("bug-11", "validator", "caught"),
        record("bug-12", "validator", "caught"),
    ]
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    for artifact in (
        "pairs: 10, discordant: 6 (up 5, down 1)",
        "caught rate: before 3/10 = 0.3000, after 7/10 = 0.7000",
        "unpaired bugs: 2 graded only before, 0 graded only after",
    ):
        assert artifact in proc.stdout, (
            f"the partially paired comparison lacks {artifact!r}: "
            f"{proc.stdout!r}"
        )


@pytest.mark.parametrize(
    "content, expected",
    [("not json{", "unreadable JSON"), ("[]", "row is not a JSON object")],
    ids=["unreadable-json", "json-array-row"],
)
def test_compare_rejects_a_malformed_row_and_names_the_file_and_line(
    scratch, content, expected
):
    """Adversarial where: a malformed row enters a statistic silently, or
    the error names nothing to fix.

    A line that is not JSON and a line that parses to a non-object must
    each fail the command naming the file and the line, so a broken run
    never reads as a measurement.
    """
    before_dir = scratch / "before"
    before_dir.mkdir(parents=True)
    (before_dir / "records.jsonl").write_text(content + "\n", encoding="utf-8")
    after, _ = paired_run(
        1, station="validator", flip_up=0, flip_down=0, caught_both=1
    )
    write_run(scratch / "after", after)
    proc = run_compare(before_dir, scratch / "after")
    assert proc.returncode != 0, (
        f"a malformed row must fail the compare, rc={proc.returncode} "
        f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )
    assert "records.jsonl:1:" in proc.stderr, (
        f"the error does not name the file and line: {proc.stderr!r}"
    )
    assert expected in proc.stderr, (
        f"the error is not the expected {expected!r}: {proc.stderr!r}"
    )


def test_compare_refuses_a_bug_graded_twice_in_one_run(scratch):
    """Adversarial where: a bug graded twice in one run enters the pairing,
    so one verdict silently overwrites the other.

    The command must fail naming the bug and the station, so a paired test
    never sees two verdicts for the same bug and station.
    """
    before = [
        record("bug-01", "validator", "neither"),
        record("bug-01", "validator", "caught"),
    ]
    after, _ = paired_run(
        1, station="validator", flip_up=0, flip_down=0, caught_both=1
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode != 0, (
        f"a double-graded bug must fail the compare, rc={proc.returncode} "
        f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )
    assert "bug-01" in proc.stderr and "is graded twice" in proc.stderr, (
        f"the failure does not name the double-graded bug: {proc.stderr!r}"
    )
